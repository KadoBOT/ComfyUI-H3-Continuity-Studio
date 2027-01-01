"""Bundled LiteGraph workflow vs H3C ComfyUI V3 node schema guardrails.

Runs in two tiers:
- Pure-stdlib AST & static verification (runs anywhere, including CI without ComfyUI/torch).
- Live runtime `define_schema()` cross-check (runs automatically under ComfyUI's Python / `node tests/run.mjs`
  when `comfy_api` and `h3_continuity` dependencies are installed; skipped when `H3_GUARDRAIL_AST_ONLY=1`).
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.ast_node_schemas import (  # noqa: E402
    CONTROL_AFTER_GENERATE_OPTIONS,
    EXTENSION_PATH,
    EXTERNAL_NATIVE_INPUTS,
    EXTERNAL_NATIVE_WIDGETS,
    H3C_DIR,
    SEED_WIDGET_NAMES,
    WIDGET_INPUT_KINDS,
    WidgetSpec,
    _AstModuleCache,
    _discover_extension_node_sources,
    discover_ast_node_schemas,
    discover_ast_widget_schemas,
)

EXAMPLES_DIR = ROOT / "examples"
REFERENCE_WORKFLOW_NAME = "h3c_reference_all_nodes_studio.json"
MODEL_LOADER_NODE_TYPES = ("UNETLoader", "CLIPLoader", "VAELoader", "LoraLoaderModelOnly")


def discover_ast_schemas() -> dict[str, list[WidgetSpec]]:
    return discover_ast_widget_schemas()


def discover_runtime_schemas() -> dict[str, list[WidgetSpec]] | None:
    """Inspect live ComfyUI V3 `define_schema()` objects when ComfyUI deps are installed."""
    if os.environ.get("H3_GUARDRAIL_AST_ONLY") == "1":
        return None
    try:
        from comfy_api.latest import io
        from h3_continuity.extension import H3ContinuityExtension
    except ImportError:
        return None

    kind_map = {
        io.String.Input: "String",
        io.Int.Input: "Int",
        io.Float.Input: "Float",
        io.Boolean.Input: "Boolean",
        io.Combo.Input: "Combo",
    }

    schemas: dict[str, list[WidgetSpec]] = {}
    for cls in asyncio.run(H3ContinuityExtension().get_node_list()):
        schema = cls.define_schema()
        widgets: list[WidgetSpec] = []
        for inp in schema.inputs or []:
            kind = next((k for t, k in kind_map.items() if isinstance(inp, t)), None)
            if kind is None or getattr(inp, "force_input", False):
                continue
            name = getattr(inp, "id", None) or getattr(inp, "name", "")
            opts = getattr(inp, "options", None) if kind == "Combo" else None
            options = tuple(opts) if isinstance(opts, (list, tuple)) and all(isinstance(o, str) for o in opts) else None
            widgets.append(WidgetSpec(name=name, kind=kind, options=options))
            if kind == "Int":
                cag = getattr(inp, "control_after_generate", None)
                if cag is True or (name in SEED_WIDGET_NAMES and cag is not False):
                    widgets.append(
                        WidgetSpec(
                            name="control_after_generate",
                            kind="Combo",
                            options=CONTROL_AFTER_GENERATE_OPTIONS,
                        )
                    )
        schemas[cls.__name__] = widgets
    return schemas


def is_litegraph_workflow(data: Any) -> bool:
    """Identify LiteGraph workflow JSON files structurally rather than hardcoding filenames."""
    return (
        isinstance(data, dict)
        and isinstance(data.get("nodes"), list)
        and isinstance(data.get("links"), list)
    )


def discover_litegraph_workflows() -> list[tuple[Path, dict[str, Any]]]:
    workflows: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(EXAMPLES_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if is_litegraph_workflow(data):
            workflows.append((path, data))
    return workflows


def _value_matches_kind(value: Any, kind: str) -> bool:
    if kind == "String":
        return isinstance(value, str)
    if kind == "Int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "Float":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "Boolean":
        return isinstance(value, bool)
    if kind == "Combo":
        return isinstance(value, str)
    return False


def _strict_equal(a: Any, b: Any) -> bool:
    # Distinguish bool from int (in Python True == 1 and False == 0)
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    return a == b


def validate_workflow_against_schemas(
    workflow_name: str,
    data: dict[str, Any],
    schemas: dict[str, list[WidgetSpec]],
    *,
    allow_bypassed_story: bool = False,
) -> list[str]:
    """Validate one LiteGraph workflow against H3C widget schemas and H3C_Story policy."""
    errors: list[str] = []
    nodes = data.get("nodes", [])
    links = data.get("links", [])
    nodes_by_id = {n["id"]: n for n in nodes if isinstance(n, dict) and "id" in n}

    # Verify links do not dangle after node removals (e.g. removing H3C_Story)
    for link in links:
        if not (isinstance(link, list) and len(link) >= 5):
            errors.append(f"{workflow_name}: malformed link entry {link!r}")
            continue
        lid, src_id, src_slot, dst_id, dst_slot = link[:5]
        if src_id not in nodes_by_id:
            errors.append(f"{workflow_name}: link {lid} references missing source node id={src_id}")
        if dst_id not in nodes_by_id:
            errors.append(f"{workflow_name}: link {lid} references missing target node id={dst_id}")

    for node in nodes:
        if not isinstance(node, dict):
            continue
        nid = node.get("id")
        ntype = str(node.get("type", ""))
        mode = node.get("mode", 0)

        # Deprecated H3C_Story policy
        if ntype == "H3C_Story":
            if not allow_bypassed_story:
                errors.append(
                    f"{workflow_name} node id={nid} ({ntype}): deprecated H3C_Story must not appear in primary Studio examples"
                )
            elif mode != 4:
                errors.append(
                    f"{workflow_name} node id={nid} ({ntype}): H3C_Story must be bypassed (mode=4), got mode={mode!r}"
                )

        if ntype not in schemas:
            continue

        expected = schemas[ntype]
        raw_wv = node.get("widgets_values")

        if not expected:
            if raw_wv not in (None, []):
                errors.append(
                    f"{workflow_name} node id={nid} ({ntype}): expected 0 widgets_values, got {raw_wv!r}"
                )
            if "widgets_values_named" in node and node["widgets_values_named"] not in (None, {}):
                errors.append(
                    f"{workflow_name} node id={nid} ({ntype}): expected empty widgets_values_named, "
                    f"got {node['widgets_values_named']!r}"
                )
            continue

        if not isinstance(raw_wv, list):
            errors.append(
                f"{workflow_name} node id={nid} ({ntype}): widgets_values must be a list of length {len(expected)}, "
                f"got {type(raw_wv).__name__}"
            )
            continue

        if len(raw_wv) != len(expected):
            errors.append(
                f"{workflow_name} node id={nid} ({ntype}): widgets_values length mismatch: "
                f"got {len(raw_wv)}, expected {len(expected)} ({[s.name for s in expected]})"
            )
        else:
            for idx, (spec, val) in enumerate(zip(expected, raw_wv)):
                if not _value_matches_kind(val, spec.kind):
                    errors.append(
                        f"{workflow_name} node id={nid} ({ntype}) widget[{idx}] ({spec.name}): "
                        f"expected {spec.kind}, got {type(val).__name__} ({val!r})"
                    )
                elif spec.kind == "Combo" and spec.options is not None and val not in spec.options:
                    errors.append(
                        f"{workflow_name} node id={nid} ({ntype}) widget[{idx}] ({spec.name}): "
                        f"value {val!r} not in allowed options {list(spec.options)}"
                    )

        if "widgets_values_named" in node:
            wvn = node["widgets_values_named"]
            if not isinstance(wvn, dict):
                errors.append(
                    f"{workflow_name} node id={nid} ({ntype}): widgets_values_named must be a dict, "
                    f"got {type(wvn).__name__}"
                )
            else:
                expected_names = [s.name for s in expected]
                actual_names = list(wvn.keys())
                if actual_names != expected_names:
                    errors.append(
                        f"{workflow_name} node id={nid} ({ntype}): widgets_values_named keys {actual_names} "
                        f"do not match schema order {expected_names}"
                    )
                elif len(raw_wv) == len(expected):
                    for idx, (spec, val) in enumerate(zip(expected, raw_wv)):
                        named_val = wvn[spec.name]
                        if not _strict_equal(named_val, val):
                            errors.append(
                                f"{workflow_name} node id={nid} ({ntype}) widget[{idx}] ({spec.name}): "
                                f"widgets_values_named[{spec.name!r}]={named_val!r} != widgets_values[{idx}]={val!r}"
                            )

    return errors


def find_backslash_model_loader_paths(workflow_name: str, data: dict[str, Any]) -> list[str]:
    """Return errors for any backslash inside model-loader widget values (ignoring prompt strings)."""
    errors: list[str] = []
    for node in data.get("nodes", []):
        if not isinstance(node, dict):
            continue
        ntype = str(node.get("type", ""))
        if ntype not in MODEL_LOADER_NODE_TYPES:
            continue
        nid = node.get("id")
        raw_wv = node.get("widgets_values")
        if isinstance(raw_wv, list):
            for idx, val in enumerate(raw_wv):
                if isinstance(val, str) and "\\" in val:
                    errors.append(
                        f"{workflow_name} node id={nid} ({ntype}) widgets_values[{idx}] contains backslash: {val!r}"
                    )
        wvn = node.get("widgets_values_named")
        if isinstance(wvn, dict):
            for key, val in wvn.items():
                if isinstance(val, str) and "\\" in val:
                    errors.append(
                        f"{workflow_name} node id={nid} ({ntype}) widgets_values_named[{key!r}] contains backslash: {val!r}"
                    )
    return errors


class WorkflowSchemaGuardrailTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ast_schemas = discover_ast_schemas()
        cls.workflows = discover_litegraph_workflows()

    def test_ast_discovers_all_29_extension_nodes(self) -> None:
        self.assertEqual(len(self.ast_schemas), 29)
        self.assertEqual(
            [w.name for w in self.ast_schemas["H3C_MiniMaxH3ImageStill"]],
            [
                "diffusion_model",
                "text_encoder",
                "vae",
                "prompt",
                "instruction",
                "seed",
                "control_after_generate",
                "width",
                "height",
                "megapixels",
                "prompt_enhancer",
            ],
        )
        self.assertEqual(
            [w.name for w in self.ast_schemas["H3C_PH3ImageStill"]],
            [
                "diffusion_model",
                "text_encoder",
                "vae",
                "prompt",
                "instruction",
                "seed",
                "control_after_generate",
                "width",
                "height",
                "prompt_upsampler",
                "studio_resolution",
            ],
        )

    def test_runtime_schemas_match_ast_extractor(self) -> None:
        runtime_schemas = discover_runtime_schemas()
        if runtime_schemas is None:
            self.skipTest("ComfyUI runtime schema dependencies not installed or H3_GUARDRAIL_AST_ONLY=1")

        self.assertEqual(set(runtime_schemas.keys()), set(self.ast_schemas.keys()))
        for node_type, ast_widgets in sorted(self.ast_schemas.items()):
            with self.subTest(node_type=node_type):
                rt_widgets = runtime_schemas[node_type]
                self.assertEqual(
                    [(w.name, w.kind) for w in rt_widgets],
                    [(w.name, w.kind) for w in ast_widgets],
                    f"AST schema extractor drifted from runtime {node_type}.define_schema()",
                )
                for rt_w, ast_w in zip(rt_widgets, ast_widgets):
                    if ast_w.options is not None and rt_w.options is not None:
                        self.assertEqual(
                            rt_w.options,
                            ast_w.options,
                            f"Static combo options drifted on {node_type}.{ast_w.name}",
                        )

    def test_litegraph_discovery_excludes_non_workflow_json_by_structure(self) -> None:
        top_level_json = sorted(EXAMPLES_DIR.glob("*.json"))
        for path in top_level_json:
            with self.subTest(example=path.name):
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertIsInstance(
                    data.get("nodes"),
                    list,
                    f"Top-level examples/{path.name} must be a LiteGraph workflow with a 'nodes' list "
                    "(move non-workflow project JSON files into examples/projects/)",
                )
        names = [path.name for path, _ in self.workflows]
        self.assertEqual(len(names), 16, f"Expected 16 LiteGraph workflows in examples/, found: {names}")
        self.assertEqual(len(top_level_json), 16, f"Expected all 16 top-level examples/*.json to be workflows")
        self.assertIn("h3c_first_sequence_starter.json", names)
        self.assertIn("default_workflow_v3.1.0_rc1_continuity.json", names)
        self.assertNotIn("memory_demo.json", names)
        self.assertNotIn("whisper-source30.json", names)
        self.assertTrue((EXAMPLES_DIR / "projects" / "memory_demo.json").is_file())
        self.assertTrue((EXAMPLES_DIR / "projects" / "whisper-source30.json").is_file())

    def test_v3_0_3_positional_widget_prefixes_preserved_on_existing_nodes(self) -> None:
        """v3.0.3 saved workflows index widgets_values positionally; new v3.1 widgets must be appended."""
        v3_0_3_prefixes = {
            "H3C_ContextAVDecode": [
                "audio_normalize",
                "halo_ticks",
                "core_ticks",
                "video_output",
                "vae_calibrator_strength",
            ],
            "H3C_ExportContinuousLatent": [
                "name",
                "crf",
                "codec",
                "audio_normalize",
                "first_segment",
                "last_segment",
                "output_suffix",
                "audio_core_ticks",
                "audio_halo_ticks",
                "loop_trim",
                "container",
                "audio_format",
                "vae_calibrator_strength",
            ],
            "H3C_ContinuationModel": [
                "seam_lora_strength",
                "seam_lora_scoped",
            ],
            "H3C_ContextWindows": [
                "context_length",
                "context_overlap",
                "fuse_method",
                "freenoise",
                "split_conds_to_windows",
                "min_frames",
            ],
        }
        for node_type, expected_prefix in v3_0_3_prefixes.items():
            with self.subTest(node_type=node_type):
                actual_names = [w.name for w in self.ast_schemas[node_type]]
                self.assertEqual(
                    actual_names[: len(expected_prefix)],
                    expected_prefix,
                    f"{node_type} shifted v3.0.3 positional widgets_values prefix: got {actual_names}",
                )

    def test_model_loader_widgets_use_forward_slashes(self) -> None:
        for path, data in self.workflows:
            with self.subTest(workflow=path.name):
                errors = find_backslash_model_loader_paths(path.name, data)
                self.assertEqual(
                    errors,
                    [],
                    f"Windows backslash model path detected in examples/{path.name}:\n  - " + "\n  - ".join(errors),
                )

        # Negative check: loader widget with backslash fails, while H3C_Timeline prompt text is ignored
        starter_data = next(data for path, data in self.workflows if path.name == "h3c_first_sequence_starter.json")
        bad_loader = copy.deepcopy(starter_data)
        unet = next(n for n in bad_loader["nodes"] if n["type"] == "UNETLoader")
        unet["widgets_values"][0] = r"minimax-h3\model.safetensors"
        bad_errors = find_backslash_model_loader_paths("h3c_first_sequence_starter.json", bad_loader)
        self.assertTrue(
            any("UNETLoader" in err and "widgets_values[0]" in err for err in bad_errors),
            f"Expected backslash error on UNETLoader, got: {bad_errors}",
        )

        prompt_with_backslash = copy.deepcopy(starter_data)
        tl = next(n for n in prompt_with_backslash["nodes"] if n["type"] == "H3C_Timeline")
        tl["widgets_values"][6] = r'{"version":1,"boxes":[{"prompt":"line1\nline2"}]}'
        self.assertEqual(
            find_backslash_model_loader_paths("h3c_first_sequence_starter.json", prompt_with_backslash),
            [],
            "Free-text prompt strings on H3C_Timeline must not trigger loader backslash check",
        )

    def test_all_bundled_litegraph_workflows_match_h3c_schemas(self) -> None:
        for path, data in self.workflows:
            with self.subTest(workflow=path.name):
                errors = validate_workflow_against_schemas(
                    path.name,
                    data,
                    self.ast_schemas,
                    allow_bypassed_story=(path.name == REFERENCE_WORKFLOW_NAME),
                )
                self.assertEqual(
                    errors,
                    [],
                    f"Schema/workflow drift detected in examples/{path.name}:\n  - " + "\n  - ".join(errors),
                )

    def test_validator_detects_dropped_and_shifted_widgets(self) -> None:
        ref_data = next(data for path, data in self.workflows if path.name == REFERENCE_WORKFLOW_NAME)

        # Case 1: Dropping control_after_generate on node id=18 (H3C_MiniMaxH3ImageStill)
        dropped = copy.deepcopy(ref_data)
        node18 = next(n for n in dropped["nodes"] if n["id"] == 18)
        del node18["widgets_values"][6]
        drop_errors = validate_workflow_against_schemas(
            REFERENCE_WORKFLOW_NAME, dropped, self.ast_schemas, allow_bypassed_story=True
        )
        self.assertTrue(
            any("id=18" in err and "length mismatch" in err for err in drop_errors),
            f"Expected length mismatch error for node 18, got: {drop_errors}",
        )

        # Case 2: Shifting a string into numeric height widget on node id=26 (H3C_PH3ImageStill)
        shifted = copy.deepcopy(ref_data)
        node26 = next(n for n in shifted["nodes"] if n["id"] == 26)
        node26["widgets_values"][8] = "p-h3-image_prompt_upsampler_int8_convrot.safetensors"
        shift_errors = validate_workflow_against_schemas(
            REFERENCE_WORKFLOW_NAME, shifted, self.ast_schemas, allow_bypassed_story=True
        )
        self.assertTrue(
            any("id=26" in err and "widget[8]" in err and "height" in err for err in shift_errors),
            f"Expected type error at widget[8] (height) for node 26, got: {shift_errors}",
        )


if __name__ == "__main__":
    unittest.main()
