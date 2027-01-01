"""Which video model a Timeline renders with, and what that model can do. Pure Python, no torch.

MiniMax H3 is the default and is never written to the timeline JSON, so every project saved before this stays as it is.
A Magi-2 Timeline carries `"engine": "magi2"` and names `magi2-engine-1` in `requires`, so an older Studio opens it
read-only and does not render it with H3. Both models run on the Timeline's 24 fps clock."""

import re

H3 = "h3"
MAGI2 = "magi2"
LABELS = {H3: "MiniMax H3", MAGI2: "Magi-2"}
FEATURE = "magi2-engine-1"
# Magi-2's VAE holds one frame, then four in each latent frame.
MAGI2_GROUP = 4
# The most frames a continuing Magi-2 clip holds. They end before the first frame that the model shows twice (number 12 of
# every run, see magi2.py); a repeat in another place made it stop up to twelve times in a clip. With 13 or more, a camera
# moving past even posts also ran back to the first of them, which showed as a double picture.
MAGI2_CARRIED = 9
_DIALOGUE = re.compile(r"<d>\s*(.*?)\s*</d>", re.DOTALL | re.IGNORECASE)


def validate(value, requires=()):
    """The engine a timeline JSON names; raises ValueError."""
    if value is None:
        return H3
    if value not in LABELS:
        raise ValueError(f"engine must be {' or '.join(LABELS)}")
    if value == MAGI2 and FEATURE not in requires:
        raise ValueError(f"a Magi-2 Timeline requires {FEATURE}")
    return value


def of(timeline):
    return getattr(timeline, "engine", H3)


def is_magi2(timeline):
    return of(timeline) == MAGI2


def entry_engine(entry):
    """The model that rendered a saved segment. Segments from before this field are H3's."""
    return entry.get("engine", H3) if isinstance(entry, dict) else H3


def is_magi2_entry(entry):
    return entry_engine(entry) == MAGI2


def magi2_carried(context):
    """The frames a continuing Magi-2 clip holds: at most MAGI2_CARRIED of `context`, on the VAE's 4k+1 frames."""
    context = min(int(context), MAGI2_CARRIED)
    return MAGI2_GROUP * ((context - 1) // MAGI2_GROUP) + 1 if context > 0 else 0


def magi2_prompt(text):
    """The clip's prompt as Magi-2 reads it: speech in quotation marks, where H3 has <d> tags."""
    return _DIALOGUE.sub(lambda match: f"“{match.group(1)}”" if match.group(1)[:1] not in "\"“" else match.group(1), text)


def unsupported_run(raw):
    """What this run asks for that only H3 can render, or "". `raw`: the timeline JSON with its render_* keys."""
    for key, what in (("render_flatten", "Flatten"), ("render_continuous_export", "Continuous Export"),
                      ("render_patch", "Clip patches"), ("render_bridge", "Join Bridges"),
                      ("render_layer", "Clip layers")):
        if raw.get(key) is not None:
            return what
    return ""


def unsupported(timeline, index, context):
    """What clip `index` uses that Magi-2 does not render yet, as the Studio names it. Empty when it can render."""
    from . import timeline as rules, voice_clips

    box = timeline.boxes[index]
    text = rules.assemble_prompt(timeline, index, context)
    found = []
    named = sorted({name for _, name in rules.mentions(text)})
    if named:
        found.append("references (" + ", ".join("@" + name for name in named) + ")")
    if voice_clips.used(timeline, index):
        found.append("voice clips")
    if rules.memory_sources(timeline, index):
        found.append("visual memory")
    if any(frame or not rules.is_fresh(timeline, index) for frame, _ in rules.frame_guides(timeline, index, context)):
        found.append("Shot preview guides after the first frame")
    if box.last and rules.continuing_follower(timeline, index) is None:
        found.append("a last frame")
    if rules.is_loop_closing(timeline, index):
        found.append("Loop to start")
    if rules.active_lora_overrides(box.lora_overrides):
        found.append("clip LoRAs")
    if box.plate_changes:
        found.append("appearance changes")
    if index < len(timeline.scene_maps) and (timeline.scene_maps[index] or {}).get("on"):
        found.append("a scene map")
    if rules.box_generative_extend(timeline, index) is not None:
        found.append("Generative extend")
    return found
