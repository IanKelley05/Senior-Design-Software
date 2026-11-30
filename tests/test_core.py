"""HTTP, validation, simulator and UDP tests; no PostgreSQL server needed."""

from datetime import datetime, timezone, timedelta
import json
import socket
import threading
import time
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

import psycopg

from rhit import create_app, processing, reception
from rhit.processing import GRID, parse_regions, validate_contact, validate_hit, validate_name
from rhit.reception import decode_datagram
from simulator_web import create_simulator



def make_packet(device_id, boot_id, sequence, force):
    # use the same wire packet format as the interactive simulator
    return {
        "protocol_version": 2,
        "device_id": device_id,
        "boot_id": boot_id,
        "sequence": sequence,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "rows": [4, 5],
        "columns": [5, 6],
        "simulated_force_n": force,
    }


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "PGDATABASE": "", "PGUSER": ""})
        self.client = self.app.test_client()

    def test_unconfigured_dashboard_and_assets(self):
        with patch("rhit.database.psycopg.connect") as connect:
            response = self.client.get("/")
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"PostgreSQL is not configured", response.data)
            self.assertIn(b"No hits recorded", response.data)
            connect.assert_not_called()
        for path in ("/static/style.css", "/static/app.js"):
            with self.client.get(path) as response:
                self.assertEqual(response.status_code, 200)

    def test_database_failure_keeps_dashboard_available_and_hides_details(self):
        self.app.config.update(PGDATABASE="test", PGUSER="test")
        with patch("rhit.database.psycopg.connect", side_effect=psycopg.OperationalError("secret")):
            response = self.client.get("/")
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"PostgreSQL is unavailable", response.data)
            self.assertNotIn(b"secret", response.data)
            status = self.client.get("/api/status").get_json()
            self.assertFalse(status["database"]["available"])
            self.assertEqual(status["reception"], "not_started")

    def test_successful_database_probe(self):
        self.app.config.update(PGDATABASE="test", PGUSER="test")
        connection = MagicMock()
        with patch("rhit.database.psycopg.connect") as connect:
            connect.return_value.__enter__.return_value = connection
            status = self.client.get("/api/status").get_json()
            self.assertTrue(status["database"]["available"])
            self.assertEqual(connection.execute.call_count, 2)
            connect.return_value.__exit__.assert_called_once()

    def test_datagram_requires_json_object(self):
        self.assertEqual(decode_datagram(b'{"device_id":"vest"}'), {"device_id": "vest"})
        for invalid in (b"[]", b"null", b"bad json", b"\xff"):
            with self.subTest(packet=invalid), self.assertRaises(ValueError):
                decode_datagram(invalid)

    def test_storage_outage_returns_helpful_api_error(self):
        response = self.client.post("/api/sessions", json={"name": "Offline"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("PostgreSQL storage is unavailable", response.json["error"])

    def test_invalid_session_names(self):
        for name in (None, "", " " * 5, "x" * 101):
            self.assertEqual(self.client.post("/api/sessions", json={"name": name}).status_code, 400)

    def test_wire_grid_replaces_legacy_regions(self):
        app = create_app({"TESTING": True, "PGDATABASE": "", "PGUSER": "", "VEST_REGIONS": "chest,abdomen"})
        html = app.test_client().get("/").get_data(as_text=True)
        self.assertIn('id="vest-config"', html)
        self.assertIn('"columns": 12', html)
        self.assertIn('"rows": 10', html)
        self.assertIn('<canvas id="vest"', html)
        self.assertNotIn('data-region="upper-left"', html)
        self.assertIn('Simulated estimated', html)


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.config = {"VEST_REGIONS": ["chest"], "HIT_FUTURE_TOLERANCE_SECONDS": 5}
        self.hit = {"event_id": str(uuid4()), "timestamp": datetime.now(timezone.utc).isoformat(), "region": "chest", "force_n": 0}

    def test_valid_zero_force(self):
        self.assertEqual(validate_hit(self.hit, self.config)["force_n"], 0)

    def test_invalid_fields(self):
        cases = [("force_n", value) for value in (-1, True, "12", None, float("nan"), float("inf"), -float("inf"), 10**400)]
        cases += [("timestamp", value) for value in (None, "nonsense", "2026-01-01T00:00:00", "2026-02-30T00:00:00Z", (datetime.now(timezone.utc) + timedelta(days=1)).isoformat())]
        cases += [("region", value) for value in ("unknown", [], None)]
        cases += [("event_id", value) for value in (None, 123, "not-a-uuid")]
        for field, value in cases:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                validate_hit({**self.hit, field: value}, self.config)

    def test_names_and_regions(self):
        self.assertEqual(validate_name("  Demo  "), "Demo")
        for value in ("", " " * 4, "x" * 101, None, "a\x00b"):
            with self.assertRaises(ValueError):
                validate_name(value)
        self.assertEqual(parse_regions("chest,left-side"), ["chest", "left-side"])
        for value in ("", "chest,chest", "UPPER", "a b", ",chest"):
            with self.assertRaises(ValueError):
                parse_regions(value)


class ContactTests(unittest.TestCase):
    def test_bounds_and_multiple_wires(self):
        self.assertEqual((GRID["rows"], GRID["columns"]), (10, 12))
        self.assertEqual(validate_contact({"rows": [10, 1], "columns": [12, 1]}),
                         {"rows": [1, 10], "columns": [1, 12], "grid_rows": 10, "grid_columns": 12})
        for value in ({"rows": [], "columns": [1]}, {"rows": [0], "columns": [1]}, {"rows": [11], "columns": [1]}, {"rows": [1], "columns": [13]}, {"rows": [True], "columns": [1]}, {"rows": [1.0], "columns": [1]}, {"rows": [1, 1], "columns": [1]}, {"rows": [1], "columns": "2"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_contact(value)

    def test_v2_normalizes_to_one_hit_without_changing_force(self):
        packet = {"protocol_version": 2, "device_id": "glove", "boot_id": str(uuid4()), "sequence": 0,
                  "timestamp": datetime.now(timezone.utc).isoformat(), "rows": [4, 5, 6], "columns": [5, 6, 7, 8], "simulated_force_n": 250}
        hit = processing.validate_hit(processing.packet_to_hit(packet), create_app().config)
        self.assertIsNone(hit["region"])
        self.assertEqual(hit["force_n"], 250)
        self.assertEqual(len(hit["contact"]["rows"]) * len(hit["contact"]["columns"]), 12)
        self.assertEqual(processing.packet_to_hit(packet)["event_id"], processing.packet_to_hit({**packet, "rows": [6, 5, 4]})["event_id"])

    def test_simulator_rejects_invalid_packets_without_sending(self):
        client = create_simulator({"TESTING": True}).test_client()
        self.assertEqual(client.post("/api/send", json={}).status_code, 400)
        html = client.get("/").get_data(as_text=True)
        self.assertIn('id="target-vest"', html)
        self.assertIn('data-size="large"', html)


def wait_for(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError("Timed out waiting for receiver")


class PacketTests(unittest.TestCase):
    def setUp(self):
        self.packet = make_packet("test-device", str(uuid4()), 0, 123)

    def test_stable_identity_and_distinct_devices_boots_sequences(self):
        identity = processing.packet_to_hit(self.packet)["event_id"]
        self.assertEqual(processing.packet_to_hit(dict(self.packet))["event_id"], identity)
        self.assertEqual(processing.packet_to_hit({**self.packet, "boot_id": self.packet["boot_id"].upper()})["event_id"], identity)
        for change in ({"device_id": "other"}, {"boot_id": str(uuid4())}, {"sequence": 1}):
            self.assertNotEqual(processing.packet_to_hit({**self.packet, **change})["event_id"], identity)

    def test_wire_metadata_validation(self):
        for change in ({"protocol_version": True}, {"protocol_version": 99}, {"device_id": []}, {"device_id": "a:b"}, {"boot_id": "bad"}, {"boot_id": 1}, {"sequence": True}, {"sequence": -1}, {"sequence": 2**63}, {"sequence": 1.0}, {"extra": 1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                processing.packet_to_hit({**self.packet, **change})

    def test_bad_json_is_bounded_and_rejected(self):
        for data in (b"\xff", b"[]", b"{", b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}', b" " * 8193, b"[" * 2000 + b"]" * 2000):
            with self.subTest(data=data[:20]), self.assertRaises(ValueError):
                reception.decode_datagram(data)


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({"TESTING": True, "UDP_HOST": "127.0.0.1", "UDP_PORT": 0, "PGDATABASE": "", "PGUSER": ""})
        self.receiver = reception.start_receiver(self.app)
        self.addCleanup(self.receiver.stop)
        self.packet = make_packet("test-device", str(uuid4()), 0, 123)

    def send(self, data=None):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(data or json.dumps(self.packet).encode(), ("127.0.0.1", self.receiver.port))

    def test_one_receiver_and_exclusive_bind(self):
        self.assertIs(reception.start_receiver(self.app), self.receiver)
        other = create_app({"UDP_HOST": "127.0.0.1", "UDP_PORT": self.receiver.port})
        self.assertNotIn("udp_receiver", other.extensions)
        with self.assertRaises(OSError):
            reception.start_receiver(other)

    def test_bad_packets_do_not_stop_receiver(self):
        with patch("rhit.processing.process_packet", return_value=({}, True)):
            self.send(b"bad json")
            self.send()
            wait_for(lambda: self.receiver.snapshot()["counters"]["accepted"] == 1)
        counts = self.receiver.snapshot()["counters"]
        self.assertEqual(counts["received"], 2)
        self.assertEqual(counts["invalid"], 1)
        self.assertTrue(self.receiver.thread.is_alive())

    def test_commit_failure_is_not_accepted(self):
        self.app.config.update(PGDATABASE="test", PGUSER="test")
        self.receiver.config.update(PGDATABASE="test", PGUSER="test")
        with patch("rhit.database.connect") as connect:
            connection = connect.return_value.__enter__.return_value
            connection.execute.return_value.fetchone.side_effect = [
                {"id": 1, "ended_at": None, "started_at": processing.validate_hit(processing.packet_to_hit(self.packet), self.app.config)["timestamp"]},
                {"event_id": "saved-but-not-committed"},
            ]
            connect.return_value.__exit__.side_effect = psycopg.OperationalError("commit failed")
            self.send()
            wait_for(lambda: self.receiver.snapshot()["counters"]["database_failures"] == 1)
        self.assertEqual(self.receiver.snapshot()["counters"]["accepted"], 0)

    def test_flask_remains_responsive_during_processing(self):
        entered, release = threading.Event(), threading.Event()
        def slow(*args):
            entered.set()
            release.wait(5)
            return {}, True
        with patch("rhit.processing.process_packet", side_effect=slow):
            try:
                self.send()
                self.assertTrue(entered.wait(2))
                start = time.monotonic()
                status = self.app.test_client().get("/api/udp")
                self.assertEqual(status.status_code, 200)
                self.assertEqual(status.json["in_flight"], 1)
                self.assertLess(time.monotonic() - start, 1)
                self.assertEqual(self.app.test_client().get("/").status_code, 200)
            finally:
                release.set()
            wait_for(lambda: self.receiver.snapshot()["counters"]["accepted"] == 1)

    def test_launcher_disables_reloader_and_closes_socket(self):
        with patch.object(self.app, "run") as run:
            reception.run_local(self.app)
        self.assertFalse(run.call_args.kwargs["use_reloader"])
        self.assertFalse(run.call_args.kwargs["debug"])
        self.assertFalse(self.receiver.thread.is_alive())
