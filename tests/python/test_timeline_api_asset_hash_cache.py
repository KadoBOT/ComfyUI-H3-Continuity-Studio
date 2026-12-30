"""Unit and regression tests for the shared stat-keyed asset SHA-256 LRU cache."""

import hashlib
import importlib
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from h3_continuity.timeline_api import assets as assets_mod
from h3_continuity.timeline_api import service as service_mod
from h3_continuity.timeline_api.contracts import APIError, canonical
from h3_continuity.timeline_api.records import Records


def _register_artifact(records, rec_root, payload, *, ext=".mp4", artifact_id=None):
    checksum = hashlib.sha256(payload).hexdigest()
    blob = rec_root / "artifacts" / f"{checksum}{ext}"
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_bytes(payload)

    identifier = artifact_id or ("artifact_" + checksum[:16])
    record = {
        "api_version": 1,
        "id": identifier,
        "sha256": checksum,
        "size": len(payload),
        "filename": f"clip{ext}",
        "blob": f"artifacts/{checksum}{ext}",
        "download_url": f"/h3c/api/v1/artifacts/{identifier}/download",
    }
    records.put_immutable_blob_record("artifact", record)
    return identifier, blob


def _register_audio_asset(records, rec_root, inp_root, payload):
    checksum = hashlib.sha256(payload).hexdigest()
    orig = rec_root / "originals" / f"{checksum}.wav"
    orig.parent.mkdir(parents=True, exist_ok=True)
    orig.write_bytes(payload)
    native = inp_root / "h3_api" / "audio" / f"{checksum}.wav"
    native.parent.mkdir(parents=True, exist_ok=True)
    native.write_bytes(payload)

    asset_id = "asset_" + checksum
    record = {
        "version": 1,
        "id": asset_id,
        "sha256": checksum,
        "size": len(payload),
        "kinds": ["audio"],
        "media": {"format": "wav"},
        "blob": f"originals/{checksum}.wav",
        "files": {"audio": {"type": "input", "subfolder": "h3_api/audio", "filename": f"{checksum}.wav"}},
    }
    with records.transaction() as db:
        db.execute("INSERT INTO blobs VALUES ('asset', ?, ?)", (asset_id, canonical(record).decode("utf-8")))
    return asset_id, orig, native


class AssetHashCacheTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="h3c-asset-hash-cache-")
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.rec_root = root / "records"
        self.inp_root = root / "input"
        self.out_root = root / "output"
        self.usr_root = root / "user"
        for directory in (self.rec_root, self.inp_root, self.out_root, self.usr_root):
            directory.mkdir(parents=True, exist_ok=True)
        self.records = Records(self.rec_root)
        self.assets = assets_mod.Assets(
            self.records,
            {"input": self.inp_root, "output": self.out_root, "user": self.usr_root},
        )
        with assets_mod._FILE_HASH_LOCK:
            assets_mod._FILE_HASH_CACHE.clear()

    def tearDown(self):
        with assets_mod._FILE_HASH_LOCK:
            assets_mod._FILE_HASH_CACHE.clear()

    def _load_artifacts(self):
        existing = sys.modules.get("h3_continuity.timeline_api.artifacts")
        if existing is not None:
            return existing, existing.Artifacts(self.records, self.out_root)

        if os.environ.get("COMFY_ROOT"):
            mod = importlib.import_module("h3_continuity.timeline_api.artifacts")
            return mod, mod.Artifacts(self.records, self.out_root)

        import h3_continuity
        import h3_continuity.timeline_api as timeline_api_pkg

        before_modules = set(sys.modules)
        before_h3_attrs = dict(h3_continuity.__dict__)
        before_tapi_attrs = dict(timeline_api_pkg.__dict__)

        stubbed = {}
        for mod_name in ("h3_continuity.audio_tracks", "h3_continuity.nodes", "h3_continuity.store"):
            if mod_name not in sys.modules:
                stubbed[mod_name] = types.ModuleType(mod_name)
        if "h3_continuity.timeline_api.planning" not in sys.modules:
            planning_stub = types.ModuleType("h3_continuity.timeline_api.planning")
            planning_stub.media_units = lambda *a, **kw: []
            planning_stub.native_status = lambda *a, **kw: {}
            stubbed["h3_continuity.timeline_api.planning"] = planning_stub

        patcher = mock.patch.dict(sys.modules, stubbed)
        patcher.start()

        def _restore():
            patcher.stop()
            for mod_name in set(sys.modules) - before_modules:
                sys.modules.pop(mod_name, None)
            for pkg, before_attrs in (
                (h3_continuity, before_h3_attrs),
                (timeline_api_pkg, before_tapi_attrs),
            ):
                for attr in set(pkg.__dict__) - set(before_attrs):
                    delattr(pkg, attr)
                for attr, val in before_attrs.items():
                    if pkg.__dict__.get(attr) is not val:
                        setattr(pkg, attr, val)

        self.addCleanup(_restore)
        mod = importlib.import_module("h3_continuity.timeline_api.artifacts")
        return mod, mod.Artifacts(self.records, self.out_root)

    def test_repeated_path_and_resolve_hash_each_file_once(self):
        asset_id, orig, _native = _register_audio_asset(
            self.records, self.rec_root, self.inp_root, b"stable-audio-payload" * 256
        )
        bindings = [{"asset_id": asset_id, "bindings": [{"kind": "audio_clip", "clip_id": "c1"}]}]

        with mock.patch.object(assets_mod, "file_hash", wraps=assets_mod.file_hash) as spy:
            self.assertEqual(self.assets.path(asset_id), orig.resolve())
            self.assertEqual(spy.call_count, 1)

            # Subsequent Assets.path calls hit cache.
            for _ in range(5):
                self.assertEqual(self.assets.path(asset_id), orig.resolve())
            self.assertEqual(spy.call_count, 1)

            # First Assets.resolve reuses cached original hash and hashes native role once.
            resolved = self.assets.resolve(bindings, {}, {})
            self.assertEqual(len(resolved), 1)
            self.assertEqual(spy.call_count, 2)

            # Repeated Assets.resolve calls hit cache for both original and native role files.
            for _ in range(10):
                self.assets.resolve(bindings, {}, {})
            self.assertEqual(spy.call_count, 2)

    def test_modified_bytes_raise_asset_changed(self):
        asset_id, orig, native = _register_audio_asset(
            self.records, self.rec_root, self.inp_root, b"original-bytes-v1"
        )
        bindings = [{"asset_id": asset_id, "bindings": [{"kind": "audio_clip", "clip_id": "c1"}]}]

        # Prime cache for both original and native files.
        self.assets.resolve(bindings, {}, {})

        # Tamper with native role file (change bytes and bump mtime_ns).
        native.write_bytes(b"tampered-native-bytes-v2")
        st = os.stat(native)
        os.utime(native, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        with self.assertRaises(APIError) as ctx:
            self.assets.resolve(bindings, {}, {})
        self.assertEqual(ctx.exception.code, "asset_changed")
        self.assertEqual(ctx.exception.status, 422)

        # Tamper with original file (change bytes and bump mtime_ns).
        orig.write_bytes(b"tampered-original-bytes-v2")
        st = os.stat(orig)
        os.utime(orig, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        with self.assertRaises(APIError) as ctx:
            self.assets.path(asset_id)
        self.assertEqual(ctx.exception.code, "asset_changed")
        self.assertEqual(ctx.exception.status, 422)

    def test_deleted_files_raise_asset_missing(self):
        asset_id, orig, native = _register_audio_asset(
            self.records, self.rec_root, self.inp_root, b"deletable-bytes"
        )
        bindings = [{"asset_id": asset_id, "bindings": [{"kind": "audio_clip", "clip_id": "c1"}]}]

        # Prime cache.
        self.assets.resolve(bindings, {}, {})

        # Deleting native file raises asset_missing.
        native.unlink()
        with self.assertRaises(APIError) as ctx:
            self.assets.resolve(bindings, {}, {})
        self.assertEqual(ctx.exception.code, "asset_missing")
        self.assertEqual(ctx.exception.status, 422)

        # Deleting original file raises asset_missing.
        orig.unlink()
        with self.assertRaises(APIError) as ctx:
            self.assets.path(asset_id)
        self.assertEqual(ctx.exception.code, "asset_missing")
        self.assertEqual(ctx.exception.status, 422)

    def test_lru_bound_is_enforced_at_4096_and_evicts_least_recently_used(self):
        self.assertEqual(assets_mod._FILE_HASH_MAX, 4096)

        # Verify LRU eviction behavior with a small patched bound.
        files = []
        for idx in range(4):
            path = self.rec_root / f"lru_{idx}.bin"
            path.write_bytes(f"payload-{idx}".encode("utf-8"))
            files.append(path)

        with mock.patch.object(assets_mod, "_FILE_HASH_MAX", 3), \
             mock.patch.object(assets_mod, "file_hash", wraps=assets_mod.file_hash) as spy:
            for path in files[:3]:
                assets_mod.cached_file_hash(path)
            self.assertEqual(spy.call_count, 3)

            # Touch files[0] so files[1] becomes least recently used.
            assets_mod.cached_file_hash(files[0])
            self.assertEqual(spy.call_count, 3)

            # Insert files[3] -> evicts files[1], keeps files[0], files[2], files[3].
            assets_mod.cached_file_hash(files[3])
            self.assertEqual(spy.call_count, 4)
            with assets_mod._FILE_HASH_LOCK:
                self.assertEqual(len(assets_mod._FILE_HASH_CACHE), 3)

            # files[0] and files[2] remain cached.
            assets_mod.cached_file_hash(files[0])
            assets_mod.cached_file_hash(files[2])
            self.assertEqual(spy.call_count, 4)

            # files[1] was evicted and must re-hash.
            assets_mod.cached_file_hash(files[1])
            self.assertEqual(spy.call_count, 5)

        # Also verify the real 4096 bound caps cache size when inserting > 4096 distinct keys.
        with assets_mod._FILE_HASH_LOCK:
            assets_mod._FILE_HASH_CACHE.clear()
            for idx in range(4096):
                assets_mod._FILE_HASH_CACHE[(f"/fake/{idx}", 1, idx, 10, 100, 100)] = f"{idx:064x}"
        sample = files[0]
        assets_mod.cached_file_hash(sample)
        with assets_mod._FILE_HASH_LOCK:
            self.assertEqual(len(assets_mod._FILE_HASH_CACHE), 4096)
            self.assertNotIn(("/fake/0", 1, 0, 10, 100, 100), assets_mod._FILE_HASH_CACHE)

    def test_skips_caching_when_file_changes_mid_read(self):
        target = self.rec_root / "mutating.bin"
        target.write_bytes(b"version-one")
        real_file_hash = assets_mod.file_hash

        def mutating_hash(path):
            digest = real_file_hash(path)
            path.write_bytes(b"version-two-longer")
            st = os.stat(path)
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
            return digest

        with mock.patch.object(assets_mod, "file_hash", side_effect=mutating_hash) as spy:
            first_digest = assets_mod.cached_file_hash(target)
            self.assertEqual(first_digest, hashlib.sha256(b"version-one").hexdigest())
            self.assertEqual(spy.call_count, 1)
            with assets_mod._FILE_HASH_LOCK:
                self.assertEqual(len(assets_mod._FILE_HASH_CACHE), 0)

        # Next call reads the updated bytes and caches them cleanly.
        with mock.patch.object(assets_mod, "file_hash", wraps=real_file_hash) as spy:
            second_digest = assets_mod.cached_file_hash(target)
            self.assertEqual(second_digest, hashlib.sha256(b"version-two-longer").hexdigest())
            self.assertEqual(spy.call_count, 1)
            self.assertEqual(assets_mod.cached_file_hash(target), second_digest)
            self.assertEqual(spy.call_count, 1)

    def test_service_reuses_shared_cached_file_hash(self):
        self.assertIs(service_mod._cached_file_hash, assets_mod.cached_file_hash)
        sample = self.rec_root / "shared.bin"
        sample.write_bytes(b"shared-cache-bytes")

        with mock.patch.object(assets_mod, "file_hash", wraps=assets_mod.file_hash) as spy:
            d1 = service_mod._cached_file_hash(sample)
            d2 = assets_mod.cached_file_hash(sample)
            self.assertEqual(d1, d2)
            self.assertEqual(spy.call_count, 1)

    def test_install_conflict_check_remains_uncached(self):
        source = self.rec_root / "incoming.bin"
        source.write_bytes(b"good-bytes")
        checksum = hashlib.sha256(b"good-bytes").hexdigest()
        dest = self.inp_root / "h3_api" / "audio" / f"{checksum}.wav"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"good-bytes")

        # Prime the cache for dest.
        self.assertEqual(assets_mod.cached_file_hash(dest), checksum)

        # _install must call uncached file_hash directly rather than cached_file_hash.
        with mock.patch.object(assets_mod, "file_hash", wraps=assets_mod.file_hash) as spy:
            installed = self.assets._install(source, self.inp_root, Path("h3_api/audio") / f"{checksum}.wav", checksum)
            self.assertEqual(installed, dest.resolve())
            self.assertEqual(spy.call_count, 1)

    def test_repeated_artifact_path_hashes_file_once(self):
        artifacts_mod, artifacts = self._load_artifacts()
        artifact_id, blob = _register_artifact(
            self.records, self.rec_root, b"stable-artifact-payload" * 256
        )

        with mock.patch.object(assets_mod, "file_hash", wraps=assets_mod.file_hash) as assets_spy, \
             mock.patch.object(artifacts_mod, "file_hash", wraps=artifacts_mod.file_hash) as artifacts_spy:
            self.assertEqual(artifacts.path(artifact_id), blob.resolve())
            self.assertEqual(assets_spy.call_count, 1)
            self.assertEqual(artifacts_spy.call_count, 0)

            # Subsequent Artifacts.path calls hit the shared stat-keyed cache.
            for _ in range(5):
                self.assertEqual(artifacts.path(artifact_id), blob.resolve())
            self.assertEqual(assets_spy.call_count, 1)
            self.assertEqual(artifacts_spy.call_count, 0)

    def test_modified_artifact_bytes_raise_artifact_corrupt(self):
        _artifacts_mod, artifacts = self._load_artifacts()
        artifact_id, blob = _register_artifact(
            self.records, self.rec_root, b"original-artifact-bytes-v1"
        )

        # Prime cache.
        self.assertEqual(artifacts.path(artifact_id), blob.resolve())

        # Tamper with artifact bytes and bump mtime_ns.
        blob.write_bytes(b"tampered-artifact-bytes-v2")
        st = os.stat(blob)
        os.utime(blob, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        with self.assertRaises(APIError) as ctx:
            artifacts.path(artifact_id)
        self.assertEqual(ctx.exception.code, "artifact_corrupt")
        self.assertEqual(ctx.exception.status, 500)

    def test_deleted_artifact_file_raises_artifact_corrupt(self):
        _artifacts_mod, artifacts = self._load_artifacts()
        artifact_id, blob = _register_artifact(
            self.records, self.rec_root, b"deletable-artifact-bytes"
        )

        # Prime cache.
        self.assertEqual(artifacts.path(artifact_id), blob.resolve())

        # Deleting artifact file must still raise artifact_corrupt (500).
        blob.unlink()
        with self.assertRaises(APIError) as ctx:
            artifacts.path(artifact_id)
        self.assertEqual(ctx.exception.code, "artifact_corrupt")
        self.assertEqual(ctx.exception.status, 500)

    def test_snapshot_collision_check_remains_uncached(self):
        artifacts_mod, artifacts = self._load_artifacts()
        payload = b"TITLE: Test Sequence\n001  AX       V     C        00:00:00:00 00:00:01:00 00:00:00:00 00:00:01:00\n"
        checksum = hashlib.sha256(payload).hexdigest()

        source = self.out_root / "export.edl"
        source.write_bytes(payload)
        dest = self.rec_root / "artifacts" / f"{checksum}.edl"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)

        # Prime the shared cache for both source and colliding destination blob.
        self.assertEqual(assets_mod.cached_file_hash(source), checksum)
        self.assertEqual(assets_mod.cached_file_hash(dest), checksum)

        project = {"id": "proj_1", "revision": 1, "profile_sha256": "a" * 64}
        job = {"id": "job_1", "created": "2026-12-30T00:00:00Z"}
        descriptor = {"type": "output", "subfolder": "", "filename": "export.edl"}

        # Artifacts.snapshot must call uncached file_hash on source and destination collision.
        with mock.patch.object(artifacts_mod, "file_hash", wraps=artifacts_mod.file_hash) as file_hash_spy, \
             mock.patch.object(artifacts_mod, "cached_file_hash", wraps=artifacts_mod.cached_file_hash) as cached_spy:
            record = artifacts.snapshot(project, job, descriptor, expected_frames=24, kind="edl")
            self.assertEqual(record["sha256"], checksum)
            self.assertEqual(cached_spy.call_count, 0)
            self.assertEqual(file_hash_spy.call_count, 2)
            called_paths = [Path(call.args[0]).resolve() for call in file_hash_spy.call_args_list]
            self.assertEqual(called_paths, [source.resolve(), dest.resolve()])


if __name__ == "__main__":
    unittest.main()
