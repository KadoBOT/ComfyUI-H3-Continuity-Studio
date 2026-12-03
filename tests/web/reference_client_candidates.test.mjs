import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';
import {ReferenceClient} from '../../web/h3c_reference_preparation.mjs';
installDom();

const image={file:{type:'output',filename:'sheet.png'},sha256:'a'.repeat(64),prompt_id:'p1',batch_index:0};
const receipt=(state,extra={})=>({request_id:'r1',prompt_id:'p1',asset_key:'a',state,input_fingerprint:'old',provenance:{prompt:'x'},...extra});
function client({catalogFingerprint='new',requests=[],candidates=[]}={}) {
  const state={boxes:[],reference_preparation:{version:1,generate:{cast:true,locations:false,props:false},requests,
    assets:[{key:'a',category:'cast',role:'identity',candidates}]}};
  const host={referenceContext:()=> 'ctx',referenceState:()=>state,referenceChanged(){},request:async()=>({ok:true}),
    referenceCatalog:async()=>[{key:'a',category:'cast',status:'missing',input_fingerprint:catalogFingerprint}],
    writeReferenceState:async next=>{Object.assign(state,structuredClone(next));}};
  return {state,host,client:new ReferenceClient(host)};
}
const saved=state=>state.reference_preparation.assets[0].candidates;

test('a finished image is kept when the reference was edited while it rendered, and shows as out of date',async()=>{
  const {client:references,state}=client();
  await references.save(receipt('complete',{images:[image]}),'ctx');
  assert.equal(saved(state).length,1);
  assert.equal(saved(state)[0].input_fingerprint,'old');
  assert.notEqual(saved(state)[0].input_fingerprint,'new');
});

test('a finished image whose candidate was never saved is adopted once',async()=>{
  const {client:references,state}=client({requests:[receipt('complete',{images:[image]})]});
  assert.equal(await references.adoptFinished(),1);
  assert.deepEqual(saved(state).map(c=>c.id),['p1:0']);
  assert.equal(await references.adoptFinished(),0);
  assert.equal(saved(state).length,1);
});

test('adopting leaves unfinished requests and requests without a reference alone',async()=>{
  const {client:references,state}=client({requests:[receipt('queued',{images:[image]}),receipt('complete',{asset_key:'gone',images:[image]})]});
  assert.equal(await references.adoptFinished(),0);
  assert.equal(saved(state).length,0);
});

test('save and adoptFinished recover completed images even when the asset row is missing from assets',async()=>{
  const state={boxes:[],reference_preparation:{version:1,generate:{cast:true,locations:false,props:false},
    requests:[receipt('complete',{asset_key:'e23',images:[image]})],assets:[]}};
  const host={referenceContext:()=> 'ctx',referenceState:()=>state,referenceChanged(){},request:async()=>({ok:true}),
    referenceCatalog:async()=>[{key:'e23',category:'cast',role:'identity',name:'Woman in Trench',status:'missing',input_fingerprint:'old',candidates:[]}],
    writeReferenceState:async next=>{Object.assign(state,structuredClone(next));}};
  const references=new ReferenceClient(host);
  assert.equal(await references.adoptFinished(),1);
  assert.equal(state.reference_preparation.assets.length,1);
  assert.equal(state.reference_preparation.assets[0].key,'e23');
  assert.deepEqual(state.reference_preparation.assets[0].candidates.map(c=>c.id),['p1:0']);
  assert.equal(await references.adoptFinished(),0);

  // Also works directly via save(complete) when assets array lacks the row.
  state.reference_preparation.assets=[];
  await references.save(receipt('complete',{asset_key:'e23',images:[image]}),'ctx');
  assert.equal(state.reference_preparation.assets.length,1);
  assert.deepEqual(state.reference_preparation.assets[0].candidates.map(c=>c.id),['p1:0']);
});

test('generateSelected and generateAsset stop cleanly before mutating state when referenceReady rejects (unresolved conflict)',async()=>{
  let writes=0,prompts=0;
  const state={boxes:[],reference_preparation:{version:1,generate:{cast:true,locations:false,props:false},requests:[],assets:[]}};
  const host={
    referenceContext:()=> 'ctx',
    referenceState:()=>state,
    referenceChanged(){},
    referenceReady:async()=>{throw new Error('Resolve the story conflict before preparing references.');},
    referenceCatalog:async()=>[{key:'e23',category:'cast',role:'identity',name:'Woman',status:'missing',input_fingerprint:'fp1',prompt:'p',candidates:[]}],
    prepareReference:async()=>{prompts++;return {request:{request_id:'r1',asset_key:'e23',input_fingerprint:'fp1',workflow:{ui:{}}},prompt_id:'p1',prompt:{},outputs:[],provenance:{}};},
    request:async()=>({ok:true}),
    writeReferenceState:async()=>{writes++;},
  };
  const references=new ReferenceClient(host);
  await assert.rejects(()=>references.generateSelected(['e23']),/Resolve the story conflict/);
  await assert.rejects(()=>references.generateAsset('e23'),/Resolve the story conflict/);
  assert.equal(writes,0,'must not mutate state while conflict is unresolved');
  assert.equal(prompts,0,'must not prepare or queue generation while conflict is unresolved');
  assert.equal(references.batch,null);
});
