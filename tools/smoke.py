"""Smoke test one scenario: render each arm through render_scene, then a side-by-side and a JSON summary.

python tools/smoke.py --spec examples/prefixstream_scenes/smoke/s2_baseline.json --graph speed_graph.json
    [--server http://127.0.0.1:8188] [--output $COMFY_ROOT/output]
    [--out .tmp/smoke/s2] [--cap 600] [--arm base]

A spec is {"scene": "<path relative to the repository>" or an inline scene, "arms": {name: patch}}. A patch may hold
"settings" (Timeline node inputs), "timeline" (Timeline keys), "boxes" ({box id: fields}) and "graph" ({node id: node
or null}). Projects are named ps-<scenario>-<arm>; run the batch inside one shared GPU-queue turn."""

import argparse
import copy
import json
import os
import shutil
import subprocess
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import render_scene  # noqa: E402
import side_by_side  # noqa: E402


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


def _load_benchmark_module():
    try:
        from h3_continuity import benchmark
        return benchmark
    except ImportError:
        return None


def _arm_sequence_folder(output_root, project, video):
    if video is not None:
        candidate = Path(video).parent
        if (candidate / "manifest.json").is_file():
            return candidate
    candidate = Path(output_root) / "h3_sequences" / project
    if (candidate / "manifest.json").is_file():
        return candidate
    return None


def _fallback_arms_markdown(arm_reports, scenario=None, arm_meta=None):
    title = f"# Smoke Benchmark Comparison — `{scenario}`" if scenario else "# Smoke Benchmark Comparison"
    lines = [title, "", "| Arm | Runs | Total Sec | Duration | Frames | Audio |", "|---|---:|---:|---:|---:|---|"]
    for name in arm_reports:
        meta = (arm_meta or {}).get(name) or {}
        runs = meta.get("runs") or []
        total_sec = sum(float(r.get("seconds") or 0.0) for r in runs)
        pr = meta.get("probe") or {}
        dur = f"{float(pr['duration']):.2f}s" if pr.get("duration") is not None else "—"
        audio = "yes" if pr.get("audio") else ("no" if "audio" in pr else "—")
        lines.append(f"| `{name}` | {len(runs)} | {total_sec:.1f}s | {dur} | {pr.get('frames', '—')} | {audio} |")
    return "\n".join(lines) + "\n"


def _evaluate_arm(seq_folder, default_folder, evaluate, plugins):
    if evaluate is not None:
        target = seq_folder or default_folder
        if plugins:
            return evaluate(target, plugins=plugins)
        return evaluate(target)
    if seq_folder is None:
        return None
    bench = _load_benchmark_module()
    if bench is None:
        return None
    return bench.evaluate_sequence(seq_folder, plugins=plugins)


def run(spec, graph, scenario, out, output_root, server, cap, arms=None,
        render=render_scene.render, probe=probe, compose=compose, build_master=build_master,
        evaluate=None, measure=True, plugins=None, thresholds=None):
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
        arm_entry = {
            "runs": [{"seconds": r["seconds"], "status": r["status"]} for r in records],
            "info": info,
            "video": str(copied) if copied else None,
            "probe": probe(copied) if copied else None,
        }
        if measure and (video is not None or (records and records[-1].get("status") == "success")):
            seq_folder = _arm_sequence_folder(output_root, project, video)
            default_folder = Path(output_root) / "h3_sequences" / project
            try:
                arm_entry["benchmark"] = _evaluate_arm(seq_folder, default_folder, evaluate, plugins)
            except (OSError, ValueError, KeyError) as exc:
                arm_entry["benchmark"] = None
                arm_entry["info"].append(f"benchmark error: {exc}")
        summary["arms"][name] = arm_entry

    done = [(name, arm["video"]) for name, arm in summary["arms"].items() if arm["video"]]
    if len(done) >= 2 and len(done) == len(summary["arms"]):
        compose([video for _, video in done], [name for name, _ in done], out / "side_by_side.mp4")
        summary["side_by_side"] = str(out / "side_by_side.mp4")

    finished_arms = [name for name, arm in summary["arms"].items() if arm.get("video") or arm.get("benchmark")]
    if measure and len(finished_arms) >= 2:
        arm_reports = {name: summary["arms"][name].get("benchmark") for name in finished_arms}
        bench = _load_benchmark_module()
        if bench is not None:
            report_md = bench.format_arms_markdown(arm_reports, scenario=scenario, arm_meta=summary["arms"])
        else:
            report_md = _fallback_arms_markdown(arm_reports, scenario=scenario, arm_meta=summary["arms"])
        report_path = out / "report.md"
        report_path.write_text(report_md, encoding="utf-8")
        summary["report"] = str(report_path)

    active_thresholds = {k: v for k, v in (thresholds or {}).items() if v is not None}
    if measure and active_thresholds:
        bench = _load_benchmark_module()
        if bench is not None:
            per_arm_gates = {}
            all_passed = True
            for name, arm in summary["arms"].items():
                if arm.get("benchmark") is None:
                    continue
                res = bench.evaluate_gates(arm["benchmark"], active_thresholds)
                per_arm_gates[name] = res
                if not res["passed"]:
                    all_passed = False
            summary["gates"] = {
                "passed": all_passed,
                "thresholds": active_thresholds,
                "arms": per_arm_gates,
            }

    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True)
    parser.add_argument("--graph", required=True)
    parser.add_argument("--server", default="http://127.0.0.1:8188")
    comfy = os.environ.get("COMFY_ROOT")
    parser.add_argument("--output", default=comfy and str(Path(comfy) / "output"), required=not comfy,
                        help="ComfyUI's output folder; defaults to $COMFY_ROOT/output")
    parser.add_argument("--out")
    parser.add_argument("--cap", type=float, default=600)
    parser.add_argument("--arm", action="append", help="render only these arms")
    parser.add_argument("--no-measure", action="store_true", help="skip temporal stability benchmarking and report.md")
    parser.add_argument("--plugin", action="append", help="optional benchmark metric plugin(s): ssim, lpips, face_similarity, all")
    parser.add_argument("--max-delta-e", type=float, default=None, help="threshold gate: max ΔE76")
    parser.add_argument("--max-mean-delta-e", type=float, default=None, help="threshold gate: mean ΔE76")
    parser.add_argument("--max-crackle", type=float, default=None, help="threshold gate: mean crackle")
    parser.add_argument("--max-crush16", type=float, default=None, help="threshold gate: mean crush16 fraction (0..1)")
    parser.add_argument("--max-seam-luma-step", type=float, default=None, help="threshold gate: max |seam L* step|")
    parser.add_argument("--max-overlap-mad", type=float, default=None, help="threshold gate: max latent overlap MAD")
    args = parser.parse_args(argv)
    spec_path = Path(args.spec)
    scenario = spec_path.stem.split("_")[0]
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    graph = json.loads(Path(args.graph).read_text(encoding="utf-8"))
    out = args.out or ROOT / ".tmp" / "smoke" / spec_path.stem
    thresholds = {
        "max_delta_e": args.max_delta_e,
        "max_mean_delta_e": args.max_mean_delta_e,
        "max_crackle": args.max_crackle,
        "max_crush16": args.max_crush16,
        "max_seam_luma_step": args.max_seam_luma_step,
        "max_overlap_mad": args.max_overlap_mad,
    }
    summary = run(
        spec, graph, scenario, out, args.output, args.server, args.cap, args.arm,
        measure=not args.no_measure, plugins=args.plugin, thresholds=thresholds,
    )
    print(json.dumps(summary, indent=2))
    if summary.get("gates") and not summary["gates"]["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
