"""Behavioral unit tests for predecessor lineage aliases on CPU- and GPU-flattened segments."""

import copy
import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

try:
    import av
    import numpy as np
    import safetensors  # noqa: F401
    import torch
    _HAS_MEDIA_DEPS = hasattr(torch, "Tensor") and hasattr(torch, "zeros")
except Exception:
    _HAS_MEDIA_DEPS = False

SIZE = 32
RATE = 32000


def _install_comfy_stubs(test_case):
    """Install minimal isolated ComfyUI stubs when running outside a full ComfyUI checkout."""
    added_modules = []
    added_h3c_attrs = []
    saved_modules = {}

    def _put(name, mod):
        if name in sys.modules:
            saved_modules[name] = sys.modules[name]
        else:
            added_modules.append(name)
        sys.modules[name] = mod

    need_stub = "folder_paths" not in sys.modules
    if not need_stub:
        return

    tmp_root = tempfile.mkdtemp(prefix="h3c_lineage_stub_")

    def _cleanup():
        for name in reversed(added_modules):
            sys.modules.pop(name, None)
        for name, mod in saved_modules.items():
            sys.modules[name] = mod
        h3c_pkg = sys.modules.get("h3_continuity")
        if h3c_pkg is not None:
            for attr in added_h3c_attrs:
                if hasattr(h3c_pkg, attr):
                    delattr(h3c_pkg, attr)
        import shutil
        shutil.rmtree(tmp_root, ignore_errors=True)

    test_case.addCleanup(_cleanup)

    def _mk_pkg(name):
        m = types.ModuleType(name)
        m.__path__ = []
        _put(name, m)
        return m

    fp = types.ModuleType("folder_paths")
    fp.get_output_directory = lambda *a, **k: tmp_root
    fp.get_input_directory = lambda *a, **k: tmp_root
    fp.get_temp_directory = lambda *a, **k: tmp_root
    fp.get_user_directory = lambda *a, **k: tmp_root
    fp.get_directory_by_type = lambda *a, **k: tmp_root
    fp.get_folder_paths = lambda *a, **k: [tmp_root]
    fp.get_filename_list = lambda *a, **k: []
    fp.is_within_directory = lambda path, root: os.path.abspath(path).startswith(os.path.abspath(root))
    _put("folder_paths", fp)

    comfy = _mk_pkg("comfy")
    mm = types.ModuleType("comfy.model_management")
    mm.throw_exception_if_processing_interrupted = lambda: None
    mm.get_torch_device = lambda: torch.device("cpu")
    mm.intermediate_device = lambda: torch.device("cpu")
    mm.soft_empty_cache = lambda *a, **k: None
    mm.cpu_mode = lambda: True
    _put("comfy.model_management", mm)
    comfy.model_management = mm

    nt = types.ModuleType("comfy.nested_tensor")

    class _NestedTensor:
        is_nested = True

        def __init__(self, tensors):
            self._tensors = tuple(tensors)

        def unbind(self):
            return list(self._tensors)

    nt.NestedTensor = _NestedTensor
    _put("comfy.nested_tensor", nt)
    comfy.nested_tensor = nt

    cu = types.ModuleType("comfy.utils")
    cu.common_upscale = lambda samples, w, h, *a, **k: samples
    cu.ProgressBar = lambda total: types.SimpleNamespace(update=lambda n=1: None)
    _put("comfy.utils", cu)
    comfy.utils = cu

    ca = types.ModuleType("comfy.audio")
    ca.resample = lambda wave, sr_in, sr_out: wave
    _put("comfy.audio", ca)
    comfy.audio = ca

    cli = types.ModuleType("comfy.cli_args")
    cli.args = types.SimpleNamespace(disable_metadata=True)
    _put("comfy.cli_args", cli)
    comfy.cli_args = cli

    ce = _mk_pkg("comfy_execution")
    gu = types.ModuleType("comfy_execution.graph_utils")

    class _ExecutionBlocker:
        def __init__(self, val):
            self.value = val

    gu.ExecutionBlocker = _ExecutionBlocker
    gu.is_link = lambda v: isinstance(v, list) and len(v) == 2
    gu.GraphBuilder = object
    _put("comfy_execution.graph_utils", gu)
    ce.graph_utils = gu

    capi = _mk_pkg("comfy_api")
    latest = _mk_pkg("comfy_api.latest")
    latest.ComfyExtension = object
    latest.ui = types.SimpleNamespace(PreviewText=lambda text: {"text": [text]})

    class _NodeOutput:
        def __init__(self, *args, ui=None):
            self.args = args
            self.ui = ui

    class _IOType:
        def __call__(self, *a, **k):
            return self

        def Input(self, *a, **k):
            return None

        def Output(self, *a, **k):
            return None

    class _IOFactory:
        ComfyNode = object
        NodeOutput = _NodeOutput
        Schema = staticmethod(lambda **kw: kw)
        Hidden = types.SimpleNamespace(prompt="prompt", extra_pnginfo="extra_pnginfo", unique_id="unique_id")
        Autogrow = types.SimpleNamespace(TemplatePrefix=lambda *a, **k: None, Input=lambda *a, **k: None)

        def __getattr__(self, _name):
            return _IOType()

    latest.io = _IOFactory()
    _put("comfy_api.latest", latest)
    capi.latest = latest

    input_impl = _mk_pkg("comfy_api.latest._input_impl")
    vt = types.ModuleType("comfy_api.latest._input_impl.video_types")
    vt.set_video_color_properties = lambda *a, **k: None
    vt.video_stream_color_space = lambda *a, **k: "sRGB"
    _put("comfy_api.latest._input_impl.video_types", vt)
    input_impl.video_types = vt
    latest._input_impl = input_impl

    nh = types.ModuleType("node_helpers")
    nh.conditioning_set_values = lambda cond, values: cond
    _put("node_helpers", nh)

    srv = types.ModuleType("server")
    srv.PromptServer = types.SimpleNamespace(instance=None)
    _put("server", srv)

    c_nodes = types.ModuleType("nodes")
    c_nodes.NODE_CLASS_MAPPINGS = {}
    _put("nodes", c_nodes)

    cex = _mk_pkg("comfy_extras")
    cex_aud = types.ModuleType("comfy_extras.nodes_audio")
    cex_aud.load = lambda *a, **k: None
    _put("comfy_extras.nodes_audio", cex_aud)
    cex.nodes_audio = cex_aud

    # Track h3_continuity submodules loaded during the test so cleanup leaves sys.modules clean.
    for sub in (
        "store",
        "timing",
        "media",
        "latents",
        "layers",
        "timeline",
        "patches",
        "stacks",
        "flatten",
        "nodes",
        "box_checks",
        "continuous_decode",
        "timeline_node",
        "takes",
    ):
        full = f"h3_continuity.{sub}"
        if full not in sys.modules:
            added_h3c_attrs.append(sub)
            added_modules.append(full)


def _coded_images(frames, seed_val=1, size=SIZE):
    t = torch.zeros((frames, size, size, 3), dtype=torch.float32)
    for i in range(frames):
        t[i, :, :, 0] = ((seed_val * 37 + i * 3) % 255) / 255.0
        t[i, :, :, 1] = ((seed_val * 73 + i * 5) % 255) / 255.0
        t[i, :, :, 2] = ((seed_val * 19 + i * 7) % 255) / 255.0
    return t


def _make_latents(frames, fill=0.25, h=2, w=2):
    from h3_continuity import timing
    grid = frames
    if grid < 5 or (grid - 5) % 17 != 0:
        grid = 5 + 17 * max(0, (grid - 5 + 16) // 17)
    tokens = timing.tokens_for_frames(grid)
    ticks = timing.ticks_for_frames(grid)
    v = torch.full((1, 24, tokens, h, w), float(fill), dtype=torch.float32)
    a = torch.full((1, 32, 2, ticks), float(fill) * 0.5, dtype=torch.float32)
    return v, a


def _write_segment(
    folder,
    stem,
    frames,
    *,
    created,
    index,
    box_id,
    context_frames=0,
    played=None,
    carried_audio=False,
    carried_from=None,
    audio_carried_from=None,
    audio_pin=None,
    with_overlap=False,
    latent_fill=0.25,
    save_latents=True,
    sr=RATE,
):
    from h3_continuity import media, store, timing

    played_f = frames if played is None else played
    total_f = context_frames + played_f
    images = _coded_images(played_f, seed_val=index)
    wave_total = torch.linspace(-0.2, 0.2, timing.sample_at_frame(total_f, sr), dtype=torch.float32).repeat(2, 1)
    entry = {
        "index": index,
        "stem": stem,
        "frames": total_f,
        "context_frames": context_frames,
        "carried_audio": bool(carried_audio),
        "latent_width": SIZE,
        "latent_height": SIZE,
        "audio_sample_rate": sr,
        "created": created,
        "video": {
            "file": stem + ".mp4",
            "frames": played_f,
            "fps": 24,
            "width": SIZE,
            "height": SIZE,
            "color_space": "sRGB",
            "codec": "H.264",
        },
        "timeline": {"box": box_id},
    }
    if played is not None and total_f > context_frames + played_f:
        entry["played"] = played_f
    if carried_from is not None:
        entry["carried_from"] = carried_from
    if audio_carried_from is not None:
        entry["audio_carried_from"] = audio_carried_from
    if audio_pin is not None:
        entry["audio_pin"] = copy.deepcopy(audio_pin)

    s0 = timing.sample_at_frame(context_frames, sr)
    s1 = timing.sample_at_frame(context_frames + played_f, sr)
    media.write_segment_video(os.path.join(folder, entry["video"]["file"]), images, 24, 16, (wave_total[:, s0:s1], sr))
    if with_overlap and context_frames > 0:
        ov_file = stem + store.OVERLAP_SUFFIX
        media.write_segment_video(os.path.join(folder, ov_file), _coded_images(context_frames, seed_val=index + 10), 24, 16, None)
        entry["video"]["overlap"] = {"file": ov_file, "fps": 24, "color_space": "sRGB", "codec": "H.264"}
    if save_latents:
        v, a = _make_latents(total_f, fill=latent_fill)
        store.save_segment(folder, entry, v, a, wave_total)
        store.save_first_frame(folder, entry, images[0])
        store.save_last_frame(folder, entry, images[-1])
    return entry


def _make_doc(boxes, *, requires=None, switches=None):
    doc = {"version": 1, "boxes": boxes}
    if requires:
        doc["requires"] = list(requires)
    if switches:
        doc["switches"] = switches
    return json.dumps(doc)


def _box(box_id, frames, prompt="Test.", *, cut=False, exact=True, **extra):
    b = {"id": box_id, "frames": frames, "prompt": prompt, "cut": cut, "exact": exact}
    b.update(extra)
    return b


class _FakeVideoVAE:
    def __init__(self, fill=0.25):
        self.fill = fill

    def encode(self, pixels):
        from h3_continuity import timing
        n = int(pixels.shape[0])
        tok = timing.tokens_for_frames(n)
        return torch.full((1, 24, tok, SIZE // 16, SIZE // 16), float(self.fill), dtype=torch.float32)

    def decode(self, latents):
        from h3_continuity import timing
        frames = timing.frames_for_tokens(int(latents.shape[2]))
        return torch.full((frames, SIZE, SIZE, 3), 0.5, dtype=torch.float32)


class _FakeAudioVAE:
    def __init__(self, fill=0.125):
        self.fill = fill

    def encode(self, audio_in):
        from h3_continuity import timing
        if isinstance(audio_in, dict):
            wave = audio_in["waveform"]
            sr = int(audio_in["sample_rate"])
            samples = int(wave.shape[-1])
        else:
            # encode_audio_chunked passes [B, samples, C] at 32 kHz (RATE)
            samples = int(audio_in.shape[1]) if audio_in.ndim == 3 else int(audio_in.shape[-1])
            sr = RATE
        frames = max(5, round(samples * 24 / sr))
        ticks = timing.ticks_for_frames(frames)
        return torch.full((1, 32, 2, ticks), float(self.fill), dtype=torch.float32)


@unittest.skipUnless(_HAS_MEDIA_DEPS, "requires torch, numpy, av, and safetensors")
class FlattenLineageAliasesTest(unittest.TestCase):
    def setUp(self):
        _install_comfy_stubs(self)
        self.folder = tempfile.mkdtemp(prefix="h3c_flatten_lineage_")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))

    def _setup_two_clip_chain(self, *, clip1_frames=56, clip2_played=34, ctx=22):
        from h3_continuity import store, timing

        t1 = "2026-12-01T10:00:00"
        t2 = "2026-12-01T10:01:00"
        seg1 = _write_segment(
            self.folder,
            "seg_0001",
            clip1_frames,
            created=t1,
            index=1,
            box_id="a",
            context_frames=0,
            carried_audio=False,
            latent_fill=0.3,
        )
        # Ensure clip 2's leading context tokens match clip 1's trailing context tokens.
        seg2 = _write_segment(
            self.folder,
            "seg_0002",
            clip2_played,
            created=t2,
            index=2,
            box_id="b",
            context_frames=ctx,
            carried_audio=True,
            carried_from=t1,
            audio_pin={"start_tick": 0, "ticks": timing.ticks_for_frames(ctx)},
            with_overlap=True,
            latent_fill=0.3,
        )
        manifest = {"name": "seq_lineage", "segments": [seg1, seg2], "takes": [], "patches": []}
        store.write_manifest(self.folder, manifest)
        return manifest, seg1, seg2

    def _add_patch_take(self, manifest, base_entry, *, patch_id, frames, latent_fill=0.7):
        from h3_continuity import store

        p_entry = _write_segment(
            self.folder,
            f"patch@{patch_id}",
            frames,
            created="2026-12-01T10:02:00",
            index=base_entry["index"],
            box_id=base_entry["timeline"]["box"],
            context_frames=0,
            latent_fill=latent_fill,
        )
        p_entry["patch"] = patch_id
        p_entry["base_take"] = base_entry["created"]
        p_entry["latent_is_full_clip"] = True
        manifest.setdefault("patches", []).append(p_entry)
        store.write_manifest(self.folder, manifest)
        return p_entry

    def test_cpu_flatten_intact_tail_preserves_seams_audio_clock_decode_and_staleness(self):
        from h3_continuity import box_checks, continuous_decode, flatten, media, patches, store, timeline as rules, timing

        manifest, seg1, seg2 = self._setup_two_clip_chain(clip1_frames=56, clip2_played=34, ctx=22)
        seg2_before = copy.deepcopy(seg2)
        seg2_st_path = os.path.join(self.folder, seg2["stem"] + ".safetensors")
        with open(seg2_st_path, "rb") as fh:
            seg2_st_bytes_before = fh.read()
        orig_local = media.carried_local_sample(seg1, timing.sample_at_frame(56, RATE), seg2, 0, RATE)
        self.assertIsNotNone(orig_local)

        # Interior on-grid patch [0, 17) leaves tail frames [17, 56) completely untouched.
        self._add_patch_take(manifest, seg1, patch_id="p_interior", frames=22)
        interior_patch = {
            "id": "p_interior",
            "kind": "ai_chunk",
            "in_frame": 0,
            "out_frame": 17,
            "audio_mode": "keep_original",
        }
        tl = rules.parse(_make_doc([
            _box("a", 56, "First.", cut=True, patches=[interior_patch]),
            _box("b", 34, "Second.", cut=False),
        ], requires=[patches.FEATURE]))

        res = flatten.flatten_instant_cpu(self.folder, tl, manifest, 0, crf=16)
        flat1 = res["entry"]
        live = store.load_manifest(self.folder)
        seg2_after = live["segments"][1]

        # Downstream clip 2 manifest entry and safetensors must remain immutable.
        self.assertEqual(seg2_after, seg2_before)
        with open(seg2_st_path, "rb") as fh:
            self.assertEqual(fh.read(), seg2_st_bytes_before)

        # Flattened clip 1 has a fresh created timestamp and records predecessor lineage aliases.
        self.assertNotEqual(flat1["created"], seg1["created"])
        self.assertEqual(flat1.get("lineage_aliases"), [seg1["created"]])
        self.assertEqual(flat1.get("audio_lineage_aliases"), [{"created": seg1["created"], "frames": 56}])

        # Export video seam blending, 40 Hz audio alignment, scene clock, and continuous decode all stay intact.
        self.assertTrue(media.continuation_seam_eligible(flat1, seg2_after))
        flat_local = media.carried_local_sample(flat1, timing.sample_at_frame(56, RATE), seg2_after, 0, RATE)
        self.assertEqual(flat_local, orig_local)
        self.assertEqual(store.scene_cumulative_frames(live, seg2_after), 90)
        runs = continuous_decode.partition_scenes(live["segments"], folder=self.folder)
        self.assertEqual(len(runs), 1)
        self.assertEqual(len(runs[0].entries), 2)

        # Studio staleness check: no false stale_continuation with latents OR without latents.
        self.assertIsNone(box_checks.stale_continuation_problem(self.folder, tl, 1, seg2_after, {1: flat1, 2: seg2_after}))
        os.remove(os.path.join(self.folder, flat1["stem"] + ".safetensors"))
        self.assertIsNone(box_checks.stale_continuation_problem(self.folder, tl, 1, seg2_after, {1: flat1, 2: seg2_after}))

    def test_cpu_flatten_trim_in_and_repeated_flatten_preserve_40hz_audio_alignment(self):
        from h3_continuity import box_checks, flatten, media, patches, store, timeline as rules, timing

        manifest, seg1, seg2 = self._setup_two_clip_chain(clip1_frames=73, clip2_played=34, ctx=22)
        orig_local = media.carried_local_sample(seg1, timing.sample_at_frame(73, RATE), seg2, 0, RATE)
        self.assertIsNotNone(orig_local)

        # First flatten: trim_in=17 -> 56 frames remaining, outgoing tail intact.
        tl1 = rules.parse(_make_doc([
            _box("a", 73, "First.", cut=True, trim_in=17),
            _box("b", 34, "Second.", cut=False),
        ], requires=[patches.FEATURE]))
        flat1 = flatten.flatten_instant_cpu(self.folder, tl1, manifest, 0, crf=16)["entry"]
        self.assertEqual(flat1["frames"], 56)
        self.assertEqual(flat1.get("lineage_aliases"), [seg1["created"]])
        self.assertEqual(
            flat1.get("audio_lineage_aliases"),
            [{"created": seg1["created"], "frames": 73, "offset_frames": 17}],
        )
        self.assertTrue(media.continuation_seam_eligible(flat1, seg2))
        self.assertAlmostEqual(
            media.carried_local_sample(flat1, timing.sample_at_frame(56, RATE), seg2, 0, RATE),
            orig_local,
            delta=1,
        )
        # At 48 kHz (exact integer samples/frame = 2000), alignment is exact to 0 samples.
        orig_local_48k = media.carried_local_sample(seg1, timing.sample_at_frame(73, 48000), seg2, 0, 48000)
        self.assertEqual(
            media.carried_local_sample(flat1, timing.sample_at_frame(56, 48000), seg2, 0, 48000),
            orig_local_48k,
        )

        # Second flatten: another trim_in=17 -> 39 frames remaining, outgoing tail still intact.
        tl2 = rules.parse(_make_doc([
            _box("a", 56, "First.", cut=True, trim_in=17),
            _box("b", 34, "Second.", cut=False),
        ], requires=[patches.FEATURE]))
        flat2 = flatten.flatten_instant_cpu(self.folder, tl2, manifest, 0, crf=16)["entry"]
        live = store.load_manifest(self.folder)
        self.assertEqual(flat2["frames"], 39)
        self.assertEqual(flat2.get("lineage_aliases"), [flat1["created"], seg1["created"]])
        self.assertEqual(
            flat2.get("audio_lineage_aliases"),
            [
                {"created": flat1["created"], "frames": 56, "offset_frames": 17},
                {"created": seg1["created"], "frames": 73, "offset_frames": 34},
            ],
        )
        self.assertTrue(media.continuation_seam_eligible(flat2, seg2))
        self.assertAlmostEqual(
            media.carried_local_sample(flat2, timing.sample_at_frame(39, RATE), seg2, 0, RATE),
            orig_local,
            delta=1,
        )
        self.assertEqual(
            media.carried_local_sample(flat2, timing.sample_at_frame(39, 48000), seg2, 0, 48000),
            orig_local_48k,
        )
        self.assertEqual(store.scene_cumulative_frames(live, seg2), 39 + 34)
        # Even without latents, twice-flattened intact tail must not warn.
        os.remove(os.path.join(self.folder, flat2["stem"] + ".safetensors"))
        self.assertIsNone(box_checks.stale_continuation_problem(self.folder, tl2, 1, seg2, {1: flat2, 2: seg2}))

    def test_cpu_flatten_split_video_and_audio_tail_independence(self):
        from h3_continuity import flatten, media, patches, timeline as rules, timing

        # Case 1: Video tail intact, audio tail modified (ai_audio_only touching tail).
        manifest, seg1, seg2 = self._setup_two_clip_chain(clip1_frames=56, clip2_played=34, ctx=22)
        self._add_patch_take(manifest, seg1, patch_id="p_aud_tail", frames=56)
        aud_tail_patch = {
            "id": "p_aud_tail",
            "kind": "audio_patch",
            "in_frame": 34,
            "out_frame": 56,
            "audio_mode": "ai_audio_only",
        }
        tl_aud = rules.parse(_make_doc([
            _box("a", 56, "First.", cut=True, patches=[aud_tail_patch]),
            _box("b", 34, "Second.", cut=False),
        ], requires=[patches.FEATURE]))
        flat_aud = flatten.flatten_instant_cpu(self.folder, tl_aud, manifest, 0, crf=16)["entry"]
        self.assertEqual(flat_aud.get("lineage_aliases"), [seg1["created"]])
        self.assertNotIn("audio_lineage_aliases", flat_aud)
        self.assertTrue(media.continuation_seam_eligible(flat_aud, seg2))
        self.assertIsNone(media.carried_local_sample(flat_aud, timing.sample_at_frame(56, RATE), seg2, 0, RATE))

        # Case 2: Video tail modified (visual patch touching tail), audio tail intact (keep_original).
        folder2 = tempfile.mkdtemp(prefix="h3c_flatten_split_")
        self.addCleanup(lambda: __import__("shutil").rmtree(folder2, ignore_errors=True))
        orig_folder = self.folder
        self.folder = folder2
        try:
            manifest2, seg1_b, seg2_b = self._setup_two_clip_chain(clip1_frames=56, clip2_played=34, ctx=22)
            orig_local = media.carried_local_sample(seg1_b, timing.sample_at_frame(56, RATE), seg2_b, 0, RATE)
            self._add_patch_take(manifest2, seg1_b, patch_id="p_vid_tail", frames=56)
            vid_tail_patch = {
                "id": "p_vid_tail",
                "kind": "ai_chunk",
                "in_frame": 34,
                "out_frame": 56,
                "audio_mode": "keep_original",
            }
            tl_vid = rules.parse(_make_doc([
                _box("a", 56, "First.", cut=True, patches=[vid_tail_patch]),
                _box("b", 34, "Second.", cut=False),
            ], requires=[patches.FEATURE]))
            flat_vid = flatten.flatten_instant_cpu(self.folder, tl_vid, manifest2, 0, crf=16)["entry"]
            self.assertNotIn("lineage_aliases", flat_vid)
            self.assertEqual(flat_vid.get("audio_lineage_aliases"), [{"created": seg1_b["created"], "frames": 56}])
            self.assertFalse(media.continuation_seam_eligible(flat_vid, seg2_b))
            self.assertEqual(
                media.carried_local_sample(flat_vid, timing.sample_at_frame(56, RATE), seg2_b, 0, RATE),
                orig_local,
            )
        finally:
            self.folder = orig_folder

    def test_modified_outgoing_tail_omits_aliases_and_flags_stale_continuation(self):
        from h3_continuity import box_checks, continuous_decode, flatten, media, patches, store, timeline as rules, timing

        manifest, seg1, seg2 = self._setup_two_clip_chain(clip1_frames=56, clip2_played=34, ctx=22)

        # Direct helper checks for freeze, retime, and tail switch.
        v_frz, a_frz = flatten.resolve_flatten_outgoing_lineage(seg1, seg1, 56, 0, 56, 0, [], freeze={"frame": 10, "hold": 12})
        self.assertEqual((v_frz, a_frz), ([], []))
        v_ret, a_ret = flatten.resolve_flatten_outgoing_lineage(seg1, seg1, 56, 0, 56, 0, [], retimed=True)
        self.assertEqual((v_ret, a_ret), ([], []))
        v_sw, a_sw = flatten.resolve_flatten_outgoing_lineage(
            seg1, seg1, 56, 0, 56, 0, [],
            switch={"cuts": [{"layer": "l1", "at": 40}], "fade": 0, "sound": "screen"},
            clip_id="a",
        )
        self.assertEqual((v_sw, a_sw), ([], []))

        # End-to-end CPU flatten with trim_out (modifies outgoing tail).
        tl = rules.parse(_make_doc([
            _box("a", 56, "First.", cut=True, trim_out=39),
            _box("b", 34, "Second.", cut=False),
        ], requires=[patches.FEATURE]))
        flat1 = flatten.flatten_instant_cpu(self.folder, tl, manifest, 0, crf=16)["entry"]
        live = store.load_manifest(self.folder)

        self.assertNotIn("lineage_aliases", flat1)
        self.assertNotIn("audio_lineage_aliases", flat1)
        self.assertFalse(media.continuation_seam_eligible(flat1, seg2))
        self.assertIsNone(media.carried_local_sample(flat1, timing.sample_at_frame(39, RATE), seg2, 0, RATE))
        self.assertEqual(store.scene_cumulative_frames(live, seg2), 56)  # clip 2 alone (22 + 34), not 39 + 34
        runs = continuous_decode.partition_scenes(live["segments"], folder=self.folder)
        self.assertEqual(len(runs), 2)

        # With mismatched latents -> stale_continuation.
        v_diff, a_diff = _make_latents(39, fill=9.0)
        store.save_segment(self.folder, flat1, v_diff, a_diff, store.load_waveform(self.folder, flat1))
        prob_lat = box_checks.stale_continuation_problem(self.folder, tl, 1, seg2, {1: flat1, 2: seg2})
        self.assertIsNotNone(prob_lat)
        self.assertEqual(prob_lat["kind"], "stale_continuation")

        # Without latents -> stale_continuation.
        os.remove(os.path.join(self.folder, flat1["stem"] + ".safetensors"))
        prob_nolat = box_checks.stale_continuation_problem(self.folder, tl, 1, seg2, {1: flat1, 2: seg2})
        self.assertIsNotNone(prob_nolat)
        self.assertEqual(prob_nolat["kind"], "stale_continuation")

    def test_gpu_flatten_records_lineage_aliases_for_intact_tail_and_trim_in(self):
        from h3_continuity import box_checks, media, nodes, patches, store, timeline as rules, timeline_node, timing

        manifest, seg1, seg2 = self._setup_two_clip_chain(clip1_frames=56, clip2_played=34, ctx=22)
        orig_local = media.carried_local_sample(seg1, timing.sample_at_frame(56, RATE), seg2, 0, RATE)
        self.assertIsNotNone(orig_local)

        # Off-grid trim_in=10 forces Tier 2 GPU flatten while leaving outgoing tail intact.
        tl = rules.parse(_make_doc([
            _box("a", 56, "First.", cut=True, trim_in=10),
            _box("b", 34, "Second.", cut=False),
        ], requires=[patches.FEATURE]))

        with mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None):
            out = timeline_node.H3C_Timeline.flatten(
                0,
                tl,
                "seq_lineage",
                self.folder,
                manifest,
                SIZE,
                SIZE,
                22,
                True,
                None,
                0,
                None,
                _FakeVideoVAE(fill=0.9),
                _FakeAudioVAE(fill=0.15),
                None,
                defer_full_video=True,
            )
            segment = out.args[3]
            latent = out.args[2]
            video_lat, audio_lat = latent["samples"].unbind()
            nodes.H3C_SaveSegment.save_flatten(
                segment,
                video_lat,
                audio_lat,
                segment.frames,
                24.0,
                16,
                None,
                None,
                RATE,
                "First.",
                "",
            )

        live = store.load_manifest(self.folder)
        flat1 = live["segments"][0]
        seg2_after = live["segments"][1]

        self.assertNotEqual(flat1["created"], seg1["created"])
        self.assertEqual(flat1.get("lineage_aliases"), [seg1["created"]])
        self.assertEqual(
            flat1.get("audio_lineage_aliases"),
            [{"created": seg1["created"], "frames": 56, "offset_frames": 10}],
        )
        self.assertTrue(media.continuation_seam_eligible(flat1, seg2_after))
        # GPU-flattened clip plays 46 frames; offset_frames=10 maps prev_end_sample back to original 56-frame grid.
        self.assertAlmostEqual(
            media.carried_local_sample(flat1, timing.sample_at_frame(46, RATE), seg2_after, 0, RATE),
            orig_local,
            delta=1,
        )
        orig_local_48k = media.carried_local_sample(seg1, timing.sample_at_frame(56, 48000), seg2, 0, 48000)
        self.assertEqual(
            media.carried_local_sample(flat1, timing.sample_at_frame(46, 48000), seg2_after, 0, 48000),
            orig_local_48k,
        )
        # With .safetensors present, GPU-reencoded/zero-padded latents differ in MAD from seg2's carried overlap,
        # yet stale_continuation_problem must suppress false staleness for the flattened alias.
        self.assertIsNone(box_checks.stale_continuation_problem(self.folder, tl, 1, seg2_after, {1: flat1, 2: seg2_after}))
        os.remove(os.path.join(self.folder, flat1["stem"] + ".safetensors"))
        self.assertIsNone(box_checks.stale_continuation_problem(self.folder, tl, 1, seg2_after, {1: flat1, 2: seg2_after}))

    def test_gpu_flatten_faded_interior_patch_preserves_scene_cumulative_frames(self):
        from h3_continuity import media, nodes, patches, store, timeline as rules, timeline_node, timing

        manifest, seg1, seg2 = self._setup_two_clip_chain(clip1_frames=56, clip2_played=34, ctx=22)
        orig_local = media.carried_local_sample(seg1, timing.sample_at_frame(56, RATE), seg2, 0, RATE)
        self._add_patch_take(manifest, seg1, patch_id="p_fade", frames=56)
        faded_patch = {
            "id": "p_fade",
            "kind": "ai_chunk",
            "in_frame": 4,
            "out_frame": 20,
            "fade_in": 4,
            "fade_out": 4,
            "audio_mode": "keep_original",
        }
        tl = rules.parse(_make_doc([
            _box("a", 56, "First.", cut=True, patches=[faded_patch]),
            _box("b", 34, "Second.", cut=False),
        ], requires=[patches.FEATURE]))

        with mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None):
            out = timeline_node.H3C_Timeline.flatten(
                0, tl, "seq_lineage", self.folder, manifest, SIZE, SIZE, 22, True, None, 0,
                None, _FakeVideoVAE(fill=0.3), _FakeAudioVAE(fill=0.15), None, defer_full_video=True,
            )
            segment = out.args[3]
            video_lat, audio_lat = out.args[2]["samples"].unbind()
            nodes.H3C_SaveSegment.save_flatten(
                segment, video_lat, audio_lat, segment.frames, 24.0, 16, None, None, RATE, "First.", "",
            )

        live = store.load_manifest(self.folder)
        flat1 = live["segments"][0]
        seg2_after = live["segments"][1]
        self.assertEqual(flat1.get("lineage_aliases"), [seg1["created"]])
        self.assertEqual(flat1.get("audio_lineage_aliases"), [{"created": seg1["created"], "frames": 56}])
        self.assertTrue(media.continuation_seam_eligible(flat1, seg2_after))
        self.assertEqual(media.carried_local_sample(flat1, timing.sample_at_frame(56, RATE), seg2_after, 0, RATE), orig_local)
        self.assertEqual(store.scene_cumulative_frames(live, seg2_after), 90)

    def test_stack_on_flattened_clip_and_legacy_entries_work_without_migration(self):
        from h3_continuity import media, stacks, store, timing

        # Stack built on top of a flattened segment carries forward lineage aliases.
        flat1 = {
            "created": "2026-12-01T10:05:00",
            "frames": 56,
            "context_frames": 0,
            "video": {"file": "seg_0001.mp4"},
            "lineage_aliases": ["2026-12-01T10:00:00"],
            "audio_lineage_aliases": [{"created": "2026-12-01T10:00:00", "frames": 73, "offset_frames": 17}],
        }
        seg2 = {
            "created": "2026-12-01T10:01:00",
            "frames": 56,
            "context_frames": 22,
            "carried_audio": True,
            "carried_from": "2026-12-01T10:00:00",
        }
        stack_out = {"stack": True, "video": {}}
        stacks._apply_continuity_metadata(
            stack_out,
            self.folder,
            self.folder,
            flat1,
            39,
            17,
            0,
            False,
            video_tail_intact=True,
            audio_tail_intact=True,
            audio_entry=flat1,
        )
        self.assertTrue(store.matches_lineage(stack_out, "2026-12-01T10:00:00"))
        self.assertTrue(media.continuation_seam_eligible(stack_out, seg2))
        self.assertEqual(
            store.resolve_audio_lineage(stack_out, "2026-12-01T10:00:00"),
            (73, 34),
        )

        # Legacy entries without lineage_aliases or carried_from continue working.
        legacy_prev = {"created": "2026-12-01T09:00:00", "frames": 56, "context_frames": 0}
        legacy_next = {"created": "2026-12-01T09:01:00", "frames": 56, "context_frames": 22, "carried_audio": True}
        self.assertTrue(media.continuation_seam_eligible(legacy_prev, legacy_next))
        self.assertIsNotNone(media.carried_local_sample(legacy_prev, timing.sample_at_frame(56, RATE), legacy_next, 0, RATE))

    def test_single_pass_full_clip_continue_to_end_and_snapped_end_drop_aliases(self):
        from h3_continuity import flatten, patches, timeline as rules

        # Case 1: Single-pass full-clip ai_chunk with exit_mode="continue_to_end" and out_frame < played.
        # Video tail is modified -> no lineage_aliases; audio_mode="keep_original" keeps audio_lineage_aliases.
        manifest, seg1, _seg2 = self._setup_two_clip_chain(clip1_frames=56, clip2_played=34, ctx=22)
        p_cte = self._add_patch_take(manifest, seg1, patch_id="p_cte", frames=56)
        p_cte["patch_window"] = {"is_full_clip": True, "has_suffix_pin": False, "edit_end_l": 56, "snapped_end": 56}
        cte_patch = {
            "id": "p_cte",
            "kind": "ai_chunk",
            "in_frame": 0,
            "out_frame": 17,
            "exit_mode": "continue_to_end",
            "audio_mode": "keep_original",
        }
        tl_cte = rules.parse(_make_doc([
            _box("a", 56, "First.", cut=True, patches=[cte_patch]),
            _box("b", 34, "Second.", cut=False),
        ], requires=[patches.FEATURE]))
        flat_cte = flatten.flatten_instant_cpu(self.folder, tl_cte, manifest, 0, crf=16)["entry"]
        self.assertNotIn("lineage_aliases", flat_cte)
        self.assertEqual(flat_cte.get("audio_lineage_aliases"), [{"created": seg1["created"], "frames": 56}])

        # Case 2: Single-pass full-clip ai_chunk with exit_mode="continue_to_end" and audio_mode="regenerate"
        # drops BOTH video and audio lineage aliases.
        manifest2, seg1b, _seg2b = self._setup_two_clip_chain(clip1_frames=56, clip2_played=34, ctx=22)
        p_cte_a = self._add_patch_take(manifest2, seg1b, patch_id="p_cte_a", frames=56)
        p_cte_a["patch_window"] = {"is_full_clip": True, "has_suffix_pin": False, "edit_end_l": 56, "snapped_end": 56}
        cte_audio_patch = {
            "id": "p_cte_a",
            "kind": "ai_chunk",
            "in_frame": 0,
            "out_frame": 17,
            "exit_mode": "continue_to_end",
            "audio_mode": "regenerate",
        }
        tl_cte_a = rules.parse(_make_doc([
            _box("a", 56, "First.", cut=True, patches=[cte_audio_patch]),
            _box("b", 34, "Second.", cut=False),
        ], requires=[patches.FEATURE]))
        flat_cte_a = flatten.flatten_instant_cpu(self.folder, tl_cte_a, manifest2, 0, crf=16)["entry"]
        self.assertNotIn("lineage_aliases", flat_cte_a)
        self.assertNotIn("audio_lineage_aliases", flat_cte_a)

        # Case 3: Snapped patch_window reaching played with out_frame < played (e.g. out_frame=38, 56-38=18 < 22)
        # drops video aliases, and also drops audio aliases when audio_mode != "keep_original".
        manifest3, seg1c, _seg2c = self._setup_two_clip_chain(clip1_frames=56, clip2_played=34, ctx=22)
        p_snap = self._add_patch_take(manifest3, seg1c, patch_id="p_snap", frames=56)
        p_snap["patch_window"] = {"is_full_clip": True, "has_suffix_pin": False, "edit_end_l": 56, "snapped_end": 56}
        snap_patch_keep = {
            "id": "p_snap",
            "kind": "ai_chunk",
            "in_frame": 17,
            "out_frame": 38,
            "audio_mode": "keep_original",
        }
        v_aliases, a_aliases = flatten.resolve_flatten_outgoing_lineage(
            seg1c, seg1c, 56, 0, 56, 0, [(snap_patch_keep, self.folder, p_snap)], clip_id="a",
        )
        self.assertEqual(v_aliases, [])
        self.assertEqual(a_aliases, [{"created": seg1c["created"], "frames": 56}])

        snap_patch_regen = {**snap_patch_keep, "audio_mode": "regenerate"}
        v_aliases2, a_aliases2 = flatten.resolve_flatten_outgoing_lineage(
            seg1c, seg1c, 56, 0, 56, 0, [(snap_patch_regen, self.folder, p_snap)], clip_id="a",
        )
        self.assertEqual(v_aliases2, [])
        self.assertEqual(a_aliases2, [])

        # Case 4: Full-clip ai_audio_only patch with snapped end reaching played drops audio aliases while keeping video.
        p_aud_snap = self._add_patch_take(manifest3, seg1c, patch_id="p_aud_snap", frames=56)
        p_aud_snap["audio_window"] = {"is_full_clip": True, "has_suffix_pin": False, "edit_end_l": 56, "snapped_end": 56}
        aud_snap_patch = {
            "id": "p_aud_snap",
            "kind": "audio_patch",
            "in_frame": 17,
            "out_frame": 38,
            "audio_mode": "ai_audio_only",
        }
        v_aliases3, a_aliases3 = flatten.resolve_flatten_outgoing_lineage(
            seg1c, seg1c, 56, 0, 56, 0, [(aud_snap_patch, self.folder, p_aud_snap)], clip_id="a",
        )
        self.assertEqual(v_aliases3, [seg1c["created"]])
        self.assertEqual(a_aliases3, [])

    def test_status_no_false_tail_changed_after_flatten_with_carried_tail(self):
        from h3_continuity import flatten, patches, store, timeline as rules, timeline_node

        manifest, seg1, seg2 = self._setup_two_clip_chain(clip1_frames=56, clip2_played=34, ctx=22)
        tl_base = rules.parse(_make_doc([
            _box("a", 56, "First.", cut=True),
            _box("b", 34, "Second.", cut=False),
        ], requires=[patches.FEATURE]))
        # Record carried_tail on seg2 just as real timeline rendering does.
        seg2["timeline"]["carried_tail"] = timeline_node._tail_carry_digest(
            self.folder, tl_base, 0, seg1, manifest, 22, carried_audio=True,
        )
        store.write_manifest(self.folder, manifest)

        # Flatten clip 1 with an intact outgoing tail (interior patch [0, 17)).
        self._add_patch_take(manifest, seg1, patch_id="p_int_status", frames=22)
        tl_edit = rules.parse(_make_doc([
            _box("a", 56, "First.", cut=True, patches=[{
                "id": "p_int_status",
                "kind": "ai_chunk",
                "in_frame": 0,
                "out_frame": 17,
                "audio_mode": "keep_original",
            }]),
            _box("b", 34, "Second.", cut=False),
        ], requires=[patches.FEATURE]))
        flatten.flatten_instant_cpu(self.folder, tl_edit, manifest, 0, crf=16)

        live = store.load_manifest(self.folder)
        status = timeline_node._status(
            "seq_lineage", self.folder, tl_base, live, lambda _i, _e=None: True, known={"context_frames": 22}
        )
        clip2_warns = status["boxes"][1].get("seam_warnings") or []
        self.assertFalse(any(w.get("kind") == "tail_changed" for w in clip2_warns), clip2_warns)

        # If a new trim_out is later added on the flattened clip, tail_changed MUST fire.
        tl_trimmed = rules.parse(_make_doc([
            _box("a", 56, "First.", cut=True, trim_out=10),
            _box("b", 34, "Second.", cut=False),
        ], requires=[patches.FEATURE]))
        status_trimmed = timeline_node._status(
            "seq_lineage", self.folder, tl_trimmed, live, lambda _i, _e=None: True, known={"context_frames": 22}
        )
        clip2_warns_trimmed = status_trimmed["boxes"][1].get("seam_warnings") or []
        self.assertTrue(any(w.get("kind") == "tail_changed" for w in clip2_warns_trimmed), clip2_warns_trimmed)

        # If the flattened predecessor only preserved video (audio tail modified), carried_audio=True MUST warn,
        # while carried_audio=False must not warn.
        live["segments"][0].pop("audio_lineage_aliases", None)
        store.write_manifest(self.folder, live)
        status_audio_broken = timeline_node._status(
            "seq_lineage", self.folder, tl_base, live, lambda _i, _e=None: True, known={"context_frames": 22}
        )
        self.assertTrue(
            any(w.get("kind") == "tail_changed" for w in (status_audio_broken["boxes"][1].get("seam_warnings") or [])),
        )
        live["segments"][1]["carried_audio"] = False
        store.write_manifest(self.folder, live)
        status_video_only = timeline_node._status(
            "seq_lineage", self.folder, tl_base, live, lambda _i, _e=None: True, known={"context_frames": 22}
        )
        self.assertFalse(
            any(w.get("kind") == "tail_changed" for w in (status_video_only["boxes"][1].get("seam_warnings") or [])),
        )

    def test_takes_parent_and_anchor_bank_trace_follow_flattened_aliases(self):
        from h3_continuity import anchor_bank, takes

        t1 = "2026-12-01T10:00:00"
        t1_flat = "2026-12-01T10:05:00"
        t2 = "2026-12-01T10:01:00"
        t3 = "2026-12-01T10:02:00"

        flat1 = {
            "stem": "seg_0001_flat",
            "index": 1,
            "created": t1_flat,
            "frames": 56,
            "context_frames": 0,
            "lineage_aliases": [t1],
            "timeline": {"box": "a", "flattened": True},
        }
        seg2 = {
            "stem": "seg_0002",
            "index": 2,
            "created": t2,
            "frames": 56,
            "context_frames": 22,
            "carried_from": t1,
            "timeline": {"box": "b"},
        }
        seg3 = {
            "stem": "seg_0003",
            "index": 3,
            "created": t3,
            "frames": 56,
            "context_frames": 22,
            "carried_from": t2,
            "timeline": {"box": "c", "degradation_protection": {"source_created": t1}},
        }
        self.assertTrue(takes._parent(seg2, flat1))
        self.assertFalse(takes._parent(seg2, {"created": t1_flat}))

        manifest = {"segments": [flat1, seg2, seg3]}
        _, root_from_seg2 = anchor_bank._trace_manifest_scene_root(self.folder, manifest, seg2)
        self.assertIs(root_from_seg2, flat1)
        _, root_from_seg3 = anchor_bank._trace_manifest_scene_root(self.folder, manifest, seg3)
        self.assertIs(root_from_seg3, flat1)


if __name__ == "__main__":
    unittest.main()
