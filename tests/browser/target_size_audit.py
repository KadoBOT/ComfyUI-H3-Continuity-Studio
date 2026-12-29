# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "playwright",
#   "axe-playwright-python",
# ]
# ///
"""Playwright + axe-core WCAG 2.2 SC 2.5.8 Target Size (Minimum) regression audit.

Verifies zero `axe-core` `target-size` violations and >= 24x24 CSS px DOM geometry across:
1. CameraPickerModal (.h3cam-slot-rm and .h3cam-pill button)
2. PatchInspector spatial mask (Invert spatial mask checkbox + clearance from .h3cp-mask-actions & Render patch)
3. fillReferenceSwitches (Enable reference audio1/audio2/image1 checkboxes and .h3cr-card-act buttons)

Set H3C_SCREENSHOT_DIR=/tmp to save verification screenshots.
"""
from __future__ import annotations

import base64
import json
import math
import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

try:
    from axe_playwright_python.sync_playwright import Axe
except ImportError:
    Axe = None

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).parent))
from studio_fixture import FIXTURE as STUDIO_BASE

ROOT = Path.cwd().resolve()
SHOT_DIR = Path(os.environ["H3C_SCREENSHOT_DIR"]) if os.environ.get("H3C_SCREENSHOT_DIR") else None
MIN_TARGET_PX = 24.0
MIN_GAP_PX = 4.0

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWQAAAABJRU5ErkJggg=="
)

REF_PREVIEW_SVG = (
    "data:image/svg+xml;utf8,"
    + "<svg xmlns='http://www.w3.org/2000/svg' width='160' height='120' viewBox='0 0 160 120'>"
    + "<rect width='160' height='120' fill='%23233044'/>"
    + "<circle cx='80' cy='52' r='26' fill='%237da7e8'/>"
    + "<rect x='34' y='88' width='92' height='16' rx='6' fill='%23486492'/>"
    + "</svg>"
)

# Extend Studio fixture with connected image/audio references and a clip patch with spatial_mask.
FIXTURE = STUDIO_BASE.replace(
    "<head>",
    '<head><meta charset="utf-8">',
).replace(
    "connected:()=>({images:[],audios:[],videos:[],video_audios:[]})",
    "connected:()=>({"
    f"images:[{{name:'image1',title:'Hero Front',preview:{json.dumps(REF_PREVIEW_SVG)},replaced:true,replacementSource:'custom.png'}}],"
    "audios:[{name:'audio1',title:'Dialogue Stem'},{name:'audio2',title:'Ambient Wind'}],"
    "videos:[],video_audios:[]})",
)


def make_router(fixture_html: str):
    def route(request):
        path = unquote(urlparse(request.request.url).path)
        if path == "/fixture":
            return request.fulfill(body=fixture_html, content_type="text/html")
        if path == "/scripts/app.js":
            return request.fulfill(body="export const app=window.fixtureApp;", content_type="text/javascript")
        if path == "/scripts/api.js":
            return request.fulfill(
                body=(
                    "export const api={apiURL:path=>path,addEventListener(){},"
                    "fetchApi:async()=>({status:200,ok:true,json:async()=>({revision:0,value:null})})};"
                ),
                content_type="text/javascript",
            )
        if path == "/view":
            return request.fulfill(body=PNG_1X1, content_type="image/png")
        target = (ROOT / path.lstrip("/")).resolve()
        if ROOT in target.parents and target.is_file():
            suffix = target.suffix.lower()
            if suffix in (".js", ".mjs"):
                ctype = "text/javascript"
            elif suffix == ".css":
                ctype = "text/css"
            elif suffix == ".svg":
                ctype = "image/svg+xml"
            elif suffix == ".png":
                ctype = "image/png"
            elif suffix == ".webp":
                ctype = "image/webp"
            elif suffix in (".jpg", ".jpeg"):
                ctype = "image/jpeg"
            elif suffix == ".json":
                ctype = "application/json"
            else:
                ctype = "application/octet-stream"
            return request.fulfill(body=target.read_bytes(), content_type=ctype)
        return request.abort()

    return route


def run_target_size_axe(axe, page, selector: str) -> list[dict]:
    if axe is None:
        return []
    options = {"runOnly": {"type": "rule", "values": ["target-size"]}}
    results = axe.run(page, context=selector, options=options)
    return results.response.get("violations", [])


def rect_gap(a: dict, b: dict) -> float:
    dx = max(0.0, a["left"] - b["right"], b["left"] - a["right"])
    dy = max(0.0, a["top"] - b["bottom"], b["top"] - a["bottom"])
    return math.hypot(dx, dy)


def circles_intersect(a: dict, b: dict, diameter: float = 24.0) -> bool:
    """True when the 24px-diameter circle centered on `a` intersects rect `b`."""
    cx = (a["left"] + a["right"]) / 2.0
    cy = (a["top"] + a["bottom"]) / 2.0
    nearest_x = min(max(cx, b["left"]), b["right"])
    nearest_y = min(max(cy, b["top"]), b["bottom"])
    return math.hypot(cx - nearest_x, cy - nearest_y) < (diameter / 2.0)


def check_no_horizontal_overflow(page, container_selector: str) -> list[str]:
    return page.evaluate(
        """(sel) => {
            const pane = document.querySelector(sel);
            if (!pane) return [`missing ${sel}`];
            const paneRect = pane.getBoundingClientRect();
            const edge = paneRect.right - (pane.offsetWidth - pane.clientWidth);
            const issues = [];
            for (const el of pane.querySelectorAll('button, input, label, select')) {
                const style = getComputedStyle(el);
                if (style.display === 'none' || style.visibility === 'hidden') continue;
                const r = el.getBoundingClientRect();
                if (r.width === 0 || r.height === 0) continue;
                if (r.right > edge + 1.5 || r.left < paneRect.left - 1.5) {
                    issues.push(`${el.tagName.toLowerCase()}.${[...el.classList].join('.')} left=${r.left.toFixed(1)} right=${r.right.toFixed(1)} pane=[${paneRect.left.toFixed(1)},${edge.toFixed(1)}]`);
                }
            }
            return issues;
        }""",
        container_selector,
    )


def audit_camera_picker(page, axe: Axe) -> dict:
    page.evaluate(
        """async () => {
            const { CameraPickerModal } = await import('/web/h3c_camera_picker.mjs');
            const { default: CAMERA_CATALOG } = await import('/web/h3c_camera_catalog.mjs');
            const framing = CAMERA_CATALOG.framing[0];
            const recipe = CAMERA_CATALOG.comboRecipes[0];
            window._camModal?.close?.();
            window._camModal = new CameraPickerModal({
                onApply: () => ({ ok: true }),
            });
            window._camModal.open({
                shotNumber: 1,
                initialMode: 'movement',
                initialSelection: {
                    framingId: framing.id,
                    movementId: recipe.primary.movementId,
                    variantId: recipe.primary.variantId,
                    secondaryMovementId: recipe.secondary.movementId,
                    secondaryVariantId: recipe.secondary.variantId,
                },
            });
        }"""
    )
    page.wait_for_selector(".h3cam-dialog", state="visible")
    page.wait_for_timeout(120)

    metrics = page.evaluate(
        """() => {
            const box = (el) => {
                const r = el.getBoundingClientRect();
                return {
                    label: el.getAttribute('aria-label') || el.textContent?.trim() || el.tagName,
                    cls: [...el.classList].join('.'),
                    width: Number(r.width.toFixed(2)),
                    height: Number(r.height.toFixed(2)),
                };
            };
            return {
                slotRm: [...document.querySelectorAll('.h3cam-dialog .h3cam-slot-rm')].map(box),
                pillBtns: [...document.querySelectorAll('.h3cam-dialog .h3cam-pill button')].map(box),
            };
        }"""
    )
    assert len(metrics["slotRm"]) >= 2, f"Expected >= 2 .h3cam-slot-rm buttons, got {metrics['slotRm']}"
    assert len(metrics["pillBtns"]) >= 3, f"Expected >= 3 .h3cam-pill buttons, got {metrics['pillBtns']}"

    for item in metrics["slotRm"] + metrics["pillBtns"]:
        assert item["width"] >= MIN_TARGET_PX - 0.1 and item["height"] >= MIN_TARGET_PX - 0.1, (
            f"CameraPickerModal target below 24x24px: {item}"
        )

    violations = run_target_size_axe(axe, page, ".h3cam-dialog")
    assert not violations, f"CameraPickerModal axe target-size violations: {json.dumps(violations, indent=2)}"

    overflow = check_no_horizontal_overflow(page, ".h3cam-dialog")
    assert not overflow, f"CameraPickerModal horizontal overflow: {overflow}"

    if SHOT_DIR:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        page.locator(".h3cam-dialog").screenshot(
            path=str(SHOT_DIR / "target-size-camera-picker.png"), animations="disabled"
        )

    page.evaluate("window._camModal?.close?.()")
    page.wait_for_timeout(80)
    return metrics


def audit_patch_inspector(page, axe: Axe) -> dict:
    page.evaluate(
        """() => {
            const doc = window.stored();
            const b2 = doc.boxes.find((b) => b.id === 'b2');
            b2.patches = [{
                id: 'p1',
                kind: 'ai_chunk',
                in_frame: 0,
                out_frame: 48,
                prompt: 'Replace the mug on the counter.',
                spatial_mask: {
                    file: { filename: 'mask.png', subfolder: 'h3_continuity', type: 'output' },
                    feather_px: 12,
                    dilation_px: 4,
                    invert: false,
                },
            }];
            window.editor.host.write(JSON.stringify(doc));
            window.editor.load();
            window.studio.inspect({ kind: 'patch', boxId: 'b2', patchId: 'p1', reveal: true });
            window.studio.refresh();
        }"""
    )
    page.wait_for_selector('.h3cp-root input[aria-label="Invert spatial mask"]', state="visible")
    page.locator('.h3cp-root input[aria-label="Invert spatial mask"]').scroll_into_view_if_needed()
    page.wait_for_timeout(120)

    metrics = page.evaluate(
        """() => {
            const rectOf = (el) => {
                const r = el.getBoundingClientRect();
                return {
                    left: r.left, top: r.top, right: r.right, bottom: r.bottom,
                    width: Number(r.width.toFixed(2)),
                    height: Number(r.height.toFixed(2)),
                };
            };
            const invertInput = document.querySelector('.h3cp-root input[aria-label="Invert spatial mask"]');
            const invertLabel = invertInput?.closest('label');
            const renderBtn = document.querySelector('.h3cp-root .h3cp-render-btn');
            const maskActionBtns = [...document.querySelectorAll('.h3cp-root .h3cp-mask-actions button')];
            const takesSelect = document.querySelector('.h3cp-root select[aria-label="Patch takes"]');
            const takesLabel = takesSelect?.closest('label');
            return {
                invertInput: invertInput ? rectOf(invertInput) : null,
                invertLabel: invertLabel ? rectOf(invertLabel) : null,
                invertLabelClasses: invertLabel ? [...invertLabel.classList] : [],
                renderBtn: renderBtn ? rectOf(renderBtn) : null,
                maskActionBtns: maskActionBtns.map((b) => ({
                    label: b.textContent?.trim(),
                    rect: rectOf(b),
                })),
                takesLabelClasses: takesLabel ? [...takesLabel.classList] : [],
            };
        }"""
    )
    assert metrics["invertInput"] is not None, "Missing Invert spatial mask checkbox"
    assert metrics["invertLabel"] is not None, "Missing Invert spatial mask label"
    assert metrics["renderBtn"] is not None, "Missing Render patch button"
    assert "h3c-checkbox-target" in metrics["invertLabelClasses"], metrics["invertLabelClasses"]
    assert "h3c-checkbox-target" not in metrics["takesLabelClasses"], (
        f"takesField should not receive .h3c-checkbox-target: {metrics['takesLabelClasses']}"
    )

    for name in ("invertInput", "invertLabel"):
        r = metrics[name]
        assert r["width"] >= MIN_TARGET_PX - 0.1 and r["height"] >= MIN_TARGET_PX - 0.1, (
            f"PatchInspector {name} below 24x24px: {r}"
        )

    for btn in metrics["maskActionBtns"]:
        gap = rect_gap(metrics["invertInput"], btn["rect"])
        assert gap >= MIN_GAP_PX - 0.1, (
            f"Invert spatial mask clearance to {btn['label']} is {gap:.2f}px (< {MIN_GAP_PX}px)"
        )

    assert not circles_intersect(metrics["invertInput"], metrics["renderBtn"], diameter=24.0), (
        f"Invert spatial mask 24px spacing circle intersects Render patch: "
        f"invert={metrics['invertInput']} render={metrics['renderBtn']}"
    )

    violations = run_target_size_axe(axe, page, ".h3cp-root")
    assert not violations, f"PatchInspector axe target-size violations: {json.dumps(violations, indent=2)}"

    overflow = check_no_horizontal_overflow(page, ".h3cx-inspector")
    assert not overflow, f"PatchInspector horizontal overflow: {overflow}"

    if SHOT_DIR:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        page.locator(".h3cx-inspector").screenshot(
            path=str(SHOT_DIR / "target-size-patch-inspector.png"), animations="disabled"
        )

    return metrics


def audit_reference_switches(page, axe: Axe) -> dict:
    page.evaluate(
        """async () => {
            const { fillReferenceSwitches } = await import('/web/h3c_reference_switches.mjs');
            document.getElementById('target-size-refs-host')?.remove();
            const host = document.createElement('div');
            host.id = 'target-size-refs-host';
            host.className = 'h3cx-studio';
            host.style.cssText = 'position:fixed;top:24px;right:24px;width:360px;z-index:10050;background:#1a1c22;padding:10px;border:1px solid #343a46;border-radius:8px;';
            const details = document.createElement('details');
            details.open = true;
            host.append(details);
            document.body.append(host);
            const refs = window.editor.host.connected();
            const allRefs = [...refs.images, ...refs.audios];
            fillReferenceSwitches(details, allRefs, [], () => {}, {
                replace: () => {},
                restore: () => {},
                preview: () => {},
            });
        }"""
    )
    page.wait_for_selector('#target-size-refs-host input[aria-label="Enable reference audio1"]', state="visible")
    # Hover the replaced image card so both Replace and Restore .h3cr-card-act controls are visible
    page.locator('#target-size-refs-host .h3cr-card[data-name="image1"]').hover()
    page.wait_for_timeout(150)

    metrics = page.evaluate(
        """() => {
            const box = (el) => {
                const r = el.getBoundingClientRect();
                return {
                    label: el.getAttribute('aria-label') || el.textContent?.trim() || el.tagName,
                    cls: [...el.classList].join('.'),
                    width: Number(r.width.toFixed(2)),
                    height: Number(r.height.toFixed(2)),
                };
            };
            return {
                checkboxes: [...document.querySelectorAll('#target-size-refs-host .h3cr-enable input[type="checkbox"]')].map(box),
                labels: [...document.querySelectorAll('#target-size-refs-host .h3cr-enable')].map(box),
                actions: [...document.querySelectorAll('#target-size-refs-host .h3cr-card-act')].map(box),
            };
        }"""
    )

    cb_labels = {item["label"] for item in metrics["checkboxes"]}
    for required in ("Enable reference audio1", "Enable reference audio2", "Enable reference image1"):
        assert required in cb_labels, f"Missing checkbox {required}; found {cb_labels}"
    assert len(metrics["actions"]) >= 4, f"Expected >= 4 .h3cr-card-act buttons, got {metrics['actions']}"

    for item in metrics["checkboxes"] + metrics["labels"] + metrics["actions"]:
        assert item["width"] >= MIN_TARGET_PX - 0.1 and item["height"] >= MIN_TARGET_PX - 0.1, (
            f"fillReferenceSwitches target below 24x24px: {item}"
        )

    violations = run_target_size_axe(axe, page, "#target-size-refs-host")
    assert not violations, f"fillReferenceSwitches axe target-size violations: {json.dumps(violations, indent=2)}"

    overflow = check_no_horizontal_overflow(page, "#target-size-refs-host")
    assert not overflow, f"fillReferenceSwitches horizontal overflow: {overflow}"

    if SHOT_DIR:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        page.locator("#target-size-refs-host").screenshot(
            path=str(SHOT_DIR / "target-size-reference-switches.png"), animations="disabled"
        )

    page.evaluate("document.getElementById('target-size-refs-host')?.remove()")
    return metrics


def main() -> None:
    exe = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
    if not exe and Path("/usr/bin/google-chrome").is_file():
        exe = "/usr/bin/google-chrome"
    launch_kwargs = {"headless": True, "args": ["--no-sandbox", "--disable-gpu"]}
    if exe:
        launch_kwargs["executable_path"] = exe

    axe = Axe() if Axe is not None else None
    if os.environ.get("H3C_REQUIRE_AXE") == "1" and axe is None:
        raise RuntimeError("axe-playwright-python is required when H3C_REQUIRE_AXE=1")
    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", make_router(FIXTURE))

        page.goto("https://h3c.test/fixture")
        page.wait_for_function("window.ready === true")
        page.evaluate("window.showStudio()")
        page.wait_for_selector(".h3cx-studio", state="visible")

        cam = audit_camera_picker(page, axe)
        patch = audit_patch_inspector(page, axe)
        refs = audit_reference_switches(page, axe)

        assert not errors, f"Uncaught page errors: {errors}"
        browser.close()

    print(
        json.dumps(
            {
                "ok": True,
                "viewport": "1440x900",
                "axe_core": "verified" if axe is not None else "unavailable",
                "camera_picker": cam,
                "patch_inspector": {
                    "invertInput": patch["invertInput"],
                    "invertLabel": patch["invertLabel"],
                    "renderBtn": patch["renderBtn"],
                },
                "reference_switches": refs,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
