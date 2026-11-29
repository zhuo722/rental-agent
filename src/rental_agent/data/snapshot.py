"""Build the frozen, redacted listing snapshot from raw portal exports.

Run:  RAW_DATA_DIR=<folder with the portal exports> python -m rental_agent.data.snapshot

Inputs (read-only; the raw exports are not part of the repo or the submission):
  data/raw/srx-*/srx_det.jsonl       full SRX crawl (scripts/crawler_srx.js): every residential rental
  $RAW_DATA_DIR/inbox/srx_all.txt    older SRX search export (used only when no full crawl exists)
  $RAW_DATA_DIR/inbox/pg_cards.txt   PropertyGuru search cards (+ agent names, used for redaction)
  $RAW_DATA_DIR/inbox/pg_det1/2.txt  PropertyGuru detail pages (coords + description)
  $RAW_DATA_DIR/pg_rows.txt, pg_new.txt   coordinates for PG cards without a detail page
  $RAW_DATA_DIR/inbox/ep_cards.txt   EdgeProp search cards
  $RAW_DATA_DIR/inbox/ep_det.txt     EdgeProp detail pages (postal + description)
  $RAW_DATA_DIR/ep_rows.txt          coordinates for EdgeProp listings
  $RAW_DATA_DIR/inbox/xhs_k*.txt     Xiaohongshu notes (Chinese, often sublets or "looking for" posts)
  $LEADS_HTML                        coordinates of hand-collected leads (Xiaohongshu, Carousell)

The snapshot deliberately keeps rooms, "no pets" and dual-key listings: those are
exactly what the listing agent has to catch. Rows are only dropped when they have
neither coordinates nor a way to get them, or when they duplicate another row.
Output: data/snapshot/listings.jsonl and data/snapshot/stats.json
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from rental_agent.config import DATA_DIR, SNAPSHOT_DATE, SNAPSHOT_PATH, env

PORTALS_DATE = date(2026, 11, 23)     # when the smaller sources' pages were saved ("3 天前" counts from here)
from rental_agent.contracts import LatLng, Listing
from rental_agent.guardrails.pii import agent_name_variants, redact, redact_own_agent

RAW = Path(env("RAW_DATA_DIR", str(DATA_DIR / "raw" / "portals")))
MAP_HTML = Path(env("LEADS_HTML", str(RAW / "leads.html")))
MON = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
LANDED = re.compile(r"Terrace|Detached|Semi-D|Bungalow|Cluster|Shophouse|Townhouse", re.I)
NAME_STOP = re.compile(r"(?i)\b(owner|direct|landlord|agent|team|rental|room|condo|whole|unit|listing|property)\b")


# ---------------------------------------------------------------- small parsers
def nice_case(s: str) -> str:
    """'PEOPLE'S PARK COMPLEX' -> "People's Park Complex" (str.title() would give "People'S")."""
    if not s or not s.isupper():
        return s
    return re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)?", lambda m: m[0][0].upper() + m[0][1:].lower(), s)


def lines(path: Path) -> list[str]:
    return [l for l in path.read_text(encoding="utf-8").splitlines() if l.strip()] if path.exists() else []


def to_int(s) -> int | None:
    try:
        v = int(float(str(s).replace(",", "")))
        return v or None
    except (TypeError, ValueError):
        return None


def dist_m(a: LatLng, b: LatLng) -> float:
    to_r = math.radians
    d_lat, d_lng = to_r(b.lat - a.lat), to_r(b.lng - a.lng)
    h = math.sin(d_lat / 2) ** 2 + math.cos(to_r(a.lat)) * math.cos(to_r(b.lat)) * math.sin(d_lng / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


AVAIL_LIKE = re.compile(r"(?i)now|immediate|ready|avail|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|\d|立即|月")


def clean_avail(text: str | None) -> str | None:
    """Scraped 'availability' fields sometimes hold page junk; keep only short date-like text."""
    t = (text or "").strip()
    return t if t and len(t) <= 40 and AVAIL_LIKE.search(t) else None


def parse_available(text: str | None) -> date | None:
    """'Now' / '2027-01-01' / 'Available from 15 Jan' / '12-25 起' -> date (None if unclear)."""
    if not text:
        return None
    s = text.strip().lower()
    if re.search(r"now|immediate|ready to move|立即", s):
        return SNAPSHOT_DATE
    if m := re.search(r"(20\d\d)-(\d\d)-(\d\d)", s):
        return date(int(m[1]), int(m[2]), int(m[3]))
    if m := re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*", s):
        mon = MON[m[2]]
        return date(2026 if mon >= 9 else 2027, mon, int(m[1]))
    if m := re.search(r"^(\d\d)-(\d\d)", s):
        mon = int(m[1])
        return date(2026 if mon >= 9 else 2027, mon, int(m[2]))
    return None


def parse_listed(text: str | None) -> date | None:
    if not text:
        return None
    if m := re.search(r"(20\d\d)-(\d\d)-(\d\d)", text):
        return date(int(m[1]), int(m[2]), int(m[3]))
    if m := re.search(r"Listed on (\w{3}) (\d{1,2}), (\d{4})", text):
        return date(int(m[3]), MON[m[1].lower()], int(m[2]))
    if m := re.search(r"(\d+)\s*天前", text):
        return PORTALS_DATE - timedelta(days=int(m[1]))
    if m := re.search(r"(?<!\d)(\d{1,2})-(\d{1,2})(?!\d)", text):
        mon, day = int(m[1]), int(m[2])
        if 1 <= mon <= 12 and 1 <= day <= 31:
            return date(2026, mon, day)
    return None


def load_map_data() -> dict[str, dict]:
    """Listings embedded in the leads page ($LEADS_HTML), keyed by their id/url."""
    if not MAP_HTML.exists():
        return {}
    s = MAP_HTML.read_text(encoding="utf-8")
    i = s.find('{"listings":[')
    depth, j = 0, i
    for j in range(i, len(s)):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                break
    data = json.loads(s[i:j + 1])
    return {str(x["id"]): x for x in data["listings"]}


def clean_pg_desc(d: str | None) -> str | None:
    if not d:
        return None
    d = re.sub(r"^About this property", "", d).strip()
    return d or None


def split_ep_desc(d: str | None) -> tuple[str | None, str]:
    """Return (listing text, agent block). The rest of the page text is site navigation."""
    if not d:
        return None, ""
    agent = ""
    if "Chat Now" in d:
        agent = d.split("Chat Now", 1)[1][:80]
    body = re.split(r"\.\.\.Show More|Show MoreHome Features|Home Features|Explore Nearby Amenities", d, maxsplit=1)[0]
    return (body.strip() or None), agent


# ---------------------------------------------------------------- sources
def srx_rows() -> list[Listing]:
    out = []
    for line in lines(RAW / "inbox" / "srx_all.txt"):
        f = line.split("|")
        f += [""] * (18 - len(f))
        sid, name, rent, sqft, typ, built, avail, listed, pet, d, lat, lng, pids, addr, furn, lease, floor, note = f[:18]
        features = ["pet_friendly"] if pet == "1" else []
        if note == "landed":
            features.append("landed")
        out.append(Listing(
            listing_id=f"srx:{sid}", source="srx", url=f"https://www.srx.com.sg/listings/{sid}",
            title=name, building=name,
            property_type="landed" if note == "landed" else ("hdb" if typ == "H" else "condo"),
            rent_sgd=to_int(rent), size_sqft=to_int(sqft), bedrooms=1,     # the SRX scrape used a 1-bed filter
            built_year=to_int(built), available_text=avail or None, available_from=parse_available(avail),
            listed_on=parse_listed(listed), furnishing_text=furn or None, lease_text=lease or None,
            floor_text=floor or None, latlng=LatLng(lat=float(lat), lng=float(lng)), geo_precision="exact",
            address=addr or None, district=to_int(d), description=None,
            features=features, snapshot_date=SNAPSHOT_DATE,
        ))
    return out


def pg_rows(names: list[str]) -> tuple[list[Listing], dict]:
    det = {}
    for fname in ("pg_det1.txt", "pg_det2.txt"):
        for line in lines(RAW / "inbox" / fname):
            pid, x = json.loads(line)
            det[pid] = x
    coords = {}
    for fname in ("pg_rows.txt", "pg_new.txt"):
        for line in lines(RAW / fname):
            f = line.split("|")
            if len(f) > 12 and f[11] and f[12]:
                coords[f[0]] = (float(f[11]), float(f[12]), f[14] if len(f) > 14 else "", to_int(f[10]))
    out, skipped = [], Counter()
    for line in lines(RAW / "inbox" / "pg_cards.txt"):
        pid, slug, text = (line.split("|", 2) + ["", ""])[:3]
        x = det.get(pid)
        m = re.match(r"^\D*?(\d+)(.*?)S\$ [\d,]+ /mo", text)
        if m:
            names += agent_name_variants(re.split(r"\d", text, maxsplit=1)[0])
        price = to_int((re.search(r"S\$ ([\d,]+) /mo", text) or [None, None])[1])
        psf = float((re.search(r"S\$ ([\d.]+) psf", text) or [None, 0])[1] or 0)
        sqft = round(price / psf) if price and psf else None
        beds = baths = None
        if sqft and (sm := re.search(r"(\d+) sqft", text)) and sm[1].endswith(str(sqft)):
            prefix = sm[1][: -len(str(sqft))]
            if len(prefix) == 2:
                beds, baths = int(prefix[0]), int(prefix[1])
        lat = lng = None
        precision, addr, district = "exact", None, None
        if x and x.get("lat"):
            lat, lng = float(x["lat"]), float(x["lng"])
        elif pid in coords:
            lat, lng, addr, district = coords[pid]
            precision = "building"
        if lat is None:
            skipped["pg_no_coords"] += 1
            continue
        if slug.startswith("hdb-"):
            ptype = "hdb"
        elif LANDED.search((x or {}).get("title", "") + " " + text[:250]):
            ptype = "landed"
        elif "Apartment" in text:
            ptype = "apartment"
        elif "Condominium" in text:
            ptype = "condo"
        else:
            ptype = None
        headline = m[2].strip() if m else ""
        desc = clean_pg_desc(x.get("desc")) if x else None
        if headline and desc and headline[:30] not in desc:
            desc = headline + "\n" + desc
        elif headline and not desc:
            desc = headline
        title = (x or {}).get("title") or re.sub(r"^(hdb-)?for-rent-|-\d+$", "", slug).replace("-", " ").title()
        avail = (re.search(r"Available from \d{1,2} \w{3}|Ready to Move", text) or [None])[0] or (x or {}).get("avail")
        out.append(Listing(
            listing_id=f"pg:{pid}", source="propertyguru", url=f"https://www.propertyguru.com.sg/listing/{slug}",
            title=title, building=title.split(",")[0], property_type=ptype, rent_sgd=price, size_sqft=sqft,
            bedrooms=beds, bathrooms=baths,
            built_year=to_int((x or {}).get("top")) or to_int((re.search(r"Built: (\d{4})", text) or [None, None])[1]),
            available_text=avail or None, available_from=parse_available(avail), listed_on=parse_listed(text),
            furnishing_text=(x or {}).get("furn") or None, lease_text=re.sub(r"^\d{4}", "", (x or {}).get("lease", "")) or None,
            floor_text=(x or {}).get("floor") or None, latlng=LatLng(lat=lat, lng=lng), geo_precision=precision,
            address=addr or None, district=district, description=desc,
            snapshot_date=SNAPSHOT_DATE,
        ))
    return out, skipped


def ep_rows(names: list[str], map_data: dict) -> tuple[list[Listing], dict]:
    cards = {}
    for line in lines(RAW / "inbox" / "ep_cards.txt"):
        f = line.split("|", 3)
        if len(f) == 4:
            cards[f[0]] = {"path": f[1], "k": f[2], "t": f[3]}
    coords = {}
    for line in lines(RAW / "ep_rows.txt"):
        f = line.split("|")
        if len(f) > 12 and f[11]:
            coords[f[0]] = (float(f[11]), float(f[12]), f[14] if len(f) > 14 else "", to_int(f[10]))
    map_by_ep = {k.split("m_")[-1]: v for k, v in map_data.items() if "edgeprop" in k}
    out, skipped = [], Counter()
    for line in lines(RAW / "inbox" / "ep_det.txt"):
        eid, x = json.loads(line)
        c = cards.get(eid)
        if not c or x.get("err"):
            skipped["ep_no_card"] += 1
            continue
        t = c["t"]
        body, agent_block = split_ep_desc(x.get("desc"))
        names += agent_name_variants(agent_block)
        if tail := re.search(r"(?:\d)([A-Z][A-Za-z .'-]{3,40})WhatsApp\s*$", t):
            names += agent_name_variants(tail[1])
        price = to_int((re.search(r"^\$(\d{1,3}(?:,\d{3})+|\d{1,3})", t) or [None, None])[1])
        bm = re.search(r"Built: (\d{4})([\d,]+) sqft", t)
        sqft = to_int(bm[2]) if bm else to_int((re.search(r"([\d,]+) sqft", t) or [None, None])[1])
        bb = re.search(r"(\d+) Bed (\d+) Bath", t)
        path = c["path"]
        ptype = "hdb" if c["k"] == "h" else ("landed" if "landed" in path else
                                             "apartment" if "/apartment/" in path else "condo")
        lat = lng = None
        precision, addr, district = "postal", None, to_int((re.search(r"D(\d{1,2})Built", t) or [None, None])[1])
        if eid in coords:
            lat, lng, addr, d2 = coords[eid]
            district = district or d2
        elif eid in map_by_ep:
            lat, lng = map_by_ep[eid]["lat"], map_by_ep[eid]["lng"]
        title = re.sub(r"\s+(Apartment|HDB|Condo|Landed|Room).*$", "", x.get("title", "")).strip() \
            or path.split("/")[-1].replace("-", " ").title()
        out.append(Listing(
            listing_id=f"ep:{eid}", source="edgeprop", url=f"https://www.edgeprop.sg/listing/{path}/m_{eid}",
            title=nice_case(title), building=nice_case(title),
            property_type=ptype, rent_sgd=price, size_sqft=sqft,
            bedrooms=int(bb[1]) if bb else None, bathrooms=int(bb[2]) if bb else None,
            built_year=int(bm[1]) if bm else None, available_text=clean_avail(x.get("avail")),
            available_from=parse_available(x.get("avail")), furnishing_text=x.get("furn") or None,
            latlng=LatLng(lat=lat, lng=lng) if lat is not None else None,
            geo_precision=precision if lat is not None else "missing",
            address=addr or None, postal=x.get("postal") or None, district=district, description=body,
            snapshot_date=SNAPSHOT_DATE,
        ))
    return out, skipped


def xhs_rows(map_data: dict) -> list[Listing]:
    map_by_note = {k.split("explore/")[-1][:24]: v for k, v in map_data.items() if "xiaohongshu" in k}
    out, seen = [], set()
    for path in sorted((RAW / "inbox").glob("xhs_k*.txt")):
        for line in lines(path):
            f = (line.split("|", 3) + ["", "", ""])[:4]
            nid, title, when, text = f
            if nid in seen:
                continue
            seen.add(nid)
            full = f"{title}\n{text}"
            rent = None
            for pat in (r"租金[^\d]{0,8}(\d{1,2},?\d{3})", r"(\d{1,2},?\d{3})\s*(?:新币|新|sgd|SGD|刀|/月|每月)", r"\$\s?(\d{1,2},?\d{3})"):
                if m := re.search(pat, full):
                    v = to_int(m[1])
                    if v and 500 <= v <= 9000:
                        rent = v
                        break
            postal = None
            if m := re.search(r"(?:邮编|坐标|postal|Postal)\s*[:：]?\s*(\d{6})", full):
                postal = m[1]
            size = to_int((re.search(r"(\d{3,4})\s*(?:sqft|平方尺|呎|尺)", full) or [None, None])[1])
            ptype = "condo" if re.search(r"(?i)condo|公寓", full) else ("hdb" if re.search(r"(?i)hdb|组屋", full) else None)
            mp = map_by_note.get(nid)
            latlng = LatLng(lat=mp["lat"], lng=mp["lng"]) if mp else None
            out.append(Listing(
                listing_id=f"xhs:{nid}", source="xiaohongshu", url=f"https://www.xiaohongshu.com/explore/{nid}",
                title=title, building=mp["name"] if mp else None, property_type=ptype,
                rent_sgd=rent or (mp or {}).get("rent"), size_sqft=size or (mp or {}).get("sqft"),
                listed_on=parse_listed(when), latlng=latlng,
                geo_precision="approx" if (mp and mp.get("approx")) else ("building" if mp else "missing"),
                postal=postal, description=full, snapshot_date=SNAPSHOT_DATE,
            ))
    return out


def carousell_rows(map_data: dict) -> list[Listing]:
    out = []
    for k, x in map_data.items():
        if x.get("src") != "Carousell":
            continue
        cid = (re.search(r"(\d{6,})", k) or [None, k])[1]
        out.append(Listing(
            listing_id=f"cr:{cid}", source="carousell", url=k, title=x["name"], building=x["name"],
            property_type="hdb" if x.get("type") == "H" else "condo", rent_sgd=to_int(x.get("rent")),
            size_sqft=to_int(x.get("sqft")), built_year=to_int(x.get("built")), available_text=x.get("avail") or None,
            available_from=parse_available(x.get("avail")), latlng=LatLng(lat=x["lat"], lng=x["lng"]),
            geo_precision="building", address=x.get("addr") or None, district=to_int(x.get("d")),
            description=x.get("note") or None, snapshot_date=SNAPSHOT_DATE,
        ))
    return out


# ---------------------------------------------------------------- dedupe + build
def norm_name(s: str | None) -> str:
    s = re.sub(r"（.*?）|\(.*?\)", "", (s or "").lower()).replace("hdb", "")
    return re.sub(r"[^a-z0-9]", "", s)


def same_unit(a: Listing, b: Listing) -> bool:
    """Same rent, size within 20 sqft, and the same building name or within 80 m."""
    if not (a.rent_sgd and a.latlng and b.latlng) or a.rent_sgd != b.rent_sgd:
        return False
    if abs((a.size_sqft or 0) - (b.size_sqft or 0)) > 20:
        return False
    return norm_name(a.building) == norm_name(b.building) or dist_m(a.latlng, b.latlng) <= 80


def geocode_missing(rows: list[Listing], search=None) -> tuple[list[str], Counter]:
    """Fill coordinates in place for listings that have none.

    A Singapore postal code identifies one building, so a OneMap hit with the same postal code
    is exact. EdgeProp listings without a postal code are matched by building name, accepted
    only on an exact (normalised) name match. Free-text posts with neither stay without
    coordinates rather than being guessed. Returns the ids that were filled, and counts.
    """
    from rental_agent.geo import onemap
    search = search or onemap.search
    filled, stats = [], Counter()
    for r in rows:
        if r.latlng is not None:
            continue
        try:
            if r.postal and re.fullmatch(r"\d{6}", r.postal):
                hit = next((p for p in search(r.postal) if p.postal == r.postal), None)
                if hit:
                    r.latlng, r.geo_precision = hit.latlng, "postal"
                    filled.append(r.listing_id)
                    stats["by_postal"] += 1
                    continue
            want = norm_name(r.building) if r.source == "edgeprop" else ""
            if len(want) >= 5:
                hit = next((p for p in search(r.building) if norm_name(p.name) == want), None)
                if hit:
                    r.latlng, r.geo_precision = hit.latlng, "building"
                    filled.append(r.listing_id)
                    stats["by_building_name"] += 1
                    continue
            stats["not_found"] += 1
        except onemap.OneMapError:
            stats["onemap_unavailable"] += 1
    return filled, stats


def drop_geocoded_duplicates(rows: list[Listing], filled: list[str]) -> tuple[list[Listing], list[str]]:
    """A newly geocoded listing that is the same unit as one that already had coordinates is
    dropped, so the existing copy (and any label that refers to it) stays."""
    new = set(filled)
    base = [r for r in rows if r.latlng and r.listing_id not in new]
    kept, dropped = [], []
    for r in rows:
        if r.listing_id in new and any(same_unit(k, r) for k in base):
            dropped.append(r.listing_id)
            continue
        kept.append(r)
        if r.listing_id in new:
            base.append(r)
    return kept, dropped


def dedupe(rows: list[Listing]) -> tuple[list[Listing], int]:
    """Same unit listed on several sites: same rent, size within 20 sqft, same name or within 80 m.

    Keep the copy with the longest description (the listing agent needs text).
    """
    rows = sorted(rows, key=lambda r: -len(r.description or ""))
    kept: list[Listing] = []
    by_rent: dict[int, list[Listing]] = {}            # only same-rent listings can be the same unit
    dropped = 0
    for r in rows:
        if r.rent_sgd and r.latlng and any(same_unit(k, r) for k in by_rent.get(r.rent_sgd, ())):
            dropped += 1
            continue
        kept.append(r)
        if r.rent_sgd and r.latlng:
            by_rent.setdefault(r.rent_sgd, []).append(r)
    return kept, dropped


SAMPLE_N = int(env("SNAPSHOT_SAMPLE", "3000"))          # listings in the published snapshot (0 = all)
SAMPLE_SEED = 20261128


def sample_rows(rows: list[Listing], n: int = SAMPLE_N, seed: int = SAMPLE_SEED) -> tuple[list[Listing], dict]:
    """A fixed-size, reproducible sample of the deduplicated listings.

    Every listing from the smaller sources is kept (they are few, and they are what makes the snapshot
    multi-source). The rest of the places go to SRX listings, drawn per stratum (planning area x whole
    unit or room) in proportion to the full crawl, so the map and the room/whole-unit mix keep the
    shape of the market. Same input + same seed = same sample.
    """
    from collections import defaultdict
    import random

    from rental_agent.geo.planning import area_of
    if not n or len(rows) <= n:
        return rows, {}
    keep = [r for r in rows if r.source != "srx"]
    srx = sorted((r for r in rows if r.source == "srx"), key=lambda r: r.listing_id)
    quota = max(0, n - len(keep))
    strata: dict[tuple, list[Listing]] = defaultdict(list)
    for r in srx:
        a = area_of(r.latlng.lat, r.latlng.lng) if r.latlng else None
        room = any(f.startswith("room_type:") and f != "room_type:entire_unit" for f in r.features)
        strata[(-1 if a is None else a, room)].append(r)
    share = {k: quota * len(v) / len(srx) for k, v in strata.items()}
    alloc = {k: int(x) for k, x in share.items()}
    for k in sorted(share, key=lambda k: (alloc[k] - share[k], k))[:quota - sum(alloc.values())]:
        alloc[k] += 1                                   # largest remainders get the leftover places
    rng = random.Random(seed)
    picked = [r for k in sorted(strata) for r in rng.sample(strata[k], min(alloc[k], len(strata[k])))]
    return keep + picked, {"from": len(rows), "kept_other_sources": len(keep), "srx_sampled": len(picked),
                           "srx_total": len(srx), "strata": len(strata), "seed": seed,
                           "method": "all non-SRX listings + SRX stratified by planning area x whole/room"}


def build() -> dict:
    map_data = load_map_data()
    names: list[str] = []
    crawl = latest_srx_crawl()
    # A full SRX crawl (every residential rental, with descriptions) replaces the old filtered SRX pull.
    own: dict[str, str] = {}
    srx = srx_full_rows(crawl, names, own) if crawl else srx_rows()
    pg, pg_skip = pg_rows(names)
    ep, ep_skip = ep_rows(names, map_data)
    xhs = xhs_rows(map_data)
    cr = carousell_rows(map_data)
    names = [n for n in dict.fromkeys(names) if not NAME_STOP.search(n)]

    redaction_hits: Counter = Counter()
    for row in (srx if crawl else []) + pg + ep + xhs + cr:
        for attr in ("description", "title"):
            r = redact(getattr(row, attr), names)
            text = r.text
            redaction_hits.update(k for k, _ in r.hits)
            if row.listing_id in own:
                r2 = redact_own_agent(text, own[row.listing_id])
                text = r2.text
                redaction_hits.update(k for k, _ in r2.hits)
                if r2.hits:                    # numbers glued to the name show up only now
                    r3 = redact(text)
                    text = r3.text
                    redaction_hits.update(k for k, _ in r3.hits)
            setattr(row, attr, text or (None if attr == "description" else row.title))

    all_rows = srx + pg + ep + xhs + cr
    rows, n_dup = dedupe(all_rows)
    filled, geo_stats = geocode_missing(rows)          # after dedupe: never displaces a listing that had coordinates
    rows, geo_dups = drop_geocoded_duplicates(rows, filled)
    before_sampling = dict(Counter(r.source for r in rows))
    rows, sample = sample_rows(rows)
    rows.sort(key=lambda r: r.listing_id)
    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with SNAPSHOT_PATH.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(r.model_dump_json(exclude_none=True) + "\n")

    stats = {
        "snapshot_date": str(SNAPSHOT_DATE),
        "srx_source": str(crawl.relative_to(DATA_DIR.parent)) if crawl else "raw SRX search export (srx_all.txt)",
        "rows_written": len(rows),
        "by_source_before_dedupe": dict(Counter(r.source for r in all_rows)),
        "by_source": dict(Counter(r.source for r in rows)),
        "by_source_before_sampling": before_sampling,
        "sample": sample,
        "with_description": sum(1 for r in rows if r.description),
        "missing_coordinates": sum(1 for r in rows if r.latlng is None),
        "duplicates_removed": n_dup + len(geo_dups),
        "geocoded": dict(geo_stats),
        "skipped": dict(pg_skip + ep_skip),
        "agent_names_collected": len(names),
        "redactions": dict(redaction_hits),
    }
    (SNAPSHOT_PATH.parent / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    return stats


# ---------------------------------------------------------------- full SRX crawl (scripts/crawler_srx.js)
def latest_srx_crawl() -> Path | None:
    """data/raw/srx-*/srx_det.jsonl of the most recent full crawl, if any (override with SRX_CRAWL_DIR)."""
    if d := env("SRX_CRAWL_DIR"):
        p = Path(d) / "srx_det.jsonl"
        return p if p.exists() else None
    runs = sorted((DATA_DIR / "raw").glob("srx-*/srx_det.jsonl"))
    return runs[-1] if runs else None


def srx_ptype(text: str | None) -> str:
    t = (text or "").lower()
    if t.startswith("hdb"):
        return "hdb"
    if "condominium" in t:
        return "condo"
    if "apartment" in t or "walk-up" in t:
        return "apartment"
    if LANDED.search(t) or "landed" in t:
        return "landed"
    return "other"


def srx_full_rows(path: Path, names: list[str], own: dict[str, str] | None = None) -> list[Listing]:
    """Every residential rental on SRX: structured fields, exact coordinates, the description,
    and SRX's own 'Room Type' (Entire Unit / Common / Master), kept as a feature for the listing agent."""
    out = []
    for line in lines(path):
        try:
            x = json.loads(line)
        except json.JSONDecodeError:
            continue
        if x.get("gone") or not x.get("price") or not (x.get("lat") and x.get("lng")):
            continue
        kv, sid = x.get("kv") or {}, x["id"]
        if x.get("agent"):
            names += agent_name_variants(x["agent"])
            if own is not None:
                own[f"srx:{sid}"] = x["agent"]        # in memory only, for the own-agent redaction pass
        name = kv.get("Property Name") or re.sub(r"\s*\(D\d+\).*$|\s+-\s+For Rent.*$", "", x.get("title") or "").strip() or f"SRX {sid}"
        beds = kv.get("Bedrooms")
        bedrooms = 0 if beds and beds.lower().startswith("studio") else to_int((re.match(r"\d+", beds or "") or [None])[0])
        listed = to_int(kv.get("Date Listed"))
        room = (kv.get("Room Type") or "").strip().lower().replace(" ", "_")
        features = [f"room_type:{room}"] if room else []
        if (kv.get("Take Over") or "").lower() == "yes":
            features.append("take_over")
        avail = clean_avail(kv.get("Available from"))
        out.append(Listing(
            listing_id=f"srx:{sid}", source="srx", url=f"https://www.srx.com.sg/listings/{sid}",
            title=name, building=name, property_type=srx_ptype(kv.get("Property Type") or kv.get("Model")),
            rent_sgd=int(x["price"]), size_sqft=to_int((re.match(r"[\d,]+", kv.get("Size") or "") or [None])[0]),
            bedrooms=bedrooms, bathrooms=to_int(kv.get("Bathrooms")), built_year=to_int(kv.get("Built Year")),
            available_text=avail, available_from=parse_available(avail),
            listed_on=date.fromtimestamp(listed) if listed and listed > 1_000_000_000 else None,
            furnishing_text=kv.get("Furnish") or None, lease_text=kv.get("Lease Term") or None,
            floor_text=kv.get("Floor Level") or None, latlng=LatLng(lat=float(x["lat"]), lng=float(x["lng"])),
            geo_precision="exact", address=kv.get("Address") or None,
            district=to_int((re.match(r"D(\d+)", kv.get("District") or "") or [None, None])[1]),
            description=x.get("desc") or None,
            features=features, snapshot_date=SNAPSHOT_DATE,
        ))
    return out


_LOADED: dict = {}                            # path -> ((mtime, size), listings)


def load_snapshot(path: Path = SNAPSHOT_PATH) -> list[Listing]:
    """Parsed listings. Every session reads the same frozen file, so it is parsed once per file
    version and the same (read-only) Listing objects are shared; callers get their own list."""
    st = path.stat()
    key = (st.st_mtime_ns, st.st_size)
    hit = _LOADED.get(str(path))
    if hit is None or hit[0] != key:
        rows = [Listing.model_validate_json(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
        _LOADED[str(path)] = hit = (key, rows)
    return list(hit[1])


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=2))
