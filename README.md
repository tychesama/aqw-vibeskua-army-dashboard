# Ultra Rare Monitor

A lightweight, self-hosted dashboard for [VibeSkua](https://github.com/NinjaXz/VibeSkua) Army Control. Monitor Windows workers in a browser, including workers in Headless Mode, without opening each tab or relying on Discord. It uses FastAPI and plain HTML, CSS, and JavaScript. No database, cloud service, or changes to VibeSkua are required.

## Quick start on Windows

1. Install Python 3.10 or later. Start VibeSkua with Remote Control Server enabled and open your Army tabs.
2. As the same Windows user, run `start-dashboard.cmd`. It creates a project-local virtual environment and installs the dependencies on first launch.
3. Open `http://127.0.0.1:8765/` in Windows. Leave the launcher running while monitoring; Ctrl+C stops only the dashboard.

## Launchers

| Launcher | Use |
| --- | --- |
| `start-dashboard.cmd` | Local Windows viewing. Add `commands` to enable confirmed game actions with a separate dashboard passphrase. |
| `start-vm-dashboard.cmd VM_IP [PORT] [TRUSTED_HOST_IP] [logs\|no-logs]` | View from the host over a private VM network. Port defaults to `8088`. Set `TRUSTED_HOST_IP` only if that host should be allowed to reset logs or the baseline. |
| `start-laptop-phone.cmd` | View from one approved phone on the laptop's private Wi-Fi. The launcher asks before changing the phone-scoped Windows Firewall rule. Pass `--no-logs` to disable log capture. |
| `reset-monitor-logs.cmd` | Queue a local log reset without starting the dashboard or resetting performance. |
| `bash start-phone-relay.sh PHONE_IPV4 VM_IPV4` | On Fedora, relay the VM dashboard to one phone using a temporary firewalld rule. It does not relay resets or commands. |

HTTP network profiles do not enable game commands. Restrict HTTP dashboard access to trusted private networks and clients. Do not expose VibeSkua's native listener or forward either service through your router. If the default dashboard port is in use, choose a free port rather than sharing it with the native listener. The Fedora phone relay expects the VM dashboard on port 8088.

### Private HTTPS with a browser password prompt

```powershell
.\start-dashboard.cmd commands --site monitor.example.com --host PRIVATE_IP --port 443 --cert CERT_PEM --key KEY_PEM
```

Replace the hostname and placeholders with your own settings. The hostname must resolve to the collector on your private network, and the TLS certificate must cover it and be trusted by your devices. Use username `monitor` and the separate site password entered at launch. The login protects the page and API. Game actions still require their own passphrase and explicit confirmation. Keep this service on a private LAN or VPN; it is not intended for direct internet exposure. The launcher does not provision DNS, certificates, or firewall rules in this mode.

## What you can monitor

- Account and class, connection status, loaded script, location, balances, counters, and recent script logs, when the worker reports them. The same account appears once; conflicting live workers block game actions for that account.
- Script is the default sort, with accounts ordered by location within each script group. Shared running or paused scripts give the records a matching gradient; shared places highlight the Location cell. Status uses text and a record border, not its own fill. The collapsed Legend labels the fields.
- The Quest cell shows orange for active or auto-registered quests reported by the worker and green for a completion observed during this session when no quest is active. The worker provides a completion count, not the completed quest's name. The log icon still opens the account's logs.
- Rates are estimates. Net GPM tracks the net balance change over a full filtered minute, including spending; KPM is kills per minute and QPM is quest completions per minute. Hover, focus, or tap for hourly projections.
- Logs are captured by default in memory (up to 50 new lines per account). Timestamps show when the collector observed the line. Bursts or repeated lines may be missed. Common secret-like lines are hidden, but automatic redaction cannot identify arbitrary secrets. Set `VIBESKUA_SHOW_LOGS=0` to opt out for the current launch.
- Reset collected logs and Reset performance baseline are separate actions. The baseline starts a new comparison window without changing native game counters, balances, or logs. Both are in-memory; restarts end the session.
- Butler V5 is a separate plugin; ordinary script status is not proof that Butler is running. Blank or unavailable fields are not inferred.

## Game actions

Command mode is opt-in. Relogin reconnects and starts the same loaded script only after reconnect can be verified; Stop stops the script and sends the account home; Reset stops, verifies the house transfer, then starts the same loaded script again. Reset is not the performance baseline. Account, group, and global controls show their targets for confirmation; unavailable accounts are skipped. Always check the reported outcomes before retrying.

## Development

The Windows collector discovers workers via the current user's `%TEMP%\VibeSkuaTabs` markers and checks listener ownership. `monitor.py` collects status; `observations.py` derives timers and rates; `app.py` serves the browser UI in `index.html`. The dashboard is a standalone companion, not a fork of VibeSkua.

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

On non-Windows hosts the default collector is unconfigured; use the fixtures to exercise discovery and worker behavior. To preview the UI without a worker, run `python -m uvicorn app:app --host 127.0.0.1 --port 8765 --no-proxy-headers`.
