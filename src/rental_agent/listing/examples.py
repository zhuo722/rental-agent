"""Few-shot examples for the listing review (in-context learning).

Static examples: hard cases written once into the prompt.
Dynamic examples: retrieved per listing from the example store — seeded from
hand-checked room labels (each has a written rationale) and grown at run time when
the user corrects a judgement ("this is actually a room"). Retrieval is
BM25 over the text snippet, always mixing positives and negatives.
"""
from __future__ import annotations

import json
import re

from rank_bm25 import BM25Okapi

from rental_agent.config import DATA_DIR, MEMORY_DIR
from rental_agent.contracts import ExampleRef

SEED = DATA_DIR / "examples" / "seed_examples.jsonl"
USER = MEMORY_DIR / "examples.jsonl"

STATIC_EXAMPLES = [
    ("Room Rental. Master bedroom with attached bath, share kitchen. Near Bedok MRT.", "unit_kind", "room",
     "Room Rental. Master bedroom with attached bath", "A master bedroom is a room, not the whole unit."),
    ("Cosy 1+1 study, whole unit for rent, fully furnished. Pets negotiable.", "pet_policy", "negotiable",
     "Pets negotiable", "'Negotiable' is not the same as allowed."),
    ("Bright unit near Aljunied MRT. No pets please. Available 15 Jan.", "pet_policy", "not_allowed",
     "No pets please", "Any wording that refuses pets means not_allowed."),
    ("Dual key unit, landlord stays in the other side. Own entrance.", "dual_key", "yes",
     "Dual key unit", "Dual key layouts are flagged even if the tenant gets a private entrance."),
    ("找新加坡1b1b，预算2500，靠近地铁，12月入住", "unit_kind", "not_a_listing",
     "找新加坡1b1b", "Someone looking for a place is not a listing."),
    ("Coliwoo co-living studio, all-inclusive rent, gym and pool.", "unit_kind", "co_living",
     "Coliwoo co-living studio", "Co-living operators rent rooms/studios with shared facilities."),
]


def _tok(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+|[一-鿿]", (s or "").lower())


def load_store(exclude_ids: set[str] | None = None) -> list[ExampleRef]:
    out = []
    for path in (SEED, USER):
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    ex = ExampleRef.model_validate_json(line)
                    if not exclude_ids or ex.example_id not in exclude_ids:
                        out.append(ex)
    return out


def add_user_example(ex: ExampleRef) -> None:
    USER.parent.mkdir(parents=True, exist_ok=True)
    with USER.open("a", encoding="utf-8") as f:
        f.write(ex.model_dump_json() + "\n")


def select(text: str, k: int = 3, store: list[ExampleRef] | None = None) -> list[ExampleRef]:
    store = store if store is not None else load_store()
    if not store:
        return []
    bm = BM25Okapi([_tok(e.snippet) for e in store])
    scores = bm.get_scores(_tok(text[:1500]))
    ranked = [e for _, e in sorted(zip(scores, store), key=lambda t: -t[0])]
    picked = ranked[:k]
    labels = {str(e.label) for e in picked}
    if len(labels) == 1 and len(ranked) > k:                     # keep at least one contrasting example
        other = next((e for e in ranked[k:] if str(e.label) not in labels), None)
        if other:
            picked[-1] = other
    return picked


def render(static: bool, dynamic: list[ExampleRef]) -> str:
    lines = []
    if static:
        lines.append("Worked examples (hard cases):")
        for text, field, value, quote, why in STATIC_EXAMPLES:
            lines.append(f'- Text: "{text}" -> {field} = {value}; quote: "{quote}". {why}')
    if dynamic:
        lines.append("Cases the user has confirmed before (most similar to this listing):")
        for e in dynamic:
            lines.append(f'- Text: "{e.snippet[:240]}" -> {e.field} = {e.label}. Reason: {e.rationale}')
    return "\n".join(lines)


def seed_from_rooms(rows: list[dict], listings: dict) -> int:
    """Build seed_examples.jsonl from labelled rows that have description text (run once)."""
    SEED.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with SEED.open("w", encoding="utf-8") as f:
        for r in rows:
            L = listings.get(r["listing_id"])
            if not L or not L.description:
                continue
            ex = ExampleRef(example_id=r["listing_id"], field="unit_kind",
                            snippet=(L.title + " — " + L.description)[:400],
                            label="room" if r["label"] == "room" else "locked_rooms",
                            rationale=r["rationale"])
            f.write(ex.model_dump_json() + "\n")
            n += 1
    return n


if __name__ == "__main__":
    from rental_agent.data.snapshot import load_snapshot
    rows = [json.loads(l) for l in (DATA_DIR.parent / "gold" / "rooms_labels.jsonl").read_text().splitlines()]
    print(seed_from_rooms(rows, {l.listing_id: l for l in load_snapshot()}), "seed examples")
