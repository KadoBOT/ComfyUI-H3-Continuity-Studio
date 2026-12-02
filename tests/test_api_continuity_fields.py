import unittest

from tests.continuity_support import enable_comfy_cpu

enable_comfy_cpu()

from jsonschema import Draft202012Validator  # noqa: E402

from h3_continuity.timeline_api import contracts  # noqa: E402

LINE = Draft202012Validator(contracts._SCHEMAS["project"]["properties"]["timeline"])
BOX = {"id": "a", "frames": 124, "prompt": "p"}


class ApiContinuityFieldsTest(unittest.TestCase):
    def test_the_new_timeline_fields_are_accepted(self):
        for guide in ("auto", True, False):
            with self.subTest(continuation_guide=guide):
                self.assertTrue(LINE.is_valid({"version": 1, "boxes": [BOX], "context_noise": True,
                                               "continuation_guide": guide, "audio_feather": 4,
                                               "video_slices": ["video1"]}))

    def test_wrong_values_are_refused(self):
        for bad in ({"audio_feather": 17}, {"context_noise": "yes"}, {"continuation_guide": "no"},
                    {"continuation_guide": 0}, {"video_slices": ["image1"]},
                    {"video_slices": ["video1", "video1"]}):
            with self.subTest(bad=bad):
                self.assertFalse(LINE.is_valid({"version": 1, "boxes": [BOX], **bad}))

    def test_preview_still_continuity_accepts_only_off(self):
        with_off = {**BOX, "previews": [{"target": {"kind": "first"}, "frame": 0, "still_continuity": "off"}]}
        self.assertTrue(LINE.is_valid({"version": 1, "boxes": [with_off]}))
        for bad in ("auto", "on", "", True, False, None):
            with self.subTest(still_continuity=bad):
                box = {**BOX, "previews": [{"target": {"kind": "first"}, "frame": 0, "still_continuity": bad}]}
                self.assertFalse(LINE.is_valid({"version": 1, "boxes": [box]}))


if __name__ == "__main__":
    unittest.main()
