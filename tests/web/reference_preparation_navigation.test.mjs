import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom,findAll} from './fake_dom.mjs';
import {ReferencePreparationPanel} from '../../web/h3c_reference_preparation.mjs';
installDom();
const row=(key,name,category)=>({key,name,category,role:category==='cast'?'character':'place',status:'missing',input_fingerprint:key+'-v1',included:true,clips:['A'],prompt:name+' visual description',candidates:[],existing_images:[]});
const rows=[row('a','Mara','cast'),row('b','The field','locations')];
async function open(){const editor={state:{boxes:[{id:'A',frames:48,cut:true}],reference_preparation:{version:1,generate:{cast:true,locations:true,props:false},assets:[],requests:[]}},readOnly:[],selected:0,commit(){},inspectClip(){},host:{referenceContext:()=> 'fixture',referenceCatalog:async()=>structuredClone(rows),stillControls:async()=>({adapter:'pixels'}),viewUrl:()=>'/image'}};const panel=new ReferencePreparationPanel(editor);panel.root.open=true;await panel.refresh();return panel;}
test('reference preparation edits one selected asset instead of rendering every form',async()=>{
 const panel=await open();let inputs=findAll(panel.body,n=>n.tagName==='TEXTAREA');assert.equal(inputs.length,1);assert.equal(inputs[0].getAttribute('aria-label'),null);assert.equal(inputs[0].getAttribute('aria-description'),'Mara image prompt');
 panel.choose('b');inputs=findAll(panel.body,n=>n.tagName==='TEXTAREA');assert.equal(inputs.length,1);assert.equal(inputs[0].getAttribute('aria-label'),null);assert.equal(inputs[0].getAttribute('aria-description'),'The field image prompt');
 panel.setFilter('cast');assert.equal(panel.selectedKey,'a');assert.equal(panel.editor.state.reference_preparation.generate.locations,true);
});
test('category tabs replace batch checkboxes: each category tab owns its preparation switch',async()=>{
 const panel=await open(),edits=[];panel.editor.commit=()=>edits.push(structuredClone(panel.editor.state.reference_preparation.generate));
 const prepare=()=>findAll(panel.body,n=>n.getAttribute?.('role')==='switch')[0];
 assert.equal(findAll(panel.body,n=>n.classList?.contains('h3cr-batch-options')).length,0);
 assert.equal(prepare(),undefined);
 panel.setFilter('props');assert.equal(prepare().getAttribute('aria-label'),'Prepare objects references');assert.equal(prepare().getAttribute('aria-checked'),'false');
 prepare().fire('click');assert.deepEqual(edits.at(-1),{cast:true,locations:true,props:true});
 panel.setFilter('cast');const generate=findAll(panel.body,n=>n.tagName==='BUTTON'&&n.textContent.startsWith('Generate missing'))[0];
 assert.equal(generate.textContent,'Generate missing characters (1)');
});
test('late catalog replies cannot replace a newer selection or catalog',async()=>{
 const panel=await open();panel.choose('b');const pending=[];panel.host.referenceCatalog=()=>new Promise(resolve=>pending.push(resolve));
 const first=panel.refresh(),second=panel.refresh();pending[1]([{...rows[0]},{...rows[1],name:'Updated field'}]);await second;
 pending[0]([rows[0]]);await first;assert.equal(panel.selectedKey,'b');assert.ok(panel.body.textContent.includes('Updated field'));
});

test('a catalog refresh preserves an unsaved description draft',async()=>{
 const panel=await open(),input=findAll(panel.body,n=>n.tagName==='TEXTAREA')[0];input.value='User description in progress';input.fire('input');await panel.refresh();
 assert.equal(findAll(panel.body,n=>n.tagName==='TEXTAREA')[0].value,'User description in progress');assert.equal(panel.editor.state.reference_preparation.assets.length,0);
});
test('stale candidate approval stays disabled, current candidate sends the selected asset identity',async()=>{
 const panel=await open(),candidate={id:'candidate1',file:{type:'input',filename:'candidate.png'},sha256:'a'.repeat(64),input_fingerprint:'old',request_id:'r',prompt_id:'p',batch_index:0,provenance:{origin:'uploaded'}};
 panel.host.referenceCatalog=async()=>[{...rows[0],candidates:[candidate]}];await panel.refresh();
 let approve=findAll(panel.body,n=>n.tagName==='BUTTON'&&n.textContent==='Use as reference')[0];assert.equal(approve.disabled,true);
 candidate.input_fingerprint='a-v1';await panel.refresh();approve=findAll(panel.body,n=>n.tagName==='BUTTON'&&n.textContent==='Use as reference')[0];assert.equal(approve.disabled,false);
 const sent=[];panel.host.approveReference=async request=>sent.push(request);approve.fire('click');await new Promise(setImmediate);
 assert.deepEqual(sent,[{asset_key:'a',candidate_id:'candidate1',expected_revision:0}]);
});

test('a reference shows the text added to its prompt and edits or switches it off for that reference only',async()=>{
 const parts=[{id:'layout',label:'Character sheet layout',where:'before',text:'A 16:9 sheet.',default:'A 16:9 sheet.',enabled:true,edited:false},
  {id:'style',label:'Visual style',where:'after',text:'Visual style: Painted.',default:'Visual style: Painted.',enabled:true,edited:false}];
 const panel=await open();
 // The server answers with the saved edits applied, as catalog() does.
 panel.host.referenceCatalog=async()=>{
  const own=panel.editor.state.reference_preparation.assets.find(a=>a.key==='a')?.part_overrides??{};
  return [{...rows[0],part_overrides:own,prompt_parts:parts.map(p=>({...p,text:own[p.id]?.text??p.text,enabled:own[p.id]?.enabled!==false,edited:own[p.id]?.text!=null}))},rows[1]];
 };await panel.refresh();
 const box=()=>findAll(panel.body,n=>n.classList?.contains('h3cr-parts'))[0];
 assert.ok(box().textContent.includes('Also sent with this prompt'));
 const fields=()=>findAll(box(),n=>n.tagName==='TEXTAREA');
 assert.deepEqual(fields().map(n=>n.value),['A 16:9 sheet.','Visual style: Painted.']);
 const saved=()=>panel.editor.state.reference_preparation.assets.find(a=>a.key==='a');
 fields()[1].value='Visual style: Flat.';fields()[1].fire('change');await new Promise(setImmediate);
 assert.deepEqual(saved().part_overrides,{style:{text:'Visual style: Flat.'}});
 assert.equal(saved().prompt_parts,undefined);
 const off=()=>findAll(box(),n=>n.getAttribute?.('role')==='switch'&&n.getAttribute('aria-description')==='Send visual style with Mara')[0];
 await new Promise(setImmediate);off().fire('click');await new Promise(setImmediate);
 assert.deepEqual(saved().part_overrides,{style:{text:'Visual style: Flat.',enabled:false}});
 // Switched off, the part shows only its switch: no text to edit, and the layout part is untouched.
 assert.equal(fields().length,1);assert.deepEqual(fields().map(n=>n.value),['A 16:9 sheet.']);
 assert.equal(off().getAttribute('aria-checked'),'false');
 off().fire('click');await new Promise(setImmediate);
 assert.deepEqual(saved().part_overrides,{style:{text:'Visual style: Flat.'}});
 assert.deepEqual(fields().map(n=>n.value),['A 16:9 sheet.','Visual style: Flat.']);
 fields()[1].value='Visual style: Painted.';fields()[1].fire('change');await new Promise(setImmediate);
 assert.equal(saved().part_overrides,undefined);
});

test('a character sheet layout is picked from pictures, with a layout of your own as the third',async()=>{
 const layout=(choice,text)=>({id:'layout',label:'Character sheet layout',where:'before',text,default:text,enabled:true,edited:false,choice,choices:['human','creature','custom']});
 const panel=await open();
 panel.host.referenceCatalog=async()=>{
  const own=panel.editor.state.reference_preparation.assets.find(a=>a.key==='a')?.part_overrides??{};
  const choice=own.layout?.choice??'human';
  return [{...rows[0],part_overrides:own,prompt_parts:[layout(choice,choice==='custom'?'':'Sheet for {description}')]},rows[1]];
 };await panel.refresh();
 const picks=()=>findAll(panel.body,n=>n.getAttribute?.('role')==='radio');
 assert.deepEqual(picks().map(n=>n.dataset.layout),['human','creature','custom']);
 assert.deepEqual(picks().map(n=>n.getAttribute('aria-checked')),['true','false','false']);
 assert.ok(findAll(picks()[0],n=>n.tagName==='IMG')[0].src.startsWith('data:image/svg+xml'));
 for(const word of ['Person template','Creature template'])assert.ok(!panel.body.textContent.includes(word));
 const saved=()=>panel.editor.state.reference_preparation.assets.find(a=>a.key==='a');
 picks()[1].fire('click');await new Promise(setImmediate);
 assert.deepEqual(saved().part_overrides,{layout:{choice:'creature'}});
 assert.deepEqual(picks().map(n=>n.getAttribute('aria-checked')),['false','true','false']);
 picks()[2].fire('click');await new Promise(setImmediate);
 assert.deepEqual(saved().part_overrides,{layout:{choice:'custom'}});
 const own=findAll(panel.body,n=>n.tagName==='TEXTAREA'&&n.getAttribute('aria-label')==='Character sheet layout for Mara')[0];
 assert.ok(own.placeholder.includes('{description}'));
 own.value='A turnaround on ivory.';own.fire('change');await new Promise(setImmediate);
 assert.deepEqual(saved().part_overrides,{layout:{choice:'custom',text:'A turnaround on ivory.'}});
 picks()[0].fire('click');await new Promise(setImmediate);
 assert.equal(saved().part_overrides,undefined);
});

test('switching the sheet layout off hides its pictures and text',async()=>{
 const layout=enabled=>({id:'layout',label:'Character sheet layout',where:'before',text:'Sheet for {description}',default:'Sheet for {description}',enabled,edited:false,choice:'human',choices:['human','creature','custom']});
 const panel=await open();let enabled=true;
 panel.host.referenceCatalog=async()=>[{...rows[0],part_overrides:enabled?{}:{layout:{enabled:false}},prompt_parts:[layout(enabled)]},rows[1]];await panel.refresh();
 const radios=()=>findAll(panel.body,n=>n.getAttribute?.('role')==='radio').length,fields=()=>findAll(panel.body,n=>n.tagName==='TEXTAREA'&&n.getAttribute('aria-label')==='Character sheet layout for Mara').length;
 assert.deepEqual([radios(),fields()],[3,1]);
 enabled=false;findAll(panel.body,n=>n.getAttribute?.('role')==='switch'&&n.getAttribute('aria-description')==='Send character sheet layout with Mara')[0].fire('click');await new Promise(setImmediate);
 assert.deepEqual([radios(),fields()],[0,0]);
});

test('a location picks the grid of views or a layout of your own, and is drawn 16:9 unless sized',async()=>{
 const panel=await open();panel.choose('b');
 panel.host.referenceCatalog=async()=>{
  const own=panel.editor.state.reference_preparation.assets.find(a=>a.key==='b')?.part_overrides??{};
  const choice=own.layout?.choice??'grid';
  return [rows[0],{...rows[1],role:'location',part_overrides:own,prompt_parts:[{id:'layout',label:'Location sheet layout',where:'before',text:choice==='custom'?'':'Grid of {description}',default:choice==='custom'?'':'Grid of {description}',enabled:true,edited:false,choice,choices:['grid','custom']}]}];
 };await panel.refresh();
 const picks=()=>findAll(panel.body,n=>n.getAttribute?.('role')==='radio');
 assert.deepEqual(picks().map(n=>n.dataset.layout),['grid','custom']);
 assert.deepEqual(picks().map(n=>n.getAttribute('aria-checked')),['true','false']);
 const saved=()=>panel.editor.state.reference_preparation.assets.find(a=>a.key==='b');
 picks()[1].fire('click');await new Promise(setImmediate);
 assert.deepEqual(saved().part_overrides,{layout:{choice:'custom'}});
 picks()[0].fire('click');await new Promise(setImmediate);
 assert.equal(saved().part_overrides,undefined);
 const sizes=findAll(panel.body,n=>n.tagName==='INPUT'&&/ (width|height)$/.test(n.getAttribute('aria-label')??''));
 assert.deepEqual(sizes.map(n=>n.placeholder),['width (16:9, native size)','height (16:9, native size)']);
});

test('typing one dimension of a sheet fills the other at 16:9, and an object keeps the native size',async()=>{
 const panel=await open();
 const input=(label)=>findAll(panel.body,n=>n.tagName==='INPUT'&&n.getAttribute('aria-label')===label)[0];
 const saved=()=>panel.editor.state.reference_preparation.assets.find(a=>a.key==='a');
 const width=input('Mara width');width.value='3072';width.fire('change');await new Promise(setImmediate);
 assert.deepEqual(saved().size,{width:3072,height:1728});
 const prop=await open();prop.host.referenceCatalog=async()=>[{...row('c','Pry bar','props'),role:'prop'}];await prop.refresh();
 assert.equal(findAll(prop.body,n=>n.tagName==='INPUT'&&n.getAttribute('aria-label')==='Pry bar width')[0].placeholder,'width (native)');
});

const generateButton=panel=>findAll(panel.body,n=>n.tagName==='BUTTON'&&n.textContent.startsWith('Generate missing'))[0];
test('a Timeline edit made while the generator is read keeps the connected generator and rereads the rows',async()=>{
 const panel=await open();panel.capability=null;let reads=0;
 panel.host.referenceCatalog=async()=>{if(++reads===1)panel.editor.state.boxes[0].frames=96;return structuredClone(rows);};
 await panel.refresh();await new Promise(setImmediate);
 assert.equal(panel.capability,true);assert.equal(reads,2);assert.equal(generateButton(panel).disabled,false);
});
test('a catalog failure does not hide the connected generator, and a generator error is shown as itself',async()=>{
 const panel=await open();panel.capability=null;panel.host.referenceCatalog=async()=>{throw new Error('Catalog offline');};
 await panel.refresh();assert.equal(panel.capability,true);assert.ok(panel.body.textContent.includes('Catalog offline'));
 assert.ok(!panel.body.textContent.includes('Connect a pixel image recipe'));
 panel.host.referenceCatalog=async()=>structuredClone(rows);panel.host.stillControls=async()=>{throw new Error('Still recipe: image output is missing or muted');};
 await panel.refresh();assert.equal(panel.capability,null);
 assert.ok(panel.body.textContent.includes('The connected image generator could not be read: Still recipe: image output is missing or muted'));
 assert.ok(!panel.body.textContent.includes('Connect a pixel image recipe'));
});
test('only a workflow without a pixel generator asks for one',async()=>{
 const panel=await open();panel.host.stillControls=async()=>null;await panel.refresh();
 assert.equal(panel.capability,false);assert.ok(panel.body.textContent.includes('Connect a pixel image recipe'));
});

test('inline row Approve button approves the latest current candidate without opening detail',async()=>{
 const stale={id:'c0',file:{type:'output',filename:'old.png'},sha256:'0'.repeat(64),input_fingerprint:'stale',request_id:'r0',prompt_id:'p0',batch_index:0,provenance:{}};
 const fresh={id:'c1',file:{type:'output',filename:'fresh.png'},sha256:'1'.repeat(64),input_fingerprint:'b-v1',request_id:'r1',prompt_id:'p1',batch_index:0,provenance:{}};
 const panel=await open();
 panel.host.viewUrl=file=>'/view/'+file.filename;
 panel.host.referenceCatalog=async()=>[
  {...rows[0],status:'approved',approved:{candidate_id:'a0',revision:1},candidates:[{id:'a0',file:{type:'output',filename:'a.png'},sha256:'a'.repeat(64),input_fingerprint:'a-v1'}]},
  {...rows[1],status:'candidates',candidates:[stale,fresh]},
 ];
 await panel.refresh();
 // Selected stays on Mara ('a'), NOT 'b'
 assert.equal(panel.selectedKey,'a');
 // Master thumbnail for 'b' shows latest current candidate ('fresh.png'), not stale first ('old.png')
 const rowB=findAll(panel.body,n=>n.classList?.contains('h3cr-item-row')&&n.dataset.asset==='b')[0];
 const thumbB=findAll(rowB,n=>n.tagName==='IMG')[0];
 assert.equal(thumbB.src,'/view/fresh.png');
 // Only unapproved row 'b' has an inline Approve button
 const inlineButtons=findAll(panel.body,n=>n.dataset?.action==='inline-approve');
 assert.equal(inlineButtons.length,1);
 assert.equal(inlineButtons[0].getAttribute('aria-label'),'Approve The field reference');
 const sent=[];panel.host.approveReference=async req=>sent.push(req);
 inlineButtons[0].fire('click');await new Promise(setImmediate);
 assert.deepEqual(sent,[{asset_key:'b',candidate_id:'c1',expected_revision:0}]);
 assert.equal(panel.selectedKey,'a');
});

test('toolbar Approve ready (N) batch-approves unapproved current candidates in scope and skips stale or approved rows',async()=>{
 const panel=await open();
 const cand=(id,fp)=>({id,file:{type:'output',filename:id+'.png'},sha256:'a'.repeat(64),input_fingerprint:fp,request_id:'r',prompt_id:id,batch_index:0,provenance:{}});
 panel.host.referenceCatalog=async()=>[
  {...rows[0],status:'candidates',candidates:[cand('a-old','stale'),cand('a-new','a-v1')]},
  {...rows[1],status:'outdated',approved:{candidate_id:'b-old',revision:2},candidates:[cand('b-old','stale'),cand('b-new','b-v1')]},
  {...row('c','Lantern','props'),status:'outdated',candidates:[cand('c-old','stale')]},
  {...row('d','Koi','cast'),status:'approved',approved:{candidate_id:'d-1',revision:1},candidates:[cand('d-1','d-v1'),cand('d-2','d-v1')]},
 ];
 await panel.refresh();
 const approveAll=()=>findAll(panel.body,n=>n.dataset?.action==='approve-ready')[0];
 assert.equal(approveAll().hidden,false);
 assert.equal(approveAll().textContent,'Approve ready (2)');
 const batches=[];panel.host.approveReferences=async items=>batches.push(items);
 approveAll().fire('click');await new Promise(setImmediate);
 assert.deepEqual(batches,[[
  {asset_key:'a',candidate_id:'a-new',expected_revision:0},
  {asset_key:'b',candidate_id:'b-new',expected_revision:2},
 ]]);
 // Category scoping
 panel.setFilter('cast');
 assert.equal(approveAll().textContent,'Approve ready characters (1)');
 panel.setFilter('props');
 assert.equal(approveAll().hidden,true);
});

test('Auto-approve checkbox defaults ON, persists in localStorage, and forwards autoApprove option to generation and uploads',async()=>{
 const store=new Map();
 const prevStorage=globalThis.localStorage;
 globalThis.localStorage={getItem:k=>store.has(k)?store.get(k):null,setItem:(k,v)=>store.set(k,String(v))};
 try {
  const panel=await open();
  const autoBox=()=>findAll(panel.body,n=>n.tagName==='INPUT'&&n.getAttribute('aria-label')==='Auto-approve generated references')[0];
  assert.equal(autoBox().checked,true);
  const calls=[];
  panel.host.generateSelectedReferences=async(keys,opts)=>calls.push(['batch',keys,opts]);
  panel.host.generateReference=async(key,opts)=>calls.push(['one',key,opts]);
  generateButton(panel).fire('click');await new Promise(setImmediate);
  const oneBtn=()=>findAll(panel.body,n=>n.tagName==='BUTTON'&&n.textContent==='Generate reference')[0];
  oneBtn().fire('click');await new Promise(setImmediate);
  assert.deepEqual(calls,[
   ['batch',['a','b'],{autoApprove:true}],
   ['one','a',{autoApprove:true}],
  ]);
  // Toggle OFF and verify persistence + forwarding
  autoBox().checked=false;autoBox().fire('change');
  assert.equal(store.get('h3c_ref_auto_approve'),'false');
  calls.length=0;
  generateButton(panel).fire('click');await new Promise(setImmediate);
  oneBtn().fire('click');await new Promise(setImmediate);
  assert.deepEqual(calls,[
   ['batch',['a','b'],{autoApprove:false}],
   ['one','a',{autoApprove:false}],
  ]);
 } finally {
  globalThis.localStorage=prevStorage;
 }
});

test('clicking a candidate thumbnail opens a preview dialog and destroy cleans it up',async()=>{
 const panel=await open();
 const cand={id:'c1',file:{type:'output',filename:'sheet.png'},sha256:'a'.repeat(64),input_fingerprint:'a-v1',request_id:'r',prompt_id:'p',batch_index:0,provenance:{}};
 panel.host.referenceCatalog=async()=>[{...rows[0],status:'candidates',candidates:[cand]}];
 await panel.refresh();
 const thumb=findAll(panel.body,n=>n.classList?.contains('h3cr-candidate-thumb'))[0];
 assert.ok(thumb);
 thumb.fire('click');
 assert.ok(panel.previewDialog);
 assert.equal(panel.previewDialog.tagName,'DIALOG');
 panel.destroy();
 assert.equal(panel.previewDialog,null);
});

test('outdated row with a fresh current candidate previews the fresh candidate rather than the stale approved image',async()=>{
 const staleApproved={id:'c-old',file:{type:'output',filename:'old-approved.png'},sha256:'0'.repeat(64),input_fingerprint:'old-fp',request_id:'r0',prompt_id:'p0',batch_index:0,provenance:{}};
 const freshCandidate={id:'c-new',file:{type:'output',filename:'fresh-regen.png'},sha256:'1'.repeat(64),input_fingerprint:'a-v1',request_id:'r1',prompt_id:'p1',batch_index:0,provenance:{}};
 const uploadedRef={file:{type:'input',filename:'uploaded.png'}};
 const panel=await open();
 panel.host.viewUrl=file=>'/view/'+file.filename;
 panel.host.referenceCatalog=async()=>[
  {...rows[0],status:'outdated',approved:{candidate_id:'c-old',revision:1},candidates:[staleApproved,freshCandidate]},
  {...rows[1],status:'approved',existing_images:[uploadedRef],candidates:[{id:'b-alt',file:{type:'output',filename:'alt.png'},sha256:'2'.repeat(64),input_fingerprint:'b-v1',request_id:'r2',prompt_id:'p2',batch_index:0,provenance:{}}]},
 ];
 await panel.refresh();
 const rowA=findAll(panel.body,n=>n.classList?.contains('h3cr-item-row')&&n.dataset.asset==='a')[0];
 assert.equal(findAll(rowA,n=>n.tagName==='IMG')[0].src,'/view/fresh-regen.png');
 assert.ok(rowA.textContent.includes('Needs approval'));
 const approveA=findAll(rowA,n=>n.dataset?.action==='inline-approve')[0];
 assert.ok(approveA);
 // Approved row backed by an uploaded existing_image keeps showing the uploaded image over an unapproved alt candidate
 const rowB=findAll(panel.body,n=>n.classList?.contains('h3cr-item-row')&&n.dataset.asset==='b')[0];
 assert.equal(findAll(rowB,n=>n.tagName==='IMG')[0].src,'/view/uploaded.png');
});
