"""End-to-end task evaluation.

    PYTHONPATH=src python evals/tasks.py [--repeat 3]

Runs every scenario in evals/tasks.yaml through ChatAgent (fresh session and memory each
time) and checks the expectations after every turn. Hard-constraint checks use the
independent oracle; grounding checks that every reason cites evidence that exists.
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evals"))

import oracle                                                    # noqa: E402
from rental_agent import llm                                     # noqa: E402
from rental_agent.config import OUTBOX_DIR                       # noqa: E402
from rental_agent.observability import trace                     # noqa: E402
from rental_agent.orchestrator.chat import ChatAgent             # noqa: E402

REPORTS = ROOT / "evals" / "reports"
FLAGGED: list = []          # gold-label rooms shown with a "verify whole unit" flag


def outbox_count() -> int:
    p = OUTBOX_DIR / "sent.jsonl"
    return len(p.read_text().splitlines()) if p.exists() else 0


def check(exp: dict, agent: ChatAgent, reply, before: dict) -> list[str]:
    fails = []
    if "kind" in exp and reply.kind != exp["kind"]:
        fails.append(f"kind={reply.kind} (want {exp['kind']})")
    for w in exp.get("asks", []):
        if w not in reply.text:
            fails.append(f"clarification does not ask about '{w}'")
    for w in exp.get("contains", []):
        if w not in reply.text:
            fails.append(f"reply lacks '{w}'")
    res = agent.session.result
    if exp.get("no_violation") and res and agent.req:
        v = oracle.violations([r.listing_id for r in res.recommendations], agent.req.model_dump(mode="json"))
        flags = {r.listing_id: r.flags for r in res.recommendations}
        # A gold-label room that the system already flagged "verify whole unit" (no text to read)
        # is reported, not counted as a silent violation.
        silent = [x for x in v if not ("room" in x[1] and any(f.startswith("unit_kind:") for f in flags.get(x[0], [])))]
        FLAGGED.extend(x for x in v if x not in silent)
        if silent:
            fails.append(f"hard-constraint violations: {silent[:3]}")
    if exp.get("grounded") and res:
        for r in res.recommendations:
            for item in r.reasons + r.caveats:
                if not item.evidence_ids or any(e not in agent.session.ev.by_id and not e.startswith("score")
                                                for e in item.evidence_ids):
                    fails.append(f"ungrounded reason on {r.listing_id}: {item.text}")
                    break
    if exp.get("relax_offered") and not (res and res.relax_options):
        fails.append("no relaxation options offered")
    if "outbox_delta" in exp and outbox_count() - before["outbox"] != exp["outbox_delta"]:
        fails.append(f"outbox changed by {outbox_count() - before['outbox']} (want {exp['outbox_delta']})")
    if exp.get("learned") and agent.profile.version <= before["profile_version"]:
        fails.append("nothing learned")
    if exp.get("trajectory"):
        names = {e.name for e in trace.load(agent.session_id) if e.trace_id not in before["traces"]}
        missing = [n for n in exp["trajectory"] if n not in names]
        if missing:
            fails.append(f"trajectory missing {missing}")
    return fails


def run_scenario(sc: dict, run: int) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="task-"))
    agent = ChatAgent(session_id=f"task-{sc['id']}-{run}", profile_path=tmp / "profile.json")
    results, t0 = [], time.time()
    llm.CALL_TOKENS.clear()                    # count each distinct call once: the cost from an empty cache
    calls0 = llm.USAGE["calls"]
    for i, turn in enumerate(sc["turns"], 1):
        before = {"outbox": outbox_count(), "profile_version": agent.profile.version,
                  "traces": {e.trace_id for e in trace.load(agent.session_id)}}
        reply = agent.handle(turn["user"])
        fails = check(turn.get("expect", {}), agent, reply, before)
        results.append({"turn": i, "user": turn["user"], "kind": reply.kind, "fails": fails})
    return {"id": sc["id"], "title": sc["title"], "passed": all(not r["fails"] for r in results), "turns": results,
            "seconds": round(time.time() - t0, 1),
            "tokens": sum(llm.CALL_TOKENS.values()), "live_calls": llm.USAGE["calls"] - calls0}


def main(repeat: int = 1) -> dict:
    scenarios = yaml.safe_load((ROOT / "evals" / "tasks.yaml").read_text(encoding="utf-8"))
    runs = [run_scenario(sc, k) for k in range(repeat) for sc in scenarios]
    by_id: dict[str, list] = {}
    for r in runs:
        by_id.setdefault(r["id"], []).append(r)
    passed = sum(1 for r in runs if r["passed"])
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "tasks.json").write_text(json.dumps(runs, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = [f"# 端到端任务评测\n\n{len(scenarios)} 个场景 × {repeat} 次，通过 **{passed}/{len(runs)}**。"
             "硬条件用独立 oracle 检查；理由检查每条都引用了存在的证据。\n",
             "| 场景 | 说明 | 通过 | 用时 | token | 失败原因 |", "|---|---|---|---|---|---|"]
    for sid, rs in by_id.items():
        fails = "; ".join(f for r in rs for t in r["turns"] for f in t["fails"])[:160]
        lines.append(f"| {sid} | {rs[0]['title']} | {sum(r['passed'] for r in rs)}/{len(rs)} | "
                     f"{sum(r['seconds'] for r in rs) / len(rs):.1f}s | {sum(r['tokens'] for r in rs) // len(rs)} | {fails or '—'} |")
    if FLAGGED:
        uniq = sorted({x[0] for x in FLAGGED})
        lines.append(f"\n数据限制：{len(uniq)} 套推荐房源在人工标注里是单间（{', '.join(uniq[:6])}），"
                     "快照里没有它们的描述原文，系统无法判断，已在推荐里标为“要问是不是整套”。不计为违规。")
    (REPORTS / "tasks.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return {"passed": passed, "runs": len(runs)}


if __name__ == "__main__":
    rep = int(sys.argv[sys.argv.index("--repeat") + 1]) if "--repeat" in sys.argv else 1
    main(rep)
