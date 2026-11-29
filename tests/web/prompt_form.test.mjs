import {test} from 'node:test';
import assert from 'node:assert/strict';
import {formHarness} from './prompt_form_fixture.mjs';
import {findAll,buttonNamed} from './fake_dom.mjs';
import {SHOT_FIELDS,readPromptFields} from '../../web/h3c_prompt_fields.mjs';

const formField=(h,label)=>findAll(h.panel.root,n=>n.getAttribute?.('aria-label')===label)[0];
const openAll=(h)=>{
  for(const details of findAll(h.panel.root,n=>n.tagName==='DETAILS'))details.open=true;
};

test('opening and redrawing an empty form does not invent prompt content or history',()=>{
  const h=formHarness({prompt:''});h.panel.render();
  assert.equal(h.stored().boxes[0].prompt,'');assert.equal(h.history.entries.length,1);
});

test('all 37 SHOT_FIELDS and structured sections remain editable across the 2-tier disclosure with lossless Shot size and Camera position round-trip',()=>{
  const empty=formHarness({prompt:''});
  const tier1Empty=findAll(empty.panel.root,n=>n.tagName==='DETAILS'&&n.classList?.contains?.('h3pf-structured'))[0];
  const tier2Empty=findAll(empty.panel.root,n=>n.tagName==='DETAILS'&&n.classList?.contains?.('h3pf-advanced'))[0];
  assert.ok(tier1Empty,'Tier 1 structured <details> exists');
  assert.ok(tier2Empty,'Tier 2 advanced <details> exists');
  assert.equal(tier1Empty.open,false,'Tier 1 closed by default');
  assert.equal(tier2Empty.open,false,'Tier 2 closed by default');
  assert.equal(findAll(empty.panel.root,n=>n.getAttribute?.('role')==='tab').length,0,'zero horizontal sub-tabs inside PromptFormPanel');
  assert.equal(empty.stored().boxes[0].prompt,'','empty prompt stays empty');

  const h=formHarness({prompt:'integrated_multimodal_description:\n[Shot 1] A room.'});
  const tier1=findAll(h.panel.root,n=>n.tagName==='DETAILS'&&n.classList?.contains?.('h3pf-structured'))[0];
  const tier2=findAll(h.panel.root,n=>n.tagName==='DETAILS'&&n.classList?.contains?.('h3pf-advanced'))[0];
  assert.equal(tier1.open,false);
  assert.equal(tier2.open,false);
  openAll(h);
  h.panel.render();

  const advGroups=findAll(tier2,n=>n.tagName==='DETAILS'&&n.classList?.contains?.('h3pf-adv-group'));
  assert.equal(advGroups.length,5,'Tier 2 exposes exactly 5 advanced groups');
  assert.deepEqual(
    advGroups.map(g=>g.children.find(c=>c.tagName==='SUMMARY')?.textContent?.trim()),
    ['Action & Timing','Camera Optics','Effects & Lighting','Acting & Performance','Continuity & Analysis'],
  );

  // Collect every Shot 1 field key across Tier 1 + Tier 2 (plus dialogue control for 'dialogue')
  const labels=findAll(h.panel.root,n=>/^Shot 1 /.test(n.getAttribute?.('aria-label')??''))
    .map(n=>n.getAttribute('aria-label').slice(7).replace(/ 1\b/,' N'));
  const shownPrefixes=new Set(labels);
  // Dialogue is represented by the dialogue section/button when manual or cues mode
  const hasDialogueControl=findAll(h.panel.root,n=>/dialogue/i.test(n.textContent||n.getAttribute?.('aria-label')||'')).length>0;
  if(hasDialogueControl)shownPrefixes.add('Dialogue');
  const missing=SHOT_FIELDS.map(f=>f.prefix).filter(p=>!shownPrefixes.has(p));
  assert.deepEqual(missing,[],'all 37 SHOT_FIELDS keys are present with 0 missing');

  // Separate Shot size and Camera position lines round-trip through readPromptFields cleanly
  h.input('Shot 1 Shot size','Close-up');
  h.input('Shot 1 Camera position','Low angle');
  const emitted=h.stored().boxes[0].prompt;
  assert.match(emitted,/^Shot size: Close-up$/m);
  assert.match(emitted,/^Camera position: Low angle$/m);
  const parsed=readPromptFields(emitted);
  const cues=parsed.sections.flatMap(s=>s.entries).filter(e=>e.kind==='cue');
  assert.equal(cues.find(e=>e.value.key==='shot_size')?.value.text,'Close-up');
  assert.equal(cues.find(e=>e.value.key==='camera_position')?.value.text,'Low angle');

  // Closing and reopening Tier 2 never deletes or prompts to delete existing advanced cues
  let confirmCalls=0;
  globalThis.confirm=()=>{confirmCalls++;return true;};
  try {
    const t2Now=findAll(h.panel.root,n=>n.tagName==='DETAILS'&&n.classList?.contains?.('h3pf-advanced'))[0];
    t2Now.open=false;
    h.panel.render();
    assert.equal(confirmCalls,0,'closing Tier 2 never prompts');
    assert.equal(h.stored().boxes[0].prompt,emitted,'closing Tier 2 never deletes advanced cues');
    findAll(h.panel.root,n=>n.tagName==='DETAILS'&&n.classList?.contains?.('h3pf-advanced'))[0].open=true;
    h.panel.render();
    assert.equal(formField(h,'Shot 1 Shot size').value,'Close-up');
    assert.equal(formField(h,'Shot 1 Camera position').value,'Low angle');
  } finally {
    delete globalThis.confirm;
  }
});

test('new definition rows expose a type selector and source picker',()=>{
  const h=formHarness({prompt:'subject_definitions:\n<Subject 1> is Mara.'});
  openAll(h);
  buttonNamed(h.panel.root,'Add definition').click();
  const types=findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Definition type')[0];
  assert.ok(types);
  assert.deepEqual(types.options.map(o=>o.value).filter(Boolean),['subject','image','video','audio']);
});

test('a Basic description field replaces only the selected definition',()=>{
  const h=formHarness({prompt:'subject_definitions:\n<Subject 1> is Mara.\n\ncustom_section: Keep this.'});
  openAll(h);
  h.input('<Subject 1> description','Mara in a blue coat.');
  assert.equal(h.stored().boxes[0].prompt,'subject_definitions:\n<Subject 1> is Mara in a blue coat.\n\ncustom_section: Keep this.');
});

test('each duplicate Existing text region edits only its own text',()=>{
  const h=formHarness({prompt:'summary: One.\nsummary: Two.\ndetailed_description:\n[Shot 1] A room.'});
  openAll(h);
  const areas=findAll(h.panel.root,n=>n.tagName==='TEXTAREA'&&n.getAttribute('aria-label')==='Existing text');
  assert.deepEqual(areas.map(a=>a.value),['summary: One.','summary: Two.']);
  areas[1].value='summary: Two, edited.';areas[1].fire('input');
  assert.equal(h.stored().boxes[0].prompt,'summary: One.\nsummary: Two, edited.\ndetailed_description:\n[Shot 1] A room.');
});

test('summary task types are a multiple selection that generates the expected prefix',()=>{
  const h=formHarness({prompt:'summary:\nA pause.'});
  openAll(h);
  const input=findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Task types')[0];
  assert.equal(input.multiple,true);
  input.options[0].selected=true;input.options[1].selected=true;input.fire('change');
  assert.equal(h.stored().boxes[0].prompt,'summary:\n[keyframe completion + reference generation] A pause.');
});

test('invalid shot starts stay local and prevent navigation and generation until discarded',async()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] A room.\n[Shot 2] At 00:02.000, the camera cuts to a doorway.';
  const h=formHarness({prompt});h.editor.state.boxes.push({...h.editor.state.boxes[0],id:'b'});
  openAll(h);
  h.input('Shot 2 start (seconds)','-1');
  assert.equal(h.stored().boxes[0].prompt,prompt);assert.equal(h.panel.canLeave(),false);
  h.editor.select(1);assert.equal(h.editor.selected,0);
  await h.editor.queueBox(1);assert.equal(h.queued(),0);
  h.panel.render();assert.equal(findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Shot 2 start (seconds)')[0].value,'-1');
  h.panel.discardDrafts();assert.equal(h.panel.canLeave(),true);assert.equal(h.stored().boxes[0].prompt,prompt);
});

test('later starts serialize clean seconds while Shot 1 never has a timestamp input',()=>{
  const h=formHarness({prompt:'integrated_multimodal_description:\n[Shot 1] A room.\n[Shot 2] At 00:02.000, the camera cuts to a doorway.'});
  openAll(h);
  assert.equal(findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Shot 1 start (seconds)').length,0);
  h.input('Shot 2 start (seconds)','2.5');
  assert.match(h.stored().boxes[0].prompt,/At 00:02\.500,/);assert.equal(h.panel.hasDrafts(),false);
});

test('a project or history reload explicitly discards an incompatible structural draft',()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] A room.\n[Shot 2] At 00:02.000, the camera cuts to a doorway.';
  const h=formHarness({prompt});const saved=JSON.stringify(h.stored());
  openAll(h);
  h.input('Shot 2 start (seconds)','-1');
  h.editor.host.read=()=>saved;h.editor.replacements={close(){}};h.editor.cast={changed(){}};h.editor.render=()=>h.panel.render();
  h.editor.load();
  assert.equal(h.panel.hasDrafts(),false);assert.equal(h.stored().boxes[0].prompt,prompt);
  assert.match(h.panel.root.textContent,/discarded.*history/i);
});

test('effects group supports repeatable Effect N slots',()=>{
  const h=formHarness({prompt:'integrated_multimodal_description:\n[Shot 1] A room.'});
  openAll(h);
  assert.ok(formField(h,'Shot 1 Effect 1'));assert.equal(formField(h,'Shot 1 Effect 2'),undefined);
  buttonNamed(h.panel.root,'Add Shot 1 effect').click();
  assert.ok(formField(h,'Shot 1 Effect 2 trigger'));
});

test('retention relationship is a choice of H3 markers with a Custom option that keeps imported markers',()=>{
  const h=formHarness({prompt:'subject_definitions:\n<Subject 1> is a woman.\n\nretention_analysis:\n<Subject 1> (appears in [Shot 1]): close_enough - Keeps the coat.\n\ndetailed_description:\n[Shot 1] A room.'});
  openAll(h);
  const field=label=>formField(h,label),prompt=()=>h.stored().boxes[0].prompt;
  assert.equal(field('Relationship').tagName,'SELECT');
  assert.deepEqual(field('Relationship').options.map(o=>o.value).slice(1),['fully_preserved','partially_preserved','attribute_transfer','weak_reference','__custom']);
  assert.equal(field('Relationship').value,'__custom');assert.equal(field('Custom relationship').value,'close_enough');
  h.input('Relationship','partially_preserved');
  assert.match(prompt(),/\): partially_preserved - Keeps the coat\./);assert.equal(field('Custom relationship'),undefined);
  h.input('Relationship','__custom');
  assert.equal(field('Relationship').value,'__custom');assert.equal(field('Custom relationship').value,'');
  h.input('Custom relationship','newly_generated');
  assert.match(prompt(),/\): newly_generated - Keeps the coat\./);
});

test('manual dialogue is an explicit choice and never duplicates recording-owned lines',()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] She waits.';
  const h=formHarness({prompt});
  openAll(h);
  assert.match(h.panel.root.textContent,/recording cues/i);
  assert.equal(findAll(h.panel.root,n=>n.tagName==='BUTTON'&&n.textContent==='Add dialogue').length,0);
  buttonNamed(h.panel.root,'Use typed dialogue').click();
  assert.equal(h.stored().boxes[0].dialogue,'manual');assert.equal(h.stored().boxes[0].prompt,prompt);
  buttonNamed(h.panel.root,'Add dialogue').click();
  assert.equal(h.stored().boxes[0].prompt,prompt);
});

test('dialogue metadata can be filled one field at a time before spoken text is added',()=>{
  const h=formHarness({prompt:'integrated_multimodal_description:\n[Shot 1] She waits.'});
  openAll(h);
  buttonNamed(h.panel.root,'Use typed dialogue').click();buttonNamed(h.panel.root,'Add dialogue').click();
  h.input('Shot 1 dialogue 1 speaker IDs','S1');h.input('Shot 1 dialogue 1 language','English');
  h.input('Shot 1 dialogue 1 speaker','<Subject 1>');h.input('Shot 1 dialogue 1 words','Hello.');
  assert.ok(h.stored().boxes[0].prompt.includes('<Subject 1> (S1) says: <d>[English] Hello.</d>'));
  assert.equal(h.panel.hasDrafts(),false);
});

test('core camera movement ComboField writes directly to its shot',()=>{
  const h=formHarness({prompt:'integrated_multimodal_description:\n[Shot 1] She waits.'});
  openAll(h);
  h.input('Shot 1 Camera movement','A slow orbit');
  assert.match(h.stored().boxes[0].prompt,/\[Shot 1\] She waits\.\nCamera movement: A slow orbit/);
});
