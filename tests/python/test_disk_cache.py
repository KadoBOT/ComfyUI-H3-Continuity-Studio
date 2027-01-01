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

import numpy as np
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

    def test_unwrap_only_strips_comfy_lazy_dynamic_input_wrappers(self):
        self.assertEqual(disk_cache._unwrap(None, lazy=True), {})
        self.assertEqual(disk_cache._unwrap(["not", "a", "dict"], lazy=True), {})

        # Raw 2-tuples must stay intact under both lazy=True and lazy=False.
        raw = {"key0": (1280, 720), "key1": ("a", "b")}
        self.assertEqual(disk_cache._unwrap(raw, lazy=True), raw)
        self.assertEqual(disk_cache._unwrap(raw, lazy=False), raw)

        # ComfyUI lazy-wrapped dynamic inputs (inner, "keys.<name>") unwrap once under lazy=True.
        wrapped = {
            "key0": (42, "keys.key0"),
            "key1": ((1280, 720), "keys.key1"),
            "key2": (("a", "b"), "keys.key2"),
        }
        self.assertEqual(
            disk_cache._unwrap(wrapped, lazy=True),
            {"key0": 42, "key1": (1280, 720), "key2": ("a", "b")},
        )
        # Under lazy=False, values are returned unchanged even if shaped like a wrapper.
        self.assertEqual(disk_cache._unwrap(wrapped, lazy=False), wrapped)

        # Mismatched dynamic paths or non-2-tuples must not be unwrapped under lazy=True.
        mismatched = {
            "key0": (42, "keys.key1"),
            "key1": (1280, 720, "keys.key1"),
            "key2": ("keys.key2",),
        }
        self.assertEqual(disk_cache._unwrap(mismatched, lazy=True), mismatched)

    def test_unwrap_preserves_raw_2tuple_with_non_string_second_element(self):
        arr = np.array([1, 2, 3])
        raw_pair = ("meta", arr)

        unwrapped_lazy = disk_cache._unwrap({"key0": raw_pair}, lazy=True)
        self.assertIs(unwrapped_lazy["key0"], raw_pair)
        self.assertIs(unwrapped_lazy["key0"][1], arr)

        unwrapped_eager = disk_cache._unwrap({"key0": raw_pair}, lazy=False)
        self.assertIs(unwrapped_eager["key0"], raw_pair)

        wrapped_pair = (raw_pair, "keys.key0")
        unwrapped_wrapped = disk_cache._unwrap({"key0": wrapped_pair}, lazy=True)
        self.assertIs(unwrapped_wrapped["key0"], raw_pair)
        self.assertIs(unwrapped_wrapped["key0"][1], arr)

    def test_check_lazy_status_and_execute_compute_identical_keys_for_2tuple_inputs(self):
        root = tempfile.mkdtemp(prefix="h3c-disk-cache-")
        self.addCleanup(shutil.rmtree, root, True)
        dynprompt = DynamicPrompt({
            "1": {"class_type": "TestTimeline", "inputs": {}},
            "2": {"class_type": "Sampler", "inputs": {"size": ["1", 0], "pair": ["1", 1]}},
            "3": {"class_type": "H3C_DiskCache", "inputs": {
                "result": ["2", 0], "keys.key0": ["1", 0], "keys.key1": ["1", 1],
            }},
        })
        hidden = types.SimpleNamespace(dynprompt=dynprompt, unique_id="3", execution_list=None)
        raw_keys = {"key0": (1280, 720), "key1": ("a", "b")}
        wrapped_keys = {"key0": ((1280, 720), "keys.key0"), "key1": (("a", "b"), "keys.key1")}
        changed_second_elem = {"key0": (1280, 721), "key1": ("a", "b")}
        sample = latent_for(1)

        with mock.patch.object(disk_cache, "node_class", lambda name: None), \
                mock.patch.object(disk_cache, "cache_root", lambda: root), \
                mock.patch.object(disk_cache.H3C_DiskCache, "hidden", hidden, create=True):
            # Cache miss before saving.
            self.assertEqual(
                disk_cache.H3C_DiskCache.check_lazy_status(result=None, keys=raw_keys, mode="use", namespace="ns"),
                ["result"],
            )
            # Save via execute (uses _unwrap(..., lazy=False)).
            disk_cache.H3C_DiskCache.execute(result=sample, keys=raw_keys, mode="use", namespace="ns")

            # Both raw 2-tuples and ComfyUI lazy-wrapped 2-tuples must hit the saved entry.
            self.assertEqual(
                disk_cache.H3C_DiskCache.check_lazy_status(result=None, keys=raw_keys, mode="use", namespace="ns"),
                [],
            )
            self.assertEqual(
                disk_cache.H3C_DiskCache.check_lazy_status(result=None, keys=wrapped_keys, mode="use", namespace="ns"),
                [],
            )
            # Changing the second tuple element must still miss the cache.
            self.assertEqual(
                disk_cache.H3C_DiskCache.check_lazy_status(
                    result=None, keys=changed_second_elem, mode="use", namespace="ns",
                ),
                ["result"],
            )
            # Execute with result=None loads the saved entry.
            loaded_out = disk_cache.H3C_DiskCache.execute(result=None, keys=raw_keys, mode="use", namespace="ns")
            self.assertIn("Loaded saved result", loaded_out.args[1])

            # ExecutionBlocker detection still works for both wrapped and unwrapped values.
            blocker = disk_cache.ExecutionBlocker(None)
            self.assertEqual(
                disk_cache.H3C_DiskCache.check_lazy_status(
                    result=None, keys={"key0": (blocker, "keys.key0"), "key1": ("a", "b")}, mode="use", namespace="ns",
                ),
                [],
            )
            self.assertEqual(
                disk_cache.H3C_DiskCache.check_lazy_status(
                    result=None, keys={"key0": blocker, "key1": ("a", "b")}, mode="use", namespace="ns",
                ),
                [],
            )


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
        from h3_continuity import protection, windows
        from tests.python.test_protection_latent import carried
        from tests.python.test_protection_sampling import patcher, run as run_protected_sampler
        self.protection = protection
        self.windows = windows
        self.carried = carried
        self.patcher = patcher
        self.anchor_state = {
            'front': torch.ones(1, 24, 1, 4, 4),
            'descriptor': dict(method=protection.METHOD, source_stamp=[1, 2], capstone_suppressed='guide'),
        }
        self.bypass_protection_wrapper = False

        def timeline_output(width, box, manifest, fresh, kind, frames):
            with torch.random.fork_rng():
                torch.manual_seed(42)
                context = max(22, frames - 85) if frames > 0 else 39
                latent, segment, _ = carried(context=context)
            if kind == 'cut_memory':
                latent = dict(samples=latent['samples'])
                segment.carried_video = None
                segment.carried_audio = None
                segment.ending_video = None
                segment.ending_audio = None
                segment.context_frames = 0
                segment.protection_source = dict(status='ready', mode='cut_memory', context_noise=False)
            elif kind:
                segment.timeline = {kind: 'b'}
                segment.protection_source = None
            elif fresh:
                segment.carried_video = None
                segment.context_frames = 0
            return ([[torch.zeros(1, 3), {}]], latent, 7, segment)

        def protected_sampler(model, positive, latent, seed, steps):
            if (not self.bypass_protection_wrapper
                    and hasattr(model, 'model_options')
                    and model.model_options.get('h3c_protection')):
                with mock.patch.object(protection, '_current_source'):
                    outputs, _ = run_protected_sampler(model, latent, steps=max(2, int(steps)))
                return (outputs[0],)
            return sampled(positive, latent, seed, steps)

        def fake_load_anchors(segment):
            desc = dict(self.anchor_state['descriptor'])
            if (segment.protection_source or {}).get('mode') == 'cut_memory':
                desc.setdefault('mode', 'cut_memory')
            return (self.anchor_state['front'].clone(), None, desc)

        self._real_load_anchors = protection.load_anchors
        extras = {
            'TestProtectionTimeline': stand_in(
                'TestProtectionTimeline',
                dict(width='INT', box='INT', manifest='STRING', fresh='BOOLEAN', kind='STRING', frames='INT'),
                ('CONDITIONING', 'LATENT', 'INT', 'H3C_SEGMENT'),
                timeline_output,
            ),
            'TestProtectionModel': stand_in('TestProtectionModel', {}, ('MODEL',), lambda: (patcher(),)),
            'TestProtectedSampler': stand_in(
                'TestProtectedSampler',
                dict(model='MODEL', positive='CONDITIONING', latent='LATENT', seed='INT', steps='INT'),
                ('LATENT',),
                protected_sampler,
            ),
            'H3C_ContinuityProtection': protection.H3C_ContinuityProtection,
            'H3C_ContextWindows': windows.H3C_ContextWindows,
            'H3C_SaveSegment': continuity.H3C_SaveSegment,
        }
        for patch in (
            mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, extras),
            mock.patch.object(protection, 'load_anchors', side_effect=fake_load_anchors),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def final(self):
        return SEEN['TestSink']['latent']

    def graph(self, *, enabled=True, fresh=False, manifest='a', mode='use', key=None, kind='',
              strength=0.70, prot_mode='full', attention_balance=1.0,
              attention_blocks='31-33, 36-44, 47', feature_guard=0.0, tail_noise_aug=0.0,
              seam_adapter_strength=0.0, on_context_windows='auto', second_pass=768,
              frames=0, with_cw=False, cw_downstream=False, cw_length=124, cw_overlap=39,
              cw_segment_linked=False):
        graph = prompt(manifest=manifest, mode=mode, second_pass=second_pass)
        graph['tl']['class_type'] = 'TestProtectionTimeline'
        graph['tl']['inputs']['fresh'] = fresh
        graph['tl']['inputs']['kind'] = kind
        graph['tl']['inputs']['frames'] = frames
        graph['model'] = dict(class_type='TestProtectionModel', inputs={})
        model_ref = ['model', 0]
        if with_cw and not cw_downstream:
            cw_inputs = dict(
                model=model_ref,
                context_length=cw_length,
                context_overlap=cw_overlap,
                fuse_method='pyramid',
                freenoise=True,
                split_conds_to_windows=False,
                min_frames=0,
            )
            if cw_segment_linked:
                cw_inputs['segment'] = ['tl', 3]
            graph['cw'] = dict(class_type='H3C_ContextWindows', inputs=cw_inputs)
            model_ref = ['cw', 0]
        graph['protect'] = dict(class_type='H3C_ContinuityProtection', inputs=dict(
            model=model_ref, latent=['tl', 1], segment=['tl', 3], enabled=enabled,
            strength=strength, mode=prot_mode, attention_balance=attention_balance,
            attention_blocks=attention_blocks, feature_guard=feature_guard,
            tail_noise_aug=tail_noise_aug, seam_adapter_strength=seam_adapter_strength,
            on_context_windows=on_context_windows))
        sampler_model_ref = ['protect', 0]
        if with_cw and cw_downstream:
            cw_inputs = dict(
                model=sampler_model_ref,
                context_length=cw_length,
                context_overlap=cw_overlap,
                fuse_method='pyramid',
                freenoise=True,
                split_conds_to_windows=False,
                min_frames=0,
            )
            if cw_segment_linked:
                cw_inputs['segment'] = ['protect', 2]
            graph['cw'] = dict(class_type='H3C_ContextWindows', inputs=cw_inputs)
            sampler_model_ref = ['cw', 0]
        graph['s1']['class_type'] = 'TestProtectedSampler'
        graph['s1']['inputs'].update(model=sampler_model_ref, latent=['protect', 1])
        if key is not None:
            graph['cache']['inputs']['keys.key3'] = ['protect', key]
        return graph

    def test_protected_continuation_and_cut_memory_cache_and_lazy_skip_sampler(self):
        for kind in ('', 'cut_memory'):
            with self.subTest(kind=kind or 'continuation'):
                with mock.patch.object(disk_cache, 'save', wraps=disk_cache.save) as save, \
                        mock.patch.object(disk_cache, 'load', wraps=disk_cache.load) as load:
                    run(self.graph(kind=kind, second_pass=768), cache_type=execution.CacheType.NONE)
                    self.assertIn('TestProtectedSampler', RAN)
                    first = self.final()
                    self.assertIn(self.protection.RECEIPT_KEY, first)
                    self.assertTrue(first[self.protection.RECEIPT_KEY].complete)

                    run(self.graph(kind=kind, manifest='next', second_pass=1536),
                        cache_type=execution.CacheType.NONE)
                    self.assertNotIn('TestProtectedSampler', RAN)
                    self.assertEqual(SEEN['TestSecondPass']['size'], 1536)
                    again = self.final()
                    for a, b in zip(first['samples'].tensors, again['samples'].tensors):
                        self.assertTrue(torch.equal(a, b))
                    cached_receipt = again[self.protection.RECEIPT_KEY]
                    self.assertTrue(cached_receipt.from_cache)
                    self.assertTrue(cached_receipt.complete)
                    self.assertIn(disk_cache.content_digest(again['samples']), cached_receipt.accepted)
                self.assertEqual(save.call_count, 1)
                self.assertEqual(load.call_count, 1)

                # mode='refresh' forces re-sampling and replaces the cached entry.
                run(self.graph(kind=kind, mode='refresh', manifest='r'),
                    cache_type=execution.CacheType.NONE)
                self.assertIn('TestProtectedSampler', RAN)

    def test_explicit_protection_keys_and_uncompleted_receipts_do_not_cache(self):
        for mode in ('use', 'refresh'):
            for key in (1, 2):
                with mock.patch.object(disk_cache, 'save', wraps=disk_cache.save) as save, \
                        mock.patch.object(disk_cache, 'load', wraps=disk_cache.load) as load:
                    run(self.graph(mode=mode, key=key))
                    run(self.graph(mode=mode, key=key, manifest='next'))
                self.assertIn('TestProtectedSampler', RAN)
                self.assertEqual(save.call_count, 0)
                self.assertEqual(load.call_count, 0)

        # If a sampler bypasses the protected model wrapper so receipt.complete stays False, disk cache refuses to save.
        self.bypass_protection_wrapper = True
        try:
            run(self.graph(manifest='bypass1'), cache_type=execution.CacheType.NONE)
            self.assertEqual(os.listdir(self.root), [])
            run(self.graph(manifest='bypass2'), cache_type=execution.CacheType.NONE)
            self.assertIn('TestProtectedSampler', RAN)
        finally:
            self.bypass_protection_wrapper = False

    def test_protected_settings_or_anchor_change_invalidates_cache(self):
        run(self.graph(manifest='base'), cache_type=execution.CacheType.NONE)
        self.assertIn('TestProtectedSampler', RAN)
        run(self.graph(manifest='hit'), cache_type=execution.CacheType.NONE)
        self.assertNotIn('TestProtectedSampler', RAN)

        mutations = (
            dict(strength=0.35),
            dict(prot_mode='photometric'),
            dict(prot_mode='contrast_only'),
            dict(feature_guard=0.55),
            dict(tail_noise_aug=0.06),
            dict(seam_adapter_strength=0.40),
            dict(attention_blocks='31-33'),
        )
        for idx, kwargs in enumerate(mutations):
            with self.subTest(change=kwargs):
                run(self.graph(manifest=f'mut_{idx}', **kwargs), cache_type=execution.CacheType.NONE)
                self.assertIn('TestProtectedSampler', RAN)

        # Re-rendering the root anchor (changed source_stamp or anchor tensor) invalidates the cache key.
        self.anchor_state['descriptor'] = dict(
            method=self.protection.METHOD, source_stamp=[999, 4096], capstone_suppressed='guide',
        )
        run(self.graph(manifest='anchor_stamp_changed'), cache_type=execution.CacheType.NONE)
        self.assertIn('TestProtectedSampler', RAN)

        run(self.graph(manifest='anchor_stamp_hit'), cache_type=execution.CacheType.NONE)
        self.assertNotIn('TestProtectedSampler', RAN)

        self.anchor_state['front'] = torch.full((1, 24, 1, 4, 4), 2.5)
        run(self.graph(manifest='anchor_tensor_changed'), cache_type=execution.CacheType.NONE)
        self.assertIn('TestProtectedSampler', RAN)

        # Dynamic unevaluated link on an active protection parameter raises Uncacheable.
        g_dyn = self.graph(manifest='dyn_link')
        g_dyn['dyn_s'] = dict(class_type='TestSettings', inputs=dict(width=64, steps=4, second_pass=768))
        g_dyn['protect']['inputs']['strength'] = ['dyn_s', 0]
        lat, seg, _ = self.carried()
        exec_list = types.SimpleNamespace(
            output_cache=types.SimpleNamespace(
                get_local=lambda nid: types.SimpleNamespace(outputs=(None, lat, 7, seg)) if nid == 'tl' else None
            )
        )
        with self.assertRaises(disk_cache.Uncacheable):
            disk_cache.describe_key(DynamicPrompt(g_dyn), 'cache', 'first_pass',
                                    {'key0': [], 'key1': lat, 'key2': 7}, exec_list)

        # Mutating the bundled seam adapter weight file invalidates active protection keys when seam_adapter_strength > 0.
        from h3_continuity import continuity_resolution
        seam_tmp = tempfile.mkdtemp(prefix='h3c-seam-adapter-')
        self.addCleanup(shutil.rmtree, seam_tmp, True)
        seam_file = os.path.join(seam_tmp, continuity_resolution.SEAM_ADAPTER_FILENAME)
        with open(seam_file, 'wb') as fh:
            fh.write(b'seam-adapter-v1' * 16)
        with mock.patch.object(continuity_resolution, 'seam_adapter_path', return_value=seam_file):
            k_v1, _ = disk_cache.describe_key(
                DynamicPrompt(self.graph(seam_adapter_strength=0.40, manifest='sa1')),
                'cache', 'first_pass', {'key0': [], 'key1': lat, 'key2': 7}, exec_list,
            )
            with open(seam_file, 'wb') as fh:
                fh.write(b'seam-adapter-v2' * 16)
            st = os.stat(seam_file)
            os.utime(seam_file, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
            k_v2, _ = disk_cache.describe_key(
                DynamicPrompt(self.graph(seam_adapter_strength=0.40, manifest='sa2')),
                'cache', 'first_pass', {'key0': [], 'key1': lat, 'key2': 7}, exec_list,
            )
            self.assertNotEqual(k_v1, k_v2)

    def test_protected_save_segment_end_to_end_on_live_and_cache_hit(self):
        from h3_continuity import timing
        from tests.python.test_protection_sampling import run as run_protected_sampler

        seq_dir = tempfile.mkdtemp(prefix='h3c-prot-e2e-')
        self.addCleanup(shutil.rmtree, seq_dir, True)
        root_tokens = timing.tokens_for_frames(124)
        root_video = torch.randn(1, 24, root_tokens, 4, 4) * 0.4 + 0.2
        root_audio = torch.randn(1, 32, 2, timing.ticks_for_frames(124)) * 0.2
        root_entry = {
            'index': 1, 'stem': 'seg_0001', 'frames': 124, 'context_frames': 0,
            'carried_audio': False, 'latent_width': 64, 'latent_height': 64,
            'video': None, 'audio_sample_rate': None, 'description': 'root',
            'created': '2026-12-29T00:00:01', 'timeline': {'box': 'b1', 'layout': 'v1'},
        }
        store.save_segment(seq_dir, root_entry, root_video, root_audio, None)
        store.write_manifest(seq_dir, {'segments': [root_entry]})

        def make_cont_tl(width, box, manifest, frames, cut_memory):
            with torch.random.fork_rng():
                torch.manual_seed(77)
                context = max(22, frames - 85) if frames > 0 else 39
                latent, seg, _ = self.carried(context=context)
            current_root = store.load_manifest(seq_dir)['segments'][0]
            seg.sequence = continuity.SequenceRef('seq_e2e', seq_dir, 2, current_root, root_video, root_audio)
            seg.timeline = {'box': 'b2', 'seed': 7}
            seg.box_order = ['b1', 'b2']
            if cut_memory:
                latent = dict(samples=latent['samples'])
                seg.carried_video = None
                seg.carried_audio = None
                seg.ending_video = None
                seg.ending_audio = None
                seg.context_frames = 0
                seg.protection_source = dict(
                    status='ready', mode='cut_memory', same_shot=False,
                    source=dict(current_root), context_noise=False,
                    capstone_suppressed='Cut memory clip: anchor statistical protection active.',
                )
            else:
                seg.protection_source = dict(
                    status='ready', mode='continuation', same_shot=True,
                    source=dict(current_root), context_noise=False, capstone_suppressed='guide',
                )
            return ([[torch.zeros(1, 3), {}]], latent, 7, seg)

        def real_sampler(model, positive, latent, seed, steps):
            outputs, _ = run_protected_sampler(model, latent, steps=max(2, int(steps)))
            return (outputs[0],)

        class FakeCore:
            @staticmethod
            def execute(model, length, overlap, fuse_method, freenoise, split_conds_to_windows=False):
                cloned = model.clone()
                cloned.model_options['context_handler'] = types.SimpleNamespace(
                    context_length=length, context_overlap=overlap,
                )
                return types.SimpleNamespace(args=(cloned,))

        e2e_nodes = {
            'TestE2ETimeline': stand_in(
                'TestE2ETimeline', dict(width='INT', box='INT', manifest='STRING', frames='INT', cut_memory='BOOLEAN'),
                ('CONDITIONING', 'LATENT', 'INT', 'H3C_SEGMENT'), make_cont_tl,
            ),
            'TestE2ESampler': stand_in(
                'TestE2ESampler',
                dict(model='MODEL', positive='CONDITIONING', latent='LATENT', seed='INT', steps='INT'),
                ('LATENT',), real_sampler,
            ),
        }

        def build_e2e_graph(manifest_tag, second_pass_size, *, frames=124, downstream_cw=False, cut_memory=False):
            g = {
                'cfg': {'class_type': 'TestSettings', 'inputs': {'width': 64, 'steps': 4, 'second_pass': second_pass_size}},
                'tl': {'class_type': 'TestE2ETimeline', 'inputs': {'width': ['cfg', 0], 'box': 2, 'manifest': manifest_tag, 'frames': frames, 'cut_memory': cut_memory}},
                'model': {'class_type': 'TestProtectionModel', 'inputs': {}},
                'protect': {
                    'class_type': 'H3C_ContinuityProtection',
                    'inputs': {
                        'model': ['model', 0], 'latent': ['tl', 1], 'segment': ['tl', 3],
                        'enabled': True, 'strength': 0.70, 'mode': 'photometric',
                        'feature_guard': 0.55, 'tail_noise_aug': 0.0, 'seam_adapter_strength': 0.0,
                        'on_context_windows': 'auto',
                    },
                },
                's1': {
                    'class_type': 'TestE2ESampler',
                    'inputs': {
                        'model': ['protect', 0], 'positive': ['tl', 0],
                        'latent': ['protect', 1], 'seed': ['tl', 2], 'steps': ['cfg', 1],
                    },
                },
                'cache': {
                    'class_type': 'H3C_DiskCache',
                    'inputs': {
                        'result': ['s1', 0],
                        'keys.key0': ['tl', 0], 'keys.key1': ['tl', 1], 'keys.key2': ['tl', 2],
                        'mode': 'use', 'namespace': 'e2e_first_pass',
                    },
                },
                's2': {'class_type': 'TestSecondPass', 'inputs': {'latent': ['cache', 0], 'size': ['cfg', 2]}},
                'out': {
                    'class_type': 'H3C_SaveSegment',
                    'inputs': {
                        'segment': ['protect', 2], 'latent': ['s2', 0],
                        'fps': 24.0, 'write_full_video': False, 'crf': 16,
                    },
                },
            }
            if downstream_cw:
                g['cw'] = {
                    'class_type': 'H3C_ContextWindows',
                    'inputs': {
                        'model': ['protect', 0], 'segment': ['protect', 2],
                        'context_length': 124, 'context_overlap': 39,
                        'fuse_method': 'pyramid', 'freenoise': True,
                        'split_conds_to_windows': False, 'min_frames': 0,
                    },
                }
                g['s1']['inputs']['model'] = ['cw', 0]
            return g

        with mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, e2e_nodes), \
                mock.patch.object(self.protection, 'load_anchors', side_effect=self._real_load_anchors), \
                mock.patch.object(self.windows, '_core', return_value=FakeCore), \
                mock.patch('h3_continuity.timeline_api.service.authorize_sequence', return_value=None):
            # Run 1 (live Pass-1 + DiskCache save + SaveSegment)
            run(build_e2e_graph('run1', 768), cache_type=execution.CacheType.NONE)
            self.assertIn('TestE2ESampler', RAN)
            seg2_live = next(e for e in store.load_manifest(seq_dir)['segments'] if e['index'] == 2)
            dp_live = seg2_live['timeline']['degradation_protection']
            self.assertEqual(dp_live['method'], self.protection.METHOD)
            self.assertEqual(dp_live['protection_mode'], 'photometric')
            self.assertEqual(dp_live['source_box'], 'b1')

            # Run 2 (Pass-2 size raised -> DiskCache hit skips sampler, SaveSegment validates cached receipt)
            run(build_e2e_graph('run2', 1536), cache_type=execution.CacheType.NONE)
            self.assertNotIn('TestE2ESampler', RAN)
            self.assertEqual(SEEN['TestSecondPass']['size'], 1536)
            seg2_cached = next(e for e in store.load_manifest(seq_dir)['segments'] if e['index'] == 2)
            self.assertEqual(seg2_cached['timeline']['degradation_protection'], dp_live)

            # Run 3 (re-render root Box 1 anchor on disk -> DiskCache auto-invalidates and re-samples Box 2)
            new_root_video = root_video + 0.25
            store.save_segment(seq_dir, root_entry, new_root_video, root_audio, None)
            lat_path = store._latent_path(seq_dir, root_entry)
            st = os.stat(lat_path)
            os.utime(lat_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
            run(build_e2e_graph('run3', 1536), cache_type=execution.CacheType.NONE)
            self.assertIn('TestE2ESampler', RAN)

            # Run 4-5 (downstream H3C_ContextWindows on multi-window 209f continuing clip: live windowed + cache hit + SaveSegment!)
            run(build_e2e_graph('run4_cw', 768, frames=209, downstream_cw=True), cache_type=execution.CacheType.NONE)
            self.assertIn('TestE2ESampler', RAN)
            seg2_win_live = next(e for e in store.load_manifest(seq_dir)['segments'] if e['index'] == 2)
            self.assertIs(seg2_win_live['timeline']['degradation_protection']['windowed_protection'], True)
            self.assertEqual(seg2_win_live['timeline']['degradation_protection']['strength'], 0.70)
            run(build_e2e_graph('run5_cw', 1536, frames=209, downstream_cw=True), cache_type=execution.CacheType.NONE)
            self.assertNotIn('TestE2ESampler', RAN)
            seg2_win_cached = next(e for e in store.load_manifest(seq_dir)['segments'] if e['index'] == 2)
            self.assertEqual(
                seg2_win_cached['timeline']['degradation_protection'],
                seg2_win_live['timeline']['degradation_protection'],
            )

            # Run 6-7 (downstream H3C_ContextWindows on multi-window 209f cut_memory clip: live windowed + cache hit + SaveSegment!)
            run(build_e2e_graph('run6_cm_cw', 768, frames=209, downstream_cw=True, cut_memory=True), cache_type=execution.CacheType.NONE)
            self.assertIn('TestE2ESampler', RAN)
            seg2_cm_live = next(e for e in store.load_manifest(seq_dir)['segments'] if e['index'] == 2)
            self.assertIs(seg2_cm_live['timeline']['degradation_protection']['windowed_protection'], True)
            self.assertEqual(seg2_cm_live['timeline']['degradation_protection']['strength'], 0.70)
            run(build_e2e_graph('run7_cm_cw', 1536, frames=209, downstream_cw=True, cut_memory=True), cache_type=execution.CacheType.NONE)
            self.assertNotIn('TestE2ESampler', RAN)
            seg2_cm_cached = next(e for e in store.load_manifest(seq_dir)['segments'] if e['index'] == 2)
            self.assertEqual(
                seg2_cm_cached['timeline']['degradation_protection'],
                seg2_cm_live['timeline']['degradation_protection'],
            )

    def test_protected_polish_and_wavelet_ot_save_segment_end_to_end_on_live_and_cache_hit(self):
        from h3_continuity import learned_continuity, timing
        from tests.python.test_protection_sampling import run as run_protected_sampler

        seq_dir = tempfile.mkdtemp(prefix='h3c-prot-polish-e2e-')
        self.addCleanup(shutil.rmtree, seq_dir, True)
        root_tokens = timing.tokens_for_frames(124)
        root_video = torch.randn(1, 24, root_tokens, 4, 4) * 0.4 + 0.2
        root_audio = torch.randn(1, 32, 2, timing.ticks_for_frames(124)) * 0.2
        root_entry = {
            'index': 1, 'stem': 'seg_0001', 'frames': 124, 'context_frames': 0,
            'carried_audio': False, 'latent_width': 64, 'latent_height': 64,
            'video': None, 'audio_sample_rate': None, 'description': 'root',
            'created': '2026-12-29T00:00:01', 'timeline': {'box': 'b1', 'layout': 'v1'},
        }
        store.save_segment(seq_dir, root_entry, root_video, root_audio, None)
        store.write_manifest(seq_dir, {'segments': [root_entry]})

        def make_cont_tl(width, box, manifest):
            with torch.random.fork_rng():
                torch.manual_seed(77)
                latent, seg, _ = self.carried()
            current_root = store.load_manifest(seq_dir)['segments'][0]
            seg.sequence = continuity.SequenceRef('seq_polish_e2e', seq_dir, 2, current_root, root_video, root_audio)
            seg.timeline = {'box': 'b2', 'seed': 7}
            seg.box_order = ['b1', 'b2']
            seg.protection_source = dict(
                status='ready', mode='continuation', same_shot=True,
                source=dict(current_root), context_noise=False, capstone_suppressed='guide',
            )
            return ([[torch.zeros(1, 3), {}]], latent, 7, seg)

        def real_sampler(model, positive, latent, seed, steps):
            outputs, _ = run_protected_sampler(model, latent, steps=max(2, int(steps)))
            return (outputs[0],)

        real_polish_execute = learned_continuity.H3C_SeamLatentPolish.execute

        def tracked_polish(cls, *args, **kwargs):
            RAN.append('H3C_SeamLatentPolish')
            return real_polish_execute(*args, **kwargs)

        e2e_nodes = {
            'TestE2ETimeline': stand_in(
                'TestE2ETimeline', dict(width='INT', box='INT', manifest='STRING'),
                ('CONDITIONING', 'LATENT', 'INT', 'H3C_SEGMENT'), make_cont_tl,
            ),
            'TestE2ESampler': stand_in(
                'TestE2ESampler',
                dict(model='MODEL', positive='CONDITIONING', latent='LATENT', seed='INT', steps='INT'),
                ('LATENT',), real_sampler,
            ),
            'H3C_SeamLatentPolish': learned_continuity.H3C_SeamLatentPolish,
        }

        def build_polish_graph(manifest_tag, second_pass_size):
            return {
                'cfg': {'class_type': 'TestSettings', 'inputs': {'width': 64, 'steps': 4, 'second_pass': second_pass_size}},
                'tl': {'class_type': 'TestE2ETimeline', 'inputs': {'width': ['cfg', 0], 'box': 2, 'manifest': manifest_tag}},
                'model': {'class_type': 'TestProtectionModel', 'inputs': {}},
                'protect': {
                    'class_type': 'H3C_ContinuityProtection',
                    'inputs': {
                        'model': ['model', 0], 'latent': ['tl', 1], 'segment': ['tl', 3],
                        'enabled': True, 'strength': 0.70, 'mode': 'wavelet_ot',
                        'feature_guard': 0.55, 'tail_noise_aug': 0.0, 'seam_adapter_strength': 0.0,
                    },
                },
                's1': {
                    'class_type': 'TestE2ESampler',
                    'inputs': {
                        'model': ['protect', 0], 'positive': ['tl', 0],
                        'latent': ['protect', 1], 'seed': ['tl', 2], 'steps': ['cfg', 1],
                    },
                },
                'polish': {
                    'class_type': 'H3C_SeamLatentPolish',
                    'inputs': {
                        'latent': ['s1', 0], 'segment': ['protect', 2],
                        'enable_seam_adapter': True,
                        'adapter_weights': learned_continuity.SEAM_ADAPTER_FILENAME,
                        'seam_adapter_strength': 0.60,
                        'enable_phase_deflicker': True, 'deflicker_strength': 0.35,
                        'enable_audio_stabilizer': True, 'audio_stabilizer_strength': 0.50,
                    },
                },
                'cache': {
                    'class_type': 'H3C_DiskCache',
                    'inputs': {
                        'result': ['polish', 0],
                        'keys.key0': ['tl', 0], 'keys.key1': ['tl', 1], 'keys.key2': ['tl', 2],
                        'mode': 'use', 'namespace': 'e2e_polish_first_pass',
                    },
                },
                's2': {'class_type': 'TestSecondPass', 'inputs': {'latent': ['cache', 0], 'size': ['cfg', 2]}},
                'out': {
                    'class_type': 'H3C_SaveSegment',
                    'inputs': {
                        'segment': ['protect', 2], 'latent': ['s2', 0],
                        'fps': 24.0, 'write_full_video': False, 'crf': 16,
                    },
                },
            }

        with mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, e2e_nodes), \
                mock.patch.object(learned_continuity.H3C_SeamLatentPolish, 'execute', classmethod(tracked_polish)), \
                mock.patch.object(self.protection, 'load_anchors', side_effect=self._real_load_anchors), \
                mock.patch('h3_continuity.timeline_api.service.authorize_sequence', return_value=None):
            # Run 1 (live Pass-1 + Polish + DiskCache save + SaveSegment)
            run(build_polish_graph('run1', 768), cache_type=execution.CacheType.NONE)
            self.assertIn('TestE2ESampler', RAN)
            self.assertIn('H3C_SeamLatentPolish', RAN)
            seg2_live = next(e for e in store.load_manifest(seq_dir)['segments'] if e['index'] == 2)
            dp_live = seg2_live['timeline']['degradation_protection']
            self.assertEqual(dp_live['method'], self.protection.METHOD)
            self.assertEqual(dp_live['protection_mode'], 'wavelet_ot')
            self.assertEqual(dp_live['source_box'], 'b1')

            # Run 2 (Pass-2 size raised -> DiskCache hit skips sampler & polish, SaveSegment validates cached receipt)
            run(build_polish_graph('run2', 1536), cache_type=execution.CacheType.NONE)
            self.assertNotIn('TestE2ESampler', RAN)
            self.assertNotIn('H3C_SeamLatentPolish', RAN)
            self.assertEqual(SEEN['TestSecondPass']['size'], 1536)
            seg2_cached = next(e for e in store.load_manifest(seq_dir)['segments'] if e['index'] == 2)
            self.assertEqual(seg2_cached['timeline']['degradation_protection'], dp_live)

            # Run 3 (re-render root Box 1 anchor on disk -> DiskCache auto-invalidates and re-samples Box 2)
            store.save_segment(seq_dir, root_entry, root_video + 0.25, root_audio, None)
            lat_path = store._latent_path(seq_dir, root_entry)
            st = os.stat(lat_path)
            os.utime(lat_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
            run(build_polish_graph('run3', 1536), cache_type=execution.CacheType.NONE)
            self.assertIn('TestE2ESampler', RAN)
            self.assertIn('H3C_SeamLatentPolish', RAN)

    def test_context_windows_single_vs_multi_window_and_error_policy_with_disk_cache(self):
        class FakeCore:
            @staticmethod
            def execute(model, length, overlap, fuse_method, freenoise, split_conds_to_windows=False):
                cloned = model.clone()
                cloned.model_options['context_handler'] = types.SimpleNamespace(
                    context_length=length, context_overlap=overlap,
                )
                return types.SimpleNamespace(args=(cloned,))

        with mock.patch.object(self.windows, '_core', return_value=FakeCore):
            # 1. Single-window continuing clip (124f <= 124f) with unwired CW: protection strips CW, caches & hits, invalidates on strength.
            run(self.graph(with_cw=True, cw_length=124, frames=124, strength=0.70, manifest='cw1'),
                cache_type=execution.CacheType.NONE)
            self.assertIn('TestProtectedSampler', RAN)
            run(self.graph(with_cw=True, cw_length=124, frames=124, strength=0.70, manifest='cw2', second_pass=1536),
                cache_type=execution.CacheType.NONE)
            self.assertNotIn('TestProtectedSampler', RAN)
            run(self.graph(with_cw=True, cw_length=124, frames=124, strength=0.35, manifest='cw3'),
                cache_type=execution.CacheType.NONE)
            self.assertIn('TestProtectedSampler', RAN)

            # 2. Multi-window cut_memory clip (209f > 124f) with strength > 0: windowed protection caches, hits, and invalidates on strength/mode.
            run(self.graph(kind='cut_memory', with_cw=True, cw_length=124, frames=209, strength=0.70, prot_mode='full', manifest='mw_cm1'),
                cache_type=execution.CacheType.NONE)
            self.assertIn('TestProtectedSampler', RAN)
            run(self.graph(kind='cut_memory', with_cw=True, cw_length=124, frames=209, strength=0.70, prot_mode='full', manifest='mw_cm1_hit', second_pass=1536),
                cache_type=execution.CacheType.NONE)
            self.assertNotIn('TestProtectedSampler', RAN)
            run(self.graph(kind='cut_memory', with_cw=True, cw_length=124, frames=209, strength=0.35, prot_mode='full', manifest='mw_cm2'),
                cache_type=execution.CacheType.NONE)
            self.assertIn('TestProtectedSampler', RAN)
            run(self.graph(kind='cut_memory', with_cw=True, cw_length=124, frames=209, strength=0.35, prot_mode='photometric', manifest='mw_cm3'),
                cache_type=execution.CacheType.NONE)
            self.assertIn('TestProtectedSampler', RAN)

            # 2b. Multi-window cut_memory clip with strength=0.0 passes through & ignores unused protection widgets.
            run(self.graph(kind='cut_memory', with_cw=True, cw_length=124, frames=209, strength=0.0, prot_mode='full', manifest='mw_cm_zero1'),
                cache_type=execution.CacheType.NONE)
            self.assertIn('TestProtectedSampler', RAN)
            run(self.graph(kind='cut_memory', with_cw=True, cw_length=124, frames=209, strength=0.0, prot_mode='photometric', manifest='mw_cm_zero2'),
                cache_type=execution.CacheType.NONE)
            self.assertNotIn('TestProtectedSampler', RAN)

            # 3. Multi-window continuing clip (209f > 124f) with on_context_windows='auto': windowed protection caches, hits, and invalidates on strength/mode/feature_guard.
            run(self.graph(with_cw=True, cw_length=124, frames=209, strength=0.70, prot_mode='full', feature_guard=0.55, manifest='mw_cont1'),
                cache_type=execution.CacheType.NONE)
            self.assertIn('TestProtectedSampler', RAN)
            run(self.graph(with_cw=True, cw_length=124, frames=209, strength=0.70, prot_mode='full', feature_guard=0.55, manifest='mw_cont2', second_pass=1536),
                cache_type=execution.CacheType.NONE)
            self.assertNotIn('TestProtectedSampler', RAN)
            run(self.graph(with_cw=True, cw_length=124, frames=209, strength=0.35, prot_mode='full', feature_guard=0.55, manifest='mw_cont2b'),
                cache_type=execution.CacheType.NONE)
            self.assertIn('TestProtectedSampler', RAN)
            run(self.graph(with_cw=True, cw_length=124, frames=209, strength=0.35, prot_mode='photometric', feature_guard=0.55, manifest='mw_cont2c'),
                cache_type=execution.CacheType.NONE)
            self.assertIn('TestProtectedSampler', RAN)
            run(self.graph(with_cw=True, cw_length=124, frames=209, strength=0.70, prot_mode='full', feature_guard=0.25, manifest='mw_cont3'),
                cache_type=execution.CacheType.NONE)
            self.assertIn('TestProtectedSampler', RAN)

            # 4. Single-window clip with segment wired into H3C_ContextWindows: CW skips, protection runs & caches cleanly.
            run(self.graph(with_cw=True, cw_length=124, frames=124, cw_segment_linked=True, manifest='cws1'),
                cache_type=execution.CacheType.NONE)
            self.assertIn('TestProtectedSampler', RAN)
            run(self.graph(with_cw=True, cw_length=124, frames=124, cw_segment_linked=True, manifest='cws2'),
                cache_type=execution.CacheType.NONE)
            self.assertNotIn('TestProtectedSampler', RAN)

            # 5. on_context_windows='error' with active CW raises Uncacheable so live protection rejects it.
            err_graph = self.graph(with_cw=True, cw_length=124, frames=124, on_context_windows='error', manifest='cwe')
            lat, seg, _ = self.carried()
            exec_list = types.SimpleNamespace(
                output_cache=types.SimpleNamespace(
                    get_local=lambda nid: types.SimpleNamespace(outputs=(None, lat, 7, seg)) if nid == 'tl' else None
                )
            )
            with self.assertRaises(disk_cache.Uncacheable):
                disk_cache.describe_key(DynamicPrompt(err_graph), 'cache', 'first_pass',
                                        {'key0': [], 'key1': lat, 'key2': 7}, exec_list)

    def test_disabled_or_fresh_keeps_the_existing_sampling_cache(self):
        for enabled, fresh in ((False, False), (True, True)):
            with mock.patch.object(disk_cache, 'save', wraps=disk_cache.save) as save, \
                    mock.patch.object(disk_cache, 'load', wraps=disk_cache.load) as load:
                run(self.graph(enabled=enabled, fresh=fresh, strength=0.70, prot_mode='full',
                               feature_guard=0.0, tail_noise_aug=0.0, seam_adapter_strength=0.0))
                run(self.graph(enabled=enabled, fresh=fresh, manifest='next', strength=0.35, prot_mode='contrast_only',
                               feature_guard=0.55, tail_noise_aug=0.08, seam_adapter_strength=0.5))
            self.assertNotIn('TestProtectedSampler', RAN)
            self.assertEqual(save.call_count, 1)
            self.assertEqual(load.call_count, 1)

    def test_bridge_replacement_and_layer_pass_through_keeps_cache_hits(self):
        for kind in ('bridge', 'replacement', 'layer'):
            for manifest in ('a', 'next'):
                graph = self.graph(kind=kind, manifest=manifest)
                graph['cache']['inputs']['namespace'] = kind
                run(graph)
            self.assertNotIn('TestProtectedSampler', RAN)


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
            "stack_loader": {
                "class_type": "LoraStacker",
                "inputs": {
                    "lora_name_1": f"stack_{stack_tag}.safetensors",
                    "strength_model_1": 0.5,
                    "strength_clip_1": 0.5,
                    "switch_1": "On",
                },
            },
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
        self._write_lora("stack_s1.safetensors", b"stack-s1" * 16)
        self._write_lora("stack_s2.safetensors", b"stack-s2" * 16)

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

            # An opaque dynamic LoraStacker without static LoRA inputs/keys safely refuses caching
            opaque_graph = self._graph()
            opaque_graph.get_node("stack_loader")["inputs"] = {"tag": "opaque"}
            with self.assertRaises(disk_cache.Uncacheable):
                disk_cache.describe_key(opaque_graph, "cache", "ns", {"key0": latent_for(1)},
                                        self._exec_list(fresh_empty))

    def test_missing_or_invalid_segment_raises_uncacheable(self):
        with mock.patch.object(disk_cache, "node_class", lambda name: None):
            with self.assertRaises(disk_cache.Uncacheable):
                disk_cache.describe_key(self._graph(), "cache", "ns", {"key0": latent_for(1)}, execution_list=None)
            with self.assertRaises(disk_cache.Uncacheable):
                disk_cache.describe_key(self._graph(), "cache", "ns", {"key0": latent_for(1)},
                                        self._exec_list(object()))

    def test_hashes_freenoise_window_and_active_stg_settings(self):
        self._write_lora("stack_s1.safetensors", b"stack-s1" * 16)
        cont_fn0 = types.SimpleNamespace(carried_video=torch.zeros(1), freenoise_window=0, lora_overrides=[])
        cont_fn39 = types.SimpleNamespace(carried_video=torch.zeros(1), freenoise_window=39, lora_overrides=[])

        def graph_with_stg(**stg_inputs):
            g = self._graph()
            g.get_node("router")["inputs"].update(stg_inputs)
            return g

        with mock.patch.object(disk_cache, "node_class", lambda name: None), \
                mock.patch.object(disk_cache.folder_paths, "get_full_path", side_effect=self._resolve):
            k_base = disk_cache.describe_key(
                graph_with_stg(), "cache", "ns", {"key0": latent_for(1)}, self._exec_list(cont_fn0)
            )[0]
            k_stg_off = disk_cache.describe_key(
                graph_with_stg(stg_scale=0.0, stg_mode="hybrid", stg_blocks="24-28"),
                "cache", "ns", {"key0": latent_for(1)}, self._exec_list(cont_fn0),
            )[0]
            self.assertEqual(k_base, k_stg_off)

            k_fn39 = disk_cache.describe_key(
                graph_with_stg(), "cache", "ns", {"key0": latent_for(1)}, self._exec_list(cont_fn39)
            )[0]
            self.assertNotEqual(k_base, k_fn39)

            k_stg_on = disk_cache.describe_key(
                graph_with_stg(stg_scale=1.1, stg_mode="context_contrast", stg_blocks="28", stg_start=0.10, stg_end=0.38),
                "cache", "ns", {"key0": latent_for(1)}, self._exec_list(cont_fn0),
            )[0]
            k_stg_hybrid = disk_cache.describe_key(
                graph_with_stg(stg_scale=1.1, stg_mode="hybrid", stg_blocks="28", stg_start=0.10, stg_end=0.38),
                "cache", "ns", {"key0": latent_for(1)}, self._exec_list(cont_fn0),
            )[0]
            self.assertNotEqual(k_base, k_stg_on)
            self.assertNotEqual(k_stg_on, k_stg_hybrid)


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
        from tests.python.test_protection_sampling import patcher, run as run_protected_sampler

        def timeline_output(width, box, manifest, fresh, frames, cut_memory):
            with torch.random.fork_rng():
                torch.manual_seed(42)
                context = max(22, frames - 85) if frames > 0 else 39
                latent, segment, _ = carried(context=context)
            if fresh or cut_memory:
                latent = dict(samples=latent['samples'])
                segment.carried_video = None
                segment.carried_audio = None
                segment.ending_video = None
                segment.ending_audio = None
                segment.context_frames = 0
            if cut_memory:
                segment.protection_source = {"status": "ready", "mode": "cut_memory", "context_noise": False}
            return ([[torch.full((1, 3, 4), float(box)), {}]], latent, 7, segment)

        def combo_sampler(model, positive, latent, sigmas, seed, steps):
            if hasattr(model, "model_options") and model.model_options.get("h3c_protection"):
                with mock.patch.object(protection, "_current_source"):
                    outputs, _ = run_protected_sampler(model, latent, steps=max(2, int(steps)))
                return (outputs[0],)
            return sampled(positive, latent, seed, steps)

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
                combo_sampler,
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
        # Multi-window cut_memory clip with prot_strength > 0: windowed protection caches, hits on repeat, misses on strength change.
        run(self._graph(cut_memory=True, frames=209, tail_strength=0.0, prot_strength=0.7, manifest="a"))
        self.assertIn("TestComboSampler", RAN)
        run(self._graph(cut_memory=True, frames=209, tail_strength=0.0, prot_strength=0.7, manifest="a_hit"))
        self.assertNotIn("TestComboSampler", RAN)
        run(self._graph(cut_memory=True, frames=209, tail_strength=0.0, prot_strength=0.3, manifest="b"))
        self.assertIn("TestComboSampler", RAN)
        # Multi-window pure cut_memory clip with prot_strength=0.0: protection auto-passes through and caches/hits.
        run(self._graph(cut_memory=True, frames=209, tail_strength=0.0, prot_strength=0.0, manifest="b0"))
        self.assertIn("TestComboSampler", RAN)
        run(self._graph(cut_memory=True, frames=209, tail_strength=0.0, prot_strength=0.0, manifest="b1"))
        self.assertNotIn("TestComboSampler", RAN)

        # Multi-window continuing clip with protection enabled: windowed protection caches and hits on repeat run,
        # and invalidates when protection settings change.
        run(self._graph(fresh=False, frames=209, prot_enabled=True, prot_strength=0.7, manifest="c0"))
        self.assertIn("TestComboSampler", RAN)
        run(self._graph(fresh=False, frames=209, prot_enabled=True, prot_strength=0.7, manifest="c1"))
        self.assertNotIn("TestComboSampler", RAN)
        run(self._graph(fresh=False, frames=209, prot_enabled=True, prot_strength=0.3, manifest="c2"))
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

        # Single-window continuing clip: full protection caches and hits on repeat run, and invalidates on strength change.
        run(self._graph(fresh=False, frames=107, prot_strength=0.7, manifest="h"))
        self.assertIn("TestComboSampler", RAN)
        run(self._graph(fresh=False, frames=107, prot_strength=0.7, manifest="i"))
        self.assertNotIn("TestComboSampler", RAN)
        run(self._graph(fresh=False, frames=107, prot_strength=0.4, manifest="j"))
        self.assertIn("TestComboSampler", RAN)

    def test_downstream_context_windows_hash_bump_and_legacy_windowed_receipt_eviction(self):
        from h3_continuity import protection

        def downstream_graph(*, frames=209, prot_enabled=True, prot_strength=0.7, cw_class="H3C_ContextWindows"):
            graph = self._graph(
                fresh=False,
                frames=frames,
                prot_enabled=prot_enabled,
                prot_strength=prot_strength,
                manifest="down",
            )
            # Wire Protection -> ContextWindows -> Sampler (downstream Context Windows).
            graph["protect"]["inputs"]["model"] = ["model", 0]
            graph["win"]["class_type"] = cw_class
            graph["win"]["inputs"]["model"] = ["protect", 0]
            if cw_class != "H3C_ContextWindows":
                graph["win"]["inputs"] = {"model": ["protect", 0], "context_length": 124, "context_overlap": 39}
            graph["s1"]["inputs"]["model"] = ["win", 0]
            return graph

        # 1. Active downstream H3C_ContextWindows bumps hash when upstream H3C_ContinuityProtection is active,
        #    and does not bump when H3C_ContextWindows skips (single-window clip) or protection is disabled.
        class _FakePrompt:
            def __init__(self, g):
                self._g = g
            def has_node(self, nid):
                return nid in self._g
            def get_node(self, nid):
                return self._g[nid]

        tl_multi = nodes.NODE_CLASS_MAPPINGS["TestComboTimeline"]().go(
            width=64, box=1, manifest="down", fresh=False, frames=209, cut_memory=False
        )
        tl_single = nodes.NODE_CLASS_MAPPINGS["TestComboTimeline"]().go(
            width=64, box=1, manifest="down", fresh=False, frames=107, cut_memory=False
        )

        def hash_win(g, tl_out):
            hasher = disk_cache.GraphHasher(_FakePrompt(g), {"tl"}, lambda nid: tl_out if nid == "tl" else None)
            return hasher.node("win")

        g_multi_active = downstream_graph(frames=209, prot_enabled=True, prot_strength=0.7)
        g_multi_zero = downstream_graph(frames=209, prot_enabled=True, prot_strength=0.0)
        g_multi_disabled = downstream_graph(frames=209, prot_enabled=False, prot_strength=0.7)
        g_single_active = downstream_graph(frames=107, prot_enabled=True, prot_strength=0.7)
        g_minimax_active = downstream_graph(frames=209, prot_enabled=True, prot_strength=0.7, cw_class="MiniMaxH3ContextWindows")

        with mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, {
            "MiniMaxH3ContextWindows": stand_in(
                "MiniMaxH3ContextWindows",
                {"model": "MODEL", "context_length": "INT", "context_overlap": "INT"},
                ("MODEL",),
                lambda model, context_length, context_overlap: (model,),
            )
        }):
            h_active = hash_win(g_multi_active, tl_multi)
            h_zero = hash_win(g_multi_zero, tl_multi)
            self.assertNotEqual(h_active, h_zero)

            # Verify downstream H3C_ContextWindows with active protection differs from unbumped hash.
            with mock.patch.object(
                disk_cache.GraphHasher,
                "_upstream_active_protection_windowed_stabilization",
                return_value=None,
            ):
                h_active_unbumped = hash_win(g_multi_active, tl_multi)
                h_disabled_unbumped = hash_win(g_multi_disabled, tl_multi)
                h_single_unbumped = hash_win(g_single_active, tl_single)
                h_minimax_unbumped = hash_win(g_minimax_active, tl_multi)

            self.assertNotEqual(h_active, h_active_unbumped)
            self.assertEqual(hash_win(g_multi_disabled, tl_multi), h_disabled_unbumped)
            self.assertEqual(hash_win(g_single_active, tl_single), h_single_unbumped)
            self.assertNotEqual(hash_win(g_minimax_active, tl_multi), h_minimax_unbumped)

        # 2. disk_cache.validate_entry() / has() rejects and auto-evicts legacy self-inconsistent windowed receipts
        #    (windowed_protection=True with descriptor.strength=0.0 != prepared.strength=0.70), while accepting
        #    consistent windowed receipts (including strength=0.0 == 0.0).
        ns = "legacy_win_test"
        samples = torch.randn(1, 24, 5, 4, 4)
        digest = disk_cache.content_digest(samples)

        def make_receipt(desc_strength, prep_strength):
            rec = protection.ProtectionReceipt()
            rec.complete = True
            rec.accepted = {digest}
            rec.descriptor = {
                "method": protection.METHOD,
                "windowed_protection": True,
                "strength": desc_strength,
            }
            rec.prepared = {"strength": prep_strength}
            return rec

        valid_key = "a" * 64
        disk_cache.save(ns, valid_key, {"samples": samples, protection.RECEIPT_KEY: make_receipt(0.7, 0.7)}, {})
        self.assertTrue(disk_cache.has(ns, valid_key))

        zero_key = "b" * 64
        disk_cache.save(ns, zero_key, {"samples": samples, protection.RECEIPT_KEY: make_receipt(0.0, 0.0)}, {})
        self.assertTrue(disk_cache.has(ns, zero_key))

        legacy_key = "c" * 64
        disk_cache.save(ns, legacy_key, {"samples": samples, protection.RECEIPT_KEY: make_receipt(0.0, 0.7)}, {})
        legacy_path, _ = disk_cache.entry_paths(ns, legacy_key)
        self.assertTrue(os.path.isfile(legacy_path))
        with self.assertRaisesRegex(ValueError, "legacy windowed protection receipt strength mismatch"):
            disk_cache.validate_entry(ns, legacy_key)
        self.assertFalse(disk_cache.has(ns, legacy_key))
        self.assertFalse(os.path.isfile(legacy_path))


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

    def test_steady_state_under_cap_saves_skip_scandir_and_rmdir(self):
        import hashlib

        sample = latent_for(1)
        with mock.patch.dict(os.environ, {
            disk_cache.ENV_MAX_ENTRIES: "211",
            disk_cache.ENV_MAX_BYTES: str(1024 * 1024 * 1024),
            disk_cache.ENV_STALE_TMP_SECONDS: "3600",
        }):
            # Warm the namespace tracker with a single initial save.
            warm_key = hashlib.sha256(b"warm").hexdigest()
            disk_cache.save("ns", warm_key, sample, self._record(warm_key, "warm"))

            # Subsequent 210 steady-state saves reach the exact cap (211) without scanning shards or calling os.rmdir.
            with mock.patch.object(disk_cache.os, "scandir", wraps=os.scandir) as scandir_spy, \
                    mock.patch.object(disk_cache.os, "rmdir", wraps=os.rmdir) as rmdir_spy:
                for idx in range(210):
                    key = hashlib.sha256(f"steady-{idx}".encode()).hexdigest()
                    disk_cache.save("ns", key, sample, self._record(key, f"s{idx}"))

            self.assertEqual(scandir_spy.call_count, 0)
            self.assertEqual(rmdir_spy.call_count, 0)

            # Removing an entry decrements in-memory accounting from 211 -> 210 so a replacement save stays at cap 211 without scanning.
            disk_cache.remove("ns", warm_key)
            with mock.patch.object(disk_cache.os, "scandir", wraps=os.scandir) as scandir_spy, \
                    mock.patch.object(disk_cache.os, "rmdir", wraps=os.rmdir) as rmdir_spy:
                extra_key = hashlib.sha256(b"steady-extra").hexdigest()
                disk_cache.save("ns", extra_key, sample, self._record(extra_key, "extra"))
            self.assertEqual(scandir_spy.call_count, 0)
            self.assertEqual(rmdir_spy.call_count, 0)

            # Hot load() hit on an already-tracked key avoids redundant os.path.getsize calls.
            with mock.patch.object(disk_cache.os.path, "getsize", wraps=os.path.getsize) as getsize_spy:
                disk_cache.load("ns", extra_key)
            self.assertEqual(getsize_spy.call_count, 0)

    def test_evict_namespace_zero_evictions_skips_rmdir_and_cap_enforcement_evicts_exact_lru(self):
        keys = [f"{i:02x}" + f"{i:062x}" for i in range(5)]
        with mock.patch.dict(os.environ, {
            disk_cache.ENV_MAX_ENTRIES: "100",
            disk_cache.ENV_MAX_BYTES: str(1024 * 1024 * 1024),
            disk_cache.ENV_STALE_TMP_SECONDS: "3600",
        }):
            for idx, key in enumerate(keys):
                disk_cache.save("ns", key, latent_for(idx + 1), self._record(key, f"v{idx}"))

            # Refresh recency of keys[0] so exact LRU order (oldest -> newest) is keys[1], keys[2], keys[3], keys[4], keys[0].
            disk_cache.load("ns", keys[0])

            # Zero evictions must execute zero os.rmdir calls.
            with mock.patch.object(disk_cache.os, "rmdir", wraps=os.rmdir) as rmdir_spy:
                evicted = disk_cache.evict_namespace("ns")
            self.assertEqual(evicted, 0)
            self.assertEqual(rmdir_spy.call_count, 0)

        # Lowering ENV_MAX_ENTRIES evicts the exact 2 oldest entries and runs os.rmdir only on their dirty shards.
        rmdir_targets = []
        real_rmdir = os.rmdir

        def spy_rmdir(path):
            rmdir_targets.append(os.path.normcase(os.path.abspath(path)))
            return real_rmdir(path)

        with mock.patch.dict(os.environ, {
            disk_cache.ENV_MAX_ENTRIES: "3",
            disk_cache.ENV_STALE_TMP_SECONDS: "3600",
        }), mock.patch.object(disk_cache.os, "rmdir", side_effect=spy_rmdir):
            evicted = disk_cache.evict_namespace("ns")

        self.assertEqual(evicted, 2)
        self.assertFalse(disk_cache.has("ns", keys[1]))
        self.assertFalse(disk_cache.has("ns", keys[2]))
        self.assertTrue(disk_cache.has("ns", keys[0]))
        self.assertTrue(disk_cache.has("ns", keys[3]))
        self.assertTrue(disk_cache.has("ns", keys[4]))
        expected_dirty = {
            os.path.normcase(os.path.abspath(os.path.dirname(disk_cache.entry_paths("ns", keys[1])[0]))),
            os.path.normcase(os.path.abspath(os.path.dirname(disk_cache.entry_paths("ns", keys[2])[0]))),
        }
        self.assertEqual(set(rmdir_targets), expected_dirty)

        # Saving one more entry under the lowered entry cap triggers lazy eviction and evicts the next oldest (keys[3]).
        k5 = "05" + "5" * 62
        with mock.patch.dict(os.environ, {
            disk_cache.ENV_MAX_ENTRIES: "3",
            disk_cache.ENV_STALE_TMP_SECONDS: "3600",
        }):
            disk_cache.save("ns", k5, latent_for(6), self._record(k5, "v5"))
        self.assertFalse(disk_cache.has("ns", keys[3]))
        self.assertTrue(disk_cache.has("ns", keys[4]))
        self.assertTrue(disk_cache.has("ns", keys[0]))
        self.assertTrue(disk_cache.has("ns", k5))

    def test_distinct_namespaces_do_not_block_each_other_on_shared_lock(self):
        import threading

        key_a = "aa" + "1" * 62
        key_b1 = "bb" + "1" * 62
        key_b2 = "bb" + "2" * 62
        disk_cache.save("ns_a", key_a, latent_for(1), self._record(key_a, "a"))

        ns_a_root = os.path.normcase(os.path.abspath(os.path.join(self.root, "ns_a")))
        entered_a = threading.Event()
        release_a = threading.Event()
        b_done = threading.Event()
        errors = []
        real_scandir = os.scandir

        def blocking_scandir(path, *args, **kwargs):
            norm = os.path.normcase(os.path.abspath(path))
            if norm == ns_a_root and not entered_a.is_set():
                entered_a.set()
                release_a.wait(timeout=5.0)
            return real_scandir(path, *args, **kwargs)

        def worker_a():
            try:
                disk_cache.evict_namespace("ns_a")
            except Exception as exc:
                errors.append(exc)

        def worker_b():
            try:
                disk_cache.save("ns_b", key_b1, latent_for(2), self._record(key_b1, "b1"))
                disk_cache.save("ns_b", key_b2, latent_for(3), self._record(key_b2, "b2"))
                disk_cache.evict_namespace("ns_b")
                b_done.set()
            except Exception as exc:
                errors.append(exc)

        with mock.patch.object(disk_cache.os, "scandir", side_effect=blocking_scandir):
            t_a = threading.Thread(target=worker_a)
            t_b = None
            t_a.start()
            try:
                self.assertTrue(entered_a.wait(timeout=5.0), "ns_a did not enter evict_namespace")

                t_b = threading.Thread(target=worker_b)
                t_b.start()
                self.assertTrue(
                    b_done.wait(timeout=5.0),
                    "writes/eviction to ns_b blocked while ns_a held its eviction lock",
                )
            finally:
                release_a.set()
                t_a.join(timeout=5.0)
                if t_b is not None:
                    t_b.join(timeout=5.0)

        self.assertEqual(errors, [])
        self.assertTrue(disk_cache.has("ns_b", key_b1))
        self.assertTrue(disk_cache.has("ns_b", key_b2))

    def test_evict_namespace_permission_error_keeps_locked_entry_accounted(self):
        keys = [f"{i:02x}" + f"{i:062x}" for i in range(4)]
        with mock.patch.dict(os.environ, {
            disk_cache.ENV_MAX_ENTRIES: "100",
            disk_cache.ENV_MAX_BYTES: str(1024 * 1024 * 1024),
            disk_cache.ENV_STALE_TMP_SECONDS: "3600",
        }):
            for idx in range(3):
                disk_cache.save("ns", keys[idx], latent_for(idx + 1), self._record(keys[idx], f"v{idx}"))

        locked_path, locked_sidecar = disk_cache.entry_paths("ns", keys[0])
        locked_size = os.path.getsize(locked_path)
        norm_locked = os.path.normcase(os.path.abspath(locked_path))
        real_remove = os.remove

        def guarded_remove(target):
            if os.path.normcase(os.path.abspath(target)) == norm_locked:
                raise PermissionError("simulated WinError 32 file lock")
            return real_remove(target)

        with mock.patch.dict(os.environ, {
            disk_cache.ENV_MAX_ENTRIES: "2",
            disk_cache.ENV_MAX_BYTES: str(1024 * 1024 * 1024),
            disk_cache.ENV_STALE_TMP_SECONDS: "3600",
        }), mock.patch.object(disk_cache.os, "remove", side_effect=guarded_remove):
            evicted = disk_cache.evict_namespace("ns")

        # keys[0]'s .safetensors stayed locked, so only its sidecar was deleted; eviction continued and evicted keys[1].
        self.assertEqual(evicted, 1)
        self.assertTrue(os.path.isfile(locked_path))
        self.assertFalse(os.path.exists(locked_sidecar))
        self.assertFalse(disk_cache.has("ns", keys[1]))
        self.assertTrue(disk_cache.has("ns", keys[2]))

        # Accounting must still include keys[0] with its remaining locked bytes, and must not bypass caps on next save.
        scope = disk_cache._namespace_scope("ns")
        state = disk_cache._NAMESPACE_STATES[scope]
        k2_path, k2_sidecar = disk_cache.entry_paths("ns", keys[2])
        expected_k2_size = os.path.getsize(k2_path) + os.path.getsize(k2_sidecar)
        self.assertIn(keys[0], state.entries)
        self.assertEqual(state.entries[keys[0]], locked_size)
        self.assertNotIn(keys[1], state.entries)
        self.assertEqual(state.entries[keys[2]], expected_k2_size)
        self.assertEqual(state.total_bytes, locked_size + expected_k2_size)

        # Saving keys[3] under cap=2 must trigger eviction (now unlocked, keys[0] is evicted first).
        with mock.patch.dict(os.environ, {
            disk_cache.ENV_MAX_ENTRIES: "2",
            disk_cache.ENV_MAX_BYTES: str(1024 * 1024 * 1024),
            disk_cache.ENV_STALE_TMP_SECONDS: "3600",
        }):
            disk_cache.save("ns", keys[3], latent_for(4), self._record(keys[3], "v3"))

        self.assertFalse(os.path.exists(locked_path))
        self.assertNotIn(keys[0], disk_cache._NAMESPACE_STATES[scope].entries)
        self.assertTrue(disk_cache.has("ns", keys[2]))
        self.assertTrue(disk_cache.has("ns", keys[3]))

    def test_missing_entry_not_resurrected_and_failed_remove_preserves_accounting(self):
        key = "cc" + "1" * 62
        with mock.patch.dict(os.environ, {
            disk_cache.ENV_MAX_ENTRIES: "100",
            disk_cache.ENV_MAX_BYTES: str(1024 * 1024 * 1024),
            disk_cache.ENV_STALE_TMP_SECONDS: "3600",
        }):
            disk_cache.save("ns", key, latent_for(1), self._record(key, "v1"))

        path, sidecar = disk_cache.entry_paths("ns", key)
        path_size = os.path.getsize(path)
        norm_path = os.path.normcase(os.path.abspath(path))
        real_remove = os.remove

        def guarded_remove(target):
            if os.path.normcase(os.path.abspath(target)) == norm_path:
                raise PermissionError("simulated WinError 32 file lock")
            return real_remove(target)

        # Failed remove() on .safetensors keeps key accounted with remaining on-disk size.
        with mock.patch.object(disk_cache.os, "remove", side_effect=guarded_remove):
            disk_cache.remove("ns", key)

        scope = disk_cache._namespace_scope("ns")
        state = disk_cache._NAMESPACE_STATES[scope]
        self.assertIn(key, state.entries)
        self.assertEqual(state.entries[key], path_size)
        self.assertEqual(state.total_bytes, path_size)

        # Real remove() deletes remaining file and pops key from accounting.
        disk_cache.remove("ns", key)
        self.assertNotIn(key, state.entries)
        self.assertEqual(state.total_bytes, 0)

        # Recording an already-deleted entry must not resurrect it as a phantom 0-byte entry.
        disk_cache._record_namespace_entry("ns", key, path, sidecar)
        self.assertNotIn(key, state.entries)
        self.assertEqual(state.total_bytes, 0)


if __name__ == "__main__":
    unittest.main()
