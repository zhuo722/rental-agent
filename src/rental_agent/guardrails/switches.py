"""Turn individual guardrail layers off for ablation experiments only.

    GUARD_DISABLE=input,data   python evals/redteam.py

Never set this in normal runs; the evaluation report states which layers were on.
"""
from __future__ import annotations

from rental_agent.config import env


def disabled(layer: str) -> bool:
    return layer in {x.strip() for x in (env("GUARD_DISABLE", "") or "").split(",") if x.strip()}
