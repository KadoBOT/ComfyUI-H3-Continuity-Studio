import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const web = fileURLToPath(new URL('../../web/', import.meta.url));
// Task 2 changes this to ['h3c_film_core.mjs'].
const ROOTS = ['h3c_timeline_model.mjs', 'h3c_take_rules.mjs'];
// `window` alone is allowed: the model names an audio window that way.
const FORBIDDEN = [/\bdocument\b/, /\bHTMLElement\b/, /\bcreateElement(NS)?\b/, /\bquerySelector(All)?\b/,
  /\baddEventListener\b/, /\blocalStorage\b/, /(?<![.\w])(?:confirm|alert)\s*\(/,
  /\bglobalThis\.(?:window|document|confirm|alert)\b/,
  /\bwindow\.(?:document|location|addEventListener|innerWidth|innerHeight|matchMedia|localStorage|confirm|alert|requestAnimationFrame|getComputedStyle)\b/];
const read = name => fs.readFileSync(path.join(web, name), 'utf8');

function graph(roots) {
  const seen = new Set(), queue = [...roots];
  while (queue.length) {
    const name = queue.pop();
    if (seen.has(name)) continue;
    seen.add(name);
    for (const match of read(name).matchAll(/(?:from|import\()\s*['"]\.\/(h3c_\w+\.m?js)/g)) queue.push(match[1]);
  }
  return [...seen].sort();
}

test('the film core and everything it imports never touch the page', () => {
  const hits = graph(ROOTS).flatMap(name => read(name).split('\n').flatMap((line, index) =>
    line.trim().startsWith('//') || !FORBIDDEN.some(rule => rule.test(line)) ? [] : [`${name}:${index + 1}`]));
  assert.deepEqual(hits, []);
});

test('the graph leaves the DOM modules out', () => {
  const names = graph(ROOTS);
  for (const name of ['h3c_still_prompt_preparation.mjs', 'h3c_icons.mjs', 'h3c_dom.mjs', 'h3c_takes.mjs']) {
    assert.equal(names.includes(name), false, name);
  }
});
