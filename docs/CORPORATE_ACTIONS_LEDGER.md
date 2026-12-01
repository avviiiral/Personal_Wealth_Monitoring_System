# Corporate-action reconciliation and position ledger

## Processing model

Corporate-action discovery is separate from portfolio mutation. Exchange events and uploaded-transaction history are reconciled into per-position proposals. A proposal must be reviewed in the Corporate Actions UI before its ledger entries are applied.

The position ledger is the source of accepted corporate-action adjustments. Portfolio holding, position and analytics services consume those accepted ledger entries; they do not infer an adjustment merely because an event was discovered.

## After transaction uploads

The transaction-upload view invokes the existing post-import corporate-action scan hook after a successful import. Merger and demerger rows that the importer identifies as restructuring rows are held in `PendingRestructuring` for explicit review rather than being treated as ordinary transactions.

For a retrospective scan of transactions already in the database, run a read-only dry run first:

```powershell
cd backend
python manage.py reconcile_uploaded_corporate_actions --dry-run
```

The command supports these filters:

- `--since YYYY-MM-DD` and `--until YYYY-MM-DD`
- repeatable `--owner-id ID`, `--family-id ID`, and `--asset-id ID`
- `--source db|nse|feed|filings|all` (default: `all`)
- `--report-json PATH`

Example for stored events and one family:

```powershell
python manage.py reconcile_uploaded_corporate_actions --source db --family-id 3 --dry-run
```

After reviewing the dry-run output, omit `--dry-run` to persist discovered events, per-position proposals and review notifications:

```powershell
python manage.py reconcile_uploaded_corporate_actions --source db --family-id 3
```

**This command does not create adjustment transactions or change holdings.** It creates proposals for review. Accepting or rejecting a proposal in the Corporate Actions UI is the explicit decision point. Accepted proposals are then recorded through the ledger workflow.

## Restructuring rows from uploads

Use the dedicated command to inspect pending merger/demerger rows:

```powershell
python manage.py review_restructurings --help
```

This review flow is distinct from the exchange-event reconciliation page. Do not assume an uploaded restructuring row has been applied merely because it was detected or held for review.

## Migration dependencies

The ledger migration depends on:

- `investments.0111_repair_mutual_fund_categories`
- `investments.0112_pendingrestructuring`
- `users.0007_global_tax_setting_constraint`

The corporate-actions ledger migration includes `resulting_security_name` together with the ledger and reconciliation fields. It is intentionally the single `corporate_actions.0004` migration on this branch; do not add the separate `0004_corporateaction_resulting_security_name` migration alongside it.
