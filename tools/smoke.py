"""Smoke test one scenario: render each arm through render_scene, then a side-by-side and a JSON summary.

python tools/smoke.py --spec examples/prefixstream_scenes/smoke/s2_baseline.json --graph speed_graph.json
    [--server http://127.0.0.1:8188] [--output $COMFY_ROOT/output]
    [--out .tmp/smoke/s2] [--cap 600] [--arm base]

A spec is {"scene": "<path relative to the repository>" or an inline scene, "arms": {name: patch}}. A patch may hold
"settings" (Timeline node inputs), "timeline" (Timeline keys), "boxes" ({box id: fields}) and "graph" ({node id: node
or null}). Projects are named ps-<scenario>-<arm>; run the batch inside one shared GPU-queue turn."""

import argparse
import copy
import hashlib
import json
import os
import shutil
import subprocess
import urllib.error
from pathlib import Path

import render_scene
import side_by_side

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "h3_continuity" / "weights" / "manifest.json"


def extract_weight_references(spec):
    """Return sorted unique ``.safetensors`` filenames referenced across all arm graph inputs."""
    found = set()
    for arm in (spec.get("arms") or {}).values():
        for node in (arm.get("graph") or {}).values():
            if not isinstance(node, dict):
                continue
            for value in (node.get("inputs") or {}).values():
                if isinstance(value, str) and value.endswith(".safetensors"):
                    found.add(Path(value).name)
    return sorted(found)


def validate_spec_weights(spec, *, manifest_path=MANIFEST_PATH, root=ROOT):
    """Verify every ``.safetensors`` referenced by ``spec`` exists in ``manifest.json`` with a valid recipe."""
    refs = extract_weight_references(spec)
    if not refs:
        return {"ok": True, "weights": []}
    mpath = Path(manifest_path)
    if not mpath.is_file():
        raise FileNotFoundError(f"Weight manifest not found: {mpath}")
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    artifacts = manifest.get("artifacts") or {}
    root_path = Path(root)
    checked = []
    for filename in refs:
        entry = artifacts.get(filename)
        if not entry:
            raise ValueError(f"Smoke spec references weight {filename!r} not listed in {mpath}")
        recipe_rel = entry.get("recipe")
        if not recipe_rel or not (root_path / recipe_rel).is_file():
            raise FileNotFoundError(f"Manifest entry for {filename!r} points to missing recipe {recipe_rel!r}")
        if entry.get("storage") == "bundled":
            wpath = mpath.parent / filename
            if not wpath.is_file():
                raise FileNotFoundError(f"Bundled weight {filename!r} missing at {wpath}")
            actual_sha = hashlib.sha256(wpath.read_bytes()).hexdigest()
            if actual_sha != entry.get("sha256"):
                raise ValueError(f"SHA-256 mismatch for bundled weight {filename!r}")
        checked.append({"filename": filename, "recipe": recipe_rel, "storage": entry.get("storage")})
    return {"ok": True, "weights": checked}


def merge(base, patch):
    """Recursive dict merge: None deletes a key, anything else replaces it."""
    out = dict(base)
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        elif isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def arm_scene(scene, arm):
    scene = copy.deepcopy(scene)
    scene["settings"] = merge(scene.get("settings", {}), arm.get("settings", {}))
    scene["timeline"] = merge(scene["timeline"], arm.get("timeline", {}))
    patches = dict(arm.get("boxes", {}))
    scene["timeline"]["boxes"] = [merge(box, patches.pop(box["id"], {})) for box in scene["timeline"]["boxes"]]
    if patches:
        raise ValueError(f"arm patches unknown boxes {sorted(patches)}")
    return scene


def arm_graph(graph, arm):
    return merge(graph, arm.get("graph", {}))


def load_scene(spec, root=ROOT):
    scene = spec["scene"]
    return json.loads((Path(root) / scene).read_text(encoding="utf-8")) if isinstance(scene, str) else scene


def full_video(output_root, records):
    views = [item["full_video"] for record in records for item in record.get("timeline", []) if item.get("full_video")]
    if not views:
        return None
    path = Path(output_root) / views[-1].get("subfolder", "") / views[-1]["filename"]
    return path if path.is_file() else None


def probe(path):
    result = subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-show_entries",
                             "stream=codec_type,nb_read_packets:format=duration", "-of", "json", str(path)],
                            capture_output=True, text=True, check=True)
    data = json.loads(result.stdout)
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), {})
    return {"duration": float(data["format"]["duration"]), "frames": int(video.get("nb_read_packets", 0)),
            "audio": any(s["codec_type"] == "audio" for s in data["streams"])}


def compose(clips, labels, output):
    subprocess.run(side_by_side.command([str(clip) for clip in clips], labels, str(output)), check=True)


def build_master(server, project, scene, timeout=120):
    """Explicitly trigger master full-video export via POST /h3c/timeline/video/build and poll until ready."""
    import time
    base = server.rstrip("/")
    body = {"name": project, "timeline": json.dumps(scene["timeline"]), "settings": scene.get("settings") or {}}

    def post(path, payload):
        req = urllib.request.Request(f"{base}{path}", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    res = post("/h3c/timeline/video/build", {**body, "quality": "master"})
    if not res.get("ok"):
        return None
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        ve = res.get("video_export") or {}
        is_master = ve.get("master_ready", True) or ve.get("quality") == "master"
        if res.get("full_video") and is_master and not res.get("full_video_building") and not ve.get("building"):
            return res["full_video"]
        if not res.get("full_video_building") and not ve.get("building"):
            return res.get("full_video") if is_master else None
        time.sleep(0.5)
        res = post("/h3c/timeline/status", body)
        if not res.get("ok"):
            return None
    ve = res.get("video_export") or {}
    return res.get("full_video") if (ve.get("master_ready", True) or ve.get("quality") == "master") else None


def run(spec, graph, scenario, out, output_root, server, cap, arms=None,
        render=render_scene.render, probe=probe, compose=compose, build_master=build_master):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    scene = load_scene(spec)
    summary = {"scenario": scenario, "arms": {}}
    for name, arm in spec["arms"].items():
        if arms and name not in arms:
            continue
        records, info = [], []
        arm_sc = arm_scene(scene, arm)
        project = f"ps-{scenario}-{name}"
        try:
            for record in render(server, arm_graph(graph, arm), arm_sc, project, cap):
                records.append(record)
                info += record["info"]
        except SystemExit as stopped:  # render_scene stops a run that exceeds its cap
            info.append(str(stopped))
        except urllib.error.HTTPError as rejected:  # ComfyUI refused the prompt, e.g. a missing node
            info.append(f"HTTP {rejected.code}: {rejected.read().decode('utf-8', 'replace')[:500]}")
        video = full_video(output_root, records)
        if video is None and records and records[-1].get("status") == "success":
            try:
                view = build_master(server, project, arm_sc)
            except (urllib.error.URLError, OSError, ValueError):
                view = None
            if view:
                candidate = Path(output_root) / view.get("subfolder", "") / view["filename"]
                if candidate.is_file():
                    video = candidate
        copied = None
        if video is not None:
            copied = out / f"{name}.mp4"
            shutil.copyfile(video, copied)
        summary["arms"][name] = {"runs": [{"seconds": r["seconds"], "status": r["status"]} for r in records],
                                 "info": info, "video": str(copied) if copied else None,
                                 "probe": probe(copied) if copied else None}
    done = [(name, arm["video"]) for name, arm in summary["arms"].items() if arm["video"]]
    if len(done) >= 2 and len(done) == len(summary["arms"]):
        compose([video for _, video in done], [name for name, _ in done], out / "side_by_side.mp4")
        summary["side_by_side"] = str(out / "side_by_side.mp4")
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True)
    parser.add_argument("--graph")
    parser.add_argument("--server", default="http://127.0.0.1:8188")
    comfy = os.environ.get("COMFY_ROOT")
    parser.add_argument("--output", default=comfy and str(Path(comfy) / "output"),
                        help="ComfyUI's output folder; defaults to $COMFY_ROOT/output")
    parser.add_argument("--out")
    parser.add_argument("--cap", type=float, default=600)
    parser.add_argument("--arm", action="append", help="render only these arms")
    parser.add_argument("--check-weights", action="store_true",
                        help="Validate referenced .safetensors weights against manifest and configs/training/ then exit")
    args = parser.parse_args()
    spec_path = Path(args.spec)
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    weight_report = validate_spec_weights(spec)
    if args.check_weights:
        print(json.dumps({"spec": str(spec_path), **weight_report}, indent=2))
        return
    if not args.graph:
        parser.error("--graph is required unless --check-weights is set")
    if not args.output:
        parser.error("--output (or COMFY_ROOT) is required unless --check-weights is set")
    scenario = spec_path.stem.split("_")[0]
    graph = json.loads(Path(args.graph).read_text(encoding="utf-8"))
    out = args.out or ROOT / ".tmp" / "smoke" / spec_path.stem
    print(json.dumps(run(spec, graph, scenario, out, args.output, args.server, args.cap, args.arm), indent=2))


if __name__ == "__main__":
    main()
