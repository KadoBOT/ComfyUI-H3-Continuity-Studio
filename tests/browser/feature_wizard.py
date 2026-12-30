"""Headless Playwright E2E test for the GitHub Pages Feature Wizard (/ComfyUI-H3-Continuity-Studio/wizard/)."""

from __future__ import annotations

import functools
import http.server
import json
import os
import posixpath
import socketserver
import threading
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
SITE_DIR = ROOT / ".tmp" / "site"
CATALOG_PATH = ROOT / "guide" / "assets" / "wizard" / "catalog.json"
SUBPATH = "/ComfyUI-H3-Continuity-Studio"


class SubpathHandler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".js": "application/javascript; charset=utf-8",
        ".mjs": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml",
    }

    def translate_path(self, path: str) -> str:
        parsed = urlparse(path)
        req_path = unquote(parsed.path)
        if req_path == SUBPATH:
            req_path = "/"
        elif req_path.startswith(SUBPATH + "/"):
            req_path = req_path[len(SUBPATH):]
        else:
            return str(SITE_DIR / "__not_under_subpath__")

        parts = [p for p in posixpath.normpath(req_path).split("/") if p and p not in (".", "..")]
        target = SITE_DIR.joinpath(*parts) if parts else SITE_DIR
        return str(target)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass


class ReusableTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _assert_no_overflow(page, label: str) -> None:
    dims = page.evaluate("""() => {
      const doc = { sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth };
      const root = document.querySelector('#h3-wizard-root');
      if (!root) return { ...doc, rootMissing: true, clipped: [] };
      const rootRect = root.getBoundingClientRect();
      const rootEdge = rootRect.right - (root.offsetWidth - root.clientWidth) / 2;
      const clipped = [];
      for (const el of root.querySelectorAll('*')) {
        if (el.parentElement?.closest('.h3w-table-wrap, .h3w-pre')) continue;
        const style = getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden') continue;
        const rects = el.getClientRects();
        if (!rects.length) continue;
        const rect = el.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0) continue;
        if (rect.right > rootEdge + 1) {
          clipped.push({
            tag: el.tagName.toLowerCase(),
            cls: typeof el.className === 'string' ? el.className : '',
            overflowPx: Math.round((rect.right - rootEdge) * 10) / 10,
            text: (el.textContent || '').trim().slice(0, 60),
          });
        }
      }
      return {
        ...doc,
        rootSw: root.scrollWidth,
        rootCw: root.clientWidth,
        clipped: clipped.slice(0, 10),
      };
    }""")
    assert dims["sw"] <= dims["cw"], f"Horizontal overflow at {label}: scrollWidth={dims['sw']} > clientWidth={dims['cw']}"
    assert not dims.get("rootMissing"), f"Missing #h3-wizard-root at {label}"
    assert dims["rootSw"] <= dims["rootCw"], (
        f"#h3-wizard-root horizontal overflow at {label}: rootScrollW={dims['rootSw']} > rootClientW={dims['rootCw']}"
    )
    assert not dims["clipped"], f"Clipped descendants inside #h3-wizard-root at {label}: {dims['clipped']}"


_CONTRAST_JS = """(els) => {
  function parseRgba(str) {
    const m = str.match(/rgba?\\((\\d+(?:\\.\\d+)?),\\s*(\\d+(?:\\.\\d+)?),\\s*(\\d+(?:\\.\\d+)?)(?:,\\s*(\\d+(?:\\.\\d+)?))?\\)/);
    if (!m) return [0, 0, 0, 0];
    return [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])];
  }
  function composite(fg, bg) {
    const a = fg[3];
    return [
      fg[0] * a + bg[0] * (1 - a),
      fg[1] * a + bg[1] * (1 - a),
      fg[2] * a + bg[2] * (1 - a),
      1,
    ];
  }
  function effectiveBg(el) {
    const layers = [];
    let cur = el;
    while (cur && cur.nodeType === 1) {
      const bg = parseRgba(getComputedStyle(cur).backgroundColor);
      if (bg[3] > 0) layers.push(bg);
      if (bg[3] >= 1) break;
      cur = cur.parentElement;
    }
    let acc = [255, 255, 255, 1];
    for (let i = layers.length - 1; i >= 0; i--) {
      acc = composite(layers[i], acc);
    }
    return acc;
  }
  function relLum(rgb) {
    const ch = rgb.slice(0, 3).map((v) => {
      const s = v / 255;
      return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2];
  }
  function contrastRatio(fg, bg) {
    const l1 = relLum(fg);
    const l2 = relLum(bg);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  }
  return els.map((el) => {
    const fg = parseRgba(getComputedStyle(el).color);
    const bg = effectiveBg(el);
    const effFg = fg[3] < 1 ? composite(fg, bg) : fg;
    return {
      text: (el.textContent || '').trim(),
      cls: el.className,
      ratio: Number(contrastRatio(effFg, bg).toFixed(2)),
    };
  });
}"""


def _assert_badges_contrast(page, label: str, min_ratio: float = 4.5) -> None:
    results = page.locator("#h3-wizard-root .h3w-badge--accent, #h3-wizard-root .h3w-badge--ok").evaluate_all(_CONTRAST_JS)
    assert results, f"Expected at least one accent/ok badge at {label}"
    low = [r for r in results if r["ratio"] < min_ratio]
    assert not low, f"Low badge contrast at {label} (< {min_ratio}:1): {low}"


def _assert_primary_hover_contrast(page, label: str, min_ratio: float = 4.5) -> None:
    btn = page.locator("#h3-wizard-root .h3w-btn--primary:not(:disabled)").first
    btn.hover()
    res = btn.evaluate(f"el => ({_CONTRAST_JS})([el])[0]")
    assert res["ratio"] >= min_ratio, f"Low primary button hover contrast at {label}: {res}"


def _assert_links_contrast(page, label: str, min_ratio: float = 4.5, expected_min: int = 1) -> None:
    results = page.locator("#h3-wizard-root a:not(.h3w-btn):visible").evaluate_all(_CONTRAST_JS)
    assert len(results) >= expected_min, (
        f"Expected at least {expected_min} visible non-button links at {label}, got {len(results)}"
    )
    low = [r for r in results if r["ratio"] < min_ratio]
    assert not low, f"Low link contrast at {label} (< {min_ratio}:1): {low}"


def _find_axe_source() -> Path | None:
    candidates: list[Path] = []
    if os.environ.get("AXE_CORE_PATH"):
        candidates.append(Path(os.environ["AXE_CORE_PATH"]))
    try:
        import axe_playwright_python  # type: ignore
        candidates.append(Path(axe_playwright_python.__file__).parent / "axe.min.js")
    except ImportError:
        pass
    candidates.extend([
        ROOT / "node_modules" / "axe-core" / "axe.min.js",
        Path("/tmp/axe-core-test/node_modules/axe-core/axe.min.js"),
    ])
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _run_axe_contrast(page, axe_source: Path | None, selector: str = "#h3-wizard-root") -> list[dict]:
    if axe_source is None:
        return []
    has_axe = page.evaluate("() => Boolean(window.axe)")
    if not has_axe:
        page.add_script_tag(content=axe_source.read_text(encoding="utf-8"))
    return page.evaluate(
        """async (sel) => {
          const res = await window.axe.run(
            { include: [[sel]] },
            { runOnly: { type: 'rule', values: ['color-contrast'] } }
          );
          return res.violations.map(v => ({
            id: v.id,
            impact: v.impact,
            nodes: v.nodes.map(n => ({
              target: n.target,
              html: n.html.slice(0, 180),
              summary: n.failureSummary,
            })),
          }));
        }""",
        selector,
    )


def _assert_axe_contrast(page, axe_source: Path | None, label: str, selector: str = "#h3-wizard-root") -> None:
    violations = _run_axe_contrast(page, axe_source, selector=selector)
    assert not violations, f"axe-core color-contrast violations at {label}: {json.dumps(violations, indent=2)}"


def _assert_scrollable_regions_focusable(page, selector: str, expected_min: int, label: str) -> None:
    regions = page.locator(selector).evaluate_all(
        """els => els.map(el => ({
          tag: el.tagName.toLowerCase(),
          tabindex: el.getAttribute('tabindex'),
          role: el.getAttribute('role'),
          ariaLabel: el.getAttribute('aria-label') || '',
        }))"""
    )
    assert len(regions) >= expected_min, f"Expected >= {expected_min} scrollable regions ({selector}) at {label}, got {len(regions)}"
    for reg in regions:
        assert reg["tabindex"] == "0", f"Missing tabindex='0' on {selector} at {label}: {reg}"
        assert reg["role"] == "region", f"Missing role='region' on {selector} at {label}: {reg}"
        assert reg["ariaLabel"].strip(), f"Missing aria-label on {selector} at {label}: {reg}"


def _active_element_info(page) -> dict:
    return page.evaluate(
        """() => {
          const el = document.activeElement;
          const root = document.getElementById('h3-wizard-root');
          return {
            tag: el ? el.tagName.toLowerCase() : '',
            id: el ? el.id : '',
            inWizard: Boolean(el && root && root.contains(el)),
            step: el ? el.getAttribute('data-step') : null,
            goalId: el ? el.getAttribute('data-goal-id') : null,
            ifaceId: el ? el.getAttribute('data-iface-id') : null,
            addonId: el ? el.getAttribute('data-addon-id') : null,
            stage: el ? el.getAttribute('data-stage') : null,
            nodeId: el ? el.getAttribute('data-node-id') : null,
            scenarioId: el ? el.getAttribute('data-scenario-id') : null,
            clientId: el ? el.getAttribute('data-client-id') : null,
            access: el ? el.getAttribute('data-access') : null,
            cat: el ? el.getAttribute('data-cat') : null,
            toolName: el ? el.getAttribute('data-tool-name') : null,
            ariaCurrent: el ? el.getAttribute('aria-current') : null,
          };
        }"""
    )


def _verify_all_wizard_links(base_url: str, urls: set[str]) -> None:
    wizard_base = f"{base_url}{SUBPATH}/wizard/"
    checked = 0
    for href in sorted(urls):
        resolved = urljoin(wizard_base, href)
        parsed = urlparse(resolved)
        if parsed.netloc != urlparse(base_url).netloc:
            continue
        clean_url = parsed._replace(fragment="").geturl()
        req = urllib.request.Request(clean_url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                assert resp.status == 200, f"Expected 200 for {clean_url}, got {resp.status}"
                html = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raise AssertionError(f"Broken guide link {href!r} -> {clean_url} (HTTP {exc.code})") from exc
        if parsed.fragment:
            assert (
                f'id="{parsed.fragment}"' in html or f"id='{parsed.fragment}'" in html
            ), f"Missing anchor #{parsed.fragment} in {clean_url}"
        checked += 1
    assert checked >= 25, f"Expected at least 25 resolved guide links, checked {checked}"


def _find_chromium_executable(p) -> str | None:
    env_exec = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
    if env_exec and Path(env_exec).is_file():
        return env_exec
    default_exec = Path(p.chromium.executable_path)
    if default_exec.is_file():
        return None
    chrome = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
    if chrome.is_file():
        return str(chrome)
    ms_pw = Path.home() / "AppData" / "Local" / "ms-playwright"
    if ms_pw.is_dir():
        for pattern in ("chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe", "chromium-*/chrome-win64/chrome.exe"):
            matches = sorted(ms_pw.glob(pattern), reverse=True)
            if matches:
                return str(matches[0])
    return None


def run_tests() -> None:
    assert (SITE_DIR / "wizard" / "index.html").is_file(), (
        "Built .tmp/site/wizard/index.html missing; run `mkdocs build --strict --site-dir .tmp/site` first."
    )
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))

    handler = functools.partial(SubpathHandler, directory=str(SITE_DIR))
    server = ReusableTCPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    wizard_url = f"{base_url}{SUBPATH}/wizard/"

    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []
    collected_links: set[str] = set()

    try:
        with sync_playwright() as p:
            executable = _find_chromium_executable(p)
            browser = p.chromium.launch(
                **({"executable_path": executable} if executable else {}),
                headless=True,
                args=["--disable-gpu"],
            )
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()

            def on_console(msg):
                if msg.type == "error":
                    console_errors.append(msg.text)

            def on_pageerror(err):
                page_errors.append(str(err))

            def on_response(resp):
                parsed = urlparse(resp.url)
                if parsed.netloc == f"127.0.0.1:{port}" and resp.status >= 400:
                    http_errors.append(f"{resp.status} {resp.url}")

            page.on("console", on_console)
            page.on("pageerror", on_pageerror)
            page.on("response", on_response)

            # 1. Verify home CTA links to Feature Wizard
            page.goto(f"{base_url}{SUBPATH}/", wait_until="networkidle")
            cta = page.locator("a.md-button", has_text="Feature Wizard")
            assert cta.count() >= 1, "Home page missing Feature Wizard CTA button"
            cta.first.click()
            page.wait_for_url(f"**{SUBPATH}/wizard/**")
            page.locator("#h3w-tab-guided").wait_for(state="visible")
            _assert_no_overflow(page, "home -> wizard desktop")

            # 2. Tab 1 — Guided Path: complete every Goal path end-to-end
            for goal in catalog["guided"]["goals"]:
                page.locator('#h3-wizard-root button.h3w-step-btn:has-text("Project goal")').click()
                page.locator(f'button.h3w-choice[data-goal-id="{goal["id"]}"]').click()
                page.locator('button[data-wizard-next="true"]').click()
                page.locator(f'button.h3w-choice[data-iface-id="{goal["recommended_view"]}"]').click()
                page.locator('button[data-wizard-next="true"]').click()
                # Toggle first addon on then verify recipe panel updates
                first_addon = catalog["guided"]["addons"][0]["id"]
                page.locator(f'button.h3w-choice[data-addon-id="{first_addon}"]').click()
                recipe = page.locator('[data-recipe-panel="true"]')
                assert goal["title"] in recipe.inner_text()
                assert "examples/h3c_reference_all_nodes_studio.json" in recipe.inner_text()
                for href in recipe.locator("a[href]").evaluate_all("els => els.map(e => e.getAttribute('href'))"):
                    if href:
                        assert "getting-started/canvas" not in href, f"Unexpected Canvas guide link: {href}"
                        collected_links.add(href)
                # Reset addon before next goal
                page.locator(f'button.h3w-choice[data-addon-id="{first_addon}"]').click()

            assert "canvas" not in page.locator("#h3-wizard-root").inner_text().lower(), "Canvas text rendered in guided tab"

            # Verify cross-tab jump from Guided Recipe node pill -> Tab 2
            page.locator('[data-recipe-panel="true"] button.h3w-pill-btn--accent', has_text="H3C_Timeline").first.click()
            assert page.locator("#h3w-tab-nodes").get_attribute("aria-selected") == "true"
            assert "H3C_Timeline" in page.locator('[data-node-detail="true"]').inner_text()

            # 3. Tab 2 — All Custom Nodes Explorer
            expected_nodes = len(catalog["nodes"])
            expected_continuity = sum(1 for n in catalog["nodes"] if n["stage"] == "continuity")
            node_rows = page.locator('[data-node-list="true"] button.h3w-item-row')
            assert node_rows.count() == expected_nodes, f"Expected {expected_nodes} node rows, got {node_rows.count()}"
            for idx in range(expected_nodes):
                row = node_rows.nth(idx)
                node_id = row.get_attribute("data-node-id")
                row.click()
                detail = page.locator('[data-node-detail="true"]')
                assert node_id in detail.inner_text()
                guide_href = detail.locator("a[href]").first.get_attribute("href")
                if guide_href:
                    collected_links.add(guide_href)

            # Stage filter + search
            page.locator('button.h3w-chip[data-stage="continuity"]').click()
            assert page.locator('[data-node-list="true"] button.h3w-item-row').count() == expected_continuity
            page.locator('button.h3w-chip[data-stage="all"]').click()
            search_nodes = page.locator('input[aria-label="Search custom nodes"]')
            search_nodes.fill("ContinuityProtection")
            assert page.locator('[data-node-list="true"] button.h3w-item-row').count() == 1
            search_nodes.fill("")
            assert page.locator('[data-node-list="true"] button.h3w-item-row').count() == expected_nodes
            assert "canvas" not in page.locator("#h3-wizard-root").inner_text().lower(), "Canvas text rendered in nodes tab"
            _assert_no_overflow(page, "nodes tab desktop")

            # 4. Tab 3 — Views, Joins & Memory Matrix
            page.locator("#h3w-tab-matrix").click()
            assert page.locator("#h3w-tab-matrix").get_attribute("aria-selected") == "true"
            assert "canvas" not in page.locator("#h3-wizard-root").inner_text().lower(), "Canvas text rendered in matrix tab"
            for scen in catalog["matrix"]["scenarios"]:
                page.locator(f'button.h3w-chip[data-scenario-id="{scen["id"]}"]').click()
                assert page.locator("tr.is-highlighted").count() == 3
            for href in page.locator('#h3w-panel-matrix a[href]').evaluate_all("els => els.map(e => e.getAttribute('href'))"):
                if href:
                    assert "getting-started/canvas" not in href, f"Unexpected Canvas guide link: {href}"
                    collected_links.add(href)
            _assert_no_overflow(page, "matrix tab desktop")

            # 5. Tab 4 — MCP & Automation Builder (all tools + client configurator)
            page.locator("#h3w-tab-mcp").click()
            assert page.locator("#h3w-tab-mcp").get_attribute("aria-selected") == "true"
            assert "canvas" not in page.locator("#h3-wizard-root").inner_text().lower(), "Canvas text rendered in mcp tab"
            for client in ("codex", "claude", "antigravity", "cli"):
                page.locator(f'button.h3w-chip[data-client-id="{client}"]').click()
                snippet_text = page.locator('[data-mcp-snippet="true"]').inner_text()
                assert "h3c-mcp" in snippet_text
            page.locator("#h3w-studio-url").fill("https://studio.example.com/comfy")
            assert "https://studio.example.com/comfy" in page.locator('[data-mcp-snippet="true"]').inner_text()

            expected_tools = len(catalog["tools"])
            expected_timeline_tools = sum(1 for t in catalog["tools"] if t["category"] == "timeline")
            tool_rows = page.locator('[data-tool-list="true"] button.h3w-item-row')
            assert tool_rows.count() == expected_tools, f"Expected {expected_tools} MCP tool rows, got {tool_rows.count()}"
            page.locator('button.h3w-chip[data-cat="timeline"]').click()
            assert page.locator('[data-tool-list="true"] button.h3w-item-row').count() == expected_timeline_tools
            page.locator('button.h3w-chip[data-cat="all"]').click()
            tool_search = page.locator('input[aria-label="Filter MCP tools"]')
            tool_search.fill("h3_timeline_edit")
            assert page.locator('[data-tool-list="true"] button[data-tool-name="h3_timeline_edit"]').count() == 1
            page.locator('[data-tool-list="true"] button[data-tool-name="h3_timeline_edit"]').click()
            assert "h3_timeline_edit" in page.locator('[data-tool-detail="true"]').inner_text()
            tool_search.fill("h3_abandon_job")
            assert page.locator('[data-tool-list="true"] button.h3w-item-row').count() == 1
            tool_search.fill("")
            _assert_no_overflow(page, "mcp tab desktop")

            # 6. Keyboard navigation on tablist
            tab_guided = page.locator("#h3w-tab-guided")
            tab_guided.click()
            tab_guided.focus()
            page.keyboard.press("ArrowRight")
            assert page.locator("#h3w-tab-nodes").get_attribute("aria-selected") == "true"
            page.keyboard.press("End")
            assert page.locator("#h3w-tab-mcp").get_attribute("aria-selected") == "true"
            page.keyboard.press("Home")
            assert page.locator("#h3w-tab-guided").get_attribute("aria-selected") == "true"

            # 7. Hash deep-linking
            page.goto(f"{wizard_url}#tab=nodes&node=H3C_ContinuityProtection", wait_until="networkidle")
            assert page.locator("#h3w-tab-nodes").get_attribute("aria-selected") == "true"
            assert "H3C_ContinuityProtection" in page.locator('[data-node-detail="true"]').inner_text()

            page.goto(f"{wizard_url}#tab=mcp&client=antigravity&tool=h3_timeline_edit", wait_until="networkidle")
            assert page.locator("#h3w-tab-mcp").get_attribute("aria-selected") == "true"
            assert page.locator('button.h3w-chip[data-client-id="antigravity"]').get_attribute("aria-pressed") == "true"
            assert "h3_timeline_edit" in page.locator('[data-tool-detail="true"]').inner_text()

            page.goto(f"{wizard_url}#tab=matrix&scenario=locked_music_cut", wait_until="networkidle")
            assert page.locator("#h3w-tab-matrix").get_attribute("aria-selected") == "true"
            assert page.locator('button.h3w-chip[data-scenario-id="locked_music_cut"]').get_attribute("aria-pressed") == "true"

            # 7b. Theme compatibility (MkDocs Material default vs slate) & badge/link/hover contrast
            page.goto(f"{wizard_url}#tab=guided", wait_until="networkidle")
            first_matrix_scen = catalog["matrix"]["scenarios"][0]["id"]
            for scheme in ("default", "slate"):
                page.evaluate(f"document.body.setAttribute('data-md-color-scheme', '{scheme}')")
                page.locator("#h3w-tab-guided").click()
                page.locator('button.h3w-step-btn[data-step="1"]').click()
                _assert_badges_contrast(page, f"guided step 1 ({scheme})")
                _assert_links_contrast(page, f"guided step 1 links ({scheme})")
                _assert_primary_hover_contrast(page, f"guided step 1 ({scheme})")
                page.locator('button.h3w-step-btn[data-step="2"]').click()
                _assert_badges_contrast(page, f"guided step 2 ({scheme})")
                page.locator('button.h3w-step-btn[data-step="3"]').click()
                _assert_badges_contrast(page, f"guided step 3 ({scheme})")
                page.locator("#h3w-tab-nodes").click()
                _assert_badges_contrast(page, f"nodes ({scheme})")
                _assert_primary_hover_contrast(page, f"nodes ({scheme})")
                page.locator("#h3w-tab-matrix").click()
                scen_chip = page.locator(f'button.h3w-chip[data-scenario-id="{first_matrix_scen}"]')
                if scen_chip.get_attribute("aria-pressed") != "true":
                    scen_chip.click()
                assert page.locator("tr.is-highlighted").count() == 3
                _assert_links_contrast(page, f"matrix links ({scheme})", expected_min=15)
                page.locator("#h3w-tab-mcp").click()
                _assert_badges_contrast(page, f"mcp ({scheme})")

            page.evaluate("document.body.setAttribute('data-md-color-scheme', 'default')")
            bg_light = page.locator("#h3-wizard-root").evaluate("el => getComputedStyle(el).backgroundColor")
            page.evaluate("document.body.setAttribute('data-md-color-scheme', 'slate')")
            bg_dark = page.locator("#h3-wizard-root").evaluate("el => getComputedStyle(el).backgroundColor")
            assert bg_light != bg_dark, f"Expected distinct light/dark wizard backgrounds, got {bg_light} == {bg_dark}"

            # 7b-2. Slate-mode axe-core color-contrast audit across all four wizard tabs
            axe_source = _find_axe_source()
            if axe_source is not None:
                page.evaluate("document.body.setAttribute('data-md-color-scheme', 'slate')")
                for tab_id in ("guided", "nodes", "matrix", "mcp"):
                    page.locator(f"#h3w-tab-{tab_id}").click()
                    if tab_id == "matrix":
                        scen_chip = page.locator(f'button.h3w-chip[data-scenario-id="{first_matrix_scen}"]')
                        if scen_chip.get_attribute("aria-pressed") != "true":
                            scen_chip.click()
                        assert page.locator("tr.is-highlighted").count() == 3
                    _assert_axe_contrast(page, axe_source, f"slate {tab_id} tab")

            # 7c. Focusable scrollable regions (.h3w-table-wrap and .h3w-pre)
            page.goto(f"{wizard_url}#tab=nodes&node=H3C_Timeline", wait_until="networkidle")
            _assert_scrollable_regions_focusable(page, "#h3-wizard-root .h3w-table-wrap", 1, "nodes tab")
            page.goto(f"{wizard_url}#tab=matrix", wait_until="networkidle")
            _assert_scrollable_regions_focusable(page, "#h3-wizard-root .h3w-table-wrap", 3, "matrix tab")
            page.goto(f"{wizard_url}#tab=mcp", wait_until="networkidle")
            _assert_scrollable_regions_focusable(page, "#h3-wizard-root pre.h3w-pre", 2, "mcp tab")

            # 7d. Focus preservation across update() re-renders and non-stealing on initial load / hashchange
            page.goto("about:blank")
            page.goto(f"{wizard_url}#tab=guided&step=1", wait_until="networkidle")
            assert not _active_element_info(page)["inWizard"], "Initial load should not steal focus into wizard"
            page.evaluate("window.location.hash = '#tab=matrix'")
            assert not _active_element_info(page)["inWizard"], "External hashchange should not steal focus into wizard"

            page.locator("#h3w-tab-guided").click()
            assert _active_element_info(page)["id"] == "h3w-tab-guided"

            second_goal = catalog["guided"]["goals"][1]["id"]
            page.locator(f'button.h3w-choice[data-goal-id="{second_goal}"]').click()
            assert _active_element_info(page)["goalId"] == second_goal

            page.locator('button.h3w-step-btn[data-step="2"]').click()
            assert _active_element_info(page)["step"] == "2"

            # Next on step 2 disappears on step 3 -> fallback to active step button
            page.locator('button[data-wizard-next="true"]').click()
            info = _active_element_info(page)
            assert info["inWizard"] and info["tag"] != "body" and info["ariaCurrent"] == "step" and info["step"] == "3"

            # Add-on toggle retains focus
            first_addon = catalog["guided"]["addons"][0]["id"]
            page.locator(f'button.h3w-choice[data-addon-id="{first_addon}"]').click()
            assert _active_element_info(page)["addonId"] == first_addon

            # Previous from step 2 -> step 1 disables Previous -> fallback to active step button
            page.locator('button.h3w-step-btn[data-step="2"]').click()
            page.locator('button[data-wizard-prev="true"]').click()
            info = _active_element_info(page)
            assert info["inWizard"] and info["tag"] != "body" and info["ariaCurrent"] == "step" and info["step"] == "1"

            # Compare views & joins jumps to matrix tab and focuses tab button
            page.locator('button[data-compare-views="true"]').click()
            assert _active_element_info(page)["id"] == "h3w-tab-matrix"

            # Matrix scenario chip retains focus, Clear highlight falls back to #h3w-tab-matrix
            first_scen = catalog["matrix"]["scenarios"][0]["id"]
            page.locator(f'button.h3w-chip[data-scenario-id="{first_scen}"]').click()
            assert _active_element_info(page)["scenarioId"] == first_scen
            page.locator('button[data-clear-scenario="true"]').click()
            assert _active_element_info(page)["id"] == "h3w-tab-matrix"

            # Cross-tab jump from Guided node pill -> focuses target node row
            page.locator("#h3w-tab-guided").click()
            page.locator('[data-recipe-panel="true"] button.h3w-pill-btn--accent', has_text="H3C_Timeline").first.click()
            assert _active_element_info(page)["nodeId"] == "H3C_Timeline"

            # Nodes stage chip & row retain focus
            page.locator('button.h3w-chip[data-stage="continuity"]').click()
            assert _active_element_info(page)["stage"] == "continuity"
            page.locator('button.h3w-chip[data-stage="all"]').click()
            assert _active_element_info(page)["stage"] == "all"
            page.locator('[data-node-list="true"] button[data-node-id="H3C_ContinuityProtection"]').click()
            assert _active_element_info(page)["nodeId"] == "H3C_ContinuityProtection"

            # MCP client chip, checkbox, access chip, category chip, and tool row retain focus
            page.locator("#h3w-tab-mcp").click()
            assert _active_element_info(page)["id"] == "h3w-tab-mcp"
            page.locator('button.h3w-chip[data-client-id="claude"]').click()
            assert _active_element_info(page)["clientId"] == "claude"
            page.locator("#h3w-use-token").click()
            assert _active_element_info(page)["id"] == "h3w-use-token"
            page.locator('button.h3w-chip[data-access="ro"]').click()
            assert _active_element_info(page)["access"] == "ro"
            page.locator('button.h3w-chip[data-access="all"]').click()
            assert _active_element_info(page)["access"] == "all"
            page.locator('button.h3w-chip[data-cat="timeline"]').click()
            assert _active_element_info(page)["cat"] == "timeline"
            page.locator('[data-tool-list="true"] button[data-tool-name="h3_timeline_edit"]').click()
            assert _active_element_info(page)["toolName"] == "h3_timeline_edit"

            # 8. Mobile responsiveness (390x844, 360x740, and 320x640 WCAG 1.4.10 reflow) across all 4 tabs
            for vw, vh in ((390, 844), (360, 740), (320, 640)):
                page.set_viewport_size({"width": vw, "height": vh})
                for tab_id in ("guided", "nodes", "matrix", "mcp"):
                    page.goto(f"{wizard_url}#tab={tab_id}", wait_until="networkidle")
                    _assert_no_overflow(page, f"mobile {vw}x{vh} tab={tab_id}")

            browser.close()

        # 9. Verify all generated guide/ links resolve to 200 OK in .tmp/site
        assert all("getting-started/canvas" not in link for link in collected_links), (
            f"Unexpected Canvas link in collected_links: {collected_links}"
        )
        _verify_all_wizard_links(base_url, collected_links)

        assert not console_errors, f"Console errors observed: {console_errors}"
        assert not page_errors, f"Page errors observed: {page_errors}"
        assert not http_errors, f"HTTP >=400 responses observed: {http_errors}"
        axe_status = f"slate axe-core 4-tab audit ({axe_source})" if axe_source is not None else "axe-core not installed (skipped)"
        print(
            f"PASS: feature_wizard.py verified {expected_nodes} nodes, {expected_tools} MCP tools, all {len(catalog['guided']['goals'])} goals, "
            f"hash deep links, desktop+mobile zero overflow, {axe_status}, and {len(collected_links)} guide links."
        )
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    run_tests()
