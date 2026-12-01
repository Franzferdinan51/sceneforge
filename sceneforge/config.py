"""SceneForge configuration: config.json next to the repo root, env overrides.

Everything has a sane default for a Mac with vauss in ~/.local/bin and
ffmpeg on PATH. ComfyUI stages are optional and off unless a workflow
file is configured.
"""
import json
import os

DEFAULTS = {
    "bind": "127.0.0.1",
    "port": 8940,
    "data_dir": "data",
    "vauss_bin": "vauss",
    "ffmpeg_bin": "ffmpeg",
    "comfyui_url": "http://127.0.0.1:8188",
    "txt2img_workflow": None,   # path to a ComfyUI API-format workflow JSON
    "img2vid_workflow": None,   # path to a ComfyUI API-format workflow JSON
    "orbit_seconds": 10,
    "orbit_fps": 25,
    "orbit_width": 1280,
    "orbit_height": 720,
}


def load(path=None):
    cfg = dict(DEFAULTS)
    path = path or os.environ.get("SCENEFORGE_CONFIG") or "config.json"
    if os.path.exists(path):
        with open(path) as f:
            cfg.update(json.load(f))
    if os.environ.get("SCENEFORGE_PORT"):
        cfg["port"] = int(os.environ["SCENEFORGE_PORT"])
    if os.environ.get("SCENEFORGE_BIND"):
        cfg["bind"] = os.environ["SCENEFORGE_BIND"]
    # vauss installs into ~/.local/bin and ffmpeg is usually Homebrew's;
    # non-interactive shells (SSH, launchd) often miss both — add them.
    for extra in (os.path.expanduser("~/.local/bin"), "/opt/homebrew/bin", "/usr/local/bin"):
        if extra not in os.environ.get("PATH", ""):
            os.environ["PATH"] = extra + os.pathsep + os.environ.get("PATH", "")
    return cfg
