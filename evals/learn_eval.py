"""Learn-stage evaluation with simulated users (no LLM, reproducible).

    PYTHONPATH=src python evals/learn_eval.py

Candidate pool: every listing that passes persona p1's hard filters, scored per dimension
from the same evidence the system uses. For each simulated user, method and seed, three
rounds; rounds 2+ rank only listings never shown. Output: evals/reports/learn.json and .md
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rental_agent import personas                                   # noqa: E402
from rental_agent.learn import simusers                              # noqa: E402
from rental_agent.orchestrator import prefilter                      # noqa: E402
from rental_agent.orchestrator.scoring import score_listing          # noqa: E402
from rental_agent.orchestrator.session import Session, scoring_context  # noqa: E402

REPORTS = ROOT / "evals" / "reports"


def candidate_parts() -> dict[str, dict[str, int]]:
    s = Session(session_id="learn-eval", use_llm=False)
    req = personas.p1_raffles_place()
    req = req.model_copy(update={"max_commute_min": 55, "areas": []})     # wide pool; area is a scored dim here
    ids = [i for i, l in s.listings.items() if l.latlng]
    s.gather(req, ids)
    ok, _, _ = prefilter.run(s.listings, s.ev, req)
    ctx = scoring_context(req)
    return {i: {p.dim: p.score for p in score_listing(i, s.ev.facts(i, req), ctx).parts} for i in ok}


def main(seeds: int = 5) -> dict:
    parts = candidate_parts()
    results = {}
    for user in simusers.USERS:
        results[user.name] = {}
        for method in ("none", "threshold", "learner"):
            per_round: dict[int, list[float]] = {}
            p5: dict[int, list[float]] = {}
            for seed in range(seeds):
                for r in simusers.run(parts, user, method, rounds=3, seed=seed):
                    per_round.setdefault(r["round"], []).append(r["ndcg10"])
                    p5.setdefault(r["round"], []).append(r["p5"])
            results[user.name][method] = {f"round{r}": {"ndcg10": round(statistics.mean(v), 3),
                                                        "p5": round(statistics.mean(p5[r]), 2)}
                                          for r, v in sorted(per_round.items())}
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "learn.json").write_text(json.dumps({"candidates": len(parts), "seeds": seeds, "results": results},
                                                   indent=1), encoding="utf-8")
    lines = [f"# Learn 前后对比（模拟用户）\n\n候选池 {len(parts)} 套；每个模拟用户 {seeds} 个随机种子取平均；"
             "第 2、3 轮只在没展示过的房源上排序。\n",
             "| 模拟用户 | 方法 | 第 1 轮 NDCG@10 | 第 2 轮 | 第 3 轮 | 第 3 轮 P@5 |", "|---|---|---|---|---|---|"]
    wins = 0
    for u, by in results.items():
        for m, rr in by.items():
            lines.append(f"| {u} | {m} | {rr['round1']['ndcg10']} | {rr.get('round2', {}).get('ndcg10', '-')} | "
                         f"{rr.get('round3', {}).get('ndcg10', '-')} | {rr.get('round3', {}).get('p5', '-')} |")
        l2 = by["learner"].get("round2", {}).get("ndcg10", 0)
        wins += l2 > by["none"].get("round2", {}).get("ndcg10", 0) and l2 > by["threshold"].get("round2", {}).get("ndcg10", 0)
    lines.append(f"\n学习器在第 2 轮同时胜过两个对照的用户数：{wins}/{len(results)}")
    (REPORTS / "learn.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return results


if __name__ == "__main__":
    main()
