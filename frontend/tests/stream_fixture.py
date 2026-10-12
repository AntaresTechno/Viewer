"""Loopback SSE fixture with real flushes, delayed completion and disconnects."""

import io
import json
import re
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def start():
    pcm = io.BytesIO()
    with wave.open(pcm, "wb") as sound:
        sound.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        sound.writeframes(b"\0\0" * 8000 * 8)
    audio = pcm.getvalue()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path != "/api/media-test.wav":
                self.send_error(404)
                return
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
            first, last = (
                (int(match[1]), int(match[2]) if match[2] else len(audio) - 1)
                if match
                else (0, len(audio) - 1)
            )
            if first >= len(audio):
                self.send_error(416)
                return
            last = min(last, len(audio) - 1)
            self.send_response(206 if match else 200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(last - first + 1))
            if match:
                self.send_header("Content-Range", f"bytes {first}-{last}/{len(audio)}")
            self.end_headers()
            try:
                self.wfile.write(audio[first : last + 1])
            except OSError:
                pass

        def do_POST(self):
            body = json.loads(
                self.rfile.read(int(self.headers.get("content-length", "0")))
            )
            key = body["key"]
            count = 2 if key == "渐进搜索" else 1
            metadata = {"sourceCount": count, "totalSources": count, "sourceLimit": 60}
            items = [
                {
                    "name": key,
                    "author": "作者",
                    "bookUrl": key,
                    "origin": "https://fixture-1.invalid",
                }
            ]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            def event(name, value):
                self.wfile.write(
                    f"event: {name}\ndata: {json.dumps(value, ensure_ascii=False)}\n\n".encode()
                )
                self.wfile.flush()

            try:
                event("start", metadata)
                event(
                    "source",
                    {"index": count - 1, "completed": 1, "items": items, "errors": []},
                )
                if key == "断流搜索":
                    return
                if count == 2:
                    time.sleep(1)
                    event(
                        "source",
                        {"index": 0, "completed": 2, "items": [], "errors": []},
                    )
                event("done", {**metadata, "items": items, "errors": []})
            except (OSError, BrokenPipeError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
