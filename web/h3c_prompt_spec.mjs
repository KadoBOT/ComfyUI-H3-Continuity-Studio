// Structured Prompt JSON Schema (`prompt_spec` v1) — zero-dependency vanilla ES mirror of
// `h3_continuity/prompt_spec.py`. Enforced byte-for-byte via `tests/fixtures/prompt_spec_golden.json`.

export const FEATURE = 'structured-prompts-1';

export const MODE_ENUM = Object.freeze(['auto', 'base', 'full_ref']);
export const TRANSITION_ENUM = Object.freeze(['', 'cut', 'continue']);
export const SPEED_ENUM = Object.freeze(['', 'slow', 'normal', 'fast']);
export const AMPLITUDE_ENUM = Object.freeze(['', 'small', 'normal', 'large']);

export const STATIC_MOVEMENTS = new Set(['static', 'static shot', 'fixed', 'locked-off', 'locked off']);
export const FEEL_MOVEMENTS = new Set(['handheld', 'shake slightly', 'shake strongly']);

// Verified against all 53 `camera_movement` strings in web/h3c_camera_catalog.mjs (+ 2 legacy dolly aliases = 54 keys).
export const CAMERA_VERB_MAP = Object.freeze({
  'push in': 'pushes in',
  'pull out': 'pulls out',
  'dolly in': 'dollies in',
  'dolly out': 'dollies out',
  'zoom in': 'zooms in',
  'zoom out': 'zooms out',
  'crash zoom': 'snaps in with a crash zoom',
  'snap zoom': 'snaps tightly with a rapid focal zoom',
  'pan left': 'pans left',
  'pan right': 'pans right',
  'tilt up': 'tilts up',
  'tilt down': 'tilts down',
  'pedestal up': 'pedestals up',
  'pedestal down': 'pedestals down',
  'side tracking': 'tracks sideways',
  'truck left': 'trucks left',
  'truck right': 'trucks right',
  'tracking shot': 'tracks smoothly',
  'backward tracking': 'tracks backward',
  'follow tracking': 'tracks forward behind the subject',
  'ground skim forward': 'skims forward inches above the ground',
  'ground skim backward': 'skims backward inches above the ground',
  'push past': 'pushes closely past the foreground',
  'push through': 'pushes cleanly through the opening',
  'lateral reveal left': 'slides left in a lateral reveal',
  'lateral reveal right': 'slides right in a lateral reveal',
  'counter-motion': 'glides in opposing counter-motion',
  'crane down': 'cranes down',
  'crane up': 'cranes up',
  'drone aerial': 'glides in a drone aerial sweep',
  'fpv flythrough': 'weaves in an FPV flythrough',
  'low-angle chase': 'sweeps in a low-angle chase',
  '180° arc': 'sweeps in a 180-degree arc',
  'arc shot': 'arcs around',
  'orbit': 'orbits',
  'reverse orbit': 'counter-orbits in reverse',
  'bullet time': 'sweeps in a bullet-time orbital arc',
  's-curve glide': 'glides along a sinuous S-curve',
  'vertical arc': 'arcs vertically',
  'pendulum swing': 'swings in a pendulum arc',
  'swoop': 'swoops in a curving aerial arc',
  'dive': 'dives steeply downward',
  'whip-pan': 'whip-pans',
  'handheld': 'moves handheld',
  'shake slightly': 'trembles with subtle handheld shake',
  'shake strongly': 'jolts with strong handheld shake',
  'roll clockwise': 'rolls clockwise',
  'roll counterclockwise': 'rolls counterclockwise',
  'barrel roll': 'executes a continuous barrel roll',
  'pov': 'moves in first-person POV',
  'selfie handheld': "tracks in arm's-length selfie handheld",
  'wide selfie handheld': "tracks in an ultra-wide 0.5x arm's-length selfie handheld",
  'mount rig': 'holds a locked body-mounted rig perspective',
  'dolly zoom': 'performs a dolly zoom',
});

export const CAMERA_PARTICIPLE_MAP = Object.freeze({
  'push in': 'while pushing in',
  'pull out': 'while pulling out',
  'dolly in': 'while dollying in',
  'dolly out': 'while dollying out',
  'zoom in': 'while zooming in',
  'zoom out': 'while zooming out',
  'crash zoom': 'while snapping in with a crash zoom',
  'snap zoom': 'while snapping tightly with a rapid focal zoom',
  'pan left': 'while panning left',
  'pan right': 'while panning right',
  'tilt up': 'while tilting up',
  'tilt down': 'while tilting down',
  'pedestal up': 'while pedestaling up',
  'pedestal down': 'while pedestaling down',
  'side tracking': 'while tracking sideways',
  'truck left': 'while trucking left',
  'truck right': 'while trucking right',
  'tracking shot': 'while tracking smoothly',
  'backward tracking': 'while tracking backward',
  'follow tracking': 'while tracking forward behind the subject',
  'ground skim forward': 'while skimming forward inches above the ground',
  'ground skim backward': 'while skimming backward inches above the ground',
  'push past': 'while pushing closely past the foreground',
  'push through': 'while pushing cleanly through the opening',
  'lateral reveal left': 'while sliding left in a lateral reveal',
  'lateral reveal right': 'while sliding right in a lateral reveal',
  'counter-motion': 'while gliding in opposing counter-motion',
  'crane down': 'while craning down',
  'crane up': 'while craning up',
  'drone aerial': 'while gliding in a drone aerial sweep',
  'fpv flythrough': 'while weaving in an FPV flythrough',
  'low-angle chase': 'while sweeping in a low-angle chase',
  '180° arc': 'while sweeping in a 180-degree arc',
  'arc shot': 'while arcing around',
  'orbit': 'while orbiting',
  'reverse orbit': 'while counter-orbiting in reverse',
  'bullet time': 'while sweeping in a bullet-time orbital arc',
  's-curve glide': 'while gliding along a sinuous S-curve',
  'vertical arc': 'while arcing vertically',
  'pendulum swing': 'while swinging in a pendulum arc',
  'swoop': 'while swooping in a curving aerial arc',
  'dive': 'while diving steeply downward',
  'whip-pan': 'while whip-panning',
  'handheld': 'with organic handheld drift',
  'shake slightly': 'with subtle handheld shake',
  'shake strongly': 'with strong handheld impact shake',
  'roll clockwise': 'while rolling clockwise',
  'roll counterclockwise': 'while rolling counterclockwise',
  'barrel roll': 'while executing a continuous barrel roll',
  'pov': 'while moving in first-person POV',
  'selfie handheld': "while tracking in arm's-length selfie handheld",
  'wide selfie handheld': "while tracking in an ultra-wide 0.5x arm's-length selfie handheld",
  'mount rig': 'while holding a locked body-mounted rig perspective',
  'dolly zoom': 'while performing a dolly zoom',
});

// Verified 1-to-1 against web/h3c_camera_catalog.mjs movements[].axes.
export const MOVEMENT_AXES = Object.freeze({
  'move-static': Object.freeze(['lock']),
  'move-push-pull': Object.freeze(['z_depth']),
  'move-backward-track': Object.freeze(['z_depth']),
  'move-ground-skim': Object.freeze(['z_depth']),
  'move-push-past': Object.freeze(['z_depth']),
  'move-side-track': Object.freeze(['x_lateral']),
  'move-lateral-reveal': Object.freeze(['x_lateral']),
  'move-counter-motion': Object.freeze(['x_lateral', 'z_depth']),
  'move-pedestal': Object.freeze(['y_vertical']),
  'move-crane': Object.freeze(['y_vertical']),
  'move-vertical-arc': Object.freeze(['y_vertical', 'pitch']),
  'move-dive-swoop': Object.freeze(['y_vertical', 'z_depth']),
  'move-drone': Object.freeze(['x_lateral', 'y_vertical', 'z_depth']),
  'move-fpv': Object.freeze(['x_lateral', 'y_vertical', 'z_depth']),
  'move-arc-180': Object.freeze(['x_lateral', 'yaw']),
  'move-orbit-360': Object.freeze(['x_lateral', 'yaw']),
  'move-bullet-time': Object.freeze(['x_lateral', 'yaw']),
  'move-s-curve': Object.freeze(['x_lateral', 'z_depth']),
  'move-pendulum': Object.freeze(['x_lateral', 'y_vertical']),
  'move-low-chase': Object.freeze(['x_lateral', 'z_depth']),
  'move-pan': Object.freeze(['yaw']),
  'move-whip-pan': Object.freeze(['yaw']),
  'move-tilt': Object.freeze(['pitch']),
  'move-roll': Object.freeze(['roll']),
  'move-zoom': Object.freeze(['zoom']),
  'move-dolly-zoom': Object.freeze(['z_depth', 'zoom']),
  'move-handheld': Object.freeze(['feel']),
  'move-pov': Object.freeze(['rig_attached']),
  'move-selfie': Object.freeze(['rig_attached', 'feel']),
  'move-mount-rig': Object.freeze(['rig_attached']),
});

export const MOVEMENT_NAME_TO_ID = Object.freeze({
  'static': 'move-static',
  'static shot': 'move-static',
  'fixed': 'move-static',
  'locked-off': 'move-static',
  'locked off': 'move-static',
  'push in': 'move-push-pull',
  'pull out': 'move-push-pull',
  'dolly in': 'move-push-pull',
  'dolly out': 'move-push-pull',
  'backward tracking': 'move-backward-track',
  'follow tracking': 'move-backward-track',
  'ground skim forward': 'move-ground-skim',
  'ground skim backward': 'move-ground-skim',
  'push past': 'move-push-past',
  'push through': 'move-push-past',
  'side tracking': 'move-side-track',
  'truck left': 'move-side-track',
  'truck right': 'move-side-track',
  'tracking shot': 'move-side-track',
  'lateral reveal left': 'move-lateral-reveal',
  'lateral reveal right': 'move-lateral-reveal',
  'counter-motion': 'move-counter-motion',
  'pedestal up': 'move-pedestal',
  'pedestal down': 'move-pedestal',
  'crane down': 'move-crane',
  'crane up': 'move-crane',
  'vertical arc': 'move-vertical-arc',
  'swoop': 'move-dive-swoop',
  'dive': 'move-dive-swoop',
  'drone aerial': 'move-drone',
  'fpv flythrough': 'move-fpv',
  '180° arc': 'move-arc-180',
  'arc shot': 'move-arc-180',
  'orbit': 'move-orbit-360',
  'reverse orbit': 'move-orbit-360',
  'bullet time': 'move-bullet-time',
  's-curve glide': 'move-s-curve',
  'pendulum swing': 'move-pendulum',
  'low-angle chase': 'move-low-chase',
  'pan left': 'move-pan',
  'pan right': 'move-pan',
  'whip-pan': 'move-whip-pan',
  'tilt up': 'move-tilt',
  'tilt down': 'move-tilt',
  'roll clockwise': 'move-roll',
  'roll counterclockwise': 'move-roll',
  'barrel roll': 'move-roll',
  'zoom in': 'move-zoom',
  'zoom out': 'move-zoom',
  'crash zoom': 'move-zoom',
  'snap zoom': 'move-zoom',
  'dolly zoom': 'move-dolly-zoom',
  'handheld': 'move-handheld',
  'shake slightly': 'move-handheld',
  'shake strongly': 'move-handheld',
  'pov': 'move-pov',
  'selfie handheld': 'move-selfie',
  'wide selfie handheld': 'move-selfie',
  'mount rig': 'move-mount-rig',
});

const TRANSLATION_AXES = new Set(['z_depth', 'x_lateral', 'y_vertical']);
const AXIS_CLASH_REASONS = [
  ['z_depth', 'Both moves travel forward/back'],
  ['x_lateral', 'Both moves slide or orbit laterally'],
  ['y_vertical', 'Both moves change camera height'],
  ['yaw', 'Both moves rotate horizontally'],
  ['pitch', 'Both moves tilt up/down'],
  ['roll', 'Both moves roll the horizon'],
  ['zoom', 'Both moves change optical zoom'],
  ['feel', 'Already has handheld camera feel'],
];

export const LOW_FRAMING_IDS = new Set([
  'ang-worms-eye',
  'ang-straight-up',
  'ang-dutch-low',
  'lens-super-wide-14',
  'lens-fisheye-low-8',
  'lens-foreshortened-strike',
  'height-ground',
  'height-knee',
  'comp-low-3-4',
  'comp-leading-lines',
  'comp-ots-low',
  'comp-enclosure',
]);

export const HIGH_FRAMING_IDS = new Set([
  'ang-birds-eye',
  'ang-dutch-high',
  'ang-high-2-3',
  'lens-security-12',
  'height-over-head',
  'comp-high-3-4',
  'comp-ots-high',
  'comp-reflection',
]);

const CLAUSE_STARTERS = new Set([
  'a', 'an', 'the', 'low', 'high', 'wide', 'tight', 'close', 'medium', 'full',
  'extreme', 'macro', 'centered', 'symmetrical', 'over', 'from', 'framed', 'looking',
  'angled', 'positioned', 'moving', 'tracking', 'pushing', 'pulling', 'sweeping',
  'gliding', 'orbiting', 'tilting', 'panning', 'drifting', 'rising', 'descending',
  'following', 'keeping', 'holding', 'focusing', 'racking', 'shallow', 'deep',
  'soft', 'crisp', 'sharp', 'natural', 'dim', 'bright', 'warm', 'cold', 'cool',
]);
const COMPOUND_LOWER_STARTERS = new Set([
  ...CLAUSE_STARTERS,
  "arm's", 'backward', 'continuous', 'curved', 'curving', 'fast', 'first',
  'forward', 'horizontal', 'instantaneous', 'intense', 'lateral', 'locked',
  'matched', 'optically', 'organic', 'physical', 'rapid', 'semicircular',
  'sideways', 'sinuous', 'steep', 'straight', 'subtle', 'ultra', 'vertical',
]);

const TOP_KEYS = new Set([
  'version', 'advanced', 'mode', 'task_types', 'subject_definitions', 'summary',
  'retention_analysis', 'alignment', 'style', 'shots', 'overall_soundscape',
  'non_diegetic_music',
]);
const SUBJECT_DEF_KEYS = new Set(['target', 'description', 'sources']);
const SOURCE_KEYS = new Set(['slot', 'role']);
const RETENTION_KEYS = new Set(['target', 'shots', 'scope', 'relationship', 'detail']);
const SHOT_KEYS = new Set([
  'number', 'start_ms', 'transition', 'style', 'composition', 'subject_state',
  'action_chain', 'camera_chain', 'environment_feedback', 'lighting', 'continuity',
  'dialogue', 'scene_sound',
]);
const COMP_KEYS = new Set(['framing_id', 'shot_size', 'framing']);
const STATE_KEYS = new Set(['summary', 'gaze', 'expression', 'breathing', 'posture', 'hands']);
const ACTION_KEYS = new Set([
  'initial_state', 'trigger', 'primary_action', 'additional_actions',
  'displacement', 'contact_or_reaction', 'final_state',
]);
const CAMERA_KEYS = new Set([
  'movement_id', 'variant_id', 'position', 'movement', 'direction',
  'speed', 'amplitude', 'subject_followed',
  'secondary_movement_id', 'secondary_variant_id', 'secondary_movement', 'secondary_direction',
  'focus', 'depth_of_field',
]);
const ENV_KEYS = new Set(['physical_response', 'effects']);
const EFFECT_KEYS = new Set(['trigger', 'effect', 'motion', 'response']);
const LIGHTING_KEYS = new Set(['lighting', 'light_direction', 'colour_contrast', 'reflections', 'atmosphere', 'materials']);
const CONTINUITY_KEYS = new Set(['continuity', 'recovery']);
const DIALOGUE_KEYS = new Set([
  'speakers', 'identity', 'language', 'text', 'delivery',
  'voiceover', 'singing', 'from_previous', 'to_next', 'cutoff',
]);

const SECTION_NAMES = [
  'subject_definitions', 'summary', 'retention_analysis',
  'detailed_description', 'integrated_multimodal_description',
  'overall_soundscape', 'non_diegetic_music',
];
const SECTION_NAME_SET = new Set(SECTION_NAMES);
const DIALOGUE_TAG_RE = /<d>[\s\S]*?(?:<\/d>|$)/g;
const HEADER_RE = new RegExp(`^[ \\t]*(${SECTION_NAMES.join('|')}|[a-z]+_[a-z_]*|[a-z]+(?=:[ \\t]*\\r?$)):`, 'gm');
const SHOT_RE = /^[ \t]*(\[Shot ([1-9][0-9]*)\])(?=\s|$)/gm;
const LABEL_PAT = '(?:<(?:Subject|Picture|Video|Audio) [1-9][0-9]*>|@(?:image|video_audio|video|audio)[1-9][0-9]*)';
const DEFINITION_RE = new RegExp(`^(${LABEL_PAT})\\s+is\\s+([\\s\\S]+)$`);
const SOURCE_RE = /;\s*(?:([^;\r\n]*?)\s+)?reference:\s*@?((?:image|video_audio|video|audio)[0-9]+)$/i;
const RETENTION_RE = new RegExp(`^(${LABEL_PAT})\\s*(?:\\(([^)]*)\\))?\\s*:\\s*([^\\n]+?)(?:\\s+-\\s+([\\s\\S]*))?$`);
const CLOCK_RE = /^At\s+(\d+):([0-5]\d)\.(\d{3}),\s*/i;
const CUT_TRANS_RE = /^(?:the camera cuts to a new shot\.|the camera cuts to\b[^.]*\.|the shot (?:cuts|transitions|changes|switches) to\b[^.]*\.)\s*/i;
const CONT_TRANS_RE = /^the view continues without a cut\.\s*/i;
const SPEECH_RE = /([\s\S]*?)\((S[1-9][0-9]*(?:,S[1-9][0-9]*)*)\)(?:,\s*([\s\S]*?),)?\s+(says in an off-screen voiceover|sings|says):\s*<d>\[([^\]\r\n]+)\]\s*([\s\S]*?)<\/d>/g;
const VOICEOVER_TAIL_RE = /^ while (?:the corresponding on-screen characters'|his|her|their|the character's) lips remain completely closed\./;
const AUDIO_TAILS = [' The audio continues seamlessly across the cut.', ' The audio continues seamlessly.'];
const SUBJECT_TAG_RE = /<Subject [1-9][0-9]*>/g;
const SPEAKER_ID_RE = /^S[1-9]\d*$/i;

const RAW_CUE_SPECS = [
  ['style', 'Style', false],
  ['composition', 'Composition', false],
  ['initial_state', 'Initial state', false],
  ['trigger', 'Trigger', false],
  ['action', 'Action', true],
  ['contact', 'Contact', false],
  ['reaction', 'Reaction', false],
  ['shot_size', 'Shot size', false],
  ['camera_position', 'Camera position', false],
  ['camera_movement', 'Camera movement', false],
  ['camera_direction', 'Camera direction', false],
  ['camera_speed', 'Camera speed', false],
  ['camera_amplitude', 'Camera amplitude', false],
  ['camera_subject', 'Camera subject', false],
  ['focus', 'Focus', false],
  ['effect_trigger', 'Effect N trigger', false],
  ['effect', 'Effect N', false],
  ['effect_motion', 'Effect N motion', false],
  ['effect_response', 'Effect N response', false],
  ['physical_response', 'Physical response', false],
  ['lighting', 'Lighting', false],
  ['light_direction', 'Light direction', false],
  ['colour_contrast', 'Colour and contrast', false],
  ['reflections', 'Reflections', false],
  ['atmosphere', 'Atmosphere', false],
  ['materials', 'Materials', false],
  ['depth_of_field', 'Depth of field', false],
  ['gaze', 'Gaze', false],
  ['expression', 'Expression', false],
  ['breathing', 'Breathing', false],
  ['posture', 'Posture', false],
  ['hands', 'Hands', false],
  ['continuity', 'Continuity', false],
  ['recovery', 'Recovery', false],
  ['end_state', 'End state', false],
  ['dialogue', 'Dialogue', true],
  ['scene_sound', 'Scene sound', false],
];

const CUE_PATTERNS = RAW_CUE_SPECS.map(([key, prefix, repeatable]) => {
  let pat = prefix.replace(' N', ' ([1-9][0-9]*)');
  if (repeatable) pat += '(?: ([1-9][0-9]*))?';
  return [key, new RegExp(`^[ \\t]*${pat}:[ \\t]*`, 'gm')];
});

// Linter regexes (mirrored identically from h3_continuity/prompt_spec.py)
const LOW_FRAMING_RE = /\b(?:low[- ]angle|low three[- ]quarter|worm'?s[- ]eye|fisheye\s+low|ground[- ]level|knee[- ]level|straight[- ]up\s+nadir|low\s+over[- ]the[- ]shoulder)\b/i;
const HIGH_FRAMING_RE = /\b(?:high[- ]angle|high three[- ]quarter|bird'?s[- ]eye|top[- ]down|over[- ]the[- ]head\s+high|surveillance\s+high|steep\s+overhead|high\s+over[- ]the[- ]shoulder)\b/i;
const HIGH_POSITION_RE = /\b(?:high\s+aerial|aerial\s+(?:rig|view|vantage|drone|crane|camera)|bird'?s[- ]eye|top[- ]down|straight\s+overhead|overhead\s+(?:rig|vantage|angle|camera)|crane\s+high|drone\s+high|elevated\s+high)\b/i;
const LOW_POSITION_RE = /\b(?:ground[- ]level|skimming\s+the\s+(?:floor|ground|asphalt)|worm'?s[- ]eye|low[- ]angle|low\s+near\s+the\s+(?:floor|ground|asphalt)|knee[- ]level)\b/i;
const DEEP_DOF_RE = /\b(?:deep\s+focus|everything\s+(?:in\s+)?(?:sharp|crisp)|front[- ]to[- ]back\s+(?:sharp|crisp)|pan[- ]focus|infinite\s+depth)\b/i;
const SHALLOW_FOCUS_RE = /\b(?:rack\s+focus|pull\s+focus|shallow(?:\s+depth)?|bokeh|blurred\s+background|soft(?:ened)?\s+background|selective\s+focus)\b/i;
const SHALLOW_DOF_RE = /\b(?:shallow\s+depth\s+of\s+field|heavy\s+bokeh|razor[- ]thin\s+(?:depth|focus))\b/i;
const DEEP_FOCUS_RE = /\b(?:everything\s+in\s+sharp\s+focus|deep\s+focus|front[- ]to[- ]back\s+sharp)\b/i;
const SUMMARY_CAMERA_RE = /\b(?:dolly(?:\s+in|\s+out|\s+zoom)?|pan(?:s|ning)?\s+(?:left|right)|tilt(?:s|ing)?\s+(?:up|down)|orbit(?:s|ing)?|tracking\s+shot|side\s+tracking|crane\s+(?:up|down)|drone\s+(?:aerial|shot|overview)|aerial\s+(?:overview|shot|view|glide)|handheld\s+(?:shot|camera|drift)|zoom(?:s|ing)?\s+(?:in|out)|crash\s+zoom|whip[- ]pan|fisheye|wide\s+shot|medium\s+shot|close[- ]up|low[- ]angle|high[- ]angle|bird'?s[- ]eye|worm'?s[- ]eye|over[- ]the[- ]shoulder|POV|rack\s+focus|depth\s+of\s+field|bokeh)\b/i;
const NON_CAMERA_FIELD_CAMERA_RE = /\b(?:camera\s+(?:moves?|glides?|tracks?|doll(?:y|ies)|trucks?|pans?|tilts?|orbits?|pushes?|pulls?|rises?|descends?|swoops?|dives?|skims?|sweeps?|circles?|arcs?|rolls?|zooms?|holds?|locks?|stays?\s+static|vantage|angle|position|height|placement|movement|motion|framing)|(?:static|locked[- ]off|fixed|handheld|aerial|overhead|low[- ]angle|high[- ]angle|tracking|dolly|crane|drone|fpv|pov|selfie)\s+camera|extreme\s+(?:wide|long|close[- ]?up)(?:\s+shot)?|(?:wide|long|full|medium|cowboy|two|three|group|establishing|master|aerial|overhead|tracking|static|dolly|crane|drone|arc|orbit|pov|handheld)\s+shot|close[- ]up|low[- ]angle|high[- ]angle|dutch\s+angle|bird'?s[- ]eye|worm'?s[- ]eye|over[- ]the[- ]shoulder|OTS\s+(?:shot|framing|angle|view)|point[- ]of[- ]view|POV|top[- ]down\s+(?:view|angle|shot|framing|perspective)|eye[- ]level\s+(?:shot|angle|framing|camera)|dolly(?:\s+in|\s+out|\s+zoom)?|truck(?:s|ing)?\s+(?:left|right)|pedestal(?:s|ing)?\s+(?:up|down)|pan(?:s|ning)?\s+(?:left|right)|whip[- ]pan|(?:slow|fast|smooth|gentle|vertical|camera|shot|lens)\s+tilt(?:s|ing)?\s+(?:up|down)|crane\s+(?:up|down)|zoom(?:s|ing)?\s+(?:in|out)|crash\s+zoom|snap\s+zoom|side\s+tracking|backward\s+tracking|follow\s+tracking|ground\s+skim|s[- ]curve\s+glide|bullet\s+time|barrel\s+roll|fpv\s+flythrough|drone\s+(?:aerial|shot|overview|flyover)|aerial\s+(?:overview|shot|view|glide|flyover)|handheld\s+(?:shot|camera|drift|shake)|(?:360(?:°|\s*deg(?:ree)?s?)?|reverse)\s+orbit|fisheye|(?:8|12|14|16|18|24|28|35|50|85|105|135|200)\s*mm\s+lens|wide[- ]angle\s+lens|telephoto\s+lens|macro\s+lens|rack\s+focus|pull(?:s|ing)?\s+focus|depth\s+of\s+field|shallow\s+focus|deep\s+focus|soft[- ]focus|out[- ]of[- ]focus|(?:sharp\s+)?(?:foreground|background|midground)\s+focus|bokeh|defocused\s+(?:foreground|background)|(?:foreground|background)\s+blur)\b/i;

const SCREEN_FX_PATTERNS = [
  ['vignette', /\bvignett(?:e|ed|ing)\b/gi],
  ['grain', /\b(?:film\s+)?grain(?:y|iness)?\b/gi],
  ['crackle', /\bcrackl(?:e|ed|ing)\b/gi],
  ['35mm', /\b35\s*mm\b/gi],
  ['16mm', /\b16\s*mm\b/gi],
  ['anamorphic', /\banamorphic\b/gi],
  ['vintage', /\bvintage\b/gi],
  ['analog', /\banalog(?:ue)?\b/gi],
  ['scratches', /\b(?:film\s+)?scratch(?:es|ed|ing)?\b/gi],
  ['light leak', /\blight\s+leaks?\b/gi],
  ['lens flare', /\blens\s+flares?\b/gi],
  ['letterbox', /\bletterbox(?:ed|ing)?\b/gi],
  ['VHS', /\bvhs\b/gi],
  ['CRT', /\bcrt\b/gi],
  ['flicker', /\bflicker(?:s|ed|ing)?\b/gi],
  ['overlay', /\boverlays?\b/gi],
];
const FX_NEGATION = /\b(?:without|avoid(?:ing)?|free\s+of|never(?:\s+(?:add|use|introduce|reproduce|import|carry\s+over)\w*)?|do\s+not\s+(?:add|use|introduce|reproduce|import|carry\s+over)|no)\b/gi;
const FX_CLAUSE_BREAK = /[.!?;]|\n\s*\n|\n(?=[ \t]*(?:\[Shot\s+\d+\]|[A-Za-z][A-Za-z0-9_]*:))/gi;
const FX_NONVISUAL_NO = /^(?:unsolicited\s+|added\s+)?(?:music|dialogue|speech|sound|cuts?|pause|reset)\b/i;
const FX_FINITE_VERB = /\b(?:is|are|was|were|has|have|had|shows?|adds?|uses?|features?|applies|keeps?|stays?|becomes?)\b/i;
const FX_CONTRAST = /\b(?:but|except|however|while|whereas|instead)\b/i;
const DIEGETIC_CRACKLE = /\b(?:fire|hearth|campfire|bonfire|fireplace|embers?|flames?|sparks?|electric(?:al)?|machinery|welding)\b/i;

const isRecord = (v) => Boolean(v) && typeof v === 'object' && !Array.isArray(v);

export function cleanLine(value) {
  if (typeof value !== 'string') return '';
  return value.replace(/[ \t\r\n]+/g, ' ').trim();
}

export function stripEndPunct(value) {
  return cleanLine(value).replace(/[.!?]+$/, '').trim();
}

export function sentence(value) {
  const text = cleanLine(value);
  if (!text) return '';
  if (text.endsWith('.') || text.endsWith('!') || text.endsWith('?') || text.endsWith('</d>')) return text;
  return `${text}.`;
}

export function clauseLower(value) {
  const text = cleanLine(value);
  if (text.length < 2) return text;
  if (text.startsWith('<Subject') || text.startsWith('<Picture') || text.startsWith('<Video')
      || text.startsWith('<Audio') || text.startsWith('@') || text.startsWith('I ')) {
    return text;
  }
  const c0 = text[0];
  const c1 = text[1];
  if (c0 >= 'A' && c0 <= 'Z' && c1 >= 'a' && c1 <= 'z') {
    const first = text.split(/[\s\-/,;:]+/, 1)[0].toLowerCase();
    if (CLAUSE_STARTERS.has(first)) return c0.toLowerCase() + text.slice(1);
  }
  return text;
}

function compoundClauseLower(value) {
  const text = cleanLine(value);
  if (text.length < 2) return text;
  if (text.startsWith('<Subject') || text.startsWith('<Picture') || text.startsWith('<Video')
      || text.startsWith('<Audio') || text.startsWith('@') || text.startsWith('I ')) {
    return text;
  }
  const c0 = text[0];
  const c1 = text[1];
  if (c0 >= 'A' && c0 <= 'Z' && c1 >= 'a' && c1 <= 'z') {
    const first = text.split(/[\s\-/,;:]+/, 1)[0].toLowerCase();
    if (COMPOUND_LOWER_STARTERS.has(first)) return c0.toLowerCase() + text.slice(1);
  }
  return text;
}

function resolveMovementId(move) {
  if (isRecord(move)) {
    const mid = cleanLine(move.id || move.movement_id || '');
    if (mid) return mid;
    move = move.movement || '';
  }
  const text = cleanLine(move || '');
  if (!text) return '';
  if (Object.hasOwn(MOVEMENT_AXES, text)) return text;
  return MOVEMENT_NAME_TO_ID[text.toLowerCase()] || '';
}

export function canCombineMovements(moveA, moveB) {
  const idA = resolveMovementId(moveA);
  const idB = resolveMovementId(moveB);
  if (idA && idB && idA === idB) {
    return { ok: false, reason: 'Already selected as primary move', axis: 'same' };
  }
  const axesA = new Set(MOVEMENT_AXES[idA] || []);
  const axesB = new Set(MOVEMENT_AXES[idB] || []);
  if (!axesA.size || !axesB.size) {
    return { ok: true, reason: '', axis: '' };
  }
  if (axesA.has('lock') || axesB.has('lock')) {
    return { ok: false, reason: 'Static lock cannot combine with motion', axis: 'lock' };
  }
  if (axesA.has('rig_attached') && axesB.has('rig_attached')) {
    return { ok: false, reason: 'Only one body-mounted rig allowed', axis: 'rig_attached' };
  }
  const hasTrans = (set) => [...set].some((ax) => TRANSLATION_AXES.has(ax));
  if ((axesA.has('rig_attached') && hasTrans(axesB)) || (axesB.has('rig_attached') && hasTrans(axesA))) {
    return { ok: false, reason: 'Attached rig cannot fly independently', axis: 'rig_attached' };
  }
  for (const [axis, reason] of AXIS_CLASH_REASONS) {
    if (axesA.has(axis) && axesB.has(axis)) {
      return { ok: false, reason, axis };
    }
  }
  return { ok: true, reason: '', axis: '' };
}

export function formatClockMs(ms) {
  const total = Math.max(0, Math.round(Number(ms) || 0));
  const min = String(Math.floor(total / 60000)).padStart(2, '0');
  const sec = String(Math.floor(total / 1000) % 60).padStart(2, '0');
  const rem = String(total % 1000).padStart(3, '0');
  return `${min}:${sec}.${rem}`;
}

const normalizeNa = (v) => {
  const t = cleanLine(v);
  return t.toLowerCase() === 'n/a' ? '' : t;
};
const normalizeSlot = (v) => {
  const t = cleanLine(v);
  return t.startsWith('@') ? t.slice(1).trim() : t;
};
const normalizeRole = (v) => cleanLine(v).replace(/\s*reference\s*$/i, '').trim();

function emptyShot(number = 1) {
  return {
    number,
    start_ms: 0,
    transition: '',
    style: '',
    composition: { framing_id: '', shot_size: '', framing: '' },
    subject_state: { summary: '', gaze: '', expression: '', breathing: '', posture: '', hands: '' },
    action_chain: {
      initial_state: '',
      trigger: '',
      primary_action: '',
      additional_actions: [],
      displacement: '',
      contact_or_reaction: '',
      final_state: '',
    },
    camera_chain: {
      movement_id: '',
      variant_id: '',
      position: '',
      movement: '',
      direction: '',
      speed: '',
      amplitude: '',
      subject_followed: '',
      secondary_movement_id: '',
      secondary_variant_id: '',
      secondary_movement: '',
      secondary_direction: '',
      focus: '',
      depth_of_field: '',
    },
    environment_feedback: { physical_response: '', effects: [] },
    lighting: { lighting: '', light_direction: '', colour_contrast: '', reflections: '', atmosphere: '', materials: '' },
    continuity: { continuity: '', recovery: '' },
    dialogue: [],
    scene_sound: '',
  };
}

export function createEmptyPromptSpec({ advanced = false } = {}) {
  return {
    version: 1,
    advanced: Boolean(advanced),
    mode: 'auto',
    task_types: [],
    subject_definitions: [],
    summary: '',
    retention_analysis: [],
    alignment: [],
    style: '',
    shots: [emptyShot(1)],
    overall_soundscape: '',
    non_diegetic_music: '',
  };
}

function normalizeDialogueItem(item) {
  let rawSpeakers = item.speakers;
  if (typeof rawSpeakers === 'string') rawSpeakers = rawSpeakers.trim().split(/[,\s]+/);
  const speakers = (Array.isArray(rawSpeakers) ? rawSpeakers : [])
    .filter((s) => typeof s === 'string' && SPEAKER_ID_RE.test(s.trim()))
    .map((s) => s.trim().toUpperCase());
  const language = cleanLine(item.language || 'English').replace(/[\[\]\r\n<>]/g, '') || 'English';
  const voiceover = Boolean(item.voiceover);
  const singing = Boolean(item.singing) && !voiceover;
  const fromPrevious = Boolean(item.from_previous);
  const toNext = Boolean(item.to_next);
  const cutoff = Boolean(item.cutoff) && !toNext;
  return {
    speakers: speakers.length ? speakers : ['S1'],
    identity: cleanLine(item.identity || ''),
    language,
    text: cleanLine(item.text || ''),
    delivery: cleanLine(item.delivery || '').replace(/\.+$/, ''),
    voiceover,
    singing,
    from_previous: fromPrevious,
    to_next: toNext,
    cutoff,
  };
}

function normalizeShot(raw, idx) {
  const shot = emptyShot(idx);
  if (!isRecord(raw)) return shot;
  shot.number = Number.isInteger(raw.number) && raw.number >= 1 ? raw.number : idx;
  shot.start_ms = idx === 1 ? 0 : (Number.isInteger(raw.start_ms) && raw.start_ms >= 0 ? raw.start_ms : 0);
  const trans = cleanLine(raw.transition || '').toLowerCase();
  shot.transition = TRANSITION_ENUM.includes(trans) ? trans : '';
  shot.style = cleanLine(raw.style || '');

  const comp = isRecord(raw.composition) ? raw.composition : {};
  shot.composition = {
    framing_id: cleanLine(comp.framing_id || ''),
    shot_size: cleanLine(comp.shot_size || ''),
    framing: cleanLine(comp.framing || ''),
  };

  const state = isRecord(raw.subject_state) ? raw.subject_state : {};
  shot.subject_state = {
    summary: cleanLine(state.summary || ''),
    gaze: cleanLine(state.gaze || ''),
    expression: cleanLine(state.expression || ''),
    breathing: cleanLine(state.breathing || ''),
    posture: cleanLine(state.posture || ''),
    hands: cleanLine(state.hands || ''),
  };

  const act = isRecord(raw.action_chain) ? raw.action_chain : {};
  const extraRaw = Array.isArray(act.additional_actions) ? act.additional_actions : [];
  shot.action_chain = {
    initial_state: cleanLine(act.initial_state || ''),
    trigger: cleanLine(act.trigger || ''),
    primary_action: cleanLine(act.primary_action || ''),
    additional_actions: extraRaw.map(cleanLine).filter(Boolean),
    displacement: cleanLine(act.displacement || ''),
    contact_or_reaction: cleanLine(act.contact_or_reaction || ''),
    final_state: cleanLine(act.final_state || ''),
  };

  const cam = isRecord(raw.camera_chain) ? raw.camera_chain : {};
  shot.camera_chain = {
    movement_id: cleanLine(cam.movement_id || ''),
    variant_id: cleanLine(cam.variant_id || ''),
    position: cleanLine(cam.position || ''),
    movement: cleanLine(cam.movement || ''),
    direction: cleanLine(cam.direction || ''),
    speed: cleanLine(cam.speed || '').toLowerCase(),
    amplitude: cleanLine(cam.amplitude || '').toLowerCase(),
    subject_followed: cleanLine(cam.subject_followed || ''),
    secondary_movement_id: cleanLine(cam.secondary_movement_id || ''),
    secondary_variant_id: cleanLine(cam.secondary_variant_id || ''),
    secondary_movement: cleanLine(cam.secondary_movement || ''),
    secondary_direction: cleanLine(cam.secondary_direction || ''),
    focus: cleanLine(cam.focus || ''),
    depth_of_field: cleanLine(cam.depth_of_field || ''),
  };

  const env = isRecord(raw.environment_feedback) ? raw.environment_feedback : {};
  const effs = [];
  for (const eff of (Array.isArray(env.effects) ? env.effects : [])) {
    if (!isRecord(eff)) continue;
    const item = {
      trigger: cleanLine(eff.trigger || ''),
      effect: cleanLine(eff.effect || ''),
      motion: cleanLine(eff.motion || ''),
      response: cleanLine(eff.response || ''),
    };
    if (Object.values(item).some(Boolean)) effs.push(item);
  }
  shot.environment_feedback = {
    physical_response: cleanLine(env.physical_response || ''),
    effects: effs,
  };

  const light = isRecord(raw.lighting) ? raw.lighting : {};
  shot.lighting = {
    lighting: cleanLine(light.lighting || ''),
    light_direction: cleanLine(light.light_direction || ''),
    colour_contrast: cleanLine(light.colour_contrast || ''),
    reflections: cleanLine(light.reflections || ''),
    atmosphere: cleanLine(light.atmosphere || ''),
    materials: cleanLine(light.materials || ''),
  };

  const cont = isRecord(raw.continuity) ? raw.continuity : {};
  shot.continuity = {
    continuity: cleanLine(cont.continuity || ''),
    recovery: cleanLine(cont.recovery || ''),
  };

  const dlgs = [];
  for (const d of (Array.isArray(raw.dialogue) ? raw.dialogue : [])) {
    if (!isRecord(d)) continue;
    const item = normalizeDialogueItem(d);
    if (item.text) dlgs.push(item);
  }
  shot.dialogue = dlgs;
  shot.scene_sound = cleanLine(raw.scene_sound || '');
  return shot;
}

export function normalizePromptSpec(spec) {
  if (!isRecord(spec)) return createEmptyPromptSpec();
  const out = createEmptyPromptSpec({ advanced: Boolean(spec.advanced) });
  const mode = cleanLine(spec.mode || 'auto').toLowerCase();
  out.mode = MODE_ENUM.includes(mode) ? mode : 'auto';
  out.task_types = (Array.isArray(spec.task_types) ? spec.task_types : []).map(cleanLine).filter(Boolean);

  const defs = [];
  for (const item of (Array.isArray(spec.subject_definitions) ? spec.subject_definitions : [])) {
    if (!isRecord(item)) continue;
    const sources = [];
    for (const src of (Array.isArray(item.sources) ? item.sources : [])) {
      if (!isRecord(src)) continue;
      const slot = normalizeSlot(src.slot || '');
      if (slot) sources.push({ slot, role: normalizeRole(src.role || '') });
    }
    const target = cleanLine(item.target || '');
    const desc = cleanLine(item.description || '').replace(/^is\s+/i, '').trim();
    if (target || desc) defs.push({ target, description: desc, sources });
  }
  out.subject_definitions = defs;
  out.summary = cleanLine(spec.summary || '');

  const rets = [];
  for (const item of (Array.isArray(spec.retention_analysis) ? spec.retention_analysis : [])) {
    if (!isRecord(item)) continue;
    const shots = [...new Set((Array.isArray(item.shots) ? item.shots : []).filter((n) => Number.isInteger(n) && n >= 1))].sort((a, b) => a - b);
    rets.push({
      target: cleanLine(item.target || ''),
      shots,
      scope: cleanLine(item.scope || ''),
      relationship: cleanLine(item.relationship || ''),
      detail: cleanLine(item.detail || ''),
    });
  }
  out.retention_analysis = rets;

  out.alignment = (Array.isArray(spec.alignment) ? spec.alignment : []).map(cleanLine).filter(Boolean);
  out.style = cleanLine(spec.style || '');
  const rawShots = Array.isArray(spec.shots) ? spec.shots : [];
  out.shots = rawShots.length ? rawShots.map((s, i) => normalizeShot(s, i + 1)) : [emptyShot(1)];
  out.overall_soundscape = normalizeNa(spec.overall_soundscape || '');
  out.non_diegetic_music = normalizeNa(spec.non_diegetic_music || '');
  return out;
}

function checkKeys(obj, allowed, path) {
  const extra = Object.keys(obj).filter((k) => !allowed.has(k)).sort();
  if (extra.length) throw new Error(`${path} has unknown key(s): ${extra.join(', ')}`);
}

function checkCatalogId(value, path) {
  if (value === undefined || value === null) return;
  if (typeof value !== 'string') throw new Error(`${path} must be a string`);
  if (value.trim().length > 64) throw new Error(`${path} must be at most 64 characters`);
}

export function validatePromptSpec(spec, { strictKeys = true } = {}) {
  if (!isRecord(spec)) throw new Error('prompt_spec must be a JSON object');
  if (typeof spec.version !== 'number' || !Number.isInteger(spec.version) || spec.version !== 1) {
    throw new Error('prompt_spec.version must be 1');
  }
  if (strictKeys) checkKeys(spec, TOP_KEYS, 'prompt_spec');
  if ('advanced' in spec && typeof spec.advanced !== 'boolean') {
    throw new Error('prompt_spec.advanced must be a boolean');
  }
  const mode = spec.mode ?? 'auto';
  if (typeof mode !== 'string' || !MODE_ENUM.includes(mode.toLowerCase())) {
    throw new Error(`prompt_spec.mode must be one of ${MODE_ENUM.join(', ')}`);
  }
  if ('subject_definitions' in spec) {
    if (!Array.isArray(spec.subject_definitions)) throw new Error('prompt_spec.subject_definitions must be a list');
    spec.subject_definitions.forEach((item, i) => {
      if (!isRecord(item)) throw new Error(`prompt_spec.subject_definitions[${i}] must be an object`);
      if (strictKeys) checkKeys(item, SUBJECT_DEF_KEYS, `prompt_spec.subject_definitions[${i}]`);
      if ('sources' in item) {
        if (!Array.isArray(item.sources)) throw new Error(`prompt_spec.subject_definitions[${i}].sources must be a list`);
        item.sources.forEach((src, j) => {
          if (!isRecord(src)) throw new Error(`prompt_spec.subject_definitions[${i}].sources[${j}] must be an object`);
          if (strictKeys) checkKeys(src, SOURCE_KEYS, `prompt_spec.subject_definitions[${i}].sources[${j}]`);
        });
      }
    });
  }
  if ('retention_analysis' in spec) {
    if (!Array.isArray(spec.retention_analysis)) throw new Error('prompt_spec.retention_analysis must be a list');
    spec.retention_analysis.forEach((item, i) => {
      if (!isRecord(item)) throw new Error(`prompt_spec.retention_analysis[${i}] must be an object`);
      if (strictKeys) checkKeys(item, RETENTION_KEYS, `prompt_spec.retention_analysis[${i}]`);
    });
  }

  if (!Array.isArray(spec.shots) || !spec.shots.length) {
    throw new Error('prompt_spec.shots must be a non-empty list');
  }
  let prevMs = -1;
  spec.shots.forEach((rawShot, i) => {
    const sp = `prompt_spec.shots[${i}]`;
    if (!isRecord(rawShot)) throw new Error(`${sp} must be an object`);
    if (strictKeys) checkKeys(rawShot, SHOT_KEYS, sp);
    const startMs = rawShot.start_ms ?? 0;
    if (typeof startMs !== 'number' || !Number.isInteger(startMs) || startMs < 0) {
      throw new Error(`${sp}.start_ms must be a non-negative integer`);
    }
    if (i === 0 && startMs !== 0) throw new Error('prompt_spec.shots[0].start_ms must be 0');
    if (i > 0 && startMs <= prevMs) throw new Error(`${sp}.start_ms must strictly increase`);
    prevMs = startMs;
    const trans = rawShot.transition ?? '';
    if (typeof trans !== 'string' || !TRANSITION_ENUM.includes(trans.trim().toLowerCase())) {
      throw new Error(`${sp}.transition must be '', 'cut', or 'continue'`);
    }
    for (const [fieldName, allowed] of [
      ['composition', COMP_KEYS],
      ['subject_state', STATE_KEYS],
      ['action_chain', ACTION_KEYS],
      ['camera_chain', CAMERA_KEYS],
      ['environment_feedback', ENV_KEYS],
      ['lighting', LIGHTING_KEYS],
      ['continuity', CONTINUITY_KEYS],
    ]) {
      const sub = rawShot[fieldName];
      if (sub !== undefined && sub !== null) {
        if (!isRecord(sub)) throw new Error(`${sp}.${fieldName} must be an object`);
        if (strictKeys) checkKeys(sub, allowed, `${sp}.${fieldName}`);
      }
    }
    const comp = rawShot.composition ?? {};
    checkCatalogId(comp.framing_id, `${sp}.composition.framing_id`);
    const cam = rawShot.camera_chain ?? {};
    checkCatalogId(cam.movement_id, `${sp}.camera_chain.movement_id`);
    checkCatalogId(cam.variant_id, `${sp}.camera_chain.variant_id`);
    checkCatalogId(cam.secondary_movement_id, `${sp}.camera_chain.secondary_movement_id`);
    checkCatalogId(cam.secondary_variant_id, `${sp}.camera_chain.secondary_variant_id`);
    const spd = cam.speed ?? '';
    if (typeof spd !== 'string' || !SPEED_ENUM.includes(spd.trim().toLowerCase())) {
      throw new Error(`${sp}.camera_chain.speed must be one of slow, normal, fast or empty`);
    }
    const amp = cam.amplitude ?? '';
    if (typeof amp !== 'string' || !AMPLITUDE_ENUM.includes(amp.trim().toLowerCase())) {
      throw new Error(`${sp}.camera_chain.amplitude must be one of small, normal, large or empty`);
    }
    const env = rawShot.environment_feedback ?? {};
    if ('effects' in env) {
      if (!Array.isArray(env.effects)) throw new Error(`${sp}.environment_feedback.effects must be a list`);
      env.effects.forEach((eff, j) => {
        if (!isRecord(eff)) throw new Error(`${sp}.environment_feedback.effects[${j}] must be an object`);
        if (strictKeys) checkKeys(eff, EFFECT_KEYS, `${sp}.environment_feedback.effects[${j}]`);
      });
    }
    if ('dialogue' in rawShot) {
      if (!Array.isArray(rawShot.dialogue)) throw new Error(`${sp}.dialogue must be a list`);
      rawShot.dialogue.forEach((dlg, j) => {
        if (!isRecord(dlg)) throw new Error(`${sp}.dialogue[${j}] must be an object`);
        if (strictKeys) checkKeys(dlg, DIALOGUE_KEYS, `${sp}.dialogue[${j}]`);
      });
    }
  });
  return normalizePromptSpec(spec);
}

function formatDialogueLine(item) {
  const text = cleanLine(item.text || '');
  if (!text) return '';
  const norm = normalizeDialogueItem(item);
  let words = norm.text;
  if (norm.from_previous && !words.startsWith('<scenetrans>')) words = `<scenetrans>${words}`;
  if (norm.to_next && !words.endsWith('<scenetrans>')) words += '<scenetrans>';
  else if (norm.cutoff && !words.endsWith('<cutoff>')) words += '<cutoff>';
  const action = norm.voiceover ? 'says in an off-screen voiceover' : (norm.singing ? 'sings' : 'says');
  const lead = norm.identity ? `${norm.identity} ` : '';
  const deliv = norm.delivery ? `, ${norm.delivery},` : '';
  let spoken = `${lead}(${norm.speakers.join(',')})${deliv} ${action}: <d>[${norm.language}] ${words}</d>`;
  if (norm.voiceover) spoken += " while the corresponding on-screen characters' lips remain completely closed.";
  if (norm.from_previous || norm.to_next) spoken += ' The audio continues seamlessly across the cut.';
  return spoken;
}

function compileCameraMovement(cam) {
  let movement = cleanLine(cam.movement || '');
  let direction = cleanLine(cam.direction || '');
  const speed = cleanLine(cam.speed || '').toLowerCase();
  const amplitude = cleanLine(cam.amplitude || '').toLowerCase();
  const subject = cleanLine(cam.subject_followed || '');
  let secMove = cleanLine(cam.secondary_movement || '');
  let secDir = cleanLine(cam.secondary_direction || '');

  let moveLc = movement.toLowerCase();
  let secLc = secMove.toLowerCase();

  // Rule 3a: Static primary suppresses any secondary motion
  if (STATIC_MOVEMENTS.has(moveLc)) {
    let out = 'The camera remains static';
    if (subject) out += `, framing ${stripEndPunct(subject)}`;
    return `${out}.`;
  }

  // Rule 2: Orphan secondary movement promotes cleanly when primary is empty
  if (!movement && secMove) {
    movement = secMove;
    direction = secDir;
    moveLc = secLc;
    secMove = '';
    secDir = '';
    secLc = '';
    if (STATIC_MOVEMENTS.has(moveLc)) {
      let out = 'The camera remains static';
      if (subject) out += `, framing ${stripEndPunct(subject)}`;
      return `${out}.`;
    }
  }

  // Rule 3b: Suppress static secondary cleanly (lint flags both clash codes)
  if (STATIC_MOVEMENTS.has(secLc)) {
    secMove = '';
    secDir = '';
    secLc = '';
  }

  // Rule 1: Single-move fast path (orphan secondary_direction ignored; frozen clauseLower preserves byte parity)
  if (!secMove) {
    if (!(movement || direction || speed || amplitude || subject)) return '';
    let lead;
    if (movement) {
      if (Object.hasOwn(CAMERA_VERB_MAP, moveLc)) lead = `The camera ${CAMERA_VERB_MAP[moveLc]}`;
      else if (moveLc.startsWith('the camera ') || moveLc.startsWith('camera ')) lead = stripEndPunct(movement);
      else lead = `The camera moves with ${clauseLower(stripEndPunct(movement))}`;
    } else {
      lead = 'The camera moves';
    }

    const parts = [lead];
    if (direction) parts.push(`, ${clauseLower(stripEndPunct(direction))}`);
    if (speed && amplitude) parts.push(` at ${speed} speed with ${amplitude} amplitude`);
    else if (speed) parts.push(` at ${speed} speed`);
    else if (amplitude) parts.push(` with ${amplitude} amplitude`);
    if (subject && !direction.toLowerCase().includes(subject.toLowerCase())) {
      parts.push(`, following ${stripEndPunct(subject)}`);
    }
    return `${parts.join('')}.`;
  }

  // Rule 4: Feel-as-Primary + Spatial/Optical-as-Secondary auto-canonicalization
  if (FEEL_MOVEMENTS.has(moveLc) && !FEEL_MOVEMENTS.has(secLc)) {
    [movement, direction, secMove, secDir] = [secMove, secDir, movement, direction];
    [moveLc, secLc] = [secLc, moveLc];
  }

  let lead;
  if (Object.hasOwn(CAMERA_VERB_MAP, moveLc)) lead = `The camera ${CAMERA_VERB_MAP[moveLc]}`;
  else if (moveLc.startsWith('the camera ') || moveLc.startsWith('camera ')) lead = stripEndPunct(movement);
  else lead = `The camera moves with ${compoundClauseLower(stripEndPunct(movement))}`;

  const parts = [lead];
  if (direction) parts.push(`, ${compoundClauseLower(stripEndPunct(direction))}`);

  // Rule 6: Standard Primary + Feel Secondary
  if (FEEL_MOVEMENTS.has(secLc)) {
    const modPrefix = direction ? ',' : '';
    if (speed && amplitude) parts.push(`${modPrefix} at ${speed} speed with ${amplitude} amplitude`);
    else if (speed) parts.push(`${modPrefix} at ${speed} speed`);
    else if (amplitude) parts.push(`${modPrefix} with ${amplitude} amplitude`);
    if (secDir) parts.push(`, with ${compoundClauseLower(stripEndPunct(secDir))}`);
    else parts.push(`, ${CAMERA_PARTICIPLE_MAP[secLc]}`);
    if (subject && !direction.toLowerCase().includes(subject.toLowerCase()) && !secDir.toLowerCase().includes(subject.toLowerCase())) {
      parts.push(`, following ${stripEndPunct(subject)}`);
    }
    return `${parts.join('')}.`;
  }

  // Rule 5: Standard Primary + Standard/Roll Secondary
  const secPhrase = Object.hasOwn(CAMERA_PARTICIPLE_MAP, secLc)
    ? CAMERA_PARTICIPLE_MAP[secLc]
    : `while adding ${compoundClauseLower(stripEndPunct(secMove))}`;
  parts.push(direction ? `, ${secPhrase}` : ` ${secPhrase}`);
  if (secDir) parts.push(`, ${compoundClauseLower(stripEndPunct(secDir))}`);
  const modSep = secDir ? ', ' : ' ';
  if (speed && amplitude) parts.push(`${modSep}at ${speed} speed with ${amplitude} amplitude`);
  else if (speed) parts.push(`${modSep}at ${speed} speed`);
  else if (amplitude) parts.push(`${modSep}with ${amplitude} amplitude`);
  if (subject && !direction.toLowerCase().includes(subject.toLowerCase()) && !secDir.toLowerCase().includes(subject.toLowerCase())) {
    parts.push(`, following ${stripEndPunct(subject)}`);
  }
  return `${parts.join('')}.`;
}

function compileShot(shot, index, { advanced, isFullRef, clipStyle, carryMs }) {
  const num = index + 1;
  const parts = [];
  if (num === 1) {
    parts.push('[Shot 1]');
  } else {
    const clock = formatClockMs((shot.start_ms || 0) + carryMs);
    const trans = cleanLine(shot.transition || '').toLowerCase();
    if (trans === 'cut') parts.push(`[Shot ${num}] At ${clock}, the camera cuts to a new shot.`);
    else if (trans === 'continue') parts.push(`[Shot ${num}] At ${clock}, the view continues without a cut.`);
    else parts.push(`[Shot ${num}] At ${clock},`);
  }

  let shotStyle = cleanLine(shot.style || '');
  if (!shotStyle && num === 1 && !isFullRef && clipStyle) shotStyle = clipStyle;
  if (shotStyle) parts.push(sentence(shotStyle));

  const comp = shot.composition ?? {};
  const shotSize = cleanLine(comp.shot_size || '');
  const framing = cleanLine(comp.framing || '');
  if (shotSize && framing) {
    if (framing.toLowerCase().startsWith(shotSize.toLowerCase())) parts.push(sentence(framing));
    else parts.push(`${stripEndPunct(shotSize)}, ${clauseLower(stripEndPunct(framing))}.`);
  } else if (shotSize) {
    parts.push(sentence(shotSize));
  } else if (framing) {
    parts.push(sentence(framing));
  }

  const state = shot.subject_state ?? {};
  const stateOrder = advanced ? ['summary', 'posture', 'gaze', 'expression', 'hands', 'breathing'] : ['summary'];
  for (const key of stateOrder) {
    const val = sentence(state[key] || '');
    if (val) parts.push(val);
  }

  const act = shot.action_chain ?? {};
  if (advanced) {
    for (const key of ['initial_state', 'trigger', 'primary_action']) {
      const val = sentence(act[key] || '');
      if (val) parts.push(val);
    }
    for (const extra of (act.additional_actions ?? [])) {
      const val = sentence(extra);
      if (val) parts.push(val);
    }
    for (const key of ['displacement', 'contact_or_reaction', 'final_state']) {
      const val = sentence(act[key] || '');
      if (val) parts.push(val);
    }
  } else {
    const val = sentence(act.primary_action || '');
    if (val) parts.push(val);
    for (const extra of (act.additional_actions ?? [])) {
      const ev = sentence(extra);
      if (ev) parts.push(ev);
    }
  }

  const cam = shot.camera_chain ?? {};
  const pos = sentence(cam.position || '');
  if (pos) parts.push(pos);
  const moveLine = compileCameraMovement(cam);
  if (moveLine) parts.push(moveLine);
  const focus = sentence(cam.focus || '');
  if (focus) parts.push(focus);
  const dof = sentence(cam.depth_of_field || '');
  if (dof) parts.push(dof);

  if (advanced) {
    const env = shot.environment_feedback ?? {};
    const phys = sentence(env.physical_response || '');
    if (phys) parts.push(phys);
    for (const eff of (env.effects ?? [])) {
      const clauses = ['trigger', 'effect', 'motion', 'response']
        .map((k) => stripEndPunct(eff[k] || ''))
        .filter(Boolean);
      if (clauses.length) {
        const joined = clauses.length > 1
          ? `${clauses[0]}, ${clauses.slice(1).map(clauseLower).join(', ')}`
          : clauses[0];
        parts.push(`${joined}.`);
      }
    }
  }

  const light = shot.lighting ?? {};
  const lightOrder = advanced
    ? ['lighting', 'light_direction', 'colour_contrast', 'reflections', 'atmosphere', 'materials']
    : ['lighting'];
  for (const key of lightOrder) {
    const val = sentence(light[key] || '');
    if (val) parts.push(val);
  }

  if (advanced) {
    const cont = shot.continuity ?? {};
    for (const key of ['continuity', 'recovery']) {
      const val = sentence(cont[key] || '');
      if (val) parts.push(val);
    }
  }

  for (const dlg of (shot.dialogue ?? [])) {
    const line = formatDialogueLine(dlg);
    if (line) parts.push(line);
  }

  const sound = sentence(shot.scene_sound || '');
  if (sound) parts.push(sound);

  return parts.join(' ').trim();
}

export function compilePromptSpec(spec, { carryMs = 0 } = {}) {
  const norm = normalizePromptSpec(spec);
  const advanced = Boolean(norm.advanced);

  const defLines = [];
  for (const item of norm.subject_definitions) {
    const target = cleanLine(item.target || '');
    let desc = cleanLine(item.description || '');
    if (!(target && desc)) continue;
    desc = desc.replace(/^is\s+/i, '').trim();
    const srcParts = [];
    for (const src of (item.sources ?? [])) {
      const slot = normalizeSlot(src.slot || '');
      const role = normalizeRole(src.role || '');
      if (!slot) continue;
      srcParts.push(role ? `; ${role} reference: @${slot}` : `; reference: @${slot}`);
    }
    defLines.push(`${target} is ${desc}${srcParts.join('')}`);
  }

  const tasks = norm.task_types.map(cleanLine).filter(Boolean);
  const summaryBody = cleanLine(norm.summary);
  let summaryLine = '';
  if (tasks.length || summaryBody) {
    const prefix = tasks.length ? `[${tasks.join(' + ')}] ` : '';
    summaryLine = `${prefix}${summaryBody}`.trim();
  }

  const retLines = [];
  for (const item of norm.retention_analysis) {
    const target = cleanLine(item.target || '');
    const rel = cleanLine(item.relationship || '');
    if (!(target && rel)) continue;
    const shotNums = [...new Set((item.shots ?? []).filter((n) => Number.isInteger(n) && n >= 1))].sort((a, b) => a - b);
    const scope = cleanLine(item.scope || '');
    const detail = cleanLine(item.detail || '');
    const shotsStr = shotNums.map((n) => `[Shot ${n}]`).join(', ');
    let where = scope;
    if (shotsStr) {
      where = `${target.startsWith('<Subject ') ? 'appears in ' : ''}${shotsStr}${scope ? ` ${scope}` : ''}`.trim();
    }
    const wherePart = where ? ` (${where})` : '';
    const detailPart = detail ? ` - ${detail}` : '';
    retLines.push(`${target}${wherePart}: ${rel}${detailPart}`);
  }

  const isFullRef = norm.mode === 'full_ref'
    ? true
    : (norm.mode === 'base' ? false : Boolean(defLines.length || summaryLine || retLines.length));

  const visualKey = isFullRef ? 'detailed_description' : 'integrated_multimodal_description';
  const clipStyle = cleanLine(norm.style);

  const shotLines = norm.shots.map((s, i) => compileShot(s, i, { advanced, isFullRef, clipStyle, carryMs }));
  const visualParts = [];
  if (isFullRef && clipStyle) visualParts.push(sentence(clipStyle));
  visualParts.push(...shotLines);

  const sections = [];
  if (norm.alignment.length) sections.push(norm.alignment.join('\n'));
  if (defLines.length) sections.push(`subject_definitions:\n${defLines.join('\n')}`);
  if (isFullRef && summaryLine) sections.push(`summary:\n${summaryLine}`);
  if (retLines.length) sections.push(`retention_analysis:\n${retLines.join('\n')}`);
  sections.push(`${visualKey}:\n${visualParts.join('\n')}`);
  sections.push(`overall_soundscape:\n${cleanLine(norm.overall_soundscape) || 'N/A'}`);
  sections.push(`non_diegetic_music:\n${cleanLine(norm.non_diegetic_music) || 'N/A'}`);
  return sections.join('\n\n');
}

function fxNegated(text, start) {
  const before = text.slice(0, start);
  let boundary = 0;
  FX_CLAUSE_BREAK.lastIndex = 0;
  let m;
  while ((m = FX_CLAUSE_BREAK.exec(before)) !== null) {
    boundary = m.index + m[0].length;
  }
  const prefix = before.slice(boundary).replace(/\s+/g, ' ');
  FX_NEGATION.lastIndex = 0;
  let neg = null;
  while ((m = FX_NEGATION.exec(prefix)) !== null) neg = m;
  if (!neg) return false;
  const between = prefix.slice(neg.index + neg[0].length).trim();
  if (FX_CONTRAST.test(between)) return false;
  if (!between.includes(',')) return (between.match(/[\w-]+/g) ?? []).length <= 6;
  if (FX_FINITE_VERB.test(between)) return false;
  const items = between.split(/,|\band\b|\bor\b/i).map((p) => p.trim()).filter(Boolean);
  if (!items.length) return false;
  if (neg[0].trim().toLowerCase() === 'no' && FX_NONVISUAL_NO.test(items[0])) return false;
  return items.every((item) => (item.match(/[\w-]+/g) ?? []).length <= 6);
}

function fxHits(text) {
  const found = new Map();
  for (const [token, pattern] of SCREEN_FX_PATTERNS) {
    pattern.lastIndex = 0;
    let m;
    while ((m = pattern.exec(text)) !== null) {
      if (fxNegated(text, m.index)) continue;
      if (token === 'crackle') {
        const win = text.slice(Math.max(0, m.index - 28), Math.min(text.length, m.index + m[0].length + 28));
        if (DIEGETIC_CRACKLE.test(win)) continue;
      }
      if (!found.has(token)) found.set(token, m[0]);
      break;
    }
  }
  return found;
}

function iterLeafStrings(spec) {
  const out = [
    [null, 'style', spec.style || ''],
    [null, 'summary', spec.summary || ''],
    [null, 'overall_soundscape', spec.overall_soundscape || ''],
    [null, 'non_diegetic_music', spec.non_diegetic_music || ''],
  ];
  (spec.shots ?? []).forEach((shot, i) => {
    const shotNum = i + 1;
    const prefix = `shots[${i}]`;
    out.push([shotNum, `${prefix}.style`, shot.style || '']);
    out.push([shotNum, `${prefix}.scene_sound`, shot.scene_sound || '']);
    for (const grp of ['composition', 'subject_state', 'camera_chain', 'lighting', 'continuity']) {
      for (const [k, v] of Object.entries(shot[grp] ?? {})) {
        if (k === 'framing_id' || k === 'movement_id' || k === 'variant_id' || k === 'secondary_movement_id' || k === 'secondary_variant_id') continue;
        out.push([shotNum, `${prefix}.${grp}.${k}`, v || '']);
      }
    }
    const act = shot.action_chain ?? {};
    for (const k of ['initial_state', 'trigger', 'primary_action', 'displacement', 'contact_or_reaction', 'final_state']) {
      out.push([shotNum, `${prefix}.action_chain.${k}`, act[k] || '']);
    }
    (act.additional_actions ?? []).forEach((extra, j) => {
      out.push([shotNum, `${prefix}.action_chain.additional_actions[${j}]`, extra || '']);
    });
    const env = shot.environment_feedback ?? {};
    out.push([shotNum, `${prefix}.environment_feedback.physical_response`, env.physical_response || '']);
    (env.effects ?? []).forEach((eff, j) => {
      for (const k of ['trigger', 'effect', 'motion', 'response']) {
        out.push([shotNum, `${prefix}.environment_feedback.effects[${j}].${k}`, eff[k] || '']);
      }
    });
    (shot.dialogue ?? []).forEach((dlg, j) => {
      out.push([shotNum, `${prefix}.dialogue[${j}].identity`, dlg.identity || '']);
      out.push([shotNum, `${prefix}.dialogue[${j}].delivery`, dlg.delivery || '']);
      out.push([shotNum, `${prefix}.dialogue[${j}].text`, dlg.text || '']);
    });
  });
  return out;
}

function iterNonCameraStrings(spec) {
  const out = [[null, 'style', spec.style || '']];
  (spec.subject_definitions ?? []).forEach((item, i) => {
    out.push([null, `subject_definitions[${i}].description`, item?.description || '']);
  });
  (spec.retention_analysis ?? []).forEach((item, i) => {
    out.push([null, `retention_analysis[${i}].detail`, item?.detail || '']);
  });
  out.push([null, 'overall_soundscape', spec.overall_soundscape || '']);
  out.push([null, 'non_diegetic_music', spec.non_diegetic_music || '']);
  (spec.shots ?? []).forEach((shot, i) => {
    const shotNum = i + 1;
    const prefix = `shots[${i}]`;
    out.push([shotNum, `${prefix}.style`, shot.style || '']);
    const state = shot.subject_state ?? {};
    for (const k of ['summary', 'gaze', 'expression', 'breathing', 'posture', 'hands']) {
      out.push([shotNum, `${prefix}.subject_state.${k}`, state[k] || '']);
    }
    const act = shot.action_chain ?? {};
    for (const k of ['initial_state', 'trigger', 'primary_action']) {
      out.push([shotNum, `${prefix}.action_chain.${k}`, act[k] || '']);
    }
    (act.additional_actions ?? []).forEach((extra, j) => {
      out.push([shotNum, `${prefix}.action_chain.additional_actions[${j}]`, extra || '']);
    });
    for (const k of ['displacement', 'contact_or_reaction', 'final_state']) {
      out.push([shotNum, `${prefix}.action_chain.${k}`, act[k] || '']);
    }
    const env = shot.environment_feedback ?? {};
    out.push([shotNum, `${prefix}.environment_feedback.physical_response`, env.physical_response || '']);
    (env.effects ?? []).forEach((eff, j) => {
      for (const k of ['trigger', 'effect', 'motion', 'response']) {
        out.push([shotNum, `${prefix}.environment_feedback.effects[${j}].${k}`, eff[k] || '']);
      }
    });
    const light = shot.lighting ?? {};
    for (const k of ['lighting', 'light_direction', 'colour_contrast', 'reflections', 'atmosphere', 'materials']) {
      out.push([shotNum, `${prefix}.lighting.${k}`, light[k] || '']);
    }
    const cont = shot.continuity ?? {};
    for (const k of ['continuity', 'recovery']) {
      out.push([shotNum, `${prefix}.continuity.${k}`, cont[k] || '']);
    }
    out.push([shotNum, `${prefix}.scene_sound`, shot.scene_sound || '']);
  });
  return out;
}

const TOP_LEVEL_PATH_LABELS = {
  style: 'Clip style',
  summary: 'Summary',
  overall_soundscape: 'Soundscape',
  non_diegetic_music: 'Background music',
};

const SHOT_PATH_LABELS = {
  style: 'Style',
  scene_sound: 'Scene sound',
  'composition.shot_size': 'Shot size',
  'composition.framing': 'Composition',
  'camera_chain.position': 'Camera position',
  'camera_chain.movement': 'Camera movement',
  'camera_chain.direction': 'Camera direction',
  'camera_chain.secondary_movement': 'Secondary movement',
  'camera_chain.secondary_direction': 'Secondary direction',
  'camera_chain.speed': 'Camera speed',
  'camera_chain.amplitude': 'Camera amplitude',
  'camera_chain.subject_followed': 'Camera subject',
  'camera_chain.focus': 'Focus',
  'camera_chain.depth_of_field': 'Depth of field',
  'subject_state.summary': 'Subject / Scene',
  'subject_state.gaze': 'Gaze',
  'subject_state.expression': 'Expression',
  'subject_state.breathing': 'Breathing',
  'subject_state.posture': 'Posture',
  'subject_state.hands': 'Hands',
  'action_chain.initial_state': 'Initial state',
  'action_chain.trigger': 'Trigger',
  'action_chain.primary_action': 'Main Action',
  'action_chain.displacement': 'Displacement / momentum',
  'action_chain.contact_or_reaction': 'Contact or reaction',
  'action_chain.final_state': 'Final state',
  'environment_feedback.physical_response': 'Physical response',
  'lighting.lighting': 'Lighting',
  'lighting.light_direction': 'Light direction',
  'lighting.colour_contrast': 'Colour and contrast',
  'lighting.reflections': 'Reflections',
  'lighting.atmosphere': 'Atmosphere',
  'lighting.materials': 'Materials',
  'continuity.continuity': 'Continuity',
  'continuity.recovery': 'Recovery',
};

export function formatPromptSpecPath(path, spec = null) {
  if (!path || typeof path !== 'string') return 'Prompt';
  if (Object.hasOwn(TOP_LEVEL_PATH_LABELS, path)) return TOP_LEVEL_PATH_LABELS[path];

  const subMatch = /^subject_definitions\[(\d+)\]\.description$/.exec(path);
  if (subMatch) {
    const idx = Number(subMatch[1]);
    const target = spec?.subject_definitions?.[idx]?.target;
    return target
      ? `Subjects & references · ${target} description`
      : `Subjects & references · Subject ${idx + 1} description`;
  }

  const retMatch = /^retention_analysis\[(\d+)\]\.detail$/.exec(path);
  if (retMatch) {
    const idx = Number(retMatch[1]);
    const target = spec?.retention_analysis?.[idx]?.target;
    return target
      ? `Reference retention · ${target} details`
      : `Reference retention · Entry ${idx + 1} details`;
  }

  const shotMatch = /^shots\[(\d+)\]\.(.+)$/.exec(path);
  if (shotMatch) {
    const shotNum = Number(shotMatch[1]) + 1;
    const rest = shotMatch[2];
    if (Object.hasOwn(SHOT_PATH_LABELS, rest)) {
      return `Shot ${shotNum} · ${SHOT_PATH_LABELS[rest]}`;
    }
    const extraAct = /^action_chain\.additional_actions\[(\d+)\]$/.exec(rest);
    if (extraAct) {
      return `Shot ${shotNum} · Action ${Number(extraAct[1]) + 2}`;
    }
    const effMatch = /^environment_feedback\.effects\[(\d+)\]\.(trigger|effect|motion|response)$/.exec(rest);
    if (effMatch) {
      const effNum = Number(effMatch[1]) + 1;
      const suffix = effMatch[2] === 'effect' ? `Effect ${effNum}` : `Effect ${effNum} ${effMatch[2]}`;
      return `Shot ${shotNum} · ${suffix}`;
    }
    const dlgMatch = /^dialogue\[(\d+)\]\.(identity|delivery|text)$/.exec(rest);
    if (dlgMatch) {
      const dlgNum = Number(dlgMatch[1]) + 1;
      const part = dlgMatch[2] === 'identity' ? 'speaker' : dlgMatch[2] === 'text' ? 'words' : 'delivery';
      return `Shot ${shotNum} · Dialogue ${dlgNum} ${part}`;
    }
    return `Shot ${shotNum}`;
  }

  return path;
}

export function lintPromptSpec(spec, { allowedContext = '', sharedPrompt = '' } = {}) {
  const norm = normalizePromptSpec(spec);
  const warnings = [];

  if (norm.summary) {
    const m = SUMMARY_CAMERA_RE.exec(norm.summary);
    if (m) {
      warnings.push({
        code: 'summary_camera_leak',
        severity: 'warning',
        shot: null,
        path: 'summary',
        message: `Summary contains camera framing/movement phrasing ('${m[0]}'); keep summary camera-free so shot camera edits never contradict it.`,
      });
    }
  }

  norm.shots.forEach((shot, i) => {
    const shotNum = i + 1;
    const comp = shot.composition;
    const cam = shot.camera_chain;

    const lowFraming = LOW_FRAMING_IDS.has(comp.framing_id) || LOW_FRAMING_RE.test(comp.framing);
    const highFraming = HIGH_FRAMING_IDS.has(comp.framing_id) || HIGH_FRAMING_RE.test(comp.framing);
    const highPos = HIGH_POSITION_RE.test(cam.position);
    const lowPos = LOW_POSITION_RE.test(cam.position);
    if (lowFraming && highPos) {
      warnings.push({
        code: 'camera_height_clash',
        severity: 'warning',
        shot: shotNum,
        path: `shots[${i}].camera_chain.position`,
        message: `Shot ${shotNum} framing implies a low angle ('${comp.framing || comp.framing_id}'), but Camera position specifies an elevated/aerial placement ('${cam.position}').`,
      });
    } else if (highFraming && lowPos) {
      warnings.push({
        code: 'camera_height_clash',
        severity: 'warning',
        shot: shotNum,
        path: `shots[${i}].camera_chain.position`,
        message: `Shot ${shotNum} framing implies a high/overhead angle ('${comp.framing || comp.framing_id}'), but Camera position specifies a low/ground placement ('${cam.position}').`,
      });
    }

    const dof = cam.depth_of_field;
    const focus = cam.focus;
    if ((DEEP_DOF_RE.test(dof) && SHALLOW_FOCUS_RE.test(focus)) || (SHALLOW_DOF_RE.test(dof) && DEEP_FOCUS_RE.test(focus))) {
      warnings.push({
        code: 'dof_focus_clash',
        severity: 'warning',
        shot: shotNum,
        path: `shots[${i}].camera_chain.depth_of_field`,
        message: `Shot ${shotNum} Depth of field ('${dof}') conflicts with Focus ('${focus}').`,
      });
    }

    const primaryIsStatic = STATIC_MOVEMENTS.has(cam.movement.toLowerCase());
    const secIsStatic = STATIC_MOVEMENTS.has(cam.secondary_movement.toLowerCase());
    const hasPrimary = Boolean(cam.movement_id || cam.movement);
    const hasSecondary = Boolean(cam.secondary_movement_id || cam.secondary_movement);
    if (primaryIsStatic && (
      cam.direction || cam.speed || cam.amplitude
      || cam.secondary_movement || cam.secondary_movement_id || cam.secondary_direction
    )) {
      warnings.push({
        code: 'static_camera_motion_clash',
        severity: 'warning',
        shot: shotNum,
        path: `shots[${i}].camera_chain.movement`,
        message: `Shot ${shotNum} uses static camera ('${cam.movement}') while motion direction/speed/amplitude is also set.`,
      });
    } else if (secIsStatic && hasPrimary && !primaryIsStatic) {
      warnings.push({
        code: 'static_camera_motion_clash',
        severity: 'warning',
        shot: shotNum,
        path: `shots[${i}].camera_chain.movement`,
        message: `Shot ${shotNum} pairs moving camera ('${cam.movement || cam.movement_id}') with static secondary movement ('${cam.secondary_movement}').`,
      });
    }

    if (hasPrimary && hasSecondary && !primaryIsStatic) {
      const priKey = cam.movement_id || cam.movement;
      const secKey = cam.secondary_movement_id || cam.secondary_movement;
      const compat = canCombineMovements(priKey, secKey);
      if (!compat.ok) {
        const secLbl = cam.secondary_movement || cam.secondary_movement_id;
        const priLbl = cam.movement || cam.movement_id;
        warnings.push({
          code: 'camera_axis_clash',
          severity: 'warning',
          shot: shotNum,
          path: `shots[${i}].camera_chain.secondary_movement`,
          message: `Shot ${shotNum} secondary camera movement ('${secLbl}') conflicts with primary movement ('${priLbl}'): ${compat.reason}.`,
        });
      }
    }
  });

  const allowedFx = new Set(fxHits(allowedContext || '').keys());
  const seenFx = new Set();
  for (const [shotNum, path, text] of iterLeafStrings(norm)) {
    if (!text) continue;
    for (const [token, matched] of fxHits(text).entries()) {
      const key = `${path}::${token}`;
      if (allowedFx.has(token) || seenFx.has(key)) continue;
      seenFx.add(key);
      const label = formatPromptSpecPath(path, norm);
      warnings.push({
        code: 'unsolicited_screen_fx',
        severity: 'warning',
        shot: shotNum,
        path,
        token,
        match: matched,
        message: `${label} — Avoid '${matched}' here so the render stays clean without unintended vignette, grain, or overlays.`,
      });
    }
  }

  const definedSubjects = new Set(
    norm.subject_definitions
      .map((d) => d.target)
      .filter((t) => typeof t === 'string' && t.startsWith('<Subject ')),
  );
  for (const m of (sharedPrompt || '').matchAll(SUBJECT_TAG_RE)) definedSubjects.add(m[0]);
  const seenUnbound = new Set();
  for (const [shotNum, path, text] of iterLeafStrings(norm)) {
    if (!text) continue;
    for (const m of text.matchAll(SUBJECT_TAG_RE)) {
      const tag = m[0];
      const key = `${path}::${tag}`;
      if (!definedSubjects.has(tag) && !seenUnbound.has(key)) {
        seenUnbound.add(key);
        const label = formatPromptSpecPath(path, norm);
        warnings.push({
          code: 'unbound_subject_ref',
          severity: 'warning',
          shot: shotNum,
          path,
          subject: tag,
          message: `${label} — ${tag} is not defined yet. Add it in Subjects & references or the shared timeline prompt.`,
        });
      }
    }
  }

  const seenCameraLeak = new Set();
  for (const [shotNum, path, text] of iterNonCameraStrings(norm)) {
    if (!text || seenCameraLeak.has(path)) continue;
    const m = NON_CAMERA_FIELD_CAMERA_RE.exec(text);
    if (!m) continue;
    seenCameraLeak.add(path);
    const matched = m[0];
    const label = formatPromptSpecPath(path, norm);
    warnings.push({
      code: 'non_camera_field_camera_leak',
      severity: 'warning',
      shot: shotNum,
      path,
      match: matched,
      message: `${label} — Move camera or lens wording ('${matched}') to Camera so camera edits stay consistent.`,
    });
  }

  return warnings;
}

function coerceEnumCue(val, enumVals, aliases, label, notes) {
  const clean = cleanLine(val).toLowerCase();
  if (!clean) return '';
  if (enumVals.includes(clean)) return clean;
  for (const [k, target] of Object.entries(aliases)) {
    if (clean.includes(k)) return target;
  }
  notes.push(`Ignored non-canonical ${label} value '${val}' during conversion.`);
  return '';
}

function parseDialogueString(text) {
  const raw = cleanLine(text);
  if (!raw) return null;
  SPEECH_RE.lastIndex = 0;
  const m = SPEECH_RE.exec(raw);
  if (!m) return null;
  const identity = cleanLine(m[1] || '');
  const speakers = m[2].split(',').map((s) => s.trim().toUpperCase()).filter(Boolean);
  const delivery = cleanLine(m[3] || '').replace(/\.+$/, '');
  const verb = m[4].toLowerCase();
  const language = cleanLine(m[5] || 'English') || 'English';
  let words = m[6].trim();
  const fromPrev = words.startsWith('<scenetrans>');
  if (fromPrev) words = words.slice('<scenetrans>'.length).trimStart();
  const toNext = words.endsWith('<scenetrans>');
  if (toNext) words = words.slice(0, -'<scenetrans>'.length).trimEnd();
  const cutoff = !toNext && words.endsWith('<cutoff>');
  if (cutoff) words = words.slice(0, -'<cutoff>'.length).trimEnd();
  return {
    speakers: speakers.length ? speakers : ['S1'],
    identity,
    language,
    text: words,
    delivery,
    voiceover: verb.includes('voiceover'),
    singing: verb === 'sings',
    from_previous: fromPrev,
    to_next: toNext,
    cutoff,
  };
}

function dialogueSpansOf(text) {
  const spans = [];
  DIALOGUE_TAG_RE.lastIndex = 0;
  let m;
  while ((m = DIALOGUE_TAG_RE.exec(text)) !== null) spans.push([m.index, m.index + m[0].length]);
  return spans;
}

const insideSpans = (pos, spans) => spans.some(([a, b]) => pos >= a && pos < b);

function splitRawSections(source) {
  const spans = dialogueSpansOf(source);
  const headers = [];
  HEADER_RE.lastIndex = 0;
  let m;
  while ((m = HEADER_RE.exec(source)) !== null) {
    if (!insideSpans(m.index, spans)) headers.push([m.index, m.index + m[0].length, m[1]]);
  }
  if (!headers.some(([, , name]) => SECTION_NAME_SET.has(name))) return null;
  const counts = {};
  for (const [, , name] of headers) counts[name] = (counts[name] || 0) + 1;
  const out = [];
  if (source.slice(0, headers[0][0]).trim()) out.push(['alignment', source.slice(0, headers[0][0]).trim()]);
  headers.forEach(([start, end, name], i) => {
    const nextStart = i + 1 < headers.length ? headers[i + 1][0] : source.length;
    const key = SECTION_NAME_SET.has(name) && counts[name] === 1 ? name : 'existing';
    const body = key !== 'existing' ? source.slice(end, nextStart).trim() : source.slice(start, nextStart).trim();
    out.push([key, body]);
  });
  return out;
}

function parseShotBlock(body, shotNum, { carryMs, notes, droppedNarratives, unparsedProseShots }) {
  const shot = emptyShot(shotNum);
  let rest = body.trim();
  if (shotNum > 1) {
    const cm = CLOCK_RE.exec(rest);
    if (cm) {
      const nativeMs = (Number(cm[1]) * 60 + Number(cm[2])) * 1000 + Number(cm[3]);
      shot.start_ms = Math.max(0, nativeMs - carryMs);
      rest = rest.slice(cm[0].length).trimStart();
    }
    if (CUT_TRANS_RE.test(rest)) {
      shot.transition = 'cut';
      rest = rest.replace(CUT_TRANS_RE, '').trimStart();
    } else if (CONT_TRANS_RE.test(rest)) {
      shot.transition = 'continue';
      rest = rest.replace(CONT_TRANS_RE, '').trimStart();
    }
  } else {
    rest = rest.replace(CLOCK_RE, '').trimStart();
  }

  const spans = dialogueSpansOf(rest);
  const cueHits = [];
  for (const [key, pat] of CUE_PATTERNS) {
    pat.lastIndex = 0;
    let m;
    while ((m = pat.exec(rest)) !== null) {
      if (insideSpans(m.index, spans)) continue;
      cueHits.push([m.index, m.index + m[0].length, key, m[1] ? Number(m[1]) : null]);
    }
  }
  cueHits.sort((a, b) => a[0] - b[0]);

  let leadingNarrative = (cueHits.length ? rest.slice(0, cueHits[0][0]) : rest).trim();
  if (leadingNarrative) {
    const chunks = [];
    let cursor = 0;
    SPEECH_RE.lastIndex = 0;
    let sm;
    while ((sm = SPEECH_RE.exec(leadingNarrative)) !== null) {
      const parsedDlg = parseDialogueString(sm[0]);
      if (parsedDlg) {
        shot.dialogue.push(parsedDlg);
        let endPos = sm.index + sm[0].length;
        let tail = leadingNarrative.slice(endPos);
        const vm = VOICEOVER_TAIL_RE.exec(tail);
        if (vm) {
          endPos += vm[0].length;
          tail = leadingNarrative.slice(endPos);
        }
        for (const atail of AUDIO_TAILS) {
          if (tail.startsWith(atail)) {
            endPos += atail.length;
            break;
          }
        }
        const before = leadingNarrative.slice(cursor, sm.index).trim();
        if (before) chunks.push(before);
        cursor = endPos;
      }
    }
    const after = leadingNarrative.slice(cursor).trim();
    if (after) chunks.push(after);
    leadingNarrative = chunks.join(' ').trim();
  }

  const actionsList = [];
  const effectsByNum = new Map();
  let contactVal = '';
  let reactionVal = '';
  let hasStructuredVisualCue = false;

  cueHits.forEach(([, cend, key, num], ci) => {
    const nextStart = ci + 1 < cueHits.length ? cueHits[ci + 1][0] : rest.length;
    const val = cleanLine(rest.slice(cend, nextStart));
    if (!val) return;
    if (key === 'style') shot.style = val;
    else if (key === 'composition') { shot.composition.framing = val; hasStructuredVisualCue = true; }
    else if (key === 'shot_size') { shot.composition.shot_size = val; hasStructuredVisualCue = true; }
    else if (key === 'initial_state') { shot.action_chain.initial_state = val; hasStructuredVisualCue = true; }
    else if (key === 'trigger') { shot.action_chain.trigger = val; hasStructuredVisualCue = true; }
    else if (key === 'action') { actionsList.push([num ?? (actionsList.length + 1), val]); hasStructuredVisualCue = true; }
    else if (key === 'contact') { contactVal = val; hasStructuredVisualCue = true; }
    else if (key === 'reaction') { reactionVal = val; hasStructuredVisualCue = true; }
    else if (key === 'end_state') { shot.action_chain.final_state = val; hasStructuredVisualCue = true; }
    else if (key === 'camera_position') { shot.camera_chain.position = val; hasStructuredVisualCue = true; }
    else if (key === 'camera_movement') { shot.camera_chain.movement = val; hasStructuredVisualCue = true; }
    else if (key === 'camera_direction') { shot.camera_chain.direction = val; hasStructuredVisualCue = true; }
    else if (key === 'camera_speed') {
      shot.camera_chain.speed = coerceEnumCue(
        val, SPEED_ENUM,
        { slow: 'slow', fast: 'fast', rapid: 'fast', normal: 'normal', medium: 'normal', moderate: 'normal' },
        'camera_speed', notes,
      );
      hasStructuredVisualCue = true;
    } else if (key === 'camera_amplitude') {
      shot.camera_chain.amplitude = coerceEnumCue(
        val, AMPLITUDE_ENUM,
        { small: 'small', subtle: 'small', large: 'large', wide: 'large', normal: 'normal', medium: 'normal', moderate: 'normal' },
        'camera_amplitude', notes,
      );
      hasStructuredVisualCue = true;
    } else if (key === 'camera_subject') { shot.camera_chain.subject_followed = val; hasStructuredVisualCue = true; }
    else if (key === 'focus') { shot.camera_chain.focus = val; hasStructuredVisualCue = true; }
    else if (key === 'depth_of_field') { shot.camera_chain.depth_of_field = val; hasStructuredVisualCue = true; }
    else if (key === 'effect_trigger' || key === 'effect' || key === 'effect_motion' || key === 'effect_response') {
      const idx = num || 1;
      if (!effectsByNum.has(idx)) effectsByNum.set(idx, { trigger: '', effect: '', motion: '', response: '' });
      const subK = { effect_trigger: 'trigger', effect: 'effect', effect_motion: 'motion', effect_response: 'response' }[key];
      effectsByNum.get(idx)[subK] = val;
      hasStructuredVisualCue = true;
    } else if (key === 'physical_response') { shot.environment_feedback.physical_response = val; hasStructuredVisualCue = true; }
    else if (['lighting', 'light_direction', 'colour_contrast', 'reflections', 'atmosphere', 'materials'].includes(key)) {
      shot.lighting[key] = val;
      hasStructuredVisualCue = true;
    } else if (['gaze', 'expression', 'breathing', 'posture', 'hands'].includes(key)) {
      shot.subject_state[key] = val;
      hasStructuredVisualCue = true;
    } else if (key === 'continuity' || key === 'recovery') {
      shot.continuity[key] = val;
      hasStructuredVisualCue = true;
    } else if (key === 'dialogue') {
      const parsedDlg = parseDialogueString(val);
      if (parsedDlg) shot.dialogue.push(parsedDlg);
    } else if (key === 'scene_sound') {
      shot.scene_sound = val;
    }
  });

  if (actionsList.length) {
    actionsList.sort((a, b) => a[0] - b[0]);
    shot.action_chain.primary_action = actionsList[0][1];
    shot.action_chain.additional_actions = actionsList.slice(1).map(([, a]) => a);
  }
  if (contactVal && reactionVal) shot.action_chain.contact_or_reaction = `${stripEndPunct(contactVal)}. ${reactionVal}`;
  else if (contactVal || reactionVal) shot.action_chain.contact_or_reaction = contactVal || reactionVal;
  if (effectsByNum.size) {
    shot.environment_feedback.effects = [...effectsByNum.keys()].sort((a, b) => a - b).map((k) => effectsByNum.get(k));
  }

  if (leadingNarrative) {
    if (!hasStructuredVisualCue) {
      shot.action_chain.primary_action = leadingNarrative;
      unparsedProseShots.push(shotNum);
    } else if (!shot.action_chain.primary_action && !shot.subject_state.summary) {
      shot.action_chain.primary_action = leadingNarrative;
    } else {
      droppedNarratives.push({ shot: shotNum, text: leadingNarrative });
      notes.push(`Dropped overlapping legacy Shot ${shotNum} narrative prose in favor of structured cues.`);
    }
  }
  return shot;
}

function hasAdvancedFields(spec) {
  for (const shot of spec.shots) {
    const act = shot.action_chain;
    if (act.initial_state || act.trigger || act.displacement || act.contact_or_reaction || act.final_state) return true;
    const st = shot.subject_state;
    if (st.gaze || st.expression || st.breathing || st.posture || st.hands) return true;
    const env = shot.environment_feedback;
    if (env.physical_response || env.effects.length) return true;
    const lt = shot.lighting;
    if (lt.light_direction || lt.colour_contrast || lt.reflections || lt.atmosphere || lt.materials) return true;
    const ct = shot.continuity;
    if (ct.continuity || ct.recovery) return true;
  }
  return false;
}

function findShotMarkers(text) {
  const spans = dialogueSpansOf(text);
  const markers = [];
  SHOT_RE.lastIndex = 0;
  let m;
  while ((m = SHOT_RE.exec(text)) !== null) {
    if (!insideSpans(m.index, spans)) markers.push({ start: m.index, end: m.index + m[0].length });
  }
  return markers;
}

export function rawToPromptSpec(rawText, { advanced = null, tags = [], carryMs = 0 } = {}) {
  const source = typeof rawText === 'string' ? rawText : '';
  const spec = createEmptyPromptSpec({ advanced: false });
  const notes = [];
  const droppedNarratives = [];
  const unparsedProseShots = [];
  void tags;

  const parsedSections = splitRawSections(source);
  let visualKeySeen = null;
  if (!parsedSections) {
    const trimmed = source.trim();
    if (trimmed) {
      const markers = findShotMarkers(trimmed);
      if (markers.length) {
        if (trimmed.slice(0, markers[0].start).trim()) spec.style = cleanLine(trimmed.slice(0, markers[0].start));
        spec.shots = markers.map((mk, i) => {
          const end = i + 1 < markers.length ? markers[i + 1].start : trimmed.length;
          return parseShotBlock(trimmed.slice(mk.end, end), i + 1, { carryMs, notes, droppedNarratives, unparsedProseShots });
        });
      } else {
        spec.shots = [parseShotBlock(trimmed, 1, { carryMs, notes, droppedNarratives, unparsedProseShots })];
      }
    }
  } else {
    for (const [key, body] of parsedSections) {
      if (key === 'alignment') {
        spec.alignment = body.split('\n').map(cleanLine).filter(Boolean);
      } else if (key === 'subject_definitions') {
        for (const rawLine of body.split('\n')) {
          const line = rawLine.trim();
          if (!line) continue;
          const m = DEFINITION_RE.exec(line);
          if (!m) continue;
          const target = m[1];
          let desc = m[2].trim();
          const sources = [];
          while (true) {
            const sm = SOURCE_RE.exec(desc);
            if (!sm) break;
            sources.unshift({ slot: normalizeSlot(sm[2]), role: normalizeRole(sm[1] || '') });
            desc = desc.slice(0, sm.index).trimEnd();
          }
          spec.subject_definitions.push({ target, description: cleanLine(desc), sources });
        }
      } else if (key === 'summary') {
        const pm = /^\[([^\]]*)\]\s*/.exec(body);
        if (pm) {
          spec.task_types = pm[1].split(/\s*\+\s*/).map(cleanLine).filter(Boolean);
          spec.summary = cleanLine(body.slice(pm[0].length));
        } else {
          spec.summary = cleanLine(body);
        }
      } else if (key === 'retention_analysis') {
        for (const rawLine of body.split('\n')) {
          const line = rawLine.trim();
          if (!line) continue;
          const rm = RETENTION_RE.exec(line);
          if (!rm) continue;
          const scopeRaw = rm[2] || '';
          const shotNums = [...new Set([...scopeRaw.matchAll(/\[Shot ([0-9]+)\]/g)].map((x) => Number(x[1])))].sort((a, b) => a - b);
          const scope = scopeRaw.replace(/appears in\s*/, '').replace(/\[Shot [0-9]+\](?:,\s*)?/g, '').trim();
          spec.retention_analysis.push({
            target: rm[1],
            shots: shotNums,
            scope: cleanLine(scope),
            relationship: cleanLine(rm[3]),
            detail: cleanLine(rm[4] || ''),
          });
        }
      } else if (key === 'detailed_description' || key === 'integrated_multimodal_description') {
        visualKeySeen = key;
        const markers = findShotMarkers(body);
        if (markers.length) {
          if (body.slice(0, markers[0].start).trim()) spec.style = cleanLine(body.slice(0, markers[0].start));
          spec.shots = markers.map((mk, i) => {
            const end = i + 1 < markers.length ? markers[i + 1].start : body.length;
            return parseShotBlock(body.slice(mk.end, end), i + 1, { carryMs, notes, droppedNarratives, unparsedProseShots });
          });
        } else if (body.trim()) {
          spec.shots = [parseShotBlock(body, 1, { carryMs, notes, droppedNarratives, unparsedProseShots })];
        }
      } else if (key === 'overall_soundscape') {
        spec.overall_soundscape = normalizeNa(body);
      } else if (key === 'non_diegetic_music') {
        spec.non_diegetic_music = normalizeNa(body);
      }
    }
  }

  const hasRefSections = Boolean(
    spec.subject_definitions.length || spec.summary || spec.task_types.length || spec.retention_analysis.length,
  );
  if (visualKeySeen === 'detailed_description' && !hasRefSections) spec.mode = 'full_ref';
  else if (visualKeySeen === 'integrated_multimodal_description' && hasRefSections) spec.mode = 'base';
  else spec.mode = 'auto';

  spec.advanced = advanced === null ? hasAdvancedFields(spec) : Boolean(advanced);
  const norm = normalizePromptSpec(spec);
  const compiled = compilePromptSpec(norm);
  return {
    prompt_spec: norm,
    compiled_prompt: compiled,
    warnings: lintPromptSpec(norm),
    notes,
    dropped_narratives: droppedNarratives,
    unparsed_prose_shots: unparsedProseShots,
  };
}

export function patchPromptSpec(spec, patch) {
  if (!isRecord(patch)) throw new Error('prompt_spec_patch must be a JSON object');
  const working = normalizePromptSpec(spec);
  for (const key of [
    'advanced', 'mode', 'task_types', 'subject_definitions', 'summary',
    'retention_analysis', 'alignment', 'style', 'overall_soundscape', 'non_diegetic_music',
  ]) {
    if (Object.hasOwn(patch, key)) working[key] = structuredClone(patch[key]);
  }
  if (Object.hasOwn(patch, 'shots')) {
    if (!Array.isArray(patch.shots)) throw new Error('prompt_spec_patch.shots must be a list');
    const byNum = new Map(working.shots.map((s) => [s.number, s]));
    for (const sp of patch.shots) {
      if (!isRecord(sp)) throw new Error('Each shot patch must be an object');
      const num = sp.number;
      if (!Number.isInteger(num) || num < 1) throw new Error("Each shot patch requires a positive integer 'number'");
      let target = byNum.get(num);
      if (!target) {
        target = emptyShot(num);
        working.shots.push(target);
        byNum.set(num, target);
      }
      for (const scalar of ['start_ms', 'transition', 'style', 'scene_sound', 'dialogue']) {
        if (Object.hasOwn(sp, scalar)) target[scalar] = structuredClone(sp[scalar]);
      }
      for (const nested of ['composition', 'subject_state', 'action_chain', 'camera_chain', 'environment_feedback', 'lighting', 'continuity']) {
        if (Object.hasOwn(sp, nested)) {
          if (!isRecord(sp[nested])) throw new Error(`Shot ${num} ${nested} patch must be an object`);
          for (const [subK, subV] of Object.entries(sp[nested])) {
            target[nested][subK] = structuredClone(subV);
          }
        }
      }
    }
    working.shots.sort((a, b) => a.number - b.number);
  }
  return validatePromptSpec(working);
}
