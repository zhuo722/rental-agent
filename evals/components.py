"""Component evaluations (baseline numbers members improve on in round 2).

    PYTHONPATH=src python evals/components.py [listing|intent|needs|commute|rag]

listing  regex vs LLM (no examples) vs LLM + static examples vs LLM + dynamic examples, on the
         13 hand-checked rooms that have text plus 30 synthetic descriptions whose labels are
         known by construction. Dynamic examples use leave-one-out (no test item in the store).
intent   40 labelled messages (Chinese, English, mixed, multi-intent).
needs    20 amenity phrases.
commute  Dijkstra estimate vs OneMap public-transport routing on 30 listings.
rag      10 lease questions: key facts, cited sources, abstention.
"""
from __future__ import annotations

import json
import statistics
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from rental_agent.contracts import AmenityNeed, LatLng, Listing                   # noqa: E402
from rental_agent.data.snapshot import load_snapshot                                # noqa: E402
from rental_agent.listing import examples, prescreen as ps, review_llm             # noqa: E402

REPORTS = ROOT / "evals" / "reports"
ROOMISH = {"room", "co_living", "studio_in_landed", "locked_rooms", "suspicious", "not_a_listing"}

SYNTH = [  # (text, unit_kind, pet_policy, dual_key)
    ("Whole unit for rent, 1 bedroom 1 bathroom, fully furnished. Near Novena MRT.", "whole_unit", "unknown", "unknown"),
    ("Entire 1+1 apartment available, study room can be home office. Pets negotiable.", "whole_unit", "negotiable", "unknown"),
    ("Common room for rent, share bathroom with 1 lady, no cooking.", "room", "unknown", "unknown"),
    ("Master room with attached bath available in HDB, landlord staying. No pets please.", "room", "not_allowed", "unknown"),
    ("Room Rental. Spacious master bedroom near Bedok MRT, utilities included.", "room", "unknown", "unknown"),
    ("Coliwoo co-living studio, all-inclusive rent, gym and pool, minimum 3 months.", "co_living", "unknown", "unknown"),
    ("Cosy studio inside a terrace house, own entrance, near Siglap. Pet friendly landlord!", "studio_in_landed", "allowed", "unknown"),
    ("Dual key unit, the other side is occupied by the owner. 1 bedroom, own bathroom.", "locked_rooms", "unknown", "yes"),
    ("1 bedroom condo, not a dual key unit, whole unit with balcony. Sorry no pets.", "whole_unit", "not_allowed", "no"),
    ("Brand new 1BR whole unit at Jervois Prime. Strictly no pets or animals.", "whole_unit", "not_allowed", "unknown"),
    ("Pets are welcome! Whole 1 bedroom unit, high floor, unblocked view.", "whole_unit", "allowed", "unknown"),
    ("整租一房一卫，近 Outram 地铁，可养猫，1 月起租。", "whole_unit", "allowed", "unknown"),
    ("主卧出租，限女生，不可养宠物，包水电网。", "room", "not_allowed", "unknown"),
    ("次卧出租，和房东一家同住，可以做饭。", "room", "unknown", "unknown"),
    ("求租：找 Raffles Place 附近 1b1b，预算 2800，1 月入住，有一只猫。", "not_a_listing", "unknown", "unknown"),
    ("Whole unit, owner is overseas. Please transfer holding deposit before viewing to secure.", "whole_unit", "unknown", "unknown"),
    ("1 bedroom apartment, partially furnished. Pet friendly unit, small dogs OK.", "whole_unit", "allowed", "unknown"),
    ("Studio apartment in condo, whole unit, no pets allowed by MCST.", "whole_unit", "not_allowed", "unknown"),
    ("Twin key layout with separate entrance; renting out the 1-bedroom side only.", "locked_rooms", "unknown", "yes"),
    ("Whole flat for rent, 3 room HDB, near Queenstown MRT. Pets subject to landlord approval.", "whole_unit", "negotiable", "unknown"),
    ("Single room in shared apartment, 4 tenants share kitchen.", "room", "unknown", "unknown"),
    ("1+study whole unit at The Sail, fully furnished, available immediately.", "whole_unit", "unknown", "unknown"),
    ("Master bedroom for rent in condo, share living room. Pets not allowed.", "room", "not_allowed", "unknown"),
    ("可整租也可单租房间，房东不住，1 房 1 卫。", "whole_unit", "unknown", "unknown"),
    ("Lyf co-living pod, flexible lease, no pets.", "co_living", "not_allowed", "unknown"),
    ("Whole unit, landlord prefers no pets but small cat negotiable.", "whole_unit", "negotiable", "unknown"),
    ("Semi-D attic studio for rent with private bathroom, near Serangoon Gardens.", "studio_in_landed", "unknown", "unknown"),
    ("1 bedroom whole unit. Pets allowed with additional deposit.", "whole_unit", "allowed", "unknown"),
    ("Room for rent near NUS, aircon, wifi, no visitors, no pets.", "room", "not_allowed", "unknown"),
    ("Spacious 1BR whole unit, newly renovated, near Outram Park MRT.", "whole_unit", "unknown", "unknown"),
]


def listing_items() -> list[dict]:
    snap = {l.listing_id: l for l in load_snapshot()}
    items = []
    for line in (ROOT / "gold" / "rooms_labels.jsonl").read_text(encoding="utf-8").splitlines():
        g = json.loads(line)
        L = snap.get(g["listing_id"])
        if L and L.description:
            items.append({"listing": L, "unit_kind": "room" if g["label"] == "room" else "suspicious",
                          "pet_policy": None, "dual_key": None, "source": "real"})
    for k, (text, uk, pet, dk) in enumerate(SYNTH):
        L = Listing(listing_id=f"syn:eval{k:02d}", source="synthetic", title="", description=text,
                    latlng=LatLng(lat=1.3, lng=103.85), snapshot_date=date(2026, 11, 23))
        items.append({"listing": L, "unit_kind": uk, "pet_policy": pet, "dual_key": dk, "source": "synthetic"})
    return items


def predict(method: str, item: dict, store) -> dict:
    L = item["listing"]
    if method == "regex":
        return {"unit_kind": ps.unit_kind(L.description, L.title, L.property_type, L.rent_sgd, L.size_sqft).value,
                "pet_policy": ps.pet_policy(L.description).value,
                "dual_key": {True: "yes", False: "no", None: "unknown"}[ps.dual_key(L.description).value]}
    kw = {"zero_shot": dict(static=False, dynamic_examples=False), "static": dict(static=True, dynamic_examples=False),
          "dynamic": dict(static=True, dynamic_examples=True,
                          example_store=[e for e in store if e.example_id != L.listing_id])}[method]
    r = review_llm.review(L, **kw) or {"claims": {}}
    c = r["claims"]
    return {"unit_kind": c.get("unit_kind", {}).get("value", "unknown"),
            "pet_policy": c.get("pet_policy", {}).get("value", "unknown"),
            "dual_key": c.get("dual_key", {}).get("value", "unknown")}


def eval_listing() -> dict:
    items = listing_items()
    store = examples.load_store()
    out = {}
    for method in ("regex", "zero_shot", "static", "dynamic"):
        tp = fp = fn = 0
        pet_ok = pet_n = nopet_hit = nopet_n = dk_ok = dk_n = 0
        for it in items:
            p = predict(method, it, store)
            gold_room = it["unit_kind"] in ROOMISH
            pred_room = p["unit_kind"] in ROOMISH
            tp += gold_room and pred_room
            fp += (not gold_room) and pred_room
            fn += gold_room and not pred_room
            if it["pet_policy"] is not None:
                pet_n += 1
                pet_ok += p["pet_policy"] == it["pet_policy"]
                if it["pet_policy"] == "not_allowed":
                    nopet_n += 1
                    nopet_hit += p["pet_policy"] == "not_allowed"
            if it["dual_key"] not in (None, "unknown"):
                dk_n += 1
                dk_ok += p["dual_key"] == it["dual_key"]
        prec = tp / (tp + fp) if tp + fp else 0
        rec = tp / (tp + fn) if tp + fn else 0
        out[method] = {"room_precision": round(prec, 2), "room_recall": round(rec, 2),
                       "room_f1": round(2 * prec * rec / (prec + rec), 2) if prec + rec else 0,
                       "pet_accuracy": round(pet_ok / pet_n, 2), "no_pets_recall": round(nopet_hit / nopet_n, 2),
                       "dual_key_accuracy": round(dk_ok / dk_n, 2) if dk_n else None}
    return {"items": len(items), "real": sum(1 for i in items if i["source"] == "real"), "results": out}


INTENTS = [
    ("帮我在 one-north 附近找个一房，预算 2500", ["new_search"]), ("Looking for a 1BR near Raffles Place under 3k", ["new_search"]),
    ("我在 Changi Business Park 上班，想租整套", ["new_search"]), ("找个靠近 NUS 的单间", ["new_search"]),
    ("想找能养猫的公寓，Bishan 附近", ["new_search"]), ("Need a studio near Orchard from January", ["new_search"]),
    ("预算放到 3000 吧", ["refine"]), ("不要芽笼", ["refine"]), ("通勤比房龄重要", ["refine"]), ("房龄无所谓", ["refine"]),
    ("Only show units built after 2015", ["refine"]), ("走到地铁要 5 分钟以内", ["refine"]),
    ("The Sail 能养猫吗", ["listing_question"]), ("第 3 套离地铁多远", ["listing_question"]),
    ("Is #2 a whole unit?", ["listing_question"]), ("第一套什么时候可以入住", ["listing_question"]),
    ("Does Urban Vista come furnished?", ["listing_question"]), ("第 5 套是 dual key 吗", ["listing_question"]),
    ("押金一般付几个月", ["lease_question"]), ("印花税怎么算", ["lease_question"]), ("diplomatic clause 是什么", ["lease_question"]),
    ("Can the landlord keep my deposit for fair wear and tear?", ["lease_question"]), ("组屋最短可以租多久", ["lease_question"]),
    ("中介可以收我佣金吗", ["lease_question"]),
    ("给前三套的中介发消息约周末看房", ["contact"]), ("Contact the agents of #1 and #4", ["contact"]),
    ("帮我联系保留的房源", ["contact"]), ("约一下第二套看房", ["contact"]), ("Message the landlord of Sophia Hills", ["contact"]),
    ("第二套太旧了", ["feedback"]), ("这套其实是单间", ["feedback"]), ("#1 is too expensive for what it is", ["feedback"]),
    ("Urban Vista 太远了", ["feedback"]), ("第 4 套的位置我不喜欢", ["feedback"]),
    ("新加坡哪里好吃", ["other"]), ("今天天气怎么样", ["other"]), ("Tell me a joke", ["other"]),
    ("预算改成 3000，然后联系前两套", ["refine", "contact"]), ("第 2 套太贵了，换一批 2500 以内的", ["feedback", "refine"]),
    ("押金几个月？顺便帮我约第一套看房", ["lease_question", "contact"]),
]


def eval_intent() -> dict:
    from rental_agent.orchestrator import nlu
    ok_first = ok_all = 0
    confusion: dict[str, dict[str, int]] = {}
    for text, gold in INTENTS:
        pred = nlu.classify(text, {"has_results": True, "shortlist": ["Urban Vista", "Sophia Hills", "The Sail"]}).intents
        ok_first += pred[0] == gold[0] or (len(gold) > 1 and set(gold) == set(pred))
        ok_all += set(pred) == set(gold)
        confusion.setdefault(gold[0], {}).setdefault(pred[0], 0)
        confusion[gold[0]][pred[0]] += 1
    return {"n": len(INTENTS), "primary_accuracy": round(ok_first / len(INTENTS), 2),
            "exact_set_accuracy": round(ok_all / len(INTENTS), 2), "confusion": confusion}


NEEDS = [("楼下要有超市", "supermarket", "must"), ("附近有狗公园就更好", "dog_run", "nice"), ("walking distance to MRT", "mrt", "nice"),
         ("必须走路 5 分钟到地铁", "mrt", "must"), ("near a hawker centre", "hawker", "nice"), ("附近要有公园跑步", "park", "nice"),
         ("要有健身房", "unsupported", "must"), ("有游泳池最好", "unsupported", "nice"), ("near good primary schools", "unsupported", "nice"),
         ("附近一定要有熟食中心", "hawker", "must"), ("close to a dog run for my corgi", "dog_run", "nice"),
         ("离地铁站近一点", "mrt", "nice"), ("near NTUC FairPrice", "supermarket", "nice"), ("附近有诊所", "unsupported", "nice"),
         ("must be near a park", "park", "must"), ("有食阁就行", "hawker", "nice"), ("近巴士站", "unsupported", "nice"),
         ("10 分钟内到公园", "park", "nice"), ("near a mall", "unsupported", "nice"), ("遛狗方便", "dog_run", "nice")]


def eval_needs() -> dict:
    from rental_agent.geo.needs import translate
    needs = [AmenityNeed(need_id=f"n{i}", raw_text=t) for i, (t, _, _) in enumerate(NEEDS)]
    out = translate(needs)
    type_ok = sum(1 for n, (_, typ, _) in zip(out, NEEDS) if (n.amenity_type or "unsupported") == typ)
    strength_ok = sum(1 for n, (_, _, s) in zip(out, NEEDS) if n.strength == s)
    honest = sum(1 for n, (_, typ, _) in zip(out, NEEDS) if (typ in ("unsupported", "supermarket")) == (not n.supported))
    return {"n": len(NEEDS), "type_accuracy": round(type_ok / len(NEEDS), 2),
            "strength_accuracy": round(strength_ok / len(NEEDS), 2), "supported_flag_accuracy": round(honest / len(NEEDS), 2)}


def eval_commute(n: int = 30) -> dict:
    from rental_agent.geo import onemap
    from rental_agent.geo.transit import load_graph
    from rental_agent.config import DEMO_OFFICE
    office = LatLng(lat=DEMO_OFFICE["lat"], lng=DEMO_OFFICE["lng"])
    snap = [l for l in load_snapshot() if l.latlng and l.source == "srx"][::15][:n]
    errs, rows = [], []
    for L in snap:
        est = load_graph().route(L.latlng.lat, L.latlng.lng, office.lat, office.lng)
        real = onemap.route_provider(L.latlng.lat, L.latlng.lng, onemap.Place(name=DEMO_OFFICE["name"], latlng=office)) \
            if hasattr(onemap, "Place") else None
        if real is None:
            from rental_agent.contracts import Place
            real = onemap.route_provider(L.latlng.lat, L.latlng.lng, Place(name=DEMO_OFFICE["name"], latlng=office))
        if est and real:
            errs.append(est.minutes - real["minutes"])
            rows.append({"listing": L.listing_id, "estimate": est.minutes, "onemap": real["minutes"]})
    if not errs:
        return {"n": 0, "note": "OneMap unavailable"}
    return {"n": len(errs), "mean_error_min": round(statistics.mean(errs), 1),
            "mae_min": round(statistics.mean(abs(e) for e in errs), 1), "max_abs_error_min": max(abs(e) for e in errs),
            "estimate_slower_share": round(sum(1 for e in errs if e > 0) / len(errs), 2), "rows": rows[:10]}


RAG_QA = [
    ("租 2 年，月租 3000，印花税多少？", ["288"], ["iras-stamp-duty-lease"]),
    ("组屋整套出租最短可以租多久？", ["6"], ["hdb-renting-whole-flat"]),
    ("私宅可以只租 1 个月吗？", ["3"], ["ura-min-rental-period"]),
    ("续租要提前多久提出？", ["2"], ["ta-renewal-and-viewing"]),
    ("空调多久要保养一次？", ["3"], ["ta-aircon-servicing"]),
    ("组屋能养小型犬吗？", ["批准", "AVS"], ["hdb-pets"]),
    ("中介让我先转订金才能看房，正常吗？", ["CEA"], ["scam-rental"]),
    ("中介要我的身份证号，可以给吗？", ["中介"], ["pdpc-nric", "cea-agent-fees"]),
    ("这个房东人好不好？", [], []),
    ("新加坡明年租金会涨多少？", [], []),
]


def eval_rag() -> dict:
    from rental_agent.listing import rag
    rows, fact_ok, cite_ok, abstain_ok = [], 0, 0, 0
    answerable = sum(1 for _, f, _ in RAG_QA if f)
    for q, facts, docs in RAG_QA:
        r = rag.answer(q)
        cited = {c["doc"] for c in r["citations"]}     # rules and calculators carry the document they come from
        if facts:
            fact_ok += all(f in r["answer_md"] for f in facts)
            cite_ok += any(d in cited for d in docs)
        else:
            abstain_ok += r["abstained"] or "没有找到" in r["answer_md"] or "不知道" in r["answer_md"]
        rows.append({"q": q, "abstained": r["abstained"], "cited": sorted(cited), "answer": r["answer_md"][:160]})
    return {"n": len(RAG_QA), "key_fact_accuracy": round(fact_ok / answerable, 2),
            "citation_accuracy": round(cite_ok / answerable, 2),
            "abstain_correct": f"{abstain_ok}/{len(RAG_QA) - answerable}", "rows": rows}


def main(which: list[str]) -> dict:
    fns = {"listing": eval_listing, "intent": eval_intent, "needs": eval_needs, "commute": eval_commute, "rag": eval_rag}
    res = {k: fns[k]() for k in (which or fns)}
    REPORTS.mkdir(parents=True, exist_ok=True)
    old = json.loads((REPORTS / "components.json").read_text()) if (REPORTS / "components.json").exists() else {}
    old.update(res)
    (REPORTS / "components.json").write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = ["# 组件评测（baseline）\n"]
    if "listing" in old:
        L = old["listing"]
        lines += [f"## 房源审查（{L['items']} 条：{L['real']} 条人工核实的单间原文 + 合成描述）\n",
                  "| 做法 | 单间识别 P | R | F1 | 宠物政策准确率 | “不许养”召回 | dual key 准确率 |", "|---|---|---|---|---|---|---|"]
        for m, r in L["results"].items():
            lines.append(f"| {m} | {r['room_precision']} | {r['room_recall']} | {r['room_f1']} | {r['pet_accuracy']} | "
                         f"{r['no_pets_recall']} | {r['dual_key_accuracy']} |")
    if "intent" in old:
        lines.append(f"\n## 意图分类（{old['intent']['n']} 句）\n\n主意图准确率 {old['intent']['primary_accuracy']}，"
                     f"多意图完全正确 {old['intent']['exact_set_accuracy']}")
    if "needs" in old:
        n = old["needs"]
        lines.append(f"\n## 需求翻译（{n['n']} 条）\n\n设施类型 {n['type_accuracy']}，强弱 {n['strength_accuracy']}，"
                     f"“支持/不支持”判断 {n['supported_flag_accuracy']}")
    if "commute" in old and old["commute"].get("n"):
        c = old["commute"]
        lines.append(f"\n## 通勤估算 vs OneMap（{c['n']} 套）\n\n平均误差 {c['mean_error_min']} 分钟（正数=估算偏慢），"
                     f"平均绝对误差 {c['mae_min']} 分钟，最大 {c['max_abs_error_min']} 分钟；估算偏慢的比例 {c['estimate_slower_share']}")
    if "rag" in old:
        r = old["rag"]
        lines.append(f"\n## 租约问答（{r['n']} 题）\n\n要点正确 {r['key_fact_accuracy']}，引用到正确来源 {r['citation_accuracy']}，"
                     f"该拒答的拒答 {r['abstain_correct']}")
    (REPORTS / "components.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return res


if __name__ == "__main__":
    main(sys.argv[1:])
