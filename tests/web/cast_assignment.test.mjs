import {test} from 'node:test';
import assert from 'node:assert/strict';
import {buttonNamed, findAll, installDom} from './fake_dom.mjs';
import * as castModule from '../../web/h3c_cast.mjs';
import {CastPage} from '../../web/h3c_cast.mjs';
import * as model from '../../web/h3c_timeline_model.mjs';

function fixture(reply) {
  const state=model.parseState(JSON.stringify({boxes:[{id:'a',frames:96,exact:true,seed:1,prompt:'A room.'}],
    bible:{entities:[{id:'e1',kind:'character',name:'Mara',pictures:[],looks:[],description:'Mara'}]}}));
  const editor={state,editRevision:0,commits:0,steps:0,renderRefmods(){},
    commit(){this.commits++;this.editRevision++;},host:{bible:reply,undoStep(){editor.steps++;}}};
  const page=Object.assign(Object.create(CastPage.prototype),{editor,busy:false,drafts:new Map(),render(){}});
  return {page,editor};
}
const answer={ok:true,changed:true,subject:'<Subject 1>',prompts:{a:'subject_definitions:\n<Subject 1> is Mara.'},
  casts:{a:{'<Subject 1>':'e1'}},schedules:{a:{entities:['e1'],place:null}}};
test('Cast reply commits prompt, mapping and schedule together once',async()=>{
  const {page,editor}=fixture(async()=>structuredClone(answer));
  assert.equal(await page.change({action:'assign',box:'a',entity:'e1'}),true);
  assert.deepEqual(editor.state.boxes[0].schedule,answer.schedules.a);
  assert.equal(editor.commits,1);assert.equal(editor.steps,1);
});
test('late Cast reply after a schedule edit or Undo/Redo cannot overwrite newer state',async()=>{
  for(const change of [editor=>editor.state.boxes[0].schedule={entities:[],place:null},editor=>editor.editRevision+=2,
    editor=>editor.promptForm={hasDrafts:()=>true}]) {
    let finish;
    const {page,editor}=fixture(()=>new Promise(resolve=>{finish=resolve;}));
    const pending=page.change({action:'assign',box:'a',entity:'e1'});
    change(editor);finish(structuredClone(answer));
    assert.equal(await pending,false);assert.equal(editor.commits,0);assert.equal(editor.state.boxes[0].prompt,'A room.');
  }
});
test('already linked Cast selection does not create another history entry',async()=>{
  const {page,editor}=fixture(async()=>({...answer,changed:false,prompts:{},casts:{},schedules:{}}));
  assert.equal(await page.change({action:'assign',box:'a',entity:'e1'}),true);
  assert.equal(editor.commits,0);assert.equal(editor.steps,0);
});
test('CastPage is a pure Entity Registry without build, recompile, or differs',async()=>{
  assert.equal('BUILD_SENTENCE' in castModule,false);
  assert.equal('proseOffer' in castModule,false);
  assert.equal(typeof CastPage.prototype.build,'undefined');
  assert.equal(typeof CastPage.prototype.recompile,'undefined');
  assert.equal(typeof CastPage.prototype.updateProse,'undefined');
  assert.equal(typeof CastPage.prototype.addEntity,'function');
  const rows=castModule.castRows(
    {entities:[{id:'e1',kind:'character',name:'Mara',pictures:['image17'],looks:[],description:'Mara'}]},
    {subjects:[{box:'a',label:'<Subject 1>',entity:'e1',look:0,state:'linked'}]},
    [{id:'a',frames:96,schedule:{entities:['e1'],place:null}}],
  );
  assert.equal(rows.length,1);
  assert.equal('differs' in rows[0],false);
  const cells=castModule.stripCells(
    {id:'e1',kind:'character',name:'Mara',pictures:['image17'],looks:[],description:'Mara'},
    {in_force:{e1:[0]},subjects:[{box:'a',label:'<Subject 1>',entity:'e1',look:0,state:'linked'}]},
    [{id:'a',frames:96,schedule:{entities:['e1'],place:null}}],
  );
  assert.equal(cells.length,1);
  assert.equal('differs' in cells[0],false);
});

test('CastPage.pinTargets includes scheduled props (character -> prop -> place) and detail() shows Pinned moments for props', () => {
  installDom();
  const state = model.parseState(JSON.stringify({
    boxes: [{
      id: 'b1', frames: 96, exact: true, seed: 1, prompt: 'A hallway.',
      schedule: {entities: ['e_prop', 'e_char'], place: 'e_place'},
    }],
    bible: {
      entities: [
        {id: 'e_prop', kind: 'prop', name: 'Brass Key', pictures: [], looks: [], description: 'Ornate brass key'},
        {id: 'e_char', kind: 'character', name: 'Mara', pictures: [], looks: [], description: 'Mara'},
        {id: 'e_place', kind: 'place', name: 'Hallway', pictures: [], looks: [], description: 'Dim hallway'},
      ],
    },
  }));
  const editor = {state, selected: 0, connected: {images: [], audios: []}, host: {}, pictures: {addTo() {}}};
  const page = Object.assign(Object.create(CastPage.prototype), {
    editor, busy: false, drafts: new Map(), lengths: new Map(), render() {},
  });

  // Order must match cast_memory.windows priority: characters, then props, then place
  assert.deepEqual(
    page.pinTargets(0),
    [
      {id: 'e_char', name: 'Mara'},
      {id: 'e_prop', name: 'Brass Key'},
      {id: 'e_place', name: 'Hallway'},
    ],
  );

  // detail() must render the Pinned moments section for props even with no existing pins
  const propEntity = state.bible.entities[0];
  const section = page.detail(propEntity, state.bible);
  const pinLists = findAll(section, (node) => node.className?.includes('h3cc-pins'));
  assert.equal(pinLists.length, 1);
  assert.match(pinLists[0].textContent, /Pinned moments/);
  assert.match(pinLists[0].textContent, /Brass Key/);
});

test('CastPage.lookPicture uploadInto passes live trackIndex to withLookPicture across tracks', () => {
  installDom();
  const state = model.parseState(JSON.stringify({
    version: 1,
    requires: ['timeline-tracks-1'],
    tracks: [
      {id: 'v1', type: 'video', name: 'Video 1'},
      {id: 'v2', type: 'video', name: 'Video 2'},
    ],
    pictures: [
      {slot: 'image1', file: 'base.png', title: 'Base'},
      {slot: 'image2', file: 'track2.png', title: 'Track 2'},
    ],
    bible: {
      entities: [
        {
          id: 'e1', kind: 'character', name: 'Mara',
          pictures: ['image1'], description: 'Mara base',
          looks: [
            {from: 'v2_look', description: 'Track 2 disguise @image2', pictures: ['image2']},
            {from: 'v1_look', description: 'Track 1 wet coat @image1', pictures: []},
          ],
        },
      ],
    },
    boxes: [
      {id: 'v2_look', track: 'v2', start: 0, frames: 48, exact: true, seed: 1, cut: true, prompt: 'Track 2.'},
      {id: 'v1_look', track: 'v1', start: 48, frames: 48, exact: true, seed: 2, cut: true, prompt: 'Track 1.'},
    ],
  }));

  let appliedEntity = null;
  let capturedEdit = null;
  const editor = {
    state,
    selected: 1,
    connected: {images: [], audios: []},
    host: {},
    pictures: {
      addTo(edit) {
        capturedEdit = edit;
      },
    },
  };
  const page = Object.assign(Object.create(CastPage.prototype), {
    editor,
    busy: false,
    choosingLook: 'v1_look',
    drafts: new Map(),
    lengths: new Map(),
    render() {},
    applyEntity(next) {
      appliedEntity = next;
      return true;
    },
  });

  const entity = state.bible.entities[0];
  const v1Look = entity.looks[1];
  const nodes = page.lookPicture(entity, v1Look, 2, []);
  const wrap = document.createElement('div');
  wrap.append(...nodes);
  const uploadBtn = buttonNamed(wrap, 'Upload…');
  assert.ok(uploadBtn, 'Upload… button should render when choosing a look picture');
  uploadBtn.click();
  assert.equal(typeof capturedEdit, 'function');

  // Uploading image3 for v1_look must rewrite @image1 (Track 1 inherited picture) -> @image3,
  // NOT fall back to flat-order Track 2 @image2.
  assert.equal(capturedEdit('image3'), true);
  assert.ok(appliedEntity);
  const updatedLook = appliedEntity.looks.find((l) => l.from === 'v1_look');
  assert.deepEqual(updatedLook.pictures, ['image3']);
  assert.equal(updatedLook.description, 'Track 1 wet coat @image3');
});

