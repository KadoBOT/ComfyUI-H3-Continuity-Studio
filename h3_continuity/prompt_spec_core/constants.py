"""Constants, camera movement tables, and regex patterns for prompt specifications."""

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


__all__ = ['AMPLITUDE_ENUM', 'CAMERA_PARTICIPLE_MAP', 'CAMERA_VERB_MAP', 'FEATURE', 'FEEL_MOVEMENTS', 'HIGH_FRAMING_IDS', 'LOW_FRAMING_IDS', 'MODE_ENUM', 'MOVEMENT_AXES', 'MOVEMENT_NAME_TO_ID', 'SPEED_ENUM', 'STATIC_MOVEMENTS', 'TRANSITION_ENUM', '_ACTION_KEYS', '_AUDIO_TAILS', '_AXIS_CLASH_REASONS', '_CAMERA_KEYS', '_CLAUSE_STARTERS', '_CLOCK_RE', '_COMPOUND_LOWER_STARTERS', '_COMP_KEYS', '_CONTINUITY_KEYS', '_CONT_TRANS_RE', '_CUE_PATTERNS', '_CUT_TRANS_RE', '_DEEP_DOF_RE', '_DEEP_FOCUS_RE', '_DEFINITION_RE', '_DIALOGUE_KEYS', '_DIALOGUE_TAG_RE', '_DIEGETIC_CRACKLE', '_EFFECT_KEYS', '_ENV_KEYS', '_FX_CLAUSE_BREAK', '_FX_CONTRAST', '_FX_FINITE_VERB', '_FX_NEGATION', '_FX_NONVISUAL_NO', '_HEADER_RE', '_HIGH_FRAMING_RE', '_HIGH_POSITION_RE', '_LABEL_PAT', '_LIGHTING_KEYS', '_LOW_FRAMING_RE', '_LOW_POSITION_RE', '_NON_CAMERA_FIELD_CAMERA_RE', '_RAW_CUE_SPECS', '_RETENTION_KEYS', '_RETENTION_RE', '_SCREEN_FX_PATTERNS', '_SECTION_NAMES', '_SHALLOW_DOF_RE', '_SHALLOW_FOCUS_RE', '_SHOT_KEYS', '_SHOT_RE', '_SOURCE_KEYS', '_SOURCE_RE', '_SPEAKER_ID_RE', '_SPEECH_RE', '_STATE_KEYS', '_SUBJECT_DEF_KEYS', '_SUBJECT_TAG_RE', '_SUMMARY_CAMERA_RE', '_TOP_KEYS', '_TRANSLATION_AXES', '_VOICEOVER_TAIL_RE', '_build_cue_patterns']
