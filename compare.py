"""Ask an already running local model to audit raw readings and answer a history question."""

import argparse
import json
import sqlite3
import sys
import time
from http.client import HTTPConnection, HTTPException
from itertools import groupby
from pathlib import Path

from audit import DEFAULT_DB, classify, history, load


AUDIT_RULES = (
    'Classify each service using just its two observed HTTP codes. Two 2xx responses mean healthy, '
    'zero mean down, and one means flapping. Return only JSON of the form '
    '{"services":{"SERVICE":{"state":"healthy|down|flapping","version":"x.y.z"}}}. '
    'Include every service name exactly once and copy each observed version.'
)
HISTORY_RULES = (
    'Read the five model-produced round reports. Return {"events":[...]} in chronological '
    'order. Emit a down or flapping event for every round a service has that state. Emit '
    'recovered when it changes from unhealthy (down or flapping) to healthy. Emit rollback '
    'when its numeric major.minor.patch decreases from the previous round. Each event has '
    'exactly round (integer), service, event. A rollback also has from and to (version strings). '
    'Within each round the order of independent events does not matter.'
)


def post_local(route, payload):
    connection = HTTPConnection("127.0.0.1", 11434, timeout=120)
    try:
        connection.request("POST", route, body=json.dumps(payload).encode(),
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"Local model server returned HTTP {response.status}")
        return json.loads(response.read())
    finally:
        connection.close()


def require_local_model(model):
    info = post_local("/api/show", {"model": model})
    if info.get("remote_model") or info.get("remote_host") or not info.get("model_info"):
        raise ValueError("Select an installed model with local weights")


def ask_local(model, instruction, data):
    payload = {"model": model, "format": "json", "stream": False, "options": {"temperature": 0},
               "messages": [{"role": "system", "content": instruction},
                            {"role": "user", "content": json.dumps(data)}]}
    started = time.monotonic()
    message = post_local("/api/chat", payload)
    used = [message.get("prompt_eval_count"), message.get("eval_count")]
    if any(type(n) is not int or n < 0 for n in used):
        raise ValueError("Local model server omitted valid token counts")
    return json.loads(message["message"]["content"]), sum(used), time.monotonic() - started


def compare(model, rows, ask=ask_local):
    if [number for number, _ in rows] != [1, 2, 3, 4, 5]:
        raise ValueError("Complete all five audit rounds before comparing")
    prior, comparisons = [], []
    for number, snapshot in rows:
        # A fresh request reads current observations. The history call reads this lane's own reports.
        answer, tokens, seconds = ask(model, AUDIT_RULES, snapshot)
        expected = {"services": {name: {"state": classify(item["checks"]), "version": item["version"]}
                                 for name, item in snapshot.items()}}
        comparisons.append({"round": number, "matches": answer == expected, "tokens": tokens, "seconds": seconds})
        prior.append({"round": number, "report": answer})
    answer, tokens, seconds = ask(model, HISTORY_RULES, prior)
    events = answer.get("events") if isinstance(answer, dict) and set(answer) == {"events"} else None
    def canon(events):
        # Preserve audit order while ignoring ties within a single round.
        if any(not isinstance(event, dict) or type(event.get("round")) is not int for event in events):
            return None
        return [(number, sorted(json.dumps(e, sort_keys=True) for e in group))
                for number, group in groupby(events, key=lambda event: event["round"])]
    matches = isinstance(events, list) and canon(history(rows)) == canon(events)
    comparisons.append({"query": "history", "matches": matches, "tokens": tokens, "seconds": seconds})
    return {"model": model, "calls": comparisons, "all_match": all(call["matches"] for call in comparisons),
            "total_reported_tokens": sum(call["tokens"] for call in comparisons)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--model", required=True, help="Model already available in the local Ollama server")
    args = parser.parse_args()
    try:
        rows = load(args.db)
        require_local_model(args.model)
        result = compare(args.model, rows)
    except (OSError, HTTPException, KeyError, TypeError, ValueError, sqlite3.Error) as error:
        sys.exit(f"Comparison failed: {error}")
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["all_match"] else 1)
