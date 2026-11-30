"""Browser/UDP verification in disposable schemas: python scripts/verify.py [scenario]."""
import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
from threading import Thread
from time import monotonic
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from playwright.async_api import async_playwright, expect, Error
from psycopg import sql
from werkzeug.serving import make_server, WSGIRequestHandler
from rhit import create_app, database
from simulator_web import create_simulator


class QuietHandler(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


async def verify_dashboard(app, base):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="msedge", headless=True)
        try:
            page = await browser.new_page(viewport={"width": 1366, "height": 1000})
            errors, requests = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("request", lambda req: requests.append(monotonic()) if req.url.endswith("/hits") and req.method == "GET" else None)

            async def post(path, payload=None):
                response = await page.request.post(base + path, data=payload)
                assert response.ok, await response.text()
                return await response.json()

            async def hit(sid, force=100, legacy=False):
                data = {"event_id": str(uuid4()), "timestamp": datetime.now(timezone.utc).isoformat(), "force_n": force}
                data.update({"region": app.config["VEST_REGIONS"][0]} if legacy else {"contact": {"rows": [4,5,6], "columns": [5,6,7,8]}})
                await post(f"/api/sessions/{sid}/hits", data)
                return data

            async def check(sid):
                with database.connect(app.config) as conn:
                    rows = conn.execute("SELECT * FROM hits WHERE session_id=%s", (sid,)).fetchall()
                await expect(page.locator("#hit-count")).to_have_text(str(len(rows)))
                await expect(page.locator("#hit-rows tr")).to_have_count(len(rows))
                await expect(page.locator("#vest")).to_have_attribute("data-spatial-hits", str(sum(row["contact"] is not None for row in rows)))
                if rows:
                    average = float((await page.locator("#average-force").inner_text()).replace(",", ""))
                    assert abs(average - sum(row["force_n"] for row in rows)/len(rows)) < .01

            await page.goto(base)
            await expect(page.locator("#start-session")).to_be_enabled()
            await expect(page.locator("#hit-count")).to_have_text("0")
            await page.locator("#session-name").fill("Saved wire session")
            await page.locator("#start-session").click()
            await expect(page.locator("#view-mode")).to_have_text("LIVE SESSION")
            old = int(await page.locator("#saved-sessions").input_value())
            event = await hit(old)
            await check(old)
            await post(f"/api/sessions/{old}/hits", event)
            await hit(old, 300, legacy=True)
            await check(old)
            await expect(page.locator("#unmapped-regions")).to_contain_text("1 legacy")
            await page.locator("#end-session").click()
            await expect(page.locator("#view-mode")).to_have_text("SAVED SESSION")
            await page.locator("#session-name").fill("Active wire session")
            await page.locator("#start-session").click()
            await expect(page.locator("#hit-count")).to_have_text("0")
            active = int(await page.locator("#saved-sessions").input_value())
            await hit(active, 500)
            await check(active)
            await page.locator("#saved-sessions").select_option(str(old))
            await check(old)
            await hit(active, 700)
            await asyncio.sleep(.4)
            await check(old)
            assert await page.locator("#saved-sessions").input_value() == str(old)
            await page.locator("#view-active").click()
            await check(active)

            pending = asyncio.Event()
            async def delayed(route):
                response = await route.fetch()
                pending.set()
                await asyncio.sleep(.7)
                try:
                    await route.fulfill(response=response)
                except Error:
                    pass
            pattern = f"**/api/sessions/{old}/hits"
            await page.route(pattern, delayed)
            await page.locator("#saved-sessions").select_option(str(old))
            await asyncio.wait_for(pending.wait(), 5)
            await page.locator("#saved-sessions").select_option(str(active))
            await asyncio.sleep(.9)
            await check(active)
            await page.unroute(pattern, delayed)
            requests.clear()
            await asyncio.sleep(1.25)
            assert 3 <= len(requests) <= 7, requests
            async def unavailable(route):
                await route.fulfill(status=503, content_type="application/json", body='{"error":"Database temporarily unavailable"}')
            await page.route("**/api/sessions/*/hits", unavailable)
            await expect(page.locator("#poll-status")).to_contain_text("may be stale")
            await expect(page.locator("#end-session")).to_be_disabled()
            await page.unroute("**/api/sessions/*/hits", unavailable)
            await page.locator("#check-connection").click()
            await expect(page.locator("#end-session")).to_be_enabled()
            await check(active)
            (ROOT / ".local").mkdir(exist_ok=True)
            await page.screenshot(path=str(ROOT / ".local/dashboard-verified.png"), full_page=True)
            assert not errors, errors
            print("PASS: wire coverage, totals, history and force statistics match saved records.")
            print("PASS: empty/legacy sessions, duplicates, polling, archived-view isolation, delayed responses and outage recovery.")
        finally:
            await browser.close()


def run_isolated(verify_function=verify_dashboard, with_udp=False):
    name = os.environ.get("RHIT_TEST_DATABASE")
    if not name:
        raise SystemExit("Set RHIT_TEST_DATABASE to your dedicated test database, e.g. rhit_test")
    app = create_app({"TESTING": True, "PGDATABASE": name, "UDP_HOST": "127.0.0.1", "UDP_PORT": 0})
    original = database.connect
    schema = "rhit_browser_" + uuid4().hex
    with original(app.config) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    def isolated(config):
        conn = original(config)
        conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        conn.commit()
        return conn
    database.connect = isolated
    server = None
    receiver = None
    try:
        setup = app.test_cli_runner().invoke(args=["init-db"])
        assert setup.exit_code == 0, setup.output
        if with_udp:
            from rhit.reception import start_receiver
            receiver = start_receiver(app)
        server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=QuietHandler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        asyncio.run(verify_function(app, f"http://127.0.0.1:{server.server_port}"))
    finally:
        if receiver:
            receiver.stop()
        if server:
            server.shutdown()
            server.server_close()
        database.connect = original
        with original(app.config) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))



async def verify_interactive(app, base):
    simulator = create_simulator({"TESTING": True, "MAIN_APP_URL": base, "UDP_PORT": app.extensions["udp_receiver"].port})
    server = make_server("127.0.0.1", 0, simulator, threaded=True, request_handler=QuietHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(channel="msedge", headless=True)
            try:
                context = await browser.new_context(viewport={"width": 1440, "height": 1000})
                main = await context.new_page()
                sender = await context.new_page()
                errors = []
                for page in (main, sender):
                    page.on("pageerror", lambda error: errors.append(str(error)))
                await main.goto(base)
                await sender.goto(f"http://127.0.0.1:{server.server_port}")
                await expect(sender.locator("#target-vest")).to_have_attribute("aria-disabled", "true")
                await main.bring_to_front()
                await main.locator("#session-name").fill("Interactive grid verification")
                await main.locator("#start-session").click()
                await expect(main.locator("#view-mode")).to_have_text("LIVE SESSION")
                sid = int(await main.locator("#saved-sessions").input_value())
                await sender.bring_to_front()
                await expect(sender.locator("#target-vest")).to_have_attribute("aria-disabled", "false")

                async def click(x, y):
                    box = await sender.locator("#target-vest").bounding_box()
                    await sender.locator("#target-vest").click(position={"x": x/360*box["width"], "y": y/500*box["height"]})
                    await expect(sender.locator("#send-message")).to_contain_text("Confirmed in session")
                    await expect(sender.locator("#repeat-hit")).to_be_enabled()

                # Head is not a contact area and must not send a datagram.
                box = await sender.locator("#target-vest").bounding_box()
                await sender.locator("#target-vest").click(position={"x": box["width"]/2, "y": 42/500*box["height"]})
                await asyncio.sleep(.2)
                assert app.extensions["udp_receiver"].snapshot()["counters"]["received"] == 0
                await sender.locator('[data-force="100"]').click()
                await sender.locator('[data-size="small"]').click()
                await click(115, 180)
                await sender.locator("#repeat-hit").click()
                await expect(sender.locator("#repeat-hit")).to_be_enabled()
                await sender.locator('[data-force="600"]').click()
                await sender.locator('[data-size="large"]').click()
                await click(230, 340)

                with database.connect(app.config) as conn:
                    hits = conn.execute("SELECT * FROM hits WHERE session_id=%s ORDER BY timestamp", (sid,)).fetchall()
                assert len(hits) == 2
                assert [hit["force_n"] for hit in hits] == [100, 600]
                assert [(len(hit["contact"]["columns"]), len(hit["contact"]["rows"])) for hit in hits] == [(2, 2), (6, 4)]
                assert all(hit["region"] is None for hit in hits)
                counters = app.extensions["udp_receiver"].snapshot()["counters"]
                assert counters["accepted"] == 2 and counters["duplicate"] == 1, counters
                await main.bring_to_front()
                await expect(main.locator("#hit-count")).to_have_text("2")
                await expect(main.locator("#average-force")).to_have_text("350")
                await expect(main.locator("#maximum-force")).to_have_text("600")
                await expect(main.locator("#vest")).to_have_attribute("data-spatial-hits", "2")
                await expect(main.locator("#hit-rows tr")).to_have_count(2)
                (ROOT / ".local").mkdir(exist_ok=True)
                await main.screenshot(path=str(ROOT / ".local/grid-dashboard.png"), full_page=True)
                await sender.screenshot(path=str(ROOT / ".local/interactive-simulator.png"), full_page=True)
                await main.reload()
                await expect(main.locator("#vest")).to_have_attribute("data-spatial-hits", "2")
                await main.locator("#end-session").click()
                await expect(main.locator("#view-mode")).to_have_text("SAVED SESSION")
                await sender.bring_to_front()
                await expect(sender.locator("#target-vest")).to_have_attribute("aria-disabled", "true")
                assert not errors, errors
                print("PASS: two websites, different click locations, 2x2 and 6x4 contacts, independent forces, real UDP, deduplication, saved history and inactive gating.")
                print("Database/browser: 2 hits, average 350 N, max 600 N. Screenshots in .local/.")
            finally:
                await browser.close()
    finally:
        server.shutdown()
        server.server_close()



async def verify_udp(app, base):
    receiver = app.extensions["udp_receiver"]
    port = receiver.port
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="msedge", headless=True)
        try:
            page = await browser.new_page(viewport={"width": 1366, "height": 1000})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            async def cli(*arguments):
                process = await asyncio.create_subprocess_exec(sys.executable, "simulator_web.py", *arguments, "--port", str(port), cwd=ROOT,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                stdout, stderr = await asyncio.wait_for(process.communicate(), 20)
                assert process.returncode == 0, (stdout + stderr).decode()

            async def counts(**expected):
                deadline = monotonic() + 10
                while monotonic() < deadline:
                    response = await page.request.get(base + "/api/udp")
                    status = await response.json()
                    if status["in_flight"] == 0 and all(status["counters"][key] == value for key, value in expected.items()):
                        return status["counters"]
                    await asyncio.sleep(.05)
                raise AssertionError((status, expected))

            regions = app.config["VEST_REGIONS"]
            await page.goto(base)
            await expect(page.locator("#start-session")).to_be_enabled()
            await cli("one", "--region", regions[0], "--repeat", "2")
            await counts(received=2, accepted=0, inactive_session=2)
            for kind in ("json", "utf8", "fields", "version", "force", "oversized"):
                await cli("malformed", "--kind", kind)
            await counts(received=8, invalid=6, accepted=0)

            await page.locator("#session-name").fill("UDP browser verification")
            await page.locator("#start-session").click()
            await expect(page.locator("#view-mode")).to_have_text("LIVE SESSION")
            sid = int(await page.locator("#saved-sessions").input_value())
            await cli("sequence", "--rate", "20", "--repeat", "2", "--force", "100")
            await counts(accepted=len(regions), duplicate=len(regions))
            await cli("continuous", "--count", "3", "--rate", "10", "--force", "50")
            await cli("one", "--region", regions[-1], "--force", "300", "--repeat", "3")
            accepted = len(regions) + 4
            received = 8 + 2 * len(regions) + 6
            expected = {"received": received, "accepted": accepted, "duplicate": len(regions) + 2,
                        "invalid": 6, "inactive_session": 2, "database_failures": 0, "processing_failures": 0}
            actual = await counts(**expected)
            assert actual == expected
            with database.connect(app.config) as conn:
                stats = conn.execute("SELECT count(*) AS count, avg(force_n) AS average, max(force_n) AS maximum FROM hits WHERE session_id=%s", (sid,)).fetchone()
                distribution = conn.execute("SELECT region,count(*) AS count FROM hits WHERE session_id=%s GROUP BY region", (sid,)).fetchall()
            assert stats["count"] == accepted
            await expect(page.locator("#hit-count")).to_have_text(str(stats["count"]))
            await expect(page.locator("#hit-rows tr")).to_have_count(stats["count"])
            await expect(page.locator("#maximum-force")).to_have_text("300")
            shown_average = float((await page.locator("#average-force").inner_text()).replace(",", ""))
            assert abs(shown_average - stats["average"]) < .01
            await expect(page.locator("#vest")).to_have_attribute("data-spatial-hits", "0")
            await expect(page.locator("#unmapped-regions")).to_contain_text(str(accepted) + " legacy")
            await expect(page.locator("#udp-accepted")).to_have_text(str(accepted))
            await expect(page.locator("#udp-invalid")).to_have_text("6")
            # A second real process must fail before it starts another receiver.
            process = await asyncio.create_subprocess_exec(sys.executable, "app.py", cwd=ROOT,
                env={**os.environ, "UDP_HOST": "127.0.0.1", "UDP_PORT": str(port), "APP_PORT": "0"},
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            stdout, stderr = await asyncio.wait_for(process.communicate(), 10)
            assert process.returncode != 0 and b"Cannot bind UDP" in stdout + stderr

            await page.locator("#end-session").click()
            await expect(page.locator("#view-mode")).to_have_text("SAVED SESSION")
            await cli("one", "--region", regions[0])
            await counts(received=received + 1, accepted=accepted, inactive_session=3)
            await expect(page.locator("#udp-inactive_session")).to_have_text("3")
            await expect(page.locator("#hit-count")).to_have_text(str(accepted))
            await page.screenshot(path=str(ROOT / ".local" / "udp-verified.png"), full_page=True)
            assert not errors, errors
            print(f"PASS: CLI sent {received + 1} datagrams; {accepted} committed hits displayed correctly in PostgreSQL, legacy history and statistics.")
            print(f"PASS: {len(regions) + 2} duplicates, 6 invalid packets, 3 inactive-session packets; second receiver process refused.")
            print("Screenshot: .local/udp-verified.png")
        finally:
            await browser.close()



async def verify_replay(app, base):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel="msedge", headless=True)
        try:
            page = await browser.new_page(viewport={"width": 1440, "height": 1000})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))

            async def post(path, data=None):
                response = await page.request.post(base + path, data=data)
                assert response.ok, await response.text()
                return await response.json()

            async def hit(sid, force, rows, columns):
                await post(f"/api/sessions/{sid}/hits", {"event_id": str(uuid4()), "timestamp": datetime.now(timezone.utc).isoformat(), "force_n": force, "contact": {"rows": rows, "columns": columns}})

            session = await post('/api/sessions', {"name": "Force and coverage replay"})
            sid = session['id']
            # Two light hits in one place; one hard hit somewhere else.
            await hit(sid, 100, [3, 4], [3, 4])
            await hit(sid, 200, [3, 4], [3, 4])
            await hit(sid, 800, [7, 8], [9, 10])
            await page.goto(base)
            await expect(page.locator('#hit-count')).to_have_text('3')
            await expect(page.locator('#replay-play')).to_be_disabled()
            await expect(page.locator('#vest')).to_have_attribute('data-peak-coverage', '2')
            coverage = await page.locator('#vest').evaluate('canvas => canvas.toDataURL()')
            await page.locator('#mode-force').click()
            await expect(page.locator('#vest')).to_have_attribute('data-peak-force', '800')
            force = await page.locator('#vest').evaluate('canvas => canvas.toDataURL()')
            assert force != coverage
            # Compare both actual renderer fields with the same saved records.
            detail = await (await page.request.get(base + f'/api/sessions/{sid}/hits')).json()
            fields = await page.evaluate('hits => RhitVest.fields(hits, JSON.parse(document.getElementById("vest-config").textContent))', detail['hits'])
            assert fields['counts'][2][2] == 2 and fields['counts'][6][8] == 1
            assert fields['forces'][2][2] == 200 and fields['forces'][6][8] == 800
            await page.locator('#end-session').click()
            await expect(page.locator('#replay-play')).to_be_enabled()
            await page.locator('#replay-restart').click()
            await expect(page.locator('#vest')).to_have_attribute('data-spatial-hits', '0')
            await expect(page.locator('#vest')).to_have_attribute('data-scale-maximum', '800')
            await page.locator('#replay-next').click()
            await expect(page.locator('#vest')).to_have_attribute('data-peak-force', '100')
            await page.locator('#replay-next').click()
            await expect(page.locator('#vest')).to_have_attribute('data-peak-force', '200')
            await page.locator('#replay-next').click()
            await expect(page.locator('#vest')).to_have_attribute('data-peak-force', '800')
            await page.locator('#replay-back').click()
            await expect(page.locator('#vest')).to_have_attribute('data-peak-force', '200')
            await expect(page.locator('#hit-rows tr.replay-current')).to_have_count(1)
            await page.locator('#mode-coverage').click()
            await expect(page.locator('#replay-progress')).to_have_attribute('data-position', '2')
            await expect(page.locator('#vest')).to_have_attribute('data-peak-coverage', '2')
            await asyncio.sleep(.7)  # Several HTTP polls must not reset this frame.
            await expect(page.locator('#replay-progress')).to_have_attribute('data-position', '2')
            await expect(page.locator('#hit-count')).to_have_text('3')

            await page.locator('#replay-restart').click()
            await page.locator('#replay-play').click()
            await expect(page.locator('#replay-progress')).to_have_attribute('data-playing', 'true')
            await page.locator('#mode-force').click()
            await expect(page.locator('#replay-progress')).to_have_attribute('data-playing', 'true')
            await page.locator('#replay-play').click()
            elapsed = await page.locator('#replay-progress').get_attribute('data-elapsed')
            await asyncio.sleep(.5)
            assert await page.locator('#replay-progress').get_attribute('data-elapsed') == elapsed

            # Measure a real uninterrupted 30-second playback (no accelerated clock).
            await page.locator('#replay-restart').click()
            start = monotonic()
            await page.locator('#replay-play').click()
            await expect(page.locator('#replay-progress')).to_have_attribute('data-playing', 'false', timeout=33000)
            assert 29.5 <= monotonic() - start < 33
            await expect(page.locator('#replay-progress')).to_have_attribute('data-position', '3')
            await expect(page.locator('#replay-progress')).to_have_attribute('data-elapsed', '30000')
            await expect(page.locator('#vest')).to_have_attribute('data-peak-force', '800')
            await page.locator('#replay-back').click()
            await page.screenshot(path=str(ROOT / '.local/replay-verified.png'), full_page=True)

            # Switch while playing; the old timer cannot touch the new session.
            other = await post('/api/sessions', {"name": "Empty session"})
            await page.locator('#check-connection').click()
            await expect(page.locator('#saved-sessions option')).to_have_count(2)
            await page.locator('#replay-play').click()
            await page.locator('#saved-sessions').select_option(str(other['id']))
            await expect(page.locator('#replay-play')).to_be_disabled()
            await expect(page.locator('#vest')).to_have_attribute('data-spatial-hits', '0')
            await asyncio.sleep(.4)
            await expect(page.locator('#replay-progress')).to_have_attribute('data-playing', 'false')
            await page.locator('#end-session').click()
            await expect(page.locator('#replay-hint')).to_contain_text('no hits')
            await expect(page.locator('#replay-play')).to_be_disabled()
            with database.connect(app.config) as conn:
                assert conn.execute('SELECT count(*) AS n FROM hits WHERE session_id=%s', (sid,)).fetchone()['n'] == 3
            assert not errors, errors
            print('PASS: force vs coverage, fixed scales, paused steps/backtracking, mode switching during replay, polling/session isolation, and actual 30-second playback.')
            print('Replay changed no saved records. Screenshot: .local/replay-verified.png')
        finally:
            await browser.close()



if __name__ == "__main__":
    import argparse
    scenarios = {
        "dashboard": (verify_dashboard, False),
        "interactive": (verify_interactive, True),
        "udp": (verify_udp, True),
        "replay": (verify_replay, False),
    }
    parser = argparse.ArgumentParser(description="Verify RHIT in disposable test schemas using headless Edge.")
    parser.add_argument("scenario", nargs="?", default="all", choices=["all", *scenarios])
    selected = parser.parse_args().scenario
    for name, (check, needs_udp) in scenarios.items():
        if selected in ("all", name):
            print(f"Verifying {name}...", flush=True)
            run_isolated(check, with_udp=needs_udp)
