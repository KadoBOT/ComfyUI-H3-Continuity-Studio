import asyncio
import importlib.util
import json
import os
import sys
import unittest

from h3_continuity import routes as h3c_routes
from h3_continuity import extension as h3c_ext


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PACK_DIR = os.path.join(ROOT, "packages", "ComfyUI-H3-MusicVideo")


def _load_companion_module(module_name: str, rel_path: str):
    path = os.path.join(PACK_DIR, rel_path)
    spec = importlib.util.spec_from_file_location(module_name, path, submodule_search_locations=[os.path.dirname(path)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


class FakeRouteTable:
    def __init__(self):
        self.paths = []

    def get(self, path):
        def decorator(fn):
            self.paths.append(("GET", path))
            return fn
        return decorator

    def post(self, path):
        def decorator(fn):
            self.paths.append(("POST", path))
            return fn
        return decorator


class FakeServer:
    def __init__(self):
        self.routes = FakeRouteTable()


class H3MusicVideoCoInstallTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if PACK_DIR not in sys.path:
            sys.path.insert(0, PACK_DIR)
        import h3_music_video.extension as h3mv_ext
        import h3_music_video.nodes as h3mv_nodes
        import h3_music_video.routes as h3mv_routes
        import h3_music_video.tiers as h3mv_tiers
        cls.h3mv_ext = h3mv_ext
        cls.h3mv_nodes = h3mv_nodes
        cls.h3mv_routes = h3mv_routes
        cls.h3mv_tiers = h3mv_tiers

    def test_zero_node_id_collisions_between_h3c_and_h3mv(self):
        h3c = asyncio.run(h3c_ext.comfy_entrypoint())
        h3mv = asyncio.run(self.h3mv_ext.comfy_entrypoint())
        h3c_ids = {cls.define_schema().node_id for cls in asyncio.run(h3c.get_node_list())}
        h3mv_ids = {cls.define_schema().node_id for cls in asyncio.run(h3mv.get_node_list())}

        self.assertTrue(h3c_ids)
        self.assertTrue(h3mv_ids)
        self.assertTrue(all(nid.startswith("H3C_") for nid in h3c_ids))
        self.assertTrue(all(nid.startswith("H3MV_") for nid in h3mv_ids))
        self.assertEqual(h3c_ids & h3mv_ids, set(), "H3C and H3MV node IDs must never collide")

    def test_zero_route_collisions_between_h3c_and_h3mv(self):
        server = FakeServer()
        self.assertTrue(self.h3mv_routes.register(server))
        # Second registration is idempotent.
        self.assertFalse(self.h3mv_routes.register(server))

        h3mv_paths = {path for _, path in server.routes.paths}
        self.assertTrue(all(p.startswith("/h3mv/") for p in h3mv_paths))
        h3c_route_constants = {
            value for name, value in vars(h3c_routes).items()
            if name.endswith("_ROUTE") and isinstance(value, str)
        }
        self.assertTrue(h3c_route_constants)
        self.assertEqual(h3mv_paths & h3c_route_constants, set(), "/h3mv/* and /h3c/* routes must never collide")

    def test_h3mv_nodes_and_capabilities_work_with_tier0_only(self):
        caps = self.h3mv_tiers.capabilities()
        self.assertTrue(caps["tiers"]["tier0_core"]["available"])

        grid_out = self.h3mv_nodes.H3MV_BeatGrid.execute(bpm=120.0, duration_seconds=12.0, bars_per_clip=2)
        grid = json.loads(grid_out.args[0])
        self.assertGreaterEqual(len(grid["clips"]), 2)
        for clip in grid["clips"]:
            rem = 5 if clip["cut"] else 0
            self.assertEqual(clip["frames"] % 17, rem, f"clip {clip['id']} must lie on H3 grid")

        tagged = self.h3mv_nodes.H3MV_LyricsTag.execute("Close-up.", "Hello world", vocals_on_screen=True)
        self.assertIn("<|lyrics_start|>Hello world<|lyrics_end|>", tagged.args[0])

        muted = self.h3mv_nodes.H3MV_LyricsTag.execute("Rear view.", "Hello world", vocals_on_screen=False)
        self.assertEqual(muted.args[0], "Rear view.")

    def test_h3mv_web_extension_avoids_h3c_namespace_and_graph_to_prompt(self):
        web_js = os.path.join(PACK_DIR, "web", "h3mv_studio.js")
        with open(web_js, encoding="utf-8") as handle:
            src = handle.read()
        self.assertIn("name: 'h3mv.studio'", src)
        self.assertNotRegex(src, r"app\.graphToPrompt\s*=")
        self.assertNotIn("name: 'h3c.", src)


if __name__ == "__main__":
    unittest.main()
