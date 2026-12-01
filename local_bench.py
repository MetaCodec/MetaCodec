#!/usr/bin/env python3
"""Run the MetaCodec benchmark UI on the loopback interface."""

import argparse
import json
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import codec_bench
import vvc

DOCS = Path(__file__).resolve().parent / "docs"
LIMIT = 2 * 1024 ** 3
CHUNK = 1024 ** 2


class BenchmarkServer(ThreadingHTTPServer):
    def __init__(self, port):
        super().__init__(("127.0.0.1", port), partial(Handler, directory=str(DOCS)))
        self.lock = threading.Lock()
        self.job = {"state": "idle"}
        self.port = self.server_port


class Handler(SimpleHTTPRequestHandler):
    def respond(self, status, body):
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def trusted_host(self):
        return self.headers.get("Host") in {f"127.0.0.1:{self.server.port}", f"localhost:{self.server.port}"}

    def list_directory(self, path):
        self.send_error(404)
        return None

    def do_HEAD(self):
        if self.trusted_host():
            super().do_HEAD()
        else:
            self.send_error(403)

    def do_GET(self):
        if not self.trusted_host():
            self.send_error(403)
            return
        if urlsplit(self.path).path == "/api/job":
            with self.server.lock:
                job = dict(self.server.job)
            self.respond(200, job)
        else:
            super().do_GET()

    def do_POST(self):
        url = urlsplit(self.path)
        if not self.trusted_host() or self.headers.get("Origin") != f"http://{self.headers.get('Host')}":
            self.respond(403, {"error": "Run benchmarks from the local MetaCodec page."})
            return
        if url.path != "/api/run":
            self.send_error(404)
            return
        try:
            if self.headers.get("Content-Type") != "application/octet-stream":
                raise ValueError("Expected an uploaded video file.")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= LIMIT:
                raise ValueError("Choose a file between 1 byte and 2 GiB.")
            options = parse_qs(url.query, keep_blank_values=True, max_num_fields=12)
            codecs = list(dict.fromkeys(options.get("codec", [])))
            if not codecs or any(codec not in codec_bench.ENCODERS for codec in codecs):
                raise ValueError("Choose at least one supported codec.")
            threads = int(options.get("threads", ["4"])[0])
            frames = int(options.get("frames", ["240"])[0])
            kind = options.get("type", [""])[0]
            if not 1 <= threads <= 64 or not 8 <= frames <= 1200 or kind not in ("mp4", "y4m"):
                raise ValueError("Use MP4 or Y4M, 1–64 threads and a limit of 8–1200 frames.")
            use_vmaf = options.get("vmaf") == ["1"]
        except ValueError as exc:
            self.respond(400, {"error": str(exc)})
            return

        with self.server.lock:
            busy = self.server.job["state"] in ("receiving", "running")
            if not busy:
                self.server.job = {"state": "receiving"}
        if busy:
            self.respond(409, {"error": "A benchmark is already running."})
            return

        folder = None
        try:
            folder = TemporaryDirectory(prefix="metacodec-")
            source = Path(folder.name) / f"upload.{kind}"
            self.connection.settimeout(45)
            with source.open("wb") as out:
                while length:
                    chunk = self.rfile.read(min(CHUNK, length))
                    if not chunk:
                        raise ValueError("The video upload ended early.")
                    out.write(chunk)
                    length -= len(chunk)
            self.connection.settimeout(None)
        except (OSError, ValueError) as exc:
            if folder:
                folder.cleanup()
            with self.server.lock:
                self.server.job = {"state": "failed", "error": f"Local file transfer failed: {exc}"}
            self.respond(400, {"error": "Local file transfer failed."})
            return

        with self.server.lock:
            self.server.job = {"state": "running", "phase": "preparing"}
        threading.Thread(target=run_benchmark, args=(
            self.server, folder, source, kind, threads, frames, codecs, use_vmaf
        )).start()
        self.respond(202, {"state": "running"})


def run_benchmark(server, folder, source, kind, threads, frames, codecs, use_vmaf):
    def update(**fields):
        with server.lock:
            server.job = fields

    try:
        with folder:
            reference = source.with_name("sample.y4m")
            ffmpeg = vvc.backend("ffmpeg")
            vvc.run([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror",
                     "-protocol_whitelist", "file", "-f", ("mov" if kind == "mp4" else "yuv4mpegpipe"),
                     "-i", str(source), "-map", "0:v:0", "-an", "-frames:v", str(frames),
                     "-vf", "format=pix_fmts=yuv420p|yuv420p10le", "-strict", "-1",
                     "-f", "yuv4mpegpipe", str(reference)])
            args = SimpleNamespace(ffmpeg=ffmpeg, ffprobe=None, vvenc=None, avmenc=None, avmdec=None,
                                   sources=[reference], codecs=codecs, points=None, threads=threads,
                                   encode_repeats=1, decode_threads=1, decode_repeats=3, vmaf=use_vmaf)
            total = sum(len(codec_bench.ENCODERS[codec].points) for codec in codecs)
            point_index = 0

            def on_point(codec, point):
                nonlocal point_index
                point_index += 1
                update(state="running", phase="measuring", codec=codec, point=point,
                       current=point_index, total=total)

            report = codec_bench.build_report(args, on_point)
        update(state="done", report=report)
    except (OSError, ValueError, ZeroDivisionError, RuntimeError) as exc:
        message = str(exc).replace(folder.name, "<temporary>")
        update(state="failed", error=message[-2400:])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be between 0 and 65535")
    with BenchmarkServer(args.port) as server:
        print(f"http://127.0.0.1:{server.port}/local.html", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
