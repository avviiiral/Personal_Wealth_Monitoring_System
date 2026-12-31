# PWMS frontend

Angular 21 single-page application for the Personal Wealth Monitoring System. It uses standalone components with lazy-loaded routes, Chart.js through `ng2-charts`, and ExcelJS/jsPDF for browser-side exports. It talks to the Django backend only through relative `/api/...` URLs.

See the [project README](../README.md) for the architecture, and [commands.md](../commands.md) for every command in the repository.

## Requirements

- Node.js `^20.19`, `^22.12` or `>=24` (Angular CLI 21.2 requirement). CI uses Node 22.
- npm. `package.json` declares `npm@11.12.1` in `packageManager`.
- The backend running on `http://localhost:8000` for local development.

## Install

```bash
npm ci        # exact versions from package-lock.json (what CI uses)
npm install   # alternative; may update package-lock.json
```

You don't need a global Angular CLI. Use the npm scripts, or `npx ng ...`.

## npm scripts

| Command | What it does |
| --- | --- |
| `npm start` | `ng serve` with the `development` configuration on `http://localhost:4200`. `proxy.conf.json` forwards every `/api` request to `http://localhost:8000`. |
| `npm start -- --port 4300` | Same, on another port. |
| `npm run build` | `ng build` with the default `production` configuration: optimised, hashed file names, `environment.prod.ts` swapped in. Output: `dist/frontend/browser/`. |
| `npm run build -- --configuration development` | Unoptimised build with source maps. |
| `npm run watch` | `ng build --watch --configuration development`. Rebuilds on change; does not start a server. |
| `npm test -- --watch=false` | Runs the Vitest unit tests once through `@angular/build:unit-test` (jsdom), as CI does. |
| `npm run ng -- <args>` | Runs any Angular CLI command, for example `npm run ng -- version`. |
| `npm run serve:ssr:frontend` | Not usable: `angular.json` does not enable server-side rendering, so no `dist/frontend/server/server.mjs` is built. |

The production build fails if the initial bundle exceeds 2 MB or any component stylesheet exceeds 27 kB (`angular.json` budgets).

## API address

`src/environments/environment.ts` (development) and `src/environments/environment.prod.ts` (production build) both set `apiUrl: ''`, so services call same-origin `/api/...` paths.

- **Development.** `ng serve` proxies `/api` to Django, so the browser only uses `http://localhost:4200`. Don't mix `localhost` and `127.0.0.1`, because they are different origins for cookies and CSRF.
- **Production.** Serve `dist/frontend/browser/` and `/api/` from the same origin, for example nginx forwarding `/api/` to Django. If the backend must live on another origin, set `apiUrl` in `environment.prod.ts` before building, and add the frontend origin to `CORS_ALLOWED_ORIGINS` and `CSRF_TRUSTED_ORIGINS` in `backend/.env`.

## Code layout

| Path | Contents |
| --- | --- |
| `src/app/` | `app.config.ts`, `app.routes.ts`, layout (shell, header, sidebar), MIS report and corporate-actions services |
| `src/core/` | `auth.guard.ts` and the API/state services (`*-api.service.ts`, `rbac.service.ts`, `theme.service.ts`, …) |
| `src/features/` | One folder per screen: dashboard, portfolio, mis-report, reports, holding-reports, downloads, liquid-position, analytics, corporate-actions, portfolio-news, watch-list, mf-intelligence, ai-chat, settings, login |
| `src/shared/` | Toast and placeholder components |
| `public/` | `favicon.ico`, `push-sw.js` (Web Push service worker), `sitemap.xml` |

Unit tests live next to the code as `*.spec.ts`: the app shell, analytics, portfolio, watch-list, and mf-intelligence (component and utilities).

## Formatting

`prettier` is a dev dependency, configured in `.prettierrc`:

```bash
npx prettier --check "src/**/*.{ts,html,scss}"
npx prettier --write <file>
```

CI does not run Prettier, and the existing code is not fully formatted (`--check` reports about 75 files), so format only the files you change.
