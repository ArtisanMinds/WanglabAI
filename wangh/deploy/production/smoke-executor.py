"""Check Chromium through the Executor entrypoint and authenticated process API.

Run in the built Executor with --network none --read-only --tmpfs /tmp:mode=1777,
--tmpfs /home/user/.local:uid=1000,gid=1000,mode=0700, and --entrypoint python.
The .local mount lets OpenTerminal initialize; HOME/.config stays read-only.
No production mounts or model requests are used.
"""

import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import tempfile
import time
from urllib.error import URLError
from urllib.request import Request, urlopen


def main():
    assert os.getuid() == 1000, "Run as the image's unprivileged user"
    assert not os.access(os.environ["HOME"], os.W_OK), "This smoke requires a read-only HOME"
    with tempfile.TemporaryDirectory(prefix="wangh-browser-smoke-") as directory:
        root = Path(directory)
        workspace = root / "workspace"
        conversation = workspace / "conversation"
        conversation.mkdir(parents=True)
        page = conversation / "index.html"
        page.write_text('<!doctype html><p id="result">pending</p><script>document.getElementById("result").textContent="browser-executed"</script>')
        argv = ["chromium", "--headless", "--no-sandbox", "--disable-dev-shm-usage",
                f"--user-data-dir={root / 'browser-profile'}", "--dump-dom", page.as_uri()]
        legacy_environment = {key: value for key, value in os.environ.items()
                              if key not in {"XDG_CONFIG_HOME", "XDG_CACHE_HOME"}}
        legacy = subprocess.run(argv, env=legacy_environment, capture_output=True, timeout=30)
        assert legacy.returncode != 0 and b"crashpad_handler: --database is required" in legacy.stderr, legacy.stderr[-1500:]

        key = secrets.token_urlsafe(24)
        environment = {**legacy_environment, "OPEN_TERMINAL_API_KEY": key,
                       "AGENT_WORKSPACE": str(workspace),
                       "OPEN_TERMINAL_FILE_BROWSER_ROOT": str(workspace),
                       "OPEN_TERMINAL_LOG_DIR": str(root / "terminal-logs")}
        log_path = root / "startup.log"
        started = time.monotonic()
        with log_path.open("w") as log:
            process = subprocess.Popen(["/app/executor-entrypoint.sh"], env=environment,
                                       stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            while time.monotonic() - started < 45:
                if process.poll() is not None:
                    raise RuntimeError("Executor exited during startup")
                try:
                    with urlopen("http://127.0.0.1:8000/health", timeout=2) as response:
                        if response.status == 200:
                            break
                except (URLError, TimeoutError):
                    pass
                time.sleep(0.2)
            else:
                raise RuntimeError("Executor did not become healthy")
            boot_seconds = round(time.monotonic() - started, 3)

            def encode(data):
                return base64.urlsafe_b64encode(data).decode().rstrip("=")

            claims = {"v": 1, "run": "smoke-run", "session": "smoke-session",
                      "cwd": str(conversation), "exp": int(time.time()) + 180,
                      "sandbox_mode": "workspace-write"}
            encoded = encode(json.dumps(claims).encode())
            token = encoded + "." + encode(hmac.new(key.encode(), encoded.encode(), hashlib.sha256).digest())

            def call(path, data):
                request = Request("http://127.0.0.1:8000/executor/v1/" + path,
                                  headers={"authorization": "Bearer " + token, "content-type": "application/json"},
                                  data=json.dumps(data).encode())
                with urlopen(request, timeout=5) as response:
                    return json.load(response)

            spawned = call("processes", {"argv": argv, "cwd": str(conversation), "graceMs": 1000,
                                         "stdio": {"stdin": "ignore", "stdout": "pipe", "stderr": "pipe"}})
            deadline = time.monotonic() + 40
            stdout = bytearray()
            stderr = bytearray()
            offsets = {"stdoutOffset": 0, "stderrOffset": 0, "waitMs": 1000}
            while time.monotonic() < deadline:
                result = call(f"processes/{spawned['id']}/poll", offsets)
                for name, destination in (("stdout", stdout), ("stderr", stderr)):
                    chunk = result[name]
                    assert not chunk["lossy"]
                    destination.extend(base64.b64decode(chunk["data"]))
                    offsets[name + "Offset"] = chunk["next_offset"]
                if result["outcome"] is not None:
                    assert result["outcome"]["exit_code"] == 0, bytes(stderr)[-2000:]
                    assert b'<p id="result">browser-executed</p>' in stdout, bytes(stdout)[-1000:]
                    break
            else:
                raise RuntimeError("Chromium did not finish")
            print(json.dumps({"executor_browser_smoke": "passed", "uid": os.getuid(),
                              "legacy_crashpad_reproduced": True, "boot_seconds": boot_seconds,
                              "checks": ["read_only_home", "entrypoint", "capability_auth", "chromium", "javascript"]}))
        except Exception:
            print(log_path.read_text()[-10000:])
            raise
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)


if __name__ == "__main__":
    main()
