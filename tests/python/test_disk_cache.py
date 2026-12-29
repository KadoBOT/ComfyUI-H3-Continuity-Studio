"""H3 Disk Cache: a first pass made from the same inputs loads from disk and the sampler does not run.

The scheduler tests run ComfyUI's real executor on the CPU with stand-ins shaped like rebuild_v2: a settings node feeds
the Timeline's size, the first pass's steps and the second pass's size; the Timeline's positive, latent and seed are the
keys. They load no models.
"""
import asyncio
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

import execution  # noqa: E402
import nodes  # noqa: E402
from comfy.nested_tensor import NestedTensor  # noqa: E402
from comfy_execution.graph import DynamicPrompt  # noqa: E402

from h3_continuity import disk_cache, nodes as continuity, store  # noqa: E402

RAN = []
SEEN = {}


def stand_in(name, inputs, returns, function):
    def go(self, **values):
        RAN.append(name)
        SEEN[name] = values
        return function(**values)
    return type(name, (), {
        "INPUT_TYPES": classmethod(lambda cls: {"required": {key: (kind,) for key, kind in inputs.items()}}),
        "RETURN_TYPES": returns, "FUNCTION": "go", "CATEGORY": "test", "go": go,
        "OUTPUT_NODE": name == "TestSink"})


def latent_for(box):
    video = torch.full((1, 24, 2, 3, 4), float(box))
    return {"samples": NestedTensor((video, torch.zeros(1, 8, 2, 16))), "noise_mask": torch.ones(1, 1, 2, 3, 4)}


def sampled(positive, latent, seed, steps, note=None):
    out = dict(latent)
    out["samples"] = latent["samples"] + float(steps * 100 + seed)
    return (out,)


STAND_INS = {
    "TestSettings": stand_in("TestSettings", {"width": "INT", "steps": "INT", "second_pass": "INT"},
                             ("INT", "INT", "INT"), lambda width, steps, second_pass: (width, steps, second_pass)),
    "TestTimeline": stand_in("TestTimeline", {"width": "INT", "box": "INT", "manifest": "STRING"},
                             ("CONDITIONING", "LATENT", "INT", "STRING"),
                             lambda width, box, manifest: ([[torch.full((1, 3, 4), float(box)),
                                                             {"minimax_keyframes": [{"resolved_frame_index": 0,
                                                                                     "image": torch.zeros(1, 2, 2, 3)}]}]],
                                                           latent_for(box), 7, f"box {box}")),
    "TestSampler": stand_in("TestSampler", {"positive": "CONDITIONING", "latent": "LATENT", "seed": "INT", "steps": "INT"},
                            ("LATENT",), sampled),
    "TestSecondPass": stand_in("TestSecondPass", {"latent": "LATENT", "size": "INT"}, ("LATENT",),
                               lambda latent, size: (latent,)),
    "TestSink": stand_in("TestSink", {"latent": "LATENT"}, (), lambda latent: ()),
}


def prompt(box=1, manifest="a", steps=8, second_pass=768, mode="use", namespace="first_pass", sampler_reads_info=False):
    sampler = {"positive": ["tl", 0], "latent": ["tl", 1], "seed": ["tl", 2], "steps": ["cfg", 1]}
    if sampler_reads_info:
        STAND_INS["TestSampler"].INPUT_TYPES = classmethod(lambda cls: {"required": {
            "positive": ("CONDITIONING",), "latent": ("LATENT",), "seed": ("INT",), "steps": ("INT",)},
            "optional": {"note": ("STRING",)}})
        sampler["note"] = ["tl", 3]
    return {
        "cfg": {"class_type": "TestSettings", "inputs": {"width": 512, "steps": steps, "second_pass": second_pass}},
        "tl": {"class_type": "TestTimeline", "inputs": {"width": ["cfg", 0], "box": box, "manifest": manifest}},
        "s1": {"class_type": "TestSampler", "inputs": sampler},
        "cache": {"class_type": "H3C_DiskCache", "inputs": {"result": ["s1", 0], "keys.key0": ["tl", 0],
                                                            "keys.key1": ["tl", 1], "keys.key2": ["tl", 2],
                                                            "mode": mode, "namespace": namespace}},
        "s2": {"class_type": "TestSecondPass", "inputs": {"latent": ["cache", 0], "size": ["cfg", 2]}},
        "out": {"class_type": "TestSink", "inputs": {"latent": ["s2", 0]}},
    }


def run(graph, cache_type=execution.CacheType.RAM_PRESSURE):
    async def go():
        server = types.SimpleNamespace(client_id=None, last_node_id=None, last_prompt_id=None,
                                       send_sync=lambda *a, **k: None, prompt_queue=None)
        executor = execution.PromptExecutor(server, cache_type=cache_type,
                                            cache_args={"ram": 8, "ram_inactive": 8, "lru": 0})
        valid = await execution.validate_prompt("test", graph, None)
        assert valid[0], valid
        result = await executor.execute_async(graph, "test", {}, ["out"])
        outcome = result if result is not None else executor
        assert outcome.success, outcome.status_messages
        return executor
    RAN.clear()
    SEEN.clear()
    return asyncio.run(go())


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-disk-cache-")
        self.addCleanup(shutil.rmtree, self.root, True)
        original = STAND_INS["TestSampler"].INPUT_TYPES
        self.addCleanup(setattr, STAND_INS["TestSampler"], "INPUT_TYPES", original)
        for patch in (mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {**STAND_INS, "H3C_DiskCache": disk_cache.H3C_DiskCache}),
                      mock.patch.object(disk_cache, "cache_root", lambda: self.root)):
            patch.start()
            self.addCleanup(patch.stop)

    def final(self):
        return SEEN["TestSink"]["latent"]

    def test_the_second_run_loads_the_first_pass_and_the_sampler_does_not_run(self):
        run(prompt())
        self.assertIn("TestSampler", RAN)
        first = self.final()
        run(prompt(manifest="saved one more box"))
        self.assertNotIn("TestSampler", RAN)
        self.assertIn("TestSecondPass", RAN)
        again = self.final()
        for a, b in zip(first["samples"].tensors, again["samples"].tensors):
            self.assertTrue(torch.equal(a, b))
        self.assertTrue(torch.equal(first["noise_mask"], again["noise_mask"]))

    def test_a_larger_second_pass_keeps_the_first_pass(self):
        run(prompt(second_pass=768))
        run(prompt(second_pass=1536))
        self.assertNotIn("TestSampler", RAN)
        self.assertEqual(SEEN["TestSecondPass"]["size"], 1536)

    def test_first_pass_settings_and_a_different_box_sample_again(self):
        run(prompt())
        run(prompt(steps=4))
        self.assertIn("TestSampler", RAN)
        run(prompt(box=2))
        self.assertIn("TestSampler", RAN)

    def test_refresh_samples_and_replaces_and_off_never_saves(self):
        run(prompt())
        run(prompt(mode="refresh"))
        self.assertIn("TestSampler", RAN)
        run(prompt(box=3, mode="off"))
        run(prompt(box=3))
        self.assertIn("TestSampler", RAN)

    def test_a_timeline_output_that_is_not_a_key_turns_the_cache_off(self):
        run(prompt(sampler_reads_info=True))
        run(prompt(sampler_reads_info=True))
        self.assertIn("TestSampler", RAN)
        self.assertEqual(os.listdir(self.root), [])

    def test_without_comfyui_caching_the_settings_are_still_read_by_value(self):
        run(prompt(second_pass=768), cache_type=execution.CacheType.NONE)
        run(prompt(second_pass=1536), cache_type=execution.CacheType.NONE)
        self.assertNotIn("TestSampler", RAN)


class KeyTest(unittest.TestCase):
    def test_contents_decide_the_digest_not_identity_or_dict_order(self):
        a = [[torch.ones(2, 3), {"x": 1, "y": [torch.zeros(1)]}]]
        b = [[torch.ones(2, 3).clone(), {"y": [torch.zeros(1)], "x": 1}]]
        self.assertEqual(disk_cache.content_digest(a), disk_cache.content_digest(b))
        self.assertNotEqual(disk_cache.content_digest(torch.ones(2, 3)), disk_cache.content_digest(torch.ones(3, 2)))
        self.assertNotEqual(disk_cache.content_digest(torch.ones(2)), disk_cache.content_digest(torch.ones(2).half()))
        self.assertNotEqual(disk_cache.content_digest(1), disk_cache.content_digest(1.0))
        self.assertNotEqual(disk_cache.content_digest(True), disk_cache.content_digest(1))

    def test_an_object_it_cannot_compare_is_refused(self):
        with self.assertRaises(disk_cache.Uncacheable):
            disk_cache.content_digest([{"model": object()}])

    def test_node_ids_do_not_matter_and_widget_values_do(self):
        def graph(ids, strength=1.0):
            lora, sampler, timeline, cache = ids
            return DynamicPrompt({
                lora: {"class_type": "Lora", "inputs": {"strength": strength}},
                timeline: {"class_type": "TestTimeline", "inputs": {"box": 1}},
                sampler: {"class_type": "Sampler", "inputs": {"model": [lora, 0], "latent": [timeline, 1]}},
                cache: {"class_type": "H3C_DiskCache", "inputs": {"result": [sampler, 0], "keys.key0": [timeline, 1]}}})

        def key(dynprompt, cache):
            with mock.patch.object(disk_cache, "node_class", lambda name: None):
                return disk_cache.describe_key(dynprompt, cache, "first_pass", {"key0": latent_for(1)})[0]

        self.assertEqual(key(graph(("1", "2", "3", "4")), "4"), key(graph(("10", "20", "30", "40")), "40"))
        self.assertNotEqual(key(graph(("1", "2", "3", "4")), "4"), key(graph(("1", "2", "3", "4"), 0.5), "4"))

    def test_a_node_that_changes_every_run_above_the_sampler_is_refused(self):
        changing = type("Changing", (), {"IS_CHANGED": classmethod(lambda cls, **kw: float("nan"))})
        dynprompt = DynamicPrompt({
            "1": {"class_type": "Changing", "inputs": {}, "is_changed": [float("nan")]},
            "2": {"class_type": "Sampler", "inputs": {"noise": ["1", 0], "latent": ["3", 0]}},
            "3": {"class_type": "TestTimeline", "inputs": {}},
            "4": {"class_type": "H3C_DiskCache", "inputs": {"result": ["2", 0], "keys.key0": ["3", 0]}}})
        with mock.patch.object(disk_cache, "node_class", lambda name: changing if name == "Changing" else None):
            with self.assertRaises(disk_cache.Uncacheable):
                disk_cache.describe_key(dynprompt, "4", "first_pass", {"key0": 1})
            dynprompt.get_node("1")["is_changed"] = ["file-hash"]
            disk_cache.describe_key(dynprompt, "4", "first_pass", {"key0": 1})

    def test_a_miss_names_the_key_part_that_changed(self):
        root = tempfile.mkdtemp(prefix="h3c-disk-cache-")
        self.addCleanup(shutil.rmtree, root, True)
        dynprompt = DynamicPrompt({
            "1": {"class_type": "TestTimeline", "inputs": {}},
            "2": {"class_type": "Sampler", "inputs": {"positive": ["1", 0], "latent": ["1", 1]}},
            "3": {"class_type": "H3C_DiskCache", "inputs": {"result": ["2", 0], "keys.key0": ["1", 0],
                                                            "keys.key1": ["1", 1]}}})
        positive = [[torch.zeros(1, 3), {"minimax_keyframes": [{"image": torch.zeros(1, 2, 2, 3)}]}]]
        changed = [[torch.zeros(1, 3), {"minimax_keyframes": [{"image": torch.ones(1, 2, 2, 3)}]}]]
        with mock.patch.object(disk_cache, "node_class", lambda name: None), \
                mock.patch.object(disk_cache, "cache_root", lambda: root):
            key, record = disk_cache.describe_key(dynprompt, "3", "ns", {"key0": positive, "key1": latent_for(1)})
            disk_cache.save("ns", key, latent_for(1), record)
            _, record = disk_cache.describe_key(dynprompt, "3", "ns", {"key0": changed, "key1": latent_for(1)})
            why = disk_cache.closest_difference("ns", record)
        self.assertIn("key0", why)
        self.assertIn("minimax_keyframes[0].image", why)
        self.assertNotIn("key1", why)


class GuideFrameTest(unittest.TestCase):
    def test_the_guide_is_the_last_played_frame_of_the_latent(self):
        frames = torch.arange(49, dtype=torch.float32).reshape(49, 1, 1, 1).expand(49, 2, 2, 3)
        self.assertEqual(continuity.guide_frame(frames, {"frames": 49, "context_frames": 22})[0, 0, 0].item(), 48)
        played = {"frames": 49, "context_frames": 22, "played": 17}
        self.assertEqual(continuity.guide_frame(frames, played)[0, 0, 0].item(), 38)
        with self.assertRaises(ValueError):
            continuity.guide_frame(frames[:48], {"frames": 49, "context_frames": 22})

    def test_a_continuing_box_prefers_the_guide_frame_to_the_finished_one(self):
        folder = tempfile.mkdtemp(prefix="h3c-guide-")
        self.addCleanup(shutil.rmtree, folder, True)
        entry = {"stem": "seg_0001"}
        store.save_last_frame(folder, entry, torch.ones(2, 2, 3))
        self.assertEqual(store.load_continuation_frame(folder, entry).max().item(), 1.0)
        store.save_guide_frame(folder, entry, torch.zeros(2, 2, 3))
        self.assertEqual(store.load_continuation_frame(folder, entry).max().item(), 0.0)
        self.assertEqual(store.load_last_frame(folder, entry).max().item(), 1.0)


class ProtectionSchedulerTest(unittest.TestCase):
    def setUp(self):
        SchedulerTest.setUp(self)
        from h3_continuity import protection
        from tests.python.test_protection_latent import carried
        from tests.python.test_protection_sampling import patcher
        self.protection = protection

        def timeline_output(width, box, manifest, fresh, kind):
            with torch.random.fork_rng():
                torch.manual_seed(42)
                latent, segment, front = carried()
            if kind == 'cut_memory':
                latent = dict(samples=latent['samples'])
                segment.carried_video = None
                segment.context_frames = 0
                segment.protection_source = dict(status='ready', mode='cut_memory', context_noise=False)
            elif kind:
                segment.timeline={kind:'b'}
                segment.protection_source=None
            elif fresh:
                segment.carried_video = None
                segment.context_frames = 0
            return ([[torch.zeros(1,3),{}]], latent, 7, segment)

        extras = {
            'TestProtectionTimeline': stand_in('TestProtectionTimeline',
                dict(width='INT',box='INT',manifest='STRING',fresh='BOOLEAN',kind='STRING'),
                ('CONDITIONING','LATENT','INT','H3C_SEGMENT'),timeline_output),
            'TestProtectionModel': stand_in('TestProtectionModel',{},('MODEL',),lambda:(patcher(),)),
            'TestProtectedSampler': stand_in('TestProtectedSampler',
                dict(model='MODEL',positive='CONDITIONING',latent='LATENT',seed='INT',steps='INT'),('LATENT',),
                lambda model,positive,latent,seed,steps:sampled(positive,latent,seed,steps)),
            'H3C_ContinuityProtection':protection.H3C_ContinuityProtection,
        }
        for patch in (mock.patch.dict(nodes.NODE_CLASS_MAPPINGS,extras),
                      mock.patch.object(protection,'load_anchors',return_value=(torch.ones(1,24,1,4,4),None,
                                        dict(method=protection.METHOD,source_stamp=[1,2],capstone_suppressed='guide')))):
            patch.start();self.addCleanup(patch.stop)

    def graph(self, *, enabled=True, fresh=False, manifest='a', mode='use', key=None, kind='',
              strength=0.70, prot_mode='full', feature_guard=0.0, tail_noise_aug=0.0,
              seam_adapter_strength=0.0):
        graph=prompt(manifest=manifest,mode=mode)
        graph['tl']['class_type']='TestProtectionTimeline'
        graph['tl']['inputs']['fresh']=fresh
        graph['tl']['inputs']['kind']=kind
        graph['model']=dict(class_type='TestProtectionModel',inputs={})
        graph['protect']=dict(class_type='H3C_ContinuityProtection',inputs=dict(
            model=['model',0],latent=['tl',1],segment=['tl',3],enabled=enabled,
            strength=strength,mode=prot_mode,feature_guard=feature_guard,tail_noise_aug=tail_noise_aug,
            seam_adapter_strength=seam_adapter_strength))
        graph['s1']['class_type']='TestProtectedSampler'
        graph['s1']['inputs'].update(model=['protect',0],latent=['protect',1])
        if key is not None:graph['cache']['inputs']['keys.key3']=['protect',key]
        return graph

    def test_protected_runs_bypass_load_and_save_even_with_explicit_keys(self):
        for mode in ('use','refresh'):
            for key in (None,1,2):
                with mock.patch.object(disk_cache,'save',wraps=disk_cache.save) as save, \
                        mock.patch.object(disk_cache,'load',wraps=disk_cache.load) as load:
                    run(self.graph(mode=mode,key=key))
                    run(self.graph(mode=mode,key=key,manifest='next'))
                self.assertIn('TestProtectedSampler',RAN)
                self.assertEqual(save.call_count,0)
                self.assertEqual(load.call_count,0)

    def test_protected_cut_memory_bypasses_cache(self):
        with mock.patch.object(disk_cache,'save',wraps=disk_cache.save) as save, \
                mock.patch.object(disk_cache,'load',wraps=disk_cache.load) as load:
            run(self.graph(kind='cut_memory'))
            run(self.graph(kind='cut_memory',manifest='next'))
        self.assertIn('TestProtectedSampler',RAN)
        self.assertEqual(save.call_count,0)
        self.assertEqual(load.call_count,0)

    def test_disabled_or_fresh_keeps_the_existing_sampling_cache(self):
        for enabled,fresh in ((False,False),(True,True)):
            with mock.patch.object(disk_cache,'save',wraps=disk_cache.save) as save, \
                    mock.patch.object(disk_cache,'load',wraps=disk_cache.load) as load:
                run(self.graph(enabled=enabled,fresh=fresh,strength=0.70,prot_mode='full',
                               feature_guard=0.0,tail_noise_aug=0.0,seam_adapter_strength=0.0))
                run(self.graph(enabled=enabled,fresh=fresh,manifest='next',strength=0.35,prot_mode='contrast_only',
                               feature_guard=0.55,tail_noise_aug=0.08,seam_adapter_strength=0.5))
            self.assertNotIn('TestProtectedSampler',RAN)
            self.assertEqual(save.call_count,1)
            self.assertEqual(load.call_count,1)

    def test_bridge_replacement_and_layer_pass_through_keeps_cache_hits(self):
        for kind in ('bridge','replacement','layer'):
            for manifest in ('a','next'):
                graph=self.graph(kind=kind,manifest=manifest)
                graph['cache']['inputs']['namespace']=kind
                run(graph)
            self.assertNotIn('TestProtectedSampler',RAN)


class WeightFingerprintTest(unittest.TestCase):
    def setUp(self):
        self.weights = tempfile.mkdtemp(prefix="h3c-weights-")
        self.addCleanup(shutil.rmtree, self.weights, True)

    def _write_weight(self, folder, name, payload, bump_ns=0):
        path = os.path.join(self.weights, folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(payload)
        if bump_ns:
            st = os.stat(path)
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + bump_ns))
        return path

    def _resolve(self, folder, filename):
        path = os.path.join(self.weights, folder, filename)
        return path if os.path.isfile(path) else None

    def _graph(self):
        return DynamicPrompt({
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "model.safetensors", "weight_dtype": "default"}},
            "2": {"class_type": "LoraLoaderModelOnly",
                  "inputs": {"model": ["1", 0], "lora_name": "detail.safetensors", "strength_model": 0.8}},
            "3": {"class_type": "Power Lora Loader (rgthree)",
                  "inputs": {"model": ["2", 0], "lora_1": {"on": True, "lora": "stack.safetensors", "strength": 0.5},
                             "lora_2": {"on": False, "lora": "off.safetensors", "strength": 1.0}}},
            "4": {"class_type": "VAELoader", "inputs": {"vae_name": "video_vae.safetensors"}},
            "5": {"class_type": "DualCLIPLoader",
                  "inputs": {"clip_name1": "t5.safetensors", "clip_name2": "clip_l.safetensors"}},
            "6": {"class_type": "TestTimeline", "inputs": {}},
            "7": {"class_type": "Sampler",
                  "inputs": {"model": ["3", 0], "vae": ["4", 0], "clip": ["5", 0], "latent": ["6", 0]}},
            "8": {"class_type": "H3C_DiskCache", "inputs": {"result": ["7", 0], "keys.key0": ["6", 0]}},
        })

    def test_in_place_weight_overwrites_invalidate_the_cache_key(self):
        self._write_weight("diffusion_models", "model.safetensors", b"model-v1" * 16)
        self._write_weight("loras", "detail.safetensors", b"lora-v1" * 16)
        self._write_weight("loras", "stack.safetensors", b"stack-v1" * 16)
        self._write_weight("vae", "video_vae.safetensors", b"vae-v1" * 16)
        self._write_weight("text_encoders", "t5.safetensors", b"clip-v1" * 16)

        with mock.patch.object(disk_cache, "node_class", lambda name: None), \
                mock.patch.object(disk_cache.folder_paths, "get_full_path", side_effect=self._resolve):
            def current_key():
                return disk_cache.describe_key(self._graph(), "8", "first_pass", {"key0": latent_for(1)})[0]

            k0 = current_key()
            self.assertEqual(k0, current_key())

            self._write_weight("diffusion_models", "model.safetensors", b"model-v2" * 16, bump_ns=2_000_000)
            k1 = current_key()
            self.assertNotEqual(k0, k1)

            self._write_weight("loras", "detail.safetensors", b"lora-v2" * 16, bump_ns=2_000_000)
            k2 = current_key()
            self.assertNotEqual(k1, k2)

            self._write_weight("loras", "stack.safetensors", b"stack-v2" * 16, bump_ns=2_000_000)
            k3 = current_key()
            self.assertNotEqual(k2, k3)

            self._write_weight("vae", "video_vae.safetensors", b"vae-v2" * 16, bump_ns=2_000_000)
            k4 = current_key()
            self.assertNotEqual(k3, k4)

            self._write_weight("text_encoders", "t5.safetensors", b"clip-v2" * 16, bump_ns=2_000_000)
            k5 = current_key()
            self.assertNotEqual(k4, k5)

    def test_unresolved_weights_fall_back_to_literal_filenames(self):
        with mock.patch.object(disk_cache, "node_class", lambda name: None), \
                mock.patch.object(disk_cache.folder_paths, "get_full_path", return_value=None):
            key, _ = disk_cache.describe_key(self._graph(), "8", "first_pass", {"key0": latent_for(1)})
        self.assertEqual(len(key), 64)

    def test_list_stack_wrapped_value_and_inline_lora_overwrites_invalidate_key(self):
        self._write_weight("loras", "wrapped.safetensors", b"wrap-v1" * 16)
        self._write_weight("loras", "disabled.safetensors", b"off-v1" * 16)
        self._write_weight("loras", "tuple_lora.safetensors", b"tup-v1" * 16)
        self._write_weight("loras", "inline.safetensors", b"inl-v1" * 16)

        def stacked_graph():
            return DynamicPrompt({
                "1": {"class_type": "Lora Loader (LoraManager)", "inputs": {
                    "text": "<lora:disabled.safetensors:1.0>",
                    "loras": {"__value__": [
                        {"name": "wrapped.safetensors", "strength": 0.8, "active": True},
                        {"name": "disabled.safetensors", "strength": 1.0, "active": False},
                    ]},
                }},
                "2": {"class_type": "LoraStacker", "inputs": {
                    "model": ["1", 0],
                    "lora_stack": [("tuple_lora.safetensors", 0.75, 1.0)],
                }},
                "3": {"class_type": "InlineLoraNode", "inputs": {
                    "model": ["2", 0],
                    "text": "cinematic <lora:inline.safetensors:0.6>",
                }},
                "4": {"class_type": "TestTimeline", "inputs": {}},
                "5": {"class_type": "Sampler", "inputs": {"model": ["3", 0], "latent": ["4", 0]}},
                "6": {"class_type": "H3C_DiskCache", "inputs": {"result": ["5", 0], "keys.key0": ["4", 0]}},
            })

        with mock.patch.object(disk_cache, "node_class", lambda name: None), \
                mock.patch.object(disk_cache.folder_paths, "get_full_path", side_effect=self._resolve):
            def current_key():
                return disk_cache.describe_key(stacked_graph(), "6", "first_pass", {"key0": latent_for(1)})[0]

            k0 = current_key()
            # Overwriting a disabled LoRA (even when echoed in companion text) does not bust the key.
            self._write_weight("loras", "disabled.safetensors", b"off-v2" * 16, bump_ns=2_000_000)
            self.assertEqual(k0, current_key())

            self._write_weight("loras", "wrapped.safetensors", b"wrap-v2" * 16, bump_ns=2_000_000)
            k1 = current_key()
            self.assertNotEqual(k0, k1)

            self._write_weight("loras", "tuple_lora.safetensors", b"tup-v2" * 16, bump_ns=2_000_000)
            k2 = current_key()
            self.assertNotEqual(k1, k2)

            self._write_weight("loras", "inline.safetensors", b"inl-v2" * 16, bump_ns=2_000_000)
            k3 = current_key()
            self.assertNotEqual(k2, k3)


class ContinuationModelTest(unittest.TestCase):
    def _graph(self, *, base_strength=0.5, cont_strength=1.0, link_continuation=True,
               seam_lora_strength=None, seam_lora_scoped=None):
        cont_inputs = {"model": ["base", 0], "segment": ["tl", 3]}
        if link_continuation:
            cont_inputs["continuation_model"] = ["cont", 0]
        if seam_lora_strength is not None:
            cont_inputs["seam_lora_strength"] = seam_lora_strength
        if seam_lora_scoped is not None:
            cont_inputs["seam_lora_scoped"] = seam_lora_scoped
        return DynamicPrompt({
            "base": {"class_type": "LoraLoaderModelOnly",
                     "inputs": {"lora_name": "base.safetensors", "strength_model": base_strength}},
            "cont": {"class_type": "LoraLoaderModelOnly",
                     "inputs": {"model": ["base", 0], "lora_name": "cont.safetensors", "strength_model": cont_strength}},
            "tl": {"class_type": "TestTimeline", "inputs": {}},
            "switch": {"class_type": "H3C_ContinuationModel", "inputs": cont_inputs},
            "s1": {"class_type": "Sampler", "inputs": {"model": ["switch", 0], "latent": ["tl", 1]}},
            "cache": {"class_type": "H3C_DiskCache", "inputs": {"result": ["s1", 0], "keys.key0": ["tl", 1]}},
        })

    def _exec_list(self, segment):
        entry = types.SimpleNamespace(outputs=(None, None, None, [segment]))
        return types.SimpleNamespace(output_cache=types.SimpleNamespace(get_local=lambda nid: entry if nid == "tl" else None))

    def test_fresh_and_continuing_branches_hash_only_the_active_branch(self):
        fresh = types.SimpleNamespace(carried_video=None)
        continuing = types.SimpleNamespace(carried_video=torch.zeros(1))
        with mock.patch.object(disk_cache, "node_class", lambda name: None):
            def key_for(segment, **kw):
                return disk_cache.describe_key(self._graph(**kw), "cache", "ns", {"key0": latent_for(1)},
                                               self._exec_list(segment))[0]

            # Fresh: inactive continuation_model edits do not bust cache; active model edits do.
            self.assertEqual(key_for(fresh, cont_strength=0.2), key_for(fresh, cont_strength=0.9))
            self.assertNotEqual(key_for(fresh, base_strength=0.2), key_for(fresh, base_strength=0.9))

            # Continuing with continuation_model linked: edits to active continuation_model bust cache.
            self.assertNotEqual(key_for(continuing, cont_strength=0.2), key_for(continuing, cont_strength=0.9))
            self.assertNotEqual(key_for(fresh), key_for(continuing))

            # Continuing without continuation_model linked falls back to model branch.
            self.assertEqual(key_for(continuing, link_continuation=False, base_strength=0.5),
                             key_for(fresh, link_continuation=False, base_strength=0.5))

    def test_seam_lora_settings_and_bundled_weights_affect_continuing_hash_only_when_active(self):
        from h3_continuity import continuity_resolution

        weights_dir = tempfile.mkdtemp(prefix="h3c-seam-lora-")
        self.addCleanup(shutil.rmtree, weights_dir, True)
        seam_path = os.path.join(weights_dir, continuity_resolution.SEAM_LORA_FILENAME)
        with open(seam_path, "wb") as handle:
            handle.write(b"seam-lora-v1" * 16)

        fresh = types.SimpleNamespace(carried_video=None)
        continuing = types.SimpleNamespace(carried_video=torch.zeros(1))
        with mock.patch.object(disk_cache, "node_class", lambda name: None), \
                mock.patch.object(continuity_resolution, "seam_lora_path", return_value=seam_path):
            def key_for(segment, **kw):
                return disk_cache.describe_key(self._graph(**kw), "cache", "ns", {"key0": latent_for(1)},
                                               self._exec_list(segment))[0]

            # Fresh clip ignores seam_lora_strength and seam_lora_scoped.
            self.assertEqual(
                key_for(fresh, seam_lora_strength=0.0, seam_lora_scoped=False),
                key_for(fresh, seam_lora_strength=0.8, seam_lora_scoped=True),
            )
            # Continuing clip with strength 0.0 ignores seam_lora_scoped and matches omitted default.
            k_zero_off = key_for(continuing, seam_lora_strength=0.0, seam_lora_scoped=False)
            k_zero_on = key_for(continuing, seam_lora_strength=0.0, seam_lora_scoped=True)
            k_omitted = key_for(continuing)
            self.assertEqual(k_omitted, k_zero_off)
            self.assertEqual(k_zero_off, k_zero_on)

            # Continuing clip with strength > 0 invalidates on strength, scoped toggle, and file bytes.
            k_active_global = key_for(continuing, seam_lora_strength=0.8, seam_lora_scoped=False)
            k_active_scoped = key_for(continuing, seam_lora_strength=0.8, seam_lora_scoped=True)
            self.assertNotEqual(k_zero_off, k_active_global)
            self.assertNotEqual(k_active_global, k_active_scoped)

            with open(seam_path, "wb") as handle:
                handle.write(b"seam-lora-v2" * 16)
            st = os.stat(seam_path)
            os.utime(seam_path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))
            k_active_v2 = key_for(continuing, seam_lora_strength=0.8, seam_lora_scoped=False)
            self.assertNotEqual(k_active_global, k_active_v2)

    def test_missing_or_invalid_segment_raises_uncacheable(self):
        with mock.patch.object(disk_cache, "node_class", lambda name: None):
            with self.assertRaises(disk_cache.Uncacheable):
                disk_cache.describe_key(self._graph(), "cache", "ns", {"key0": latent_for(1)}, execution_list=None)
            with self.assertRaises(disk_cache.Uncacheable):
                disk_cache.describe_key(self._graph(), "cache", "ns", {"key0": latent_for(1)},
                                        self._exec_list(object()))


class ClipLoraRouterTest(unittest.TestCase):
    def setUp(self):
        self.weights = tempfile.mkdtemp(prefix="h3c-router-weights-")
        self.addCleanup(shutil.rmtree, self.weights, True)

    def _write_lora(self, name, payload, bump_ns=0):
        path = os.path.join(self.weights, "loras", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(payload)
        if bump_ns:
            st = os.stat(path)
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + bump_ns))
        return path

    def _resolve(self, folder, filename):
        path = os.path.join(self.weights, folder, filename)
        return path if os.path.isfile(path) else None

    def _graph(self, *, base_strength=0.5, cont_strength=1.0, clip_name="t5.safetensors",
               stack_tag="s1", link_continuation=True):
        router_inputs = {
            "model": ["base", 0],
            "segment": ["tl", 3],
            "clip": ["clip_loader", 0],
            "lora_stack": ["stack_loader", 0],
        }
        if link_continuation:
            router_inputs["continuation_model"] = ["cont", 0]
        return DynamicPrompt({
            "base": {"class_type": "LoraLoaderModelOnly",
                     "inputs": {"lora_name": "base.safetensors", "strength_model": base_strength}},
            "cont": {"class_type": "LoraLoaderModelOnly",
                     "inputs": {"model": ["base", 0], "lora_name": "cont.safetensors", "strength_model": cont_strength}},
            "clip_loader": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name}},
            "stack_loader": {"class_type": "LoraStacker", "inputs": {"tag": stack_tag}},
            "tl": {"class_type": "TestTimeline", "inputs": {}},
            "router": {"class_type": "H3C_ClipLoraRouter", "inputs": router_inputs},
            "s1": {"class_type": "Sampler", "inputs": {"model": ["router", 0], "latent": ["tl", 1]}},
            "cache": {"class_type": "H3C_DiskCache", "inputs": {"result": ["s1", 0], "keys.key0": ["tl", 1]}},
        })

    def _exec_list(self, segment):
        entry = types.SimpleNamespace(outputs=(None, None, None, [segment]))
        return types.SimpleNamespace(output_cache=types.SimpleNamespace(get_local=lambda nid: entry if nid == "tl" else None))

    def test_hashes_active_branch_preserved_links_and_normalized_lora_overrides(self):
        self._write_lora("clip_style.safetensors", b"style-v1" * 16)
        self._write_lora("disabled.safetensors", b"off-v1" * 16)

        fresh_empty = types.SimpleNamespace(carried_video=None, lora_overrides=[])
        fresh_ignored = types.SimpleNamespace(
            carried_video=None,
            lora_overrides=[
                {"name": "disabled.safetensors", "enabled": False, "strength_model": 1.0},
                {"name": "clip_style.safetensors", "enabled": True, "strength_model": 0.0, "strength_clip": 0.0},
                {"name": "None", "enabled": True, "strength_model": 0.5},
            ],
        )
        fresh_active = types.SimpleNamespace(
            carried_video=None,
            lora_overrides=[{"name": "clip_style.safetensors", "enabled": True, "strength_model": 0.7, "strength_clip": 0.3}],
        )
        cont_active = types.SimpleNamespace(
            carried_video=torch.zeros(1),
            lora_overrides=[{"name": "clip_style.safetensors", "enabled": True, "strength_model": 0.7, "strength_clip": 0.3}],
        )

        with mock.patch.object(disk_cache, "node_class", lambda name: None), \
                mock.patch.object(disk_cache.folder_paths, "get_full_path", side_effect=self._resolve):
            def key_for(segment, **kw):
                return disk_cache.describe_key(self._graph(**kw), "cache", "ns", {"key0": latent_for(1)},
                                               self._exec_list(segment))[0]

            k_empty = key_for(fresh_empty)
            self.assertEqual(k_empty, key_for(fresh_ignored))
            self.assertEqual(k_empty, key_for(fresh_empty, cont_strength=0.2))
            self.assertNotEqual(k_empty, key_for(fresh_empty, clip_name="clip_l.safetensors"))
            self.assertNotEqual(k_empty, key_for(fresh_empty, stack_tag="s2"))

            k_active = key_for(fresh_active)
            self.assertNotEqual(k_empty, k_active)
            self.assertNotEqual(k_active, key_for(cont_active))

            self._write_lora("clip_style.safetensors", b"style-v2" * 16, bump_ns=2_000_000)
            self.assertNotEqual(k_active, key_for(fresh_active))

    def test_missing_or_invalid_segment_raises_uncacheable(self):
        with mock.patch.object(disk_cache, "node_class", lambda name: None):
            with self.assertRaises(disk_cache.Uncacheable):
                disk_cache.describe_key(self._graph(), "cache", "ns", {"key0": latent_for(1)}, execution_list=None)
            with self.assertRaises(disk_cache.Uncacheable):
                disk_cache.describe_key(self._graph(), "cache", "ns", {"key0": latent_for(1)},
                                        self._exec_list(object()))


class ContinuitySchemaDriftTest(unittest.TestCase):
    def test_every_continuity_node_schema_input_is_classified_by_shared_resolver(self):
        from h3_continuity import continuity_resolution, protection, windows

        node_classes = {
            "H3C_ContinuationModel": continuity.H3C_ContinuationModel,
            "H3C_ClipLoraRouter": continuity.H3C_ClipLoraRouter,
            "H3C_ContinuityProtection": protection.H3C_ContinuityProtection,
            "H3C_ContextWindows": windows.H3C_ContextWindows,
            "H3C_SigmasTail": continuity.H3C_SigmasTail,
        }
        for node_id, cls in node_classes.items():
            schema = cls.define_schema()
            schema_inputs = {inp.id for inp in schema.inputs}
            classified_inputs = set(continuity_resolution.CONTINUITY_NODE_INPUTS[node_id].keys())
            self.assertEqual(
                schema_inputs,
                classified_inputs,
                f"Schema drift on {node_id}: unclassified={sorted(schema_inputs - classified_inputs)}, "
                f"stale={sorted(classified_inputs - schema_inputs)}",
            )


class ContinuationModelSchedulerTest(unittest.TestCase):
    def setUp(self):
        SchedulerTest.setUp(self)

        def timeline_output(width, box, manifest, continuing):
            seg = types.SimpleNamespace(carried_video=torch.zeros(1) if continuing else None)
            return ([[torch.full((1, 3, 4), float(box)), {}]], latent_for(box), 7, seg)

        extras = {
            "TestContTimeline": stand_in(
                "TestContTimeline",
                {"width": "INT", "box": "INT", "manifest": "STRING", "continuing": "BOOLEAN"},
                ("CONDITIONING", "LATENT", "INT", "H3C_SEGMENT"),
                timeline_output,
            ),
            "TestModelLoader": stand_in("TestModelLoader", {"tag": "STRING"}, ("MODEL",), lambda tag: (tag,)),
            "TestModelSampler": stand_in(
                "TestModelSampler",
                {"model": "MODEL", "positive": "CONDITIONING", "latent": "LATENT", "seed": "INT", "steps": "INT"},
                ("LATENT",),
                lambda model, positive, latent, seed, steps: sampled(positive, latent, seed, steps),
            ),
            "H3C_ContinuationModel": continuity.H3C_ContinuationModel,
        }
        patch = mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, extras)
        patch.start()
        self.addCleanup(patch.stop)

    def _graph(self, *, continuing=False, base_tag="base-v1", cont_tag="cont-v1", manifest="a"):
        graph = prompt(manifest=manifest)
        graph["tl"]["class_type"] = "TestContTimeline"
        graph["tl"]["inputs"]["continuing"] = continuing
        graph["base"] = {"class_type": "TestModelLoader", "inputs": {"tag": base_tag}}
        graph["cont"] = {"class_type": "TestModelLoader", "inputs": {"tag": cont_tag}}
        graph["switch"] = {
            "class_type": "H3C_ContinuationModel",
            "inputs": {"model": ["base", 0], "segment": ["tl", 3], "continuation_model": ["cont", 0]},
        }
        graph["s1"]["class_type"] = "TestModelSampler"
        graph["s1"]["inputs"]["model"] = ["switch", 0]
        return graph

    def test_fresh_and_continuing_runs_cache_and_ignore_inactive_branch_edits(self):
        run(self._graph(continuing=False, base_tag="base-v1", cont_tag="cont-v1"))
        self.assertIn("TestModelSampler", RAN)
        run(self._graph(continuing=False, base_tag="base-v1", cont_tag="cont-v2", manifest="b"))
        self.assertNotIn("TestModelSampler", RAN)

        run(self._graph(continuing=True, base_tag="base-v1", cont_tag="cont-v1"))
        self.assertIn("TestModelSampler", RAN)
        run(self._graph(continuing=True, base_tag="base-v2", cont_tag="cont-v1", manifest="c"))
        self.assertNotIn("TestModelSampler", RAN)
        run(self._graph(continuing=True, base_tag="base-v2", cont_tag="cont-v2", manifest="d"))
        self.assertIn("TestModelSampler", RAN)


class ContextWindowsSchedulerTest(unittest.TestCase):
    def setUp(self):
        SchedulerTest.setUp(self)
        from h3_continuity import windows

        def timeline_output(width, box, manifest, frames):
            seg = types.SimpleNamespace(frames=frames)
            return ([[torch.full((1, 3, 4), float(box)), {}]], latent_for(box), 7, seg)

        class _FakeCoreWindows:
            @classmethod
            def execute(cls, model, length, overlap, fuse_method, freenoise, split_conds_to_windows=False):
                return types.SimpleNamespace(
                    args=(f"{model}:win({length},{overlap},{fuse_method},{freenoise},{split_conds_to_windows})",)
                )

        extras = {
            "TestWinTimeline": stand_in(
                "TestWinTimeline",
                {"width": "INT", "box": "INT", "manifest": "STRING", "frames": "INT"},
                ("CONDITIONING", "LATENT", "INT", "H3C_SEGMENT"),
                timeline_output,
            ),
            "TestWinModelLoader": stand_in("TestWinModelLoader", {"tag": "STRING"}, ("MODEL",), lambda tag: (tag,)),
            "TestWinInt": stand_in("TestWinInt", {"value": "INT"}, ("INT",), lambda value: (value,)),
            "TestWinSampler": stand_in(
                "TestWinSampler",
                {"model": "MODEL", "positive": "CONDITIONING", "latent": "LATENT", "seed": "INT", "steps": "INT"},
                ("LATENT",),
                lambda model, positive, latent, seed, steps: sampled(positive, latent, seed, steps),
            ),
            "H3C_ContextWindows": windows.H3C_ContextWindows,
        }
        for patch in (
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, extras),
            mock.patch.object(windows, "_core", return_value=_FakeCoreWindows),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def _graph(
        self,
        *,
        frames=124,
        context_length=124,
        context_overlap=39,
        fuse_method="pyramid",
        freenoise=True,
        split_conds_to_windows=False,
        min_frames=0,
        manifest="a",
        linked_length=None,
    ):
        graph = prompt(manifest=manifest)
        graph["tl"]["class_type"] = "TestWinTimeline"
        graph["tl"]["inputs"]["frames"] = frames
        graph["model"] = {"class_type": "TestWinModelLoader", "inputs": {"tag": "base-v1"}}
        win_inputs = {
            "model": ["model", 0],
            "context_length": context_length,
            "context_overlap": context_overlap,
            "fuse_method": fuse_method,
            "freenoise": freenoise,
            "split_conds_to_windows": split_conds_to_windows,
            "segment": ["tl", 3],
            "min_frames": min_frames,
        }
        if linked_length is not None:
            graph["len_node"] = {"class_type": "TestWinInt", "inputs": {"value": linked_length}}
            win_inputs["context_length"] = ["len_node", 0]
        graph["win"] = {"class_type": "H3C_ContextWindows", "inputs": win_inputs}
        graph["s1"]["class_type"] = "TestWinSampler"
        graph["s1"]["inputs"]["model"] = ["win", 0]
        return graph

    def test_context_windows_with_segment_hits_cache_on_skipped_and_windowed_clips(self):
        # Short clip (skipped): repeated run hits cache even when unused window settings change.
        run(self._graph(frames=124, fuse_method="pyramid", freenoise=True, manifest="a"))
        self.assertIn("TestWinSampler", RAN)
        run(self._graph(frames=124, fuse_method="flat", freenoise=False, context_overlap=22, manifest="b"))
        self.assertNotIn("TestWinSampler", RAN)

        # Long clip (windowed): misses cache, then hits when min_frames stays below frames, misses on setting change.
        run(self._graph(frames=209, fuse_method="pyramid", min_frames=0, manifest="c"))
        self.assertIn("TestWinSampler", RAN)
        run(self._graph(frames=209, fuse_method="pyramid", min_frames=100, manifest="d"))
        self.assertNotIn("TestWinSampler", RAN)
        run(self._graph(frames=209, fuse_method="flat", min_frames=100, manifest="e"))
        self.assertIn("TestWinSampler", RAN)

        # Standalone linked numeric input hits cache across runs (consistent between check_lazy_status and execute).
        run(self._graph(frames=209, linked_length=124, manifest="f"))
        self.assertIn("TestWinSampler", RAN)
        run(self._graph(frames=209, linked_length=124, manifest="g"))
        self.assertNotIn("TestWinSampler", RAN)


class SigmasTailAndMultiWindowProtectionSchedulerTest(unittest.TestCase):
    def setUp(self):
        SchedulerTest.setUp(self)
        from h3_continuity import protection, windows
        from tests.python.test_protection_latent import carried
        from tests.python.test_protection_sampling import patcher

        def timeline_output(width, box, manifest, fresh, frames, cut_memory):
            with torch.random.fork_rng():
                torch.manual_seed(42)
                latent, segment, _ = carried()
            segment.frames = frames
            if fresh or cut_memory:
                segment.carried_video = None
                segment.carried_audio = None
                segment.ending_video = None
                segment.ending_audio = None
                segment.context_frames = 0
            if cut_memory:
                segment.protection_source = {"mode": "cut_memory"}
            return ([[torch.full((1, 3, 4), float(box)), {}]], latent, 7, segment)

        class _FakeCoreWindows:
            @classmethod
            def execute(cls, model, length, overlap, fuse_method, freenoise, split_conds_to_windows=False):
                cloned = model.clone()
                cloned.model_options = dict(getattr(model, "model_options", {}) or {})
                cloned.model_options["context_handler"] = types.SimpleNamespace(
                    context_length=length, context_overlap=overlap
                )
                return types.SimpleNamespace(args=(cloned,))

        extras = {
            "TestComboTimeline": stand_in(
                "TestComboTimeline",
                {
                    "width": "INT",
                    "box": "INT",
                    "manifest": "STRING",
                    "fresh": "BOOLEAN",
                    "frames": "INT",
                    "cut_memory": "BOOLEAN",
                },
                ("CONDITIONING", "LATENT", "INT", "H3C_SEGMENT"),
                timeline_output,
            ),
            "TestComboModel": stand_in("TestComboModel", {}, ("MODEL",), lambda: (patcher(),)),
            "TestComboSigmas": stand_in(
                "TestComboSigmas",
                {},
                ("SIGMAS",),
                lambda: (torch.tensor([1.0, 0.7, 0.4, 0.2, 0.0], dtype=torch.float32),),
            ),
            "TestComboSampler": stand_in(
                "TestComboSampler",
                {
                    "model": "MODEL",
                    "positive": "CONDITIONING",
                    "latent": "LATENT",
                    "sigmas": "SIGMAS",
                    "seed": "INT",
                    "steps": "INT",
                },
                ("LATENT",),
                lambda model, positive, latent, sigmas, seed, steps: sampled(positive, latent, seed, steps),
            ),
            "H3C_ContextWindows": windows.H3C_ContextWindows,
            "H3C_ContinuityProtection": protection.H3C_ContinuityProtection,
            "H3C_SigmasTail": continuity.H3C_SigmasTail,
        }
        for patch in (
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, extras),
            mock.patch.object(windows, "_core", return_value=_FakeCoreWindows),
            mock.patch.object(
                protection,
                "load_anchors",
                return_value=(
                    torch.ones(1, 24, 1, 4, 4),
                    None,
                    {"method": protection.METHOD, "source_stamp": [1, 2], "capstone_suppressed": "guide"},
                ),
            ),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def _graph(
        self,
        *,
        fresh=False,
        cut_memory=False,
        frames=209,
        manifest="a",
        tail_steps=3,
        tail_strength=0.0,
        context_length=124,
        context_overlap=39,
        on_context_windows="auto",
        prot_enabled=True,
        prot_strength=0.7,
    ):
        graph = prompt(manifest=manifest)
        graph["tl"]["class_type"] = "TestComboTimeline"
        graph["tl"]["inputs"]["fresh"] = fresh
        graph["tl"]["inputs"]["frames"] = frames
        graph["tl"]["inputs"]["cut_memory"] = cut_memory
        graph["model"] = {"class_type": "TestComboModel", "inputs": {}}
        graph["sigmas"] = {"class_type": "TestComboSigmas", "inputs": {}}
        graph["win"] = {
            "class_type": "H3C_ContextWindows",
            "inputs": {
                "model": ["model", 0],
                "context_length": context_length,
                "context_overlap": context_overlap,
                "fuse_method": "pyramid",
                "freenoise": True,
                "split_conds_to_windows": False,
                "segment": ["tl", 3],
                "min_frames": 0,
            },
        }
        graph["protect"] = {
            "class_type": "H3C_ContinuityProtection",
            "inputs": {
                "model": ["win", 0],
                "latent": ["tl", 1],
                "segment": ["tl", 3],
                "enabled": prot_enabled,
                "strength": prot_strength,
                "on_context_windows": on_context_windows,
            },
        }
        graph["tail"] = {
            "class_type": "H3C_SigmasTail",
            "inputs": {
                "sigmas": ["sigmas", 0],
                "tail_steps": tail_steps,
                "strength": tail_strength,
                "segment": ["tl", 3],
            },
        }
        graph["s1"]["class_type"] = "TestComboSampler"
        graph["s1"]["inputs"].update(model=["protect", 0], latent=["protect", 1], sigmas=["tail", 0])
        return graph

    def test_multi_window_auto_protection_and_sigmas_tail_hit_and_invalidate_cache(self):
        # Multi-window pure cut_memory clip: protection auto-passes through, cache saves and hits on repeat run.
        run(self._graph(cut_memory=True, frames=209, tail_strength=0.0, prot_strength=0.7, manifest="a"))
        self.assertIn("TestComboSampler", RAN)
        run(self._graph(cut_memory=True, frames=209, tail_strength=0.0, prot_strength=0.3, manifest="b"))
        self.assertNotIn("TestComboSampler", RAN)

        # Multi-window continuing clip with protection enabled: windowed protection requires a live receipt -> bypasses cache.
        run(self._graph(fresh=False, frames=209, prot_enabled=True, manifest="c0"))
        self.assertIn("TestComboSampler", RAN)
        run(self._graph(fresh=False, frames=209, prot_enabled=True, manifest="c1"))
        self.assertIn("TestComboSampler", RAN)

        # Enabling SigmasTail on continuing clip (protection disabled) misses cache, hits on repeat, misses on tail_steps change.
        run(self._graph(fresh=False, frames=209, prot_enabled=False, tail_strength=0.5, tail_steps=3, manifest="c"))
        self.assertIn("TestComboSampler", RAN)
        run(self._graph(fresh=False, frames=209, prot_enabled=False, tail_strength=0.5, tail_steps=3, manifest="d"))
        self.assertNotIn("TestComboSampler", RAN)
        run(self._graph(fresh=False, frames=209, prot_enabled=False, tail_strength=0.5, tail_steps=4, manifest="e"))
        self.assertIn("TestComboSampler", RAN)

        # Fresh single-window clip: both ContextWindows and SigmasTail pass through regardless of unused settings.
        run(self._graph(fresh=True, frames=107, tail_strength=0.5, tail_steps=3, context_length=124, manifest="f"))
        self.assertIn("TestComboSampler", RAN)
        run(self._graph(fresh=True, frames=107, tail_strength=1.2, tail_steps=8, context_length=141, manifest="g"))
        self.assertNotIn("TestComboSampler", RAN)

        # Single-window continuing clip: protection runs and bypasses disk cache.
        run(self._graph(fresh=False, frames=107, manifest="h"))
        self.assertIn("TestComboSampler", RAN)
        run(self._graph(fresh=False, frames=107, manifest="i"))
        self.assertIn("TestComboSampler", RAN)


class HardeningTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-disk-cache-harden-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.patch_root = mock.patch.object(disk_cache, "cache_root", lambda: self.root)
        self.patch_root.start()
        self.addCleanup(self.patch_root.stop)

    def _record(self, key, tag="v1"):
        return {
            "version": disk_cache.VERSION,
            "namespace": "ns",
            "key": key,
            "graph": f"g-{tag}",
            "keys": {"key0": {"digest": f"d-{tag}", "source": "TestTimeline output 0", "parts": {}}},
        }

    def _all_files(self, namespace="ns"):
        base = os.path.join(self.root, namespace)
        found = []
        if not os.path.isdir(base):
            return found
        for dirpath, _, filenames in os.walk(base):
            for name in filenames:
                found.append(os.path.join(dirpath, name))
        return found

    def test_save_uses_mkstemp_fsync_retryable_replace_and_cleans_up_on_error(self):
        key = "a" * 64
        mkstemp_calls = []
        fsync_calls = []
        replace_attempts = {}

        real_mkstemp = tempfile.mkstemp
        real_fsync = os.fsync
        real_replace = os.replace

        def spy_mkstemp(*args, **kwargs):
            fd, path = real_mkstemp(*args, **kwargs)
            mkstemp_calls.append(path)
            return fd, path

        def spy_fsync(fd):
            fsync_calls.append(fd)
            return real_fsync(fd)

        def flaky_replace(src, dst):
            count = replace_attempts.get(dst, 0) + 1
            replace_attempts[dst] = count
            if count == 1:
                raise PermissionError("simulated Windows lock")
            return real_replace(src, dst)

        with mock.patch.object(disk_cache.tempfile, "mkstemp", side_effect=spy_mkstemp), \
                mock.patch.object(disk_cache.os, "fsync", side_effect=spy_fsync), \
                mock.patch.object(disk_cache.os, "replace", side_effect=flaky_replace), \
                mock.patch.object(disk_cache.time, "sleep", lambda _: None):
            disk_cache.save("ns", key, latent_for(1), self._record(key))

        self.assertEqual(len(mkstemp_calls), 2)
        self.assertEqual(len(fsync_calls), 2)
        self.assertEqual(len(replace_attempts), 2)
        self.assertTrue(all(n == 2 for n in replace_attempts.values()))
        self.assertFalse(any(p.endswith(".tmp") for p in self._all_files("ns")))

        # Failure during save_file must not leave orphaned .tmp files behind.
        key2 = "b" * 64
        with mock.patch.object(disk_cache, "save_file", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                disk_cache.save("ns", key2, latent_for(2), self._record(key2))
        self.assertFalse(any(p.endswith(".tmp") for p in self._all_files("ns")))

    def test_concurrent_saves_leave_no_tmp_files_and_valid_entries(self):
        import threading

        keys = [f"{i:064x}" for i in range(6)]
        errors = []

        def worker(idx):
            try:
                for round_idx in range(3):
                    k = keys[(idx + round_idx) % len(keys)]
                    disk_cache.save("ns", k, latent_for(idx + 1), self._record(k, f"t{idx}-{round_idx}"))
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)

        self.assertEqual(errors, [])
        self.assertFalse(any(p.endswith(".tmp") for p in self._all_files("ns")))
        for k in keys:
            self.assertTrue(disk_cache.has("ns", k))
            loaded = disk_cache.load("ns", k)
            self.assertIn("samples", loaded)

    def test_entry_cap_evicts_lru_pair_and_stale_tmp_files(self):
        k1, k2, k3 = "1" * 64, "2" * 64, "3" * 64
        shard = os.path.join(self.root, "ns", "11")
        os.makedirs(shard, exist_ok=True)
        stale_tmp = os.path.join(shard, ".orphan_stale.tmp")
        fresh_tmp = os.path.join(shard, ".orphan_fresh.tmp")
        for p in (stale_tmp, fresh_tmp):
            with open(p, "wb") as f:
                f.write(b"partial")
        old_time = os.path.getmtime(stale_tmp) - 7200
        os.utime(stale_tmp, (old_time, old_time))

        with mock.patch.dict(os.environ, {
            disk_cache.ENV_MAX_ENTRIES: "2",
            disk_cache.ENV_STALE_TMP_SECONDS: "60",
        }):
            disk_cache.save("ns", k1, latent_for(1), self._record(k1, "1"))
            disk_cache.save("ns", k2, latent_for(2), self._record(k2, "2"))
            disk_cache.save("ns", k3, latent_for(3), self._record(k3, "3"))

        p1, s1 = disk_cache.entry_paths("ns", k1)
        p2, s2 = disk_cache.entry_paths("ns", k2)
        p3, s3 = disk_cache.entry_paths("ns", k3)
        self.assertFalse(os.path.exists(p1))
        self.assertFalse(os.path.exists(s1))
        self.assertTrue(os.path.isfile(p2) and os.path.isfile(s2))
        self.assertTrue(os.path.isfile(p3) and os.path.isfile(s3))
        self.assertFalse(os.path.exists(stale_tmp))
        self.assertTrue(os.path.isfile(fresh_tmp))

    def test_byte_cap_evicts_oldest_pairs_to_stay_within_limit(self):
        k1, k2, k3 = "a1" + "0" * 62, "b2" + "0" * 62, "c3" + "0" * 62
        disk_cache.save("ns", k1, latent_for(1), self._record(k1, "1"))
        p1, s1 = disk_cache.entry_paths("ns", k1)
        single_size = os.path.getsize(p1) + os.path.getsize(s1)
        cap = int(single_size * 2.5)

        with mock.patch.dict(os.environ, {disk_cache.ENV_MAX_BYTES: str(cap)}):
            disk_cache.save("ns", k2, latent_for(2), self._record(k2, "2"))
            disk_cache.save("ns", k3, latent_for(3), self._record(k3, "3"))

        self.assertFalse(os.path.exists(p1))
        self.assertFalse(os.path.exists(s1))
        self.assertTrue(disk_cache.has("ns", k2))
        self.assertTrue(disk_cache.has("ns", k3))
        total_bytes = sum(os.path.getsize(p) for p in self._all_files("ns"))
        self.assertLessEqual(total_bytes, cap)

    def test_cache_hit_updates_recency_so_reused_entry_survives_eviction(self):
        k1, k2, k3 = "01" + "a" * 62, "02" + "b" * 62, "03" + "c" * 62
        with mock.patch.dict(os.environ, {disk_cache.ENV_MAX_ENTRIES: "2"}):
            disk_cache.save("ns", k1, latent_for(1), self._record(k1, "1"))
            disk_cache.save("ns", k2, latent_for(2), self._record(k2, "2"))
            # Hit k1 so it becomes more recent than k2.
            disk_cache.load("ns", k1)
            disk_cache.save("ns", k3, latent_for(3), self._record(k3, "3"))

        self.assertTrue(disk_cache.has("ns", k1))
        self.assertFalse(disk_cache.has("ns", k2))
        self.assertTrue(disk_cache.has("ns", k3))

    def test_closest_difference_reads_at_most_bounded_records(self):
        import json as _json

        for i in range(40):
            key = f"{i:02x}" + "f" * 62
            _, sidecar = disk_cache.entry_paths("ns", key)
            os.makedirs(os.path.dirname(sidecar), exist_ok=True)
            with open(sidecar, "w", encoding="utf-8") as f:
                _json.dump(self._record(key, f"rec{i}"), f)

        target = self._record("ff" * 32, "miss")
        with mock.patch.dict(os.environ, {disk_cache.ENV_MISS_SCAN_LIMIT: "10"}), \
                mock.patch.object(disk_cache, "_read_sidecar", wraps=disk_cache._read_sidecar) as read_spy:
            disk_cache.closest_difference("ns", target)
        self.assertLessEqual(read_spy.call_count, 10)
        self.assertGreater(read_spy.call_count, 0)

    def test_has_validates_header_only_without_loading_tensors(self):
        key = "d" * 64
        disk_cache.save("ns", key, latent_for(1), self._record(key))
        real_safe_open = disk_cache.safe_open
        get_tensor_calls = []

        class HeaderOnlyProxy:
            def __init__(self, inner):
                self._inner = inner

            def __enter__(self):
                self._ctx = self._inner.__enter__()
                return self

            def __exit__(self, *args):
                return self._inner.__exit__(*args)

            def metadata(self):
                return self._ctx.metadata()

            def keys(self):
                return self._ctx.keys()

            def get_tensor(self, name):
                get_tensor_calls.append(name)
                return self._ctx.get_tensor(name)

        with mock.patch.object(disk_cache, "safe_open", side_effect=lambda *a, **k: HeaderOnlyProxy(real_safe_open(*a, **k))):
            self.assertTrue(disk_cache.has("ns", key))
        self.assertEqual(get_tensor_calls, [])

    def test_corrupt_and_truncated_entries_heal_in_same_execution(self):
        with mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {**STAND_INS, "H3C_DiskCache": disk_cache.H3C_DiskCache}):
            run(prompt())
            self.assertIn("TestSampler", RAN)
            expected = SEEN["TestSink"]["latent"]

            st_files = [p for p in self._all_files("first_pass") if p.endswith(".safetensors")]
            self.assertEqual(len(st_files), 1)
            st_path = st_files[0]

            # Truncate the cached .safetensors file.
            with open(st_path, "rb") as f:
                raw = f.read()
            with open(st_path, "wb") as f:
                f.write(raw[: max(1, len(raw) // 2)])

            # Same execution detects corruption in check_lazy_status, deletes broken pair, runs sampler, and heals.
            run(prompt(manifest="after truncate"))
            self.assertIn("TestSampler", RAN)
            healed = SEEN["TestSink"]["latent"]
            for a, b in zip(expected["samples"].tensors, healed["samples"].tensors):
                self.assertTrue(torch.equal(a, b))

            # Next run hits the healed cache without running the sampler.
            run(prompt(manifest="after heal"))
            self.assertNotIn("TestSampler", RAN)

            # Valid safetensors missing required h3c_disk_cache metadata also self-heals.
            from safetensors.torch import save_file
            save_file({"t0": torch.zeros(1)}, st_path, metadata={"other": "1"})
            run(prompt(manifest="after bad metadata"))
            self.assertIn("TestSampler", RAN)
            run(prompt(manifest="after bad metadata heal"))
            self.assertNotIn("TestSampler", RAN)

    def test_execute_guards_late_load_error_removes_entry_and_raises_retry_message(self):
        from safetensors import SafetensorError

        dynprompt = DynamicPrompt({
            "1": {"class_type": "TestTimeline", "inputs": {}},
            "2": {"class_type": "Sampler", "inputs": {"latent": ["1", 1]}},
            "3": {"class_type": "H3C_DiskCache", "inputs": {"result": ["2", 0], "keys.key0": ["1", 1]}},
        })
        with mock.patch.object(disk_cache, "node_class", lambda name: None):
            key, record = disk_cache.describe_key(dynprompt, "3", "ns", {"key0": latent_for(1)})
            disk_cache.save("ns", key, latent_for(1), record)
            path, sidecar = disk_cache.entry_paths("ns", key)
            self.assertTrue(os.path.isfile(path) and os.path.isfile(sidecar))

            hidden = types.SimpleNamespace(dynprompt=dynprompt, unique_id="3", execution_list=None)
            with mock.patch.object(disk_cache.H3C_DiskCache, "hidden", hidden, create=True), \
                    mock.patch.object(disk_cache, "load", side_effect=SafetensorError("late decode error")):
                with self.assertRaises(ValueError) as ctx:
                    disk_cache.H3C_DiskCache.execute(result=None, keys={"key0": latent_for(1)}, mode="use", namespace="ns")
            self.assertIn("queue the run again", str(ctx.exception))
            self.assertFalse(os.path.exists(path))
            self.assertFalse(os.path.exists(sidecar))


if __name__ == "__main__":
    unittest.main()
