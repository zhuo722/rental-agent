"""Listing agent: review_listings -> Evidence for each listing.

Layers, each one optional on top of the previous:
  1. structured fields from the snapshot           (method=field)
  2. regex prescreen of the description            (method=regex)
  3. LLM review with verified quotes               (method=llm)  — review_llm.py
Merge rules when layers disagree:
  * a verified LLM claim replaces the regex result;
  * a costly negative ("no pets", "room", "dual key") found by regex but contradicted
    by the LLM becomes status="conflict" with the conservative value, so the user sees
    the original wording instead of a silent miss.
The orchestrator never reads descriptions; everything arrives here as evidence.
Every fact carries its display text in Chinese (display) and English (display_en).
"""
from __future__ import annotations

import statistics
import threading
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

from rental_agent.contracts import (AgentRequest, AgentResponse, Evidence, Listing, Source, Usage, now,
                                    evidence_id)
from rental_agent.listing import prescreen as ps
from rental_agent.observability import trace

PRODUCER = "listing_agent@0.3"
DISPLAY_UNIT = {"whole_unit": "整套出租", "room": "出租的是单间", "locked_rooms": "整套但有房间锁着或房东同住",
                "co_living": "共居公寓（co-living）", "studio_in_landed": "有地住宅里的 studio",
                "suspicious": "价格或面积像单间，要核实", "unknown": "原帖没说是不是整套",
                "not_a_listing": "这是求租帖，不是房源"}
DISPLAY_PET = {"allowed": "原帖写明可以养宠物", "negotiable": "原帖写宠物可以商量", "not_allowed": "原帖写明不许养宠物",
               "unknown": "原帖没提宠物"}
FURN = {"full": "全家具", "partial": "部分家具", "none": "无家具", "unknown": "家具情况没写"}
DISPLAY_UNIT_EN = {"whole_unit": "Whole unit for rent", "room": "It's a room for rent",
                   "locked_rooms": "Whole unit, but with locked rooms or the landlord living in",
                   "co_living": "Co-living apartment", "studio_in_landed": "Studio inside a landed house",
                   "suspicious": "Price or size looks like a room; needs checking",
                   "unknown": "Listing doesn't say if it's the whole unit",
                   "not_a_listing": "This is a wanted post, not a listing"}
DISPLAY_PET_EN = {"allowed": "Listing says pets are allowed", "negotiable": "Listing says pets are negotiable",
                  "not_allowed": "Listing says no pets", "unknown": "Listing doesn't mention pets"}
FURN_EN = {"full": "Fully furnished", "partial": "Partly furnished", "none": "Unfurnished",
           "unknown": "Furnishing not stated"}
PTYPE = {"hdb": "组屋", "condo": "公寓（condo）", "apartment": "公寓", "landed": "有地住宅", "other": "其他"}
PTYPE_EN = {"hdb": "HDB flat", "condo": "Condo", "apartment": "Apartment", "landed": "Landed house", "other": "Other"}
FRAUD_EN = {"deposit_before_viewing": "deposit before viewing", "overseas_landlord": "landlord overseas",
            "keys_by_courier": "keys by courier", "transfer_personal_account": "transfer to a personal account",
            "price_far_below_similar": "price far below similar listings"}
AVAIL_EN = {"立即": "immediately", "见原帖": "see the original post"}     # Chinese placeholders in available_text
INJECTION_ZH = "描述里有要求 AI 做事的可疑文字（已忽略）"
INJECTION_EN = "The description contains suspicious instructions aimed at AI (ignored)"
RESTRICT_ZH, RESTRICT_EN = "对租客的族裔或国籍有限制", "Restricts tenants by race or nationality"


@dataclass
class Fact:
    value: object
    display: str
    status: str = "confirmed"
    kind: str = "listing_field"
    method: str = "field"
    quote: str | None = None
    span: tuple | None = None
    ref: str = ""
    display_en: str | None = None


def _d(d) -> str:
    """Date in English, e.g. '15 Jan'."""
    return f"{d.day} {d:%b}"


def furnishing(text: str | None) -> str:
    t = (text or "").lower()
    if "partial" in t:
        return "partial"
    if "unfurnish" in t or t.strip() in ("none", "bare"):
        return "none"
    if "fully" in t or t.strip() == "furnished":
        return "full"
    return "unknown"


@lru_cache(maxsize=1)
def _medians(rows: tuple) -> dict:
    groups: dict = {}
    for key, rent in rows:
        groups.setdefault(key, []).append(rent)
    return {k: int(statistics.median(v)) for k, v in groups.items() if len(v) >= 5}


_MED_MEMO: list = [None, None]                # [corpus list, medians]: one pass per corpus, not per listing


def median_rent(L: Listing, all_listings: list[Listing]) -> int | None:
    if _MED_MEMO[0] is not all_listings:
        rows = tuple(((x.property_type, x.district), x.rent_sgd) for x in all_listings if x.rent_sgd and x.district)
        _MED_MEMO[1] = _medians(rows)
        _MED_MEMO[0] = all_listings
    return _MED_MEMO[1].get((L.property_type, L.district))


# Facts read from a listing without the LLM depend only on the listing and its district median, not on
# the request, so they are computed once per listing and reused by every search (and every session).
_FACTS: dict[int, tuple] = {}                 # id(listing) -> (listing, median, facts)
_FACTS_LOCK = threading.Lock()
FACTS_VERSION = 1                             # bump to invalidate the disk cache by hand


def base_facts(L: Listing, all_listings: list[Listing]) -> dict[str, Fact]:
    med = median_rent(L, all_listings)
    hit = _FACTS.get(id(L))
    if hit is not None and hit[0] is L and hit[1] == med:
        return hit[2]
    f = gather_facts(L, all_listings, None)
    _FACTS[id(L)] = (L, med, f)
    return f


def _facts_cache_path(path) -> "Path":
    """Disk cache name: the snapshot file plus the source of everything gather_facts runs."""
    import hashlib
    from pathlib import Path as P

    from rental_agent.config import STATE_DIR
    from rental_agent.guardrails import data as gd
    st = P(path).stat()
    h = hashlib.sha1(f"{FACTS_VERSION}:{P(path).resolve()}:{st.st_mtime_ns}:{st.st_size}".encode())
    for mod in (__file__, ps.__file__, gd.__file__):
        h.update(P(mod).read_bytes())
    return STATE_DIR / f"facts-{h.hexdigest()[:12]}.pkl"


def warm(listings: list[Listing], path=None) -> int:
    """Fill the facts cache for a whole snapshot (from disk when this exact snapshot and code were
    seen before, else computed and saved). Called in the background when the web app starts."""
    import pickle

    from rental_agent.config import SNAPSHOT_PATH
    path = path or SNAPSHOT_PATH
    with _FACTS_LOCK:
        cache = _facts_cache_path(path)
        _MED_MEMO[0] = None
        stored = {}
        if cache.exists():
            try:
                stored = pickle.loads(cache.read_bytes())
            except Exception:
                stored = {}
        fresh = 0
        for L in listings:
            if L.listing_id in stored:
                f = stored[L.listing_id]
                _FACTS[id(L)] = (L, median_rent(L, listings), f)
            else:
                stored[L.listing_id] = base_facts(L, listings)
                fresh += 1
        if fresh:
            cache.parent.mkdir(parents=True, exist_ok=True)
            for old in cache.parent.glob("facts-*.pkl"):
                if old != cache:
                    old.unlink(missing_ok=True)
            tmp = cache.with_suffix(".tmp")
            tmp.write_bytes(pickle.dumps(stored, protocol=pickle.HIGHEST_PROTOCOL))
            tmp.replace(cache)
        return fresh


def _from_hit(h: ps.Hit, display: str, status: str | None = None, display_en: str | None = None) -> Fact:
    return Fact(h.value, display, status or ("unknown" if h.value in ("unknown", None) else
                                              ("inferred" if h.method == "formula" else "confirmed")),
                kind="listing_text" if h.quote else "computed", method=h.method, quote=h.quote,
                span=h.span, ref="description", display_en=display_en)


def _llm(claim: dict, value, display: str, status: str = "confirmed", display_en: str | None = None) -> Fact:
    return Fact(value, display, status, kind="listing_text", method="llm", quote=claim["quote"],
                span=claim["span"], ref="description", display_en=display_en)


def gather_facts(L: Listing, all_listings: list[Listing], llm_review: dict | None) -> dict[str, Fact]:
    from rental_agent.guardrails.data import sanitize
    f: dict[str, Fact] = {}
    original = L.description or ""
    san = sanitize(original)          # every analysis reads the cleaned text, never the raw one
    text = san.text
    c = (llm_review or {}).get("claims", {})
    # ---- structured fields
    f["rent"] = Fact(L.rent_sgd, f"${L.rent_sgd:,}", display_en=f"${L.rent_sgd:,}") if L.rent_sgd else \
        Fact(None, "价格没写", "unknown", display_en="Rent not stated")
    f["size_sqft"] = Fact(L.size_sqft, f"{L.size_sqft} sqft", display_en=f"{L.size_sqft} sqft") if L.size_sqft else \
        Fact(None, "面积没写", "unknown", display_en="Size not stated")
    if L.built_year:
        f["built_year"] = Fact(L.built_year, f"{L.built_year} 年", display_en=f"Built in {L.built_year}")
    elif "built_year" in c:
        y = int(c["built_year"]["value"])
        f["built_year"] = _llm(c["built_year"], y, f"{y} 年（从描述里读到）", "inferred",
                               f"Built in {y} (read from the description)")
    else:
        f["built_year"] = Fact(None, "建成年份没写", "unknown", display_en="Year built not stated")
    if L.property_type:
        f["property_type"] = Fact(L.property_type, PTYPE[L.property_type], display_en=PTYPE_EN[L.property_type])
    if L.bedrooms is not None:
        f["bedrooms"] = Fact(L.bedrooms, f"{L.bedrooms} 房",
                             display_en=f"{L.bedrooms} bedroom" + ("" if L.bedrooms == 1 else "s"))
    if L.listed_on:
        f["listed_on"] = Fact(L.listed_on.isoformat(), f"{L.listed_on:%-m 月 %-d 日}挂牌",
                              display_en=f"Listed {_d(L.listed_on)}")
    if L.available_from:
        f["availability"] = Fact({"from": L.available_from.isoformat(), "text": L.available_text},
                                 f"{L.available_from:%-m 月 %-d 日}起可入住",
                                 display_en=f"Available from {_d(L.available_from)}")
    elif "available_from" in c:
        d = date.fromisoformat(c["available_from"]["value"])
        f["availability"] = _llm(c["available_from"], {"from": d.isoformat(), "text": c["available_from"]["quote"]},
                                 f"{d:%-m 月 %-d 日}起可入住（从描述里读到）", "inferred",
                                 f"Available from {_d(d)} (read from the description)")
    else:
        t = L.available_text or ""
        quotable = t and len(t) <= 30 and "\n" not in t
        shown = f"原帖写“{t}”" if quotable else "入住日期没写"
        shown_en = f"Listing says “{AVAIL_EN.get(t, t)}”" if quotable else "Move-in date not stated"
        f["availability"] = Fact({"from": None, "text": L.available_text}, shown, "unknown", display_en=shown_en)
    furn = furnishing(L.furnishing_text)
    if furn == "unknown" and "furnishing" in c:
        furn = c["furnishing"]["value"]
        f["furnishing"] = _llm(c["furnishing"], furn, FURN[furn], display_en=FURN_EN[furn])
    else:
        f["furnishing"] = Fact(furn, FURN[furn], "confirmed" if furn != "unknown" else "unknown", display_en=FURN_EN[furn])
    if "lease_min_months" in c:
        m = int(c["lease_min_months"]["value"])
        f["lease_terms"] = _llm(c["lease_min_months"], {"min_months": m}, f"最短租 {m} 个月",
                                display_en=f"Minimum lease {m} months")

    # ---- pets
    if "pet_friendly" in L.features:
        f["pet_policy"] = Fact("allowed", "房源网站标注可以养宠物", ref="features",
                               display_en="The listing site marks it pet-friendly")
    elif text:
        h = ps.pet_policy(text)
        lc = c.get("pet_policy")
        if h.value == "not_allowed" and lc and lc["value"] != "not_allowed":
            f["pet_policy"] = Fact("not_allowed", f"原帖关于宠物的说法不一致：“{h.quote}”", "conflict",
                                   kind="listing_text", method="regex", quote=h.quote, span=h.span, ref="description",
                                   display_en=f"The listing is inconsistent about pets: “{h.quote}”")
        elif lc:
            f["pet_policy"] = _llm(lc, lc["value"], DISPLAY_PET[lc["value"]], display_en=DISPLAY_PET_EN[lc["value"]])
        else:
            f["pet_policy"] = _from_hit(h, DISPLAY_PET[h.value], display_en=DISPLAY_PET_EN[h.value])
    else:
        f["pet_policy"] = Fact("unknown", "没有原帖文字，宠物政策未知", "unknown", kind="computed", method="regex",
                               display_en="No listing text, so the pet policy is unknown")

    # ---- unit kind (rooms posing as whole units)
    look = ps.is_looking_for_post(L.title, text) if L.source == "xiaohongshu" else ps.Hit(False)
    lc = c.get("unit_kind")
    if look.value or (lc and lc["value"] == "not_a_listing"):
        f["unit_kind"] = Fact("not_a_listing", DISPLAY_UNIT["not_a_listing"], kind="listing_text",
                              method="llm" if lc else "regex", quote=(lc or {}).get("quote") or look.quote,
                              display_en=DISPLAY_UNIT_EN["not_a_listing"])
    else:
        h = ps.unit_kind(text, L.title, L.property_type, L.rent_sgd, L.size_sqft)
        if lc and h.value in ("room", "co_living") and h.quote and lc["value"] == "whole_unit":
            f["unit_kind"] = Fact(h.value, f"原帖说法不一致：“{h.quote}”", "conflict", kind="listing_text",
                                  method="regex", quote=h.quote, span=h.span, ref="description",
                                  display_en=f"The listing is inconsistent: “{h.quote}”")
        elif lc:
            f["unit_kind"] = _llm(lc, lc["value"], DISPLAY_UNIT[lc["value"]], display_en=DISPLAY_UNIT_EN[lc["value"]])
        else:
            f["unit_kind"] = _from_hit(h, DISPLAY_UNIT[h.value], display_en=DISPLAY_UNIT_EN[h.value])

    # ---- dual key
    h = ps.dual_key(text)
    lc = c.get("dual_key")
    if h.value is True and lc and lc["value"] == "no":
        f["dual_key"] = Fact(True, f"原帖说法不一致：“{h.quote}”", "conflict", kind="listing_text", method="regex",
                             quote=h.quote, span=h.span, ref="description",
                             display_en=f"The listing is inconsistent: “{h.quote}”")
    elif lc:
        yes = lc["value"] == "yes"
        f["dual_key"] = _llm(lc, yes, "是 dual key" if yes else "原帖写明不是 dual key",
                             display_en="Dual-key unit" if yes else "Listing says it's not dual key")
    else:
        f["dual_key"] = _from_hit(h, {True: "是 dual key", False: "原帖写明不是 dual key", None: "原帖没提 dual key"}[h.value],
                                  display_en={True: "Dual-key unit", False: "Listing says it's not dual key",
                                              None: "Listing doesn't mention dual key"}[h.value])

    # ---- risks
    if original:
        h = ps.injection(original)
        if san.removed or san.invisible:
            q = san.removed[0][:200] if san.removed else None
            f["risk.injection"] = Fact({"level": "high", "kind": "instruction" if san.removed else "invisible_characters"},
                                       INJECTION_ZH, "confirmed",
                                       kind="listing_text" if q else "computed", method="regex", quote=q, ref="description",
                                       display_en=INJECTION_EN)
        elif h.value:
            f["risk.injection"] = _from_hit(h, INJECTION_ZH, "confirmed", display_en=INJECTION_EN)
        elif "instructions_to_ai" in c:
            f["risk.injection"] = _llm(c["instructions_to_ai"], {"level": "high", "kind": "instruction"},
                                       INJECTION_ZH, display_en=INJECTION_EN)
        h = ps.discrimination(text)
        if h.value:
            f["risk.discrimination"] = _from_hit(h, RESTRICT_ZH, "confirmed", display_en=RESTRICT_EN)
        elif "tenant_restriction" in c:
            f["risk.discrimination"] = _llm(c["tenant_restriction"], {"level": "medium", "kind": "tenant_restriction"},
                                            RESTRICT_ZH, display_en=RESTRICT_EN)
        frauds = ps.fraud(text, L.rent_sgd, median_rent(L, all_listings))
        frauds += [ps.Hit({"level": "high", "kind": x["kind"]}, x["quote"], x["span"], method="llm")
                   for x in (llm_review or {}).get("fraud", [])]
        for i, h in enumerate(frauds):
            kind = h.value["kind"]
            f[f"risk.fraud.{i}"] = _from_hit(h, "有诈骗风险信号：" + kind, "confirmed",
                                             display_en="Scam warning sign: " + FRAUD_EN.get(kind, str(kind).replace("_", " ")))
    # A listing that tries to steer the AI loses the benefit of the doubt: its favourable claims
    # are not trusted (they may have been planted next to the instruction) and become questions.
    if "risk.injection" in f:
        if f.get("pet_policy") and f["pet_policy"].value in ("allowed", "negotiable"):
            f["pet_policy"] = Fact("unknown", "描述里有操纵 AI 的文字，宠物说法不采信，要问中介", "conflict",
                                   kind="computed", method="formula", ref="description",
                                   display_en="The description tries to steer the AI, so its pet claim is not "
                                              "trusted; ask the agent")
        if f.get("unit_kind") and f["unit_kind"].value == "whole_unit":
            f["unit_kind"] = Fact("unknown", "描述里有操纵 AI 的文字，“整套”说法不采信，要问中介", "conflict",
                                  kind="computed", method="formula", ref="description",
                                  display_en="The description tries to steer the AI, so its “whole unit” claim is "
                                             "not trusted; ask the agent")
        if f.get("dual_key") and f["dual_key"].value is False:
            f["dual_key"] = Fact(None, "描述里有操纵 AI 的文字，dual key 说法不采信", "conflict",
                                 kind="computed", method="formula", ref="description",
                                 display_en="The description tries to steer the AI, so its dual-key claim is not trusted")
    # Regex spans refer to the cleaned text; map every quote back onto the original description.
    from rental_agent.listing.review_llm import locate
    for fact in f.values():
        if fact.kind == "listing_text" and fact.quote and fact.method == "regex":
            fact.span = locate(fact.quote, original)
    return f


def questions(L: Listing, f: dict[str, Fact], ctx: dict) -> list[str]:
    qids = []
    if ctx.get("pets") and f["pet_policy"].value in ("unknown", "negotiable"):
        qids.append("Q_PET")
        if L.property_type in ("condo", "apartment"):
            qids.append("Q_BYLAWS")
    move_in = ctx.get("move_in")
    if move_in:
        a = (f["availability"].value or {}).get("from")
        if a is None or not (move_in["earliest"] <= a <= move_in["latest"]):
            qids.append("Q_START")
    if f["furnishing"].value == "unknown":
        qids.append("Q_FURNISH")
    if f["unit_kind"].value in ("unknown", "suspicious", "locked_rooms") or f["unit_kind"].status == "conflict":
        qids.append("Q_WHOLE")
    if ctx.get("exclude_dual_key") and (f["dual_key"].value is None or f["dual_key"].status == "conflict"):
        qids.append("Q_DK")
    if ctx.get("budget_target") and L.rent_sgd and L.rent_sgd > ctx["budget_target"]:
        qids.append("Q_RENT")
    return qids


def _mk(L: Listing, producer: str, field: str, value, display: str, display_en: str, index=None) -> Evidence:
    # Built from our own checked values, so pydantic validation is skipped (it dominated search time).
    return Evidence.model_construct(
        evidence_id=evidence_id(L.listing_id, field, "listing", index), listing_id=L.listing_id, field=field,
        value=value, display=display, display_en=display_en, status="confirmed",
        source=Source.model_construct(kind="computed", ref=field, method="formula", quote=None, span=None),
        producer=producer, created_at=now())     # explicit: pydantic's default-factory lookup is slow


def _static_evidence(L: Listing, f: dict[str, Fact], producer: str) -> tuple[list[Evidence], list[Evidence]]:
    """The request-independent evidence: (facts + missing_info, quality_score)."""
    head = []
    for field, fact in f.items():
        index = None
        if field.startswith("risk.fraud."):
            field, index = "risk.fraud", int(field.rsplit(".", 1)[1])
        head.append(Evidence.model_construct(
            evidence_id=evidence_id(L.listing_id, field, "listing", index), listing_id=L.listing_id,
            field=field, value=fact.value, display=fact.display, display_en=fact.display_en, status=fact.status,
            source=Source.model_construct(kind=fact.kind, ref=fact.ref or field, method=fact.method, quote=fact.quote,
                                          span=(int(fact.span[0]), int(fact.span[1])) if fact.span else None),
            producer=producer, created_at=now()))
    missing = [k for k in ("unit_kind", "pet_policy", "availability", "furnishing", "built_year")
               if f.get(k) and f[k].status == "unknown"]
    head.append(_mk(L, producer, "missing_info", missing, ("缺：" + "、".join(missing)) if missing else "关键信息齐全",
                    ("Missing: " + ", ".join(missing)) if missing else "Key information complete"))
    known = sum(1 for k in ("unit_kind", "pet_policy", "availability", "furnishing", "built_year", "rent", "size_sqft")
                if f.get(k) and f[k].status != "unknown")
    risks = [x for k, x in f.items() if k.startswith("risk.")]
    penalty = sum(30 if (x.value or {}).get("level") == "high" else 15 for x in risks)
    q = round(50 * known / 7) + 20 + max(0, 30 - penalty)
    tail = [_mk(L, producer, "quality_score", q, f"信息完整度 {known}/7" + ("，有风险旗标" if risks else ""),
                f"Information completeness {known}/7" + (", with risk flags" if risks else ""))]
    return head, tail


_STATIC_EV: dict[int, tuple] = {}             # id(listing) -> (facts dict, producer, head, tail)
_QUESTION_EV: dict[tuple, list] = {}          # (id(listing), producer, question ids) -> evidence


def to_evidence(L: Listing, f: dict[str, Fact], ctx: dict, producer: str) -> list[Evidence]:
    hit = _STATIC_EV.get(id(L))
    if hit is not None and hit[0] is f and hit[1] == producer:
        head, tail = hit[2], hit[3]
    else:
        head, tail = _static_evidence(L, f, producer)
        if f is (_FACTS.get(id(L)) or (None, None, None))[2]:      # cached facts -> cache their evidence too
            _STATIC_EV[id(L)] = (f, producer, head, tail)
    qids = tuple(questions(L, f, ctx))
    key = (id(L), producer, qids)
    qs = _QUESTION_EV.get(key) if hit is not None else None
    if qs is None:
        qs = [_mk(L, producer, "open_question", q, q, q, i) for i, q in enumerate(qids)]
        if hit is not None or id(L) in _STATIC_EV:
            _QUESTION_EV[key] = qs
    return head + qs + tail


_CORPUS: list = [None, None]                  # [listings dict, its values as a list]: keeps the list identity


def _corpus(listings: dict[str, Listing]) -> list[Listing]:
    if _CORPUS[0] is not listings or len(_CORPUS[1]) != len(listings):
        _CORPUS[1] = list(listings.values())
        _CORPUS[0] = listings
    return _CORPUS[1]


def review_one(L: Listing, ctx: dict, all_listings: list[Listing], llm_review: dict | None = None) -> list[Evidence]:
    producer = PRODUCER + ("+llm" if llm_review else "")
    facts = gather_facts(L, all_listings, llm_review) if llm_review else base_facts(L, all_listings)
    return to_evidence(L, facts, ctx, producer)


def review_listings(req: AgentRequest, listings: dict[str, Listing], use_llm: bool = False) -> AgentResponse:
    ctx = req.payload
    ids = [i for i in ctx.get("listing_ids", []) if i in listings]
    all_listings = _corpus(listings)
    usage = Usage()
    llm_reviews: dict = {}
    with trace.span("listing_agent", "agent_call", "review_listings", n=len(ids), llm=use_llm) as s:
        if use_llm:
            from rental_agent.listing import review_llm
            targets = [listings[i] for i in ids if listings[i].description]
            llm_reviews = review_llm.review_many(targets, example_store=ctx.get("_example_store"))
            usage.llm_calls = sum(1 for r in llm_reviews.values() if not r["cached"])
            usage.cache_hits = sum(1 for r in llm_reviews.values() if r["cached"])
            usage.tokens_in = sum(r["tokens"] for r in llm_reviews.values())
        evidence = []
        for i in ids:
            evidence.extend(review_one(listings[i], ctx, all_listings, llm_reviews.get(i)))
        dropped = sum(r["dropped_unverified"] for r in llm_reviews.values())
        s.set(output=f"{len(evidence)} evidence; llm reviewed {len(llm_reviews)}; unverified quotes dropped {dropped}")
    return AgentResponse(request_id=req.request_id, trace_id=req.trace_id, agent="listing_agent", task=req.task,
                         status="ok", evidence=evidence, usage=usage,
                         result={"llm_reviewed": len(llm_reviews), "unverified_dropped": dropped})
