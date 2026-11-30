# Interactive wire-grid demo (protocol v2)

The vest has **12 columns and 10 rows of copper wire**. A glove can bridge
multiple wires. Force is an independent measurement from the glove unit; the
demo supplies simulated estimated force directly in newtons, without deriving
it from footprint size or acceleration.

## Coordinate convention and limitations

`rhit/vest.json` is the shared geometry for both websites. Rows are numbered
**1–10, top to bottom**; columns are **1–12, left to right as the viewer sees the
front of the vest**. These are demo coordinates, not yet confirmed electrical
pin numbers. Wire positions, outline, and footprint presets all live in that
file; `web/static/vest.js` draws both views from it. The canvas is only a visual
rendering surface; PostgreSQL stores the wire arrays.

Separate active-row and active-column lists do **not** uniquely identify every
contact intersection, especially for irregular contacts or simultaneous gloves.
For this demo, their Cartesian product estimates a single contact footprint.
Do not interpret it as a measured pressure distribution or claim all crossings
were observed individually. Exact electrical behavior, multi-hit separation,
timing, and vest/glove association still need hardware-team agreement.

The sender offers 2-column × 2-row, 4 × 3, and 6 × 4 footprints. A click chooses
the nearest grid location; the footprint shifts inward at edges to stay within
the wire ranges. Head/background clicks send nothing. The white ellipse marks
the estimated extent, not an exact glove outline. The heatmap is clipped to the
vest silhouette; some outer wire combinations fall beyond that silhouette.

## One click, one event

The separate simulator website creates a fresh boot UUID per page load and an
increasing sequence number per click. Its Python process validates the packet
and sends it over UDP. It does not insert database rows. The main receiver uses
the same validation, active-session transaction and deduplication path as other
inputs. **One footprint is one saved hit**, regardless of the number of wires or
potential crossings. One force value belongs to that whole hit.

The simulator says "sent" until it reads back the stable event ID from the main
app's `/api/events/<event_id>` endpoint. "Confirmed" means the row exists in
PostgreSQL. Repeating the last packet reuses the original sequence/timestamp and
does not increase the hit count. Confirmation timeout does not automatically
generate a new event or claim the hit was accepted. The sender checks for an
active session; the database still enforces this at insertion to handle races.

## Temporary complete-hit v2 packet

This remains a **complete-hit demo format**, not a final hardware protocol.
Real glove force messages and vest contact messages may be separate. Example:

```json
{
  "protocol_version": 2,
  "device_id": "interactive-glove",
  "boot_id": "8abf56a9-067f-4137-8210-e40686af60aa",
  "sequence": 12,
  "timestamp": "2026-11-19T17:00:00.123Z",
  "rows": [4, 5, 6],
  "columns": [5, 6, 7, 8],
  "simulated_force_n": 250
}
```

Use current timestamps, not this historical example. V2 requires exactly these
eight fields; it replaces v1's `region` field with `rows` and `columns` arrays.
Arrays must be nonempty, contain distinct integers in the configured range, and
may be noncontiguous. Order has no meaning; validation sorts arrays before
storage and comparison. Booleans, fractions, duplicate/out-of-range wires,
missing arrays, unknown fields, and nonfinite/negative forces are invalid.

Device ID, boot UUID, sequence, UTF-8, size limit, timestamp validation, and
stable UUID derivation remain as in [legacy rules below](#legacy-region-only-protocol-v1). Changing row/column
order alone is an identical retry. Reusing an identity with a different force
or footprint is invalid and never overwrites a saved event.

Normalized REST hits use `contact: {"rows": [...], "columns": [...]}` instead
of `region`. The canonical database record stores JSONB `contact` with sorted
arrays plus `grid_rows: 10` and `grid_columns: 12`; its `region` is null. Do not
specify both contact types. V1 hits retain their region and have null contact.

## Heatmap and history

Each spatial hit adds one coverage count to each potential row/column crossing
in its footprint. Bilinear interpolation smooths those counts into one
continuous canvas heatmap. In **Coverage** mode, color is relative coverage in
the selected session. In **Force** mode, each potential crossing uses the maximum
simulated estimated glove force of hits covering it, then the same interpolation
is applied. A hit's force is not divided among wires, added across hits, or
interpreted as a measured pressure distribution. The peak of the chosen metric is shown
beside the legend. Sum of crossing counts is not the session hit count: a broad
contact touches more wires but still contributes only one event to totals and
force statistics. New events briefly outline their footprint. The full selected
session supplies a fixed color scale during replay; the frame shows only hits
revealed so far. Replay takes 30 seconds of playing time, with equal time per hit,
and supports mode switching, pausing, exact-hit seeking and backward/forward
steps. See the README for the complete playback behavior. No database writes
occur during replay.

The main dashboard retains 250 ms polling and separate active/viewed session
state. The sender always targets the current active session, even while the
dashboard displays an old one. History shows each hit's wire lists and force.
Old region-only records remain in counts, force statistics and history, with an
explicit notice that they have no spatial coordinates. They are not assigned
fabricated positions. Hits saved with a different grid size are likewise
excluded from the current heatmap and flagged.

## Migration

Run `python -m flask --app app init-db` before starting the updated main app.
The command now records numbered migrations in `schema_migrations` and applies
only pending files in one transaction with an advisory lock. An existing v1
database is adopted through the idempotent `001_sessions.sql`, then
`002_wire_contacts.sql` adds JSONB contact storage and a constraint requiring
exactly one location representation. Re-running setup preserves existing data.
No sessions or hits are erased, and no old regions are remapped.


# Legacy region-only protocol v1

Existing v1 senders and saved records remain supported. Use the wire-grid v2 format above for spatial hits.

## Encoding and fields

One UTF-8 JSON object per UDP datagram, at most **8192 bytes**. All seven fields
below are required; extra fields, duplicate keys, nonfinite JSON numbers and
unsupported versions are rejected. Region IDs are the configured `VEST_REGIONS`.

| Field | Type / rule |
| --- | --- |
| `protocol_version` | Integer `1`. Booleans and `1.0` are not accepted. |
| `device_id` | Case-sensitive, 1–64 ASCII letters/digits/dots/underscores/hyphens; starts with a letter or digit. |
| `boot_id` | UUID string, generated afresh on each device boot/simulator run. |
| `sequence` | Integer from 0 through 9223372036854775807, increasing for each new event within a boot. |
| `timestamp` | Event time, ISO 8601 with `Z` or an explicit UTC offset. |
| `region` | One configured vest region ID, e.g. `upper-left`. |
| `simulated_force_n` | Finite nonnegative JSON number: supplied simulated estimated force in newtons. Zero is valid; strings and booleans are not. |

Example event (timestamps are illustrative; use the CLI to create current ones):

```json
{
  "protocol_version": 1,
  "device_id": "demo-glove-01",
  "boot_id": "8abf56a9-067f-4137-8210-e40686af60aa",
  "sequence": 0,
  "timestamp": "2026-11-18T16:00:00.123Z",
  "region": "upper-left",
  "simulated_force_n": 125.5
}
```

Next event in the same boot:

```json
{
  "protocol_version": 1,
  "device_id": "demo-glove-01",
  "boot_id": "8abf56a9-067f-4137-8210-e40686af60aa",
  "sequence": 1,
  "timestamp": "2026-11-18T16:00:00.373Z",
  "region": "upper-right",
  "simulated_force_n": 80
}
```

A retransmission sends the **same complete packet**, including the original
timestamp and force. Do not refresh the timestamp when retrying. After reboot,
generate a new boot UUID before resetting the sequence to zero. Reordering and
sequence gaps are allowed; sequence numbers identify events, not a loss counter.

## Stable event identity and storage

The server normalizes `boot_id` using `str(UUID(boot_id))` and computes:

```python
identity = "rhit:complete-hit:" + json.dumps(
    [device_id, normalized_boot_id, sequence], separators=(",", ":")
)
event_id = uuid5(NAMESPACE_URL, identity)
```

The fixed prefix and namespace are part of this demo identity convention. The
database's `hits.event_id` UUID primary key enforces uniqueness globally across
sessions and receiver restarts. The wire tuple is normalized to the existing hit
record (`event_id`, `timestamp`, `region`, `force_n`); device/boot/sequence are not
stored in separate columns in this initial schema.

Identical delivery during the same active session increments `duplicate`, not
`accepted`. Reusing an identity with a different payload is invalid; it never
updates the existing record. A replay during another session cannot insert again:
its old timestamp or different session causes rejection. Do not treat a new boot
ID as a way to retry an old event; that would identify a new event.

## Validation and session boundaries

The receiver decodes and normalizes the wire object, then calls the same
`processing.process_hit()` validation and `database.save_hit()` transaction used
by the existing browser/HTTP simulator. Future hardware conforming to this
provisional format follows this exact path. A future separate-message protocol
will need to assemble a complete record before invoking this shared path.

The database selects and locks the active session inside the insertion
transaction; the receiver does not cache a session ID or trust one from a device.
Ending a session locks the same row. A packet processed after closure is not
inserted. Timestamps cannot precede the selected session start and can be at most
`HIT_FUTURE_TOLERANCE_SECONDS` (default 5) ahead of laptop time. Synchronize device
clocks when introducing hardware. A valid packet with no active session is
rejected, not buffered for a later session.

Malformed wire data is classified before a database lookup. The timestamp,
region, and force checks also run before looking for an active session. Thus an
invalid packet sent while inactive counts as invalid, not inactive-session.

## Receiver lifecycle

`python app.py` starts one background receiver thread before serving Flask and
explicitly sets `debug=False, use_reloader=False`. A module import,
`create_app()`, or `flask --app app init-db` starts no receiver. `flask run` is
web-only and reports `not_started`; use the supported combined launcher for UDP.

Startup is idempotent within the app. The socket uses exclusive address ownership
(`SO_EXCLUSIVEADDRUSE` on Windows; no reuse options elsewhere). Starting another
process on the same address/port fails with a helpful message. On Ctrl+C the
receiver finishes an in-flight transaction and closes the socket. Restart the
application to change configuration or recover a failed socket; do not enable
Flask's reloader or deploy this combined demo as multiple web workers.

UDP database work runs serially in the background thread and does not execute on
a Flask request thread. There is no unbounded application queue. The OS receive
buffer can overflow at high rates or during slow database writes. UDP offers no
delivery guarantee or acknowledgement; this stage makes no packet-loss or latency
guarantee and does not retry failed writes automatically.

## Counters

`GET /api/udp` is a cheap, database-independent status endpoint. The dashboard
refreshes these counters roughly every 2 seconds. All counters reset when the
receiver process restarts; session counts remain in PostgreSQL. They cover only
UDP packets read from the socket, not browser HTTP hits, packets lost in transit,
or packets dropped from the OS buffer.

| Counter | Meaning |
| --- | --- |
| `received` | Datagrams read by the receiver, including invalid ones. |
| `accepted` | New hit whose insertion **and transaction commit** returned successfully. |
| `duplicate` | Identical event already saved in the active session; no additional row. |
| `invalid` | Invalid encoding/shape/version/metadata/timestamp/region/force, or conflicting identity. |
| `inactive_session` | Otherwise valid input, but no active recording session at insertion. |
| `database_failures` | Database connection, query, or commit failure; never counted as accepted. |
| `processing_failures` | Unexpected internal error, logged without packet data; receiver continues. |

`in_flight` is 0 or 1. After processing settles, `received` equals the sum of
the outcome counters. Socket failure sets `state=failed`; it is not a packet
outcome. An uncertain commit may have reached PostgreSQL despite an error; retry
the **same** packet while the session is still active, so database uniqueness
prevents double insertion. Counters are operational diagnostics, not a durable
audit log or a substitute for querying saved hits.
