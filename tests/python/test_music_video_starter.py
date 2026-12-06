import json
import os
import unittest

from h3_continuity import dialogue, timeline as rules
from h3_continuity.timeline_api import contracts


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STARTER_PATH = os.path.join(ROOT, "examples", "music_video_starter.json")


class MusicVideoStarterWorkflowTest(unittest.TestCase):
    def setUp(self):
        with open(STARTER_PATH, encoding="utf-8") as handle:
            self.workflow = json.load(handle)
        self.nodes_by_id = {node["id"]: node for node in self.workflow["nodes"]}

    def test_links_and_last_ids_are_consistent(self):
        self.assertGreaterEqual(self.workflow["last_node_id"], max(self.nodes_by_id))
        links = self.workflow["links"]
        self.assertGreaterEqual(self.workflow["last_link_id"], max(link[0] for link in links))

        links_by_id = {}
        for link_id, src_id, src_slot, dst_id, dst_slot, link_type in links:
            self.assertNotIn(link_id, links_by_id, f"duplicate link id {link_id}")
            links_by_id[link_id] = (src_id, src_slot, dst_id, dst_slot, link_type)
            src = self.nodes_by_id[src_id]
            dst = self.nodes_by_id[dst_id]
            self.assertIn(link_id, src["outputs"][src_slot]["links"] or [])
            self.assertEqual(dst["inputs"][dst_slot]["link"], link_id)

        for node in self.workflow["nodes"]:
            for inp in node.get("inputs", []):
                if inp.get("link") is not None:
                    self.assertIn(inp["link"], links_by_id)
            for out in node.get("outputs", []):
                for lid in out.get("links") or []:
                    self.assertIn(lid, links_by_id)

    def test_clean_mv_backbone_without_external_or_narrative_clutter(self):
        types = {node["type"] for node in self.workflow["nodes"]}
        for required in (
            "UNETLoader", "CLIPLoader", "VAELoader", "LoadImage", "LoadAudio",
            "H3C_Timeline", "H3C_ContinuityProtection", "H3C_DiskCache",
            "CFGGuider", "BasicScheduler", "RandomNoise", "KSamplerSelect",
            "SamplerCustomAdvanced", "VAEDecode", "VAEDecodeAudio", "H3C_SaveSegment",
        ):
            self.assertIn(required, types)
        for forbidden in ("H3C_Story", "H3C_StillRecipe", "H3C_SceneMap", "H3C_StoryTurn"):
            self.assertNotIn(forbidden, types)
        self.assertFalse(any(t.startswith("Orrery") for t in types))

    def test_timeline_configuration_and_starter_boxes_validate_cleanly(self):
        tl_node = next(node for node in self.workflow["nodes"] if node["type"] == "H3C_Timeline")
        widgets = tl_node["widgets_values"]
        # [name, width, height, context_frames, carry_audio, ref_image_size, timeline, audio_context_frames, project_id, pin_target_audio]
        self.assertEqual(widgets[0], "music_video_starter")
        self.assertEqual((widgets[1], widgets[2]), (1280, 704))
        self.assertEqual(widgets[3], "39")
        self.assertIs(widgets[4], False)
        self.assertIs(widgets[9], True)

        # master_audio and audios.audio1 are both connected from LoadAudio.
        inputs_by_name = {inp["name"]: inp for inp in tl_node["inputs"]}
        self.assertIsNotNone(inputs_by_name["master_audio"]["link"])
        self.assertIsNotNone(inputs_by_name["audios.audio1"]["link"])

        raw_timeline = json.loads(widgets[6])
        contracts.validate("timeline", raw_timeline)
        parsed = rules.parse(widgets[6])
        self.assertEqual(len(parsed.boxes), 3)
        self.assertEqual([b.frames for b in parsed.boxes], [73, 68, 73])
        self.assertEqual([b.cut for b in parsed.boxes], [True, False, True])
        self.assertEqual(parsed.vocals_on_screen, [False, True, True])
        self.assertFalse(dialogue.speaks(parsed, 0))
        self.assertTrue(dialogue.speaks(parsed, 1))
        self.assertTrue(dialogue.speaks(parsed, 2))
        # Vocal cut at b003 must not replay b002's full video.
        self.assertFalse(rules.replays_previous(parsed, 2))


if __name__ == "__main__":
    unittest.main()
