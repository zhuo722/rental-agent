"""Paths, environment variables and run modes, all in one place.

Every other module imports paths from here so the project runs the same way
from the notebook, the CLI, the web app and the tests.
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

# Repository root: .../rental-agent
ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
SNAPSHOT_PATH = DATA_DIR / "snapshot" / "listings.jsonl"
GEO_DIR = DATA_DIR / "geo"
CORPUS_DIR = DATA_DIR / "corpus" / "lease"
GOLD_DIR = ROOT / "gold"          # evaluation ground truth; runtime code must never read it
CACHE_DIR = ROOT / "cache"        # recorded LLM / API responses for replay mode
STATE_DIR = ROOT / "state"        # approvals and session state
TRACE_DIR = ROOT / "traces"
OUTBOX_DIR = ROOT / "outbox"
MEMORY_DIR = ROOT / "memory"      # long-term preference profile and few-shot examples

# The listings were collected and frozen on 2026-11-28 (a full SRX crawl; the smaller
# sources were saved on 2026-11-23). Anything time-based (days since listed, move-in
# fit) is computed against this date, never today's date, so results are reproducible.
SNAPSHOT_DATE = date(2026, 11, 28)

# Default work location of the demo persona (Raffles Place MRT, in the CBD).
DEMO_OFFICE = {"name": "Raffles Place MRT", "lat": 1.28413, "lng": 103.85146}


def env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


GEMINI_MODEL = env("GEMINI_MODEL", "gemini-3.5-flash-lite")
AGENT_MODE = env("AGENT_MODE", "real")      # stub | real
LLM_MODE = env("LLM_MODE", "live")          # live | replay


def agent_mode(agent: str) -> str:
    """Per-agent override, e.g. LISTING_AGENT=stub while GEO_AGENT=real."""
    return env(agent.upper(), AGENT_MODE) or "real"
