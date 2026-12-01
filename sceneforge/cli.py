"""SceneForge CLI.

  python3 -m sceneforge run --prompt "a duck detective on a rainy corner"
  python3 -m sceneforge run --image hero.png --name my-scene
  python3 -m sceneforge run --video orbit.mp4
  python3 -m sceneforge serve [--bind 100.68.208.113] [--port 8940]
  python3 -m sceneforge doctor
  python3 -m sceneforge list
"""
import argparse
import json
import sys

from .config import load
from .pipeline import Job, list_jobs
from .server import health, serve


def main(argv=None):
    ap = argparse.ArgumentParser(prog="sceneforge", description=__doc__)
    ap.add_argument("--config", help="path to config.json")
    sub = ap.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="run the pipeline once, in the foreground")
    run.add_argument("--prompt")
    run.add_argument("--image", help="still image path (skips text-to-image)")
    run.add_argument("--video", help="camera video path (skips image+video stages)")
    run.add_argument("--goal", help="vauss scene goal (defaults from the prompt)")
    run.add_argument("--name")
    run.add_argument("--orbit", choices=["ffmpeg", "comfyui"], default="ffmpeg")
    run.add_argument("--fast", action="store_true", help="vauss --fast preview budget")

    srv = sub.add_parser("serve", help="run the web app")
    srv.add_argument("--bind")
    srv.add_argument("--port", type=int)

    sub.add_parser("doctor", help="check vauss / ffmpeg / ComfyUI availability")
    sub.add_parser("list", help="list jobs")

    args = ap.parse_args(argv)
    cfg = load(args.config)

    if args.cmd == "doctor":
        print(json.dumps(health(cfg), indent=2))
        return 0
    if args.cmd == "list":
        for j in list_jobs(cfg):
            print("%s  %-24s %-8s %s" % (j["id"], j["name"], j["status"], j.get("metrics") or ""))
        return 0
    if args.cmd == "serve":
        if args.bind:
            cfg["bind"] = args.bind
        if args.port:
            cfg["port"] = args.port
        serve(cfg)
        return 0
    if args.cmd == "run":
        if not (args.prompt or args.image or args.video):
            ap.error("run needs --prompt, --image, or --video")
        spec = {"prompt": args.prompt, "image_path": args.image,
                "video_path": args.video, "goal": args.goal, "name": args.name,
                "orbit": args.orbit, "fast": args.fast}
        job = Job(cfg, spec)
        print("job %s (%s) -> %s" % (job.id, job.name, job.dir))
        state = job.run()
        print(json.dumps({k: state[k] for k in ("status", "error", "metrics", "outputs")}, indent=2))
        return 0 if state["status"] == "done" else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
