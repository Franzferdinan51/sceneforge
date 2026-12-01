# SceneForge

**Text or image in → explorable 3D scene out.**

SceneForge is a small local app (web UI + CLI, Python stdlib only) that
wraps [vauss](https://github.com/voyager-so/vauss) — the Gaussian-splat
reconstruction tool — into a one-click pipeline:

```
prompt ──► still image ──► camera-move video ──► vauss ──► splat scene
image  ─────────────────► camera-move video ──► vauss ──► splat scene
video  ───────────────────────────────────────► vauss ──► splat scene
```

Every job produces a browser-viewable splat scene (served right from the
app), a portable `.spz` splat, the intermediate image/video, and the
vauss quality metrics (PSNR / SSIM / LPIPS) pulled from its report.

Built on a Mac Studio after the pipeline produced a noir street scene
from a single AI portrait of a duck detective — PSNR 30.08, SSIM 0.896 —
and packaged so it can be run again by anyone, human or agent.

## Requirements

- macOS on Apple Silicon (vauss is Metal/wgpu; no CUDA needed)
- [vauss](https://github.com/voyager-so/vauss) installed (`~/.local/bin/vauss`)
- `ffmpeg` on PATH
- Python 3.9+ (no pip dependencies)
- Optional: a running [ComfyUI](https://github.com/comfyanonymous/ComfyUI)
  for AI text-to-image and true image-to-video camera motion

## Quick start

```sh
git clone https://github.com/Franzferdinan51/sceneforge
cd sceneforge

python3 -m sceneforge doctor          # check vauss / ffmpeg / ComfyUI

# from an image (always works):
python3 -m sceneforge run --image hero.png --name my-scene

# from a video you already have:
python3 -m sceneforge run --video orbit.mp4

# the web app:
python3 -m sceneforge serve           # http://127.0.0.1:8940
python3 -m sceneforge serve --bind 100.68.208.113   # serve on a tailnet/LAN address
```

Jobs land in `data/jobs/<id>/`: `input.png`, `camera.mp4`, the vauss run
under `run/` (viewer in `run/exports/viewer/`, splat in
`run/exports/web/*.spz`), plus `job.json` and `log.txt`.

## How the stages work

1. **Image** — your upload, or text-to-image via ComfyUI. Point
   `txt2img_workflow` in `config.json` at any ComfyUI API-format
   workflow; SceneForge substitutes `{{prompt}}` and `{{seed}}` into it.
   A generic SDXL example ships in `workflows/example-txt2img.json`.
2. **Video** — two engines:
   - `ffmpeg` (default): a deterministic slow push-in + drift rendered
     from the still. Always available, and a nice video deliverable by
     itself — but a 2D move is a planar transform with **zero parallax**,
     and vauss's capture check rejects it (verified live: "the camera
     barely moved… there's no depth to build 3D from"). Jobs on this
     route finish with the video and a note explaining the skip.
   - `comfyui`: a real image-to-video workflow (`img2vid_workflow`,
     `{{image}}` / `{{prompt}}` / `{{seed}}` placeholders) for genuine
     camera arcs — the route that produces scenes from a still.
3. **Scene** — `vauss run <video> --driver fixed`, deterministic, no AI
   account needed. `--fast` selects vauss's preview budget. When vauss
   stops a run (e.g. capture check), the job surfaces vauss's own
   verdict from its report instead of a bare exit code.

## Configuration

Copy `config.example.json` to `config.json` and edit. Keys: `bind`,
`port` (8940), `data_dir`, `vauss_bin`, `ffmpeg_bin`, `comfyui_url`,
`txt2img_workflow`, `img2vid_workflow`, and the ffmpeg-orbit geometry
(`orbit_seconds`, `orbit_fps`, `orbit_width`, `orbit_height`).

## API

| Route | What |
|---|---|
| `GET /api/health` | tool availability (vauss / ffmpeg / ComfyUI) |
| `GET /api/jobs` | all jobs |
| `POST /api/jobs` | `{prompt?, image_b64?, goal?, name?, orbit?, fast?}` → start a job |
| `GET /api/jobs/<id>` | job detail + log tail |
| `GET /api/jobs/<id>/file/<kind>` | `image` \| `video` \| `spz` \| `report` \| `log` |
| `POST /api/jobs/<id>/delete` | remove a job |
| `GET /jobs/<id>/viewer/` | the vauss splat viewer for a finished job |

## Notes & honest limits

- **Scenes need real camera motion.** A still becomes a scene only via
  a video with genuine parallax: an AI image-to-video render (ComfyUI
  route), or a video you supply. The built-in ffmpeg push-in is a video
  deliverable, not scene input — vauss is right to refuse it.
- The **splat is the product**. vauss also extracts meshes; from short
  narrow-arc videos they are rough. Judge scenes by the viewer and the
  metrics, not the mesh.
- vauss's export tail (voxel game + collision) is CPU-hungry for a few
  minutes after training finishes. On a shared machine, run jobs when
  it's not mid-session with other heavy work.
- Nothing here trains or fine-tunes a model; vauss reconstruction and
  the optional ComfyUI stages are one-shot generation.

## License

MIT. vauss itself ships under its own preview licence — see the vauss
repo.
