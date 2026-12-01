"""SceneForge pipeline: text/image -> camera video -> vauss splat scene.

Stages
------
1. image : prompt -> still image via ComfyUI (optional, needs a workflow),
           or the user's uploaded/provided image.
2. video : still -> camera-move video. Two engines:
           - "ffmpeg"  : deterministic slow push-in + drift rendered from
             the still (always available, no AI). NOTE: a pure 2D move has
             weak parallax, so scenes come out shallower than a true
             orbit video — still very usable for front-facing subjects.
           - "comfyui" : image-to-video workflow (real camera motion,
             needs a configured workflow).
           A user-supplied video skips stages 1-2 entirely.
3. scene : `vauss run <video> --driver fixed` -> viewer + SPZ + report.
           Metrics (PSNR/SSIM/LPIPS) are pulled out of report.json.

Jobs persist under <data_dir>/jobs/<id>/ with a job.json state file, so
the web server and the CLI see the same world.
"""
import base64
import glob
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid

STAGES = ["image", "video", "scene"]


def slugify(text, fallback="scene"):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (s[:40] or fallback)


def extract_metrics(report):
    """Pull headline quality metrics out of a vauss report.json, wherever
    they live in the tree. PSNR/SSIM: higher is better; LPIPS: lower."""
    found = {}

    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(v, (int, float)):
                    if k in ("brush_psnr", "cc_psnr"):
                        found["psnr"] = max(found.get("psnr", 0), float(v))
                    elif k == "cc_ssim":
                        found["ssim"] = max(found.get("ssim", 0), float(v))
                    elif k == "lpips_alex":
                        found["lpips"] = min(found.get("lpips", 9), float(v))
                else:
                    walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(report)
    return {k: round(v, 3) for k, v in found.items()}


def orbit_command(ffmpeg, image, out, seconds=10, fps=25, width=1280, height=720):
    """ffmpeg slow push-in + gentle drift from a single still.

    The still is fed ONCE (never -loop): zoompan expands it to `frames`
    frames itself. -frames:v hard-caps the output — combining -loop 1
    with zoompan is a known runaway-output trap.
    """
    frames = int(seconds * fps)
    big_w, big_h = width * 2, height * 2
    zoom = "1+0.16*on/%d" % (frames - 1)
    drift = "(iw-iw/zoom)*0.5+(iw/zoom)*0.05*sin(on/60)"
    vf = (
        "scale=%d:%d:force_original_aspect_ratio=increase,"
        "crop=%d:%d,"
        "zoompan=z='%s':x='%s':y='(ih-ih/zoom)*0.45':d=%d:s=%dx%d:fps=%d"
        % (big_w, big_h, big_w, big_h, zoom, drift, frames, width, height, fps)
    )
    return [ffmpeg, "-y", "-i", image, "-vf", vf, "-frames:v", str(frames),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", out]


def substitute(obj, subs):
    """Replace {{key}} placeholders in every string of a workflow tree."""
    if isinstance(obj, dict):
        return {k: substitute(v, subs) for k, v in obj.items()}
    if isinstance(obj, list):
        return [substitute(v, subs) for v in obj]
    if isinstance(obj, str):
        for k, v in subs.items():
            obj = obj.replace("{{%s}}" % k, str(v))
        return obj
    return obj


def comfyui_run(cfg, workflow_path, subs, out_path, timeout=1800):
    """Run a ComfyUI API-format workflow and save its first output file
    (image or video) to out_path. Placeholders: {{prompt}}, {{seed}},
    {{image}} (an input filename already uploaded to ComfyUI)."""
    base = cfg["comfyui_url"].rstrip("/")
    with open(workflow_path) as f:
        workflow = substitute(json.load(f), subs)

    def call(path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(base + path, data=data,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")

    try:
        call("/system_stats")
    except Exception as e:
        raise RuntimeError("ComfyUI not reachable at %s (%s)" % (base, e))
    prompt_id = call("/prompt", {"prompt": workflow})["prompt_id"]
    deadline = time.time() + timeout
    entry = None
    while time.time() < deadline:
        hist = call("/history/" + prompt_id)
        if prompt_id in hist:
            entry = hist[prompt_id]
            break
        time.sleep(3)
    if entry is None:
        raise RuntimeError("ComfyUI job timed out")
    for node in entry.get("outputs", {}).values():
        for kind in ("images", "gifs", "videos"):
            for item in node.get(kind, []):
                q = urllib.parse.urlencode({
                    "filename": item["filename"],
                    "subfolder": item.get("subfolder", ""),
                    "type": item.get("type", "output")})
                with urllib.request.urlopen(base + "/view?" + q, timeout=120) as r:
                    with open(out_path, "wb") as f:
                        f.write(r.read())
                return out_path
    raise RuntimeError("ComfyUI job finished with no image/video output")


def comfyui_upload(cfg, image_path):
    """Upload an image to ComfyUI's input folder; returns its filename
    for use as a workflow's {{image}} value."""
    import mimetypes
    base = cfg["comfyui_url"].rstrip("/")
    boundary = "----sceneforge" + uuid.uuid4().hex
    filename = os.path.basename(image_path)
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    with open(image_path, "rb") as f:
        body = (("--%s\r\nContent-Disposition: form-data; name=\"image\"; "
                 "filename=\"%s\"\r\nContent-Type: %s\r\n\r\n"
                 % (boundary, filename, mime)).encode()
                + f.read()
                + ("\r\n--%s--\r\n" % boundary).encode())
    req = urllib.request.Request(
        base + "/upload/image", data=body,
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())["name"]


class Job:
    def __init__(self, cfg, spec):
        self.cfg = cfg
        self.id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        self.name = slugify(spec.get("name") or spec.get("prompt") or "scene")
        self.dir = os.path.join(cfg["data_dir"], "jobs", self.id)
        os.makedirs(self.dir, exist_ok=True)
        self.state = {
            "id": self.id, "name": self.name, "status": "queued",
            "stage": None, "created": time.time(), "error": None,
            "prompt": spec.get("prompt"), "goal": spec.get("goal"),
            "note": None,
            "orbit": spec.get("orbit", "ffmpeg"),
            "fast": bool(spec.get("fast")),
            "metrics": None, "outputs": {},
        }
        self.spec = spec
        self.save()

    @classmethod
    def load(cls, cfg, job_id):
        path = os.path.join(cfg["data_dir"], "jobs", job_id, "job.json")
        if not os.path.exists(path):
            return None
        job = cls.__new__(cls)
        job.cfg, job.id = cfg, job_id
        job.dir = os.path.dirname(path)
        job.name = job_id
        with open(path) as f:
            job.state = json.load(f)
        job.spec = {}
        return job

    def save(self):
        with open(os.path.join(self.dir, "job.json"), "w") as f:
            json.dump(self.state, f, indent=2)

    def log(self, text):
        with open(os.path.join(self.dir, "log.txt"), "a") as f:
            f.write(text + "\n")

    def set(self, **kw):
        self.state.update(kw)
        self.save()

    # -- stages ---------------------------------------------------------
    def _run_cmd(self, cmd):
        self.log("$ " + " ".join(cmd))
        with open(os.path.join(self.dir, "log.txt"), "a") as lf:
            rc = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT).returncode
        if rc != 0:
            raise RuntimeError("command failed (rc=%d): %s" % (rc, cmd[0]))

    def stage_image(self):
        if self.spec.get("image_bytes"):
            out = os.path.join(self.dir, "input.png")
            with open(out, "wb") as f:
                f.write(base64.b64decode(self.spec["image_bytes"]))
            return out
        if self.spec.get("image_path"):
            out = os.path.join(self.dir, "input" + os.path.splitext(self.spec["image_path"])[1])
            shutil.copyfile(self.spec["image_path"], out)
            return out
        if not self.cfg.get("txt2img_workflow"):
            raise RuntimeError("text-to-image needs a ComfyUI workflow: "
                               "set txt2img_workflow in config.json, or supply an image")
        out = os.path.join(self.dir, "input.png")
        comfyui_run(self.cfg, self.cfg["txt2img_workflow"],
                    {"prompt": self.spec.get("prompt", ""), "seed": int(time.time()) % 10**8},
                    out)
        return out

    def stage_video(self, image):
        if self.spec.get("video_path"):
            out = os.path.join(self.dir, "camera" + os.path.splitext(self.spec["video_path"])[1])
            shutil.copyfile(self.spec["video_path"], out)
            return out
        out = os.path.join(self.dir, "camera.mp4")
        if self.state["orbit"] == "comfyui":
            if not self.cfg.get("img2vid_workflow"):
                raise RuntimeError("comfyui orbit needs img2vid_workflow in config.json")
            comfyui_run(self.cfg, self.cfg["img2vid_workflow"],
                        {"image": comfyui_upload(self.cfg, image),
                         "prompt": self.spec.get("prompt", ""),
                         "seed": int(time.time()) % 10**8}, out)
        else:
            self._run_cmd(orbit_command(
                self.cfg["ffmpeg_bin"], image, out,
                seconds=self.cfg["orbit_seconds"], fps=self.cfg["orbit_fps"],
                width=self.cfg["orbit_width"], height=self.cfg["orbit_height"]))
        return out

    def stage_scene(self, video):
        run_dir = os.path.join(self.dir, "run")
        goal = self.state["goal"] or ("an explorable 3D scene of " + (self.state["prompt"] or self.name))
        cmd = [self.cfg["vauss_bin"], "run", video, "--goal", goal,
               "--driver", "fixed", "--run-dir", run_dir]
        if self.state["fast"]:
            cmd.append("--fast")
        try:
            self._run_cmd(cmd)
        except RuntimeError:
            # vauss writes a report even when it stops a run (e.g. its
            # capture check rejecting a video with no parallax) — surface
            # ITS verdict, not a bare exit code.
            report_path = os.path.join(run_dir, "report.json")
            if os.path.exists(report_path):
                try:
                    with open(report_path) as f:
                        report = json.load(f)
                    verdict = report.get("summary") or ""
                    warns = report.get("warnings") or []
                    detail = " ".join([verdict] + [str(w) for w in warns[:1]]).strip()
                    if detail:
                        raise RuntimeError("vauss stopped the run: " + detail)
                except (ValueError, OSError):
                    pass
            raise
        outputs = {}
        viewer = os.path.join(run_dir, "exports", "viewer", "index.html")
        if os.path.exists(viewer):
            outputs["viewer"] = "/jobs/%s/viewer/" % self.id
        spz = sorted(glob.glob(os.path.join(run_dir, "exports", "web", "*.spz")))
        if spz:
            outputs["spz"] = spz[0]
        report_path = os.path.join(run_dir, "report.json")
        if os.path.exists(report_path):
            with open(report_path) as f:
                self.set(metrics=extract_metrics(json.load(f)))
            outputs["report"] = report_path
        return outputs

    def run(self):
        try:
            self.set(status="running")
            if self.spec.get("video_path"):
                self.set(stage="video")
                video = self.stage_video(None)
            else:
                self.set(stage="image")
                image = self.stage_image()
                self.set(outputs={"image": image})
                self.set(stage="video")
                video = self.stage_video(image)
            self.set(outputs={**self.state["outputs"], "video": video})
            if not self.spec.get("video_path") and self.state["orbit"] == "ffmpeg":
                # A 2D push-in is a planar transform: vauss's capture check
                # measures zero parallax and rejects it (verified live,
                # 2026-12-01). The video is the deliverable for this route;
                # a scene needs a real camera-move video (ComfyUI i2v or a
                # supplied video).
                note = ("Scene skipped: the ffmpeg push-in has no parallax for "
                        "vauss to reconstruct. Use the ComfyUI video engine or "
                        "supply a camera-move video to get a splat scene.")
                self.log("NOTE: " + note)
                self.set(status="done", stage=None, note=note)
                return self.state
            self.set(stage="scene")
            outputs = self.stage_scene(video)
            self.set(outputs={**self.state["outputs"], **outputs})
            self.set(status="done", stage=None)
        except Exception as e:
            self.log("ERROR: %s" % e)
            self.set(status="failed", error=str(e))
        return self.state


def list_jobs(cfg):
    base = os.path.join(cfg["data_dir"], "jobs")
    jobs = []
    if os.path.isdir(base):
        for job_id in sorted(os.listdir(base), reverse=True):
            job = Job.load(cfg, job_id)
            if job:
                jobs.append(job.state)
    return jobs


def start_job(cfg, spec):
    job = Job(cfg, spec)
    threading.Thread(target=job.run, daemon=True).start()
    return job
