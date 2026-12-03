import json
import unittest
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import nodes  # noqa: E402

from h3_continuity import image_recipe, ph3_image_nodes as ph3, still_prompt_preparation, stills, timeline  # noqa: E402

FILES = {"diffusion_models": ["p-h3-image_int8_convrot.safetensors"],
         "text_encoders": ["p-h3-image_text_encoder_bf16.safetensors"], "vae": ["p-h3-image_vae_int8_convrot.safetensors"]}
NODE = "5"


def at(input):
    return {"node": NODE, "input": input}


def recipe():
    """What web/h3c_stills.mjs captureRecipe returns for the node."""
    return {"version": 2, "adapter": "pixels", "label": "P-H3-Image", "reference_limit": 8, "reference_label": "<Picture {index}>",
            "output": [NODE, 0],
            "bindings": {"prompt": at("prompt"), "instruction": at("instruction"), "seed": at("seed"),
                         "size": {"width": [at("width")], "height": [at("height")]},
                         "references": [at(f"images.image_{i}") for i in range(1, 9)]}}


def workflow():
    return {"api": {NODE: {"class_type": "H3C_PH3ImageStill", "inputs": {
        "diffusion_model": "p-h3-image_int8_convrot.safetensors", "text_encoder": "p-h3-image_text_encoder_bf16.safetensors",
        "vae": "p-h3-image_vae_int8_convrot.safetensors", "prompt": "", "instruction": "", "seed": 1, "width": 1024,
        "height": 576, "prompt_upsampler": "off"}}}}


def reference(slot, roles, digest):
    return {"slot": slot, "roles": roles, "sha256": digest, "file": {"type": "input", "filename": slot + ".png"}}


def prepare(references=(), **request):
    body = {"request_id": "r1", "box": "b1", "target": {"kind": "first"}, "prompt": "She pours coffee.", "seed": 42,
            "size": {"width": 1280, "height": 704}, "frame": 0, **request}
    with mock.patch("folder_paths.get_filename_list", lambda folder: list(FILES.get(folder, []))), \
         mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"H3C_PH3ImageStill": ph3.H3C_PH3ImageStill}):
        return image_recipe.prepare(recipe(), workflow(), body, list(references))


class PrepareTest(unittest.TestCase):
    def test_still_graph_keeps_only_two_of_ten_connected_recipe_pictures(self):
        saved = workflow()
        made = recipe()
        made['reference_limit'] = 10
        made['bindings']['references'] = [at(f'images.image_{n}') for n in range(1, 11)]
        for n in range(1, 11):
            saved['api'][f'picture{n}'] = {'class_type': 'IndependentImage', 'inputs': {}}
            saved['api'][NODE]['inputs'][f'images.image_{n}'] = [f'picture{n}', 0]
        document = {'boxes': [{'id': 'b1', 'frames': 96, 'prompt':
                     '[Shot 1] Use @still2 and @still7.\n[Shot 2] At 0:02.000, use @still9.'}]}
        body = dict(name='shot-reference-test', box='b1', target={'kind': 'first'},
                    timeline=json.dumps(document), workflow=saved, recipe=made)
        with mock.patch.object(image_recipe, '_image_port', return_value=False):
            result = stills.prepare(body)
        self.assertTrue(result.get('ok'), result)
        self.assertEqual([ref['slot'] for ref in result['provenance']['references']], ['still2', 'still7'])
        self.assertEqual({node for node in result['prompt'] if node.startswith('picture')}, {'picture2', 'picture7'})
        self.assertEqual(len([port for port in result['prompt'][NODE]['inputs'] if port.startswith('images.')]), 2)
        self.assertEqual(len([port for port in saved['api'][NODE]['inputs'] if port.startswith('images.')]), 10)

    def test_timeline_pictures_follow_the_selected_shot_or_frame_prompt(self):
        saved = workflow()
        saved['timeline_node'] = 'timeline'
        inputs = {f'images.image{n}': [f'picture{n}', 0] for n in range(1, 11)}
        for n in range(1, 11):
            saved['api'][f'picture{n}'] = {'class_type': 'IndependentImage', 'inputs': {}}
        clip = ('[Shot 1] @image2 beside @image7.\n'
                '[Shot 2] At 0:02.000, @image9 in close-up.')
        document = {'boxes': [{'id': 'b1', 'frames': 96, 'prompt': clip}]}
        body = dict(name='timeline-shot-test', box='b1', timeline=json.dumps(document),
                    workflow=saved, recipe=recipe())
        inputs.update(name=body['name'], timeline=body['timeline'])
        saved['api']['timeline'] = {'class_type': 'H3C_Timeline', 'inputs': inputs}
        with mock.patch.object(image_recipe, '_image_port', return_value=False):
            for target, prompt, wanted in [('first', '', {2, 7}), ('last', '', {9}),
                                           ('first', '@image4 alone.', {4}), ('first', 'Empty field.', set())]:
                with self.subTest(target=target, prompt=prompt):
                    result = stills.prepare(dict(body, target={'kind': target}, prompt=prompt))
                    self.assertTrue(result.get('ok'), result)
                    self.assertEqual({ref['slot'] for ref in result['provenance']['references']},
                                     {f'image{n}' for n in wanted})
                    self.assertEqual({node for node in result['prompt'] if node.startswith('picture')},
                                     {f'picture{n}' for n in wanted})

    def test_still_preparation_includes_cast_and_mentioned_images_without_anchors(self):
        document = {'boxes': [{'id': 'b1', 'frames': 22, 'prompt': ''}]}
        body = {'timeline': json.dumps(document), 'prompt': '@image17 close-up',
                'workflow': {'api': {}}, 'recipe': {}}
        parsed = timeline.parse(body['timeline'])
        wanted = reference('image17', ['image17'], 'a' * 64)
        cast = reference('image18', ['location: Hall'], 'b' * 64)
        with mock.patch('h3_continuity.reference_assets.references', return_value=[cast]), \
             mock.patch('h3_continuity.reference_assets.identity_slots', return_value=[]), \
             mock.patch.object(stills, '_pixel_references', return_value=[wanted]) as pixels, \
             mock.patch.object(stills, '_recipe_references', return_value=[]), \
             mock.patch.object(image_recipe, 'prepare', return_value={}) as prepared:
            stills._prepare_pixels(body, parsed, 0, 0, 'test')
        self.assertEqual(pixels.call_args.args[0]['prompt'].strip(), '@image17 close-up')
        self.assertEqual(prepared.call_args.args[3], [cast, wanted])

    def test_studio_candidates_keep_the_connected_lora_stack_and_its_ancestors(self):
        saved = workflow()
        saved['api'][NODE]['inputs']['lora_stack'] = ['stack', 0]
        saved['api']['stack'] = {'class_type': 'easy loraStack', 'inputs': {'optional_lora_stack': ['base', 0]}}
        saved['api']['base'] = {'class_type': 'easy loraStack', 'inputs': {'lora_1_name': 'style.safetensors'}}
        with mock.patch('folder_paths.get_filename_list', lambda folder: list(FILES.get(folder, []))), \
             mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {'H3C_PH3ImageStill': ph3.H3C_PH3ImageStill}):
            result = image_recipe.prepare(recipe(), saved, {'prompt': 'A still.'}, [])
        self.assertEqual(result['prompt'][NODE]['inputs']['lora_stack'], ['stack', 0])
        self.assertEqual(result['prompt']['stack'], saved['api']['stack'])
        self.assertEqual(result['prompt']['base'], saved['api']['base'])

    def test_automatic_size_resolves_linked_video_dimensions_at_runtime(self):
        saved = workflow()
        saved['api'][NODE]['inputs'].update(width=['video_size', 0], height=['video_size', 1])
        saved['api']['video_size'] = {'class_type': 'ResolutionSelector', 'inputs': {'megapixels': 0.7}}
        with mock.patch('folder_paths.get_filename_list', lambda folder: list(FILES.get(folder, []))), \
             mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {'H3C_PH3ImageStill': ph3.H3C_PH3ImageStill}):
            result = image_recipe.prepare(recipe(), saved, {'prompt': 'A still.', 'target': {'kind': 'first'}}, [])
        size = result['prompt']['h3c_ph3_size']
        self.assertEqual(size, {'class_type': 'H3C_PH3StillSize', 'inputs': {'width': ['video_size', 0], 'height': ['video_size', 1]}})
        self.assertEqual(result['prompt'][NODE]['inputs']['width'], ['h3c_ph3_size', 0])
        self.assertEqual(result['prompt'][NODE]['inputs']['height'], ['h3c_ph3_size', 1])
        self.assertIn('video_size', result['prompt'])

    def test_explicit_still_size_bypasses_automatic_size(self):
        result = prepare(size={'width': 1760, 'height': 2368})
        self.assertEqual((result['prompt'][NODE]['inputs']['width'], result['prompt'][NODE]['inputs']['height']), (1760, 2368))
        self.assertNotIn('h3c_ph3_size', result['prompt'])

    def test_character_reference_is_not_resized_or_padded_to_the_canvas(self):
        result = prepare([reference('image20', ['identity: Courier'], 'a' * 64)])
        source = result['prompt']['h3c_still_source_0']['inputs']
        self.assertEqual(set(source), {'source'})
        self.assertNotIn('size', json.loads(source['source']))

    def test_studio_resolution_setting_reaches_the_runtime_size_node(self):
        saved = workflow()
        saved['api'][NODE]['inputs']['studio_resolution'] = '4 MP'
        with mock.patch('folder_paths.get_filename_list', lambda folder: list(FILES.get(folder, []))), \
             mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {'H3C_PH3ImageStill': ph3.H3C_PH3ImageStill}):
            result = image_recipe.prepare(recipe(), saved, {'prompt': 'A still.'}, [])
        self.assertEqual(result['prompt']['h3c_ph3_size']['inputs']['resolution'], '4 MP')

    def test_timeline_reference_context_keeps_cast_roles_picture_titles_and_descriptions(self):
        entity = lambda id, kind, name, slot: dict(id=id, kind=kind, name=name, pictures=[slot], description=name, looks=[])
        document = {'boxes': [{'id': 'b1', 'frames': 22, 'prompt': '@image20 in @image23.'}],
                    'bible': {'entities': [entity('e1', 'character', 'Courier', 'image20'), entity('e2', 'place', 'Hall', 'image23')]},
                    'pictures': [dict(slot=slot, title=title, file={'type':'input', 'filename':slot+'.png'})
                                 for slot, title in [('image20','courier-sheet'), ('image23','hall-design')]],
                    'reference_descriptions': {'image20': {'text':'One white eyebrow.', 'source':'sha256:'+'image20.png'.ljust(64,'a')}}}
        parsed = timeline.parse(json.dumps(document))
        body = {'prompt':'@image20 in @image23.'}
        with mock.patch.object(stills, '_timeline_inputs', return_value={}), \
             mock.patch('h3_continuity.image_descriptions.lookup', return_value=None), \
             mock.patch.object(stills, 'pin_image', side_effect=lambda file: dict(file=file,sha256=file['filename'].ljust(64,'a'))):
            refs = stills._pixel_references(body, parsed, 0, 0, {})
        result = prepare(refs)
        prompt = result['provenance']['effective_prompt']
        self.assertEqual(prompt, 'She pours coffee.')
        identity = next(ref for ref in result['provenance']['references'] if ref['slot']=='image20')
        self.assertIn('identity: Courier', identity['roles'])
        self.assertEqual(identity['title'], 'courier-sheet')
        self.assertEqual(identity['description'], 'One white eyebrow.')

        for cached in (None, {'text':''}):
            with self.subTest(cached=cached):
                parsed.reference_descriptions['image20']['source']='sha256:stale'
                with mock.patch.object(stills, '_timeline_inputs', return_value={}), \
                     mock.patch('h3_continuity.image_descriptions.lookup', return_value=cached), \
                     mock.patch.object(stills, 'pin_image', side_effect=lambda file: dict(file=file,sha256=file['filename'].ljust(64,'a'))):
                    refs = stills._pixel_references(body, parsed, 0, 0, {})
                self.assertTrue(all(ref.get('description')!='One white eyebrow.' for ref in refs))

    def test_reference_context_survives_deduplication_and_uses_native_picture_labels(self):
        approved = reference('image20', ['appearance: Courier'], 'a'*64)
        contextual = {**reference('image20', ['identity: Courier'], 'a'*64),
                      'title':'courier-sheet', 'description':'Match @image20 and keep the light from @image23.'}
        result = prepare([approved, contextual, reference('image23', ['location: Hall'], 'b'*64)])
        prompt = result['provenance']['effective_prompt']
        self.assertEqual(prompt, 'She pours coffee.')
        identity = next(ref for ref in result['provenance']['references'] if ref['slot']=='image20')
        self.assertEqual(identity['title'], 'courier-sheet')
        self.assertEqual(identity['description'], 'Match @image20 and keep the light from @image23.')
        self.assertEqual(identity['label'], '<Picture 2>')

    def test_computed_reference_pixels_bypass_the_file_loader(self):
        saved = workflow()
        saved['api']['pixels'] = {'class_type':'IndependentImage', 'inputs':{}}
        ref = {'slot':'image20','roles':['identity: Courier'],'output':['pixels',0]}
        with mock.patch('folder_paths.get_filename_list', lambda folder: list(FILES.get(folder, []))), \
             mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {'H3C_PH3ImageStill': ph3.H3C_PH3ImageStill}):
            result = image_recipe.prepare(recipe(), saved, {'prompt':'A courier.'}, [ref])
        self.assertEqual(result['prompt'][NODE]['inputs']['images.image_1'], ['pixels',0])
        self.assertFalse(any(node['class_type']=='H3C_StillImageSource' for node in result['prompt'].values()))

    def test_text_to_image_binds_prompt_seed_and_size_on_the_node_and_saves_its_image(self):
        result = prepare()
        node = result["prompt"][NODE]["inputs"]
        self.assertEqual((node["prompt"], node["seed"], node["width"], node["height"]), ("She pours coffee.", 42, 1280, 704))
        self.assertEqual(result["prompt"]["h3c_still_output"]["inputs"]["images"], [NODE, 0])
        self.assertEqual(result["provenance"]["generator"], "P-H3-Image")
        self.assertEqual(result["provenance"]["effective_prompt"], "She pours coffee.")
        self.assertEqual(result['provenance']['prompt_policy'], 'clip-verbatim-v1')
        self.assertFalse([key for key in node if key.startswith("images.")])

    def test_the_location_goes_first_as_picture_1_and_every_reference_guides_a_new_image(self):
        result = prepare([reference("image2", ["identity: Mei"], "b" * 64), reference("image1", ["location: Kitchen"], "a" * 64)])
        node = result["prompt"][NODE]["inputs"]
        self.assertEqual([key for key in node if key.startswith("images.")], ["images.image_1", "images.image_2"])
        prompt = result["provenance"]["effective_prompt"]
        self.assertEqual(prompt, 'She pours coffee.')
        self.assertEqual(result['provenance']['references'][0]['roles'], ['location: Kitchen'])
        self.assertEqual(result['provenance']['references'][1]['roles'], ['identity: Mei'])
        self.assertEqual(result['provenance']['prompt_policy'], 'clip-verbatim-v1')
        self.assertEqual(node["images.image_1"], ["h3c_still_source_0", 0])

    def test_logical_references_in_the_prompt_become_picture_labels(self):
        result = prepare([reference("image1", ["location: Kitchen"], "a" * 64), reference("image2", ["identity: Mei"], "b" * 64)],
                         prompt="@image2 stands in @image1.")
        self.assertIn("<Picture 2> stands in <Picture 1>.", result["provenance"]["effective_prompt"])

    def test_more_than_eight_references_name_what_does_not_fit(self):
        refs = [reference(f"image{i}", [f"prop: Thing {i}"], f"{i:064x}") for i in range(1, 10)]
        with self.assertRaisesRegex(ValueError, "capacity 8 cannot fit 9"):
            prepare(refs)


class StillContinuityIntegrationTest(unittest.TestCase):
    def _make_sequence(self, root, name="seq1", *, with_video=True, fps=24.0, with_last_png=True, with_layer=False):
        import os
        from pathlib import Path
        from PIL import Image
        import numpy as np
        import torch
        from h3_continuity import media, store

        seq_dir = Path(root) / name
        seq_dir.mkdir(parents=True, exist_ok=True)
        seg_entry = {
            "index": 1,
            "stem": "seg_0001",
            "frames": 48,
            "played": 48,
            "context_frames": 0,
            "created": "2026-12-02T08:00:00",
            "timeline": {"box": "b1", "layout": "layout-b1"},
        }
        if with_last_png:
            # Distinct warm-amber RGB pixel for closing frame verification
            Image.fromarray(np.full((16, 16, 3), [210, 140, 60], dtype=np.uint8)).save(seq_dir / "seg_0001_last.png")
        if with_video:
            # Create a small real MP4 with distinct frame colors across frames so FPS scaling is verified
            frame_count = int(round(48 * fps / 24.0))
            frames = torch.zeros(frame_count, 16, 16, 3)
            for idx in range(frame_count):
                frames[idx, :, :, 0] = min(1.0, idx / max(1, frame_count - 1))
                frames[idx, :, :, 2] = 1.0 - min(1.0, idx / max(1, frame_count - 1))
            media.write_segment_video(str(seq_dir / "seg_0001.mp4"), frames, fps=fps, crf=18)
            seg_entry["video"] = {"file": "seg_0001.mp4", "fps": fps, "frames": frame_count}
        manifest = {"version": 1, "name": name, "segments": [seg_entry], "takes": []}
        if with_layer:
            layer_entry = {
                "layer": "layer_b",
                "stem": "layer@layer_b",
                "frames": 48,
                "played": 48,
                "context_frames": 0,
                "created": "2026-12-02T08:01:00",
                "timeline": {"box": "b1", "layout": "layout-layer-b"},
            }
            Image.fromarray(np.full((16, 16, 3), [40, 200, 110], dtype=np.uint8)).save(seq_dir / "layer@layer_b_last.png")
            manifest["layers"] = [layer_entry]
        store.write_manifest(str(seq_dir), manifest)
        return str(seq_dir)

    def _run_prepare(self, root, document, *, box="b2", target=None, prompt="Inside the brass elevator.",
                     wf=None, rec=None, continuity=None, vl_summary=None):
        saved = wf or workflow()
        body = {
            "name": "seq1",
            "box": box,
            "target": target or {"kind": "first"},
            "prompt": prompt,
            "timeline": json.dumps(document),
            "workflow": saved,
            "recipe": rec or recipe(),
        }
        if continuity is not None:
            body["continuity"] = continuity
        if vl_summary is not None:
            body["vl_summary"] = vl_summary
        with mock.patch("h3_continuity.nodes.sequences_root", return_value=root), \
             mock.patch("folder_paths.get_filename_list", lambda folder: list(FILES.get(folder, []))), \
             mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {"H3C_PH3ImageStill": ph3.H3C_PH3ImageStill}):
            return stills.prepare(body)

    def test_cut_with_memory_off_keeps_clip_verbatim_and_zero_continuity_refs(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            self._make_sequence(root)
            doc = {"boxes": [
                {"id": "b1", "frames": 48, "prompt": "Man enters marble lobby."},
                {"id": "b2", "frames": 48, "cut": True, "memory": "off", "prompt": "Inside the brass elevator."},
            ]}
            result = self._run_prepare(root, doc)
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result["provenance"]["effective_prompt"], "Inside the brass elevator.")
        self.assertEqual(result["provenance"]["references"], [])
        self.assertEqual(result["provenance"]["continuity"]["mode"], "off")
        self.assertFalse(result["provenance"]["continuity"]["applied"])
        self.assertEqual(result["provenance"]["continuity"]["refs"], [])

    def test_cut_with_scene_tail_injects_predecessor_frame_and_cut_safe_clause(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            self._make_sequence(root)
            doc = {"boxes": [
                {"id": "b1", "frames": 48, "prompt": "Curly-haired man in grey suit carries dark duffel into brass elevator."},
                {"id": "b2", "frames": 48, "cut": True, "memory": "scene_tail", "prompt": "Inside the brass elevator."},
            ]}
            result = self._run_prepare(root, doc)
            self.assertTrue(result.get("ok"), result)
            prompt = result["provenance"]["effective_prompt"]
            self.assertTrue(prompt.startswith("Inside the brass elevator."))
            self.assertIn("<Picture 1>", prompt)
            self.assertIn("new camera angle", prompt.lower())
            self.assertIn("rather than copying", prompt.lower())
            cont = result["provenance"]["continuity"]
            self.assertTrue(cont["applied"])
            self.assertEqual(cont["mode"], "scene_tail")
            self.assertEqual(len(cont["refs"]), 2)
            self.assertEqual(cont["refs"][0]["label"], "<Picture 1>")
            self.assertEqual(cont["refs"][0]["box_id"], "b1")
            self.assertEqual(cont["refs"][0]["frame"], int(48 * 0.40))
            self.assertEqual(cont["refs"][1]["label"], "<Picture 2>")
            self.assertEqual(cont["refs"][1]["box_id"], "b1")
            self.assertEqual(cont["refs"][1]["frame"], 47)
            # Load the closing H3C_StillImageSource node payload and verify it loads the closing _last.png pixels
            src_node = result["prompt"]["h3c_still_source_1"]["inputs"]["source"]
            with mock.patch("h3_continuity.nodes.sequences_root", return_value=root):
                loaded = stills.load_pixel_source(json.loads(src_node))
            self.assertEqual(tuple(loaded.shape), (1, 16, 16, 3))
            self.assertAlmostEqual(float(loaded[0, 0, 0, 0]), 210 / 255.0, places=2)

    def test_continuing_clip_with_memory_off_still_carries_predecessor_frames(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            self._make_sequence(root)
            doc = {"boxes": [
                {"id": "b1", "frames": 48, "prompt": "Man walks into lobby."},
                {"id": "b2", "frames": 48, "cut": False, "memory": "off", "prompt": "He reaches the elevator."},
            ]}
            result = self._run_prepare(root, doc, prompt="He reaches the elevator.")
        self.assertTrue(result.get("ok"), result)
        cont = result["provenance"]["continuity"]
        self.assertTrue(cont["applied"])
        self.assertEqual(cont["mode"], "continue")
        self.assertEqual(len(cont["refs"]), 2)
        self.assertIn("Seamlessly continue from <Picture 1> and <Picture 2>", result["provenance"]["effective_prompt"])

    def test_continuity_off_override_suppresses_injection(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            self._make_sequence(root)
            doc = {"boxes": [
                {"id": "b1", "frames": 48, "prompt": "Man enters lobby."},
                {"id": "b2", "frames": 48, "cut": True, "memory": "scene_tail", "prompt": "Inside elevator."},
            ]}
            result = self._run_prepare(root, doc, continuity="off", prompt="Inside elevator.")
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result["provenance"]["effective_prompt"], "Inside elevator.")
        self.assertFalse(result["provenance"]["continuity"]["applied"])
        self.assertEqual(result["provenance"]["references"], [])

    def test_ph3_with_prompt_upsampler_skips_pixel_continuity_refs_without_error(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            self._make_sequence(root)
            doc = {"boxes": [
                {"id": "b1", "frames": 48, "prompt": "Lobby."},
                {"id": "b2", "frames": 48, "cut": True, "memory": "scene_tail", "prompt": "Inside elevator."},
            ]}
            saved = workflow()
            saved["api"][NODE]["inputs"]["prompt_upsampler"] = "p-h3-image_prompt_upsampler_bf16.safetensors"
            result = self._run_prepare(root, doc, wf=saved, prompt="Inside elevator.",
                                       vl_summary="Curly-haired man in grey suit with dark duffel in warm marble lobby.")
        self.assertTrue(result.get("ok"), result)
        node_inputs = result["prompt"][NODE]["inputs"]
        self.assertFalse([k for k in node_inputs if k.startswith("images.")])
        cont = result["provenance"]["continuity"]
        self.assertEqual(cont["refs"], [])
        self.assertEqual(len(cont["skipped"]), 2)
        self.assertTrue(all(item["reason"] == "upsampler_enabled" for item in cont["skipped"]))
        self.assertTrue(cont["applied"])
        self.assertIn("Continuity details: Curly-haired man", result["provenance"]["effective_prompt"])

    def test_load_pixel_source_scales_48fps_moment_and_resolves_stacked_layer(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            self._make_sequence(root, fps=48.0, with_last_png=False, with_layer=True)
            doc = {
                "requires": ["video-layers-1"],
                "boxes": [
                    {
                        "id": "b1", "frames": 48, "prompt": "Lobby.",
                        "layers": [{
                            "id": "layer_b", "prompt": "Alt angle.", "seed": 1,
                            "first": "", "last": "", "previews": [], "memory": "off", "memories": [], "dialogue": "cues",
                        }],
                        "switch": {"fade": 0, "sound": "screen", "cuts": [{"at": 40, "to": "layer_b"}]},
                    },
                    {"id": "b2", "frames": 48, "cut": True, "memory": "selected",
                     "memories": [{"box": "b1", "frame": 24, "label": "mid lobby"}],
                     "prompt": "Close up."},
                ],
            }
            result = self._run_prepare(root, doc, prompt="Close up.")
            self.assertTrue(result.get("ok"), result)
            cont = result["provenance"]["continuity"]
            self.assertEqual(len(cont["refs"]), 2)
            # First ref is closing stacked layer_b (_last.png -> green pixel [40, 200, 110])
            src0 = json.loads(result["prompt"]["h3c_still_source_0"]["inputs"]["source"])
            # Second ref is frame 24 (24fps -> frame 48 at 48fps) from seg_0001.mp4
            src1 = json.loads(result["prompt"]["h3c_still_source_1"]["inputs"]["source"])
            with mock.patch("h3_continuity.nodes.sequences_root", return_value=root):
                img0 = stills.load_pixel_source(src0)
                img1 = stills.load_pixel_source(src1)
            self.assertEqual(src0["pin"].get("video_id"), "layer_b")
            self.assertAlmostEqual(float(img0[0, 0, 0, 1]), 200 / 255.0, places=2)
            # Frame 48 out of 96 frames has red channel ~ 48/95 (~0.505), whereas unscaled frame 24 would be ~0.25!
            self.assertGreater(float(img1[0, 0, 0, 0]), 0.42)
            self.assertLess(float(img1[0, 0, 0, 0]), 0.58)

    def test_stills_sources_includes_continuity_summary(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            self._make_sequence(root)
            doc = {"boxes": [
                {"id": "b1", "frames": 48, "prompt": "Lobby."},
                {"id": "b2", "frames": 48, "cut": True, "memory": "scene_tail", "prompt": "Elevator."},
            ]}
            body = {"name": "seq1", "box": "b2", "target": {"kind": "first"}, "timeline": json.dumps(doc)}
            with mock.patch("h3_continuity.nodes.sequences_root", return_value=root):
                res = stills.sources(body)
        self.assertTrue(res.get("ok"), res)
        self.assertIn("continuity", res)
        self.assertTrue(res["continuity"]["active"])
        self.assertEqual(res["continuity"]["mode"], "scene_tail")
        self.assertEqual(len(res["continuity"]["sources"]), 2)
        self.assertEqual(res["continuity"]["sources"][0]["clip"], 1)
        self.assertEqual(res["continuity"]["sources"][0]["frame"], int(48 * 0.40))
        self.assertEqual(res["continuity"]["sources"][1]["frame"], 47)

    def test_fizgig_branch_wires_continuity_pin_and_respects_off(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            self._make_sequence(root)
            doc = {"boxes": [
                {"id": "b1", "frames": 48, "prompt": "Lobby."},
                {"id": "b2", "frames": 48, "cut": True, "memory": "scene_tail", "prompt": "Inside elevator."},
            ]}
            fizgig_wf = {"api": {
                "10": {"class_type": "MiniMaxH3ReferenceToVideo",
                       "inputs": {"prompt": "", "width": 768, "height": 512, "length": 5}},
                "11": {"class_type": "Sampler", "inputs": {"positive": ["10", 0], "seed": 7}},
                "12": {"class_type": "VAEDecode", "inputs": {"samples": ["11", 0]}},
            }}
            fizgig_recipe = {
                "version": 1, "output": ["12", 0],
                "bindings": {
                    "conditioning": {"node": "10", "output": 0},
                    "prompt": {"node": "10", "input": "prompt"},
                    "seed": {"node": "11", "input": "seed"},
                    "size": {"width": [{"node": "10", "input": "width"}], "height": [{"node": "10", "input": "height"}]},
                    "references": [{"node": "10", "input": "ref_images.ref_image_0"}],
                },
            }
            with mock.patch("h3_continuity.nodes.sequences_root", return_value=root):
                on = stills.prepare({"name": "seq1", "box": "b2", "target": {"kind": "first"},
                                     "prompt": "Inside elevator.", "timeline": json.dumps(doc),
                                     "workflow": fizgig_wf, "recipe": fizgig_recipe})
                off = stills.prepare({"name": "seq1", "box": "b2", "target": {"kind": "first"},
                                      "prompt": "Inside elevator.", "timeline": json.dumps(doc),
                                      "workflow": fizgig_wf, "recipe": fizgig_recipe, "continuity": "off"})
        self.assertTrue(on.get("ok"), on)
        self.assertTrue(on["provenance"]["continuity"]["applied"])
        pin_envelope = json.loads(on["prompt"]["10"]["inputs"]["source_pin"])
        self.assertIsNotNone(pin_envelope["pin"])
        self.assertEqual(pin_envelope["pin"]["box"], "b1")
        self.assertIn("<Picture 1>", on["provenance"]["effective_prompt"])
        self.assertTrue(off.get("ok"), off)
        self.assertFalse(off["provenance"]["continuity"]["applied"])
        self.assertIsNone(json.loads(off["prompt"]["10"]["inputs"]["source_pin"])["pin"])
        self.assertEqual(off["provenance"]["effective_prompt"], "Inside elevator.")


class RendererTest(unittest.TestCase):
    def prompt(self, link, **extra):
        return {"1": {"class_type": "H3C_Timeline", "inputs": {"still_recipe": link}},
                "5": {"class_type": "H3C_PH3ImageStill", "inputs": {}}, **extra}

    def test_a_pixel_story_that_uses_the_p_h3_image_recipe_output_writes_image_prompts(self):
        self.assertEqual(still_prompt_preparation.renderer_for(self.prompt(["5", 1]), "1"), "image")

    def test_the_image_output_is_not_a_recipe(self):
        self.assertEqual(still_prompt_preparation.renderer_for(self.prompt(["5", 0]), "1"), "video")

    def test_a_video_output_downstream_keeps_video_writing(self):
        save = {"9": {"class_type": "SaveVideo", "inputs": {"video": ["1", 0]}}}
        self.assertEqual(still_prompt_preparation.renderer_for(self.prompt(["5", 1], **save), "1"), "video")

    def test_a_recipe_through_a_lazy_switch_is_found(self):
        prompt = self.prompt(["7", 0], **{"7": {"class_type": "LazySwitchKJ", "inputs": {"switch": True, "on_true": ["5", 1], "on_false": ["5", 0]}}})
        self.assertEqual(still_prompt_preparation.renderer_for(prompt, "1"), "image")
        prompt["7"]["inputs"]["switch"] = False
        self.assertEqual(still_prompt_preparation.renderer_for(prompt, "1"), "video")

    def test_existing_still_recipes_are_unchanged(self):
        pixels = '{"adapter": "pixels"}'
        prompt = {"1": {"class_type": "H3C_Timeline", "inputs": {"still_recipe": ["6", 0]}},
                  "6": {"class_type": "H3C_StillRecipe", "inputs": {"bindings": pixels}}}
        self.assertEqual(still_prompt_preparation.renderer_for(prompt, "1"), "image")
        prompt["6"]["inputs"]["bindings"] = '{"adapter": "h3"}'
        self.assertEqual(still_prompt_preparation.renderer_for(prompt, "1"), "video")


if __name__ == "__main__":
    unittest.main()
