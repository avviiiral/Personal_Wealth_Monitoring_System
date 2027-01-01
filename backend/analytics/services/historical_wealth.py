from django.db.models import Q, Min
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from investments.models import (
    Asset,
    Transaction,
    TransactionType,
)
from django.db.models import Q
from market_data.models import DataSource, ManualAssetPrice, MarketPrice
from users.permissions import get_active_family_group, is_system_owner
from mutual_funds.models import (
    AMFIMasterNAV,
    AMFIMasterScheme,
    MutualFundNAV,
    MutualFundScheme,
    MutualFundTransaction,
    MutualFundTransactionType,
)


class HistoricalWealthAnalytics:
    """
    Historical unified wealth analytics.

    Optimized implementation:
        - Loads transactions in bulk.
        - Loads historical prices/NAVs in bulk.
        - Calculates positions in memory.
        - Avoids database queries inside the daily/holding loops.

    The existing API response structure is preserved.
    """

    ZERO = Decimal("0")

    @staticmethod
    def _scope_q(user):
        if is_system_owner(user):
            return Q()
        family = get_active_family_group(user)
        if family is None:
            return Q(pk__in=[])
        return Q(family_id=family.id)

    @staticmethod
    def _owner_ids(user):
        """
        Normalize `user` to a list of owner ids to filter by.

        Accepts either a single User instance (existing,
        single-owner behavior - unchanged) or an iterable of user
        ids, for combining data across a shared-visibility group
        (see users.permissions.get_visible_owner_ids).
        """

        return [user.pk] if hasattr(user, "pk") else list(user)

    @staticmethod
    def get_inception_date(user, family_name=None):
        """Return the earliest investment transaction date in the user's visible scope."""
        equity_qs = Transaction.objects.filter(
            HistoricalWealthAnalytics._scope_q(user),
        )
        mutual_fund_qs = MutualFundTransaction.objects.filter(
            HistoricalWealthAnalytics._scope_q(user),
        )

        if family_name:
            equity_qs = equity_qs.filter(family_name=family_name)
            mutual_fund_qs = mutual_fund_qs.filter(family_name=family_name)

        equity_date = equity_qs.aggregate(
            first_date=Min("transaction_date"),
        )["first_date"]
        mutual_fund_date = mutual_fund_qs.aggregate(
            first_date=Min("transaction_date"),
        )["first_date"]

        dates = [value for value in (equity_date, mutual_fund_date) if value]
        return min(dates) if dates else None

    # ==========================================================
    # EQUITY TRANSACTION HELPER
    # ==========================================================

    @staticmethod
    def _apply_equity_transaction(
        position,
        transaction,
    ):
        quantity = (
            transaction.quantity
            or HistoricalWealthAnalytics.ZERO
        )

        amount = (
            transaction.amount
            or HistoricalWealthAnalytics.ZERO
        )

        if transaction.transaction_type in (
            TransactionType.BUY,
            TransactionType.SIP,
        ):
            position["quantity"] += quantity

            # IMPORTANT:
            # Invested value intentionally excludes fees, matching
            # HoldingCalculationEngine.calculate_position() (the
            # engine behind Holding.invested_value / the "All
            # Families" figures) - so both agree on what "invested
            # value" means instead of a Family filter shifting the
            # number purely from a fee-accounting difference.
            position["invested_value"] += amount

        elif transaction.transaction_type == TransactionType.BONUS:
            if quantity > 0:
                position["quantity"] += quantity

        elif transaction.transaction_type == TransactionType.SPLIT:
            # Signed SPLIT quantities represent forward additions or reverse
            # split reductions; invested value remains unchanged.
            if quantity != 0:
                position["quantity"] += quantity
                if position["quantity"] <= 0:
                    position["quantity"] = HistoricalWealthAnalytics.ZERO
                    position["invested_value"] = HistoricalWealthAnalytics.ZERO

        elif transaction.transaction_type == TransactionType.SELL:
            if (
                position["quantity"] <= 0
                or quantity <= 0
            ):
                return

            average_cost = (
                position["invested_value"]
                / position["quantity"]
            )

            cost_of_sale = (
                average_cost * quantity
            )

            position["quantity"] -= quantity
            position["invested_value"] -= cost_of_sale

            if position["quantity"] <= 0:
                position["quantity"] = (
                    HistoricalWealthAnalytics.ZERO
                )
                position["invested_value"] = (
                    HistoricalWealthAnalytics.ZERO
                )

    # ==========================================================
    # LEGACY PORTFOLIO MUTUAL FUND TRANSACTION HELPER
    # ==========================================================

    @staticmethod
    def _apply_legacy_mutual_fund_transaction(position, transaction):
        """Apply a legacy investments.Transaction to an MF position.

        Older portfolio imports stored mutual-fund transactions in the
        generic investments_transaction table rather than the dedicated
        mutual_funds tables.  Keep their accounting identical to the
        dedicated MF engine so historical wealth can value those holdings
        instead of classifying them as equities.
        """
        units = transaction.quantity or HistoricalWealthAnalytics.ZERO
        amount = transaction.amount or HistoricalWealthAnalytics.ZERO

        if transaction.transaction_type in (
            TransactionType.BUY,
            TransactionType.SIP,
        ):
            position["units"] += units
            position["invested_value"] += amount
        elif transaction.transaction_type == TransactionType.SELL:
            if position["units"] <= 0 or units <= 0:
                return
            average_cost = (
                position["invested_value"] / position["units"]
            )
            position["units"] -= units
            position["invested_value"] -= average_cost * units
            if position["units"] <= 0:
                position["units"] = HistoricalWealthAnalytics.ZERO
                position["invested_value"] = HistoricalWealthAnalytics.ZERO

    @staticmethod
    def _is_legacy_mutual_fund_transaction(transaction):
        """Return True for legacy generic transactions representing MFs."""
        return "mutual fund" in str(
            getattr(transaction, "sub_class", "") or ""
        ).strip().lower()

    @staticmethod
    def _build_legacy_mutual_fund_nav_map(assets, end_date):
        """Load AMFI master NAV history for legacy MF portfolio assets.

        Legacy Excel imports use Asset + investments.Transaction, while the
        dedicated MutualFundScheme/MutualFundNAV tables may be empty.  The
        AMFI master tables are global and are therefore the authoritative
        persisted NAV history for these assets.
        """
        asset_ids = [asset.pk for asset in assets]
        if not asset_ids:
            return {}

        asset_isins = {
            asset.pk: str(getattr(asset, "isin", "") or "").strip().upper()
            for asset in assets
        }
        isins = {value for value in asset_isins.values() if value}
        if not isins:
            return {}

        scheme_rows = (
            AMFIMasterScheme.objects
            .filter(is_active=True)
            .filter(Q(isin_growth__in=isins) | Q(isin_dividend__in=isins))
            .only("id", "isin_growth", "isin_dividend")
        )

        scheme_ids_by_isin = {}
        for scheme in scheme_rows:
            for value in (scheme.isin_growth, scheme.isin_dividend):
                normalized = str(value or "").strip().upper()
                if normalized:
                    scheme_ids_by_isin[normalized] = scheme.id

        matched_scheme_ids = {
            scheme_ids_by_isin[isin]
            for isin in isins
            if isin in scheme_ids_by_isin
        }
        if not matched_scheme_ids:
            return {}

        nav_rows = (
            AMFIMasterNAV.objects
            .filter(
                scheme_id__in=matched_scheme_ids,
                date__lte=end_date,
            )
            .order_by("scheme_id", "date", "id")
            .only("scheme_id", "date", "nav")
        )

        navs_by_scheme = defaultdict(list)
        for nav in nav_rows:
            navs_by_scheme[nav.scheme_id].append((nav.date, nav.nav))

        result = {}
        for asset in assets:
            isin = asset_isins.get(asset.pk)
            scheme_id = scheme_ids_by_isin.get(isin)
            if scheme_id and navs_by_scheme.get(scheme_id):
                result[asset.pk] = navs_by_scheme[scheme_id]

        return result

    # ==========================================================
    # MUTUAL FUND TRANSACTION HELPER
    # ==========================================================

    @staticmethod
    def _apply_mutual_fund_transaction(
        position,
        transaction,
    ):
        units = (
            transaction.units
            or HistoricalWealthAnalytics.ZERO
        )

        amount = (
            transaction.amount
            or HistoricalWealthAnalytics.ZERO
        )

        if transaction.transaction_type in (
            MutualFundTransactionType.PURCHASE,
            MutualFundTransactionType.SIP,
        ):
            position["units"] += units

            # Excludes fees - see the matching comment in
            # _apply_equity_transaction above.
            position["invested_value"] += amount

        elif transaction.transaction_type == (
            MutualFundTransactionType.REDEMPTION
        ):
            if (
                position["units"] <= 0
                or units <= 0
            ):
                return

            average_cost = (
                position["invested_value"]
                / position["units"]
            )

            cost_of_redemption = (
                average_cost * units
            )

            position["units"] -= units
            position["invested_value"] -= (
                cost_of_redemption
            )

            if position["units"] <= 0:
                position["units"] = (
                    HistoricalWealthAnalytics.ZERO
                )
                position["invested_value"] = (
                    HistoricalWealthAnalytics.ZERO
                )

    # ==========================================================
    # EQUITY PRICE MAP
    # ==========================================================

    @staticmethod
    def _build_price_map(
        assets,
        start_date,
        end_date,
    ):
        """
        Load one effective historical price series per asset.

        Automatic market prices and manual prices are preserved as
        dated observations. A manual observation becomes effective
        from its date until the next manual observation. The latest
        observation before the requested range is included so the
        opening day is valued continuously.
        """
        asset_ids = [asset.pk for asset in assets]
        if not asset_ids:
            return {}

        prices_by_asset = defaultdict(list)

        prices = (
            MarketPrice.objects
            .filter(
                asset_id__in=asset_ids,
                date__lte=end_date,
            )
            .order_by(
                "asset_id",
                "date",
                "id",
            )
            .only(
                "asset_id",
                "date",
                "close_price",
                "source",
            )
        )

        asset_has_symbol = {
            asset.pk: bool(getattr(asset, "symbol", None))
            for asset in assets
        }

        # An asset without a symbol may still have a valid automatic history
        # before a manually entered effective price. Preserve that history so
        # the manual series can override it from its effective date onward.
        # Assets with neither a symbol nor manual history must continue to
        # reject automatic quotes entirely.
        manual_market_asset_ids = set(
            MarketPrice.objects
            .filter(
                asset_id__in=asset_ids,
                source=DataSource.MANUAL,
            )
            .values_list("asset_id", flat=True)
        )

        for price in prices:
            # Automatic market quotes are only meaningful for assets that
            # have an identifiable market symbol. Manual prices remain valid
            # without a symbol because they are explicit user valuations.
            if (
                price.source != DataSource.MANUAL
                and not asset_has_symbol.get(price.asset_id, False)
                and price.asset_id not in manual_market_asset_ids
            ):
                continue
            prices_by_asset[price.asset_id].append(
                (
                    price.date,
                    price.close_price,
                    price.source,
                )
            )

        # Ensure the first requested day has a carry-forward quote
        # from the most recent prior date when no quote exists on the
        # start date.
        #
        # Manual-only assets need one additional special case:
        # their current manual snapshot can be dated AFTER the
        # requested historical window. MarketPrice stores that
        # snapshot as a dated row, so the normal date__lte=end_date
        # query would exclude it entirely and the asset would be
        # valued at zero for the whole historical range. For
        # manual-only assets, use the latest manual snapshot as the
        # best available historical estimate when no older price
        # exists in the requested range.
        latest_manual_prices = {}
        for manual_price in (
            MarketPrice.objects
            .filter(
                asset_id__in=asset_ids,
                source=DataSource.MANUAL,
            )
            .order_by("asset_id", "-date", "-id")
            .only(
                "asset_id",
                "date",
                "close_price",
                "source",
            )
        ):
            latest_manual_prices.setdefault(
                manual_price.asset_id,
                manual_price,
            )

        # The bulk price query already contains every price on/before
        # end_date, so opening carry-forward values can be resolved entirely
        # in memory. Only assets with no historical row at all need a
        # last-known-value fallback, which is loaded in one bulk query.
        missing_price_asset_ids = [
            asset.pk
            for asset in assets
            if not prices_by_asset.get(asset.pk)
        ]

        latest_available_by_asset = {}
        if missing_price_asset_ids:
            latest_available_prices = (
                MarketPrice.objects
                .filter(
                    asset_id__in=missing_price_asset_ids,
                )
                .order_by("asset_id", "-date", "-id")
                .only(
                    "asset_id",
                    "date",
                    "close_price",
                    "source",
                )
            )
            for latest_available in latest_available_prices:
                latest_available_by_asset.setdefault(
                    latest_available.asset_id,
                    latest_available,
                )

        for asset in assets:
            values = prices_by_asset.get(asset.pk, [])

            if values:
                prices_by_asset[asset.pk] = values
                continue

            # If the asset has no price on or before the requested period,
            # use the latest available manual snapshot first, then the latest
            # available market price as a last-known-value fallback.
            latest_manual = latest_manual_prices.get(asset.pk)

            if latest_manual is not None:
                values.append(
                    (
                        latest_manual.date,
                        latest_manual.close_price,
                        latest_manual.source,
                    )
                )
            else:
                latest_available = latest_available_by_asset.get(asset.pk)

                # Future automatic quotes are a valid fallback only for
                # market-identifiable assets. Manual snapshots remain valid
                # regardless of symbol because they are explicit valuations.
                is_manual_snapshot = (
                    latest_available is not None
                    and latest_available.source == DataSource.MANUAL
                )
                if latest_available is not None and (
                    is_manual_snapshot or bool(getattr(asset, "symbol", None))
                ):
                    values.append(
                        (
                            latest_available.date,
                            latest_available.close_price,
                            latest_available.source,
                        )
                    )

            prices_by_asset[asset.pk] = values

        # Manual prices are dated effective-price overrides.
        #
        # A manual price entered with an effective date becomes the
        # valuation price from that date onward until the next manual
        # price is entered. Automatic market prices before the first
        # manual effective date remain usable.
        manual_prices = (
            MarketPrice.objects
            .filter(
                asset_id__in=asset_ids,
                source=DataSource.MANUAL,
            )
            .order_by(
                "asset_id",
                "date",
                "id",
            )
            .only(
                "asset_id",
                "date",
                "close_price",
                "source",
            )
        )

        manual_by_asset = defaultdict(list)

        for manual_price in manual_prices:
            manual_by_asset[manual_price.asset_id].append(
                (
                    manual_price.date,
                    manual_price.close_price,
                    manual_price.source,
                )
            )

        for asset_id, manual_values in manual_by_asset.items():
            automatic_values = [
                value
                for value in prices_by_asset.get(asset_id, [])
                if len(value) < 3 or value[2] != DataSource.MANUAL
            ]

            combined_dates = sorted(
                {
                    price_date
                    for price_date, _, *_ in automatic_values
                }
                | {
                    price_date
                    for price_date, _, _ in manual_values
                }
            )

            effective_values = []
            manual_index = -1

            for price_date in combined_dates:
                while (
                    manual_index + 1 < len(manual_values)
                    and manual_values[manual_index + 1][0] <= price_date
                ):
                    manual_index += 1

                if manual_index >= 0:
                    effective_values.append(
                        manual_values[manual_index]
                    )
                    continue

                automatic_value = next(
                    (
                        value
                        for value in automatic_values
                        if value[0] == price_date
                    ),
                    None,
                )

                if automatic_value is not None:
                    effective_values.append(
                        automatic_value
                    )

            prices_by_asset[asset_id] = sorted(
                effective_values,
                key=lambda item: item[0],
            )

        # Legacy one-row manual prices remain supported for assets
        # that have no MarketPrice history at all.
        legacy_manual_prices = (
            ManualAssetPrice.objects
            .filter(asset_id__in=asset_ids)
            .only(
                "asset_id",
                "price",
                "price_date",
            )
        )

        for legacy_price in legacy_manual_prices:
            existing_values = prices_by_asset.get(
                legacy_price.asset_id,
                [],
            )

            if existing_values:
                continue

            prices_by_asset[legacy_price.asset_id] = [
                (
                    legacy_price.price_date,
                    legacy_price.price,
                    DataSource.MANUAL,
                )
            ]

        return dict(prices_by_asset)

    # ==========================================================
    # MUTUAL FUND NAV MAP
    # ==========================================================

    @staticmethod
    def _build_nav_map(
        schemes,
        start_date,
        end_date,
    ):
        """
        Load historical mutual-fund NAVs needed for the
        requested date range.
        """

        scheme_ids = [
            scheme.pk
            for scheme in schemes
        ]

        if not scheme_ids:
            return {}

        navs_by_scheme = defaultdict(list)

        # ------------------------------------------------------
        # NAVs inside requested range
        # ------------------------------------------------------

        navs = (
            MutualFundNAV.objects
            .filter(
                scheme_id__in=scheme_ids,
                date__lte=end_date,
            )
            .order_by(
                "scheme_id",
                "date",
                "id",
            )
            .only(
                "scheme_id",
                "date",
                "nav",
            )
        )

        for nav in navs:
            navs_by_scheme[
                nav.scheme_id
            ].append(
                (
                    nav.date,
                    nav.nav,
                )
            )

        # The bulk NAV query already contains every NAV on/before
        # end_date, so values before start_date are available for the
        # opening carry-forward without a query per scheme. Only schemes
        # with no historical NAV at all need a last-known-value fallback.
        missing_scheme_ids = [
            scheme.pk
            for scheme in schemes
            if not navs_by_scheme.get(scheme.pk)
        ]

        if missing_scheme_ids:
            latest_navs = (
                MutualFundNAV.objects
                .filter(scheme_id__in=missing_scheme_ids)
                .order_by("scheme_id", "-date", "-id")
                .only(
                    "scheme_id",
                    "date",
                    "nav",
                )
            )
            for latest_nav in latest_navs:
                navs_by_scheme.setdefault(
                    latest_nav.scheme_id,
                    [],
                )
                if not navs_by_scheme[latest_nav.scheme_id]:
                    navs_by_scheme[latest_nav.scheme_id].append(
                        (
                            latest_nav.date,
                            latest_nav.nav,
                        )
                    )

        return dict(navs_by_scheme)

    # ==========================================================
    # LATEST VALUE FROM SORTED HISTORY
    # ==========================================================

    @staticmethod
    def _get_value_for_date(
        values,
        target_date,
        pointer,
    ):
        """
        Return the latest value on or before target_date.

        values:
            [(date, value), ...]

        pointer:
            Current index in the sorted list.

        Returns:
            (value, updated_pointer)

        IMPORTANT:

        When target_date is BEFORE the earliest known value
        (pointer stays at -1), fall back to that earliest known
        value instead of returning None.

        This matters for manually-priced holdings (AIF, PMS,
        Commodity ETFs, etc.) where MarketPrice only ever stores
        ONE snapshot dated to whenever the price was last edited -
        older manual snapshots are deleted on every update. Without
        this fallback, every day before that single snapshot's date
        has no price at all, so the asset is silently valued at ₹0
        for that stretch even though invested_value already counts
        it in full - producing a false "sudden jump" on the chart
        the moment the snapshot date is reached, rather than an
        actual portfolio change.

        Using the earliest known price as a flat estimate for
        earlier days is the best available data point - it reflects
        an actual entered/observed price, not a fabricated one.
        """

        if not values:
            return None, pointer

        while (
            pointer + 1 < len(values)
            and values[pointer + 1][0] <= target_date
        ):
            pointer += 1

        if (
            pointer >= 0
            and values[pointer][0] <= target_date
        ):
            return (
                values[pointer][1],
                pointer,
            )

        # If the first known observation is after the requested date, use
        # it as the best available valuation for the entire earlier range.
        # This is important for both manual-only snapshots and automatic
        # prices that were first captured after the requested historical
        # window. The chart must not invent a zero value merely because the
        # first persisted observation is dated later than the selected range.
        return (
            values[0][1],
            pointer,
        )

    # ==========================================================
    # LEGACY EQUITY POSITION
    # ==========================================================

    @staticmethod
    def calculate_equity_position_as_of(
        user,
        asset,
        target_date,
    ):
        """
        Calculate an equity position as it existed
        on target_date.

        Uses average-cost methodology.

        Kept for compatibility with existing callers/tests.
        """

        transactions = (
            Transaction.objects
            .filter(
                family=asset.family,
                asset=asset,
                transaction_date__lte=target_date,
            )
            .order_by(
                "transaction_date",
                "created_at",
                "id",
            )
        )

        position = {
            "quantity": (
                HistoricalWealthAnalytics.ZERO
            ),
            "invested_value": (
                HistoricalWealthAnalytics.ZERO
            ),
        }

        for transaction in transactions:

            HistoricalWealthAnalytics._apply_equity_transaction(
                position,
                transaction,
            )

        return position

    # ==========================================================
    # LEGACY EQUITY PRICE
    # ==========================================================

    @staticmethod
    def get_equity_price_as_of(
        asset,
        target_date,
    ):
        """
        Get latest available equity market price
        on or before target_date.

        Kept for compatibility with existing callers/tests.
        """

        price = (
            MarketPrice.objects
            .filter(
                asset=asset,
                date__lte=target_date,
            )
            .order_by(
                "-date",
                "-id",
            )
            .first()
        )

        return price

    # ==========================================================
    # LEGACY MUTUAL FUND POSITION
    # ==========================================================

    @staticmethod
    def calculate_mutual_fund_position_as_of(
        user,
        scheme,
        target_date,
    ):
        """
        Calculate a mutual-fund position as it existed
        on target_date.

        Uses average-cost methodology.

        Kept for compatibility with existing callers/tests.
        """

        transactions = (
            MutualFundTransaction.objects
            .filter(
                family=scheme.family,
                scheme=scheme,
                transaction_date__lte=target_date,
            )
            .order_by(
                "transaction_date",
                "created_at",
                "id",
            )
        )

        position = {
            "units": (
                HistoricalWealthAnalytics.ZERO
            ),
            "invested_value": (
                HistoricalWealthAnalytics.ZERO
            ),
        }

        for transaction in transactions:

            HistoricalWealthAnalytics._apply_mutual_fund_transaction(
                position,
                transaction,
            )

        return position

    # ==========================================================
    # LEGACY MUTUAL FUND NAV
    # ==========================================================

    @staticmethod
    def get_mutual_fund_nav_as_of(
        scheme,
        target_date,
    ):
        """
        Get latest available mutual-fund NAV
        on or before target_date.

        Kept for compatibility with existing callers/tests.
        """

        nav = (
            MutualFundNAV.objects
            .filter(
                scheme=scheme,
                date__lte=target_date,
            )
            .order_by(
                "-date",
                "-id",
            )
            .first()
        )

        return nav

    # ==========================================================
    # SINGLE-DATE HISTORICAL VALUE
    # ==========================================================

    @staticmethod
    def calculate_historical_value(
        user,
        target_date,
    ):
        """
        Calculate complete unified portfolio value
        for one historical date.

        This preserves the original single-date behavior.
        """

        total_invested = (
            HistoricalWealthAnalytics.ZERO
        )

        total_value = (
            HistoricalWealthAnalytics.ZERO
        )

        equity_invested = (
            HistoricalWealthAnalytics.ZERO
        )

        equity_value = (
            HistoricalWealthAnalytics.ZERO
        )

        mutual_fund_invested = (
            HistoricalWealthAnalytics.ZERO
        )

        mutual_fund_value = (
            HistoricalWealthAnalytics.ZERO
        )

        # ======================================================
        # EQUITIES
        # ======================================================

        equity_asset_ids = (
            Transaction.objects
            .filter(
                HistoricalWealthAnalytics._scope_q(user),
                transaction_date__lte=target_date,
            )
            .exclude(sub_class__icontains="mutual fund")
            .order_by()
            .values_list(
                "asset_id",
                flat=True,
            )
            .distinct()
        )

        assets = (
            Asset.objects
            .filter(
                HistoricalWealthAnalytics._scope_q(user),
                is_active=True,
                id__in=equity_asset_ids,
            )
            .order_by("id")
        )

        for asset in assets:

            # Use this asset's OWN real owner, never the `user`
            # argument above - when `user` represents a
            # shared-visibility group, different assets in this
            # loop may belong to different actual owners, and the
            # position lookup below must match the transactions
            # that asset's real owner actually made.
            position = (
                HistoricalWealthAnalytics
                .calculate_equity_position_as_of(
                    asset.owner,
                    asset,
                    target_date,
                )
            )

            quantity = position["quantity"]

            invested_value = position[
                "invested_value"
            ]

            if quantity <= 0:
                continue

            price = (
                HistoricalWealthAnalytics
                .get_equity_price_as_of(
                    asset,
                    target_date,
                )
            )

            if price is None:
                # No historical market quote exists. Preserve invested
                # capital as the best available wealth estimate so an
                # unpriced holding does not disappear from historical wealth.
                current_value = invested_value
            else:
                current_value = quantity * price.close_price

            equity_invested += invested_value
            equity_value += current_value

        # ======================================================
        # MUTUAL FUNDS
        # ======================================================

        mutual_fund_scheme_ids = (
            MutualFundTransaction.objects
            .filter(
                HistoricalWealthAnalytics._scope_q(user),
                transaction_date__lte=target_date,
            )
            .order_by()
            .values_list(
                "scheme_id",
                flat=True,
            )
            .distinct()
        )

        schemes = (
            MutualFundScheme.objects
            .filter(
                HistoricalWealthAnalytics._scope_q(user),
                is_active=True,
                id__in=mutual_fund_scheme_ids,
            )
            .order_by("id")
        )

        for scheme in schemes:

            # Same reasoning as the equity loop above: use this
            # scheme's own real owner, not the outer `user`.
            position = (
                HistoricalWealthAnalytics
                .calculate_mutual_fund_position_as_of(
                    scheme.owner,
                    scheme,
                    target_date,
                )
            )

            units = position["units"]

            invested_value = position[
                "invested_value"
            ]

            if units <= 0:
                continue

            nav = (
                HistoricalWealthAnalytics
                .get_mutual_fund_nav_as_of(
                    scheme,
                    target_date,
                )
            )

            if nav is None:
                continue

            current_value = (
                units
                * nav.nav
            )

            mutual_fund_invested += (
                invested_value
            )

            mutual_fund_value += (
                current_value
            )

        # ======================================================
        # LEGACY PORTFOLIO MUTUAL FUNDS
        # ======================================================

        legacy_mf_asset_ids = (
            Transaction.objects
            .filter(
                HistoricalWealthAnalytics._scope_q(user),
                transaction_date__lte=target_date,
                sub_class__icontains="mutual fund",
            )
            .order_by()
            .values_list("asset_id", flat=True)
            .distinct()
        )

        legacy_mf_assets = list(
            Asset.objects
            .filter(
                HistoricalWealthAnalytics._scope_q(user),
                is_active=True,
                id__in=legacy_mf_asset_ids,
            )
            .order_by("id")
        )
        legacy_mf_navs_by_asset = (
            HistoricalWealthAnalytics._build_legacy_mutual_fund_nav_map(
                legacy_mf_assets,
                target_date,
            )
        )

        for asset in legacy_mf_assets:
            transactions = (
                Transaction.objects
                .filter(
                    family=asset.family,
                    asset=asset,
                    transaction_date__lte=target_date,
                    sub_class__icontains="mutual fund",
                )
                .order_by("transaction_date", "created_at", "id")
            )
            position = {
                "units": HistoricalWealthAnalytics.ZERO,
                "invested_value": HistoricalWealthAnalytics.ZERO,
            }
            for transaction in transactions:
                HistoricalWealthAnalytics._apply_legacy_mutual_fund_transaction(
                    position, transaction
                )

            if position["units"] <= 0:
                continue

            mutual_fund_invested += position["invested_value"]
            nav_values = legacy_mf_navs_by_asset.get(asset.pk, [])
            nav, _ = HistoricalWealthAnalytics._get_value_for_date(
                nav_values, target_date, -1
            )
            mutual_fund_value += (
                position["units"] * nav
                if nav is not None
                else position["invested_value"]
            )

        # ======================================================
        # TOTALS
        # ======================================================

        total_invested = (
            equity_invested
            + mutual_fund_invested
        )

        total_value = (
            equity_value
            + mutual_fund_value
        )

        unrealized_pnl = (
            total_value
            - total_invested
        )

        return {
            "date": target_date,
            "invested_value": total_invested,
            "portfolio_value": total_value,
            "pnl": unrealized_pnl,
            "equity": {
                "invested_value": equity_invested,
                "portfolio_value": equity_value,
                "pnl": (
                    equity_value
                    - equity_invested
                ),
            },
            "mutual_funds": {
                "invested_value": (
                    mutual_fund_invested
                ),
                "portfolio_value": (
                    mutual_fund_value
                ),
                "pnl": (
                    mutual_fund_value
                    - mutual_fund_invested
                ),
            },
        }

    # ==========================================================
    # OPTIMIZED HISTORICAL RANGE
    # ==========================================================

    @staticmethod
    def calculate_history(
        user,
        start_date,
        end_date,
        family_name=None,
    ):
        """
        Optimized historical wealth calculation.

        The previous implementation performed database
        queries for every date and every holding.

        This implementation:

            1. Loads transactions once.
            2. Loads active assets/schemes once.
            3. Loads prices/NAVs once.
            4. Builds positions in memory.
            5. Calculates daily values in memory.

        The API response structure remains unchanged.

        family_name:
            Optional. When provided, scopes both the equity and
            mutual-fund transaction querysets to that exact Family
            Name (Transaction.family_name / MutualFundTransaction.
            family_name), so every downstream step - active
            assets/schemes, prices/NAVs, positions, daily totals -
            naturally narrows to that family. Leaving it unset
            preserves the original all-families calculation exactly.
        """

        if start_date > end_date:
            raise ValueError(
                "start_date cannot be after end_date"
            )

        # ======================================================
        # EQUITY TRANSACTIONS
        # ======================================================

        equity_transactions_qs = (
            Transaction.objects
            .filter(
                HistoricalWealthAnalytics._scope_q(user),
                transaction_date__lte=end_date,
            )
            .exclude(sub_class__icontains="mutual fund")
        )

        if family_name:
            equity_transactions_qs = (
                equity_transactions_qs
                .filter(family_name=family_name)
            )

        equity_transactions = (
            equity_transactions_qs
            .order_by(
                "transaction_date",
                "created_at",
                "id",
            )
        )

        equity_transactions_by_date = (
            defaultdict(list)
        )

        equity_asset_ids = set()

        for transaction in equity_transactions:

            equity_asset_ids.add(
                transaction.asset_id
            )

            equity_transactions_by_date[
                transaction.transaction_date
            ].append(transaction)

        # ======================================================
        # ACTIVE EQUITY ASSETS
        # ======================================================

        assets = list(
            Asset.objects
            .filter(
                HistoricalWealthAnalytics._scope_q(user),
                is_active=True,
                id__in=equity_asset_ids,
            )
            .order_by("id")
        )

        active_asset_ids = {
            asset.pk
            for asset in assets
        }

        # Only retain transactions belonging to
        # active assets.
        filtered_equity_transactions_by_date = (
            defaultdict(list)
        )

        for (
            transaction_date,
            transactions,
        ) in equity_transactions_by_date.items():

            for transaction in transactions:

                if transaction.asset_id in active_asset_ids:
                    filtered_equity_transactions_by_date[
                        transaction_date
                    ].append(transaction)

        equity_transactions_by_date = (
            filtered_equity_transactions_by_date
        )

        # ======================================================
        # EQUITY PRICES
        # ======================================================

        prices_by_asset = (
            HistoricalWealthAnalytics
            ._build_price_map(
                assets,
                start_date,
                end_date,
            )
        )

        # ======================================================
        # MUTUAL FUND TRANSACTIONS
        # ======================================================

        mutual_fund_transactions_qs = (
            MutualFundTransaction.objects
            .filter(
                HistoricalWealthAnalytics._scope_q(user),
                transaction_date__lte=end_date,
            )
        )

        if family_name:
            mutual_fund_transactions_qs = (
                mutual_fund_transactions_qs
                .filter(family_name=family_name)
            )

        mutual_fund_transactions = (
            mutual_fund_transactions_qs
            .order_by(
                "transaction_date",
                "created_at",
                "id",
            )
        )

        mutual_fund_transactions_by_date = defaultdict(list)
        mutual_fund_scheme_ids = set()

        for transaction in mutual_fund_transactions:
            mutual_fund_scheme_ids.add(transaction.scheme_id)
            mutual_fund_transactions_by_date[
                transaction.transaction_date
            ].append(transaction)

        # Legacy Excel imports store MF transactions in the generic
        # investments_transaction table.  They must be separated from the
        # equity stream before positions and valuations are calculated.
        legacy_mf_transactions_qs = (
            Transaction.objects
            .filter(
                HistoricalWealthAnalytics._scope_q(user),
                transaction_date__lte=end_date,
                sub_class__icontains="mutual fund",
            )
        )
        if family_name:
            legacy_mf_transactions_qs = legacy_mf_transactions_qs.filter(
                family_name=family_name
            )

        legacy_mf_transactions = legacy_mf_transactions_qs.order_by(
            "transaction_date", "created_at", "id"
        )
        legacy_mf_transactions_by_date = defaultdict(list)
        legacy_mf_asset_ids = set()

        for transaction in legacy_mf_transactions:
            legacy_mf_asset_ids.add(transaction.asset_id)
            legacy_mf_transactions_by_date[
                transaction.transaction_date
            ].append(transaction)

        # ======================================================
        # ACTIVE MUTUAL FUND SCHEMES
        # ======================================================

        schemes = list(
            MutualFundScheme.objects
            .filter(
                HistoricalWealthAnalytics._scope_q(user),
                is_active=True,
                id__in=mutual_fund_scheme_ids,
            )
            .order_by("id")
        )

        active_scheme_ids = {
            scheme.pk
            for scheme in schemes
        }

        # ------------------------------------------------------
        # IMPORTANT:
        #
        # Only transactions belonging to active schemes are
        # retained.
        #
        # This prevents a transaction from referencing a scheme
        # that is not represented in mutual_fund_positions.
        # ------------------------------------------------------

        filtered_mutual_fund_transactions_by_date = (
            defaultdict(list)
        )

        for (
            transaction_date,
            transactions,
        ) in mutual_fund_transactions_by_date.items():

            for transaction in transactions:

                if transaction.scheme_id in active_scheme_ids:
                    filtered_mutual_fund_transactions_by_date[
                        transaction_date
                    ].append(transaction)

        mutual_fund_transactions_by_date = (
            filtered_mutual_fund_transactions_by_date
        )

        # ======================================================
        # MUTUAL FUND NAVs
        # ======================================================

        navs_by_scheme = (
            HistoricalWealthAnalytics
            ._build_nav_map(
                schemes,
                start_date,
                end_date,
            )
        )

        # ======================================================
        # INITIALIZE EQUITY POSITIONS
        # ======================================================

        equity_positions = {}

        for asset in assets:

            equity_positions[asset.pk] = {
                "quantity": (
                    HistoricalWealthAnalytics.ZERO
                ),
                "invested_value": (
                    HistoricalWealthAnalytics.ZERO
                ),
            }

        # ======================================================
        # INITIALIZE MUTUAL FUND POSITIONS
        # ======================================================

        mutual_fund_positions = {}

        for scheme in schemes:
            mutual_fund_positions[scheme.pk] = {
                "units": HistoricalWealthAnalytics.ZERO,
                "invested_value": HistoricalWealthAnalytics.ZERO,
            }

        legacy_mf_assets = list(
            Asset.objects
            .filter(
                HistoricalWealthAnalytics._scope_q(user),
                is_active=True,
                id__in=legacy_mf_asset_ids,
            )
            .order_by("id")
        )
        legacy_mf_asset_id_set = {asset.pk for asset in legacy_mf_assets}
        legacy_mf_positions = {
            asset.pk: {
                "units": HistoricalWealthAnalytics.ZERO,
                "invested_value": HistoricalWealthAnalytics.ZERO,
            }
            for asset in legacy_mf_assets
        }
        legacy_mf_navs_by_asset = (
            HistoricalWealthAnalytics._build_legacy_mutual_fund_nav_map(
                legacy_mf_assets,
                end_date,
            )
        )
        legacy_mf_nav_pointers = {
            asset.pk: -1 for asset in legacy_mf_assets
        }

        # ======================================================
        # APPLY TRANSACTIONS BEFORE START DATE
        # ======================================================
        #
        # If the requested period starts after an existing
        # transaction, that transaction must already be part
        # of the opening position.
        #
        # Example:
        #
        # BUY on Jan 1
        # History starts Jan 10
        #
        # The Jan 1 BUY must already be reflected on Jan 10.
        #

        for (
            transaction_date,
            transactions,
        ) in equity_transactions_by_date.items():

            if transaction_date >= start_date:
                continue

            for transaction in transactions:

                position = equity_positions.get(
                    transaction.asset_id
                )

                if position is None:
                    continue

                HistoricalWealthAnalytics._apply_equity_transaction(
                    position,
                    transaction,
                )

        for (
            transaction_date,
            transactions,
        ) in mutual_fund_transactions_by_date.items():

            if transaction_date >= start_date:
                continue

            for transaction in transactions:
                position = mutual_fund_positions.get(transaction.scheme_id)
                if position is None:
                    continue
                HistoricalWealthAnalytics._apply_mutual_fund_transaction(
                    position, transaction
                )

        for transaction_date, transactions in legacy_mf_transactions_by_date.items():
            if transaction_date >= start_date:
                continue
            for transaction in transactions:
                position = legacy_mf_positions.get(transaction.asset_id)
                if position is None:
                    continue
                HistoricalWealthAnalytics._apply_legacy_mutual_fund_transaction(
                    position, transaction
                )

        # ======================================================
        # PRICE/NAV POINTERS
        # ======================================================

        price_pointers = {
            asset.pk: -1
            for asset in assets
        }

        nav_pointers = {
            scheme.pk: -1
            for scheme in schemes
        }

        # ======================================================
        # DAILY CALCULATION
        # ======================================================

        results = []

        current_date = start_date

        while current_date <= end_date:

            # --------------------------------------------------
            # EQUITY TRANSACTIONS FOR CURRENT DATE
            # --------------------------------------------------

            for transaction in (
                equity_transactions_by_date.get(
                    current_date,
                    [],
                )
            ):

                position = equity_positions.get(
                    transaction.asset_id
                )

                if position is None:
                    continue

                HistoricalWealthAnalytics._apply_equity_transaction(
                    position,
                    transaction,
                )

            # --------------------------------------------------
            # MUTUAL FUND TRANSACTIONS FOR CURRENT DATE
            # --------------------------------------------------

            for transaction in mutual_fund_transactions_by_date.get(current_date, []):
                position = mutual_fund_positions.get(transaction.scheme_id)
                if position is None:
                    continue
                HistoricalWealthAnalytics._apply_mutual_fund_transaction(
                    position, transaction
                )

            for transaction in legacy_mf_transactions_by_date.get(current_date, []):
                position = legacy_mf_positions.get(transaction.asset_id)
                if position is None:
                    continue
                HistoricalWealthAnalytics._apply_legacy_mutual_fund_transaction(
                    position, transaction
                )

            # --------------------------------------------------
            # EQUITY VALUE
            # --------------------------------------------------

            equity_invested = (
                HistoricalWealthAnalytics.ZERO
            )

            equity_value = (
                HistoricalWealthAnalytics.ZERO
            )

            for asset in assets:

                position = equity_positions.get(
                    asset.pk
                )

                if position is None:
                    continue

                quantity = position["quantity"]

                if quantity <= 0:
                    continue

                equity_invested += (
                    position["invested_value"]
                )

                price_values = prices_by_asset.get(
                    asset.pk,
                    [],
                )

                # For assets without a market identifier, automatic quotes
                # are never valid. Evaluate only explicit manual observations
                # for these assets; this prevents any stale/future automatic
                # observation from leaking into historical wealth.
                if not getattr(asset, "symbol", None):
                    # An unidentifiable asset must not be valued from an
                    # automatic quote by itself. However, when the asset has
                    # an explicit manual history, automatic observations
                    # before the first manual effective date are still valid
                    # historical context; the manual series below overrides
                    # them from its selected effective date onward.
                    has_manual_history = any(
                        len(value) >= 3 and value[2] == DataSource.MANUAL
                        for value in price_values
                    )
                    if not has_manual_history:
                        price_values = [
                            value
                            for value in price_values
                            if len(value) >= 3
                            and value[2] == DataSource.MANUAL
                        ]

                price, pointer = (
                    HistoricalWealthAnalytics
                    ._get_value_for_date(
                        price_values,
                        current_date,
                        price_pointers.get(
                            asset.pk,
                            -1,
                        ),
                    )
                )

                price_pointers[asset.pk] = pointer

                if price is None:
                    # No usable historical price exists. Preserve invested
                    # capital and therefore report zero historical P/L.
                    equity_invested_for_missing_price = position["invested_value"]
                    equity_value += equity_invested_for_missing_price
                    continue

                equity_value += (
                    quantity * price
                )

            # --------------------------------------------------
            # MUTUAL FUND VALUE
            # --------------------------------------------------

            mutual_fund_invested = (
                HistoricalWealthAnalytics.ZERO
            )

            mutual_fund_value = (
                HistoricalWealthAnalytics.ZERO
            )

            for scheme in schemes:

                position = mutual_fund_positions.get(
                    scheme.pk
                )

                if position is None:
                    continue

                units = position["units"]

                if units <= 0:
                    continue

                mutual_fund_invested += (
                    position["invested_value"]
                )

                nav_values = navs_by_scheme.get(
                    scheme.pk,
                    [],
                )

                nav, pointer = (
                    HistoricalWealthAnalytics
                    ._get_value_for_date(
                        nav_values,
                        current_date,
                        nav_pointers.get(
                            scheme.pk,
                            -1,
                        ),
                    )
                )

                nav_pointers[scheme.pk] = pointer

                if nav is None:
                    # No historical NAV is available. Preserve invested
                    # capital and use zero historical P/L, which makes
                    # the wealth contribution equal to invested value
                    # instead of incorrectly dropping it to zero.
                    mutual_fund_value += position["invested_value"]
                    continue

                mutual_fund_value += (
                    units * nav
                )

            # Legacy generic-transaction mutual funds.
            for asset in legacy_mf_assets:
                position = legacy_mf_positions.get(asset.pk)
                if position is None or position["units"] <= 0:
                    continue

                mutual_fund_invested += position["invested_value"]
                nav_values = legacy_mf_navs_by_asset.get(asset.pk, [])
                nav, pointer = HistoricalWealthAnalytics._get_value_for_date(
                    nav_values,
                    current_date,
                    legacy_mf_nav_pointers.get(asset.pk, -1),
                )
                legacy_mf_nav_pointers[asset.pk] = pointer

                if nav is None:
                    mutual_fund_value += position["invested_value"]
                else:
                    mutual_fund_value += position["units"] * nav

            # --------------------------------------------------
            # TOTALS
            # --------------------------------------------------

            total_invested = (
                equity_invested
                + mutual_fund_invested
            )

            total_value = (
                equity_value
                + mutual_fund_value
            )

            unrealized_pnl = (
                total_value
                - total_invested
            )

            results.append({
                "date": current_date,
                "invested_value": total_invested,
                "total_wealth": total_value,
                "portfolio_value": total_value,
                "pnl": unrealized_pnl,
                "equity": {
                    "invested_value": equity_invested,
                    "portfolio_value": equity_value,
                    "pnl": (
                        equity_value
                        - equity_invested
                    ),
                },
                "mutual_funds": {
                    "invested_value": (
                        mutual_fund_invested
                    ),
                    "portfolio_value": (
                        mutual_fund_value
                    ),
                    "pnl": (
                        mutual_fund_value
                        - mutual_fund_invested
                    ),
                },
            })

            current_date += timedelta(days=1)

        # Historical points remain strictly as-of-date calculations.
        # The final point is special when the requested range ends today:
        # Dashboard KPI uses PortfolioTreeService's canonical current
        # valuation, which may resolve a newer/current price source than the
        # historical daily series (for example an intraday/current quote).
        # Reconcile only today's point so the chart's latest Total Wealth
        # exactly matches the KPI without changing historical dates.

        if results and end_date == date.today():
            from .unified_wealth import UnifiedWealthAnalytics

            valuation = UnifiedWealthAnalytics._portfolio_tree_valuation(
                user,
                family_name=family_name,
            )

            latest = results[-1]
            latest["date"] = end_date
            latest["invested_value"] = valuation["invested"]
            latest["total_wealth"] = valuation["current"]
            latest["portfolio_value"] = valuation["current"]
            latest["pnl"] = (
                valuation["current"] - valuation["invested"]
            )

            latest["equity"]["invested_value"] = valuation["equity_invested"]
            latest["equity"]["portfolio_value"] = valuation["equity_current"]
            latest["equity"]["pnl"] = (
                valuation["equity_current"]
                - valuation["equity_invested"]
            )

            latest["mutual_funds"]["invested_value"] = valuation["mutual_invested"]
            latest["mutual_funds"]["portfolio_value"] = valuation["mutual_current"]
            latest["mutual_funds"]["pnl"] = (
                valuation["mutual_current"]
                - valuation["mutual_invested"]
            )

        return results

    # ==========================================================
    # COMMON DATE RANGE
    # ==========================================================

    @staticmethod
    def calculate_last_days(
        user,
        days=30,
        family_name=None,
    ):
        """
        Calculate the last N calendar days including today.

        family_name is passed straight through to calculate_history -
        see its docstring.
        """

        if days < 1:
            raise ValueError(
                "days must be at least 1"
            )

        end_date = date.today()

        start_date = (
            end_date
            - timedelta(days=days - 1)
        )

        return (
            HistoricalWealthAnalytics
            .calculate_history(
                user,
                start_date,
                end_date,
                family_name=family_name,
            )
        )