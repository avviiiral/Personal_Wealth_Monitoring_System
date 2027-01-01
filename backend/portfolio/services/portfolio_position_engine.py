from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from corporate_actions.position_adjustment import (
    calculate_position_with_actions,
    confirmed_ratio_actions,
)

from investments.models import (
    Asset,
    PortfolioPosition,
    Transaction,
    TransactionType,
)
from market_data.models import DataSource, MarketPrice


class PortfolioPositionEngine:

    ZERO = Decimal("0")

    @staticmethod
    def get_transactions(
        family,
        family_name,
        portfolio,
        asset,
        as_of_date=None,
    ):
        queryset = Transaction.objects.filter(
            family=family,
            family_name=family_name,
            portfolio=portfolio,
            asset=asset,
        )
        if as_of_date is not None:
            queryset = queryset.filter(transaction_date__lte=as_of_date)
        return (
            queryset
            .order_by(
                "transaction_date",
                "created_at",
                "id",
            )
        )

    @classmethod
    def calculate_position(
        cls,
        family,
        family_name,
        portfolio,
        asset,
        as_of_date=None,
    ):
        quantity = cls.ZERO
        invested_value = cls.ZERO

        transactions = cls.get_transactions(
            family=family,
            family_name=family_name,
            portfolio=portfolio,
            asset=asset,
            as_of_date=as_of_date,
        )

        actions = confirmed_ratio_actions(
            asset=asset,
            owner=asset.owner,
            as_of_date=as_of_date,
        )
        if actions:
            return calculate_position_with_actions(transactions, actions)

        # Optimize the common BUY/SIP-only case with a single SQL
        # aggregation. Positions containing SELL/BONUS/SPLIT still use
        # the existing ordered transaction logic unchanged.
        has_adjustments = transactions.exclude(
            transaction_type__in=(
                TransactionType.BUY,
                TransactionType.SIP,
            )
        ).exists()
        if not has_adjustments:
            totals = transactions.aggregate(
                quantity=Sum("quantity"),
                invested_value=Sum("amount"),
            )
            quantity = totals["quantity"] or cls.ZERO
            invested_value = totals["invested_value"] or cls.ZERO
            average_cost = (
                invested_value / quantity
                if quantity > 0
                else cls.ZERO
            )
            return {
                "quantity": quantity,
                "invested_value": invested_value,
                "average_cost": average_cost,
            }

        return cls.calculate_position_from_transactions(list(transactions))

    @classmethod
    def calculate_position_from_transactions(cls, transactions):
        """Calculate a position from an already-loaded, ordered transaction list."""
        quantity = cls.ZERO
        invested_value = cls.ZERO
        has_adjustments = any(
            tx.transaction_type not in (TransactionType.BUY, TransactionType.SIP)
            for tx in transactions
        )
        if not has_adjustments:
            quantity = sum((tx.quantity or cls.ZERO for tx in transactions), cls.ZERO)
            invested_value = sum((tx.amount or cls.ZERO for tx in transactions), cls.ZERO)
            average_cost = invested_value / quantity if quantity > 0 else cls.ZERO
            return {
                "quantity": quantity,
                "invested_value": invested_value,
                "average_cost": average_cost,
            }

        for tx in transactions:
            tx_quantity = tx.quantity or cls.ZERO
            tx_amount = tx.amount or cls.ZERO

            if tx.transaction_type in (TransactionType.BUY, TransactionType.SIP):
                if tx_quantity > 0:
                    quantity += tx_quantity
                if tx_amount > 0:
                    invested_value += tx_amount
            elif tx.transaction_type == TransactionType.SELL:
                if tx_quantity <= 0 or quantity <= 0:
                    continue
                average_cost = invested_value / quantity if quantity > 0 else cls.ZERO
                sell_quantity = min(tx_quantity, quantity)
                quantity -= sell_quantity
                invested_value -= average_cost * sell_quantity
                if quantity <= 0:
                    quantity = cls.ZERO
                    invested_value = cls.ZERO
            elif tx.transaction_type == TransactionType.BONUS:
                if tx_quantity > 0:
                    quantity += tx_quantity
            elif tx.transaction_type == TransactionType.SPLIT:
                if tx_quantity != 0:
                    quantity += tx_quantity
                    if quantity <= 0:
                        quantity = cls.ZERO
                        invested_value = cls.ZERO

        average_cost = invested_value / quantity if quantity > 0 else cls.ZERO
        return {
            "quantity": quantity,
            "invested_value": invested_value,
            "average_cost": average_cost,
        }

    @staticmethod
    def get_latest_price(asset):
        """
        Return the effective current price for an asset.

        Manual prices are explicit user overrides and must always take
        precedence over automatically collected market prices, even when
        the automatic quote has a newer date.

        This mirrors HoldingCalculationEngine.get_effective_price() so
        persisted PortfolioPosition rows cannot diverge from Holding rows.
        """
        manual_price = (
            MarketPrice.objects
            .filter(
                asset=asset,
                source=DataSource.MANUAL,
            )
            .order_by(
                "-date",
                "-id",
            )
            .first()
        )

        if manual_price is not None:
            return manual_price

        return (
            MarketPrice.objects
            .filter(asset=asset)
            .exclude(source=DataSource.MANUAL)
            .order_by(
                "-date",
                "-id",
            )
            .first()
        )

    @classmethod
    @transaction.atomic
    def rebuild_position(
        cls,
        family_name,
        portfolio,
        asset,
        family=None,
    ):
        family = family or asset.family

        if family is None:
            raise ValueError(
                "Portfolio positions require a family."
            )

        position = cls.calculate_position(
            family=family,
            family_name=family_name,
            portfolio=portfolio,
            asset=asset,
        )

        quantity = position["quantity"]
        invested_value = position["invested_value"]
        average_cost = position["average_cost"]

        latest_price = cls.get_latest_price(asset)
        if latest_price:
            current_price = latest_price.close_price
            current_value = quantity * current_price
        else:
            # No usable market price: carry the position at cost (value =
            # invested amount, gain = 0) until a price is entered manually.
            current_price = average_cost
            current_value = invested_value
        gain = current_value - invested_value

        portfolio_position, _ = (
            PortfolioPosition.objects
            .update_or_create(
                family=family,
                family_name=family_name,
                portfolio=portfolio,
                asset=asset,
                defaults={
                    "owner": None,
                    "quantity": quantity,
                    "average_cost": average_cost,
                    "invested_value": invested_value,
                    "current_price": current_price,
                    "current_value": current_value,
                    "gain": gain,
                },
            )
        )

        return portfolio_position

    @classmethod
    def rebuild_all_for_family(cls, family):
        """
        Rebuild all portfolio positions for a specific family.

        This avoids coupling a data mutation to the editor's
        currently selected family.
        """
        if family is None:
            return []

        # ``order_by()`` clears Transaction.Meta.ordering. Without it the
        # ordering columns are added to SELECT DISTINCT, every transaction
        # looks unique and each position is rebuilt once per transaction.
        combinations = list(
            Transaction.objects
            .filter(family=family)
            .order_by()
            .values(
                "family_name",
                "portfolio",
                "asset_id",
            )
            .distinct()
        )

        assets_by_id = Asset.objects.in_bulk(
            {combination["asset_id"] for combination in combinations}
        )

        positions = []

        for combination in combinations:
            asset = assets_by_id[combination["asset_id"]]

            position = cls.rebuild_position(
                family=family,
                family_name=combination["family_name"],
                portfolio=combination["portfolio"],
                asset=asset,
            )
            positions.append(position)

        return positions
    
    @classmethod
    def rebuild_all_for_user(cls, user):
        """
        Backward-compatible user-scoped rebuild.

        Existing transaction flows depend on the caller's active
        family. Manual-price editing uses rebuild_all_for_family()
        instead so an editor's active family does not control the
        asset owner's position rebuild.
        """
        from users.permissions import require_active_family

        family = require_active_family(user)
        return cls.rebuild_all_for_family(family)
