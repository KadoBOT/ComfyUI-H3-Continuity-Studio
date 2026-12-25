"""Isolated 1920x1080 Playwright recording utilities for H3 Continuity Studio 3.0 tutorial."""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[3]
RAW_OUT = REPO / ".tmp" / "tutorial-video" / "raw"
PROJECTS_DIR = REPO / "docs" / "tutorial-video" / "projects"
REF_WORKFLOW = REPO / "examples" / "h3c_reference_all_nodes_studio.json"
COMFY_URL = os.environ.get("H3_COMFY_URL", "http://127.0.0.1:8188")

W, H = 1920, 1080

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


def load_reference_workflow(project_json: Path | None = None, sequence_name: str | None = None, graph_seed: str = "v3-tutorial") -> dict:
    """Build an isolated in-memory ComfyUI workflow from the reference graph without touching user disk files."""
    wf = json.loads(REF_WORKFLOW.read_text(encoding="utf-8"))
    gid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"h3c-v3-tutorial/{graph_seed}"))
    wf["id"] = gid
    wf.setdefault("extra", {})["h3c_story_id"] = gid

    if project_json is not None:
        proj = json.loads(project_json.read_text(encoding="utf-8"))
        s = proj["settings"]
        seq = sequence_name or proj.get("sequence") or project_json.stem
        tl_json = json.dumps(proj["timeline"], ensure_ascii=False)
        for node in wf["nodes"]:
            if node["type"] == "H3C_Timeline":
                vals = list(node.get("widgets_values") or [])
                while len(vals) < 10:
                    vals.append("")
                vals[0:8] = [
                    seq,
                    s.get("width", 1024),
                    s.get("height", 576),
                    str(s.get("context_frames", 39)),
                    bool(s.get("carry_audio", True)),
                    s.get("ref_image_size", "match"),
                    tl_json,
                    s.get("audio_context_frames", 0),
                ]
                vals[8] = ""  # avoid hijacking an existing server project store ID
                node["widgets_values"] = vals
                if "widgets_values_named" in node:
                    named = node["widgets_values_named"]
                    named["name"] = seq
                    named["width"] = vals[1]
                    named["height"] = vals[2]
                    named["context_frames"] = vals[3]
                    named["carry_audio"] = vals[4]
                    named["ref_image_size"] = vals[5]
                    named["timeline"] = tl_json
                    named["audio_context_frames"] = vals[7]
                    named["project_id"] = ""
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
        self.ctx.set_default_timeout(12000)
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
        time.sleep(seconds)

    def settle(self):
        self.page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")

    def move_to(self, loc, steps: int = 18):
        box = loc.bounding_box()
        if not box:
            return
        self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=steps)

    def click(self, loc, wait: float = 0.7):
        loc.scroll_into_view_if_needed()
        self.move_to(loc)
        time.sleep(0.15)
        loc.click()
        time.sleep(wait)

    def hover(self, loc, wait: float = 0.9):
        loc.scroll_into_view_if_needed()
        self.move_to(loc)
        time.sleep(wait)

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
            if (b.closest('.p-dialog') && !b.closest('[aria-label="H3 Studio"], [aria-label="H3 Canvas"]')) {
              b.click();
            }
          });
        }""")

    def load_comfy_workflow(self, wf: dict):
        self.page.add_init_script("localStorage.removeItem('h3cx-layout');")
        self.page.goto(COMFY_URL + "/")
        self.page.wait_for_function(
            "!!(window.app && window.app.graph && typeof window.app.loadGraphData === 'function')",
            timeout=60000,
        )
        self.pause(1.2)
        self.page.evaluate("async (wf) => { await window.app.loadGraphData(wf); }", wf)
        self.pause(1.4)
        self.dismiss_modals()

    def pan_to_group(self, group_index: int, padding: float = 90.0, duration_s: float = 0.9):
        """Smoothly pan & zoom LiteGraph canvas onto group[group_index]."""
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

    def open_studio(self, interface: str = "classic", timeline_height: int | None = None):
        if timeline_height:
            self.page.evaluate(f"localStorage.setItem('h3cx-layout', JSON.stringify({{track: {timeline_height}}}));")
        self.page.get_by_role("button", name="Open Studio").first.evaluate("b => b.click()")
        # Studio can open into Canvas or Classic depending on blank/remembered state
        self.page.wait_for_function(
            "() => !!(document.querySelector('[aria-label=\"H3 Studio\"]:not([hidden]), [aria-label=\"H3 Canvas\"]:not([hidden])'))",
            timeout=25000,
        )
        self.pause(1.2)
        self.dismiss_modals()
        # Handle any saved-draft conflict banner cleanly by clicking Load from workflow
        load_wf_btn = self.page.get_by_role("button", name="Load from workflow", exact=True)
        if load_wf_btn.count() and load_wf_btn.first.is_visible():
            self.click(load_wf_btn.first, 0.8)

        if interface == "canvas":
            btn = self.page.locator('.h3cs-switch button:has-text("Canvas")').first
            if btn.count() and btn.get_attribute("aria-pressed") != "true":
                self.click(btn, 0.9)
            return self.page.locator('[aria-label="H3 Canvas"]')
        else:
            btn = self.page.locator('.h3cs-switch button:has-text("Classic")').first
            if btn.count() and btn.get_attribute("aria-pressed") != "true":
                self.click(btn, 0.9)
            return self.page.locator('[aria-label="H3 Studio"]')

    def switch_shell(self, which: str):
        label = "Canvas" if which == "canvas" else "Classic"
        btn = self.page.locator(f'.h3cs-switch button:has-text("{label}"):visible').first
        if btn.count() and btn.get_attribute("aria-pressed") != "true":
            self.click(btn, 0.9)
        return self.page.locator('[aria-label="H3 Canvas"]' if which == "canvas" else '[aria-label="H3 Studio"]')

    def select_clip(self, clip_num: int, wait: float = 0.7):
        st = self.page.locator('[aria-label="H3 Studio"]')
        self.page.evaluate("() => { const f = document.querySelector('footer.h3cx-track'); if (f) f.scrollTop = f.scrollHeight; }")
        self.pause(0.2)
        btn = st.get_by_role("button", name=f"Clip {clip_num}", exact=True).first
        self.click(btn, wait)
