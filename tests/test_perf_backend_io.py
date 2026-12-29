"""Regression and correctness tests for backend I/O, caching, RW locking, cancellation, and coalescing."""

import asyncio
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

import av
import numpy as np
import torch
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from h3_continuity import box_checks, bridges, disk_cache, nodes, patches, regeneration, routes, stacks, store, takes, timeline_node, timing, visual_memory  # noqa: E402
from h3_continuity import timeline as rules  # noqa: E402


def _doc(boxes):
    return {"version": 1, "prompt": "", "boxes": boxes}


def _box(box_id, frames=107, prompt="A calm room.", seed=1, cut=False):
    return {"id": box_id, "frames": frames, "prompt": prompt, "seed": seed, "cut": cut,
            "first": "", "last": "", "previews": [], "memory": "off", "memories": [], "dialogue": "cues"}


KNOWN = {"width": 64, "height": 64, "context_frames": 39, "carry_audio": True, "ref_image_size": "match"}


class StoreEdgeAndCacheTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-perf-io-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder)
        box_checks.clear_overlap_cache()
        takes.clear_takes_cache()

    def tearDown(self):
        nodes.wait_full_video(self.folder, 30)
        shutil.rmtree(self.root, ignore_errors=True)

    def _save_seg(self, folder, stem, frames, value, entry):
        toks = timing.tokens_for_frames(frames)
        video = torch.full((1, 24, toks, 4, 4), float(value))
        audio = torch.zeros(1, 32, 2, timing.ticks_for_frames(frames))
        store.save_segment(folder, {**entry, "stem": stem}, video, audio, None)

    def test_load_video_edge_matches_window_and_closes_handle_on_windows(self):
        entry = {"index": 1, "stem": "seg_0001", "frames": 107, "context_frames": 0}
        toks = timing.tokens_for_frames(107)
        video = torch.arange(1 * 24 * toks * 4 * 4, dtype=torch.float32).reshape(1, 24, toks, 4, 4)
        audio = torch.zeros(1, 32, 2, 10)
        store.save_segment(self.folder, entry, video, audio, None)

        ctx_tok = timing.tokens_for_frames(39)
        total_first, head = store.load_video_edge(self.folder, entry, ctx_tok, first=True, return_total=True)
        total_last, tail = store.load_video_edge(self.folder, entry, ctx_tok, first=False, return_total=True)
        self.assertEqual((total_first, total_last), (toks, toks))
        self.assertTrue(torch.equal(head, store.load_video_window(self.folder, entry, 0, ctx_tok)))
        self.assertTrue(torch.equal(tail, store.load_video_window(self.folder, entry, toks - ctx_tok, ctx_tok)))

        # Verify mmap handle is closed immediately so moving on Windows succeeds
        src = os.path.join(self.folder, "seg_0001.safetensors")
        dst = os.path.join(self.folder, "seg_0001_moved.safetensors")
        os.replace(src, dst)
        self.assertTrue(os.path.isfile(dst))

    def test_overlap_cache_hits_and_invalidates_on_external_edit(self):
        boxes = [_box("a", 107, cut=True), _box("b", 102, cut=False)]
        parsed = rules.parse(json.dumps(_doc(boxes)))
        e1 = {"index": 1, "stem": "seg_0001", "frames": 107, "context_frames": 0, "created": "2026-11-06T10:00:00",
              "latent_width": 64, "latent_height": 64, "timeline": {"box": "a"}}
        e2 = {"index": 2, "stem": "seg_0002", "frames": 141, "context_frames": 39, "created": "2026-11-06T10:01:00",
              "latent_width": 64, "latent_height": 64, "timeline": {"box": "b"}}
        self._save_seg(self.folder, "seg_0001", 107, 1.0, e1)
        self._save_seg(self.folder, "seg_0002", 141, 1.0, e2)
        entries = {1: e1, 2: e2}

        # Cold call computes and caches clean match
        self.assertIsNone(box_checks.stale_continuation_problem(self.folder, parsed, 1, e2, entries))

        # Warm call must hit cache without calling store.load_video_edge
        with mock.patch.object(store, "load_video_edge", side_effect=AssertionError("should hit overlap cache")):
            self.assertIsNone(box_checks.stale_continuation_problem(self.folder, parsed, 1, e2, entries))

        # External edit changes seg_0002 latent values (and mtime_ns) -> immediate invalidation!
        time.sleep(0.02)
        self._save_seg(self.folder, "seg_0002", 141, 5.0, e2)
        path2 = os.path.join(self.folder, "seg_0002.safetensors")
        st = os.stat(path2)
        os.utime(path2, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        problem = box_checks.stale_continuation_problem(self.folder, parsed, 1, e2, entries)
        self.assertIsNotNone(problem)
        self.assertEqual(problem["kind"], "stale_continuation")

    def test_status_runs_stale_continuation_at_most_once_per_box(self):
        boxes = [_box("a", 107, cut=True), _box("b", 102, cut=False)]
        parsed = rules.parse(json.dumps(_doc(boxes)))
        e1 = {"index": 1, "stem": "seg_0001", "frames": 107, "context_frames": 0, "created": "2026-11-06T10:00:00",
              "latent_width": 64, "latent_height": 64,
              "timeline": {"box": "a", "layout": rules.layout_key(parsed, 0, 39),
                           "settings": rules.box_settings(True, "t2va", 64, 64, 39, True, "match")}}
        e2 = {"index": 2, "stem": "seg_0002", "frames": 141, "context_frames": 39, "created": "2026-11-06T10:01:00",
              "latent_width": 64, "latent_height": 64,
              "timeline": {"box": "b", "layout": rules.layout_key(parsed, 1, 39),
                           "settings": rules.box_settings(False, "t2va", 64, 64, 39, True, "match")}}
        self._save_seg(self.folder, "seg_0001", 107, 1.0, e1)
        self._save_seg(self.folder, "seg_0002", 141, 1.0, e2)
        store.write_manifest(self.folder, {"version": 1, "name": "seq", "segments": [e1, e2], "takes": []})

        calls = []
        real = box_checks.stale_continuation_problem

        def spy(*args, **kwargs):
            calls.append(args[2])
            return real(*args, **kwargs)

        with mock.patch.object(nodes, "sequences_root", lambda: self.root), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None), \
                mock.patch.object(box_checks, "stale_continuation_problem", spy):
            res = timeline_node.request_status(
                {"name": "seq", "timeline": json.dumps(_doc(boxes)), "settings": KNOWN}, materialize=False)
        self.assertTrue(res["ok"])
        self.assertEqual(calls.count(1), 1, "box 1 stale_continuation_problem must not run twice per status")

    def test_saved_takes_cache_hits_and_invalidates_on_external_edit(self):
        take_dir = os.path.join(self.folder, "takes", "seg_0001_20261106-100000")
        os.makedirs(take_dir)
        entry1 = {"index": 1, "stem": "seg_0001", "frames": 22, "context_frames": 0,
                  "created": "2026-11-06T10:00:00", "timeline": {"box": "a", "seed": 11}}
        self._save_seg(take_dir, "seg_0001", 22, 0.0, entry1)

        first = takes.saved_takes(self.folder)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["entry"]["timeline"]["seed"], 11)

        with mock.patch.object(takes, "safe_open", side_effect=AssertionError("should hit takes entry cache")):
            second = takes.saved_takes(self.folder)
        self.assertEqual(second[0]["entry"]["timeline"]["seed"], 11)

        # External edit updates metadata & file mtime -> cache invalidates immediately
        entry2 = {**entry1, "timeline": {"box": "a", "seed": 99}}
        self._save_seg(take_dir, "seg_0001", 22, 0.0, entry2)
        p = os.path.join(take_dir, "seg_0001.safetensors")
        st = os.stat(p)
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))
        third = takes.saved_takes(self.folder)
        self.assertEqual(third[0]["entry"]["timeline"]["seed"], 99)

    def test_joins_short_circuits_parent_before_loading_latents(self):
        boxes = [_box("a", 107, cut=True), _box("b", 102, cut=False)]
        e1 = {"index": 1, "stem": "seg_0001", "frames": 107, "context_frames": 0, "created": "2026-11-06T10:00:00",
              "latent_width": 64, "latent_height": 64, "timeline": {"box": "a"}}
        e2 = {"index": 2, "stem": "seg_0002", "frames": 141, "context_frames": 39, "created": "2026-11-06T10:01:00",
              "carried_from": "2026-11-06T10:00:00", "latent_width": 64, "latent_height": 64, "timeline": {"box": "b"}}
        self._save_seg(self.folder, "seg_0001", 107, 1.0, e1)
        take_dir = os.path.join(self.folder, "takes", "seg_0002_20261106-100100")
        os.makedirs(take_dir)
        self._save_seg(take_dir, "seg_0002", 141, 9.0, e2)  # mismatched latent, but carried_from matches!
        store.write_manifest(self.folder, {"version": 1, "name": "seq", "segments": [e1], "takes": []})

        with mock.patch.object(nodes, "sequences_root", lambda: self.root):
            seq = takes._Sequence({"name": "seq", "timeline": json.dumps(_doc(boxes)), "settings": KNOWN})
            with mock.patch.object(store, "load_video_edge", side_effect=AssertionError("must short-circuit via _parent")):
                self.assertEqual(takes.joins(seq, 1, take_dir, e2), "")

    def test_joins_memoizes_neighbor_window_across_multiple_takes(self):
        boxes = [_box("a", 107, cut=True), _box("b", 102, cut=False)]
        e1 = {"index": 1, "stem": "seg_0001", "frames": 107, "context_frames": 0, "created": "2026-11-06T10:00:00",
              "latent_width": 64, "latent_height": 64, "timeline": {"box": "a"}}
        self._save_seg(self.folder, "seg_0001", 107, 1.0, e1)
        store.write_manifest(self.folder, {"version": 1, "name": "seq", "segments": [e1], "takes": []})
        take_dirs = []
        for idx in range(3):
            td = os.path.join(self.folder, "takes", f"seg_0002_20261106-100{idx}00")
            os.makedirs(td)
            entry = {"index": 2, "stem": "seg_0002", "frames": 141, "context_frames": 39,
                     "created": f"2026-11-06T10:0{idx}:00", "timeline": {"box": "b", "seed": idx + 1}}
            self._save_seg(td, "seg_0002", 141, 1.0, entry)
            take_dirs.append((td, entry))

        neighbor_loads = 0
        real_edge = store.load_video_edge

        def spy_edge(folder, entry, tokens, first=True, **kw):
            nonlocal neighbor_loads
            if os.path.normcase(folder) == os.path.normcase(self.folder):
                neighbor_loads += 1
            return real_edge(folder, entry, tokens, first=first, **kw)

        with mock.patch.object(nodes, "sequences_root", lambda: self.root), \
                mock.patch.object(store, "load_video_edge", spy_edge):
            seq = takes._Sequence({"name": "seq", "timeline": json.dumps(_doc(boxes)), "settings": KNOWN})
            for td, entry in take_dirs:
                self.assertEqual(takes.joins(seq, 1, td, entry), "")
        self.assertEqual(neighbor_loads, 1, "neighbor edge window should be loaded once across all takes")

    def test_materialize_false_never_writes_manifest(self):
        boxes = [_box("a", 107, cut=True), _box("b", 107, cut=True)]
        e1 = {"index": 1, "stem": "seg_0001", "frames": 107, "context_frames": 0, "created": "2026-11-06T10:00:00",
              "latent_width": 64, "latent_height": 64, "timeline": {"box": "a"}}
        e2 = {"index": 2, "stem": "seg_0002", "frames": 107, "context_frames": 0, "created": "2026-11-06T10:01:00",
              "latent_width": 64, "latent_height": 64, "timeline": {"box": "b"}}
        self._save_seg(self.folder, "seg_0001", 107, 1.0, e1)
        self._save_seg(self.folder, "seg_0002", 107, 1.0, e2)
        store.write_manifest(self.folder, {"version": 1, "name": "seq", "segments": [e1, e2], "takes": []})
        manifest_path = os.path.join(self.folder, store.MANIFEST)
        with open(manifest_path, "rb") as handle:
            before_bytes = handle.read()

        # Reorder boxes so store.align would mutate indices if persisted
        reordered = [boxes[1], boxes[0]]
        with mock.patch.object(nodes, "sequences_root", lambda: self.root), \
                mock.patch.object(store, "write_manifest", side_effect=AssertionError("must not write manifest")):
            res = timeline_node.request_status(
                {"name": "seq", "timeline": json.dumps(_doc(reordered)), "settings": KNOWN}, materialize=False)
        self.assertTrue(res["ok"])
        with open(manifest_path, "rb") as handle:
            self.assertEqual(handle.read(), before_bytes)

    def test_cancellation_short_circuits_status_takes_and_regeneration(self):
        body = {"name": "seq", "timeline": json.dumps(_doc([_box("a", 107, cut=True)])), "settings": KNOWN, "box": "a"}
        cancel = threading.Event()
        cancel.set()
        with mock.patch.object(nodes, "sequences_root", lambda: self.root):
            with self.assertRaises(takes.RequestCancelled):
                takes.status({**body, "follow": True}, cancelled=cancel)
            with self.assertRaises(takes.RequestCancelled):
                takes.listing(body, cancelled=cancel)
            with self.assertRaises(takes.RequestCancelled):
                regeneration.request(body, cancelled=cancel)

    def test_disk_cache_records_cache_and_invalidation(self):
        with mock.patch.object(disk_cache, "cache_root", lambda: self.root):
            ns = "test_ns"
            key = "a" * 64
            _, sidecar = disk_cache.entry_paths(ns, key)
            os.makedirs(os.path.dirname(sidecar), exist_ok=True)
            with open(sidecar, "w", encoding="utf-8") as f:
                json.dump({"version": disk_cache.VERSION, "graph": "g1", "keys": {}}, f)
            recs1 = list(disk_cache.records(ns))
            self.assertEqual(recs1[0]["graph"], "g1")

            with mock.patch("builtins.open", side_effect=AssertionError("should hit sidecar cache")):
                recs2 = list(disk_cache.records(ns))
            self.assertEqual(recs2[0]["graph"], "g1")

            with open(sidecar, "w", encoding="utf-8") as f:
                json.dump({"version": disk_cache.VERSION, "graph": "g2_updated", "keys": {}}, f)
            st = os.stat(sidecar)
            os.utime(sidecar, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))
            recs3 = list(disk_cache.records(ns))
            self.assertEqual(recs3[0]["graph"], "g2_updated")

    def test_disk_cache_closest_difference_bounds_sidecar_reads(self):
        with mock.patch.object(disk_cache, "cache_root", lambda: self.root):
            ns = "bounded_ns"
            for idx in range(80):
                key = f"{idx:02x}" + "e" * 62
                _, sidecar = disk_cache.entry_paths(ns, key)
                os.makedirs(os.path.dirname(sidecar), exist_ok=True)
                with open(sidecar, "w", encoding="utf-8") as f:
                    json.dump({"version": disk_cache.VERSION, "graph": f"g{idx}",
                               "keys": {"key0": {"digest": f"d{idx}", "parts": {}}}}, f)
            probe = {"version": disk_cache.VERSION, "graph": "g_miss",
                     "keys": {"key0": {"digest": "d_miss", "parts": {}}}}
            with mock.patch.object(disk_cache, "_read_sidecar", wraps=disk_cache._read_sidecar) as read_spy:
                disk_cache.closest_difference(ns, probe, limit=12)
            self.assertLessEqual(read_spy.call_count, 12)
            self.assertGreater(read_spy.call_count, 0)

    def test_preloaded_status_reloads_when_manifest_changes_in_gap(self):
        boxes = [_box("a", 107, cut=True)]
        parsed_init = rules.parse(json.dumps(_doc(boxes)))
        e1 = {"index": 1, "stem": "seg_0001", "frames": 107, "context_frames": 0, "created": "2026-11-06T10:00:00",
              "latent_width": 64, "latent_height": 64,
              "timeline": {"box": "a", "prompt": rules.assemble_prompt(parsed_init, 0), "seed": 1,
                           "layout": rules.layout_key(parsed_init, 0, 39),
                           "settings": rules.box_settings(True, "t2va", 64, 64, 39, True, "match")}}
        self._save_seg(self.folder, "seg_0001", 107, 1.0, e1)
        store.write_manifest(self.folder, {"version": 1, "name": "seq", "segments": [e1], "takes": []})
        body = {"name": "seq", "timeline": json.dumps(_doc(boxes)), "settings": KNOWN}

        with mock.patch.object(nodes, "sequences_root", lambda: self.root):
            parsed, folder, known, context = timeline_node.read_request(body)
            manifest = store.load_manifest(folder)
            aligned = store.align(manifest, [b.id for b in parsed.boxes])
            entries = {e["index"]: e for e in manifest["segments"]}
            stale_cache = {}
            is_done, reasons = timeline_node.status_test(parsed, folder, entries, known, context, stale_cache=stale_cache)
            stamp = store.manifest_stamp(folder)
            preloaded = (manifest, is_done, reasons, stale_cache, aligned, stamp)

            # Unchanged manifest: preloaded is reused without calling store.load_manifest again
            with mock.patch.object(store, "load_manifest", side_effect=AssertionError("should reuse preloaded")):
                res_hit = timeline_node._request_status_prepared(
                    "seq", parsed, folder, known, context, materialize=False, preloaded=preloaded)
            self.assertEqual(res_hit["boxes"][0]["status"], "done")

            # Simulate concurrent writer replacing manifest.json (clearing rendered segment) in the gap
            store.write_manifest(folder, {"version": 1, "name": "seq", "segments": [], "takes": []})
            res_fresh_ro = timeline_node._request_status_prepared(
                "seq", parsed, folder, known, context, materialize=False, preloaded=preloaded)
            self.assertEqual(res_fresh_ro["boxes"][0]["status"], "next")

            res_fresh_mat = timeline_node._request_status_prepared(
                "seq", parsed, folder, known, context, materialize=True, preloaded=preloaded)
            self.assertEqual(res_fresh_mat["boxes"][0]["status"], "next")

    def test_status_scans_saved_takes_at_most_once_with_pinned_takes_and_patches(self):
        # 1) When archived takes are referenced via pinned source_take and patches, saved_takes runs at most once.
        for t in range(12):
            tdir = os.path.join(self.folder, "takes", f"seg_{t:04d}_20261106-10{t:02d}00")
            os.makedirs(tdir)
            entry = {
                "index": (t % 4) + 1,
                "stem": f"seg_{t:04d}",
                "frames": 107,
                "context_frames": 0,
                "created": f"2026-11-06T10:00:{t:02d}",
                "latent_width": 64,
                "latent_height": 64,
                "video": {"file": f"seg_{t:04d}.mp4", "frames": 107, "fps": 24},
                "timeline": {"box": f"b{t % 4}", "seed": t + 1},
            }
            self._save_seg(tdir, f"seg_{t:04d}", 107, 1.0, entry)
            with open(os.path.join(tdir, f"seg_{t:04d}.mp4"), "wb") as handle:
                handle.write(b"fake-mp4")

        archived_boxes = []
        for i in range(4):
            box = _box(f"b{i}", 107, cut=True, seed=i + 1)
            box["source_take"] = f"2026-11-06T10:00:{i:02d}"
            box["patches"] = [{
                "id": f"p{i}",
                "kind": "take",
                "in_frame": 0,
                "out_frame": 48,
                "source_take": f"2026-11-06T10:00:{4 + i:02d}",
            }]
            archived_boxes.append(box)
        store.write_manifest(self.folder, {"version": 1, "name": "seq", "segments": [], "takes": []})

        calls = 0
        real_saved_takes = takes.saved_takes

        def spy(*args, **kwargs):
            nonlocal calls
            calls += 1
            return real_saved_takes(*args, **kwargs)

        with mock.patch.object(nodes, "sequences_root", lambda: self.root), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None), \
                mock.patch.object(takes, "saved_takes", spy):
            res = timeline_node.request_status(
                {"name": "seq", "timeline": json.dumps(_doc(archived_boxes)), "settings": KNOWN},
                materialize=False,
            )
        self.assertTrue(res["ok"], res)
        self.assertEqual(calls, 1, "request_status must scan takes/ at most once even with multiple pinned takes & patches")
        self.assertEqual(len(res["boxes"]), 4)
        for box_status in res["boxes"]:
            self.assertEqual(box_status["patches"][0]["status"], "done")

        # 2) When all active/pinned takes live in the manifest, saved_takes must be called ZERO times.
        manifest_segs = []
        manifest_patches = []
        for i in range(4):
            seg_entry = {
                "index": i + 1,
                "stem": f"seg_{i + 1:04d}",
                "frames": 107,
                "context_frames": 0,
                "created": f"2026-11-06T11:00:{i:02d}",
                "latent_width": 64,
                "latent_height": 64,
                "video": {"file": f"seg_{i + 1:04d}.mp4", "frames": 107, "fps": 24},
                "timeline": {"box": f"b{i}", "seed": i + 1},
            }
            self._save_seg(self.folder, seg_entry["stem"], 107, 1.0, seg_entry)
            with open(os.path.join(self.folder, seg_entry["video"]["file"]), "wb") as handle:
                handle.write(b"fake-mp4")
            manifest_segs.append(seg_entry)

            patch_entry = {
                "patch": f"p{i}",
                "stem": f"patch_p{i}",
                "frames": 56,
                "context_frames": 0,
                "created": f"2026-11-06T11:01:{i:02d}",
                "base_take": seg_entry["created"],
                "latent_width": 64,
                "latent_height": 64,
                "video": {"file": f"patch_p{i}.mp4", "frames": 56, "fps": 24},
            }
            self._save_seg(self.folder, patch_entry["stem"], 56, 1.0, patch_entry)
            with open(os.path.join(self.folder, patch_entry["video"]["file"]), "wb") as handle:
                handle.write(b"fake-mp4")
            manifest_patches.append(patch_entry)

        active_boxes = []
        for i in range(4):
            box = _box(f"b{i}", 107, cut=True, seed=i + 1)
            box["source_take"] = f"2026-11-06T11:00:{i:02d}"
            box["patches"] = [{
                "id": f"p{i}",
                "kind": "take",
                "in_frame": 0,
                "out_frame": 48,
                "source_take": f"2026-11-06T11:01:{i:02d}",
            }]
            active_boxes.append(box)
        store.write_manifest(
            self.folder,
            {"version": 1, "name": "seq", "segments": manifest_segs, "patches": manifest_patches, "takes": []},
        )

        calls = 0
        with mock.patch.object(nodes, "sequences_root", lambda: self.root), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None), \
                mock.patch.object(takes, "saved_takes", spy):
            res_active = timeline_node.request_status(
                {"name": "seq", "timeline": json.dumps(_doc(active_boxes)), "settings": KNOWN},
                materialize=False,
            )
        self.assertTrue(res_active["ok"], res_active)
        self.assertEqual(calls, 0, "request_status must not call saved_takes when all referenced takes live in manifest")

    def test_visual_memory_pinned_takes_scan_saved_takes_at_most_once(self):
        # Create archived takes under takes/ referenced by pinned source_take boxes.
        archived_ids = []
        for t in range(12):
            tdir = os.path.join(self.folder, "takes", f"seg_{t:04d}_20261106-10{t:02d}00")
            os.makedirs(tdir)
            created = f"2026-11-06T10:00:{t:02d}"
            archived_ids.append(created)
            entry = {
                "index": (t % 3) + 1,
                "stem": f"seg_{t:04d}",
                "frames": 107,
                "context_frames": 0,
                "created": created,
                "latent_width": 64,
                "latent_height": 64,
                "video": {"file": f"seg_{t:04d}.mp4", "frames": 107, "fps": 24},
                "timeline": {"box": f"b{t % 3}", "seed": t + 1},
            }
            self._save_seg(tdir, f"seg_{t:04d}", 107, 1.0, entry)
            with open(os.path.join(tdir, f"seg_{t:04d}.mp4"), "wb") as handle:
                handle.write(b"fake-mp4")

        boxes = []
        for i in range(3):
            box = _box(f"b{i}", 107, cut=True, seed=i + 1)
            box["source_take"] = archived_ids[i]
            boxes.append(box)
        for j in range(3):
            box = _box(f"c{j}", 107, cut=True, seed=10 + j)
            box["new_scene"] = True
            box["memory"] = "selected"
            box["memories"] = [
                {"box": f"b{k}", "frame": 17, "label": f"ref {k}"}
                for k in range(3)
            ]
            boxes.append(box)

        doc = _doc(boxes)
        parsed = rules.parse(json.dumps(doc))
        settings = rules.box_settings(True, "t2va", 64, 64, 39, True, "match")

        # Save active segments for consumer boxes c0..c2 so status_test runs box_problem -> visual_memory.records.
        manifest_segs = []
        base_manifest = {"version": 1, "name": "seq", "segments": [], "takes": []}
        store.write_manifest(self.folder, base_manifest)
        for j in range(3):
            idx = 3 + j
            recs = visual_memory.records(
                parsed, idx, self.folder, {}, lambda _i, _e: True, 64, 64, manifest=base_manifest
            )
            seg_entry = {
                "index": idx + 1,
                "stem": f"seg_{idx + 1:04d}",
                "frames": 107,
                "context_frames": 0,
                "created": f"2026-11-06T12:00:{j:02d}",
                "latent_width": 64,
                "latent_height": 64,
                "video": {"file": f"seg_{idx + 1:04d}.mp4", "frames": 107, "fps": 24},
                "timeline": {
                    "box": f"c{j}",
                    "prompt": rules.assemble_prompt(parsed, idx),
                    "seed": 10 + j,
                    "layout": rules.layout_key(parsed, idx, 39),
                    "settings": settings,
                    "memories": recs,
                },
            }
            self._save_seg(self.folder, seg_entry["stem"], 107, 1.0, seg_entry)
            with open(os.path.join(self.folder, seg_entry["video"]["file"]), "wb") as handle:
                handle.write(b"fake-mp4")
            manifest_segs.append(seg_entry)

        manifest = {"version": 1, "name": "seq", "segments": manifest_segs, "takes": []}
        store.write_manifest(self.folder, manifest)
        body = {"name": "seq", "timeline": json.dumps(doc), "settings": KNOWN}

        calls = 0
        real_saved_takes = takes.saved_takes

        def spy(*args, **kwargs):
            nonlocal calls
            calls += 1
            return real_saved_takes(*args, **kwargs)

        with mock.patch.object(nodes, "sequences_root", lambda: self.root), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None), \
                mock.patch.object(takes, "saved_takes", spy):
            # 1) Read-only status poll scans takes/ at most once across status_test + _status.
            calls = 0
            res_ro = timeline_node.request_status(body, materialize=False)
            self.assertTrue(res_ro["ok"], res_ro)
            self.assertEqual(calls, 1, "request_status(materialize=False) must scan takes/ at most once")

            # 2) Materializing status poll (read-lock path) scans takes/ at most once.
            with mock.patch.object(stacks, "inspect", lambda f, p, m, c, partial=False, take_index=None: (m, [], False)):
                calls = 0
                res_mat = timeline_node.request_status(body, materialize=True, materialize_video=False)
                self.assertTrue(res_mat["ok"], res_mat)
                self.assertEqual(calls, 1, "request_status(materialize=True) must scan takes/ at most once on read lock")

                # 3) takes.status with follow=True reuses Sequence.take_index and scans takes/ at most once.
                calls = 0
                res_follow = takes.status({**body, "follow": True})
                self.assertTrue(res_follow["ok"], res_follow)
                self.assertEqual(calls, 1, "takes.status(follow=True) must scan takes/ at most once")

            # 4) Write-lock fallback constructs a fresh TakeIndex inside the exclusive sequence_lock.
            seen_indices = []
            real_status_test = timeline_node.status_test

            def spy_status_test(*a, **kw):
                seen_indices.append(kw.get("take_index"))
                return real_status_test(*a, **kw)

            with mock.patch.object(stacks, "inspect", lambda f, p, m, c, partial=False, take_index=None: (m, [], True)), \
                    mock.patch.object(stacks, "substitute", lambda f, p, m, c, crf=16, partial=False, make=True, take_index=None: (m, [])), \
                    mock.patch.object(timeline_node, "status_test", spy_status_test):
                res_wr = timeline_node.request_status(body, materialize=True, materialize_video=False)
                self.assertTrue(res_wr["ok"], res_wr)
                self.assertEqual(len(seen_indices), 2)
                self.assertIsNot(seen_indices[0], seen_indices[1], "write-lock path must construct a fresh TakeIndex")

            # 5) Sequence.reload creates a fresh TakeIndex and box_fit reuses it.
            calls = 0
            seq = takes._Sequence(body)
            first_index = seq.take_index
            self.assertIsInstance(first_index, stacks.TakeIndex)
            for j in range(3):
                self.assertTrue(seq.done(3 + j))
                why = takes.box_fit(seq, 3 + j, {"folder": "", "entry": manifest_segs[j]})
                self.assertEqual(why, "")
            self.assertEqual(calls, 1, "Sequence status and box_fit checks must scan takes/ at most once")
            seq.reload()
            self.assertIsNot(seq.take_index, first_index, "Sequence.reload must refresh take_index")

            # 6) Execution-style pass: shared TakeIndex + manifest across records, load, and load_pixels.
            calls = 0
            shared_ti = stacks.TakeIndex(self.folder)
            by_index = {e["index"]: e for e in manifest_segs}
            with mock.patch.object(store, "load_manifest", side_effect=AssertionError("must reuse provided manifest")):
                for j in range(3):
                    recs = visual_memory.records(
                        parsed, 3 + j, self.folder, by_index, lambda _i, _e: True, 64, 64,
                        manifest=manifest, take_index=shared_ti,
                    )
                    windows = visual_memory.load(
                        self.folder, by_index, recs, manifest=manifest, take_index=shared_ti,
                    )
                    pixels = visual_memory.load_pixels(
                        self.folder, by_index, recs, manifest=manifest, take_index=shared_ti,
                    )
                    self.assertEqual(len(recs), 3)
                    self.assertEqual(len(windows), 3)
                    self.assertEqual(len(pixels), 3)
            self.assertEqual(calls, 1, "visual_memory records/load/load_pixels with shared TakeIndex must scan once")

            # 7) Standalone calls without take_index still scan at most once per call.
            calls = 0
            recs = visual_memory.records(parsed, 3, self.folder, by_index, lambda _i, _e: True, 64, 64)
            self.assertEqual(calls, 1, "standalone visual_memory.records must scan takes/ at most once")
            calls = 0
            visual_memory.load(self.folder, by_index, recs)
            self.assertEqual(calls, 1, "standalone visual_memory.load must scan takes/ at most once")
            calls = 0
            visual_memory.load_pixels(self.folder, by_index, recs)
            self.assertEqual(calls, 1, "standalone visual_memory.load_pixels must scan takes/ at most once")

    def test_follow_scans_saved_takes_once_and_preserves_order(self):
        boxes = [_box("a", 107, cut=True, seed=10), _box("b", 107, cut=True, seed=20)]
        doc = {
            "version": 1,
            "prompt": "",
            "boxes": boxes,
            "bridges": [{"before": "b", "frames": 29, "prompt": "Bridge prompt.", "seed": 30}],
        }
        parsed = rules.parse(json.dumps(doc))
        old_doc = {
            "version": 1,
            "prompt": "",
            "boxes": [_box("a", 107, cut=True, seed=1), _box("b", 107, cut=True, seed=2)],
            "bridges": [{"before": "b", "frames": 29, "prompt": "Bridge prompt.", "seed": 30}],
        }
        parsed_old = rules.parse(json.dumps(old_doc))
        settings_a = rules.box_settings(True, "t2va", 64, 64, 39, True, "match")
        settings_b = rules.box_settings(True, "t2va", 64, 64, 39, True, "match")

        # Active segments have outdated seeds (1 and 2); matching takes (seeds 10 and 20) live under takes/.
        cur_a = {
            "index": 1, "stem": "seg_0001", "frames": 107, "context_frames": 0,
            "created": "2026-11-06T09:00:00", "latent_width": 64, "latent_height": 64,
            "video": {"file": "seg_0001.mp4", "frames": 107, "fps": 24},
            "timeline": {"box": "a", "prompt": rules.assemble_prompt(parsed_old, 0), "seed": 1,
                         "layout": rules.layout_key(parsed_old, 0, 39), "settings": settings_a},
        }
        cur_b = {
            "index": 2, "stem": "seg_0002", "frames": 107, "context_frames": 0,
            "created": "2026-11-06T09:01:00", "latent_width": 64, "latent_height": 64,
            "video": {"file": "seg_0002.mp4", "frames": 107, "fps": 24},
            "timeline": {"box": "b", "prompt": rules.assemble_prompt(parsed_old, 1), "seed": 2,
                         "layout": rules.layout_key(parsed_old, 1, 39), "settings": settings_b},
        }
        self._save_seg(self.folder, "seg_0001", 107, 1.0, cur_a)
        self._save_seg(self.folder, "seg_0002", 107, 1.0, cur_b)
        for fname in ("seg_0001.mp4", "seg_0002.mp4"):
            with open(os.path.join(self.folder, fname), "wb") as handle:
                handle.write(b"fake-mp4")

        take_a_dir = os.path.join(self.folder, "takes", "seg_0001_20261106-100000")
        take_b_dir = os.path.join(self.folder, "takes", "seg_0002_20261106-100100")
        take_br_dir = os.path.join(self.folder, "takes", "bridge@b_20261106-100200")
        extra_dir = os.path.join(self.folder, "takes", "seg_0001_20261106-080000")
        for d in (take_a_dir, take_b_dir, take_br_dir, extra_dir):
            os.makedirs(d)

        saved_a = {
            "index": 1, "stem": "seg_0001", "frames": 107, "context_frames": 0,
            "created": "2026-11-06T10:00:00", "latent_width": 64, "latent_height": 64,
            "video": {"file": "seg_0001.mp4", "frames": 107, "fps": 24},
            "timeline": {"box": "a", "prompt": rules.assemble_prompt(parsed, 0), "seed": 10,
                         "layout": rules.layout_key(parsed, 0, 39), "settings": settings_a},
        }
        saved_b = {
            "index": 2, "stem": "seg_0002", "frames": 107, "context_frames": 0,
            "created": "2026-11-06T10:01:00", "latent_width": 64, "latent_height": 64,
            "video": {"file": "seg_0002.mp4", "frames": 107, "fps": 24},
            "timeline": {"box": "b", "prompt": rules.assemble_prompt(parsed, 1), "seed": 20,
                         "layout": rules.layout_key(parsed, 1, 39), "settings": settings_b},
        }
        bridge_known = bridges.settings(64, 64, 39, True, audio_context_frames=0)
        bridge_key = bridges.key(parsed, parsed.bridges[0], bridge_known)
        saved_br = {
            "box": "b", "stem": bridges.stem("b"), "frames": 29 + 2 * 39, "context_frames": 39,
            "created": "2026-11-06T10:02:00", "latent_width": 64, "latent_height": 64,
            "video": {"file": f"{bridges.stem('b')}.mp4", "frames": 29 + 2 * 39, "fps": 24},
            "bridge_key": bridge_key,
            "timeline": {"bridge": "b", "seed": 30},
        }
        extra_a = {
            "index": 1, "stem": "seg_0001", "frames": 107, "context_frames": 0,
            "created": "2026-11-06T08:00:00", "latent_width": 64, "latent_height": 64,
            "video": {"file": "seg_0001.mp4", "frames": 107, "fps": 24},
            "timeline": {"box": "a", "prompt": rules.assemble_prompt(parsed, 0), "seed": 999,
                         "layout": rules.layout_key(parsed, 0, 39), "settings": settings_a},
        }
        self._save_seg(take_a_dir, "seg_0001", 107, 2.0, saved_a)
        self._save_seg(take_b_dir, "seg_0002", 107, 2.0, saved_b)
        self._save_seg(take_br_dir, bridges.stem("b"), 29 + 2 * 39, 2.0, saved_br)
        self._save_seg(extra_dir, "seg_0001", 107, 3.0, extra_a)
        for dest, fname in (
            (take_a_dir, "seg_0001.mp4"),
            (take_b_dir, "seg_0002.mp4"),
            (take_br_dir, f"{bridges.stem('b')}.mp4"),
            (extra_dir, "seg_0001.mp4"),
        ):
            with open(os.path.join(dest, fname), "wb") as handle:
                handle.write(b"fake-mp4")
        store.write_manifest(self.folder, {"version": 1, "name": "seq", "segments": [cur_a, cur_b], "takes": []})

        body = {"name": "seq", "timeline": json.dumps(doc), "settings": KNOWN}
        calls = 0
        real_saved_takes = takes.saved_takes

        def spy(*args, **kwargs):
            nonlocal calls
            calls += 1
            return real_saved_takes(*args, **kwargs)

        with mock.patch.object(nodes, "sequences_root", lambda: self.root), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None), \
                mock.patch.object(takes, "saved_takes", spy), \
                mock.patch.object(bridges, "reason", lambda *a, **k: ""):
            seq = takes._Sequence(body)
            followed = takes._follow_sequence(seq)

        self.assertEqual(calls, 1, "_follow_sequence must scan takes/ only once across multiple box and bridge put-backs")
        self.assertEqual(
            followed,
            [
                {"box": "a", "created": "2026-11-06T10:00:00"},
                {"box": "b", "created": "2026-11-06T10:01:00"},
                {"bridge": "b", "created": "2026-11-06T10:02:00"},
            ],
        )
        # Incremental sequence.saved order and contents must match a fresh saved_takes scan identically.
        fresh = real_saved_takes(self.folder)
        self.assertEqual(seq.saved, fresh)

        # Also verify public takes.follow() entry point scans takes/ once when switching back to seeds 1 and 2.
        calls = 0
        back_doc = {
            "version": 1,
            "prompt": "",
            "boxes": [_box("a", 107, cut=True, seed=1), _box("b", 107, cut=True, seed=2)],
            "bridges": [{"before": "b", "frames": 29, "prompt": "Bridge prompt.", "seed": 30}],
        }
        back_body = {"name": "seq", "timeline": json.dumps(back_doc), "settings": KNOWN}
        with mock.patch.object(nodes, "sequences_root", lambda: self.root), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None), \
                mock.patch.object(takes, "saved_takes", spy), \
                mock.patch.object(bridges, "reason", lambda *a, **k: ""):
            followed_back = takes.follow(back_body)
        self.assertEqual(calls, 1, "takes.follow must scan takes/ once across multiple put-backs")
        self.assertEqual(
            followed_back,
            [
                {"box": "a", "created": "2026-11-06T09:00:00"},
                {"box": "b", "created": "2026-11-06T09:01:00"},
            ],
        )

        # Fallback: if incremental folder scan raises OSError, reload resets _saved to None for a full rescan.
        fresh_after = real_saved_takes(self.folder)
        with mock.patch.object(takes, "_scan_take_folder", side_effect=OSError("disk error")):
            seq.reload(removed_folder="takes/nonexistent", added_folders=["takes/missing"])
        self.assertIsNone(seq._saved)
        self.assertIsNone(seq._by_target)
        self.assertEqual(seq.saved, fresh_after)

    def test_take_index_tie_breaking_matches_linear_scan(self):
        dup_created = "2026-11-06T10:00:00"
        folders = [
            "seg_0001_20261106-100000",
            "seg_0001_20261106-100000-2",
            "seg_0001_20261106-100000-3",
        ]
        for idx, name in enumerate(folders):
            tdir = os.path.join(self.folder, "takes", name)
            os.makedirs(tdir)
            entry = {
                "index": 1,
                "stem": "seg_0001",
                "frames": 22,
                "context_frames": 0,
                "created": dup_created,
                "timeline": {"box": "a", "seed": idx + 1},
            }
            self._save_seg(tdir, "seg_0001", 22, float(idx), entry)

        manifest = {"version": 1, "name": "seq", "segments": [], "takes": []}
        linear = stacks._find_take_by_created(self.folder, manifest, dup_created)
        self.assertIsNotNone(linear)
        self.assertTrue(linear[0].endswith("seg_0001_20261106-100000-3"))

        calls = 0
        real_saved_takes = takes.saved_takes

        def spy(*args, **kwargs):
            nonlocal calls
            calls += 1
            return real_saved_takes(*args, **kwargs)

        with mock.patch.object(takes, "saved_takes", spy):
            idx = stacks.TakeIndex(self.folder)
            indexed1 = stacks._find_take_by_created(self.folder, manifest, dup_created, take_index=idx)
            indexed2 = stacks._find_take_by_created(self.folder, manifest, dup_created, take_index=idx)
            missing = stacks._find_take_by_created(self.folder, manifest, "2026-11-06T99:99:99", take_index=idx)
        self.assertEqual(calls, 1)
        self.assertEqual(indexed1, linear)
        self.assertEqual(indexed2, linear)
        self.assertIsNone(missing)

        box = _box("a", 107, cut=True)
        box["source_take"] = dup_created
        parsed = rules.parse(json.dumps(_doc([box])))
        linear_base = patches._find_base_entry(parsed, 0, self.folder, manifest)
        indexed_base = patches._find_base_entry(parsed, 0, self.folder, manifest, take_index=idx)
        self.assertEqual(indexed_base, linear_base)
        self.assertEqual(indexed_base["timeline"]["seed"], 3)


class SequenceRWLockTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-rwlock-")
        self.seq_a = os.path.join(self.root, "seq_a")
        self.seq_b = os.path.join(self.root, "seq_b")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_concurrent_readers_on_same_sequence_do_not_serialize(self):
        barrier = threading.Barrier(2, timeout=5)
        errors = []

        def reader():
            try:
                with nodes.sequence_read_lock(self.seq_a):
                    barrier.wait()
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=reader)
        t2 = threading.Thread(target=reader)
        t1.start(); t2.start()
        t1.join(5); t2.join(5)
        self.assertEqual(errors, [])

    def test_writers_on_different_sequences_do_not_serialize(self):
        barrier = threading.Barrier(2, timeout=5)
        errors = []

        def writer(folder):
            try:
                with nodes.sequence_lock(folder):
                    barrier.wait()
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=writer, args=(self.seq_a,))
        t2 = threading.Thread(target=writer, args=(self.seq_b,))
        t1.start(); t2.start()
        t1.join(5); t2.join(5)
        self.assertEqual(errors, [])

    def test_write_lock_excludes_readers_and_reenters_safely(self):
        writer_holding = threading.Event()
        release_writer = threading.Event()
        reader_entered = threading.Event()

        def writer():
            with nodes.sequence_lock(self.seq_a):
                with nodes.sequence_lock(self.seq_a):  # reentrant write
                    with nodes.sequence_read_lock(self.seq_a):  # writer -> read reentrancy
                        writer_holding.set()
                        release_writer.wait(5)

        def reader():
            writer_holding.wait(5)
            with nodes.sequence_read_lock(self.seq_a):
                reader_entered.set()

        tw = threading.Thread(target=writer)
        tr = threading.Thread(target=reader)
        tw.start(); tr.start()
        self.assertTrue(writer_holding.wait(5))
        self.assertFalse(reader_entered.wait(0.08), "reader must block while writer holds sequence_lock")
        release_writer.set()
        self.assertTrue(reader_entered.wait(5))
        tw.join(5); tr.join(5)

    def test_regeneration_releases_sequence_lock_before_editor_fingerprint(self):
        os.makedirs(self.seq_a)
        boxes = [_box("a", 107, cut=True), _box("b", 102, cut=False)]
        e1 = {"index": 1, "stem": "seg_0001", "frames": 107, "context_frames": 0, "created": "2026-11-06T10:00:00",
              "latent_width": 64, "latent_height": 64, "timeline": {"box": "a"}}
        e2 = {"index": 2, "stem": "seg_0002", "frames": 141, "context_frames": 0, "created": "2026-11-06T10:01:00",
              "latent_width": 64, "latent_height": 64, "timeline": {"box": "b"}}
        store.write_manifest(self.seq_a, {"version": 1, "name": "seq_a", "segments": [e1, e2], "takes": []})

        lock_was_free = []

        def check_editor_fp(editor, box_id):
            # If sequence_read_lock were still held on this thread, a background writer could not acquire write lock.
            acquired = threading.Event()

            def try_write():
                with nodes.sequence_lock(self.seq_a):
                    acquired.set()

            t = threading.Thread(target=try_write)
            t.start()
            t.join(2)
            lock_was_free.append(acquired.is_set())
            return "fp_ok"

        with mock.patch.object(nodes, "sequences_root", lambda: self.root), \
                mock.patch.object(regeneration, "_editor_fingerprint", check_editor_fp):
            res = regeneration.request({
                "name": "seq_a", "timeline": json.dumps(_doc(boxes)),
                "settings": KNOWN, "box": "a", "rebuild": True, "editor": {"graph": "g", "node": "1"},
            })
        self.assertTrue(res["ok"], res)
        self.assertEqual(lock_was_free, [True])


class RoutesSingleFlightAndCancelTest(unittest.IsolatedAsyncioTestCase):
    async def test_single_flight_coalesces_concurrent_identical_status_and_does_not_cache_after(self):
        started = threading.Event()
        release = threading.Event()
        calls = 0
        lock = threading.Lock()

        def fake_status(body, *, cancelled=None):
            nonlocal calls
            with lock:
                calls += 1
                num = calls
            started.set()
            release.wait(5)
            return {"ok": True, "call": num}

        app = web.Application()
        app.router.add_post(routes.STATUS_ROUTE, routes.timeline_status)
        body = {"name": "seq", "timeline": "{}", "settings": {}}
        with mock.patch.object(takes, "status", fake_status):
            async with TestServer(app) as server:
                async with TestClient(server) as client:
                    t1 = asyncio.create_task(client.post(routes.STATUS_ROUTE, json=body))
                    await asyncio.to_thread(started.wait, 5)
                    t2 = asyncio.create_task(client.post(routes.STATUS_ROUTE, json=body))
                    loop = asyncio.get_running_loop()
                    deadline = loop.time() + 5.0
                    while loop.time() < deadline:
                        entries = routes._INFLIGHT_BY_LOOP.get(loop, {})
                        if any(e.waiters >= 2 for e in entries.values()) or calls >= 2:
                            break
                        await asyncio.sleep(0.005)
                    release.set()
                    r1, r2 = await asyncio.gather(t1, t2)
                    d1, d2 = await r1.json(), await r2.json()
                    self.assertEqual(calls, 1, "concurrent identical status requests should coalesce")
                    self.assertEqual(d1, {"ok": True, "call": 1})
                    self.assertEqual(d2, {"ok": True, "call": 1})

                    # Sequential call after completion must NOT return stale cached result
                    r3 = await client.post(routes.STATUS_ROUTE, json=body)
                    d3 = await r3.json()
                    self.assertEqual(calls, 2)
                    self.assertEqual(d3, {"ok": True, "call": 2})

    async def test_single_flight_refcounted_cancellation_signals_worker(self):
        started = threading.Event()
        saw_cancel = threading.Event()

        def fake_listing(body, *, cancelled=None):
            started.set()
            if cancelled.wait(5):
                saw_cancel.set()
                raise takes.RequestCancelled()
            return {"ok": True}

        body = {"name": "seq", "timeline": "{}", "box": "a"}
        with mock.patch.object(takes, "listing", fake_listing):
            task = asyncio.create_task(routes._single_flight("takes", body, routes._SEQUENCE_EXECUTOR, takes.listing))
            await asyncio.to_thread(started.wait, 5)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertTrue(await asyncio.to_thread(saw_cancel.wait, 5), "cancelling last waiter must set cancelled event")

    async def test_fast_executor_not_starved_by_sequence_executor(self):
        # Saturate all _SEQUENCE_EXECUTOR workers, verify bible on _FAST_EXECUTOR still finishes fast.
        workers = routes._SEQUENCE_EXECUTOR._max_workers
        release = threading.Event()
        entered = threading.Barrier(workers, timeout=5)

        def block_seq(body, *, cancelled=None):
            try:
                entered.wait()
            except threading.BrokenBarrierError:
                pass
            release.wait(5)
            return {"ok": True}

        app = web.Application()
        app.router.add_post(routes.STATUS_ROUTE, routes.timeline_status)
        app.router.add_post(routes.BIBLE_ROUTE, routes.timeline_bible)
        try:
            with mock.patch.object(takes, "status", block_seq):
                async with TestServer(app) as server:
                    async with TestClient(server) as client:
                        blockers = [
                            asyncio.create_task(client.post(routes.STATUS_ROUTE, json={"name": f"s{i}", "timeline": "{}"}))
                            for i in range(workers)
                        ]
                        try:
                            await asyncio.sleep(0.1)
                            t0 = time.perf_counter()
                            resp = await client.post(routes.BIBLE_ROUTE, json={"action": "status", "timeline": _doc([])})
                            elapsed = time.perf_counter() - t0
                            data = await resp.json()
                            self.assertTrue(data["ok"])
                            self.assertLess(elapsed, 2.5, "bible route should not starve behind 5s saturated sequence executor")
                        finally:
                            release.set()
                            await asyncio.gather(*blockers, return_exceptions=True)
        finally:
            release.set()


class StackFreshnessReadLockTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="h3c-stack-rwlock-")
        self.folder = os.path.join(self.root, "seq")
        os.makedirs(self.folder)
        box_checks.clear_overlap_cache()
        takes.clear_takes_cache()

    def tearDown(self):
        nodes.wait_full_video(self.folder, 30)
        shutil.rmtree(self.root, ignore_errors=True)

    def _write_mp4(self, filename, frames=107, fps=24, width=64, height=64, shade=120):
        path = os.path.join(self.folder, filename)
        with av.open(path, mode="w") as container:
            stream = container.add_stream("libx264", rate=fps)
            stream.width = width
            stream.height = height
            stream.pix_fmt = "yuv420p"
            arr = np.full((height, width, 3), shade, dtype=np.uint8)
            for _ in range(frames):
                frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
                for pkt in stream.encode(frame):
                    container.mux(pkt)
            for pkt in stream.encode(None):
                container.mux(pkt)
        return {"file": filename, "fps": fps, "width": width, "height": height, "frames": frames}

    def _save_seg(self, stem, frames, entry):
        toks = timing.tokens_for_frames(frames)
        video = torch.full((1, 24, toks, 4, 4), 1.0)
        audio = torch.zeros(1, 32, 2, timing.ticks_for_frames(frames))
        store.save_segment(self.folder, {**entry, "stem": stem}, video, audio, None)

    def _make_edited_timeline(self, *, with_layer=False):
        box_a = {**_box("a", 107, cut=True), "trim_in": 4, "trim_out": 90}
        box_b = _box("b", 107, cut=True)
        doc = _doc([box_a, box_b])
        if with_layer:
            doc["layers"] = {"b": [{"id": "l1", "prompt": "Alternate angle.", "seed": 7}]}
            doc["switches"] = {"b": {"cuts": [{"at": 40, "to": "l1", "fade": 0}], "sound": "screen"}}
        parsed = rules.parse(json.dumps(doc))
        e1 = {
            "index": 1, "stem": "seg_0001", "frames": 107, "context_frames": 0,
            "created": "2026-11-06T10:00:00", "latent_width": 64, "latent_height": 64,
            "video": self._write_mp4("seg_0001.mp4", frames=107, shade=100),
            "timeline": {
                "box": "a", "prompt": rules.assemble_prompt(parsed, 0), "seed": 1,
                "layout": rules.layout_key(parsed, 0, 39),
                "settings": rules.box_settings(True, "t2va", 64, 64, 39, True, "match"),
            },
        }
        e2 = {
            "index": 2, "stem": "seg_0002", "frames": 107, "context_frames": 0,
            "created": "2026-11-06T10:01:00", "latent_width": 64, "latent_height": 64,
            "video": self._write_mp4("seg_0002.mp4", frames=107, shade=140),
            "timeline": {
                "box": "b", "prompt": rules.assemble_prompt(parsed, 1), "seed": 1,
                "layout": rules.layout_key(parsed, 1, 39),
                "settings": rules.box_settings(True, "t2va", 64, 64, 39, True, "match"),
            },
        }
        self._save_seg("seg_0001", 107, e1)
        self._save_seg("seg_0002", 107, e2)
        manifest = {"version": 1, "name": "seq", "segments": [e1, e2], "takes": []}
        if with_layer:
            l1 = {
                "layer": "l1", "stem": "layer_l1", "frames": 107, "context_frames": 0,
                "created": "2026-11-06T10:02:00", "latent_width": 64, "latent_height": 64,
                "video": self._write_mp4("layer_l1.mp4", frames=107, shade=200),
                "timeline": {"box": "b", "layer": "l1", "prompt": "Alternate angle.", "seed": 7},
            }
            self._save_seg("layer_l1", 107, l1)
            manifest["layers"] = [l1]
        store.write_manifest(self.folder, manifest)
        # Materialize stacks once so steady state has fresh stack@<clip_id> artifacts on disk.
        stacks.substitute(self.folder, parsed, manifest, len(parsed.boxes), 16, partial=True, make=True)
        body = {"name": "seq", "timeline": json.dumps(doc), "settings": KNOWN}
        return doc, parsed, manifest, body

    def test_steady_state_status_with_fresh_stacks_stays_on_read_lock(self):
        _, parsed, _, body = self._make_edited_timeline(with_layer=True)
        load_calls = 0
        status_test_calls = 0
        real_load = store.load_manifest
        real_status_test = timeline_node.status_test

        def spy_load(*a, **kw):
            nonlocal load_calls
            load_calls += 1
            return real_load(*a, **kw)

        def spy_status_test(*a, **kw):
            nonlocal status_test_calls
            status_test_calls += 1
            return real_status_test(*a, **kw)

        with mock.patch.object(nodes, "sequences_root", lambda: self.root), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None), \
                mock.patch.object(nodes, "sequence_lock", side_effect=AssertionError("must not acquire exclusive sequence_lock")), \
                mock.patch.object(stacks, "build", side_effect=AssertionError("must not rebuild fresh stacks")), \
                mock.patch.object(store, "write_manifest", side_effect=AssertionError("must not write manifest")), \
                mock.patch.object(store, "load_manifest", spy_load), \
                mock.patch.object(timeline_node, "status_test", spy_status_test):
            res_takes = takes.status(body)
            self.assertTrue(res_takes["ok"], res_takes)
            self.assertEqual(load_calls, 1)
            self.assertEqual(status_test_calls, 1)

            load_calls = 0
            status_test_calls = 0
            prepared = timeline_node.read_request(body)
            res_prep = timeline_node._request_status_prepared(
                "seq", *prepared, materialize=True, materialize_video=False)
            self.assertTrue(res_prep["ok"], res_prep)
            self.assertEqual(load_calls, 1)
            self.assertEqual(status_test_calls, 1)

    def test_stale_or_deleted_stack_upgrades_to_write_lock_and_rebuilds(self):
        _, parsed, manifest, body = self._make_edited_timeline(with_layer=False)
        stack_stem = stacks.stem("a")
        stack_mp4 = os.path.join(self.folder, stack_stem + ".mp4")
        self.assertTrue(os.path.isfile(stack_mp4))
        os.remove(stack_mp4)

        write_lock_calls = 0
        build_calls = 0
        real_write_lock = nodes.sequence_lock
        real_build = stacks.build

        def spy_write_lock(*a, **kw):
            nonlocal write_lock_calls
            write_lock_calls += 1
            return real_write_lock(*a, **kw)

        def spy_build(*a, **kw):
            nonlocal build_calls
            build_calls += 1
            return real_build(*a, **kw)

        with mock.patch.object(nodes, "sequences_root", lambda: self.root), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None), \
                mock.patch.object(nodes, "sequence_lock", spy_write_lock), \
                mock.patch.object(stacks, "build", spy_build):
            prepared = timeline_node.read_request(body)
            res = timeline_node._request_status_prepared(
                "seq", *prepared, materialize=True, materialize_video=False)
            self.assertTrue(res["ok"], res)
            self.assertEqual(write_lock_calls, 1, "missing stack must upgrade to sequence_lock")
            self.assertEqual(build_calls, 1, "missing stack must rebuild synchronously")
            self.assertTrue(os.path.isfile(stack_mp4))
            self.assertIsNotNone(stacks.current(self.folder, parsed, 0, manifest["segments"][0], manifest=manifest))

            # Subsequent poll with the freshly rebuilt stack stays on sequence_read_lock.
            write_lock_calls = 0
            build_calls = 0
            res2 = timeline_node._request_status_prepared(
                "seq", *prepared, materialize=True, materialize_video=False)
            self.assertTrue(res2["ok"], res2)
            self.assertEqual(write_lock_calls, 0)
            self.assertEqual(build_calls, 0)

    def test_materialize_video_true_with_fresh_stacks_and_full_video_stays_on_read_lock(self):
        _, parsed, manifest, body = self._make_edited_timeline(with_layer=True)
        # Build the full video once so manifest['full_video'] matches the stack-substituted view.
        view, _ = stacks.substitute(self.folder, parsed, manifest, len(parsed.boxes), 16, partial=True, make=False)
        joined = {**view, "segments": store.placed(view, len(parsed.boxes))}
        full_mp4 = "full_video.mp4"
        self._write_mp4(full_mp4, frames=193)
        fp = store.full_video_fingerprint(self.folder, joined, [], [], blend_seams=True, loop_trim=False)
        manifest["full_video"] = {"file": full_mp4, "sources": fp}
        store.write_manifest(self.folder, manifest)

        with mock.patch.object(nodes, "sequences_root", lambda: self.root), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None), \
                mock.patch.object(nodes, "sequence_lock", side_effect=AssertionError("fresh stacks + fresh full video must stay on read lock")), \
                mock.patch.object(nodes, "rebuild_full_video", side_effect=AssertionError("must not rebuild fresh full video")), \
                mock.patch.object(stacks, "build", side_effect=AssertionError("must not rebuild fresh stacks")):
            prepared = timeline_node.read_request(body)
            res = timeline_node._request_status_prepared(
                "seq", *prepared, materialize=True, materialize_video=True)
            self.assertTrue(res["ok"], res)
            self.assertIsNotNone(res.get("full_video"))

    def test_concurrent_readers_do_not_block_during_steady_state_edited_status_poll(self):
        _, _, _, body = self._make_edited_timeline(with_layer=True)
        reader_holding = threading.Event()
        release_reader = threading.Event()
        poll_done = threading.Event()
        second_reader_entered = threading.Event()
        errors = []

        def hold_read_lock():
            try:
                with nodes.sequence_read_lock(self.folder):
                    reader_holding.set()
                    release_reader.wait(5)
            except Exception as exc:
                errors.append(exc)

        def run_status_poll():
            try:
                self.assertTrue(reader_holding.wait(5))
                with mock.patch.object(nodes, "sequences_root", lambda: self.root), \
                        mock.patch("h3_continuity.timeline_api.service.authorize_sequence", lambda *a, **k: None):
                    res = takes.status(body)
                    self.assertTrue(res["ok"], res)
                poll_done.set()
            except Exception as exc:
                errors.append(exc)

        def second_reader():
            try:
                self.assertTrue(poll_done.wait(5))
                with nodes.sequence_read_lock(self.folder):
                    second_reader_entered.set()
            except Exception as exc:
                errors.append(exc)

        t_hold = threading.Thread(target=hold_read_lock)
        t_poll = threading.Thread(target=run_status_poll)
        t_r2 = threading.Thread(target=second_reader)
        t_hold.start()
        t_poll.start()
        t_r2.start()
        try:
            # If takes.status tried to upgrade to sequence_lock while t_hold holds sequence_read_lock,
            # it would deadlock/block until release_reader is set and fail this wait.
            self.assertTrue(poll_done.wait(2.0), "steady-state status poll must complete without waiting on concurrent reader")
            self.assertTrue(second_reader_entered.wait(2.0), "concurrent reader must not be blocked by writer-preference stall")
        finally:
            release_reader.set()
            t_hold.join(5)
            t_poll.join(5)
            t_r2.join(5)
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
