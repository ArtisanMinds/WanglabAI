"""Internal English LaTeX proofreading endpoint."""
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
from threading import BoundedSemaphore, Event, Thread
import time
from urllib.request import urlopen

from tex_prose import check_english, proofread_prose


SLOTS = BoundedSemaphore(4)
MAX_SOURCE_BYTES = 2 * 1024**2
READY = Event()


def warm_up():
    """LanguageTool loads its English rules on the first check; pay that before reporting healthy."""
    while not READY.is_set():
        try:
            with urlopen("http://127.0.0.1:8081/v2/languages", timeout=3) as response:
                if any(item["longCode"] == "en-US" for item in json.load(response)):
                    check_english("This are a warm up sentence for the the grammar checker.")
                    READY.set()
        except (OSError, ValueError):
            time.sleep(1)


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/health":
            return self.reply(404, {"detail": "Not found"})
        ready = READY.is_set()
        self.reply(200 if ready else 503, {"ready": ready})

    def do_POST(self):
        if self.path != "/lint":
            return self.reply(404, {"detail": "Not found"})
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self.reply(411, {"detail": "Content-Length is required"})
        if not 0 < length <= MAX_SOURCE_BYTES * 6 + 4096:
            return self.reply(413, {"detail": "Proofreading source exceeds the size limit"})
        with SLOTS:
            try:
                form = json.loads(self.rfile.read(length))
            except (ValueError, UnicodeError):
                return self.reply(422, {"detail": "Invalid proofreading request"})
            if (not isinstance(form, dict) or not isinstance(form.get("source"), str)
                    or not isinstance(form.get("entry"), str) or not form["entry"].lower().endswith(".tex")):
                return self.reply(422, {"detail": "Choose a TeX source file"})
            source = form["source"].encode()
            if len(source) > MAX_SOURCE_BYTES:
                return self.reply(413, {"detail": "Proofreading source exceeds the size limit"})
            # TeX macro expansion is isolated per request, including its memory and time budget.
            # LanguageTool results stay in this process so unchanged paragraphs are not checked again.
            try:
                job = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--extract"],
                                     input=source, stdout=subprocess.PIPE, timeout=35)
            except subprocess.TimeoutExpired:
                return self.reply(504, {"detail": "Proofreading timed out"})
            if job.returncode:
                return self.reply(502, {"detail": "Proofreading failed"})
            try:
                items = proofread_prose(form["source"], *json.loads(job.stdout))
            except (OSError, ValueError):
                return self.reply(502, {"detail": "Proofreading failed"})
            self.reply(HTTPStatus.OK, {"items": items})


if __name__ == "__main__":
    if sys.argv[1:] == ["--extract"]:
        import resource
        from tex_prose import extract_prose
        limit = 512 * 1024**2
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        print(json.dumps(extract_prose(sys.stdin.buffer.read().decode()), separators=(",", ":")))
    else:
        Thread(target=warm_up, daemon=True).start()
        ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
