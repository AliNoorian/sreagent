"""Tiny deterministic OpenAI-compatible server for the Compose smoke test."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.rstrip("/") == "/v1/models":
            self._send(
                200,
                {
                    "object": "list",
                    "data": [{"id": "ci-model", "object": "model"}],
                },
            )
            return
        self._send(404, {"error": {"message": "not found"}})

    def do_POST(self):
        if self.path.rstrip("/") != "/v1/chat/completions":
            self._send(404, {"error": {"message": "not found"}})
            return
        try:
            length = max(
                0,
                min(int(self.headers.get("Content-Length", "0")), 1_000_000),
            )
            payload = json.loads(self.rfile.read(length))
        except (TypeError, ValueError):
            self._send(400, {"error": {"message": "invalid request"}})
            return

        messages = payload.get("messages") if isinstance(payload, dict) else []
        has_tool_result = any(
            isinstance(message, dict) and message.get("role") == "tool"
            for message in (messages or [])
        )
        if has_tool_result:
            message = {
                "role": "assistant",
                "content": (
                    "IMPACT CI fleet is healthy.\n"
                    "CHANGED No change telemetry configured.\n"
                    "HYPOTHESES None.\n"
                    "RULED OUT Registered server and agent are online.\n"
                    "GAPS This is a deterministic CI provider.\n"
                    "NEXT No action."
                ),
            }
            finish_reason = "stop"
        else:
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "ci-fleet-call",
                        "type": "function",
                        "function": {
                            "name": "get_fleet_status",
                            "arguments": "{}",
                        },
                    }
                ],
            }
            finish_reason = "tool_calls"
        self._send(
            200,
            {
                "id": "ci-completion",
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": message,
                        "finish_reason": finish_reason,
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10},
            },
        )

    def log_message(self, _format, *_args):
        return

    def _send(self, status: int, payload: dict):
        body = json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
