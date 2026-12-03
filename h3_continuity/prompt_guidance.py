"""Shared MiniMax H3 prompt-writing and transition guidance constants (pure Python, zero Story legacy deps)."""

from pathlib import Path


def load_h3_guides(directory=None):
    """Load locally installed MiniMax guides when available."""
    directory = Path(directory) if directory is not None else Path(__file__).with_name("h3_guide")
    guides = {}
    for name in ("base", "ref"):
        path = directory / f"{name}-en.txt"
        guides[name] = (
            path.read_text(encoding="utf-8")
            if path.is_file()
            else f"Optional MiniMax H3 {name} prompt guide is not installed. "
            "Consult the official MiniMax H3 prompt-writing documentation."
        )
    return guides


GUIDE = load_h3_guides()

SELF_CONTAINED = """Write every video prompt as a self-contained scene. H3 renders each box alone: it knows only this prompt and
this clip's supplied inputs, replayed frames included, and has not seen the story, the plan or any other box.
Use neighboring beats, endings and replay timing only to derive explicit local setting, people, poses, props,
light, motion and sound. Every composition, action, camera line, ending and summary reads alone: who acts, on
what, where, in what pose, moving which way. Never point outside this clip: no box numbers or words that assume
an earlier moment, like 'continues', 'resumes', 'again', 'as before', 'previous' or 'already'."""

H3_WRITING_RULES = SELF_CONTAINED + """

Describe visible mechanics rather than broad action labels. Detail develops the assigned event; it does not
add events to fill a checklist. A quiet hold or locked camera can be the complete shot.
- Establish framing, camera position, subject placement/depth and starting pose. Describe an action's onset,
  development and reached state; preparation, momentum, contact, reaction and recovery apply only when relevant
  and playable. Keep intended background movement continuous, with consistent direction and spacing.
- Tie camera movement or a fixed view to what it follows, reveals or keeps framed. Give direction; add speed,
  amplitude and focus changes only when meaningful. 'Dynamic camera' alone does not describe movement.
- Show emotion through gaze, face, breath, posture or grip, tied to what the character notices or reacts to.
- Intended effects have a trigger, source, form, motion/decay and consequence. Relevant cloth, hair, dust,
  recoil or reflections respond to the same force/contact; do not invent an effect or additional action.
- Specify light source/direction, color and material response rather than relying on quality adjectives.
  Atmosphere, reflections and light changes follow the scene; motion blur belongs to rapid movement.
- Render a clean full-frame image with even edge-to-edge illumination and consistent exposure across the scene.
  Do not add unsolicited vignette, darkened corners, film grain, crackle, dust, scratches, lens flares,
  light leaks, letterboxing, borders, or overlays unless the user or creative Guide explicitly asks for them.
- Within continuous action, carry screen direction, subject pace, camera speed, framing scale, lighting/exposure,
  pose, prop ownership/state and persistent damage across shots. A planned change of time or place may establish
  a new state; an angle change alone does not reset it."""

H3_WRITING_GUIDANCE = (
    "Shot-writing guidance, subordinate to the creative Guide, supplied mode, schema and timing:\n"
    + H3_WRITING_RULES
)

TRANSITION_GUIDANCE = """Choose seamless continuation, a scene-driven H3 transition, or a hard cut to serve story,
rhythm and Guide. Continue unbroken action; cut when a new beat, view, place or time benefits the edit.
Use transitions only when a motivated connection helps. Animation may be expressive, cinema restrained;
context decides. You choose the mechanism; examples are illustrative.
Give transitions a visible cause in action, light, environment, camera movement or animation language.
A back can approach, cover the lens and clear into the next view; a light behind the action can bloom
as the camera turns toward it. Generate cause, cover and reveal inside H3, without FFmpeg or added overlays.
Start within outgoing action. Preserve momentum, identity, pose and screen direction: no waiting pose,
unconcealed framing jump or repeated effect in new frames. Start from the ending and revealed state,
written out in full; code supplies replay. Moving beats span continuing boxes; a separate tiny bridge is optional.
Respect fixed box boundaries and cuts. Auto-plan boundaries and playable durations around the movement.
Intentional quiet holds remain valid when the story or Guide calls for them."""
