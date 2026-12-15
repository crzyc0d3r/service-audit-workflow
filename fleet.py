"""Serve two scripted health observations per service on a disposable loopback port."""

import json
import re
import secrets
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread


def validate_snapshot(snapshot):
    if not isinstance(snapshot, dict) or not snapshot:
        raise ValueError("A nonempty inventory is required")
    for name, record in snapshot.items():
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", name):
            raise ValueError("Invalid service name")
        if not isinstance(record, dict) or set(record) != {"version", "checks"}:
            raise ValueError(f"Expected version and checks for {name}")
        if not isinstance(record["version"], str) or not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", record["version"]):
            raise ValueError(f"Expected numeric major.minor.patch for {name}")
        codes = record["checks"]
        if not isinstance(codes, list) or len(codes) != 2 or any(type(n) is not int or not 200 <= n <= 599 for n in codes):
            raise ValueError(f"Expected two HTTP response codes for {name}")


def read_round(path, number):
    data = json.loads(path.read_text(encoding="utf-8"))
    services, rounds = data["services"], data["rounds"]
    if not isinstance(services, list) or not isinstance(rounds, list):
        raise ValueError("Expected lists of services and rounds")
    if type(number) is not int or not 1 <= number <= len(rounds):
        raise ValueError("Round is outside the fixture")
    if len(set(services)) != len(services):
        raise ValueError("Duplicate service name")
    overrides = rounds[number - 1]
    if not isinstance(overrides, dict) or set(overrides) - set(services):
        raise ValueError("Override for an unknown service")
    snapshot = {name: {**data["default"], **overrides.get(name, {})} for name in services}
    validate_snapshot(snapshot)
    return snapshot


@contextmanager
def fixture_server(snapshot):
    validate_snapshot(snapshot)
    key = secrets.token_urlsafe(32)
    marker = "private-fixture-" + secrets.token_hex(8)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if not secrets.compare_digest(self.headers.get("Authorization", "").encode(), f"Bearer {key}".encode()):
                self.send_error(401)
                return
            match = re.fullmatch(r"/health/([a-z][a-z0-9-]*)/([12])", self.path)
            if not match or match[1] not in snapshot:
                self.send_error(404)
                return
            record = snapshot[match[1]]
            # Simulate a private diagnostic field that must never reach the report.
            self.send_response(record["checks"][int(match[2]) - 1])
            self.send_header("X-Service-Version", record["version"])
            self.send_header("X-Internal-Diagnostic", marker)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_port, key, marker
        finally:
            server.shutdown()
            thread.join()


def collect(snapshot):
    observations = {}
    with fixture_server(snapshot) as (port, key, marker):
        client = HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            for name in snapshot:
                codes, versions = [], []
                for sample in (1, 2):
                    client.request("GET", f"/health/{name}/{sample}", headers={"Authorization": f"Bearer {key}"})
                    response = client.getresponse()
                    response.read()
                    codes.append(response.status)
                    versions.append(response.getheader("X-Service-Version"))
                if versions[0] != versions[1]:
                    raise ValueError(f"Version changed within audit for {name}")
                observations[name] = {"checks": codes, "version": versions[0]}
        finally:
            client.close()
        validate_snapshot(observations)
        public = json.dumps(observations)
        if key in public or marker in public:
            raise ValueError("Private fixture value in public results")
    return observations
