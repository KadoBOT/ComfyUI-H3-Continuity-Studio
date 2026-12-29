import {test} from 'node:test';
import assert from 'node:assert/strict';
import {formHarness} from './prompt_form_fixture.mjs';
import {findAll,buttonNamed} from './fake_dom.mjs';
import {SHOT_FIELDS} from '../../web/h3c_prompt_fields.mjs';
test('opening and redrawing an empty form does not invent prompt content or history',()=>{
  const h=formHarness({prompt:''});h.panel.render();
  assert.equal(h.stored().boxes[0].prompt,'');assert.equal(h.history.entries.length,1);
});
test('new definition rows expose a type selector and source picker',()=>{
  const h=formHarness({prompt:'subject_definitions:\n<Subject 1> is Mara.'});
  buttonNamed(h.panel.root,'Add subject / reference').click();
  const types=findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Definition type')[0];
  assert.ok(types);
  assert.deepEqual(types.options.map(o=>o.value).filter(Boolean),['subject','image','video','audio']);
});
test('a Basic description field replaces only the selected definition',()=>{
  const h=formHarness({prompt:'subject_definitions:\n<Subject 1> is Mara.\n\ncustom_section: Keep this.'});
  h.input('<Subject 1> description','Mara in a blue coat.');
  assert.equal(h.stored().boxes[0].prompt,'subject_definitions:\n<Subject 1> is Mara in a blue coat.\n\ncustom_section: Keep this.');
});
test('each duplicate Existing text region edits only its own text',()=>{
  const h=formHarness({prompt:'summary: One.\nsummary: Two.\ndetailed_description:\n[Shot 1] A room.'});
  h.panel.section='existing';h.panel.render();
  const areas=findAll(h.panel.root,n=>n.tagName==='TEXTAREA'&&n.getAttribute('aria-label')==='Existing text');
  assert.deepEqual(areas.map(a=>a.value),['summary: One.','summary: Two.']);
  areas[1].value='summary: Two, edited.';areas[1].fire('input');
  assert.equal(h.stored().boxes[0].prompt,'summary: One.\nsummary: Two, edited.\ndetailed_description:\n[Shot 1] A room.');
});
test('summary task types are a multiple selection that generates the expected prefix',()=>{
  const h=formHarness({prompt:'summary:\nA pause.'});
  const input=findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Task types')[0];
  assert.equal(input.multiple,true);
  input.options[0].selected=true;input.options[1].selected=true;input.fire('change');
  assert.equal(h.stored().boxes[0].prompt,'summary:\n[keyframe completion + reference generation] A pause.');
});
test('invalid shot starts stay local and prevent navigation and generation until discarded',async()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] A room.\n[Shot 2] At 00:02.000, the camera cuts to a doorway.';
  const h=formHarness({prompt});h.editor.state.boxes.push({...h.editor.state.boxes[0],id:'b'});
  h.input('Shot 2 start (seconds)','-1');
  assert.equal(h.stored().boxes[0].prompt,prompt);assert.equal(h.panel.canLeave(),false);
  h.editor.select(1);assert.equal(h.editor.selected,0);
  await h.editor.queueBox(1);assert.equal(h.queued(),0);
  h.panel.render();assert.equal(findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Shot 2 start (seconds)')[0].value,'-1');
  h.panel.discardDrafts();assert.equal(h.panel.canLeave(),true);assert.equal(h.stored().boxes[0].prompt,prompt);
});
test('later starts serialize clean seconds while Shot 1 never has a timestamp input',()=>{
  const h=formHarness({prompt:'integrated_multimodal_description:\n[Shot 1] A room.\n[Shot 2] At 00:02.000, the camera cuts to a doorway.'});
  assert.equal(findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Shot 1 start (seconds)').length,0);
  h.input('Shot 2 start (seconds)','2.5');
  assert.match(h.stored().boxes[0].prompt,/At 00:02\.500,/);assert.equal(h.panel.hasDrafts(),false);
});
test('a project or history reload explicitly discards an incompatible structural draft',()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] A room.\n[Shot 2] At 00:02.000, the camera cuts to a doorway.';
  const h=formHarness({prompt});const saved=JSON.stringify(h.stored());
  h.input('Shot 2 start (seconds)','-1');
  h.editor.host.read=()=>saved;h.editor.replacements={close(){}};h.editor.cast={changed(){}};h.editor.render=()=>h.panel.render();
  h.editor.load();
  assert.equal(h.panel.hasDrafts(),false);assert.equal(h.stored().boxes[0].prompt,prompt);
  assert.match(h.panel.root.textContent,/discarded.*history/i);
});
const advancedSwitch=h=>findAll(h.panel.root,n=>n.getAttribute?.('role')==='switch'&&/^Advanced/.test(n.textContent))[0];
const formField=(h,label)=>findAll(h.panel.root,n=>n.getAttribute?.('aria-label')===label)[0];
const tabNames=h=>findAll(h.panel.root,n=>n.getAttribute?.('role')==='tab').map(n=>n.textContent);
const openTab=(h,name)=>findAll(h.panel.root,n=>n.getAttribute?.('role')==='tab'&&n.textContent===name)[0].click();
test('Advanced adds a tab per detail category, each listing every shot with all of its fields ready to fill',()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] A room.\nStyle: Live-action\n[Shot 2] At 00:03.000, the camera cuts to a doorway.';
  const h=formHarness({prompt}),field=label=>formField(h,label);
  assert.deepEqual(tabNames(h),['Subjects & references','Summary','Reference retention','Shots','Soundscape','Background music']);
  assert.equal(field('Shot 1 add detail'),undefined);
  advancedSwitch(h).click();
  assert.deepEqual(tabNames(h),['Subjects & references','Summary','Reference retention','Shots','Action','Camera','Effects','Lighting','Acting','Continuity','Soundscape','Background music']);
  assert.equal(h.stored().boxes[0].prompt,prompt);
  openTab(h,'Camera');
  for(const shot of [1,2])for(const name of ['Composition','Shot size','Camera position','Camera movement','Camera direction','Camera speed','Camera amplitude','Camera subject','Focus','Depth of field'])
    assert.equal(field(`Shot ${shot} ${name}`).value,'',`Shot ${shot} ${name}`);
  assert.equal(field('Shot 1 Lighting'),undefined);
  h.input('Shot 2 Focus','Rack to the doorway');
  assert.equal(h.stored().boxes[0].prompt,prompt+'\nFocus: Rack to the doorway');
  assert.equal(field('Shot 2 Focus').value,'Rack to the doorway');
  h.input('Shot 2 Focus','Rack to the doorway handle');
  assert.equal(h.stored().boxes[0].prompt,prompt+'\nFocus: Rack to the doorway handle');
  openTab(h,'Effects');
  assert.ok(field('Shot 1 Effect 1'));assert.equal(field('Shot 1 Effect 2'),undefined);
  findAll(h.panel.root,n=>n.tagName==='BUTTON'&&n.textContent==='Add Shot 1 effect')[0].click();
  assert.ok(field('Shot 1 Effect 2 trigger'));
  openTab(h,'Shots');
  assert.equal(field('Shot 2 Focus'),undefined);
  assert.equal(field('Shot 1 add detail'),undefined);
  assert.equal(field('Shot 1 Style').value,'Live-action');
});
test('every advanced shot detail has a category tab',()=>{
  const h=formHarness({prompt:'integrated_multimodal_description:\n[Shot 1] A room.'});
  advancedSwitch(h).click();
  const shown=new Set();
  for(const name of ['Action','Camera','Effects','Lighting','Acting','Continuity']) {
    openTab(h,name);
    for(const node of findAll(h.panel.root,n=>/^Shot 1 /.test(n.getAttribute?.('aria-label')??'')))shown.add(node.getAttribute('aria-label').slice(7).replace(/ 1\b/,' N'));
  }
  assert.deepEqual(SHOT_FIELDS.filter(f=>f.advanced).map(f=>f.prefix).filter(p=>!shown.has(p)),[]);
});
test('Advanced is on while the clip has advanced details; off removes them immediately with an Undo toast until it is on again',()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] A room.\nStyle: Live-action\nLighting: Warm window light\nGaze: Down at the floor';
  const h=formHarness({prompt}),advanced=()=>advancedSwitch(h),field=label=>formField(h,label);
  const toasts=[];
  h.editor.host.showUndoToast=(message,opts)=>{toasts.push({message,opts});};
  const legend=advanced().parentNode.parentNode;
  assert.equal(legend.tagName,'LEGEND');assert.equal(h.panel.root.childNodes.find(n=>n.tagName==='LEGEND'),legend);
  assert.equal(advanced().getAttribute('aria-checked'),'true');
  openTab(h,'Lighting');assert.equal(field('Shot 1 Lighting').value,'Warm window light');
  openTab(h,'Acting');assert.equal(field('Shot 1 Gaze').value,'Down at the floor');
  let confirmCalled=false;
  globalThis.confirm=()=>{confirmCalled=true;return false;};
  try {
    advanced().click();
  } finally {
    delete globalThis.confirm;
  }
  assert.equal(confirmCalled,false,'Advanced OFF must not invoke globalThis.confirm');
  assert.equal(advanced().getAttribute('aria-checked'),'false');
  assert.equal(h.stored().boxes[0].prompt,'integrated_multimodal_description:\n[Shot 1] A room.\nStyle: Live-action');
  assert.equal(toasts.length,1);
  assert.match(toasts[0].message,/Lighting, Gaze/);
  assert.deepEqual(tabNames(h).filter(n=>['Lighting','Acting'].includes(n)),[]);
  assert.equal(field('Shot 1 Gaze'),undefined);assert.equal(field('Shot 1 Style').value,'Live-action');
  assert.equal(field('Shot 1 add detail'),undefined);
  advanced().click();
  assert.equal(h.stored().boxes[0].prompt,prompt);
  openTab(h,'Lighting');assert.equal(field('Shot 1 Lighting').value,'Warm window light');
  assert.equal(h.history.entries.length,3);
});
test('Advanced brings removed details back into their shot after other edits, and an empty clip turns it on without changing text',()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] A room.\nStyle: Live-action\nLighting: Warm window light';
  const h=formHarness({prompt}),advanced=()=>advancedSwitch(h),field=label=>formField(h,label);
  advanced().click();h.input('Shot 1 Style','3D CG');advanced().click();
  assert.equal(h.stored().boxes[0].prompt,'integrated_multimodal_description:\n[Shot 1] A room.\nStyle: 3D CG\nLighting: Warm window light');
  const basic=formHarness({prompt:'integrated_multimodal_description:\n[Shot 1] A room.'});
  assert.equal(advancedSwitch(basic).getAttribute('aria-checked'),'false');
  advancedSwitch(basic).click();
  assert.equal(advancedSwitch(basic).getAttribute('aria-checked'),'true');
  openTab(basic,'Lighting');assert.equal(formField(basic,'Shot 1 Atmosphere').value,'');
  advancedSwitch(basic).click();
  assert.equal(findAll(basic.panel.root,n=>n.getAttribute?.('role')==='tab'&&n.getAttribute('aria-selected')==='true')[0].textContent,'Shots');
  assert.equal(advancedSwitch(basic).getAttribute('aria-checked'),'false');
  assert.equal(basic.stored().boxes[0].prompt,'integrated_multimodal_description:\n[Shot 1] A room.');assert.equal(basic.history.entries.length,1);
});
test('on a read-only Timeline Advanced only shows or hides details and never changes the prompt',()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] A room.\nLighting: Warm window light';
  const h=formHarness({prompt});Object.defineProperty(h.editor,'readOnly',{value:['scene-map-1']});h.panel.render();
  assert.equal(advancedSwitch(h).getAttribute('aria-checked'),'true');
  openTab(h,'Lighting');assert.equal(formField(h,'Shot 1 Lighting').value,'Warm window light');
  advancedSwitch(h).click();
  assert.equal(advancedSwitch(h).getAttribute('aria-checked'),'false');assert.equal(formField(h,'Shot 1 Lighting'),undefined);
  assert.ok(!tabNames(h).includes('Lighting'));
  assert.match(advancedSwitch(h).textContent,/1 hidden/);assert.equal(h.stored().boxes[0].prompt,prompt);
});
test('retention relationship is a choice of H3 markers with a Custom option that keeps imported markers',()=>{
  const h=formHarness({prompt:'subject_definitions:\n<Subject 1> is a woman.\n\nretention_analysis:\n<Subject 1> (appears in [Shot 1]): close_enough - Keeps the coat.\n\ndetailed_description:\n[Shot 1] A room.'});
  h.panel.section='retention_analysis';h.panel.render();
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
test('prompt section tabs are icon and text tabs in the Studio section tab style',()=>{
  const h=formHarness({prompt:'integrated_multimodal_description:\n[Shot 1] A room.'});
  const list=findAll(h.panel.root,n=>n.getAttribute?.('role')==='tablist')[0];
  assert.match(list.className,/h3ct-section-tabs/);
  const tabs=findAll(list,n=>n.getAttribute?.('role')==='tab');
  assert.ok(tabs.length>=6);
  for(const tab of tabs) {
    assert.equal(tab.childNodes[0].tagName.toLowerCase(),'svg');
    assert.equal(tab.childNodes[1].className,'h3ci-caption');assert.ok(tab.childNodes[1].textContent);
  }
});
test('manual dialogue is an explicit choice when recording cues exist and one-click when no cues exist',()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] She waits.';
  const h=formHarness({prompt});
  // With no recording cues, banner stays hidden and Add dialogue switches to manual in one click
  assert.doesNotMatch(h.panel.root.textContent,/recording cues/i);
  assert.ok(buttonNamed(h.panel.root,'Add dialogue'));

  // When timeline has recording cues, banner appears and Add dialogue is gated behind Use typed dialogue
  h.editor.state.dialogue={cues:[{id:'cue-1',start:0,end:24,text:'Recorded line'}]};
  h.panel.render();
  assert.match(h.panel.root.textContent,/recording cues/i);
  assert.equal(findAll(h.panel.root,n=>n.tagName==='BUTTON'&&n.textContent==='Add dialogue').length,0);
  buttonNamed(h.panel.root,'Use typed dialogue').click();
  assert.equal(h.stored().boxes[0].dialogue,'manual');assert.equal(h.stored().boxes[0].prompt,prompt);
  buttonNamed(h.panel.root,'Add dialogue').click();
  assert.equal(h.stored().boxes[0].prompt,prompt);
});
test('pre-existing legacy dialogue rows stay editable when video.dialogue is unset and zero recording cues exist',()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] She waits. <Subject 1> (S1) says: <d>[English] Hello there.</d>';
  const h=formHarness({prompt});
  const row=findAll(h.panel.root,n=>n.tagName==='FIELDSET'&&n.classList?.contains('h3pf-dlg-row'))[0];
  assert.ok(row,'Expected pre-existing legacy dialogue fieldset');
  assert.equal(row.disabled,false,'Legacy dialogue fieldset must be enabled when zero cues exist');
  const removeBtn=findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Remove dialogue')[0];
  assert.equal(removeBtn.disabled,false);
  assert.notEqual(h.stored().boxes[0].dialogue,'manual');
  h.input('Shot 1 dialogue 1 words','Hello again.');
  assert.equal(h.stored().boxes[0].dialogue,'manual');
  assert.match(h.stored().boxes[0].prompt,/Hello again\./);

  const hDel=formHarness({prompt});
  assert.notEqual(hDel.stored().boxes[0].dialogue,'manual');
  findAll(hDel.panel.root,n=>n.getAttribute?.('aria-label')==='Remove dialogue')[0].click();
  assert.equal(hDel.stored().boxes[0].dialogue,'manual');
  assert.doesNotMatch(hDel.stored().boxes[0].prompt,/Hello there\./);
});
test('dialogue metadata can be filled one field at a time before spoken text is added',()=>{
  const h=formHarness({prompt:'integrated_multimodal_description:\n[Shot 1] She waits.'});
  buttonNamed(h.panel.root,'Add dialogue').click();
  assert.equal(h.stored().boxes[0].dialogue,'manual');
  h.input('Shot 1 dialogue 1 speaker IDs','S1');h.input('Shot 1 dialogue 1 language','English');
  h.input('Shot 1 dialogue 1 speaker','<Subject 1>');h.input('Shot 1 dialogue 1 words','Hello.');
  assert.ok(h.stored().boxes[0].prompt.includes('<Subject 1> (S1) says: <d>[English] Hello.</d>'));
  assert.equal(h.panel.hasDrafts(),false);
});
test('an optional camera field on the Camera tab writes to its own shot',()=>{
  const h=formHarness({prompt:'integrated_multimodal_description:\n[Shot 1] She waits.'});
  advancedSwitch(h).click();openTab(h,'Camera');
  h.input('Shot 1 Camera movement','A slow orbit');
  assert.match(h.stored().boxes[0].prompt,/\[Shot 1\] She waits\.\nCamera movement: A slow orbit/);
});
test('existing prompts with Camera movement, Composition, or Action auto-enable Advanced and populate their tabs',()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] She waits.\nComposition: Wide shot\nAction: She steps forward\nCamera movement: Push In';
  const h=formHarness({prompt}),field=label=>formField(h,label);
  assert.equal(advancedSwitch(h).getAttribute('aria-checked'),'true');
  assert.equal(h.stored().boxes[0].prompt,prompt);
  openTab(h,'Camera');
  assert.equal(field('Shot 1 Composition').value,'Wide shot');
  assert.equal(field('Shot 1 Camera movement').value,'Push In');
  openTab(h,'Action');
  assert.equal(field('Shot 1 Action').value,'She steps forward');
});
test('Action tab supports adding repeatable actions and survives clearing Action 1 while Action 2 remains',()=>{
  const h=formHarness({prompt:'integrated_multimodal_description:\n[Shot 1] A room.'}),field=label=>formField(h,label);
  advancedSwitch(h).click();openTab(h,'Action');
  h.input('Shot 1 Action','She lifts the cup');
  assert.equal(h.stored().boxes[0].prompt,'integrated_multimodal_description:\n[Shot 1] A room.\nAction: She lifts the cup');
  buttonNamed(h.panel.root,'Add Shot 1 action').click();
  h.input('Shot 1 Action 2','She sets it down');
  assert.equal(h.stored().boxes[0].prompt,'integrated_multimodal_description:\n[Shot 1] A room.\nAction 1: She lifts the cup\nAction 2: She sets it down');
  h.input('Shot 1 Action 1','');
  assert.equal(h.stored().boxes[0].prompt,'integrated_multimodal_description:\n[Shot 1] A room.\n\nAction 2: She sets it down');
  assert.equal(field('Shot 1 Action 2').value,'She sets it down');
  h.input('Shot 1 Action 2','She sets it gently down');
  assert.match(h.stored().boxes[0].prompt,/Action 2: She sets it gently down/);
});
test('Soundscape tab edits per-shot Scene sound independently of Include in prompt and updates empty state',()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] A room.\n\noverall_soundscape: Rain.';
  const h=formHarness({prompt}),field=label=>formField(h,label);
  openTab(h,'Soundscape');
  h.input('Shot 1 Scene sound','Footsteps on gravel');
  assert.match(h.stored().boxes[0].prompt,/\[Shot 1\] A room\.\nScene sound: Footsteps on gravel/);
  const include=findAll(h.panel.root,n=>n.getAttribute?.('role')==='switch'&&/^Include in prompt/.test(n.textContent))[0];
  include.click();
  assert.match(h.stored().boxes[0].prompt,/Scene sound: Footsteps on gravel/);
  assert.doesNotMatch(h.stored().boxes[0].prompt,/Rain\./);
  assert.equal(field('Shot 1 Scene sound').value,'Footsteps on gravel');
  const soundTab=findAll(h.panel.root,n=>n.getAttribute?.('role')==='tab'&&n.textContent==='Soundscape')[0];
  assert.equal(soundTab.classList.contains('empty'),false);
});
test('duplicate Style, Scene sound, and Action cues show the Existing text hint on their owning tabs',()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] A room.\nStyle: A\nStyle: B\nAction: One\nAction: Two\nScene sound: Hum\nScene sound: Buzz';
  const h=formHarness({prompt}),field=label=>formField(h,label);
  assert.equal(field('Shot 1 Style'),undefined);
  assert.match(h.panel.root.textContent,/Style is written more than once in Shot 1/);
  openTab(h,'Soundscape');
  assert.equal(field('Shot 1 Scene sound'),undefined);
  assert.match(h.panel.root.textContent,/Scene sound is written more than once in Shot 1/);
  advancedSwitch(h).click();openTab(h,'Action');
  assert.equal(field('Shot 1 Action'),undefined);
  assert.match(h.panel.root.textContent,/Action is written more than once in Shot 1/);
});
test('on a read-only Timeline Style and Scene sound stay visible with Advanced off while Camera movement is hidden and counted',()=>{
  const prompt='integrated_multimodal_description:\n[Shot 1] A room.\nStyle: Live-action\nCamera movement: Pan Left\nScene sound: Distant traffic';
  const h=formHarness({prompt}),field=label=>formField(h,label);
  Object.defineProperty(h.editor,'readOnly',{value:['scene-map-1']});h.panel.render();
  assert.equal(advancedSwitch(h).getAttribute('aria-checked'),'true');
  advancedSwitch(h).click();
  assert.equal(advancedSwitch(h).getAttribute('aria-checked'),'false');
  assert.match(advancedSwitch(h).textContent,/1 hidden/);
  assert.ok(!tabNames(h).includes('Camera'));
  assert.equal(field('Shot 1 Style').value,'Live-action');
  openTab(h,'Soundscape');
  assert.equal(field('Shot 1 Scene sound').value,'Distant traffic');
  assert.equal(h.stored().boxes[0].prompt,prompt);
});
test('Action tab keeps duplicate singleton hints alongside numbered actions and never hides or collides with mixed Action + Action 1',()=>{
  const dup='integrated_multimodal_description:\n[Shot 1] A room.\nAction: One\nAction: Two\nAction 2: Three';
  const h1=formHarness({prompt:dup});
  openTab(h1,'Action');
  assert.match(h1.panel.root.textContent,/Action is written more than once in Shot 1/);
  assert.equal(formField(h1,'Shot 1 Action 2').value,'Three');
  const mixed='integrated_multimodal_description:\n[Shot 1] A room.\nAction: First\nAction 1: Numbered';
  const h2=formHarness({prompt:mixed});
  openTab(h2,'Action');
  assert.equal(formField(h2,'Shot 1 Action').value,'First');
  assert.equal(formField(h2,'Shot 1 Action 1').value,'Numbered');
  buttonNamed(h2.panel.root,'Add Shot 1 action').click();
  h2.input('Shot 1 Action 2','Second');
  assert.equal(h2.stored().boxes[0].prompt,'integrated_multimodal_description:\n[Shot 1] A room.\nAction: First\nAction 1: Numbered\nAction 2: Second');
});
test('Add shot creates detailed_description in canonical order when only subject_definitions exists',()=>{
  const h=formHarness({prompt:'subject_definitions:\n<Subject 1> is Mara.\n\noverall_soundscape:\nSoft rain.'});
  openTab(h,'Shots');
  buttonNamed(h.panel.root,'Add shot').click();
  assert.equal(h.stored().boxes[0].prompt,'subject_definitions:\n<Subject 1> is Mara.\n\ndetailed_description:\n[Shot 1]\n\noverall_soundscape:\nSoft rain.');
  assert.ok(formField(h,'Shot 1 description'));
  h.input('Shot 1 description','Mara stands by the window.');
  assert.equal(h.stored().boxes[0].prompt,'subject_definitions:\n<Subject 1> is Mara.\n\ndetailed_description:\n[Shot 1] Mara stands by the window.\n\noverall_soundscape:\nSoft rain.');
});
test('Advanced tabs and Scene sound work before any shot exists and scaffold Shot 1 in canonical order',()=>{
  const h=formHarness({prompt:'subject_definitions:\n<Subject 1> is Mara.'});
  advancedSwitch(h).click();
  openTab(h,'Camera');
  assert.doesNotMatch(h.panel.root.textContent,/Add a shot on the Shots tab first/);
  assert.equal(formField(h,'Shot 1 Camera movement').value,'');
  // Simply viewing the tab must not mutate the prompt
  assert.equal(h.stored().boxes[0].prompt,'subject_definitions:\n<Subject 1> is Mara.');
  h.input('Shot 1 Camera movement','Push In');
  assert.equal(h.stored().boxes[0].prompt,'subject_definitions:\n<Subject 1> is Mara.\n\ndetailed_description:\n[Shot 1]\nCamera movement: Push In');
  openTab(h,'Soundscape');
  h.input('Shot 1 Scene sound','Distant footsteps');
  assert.equal(h.stored().boxes[0].prompt,'subject_definitions:\n<Subject 1> is Mara.\n\ndetailed_description:\n[Shot 1]\nCamera movement: Push In\nScene sound: Distant footsteps');
  openTab(h,'Shots');
  h.input('Shot 1 description','Mara watches the door.');
  assert.equal(h.stored().boxes[0].prompt,'subject_definitions:\n<Subject 1> is Mara.\n\ndetailed_description:\n[Shot 1] Mara watches the door.\nCamera movement: Push In\nScene sound: Distant footsteps');
});
test('filling Camera first on an empty clip then adding a subject upgrades to detailed_description in canonical order',()=>{
  const h=formHarness({prompt:''});
  advancedSwitch(h).click();
  openTab(h,'Camera');
  h.input('Shot 1 Camera movement','Static Shot');
  assert.ok(h.stored().boxes[0].prompt_spec,'Editing an empty clip in Sections auto-initializes prompt_spec v1');
  assert.equal(h.stored().boxes[0].prompt,'integrated_multimodal_description:\n[Shot 1] The camera remains static.\n\noverall_soundscape:\nN/A\n\nnon_diegetic_music:\nN/A');
  openTab(h,'Subjects & references');
  buttonNamed(h.panel.root,'Add subject / reference').click();
  h.input('<Subject 1> description','Mara in a trench coat.');
  assert.equal(h.stored().boxes[0].prompt,'subject_definitions:\n<Subject 1> is Mara in a trench coat.\n\ndetailed_description:\n[Shot 1] The camera remains static.\n\noverall_soundscape:\nN/A\n\nnon_diegetic_music:\nN/A');
});
test('subject rows place icon actions in the label row and isolate Add controls in a section footer',()=>{
  const h=formHarness({prompt:'subject_definitions:\n<Subject 1> is Mara.'});
  h.editor.box().cast={'<Subject 1>':'e1'};
  h.panel.render();
  const labelRows=findAll(h.panel.root,n=>n.className==='h3pf-label-row');
  const actionBars=findAll(labelRows[0],n=>n.className==='h3pf-row-actions');
  assert.equal(actionBars.length,1);
  const icons=findAll(actionBars[0],n=>n.tagName==='BUTTON');
  assert.deepEqual(icons.map(b=>b.getAttribute('aria-label')),['Add source','Unlink from Cast','Remove entry']);
  for(const btn of icons)assert.ok(btn.classList.contains('h3pf-icon-btn'));
  // No duplicate Remove entry button outside the label row for definition rows
  assert.equal(findAll(h.panel.root,n=>n.tagName==='BUTTON'&&n.textContent==='Remove entry').length,1);
  // Section footer wraps Add subject / reference cleanly outside .h3pf-row
  const footers=findAll(h.panel.root,n=>n.className==='h3pf-section-footer');
  assert.equal(footers.length,1);
  assert.ok(buttonNamed(footers[0],'Add subject / reference'));
  const rows=findAll(h.panel.root,n=>n.className==='h3pf-row');
  assert.equal(findAll(rows[0],n=>n.className==='h3pf-section-footer').length,0);
});
test('isPromptAdvanced tracks Advanced toggle, existing advanced cues, and per-clip pins',()=>{
  const h=formHarness({prompt:'A plain prose prompt.'});
  h.editor.state.boxes.push({...h.editor.state.boxes[0],id:'b',prompt:'Another plain clip.'});
  assert.equal(h.editor.isPromptAdvanced(),false);
  advancedSwitch(h).click();
  assert.equal(h.editor.isPromptAdvanced(),true);
  // Switching to another clip without Advanced pinned or advanced cues reports false
  h.editor.selected=1;
  assert.equal(h.editor.isPromptAdvanced(),false);
  // Returning to the pinned clip still reports true even before re-rendering the form
  h.editor.selected=0;
  assert.equal(h.editor.isPromptAdvanced(),true);
  // Toggling Advanced back off clears the pin
  advancedSwitch(h).click();
  assert.equal(h.editor.isPromptAdvanced(),false);
  // A clip that already has advanced cues reports true even without a promptForm instance
  h.editor.state.boxes[1].prompt='integrated_multimodal_description:\n[Shot 1] Rainy street.\nLighting: Cool overcast';
  h.editor.promptForm=null;
  h.editor.selected=1;
  assert.equal(h.editor.isPromptAdvanced(),true);
});

test('Shot card Pick camera applies framing + movement atomically in one undo step and auto-pins Advanced',()=>{
  const h=formHarness({prompt:'integrated_multimodal_description:\n[Shot 1] Mara enters the hall.'});
  const beforeHistory=h.history.entries.length;
  const trigger=findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Pick camera for Shot 1')[0];
  assert.ok(trigger);
  trigger.click();
  const modal=h.panel.cameraPicker;
  assert.ok(modal?.isOpen());
  // Stage Low Over-the-Shoulder framing
  findAll(modal.root,n=>n.classList?.contains('h3cam-card')&&n.dataset.id==='comp-ots-low')[0].click();
  // Switch to Movement tab, pick 180° Arc -> Arc Left
  findAll(modal.root,n=>n.getAttribute?.('role')==='tab'&&/Movement/.test(n.textContent))[0].click();
  findAll(modal.root,n=>n.classList?.contains('h3cam-card')&&n.dataset.id==='move-arc-180')[0].click();
  findAll(modal.root,n=>n.classList?.contains('h3cam-vchip')&&n.textContent==='Arc Left')[0].click();
  buttonNamed(modal.root,'Apply to Shot 1').click();

  assert.equal(modal.isOpen(),false);
  assert.equal(h.history.entries.length,beforeHistory+1);
  assert.equal(advancedSwitch(h).getAttribute('aria-checked'),'true');
  const prompt=h.stored().boxes[0].prompt;
  assert.match(prompt,/Shot size: Medium close-up/);
  assert.match(prompt,/Composition: Low Over-the-Shoulder/);
  assert.match(prompt,/Camera position: Low angle/);
  assert.match(prompt,/Camera movement: Arc Shot/);
  assert.match(prompt,/Camera direction: Curved arc circling left around the subject/);
  assert.match(h.panel.root.textContent,/Medium close-up/);
  assert.match(h.panel.root.textContent,/Arc Shot/);

  // Re-opening the camera picker on the same shot remembers the selected framing and movement variant
  findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Pick camera for Shot 1')[0].click();
  assert.equal(modal.isOpen(),true);
  assert.equal(modal.stagedFramingId,'comp-ots-low');
  assert.equal(modal.stagedMovementId,'move-arc-180');
  assert.equal(modal.stagedVariantId,'arc-left');
  modal.close();
});

test('Advanced Camera browse buttons open matching tab, Static Shot clears stale direction, and Clear camera removes camera cues',()=>{
  const h=formHarness({
    prompt:'integrated_multimodal_description:\n[Shot 1] A corridor.\nShot size: Wide shot\nCamera movement: Pan Left\nCamera direction: Horizontal pivot left\nLighting: Cool overcast',
  });
  openTab(h,'Camera');
  const browseMove=findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Browse camera movement for Shot 1')[0];
  assert.ok(browseMove);
  browseMove.click();
  const modal=h.panel.cameraPicker;
  assert.equal(modal.mode,'movement');
  findAll(modal.root,n=>n.classList?.contains('h3cam-card')&&n.dataset.id==='move-static')[0].click();
  buttonNamed(modal.root,'Apply to Shot 1').click();

  let prompt=h.stored().boxes[0].prompt;
  assert.match(prompt,/Camera movement: Static Shot/);
  assert.doesNotMatch(prompt,/Camera direction:/);
  assert.match(prompt,/Lighting: Cool overcast/);

  const browseFraming=findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Browse framing for Shot 1')[0];
  assert.ok(browseFraming);
  browseFraming.click();
  assert.equal(modal.mode,'framing');
  buttonNamed(modal.root,'Clear camera').click();
  prompt=h.stored().boxes[0].prompt;
  assert.doesNotMatch(prompt,/Shot size:/);
  assert.doesNotMatch(prompt,/Camera movement:/);
  assert.match(prompt,/Lighting: Cool overcast/);
});

test('Camera picker respects read-only mode, unsaved drafts, stale prompt conflict, and dispose cleanup',()=>{
  const base='integrated_multimodal_description:\n[Shot 1] Room.\n[Shot 2] At 00:02.000, cut to door.';
  const h=formHarness({prompt:base});
  // Unsaved invalid shot start blocks opening picker
  h.input('Shot 2 start (seconds)','-1');
  findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Pick camera for Shot 1')[0].click();
  assert.equal(Boolean(h.panel.cameraPicker?.isOpen()),false);
  assert.match(h.panel.root.textContent,/unsaved field/i);
  h.panel.discardDrafts();

  // Mutating prompt while modal is open fails Apply cleanly with inline error
  findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Pick camera for Shot 1')[0].click();
  const modal=h.panel.cameraPicker;
  assert.equal(modal.isOpen(),true);
  findAll(modal.root,n=>n.classList?.contains('h3cam-card')&&n.dataset.id==='size-ws')[0].click();
  h.editor.video().prompt=base+'\nLighting: Backlight';
  buttonNamed(modal.root,'Apply to Shot 1').click();
  assert.equal(modal.isOpen(),true);
  assert.match(modal.root.textContent,/prompt changed/i);
  assert.doesNotMatch(h.editor.video().prompt,/Shot size:/);

  // Dispose closes open modal
  h.panel.dispose();
  assert.equal(modal.isOpen(),false);

  // Read-only disables picker trigger
  const ro=formHarness({prompt:base});
  Object.defineProperty(ro.editor,'readOnly',{value:['locked']});
  ro.panel.render();
  const roTrigger=findAll(ro.panel.root,n=>n.getAttribute?.('aria-label')==='Pick camera for Shot 1')[0];
  assert.equal(roTrigger.disabled,true);
});

test('Camera picker guards stale source across render(), closes on clip switch/readOnly/canLeave, and rejects duplicate camera cues',()=>{
  const baseA='integrated_multimodal_description:\n[Shot 1] Clip A room.';
  const baseB='integrated_multimodal_description:\n[Shot 1] Clip B street.';
  const h=formHarness({prompt:baseA});
  h.editor.state.boxes.push({...h.editor.state.boxes[0],id:'b',prompt:baseB});

  // 1. Mutating prompt AND re-rendering panel while modal is open must STILL block Apply via openedSource guard
  findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Pick camera for Shot 1')[0].click();
  const modal=h.panel.cameraPicker;
  assert.equal(modal.isOpen(),true);
  findAll(modal.root,n=>n.dataset?.id==='size-ws')[0].click();
  h.editor.video().prompt=baseA+'\nLighting: Warm dusk';
  h.panel.render();
  buttonNamed(modal.root,'Apply to Shot 1').click();
  assert.equal(modal.isOpen(),true);
  assert.match(modal.root.textContent,/prompt changed/i);
  assert.doesNotMatch(h.editor.video().prompt,/Shot size:/);
  modal.close();

  // 2. Switching selected clip and rendering closes the open camera picker so it cannot write to the wrong clip
  findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Pick camera for Shot 1')[0].click();
  assert.equal(modal.isOpen(),true);
  const staleCtx=h.panel._pickerCtx;
  h.editor.selected=1;
  h.panel.render();
  assert.equal(modal.isOpen(),false);
  const directRes=h.panel.applyCameraPatch('integrated_multimodal_description',1,{shot_size:'Wide shot'},{ctx:staleCtx});
  assert.equal(directRes.ok,false);
  assert.doesNotMatch(h.editor.state.boxes[1].prompt,/Shot size:/);

  // 3. canLeave() closes an open camera picker
  h.editor.selected=0;
  h.panel.render();
  findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Pick camera for Shot 1')[0].click();
  assert.equal(modal.isOpen(),true);
  assert.equal(h.panel.canLeave(),true);
  assert.equal(modal.isOpen(),false);

  // 4. Flipping readOnly on and rendering closes an open camera picker
  findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Pick camera for Shot 1')[0].click();
  assert.equal(modal.isOpen(),true);
  Object.defineProperty(h.editor,'readOnly',{value:['locked'],configurable:true});
  h.panel.render();
  assert.equal(modal.isOpen(),false);

  // 5. Duplicate existing camera cue lines reject applyCameraPatch cleanly instead of appending a 3rd line
  const dup=formHarness({
    prompt:'integrated_multimodal_description:\n[Shot 1] Hallway.\nComposition: Left frame\nComposition: Right frame',
  });
  findAll(dup.panel.root,n=>n.getAttribute?.('aria-label')==='Pick camera for Shot 1')[0].click();
  const dupModal=dup.panel.cameraPicker;
  findAll(dupModal.root,n=>n.dataset?.id==='size-ws')[0].click();
  buttonNamed(dupModal.root,'Apply to Shot 1').click();
  assert.equal(dupModal.isOpen(),true);
  assert.match(dupModal.root.textContent,/more than once|Existing text/i);
  assert.equal((dup.editor.video().prompt.match(/^Composition:/gm)??[]).length,2);
  dup.panel.dispose();
});

test('Camera triggers use consistent Studio ghost icon buttons, section tabs scroll horizontally with overflow hints, and Camera speed/amplitude/subject have quick-pick pills',()=>{
  const prompt='subject_definitions:\n<Subject 1> is a woman in a dark coat.\n<Subject 2> is an older detective.\n\ndetailed_description:\n[Shot 1] Mara crosses the lobby.';
  const h=formHarness({prompt});
  h.editor.state.bible={entities:[{id:'e1',name:'Mara'}]};
  h.editor.state.boxes[0].cast={'<Subject 1>':'e1'};
  h.panel.render();
  openTab(h,'Shots');

  // 1. Shot-card Pick camera uses Studio ghost icon button (no primary blue box)
  const pickBtn=findAll(h.panel.root,n=>n.getAttribute?.('aria-label')==='Pick camera for Shot 1')[0];
  assert.ok(pickBtn.classList.contains('h3ci-button'));
  assert.ok(pickBtn.classList.contains('h3pf-icon-btn'));
  assert.equal(pickBtn.classList.contains('h3ct-primary'),false);
  assert.equal(pickBtn.childNodes[0].tagName.toLowerCase(),'svg');

  // 2. Single-line scrollable section tabs wrap with prev/next chevron buttons and overflow state
  advancedSwitch(h).click();
  const tabsWrap=findAll(h.panel.root,n=>n.classList?.contains('h3pf-tabs-wrap'))[0];
  assert.ok(tabsWrap,'Prompt sections must be wrapped in .h3pf-tabs-wrap');
  const prevBtn=findAll(tabsWrap,n=>n.getAttribute?.('aria-label')==='Scroll tabs left')[0];
  const nextBtn=findAll(tabsWrap,n=>n.getAttribute?.('aria-label')==='Scroll tabs right')[0];
  assert.ok(prevBtn&&nextBtn,'Scroll left/right buttons must exist');
  const tabList=findAll(tabsWrap,n=>n.getAttribute?.('role')==='tablist')[0];
  // Simulate overflow: clientWidth 260, scrollWidth 900, scrollLeft 0
  tabList.clientWidth=260;tabList.scrollWidth=900;tabList.scrollLeft=0;
  tabList.scrollBy=({left})=>{tabList.scrollLeft=Math.max(0,Math.min(640,tabList.scrollLeft+left));tabList.fire('scroll');};
  tabList.fire('scroll');
  assert.equal(tabsWrap.classList.contains('has-left'),false);
  assert.equal(tabsWrap.classList.contains('has-right'),true);
  assert.equal(prevBtn.hidden,true);
  assert.equal(nextBtn.hidden,false);
  nextBtn.click();
  assert.ok(tabList.scrollLeft>0,'Clicking Scroll tabs right must scroll the tab bar');
  assert.equal(tabsWrap.classList.contains('has-left'),true);
  assert.equal(prevBtn.hidden,false);

  // 3. Advanced -> Camera uses Studio ghost icon buttons for Visual picker, Browse framing, and Browse moves
  openTab(h,'Camera');
  for(const aria of ['Visual picker for Shot 1','Browse framing for Shot 1','Browse camera movement for Shot 1']) {
    const btn=findAll(h.panel.root,n=>n.getAttribute?.('aria-label')===aria)[0];
    assert.ok(btn,`Missing ${aria}`);
    assert.ok(btn.classList.contains('h3ci-button'),`${aria} must use Studio iconButton`);
    assert.ok(btn.classList.contains('h3pf-icon-btn'),`${aria} must use .h3pf-icon-btn`);
    assert.equal(btn.classList.contains('h3ct-primary'),false,`${aria} must not use loud .h3ct-primary`);
    assert.equal(btn.childNodes[0].tagName.toLowerCase(),'svg');
  }

  // 4. Camera speed and Camera amplitude use scalable Studio autocomplete inputs (no pill buttons below inputs) and preserve parent scroll
  assert.equal(findAll(h.panel.root,n=>n.classList?.contains('h3pf-pill')).length,0,'Must not render unscalable pill buttons below inputs');
  const scrollHost=document.createElement('div');
  scrollHost.append(h.panel.root);
  scrollHost.scrollTop=320;

  const speedInp=formField(h,'Shot 1 Camera speed');
  assert.equal(speedInp.getAttribute('role'),'combobox');
  assert.equal(speedInp.getAttribute('list'),null,'Custom autocomplete replaces native datalist');
  speedInp.fire('focus');
  const speedMenu=findAll(h.panel.root,n=>n.getAttribute?.('role')==='listbox'&&!n.hidden)[0];
  assert.ok(speedMenu,'Focusing Camera speed opens autocomplete listbox');
  const fastOpt=findAll(speedMenu,n=>n.getAttribute?.('role')==='option'&&n.dataset?.value==='Fast')[0];
  assert.ok(fastOpt);
  fastOpt.dispatchEvent({type:'mousedown',bubbles:true,preventDefault(){},stopPropagation(){}});
  assert.match(h.stored().boxes[0].prompt,/Camera speed: Fast/);
  assert.equal(scrollHost.scrollTop,320,'Selecting autocomplete option must NOT reset vertical scroll to top');

  // Keyboard navigation (ArrowDown + Enter) works on Camera amplitude
  const ampInp=formField(h,'Shot 1 Camera amplitude');
  ampInp.value='la';
  ampInp.fire('input');
  ampInp.dispatchEvent({type:'keydown',key:'ArrowDown',bubbles:true,preventDefault(){},stopPropagation(){}});
  ampInp.dispatchEvent({type:'keydown',key:'Enter',bubbles:true,preventDefault(){},stopPropagation(){}});
  assert.match(h.stored().boxes[0].prompt,/Camera amplitude: Large/);
  assert.equal(scrollHost.scrollTop,320);

  // 5. Camera subject autocomplete recommends 2 subjects when OTS framing is set, supports Cast filtering and custom free-text append
  h.input('Shot 1 Composition','Over-the-Shoulder (OTS), balanced two-shot staging');
  const subjInp=formField(h,'Shot 1 Camera subject');
  assert.equal(subjInp.tagName,'INPUT');
  assert.equal(subjInp.getAttribute('role'),'combobox');
  assert.match(subjInp.placeholder,/2 subjects|Over-the-Shoulder/i);
  subjInp.fire('focus');
  const subjMenu=findAll(h.panel.root,n=>n.getAttribute?.('role')==='listbox'&&!n.hidden)[0];
  assert.ok(subjMenu);
  const subjOpts=findAll(subjMenu,n=>n.getAttribute?.('role')==='option');
  assert.equal(subjOpts[0].dataset.value,"Over <Subject 1>'s shoulder onto <Subject 2>");
  assert.equal(subjOpts[1].dataset.value,"Over <Subject 2>'s shoulder onto <Subject 1>");
  assert.match(subjMenu.textContent,/Mara/);
  subjOpts[0].dispatchEvent({type:'mousedown',bubbles:true,preventDefault(){},stopPropagation(){}});
  assert.match(h.stored().boxes[0].prompt,/Camera subject: Over <Subject 1>'s shoulder onto <Subject 2>/);
  assert.equal(scrollHost.scrollTop,320);

  // Custom free text with trailing space appends selected <Subject N> cleanly
  const subjInp2=formField(h,'Shot 1 Camera subject');
  subjInp2.value='the brass key held by ';
  subjInp2.fire('input');
  const s1Opt=findAll(h.panel.root,n=>n.getAttribute?.('role')==='option'&&n.dataset?.value==='<Subject 1>')[0];
  assert.ok(s1Opt);
  s1Opt.dispatchEvent({type:'mousedown',bubbles:true,preventDefault(){},stopPropagation(){}});
  assert.match(h.stored().boxes[0].prompt,/Camera subject: the brass key held by <Subject 1>/);

  // When only 1 subject is defined on an OTS shot, autocomplete shows a 2-subject recommendation tip
  const oneSubj=formHarness({
    prompt:'subject_definitions:\n<Subject 1> is a woman.\n\ndetailed_description:\n[Shot 1] Hallway.\nComposition: Over-the-Shoulder (OTS), balanced two-shot staging',
  });
  openTab(oneSubj,'Camera');
  const oneInp=formField(oneSubj,'Shot 1 Camera subject');
  oneInp.fire('focus');
  const oneMenu=findAll(oneSubj.panel.root,n=>n.getAttribute?.('role')==='listbox'&&!n.hidden)[0];
  assert.match(oneMenu.textContent,/recommends 2 subjects/i);
});

test('Shot, Dialogue, Retention, and Alignment rows use consistent header ghost trash icons in both legacy and structured modes',()=>{
  const assertTrashIcon=(btn,expectedLabel)=>{
    assert.ok(btn,`Missing ${expectedLabel} button`);
    assert.equal(btn.tagName,'BUTTON');
    assert.equal(btn.textContent,expectedLabel);
    assert.equal(btn.getAttribute('aria-label'),expectedLabel);
    assert.equal(btn.title,expectedLabel);
    assert.equal(btn.classList.contains('h3ci-button'),true);
    assert.equal(btn.classList.contains('h3pf-icon-btn'),true);
    assert.equal(btn.classList.contains('h3pf-icon-danger'),true);
    assert.equal(btn.childNodes[0].tagName.toLowerCase(),'svg');
    assert.equal(btn.childNodes[1].className,'h3ci-sr');
  };

  // 1. Legacy mode: Shot card, Dialogue row, Retention row, and Existing/Alignment row
  const legacyPrompt=[
    'subject_definitions:',
    '<Subject 1> is Mara.',
    '',
    'retention_analysis:',
    '<Subject 1> (appears in [Shot 1]): fully_preserved - Keeps coat.',
    '',
    'integrated_multimodal_description:',
    '[Shot 1] Mara enters.',
    '<Subject 1> (S1) says: <d>[English] Hello.</d>',
    '[Shot 2] At 00:02.000, the camera cuts to a corridor.',
    '',
    'alignment:',
    'Beat aligns at 00:02.000.',
  ].join('\n');
  const legacy=formHarness({prompt:legacyPrompt});
  legacy.editor.video().dialogue='manual';
  legacy.panel.section='integrated_multimodal_description';
  legacy.panel.render();

  const shot1Row=findAll(legacy.panel.root,n=>n.tagName==='SECTION'&&n.getAttribute('aria-label')==='Shot 1')[0];
  const shot1Head=findAll(shot1Row,n=>n.className==='h3pf-row-head')[0];
  const delShot1=buttonNamed(shot1Head,'Delete Shot 1');
  assertTrashIcon(delShot1,'Delete Shot 1');
  assert.equal(findAll(shot1Row,n=>n.tagName==='BUTTON'&&n.textContent==='Delete Shot 1').length,1);

  const dlgRow=findAll(shot1Row,n=>n.tagName==='FIELDSET'&&n.classList?.contains('h3pf-dlg-row'))[0];
  const dlgHead=findAll(dlgRow,n=>n.className==='h3pf-row-head')[0];
  const delDlg=buttonNamed(dlgHead,'Remove dialogue');
  assertTrashIcon(delDlg,'Remove dialogue');
  delDlg.click();
  assert.doesNotMatch(legacy.stored().boxes[0].prompt,/Hello\./);

  openTab(legacy,'Reference retention');
  const retLabelRow=findAll(legacy.panel.root,n=>n.className==='h3pf-label-row')[0];
  const delRet=buttonNamed(retLabelRow,'Remove entry');
  assertTrashIcon(delRet,'Remove entry');
  delRet.click();
  assert.doesNotMatch(legacy.stored().boxes[0].prompt,/Keeps coat\./);

  // 2. Structured prompt_spec mode: Shot card (when >=2 shots), Dialogue, Retention, and Alignment
  const specH=formHarness({prompt:''});
  specH.editor.video().dialogue='manual';
  specH.editor.box().prompt_spec={
    version:1,
    advanced:false,
    subject_definitions:[{target:'<Subject 1>',description:'Mara',sources:[]}],
    retention_analysis:[{target:'<Subject 1>',shots:[1],scope:'',relationship:'fully_preserved',detail:'Keep coat'}],
    alignment:['00:01.000 accent beat'],
    shots:[
      {
        number:1,start_ms:0,transition:'cut',
        composition:{framing_id:'',shot_size:'',framing:''},
        subject_state:{summary:'Mara stands',gaze:'',expression:'',breathing:'',posture:'',hands:''},
        action_chain:{initial_state:'',trigger:'',primary_action:'Turns around',additional_actions:[],displacement:'',contact_or_reaction:'',final_state:''},
        camera_chain:{movement_id:'',variant_id:'',position:'',movement:'',direction:'',speed:'',amplitude:'',subject_followed:'',secondary_movement_id:'',secondary_variant_id:'',secondary_movement:'',secondary_direction:'',focus:'',depth_of_field:''},
        environment_feedback:{physical_response:'',effects:[]},
        lighting:{lighting:'',light_direction:'',colour_contrast:'',reflections:'',atmosphere:'',materials:''},
        continuity:{continuity:'',recovery:''},
        style:'',scene_sound:'',
        dialogue:[{speakers:['S1'],identity:'<Subject 1>',language:'English',text:'Wait.',delivery:'',voiceover:false,singing:false,from_previous:false,to_next:false,cutoff:false}],
      },
      {
        number:2,start_ms:2000,transition:'cut',
        composition:{framing_id:'',shot_size:'',framing:''},
        subject_state:{summary:'',gaze:'',expression:'',breathing:'',posture:'',hands:''},
        action_chain:{initial_state:'',trigger:'',primary_action:'Door opens',additional_actions:[],displacement:'',contact_or_reaction:'',final_state:''},
        camera_chain:{movement_id:'',variant_id:'',position:'',movement:'',direction:'',speed:'',amplitude:'',subject_followed:'',secondary_movement_id:'',secondary_variant_id:'',secondary_movement:'',secondary_direction:'',focus:'',depth_of_field:''},
        environment_feedback:{physical_response:'',effects:[]},
        lighting:{lighting:'',light_direction:'',colour_contrast:'',reflections:'',atmosphere:'',materials:''},
        continuity:{continuity:'',recovery:''},
        style:'',scene_sound:'',dialogue:[],
      },
    ],
  };
  specH.panel.section='shots';
  specH.panel.render();

  const specShot2=findAll(specH.panel.root,n=>n.tagName==='SECTION'&&n.getAttribute('aria-label')==='Shot 2')[0];
  const specShot2Head=findAll(specShot2,n=>n.className==='h3pf-row-head')[0];
  assertTrashIcon(buttonNamed(specShot2Head,'Delete Shot 2'),'Delete Shot 2');

  const specDlg=findAll(specH.panel.root,n=>n.tagName==='FIELDSET'&&n.classList?.contains('h3pf-dlg-row'))[0];
  const specDlgHead=findAll(specDlg,n=>n.className==='h3pf-row-head')[0];
  assertTrashIcon(buttonNamed(specDlgHead,'Remove dialogue'),'Remove dialogue');
  buttonNamed(specDlgHead,'Remove dialogue').click();
  assert.equal(specH.stored().boxes[0].prompt_spec.shots[0].dialogue.length,0);

  openTab(specH,'Reference retention');
  const specRetRow=findAll(specH.panel.root,n=>n.className==='h3pf-label-row')[0];
  assertTrashIcon(buttonNamed(specRetRow,'Remove entry'),'Remove entry');
  buttonNamed(specRetRow,'Remove entry').click();
  assert.equal(specH.stored().boxes[0].prompt_spec.retention_analysis.length,0);

  openTab(specH,'Alignment');
  const alignLabelRow=findAll(specH.panel.root,n=>n.className==='h3pf-label-row')[0];
  assertTrashIcon(buttonNamed(alignLabelRow,'Remove entry'),'Remove entry');
  buttonNamed(alignLabelRow,'Remove entry').click();
  assert.equal(specH.stored().boxes[0].prompt_spec.alignment.length,0);

  // PromptForm icon SVG specificity beats Studio's generic .h3cx-studio .h3ci-button svg (16px) rule
  const pfCss=document.getElementById('h3pf-style')?.textContent??'';
  assert.match(pfCss,/\.h3cx-studio\s+\.h3pf-icon-btn\.h3ci-button\s+svg\s*\{[^}]*width:\s*14px[^}]*height:\s*14px/i);
});

test('Camera summary bar renders interactive clickable Framing, Move, Angle, Lens, and empty pills that open CameraPickerModal directly',()=>{
  // 1. Populated legacy shot renders clickable Framing, Move, Angle, and Lens pills routing to matching modal tabs
  const prompt=[
    'integrated_multimodal_description:',
    '[Shot 1] Mara crosses the bridge.',
    'Shot size: Medium close-up',
    'Camera position: Low angle',
    'Camera movement: Arc Shot',
    'Depth of field: Shallow depth of field',
  ].join('\n');
  const h=formHarness({prompt});
  openTab(h,'Shots');
  const pills=findAll(h.panel.root,n=>n.classList?.contains('h3pf-cam-pill'));
  assert.deepEqual(pills.map(p=>p.dataset.camKind),['framing','movement','angle','lens']);
  for(const pill of pills) {
    assert.equal(pill.tagName,'BUTTON');
    assert.equal(pill.type,'button');
    assert.ok(pill.title);
    assert.equal(pill.getAttribute('aria-label'),null);
    assert.equal(pill.getAttribute('aria-description'),pill.title);
  }

  // Framing pill opens CameraPickerModal on framing tab
  pills[0].click();
  assert.equal(h.panel.cameraPicker.isOpen(),true);
  assert.equal(h.panel.cameraPicker.mode,'framing');
  h.panel.cameraPicker.close();

  // Move pill opens CameraPickerModal directly on movement tab
  pills[1].click();
  assert.equal(h.panel.cameraPicker.isOpen(),true);
  assert.equal(h.panel.cameraPicker.mode,'movement');
  h.panel.cameraPicker.close();

  // Angle & Lens pills open framing tab
  pills[2].click();
  assert.equal(h.panel.cameraPicker.mode,'framing');
  h.panel.cameraPicker.close();
  pills[3].click();
  assert.equal(h.panel.cameraPicker.mode,'framing');
  h.panel.cameraPicker.close();

  // 2. Empty shot renders muted clickable pill opening framing tab and respects read-only lock
  const empty=formHarness({prompt:''});
  openTab(empty,'Shots');
  const muted=findAll(empty.panel.root,n=>n.classList?.contains('h3pf-cam-pill'))[0];
  assert.equal(muted.tagName,'BUTTON');
  assert.equal(muted.classList.contains('muted'),true);
  assert.equal(muted.textContent,'No camera cues set');
  assert.equal(muted.getAttribute('aria-label'),null);
  assert.equal(muted.getAttribute('aria-description'),'Open Camera Picker for Shot 1');
  muted.click();
  assert.equal(empty.panel.cameraPicker.isOpen(),true);
  assert.equal(empty.panel.cameraPicker.mode,'framing');
  empty.panel.cameraPicker.close();

  Object.defineProperty(empty.editor,'readOnly',{value:['locked'],configurable:true});
  empty.panel.render();
  const lockedPill=findAll(empty.panel.root,n=>n.classList?.contains('h3pf-cam-pill'))[0];
  assert.equal(lockedPill.disabled,true);
});
