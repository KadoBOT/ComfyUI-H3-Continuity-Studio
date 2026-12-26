import ast
import asyncio
import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOW_PATH = ROOT / "examples" / "h3c_reference_all_nodes_studio.json"
EXTENSION_PATH = ROOT / "h3_continuity" / "extension.py"


def _discover_extension_h3c_nodes() -> set[str]:
    tree = ast.parse(EXTENSION_PATH.read_text(encoding="utf-8"), filename=str(EXTENSION_PATH))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "H3ContinuityExtension":
            for item in node.body:
                if isinstance(item, ast.AsyncFunctionDef) and item.name == "get_node_list":
                    for stmt in item.body:
                        if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.List):
                            return {elt.id for elt in stmt.value.elts if isinstance(elt, ast.Name)}
    raise AssertionError("Could not parse H3ContinuityExtension.get_node_list()")


class ReferenceWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.wf = json.loads(WORKFLOW_PATH.read_text(encoding="utf-8"))
        cls.nodes = cls.wf.get("nodes", [])
        cls.links = cls.wf.get("links", [])
        cls.groups = cls.wf.get("groups", [])
        cls.nodes_by_id = {n["id"]: n for n in cls.nodes}
        cls.links_by_id = {l[0]: l for l in cls.links}

    def _nodes_of_type(self, node_type: str) -> list[dict]:
        return [n for n in self.nodes if n.get("type") == node_type]

    def _source_of_input(self, node: dict, input_name: str):
        for inp in node.get("inputs", []):
            if inp.get("name") == input_name:
                lid = inp.get("link")
                if lid is None:
                    return None
                link = self.links_by_id[lid]
                src_node = self.nodes_by_id[link[1]]
                src_out = src_node["outputs"][link[2]]
                return src_node, src_out, link
        return None

    def test_valid_litegraph_structure_and_groups(self):
        self.assertEqual(self.wf.get("version"), 0.4)
        self.assertGreaterEqual(len(self.nodes), 40)
        self.assertGreaterEqual(len(self.links), 50)
        self.assertGreaterEqual(len(self.groups), 6)

    def test_all_28_h3c_nodes_present(self):
        expected = _discover_extension_h3c_nodes()
        self.assertEqual(len(expected), 28)
        try:
            from h3_continuity.extension import H3ContinuityExtension
            runtime_set = {cls.__name__ for cls in asyncio.run(H3ContinuityExtension().get_node_list())}
            self.assertEqual(runtime_set, expected)
        except ImportError:
            pass

        workflow_h3c = {n["type"] for n in self.nodes if str(n.get("type", "")).startswith("H3C_")}
        self.assertEqual(workflow_h3c, expected)

    def test_no_set_get_nodes_no_subgraphs_no_local_paths(self):
        types = [n.get("type", "") for n in self.nodes]
        self.assertNotIn("SetNode", types)
        self.assertNotIn("GetNode", types)

        subgraphs = self.wf.get("definitions", {}).get("subgraphs", [])
        self.assertEqual(subgraphs, [])
        uuid_re = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
        for t in types:
            self.assertIsNone(uuid_re.match(t), f"Unexpected subgraph UUID node type: {t}")

        def iter_strings(obj):
            if isinstance(obj, str):
                yield obj
            elif isinstance(obj, list):
                for item in obj:
                    yield from iter_strings(item)
            elif isinstance(obj, dict):
                for item in obj.values():
                    yield from iter_strings(item)

        abs_path_re = re.compile(r"(?:^|[\s\"'])(?:[A-Za-z]:[/\\]|/(?:Users|home|mnt|opt)/)")
        for text in iter_strings(self.wf):
            self.assertIsNone(abs_path_re.search(text), f"Found hardcoded local absolute path in: {text[:120]!r}")

    def test_link_integrity_and_type_compatibility(self):
        for link in self.links:
            lid, src_id, src_slot, dst_id, dst_slot, ltype = link
            self.assertIn(src_id, self.nodes_by_id, f"Link {lid} missing source node {src_id}")
            self.assertIn(dst_id, self.nodes_by_id, f"Link {lid} missing target node {dst_id}")

            src_node = self.nodes_by_id[src_id]
            dst_node = self.nodes_by_id[dst_id]

            self.assertGreaterEqual(src_slot, 0)
            self.assertLess(src_slot, len(src_node.get("outputs", [])), f"Link {lid} invalid src slot {src_slot} on {src_node['type']}")
            self.assertGreaterEqual(dst_slot, 0)
            self.assertLess(dst_slot, len(dst_node.get("inputs", [])), f"Link {lid} invalid dst slot {dst_slot} on {dst_node['type']}")

            out_slot = src_node["outputs"][src_slot]
            in_slot = dst_node["inputs"][dst_slot]

            self.assertIn(lid, out_slot.get("links") or [], f"Link {lid} not listed in {src_node['type']}.outputs[{src_slot}]")
            self.assertEqual(in_slot.get("link"), lid, f"Link {lid} mismatch on {dst_node['type']}.inputs[{dst_slot}]")

            src_type = out_slot.get("type")
            dst_type = in_slot.get("type")
            self.assertEqual(ltype, src_type, f"Link {lid} type {ltype} != source slot type {src_type}")
            if src_type != "*" and dst_type != "*":
                self.assertEqual(src_type, dst_type, f"Link {lid} type mismatch: {src_type} -> {dst_type}")

    def test_disk_cache_lazy_wiring(self):
        caches = self._nodes_of_type("H3C_DiskCache")
        self.assertEqual(len(caches), 1)
        cache = caches[0]
        self.assertEqual(cache.get("mode", 0), 0)

        res_src = self._source_of_input(cache, "result")
        self.assertIsNotNone(res_src)
        self.assertEqual(res_src[0]["type"], "H3C_SeamLatentPolish")
        polish_src = self._source_of_input(res_src[0], "latent")
        self.assertIsNotNone(polish_src)
        self.assertEqual(polish_src[0]["type"], "SamplerCustomAdvanced")

        key_sources = []
        for k in ("keys.key0", "keys.key1", "keys.key2"):
            src = self._source_of_input(cache, k)
            self.assertIsNotNone(src, f"H3C_DiskCache {k} must be wired")
            self.assertEqual(src[0]["type"], "H3C_Timeline")
            key_sources.append(src[1]["name"])
        self.assertEqual(set(key_sources), {"positive", "latent", "seed"})

        save_seg = self._nodes_of_type("H3C_SaveSegment")[0]
        lat_src = self._source_of_input(save_seg, "latent")
        self.assertIsNotNone(lat_src)
        self.assertEqual(lat_src[0]["type"], "H3C_DiskCache")

        av_dec = self._nodes_of_type("H3C_ContextAVDecode")[0]
        self.assertEqual(self._source_of_input(av_dec, "samples")[0]["type"], "H3C_DiskCache")

        sep_av = self._nodes_of_type("LTXVSeparateAVLatent")[0]
        self.assertEqual(self._source_of_input(sep_av, "av_latent")[0]["type"], "H3C_DiskCache")

    def test_facerefiner_wiring_and_facedetailer_note(self):
        save_seg = self._nodes_of_type("H3C_SaveSegment")[0]
        img_src = self._source_of_input(save_seg, "images")
        self.assertIsNotNone(img_src)
        self.assertEqual(img_src[0]["type"], "H3FaceAtlasStitch")
        guide_src = self._source_of_input(save_seg, "guide_frames")
        self.assertIsNotNone(guide_src)
        self.assertEqual(guide_src[0]["type"], "H3C_ContextAVDecode")

        stitch = img_src[0]
        self.assertEqual(self._source_of_input(stitch, "images")[0]["type"], "H3C_ContextAVDecode")
        self.assertEqual(self._source_of_input(stitch, "refined")[0]["type"], "H3FaceAtlasDecode")
        self.assertEqual(self._source_of_input(stitch, "atlas")[0]["type"], "H3FaceAtlas")

        atlas_dec = self._source_of_input(stitch, "refined")[0]
        self.assertEqual(self._source_of_input(atlas_dec, "samples")[0]["type"], "SamplerCustomAdvanced")
        self.assertEqual(self._source_of_input(atlas_dec, "compact")[0]["type"], "H3FaceAtlasCompact")

        face_sampler = self._source_of_input(atlas_dec, "samples")[0]
        self.assertEqual(self._source_of_input(face_sampler, "sigmas")[0]["type"], "H3FaceAtlasSigmas")
        self.assertEqual(self._source_of_input(face_sampler, "latent_image")[0]["type"], "H3V2VInit")
        self.assertEqual(self._source_of_input(face_sampler, "guider")[0]["type"], "BasicGuider")
        self.assertEqual(self._source_of_input(face_sampler, "sampler")[0]["type"], "KSamplerSelect")

        face_guider = self._source_of_input(face_sampler, "guider")[0]
        self.assertEqual(self._source_of_input(face_guider, "conditioning")[0]["type"], "H3ConditioningSyncFromLatents")

        # Regression: FaceRefiner's BasicGuider model must NOT be downstream of H3C_ContinuityProtection
        # (which rejects FaceRefiner's cropped atlas latent on continuing clips).
        face_model_src = self._source_of_input(face_guider, "model")
        self.assertIsNotNone(face_model_src)
        self.assertEqual(face_model_src[0]["type"], "MiniMaxH3SigmaShift")

        upstream_types = set()
        queue = [face_model_src[0]]
        seen_ids = set()
        while queue:
            cur = queue.pop(0)
            if cur["id"] in seen_ids:
                continue
            seen_ids.add(cur["id"])
            upstream_types.add(cur["type"])
            for inp in cur.get("inputs", []):
                lid = inp.get("link")
                if lid is not None:
                    src_id = self.links_by_id[lid][1]
                    queue.append(self.nodes_by_id[src_id])

        self.assertNotIn("H3C_ContinuityProtection", upstream_types)
        self.assertIn("ModelPreviewOverrideKJ", upstream_types)

        v2v_init = self._source_of_input(face_sampler, "latent_image")[0]
        self.assertEqual(self._source_of_input(v2v_init, "samples")[0]["type"], "VAEEncode")
        self.assertEqual(self._source_of_input(v2v_init, "audio_latent")[0]["type"], "VAEEncodeAudio")
        self.assertEqual(self._source_of_input(v2v_init, "mask")[0]["type"], "H3FaceAtlasCompact")

        self.assertEqual(len(self._nodes_of_type("H3FaceAtlasRescale")), 1)
        self.assertEqual(len(self._nodes_of_type("H3FaceAtlasStitchChunked")), 1)

        notes_text = "\n".join(
            str(n.get("widgets_values_named", {}).get("text", "") or (n.get("widgets_values") or [""])[0])
            for n in self.nodes
            if n.get("type") in ("Note", "MarkdownNote")
        )
        self.assertIn("FaceDetailer", notes_text)

    def test_tinyvae_preview_and_starter_timeline(self):
        overrides = self._nodes_of_type("ModelPreviewOverrideKJ")
        self.assertEqual(len(overrides), 1)
        ov = overrides[0]
        self.assertEqual(ov.get("widgets_values_named", {}).get("tiny_vae"), "taeh3_full.safetensors")
        self.assertEqual(self._source_of_input(ov, "vae")[0]["type"], "FastDeropeTAELoader")
        self.assertEqual(self._nodes_of_type("FastDeropeTAELoader")[0].get("widgets_values_named", {}).get("tae_name"), "taeh3_full.safetensors")
        self.assertEqual(len(self._nodes_of_type("MiniMaxH3VAEDecodeFast")), 1)
        self.assertEqual(len(self._nodes_of_type("H3FastVAEDecode")), 1)

        tl_node = self._nodes_of_type("H3C_Timeline")[0]
        tl_raw = tl_node.get("widgets_values_named", {}).get("timeline")
        tl_data = json.loads(tl_raw)
        self.assertEqual(tl_data.get("version"), 1)
        self.assertIn("structured-prompts-1", tl_data.get("requires", []))
        self.assertEqual(len(tl_data.get("boxes", [])), 2)
        self.assertIsInstance(tl_data["boxes"][0].get("prompt_spec"), dict)
        self.assertIsInstance(tl_data["boxes"][1].get("prompt_spec"), dict)
        self.assertFalse(tl_data["boxes"][1].get("cut", True))

        # Legacy/opt-in/alt nodes are cleanly bypassed (mode: 4)
        bypassed_types = [
            "H3C_Sequence", "H3C_Continue", "H3C_Story", "H3C_StoryTurn", "H3C_ReleaseLocalAI",
            "H3C_PH3ImageStill", "H3C_ContextWindows", "H3C_SceneMemoryLoRA",
            "H3C_LearnedContinuity", "H3C_SeamLatentPolish", "H3C_JoinChain",
            "H3C_ExportContinuousLatent", "H3C_StillConditioning", "H3C_SceneMap",
            "H3FaceAtlasRescale", "H3FaceAtlasStitchChunked",
        ]
        for btype in bypassed_types:
            for n in self._nodes_of_type(btype):
                self.assertEqual(n.get("mode"), 4, f"{btype} should default to mode: 4 (Bypass)")

    def test_no_unmerged_canvas_studio_view_references(self):
        forbidden = re.compile(
            r"\b(?:in Canvas|Canvas,\s*Classic|Canvas\s*\|\s*Classic|H3\s+Canvas|Canvas\s+board|Canvas\s+view)\b",
            re.I,
        )
        for node in self.nodes:
            title = str(node.get("title", ""))
            self.assertIsNone(forbidden.search(title), f"Node {node.get('id')} title mentions Canvas view: {title!r}")
            for val in node.get("widgets_values") or []:
                if isinstance(val, str):
                    self.assertIsNone(
                        forbidden.search(val),
                        f"Node {node.get('id')} ({node.get('type')}) widget text mentions Canvas view: {val[:160]!r}",
                    )
            for k, val in (node.get("widgets_values_named") or {}).items():
                if isinstance(val, str):
                    self.assertIsNone(
                        forbidden.search(val),
                        f"Node {node.get('id')} ({node.get('type')}) widget[{k}] mentions Canvas view: {val[:160]!r}",
                    )
            if node.get("type") in ("Note", "MarkdownNote"):
                text = str((node.get("widgets_values_named") or {}).get("text", "") or ((node.get("widgets_values") or [""])[0]))
                self.assertNotRegex(text, r"\bCanvas\b", f"Note node {node.get('id')} should not mention Canvas: {text[:160]!r}")


if __name__ == "__main__":
    unittest.main()
