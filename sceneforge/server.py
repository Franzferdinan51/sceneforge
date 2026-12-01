"""SceneForge web server (stdlib only).

API (all relative, same origin):
  GET    /api/health            -> {ok, version, vauss, ffmpeg, comfyui}
  GET    /api/jobs              -> [job, ...]
  POST   /api/jobs              -> create + start a job
           {prompt?, image_b64?, goal?, name?, orbit?: "ffmpeg"|"comfyui",
            fast?: bool}
  GET    /api/jobs/<id>         -> job detail (incl. log tail)
  GET    /api/jobs/<id>/file/<kind>   kind: image|video|spz|report|log
  POST   /api/jobs/<id>/delete  -> remove a job and its files
  GET    /jobs/<id>/viewer/...  -> the vauss viewer export, served live
  GET    /                      -> static/index.html (the UI)
"""
import json
import mimetypes
import os
import shutil
import subprocess
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__
from .pipeline import Job, list_jobs, start_job

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
FILE_KINDS = {"image": "image", "video": "video", "spz": "spz", "report": "report"}


def _which(binary):
    return shutil.which(binary) is not None


def health(cfg):
    comfy = False
    try:
        with urllib.request.urlopen(cfg["comfyui_url"].rstrip("/") + "/system_stats", timeout=2) as r:
            comfy = r.status == 200
    except Exception:
        comfy = False
    return {"ok": True, "version": __version__, "vauss": _which(cfg["vauss_bin"]),
            "ffmpeg": _which(cfg["ffmpeg_bin"]), "comfyui": comfy}


def make_handler(cfg):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, status=200):
            body = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _file(self, path):
            if not os.path.isfile(path):
                return self._json({"error": "not found"}, 404)
            mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(os.path.getsize(path)))
            self.end_headers()
            with open(path, "rb") as f:
                shutil.copyfileobj(f, self.wfile)

        def do_GET(self):
            parts = [p for p in self.path.split("?")[0].split("/") if p]
            if parts == ["api", "health"]:
                return self._json(health(cfg))
            if parts == ["api", "jobs"]:
                return self._json(list_jobs(cfg))
            if len(parts) == 3 and parts[:2] == ["api", "jobs"]:
                job = Job.load(cfg, parts[2])
                if not job:
                    return self._json({"error": "no such job"}, 404)
                state = dict(job.state)
                log_path = os.path.join(job.dir, "log.txt")
                state["log_tail"] = ""
                if os.path.exists(log_path):
                    with open(log_path, errors="replace") as f:
                        state["log_tail"] = f.read()[-4000:]
                return self._json(state)
            if len(parts) == 5 and parts[:2] == ["api", "jobs"] and parts[3] == "file":
                job = Job.load(cfg, parts[2])
                kind = parts[4]
                if not job:
                    return self._json({"error": "no such job"}, 404)
                if kind == "log":
                    return self._file(os.path.join(job.dir, "log.txt"))
                path = job.state.get("outputs", {}).get(FILE_KINDS.get(kind, ""))
                if not path:
                    return self._json({"error": "job has no %s yet" % kind}, 404)
                return self._file(path)
            if len(parts) >= 3 and parts[0] == "jobs" and parts[2] == "viewer":
                job = Job.load(cfg, parts[1])
                if not job:
                    return self._json({"error": "no such job"}, 404)
                rel = "/".join(parts[3:]) or "index.html"
                root = os.path.join(job.dir, "run", "exports", "viewer")
                path = os.path.normpath(os.path.join(root, rel))
                if not path.startswith(os.path.normpath(root)):
                    return self._json({"error": "bad path"}, 400)
                return self._file(path)
            if parts in ([], ["index.html"]):
                return self._file(os.path.join(STATIC_DIR, "index.html"))
            return self._json({"error": "not found"}, 404)

        def do_POST(self):
            parts = [p for p in self.path.split("?")[0].split("/") if p]
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            if parts == ["api", "jobs"]:
                try:
                    spec = json.loads(raw or b"{}")
                except Exception:
                    return self._json({"error": "bad JSON"}, 400)
                if spec.get("image_b64"):
                    spec["image_bytes"] = spec.pop("image_b64")
                if not (spec.get("prompt") or spec.get("image_bytes")):
                    return self._json({"error": "give a prompt or an image"}, 400)
                job = start_job(cfg, spec)
                return self._json({"id": job.id, "name": job.name}, 201)
            if len(parts) == 4 and parts[:2] == ["api", "jobs"] and parts[3] == "delete":
                job = Job.load(cfg, parts[2])
                if not job:
                    return self._json({"error": "no such job"}, 404)
                shutil.rmtree(job.dir, ignore_errors=True)
                return self._json({"deleted": parts[2]})
            return self._json({"error": "not found"}, 404)

    return Handler


def serve(cfg):
    server = ThreadingHTTPServer((cfg["bind"], cfg["port"]), make_handler(cfg))
    print("SceneForge %s on http://%s:%d  (data: %s)"
          % (__version__, cfg["bind"], cfg["port"], cfg["data_dir"]))
    server.serve_forever()
