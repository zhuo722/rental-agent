"""Fill in coordinates for snapshot listings that have a postal code (or an exact EdgeProp
building name) but no coordinates, without rebuilding the snapshot from the raw data.

    PYTHONPATH=src .venv/bin/python scripts/geocode_snapshot.py [--dry-run]

Uses OneMap search (responses are cached). A geocoded listing that is the same unit as one
already in the snapshot is dropped, so the existing copy, and labels that refer to it, stay.
The same steps run inside data/snapshot.py build() for a fresh build.
"""
from __future__ import annotations

import json
import sys

from rental_agent.config import SNAPSHOT_PATH
from rental_agent.contracts import Listing
from rental_agent.data.snapshot import drop_geocoded_duplicates, geocode_missing


def main(dry_run: bool = False) -> dict:
    rows = [Listing.model_validate_json(l) for l in SNAPSHOT_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    before = sum(1 for r in rows if r.latlng is None)
    filled, stats = geocode_missing(rows)
    rows, dropped = drop_geocoded_duplicates(rows, filled)
    after = sum(1 for r in rows if r.latlng is None)
    report = {"missing_before": before, "filled": len(filled), **stats, "dropped_as_duplicates": dropped,
              "missing_after": after, "rows": len(rows)}
    print(json.dumps(report, ensure_ascii=False, indent=1))
    if dry_run:
        return report
    rows.sort(key=lambda r: r.listing_id)
    SNAPSHOT_PATH.write_text("".join(r.model_dump_json(exclude_none=True) + "\n" for r in rows), encoding="utf-8")
    stats_path = SNAPSHOT_PATH.parent / "stats.json"
    st = json.loads(stats_path.read_text(encoding="utf-8"))
    st["rows_written"] = len(rows)
    st["missing_coordinates"] = after
    st["duplicates_removed"] = st.get("duplicates_removed", 0) + len(dropped)
    st["geocoded"] = {k: v for k, v in report.items() if k not in ("rows", "missing_before", "missing_after")}
    st["by_source"] = {s: sum(1 for r in rows if r.source == s) for s in sorted({r.source for r in rows})}
    stats_path.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    main(dry_run="--dry-run" in sys.argv)
