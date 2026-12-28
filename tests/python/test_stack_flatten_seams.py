"""Tests for preserving seam metadata, carried audio prefixes, and overlap assets on stack and CPU-flattened entries."""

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
    flatten,
    layers,
    media,
    nodes,
    partial_video,
    stacks,
    store,
    timeline as rules,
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
        self.assertTrue(stack_trim.get("carried_audio"))
        self.assertEqual(stack_trim.get("carried_from"), seg1_t["created"])
        self.assertEqual(stack_trim.get("audio_pin"), {"start_tick": 2, "ticks": 8})
        self.assertTrue(store.has_overlap_video(self.folder, stack_trim))
        # Tail was trimmed -> outgoing base_created/base_frames omitted.
        self.assertNotIn("base_created", stack_trim)
        self.assertNotIn("base_frames", stack_trim)

        w_trim = store.load_waveform(self.folder, stack_trim)
        self.assertEqual(w_trim.shape[1], ctx_s + timing.sample_at_frame(24, RATE))
        self.assertTrue(torch.allclose(w_trim[:, :ctx_s], torch.full((2, ctx_s), 0.25)))

        mp4_trim_samples, mp4_trim_sr = _decode_mp4_audio_samples(os.path.join(self.folder, stack_trim["video"]["file"]))
        expected_trim_mp4 = round(timing.sample_at_frame(24, RATE) * mp4_trim_sr / RATE)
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
        self.assertNotIn("overlap", st_ti["video"])
        self.assertNotIn("carried_audio", st_ti)
        self.assertNotIn("carried_from", st_ti)
        self.assertNotIn("audio_pin", st_ti)
        self.assertEqual(store.load_waveform(self.folder, st_ti).shape[1], timing.sample_at_frame(28, RATE))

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


if __name__ == "__main__":
    unittest.main()
