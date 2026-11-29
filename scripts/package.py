"""Build the code submission zip.

    PYTHONPATH=src python scripts/package.py --group 7       # -> dist/CA6123-Group7-rental-agent.zip

What goes in: the source, tests, evaluations and their reports, the frozen snapshot and the other data the
code reads, the recorded LLM answers and OneMap responses (so everything runs with LLM_MODE=replay and no
keys), the README and the project explanation PDF. What never goes in: .env and any other secret, runtime
state (approval secret, tokens, traces, the mock outbox, learned preferences), raw crawl data, old
snapshot backups, virtual environments and caches of Python itself.
"""
from __future__ import annotations

import argparse
import fnmatch
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PDF = ROOT.parent / "CA6123-租房Agent-项目说明与分工.pdf"
INCLUDE = ["README.md", "pyproject.toml", ".env.example", "src", "tests", "evals", "gold", "scripts",
           "data/snapshot/listings.jsonl", "data/snapshot/stats.json", "data/geo", "data/corpus", "data/examples",
           "cache/llm", "cache/onemap"]
NEVER = [".env", "*.env", ".venv/*", "state/*", "traces/*", "outbox/*", "memory/*", "data/raw/*", "data/snapshot/v*",
         "dist/*", "*__pycache__*", "*.pyc", ".pytest_cache/*", "*.DS_Store", "*.pkl"]


def files() -> list[Path]:
    out = []
    for item in INCLUDE:
        p = ROOT / item
        for f in ([p] if p.is_file() else sorted(p.rglob("*"))):
            rel = f.relative_to(ROOT).as_posix()
            if f.is_file() and not any(fnmatch.fnmatch(rel, pat) for pat in NEVER):
                out.append(f)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", default="", help="group number, appended to the file name as the brief asks")
    args = ap.parse_args()
    name = f"CA6123-Group{args.group}-rental-agent" if args.group else "CA6123-rental-agent"
    out = ROOT / "dist" / f"{name}.zip"
    out.parent.mkdir(exist_ok=True)
    fs = files()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in fs:
            z.write(f, f"rental-agent/{f.relative_to(ROOT).as_posix()}")
        if PDF.exists():
            z.write(PDF, "rental-agent/docs/CA6123-rental-agent-project-explanation.pdf")
    print(f"{len(fs) + PDF.exists()} files, {out.stat().st_size / 1e6:.1f} MB -> {out}")


if __name__ == "__main__":
    main()
