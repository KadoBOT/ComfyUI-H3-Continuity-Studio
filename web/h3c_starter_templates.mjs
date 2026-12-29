// Built-in non-AI starter sequence templates for H3 Continuity Studio.
// Works 100% offline with zero LLM calls, producing valid structured `prompt_spec` v1 clips.

import {
  FEATURE as STRUCTURED_PROMPTS_FEATURE,
  compilePromptSpec,
  createEmptyPromptSpec,
  normalizePromptSpec,
} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import {newSeed} from './h3c_timeline_model.mjs?v=c579bc7e4b07';

export const STARTER_TEMPLATES = Object.freeze([
  Object.freeze({
    id: 'broll-sequence',
    title: 'B-roll Sequence',
    shortLabel: 'B-roll Sequence (3 clips)',
    clipCount: 3,
    icon: 'film',
    description: 'Establishing wide, detail insert, and atmospheric pan.',
    clips: Object.freeze([
      Object.freeze({
        label: 'Establishing wide',
        frames: 90,
        cut: false,
        spec: Object.freeze({
          summary: 'Wide establishing shot introducing the location and mood.',
          style: 'Live-action',
          shot: Object.freeze({
            style: 'Live-action',
            composition: Object.freeze({
              shot_size: 'Wide shot',
              framing: 'Balanced wide establishing frame showing the full environment',
            }),
            action_chain: Object.freeze({
              primary_action: '[Describe your main location, subject, and gentle ambient motion]',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-push-pull',
              movement: 'Push in',
              speed: 'slow',
            }),
            lighting: Object.freeze({
              lighting: 'Natural daylight',
              atmosphere: 'Subtle ambient depth',
            }),
            scene_sound: 'Soft natural room tone and distant environmental ambience.',
          }),
        }),
      }),
      Object.freeze({
        label: 'Detail insert',
        frames: 73,
        cut: true,
        spec: Object.freeze({
          summary: 'Close-up insert highlighting a key tactile detail or action.',
          style: 'Live-action',
          shot: Object.freeze({
            style: 'Live-action',
            composition: Object.freeze({
              shot_size: 'Close-up',
              framing: 'Tight detail insert centered on the focal object',
            }),
            action_chain: Object.freeze({
              primary_action: '[Describe the close-up texture, hands, or small focal movement]',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-static',
              movement: 'Static',
              depth_of_field: 'Shallow depth of field',
            }),
            lighting: Object.freeze({
              lighting: 'Natural daylight',
              materials: 'Crisp surface texture and fine detail',
            }),
            scene_sound: 'Clear close-up foley matching the detail action.',
          }),
        }),
      }),
      Object.freeze({
        label: 'Atmospheric pan',
        frames: 90,
        cut: true,
        spec: Object.freeze({
          summary: 'Closing atmospheric pan settling on the environment.',
          style: 'Live-action',
          shot: Object.freeze({
            style: 'Live-action',
            composition: Object.freeze({
              shot_size: 'Medium wide shot',
              framing: 'Clean horizon line with foreground depth',
            }),
            action_chain: Object.freeze({
              primary_action: '[Describe the closing environmental beat or subject settling into place]',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-pan',
              movement: 'Pan right',
              speed: 'slow',
            }),
            lighting: Object.freeze({
              lighting: 'Warm golden hour key',
              atmosphere: 'Warm atmospheric glow',
            }),
            scene_sound: 'Gentle ambient bed fading smoothly.',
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
    description: 'Hero reveal, macro texture pass, and studio turntable.',
    clips: Object.freeze([
      Object.freeze({
        label: 'Hero reveal',
        frames: 90,
        cut: false,
        spec: Object.freeze({
          summary: 'Clean studio hero reveal introducing the product silhouette.',
          style: 'Modern digital',
          shot: Object.freeze({
            style: 'Modern digital',
            composition: Object.freeze({
              shot_size: 'Medium close-up',
              framing: 'Centered hero composition on a seamless studio sweep',
            }),
            action_chain: Object.freeze({
              primary_action: '[Describe your product resting on the studio surface as light glides across it]',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-push-pull',
              movement: 'Push in',
              speed: 'slow',
              depth_of_field: 'Crisp focus on the product with clean background separation',
            }),
            lighting: Object.freeze({
              lighting: 'Soft even key',
              reflections: 'Controlled studio softbox highlights',
            }),
            scene_sound: 'Minimal clean studio ambience.',
          }),
        }),
      }),
      Object.freeze({
        label: 'Macro texture pass',
        frames: 73,
        cut: true,
        spec: Object.freeze({
          summary: 'Macro close-up gliding across the product finish and craftsmanship.',
          style: 'Modern digital',
          shot: Object.freeze({
            style: 'Modern digital',
            composition: Object.freeze({
              shot_size: 'Extreme close-up',
              framing: 'Macro detail framing across the key material edge',
            }),
            action_chain: Object.freeze({
              primary_action: '[Describe the key material, logo, stitching, or brushed finish detail]',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-side-track',
              movement: 'Truck right',
              speed: 'slow',
              depth_of_field: 'Ultra-shallow macro depth of field',
            }),
            lighting: Object.freeze({
              lighting: 'Side light',
              materials: 'Detailed specular sheen and fine micro-texture',
            }),
            scene_sound: 'Subtle crisp tactile sound accent.',
          }),
        }),
      }),
      Object.freeze({
        label: 'Studio turntable',
        frames: 90,
        cut: true,
        spec: Object.freeze({
          summary: 'Smooth studio orbit showcasing the full product profile.',
          style: 'Modern digital',
          shot: Object.freeze({
            style: 'Modern digital',
            composition: Object.freeze({
              shot_size: 'Medium shot',
              framing: 'Three-quarter hero angle with generous negative space',
            }),
            action_chain: Object.freeze({
              primary_action: '[Describe the product presented cleanly as the camera completes a hero showcase]',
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
    description: 'Over-the-shoulder A/B reverse with matched eyeline.',
    clips: Object.freeze([
      Object.freeze({
        label: 'Speaker A (OTS)',
        frames: 107,
        cut: false,
        spec: Object.freeze({
          summary: 'Over-the-shoulder medium close-up on Speaker A delivering the opening line.',
          style: 'Live-action',
          shot: Object.freeze({
            style: 'Live-action',
            composition: Object.freeze({
              shot_size: 'Medium close-up',
              framing: 'Over-the-shoulder framing favoring Speaker A on screen right',
            }),
            subject_state: Object.freeze({
              summary: '[Speaker A — appearance and expression]',
              gaze: 'Looking slightly off-camera left toward Speaker B',
            }),
            action_chain: Object.freeze({
              primary_action: '[Speaker A speaks naturally with subtle head and hand gestures]',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-static',
              movement: 'Static',
              depth_of_field: 'Shallow depth of field with foreground shoulder softly blurred',
            }),
            lighting: Object.freeze({
              lighting: 'Warm tungsten',
              light_direction: 'Soft motivated key from side window',
            }),
            dialogue: Object.freeze([
              Object.freeze({
                speakers: ['S1'],
                identity: 'Speaker A',
                language: 'English',
                text: 'Replace this line with Speaker A’s opening dialogue.',
                delivery: 'calmly',
              }),
            ]),
            scene_sound: 'Quiet interior room tone.',
          }),
        }),
      }),
      Object.freeze({
        label: 'Speaker B (Reverse)',
        frames: 107,
        cut: true,
        spec: Object.freeze({
          summary: 'Matched reverse over-the-shoulder angle on Speaker B responding.',
          style: 'Live-action',
          shot: Object.freeze({
            style: 'Live-action',
            composition: Object.freeze({
              shot_size: 'Medium close-up',
              framing: 'Matched reverse over-the-shoulder framing favoring Speaker B on screen left',
            }),
            subject_state: Object.freeze({
              summary: '[Speaker B — appearance and reaction]',
              gaze: 'Matched eyeline looking slightly off-camera right toward Speaker A',
            }),
            action_chain: Object.freeze({
              primary_action: '[Speaker B reacts thoughtfully and replies]',
            }),
            camera_chain: Object.freeze({
              movement_id: 'move-static',
              movement: 'Static',
              depth_of_field: 'Shallow depth of field matching the previous shot',
            }),
            lighting: Object.freeze({
              lighting: 'Warm tungsten',
              light_direction: 'Matched motivated key light',
            }),
            dialogue: Object.freeze([
              Object.freeze({
                speakers: ['S2'],
                identity: 'Speaker B',
                language: 'English',
                text: 'Replace this line with Speaker B’s response.',
                delivery: 'warmly',
              }),
            ]),
            scene_sound: 'Consistent quiet interior room tone.',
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
      };
      if (idx > 0 && clip.cut) box.cut = true;
      if ((clip.spec?.shot?.dialogue?.length ?? 0) > 0) box.dialogue = 'manual';
      return box;
    }),
  };
}
