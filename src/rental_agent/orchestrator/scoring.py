"""Deterministic weighted scoring (bit-for-bit compatible with a JavaScript reference implementation).

Each dimension turns one or two facts about a listing into a 0–100 sub-score and a
short reason (in Chinese and English: `why` / `why_en`). The total is the weighted mean. No LLM is involved: the same inputs
always give the same ranking, which is what makes the ranking testable and the
recommendation reasons traceable.

`compat_js=True` reproduces the JavaScript reference implementation bit for bit (its
fixed reference date, budget and pet conventions); the golden test checks 198 fixture
listings against it.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date

from rental_agent.config import SNAPSHOT_DATE
from rental_agent.contracts import ScoreBreakdown, ScorePart

DEFAULT_WEIGHTS: dict[str, float] = {
    "commute": 20, "walk": 15, "built": 15, "rent": 10, "pet": 10,
    "avail": 6, "size": 5, "area": 4, "fresh": 3,
}
LABELS = {"commute": "通勤", "walk": "走到地铁", "built": "房龄", "rent": "租金", "pet": "宠物",
          "avail": "入住时间", "size": "面积", "area": "街区", "fresh": "挂牌时间"}
AMENITY_LABELS = {"mrt": "地铁站", "hawker": "熟食中心", "supermarket": "超市", "park": "公园", "dog_run": "狗公园"}
LABELS_EN = {"commute": "Commute", "walk": "Walk to MRT", "built": "Building age", "rent": "Rent", "pet": "Pet policy",
             "avail": "Move-in date", "size": "Size", "area": "Neighbourhood", "fresh": "Listing age"}
AMENITY_LABELS_EN = {"mrt": "MRT station", "hawker": "hawker centre", "supermarket": "supermarket", "park": "park",
                     "dog_run": "dog run"}


def label(dim: str, lang: str = "zh") -> str:
    """Display name of a scoring dimension ('commute' -> 通勤 / Commute)."""
    from rental_agent.i18n import is_en
    return (LABELS_EN if is_en(lang) else LABELS).get(dim, dim)


def js_round(x: float) -> int:
    """JavaScript Math.round: halves go up (Python's round() goes to even)."""
    return math.floor(x + 0.5)


def lin(v: float, best: float, worst: float) -> int:
    """Linear 0–100: `best` scores 100, `worst` scores 0, clamped."""
    return max(0, min(100, js_round(100 * (worst - v) / (worst - best))))


def parse_avail_text(a: str | None, today: date = SNAPSHOT_DATE) -> date | None:
    """Parse normalised availability strings (same rules as the JavaScript reference)."""
    if not a:
        return None
    if "立即" in a:
        return today
    if m := re.match(r"^(\d\d)-(\d\d)", a):
        mo = int(m[1])
        return date(2026 if mo >= 9 else 2027, mo, int(m[2]))
    if m := re.search(r"(\d{4}) 年 (\d+) 月", a):
        return date(int(m[1]), int(m[2]), 10)
    for pat, day in ((r"^(\d+) 月底", 28), (r"^(\d+) 月中", 15), (r"^(\d+) 月", 10)):
        if m := re.match(pat, a):
            mo = int(m[1])
            return date(2026 if mo >= 9 else 2027, mo, day)
    return None


@dataclass
class Facts:
    """Plain values the scorer needs, extracted from evidence by the orchestrator."""
    commute_min: int | None = None        # 99 or more = no MRT station within 3 km
    walk_mrt_min: int | None = None
    built_year: int | None = None
    rent: int | None = None
    pet_policy: str = "unknown"           # allowed / negotiable / not_allowed / unknown
    available_from: date | None = None
    available_text: str | None = None
    size_sqft: int | None = None
    area_core: bool = False               # inside a rule's "core" (e.g. Geylang Lorong 4–24)
    area_mode: str | None = None          # "exclude" / "penalize" / "only" / None
    area_name: str | None = None
    listed_on: date | None = None
    amenity_walk: dict[str, int] = field(default_factory=dict)   # need_id -> walking minutes
    evidence: dict[str, list[str]] = field(default_factory=dict)  # dim -> evidence ids used


@dataclass
class ScoringContext:
    move_in_earliest: date = date(2027, 1, 9)
    move_in_latest: date = date(2027, 1, 9)
    budget_target: int | None = 2700
    budget_max: int | None = 3000
    has_pets: bool = True
    snapshot_date: date = SNAPSHOT_DATE
    weights: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    nice_needs: list[tuple[str, str, int]] = field(default_factory=list)  # (need_id, amenity_type, max_walk)
    compat_js: bool = False
    weights_version: str = "default"


# ---------------------------------------------------------------- dimensions
# Each returns (sub-score, reason in Chinese, reason in English), or None when the fact is unknown.
def d_commute(f: Facts, c: ScoringContext) -> tuple[int, str, str] | None:
    if f.commute_min is None:
        return None
    if f.commute_min >= 99:
        return 0, "附近 3 km 没有地铁站", "No MRT station within 3 km"
    return lin(f.commute_min, 20, 55), f"门到门约 {f.commute_min} 分钟", f"About {f.commute_min} min door to door"


def d_walk(f: Facts, c: ScoringContext) -> tuple[int, str, str] | None:
    if f.walk_mrt_min is None:
        return None
    return (lin(f.walk_mrt_min, 3, 15), f"走 {f.walk_mrt_min} 分钟到最近的站",
            f"{f.walk_mrt_min} min walk to the nearest station")


def d_built(f: Facts, c: ScoringContext) -> tuple[int, str, str]:
    if not f.built_year:
        return 35, "建成年份没写", "Year built not stated"
    return lin(-f.built_year, -2020, -1980), f"{f.built_year} 年建", f"Built in {f.built_year}"


def d_rent(f: Facts, c: ScoringContext) -> tuple[int, str, str]:
    if not f.rent:
        return 50, "价格要私信问", "Price on request"
    target = c.budget_target or ((c.budget_max - 300) if c.budget_max else 2700)
    worst = (c.budget_max + 100) if c.budget_max else target + 400
    return lin(f.rent, target - 400, worst), f"${f.rent:,}", f"${f.rent:,}"


def d_pet(f: Facts, c: ScoringContext) -> tuple[int, str, str]:
    if f.pet_policy == "allowed" or (c.compat_js and f.pet_policy == "negotiable"):
        return 100, "原帖写明可养", "Listing says pets are allowed"
    if f.pet_policy == "negotiable":
        return 80, "原帖写可以商量", "Listing says pets are negotiable"
    if f.pet_policy == "not_allowed":
        return 0, "原帖写明不许养", "Listing says no pets"
    return 35, "原帖没提，要问", "Not mentioned in the listing; ask"


def d_avail(f: Facts, c: ScoringContext) -> tuple[int, str, str]:
    d = f.available_from or parse_avail_text(f.available_text, c.snapshot_date)
    if not d:
        return 50, "入住日期没写", "Move-in date not stated"
    if c.compat_js:
        diff = (d - c.move_in_latest).days
        if abs(diff) <= 7:
            return 100, "和 1 月 9 日到期正好接上", "Lines up with the lease ending on 9 Jan"
        if diff < 0:
            return (max(20, 100 - (-diff - 7) * 2), f"比到期早 {-diff} 天，要谈晚点起租",
                    f"{-diff} days before the lease ends; negotiate a later start")
        return max(0, 100 - (diff - 7) * 4), f"比到期晚 {diff} 天", f"{diff} days after the lease ends"
    if d < c.move_in_earliest:
        gap = (c.move_in_earliest - d).days
        if gap <= 7:
            return 100, "和入住时间正好接上", "Lines up with your move-in date"
        return (max(20, 100 - (gap - 7) * 2), f"比想入住的时间早 {gap} 天，要谈晚点起租",
                f"{gap} days earlier than you want to move in; negotiate a later start")
    if d > c.move_in_latest:
        gap = (d - c.move_in_latest).days
        if gap <= 7:
            return 100, "和入住时间正好接上", "Lines up with your move-in date"
        return (max(0, 100 - (gap - 7) * 4), f"比想入住的时间晚 {gap} 天",
                f"{gap} days later than you want to move in")
    return 100, "在想入住的时间范围内", "Within your move-in window"


def d_size(f: Facts, c: ScoringContext) -> tuple[int, str, str]:
    if not f.size_sqft:
        return 40, "面积没写", "Size not stated"
    return lin(f.size_sqft, 550, 250), f"{f.size_sqft} sqft", f"{f.size_sqft} sqft"


def d_area(f: Facts, c: ScoringContext) -> tuple[int, str, str]:
    from rental_agent.i18n import place
    if c.compat_js:
        if f.area_core:
            return 0, "芽笼 Lorong 4–24 一带", "Geylang Lorong 4–24 stretch"
        return (40, "在芽笼区域内", "Inside Geylang") if f.area_mode else (100, "不在芽笼", "Not in Geylang")
    name = f.area_name or "限制区域"
    name_en = place(f.area_name, "en") or "the restricted area"
    if f.area_core:
        return 0, f"在{name}的核心地带", f"In the core of {name_en}"
    if f.area_mode == "only":
        return 100, f"在你想住的{name}", f"In {name_en}, where you want to live"
    if f.area_mode:
        return 40, f"在{name}范围内", f"Inside {name_en}"
    return 100, "不在你排除的区域", "Not in an area you excluded"


def d_fresh(f: Facts, c: ScoringContext) -> tuple[int, str, str]:
    if not f.listed_on:
        return 50, "挂牌日期没写", "Listing date not stated"
    days = (c.snapshot_date - f.listed_on).days
    return (lin(days, 21, 120), f"挂牌 {days} 天" + ("，可能已租出" if days > 90 else ""),
            f"Listed {days} days ago" + (", may already be taken" if days > 90 else ""))


DIMENSIONS = {"commute": d_commute, "walk": d_walk, "built": d_built, "rent": d_rent, "pet": d_pet,
              "avail": d_avail, "size": d_size, "area": d_area, "fresh": d_fresh}


def score_listing(listing_id: str, f: Facts, c: ScoringContext) -> ScoreBreakdown:
    parts: list[ScorePart] = []
    total_w = total = 0.0
    for key, fn in DIMENSIONS.items():
        w = c.weights.get(key, DEFAULT_WEIGHTS[key])
        if key == "pet" and not c.has_pets and not c.compat_js:
            w = 0
        res = fn(f, c)
        if res is None:            # fact unknown: neutral and visible, not silently dropped
            s, why, why_en = 50, f"{LABELS[key]}未知", f"{LABELS_EN[key]} unknown"
        else:
            s, why, why_en = res
        parts.append(ScorePart(dim=key, weight=w, score=s, why=why, why_en=why_en,
                               evidence_ids=f.evidence.get(key, [])))
        total += w * s
        total_w += w
    for need_id, a_type, max_walk in c.nice_needs:
        w = c.weights.get(f"amenity.{need_id}", 5)
        walk = f.amenity_walk.get(need_id)
        label = AMENITY_LABELS.get(a_type, a_type)
        label_en = AMENITY_LABELS_EN.get(a_type, a_type)
        if walk is None:
            s, why, why_en = 0, f"附近没找到{label}", f"No {label_en} found nearby"
        else:
            s = 100 if walk <= max_walk else lin(walk, max_walk, max_walk * 3)
            why, why_en = f"走 {walk} 分钟到{label}", f"{walk} min walk to a {label_en}"
        parts.append(ScorePart(dim=f"amenity.{need_id}", weight=w, score=s, why=why, why_en=why_en,
                               evidence_ids=f.evidence.get(f"amenity.{need_id}", [])))
        total += w * s
        total_w += w
    return ScoreBreakdown(listing_id=listing_id, total=js_round(total / total_w) if total_w else 0,
                          parts=parts, weights_version=c.weights_version)


def rank(scored: list[tuple[ScoreBreakdown, Facts, str | None]], top_n: int = 10, per_building: int = 2
         ) -> list[ScoreBreakdown]:
    """Sort by total, then commute, then rent; keep at most `per_building` per building in the top N."""
    ordered = sorted(scored, key=lambda t: (-t[0].total, t[1].commute_min if t[1].commute_min is not None else 999,
                                            t[1].rent or 99999, t[0].listing_id))
    out, per = [], {}
    for sb, _, building in ordered:
        key = (building or sb.listing_id).lower()
        if per.get(key, 0) >= per_building:
            continue
        per[key] = per.get(key, 0) + 1
        out.append(sb)
        if len(out) >= top_n:
            break
    return out
