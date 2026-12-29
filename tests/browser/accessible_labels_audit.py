"""Playwright + axe-core WCAG 2.2 SC 2.5.3 (Label in Name) audit for Cast, Expanded Timeline, and Reference Pictures.

Verifies zero `label-content-name-mismatch` violations across:
- Cast / Reference Preparation category tabs (#h3cr-1-tab-all, -cast, -locations, -props), prompt-part switches,
  include checkbox, and visual description textarea
- Expanded Timeline clip cards (.h3cet-clip-card) and bridge/clip prompt cells (button.h3cet-prompt-cell),
  plus zero childList mutations during _updatePromptCardTexts()
- Reference Pictures previewable .h3cp-image-chip elements

Set H3C_SCREENSHOT_DIR=/tmp to capture inspection screenshots.
"""
from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).parent))
from expanded_timeline import TINY_MP4, attach_routes as attach_expanded_routes
from studio_fixture import FIXTURE as STUDIO_BASE

ROOT = Path.cwd().resolve()
SHOT_DIR = Path(os.environ["H3C_SCREENSHOT_DIR"]) if os.environ.get("H3C_SCREENSHOT_DIR") else None

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWQAAAABJRU5ErkJggg=="
)

CAST_SETUP = r"""
window.referenceRows = [
  {
    key: 'mara',
    name: 'Mara',
    category: 'cast',
    role: 'character',
    status: 'missing',
    included: true,
    input_fingerprint: 'mara-v1',
    prompt: 'A traveler in a weathered coat, carrying a canvas satchel.',
    clips: ['a1', 'b2'],
    candidates: [],
    existing_images: [],
    prompt_parts: [
      { id: 'layout', label: 'Character sheet layout', where: 'before', text: 'A 16:9 sheet.', default: 'A 16:9 sheet.', enabled: true, edited: false },
      { id: 'style', label: 'Visual style', where: 'after', text: 'Visual style: Painted.', default: 'Visual style: Painted.', enabled: true, edited: false }
    ]
  },
  {
    key: 'field',
    name: 'The field',
    category: 'locations',
    role: 'place',
    status: 'approved',
    included: true,
    input_fingerprint: 'field-v1',
    prompt: 'Sunlit dry grass beneath the overpass. One open view.',
    clips: ['a1', 'b2', 'c3'],
    candidates: [],
    existing_images: [{ file: { type: 'input', filename: 'field.png' } }]
  }
];
host.referenceContext = () => 'fixture';
host.hasStillImageInput = () => true;
host.stillControls = async () => ({ adapter: 'pixels', width: 1024, height: 1024 });
host.openStillGenerator = async () => {};
host.referenceCatalog = async () => window.referenceRows.map(
  (row) => ({ ...row, ...JSON.parse(stored).reference_preparation?.assets.find((a) => a.key === row.key) })
);
host.generateReference = async () => {};
host.generateSelectedReferences = async () => {};
"""

CAST_FIXTURE = STUDIO_BASE.replace(
    "const editor=new TimelineEditor(host);",
    CAST_SETUP + "const editor=new TimelineEditor(host);",
)

CHIP_FIXTURE = r"""<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <style>
    body { margin: 24px; background: #15171b; color: #ddd; font: 14px system-ui, sans-serif; }
    #host { display: flex; gap: 12px; align-items: center; }
  </style>
</head>
<body>
  <main>
    <h1>Reference Pictures</h1>
    <div id="host"></div>
  </main>
  <script type="module">
    import { referenceChip } from '/web/h3c_reference_pictures.mjs';
    const svg = 'data:image/svg+xml;utf8,' + encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" viewBox="0 0 96 96">'
      + '<rect width="96" height="96" fill="#233044"/><circle cx="48" cy="40" r="20" fill="#7da7e8"/>'
      + '</svg>'
    );
    const chip = referenceChip({
      name: 'image1',
      title: 'Hero Front',
      preview: svg,
    });
    document.getElementById('host').append(chip);
    window.ready = true;
  </script>
</body>
</html>
"""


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
            if "mp4" in request.request.url:
                return request.fulfill(body=TINY_MP4, content_type="video/mp4")
            return request.fulfill(body=PNG_1X1, content_type="image/png")
        target = (ROOT / path.lstrip("/")).resolve()
        if ROOT in target.parents and target.is_file():
            ctype = "text/javascript" if target.suffix in (".js", ".mjs") else "text/plain"
            return request.fulfill(body=target.read_text(encoding="utf-8"), content_type=ctype)
        return request.abort()

    return route


def run_label_in_name_axe(axe: Axe, page, selector: str | None = None) -> list[dict]:
    options = {"runOnly": {"type": "rule", "values": ["label-content-name-mismatch"]}}
    results = axe.run(page, context=selector, options=options)
    return results.response.get("violations", [])


def main() -> None:
    axe = Axe()
    executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or "/usr/bin/google-chrome"
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=executable,
            headless=True,
            args=["--no-sandbox", "--disable-gpu"],
        )

        # 1. Cast / Reference Preparation audit
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", make_router(CAST_FIXTURE))
        page.goto("https://h3c.test/fixture")
        page.wait_for_function("window.ready === true")
        page.evaluate("showStudio()")
        page.get_by_role("tab", name="References", exact=True).click()
        page.wait_for_function("editor.cast.preparation.rows.length === 2")

        panel = page.locator(".h3cr-preparation")
        # Open the "Also sent with this prompt" details so prompt-part switches are visible and audited.
        panel.locator("details.h3cr-parts > summary").click()

        # Verify category tabs: accessible name matches visible label, badge aria-hidden, count in aria-description.
        for tab_id, expected_name, expected_desc in [
            ("#h3cr-1-tab-all", "All", "2 references"),
            ("#h3cr-1-tab-cast", "Characters", "1 reference"),
            ("#h3cr-1-tab-locations", "Locations", "1 reference"),
            ("#h3cr-1-tab-props", "Objects", "0 references"),
        ]:
            tab = panel.locator(tab_id)
            assert tab.count() == 1, f"missing {tab_id}"
            assert tab.get_attribute("aria-label") is None, f"{tab_id} should not set manual aria-label"
            assert tab.get_attribute("aria-description") == expected_desc, (
                f"{tab_id} aria-description={tab.get_attribute('aria-description')!r}"
            )
            assert tab.locator(".h3cr-tab-count").get_attribute("aria-hidden") == "true"
            assert panel.get_by_role("tab", name=expected_name, exact=True).count() == 1

        # Verify include checkbox, prompt textarea, and prompt-part switches
        include_cb = panel.get_by_role("checkbox", name="Include in batch", exact=True)
        assert include_cb.count() == 1
        assert include_cb.get_attribute("aria-label") is None
        assert include_cb.get_attribute("aria-description") == "Include Mara in batch"

        prompt_ta = panel.get_by_role("textbox", name="Visual description", exact=True)
        assert prompt_ta.count() == 1
        assert prompt_ta.get_attribute("aria-label") is None
        assert prompt_ta.get_attribute("aria-description") == "Mara image prompt"

        style_sw = panel.get_by_role("switch", name="Visual style (after the description)", exact=True)
        assert style_sw.count() == 1
        assert style_sw.get_attribute("aria-label") is None
        assert style_sw.get_attribute("aria-description") == "Send visual style with Mara"

        cast_violations = run_label_in_name_axe(axe, page, ".h3cr-preparation")
        assert not cast_violations, f"Cast label-content-name-mismatch violations: {json.dumps(cast_violations, indent=2)}"
        if SHOT_DIR:
            SHOT_DIR.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOT_DIR / "a11y_cast_reference_prep.png"))
        assert not errors, f"Cast page errors: {errors}"
        page.close()

        # 2. Expanded Timeline audit
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        attach_expanded_routes(page)
        page.goto("https://h3c.test/fixture")
        page.wait_for_function("window.ready === true")
        page.evaluate("window.mountStudio()")
        page.locator("button.h3cx-expand-track").click()
        page.wait_for_selector(".h3cet-clip-card")
        page.wait_for_selector("button.h3cet-prompt-cell")

        et_checks = page.evaluate("""() => {
          const cards = [...document.querySelectorAll('.h3cet-clip-card')];
          const selectBtns = [...document.querySelectorAll('.h3cet-clip-card > button.h3cet-clip-select')];
          const cells = [...document.querySelectorAll('button.h3cet-prompt-cell')];
          return {
            cardCount: cards.length,
            selectBtnCount: selectBtns.length,
            cellCount: cells.length,
            cardsAreGroups: cards.every((el) => el.getAttribute('role') === 'group'),
            cellsHaveManualAriaLabel: cells.some((el) => el.hasAttribute('aria-label')),
            selectBtnLabels: selectBtns.map((el) => el.getAttribute('aria-label')),
            cellDescs: cells.map((el) => el.getAttribute('aria-description')),
          };
        }""")
        assert et_checks["cardCount"] >= 5, et_checks
        assert et_checks["selectBtnCount"] == et_checks["cardCount"], et_checks
        assert et_checks["cellCount"] >= 5, et_checks
        assert et_checks["cardsAreGroups"], et_checks
        assert not et_checks["cellsHaveManualAriaLabel"], et_checks
        assert all(lbl and lbl.startswith("Select Clip ") for lbl in et_checks["selectBtnLabels"]), et_checks
        assert all(d and d.startswith("Edit ") for d in et_checks["cellDescs"]), et_checks

        # Verify zero childList mutations during _updatePromptCardTexts()
        child_mutations = page.evaluate("""() => {
          const grid = document.querySelector('.h3cet-prompt-grid');
          let count = 0;
          const obs = new MutationObserver((records) => {
            for (const r of records) {
              if (r.type === 'childList') count += r.addedNodes.length + r.removedNodes.length;
            }
          });
          obs.observe(grid, { childList: true, subtree: true });
          window.studio?.expanded?._updatePromptCardTexts?.();
          window.editor?.select?.(1);
          window.studio?.expanded?._updatePromptCardTexts?.();
          obs.disconnect();
          return count;
        }""")
        assert child_mutations == 0, f"Expected 0 childList mutations in _updatePromptCardTexts, got {child_mutations}"

        et_violations = run_label_in_name_axe(axe, page, ".h3cet-root")
        assert not et_violations, f"Expanded Timeline label-content-name-mismatch violations: {json.dumps(et_violations, indent=2)}"
        if SHOT_DIR:
            page.screenshot(path=str(SHOT_DIR / "a11y_expanded_timeline.png"))
        assert not errors, f"Expanded Timeline page errors: {errors}"
        page.close()

        # 3. Reference Pictures chip audit
        page = browser.new_page(viewport={"width": 800, "height": 400})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", make_router(CHIP_FIXTURE))
        page.goto("https://h3c.test/fixture")
        page.wait_for_function("window.ready === true")

        chip = page.locator(".h3cp-image-chip.is-previewable")
        assert chip.count() == 1
        assert chip.get_attribute("aria-label") is None
        assert chip.get_attribute("aria-description") == "Preview image in lightbox"
        assert page.get_by_role("button", name="@image1 Hero Front", exact=True).count() == 1

        chip_violations = run_label_in_name_axe(axe, page)
        assert not chip_violations, f"Reference Pictures label-content-name-mismatch violations: {json.dumps(chip_violations, indent=2)}"
        if SHOT_DIR:
            page.screenshot(path=str(SHOT_DIR / "a11y_reference_chip.png"))
        assert not errors, f"Reference Pictures page errors: {errors}"
        page.close()

        browser.close()

    print(json.dumps({
        "cast_label_in_name_violations": 0,
        "expanded_timeline_label_in_name_violations": 0,
        "expanded_timeline_prompt_childList_mutations": 0,
        "reference_chip_label_in_name_violations": 0,
        "status": "pass",
    }))


if __name__ == "__main__":
    main()
