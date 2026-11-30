## Summary

<!-- Briefly describe what this pull request changes. -->

## Why

<!-- Explain the problem or requirement this change addresses. -->

## Changes Made

- 
- 
- 

## Affected Areas

- [ ] Backend
- [ ] Frontend
- [ ] Database / Migration
- [ ] API
- [ ] Authentication
- [ ] Authorization / RBAC
- [ ] Family / Data Scope
- [ ] Portfolio
- [ ] Transactions
- [ ] Holdings
- [ ] XIRR / CAGR
- [ ] P&L
- [ ] Asset Allocation
- [ ] Mutual Funds
- [ ] SIP
- [ ] Watchlist
- [ ] MF Intelligence
- [ ] MIS Report / Liquid Position
- [ ] Corporate Actions
- [ ] Reports / Downloads
- [ ] AI
- [ ] Portfolio News / Exchange Filings
- [ ] Background schedulers / management commands
- [ ] Documentation
- [ ] Tests
- [ ] Configuration

## Financial Calculation Changes

<!-- If this PR changes financial calculations, explain exactly what changed and why. -->

- [ ] No financial calculations changed.
- [ ] Financial calculations changed and are described below.

### Calculation Details

<!-- Explain the calculation changes, assumptions, inputs, and expected behavior. -->

## Security / Authorization

- [ ] No security or authorization behavior changed.
- [ ] Authorization changes are covered by tests.
- [ ] Family/user data isolation has been verified.
- [ ] No secrets or credentials were added.

### Security Details

<!-- Describe any security or permission-related changes. -->

## Testing

### Backend

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
```

Result:

```text

```

### Frontend

```bash
npm test -- --watch=false
npm run build
```

Result:

```text

```

### Additional Testing

<!-- Describe any manual testing performed. -->

- 

## Database Changes

- [ ] No database changes.
- [ ] Migration added.
- [ ] Existing data compatibility verified.

## API Changes

- [ ] No API changes.
- [ ] New endpoint added.
- [ ] Existing endpoint modified.
- [ ] API response/request structure changed.

## UI Changes

- [ ] No UI changes.
- [ ] UI changed.
- [ ] Dark mode verified.
- [ ] Light mode verified.
- [ ] Responsive behavior verified.

## Screenshots

<!-- Add screenshots or screen recordings for UI changes. -->

## Documentation

- [ ] No documentation changes required.
- [ ] README updated.
- [ ] SETUP updated.
- [ ] commands.md updated (new or changed commands).
- [ ] Other documentation updated.

## Regression Check

- [ ] Existing functionality was checked.
- [ ] Existing tests pass.
- [ ] No unrelated behavior was intentionally changed.
- [ ] Error handling was checked.
- [ ] Loading states were checked where applicable.

## Final Checklist

- [ ] Code follows the existing project structure.
- [ ] No hard-coded changing market/financial data was introduced.
- [ ] No real personal financial data is included.
- [ ] No secrets, API keys, passwords, or tokens are committed.
- [ ] Backend authorization is enforced independently of frontend visibility.
- [ ] Family/user data scope has been preserved.
- [ ] Relevant tests have been added or updated.
- [ ] Documentation has been updated where necessary.
