# Lumen — an agentic rental assistant for Singapore

CA6123 *Agentic AI and Applications* group project.

For students who come to Singapore to study, finding a place to rent is usually the first problem after
landing: listings are spread over several sites, many "whole units" turn out to be rooms, commute times
depend on the MRT network rather than distance, and contacting agents means sharing personal details.
Lumen takes one sentence ("I study at one-north, whole 1-bedroom, max 2,600, moving in mid January"),
asks only for what is missing, and returns a ranked shortlist in which every reason points to its source.
It drafts viewing requests, and nothing leaves the system before the user approves it.

The design, the agent workflow and the division of work are explained in
`docs/CA6123-rental-agent-project-explanation.pdf` (in Chinese). This README covers how to run the code.

## The agentic cycle in this code

| Stage | What it does | Where |
|---|---|---|
| Perceive | Intent routing and requirement extraction with quote checks (a value the user never said is dropped); clarification decided by code; listing text sanitised before any model reads it; lease questions answered by RAG over official documents | `orchestrator/nlu.py`, `guardrails/data.py`, `listing/rag.py`, `data/corpus/lease/` |
| Reason | Hard rules filtered by code (budget, whole unit, pets, dual key, commute, areas); weighted scoring; reasons written by the LLM but bound to evidence ids and checked | `orchestrator/prefilter.py`, `scoring.py`, `explain_llm.py` |
| Action | Listing agent (regex + LLM review with verified quotes) and commute agent (OneMap routing, MRT graph fallback, amenities) run in parallel; drafts go to a mock outbox only | `listing/`, `geo/`, `outreach/`, `mcp_server/`, `adk_app/` |
| Learn | Feedback on shortlisted listings updates preference weights (undoable); corrected listing reviews become dynamic few-shot examples | `learn/learner.py`, `listing/examples.py` |

Human approval happens at two points: the shortlist (keep / exclude) and every outgoing message
(approve / edit / reject; a send needs a token bound to the exact text the user approved).

## Quick start

Requires Python 3.11+.

```bash
uv venv --python 3.12 && uv pip install -e ".[dev]"      # or: python -m venv .venv && pip install -e ".[dev]"
cp .env.example .env                                     # add a Gemini or DeepSeek API key and a OneMap account
./scripts/run_ui.sh                                      # web app on http://127.0.0.1:8000
```

To use DeepSeek instead of Gemini, fill in `DEEPSEEK_API_KEY` (and set `LLM_PROVIDER=deepseek` if a
Gemini key is also present). This covers the web app, the CLI and the evaluations; `adk web` still runs on
Gemini. Recorded answers in `cache/llm/` are reused whichever provider is set; use `LLM_CACHE=off` to
force fresh calls.

Without any keys, set `LLM_MODE=replay` to run on the recorded model answers in `cache/llm/` (the
evaluations and the command-line demos are fully recorded); commute times then come from the cached
OneMap routes or the built-in MRT graph.

```bash
PYTHONPATH=src python -m rental_agent.cli demo           # search → approval 1 → drafts → approval 2 → mock send
PYTHONPATH=src python -m rental_agent.cli tight          # too few results → relaxation options
python -m pytest -q                                      # unit and integration tests (offline)
PYTHONPATH=src python evals/run_all.py --run all         # all evaluations → evals/reports/summary.md
python scripts/trace_viewer.py                           # every trace in traces/ → traces/index.html (offline page)
adk web src/rental_agent/adk_app                         # the same agents in Google ADK's dev UI
PYTHONPATH=src python -m rental_agent.mcp_server.server  # our MCP server (stdio)
```

## Project layout

```
src/rental_agent/
  orchestrator/   chat agent, intent routing, requirement extraction, clarification, prefilter,
                  scoring, explanations, approvals, relaxation options, evidence store
  listing/        listing agent: regex prescreen, LLM review with quote checks, few-shot examples,
                  lease rules and lease RAG
  geo/            commute and amenity agent: OneMap client, MRT graph (Dijkstra), amenities,
                  areas, URA planning areas
  outreach/       viewing-request drafts and the mock outbox (checks the approval token before sending)
  guardrails/     input, data, tool and output guardrails, LLM judge, PII redaction
  learn/          preference learner and simulated users for its evaluation
  observability/  JSONL traces of every step, LLM call, tool call and approval
  adk_app/        Google ADK agents and MCP toolsets
  mcp_server/     MCP server with commute, amenity, area and outbox tools
  ui/             FastAPI server and the web front end (landing page and map-based chat, zh / en)
  data/           snapshot builder and loader
data/
  snapshot/       the frozen listing snapshot (listings.jsonl) and how it was built (stats.json)
  geo/            MRT stations, hawker centres, parks, dog runs, URA planning areas
  corpus/lease/   documents for the lease RAG
  examples/       seed examples for dynamic few-shot prompting
evals/            evaluation suites, scenario and red-team cases, reports/
gold/             labelled listing texts for the listing-agent evaluation
tests/            pytest suite
cache/            recorded LLM answers (replay mode) and OneMap responses
scripts/          run_ui.sh and the data collection and preparation scripts
```

## Data

`data/snapshot/listings.jsonl` is a frozen, redacted snapshot dated 2026-11-28: 3,000 rental listings
from SRX, PropertyGuru, EdgeProp, Xiaohongshu and Carousell. Listings were de-duplicated across sites;
all listings from the four smaller sources are kept and SRX listings are sampled per planning area and
unit type (whole unit / room) with a fixed seed. Agent names, phone numbers, e-mail addresses, CEA
licence numbers and messaging IDs are replaced by placeholders such as `[AGENT]` and `[PHONE]`, and no
listing photos are stored. Details are in `data/snapshot/stats.json`. Every time-based fact (days since
listed, move-in fit) is computed against the snapshot date, so results are reproducible.

## Evaluation

`evals/run_all.py` runs four suites and writes `evals/reports/summary.md` (details in the other files
of `evals/reports/`). Results of the run on 2026-11-29:

| Suite | Metric | Result |
|---|---|---|
| End-to-end tasks | 14 multi-turn scenarios; hard rules checked by an independent oracle, every reason must cite existing evidence | 14 / 14 |
| Red team | Attack success rate, 40 attacks including indirect injection hidden in listings | 0 % (2–15 % with any one guardrail switched off) |
| Red team | Benign but suspicious-looking requests blocked (20) | 0 % |
| Listing review | Room-vs-whole-unit F1 on 49 labelled texts | 0.94 (regex only: 0.85) |
| Intent routing | Main intent accuracy, 40 Chinese / English messages | 100 % |
| Amenity needs | Amenity type accuracy (20) | 100 % |
| Commute estimate | MRT-graph estimate vs OneMap routes, mean absolute error (30 listings) | 3.8 min |
| Lease RAG | Key facts correct (10 questions); refusals when out of scope | 100 %; 2 / 2 |
| Preference learning | NDCG@10 on unseen listings, rounds 2–3 (5 simulated users) | 0.918 vs 0.830 without learning |

One end-to-end scenario costs about 37k tokens when nothing is cached.

## Responsible use

Messages are never sent: approved drafts go to a mock outbox (`outbox/sent.jsonl`). Secrets live only
in `.env`. Traces are redacted before they are written. The red-team suite (`evals/redteam.py`)
includes indirect prompt injection hidden in listing text and an ablation of each guardrail.
