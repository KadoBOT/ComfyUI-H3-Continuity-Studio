// For tests that build a whole Classic editor: importing this installs the fake page, adds the element methods
// the editor calls that the fake element lacks, and loads the editor.
import {installDom} from './fake_dom.mjs';
import {hostOn} from '../js/film_core_helpers.mjs';

installDom();
const element = Object.getPrototypeOf(document.createElement('div'));
element.getBoundingClientRect ??= () => ({left: 0, top: 0, right: 900, bottom: 100, width: 900, height: 100});
if (!('validity' in element)) Object.defineProperty(element, 'validity', {get: () => ({valid: true})});
element.querySelectorAll ??= () => [];
element.querySelector ??= () => null;
element.setCustomValidity ??= () => {};
element.focus ??= () => {};

export const {TimelineEditor} = await import('../../web/h3c_timeline_editor.mjs');

export function editorOn(text, services = {}) {
  const host = hostOn(text, services);
  return {editor: new TimelineEditor(host), host};
}
