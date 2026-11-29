"""Build a shareable zip of the project.

    PYTHONPATH=src python scripts/package.py                 # -> dist/rental-agent.zip

What goes in: the source, tests, evaluations and their reports, the frozen snapshot and the other data the
code reads, the recorded LLM answers and OneMap responses (so everything runs with LLM_MODE=replay and no
keys) and the README. What never goes in: .env and any other secret, runtime
state (approval secret, tokens, traces, the mock outbox, learned preferences), raw crawl data, old
snapshot backups, virtual environments and caches of Python itself.
"""
from __future__ import annotations

import argparse
import fnmatch
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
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
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args()
    out = ROOT / "dist" / "rental-agent.zip"
    out.parent.mkdir(exist_ok=True)
    fs = files()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in fs:
            z.write(f, f"rental-agent/{f.relative_to(ROOT).as_posix()}")
    print(f"{len(fs)} files, {out.stat().st_size / 1e6:.1f} MB -> {out}")


if __name__ == "__main__":
    main()
