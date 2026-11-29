"""Command-line walk-through of the full flow (no LLM needed).

    python -m rental_agent.cli demo        # persona p1: search, approval 1, drafts, approval 2, send
    python -m rental_agent.cli tight       # persona p4: too few results -> relaxation options
"""
from __future__ import annotations

import sys

from rental_agent import personas
from rental_agent.contracts import new_id
from rental_agent.observability import trace
from rental_agent.orchestrator.session import Session


def show_search(s: Session, res) -> None:
    print("\n== 漏斗")
    for f in res.funnel:
        print(f"  [{f.stage}] {f.label:<40} {f.before:>5} → {f.after:<5}")
    print(f"  剩下 {res.candidates} 套" + ("（部分通勤是估算值）" if res.degraded else ""))
    if res.relax_options:
        print("\n== 候选太少，可以这样放宽：")
        for o in res.relax_options:
            print(f"  · {o['label']}：多 {o['added']} 套")
        print(f"  红线不会放宽：{', '.join(o['red_lines']) if res.relax_options[0]['red_lines'] else '无'}")
    print("\n== 推荐")
    for r in res.recommendations:
        L = s.listings[r.listing_id]
        print(f"#{r.rank} {L.building or L.title}  ${L.rent_sgd or '?'}  {r.score.total} 分  ({r.listing_id})")
        for it in r.reasons:
            print(f"     + {it.text}")
        for it in r.caveats:
            print(f"     ! {it.text}")


def demo() -> None:
    s = Session(session_id=new_id("cli"))
    with trace.session(s.session_id), trace.turn():
        res = s.search(personas.p1_raffles_place())
        show_search(s, res)
        recs = res.recommendations
        print("\n== 审批 1：保留前 3 套，排除第 4 套（太旧）")
        decisions = [{"listing_id": r.listing_id, "decision": "keep"} for r in recs[:3]]
        if len(recs) > 3:
            decisions.append({"listing_id": recs[3].listing_id, "decision": "exclude", "reason_code": "too_old"})
        fb = s.decide_shortlist(decisions)
        print(f"  生成 {len(fb)} 条反馈事件，留给偏好学习")
        appr = s.draft_messages()
        first = appr.items[0].item_id
        print("\n== 审批 2：第一条草稿")
        print("  " + s.drafts[first].body.replace("\n", "\n  "))
        ev, _ = s.decide_send(appr.approval_id, first, "approve")
        s.drafts[first].body += "\nI can transfer the deposit today."
        print("\n  批准后又改了正文再发 →", s.send(appr.approval_id, first, ev.token))
        s.drafts[first].body = s.drafts[first].body.replace("\nI can transfer the deposit today.", "")
        print("  改回批准时的原文再发 →", s.send(appr.approval_id, first, ev.token))
        print("  同一个令牌再发一次 →", s.send(appr.approval_id, first, ev.token))
    events = trace.load(s.session_id)
    print(f"\n== trace：{len(events)} 条，写在 traces/{s.session_id}.jsonl")


def tight() -> None:
    s = Session(session_id=new_id("cli"))
    with trace.session(s.session_id), trace.turn():
        show_search(s, s.search(personas.p4_jurong_tight_budget()))


if __name__ == "__main__":
    {"demo": demo, "tight": tight}.get(sys.argv[1] if len(sys.argv) > 1 else "demo", demo)()
