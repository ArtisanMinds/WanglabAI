"""Local Chat Completions provider for the complete host acceptance fixture."""

import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def send_json(self, status, body):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path.rstrip("/") == "/v1/models":
            self.send_json(200, {"object": "list", "data": [
                {"id": "gpt-4o-mini", "object": "model", "owned_by": "acceptance"}
            ]})
        elif self.path == "/health":
            self.send_json(200, {"ok": True})
        else:
            self.send_json(404, {"error": {"message": "Unknown fixture route"}})

    def do_POST(self):
        if self.path.rstrip("/") != "/v1/chat/completions":
            self.send_json(404, {"error": {"message": "Unknown fixture route"}})
            return
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        content = (
            "Host acceptance reply. Search marker: host-acceptance-marker.\n\n"
            "Inline formula: $E=mc^2$.\n\n"
            "$$\\int_0^1 x^2\\,dx=\\frac{1}{3}$$\n\n"
            "```python\nprint('host acceptance')\n```\n\n"
            "```latex\n\\documentclass{article}\n\\begin{document}\n"
            "Host acceptance: $E=mc^2$.\n\\end{document}\n```\n\n"
            + "| " + " | ".join(["Column"] * 50) + " |\n"
            + "| " + " | ".join(["---"] * 50) + " |\n"
            + "| " + " | ".join(["Value"] * 50) + " |\n"
        )
        # Exercise the real turn-outline response preview boundary: JavaScript
        # limit-1=119 used to retain only the emoji's high surrogate after 118
        # ASCII characters. This stays inside the existing free provider mock.
        if any(
            "host-acceptance-emoji-regression" in json.dumps(message.get("content", ""))
            for message in body.get("messages", [])
            if isinstance(message, dict) and message.get("role") == "user"
        ):
            content = (
                "A" * 118 + "😀\n\n"
                + "Host acceptance emoji regression complete.\n\n"
                + "Stable long reply with emoji 😀 and valid Unicode.\n" * 16
                + content
            )
        # Match the host's title protocol, not arbitrary non-streaming chats.
        if (
            body.get("stream") is False
            and body.get("response_format") == {"type": "json_object"}
            and any(
                message.get("role") == "system"
                and isinstance(message.get("content"), str)
                and message["content"].startswith("Generate a conversation title, never answer or carry out the conversation.")
                and 'Return only a JSON object with one string field: "title".' in message["content"]
                for message in body.get("messages", [])
                if isinstance(message, dict)
            )
        ):
            content = json.dumps({"title": "Host acceptance conversation"})
        envelope = {"id": "chatcmpl-fixture", "created": int(time.time()),
                    "model": body.get("model", "gpt-4o-mini")}
        usage = {"prompt_tokens": 40, "completion_tokens": 80, "total_tokens": 120}
        if not body.get("stream"):
            self.send_json(200, {**envelope, "object": "chat.completion", "usage": usage,
                                "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                                             "finish_reason": "stop"}]})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        def chunk(delta, finish=None, token_usage=None):
            event = {**envelope, "object": "chat.completion.chunk", "choices": [
                {"index": 0, "delta": delta, "finish_reason": finish}
            ]}
            if token_usage is not None:
                event["usage"] = token_usage
            self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
            self.wfile.flush()

        try:
            chunk({"role": "assistant", "content": ""})
            for offset in range(0, len(content), 32):
                chunk({"content": content[offset:offset + 32]})
                time.sleep(float(os.environ.get("MOCK_CHUNK_DELAY_MS", "150")) / 1000)
            chunk({}, "stop", usage)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass  # Cancellation is part of the browser fixture.
        self.close_connection = True


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
