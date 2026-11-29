import {readPromptFields,writePromptField,RETENTION_VISUAL,RETENTION_AUDIO,SUMMARY_TASKS,SHOT_FIELDS} from './h3c_prompt_fields.mjs?v=1fa0ace0d901';
import {promptSections,promptShots} from './h3c_prompt_sections.mjs?v=1f35473e5668';
import {MentionLayer} from './h3c_mentions.mjs?v=eea4c818c3c3';
import {shotTiming,editPromptShot} from './h3c_prompt_shots.mjs?v=9f446854f9a5';
import {createComboField} from './h3c_combo_field.mjs?v=d97c2ea8834d';
import {SHOT_FIELD_PRESETS,SOUNDSCAPE,BACKGROUND_MUSIC,DIALOGUE_DELIVERY,RETENTION_SCOPE} from './h3c_presets.mjs?v=66b78c1439bb';

const el=(tag,cls,text)=>{const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined)node.textContent=text;return node;};
const button=(text,action)=>{const node=el('button','h3ct-button',text);node.type='button';node.addEventListener('click',action);return node;};

// Core shot cues shown directly inside Tier 1 (Structured cues & dialogue).
// Free-text narrative fields ('action', 'scene_sound') intentionally never use ComboField.
const CORE_SHOT_FIELDS=['style','composition','camera_movement','lighting','action','scene_sound'];
const CORE_COMBO_KEYS=new Set(['style','composition','camera_movement','lighting']);

// Exactly 5 compact collapsible groups inside Tier 2 (Advanced MiniMax-H3 cues), covering all remaining 30 SHOT_FIELDS
// plus Summary and Reference retention. Every SHOT_FIELDS key belongs to Core (7 incl. dialogue) or one group below (30).
const ADVANCED_GROUPS=[
  {key:'action_timing',title:'Action & Timing',fields:['initial_state','trigger','contact','reaction','physical_response']},
  {key:'camera_optics',title:'Camera Optics',fields:['shot_size','camera_position','camera_direction','camera_speed','camera_amplitude','camera_subject','focus','depth_of_field']},
  {key:'effects_lighting',title:'Effects & Lighting',fields:['effect_trigger','effect','effect_motion','effect_response','light_direction','colour_contrast','reflections','atmosphere','materials']},
  {key:'acting_performance',title:'Acting & Performance',fields:['gaze','expression','breathing','posture','hands']},
  {key:'continuity_analysis',title:'Continuity & Analysis',fields:['continuity','recovery','end_state'],sections:['summary','retention_analysis']},
];
const ADVANCED_COMBO_KEYS=new Set(['shot_size','camera_position','camera_speed','camera_amplitude','effect','atmosphere']);

let ids=0;
const style=()=>{
  if(document.getElementById('h3pf-style'))return;
  const node=el('style');node.id='h3pf-style';node.textContent=`
.h3pf{border:0;padding:0;margin:0;min-width:0;display:flex;flex-direction:column;gap:6px}
.h3pf [hidden]{display:none!important}
.h3pf-structured,.h3pf-advanced,.h3pf-adv-group,.h3pf-sub{border-top:1px solid var(--h3m-hairline,rgba(234,234,239,.09));padding:4px 0;min-width:0}
.h3pf-tier-body{display:flex;flex-direction:column;gap:10px;padding:6px 0 4px;min-width:0}
.h3pf-adv-body{display:flex;flex-direction:column;gap:6px;padding:4px 0 4px 10px;min-width:0}
.h3pf-group-body{display:flex;flex-direction:column;gap:6px;padding:4px 0 6px 8px;min-width:0}
.h3pf-section-title{margin:4px 0 2px;font-size:0.8125rem;font-weight:600;color:var(--h3m-ink,#EAEAEF)}
.h3pf-row{padding:8px 0;border-bottom:1px solid var(--h3m-hairline,rgba(234,234,239,.09));min-width:0;display:flex;flex-direction:column;gap:6px}
.h3pf-row:last-child{border-bottom:0}
.h3pf-fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(150px,100%),1fr));gap:8px}
.h3pf-field{display:flex;flex-direction:column;gap:4px;margin:2px 0;min-width:0}
.h3pf-field>span{font-size:0.75rem;color:var(--h3m-ink-muted,#9595A3)}
.h3pf :is(input:not(.h3cf-input),select,textarea){box-sizing:border-box;width:100%;min-width:0;max-width:100%}
.h3pf textarea{resize:vertical}
.h3pf-actions{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:4px 0}
.h3pf-error{margin:0;color:#F6A29F;font-size:0.75rem;white-space:pre-wrap;overflow-wrap:anywhere}
.h3pf-error:empty{display:none}
.h3pf :is(input,textarea,select,button):focus-visible{outline:2px solid var(--h3m-signal,#2AA9A1);outline-offset:1px}
.h3pf input[type=checkbox]{width:auto}
.h3pf-effective{margin:0;padding:8px;border-radius:6px;background:var(--h3m-canvas,#151518);color:var(--h3m-ink-muted,#9595A3);font-size:0.75rem;white-space:pre-wrap;overflow-wrap:anywhere}
`;document.head.append(node);
};

export class PromptFormPanel {
  constructor(editor) {
    style();
    this.editor=editor;
    this.root=el('fieldset','h3pf');
    this.drafts=new Map();
    this.newRows=[];
    this.marks=[];
    this.combos=[];
    this.controls=new Map();
    this.serial=++ids;
    this.message='';
    this.customRelationships=new Set();
    this.effectSlots=new Map();
    this.actionSlots=new Map();
    this.tier1Open=false;
    this.tier2Open=false;
    this.groupOpen=new Set();
    this.structuredDetails=null;
    this.advancedDetails=null;
    this.groupDetails=new Map();
    this._renderCount=0;
  }

  tags(){return this.editor.pickedInfo?.().tags??[];}
  hasDrafts(){return this.drafts.size>0;}
  canLeave(){if(!this.hasDrafts())return true;this.message='Finish or discard the unsaved field before leaving this clip.';this.render();return false;}
  discardDrafts(message=''){this.drafts.clear();this.newRows=[];this.newShot=false;this.message=message;this.render();}
  destroy(){
    for(const mark of this.marks)mark.destroy();
    this.marks=[];
    for(const combo of this.combos)combo.destroy();
    this.combos=[];
  }

  focusSubject(label){
    this.tier1Open=true;
    this.editor.setTab?.('write');
    this.render();
    this.controls.get(`${label} description`)?.focus?.();
  }

  _syncDisclosureState() {
    if(this.structuredDetails)this.tier1Open=!!this.structuredDetails.open;
    if(this.advancedDetails)this.tier2Open=!!this.advancedDetails.open;
    for(const [key,node] of this.groupDetails) {
      if(node.open)this.groupOpen.add(key);
      else this.groupOpen.delete(key);
    }
  }

  comboField(parent,label,value,onChange,{options=[],multi=false,placeholder=''}={}) {
    const combo=createComboField({
      label,
      value:value??'',
      placeholder,
      options,
      multi,
      disabled:!!this.editor.readOnly?.length,
      ariaLabel:label,
      id:`h3pf-${this.serial}-${this.controls.size}`,
      onChange,
    });
    combo.input.dataset.key=label;
    combo.input.addEventListener('focus',()=>{this.editor.activePromptEl=combo.input;});
    this.combos.push(combo);
    this.controls.set(label,combo.input);
    parent.append(combo.root);
    return combo.input;
  }

  field(parent,label,value,onChange,{options=null,multiple=false,area=false,suggestions=null}={}) {
    const wrap=el('label','h3pf-field'),name=el('span',null,label);
    const input=el(options?'select':area?'textarea':'input',options?'h3ct-select':'h3ct-text');
    input.setAttribute('aria-label',label);input.id=`h3pf-${this.serial}-${this.controls.size}`;input.dataset.key=label;
    if(options) {
      input.multiple=multiple;
      if(!multiple)options=[['','Choose…'],...options];
      for(const item of options){
        const [key,title]=Array.isArray(item)?item:[item,item];
        const option=el('option',null,title);
        option.value=String(key);
        option.selected=multiple?(value??[]).includes(key):key===value;
        input.append(option);
      }
    }
    if(!multiple)input.value=String(value??'');
    if(area)input.rows=2;
    input.addEventListener(options?'change':'input',()=>onChange(multiple?[...input.options].filter(o=>o.selected)
      .map(o=>options.map(item=>Array.isArray(item)?item[0]:item).find(key=>String(key)===o.value)):input.value));
    if(suggestions){
      const list=el('datalist');list.id=input.id+'-options';
      for(const s of suggestions){const o=el('option');o.value=s;list.append(o);}
      input.setAttribute('list',list.id);wrap.append(list);
    }
    wrap.append(name);
    if(area&&this.editor.mentionHooks){const mark=new MentionLayer(input,this.editor.mentionHooks());this.marks.push(mark);wrap.append(mark.root);}
    else wrap.append(input);
    input.addEventListener('focus',()=>{this.editor.activePromptEl=input;});
    parent.append(wrap);this.controls.set(label,input);return input;
  }

  edit(section,index,key,kind,patch,newShot=null) {
    const source=this.editor.video().prompt;
    if(source!==this.source||this.drafts.get(key)?.source&&this.drafts.get(key).source!==source){
      this.draftMessage('The prompt changed. Discard this draft before editing.');return;
    }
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
      const structural=index==null||value===null||removedCue;
      const prevNewRows=this.newRows;
      if(structural)this.newRows=this.newRows.filter(r=>r.key!==key);
      const beforeRender=this._renderCount;
      if(this.editor.applyPrompt(source,next,{structural})===false){
        this.newRows=prevNewRows;
        throw new Error('This prompt is read-only or changed.');
      }
      this.source=next;this.drafts.delete(key);this.message='';
      if(structural&&this._renderCount===beforeRender){this.render();}
      else if(!structural){const note=this.note; if(note)note.textContent='';}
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

  renderCueInput(parent,section,shot,entries,fieldDef,indexVal,useCombo) {
    const id=this.editor.video().id;
    const cues=entries.filter(e=>e.shot===shot&&e.kind==='cue');
    const texts=entries.filter(e=>e.shot===shot&&e.kind==='existing').map(e=>e.value.text);
    const prefix=fieldDef.prefix.includes(' N')
      ? fieldDef.prefix.replace(' N',' '+indexVal)
      : (fieldDef.repeatable&&indexVal?`${fieldDef.prefix} ${indexVal}`:fieldDef.prefix);
    if(texts.some(text=>text.startsWith(prefix+':'))){
      parent.append(el('p','h3ct-hint',`${prefix} is written more than once in Shot ${shot}; edit it in Existing text.`));
      return;
    }
    const entry=cues.find(e=>e.value.key===fieldDef.key&&(e.value.index??null)===(indexVal??null));
    const at=entry?entries.indexOf(entry):null;
    const key=entry?`${section}:${at}`:`${id}:${shot}:${fieldDef.key}:${indexVal??0}`;
    const value=entry?.value??{key:fieldDef.key,index:indexVal??null,text:''};
    const currentText=this.drafts.get(key)?.value?.text??value.text;
    const label=`Shot ${shot} ${prefix}`;
    const onChange=text=>this.edit(section,at,key,'cue',{...value,text},shot);
    const preset=SHOT_FIELD_PRESETS[fieldDef.key];
    if(useCombo&&preset) {
      this.comboField(parent,label,currentText,onChange,{options:preset.options,multi:preset.multi});
    } else {
      const isFreeArea=fieldDef.key==='action'||fieldDef.key==='scene_sound';
      this.field(parent,label,currentText,onChange,{area:isFreeArea});
    }
  }

  renderShots(parent,visualSection,entries) {
    const editor=this.editor;
    const timing=shotTiming(editor.state,editor.selected,editor.host.context(),editor.pickedLayer?.()?.id??null);
    if(timing.carry)parent.append(el('p','h3ct-hint',`Times are in this clip’s playback. H3’s prompt also includes ${(timing.carry/24).toFixed(3)} s of replay.`));
    if(editor.video().dialogue!=='manual') {
      parent.append(el('p','h3ct-hint','Dialogue comes from recording cues. Choose Typed in the prompt to add or edit manual dialogue.'));
      parent.append(button('Use typed dialogue',()=>{
        if(!this.canLeave()||editor.readOnly?.length)return;
        editor.host.undoStep?.();editor.video().dialogue='manual';editor.commit();editor.host.undoStep?.();this.render();
      }));
    }
    for(const shot of timing.shots) {
      const row=el('section','h3pf-row');
      row.setAttribute('aria-label',`Shot ${shot.number}`);
      row.append(el('strong',null,`Shot ${shot.number}`));
      parent.append(row);
      if(shot.number!==1) {
        const key='shot-start:'+shot.number,draft=this.drafts.get(key);
        const input=this.field(row,`Shot ${shot.number} start (seconds)`,draft?.text??shot.seconds??'',text=>{
          this.drafts.set(key,{text,source:this.source});
          this.draftMessage('Start not applied yet. Leave the field or press Apply start to apply it.');
        });
        input.type='number';input.min='0';input.max=String(timing.duration);input.step='0.001';
        input.disabled=shot.seconds!==null&&shot.seconds<0;
        const apply=()=>this.applyShot({kind:'set-start',shot:shot.number,seconds:input.value.trim()===''?NaN:Number(input.value)},key);
        input.addEventListener('change',apply);
        input.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();apply();}});
        row.append(button('Apply start',apply));
        if(shot.problem)row.append(el('p','h3ct-hint',shot.problem));
        this.field(row,`Shot ${shot.number} change`,shot.cut===null?'custom':shot.cut?'cut':'continue',value=>{
          if(value!=='custom')this.applyShot({kind:'set-cut',shot:shot.number,cut:value==='cut'},'shot-change:'+shot.number);
        },{options:[['cut','Cut'],['continue','Continue without a cut'],['custom','Existing wording']]});
      }
      const index=entries.findIndex(e=>e.kind==='narrative'&&e.shot===shot.number);
      if(index>=0) {
        const entry=entries[index],body=entry.value.text.replace(/^At \d+:[0-5]\d\.\d{3},\s*/i,'');
        this.field(row,`Shot ${shot.number} description`,body,text=>this.edit(visualSection,index,visualSection+':'+index,'narrative',{text}),{area:true});
      }
      // Core shot cues: ComboField on style/composition/camera_movement/lighting; free-text on action/scene_sound.
      const shotCues=entries.filter(e=>e.shot===shot.number&&e.kind==='cue');
      for(const fieldKey of CORE_SHOT_FIELDS) {
        const def=SHOT_FIELDS.find(f=>f.key===fieldKey);
        if(!def)continue;
        if(fieldKey==='action') {
          const actions=shotCues.filter(e=>e.value.key==='action');
          const slotKey=`${editor.video().id}:${shot.number}:action`;
          const extra=this.actionSlots.get(slotKey)??0;
          const indices=actions.length
            ? actions.map(e=>e.value.index)
            : [null];
          let nextNum=Math.max(1,...indices.filter(Number.isInteger));
          while(indices.length<extra) {
            nextNum+=1;
            indices.push(nextNum);
          }
          for(const idx of indices)this.renderCueInput(row,visualSection,shot.number,entries,def,idx,false);
          const addAction=button('+ Add action',()=>{
            this.actionSlots.set(slotKey,Math.max(indices.length,extra)+1);
            this.render();
          });
          addAction.title=`Add another action cue to Shot ${shot.number}`;
          row.append(addAction);
        } else {
          this.renderCueInput(row,visualSection,shot.number,entries,def,null,CORE_COMBO_KEYS.has(fieldKey));
        }
      }
      for(const entry of entries.filter(e=>e.shot===shot.number&&e.kind==='existing')) {
        this.row(row,visualSection,entry,entries.indexOf(entry),visualSection+':'+entries.indexOf(entry));
      }
      const dialogues=entries.filter(e=>e.shot===shot.number&&e.kind==='dialogue');
      dialogues.forEach((entry,i)=>this.dialogueRow(row,visualSection,shot.number,entry,entries.indexOf(entry),visualSection+':'+entries.indexOf(entry),i+1));
      this.newRows.filter(r=>r.kind==='dialogue'&&r.shot===shot.number).forEach((entry,i)=>this.dialogueRow(row,visualSection,shot.number,entry,null,entry.key,dialogues.length+i+1));
      if(editor.video().dialogue==='manual') {
        row.append(button('Add dialogue',()=>{
          this.newRows.push({section:visualSection,kind:'dialogue',shot:shot.number,key:'dialogue:new:'+ ++ids,
            value:{speakers:[],identity:'',language:'',text:'',index:null}});
          this.render();
        }));
      }
      row.append(button(`Delete Shot ${shot.number}`,()=>this.applyShot({kind:'remove',shot:shot.number},'shot-remove:'+shot.number)));
    }
    if(this.newShot) {
      const key='shot:new',draft=this.drafts.get(key)??{text:''};
      const input=this.field(parent,'New shot start (seconds)',draft.text??'',text=>{
        this.drafts.set(key,{...draft,text});
        this.draftMessage('Enter a start after the previous shot, then apply it.');
      });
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

  renderAdvancedGroup(parent,group,visualSection,shotEntries,parsed) {
    const editor=this.editor,id=editor.video().id;
    const shots=shotTiming(editor.state,editor.selected,editor.host.context(),editor.pickedLayer?.()?.id??null).shots;
    const details=el('details','h3pf-adv-group');
    details.dataset.group=group.key;
    details.open=this.groupOpen.has(group.key);
    details.append(el('summary',null,group.title));
    const body=el('div','h3pf-group-body');
    details.append(body);
    this.groupDetails.set(group.key,details);

    const fields=group.fields.map(key=>SHOT_FIELDS.find(f=>f.key===key)).filter(Boolean);
    const numberedFields=fields.filter(f=>f.prefix.includes(' N'));
    const plainFields=fields.filter(f=>!f.prefix.includes(' N'));

    if(shots.length) {
      for(const {number:shot} of shots) {
        const row=el('section','h3pf-row');
        row.setAttribute('aria-label',`${group.title} in Shot ${shot}`);
        row.append(el('strong',null,`Shot ${shot}`));
        body.append(row);
        const cues=shotEntries.filter(e=>e.shot===shot&&e.kind==='cue');
        if(numberedFields.length) {
          const slot=`${id}:${shot}`;
          const count=Math.max(1,this.effectSlots.get(slot)??0,...cues.filter(e=>numberedFields.some(f=>f.key===e.value.key)).map(e=>e.value.index??1));
          for(let index=1;index<=count;index++) {
            for(const def of numberedFields) {
              this.renderCueInput(row,visualSection,shot,shotEntries,def,index,ADVANCED_COMBO_KEYS.has(def.key));
            }
          }
          row.append(button(`Add Shot ${shot} effect`,()=>{this.effectSlots.set(slot,count+1);this.render();}));
        }
        for(const def of plainFields) {
          this.renderCueInput(row,visualSection,shot,shotEntries,def,null,ADVANCED_COMBO_KEYS.has(def.key));
        }
      }
    } else if(!group.sections?.length) {
      body.append(el('p','h3ct-hint','Add a shot above to edit per-shot cues.'));
    }

    if(group.sections?.includes('summary')) {
      body.append(el('div','h3pf-section-title','Summary'));
      this.renderSectionEntries(body,parsed,'summary','summary','Add summary',()=>({taskTypes:[],text:''}));
    }
    if(group.sections?.includes('retention_analysis')) {
      body.append(el('div','h3pf-section-title','Reference retention'));
      this.renderSectionEntries(body,parsed,'retention_analysis','retention','Add retention',()=>({target:'',shots:[],scope:'',relationship:'',detail:''}));
    }
    parent.append(details);
  }

  renderSectionEntries(parent,parsed,sectionKey,kind,addLabel,makeDefault) {
    const sections=parsed.sections.filter(s=>s.key===sectionKey);
    const allEntries=sections.flatMap(s=>s.entries);
    let shown=0;
    allEntries.forEach((entry,index)=>{this.row(parent,sectionKey,entry,index,`${sectionKey}:${index}`);shown++;});
    for(const draft of this.newRows.filter(r=>r.section===sectionKey)){this.row(parent,draft.section,draft,null,draft.key);shown++;}
    if(!shown)parent.append(el('p','h3ct-hint','Empty. Add only what this clip needs.'));
    parent.append(button(addLabel,()=>{
      const value=makeDefault();
      const draft={section:sectionKey,kind,key:'new:'+ ++ids,value};
      this.newRows.push(draft);this.drafts.set(draft.key,{value});this.render();
    }));
  }

  renderAudioSection(parent,parsed,sectionKey,label,options,multi) {
    const sections=parsed.sections.filter(s=>s.key===sectionKey);
    const entries=sections.flatMap(s=>s.entries);
    if(!entries.length) {
      const key=`${sectionKey}:direct`;
      const val=this.drafts.get(key)?.value?.text??'';
      this.comboField(parent,label,val,text=>this.edit(sectionKey,null,key,'existing',{text}),{options,multi});
      return;
    }
    entries.forEach((entry,index)=>{
      const key=`${sectionKey}:${index}`;
      const val=this.drafts.get(key)?.value?.text??entry.value.text??'';
      this.comboField(parent,entries.length>1?`${label} ${index+1}`:label,val,text=>this.edit(sectionKey,index,key,'existing',text.trim()?{text}:null),{options,multi});
    });
  }

  dialogueRow(parent,sectionKey,shot,entry,index,key,ordinal) {
    const value=this.drafts.get(key)?.value??entry.value,title=`Shot ${shot} dialogue ${value.index??ordinal}`;
    const row=el('fieldset','h3pf-row');row.disabled=this.editor.video().dialogue!=='manual';row.append(el('legend',null,title));parent.append(row);
    const edit=patch=>this.edit(sectionKey,index,key,'dialogue',patch);
    const speakerIds=[...new Set([...this.source.replace(/<d>[\s\S]*?(?:<\/d>|$)/g,'').matchAll(/\((S\d+(?:,S\d+)*)\)/g)].flatMap(m=>m[1].split(',')))];
    const next='S'+(Math.max(0,...speakerIds.map(s=>Number(s.slice(1))))+1);
    this.field(row,title+' speaker IDs',value.speakers.join(', '),text=>edit({speakers:text.split(/[,\s]+/).filter(Boolean)}),{suggestions:[...speakerIds,next]});
    const subjects=(readPromptFields(this.source).sections.find(s=>s.key==='subject_definitions')?.entries??[]).filter(e=>e.kind==='definition').map(e=>e.value.target);
    this.field(row,title+' speaker',value.identity,identity=>edit({identity}),{suggestions:subjects});
    this.field(row,title+' language',value.language,language=>edit({language}),{suggestions:['English','Spanish','Portuguese','French','Dutch','German','Japanese','Chinese','Korean']});
    this.field(row,title+' words',value.text,text=>edit({text}),{area:true});
    this.comboField(row,title+' delivery',value.delivery??'',delivery=>edit({delivery}),{options:DIALOGUE_DELIVERY});
    for(const [name,label] of [['voiceover','Off-screen voiceover'],['singing','Singing'],['fromPrevious','Continues from previous shot'],['toNext','Continues into next shot'],['cutoff','Cut off at the end']]) {
      const wrap=el('label','h3pf-actions'),input=el('input');input.type='checkbox';input.checked=!!value[name];input.setAttribute('aria-label',title+' '+label);
      input.addEventListener('change',()=>edit({[name]:input.checked,...(input.checked?{voiceover:{singing:false},singing:{voiceover:false},toNext:{cutoff:false},cutoff:{toNext:false}}[name]??{}:{})}));
      wrap.append(input,el('span',null,label));row.append(wrap);
    }
    row.append(button('Remove dialogue',()=>edit(null)));
  }

  row(parent,section,entry,index,key) {
    const row=el('div','h3pf-row');parent.append(row);
    const kind=entry.kind,value=this.drafts.get(key)?.value??entry.value;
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
      this.field(row,`${value.target} description`,value.description,description=>edit({description}),{area:true});
      for(const [at,source] of (value.sources??[]).entries()) {
        const update=patch=>this.edit(section,index,key,kind,current=>({sources:current.sources.map((s,i)=>i===at?{...s,...patch}:s)}));
        this.field(row,`${value.target} source ${at+1}`,source.slot,slot=>update({slot}),{options:(this.editor.referenceOptions?.()??[]).map(r=>[r.name,r.title||r.name])});
        this.field(row,`${value.target} source ${at+1} role`,source.role,role=>update({role}),{suggestions:['appearance','environment','clothing','style','object','pose']});
      }
      row.append(button('Add source',()=>{this.drafts.set(key,{value:{...value,sources:[...(value.sources??[]),{slot:'',role:''}]}});this.render();}));
      if(this.editor.box()?.cast?.[value.target])row.append(button('Unlink from Cast',async()=>{
        await this.editor.cast.change({action:'apply',bible:this.editor.state.bible,links:{[this.editor.box().id]:{[value.target]:null}}});
      }));
    } else if(kind==='retention') {
      const targets=[...new Set([...(readPromptFields(this.source).sections.find(s=>s.key==='subject_definitions')?.entries??[]).filter(e=>e.kind==='definition').map(e=>e.value.target),
        ...(this.editor.referenceOptions?.()??[]).map(r=>'@'+r.name),value.target].filter(Boolean))];
      this.field(row,'Reference',value.target,target=>edit({target}),{options:targets});
      const numbers=promptShots(this.source).shots.map(s=>Number(/\d+/.exec(s.label)[0]));
      this.field(row,'Appears in shots',value.shots,shots=>edit({shots}),{options:numbers.map(n=>[n,`Shot ${n}`]),multiple:true});
      this.comboField(row,'Reference role or scope',value.scope,scope=>edit({scope}),{options:RETENTION_SCOPE});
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
      this.field(row,'Retention details',value.detail,detail=>edit({detail}),{area:true});
    } else if(kind==='summary') {
      this.field(row,'Task types',value.taskTypes??[],chosen=>this.edit(section,index,key,kind,current=>({taskTypes:[...chosen,...current.taskTypes.filter(t=>!SUMMARY_TASKS.includes(t))]})),{options:SUMMARY_TASKS,multiple:true});
      const custom=(value.taskTypes??[]).filter(t=>!SUMMARY_TASKS.includes(t));
      this.field(row,'Custom task types',custom.join(' + '),text=>this.edit(section,index,key,kind,current=>({taskTypes:[...current.taskTypes.filter(t=>SUMMARY_TASKS.includes(t)),...text.split(/\s*\+\s*/).filter(Boolean)]})));
      this.field(row,'Summary',value.text,text=>edit({text}),{area:true});
    } else {
      this.field(row,entry.shot?`Shot ${entry.shot} Existing text`:section==='overall_soundscape'?'Soundscape':section==='non_diegetic_music'?'Background music':'Existing text',value.text,text=>edit({text}),{area:true});
    }
    if(kind!=='narrative')row.append(button('Remove entry',()=>edit(null)));
  }

  render() {
    this._renderCount+=1;
    this._syncDisclosureState();
    const active=document.activeElement,key=this.root.contains(active)?active.dataset?.key:null;
    const selection=key&&typeof active.selectionStart==='number'?[active.selectionStart,active.selectionEnd]:null;
    const prevCombo=key?this.combos.find(c=>c.input.dataset.key===key):null;
    const reopenCombo=!!(prevCombo&&(prevCombo._open||prevCombo._filtering));
    const wasFiltering=!!prevCombo?._filtering;
    this.destroy();
    const video=this.editor.video?.();
    if(!video)return;
    this.source=video.prompt;
    this.root.disabled=!!this.editor.readOnly?.length;
    this.controls.clear();
    this.groupDetails.clear();
    this.root.replaceChildren();

    const parsed=readPromptFields(this.source,{tags:this.tags()});
    const visual=parsed.sections.some(s=>s.key==='detailed_description')?'detailed_description':'integrated_multimodal_description';
    const shotEntries=parsed.sections.filter(s=>s.key===visual).flatMap(s=>s.entries);

    this.note=el('p','h3pf-error',this.message);
    this.note.setAttribute('role','status');
    this.discardButton=button('Discard draft',()=>this.discardDrafts());
    this.discardButton.hidden=!this.hasDrafts();

    // Tier 1: passive <details> (closed by default)
    const tier1=this.structuredDetails=el('details','h3pf-structured');
    tier1.open=this.tier1Open;
    tier1.addEventListener('toggle',()=>{
      this.tier1Open=!!tier1.open;
      if(tier1.open&&!this.hasDrafts()&&this.source!==this.editor.video?.()?.prompt)this.render();
    });
    tier1.append(el('summary',null,'Structured cues & dialogue'));
    const tier1Body=el('div','h3pf-tier-body');
    tier1.append(tier1Body);

    // 1. Shots (core guided fields + dialogue)
    const shotsWrap=el('section');
    shotsWrap.append(el('div','h3pf-section-title','Shots & dialogue'));
    this.renderShots(shotsWrap,visual,shotEntries);
    tier1Body.append(shotsWrap);

    // 2. Subjects & references
    const subjectsWrap=el('section');
    subjectsWrap.append(el('div','h3pf-section-title','Subjects & references'));
    const subjectEntries=parsed.sections.filter(s=>s.key==='subject_definitions').flatMap(s=>s.entries);
    subjectEntries.forEach((entry,idx)=>this.row(subjectsWrap,'subject_definitions',entry,idx,`subject_definitions:${idx}`));
    for(const draft of this.newRows.filter(r=>r.section==='subject_definitions'))this.row(subjectsWrap,draft.section,draft,null,draft.key);
    if(this.editor.state?.bible&&this.editor.cast)subjectsWrap.append(this.editor.cast.scheduleAdd(this.editor.box()));
    else if(this.editor.cast)subjectsWrap.append(button('Open Cast',()=>this.editor.cast?.open?.(null)));
    subjectsWrap.append(button('Add definition',()=>{
      const max=Math.max(0,...[...`${this.source} ${this.editor.state?.prompt??''}`.matchAll(/<Subject (\d+)>/g)].map(m=>Number(m[1])));
      const value={target:`<Subject ${max+1}>`,description:'',sources:[]};
      const draft={section:'subject_definitions',kind:'definition',key:'new:'+ ++ids,value};
      this.newRows.push(draft);this.drafts.set(draft.key,{value});this.render();
    }));
    tier1Body.append(subjectsWrap);

    // 3. Soundscape & Background music via ComboField
    const soundWrap=el('section');
    soundWrap.append(el('div','h3pf-section-title','Sound & music'));
    this.renderAudioSection(soundWrap,parsed,'overall_soundscape','Soundscape',SOUNDSCAPE,true);
    this.renderAudioSection(soundWrap,parsed,'non_diegetic_music','Background music',BACKGROUND_MUSIC,false);
    tier1Body.append(soundWrap);

    // 4. Effective H3 prompt preview (when available, and not already shown by editor.effectivePromptEl)
    const status=!this.editor.stale&&this.editor.statusById?this.editor.statusOf?.(this.editor.box?.()):null;
    const editorShowsEffective=Boolean(this.editor.effectivePromptEl && !this.editor.effectivePromptEl.hidden);
    if(status?.effective_prompt && !editorShowsEffective) {
      const effWrap=el('section');
      effWrap.append(el('div','h3pf-section-title','Effective H3 prompt'));
      effWrap.append(el('pre','h3pf-effective',status.effective_prompt));
      tier1Body.append(effWrap);
    }

    // 5. Existing text (lossless preservation of any unparsed/duplicate sections or shot-null entries)
    const existingSections=parsed.sections.filter(s=>s.key==='existing'||s.key==='alignment');
    const shotNullExisting=shotEntries.filter(e=>e.shot===null);
    if(existingSections.length||shotNullExisting.length) {
      const existingWrap=el('section');
      existingWrap.append(el('div','h3pf-section-title','Existing text'));
      for(const entry of shotNullExisting) {
        this.row(existingWrap,visual,entry,shotEntries.indexOf(entry),`${visual}:${shotEntries.indexOf(entry)}`);
      }
      for(const sec of existingSections) {
        const sameKey=parsed.sections.filter(s=>s.key===sec.key).flatMap(s=>s.entries);
        for(const entry of sec.entries) {
          const idx=sameKey.indexOf(entry);
          this.row(existingWrap,sec.key,entry,idx,`${sec.key}:${idx}`);
        }
      }
      tier1Body.append(existingWrap);
    }

    // Tier 2 (nested inside Tier 1): Advanced MiniMax-H3 cues in 5 compact collapsible groups
    const tier2=this.advancedDetails=el('details','h3pf-advanced');
    tier2.open=this.tier2Open;
    tier2.append(el('summary',null,'Advanced MiniMax-H3 cues'));
    const tier2Body=el('div','h3pf-adv-body');
    tier2.append(tier2Body);
    for(const group of ADVANCED_GROUPS) {
      this.renderAdvancedGroup(tier2Body,group,visual,shotEntries,parsed);
    }
    tier1Body.append(tier2);

    this.root.append(this.note,this.discardButton,tier1);

    const restored=this.controls.get(key);
    if(restored){
      restored.focus?.();
      if(selection)restored.setSelectionRange?.(...selection);
      if(reopenCombo){
        const nextCombo=this.combos.find(c=>c.input===restored);
        if(nextCombo){nextCombo._filtering=wasFiltering;nextCombo.open();}
      }
    }
  }
}
