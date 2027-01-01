"""Magi-2 as a Timeline's video model: the setting, a clip and its continuation through the real Timeline and Save
Segment nodes with stand-ins for ComfyUI-MAGI2-Mamad's, and what H3 keeps doing beside it."""
import json
import os
import tempfile
import unittest
from unittest import mock

from tests.continuity_support import enable_comfy_cpu

if os.environ.get("COMFY_ROOT"):
    enable_comfy_cpu()

import torch

from h3_continuity import engines, magi2, timeline as rules

W, H, CONTEXT = 64, 32, 39


def doc(*boxes, engine=engines.MAGI2, **extra):
    boxes = [{"id": f"b{n}", "frames": 24, "seed": n, "prompt": f"Shot {n}.", **box} for n, box in enumerate(boxes, 1)]
    own = {"engine": engine, "requires": [engines.FEATURE]} if engine != engines.H3 else {}
    return {"version": 1, "boxes": boxes, **own, **extra}


def parse(*boxes, **extra):
    return rules.parse(json.dumps(doc(*boxes, **extra)))


class Nested:
    is_nested = True

    def __init__(self, *tensors):
        self.tensors = list(tensors)

    def unbind(self):
        return self.tensors


class Clip:
    """The pack's text encoder, which hands the prompt on as it is."""
    def tokenize(self, text):
        return {"magi2": text}

    def encode_from_tokens_scheduled(self, tokens):
        return [[torch.zeros(1, 1, 4), {"text": tokens["magi2"]}]]


class Pack:
    """The two nodes the Studio calls. They record what they got; `decode` is what 'MAGI-2 Home Decode' gives back."""
    def __init__(self):
        self.calls = []

    def mapping(self):
        pack = self

        class Empty:
            def make(self, width, height, seconds, fps, **given):
                pack.calls.append(("empty", dict(given, width=width, height=height, seconds=seconds, fps=fps)))
                return ({"samples": None},)

        class Continue:
            def make(self, video, vae, seconds, **given):
                pack.calls.append(("continue", dict(given, video=video, seconds=seconds)))
                return ({"samples": None},)

        return {"MAGI2HomeEmptyLatent": Empty, "MAGI2HomeContinue": Continue}

    def decode(self, rate=48000, made=None, stops=(11, 36, 61, 86)):
        """The clip before, then `made` frames that get brighter and stop at each of `stops`, as Magi-2's do."""
        kind, call = self.calls[-1]
        before = call["video"] if kind == "continue" else torch.zeros(0, H, W, 3)
        made = made or round(call["seconds"] * 25)
        level, levels = .2, []
        for i in range(made):
            level += 0 if i in stops else .005
            levels.append(level)
        images = torch.cat([before, torch.tensor(levels)[:, None, None, None].expand(made, H, W, 3)])
        latent = {"samples": Nested(torch.zeros(1, 48, (len(images) - 1) // 4 + 2, H // 16, W // 16), torch.zeros(1, 64, 20))}
        seconds = torch.arange(round(len(images) * rate / 25)).float() / rate
        return latent, images, {"waveform": seconds[None, None].expand(1, 2, -1), "sample_rate": rate}


class EngineSetting(unittest.TestCase):
    def test_h3_is_the_default_and_keeps_its_keys(self):
        plain, named = parse({}, engine=engines.H3), rules.parse(json.dumps({**doc({}, engine=engines.H3), "engine": "h3"}))
        self.assertEqual((plain.engine, named.engine), (engines.H3, engines.H3))
        self.assertEqual(rules.layout_key(plain, 0, CONTEXT), rules.layout_key(named, 0, CONTEXT))

    def test_magi2_has_its_own_takes(self):
        self.assertNotEqual(rules.layout_key(parse({}), 0, CONTEXT), rules.layout_key(parse({}, engine=engines.H3), 0, CONTEXT))

    def test_an_older_studio_cannot_open_it_by_mistake(self):
        without = doc({})
        del without["requires"]
        with self.assertRaisesRegex(ValueError, engines.FEATURE):
            rules.parse(json.dumps(without))
        with self.assertRaisesRegex(ValueError, "engine must be"):
            rules.parse(json.dumps({**doc({}), "engine": "sora"}))

    def test_an_exact_clip_of_any_length_drops_nothing(self):
        box = {"frames": 100, "exact": True}
        self.assertEqual(rules.dropped_frames(parse(box), 0), 0)
        self.assertGreater(rules.dropped_frames(parse(box, engine=engines.H3), 0), 0)

    def test_carried_frames_fill_whole_latent_frames(self):
        self.assertEqual([engines.magi2_carried(n) for n in (0, 1, 5, 8, 22, 39, 90)], [0, 1, 5, 5, 9, 9, 9])

    def test_speech_is_quoted(self):
        self.assertEqual(engines.magi2_prompt('She says <d> Hello. </d> and <d>"Bye"</d>.'), 'She says “Hello.” and "Bye".')

    def test_what_cannot_render_is_named(self):
        self.assertEqual(engines.unsupported(parse({}), 0, CONTEXT), [])
        self.assertIn("references (@image1)", engines.unsupported(parse({"prompt": "@image1 walks."}), 0, CONTEXT))
        self.assertIn("visual memory", engines.unsupported(parse({}, {"memory": "scene"}), 1, CONTEXT))


@unittest.skipUnless(os.environ.get("COMFY_ROOT"), "needs ComfyUI")
class FrameRate(unittest.TestCase):
    """The frames left out of what Magi-2 makes at 25 to play it at 24."""
    def clip(self, count, stops=(), step=.01):
        level, levels = 0., []
        for i in range(count):
            level += 0 if i in stops else step
            levels.append(level)
        return torch.tensor(levels)[:, None, None, None].expand(count, 8, 8, 3)

    def left_out(self, *args, count, **kwargs):
        return magi2.repeats(magi2.steps(self.clip(*args, **kwargs)), count)

    def test_the_repeats_go(self):
        self.assertEqual(self.left_out(94, (12, 37, 62, 87), count=4), [12, 37, 62, 87])

    def test_a_repeat_after_the_end_costs_the_last_frame(self):
        self.assertEqual(self.left_out(94, (22, 47, 72), count=4), [22, 47, 72, 93])

    def test_without_repeats_one_in_each_second_goes(self):
        found = self.left_out(94, count=4)
        self.assertEqual([i // 25 for i in found], [0, 1, 2, 3])
        self.assertEqual(len(self.left_out(94, step=0., count=4)), 4)

    def test_every_length_has_enough_frames(self):
        for played in range(1, 363):
            made = magi2.made_frames(played)
            self.assertGreaterEqual(made - -(-made // 25), played)


@unittest.skipUnless(os.environ.get("COMFY_ROOT"), "needs ComfyUI")
class Render(unittest.TestCase):
    def setUp(self):
        from h3_continuity import nodes as continuity, timeline_node
        from h3_continuity.timeline_api import service
        import nodes
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.pack, self.node, self.save_node, self.root = Pack(), timeline_node.H3C_Timeline, continuity.H3C_SaveSegment, root.name
        for patch in (mock.patch.dict(nodes.NODE_CLASS_MAPPINGS, self.pack.mapping()),
                      mock.patch.object(continuity, "sequences_root", return_value=root.name),
                      mock.patch.object(service, "authorize_sequence", return_value=None)):
            patch.start()
            self.addCleanup(patch.stop)

    def render(self, timeline, clip=None, **settings):
        return self.node.execute(clip=clip or Clip(), vae=object(), name="pier", width=W, height=H, context_frames=str(CONTEXT),
                                 carry_audio=True, ref_image_size="match", timeline=json.dumps(timeline), **settings)

    def save(self, out, made=None, stops=(11, 36, 61, 86), **changes):
        segment = out.args[3]
        latent, images, audio = self.pack.decode(made=made, stops=stops)
        return self.save_node.execute(**{**dict(segment=segment, latent=latent, fps=24.0, write_full_video=False, crf=16,
                                                images=images, audio=audio), **changes})

    def manifest(self):
        from h3_continuity import store
        return store.load_manifest(os.path.join(self.root, "pier"))["segments"]

    def test_a_clip_and_its_continuation(self):
        from h3_continuity import store
        folder = os.path.join(self.root, "pier")
        timeline = doc({"frames": 90, "prompt": "She says <d>Hello.</d>"}, {"frames": 50, "exact": True})
        out = self.render(timeline)
        kind, call = self.pack.calls[-1]
        self.assertEqual((kind, call["frames"], call["fps"], call["width"], call["height"]), ("empty", 94, 25.0, W, H))
        self.assertEqual(out.args[0][0][1]["text"], "She says “Hello.”")
        self.assertIs(out.args[0], out.args[1])
        self.save(out)
        first, = self.manifest()
        self.assertEqual((first["engine"], first["frames"], first["context_frames"], first["video"]["fps"]), ("magi2", 90, 0, 24.0))

        out = self.render(timeline)
        kind, call = self.pack.calls[-1]
        self.assertEqual((kind, round(call["seconds"] * 25), round(call["seen_seconds"] * 25)), ("continue", 53, 9))
        self.assertEqual((call["model_fps"], call["fps"]), (25.0, 25.0))
        # The model gets what the first clip plays, without its repeats, and the sound up to the same moment.
        self.assertEqual(len(call["video"]), 90)
        # It hears the earlier seconds and doesn't see them: at half size they made it start another shot.
        self.assertAlmostEqual(call["memory_seconds"], 81 / 25)
        self.assertEqual(call["memory_scale"], .05)
        self.assertEqual(call["audio"]["waveform"].shape, (1, 2, round(90 / 25 * 48000)))
        self.assertAlmostEqual(call["audio"]["waveform"][0, 0, -1].item(), 90 / 24, places=3)
        seen = call["video"][-magi2.TAIL_FRAMES:, 0, 0, 0]
        self.assertTrue((seen[1:] > seen[:-1]).all())
        self.assertLess((seen - (.2 + .005 * torch.arange(1, 91))[-magi2.TAIL_FRAMES:]).abs().max().item(), .5 / 255 + 1e-6)
        self.save(out)
        first, second = self.manifest()
        self.assertEqual((second["frames"], second["context_frames"], second["carried_from"]), (59, 9, first["created"]))
        self.assertTrue(second["carried_audio"])
        self.assertEqual((store.played_frames(second), second["video"]["frames"]), (50, 50))
        # Decode's sound starts with the clip before, which the saved one leaves out.
        wave = store.load_waveform(folder, second)
        self.assertEqual(wave.shape[1], 59 * 2000)
        self.assertAlmostEqual(wave[0, 9 * 2000].item(), 90 / 25, places=3)
        status = self.render(timeline).ui["h3c_timeline"][0]
        self.assertEqual([box["status"] for box in status["boxes"]], ["done", "done"])
        self.assertFalse(status["boxes"][1].get("seam_warnings"))
        # A trim of what it continued does warn.
        timeline["boxes"][0]["trim_out"] = 80
        timeline["requires"].append("clip-edits-1")
        status = self.render(timeline).ui["h3c_timeline"][0]
        self.assertEqual([w["kind"] for w in status["boxes"][1]["seam_warnings"]], ["tail_changed"])

    def test_a_clip_that_keeps_stopping_says_so(self):
        timeline = doc({"frames": 90}, {"cut": True, "frames": 90})
        self.save(self.render(timeline), stops=range(5, 94, 10))
        self.save(self.render(timeline))
        self.assertEqual([entry.get("still_frames") for entry in self.manifest()], [5, None])
        first, second = self.render(timeline).ui["h3c_timeline"][0]["boxes"]
        self.assertEqual([w["kind"] for w in first["seam_warnings"]], ["still_frames"])
        self.assertIn("another seed", first["seam_warnings"][0]["message"])
        self.assertFalse(second.get("seam_warnings"))

    def test_the_memory_reaches_back_through_continuing_clips_up_to_the_cut(self):
        timeline = doc({"cut": True}, {"cut": True, "frames": 50, "exact": True}, {"frames": 40, "exact": True}, {"frames": 30, "exact": True})
        for _ in range(4):
            self.save(self.render(timeline))
        self.assertEqual([len(call["video"]) for kind, call in self.pack.calls if kind == "continue"], [50, 90])

    def test_a_changed_clip_is_not_continued_by_mistake(self):
        timeline = doc({"frames": 90}, {})
        self.save(self.render(timeline))
        timeline["boxes"][0].update(speed=2.0)
        timeline["requires"].append("clip-edits-1")
        with self.assertRaisesRegex(ValueError, "box 1 is retimed"):
            self.render(timeline)

    def test_rendering_a_clip_again_asks_to_rebuild_what_continues_it(self):
        from h3_continuity import regeneration
        timeline = doc({"frames": 90}, {"frames": 50, "exact": True})
        for _ in range(2):
            self.save(self.render(timeline))
        again = {**timeline, "render_box": 1}
        with self.assertRaisesRegex(ValueError, "confirm rebuilding"):
            self.render(again)
        known = dict(width=W, height=H, context_frames=CONTEXT, carry_audio=True, ref_image_size="match", audio_context_frames=0)
        check = regeneration.inspect(os.path.join(self.root, "pier"), rules.parse(json.dumps(timeline)), known, "b1")
        self.assertEqual([item["number"] for item in check["affected"]], [2])
        self.save(self.render({**again, "rebuild_continuity": check["receipt"]}))
        self.assertEqual([entry["index"] for entry in self.manifest()], [1])

    def test_models_are_not_mixed_up(self):
        with self.assertRaisesRegex(ValueError, "another text encoder"):
            self.render(doc({}), clip=mock.Mock(tokenize=lambda text: {"qwen": []}))
        with self.assertRaisesRegex(ValueError, "Magi-2's text encoder"):
            self.render(doc({}, engine=engines.H3))
        self.save(self.render(doc({"frames": 90})))
        with self.assertRaisesRegex(ValueError, "rendered with Magi-2"), mock.patch("h3_continuity.magi2.check_clip"):
            self.render({**doc({"frames": 90}, {}, engine=engines.H3), "render_box": 2})

    def test_a_missing_pack_is_named(self):
        import nodes
        del nodes.NODE_CLASS_MAPPINGS["MAGI2HomeEmptyLatent"]
        with self.assertRaisesRegex(ValueError, "ComfyUI-MAGI2-Mamad"):
            self.render(doc({}))

    def test_what_only_h3_renders_is_refused(self):
        with self.assertRaisesRegex(ValueError, "references"):
            self.render(doc({"prompt": "@image1 walks."}))
        with self.assertRaisesRegex(ValueError, "Flatten"):
            self.render(doc({}, render_flatten="b1"))

    def test_save_refuses_another_clip(self):
        out = self.render(doc({}))
        with self.assertRaisesRegex(ValueError, "does not match the one"):
            self.save(out, made=8)
        latent, images, _ = self.pack.decode()
        with self.assertRaisesRegex(ValueError, "got 20 images"):
            self.save(out, images=images[:20])
        with self.assertRaisesRegex(ValueError, "set fps to 24"):
            self.save(out, fps=48.0)
        latent["samples"].tensors[0] = latent["samples"].tensors[0][:, :24]
        with self.assertRaisesRegex(ValueError, "not Magi-2's"):
            self.save(out, latent=latent)


if __name__ == "__main__":
    unittest.main()
