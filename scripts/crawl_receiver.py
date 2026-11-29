"""Local receiver for the browser-side crawler: appends what the page sends to data/raw/<run>/.

    .venv/bin/python scripts/crawl_receiver.py srx-2026-11-28        # listens on 127.0.0.1:8765

The listing sites block programmatic clients (Cloudflare), so the crawl runs inside a normal
browser tab on the site itself and POSTs its results here. Only 127.0.0.1 is bound; only the
file names below can be written. GET /done?file=X returns the ids already saved (so a stopped
crawl resumes where it left off); POST /finish ends the server, which tells the caller the
crawl is over.

Raw files contain agent names and phone numbers from the listing pages; they stay local
(data/raw/ is git-ignored) and are redacted when the snapshot is built.
"""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
# Browsers stop a public page from calling 127.0.0.1 directly, so the crawler tab embeds this
# page (served from 127.0.0.1) and hands it data with postMessage; it accepts messages only from
# the listing sites and stores them through same-origin requests.
COLLECTOR = """<!doctype html><meta charset="utf-8"><title>collector</title><body>collector ready<script>
const OK = /^https:\\/\\/(www\\.)?(srx\\.com\\.sg|edgeprop\\.sg|propertyguru\\.com\\.sg)$/;
addEventListener('message', async e => {
  if (!OK.test(e.origin)) return;
  const m = e.data || {};
  try {
    const r = m.op === 'done' ? await fetch('/done?file=' + encodeURIComponent(m.file))
      : m.op === 'finish' ? await fetch('/finish', {method: 'POST', body: m.body || ''})
      : await fetch('/append?file=' + encodeURIComponent(m.file), {method: 'POST', body: m.body});
    e.source.postMessage({id: m.id, ok: r.ok, text: m.op === 'done' ? await r.text() : ''}, e.origin);
  } catch (err) { e.source.postMessage({id: m.id, ok: false, err: String(err)}, e.origin); }
});
</script>"""
ALLOWED = {"srx_pages.jsonl", "srx_det.jsonl", "pg_pages.jsonl", "pg_det.jsonl", "ep_pages.jsonl", "ep_det.jsonl",
           "log.txt"}
LOCK = threading.Lock()


def make_handler(folder: Path):
    class Handler(BaseHTTPRequestHandler):
        def _cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "content-type")
            self.send_header("Access-Control-Allow-Private-Network", "true")

        def _reply(self, code: int, body: str = "ok") -> None:
            data = body.encode()
            self.send_response(code)
            self._cors()
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self):                       # noqa: N802 — CORS / private-network preflight
            self._reply(204, "")

        def do_GET(self):                           # noqa: N802
            u = urlparse(self.path)
            name = parse_qs(u.query).get("file", [""])[0]
            if u.path == "/done" and name in ALLOWED:
                p = folder / name
                keys = []
                if p.exists():
                    for line in p.read_text(encoding="utf-8").splitlines():
                        try:
                            rec = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        keys.append(str(rec.get("id", rec.get("page", ""))))
                return self._reply(200, json.dumps(keys))
            if u.path == "/lines" and name in ALLOWED:          # resume: the crawler re-reads the id lists
                p = folder / name
                return self._reply(200, p.read_text(encoding="utf-8") if p.exists() else "")
            if u.path == "/collector":
                data = COLLECTOR.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if u.path == "/status":
                sizes = {p.name: sum(1 for _ in p.open(encoding="utf-8")) for p in folder.glob("*") if p.is_file()}
                return self._reply(200, json.dumps(sizes))
            self._reply(404, "unknown")

        def do_POST(self):                          # noqa: N802
            u = urlparse(self.path)
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8", "replace")
            if u.path == "/finish":
                self._reply(200, "bye")
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                with LOCK, (folder / "log.txt").open("a", encoding="utf-8") as f:
                    f.write(f"FINISH {body[:500]}\n")
                return
            name = parse_qs(u.query).get("file", [""])[0]
            if u.path != "/append" or name not in ALLOWED:
                return self._reply(400, "bad file")
            text = body if body.endswith("\n") else body + "\n"
            with LOCK, (folder / name).open("a", encoding="utf-8") as f:
                f.write(text)
            self._reply(200, "ok")

        def log_message(self, *a):                  # keep the background log quiet
            pass
    return Handler


def main(run: str, port: int = 8765) -> None:
    folder = ROOT / "data" / "raw" / run
    folder.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(folder))
    print(f"receiver on 127.0.0.1:{port} → {folder}", flush=True)
    server.serve_forever()
    print("finished", flush=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "run")
