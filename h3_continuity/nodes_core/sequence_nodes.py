"""ComfyUI nodes: H3C_Sequence, H3C_Continue, H3C_ContinuationModel, H3C_SigmasTail."""

import os

import folder_paths
import torch
from comfy_api.latest import io

from .. import latents, run_record, store, timing, validation
from ..node_contracts import CATEGORY, SegmentType, SequenceType
from ..sequence_auth import authorize_sequence, sequence_owner
from .locks import (
    SegmentPlan,
    SequenceRef,
    _plural,
    sequences_root,
)

def prepare_segment(sequence, latent, context_frames, carry_audio, positive=None, negative=None, node="H3 Continue", *, audio_context_frames=0,
                    noise_vae=None, audio_feather=0, audio_continuation="freeze"):
    """Carries the end of the previous segment into `latent`. Returns the latent, the conditionings
    without guides inside the carried frames, the SegmentPlan for H3 Save Segment and the number of
    removed guides. Without a previous latent nothing is carried and `latent` is returned as is."""
    video, audio = latents.split_h3_latent(latent, node)
    frames = timing.frames_for_tokens(video.shape[2])
    size = tuple(video.shape[3:])
    if sequence.video is None:
        return latent, positive, negative, SegmentPlan(sequence, 0, 0, frames, size, None, None), 0
    context = int(context_frames)
    out, carried_video, carried_audio, ticks = latents.build_continuation(
        latent, sequence.video, sequence.audio, context, carry_audio, node=node, audio_context_frames=audio_context_frames,
        noise_vae=noise_vae, audio_feather=audio_feather, audio_continuation=audio_continuation)
    positive, removed_positive = latents.drop_guides_before(positive, context)
    negative, removed_negative = latents.drop_guides_before(negative, context)
    if carry_audio and audio_continuation == "guide" and sequence.audio is not None:
        if positive is None:
            raise ValueError(f"{node}: audio_continuation='guide' requires a connected positive conditioning.")
        source_frames = timing.frames_for_tokens(sequence.video.shape[2])
        guide_audio, target_start, _ = latents.extract_audio_guide(
            source_frames, sequence.audio, context, audio_context_frames
        )
        positive = latents.inject_audio_guide(positive, guide_audio, target_start, max_ticks=int(audio.shape[-1]))
    plan = SegmentPlan(sequence, context, ticks, frames, size, carried_video, carried_audio,
                       audio_continuation=audio_continuation if carry_audio else "freeze")
    plan.carried_audio_start = timing.ticks_for_frames(context) - ticks if ticks else 0
    return out, positive, negative, plan, max(removed_positive, removed_negative)


class H3C_Sequence(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_Sequence",
            hidden=[io.Hidden.extra_pnginfo],
            display_name="H3 Sequence",
            category=CATEGORY,
            description="Deprecated: use H3 Timeline. Picks the long-video sequence and the segment this run "
                        "continues. Connect sequence to H3 Continue and last_frame to your first-frame, reference "
                        "or prompt nodes.",
            is_deprecated=True,
            inputs=[
                io.String.Input("name", default="sequence", tooltip="Folder under output/h3_sequences."),
                io.Int.Input("continue_from", default=-1, min=-1, max=9999,
                             tooltip="-1 continues the latest segment. N continues segment N; saving replaces "
                                     "N+1 and later, keeping the old takes in takes/. 0 starts over as segment 1."),
                io.Image.Input("start_image", optional=True,
                               tooltip="Returned as last_frame when there is no previous segment, so segment 1 "
                                       "can use the same wiring."),
            ],
            outputs=[
                SequenceType.Output(display_name="sequence"),
                io.Image.Output(display_name="last_frame"),
                io.String.Output(display_name="previous_description"),
                io.String.Output(display_name="info"),
            ],
        )

    @classmethod
    def fingerprint_inputs(cls, name, continue_from, **kwargs):
        if not isinstance(name, str):
            return float("nan")
        return validation.safe_fingerprint(
            lambda: f"{store.manifest_fingerprint(store.sequence_dir(sequences_root(), name))}:{continue_from}"
        )

    @classmethod
    def validate_inputs(cls, name=None, continue_from=None, **kwargs):
        checks = [
            validation.validate_int_range(continue_from, label="continue_from", min_value=-1, max_value=9999,
                                          node="H3 Sequence"),
        ]
        if name is not None:
            if not isinstance(name, str):
                checks.append("H3 Sequence: name must be a string.")
            else:
                checks.append(validation.validate_callable(store.validate_name, name))
        return validation.first_error(*checks)

    @classmethod
    def execute(cls, name, continue_from, start_image=None) -> io.NodeOutput:
        from ..sequence_auth import authorize_sequence, sequence_owner
        authorize_sequence(name, sequence_owner(cls), "sequence")
        folder = store.sequence_dir(sequences_root(), name)
        name = os.path.basename(folder)
        manifest = store.load_manifest(folder)
        base, index = store.resolve_base(manifest, continue_from)
        video = audio = None
        description = ""
        if base is None:
            last_frame = start_image if start_image is not None else torch.zeros(1, 64, 64, 3)
        else:
            video, audio = store.load_segment_latents(folder, base)
            last_frame = store.load_last_frame(folder, base)
            if last_frame is None:
                width, height = latents.pixel_size(video)
                last_frame = torch.zeros(1, height, width, 3)
            description = base.get("description", "")
        count = len(manifest["segments"])
        info = f"sequence '{name}': "
        info += f"{count} {_plural(count, 'segment')}, {store.sequence_seconds(manifest):.1f} s. " if count else "new. "
        info += f"This run writes segment {index}" + (f", continuing from segment {base['index']}." if base else ".")
        if index <= count:
            moved = f"segments {index}-{count}" if count > index else f"segment {index}"
            info += f" Saving it moves {moved} to takes/."
        return io.NodeOutput(SequenceRef(name, folder, index, base, video, audio), last_frame, description, info)


class H3C_Continue(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_Continue",
            display_name="H3 Continue",
            category=CATEGORY,
            description="Deprecated: use H3 Timeline. Place between the H3 conditioning node and the sampler. "
                        "Copies the end of the previous segment's latent (video and audio) into the start of this "
                        "run and freezes it, so the new segment continues the motion and sound. On the first "
                        "segment it changes nothing.",
            is_deprecated=True,
            inputs=[
                SequenceType.Input("sequence"),
                io.Latent.Input("latent", tooltip="This run's H3 audio+video latent, e.g. from MiniMax H3 Image to "
                                                  "Video or Reference to Video."),
                io.Combo.Input("context_frames", options=list(timing.CONTEXT_OPTIONS), default="39",
                               tooltip="Frames carried from the previous segment: 22 = 0.9 s, 39 = 1.6 s, 90 = 3.75 s, "
                                       "141 = 5.9 s. Longer carries more memory but leaves fewer new frames."),
                io.Boolean.Input("carry_audio", default=True,
                                 tooltip="Also carry and freeze the matching audio. Off: the whole soundtrack "
                                         "is generated fresh."),
                io.Conditioning.Input("positive", optional=True,
                                      tooltip="Guides that land inside the carried frames are removed."),
                io.Conditioning.Input("negative", optional=True),
                io.Int.Input('audio_context_frames', optional=True, default=0, min=0,
                             tooltip='Incoming audio context in 24 fps frames; 0 follows video. Longer requests are bounded to the video context. Ending pins stay full length.'),
                io.Combo.Input('audio_continuation', options=['freeze', 'guide'], default='freeze', optional=True,
                               tooltip='freeze: freeze carried audio in the target latent. guide: keep target audio free (audio_mask=1.0) and condition via native cond_audio keyframe.'),
            ],
            outputs=[
                io.Latent.Output(display_name="latent"),
                io.Conditioning.Output(display_name="positive"),
                io.Conditioning.Output(display_name="negative"),
                SegmentType.Output(display_name="segment"),
                io.String.Output(display_name="info"),
            ],
        )

    @classmethod
    def validate_inputs(cls, context_frames=None, audio_context_frames=None, audio_continuation=None, **kwargs):
        return validation.first_error(
            validation.validate_context_frames(context_frames, timing.CONTEXT_OPTIONS, node="H3 Continue"),
            validation.validate_int_range(audio_context_frames, label="audio_context_frames", min_value=0,
                                          node="H3 Continue"),
            validation.validate_choice(audio_continuation, ("freeze", "guide"), label="audio_continuation",
                                       node="H3 Continue"),
        )

    @classmethod
    def execute(cls, sequence, latent, context_frames, carry_audio, positive=None, negative=None,
                audio_context_frames=0, audio_continuation="freeze") -> io.NodeOutput:
        out, positive, negative, plan, removed = prepare_segment(
            sequence, latent, context_frames, carry_audio, positive, negative,
            audio_context_frames=audio_context_frames, audio_continuation=audio_continuation)
        frames = plan.frames
        if sequence.video is None:
            info = (f"Segment {sequence.index}: first segment, nothing carried; "
                    f"{frames} frames ({timing.seconds(frames):.2f} s).")
            return io.NodeOutput(out, positive, negative, plan, info)
        context, ticks = plan.context_frames, plan.carried_ticks
        new = frames - context
        info = (f"Segment {sequence.index}: carrying the last {context} frames ({timing.seconds(context):.2f} s)"
                + (f" and {ticks} audio ticks" if ticks else ", video only")
                + f" of segment {sequence.base['index']}; {new} new frames ({timing.seconds(new):.2f} s).")
        if removed:
            info += f" Removed {removed} {_plural(removed, 'guide')} inside the carried frames."
        if plan.carried_audio_start:
            info += f" Audio frozen at target ticks {plan.carried_audio_start}–{plan.carried_audio_start + ticks}."
        return io.NodeOutput(out, positive, negative, plan, info)


class H3C_ContinuationModel(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_ContinuationModel",
            display_name="H3 Continuation Model",
            category=CATEGORY,
            description="Samples boxes that continue the box before (and bridges) with continuation_model, for "
                        "example the model with a LoRA trained for continuations, and every other box with model.",
            inputs=[
                io.Model.Input("model", tooltip="The model for boxes that start fresh or cut."),
                SegmentType.Input("segment", tooltip="From H3 Timeline or H3 Continue."),
                io.Model.Input("continuation_model", optional=True,
                               tooltip="The model for continuing boxes. Unconnected: every box uses model."),
            ],
            outputs=[io.Model.Output(display_name="model")],
        )

    @classmethod
    def execute(cls, model, segment, continuation_model=None) -> io.NodeOutput:
        continues = segment.carried_video is not None
        return io.NodeOutput(continuation_model if continues and continuation_model is not None else model)


def _iter_router_loras(lora_stack=None, lora_overrides=None):
    """Yield ordered (lora_name, strength_model, strength_clip) tuples from lora_stack then per-clip overrides."""
    for item in lora_stack or ():
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        name = item[0]
        if not isinstance(name, str) or not name.strip() or name in ("None",):
            continue
        sm = float(item[1])
        sc = float(item[2]) if len(item) >= 3 and item[2] is not None else 0.0
        if sm == 0.0 and sc == 0.0:
            continue
        yield (name.strip(), sm, sc)
    for override in lora_overrides or ():
        if not isinstance(override, dict) or not override.get("enabled", True):
            continue
        name = override.get("name")
        if not isinstance(name, str) or not name.strip() or name in ("None",):
            continue
        sm = float(override.get("strength_model", 1.0))
        sc_raw = override.get("strength_clip")
        sc = 0.0 if sc_raw is None else float(sc_raw)
        if sm == 0.0 and sc == 0.0:
            continue
        yield (name.strip(), sm, sc)


def apply_clip_loras(model, clip, segment, continuation_model=None, lora_stack=None):
    """Select base vs continuation model and apply optional lora_stack + per-clip lora_overrides in order
    without mutating the shared upstream base model."""
    continues = getattr(segment, "carried_video", None) is not None
    active_model = continuation_model if continues and continuation_model is not None else model
    active_clip = clip
    overrides = getattr(segment, "lora_overrides", None)
    entries = list(_iter_router_loras(lora_stack=lora_stack, lora_overrides=overrides))
    if not entries:
        return active_model, active_clip
    import comfy.sd
    import comfy.utils
    for lora_name, strength_model, strength_clip in entries:
        lora_path = folder_paths.get_full_path("loras", lora_name)
        if not lora_path:
            raise ValueError(f"H3 Clip LoRA Router: LoRA '{lora_name}' was not found in models/loras.")
        lora_sd = comfy.utils.load_torch_file(lora_path, safe_load=True)
        eff_clip_strength = strength_clip if active_clip is not None else 0.0
        active_model, active_clip = comfy.sd.load_lora_for_models(
            active_model, active_clip, lora_sd, strength_model, eff_clip_strength
        )
    return active_model, active_clip


class H3C_ClipLoraRouter(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_ClipLoraRouter",
            display_name="H3 Clip LoRA Router",
            category=CATEGORY,
            description="Routes fresh vs. continuing models like H3 Continuation Model and applies an optional "
                        "LORA_STACK followed by the active clip's per-box LoRA overrides without mutating the "
                        "shared base model.",
            inputs=[
                io.Model.Input("model", tooltip="The model for boxes that start fresh or cut."),
                SegmentType.Input("segment", tooltip="From H3 Timeline or H3 Continue."),
                io.Clip.Input("clip", optional=True,
                              tooltip="Optional CLIP model for LoRAs that specify strength_clip."),
                io.Model.Input("continuation_model", optional=True,
                               tooltip="The model for continuing boxes. Unconnected: every box uses model."),
                io.Custom("LORA_STACK").Input("lora_stack", optional=True,
                                              tooltip="Optional base LoRA stack applied before per-clip overrides."),
            ],
            outputs=[
                io.Model.Output(display_name="model"),
                io.Clip.Output(display_name="clip"),
            ],
        )

    @classmethod
    def execute(cls, model, segment, clip=None, continuation_model=None, lora_stack=None) -> io.NodeOutput:
        patched_model, patched_clip = apply_clip_loras(
            model, clip, segment, continuation_model=continuation_model, lora_stack=lora_stack
        )
        return io.NodeOutput(patched_model, patched_clip)


class H3C_SigmasTail(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_SigmasTail",
            display_name="H3 Sigmas Tail",
            category=CATEGORY,
            description="Experimental. Raises (or lowers) the last noise levels before zero, so a distilled model "
                        "settles less fine detail in its final step. With segment, only continuing boxes change.",
            inputs=[
                io.Sigmas.Input("sigmas"),
                io.Int.Input("tail_steps", default=3, min=1, max=20, tooltip="Levels before the final zero to move."),
                io.Float.Input("strength", default=0.5, min=-0.9, max=3.0, step=0.05,
                               tooltip="Above 0 raises the tail toward the level before it; 0 changes nothing."),
                SegmentType.Input("segment", optional=True,
                                  tooltip="From H3 Timeline: fresh and cut boxes keep their schedule."),
            ],
            outputs=[io.Sigmas.Output(display_name="sigmas")],
        )

    @classmethod
    def validate_inputs(cls, tail_steps=None, strength=None, **kwargs):
        return validation.first_error(
            validation.validate_int_range(tail_steps, label="tail_steps", min_value=1, max_value=20,
                                          node="H3 Sigmas Tail"),
            validation.validate_float_range(strength, label="strength", min_value=-0.9, max_value=3.0,
                                            node="H3 Sigmas Tail"),
        )

    @classmethod
    def execute(cls, sigmas, tail_steps, strength, segment=None) -> io.NodeOutput:
        values = [float(value) for value in sigmas]
        end = len(values) - 1 if values and values[-1] == 0 else len(values)
        start = max(1, end - int(tail_steps))
        if not strength or (segment is not None and segment.carried_video is None) or start >= end:
            return io.NodeOutput(sigmas)
        # each moved level keeps its ratio to the level above the tail, raised to 1 / (1 + strength)
        anchor = values[start - 1]
        for index in range(start, end):
            values[index] = min(anchor * (values[index] / anchor) ** (1 / (1 + strength)),
                                values[index - 1] * 0.999)
        return io.NodeOutput(torch.tensor(values, dtype=sigmas.dtype, device=sigmas.device))

