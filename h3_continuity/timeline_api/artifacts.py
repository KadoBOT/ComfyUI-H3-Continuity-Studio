"""Decode verified native media into immutable, job-bound download records."""

import copy
import hashlib
import json
import os
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import av

from .. import audio_tracks, nodes, store, timeline as rules
from .assets import cached_file_hash, contained, file_hash
from .contracts import APIError, digest
from .planning import media_units, native_status

VIDEO_ARTIFACT_EXTENSIONS = frozenset({".mp4", ".mov", ".mkv"})
AUDIO_ARTIFACT_EXTENSIONS = frozenset({".wav", ".flac"})
INTERCHANGE_ARTIFACT_EXTENSIONS = frozenset({".fcpxml", ".edl"})
SUPPORTED_ARTIFACT_EXTENSIONS = (
    VIDEO_ARTIFACT_EXTENSIONS | AUDIO_ARTIFACT_EXTENSIONS | INTERCHANGE_ARTIFACT_EXTENSIONS
)
ARTIFACT_MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".fcpxml": "application/xml",
    ".edl": "text/plain",
}


class Artifacts:
    def __init__(self, records, root):
        self.records, self.root = records, Path(root).resolve()
        self.blobs = contained(records.root, records.root / "artifacts")
        self.blobs.mkdir(parents=True, exist_ok=True)

    def _source(self, descriptor):
        filename = descriptor.get("filename")
        if (descriptor.get("type") != "output" or not isinstance(filename, str)
                or not filename or "/" in filename or "\\" in filename
                or Path(filename).name != filename):
            raise APIError("invalid_artifact", "Artifact must name a contained native output file.", status=422)
        ext = Path(filename).suffix.lower()
        if ext not in SUPPORTED_ARTIFACT_EXTENSIONS:
            raise APIError(
                "invalid_artifact",
                f"Unsupported artifact extension {ext!r}; supported: {', '.join(sorted(SUPPORTED_ARTIFACT_EXTENSIONS))}.",
                status=422,
            )
        return contained(self.root, self.root / descriptor.get("subfolder", "") / filename)

    def _inspect_video(self, path, project, descriptor, expected_frames, ext):
        fps = project.get("profile_snapshot", {}).get("output_fps", 24)
        expected_frames = descriptor.get("output_frames", round(expected_frames * fps / 24))
        try:
            with av.open(str(path)) as container:
                videos = list(container.streams.video)
                if len(videos) != 1 or abs(float(videos[0].average_rate or 0) - fps) > .0001:
                    raise ValueError()
                video_stream = videos[0]
                video_codec_name = video_stream.codec_context.name
                settings = (project["prepared"].get("production_size", {}).get("output_geometry")
                            or project.get("profile_snapshot", {}).get("output_geometry") or project["prepared"]["settings"])
                if (video_stream.width, video_stream.height) != (settings["width"], settings["height"]):
                    raise ValueError()
                audio_streams = list(container.streams.audio)
                expected_rate = descriptor.get("audio_sample_rate")
                if len(audio_streams) > 1 or (expected_rate and not audio_streams):
                    raise ValueError()
                audio_stream = audio_streams[0] if audio_streams else None
                if audio_stream is not None:
                    rate = audio_stream.sample_rate
                    channels = len(audio_stream.layout.channels)
                    if expected_rate and rate != expected_rate:
                        raise ValueError()
                    if not 1 <= channels <= 2:
                        raise ValueError()
                demux_streams = [video_stream] if audio_stream is None else [video_stream, audio_stream]
                frames, stamps, samples = 0, [], 0
                for packet in container.demux(demux_streams):
                    if packet.stream.type == "video":
                        for frame in packet.decode():
                            frames += 1
                            stamps.append(float(frame.pts * frame.time_base))
                    elif packet.stream.type == "audio":
                        for frame in packet.decode():
                            samples += frame.samples
                tol = 0.002 if ext == ".mkv" else 0.0005
                if frames != expected_frames or any(abs((b - a) - 1 / fps) > tol for a, b in zip(stamps, stamps[1:])):
                    raise ValueError()
                audio = None
                if audio_stream is not None:
                    if samples <= 0 or abs(samples / rate - frames / fps) > .1:
                        raise ValueError()
                    audio = {
                        "sample_rate": rate,
                        "channels": channels,
                        "samples": samples,
                        "duration": samples / rate,
                        "codec": audio_stream.codec_context.name,
                    }
            return {
                "extension": ext,
                "media_type": ARTIFACT_MEDIA_TYPES[ext],
                "video_codec": video_codec_name,
                "frames": frames,
                "fps": fps,
                "width": settings["width"],
                "height": settings["height"],
                "audio": audio,
            }
        except (OSError, ValueError, av.error.FFmpegError):
            raise APIError("media_invalid", "Saved media has invalid frame, timing, geometry or audio metadata.", status=422) from None

    def _inspect_audio(self, path, descriptor, ext):
        try:
            with av.open(str(path)) as container:
                streams = list(container.streams.audio)
                if len(streams) != 1:
                    raise ValueError()
                stream = streams[0]
                rate = stream.sample_rate
                channels = len(stream.layout.channels)
                samples = sum(frame.samples for frame in container.decode(stream))
                expected_rate = descriptor.get("audio_sample_rate")
                if expected_rate and rate != expected_rate:
                    raise ValueError()
                if samples <= 0 or not 1 <= channels <= 2:
                    raise ValueError()
                return {
                    "extension": ext,
                    "media_type": ARTIFACT_MEDIA_TYPES[ext],
                    "audio": {
                        "sample_rate": rate,
                        "channels": channels,
                        "samples": samples,
                        "duration": samples / rate,
                        "codec": stream.codec_context.name,
                    },
                }
        except (OSError, ValueError, av.error.FFmpegError):
            raise APIError("media_invalid", "Saved audio stem has invalid stream or sample metadata.", status=422) from None

    def _inspect_interchange(self, path, descriptor, ext):
        try:
            if ext == ".fcpxml":
                tree = ET.parse(str(path))
                root = tree.getroot()
                if root.tag != "fcpxml":
                    raise ValueError("Root element must be <fcpxml>.")
                return {
                    "extension": ext,
                    "media_type": ARTIFACT_MEDIA_TYPES[ext],
                    "interchange": {
                        "format": "fcpxml",
                        "version": root.attrib.get("version", ""),
                    },
                }
            text = Path(path).read_text(encoding="utf-8")
            stripped = text.strip()
            if not stripped or "TITLE:" not in stripped:
                raise ValueError("Invalid CMX 3600 EDL header.")
            return {
                "extension": ext,
                "media_type": ARTIFACT_MEDIA_TYPES[ext],
                "interchange": {
                    "format": "edl",
                    "version": "CMX 3600",
                },
            }
        except (OSError, UnicodeError, ValueError, ET.ParseError):
            raise APIError("media_invalid", "Saved timeline interchange file is malformed or unreadable.", status=422) from None

    def _inspect(self, path, project, descriptor, expected_frames):
        ext = Path(descriptor.get("filename") or Path(path).name).suffix.lower()
        if ext in VIDEO_ARTIFACT_EXTENSIONS:
            return self._inspect_video(path, project, descriptor, expected_frames, ext)
        if ext in AUDIO_ARTIFACT_EXTENSIONS:
            return self._inspect_audio(path, descriptor, ext)
        if ext in INTERCHANGE_ARTIFACT_EXTENSIONS:
            return self._inspect_interchange(path, descriptor, ext)
        raise APIError("invalid_artifact", f"Unsupported artifact extension {ext!r}.", status=422)

    def snapshot(self, project, job, descriptor, *, expected_frames, kind):
        source = self._source(descriptor)
        ext = Path(descriptor["filename"]).suffix.lower()
        expected_stat = descriptor.get("_expected_stat")
        temporary = contained(self.records.root, self.blobs / (uuid.uuid4().hex + ".tmp" + ext))
        try:
            stat = source.stat()
            baseline_stat = expected_stat if expected_stat is not None else (stat.st_size, stat.st_mtime_ns)
            if (stat.st_size, stat.st_mtime_ns) != baseline_stat:
                raise APIError("artifact_changed", "Native media changed while it was being snapshotted.", status=409)
            hasher = hashlib.sha256()
            copied_size = 0
            with source.open("rb") as incoming, temporary.open("xb") as outgoing:
                while chunk := incoming.read(1024 * 1024):
                    outgoing.write(chunk)
                    hasher.update(chunk)
                    copied_size += len(chunk)
                outgoing.flush()
                os.fsync(outgoing.fileno())
            checksum = hasher.hexdigest()
            after = source.stat()
            if (copied_size != baseline_stat[0]
                    or (after.st_size, after.st_mtime_ns) != baseline_stat
                    or file_hash(source) != checksum):
                raise APIError("artifact_changed", "Native media changed while it was being snapshotted.", status=409)
            metadata = self._inspect(temporary, project, descriptor, expected_frames)
            destination = contained(self.records.root, self.blobs / (checksum + ext))
            try: os.link(temporary, destination)
            except FileExistsError:
                if file_hash(destination) != checksum:
                    raise APIError("artifact_corrupt", "Immutable artifact bytes have changed.", status=500) from None
            identity = {"project_id": project["id"], "revision": project["revision"], "job_id": job["id"],
                        "unit_id": descriptor.get("unit_id"), "kind": kind, "sha256": checksum}
            identifier = "artifact_" + digest(identity)
            record = {**identity, **metadata, "api_version": 1, "id": identifier, "profile_sha256": project["profile_sha256"],
                      "created": job["created"], "size": stat.st_size, "filename": descriptor["filename"],
                      "blob": destination.relative_to(self.records.root).as_posix(),
                      "download_url": "/h3c/api/v1/artifacts/" + identifier + "/download"}
            self.records.put_immutable_blob_record("artifact", record)
            return self.get(identifier)
        except OSError:
            raise APIError("artifact_unavailable", "Native media could not be read or committed.", status=409) from None
        finally:
            temporary.unlink(missing_ok=True)

    def get(self, artifact_id):
        record = self.records.get_blob_record("artifact", artifact_id)
        return {key: copy.deepcopy(value) for key,value in record.items() if key != "blob"}

    def path(self, artifact_id):
        record = self.records.get_blob_record("artifact", artifact_id)
        path = contained(self.records.root, self.records.root / record["blob"])
        try:
            # Like Assets.path, relies on the stat-keyed immutable-blob cache
            # (on Windows NTFS, st_ctime_ns is creation time, so same-size
            # mtime-preserving in-place overwrites share a cache key);
            # write-time verification in Artifacts.snapshot remains uncached.
            if cached_file_hash(path) != record["sha256"]: raise OSError()
        except OSError:
            raise APIError("artifact_corrupt", "Immutable artifact bytes are unavailable or changed.", status=500) from None
        return path

    def _body(self, project):
        return {"name": project["sequence"], "timeline": json.dumps(project["prepared"]["timeline"]),
                "settings": project["prepared"]["settings"]}

    def _sequence_folder(self, project):
        sequence = project.get("sequence")
        if not sequence:
            return None
        return store.sequence_dir(nodes.sequences_root(), sequence)

    def _index_metadata(self, status, manifest):
        boxes = {item["id"]: item for item in status.get("boxes") or [] if "id" in item}
        bridges = {item["box"]: item for item in status.get("bridges") or [] if "box" in item}
        segments = {}
        manifest_bridges = {}
        if manifest is not None:
            for item in manifest.get("segments") or []:
                box_id = (item.get("timeline") or {}).get("box")
                if box_id is not None and box_id not in segments:
                    segments[box_id] = item
            for item in manifest.get("bridges") or []:
                box_id = item.get("box")
                if box_id is not None and box_id not in manifest_bridges:
                    manifest_bridges[box_id] = item
        return {"boxes": boxes, "bridges": bridges, "segments": segments, "manifest_bridges": manifest_bridges}

    def _stat_fingerprint(self, descriptor):
        if not hasattr(self, "root"):
            return None
        if (descriptor.get("type") != "output" or not isinstance(descriptor.get("filename"), str)
                or Path(descriptor["filename"]).name != descriptor["filename"]
                or not descriptor["filename"].endswith(".mp4")):
            return None
        source = self._source(descriptor)
        try:
            stat = source.stat()
        except OSError:
            raise APIError("artifact_unavailable", "Native media could not be read or committed.", status=409) from None
        return (stat.st_size, stat.st_mtime_ns)

    def _unit(self, project, unit, status, index=None):
        if index is None:
            folder = store.sequence_dir(nodes.sequences_root(), project["sequence"])
            index = self._index_metadata(status, store.load_manifest(folder))
        if unit["kind"] == "box":
            found = index["boxes"].get(unit["box_id"])
            entry = index["segments"].get(unit["box_id"])
        else:
            found = index["bridges"].get(unit["box_id"])
            entry = index["manifest_bridges"].get(unit["box_id"])
        is_done = found is not None and (
            found["status"] == "done" or (found["status"] == "disabled" and bool(found.get("rendered")))
        )
        if not is_done or not found.get("video") or entry is None:
            raise APIError("native_media_stale", "Required native unit is missing, stale or lacks decoded media.", status=409)
        descriptor = copy.deepcopy(found["video"]["file"])
        descriptor["unit_id"] = unit["id"]
        descriptor["audio_sample_rate"] = entry.get("audio_sample_rate")
        fps = project.get("profile_snapshot", {}).get("output_fps", 24)
        if found["video"]["frames"] != round(unit["frames"] * fps / 24) or found["video"]["fps"] != fps:
            raise APIError("native_media_stale", "Native unit metadata does not match planned timing.", status=409)
        return descriptor

    def verify_unit(self, project, job, attempt):
        if attempt["state"] != "succeeded" or attempt.get("evidence",{}).get("state") != "succeeded":
            raise APIError("native_evidence_uncertain", "Unit needs attributed terminal execution evidence.", status=409)
        folder = self._sequence_folder(project)
        with nodes.sequence_read_lock(folder):
            status = native_status(self._body(project))
            manifest = store.load_manifest(folder) if folder else None
            index = self._index_metadata(status, manifest)
            descriptor = self._unit(project, attempt["unit"], status, index)
            expected_stat = self._stat_fingerprint(descriptor)
            if expected_stat is not None:
                descriptor = {**descriptor, "_expected_stat": expected_stat}
            native_sha256 = status["unit_evidence"][attempt["unit_id"]]
        artifact = self.snapshot(project, job, descriptor, expected_frames=attempt["unit"]["frames"], kind=attempt["unit"]["kind"])
        self.records.put_blob_record("unit", {"id": project["id"] + ":" + attempt["unit_id"], "verified": True,
            "input_sha256": attempt["unit"]["input_sha256"], "native_sha256": native_sha256,
            "artifact_id": artifact["id"], "job_id": job["id"]})
        return artifact

    def finalize(self, project, job, native):
        folder = self._sequence_folder(project)
        units = media_units(job["plan"]["units"])
        with nodes.sequence_read_lock(folder):
            status = native_status(self._body(project))
            manifest = store.load_manifest(folder) if folder else None
            index = self._index_metadata(status, manifest)
            planned_snapshots = []
            for unit in units:
                descriptor = self._unit(project, unit, status, index)
                provenance = self.records.get_blob_record("unit", project["id"] + ":" + unit["id"])
                if (not provenance.get("verified") or provenance["input_sha256"] != unit["input_sha256"]
                        or provenance["native_sha256"] != status["unit_evidence"][unit["id"]]):
                    raise APIError("native_media_stale", "Native media no longer matches verified API input identity.", status=409)
                expected_stat = self._stat_fingerprint(descriptor)
                if expected_stat is not None:
                    descriptor = {**descriptor, "_expected_stat": expected_stat}
                planned_snapshots.append((unit, descriptor))
        artifacts = [
            self.snapshot(project, job, descriptor, expected_frames=unit["frames"], kind=unit["kind"])
            for unit, descriptor in planned_snapshots
        ]
        if job["selection"].get("rebuild_continuity"):
            # This job intentionally delivered one new take; dependent clips now await Render remaining.
            return artifacts
        owner = {"project_id":project["id"],"job_id":job["id"],"revision":job["revision"],
                 "profile_sha256":job["profile_sha256"],"owner_token":job["owner_token"]}
        current = native.status(project, materialize=True, managed_owner=owner, background_video=False)
        descriptor = current.get("full_video")
        if not current.get("ok") or not descriptor:
            raise APIError("full_video_unavailable", "Full video could not be materialized with every planned bridge.", status=409)
        rate = next((item["audio"]["sample_rate"] for item in artifacts if item.get("audio")),None)
        soundtrack = sorted((clip for clip in project["prepared"]["timeline"].get("audio_clips",[])
                             if clip.get("in_full_video") is True),key=lambda clip:int(clip["slot"][5:]))
        parsed_tl = None
        if soundtrack:
            # Native placement uses the first marked soundtrack's effective clock/rate,
            # which can differ from the generated H3 unit waveforms or superseded original upload.
            slot = soundtrack[0]["slot"]
            replacements = project["prepared"]["timeline"].get("reference_replacements") or {}
            if slot in replacements:
                replacement_asset = next((asset for asset in project["assets"] if any(
                    binding.get("kind") == "reference_replacement" and binding.get("slot") == slot
                    for binding in asset["bindings"])), None)
                if replacement_asset is not None:
                    rate = self.records.get_blob_record("asset", replacement_asset["asset_id"])["media"]["sample_rate"]
                else:
                    if manifest is None and folder:
                        manifest = store.load_manifest(folder)
                    parsed_tl = rules.parse(json.dumps(project["prepared"]["timeline"]))
                    effective_file = audio_tracks.marked(parsed_tl, (manifest or {}).get("reference_audio"))[0]["file"]
                    rate = audio_tracks.metadata(effective_file)["sample_rate"]
            else:
                asset = next(asset for asset in project["assets"] if any(
                    binding.get("kind") == "audio_clip" and binding.get("slot") == slot
                    for binding in asset["bindings"]))
                rate = self.records.get_blob_record("asset",asset["asset_id"])["media"]["sample_rate"]
        fps = project.get("profile_snapshot", {}).get("output_fps", 24)
        unit_counts = [
            unit["frames"]
            for unit in units
            if unit.get("delta_frames", unit["frames"]) > 0
        ]
        if parsed_tl is None:
            parsed_tl = rules.parse(json.dumps(project["prepared"]["timeline"]))
        if rules.is_loop_trim_active(parsed_tl) and unit_counts:
            if unit_counts[-1] > 1:
                unit_counts[-1] -= 1
            elif len(unit_counts) > 1 and unit_counts[-1] == 1:
                unit_counts.pop()
        descriptor = {**descriptor, "audio_sample_rate": rate,
                      "output_frames": sum(round(count * fps / 24) for count in unit_counts)}
        artifacts.append(self.snapshot(project,job,descriptor,expected_frames=job["plan"]["total_frames"],kind="full_video"))
        return artifacts

# static-configuration-interop-v1

# captured-api-delivery-v2

# configured-production-size-v1
