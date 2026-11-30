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

The vest uses 12 columns and 10 rows of copper wire. `rhit/vest.json` is the
single geometry and footprint configuration for both websites. Rows run top to
bottom; columns run left to right in the front view. Confirm the physical layout
and electrical mapping with the hardware team before connecting real devices.

- **Coverage:** how many hits covered each potential wire crossing.
- **Force:** the maximum simulated estimated glove force covering each crossing.
- One click is one hit, regardless of footprint size. Force is supplied separately;
  it is not calculated from size or acceleration, and the map does not measure pressure.
- Saved-session selection keeps old recordings separate from active recording.
- After ending a session, **Play/Pause** runs a cumulative 30-second replay.
  **Previous/Next hit**, the slider, and **Restart** pause at an exact hit.
  **Full session** returns to the complete map. Modes can change during playback.
- Each hit gets `30 / hit_count` seconds, with the first visible immediately.
  Pauses are excluded; hiding the tab pauses playback. Dense sessions can reveal
  several hits per frame, but every hit remains individually steppable.
- Replay colors use the full session's scale. Statistic cards show the full session;
  the white footprint and outlined history row identify the current replay hit.
- Empty sessions disable replay. Legacy region-only hits remain in totals/history
  without invented spatial coordinates. Replay never changes stored records.

PostgreSQL enforces one active session and unique event identities. Repeating an
identical packet does not add a hit. A hit is accepted only after its write commits.
The dashboard polls approximately every 250 ms; UDP reception runs independently.

**Check persistence:** record hits, end the session, note its total, stop/restart
`app.py`, reload the dashboard, and select the saved session. Its heatmap, history
and statistics should match.

See [protocol.md](support/protocol.md) for current/legacy packet examples, validation,
wire-coordinate assumptions, counters and storage details. This is a temporary
complete-hit demo protocol; real glove and vest messages may arrive separately.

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

## Configuration and receiver lifecycle

- `APP_HOST`, `APP_PORT`: main app, default `127.0.0.1:5000`.
- `UDP_HOST`, `UDP_PORT`: main UDP bind, default `127.0.0.1:5005`.
- `SIMULATOR_HOST`, `SIMULATOR_PORT`: sender site, default `127.0.0.1:5001`.
- `MAIN_APP_URL`: sender's read-only status/receipt target; default main URL above.
- `UDP_TARGET_HOST`: sender's UDP destination, default `127.0.0.1`.
- `PG*`: PostgreSQL connection settings.
- `HIT_FUTURE_TOLERANCE_SECONDS`: allowed clock lead, default 5 seconds.
- `VEST_REGIONS`: legacy v1 inputs only; new geometry is in `rhit/vest.json`.

Process environment variables override `.env`. Importing the app and running
`init-db` do not start UDP. Use `python app.py` to run one exclusive receiver;
Flask's reloader and multiple web workers are disabled for this local demo.
Keep the unauthenticated demo on loopback. For LAN testing, `0.0.0.0` is a bind
address, never a sender destination. Restart both apps after configuration changes.

## Counters and legacy command-line simulator

`GET /api/udp` and the dashboard show received, accepted, duplicate, invalid,
inactive-session and database-failure counts, plus in-flight/internal errors.
These reset with the receiver; saved sessions do not. They cover datagrams read
from the socket, not network/OS-buffer drops. UDP has no transport acknowledgement
and no packet-loss guarantee. The interactive sender separately reads back the
stable event ID to confirm storage; an uncertain retry uses the identical packet.

The old terminal-only simulator remains supported for v1 compatibility checks.
It produces **legacy region hits**, not spatial heatmap footprints:

```powershell
.\.venv\Scripts\python.exe simulator_web.py one --region upper-left --force 125 --repeat 3
.\.venv\Scripts\python.exe simulator_web.py sequence --rate 4 --force 100
.\.venv\Scripts\python.exe simulator_web.py continuous --rate 5 --count 20
.\.venv\Scripts\python.exe simulator_web.py malformed --kind json --repeat 3
Invoke-RestMethod http://127.0.0.1:5000/api/udp | ConvertTo-Json -Depth 4
```

For its metadata/rules see [legacy protocol v1](support/protocol.md#legacy-region-only-protocol-v1). Use the
interactive website for the new 12 x 10 spatial demo.

## Verification

Install optional browser-test dependencies (Microsoft Edge must be installed):

```powershell
.\.venv\Scripts\python.exe -m pip install -r support/requirements-dev.txt
$env:RHIT_TEST_DATABASE = 'rhit_test'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tests\verify.py
Remove-Item Env:RHIT_TEST_DATABASE
```

Run `tests/verify.py dashboard`, `interactive`, `udp`, or `replay` to check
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

The hidden local files have separate jobs and stay out of GitHub:

- `.env` holds this laptop's database connection settings and credentials.
- `.venv/` contains the Python environment used by the launch commands.
- `.local/postgres/` contains PostgreSQL programs and `.local/data/` holds saved
  sessions and hits. Other `.local/` files include logs and test screenshots.
- `__pycache__/` folders are generated Python caches. They can be removed but
  Python may recreate them when the app runs.
- `.git/` stores Git history. `AGENTS.md` is the single repository workflow guide.

Only the SQL migrations are tracked in Git. The running PostgreSQL installation
and its data remain in their existing local paths so recordings keep working.

## Files and endpoints

| File | Responsibility |
| --- | --- |
| `app.py` | Launch the dashboard and its single UDP receiver. |
| `rhit/__init__.py` | Flask configuration, dashboard and HTTP API routes. |
| `rhit/processing.py` | Grid loading, packet normalization and shared hit validation. |
| `rhit/reception.py` | Background UDP reception and packet counters. |
| `rhit/database.py` | Session/hit transactions, queries and migration command. |
| `simulator_web.py` | Interactive sender website; optional CLI packet subcommands. |
| `rhit/vest.json` | One shared definition of wire geometry and footprint sizes. |
| `web/static/vest.js` | Shared heatmap renderer and 30-second replay clock. |
| `web/static/app.js`, `web/static/simulator.js` | Each website's controls and polling. |
| `web/static/style.css`, `web/templates/` | Shared styles and the two page templates. |
| `support/postgres/` | Two versioned SQL migrations, retained for existing recordings. |
| `tests/` | Core, PostgreSQL and browser verification. |
| `support/protocol.md` | Current wire-grid packets and legacy protocol reference. |

The code is grouped by responsibility rather than split into small helper files.
The optional CLI sender now shares `simulator_web.py`: no arguments opens the
website; `one`, `sequence`, `continuous`, and `malformed` run terminal checks.
Database files, environment settings, migration history and all verification
cases are preserved. No database migration is needed for this consolidation.

Main API: `GET /api/status`, `GET /api/udp`, `GET/POST /api/sessions`,
`POST /api/sessions/<id>/end`, `GET/POST /api/sessions/<id>/hits`, and
`GET /api/events/<event_uuid>` (read-only confirmation). Normalized spatial HTTP
hits contain `event_id`, `timestamp`, `contact: {rows, columns}`, and `force_n`.
The sender website exposes its own `/api/status`, `/api/send` and receipt proxy.
All storage remains in the main application; the sender never queries or writes
PostgreSQL directly.
