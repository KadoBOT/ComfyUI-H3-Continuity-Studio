import {readPromptFields,writePromptField,SECTION_TITLES,RETENTION_VISUAL,RETENTION_AUDIO,SUMMARY_TASKS,SHOT_FIELDS} from './h3c_prompt_fields.mjs?v=20b26397e4c2';
import {promptSections,promptShots,replacePromptRanges} from './h3c_prompt_sections.mjs?v=1f35473e5668';
import {SwitchSection} from './h3c_switch_section.mjs?v=c253500f4908';
import {MentionLayer} from './h3c_mentions.mjs?v=98dc8848e967';
import {shotTiming,editPromptShot} from './h3c_prompt_shots.mjs?v=7b64407054fd';
import {decorateIcon,icon,iconButton} from './h3c_icons.mjs?v=2123dfc8c97d';
import {FieldAssistController,LEAVE_ASSIST_MESSAGE} from './h3c_field_assist.mjs?v=2a1ffe87c022';
import {CAMERA_CUE_KEYS,CameraPickerModal,recommendCameraSubjects,summarizeShotCamera} from './h3c_camera_picker.mjs?v=d94236326524';
const el=(tag,cls,text)=>{const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined)node.textContent=text;return node;};
const button=(text,action)=>{const node=el('button','h3ct-button',text);node.type='button';node.addEventListener('click',action);return node;};
const SECTION_ICONS={subject_definitions:'cast',summary:'story',retention_analysis:'refs',integrated_multimodal_description:'shots',
  detailed_description:'shots',overall_soundscape:'sound',non_diegetic_music:'audio'};
// Advanced shot details, one tab each after Shots; every advanced SHOT_FIELDS key belongs to exactly one.
const DETAIL_TABS=[
  {key:'detail_action',title:'Action',icon:'motion',fields:['initial_state','trigger','action','contact','reaction','physical_response']},
  {key:'detail_camera',title:'Camera',icon:'camera',fields:['composition','shot_size','camera_position','camera_movement','camera_direction','camera_speed','camera_amplitude','camera_subject','focus','depth_of_field']},
  {key:'detail_effects',title:'Effects',icon:'effects',fields:['effect_trigger','effect','effect_motion','effect_response']},
  {key:'detail_lighting',title:'Lighting',icon:'light',fields:['lighting','light_direction','colour_contrast','reflections','atmosphere','materials']},
  {key:'detail_acting',title:'Acting',icon:'face',fields:['gaze','expression','breathing','posture','hands']},
  {key:'detail_continuity',title:'Continuity',icon:'link',fields:['continuity','recovery','end_state']},
];
const titleOf=name=>SECTION_TITLES[name]??DETAIL_TABS.find(t=>t.key===name)?.title??'Existing text';
export const hasAdvancedCues=(source,{tags=[]}={})=>readPromptFields(source,{tags}).sections
  .some(s=>s.entries.some(e=>e.kind==='cue'&&SHOT_FIELDS.find(f=>f.key===e.value.key)?.advanced&&e.value.text.trim()));
let ids=0;
const style=()=>{
  if(document.getElementById('h3pf-style'))return;
  const node=el('style');node.id='h3pf-style';node.textContent=`
.h3pf{border:0;padding:0;margin:0;min-width:0}.h3pf [hidden]{display:none!important}.h3pf>legend{width:100%;padding:0;margin:0 0 8px;min-width:0}
.h3pf-tabs-wrap{position:relative;display:flex;align-items:center;gap:2px;width:100%;max-width:100%;min-width:0;margin-bottom:12px;padding:2px;border-radius:7px;background:#ffffff08;box-sizing:border-box}
.h3pf .h3pf-tabs-wrap .h3pf-tabs.h3ct-section-tabs{flex:1 1 auto;min-width:0;width:auto;max-width:100%;margin:0;padding:0;background:transparent;border-radius:5px;display:flex;flex-wrap:nowrap;align-items:center;gap:2px;overflow-x:auto;overflow-y:hidden;scrollbar-width:none;-ms-overflow-style:none}
.h3pf .h3pf-tabs-wrap .h3pf-tabs.h3ct-section-tabs::-webkit-scrollbar{display:none}
.h3pf .h3pf-tabs-wrap .h3pf-tabs [role=tab]{flex:0 0 auto}
.h3pf-tabs [aria-selected=true]{border-color:#809fcc;background:#293545}.h3pf-tabs .empty>.h3ci-caption{opacity:.6}
.h3pf-tabs-wrap.has-right .h3pf-tabs{-webkit-mask-image:linear-gradient(to right,#000 calc(100% - 26px),transparent);mask-image:linear-gradient(to right,#000 calc(100% - 26px),transparent)}
.h3pf-tabs-wrap.has-left .h3pf-tabs{-webkit-mask-image:linear-gradient(to left,#000 calc(100% - 26px),transparent);mask-image:linear-gradient(to left,#000 calc(100% - 26px),transparent)}
.h3pf-tabs-wrap.has-left.has-right .h3pf-tabs{-webkit-mask-image:linear-gradient(to right,transparent,#000 24px,#000 calc(100% - 24px),transparent);mask-image:linear-gradient(to right,transparent,#000 24px,#000 calc(100% - 24px),transparent)}
.h3pf-tabs-nav{flex:none;width:24px;height:28px;min-height:28px;padding:0!important;display:inline-flex;align-items:center;justify-content:center;border-radius:5px;color:#c9d6ea;background:rgba(255,255,255,.06);border:1px solid rgba(130,156,196,.22)}
.h3pf-tabs-nav:hover:not(:disabled){color:#f2f6ff;background:rgba(91,143,232,.22);border-color:rgba(91,143,232,.55)}
.h3pf-tabs-nav svg{width:14px;height:14px}
.h3pf-row{padding:10px 0;border-bottom:1px solid #343a46;min-width:0}.h3pf-fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(150px,100%),1fr));gap:8px}
.h3pf-row-head{display:flex;align-items:center;gap:4px;margin-bottom:4px}.h3pf-row-head>strong{margin-right:auto}
.h3pf-block-head{display:flex;align-items:center;justify-content:space-between;gap:6px;padding:4px 0 8px;border-bottom:1px solid #343a46;margin-bottom:4px;font-size:12px;color:#d7dde8}
.h3pf-field{display:flex;flex-direction:column;gap:4px;margin:6px 0;min-width:0}.h3pf-field>span,.h3pf-label-row>label{font-size:12px;color:var(--h3b-muted,#aab2bf)}
.h3pf-label-row{display:flex;align-items:center;justify-content:space-between;gap:6px}
.h3pf-input-wrap{position:relative;min-width:0}
.h3pf-row-actions{display:inline-flex;align-items:center;gap:2px;flex:none}
.h3pf-icon-btn{padding:2px 5px;min-height:22px;line-height:1;opacity:.82;flex:none}
.h3pf-icon-btn:hover,.h3pf-icon-btn:focus-visible{opacity:1;border-color:#5b8fe8}
.h3pf-icon-btn svg{width:14px;height:14px}
.h3pf-section-footer{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:14px;padding:10px;border:1px dashed #3e4656;border-radius:6px;background:rgba(255,255,255,.025)}
.h3pf-section-footer>select{flex:1 1 180px;width:auto}
.h3pf-section-footer>button{flex:none}
.h3pf :is(input,select,textarea){box-sizing:border-box;width:100%;min-width:0;max-width:100%}.h3pf textarea{resize:vertical}
.h3pf-actions{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}.h3pf-error{color:#ffc2bb;white-space:pre-wrap;overflow-wrap:anywhere}
.h3pf :is(input,textarea,select,button):focus-visible{outline:2px solid #8fbcff;outline-offset:2px}.h3pf input[type=checkbox]{width:auto}
.h3pf-cam-bar{display:flex;flex-direction:column;gap:6px;margin:6px 0;padding:8px 10px;border:1px solid #2e3647;border-radius:6px;background:#191d27}
.h3pf-cam-top{display:flex;align-items:center;gap:6px}
.h3pf-cam-label{font-size:12px;font-weight:600;color:#cdd6e5;margin-right:auto}
.h3pf-cam-pills{display:flex;flex-wrap:wrap;gap:5px}
.h3pf-cam-pill{display:inline-flex;align-items:center;gap:4px;padding:2px 7px;border-radius:4px;font-size:12px;background:#222938;border:1px solid #384359;color:#dce6f5;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3pf-cam-pill.muted{background:transparent;border-style:dashed;border-color:#323948;color:#8896ab}
.h3pf-ac-menu{position:absolute;top:calc(100% + 2px);left:0;right:0;z-index:40;max-height:220px;overflow-y:auto;padding:4px;border-radius:6px;background:#181c24;border:1px solid #3c4659;box-shadow:0 10px 26px rgba(0,0,0,.55);display:flex;flex-direction:column;gap:2px}
.h3pf-ac-group{padding:4px 7px 2px;font-size:10px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;color:#8796ad}
.h3pf-ac-note{padding:5px 7px;font-size:11px;line-height:1.35;color:#d6b87c;background:rgba(214,184,124,.09);border:1px solid rgba(214,184,124,.25);border-radius:4px;margin:2px 2px 4px}
.h3pf-ac-opt{display:flex;flex-direction:column;gap:1px;padding:5px 8px;border-radius:4px;cursor:pointer;text-align:left;color:#dce5f5;font-size:12px;line-height:1.3}
.h3pf-ac-opt:hover,.h3pf-ac-opt[aria-selected=true]{background:#263c5e;color:#f3f8ff}
.h3pf-ac-label{font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3pf-ac-hint{font-size:11px;color:#93a2b8;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3pf-ac-opt[aria-selected=true] .h3pf-ac-hint{color:#c4d8f8}
`;document.head.append(node);
};

export class PromptFormPanel {
  constructor(editor) {
    style();this.editor=editor;this.root=el('fieldset','h3pf');this.drafts=new Map();this.newRows=[];this.marks=[];
    this.section=null;this.controls=new Map();this.serial=++ids;this.message='';this.sectionStash=new Map();
    this.advanced=false;this.advancedPins=new Map();this.advancedKept=new Map();this.customRelationships=new Set();
    this.effectSlots=new Map();this.actionSlots=new Map();this.assist=new FieldAssistController(this);this._aiStatusRequested=false;
    this.cameraPicker=null;this._pickerCtx=null;this._tabsScrollLeft=0;this._tabsResizeObserver=null;this._suppressAcFocusKey=null;
  }
  // As the Studio's Story Advanced: on while the clip has advanced details or after the user turns it on; off removes
  // them from the prompt, kept until it comes back on. A read-only Timeline only shows or hides them.
  toggleAdvanced(on,cues) {
    const video=this.editor.video(),id=video.id;
    if(this.editor.readOnly?.length){this.advancedPins.set(id,on);this.render();return;}
    if(on) {
      this.advancedPins.set(id,true);
      const kept=this.advancedKept.get(id);this.advancedKept.delete(id);
      if(kept)this.restoreAdvanced(video,kept);
      this.render();return;
    }
    if(!this.canLeave())return;
    if(cues.length) {
      const names=[...new Set(cues.map(({entry})=>SHOT_FIELDS.find(f=>f.key===entry.value.key).prefix.replace(' N','')))].join(', ');
      if(!globalThis.confirm?.(`Remove ${names} from this clip's prompt? Turning Advanced on again brings them back.`)){this.render();return;}
      const source=video.prompt;
      const next=replacePromptRanges(source,cues.map(({entry})=>{
        const start=entry.range.start-(source[entry.range.start-1]==='\n'?1:0);
        return {start,end:entry.range.end,before:source.slice(start,entry.range.end),text:''};
      }));
      if(this.editor.applyPrompt(source,next,{structural:true})===false){this.message='This prompt is read-only or changed.';this.render();return;}
      this.advancedKept.set(id,{before:source,after:next,cues:cues.map(({section,entry})=>({section,shot:entry.shot,value:entry.value}))});
      this.source=next;
    }
    this.advancedPins.delete(id);
    for(const slots of [this.effectSlots,this.actionSlots])for(const key of slots.keys())if(key.startsWith(id+':'))slots.delete(key);
    this.render();
  }
  restoreAdvanced(video,kept) {
    const source=video.prompt;let next=kept.before,lost=0;
    if(source!==kept.after) {
      next=source;
      for(const cue of kept.cues) {
        try{next=writePromptField(next,{expectedSource:next,section:cue.section,kind:'cue',shot:cue.shot,entry:null,value:cue.value},{tags:this.tags()});}
        catch{lost++;}
      }
    }
    if(next!==source&&this.editor.applyPrompt(source,next,{structural:true})!==false)this.source=next;
    this.message=lost?`${lost} advanced detail${lost===1?'':'s'} could not be restored because ${lost===1?'its shot is':'their shots are'} gone.`:'';
  }
  tags(){return this.editor.pickedInfo?.().tags??[];}
  hasDrafts(){return this.drafts.size>0||this.assist.blocksLeave();}
  canLeave(){
    this.cameraPicker?.close?.();
    this.assist.closeTransient();
    if(this.assist.blocksLeave()){this.message=LEAVE_ASSIST_MESSAGE;this.render();return false;}
    if(!this.drafts.size)return true;
    this.message='Finish or discard the unsaved field before leaving this clip.';this.render();return false;
  }
  discardDrafts(message=''){this.cameraPicker?.close?.();this.assist.reset();this.drafts.clear();this.newRows=[];this.newShot=false;this.message=message;this.render();}
  destroy(){this._tabsResizeObserver?.disconnect?.();this._tabsResizeObserver=null;for(const mark of this.marks)mark.destroy();this.marks=[];}
  dispose(){this.cameraPicker?.destroy?.();this.cameraPicker=null;this.assist.dispose();this.destroy();}
  focusSubject(label){this.section='subject_definitions';this.editor.setTab?.('prompt');this.render();this.controls.get(`${label} description`)?.focus?.();}
  field(parent,label,value,onChange,{options=null,multiple=false,area=false,suggestions=null,assist=null,actions=null}={}) {
    const wrap=el('div','h3pf-field'),labelRow=el('div','h3pf-label-row'),name=el('label',null,label);
    const input=el(options?'select':area?'textarea':'input',options?'h3ct-select':'h3ct-text');
    input.setAttribute('aria-label',label);input.id=`h3pf-${this.serial}-${this.controls.size}`;input.dataset.key=label;
    name.htmlFor=input.id;name.setAttribute('for',input.id);labelRow.append(name);
    if(actions?.length){const bar=el('div','h3pf-row-actions');bar.append(...actions);labelRow.append(bar);}
    if(options) {
      input.multiple=multiple;
      if(!multiple)options=[['','Choose…'],...options];
      for(const item of options){const [key,title]=Array.isArray(item)?item:[item,item];const option=el('option',null,title);option.value=String(key);option.selected=multiple?(value??[]).includes(key):key===value;input.append(option);}
    }
    if(!multiple)input.value=String(value??'');if(area)input.rows=3;
    input.addEventListener(options?'change':'input',()=>onChange(multiple?[...input.options].filter(o=>o.selected)
      .map(o=>options.map(item=>Array.isArray(item)?item[0]:item).find(key=>String(key)===o.value)):input.value));
    wrap.append(labelRow);
    if(suggestions){const list=el('datalist');list.id=input.id+'-options';for(const s of suggestions){const o=el('option');o.value=s;list.append(o);}input.setAttribute('list',list.id);wrap.append(list);}
    const inputWrap=el('div','h3pf-input-wrap');
    if(area&&this.editor.mentionHooks){const mark=new MentionLayer(input,this.editor.mentionHooks());this.marks.push(mark);inputWrap.append(mark.root);}
    else inputWrap.append(input);
    wrap.append(inputWrap);
    input.addEventListener('focus',()=>{this.editor.activePromptEl=input;});
    if(assist)this.assist.attach(wrap,labelRow,input,assist,inputWrap);
    parent.append(wrap);this.controls.set(label,input);return input;
  }
  edit(section,index,key,kind,patch,newShot=null,{structural=false}={}) {
    const source=this.editor.video().prompt;
    if(source!==this.source||this.drafts.get(key)?.source&&this.drafts.get(key).source!==source){this.draftMessage('The prompt changed. Discard this draft before editing.');return;}
    const parsed=readPromptFields(source,{tags:this.tags()});
    const entry=index==null?null:parsed.sections.filter(s=>s.key===section).flatMap(s=>s.entries)[index];
    const base=this.drafts.get(key)?.value??entry?.value??this.newRows.find(r=>r.key===key)?.value??{};
    const value=patch===null?null:{...base,...(typeof patch==='function'?patch(base):patch)};
    try {
      if(kind==='dialogue'&&this.editor.video().dialogue!=='manual')throw new Error('Switch to Typed in the prompt before editing manual dialogue.');
      if(value===null&&kind==='definition'&&this.editor.box()?.cast?.[entry.value.target])throw new Error('Unlink this subject from Cast before deleting its definition.');
      const shot=entry?.shot??this.newRows.find(r=>r.key===key)?.shot??newShot;
      const next=writePromptField(source,{expectedSource:source,section,kind,shot,entry,value},{tags:this.tags()});
      if(index==null&&kind==='dialogue'&&value&&!value.text?.trim()) {
        const pending=this.newRows.find(r=>r.key===key);if(pending)pending.value=value;
        this.drafts.delete(key);this.draftMessage('');return;
      }
      const removedCue=(kind==='cue'||kind==='dialogue')&&!value?.text?.trim();
      if(removedCue&&entry&&value&&kind==='dialogue') {
        this.newRows.push({section,kind:'dialogue',shot:entry.shot,key:'dialogue:new:'+ ++ids,value});
      }
      if(this.editor.applyPrompt(source,next,{structural:structural||index==null||value===null||removedCue})===false)throw new Error('This prompt is read-only or changed.');
      this.source=next;this.drafts.delete(key);this.message='';
      if(index==null||value===null||removedCue){this.newRows=this.newRows.filter(r=>r.key!==key);this.render();}
      else {const note=this.note; if(note)note.textContent='';}
    } catch(error){this.drafts.set(key,{value,source});this.draftMessage(error.message);}
  }
  draftMessage(message) {
    this.message=message;if(this.note)this.note.textContent=message;
    if(this.discardButton)this.discardButton.hidden=!this.hasDrafts();
  }
  applyShot(change,key='shot:new') {
    const editor=this.editor,source=editor.video().prompt;
    if(editor.readOnly?.length)return;
    try {
      if(source!==this.source||this.drafts.get(key)?.source&&this.drafts.get(key).source!==source)throw new Error('The prompt changed. Discard this draft and reopen the field.');
      const trial=editPromptShot(editor.state,editor.selected,change,editor.host.context(),editor.pickedLayer?.()?.id??null);
      const next=editor.pickedLayer?.()?trial.boxes[editor.selected].layers.find(v=>v.id===editor.video().id):trial.boxes[editor.selected];
      if(change.kind==='append'&&!promptSections(next.prompt))next.prompt='integrated_multimodal_description:\n'+next.prompt;
      const previews=editor.video().previews;
      this.drafts.delete(key);this.newShot=false;this.message='';
      editor.video().previews=next.previews;
      if(editor.applyPrompt(source,next.prompt,{structural:true})===false){editor.video().previews=previews;throw new Error('The prompt is read-only or changed.');}
      this.render();
    } catch(error){this.draftMessage(error.message);}
  }
  _isCompleteNewRow(kind, value) {
    if (!value) return false;
    if (kind === 'definition') return Boolean(value.target && !(value.sources ?? []).some((s) => !s.slot));
    if (kind === 'retention') return Boolean(value.target && value.relationship?.trim());
    if (kind === 'dialogue') {
      return Boolean(value.speakers?.length && !value.speakers.some((s) => !/^S[1-9]\d*$/.test(s))
        && value.language?.trim() && !/[\[\]\r\n<>]/.test(value.language) && !(value.toNext && value.cutoff));
    }
    return true;
  }
  _attachTabBlock(parent, {blockKey, label, fields, pinAdvanced = false}) {
    if (!fields.length || !this.assist.canAssist()) return;
    const head = el('div', 'h3pf-block-head');
    head.append(el('strong', null, label));
    parent.prepend(head);
    const id = `${this.editor.video().id}:block:${blockKey}:tab`;
    this.assist.attachBlock(parent, head, {
      id, blockKey, scope: 'tab', shotNumber: null, label, fields,
      onAccept: (proposals) => this.applyBlockFields(fields, proposals, {pinAdvanced}),
    });
  }
  applyBlockFields(descriptors, proposalsMap, {pinAdvanced = false} = {}) {
    const editor = this.editor, video = editor.video();
    if (!video || editor.readOnly?.length) return {ok: false, error: 'This prompt is read-only or changed.'};
    const source = video.prompt;
    if (source !== this.source) return {ok: false, error: 'The prompt changed. Discard this draft before editing.'};
    const tags = this.tags();
    let next = source;
    const committedDraftKeys = new Set();
    const promotedActions = new Set();
    const insertedOrdinals = new Map();
    const visualSection = (parsed, preferred) =>
      parsed.sections.find((s) => s.key === preferred)?.key
      ?? parsed.sections.find((s) => s.key === 'detailed_description' || s.key === 'integrated_multimodal_description')?.key
      ?? preferred;

    try {
      for (const d of descriptors) {
        const current = String(d.getValue?.() ?? '');
        const proposed = proposalsMap.has(d.id) ? String(proposalsMap.get(d.id) ?? '') : current;
        if (proposed === current) continue;

        const parsed = readPromptFields(next, {tags});
        if (d.kind === 'cue') {
          const secKey = visualSection(parsed, d.section);
          const secEntries = parsed.sections.filter((s) => s.key === secKey).flatMap((s) => s.entries);
          const shotCues = secEntries.filter((e) => e.shot === d.shotNumber && e.kind === 'cue');
          let entry = shotCues.find((e) => e.value.key === d.cueKey && (e.value.index ?? null) === d.cueIndex) ?? null;
          if (!entry && d.cueKey === 'action' && d.cueIndex === null && promotedActions.has(d.shotNumber)) {
            entry = shotCues.find((e) => e.value.key === 'action' && e.value.index === 1) ?? null;
          }
          const hadSingleton = d.cueKey === 'action' && shotCues.some((e) => e.value.key === 'action' && e.value.index === null);
          const writeIndex = entry ? entry.value.index : d.cueIndex;
          next = writePromptField(next, {
            expectedSource: next, section: secKey, kind: 'cue', shot: d.shotNumber,
            entry, value: {key: d.cueKey, index: writeIndex, text: proposed},
          }, {tags});
          if (hadSingleton && d.cueKey === 'action' && d.cueIndex != null && d.cueIndex >= 2 && proposed.trim()) {
            promotedActions.add(d.shotNumber);
          }
        } else if (d.kind === 'narrative') {
          const secKey = visualSection(parsed, d.section);
          const entry = parsed.sections.filter((s) => s.key === secKey).flatMap((s) => s.entries)
            .find((e) => e.kind === 'narrative' && e.shot === d.shotNumber) ?? null;
          next = writePromptField(next, {
            expectedSource: next, section: secKey, kind: 'narrative', shot: d.shotNumber,
            entry, value: {text: proposed},
          }, {tags});
        } else if (d.kind === 'dialogue') {
          if (video.dialogue !== 'manual') throw new Error('Switch to Typed in the prompt before editing manual dialogue.');
          const secKey = visualSection(parsed, d.section);
          const shotDialogues = parsed.sections.filter((s) => s.key === secKey).flatMap((s) => s.entries)
            .filter((e) => e.kind === 'dialogue' && e.shot === d.shotNumber);
          const ord = d.draftKey && insertedOrdinals.has(d.draftKey) ? insertedOrdinals.get(d.draftKey) : d.entryOrdinal;
          const entry = ord != null ? (shotDialogues[ord] ?? null) : null;
          if (d.fieldKey === 'dialogue_words' && entry && !proposed.trim()) {
            throw new Error('Dialogue words cannot be empty. Keep the existing words or remove the dialogue row directly.');
          }
          const base = entry?.value ?? d.draftValue ?? {};
          const patchKey = d.fieldKey === 'dialogue_words' ? 'text' : 'delivery';
          const value = {...base, [patchKey]: proposed};
          if (!entry && !value.text?.trim()) {
            if (d.fieldKey === 'dialogue_delivery' && proposed.trim()) {
              throw new Error('Add dialogue words before applying dialogue delivery.');
            }
            continue;
          }
          next = writePromptField(next, {
            expectedSource: next, section: secKey, kind: 'dialogue', shot: d.shotNumber,
            entry, value,
          }, {tags});
          if (d.draftKey) {
            committedDraftKeys.add(d.draftKey);
            if (!insertedOrdinals.has(d.draftKey)) insertedOrdinals.set(d.draftKey, shotDialogues.length);
          }
          if (d.rowKey) committedDraftKeys.add(d.rowKey);
        } else if (d.kind === 'definition') {
          const defs = parsed.sections.filter((s) => s.key === 'subject_definitions').flatMap((s) => s.entries)
            .filter((e) => e.kind === 'definition');
          const entry = d.entryOrdinal != null ? (defs[d.entryOrdinal] ?? null) : null;
          const base = entry?.value ?? d.draftValue ?? {};
          next = writePromptField(next, {
            expectedSource: next, section: 'subject_definitions', kind: 'definition', shot: null,
            entry, value: {...base, description: proposed},
          }, {tags});
          if (d.draftKey) committedDraftKeys.add(d.draftKey);
          if (d.rowKey) committedDraftKeys.add(d.rowKey);
        } else if (d.kind === 'retention') {
          const rets = parsed.sections.filter((s) => s.key === 'retention_analysis').flatMap((s) => s.entries)
            .filter((e) => e.kind === 'retention');
          const entry = d.entryOrdinal != null ? (rets[d.entryOrdinal] ?? null) : null;
          const base = entry?.value ?? d.draftValue ?? {};
          next = writePromptField(next, {
            expectedSource: next, section: 'retention_analysis', kind: 'retention', shot: null,
            entry, value: {...base, detail: proposed},
          }, {tags});
          if (d.draftKey) committedDraftKeys.add(d.draftKey);
          if (d.rowKey) committedDraftKeys.add(d.rowKey);
        } else if (d.kind === 'existing') {
          if (d.virtualSoundscape && !proposed.trim()) continue;
          const existingEntries = parsed.sections.filter((s) => s.key === d.section).flatMap((s) => s.entries);
          const entry = d.entryOrdinal != null ? (existingEntries[d.entryOrdinal] ?? null) : null;
          next = writePromptField(next, {
            expectedSource: next, section: d.section, kind: 'existing', shot: null,
            entry, value: {text: proposed},
          }, {tags});
          if (d.draftKey) committedDraftKeys.add(d.draftKey);
          if (d.rowKey) committedDraftKeys.add(d.rowKey);
        }
      }
    } catch (error) {
      return {ok: false, error: error?.message || String(error)};
    }

    if (next === source) return {ok: true};
    editor.flushTyping?.();
    if (pinAdvanced) this.advancedPins.set(video.id, true);
    if (editor.applyPrompt(source, next, {structural: true}) === false) {
      return {ok: false, error: 'This prompt is read-only or changed.'};
    }
    this.source = next;
    if (committedDraftKeys.size) {
      this.newRows = this.newRows.filter((r) => !committedDraftKeys.has(r.key));
      for (const k of committedDraftKeys) this.drafts.delete(k);
    }
    this.message = '';
    this.render();
    return {ok: true};
  }
  shotCards(parent,entries) {
    const editor=this.editor,timing=shotTiming(editor.state,editor.selected,editor.host.context(),editor.pickedLayer?.()?.id??null);
    const allFields=[];
    if(timing.carry)parent.append(el('p','h3ct-hint',`Times are in this clip’s playback. H3’s prompt also includes ${(timing.carry/24).toFixed(3)} s of replay.`));
    if(editor.video().dialogue!=='manual') {
      parent.append(el('p','h3ct-hint','Dialogue comes from recording cues. Choose Typed in the prompt to add or edit manual dialogue.'));
      parent.append(button('Use typed dialogue',()=>{if(!this.canLeave()||editor.readOnly?.length)return;editor.host.undoStep?.();editor.video().dialogue='manual';editor.commit();editor.host.undoStep?.();this.render();}));
    }
    for(const entry of entries.filter(e=>e.shot===null))this.row(parent,this.section,entry,entries.indexOf(entry),this.section+':'+entries.indexOf(entry));
    for(const shot of timing.shots) {
      const row=el('section','h3pf-row');row.setAttribute('aria-label',`Shot ${shot.number}`);
      const head=el('div','h3pf-row-head');head.append(el('strong',null,`Shot ${shot.number}`));row.append(head);parent.append(row);
      const shotFields=[];
      if(shot.number!==1) {
        const key='shot-start:'+shot.number,draft=this.drafts.get(key);
        const input=this.field(row,`Shot ${shot.number} start (seconds)`,draft?.text??shot.seconds??'',text=>{
          this.drafts.set(key,{text,source:this.source});this.draftMessage('Start not applied yet. Leave the field or press Apply start to apply it.');
        });
        input.type='number';input.min='0';input.max=String(timing.duration);input.step='0.001';input.disabled=shot.seconds!==null&&shot.seconds<0;
        const apply=()=>this.applyShot({kind:'set-start',shot:shot.number,seconds:input.value.trim()===''?NaN:Number(input.value)},key);
        input.addEventListener('change',apply);input.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();apply();}});
        row.append(button('Apply start',apply));
        if(shot.problem)row.append(el('p','h3ct-hint',shot.problem));
        this.field(row,`Shot ${shot.number} change`,shot.cut===null?'custom':shot.cut?'cut':'continue',value=>{
          if(value!=='custom')this.applyShot({kind:'set-cut',shot:shot.number,cut:value==='cut'},'shot-change:'+shot.number);
        },{options:[['cut','Cut'],['continue','Continue without a cut'],['custom','Existing wording']]});
      }
      const index=entries.findIndex(e=>e.kind==='narrative'&&e.shot===shot.number);
      if(index>=0) {
        const entry=entries[index],body=entry.value.text.replace(/^At \d+:[0-5]\d\.\d{3},\s*/i,'');
        const label=`Shot ${shot.number} description`;
        const fieldId=`${editor.video().id}:${this.section}:shot-${shot.number}:shot_description`;
        const inp=this.field(row,label,body,text=>this.edit(this.section,index,this.section+':'+index,'narrative',{text}),{area:true,
          assist:{id:fieldId,fieldKey:'shot_description',label,
            shotNumber:shot.number,itemIndex:null,itemLabel:'',suggestions:null,
            onAccept:text=>this.edit(this.section,index,this.section+':'+index,'narrative',{text},null,{structural:true})}});
        shotFields.push({id:fieldId,fieldKey:'shot_description',label,shotNumber:shot.number,itemIndex:null,itemLabel:'',clearable:false,
          suggestions:null,getValue:()=>inp.value,kind:'narrative',section:this.section});
      }
      this.shotDetails(row,shot.number,entries,shotFields);
      if(shotFields.length) {
        const blockId=`${editor.video().id}:block:shots:shot-${shot.number}`;
        this.assist.attachBlock(row,head,{id:blockId,blockKey:'shots',scope:'shot',shotNumber:shot.number,label:`Shot ${shot.number} block`,
          fields:shotFields,onAccept:(proposals)=>this.applyBlockFields(shotFields,proposals)});
        allFields.push(...shotFields);
      }
      row.append(button(`Delete Shot ${shot.number}`,()=>this.applyShot({kind:'remove',shot:shot.number},'shot-remove:'+shot.number)));
    }
    if(timing.shots.length>=2&&allFields.length) {
      this._attachTabBlock(parent,{blockKey:'shots',label:'All shots — Shots',fields:allFields});
    }
    if(this.newShot) {
      const key='shot:new',draft=this.drafts.get(key)??{text:''};
      const input=this.field(parent,'New shot start (seconds)',draft.text??'',text=>{this.drafts.set(key,{...draft,text});this.draftMessage('Enter a start after the previous shot, then apply it.');});
      input.type='number';input.step='0.001';input.min='0';input.max=String(timing.duration);
      const apply=()=>this.applyShot({kind:'append',seconds:input.value.trim()===''?NaN:Number(input.value),text:''},key);
      input.addEventListener('change',apply);parent.append(button('Apply new shot',apply));
    }
    parent.append(button('Add shot',()=>{
      if(!this.canLeave())return;
      if(!timing.shots.length)return this.applyShot({kind:'append',seconds:0,text:''});
      this.newShot=true;this.drafts.set('shot:new',{text:''});this.render();
    }));
  }
  _shotCameraCues(section,shot) {
    const parsed=readPromptFields(this.editor.video()?.prompt??'',{tags:this.tags()});
    const secKey=parsed.sections.find(s=>s.key===section)?.key
      ??parsed.sections.find(s=>s.key==='detailed_description'||s.key==='integrated_multimodal_description')?.key
      ??section;
    const cues={};
    for(const entry of parsed.sections.filter(s=>s.key===secKey).flatMap(s=>s.entries)) {
      if(entry.shot===shot&&entry.kind==='cue'&&DETAIL_TABS.find(t=>t.key==='detail_camera')?.fields.includes(entry.value.key)) {
        cues[entry.value.key]=entry.value.text;
      }
    }
    return cues;
  }
  applyCameraPatch(section,shot,patch,{pinAdvanced=true,ctx=null}={}) {
    const video=this.editor.video?.();
    if(!video||this.editor.readOnly?.length)return {ok:false,error:'This prompt is read-only or changed.'};
    if(ctx&&(video.id!==ctx.videoId||video.prompt!==ctx.openedSource)) {
      return {ok:false,error:'The prompt changed. Close and reopen the camera picker before applying.'};
    }
    const parsed=readPromptFields(video.prompt,{tags:this.tags()});
    const secKey=parsed.sections.find(s=>s.key===section)?.key
      ??parsed.sections.find(s=>s.key==='detailed_description'||s.key==='integrated_multimodal_description')?.key
      ??section;
    const shotExisting=parsed.sections.filter(s=>s.key===secKey).flatMap(s=>s.entries)
      .filter(e=>e.shot===shot&&e.kind==='existing').map(e=>e.value.text);
    const duplicates=[];
    for(const cueKey of Object.keys(patch)) {
      const field=SHOT_FIELDS.find(f=>f.key===cueKey);
      if(field&&shotExisting.some(text=>text.startsWith(field.prefix+':')))duplicates.push(field.prefix);
    }
    if(duplicates.length) {
      return {ok:false,error:`${duplicates.join(', ')} is written more than once in Shot ${shot}; edit it as Existing text on the Shots tab first.`};
    }
    const current=this._shotCameraCues(section,shot);
    const descriptors=[],proposals=new Map();
    for(const [cueKey,value] of Object.entries(patch)) {
      const id=`camera-picker:${shot}:${cueKey}`;
      descriptors.push({id,fieldKey:cueKey,kind:'cue',section,shotNumber:shot,cueKey,cueIndex:null,getValue:()=>current[cueKey]??''});
      proposals.set(id,value);
    }
    return this.applyBlockFields(descriptors,proposals,{pinAdvanced});
  }
  openCameraPicker(section,shot,initialMode='framing') {
    const video=this.editor.video?.();
    if(!video||this.editor.readOnly?.length)return;
    if(!this.canLeave())return;
    const currentCues=this._shotCameraCues(section,shot);
    this.cameraPicker??=new CameraPickerModal({
      onApply:patch=>this.applyCameraPatch(this._pickerCtx?.section,this._pickerCtx?.shot,patch,{pinAdvanced:true,ctx:this._pickerCtx}),
      onClear:()=>{
        const clearPatch=Object.fromEntries(CAMERA_CUE_KEYS.map(k=>[k,'']));
        return this.applyCameraPatch(this._pickerCtx?.section,this._pickerCtx?.shot,clearPatch,{pinAdvanced:false,ctx:this._pickerCtx});
      },
      onClose:()=>{this._pickerCtx=null;},
    });
    this._pickerCtx={section,shot,videoId:video.id,openedSource:video.prompt};
    this.cameraPicker.open({shotNumber:shot,initialMode,currentCues,readOnly:Boolean(this.editor.readOnly?.length)});
  }
  _iconAction(iconName,label,action,disabled=false) {
    const b=iconButton(iconName,label,action);
    b.classList.add('h3pf-icon-btn');
    b.disabled=Boolean(disabled);
    return b;
  }
  _definedSubjects() {
    const defs=(readPromptFields(this.source,{tags:this.tags()}).sections.find(s=>s.key==='subject_definitions')?.entries??[])
      .filter(e=>e.kind==='definition'&&String(e.value.target??'').startsWith('<Subject '));
    const cast=this.editor.box?.()?.cast??{};
    const entities=Array.isArray(this.editor.state?.bible?.entities)?this.editor.state.bible.entities:[];
    const out=[],seen=new Set();
    for(const entry of defs) {
      const target=entry.value.target;
      if(!target||seen.has(target))continue;
      seen.add(target);
      const entityId=cast[target];
      const name=entityId?entities.find(e=>e.id===entityId)?.name??'':'';
      out.push({target,name,description:String(entry.value.description??'').trim()});
    }
    return out;
  }
  _attachAutocomplete(inp,inputWrap,{getState,onPick,allowAppend=false}) {
    if(!inputWrap)return;
    inp.removeAttribute('list');
    inp.setAttribute('role','combobox');
    inp.setAttribute('aria-autocomplete','list');
    inp.setAttribute('aria-expanded','false');
    inp.setAttribute('autocomplete','off');
    const menu=el('div','h3pf-ac-menu');
    menu.setAttribute('role','listbox');
    menu.hidden=true;
    inputWrap.append(menu);

    let visibleOpts=[];
    let activeIdx=-1;
    let isOpen=false;

    const close=()=>{
      isOpen=false;
      activeIdx=-1;
      menu.hidden=true;
      inp.setAttribute('aria-expanded','false');
    };
    const highlight=(idx)=>{
      activeIdx=idx;
      const nodes=[...menu.children].filter(n=>n.getAttribute?.('role')==='option');
      nodes.forEach((n,i)=>n.setAttribute('aria-selected',String(i===activeIdx)));
    };
    const pick=(opt)=>{
      if(!opt)return;
      const raw=String(inp.value??'');
      const next=allowAppend&&/\s$/.test(raw)&&opt.target?raw+opt.value:opt.value;
      close();
      this._suppressAcFocusKey=inp.dataset?.key??null;
      inp.value=next;
      onPick(next);
    };
    const renderMenu=()=>{
      if(this.editor.readOnly?.length){close();return;}
      const {options=[],note=''}=getState();
      const raw=String(inp.value??'');
      const trimmed=raw.trim();
      const exactMatch=options.some(o=>o.value.toLowerCase()===trimmed.toLowerCase());
      const query=(allowAppend&&/\s$/.test(raw))||exactMatch?'':trimmed.toLowerCase();
      visibleOpts=query
        ?options.filter(o=>o.value.toLowerCase().includes(query)||o.label.toLowerCase().includes(query)||(o.hint??'').toLowerCase().includes(query))
        :options;
      if(!visibleOpts.length&&!note){close();return;}
      const nodes=[];
      if(note)nodes.push(el('div','h3pf-ac-note',note));
      let lastGroup=null;
      visibleOpts.forEach((opt,i)=>{
        if(opt.group&&opt.group!==lastGroup){lastGroup=opt.group;nodes.push(el('div','h3pf-ac-group',opt.group));}
        const row=el('div','h3pf-ac-opt');
        row.setAttribute('role','option');
        row.dataset.value=opt.value;
        row.setAttribute('aria-selected',String(i===activeIdx));
        row.append(el('span','h3pf-ac-label',opt.label));
        if(opt.hint)row.append(el('span','h3pf-ac-hint',opt.hint));
        row.addEventListener('mouseenter',()=>highlight(i));
        row.addEventListener('mousedown',(event)=>{event.preventDefault?.();event.stopPropagation?.();pick(opt);});
        nodes.push(row);
      });
      menu.replaceChildren(...nodes);
      isOpen=true;
      menu.hidden=false;
      inp.setAttribute('aria-expanded','true');
    };

    inp.addEventListener('focus',()=>{
      if(this._suppressAcFocusKey&&this._suppressAcFocusKey===inp.dataset?.key){
        this._suppressAcFocusKey=null;
        return;
      }
      renderMenu();
    });
    inp.addEventListener('click',()=>{if(!isOpen)renderMenu();});
    inp.addEventListener('input',()=>{activeIdx=-1;renderMenu();});
    inp.addEventListener('blur',()=>close());
    inp.addEventListener('keydown',(event)=>{
      if(event.key==='ArrowDown'){
        event.preventDefault?.();event.stopPropagation?.();
        if(!isOpen)renderMenu();
        if(visibleOpts.length)highlight((activeIdx+1)%visibleOpts.length);
      } else if(event.key==='ArrowUp'){
        event.preventDefault?.();event.stopPropagation?.();
        if(!isOpen)renderMenu();
        if(visibleOpts.length)highlight((activeIdx-1+visibleOpts.length)%visibleOpts.length);
      } else if(event.key==='Enter'&&isOpen&&activeIdx>=0&&visibleOpts[activeIdx]){
        event.preventDefault?.();event.stopPropagation?.();
        pick(visibleOpts[activeIdx]);
      } else if(event.key==='Escape'&&isOpen){
        event.preventDefault?.();event.stopPropagation?.();
        close();
      }
    });
  }
  cueField(parent,section,shot,field,cues,texts,entries,{index=null,pinAdvanced=false,assistScope=section,collector=null}={}) {
    const id=this.editor.video().id;
    const prefix=field.prefix.includes(' N')?field.prefix.replace(' N',' '+index):field.repeatable&&index?`${field.prefix} ${index}`:field.prefix;
    if(texts.some(text=>text.startsWith(prefix+':'))){parent.append(el('p','h3ct-hint',`${prefix} is written more than once in Shot ${shot}; edit it as Existing text on the Shots tab.`));return;}
    const entry=cues.find(e=>e.value.key===field.key&&(e.value.index??null)===index),at=entry?entries.indexOf(entry):null;
    const key=entry?section+':'+at:`${id}:${shot}:${field.key}:${index??0}`,value=entry?.value??{key:field.key,index,text:''};
    const label=`Shot ${shot} ${prefix}`,sug=field.suggestions.length?field.suggestions:null;
    const fieldId=`${id}:${assistScope}:shot-${shot}:${index??0}:${field.key}`;
    let actions=null;
    if(field.key==='composition'||field.key==='camera_movement') {
      const mode=field.key==='composition'?'framing':'movement';
      actions=[this._iconAction(
        mode==='framing'?'camera':'motion',
        mode==='framing'?`Browse framing for Shot ${shot}`:`Browse camera movement for Shot ${shot}`,
        ()=>this.openCameraPicker(section,shot,mode),
        Boolean(this.editor.readOnly?.length),
      )];
    }
    const isAutocomplete=field.key==='camera_speed'||field.key==='camera_amplitude'||field.key==='camera_subject';
    const commitCue=(text,{structural=false}={})=>{
      if(pinAdvanced)this.advancedPins.set(id,true);
      this.edit(section,at,key,'cue',{...value,text},shot,{structural});
    };
    const inp=this.field(parent,label,this.drafts.get(key)?.value?.text??value.text,text=>commitCue(text),{
      area:!sug&&field.key!=='camera_subject',
      suggestions:isAutocomplete?null:sug,
      actions,
      assist:{id:fieldId,fieldKey:field.key,label,
        shotNumber:shot,itemIndex:index,itemLabel:'',suggestions:sug,
        onAccept:text=>commitCue(text,{structural:true})},
    });
    const inputWrap=inp.parentNode;
    if(field.key==='camera_speed'&&sug?.length) {
      const hints={Slow:'Unrushed, gradual camera motion',Normal:'Natural steady pace',Fast:'Brisk, urgent movement'};
      this._attachAutocomplete(inp,inputWrap,{
        getState:()=>({options:sug.map(opt=>({value:opt,label:opt,hint:hints[opt]??''}))}),
        onPick:text=>commitCue(text,{structural:true}),
      });
    } else if(field.key==='camera_amplitude'&&sug?.length) {
      const hints={Small:'Subtle shift or tight travel',Normal:'Standard travel distance',Large:'Wide sweeping camera traverse'};
      this._attachAutocomplete(inp,inputWrap,{
        getState:()=>({options:sug.map(opt=>({value:opt,label:opt,hint:hints[opt]??''}))}),
        onPick:text=>commitCue(text,{structural:true}),
      });
    } else if(field.key==='camera_subject') {
      const getRec=()=>recommendCameraSubjects(this._shotCameraCues(section,shot),this._definedSubjects());
      const syncPlaceholder=()=>{
        const rec=getRec();
        if(rec.recommendedCount>=2)inp.placeholder=`Recommended: ${rec.recommendedCount} subjects for ${rec.label}…`;
        else if(rec.options.length)inp.placeholder='Pick <Subject N> or describe prop / reveal…';
      };
      syncPlaceholder();
      this._attachAutocomplete(inp,inputWrap,{
        allowAppend:true,
        getState:()=>{
          const rec=getRec();
          syncPlaceholder();
          const note=rec.needsMoreSubjects
            ?`${rec.hint}. Add another subject in Subjects & references or type a character/prop.`
            :(rec.recommendedCount>=2&&!rec.options.length?rec.hint:'');
          return {options:rec.options,note};
        },
        onPick:text=>commitCue(text,{structural:true}),
      });
    }
    if(collector)collector.push({id:fieldId,fieldKey:field.key,label,shotNumber:shot,itemIndex:index,itemLabel:'',clearable:true,
      suggestions:sug,getValue:()=>inp.value,kind:'cue',section,cueKey:field.key,cueIndex:index});
  }
  shotDetails(parent,shot,entries,collector=null) {
    const cues=entries.filter(e=>e.shot===shot&&e.kind==='cue');
    const texts=entries.filter(e=>e.shot===shot&&e.kind==='existing').map(e=>e.value.text);
    this.cueField(parent,this.section,shot,SHOT_FIELDS.find(f=>f.key==='style'),cues,texts,entries,{collector});
    const camMap=Object.fromEntries(cues.filter(e=>DETAIL_TABS.find(t=>t.key==='detail_camera')?.fields.includes(e.value.key)).map(e=>[e.value.key,e.value.text]));
    const summary=summarizeShotCamera(camMap);
    const camBar=el('div','h3pf-cam-bar');
    const camTop=el('div','h3pf-cam-top');
    camTop.append(
      el('span','h3pf-cam-label',`Shot ${shot} Camera`),
      this._iconAction('camera',`Pick camera for Shot ${shot}`,()=>this.openCameraPicker(this.section,shot,'framing'),Boolean(this.editor.readOnly?.length)),
    );
    const pills=el('div','h3pf-cam-pills');
    if(summary.framing)pills.append(el('span','h3pf-cam-pill',`Framing: ${summary.framing}`));
    if(summary.movement)pills.append(el('span','h3pf-cam-pill',`Move: ${summary.movement}`));
    if(!summary.framing&&!summary.movement)pills.append(el('span','h3pf-cam-pill muted',summary.count?`${summary.count} camera cue${summary.count===1?'':'s'} set`:'No camera cues set'));
    camBar.append(camTop,pills);
    parent.append(camBar);
    for(const entry of entries.filter(e=>e.shot===shot&&e.kind==='existing'))this.row(parent,this.section,entry,entries.indexOf(entry),this.section+':'+entries.indexOf(entry));
    const dialogues=entries.filter(e=>e.shot===shot&&e.kind==='dialogue');
    dialogues.forEach((entry,i)=>this.dialogueRow(parent,shot,entry,entries.indexOf(entry),this.section+':'+entries.indexOf(entry),i+1,{collector,entryOrdinal:i}));
    this.newRows.filter(r=>r.kind==='dialogue'&&r.shot===shot).forEach((entry,i)=>this.dialogueRow(parent,shot,entry,null,entry.key,dialogues.length+i+1,{collector,entryOrdinal:null}));
    if(this.editor.video().dialogue==='manual')parent.append(button('Add dialogue',()=>{
      this.newRows.push({section:this.section,kind:'dialogue',shot,key:'dialogue:new:'+ ++ids,
        value:{speakers:[],identity:'',language:'',text:'',index:null}});this.render();
    }));
  }
  sceneSoundRows(parent,section,entries,collector=null) {
    const editor=this.editor;
    const rawShots=shotTiming(editor.state,editor.selected,editor.host.context(),editor.pickedLayer?.()?.id??null).shots;
    const shots=rawShots.length?rawShots:[{number:1}];
    const field=SHOT_FIELDS.find(f=>f.key==='scene_sound');
    for(const {number:shot} of shots) {
      const row=el('section','h3pf-row');row.setAttribute('aria-label',`Scene sound in Shot ${shot}`);row.append(el('strong',null,`Shot ${shot}`));parent.append(row);
      const cues=entries.filter(e=>e.shot===shot&&e.kind==='cue'),texts=entries.filter(e=>e.shot===shot&&e.kind==='existing').map(e=>e.value.text);
      this.cueField(row,section,shot,field,cues,texts,entries,{assistScope:'overall_soundscape',collector});
    }
  }
  // An Advanced category tab: every shot with each of the category's fields, filled or empty; an empty field adds no text.
  // When no shot exists yet, Shot 1 is still shown ready to fill and scaffolds [Shot 1] on first edit.
  detailTab(parent,tab,section,entries) {
    const editor=this.editor,id=editor.video().id;
    const rawShots=shotTiming(editor.state,editor.selected,editor.host.context(),editor.pickedLayer?.()?.id??null).shots;
    const shots=rawShots.length?rawShots:[{number:1}];
    const fields=tab.fields.map(key=>SHOT_FIELDS.find(f=>f.key===key)),numbered=fields.some(f=>f.prefix.includes(' N'));
    const allFields=[];
    for(const {number:shot} of shots) {
      const row=el('section','h3pf-row');row.setAttribute('aria-label',`${tab.title} in Shot ${shot}`);
      const head=el('div','h3pf-row-head');head.append(el('strong',null,`Shot ${shot}`));
      if(tab.key==='detail_camera') {
        head.append(this._iconAction('camera',`Visual picker for Shot ${shot}`,()=>this.openCameraPicker(section,shot,'framing'),Boolean(this.editor.readOnly?.length)));
      }
      row.append(head);parent.append(row);
      const shotFields=[];
      const cues=entries.filter(e=>e.shot===shot&&e.kind==='cue'),texts=entries.filter(e=>e.shot===shot&&e.kind==='existing').map(e=>e.value.text);
      const slot=`${id}:${shot}`,count=numbered?Math.max(1,this.effectSlots.get(slot)??0,...cues.filter(e=>tab.fields.includes(e.value.key)).map(e=>e.value.index??1)):1;
      for(let index=1;index<=count;index++)for(const field of fields) {
        if(field.repeatable&&!field.prefix.includes(' N')) {
          const matched=cues.filter(e=>e.value.key===field.key),actionKey=`${slot}:${field.key}`;
          const extra=this.actionSlots.get(actionKey)??0,nums=matched.map(e=>e.value.index).filter(n=>n!=null);
          const hasSingleton=matched.some(e=>e.value.index===null),max=Math.max(extra,...nums);
          const indices=nums.length||extra>1?(hasSingleton?[null,...Array.from({length:Math.max(max,nums.includes(1)?1:2)},(_,i)=>i+1).filter(n=>n>1||nums.includes(1))]:Array.from({length:Math.max(max,1)},(_,i)=>i+1)):[null];
          for(const n of indices)this.cueField(row,section,shot,field,cues,texts,entries,{index:n,pinAdvanced:true,assistScope:tab.key,collector:shotFields});
          const seenDup=new Set();
          if(!indices.includes(null)&&texts.some(text=>text.startsWith(field.prefix+':'))){
            seenDup.add(field.prefix);
            row.append(el('p','h3ct-hint',`${field.prefix} is written more than once in Shot ${shot}; edit it as Existing text on the Shots tab.`));
          }
          for(const text of texts) {
            const m=new RegExp(`^(${field.prefix} \\d+):`).exec(text);
            if(m&&!indices.includes(Number(m[1].slice(field.prefix.length+1)))&&!seenDup.has(m[1])) {
              seenDup.add(m[1]);
              row.append(el('p','h3ct-hint',`${m[1]} is written more than once in Shot ${shot}; edit it as Existing text on the Shots tab.`));
            }
          }
          row.append(button(`Add Shot ${shot} ${field.prefix.toLowerCase()}`,()=>{this.actionSlots.set(actionKey,Math.max(1,max)+1);this.render();}));
          continue;
        }
        this.cueField(row,section,shot,field,cues,texts,entries,{index:field.prefix.includes(' N')?index:null,pinAdvanced:true,assistScope:tab.key,collector:shotFields});
      }
      if(numbered)row.append(button(`Add Shot ${shot} effect`,()=>{this.effectSlots.set(slot,count+1);this.render();}));
      if(shotFields.length) {
        const blockId=`${id}:block:${tab.key}:shot-${shot}`;
        this.assist.attachBlock(row,head,{id:blockId,blockKey:tab.key,scope:'shot',shotNumber:shot,label:`Shot ${shot} ${tab.title} block`,
          fields:shotFields,onAccept:(proposals)=>this.applyBlockFields(shotFields,proposals,{pinAdvanced:true})});
        allFields.push(...shotFields);
      }
    }
    if(shots.length>=2&&allFields.length) {
      this._attachTabBlock(parent,{blockKey:tab.key,label:`All shots — ${tab.title}`,fields:allFields,pinAdvanced:true});
    }
  }
  dialogueRow(parent,shot,entry,index,key,ordinal,{collector=null,entryOrdinal=null}={}) {
    const value=this.drafts.get(key)?.value??entry.value,title=`Shot ${shot} dialogue ${value.index??ordinal}`;
    const manual=this.editor.video().dialogue==='manual',videoId=this.editor.video().id;
    const row=el('fieldset','h3pf-row');row.disabled=!manual;row.append(el('legend',null,title));parent.append(row);
    const edit=patch=>this.edit(this.section,index,key,'dialogue',patch);
    const dialogueMeta=()=>{const cur=this.drafts.get(key)?.value??entry.value;return {speakers:cur.speakers??[],identity:cur.identity??'',language:cur.language??'',voiceover:Boolean(cur.voiceover),singing:Boolean(cur.singing)};};
    const deliverySug=['Quietly','Whispering','Shouting','Breathless','Measured'];
    const ids=[...new Set([...this.source.replace(/<d>[\s\S]*?(?:<\/d>|$)/g,'').matchAll(/\((S\d+(?:,S\d+)*)\)/g)].flatMap(m=>m[1].split(',')))];
    const next='S'+(Math.max(0,...ids.map(s=>Number(s.slice(1))))+1);
    this.field(row,title+' speaker IDs',value.speakers.join(', '),text=>edit({speakers:text.split(/[,\s]+/).filter(Boolean)}),{suggestions:[...ids,next]});
    const subjects=(readPromptFields(this.source).sections.find(s=>s.key==='subject_definitions')?.entries??[]).filter(e=>e.kind==='definition').map(e=>e.value.target);
    this.field(row,title+' speaker',value.identity,identity=>edit({identity}),{suggestions:subjects});
    this.field(row,title+' language',value.language,language=>edit({language}),{suggestions:['English','Spanish','Portuguese','French','Dutch','German','Japanese','Chinese','Korean']});
    const wordsId=`${videoId}:${this.section}:${key}:dialogue_words`;
    const wordsInp=this.field(row,title+' words',value.text,text=>edit({text}),{area:true,
      assist:manual?{id:wordsId,fieldKey:'dialogue_words',label:title+' words',
        shotNumber:shot,itemIndex:value.index??null,itemLabel:'',dialogueMeta,suggestions:null,
        onAccept:text=>this.edit(this.section,index,key,'dialogue',{text},null,{structural:true})}:null});
    const deliveryId=`${videoId}:${this.section}:${key}:dialogue_delivery`;
    const deliveryInp=this.field(row,title+' delivery',value.delivery??'',delivery=>edit({delivery}),{suggestions:deliverySug,
      assist:manual?{id:deliveryId,fieldKey:'dialogue_delivery',label:title+' delivery',
        shotNumber:shot,itemIndex:value.index??null,itemLabel:'',dialogueMeta,suggestions:deliverySug,
        onAccept:delivery=>this.edit(this.section,index,key,'dialogue',{delivery},null,{structural:true})}:null});
    if(collector&&manual&&(index!=null||this._isCompleteNewRow('dialogue',value))) {
      const common={shotNumber:shot,itemIndex:value.index??null,itemLabel:'',dialogueMeta,kind:'dialogue',section:this.section,
        entryOrdinal,rowKey:key,draftKey:index==null?key:null,draftValue:index==null?value:null};
      collector.push({...common,id:wordsId,fieldKey:'dialogue_words',label:title+' words',clearable:false,suggestions:null,getValue:()=>wordsInp.value});
      collector.push({...common,id:deliveryId,fieldKey:'dialogue_delivery',label:title+' delivery',clearable:true,suggestions:deliverySug,getValue:()=>deliveryInp.value});
    }
    for(const [name,label] of [['voiceover','Off-screen voiceover'],['singing','Singing'],['fromPrevious','Continues from previous shot'],['toNext','Continues into next shot'],['cutoff','Cut off at the end']]) {
      const wrap=el('label','h3pf-actions'),input=el('input');input.type='checkbox';input.checked=!!value[name];input.setAttribute('aria-label',title+' '+label);
      input.addEventListener('change',()=>edit({[name]:input.checked,...(input.checked?{voiceover:{singing:false},singing:{voiceover:false},toNext:{cutoff:false},cutoff:{toNext:false}}[name]??{}:{})}));
      wrap.append(input,el('span',null,label));row.append(wrap);
    }
    row.append(button('Remove dialogue',()=>edit(null)));
  }
  row(parent,section,entry,index,key,{collector=null,entryOrdinal=null}={}) {
    const row=el('div','h3pf-row');parent.append(row);
    const kind=entry.kind,value=this.drafts.get(key)?.value??entry.value,videoId=this.editor.video().id;
    const edit=patch=>this.edit(section,index,key,kind,patch);
    if(kind==='definition') {
      if(index==null) {
        this.field(row,'Definition type',value.type??'subject',type=>{
          const target=type==='subject'?`<Subject ${Math.max(0,...[...`${this.source} ${this.editor.state.prompt??''}`.matchAll(/<Subject (\d+)>/g)].map(m=>Number(m[1])))+1}>`:'';
          this.drafts.set(key,{value:{...value,type,target}});this.render();
        },{options:[['subject','Subject'],['image','Picture'],['video','Video'],['audio','Audio']]});
        if(value.type&&value.type!=='subject')this.field(row,'Definition target',value.target,target=>edit({target}),{
          options:(this.editor.referenceOptions?.()??[]).filter(r=>r.name.startsWith(value.type)).map(r=>['@'+r.name,r.title||r.name])});
      }
      row.append(el('strong',null,value.target));
      const descLabel=`${value.target} description`;
      const defIcon=(iconName,label,action)=>{const b=iconButton(iconName,label,action);b.classList.add('h3pf-icon-btn');return b;};
      const defActions=[
        defIcon('addSource','Add source',()=>{this.drafts.set(key,{value:{...value,sources:[...(value.sources??[]),{slot:'',role:''}]}});this.render();}),
        ...(this.editor.box()?.cast?.[value.target]?[defIcon('unlink','Unlink from Cast',async()=>{
          await this.editor.cast.change({action:'apply',bible:this.editor.state.bible,links:{[this.editor.box().id]:{[value.target]:null}}});
        })]:[]),
        defIcon('trash','Remove entry',()=>edit(null)),
      ];
      const fieldId=`${videoId}:${section}:${key}:subject_description`;
      const itemLabel=()=>(this.drafts.get(key)?.value??entry.value).target||'';
      const descInp=this.field(row,descLabel,value.description,description=>edit({description}),{area:true,actions:defActions,
        assist:{id:fieldId,fieldKey:'subject_description',label:descLabel,
          shotNumber:null,itemIndex:null,itemLabel,suggestions:null,
          onAccept:description=>this.edit(section,index,key,kind,{description},null,{structural:true})}});
      if(collector&&(index!=null||this._isCompleteNewRow('definition',value))) {
        collector.push({id:fieldId,fieldKey:'subject_description',label:descLabel,shotNumber:null,itemIndex:null,itemLabel,clearable:false,
          suggestions:null,getValue:()=>descInp.value,kind:'definition',section,entryOrdinal,rowKey:key,draftKey:index==null?key:null,draftValue:index==null?value:null});
      }
      for(const [at,source] of (value.sources??[]).entries()) {
        const update=patch=>this.edit(section,index,key,kind,current=>({sources:current.sources.map((s,i)=>i===at?{...s,...patch}:s)}));
        this.field(row,`${value.target} source ${at+1}`,source.slot,slot=>update({slot}),{options:(this.editor.referenceOptions?.()??[]).map(r=>[r.name,r.title||r.name])});
        this.field(row,`${value.target} source ${at+1} role`,source.role,role=>update({role}),{suggestions:['appearance','environment','clothing','style','object','pose']});
      }
    } else if(kind==='retention') {
      const targets=[...new Set([...(readPromptFields(this.source).sections.find(s=>s.key==='subject_definitions')?.entries??[]).filter(e=>e.kind==='definition').map(e=>e.value.target),
        ...(this.editor.referenceOptions?.()??[]).map(r=>'@'+r.name),value.target].filter(Boolean))];
      this.field(row,'Reference',value.target,target=>edit({target}),{options:targets});
      const numbers=promptShots(this.source).shots.map(s=>Number(/\d+/.exec(s.label)[0]));
      this.field(row,'Appears in shots',value.shots,shots=>edit({shots}),{options:numbers.map(n=>[n,`Shot ${n}`]),multiple:true});
      this.field(row,'Reference role or scope',value.scope,scope=>edit({scope}),{suggestions:['first frame','keyframe','last frame','composition','storyboard','cut and pacing structure']});
      const markers=/^@(?:audio|video_audio)/.test(value.target)?RETENTION_AUDIO:RETENTION_VISUAL;
      const custom=this.customRelationships.has(key)||!!value.relationship&&!markers.includes(value.relationship);
      this.field(row,'Relationship',custom?'__custom':value.relationship,relationship=>{
        if(relationship==='__custom'){this.customRelationships.add(key);this.render();return;}
        this.customRelationships.delete(key);edit({relationship});if(custom)this.render();
      },{options:[...markers.map(m=>[m,m[0].toUpperCase()+m.slice(1).replaceAll('_',' ')]),['__custom','Custom…']]});
      if(custom) {
        this.field(row,'Custom relationship',markers.includes(value.relationship)?'':value.relationship,relationship=>edit({relationship}));
        row.append(el('small','h3ct-hint','Outside the expected H3 vocabulary; written as typed.'));
      }
      const fieldId=`${videoId}:${section}:${key}:retention_details`;
      const itemLabel=()=>(this.drafts.get(key)?.value??entry.value).target||'';
      const detailLabel=value.target?`${value.target} retention details`:'Retention details';
      const detailInp=this.field(row,'Retention details',value.detail,detail=>edit({detail}),{area:true,
        assist:{id:fieldId,fieldKey:'retention_details',label:'Retention details',
          shotNumber:null,itemIndex:null,itemLabel,suggestions:null,
          onAccept:detail=>this.edit(section,index,key,kind,{detail},null,{structural:true})}});
      if(collector&&(index!=null||this._isCompleteNewRow('retention',value))) {
        collector.push({id:fieldId,fieldKey:'retention_details',label:detailLabel,shotNumber:null,itemIndex:null,itemLabel,clearable:true,
          suggestions:null,getValue:()=>detailInp.value,kind:'retention',section,entryOrdinal,rowKey:key,draftKey:index==null?key:null,draftValue:index==null?value:null});
      }
    } else if(kind==='summary') {
      this.field(row,'Task types',value.taskTypes??[],chosen=>this.edit(section,index,key,kind,current=>({taskTypes:[...chosen,...current.taskTypes.filter(t=>!SUMMARY_TASKS.includes(t))]})),{options:SUMMARY_TASKS,multiple:true});
      const custom=(value.taskTypes??[]).filter(t=>!SUMMARY_TASKS.includes(t));
      this.field(row,'Custom task types',custom.join(' + '),text=>this.edit(section,index,key,kind,current=>({taskTypes:[...current.taskTypes.filter(t=>SUMMARY_TASKS.includes(t)),...text.split(/\s*\+\s*/).filter(Boolean)]})));
      this.field(row,'Summary',value.text,text=>edit({text}),{area:true,
        assist:{id:`${videoId}:${section}:${key}:summary`,fieldKey:'summary',label:'Summary',
          shotNumber:null,itemIndex:null,itemLabel:'',suggestions:null,
          onAccept:text=>this.edit(section,index,key,kind,{text},null,{structural:true})}});
    } else {
      const label=entry.shot?`Shot ${entry.shot} Existing text`:section==='overall_soundscape'?'Soundscape':section==='non_diegetic_music'?'Background music':'Existing text';
      const eligible=!entry.shot&&(section==='overall_soundscape'||section==='non_diegetic_music');
      const fieldId=`${videoId}:${section}:${key}:${section}`;
      const inp=this.field(row,label,value.text,text=>edit({text}),{area:true,
        assist:eligible?{id:fieldId,fieldKey:section,label,
          shotNumber:null,itemIndex:null,itemLabel:'',suggestions:null,
          onAccept:text=>this.edit(section,index,key,kind,{text},null,{structural:true})}:null});
      if(collector&&!entry.shot&&section==='overall_soundscape') {
        collector.push({id:fieldId,fieldKey:'overall_soundscape',label,shotNumber:null,itemIndex:null,itemLabel:'',clearable:true,
          suggestions:null,getValue:()=>inp.value,kind:'existing',section,entryOrdinal,rowKey:key,draftKey:index==null?key:null,draftValue:index==null?value:null});
      }
    }
    if(kind!=='narrative'&&kind!=='definition')row.append(button('Remove entry',()=>edit(null)));
  }
  render() {
    this.destroy();const video=this.editor.video?.();if(!video){this.cameraPicker?.close?.();this.assist.reset();return;}
    if(this.cameraPicker?.isOpen?.()&&(video.id!==this._pickerCtx?.videoId||this.editor.readOnly?.length)){this.cameraPicker.close();}
    if(!this._aiStatusRequested&&this.editor.host?.refreshTextAiStatus&&!this.editor.host?.aiSettingsChecked?.()){
      this._aiStatusRequested=true;this.editor.host.refreshTextAiStatus();
    }
    this.assist.beginRender(video.id);
    const active=document.activeElement,key=this.root.contains(active)?active.dataset?.key:null;
    const selection=key&&typeof active.selectionStart==='number'?[active.selectionStart,active.selectionEnd]:null;
    const savedScroll=[];
    for(let p=this.root.parentNode;p;p=p.parentNode)if((p.scrollTop||0)>0)savedScroll.push([p,p.scrollTop]);
    this.source=video.prompt;this.root.disabled=!!this.editor.readOnly?.length;this.controls.clear();this.root.replaceChildren();
    const parsed=readPromptFields(this.source,{tags:this.tags()});
    const cues=parsed.sections.flatMap(s=>s.entries.map(entry=>({section:s.key,entry})))
      .filter(({entry})=>entry.kind==='cue'&&SHOT_FIELDS.find(f=>f.key===entry.value.key)?.advanced&&entry.value.text.trim());
    const pin=this.advancedPins.get(video.id);
    this.advanced=this.editor.readOnly?.length&&pin!==undefined?pin:cues.length>0||pin===true;
    const visual=parsed.sections.some(s=>s.key==='detailed_description')
      ||(parsed.sections.some(s=>['subject_definitions','summary','retention_analysis'].includes(s.key))
        &&!parsed.sections.some(s=>s.key==='integrated_multimodal_description'))
      ?'detailed_description':'integrated_multimodal_description';
    const shotEntries=parsed.sections.filter(s=>s.key===visual).flatMap(s=>s.entries);
    const keys=['subject_definitions','summary','retention_analysis',visual,...this.advanced?DETAIL_TABS.map(t=>t.key):[],'overall_soundscape','non_diegetic_music'];
    if(parsed.sections.some(s=>s.key==='existing'||s.key==='alignment'))keys.push('existing');
    this.section??=parsed.sections[0]?.key??visual;if(this.section==='alignment')this.section='existing';
    if(!keys.includes(this.section))this.section=visual;
    const hasSceneSound=shotEntries.some(e=>e.kind==='cue'&&e.value.key==='scene_sound'&&e.value.text.trim());
    const tabsWrap=el('div','h3pf-tabs-wrap');
    const tabs=el('div','h3pf-tabs h3ct-section-tabs');tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label','Prompt sections');
    const scrollTabs=(dir)=>{
      const step=Math.max(120,Math.round((tabs.clientWidth||240)*0.7));
      if(typeof tabs.scrollBy==='function')tabs.scrollBy({left:dir*step,behavior:'smooth'});
      else tabs.scrollLeft=Math.max(0,(tabs.scrollLeft||0)+dir*step);
    };
    const prevTabs=iconButton('left','Scroll tabs left',()=>scrollTabs(-1));
    prevTabs.classList.add('h3pf-tabs-nav');prevTabs.tabIndex=-1;prevTabs.hidden=true;
    const nextTabs=iconButton('right','Scroll tabs right',()=>scrollTabs(1));
    nextTabs.classList.add('h3pf-tabs-nav');nextTabs.tabIndex=-1;nextTabs.hidden=true;
    let activeTabEl=null;
    for(const name of keys) {
      const tab=button('',()=>{if(!this.canLeave())return;this.section=name;this.render();});
      const detail=DETAIL_TABS.find(t=>t.key===name);
      decorateIcon(tab,detail?.icon??SECTION_ICONS[name]??'text',titleOf(name),{text:true});
      tab.classList.toggle('empty',detail?!shotEntries.some(e=>e.kind==='cue'&&detail.fields.includes(e.value.key)&&e.value.text.trim())
        :!(parsed.sections.filter(s=>s.key===name).some(s=>s.entries.some(e=>e.range.before.trim()))||name==='overall_soundscape'&&hasSceneSound));
      tab.setAttribute('role','tab');tab.setAttribute('aria-selected',String(name===this.section));tab.tabIndex=name===this.section?0:-1;
      if(name===this.section)activeTabEl=tab;
      tab.addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();
        const at=keys.indexOf(this.section),next=event.key==='Home'?0:event.key==='End'?keys.length-1:(at+(event.key==='ArrowRight'?1:-1)+keys.length)%keys.length;
        if(this.canLeave()){this.section=keys[next];this.render();}});tabs.append(tab);
    }
    const syncTabScroll=()=>{
      const maxScroll=Math.max(0,(tabs.scrollWidth||0)-(tabs.clientWidth||0));
      const left=tabs.scrollLeft||0;
      this._tabsScrollLeft=left;
      const hasLeft=left>2;
      const hasRight=maxScroll>2&&left<maxScroll-2;
      tabsWrap.classList.toggle('has-left',hasLeft);
      tabsWrap.classList.toggle('has-right',hasRight);
      prevTabs.hidden=!hasLeft;
      nextTabs.hidden=!hasRight;
    };
    tabs.addEventListener('scroll',syncTabScroll,{passive:true});
    tabs.addEventListener('wheel',(event)=>{
      if((tabs.scrollWidth||0)<=(tabs.clientWidth||0)+1)return;
      if(Math.abs(event.deltaY||0)>Math.abs(event.deltaX||0)) {
        event.preventDefault?.();
        tabs.scrollLeft=(tabs.scrollLeft||0)+(event.deltaY||0);
        syncTabScroll();
      }
    },{passive:false});
    tabsWrap.append(prevTabs,tabs,nextTabs);
    // In the fieldset's legend so a read-only Timeline, which disables the fieldset, can still browse sections and details.
    const legend=el('legend'),advanced=new SwitchSection('Advanced',{onToggle:on=>this.toggleAdvanced(on,cues)});
    advanced.body.hidden=true;advanced.head.dataset.key='Advanced';this.controls.set('Advanced',advanced.head);
    advanced.set(this.advanced,{state:!this.advanced&&cues.length?`${cues.length} hidden`:''});
    legend.append(advanced.root,tabsWrap);this.root.append(legend);
    const keepActiveTabVisible=()=>{
      if(!activeTabEl||!(tabs.clientWidth||0))return;
      const tabLeft=activeTabEl.offsetLeft||0;
      const tabRight=tabLeft+(activeTabEl.offsetWidth||0);
      const viewLeft=tabs.scrollLeft||0;
      const viewRight=viewLeft+tabs.clientWidth;
      if(tabLeft<viewLeft)tabs.scrollLeft=tabLeft;
      else if(tabRight>viewRight)tabs.scrollLeft=tabRight-tabs.clientWidth;
    };
    if(this._tabsScrollLeft)tabs.scrollLeft=this._tabsScrollLeft;
    syncTabScroll();
    if(typeof globalThis.requestAnimationFrame==='function') {
      globalThis.requestAnimationFrame(()=>{
        if(this._tabsScrollLeft)tabs.scrollLeft=this._tabsScrollLeft;
        keepActiveTabVisible();
        syncTabScroll();
      });
    }
    if(typeof globalThis.ResizeObserver==='function') {
      this._tabsResizeObserver=new globalThis.ResizeObserver(syncTabScroll);
      this._tabsResizeObserver.observe(tabs);
    }
    this.note=el('p','h3pf-error',this.message);this.note.setAttribute('role','status');this.root.append(this.note);
    this.discardButton=button('Discard draft',()=>this.discardDrafts());this.discardButton.hidden=!this.hasDrafts();this.root.append(this.discardButton);
    const panel=el('div');panel.setAttribute('role','tabpanel');panel.setAttribute('aria-label',titleOf(this.section));this.root.append(panel);
    let body=panel;
    const finish=()=>{
      this.assist.endRender();
      for(const [node,top] of savedScroll)node.scrollTop=top;
      const restored=this.controls.get(key);
      if(restored){restored.focus?.({preventScroll:true});if(selection)restored.setSelectionRange?.(...selection);}
      this._suppressAcFocusKey=null;
    };
    const detail=DETAIL_TABS.find(t=>t.key===this.section);
    if(detail) {
      this.detailTab(body,detail,visual,shotEntries);
      finish();return;
    }
    let includeSoundscape = true;
    if(['summary','overall_soundscape','non_diegetic_music'].includes(this.section)) {
      const selected=promptSections(this.source)?.find(s=>s.key===this.section);
      const stashKey=video.id+':'+this.section;
      const block=new SwitchSection('Include in prompt',{onToggle:on=>{
        const current=promptSections(video.prompt)?.find(s=>s.key===this.section);
        if(!current||this.editor.readOnly?.length)return;
        const before=video.prompt.slice(current.bodyStart,current.end);
        if(!on)this.sectionStash.set(stashKey,before);
        const text=on?this.sectionStash.get(stashKey)??before:'\n\n';
        const source=video.prompt,next=replacePromptRanges(source,[{start:current.bodyStart,end:current.end,before,text}]);
        this.editor.applyPrompt(source,next,{structural:true});this.render();
      }});
      const on=!selected||selected.fields.some(f=>f.value.trim());
      if(this.section==='overall_soundscape')includeSoundscape=on;
      block.set(on);
      body.append(block.root);body=block.body;
    }
    const sections=parsed.sections.filter(s=>s.key===this.section||(this.section==='existing'&&s.key==='alignment'));
    if(['integrated_multimodal_description','detailed_description'].includes(this.section)) {
      this.shotCards(body,sections.flatMap(s=>s.entries));
      finish();return;
    }
    const tabCollector=(this.section==='subject_definitions'||this.section==='retention_analysis'||this.section==='overall_soundscape')?[]:null;
    let shown=0, defOrd=0, retOrd=0, exOrd=0;
    for(const section of sections) {
      const entries=sections.filter(s=>s.key===section.key).flatMap(s=>s.entries);
      for(const entry of section.entries){
        const index=entries.indexOf(entry);
        const ord=entry.kind==='definition'?defOrd++:entry.kind==='retention'?retOrd++:exOrd++;
        const col=this.section==='overall_soundscape'&&!includeSoundscape?null:tabCollector;
        this.row(body,section.key,entry,index,section.key+':'+index,{collector:col,entryOrdinal:ord});
        shown++;
      }
    }
    for(const draft of this.newRows.filter(r=>r.section===this.section)){
      const col=this.section==='overall_soundscape'&&!includeSoundscape?null:tabCollector;
      this.row(body,draft.section,draft,null,draft.key,{collector:col,entryOrdinal:null});
      shown++;
    }
    if(!shown)body.append(el('p','h3ct-hint','Empty. Add only the fields this clip needs.'));
    const footer=el('div','h3pf-section-footer');
    if(this.section==='subject_definitions') {
      if(this.editor.state.bible&&this.editor.cast)footer.append(this.editor.cast.scheduleAdd(this.editor.box()));
      else footer.append(button('Open Cast',()=>this.editor.cast?.open?.(null)));
    }
    const kind=this.section==='subject_definitions'?'definition':this.section==='retention_analysis'?'retention':this.section==='summary'?'summary':'existing';
    if(this.section!=='existing') {
      const addBtn=button(kind==='definition'?'Add subject / reference':kind==='retention'?'Add retention':kind==='summary'?'Add summary':'Add text',()=>{
        const max=Math.max(0,...[...`${this.source} ${this.editor.state.prompt??''}`.matchAll(/<Subject (\d+)>/g)].map(m=>Number(m[1])));
        const value=kind==='definition'?{target:`<Subject ${max+1}>`,description:'',sources:[]}:kind==='retention'?{target:'',shots:[],scope:'',relationship:'',detail:''}:kind==='summary'?{taskTypes:[],text:''}:{text:''};
        const draft={section:this.section,kind,key:'new:'+ ++ids,value};this.newRows.push(draft);this.drafts.set(draft.key,{value});this.render();
      });
      if(kind==='definition')addBtn.title='Add a new Subject, Picture, Video, or Audio definition to subject_definitions';
      footer.append(addBtn);
    }
    if(footer.childNodes.length)body.append(footer);
    if(this.section==='overall_soundscape') {
      if(includeSoundscape&&!tabCollector.some(d=>d.fieldKey==='overall_soundscape')) {
        tabCollector.push({
          id:`${video.id}:overall_soundscape:virtual:overall_soundscape`,
          fieldKey:'overall_soundscape',label:'Soundscape',shotNumber:null,itemIndex:null,itemLabel:'',clearable:true,
          suggestions:null,getValue:()=>'',kind:'existing',section:'overall_soundscape',entryOrdinal:null,virtualSoundscape:true,
        });
      }
      this.sceneSoundRows(panel,visual,shotEntries,tabCollector);
      this._attachTabBlock(panel,{blockKey:'overall_soundscape',label:'Soundscape block',fields:tabCollector});
    } else if(tabCollector&&tabCollector.length) {
      this._attachTabBlock(body,{blockKey:this.section,label:titleOf(this.section),fields:tabCollector});
    }
    finish();
  }
}
