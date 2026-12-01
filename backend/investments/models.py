import re

from django.core.exceptions import ValidationError
from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone

from users.models import FamilyGroup

from typing import TYPE_CHECKING


class AssetCategory(models.TextChoices):
    STOCK = "STOCK", "Stock"
    MUTUAL_FUND = "MUTUAL_FUND", "Mutual Fund"
    ETF = "ETF", "ETF"
    FIXED_DEPOSIT = "FIXED_DEPOSIT", "Fixed Deposit"
    GOLD = "GOLD", "Gold"
    CASH = "CASH", "Cash"
    REAL_ESTATE = "REAL_ESTATE", "Real Estate"
    BOND = "BOND", "Bond"
    CRYPTO = "CRYPTO", "Cryptocurrency"
    OTHER = "OTHER", "Other"


class Asset(models.Model):
    owner = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="assets")
    family = models.ForeignKey(FamilyGroup, on_delete=models.PROTECT, related_name="assets", null=True, blank=True, db_index=True)
    name = models.CharField(max_length=255)
    category = models.CharField(max_length=30, choices=AssetCategory.choices)
    symbol = models.CharField(max_length=50, blank=True, null=True)
    isin = models.CharField(max_length=20, blank=True, null=True)
    institution = models.CharField(max_length=255, blank=True, null=True)
    currency = models.CharField(max_length=10, default="INR")
    is_active = models.BooleanField(default=True)
    security_master = models.ForeignKey("SecurityMaster", on_delete=models.SET_NULL, blank=True, null=True, related_name="assets")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class TransactionType(models.TextChoices):
    BUY = "BUY", "Buy"
    SELL = "SELL", "Sell"
    SIP = "SIP", "SIP"
    DIVIDEND = "DIVIDEND", "Dividend"
    INTEREST = "INTEREST", "Interest"
    DEPOSIT = "DEPOSIT", "Deposit"
    WITHDRAWAL = "WITHDRAWAL", "Withdrawal"
    BONUS = "BONUS", "Bonus"
    SPLIT = "SPLIT", "Split"
    OTHER = "OTHER", "Other"


class TransactionSource(models.TextChoices):
    EXCEL = "EXCEL", "Excel"
    MANUAL = "MANUAL", "Manual"
    OTHER = "OTHER", "Other"


class Transaction(models.Model):
    owner = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="transactions")
    family = models.ForeignKey(FamilyGroup, on_delete=models.PROTECT, related_name="transactions", null=True, blank=True, db_index=True)
    # Legacy field name retained for DB/API compatibility; the value is the Family Member label.
    family_name = models.CharField(max_length=255, blank=True, null=True)
    portfolio = models.CharField(max_length=255, blank=True, null=True)
    asset_class = models.CharField(max_length=255, blank=True, null=True)
    sub_class = models.CharField(max_length=255, blank=True, null=True)
    asset_name = models.CharField(max_length=255, blank=True, null=True)
    underlying = models.CharField(max_length=255, blank=True, null=True)
    advisors = models.CharField(max_length=255, blank=True, null=True)
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="transactions")

    if TYPE_CHECKING:
        asset_id: int

    transaction_type = models.CharField(max_length=20, choices=TransactionType.choices)
    transaction_date = models.DateField()
    quantity = models.DecimalField(max_digits=20, decimal_places=6, default=0)
    price_per_unit = models.DecimalField(max_digits=20, decimal_places=6, default=0)
    amount = models.DecimalField(max_digits=20, decimal_places=4)
    fees = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    notes = models.TextField(blank=True, null=True)
    source = models.CharField(max_length=20, choices=TransactionSource.choices, default=TransactionSource.MANUAL)
    source_key = models.CharField(max_length=64, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-transaction_date", "-created_at"]
        indexes = [
            models.Index(fields=["family", "source", "source_key"], name="transaction_source_key_idx"),
            models.Index(fields=["owner", "family_name", "asset_class", "sub_class"], name="transaction_hierarchy_idx"),
            models.Index(fields=["family", "asset", "transaction_date"], name="transaction_asset_date_idx"),
            models.Index(fields=["family", "transaction_date"], name="transaction_family_date_idx"),
            models.Index(
                fields=["family", "family_name", "asset", "transaction_date", "created_at", "id"],
                name="tx_family_asset_ord_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["family", "source", "source_key"],
                condition=models.Q(source_key__isnull=False),
                name="unique_transaction_family_source_key",
            )
        ]

    def __str__(self):
        return f"{self.asset.name} - {self.transaction_type} - {self.amount}"


class TransactionEditHistory(models.Model):
    transaction = models.ForeignKey(
        Transaction,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="edit_history",
    )
    owner = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transaction_edit_history",
    )
    family = models.ForeignKey(FamilyGroup, on_delete=models.PROTECT, related_name="transaction_edit_history", null=True, blank=True, db_index=True)
    edited_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transaction_edits_made",
    )
    edited_at = models.DateTimeField(auto_now_add=True)
    old_values = models.JSONField(default=dict)
    new_values = models.JSONField(default=dict)
    changed_fields = models.JSONField(default=list)

    class Meta:
        ordering = ["-edited_at"]
        indexes = [
            models.Index(fields=["owner", "-edited_at"], name="tx_edit_owner_date_idx"),
            models.Index(fields=["transaction", "-edited_at"], name="tx_edit_transaction_date_idx"),
        ]

    def __str__(self):
        transaction_id = self.transaction_id or "deleted"
        return f"Transaction {transaction_id} edited by {self.edited_by.username}"


class TransactionUpload(models.Model):
    STATUS_CHOICES = [
        ("PROCESSING", "Processing"),
        ("COMPLETED", "Completed"),
        ("PARTIAL", "Partial"),
        ("FAILED", "Failed"),
    ]

    owner = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="transaction_uploads")
    family = models.ForeignKey(FamilyGroup, on_delete=models.PROTECT, related_name="transaction_uploads", db_index=True)
    file_name = models.CharField(max_length=255)
    total_rows = models.PositiveIntegerField(default=0)
    imported_rows = models.PositiveIntegerField(default=0)
    failed_rows = models.PositiveIntegerField(default=0)
    duplicate_rows = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="PROCESSING")
    error_message = models.TextField(blank=True, null=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-uploaded_at"]
        indexes = [
            models.Index(fields=["family", "-uploaded_at"], name="tx_upload_family_date_idx"),
            models.Index(fields=["owner", "-uploaded_at"], name="tx_upload_owner_date_idx"),
        ]

    def __str__(self):
        return f"{self.file_name} - {self.uploaded_at}"


class TransactionUploadFailure(models.Model):
    upload = models.ForeignKey(TransactionUpload, on_delete=models.CASCADE, related_name="failures")
    row_number = models.PositiveIntegerField()
    reason = models.TextField()
    field_name = models.CharField(max_length=100, blank=True, null=True)
    row_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["row_number", "id"]
        indexes = [
            models.Index(fields=["upload", "row_number"], name="tx_upload_failure_row_idx"),
        ]

    def __str__(self):
        return f"Upload {self.upload_id} row {self.row_number}: {self.reason}"


class Holding(models.Model):
    owner = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="holdings")
    family = models.ForeignKey(FamilyGroup, on_delete=models.PROTECT, related_name="holdings", null=True, blank=True, db_index=True)
    asset = models.OneToOneField(Asset, on_delete=models.CASCADE, related_name="holding")

    if TYPE_CHECKING:
        asset_id: int

    quantity = models.DecimalField(max_digits=20, decimal_places=6, default=0)
    average_cost = models.DecimalField(max_digits=20, decimal_places=6, default=0)
    invested_value = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    current_price = models.DecimalField(max_digits=20, decimal_places=6, default=0)
    current_value = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    unrealized_pnl = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["asset__name"]

    def __str__(self):
        return f"{self.asset.name} - {self.quantity}"


class PortfolioPosition(models.Model):
    owner = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="portfolio_positions")
    family = models.ForeignKey(FamilyGroup, on_delete=models.PROTECT, related_name="portfolio_positions", null=True, blank=True, db_index=True)
    # Legacy field name retained for DB/API compatibility; the value is the Family Member label.
    family_name = models.CharField(max_length=255)
    portfolio = models.CharField(max_length=255)
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="portfolio_positions")
    quantity = models.DecimalField(max_digits=20, decimal_places=6, default=0)
    average_cost = models.DecimalField(max_digits=20, decimal_places=6, default=0)
    invested_value = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    current_price = models.DecimalField(max_digits=20, decimal_places=6, default=0)
    current_value = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    gain = models.DecimalField(max_digits=20, decimal_places=4, default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["family_name", "portfolio", "asset__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["family", "family_name", "portfolio", "asset"],
                name="unique_portfolio_position",
            )
        ]

    def __str__(self):
        return f"{self.family_name} - {self.portfolio} - {self.asset.name}"


class SecurityMaster(models.Model):
    owner = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="security_masters")
    family = models.ForeignKey(FamilyGroup, on_delete=models.PROTECT, related_name="security_masters", null=True, blank=True, db_index=True)
    isin = models.CharField(max_length=20, blank=True, null=True)
    asset_name = models.CharField(max_length=255)
    sector = models.CharField(max_length=100, blank=True, null=True)
    cap_type = models.CharField(max_length=50, blank=True, null=True)
    amc_name = models.CharField(max_length=255, blank=True, null=True)

    pe_ratio = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    pb_ratio = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    peg_ratio = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    roe = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)

    credit_rating = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        choices=[
            ("SOVEREIGN", "Sovereign"),
            ("AAA", "AAA / AAA+"),
            ("AA", "AA / AA+"),
            ("A_AND_BELOW", "A and Below"),
            ("UNRATED", "Unrated"),
        ],
    )

    ytm = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True, help_text="Yield to Maturity, percent.")
    modified_duration = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True)
    average_maturity = models.DecimalField(max_digits=6, decimal_places=2, blank=True, null=True, help_text="Years.")
    manual_nav_enabled = models.BooleanField(default=False)
    manual_nav = models.DecimalField(max_digits=20, decimal_places=6, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["asset_name"]
        constraints = [
            models.UniqueConstraint(fields=["family", "isin"], name="unique_security_master_family_isin")
        ]

    def __str__(self):
        if self.isin:
            return f"{self.asset_name} ({self.isin})"
        return self.asset_name


class AssetUnderlyingHolding(models.Model):
    """Family-owned underlying holdings uploaded for a portfolio asset."""

    owner = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="asset_underlying_holdings",
    )
    family = models.ForeignKey(
        FamilyGroup,
        on_delete=models.PROTECT,
        related_name="asset_underlying_holdings",
        db_index=True,
    )
    asset = models.ForeignKey(
        Asset,
        on_delete=models.CASCADE,
        related_name="underlying_holdings",
    )
    stock_name = models.CharField(max_length=300)
    isin = models.CharField(max_length=20, blank=True, null=True, db_index=True)
    holding_percentage = models.DecimalField(max_digits=10, decimal_places=4)
    sector = models.CharField(max_length=150, blank=True, null=True)
    cap_type = models.CharField(max_length=50, blank=True, null=True)
    source = models.CharField(max_length=30, default="EXCEL")
    uploaded_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_asset_underlyings",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-holding_percentage", "stock_name"]
        indexes = [
            models.Index(fields=["family", "asset"], name="au_family_asset_idx"),
            models.Index(fields=["asset", "stock_name"], name="au_asset_stock_idx"),
            models.Index(fields=["family", "stock_name"], name="au_family_stock_idx"),
        ]

    def __str__(self):
        return f"{self.asset.name} - {self.stock_name} - {self.holding_percentage}%"


class SecurityAlias(models.Model):
    """An explicitly approved, family-scoped alternate security name."""

    family = models.ForeignKey(FamilyGroup, on_delete=models.PROTECT, related_name="security_aliases", db_index=True)
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="approved_security_aliases")
    alias = models.CharField(max_length=255)
    normalized_alias = models.CharField(max_length=255, editable=False)
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="approved_security_aliases")
    approved_at = models.DateTimeField(default=timezone.now)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["normalized_alias"]
        constraints = [
            models.UniqueConstraint(fields=["family", "normalized_alias"], name="sec_alias_family_norm_uniq"),
        ]
        indexes = [
            models.Index(fields=["family", "is_active"], name="sec_alias_family_active_idx"),
        ]

    @staticmethod
    def normalize(value):
        """Normalize common legal-name variants without matching substrings."""
        token_aliases = {
            "LTD": "LIMITED",
            "LIMITED": "LIMITED",
            "IND": "INDUSTRIES",
            "INDS": "INDUSTRIES",
            "INDUSTRY": "INDUSTRIES",
            "INDUSTRIES": "INDUSTRIES",
        }
        tokens = re.findall(r"[A-Z0-9]+", str(value or "").upper())
        normalized_tokens = [token_aliases.get(token, token) for token in tokens]
        # A terminal Ltd/Limited is a legal suffix, not part of the security's
        # distinguishing name. Ignore it so uploaded names without the suffix
        # can match the same canonical Security Master entry.
        if normalized_tokens and normalized_tokens[-1] == "LIMITED":
            normalized_tokens.pop()
        return "".join(normalized_tokens)

    def save(self, *args, **kwargs):
        self.alias = str(self.alias or "").strip()
        self.normalized_alias = self.normalize(self.alias)
        if self.asset_id and self.family_id and not Asset.objects.filter(id=self.asset_id, family_id=self.family_id).exists():
            raise ValueError("Security aliases must reference an Asset in the same family.")
        super().save(*args, **kwargs)

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.asset_id and self.family_id and self.asset.family_id != self.family_id:
            raise ValidationError("Security aliases must reference an Asset in the same family.")
        if not self.normalized_alias:
            raise ValidationError("Alias must contain at least one letter or number.")

    def __str__(self):
        return f"{self.alias} → {self.asset.name}"


class SecurityIdentityResolutionLog(models.Model):
    """Append-only audit event for new security identity resolution activity."""

    class Status(models.TextChoices):
        MATCHED = "MATCHED", "Matched"
        UNRESOLVED = "UNRESOLVED", "Unresolved"
        AMBIGUOUS = "AMBIGUOUS", "Ambiguous"
        CONFLICT = "CONFLICT", "Conflict"

    class MatchMethod(models.TextChoices):
        ISIN = "ISIN", "ISIN"
        APPROVED_ALIAS = "APPROVED_ALIAS", "Approved alias"
        NORMALIZED_NAME = "NORMALIZED_NAME", "Normalized name"
        NONE = "NONE", "No match"
        USER_REVIEW = "USER_REVIEW", "User review"

    family = models.ForeignKey(FamilyGroup, on_delete=models.PROTECT, related_name="security_identity_resolution_logs", db_index=True)
    upload = models.ForeignKey("TransactionUpload", on_delete=models.SET_NULL, null=True, blank=True, related_name="security_identity_resolution_logs")
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="security_identity_resolution_logs")
    row_number = models.PositiveIntegerField()
    input_asset_name = models.CharField(max_length=255, blank=True, default="")
    input_underlying = models.CharField(max_length=255, blank=True, default="")
    input_isin = models.CharField(max_length=20, blank=True, default="")
    canonical_name = models.CharField(max_length=255, blank=True, default="")
    resolved_asset = models.ForeignKey(Asset, on_delete=models.SET_NULL, null=True, blank=True, related_name="security_identity_resolution_logs")
    match_method = models.CharField(max_length=20, choices=MatchMethod.choices, default=MatchMethod.NONE)
    status = models.CharField(max_length=20, choices=Status.choices)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["family", "-created_at"], name="sec_res_family_date_idx"),
            models.Index(fields=["upload", "row_number"], name="sec_res_upload_row_idx"),
        ]

    def __str__(self):
        return f"{self.status}: {self.input_asset_name} → {self.canonical_name}"

class SecurityIdentifierMapping(models.Model):
    """Temporal, source-backed identifier history for an Asset identity.

    Pending evidence is never used for automatic resolution. Records are
    append-only in normal discovery; a changed interval is a new evidence row.
    """
    class IdentifierType(models.TextChoices):
        ISIN = "ISIN", "ISIN"
        NSE_SYMBOL = "NSE_SYMBOL", "NSE symbol"
        BSE_SYMBOL = "BSE_SYMBOL", "BSE symbol"
        DEPOSITORY_ISIN = "DEPOSITORY_ISIN", "Depository ISIN"

    class VerificationStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        VERIFIED = "VERIFIED", "Verified"
        REJECTED = "REJECTED", "Rejected"
        CONFLICT = "CONFLICT", "Conflict"

    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="identifier_mappings")
    security_master = models.ForeignKey(SecurityMaster, on_delete=models.SET_NULL, null=True, blank=True, related_name="identifier_mappings")
    identifier_type = models.CharField(max_length=24, choices=IdentifierType.choices)
    identifier_value = models.CharField(max_length=100)
    exchange = models.CharField(max_length=16, blank=True, default="")
    valid_from = models.DateField(null=True, blank=True)
    valid_to = models.DateField(null=True, blank=True)
    source = models.CharField(max_length=80)
    source_reference = models.URLField(max_length=1500)
    source_document_hash = models.CharField(max_length=64, blank=True, default="")
    discovered_at = models.DateTimeField(auto_now_add=True)
    verification_status = models.CharField(max_length=16, choices=VerificationStatus.choices, default=VerificationStatus.PENDING)
    confidence = models.DecimalField(max_digits=5, decimal_places=4, default=0)
    evidence = models.JSONField(default=dict, blank=True)
    discovered_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="discovered_security_identifiers")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["identifier_type", "identifier_value"]
        constraints = [
            models.UniqueConstraint(fields=["asset", "identifier_type", "identifier_value", "valid_from", "source"], name="sec_ident_asset_source_uniq"),
            models.CheckConstraint(condition=models.Q(valid_to__isnull=True) | models.Q(valid_from__isnull=True) | models.Q(valid_to__gte=models.F("valid_from")), name="sec_ident_dates_ordered"),
        ]
        indexes = [
            models.Index(fields=["identifier_type", "identifier_value"], name="sec_ident_lookup_idx"),
            models.Index(fields=["asset", "valid_from", "valid_to"], name="sec_ident_asset_dates_idx"),
            models.Index(fields=["verification_status", "discovered_at"], name="sec_ident_review_idx"),
            models.Index(fields=["exchange", "identifier_type", "identifier_value"], name="sec_ident_exchange_idx"),
        ]

    def __str__(self):
        return f"{self.identifier_type}:{self.identifier_value} → {self.asset}"


class SecurityIdentityDiscoveryCheckpoint(models.Model):
    """Provider/scope checkpoint used to make discovery resumable."""
    provider = models.CharField(max_length=80)
    scope = models.CharField(max_length=255, default="global")
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_window_start = models.DateField(null=True, blank=True)
    last_window_end = models.DateField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "scope"], name="sec_ident_checkpoint_uniq"),
        ]

class SecurityIdentifierMapping(models.Model):
    """Temporal, source-backed identifier history for an Asset identity.

    Pending evidence is never used for automatic resolution. Records are
    append-only in normal discovery; a changed interval is a new evidence row.
    """
    class IdentifierType(models.TextChoices):
        ISIN = "ISIN", "ISIN"
        NSE_SYMBOL = "NSE_SYMBOL", "NSE symbol"
        BSE_SYMBOL = "BSE_SYMBOL", "BSE symbol"
        DEPOSITORY_ISIN = "DEPOSITORY_ISIN", "Depository ISIN"

    class VerificationStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        VERIFIED = "VERIFIED", "Verified"
        REJECTED = "REJECTED", "Rejected"
        CONFLICT = "CONFLICT", "Conflict"

    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="identifier_mappings")
    security_master = models.ForeignKey(SecurityMaster, on_delete=models.SET_NULL, null=True, blank=True, related_name="identifier_mappings")
    identifier_type = models.CharField(max_length=24, choices=IdentifierType.choices)
    identifier_value = models.CharField(max_length=100)
    exchange = models.CharField(max_length=16, blank=True, default="")
    valid_from = models.DateField(null=True, blank=True)
    valid_to = models.DateField(null=True, blank=True)
    source = models.CharField(max_length=80)
    source_reference = models.URLField(max_length=1500)
    source_document_hash = models.CharField(max_length=64, blank=True, default="")
    discovered_at = models.DateTimeField(auto_now_add=True)
    verification_status = models.CharField(max_length=16, choices=VerificationStatus.choices, default=VerificationStatus.PENDING)
    confidence = models.DecimalField(max_digits=5, decimal_places=4, default=0)
    evidence = models.JSONField(default=dict, blank=True)
    discovered_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="discovered_security_identifiers")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["identifier_type", "identifier_value"]
        constraints = [
            models.UniqueConstraint(fields=["asset", "identifier_type", "identifier_value", "valid_from", "source"], name="sec_ident_asset_source_uniq"),
            models.CheckConstraint(condition=models.Q(valid_to__isnull=True) | models.Q(valid_from__isnull=True) | models.Q(valid_to__gte=models.F("valid_from")), name="sec_ident_dates_ordered"),
        ]
        indexes = [
            models.Index(fields=["identifier_type", "identifier_value"], name="sec_ident_lookup_idx"),
            models.Index(fields=["asset", "valid_from", "valid_to"], name="sec_ident_asset_dates_idx"),
            models.Index(fields=["verification_status", "discovered_at"], name="sec_ident_review_idx"),
            models.Index(fields=["exchange", "identifier_type", "identifier_value"], name="sec_ident_exchange_idx"),
        ]

    def __str__(self):
        return f"{self.identifier_type}:{self.identifier_value} → {self.asset}"


class SecurityIdentityDiscoveryCheckpoint(models.Model):
    """Provider/scope checkpoint used to make discovery resumable."""
    provider = models.CharField(max_length=80)
    scope = models.CharField(max_length=255, default="global")
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_window_start = models.DateField(null=True, blank=True)
    last_window_end = models.DateField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["provider", "scope"], name="sec_ident_checkpoint_uniq"),
        ]


class SecurityIdentifierRelationship(models.Model):
    """Reviewed relationship between two identifiers, distinct from identity itself."""

    class RelationshipType(models.TextChoices):
        IDENTIFIER_CHANGE = "IDENTIFIER_CHANGE", "Identifier change"
        FACE_VALUE_SUBDIVISION = "FACE_VALUE_SUBDIVISION", "Face-value subdivision"
        MERGER = "MERGER", "Merger"
        DEMERGER = "DEMERGER", "Demerger"
        SPIN_OFF = "SPIN_OFF", "Spin-off"
        SECURITY_CONVERSION = "SECURITY_CONVERSION", "Security conversion"
        NAME_CHANGE = "NAME_CHANGE", "Name change"

    class ReviewStatus(models.TextChoices):
        PENDING = "PENDING", "Pending review"
        VERIFIED = "VERIFIED", "Verified"
        REJECTED = "REJECTED", "Rejected"
        CONFLICT = "CONFLICT", "Conflict"

    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="identifier_relationships")
    from_identifier = models.CharField(max_length=100)
    to_identifier = models.CharField(max_length=100)
    identifier_type = models.CharField(max_length=24, choices=SecurityIdentifierMapping.IdentifierType.choices, default="ISIN")
    relationship_type = models.CharField(max_length=32, choices=RelationshipType.choices)
    effective_date = models.DateField(null=True, blank=True)
    conversion_numerator = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    conversion_denominator = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    review_status = models.CharField(max_length=16, choices=ReviewStatus.choices, default=ReviewStatus.PENDING)
    source = models.CharField(max_length=80)
    source_reference = models.URLField(max_length=1500)
    source_document_hash = models.CharField(max_length=64, blank=True, default="")
    evidence = models.JSONField(default=dict, blank=True)
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_identifier_relationships")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-effective_date", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["asset", "identifier_type", "from_identifier", "to_identifier", "relationship_type", "effective_date"],
                name="sec_ident_rel_edge_uniq",
            ),
            models.CheckConstraint(
                condition=~models.Q(from_identifier=models.F("to_identifier")),
                name="sec_ident_rel_distinct_ids",
            ),
            models.CheckConstraint(
                condition=(models.Q(conversion_numerator__isnull=True, conversion_denominator__isnull=True)
                           | models.Q(conversion_numerator__gt=0, conversion_denominator__gt=0)),
                name="sec_ident_rel_positive_ratio",
            ),
        ]
        indexes = [
            models.Index(fields=["from_identifier", "to_identifier"], name="sec_ident_rel_pair_idx"),
            models.Index(fields=["review_status", "effective_date"], name="sec_ident_rel_review_idx"),
        ]

    def clean(self):
        super().clean()
        if self.from_identifier and self.from_identifier == self.to_identifier:
            raise ValidationError("An identifier relationship must connect two different identifiers.")
        if bool(self.conversion_numerator) != bool(self.conversion_denominator):
            raise ValidationError("Both conversion numerator and denominator must be supplied together.")
        if self.conversion_numerator is not None and (self.conversion_numerator <= 0 or self.conversion_denominator <= 0):
            raise ValidationError("Conversion ratio values must be positive.")

    def __str__(self):
        return f"{self.from_identifier} → {self.to_identifier} ({self.relationship_type})"




class PendingRestructuring(models.Model):
    """A merger or demerger found in an upload, held until the user approves it.

    The upload rows (*Merger/*Merged, *DeMerger/*DeMerger (New)) are corporate
    actions, not transactions. They are kept here, untouched, and nothing is
    created from them until ``review_restructurings --approve`` is run.
    """

    KIND_CHOICES = [("MERGER", "Merger"), ("DEMERGER", "Demerger")]
    STATUS_CHOICES = [("PENDING", "Pending review"), ("APPLIED", "Applied"), ("REJECTED", "Rejected")]

    family = models.ForeignKey(FamilyGroup, on_delete=models.PROTECT, related_name="pending_restructurings")
    owner = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="pending_restructurings")
    upload = models.ForeignKey(TransactionUpload, on_delete=models.SET_NULL, null=True, blank=True, related_name="pending_restructurings")
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="PENDING")
    event_date = models.DateField()
    family_name = models.CharField(max_length=255, blank=True, default="")
    asset_name = models.CharField(max_length=255, blank=True, default="")
    legs = models.JSONField(default=list)
    source_key = models.CharField(max_length=64)
    applied_transaction_ids = models.JSONField(default=list, blank=True)
    notes = models.TextField(blank=True, default="")
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_restructurings")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["event_date", "id"]
        constraints = [
            models.UniqueConstraint(fields=["family", "source_key"], name="unique_pending_restructuring_source"),
        ]
        indexes = [models.Index(fields=["family", "status"], name="pend_restruct_status_idx")]

    def clean(self):
        super().clean()
        if not self.legs:
            raise ValidationError("A restructuring needs at least one leg.")

    def __str__(self):
        return f"{self.kind} {self.event_date} {self.asset_name} ({self.status})"
