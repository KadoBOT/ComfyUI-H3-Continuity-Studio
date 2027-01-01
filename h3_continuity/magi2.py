"""Renders Timeline clips with Magi-2, through the nodes of ComfyUI-MAGI2-Mamad.

That pack is optional and stays separate: its license (MAGI Model Community License, non-commercial) is not this
pack's, so nothing of it is copied here and its nodes are looked up when a Magi-2 clip renders. They make the latents
and decode them; the Studio decides what a clip continues from and saves it.

H3 carries latents. Magi-2's VAE holds one frame, then four in each latent frame, so a clip can't start from the middle
of another one's latent: it carries frames, which are encoded again. The last ones of every clip are therefore saved
without loss next to its latent. Older ones come from the clip's video: Magi-2 only hears that part.

Frame rate: at 25 frames per second, its own rate, Magi-2 makes what looks like 24 stretched to 25: one frame in each
second is shown twice, which the eye sees as a small stop. At 24 it does the same. So a clip is made at 25, and saving it
leaves those repeats out (`repeats`): the Timeline's 24 frames per second, each a new one, with the sound in time. They are
frames 12, 37, 62... of a run, the carried ones counted, so a clip carries few enough to end before the first"""

import dataclasses
import math

import torch

from . import engines, imported_videos, nodes as continuity, shot_preview, stacks, store, timeline as rules, timing

PACK = "ComfyUI-MAGI2-Mamad"
PACK_URL = "https://github.com/mamad8c/ComfyUI-MAGI2-Mamad"
# Frames per second that the model makes, of which the Timeline plays 24.
RATE = 25
# A frame that differs from the one before it by less than this part of what its neighbours do is a repeat.
REPEAT = 0.5
# With some seeds the model repeats more frames than one in each second. From this many left in a clip, the Studio says so;
# they count only when they hardly differ at all, as a slow scene has small steps of its own.
STILL_FRAMES, STILL = 3, 0.2
# What Magi-2 hears before the carried frames, so that voices stay.
MEMORY_SECONDS = 5.0
# The size of their pictures: too small to see. At half size, a moving camera made it start another shot, which showed through the old one.
MEMORY_SCALE = 0.05
MEMORY_UNTIL = 0.5
# The frames saved without loss at the end of a clip: the carried ones, also when up to 40 are trimmed off.
TAIL_FRAMES = 49
TAIL = "tail_rgb"
LATENT_CHANNELS = 48


def _node(name):
    import nodes
    cls = nodes.NODE_CLASS_MAPPINGS.get(name)
    if cls is None:
        raise ValueError(f"H3 Timeline: this Timeline renders with Magi-2, which needs the {PACK} nodes. Install them from "
                         f"{PACK_URL} and restart ComfyUI, or choose MiniMax H3 as the Timeline's video model.")
    return cls()


def check_run(timeline, raw):
    """Raises for a run that only H3 can render. `raw`: the timeline JSON with its render_* keys."""
    what = engines.unsupported_run(raw) or ("Clip layers" if timeline.layers else "") or (
        "Join Bridges" if timeline.bridges or timeline.replacements else "")
    if what:
        raise ValueError(f"H3 Timeline: {what} can't render with Magi-2 yet. Remove them, or choose MiniMax H3 as the "
                         "Timeline's video model.")


def check_box(timeline, index, context):
    """Raises when clip `index` uses something that Magi-2 doesn't render here yet."""
    found = engines.unsupported(timeline, index, context)
    if found:
        raise ValueError(f"H3 Timeline: box {index + 1} uses {', '.join(found)}, which the Studio can't render with Magi-2 yet. "
                         "Remove it from the clip, or choose MiniMax H3 as the Timeline's video model.")


def is_magi2_clip(clip):
    """Whether `clip` is the text encoder of 'MAGI-2 Home for KSampler'."""
    try:
        tokens = clip.tokenize("")
    except Exception:
        return False
    return isinstance(tokens, dict) and "magi2" in tokens


def check_clip(timeline, clip):
    """The connected text encoder decides what the sampler can read, so it must be the Timeline's model."""
    if engines.is_magi2(timeline):
        if not is_magi2_clip(clip):
            raise ValueError("H3 Timeline: this Timeline renders with Magi-2, but another text encoder is connected to clip. "
                             "Connect CLIP of 'MAGI-2 Home for KSampler', or choose MiniMax H3 as the Timeline's video model.")
    elif "magi2" in type(clip).__module__.lower() and is_magi2_clip(clip):    # asked by name first: H3's encoder is left alone
        raise ValueError("H3 Timeline: this Timeline renders with MiniMax H3, but Magi-2's text encoder is connected to clip. "
                         "Choose Magi-2 as the Timeline's video model, or connect H3's text encoder.")


def save_tail(images):
    """The closing frames of a clip as the saved segment keeps them, uint8 [n, H, W, 3]."""
    return images[-TAIL_FRAMES:, ..., :3].mul(255).round().clamp(0, 255).to(torch.uint8).cpu()


def _tail(folder, entry):
    if not engines.is_magi2_entry(entry):
        return None
    with store._open_segment(folder, entry) as file:
        return file.get_tensor(TAIL).clone().float().div_(255) if TAIL in file.keys() else None


def _sound(folder, entry, start, count):
    """`count` played frames of the clip's sound from `start`, as (waveform [2, samples], rate), or None."""
    rate = entry.get("audio_sample_rate")
    wave = store.load_waveform(folder, entry) if rate else None
    if wave is None:
        return None
    first = int(entry.get("context_frames") or 0) + start
    lo, hi = timing.sample_at_frame(first, rate), timing.sample_at_frame(first + count, rate)
    wave = wave[:, lo:hi].float()
    wave = wave.expand(2, -1) if wave.shape[0] == 1 else wave[:2]
    return torch.nn.functional.pad(wave, (0, hi - lo - wave.shape[1])), int(rate)


def _read(folder, entry, start, count, width, height):
    """`count` played frames from `start`: the lossless ones where the clip has them, the others from its video."""
    played, tail = store.played_frames(entry), _tail(folder, entry)
    exact = 0
    if tail is not None and tuple(tail.shape[1:3]) == (height, width):
        exact = max(0, min(count, start + count - (played - min(played, len(tail)))))
    parts = []
    if count > exact:
        parts.append(imported_videos._decode_clip_frames(folder, entry, start, count - exact, width, height))
    if exact:
        end = len(tail) - (played - start - count)
        parts.append(tail[end - exact:end])
    return torch.cat(parts)


@dataclasses.dataclass
class Ending:
    """What is seen and heard up to where a clip goes on. The model takes the frames at its own rate, so the sound starts
    later than they do; both end together."""
    frames: torch.Tensor
    sound: dict | None


def _changed(timeline, index):
    """Whether clip `index` plays something else than its saved take. A trim is not meant: the take has those frames."""
    return bool(timeline.layers.get(timeline.boxes[index].id) or stacks._is_retimed(timeline, index)
                or stacks._box_freeze(timeline, index) is not None or stacks._box_source_take(timeline, index) is not None
                or stacks._box_audio_source_take(timeline, index) is not None
                or any(not patch.get("bypass", False) for patch in stacks._box_patches(timeline, index)))


def ending(folder, timeline, index, entries, carried, width, height):
    """The `Ending` of clip `index`, as long as a continuing clip looks at, or less at the start of a scene: a clip that
    continues another one is followed back into it."""
    if _changed(timeline, index):
        raise ValueError(f"H3 Timeline: box {index + 1} is retimed, frozen, patched or plays another take, and a Magi-2 clip "
                         f"can't continue that yet. Undo it, or enable Cut on box {index + 2}.")
    pictures, sounds, need = [], [], engines.magi2_carried(carried) + round(MEMORY_SECONDS * RATE)
    while need > 0:
        entry = entries.get(index + 1)
        if entry is None or not store.has_segment_media(folder, entry):
            if pictures:
                break
            raise ValueError(f"H3 Timeline: render box {index + 1} first, or enable Cut on the box after it")
        first, last, _ = stacks._box_trim(timeline, index)
        count = min(need, last - first)
        if count < 1:
            break
        pictures.insert(0, _read(folder, entry, last - count, count, width, height))
        sounds.insert(0, (_sound(folder, entry, last - count, count), count))
        need -= count
        before = rules.previous_index(timeline, index)
        if first or rules.is_fresh(timeline, index) or before is None or _changed(timeline, before):
            break
        index = before
    if not pictures:
        raise ValueError(f"H3 Timeline: box {index + 1} plays no frame to continue from")
    frames, sound = torch.cat(pictures), _join(sounds)
    if sound is not None:
        sound["waveform"] = sound["waveform"][..., -round(len(frames) / RATE * sound["sample_rate"]):]
    return Ending(frames, sound)


def _join(sounds):
    """The clips' sounds behind each other, at the last one's rate. A silent clip is silence, and all silent is None."""
    rate = next((sound[1] for sound, _ in reversed(sounds) if sound), None)
    if rate is None:
        return None
    parts = []
    for sound, count in sounds:
        samples = timing.sample_at_frame(count, rate)
        wave = sound[0] if sound else torch.zeros(2, samples)
        if sound and sound[1] != rate:
            import torchaudio
            wave = torchaudio.functional.resample(wave, sound[1], rate)
        parts.append(torch.nn.functional.pad(wave, (0, max(0, samples - wave.shape[1])))[:, :samples])
    return {"waveform": torch.cat(parts, 1)[None], "sample_rate": rate}


def made_frames(played):
    """How many frames Magi-2 makes for `played` of the Timeline: enough to leave out one in each second."""
    return math.ceil(played * RATE / timing.FPS)


@dataclasses.dataclass
class Making:
    """What saving a clip has to know of its render. old: the frames that Decode gives in front of the clip's own ones.
    carried: how many of those the clip carried, the last ones. made: how many of its own follow."""
    old: int
    carried: int
    made: int


def latent(box, *, vae, width, height, before=None, carry_audio=True, first_image=None):
    """(the latent of clip `box` for the sampler, its `Making`). before: the `Ending` of the clip it continues."""
    made = made_frames(box.frames)
    if before is None:
        given = {"first_frame": first_image, "vae": vae} if first_image is not None else {}
        out, = _node("MAGI2HomeEmptyLatent").make(width, height, made / RATE, float(RATE), frames=made, **given)
        return out, Making(0, 0, made)
    count = len(before.frames)
    given = engines.magi2_carried(min(box.carried, count))
    out, = _node("MAGI2HomeContinue").make(
        before.frames, vae, made / RATE, seen_seconds=given / RATE, width=width, height=height, model_fps=float(RATE),
        fps=float(RATE), match_colors=True, match_detail=1.0, memory_seconds=min(MEMORY_SECONDS, (count - given) / RATE),
        memory_scale=MEMORY_SCALE, memory_noise=0.0, memory_until=MEMORY_UNTIL, audio=before.sound if carry_audio else None,
        where="after")
    return out, Making(count, given, made)


def steps(frames):
    """How much each of `frames` differs from the one before it, as a part of what its neighbours do. The first has no step."""
    gray = frames[..., :3].mean(-1)[:, None]
    if min(gray.shape[2:]) >= 64:
        gray = torch.nn.functional.interpolate(gray, scale_factor=.25, mode="area")
    change = [math.inf] + (gray[1:] - gray[:-1]).abs().mean((1, 2, 3)).tolist()
    part = [math.inf]
    for i in range(1, len(change)):
        near = sorted(change[max(1, i - 6):i] + change[i + 1:i + 7])
        part.append(change[i] / max(near[len(near) // 2], 1e-6) if near else math.inf)
    return part


def repeats(part, count):
    """Which `count` frames to leave out so that no movement stops or jumps, from their `steps`; the first one stays.
    They are the repeats. When one is missing, its repeat would have come after the end, and the last frame goes. Without
    repeats, as in a clip that moves at 25 frames per second, it is the frame in each second that changes the least."""
    found = []
    for i in sorted(range(1, len(part)), key=part.__getitem__):
        if len(found) == count or part[i] >= REPEAT:
            break
        if all(abs(i - j) > RATE // 2 for j in found):
            found.append(i)
    if count - len(found) > 1:
        for second in range(0, len(part), RATE):
            span = range(max(1, second), min(len(part), second + RATE))
            if len(found) < count and span and not any(i in span for i in found):
                found.append(min(span, key=part.__getitem__))
    found += [i for i in range(len(part) - 1, 0, -1) if i not in found][:count - len(found)]
    return sorted(found)


def first_image(timeline, index, context, images, slots):
    """The picture a clip starts from: its accepted First guide, else the image in its first slot, else None."""
    guide = next((file for frame, file in rules.frame_guides(timeline, index, context) if frame == 0), None)
    if guide is not None:
        return shot_preview.load_image(guide)
    return images.get(slots.first) if slots.first else None


def segment(sequence, box, making, width, height, carried_sound):
    return continuity.SegmentPlan(sequence, box.carried, timing.ticks_for_frames(box.carried) if carried_sound else 0,
                                  box.generated, (height // 16, width // 16), None, None, engine=engines.MAGI2, making=making)


@dataclasses.dataclass
class Finished:
    """What Save Segment writes. entry: what the segment's record says besides. tensors: what its file holds besides."""
    video: torch.Tensor
    sound: torch.Tensor
    images: torch.Tensor
    audio: dict | None
    guide_frames: torch.Tensor | None
    entry: dict
    tensors: dict


def finished(plan, latent, images, audio, fps, guide_frames=None):
    """The `Finished` clip from the sampler's latent and what 'MAGI-2 Home Decode' made of it. Decode gives the clip before
    in front of a continuing clip; only the frames that this clip carried stay, in front of its own, as in every saved
    segment. `guide_frames`: Decode's frames when `images` are finished further."""
    making = plan.making
    samples = latent["samples"]
    parts = samples.unbind() if getattr(samples, "is_nested", False) else ()
    if len(parts) != 2 or parts[0].ndim != 5 or parts[0].shape[1] != LATENT_CHANNELS:
        raise ValueError("H3 Save Segment: this Timeline renders with Magi-2, but the latent is not Magi-2's. Connect the "
                         "output of the sampler that got the Timeline's latent.")
    if tuple(parts[0].shape[3:]) != plan.latent_size or (parts[0].shape[2] - 1) * engines.MAGI2_GROUP + 1 < making.made:
        raise ValueError("H3 Save Segment: this latent does not match the one H3 Timeline prepared. Connect the output of the "
                         "sampler that received its latent.")
    if images is None:
        raise ValueError("H3 Save Segment: a Magi-2 clip is continued from its frames. Connect images of 'MAGI-2 Home Decode'.")
    if fps != timing.FPS:
        raise ValueError(f"H3 Save Segment: a Magi-2 clip is saved at the Timeline's {timing.FPS} frames per second, so set fps to "
                         f"{timing.FPS}. Magi-2 makes {RATE}; the one in each second that only repeats is left out here.")
    total = making.old + making.made
    for frames in (images, guide_frames):
        if frames is not None and len(frames) != total:
            raise ValueError(f"H3 Save Segment: got {len(frames)} images for a Magi-2 clip of {total}. Connect images of 'MAGI-2 "
                             "Home Decode', with video on all and drop_last_frames on, before any frame interpolation.")
    exact = images if guide_frames is None else guide_frames
    start = max(0, making.old - 1)                                   # the clip's first frame may repeat the one before it
    part = steps(exact[start:])
    left_out = {start + i for i in repeats(part, making.made - (plan.frames - plan.context_frames))}
    still = sum(step < STILL and start + i not in left_out for i, step in enumerate(part))
    keep = [i for i in range(making.old - making.carried, total) if i not in left_out]
    if audio is not None:
        wave, rate = audio["waveform"], int(audio["sample_rate"])
        begin = round(making.old / RATE * rate) - timing.sample_at_frame(plan.context_frames, rate)
        wave = torch.nn.functional.pad(wave, (max(0, -begin), 0))[..., max(0, begin):]
        audio = {**audio, "waveform": wave[..., :timing.sample_at_frame(plan.frames, rate)]}
    exact = exact[keep]
    size = (plan.latent_size[0] * 16, plan.latent_size[1] * 16)
    return Finished(*parts, images[keep], audio, None if guide_frames is None else exact,
                    {"engine": engines.MAGI2, **({"still_frames": still} if still >= STILL_FRAMES else {})},
                    {TAIL: save_tail(exact)} if tuple(exact.shape[1:3]) == size else {})
