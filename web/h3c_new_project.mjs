import {parseJSON, stringifyJSON} from './h3c_project.mjs?v=e208a8947e2d';
import {buildStarterTimelineBoxes} from './h3c_starter_templates.mjs?v=a2ac45f893c6';

// Reset authored Timeline content; uploaded pictures and source configuration stay available.
export function freshProject(text, title = '', options = {}) {
 let old;
 try { old = parseJSON(text); } catch { throw new Error('Repair the Timeline JSON before starting a project.'); }
 if (!old || typeof old !== 'object' || Array.isArray(old)) throw new Error('Repair the Timeline JSON before starting a project.');
 const cleanTitle = String(title ?? '').trim().slice(0, 120);
 const starterTemplateId = String(options?.starterTemplateId ?? '').trim();
 const starter = starterTemplateId ? buildStarterTimelineBoxes(starterTemplateId) : null;
 const shortId = crypto.randomUUID().slice(0, 8);
 const timeline = {version:1,prompt:'',boxes: starter ? starter.boxes : []};
 if (starter?.requires?.length) {
  timeline.requires = [...starter.requires];
 }
 if (cleanTitle) {
  timeline.story = {title:cleanTitle,premise:'',rules:'',template:'',idea_images:[],continuity_notes:''};
 }
 for (const key of ['pictures','refmods','qwen']) if (old[key] != null) timeline[key] = old[key];
 const slug = cleanTitle
  .toLowerCase()
  .replace(/[^a-z0-9]+/g, '_')
  .replace(/^_+|_+$/g, '')
  .slice(0, 40);
 const name = slug ? `${slug}_${shortId}` : `Project-${shortId}`;
 return {name, timeline:stringifyJSON(timeline)};
}
