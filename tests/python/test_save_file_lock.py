"""A take another program has open never costs a finished render: H3 Save Segment writes the new take first, and
the earlier take reaches takes/ by copy, or once its files are free. Each case runs against what Windows does to an
open file, simulated everywhere and with real handles on Windows."""

import contextlib
import datetime
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import torch

from h3_continuity import latents, nodes, store, takes, timing

NOW = datetime.datetime(2026, 12, 18, 12, 0, 0)
IN_USE = "The process cannot access the file because it is being used by another process"


class Simulated:
    """No rename and no delete of an open file and, when its program shares nothing, no read either."""

    @contextlib.contextmanager
    def in_use(self, path, readable=True):
        held = os.path.normcase(os.path.abspath(path))

        def refusing(real, count):
            def call(*args, **kwargs):
                if any(os.path.normcase(os.path.abspath(name)) == held for name in args[:count]):
                    raise PermissionError(13, IN_USE, path, 32)
                return real(*args, **kwargs)
            return call

        with mock.patch.object(os, "replace", refusing(os.replace, 2)), \
                mock.patch.object(os, "remove", refusing(os.remove, 1)), \
                mock.patch.object(shutil, "copy2", shutil.copy2 if readable else refusing(shutil.copy2, 1)):
            yield


class Windows:
    """The handle a web server or a player holds: others may read and write, or nothing at all."""

    @contextlib.contextmanager
    def in_use(self, path, readable=True):
        import _winapi
        if readable:
            with open(path, "rb"):
                yield
            return
        handle = _winapi.CreateFile(path, _winapi.GENERIC_READ, 0, _winapi.NULL, _winapi.OPEN_EXISTING, 0, _winapi.NULL)
        try:
            yield
        finally:
            _winapi.CloseHandle(handle)


class Cases:
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="h3c-lock-")
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        patcher = mock.patch.object(time, "sleep")  # the retries of a rename need no real wait here
        patcher.start()
        self.addCleanup(patcher.stop)

    def path(self, *names):
        return os.path.join(self.folder, *names)

    def root_files(self, stem):
        return sorted(store._stem_files(self.folder, stem))

    def held(self):
        if not os.path.exists(self.path(store.HELD)):
            return None
        with open(self.path(store.HELD), encoding="utf-8") as handle:
            found = json.load(handle)
        return found["files"], [take["stem"] for take in found["takes"]]


class MoveTakeCases(Cases):
    FILES = ["seg_0001.mp4", "seg_0001.safetensors", "seg_0001_last.png"]

    def setUp(self):
        super().setUp()
        for name in self.FILES:
            with open(self.path(name), "w", encoding="utf-8") as handle:
                handle.write(name)

    def test_a_file_in_use_is_copied_and_removed_once_it_is_free(self):
        manifest = store.empty_manifest("seq")
        with self.in_use(self.path("seg_0001.mp4")):
            relative = store.move_take(self.folder, "seg_0001", NOW)
            self.assertEqual(sorted(os.listdir(self.path(relative))), self.FILES)
            self.assertEqual(self.root_files("seg_0001"), ["seg_0001.mp4"])
            self.assertEqual(self.held(), (["seg_0001.mp4"], []))
            store.write_manifest(self.folder, manifest)
            self.assertEqual(self.root_files("seg_0001"), ["seg_0001.mp4"])
            self.assertEqual(self.held(), (["seg_0001.mp4"], []))
        store.write_manifest(self.folder, manifest)
        self.assertEqual(self.root_files("seg_0001"), [])
        self.assertIsNone(self.held())
        with open(self.path(relative, "seg_0001.mp4"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "seg_0001.mp4")

    def test_a_take_that_can_not_be_copied_is_never_split(self):
        with self.in_use(self.path("seg_0001.safetensors"), readable=False):
            with self.assertRaises(OSError):
                store.move_take(self.folder, "seg_0001", NOW)
        self.assertEqual(self.root_files("seg_0001"), self.FILES)
        self.assertEqual(os.listdir(self.path("takes")), [])
        self.assertIsNone(self.held())

    def test_a_file_whose_name_a_saved_take_uses_again_is_kept(self):
        with self.in_use(self.path("seg_0001.mp4")):
            store.move_take(self.folder, "seg_0001", NOW)
        manifest = store.empty_manifest("seq")
        manifest["segments"].append({"index": 1, "stem": "seg_0001", "frames": 22})
        store.write_manifest(self.folder, manifest)
        self.assertEqual(self.root_files("seg_0001"), ["seg_0001.mp4"])
        self.assertIsNone(self.held())

    def test_a_name_that_leaves_the_folder_is_ignored(self):
        outside = os.path.join(os.path.dirname(self.folder), os.path.basename(self.folder) + "-outside.txt")
        self.addCleanup(lambda: os.path.exists(outside) and os.remove(outside))
        with open(outside, "w", encoding="utf-8") as handle:
            handle.write("not ours")
        with open(self.path(store.HELD), "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "files": ["../" + os.path.basename(outside)], "takes": [{"stem": ".."}]}, handle)
        store.write_manifest(self.folder, store.empty_manifest("seq"))
        self.assertTrue(os.path.isfile(outside))
        self.assertEqual(self.root_files("seg_0001"), self.FILES)


class SaveSegmentCases(Cases):
    def save(self, seed):
        """Renders box "a" with `seed` through H3 Save Segment; returns the node's info text."""
        sequence = nodes.SequenceRef("seq", self.folder, 1, None, None, None)
        segment = nodes.SegmentPlan(sequence=sequence, context_frames=0, carried_ticks=0, frames=22, latent_size=(2, 3),
                                    carried_video=None, carried_audio=None, box_order=["a"],
                                    timeline={"box": "a", "seed": seed})
        video = torch.zeros(1, 24, timing.tokens_for_frames(22), 2, 3)
        audio = torch.zeros(1, 32, 2, timing.ticks_for_frames(22))
        with mock.patch.object(latents, "split_h3_latent", return_value=(video, audio)), \
                mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None):
            return nodes.H3C_SaveSegment.execute(segment, {}, 24.0, False, 16, images=torch.rand(22, 32, 48, 3)).args[0]

    def save_bridge(self, seed):
        """Renders the bridge before box "b" with `seed`: a save that keeps its file names from take to take."""
        sequence = nodes.SequenceRef("seq", self.folder, 2, None, None, None)
        segment = nodes.SegmentPlan(sequence=sequence, context_frames=0, carried_ticks=0, frames=22, latent_size=(2, 3),
                                    carried_video=None, carried_audio=None, box_order=["a", "b"],
                                    timeline={"bridge": "b", "seed": seed, "played": 22, "splice": {"b": {}}})
        video = torch.zeros(1, 24, timing.tokens_for_frames(22), 2, 3)
        audio = torch.zeros(1, 32, 2, timing.ticks_for_frames(22))
        with mock.patch("h3_continuity.timeline_api.service.authorize_sequence", return_value=None):
            return nodes.H3C_SaveSegment.save_bridge(segment, video, audio, 22, 24.0, 16, torch.rand(22, 32, 48, 3),
                                                     None, None, "", []).args[0]

    def in_place(self):
        """The one saved segment of the sequence, with all of its media on disk."""
        segments = store.load_manifest(self.folder)["segments"]
        self.assertEqual(len(segments), 1)
        self.assertTrue(store.has_segment_media(self.folder, segments[0]))
        return segments[0]

    def archived_seeds(self):
        """The seeds of the takes in takes/ that have all of their media."""
        return sorted(take["entry"]["timeline"]["seed"] for take in takes.saved_takes(self.folder)
                      if store.has_segment_media(self.path(take["folder"]), take["entry"]))

    def test_the_earlier_take_moves_to_takes_after_the_new_one_is_written(self):
        self.save(1)
        first = self.in_place()
        info = self.save(2)
        second = self.in_place()
        self.assertEqual(second["timeline"]["seed"], 2)
        self.assertNotEqual(second["stem"], first["stem"])
        self.assertEqual(self.archived_seeds(), [1])
        self.assertEqual(self.root_files(first["stem"]), [])
        self.assertIn("Moved segment 1 to takes/.", info)
        self.assertIsNone(self.held())

    def test_a_take_playing_in_the_viewer_does_not_cost_the_new_render(self):
        self.save(1)
        first = self.in_place()
        with self.in_use(self.path(first["video"]["file"])):
            info = self.save(2)
            self.assertEqual(self.in_place()["timeline"]["seed"], 2)
            self.assertEqual(self.archived_seeds(), [1])
            self.assertEqual(self.root_files(first["stem"]), [first["video"]["file"]])
            self.assertEqual(self.held(), ([first["video"]["file"]], []))
        self.assertIn("Moved segment 1 to takes/.", info)
        self.save(3)
        self.assertEqual(self.in_place()["timeline"]["seed"], 3)
        self.assertEqual(self.archived_seeds(), [1, 2])
        self.assertEqual(self.root_files(first["stem"]), [])
        self.assertIsNone(self.held())

    def test_a_take_no_program_lets_be_read_moves_once_it_is_free(self):
        self.save(1)
        first = self.in_place()
        files = self.root_files(first["stem"])
        with self.in_use(self.path(first["video"]["file"]), readable=False):
            info = self.save(2)
            self.assertEqual(self.in_place()["timeline"]["seed"], 2)
            self.assertEqual(self.archived_seeds(), [])
            self.assertEqual(self.root_files(first["stem"]), files)
            self.assertEqual(self.held(), ([], [first["stem"]]))
        self.assertIn("open in another program", info)
        self.assertNotIn("Moved segment", info)
        manifest = store.load_manifest(self.folder)
        store.write_manifest(self.folder, manifest)
        self.assertEqual(self.in_place()["timeline"]["seed"], 2)
        self.assertEqual(self.archived_seeds(), [1])
        self.assertEqual(self.root_files(first["stem"]), [])
        self.assertIsNone(self.held())
        self.assertEqual([take["index"] for take in store.load_manifest(self.folder)["takes"]], [1])

    def test_a_bridge_playing_in_the_viewer_does_not_cost_the_new_bridge(self):
        self.save_bridge(1)
        first = store.load_manifest(self.folder)["bridges"][0]
        with self.in_use(self.path(first["video"]["file"])):
            self.save_bridge(2)
            saved = store.load_manifest(self.folder)["bridges"]
            self.assertEqual([item["timeline"]["seed"] for item in saved], [2])
            self.assertTrue(store.has_segment_media(self.folder, saved[0]))
            self.assertEqual(self.archived_seeds(), [1])
            self.assertNotEqual(saved[0]["stem"], first["stem"])
            self.assertEqual(self.held(), ([first["video"]["file"]], []))
        store.write_manifest(self.folder, store.load_manifest(self.folder))
        self.assertEqual(self.root_files(first["stem"]), [])
        self.assertIsNone(self.held())

    def test_a_save_that_fails_leaves_the_earlier_take_in_place(self):
        self.save(1)
        before = store.load_manifest(self.folder)
        files = sorted(os.listdir(self.folder))
        with mock.patch.object(store, "save_segment", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.save(2)
        self.assertEqual(store.load_manifest(self.folder), before)
        self.assertEqual(sorted(os.listdir(self.folder)), files)
        self.assertEqual(self.in_place()["timeline"]["seed"], 1)


class SimulatedMoveTakeTest(Simulated, MoveTakeCases, unittest.TestCase):
    pass


class SimulatedSaveSegmentTest(Simulated, SaveSegmentCases, unittest.TestCase):
    pass


@unittest.skipUnless(os.name == "nt", "real file handles refuse renames only on Windows")
class WindowsMoveTakeTest(Windows, MoveTakeCases, unittest.TestCase):
    pass


@unittest.skipUnless(os.name == "nt", "real file handles refuse renames only on Windows")
class WindowsSaveSegmentTest(Windows, SaveSegmentCases, unittest.TestCase):
    pass


if __name__ == "__main__":
    unittest.main()
