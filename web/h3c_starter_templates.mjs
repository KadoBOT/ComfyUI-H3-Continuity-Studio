// Built-in non-AI starter sequence templates for H3 Continuity Studio.
// Works 100% offline with zero LLM calls, producing valid structured `prompt_spec` v1 clips.

import {
  FEATURE as STRUCTURED_PROMPTS_FEATURE,
  compilePromptSpec,
  createEmptyPromptSpec,
  normalizePromptSpec,
} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import {newSeed} from './h3c_timeline_model.mjs?v=d5fb2ac5a75d';

export const STARTER_TEMPLATES = Object.freeze([
  Object.freeze({
    id: 'broll-sequence',
    title: 'B-roll Sequence',
    shortLabel: 'B-roll Sequence (3 clips)',
    clipCount: 3,
    icon: 'film',
    description: 'Harbor wide, continuing pan, and detail cutaway.',
    joinLabel: 'Clip 2 continues · Clip 3 cuts',
    joinSummary: 'Clip 2 continues · Clip 3 cuts · Ready to render',
    clips: Object.freeze([
      Object.freeze({
        label: 'Harbor wide',
        frames: 90,
        cut: false,
        spec: Object.freeze({
          summary: 'Quiet wooden harbor pier at twilight with warm amber paper lanterns.',
          style: 'Live-action',
          shot: Object.freeze({
            style: 'Live-action',
            composition: Object.freeze({
              shot_size: 'Wide shot',
              framing: 'Balanced wide establishing frame down a weathered wooden pier toward the dark bay',
            }),
            action_chain: Object.freeze({
              primary_action: 'Warm amber paper lanterns strung between weathered pilings sway gently in the evening breeze while golden reflections ripple across the dark harbor water',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-push-pull',
              movement: 'Push in',
              speed: 'slow',
            }),
            lighting: Object.freeze({
              lighting: 'Warm amber lanterns against deep twilight indigo sky',
              atmosphere: 'Soft coastal mist and calm twilight depth',
            }),
            scene_sound: 'Soft lapping water against wooden posts, faint pier creaks, and a distant harbor bell.',
          }),
        }),
      }),
      Object.freeze({
        label: 'Continuing pan',
        frames: 85,
        cut: false,
        spec: Object.freeze({
          summary: 'A small wooden rowboat drifts beneath the swaying amber lanterns toward the open bay.',
          style: 'Live-action',
          shot: Object.freeze({
            style: 'Live-action',
            composition: Object.freeze({
              shot_size: 'Medium wide shot',
              framing: 'Continuing eye-level view along the lantern-lit pier rail opening onto the dark bay',
            }),
            action_chain: Object.freeze({
              primary_action: 'Continuing smoothly along the same wooden harbor pier at twilight, a small wooden rowboat drifts beneath the swaying amber lanterns and glides out toward the open bay, leaving shimmering golden ripples across the water',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-pan',
              movement: 'Pan right',
              speed: 'slow',
            }),
            lighting: Object.freeze({
              lighting: 'Warm amber lanterns against deep twilight indigo sky',
              atmosphere: 'Consistent twilight glow reflecting over dark rippling water',
            }),
            scene_sound: 'Soft rhythmic oar splashes, gentle lapping water, and distant coastal breeze.',
          }),
        }),
      }),
      Object.freeze({
        label: 'Detail cutaway',
        frames: 73,
        cut: true,
        spec: Object.freeze({
          summary: 'Weathered coiled hemp mooring rope and a brass cleat on the pier piling.',
          style: 'Live-action',
          shot: Object.freeze({
            style: 'Live-action',
            composition: Object.freeze({
              shot_size: 'Close-up',
              framing: 'Tight detail cutaway centered on coiled hemp mooring rope looped over a weathered brass cleat',
            }),
            action_chain: Object.freeze({
              primary_action: 'Heavy braided hemp rope shifts slightly as the moored boat tugs gently in the tide while amber lantern reflections shimmer on the dark water behind the piling',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-static',
              movement: 'Static',
              depth_of_field: 'Shallow depth of field',
            }),
            lighting: Object.freeze({
              lighting: 'Warm amber lantern rim light in cool twilight',
              materials: 'Crisp braided hemp fibers, damp weathered timber, and patinated brass',
            }),
            scene_sound: 'Intimate creak of taut mooring rope and soft water lapping beneath the deck.',
          }),
        }),
      }),
    ]),
  }),
  Object.freeze({
    id: 'product-showcase',
    title: 'Product Showcase',
    shortLabel: 'Product Showcase (3 clips)',
    clipCount: 3,
    icon: 'image',
    description: 'Studio hero reveal, continuing push-in, and orbit.',
    joinLabel: 'Clip 2 & 3 continue',
    joinSummary: 'Clip 2 & 3 continue · Ready to render',
    clips: Object.freeze([
      Object.freeze({
        label: 'Hero reveal',
        frames: 90,
        cut: false,
        spec: Object.freeze({
          summary: 'Matte black ceramic pour-over coffee kettle resting on a warm travertine plinth.',
          style: 'Modern digital',
          shot: Object.freeze({
            style: 'Modern digital',
            composition: Object.freeze({
              shot_size: 'Medium close-up',
              framing: 'Centered hero composition on a warm travertine stone plinth against a seamless charcoal studio sweep',
            }),
            action_chain: Object.freeze({
              primary_action: 'A matte black ceramic pour-over coffee kettle with a slender gooseneck spout and brushed brass handle rests centered on the travertine plinth as a soft studio key light glides smoothly across its curved silhouette',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-push-pull',
              movement: 'Push in',
              speed: 'slow',
              depth_of_field: 'Crisp focus on the kettle with clean background separation',
            }),
            lighting: Object.freeze({
              lighting: 'Soft even key',
              reflections: 'Controlled studio softbox highlights along the matte ceramic glaze',
            }),
            scene_sound: 'Minimal clean studio ambience.',
          }),
        }),
      }),
      Object.freeze({
        label: 'Continuing push-in',
        frames: 85,
        cut: false,
        spec: Object.freeze({
          summary: 'Fine matte stoneware glaze and brushed brass handle details on the coffee kettle.',
          style: 'Modern digital',
          shot: Object.freeze({
            style: 'Modern digital',
            composition: Object.freeze({
              shot_size: 'Close-up',
              framing: 'Tight continuing push-in across the matte black ceramic body and brushed brass handle edge',
            }),
            action_chain: Object.freeze({
              primary_action: 'Continuing smoothly closer onto the matte black ceramic kettle on the travertine plinth, fine stoneware micro-texture and warm specular reflections travel slowly across the brushed brass handle and precision lid seam',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-push-pull',
              movement: 'Push in',
              speed: 'slow',
              depth_of_field: 'Shallow studio depth of field keeping the brass handle razor sharp',
            }),
            lighting: Object.freeze({
              lighting: 'Soft directional side light',
              materials: 'Fine matte stoneware glaze, brushed brass sheen, and porous travertine edge',
            }),
            scene_sound: 'Quiet clean studio room tone.',
          }),
        }),
      }),
      Object.freeze({
        label: 'Studio orbit',
        frames: 85,
        cut: false,
        spec: Object.freeze({
          summary: 'Full three-quarter profile of the matte ceramic coffee kettle against the studio backdrop.',
          style: 'Modern digital',
          shot: Object.freeze({
            style: 'Modern digital',
            composition: Object.freeze({
              shot_size: 'Medium shot',
              framing: 'Three-quarter hero angle with balanced negative space around the travertine plinth',
            }),
            action_chain: Object.freeze({
              primary_action: 'Continuing seamlessly around the matte black ceramic kettle on the travertine plinth, soft key light glides across the graceful gooseneck spout and clean rim-lit profile against the charcoal backdrop',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-orbit-360',
              movement: 'Orbit',
              speed: 'slow',
            }),
            lighting: Object.freeze({
              lighting: 'Soft even key',
              colour_contrast: 'Clean commercial contrast with bright rim separation',
            }),
            scene_sound: 'Clean modern studio atmosphere.',
          }),
        }),
      }),
    ]),
  }),
  Object.freeze({
    id: 'two-shot-dialogue',
    title: 'Two-Shot Dialogue',
    shortLabel: 'Two-Shot Dialogue (2 clips)',
    clipCount: 2,
    icon: 'story',
    description: 'Cafe table opener with a continuing reaction beat.',
    joinLabel: 'Clip 2 continues',
    joinSummary: 'Clip 2 continues · Ready to render',
    clips: Object.freeze([
      Object.freeze({
        label: 'Cafe opener',
        frames: 107,
        cut: false,
        spec: Object.freeze({
          summary: 'Elena delivers the opening line across a quiet sunlit cafe table.',
          style: 'Live-action',
          shot: Object.freeze({
            style: 'Live-action',
            composition: Object.freeze({
              shot_size: 'Medium shot',
              framing: 'Intimate two-shot across a worn wooden cafe table beside a rain-streaked window, favoring Elena on screen left with Marcus seated opposite on screen right',
            }),
            subject_state: Object.freeze({
              summary: 'Elena, a woman in her early thirties wearing an olive wool coat with dark hair tucked behind one ear, expression calm and focused',
              gaze: 'Looking steadily across the table toward Marcus',
            }),
            action_chain: Object.freeze({
              primary_action: 'Elena rests her fingertips beside a white ceramic espresso cup and paper envelope on the wooden cafe table, leaning slightly forward as she speaks to Marcus while soft rain beads down the window glass behind them',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-static',
              movement: 'Static',
              depth_of_field: 'Shallow depth of field softening the rainy street beyond the window',
            }),
            lighting: Object.freeze({
              lighting: 'Warm tungsten cafe lamps balanced with cool overcast window light',
              light_direction: 'Soft motivated key from the side cafe window',
            }),
            dialogue: Object.freeze([
              Object.freeze({
                speakers: ['S1'],
                identity: 'Elena',
                language: 'English',
                text: 'The ferry leaves in twenty minutes, and we still have the envelope.',
                delivery: 'calmly',
              }),
            ]),
            scene_sound: 'Quiet cafe interior room tone, faint clink of distant porcelain, and soft rain on glass.',
          }),
        }),
      }),
      Object.freeze({
        label: 'Continuing reaction',
        frames: 102,
        cut: false,
        spec: Object.freeze({
          summary: 'Marcus reacts thoughtfully across the same cafe table and responds warmly.',
          style: 'Live-action',
          shot: Object.freeze({
            style: 'Live-action',
            composition: Object.freeze({
              shot_size: 'Medium close-up',
              framing: 'Continuing gentle drift across the wooden cafe table settling on Marcus on screen right with Elena’s shoulder softly framed in the left foreground',
            }),
            subject_state: Object.freeze({
              summary: 'Marcus, a man in his thirties in a charcoal knit sweater and wire-rimmed glasses, expression thoughtful and reassuring',
              gaze: 'Meeting Elena’s eyeline steadily across the cafe table',
            }),
            action_chain: Object.freeze({
              primary_action: 'Continuing smoothly across the same sunlit cafe table, Marcus sets his small metal spoon gently onto his saucer, glances down at the envelope for a beat, then looks back up to Elena with a reassuring nod as he replies',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-side-track',
              movement: 'Truck right',
              speed: 'slow',
              depth_of_field: 'Shallow depth of field matching the opening framing',
            }),
            lighting: Object.freeze({
              lighting: 'Warm tungsten cafe lamps balanced with cool overcast window light',
              light_direction: 'Matched motivated key light from the side window',
            }),
            dialogue: Object.freeze([
              Object.freeze({
                speakers: ['S2'],
                identity: 'Marcus',
                language: 'English',
                text: 'Then let’s finish our coffee and walk down to the dock together.',
                delivery: 'warmly',
              }),
            ]),
            scene_sound: 'Consistent quiet cafe room tone, soft clink of a spoon on porcelain, and light rain outside.',
          }),
        }),
      }),
    ]),
  }),
]);

export function listStarterTemplates() {
  return STARTER_TEMPLATES;
}

export function getStarterTemplate(templateId) {
  if (!templateId || typeof templateId !== 'string') return null;
  const clean = templateId.trim();
  return STARTER_TEMPLATES.find(item => item.id === clean) ?? null;
}

export function buildStarterClipSpec(clipDef) {
  const spec = createEmptyPromptSpec({advanced: false});
  const src = clipDef?.spec ?? {};
  spec.summary = src.summary ?? '';
  spec.style = src.style ?? '';
  const shot = spec.shots[0];
  const srcShot = src.shot ?? {};
  if (srcShot.style) shot.style = srcShot.style;
  if (srcShot.composition) Object.assign(shot.composition, srcShot.composition);
  if (srcShot.subject_state) Object.assign(shot.subject_state, srcShot.subject_state);
  if (srcShot.action_chain) Object.assign(shot.action_chain, srcShot.action_chain);
  if (srcShot.camera_chain) Object.assign(shot.camera_chain, srcShot.camera_chain);
  if (srcShot.lighting) Object.assign(shot.lighting, srcShot.lighting);
  if (Array.isArray(srcShot.dialogue)) shot.dialogue = srcShot.dialogue.map(d => ({...d, speakers: [...(d.speakers ?? [])]}));
  if (srcShot.scene_sound) shot.scene_sound = srcShot.scene_sound;
  const normalized = normalizePromptSpec(spec);
  const prompt = compilePromptSpec(normalized);
  return {prompt_spec: normalized, prompt};
}

export function buildStarterTimelineBoxes(templateId, {seedBase = newSeed()} = {}) {
  const template = getStarterTemplate(templateId);
  if (!template) return null;
  return {
    template,
    requires: [STRUCTURED_PROMPTS_FEATURE],
    boxes: template.clips.map((clip, idx) => {
      const {prompt_spec, prompt} = buildStarterClipSpec(clip);
      const box = {
        id: `b${idx + 1}`,
        frames: clip.frames,
        prompt,
        prompt_spec,
        seed: seedBase + idx,
        cut: idx > 0 ? Boolean(clip.cut) : false,
      };
      if ((clip.spec?.shot?.dialogue?.length ?? 0) > 0) box.dialogue = 'manual';
      return box;
    }),
  };
}
