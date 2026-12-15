"""Replay a local service fleet, persist each audit, and query its history."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from fleet import collect, read_round, validate_snapshot

FIXTURE = Path(__file__).with_name("fleet.json")
DEFAULT_DB = Path("artifacts/fleet.sqlite")


def classify(codes):
    successes = sum(200 <= code <= 299 for code in codes)
    return ("down", "flapping", "healthy")[successes]


def read_saved(db):
    return [(number, json.loads(raw)) for number, raw in db.execute(
        "SELECT number, observations FROM audits ORDER BY number"
    )]


def save(path, number, snapshot):
    validate_snapshot(snapshot)
    if type(number) is not int or number < 1:
        raise ValueError("Round must be a positive integer")
    payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS audits (number INTEGER PRIMARY KEY, observations TEXT NOT NULL)")
        stored = db.execute("SELECT observations FROM audits WHERE number = ?", (number,)).fetchone()
        if stored:
            if stored[0] != payload:
                raise ValueError(f"Round {number} already has different observations")
            return
        prior = db.execute("SELECT number, observations FROM audits ORDER BY number DESC LIMIT 1").fetchone()
        if number != (prior[0] + 1 if prior else 1):
            raise ValueError("Save the preceding round first")
        if prior and set(snapshot) != set(json.loads(prior[1])):
            raise ValueError("Fleet membership changed within a series")
        db.execute("INSERT INTO audits VALUES (?, ?)", (number, payload))


def load(path):
    # Read-only opening avoids creating a misleading empty file on a typo.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = read_saved(db)
    if not rows:
        raise ValueError("No saved rounds")
    return rows


def counts(snapshot):
    result = {"healthy": 0, "down": 0, "flapping": 0}
    for item in snapshot.values():
        result[classify(item["checks"])] += 1
    return result


def history(rows):
    """Which services went down, recovered, flapped or rolled back, and when?"""
    events = []
    previous = {}
    for number, snapshot in rows:
        for name, item in sorted(snapshot.items()):
            state = classify(item["checks"])
            old = previous.get(name)
            if state in {"down", "flapping"}:
                events.append({"round": number, "service": name, "event": state})
            if old:
                if state == "healthy" and classify(old["checks"]) != "healthy":
                    events.append({"round": number, "service": name, "event": "recovered"})
                old_version = tuple(map(int, old["version"].split(".")))
                new_version = tuple(map(int, item["version"].split(".")))
                if new_version < old_version:
                    events.append({"round": number, "service": name, "event": "rollback",
                                   "from": old["version"], "to": item["version"]})
        previous = snapshot
    return events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Local SQLite history")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("audit", "replay"):
        sub = commands.add_parser(name)
        sub.add_argument("--fixture", type=Path, default=FIXTURE)
        if name == "audit":
            sub.add_argument("round", type=int, choices=range(1, 6))
    commands.add_parser("history")
    commands.add_parser("report").add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        if args.command in ("audit", "replay"):
            for number in ([args.round] if args.command == "audit" else range(1, 6)):
                observations = collect(read_round(args.fixture, number))
                save(args.db, number, observations)
                print(json.dumps({"round": number, **counts(observations)}))
        elif args.command == "history":
            print(json.dumps(history(load(args.db)), indent=2))
        else:
            from report import write_report
            if args.output.resolve() == args.db.resolve() or (args.output.exists() and args.output.samefile(args.db)):
                raise ValueError("Report and database must use different paths")
            write_report(args.output, load(args.db))
            print(args.output.resolve())
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        parser.exit(1, f"Audit failed: {error}\n")


if __name__ == "__main__":
    main()
