# RHIT - interactive wire-grid training demo

Python, Flask, PostgreSQL, and plain HTML/CSS/JavaScript. The product model is a
**12-column x 10-row copper-wire vest**, with force supplied independently by a
glove unit. This demo uses simulated estimated force values and a clickable
sender website. It does not calculate force from acceleration.

## Run the two websites (Windows PowerShell)

Open two terminals in the repository. PostgreSQL must be running first; see the
local database commands below if you have just rebooted.

**Terminal 1 - main receiver, database-backed dashboard:**

```powershell
Set-Location 'C:\Users\IanKe\OneDrive\Documents\Classes\ECE_49595\Software'
.\.venv\Scripts\python.exe -m flask --app app init-db
.\.venv\Scripts\python.exe app.py
```

Open **http://127.0.0.1:5000**. Enter a session name and click **Start Session**.
The setup command applies pending migrations and preserves saved sessions.
Stop an older running copy of the app before starting the updated version.

**Terminal 2 - separate interactive simulator website:**

```powershell
Set-Location 'C:\Users\IanKe\OneDrive\Documents\Classes\ECE_49595\Software'
.\.venv\Scripts\python.exe simulator_web.py
```

Open **http://127.0.0.1:5001**. Keep both websites visible side by side:

1. Choose simulated estimated force on the **left** (presets or the N slider).
2. Choose **small, medium, or large** footprint on the **right**.
3. Move over the vest to preview the footprint; click the vest in the middle.
4. The main dashboard updates its continuous heatmap, hit count, history and force
   statistics. One click remains **one hit**, even when it activates many wires.
5. The simulator confirms when the main app has actually saved the event.
6. **Repeat last packet** tests deduplication; the count must not increase.
7. End the session in the main dashboard. New clicks are disabled until another
   session starts. Saved sessions can be reviewed without mixing in active hits.

The head/background do not accept hits. Keyboard access: focus the vest, use
arrow keys to aim, then Enter/Space to hit. Ctrl+C stops each terminal's server.

## Heatmaps and replay

Coverage counts hits per potential wire crossing. Force shows the highest
simulated estimated glove force covering each crossing. One footprint is one hit.
`rhit/vest.json` defines the shared wire layout and footprint sizes.

End a session to replay it over 30 seconds. Play and pause or step one hit at a
time. Both heatmap modes work during replay. Totals always describe the full
session. Saved-session selection stays separate from active recording.

To check persistence record hits then restart the app and select that session.
Its heatmap and totals should match. See [protocol.md](support/protocol.md) for
packet fields and wire assumptions. This demo does not calculate force from
acceleration or identify exact electrical intersections.

## PostgreSQL on this laptop

The existing project-local PostgreSQL server uses **127.0.0.1:55432**. Data lives
in `.local/data`; credentials are stored in ignored `.env` and `.local/admin.env`.
No Windows service was installed. After reboot, start it from this directory:

```powershell
.\.local\postgres\pgsql\bin\pg_ctl.exe -D .local\data -l .local\postgres.log -o '-h 127.0.0.1 -p 55432' -w start
```

To stop only this database:

```powershell
.\.local\postgres\pgsql\bin\pg_ctl.exe -D .local\data -m fast -w stop
```

Do not delete `.local/data` if you want to keep recordings. The binaries came
from [EDB](https://www.enterprisedb.com/download-postgresql-binaries), linked by
the [PostgreSQL Windows downloads](https://www.postgresql.org/download/windows/).

## Fresh checkout setup

Python 3.13 was used for verification. With PostgreSQL installed and running:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r support/requirements.txt
Copy-Item support/.env.example .env
```

Skip the copy if `.env` already exists. No PowerShell activation policy change is
needed because commands use the virtual environment's Python directly.

Open `psql` with your PostgreSQL administrator login. If not on PATH, use the
installed path (for example `C:\Program Files\PostgreSQL\18\bin\psql.exe`):

```powershell
psql -h 127.0.0.1 -U postgres -d postgres
```

Run once at the SQL prompt; the password command prompts without embedding a
password in shell history:

```sql
CREATE ROLE rhit_app LOGIN;
\password rhit_app
CREATE DATABASE rhit OWNER rhit_app;
CREATE DATABASE rhit_test OWNER rhit_app;
\q
```

Set `.env` to your `PGHOST`, `PGPORT` (usually 5432 for a normal installation),
`PGDATABASE=rhit`, `PGUSER=rhit_app`, and chosen `PGPASSWORD`. Quote values with
spaces or `#`. Run `init-db`, then the two server commands above. Database outages
produce helpful messages and disable recording; no fallback in-memory storage
pretends to save hits.

## Settings

See `support/.env.example` for all settings. Main defaults are port 5000 for the
dashboard and port 5001 for the simulator and port 5005 for UDP. This laptop's
PostgreSQL port is 55432. Process environment variables override `.env`.
Keep this local demo on loopback. Restart both apps after settings change.

## Verification

Install optional browser-test dependencies (Microsoft Edge must be installed):

```powershell
.\.venv\Scripts\python.exe -m pip install -r support/requirements-dev.txt
$env:RHIT_TEST_DATABASE = 'rhit_test'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tests\verify.py
Remove-Item Env:RHIT_TEST_DATABASE
```

Run `tests/verify.py dashboard`, `interactive`, or `replay` to check
one scenario instead of the full suite. The replay browser check measures an actual uninterrupted 30-second run and
tests mode switching, backtracking, fixed scales, pauses and session isolation.
For fast deterministic clock checks, including 1-hit and 3,000-hit sessions,
run `node tests/replay.test.js` (requires Node.js).

Tests use disposable schemas and temporary ports, preserving demo sessions.
They cover browser/database totals, actual UDP, duplicates, invalid/inactive
packets, concurrency, outages, migrations, persistence and session isolation.
Browser screenshots are saved in ignored `.local/`.

Optional actual process-restart test (end any active demo session first):

```powershell
.\.venv\Scripts\python.exe tests\verify_restart.py
```

This leaves an ended legacy verification session in your configured database.

## Folder guide

The project has four source and support folders:

| Folder | What belongs here |
| --- | --- |
| `rhit/` | Python backend and the shared vest wire layout |
| `web/` | Both page templates and all browser JavaScript and CSS |
| `tests/` | Automated checks including the browser and restart checks |
| `support/` | Packet documentation and files needed to install or set up the app |

Inside `support/`, `postgres/` contains the numbered SQL migrations that create
and update database tables. `requirements.txt` lists the Python libraries the
app needs; `requirements-dev.txt` adds browser testing tools. `.env.example`
is a blank settings template for a fresh checkout. These files are used for setup.

Local files are ignored by Git: `.env` holds connection settings and `.venv/`
holds Python packages. `.local/` holds PostgreSQL and saved recordings plus logs
and screenshots. Python may recreate `__pycache__/` folders when it runs.

## Main code

- `app.py` starts Flask and UDP reception
- `simulator_web.py` starts the interactive sender
- `rhit/` handles routes and validation and PostgreSQL storage
- `web/static/app.js` handles session controls and polling
- `web/static/session-view.js` displays one session and connects replay controls
- `web/static/vest.js` draws the vest and hit outlines
- `web/static/heatmap.js` blends grid values into colors
- `web/static/replay.js` tracks the 30 second replay clock
- `web/static/simulator.js` turns clicks into hit packets

Each runtime code file is under 200 lines. The tests remain grouped by subject
instead of being split just to meet a line limit. No framework or build step is
needed. Sessions and saved hits are unchanged.
