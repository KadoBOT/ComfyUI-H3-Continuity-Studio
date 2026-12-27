"""H3C_Timeline ComfyUI node delegating execution paths to focused submodules."""

from ..node_contracts import StillRecipeType
from ..node_contracts import StoryType
from .. import audio_tracks
from .. import nodes as continuity
from comfy_api.latest import io
import json
import os
from .. import reference_replacements
from .. import refmods
from .. import timeline as rules
from .. import store
from .. import studio_pictures
from .. import timing
from .. import validation
from .. import voice_clips
from .helpers import (
    AUDIO_SLOTS,
    EMPTY_TIMELINE,
    IMAGE_SLOTS,
    MAX_RESOLUTION,
    saved_manifest,
)
from .media_frames import (
    _resolve_loop_source,
)
from .execute_runner import execute as _execute_impl
from .patch_runner import (
    _render_ai_chunk_patch as _render_ai_chunk_patch_impl,
    _render_audio_patch as _render_audio_patch_impl,
    _render_keyframe_chunk_patch as _render_keyframe_chunk_patch_impl,
    patch as _patch_impl,
)
from .ops_runner import (
    bridge as _bridge_impl,
    finish as _finish_impl,
    flatten as _flatten_impl,
    layer as _layer_impl,
    replace as _replace_impl,
)

class H3C_Timeline(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_Timeline",
            hidden=[io.Hidden.extra_pnginfo],
            display_name="H3 Timeline",
            category=continuity.CATEGORY,
            description="Draw the video as boxes, one H3 generation each, and mention the connected references in "
                        "the prompts as @image1, @video1, @video_audio1 or @audio1. Every queued run renders the next box that needs it, "
                        "or use the selected box's Generate/Regenerate button to render it alone. Saved neighbors "
                        "anchor its beginning and ending. Takes the place of H3 Sequence, the H3 Image to Video or "
                        "Reference to Video node and H3 Continue; connect segment to H3 Save Segment.",
            inputs=[
                io.Clip.Input("clip", optional=True),
                io.Vae.Input("vae", optional=True),
                io.Vae.Input("audio_vae", optional=True,
                             tooltip="Audio VAE for @audio references; without it they only label the prompt."),
                io.String.Input("name", default="timeline", tooltip="Folder under output/h3_sequences."),
                io.Int.Input("width", default=1344, min=32, max=MAX_RESOLUTION, step=32),
                io.Int.Input("height", default=768, min=32, max=MAX_RESOLUTION, step=32),
                io.Combo.Input("context_frames", options=list(timing.CONTEXT_OPTIONS), default="39",
                               tooltip="Frames each box carries from the box before it: 22 = 0.9 s, 39 = 1.6 s, 90 = 3.75 s, "
                                       "141 = 5.9 s."),
                io.Boolean.Input("carry_audio", default=True, tooltip="Also carry and freeze the matching audio."),
                io.Combo.Input("ref_image_size", options=["match", "max"], default="match",
                               tooltip="Reference image sizing, as in MiniMax H3 Reference to Video."),
                io.String.Input("timeline", default=EMPTY_TIMELINE, multiline=True,
                                tooltip="The boxes as JSON, written by the timeline editor."),
                io.Autogrow.Input("images", optional=True, template=io.Autogrow.TemplateNames(
                    io.Image.Input("image", lazy=True), names=IMAGE_SLOTS, min=0)),
                io.Autogrow.Input("audios", optional=True, template=io.Autogrow.TemplateNames(
                    io.Audio.Input("audio", lazy=True), names=AUDIO_SLOTS, min=0)),
                io.Conditioning.Input("negative", optional=True),
                StillRecipeType.Input("still_recipe", optional=True, raw_link=True, lazy=True,
                                      tooltip="Native still generator recipe; video rendering never evaluates it."),
                io.Image.Input("still_image", optional=True, raw_link=True, lazy=True,
                               tooltip="The IMAGE output of your own image workflow, wrapped in a subgraph whose inputs are "
                                       "named prompt and seed (optionally width, height, negative, and one "
                                       "IMAGE input per reference picture). The Studio generates stills through it; "
                                       "video rendering never evaluates it."),
                StoryType.Input("story", optional=True, lazy=True,
                                tooltip="From H3 Story, which writes this Timeline's prompts. Renders never wait "
                                        "for it."),
                io.Autogrow.Input("videos", optional=True, template=io.Autogrow.TemplateNames(
                    io.Image.Input("video", lazy=True, tooltip="Reference video frame batch at 24 fps."),
                    names=rules.VIDEO_SLOTS, min=0)),
                io.Autogrow.Input("video_audios", optional=True, template=io.Autogrow.TemplateNames(
                    io.Audio.Input("video_audio", lazy=True, tooltip="Optional soundtrack of the same-numbered video. "
                                   "Mention @video_audio1 to select video1's soundtrack; ordinary @audio inputs are standalone."),
                    names=rules.VIDEO_AUDIO_SLOTS, min=0)),
                io.Int.Input('audio_context_frames', optional=True, default=0, min=0,
                             tooltip='Incoming audio context in 24 fps frames; 0 follows video. Bounded to video context. Following-neighbour ending pins stay full length.'),
                io.String.Input("project_id", default="", optional=True, advanced=True,
                                tooltip="Unified Studio project identifier under user/__system/h3c_projects."),
                io.String.Input(
                    "text_generator",
                    optional=True,
                    force_input=True,
                    raw_link=True,
                    lazy=True,
                    tooltip="Optional Generate Text (TextGenerateV2) or LLM node for Studio Story writing. "
                            "Video rendering never evaluates it. Note: MiniMax H3's CLIP is truncated at layer 50; "
                            "wire a generative CLIP such as Qwen3-VL or Gemma into Generate Text.",
                ),
                io.Boolean.Input(
                    "pin_target_audio",
                    default=False,
                    optional=True,
                    tooltip="Pin the active audio lane (e.g. Stereo-Stem Packer on audio1) directly into the target "
                            "audio latent with noise_mask = 0.0 (for Stereo-Stem AudioLock / audio-reactive LoRAs) "
                            "instead of sending it as ref_audios.",
                ),
            ],
            outputs=[
                io.Conditioning.Output(display_name="positive"),
                io.Conditioning.Output(display_name="negative"),
                io.Latent.Output(display_name="latent"),
                continuity.SegmentType.Output(display_name="segment"),
                io.Int.Output(display_name="seed"),
                io.String.Output(display_name="prompt"),
                io.String.Output(display_name="info"),
            ],
        )

    @classmethod
    def fingerprint_inputs(cls, name, **kwargs):
        raw_tl = kwargs.get("timeline")
        if isinstance(raw_tl, str) and "render_continuous_export" in raw_tl:
            try:
                loaded_tl = json.loads(raw_tl or "{}")
                if isinstance(loaded_tl, dict) and loaded_tl.get("render_continuous_export"):
                    return float("nan")
            except ValueError:
                pass
        def _compute():
            folder = store.sequence_dir(continuity.sequences_root(), name)
            parsed = rules.parse(kwargs.get("timeline") or EMPTY_TIMELINE)
            reference_replacements.refmods(parsed)
            refmods.resolve(parsed)
            value = (store.manifest_fingerprint(folder), [ref.get("stamp") for ref in parsed.refmods])
            sources = {source + 1 for index in range(len(parsed.boxes)) for source, _, _ in rules.memory_sources(parsed, index)}
            if sources:
                entries = {entry["index"]: entry for entry in saved_manifest(folder, parsed)["segments"]}
                stamps = []
                for index in sorted(sources):
                    entry = entries.get(index)
                    if entry and (store.has_segment_latents(folder, entry) or store.has_segment_media(folder, entry)):
                        stamps.append((index, *store.latent_stamp(folder, entry)))
                    else:
                        stamps.append((index, None))
                value += (stamps,)
            if parsed.audio_clips:
                value += (audio_tracks.fingerprint(parsed),)
            if parsed.pictures:
                value += (studio_pictures.fingerprint(parsed),)
            if parsed.reference_replacements:
                value += (reference_replacements.fingerprint(parsed),)
            if rules.is_loop_enabled(parsed):
                fp_manifest = saved_manifest(folder, parsed)
                loop_info = _resolve_loop_source(
                    folder, os.path.basename(folder), parsed, fp_manifest,
                    context=int(kwargs.get("context_frames", 39)),
                )
                value += (("loop", loop_info["source_record"] if loop_info else None),)
            return (*value, voice_clips.fingerprint(parsed)) if parsed.voice_clips else value

        if not isinstance(name, str):
            return float("nan")
        return validation.safe_fingerprint(_compute)

    @classmethod
    def validate_inputs(
        cls,
        name=None,
        width=None,
        height=None,
        context_frames=None,
        ref_image_size=None,
        timeline=None,
        audio_context_frames=None,
        **kwargs,
    ):
        checks = [
            validation.validate_dimension(width, label="width", min_value=32, max_value=MAX_RESOLUTION,
                                          multiple=32, node="H3 Timeline"),
            validation.validate_dimension(height, label="height", min_value=32, max_value=MAX_RESOLUTION,
                                          multiple=32, node="H3 Timeline"),
            validation.validate_context_frames(context_frames, timing.CONTEXT_OPTIONS, node="H3 Timeline"),
            validation.validate_choice(ref_image_size, ("match", "max"), label="ref_image_size", node="H3 Timeline"),
            validation.validate_int_range(audio_context_frames, label="audio_context_frames", min_value=0,
                                          node="H3 Timeline"),
        ]
        if name is not None:
            if not isinstance(name, str):
                checks.append("H3 Timeline: name must be a string.")
            else:
                checks.append(validation.validate_callable(store.validate_name, name))
        if timeline is not None:
            tl_err = validation.validate_timeline_json(timeline, rules.parse, node="H3 Timeline")
            checks.append(tl_err)
            if tl_err is None:
                raw = json.loads(timeline or "{}")
                if isinstance(raw, dict):
                    render_seed = raw.get("render_seed")
                    if render_seed is not None and (type(render_seed) is not int or not 0 <= render_seed <= rules.MAX_SEED):
                        checks.append(f"H3 Timeline: render_seed must be a whole number from 0 to {rules.MAX_SEED}")
                    unfreeze_ending = raw.get("unfreeze_ending", False)
                    if type(unfreeze_ending) is not bool:
                        checks.append("H3 Timeline: unfreeze_ending must be true or false")
                    elif unfreeze_ending and raw.get("render_box") is None:
                        checks.append("H3 Timeline: unfreeze_ending requires render_box")
                    elif unfreeze_ending and raw.get("rebuild_continuity") is not None:
                        checks.append("H3 Timeline: unfreeze_ending cannot be combined with rebuild_continuity")
        return validation.first_error(*checks)

    @classmethod
    def check_lazy_status(cls, timeline="{}", images=None, audios=None, videos=None, video_audios=None, **kwargs):
        raw = None
        try:
            if isinstance(timeline, str):
                loaded_raw = json.loads(timeline or "{}")
                if isinstance(loaded_raw, dict):
                    raw = loaded_raw
        except ValueError:
            pass
        if raw is not None and (raw.get("render_flatten") is not None or raw.get("render_continuous_export")):
            return []
        parsed = rules.parse(timeline)
        disabled = parsed.disabled_refs
        replacements = reference_replacements.effective(parsed)
        context = int(kwargs.get("context_frames", 39))
        if raw is not None and raw.get("render_patch") is not None:
            patch_id = raw.get("render_patch")
            found_patch = next(
                (p for box_patches in getattr(parsed, "patches", ()) for p in box_patches if p.get("id") == patch_id),
                None,
            )
            if found_patch is None:
                return []
            if found_patch.get("kind") == "audio_patch":
                if (found_patch.get("audio_mode") or "mute") in ("mute", "duck"):
                    return []
                mentioned = {name for kind, name in rules.mentions(found_patch.get("prompt") or "") if kind == "audio"}
                pools = (audios,)
            else:
                mentioned = {name for _, name in rules.mentions(found_patch.get("prompt") or "")}
                mentioned |= {
                    name.replace("video_audio", "video")
                    for name in list(mentioned)
                    if name.startswith("video_audio")
                }
                pools = (images, audios, videos, video_audios)
            required = {
                reference_replacements.origin(slot, replacements).get("source")
                for slot in mentioned
                if slot in replacements and not rules.reference_disabled(slot, disabled)
            }
            return [
                key
                for pool in pools
                if isinstance(pool, dict)
                for slot, (value, key) in pool.items()
                if value is None and (
                    slot in required
                    or (slot in mentioned and slot not in replacements and not rules.reference_disabled(slot, disabled))
                )
            ]
        slots = [rules.box_slots(parsed, index, context) for index in range(len(parsed.boxes))]
        used = {name for item in slots for name in (*item.references, *item.audios, item.first, item.last) if name}
        overridden = {name for index, box in enumerate(parsed.boxes)
                      for name, effective in ((box.first if rules.is_fresh(parsed, index) else "", slots[index].first),
                                              (box.last, slots[index].last)) if name and not effective}
        required = {reference_replacements.origin(slot, replacements).get('source') for slot in replacements
                    if not rules.reference_disabled(slot, disabled)}
        unused_endpoints = overridden - used - required
        # Empty autogrow groups arrive as ({}, group_name); populated groups map slots to (value, key).
        # Never request the Story, text_generator, or still recipe links, or disabled reference branches.
        return [key for pool in (images, audios, videos, video_audios) if isinstance(pool, dict)
                for slot, (value, key) in pool.items()
                if value is None and slot not in unused_endpoints and (slot in required or (slot not in replacements
                                      and not rules.reference_disabled(slot, disabled)))]

    @classmethod
    def execute(cls, *args, **kwargs):
        return _execute_impl(cls, *args, **kwargs)

    @classmethod
    def patch(cls, *args, **kwargs):
        return _patch_impl(cls, *args, **kwargs)

    @classmethod
    def _render_ai_chunk_patch(cls, *args, **kwargs):
        return _render_ai_chunk_patch_impl(cls, *args, **kwargs)

    @classmethod
    def _render_keyframe_chunk_patch(cls, *args, **kwargs):
        return _render_keyframe_chunk_patch_impl(cls, *args, **kwargs)

    @classmethod
    def _render_audio_patch(cls, *args, **kwargs):
        return _render_audio_patch_impl(cls, *args, **kwargs)

    @classmethod
    def layer(cls, *args, **kwargs):
        return _layer_impl(cls, *args, **kwargs)

    @classmethod
    def bridge(cls, *args, **kwargs):
        return _bridge_impl(cls, *args, **kwargs)

    @classmethod
    def replace(cls, *args, **kwargs):
        return _replace_impl(cls, *args, **kwargs)

    @classmethod
    def flatten(cls, *args, **kwargs):
        return _flatten_impl(cls, *args, **kwargs)

    @classmethod
    def finish(cls, *args, **kwargs):
        return _finish_impl(cls, *args, **kwargs)
