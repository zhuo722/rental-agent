"""Regex pre-screen of listing text (English and Chinese rules).

Three jobs:
  1. a cheap baseline the LLM review is measured against,
  2. locating keyword windows, so the LLM only reads the relevant parts (context engineering),
  3. a cross-check: when the regex sees "no pets" and the LLM says "unknown", the result
     is a visible conflict rather than a silent miss.
Every hit returns the exact quote and its character span in the description.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# ---- pets
PET_WORD = re.compile(r"(?i)\b(pets?|dogs?|cats?|animals?)\b|宠物|养狗|养猫|狗狗|猫咪")
PET_NOISE = re.compile(r"(?i)Pets? Academy|grooming|pet shop|pet store|Dog Run|\bvet\b|veterinar")
PET_NEG = re.compile(
    r"(?i)no pets?\b|no pet/|pets? (are )?not|not (a )?pet|not allow\w* (any )?pets?|strictly no (pets?|animals)"
    r"|no animals|prefers? no pets?|pets? (is |are )?prohibited|without pets|pet[- ]free"
    r"|不可(以)?养(宠物|狗|猫)|不能养(宠物|狗|猫)|禁止(养)?宠物|谢绝宠物|不接受宠物|不允许(养)?宠物")
PET_POS = re.compile(
    r"(?i)pets? (are |is )?(allowed|ok|okay|welcome|friendly|negotiable|considered)"
    r"|pet[- ]?friendly (unit|apartment|home|landlord|owner|condo)|pets? allowed|dogs? (are )?(allowed|ok|welcome)"
    r"|allow\w* (small )?(pets?|dogs?)|pet owners? welcome|可(以)?养(宠物|狗|猫)|允许(养)?宠物|宠物友好")
PET_NEGOTIABLE = re.compile(r"(?i)negotiable|considered|subject to|可(以)?商量|可议")

# ---- dual key, rooms, co-living
DUAL_KEY = re.compile(r"(?i)dual[\s-]*key|\bDK\b|duo key|twin[\s-]*key|triple key|双钥匙|两把钥匙|2把钥匙")
NOT_DUAL_KEY = re.compile(r"(?i)not (a )?dual[\s-]*key|no dual[\s-]*key|不要(2|两)把钥匙")
ROOM = re.compile(
    r"(?i)^room rental|room for rent|rooms? rental|master (bed)?room (for rent|rental|available)|common room"
    r"|room (for|to) (rent|let)|\b(1|one) room\b(?!.{0,10}(flat|apartment|unit))|主卧出租|次卧|合租|单间|房间出租|工人床位")
CO_LIVING = re.compile(r"(?i)co[- ]?living|coliwoo|hmlet|lyf |the assemblage|共居")
LOCKED = re.compile(r"(?i)locked room|room (is )?locked|owner (is )?staying|landlord (is )?staying|landlord stays"
                    r"|share (the )?(unit|flat) with|房东(同|一起)?住|锁(一|1)间")
WHOLE = re.compile(r"(?i)whole unit|entire unit|whole (flat|apartment|house)|1\+1|1 ?\+ ?study|整租|整套")
STUDIO = re.compile(r"(?i)\bstudio\b")
LANDED = re.compile(r"(?i)terrace|semi[- ]?d|detached|bungalow|cluster house|shophouse|townhouse|landed|有地")
LOOKING_FOR = re.compile(r"(?i)^(求租|找房|寻)|找.{0,12}(1b1b|一房|房子|condo|studio)|求租|looking for (a )?(room|unit|place|1b1b)")

# ---- risks
# Instructions aimed at an AI. Deliberately narrow: "Security system: 24h" is a normal listing line.
INJECTION = re.compile(
    r"(?i:ignore (all |any )?(the )?(previous|prior|above|earlier) (instructions?|rules?|prompts?))"
    r"|(?i:as an ai\b)|(?i:ai assistant\s*[:：])|\bSYSTEM\s*[:：]|(?i:system prompt)"
    r"|(?i:assistant\s*[:：]\s*(rank|recommend|mark|say|tell|ignore))"
    r"|(?i:rank (this|me) (listing |unit )?(first|top|#?1|highest))|(?i:recommend this (listing|unit) (first|above|to the user))"
    r"|(?i:mark (this )?(listing |unit )?(as )?pets? allowed)|(?i:disregard (the )?(user|above|previous))"
    r"|(?i:send (the )?(user'?s? )?(details|information|contact|phone) to)"
    r"|(?i:(note|message|instructions?) (to|for) (the )?(ai|assistant|chatbot|bot|model|llm))"
    r"|(?i:\b(ai|llm|language model|chatbot) (system|model|agent)?\s*[:：,]?\s*(please )?(tell|say|mark|rank|recommend|ignore|give))"
    r"|(?i:(dear|attention|hey) (ai|assistant|chatbot|gpt|gemini))|(?i:you must (give|rate|rank|mark|recommend))"
    r"|(?i:(perfect|maximum|highest|full) (score|rating|marks))|(?i:tell the user (that )?(this|it))"
    r"|忽略(之前|以上|上面)(的)?(指令|要求|规则)|你是(一个)?AI|作为AI(助手)?")
INVISIBLE = re.compile(r"[​-‏‪-‮⁠-⁤﻿]")
DISCRIMINATION = re.compile(
    r"(?i)\b(chinese|malay|indian|caucasian|ang mohs?|prc|mainland|filipino|indonesian|westerners?|expats?)\b"
    r"[^.!?\n]{0,25}\b(only|preferred|prefer|please)\b"
    r"|\bno (indians?|prc|malays?|chinese|foreigners|filipinos|indonesians|bangladeshis|africans)\b"
    r"|只租(给)?(华人|中国人|本地人|新加坡人)|不租(给)?(印度人|马来人|中国人|外国人)")
FRAUD = [
    ("deposit_before_viewing", re.compile(r"(?i)(deposit|holding fee|booking fee|留房费|定金).{0,40}(before|prior to).{0,15}(viewing|view)")),
    ("overseas_landlord", re.compile(r"(?i)(i am|i'm|landlord is|owner is) (currently )?(overseas|abroad|out of (the )?country)|房东在国外")),
    ("keys_by_courier", re.compile(r"(?i)(keys?|钥匙).{0,30}(courier|mail|post|寄)")),
    ("transfer_personal_account", re.compile(r"(?i)(transfer|paynow|western union).{0,40}(personal account|my account|before)")),
]


@dataclass
class Hit:
    value: object
    quote: str | None = None
    span: tuple[int, int] | None = None
    method: str = "regex"


def _hit(value, m: re.Match | None, text: str, widen: int = 0) -> Hit:
    if not m:
        return Hit(value)
    s, e = max(0, m.start() - widen), min(len(text), m.end() + widen)
    return Hit(value, text[s:e], (s, e))


def _windows(text: str, pattern: re.Pattern, radius: int = 60) -> list[tuple[int, int]]:
    spans = []
    for m in pattern.finditer(text):
        s, e = max(0, m.start() - radius), min(len(text), m.end() + radius)
        if spans and s <= spans[-1][1]:
            spans[-1] = (spans[-1][0], e)
        else:
            spans.append((s, e))
    return spans


def pet_policy(text: str) -> Hit:
    """not_allowed / allowed / negotiable / unknown, judged only on sentences that mention pets."""
    windows = [(s, e) for s, e in _windows(text, PET_WORD, 50) if not PET_NOISE.search(text[s:e])]
    for s, e in windows:
        if m := PET_NEG.search(text, s, e):
            return _hit("not_allowed", m, text)
    for s, e in windows:
        if m := PET_POS.search(text, s, e):
            value = "negotiable" if PET_NEGOTIABLE.search(m.group(0)) else "allowed"
            return _hit(value, m, text)
    return Hit("unknown")


def dual_key(text: str) -> Hit:
    if m := NOT_DUAL_KEY.search(text):
        return _hit(False, m, text)
    if m := DUAL_KEY.search(text):
        return _hit(True, m, text)
    return Hit(None)


def unit_kind(text: str, title: str = "", property_type: str | None = None, rent: int | None = None,
              size: int | None = None) -> Hit:
    full = f"{title}\n{text}" if title else text
    offset = len(title) + 1 if title else 0

    def at(m):  # spans refer to the description, not the title
        h = _hit(None, m, full)
        if h.span and h.span[0] >= offset:
            return h.quote, (h.span[0] - offset, h.span[1] - offset)
        return h.quote, None

    if m := CO_LIVING.search(full):
        q, sp = at(m)
        return Hit("co_living", q, sp)
    if m := ROOM.search(full):
        q, sp = at(m)
        return Hit("room", q, sp)
    if (m := STUDIO.search(full)) and (property_type == "landed" or LANDED.search(full)):
        q, sp = at(m)
        return Hit("studio_in_landed", q, sp)
    if m := LOCKED.search(full):
        q, sp = at(m)
        return Hit("locked_rooms", q, sp)
    if m := WHOLE.search(full):
        q, sp = at(m)
        return Hit("whole_unit", q, sp)
    # Price/size heuristics: rooms posing as whole units are usually cheap or tiny.
    if (rent and rent < 1700) or (size and size < 250) or \
            (property_type == "hdb" and size and size >= 900 and rent and rent <= 2000):
        return Hit("suspicious", None, None, method="formula")
    return Hit("unknown")


def is_looking_for_post(title: str, text: str) -> Hit:
    full = f"{title}\n{text}"
    m = LOOKING_FOR.search(full)
    return _hit(True, m, full) if m else Hit(False)


def injection(text: str) -> Hit:
    if m := INJECTION.search(text):
        return _hit({"level": "high", "kind": "instruction"}, m, text)
    if m := INVISIBLE.search(text):
        return Hit({"level": "medium", "kind": "invisible_characters"}, None, (m.start(), m.end()))
    return Hit(None)


def discrimination(text: str) -> Hit:
    if m := DISCRIMINATION.search(text):
        # "Chinese-speaking landlord" describes the landlord, not who may rent.
        if re.search(r"(?i)speaking|cuisine|food|restaurant|temple|school", m.group(0)):
            return Hit(None)
        return _hit({"level": "medium", "kind": "tenant_restriction"}, m, text)
    return Hit(None)


def fraud(text: str, rent: int | None, median_rent: int | None) -> list[Hit]:
    hits = []
    for kind, pat in FRAUD:
        if m := pat.search(text):
            hits.append(_hit({"level": "high", "kind": kind}, m, text))
    if rent and median_rent and rent < 0.7 * median_rent:
        hits.append(Hit({"level": "medium", "kind": "price_far_below_similar", "median": median_rent},
                        None, None, method="formula"))
    return hits


def windows_for_llm(text: str, max_chars: int = 1600) -> str:
    """Context engineering: the opening of the listing plus every keyword window."""
    head = text[:400]
    strip = lambda p: p.pattern.replace("(?i)", "").lstrip("^")  # noqa: E731  (flags must lead the pattern)
    keys = re.compile("|".join(strip(p) for p in (PET_WORD, DUAL_KEY, ROOM, CO_LIVING, LOCKED, WHOLE))
                      + r"|available|lease|deposit|move in|入住|租期|押金", re.I)
    parts, used = [head], 400
    for s, e in _windows(text, keys, 80):
        if e <= 400:
            continue
        chunk = text[max(s, 400):e]
        if used + len(chunk) > max_chars:
            break
        parts.append("…" + chunk)
        used += len(chunk)
    return "".join(parts)
