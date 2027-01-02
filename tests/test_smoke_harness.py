import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import smoke  # noqa: E402

SCENE = {"name": "t", "settings": {"context_frames": 39, "carry_audio": True},
         "timeline": {"version": 1, "boxes": [{"id": "a", "frames": 124, "seed": 1, "prompt": "p"},
                                              {"id": "b", "frames": 124, "seed": 2, "prompt": "q"}]}}
GRAPH = {"1": {"class_type": "H3C_Timeline", "inputs": {"width": 960}}, "2": {"class_type": "X", "inputs": {}}}


class MergeTest(unittest.TestCase):
    def test_recursive_merge_replace_and_delete(self):
        self.assertEqual(smoke.merge({"a": {"x": 1, "y": 2}, "b": 1}, {"a": {"y": 3, "x": None}, "c": [1]}),
                         {"a": {"y": 3}, "b": 1, "c": [1]})

    def test_arm_scene_patches_settings_timeline_and_boxes_by_id(self):
        scene = smoke.arm_scene(SCENE, {"settings": {"context_frames": 22}, "timeline": {"prompt": "shared"},
                                        "boxes": {"b": {"seed": 9, "memory": "off"}}})
        self.assertEqual(scene["settings"], {"context_frames": 22, "carry_audio": True})
        self.assertEqual(scene["timeline"]["prompt"], "shared")
        self.assertEqual(scene["timeline"]["boxes"][1], {"id": "b", "frames": 124, "seed": 9, "prompt": "q", "memory": "off"})
        self.assertEqual(SCENE["timeline"]["boxes"][1]["seed"], 2, "the base scene is not mutated")

    def test_unknown_box_id_fails(self):
        with self.assertRaises(ValueError):
            smoke.arm_scene(SCENE, {"boxes": {"zz": {"seed": 1}}})

    def test_arm_graph_adds_patches_and_deletes_nodes(self):
        graph = smoke.arm_graph(GRAPH, {"graph": {"1": {"inputs": {"width": 640}}, "2": None,
                                                  "9": {"class_type": "Y", "inputs": {}}}})
        self.assertEqual(graph, {"1": {"class_type": "H3C_Timeline", "inputs": {"width": 640}},
                                 "9": {"class_type": "Y", "inputs": {}}})


class FullVideoTest(unittest.TestCase):
    def test_last_full_video_view_resolves_under_output_root(self):
        root = Path(tempfile.mkdtemp())
        (root / "h3_sequences" / "p").mkdir(parents=True)
        (root / "h3_sequences" / "p" / "full.mp4").write_bytes(b"x")
        records = [{"timeline": [{"full_video": None}]},
                   {"timeline": [{"full_video": {"filename": "full.mp4", "subfolder": "h3_sequences/p", "type": "output"}}]}]
        self.assertEqual(smoke.full_video(root, records), root / "h3_sequences" / "p" / "full.mp4")
        self.assertIsNone(smoke.full_video(root, records[:1]))


class RunTest(unittest.TestCase):
    def test_two_arms_render_copy_probe_and_summarise(self):
        root, out = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        seen = []

        def render(server, graph, scene, project, cap):
            seen.append((project, scene["settings"]["context_frames"], graph["1"]["inputs"]["width"]))
            folder = root / "h3_sequences" / project
            folder.mkdir(parents=True)
            (folder / "full.mp4").write_bytes(project.encode())
            yield {"seconds": 1.5, "status": "success", "info": [], "timeline": [
                {"next": None, "full_video": {"filename": "full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}}]}

        spec = {"scene": SCENE, "arms": {"base": {}, "c22": {"settings": {"context_frames": 22}}}}
        summary = smoke.run(spec, GRAPH, "s2", out, root, server="http://x", cap=60, render=render,
                            probe=lambda path: {"duration": 9.9, "frames": 238, "audio": True},
                            compose=lambda clips, labels, path: Path(path).write_bytes(b"sbs"))
        self.assertEqual(seen, [("ps-s2-base", 39, 960), ("ps-s2-c22", 22, 960)])
        self.assertEqual((out / "c22.mp4").read_bytes(), b"ps-s2-c22")
        self.assertTrue((out / "side_by_side.mp4").is_file())
        self.assertEqual(summary["arms"]["c22"]["runs"], [{"seconds": 1.5, "status": "success"}])
        self.assertEqual(summary["arms"]["base"]["probe"], {"duration": 9.9, "frames": 238, "audio": True})
        self.assertEqual(json.loads((out / "summary.json").read_text(encoding="utf-8")), summary)

    def test_arm_without_full_video_is_reported_not_composed(self):
        out = Path(tempfile.mkdtemp())

        def render(server, graph, scene, project, cap):
            yield {"seconds": 0.2, "status": "error", "info": ["boom"], "timeline": []}

        composed = []
        summary = smoke.run({"scene": SCENE, "arms": {"base": {}, "on": {}}}, GRAPH, "s1", out, out, server="x",
                            cap=1, render=render, probe=lambda p: {}, compose=lambda *a: composed.append(a))
        self.assertIsNone(summary["arms"]["on"]["video"])
        self.assertEqual(summary["arms"]["on"]["info"], ["boom"])
        self.assertEqual(composed, [])

    def test_arm_builds_master_on_demand_when_finish_has_no_full_video(self):
        root, out = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        built_calls = []

        def render(server, graph, scene, project, cap):
            folder = root / "h3_sequences" / project
            folder.mkdir(parents=True, exist_ok=True)
            yield {"seconds": 1.0, "status": "success", "info": [], "timeline": [{"next": None, "full_video": None}]}

        def build_master(server, project, scene, timeout=120):
            built_calls.append((server, project))
            folder = root / "h3_sequences" / project
            (folder / f"{project}_full.mp4").write_bytes(project.encode())
            return {"filename": f"{project}_full.mp4", "subfolder": f"h3_sequences/{project}", "type": "output"}

        summary = smoke.run({"scene": SCENE, "arms": {"base": {}}}, GRAPH, "s3", out, root, server="http://x",
                            cap=60, render=render, build_master=build_master,
                            probe=lambda path: {"duration": 5.0, "frames": 120, "audio": True},
                            compose=lambda *a: None)
        self.assertEqual(built_calls, [("http://x", "ps-s3-base")])
        self.assertEqual((out / "base.mp4").read_bytes(), b"ps-s3-base")


class RejectedArmTest(unittest.TestCase):
    def test_a_rejected_prompt_is_recorded_and_the_batch_goes_on(self):
        import io
        import urllib.error
        out = Path(tempfile.mkdtemp())
        rendered = []

        def render(server, graph, scene, project, cap):
            rendered.append(project)
            if project.endswith("bad"):
                raise urllib.error.HTTPError("http://x/prompt", 400, "Bad Request", {}, io.BytesIO(b'{"error": "missing node"}'))
            yield {"seconds": 1.0, "status": "success", "info": [], "timeline": []}

        summary = smoke.run({"scene": SCENE, "arms": {"bad": {}, "good": {}}}, GRAPH, "s9", out, out, server="x", cap=1,
                            render=render, probe=lambda p: {}, compose=lambda *a: None)
        self.assertEqual(rendered, ["ps-s9-bad", "ps-s9-good"])
        self.assertIn("HTTP 400", summary["arms"]["bad"]["info"][0])
        self.assertIn("missing node", summary["arms"]["bad"]["info"][0])


class ScenarioFilesTest(unittest.TestCase):
    def test_every_smoke_spec_names_a_scene_whose_timeline_parses(self):
        here = Path(__file__).resolve().parents[1]
        specs = sorted((here / "examples" / "prefixstream_scenes" / "smoke").glob("*.json"))
        self.assertTrue(specs)
        sys.path.insert(0, str(here))
        from h3_continuity import timeline
        for path in specs:
            spec = json.loads(path.read_text(encoding="utf-8"))
            scene = smoke.load_scene(spec, here)
            for name, arm in smoke.expand_arms(spec).items():
                with self.subTest(spec=path.name, arm=name):
                    timeline.parse(json.dumps(smoke.arm_scene(scene, arm)["timeline"]))

    def test_canonical_graph_exists_and_is_compatible_with_render_scene(self):
        import render_scene
        self.assertEqual(smoke.DEFAULT_GRAPH, render_scene.DEFAULT_GRAPH)
        self.assertTrue(smoke.DEFAULT_GRAPH.is_file(), f"Missing canonical graph at {smoke.DEFAULT_GRAPH}")
        graph = json.loads(smoke.DEFAULT_GRAPH.read_text(encoding="utf-8"))
        smoke.validate_graph(graph)
        prompt = render_scene.prompt_for(graph, SCENE, "proj-test", box=None, overrides={})
        tl_id = smoke.resolve_selector(prompt, {"class_type": "H3C_Timeline"})
        self.assertEqual(prompt[tl_id]["inputs"]["name"], "proj-test")
        self.assertEqual(prompt[tl_id]["inputs"]["context_frames"], "39")

    def test_all_12_smoke_specs_apply_cleanly_to_canonical_graph(self):
        here = Path(__file__).resolve().parents[1]
        specs = sorted((here / "examples" / "prefixstream_scenes" / "smoke").glob("*.json"))
        self.assertEqual(len(specs), 12)
        canonical = json.loads(smoke.DEFAULT_GRAPH.read_text(encoding="utf-8"))
        for path in specs:
            spec = json.loads(path.read_text(encoding="utf-8"))
            arms = smoke.expand_arms(spec)
            self.assertTrue(arms, f"{path.name} has no arms")
            for name, arm in arms.items():
                with self.subTest(spec=path.name, arm=name):
                    patched = smoke.arm_graph(canonical, arm)
                    smoke.validate_graph(patched)

    def test_migrated_smoke_specs_wire_expected_nodes(self):
        here = Path(__file__).resolve().parents[1]
        smoke_dir = here / "examples" / "prefixstream_scenes" / "smoke"
        canonical = json.loads(smoke.DEFAULT_GRAPH.read_text(encoding="utf-8"))

        ab = json.loads((smoke_dir / "s1_antiburn03.json").read_text(encoding="utf-8"))
        patched_ab = smoke.arm_graph(canonical, ab["arms"]["antiburn03"])
        self.assertEqual(patched_ab["ps_lora"]["inputs"]["model"], ["sigma_shift", 0])
        self.assertEqual(patched_ab["ps_cm"]["inputs"]["segment"], ["timeline", 3])
        self.assertEqual(patched_ab["guider"]["inputs"]["model"], ["ps_cm", 0])

        nt = json.loads((smoke_dir / "s1_noise_tail.json").read_text(encoding="utf-8"))
        patched_nt = smoke.arm_graph(canonical, nt["arms"]["noise_tail05"])
        self.assertEqual(patched_nt["ps_tail"]["inputs"]["sigmas"], ["scheduler", 0])
        self.assertEqual(patched_nt["ps_tail"]["inputs"]["segment"], ["timeline", 3])
        self.assertEqual(patched_nt["sampler"]["inputs"]["sigmas"], ["ps_tail", 0])

        p2b = json.loads((smoke_dir / "s1_phase2b.json").read_text(encoding="utf-8"))
        patched_p2b = smoke.arm_graph(canonical, p2b["arms"]["refine1"])
        self.assertEqual(patched_p2b["ps_split"]["inputs"]["step"], 3)
        self.assertEqual(patched_p2b["ps_refine"]["inputs"]["latent_image"], ["sampler", 0])
        self.assertEqual(patched_p2b["ps_refine"]["inputs"]["guider"], ["guider", 0])
        self.assertEqual(patched_p2b["video_decode"]["inputs"]["samples"], ["ps_refine", 0])
        self.assertEqual(patched_p2b["audio_decode"]["inputs"]["samples"], ["ps_refine", 0])
        self.assertEqual(patched_p2b["save_segment"]["inputs"]["latent"], ["ps_refine", 0])

        s5 = json.loads((smoke_dir / "s5_baseline.json").read_text(encoding="utf-8"))
        patched_s5 = smoke.arm_graph(canonical, s5["arms"]["sliced"])
        self.assertEqual(patched_s5["timeline"]["inputs"]["videos.video1"], ["ps_parts", 0])


class SemanticPatcherTest(unittest.TestCase):
    def setUp(self):
        self.canonical = json.loads(smoke.DEFAULT_GRAPH.read_text(encoding="utf-8"))

    def test_selectors_match_by_class_type_role_title_and_input_links(self):
        self.assertEqual(smoke.resolve_selector(self.canonical, {"class_type": "H3C_Timeline"}), "timeline")
        self.assertEqual(smoke.resolve_selector(self.canonical, {"role": "guider"}), "guider")
        self.assertEqual(smoke.resolve_selector(self.canonical, {"role": "guider_model"}), "sigma_shift")
        self.assertEqual(smoke.resolve_selector(self.canonical, {"role": "video_vae"}), "video_vae")
        self.assertEqual(smoke.resolve_selector(self.canonical, {"class_type": "VAELoader", "title": "Audio VAE"}), "audio_vae")
        self.assertEqual(
            smoke.resolve_selector(self.canonical, {"input_of": {"role": "sampler"}, "input": "sigmas"}),
            "scheduler",
        )
        self.assertEqual(
            smoke.resolve_selector(self.canonical, {"class_type": "VAEDecode", "consumes": {"role": "sampler"}}),
            "video_decode",
        )
        self.assertEqual(
            smoke.resolve_selector(self.canonical, {"input_link": {"of": {"role": "guider"}, "input": "model"}}),
            "sigma_shift",
        )

    def test_selector_zero_match_and_ambiguous_match_fail_fast(self):
        with self.assertRaises(smoke.GraphPatchError) as ctx_zero:
            smoke.resolve_selector(self.canonical, {"class_type": "NonExistentNode"})
        self.assertIn("matched 0 nodes", str(ctx_zero.exception))

        with self.assertRaises(smoke.GraphPatchError) as ctx_ambig:
            smoke.resolve_selector(self.canonical, {"class_type": "VAELoader"})
        self.assertIn("ambiguous", str(ctx_ambig.exception))
        self.assertIn("video_vae", str(ctx_ambig.exception))
        self.assertIn("audio_vae", str(ctx_ambig.exception))

    def test_dangling_link_fails_validation(self):
        with self.assertRaises(smoke.GraphPatchError) as ctx:
            smoke.arm_graph(self.canonical, {"graph": {"$select:role=scheduler": None}})
        self.assertIn("Dangling link", str(ctx.exception))

    def test_legacy_numeric_node_id_patch_works_with_deprecation_warning(self):
        with self.assertWarns(DeprecationWarning):
            patched = smoke.arm_graph(GRAPH, {"graph": {"1": {"inputs": {"width": 512}}}})
        self.assertEqual(patched["1"]["inputs"]["width"], 512)

    def test_split_sigmas_step_bounds_validation(self):
        for bad_step in (0, 4, 7):
            with self.subTest(bad_step=bad_step):
                with self.assertRaises(smoke.GraphPatchError) as ctx:
                    smoke.arm_graph(
                        self.canonical,
                        {
                            "graph": {
                                "ps_split": {
                                    "class_type": "SplitSigmas",
                                    "inputs": {
                                        "sigmas": {"$link": {"role": "sampler", "input": "sigmas"}},
                                        "step": bad_step,
                                    },
                                }
                            }
                        },
                    )
                self.assertIn("SplitSigmas", str(ctx.exception))

        for valid_step in (1, 3):
            with self.subTest(valid_step=valid_step):
                patched = smoke.arm_graph(
                    self.canonical,
                    {
                        "graph": {
                            "ps_split": {
                                "class_type": "SplitSigmas",
                                "inputs": {
                                    "sigmas": {"$link": {"role": "sampler", "input": "sigmas"}},
                                    "step": valid_step,
                                },
                            }
                        }
                    },
                )
                self.assertEqual(patched["ps_split"]["inputs"]["step"], valid_step)

    def test_split_sigmas_skips_bound_check_for_non_scheduler_or_non_int_steps(self):
        non_sched_graph = smoke.arm_graph(
            self.canonical,
            {
                "graph": {
                    "custom_sigmas": {
                        "class_type": "CustomSigmasNode",
                        "inputs": {"sigmas": ["scheduler", 0]},
                    },
                    "ps_split": {
                        "class_type": "SplitSigmas",
                        "inputs": {"sigmas": ["custom_sigmas", 0], "step": 99},
                    },
                }
            },
        )
        self.assertEqual(non_sched_graph["ps_split"]["inputs"]["step"], 99)

        non_int_steps_graph = smoke.arm_graph(
            self.canonical,
            {
                "graph": {
                    "step_source": {"class_type": "IntConstant", "inputs": {"value": 8}},
                    "$select:role=scheduler": {"inputs": {"steps": ["step_source", 0]}},
                    "ps_split": {
                        "class_type": "SplitSigmas",
                        "inputs": {"sigmas": ["scheduler", 0], "step": 7},
                    },
                }
            },
        )
        self.assertEqual(non_int_steps_graph["ps_split"]["inputs"]["step"], 7)


class MatrixSweepTest(unittest.TestCase):
    def setUp(self):
        self.canonical = json.loads(smoke.DEFAULT_GRAPH.read_text(encoding="utf-8"))

    def test_declarative_checkpoint_and_lora_strength_sweep_expansion(self):
        spec = {
            "scene": SCENE,
            "matrix": {
                "include_base": True,
                "checkpoints": ["minimax-h3/model_a.safetensors", "minimax-h3/model_b.safetensors"],
                "loras": ["h3_antiburn_v1.safetensors"],
                "lora_strengths": [0.3, 0.6],
                "continuation_only": True,
            },
        }
        arms = smoke.expand_arms(spec)
        self.assertEqual(
            list(arms.keys()),
            [
                "base",
                "model_a_h3_antiburn_v1_s0p3",
                "model_a_h3_antiburn_v1_s0p6",
                "model_b_h3_antiburn_v1_s0p3",
                "model_b_h3_antiburn_v1_s0p6",
            ],
        )
        patched = smoke.arm_graph(self.canonical, arms["model_b_h3_antiburn_v1_s0p6"])
        self.assertEqual(patched["unet_loader"]["inputs"]["unet_name"], "minimax-h3/model_b.safetensors")
        self.assertEqual(patched["ps_sweep_lora"]["inputs"]["lora_name"], "h3_antiburn_v1.safetensors")
        self.assertEqual(patched["ps_sweep_lora"]["inputs"]["strength_model"], 0.6)
        self.assertEqual(patched["ps_sweep_cm"]["class_type"], "H3C_ContinuationModel")
        self.assertEqual(patched["guider"]["inputs"]["model"], ["ps_sweep_cm", 0])

    def test_existing_lora_strength_only_sweep_patches_existing_lora_node(self):
        spec = {"scene": SCENE, "matrix": {"lora_strengths": [0.5, 1.0]}}
        arms = smoke.expand_arms(spec)
        self.assertEqual(list(arms.keys()), ["s0p5", "s1"])
        patched = smoke.arm_graph(self.canonical, arms["s0p5"])
        self.assertEqual(patched["turbo_lora"]["inputs"]["strength_model"], 0.5)
        self.assertNotIn("ps_sweep_lora", patched)

    def test_smoke_run_executes_matrix_expanded_arms(self):
        out = Path(tempfile.mkdtemp())
        seen = []

        def render(server, graph, scene, project, cap):
            seen.append((project, graph["unet_loader"]["inputs"]["unet_name"]))
            yield {"seconds": 0.5, "status": "success", "info": [], "timeline": []}

        spec = {"scene": SCENE, "matrix": {"checkpoints": ["ckpt_a.safetensors", "ckpt_b.safetensors"]}}
        smoke.run(spec, self.canonical, "sw", out, out, server="http://x", cap=30,
                  render=render, probe=lambda p: {}, compose=lambda *a: None, build_master=lambda *a: None)
        self.assertEqual(seen, [("ps-sw-ckpt_a", "ckpt_a.safetensors"), ("ps-sw-ckpt_b", "ckpt_b.safetensors")])

    def test_extract_weight_references_scans_matrix_and_declarative_fields(self):
        spec = {
            "scene": SCENE,
            "arms": {
                "explicit": {
                    "checkpoint": "minimax-h3/explicit_ckpt.safetensors",
                    "unet": "minimax-h3/explicit_unet.safetensors",
                    "lora": "loras/string_lora.safetensors",
                    "graph": {
                        "n1": {
                            "class_type": "LoraLoaderModelOnly",
                            "inputs": {"lora_name": "sub/graph_lora.safetensors"},
                        }
                    },
                    "graph_patches": [
                        {
                            "op": "add_node",
                            "id": "n2",
                            "class_type": "LoraLoaderModelOnly",
                            "inputs": {"lora_name": "sub/patch_lora.safetensors"},
                        }
                    ],
                },
                "dict_lora_arm": {
                    "lora": {"lora_name": "loras/dict_lora.safetensors", "strength_model": 0.4},
                },
            },
            "matrix": {
                "checkpoints": ["minimax-h3/matrix_ckpt.safetensors"],
                "loras": ["sub/matrix_lora.safetensors"],
                "lora_strengths": [0.5],
                "base_arm": {
                    "graph_patches": [
                        {
                            "op": "set_inputs",
                            "select": {"role": "lora"},
                            "inputs": {"lora_name": "sub/base_arm_lora.safetensors"},
                        }
                    ]
                },
            },
        }
        self.assertEqual(
            smoke.extract_weight_references(spec),
            [
                "base_arm_lora.safetensors",
                "dict_lora.safetensors",
                "explicit_ckpt.safetensors",
                "explicit_unet.safetensors",
                "graph_lora.safetensors",
                "matrix_ckpt.safetensors",
                "matrix_lora.safetensors",
                "patch_lora.safetensors",
                "string_lora.safetensors",
            ],
        )
        with self.assertRaises(ValueError):
            smoke.validate_spec_weights(
                {"scene": SCENE, "matrix": {"loras": ["unregistered_matrix_lora.safetensors"]}}
            )

    def test_extract_typed_weight_references_separates_base_checkpoints_from_managed_weights(self):
        spec = {
            "scene": SCENE,
            "arms": {
                "explicit": {
                    "checkpoint": "minimax-h3/explicit_ckpt.safetensors",
                    "unet": "minimax-h3/explicit_unet.safetensors",
                    "lora": "loras/string_lora.safetensors",
                    "graph": {
                        "u1": {
                            "class_type": "UNETLoader",
                            "inputs": {"unet_name": "diffusion_models/node_unet.safetensors"},
                        },
                        "c1": {
                            "class_type": "CheckpointLoaderSimple",
                            "inputs": {"ckpt_name": "checkpoints/node_ckpt.safetensors"},
                        },
                        "$select:role=model_loader": {
                            "inputs": {"unet_name": "diffusion_models/selector_unet.safetensors"},
                        },
                        "v1": {
                            "class_type": "VAELoader",
                            "inputs": {"vae_name": "vae/video_vae.safetensors"},
                        },
                        "cl1": {
                            "class_type": "CLIPLoader",
                            "inputs": {"clip_name": "text_encoders/clip_main.safetensors"},
                        },
                        "cl2": {
                            "class_type": "DualCLIPLoader",
                            "inputs": {
                                "clip_name1": "text_encoders/clip_a.safetensors",
                                "clip_name2": "text_encoders/clip_b.safetensors",
                            },
                        },
                        "cl3": {
                            "class_type": "TripleCLIPLoader",
                            "inputs": {"clip_name3": "text_encoders/clip_c.safetensors"},
                        },
                        "cv1": {
                            "class_type": "CLIPVisionLoader",
                            "inputs": {"clip_name": "clip_vision/vision.safetensors"},
                        },
                        "$select:role=clip": {
                            "inputs": {"clip_name": "text_encoders/role_clip.safetensors"},
                        },
                        "$select:role=video_vae": {
                            "inputs": {"vae_name": "vae/role_video_vae.safetensors"},
                        },
                        "$select:role=audio_vae": {
                            "inputs": {"vae_name": "vae/role_audio_vae.safetensors"},
                        },
                        "l1": {
                            "class_type": "LoraLoaderModelOnly",
                            "inputs": {"lora_name": "loras/graph_lora.safetensors"},
                        },
                    },
                    "graph_patches": [
                        {
                            "op": "set_inputs",
                            "select": {"class_type": "CheckpointLoader"},
                            "inputs": {"ckpt_name": "checkpoints/patch_ckpt.safetensors"},
                        },
                        {
                            "op": "set_inputs",
                            "select": {"role": "video_vae"},
                            "inputs": {"vae_name": "vae/patch_vae.safetensors"},
                        },
                        {
                            "op": "add_node",
                            "id": "l2",
                            "class_type": "LoraLoader",
                            "inputs": {"lora_name": "loras/patch_lora.safetensors"},
                        },
                    ],
                }
            },
            "matrix": {
                "checkpoints": ["minimax-h3/matrix_ckpt_a.safetensors", "minimax-h3/matrix_ckpt_b.safetensors"],
                "loras": ["loras/matrix_lora.safetensors"],
            },
        }
        typed = smoke.extract_typed_weight_references(spec)
        self.assertEqual(
            typed["base_checkpoint"],
            [
                "clip_a.safetensors",
                "clip_b.safetensors",
                "clip_c.safetensors",
                "clip_main.safetensors",
                "explicit_ckpt.safetensors",
                "explicit_unet.safetensors",
                "matrix_ckpt_a.safetensors",
                "matrix_ckpt_b.safetensors",
                "node_ckpt.safetensors",
                "node_unet.safetensors",
                "patch_ckpt.safetensors",
                "patch_vae.safetensors",
                "role_audio_vae.safetensors",
                "role_clip.safetensors",
                "role_video_vae.safetensors",
                "selector_unet.safetensors",
                "video_vae.safetensors",
                "vision.safetensors",
            ],
        )
        self.assertEqual(
            typed["managed"],
            [
                "graph_lora.safetensors",
                "matrix_lora.safetensors",
                "patch_lora.safetensors",
                "string_lora.safetensors",
            ],
        )

    def test_matrix_checkpoints_pass_validate_spec_weights_and_main_startup(self):
        import contextlib
        import io
        from unittest import mock

        spec = {
            "scene": SCENE,
            "matrix": {
                "checkpoints": ["minimax-h3/base_a.safetensors", "minimax-h3/base_b.safetensors"],
            },
        }
        report = smoke.validate_spec_weights(spec)
        self.assertTrue(report["ok"])
        self.assertEqual(
            [w["filename"] for w in report["weights"]],
            ["base_a.safetensors", "base_b.safetensors"],
        )
        self.assertTrue(all(w["storage"] == "base_checkpoint" for w in report["weights"]))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            spec_path = tmp_dir / "ckpt_sweep.json"
            graph_path = tmp_dir / "graph.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            graph_path.write_text(json.dumps(self.canonical), encoding="utf-8")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = smoke.main(["--check-weights", "--spec", str(spec_path)])
            self.assertEqual(rc, 0)
            parsed = json.loads(buf.getvalue())
            self.assertTrue(parsed["ok"])

            buf_run = io.StringIO()
            fake_summary = {"scenario": "ckpt", "arms": {}}
            with mock.patch.object(smoke, "run", return_value=fake_summary) as mocked_run, \
                    contextlib.redirect_stdout(buf_run):
                rc_run = smoke.main([
                    "--spec", str(spec_path),
                    "--graph", str(graph_path),
                    "--output", str(tmp_dir),
                    "--out", str(tmp_dir / "out"),
                ])
            self.assertEqual(rc_run, 0)
            mocked_run.assert_called_once()

    def test_check_weights_fails_closed_on_missing_unpublished_external_lora(self):
        import contextlib
        import io
        from unittest import mock

        here = Path(__file__).resolve().parents[1]
        spec_path = here / "examples" / "prefixstream_scenes" / "smoke" / "s1_antiburn03.json"
        env_without_comfy = {k: v for k, v in os.environ.items() if k != "COMFY_ROOT"}

        # Default --check-weights fails closed with exit code 1 (even if host has COMFY_ROOT)
        with mock.patch.dict(os.environ, env_without_comfy, clear=True):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = smoke.main(["--check-weights", "--spec", str(spec_path)])
            self.assertEqual(rc, 1)
            payload = json.loads(buf.getvalue())
            self.assertFalse(payload["ok"])
            self.assertTrue(payload.get("errors"))
            self.assertIn("--external-dir", payload["errors"][0])
            self.assertIn("configs/training/antiburn_universal_lora.yaml", payload["errors"][0])

            # --allow-unpublished-external opts into metadata-only check and exits 0
            buf_allow = io.StringIO()
            with contextlib.redirect_stdout(buf_allow):
                rc_allow = smoke.main(["--check-weights", "--allow-unpublished-external", "--spec", str(spec_path)])
            self.assertEqual(rc_allow, 0)
            self.assertTrue(json.loads(buf_allow.getvalue())["ok"])

        # Providing a local file via --external-dir exits 0
        with tempfile.TemporaryDirectory() as tmp:
            ext_dir = Path(tmp)
            (ext_dir / "h3_antiburn_universal_v1.safetensors").write_bytes(b"valid-local-weights")
            buf_ext = io.StringIO()
            with contextlib.redirect_stdout(buf_ext):
                rc_ext = smoke.main(["--check-weights", "--external-dir", str(ext_dir), "--spec", str(spec_path)])
            self.assertEqual(rc_ext, 0)
            ext_payload = json.loads(buf_ext.getvalue())
            self.assertTrue(ext_payload["ok"])
            self.assertIn("local_path", ext_payload["weights"][0])

    def test_check_weights_discovers_external_weight_under_comfy_root_loras(self):
        import contextlib
        import io
        from unittest import mock

        here = Path(__file__).resolve().parents[1]
        spec_path = here / "examples" / "prefixstream_scenes" / "smoke" / "s1_antiburn03.json"
        with tempfile.TemporaryDirectory() as tmp:
            loras_dir = Path(tmp) / "models" / "loras"
            loras_dir.mkdir(parents=True)
            weight_path = loras_dir / "h3_antiburn_universal_v1.safetensors"
            weight_path.write_bytes(b"local-comfy-lora")
            with mock.patch.dict(os.environ, {"COMFY_ROOT": tmp}, clear=False):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = smoke.main(["--check-weights", "--spec", str(spec_path)])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["weights"][0]["local_path"], str(weight_path))

    def test_validate_spec_weights_rejects_unknown_storage_status_and_unpublished_placeholder_url(self):
        from unittest import mock

        here = Path(__file__).resolve().parents[1]
        env_without_comfy = {k: v for k, v in os.environ.items() if k != "COMFY_ROOT"}
        spec = {
            "scene": SCENE,
            "arms": {"a": {"lora": "h3_antiburn_universal_v1.safetensors"}},
        }
        base_manifest = json.loads((here / "h3_continuity" / "weights" / "manifest.json").read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, env_without_comfy, clear=True):
            tmp_dir = Path(tmp)

            # Unknown storage raises ValueError
            bad_storage = json.loads(json.dumps(base_manifest))
            bad_storage["artifacts"]["h3_antiburn_universal_v1.safetensors"]["storage"] = "s3"
            mp_storage = tmp_dir / "manifest_storage.json"
            mp_storage.write_text(json.dumps(bad_storage), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Unknown storage"):
                smoke.validate_spec_weights(spec, manifest_path=mp_storage, root=here)

            # Unknown external_status raises ValueError
            bad_status = json.loads(json.dumps(base_manifest))
            bad_status["artifacts"]["h3_antiburn_universal_v1.safetensors"]["external_status"] = "draft"
            mp_status = tmp_dir / "manifest_status.json"
            mp_status.write_text(json.dumps(bad_status), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Unknown external_status"):
                smoke.validate_spec_weights(spec, manifest_path=mp_status, root=here)

            # Unpublished entry with a placeholder download_url still fails closed when missing locally
            placeholder_url = json.loads(json.dumps(base_manifest))
            placeholder_url["artifacts"]["h3_antiburn_universal_v1.safetensors"]["external_status"] = "unpublished"
            placeholder_url["artifacts"]["h3_antiburn_universal_v1.safetensors"]["download_url"] = "https://example.invalid/placeholder"
            mp_url = tmp_dir / "manifest_url.json"
            mp_url.write_text(json.dumps(placeholder_url), encoding="utf-8")
            report = smoke.validate_spec_weights(spec, manifest_path=mp_url, root=here)
            self.assertFalse(report["ok"])
            self.assertEqual(report["weights"][0]["status"], "missing_unpublished")

    def test_check_weights_scopes_validation_to_selected_arms(self):
        import contextlib
        import io
        from unittest import mock

        here = Path(__file__).resolve().parents[1]
        spec_path = here / "examples" / "prefixstream_scenes" / "smoke" / "s1_antiburn03.json"
        env_without_comfy = {k: v for k, v in os.environ.items() if k != "COMFY_ROOT"}

        with mock.patch.dict(os.environ, env_without_comfy, clear=True):
            # Selecting only 'base' skips the missing external LoRA used only by 'antiburn03'
            buf_base = io.StringIO()
            with contextlib.redirect_stdout(buf_base):
                rc_base = smoke.main(["--check-weights", "--spec", str(spec_path), "--arm", "base"])
            self.assertEqual(rc_base, 0)
            base_payload = json.loads(buf_base.getvalue())
            self.assertTrue(base_payload["ok"])
            self.assertEqual(base_payload["weights"], [])

            # Selecting 'antiburn03' still fails closed
            buf_cand = io.StringIO()
            with contextlib.redirect_stdout(buf_cand):
                rc_cand = smoke.main(["--check-weights", "--spec", str(spec_path), "--arm", "antiburn03"])
            self.assertEqual(rc_cand, 1)
            self.assertFalse(json.loads(buf_cand.getvalue())["ok"])

    def test_main_rejects_no_measure_combined_with_gate_flags(self):
        import contextlib
        import io

        here = Path(__file__).resolve().parents[1]
        spec_path = here / "examples" / "prefixstream_scenes" / "smoke" / "s2_baseline.json"
        for extra in (["--max-delta-e", "5.0"], ["--gate-arm", "base"]):
            with self.subTest(extra=extra):
                err = io.StringIO()
                with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
                    smoke.main(["--spec", str(spec_path), "--no-measure", *extra])
                self.assertNotEqual(ctx.exception.code, 0)
                self.assertIn("--no-measure", err.getvalue())

    def test_declarative_lora_chains_from_prior_model_patch_in_out(self):
        base_arm = {
            "graph": {
                "ps_base_lora": {
                    "class_type": "LoraLoaderModelOnly",
                    "inputs": {
                        "model": {"$link": {"role": "guider", "input": "model"}},
                        "lora_name": "h3_antiburn_universal_v1.safetensors",
                        "strength_model": 0.3,
                    },
                },
                "$select:role=guider": {"inputs": {"model": ["ps_base_lora", 0]}},
            }
        }
        spec_direct = {
            "scene": SCENE,
            "matrix": {
                "base_arm": base_arm,
                "loras": ["h3_seam_continuity_lora_v1.safetensors"],
                "lora_strengths": [0.5],
            },
        }
        arms_direct = smoke.expand_arms(spec_direct)
        patched_direct = smoke.arm_graph(self.canonical, next(iter(arms_direct.values())))
        self.assertEqual(patched_direct["ps_base_lora"]["inputs"]["model"], ["sigma_shift", 0])
        self.assertEqual(patched_direct["ps_sweep_lora"]["inputs"]["model"], ["ps_base_lora", 0])
        self.assertEqual(patched_direct["guider"]["inputs"]["model"], ["ps_sweep_lora", 0])

        spec_cont = {
            "scene": SCENE,
            "matrix": {
                "base_arm": base_arm,
                "loras": ["h3_seam_continuity_lora_v1.safetensors"],
                "lora_strengths": [0.5],
                "continuation_only": True,
            },
        }
        arms_cont = smoke.expand_arms(spec_cont)
        patched_cont = smoke.arm_graph(self.canonical, next(iter(arms_cont.values())))
        self.assertEqual(patched_cont["ps_sweep_lora"]["inputs"]["model"], ["ps_base_lora", 0])
        self.assertEqual(patched_cont["ps_sweep_cm"]["inputs"]["model"], ["ps_base_lora", 0])
        self.assertEqual(patched_cont["ps_sweep_cm"]["inputs"]["continuation_model"], ["ps_sweep_lora", 0])
        self.assertEqual(patched_cont["guider"]["inputs"]["model"], ["ps_sweep_cm", 0])
        self.assertIsNot(
            patched_cont["ps_sweep_lora"]["inputs"]["model"],
            patched_cont["ps_sweep_cm"]["inputs"]["model"],
        )

    def test_declarative_lora_rejects_dangling_guider_model_in_out(self):
        arm = {
            "graph": {
                "$select:role=guider": {"inputs": {"model": ["missing_model_node", 0]}},
            },
            "lora": {"lora_name": "h3_seam_continuity_lora_v1.safetensors", "strength_model": 0.5},
        }
        with self.assertRaises(smoke.GraphPatchError) as ctx:
            smoke.arm_graph(self.canonical, arm)
        self.assertIn("missing_model_node", str(ctx.exception))


class BuildMasterHttpTest(unittest.TestCase):
    def test_smoke_imports_urllib_request_directly(self):
        import ast
        source = (Path(__file__).resolve().parents[1] / "tools" / "smoke.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = [
            alias.name
            for node in tree.body
            if isinstance(node, ast.Import)
            for alias in node.names
        ]
        self.assertIn("urllib.request", imported)

    def test_build_master_polls_status_until_ready_with_mocked_urlopen(self):
        from unittest import mock

        responses = [
            {"ok": True, "full_video_building": True, "video_export": {"building": True, "quality": "master"}},
            {"ok": True, "full_video_building": False, "video_export": {"building": False, "master_ready": True},
             "full_video": {"filename": "proj_full.mp4", "subfolder": "h3_sequences/proj", "type": "output"}},
        ]
        calls = []

        class _FakeResp:
            def __init__(self, payload):
                self._payload = json.dumps(payload).encode("utf-8")

            def read(self):
                return self._payload

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def fake_urlopen(req, timeout=30):
            calls.append((req.full_url, json.loads(req.data.decode("utf-8"))))
            return _FakeResp(responses.pop(0))

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), mock.patch("time.sleep"):
            view = smoke.build_master("http://127.0.0.1:8188/", "proj", SCENE, timeout=10)

        self.assertEqual(view, {"filename": "proj_full.mp4", "subfolder": "h3_sequences/proj", "type": "output"})
        self.assertEqual([url for url, _ in calls], [
            "http://127.0.0.1:8188/h3c/timeline/video/build",
            "http://127.0.0.1:8188/h3c/timeline/status",
        ])
        self.assertEqual(calls[0][1]["quality"], "master")


class RenderScenePortableDefaultsTest(unittest.TestCase):
    def test_no_hardcoded_developer_windows_path(self):
        source = (Path(__file__).resolve().parents[1] / "tools" / "render_scene.py").read_text(encoding="utf-8")
        self.assertNotIn("D:/development", source)
        self.assertNotIn("rambrogi", source)

    def test_sequences_resolution_uses_comfy_root_and_requires_only_for_copy_from(self):
        import render_scene
        self.assertIsNone(render_scene.default_sequences_root({}))
        self.assertEqual(
            render_scene.default_sequences_root({"COMFY_ROOT": "/srv/comfy"}),
            str(Path("/srv/comfy") / "output" / "h3_sequences"),
        )
        self.assertIsNone(render_scene.resolve_sequences_root(None, None, env={}))
        self.assertEqual(
            render_scene.resolve_sequences_root(None, "src_proj", env={"COMFY_ROOT": "/srv/comfy"}),
            str(Path("/srv/comfy") / "output" / "h3_sequences"),
        )
        self.assertEqual(
            render_scene.resolve_sequences_root("/custom/seq", "src_proj", env={}),
            "/custom/seq",
        )
        with self.assertRaises(ValueError):
            render_scene.resolve_sequences_root(None, "src_proj", env={})


class SmokeGateAndManifestParityTest(unittest.TestCase):
    def test_cli_parses_gate_and_regression_gate_without_numpy(self):
        import contextlib
        import io
        from unittest import mock

        here = Path(__file__).resolve().parents[1]
        spec_path = here / "examples" / "prefixstream_scenes" / "smoke" / "s2_baseline.json"
        buf = io.StringIO()
        with mock.patch.object(smoke, "_load_benchmark_module", return_value=None), contextlib.redirect_stdout(buf):
            rc = smoke.main([
                "--check-weights",
                "--spec", str(spec_path),
                "--gate", "max_delta_e=10",
                "--gate", "max_lightness_slope=0.5",
                "--regression-gate", "max_delta_e=1.5",
                "--regression-gate", "slope:delta_e76=0.2",
                "--min-ssim", "0.9",
                "--max-delta-e-slope", "0.8",
                "--max-crackle-slope", "0.001",
                "--max-crush16-slope", "0.05",
                "--min-lightness-slope", "-0.5",
                "--min-saturation-slope", "-0.05",
                "--min-texture-slope", "-0.05",
            ])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])

    def test_cli_rejects_non_finite_gate_thresholds_without_numpy(self):
        import contextlib
        import io
        from unittest import mock

        here = Path(__file__).resolve().parents[1]
        spec_path = here / "examples" / "prefixstream_scenes" / "smoke" / "s2_baseline.json"
        for bad_args in (
            ["--max-delta-e", "nan"],
            ["--max-delta-e", "inf"],
            ["--max-delta-e-slope", "nan"],
            ["--min-lightness-slope=-inf"],
            ["--gate", "max_delta_e=nan"],
            ["--regression-gate", "max_delta_e=-inf"],
            ["--regression-gate", "slope:delta_e76=inf"],
        ):
            with self.subTest(bad_args=bad_args):
                err = io.StringIO()
                with mock.patch.object(smoke, "_load_benchmark_module", return_value=None), \
                        contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as ctx:
                    smoke.main(["--check-weights", "--spec", str(spec_path), *bad_args])
                self.assertNotEqual(ctx.exception.code, 0)
                self.assertIn("finite", err.getvalue().lower())

    def test_bundled_weight_checks_case_insensitive_sha_size_and_symlink(self):
        from h3_continuity import weights_manifest

        here = Path(__file__).resolve().parents[1]
        base_manifest = json.loads((here / "h3_continuity" / "weights" / "manifest.json").read_text(encoding="utf-8"))
        fname = "h3_seam_continuity_lora_v1.safetensors"
        spec = {"scene": SCENE, "arms": {"a": {"lora": fname}}}

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            payload = b"synthetic-bundled-weight-bytes"
            weight_fp = tmp_dir / fname
            weight_fp.write_bytes(payload)
            digest_upper = weights_manifest.sha256_file(weight_fp).upper()

            # Uppercase SHA-256 and exact size_bytes succeed
            m_upper = json.loads(json.dumps(base_manifest))
            m_upper["artifacts"][fname]["sha256"] = digest_upper
            m_upper["artifacts"][fname]["size_bytes"] = len(payload)
            mp = tmp_dir / "manifest.json"
            mp.write_text(json.dumps(m_upper), encoding="utf-8")
            report = smoke.validate_spec_weights(spec, manifest_path=mp, root=here)
            self.assertTrue(report["ok"])
            self.assertEqual(report["weights"][0]["status"], "verified")

            # size_bytes mismatch fails with ValueError
            m_bad_size = json.loads(json.dumps(m_upper))
            m_bad_size["artifacts"][fname]["size_bytes"] = len(payload) + 1
            mp_bad_size = tmp_dir / "manifest_bad_size.json"
            mp_bad_size.write_text(json.dumps(m_bad_size), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Size mismatch"):
                smoke.validate_spec_weights(spec, manifest_path=mp_bad_size, root=here)

            # Symlinked bundled weight is rejected with ValueError (skip symlink creation on hosts without privilege)
            outside = tmp_dir / "outside_target.safetensors"
            outside.write_bytes(payload)
            sym_dir = tmp_dir / "sym_weights"
            sym_dir.mkdir()
            try:
                (sym_dir / fname).symlink_to(outside)
            except OSError:
                pass
            else:
                mp_sym = sym_dir / "manifest.json"
                mp_sym.write_text(json.dumps(m_upper), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "symlink"):
                    smoke.validate_spec_weights(spec, manifest_path=mp_sym, root=here)

    def test_bundled_weight_containment_and_mocked_symlink_junction_rejection(self):
        from types import SimpleNamespace
        from unittest import mock
        from h3_continuity import weights_manifest

        payload = b"synthetic-bundled-weight-bytes"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            outside = tmp_dir / "outside.safetensors"
            outside.write_bytes(payload)
            entry = {
                "size_bytes": len(payload),
                "sha256": weights_manifest.sha256_file(outside),
            }

            # Empty and absolute filenames are rejected before is_file()
            for bad_name in ("", "   ", str(outside), "/abs/weight.safetensors", "C:\\abs\\weight.safetensors"):
                with self.subTest(bad_name=bad_name):
                    with self.assertRaises(ValueError):
                        weights_manifest.verify_bundled_weight_entry(bad_name, entry, weights_dir=tmp_dir / "w")

            # Traversal via ../ escapes existing weights_dir with ValueError (not FileNotFoundError)
            existing_w = tmp_dir / "existing_weights"
            existing_w.mkdir()
            with self.assertRaisesRegex(ValueError, "escapes weights_dir"):
                weights_manifest.verify_bundled_weight_entry("../outside.safetensors", entry, weights_dir=existing_w)

            # Traversal via ../ escapes nonexistent weights_dir with ValueError (even when target exists outside)
            nonexistent_w = tmp_dir / "nonexistent_weights"
            with self.assertRaisesRegex(ValueError, "escapes weights_dir"):
                weights_manifest.verify_bundled_weight_entry("../outside.safetensors", entry, weights_dir=nonexistent_w)

            # Non-escaping missing file in nonexistent weights_dir still raises FileNotFoundError
            with self.assertRaises(FileNotFoundError):
                weights_manifest.verify_bundled_weight_entry("missing.safetensors", entry, weights_dir=nonexistent_w)

            # Cross-drive os.path.commonpath ValueError raises ValueError("escapes weights_dir")
            with mock.patch("os.path.commonpath", side_effect=ValueError("Paths don't have the same drive")):
                with self.assertRaisesRegex(ValueError, "escapes weights_dir"):
                    weights_manifest.verify_bundled_weight_entry("valid.safetensors", entry, weights_dir=existing_w)

            # Non-privileged mocked symlink/junction rejection on leaf and intermediate directory
            nested_dir = existing_w / "sub"
            nested_dir.mkdir()
            nested_file = nested_dir / "model.safetensors"
            nested_file.write_bytes(payload)

            with mock.patch.object(Path, "is_symlink", autospec=True, side_effect=lambda p: p == nested_file):
                with self.assertRaisesRegex(ValueError, "symlink or junction"):
                    weights_manifest.verify_bundled_weight_entry("sub/model.safetensors", entry, weights_dir=existing_w)

            # Windows NTFS junction / reparse point (st_file_attributes & 0x400) on intermediate directory
            real_lstat = os.lstat

            def fake_lstat(p):
                real_st = real_lstat(p)
                if Path(p) == nested_dir:
                    return SimpleNamespace(
                        st_mode=real_st.st_mode,
                        st_file_attributes=0x400,
                        st_reparse_tag=0,
                    )
                return real_st

            with mock.patch("os.lstat", side_effect=fake_lstat):
                with self.assertRaisesRegex(ValueError, "symlink or junction"):
                    weights_manifest.verify_bundled_weight_entry("sub/model.safetensors", entry, weights_dir=existing_w)

    def test_sha256_file_caching_semantics_and_strict_hex_regex(self):
        import hashlib
        from types import SimpleNamespace
        from unittest import mock
        from h3_continuity import weights_manifest

        weights_manifest.clear_caches()
        self.addCleanup(weights_manifest.clear_caches)

        valid_hex = "a" * 64
        self.assertIsNotNone(weights_manifest.SHA256_HEX_RE.match(valid_hex))
        self.assertIsNone(weights_manifest.SHA256_HEX_RE.match(valid_hex + "\n"))

        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "artifact.safetensors"
            fp.write_bytes(b"hello-world")
            expected = hashlib.sha256(b"hello-world").hexdigest()

            real_sha256 = hashlib.sha256
            with mock.patch.object(weights_manifest.hashlib, "sha256", wraps=real_sha256) as spy:
                # Default sha256_file is uncached (fresh disk read each call)
                self.assertEqual(weights_manifest.sha256_file(fp), expected)
                self.assertEqual(weights_manifest.sha256_file(fp), expected)
                self.assertEqual(spy.call_count, 2)

                # sha256_file(use_cache=True) delegates to file_sha256 and caches
                self.assertEqual(weights_manifest.sha256_file(fp, use_cache=True), expected)
                self.assertEqual(weights_manifest.sha256_file(fp, use_cache=True), expected)
                self.assertEqual(spy.call_count, 3)

            # Simulate Windows Python 3.12+ where os.fstat().st_ctime_ns differs from os.stat().st_ctime_ns:
            # both file_sha256 and _load_manifest_cached must still hit their caches on the second call.
            weights_manifest.clear_caches()
            real_fstat = os.fstat

            def windows_like_fstat(fd):
                fst = real_fstat(fd)
                return SimpleNamespace(
                    st_mtime_ns=fst.st_mtime_ns,
                    st_ctime_ns=fst.st_ctime_ns - 5_000_000_000,
                    st_size=fst.st_size,
                    st_ino=fst.st_ino,
                )

            manifest_fp = Path(tmp) / "manifest.json"
            manifest_fp.write_text(json.dumps({"manifest_version": 1, "artifacts": {}}), encoding="utf-8")
            with mock.patch("os.fstat", side_effect=windows_like_fstat):
                with mock.patch.object(weights_manifest.hashlib, "sha256", wraps=real_sha256) as spy_win:
                    self.assertEqual(weights_manifest.sha256_file(fp, use_cache=True), expected)
                    self.assertEqual(weights_manifest.sha256_file(fp, use_cache=True), expected)
                    self.assertEqual(spy_win.call_count, 1)

                with mock.patch.object(weights_manifest.json, "loads", wraps=json.loads) as spy_json:
                    self.assertEqual(weights_manifest.load_weights_manifest(manifest_fp)["manifest_version"], 1)
                    self.assertEqual(weights_manifest.load_weights_manifest(manifest_fp)["manifest_version"], 1)
                    self.assertEqual(spy_json.call_count, 1)

            # TOCTOU guard: if fstat reports a different inode/size than post-read stat, skip caching
            weights_manifest.clear_caches()

            def raced_fstat(fd):
                fst = real_fstat(fd)
                return SimpleNamespace(
                    st_mtime_ns=fst.st_mtime_ns,
                    st_ctime_ns=fst.st_ctime_ns,
                    st_size=fst.st_size + 1,
                    st_ino=fst.st_ino,
                )

            with mock.patch("os.fstat", side_effect=raced_fstat):
                self.assertEqual(weights_manifest.file_sha256(fp), expected)
                self.assertEqual(len(weights_manifest._SHA256_CACHE), 0)

    def test_pure_stdlib_ast_import_guardrail(self):
        import ast

        here = Path(__file__).resolve().parents[1]
        forbidden = {"numpy", "torch", "yaml", "safetensors"}
        targets = (
            here / "h3_continuity" / "weights_manifest.py",
            here / "h3_continuity" / "benchmark_gates.py",
            here / "tools" / "smoke.py",
        )
        for path in targets:
            with self.subTest(path=str(path.relative_to(here))):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertNotIn(alias.name.split(".")[0], forbidden)
                    elif isinstance(node, ast.ImportFrom):
                        mod = (node.module or "").split(".")[0]
                        self.assertNotIn(mod, forbidden)

    def test_external_weight_statuses_and_missing_published_fail_closed(self):
        import contextlib
        import io
        from unittest import mock
        from h3_continuity import weights_manifest

        here = Path(__file__).resolve().parents[1]
        env_without_comfy = {k: v for k, v in os.environ.items() if k != "COMFY_ROOT"}
        fname = "h3_antiburn_universal_v1.safetensors"
        spec = {"scene": SCENE, "arms": {"a": {"lora": fname}}}
        base_manifest = json.loads((here / "h3_continuity" / "weights" / "manifest.json").read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, env_without_comfy, clear=True):
            tmp_dir = Path(tmp)
            ext_dir = tmp_dir / "ext_present"
            ext_dir.mkdir()
            empty_ext_dir = tmp_dir / "ext_empty"
            empty_ext_dir.mkdir()
            ext_file = ext_dir / fname
            ext_file.write_bytes(b"published-external-lora-payload")
            ext_sha = weights_manifest.sha256_file(ext_file).upper()

            pub_manifest = json.loads(json.dumps(base_manifest))
            pub_manifest["artifacts"][fname].update({
                "external_status": "published",
                "size_bytes": ext_file.stat().st_size,
                "sha256": ext_sha,
                "download_url": "https://example.com/h3_antiburn_universal_v1.safetensors",
            })
            mp_pub = tmp_dir / "manifest_pub.json"
            mp_pub.write_text(json.dumps(pub_manifest), encoding="utf-8")

            # Present published external weight -> ok=True, status='verified_local', local_verified=True
            rep_ok = smoke.validate_spec_weights(spec, manifest_path=mp_pub, root=here, external_dir=ext_dir)
            self.assertTrue(rep_ok["ok"])
            self.assertEqual(rep_ok["weights"][0]["status"], "verified_local")
            self.assertTrue(rep_ok["weights"][0]["local_verified"])

            # Metadata-only (no external_dir) -> ok=True, status='published_metadata_only', local_verified=False
            rep_meta = smoke.validate_spec_weights(spec, manifest_path=mp_pub, root=here)
            self.assertTrue(rep_meta["ok"])
            self.assertEqual(rep_meta["weights"][0]["status"], "published_metadata_only")
            self.assertFalse(rep_meta["weights"][0]["local_verified"])

            # Missing published external weight with --external-dir -> ok=False, status='missing_published'
            rep_missing = smoke.validate_spec_weights(
                spec, manifest_path=mp_pub, root=here, external_dir=empty_ext_dir
            )
            self.assertFalse(rep_missing["ok"])
            self.assertEqual(rep_missing["weights"][0]["status"], "missing_published")
            self.assertFalse(rep_missing["weights"][0]["local_verified"])
            self.assertIn("remediation", rep_missing["weights"][0])
            self.assertTrue(rep_missing.get("errors"))

            # Shared helper with raise_on_missing_published=True matches package.py FileNotFoundError contract
            with self.assertRaises(FileNotFoundError) as ctx_pkg:
                weights_manifest.verify_external_weight_entry(
                    fname,
                    pub_manifest["artifacts"][fname],
                    local_path=None,
                    external_dir=empty_ext_dir,
                    require_manifest_hash_for_local=True,
                    raise_on_missing_published=True,
                )
            self.assertIn("missing from external_dir", str(ctx_pkg.exception))

            # Unpublished local unhashed file sets non-empty status
            mp_unpub = tmp_dir / "manifest_unpub.json"
            mp_unpub.write_text(json.dumps(base_manifest), encoding="utf-8")
            rep_unpub_local = smoke.validate_spec_weights(
                spec, manifest_path=mp_unpub, root=here, external_dir=ext_dir
            )
            self.assertTrue(rep_unpub_local["ok"])
            self.assertTrue(rep_unpub_local["weights"][0]["status"])
            self.assertFalse(rep_unpub_local["weights"][0]["local_verified"])

            # CLI exit code is 1 when published external weight is missing from --external-dir
            spec_path = tmp_dir / "pub_spec.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            buf = io.StringIO()
            with mock.patch.object(smoke, "MANIFEST_PATH", mp_pub), contextlib.redirect_stdout(buf):
                rc = smoke.main(["--check-weights", "--spec", str(spec_path), "--external-dir", str(empty_ext_dir)])
            self.assertEqual(rc, 1)
            cli_payload = json.loads(buf.getvalue())
            self.assertFalse(cli_payload["ok"])
            self.assertEqual(cli_payload["weights"][0]["status"], "missing_published")

    def test_extract_typed_weight_references_scans_arm_boxes_lora_overrides(self):
        inline_scene = {
            "timeline": {
                "boxes": [
                    {
                        "id": "s1",
                        "lora_overrides": [
                            {"name": "inline_scene_lora.SAFETENSORS", "strength_model": 0.5, "enabled": True},
                            {"name": "disabled_inline_scene_lora.safetensors", "strength_model": 0.5, "enabled": False},
                        ],
                    }
                ]
            }
        }
        spec = {
            "scene": inline_scene,
            "arms": {
                "clip_override_arm": {
                    "boxes": {
                        "b1": {
                            "lora_overrides": [
                                {"name": "loras/clip_style_a.safetensors", "strength_model": 0.6, "enabled": True},
                                {"name": "disabled_external_lora.safetensors", "strength_model": 0.9, "enabled": False},
                                {"name": "None", "strength_model": 0.5},
                                {"lora_name": "sub\\clip_style_b.SAFETENSORS", "strength_model": 0.4},
                            ]
                        },
                        "b2": {
                            "lora_overrides": ["direct_string_lora.safetensors"],
                        },
                    }
                }
            },
            "matrix": {
                "base_arm": {
                    "boxes": {
                        "b1": {
                            "lora_overrides": [
                                {"name": "matrix_box_lora.safetensors", "strength_model": 0.7}
                            ]
                        }
                    }
                },
                "checkpoints": ["minimax-h3/base_ckpt.SAFETENSORS"],
            },
        }
        typed = smoke.extract_typed_weight_references(spec)
        self.assertEqual(
            typed["managed"],
            [
                "clip_style_a.safetensors",
                "clip_style_b.SAFETENSORS",
                "direct_string_lora.safetensors",
                "inline_scene_lora.SAFETENSORS",
                "matrix_box_lora.safetensors",
            ],
        )
        self.assertEqual(typed["base_checkpoint"], ["base_ckpt.SAFETENSORS"])

        # Disabled external/unregistered LoRA override does not fail validate_spec_weights
        disabled_only_spec = {
            "scene": SCENE,
            "arms": {
                "a": {
                    "boxes": {
                        "b1": {
                            "lora_overrides": [
                                {"name": "unregistered_disabled_lora.safetensors", "strength_model": 0.8, "enabled": False}
                            ]
                        }
                    }
                }
            },
        }
        self.assertEqual(smoke.validate_spec_weights(disabled_only_spec), {"ok": True, "weights": []})

        # validate_spec_weights rejects enabled unregistered LoRA inside arm["boxes"][*]["lora_overrides"]
        bad_spec = {
            "scene": SCENE,
            "arms": {
                "a": {
                    "boxes": {
                        "b1": {
                            "lora_overrides": [{"name": "unregistered_box_lora.safetensors", "strength_model": 0.8}]
                        }
                    }
                }
            },
        }
        with self.assertRaisesRegex(ValueError, "unregistered_box_lora.safetensors"):
            smoke.validate_spec_weights(bad_spec)

    def test_module_invocation_and_direct_script_help_succeed(self):
        import subprocess

        here = Path(__file__).resolve().parents[1]
        for cmd in (
            [sys.executable, "-m", "tools.smoke", "--help"],
            [sys.executable, str(here / "tools" / "smoke.py"), "--help"],
        ):
            with self.subTest(cmd=cmd):
                proc = subprocess.run(
                    cmd,
                    cwd=str(here),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, msg=proc.stderr)
                self.assertIn("--spec", proc.stdout)
                self.assertIn("--check-weights", proc.stdout)

    def test_external_scene_string_paths_are_scanned_for_lora_overrides(self):
        here = Path(__file__).resolve().parents[1]
        manifest_path = here / "h3_continuity" / "weights" / "manifest.json"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            scenes_dir = tmp_dir / "scenes"
            scenes_dir.mkdir()

            rel_scene_path = scenes_dir / "rel_scene.json"
            rel_scene_path.write_text(
                json.dumps(
                    {
                        "timeline": {
                            "boxes": [
                                {
                                    "id": "b1",
                                    "lora_overrides": [
                                        {
                                            "name": "loras/rel_enabled_lora.safetensors",
                                            "strength_model": 0.6,
                                            "enabled": True,
                                        },
                                        {
                                            "name": "rel_disabled_lora.safetensors",
                                            "strength_model": 0.8,
                                            "enabled": False,
                                        },
                                        {
                                            "lora_name": "sub\\rel_alt_lora.SAFETENSORS",
                                            "strength_model": 0.4,
                                        },
                                    ],
                                },
                                {
                                    "id": "b2",
                                    "lora_overrides": ["rel_string_lora.safetensors"],
                                },
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )
            rel_spec = {"scene": "scenes/rel_scene.json", "arms": {"base": {}}}
            typed_rel = smoke.extract_typed_weight_references(rel_spec, root=tmp_dir)
            self.assertEqual(
                typed_rel["managed"],
                [
                    "rel_alt_lora.SAFETENSORS",
                    "rel_enabled_lora.safetensors",
                    "rel_string_lora.safetensors",
                ],
            )
            self.assertEqual(typed_rel["base_checkpoint"], [])
            self.assertEqual(
                smoke.extract_weight_references(rel_spec, root=tmp_dir),
                [
                    "rel_alt_lora.SAFETENSORS",
                    "rel_enabled_lora.safetensors",
                    "rel_string_lora.safetensors",
                ],
            )
            with self.assertRaisesRegex(ValueError, "rel_alt_lora.SAFETENSORS"):
                smoke.validate_spec_weights(rel_spec, manifest_path=manifest_path, root=tmp_dir)

            abs_scene_path = tmp_dir / "abs_scene.json"
            abs_scene_path.write_text(
                json.dumps(
                    {
                        "timeline": {
                            "boxes": [
                                {
                                    "id": "b1",
                                    "lora_overrides": [
                                        {
                                            "name": "unregistered_abs_lora.safetensors",
                                            "strength_model": 0.5,
                                            "enabled": True,
                                        },
                                        {
                                            "name": "disabled_abs_lora.safetensors",
                                            "strength_model": 0.5,
                                            "enabled": False,
                                        },
                                    ],
                                }
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )
            abs_spec = {"scene": str(abs_scene_path), "arms": {"base": {}}}
            self.assertEqual(
                smoke.extract_typed_weight_references(abs_spec),
                {"managed": ["unregistered_abs_lora.safetensors"], "base_checkpoint": []},
            )
            self.assertEqual(
                smoke.extract_weight_references(abs_spec),
                ["unregistered_abs_lora.safetensors"],
            )
            with self.assertRaisesRegex(ValueError, "unregistered_abs_lora.safetensors"):
                smoke.validate_spec_weights(abs_spec, manifest_path=manifest_path, root=here)

            disabled_scene_path = scenes_dir / "disabled_only.json"
            disabled_scene_path.write_text(
                json.dumps(
                    {
                        "timeline": {
                            "boxes": [
                                {
                                    "id": "b1",
                                    "lora_overrides": [
                                        {
                                            "name": "unregistered_disabled_scene_lora.safetensors",
                                            "strength_model": 0.5,
                                            "enabled": False,
                                        }
                                    ],
                                }
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )
            disabled_spec = {"scene": "scenes/disabled_only.json", "arms": {"base": {}}}
            self.assertEqual(
                smoke.validate_spec_weights(disabled_spec, manifest_path=manifest_path, root=tmp_dir),
                {"ok": True, "weights": []},
            )

            non_dict_scene_path = scenes_dir / "non_dict.json"
            non_dict_scene_path.write_text(json.dumps(["not", "a", "dict"]), encoding="utf-8")
            non_dict_spec = {"scene": "scenes/non_dict.json", "arms": {"base": {}}}
            self.assertEqual(
                smoke.extract_typed_weight_references(non_dict_spec, root=tmp_dir),
                {"managed": [], "base_checkpoint": []},
            )
            self.assertEqual(
                smoke.validate_spec_weights(non_dict_spec, manifest_path=manifest_path, root=tmp_dir),
                {"ok": True, "weights": []},
            )

            missing_spec = {"scene": "scenes/does_not_exist.json", "arms": {"base": {}}}
            with self.assertRaises(FileNotFoundError):
                smoke.extract_typed_weight_references(missing_spec, root=tmp_dir)
            with self.assertRaises(FileNotFoundError):
                smoke.extract_weight_references(missing_spec, root=tmp_dir)
            with self.assertRaises(FileNotFoundError):
                smoke.validate_spec_weights(missing_spec, manifest_path=manifest_path, root=tmp_dir)

            no_scene_spec = {"arms": {"base": {}}}
            self.assertEqual(
                smoke.extract_typed_weight_references(no_scene_spec, root=tmp_dir),
                {"managed": [], "base_checkpoint": []},
            )
            self.assertEqual(
                smoke.validate_spec_weights(no_scene_spec, manifest_path=manifest_path, root=tmp_dir),
                {"ok": True, "weights": []},
            )


class ImplicitBundledWeightsTest(unittest.TestCase):
    SEAM_LORA = "h3_seam_continuity_lora_v1.safetensors"
    SEAM_ADAPTER = "h3_seam_transition_adapter_v1.safetensors"
    VAE_CALIBRATOR = "h3_vae_roundtrip_calibrator_v1.safetensors"

    def test_all_eight_continuity_nodes_resolve_three_default_bundled_weights(self):
        spec = {
            "scene": SCENE,
            "arms": {
                "all_eight": {
                    "graph": {
                        "cm": {
                            "class_type": "H3C_ContinuationModel",
                            "inputs": {"seam_lora_strength": 0.6},
                        },
                        "router": {
                            "class_type": "H3C_ClipLoraRouter",
                            "inputs": {"seam_lora_strength": 0.5},
                        },
                        "prot": {
                            "class_type": "H3C_ContinuityProtection",
                            "inputs": {"enabled": True, "seam_adapter_strength": 0.4},
                        },
                        "decode": {
                            "class_type": "H3C_ContextAVDecode",
                            "inputs": {"vae_calibrator_strength": 0.7},
                        },
                        "export": {
                            "class_type": "H3C_ExportContinuousLatent",
                            "inputs": {"vae_calibrator_strength": 0.8},
                        },
                        "tl": {
                            "class_type": "H3C_Timeline",
                            "inputs": {"timeline": json.dumps({"vae_calibrator_strength": 0.5})},
                        },
                        "learned": {
                            "class_type": "H3C_LearnedContinuity",
                            "inputs": {
                                "enable_vae_calibrator": True,
                                "enable_seam_lora": True,
                            },
                        },
                        "polish": {
                            "class_type": "H3C_SeamLatentPolish",
                            "inputs": {"enable_seam_adapter": True},
                        },
                    }
                }
            },
        }
        typed = smoke.extract_typed_weight_references(spec)
        self.assertEqual(
            typed["managed"],
            sorted([self.SEAM_LORA, self.SEAM_ADAPTER, self.VAE_CALIBRATOR]),
        )
        self.assertEqual(typed["base_checkpoint"], [])

        # Passes against the real bundled manifest
        report = smoke.validate_spec_weights(spec)
        self.assertTrue(report["ok"])
        self.assertEqual(
            sorted(w["filename"] for w in report["weights"]),
            sorted([self.SEAM_LORA, self.SEAM_ADAPTER, self.VAE_CALIBRATOR]),
        )
        self.assertTrue(all(w["status"] == "verified" for w in report["weights"]))

    def test_each_continuity_node_resolves_across_graph_patches_and_selectors(self):
        cases = [
            (
                "H3C_ContinuationModel graph",
                {"graph": {"n": {"class_type": "H3C_ContinuationModel", "inputs": {"seam_lora_strength": 0.5}}}},
                [self.SEAM_LORA],
            ),
            (
                "H3C_ContinuationModel $select",
                {"graph": {"$select:class_type=H3C_ContinuationModel": {"inputs": {"seam_lora_strength": 0.5}}}},
                [self.SEAM_LORA],
            ),
            (
                "H3C_ClipLoraRouter graph_patches set_inputs",
                {
                    "graph_patches": [
                        {
                            "op": "set_inputs",
                            "select": {"class_type": "H3C_ClipLoraRouter"},
                            "inputs": {"seam_lora_strength": 0.35},
                        }
                    ]
                },
                [self.SEAM_LORA],
            ),
            (
                "H3C_ContinuityProtection graph_patches add_node",
                {
                    "graph_patches": [
                        {
                            "op": "add_node",
                            "id": "p1",
                            "class_type": "H3C_ContinuityProtection",
                            "inputs": {"seam_adapter_strength": 0.5},
                        }
                    ]
                },
                [self.SEAM_ADAPTER],
            ),
            (
                "H3C_ContextAVDecode graph_patches set_inputs (deprecated calibrator ignored)",
                {
                    "graph_patches": [
                        {
                            "op": "set_inputs",
                            "select": {"class_type": "H3C_ContextAVDecode"},
                            "inputs": {"vae_calibrator_strength": 0.4},
                        }
                    ]
                },
                [],
            ),
            (
                "H3C_ExportContinuousLatent $select (deprecated calibrator ignored)",
                {"graph": {"$select:class_type=H3C_ExportContinuousLatent": {"inputs": {"vae_calibrator_strength": 0.4}}}},
                [],
            ),
            (
                "H3C_Timeline $select:role=timeline json",
                {
                    "graph": {
                        "$select:role=timeline": {
                            "inputs": {"timeline": json.dumps({"vae_calibrator_strength": 0.4})}
                        }
                    }
                },
                [self.VAE_CALIBRATOR],
            ),
            (
                "H3C_Timeline graph_patches role=timeline direct field",
                {
                    "graph_patches": [
                        {
                            "op": "set_inputs",
                            "select": {"role": "timeline"},
                            "inputs": {"vae_calibrator_strength": 0.4},
                        }
                    ]
                },
                [self.VAE_CALIBRATOR],
            ),
            (
                "H3C_LearnedContinuity partial node without vae link",
                {
                    "graph": {
                        "lc": {
                            "class_type": "H3C_LearnedContinuity",
                            "inputs": {"enable_vae_calibrator": True, "enable_seam_lora": False},
                        }
                    }
                },
                [self.VAE_CALIBRATOR],
            ),
            (
                "H3C_LearnedContinuity with $link vae and seam_lora only",
                {
                    "graph": {
                        "lc": {
                            "class_type": "H3C_LearnedContinuity",
                            "inputs": {
                                "vae": {"$link": {"role": "video_vae", "input": "vae"}},
                                "enable_vae_calibrator": False,
                                "enable_seam_lora": True,
                            },
                        }
                    }
                },
                [self.SEAM_LORA],
            ),
            (
                "H3C_SeamLatentPolish add_node default inputs",
                {
                    "graph_patches": [
                        {
                            "op": "add_node",
                            "id": "polish",
                            "class_type": "H3C_SeamLatentPolish",
                        }
                    ]
                },
                [self.SEAM_ADAPTER],
            ),
        ]
        for label, arm_patch, expected in cases:
            with self.subTest(label=label):
                spec = {"scene": SCENE, "arms": {"a": arm_patch}}
                typed = smoke.extract_typed_weight_references(spec)
                self.assertEqual(typed["managed"], expected)
                self.assertEqual(typed["base_checkpoint"], [])

    def test_timeline_and_settings_fields_resolve_through_h3c_timeline(self):
        # scene["timeline"]
        scene_tl = copy.deepcopy(SCENE)
        scene_tl["timeline"]["vae_calibrator_strength"] = 0.5
        self.assertEqual(
            smoke.extract_typed_weight_references({"scene": scene_tl, "arms": {"a": {}}})["managed"],
            [self.VAE_CALIBRATOR],
        )
        # arm overrides scene["timeline"] back to 0.0
        self.assertEqual(
            smoke.extract_typed_weight_references(
                {
                    "scene": scene_tl,
                    "arms": {
                        "off": {"timeline": {"vae_calibrator_strength": 0.0}},
                        "on": {},
                    },
                },
                arms=["off"],
            )["managed"],
            [],
        )
        self.assertEqual(
            smoke.extract_typed_weight_references(
                {
                    "scene": scene_tl,
                    "arms": {
                        "off": {"timeline": {"vae_calibrator_strength": 0.0}},
                        "on": {},
                    },
                },
                arms=["on"],
            )["managed"],
            [self.VAE_CALIBRATOR],
        )

        # arm["timeline"]
        self.assertEqual(
            smoke.extract_typed_weight_references(
                {"scene": SCENE, "arms": {"a": {"timeline": {"vae_calibrator_strength": 0.6}}}}
            )["managed"],
            [self.VAE_CALIBRATOR],
        )

        # scene["settings"]
        scene_settings = copy.deepcopy(SCENE)
        scene_settings["settings"]["vae_calibrator_strength"] = 0.4
        self.assertEqual(
            smoke.extract_typed_weight_references({"scene": scene_settings, "arms": {"a": {}}})["managed"],
            [self.VAE_CALIBRATOR],
        )

        # arm["settings"]
        self.assertEqual(
            smoke.extract_typed_weight_references(
                {"scene": SCENE, "arms": {"a": {"settings": {"vae_calibrator_strength": 0.3}}}}
            )["managed"],
            [self.VAE_CALIBRATOR],
        )

    def test_zero_negative_strengths_and_disabled_toggles_produce_no_weights(self):
        spec = {
            "scene": SCENE,
            "arms": {
                "inactive": {
                    "timeline": {"vae_calibrator_strength": 0.0},
                    "settings": {"vae_calibrator_strength": -0.2},
                    "graph": {
                        "cm_zero": {
                            "class_type": "H3C_ContinuationModel",
                            "inputs": {"seam_lora_strength": 0.0},
                        },
                        "cm_neg": {
                            "class_type": "H3C_ContinuationModel",
                            "inputs": {"seam_lora_strength": -0.5},
                        },
                        "router_zero": {
                            "class_type": "H3C_ClipLoraRouter",
                            "inputs": {"seam_lora_strength": 0.0},
                        },
                        "prot_disabled": {
                            "class_type": "H3C_ContinuityProtection",
                            "inputs": {"enabled": False, "seam_adapter_strength": 0.8},
                        },
                        "decode_zero": {
                            "class_type": "H3C_ContextAVDecode",
                            "inputs": {"vae_calibrator_strength": 0.0},
                        },
                        "export_neg": {
                            "class_type": "H3C_ExportContinuousLatent",
                            "inputs": {"vae_calibrator_strength": -0.1},
                        },
                        "learned_off": {
                            "class_type": "H3C_LearnedContinuity",
                            "inputs": {
                                "enable_vae_calibrator": False,
                                "calibrator_weights": "custom_disabled_cal.safetensors",
                                "enable_seam_lora": False,
                                "lora_weights": "custom_disabled_lora.safetensors",
                            },
                        },
                        "learned_zero": {
                            "class_type": "H3C_LearnedContinuity",
                            "inputs": {
                                "enable_vae_calibrator": True,
                                "calibrator_blend": 0.0,
                                "enable_seam_lora": True,
                                "seam_lora_strength": 0.0,
                            },
                        },
                        "polish_off": {
                            "class_type": "H3C_SeamLatentPolish",
                            "inputs": {
                                "enable_seam_adapter": False,
                                "adapter_weights": "custom_disabled_adapter.safetensors",
                            },
                        },
                        "polish_zero": {
                            "class_type": "H3C_SeamLatentPolish",
                            "inputs": {
                                "enable_seam_adapter": True,
                                "seam_adapter_strength": 0.0,
                            },
                        },
                    },
                }
            },
        }
        typed = smoke.extract_typed_weight_references(spec)
        self.assertEqual(typed, {"managed": [], "base_checkpoint": []})
        self.assertEqual(smoke.validate_spec_weights(spec), {"ok": True, "weights": []})

    def test_selectable_weight_overrides_and_blank_fallbacks(self):
        spec_custom = {
            "scene": SCENE,
            "arms": {
                "custom": {
                    "graph": {
                        "lc": {
                            "class_type": "H3C_LearnedContinuity",
                            "inputs": {
                                "enable_vae_calibrator": True,
                                "calibrator_weights": "custom_cal.safetensors",
                                "enable_seam_lora": True,
                                "lora_weights": "custom_lora.safetensors",
                            },
                        },
                        "polish": {
                            "class_type": "H3C_SeamLatentPolish",
                            "inputs": {
                                "enable_seam_adapter": True,
                                "adapter_weights": "custom_adapter.safetensors",
                            },
                        },
                    }
                }
            },
        }
        self.assertEqual(
            smoke.extract_typed_weight_references(spec_custom)["managed"],
            ["custom_adapter.safetensors", "custom_cal.safetensors", "custom_lora.safetensors"],
        )

        spec_blank = {
            "scene": SCENE,
            "arms": {
                "blank": {
                    "graph": {
                        "lc": {
                            "class_type": "H3C_LearnedContinuity",
                            "inputs": {
                                "enable_vae_calibrator": True,
                                "calibrator_weights": "   ",
                                "enable_seam_lora": True,
                                "lora_weights": "",
                            },
                        },
                        "polish": {
                            "class_type": "H3C_SeamLatentPolish",
                            "inputs": {
                                "enable_seam_adapter": True,
                                "adapter_weights": "",
                            },
                        },
                    }
                }
            },
        }
        self.assertEqual(
            smoke.extract_typed_weight_references(spec_blank)["managed"],
            sorted([self.SEAM_LORA, self.SEAM_ADAPTER, self.VAE_CALIBRATOR]),
        )

    def test_invalid_continuity_weight_inputs_fail_closed(self):
        import subprocess

        here = Path(__file__).resolve().parents[1]
        invalid_cases = [
            (
                "subdir_posix",
                "H3C_LearnedContinuity",
                "calibrator_weights",
                "weights/custom_cal.safetensors",
                {
                    "enable_vae_calibrator": True,
                    "calibrator_weights": "weights/custom_cal.safetensors",
                    "enable_seam_lora": False,
                },
            ),
            (
                "subdir_windows",
                "H3C_LearnedContinuity",
                "lora_weights",
                "sub\\custom_lora.safetensors",
                {
                    "enable_vae_calibrator": False,
                    "enable_seam_lora": True,
                    "lora_weights": "sub\\custom_lora.safetensors",
                },
            ),
            (
                "traversal_posix",
                "H3C_LearnedContinuity",
                "calibrator_weights",
                "../evil.safetensors",
                {
                    "enable_vae_calibrator": True,
                    "calibrator_weights": "../evil.safetensors",
                    "enable_seam_lora": False,
                },
            ),
            (
                "traversal_windows",
                "H3C_SeamLatentPolish",
                "adapter_weights",
                "..\\evil.safetensors",
                {
                    "enable_seam_adapter": True,
                    "adapter_weights": "..\\evil.safetensors",
                },
            ),
            (
                "non_safetensors_calibrator",
                "H3C_LearnedContinuity",
                "calibrator_weights",
                "custom_cal.pt",
                {
                    "enable_vae_calibrator": True,
                    "calibrator_weights": "custom_cal.pt",
                    "enable_seam_lora": False,
                },
            ),
            (
                "non_safetensors_adapter",
                "H3C_SeamLatentPolish",
                "adapter_weights",
                "custom_adapter.ckpt",
                {
                    "enable_seam_adapter": True,
                    "adapter_weights": "custom_adapter.ckpt",
                },
            ),
            (
                "wrong_manifest_kind_calibrator",
                "H3C_LearnedContinuity",
                "calibrator_weights",
                self.SEAM_ADAPTER,
                {
                    "enable_vae_calibrator": True,
                    "calibrator_weights": self.SEAM_ADAPTER,
                    "enable_seam_lora": False,
                },
            ),
            (
                "wrong_manifest_kind_lora",
                "H3C_LearnedContinuity",
                "lora_weights",
                self.VAE_CALIBRATOR,
                {
                    "enable_vae_calibrator": False,
                    "enable_seam_lora": True,
                    "lora_weights": self.VAE_CALIBRATOR,
                },
            ),
            (
                "wrong_manifest_kind_adapter",
                "H3C_SeamLatentPolish",
                "adapter_weights",
                self.SEAM_LORA,
                {
                    "enable_seam_adapter": True,
                    "adapter_weights": self.SEAM_LORA,
                },
            ),
            (
                "scene_memory_lora_traversal",
                "H3C_SceneMemoryLoRA",
                "lora_path",
                "../evil.safetensors",
                {
                    "enabled": True,
                    "strength": 0.5,
                    "lora_path": "../evil.safetensors",
                },
            ),
            (
                "scene_memory_lora_traversal_windows",
                "H3C_SceneMemoryLoRA",
                "lora_path",
                "sub\\..\\evil.safetensors",
                {
                    "enabled": True,
                    "strength": 0.5,
                    "lora_path": "sub\\..\\evil.safetensors",
                },
            ),
            (
                "scene_memory_lora_non_safetensors",
                "H3C_SceneMemoryLoRA",
                "lora_path",
                "my_scene_lora.pt",
                {
                    "enabled": True,
                    "strength": 0.5,
                    "lora_path": "my_scene_lora.pt",
                },
            ),
            (
                "scene_memory_lora_null_byte",
                "H3C_SceneMemoryLoRA",
                "lora_path",
                "my_scene\x00.safetensors",
                {
                    "enabled": True,
                    "strength": 0.5,
                    "lora_path": "my_scene\x00.safetensors",
                },
            ),
            (
                "scene_memory_lora_win32_device",
                "H3C_SceneMemoryLoRA",
                "lora_path",
                "\\\\?\\C:\\loras\\evil.safetensors",
                {
                    "enabled": True,
                    "strength": 0.5,
                    "lora_path": "\\\\?\\C:\\loras\\evil.safetensors",
                },
            ),
            (
                "scene_memory_lora_abs_posix",
                "H3C_SceneMemoryLoRA",
                "lora_path",
                "/etc/evil.safetensors",
                {
                    "enabled": True,
                    "strength": 0.5,
                    "lora_path": "/etc/evil.safetensors",
                },
            ),
            (
                "scene_memory_lora_unc",
                "H3C_SceneMemoryLoRA",
                "lora_path",
                "\\\\server\\share\\evil.safetensors",
                {
                    "enabled": True,
                    "strength": 0.5,
                    "lora_path": "\\\\server\\share\\evil.safetensors",
                },
            ),
            (
                "scene_memory_lora_drive",
                "H3C_SceneMemoryLoRA",
                "lora_path",
                "C:\\loras\\evil.safetensors",
                {
                    "enabled": True,
                    "strength": 0.5,
                    "lora_path": "C:\\loras\\evil.safetensors",
                },
            ),
            (
                "scene_memory_lora_non_string",
                "H3C_SceneMemoryLoRA",
                "lora_path",
                123,
                {
                    "enabled": True,
                    "strength": 0.5,
                    "lora_path": 123,
                },
            ),
        ]

        for label, class_type, input_name, bad_val, node_inputs in invalid_cases:
            with self.subTest(case=label):
                spec = {
                    "scene": SCENE,
                    "arms": {
                        "bad": {
                            "graph": {
                                "node1": {
                                    "class_type": class_type,
                                    "inputs": node_inputs,
                                }
                            }
                        }
                    },
                }
                with self.assertRaises(ValueError) as ctx_typed:
                    smoke.extract_typed_weight_references(spec)
                msg = str(ctx_typed.exception)
                self.assertIn(class_type, msg)
                self.assertIn(input_name, msg)
                self.assertIn(repr(bad_val), msg)

                with self.assertRaises(ValueError):
                    smoke.extract_weight_references(spec)
                with self.assertRaises(ValueError):
                    smoke.validate_spec_weights(spec)

        # Also reject invalid weight inputs supplied via graph_patches
        patch_spec = {
            "scene": SCENE,
            "arms": {
                "bad_patch": {
                    "graph_patches": [
                        {
                            "op": "add_node",
                            "id": "lc_patch",
                            "class_type": "H3C_LearnedContinuity",
                            "inputs": {
                                "enable_vae_calibrator": True,
                                "calibrator_weights": "weights/custom_cal.safetensors",
                                "enable_seam_lora": False,
                            },
                        }
                    ]
                }
            },
        }
        with self.assertRaises(ValueError):
            smoke.extract_typed_weight_references(patch_spec)
        with self.assertRaises(ValueError):
            smoke.validate_spec_weights(patch_spec)

        # When settings has a valid value overridden by an invalid timeline JSON value,
        # the error must report the offending timeline JSON value rather than the stale setting.
        timeline_override_spec = {
            "scene": SCENE,
            "arms": {
                "bad_tl": {
                    "settings": {"vae_calibrator_strength": 0.5},
                    "timeline": {"vae_calibrator_strength": "not-a-number"},
                }
            },
        }
        with self.assertRaises(ValueError) as ctx_tl:
            smoke.extract_typed_weight_references(timeline_override_spec)
        tl_msg = str(ctx_tl.exception)
        self.assertIn("H3C_Timeline", tl_msg)
        self.assertIn("vae_calibrator_strength", tl_msg)
        self.assertIn("'not-a-number'", tl_msg)
        self.assertNotIn("0.5", tl_msg)

        # CLI --check-weights must fail closed (non-zero exit code) on each category
        cli_cases = [
            ("subdir", "H3C_LearnedContinuity", {"enable_vae_calibrator": True, "calibrator_weights": "weights/custom_cal.safetensors", "enable_seam_lora": False}),
            ("traversal", "H3C_LearnedContinuity", {"enable_vae_calibrator": True, "calibrator_weights": "../evil.safetensors", "enable_seam_lora": False}),
            ("non_safetensors", "H3C_SeamLatentPolish", {"enable_seam_adapter": True, "adapter_weights": "custom_adapter.pt"}),
            ("wrong_kind", "H3C_LearnedContinuity", {"enable_vae_calibrator": True, "calibrator_weights": self.SEAM_ADAPTER, "enable_seam_lora": False}),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            for label, class_type, node_inputs in cli_cases:
                with self.subTest(cli_case=label):
                    spec_path = tmp_dir / f"invalid_{label}.json"
                    spec_path.write_text(
                        json.dumps(
                            {
                                "scene": SCENE,
                                "arms": {
                                    "bad": {
                                        "graph": {
                                            "n1": {
                                                "class_type": class_type,
                                                "inputs": node_inputs,
                                            }
                                        }
                                    }
                                },
                            }
                        ),
                        encoding="utf-8",
                    )
                    proc = subprocess.run(
                        [sys.executable, str(here / "tools" / "smoke.py"), "--check-weights", "--spec", str(spec_path)],
                        cwd=str(here),
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertNotEqual(proc.returncode, 0, msg=f"CLI unexpectedly passed for {label}: {proc.stdout}")
                    self.assertIn(class_type, proc.stderr)

    def test_inactive_and_linked_continuity_weight_inputs_do_not_fail_closed(self):
        spec = {
            "scene": SCENE,
            "arms": {
                "edge_cases": {
                    "graph": {
                        "lc_disabled": {
                            "class_type": "H3C_LearnedContinuity",
                            "inputs": {
                                "enable_vae_calibrator": False,
                                "calibrator_weights": "../evil.safetensors",
                                "enable_seam_lora": False,
                                "lora_weights": "weights/bad.pt",
                            },
                        },
                        "lc_zero_strength": {
                            "class_type": "H3C_LearnedContinuity",
                            "inputs": {
                                "enable_vae_calibrator": True,
                                "calibrator_blend": 0.0,
                                "calibrator_weights": "../evil.safetensors",
                                "enable_seam_lora": True,
                                "seam_lora_strength": 0.0,
                                "lora_weights": self.VAE_CALIBRATOR,
                            },
                        },
                        "polish_disabled": {
                            "class_type": "H3C_SeamLatentPolish",
                            "inputs": {
                                "enable_seam_adapter": False,
                                "adapter_weights": "sub/bad.ckpt",
                            },
                        },
                        "polish_zero_strength": {
                            "class_type": "H3C_SeamLatentPolish",
                            "inputs": {
                                "enable_seam_adapter": True,
                                "seam_adapter_strength": 0.0,
                                "adapter_weights": self.SEAM_LORA,
                            },
                        },
                        "lc_linked": {
                            "class_type": "H3C_LearnedContinuity",
                            "inputs": {
                                "enable_vae_calibrator": ["10", 0],
                                "calibrator_blend": ["11", 0],
                                "calibrator_weights": ["12", 0],
                                "enable_seam_lora": ["13", 0],
                                "seam_lora_strength": ["14", 0],
                                "lora_weights": ["15", 0],
                            },
                        },
                        "scene_lora_online": {
                            "class_type": "H3C_SceneMemoryLoRA",
                            "inputs": {
                                "enabled": True,
                                "strength": 0.8,
                                "lora_path": "",
                            },
                        },
                        "scene_lora_linked": {
                            "class_type": "H3C_SceneMemoryLoRA",
                            "inputs": {
                                "enabled": True,
                                "strength": 0.8,
                                "lora_path": ["20", 0],
                            },
                        },
                        "scene_lora_disabled_valid_path": {
                            "class_type": "H3C_SceneMemoryLoRA",
                            "inputs": {
                                "enabled": False,
                                "strength": 0.8,
                                "lora_path": "inactive_scene_lora.safetensors",
                            },
                        },
                        "scene_lora_disabled_invalid_path": {
                            "class_type": "H3C_SceneMemoryLoRA",
                            "inputs": {
                                "enabled": False,
                                "strength": 0.8,
                                "lora_path": "../evil.safetensors",
                            },
                        },
                        "scene_lora_zero_strength_valid_path": {
                            "class_type": "H3C_SceneMemoryLoRA",
                            "inputs": {
                                "enabled": True,
                                "strength": 0.0,
                                "lora_path": "zero_strength_scene_lora.safetensors",
                            },
                        },
                        "scene_lora_zero_strength_invalid_path": {
                            "class_type": "H3C_SceneMemoryLoRA",
                            "inputs": {
                                "enabled": True,
                                "strength": 0.0,
                                "lora_path": "../evil.safetensors",
                            },
                        },
                        "lc_selector_links": {
                            "class_type": "H3C_LearnedContinuity",
                            "inputs": {
                                "vae": {"$select": {"role": "vae"}},
                                "enable_vae_calibrator": {"$link": ["30", 0]},
                                "calibrator_blend": [{"$select": {"class_type": "PrimitiveFloat"}}, 0],
                                "calibrator_weights": {"$select": {"class_type": "PrimitiveString"}},
                                "enable_seam_lora": {"$link": ["31", 0]},
                                "seam_lora_strength": {"$select": {"class_type": "PrimitiveFloat"}},
                                "seam_scoped": [{"$select": {"class_type": "PrimitiveBoolean"}}, 0],
                                "lora_weights": {"$link": ["32", 0]},
                            },
                        },
                        "scene_lora_selector_links": {
                            "class_type": "H3C_SceneMemoryLoRA",
                            "inputs": {
                                "enabled": {"$link": ["40", 0]},
                                "strength": [{"$select": {"class_type": "PrimitiveFloat"}}, 0],
                                "lora_path": {"$select": {"class_type": "PrimitiveString"}},
                            },
                        },
                    }
                }
            },
        }
        self.assertEqual(
            smoke.extract_typed_weight_references(spec),
            {"managed": [], "base_checkpoint": []},
        )
        self.assertEqual(smoke.validate_spec_weights(spec), {"ok": True, "weights": []})

        # Smoke selector link markers on H3C_Timeline's timeline input must also normalize
        # to a ComfyUI link (resolving the bundled calibrator rather than failing closed).
        tl_selector_spec = {
            "scene": SCENE,
            "arms": {
                "tl_link": {
                    "graph": {
                        "tl_node": {
                            "class_type": "H3C_Timeline",
                            "inputs": {
                                "timeline": {"$link": ["50", 0]},
                            },
                        },
                        "tl_node_select": {
                            "class_type": "H3C_Timeline",
                            "inputs": {
                                "timeline": [{"$select": {"class_type": "PrimitiveString"}}, 0],
                            },
                        },
                    }
                }
            },
        }
        self.assertEqual(
            smoke.extract_typed_weight_references(tl_selector_spec),
            {"managed": [self.VAE_CALIBRATOR], "base_checkpoint": []},
        )

    def test_scene_memory_lora_host_only_relative_paths_resolve(self):
        spec = {
            "scene": SCENE,
            "arms": {
                "active": {
                    "graph": {
                        "scene_lora_plain": {
                            "class_type": "H3C_SceneMemoryLoRA",
                            "inputs": {
                                "enabled": True,
                                "strength": 0.6,
                                "lora_path": "my_scene_lora.safetensors",
                            },
                        },
                        "scene_lora_subdir": {
                            "class_type": "H3C_SceneMemoryLoRA",
                            "inputs": {
                                "enabled": True,
                                "strength": 0.6,
                                "lora_path": "scenes/angle_b_lora.safetensors",
                            },
                        },
                    }
                }
            },
        }
        self.assertEqual(
            smoke.extract_typed_weight_references(spec),
            {
                "managed": ["angle_b_lora.safetensors", "my_scene_lora.safetensors"],
                "base_checkpoint": [],
            },
        )

    def test_validate_spec_weights_and_cli_fail_on_corrupt_manifest_missing_file_and_missing_recipe(self):
        import subprocess

        here = Path(__file__).resolve().parents[1]
        base_manifest = json.loads((here / "h3_continuity" / "weights" / "manifest.json").read_text(encoding="utf-8"))
        spec = {
            "scene": SCENE,
            "arms": {
                "active": {
                    "graph": {
                        "cm": {
                            "class_type": "H3C_ContinuationModel",
                            "inputs": {"seam_lora_strength": 0.5},
                        },
                        "prot": {
                            "class_type": "H3C_ContinuityProtection",
                            "inputs": {"seam_adapter_strength": 0.5},
                        },
                        "tl": {
                            "class_type": "H3C_Timeline",
                            "inputs": {"timeline": json.dumps({"vae_calibrator_strength": 0.5})},
                        },
                    }
                }
            },
        }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # 1. Missing bundled weight files on disk (manifest in tmp_dir without .safetensors files)
            mp_missing = tmp_dir / "manifest.json"
            mp_missing.write_text(json.dumps(base_manifest), encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                smoke.validate_spec_weights(spec, manifest_path=mp_missing, root=here)

            # 2. Corrupt SHA-256 hash when files exist
            corrupt_dir = tmp_dir / "corrupt"
            corrupt_dir.mkdir()
            for fname in (self.SEAM_LORA, self.SEAM_ADAPTER, self.VAE_CALIBRATOR):
                (corrupt_dir / fname).write_bytes(b"corrupt-payload")
            corrupt_manifest = copy.deepcopy(base_manifest)
            for fname in (self.SEAM_LORA, self.SEAM_ADAPTER, self.VAE_CALIBRATOR):
                corrupt_manifest["artifacts"][fname]["size_bytes"] = len(b"corrupt-payload")
                corrupt_manifest["artifacts"][fname]["sha256"] = "0" * 64
            mp_corrupt = corrupt_dir / "manifest.json"
            mp_corrupt.write_text(json.dumps(corrupt_manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                smoke.validate_spec_weights(spec, manifest_path=mp_corrupt, root=here)

            # 3. Missing training recipe
            bad_recipe_manifest = copy.deepcopy(base_manifest)
            bad_recipe_manifest["artifacts"][self.SEAM_LORA]["recipe"] = "configs/training/does_not_exist.yaml"
            mp_recipe = tmp_dir / "manifest_recipe.json"
            mp_recipe.write_text(json.dumps(bad_recipe_manifest), encoding="utf-8")
            with self.assertRaisesRegex(FileNotFoundError, "missing recipe"):
                smoke.validate_spec_weights(spec, manifest_path=mp_recipe, root=here)

            # 4. CLI --check-weights without --graph passes on real manifest and fails with exit code 1 when invalid
            spec_path = tmp_dir / "implicit_spec.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            proc_ok = subprocess.run(
                [sys.executable, str(here / "tools" / "smoke.py"), "--check-weights", "--spec", str(spec_path)],
                cwd=str(here),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_ok.returncode, 0, msg=proc_ok.stderr)
            payload = json.loads(proc_ok.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(
                sorted(w["filename"] for w in payload["weights"]),
                sorted([self.SEAM_LORA, self.SEAM_ADAPTER, self.VAE_CALIBRATOR]),
            )

            bad_spec_path = tmp_dir / "bad_override_spec.json"
            bad_spec_path.write_text(
                json.dumps(
                    {
                        "scene": SCENE,
                        "arms": {
                            "bad": {
                                "graph": {
                                    "lc": {
                                        "class_type": "H3C_LearnedContinuity",
                                        "inputs": {
                                            "enable_vae_calibrator": True,
                                            "calibrator_weights": "unregistered_calibrator.safetensors",
                                        },
                                    }
                                }
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            proc_fail = subprocess.run(
                [sys.executable, str(here / "tools" / "smoke.py"), "--check-weights", "--spec", str(bad_spec_path)],
                cwd=str(here),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_fail.returncode, 1)

    def test_existing_smoke_specs_do_not_falsely_flag_continuation_model(self):
        here = Path(__file__).resolve().parents[1]
        for spec_name in ("s1_phase2.json", "s1_antiburn03.json"):
            with self.subTest(spec_name=spec_name):
                spec_path = here / "examples" / "prefixstream_scenes" / "smoke" / spec_name
                spec = json.loads(spec_path.read_text(encoding="utf-8"))
                typed = smoke.extract_typed_weight_references(spec, root=here)
                self.assertNotIn(self.SEAM_LORA, typed["managed"])
                self.assertNotIn(self.SEAM_ADAPTER, typed["managed"])
                self.assertNotIn(self.VAE_CALIBRATOR, typed["managed"])
                self.assertEqual(typed["managed"], ["h3_antiburn_universal_v1.safetensors"])

    def test_arm_filtering_scopes_implicit_bundled_weights(self):
        spec = {
            "scene": SCENE,
            "arms": {
                "base": {
                    "graph": {
                        "cm": {
                            "class_type": "H3C_ContinuationModel",
                            "inputs": {"seam_lora_strength": 0.0},
                        }
                    }
                },
                "lora_arm": {
                    "graph": {
                        "cm": {
                            "class_type": "H3C_ContinuationModel",
                            "inputs": {"seam_lora_strength": 0.5},
                        }
                    }
                },
                "cal_arm": {
                    "timeline": {"vae_calibrator_strength": 0.5},
                },
            },
        }
        self.assertEqual(smoke.extract_typed_weight_references(spec, arms=["base"])["managed"], [])
        self.assertEqual(smoke.extract_typed_weight_references(spec, arms=["lora_arm"])["managed"], [self.SEAM_LORA])
        self.assertEqual(smoke.extract_typed_weight_references(spec, arms=["cal_arm"])["managed"], [self.VAE_CALIBRATOR])
        self.assertEqual(
            smoke.extract_typed_weight_references(spec)["managed"],
            sorted([self.SEAM_LORA, self.VAE_CALIBRATOR]),
        )

    def test_new_node_weight_spec_automatically_extends_smoke_detection(self):
        from unittest import mock
        from h3_continuity import continuity_resolution

        synthetic_spec = (
            continuity_resolution.NodeWeightSpec(
                kind="seam_adapter",
                node_id="H3C_FutureContinuityNode",
                strength_input="future_strength",
                default_strength=0.0,
            ),
        )
        spec = {
            "scene": SCENE,
            "arms": {
                "future": {
                    "graph": {
                        "fn": {
                            "class_type": "H3C_FutureContinuityNode",
                            "inputs": {"future_strength": 0.4},
                        }
                    }
                }
            },
        }
        with mock.patch.dict(
            continuity_resolution.NODE_WEIGHT_SPECS,
            {"H3C_FutureContinuityNode": synthetic_spec},
            clear=False,
        ):
            typed = smoke.extract_typed_weight_references(spec)
        self.assertEqual(typed["managed"], [self.SEAM_ADAPTER])


if __name__ == "__main__":
    unittest.main()
