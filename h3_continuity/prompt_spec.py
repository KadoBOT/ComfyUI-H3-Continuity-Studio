"""Structured Prompt JSON Schema (`prompt_spec` v1) — pure-stdlib schema, validator,
deterministic MiniMax-H3 natural-prose compiler, raw-prompt converter, and contradiction linter.

Mirrored 1-to-1 by `web/h3c_prompt_spec.mjs` and verified byte-for-byte via
`tests/fixtures/prompt_spec_golden.json`. Zero third-party or `camera_catalog` imports.
"""

import copy
import re

FEATURE = "structured-prompts-1"

MODE_ENUM = ("auto", "base", "full_ref")
TRANSITION_ENUM = ("", "cut", "continue")
SPEED_ENUM = ("", "slow", "normal", "fast")
AMPLITUDE_ENUM = ("", "small", "normal", "large")

STATIC_MOVEMENTS = frozenset({"static", "static shot", "fixed", "locked-off", "locked off"})
FEEL_MOVEMENTS = frozenset({"handheld", "shake slightly", "shake strongly"})

# Verified against all 53 `camera_movement` strings in web/h3c_camera_catalog.mjs (+ 2 legacy dolly aliases = 54 keys).
CAMERA_VERB_MAP = {
    "push in": "pushes in",
    "pull out": "pulls out",
    "dolly in": "dollies in",
    "dolly out": "dollies out",
    "zoom in": "zooms in",
    "zoom out": "zooms out",
    "crash zoom": "snaps in with a crash zoom",
    "snap zoom": "snaps tightly with a rapid focal zoom",
    "pan left": "pans left",
    "pan right": "pans right",
    "tilt up": "tilts up",
    "tilt down": "tilts down",
    "pedestal up": "pedestals up",
    "pedestal down": "pedestals down",
    "side tracking": "tracks sideways",
    "truck left": "trucks left",
    "truck right": "trucks right",
    "tracking shot": "tracks smoothly",
    "backward tracking": "tracks backward",
    "follow tracking": "tracks forward behind the subject",
    "ground skim forward": "skims forward inches above the ground",
    "ground skim backward": "skims backward inches above the ground",
    "push past": "pushes closely past the foreground",
    "push through": "pushes cleanly through the opening",
    "lateral reveal left": "slides left in a lateral reveal",
    "lateral reveal right": "slides right in a lateral reveal",
    "counter-motion": "glides in opposing counter-motion",
    "crane down": "cranes down",
    "crane up": "cranes up",
    "drone aerial": "glides in a drone aerial sweep",
    "fpv flythrough": "weaves in an FPV flythrough",
    "low-angle chase": "sweeps in a low-angle chase",
    "180° arc": "sweeps in a 180-degree arc",
    "arc shot": "arcs around",
    "orbit": "orbits",
    "reverse orbit": "counter-orbits in reverse",
    "bullet time": "sweeps in a bullet-time orbital arc",
    "s-curve glide": "glides along a sinuous S-curve",
    "vertical arc": "arcs vertically",
    "pendulum swing": "swings in a pendulum arc",
    "swoop": "swoops in a curving aerial arc",
    "dive": "dives steeply downward",
    "whip-pan": "whip-pans",
    "handheld": "moves handheld",
    "shake slightly": "trembles with subtle handheld shake",
    "shake strongly": "jolts with strong handheld shake",
    "roll clockwise": "rolls clockwise",
    "roll counterclockwise": "rolls counterclockwise",
    "barrel roll": "executes a continuous barrel roll",
    "pov": "moves in first-person POV",
    "selfie handheld": "tracks in arm's-length selfie handheld",
    "wide selfie handheld": "tracks in an ultra-wide 0.5x arm's-length selfie handheld",
    "mount rig": "holds a locked body-mounted rig perspective",
    "dolly zoom": "performs a dolly zoom",
}

CAMERA_PARTICIPLE_MAP = {
    "push in": "while pushing in",
    "pull out": "while pulling out",
    "dolly in": "while dollying in",
    "dolly out": "while dollying out",
    "zoom in": "while zooming in",
    "zoom out": "while zooming out",
    "crash zoom": "while snapping in with a crash zoom",
    "snap zoom": "while snapping tightly with a rapid focal zoom",
    "pan left": "while panning left",
    "pan right": "while panning right",
    "tilt up": "while tilting up",
    "tilt down": "while tilting down",
    "pedestal up": "while pedestaling up",
    "pedestal down": "while pedestaling down",
    "side tracking": "while tracking sideways",
    "truck left": "while trucking left",
    "truck right": "while trucking right",
    "tracking shot": "while tracking smoothly",
    "backward tracking": "while tracking backward",
    "follow tracking": "while tracking forward behind the subject",
    "ground skim forward": "while skimming forward inches above the ground",
    "ground skim backward": "while skimming backward inches above the ground",
    "push past": "while pushing closely past the foreground",
    "push through": "while pushing cleanly through the opening",
    "lateral reveal left": "while sliding left in a lateral reveal",
    "lateral reveal right": "while sliding right in a lateral reveal",
    "counter-motion": "while gliding in opposing counter-motion",
    "crane down": "while craning down",
    "crane up": "while craning up",
    "drone aerial": "while gliding in a drone aerial sweep",
    "fpv flythrough": "while weaving in an FPV flythrough",
    "low-angle chase": "while sweeping in a low-angle chase",
    "180° arc": "while sweeping in a 180-degree arc",
    "arc shot": "while arcing around",
    "orbit": "while orbiting",
    "reverse orbit": "while counter-orbiting in reverse",
    "bullet time": "while sweeping in a bullet-time orbital arc",
    "s-curve glide": "while gliding along a sinuous S-curve",
    "vertical arc": "while arcing vertically",
    "pendulum swing": "while swinging in a pendulum arc",
    "swoop": "while swooping in a curving aerial arc",
    "dive": "while diving steeply downward",
    "whip-pan": "while whip-panning",
    "handheld": "with organic handheld drift",
    "shake slightly": "with subtle handheld shake",
    "shake strongly": "with strong handheld impact shake",
    "roll clockwise": "while rolling clockwise",
    "roll counterclockwise": "while rolling counterclockwise",
    "barrel roll": "while executing a continuous barrel roll",
    "pov": "while moving in first-person POV",
    "selfie handheld": "while tracking in arm's-length selfie handheld",
    "wide selfie handheld": "while tracking in an ultra-wide 0.5x arm's-length selfie handheld",
    "mount rig": "while holding a locked body-mounted rig perspective",
    "dolly zoom": "while performing a dolly zoom",
}

# Verified 1-to-1 against web/h3c_camera_catalog.mjs movements[].axes by test_prompt_spec.py (keeps stdlib-only imports).
MOVEMENT_AXES = {
    "move-static": ("lock",),
    "move-push-pull": ("z_depth",),
    "move-backward-track": ("z_depth",),
    "move-ground-skim": ("z_depth",),
    "move-push-past": ("z_depth",),
    "move-side-track": ("x_lateral",),
    "move-lateral-reveal": ("x_lateral",),
    "move-counter-motion": ("x_lateral", "z_depth"),
    "move-pedestal": ("y_vertical",),
    "move-crane": ("y_vertical",),
    "move-vertical-arc": ("y_vertical", "pitch"),
    "move-dive-swoop": ("y_vertical", "z_depth"),
    "move-drone": ("x_lateral", "y_vertical", "z_depth"),
    "move-fpv": ("x_lateral", "y_vertical", "z_depth"),
    "move-arc-180": ("x_lateral", "yaw"),
    "move-orbit-360": ("x_lateral", "yaw"),
    "move-bullet-time": ("x_lateral", "yaw"),
    "move-s-curve": ("x_lateral", "z_depth"),
    "move-pendulum": ("x_lateral", "y_vertical"),
    "move-low-chase": ("x_lateral", "z_depth"),
    "move-pan": ("yaw",),
    "move-whip-pan": ("yaw",),
    "move-tilt": ("pitch",),
    "move-roll": ("roll",),
    "move-zoom": ("zoom",),
    "move-dolly-zoom": ("z_depth", "zoom"),
    "move-handheld": ("feel",),
    "move-pov": ("rig_attached",),
    "move-selfie": ("rig_attached", "feel"),
    "move-mount-rig": ("rig_attached",),
}

MOVEMENT_NAME_TO_ID = {
    "static": "move-static",
    "static shot": "move-static",
    "fixed": "move-static",
    "locked-off": "move-static",
    "locked off": "move-static",
    "push in": "move-push-pull",
    "pull out": "move-push-pull",
    "dolly in": "move-push-pull",
    "dolly out": "move-push-pull",
    "backward tracking": "move-backward-track",
    "follow tracking": "move-backward-track",
    "ground skim forward": "move-ground-skim",
    "ground skim backward": "move-ground-skim",
    "push past": "move-push-past",
    "push through": "move-push-past",
    "side tracking": "move-side-track",
    "truck left": "move-side-track",
    "truck right": "move-side-track",
    "tracking shot": "move-side-track",
    "lateral reveal left": "move-lateral-reveal",
    "lateral reveal right": "move-lateral-reveal",
    "counter-motion": "move-counter-motion",
    "pedestal up": "move-pedestal",
    "pedestal down": "move-pedestal",
    "crane down": "move-crane",
    "crane up": "move-crane",
    "vertical arc": "move-vertical-arc",
    "swoop": "move-dive-swoop",
    "dive": "move-dive-swoop",
    "drone aerial": "move-drone",
    "fpv flythrough": "move-fpv",
    "180° arc": "move-arc-180",
    "arc shot": "move-arc-180",
    "orbit": "move-orbit-360",
    "reverse orbit": "move-orbit-360",
    "bullet time": "move-bullet-time",
    "s-curve glide": "move-s-curve",
    "pendulum swing": "move-pendulum",
    "low-angle chase": "move-low-chase",
    "pan left": "move-pan",
    "pan right": "move-pan",
    "whip-pan": "move-whip-pan",
    "tilt up": "move-tilt",
    "tilt down": "move-tilt",
    "roll clockwise": "move-roll",
    "roll counterclockwise": "move-roll",
    "barrel roll": "move-roll",
    "zoom in": "move-zoom",
    "zoom out": "move-zoom",
    "crash zoom": "move-zoom",
    "snap zoom": "move-zoom",
    "dolly zoom": "move-dolly-zoom",
    "handheld": "move-handheld",
    "shake slightly": "move-handheld",
    "shake strongly": "move-handheld",
    "pov": "move-pov",
    "selfie handheld": "move-selfie",
    "wide selfie handheld": "move-selfie",
    "mount rig": "move-mount-rig",
}

_TRANSLATION_AXES = frozenset({"z_depth", "x_lateral", "y_vertical"})
_AXIS_CLASH_REASONS = (
    ("z_depth", "Both moves travel forward/back"),
    ("x_lateral", "Both moves slide or orbit laterally"),
    ("y_vertical", "Both moves change camera height"),
    ("yaw", "Both moves rotate horizontally"),
    ("pitch", "Both moves tilt up/down"),
    ("roll", "Both moves roll the horizon"),
    ("zoom", "Both moves change optical zoom"),
    ("feel", "Already has handheld camera feel"),
)

LOW_FRAMING_IDS = frozenset({
    "ang-worms-eye",
    "ang-straight-up",
    "ang-dutch-low",
    "lens-super-wide-14",
    "lens-fisheye-low-8",
    "lens-foreshortened-strike",
    "height-ground",
    "height-knee",
    "comp-low-3-4",
    "comp-leading-lines",
    "comp-ots-low",
    "comp-enclosure",
})

HIGH_FRAMING_IDS = frozenset({
    "ang-birds-eye",
    "ang-dutch-high",
    "ang-high-2-3",
    "lens-security-12",
    "height-over-head",
    "comp-high-3-4",
    "comp-ots-high",
    "comp-reflection",
})

_CLAUSE_STARTERS = frozenset({
    "a", "an", "the", "low", "high", "wide", "tight", "close", "medium", "full",
    "extreme", "macro", "centered", "symmetrical", "over", "from", "framed", "looking",
    "angled", "positioned", "moving", "tracking", "pushing", "pulling", "sweeping",
    "gliding", "orbiting", "tilting", "panning", "drifting", "rising", "descending",
    "following", "keeping", "holding", "focusing", "racking", "shallow", "deep",
    "soft", "crisp", "sharp", "natural", "dim", "bright", "warm", "cold", "cool",
})
_COMPOUND_LOWER_STARTERS = _CLAUSE_STARTERS | frozenset({
    "arm's", "backward", "continuous", "curved", "curving", "fast", "first",
    "forward", "horizontal", "instantaneous", "intense", "lateral", "locked",
    "matched", "optically", "organic", "physical", "rapid", "semicircular",
    "sideways", "sinuous", "steep", "straight", "subtle", "ultra", "vertical",
})

_TOP_KEYS = frozenset({
    "version", "advanced", "mode", "task_types", "subject_definitions", "summary",
    "retention_analysis", "alignment", "style", "shots", "overall_soundscape",
    "non_diegetic_music",
})
_SUBJECT_DEF_KEYS = frozenset({"target", "description", "sources"})
_SOURCE_KEYS = frozenset({"slot", "role"})
_RETENTION_KEYS = frozenset({"target", "shots", "scope", "relationship", "detail"})
_SHOT_KEYS = frozenset({
    "number", "start_ms", "transition", "style", "composition", "subject_state",
    "action_chain", "camera_chain", "environment_feedback", "lighting", "continuity",
    "dialogue", "scene_sound",
})
_COMP_KEYS = frozenset({"framing_id", "shot_size", "framing"})
_STATE_KEYS = frozenset({"summary", "gaze", "expression", "breathing", "posture", "hands"})
_ACTION_KEYS = frozenset({
    "initial_state", "trigger", "primary_action", "additional_actions",
    "displacement", "contact_or_reaction", "final_state",
})
_CAMERA_KEYS = frozenset({
    "movement_id", "variant_id", "position", "movement", "direction",
    "speed", "amplitude", "subject_followed",
    "secondary_movement_id", "secondary_variant_id", "secondary_movement", "secondary_direction",
    "focus", "depth_of_field",
})
_ENV_KEYS = frozenset({"physical_response", "effects"})
_EFFECT_KEYS = frozenset({"trigger", "effect", "motion", "response"})
_LIGHTING_KEYS = frozenset({"lighting", "light_direction", "colour_contrast", "reflections", "atmosphere", "materials"})
_CONTINUITY_KEYS = frozenset({"continuity", "recovery"})
_DIALOGUE_KEYS = frozenset({
    "speakers", "identity", "language", "text", "delivery",
    "voiceover", "singing", "from_previous", "to_next", "cutoff",
})

# Raw prompt parsing regexes (aligned with h3_continuity/prompt_fields.py & web/h3c_prompt_sections.mjs)
_SECTION_NAMES = (
    "subject_definitions", "summary", "retention_analysis",
    "detailed_description", "integrated_multimodal_description",
    "overall_soundscape", "non_diegetic_music",
)
_DIALOGUE_TAG_RE = re.compile(r"<d>[\s\S]*?(?:</d>|\Z)")
_HEADER_RE = re.compile(r"^[ \t]*(" + "|".join(_SECTION_NAMES) + r"|[a-z]+_[a-z_]*|[a-z]+(?=:[ \t]*\r?$)):", re.M)
_SHOT_RE = re.compile(r"^[ \t]*(\[Shot ([1-9][0-9]*)\])(?=\s|$)", re.M)
_LABEL_PAT = r"(?:<(?:Subject|Picture|Video|Audio) [1-9][0-9]*>|@(?:image|video_audio|video|audio)[1-9][0-9]*)"
_DEFINITION_RE = re.compile(r"(" + _LABEL_PAT + r")\s+is\s+([\s\S]+)\Z")
_SOURCE_RE = re.compile(r";\s*(?:([^;\r\n]*?)\s+)?reference:\s*@?((?:image|video_audio|video|audio)[0-9]+)\Z", re.I)
_RETENTION_RE = re.compile(r"(" + _LABEL_PAT + r")\s*(?:\(([^)]*)\))?\s*:\s*([^\n]+?)(?:\s+-\s+([\s\S]*))?\Z")
_CLOCK_RE = re.compile(r"^At\s+(\d+):([0-5]\d)\.(\d{3}),\s*", re.I)
_CUT_TRANS_RE = re.compile(r"^(?:the camera cuts to a new shot\.|the camera cuts to\b[^.]*\.|the shot (?:cuts|transitions|changes|switches) to\b[^.]*\.)\s*", re.I)
_CONT_TRANS_RE = re.compile(r"^the view continues without a cut\.\s*", re.I)
_SPEECH_RE = re.compile(
    r"([\s\S]*?)\((S[1-9][0-9]*(?:,S[1-9][0-9]*)*)\)(?:,\s*([\s\S]*?),)?\s+"
    r"(says in an off-screen voiceover|sings|says):\s*<d>\[([^\]\r\n]+)\]\s*([\s\S]*?)</d>"
)
_VOICEOVER_TAIL_RE = re.compile(
    r" while (?:the corresponding on-screen characters'|his|her|their|the character's) lips remain completely closed\."
)
_AUDIO_TAILS = (" The audio continues seamlessly across the cut.", " The audio continues seamlessly.")
_SUBJECT_TAG_RE = re.compile(r"<Subject [1-9][0-9]*>")
_SPEAKER_ID_RE = re.compile(r"^S[1-9]\d*$", re.I)

_RAW_CUE_SPECS = (
    ("style", "Style", False),
    ("composition", "Composition", False),
    ("initial_state", "Initial state", False),
    ("trigger", "Trigger", False),
    ("action", "Action", True),
    ("contact", "Contact", False),
    ("reaction", "Reaction", False),
    ("shot_size", "Shot size", False),
    ("camera_position", "Camera position", False),
    ("camera_movement", "Camera movement", False),
    ("camera_direction", "Camera direction", False),
    ("camera_speed", "Camera speed", False),
    ("camera_amplitude", "Camera amplitude", False),
    ("camera_subject", "Camera subject", False),
    ("focus", "Focus", False),
    ("effect_trigger", "Effect N trigger", False),
    ("effect", "Effect N", False),
    ("effect_motion", "Effect N motion", False),
    ("effect_response", "Effect N response", False),
    ("physical_response", "Physical response", False),
    ("lighting", "Lighting", False),
    ("light_direction", "Light direction", False),
    ("colour_contrast", "Colour and contrast", False),
    ("reflections", "Reflections", False),
    ("atmosphere", "Atmosphere", False),
    ("materials", "Materials", False),
    ("depth_of_field", "Depth of field", False),
    ("gaze", "Gaze", False),
    ("expression", "Expression", False),
    ("breathing", "Breathing", False),
    ("posture", "Posture", False),
    ("hands", "Hands", False),
    ("continuity", "Continuity", False),
    ("recovery", "Recovery", False),
    ("end_state", "End state", False),
    ("dialogue", "Dialogue", True),
    ("scene_sound", "Scene sound", False),
)


def _build_cue_patterns():
    out = []
    for key, prefix, repeatable in _RAW_CUE_SPECS:
        pat = prefix.replace(" N", r" ([1-9][0-9]*)", 1)
        if repeatable:
            pat += r"(?: ([1-9][0-9]*))?"
        out.append((key, re.compile(r"^[ \t]*" + pat + r":[ \t]*", re.M)))
    return tuple(out)


_CUE_PATTERNS = _build_cue_patterns()

# Linter regexes (mirrored identically in web/h3c_prompt_spec.mjs)
_LOW_FRAMING_RE = re.compile(
    r"\b(?:low[- ]angle|low three[- ]quarter|worm'?s[- ]eye|fisheye\s+low|ground[- ]level|knee[- ]level|straight[- ]up\s+nadir|low\s+over[- ]the[- ]shoulder)\b",
    re.I,
)
_HIGH_FRAMING_RE = re.compile(
    r"\b(?:high[- ]angle|high three[- ]quarter|bird'?s[- ]eye|top[- ]down|over[- ]the[- ]head\s+high|surveillance\s+high|steep\s+overhead|high\s+over[- ]the[- ]shoulder)\b",
    re.I,
)
_HIGH_POSITION_RE = re.compile(
    r"\b(?:high\s+aerial|aerial\s+(?:rig|view|vantage|drone|crane|camera)|bird'?s[- ]eye|top[- ]down|straight\s+overhead|overhead\s+(?:rig|vantage|angle|camera)|crane\s+high|drone\s+high|elevated\s+high)\b",
    re.I,
)
_LOW_POSITION_RE = re.compile(
    r"\b(?:ground[- ]level|skimming\s+the\s+(?:floor|ground|asphalt)|worm'?s[- ]eye|low[- ]angle|low\s+near\s+the\s+(?:floor|ground|asphalt)|knee[- ]level)\b",
    re.I,
)
_DEEP_DOF_RE = re.compile(r"\b(?:deep\s+focus|everything\s+(?:in\s+)?(?:sharp|crisp)|front[- ]to[- ]back\s+(?:sharp|crisp)|pan[- ]focus|infinite\s+depth)\b", re.I)
_SHALLOW_FOCUS_RE = re.compile(r"\b(?:rack\s+focus|pull\s+focus|shallow(?:\s+depth)?|bokeh|blurred\s+background|soft(?:ened)?\s+background|selective\s+focus)\b", re.I)
_SHALLOW_DOF_RE = re.compile(r"\b(?:shallow\s+depth\s+of\s+field|heavy\s+bokeh|razor[- ]thin\s+(?:depth|focus))\b", re.I)
_DEEP_FOCUS_RE = re.compile(r"\b(?:everything\s+in\s+sharp\s+focus|deep\s+focus|front[- ]to[- ]back\s+sharp)\b", re.I)
_SUMMARY_CAMERA_RE = re.compile(
    r"\b(?:dolly(?:\s+in|\s+out|\s+zoom)?|pan(?:s|ning)?\s+(?:left|right)|tilt(?:s|ing)?\s+(?:up|down)|"
    r"orbit(?:s|ing)?|tracking\s+shot|side\s+tracking|crane\s+(?:up|down)|drone\s+(?:aerial|shot|overview)|"
    r"aerial\s+(?:overview|shot|view|glide)|handheld\s+(?:shot|camera|drift)|zoom(?:s|ing)?\s+(?:in|out)|"
    r"crash\s+zoom|whip[- ]pan|fisheye|wide\s+shot|medium\s+shot|close[- ]up|low[- ]angle|high[- ]angle|"
    r"bird'?s[- ]eye|worm'?s[- ]eye|over[- ]the[- ]shoulder|\bPOV\b|rack\s+focus|depth\s+of\s+field|bokeh)\b",
    re.I,
)
_NON_CAMERA_FIELD_CAMERA_RE = re.compile(
    r"\b(?:"
    r"camera\s+(?:moves?|glides?|tracks?|doll(?:y|ies)|trucks?|pans?|tilts?|orbits?|pushes?|pulls?|rises?|descends?|swoops?|dives?|skims?|sweeps?|circles?|arcs?|rolls?|zooms?|holds?|locks?|stays?\s+static|vantage|angle|position|height|placement|movement|motion|framing)|"
    r"(?:static|locked[- ]off|fixed|handheld|aerial|overhead|low[- ]angle|high[- ]angle|tracking|dolly|crane|drone|fpv|pov|selfie)\s+camera|"
    r"extreme\s+(?:wide|long|close[- ]?up)(?:\s+shot)?|"
    r"(?:wide|long|full|medium|cowboy|two|three|group|establishing|master|aerial|overhead|tracking|static|dolly|crane|drone|arc|orbit|pov|handheld)\s+shot|"
    r"close[- ]up|low[- ]angle|high[- ]angle|dutch\s+angle|bird'?s[- ]eye|worm'?s[- ]eye|over[- ]the[- ]shoulder|"
    r"OTS\s+(?:shot|framing|angle|view)|point[- ]of[- ]view|POV|"
    r"top[- ]down\s+(?:view|angle|shot|framing|perspective)|eye[- ]level\s+(?:shot|angle|framing|camera)|"
    r"dolly(?:\s+in|\s+out|\s+zoom)?|truck(?:s|ing)?\s+(?:left|right)|pedestal(?:s|ing)?\s+(?:up|down)|"
    r"pan(?:s|ning)?\s+(?:left|right)|whip[- ]pan|"
    r"(?:slow|fast|smooth|gentle|vertical|camera|shot|lens)\s+tilt(?:s|ing)?\s+(?:up|down)|"
    r"crane\s+(?:up|down)|zoom(?:s|ing)?\s+(?:in|out)|crash\s+zoom|snap\s+zoom|"
    r"side\s+tracking|backward\s+tracking|follow\s+tracking|ground\s+skim|s[- ]curve\s+glide|"
    r"bullet\s+time|barrel\s+roll|fpv\s+flythrough|"
    r"drone\s+(?:aerial|shot|overview|flyover)|aerial\s+(?:overview|shot|view|glide|flyover)|"
    r"handheld\s+(?:shot|camera|drift|shake)|(?:360(?:°|\s*deg(?:ree)?s?)?|reverse)\s+orbit|"
    r"fisheye|(?:8|12|14|16|18|24|28|35|50|85|105|135|200)\s*mm\s+lens|"
    r"wide[- ]angle\s+lens|telephoto\s+lens|macro\s+lens|"
    r"rack\s+focus|pull(?:s|ing)?\s+focus|depth\s+of\s+field|shallow\s+focus|deep\s+focus|"
    r"soft[- ]focus|out[- ]of[- ]focus|(?:sharp\s+)?(?:foreground|background|midground)\s+focus|"
    r"bokeh|defocused\s+(?:foreground|background)|(?:foreground|background)\s+blur"
    r")\b",
    re.I,
)

# Screen-FX regexes mirrored identically from h3_continuity/h3_prompt_validate.py:675-716
_SCREEN_FX_PATTERNS = (
    ("vignette", re.compile(r"\bvignett(?:e|ed|ing)\b", re.I)),
    ("grain", re.compile(r"\b(?:film\s+)?grain(?:y|iness)?\b", re.I)),
    ("crackle", re.compile(r"\bcrackl(?:e|ed|ing)\b", re.I)),
    ("35mm", re.compile(r"\b35\s*mm\b", re.I)),
    ("16mm", re.compile(r"\b16\s*mm\b", re.I)),
    ("anamorphic", re.compile(r"\banamorphic\b", re.I)),
    ("vintage", re.compile(r"\bvintage\b", re.I)),
    ("analog", re.compile(r"\banalog(?:ue)?\b", re.I)),
    ("scratches", re.compile(r"\b(?:film\s+)?scratch(?:es|ed|ing)?\b", re.I)),
    ("light leak", re.compile(r"\blight\s+leaks?\b", re.I)),
    ("lens flare", re.compile(r"\blens\s+flares?\b", re.I)),
    ("letterbox", re.compile(r"\bletterbox(?:ed|ing)?\b", re.I)),
    ("VHS", re.compile(r"\bvhs\b", re.I)),
    ("CRT", re.compile(r"\bcrt\b", re.I)),
    ("flicker", re.compile(r"\bflicker(?:s|ed|ing)?\b", re.I)),
    ("overlay", re.compile(r"\boverlays?\b", re.I)),
)
_FX_NEGATION = re.compile(
    r"\b(?:without|avoid(?:ing)?|free\s+of|"
    r"never(?:\s+(?:add|use|introduce|reproduce|import|carry\s+over)\w*)?|"
    r"do\s+not\s+(?:add|use|introduce|reproduce|import|carry\s+over)|no)\b",
    re.I,
)
_FX_CLAUSE_BREAK = re.compile(r"[.!?;]|\n\s*\n|\n(?=[ \t]*(?:\[Shot\s+\d+\]|[A-Za-z][A-Za-z0-9_]*:))", re.I)
_FX_NONVISUAL_NO = re.compile(r"^(?:unsolicited\s+|added\s+)?(?:music|dialogue|speech|sound|cuts?|pause|reset)\b", re.I)
_FX_FINITE_VERB = re.compile(r"\b(?:is|are|was|were|has|have|had|shows?|adds?|uses?|features?|applies|keeps?|stays?|becomes?)\b", re.I)
_FX_CONTRAST = re.compile(r"\b(?:but|except|however|while|whereas|instead)\b", re.I)
_DIEGETIC_CRACKLE = re.compile(
    r"\b(?:fire|hearth|campfire|bonfire|fireplace|embers?|flames?|sparks?|electric(?:al)?|machinery|welding)\b",
    re.I,
)


def clean_line(value) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"[ \t\r\n]+", " ", value).strip()


def strip_end_punct(value) -> str:
    return re.sub(r"[.!?]+$", "", clean_line(value)).strip()


def sentence(value) -> str:
    text = clean_line(value)
    if not text:
        return ""
    if text.endswith((".", "!", "?", "</d>")):
        return text
    return text + "."


def clause_lower(value) -> str:
    text = clean_line(value)
    if len(text) < 2:
        return text
    if text.startswith(("<Subject", "<Picture", "<Video", "<Audio", "@", "I ")):
        return text
    if "A" <= text[0] <= "Z" and "a" <= text[1] <= "z":
        first = re.split(r"[\s\-/,;:]+", text, maxsplit=1)[0].lower()
        if first in _CLAUSE_STARTERS:
            return text[0].lower() + text[1:]
    return text


def _compound_clause_lower(value) -> str:
    text = clean_line(value)
    if len(text) < 2:
        return text
    if text.startswith(("<Subject", "<Picture", "<Video", "<Audio", "@", "I ")):
        return text
    if "A" <= text[0] <= "Z" and "a" <= text[1] <= "z":
        first = re.split(r"[\s\-/,;:]+", text, maxsplit=1)[0].lower()
        if first in _COMPOUND_LOWER_STARTERS:
            return text[0].lower() + text[1:]
    return text


def _resolve_movement_id(move) -> str:
    if isinstance(move, dict):
        mid = clean_line(move.get("id") or move.get("movement_id") or "")
        if mid:
            return mid
        move = move.get("movement") or ""
    text = clean_line(move or "")
    if not text:
        return ""
    if text in MOVEMENT_AXES:
        return text
    return MOVEMENT_NAME_TO_ID.get(text.lower(), "")


def can_combine_movements(move_a, move_b) -> tuple[bool, str]:
    id_a = _resolve_movement_id(move_a)
    id_b = _resolve_movement_id(move_b)
    if id_a and id_b and id_a == id_b:
        return False, "Already selected as primary move"
    axes_a = set(MOVEMENT_AXES.get(id_a, ()))
    axes_b = set(MOVEMENT_AXES.get(id_b, ()))
    if not axes_a or not axes_b:
        return True, ""
    if "lock" in axes_a or "lock" in axes_b:
        return False, "Static lock cannot combine with motion"
    if "rig_attached" in axes_a and "rig_attached" in axes_b:
        return False, "Only one body-mounted rig allowed"
    if ("rig_attached" in axes_a and (axes_b & _TRANSLATION_AXES)) or (
        "rig_attached" in axes_b and (axes_a & _TRANSLATION_AXES)
    ):
        return False, "Attached rig cannot fly independently"
    shared = axes_a & axes_b
    for axis, reason in _AXIS_CLASH_REASONS:
        if axis in shared:
            return False, reason
    return True, ""


def format_clock_ms(ms: int) -> str:
    total = max(0, int(round(ms)))
    return f"{total // 60000:02d}:{(total // 1000) % 60:02d}.{total % 1000:03d}"


def _normalize_na(value) -> str:
    text = clean_line(value)
    return "" if text.lower() == "n/a" else text


def _normalize_slot(value) -> str:
    text = clean_line(value)
    if text.startswith("@"):
        text = text[1:].strip()
    return text


def _normalize_role(value) -> str:
    text = clean_line(value)
    text = re.sub(r"\s*reference\s*$", "", text, flags=re.I).strip()
    return text


def _empty_shot(number: int = 1) -> dict:
    return {
        "number": int(number),
        "start_ms": 0,
        "transition": "",
        "style": "",
        "composition": {
            "framing_id": "",
            "shot_size": "",
            "framing": "",
        },
        "subject_state": {
            "summary": "",
            "gaze": "",
            "expression": "",
            "breathing": "",
            "posture": "",
            "hands": "",
        },
        "action_chain": {
            "initial_state": "",
            "trigger": "",
            "primary_action": "",
            "additional_actions": [],
            "displacement": "",
            "contact_or_reaction": "",
            "final_state": "",
        },
        "camera_chain": {
            "movement_id": "",
            "variant_id": "",
            "position": "",
            "movement": "",
            "direction": "",
            "speed": "",
            "amplitude": "",
            "subject_followed": "",
            "secondary_movement_id": "",
            "secondary_variant_id": "",
            "secondary_movement": "",
            "secondary_direction": "",
            "focus": "",
            "depth_of_field": "",
        },
        "environment_feedback": {
            "physical_response": "",
            "effects": [],
        },
        "lighting": {
            "lighting": "",
            "light_direction": "",
            "colour_contrast": "",
            "reflections": "",
            "atmosphere": "",
            "materials": "",
        },
        "continuity": {
            "continuity": "",
            "recovery": "",
        },
        "dialogue": [],
        "scene_sound": "",
    }


def create_empty_prompt_spec(*, advanced: bool = False) -> dict:
    return {
        "version": 1,
        "advanced": bool(advanced),
        "mode": "auto",
        "task_types": [],
        "subject_definitions": [],
        "summary": "",
        "retention_analysis": [],
        "alignment": [],
        "style": "",
        "shots": [_empty_shot(1)],
        "overall_soundscape": "",
        "non_diegetic_music": "",
    }


def _normalize_dialogue_item(item: dict) -> dict:
    raw_speakers = item.get("speakers")
    if isinstance(raw_speakers, str):
        raw_speakers = re.split(r"[,\s]+", raw_speakers.strip())
    speakers = [
        s.strip().upper()
        for s in (raw_speakers or [])
        if isinstance(s, str) and _SPEAKER_ID_RE.fullmatch(s.strip())
    ]
    if not speakers:
        speakers = ["S1"]
    language = re.sub(r"[\[\]\r\n<>]", "", clean_line(item.get("language") or "English")) or "English"
    voiceover = bool(item.get("voiceover", False))
    singing = bool(item.get("singing", False)) and not voiceover
    from_prev = bool(item.get("from_previous", False))
    to_next = bool(item.get("to_next", False))
    cutoff = bool(item.get("cutoff", False)) and not to_next
    return {
        "speakers": speakers,
        "identity": clean_line(item.get("identity") or ""),
        "language": language,
        "text": clean_line(item.get("text") or ""),
        "delivery": clean_line(item.get("delivery") or "").rstrip("."),
        "voiceover": voiceover,
        "singing": singing,
        "from_previous": from_prev,
        "to_next": to_next,
        "cutoff": cutoff,
    }


def _normalize_shot(raw: dict, idx: int) -> dict:
    shot = _empty_shot(idx)
    if not isinstance(raw, dict):
        return shot
    num = raw.get("number")
    shot["number"] = int(num) if (type(num) is int and num >= 1) else idx
    start_ms = raw.get("start_ms", 0)
    shot["start_ms"] = int(start_ms) if (type(start_ms) is int and start_ms >= 0) else 0
    if idx == 1:
        shot["start_ms"] = 0
    trans = clean_line(raw.get("transition") or "").lower()
    shot["transition"] = trans if trans in TRANSITION_ENUM else ""
    shot["style"] = clean_line(raw.get("style") or "")

    comp = raw.get("composition") if isinstance(raw.get("composition"), dict) else {}
    shot["composition"] = {
        "framing_id": clean_line(comp.get("framing_id") or ""),
        "shot_size": clean_line(comp.get("shot_size") or ""),
        "framing": clean_line(comp.get("framing") or ""),
    }

    state = raw.get("subject_state") if isinstance(raw.get("subject_state"), dict) else {}
    shot["subject_state"] = {k: clean_line(state.get(k) or "") for k in ("summary", "gaze", "expression", "breathing", "posture", "hands")}

    act = raw.get("action_chain") if isinstance(raw.get("action_chain"), dict) else {}
    extra_raw = act.get("additional_actions") if isinstance(act.get("additional_actions"), list) else []
    shot["action_chain"] = {
        "initial_state": clean_line(act.get("initial_state") or ""),
        "trigger": clean_line(act.get("trigger") or ""),
        "primary_action": clean_line(act.get("primary_action") or ""),
        "additional_actions": [clean_line(x) for x in extra_raw if clean_line(x)],
        "displacement": clean_line(act.get("displacement") or ""),
        "contact_or_reaction": clean_line(act.get("contact_or_reaction") or ""),
        "final_state": clean_line(act.get("final_state") or ""),
    }

    cam = raw.get("camera_chain") if isinstance(raw.get("camera_chain"), dict) else {}
    shot["camera_chain"] = {
        "movement_id": clean_line(cam.get("movement_id") or ""),
        "variant_id": clean_line(cam.get("variant_id") or ""),
        "position": clean_line(cam.get("position") or ""),
        "movement": clean_line(cam.get("movement") or ""),
        "direction": clean_line(cam.get("direction") or ""),
        "speed": clean_line(cam.get("speed") or "").lower(),
        "amplitude": clean_line(cam.get("amplitude") or "").lower(),
        "subject_followed": clean_line(cam.get("subject_followed") or ""),
        "secondary_movement_id": clean_line(cam.get("secondary_movement_id") or ""),
        "secondary_variant_id": clean_line(cam.get("secondary_variant_id") or ""),
        "secondary_movement": clean_line(cam.get("secondary_movement") or ""),
        "secondary_direction": clean_line(cam.get("secondary_direction") or ""),
        "focus": clean_line(cam.get("focus") or ""),
        "depth_of_field": clean_line(cam.get("depth_of_field") or ""),
    }

    env = raw.get("environment_feedback") if isinstance(raw.get("environment_feedback"), dict) else {}
    effs = []
    for eff in (env.get("effects") if isinstance(env.get("effects"), list) else []):
        if not isinstance(eff, dict):
            continue
        item = {k: clean_line(eff.get(k) or "") for k in ("trigger", "effect", "motion", "response")}
        if any(item.values()):
            effs.append(item)
    shot["environment_feedback"] = {
        "physical_response": clean_line(env.get("physical_response") or ""),
        "effects": effs,
    }

    light = raw.get("lighting") if isinstance(raw.get("lighting"), dict) else {}
    shot["lighting"] = {k: clean_line(light.get(k) or "") for k in ("lighting", "light_direction", "colour_contrast", "reflections", "atmosphere", "materials")}

    cont = raw.get("continuity") if isinstance(raw.get("continuity"), dict) else {}
    shot["continuity"] = {k: clean_line(cont.get(k) or "") for k in ("continuity", "recovery")}

    dlgs = []
    for d in (raw.get("dialogue") if isinstance(raw.get("dialogue"), list) else []):
        if isinstance(d, dict):
            item = _normalize_dialogue_item(d)
            if item["text"]:
                dlgs.append(item)
    shot["dialogue"] = dlgs
    shot["scene_sound"] = clean_line(raw.get("scene_sound") or "")
    return shot


def normalize_prompt_spec(spec: dict) -> dict:
    if not isinstance(spec, dict):
        return create_empty_prompt_spec()
    out = create_empty_prompt_spec(advanced=bool(spec.get("advanced", False)))
    mode = clean_line(spec.get("mode") or "auto").lower()
    out["mode"] = mode if mode in MODE_ENUM else "auto"
    raw_tasks = spec.get("task_types") if isinstance(spec.get("task_types"), list) else []
    out["task_types"] = [clean_line(t) for t in raw_tasks if clean_line(t)]

    defs = []
    for item in (spec.get("subject_definitions") if isinstance(spec.get("subject_definitions"), list) else []):
        if not isinstance(item, dict):
            continue
        sources = []
        for src in (item.get("sources") if isinstance(item.get("sources"), list) else []):
            if not isinstance(src, dict):
                continue
            slot = _normalize_slot(src.get("slot") or "")
            if slot:
                sources.append({"slot": slot, "role": _normalize_role(src.get("role") or "")})
        target = clean_line(item.get("target") or "")
        desc = re.sub(r"^is\s+", "", clean_line(item.get("description") or ""), flags=re.I).strip()
        if target or desc:
            defs.append({"target": target, "description": desc, "sources": sources})
    out["subject_definitions"] = defs

    out["summary"] = clean_line(spec.get("summary") or "")

    rets = []
    for item in (spec.get("retention_analysis") if isinstance(spec.get("retention_analysis"), list) else []):
        if not isinstance(item, dict):
            continue
        raw_shots = item.get("shots") if isinstance(item.get("shots"), list) else []
        shot_nums = sorted({int(n) for n in raw_shots if type(n) is int and n >= 1})
        rets.append({
            "target": clean_line(item.get("target") or ""),
            "shots": shot_nums,
            "scope": clean_line(item.get("scope") or ""),
            "relationship": clean_line(item.get("relationship") or ""),
            "detail": clean_line(item.get("detail") or ""),
        })
    out["retention_analysis"] = rets

    raw_align = spec.get("alignment") if isinstance(spec.get("alignment"), list) else []
    out["alignment"] = [clean_line(a) for a in raw_align if clean_line(a)]
    out["style"] = clean_line(spec.get("style") or "")

    raw_shots = spec.get("shots") if isinstance(spec.get("shots"), list) else []
    out["shots"] = [_normalize_shot(s, i) for i, s in enumerate(raw_shots, 1)] or [_empty_shot(1)]
    out["overall_soundscape"] = _normalize_na(spec.get("overall_soundscape") or "")
    out["non_diegetic_music"] = _normalize_na(spec.get("non_diegetic_music") or "")
    return out


def _check_keys(obj: dict, allowed: frozenset[str], path: str) -> None:
    extra = sorted(set(obj.keys()) - allowed)
    if extra:
        raise ValueError(f"{path} has unknown key(s): {', '.join(extra)}")


def _check_catalog_id(value, path: str) -> None:
    if value is None:
        return
    if not isinstance(value, str):
        raise ValueError(f"{path} must be a string")
    if len(value.strip()) > 64:
        raise ValueError(f"{path} must be at most 64 characters")


def validate_prompt_spec(spec: dict, *, strict_keys: bool = True) -> dict:
    if not isinstance(spec, dict):
        raise ValueError("prompt_spec must be a JSON object")
    version = spec.get("version")
    if type(version) is not int or version != 1:
        raise ValueError("prompt_spec.version must be 1")
    if strict_keys:
        _check_keys(spec, _TOP_KEYS, "prompt_spec")
    if "advanced" in spec and type(spec["advanced"]) is not bool:
        raise ValueError("prompt_spec.advanced must be a boolean")
    mode = spec.get("mode", "auto")
    if not isinstance(mode, str) or mode.lower() not in MODE_ENUM:
        raise ValueError(f"prompt_spec.mode must be one of {', '.join(MODE_ENUM)}")
    if "subject_definitions" in spec:
        if not isinstance(spec["subject_definitions"], list):
            raise ValueError("prompt_spec.subject_definitions must be a list")
        for i, item in enumerate(spec["subject_definitions"]):
            if not isinstance(item, dict):
                raise ValueError(f"prompt_spec.subject_definitions[{i}] must be an object")
            if strict_keys:
                _check_keys(item, _SUBJECT_DEF_KEYS, f"prompt_spec.subject_definitions[{i}]")
            if "sources" in item:
                if not isinstance(item["sources"], list):
                    raise ValueError(f"prompt_spec.subject_definitions[{i}].sources must be a list")
                for j, src in enumerate(item["sources"]):
                    if not isinstance(src, dict):
                        raise ValueError(f"prompt_spec.subject_definitions[{i}].sources[{j}] must be an object")
                    if strict_keys:
                        _check_keys(src, _SOURCE_KEYS, f"prompt_spec.subject_definitions[{i}].sources[{j}]")
    if "retention_analysis" in spec:
        if not isinstance(spec["retention_analysis"], list):
            raise ValueError("prompt_spec.retention_analysis must be a list")
        for i, item in enumerate(spec["retention_analysis"]):
            if not isinstance(item, dict):
                raise ValueError(f"prompt_spec.retention_analysis[{i}] must be an object")
            if strict_keys:
                _check_keys(item, _RETENTION_KEYS, f"prompt_spec.retention_analysis[{i}]")

    raw_shots = spec.get("shots")
    if not isinstance(raw_shots, list) or not raw_shots:
        raise ValueError("prompt_spec.shots must be a non-empty list")
    prev_ms = -1
    for i, raw_shot in enumerate(raw_shots):
        sp = f"prompt_spec.shots[{i}]"
        if not isinstance(raw_shot, dict):
            raise ValueError(f"{sp} must be an object")
        if strict_keys:
            _check_keys(raw_shot, _SHOT_KEYS, sp)
        start_ms = raw_shot.get("start_ms", 0)
        if type(start_ms) is not int or start_ms < 0:
            raise ValueError(f"{sp}.start_ms must be a non-negative integer")
        if i == 0 and start_ms != 0:
            raise ValueError("prompt_spec.shots[0].start_ms must be 0")
        if i > 0 and start_ms <= prev_ms:
            raise ValueError(f"{sp}.start_ms must strictly increase")
        prev_ms = start_ms
        trans = raw_shot.get("transition", "")
        if not isinstance(trans, str) or trans.strip().lower() not in TRANSITION_ENUM:
            raise ValueError(f"{sp}.transition must be '', 'cut', or 'continue'")

        for field_name, allowed in (
            ("composition", _COMP_KEYS),
            ("subject_state", _STATE_KEYS),
            ("action_chain", _ACTION_KEYS),
            ("camera_chain", _CAMERA_KEYS),
            ("environment_feedback", _ENV_KEYS),
            ("lighting", _LIGHTING_KEYS),
            ("continuity", _CONTINUITY_KEYS),
        ):
            sub = raw_shot.get(field_name)
            if sub is not None:
                if not isinstance(sub, dict):
                    raise ValueError(f"{sp}.{field_name} must be an object")
                if strict_keys:
                    _check_keys(sub, allowed, f"{sp}.{field_name}")

        comp = raw_shot.get("composition") or {}
        _check_catalog_id(comp.get("framing_id"), f"{sp}.composition.framing_id")

        cam = raw_shot.get("camera_chain") or {}
        _check_catalog_id(cam.get("movement_id"), f"{sp}.camera_chain.movement_id")
        _check_catalog_id(cam.get("variant_id"), f"{sp}.camera_chain.variant_id")
        _check_catalog_id(cam.get("secondary_movement_id"), f"{sp}.camera_chain.secondary_movement_id")
        _check_catalog_id(cam.get("secondary_variant_id"), f"{sp}.camera_chain.secondary_variant_id")
        spd = cam.get("speed", "")
        if not isinstance(spd, str) or spd.strip().lower() not in SPEED_ENUM:
            raise ValueError(f"{sp}.camera_chain.speed must be one of slow, normal, fast or empty")
        amp = cam.get("amplitude", "")
        if not isinstance(amp, str) or amp.strip().lower() not in AMPLITUDE_ENUM:
            raise ValueError(f"{sp}.camera_chain.amplitude must be one of small, normal, large or empty")

        env = raw_shot.get("environment_feedback") or {}
        if "effects" in env:
            if not isinstance(env["effects"], list):
                raise ValueError(f"{sp}.environment_feedback.effects must be a list")
            for j, eff in enumerate(env["effects"]):
                if not isinstance(eff, dict):
                    raise ValueError(f"{sp}.environment_feedback.effects[{j}] must be an object")
                if strict_keys:
                    _check_keys(eff, _EFFECT_KEYS, f"{sp}.environment_feedback.effects[{j}]")

        if "dialogue" in raw_shot:
            if not isinstance(raw_shot["dialogue"], list):
                raise ValueError(f"{sp}.dialogue must be a list")
            for j, dlg in enumerate(raw_shot["dialogue"]):
                if not isinstance(dlg, dict):
                    raise ValueError(f"{sp}.dialogue[{j}] must be an object")
                if strict_keys:
                    _check_keys(dlg, _DIALOGUE_KEYS, f"{sp}.dialogue[{j}]")

    return normalize_prompt_spec(spec)


def _format_dialogue_line(item: dict) -> str:
    """Verbatim mirror of h3_continuity/story_writer.py:2755-2790."""
    text = clean_line(item.get("text") or "")
    if not text:
        return ""
    norm = _normalize_dialogue_item(item)
    words = norm["text"]
    if norm["from_previous"] and not words.startswith("<scenetrans>"):
        words = "<scenetrans>" + words
    if norm["to_next"] and not words.endswith("<scenetrans>"):
        words += "<scenetrans>"
    elif norm["cutoff"] and not words.endswith("<cutoff>"):
        words += "<cutoff>"
    action = "says in an off-screen voiceover" if norm["voiceover"] else ("sings" if norm["singing"] else "says")
    lead = f"{norm['identity']} " if norm["identity"] else ""
    deliv = f", {norm['delivery']}," if norm["delivery"] else ""
    spoken = f"{lead}({','.join(norm['speakers'])}){deliv} {action}: <d>[{norm['language']}] {words}</d>"
    if norm["voiceover"]:
        spoken += " while the corresponding on-screen characters' lips remain completely closed."
    if norm["from_previous"] or norm["to_next"]:
        spoken += " The audio continues seamlessly across the cut."
    return spoken


def _compile_camera_movement(cam: dict) -> str:
    movement = clean_line(cam.get("movement") or "")
    direction = clean_line(cam.get("direction") or "")
    speed = clean_line(cam.get("speed") or "").lower()
    amplitude = clean_line(cam.get("amplitude") or "").lower()
    subject = clean_line(cam.get("subject_followed") or "")
    sec_move = clean_line(cam.get("secondary_movement") or "")
    sec_dir = clean_line(cam.get("secondary_direction") or "")

    move_lc = movement.lower()
    sec_lc = sec_move.lower()

    # Rule 3a: Static primary suppresses any secondary motion
    if move_lc in STATIC_MOVEMENTS:
        out = "The camera remains static"
        if subject:
            out += f", framing {strip_end_punct(subject)}"
        return out + "."

    # Rule 2: Orphan secondary movement promotes cleanly when primary is empty
    if not movement and sec_move:
        movement, direction = sec_move, sec_dir
        move_lc = sec_lc
        sec_move, sec_dir, sec_lc = "", "", ""
        if move_lc in STATIC_MOVEMENTS:
            out = "The camera remains static"
            if subject:
                out += f", framing {strip_end_punct(subject)}"
            return out + "."

    # Rule 3b: Suppress static secondary cleanly (lint flags both clash codes)
    if sec_lc in STATIC_MOVEMENTS:
        sec_move, sec_dir, sec_lc = "", "", ""

    # Rule 1: Single-move fast path (orphan secondary_direction ignored; frozen clause_lower preserves byte parity)
    if not sec_move:
        if not (movement or direction or speed or amplitude or subject):
            return ""
        if movement:
            if move_lc in CAMERA_VERB_MAP:
                lead = f"The camera {CAMERA_VERB_MAP[move_lc]}"
            elif move_lc.startswith(("the camera ", "camera ")):
                lead = strip_end_punct(movement)
            else:
                lead = f"The camera moves with {clause_lower(strip_end_punct(movement))}"
        else:
            lead = "The camera moves"

        parts = [lead]
        if direction:
            parts.append(f", {clause_lower(strip_end_punct(direction))}")
        if speed and amplitude:
            parts.append(f" at {speed} speed with {amplitude} amplitude")
        elif speed:
            parts.append(f" at {speed} speed")
        elif amplitude:
            parts.append(f" with {amplitude} amplitude")
        if subject and subject.lower() not in direction.lower():
            parts.append(f", following {strip_end_punct(subject)}")
        return "".join(parts) + "."

    # Rule 4: Feel-as-Primary + Spatial/Optical-as-Secondary auto-canonicalization
    if move_lc in FEEL_MOVEMENTS and sec_lc not in FEEL_MOVEMENTS:
        movement, direction, sec_move, sec_dir = sec_move, sec_dir, movement, direction
        move_lc, sec_lc = sec_lc, move_lc

    if move_lc in CAMERA_VERB_MAP:
        lead = f"The camera {CAMERA_VERB_MAP[move_lc]}"
    elif move_lc.startswith(("the camera ", "camera ")):
        lead = strip_end_punct(movement)
    else:
        lead = f"The camera moves with {_compound_clause_lower(strip_end_punct(movement))}"

    parts = [lead]
    if direction:
        parts.append(f", {_compound_clause_lower(strip_end_punct(direction))}")

    # Rule 6: Standard Primary + Feel Secondary
    if sec_lc in FEEL_MOVEMENTS:
        if speed and amplitude:
            parts.append(f"{',' if direction else ''} at {speed} speed with {amplitude} amplitude")
        elif speed:
            parts.append(f"{',' if direction else ''} at {speed} speed")
        elif amplitude:
            parts.append(f"{',' if direction else ''} with {amplitude} amplitude")
        if sec_dir:
            parts.append(f", with {_compound_clause_lower(strip_end_punct(sec_dir))}")
        else:
            parts.append(f", {CAMERA_PARTICIPLE_MAP[sec_lc]}")
        if subject and subject.lower() not in direction.lower() and subject.lower() not in sec_dir.lower():
            parts.append(f", following {strip_end_punct(subject)}")
        return "".join(parts) + "."

    # Rule 5: Standard Primary + Standard/Roll Secondary
    sec_phrase = CAMERA_PARTICIPLE_MAP.get(sec_lc) or f"while adding {_compound_clause_lower(strip_end_punct(sec_move))}"
    parts.append(f", {sec_phrase}" if direction else f" {sec_phrase}")
    if sec_dir:
        parts.append(f", {_compound_clause_lower(strip_end_punct(sec_dir))}")
    mod_sep = ", " if sec_dir else " "
    if speed and amplitude:
        parts.append(f"{mod_sep}at {speed} speed with {amplitude} amplitude")
    elif speed:
        parts.append(f"{mod_sep}at {speed} speed")
    elif amplitude:
        parts.append(f"{mod_sep}with {amplitude} amplitude")
    if subject and subject.lower() not in direction.lower() and subject.lower() not in sec_dir.lower():
        parts.append(f", following {strip_end_punct(subject)}")
    return "".join(parts) + "."


def _compile_shot(shot: dict, index: int, *, advanced: bool, is_full_ref: bool, clip_style: str, carry_ms: int) -> str:
    num = index + 1
    parts = []
    if num == 1:
        parts.append("[Shot 1]")
    else:
        clock = format_clock_ms(int(shot.get("start_ms", 0)) + int(carry_ms))
        trans = clean_line(shot.get("transition") or "").lower()
        if trans == "cut":
            parts.append(f"[Shot {num}] At {clock}, the camera cuts to a new shot.")
        elif trans == "continue":
            parts.append(f"[Shot {num}] At {clock}, the view continues without a cut.")
        else:
            parts.append(f"[Shot {num}] At {clock},")

    # 1. Shot style (Shot 1 inherits clip_style in base mode if shot.style empty)
    shot_style = clean_line(shot.get("style") or "")
    if not shot_style and num == 1 and not is_full_ref and clip_style:
        shot_style = clip_style
    if shot_style:
        parts.append(sentence(shot_style))

    # 2. Composition
    comp = shot.get("composition") or {}
    shot_size = clean_line(comp.get("shot_size") or "")
    framing = clean_line(comp.get("framing") or "")
    if shot_size and framing:
        if framing.lower().startswith(shot_size.lower()):
            parts.append(sentence(framing))
        else:
            parts.append(f"{strip_end_punct(shot_size)}, {clause_lower(strip_end_punct(framing))}.")
    elif shot_size:
        parts.append(sentence(shot_size))
    elif framing:
        parts.append(sentence(framing))

    # 3. Subject state
    state = shot.get("subject_state") or {}
    state_order = ("summary", "posture", "gaze", "expression", "hands", "breathing") if advanced else ("summary",)
    for key in state_order:
        val = sentence(state.get(key) or "")
        if val:
            parts.append(val)

    # 4. Action chain
    act = shot.get("action_chain") or {}
    if advanced:
        for key in ("initial_state", "trigger", "primary_action"):
            val = sentence(act.get(key) or "")
            if val:
                parts.append(val)
        for extra in act.get("additional_actions") or ():
            val = sentence(extra)
            if val:
                parts.append(val)
        for key in ("displacement", "contact_or_reaction", "final_state"):
            val = sentence(act.get(key) or "")
            if val:
                parts.append(val)
    else:
        val = sentence(act.get("primary_action") or "")
        if val:
            parts.append(val)
        for extra in act.get("additional_actions") or ():
            val = sentence(extra)
            if val:
                parts.append(val)

    # 5. Camera chain (always compiled in full)
    cam = shot.get("camera_chain") or {}
    pos = sentence(cam.get("position") or "")
    if pos:
        parts.append(pos)
    move_line = _compile_camera_movement(cam)
    if move_line:
        parts.append(move_line)
    focus = sentence(cam.get("focus") or "")
    if focus:
        parts.append(focus)
    dof = sentence(cam.get("depth_of_field") or "")
    if dof:
        parts.append(dof)

    # 6. Environment & physical feedback (advanced only)
    if advanced:
        env = shot.get("environment_feedback") or {}
        phys = sentence(env.get("physical_response") or "")
        if phys:
            parts.append(phys)
        for eff in env.get("effects") or ():
            clauses = [strip_end_punct(eff.get(k) or "") for k in ("trigger", "effect", "motion", "response")]
            clauses = [c for c in clauses if c]
            if clauses:
                joined = clauses[0]
                if len(clauses) > 1:
                    joined += ", " + ", ".join(clause_lower(c) for c in clauses[1:])
                parts.append(joined + ".")

    # 7. Lighting
    light = shot.get("lighting") or {}
    light_order = ("lighting", "light_direction", "colour_contrast", "reflections", "atmosphere", "materials") if advanced else ("lighting",)
    for key in light_order:
        val = sentence(light.get(key) or "")
        if val:
            parts.append(val)

    # 8. Continuity (advanced only)
    if advanced:
        cont = shot.get("continuity") or {}
        for key in ("continuity", "recovery"):
            val = sentence(cont.get(key) or "")
            if val:
                parts.append(val)

    # 9. Dialogue (verbatim H3 format, no Dialogue: cue prefix)
    for dlg in shot.get("dialogue") or ():
        line = _format_dialogue_line(dlg)
        if line:
            parts.append(line)

    # 10. Diegetic sound (no Scene sound: cue prefix)
    sound = sentence(shot.get("scene_sound") or "")
    if sound:
        parts.append(sound)

    return " ".join(parts).strip()


def compile_prompt_spec(spec: dict, *, carry_ms: int = 0) -> str:
    norm = normalize_prompt_spec(spec)
    advanced = bool(norm["advanced"])

    def_lines = []
    for item in norm["subject_definitions"]:
        desc = clean_line(item.get("description") or "")
        target = clean_line(item.get("target") or "")
        if not (target and desc):
            continue
        desc = re.sub(r"^is\s+", "", desc, flags=re.I).strip()
        src_parts = []
        for src in item.get("sources") or ():
            slot = _normalize_slot(src.get("slot") or "")
            role = _normalize_role(src.get("role") or "")
            if not slot:
                continue
            src_parts.append(f"; {role} reference: @{slot}" if role else f"; reference: @{slot}")
        def_lines.append(f"{target} is {desc}{''.join(src_parts)}")

    tasks = [clean_line(t) for t in norm["task_types"] if clean_line(t)]
    summary_body = clean_line(norm["summary"])
    summary_line = ""
    if tasks or summary_body:
        prefix = f"[{' + '.join(tasks)}] " if tasks else ""
        summary_line = f"{prefix}{summary_body}".strip()

    ret_lines = []
    for item in norm["retention_analysis"]:
        target = clean_line(item.get("target") or "")
        rel = clean_line(item.get("relationship") or "")
        if not (target and rel):
            continue
        shot_nums = sorted({int(n) for n in (item.get("shots") or ()) if type(n) is int and n >= 1})
        scope = clean_line(item.get("scope") or "")
        detail = clean_line(item.get("detail") or "")
        shots_str = ", ".join(f"[Shot {n}]" for n in shot_nums)
        if shots_str:
            where = f"{'appears in ' if target.startswith('<Subject ') else ''}{shots_str}{' ' + scope if scope else ''}".strip()
        else:
            where = scope
        where_part = f" ({where})" if where else ""
        detail_part = f" - {detail}" if detail else ""
        ret_lines.append(f"{target}{where_part}: {rel}{detail_part}")

    mode = norm["mode"]
    if mode == "full_ref":
        is_full_ref = True
    elif mode == "base":
        is_full_ref = False
    else:
        # alignment alone NEVER forces full_ref
        is_full_ref = bool(def_lines or summary_line or ret_lines)

    visual_key = "detailed_description" if is_full_ref else "integrated_multimodal_description"
    clip_style = clean_line(norm["style"])

    shot_lines = [
        _compile_shot(s, i, advanced=advanced, is_full_ref=is_full_ref, clip_style=clip_style, carry_ms=carry_ms)
        for i, s in enumerate(norm["shots"])
    ]
    visual_parts = []
    if is_full_ref and clip_style:
        visual_parts.append(sentence(clip_style))
    visual_parts.extend(shot_lines)

    sections = []
    if norm["alignment"]:
        sections.append("\n".join(norm["alignment"]))
    if def_lines:
        sections.append("subject_definitions:\n" + "\n".join(def_lines))
    if is_full_ref and summary_line:
        sections.append("summary:\n" + summary_line)
    if ret_lines:
        sections.append("retention_analysis:\n" + "\n".join(ret_lines))
    sections.append(f"{visual_key}:\n" + "\n".join(visual_parts))
    sections.append("overall_soundscape:\n" + (clean_line(norm["overall_soundscape"]) or "N/A"))
    sections.append("non_diegetic_music:\n" + (clean_line(norm["non_diegetic_music"]) or "N/A"))
    return "\n\n".join(sections)


def _fx_negated(text: str, start: int) -> bool:
    breaks = list(_FX_CLAUSE_BREAK.finditer(text, 0, start))
    boundary = breaks[-1].end() if breaks else 0
    prefix = re.sub(r"\s+", " ", text[boundary:start])
    matches = list(_FX_NEGATION.finditer(prefix))
    if not matches:
        return False
    neg = matches[-1]
    between = prefix[neg.end():].strip()
    if _FX_CONTRAST.search(between):
        return False
    if "," not in between:
        return len(re.findall(r"[\w-]+", between)) <= 6
    if _FX_FINITE_VERB.search(between):
        return False
    items = [part.strip() for part in re.split(r",|\band\b|\bor\b", between, flags=re.I) if part.strip()]
    if not items:
        return False
    if neg.group(0).strip().lower() == "no" and _FX_NONVISUAL_NO.match(items[0]):
        return False
    return all(len(re.findall(r"[\w-]+", item)) <= 6 for item in items)


def _fx_hits(text: str) -> dict[str, str]:
    found = {}
    for token, pattern in _SCREEN_FX_PATTERNS:
        for match in pattern.finditer(text):
            if _fx_negated(text, match.start()):
                continue
            if token == "crackle":
                window = text[max(0, match.start() - 28):min(len(text), match.end() + 28)]
                if _DIEGETIC_CRACKLE.search(window):
                    continue
            found.setdefault(token, match.group(0))
            break
    return found


def _iter_leaf_strings(spec: dict):
    yield None, "style", spec.get("style") or ""
    yield None, "summary", spec.get("summary") or ""
    yield None, "overall_soundscape", spec.get("overall_soundscape") or ""
    yield None, "non_diegetic_music", spec.get("non_diegetic_music") or ""
    for i, shot in enumerate(spec.get("shots") or ()):
        shot_num = i + 1
        prefix = f"shots[{i}]"
        yield shot_num, f"{prefix}.style", shot.get("style") or ""
        yield shot_num, f"{prefix}.scene_sound", shot.get("scene_sound") or ""
        for grp in ("composition", "subject_state", "camera_chain", "lighting", "continuity"):
            obj = shot.get(grp) or {}
            for key, val in obj.items():
                if key in ("framing_id", "movement_id", "variant_id", "secondary_movement_id", "secondary_variant_id"):
                    continue
                yield shot_num, f"{prefix}.{grp}.{key}", val or ""
        act = shot.get("action_chain") or {}
        for key in ("initial_state", "trigger", "primary_action", "displacement", "contact_or_reaction", "final_state"):
            yield shot_num, f"{prefix}.action_chain.{key}", act.get(key) or ""
        for j, extra in enumerate(act.get("additional_actions") or ()):
            yield shot_num, f"{prefix}.action_chain.additional_actions[{j}]", extra or ""
        env = shot.get("environment_feedback") or {}
        yield shot_num, f"{prefix}.environment_feedback.physical_response", env.get("physical_response") or ""
        for j, eff in enumerate(env.get("effects") or ()):
            for key in ("trigger", "effect", "motion", "response"):
                yield shot_num, f"{prefix}.environment_feedback.effects[{j}].{key}", eff.get(key) or ""
        for j, dlg in enumerate(shot.get("dialogue") or ()):
            yield shot_num, f"{prefix}.dialogue[{j}].identity", dlg.get("identity") or ""
            yield shot_num, f"{prefix}.dialogue[{j}].delivery", dlg.get("delivery") or ""
            yield shot_num, f"{prefix}.dialogue[{j}].text", dlg.get("text") or ""


def _iter_non_camera_strings(spec: dict):
    yield None, "style", spec.get("style") or ""
    for i, item in enumerate(spec.get("subject_definitions") or ()):
        yield None, f"subject_definitions[{i}].description", item.get("description") or ""
    for i, item in enumerate(spec.get("retention_analysis") or ()):
        yield None, f"retention_analysis[{i}].detail", item.get("detail") or ""
    yield None, "overall_soundscape", spec.get("overall_soundscape") or ""
    yield None, "non_diegetic_music", spec.get("non_diegetic_music") or ""
    for i, shot in enumerate(spec.get("shots") or ()):
        shot_num = i + 1
        prefix = f"shots[{i}]"
        yield shot_num, f"{prefix}.style", shot.get("style") or ""
        state = shot.get("subject_state") or {}
        for key in ("summary", "gaze", "expression", "breathing", "posture", "hands"):
            yield shot_num, f"{prefix}.subject_state.{key}", state.get(key) or ""
        act = shot.get("action_chain") or {}
        for key in ("initial_state", "trigger", "primary_action"):
            yield shot_num, f"{prefix}.action_chain.{key}", act.get(key) or ""
        for j, extra in enumerate(act.get("additional_actions") or ()):
            yield shot_num, f"{prefix}.action_chain.additional_actions[{j}]", extra or ""
        for key in ("displacement", "contact_or_reaction", "final_state"):
            yield shot_num, f"{prefix}.action_chain.{key}", act.get(key) or ""
        env = shot.get("environment_feedback") or {}
        yield shot_num, f"{prefix}.environment_feedback.physical_response", env.get("physical_response") or ""
        for j, eff in enumerate(env.get("effects") or ()):
            for key in ("trigger", "effect", "motion", "response"):
                yield shot_num, f"{prefix}.environment_feedback.effects[{j}].{key}", eff.get(key) or ""
        light = shot.get("lighting") or {}
        for key in ("lighting", "light_direction", "colour_contrast", "reflections", "atmosphere", "materials"):
            yield shot_num, f"{prefix}.lighting.{key}", light.get(key) or ""
        cont = shot.get("continuity") or {}
        for key in ("continuity", "recovery"):
            yield shot_num, f"{prefix}.continuity.{key}", cont.get(key) or ""
        yield shot_num, f"{prefix}.scene_sound", shot.get("scene_sound") or ""


_TOP_LEVEL_PATH_LABELS = {
    "style": "Clip style",
    "summary": "Summary",
    "overall_soundscape": "Soundscape",
    "non_diegetic_music": "Background music",
}

_SHOT_PATH_LABELS = {
    "style": "Style",
    "scene_sound": "Scene sound",
    "composition.shot_size": "Shot size",
    "composition.framing": "Composition",
    "camera_chain.position": "Camera position",
    "camera_chain.movement": "Camera movement",
    "camera_chain.direction": "Camera direction",
    "camera_chain.secondary_movement": "Secondary movement",
    "camera_chain.secondary_direction": "Secondary direction",
    "camera_chain.speed": "Camera speed",
    "camera_chain.amplitude": "Camera amplitude",
    "camera_chain.subject_followed": "Camera subject",
    "camera_chain.focus": "Focus",
    "camera_chain.depth_of_field": "Depth of field",
    "subject_state.summary": "Subject / Scene",
    "subject_state.gaze": "Gaze",
    "subject_state.expression": "Expression",
    "subject_state.breathing": "Breathing",
    "subject_state.posture": "Posture",
    "subject_state.hands": "Hands",
    "action_chain.initial_state": "Initial state",
    "action_chain.trigger": "Trigger",
    "action_chain.primary_action": "Main Action",
    "action_chain.displacement": "Displacement / momentum",
    "action_chain.contact_or_reaction": "Contact or reaction",
    "action_chain.final_state": "Final state",
    "environment_feedback.physical_response": "Physical response",
    "lighting.lighting": "Lighting",
    "lighting.light_direction": "Light direction",
    "lighting.colour_contrast": "Colour and contrast",
    "lighting.reflections": "Reflections",
    "lighting.atmosphere": "Atmosphere",
    "lighting.materials": "Materials",
    "continuity.continuity": "Continuity",
    "continuity.recovery": "Recovery",
}

_SUB_DESC_PATH_RE = re.compile(r"^subject_definitions\[(\d+)\]\.description$")
_RET_DETAIL_PATH_RE = re.compile(r"^retention_analysis\[(\d+)\]\.detail$")
_SHOT_PATH_RE = re.compile(r"^shots\[(\d+)\]\.(.+)$")
_EXTRA_ACT_PATH_RE = re.compile(r"^action_chain\.additional_actions\[(\d+)\]$")
_EFF_PATH_RE = re.compile(r"^environment_feedback\.effects\[(\d+)\]\.(trigger|effect|motion|response)$")
_DLG_PATH_RE = re.compile(r"^dialogue\[(\d+)\]\.(identity|delivery|text)$")


def format_prompt_spec_path(path: str, spec: dict | None = None) -> str:
    if not path or not isinstance(path, str):
        return "Prompt"
    if path in _TOP_LEVEL_PATH_LABELS:
        return _TOP_LEVEL_PATH_LABELS[path]

    sub_match = _SUB_DESC_PATH_RE.match(path)
    if sub_match:
        idx = int(sub_match.group(1))
        defs = (spec or {}).get("subject_definitions") or ()
        target = defs[idx].get("target") if idx < len(defs) and isinstance(defs[idx], dict) else ""
        return f"Subjects & references · {target} description" if target else f"Subjects & references · Subject {idx + 1} description"

    ret_match = _RET_DETAIL_PATH_RE.match(path)
    if ret_match:
        idx = int(ret_match.group(1))
        items = (spec or {}).get("retention_analysis") or ()
        target = items[idx].get("target") if idx < len(items) and isinstance(items[idx], dict) else ""
        return f"Reference retention · {target} details" if target else f"Reference retention · Entry {idx + 1} details"

    shot_match = _SHOT_PATH_RE.match(path)
    if shot_match:
        shot_num = int(shot_match.group(1)) + 1
        rest = shot_match.group(2)
        if rest in _SHOT_PATH_LABELS:
            return f"Shot {shot_num} · {_SHOT_PATH_LABELS[rest]}"
        extra_act = _EXTRA_ACT_PATH_RE.match(rest)
        if extra_act:
            return f"Shot {shot_num} · Action {int(extra_act.group(1)) + 2}"
        eff_match = _EFF_PATH_RE.match(rest)
        if eff_match:
            eff_num = int(eff_match.group(1)) + 1
            sub = eff_match.group(2)
            suffix = f"Effect {eff_num}" if sub == "effect" else f"Effect {eff_num} {sub}"
            return f"Shot {shot_num} · {suffix}"
        dlg_match = _DLG_PATH_RE.match(rest)
        if dlg_match:
            dlg_num = int(dlg_match.group(1)) + 1
            sub = dlg_match.group(2)
            part = "speaker" if sub == "identity" else "words" if sub == "text" else "delivery"
            return f"Shot {shot_num} · Dialogue {dlg_num} {part}"
        return f"Shot {shot_num}"

    return path


def lint_prompt_spec(spec: dict, *, allowed_context: str = "", shared_prompt: str = "") -> list[dict]:
    norm = normalize_prompt_spec(spec)
    warnings = []

    # 1. Summary camera leak
    if norm["summary"] and _SUMMARY_CAMERA_RE.search(norm["summary"]):
        m = _SUMMARY_CAMERA_RE.search(norm["summary"])
        warnings.append({
            "code": "summary_camera_leak",
            "severity": "warning",
            "shot": None,
            "path": "summary",
            "message": f"Summary contains camera framing/movement phrasing ({m.group(0)!r}); keep summary camera-free so shot camera edits never contradict it.",
        })

    # Per-shot checks
    for i, shot in enumerate(norm["shots"]):
        shot_num = i + 1
        comp = shot["composition"]
        cam = shot["camera_chain"]

        # 2. Camera height clash
        low_framing = (comp["framing_id"] in LOW_FRAMING_IDS) or bool(_LOW_FRAMING_RE.search(comp["framing"]))
        high_framing = (comp["framing_id"] in HIGH_FRAMING_IDS) or bool(_HIGH_FRAMING_RE.search(comp["framing"]))
        high_pos = bool(_HIGH_POSITION_RE.search(cam["position"]))
        low_pos = bool(_LOW_POSITION_RE.search(cam["position"]))
        if low_framing and high_pos:
            warnings.append({
                "code": "camera_height_clash",
                "severity": "warning",
                "shot": shot_num,
                "path": f"shots[{i}].camera_chain.position",
                "message": f"Shot {shot_num} framing implies a low angle ({comp['framing'] or comp['framing_id']!r}), but Camera position specifies an elevated/aerial placement ({cam['position']!r}).",
            })
        elif high_framing and low_pos:
            warnings.append({
                "code": "camera_height_clash",
                "severity": "warning",
                "shot": shot_num,
                "path": f"shots[{i}].camera_chain.position",
                "message": f"Shot {shot_num} framing implies a high/overhead angle ({comp['framing'] or comp['framing_id']!r}), but Camera position specifies a low/ground placement ({cam['position']!r}).",
            })

        # 3. DoF vs Focus clash
        dof = cam["depth_of_field"]
        focus = cam["focus"]
        if (_DEEP_DOF_RE.search(dof) and _SHALLOW_FOCUS_RE.search(focus)) or (_SHALLOW_DOF_RE.search(dof) and _DEEP_FOCUS_RE.search(focus)):
            warnings.append({
                "code": "dof_focus_clash",
                "severity": "warning",
                "shot": shot_num,
                "path": f"shots[{i}].camera_chain.depth_of_field",
                "message": f"Shot {shot_num} Depth of field ({dof!r}) conflicts with Focus ({focus!r}).",
            })

        # 4. Static camera motion clash & 2-axis camera compatibility clash
        primary_is_static = cam["movement"].lower() in STATIC_MOVEMENTS
        sec_is_static = cam["secondary_movement"].lower() in STATIC_MOVEMENTS
        has_primary = bool(cam["movement_id"] or cam["movement"])
        has_secondary = bool(cam["secondary_movement_id"] or cam["secondary_movement"])
        if primary_is_static and (
            cam["direction"] or cam["speed"] or cam["amplitude"]
            or cam["secondary_movement"] or cam["secondary_movement_id"] or cam["secondary_direction"]
        ):
            warnings.append({
                "code": "static_camera_motion_clash",
                "severity": "warning",
                "shot": shot_num,
                "path": f"shots[{i}].camera_chain.movement",
                "message": f"Shot {shot_num} uses static camera ('{cam['movement']}') while motion direction/speed/amplitude is also set.",
            })
        elif sec_is_static and has_primary and not primary_is_static:
            warnings.append({
                "code": "static_camera_motion_clash",
                "severity": "warning",
                "shot": shot_num,
                "path": f"shots[{i}].camera_chain.movement",
                "message": f"Shot {shot_num} pairs moving camera ('{cam['movement'] or cam['movement_id']}') with static secondary movement ('{cam['secondary_movement']}').",
            })

        if has_primary and has_secondary and not primary_is_static:
            pri_key = cam["movement_id"] or cam["movement"]
            sec_key = cam["secondary_movement_id"] or cam["secondary_movement"]
            ok, reason = can_combine_movements(pri_key, sec_key)
            if not ok:
                sec_lbl = cam["secondary_movement"] or cam["secondary_movement_id"]
                pri_lbl = cam["movement"] or cam["movement_id"]
                warnings.append({
                    "code": "camera_axis_clash",
                    "severity": "warning",
                    "shot": shot_num,
                    "path": f"shots[{i}].camera_chain.secondary_movement",
                    "message": f"Shot {shot_num} secondary camera movement ('{sec_lbl}') conflicts with primary movement ('{pri_lbl}'): {reason}.",
                })

    # 5. Unsolicited screen-FX (CFG=1)
    allowed_fx = set(_fx_hits(allowed_context or ""))
    seen_fx = set()
    for shot_num, path, text in _iter_leaf_strings(norm):
        if not text:
            continue
        for token, matched in _fx_hits(text).items():
            if token in allowed_fx or (path, token) in seen_fx:
                continue
            seen_fx.add((path, token))
            label = format_prompt_spec_path(path, norm)
            warnings.append({
                "code": "unsolicited_screen_fx",
                "severity": "warning",
                "shot": shot_num,
                "path": path,
                "token": token,
                "match": matched,
                "message": f"{label} — Avoid '{matched}' here so the render stays clean without unintended vignette, grain, or overlays.",
            })

    # 6. Unbound <Subject N> references
    defined_subjects = {
        d["target"]
        for d in norm["subject_definitions"]
        if isinstance(d.get("target"), str) and d["target"].startswith("<Subject ")
    }
    defined_subjects.update(_SUBJECT_TAG_RE.findall(shared_prompt or ""))
    seen_unbound = set()
    for shot_num, path, text in _iter_leaf_strings(norm):
        if not text:
            continue
        for tag in _SUBJECT_TAG_RE.findall(text):
            if tag not in defined_subjects and (path, tag) not in seen_unbound:
                seen_unbound.add((path, tag))
                label = format_prompt_spec_path(path, norm)
                warnings.append({
                    "code": "unbound_subject_ref",
                    "severity": "warning",
                    "shot": shot_num,
                    "path": path,
                    "subject": tag,
                    "message": f"{label} — {tag} is not defined yet. Add it in Subjects & references or the shared timeline prompt.",
                })

    # 7. Non-camera field camera leak (at most 1 warning per path; skips summary, composition, camera_chain, dialogue)
    seen_camera_leak = set()
    for shot_num, path, text in _iter_non_camera_strings(norm):
        if not text or path in seen_camera_leak:
            continue
        m = _NON_CAMERA_FIELD_CAMERA_RE.search(text)
        if not m:
            continue
        seen_camera_leak.add(path)
        matched = m.group(0)
        label = format_prompt_spec_path(path, norm)
        warnings.append({
            "code": "non_camera_field_camera_leak",
            "severity": "warning",
            "shot": shot_num,
            "path": path,
            "match": matched,
            "message": f"{label} — Move camera or lens wording ('{matched}') to Camera so camera edits stay consistent.",
        })

    return warnings


def _coerce_enum_cue(val: str, enum_vals: tuple[str, ...], aliases: dict[str, str], label: str, notes: list[str]) -> str:
    clean = clean_line(val).lower()
    if not clean:
        return ""
    if clean in enum_vals:
        return clean
    for k, target in aliases.items():
        if k in clean:
            return target
    notes.append(f"Ignored non-canonical {label} value {val!r} during conversion.")
    return ""


def _parse_dialogue_string(text: str) -> dict | None:
    raw = clean_line(text)
    if not raw:
        return None
    m = _SPEECH_RE.search(raw)
    if not m:
        return None
    identity = clean_line(m.group(1) or "")
    speakers = [s.strip().upper() for s in m.group(2).split(",") if s.strip()]
    delivery = clean_line(m.group(3) or "").rstrip(".")
    verb = m.group(4).lower()
    language = clean_line(m.group(5) or "English") or "English"
    words = m.group(6).strip()
    from_prev = words.startswith("<scenetrans>")
    if from_prev:
        words = words[len("<scenetrans>"):].lstrip()
    to_next = words.endswith("<scenetrans>")
    if to_next:
        words = words[:-len("<scenetrans>")].rstrip()
    cutoff = (not to_next) and words.endswith("<cutoff>")
    if cutoff:
        words = words[:-len("<cutoff>")].rstrip()
    return {
        "speakers": speakers or ["S1"],
        "identity": identity,
        "language": language,
        "text": words,
        "delivery": delivery,
        "voiceover": "voiceover" in verb,
        "singing": verb == "sings",
        "from_previous": from_prev,
        "to_next": to_next,
        "cutoff": cutoff,
    }


def _split_raw_sections(source: str):
    dialogue_spans = [m.span() for m in _DIALOGUE_TAG_RE.finditer(source)]
    headers = []
    for m in _HEADER_RE.finditer(source):
        if any(a <= m.start() < b for a, b in dialogue_spans):
            continue
        headers.append((m.start(), m.end(), m.group(1)))
    if not any(name in _SECTION_NAMES for _, _, name in headers):
        return None
    counts = {}
    for _, _, name in headers:
        counts[name] = counts.get(name, 0) + 1
    out = []
    if source[:headers[0][0]].strip():
        out.append(("alignment", source[:headers[0][0]].strip()))
    for i, (start, end, name) in enumerate(headers):
        next_start = headers[i + 1][0] if i + 1 < len(headers) else len(source)
        key = name if (name in _SECTION_NAMES and counts[name] == 1) else "existing"
        body = source[end:next_start].strip() if key != "existing" else source[start:next_start].strip()
        out.append((key, body))
    return out


def _parse_shot_block(body: str, shot_num: int, *, carry_ms: int, notes: list[str], dropped_narratives: list[dict], unparsed_prose_shots: list[int]) -> dict:
    shot = _empty_shot(shot_num)
    rest = body.strip()
    if shot_num > 1:
        cm = _CLOCK_RE.match(rest)
        if cm:
            native_ms = (int(cm.group(1)) * 60 + int(cm.group(2))) * 1000 + int(cm.group(3))
            shot["start_ms"] = max(0, native_ms - int(carry_ms))
            rest = rest[cm.end():].lstrip()
        if _CUT_TRANS_RE.match(rest):
            shot["transition"] = "cut"
            rest = _CUT_TRANS_RE.sub("", rest, count=1).lstrip()
        elif _CONT_TRANS_RE.match(rest):
            shot["transition"] = "continue"
            rest = _CONT_TRANS_RE.sub("", rest, count=1).lstrip()
    else:
        rest = _CLOCK_RE.sub("", rest, count=1).lstrip()

    # Locate all recognized cue starts outside <d>...</d>
    dialogue_spans = [m.span() for m in _DIALOGUE_TAG_RE.finditer(rest)]
    cue_hits = []
    for key, pat in _CUE_PATTERNS:
        for m in pat.finditer(rest):
            if any(a <= m.start() < b for a, b in dialogue_spans):
                continue
            idx_str = m.group(1) if m.lastindex else None
            cue_hits.append((m.start(), m.end(), key, int(idx_str) if idx_str else None))
    cue_hits.sort(key=lambda item: item[0])

    leading_narrative = rest[:cue_hits[0][0]].strip() if cue_hits else rest.strip()
    # Extract inline speech lines from leading_narrative
    if leading_narrative:
        cleaned_chunks = []
        cursor = 0
        for sm in _SPEECH_RE.finditer(leading_narrative):
            # Look back to include any leading identity on the same line/sentence
            parsed_dlg = _parse_dialogue_string(sm.group(0))
            if parsed_dlg:
                shot["dialogue"].append(parsed_dlg)
                end_pos = sm.end()
                tail = leading_narrative[end_pos:]
                vm = _VOICEOVER_TAIL_RE.match(tail)
                if vm:
                    end_pos += vm.end()
                    tail = leading_narrative[end_pos:]
                for atail in _AUDIO_TAILS:
                    if tail.startswith(atail):
                        end_pos += len(atail)
                        break
                before = leading_narrative[cursor:sm.start()].strip()
                if before:
                    cleaned_chunks.append(before)
                cursor = end_pos
        after = leading_narrative[cursor:].strip()
        if after:
            cleaned_chunks.append(after)
        leading_narrative = " ".join(cleaned_chunks).strip()

    actions_list = []
    effects_by_num = {}
    contact_val = ""
    reaction_val = ""
    has_structured_visual_cue = False

    for ci, (cstart, cend, key, num) in enumerate(cue_hits):
        next_start = cue_hits[ci + 1][0] if ci + 1 < len(cue_hits) else len(rest)
        val = clean_line(rest[cend:next_start])
        if not val:
            continue
        if key == "style":
            shot["style"] = val
        elif key == "composition":
            shot["composition"]["framing"] = val
            has_structured_visual_cue = True
        elif key == "shot_size":
            shot["composition"]["shot_size"] = val
            has_structured_visual_cue = True
        elif key == "initial_state":
            shot["action_chain"]["initial_state"] = val
            has_structured_visual_cue = True
        elif key == "trigger":
            shot["action_chain"]["trigger"] = val
            has_structured_visual_cue = True
        elif key == "action":
            actions_list.append((num if num is not None else len(actions_list) + 1, val))
            has_structured_visual_cue = True
        elif key == "contact":
            contact_val = val
            has_structured_visual_cue = True
        elif key == "reaction":
            reaction_val = val
            has_structured_visual_cue = True
        elif key == "end_state":
            shot["action_chain"]["final_state"] = val
            has_structured_visual_cue = True
        elif key == "camera_position":
            shot["camera_chain"]["position"] = val
            has_structured_visual_cue = True
        elif key == "camera_movement":
            shot["camera_chain"]["movement"] = val
            has_structured_visual_cue = True
        elif key == "camera_direction":
            shot["camera_chain"]["direction"] = val
            has_structured_visual_cue = True
        elif key == "camera_speed":
            shot["camera_chain"]["speed"] = _coerce_enum_cue(
                val, SPEED_ENUM, {"slow": "slow", "fast": "fast", "rapid": "fast", "normal": "normal", "medium": "normal", "moderate": "normal"},
                "camera_speed", notes,
            )
            has_structured_visual_cue = True
        elif key == "camera_amplitude":
            shot["camera_chain"]["amplitude"] = _coerce_enum_cue(
                val, AMPLITUDE_ENUM, {"small": "small", "subtle": "small", "large": "large", "wide": "large", "normal": "normal", "medium": "normal", "moderate": "normal"},
                "camera_amplitude", notes,
            )
            has_structured_visual_cue = True
        elif key == "camera_subject":
            shot["camera_chain"]["subject_followed"] = val
            has_structured_visual_cue = True
        elif key == "focus":
            shot["camera_chain"]["focus"] = val
            has_structured_visual_cue = True
        elif key == "depth_of_field":
            shot["camera_chain"]["depth_of_field"] = val
            has_structured_visual_cue = True
        elif key in ("effect_trigger", "effect", "effect_motion", "effect_response"):
            eff = effects_by_num.setdefault(num or 1, {"trigger": "", "effect": "", "motion": "", "response": ""})
            sub_k = {"effect_trigger": "trigger", "effect": "effect", "effect_motion": "motion", "effect_response": "response"}[key]
            eff[sub_k] = val
            has_structured_visual_cue = True
        elif key == "physical_response":
            shot["environment_feedback"]["physical_response"] = val
            has_structured_visual_cue = True
        elif key in ("lighting", "light_direction", "colour_contrast", "reflections", "atmosphere", "materials"):
            shot["lighting"][key] = val
            has_structured_visual_cue = True
        elif key in ("gaze", "expression", "breathing", "posture", "hands"):
            shot["subject_state"][key] = val
            has_structured_visual_cue = True
        elif key in ("continuity", "recovery"):
            shot["continuity"][key] = val
            has_structured_visual_cue = True
        elif key == "dialogue":
            parsed_dlg = _parse_dialogue_string(val)
            if parsed_dlg:
                shot["dialogue"].append(parsed_dlg)
        elif key == "scene_sound":
            shot["scene_sound"] = val

    if actions_list:
        actions_list.sort(key=lambda pair: pair[0])
        shot["action_chain"]["primary_action"] = actions_list[0][1]
        shot["action_chain"]["additional_actions"] = [a for _, a in actions_list[1:]]
    if contact_val and reaction_val:
        shot["action_chain"]["contact_or_reaction"] = f"{strip_end_punct(contact_val)}. {reaction_val}"
    elif contact_val or reaction_val:
        shot["action_chain"]["contact_or_reaction"] = contact_val or reaction_val
    if effects_by_num:
        shot["environment_feedback"]["effects"] = [effects_by_num[k] for k in sorted(effects_by_num)]

    if leading_narrative:
        if not has_structured_visual_cue:
            shot["action_chain"]["primary_action"] = leading_narrative
            unparsed_prose_shots.append(shot_num)
        elif not shot["action_chain"]["primary_action"] and not shot["subject_state"]["summary"]:
            shot["action_chain"]["primary_action"] = leading_narrative
        else:
            dropped_narratives.append({"shot": shot_num, "text": leading_narrative})
            notes.append(f"Dropped overlapping legacy Shot {shot_num} narrative prose in favor of structured cues.")
    return shot


def _has_advanced_fields(spec: dict) -> bool:
    for shot in spec["shots"]:
        act = shot["action_chain"]
        if any(act[k] for k in ("initial_state", "trigger", "displacement", "contact_or_reaction", "final_state")):
            return True
        st = shot["subject_state"]
        if any(st[k] for k in ("gaze", "expression", "breathing", "posture", "hands")):
            return True
        env = shot["environment_feedback"]
        if env["physical_response"] or env["effects"]:
            return True
        lt = shot["lighting"]
        if any(lt[k] for k in ("light_direction", "colour_contrast", "reflections", "atmosphere", "materials")):
            return True
        ct = shot["continuity"]
        if any(ct[k] for k in ("continuity", "recovery")):
            return True
    return False


def raw_to_prompt_spec(raw_text: str, *, advanced: bool | None = None, tags=(), carry_ms: int = 0) -> dict:
    source = raw_text if isinstance(raw_text, str) else ""
    spec = create_empty_prompt_spec(advanced=False)
    notes = []
    dropped_narratives = []
    unparsed_prose_shots = []

    parsed_sections = _split_raw_sections(source)
    visual_key_seen = None
    if parsed_sections is None:
        trimmed = source.strip()
        if trimmed:
            dialogue_spans = [m.span() for m in _DIALOGUE_TAG_RE.finditer(trimmed)]
            markers = [m for m in _SHOT_RE.finditer(trimmed) if not any(a <= m.start() < b for a, b in dialogue_spans)]
            if markers:
                shots = []
                if trimmed[:markers[0].start()].strip():
                    spec["style"] = clean_line(trimmed[:markers[0].start()])
                for i, m in enumerate(markers):
                    end = markers[i + 1].start() if i + 1 < len(markers) else len(trimmed)
                    shots.append(_parse_shot_block(
                        trimmed[m.end():end], i + 1,
                        carry_ms=carry_ms, notes=notes,
                        dropped_narratives=dropped_narratives,
                        unparsed_prose_shots=unparsed_prose_shots,
                    ))
                spec["shots"] = shots
            else:
                spec["shots"] = [_parse_shot_block(
                    trimmed, 1, carry_ms=carry_ms, notes=notes,
                    dropped_narratives=dropped_narratives,
                    unparsed_prose_shots=unparsed_prose_shots,
                )]
    else:
        for key, body in parsed_sections:
            if key == "alignment":
                spec["alignment"] = [clean_line(line) for line in body.splitlines() if clean_line(line)]
            elif key == "subject_definitions":
                for line in body.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    m = _DEFINITION_RE.match(line)
                    if not m:
                        continue
                    target = m.group(1)
                    desc = m.group(2).strip()
                    sources = []
                    while True:
                        sm = _SOURCE_RE.search(desc)
                        if not sm:
                            break
                        sources.insert(0, {"slot": _normalize_slot(sm.group(2)), "role": _normalize_role(sm.group(1) or "")})
                        desc = desc[:sm.start()].rstrip()
                    spec["subject_definitions"].append({"target": target, "description": clean_line(desc), "sources": sources})
            elif key == "summary":
                pm = re.match(r"\[([^\]]*)\]\s*", body)
                if pm:
                    spec["task_types"] = [clean_line(t) for t in re.split(r"\s*\+\s*", pm.group(1)) if clean_line(t)]
                    spec["summary"] = clean_line(body[pm.end():])
                else:
                    spec["summary"] = clean_line(body)
            elif key == "retention_analysis":
                for line in body.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    rm = _RETENTION_RE.match(line)
                    if not rm:
                        continue
                    scope_raw = rm.group(2) or ""
                    shot_nums = sorted({int(n) for n in re.findall(r"\[Shot ([0-9]+)\]", scope_raw)})
                    scope = re.sub(r"\[Shot [0-9]+\](?:,\s*)?", "", re.sub(r"appears in\s*", "", scope_raw, count=1)).strip()
                    spec["retention_analysis"].append({
                        "target": rm.group(1),
                        "shots": shot_nums,
                        "scope": clean_line(scope),
                        "relationship": clean_line(rm.group(3)),
                        "detail": clean_line(rm.group(4) or ""),
                    })
            elif key in ("detailed_description", "integrated_multimodal_description"):
                visual_key_seen = key
                dialogue_spans = [m.span() for m in _DIALOGUE_TAG_RE.finditer(body)]
                markers = [m for m in _SHOT_RE.finditer(body) if not any(a <= m.start() < b for a, b in dialogue_spans)]
                if markers:
                    if body[:markers[0].start()].strip():
                        spec["style"] = clean_line(body[:markers[0].start()])
                    shots = []
                    for i, m in enumerate(markers):
                        end = markers[i + 1].start() if i + 1 < len(markers) else len(body)
                        shots.append(_parse_shot_block(
                            body[m.end():end], i + 1,
                            carry_ms=carry_ms, notes=notes,
                            dropped_narratives=dropped_narratives,
                            unparsed_prose_shots=unparsed_prose_shots,
                        ))
                    spec["shots"] = shots
                elif body.strip():
                    spec["shots"] = [_parse_shot_block(
                        body, 1, carry_ms=carry_ms, notes=notes,
                        dropped_narratives=dropped_narratives,
                        unparsed_prose_shots=unparsed_prose_shots,
                    )]
            elif key == "overall_soundscape":
                spec["overall_soundscape"] = _normalize_na(body)
            elif key == "non_diegetic_music":
                spec["non_diegetic_music"] = _normalize_na(body)

    has_ref_sections = bool(spec["subject_definitions"] or spec["summary"] or spec["task_types"] or spec["retention_analysis"])
    if visual_key_seen == "detailed_description" and not has_ref_sections:
        spec["mode"] = "full_ref"
    elif visual_key_seen == "integrated_multimodal_description" and has_ref_sections:
        spec["mode"] = "base"
    else:
        spec["mode"] = "auto"

    spec["advanced"] = _has_advanced_fields(spec) if advanced is None else bool(advanced)
    norm = normalize_prompt_spec(spec)
    compiled = compile_prompt_spec(norm)
    return {
        "prompt_spec": norm,
        "compiled_prompt": compiled,
        "warnings": lint_prompt_spec(norm),
        "notes": notes,
        "dropped_narratives": dropped_narratives,
        "unparsed_prose_shots": unparsed_prose_shots,
    }


def patch_prompt_spec(spec: dict, patch: dict) -> dict:
    if not isinstance(patch, dict):
        raise ValueError("prompt_spec_patch must be a JSON object")
    working = normalize_prompt_spec(spec)
    for key in (
        "advanced", "mode", "task_types", "subject_definitions", "summary",
        "retention_analysis", "alignment", "style", "overall_soundscape", "non_diegetic_music",
    ):
        if key in patch:
            working[key] = copy.deepcopy(patch[key])

    if "shots" in patch:
        if not isinstance(patch["shots"], list):
            raise ValueError("prompt_spec_patch.shots must be a list")
        by_num = {shot["number"]: shot for shot in working["shots"]}
        for sp in patch["shots"]:
            if not isinstance(sp, dict):
                raise ValueError("Each shot patch must be an object")
            num = sp.get("number")
            if type(num) is not int or num < 1:
                raise ValueError("Each shot patch requires a positive integer 'number'")
            target = by_num.get(num)
            if target is None:
                target = _empty_shot(num)
                working["shots"].append(target)
                by_num[num] = target
            for scalar in ("start_ms", "transition", "style", "scene_sound", "dialogue"):
                if scalar in sp:
                    target[scalar] = copy.deepcopy(sp[scalar])
            for nested in ("composition", "subject_state", "action_chain", "camera_chain", "environment_feedback", "lighting", "continuity"):
                if nested in sp:
                    if not isinstance(sp[nested], dict):
                        raise ValueError(f"Shot {num} {nested} patch must be an object")
                    for sub_k, sub_v in sp[nested].items():
                        target[nested][sub_k] = copy.deepcopy(sub_v)
        working["shots"].sort(key=lambda s: s["number"])

    return validate_prompt_spec(working)


def sync_timeline_prompts(timeline_dict: dict) -> dict:
    """Validate every box/layer `prompt_spec`, recompile `prompt` authoritatively, and sync `requires`."""
    if not isinstance(timeline_dict, dict):
        return timeline_dict
    any_structured = False
    for box in timeline_dict.get("boxes") or ():
        if not isinstance(box, dict):
            continue
        if box.get("prompt_spec") is not None:
            valid = validate_prompt_spec(box["prompt_spec"])
            box["prompt_spec"] = valid
            box["prompt"] = compile_prompt_spec(valid)
            any_structured = True
        for layer in box.get("layers") or ():
            if isinstance(layer, dict) and layer.get("prompt_spec") is not None:
                valid_l = validate_prompt_spec(layer["prompt_spec"])
                layer["prompt_spec"] = valid_l
                layer["prompt"] = compile_prompt_spec(valid_l)
                any_structured = True

    requires = list(timeline_dict.get("requires") or ())
    if any_structured:
        if FEATURE not in requires:
            requires.append(FEATURE)
        timeline_dict["requires"] = requires
    elif FEATURE in requires:
        requires = [r for r in requires if r != FEATURE]
        if requires:
            timeline_dict["requires"] = requires
        else:
            timeline_dict.pop("requires", None)
    return timeline_dict


def _obj_schema(properties: dict, *, required: list[str] | None = None, strict_llm: bool = False) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties.keys()) if strict_llm else list(required or ()),
        "additionalProperties": False,
    }


def prompt_spec_json_schema(*, advanced: bool = True, strict_llm: bool = False) -> dict:
    str_t = {"type": "string"}
    bool_t = {"type": "boolean"}
    int_nn = {"type": "integer", "minimum": 0}
    cat_id = {"type": "string", "maxLength": 64}
    source_s = _obj_schema({"slot": str_t, "role": str_t}, strict_llm=strict_llm)
    subject_s = _obj_schema(
        {"target": str_t, "description": str_t, "sources": {"type": "array", "items": source_s}},
        strict_llm=strict_llm,
    )
    retention_s = _obj_schema(
        {
            "target": str_t,
            "shots": {"type": "array", "items": {"type": "integer", "minimum": 1}},
            "scope": str_t,
            "relationship": str_t,
            "detail": str_t,
        },
        strict_llm=strict_llm,
    )
    dialogue_s = _obj_schema(
        {
            "speakers": {"type": "array", "items": str_t},
            "identity": str_t,
            "language": str_t,
            "text": str_t,
            "delivery": str_t,
            "voiceover": bool_t,
            "singing": bool_t,
            "from_previous": bool_t,
            "to_next": bool_t,
            "cutoff": bool_t,
        },
        strict_llm=strict_llm,
    )
    comp_s = _obj_schema({"framing_id": cat_id, "shot_size": str_t, "framing": str_t}, strict_llm=strict_llm)
    state_props = {"summary": str_t}
    if advanced or not strict_llm:
        state_props.update({"gaze": str_t, "expression": str_t, "breathing": str_t, "posture": str_t, "hands": str_t})
    state_s = _obj_schema(state_props, strict_llm=strict_llm)

    act_props = {"primary_action": str_t, "additional_actions": {"type": "array", "items": str_t}}
    if advanced or not strict_llm:
        act_props.update({
            "initial_state": str_t,
            "trigger": str_t,
            "displacement": str_t,
            "contact_or_reaction": str_t,
            "final_state": str_t,
        })
    act_s = _obj_schema(act_props, strict_llm=strict_llm)

    cam_s = _obj_schema(
        {
            "movement_id": cat_id,
            "variant_id": cat_id,
            "position": str_t,
            "movement": str_t,
            "direction": str_t,
            "speed": {"type": "string", "enum": list(SPEED_ENUM)},
            "amplitude": {"type": "string", "enum": list(AMPLITUDE_ENUM)},
            "subject_followed": str_t,
            "secondary_movement_id": cat_id,
            "secondary_variant_id": cat_id,
            "secondary_movement": str_t,
            "secondary_direction": str_t,
            "focus": str_t,
            "depth_of_field": str_t,
        },
        strict_llm=strict_llm,
    )

    effect_s = _obj_schema({"trigger": str_t, "effect": str_t, "motion": str_t, "response": str_t}, strict_llm=strict_llm)
    env_s = _obj_schema({"physical_response": str_t, "effects": {"type": "array", "items": effect_s}}, strict_llm=strict_llm)

    light_props = {"lighting": str_t}
    if advanced or not strict_llm:
        light_props.update({
            "light_direction": str_t,
            "colour_contrast": str_t,
            "reflections": str_t,
            "atmosphere": str_t,
            "materials": str_t,
        })
    light_s = _obj_schema(light_props, strict_llm=strict_llm)
    cont_s = _obj_schema({"continuity": str_t, "recovery": str_t}, strict_llm=strict_llm)

    shot_props = {
        "number": {"type": "integer", "minimum": 1},
        "start_ms": int_nn,
        "transition": {"type": "string", "enum": list(TRANSITION_ENUM)},
        "style": str_t,
        "composition": comp_s,
        "subject_state": state_s,
        "action_chain": act_s,
        "camera_chain": cam_s,
        "lighting": light_s,
        "dialogue": {"type": "array", "items": dialogue_s},
        "scene_sound": str_t,
    }
    if advanced or not strict_llm:
        shot_props["environment_feedback"] = env_s
        shot_props["continuity"] = cont_s
    shot_s = _obj_schema(shot_props, required=["number"] if not strict_llm else None, strict_llm=strict_llm)

    top_props = {
        "version": {"type": "integer", "enum": [1]},
        "advanced": bool_t,
        "mode": {"type": "string", "enum": list(MODE_ENUM)},
        "task_types": {"type": "array", "items": str_t},
        "subject_definitions": {"type": "array", "items": subject_s},
        "summary": str_t,
        "retention_analysis": {"type": "array", "items": retention_s},
        "alignment": {"type": "array", "items": str_t},
        "style": str_t,
        "shots": {"type": "array", "items": shot_s, "minItems": 1},
        "overall_soundscape": str_t,
        "non_diegetic_music": str_t,
    }
    return _obj_schema(top_props, required=["version", "shots"] if not strict_llm else None, strict_llm=strict_llm)


def from_story_reply(data: dict, *, advanced: bool = False, duration_s: float | None = None) -> dict:
    """Normalize a Story Writer / AI-Convert JSON reply into a validated `prompt_spec` v1 dict."""
    if not isinstance(data, dict):
        raise ValueError("Structured reply must be a JSON object")
    spec = create_empty_prompt_spec(advanced=bool(advanced))
    spec["mode"] = clean_line(data.get("mode") or "auto").lower()
    if spec["mode"] not in MODE_ENUM:
        spec["mode"] = "auto"

    # Subject definitions (supports {target, description, sources} and legacy {label, description})
    auto_num = 1
    for item in (data.get("subject_definitions") if isinstance(data.get("subject_definitions"), list) else []):
        if not isinstance(item, dict):
            continue
        desc = clean_line(item.get("description") or "")
        if not desc:
            continue
        target = clean_line(item.get("target") or item.get("label") or "")
        if not target or not target.startswith(("<", "@")):
            target = f"<Subject {auto_num}>"
            auto_num += 1
        sources = []
        if isinstance(item.get("sources"), list):
            for src in item["sources"]:
                if isinstance(src, dict) and _normalize_slot(src.get("slot") or ""):
                    sources.append({"slot": _normalize_slot(src["slot"]), "role": _normalize_role(src.get("role") or "")})
        else:
            # Extract trailing "; ... reference: @slot" if embedded in legacy description
            while True:
                sm = _SOURCE_RE.search(desc)
                if not sm:
                    break
                sources.insert(0, {"slot": _normalize_slot(sm.group(2)), "role": _normalize_role(sm.group(1) or "")})
                desc = desc[:sm.start()].rstrip()
        spec["subject_definitions"].append({
            "target": target,
            "description": re.sub(r"^is\s+", "", desc, flags=re.I).strip(),
            "sources": sources,
        })

    # Summary (supports string + task_types[] OR nested {task_types, text})
    raw_summary = data.get("summary")
    if isinstance(raw_summary, dict):
        spec["task_types"] = [clean_line(t) for t in (raw_summary.get("task_types") or ()) if clean_line(t)]
        spec["summary"] = clean_line(raw_summary.get("text") or "")
    else:
        spec["summary"] = clean_line(raw_summary or "")
        if isinstance(data.get("task_types"), list):
            spec["task_types"] = [clean_line(t) for t in data["task_types"] if clean_line(t)]

    # Retention & alignment & style
    if isinstance(data.get("retention_analysis"), list):
        spec["retention_analysis"] = copy.deepcopy(data["retention_analysis"])
    if isinstance(data.get("alignment"), list):
        spec["alignment"] = [clean_line(a) for a in data["alignment"] if clean_line(a)]
    spec["style"] = clean_line(data.get("style") or "")

    # Shots with monotonic clamping to duration_s
    raw_shots = data.get("shots") if isinstance(data.get("shots"), list) else []
    shots = []
    prev_ms = 0
    for idx, rs in enumerate(raw_shots, 1):
        if not isinstance(rs, dict):
            continue
        shot = _normalize_shot(rs, idx)
        shot["number"] = idx
        if idx == 1:
            shot["start_ms"] = 0
            prev_ms = 0
        else:
            if type(rs.get("start_ms")) is int and rs["start_ms"] > 0:
                ms = rs["start_ms"]
            else:
                try:
                    ms = int(round(float(rs.get("start_seconds") or 0.0) * 1000))
                except (TypeError, ValueError):
                    ms = 0
            if duration_s is not None and duration_s > 0:
                max_ms = max(prev_ms + 100, int(round(duration_s * 1000)) - 100)
                if ms <= prev_ms:
                    ms = min(prev_ms + 1000, max_ms)
                elif ms >= int(round(duration_s * 1000)):
                    ms = max_ms
            elif ms <= prev_ms:
                ms = prev_ms + 1000
            shot["start_ms"] = ms
            prev_ms = ms
        # Coerce non-canonical LLM speed/amplitude gracefully
        if shot["camera_chain"]["speed"] not in SPEED_ENUM:
            shot["camera_chain"]["speed"] = _coerce_enum_cue(
                shot["camera_chain"]["speed"], SPEED_ENUM,
                {"slow": "slow", "fast": "fast", "rapid": "fast", "normal": "normal", "medium": "normal"},
                "camera_speed", [],
            )
        if shot["camera_chain"]["amplitude"] not in AMPLITUDE_ENUM:
            shot["camera_chain"]["amplitude"] = _coerce_enum_cue(
                shot["camera_chain"]["amplitude"], AMPLITUDE_ENUM,
                {"small": "small", "subtle": "small", "large": "large", "wide": "large", "normal": "normal", "medium": "normal"},
                "camera_amplitude", [],
            )
        shots.append(shot)
    spec["shots"] = shots or [_empty_shot(1)]
    spec["overall_soundscape"] = _normalize_na(data.get("overall_soundscape") or data.get("sound_note") or "")
    spec["non_diegetic_music"] = _normalize_na(data.get("non_diegetic_music") or "")
    return validate_prompt_spec(spec)
