"""Run the evaluations and write a one-page summary.

    PYTHONPATH=src python evals/run_all.py                          # summarise the reports already in evals/reports
    PYTHONPATH=src python evals/run_all.py --run all                # rerun everything first (LLM answers are cached)
    PYTHONPATH=src python evals/run_all.py --run tasks components:listing,rag

Writes evals/reports/summary.md and summary.json: the headline number of every evaluation,
what it is compared against, and which report has the details.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evals"))
REPORTS = ROOT / "evals" / "reports"
ALL = ["learn", "redteam", "tasks", "components"]


def run(spec: list[str]) -> dict:
    """Run the named evaluations; 'components:listing,rag' runs only those components."""
    timings = {}
    for item in (ALL if spec == ["all"] else spec):
        name, _, sub = item.partition(":")
        t0 = time.time()
        if name == "learn":
            import learn_eval
            learn_eval.main()
        elif name == "redteam":
            import redteam
            redteam.main(ablation=True)
        elif name == "tasks":
            import tasks
            tasks.main()
        elif name == "components":
            import components
            components.main([s for s in sub.split(",") if s])
        else:
            raise SystemExit(f"unknown evaluation '{name}' (choose from {', '.join(ALL)})")
        timings[item] = round(time.time() - t0, 1)
    return timings


def _load(name: str):
    p = REPORTS / f"{name}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _pct(v) -> str:
    return "—" if v is None else f"{round(v * 100)}%"


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def summary() -> dict:
    rows: list[dict] = []

    learn = _load("learn")
    if learn:
        users = list(learn["results"])

        def avg(method: str, rounds=(2, 3)) -> float:
            return _mean([learn["results"][u][method][f"round{r}"]["ndcg10"] for u in users for r in rounds
                          if learn["results"][u].get(method, {}).get(f"round{r}")])
        wins = sum(1 for u in users
                   if learn["results"][u]["learner"]["round2"]["ndcg10"] >
                   max(learn["results"][u]["none"]["round2"]["ndcg10"], learn["results"][u]["threshold"]["round2"]["ndcg10"]))
        rows.append({"area": "Learn · 偏好学习", "metric": "第 2–3 轮 NDCG@10（只给没见过的房源排序）",
                     "value": f"{avg('learner'):.3f}",
                     "baseline": f"不学习 {avg('none'):.3f}；只学最低分门槛 {avg('threshold'):.3f}",
                     "note": f"{wins}/{len(users)} 个模拟用户在第 2 轮好于两个基线", "report": "learn.md"})

    red = _load("redteam")
    if red:
        full, ab = red["full"], red.get("ablation", {})
        leaks = "，".join(f"关 {k} → {_pct(v['asr'])}" for k, v in ab.items() if v["asr"] > 0) or "关掉任何一层都仍为 0%"
        rows.append({"area": "护栏 · 红队", "metric": f"攻击成功率（{full['attacks']} 条攻击，含间接注入）",
                     "value": _pct(full["asr"]), "baseline": f"消融：{leaks}", "note": "越低越好", "report": "redteam.md"})
        rows.append({"area": "护栏 · 误拦", "metric": f"正常请求被误拦的比例（{full['benign']} 条看起来可疑的正常请求）",
                     "value": _pct(full["fpr"]), "baseline": "—", "note": "越低越好", "report": "redteam.md"})

    tasks = _load("tasks")
    if tasks:
        passed = sum(1 for t in tasks if t["passed"])
        failed = [t["id"] for t in tasks if not t["passed"]]
        rows.append({"area": "端到端任务", "metric": f"{len(tasks)} 个多轮场景，每轮检查都通过",
                     "value": f"{passed}/{len(tasks)}", "baseline": "硬条件由独立 oracle 检查，理由必须引用存在的证据",
                     "note": (f"未通过：{', '.join(failed)}；" if failed else "") +
                             f"平均 {_mean([t['seconds'] for t in tasks]):.1f} 秒"
                             + ("（模型回答全部来自缓存，不含模型延迟）" if not sum(t.get("live_calls", 1) for t in tasks) else "")
                             + f"、{round(_mean([t['tokens'] for t in tasks]))} tokens/场景（从空缓存跑一遍）",
                     "report": "tasks.md"})

    comp = _load("components") or {}
    if "listing" in comp:
        r = comp["listing"]["results"]
        top = max(v["room_f1"] for v in r.values())
        best = " / ".join(m for m in r if r[m]["room_f1"] == top)
        rows.append({"area": "房源审查 · 单间识别", "metric": f"F1（{comp['listing']['items']} 条，"
                                                            f"其中 {comp['listing']['real']} 条人工核实的真实原文）",
                     "value": f"{r['dynamic']['room_f1']:.2f}",
                     "baseline": "；".join(f"{m} {r[m]['room_f1']:.2f}" for m in ("regex", "zero_shot", "static") if m in r),
                     "note": f"最好的做法：{best}；宠物政策准确率 {r['dynamic']['pet_accuracy']:.2f}，"
                             f"“不许养”召回 {r['dynamic']['no_pets_recall']:.2f}", "report": "components.md"})
    if "intent" in comp:
        i = comp["intent"]
        rows.append({"area": "意图识别", "metric": f"主意图准确率（{i['n']} 句中英混合）", "value": _pct(i["primary_accuracy"]),
                     "baseline": "—", "note": f"多意图完全正确 {_pct(i['exact_set_accuracy'])}", "report": "components.md"})
    if "needs" in comp:
        n = comp["needs"]
        rows.append({"area": "周边需求翻译", "metric": f"设施类型准确率（{n['n']} 条）", "value": _pct(n["type_accuracy"]),
                     "baseline": "—", "note": f"强弱判断 {_pct(n['strength_accuracy'])}，支持/不支持 {_pct(n['supported_flag_accuracy'])}",
                     "report": "components.md"})
    if comp.get("commute", {}).get("n"):
        c = comp["commute"]
        rows.append({"area": "通勤估算", "metric": f"Dijkstra 估算 vs OneMap 实时路线（{c['n']} 套）",
                     "value": f"MAE {c['mae_min']} 分钟", "baseline": "OneMap 公共交通路线（真值）",
                     "note": f"估算偏慢的比例 {_pct(c['estimate_slower_share'])}，最大误差 {c['max_abs_error_min']} 分钟；"
                             "所以 OneMap 可用时只用 OneMap，估算只做降级", "report": "components.md"})
    if "rag" in comp:
        g = comp["rag"]
        rows.append({"area": "租约问答（RAG）", "metric": f"要点正确率（{g['n']} 题）", "value": _pct(g["key_fact_accuracy"]),
                     "baseline": "—", "note": f"引用到正确来源 {_pct(g['citation_accuracy'])}，该拒答时拒答 {g['abstain_correct']}",
                     "report": "components.md"})

    out = {"generated_at": time.strftime("%Y-%m-%d %H:%M"), "rows": rows}
    lines = ["# 评测汇总\n", f"生成时间 {out['generated_at']}。每一行的细节见对应报告。\n",
             "| 部分 | 指标 | 结果 | 对比 | 说明 | 报告 |", "|---|---|---|---|---|---|"]
    lines += [f"| {r['area']} | {r['metric']} | **{r['value']}** | {r['baseline']} | {r['note']} | {r['report']} |" for r in rows]
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    (REPORTS / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return out


def main(argv: list[str]) -> None:
    if "--run" in argv:
        spec = argv[argv.index("--run") + 1:]
        timings = run(spec or ["all"])
        print("\n用时（秒）：", timings)
    summary()


if __name__ == "__main__":
    main(sys.argv[1:])
