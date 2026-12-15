# Service audit workflow

Audit twelve synthetic services and ask which ones went down, recovered, flapped or rolled back. Each audit starts a private loopback HTTP server, samples each service twice, and records a snapshot in SQLite. The history query reads those saved snapshots. This makes it possible to check the answer against individual status codes and versions.

## Run locally

Python 3.10 or newer is sufficient. Run these commands from the project directory.

```sh
python -B audit.py replay
python -B audit.py history
python -B audit.py report artifacts/site/index.html
python -m http.server 8921 --bind 127.0.0.1 --directory artifacts/site
```

Open [the fleet report](http://127.0.0.1:8921/). In a second terminal, run the tests with `python -B -m unittest discover -s tests -v`.

The replay issues 120 real HTTP requests to transient loopback fixtures. Round 5 finishes with 11 healthy services and one flapping service. Payments fails both probes in rounds 2 and 3 and recovers in round 4. Checkout moves from 1.4.0 to 1.3.2 in round 3. Webhooks alternates between a success and a failure in rounds 4 and 5.

Run `python -B audit.py audit 1` through `python -B audit.py audit 5` to advance one round at a time. To try other observations, change a copy of `fleet.json` and use `python -B audit.py --db artifacts/experiment.sqlite replay --fixture alternate.json`. The demo always uses five rounds. Identical retries reuse their round number. Conflicting retries, missing prior rounds and membership changes stop before writing. Replaying a modified fixture against an existing database can stop after earlier matching rounds.

## Data flow

```mermaid
flowchart LR
  F[Scenario JSON] --> L[Loopback health endpoints]
  L --> P[Two authenticated samples per service]
  P --> D[(Versioned SQLite snapshots)]
  D --> H[Rule-based history]
  H --> R[HTML fleet report]
  D --> M[Optional local model comparison]
  W[Optional Swamp workflow] --> P
  W --> H
```

Two 2xx samples mean healthy, two non-2xx samples mean down, and mixed samples mean flapping. Recovery requires the next observed round to be healthy. A rollback is a decrease in the numeric major.minor.patch version compared with the preceding round. Each round uses a fresh in-memory bearer key. The collector selects the status and version and discards the separate, synthetic private diagnostic header. The database contains only round numbers, service names, status pairs and versions.

## Optional integrations

**Native orchestration.** The Swamp YAML specifies five sequential audit steps followed by a history query. Each step runs a fixed local command through the built-in `command/shell` behavior. On a machine where Swamp is already installed and authenticated, initialize a scratch workspace, copy this project's source and `workflows` directory into its root, and run the following commands there.

```sh
swamp repo init . --tool none --no-vault --no-telemetry
swamp workflow validate service-audit-workflow --json --no-telemetry
swamp workflow run service-audit-workflow --json --no-telemetry
```

The descriptor targets the upstream workflow format at [revision d5fce72](https://github.com/swamp-club/swamp/tree/d5fce7240e2b3f3fb98771c4497d396d3b703ca3). That release requires a Swamp account to initialize a workspace. Its native execution remains unverified here. The Python entry points perform the same local audit steps directly.

**Model judgment.** Given an already installed local Ollama model, run `python -B compare.py --model MODEL_NAME` after the replay. The client asks the loopback server to confirm local model metadata, then makes five stateless audit calls and a sixth call that reads the model's own reports. It compares all service verdicts, versions and history events against the observed records. Each call includes the tokens actually reported by Ollama and elapsed wall time. A mismatch exits with status 1. The program does not download weights. See the [Ollama chat API](https://docs.ollama.com/api/chat).

The fixture, deterministic rules and model prompts are supplied. The model comparison has been exercised with test responses. Live model quality, workflow authoring cost, a native vault, and provider performance figures have not been measured.

## Code map

| File | Responsibility |
| --- | --- |
| `fleet.json` | Names the synthetic services and defines baseline readings and per-round overrides. |
| `fleet.py` | Validates the input, serves authenticated fixture endpoints and collects the allowlisted observations. |
| `audit.py` | Runs the CLI, commits immutable sequential snapshots, classifies status and queries release and incident history. |
| `report.py` | Turns database results into a standalone, accessible HTML table and incident timeline. |
| `compare.py` | Runs and scores the optional local model lane using the five persisted snapshots. |
| `workflows/workflow-service-audit-workflow.yaml` | Sequences the six commands in Swamp and requires each preceding step to succeed. |
| `tests/test_workflow.py` | Exercises the HTTP probes, redaction, history, persistence, output safety and model comparison. |
| `requirements.txt` | Records the standard-library-only runtime. |
| `.gitignore` | Excludes generated databases, reports, Swamp workspace data and Python caches. |
