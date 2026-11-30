# PWMS Automatic Market Price Scheduler

Windows Task Scheduler setup for automatic market-price refreshes.

## What it does

The scheduled task runs `python manage.py update_market_prices` once every hour. This refreshes STOCK, ETF, BOND and SGB prices without manual commands. Mutual-fund NAVs are not part of this command; the Django server refreshes them itself (investment AMFI scheduler, every 30 minutes).

It deliberately does **not** run the full `run_scheduled_refresh` pipeline every hour, because that pipeline also performs news, corporate actions, Watch List, SIP and other external-data work.

While Django is running, its own in-process market-price scheduler already refreshes every 15 minutes. The hourly task is most useful when the web server is not running.

## Files

| File | Role |
| --- | --- |
| `register_market_price_scheduler.ps1` | Creates or replaces the scheduled task. |
| `run_market_price_refresh.ps1` | What the task runs. It finds `backend\venv\Scripts\python.exe` (and stops with an error if it is missing), runs `manage.py update_market_prices` from `backend\`, appends the output to `backend\logs\scheduled_market_price_refresh.log`, and exits with the command's exit code. |

## Setup

From the repository root in PowerShell:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\windows\register_market_price_scheduler.ps1
```

The setup script locates the repository from its own path and creates or replaces the Windows Scheduled Task `PWMS-Market-Price-Refresh`:

- The task runs `run_market_price_refresh.ps1` with `powershell.exe -NoProfile -ExecutionPolicy Bypass`.
- The first run is one minute after registration, then the task repeats every hour. The script also starts the task once immediately.
- A missed run starts as soon as the machine is available (`StartWhenAvailable`).
- A run is stopped after 30 minutes, and a new run is skipped while one is still running.
- It is registered for the current user without a stored password, so Windows runs it only while that user is signed in.

Create the backend virtual environment (`backend\venv`) before registering; the task fails without it.

## Verify

```powershell
Get-ScheduledTask -TaskName "PWMS-Market-Price-Refresh"
Get-ScheduledTaskInfo -TaskName "PWMS-Market-Price-Refresh"
```

Task output is written to `backend\logs\scheduled_market_price_refresh.log`.

## Run now

```powershell
Start-ScheduledTask -TaskName "PWMS-Market-Price-Refresh"   # through Task Scheduler
.\scripts\windows\run_market_price_refresh.ps1                # directly, same command and log
```

## Remove

```powershell
Unregister-ScheduledTask -TaskName "PWMS-Market-Price-Refresh" -Confirm:$false
```

On PostgreSQL, `update_market_prices` uses the `pwms_refresh_pipeline` advisory lock. If the web server's refresh is running at that moment, the task run exits without doing anything.
