"""Copy geographic reference data into data/geo/ (run once).

stations.json  MRT/LRT stations (code, name, lat, lng) — coordinates looked up on OneMap
hawkers.json   hawker centres (name, lat, lng) — from data.gov.sg
dog_runs.json  dog runs, hand-collected (park-level pins, not the exact pen)

The raw text files are read from the folder named by the RAW_DATA_DIR environment variable.
"""
import json
import os
import re
from pathlib import Path

RAW = Path(os.environ["RAW_DATA_DIR"])
OUT = Path(__file__).resolve().parents[1] / "data" / "geo"
OUT.mkdir(parents=True, exist_ok=True)

stations = []
for item in (RAW / "stations.txt").read_text().strip().split(";"):
    code, rest = item.split(":")
    lat, lng, name = rest.split(",", 2)
    stations.append({"code": code, "name": name, "lat": float(lat), "lng": float(lng)})
hawkers = []
for item in (RAW / "hawkers.txt").read_text().strip().split(";"):
    name, lat, lng = item.split("|")
    hawkers.append({"name": name, "lat": float(lat), "lng": float(lng)})
js = (RAW / "build_map.js").read_text()
block = js[js.index("const DOGS = ["): js.index("];", js.index("const DOGS = ["))]
dogs = [{"name": m[1], "lat": float(m[2]), "lng": float(m[3]), "note": m[4]}
        for m in re.finditer(r"\{ name: '([^']+)', lat: ([\d.]+), lng: ([\d.]+), note: '([^']*)' \}", block)]
meta = {"source": "OneMap / data.gov.sg / hand-collected (2026-11)",
        "copied_on": "2026-11-28"}
for fname, rows in (("stations.json", stations), ("hawkers.json", hawkers), ("dog_runs.json", dogs)):
    (OUT / fname).write_text(json.dumps({"meta": meta, "items": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(fname, len(rows))
