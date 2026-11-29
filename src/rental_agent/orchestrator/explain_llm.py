"""Recommendation reasons written by the LLM, grounded by construction.

1. Context isolation: the model sees only an evidence table (aliases E1…, S1…), never
   descriptions or raw fields.
2. Placeholders: it must write values as {E3}; it may not type numbers or names.
3. Validation (code): every sentence cites evidence, every placeholder exists, and no
   digits, prices, numerals with units or known place/building/line names appear outside
   placeholders; comparisons must cite a score item (S…).
4. Rendering fills placeholders with the evidence's display text.
5. One retry with the validator's complaints; then the deterministic fallback.
lang="en": the same pipeline with an English prompt, the English evidence texts (display_en) and
English versions of the language-specific checks. The Chinese prompt is untouched, so cached zh
calls still hit.
"""
from __future__ import annotations

import re
from functools import lru_cache

from pydantic import BaseModel, Field

from rental_agent import llm
from rental_agent.contracts import ReasonItem, ScoreBreakdown, UserRequirement
from rental_agent.orchestrator.evidence_store import EvidenceStore
from rental_agent.orchestrator.explain import fallback_reasons
from rental_agent.orchestrator.scoring import LABELS, LABELS_EN

FIELDS = ["rent", "size_sqft", "built_year", "property_type", "commute_min", "walk_mrt_min",
          "availability", "pet_policy", "unit_kind", "dual_key", "furnishing", "area_flag", "lease_terms"]


def grade(label: str, score: int) -> str:
    """Score items carry a judgement, not the fact again (the fact is an E item)."""
    word = "很好" if score >= 80 else "不错" if score >= 60 else "一般" if score >= 40 else "较差"
    return f"{label}{word}"


def grade_en(label: str, score: int) -> str:
    word = "very good" if score >= 80 else "good" if score >= 60 else "fair" if score >= 40 else "poor"
    return f"{label} {'are' if label.endswith('s') else 'is'} {word}"          # "Commute is very good"
COMPARATIVE = re.compile(r"正好|刚好|接上|便宜|低于|高于|比|离.{0,4}近|很近|很新|较新|偏|超过|不到|以内|划算|性价比")
NUMERAL_UNIT = re.compile(r"[一二两三四五六七八九十百千万半]+\s*(分钟|站|年|米|公里|套|个|房|千|万|块|元|月|天|号线)")

SYSTEM = """You write short Chinese reasons why a rental listing suits this user, using ONLY the evidence table.
Rules:
1. Write every fact through a placeholder such as {E3} or {S2}. Never type digits, prices, years, station names,
   building names, road names or MRT line names yourself.
2. Each item lists every id it uses in "evidence".
3. reasons: 2-3 items, strongest first, matching what the user cares about. caveats: up to 2 items about evidence
   whose status is unknown / inferred / conflict, or risks — things the user should check.
4. Comparisons or judgements ("正好接上", "比预算低", "离地铁近") must cite an S item.
5. A placeholder expands to its whole value text exactly as shown in the table (e.g. {E7} -> "走 3 分钟到 Dhoby Ghaut 站").
   Do not repeat words that are already in that text; between placeholders write only short glue such as "，" "；" "而且".
   Good: "{E5}，{E7}"   Good: "{E3}的楼"   Bad: "通勤门到门约{S1}" (S1 already says 门到门约…)   Bad: "走到地铁{E7}".
6. At most 30 Chinese characters per item besides placeholders. Plain wording, no marketing."""

SYSTEM_EN = """You write short English reasons why a rental listing suits this user, using ONLY the evidence table.
Rules:
1. Write every fact through a placeholder such as {E3} or {S2}. Never type digits, prices, years, station names,
   building names, road names or MRT line names yourself.
2. Each item lists every id it uses in "evidence".
3. reasons: 2-3 items, strongest first, matching what the user cares about. caveats: up to 2 items about evidence
   whose status is unknown / inferred / conflict, or risks — things the user should check.
4. Comparisons or judgements ("fits your move-in date", "under budget", "close to the MRT") must cite an S item.
   Reasons are strengths; a weak point (an S item scored below 60) belongs in caveats, not in reasons.
5. A placeholder expands to its whole value text exactly as shown in the table (e.g. {E7} -> "3 min walk to Dhoby Ghaut
   station"). Do not repeat words that are already in that text; between placeholders write only short glue such as
   ":" "," ";" "and". Put a judgement right before its own fact.
   Good: "{S1}: {E5}"   Good: "{E5}; {E7}"   Good: "{E2} and {E9}"   Bad: "commute {S1}" (S1 already says Commute...)
   Bad: "walk {E7}" (E7 already says walk).
6. At most 12 English words per item besides placeholders. Write in English only. Plain wording, no marketing."""

# English versions of the language-specific checks.
COMPARATIVE_EN = re.compile(
    r"(?i)\b(than|cheap\w*|pricier|below|above|under|over|exceed\w*|within|close|near\w*|newer|brand[- ]new|"
    r"just right|exactly|perfect\w*|ideal|great|excellent|good value|value for money|bargain|affordable|fits?|"
    r"matches|lines? up)\b")
NUMERAL_UNIT_EN = re.compile(
    r"(?i)\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|"
    r"hundred|thousand|half|a few|several|dozen)[\s-]*(minutes?|mins?|stops?|stations?|years?|yrs?|metres?|meters?|"
    r"km|kilometres?|kilometers?|rooms?|bedrooms?|months?|weeks?|days?|dollars?|bucks|k|blocks?|floors?)\b")
LINES_EN = ("east-west line", "north-south line", "north east line", "circle line", "downtown line",
            "thomson-east coast line")
GLUE_STOP = {"and", "the", "but", "with", "for", "from", "its", "has", "also", "plus", "while", "yet"}
# First words of English display texts that read as ordinary words mid-sentence ("..., built in 2015").
LOWER_MID = {"built", "walk", "listing", "rent", "size", "year", "price", "no", "not", "whole", "it's", "available",
             "fully", "partly", "unfurnished", "furnishing", "dual-key", "about", "inside", "in", "minimum", "move-in",
             "lines", "within", "co-living", "studio", "restricts", "scam", "information", "key", "missing", "condo",
             "apartment", "landed", "other", "meets", "does", "exit", "take", "change", "commute", "neighbourhood",
             "pets", "building", "listed", "the", "this", "has", "description", "surroundings", "move"}


class Item(BaseModel):
    template: str
    evidence: list[str] = Field(default_factory=list)


class ExplainOut(BaseModel):
    reasons: list[Item] = Field(default_factory=list)
    caveats: list[Item] = Field(default_factory=list)


@lru_cache(maxsize=1)
def gazetteer() -> tuple[str, ...]:
    """Names the model must never type: stations, lines, buildings in the snapshot."""
    from rental_agent.data.snapshot import load_snapshot
    from rental_agent.geo.transit import LINE_NAME, load_graph
    names = {s.name.lower() for s in load_graph().st.values()} | {v.lower() for v in LINE_NAME.values()}
    for l in load_snapshot():
        if l.building and len(l.building) >= 4:
            names.add(l.building.lower())
    return tuple(sorted(n for n in names if len(n) >= 3))


@lru_cache(maxsize=1)
def _gazetteer_en() -> re.Pattern:
    """Whole-word match: English glue words must not trip on names inside them ('mber' in 'December')."""
    names = sorted(set(gazetteer()) | set(LINES_EN), key=len, reverse=True)
    return re.compile(r"(?<![a-z])(" + "|".join(re.escape(n) for n in names) + r")(?![a-z])")


def table(lid: str, ev: EvidenceStore, sb: ScoreBreakdown, lang: str = "zh") -> tuple[str, dict]:
    en = lang == "en"
    rows, alias = [], {}
    n = 0

    def shown(e):              # in English the alias carries the English text, so rendering needs no lang
        return e.model_copy(update={"display": e.display_en or e.display}) if en else e
    for f in FIELDS:
        e = ev.get(lid, f)
        if e:
            n += 1
            e = shown(e)
            alias[f"E{n}"] = e
            rows.append(f"E{n} | {f} | {e.display} | status={e.status}")
    for e in ev.all_for(lid, "risk"):
        n += 1
        e = shown(e)
        alias[f"E{n}"] = e
        rows.append(f"E{n} | {e.field} | {e.display} | status={e.status}")
    for k, p in enumerate((p for p in sb.parts if p.weight > 0), 1):
        if en:
            item = p.model_copy(update={"why": grade_en(LABELS_EN.get(p.dim, "Surroundings"), p.score)})
        else:
            label = LABELS.get(p.dim, "周边")
            item = p.model_copy(update={"why": grade(label, p.score)})
        alias[f"S{k}"] = item
        rows.append(f"S{k} | score.{p.dim} (weight {p.weight:g}) | {item.why} | {p.score}/100")
    return "\n".join(rows), alias


def validate(out: ExplainOut, alias: dict, lang: str = "zh") -> list[str]:
    en = lang == "en"
    errors = []
    for kind, items in (("reason", out.reasons), ("caveat", out.caveats)):
        for it in items:
            used = set(re.findall(r"\{([ES]\d+)\}", it.template))
            if not it.evidence and not used:
                errors.append(f"{kind} '{it.template}' cites no evidence")
            for a in used | set(it.evidence):
                if a not in alias:
                    errors.append(f"{kind} '{it.template}' uses unknown id {a}")
            bare = re.sub(r"\{[ES]\d+\}", "", it.template)
            if re.search(r"[0-9０-９$]|S\$", bare):
                errors.append(f"{kind} '{it.template}' types a number or price outside placeholders")
            if (NUMERAL_UNIT_EN if en else NUMERAL_UNIT).search(bare):
                errors.append(f"{kind} '{it.template}' types a quantity outside placeholders")
            low = bare.lower()
            if en:
                m_name = _gazetteer_en().search(low)
                hit = m_name.group(1) if m_name else None
            else:
                hit = next((g for g in gazetteer() if g in low), None)
            if hit:
                errors.append(f"{kind} '{it.template}' types the name '{hit}' outside placeholders")
            if (COMPARATIVE_EN if en else COMPARATIVE).search(bare) and \
                    not any(a.startswith("S") for a in used | set(it.evidence)):
                errors.append(f"{kind} '{it.template}' makes a comparison without an S item")
            # a judgement (S) may only be paired with facts (E) of the same dimension
            from rental_agent.orchestrator.evidence_store import DIM_FIELDS
            s_dims = {alias[a].dim for a in used if a.startswith("S") and a in alias}
            e_fields = {alias[a].field for a in used if a.startswith("E") and a in alias}
            if s_dims and e_fields and not any(f in DIM_FIELDS.get(d, []) for d in s_dims for f in e_fields):
                errors.append(f"{kind} '{it.template}' pairs a judgement with a fact from another dimension")
            vals = [re.sub(r"\s", "", (alias[a].display if hasattr(alias[a], "display") else alias[a].why))
                    for a in re.findall(r"\{([ES]\d+)\}", it.template) if a in alias]
            if en:
                # English texts share openings ("Listing says ..."), so compare whole values, not prefixes.
                ids = re.findall(r"\{([ES]\d+)\}", it.template)
                twice = len(ids) != len(set(ids)) or any(a == b or (len(a) >= 10 and a in b)
                                                         for i, a in enumerate(vals) for j, b in enumerate(vals) if i != j)
            else:
                twice = any(len(a) >= 6 and a[:6] in b for i, a in enumerate(vals) for j, b in enumerate(vals) if i != j)
            if twice:
                errors.append(f"{kind} '{it.template}' states the same fact twice")
            if en:
                for m in re.finditer(r"\{([ES]\d+)\}", it.template):
                    x = alias.get(m.group(1))
                    if x is None:
                        continue
                    value = x.display if hasattr(x, "display") else x.why
                    before = re.sub(r"\{[ES]\d+\}", " ", it.template[:m.start()])
                    words = [w for w in re.findall(r"[a-z]+", before.lower())[-2:] if len(w) >= 3 and w not in GLUE_STOP]
                    if any(w in re.findall(r"[a-z]+", value.lower())[:3] for w in words):
                        errors.append(f"{kind} '{it.template}' repeats words already inside {{{m.group(1)}}}")
                        break
                continue
            for m in re.finditer(r"\{([ES]\d+)\}", it.template):
                x = alias.get(m.group(1))
                if x is None:
                    continue
                value = re.sub(r"\s", "", x.display if hasattr(x, "display") else x.why)
                glue = re.sub(r"\s|\{[ES]\d+\}", "", it.template[max(0, m.start() - 6):m.start()])
                if len(glue) >= 2 and any(glue[-k:] in value[:8] for k in (2, 3, 4) if len(glue) >= k):
                    errors.append(f"{kind} '{it.template}' repeats words already inside {{{m.group(1)}}}")
                    break
    if not out.reasons:
        errors.append("no reasons")
    return errors


def render(it: Item, alias: dict, lang: str = "zh") -> ReasonItem:
    en = lang == "en"

    def sub(m):
        x = alias[m.group(1)]
        value = x.display if hasattr(x, "display") else x.why
        if en and value:
            before = it.template[:m.start()].rstrip()
            first = re.match(r"[A-Za-z][A-Za-z'-]*", value)
            if before and before[-1] not in ".!?" and first and first.group(0).lower() in LOWER_MID:
                value = value[0].lower() + value[1:]           # "..., built in 2015" mid-sentence
        return value
    text = re.sub(r"\{([ES]\d+)\}", sub, it.template)
    if en and text:
        text = text[0].upper() + text[1:]
    ids = []
    for a in dict.fromkeys(re.findall(r"\{([ES]\d+)\}", it.template) + it.evidence):
        x = alias.get(a)
        if x is None:
            continue
        ids += [x.evidence_id] if hasattr(x, "evidence_id") else list(x.evidence_ids)
    return ReasonItem(template=it.template, text=text, evidence_ids=list(dict.fromkeys(ids)))


def explain(sb: ScoreBreakdown, ev: EvidenceStore, flags: list[str], req: UserRequirement, lang: str = "zh"
            ) -> tuple[list[ReasonItem], list[ReasonItem], str]:
    """(reasons, caveats, grounding) where grounding is 'llm_validated' or 'fallback_template'."""
    en = lang == "en"
    tbl, alias = table(sb.listing_id, ev, sb, lang)
    labels = LABELS_EN if en else LABELS
    priorities = sorted(((p.weight, labels.get(p.dim, p.dim)) for p in sb.parts if p.weight > 0), reverse=True)[:4]
    prompt = f"User cares most about: {', '.join(n for _, n in priorities)}. Has pets: {bool(req.pets)}.\n" \
             f"Evidence table (id | field | value | status):\n{tbl}\n\nWrite the JSON."
    task, system = ("explain:en:v1", SYSTEM_EN) if en else ("explain:v1", SYSTEM)
    errors: list[str] = []
    for attempt in range(2):
        p = prompt if not errors else prompt + "\n\nYour previous answer broke these rules, fix them:\n- " + \
            "\n- ".join(errors[:6])
        try:
            out = llm.generate(task, system, p, ExplainOut).parsed
        except llm.LLMUnavailable:
            break
        errors = validate(out, alias, lang)
        if not errors:
            return ([render(i, alias, lang) for i in out.reasons[:3]], [render(i, alias, lang) for i in out.caveats[:2]],
                    "llm_validated")
    reasons, caveats = fallback_reasons(sb, ev, flags, lang=lang)
    return reasons, caveats, "fallback_template"
