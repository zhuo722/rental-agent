"""Export the 198 listings of the JavaScript reference implementation as golden-test fixtures.

The reference implementation computed a score and a commute for each listing.
The Python ports must reproduce those numbers exactly (scoring) or within
2 minutes (commute). Run once; the fixture is committed so tests do not
depend on files outside this repo.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from rental_agent.data.snapshot import load_map_data  # noqa: E402

KEEP = ["id", "name", "src", "lat", "lng", "rent", "sqft", "type", "built", "avail", "listed", "listedFull",
        "pet", "core", "gey", "commute", "nearM", "nearMin", "nearSt", "mrt", "score"]
rows = []
for x in load_map_data().values():
    rows.append({k: x.get(k) for k in KEEP})        # numbers only: route texts named the reference commute target
out = ROOT / "tests" / "fixtures" / "js_map_listings.json"
out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
print(len(rows), "rows ->", out)
