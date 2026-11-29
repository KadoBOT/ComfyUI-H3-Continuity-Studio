// Curated non-cineast creative preset catalog for ComboField across Story, Inspector, Cast, Audio/Text, and Bridges.
// Every preset carries a plain-English label and a 3-6 word explanation; free-text fields are explicitly excluded.

const preset = (label, hint, value = label) => ({label, hint, value});

export const CAMERA_FRAMING = [
  preset('Wide establishing', 'full setting and overall space'),
  preset('Medium shot', 'waist-up view showing body language'),
  preset('Close-up', 'head and shoulders for emotion'),
  preset('Extreme close-up', 'tight detail on eyes or hands'),
  preset('Over the shoulder', 'looking past one person at another'),
  preset('Eye-level', 'neutral camera at natural height'),
  preset('Low angle (heroic)', 'looking upward for scale and power'),
  preset('High angle', 'looking downward from above subject'),
  preset('First-person POV', "seen directly through character's eyes"),
  preset('Two-shot', 'two people framed together in conversation'),
];

export const CAMERA_MOVEMENT = [
  preset('Static / locked', 'tripod-steady frame with no movement'),
  preset('Slow push in', 'gentle forward move toward subject'),
  preset('Slow pull out', 'gradual backward move revealing space'),
  preset('Pan left/right', 'smooth horizontal turn across scene'),
  preset('Follow / tracking', 'camera glides alongside moving subject'),
  preset('Orbit around subject', 'curved path circling the subject'),
  preset('Gentle handheld', 'subtle organic motion with breathing feel'),
  preset('Rise / crane up', 'smooth vertical lift revealing surroundings'),
  preset('Whip pan', 'fast energetic turn with motion blur'),
  preset('Subtle zoom', 'gradual lens magnification without moving'),
];

export const LIGHTING_ATMOSPHERE = [
  preset('Natural daylight', 'balanced outdoor light with soft shadows'),
  preset('Golden hour', 'warm low sunset light'),
  preset('Blue hour / dusk', 'cool twilight sky after sunset'),
  preset('Warm indoor lamp', 'cozy amber glow from practical lamps'),
  preset('Soft overcast', 'even diffused light without harsh shadows'),
  preset('Moonlit night', 'cool silver rim light in darkness'),
  preset('Neon urban night', 'vivid colored signs on dark streets'),
  preset('Dramatic side light', 'strong contrast carving light and shadow'),
  preset('Backlit silhouette', 'bright rim glow behind dark figure'),
  preset('Misty / rainy mood', 'hazy damp air catching soft light'),
];

export const VISUAL_STYLE = [
  preset('Live-action 35mm film', 'natural cinema grain and organic color'),
  preset('Modern digital cinema', 'crisp clean lenses with rich contrast'),
  preset('Documentary handheld', 'candid unpolished camera and real light'),
  preset('2D anime / hand-drawn', 'expressive line art and cel shading'),
  preset('3D CG animation', 'sculpted stylized lighting and smooth surfaces'),
  preset('Claymation / stop-motion', 'tactile miniature textures and stepped motion'),
  preset('Watercolor / painterly', 'soft brushstrokes and bleeding pigment edges'),
  preset('Vintage retro film', 'warm faded palette and soft halation'),
];

export const SOUNDSCAPE = [
  preset('Quiet room tone', 'soft indoor stillness with subtle air'),
  preset('Rain on window/street', 'steady rainfall tapping glass and pavement'),
  preset('Wind & leaves', 'breeze rustling through trees and grass'),
  preset('Distant city traffic', 'low hum of faraway street cars'),
  preset('Cafe / crowd murmur', 'warm low chatter and clinking cups'),
  preset('Crackling fire', 'cozy wood pops and steady embers'),
  preset('Footsteps & cloth', 'grounded movement steps and fabric rustle'),
  preset('Flowing water / ocean', 'gentle stream flow or rhythmic waves'),
  preset('Morning birds', 'bright outdoor chirping in calm air'),
  preset('Silence', 'complete stillness with no background noise'),
];

export const BACKGROUND_MUSIC = [
  preset('No music (scene sound only)', 'natural diegetic sound without musical score'),
  preset('Soft sparse piano', 'delicate quiet notes with open space'),
  preset('Warm acoustic guitar', 'gentle fingerpicked strings with intimate feel'),
  preset('Tense low strings', 'sustained dark cello building quiet suspense'),
  preset('Driving synth', 'pulsing electronic bass pushing forward momentum'),
  preset('Upbeat drums & bass', 'lively rhythmic groove with bright energy'),
  preset('Orchestral swell', 'sweeping cinematic strings lifting emotional peak'),
  preset('Ambient pad', 'floating atmospheric tone underneath the scene'),
];

export const DIALOGUE_DELIVERY = [
  preset('Natural conversational', 'relaxed everyday cadence without theatrical push'),
  preset('Quiet & intimate', 'close soft voice meant for one'),
  preset('Whispering', 'hushed breathy speech kept barely audible'),
  preset('Warm & gentle', 'kind reassuring tone with soft phrasing'),
  preset('Hesitant / nervous', 'uneasy pauses with slight vocal tremor'),
  preset('Urgent / breathless', 'rushed strained delivery under immediate pressure'),
  preset('Firm / commanding', 'steady authoritative tone leaving no doubt'),
  preset('Shouting / angry', 'loud forceful projection with sharp intensity'),
  preset('Weary / sad', 'heavy slow cadence carrying quiet exhaustion'),
  preset('Amused', 'light playful tone with subtle smile'),
];

export const JOIN_BRIDGE_CUE = [
  preset('Seamless continuation', 'unbroken motion carrying directly across cut'),
  preset('Match cut on action', 'movement links two shots in rhythm'),
  preset('Pan across to reveal', 'camera sweeps sideways into next moment'),
  preset('Threshold / doorway walk-through', 'subject crosses smoothly into next space'),
  preset('Time jump (later)', 'calm visual reset showing elapsed time'),
  preset('Quick whip-pan transition', 'fast blurred sweep bridging both scenes'),
  preset('Quiet breathing hold', 'brief still beat letting moment settle'),
];

export const CHARACTER_VOICE = [
  preset('Warm calm alto', 'rich mid-low voice with steady warmth'),
  preset('Deep steady baritone', 'grounded resonant low voice with poise'),
  preset('Soft raspy voice', 'textured breathy tone with quiet grit'),
  preset('Bright energetic tenor', 'clear lively mid-high voice with spark'),
  preset('Crisp narrator', 'clear measured diction for clean storytelling'),
  preset('Weathered gravelly', 'rough seasoned voice showing lived experience'),
  preset('Youthful expressive', 'light agile voice with quick emotion'),
];

export const STORY_FORMATS = [
  preset('Short dramatic scene', 'focused emotional turn in one location'),
  preset('Dialogue two-hander', 'two characters trading lines with tension'),
  preset('Music video', 'rhythmic visual vignettes synced to music'),
  preset('Trailer / montage', 'fast escalating highlights building big momentum'),
  preset('Product showcase', 'clean hero angles highlighting key details'),
  preset('Silent visual vignette', 'story told purely through image motion'),
];

export const TIMED_TEXT_LOOKS = [
  preset('Clean bottom subtitles', 'crisp readable captions near lower edge'),
  preset('Minimal centered title', 'quiet modern type centered over image'),
  preset('Bold kinetic captions', 'high-impact animated words timed to beats'),
  preset('Lower-third', 'compact name or location strap bottom-left'),
];

export const EFFECT_TYPE = [
  preset('Sparks', 'bright hot embers scattering from impact'),
  preset('Smoke', 'drifting plumes softening light and depth'),
  preset('Dust', 'fine airborne particles stirred by motion'),
  preset('Debris', 'shattered fragments flying across the frame'),
  preset('Water', 'splashes droplets or spray catching light'),
  preset('Energy', 'luminous arcs or glowing force waves'),
  preset('Explosion', 'sudden fiery blast with expanding shockwave'),
  preset('Lightning', 'jagged electric flash illuminating dark sky'),
];

export const CAMERA_SPEED = [
  preset('Slow', 'unhurried deliberate pace with calm control'),
  preset('Normal', 'natural steady speed matching human motion'),
  preset('Fast', 'rapid energetic motion raising immediate urgency'),
];

export const CAMERA_AMPLITUDE = [
  preset('Small', 'subtle restrained travel staying tightly framed'),
  preset('Normal', 'moderate balanced travel across the shot'),
  preset('Large', 'wide sweeping travel covering big distance'),
];

export const RETENTION_SCOPE = [
  preset('First frame', 'anchors the opening frame visual match', 'first frame'),
  preset('Keyframe', 'guides key pose framing and layout', 'keyframe'),
  preset('Last frame', 'targets the closing frame visual match', 'last frame'),
  preset('Composition', 'keeps overall camera layout and staging', 'composition'),
];

export const SHOT_FIELD_PRESETS = {
  style: {options: VISUAL_STYLE, multi: false},
  composition: {options: CAMERA_FRAMING, multi: false},
  shot_size: {options: CAMERA_FRAMING, multi: false},
  camera_position: {options: CAMERA_FRAMING, multi: false},
  camera_movement: {options: CAMERA_MOVEMENT, multi: false},
  camera_speed: {options: CAMERA_SPEED, multi: false},
  camera_amplitude: {options: CAMERA_AMPLITUDE, multi: false},
  effect: {options: EFFECT_TYPE, multi: false},
  lighting: {options: LIGHTING_ATMOSPHERE, multi: false},
  atmosphere: {options: LIGHTING_ATMOSPHERE, multi: false},
  scene_sound: {options: SOUNDSCAPE, multi: true},
};

export const FREE_TEXT_ONLY = ['beat', 'prompt', 'action', 'dialogue_words', 'entity_description'];
