"""Understanding the user: intent routing, requirement extraction, clarification, plans.

Design rule: the LLM labels and extracts; code decides.
  * Approval replies and commands are parsed deterministically (never routed by an LLM).
  * The intent classifier only returns labels; a fixed table maps labels to handlers.
  * Every extracted requirement field must quote the user's own words; values the user
    did not literally state are marked "inferred" and confirmed before acting as filters.
  * What to ask in a clarification is decided by code; at most two rounds.
Understanding is language-agnostic (Chinese and English input alike); only the texts we
produce (clarifications, problems, plans) depend on the reply language.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from rental_agent import llm
from rental_agent.contracts import AmenityNeed, AreaRule, DateWindow, LatLng, Pet, Place, UserRequirement
from rental_agent.geo.areas import GEYLANG, planning_area_name, resolve_area
from rental_agent.i18n import is_en, pick, t

TODAY = date(2026, 11, 28)
INTENTS = ("new_search", "refine", "listing_question", "lease_question", "contact", "feedback", "other")

# ---------------------------------------------------------------- deterministic pre-router
CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
REASONS = [("too_expensive", r"贵|价格|租金|expensive|price"), ("too_far", r"远|通勤|far|commute"),
           ("too_old", r"旧|老|old"), ("too_small", r"小|small|面积"), ("bad_area", r"区域|位置|地段|芽笼|area|location"),
           ("bad_layout", r"户型|格局|layout"), ("pet_risk", r"宠物|狗|猫|pet|dog")]


def _nums(s: str) -> list[int]:
    out = [int(x) for x in re.findall(r"\d+", s)]
    out += [CN_NUM[c] for c in re.findall(r"[一二两三四五六七八九十]", s)]
    return out


def parse_shortlist_reply(text: str, n_items: int) -> list[dict] | None:
    """'保留 1 3，排除 2 太旧 4 太远' / 'keep 1,3 exclude 2 (too old)' -> decisions, or None."""
    t = text.strip()
    if not re.search(r"保留|留下|排除|不要|去掉|keep|exclude|drop|skip|跳过", t, re.I):
        return None
    out: dict[int, dict] = {}
    for part in re.split(r"[；;。\n]|(?=保留|留下|排除|不要|去掉|跳过|keep|exclude|drop|skip)", t, flags=re.I):
        if not part.strip():
            continue
        if re.match(r"\s*(保留|留下|keep)", part, re.I):
            for n in _nums(part):
                out[n] = {"n": n, "decision": "keep"}
        elif re.match(r"\s*(排除|不要|去掉|exclude|drop)", part, re.I):
            for m in re.finditer(r"(\d+|[一二两三四五六七八九十])\s*[号套]?\s*[（(,，]?\s*([^\d，,；;（）()]*)", part):
                n = int(m[1]) if m[1].isdigit() else CN_NUM[m[1]]
                reason = next((code for code, pat in REASONS if re.search(pat, m[2], re.I)), None)
                out[n] = {"n": n, "decision": "exclude", "reason_code": reason or ("other" if m[2].strip() else None),
                          "reason_text": m[2].strip() or None}
        elif re.match(r"\s*(跳过|skip)", part, re.I):
            for n in _nums(part):
                out[n] = {"n": n, "decision": "skip"}
    decisions = [d for n, d in sorted(out.items()) if 1 <= n <= n_items]
    return decisions or None


def parse_send_reply(text: str) -> dict | None:
    """'批准 1' / '全部发送' / '拒绝 2' / '修改 1: 新的正文…' -> {'action', 'n', 'body'}"""
    t = text.strip()
    if m := re.match(r"(修改|改|edit)\s*(\d+)?\s*[:：]\s*(.+)", t, re.S | re.I):
        return {"action": "edit", "n": int(m[2] or 1), "body": m[3].strip()}
    if re.match(r"(全部|都)(批准|发送|发)|approve all|send all", t, re.I):
        return {"action": "approve", "n": "all"}
    if m := re.match(r"(批准|同意|发送|发|approve|send)\s*(\d+)?", t, re.I):
        return {"action": "approve", "n": int(m[2]) if m[2] else 1}
    if m := re.match(r"(拒绝|不发|取消|reject|cancel)\s*(\d+)?", t, re.I):
        return {"action": "reject", "n": int(m[2]) if m[2] else 1}
    return None


COMMANDS = {"/reset": "reset", "/profile": "profile", "/undo": "undo", "/help": "help", "/trace": "trace"}

# Fixed texts the web UI sends when a button is clicked: routed by code, never by the LLM.
BUTTONS = [(re.compile(r"^\s*(联系保留的房源|contact (the )?(kept|saved) listings?)\s*[。.!！]?\s*$", re.I), "contact")]

# ---------------------------------------------------------------- intent classification (LLM)
INTENT_SYSTEM = """You route messages for a Singapore rental assistant. Output JSON only.
Labels:
- new_search: start a search, or change something big (work location, room vs whole unit).
- refine: change a criterion or priority of the current search ("budget up to 3000", "exclude Geylang",
  "commute matters more", "I don't care about dog parks"), or say the results ignore what they asked for
  ("these are not in Sentosa at all", "I said no dual key", "I want to live there, not work there").
- listing_question: a factual question about a specific listing ("can I keep a dog at #3?", "how far is The Sail from MRT?").
- lease_question: rules, process or contract terms of renting ("how much deposit?", "stamp duty?", "diplomatic clause?").
- contact: asks to message agents / arrange viewings.
- feedback: reaction to the qualities of specific listings ("#2 is too old", "this one is actually a room").
- other: anything else (chit-chat, out of scope, or confusion such as "?" / "what are you doing").
Boundary rules: a change that names a listing is feedback; a criterion change without a listing is refine.
Up to two labels, in the order mentioned. listing_refs: listing numbers ("#3") or names the user referred to."""

INTENT_EXAMPLES = """Examples:
"帮我在 one-north 附近找个一房，预算 2500" -> new_search
"预算放到 3000 吧" -> refine
"The Sail 能养猫吗" -> listing_question (refs: The Sail)
"押金一般付几个月" -> lease_question
"给前三套的中介发消息约周末看房" -> contact (refs: #1 #2 #3)
"第二套太旧了" -> feedback (refs: #2)
"房龄无所谓，通勤更重要" -> refine
"预算改成 3000，然后联系前两套" -> refine, contact
"这些根本没在圣淘沙岛上" -> refine
"我是想住在那边，不是在那上班" -> refine
"？你在干啥" -> other
"新加坡哪里好吃" -> other"""


class IntentOut(BaseModel):
    intents: list[Literal["new_search", "refine", "listing_question", "lease_question", "contact", "feedback",
                          "other"]] = Field(default_factory=list)
    confidence: float = 0.5
    listing_refs: list[str] = Field(default_factory=list)


ORDER = ["feedback", "refine", "new_search", "listing_question", "lease_question", "contact", "other"]


def button_intent(message: str) -> IntentOut | None:
    """A UI button text such as '联系保留的房源' / 'Contact the kept listings' (no LLM call)."""
    for pattern, intent in BUTTONS:
        if pattern.match(message):
            return IntentOut(intents=[intent], confidence=1.0)
    return None


def classify(message: str, state: dict) -> IntentOut:
    prompt = (f"{INTENT_EXAMPLES}\n\nConversation state: {state}\n\nMessage: {message}")
    try:
        out = llm.generate("intent:v1", INTENT_SYSTEM, prompt, IntentOut).parsed
    except llm.LLMUnavailable:
        out = keyword_intent(message, state)
    out.intents = sorted(dict.fromkeys(out.intents[:2]), key=ORDER.index) or ["other"]
    return out


def keyword_intent(message: str, state: dict) -> IntentOut:
    """Fallback when no LLM is available."""
    m = message.lower()
    if re.search(r"联系|约看|发消息|contact|viewing|whatsapp", m):
        return IntentOut(intents=["contact"], confidence=0.6)
    if re.search(r"押金|印花税|租约|合同|diplomatic|deposit|stamp duty|lease", m):
        return IntentOut(intents=["lease_question"], confidence=0.6)
    if re.search(r"第\s*\d+\s*套|#\d|\b(number|no\.)\s*\d", m) and \
            re.search(r"太|不|其实|错|\btoo\b|actually|\bnot\b|wrong|don't like", m):
        return IntentOut(intents=["feedback"], confidence=0.6)
    if state.get("has_results") and re.search(r"预算|通勤|排除|不要|改|放宽|没在|不在|budget|exclude|commute|change|"
                                              r"raise|increase|lower|relax|\bnot in\b|aren't in|isn't in", m):
        return IntentOut(intents=["refine"], confidence=0.6)
    if re.search(r"找|租|房|住在|rent|room|unit|1b1b|condo|hdb|looking for|apartment|\bflat\b|bedroom|studio|"
                 r"move in|a place|work (at|in)\b|live (in|on|near)\b", m):
        return IntentOut(intents=["new_search"], confidence=0.6)
    return IntentOut(intents=["other"], confidence=0.4)


# ---------------------------------------------------------------- requirement extraction (LLM)
class Val(BaseModel):
    value: str = ""
    quote: str = ""          # the user's own words supporting the value
    explicit: bool = False   # literally stated (True) or inferred (False)


class ReqOut(BaseModel):
    anchor: Val = Field(default_factory=Val)                 # work / study place (for the commute)
    live_areas: Val = Field(default_factory=Val)             # where the home must be: "Sentosa", "Tiong Bahru"
    budget_target: Val = Field(default_factory=Val)
    budget_max: Val = Field(default_factory=Val)
    unit_kind: Val = Field(default_factory=Val)              # whole_unit | room
    bedrooms_min: Val = Field(default_factory=Val)
    move_in_earliest: Val = Field(default_factory=Val)       # YYYY-MM-DD
    move_in_latest: Val = Field(default_factory=Val)
    pets: Val = Field(default_factory=Val)                   # "dog|Poodle|4" or "cat||"
    max_commute_min: Val = Field(default_factory=Val)
    max_walk_mrt_min: Val = Field(default_factory=Val)
    property_types: Val = Field(default_factory=Val)         # "condo,hdb"
    min_built_year: Val = Field(default_factory=Val)
    exclude_dual_key: Val = Field(default_factory=Val)       # yes | no
    exclude_areas: Val = Field(default_factory=Val)          # "Geylang"
    must_haves: list[str] = Field(default_factory=list)       # raw phrases ("must be near a supermarket")
    nice_to_haves: list[str] = Field(default_factory=list)
    priorities: list[str] = Field(default_factory=list)       # e.g. "commute more important", "don't care about building age"


EXTRACT_SYSTEM = f"""Extract a Singapore rental search requirement from the user's message. Output JSON only.
Today is {TODAY.isoformat()}. For each field give value, the user's exact words in quote, and explicit=true only
if the user literally stated it. Leave value empty when the user did not say anything about the field; never guess
a number. Budgets are monthly SGD numbers ("2.5k" = 2500; "2500 左右" -> budget_target 2500, budget_max empty).
"1 房 1 卫"/"1b1b"/"一房" means bedrooms_min=1 and unit_kind=whole_unit (explicit=false for unit_kind).
"主卧/次卧/room" means unit_kind=room. Dates: "1 月初" -> earliest {date(2027, 1, 1)}, latest {date(2027, 1, 10)};
"mid Jan" -> 2027-01-10..2027-01-20; "ASAP"/"马上" -> {TODAY}..{TODAY + timedelta(days=14)}.
pets: "species|breed|weight_kg". exclude_dual_key=yes when the user rejects dual-key units.
anchor is ONLY where the user works or studies (the commute destination). Where the user wants to LIVE goes to
live_areas (comma-separated), never to anchor: "我要住在圣淘沙" / "live in Tiong Bahru" / "在东海岸找房" -> live_areas.
A complaint that the results are not in a place ("这些根本没在圣淘沙岛上") also means live_areas = that place.
If the user says the budget has no limit ("预算不限", "money is no object"), set budget_max.value to "none".
anchor, live_areas and exclude_areas values must be the English place names used in Singapore (莱佛士坊 -> Raffles
Place, 芽笼 -> Geylang, 圣淘沙 -> Sentosa); the quote stays exactly as the user wrote it."""


def _quote_ok(quote: str, message: str) -> bool:
    norm = lambda s: re.sub(r"\s+", "", s.lower())  # noqa: E731
    return bool(quote) and norm(quote) in norm(message)


def extract(message: str, current: UserRequirement | None) -> tuple[dict, dict, list[str]]:
    """Returns (field values, provenance, raw needs). Unverifiable values are dropped."""
    prompt = f"Current requirement (may be empty): {current.model_dump(exclude_none=True) if current else {}}\n\n" \
             f"User message: {message}"
    try:
        out: ReqOut = llm.generate("extract_requirement:v1", EXTRACT_SYSTEM, prompt, ReqOut).parsed
    except llm.LLMUnavailable:
        out = keyword_extract(message)
    vals, prov = {}, {}
    for name in ("anchor", "live_areas", "budget_target", "budget_max", "unit_kind", "bedrooms_min",
                 "move_in_earliest", "move_in_latest", "pets", "max_commute_min", "max_walk_mrt_min", "property_types",
                 "min_built_year", "exclude_dual_key", "exclude_areas"):
        v: Val = getattr(out, name)
        if not v.value:
            continue
        if not _quote_ok(v.quote, message):
            continue                       # the user never said it: drop
        vals[name] = v.value.strip()
        prov[name] = "user" if v.explicit else "inferred"
    # The user's literal words settle unit type; the model tends to mark it "inferred" anyway.
    if re.search(r"整租|整套|whole[- ]?unit|entire unit|whole (flat|apartment)|"
                 r"\b(whole|entire)\s+(\d|one|two|three)[- ]?(bed(room)?s?|br|room)\b", message, re.I):
        vals["unit_kind"], prov["unit_kind"] = "whole_unit", "user"
    elif re.search(r"单间|主卧|次卧|合租|(?<!whole )\broom\b(?! ?(for|unit))", message, re.I) and vals.get("unit_kind") == "room":
        prov["unit_kind"] = "user"
    # An explicit cap ("最多 3000", "max 2600", "under 3k") is the hard budget, whatever field the model put it in.
    caps = [_int(m[1] or m[2]) for m in re.finditer(
        r"(?:最多|最高|不超过|上限|封顶|at most|max(?:imum)?|up to|no more than|under|below)\s*(?:是|为|:|：)?\s*"
        r"(?:S?\$)?\s*(\d[\d,]*(?:\.\d+)?\s*k?)(?![\d.])|(\d[\d,]*\s*k?)\s*(?:以内|以下|封顶)", message, re.I)]
    num = next((c for c in caps if c and 300 <= c <= 50000), None)       # skips "通勤最多 40 分钟"
    if re.search(r"预算\s*(?:不限|无上限|没有上限|没上限|随意|无所谓|不是问题)|不限预算|不差钱|no budget (?:limit|cap)|budget is (?:no|not an?) (?:issue|object|problem|concern)|money is no object|any budget|unlimited budget|price doesn'?t matter|cost is no object", message, re.I) and not num:
        vals["budget_max"], prov["budget_max"] = "none", "user"             # "预算不限": no cap at all
    if num:
        vals["budget_max"], prov["budget_max"] = str(num), "user"
        if vals.get("budget_target") and _int(vals["budget_target"]) == num:
            vals.pop("budget_target")
            prov.pop("budget_target", None)
    needs = [("must", p) for p in out.must_haves if _quote_ok(p, message) or len(p) < 40] + \
            [("nice", p) for p in out.nice_to_haves if _quote_ok(p, message) or len(p) < 40]
    vals["_priorities"] = out.priorities
    return vals, prov, needs


def keyword_extract(message: str) -> ReqOut:
    """Minimal deterministic extraction for no-LLM mode."""
    out = ReqOut()
    m = message
    if x := re.search(r"(\d[\d,]{2,5})\s*(?:左右|上下)", m):
        out.budget_target = Val(value=x[1].replace(",", ""), quote=x[0], explicit=True)
    if x := re.search(r"(?:最多|不超过|以内|上限|max)\D{0,3}(\d[\d,]{2,5})|(\d[\d,]{2,5})\s*(?:以内|以下)", m):
        num = (x[1] or x[2]).replace(",", "")
        out.budget_max = Val(value=num, quote=x[0], explicit=True)
    if x := re.search(r"1\s*房\s*1\s*卫|1b1b|一房", m, re.I):
        out.unit_kind = Val(value="whole_unit", quote=x[0])
        out.bedrooms_min = Val(value="1", quote=x[0], explicit=True)
    if x := re.search(r"(?<!住)(?:在|at)\s*([A-Za-z][A-Za-z .'-]{2,30}?)\s*(?:上班|工作|附近|office|work)", m):
        out.anchor = Val(value=x[1].strip(), quote=x[1].strip(), explicit=True)
    if x := re.search(r"住在\s*([^\s，,。！!？?；;]{2,12}?)(?:岛上|岛|附近|一带|那边|周边)?(?=[\s，,。！!？?；;]|$)|"
                      r"\blive (?:in|on|near)\s+([A-Z][A-Za-z .'-]{2,30}?)(?=[,.;!?]|$|\s+(?:and|with|budget|for|max|under)\b)",
                      m):
        out.live_areas = Val(value=(x[1] or x[2]).strip(), quote=(x[1] or x[2]).strip(), explicit=True)
    if not out.live_areas.value and (x := re.search(
            r"(?:没在|不在)\s*([^\s，,。！!？?；;]{2,12}?)(?:岛上|岛|附近|一带|那边)?(?=[\s，,。！!？?；;]|$)|"
            r"\b(?:not|aren't|isn't)\s+(?:on|in)\s+([A-Z][A-Za-z .'-]{2,30}?)(?=[,.;!?]|$)", m)) \
            and planning_area_name(x[1] or x[2]):      # "这些根本没在圣淘沙岛上": only for known area names
        out.live_areas = Val(value=(x[1] or x[2]).strip(), quote=(x[1] or x[2]).strip(), explicit=True)
    if x := re.search(r"预算\s*(?:不限|无上限|没有上限|没上限|随意|无所谓|不是问题)|不限预算|不差钱|no budget (?:limit|cap)|budget is (?:no|not an?) (?:issue|object|problem|concern)|money is no object|any budget|unlimited budget|price doesn'?t matter|cost is no object", m, re.I):
        out.budget_max = Val(value="none", quote=x[0], explicit=True)
    if x := re.search(r"狗|dog", m, re.I):
        out.pets = Val(value="dog||", quote=x[0], explicit=True)
    elif x := re.search(r"猫|cat\b", m, re.I):
        out.pets = Val(value="cat||", quote=x[0], explicit=True)
    if x := re.search(r"不要\s*dual\s*key|no dual[- ]key", m, re.I):
        out.exclude_dual_key = Val(value="yes", quote=x[0], explicit=True)
    if x := re.search(r"通勤\s*(\d{2})\s*分钟", m):
        out.max_commute_min = Val(value=x[1], quote=x[0], explicit=True)
    if x := re.search(r"1\s*月初", m):
        out.move_in_earliest = Val(value="2027-01-01", quote=x[0])
        out.move_in_latest = Val(value="2027-01-10", quote=x[0])
    if x := re.search(r"芽笼|geylang", m, re.I):
        out.exclude_areas = Val(value="Geylang", quote=x[0], explicit=True)
    _keyword_extract_en(m, out)
    return out


MONTHS = {m: i for i, ms in enumerate(("jan|january", "feb|february", "mar|march", "apr|april", "may", "jun|june",
                                        "jul|july", "aug|august", "sep|sept|september", "oct|october",
                                        "nov|november", "dec|december"), 1) for m in ms.split("|")}
WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4}


def _keyword_extract_en(m: str, out: ReqOut) -> None:
    """English phrasings for the no-LLM fallback (Chinese patterns above are untouched)."""
    if not out.anchor.value and (x := re.search(
            r"\b(?:work(?:ing)?|office|stud(?:y|ying)|school|campus)\s+(?:is\s+)?(?:at|in|near)\s+"
            r"([A-Za-z0-9][A-Za-z0-9 .'&-]{1,40}?)(?=\s*(?:[,;!?]|\.(?:\s|$)|$|\s+(?:and|but|so|looking|need|want|"
            r"with|max|budget|whole|for)\b))", m, re.I)):
        out.anchor = Val(value=x[1].strip(), quote=x[1].strip(), explicit=True)
    if not out.bedrooms_min.value and (x := re.search(
            r"\b(\d|one|two|three|four)[\s-]*(?:bed(?:room)?s?|br|bdr|bhk)\b", m, re.I)):
        n = WORD_NUM.get(x[1].lower(), x[1])
        out.bedrooms_min = Val(value=str(n), quote=x[0], explicit=True)
        if not out.unit_kind.value:
            out.unit_kind = Val(value="whole_unit", quote=x[0])          # like "1b1b": inferred, confirmed later
    if x := re.search(r"\b(whole|entire)\b[^,.;]{0,25}?\b(unit|flat|apartment|place|house|condo|hdb|bed(?:room)?s?|br)\b",
                      m, re.I):
        out.unit_kind = Val(value="whole_unit", quote=x[0], explicit=True)
    if not out.max_commute_min.value and (x := re.search(
            r"commute[^\d]{0,20}?(\d{2})\s*min|(\d{2})\s*min(?:ute)?s?(?:'|’)?\s*commute", m, re.I)):
        out.max_commute_min = Val(value=x[1] or x[2], quote=x[0], explicit=True)
    if not out.move_in_earliest.value:
        if x := re.search(r"\b(asap|immediately|right away)\b", m, re.I):
            out.move_in_earliest = Val(value=TODAY.isoformat(), quote=x[0])
            out.move_in_latest = Val(value=(TODAY + timedelta(days=14)).isoformat(), quote=x[0])
        elif x := re.search(r"\b(early|beginning of|start of|mid|middle of|late|end of)?[\s-]*(" +
                            "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\b", m, re.I):
            month = MONTHS[x[2].lower()]
            if x[2].lower() == "may" and not x[1] and not re.search(r"\b(in|from|by|move in)\s+may\b", m, re.I):
                return                                    # "may" is usually the verb
            year = TODAY.year if month >= TODAY.month else TODAY.year + 1
            last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)).day
            part = (x[1] or "").lower()
            lo, hi = (1, 10) if part in ("early", "beginning of", "start of") else \
                (10, 20) if part in ("mid", "middle of") else (20, last) if part in ("late", "end of") else (1, last)
            out.move_in_earliest = Val(value=date(year, month, lo).isoformat(), quote=x[0].strip())
            out.move_in_latest = Val(value=date(year, month, hi).isoformat(), quote=x[0].strip())


def _int(s: str) -> int | None:
    m = re.search(r"\d[\d,.]*", s or "")
    if not m:
        return None
    v = float(m.group(0).replace(",", ""))
    return int(v * 1000) if re.search(r"k\b", s, re.I) and v < 100 else int(v)


def _same_place(a: str, b: str) -> bool:
    """'SENTOSA' vs 'Sentosa' vs 'Sentosa Island': the same place said two ways."""
    pa, pb = planning_area_name(a), planning_area_name(b)          # 圣淘沙 / Sentosa -> Southern Islands
    if pa and pa == pb:
        return True
    a, b = re.sub(r"\s*(island|岛上|岛)$", "", a.strip().lower()), re.sub(r"\s*(island|岛上|岛)$", "", b.strip().lower())
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


class Problem(str):
    """A clarification problem: its text (in the reply language) plus the field it is about."""
    field = ""

    def __new__(cls, text: str, field: str):
        obj = super().__new__(cls, text)
        obj.field = field
        return obj


def apply(req: UserRequirement | None, vals: dict, prov: dict, needs: list, geocode, lang: str = "zh"
          ) -> tuple[UserRequirement, list[str]]:
    """Merge extracted values into the requirement. Returns (requirement, problems for clarification)."""
    r = (req or UserRequirement()).model_copy(deep=True)
    problems = []
    if "anchor" in vals:
        places = geocode(vals["anchor"])
        if places:
            r.anchor = places[0]
        else:
            problems.append(Problem(t("problem_place", lang, name=vals["anchor"]), "anchor"))
    for f in ("budget_target", "budget_max", "bedrooms_min", "max_commute_min", "max_walk_mrt_min", "min_built_year"):
        if f in vals and (n := _int(vals[f])) is not None:
            setattr(r, f, n)
    if str(vals.get("budget_max", "")).strip().lower() in ("none", "unlimited", "no limit", "不限"):
        r.budget_max, r.budget_unlimited = None, True
    elif r.budget_max and "budget_max" in vals:
        r.budget_unlimited = False
    if r.budget_target and not r.budget_max and "budget_max" not in vals:
        pass                                   # leave empty: the clarification asks for the ceiling
    if vals.get("unit_kind") in ("whole_unit", "room"):
        r.unit_kind = vals["unit_kind"]
    if "move_in_earliest" in vals:
        try:
            e = date.fromisoformat(vals["move_in_earliest"])
            l = date.fromisoformat(vals.get("move_in_latest") or vals["move_in_earliest"])
            r.move_in = DateWindow(earliest=min(e, l), latest=max(e, l))
        except ValueError:
            problems.append(Problem(t("problem_move_in", lang), "move_in"))
    if "pets" in vals:
        species, breed, weight = (vals["pets"].split("|") + ["", "", ""])[:3]
        species = species if species in ("dog", "cat") else "other"
        r.pets = [Pet(species=species, breed=breed or None, weight_kg=float(weight) if re.fullmatch(r"[\d.]+", weight or "") else None)]
        if "pets" not in r.hard:
            r.hard.append("pets")
    if vals.get("property_types"):
        r.property_types = [p.strip() for p in vals["property_types"].split(",")
                            if p.strip() in ("hdb", "condo", "apartment", "landed")]
    if vals.get("exclude_dual_key") == "yes":
        r.exclude_dual_key = True
        if "exclude_dual_key" not in r.hard:
            r.hard.append("exclude_dual_key")
    if vals.get("exclude_areas"):
        for name in vals["exclude_areas"].split(","):
            name = name.strip()
            if re.search(r"(?i)geylang|芽笼", name):
                if not any(a.name == GEYLANG.name for a in r.areas):
                    r.areas.append(GEYLANG)
            elif name and (rule := resolve_area(name, geocode, "exclude")):
                r.areas.append(rule)
    if vals.get("live_areas"):
        names = [n.strip() for n in re.split(r"[,，、/]|\band\b|和", vals["live_areas"]) if n.strip()]
        for name in names:
            rule = resolve_area(name, geocode, "only")
            if rule is None:
                problems.append(Problem(t("problem_place", lang, name=name), "areas"))
                continue
            r.areas = [a for a in r.areas if not (a.mode == "only" and a.name.lower() == rule.name.lower())] + [rule]
        if "areas" not in r.hard:
            r.hard.append("areas")
        # An earlier "住在圣淘沙" may have been taken as the work place. If the anchor is that same place and this
        # message names no work place, drop it: the clarification then asks where the user works.
        if r.anchor and "anchor" not in vals and any(_same_place(r.anchor.name, n) for n in names):
            r.anchor = None
            r.provenance.pop("anchor", None)
    for strength, phrase in needs:
        r.needs.append(AmenityNeed(need_id=f"n{len(r.needs) + 1}", raw_text=phrase, strength=strength))
    for k, p in prov.items():
        key = {"move_in_earliest": "move_in", "move_in_latest": "move_in", "exclude_areas": "areas",
               "live_areas": "areas"}.get(k, k)
        r.provenance[key] = p
    return r, problems


# ---------------------------------------------------------------- clarification (code decides)
def _opt(label: str, answer: str) -> dict:
    return {"label": label, "answer": answer}


def _questions(r: UserRequirement, lang: str = "zh", only: set[str] | None = None, force: bool = False
               ) -> list[tuple[str, dict]]:
    """(text line, structured question) for every required field that is missing or only inferred
    (with force=True: for every field in `only`, e.g. a work place that could not be found).

    Each option's "answer" is the exact message the UI sends when it is picked; it is worded so
    that extract() understands it in either language (several answers can be joined into one message).
    """
    en = is_en(lang)
    sep = " " if en else ""
    free = t("opt_free", lang)
    out = []

    def want(field):
        return only is None or field in only
    if (r.anchor is None or force) and want("anchor"):
        q = t("q_anchor", lang)
        out.append((q + t("q_anchor_hint", lang),
                    {"field": "anchor", "q": q, "hint": t("q_anchor_hint", lang).strip(" （）()"), "options": [],
                     "free": True, "free_label": free, "free_prefix": pick(lang, "我在 ", "I work at "),
                     "free_suffix": pick(lang, " 上班", "")}))
    if r.budget_max is None and not r.budget_unlimited and want("budget_max"):
        tgt = r.budget_target
        amounts = [tgt + 200, tgt + 300, tgt + 500] if tgt else [2500, 3000, 3500]
        q = t("q_budget", lang)
        out.append((f"{q}{sep}" + " ".join(f"[{a:,}]" for a in amounts) + f" [{free}]",
                    {"field": "budget_max", "q": q,
                     "options": [_opt(f"{a:,}", pick(lang, f"月租最多 {a:,}", f"Max {a:,} a month")) for a in amounts],
                     "free": True, "free_label": free, "free_prefix": pick(lang, "月租最多 ", "Max "),
                     "free_suffix": pick(lang, "", " a month")}))
    if r.unit_kind is None and want("unit_kind"):
        q = t("q_unit", lang)
        opts = [_opt("整套", "要整套"), _opt("单间", "单间也可以")] if not en else \
            [_opt("Whole unit", "Whole unit"), _opt("Room", "A room is fine")]
        out.append((f"{q}{sep}" + " ".join(f"[{o['label']}]" for o in opts),
                    {"field": "unit_kind", "q": q, "options": opts, "free": False}))
    elif r.provenance.get("unit_kind") == "inferred" and want("unit_kind"):
        q = t("q_unit_confirm", lang)
        opts = [_opt("对", "对，要整套"), _opt("单间也可以", "单间也可以")] if not en else \
            [_opt("Yes", "Yes, the whole unit"), _opt("A room is fine too", "A room is fine too")]
        out.append((f"{q}{sep}" + " ".join(f"[{o['label']}]" for o in opts),
                    {"field": "unit_kind", "q": q, "options": opts, "free": False, "confirm": True}))
    if (r.move_in is None or force) and want("move_in"):
        q = t("q_move_in", lang)
        opts = [_opt("12 月", "12 月入住"), _opt("1 月初", "1 月初入住"), _opt("1 月底", "1 月底入住")] if not en else \
            [_opt("December", "Move in December"), _opt("Early January", "Move in early January"),
             _opt("Late January", "Move in late January")]
        out.append((f"{q}{sep}" + " ".join(f"[{o['label']}]" for o in opts) + f" [{free}]",
                    {"field": "move_in", "q": q, "options": opts, "free": True, "free_label": free,
                     "free_prefix": pick(lang, "", "Move in "), "free_suffix": pick(lang, "入住", "")}))
    return out


def _defaults_note(r: UserRequirement, lang: str = "zh") -> str | None:
    defaults = []
    if r.max_commute_min is None:
        defaults.append(t("default_commute", lang))
    if not r.property_types:
        defaults.append(t("default_types", lang))
    return t("clarify_note", lang, items=pick(lang, "；", "; ").join(defaults)) if defaults else None


def clarify(r: UserRequirement, rounds_done: int, lang: str = "zh") -> tuple[str, dict] | None:
    """(text, structured data) asking for every missing required field, with options and the defaults in use.

    data = {"title", "questions": [{"field", "q", "options": [{"label", "answer"}], "free", "free_label",
    "free_prefix", "free_suffix", ...}], "note", "join"}: the UI shows the questions as buttons and sends
    the chosen answers joined with `join` as one chat message (or one at a time; both work).
    """
    if rounds_done >= 2:
        return None
    qs = _questions(r, lang)
    if not qs:
        return None
    title = t("clarify_title", lang, n=len(qs))
    note = _defaults_note(r, lang)
    lines = [title] + [f"{i}. {line}" for i, (line, _) in enumerate(qs, 1)]
    if note:
        lines.append(note)
    return "\n".join(lines), {"title": title, "questions": [q for _, q in qs], "note": note,
                              "join": pick(lang, "，", "; ")}


def clarification(r: UserRequirement, rounds_done: int, lang: str = "zh") -> str | None:
    """One message with every missing required field, options, and the defaults in use."""
    c = clarify(r, rounds_done, lang)
    return c[0] if c else None


def clarify_data(r: UserRequirement, title: str, lang: str = "zh", fields: set[str] | None = None,
                 force: bool = False) -> dict:
    """Structured questions for the given (or all missing) fields, outside the two clarification rounds."""
    return {"title": title, "questions": [q for _, q in _questions(r, lang, fields, force)], "note": None,
            "join": pick(lang, "，", "; ")}


def required_ready(r: UserRequirement) -> bool:
    return not r.missing_required() and r.provenance.get("unit_kind") != "inferred"


# ---------------------------------------------------------------- plans (templates; approvals inserted by code)
PLANS = {
    "new_search": ["理解需求", "缺信息就问", "定位上班地点", "按硬条件预过滤", "并行：审查房源描述 + 计算通勤和周边",
                   "按证据过滤", "打分排序", "生成有出处的推荐理由", "审批 1：你来选保留哪些"],
    "refine": ["更新需求", "只重跑受影响的步骤", "给出新清单和变化"],
    "listing_question": ["找到你说的那套", "查证据库", "缺了就去查", "带出处回答"],
    "lease_question": ["查租约规则表", "不够就检索资料", "带出处回答"],
    "contact": ["确认只联系你保留的房源", "按模板起草，每套附上要问的问题", "外发护栏检查",
                "审批 2：逐条批准", "批准后发送（模拟发件箱）"],
    "feedback": ["记录你的反馈", "更新偏好（会改红线的先问你）", "需要的话重新排序"],
}
PLANS_EN = {
    "new_search": ["Understand the request", "Ask about anything missing", "Locate the work place",
                   "Pre-filter by hard constraints", "In parallel: review listing texts + compute commute and surroundings",
                   "Filter by evidence", "Score and rank", "Write reasons with sources",
                   "Approval 1: you choose which to keep"],
    "refine": ["Update the request", "Re-run only the affected steps", "Show the new list and what changed"],
    "listing_question": ["Find the listing you mean", "Check the evidence store", "Look it up if missing",
                         "Answer with sources"],
    "lease_question": ["Check the tenancy rules table", "Search the documents if needed", "Answer with sources"],
    "contact": ["Confirm only kept listings are contacted", "Draft from the template, with each listing's questions",
                "Outbound guardrail check", "Approval 2: approve each message", "Send after approval (mock outbox)"],
    "feedback": ["Record your feedback", "Update preferences (red-line changes need your OK)", "Re-rank if needed"],
}


def plans(lang: str = "zh") -> dict[str, list[str]]:
    return PLANS_EN if is_en(lang) else PLANS


def plan_for(intents: list[str], lang: str = "zh") -> list[str]:
    table = plans(lang)
    approval_2 = table["contact"][3]
    steps = []
    for it in intents:
        steps += table.get(it, [])
    if "contact" in intents and approval_2 not in steps:
        steps.append(approval_2)       # never possible to skip
    return steps


def default_place(name: str, lat: float, lng: float) -> Place:
    return Place(name=name, latlng=LatLng(lat=lat, lng=lng), source="default")
