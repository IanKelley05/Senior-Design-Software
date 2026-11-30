"""Separate interactive UDP sender. Run: python simulator_web.py"""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import json
import math
import os
import socket
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen
from uuid import uuid4

from flask import Flask, jsonify, render_template, request

from rhit import create_app, processing
from rhit.processing import GRID, packet_to_hit


def create_simulator(test_config=None):
    # use the same settings without starting another receiver
    settings = create_app(test_config).config
    root = Path(__file__).resolve().parent
    app = Flask(__name__, template_folder=str(root / "web" / "templates"),
                static_folder=str(root / "web" / "static"))
    app.config.update(
        MAX_CONTENT_LENGTH=16384,
        SIMULATOR_HOST=os.getenv("SIMULATOR_HOST", "127.0.0.1"),
        SIMULATOR_PORT=int(os.getenv("SIMULATOR_PORT", "5001")),
        MAIN_APP_URL=os.getenv("MAIN_APP_URL", "http://127.0.0.1:5000").rstrip("/"),
        UDP_TARGET_HOST=os.getenv("UDP_TARGET_HOST", "127.0.0.1"),
        UDP_PORT=settings["UDP_PORT"],
    )
    if test_config:
        app.config.update(test_config)

    def main_get(path):
        with urlopen(app.config["MAIN_APP_URL"] + path, timeout=2) as response:
            return json.load(response)

    def status():
        try:
            udp = main_get("/api/udp")
            sessions = main_get("/api/sessions")
            active = None
            for session in sessions:
                if session["ended_at"] is None:
                    active = session
                    break
            ready = udp["state"] == "running" and udp["port"] == app.config["UDP_PORT"] and active is not None
            return {"ready": ready, "active": active, "udp": udp,
                    "message": ("Ready — clicks send one UDP hit." if ready else
                                "Start a session in the main dashboard and check the UDP receiver/port.")}
        except (URLError, OSError, ValueError, KeyError):
            return {"ready": False, "active": None, "message": "Main app unavailable. Start python app.py and check PostgreSQL."}

    @app.get("/")
    def index():
        return render_template("simulator.html", grid=GRID, main_url=app.config["MAIN_APP_URL"])

    @app.get("/api/status")
    def get_status():
        return jsonify(status())

    @app.post("/api/send")
    def send():
        packet = request.get_json()
        try:
            if not isinstance(packet, dict) or packet.get("protocol_version") != 2:
                raise ValueError("Interactive simulator requires a v2 grid packet")
            hit = processing.packet_to_hit(packet)
            hit = processing.validate_hit(hit, settings)
        except ValueError as error:
            return jsonify(error=str(error)), 400
        state = status()
        if not state["ready"]:
            return jsonify(error=state["message"]), 409
        try:
            data = json.dumps(packet, allow_nan=False).encode("utf-8")
            # send a real udp packet instead of writing straight to the database
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.sendto(data, (app.config["UDP_TARGET_HOST"], app.config["UDP_PORT"]))
        except OSError:
            return jsonify(error="UDP send failed. Check the destination host and port."), 503
        return jsonify(sent=True, event_id=str(hit["event_id"]), session_id=state["active"]["id"])

    @app.get("/api/receipt/<uuid:event_id>")
    def receipt(event_id):
        # ask the main app if this exact event was actually saved
        try:
            saved = main_get("/api/events/" + str(event_id))
            return jsonify(saved)
        except (URLError, OSError, ValueError) as error:
            if getattr(error, "code", None) == 404:
                return jsonify(found=False)
            return jsonify(error="Cannot check receiver confirmation"), 503

    return app


# optional terminal checks for old packets and bad packets


def positive_rate(value):
    rate = float(value)
    if not math.isfinite(rate) or not 0 < rate <= 1000:
        raise argparse.ArgumentTypeError("rate must be finite and between 0 and 1000 hits/second")
    return rate


def nonnegative_force(value):
    force = float(value)
    if not math.isfinite(force) or force < 0:
        raise argparse.ArgumentTypeError("force must be finite and nonnegative")
    return force


def integer_at_least(minimum):
    def parse(value):
        number = int(value)
        if number < minimum:
            raise argparse.ArgumentTypeError(f"value must be at least {minimum}")
        return number
    return parse


def make_packet(device_id, boot_id, sequence, region, force):
    return {"protocol_version": 1, "device_id": device_id, "boot_id": boot_id,
            "sequence": sequence, "timestamp": datetime.now(timezone.utc).isoformat(),
            "region": region, "simulated_force_n": force}


def run_cli():
    # terminal mode only sends packets and does not start a website
    config = create_app().config
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--host", default="127.0.0.1", help="destination laptop IP (not the bind address)")
    common.add_argument("--port", type=int, default=config["UDP_PORT"])
    common.add_argument("--device-id", default="cli-simulator")
    common.add_argument("--boot-id", default=str(uuid4()), help="UUID; normally fresh for every simulator run")
    common.add_argument("--start-seq", type=integer_at_least(0), default=0)
    common.add_argument("--force", type=nonnegative_force, default=125.0, help="supplied simulated estimated force in N")
    common.add_argument("--repeat", type=integer_at_least(1), default=1, help="send each exact packet this many times")
    common.add_argument("--rate", type=positive_rate, default=4, help="new events per second, repeats are extra copies")
    parser = argparse.ArgumentParser(description="Temporary RHIT v1 complete-hit UDP simulator; not separate glove/vest messages.")
    modes = parser.add_subparsers(dest="mode", required=True)
    one = modes.add_parser("one", parents=[common], help="one hit in a chosen configured region")
    one.add_argument("--region", required=True, choices=config["VEST_REGIONS"])
    sequence = modes.add_parser("sequence", parents=[common], help="configured regions in order with a fixed supplied force")
    sequence.add_argument("--cycles", type=integer_at_least(1), default=1)
    continuous = modes.add_parser("continuous", parents=[common], help="cycle regions continuously; Ctrl+C to stop")
    continuous.add_argument("--count", type=integer_at_least(0), default=0, help="0 means run until Ctrl+C")
    malformed = modes.add_parser("malformed", parents=[common], help="send an intentionally invalid datagram")
    malformed.add_argument("--kind", choices=["json", "utf8", "fields", "version", "force", "oversized"], default="json")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    regions = [args.region] if args.mode == "one" else config["VEST_REGIONS"]
    prototype = make_packet(args.device_id, args.boot_id, args.start_seq, regions[0], args.force)
    try:
        packet_to_hit(prototype)
    except ValueError as error:
        parser.error(str(error))
    limit = (1 if args.mode in ("one", "malformed") else
             len(regions) * args.cycles if args.mode == "sequence" else args.count)
    print(f"Destination {args.host}:{args.port}; device={args.device_id}; boot={args.boot_id}; first sequence={args.start_seq}")
    events = copies = 0
    deadline = time.monotonic()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            while not limit or events < limit:
                seq = args.start_seq + events
                if seq > 2**63 - 1:
                    parser.error("sequence exhausted; use a new boot ID before resetting sequence")
                packet = make_packet(args.device_id, args.boot_id, seq, regions[events % len(regions)], args.force)
                data = json.dumps(packet, allow_nan=False, separators=(",", ":")).encode("utf-8")
                if args.mode == "malformed":
                    if args.kind == "json":
                        data = b'{"broken":'
                    elif args.kind == "utf8":
                        data = b"\xff\xfe"
                    elif args.kind == "fields":
                        data = b"{}"
                    elif args.kind == "oversized":
                        data = b" " * 8193
                    else:
                        packet["protocol_version" if args.kind == "version" else "simulated_force_n"] = 99 if args.kind == "version" else -1
                        data = json.dumps(packet).encode("utf-8")
                for _ in range(args.repeat):
                    sock.sendto(data, (args.host, args.port))
                    copies += 1
                events += 1
                if limit and events >= limit:
                    break
                # keep the send rate steady if the laptop falls behind
                deadline = max(deadline + 1 / args.rate, time.monotonic())
                time.sleep(max(0, deadline - time.monotonic()))
    except KeyboardInterrupt:
        print("Stopped.")
    except OSError as error:
        raise SystemExit(f"UDP send failed: {error}") from None
    finally:
        print(f"Sent {copies} datagrams for {events} events. UDP has no acknowledgement; inspect /api/udp and saved hits for acceptance.")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        run_cli()
    else:
        app = create_simulator()
        app.run(host=app.config["SIMULATOR_HOST"], port=app.config["SIMULATOR_PORT"], debug=False, use_reloader=False)
