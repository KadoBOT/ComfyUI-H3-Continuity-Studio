"""Isolated 1920x1080 Playwright recording utilities for H3 Continuity Studio 3.0 tutorial (Classic Studio-first)."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[3]
RAW_OUT = REPO / ".tmp" / "tutorial-video" / "raw"
DEMO_STATE_PATH = RAW_OUT / "demo_project.json"
REF_WORKFLOW = REPO / "examples" / "h3c_reference_all_nodes_studio.json"
COMFY_URL = os.environ.get("H3_COMFY_URL", "http://127.0.0.1:8188")

W, H = 1920, 1080

# Verified installed local models on the recording workstation (checked against /object_info).
VERIFIED_MODELS = {
    "video_unet": "10Eros_Max_h3_8stepTURBO_beta7_int8HQ.safetensors",
    "video_lora": "MiniMax-H3-Ref2VA-Acc-8Step.safetensors",
    "video_clip": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
    "video_vae": "minimax_h3_video_vae_fp16.safetensors",
    "audio_vae": "minimax_h3_audio_vae_fp32.safetensors",
    "tiny_vae": "taeh3_full.safetensors",
    "textgen_clip": "qwen3.5_9b_int8_convrot.safetensors",
    "still_unet": "minimax_h3_image_pruned_int8_convrot.safetensors",
    "still_clip": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
    "still_vae": "minimax_h3_image_vae_fp16.safetensors",
}

INIT_SCRIPT = r"""
(() => {
  const mount = () => {
    if (!document.documentElement || document.getElementById('h3rec-cursor')) return;
    const c = document.createElement('div');
    c.id = 'h3rec-cursor';
    c.style.cssText = (
      'position:fixed;left:-80px;top:-80px;width:24px;height:24px;border-radius:50%;'
      + 'background:rgba(255,183,77,0.88);border:2.5px solid #fff;'
      + 'box-shadow:0 0 0 3px rgba(8,11,16,0.55),0 6px 18px rgba(0,0,0,0.45);'
      + 'z-index:2147483647;pointer-events:none;transform:translate(-50%,-50%) scale(1);'
      + 'transition:transform 0.09s ease-out;'
    );
    document.documentElement.appendChild(c);
    addEventListener('mousemove', (e) => {
      c.style.left = e.clientX + 'px';
      c.style.top = e.clientY + 'px';
    }, true);
    addEventListener('mousedown', () => {
      c.style.transform = 'translate(-50%,-50%) scale(0.72)';
    }, true);
    addEventListener('mouseup', () => {
      c.style.transform = 'translate(-50%,-50%) scale(1)';
    }, true);
  };
  if (document.readyState !== 'loading') mount();
  else addEventListener('DOMContentLoaded', mount);
  setInterval(mount, 700);
  setInterval(() => {
    document.querySelectorAll('li[role="alert"], .p-toast-message, .comfyui-easyuse-toast').forEach((el) => {
      if ((el.textContent || '').includes('Version Compatibility') || el.classList.contains('p-toast-message')) {
        el.remove();
      }
    });
  }, 300);
})();
"""


def api_json(path: str, data: dict | None = None, method: str | None = None) -> dict:
    url = COMFY_URL + path
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"} if body is not None else {},
        method=method or ("POST" if body is not None else "GET"),
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def find_chromium_executable() -> str | None:
    env_exec = os.environ.get("H3_TUTORIAL_CHROME") or os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
    if env_exec and Path(env_exec).is_file():
        return env_exec
    ms_pw = Path.home() / "AppData" / "Local" / "ms-playwright"
    if ms_pw.is_dir():
        for pattern in (
            "chromium-*/chrome-win64/chrome.exe",
            "chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe",
        ):
            matches = sorted(ms_pw.glob(pattern), reverse=True)
            if matches:
                return str(matches[0])
    chrome = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
    return str(chrome) if chrome.is_file() else None


def cleanup_demo_projects(title_or_seq_prefixes: tuple[str, ...] = ("lantern_pier", "v3_studio_demo")) -> list[str]:
    """Delete any prior tutorial demo projects from ComfyUI store so sec_02 genuinely starts empty."""
    removed: list[str] = []
    try:
        listing = api_json("/h3c/projects")
    except Exception:
        return removed
    for item in listing.get("projects", []):
        pid = str(item.get("id") or "")
        seq = str(item.get("sequence") or "").lower()
        title = str(item.get("title") or "").lower()
        if any(seq.startswith(p) or title.startswith(p.replace("_", " ")) or title.startswith(p) for p in title_or_seq_prefixes):
            try:
                api_json(f"/h3c/projects/{pid}", method="DELETE")
                removed.append(pid)
            except Exception:
                pass
    seq_root = Path("D:/Projects/ComfyUI_windows_portable/ComfyUI/output/h3_sequences")
    if seq_root.is_dir():
        import shutil
        for d in seq_root.iterdir():
            if d.is_dir() and any(d.name.lower().startswith(p) for p in title_or_seq_prefixes):
                shutil.rmtree(d, ignore_errors=True)
    return removed


def save_demo_project_state(data: dict) -> Path:
    RAW_OUT.mkdir(parents=True, exist_ok=True)
    DEMO_STATE_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return DEMO_STATE_PATH


def load_demo_project_state() -> dict:
    if not DEMO_STATE_PATH.is_file():
        raise FileNotFoundError(f"Missing {DEMO_STATE_PATH}; run sec_02 / sec_03 first.")
    return json.loads(DEMO_STATE_PATH.read_text(encoding="utf-8"))


def validate_installed_models() -> dict[str, str]:
    """Validate VERIFIED_MODELS against live ComfyUI /object_info so GPU renders never hit missing weights."""
    oi = api_json("/object_info")
    resolved = dict(VERIFIED_MODELS)

    def _pick(node_name: str, field_name: str, preferred: str) -> str:
        node = oi.get(node_name, {})
        inp = node.get("input", {})
        spec = inp.get("required", {}).get(field_name) or inp.get("optional", {}).get(field_name)
        opts = spec[0] if isinstance(spec, list) and spec and isinstance(spec[0], list) else []
        if preferred in opts:
            return preferred
        if opts:
            return opts[0]
        return preferred

    resolved["video_unet"] = _pick("UNETLoader", "unet_name", VERIFIED_MODELS["video_unet"])
    resolved["video_clip"] = _pick("CLIPLoader", "clip_name", VERIFIED_MODELS["video_clip"])
    resolved["video_vae"] = _pick("VAELoader", "vae_name", VERIFIED_MODELS["video_vae"])
    resolved["audio_vae"] = _pick("VAELoader", "vae_name", VERIFIED_MODELS["audio_vae"])
    resolved["tiny_vae"] = _pick("FastDeropeTAELoader", "tae_name", VERIFIED_MODELS["tiny_vae"])
    resolved["still_unet"] = _pick("H3C_MiniMaxH3ImageStill", "diffusion_model", VERIFIED_MODELS["still_unet"])
    resolved["still_clip"] = _pick("H3C_MiniMaxH3ImageStill", "text_encoder", VERIFIED_MODELS["still_clip"])
    resolved["still_vae"] = _pick("H3C_MiniMaxH3ImageStill", "vae", VERIFIED_MODELS["still_vae"])
    return resolved


def load_reference_workflow(
    *,
    project_id: str | None = None,
    sequence_name: str | None = None,
    timeline_obj: dict | None = None,
    width: int = 768,
    height: int = 448,
    context_frames: str = "22",
    carry_audio: bool = True,
    graph_seed: str = "v3-tutorial",
    override_models: bool = True,
    bypass_facerefiner: bool = False,
) -> dict:
    """Build an isolated in-memory ComfyUI workflow from the 25-node reference graph with verified local models."""
    wf = json.loads(REF_WORKFLOW.read_text(encoding="utf-8"))
    gid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"h3c-v3-tutorial/{graph_seed}"))
    wf["id"] = gid
    wf.setdefault("extra", {})["h3c_story_id"] = gid

    models = validate_installed_models() if override_models else dict(VERIFIED_MODELS)

    for node in wf["nodes"]:
        nid = node.get("id")
        ntype = node.get("type")
        if override_models:
            if nid == 2 and ntype == "UNETLoader":
                node["widgets_values"] = [models["video_unet"], "default"]
                node["widgets_values_named"] = {"unet_name": models["video_unet"], "weight_dtype": "default"}
            elif nid == 3 and ntype == "LoraLoaderModelOnly":
                node["mode"] = 4
            elif nid == 4 and ntype == "FastDeropeTAELoader":
                node["widgets_values"] = [models["tiny_vae"]]
                node["widgets_values_named"] = {"tae_name": models["tiny_vae"]}
            elif nid == 5 and ntype == "CLIPLoader":
                node["widgets_values"] = [models["video_clip"], "minimax", "default"]
                node["widgets_values_named"] = {"clip_name": models["video_clip"], "type": "minimax", "device": "default"}
            elif nid == 6 and ntype == "VAELoader":
                node["widgets_values"] = [models["video_vae"]]
                node["widgets_values_named"] = {"vae_name": models["video_vae"]}
            elif nid == 7 and ntype == "VAELoader":
                node["widgets_values"] = [models["audio_vae"]]
                node["widgets_values_named"] = {"vae_name": models["audio_vae"]}
            elif nid == 8 and ntype == "ModelPreviewOverrideKJ":
                node["widgets_values"] = [512, 80, True, 24, 12, models["tiny_vae"], ""]
                node["widgets_values_named"] = {
                    "max_resolution": 512,
                    "jpeg_quality": 80,
                    "suppress_default_preview": True,
                    "preview_frames": 24,
                    "preview_fps": 12,
                    "tiny_vae": models["tiny_vae"],
                }
            elif nid == 10 and ntype == "CLIPLoader":
                node["widgets_values"] = [models["textgen_clip"], "qwen_image", "default"]
                node["widgets_values_named"] = {"clip_name": models["textgen_clip"], "type": "qwen_image", "device": "default"}
            elif nid == 18 and ntype == "H3C_MiniMaxH3ImageStill":
                vals = list(node.get("widgets_values") or [])
                while len(vals) < 10:
                    vals.append("")
                vals[0] = models["still_unet"]
                vals[1] = models["still_clip"]
                vals[2] = models["still_vae"]
                vals[6] = 1024
                vals[7] = 576
                node["widgets_values"] = vals
                if "widgets_values_named" in node:
                    node["widgets_values_named"].update({
                        "diffusion_model": models["still_unet"],
                        "text_encoder": models["still_clip"],
                        "vae": models["still_vae"],
                        "width": 1024,
                        "height": 576,
                    })
            elif nid == 35 and ntype == "MiniMaxH3SigmaShift":
                node["widgets_values"] = [12.0, 3.0]
                node["widgets_values_named"] = {"shift_video": 12.0, "shift_audio": 3.0}
            elif nid == 37 and ntype == "BasicScheduler":
                node["widgets_values"] = ["simple", 8, 1.0]
                node["widgets_values_named"] = {"scheduler": "simple", "steps": 8, "denoise": 1.0}
            elif nid == 40 and ntype == "KSamplerSelect":
                node["widgets_values"] = ["euler"]
                node["widgets_values_named"] = {"sampler_name": "euler"}

        if bypass_facerefiner and nid in range(47, 60):
            node["mode"] = 4
        if bypass_facerefiner and nid == 62 and ntype == "H3C_SaveSegment":
            # Wire H3C_ContextAVDecode (node 44) directly into H3C_SaveSegment.images
            for inp in node.get("inputs", []):
                if inp.get("name") == "images":
                    inp["link"] = 70
            # Re-point link 70 target from node 47 to node 44 -> 62
        if ntype == "H3C_Timeline":
            vals = list(node.get("widgets_values") or [])
            while len(vals) < 10:
                vals.append("")
            seq = sequence_name or "lantern_pier"
            tl_str = json.dumps(timeline_obj, ensure_ascii=False) if timeline_obj is not None else vals[6]
            vals[0] = seq
            vals[1] = width
            vals[2] = height
            vals[3] = str(context_frames)
            vals[4] = bool(carry_audio)
            vals[5] = "match"
            vals[6] = tl_str
            vals[7] = 0
            vals[8] = project_id or ""
            node["widgets_values"] = vals
            if "widgets_values_named" in node:
                node["widgets_values_named"].update({
                    "name": seq,
                    "width": width,
                    "height": height,
                    "context_frames": str(context_frames),
                    "carry_audio": bool(carry_audio),
                    "ref_image_size": "match",
                    "timeline": tl_str,
                    "audio_context_frames": 0,
                    "project_id": project_id or "",
                })

    if bypass_facerefiner:
        # Update link 70 (44.IMAGES -> 62.images) cleanly
        for link in wf.get("links", []):
            if link[0] == 70:
                link[1] = 44
                link[2] = 0
                link[3] = 62
                link[4] = 0
        for node in wf["nodes"]:
            if node.get("id") == 44:
                for out in node.get("outputs", []):
                    if out.get("name") == "IMAGE":
                        out["links"] = [70]
    elif override_models:
        # Give FaceRefiner (node 55) its own unwrapped MiniMaxH3SigmaShift (node 72) off ModelPreviewOverrideKJ (node 8)
        # so H3C_ContinuityProtection (node 34) only wraps Pass 1 (node 41) on continuing clips.
        max_nid = max((n.get("id", 0) for n in wf["nodes"]), default=71)
        max_lid = max((l[0] for l in wf.get("links", [])), default=110)
        shift2_id = max_nid + 1
        in_link_id = max_lid + 1
        wf["nodes"].append({
            "id": shift2_id,
            "type": "MiniMaxH3SigmaShift",
            "pos": [5920, 420],
            "size": [260, 82],
            "flags": {},
            "order": 99,
            "mode": 0,
            "inputs": [
                {"localized_name": "model", "name": "model", "type": "MODEL", "link": in_link_id},
                {"localized_name": "shift_video", "name": "shift_video", "type": "FLOAT", "widget": {"name": "shift_video"}, "link": None},
                {"localized_name": "shift_audio", "name": "shift_audio", "type": "FLOAT", "widget": {"name": "shift_audio"}, "link": None},
            ],
            "outputs": [{"localized_name": "MODEL", "name": "MODEL", "type": "MODEL", "links": [77]}],
            "properties": {"Node name for S&R": "MiniMaxH3SigmaShift"},
            "widgets_values": [12.0, 3.0],
            "widgets_values_named": {"shift_video": 12.0, "shift_audio": 3.0},
        })
        wf["last_node_id"] = shift2_id
        wf["last_link_id"] = in_link_id
        wf["links"].append([in_link_id, 8, 0, shift2_id, 0, "MODEL"])
        for link in wf["links"]:
            if link[0] == 77:
                link[1] = shift2_id
                link[2] = 0
        for node in wf["nodes"]:
            if node.get("id") == 8:
                for out in node.get("outputs", []):
                    if out.get("name") == "MODEL":
                        out["links"] = list(out.get("links") or []) + [in_link_id]
            elif node.get("id") == 35:
                for out in node.get("outputs", []):
                    if out.get("name") == "MODEL":
                        out["links"] = [lid for lid in (out.get("links") or []) if lid != 77]
    return wf


class Recorder:
    """Context manager recording a single 1920x1080 capture to .tmp/tutorial-video/raw/<name>.webm."""

    def __init__(self, name: str, out_dir: Path = RAW_OUT):
        self.name = name
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.video_path: Path | None = None
        self.page_errors: list[str] = []

    def __enter__(self):
        self.pw = sync_playwright().start()
        exe = find_chromium_executable()
        self.browser = self.pw.chromium.launch(
            **({"executable_path": exe} if exe else {}),
            headless=True,
            args=["--disable-gpu-sandbox"],
        )
        self.ctx = self.browser.new_context(
            viewport={"width": W, "height": H},
            device_scale_factor=1,
            record_video_dir=str(self.out_dir),
            record_video_size={"width": W, "height": H},
        )
        self.ctx.add_init_script(INIT_SCRIPT)
        self.ctx.set_default_timeout(15000)
        self.page = self.ctx.new_page()
        self.t0 = time.monotonic()
        self.ready_at: float = 0.0
        self.page.on("pageerror", lambda err: self.page_errors.append(str(err)))
        return self

    def mark_ready(self):
        """Record exact elapsed video timestamp once ComfyUI/Studio is loaded cleanly."""
        self.ready_at = round(max(0.0, time.monotonic() - self.t0), 3)
        print(f"[rec] ready_at={self.ready_at:.2f}s for {self.name}", flush=True)

    def __exit__(self, *exc):
        video = self.page.video
        self.ctx.close()
        raw_path = Path(video.path())
        target = self.out_dir / f"{self.name}.webm"
        if target.exists():
            target.unlink()
        raw_path.replace(target)
        self.video_path = target
        meta = {"name": self.name, "ready_at": self.ready_at, "page_errors": self.page_errors}
        (self.out_dir / f"{self.name}.meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        self.browser.close()
        self.pw.stop()
        print(f"[rec] saved {target} (ready_at={self.ready_at:.2f}s, page_errors={len(self.page_errors)})", flush=True)

    def pause(self, seconds: float = 0.8):
        self.page.wait_for_timeout(max(1, int(seconds * 1000)))

    def move_to(self, loc, steps: int = 18):
        box = loc.bounding_box()
        if not box:
            return
        self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=steps)

    def click(self, loc, wait: float = 0.7):
        loc.scroll_into_view_if_needed()
        self.move_to(loc)
        self.page.wait_for_timeout(150)
        loc.click()
        self.pause(wait)

    def hover(self, loc, wait: float = 0.9):
        loc.scroll_into_view_if_needed()
        self.move_to(loc)
        self.pause(wait)

    def safe_click(self, loc, wait: float = 0.7) -> bool:
        try:
            if loc.count() and loc.first.is_visible():
                self.click(loc.first, wait)
                return True
        except Exception as exc:
            print(f"  [skip click] {exc}", flush=True)
        return False

    def dismiss_modals(self):
        self.page.evaluate("""() => {
          document.querySelectorAll('.p-toast-message, .comfyui-easyuse-toast').forEach(e => e.remove());
          document.querySelectorAll('.p-dialog-header-close, button[aria-label="Close"]').forEach(b => {
            if (b.closest('.p-dialog') && !b.closest('[aria-label="H3 Studio"]')) {
              b.click();
            }
          });
        }""")

    def open_blank_comfy(self):
        self.page.add_init_script("localStorage.removeItem('h3cx-layout');")
        self.page.goto(COMFY_URL + "/")
        self.page.wait_for_function(
            "!!(window.app && window.app.graph && typeof window.app.loadGraphData === 'function')",
            timeout=60000,
        )
        self.pause(0.8)
        self.page.evaluate("""() => {
          window.app.graph.clear();
          const c = window.app.canvas;
          if (c) {
            c.ds.scale = 0.85;
            c.ds.offset = [200, 180];
            c.setDirty(true, true);
          }
        }""")
        self.pause(0.6)
        self.dismiss_modals()

    def load_comfy_workflow(self, wf: dict):
        self.page.add_init_script("localStorage.removeItem('h3cx-layout');")
        self.page.goto(COMFY_URL + "/")
        self.page.wait_for_function(
            "!!(window.app && window.app.graph && typeof window.app.loadGraphData === 'function')",
            timeout=60000,
        )
        self.pause(1.0)
        self.page.evaluate("async (wf) => { await window.app.loadGraphData(wf); }", wf)
        self.pause(1.2)
        self.dismiss_modals()

    def pan_to_group(self, group_index: int, padding: float = 90.0, duration_s: float = 0.9):
        """Smoothly pan & zoom LiteGraph view onto group[group_index]."""
        self.page.evaluate(
            """async ({idx, pad, durMs}) => {
              const c = window.app?.canvas;
              const g = window.app?.rootGraph ?? window.app?.graph;
              const grp = (g?._groups || [])[idx];
              if (!c || !grp) return;
              const [gx, gy, gw, gh] = grp._bounding || grp.bounding || [0, 0, 900, 900];
              const vw = c.canvas?.width || 1920;
              const vh = c.canvas?.height || 1080;
              const targetScale = Math.max(0.32, Math.min(1.05, Math.min((vw - pad * 2) / gw, (vh - pad * 2) / gh)));
              const cx = gx + gw / 2;
              const cy = gy + gh / 2;
              const targetOx = (vw / 2) / targetScale - cx;
              const targetOy = (vh / 2) / targetScale - cy;
              const startScale = c.ds.scale;
              const startOx = c.ds.offset[0];
              const startOy = c.ds.offset[1];
              const t0 = performance.now();
              await new Promise(resolve => {
                function step(now) {
                  const raw = Math.min(1, (now - t0) / durMs);
                  const e = 1 - Math.pow(1 - raw, 3);
                  c.ds.scale = startScale + (targetScale - startScale) * e;
                  c.ds.offset[0] = startOx + (targetOx - startOx) * e;
                  c.ds.offset[1] = startOy + (targetOy - startOy) * e;
                  c.setDirty(true, true);
                  if (raw < 1) requestAnimationFrame(step);
                  else resolve();
                }
                requestAnimationFrame(step);
              });
            }""",
            {"idx": group_index, "pad": padding, "durMs": int(duration_s * 1000)},
        )
        self.pause(0.4)

    def open_studio(self, timeline_height: int | None = None):
        if timeline_height:
            self.page.evaluate(f"localStorage.setItem('h3cx-layout', JSON.stringify({{track: {timeline_height}}}));")
        self.page.get_by_role("button", name="Open Studio").first.evaluate("b => b.click()")
        self.page.wait_for_function(
            "() => !!document.querySelector('[aria-label=\"H3 Studio\"]:not([hidden])')",
            timeout=25000,
        )
        self.pause(1.0)
        self.dismiss_modals()
        # Handle any saved-draft conflict banner cleanly by clicking Load from workflow
        load_wf_btn = self.page.get_by_role("button", name="Load from workflow", exact=True)
        if load_wf_btn.count() and load_wf_btn.first.is_visible():
            self.click(load_wf_btn.first, 0.8)
        return self.page.locator('[aria-label="H3 Studio"]')

    def read_timeline_project_binding(self) -> dict:
        """Read current H3C_Timeline project_id & sequence from the live ComfyUI graph."""
        return self.page.evaluate("""() => {
          const g = window.app?.rootGraph ?? window.app?.graph;
          const node = (g?._nodes || []).find(n => n.type === 'H3C_Timeline');
          if (!node) return {};
          const w = (name) => node.widgets?.find(x => x.name === name)?.value;
          return {
            project_id: w('project_id') || '',
            sequence: w('name') || '',
            width: w('width') || 768,
            height: w('height') || 448,
            context_frames: String(w('context_frames') || '22'),
            carry_audio: Boolean(w('carry_audio')),
            timeline: w('timeline') || '',
          };
        }""")

    def select_clip(self, clip_num: int, wait: float = 0.7):
        st = self.page.locator('[aria-label="H3 Studio"]')
        self.page.evaluate("() => { const f = document.querySelector('footer.h3cx-track'); if (f) f.scrollTop = f.scrollHeight; }")
        self.pause(0.2)
        btn = st.get_by_role("button", name=f"Clip {clip_num}", exact=True).first
        self.click(btn, wait)
