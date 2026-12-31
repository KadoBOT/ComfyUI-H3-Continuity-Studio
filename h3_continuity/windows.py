"""H3 Context Windows: ComfyUI's MiniMax H3 context-window node with lengths snapped to H3's 17k+5 frame grid."""

from comfy_api.latest import io

from . import latents, riflex, seam_refiner, store, timing, validation

CATEGORY = "H3 Continuity"
SegmentType = io.Custom("H3C_SEGMENT")
NEEDS_CORE = ("This ComfyUI has no MiniMax H3 context windows (Comfy-Org/ComfyUI pull request 17425); update ComfyUI "
              "to use H3 Context Windows.")
REFINE_MODES = ("full_chain", "seams_only")


def _core():
    try:
        from comfy_extras.nodes_context_windows import MiniMaxH3ContextWindowsNode
    except ImportError:
        return None
    return MiniMaxH3ContextWindowsNode


def apply(
    model,
    context_length,
    context_overlap,
    fuse_method,
    freenoise,
    split_conds_to_windows,
    core=None,
    *,
    riflex_extrapolation=False,
    riflex_safety_gamma=riflex.DEFAULT_SAFETY_GAMMA,
):
    """(model with windows, settings used); raises RuntimeError when ComfyUI lacks the core node."""
    core = core or _core()
    if core is None:
        raise RuntimeError(NEEDS_CORE)
    riflex_mode = riflex.normalize_riflex_mode(riflex_extrapolation)
    length, overlap = timing.window_settings(context_length, context_overlap)
    out = core.execute(model, length, overlap, fuse_method, freenoise, split_conds_to_windows=split_conds_to_windows)
    patched = out.args[0]
    if patched is not model and isinstance(getattr(patched, "model_options", None), dict):
        if patched.model_options is getattr(model, "model_options", None):
            patched.model_options = dict(patched.model_options)
        patched.model_options["h3c_context_windows"] = {
            "context_length": length,
            "context_overlap": overlap,
        }
    used = {"context_length": length, "context_overlap": overlap, "riflex_mode": riflex_mode}
    if riflex_mode != "off":
        patched, receipt = riflex.patch_model(
            patched,
            mode=riflex_mode,
            safety_gamma=riflex_safety_gamma,
        )
        used["riflex_receipt"] = receipt
    return patched, used


class H3C_ContextWindows(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_ContextWindows",
            display_name="H3 Context Windows",
            category=CATEGORY,
            description="Sample a box longer than one window in overlapping H3 context windows. Wraps ComfyUI's "
                        "MiniMax H3 Context Windows, which keeps video, audio, first/last-frame guides and "
                        "references in step per window, and snaps length and overlap to H3's 17k+5 frame grid. "
                        "Connect segment to automatically skip windowing on clips that fit in one window "
                        "(RIFLEx extrapolation still applies when enabled on skipped single-window clips longer "
                        "than 362 frames).",
            inputs=[
                io.Model.Input("model"),
                io.Int.Input("context_length", default=124, min=22, max=1000, step=17,
                             tooltip="Frames sampled together in one window; snapped to 17k+5."),
                io.Int.Input("context_overlap", default=39, min=5, max=1000, step=17,
                             tooltip="Frames shared by neighboring windows; snapped to 17k+5 and kept shorter "
                                     "than the window."),
                io.Combo.Input("fuse_method", options=["pyramid", "relative", "flat", "overlap-linear"],
                               default="pyramid", advanced=True),
                io.Boolean.Input("freenoise", default=True, advanced=True,
                                 tooltip="Shuffle noise per window so neighbors blend better."),
                io.Boolean.Input("split_conds_to_windows", default=False, advanced=True),
                SegmentType.Input("segment", optional=True,
                                  tooltip="Optional H3 segment plan; when connected, skips context windows for "
                                          "clips that fit inside one window or at most min_frames (RIFLEx "
                                          "extrapolation still runs when enabled and segment.frames > 362)."),
                io.Int.Input("min_frames", default=0, min=0, max=10000, step=1, optional=True, advanced=True,
                             tooltip="Skip context windows when segment is connected and segment.frames <= min_frames "
                                     "(0 = skip whenever the clip fits inside one context window); RIFLEx "
                                     "extrapolation still runs if enabled and segment.frames > 362."),
                io.Combo.Input("riflex_extrapolation", options=list(riflex.RIFLEX_COMBO_OPTIONS),
                               default="off", optional=True, advanced=True,
                               tooltip="Opt-in RIFLEx temporal RoPE intrinsic-frequency extrapolation when clip or "
                                       "window duration exceeds H3's 362-frame native training horizon; also applies "
                                       "on skipped single-window clips longer than 362 frames."),
            ],
            outputs=[io.Model.Output(), io.String.Output(display_name="info")],
        )

    @classmethod
    def validate_inputs(cls, context_length=None, context_overlap=None, fuse_method=None,
                        riflex_extrapolation=None, min_frames=None, **kwargs):
        return validation.first_error(
            validation.validate_int_range(context_length, label="context_length", min_value=22, max_value=1000,
                                          node="H3 Context Windows"),
            validation.validate_int_range(context_overlap, label="context_overlap", min_value=5, max_value=1000,
                                          node="H3 Context Windows"),
            validation.validate_choice(
                fuse_method, ("pyramid", "relative", "flat", "overlap-linear"),
                label="fuse_method", node="H3 Context Windows",
            ),
            validation.validate_choice(
                riflex_extrapolation, riflex.RIFLEX_COMBO_OPTIONS,
                label="riflex_extrapolation", node="H3 Context Windows",
            ),
            validation.validate_int_range(min_frames, label="min_frames", min_value=0, max_value=10000,
                                          node="H3 Context Windows"),
        )

    @classmethod
    def execute(
        cls,
        model,
        context_length,
        context_overlap,
        fuse_method,
        freenoise,
        split_conds_to_windows=False,
        segment=None,
        min_frames=0,
        riflex_extrapolation="off",
    ):
        frames = getattr(segment, "frames", None) if segment is not None else None
        skip_reason = None
        if isinstance(frames, int) and not isinstance(frames, bool) and frames > 0:
            threshold = int(min_frames or 0)
            if threshold > 0 and frames <= threshold:
                skip_reason = f"<= min_frames {threshold}"
            else:
                length, overlap = timing.window_settings(context_length, context_overlap)
                if timing.window_count(frames, length, overlap) <= 1:
                    skip_reason = f"fits in 1 window of {length} frames"
        if skip_reason is not None:
            riflex_mode = riflex.normalize_riflex_mode(riflex_extrapolation)
            if riflex_mode != "off" and frames > riflex.DEFAULT_TRAIN_FRAMES:
                model, _receipt = riflex.patch_model(model, mode=riflex_mode)
                return io.NodeOutput(
                    model,
                    f"H3 context windows: skipped for {frames}-frame clip ({skip_reason}), RIFLEx={riflex_mode}.",
                )
            return io.NodeOutput(
                model,
                f"H3 context windows: skipped for {frames}-frame clip ({skip_reason}).",
            )
        model, used = apply(
            model,
            context_length,
            context_overlap,
            fuse_method,
            freenoise,
            split_conds_to_windows,
            riflex_extrapolation=riflex_extrapolation,
        )
        info = f"H3 context windows: {used['context_length']} frames, {used['context_overlap']} overlap"
        if used["riflex_mode"] != "off":
            info += f", RIFLEx={used['riflex_mode']}"
        return io.NodeOutput(model, info)


def chain_latent(
    folder,
    manifest,
    first,
    last,
    *,
    refine_mode="full_chain",
    seam_denoise=seam_refiner.DEFAULT_SEAM_DENOISE,
    seam_window_frames=seam_refiner.DEFAULT_WINDOW_FRAMES,
    refine_audio=True,
):
    """(nested latent, info) joining saved segments `first`..`last` (0 = the last saved one) of one continuing chain."""
    if refine_mode not in REFINE_MODES:
        raise ValueError(f"H3 Join Chain: refine_mode must be one of {REFINE_MODES}, got {refine_mode!r}")
    entries = {entry["index"]: entry for entry in manifest["segments"]}
    last = last or max(entries, default=0)
    if first not in entries or last not in entries or first > last:
        raise ValueError(f"H3 Join Chain: segments {first} to {last} are not all saved in this sequence")
    parts, played = [], 0
    for index in range(first, last + 1):
        entry = entries.get(index)
        if entry is None:
            raise ValueError(f"H3 Join Chain: segment {index} is not saved")
        context_frames = int(entry.get("context_frames", 0) or 0)
        if index == first and context_frames != 0:
            raise ValueError(
                f"H3 Join Chain: segment {first} continues a previous segment ({context_frames} context frames); "
                "start at a fresh segment with 0 context frames"
            )
        if entry["frames"] - context_frames != store.played_frames(entry):
            if index < last:
                raise ValueError(
                    f"H3 Join Chain: segment {index} dropped generated frames, so segment {index + 1} "
                    "can't continue it"
                )
            raise ValueError(
                f"H3 Join Chain: segment {index} dropped generated tail frames, so its saved latent "
                "cannot be joined without keeping those trimmed frames"
            )
        video, audio = store.load_segment_latents(folder, entry)
        parts.append((video, audio, context_frames))
        played += store.played_frames(entry)
    joined = latents.join_chain(parts)
    info = f"H3 Join Chain: segments {first}-{last}, {played} frames"
    if refine_mode == "full_chain":
        return {"samples": joined}, info

    seams = seam_refiner.resolve_part_seams(parts)
    seam_tokens = [s.token_index for s in seams]
    w_frames = int(seam_window_frames)
    noise_mask = seam_refiner.build_chain_seam_mask(
        joined,
        seam_tokens,
        window_frames=w_frames,
        seam_denoise=seam_denoise,
        refine_audio=refine_audio,
    )
    noun = "seam" if len(seam_tokens) == 1 else "seams"
    info += f" (seams_only: {len(seam_tokens)} {noun}, {w_frames}f windows, denoise {float(seam_denoise):.2f})"
    return {"samples": joined, "noise_mask": noise_mask}, info


class H3C_JoinChain(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="H3C_JoinChain",
            display_name="H3 Join Chain",
            category=CATEGORY,
            description="Join saved continuing segments into one H3 audio+video latent, each carried context kept "
                        "once. Refine the full chain with H3 Context Windows, or choose seams_only to attach a "
                        "surgical raised-cosine partial denoise mask across segment boundaries only.",
            inputs=[
                io.String.Input("name", default="timeline", tooltip="Folder under output/h3_sequences."),
                io.Int.Input("first_segment", default=1, min=1),
                io.Int.Input("last_segment", default=0, min=0, tooltip="0 joins through the last saved segment."),
                io.Combo.Input("refine_mode", options=list(REFINE_MODES), default="full_chain", optional=True,
                               tooltip="full_chain: unmasked joined latent. seams_only: raised-cosine partial "
                                       "noise_mask unlocking only segment seams while freezing outer >=5-token anchors."),
                io.Float.Input("seam_denoise", default=seam_refiner.DEFAULT_SEAM_DENOISE, min=0.05, max=1.0, step=0.05,
                               optional=True, advanced=True,
                               tooltip="Peak partial denoise strength at segment seams in seams_only mode."),
                io.Combo.Input("seam_window_frames", options=["39", "56"], default="56", optional=True, advanced=True,
                               tooltip="H3-phase-aligned seam window span in frames (39 = 12 tokens, 56 = 17 tokens)."),
                io.Boolean.Input("refine_audio", default=True, optional=True, advanced=True,
                                 tooltip="Include matching 40 Hz raised-cosine audio seam mask in seams_only mode."),
            ],
            outputs=[io.Latent.Output(), io.String.Output(display_name="info")],
        )

    @classmethod
    def fingerprint_inputs(cls, name=None, first_segment=1, last_segment=0, **kwargs):
        from .nodes import sequences_root
        if (name is None or first_segment is None or last_segment is None
                or isinstance(first_segment, bool) or isinstance(last_segment, bool)):
            return float("nan")
        try:
            folder = store.sequence_dir(sequences_root(), name)
            manifest_fp = store.manifest_fingerprint(folder)
            if manifest_fp == "none":
                return float("nan")
            manifest = store.load_manifest(folder)
            entries = {int(entry["index"]): entry for entry in manifest.get("segments", []) if "index" in entry}
            first = int(first_segment)
            last = int(last_segment) or max(entries, default=0)
            if first < 1 or last < first or first not in entries or last not in entries:
                return float("nan")
            stamps = []
            for index in range(first, last + 1):
                entry = entries.get(index)
                if entry is None:
                    return float("nan")
                stamps.append((index, *store.latent_stamp(folder, entry)))
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            return float("nan")
        return (manifest_fp, first, last, tuple(stamps))

    @classmethod
    def validate_inputs(cls, name=None, first_segment=None, last_segment=None,
                        refine_mode=None, seam_denoise=None, seam_window_frames=None, **kwargs):
        checks = [
            validation.validate_segment_range(first_segment, last_segment, node="H3 Join Chain"),
            validation.validate_choice(refine_mode, REFINE_MODES, label="refine_mode", node="H3 Join Chain"),
            validation.validate_float_range(seam_denoise, label="seam_denoise", min_value=0.05, max_value=1.0,
                                            node="H3 Join Chain"),
            validation.validate_choice(seam_window_frames, ("39", "56"), label="seam_window_frames",
                                       node="H3 Join Chain"),
        ]
        if name is not None:
            if not isinstance(name, str):
                checks.append("H3 Join Chain: name must be a string.")
            else:
                checks.append(validation.validate_callable(store.validate_name, name))
        return validation.first_error(*checks)

    @classmethod
    def execute(
        cls,
        name,
        first_segment,
        last_segment,
        refine_mode="full_chain",
        seam_denoise=seam_refiner.DEFAULT_SEAM_DENOISE,
        seam_window_frames=seam_refiner.DEFAULT_WINDOW_FRAMES,
        refine_audio=True,
    ):
        from .nodes import sequence_read_lock, sequences_root
        folder = store.sequence_dir(sequences_root(), name)
        with sequence_read_lock(folder):
            latent, info = chain_latent(
                folder,
                store.load_manifest(folder),
                first_segment,
                last_segment,
                refine_mode=refine_mode,
                seam_denoise=seam_denoise,
                seam_window_frames=int(seam_window_frames),
                refine_audio=refine_audio,
            )
        return io.NodeOutput(latent, info)
