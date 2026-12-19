// Shared by the film core's tests: a film as JSON text, a clip, a host that records what the core asks of it,
// and a core on that host with its events collected.
import {FilmCore} from '../../web/h3c_film_core.mjs?v=b0c510a2401d';

export const film = (boxes, extra = {}) => JSON.stringify({version: 1, prompt: '', boxes, ...extra});
export const clip = (id, extra = {}) => ({id, frames: 96, prompt: `Clip ${id}.`, seed: 1, ...extra});

export function hostOn(text, services = {}) {
  return {text, writes: [], changes: 0, queued: [],
    read() { return this.text; },
    write(next, typing = false) { this.text = next; this.writes.push({text: next, typing}); },
    context: () => 39, connected: () => ({images: [], audios: [], videos: [], video_audios: []}),
    viewUrl: file => `/view?filename=${file.filename}`,
    changed() { this.changes += 1; }, hasVideo: () => true,
    async queue(...args) { this.queued.push(args); }, ...services};
}

export function coreOn(text, services = {}) {
  const host = hostOn(text, services), core = new FilmCore(host), events = [];
  core.subscribe(event => events.push(event));
  return {core, host, events};
}
