import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './fake_dom.mjs';
import {ReferenceClient,applyReferenceApprovals} from '../../web/h3c_reference_preparation.mjs';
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

test('applyReferenceApprovals sends single or batch payloads and commits as one undo step',async()=>{
  const cand=(id,fp)=>({id,file:{type:'output',filename:id+'.png'},sha256:'a'.repeat(64),input_fingerprint:fp});
  const state={boxes:[],reference_preparation:{version:1,generate:{cast:true,locations:true,props:false},requests:[],assets:[
    {key:'a',category:'cast',role:'identity',candidates:[cand('p1:0','fp-a')]},
    {key:'b',category:'locations',role:'location',candidates:[cand('p2:0','fp-b')]},
  ]}};
  const sent=[],writes=[];let undoSteps=0,changed=0;
  const host={
    referenceContext:()=> 'ctx',
    referenceState:()=>state,
    referenceCatalog:async()=>[
      {key:'a',input_fingerprint:'fp-a'},
      {key:'b',input_fingerprint:'fp-b'},
    ],
    request:async(url,body)=>{sent.push({url,body});return {ok:true,timeline:{...structuredClone(state),approved_batch:true}};},
    writeReferenceState:async next=>{writes.push(next);Object.assign(state,structuredClone(next));},
    undoStep:()=>{undoSteps++;},
    referenceChanged:()=>{changed++;},
  };
  await applyReferenceApprovals(host,[
    {asset_key:'a',candidate_id:'p1:0',expected_revision:0},
    {asset_key:'b',candidate_id:'p2:0',expected_revision:0},
  ]);
  assert.equal(sent.length,1);
  assert.equal(sent[0].url,'/h3c/reference-assets/approve');
  assert.equal(sent[0].body.approvals.length,2);
  assert.equal(writes.length,1);
  assert.equal(undoSteps,2);
  assert.equal(changed,1);
});

test('ReferenceClient auto-approves newly generated unapproved assets on completion, but skips already-approved or stale assets',async()=>{
  const makeHarness=(rowStatus='missing',catalogFp='fp-a')=>{
    const state={boxes:[],reference_preparation:{version:1,generate:{cast:true,locations:false,props:false},requests:[],assets:[]}};
    const approvedCalls=[];
    let resultState='queued';
    const host={
      referenceContext:()=> 'ctx',
      referenceState:()=>state,
      referenceChanged(){},
      referenceCatalog:async()=>{
        const savedAsset=state.reference_preparation.assets.find(a=>a.key==='a');
        return [{key:'a',name:'Mara',category:'cast',role:'identity',status:savedAsset?.approved?'approved':rowStatus,
          input_fingerprint:catalogFp,prompt:'Mara prompt',candidates:savedAsset?.candidates??[],approved:savedAsset?.approved}];
      },
      prepareReference:async req=>({ok:true,prompt_id:'p-auto',prompt:{},outputs:[],provenance:{prompt:'x'},request:{...req,request_id:'r-auto',workflow:{ui:{}}}}),
      request:async(url,body)=>{
        if(url==='/prompt')return {prompt_id:body.prompt_id};
        if(url==='/h3c/reference-assets/result')return {ok:true,state:resultState,images:resultState==='complete'?[{file:{type:'output',filename:'sheet.png'},sha256:'a'.repeat(64),prompt_id:'p-auto',batch_index:0}]:[]};
        if(url==='/h3c/reference-assets/approve'){
          approvedCalls.push(body);
          const next=JSON.parse(body.timeline);
          const asset=next.reference_preparation.assets.find(a=>a.key===body.asset_key);
          asset.approved={candidate_id:body.candidate_id,revision:(body.expected_revision??0)+1};
          return {ok:true,timeline:next};
        }
        return {ok:true};
      },
      writeReferenceState:async next=>{Object.assign(state,structuredClone(next));},
    };
    return {state,approvedCalls,setComplete:()=>{resultState='complete';},client:new ReferenceClient(host)};
  };

  // 1. Missing asset with autoApprove: true -> auto-approved on completion
  const missing=makeHarness('missing','fp-a');
  await missing.client.generateAsset('a',{autoApprove:true});
  missing.setComplete();
  await missing.client.recover();
  assert.equal(missing.approvedCalls.length,1);
  assert.equal(missing.approvedCalls[0].asset_key,'a');
  assert.equal(missing.approvedCalls[0].candidate_id,'p-auto:0');
  assert.equal(missing.state.reference_preparation.assets[0].approved.candidate_id,'p-auto:0');

  // 2. Already-approved asset with autoApprove: true -> NOT overwritten on regeneration
  const existing=makeHarness('approved','fp-a');
  await existing.client.generateAsset('a',{autoApprove:true});
  existing.setComplete();
  await existing.client.recover();
  assert.equal(existing.approvedCalls.length,0);
  assert.equal(existing.state.reference_preparation.assets[0].candidates.length,1);

  // 3. Batch generateSelected with autoApprove: true -> auto-approves missing item
  const batch=makeHarness('missing','fp-a');
  batch.setComplete();
  await batch.client.generateSelected(['a'],{autoApprove:true});
  assert.equal(batch.approvedCalls.length,1);
  assert.equal(batch.state.reference_preparation.assets[0].approved.candidate_id,'p-auto:0');
});
