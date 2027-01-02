"""Tests for preserving seam metadata, carried audio prefixes, and overlap assets on stack and CPU-flattened entries."""

import copy
from dataclasses import asdict
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import av
import torch

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import (  # noqa: E402
    continuous_decode,
    flatten,
    layers,
    media,
    nodes,
    partial_video,
    patches,
    stacks,
    store,
    takes,
    timeline as rules,
    timeline_node,
    timing,
    track_output,
    tracks,
)

from .helpers import box, document  # noqa: E402
from .test_partial_video import coded  # noqa: E402

SIZE = 32
RATE = 32000


def _make_latents(frames, h=2, w=2):
    grid = frames
    if grid < 5 or (grid - 5) % 17 != 0:
        grid = 5 + 17 * max(0, (grid - 5 + 16) // 17)
    tokens = timing.tokens_for_frames(grid)
    ticks = timing.ticks_for_frames(grid)
    return (
        torch.zeros((1, 24, tokens, h, w), dtype=torch.float32),
        torch.zeros((1, 32, 2, ticks), dtype=torch.float32),
    )


def _decode_mp4_audio_samples(path):
    with av.open(path) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            return 0, None
        total = 0
        for frame in container.decode(stream):
            total += frame.samples
        return total, stream.rate


def _write_segment(
    folder,
    stem,
    images,
    waveform,
    *,
    created,
    index=1,
    box_id="a",
    context_frames=0,
    played=None,
    carried_audio=False,
    carried_from=None,
    audio_pin=None,
    with_overlap=False,
    sr=RATE,
    fps=24,
):
    frame_count = images.shape[0]
    played_f = frame_count if played is None else played
    total_f = context_frames + played_f
    entry = {
        "index": index,
        "stem": stem,
        "frames": total_f,
        "context_frames": context_frames,
        "carried_audio": bool(carried_audio),
        "audio_sample_rate": sr if waveform is not None else None,
        "created": created,
        "video": {
            "file": stem + ".mp4",
            "frames": frame_count,
            "fps": fps,
            "width": images.shape[2],
            "height": images.shape[1],
            "color_space": "sRGB",
            "codec": "H.264",
        },
        "timeline": {"box": box_id},
    }
    if played is not None:
        entry["played"] = played_f
    if carried_from is not None:
        entry["carried_from"] = carried_from
    if audio_pin is not None:
        entry["audio_pin"] = dict(audio_pin)

    mp4_audio = None
    if waveform is not None:
        s0 = timing.sample_at_frame(context_frames, sr)
        s1 = timing.sample_at_frame(context_frames + played_f, sr)
        mp4_audio = (waveform[:, s0:s1], sr)
    media.write_segment_video(os.path.join(folder, entry["video"]["file"]), images, fps, 16, mp4_audio)

    if with_overlap and context_frames > 0:
        overlap_file = stem + store.OVERLAP_SUFFIX
        overlap_imgs = coded(4, index % 3, images.shape[1])
        media.write_segment_video(os.path.join(folder, overlap_file), overlap_imgs, fps, 10, None)
        entry["video"]["overlap"] = {
            "file": overlap_file,
            "frames": 4,
            "fps": fps,
            "color_space": "sRGB",
            "codec": "H.264",
        }

    v_lat, a_lat = _make_latents(total_f)
    store.save_segment(folder, entry, v_lat, a_lat, waveform)
    return entry


class StackAndFlattenSeamTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c-stack-seams-")

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def _two_clip_continuing_setup(self, clip1_frames=56, clip2_played=34, ctx=22, clip2_patches=None, clip2_trim_in=0, clip2_trim_out=None):
        t1 = "2026-12-01T10:00:00"
        t2 = "2026-12-01T10:01:00"
        pin = {"start_tick": 2, "ticks": 8}

        wave1 = torch.full((2, timing.sample_at_frame(clip1_frames, RATE)), 0.25, dtype=torch.float32)
        seg1 = _write_segment(
            self.folder, "seg_0001", coded(clip1_frames, 0, SIZE), wave1,
            created=t1, index=1, box_id="a", context_frames=0, played=clip1_frames,
        )

        prefix_s = timing.sample_at_frame(ctx, RATE)
        played_s = timing.sample_at_frame(clip2_played, RATE)
        wave2 = torch.cat([
            torch.full((2, prefix_s), 0.25, dtype=torch.float32),
            torch.full((2, played_s), 0.60, dtype=torch.float32),
        ], dim=1)
        seg2 = _write_segment(
            self.folder, "seg_0002", coded(clip2_played, 1, SIZE), wave2,
            created=t2, index=2, box_id="b", context_frames=ctx, played=clip2_played,
            carried_audio=True, carried_from=t1, audio_pin=pin, with_overlap=True,
        )

        b1 = box("a", clip1_frames, "First.", cut=True, exact=True)
        b2_kwargs = {"cut": False, "exact": True}
        if clip2_patches:
            b2_kwargs["patches"] = clip2_patches
        if clip2_trim_in:
            b2_kwargs["trim_in"] = clip2_trim_in
        if clip2_trim_out is not None:
            b2_kwargs["trim_out"] = clip2_trim_out
        b2 = box("b", clip2_played, "Second.", **b2_kwargs)
        req = ["clip-edits-1"] if (clip2_patches or clip2_trim_in or clip2_trim_out is not None) else []
        tl = rules.parse(json.dumps(document([b1, b2], requires=req)))
        manifest = {"version": 1, "name": "seq_seams", "segments": [seg1, seg2], "patches": [], "takes": []}
        store.write_manifest(self.folder, manifest)
        return tl, manifest, seg1, seg2

    def test_audio_only_stack_and_tail_trim_preserve_seam_metadata_prefix_and_played_mp4(self):
        # 1. Audio-only duck (stream-copy path) on continuing clip 2.
        duck_patch = {"id": "p_duck", "kind": "audio_patch", "in_frame": 4, "out_frame": 20, "audio_mode": "duck", "gain_db": -12.0}
        tl, manifest, seg1, seg2 = self._two_clip_continuing_setup(clip2_patches=[duck_patch])
        view, _ = stacks.substitute(self.folder, tl, manifest, 2, 16)
        stack_b = view["segments"][1]

        self.assertEqual(stack_b["stack"], "b")
        self.assertEqual(stack_b["context_frames"], 22)
        self.assertEqual(stack_b["frames"], 22 + 34)
        self.assertEqual(stack_b["played"], 34)
        self.assertTrue(stack_b.get("carried_audio"))
        self.assertEqual(stack_b.get("carried_from"), seg1["created"])
        self.assertEqual(stack_b.get("audio_pin"), {"start_tick": 2, "ticks": 8})
        self.assertEqual(stack_b["video"]["overlap"]["file"], "seg_0002_overlap.mp4")
        self.assertTrue(store.has_overlap_video(self.folder, stack_b))
        # Tail is untrimmed and unedited -> base_created & base_frames recorded.
        self.assertEqual(stack_b.get("base_created"), seg2["created"])
        self.assertEqual(stack_b.get("base_frames"), seg2["frames"])

        # Safetensors waveform keeps carried prefix [0 : ctx_s] + ducked played region.
        w_stack = store.load_waveform(self.folder, stack_b)
        ctx_s = timing.sample_at_frame(22, RATE)
        played_s = timing.sample_at_frame(34, RATE)
        self.assertEqual(w_stack.shape[1], ctx_s + played_s)
        self.assertTrue(torch.allclose(w_stack[:, :ctx_s], torch.full((2, ctx_s), 0.25)))
        d0, d1 = timing.sample_at_frame(4, RATE), timing.sample_at_frame(20, RATE)
        self.assertAlmostEqual(float(w_stack[0, ctx_s + (d0 + d1) // 2]), 0.60 * (10 ** (-12.0 / 20.0)), places=4)

        # Playable stack@b.mp4 audio stream contains played frames only (no carried prefix).
        mp4_samples, mp4_sr = _decode_mp4_audio_samples(os.path.join(self.folder, stack_b["video"]["file"]))
        expected_mp4 = round(played_s * mp4_sr / RATE)
        self.assertAlmostEqual(mp4_samples, expected_mp4, delta=2500)
        self.assertLess(mp4_samples, round((ctx_s + played_s) * mp4_sr / RATE) - 10000)

        # 2. Tail-trimmed stack (composited re-encode path) on continuing clip 2.
        tl_trim, manifest_trim, seg1_t, _ = self._two_clip_continuing_setup(clip2_trim_out=24)
        view_trim, _ = stacks.substitute(self.folder, tl_trim, manifest_trim, 2, 16)
        stack_trim = view_trim["segments"][1]

        self.assertEqual(stack_trim["context_frames"], 22)
        self.assertEqual(stack_trim["frames"], 22 + 24)
        self.assertEqual(stack_trim["played"], 24)
        self.assertEqual(stack_trim["trim_head_handle"], 0)
        self.assertEqual(stack_trim["trim_tail_handle"], 10)
        self.assertTrue(stack_trim.get("carried_audio"))
        self.assertEqual(stack_trim.get("carried_from"), seg1_t["created"])
        self.assertEqual(stack_trim.get("audio_pin"), {"start_tick": 2, "ticks": 8})
        self.assertTrue(store.has_overlap_video(self.folder, stack_trim))
        # Tail was trimmed -> outgoing base_created/base_frames omitted.
        self.assertNotIn("base_created", stack_trim)
        self.assertNotIn("base_frames", stack_trim)

        w_trim = store.load_waveform(self.folder, stack_trim)
        self.assertEqual(w_trim.shape[1], ctx_s + timing.sample_at_frame(24 + 10, RATE))
        self.assertTrue(torch.allclose(w_trim[:, :ctx_s], torch.full((2, ctx_s), 0.25)))

        mp4_trim_samples, mp4_trim_sr = _decode_mp4_audio_samples(os.path.join(self.folder, stack_trim["video"]["file"]))
        expected_trim_mp4 = round(timing.sample_at_frame(24 + 10, RATE) * mp4_trim_sr / RATE)
        self.assertAlmostEqual(mp4_trim_samples, expected_trim_mp4, delta=2500)

    def test_all_three_stitchers_detect_overlap_seam_for_eligible_stack(self):
        duck_patch = {"id": "p_duck", "kind": "audio_patch", "in_frame": 4, "out_frame": 20, "audio_mode": "duck", "gain_db": -6.0}
        tl, manifest, seg1, _ = self._two_clip_continuing_setup(clip2_patches=[duck_patch])
        view, _ = stacks.substitute(self.folder, tl, manifest, 2, 16)
        stack_b = view["segments"][1]

        # 1. Full-video stitcher: nodes._video_seams
        parts = [
            (seg1, 0, store.played_frames(seg1), False),
            (stack_b, 0, store.played_frames(stack_b), False),
        ]
        seams = nodes._video_seams(self.folder, parts)
        self.assertIsNone(seams[0])
        self.assertIsNotNone(seams[1])
        self.assertEqual(seams[1]["overlap"], os.path.join(self.folder, "seg_0002_overlap.mp4"))

        # 2. Partial-video stitcher: partial_video._encode_partial
        source_path = os.path.join(self.folder, "source.mp4")
        media.write_segment_video(source_path, coded(90, 2, SIZE), 24, 16, None)
        source_rec = {"file": "source.mp4", "frames": 90, "fps": 24, "width": SIZE, "height": SIZE}
        found = [
            (seg1, 0, store.played_frames(seg1)),
            (stack_b, 0, store.played_frames(stack_b)),
        ]
        captured_seams = []
        orig_build = media.build_full_video

        def spy_build(*args, **kwargs):
            captured_seams.append(kwargs.get("seams"))
            return orig_build(*args, **kwargs)

        with mock.patch.object(media, "build_full_video", side_effect=spy_build):
            partial_video._encode_partial(
                self.folder, "seq_seams", tl, source_rec, found, 2, "fp1", (), 16, blend_seams=True
            )
        self.assertEqual(len(captured_seams), 1)
        self.assertIsNone(captured_seams[0][0])
        self.assertIsNotNone(captured_seams[0][1])
        self.assertEqual(captured_seams[0][1]["overlap"], os.path.join(self.folder, "seg_0002_overlap.mp4"))

        # 3. Multi-track stitcher: track_output.build (_continuing_pair)
        b1 = box("a", 56, "First.", cut=True, exact=True, track="v1", start=0)
        b2 = box("b", 34, "Second.", cut=False, exact=True, track="v1", start=56, patches=[duck_patch])
        tl_tracks = rules.parse(json.dumps(document(
            [b1, b2],
            requires=[tracks.FEATURE, "clip-edits-1"],
            tracks=[{"id": "v1", "type": "video", "name": "Video 1"}],
        )))
        with mock.patch.object(media, "_decode_overlap", wraps=media._decode_overlap) as spy_overlap:
            track_output.build(self.folder, "seq_seams", tl_tracks, manifest, 16, quality="master")
        self.assertEqual(spy_overlap.call_count, 1)
        self.assertEqual(spy_overlap.call_args[0][0], os.path.join(self.folder, "seg_0002_overlap.mp4"))

    def test_audio_assembly_100ms_crossfade_and_outgoing_40hz_alignment(self):
        # 3-clip continuing chain: clip1 -> clip2 (edited stack with duck on [4, 18)) -> clip3 (continuing from clip2).
        t1, t2, t3 = "2026-12-01T11:00:00", "2026-12-01T11:01:00", "2026-12-01T11:02:00"
        f1, f2, f3, ctx = 56, 34, 34, 22
        # Clip 1: 56 frames; Clip 2: ctx=22 + played=34 (total 56); Clip 3: ctx=22 + played=34 (total 56).
        w1 = torch.full((2, timing.sample_at_frame(f1, RATE)), 0.2, dtype=torch.float32)
        seg1 = _write_segment(
            self.folder, "seg_0001", coded(f1, 0, SIZE), w1,
            created=t1, index=1, box_id="a", context_frames=0, played=f1,
        )
        w2 = torch.cat([
            torch.full((2, timing.sample_at_frame(ctx, RATE)), 0.4, dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(f2, RATE)), 0.8, dtype=torch.float32),
        ], dim=1)
        seg2 = _write_segment(
            self.folder, "seg_0002", coded(f2, 1, SIZE), w2,
            created=t2, index=2, box_id="b", context_frames=ctx, played=f2,
            carried_audio=True, carried_from=t1, audio_pin={"start_tick": 1, "ticks": 4}, with_overlap=True,
        )
        w3 = torch.cat([
            torch.full((2, timing.sample_at_frame(ctx, RATE)), 0.8, dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(f3, RATE)), 0.5, dtype=torch.float32),
        ], dim=1)
        seg3 = _write_segment(
            self.folder, "seg_0003", coded(f3, 2, SIZE), w3,
            created=t3, index=3, box_id="c", context_frames=ctx, played=f3,
            carried_audio=True, carried_from=t2, with_overlap=True,
        )

        duck = {"id": "p_duck", "kind": "audio_patch", "in_frame": 4, "out_frame": 18, "audio_mode": "duck", "gain_db": -12.0}
        tl = rules.parse(json.dumps(document(
            [
                box("a", f1, "One.", cut=True, exact=True),
                box("b", f2, "Two.", cut=False, exact=True, patches=[duck]),
                box("c", f3, "Three.", cut=False, exact=True),
            ],
            requires=["clip-edits-1"],
        )))
        manifest = {"version": 1, "name": "seq_chain", "segments": [seg1, seg2, seg3], "patches": [], "takes": []}
        view, _ = stacks.substitute(self.folder, tl, manifest, 3, 16)
        stack2 = view["segments"][1]

        # Compare carried_local_sample for seg3 after native seg2 vs after stack2.
        end_sample_2 = timing.sample_at_frame(ctx + f2, RATE)
        native_local = media.carried_local_sample(seg2, end_sample_2, seg3, 0, RATE)
        stack_local = media.carried_local_sample(stack2, end_sample_2, seg3, 0, RATE)
        self.assertIsNotNone(native_local)
        self.assertEqual(stack_local, native_local)

        # Assemble audio for [seg1, stack2, seg3]: must NOT fall back to _declick_cut at either join!
        items = [
            (seg1, 0, f1, f1, store.load_waveform(self.folder, seg1), RATE, False),
            (stack2, 0, f2, f2, store.load_waveform(self.folder, stack2), RATE, False),
            (seg3, 0, f3, f3, store.load_waveform(self.folder, seg3), RATE, False),
        ]
        with mock.patch.object(media, "_declick_cut", wraps=media._declick_cut) as spy_declick:
            assembled, out_sr = media.assemble_entry_audio(items)
        # _declick_cut may only run at movie start (start == 0), never on the incoming joins of stack2 or seg3.
        declick_starts = [call.args[1] for call in spy_declick.call_args_list]
        self.assertEqual(declick_starts, [0])
        self.assertEqual(out_sr, RATE)
        # Verify 100ms crossfade occurred right before join 1 (at sample_at_frame(f1, RATE)):
        # midpoint of 100ms crossfade blends seg1 (0.2) and stack2 carried prefix (0.4) -> ~0.3.
        join1 = timing.sample_at_frame(f1, RATE)
        fade_samples = round(media.CROSSFADE_SECONDS * RATE)
        mid_fade = join1 - fade_samples // 2
        self.assertAlmostEqual(float(assembled[0, mid_fade]), 0.3, delta=0.02)

        # If clip 2's tail is trimmed, carried_local_sample for seg3 must return None.
        tl_trimmed = rules.parse(json.dumps(document(
            [
                box("a", f1, "One.", cut=True, exact=True),
                box("b", f2, "Two.", cut=False, exact=True, trim_out=24),
                box("c", f3, "Three.", cut=False, exact=True),
            ],
            requires=["clip-edits-1"],
        )))
        view_trimmed, _ = stacks.substitute(self.folder, tl_trimmed, manifest, 3, 16)
        stack2_trimmed = view_trimmed["segments"][1]
        self.assertIsNone(media.carried_local_sample(stack2_trimmed, timing.sample_at_frame(ctx + 24, RATE), seg3, 0, RATE))

    def test_mismatched_incoming_boundaries_disable_overlap_and_prefix(self):
        # 1. trim_in > 0 disables incoming continuity.
        tl_ti, manifest_ti, _, _ = self._two_clip_continuing_setup(clip2_trim_in=6)
        view_ti, _ = stacks.substitute(self.folder, tl_ti, manifest_ti, 2, 16)
        st_ti = view_ti["segments"][1]
        self.assertEqual(st_ti["context_frames"], 0)
        self.assertEqual(st_ti["frames"], 28)
        self.assertEqual(st_ti["trim_head_handle"], 6)
        self.assertEqual(st_ti["trim_tail_handle"], 0)
        self.assertNotIn("overlap", st_ti["video"])
        self.assertNotIn("carried_audio", st_ti)
        self.assertNotIn("carried_from", st_ti)
        self.assertNotIn("audio_pin", st_ti)
        self.assertEqual(store.load_waveform(self.folder, st_ti).shape[1], timing.sample_at_frame(6 + 28, RATE))

        # 2. Visual patch replacing frame 0 disables incoming continuity.
        tl_p, manifest_p, _, seg2_p = self._two_clip_continuing_setup()
        p_entry = _write_segment(
            self.folder, "patch@p_vis", coded(34, 2, SIZE),
            torch.full((2, timing.sample_at_frame(34, RATE)), 0.1, dtype=torch.float32),
            created="2026-12-01T10:05:00", index=1, box_id="b", context_frames=0, played=34,
        )
        p_entry["patch"] = "p_vis"
        p_entry["base_take"] = seg2_p["created"]
        manifest_p["patches"] = [p_entry]
        tl_p_edit = rules.parse(json.dumps(document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", 34, "Second.", cut=False, exact=True, patches=[
                    {"id": "p_vis", "kind": "ai_chunk", "in_frame": 0, "out_frame": 12, "audio_mode": "keep_original"},
                ]),
            ],
            requires=["clip-edits-1"],
        )))
        view_p, _ = stacks.substitute(self.folder, tl_p_edit, manifest_p, 2, 16)
        st_p = view_p["segments"][1]
        self.assertEqual(st_p["context_frames"], 0)
        self.assertEqual(st_p["frames"], 34)
        self.assertNotIn("overlap", st_p["video"])
        self.assertNotIn("carried_audio", st_p)

        # 3. Freeze hold disables incoming continuity.
        tl_frz = rules.parse(json.dumps(document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", 34, "Second.", cut=False, exact=True, freeze={
                    "source_take": seg2_p["created"], "source_frame": 3, "frames": 20,
                }),
            ],
            requires=["clip-edits-1"],
        )))
        view_frz, _ = stacks.substitute(self.folder, tl_frz, manifest_p, 2, 16)
        st_frz = view_frz["segments"][1]
        self.assertEqual(st_frz["context_frames"], 0)
        self.assertNotIn("overlap", st_frz["video"])

        # 4. Layer switch replacing frame 0 disables incoming continuity.
        layer_entry = _write_segment(
            self.folder, layers.stem("b2"), coded(34, 2, SIZE),
            torch.full((2, timing.sample_at_frame(34, RATE)), 0.3, dtype=torch.float32),
            created="2026-12-01T10:06:00", index=1, box_id="b", context_frames=0, played=34,
        )
        layer_item = {"id": "b2", "seed": 7, "prompt": "Alt.", "first": "", "last": "", "previews": [],
                      "memory": "off", "memories": [], "dialogue": "cues"}
        tl_sw = rules.parse(json.dumps(document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", 34, "Second.", cut=False, exact=True, layers=[layer_item],
                    switch={"cuts": [{"at": 10, "to": "b2"}], "fade": 0, "sound": "screen"}),
            ],
            requires=["video-layers-1"],
        )))
        frame0_switch = {"cuts": [{"at": 0, "to": "b2"}], "fade": 0, "sound": "screen"}
        st_sw = stacks.build(self.folder, tl_sw, 1, seg2_p, {"b2": layer_entry}, 16, switch=frame0_switch, manifest=manifest_p)
        self.assertEqual(st_sw["context_frames"], 0)
        self.assertNotIn("overlap", st_sw["video"])
        self.assertNotIn("carried_audio", st_sw)

    def test_flatten_instant_cpu_preserves_overlap_sidecar_audio_pin_and_roundtrips_waveform(self):
        # Continuing clip 2: context_frames=22, played=51 (total 73 = 17*4+5 on-grid), tail-trimmed to 34 (total 56 = 17*3+5 on-grid).
        tl, manifest, seg1, seg2 = self._two_clip_continuing_setup(clip1_frames=56, clip2_played=51, ctx=22, clip2_trim_out=34)

        res = flatten.flatten_instant_cpu(self.folder, tl, manifest, 1, crf=16)
        self.assertTrue(res["ok"])
        flat_entry = res["entry"]

        self.assertEqual(flat_entry["context_frames"], 22)
        self.assertEqual(flat_entry["frames"], 22 + 34)
        self.assertTrue(flat_entry["carried_audio"])
        self.assertEqual(flat_entry["carried_from"], seg1["created"])
        self.assertEqual(flat_entry["audio_pin"], {"start_tick": 2, "ticks": 8})

        expected_overlap = flat_entry["stem"] + store.OVERLAP_SUFFIX
        self.assertEqual(flat_entry["video"]["overlap"]["file"], expected_overlap)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, expected_overlap)))
        self.assertTrue(store.has_overlap_video(self.folder, flat_entry))

        # Archived base take in takes/ also kept its original _overlap.mp4 intact.
        archived_dir = os.path.join(self.folder, manifest["takes"][-1]["folder"])
        self.assertTrue(os.path.isfile(os.path.join(archived_dir, "seg_0002_overlap.mp4")))

        # Flattened waveform has [0 : ctx_s] = 0.25 (carried prefix) and [ctx_s : ctx_s + played_s] = 0.60 (played).
        flat_wave = store.load_waveform(self.folder, flat_entry)
        ctx_s = timing.sample_at_frame(22, RATE)
        played_s = timing.sample_at_frame(34, RATE)
        self.assertEqual(flat_wave.shape[1], ctx_s + played_s)
        self.assertTrue(torch.allclose(flat_wave[:, :ctx_s], torch.full((2, ctx_s), 0.25)))
        self.assertTrue(torch.allclose(flat_wave[:, ctx_s:], torch.full((2, played_s), 0.60)))

        # No temporary staged overlap files left behind.
        leftovers = [f for f in os.listdir(self.folder) if ".h3c_flatten_overlap_" in f]
        self.assertEqual(leftovers, [])

    def test_flatten_instant_cpu_cleans_up_staged_overlap_on_error(self):
        tl, manifest, _, _ = self._two_clip_continuing_setup(clip1_frames=56, clip2_played=51, ctx=22, clip2_trim_out=34)
        with mock.patch.object(store, "archive_box", side_effect=RuntimeError("simulated archive failure")):
            with self.assertRaises(RuntimeError):
                flatten.flatten_instant_cpu(self.folder, tl, manifest, 1, crf=16)
        leftovers = [f for f in os.listdir(self.folder) if ".h3c_flatten" in f]
        self.assertEqual(leftovers, [])
        # Original base overlap sidecar is untouched.
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0002_overlap.mp4")))

    def test_legacy_cached_stack_rebuilds_automatically_on_format_version_mismatch(self):
        duck_patch = {"id": "p_duck", "kind": "audio_patch", "in_frame": 4, "out_frame": 20, "audio_mode": "duck", "gain_db": -12.0}
        tl, manifest, _, seg2 = self._two_clip_continuing_setup(clip2_patches=[duck_patch])

        # Write a legacy cached stack@b with old sources digest (missing format version) and context_frames=0.
        legacy_mp4 = os.path.join(self.folder, "stack@b.mp4")
        media.write_segment_video(legacy_mp4, coded(34, 1, SIZE), 24, 16, None)
        legacy_entry = {
            "stack": "b",
            "stem": "stack@b",
            "frames": 34,
            "context_frames": 0,
            "played": 34,
            "video": {"file": "stack@b.mp4", "frames": 34, "fps": 24, "width": SIZE, "height": SIZE},
            "audio_sample_rate": RATE,
            "sources": "legacy-old-digest-without-format-version",
            "created": "2026-11-01T00:00:00",
            "timeline": {"box": "b"},
        }
        store.save_segment(
            self.folder, legacy_entry,
            torch.zeros(1, 1, 1, 1, 1), torch.zeros(1, 1, 1, 1),
            torch.zeros((2, timing.sample_at_frame(34, RATE)), dtype=torch.float32),
        )

        # stacks.current rejects the legacy cache entry.
        self.assertIsNone(stacks.current(self.folder, tl, 1, seg2, manifest=manifest))

        # stacks.substitute rebuilds it automatically with preserved seam metadata.
        view, _ = stacks.substitute(self.folder, tl, manifest, 2, 16)
        rebuilt = view["segments"][1]
        self.assertEqual(rebuilt["context_frames"], 22)
        self.assertEqual(rebuilt["frames"], 22 + 34)
        self.assertTrue(store.has_overlap_video(self.folder, rebuilt))
        self.assertEqual(rebuilt["sources"], stacks.sources(self.folder, tl, 1, seg2, manifest=manifest))
        # Subsequent stacks.current hits the rebuilt cache.
        self.assertIsNotNone(stacks.current(self.folder, tl, 1, seg2, manifest=manifest))

    def test_frame0_audio_replacement_and_mute_clear_incoming_audio_metadata(self):
        # 1. Frame-0 ai_audio_only patch replaces incoming audio while keeping video intact:
        #    video.overlap, context_frames, and carried_from stay preserved, while carried_audio/audio_pin are omitted.
        tl, manifest, seg1, seg2 = self._two_clip_continuing_setup()
        ctx_f = 22
        played_f = 34
        p_wave = torch.cat([
            torch.full((2, timing.sample_at_frame(ctx_f, RATE)), -0.3, dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(played_f, RATE)), -0.7, dtype=torch.float32),
        ], dim=1)
        v_lat, a_lat = _make_latents(ctx_f + played_f)
        p_ai_entry = {
            "patch": "p_ai0",
            "box": "b",
            "stem": "patch@p_ai0",
            "frames": ctx_f + played_f,
            "context_frames": ctx_f,
            "base_take": seg2["created"],
            "video": None,
            "audio_sample_rate": RATE,
            "created": "2026-12-01T10:07:00",
            "timeline": {"patch": "p_ai0", "box": "b", "base_take": seg2["created"]},
        }
        store.save_segment(self.folder, p_ai_entry, v_lat, a_lat, p_wave)
        manifest["patches"] = [p_ai_entry]
        tl_ai0 = rules.parse(json.dumps(document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", played_f, "Second.", cut=False, exact=True, patches=[
                    {"id": "p_ai0", "kind": "audio_patch", "in_frame": 0, "out_frame": 12, "audio_mode": "ai_audio_only"},
                ]),
            ],
            requires=["clip-edits-1"],
        )))
        view_ai0, _ = stacks.substitute(self.folder, tl_ai0, manifest, 2, 16)
        st_ai0 = view_ai0["segments"][1]
        self.assertEqual(st_ai0["context_frames"], ctx_f)
        self.assertTrue(store.has_overlap_video(self.folder, st_ai0))
        self.assertEqual(st_ai0.get("carried_from"), seg1["created"])
        self.assertNotIn("carried_audio", st_ai0)
        self.assertNotIn("audio_pin", st_ai0)

        # 2. Frame-0 mute patch also clears carried_audio/audio_pin while keeping video.overlap and carried_from.
        tl_mute0 = rules.parse(json.dumps(document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", played_f, "Second.", cut=False, exact=True, patches=[
                    {"id": "p_mute0", "kind": "audio_patch", "in_frame": 0, "out_frame": 12, "audio_mode": "mute"},
                ]),
            ],
            requires=["clip-edits-1"],
        )))
        view_mute0, _ = stacks.substitute(self.folder, tl_mute0, manifest, 2, 16)
        st_mute0 = view_mute0["segments"][1]
        self.assertEqual(st_mute0["context_frames"], ctx_f)
        self.assertTrue(store.has_overlap_video(self.folder, st_mute0))
        self.assertEqual(st_mute0.get("carried_from"), seg1["created"])
        self.assertNotIn("carried_audio", st_mute0)
        self.assertNotIn("audio_pin", st_mute0)

        # 3. Direct parity check for _incoming_audio_intact across regenerate / ai_audio_only / mute / non-frame-0.
        regen_f0 = [({"id": "p_r0", "kind": "ai_chunk", "in_frame": 0, "out_frame": 12, "audio_mode": "regenerate"}, None, None)]
        regen_f4 = [({"id": "p_r4", "kind": "ai_chunk", "in_frame": 4, "out_frame": 12, "audio_mode": "regenerate"}, None, None)]
        self.assertFalse(stacks._incoming_audio_intact("b", True, None, regen_f0))
        self.assertTrue(stacks._incoming_audio_intact("b", True, None, regen_f4))

    def test_stack_overlap_meta_normalizes_posix_separators(self):
        _, _, _, seg2 = self._two_clip_continuing_setup()
        take_dir = os.path.join(self.folder, "takes", "2026-12-01")
        os.makedirs(take_dir, exist_ok=True)
        shutil.copy2(
            os.path.join(self.folder, "seg_0002_overlap.mp4"),
            os.path.join(take_dir, "seg_0002_overlap.mp4"),
        )
        with mock.patch("os.path.relpath", return_value=r"takes\2026-12-01\seg_0002_overlap.mp4"):
            meta = stacks._stack_overlap_meta(self.folder, take_dir, seg2)
        self.assertIsNotNone(meta)
        self.assertEqual(meta["file"], "takes/2026-12-01/seg_0002_overlap.mp4")
        self.assertNotIn("\\", meta["file"])

    def test_audio_source_take_non_carried_override_omits_audio_continuity_and_avoids_silence_dip(self):
        t1 = "2026-12-01T12:00:00"
        t2 = "2026-12-01T12:01:00"
        t_alt = "2026-12-01T12:02:00"
        f1, f2, ctx = 56, 34, 22

        w1 = torch.full((2, timing.sample_at_frame(f1, RATE)), 0.5, dtype=torch.float32)
        seg1 = _write_segment(
            self.folder, "seg_0001", coded(f1, 0, SIZE), w1,
            created=t1, index=1, box_id="a", context_frames=0, played=f1,
        )
        w2 = torch.cat([
            torch.full((2, timing.sample_at_frame(ctx, RATE)), 0.5, dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(f2, RATE)), 0.2, dtype=torch.float32),
        ], dim=1)
        seg2 = _write_segment(
            self.folder, "seg_0002", coded(f2, 1, SIZE), w2,
            created=t2, index=2, box_id="b", context_frames=ctx, played=f2,
            carried_audio=True, carried_from=t1, audio_pin={"start_tick": 1, "ticks": 4}, with_overlap=True,
        )
        w_alt = torch.full((2, timing.sample_at_frame(f2, RATE)), 0.6, dtype=torch.float32)
        alt_fresh = _write_segment(
            self.folder, "seg_0002_alt", coded(f2, 2, SIZE), w_alt,
            created=t_alt, index=99, box_id="b", context_frames=0, played=f2,
            carried_audio=False,
        )

        tl = rules.parse(json.dumps(document(
            [
                box("a", f1, "First.", cut=True, exact=True),
                box("b", f2, "Second.", cut=False, exact=True, audio_source_take=t_alt),
            ],
            requires=["clip-edits-1"],
        )))
        manifest = {"version": 1, "name": "seq_swap_fresh", "segments": [seg1, seg2, alt_fresh], "patches": [], "takes": []}
        store.write_manifest(self.folder, manifest)

        view, _ = stacks.substitute(self.folder, tl, manifest, 2, 16)
        stack_b = view["segments"][1]

        # Video continuity & overlap preserved; incoming audio continuity omitted.
        self.assertEqual(stack_b["context_frames"], ctx)
        self.assertEqual(stack_b.get("carried_from"), t1)
        self.assertTrue(store.has_overlap_video(self.folder, stack_b))
        self.assertTrue(media.continuation_seam_eligible(seg1, stack_b))
        self.assertNotIn("carried_audio", stack_b)
        self.assertNotIn("audio_pin", stack_b)
        self.assertNotIn("audio_carried_from", stack_b)

        # Split outgoing lineage: video points to seg2, audio points to alt_fresh with -ctx offset.
        self.assertEqual(stack_b.get("base_created"), t2)
        self.assertEqual(stack_b.get("base_frames"), seg2["frames"])
        self.assertEqual(stack_b.get("audio_base_created"), t_alt)
        self.assertEqual(stack_b.get("audio_base_frames"), alt_fresh["frames"])
        self.assertEqual(stack_b.get("audio_base_offset_frames"), -ctx)

        # Isolate the legacy micro-declick: these constant signals are DC markers, not room tone.
        items = [
            (seg1, 0, f1, f1, store.load_waveform(self.folder, seg1), RATE, False),
            (stack_b, 0, f2, f2, store.load_waveform(self.folder, stack_b), RATE, False),
        ]
        join1 = timing.sample_at_frame(f1, RATE)
        with mock.patch.object(media, "_declick_cut", wraps=media._declick_cut) as spy_declick:
            assembled, out_sr = media.assemble_entry_audio(items, room_tone_matching=False)
        self.assertEqual(out_sr, RATE)
        declick_starts = [call.args[1] for call in spy_declick.call_args_list]
        self.assertIn(join1, declick_starts)
        # 30ms before the join (inside what would have been the 60ms crossfade into silence) must remain 0.5.
        probe_before = join1 - round(0.030 * RATE)
        probe_after = join1 + round(0.020 * RATE)
        self.assertAlmostEqual(float(assembled[0, probe_before]), 0.5, places=4)
        self.assertAlmostEqual(float(assembled[0, probe_after]), 0.6, places=4)

    def test_audio_source_take_carried_override_stamps_override_pin_and_aligns_40hz(self):
        t1 = "2026-12-01T13:00:00"
        t2 = "2026-12-01T13:01:00"
        t_alt = "2026-12-01T13:02:00"
        t_other_prev = "2026-12-01T12:55:00"
        f1, f2, ctx = 56, 34, 22
        override_pin = {"start_tick": 3, "ticks": 8}

        w1 = torch.full((2, timing.sample_at_frame(f1, RATE)), 0.3, dtype=torch.float32)
        seg1 = _write_segment(
            self.folder, "seg_0001", coded(f1, 0, SIZE), w1,
            created=t1, index=1, box_id="a", context_frames=0, played=f1,
        )
        w2 = torch.cat([
            torch.full((2, timing.sample_at_frame(ctx, RATE)), 0.3, dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(f2, RATE)), 0.2, dtype=torch.float32),
        ], dim=1)
        seg2 = _write_segment(
            self.folder, "seg_0002", coded(f2, 1, SIZE), w2,
            created=t2, index=2, box_id="b", context_frames=ctx, played=f2,
            carried_audio=True, carried_from=t1, audio_pin={"start_tick": 1, "ticks": 4}, with_overlap=True,
        )
        w_alt = torch.cat([
            torch.full((2, timing.sample_at_frame(ctx, RATE)), 0.3, dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(f2, RATE)), 0.7, dtype=torch.float32),
        ], dim=1)
        alt_carried = _write_segment(
            self.folder, "seg_0002_alt_carried", coded(f2, 2, SIZE), w_alt,
            created=t_alt, index=99, box_id="b", context_frames=ctx, played=f2,
            carried_audio=True, carried_from=t1, audio_pin=override_pin,
        )

        tl = rules.parse(json.dumps(document(
            [
                box("a", f1, "First.", cut=True, exact=True),
                box("b", f2, "Second.", cut=False, exact=True, audio_source_take=t_alt),
            ],
            requires=["clip-edits-1"],
        )))
        manifest = {"version": 1, "name": "seq_swap_carried", "segments": [seg1, seg2, alt_carried], "patches": [], "takes": []}
        store.write_manifest(self.folder, manifest)

        view, _ = stacks.substitute(self.folder, tl, manifest, 2, 16)
        stack_b = view["segments"][1]

        self.assertTrue(stack_b.get("carried_audio"))
        self.assertEqual(stack_b.get("audio_pin"), override_pin)
        self.assertEqual(stack_b.get("audio_carried_from"), t1)
        self.assertEqual(stack_b.get("carried_from"), t1)

        # 40 Hz alignment uses the override take's audio_pin (distinct from seg2's pin).
        end1 = timing.sample_at_frame(f1, RATE)
        expected_local = media.carried_local_sample(seg1, end1, alt_carried, 0, RATE)
        stack_local = media.carried_local_sample(seg1, end1, stack_b, 0, RATE)
        self.assertIsNotNone(expected_local)
        self.assertEqual(stack_local, expected_local)

        # When the carried audio override came from a different predecessor, audio alignment is rejected while video stays eligible.
        alt_other = dict(alt_carried, created="2026-12-01T13:03:00", carried_from=t_other_prev)
        out_other = {"video": {"file": "stack@b.mp4", "fps": 24, "color_space": "sRGB", "codec": "H.264"}}
        stacks._apply_continuity_metadata(
            out_other,
            self.folder,
            self.folder,
            seg2,
            visible=f2,
            trim_in=0,
            out_ctx=ctx,
            incoming_audio_intact=True,
            video_tail_intact=True,
            audio_tail_intact=True,
            audio_entry=alt_other,
        )
        self.assertEqual(out_other.get("carried_from"), t1)
        self.assertEqual(out_other.get("audio_carried_from"), t_other_prev)
        self.assertTrue(media.continuation_seam_eligible(seg1, out_other))
        self.assertIsNone(media.carried_local_sample(seg1, end1, out_other, 0, RATE))

    def test_outgoing_seam_after_audio_swapped_stack_keeps_video_overlap_and_gates_audio_lineage(self):
        t1, t2, t3 = "2026-12-01T14:00:00", "2026-12-01T14:01:00", "2026-12-01T14:02:00"
        t_alt = "2026-12-01T14:03:00"
        f1, f2, f3, ctx = 56, 34, 34, 22

        seg1 = _write_segment(
            self.folder, "seg_0001", coded(f1, 0, SIZE),
            torch.full((2, timing.sample_at_frame(f1, RATE)), 0.3, dtype=torch.float32),
            created=t1, index=1, box_id="a", context_frames=0, played=f1,
        )
        seg2 = _write_segment(
            self.folder, "seg_0002", coded(f2, 1, SIZE),
            torch.full((2, timing.sample_at_frame(ctx + f2, RATE)), 0.4, dtype=torch.float32),
            created=t2, index=2, box_id="b", context_frames=ctx, played=f2,
            carried_audio=True, carried_from=t1, with_overlap=True,
        )
        alt_fresh = _write_segment(
            self.folder, "seg_0002_alt", coded(f2, 2, SIZE),
            torch.full((2, timing.sample_at_frame(f2, RATE)), 0.6, dtype=torch.float32),
            created=t_alt, index=99, box_id="b", context_frames=0, played=f2,
            carried_audio=False,
        )
        seg3 = _write_segment(
            self.folder, "seg_0003", coded(f3, 0, SIZE),
            torch.full((2, timing.sample_at_frame(ctx + f3, RATE)), 0.5, dtype=torch.float32),
            created=t3, index=3, box_id="c", context_frames=ctx, played=f3,
            carried_audio=True, carried_from=t2, with_overlap=True,
        )

        tl = rules.parse(json.dumps(document(
            [
                box("a", f1, "One.", cut=True, exact=True),
                box("b", f2, "Two.", cut=False, exact=True, audio_source_take=t_alt),
                box("c", f3, "Three.", cut=False, exact=True),
            ],
            requires=["clip-edits-1"],
        )))
        manifest = {"version": 1, "name": "seq_out_mismatch", "segments": [seg1, seg2, seg3, alt_fresh], "patches": [], "takes": []}
        store.write_manifest(self.folder, manifest)

        view, _ = stacks.substitute(self.folder, tl, manifest, 3, 16)
        stack2 = view["segments"][1]

        # Clip 3 video overlap remains eligible (video tail untouched), but 40 Hz audio alignment is disabled (audio lineage differs).
        self.assertTrue(media.continuation_seam_eligible(stack2, seg3))
        end2 = timing.sample_at_frame(ctx + f2, RATE)
        self.assertIsNone(media.carried_local_sample(stack2, end2, seg3, 0, RATE))

        # If Clip 3b carried audio from alt_fresh, 40 Hz alignment succeeds using negative audio_base_offset_frames (-22).
        seg3_matching_audio = dict(seg3, audio_carried_from=t_alt)
        aligned_via_stack = media.carried_local_sample(stack2, end2, seg3_matching_audio, 0, RATE)
        aligned_native = media.carried_local_sample(alt_fresh, timing.sample_at_frame(f2, RATE), seg3_matching_audio, 0, RATE)
        self.assertIsNotNone(aligned_via_stack)
        self.assertAlmostEqual(aligned_via_stack, aligned_native, delta=1)

        # An audio-only patch touching the tail preserves video overlap lineage (base_created) while disabling 40 Hz audio alignment.
        tail_mute = {"id": "p_tail_mute", "kind": "audio_patch", "in_frame": 20, "out_frame": f2, "audio_mode": "mute"}
        tl_tail_audio = rules.parse(json.dumps(document(
            [
                box("a", f1, "One.", cut=True, exact=True),
                box("b", f2, "Two.", cut=False, exact=True, patches=[tail_mute]),
                box("c", f3, "Three.", cut=False, exact=True),
            ],
            requires=["clip-edits-1"],
        )))
        view_tail_audio, _ = stacks.substitute(self.folder, tl_tail_audio, manifest, 3, 16)
        stack2_tail_audio = view_tail_audio["segments"][1]
        self.assertEqual(stack2_tail_audio.get("base_created"), t2)
        self.assertNotIn("audio_base_created", stack2_tail_audio)
        self.assertTrue(media.continuation_seam_eligible(stack2_tail_audio, seg3))
        self.assertIsNone(media.carried_local_sample(stack2_tail_audio, end2, seg3, 0, RATE))

        # Legacy stack predecessor without split audio lineage fields still falls back to base_created / base_frames.
        legacy_stack = {
            "stack": "b",
            "frames": ctx + f2,
            "context_frames": ctx,
            "base_created": t2,
            "base_frames": seg2["frames"],
        }
        self.assertEqual(
            media.carried_local_sample(legacy_stack, end2, seg3, 0, RATE),
            media.carried_local_sample(seg2, end2, seg3, 0, RATE),
        )

    def test_zero_prefix_crossfade_suppressed_when_carried_audio_falsy_and_jl_cuts_preserved(self):
        f1, f2, f3, ctx, head3 = 30, 30, 30, 22, 4
        w1 = torch.full((2, timing.sample_at_frame(f1, RATE)), 0.8, dtype=torch.float32)
        # Zero-filled prefix followed by 0.8 played audio, with carried_audio=False.
        w2 = torch.cat([
            torch.zeros((2, timing.sample_at_frame(ctx, RATE)), dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(f2, RATE)), 0.8, dtype=torch.float32),
        ], dim=1)
        w3 = torch.full((2, timing.sample_at_frame(head3 + f3, RATE)), 0.4, dtype=torch.float32)

        e1 = {"context_frames": 0, "frames": f1, "played": f1, "created": "t1"}
        e2 = {"context_frames": ctx, "frames": ctx + f2, "played": f2, "created": "t2", "carried_audio": False}
        e3 = {"context_frames": 0, "frames": head3 + f3, "played": head3 + f3, "created": "t3"}

        # 1. Legacy micro-declick (no room tone or cut_audio): no 60ms pre-roll crossfade into zeros.
        join1 = timing.sample_at_frame(f1, RATE)
        with mock.patch.object(media, "_declick_cut", wraps=media._declick_cut) as spy_declick:
            out_std, _ = media.assemble_entry_audio([
                (e1, 0, f1, f1, w1, RATE, False),
                (e2, 0, f2, f2, w2, RATE, False),
            ], room_tone_matching=False)
        self.assertIn(join1, [c.args[1] for c in spy_declick.call_args_list])
        self.assertAlmostEqual(float(out_std[0, join1 - round(0.030 * RATE)]), 0.8, places=4)
        self.assertAlmostEqual(float(out_std[0, join1 + round(0.020 * RATE)]), 0.8, places=4)

        # 2. Mixed timeline with an explicit J/L cut on boundary 2->3: boundary 1->2 still avoids silence dip,
        #    while boundary 2->3 preserves its J/L cut crossfade using e3's real head handle.
        cut_audio = [None, None, {"offset_frames": -2, "crossfade_frames": 4}]
        out_jl, _ = media.assemble_entry_audio(
            [
                (e1, 0, f1, f1, w1, RATE, False),
                (e2, 0, f2, f2, w2, RATE, False),
                (e3, head3, f3, head3 + f3, w3, RATE, True),
            ],
            cut_audio=cut_audio,
        )
        self.assertAlmostEqual(float(out_jl[0, join1 - round(0.030 * RATE)]), 0.8, places=4)
        self.assertAlmostEqual(float(out_jl[0, join1 + round(0.020 * RATE)]), 0.8, places=4)
        # J-cut shifted boundary 2->3 earlier by 2 frames; at the original cut position, w3 (0.4) dominates.
        join2_orig = timing.sample_at_frame(f1 + f2, RATE)
        self.assertLess(float(out_jl[0, join2_orig]), 0.5)

        # 3. J/L cut_audio directly on a (context_frames > 0, carried_audio=False) boundary with first == 0:
        #    curr_head_handle and avail_l are clamped to head_floor so J-cut/crossfade NEVER dips into the zero prefix.
        out_jl_non_carried, _ = media.assemble_entry_audio(
            [
                (e1, 0, f1, f1, w1, RATE, False),
                (e2, 0, f2, f2, w2, RATE, False),
            ],
            cut_audio=[None, {"offset_frames": -2, "crossfade_frames": 4}],
        )
        # Neither pre-join nor post-join should dip toward 0.0 (both w1 and w2 played are 0.8).
        self.assertGreater(float(out_jl_non_carried[0, join1 - round(0.030 * RATE)]), 0.78)
        self.assertGreater(float(out_jl_non_carried[0, join1 - 10]), 0.78)
        self.assertGreater(float(out_jl_non_carried[0, join1 + 10]), 0.78)
        self.assertGreater(float(out_jl_non_carried[0, join1 + round(0.020 * RATE)]), 0.78)

        # 4. Cutaway / edit-bridge with context_frames > 0, carried_audio=False, and first > 0:
        #    Real played samples in [context .. context + first) ARE usable for standard pre-roll and J-cut handles,
        #    while [0 .. context) zero prefix remains off-limits.
        first2 = 4
        ctx_s2 = timing.sample_at_frame(ctx, RATE)
        first_end_s2 = timing.sample_at_frame(ctx + first2, RATE)
        total_s2 = timing.sample_at_frame(ctx + f2, RATE)
        w2_cutaway = torch.cat([
            torch.zeros((2, ctx_s2), dtype=torch.float32),
            torch.full((2, first_end_s2 - ctx_s2), 0.2, dtype=torch.float32),
            torch.full((2, total_s2 - first_end_s2), 0.6, dtype=torch.float32),
        ], dim=1)
        out_cutaway_std, _ = media.assemble_entry_audio([
            (e1, 0, f1, f1, w1, RATE, False),
            (e2, first2, f2 - first2, f2, w2_cutaway, RATE, False),
        ])
        # Standard 60ms pre-roll blends w1 (0.8) with real played pre-roll w2_cutaway[ctx..ctx+first2] (0.2) -> ~0.5 at midpoint.
        fade_samples = round(media.CROSSFADE_SECONDS * RATE)
        self.assertAlmostEqual(float(out_cutaway_std[0, join1 - fade_samples // 2]), 0.5, delta=0.03)

        # J-cut requesting -6 frames is clamped to real head handle (first2 = 4 frames) and never dips into 0.0 zeros.
        out_cutaway_jl, _ = media.assemble_entry_audio(
            [
                (e1, 0, f1, f1, w1, RATE, False),
                (e2, first2, f2 - first2, f2, w2_cutaway, RATE, False),
            ],
            cut_audio=[None, {"offset_frames": -6, "crossfade_frames": 2}],
        )
        # At 2 frames before join1 (inside the 4-frame real J-cut shift), real w2_cutaway handle (0.2) is heard;
        # no sample across the cut window drops below 0.19 (zeros are never touched).
        self.assertAlmostEqual(float(out_cutaway_jl[0, join1 - timing.sample_at_frame(2, RATE)]), 0.2, delta=0.03)
        self.assertGreaterEqual(float(out_cutaway_jl[:, :join1 + timing.sample_at_frame(4, RATE)].min()), 0.19)

    def test_stack_format_version_3_invalidates_v2_cached_stack(self):
        self.assertGreaterEqual(stacks.STACK_FORMAT_VERSION, 3)
        duck_patch = {"id": "p_duck", "kind": "audio_patch", "in_frame": 4, "out_frame": 20, "audio_mode": "duck", "gain_db": -6.0}
        tl, manifest, _, seg2 = self._two_clip_continuing_setup(clip2_patches=[duck_patch])
        cur_digest = stacks.sources(self.folder, tl, 1, seg2, manifest=manifest)
        self.assertIsNotNone(cur_digest)
        with mock.patch.object(stacks, "STACK_FORMAT_VERSION", 2):
            v2_digest = stacks.sources(self.folder, tl, 1, seg2, manifest=manifest)
        self.assertNotEqual(v2_digest, cur_digest)

    def test_stack_format_version_4_and_exit_mode_invalidate_cached_stack(self):
        self.assertGreaterEqual(stacks.STACK_FORMAT_VERSION, 4)
        tl_keep, manifest_keep, _, seg2, _ = self._three_clip_fast_patch_setup(
            {"kind": "ai_chunk", "in_frame": 17, "out_frame": 34, "exit_mode": "keep_ending", "audio_mode": "keep_original"},
            f2=51,
            patch_id="p_v4_keep",
        )
        v4_digest = stacks.sources(self.folder, tl_keep, 1, seg2, manifest=manifest_keep)
        self.assertIsNotNone(v4_digest)
        with mock.patch.object(stacks, "STACK_FORMAT_VERSION", 3):
            v3_digest = stacks.sources(self.folder, tl_keep, 1, seg2, manifest=manifest_keep)
        self.assertNotEqual(v3_digest, v4_digest)

        tl_cont, manifest_cont, _, seg2_c, _ = self._three_clip_fast_patch_setup(
            {"kind": "ai_chunk", "in_frame": 17, "out_frame": 34, "exit_mode": "continue_to_end", "audio_mode": "keep_original"},
            f2=51,
            patch_id="p_v4_keep",
        )
        # Reuse the exact same patch file and timestamps so only exit_mode differs in the timeline.
        manifest_cont["segments"] = manifest_keep["segments"]
        manifest_cont["patches"] = manifest_keep["patches"]
        cont_digest = stacks.sources(self.folder, tl_cont, 1, seg2, manifest=manifest_cont)
        self.assertIsNotNone(cont_digest)
        self.assertNotEqual(v4_digest, cont_digest)

    def test_stack_format_version_5_invalidates_v4_cached_stack(self):
        self.assertEqual(stacks.STACK_FORMAT_VERSION, 5)
        duck_patch = {"id": "p_duck", "kind": "audio_patch", "in_frame": 4, "out_frame": 20, "audio_mode": "duck", "gain_db": -6.0}
        tl, manifest, _, seg2 = self._two_clip_continuing_setup(clip2_patches=[duck_patch])
        v5_digest = stacks.sources(self.folder, tl, 1, seg2, manifest=manifest)
        self.assertIsNotNone(v5_digest)
        with mock.patch.object(stacks, "STACK_FORMAT_VERSION", 4):
            v4_digest = stacks.sources(self.folder, tl, 1, seg2, manifest=manifest)
        self.assertNotEqual(v4_digest, v5_digest)

    def test_archived_takes_mismatched_length_and_silent_audio_source_take(self):
        t1 = "2026-12-01T15:00:00"
        t2 = "2026-12-01T15:01:00"
        t_arch = "2026-12-01T15:02:00"
        t_short = "2026-12-01T15:03:00"
        t_silent = "2026-12-01T15:04:00"
        f1, f2, ctx = 56, 34, 22

        seg1 = _write_segment(
            self.folder, "seg_0001", coded(f1, 0, SIZE),
            torch.full((2, timing.sample_at_frame(f1, RATE)), 0.3, dtype=torch.float32),
            created=t1, index=1, box_id="a", context_frames=0, played=f1,
        )
        seg2 = _write_segment(
            self.folder, "seg_0002", coded(f2, 1, SIZE),
            torch.cat([
                torch.full((2, timing.sample_at_frame(ctx, RATE)), 0.3, dtype=torch.float32),
                torch.full((2, timing.sample_at_frame(f2, RATE)), 0.4, dtype=torch.float32),
            ], dim=1),
            created=t2, index=2, box_id="b", context_frames=ctx, played=f2,
            carried_audio=True, carried_from=t1, audio_pin={"start_tick": 1, "ticks": 4}, with_overlap=True,
        )
        seg3 = _write_segment(
            self.folder, "seg_0003", coded(f2, 0, SIZE),
            torch.full((2, timing.sample_at_frame(ctx + f2, RATE)), 0.5, dtype=torch.float32),
            created="2026-12-01T15:05:00", index=3, box_id="c", context_frames=ctx, played=f2,
            carried_audio=True, carried_from=t_short, with_overlap=True,
        )

        # 1. Archived take in takes/ subfolder used as audio_source_take.
        arch_rel = "takes/2026-12-01T15-02-00"
        arch_dir = os.path.join(self.folder, arch_rel)
        os.makedirs(arch_dir, exist_ok=True)
        arch_entry = _write_segment(
            arch_dir, "seg_0002", coded(f2, 2, SIZE),
            torch.cat([
                torch.full((2, timing.sample_at_frame(ctx, RATE)), 0.3, dtype=torch.float32),
                torch.full((2, timing.sample_at_frame(f2, RATE)), 0.75, dtype=torch.float32),
            ], dim=1),
            created=t_arch, index=2, box_id="b", context_frames=ctx, played=f2,
            carried_audio=True, carried_from=t1, audio_pin={"start_tick": 3, "ticks": 6},
        )
        # 2. Mismatched-length audio_source_take (20 frames vs clip's 34 frames).
        short_entry = _write_segment(
            self.folder, "seg_0002_short", coded(20, 2, SIZE),
            torch.full((2, timing.sample_at_frame(20, RATE)), 0.65, dtype=torch.float32),
            created=t_short, index=98, box_id="b", context_frames=0, played=20,
            carried_audio=False,
        )
        # 3. Silent / unloadable audio_source_take (audio_sample_rate=None, no waveform).
        silent_entry = _write_segment(
            self.folder, "seg_0002_silent", coded(f2, 2, SIZE), None,
            created=t_silent, index=99, box_id="b", context_frames=0, played=f2,
            carried_audio=False,
        )
        manifest = {
            "version": 1,
            "name": "seq_arch_misc",
            "segments": [seg1, seg2, seg3, short_entry, silent_entry],
            "patches": [],
            "takes": [{"box": "b", "archived": t_arch, "folder": arch_rel, "entry": arch_entry}],
        }
        store.write_manifest(self.folder, manifest)

        # Case 1: Archived takes/ audio_source_take resolves cleanly and stamps override pin/lineage.
        tl_arch = rules.parse(json.dumps(document(
            [
                box("a", f1, "One.", cut=True, exact=True),
                box("b", f2, "Two.", cut=False, exact=True, audio_source_take=t_arch),
            ],
            requires=["clip-edits-1"],
        )))
        view_arch, _ = stacks.substitute(self.folder, tl_arch, manifest, 2, 16)
        st_arch = view_arch["segments"][1]
        self.assertTrue(st_arch.get("carried_audio"))
        self.assertEqual(st_arch.get("audio_pin"), {"start_tick": 3, "ticks": 6})
        self.assertEqual(st_arch.get("audio_carried_from"), t1)
        self.assertEqual(st_arch.get("audio_base_created"), t_arch)
        w_arch = store.load_waveform(self.folder, st_arch)
        self.assertAlmostEqual(float(w_arch[0, timing.sample_at_frame(ctx + 10, RATE)]), 0.75, places=4)

        # Case 2: Mismatched-length audio_source_take -> audio_tail_intact=False, no audio_base_frames, carried_local_sample=None.
        tl_short = rules.parse(json.dumps(document(
            [
                box("a", f1, "One.", cut=True, exact=True),
                box("b", f2, "Two.", cut=False, exact=True, audio_source_take=t_short),
                box("c", f2, "Three.", cut=False, exact=True),
            ],
            requires=["clip-edits-1"],
        )))
        view_short, _ = stacks.substitute(self.folder, tl_short, manifest, 3, 16)
        st_short = view_short["segments"][1]
        self.assertEqual(st_short.get("base_created"), t2)
        self.assertNotIn("audio_base_created", st_short)
        self.assertNotIn("audio_base_frames", st_short)
        self.assertIs(st_short.get("audio_tail_intact"), False)
        self.assertIsNone(media.carried_local_sample(st_short, timing.sample_at_frame(ctx + f2, RATE), seg3, 0, RATE))

        # Case 3: Silent/unloadable audio_override falls back to main_entry for both waveform AND continuity metadata.
        tl_silent = rules.parse(json.dumps(document(
            [
                box("a", f1, "One.", cut=True, exact=True),
                box("b", f2, "Two.", cut=False, exact=True, audio_source_take=t_silent),
            ],
            requires=["clip-edits-1"],
        )))
        view_silent, _ = stacks.substitute(self.folder, tl_silent, manifest, 2, 16)
        st_silent = view_silent["segments"][1]
        self.assertTrue(st_silent.get("carried_audio"))
        self.assertEqual(st_silent.get("audio_pin"), {"start_tick": 1, "ticks": 4})
        self.assertEqual(st_silent.get("audio_base_created"), t2)
        w_silent = store.load_waveform(self.folder, st_silent)
        self.assertAlmostEqual(float(w_silent[0, timing.sample_at_frame(ctx + 10, RATE)]), 0.4, places=4)

    def test_sound_passes_base_context_frames_for_legacy_audio_window(self):
        ctx, played = 22, 34
        tl, manifest, seg1, seg2 = self._two_clip_continuing_setup(clip2_played=played, ctx=ctx)
        # Legacy audio_window without context_frames key: output_start_l == main_ctx means origin == 0.
        seg2_legacy = copy.deepcopy(seg2)
        seg2_legacy["audio_window"] = {"is_full_clip": False, "output_start_l": ctx}
        sound = stacks._sound(
            self.folder,
            "b",
            None,
            {"b": seg2_legacy},
            played,
            entry_dirs={"b": self.folder},
            keep_context=True,
        )
        self.assertIsNotNone(sound)
        wave, sr = sound
        ctx_s = timing.sample_at_frame(ctx, sr)
        played_s = timing.sample_at_frame(played, sr)
        self.assertEqual(wave.shape[1], ctx_s + played_s)
        # Carried prefix [0:ctx_s] is preserved (0.25) and played audio [ctx_s:] starts immediately at 0.60 (not shifted right).
        self.assertTrue(torch.allclose(wave[:, :ctx_s], torch.full((2, ctx_s), 0.25)))
        self.assertTrue(torch.allclose(wave[:, ctx_s:], torch.full((2, played_s), 0.60)))

    def test_flatten_instant_cpu_persists_distinct_audio_carried_from(self):
        t1 = "2026-12-01T16:00:00"
        t_other_prev = "2026-12-01T15:55:00"
        t2 = "2026-12-01T16:01:00"
        t_alt = "2026-12-01T16:02:00"
        ctx, f1, f2 = 22, 56, 34

        seg1 = _write_segment(
            self.folder, "seg_0001", coded(f1, 0, SIZE),
            torch.full((2, timing.sample_at_frame(f1, RATE)), 0.3, dtype=torch.float32),
            created=t1, index=1, box_id="a", context_frames=0, played=f1,
        )
        seg2 = _write_segment(
            self.folder, "seg_0002", coded(f2, 1, SIZE),
            torch.cat([
                torch.full((2, timing.sample_at_frame(ctx, RATE)), 0.3, dtype=torch.float32),
                torch.full((2, timing.sample_at_frame(f2, RATE)), 0.5, dtype=torch.float32),
            ], dim=1),
            created=t2, index=2, box_id="b", context_frames=ctx, played=f2,
            carried_audio=True, carried_from=t1, audio_pin={"start_tick": 1, "ticks": 4}, with_overlap=True,
        )
        # 1. Archived take in takes/ subfolder used as audio_source_take for CPU flatten.
        alt_rel = "takes/2026-12-01T16-02-00"
        alt_dir = os.path.join(self.folder, alt_rel)
        os.makedirs(alt_dir, exist_ok=True)
        alt_carried = _write_segment(
            alt_dir, "seg_0002", coded(f2, 2, SIZE),
            torch.cat([
                torch.full((2, timing.sample_at_frame(ctx, RATE)), 0.2, dtype=torch.float32),
                torch.full((2, timing.sample_at_frame(f2, RATE)), 0.7, dtype=torch.float32),
            ], dim=1),
            created=t_alt, index=2, box_id="b", context_frames=ctx, played=f2,
            carried_audio=True, carried_from=t_other_prev, audio_pin={"start_tick": 3, "ticks": 8},
        )
        tl = rules.parse(json.dumps(document(
            [
                box("a", f1, "One.", cut=True, exact=True),
                box("b", f2, "Two.", cut=False, exact=True, audio_source_take=t_alt),
            ],
            requires=["clip-edits-1"],
        )))
        manifest = {
            "version": 1,
            "name": "seq_flat_cf",
            "segments": [seg1, seg2],
            "patches": [],
            "takes": [{"box": "b", "archived": t_alt, "folder": alt_rel, "entry": alt_carried}],
        }
        store.write_manifest(self.folder, manifest)

        # Direct resolve_flatten_continuity check (shared by CPU and GPU flatten).
        cont = flatten.resolve_flatten_continuity(self.folder, seg2, alt_carried, 0, [])
        self.assertTrue(cont.incoming_video_intact)
        self.assertTrue(cont.incoming_audio_intact)
        self.assertEqual(cont.carried_from, t1)
        self.assertEqual(cont.audio_carried_from, t_other_prev)
        self.assertEqual(cont.audio_pin, {"start_tick": 3, "ticks": 8})

        res = flatten.flatten_instant_cpu(self.folder, tl, manifest, 1, crf=16)
        self.assertTrue(res["ok"])
        flat_entry = res["entry"]
        self.assertEqual(flat_entry.get("carried_from"), t1)
        self.assertTrue(flat_entry.get("carried_audio"))
        self.assertEqual(flat_entry.get("audio_carried_from"), t_other_prev)
        self.assertEqual(flat_entry.get("audio_pin"), {"start_tick": 3, "ticks": 8})
        # Video overlap still eligible against seg1, while 40 Hz audio alignment rejects mismatching predecessor.
        self.assertTrue(media.continuation_seam_eligible(seg1, flat_entry))
        self.assertIsNone(media.carried_local_sample(seg1, timing.sample_at_frame(f1, RATE), flat_entry, 0, RATE))

    def _three_clip_fast_patch_setup(
        self,
        patch_spec,
        *,
        f2=34,
        trim_in=0,
        trim_out=None,
        patch_id="p_fast",
        include_patch_window=True,
    ):
        t1 = "2026-12-01T17:00:00"
        t2 = "2026-12-01T17:01:00"
        t3 = "2026-12-01T17:02:00"
        f1, f3, ctx = 56, 34, 22
        pin2 = {"start_tick": 2, "ticks": 8}
        pin3 = {"start_tick": 1, "ticks": 4}

        w1 = torch.full((2, timing.sample_at_frame(f1, RATE)), 0.25, dtype=torch.float32)
        seg1 = _write_segment(
            self.folder, "seg_0001", coded(f1, 0, SIZE), w1,
            created=t1, index=1, box_id="a", context_frames=0, played=f1,
        )
        w2 = torch.cat([
            torch.full((2, timing.sample_at_frame(ctx, RATE)), 0.25, dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(f2, RATE)), 0.60, dtype=torch.float32),
        ], dim=1)
        seg2 = _write_segment(
            self.folder, "seg_0002", coded(f2, 1, SIZE), w2,
            created=t2, index=2, box_id="b", context_frames=ctx, played=f2,
            carried_audio=True, carried_from=t1, audio_pin=pin2, with_overlap=True,
        )
        w3 = torch.cat([
            torch.full((2, timing.sample_at_frame(ctx, RATE)), 0.60, dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(f3, RATE)), 0.45, dtype=torch.float32),
        ], dim=1)
        seg3 = _write_segment(
            self.folder, "seg_0003", coded(f3, 2, SIZE), w3,
            created=t3, index=3, box_id="c", context_frames=ctx, played=f3,
            carried_audio=True, carried_from=t2, audio_pin=pin3, with_overlap=True,
        )
        p_entry = _write_segment(
            self.folder, f"patch@{patch_id}", coded(f2, 2, SIZE),
            torch.full((2, timing.sample_at_frame(f2, RATE)), 0.15, dtype=torch.float32),
            created="2026-12-01T17:05:00", index=1, box_id="b", context_frames=0, played=f2,
        )
        p_entry["patch"] = patch_id
        p_entry["base_take"] = t2
        if include_patch_window:
            win = patches.compute_window(
                f2,
                ctx,
                int(patch_spec["in_frame"]),
                int(patch_spec["out_frame"]),
                patch_spec.get("exit_mode") or "keep_ending",
            )
            p_entry["patch_window"] = asdict(win)

        b2_kwargs = {"cut": False, "exact": True, "patches": [dict(patch_spec, id=patch_id)]}
        if trim_in:
            b2_kwargs["trim_in"] = trim_in
        if trim_out is not None:
            b2_kwargs["trim_out"] = trim_out
        tl = rules.parse(json.dumps(document(
            [
                box("a", f1, "One.", cut=True, exact=True),
                box("b", f2, "Two.", **b2_kwargs),
                box("c", f3, "Three.", cut=False, exact=True),
            ],
            requires=["clip-edits-1"],
        )))
        manifest = {
            "version": 1,
            "name": "seq_fast_seams",
            "segments": [seg1, seg2, seg3],
            "patches": [p_entry],
            "takes": [],
        }
        store.write_manifest(self.folder, manifest)
        return tl, manifest, seg1, seg2, seg3

    def test_single_pass_interior_ai_patch_preserves_continuity_and_stream_copy(self):
        ctx, f1, f2 = 22, 56, 51
        for kind in ("ai_chunk", "keyframe_chunk"):
            with self.subTest(kind=kind):
                patch_id = f"p_int_{kind}"
                tl, manifest, seg1, seg2, seg3 = self._three_clip_fast_patch_setup(
                    {"kind": kind, "in_frame": 17, "out_frame": 34, "audio_mode": "keep_original"},
                    f2=f2,
                    patch_id=patch_id,
                )
                active = stacks._active_patches(self.folder, tl, manifest, 1, seg2)
                self.assertIsNotNone(stacks._single_pass_patch(tl, 1, None, active, f2))

                with mock.patch.object(
                    media, "stream_copy_video_with_audio", wraps=media.stream_copy_video_with_audio
                ) as spy_copy:
                    view, _ = stacks.substitute(self.folder, tl, manifest, 3, 16)
                self.assertEqual(spy_copy.call_count, 1)
                self.assertTrue(spy_copy.call_args[0][0].endswith(f"patch@{patch_id}.mp4"))

                stack_b = view["segments"][1]
                self.assertEqual(stack_b["stack"], "b")
                self.assertEqual(stack_b["context_frames"], ctx)
                self.assertEqual(stack_b["frames"], ctx + f2)
                self.assertEqual(stack_b["played"], f2)
                self.assertEqual(stack_b.get("carried_from"), seg1["created"])
                self.assertTrue(stack_b.get("carried_audio"))
                self.assertEqual(stack_b.get("audio_pin"), {"start_tick": 2, "ticks": 8})
                self.assertEqual(stack_b["video"]["overlap"]["file"], "seg_0002_overlap.mp4")
                self.assertTrue(store.has_overlap_video(self.folder, stack_b))
                self.assertEqual(stack_b.get("base_created"), seg2["created"])
                self.assertEqual(stack_b.get("base_frames"), seg2["frames"])

                # Saved safetensors waveform retains the carried prefix; muxed MP4 audio starts at played frame 0.
                w_stack = store.load_waveform(self.folder, stack_b)
                ctx_s = timing.sample_at_frame(ctx, RATE)
                played_s = timing.sample_at_frame(f2, RATE)
                self.assertEqual(w_stack.shape[1], ctx_s + played_s)
                self.assertTrue(torch.allclose(w_stack[:, :ctx_s], torch.full((2, ctx_s), 0.25)))
                self.assertTrue(torch.allclose(w_stack[:, ctx_s:], torch.full((2, played_s), 0.60)))

                mp4_samples, mp4_sr = _decode_mp4_audio_samples(os.path.join(self.folder, stack_b["video"]["file"]))
                expected_mp4 = round(played_s * mp4_sr / RATE)
                self.assertAlmostEqual(mp4_samples, expected_mp4, delta=2500)
                self.assertLess(mp4_samples, round((ctx_s + played_s) * mp4_sr / RATE) - 10000)

                # Both incoming (seg1 -> stack_b) and outgoing (stack_b -> seg3) seams stay eligible & 40 Hz aligned.
                end1 = timing.sample_at_frame(f1, RATE)
                end2 = timing.sample_at_frame(ctx + f2, RATE)
                self.assertTrue(media.continuation_seam_eligible(seg1, stack_b))
                self.assertEqual(
                    media.carried_local_sample(seg1, end1, stack_b, 0, RATE),
                    media.carried_local_sample(seg1, end1, seg2, 0, RATE),
                )
                self.assertIsNotNone(media.carried_local_sample(seg1, end1, stack_b, 0, RATE))

                self.assertTrue(media.continuation_seam_eligible(stack_b, seg3))
                self.assertEqual(
                    media.carried_local_sample(stack_b, end2, seg3, 0, RATE),
                    media.carried_local_sample(seg2, end2, seg3, 0, RATE),
                )
                self.assertIsNotNone(media.carried_local_sample(stack_b, end2, seg3, 0, RATE))

    def test_single_pass_boundary_touching_patches_gate_only_modified_boundary(self):
        ctx, f1, f2 = 22, 56, 34
        end1 = timing.sample_at_frame(f1, RATE)
        native_end2 = timing.sample_at_frame(ctx + f2, RATE)

        # 1. Frame-0 fast-path patch disables incoming continuity while keeping outgoing tail lineage intact.
        tl_f0, manifest_f0, seg1_f0, seg2_f0, seg3_f0 = self._three_clip_fast_patch_setup(
            {"kind": "ai_chunk", "in_frame": 0, "out_frame": 12, "audio_mode": "keep_original"},
            patch_id="p_f0",
        )
        with mock.patch.object(
            media, "stream_copy_video_with_audio", wraps=media.stream_copy_video_with_audio
        ) as spy_f0:
            view_f0, _ = stacks.substitute(self.folder, tl_f0, manifest_f0, 3, 16)
        self.assertEqual(spy_f0.call_count, 1)
        st_f0 = view_f0["segments"][1]

        self.assertEqual(st_f0["context_frames"], 0)
        self.assertEqual(st_f0["frames"], f2)
        self.assertNotIn("carried_from", st_f0)
        self.assertNotIn("carried_audio", st_f0)
        self.assertNotIn("audio_pin", st_f0)
        self.assertNotIn("overlap", st_f0["video"])
        self.assertFalse(media.continuation_seam_eligible(seg1_f0, st_f0))
        self.assertIsNone(media.carried_local_sample(seg1_f0, end1, st_f0, 0, RATE))

        self.assertEqual(st_f0.get("base_created"), seg2_f0["created"])
        self.assertEqual(st_f0.get("base_frames"), seg2_f0["frames"])
        self.assertEqual(st_f0.get("base_offset_frames"), ctx)
        self.assertTrue(media.continuation_seam_eligible(st_f0, seg3_f0))
        self.assertAlmostEqual(
            media.carried_local_sample(st_f0, timing.sample_at_frame(f2, RATE), seg3_f0, 0, RATE),
            media.carried_local_sample(seg2_f0, native_end2, seg3_f0, 0, RATE),
            delta=1,
        )

        # 2. Tail-touching fast-path patch disables outgoing video tail lineage while preserving incoming continuity.
        tl_tail, manifest_tail, seg1_t, seg2_t, seg3_t = self._three_clip_fast_patch_setup(
            {"kind": "ai_chunk", "in_frame": 20, "out_frame": f2, "audio_mode": "keep_original"},
            patch_id="p_tail",
        )
        with mock.patch.object(
            media, "stream_copy_video_with_audio", wraps=media.stream_copy_video_with_audio
        ) as spy_tail:
            view_tail, _ = stacks.substitute(self.folder, tl_tail, manifest_tail, 3, 16)
        self.assertEqual(spy_tail.call_count, 1)
        st_tail = view_tail["segments"][1]

        self.assertEqual(st_tail["context_frames"], ctx)
        self.assertEqual(st_tail.get("carried_from"), seg1_t["created"])
        self.assertTrue(st_tail.get("carried_audio"))
        self.assertEqual(st_tail.get("audio_pin"), {"start_tick": 2, "ticks": 8})
        self.assertTrue(store.has_overlap_video(self.folder, st_tail))
        self.assertTrue(media.continuation_seam_eligible(seg1_t, st_tail))
        self.assertEqual(
            media.carried_local_sample(seg1_t, end1, st_tail, 0, RATE),
            media.carried_local_sample(seg1_t, end1, seg2_t, 0, RATE),
        )

        self.assertNotIn("base_created", st_tail)
        self.assertNotIn("base_frames", st_tail)
        self.assertFalse(media.continuation_seam_eligible(st_tail, seg3_t))

    def test_single_pass_snapped_boundaries_and_continue_to_end_gate_regenerated_ends(self):
        ctx, f1 = 22, 56
        end1 = timing.sample_at_frame(f1, RATE)

        for include_window in (True, False):
            suffix = "win" if include_window else "fallback"

            # 1. exit_mode="continue_to_end" with out_frame < played regenerates the clip tail.
            with self.subTest(case="continue_to_end", include_window=include_window):
                tl_c, manifest_c, seg1_c, seg2_c, seg3_c = self._three_clip_fast_patch_setup(
                    {
                        "kind": "ai_chunk",
                        "in_frame": 17,
                        "out_frame": 34,
                        "exit_mode": "continue_to_end",
                        "audio_mode": "keep_original",
                    },
                    f2=51,
                    patch_id=f"p_cte_{suffix}",
                    include_patch_window=include_window,
                )
                view_c, _ = stacks.substitute(self.folder, tl_c, manifest_c, 3, 16)
                st_c = view_c["segments"][1]
                self.assertEqual(st_c["context_frames"], ctx)
                self.assertTrue(media.continuation_seam_eligible(seg1_c, st_c))
                self.assertEqual(
                    media.carried_local_sample(seg1_c, end1, st_c, 0, RATE),
                    media.carried_local_sample(seg1_c, end1, seg2_c, 0, RATE),
                )
                self.assertNotIn("base_created", st_c)
                self.assertNotIn("base_frames", st_c)
                self.assertFalse(media.continuation_seam_eligible(st_c, seg3_c))

            # 2. Head-snapping: in_frame=4 on ctx=22 snaps edit_start_l=22 (snapped_start=0), regenerating frame 0.
            with self.subTest(case="head_snap", include_window=include_window):
                tl_h, manifest_h, seg1_h, seg2_h, seg3_h = self._three_clip_fast_patch_setup(
                    {"kind": "ai_chunk", "in_frame": 4, "out_frame": 20, "audio_mode": "keep_original"},
                    f2=34,
                    patch_id=f"p_hsnap_{suffix}",
                    include_patch_window=include_window,
                )
                view_h, _ = stacks.substitute(self.folder, tl_h, manifest_h, 3, 16)
                st_h = view_h["segments"][1]
                self.assertEqual(st_h["context_frames"], 0)
                self.assertNotIn("carried_from", st_h)
                self.assertNotIn("carried_audio", st_h)
                self.assertNotIn("audio_pin", st_h)
                self.assertNotIn("overlap", st_h["video"])
                self.assertFalse(media.continuation_seam_eligible(seg1_h, st_h))
                self.assertIsNone(media.carried_local_sample(seg1_h, end1, st_h, 0, RATE))
                # Outgoing tail (frames 29..33) remains suffix-pinned and intact.
                self.assertEqual(st_h.get("base_created"), seg2_h["created"])
                self.assertEqual(st_h.get("base_frames"), seg2_h["frames"])
                self.assertEqual(st_h.get("base_offset_frames"), ctx)
                self.assertTrue(media.continuation_seam_eligible(st_h, seg3_h))

            # 3. Tail-snapping: out_frame=30 on ctx=22, f2=34 leaves total_l - out_l = 4 < GRID_BASE, regenerating tail.
            with self.subTest(case="tail_snap", include_window=include_window):
                tl_t, manifest_t, seg1_t, seg2_t, seg3_t = self._three_clip_fast_patch_setup(
                    {"kind": "ai_chunk", "in_frame": 17, "out_frame": 30, "audio_mode": "keep_original"},
                    f2=34,
                    patch_id=f"p_tsnap_{suffix}",
                    include_patch_window=include_window,
                )
                view_t, _ = stacks.substitute(self.folder, tl_t, manifest_t, 3, 16)
                st_t = view_t["segments"][1]
                self.assertEqual(st_t["context_frames"], ctx)
                self.assertTrue(media.continuation_seam_eligible(seg1_t, st_t))
                self.assertEqual(
                    media.carried_local_sample(seg1_t, end1, st_t, 0, RATE),
                    media.carried_local_sample(seg1_t, end1, seg2_t, 0, RATE),
                )
                self.assertNotIn("base_created", st_t)
                self.assertNotIn("base_frames", st_t)
                self.assertFalse(media.continuation_seam_eligible(st_t, seg3_t))

    def test_single_pass_trimmed_fast_path_patches_respect_trim_boundaries(self):
        ctx, f1, f2 = 22, 56, 51
        end1 = timing.sample_at_frame(f1, RATE)
        native_end2 = timing.sample_at_frame(ctx + f2, RATE)

        # 1. Tail-trimmed fast-path patch: incoming continuity preserved, outgoing tail lineage disabled.
        tl_to, manifest_to, seg1_to, seg2_to, seg3_to = self._three_clip_fast_patch_setup(
            {"kind": "ai_chunk", "in_frame": 17, "out_frame": 34, "audio_mode": "keep_original"},
            f2=f2,
            trim_out=40,
            patch_id="p_trim_out",
        )
        view_to, _ = stacks.substitute(self.folder, tl_to, manifest_to, 3, 16)
        st_to = view_to["segments"][1]

        self.assertEqual(st_to["context_frames"], ctx)
        self.assertEqual(st_to["played"], 40)
        self.assertTrue(media.continuation_seam_eligible(seg1_to, st_to))
        self.assertEqual(
            media.carried_local_sample(seg1_to, end1, st_to, 0, RATE),
            media.carried_local_sample(seg1_to, end1, seg2_to, 0, RATE),
        )
        self.assertNotIn("base_created", st_to)
        self.assertNotIn("base_frames", st_to)
        self.assertFalse(media.continuation_seam_eligible(st_to, seg3_to))
        self.assertIsNone(media.carried_local_sample(st_to, timing.sample_at_frame(ctx + 40, RATE), seg3_to, 0, RATE))

        # 2. Head-trimmed fast-path patch: incoming continuity disabled, outgoing tail lineage preserved with offset.
        tl_ti, manifest_ti, seg1_ti, seg2_ti, seg3_ti = self._three_clip_fast_patch_setup(
            {"kind": "ai_chunk", "in_frame": 17, "out_frame": 34, "audio_mode": "keep_original"},
            f2=f2,
            trim_in=6,
            patch_id="p_trim_in",
        )
        view_ti, _ = stacks.substitute(self.folder, tl_ti, manifest_ti, 3, 16)
        st_ti = view_ti["segments"][1]

        self.assertEqual(st_ti["context_frames"], 0)
        self.assertEqual(st_ti["played"], f2 - 6)
        self.assertEqual(st_ti["trim_head_handle"], 6)
        self.assertEqual(st_ti["trim_tail_handle"], 0)
        self.assertNotIn("carried_from", st_ti)
        self.assertNotIn("carried_audio", st_ti)
        self.assertNotIn("overlap", st_ti["video"])
        self.assertFalse(media.continuation_seam_eligible(seg1_ti, st_ti))
        self.assertIsNone(media.carried_local_sample(seg1_ti, end1, st_ti, 0, RATE))

        self.assertEqual(st_ti.get("base_created"), seg2_ti["created"])
        self.assertEqual(st_ti.get("base_frames"), seg2_ti["frames"])
        self.assertEqual(st_ti.get("base_offset_frames"), ctx)
        self.assertTrue(media.continuation_seam_eligible(st_ti, seg3_ti))
        self.assertAlmostEqual(
            media.carried_local_sample(st_ti, timing.sample_at_frame(6 + (f2 - 6), RATE), seg3_ti, 0, RATE),
            media.carried_local_sample(seg2_ti, native_end2, seg3_ti, 0, RATE),
            delta=1,
        )


class _FakeVideoVAE:
    def __init__(self, fill=0.77, decode_fill=None):
        self.fill = fill
        self.decode_fill = decode_fill
        self.calls = 0
        self.decode_calls = 0
        self.last_frames = None
        self.last_decode_shape = None

    def encode(self, pixels):
        self.calls += 1
        self.last_frames = int(pixels.shape[0])
        tokens = timing.tokens_for_frames(self.last_frames)
        h = pixels.shape[1] // 16
        w = pixels.shape[2] // 16
        return torch.full((1, 24, tokens, h, w), self.fill, dtype=torch.float32)

    def decode(self, latents):
        self.decode_calls += 1
        self.last_decode_shape = tuple(latents.shape)
        tokens = int(latents.shape[2])
        frames = 1 if tokens <= 1 else (tokens - 1) * 4 + 1
        h = int(latents.shape[3]) * 16
        w = int(latents.shape[4]) * 16
        val = 0.42 if self.decode_fill is None else self.decode_fill
        return torch.full((1, frames, h, w, 3), val, dtype=torch.float32)


class _FakeAudioVAE:
    audio_sample_rate = RATE

    def __init__(self, fill=0.66):
        self.fill = fill
        self.calls = 0
        self.last_samples = None

    def encode(self, wave_blc):
        self.calls += 1
        self.last_samples = int(wave_blc.shape[1])
        ticks = max(1, round(self.last_samples * timing.AUDIO_TICKS_PER_SECOND / self.audio_sample_rate))
        return torch.full((1, 32, 2, ticks), self.fill, dtype=torch.float32)


class GpuFlattenContinuityAndAudioOffsetTests(unittest.TestCase):
    def setUp(self):
        import folder_paths
        from PIL import Image

        self.tmp = tempfile.mkdtemp(prefix="h3c-gpu-flatten-")
        self.seq_root = os.path.join(self.tmp, "sequences")
        self.folder = os.path.join(self.seq_root, "seq_gpu")
        os.makedirs(self.folder, exist_ok=True)
        mask_dir = os.path.join(self.tmp, "h3_previews")
        os.makedirs(mask_dir, exist_ok=True)
        Image.new("L", (SIZE, SIZE), 200).save(os.path.join(mask_dir, "mask_test.png"))
        self.spatial_mask = {
            "file": {"filename": "mask_test.png", "subfolder": "h3_previews", "type": "output"},
            "feather_px": 4,
            "invert": False,
        }
        self._patches = [
            mock.patch.object(folder_paths, "get_output_directory", return_value=self.tmp),
            mock.patch.object(nodes, "sequences_root", return_value=self.seq_root),
            mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None),
            mock.patch.object(takes, "busy", return_value=False),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _setup_continuing_pair(
        self,
        *,
        clip1_frames=56,
        clip2_played=34,
        ctx=22,
        with_overlap=True,
        v_prefix_val=0.33,
        a_prefix_val=0.44,
        a_played_val=0.55,
        tick_ramp_audio=False,
    ):
        t1 = "2026-12-02T10:00:00"
        t2 = "2026-12-02T10:01:00"
        pin = {"start_tick": 2, "ticks": 8}

        wave1 = torch.full((2, timing.sample_at_frame(clip1_frames, RATE)), 0.25, dtype=torch.float32)
        seg1 = _write_segment(
            self.folder, "seg_0001", coded(clip1_frames, 0, SIZE), wave1,
            created=t1, index=1, box_id="a", context_frames=0, played=clip1_frames,
        )

        prefix_s = timing.sample_at_frame(ctx, RATE)
        played_s = timing.sample_at_frame(clip2_played, RATE)
        wave2 = torch.cat([
            torch.full((2, prefix_s), 0.25, dtype=torch.float32),
            torch.full((2, played_s), 0.60, dtype=torch.float32),
        ], dim=1)
        seg2 = _write_segment(
            self.folder, "seg_0002", coded(clip2_played, 1, SIZE), wave2,
            created=t2, index=2, box_id="b", context_frames=ctx, played=clip2_played,
            carried_audio=True, carried_from=t1, audio_pin=pin, with_overlap=with_overlap,
        )
        v2, a2 = _make_latents(ctx + clip2_played, h=SIZE // 16, w=SIZE // 16)
        ctx_tok = timing.tokens_for_frames(ctx)
        v2[:, :, :ctx_tok] = v_prefix_val
        v2[:, :, ctx_tok:] = 0.11
        if tick_ramp_audio:
            ramp = torch.arange(a2.shape[-1], dtype=torch.float32).view(1, 1, 1, -1)
            a2 = ramp.expand_as(a2).clone()
        else:
            ctx_ticks = timing.ticks_for_frames(ctx)
            a2[..., :ctx_ticks] = a_prefix_val
            a2[..., ctx_ticks:] = a_played_val
        store.save_segment(self.folder, seg2, v2, a2, wave2)
        manifest = {"version": 1, "name": "seq_gpu", "segments": [seg1, seg2], "patches": [], "takes": []}
        store.write_manifest(self.folder, manifest)
        return manifest, seg1, seg2, v2, a2

    def _add_visual_patch(self, manifest, seg2, patch_id="p_mask", frames=34, fill_val=0.88):
        p_wave = torch.full((2, timing.sample_at_frame(frames, RATE)), 0.1, dtype=torch.float32)
        p_entry = _write_segment(
            self.folder, f"patch@{patch_id}", coded(frames, 2, SIZE), p_wave,
            created="2026-12-02T10:05:00", index=1, box_id="b", context_frames=0, played=frames,
        )
        p_entry["patch"] = patch_id
        p_entry["base_take"] = seg2["created"]
        v_p, a_p = _make_latents(frames, h=SIZE // 16, w=SIZE // 16)
        v_p.fill_(fill_val)
        store.save_segment(self.folder, p_entry, v_p, a_p, p_wave)
        manifest["patches"] = [p_entry]
        store.write_manifest(self.folder, manifest)
        return p_entry

    def test_gpu_flatten_continuing_clip_preserves_continuity_overlap_and_latent_prefix(self):
        manifest, seg1, seg2, v2, a2 = self._setup_continuing_pair()
        self._add_visual_patch(manifest, seg2, patch_id="p_mask")

        spatial_patch = {
            "id": "p_mask",
            "kind": "ai_chunk",
            "in_frame": 4,
            "out_frame": 20,
            "fade_in": 2,
            "audio_mode": "keep_original",
            "spatial_mask": self.spatial_mask,
        }
        tl_doc = document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", 34, "Second.", cut=False, exact=True, patches=[spatial_patch]),
            ],
            requires=[patches.FEATURE],
        )
        tl = rules.parse(json.dumps(tl_doc))
        elig = patches.check_flatten_eligibility(tl, 1, self.folder, manifest)
        self.assertEqual(elig.mode, "gpu")
        self.assertFalse(elig.needs_audio_vae)

        plan = flatten.build_gpu_flatten_plan(self.folder, tl, manifest, 1)
        self.assertEqual(plan["context_frames"], 22)
        self.assertEqual(plan["visible_frames"], 34)
        self.assertEqual(plan["grid_frames"], 56)

        fake_vae = _FakeVideoVAE(fill=0.77)
        out = timeline_node.H3C_Timeline.execute(
            clip=None,
            vae=fake_vae,
            audio_vae=None,
            name="seq_gpu",
            width=SIZE,
            height=SIZE,
            context_frames=22,
            carry_audio=True,
            timeline=json.dumps({**tl_doc, "render_flatten": "b"}),
        )
        self.assertEqual(out.args[0], [])
        self.assertEqual(out.args[1], [])
        self.assertEqual(fake_vae.calls, 1)
        self.assertEqual(fake_vae.last_frames, 56)
        latent_out, seg_out = out.args[2], out.args[3]
        self.assertEqual(seg_out.context_frames, 22)
        self.assertEqual(seg_out.frames, 56)

        save_out = nodes.H3C_SaveSegment.execute(seg_out, latent_out, 24.0, True, 16)
        nodes.wait_full_video(self.folder, 15)
        self.assertIn("Flattened", save_out.args[0])

        m_after = store.load_manifest(self.folder)
        flat_entry = m_after["segments"][1]
        self.assertEqual(flat_entry["context_frames"], 22)
        self.assertEqual(flat_entry["frames"], 56)
        self.assertEqual(store.played_frames(flat_entry), 34)
        self.assertTrue(flat_entry["carried_audio"])
        self.assertEqual(flat_entry["carried_from"], seg1["created"])
        self.assertEqual(flat_entry["audio_pin"], {"start_tick": 2, "ticks": 8})
        self.assertNotIn("flatten_meta", flat_entry["timeline"])

        expected_overlap = flat_entry["stem"] + store.OVERLAP_SUFFIX
        self.assertEqual(flat_entry["video"]["overlap"]["file"], expected_overlap)
        self.assertTrue(os.path.isfile(os.path.join(self.folder, expected_overlap)))
        self.assertTrue(store.has_overlap_video(self.folder, flat_entry))

        # Leading context video tokens match base_video exactly; new tokens come from VAE.
        flat_v, flat_a = store.load_segment_latents(self.folder, flat_entry)
        ctx_tok = timing.tokens_for_frames(22)
        self.assertTrue(torch.allclose(flat_v[:, :, :ctx_tok], v2[:, :, :ctx_tok]))
        self.assertTrue(torch.allclose(flat_v[:, :, ctx_tok:], torch.full_like(flat_v[:, :, ctx_tok:], 0.77)))
        self.assertTrue(torch.allclose(flat_a, a2))

        # Saved waveform keeps [0 : ctx_s] carried prefix (0.25) + [ctx_s : ] played (0.60).
        flat_wave = store.load_waveform(self.folder, flat_entry)
        ctx_s = timing.sample_at_frame(22, RATE)
        played_s = timing.sample_at_frame(34, RATE)
        self.assertEqual(flat_wave.shape[1], ctx_s + played_s)
        self.assertTrue(torch.allclose(flat_wave[:, :ctx_s], torch.full((2, ctx_s), 0.25)))
        self.assertTrue(torch.allclose(flat_wave[:, ctx_s:], torch.full((2, played_s), 0.60)))

        # Continuous decode keeps [seg1, flat_entry] in a single scene run; _video_seams produces non-null seam.
        runs = continuous_decode.partition_scenes([seg1, flat_entry], folder=self.folder)
        self.assertEqual(len(runs), 1)
        self.assertEqual(len(runs[0].entries), 2)
        parts = [
            (seg1, 0, store.played_frames(seg1), False),
            (flat_entry, 0, store.played_frames(flat_entry), False),
        ]
        seams = nodes._video_seams(self.folder, parts)
        self.assertIsNone(seams[0])
        self.assertIsNotNone(seams[1])
        self.assertEqual(seams[1]["overlap"], os.path.join(self.folder, expected_overlap))

        leftovers = [f for f in os.listdir(self.folder) if ".h3c_flatten" in f]
        self.assertEqual(leftovers, [])

    def test_gpu_flatten_continuing_clip_needs_audio_vae_splices_carried_audio_prefix(self):
        manifest, seg1, seg2, _, a2 = self._setup_continuing_pair()
        duck_patch = {
            "id": "p_duck",
            "kind": "audio_patch",
            "in_frame": 4,
            "out_frame": 20,
            "audio_mode": "duck",
            "gain_db": -12.0,
        }
        tl_doc = document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", 34, "Second.", cut=False, exact=True, patches=[duck_patch]),
            ],
            requires=[patches.FEATURE],
        )
        tl = rules.parse(json.dumps(tl_doc))
        elig = patches.check_flatten_eligibility(tl, 1, self.folder, manifest)
        self.assertEqual(elig.mode, "gpu")
        self.assertTrue(elig.needs_audio_vae)

        fake_vae = _FakeVideoVAE(fill=0.77)
        fake_avae = _FakeAudioVAE(fill=0.66)
        out = timeline_node.H3C_Timeline.execute(
            clip=None,
            vae=fake_vae,
            audio_vae=fake_avae,
            name="seq_gpu",
            width=SIZE,
            height=SIZE,
            context_frames=22,
            carry_audio=True,
            timeline=json.dumps({**tl_doc, "render_flatten": "b"}),
        )
        self.assertEqual(fake_avae.calls, 1)
        self.assertEqual(
            fake_avae.last_samples,
            timing.ticks_for_frames(56) * (RATE // timing.AUDIO_TICKS_PER_SECOND),
        )
        nodes.H3C_SaveSegment.execute(out.args[3], out.args[2], 24.0, True, 16)
        nodes.wait_full_video(self.folder, 15)

        flat_entry = store.load_manifest(self.folder)["segments"][1]
        _, flat_a = store.load_segment_latents(self.folder, flat_entry)
        ctx_ticks = timing.ticks_for_frames(22)
        self.assertTrue(torch.allclose(flat_a[..., :ctx_ticks], a2[..., :ctx_ticks]))
        self.assertTrue(torch.allclose(flat_a[..., ctx_ticks:], torch.full_like(flat_a[..., ctx_ticks:], 0.66)))

        flat_wave = store.load_waveform(self.folder, flat_entry)
        ctx_s = timing.sample_at_frame(22, RATE)
        self.assertTrue(torch.allclose(flat_wave[:, :ctx_s], torch.full((2, ctx_s), 0.25)))

    def test_gpu_flatten_cleans_up_staged_overlap_on_archive_failure(self):
        manifest, _, seg2, _, _ = self._setup_continuing_pair()
        self._add_visual_patch(manifest, seg2, patch_id="p_mask")
        spatial_patch = {
            "id": "p_mask",
            "kind": "ai_chunk",
            "in_frame": 4,
            "out_frame": 20,
            "audio_mode": "keep_original",
            "spatial_mask": self.spatial_mask,
        }
        tl_doc = document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", 34, "Second.", cut=False, exact=True, patches=[spatial_patch]),
            ],
            requires=[patches.FEATURE],
        )
        out = timeline_node.H3C_Timeline.execute(
            clip=None,
            vae=_FakeVideoVAE(fill=0.77),
            audio_vae=None,
            name="seq_gpu",
            width=SIZE,
            height=SIZE,
            context_frames=22,
            carry_audio=True,
            timeline=json.dumps({**tl_doc, "render_flatten": "b"}),
        )
        with mock.patch.object(store, "archive_box", side_effect=RuntimeError("simulated archive failure")):
            with self.assertRaises(RuntimeError):
                nodes.H3C_SaveSegment.execute(out.args[3], out.args[2], 24.0, True, 16)
        leftovers = [f for f in os.listdir(self.folder) if ".h3c_flatten" in f]
        self.assertEqual(leftovers, [])
        self.assertTrue(os.path.isfile(os.path.join(self.folder, "seg_0002_overlap.mp4")))

    def test_gpu_flatten_trim_in_and_subclip_audio_source_take_offset_parity(self):
        # 1. Continuing clip with trim_in > 0 (on-grid clip_start_l = 22 + 12 = 34) + visual-only spatial_mask -> needs_audio_vae=False.
        manifest, seg1, seg2, _, a2 = self._setup_continuing_pair(tick_ramp_audio=True)
        self._add_visual_patch(manifest, seg2, patch_id="p_mask")
        spatial_patch = {
            "id": "p_mask",
            "kind": "ai_chunk",
            "in_frame": 14,
            "out_frame": 30,
            "audio_mode": "keep_original",
            "spatial_mask": self.spatial_mask,
        }
        tl_trim_doc = document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", 34, "Second.", cut=False, exact=True, trim_in=12, patches=[spatial_patch]),
            ],
            requires=[patches.FEATURE],
        )
        tl_trim = rules.parse(json.dumps(tl_trim_doc))
        elig = patches.check_flatten_eligibility(tl_trim, 1, self.folder, manifest)
        self.assertEqual(elig.mode, "gpu")
        self.assertFalse(elig.needs_audio_vae)

        plan = flatten.build_gpu_flatten_plan(self.folder, tl_trim, manifest, 1)
        self.assertEqual(plan["context_frames"], 0)
        self.assertEqual(plan["visible_frames"], 22)
        self.assertEqual(plan["grid_frames"], 22)

        out = timeline_node.H3C_Timeline.execute(
            clip=None,
            vae=_FakeVideoVAE(fill=0.77),
            audio_vae=None,
            name="seq_gpu",
            width=SIZE,
            height=SIZE,
            context_frames=22,
            carry_audio=True,
            timeline=json.dumps({**tl_trim_doc, "render_flatten": "b"}),
        )
        nodes.H3C_SaveSegment.execute(out.args[3], out.args[2], 24.0, True, 16)
        nodes.wait_full_video(self.folder, 15)

        flat_entry = store.load_manifest(self.folder)["segments"][1]
        self.assertEqual(flat_entry["context_frames"], 0)
        self.assertFalse(flat_entry["carried_audio"])
        self.assertNotIn("carried_from", flat_entry)
        self.assertNotIn("overlap", flat_entry["video"])
        _, flat_a = store.load_segment_latents(self.folder, flat_entry)
        expected_t0 = timing.ticks_for_frames(22 + 12)
        expected_ticks = timing.ticks_for_frames(22)
        self.assertEqual(flat_a.shape[-1], expected_ticks)
        avail = min(expected_ticks, a2.shape[-1] - expected_t0)
        self.assertTrue(torch.allclose(flat_a[..., :avail], a2[:1, ..., expected_t0:expected_t0 + avail]))

        # 2. Sub-clip audio_source_take (_patch_origin_frame=10, audio_ctx=5) with trim_in=12 + spatial_mask -> needs_audio_vae=False.
        manifest2, _, seg2_b, _, _ = self._setup_continuing_pair(tick_ramp_audio=True)
        self._add_visual_patch(manifest2, seg2_b, patch_id="p_mask")
        sub_audio_created = "2026-12-02T10:08:00"
        sub_audio_frames = 5 + 34  # audio_ctx=5 + 34 frames starting at origin=10
        sub_wave = torch.full((2, timing.sample_at_frame(sub_audio_frames, RATE)), 0.35, dtype=torch.float32)
        sub_v, sub_a = _make_latents(sub_audio_frames, h=SIZE // 16, w=SIZE // 16)
        sub_ramp = (1000.0 + torch.arange(sub_a.shape[-1], dtype=torch.float32)).view(1, 1, 1, -1)
        sub_a = sub_ramp.expand_as(sub_a).clone()
        sub_entry = {
            "patch": "p_sub_aud",
            "box": "b",
            "stem": "patch@p_sub_aud",
            "frames": sub_audio_frames,
            "context_frames": 5,
            "patch_origin_frame": 10,
            "base_take": seg2_b["created"],
            "video": None,
            "audio_sample_rate": RATE,
            "created": sub_audio_created,
            "timeline": {"patch": "p_sub_aud", "box": "b", "base_take": seg2_b["created"]},
        }
        store.save_segment(self.folder, sub_entry, sub_v, sub_a, sub_wave)
        manifest2["patches"].append(sub_entry)
        store.write_manifest(self.folder, manifest2)

        tl_sub_doc = document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box(
                    "b", 34, "Second.", cut=False, exact=True, trim_in=12,
                    audio_source_take=sub_audio_created, patches=[spatial_patch],
                ),
            ],
            requires=[patches.FEATURE],
        )
        tl_sub = rules.parse(json.dumps(tl_sub_doc))
        elig_sub = patches.check_flatten_eligibility(tl_sub, 1, self.folder, manifest2)
        self.assertEqual(elig_sub.mode, "gpu")
        self.assertFalse(elig_sub.needs_audio_vae)

        out_sub = timeline_node.H3C_Timeline.execute(
            clip=None,
            vae=_FakeVideoVAE(fill=0.77),
            audio_vae=None,
            name="seq_gpu",
            width=SIZE,
            height=SIZE,
            context_frames=22,
            carry_audio=True,
            timeline=json.dumps({**tl_sub_doc, "render_flatten": "b"}),
        )
        nodes.H3C_SaveSegment.execute(out_sub.args[3], out_sub.args[2], 24.0, True, 16)
        nodes.wait_full_video(self.folder, 15)

        flat_sub = store.load_manifest(self.folder)["segments"][1]
        _, flat_sub_a = store.load_segment_latents(self.folder, flat_sub)
        # audio_start_l = audio_ctx(5) + (flat_clip_start(12) - audio_origin(10)) = 7
        expected_sub_t0 = timing.ticks_for_frames(5 + (12 - 10))
        self.assertTrue(torch.allclose(flat_sub_a, sub_a[:1, ..., expected_sub_t0:expected_sub_t0 + expected_ticks]))

    def test_gpu_flatten_frame0_visual_replacement_and_missing_overlap_fallback_to_ctx_zero(self):
        # 1. Frame-0 visual replacement drops context_frames to 0 and omits carried_from and video.overlap.
        manifest, seg1, seg2, _, a2 = self._setup_continuing_pair(tick_ramp_audio=True)
        self._add_visual_patch(manifest, seg2, patch_id="p_f0")
        f0_patch = {
            "id": "p_f0",
            "kind": "ai_chunk",
            "in_frame": 0,
            "out_frame": 12,
            "fade_out": 4,
            "audio_mode": "keep_original",
        }
        tl_f0_doc = document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", 34, "Second.", cut=False, exact=True, patches=[f0_patch]),
            ],
            requires=[patches.FEATURE],
        )
        tl_f0 = rules.parse(json.dumps(tl_f0_doc))
        plan_f0 = flatten.build_gpu_flatten_plan(self.folder, tl_f0, manifest, 1)
        self.assertEqual(plan_f0["context_frames"], 0)
        self.assertEqual(plan_f0["grid_frames"], 39)

        out_f0 = timeline_node.H3C_Timeline.execute(
            clip=None,
            vae=_FakeVideoVAE(fill=0.77),
            audio_vae=None,
            name="seq_gpu",
            width=SIZE,
            height=SIZE,
            context_frames=22,
            carry_audio=True,
            timeline=json.dumps({**tl_f0_doc, "render_flatten": "b"}),
        )
        nodes.H3C_SaveSegment.execute(out_f0.args[3], out_f0.args[2], 24.0, True, 16)
        nodes.wait_full_video(self.folder, 15)

        flat_f0 = store.load_manifest(self.folder)["segments"][1]
        self.assertEqual(flat_f0["context_frames"], 0)
        self.assertFalse(flat_f0["carried_audio"])
        self.assertNotIn("carried_from", flat_f0)
        self.assertNotIn("overlap", flat_f0["video"])
        runs = continuous_decode.partition_scenes([seg1, flat_f0], folder=self.folder)
        self.assertEqual(len(runs), 2)
        seams = nodes._video_seams(self.folder, [
            (seg1, 0, store.played_frames(seg1), False),
            (flat_f0, 0, store.played_frames(flat_f0), False),
        ])
        self.assertEqual(seams, [None, None])

        # 2. Missing overlap media on base_entry also falls back cleanly to context_frames=0 while keeping audio aligned.
        manifest_no_ov, _, seg2_no_ov, _, a2_no_ov = self._setup_continuing_pair(with_overlap=False, tick_ramp_audio=True)
        self._add_visual_patch(manifest_no_ov, seg2_no_ov, patch_id="p_mask")
        spatial_patch = {
            "id": "p_mask",
            "kind": "ai_chunk",
            "in_frame": 4,
            "out_frame": 20,
            "audio_mode": "keep_original",
            "spatial_mask": self.spatial_mask,
        }
        tl_no_ov_doc = document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", 34, "Second.", cut=False, exact=True, patches=[spatial_patch]),
            ],
            requires=[patches.FEATURE],
        )
        out_no_ov = timeline_node.H3C_Timeline.execute(
            clip=None,
            vae=_FakeVideoVAE(fill=0.77),
            audio_vae=None,
            name="seq_gpu",
            width=SIZE,
            height=SIZE,
            context_frames=22,
            carry_audio=True,
            timeline=json.dumps({**tl_no_ov_doc, "render_flatten": "b"}),
        )
        nodes.H3C_SaveSegment.execute(out_no_ov.args[3], out_no_ov.args[2], 24.0, True, 16)
        nodes.wait_full_video(self.folder, 15)

        flat_no_ov = store.load_manifest(self.folder)["segments"][1]
        self.assertEqual(flat_no_ov["context_frames"], 0)
        self.assertNotIn("carried_from", flat_no_ov)
        self.assertNotIn("overlap", flat_no_ov["video"])
        _, flat_no_ov_a = store.load_segment_latents(self.folder, flat_no_ov)
        t0 = timing.ticks_for_frames(22)
        avail = a2_no_ov.shape[-1] - t0
        self.assertTrue(torch.allclose(flat_no_ov_a[..., :avail], a2_no_ov[:1, ..., t0:t0 + avail]))

    def test_gpu_flatten_ctx_zero_fallback_strips_stale_stack_overlap_metadata(self):
        # Base clip has _overlap.mp4 so ensure_clip_stack populates stack_entry["video"]["overlap"].
        # Resolution mismatch forces out_ctx == 0 fallback in H3C_Timeline.flatten; save_flatten must NOT copy stale overlap.
        manifest, _, seg2, _, _ = self._setup_continuing_pair(with_overlap=True)
        self._add_visual_patch(manifest, seg2, patch_id="p_mask")
        spatial_patch = {
            "id": "p_mask",
            "kind": "ai_chunk",
            "in_frame": 4,
            "out_frame": 20,
            "audio_mode": "keep_original",
            "spatial_mask": self.spatial_mask,
        }
        tl_doc = document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", 34, "Second.", cut=False, exact=True, patches=[spatial_patch]),
            ],
            requires=[patches.FEATURE],
        )
        tl = rules.parse(json.dumps(tl_doc))
        stack_preview = stacks.ensure_clip_stack(self.folder, tl, manifest, 1, crf=16)
        self.assertIn("overlap", stack_preview["video"])

        out = timeline_node.H3C_Timeline.execute(
            clip=None,
            vae=_FakeVideoVAE(fill=0.77),
            audio_vae=None,
            name="seq_gpu",
            width=SIZE + 32,
            height=SIZE + 32,
            context_frames=22,
            carry_audio=True,
            timeline=json.dumps({**tl_doc, "render_flatten": "b"}),
        )
        self.assertEqual(out.args[3].context_frames, 0)
        nodes.H3C_SaveSegment.execute(out.args[3], out.args[2], 24.0, True, 16)
        nodes.wait_full_video(self.folder, 15)

        flat_entry = store.load_manifest(self.folder)["segments"][1]
        self.assertEqual(flat_entry["context_frames"], 0)
        self.assertFalse(flat_entry["carried_audio"])
        self.assertNotIn("carried_from", flat_entry)
        self.assertNotIn("overlap", flat_entry["video"])
        self.assertFalse(store.has_overlap_video(self.folder, flat_entry))

    def test_load_gpu_flatten_context_frames_archived_carried_from_and_multitrack(self):
        import datetime

        def _solid_frames(count, rgb):
            arr = torch.zeros((count, SIZE, SIZE, 3), dtype=torch.float32)
            arr[..., 0] = rgb[0]
            arr[..., 1] = rgb[1]
            arr[..., 2] = rgb[2]
            return arr

        # 1. Archived carried_from take in takes/: must decode archived take, NOT the newly re-rendered active take.
        t1_orig = "2026-12-02T10:00:00"
        t1_new = "2026-12-02T10:10:00"
        t2 = "2026-12-02T10:01:00"
        w56 = torch.full((2, timing.sample_at_frame(56, RATE)), 0.2, dtype=torch.float32)
        w34 = torch.full((2, timing.sample_at_frame(34, RATE)), 0.3, dtype=torch.float32)

        seg1_orig = _write_segment(
            self.folder, "seg_0001", _solid_frames(56, (0.9, 0.1, 0.1)), w56,
            created=t1_orig, index=1, box_id="a", context_frames=0, played=56,
        )
        seg2 = _write_segment(
            self.folder, "seg_0002", _solid_frames(34, (0.1, 0.9, 0.1)), w34,
            created=t2, index=2, box_id="b", context_frames=22, played=34,
            carried_audio=True, carried_from=t1_orig, with_overlap=True,
        )
        v2, a2 = _make_latents(22 + 34, h=SIZE // 16, w=SIZE // 16)
        store.save_segment(self.folder, seg2, v2, a2, w34)
        manifest = {"version": 1, "name": "seq_gpu", "segments": [seg1_orig, seg2], "patches": [], "takes": []}
        store.write_manifest(self.folder, manifest)

        # Archive seg1_orig into takes/ and replace active index 1 with a bright-blue re-render.
        store.archive_box(self.folder, manifest, "a", datetime.datetime(2026, 12, 2, 10, 9, 0))
        seg1_new = _write_segment(
            self.folder, "seg_0001_v2", _solid_frames(56, (0.1, 0.1, 0.9)), w56,
            created=t1_new, index=1, box_id="a", context_frames=0, played=56,
        )
        manifest["segments"].insert(0, seg1_new)
        store.write_manifest(self.folder, manifest)

        tl_single = rules.parse(json.dumps(document(
            [box("a", 56, "First.", cut=True, exact=True), box("b", 34, "Second.", cut=False, exact=True)],
            requires=[patches.FEATURE],
        )))
        ctx_tokens = timing.tokens_for_frames(22)

        # 1a. base_video + vae.decode available: decodes base_video[:1, :, :ctx_tokens] first and never opens pred MP4.
        fake_vae = _FakeVideoVAE(fill=0.77, decode_fill=0.42)
        with mock.patch("av.open", side_effect=AssertionError("predecessor MP4 must not be read when vae.decode is available")):
            ctx_from_latent = timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
                self.folder, tl_single, manifest, 1, seg2, v2, 22, SIZE, SIZE, fake_vae
            )
        self.assertEqual(fake_vae.decode_calls, 1)
        self.assertEqual(fake_vae.last_decode_shape, (1, 24, ctx_tokens, SIZE // 16, SIZE // 16))
        self.assertEqual(tuple(ctx_from_latent.shape), (22, SIZE, SIZE, 3))
        self.assertTrue(torch.allclose(ctx_from_latent, torch.full_like(ctx_from_latent, 0.42)))

        # Resizes decoded prefix frames when requested (height, width) differs from decoded size.
        fake_vae_resize = _FakeVideoVAE(fill=0.77, decode_fill=0.33)
        ctx_resized = timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
            self.folder, tl_single, manifest, 1, seg2, v2, 22, SIZE * 2, SIZE * 2, fake_vae_resize
        )
        self.assertEqual(fake_vae_resize.decode_calls, 1)
        self.assertEqual(tuple(ctx_resized.shape), (22, SIZE * 2, SIZE * 2, 3))
        self.assertTrue(torch.allclose(ctx_resized, torch.full_like(ctx_resized, 0.33)))

        # 1b. Archived carried_from fallback when base_video is None or vae lacks decode:
        # must decode archived take (red), NOT the newly re-rendered active take (blue).
        encode_only_vae = type("EncodeOnlyVAE", (), {"encode": lambda self, px: None})()
        for base_v_arg, vae_arg in ((None, fake_vae), (v2, encode_only_vae)):
            ctx_archived = timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
                self.folder, tl_single, manifest, 1, seg2, base_v_arg, 22, SIZE, SIZE, vae_arg
            )
            self.assertEqual(tuple(ctx_archived.shape), (22, SIZE, SIZE, 3))
            self.assertGreater(float(ctx_archived[..., 0].mean()), 0.7)
            self.assertLess(float(ctx_archived[..., 2].mean()), 0.3)

        # 2. Missing carried_from: decodes base_video when available, or returns None when falling back (must NOT decode seg1_new).
        seg2_missing = {**seg2, "carried_from": "2099-01-01T00:00:00"}
        fake_vae_missing = _FakeVideoVAE(fill=0.77, decode_fill=0.42)
        ctx_missing = timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
            self.folder, tl_single, manifest, 1, seg2_missing, v2, 22, SIZE, SIZE, fake_vae_missing
        )
        self.assertEqual(fake_vae_missing.decode_calls, 1)
        self.assertTrue(torch.allclose(ctx_missing, torch.full_like(ctx_missing, 0.42)))
        self.assertIsNone(
            timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
                self.folder, tl_single, manifest, 1, seg2_missing, None, 22, SIZE, SIZE, fake_vae_missing
            )
        )

        # 3. Multi-track timeline without carried_from: fallback uses rules.previous_index(parsed, index, adjacent=True).
        # boxes = [a (v1: 0..56, red), c (v2: 0..56, blue), b (v1: 56..90, green)]
        seg_a = _write_segment(
            self.folder, "seg_mt_a", _solid_frames(56, (0.9, 0.1, 0.1)), w56,
            created="2026-12-02T11:00:00", index=1, box_id="a", context_frames=0, played=56,
        )
        seg_c = _write_segment(
            self.folder, "seg_mt_c", _solid_frames(56, (0.1, 0.1, 0.9)), w56,
            created="2026-12-02T11:01:00", index=2, box_id="c", context_frames=22, played=56,
        )
        seg_b = _write_segment(
            self.folder, "seg_mt_b", _solid_frames(34, (0.1, 0.9, 0.1)), w34,
            created="2026-12-02T11:02:00", index=3, box_id="b", context_frames=22, played=34,
        )
        mt_manifest = {"version": 1, "name": "seq_gpu", "segments": [seg_a, seg_c, seg_b], "patches": [], "takes": []}
        tl_mt = rules.parse(json.dumps({
            "version": 1,
            "requires": ["timeline-tracks-1"],
            "tracks": [
                {"id": "v1", "type": "video", "name": "V1"},
                {"id": "v2", "type": "video", "name": "V2"},
            ],
            "boxes": [
                {"id": "a", "frames": 56, "prompt": "A.", "cut": True, "exact": True, "track": "v1", "start": 0},
                {"id": "c", "frames": 56, "prompt": "C.", "cut": True, "exact": True, "track": "v2", "start": 0},
                {"id": "b", "frames": 34, "prompt": "B.", "cut": False, "exact": True, "track": "v1", "start": 56},
            ],
        }))
        # Clip b (index 2 on v1) falls back to same-track adjacent predecessor a (red), NOT flat-array index 2 (c, blue).
        ctx_b = timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
            self.folder, tl_mt, mt_manifest, 2, seg_b, None, 22, SIZE, SIZE, encode_only_vae
        )
        self.assertGreater(float(ctx_b[..., 0].mean()), 0.7)
        self.assertLess(float(ctx_b[..., 2].mean()), 0.3)

        # Clip c (index 1 on v2, first clip on its track) has no adjacent same-track predecessor -> returns None on fallback,
        # and decodes base_video when vae.decode is available.
        self.assertIsNone(
            timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
                self.folder, tl_mt, mt_manifest, 1, seg_c, None, 22, SIZE, SIZE, encode_only_vae
            )
        )
        fake_vae_c = _FakeVideoVAE(fill=0.77, decode_fill=0.42)
        ctx_c = timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
            self.folder, tl_mt, mt_manifest, 1, seg_c, v2, 22, SIZE, SIZE, fake_vae_c
        )
        self.assertEqual(fake_vae_c.decode_calls, 1)
        self.assertTrue(torch.allclose(ctx_c, torch.full_like(ctx_c, 0.42)))

        # 4. Post-processed predecessor MP4s (interpolated fps != 24 or resized vs latent_width/height) are rejected on fallback.
        seg_interp = copy.deepcopy(seg_a)
        seg_interp["video"]["fps"] = 48
        mt_interp = {"version": 1, "name": "seq_gpu", "segments": [seg_interp, seg_c, seg_b], "patches": [], "takes": []}
        with mock.patch("av.open", side_effect=AssertionError("post-processed MP4 must not be opened")):
            self.assertIsNone(
                timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
                    self.folder, tl_mt, mt_interp, 2, seg_b, None, 22, SIZE, SIZE, encode_only_vae
                )
            )

        seg_resized = copy.deepcopy(seg_a)
        seg_resized["latent_width"] = SIZE
        seg_resized["latent_height"] = SIZE
        seg_resized["video"]["width"] = SIZE * 2
        seg_resized["video"]["height"] = SIZE * 2
        mt_resized = {"version": 1, "name": "seq_gpu", "segments": [seg_resized, seg_c, seg_b], "patches": [], "takes": []}
        with mock.patch("av.open", side_effect=AssertionError("resized MP4 must not be opened")):
            self.assertIsNone(
                timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
                    self.folder, tl_mt, mt_resized, 2, seg_b, v2, 22, SIZE, SIZE, encode_only_vae
                )
            )

        # 5. CalibratedVAEWrapper wrapping an encode-only VAE must unwrap defensively and fall back cleanly.
        class CalibratedVAEWrapper:
            def __init__(self, inner):
                self._vae = inner

            def decode(self, latents):
                return self._vae.decode(latents)

        wrapped_encode_only = CalibratedVAEWrapper(encode_only_vae)
        ctx_wrapped_fb = timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
            self.folder, tl_single, manifest, 1, seg2, v2, 22, SIZE, SIZE, wrapped_encode_only
        )
        self.assertIsNotNone(ctx_wrapped_fb)
        self.assertEqual(tuple(ctx_wrapped_fb.shape), (22, SIZE, SIZE, 3))
        self.assertGreater(float(ctx_wrapped_fb[..., 0].mean()), 0.7)
        self.assertLess(float(ctx_wrapped_fb[..., 2].mean()), 0.3)

        # 6. Failing vae.decode (exception or None) falls back to clean pred MP4, and returns None for post-processed pred.
        class _FailingDecodeVAE:
            def decode(self, latents):
                raise RuntimeError("CUDA out of memory")

        class _NoneDecodeVAE:
            def decode(self, latents):
                return None

        for bad_vae in (_FailingDecodeVAE(), _NoneDecodeVAE()):
            ctx_bad_clean = timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
                self.folder, tl_single, manifest, 1, seg2, v2, 22, SIZE, SIZE, bad_vae
            )
            self.assertIsNotNone(ctx_bad_clean)
            self.assertEqual(tuple(ctx_bad_clean.shape), (22, SIZE, SIZE, 3))
            self.assertGreater(float(ctx_bad_clean[..., 0].mean()), 0.7)
            self.assertLess(float(ctx_bad_clean[..., 2].mean()), 0.3)

            with mock.patch("av.open", side_effect=AssertionError("post-processed MP4 must not be opened")):
                self.assertIsNone(
                    timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
                        self.folder, tl_mt, mt_interp, 2, seg_b, v2, 22, SIZE, SIZE, bad_vae
                    )
                )

        # 7. InterruptProcessingException from vae.decode must be re-raised, not swallowed.
        import sys
        import types
        class _FakeInterrupt(Exception):
            pass

        class _InterruptDecodeVAE:
            def decode(self, latents):
                raise _FakeInterrupt("cancelled")

        fake_mm = types.SimpleNamespace(InterruptProcessingException=_FakeInterrupt)
        fake_comfy = types.SimpleNamespace(model_management=fake_mm)
        with mock.patch.dict(sys.modules, {"comfy": fake_comfy, "comfy.model_management": fake_mm}):
            with self.assertRaises(_FakeInterrupt):
                timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
                    self.folder, tl_single, manifest, 1, seg2, v2, 22, SIZE, SIZE, _InterruptDecodeVAE()
                )

        # 8. Decoded pixels outside [0.0, 1.0] are detached and clamped to sRGB bounds.
        fake_vae_oob = _FakeVideoVAE(fill=0.77, decode_fill=1.75)
        ctx_clamped = timeline_node.H3C_Timeline._load_gpu_flatten_context_frames(
            self.folder, tl_single, manifest, 1, seg2, v2, 22, SIZE, SIZE, fake_vae_oob
        )
        self.assertFalse(ctx_clamped.requires_grad)
        self.assertTrue(torch.allclose(ctx_clamped, torch.ones_like(ctx_clamped)))

    def test_gpu_flatten_on_grid_trim_out_ctx_zero_fallback_zero_pads_audio_tail(self):
        # On-grid trim_out=34 on clip2_played=51 (ctx=22 -> clip_end_l=56 on 17k+5 grid) with visual-only spatial_mask
        # yields needs_audio_vae=False. Missing overlap forces out_ctx=0 -> visible=34, grid_frames=39.
        # Audio ticks [ticks_for_frames(34) .. ticks_for_frames(39)) must be zero-padded, NOT copied from trimmed-out tail.
        manifest, _, seg2, _, a2 = self._setup_continuing_pair(
            clip2_played=51, ctx=22, with_overlap=False, tick_ramp_audio=True
        )
        # Shift ramp by +10 so every valid tick in base_audio is strictly non-zero.
        v2_loaded, a2_loaded = store.load_segment_latents(self.folder, seg2)
        a2_shifted = a2_loaded + 10.0
        w2_loaded = store.load_waveform(self.folder, seg2)
        store.save_segment(self.folder, seg2, v2_loaded, a2_shifted, w2_loaded)

        self._add_visual_patch(manifest, seg2, patch_id="p_mask", frames=51)
        spatial_patch = {
            "id": "p_mask",
            "kind": "ai_chunk",
            "in_frame": 4,
            "out_frame": 20,
            "audio_mode": "keep_original",
            "spatial_mask": self.spatial_mask,
        }
        tl_doc = document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", 51, "Second.", cut=False, exact=True, trim_out=34, patches=[spatial_patch]),
            ],
            requires=[patches.FEATURE],
        )
        tl = rules.parse(json.dumps(tl_doc))
        elig = patches.check_flatten_eligibility(tl, 1, self.folder, manifest)
        self.assertEqual(elig.mode, "gpu")
        self.assertFalse(elig.needs_audio_vae)

        plan = flatten.build_gpu_flatten_plan(self.folder, tl, manifest, 1)
        self.assertEqual(plan["context_frames"], 0)
        self.assertEqual(plan["visible_frames"], 34)
        self.assertEqual(plan["grid_frames"], 39)

        out = timeline_node.H3C_Timeline.execute(
            clip=None,
            vae=_FakeVideoVAE(fill=0.77),
            audio_vae=None,
            name="seq_gpu",
            width=SIZE,
            height=SIZE,
            context_frames=22,
            carry_audio=True,
            timeline=json.dumps({**tl_doc, "render_flatten": "b"}),
        )
        nodes.H3C_SaveSegment.execute(out.args[3], out.args[2], 24.0, True, 16)
        nodes.wait_full_video(self.folder, 15)

        flat_entry = store.load_manifest(self.folder)["segments"][1]
        _, flat_a = store.load_segment_latents(self.folder, flat_entry)
        visible_ticks = timing.ticks_for_frames(34)
        expected_ticks = timing.ticks_for_frames(39)
        t0 = timing.ticks_for_frames(22)
        self.assertEqual(flat_a.shape[-1], expected_ticks)
        self.assertGreater(expected_ticks, visible_ticks)
        self.assertTrue(torch.allclose(flat_a[..., :visible_ticks], a2_shifted[:1, ..., t0:t0 + visible_ticks]))
        self.assertTrue(torch.allclose(flat_a[..., visible_ticks:], torch.zeros_like(flat_a[..., visible_ticks:])))

    def test_resolve_flatten_continuity_legacy_audio_window_passes_base_context_frames(self):
        _, _, seg2, _, _ = self._setup_continuing_pair(ctx=22, with_overlap=True)
        legacy_audio_entry = {
            "stem": "patch@legacy_aud",
            "context_frames": 22,
            "carried_audio": True,
            "audio_pin": {"start_tick": 1, "ticks": 4},
            "audio_window": {"is_full_clip": False, "output_start_l": 22},
        }
        cont = flatten.resolve_flatten_continuity(
            self.folder,
            seg2,
            legacy_audio_entry,
            0,
            [],
            require_base_latents=True,
            require_overlap=True,
        )
        self.assertTrue(cont.incoming_video_intact)
        self.assertEqual(cont.out_ctx, 22)
        self.assertTrue(cont.incoming_audio_intact)
        self.assertEqual(cont.audio_pin, {"start_tick": 1, "ticks": 4})

    def test_gpu_flatten_persists_distinct_audio_carried_from(self):
        manifest, seg1, seg2, _, _ = self._setup_continuing_pair(clip2_played=34, ctx=22, with_overlap=True)
        t_other_prev = "2026-12-02T09:50:00"
        t_alt = "2026-12-02T10:02:00"
        alt_wave = torch.cat([
            torch.full((2, timing.sample_at_frame(22, RATE)), 0.2, dtype=torch.float32),
            torch.full((2, timing.sample_at_frame(34, RATE)), 0.7, dtype=torch.float32),
        ], dim=1)
        alt_rel = "takes/2026-12-02T10-02-00"
        alt_dir = os.path.join(self.folder, alt_rel)
        os.makedirs(alt_dir, exist_ok=True)
        alt_carried = _write_segment(
            alt_dir, "seg_0002", coded(34, 2, SIZE), alt_wave,
            created=t_alt, index=2, box_id="b", context_frames=22, played=34,
            carried_audio=True, carried_from=t_other_prev, audio_pin={"start_tick": 3, "ticks": 8},
        )
        manifest["takes"].append({"box": "b", "archived": t_alt, "folder": alt_rel, "entry": alt_carried})
        store.write_manifest(self.folder, manifest)
        self._add_visual_patch(manifest, seg2, patch_id="p_mask", frames=34)
        spatial_patch = {
            "id": "p_mask",
            "kind": "ai_chunk",
            "in_frame": 4,
            "out_frame": 20,
            "audio_mode": "keep_original",
            "spatial_mask": self.spatial_mask,
        }
        tl_doc = document(
            [
                box("a", 56, "First.", cut=True, exact=True),
                box("b", 34, "Second.", cut=False, exact=True, audio_source_take=t_alt, patches=[spatial_patch]),
            ],
            requires=[patches.FEATURE],
        )
        out = timeline_node.H3C_Timeline.execute(
            clip=None,
            vae=_FakeVideoVAE(fill=0.77),
            audio_vae=_FakeAudioVAE(fill=0.66),
            name="seq_gpu",
            width=SIZE,
            height=SIZE,
            context_frames=22,
            carry_audio=True,
            timeline=json.dumps({**tl_doc, "render_flatten": "b"}),
        )
        nodes.H3C_SaveSegment.execute(out.args[3], out.args[2], 24.0, True, 16)
        nodes.wait_full_video(self.folder, 15)

        flat_entry = store.load_manifest(self.folder)["segments"][1]
        self.assertEqual(flat_entry.get("carried_from"), seg1["created"])
        self.assertTrue(flat_entry.get("carried_audio"))
        self.assertEqual(flat_entry.get("audio_carried_from"), t_other_prev)
        self.assertEqual(flat_entry.get("audio_pin"), {"start_tick": 3, "ticks": 8})
        self.assertIsNone(media.carried_local_sample(seg1, timing.sample_at_frame(56, RATE), flat_entry, 0, RATE))


if __name__ == "__main__":
    unittest.main()
