import {readPromptFields,writePromptField,SECTION_TITLES,RETENTION_VISUAL,RETENTION_AUDIO,SUMMARY_TASKS,SHOT_FIELDS} from './h3c_prompt_fields.mjs?v=943fd306aba3';
import {promptSections,promptShots,replacePromptRanges} from './h3c_prompt_sections.mjs?v=1f35473e5668';
import {SwitchSection} from './h3c_switch_section.mjs?v=04e3bb4043b7';
import {MentionLayer} from './h3c_mentions.mjs?v=dfdb98dd655b';
import {shotTiming,editPromptShot} from './h3c_prompt_shots.mjs?v=19224f62e769';
import {decorateIcon,icon,iconButton} from './h3c_icons.mjs?v=e91c97b6efd3';
import {FieldAssistController,LEAVE_ASSIST_MESSAGE} from './h3c_field_assist.mjs?v=1a757ba15a51';
import {CAMERA_CUE_KEYS,CameraPickerModal,recommendCameraSubjects,summarizeShotCamera} from './h3c_camera_picker.mjs?v=0c194af629be';
import {compilePromptSpec,createEmptyPromptSpec,lintPromptSpec,normalizePromptSpec} from './h3c_prompt_spec.mjs?v=14ec68931b6a';
import {setAccessibleLabel,setText,syncChildren} from './h3c_dom.mjs?v=59dbfd6fe908';
import {bindTablist} from './h3c_a11y.mjs?v=86429c164546';
import {formatTriggerWordsNotice} from './h3c_timeline_sockets.mjs?v=8f12e076c7cb';
import {PROMPT_MODE_LABELS, formatUserError} from './h3c_copy.mjs?v=fd024fecd04d';
import {createAsyncResource, renderAsyncStatus, runAsyncAction} from './h3c_async.mjs?v=9ef6072a2be3';
import {
  BUILTIN_PROMPT_PRESETS,
  PRESET_CATEGORIES,
  applyPresetToLegacyPrompt,
  applyPresetToSpec,
  deletePromptPreset,
  extractPresetFieldsFromClip,
  fetchPromptPresets,
  filterPresets,
  presetFieldBadges,
  savePromptPreset,
} from './h3c_prompt_presets.mjs?v=0ba9bc7cd86a';

let nextPromptFormId = 0;
const el=(tag,cls,text)=>{const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined)node.textContent=text;return node;};
const button=(text,action)=>{const node=el('button','h3ct-button',text);node.type='button';node.addEventListener('click',action);return node;};
const SECTION_ICONS={subject_definitions:'cast',summary:'story',retention_analysis:'refs',shots:'shots',integrated_multimodal_description:'shots',
  detailed_description:'shots',overall_soundscape:'sound',non_diegetic_music:'audio',alignment:'text'};
// Advanced shot details, one tab each after Shots; every advanced SHOT_FIELDS key belongs to exactly one.
const DETAIL_TABS=[
  {key:'detail_action',title:'Action',icon:'motion',fields:['initial_state','trigger','action','contact','reaction','physical_response']},
  {key:'detail_camera',title:'Camera',icon:'camera',fields:['composition','shot_size','camera_position','camera_movement','camera_direction','camera_speed','camera_amplitude','camera_subject','focus','depth_of_field']},
  {key:'detail_effects',title:'Effects',icon:'effects',fields:['effect_trigger','effect','effect_motion','effect_response']},
  {key:'detail_lighting',title:'Lighting',icon:'light',fields:['lighting','light_direction','colour_contrast','reflections','atmosphere','materials']},
  {key:'detail_acting',title:'Acting',icon:'face',fields:['gaze','expression','breathing','posture','hands']},
  {key:'detail_continuity',title:'Continuity',icon:'link',fields:['continuity','recovery','end_state']},
];
const titleOf=name=>name==='shots'?'Shots':name==='alignment'?'Alignment':SECTION_TITLES[name]??DETAIL_TABS.find(t=>t.key===name)?.title??'Existing text';
export const hasAdvancedCues=(source,{tags=[]}={})=>readPromptFields(source,{tags}).sections
  .some(s=>s.entries.some(e=>e.kind==='cue'&&SHOT_FIELDS.find(f=>f.key===e.value.key)?.advanced&&e.value.text.trim()));
let ids=0;
const style=()=>{
  if(document.getElementById('h3pf-style'))return;
  const node=el('style');node.id='h3pf-style';node.textContent=`
.h3pf{border:0;padding:0;margin:0;min-width:0}.h3pf [hidden]{display:none!important}.h3pf>legend{width:100%;padding:0;margin:0 0 8px;min-width:0}
.h3pf-tabs-wrap{position:relative;display:flex;align-items:center;gap:2px;width:100%;max-width:100%;min-width:0;margin-bottom:12px;padding:2px;border-radius:7px;background:#ffffff08;box-sizing:border-box}
.h3pf .h3pf-tabs-wrap .h3pf-tabs.h3ct-section-tabs{flex:1 1 auto;min-width:0;width:auto;max-width:100%;margin:0;padding:0;background:transparent;border-radius:5px;display:flex;flex-wrap:wrap;align-items:center;gap:2px;overflow-x:hidden;overflow-y:visible;scrollbar-width:none;-ms-overflow-style:none}
.h3pf .h3pf-tabs-wrap .h3pf-tabs.h3ct-section-tabs::-webkit-scrollbar{display:none}
.h3cx-studio .h3pf .h3pf-tabs-wrap .h3pf-tabs [role=tab],.h3pf .h3pf-tabs-wrap .h3pf-tabs [role=tab]{flex:0 1 auto;max-width:100%;gap:4px;padding:3px 7px!important}
.h3pf-tabs [aria-selected=true]{border-color:#809fcc;background:#293545;color:#e3edff}.h3pf-tabs .empty:not([aria-selected=true]):not(:hover)>.h3ci-caption{color:var(--h3c-text-muted,#9ca5b5);opacity:1}
.h3pf-tabs-wrap.has-right .h3pf-tabs{-webkit-mask-image:linear-gradient(to right,#000 calc(100% - 26px),transparent);mask-image:linear-gradient(to right,#000 calc(100% - 26px),transparent)}
.h3pf-tabs-wrap.has-left .h3pf-tabs{-webkit-mask-image:linear-gradient(to left,#000 calc(100% - 26px),transparent);mask-image:linear-gradient(to left,#000 calc(100% - 26px),transparent)}
.h3pf-tabs-wrap.has-left.has-right .h3pf-tabs{-webkit-mask-image:linear-gradient(to right,transparent,#000 24px,#000 calc(100% - 24px),transparent);mask-image:linear-gradient(to right,transparent,#000 24px,#000 calc(100% - 24px),transparent)}
.h3pf-tabs-nav{flex:none;width:24px;height:28px;min-height:28px;padding:0!important;display:inline-flex;align-items:center;justify-content:center;border-radius:5px;color:#c9d6ea;background:rgba(255,255,255,.06);border:1px solid rgba(130,156,196,.22)}
.h3pf-tabs-nav:hover:not(:disabled){color:#f2f6ff;background:rgba(91,143,232,.22);border-color:rgba(91,143,232,.55)}
.h3pf-tabs-nav svg{width:14px;height:14px}
.h3pf-row{padding:10px 0;border-bottom:1px solid #343a46;min-width:0}.h3pf-dlg-row{border:0;border-bottom:1px solid #343a46;margin:0}.h3pf-fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(150px,100%),1fr));gap:8px}
.h3pf-row-head{display:flex;align-items:center;gap:4px;margin-bottom:4px}.h3pf-row-head>strong{margin-right:auto}
.h3pf-block-head{display:flex;align-items:center;justify-content:space-between;gap:6px;padding:4px 0 8px;border-bottom:1px solid #343a46;margin-bottom:4px;font-size:12px;color:#d7dde8}
.h3pf-field{display:flex;flex-direction:column;gap:4px;margin:6px 0;min-width:0}.h3pf-field>span,.h3pf-label-row>label{font-size:12px;color:var(--h3b-muted,#aab2bf)}
.h3pf-label-row{display:flex;align-items:center;justify-content:space-between;gap:6px}
.h3pf-input-wrap{position:relative;min-width:0}
.h3pf-row-actions{display:inline-flex;align-items:center;gap:var(--h3c-target-gap,4px);flex:none}
.h3pf-icon-btn{padding:2px 5px;min-width:var(--h3c-target-min,24px);min-height:var(--h3c-target-min,24px);line-height:1;opacity:.82;flex:none;transition:opacity .12s ease,color .12s ease,background-color .12s ease,border-color .12s ease}
.h3pf-icon-btn:hover,.h3pf-icon-btn:focus-visible{opacity:1;border-color:#5b8fe8}
.h3pf-icon-btn.h3pf-icon-danger:hover:not(:disabled),.h3pf-icon-btn.h3pf-icon-danger:focus-visible:not(:disabled){color:#ffb3b3;background:rgba(201,84,84,.18);border-color:rgba(224,96,90,.45)}
.h3cx-studio .h3ci-button.h3pf-icon-danger:not([role=tab]):has(>.h3ci-sr):hover:not(:disabled),.h3cx-studio .h3ci-button.h3pf-icon-danger:not([role=tab]):has(>.h3ci-sr):focus-visible:not(:disabled){color:#ffb3b3;background:rgba(201,84,84,.18);border-color:transparent}
.h3pf-icon-btn svg,.h3cx-studio .h3pf-icon-btn.h3ci-button svg{width:14px;height:14px;flex:0 0 14px}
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
.h3pf .h3pf-cam-pill{display:inline-flex;align-items:center;gap:4px;padding:3px 8px;min-height:24px;border-radius:5px;font:500 12px/1.25 system-ui,sans-serif;background:#222938;border:1px solid #384359;color:#dce6f5;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;cursor:pointer;text-align:left;transition:background-color .12s ease,border-color .12s ease,color .12s ease}
.h3pf .h3pf-cam-pill:hover:not(:disabled){background:#2a3a55;border-color:#5b84c9;color:#f2f7ff}
.h3pf .h3pf-cam-pill:active:not(:disabled){background:#21314a}
.h3pf .h3pf-cam-pill:focus-visible{outline:2px solid #8fbcff;outline-offset:1px}
.h3pf .h3pf-cam-pill:disabled{opacity:.55;cursor:default}
.h3pf .h3pf-cam-pill-k{color:#8fa4c4;font-weight:600}
.h3pf .h3pf-cam-pill:hover:not(:disabled) .h3pf-cam-pill-k{color:#b7d1f8}
.h3pf .h3pf-cam-pill.muted{background:transparent;border-style:dashed;border-color:#343c4d;color:#8c9ab0}
.h3pf .h3pf-cam-pill.muted:hover:not(:disabled){background:rgba(61,107,184,.14);border-style:solid;border-color:#5283d6;color:#dceaff}
.h3pf-ac-menu{position:absolute;top:calc(100% + 2px);left:0;right:0;z-index:40;max-height:220px;overflow-y:auto;padding:4px;border-radius:6px;background:#181c24;border:1px solid #3c4659;box-shadow:0 10px 26px rgba(0,0,0,.55);display:flex;flex-direction:column;gap:2px}
.h3pf-ac-group{padding:4px 7px 2px;font-size:10px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;color:#8796ad}
.h3pf-ac-note{padding:5px 7px;font-size:11px;line-height:1.35;color:#d6b87c;background:rgba(214,184,124,.09);border:1px solid rgba(214,184,124,.25);border-radius:4px;margin:2px 2px 4px}
.h3pf-ac-opt{display:flex;flex-direction:column;gap:1px;padding:5px 8px;border-radius:4px;cursor:pointer;text-align:left;color:#dce5f5;font-size:12px;line-height:1.3}
.h3pf-ac-opt:hover,.h3pf-ac-opt[aria-selected=true]{background:#263c5e;color:#f3f8ff}
.h3pf-ac-label{font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3pf-ac-hint{font-size:11px;color:#93a2b8;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3pf-ac-opt[aria-selected=true] .h3pf-ac-hint{color:#c4d8f8}
.h3pf-legacy-banner,.h3pf-notice{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:0 0 8px;padding:7px 9px;border:1px solid #354155;border-radius:6px;background:#19202b;font-size:12px;color:#cdd6e5}
.h3pf-legacy-banner>span,.h3pf-notice>span{margin-right:auto}
.h3pf-trigger-notice{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:0 0 8px;padding:6px 9px;border:1px solid #354155;border-left:2px solid #4fdbc8;border-radius:6px;background:#1a1b21;font-size:11px;line-height:1.4;color:#bbcac6}
.h3pf-trigger-badge{display:inline-flex;align-items:center;padding:1px 6px;border-radius:4px;background:rgba(79,219,200,.14);border:1px solid rgba(79,219,200,.35);color:#4fdbc8;font-size:10px;font-weight:600;letter-spacing:.03em;white-space:nowrap}
.h3pf-trigger-source{color:#e2e2e9;font-weight:500}
.h3pf-trigger-tokens{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:#4fdbc8}
.h3pf-warnings{display:flex;flex-wrap:wrap;gap:5px;margin:0 0 8px}
.h3pf-warn-pill{display:inline-flex;align-items:center;gap:5px;padding:3px 8px;border-radius:12px;border:1px solid rgba(240,180,90,.48);background:rgba(240,180,90,.12);color:#f6cc86;font-size:11px;line-height:1.3;cursor:pointer;text-align:left}
.h3pf-warn-pill:hover{background:rgba(240,180,90,.22);border-color:rgba(240,180,90,.75)}
.h3pf-chain-link{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-top:8px;padding:6px 8px;border:1px dashed #343c4c;border-radius:5px;font-size:12px;color:#aeb9cc}
.h3pf-chain-link>span{margin-right:auto}
.h3pf-presets-bar{position:relative;display:flex;align-items:center;gap:6px;margin:0 0 8px;min-width:0}
.h3pf-presets-trigger{flex:1 1 auto;min-width:0;display:inline-flex;align-items:center;justify-content:space-between;gap:6px;padding:5px 9px;border:1px solid #3c4b66;border-radius:6px;background:#181c23;color:#e2e8f4;font-size:12px;font-weight:500;cursor:pointer;text-align:left}
.h3pf-presets-trigger:hover{background:#212733;border-color:#5b7bb0}
.h3pf-presets-trigger[aria-expanded=true]{border-color:#6ca0ff;background:#1f2735}
.h3pf-presets-trigger-label{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3pf-presets-save-btn{flex:none;white-space:nowrap}
.h3pf-presets-popover{position:absolute;left:0;right:0;top:calc(100% + 4px);z-index:40;display:flex;flex-direction:column;gap:8px;padding:10px;border:1px solid #3c4352;border-radius:8px;background:#1e222b;box-shadow:0 12px 28px rgba(0,0,0,.55)}
.h3pf-presets-search{width:100%;box-sizing:border-box;padding:6px 9px;border:1px solid #343b4a;border-radius:6px;background:#11141a;color:#e4e8f2;font-size:12px}
.h3pf-presets-search:focus{outline:none;border-color:#6ca0ff}
.h3pf-presets-tabs{display:flex;align-items:center;gap:4px;padding-bottom:6px;border-bottom:1px solid #2d3340}
.h3pf-presets-tab{padding:3px 9px;border:1px solid transparent;border-radius:5px;background:transparent;color:#a7b2c6;font-size:11px;font-weight:500;cursor:pointer}
.h3pf-presets-tab:hover{color:#e2e8f4;background:#272d3a}
.h3pf-presets-tab[aria-pressed=true]{background:#4d8eff;color:#051d47;font-weight:600}
.h3pf-presets-list{display:flex;flex-direction:column;gap:5px;max-height:220px;overflow-y:auto}
.h3pf-preset-row{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:7px 8px;border:1px solid #2e3442;border-radius:6px;background:#171b22}
.h3pf-preset-row:hover{border-color:#444f66}
.h3pf-preset-info{min-width:0;flex:1 1 auto;display:flex;flex-direction:column;gap:3px}
.h3pf-preset-title{font-size:12px;font-weight:600;color:#e5eaf5;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h3pf-preset-badge{display:inline-flex;align-items:center;align-self:flex-start;padding:1px 6px;border-radius:4px;border:1px solid #353c4c;background:#12151b;color:#aeb8cc;font-size:10px;font-weight:500}
.h3pf-preset-actions{display:inline-flex;align-items:center;gap:4px;flex:none}
.h3pf-preset-empty{margin:4px 0;font-size:12px;color:#9ba6b8}
.h3pf-preset-save-form{display:flex;flex-direction:column;gap:7px}
.h3pf-preset-save-form label{display:flex;flex-direction:column;gap:3px;font-size:11px;color:#b8c2d4}
.h3pf-preset-save-form input[type=text],.h3pf-preset-save-form select{width:100%;box-sizing:border-box;padding:5px 8px;border:1px solid #343b4a;border-radius:5px;background:#11141a;color:#e4e8f2;font-size:12px}
.h3pf-preset-checks{display:flex;flex-wrap:wrap;gap:8px}
.h3pf-preset-checks label{flex-direction:row;align-items:center;gap:4px;font-size:11px;color:#d0d8e8;cursor:pointer}
.h3pf-preset-save-actions{display:flex;align-items:center;justify-content:flex-end;gap:6px;margin-top:2px}
.h3pf-preset-status{margin:0;font-size:11px;color:#f3b0a8}
`;document.head.append(node);
};

export class PromptFormPanel {
  constructor(editor) {
    style();this.editor=editor;this.root=el('fieldset','h3pf');this.drafts=new Map();this.newRows=[];this.marks=[];
    this.section=null;this.controls=new Map();this.controlsByPath=new Map();this.serial=++ids;this.message='';this.sectionStash=new Map();
    this.advanced=false;this.advancedPins=new Map();this.advancedKept=new Map();this.customRelationships=new Set();
    this.effectSlots=new Map();this.actionSlots=new Map();this.assist=new FieldAssistController(this);this._aiStatusRequested=false;
    this.cameraPicker=null;this._pickerCtx=null;this._tabsScrollLeft=0;this._tabsResizeObserver=null;this._suppressAcFocusKey=null;
    this._conversionNotice=null;this._warningsEl=null;this._warningsSig='';
    this._shell=null;this._panelKey=null;this._pooling=false;this._lastCues=[];this._currentKeys=[];
    this._presets=BUILTIN_PROMPT_PRESETS.map(p=>({...p,fields:{...p.fields}}));
    this._presetsLoaded=false;this._presetsLoading=false;this._presetsOpen=false;this._presetsMode='browse';
    this._presetsScope='all';this._presetsQuery='';this._presetsError='';this._lastPresetTitle='';
    this._deletingPresetIds=new Set();
    this._presetsErrorKind=null;
    this._savingPreset=false;
    this._presetsResource=createAsyncResource({
      isAvailable:()=>Boolean(this._presetFetch()),
      fallbackError:'Could not load workspace presets.',
      load:async ()=>{
        const fetchImpl=this._presetFetch();
        return fetchPromptPresets(fetchImpl);
      },
    });
  }
  _isStructured(video=this.editor.video?.()) {
    return Boolean(video?.prompt_spec&&typeof video.prompt_spec==='object');
  }
  _isBlank(video=this.editor.video?.()) {
    return !this._isStructured(video)&&!String(video?.prompt??'').trim();
  }
  _usesSpecMode(video=this.editor.video?.()) {
    return this._isStructured(video)||this._isBlank(video);
  }
  _currentSpec(video=this.editor.video?.()) {
    if(this._isStructured(video))return normalizePromptSpec(video.prompt_spec);
    return createEmptyPromptSpec({advanced:this.advancedPins.get(video?.id)===true});
  }
  setConversionNotice(result) {
    const video=this.editor.video?.();
    if(!video||!result){this._conversionNotice=null;return;}
    const parts=[];
    if(result.dropped_narratives?.length) {
      parts.push(`Cleaned up ${result.dropped_narratives.length} overlapping legacy shot narrative${result.dropped_narratives.length===1?'':'s'}.`);
    }
    if(result.unparsed_prose_shots?.length) {
      parts.push(`Shot ${result.unparsed_prose_shots.join(', ')} prose placed in Main Action (use Decompose with AI to split further).`);
    }
    if(!parts.length&&result.notes?.length)parts.push(result.notes[0]);
    this._conversionNotice=parts.length?{videoId:video.id,text:parts.join(' ')}:null;
  }
  _commitSpec(nextSpec,{structural=false}={}) {
    const video=this.editor.video?.();
    if(!video||this.editor.readOnly?.length)return false;
    if(typeof this.editor.applyPromptSpec==='function') {
      return this.editor.applyPromptSpec(nextSpec,{structural});
    }
    const norm=normalizePromptSpec(nextSpec);
    const compiled=compilePromptSpec(norm);
    video.prompt_spec=norm;
    video.prompt=compiled;
    if(structural){this.editor.host?.undoStep?.();this.editor.commit?.();this.editor.host?.undoStep?.();}
    else this.editor.typed?.();
    return true;
  }
  _mutateSpec(mutator,{structural=false,rerender=false}={}) {
    const video=this.editor.video?.();
    if(!video||this.editor.readOnly?.length)return false;
    const draft=this._currentSpec(video);
    mutator(draft);
    if(this._commitSpec(draft,{structural})===false)return false;
    this.source=video.prompt;
    this.message='';
    if(this.note)setText(this.note,'');
    if(rerender)this.render();
    else this._syncWarningsBar();
    return true;
  }
  _specWarnings(spec) {
    const allowedContext=[this.editor.state?.prompt??'',this.editor.state?.bible?.style??''].filter(Boolean).join('\n');
    return lintPromptSpec(spec,{allowedContext,sharedPrompt:this.editor.state?.prompt??''});
  }
  _syncWarningsBar(preNormalizedSpec=null) {
    if(!this._warningsEl)return;
    const video=this.editor.video?.();
    if(!this._isStructured(video)){
      this._warningsEl.hidden=true;
      if(this._warningsEl.firstChild)this._warningsEl.replaceChildren();
      this._warningsSig='';
      return;
    }
    const spec=preNormalizedSpec??normalizePromptSpec(video.prompt_spec);
    const warnings=this._specWarnings(spec);
    const sig=warnings.length?warnings.map(w=>`${w.code}|${w.shot??''}|${w.message}`).join('\n'):'';
    if(sig===this._warningsSig){
      this._warningsEl.hidden=!warnings.length;
      return;
    }
    this._warningsSig=sig;
    this._warningsEl.replaceChildren();
    if(!warnings.length){this._warningsEl.hidden=true;return;}
    this._warningsEl.hidden=false;
    for(const w of warnings) {
      const prefix=w.shot&&!w.message.startsWith(`Shot ${w.shot}`)?`Shot ${w.shot} · `:'';
      const pill=el('button','h3pf-warn-pill',`⚠ ${prefix}${w.message}`);
      pill.type='button';
      pill.dataset.code=w.code;
      pill.addEventListener('click',()=>this._jumpToWarning(w));
      this._warningsEl.append(pill);
    }
  }
  _hasRecordingCues() {
    return Boolean(this.editor.state?.dialogue?.cues?.length);
  }
  _canEditDialogue(video=this.editor.video?.()) {
    return Boolean(video)&&(video.dialogue==='manual'||!this._hasRecordingCues());
  }
  _isAdvancedOnlyPath(fieldPath) {
    if(!fieldPath)return false;
    return /^shots\[\d+\]\.(?:subject_state\.(?:gaze|expression|breathing|posture|hands)|action_chain\.(?:initial_state|trigger|displacement|contact_or_reaction|final_state)|environment_feedback\.|lighting\.(?:light_direction|colour_contrast|reflections|atmosphere|materials)|continuity\.)/.test(fieldPath);
  }
  _jumpToWarning(w) {
    const shot=w.shot||1;
    let tab='shots';
    let focusKey=null;
    if(w.code==='unbound_subject_ref'){tab='subject_definitions';}
    else if(w.code==='summary_camera_leak'||w.path==='summary'){tab='summary';focusKey='Summary';}
    else if(w.path==='style'){tab='shots';focusKey='Clip style';}
    else if(w.path?.startsWith('subject_definitions')){tab='subject_definitions';}
    else if(w.path?.startsWith('retention_analysis')){tab='retention_analysis';}
    else if(w.path?.endsWith('.style')){tab='shots';focusKey=`Shot ${shot} Style`;}
    else if(w.code==='camera_height_clash'){tab='detail_camera';focusKey=`Shot ${shot} Camera position`;}
    else if(w.code==='dof_focus_clash'){tab='detail_camera';focusKey=`Shot ${shot} Depth of field`;}
    else if(w.code==='static_camera_motion_clash'){tab='detail_camera';focusKey=`Shot ${shot} Camera movement`;}
    else if(w.code==='camera_axis_clash'){tab='detail_camera';focusKey=`Shot ${shot} Secondary movement`;}
    else if(w.path?.includes('.camera_chain.')||w.path?.includes('.composition.')){tab='detail_camera';}
    else if(w.path?.includes('.action_chain.')){
      const isBasicAction=w.path.endsWith('.action_chain.primary_action')||/\.action_chain\.additional_actions\[\d+\]$/.test(w.path);
      tab=isBasicAction&&!this.advanced?'shots':'detail_action';
    }
    else if(w.path?.includes('.lighting.')){tab='detail_lighting';}
    else if(w.path?.includes('.subject_state.')){tab=w.path.endsWith('.summary')?'shots':'detail_acting';}
    else if(w.path?.includes('.environment_feedback.')){tab='detail_effects';}
    else if(w.path?.includes('.continuity.')){tab='detail_continuity';}
    else if(w.path==='overall_soundscape'||w.path?.endsWith('.scene_sound')){tab='overall_soundscape';}
    else if(w.path==='non_diegetic_music'){tab='non_diegetic_music';}
    const video=this.editor.video?.();
    if(!video)return;
    this.section=tab;
    if(tab.startsWith('detail_')&&!this.advanced) {
      this.advancedPins.set(video.id,true);
    }
    this.render();
    const target=(w.code==='unbound_subject_ref'?this.controlsByPath.get('subject_definitions'):null)
      ||(w.path?this.controlsByPath.get(w.path):null)
      ||(focusKey?this.controls.get(focusKey):null);
    if(target) {
      target.scrollIntoView?.({block:'center'});
      target.focus?.();
    }
  }
  // As the Studio's Story Advanced: on while the clip has advanced details or after the user turns it on; off removes
  // them from the prompt, kept until it comes back on. A read-only Timeline only shows or hides them.
  toggleAdvanced(on,cues) {
    const video=this.editor.video(),id=video.id;
    if(this.editor.readOnly?.length){this.advancedPins.set(id,on);this.render();return;}
    if(this._usesSpecMode(video)) {
      if(!on&&!this.canLeave())return;
      if(this._isStructured(video)) {
        this.advancedPins.delete(id);
        if(Boolean(this._currentSpec(video).advanced)===Boolean(on)) {
          this.render();
          return;
        }
        this._mutateSpec(draft=>{draft.advanced=Boolean(on);},{structural:true,rerender:true});
      } else {
        if(on)this.advancedPins.set(id,true);
        else this.advancedPins.delete(id);
        this.render();
      }
      return;
    }
    if(on) {
      this.advancedPins.set(id,true);
      const kept=this.advancedKept.get(id);this.advancedKept.delete(id);
      if(kept)this.restoreAdvanced(video,kept);
      this.render();return;
    }
    if(!this.canLeave())return;
    let removedNames='';
    let stashedKept=null;
    if(cues.length) {
      removedNames=[...new Set(cues.map(({entry})=>SHOT_FIELDS.find(f=>f.key===entry.value.key).prefix.replace(' N','')))].join(', ');
      const source=video.prompt;
      const next=replacePromptRanges(source,cues.map(({entry})=>{
        const start=entry.range.start-(source[entry.range.start-1]==='\n'?1:0);
        return {start,end:entry.range.end,before:source.slice(start,entry.range.end),text:''};
      }));
      if(this.editor.applyPrompt(source,next,{structural:true})===false){this.message='This prompt is read-only or changed.';this.render();return;}
      stashedKept={before:source,after:next,cues:cues.map(({section,entry})=>({section,shot:entry.shot,value:entry.value}))};
      this.advancedKept.set(id,stashedKept);
      this.source=next;
    }
    this.advancedPins.delete(id);
    for(const slots of [this.effectSlots,this.actionSlots])for(const key of slots.keys())if(key.startsWith(id+':'))slots.delete(key);
    this.render();
    if(removedNames&&stashedKept) {
      this.editor.host?.showUndoToast?.(`Removed ${removedNames} from this clip's prompt`,{
        onUndo:()=>{
          this.advancedPins.set(id,true);
          this.advancedKept.set(id,stashedKept);
          if(typeof this.editor.host?.undo==='function') {
            this.editor.host.undo();
            const current=this.editor.video?.();
            if(current&&current.id===id)this.source=current.prompt;
          } else {
            const current=this.editor.video?.();
            if(current&&current.id===id)this.restoreAdvanced(current,stashedKept);
          }
          this.advancedPins.set(id,true);
          this.advancedKept.set(id,stashedKept);
          this.render();
        },
      });
    }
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
  destroy(){this._unbindPresetsOutsideClick?.();this._presetsOpen=false;this._presetsLoading=false;this._presetsError='';this._presetsErrorKind=null;this._savingPreset=false;this._presetsResource?.reset?.();this._presetsListSig='';this._tabsResizeObserver?.disconnect?.();this._tabsResizeObserver=null;this._sectionTabs?.destroy?.();this._sectionTabs=null;this._sectionTabsKey=null;this._resetPanel();this._shell=null;}
  dispose(){this.cameraPicker?.destroy?.();this.cameraPicker=null;this.assist.dispose();this.destroy();this._presetsResource?.destroy?.();}
  _resetPanel(){
    for(const mark of this.marks)mark.destroy();
    this.marks=[];
    if(this._shell?.panel){
      this._shell.panel.replaceChildren();
      this._shell.panel._h3pfPool=null;
      this._shell.panel._h3pfUsed=null;
    }
    this._panelKey=null;
  }
  _beginPool(container){
    if(!container._h3pfPool)container._h3pfPool=new Map();
    container._h3pfUsed=new Set();
    container._h3pfFieldIdx=0;
  }
  _acquire(container,key,createFn){
    if(!container._h3pfPool)container._h3pfPool=new Map();
    if(!container._h3pfUsed)container._h3pfUsed=new Set();
    container._h3pfUsed.add(key);
    let slot=container._h3pfPool.get(key);
    if(!slot){
      slot=createFn();
      container._h3pfPool.set(key,slot);
    }
    if(slot.node){
      slot.node.hidden=false;
      if(slot.node.parentNode!==container)container.append(slot.node);
    }
    return slot;
  }
  _endPool(container){
    if(!container?._h3pfPool||!container._h3pfUsed)return;
    for(const [k,slot] of container._h3pfPool.entries()){
      if(!container._h3pfUsed.has(k)&&slot.node&&slot.node.parentNode===container)slot.node.remove();
    }
  }
  _ensureShell(){
    if(this._shell)return this._shell;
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
    // In the fieldset's legend so a read-only Timeline, which disables the fieldset, can still browse sections, presets, and details.
    const legend=el('legend');
    const presetsBar=this._buildPresetsBar();
    const advanced=new SwitchSection('Advanced',{onToggle:on=>this.toggleAdvanced(on,this._lastCues)});
    advanced.body.hidden=true;advanced.head.dataset.key='Advanced';
    legend.append(presetsBar.root,advanced.root,tabsWrap);

    const triggerNotice=el('div','h3pf-trigger-notice');
    triggerNotice.setAttribute('role','note');
    triggerNotice.setAttribute('aria-label','Trigger words');
    triggerNotice.hidden=true;
    const triggerBadge=el('span','h3pf-trigger-badge','Trigger words');
    const triggerText=el('span','h3pf-trigger-text');
    const triggerLead=el('span','h3pf-trigger-lead');
    const triggerSource=el('strong','h3pf-trigger-source');
    const triggerTokensPrefix=el('span','h3pf-trigger-tokens-prefix');
    const triggerTokens=el('code','h3pf-trigger-tokens');
    const triggerTokensSuffix=el('span','h3pf-trigger-tokens-suffix');
    const triggerTail=el('span','h3pf-trigger-tail');
    triggerText.append(triggerLead,triggerSource,triggerTokensPrefix,triggerTokens,triggerTokensSuffix,triggerTail);
    triggerNotice.append(triggerBadge,triggerText);

    const legacyBanner=el('div','h3pf-legacy-banner');
    legacyBanner.hidden=true;
    const legacySpan=el('span',null,'Legacy raw text prompt');
    const convertBtn=button(PROMPT_MODE_LABELS.convertToStructured,()=>{
      this.editor.convertPromptToStructured({useAi:false}).catch(err=>this.draftMessage(formatUserError(err,'Could not convert prompt to Structured Prompt.')));
    });
    const aiBtn=button('Decompose with AI',()=>{
      aiBtn.disabled=true;
      this.editor.convertPromptToStructured({useAi:true})
        .catch(err=>this.draftMessage(formatUserError(err,'Could not decompose prompt with AI.')))
        .finally(()=>{aiBtn.disabled=Boolean(this.editor.readOnly?.length);});
    });
    legacyBanner.append(legacySpan,convertBtn,aiBtn);

    const noticeEl=el('div','h3pf-notice');
    noticeEl.hidden=true;
    const noticeText=el('span',null,'');
    const noticeDismiss=button('Dismiss',()=>{this._conversionNotice=null;this.render();});
    noticeEl.append(noticeText,noticeDismiss);

    const advPeekEl=el('div','h3pf-notice h3pf-adv-peek');
    advPeekEl.hidden=true;
    const advPeekText=el('span',null,'Advanced is off — previewing hidden fields (edits will not compile until enabled).');
    const advPeekEnableBtn=button('Enable Advanced',()=>this.toggleAdvanced(true,this._lastCues));
    const advPeekCloseBtn=button('Close preview',()=>{
      const v=this.editor.video?.();
      if(v)this.advancedPins.delete(v.id);
      this.render();
    });
    advPeekEl.append(advPeekText,advPeekEnableBtn,advPeekCloseBtn);

    this._warningsEl=el('div','h3pf-warnings');
    this._warningsEl.setAttribute('aria-label','Prompt warnings');
    this._warningsEl.hidden=true;

    this.note=el('p','h3pf-error','');this.note.setAttribute('role','status');
    this.discardButton=button('Discard draft',()=>this.discardDrafts());this.discardButton.hidden=true;

    const panel=el('div');panel.setAttribute('role','tabpanel');

    this.root.replaceChildren(legend,triggerNotice,legacyBanner,noticeEl,advPeekEl,this._warningsEl,this.note,this.discardButton,panel);
    if(typeof globalThis.ResizeObserver==='function') {
      this._tabsResizeObserver=new globalThis.ResizeObserver(syncTabScroll);
      this._tabsResizeObserver.observe(tabs);
    }
    this._shell={
      legend,presetsBar,advanced,tabsWrap,tabs,prevTabs,nextTabs,syncTabScroll,tabPool:new Map(),
      triggerNotice,triggerLead,triggerSource,triggerTokensPrefix,triggerTokens,triggerTokensSuffix,triggerTail,triggerSig:'',
      legacyBanner,convertBtn,aiBtn,noticeEl,noticeText,advPeekEl,panel,
    };
    return this._shell;
  }
  _presetFetch() {
    return this.editor?.host?.promptPresetFetch ?? null;
  }
  async _refreshPresets({force=false}={}) {
    if(this._presetsLoading)return;
    if(this._presetsLoaded&&!force)return;
    const fetchImpl=this._presetFetch();
    if(!fetchImpl){
      this._presetsResource.reset();
      this._presetsLoaded=true;
      this._presetsLoading=false;
      this._presetsError='';
      this._presetsErrorKind=null;
      this._renderPresetsPopover();
      return;
    }
    this._presetsLoading=true;
    this._presetsError='';
    this._presetsErrorKind=null;
    this._renderPresetsPopover();
    const pending=this._presetsResource.load(undefined,{force:true});
    const reqGen=this._presetsResource.generation;
    try {
      const data=await pending;
      if(!this._presetsResource.isCurrent(reqGen))return;
      if(this._presetsResource.status==='error') {
        this._presetsError=this._presetsResource.errorMessage||'Could not load workspace presets.';
        this._presetsErrorKind='load';
      } else {
        if(Array.isArray(data?.presets)) {
          this._presets=data.presets;
        }
        this._presetsLoaded=true;
        this._presetsError='';
        this._presetsErrorKind=null;
      }
    } finally {
      if(this._presetsResource.isCurrent(reqGen)) {
        this._presetsLoading=false;
        this._renderPresetsPopover();
      }
    }
  }
  _buildPresetsBar() {
    const root=el('div','h3pf-presets-bar');
    const trigger=el('button','h3pf-presets-trigger');
    trigger.type='button';
    trigger.setAttribute('aria-haspopup','dialog');
    trigger.setAttribute('aria-expanded','false');
    const triggerLabel=el('span','h3pf-presets-trigger-label','Presets');
    const triggerChevron=el('span','h3pf-presets-chevron','▾');
    triggerChevron.setAttribute('aria-hidden','true');
    trigger.append(triggerLabel,triggerChevron);
    trigger.addEventListener('click',()=>{
      if(this._presetsOpen&&this._presetsMode==='browse') {
        this._closePresetsPopover();
      } else {
        this._openPresetsPopover('browse');
      }
    });

    const saveBtn=button('Save as preset',()=>{
      if(this.editor?.readOnly?.length)return;
      if(this._presetsOpen&&this._presetsMode==='save') {
        this._closePresetsPopover();
      } else {
        this._openPresetsPopover('save');
      }
    });
    saveBtn.classList.add('h3pf-presets-save-btn');
    saveBtn.title='Save active style, lighting, framing, and camera settings as a reusable workspace preset';

    const popover=el('div','h3pf-presets-popover');
    popover.setAttribute('role','dialog');
    popover.setAttribute('aria-label','Prompt presets');
    popover.hidden=true;
    root.addEventListener('keydown',event=>{
      if(this._presetsOpen&&event.key==='Escape'){
        event.preventDefault?.();
        event.stopPropagation?.();
        this._closePresetsPopover();
        trigger.focus?.();
      }
    });

    const browseWrap=el('div','h3pf-presets-browse');
    const searchInput=el('input','h3pf-presets-search');
    searchInput.type='text';
    searchInput.placeholder='Search presets...';
    searchInput.setAttribute('aria-label','Search presets');
    searchInput.addEventListener('input',()=>{
      this._presetsQuery=searchInput.value;
      this._renderPresetsList();
    });

    const scopeTabs=el('div','h3pf-presets-tabs');
    const scopeBtns=new Map();
    for(const [scopeKey,scopeLabel] of [['all','All'],['workspace','Workspace'],['builtin','Built-in']]) {
      const tabBtn=el('button','h3pf-presets-tab',scopeLabel);
      tabBtn.type='button';
      tabBtn.dataset.scope=scopeKey;
      tabBtn.setAttribute('aria-pressed',scopeKey==='all'?'true':'false');
      tabBtn.addEventListener('click',()=>{
        this._presetsScope=scopeKey;
        this._renderPresetsPopover();
      });
      scopeBtns.set(scopeKey,tabBtn);
      scopeTabs.append(tabBtn);
    }

    const listEl=el('div','h3pf-presets-list');
    browseWrap.append(searchInput,scopeTabs,listEl);

    const saveForm=el('div','h3pf-preset-save-form');
    saveForm.hidden=true;
    const titleLabel=el('label',null,'Preset name');
    const titleInput=el('input');
    titleInput.type='text';
    titleInput.placeholder='e.g. Warm Golden Hour';
    titleInput.setAttribute('aria-label','Preset name');
    titleLabel.append(titleInput);

    const catLabel=el('label',null,'Category');
    const catSelect=el('select');
    catSelect.setAttribute('aria-label','Preset category');
    for(const cat of PRESET_CATEGORIES) {
      const opt=el('option',null,cat.label);
      opt.value=cat.value;
      catSelect.append(opt);
    }
    catLabel.append(catSelect);

    const descLabel=el('label',null,'Description (optional)');
    const descInput=el('input');
    descInput.type='text';
    descInput.placeholder='Short note about this look';
    descInput.setAttribute('aria-label','Preset description');
    descLabel.append(descInput);

    const checksWrap=el('div','h3pf-preset-checks');
    const groupChecks=new Map();
    for(const [gKey,gLabel] of [['style','Style'],['lighting','Lighting'],['camera_chain','Camera'],['composition','Framing']]) {
      const lbl=el('label');
      const chk=el('input');
      chk.type='checkbox';
      chk.checked=true;
      lbl.append(chk,el('span',null,gLabel));
      groupChecks.set(gKey,chk);
      checksWrap.append(lbl);
    }

    const saveStatus=el('p','h3pf-preset-status','');
    saveStatus.setAttribute('role','status');
    saveStatus.hidden=true;

    const saveActions=el('div','h3pf-preset-save-actions');
    const cancelSaveBtn=button('Cancel',()=>this._closePresetsPopover());
    const confirmSaveBtn=button('Save preset',()=>this._handleSavePreset());
    confirmSaveBtn.classList.add('h3ct-primary');
    saveActions.append(cancelSaveBtn,confirmSaveBtn);
    saveForm.append(titleLabel,catLabel,descLabel,checksWrap,saveStatus,saveActions);

    const statusEl=el('p','h3pf-preset-status','');
    statusEl.hidden=true;

    popover.append(browseWrap,saveForm,statusEl);
    root.append(trigger,saveBtn,popover);
    return {
      root,trigger,triggerLabel,saveBtn,popover,browseWrap,searchInput,scopeBtns,listEl,
      saveForm,titleInput,catSelect,descInput,groupChecks,saveStatus,confirmSaveBtn,cancelSaveBtn,statusEl,
    };
  }
  _bindPresetsOutsideClick() {
    if(this._presetsOutsideHandler||typeof document==='undefined'||typeof document.addEventListener!=='function')return;
    this._presetsOutsideHandler=(event)=>{
      if(!this._presetsOpen)return;
      const bar=this._shell?.presetsBar;
      if(!bar?.root)return;
      if(typeof bar.root.contains==='function'&&bar.root.contains(event?.target))return;
      this._closePresetsPopover();
    };
    document.addEventListener('pointerdown',this._presetsOutsideHandler,true);
  }
  _unbindPresetsOutsideClick() {
    if(!this._presetsOutsideHandler)return;
    if(typeof document!=='undefined'&&typeof document.removeEventListener==='function') {
      document.removeEventListener('pointerdown',this._presetsOutsideHandler,true);
    }
    this._presetsOutsideHandler=null;
  }
  _openPresetsPopover(mode='browse') {
    this._presetsOpen=true;
    this._presetsMode=mode;
    this._presetsError='';
    this._presetsErrorKind=null;
    this._bindPresetsOutsideClick();
    if(mode==='save') {
      const bar=this._shell?.presetsBar;
      const video=this.editor.video?.();
      const extracted=extractPresetFieldsFromClip(video,{shotIndex:0,tags:this.tags()});
      if(bar) {
        bar.titleInput.value='';
        bar.descInput.value='';
        bar.catSelect.value='look';
        const hasAny=Object.keys(extracted).length>0;
        for(const [gKey,chk] of bar.groupChecks.entries()) {
          chk.checked=hasAny?Boolean(extracted[gKey]):true;
        }
        bar.saveStatus.setAttribute('role','status');
        setText(bar.saveStatus,'');
        bar.saveStatus.hidden=true;
      }
    }
    this._refreshPresets({force:mode==='browse'});
    this._renderPresetsPopover();
    if(mode==='save') this._shell?.presetsBar?.titleInput?.focus?.();
    else this._shell?.presetsBar?.searchInput?.focus?.();
  }
  _closePresetsPopover() {
    this._presetsOpen=false;
    this._presetsError='';
    this._presetsErrorKind=null;
    this._unbindPresetsOutsideClick();
    this._renderPresetsPopover();
  }
  _renderPresetsPopover() {
    const bar=this._shell?.presetsBar;
    if(!bar)return;
    const readOnly=Boolean(this.editor?.readOnly?.length);
    setText(bar.triggerLabel,this._lastPresetTitle?`Presets: ${this._lastPresetTitle}`:'Presets');
    bar.trigger.setAttribute('aria-expanded',String(this._presetsOpen));
    bar.saveBtn.disabled=readOnly;
    bar.popover.hidden=!this._presetsOpen;
    if(!this._presetsOpen)return;

    const isSave=this._presetsMode==='save'&&!readOnly;
    bar.browseWrap.hidden=isSave;
    bar.saveForm.hidden=!isSave;
    bar.confirmSaveBtn.disabled=readOnly||Boolean(this._savingPreset);
    if(!isSave&&this._presetsLoading) {
      renderAsyncStatus(bar.statusEl,{message:'Loading presets…',showRetry:false});
    } else if(!isSave&&this._presetsError) {
      const isLoadError=this._presetsErrorKind==='load'&&this._presetsResource.status==='error';
      renderAsyncStatus(bar.statusEl,{
        message:this._presetsError,
        showRetry:isLoadError,
        role:this._presetsErrorKind==='delete'?'alert':'status',
        onRetry:isLoadError?()=>this._refreshPresets({force:true}):null,
      });
    } else {
      renderAsyncStatus(bar.statusEl,{message:''});
    }

    for(const [scopeKey,tabBtn] of bar.scopeBtns.entries()) {
      tabBtn.setAttribute('aria-pressed',scopeKey===this._presetsScope?'true':'false');
    }
    if(!isSave)this._renderPresetsList();
  }
  _renderPresetsList() {
    const bar=this._shell?.presetsBar;
    if(!bar)return;
    const readOnly=Boolean(this.editor?.readOnly?.length);
    const items=filterPresets(this._presets,{q:this._presetsQuery,scope:this._presetsScope});
    const deletingIds=[...this._deletingPresetIds].sort();
    const sig=JSON.stringify([
      readOnly,
      Boolean(this._presetsLoading),
      deletingIds,
      items.map(p=>[p.id,p.title,p.description??'',Boolean(p.builtin),p.updated??0,p.fields??null,presetFieldBadges(p.fields)]),
    ]);
    if(sig===this._presetsListSig&&(bar.listEl.childNodes?.length??0)>0)return;
    this._presetsListSig=sig;
    bar.listEl.replaceChildren();
    if(this._presetsLoading&&!items.length) {
      const loadingEl=el('p','h3pf-preset-empty h3pf-preset-loading','Loading presets…');
      loadingEl.setAttribute('aria-hidden','true');
      bar.listEl.append(loadingEl);
      return;
    }
    if(!items.length) {
      bar.listEl.append(el('p','h3pf-preset-empty','No matching presets.'));
      return;
    }
    for(const preset of items) {
      const row=el('div','h3pf-preset-row');
      row.dataset.presetId=preset.id;
      const info=el('div','h3pf-preset-info');
      const titleEl=el('span','h3pf-preset-title',preset.title);
      if(preset.description)titleEl.title=preset.description;
      const badgeEl=el('span','h3pf-preset-badge',presetFieldBadges(preset.fields));
      info.append(titleEl,badgeEl);

      const presetId=preset.id;
      const livePreset=()=>this._presets.find(p=>p.id===presetId)||preset;
      const actions=el('div','h3pf-preset-actions');
      const applyBtn=button('Apply',()=>this.applyPreset(livePreset()));
      applyBtn.disabled=readOnly;
      applyBtn.title=readOnly?'Timeline is read-only':`Apply "${preset.title}" look fields to this clip`;
      actions.append(applyBtn);

      if(!preset.builtin) {
        const deleting=this._deletingPresetIds.has(presetId);
        const delBtn=button(deleting?'Deleting…':'Delete',()=>this._handleDeletePreset(livePreset(),delBtn));
        delBtn.disabled=readOnly||deleting;
        if(deleting)delBtn.setAttribute('aria-busy','true');
        delBtn.title=readOnly?'Timeline is read-only':`Delete workspace preset "${preset.title}"`;
        actions.append(delBtn);
      }
      row.append(info,actions);
      bar.listEl.append(row);
    }
  }
  applyPreset(preset,{shotIndex=0}={}) {
    const video=this.editor.video?.();
    if(!video||this.editor.readOnly?.length||!preset)return false;
    if(!this.canLeave())return false;
    let ok=false;
    if(this._usesSpecMode(video)) {
      const nextSpec=applyPresetToSpec(this._currentSpec(video),preset,{shotIndex});
      ok=this._commitSpec(nextSpec,{structural:true})!==false;
    } else {
      const source=String(video.prompt??'');
      const nextText=applyPresetToLegacyPrompt(source,preset,{shot:shotIndex+1,tags:this.tags()});
      if(typeof this.editor.applyPrompt==='function') {
        ok=this.editor.applyPrompt(source,nextText,{structural:true})!==false;
      } else {
        video.prompt=nextText;
        this.editor.host?.undoStep?.();
        this.editor.commit?.();
        this.editor.host?.undoStep?.();
        ok=true;
      }
    }
    if(ok) {
      this._lastPresetTitle=preset.title||'';
      this._presetsOpen=false;
      this._presetsError='';
      this._presetsErrorKind=null;
      this._unbindPresetsOutsideClick();
      this.render();
    }
    return ok;
  }
  async _handleSavePreset() {
    const bar=this._shell?.presetsBar;
    const video=this.editor.video?.();
    if(!bar||!video||this.editor.readOnly?.length||this._savingPreset)return false;
    const title=bar.titleInput.value.trim();
    if(!title) {
      bar.saveStatus.setAttribute('role','alert');
      setText(bar.saveStatus,'Enter a preset name.');
      bar.saveStatus.hidden=false;
      bar.titleInput.focus?.();
      return false;
    }
    const include=[...bar.groupChecks.entries()].filter(([,chk])=>chk.checked).map(([k])=>k);
    const fields=extractPresetFieldsFromClip(video,{shotIndex:0,tags:this.tags(),include});
    if(!Object.keys(fields).length) {
      bar.saveStatus.setAttribute('role','alert');
      setText(bar.saveStatus,'Fill in at least one selected Style, Lighting, Camera, or Framing field on this clip first.');
      bar.saveStatus.hidden=false;
      return false;
    }
    const category=bar.catSelect.value||'look';
    const description=bar.descInput.value.trim();
    this._savingPreset=true;
    bar.confirmSaveBtn.disabled=true;
    bar.confirmSaveBtn.setAttribute?.('aria-busy','true');
    bar.saveStatus.setAttribute('role','status');
    setText(bar.saveStatus,'');
    bar.saveStatus.hidden=true;
    try {
      const data=await savePromptPreset(this._presetFetch(),{title,category,description,fields});
      const saved=data?.preset;
      if(saved) {
        this._presets=[saved,...this._presets.filter(p=>p.id!==saved.id)];
        this._lastPresetTitle=saved.title;
      }
      this._presetsMode='browse';
      this._presetsScope='all';
      this._presetsError='';
      this._presetsErrorKind=null;
      this._renderPresetsPopover();
      return true;
    } catch (err) {
      bar.saveStatus.setAttribute('role','alert');
      setText(bar.saveStatus,formatUserError(err,'Could not save prompt preset.'));
      bar.saveStatus.hidden=false;
      return false;
    } finally {
      this._savingPreset=false;
      bar.confirmSaveBtn.removeAttribute?.('aria-busy');
      bar.confirmSaveBtn.disabled=Boolean(this.editor?.readOnly?.length);
    }
  }
  async _handleDeletePreset(preset,buttonEl=null) {
    if(!preset||preset.builtin||this.editor.readOnly?.length||this._deletingPresetIds.has(preset.id))return false;
    return runAsyncAction({button:buttonEl,busyLabel:'Deleting…'},async ()=>{
      this._deletingPresetIds.add(preset.id);
      try {
        await deletePromptPreset(this._presetFetch(),preset.id);
        this._presets=this._presets.filter(p=>p.id!==preset.id);
        if(this._lastPresetTitle===preset.title)this._lastPresetTitle='';
        this._presetsError='';
        this._presetsErrorKind=null;
        return true;
      } catch (err) {
        this._presetsError=formatUserError(err,'Could not delete prompt preset.');
        this._presetsErrorKind='delete';
        return false;
      } finally {
        this._deletingPresetIds.delete(preset.id);
        this._renderPresetsPopover();
      }
    });
  }
  syncTriggerWords() {
    if(!this._shell)return false;
    const shell=this._shell;
    const formatted=formatTriggerWordsNotice(this.editor?.host?.triggerWordsInfo?.());
    if(!formatted.visible) {
      shell.triggerNotice.hidden=true;
      shell.triggerSig='hidden';
      return false;
    }
    shell.triggerNotice.hidden=false;
    if(shell.triggerSig!==formatted.signature) {
      shell.triggerSig=formatted.signature;
      setText(shell.triggerLead,formatted.lead);
      setText(shell.triggerSource,formatted.sourceTitle);
      shell.triggerSource.hidden=!formatted.sourceTitle;
      setText(shell.triggerTokensPrefix,formatted.tokensPrefix);
      setText(shell.triggerTokens,formatted.tokens);
      shell.triggerTokens.hidden=!formatted.tokens;
      setText(shell.triggerTokensSuffix,formatted.tokensSuffix);
      setText(shell.triggerTail,formatted.tail);
    }
    return true;
  }
  focusSubject(label){this.section='subject_definitions';this.editor.setTab?.('prompt');this.render();this.controls.get(`${label} description`)?.focus?.();}
  field(parent,label,value,onChange,{options=null,multiple=false,area=false,suggestions=null,assist=null,actions=null,poolKey=null}={}) {
    if(this._pooling&&parent._h3pfPool&&(!assist||!this.assist.canAssist())) {
      const key=poolKey??`f:${options?'sel':area?'area':'inp'}:${multiple?'m':'s'}:${parent._h3pfFieldIdx++}`;
      const slot=this._acquire(parent,key,()=>{
        const wrap=el('div','h3pf-field'),labelRow=el('div','h3pf-label-row'),name=el('label',null,label);
        const input=el(options?'select':area?'textarea':'input',options?'h3ct-select':'h3ct-text');
        input.id=`h3pf-${this.serial}-${++ids}`;
        name.htmlFor=input.id;name.setAttribute('for',input.id);labelRow.append(name);
        const actionsBar=el('div','h3pf-row-actions');actionsBar.hidden=true;labelRow.append(actionsBar);
        if(options)input.multiple=multiple;
        if(area)input.rows=3;
        const entry={node:wrap,wrap,labelRow,name,actionsBar,input,mark:null,datalist:null,onChange,options,optSig:'',sugSig:'',actSig:''};
        input.addEventListener(options?'change':'input',()=>{
          const curOpts=entry.options;
          entry.onChange?.(multiple?[...input.options].filter(o=>o.selected)
            .map(o=>curOpts.map(item=>Array.isArray(item)?item[0]:item).find(k=>String(k)===o.value)):input.value);
        });
        wrap.append(labelRow);
        const inputWrap=el('div','h3pf-input-wrap');
        if(area&&this.editor.mentionHooks){entry.mark=new MentionLayer(input,this.editor.mentionHooks());this.marks.push(entry.mark);inputWrap.append(entry.mark.root);}
        else inputWrap.append(input);
        wrap.append(inputWrap);
        input.addEventListener('focus',()=>{this.editor.activePromptEl=input;});
        return entry;
      });
      slot.onChange=onChange;
      slot.options=options;
      setText(slot.name,label);
      if(slot.input.getAttribute('aria-label')!==label)slot.input.setAttribute('aria-label',label);
      slot.input.dataset.key=label;
      if(actions?.length){
        slot.actionsBar.hidden=false;
        const sameLen=slot.actionsBar.childNodes.length===actions.length;
        const sameLabels=sameLen&&actions.every((b,i)=>slot.actionsBar.childNodes[i]?.getAttribute?.('aria-label')===b.getAttribute?.('aria-label'));
        if(!sameLabels) {
          slot.actionsBar.replaceChildren(...actions);
        } else {
          actions.forEach((b,i)=>{
            const cur=slot.actionsBar.childNodes[i];
            cur.disabled=b.disabled;
            if(b._h3pfAction)cur._h3pfAction=b._h3pfAction;
          });
        }
      } else {
        slot.actionsBar.hidden=true;
      }
      if(options) {
        const fullOpts=multiple?options:[['','Choose…'],...options];
        const optSig=fullOpts.map(item=>Array.isArray(item)?`${item[0]}\0${item[1]}`:`${item}\0${item}`).join('\n');
        if(slot.optSig!==optSig) {
          slot.optSig=optSig;
          slot.input.replaceChildren(...fullOpts.map(item=>{
            const [k,title]=Array.isArray(item)?item:[item,item];
            const o=el('option',null,title);o.value=String(k);return o;
          }));
        }
        if(multiple) {
          const vals=value??[];
          for(const o of slot.input.options){
            const matched=fullOpts.map(item=>Array.isArray(item)?item[0]:item).find(k=>String(k)===o.value);
            o.selected=vals.includes(matched);
          }
        } else {
          const strVal=String(value??'');
          if(slot.input.value!==strVal)slot.input.value=strVal;
        }
      } else {
        const strVal=String(value??'');
        if(slot.input.value!==strVal)slot.input.value=strVal;
      }
      if(suggestions) {
        const sugSig=suggestions.join('\n');
        if(!slot.datalist) {
          slot.datalist=el('datalist');slot.datalist.id=slot.input.id+'-options';
          slot.input.setAttribute('list',slot.datalist.id);
          if(typeof slot.wrap.insertBefore==='function')slot.wrap.insertBefore(slot.datalist,slot.wrap.lastChild);
          else slot.wrap.replaceChildren(slot.labelRow,slot.datalist,slot.wrap.lastChild);
        }
        if(slot.sugSig!==sugSig) {
          slot.sugSig=sugSig;
          slot.datalist.replaceChildren(...suggestions.map(s=>{const o=el('option');o.value=s;return o;}));
        }
      } else if(slot.datalist) {
        slot.input.removeAttribute('list');
      }
      slot.mark?.render();
      this.controls.set(label,slot.input);
      return slot.input;
    }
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
    let mark=null;
    if(area&&this.editor.mentionHooks){mark=new MentionLayer(input,this.editor.mentionHooks());this.marks.push(mark);inputWrap.append(mark.root);}
    else inputWrap.append(input);
    wrap.append(inputWrap);
    input.addEventListener('focus',()=>{this.editor.activePromptEl=input;});
    if(assist)this.assist.attach(wrap,labelRow,input,assist,inputWrap);
    parent.append(wrap);
    mark?.render();
    this.controls.set(label,input);return input;
  }
  edit(section,index,key,kind,patch,newShot=null,{structural=false}={}) {
    const source=this.editor.video().prompt;
    if(source!==this.source||this.drafts.get(key)?.source&&this.drafts.get(key).source!==source){this.draftMessage('The prompt changed. Discard this draft before editing.');return;}
    const parsed=readPromptFields(source,{tags:this.tags()});
    const entry=index==null?null:parsed.sections.filter(s=>s.key===section).flatMap(s=>s.entries)[index];
    const base=this.drafts.get(key)?.value??entry?.value??this.newRows.find(r=>r.key===key)?.value??{};
    const value=patch===null?null:{...base,...(typeof patch==='function'?patch(base):patch)};
    try {
      const video=this.editor.video();
      if(kind==='dialogue'&&!this._canEditDialogue(video))throw new Error('Switch to Typed in the prompt before editing manual dialogue.');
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
      const prevDialogue=video.dialogue;
      if(kind==='dialogue'&&video.dialogue!=='manual')video.dialogue='manual';
      if(this.editor.applyPrompt(source,next,{structural:structural||index==null||value===null||removedCue})===false){video.dialogue=prevDialogue;throw new Error('This prompt is read-only or changed.');}
      this.source=next;this.drafts.delete(key);this.message='';
      if(index==null||value===null||removedCue){this.newRows=this.newRows.filter(r=>r.key!==key);this.render();}
      else {const note=this.note; if(note)setText(note,'');}
    } catch(error){this.drafts.set(key,{value,source});this.draftMessage(error.message);}
  }
  draftMessage(message) {
    this.message=message;if(this.note)setText(this.note,message);
    if(this.discardButton)this.discardButton.hidden=!this.hasDrafts();
  }
  applyShot(change,key='shot:new') {
    const editor=this.editor,video=editor.video(),source=video.prompt;
    if(editor.readOnly?.length)return;
    if(this._usesSpecMode(video)) {
      try {
        const layerId=editor.pickedLayer?.()?.id??null;
        const working=structuredClone(editor.state);
        if(!this._isStructured(video)) {
          const wTarget=layerId?working.boxes[editor.selected].layers?.find(v=>v.id===layerId):working.boxes[editor.selected];
          if(wTarget) {
            wTarget.prompt_spec=this._currentSpec(video);
            wTarget.prompt=compilePromptSpec(wTarget.prompt_spec);
          }
        }
        const trial=editPromptShot(working,editor.selected,change,editor.host.context(),layerId);
        const next=layerId?trial.boxes[editor.selected].layers.find(v=>v.id===video.id):trial.boxes[editor.selected];
        const previews=video.previews;
        this.drafts.delete(key);this.newShot=false;this.message='';
        video.previews=next.previews;
        if(this._commitSpec(next.prompt_spec,{structural:true})===false){video.previews=previews;throw new Error('The prompt is read-only or changed.');}
        this.source=video.prompt;
        this.render();
      } catch(error){this.draftMessage(error.message);}
      return;
    }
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
    let promotedDialogue = false;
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
          if (!this._canEditDialogue(video)) throw new Error('Switch to Typed in the prompt before editing manual dialogue.');
          if (video.dialogue !== 'manual') promotedDialogue = true;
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
    const prevDialogue = video.dialogue;
    if (promotedDialogue) video.dialogue = 'manual';
    if (editor.applyPrompt(source, next, {structural: true}) === false) {
      video.dialogue = prevDialogue;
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
    const pooled=this._pooling&&Boolean(parent._h3pfPool);
    if(pooled) {
      const carrySlot=this._acquire(parent,'carry-hint',()=>({node:el('p','h3ct-hint','')}));
      carrySlot.node.hidden=!timing.carry;
      if(timing.carry)setText(carrySlot.node,`Times are in this clip’s playback. H3’s prompt also includes ${(timing.carry/24).toFixed(3)} s of replay.`);
      const showDlg=editor.video().dialogue!=='manual'&&this._hasRecordingCues();
      if(showDlg) {
        this._acquire(parent,'dlg-hint',()=>({node:el('p','h3ct-hint','Dialogue comes from recording cues. Choose Typed in the prompt to add or edit manual dialogue.')}));
        this._acquire(parent,'dlg-btn',()=>{
          const b=button('Use typed dialogue',()=>{if(!this.canLeave()||this.editor.readOnly?.length)return;this.editor.host.undoStep?.();this.editor.video().dialogue='manual';this.editor.commit();this.editor.host.undoStep?.();this.render();});
          return {node:b};
        });
      }
    } else {
      if(timing.carry)parent.append(el('p','h3ct-hint',`Times are in this clip’s playback. H3’s prompt also includes ${(timing.carry/24).toFixed(3)} s of replay.`));
      if(editor.video().dialogue!=='manual'&&this._hasRecordingCues()) {
        parent.append(el('p','h3ct-hint','Dialogue comes from recording cues. Choose Typed in the prompt to add or edit manual dialogue.'));
        parent.append(button('Use typed dialogue',()=>{if(!this.canLeave()||editor.readOnly?.length)return;editor.host.undoStep?.();editor.video().dialogue='manual';editor.commit();editor.host.undoStep?.();this.render();}));
      }
    }
    for(const entry of entries.filter(e=>e.shot===null))this.row(parent,this.section,entry,entries.indexOf(entry),this.section+':'+entries.indexOf(entry));
    for(const shot of timing.shots) {
      let row,head,delBtn=null;
      if(pooled) {
        const shotSlot=this._acquire(parent,`shot:${shot.number}`,()=>{
          const sec=el('section','h3pf-row');
          const h=el('div','h3pf-row-head');
          const st=el('strong',null,`Shot ${shot.number}`);
          const del=this._trashAction(`Delete Shot ${shot.number}`,()=>{});
          h.append(st,del);sec.append(h);
          return {node:sec,head:h,title:st,del};
        });
        row=shotSlot.node;head=shotSlot.head;delBtn=shotSlot.del;
        row.setAttribute('aria-label',`Shot ${shot.number}`);
        setText(shotSlot.title,`Shot ${shot.number}`);
        delBtn._h3pfAction=()=>this.applyShot({kind:'remove',shot:shot.number},'shot-remove:'+shot.number);
        delBtn.disabled=Boolean(this.editor.readOnly?.length);
        this._beginPool(row);
      } else {
        row=el('section','h3pf-row');row.setAttribute('aria-label',`Shot ${shot.number}`);
        head=el('div','h3pf-row-head');head.append(el('strong',null,`Shot ${shot.number}`));row.append(head);parent.append(row);
      }
      const shotFields=[];
      if(shot.number!==1) {
        const key='shot-start:'+shot.number,draft=this.drafts.get(key);
        const input=this.field(row,`Shot ${shot.number} start (seconds)`,draft?.text??shot.seconds??'',text=>{
          this.drafts.set(key,{text,source:this.source});this.draftMessage('Start not applied yet. Leave the field or press Apply start to apply it.');
        },{poolKey:`shot-start:${shot.number}`});
        input.type='number';input.min='0';input.max=String(timing.duration);input.step='0.001';input.disabled=shot.seconds!==null&&shot.seconds<0;
        const apply=()=>this.applyShot({kind:'set-start',shot:shot.number,seconds:input.value.trim()===''?NaN:Number(input.value)},key);
        if(pooled) {
          input._h3pfApply=apply;
          if(!input._h3pfStartBound) {
            input._h3pfStartBound=true;
            input.addEventListener('change',()=>input._h3pfApply?.());
            input.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();input._h3pfApply?.();}});
          }
          const applySlot=this._acquire(row,`apply-start:${shot.number}`,()=>{
            const b=button('Apply start',()=>input._h3pfApply?.());
            return {node:b};
          });
          const probSlot=this._acquire(row,`shot-prob:${shot.number}`,()=>({node:el('p','h3ct-hint','')}));
          probSlot.node.hidden=!shot.problem;
          if(shot.problem)setText(probSlot.node,shot.problem);
        } else {
          input.addEventListener('change',apply);input.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();apply();}});
          row.append(button('Apply start',apply));
          if(shot.problem)row.append(el('p','h3ct-hint',shot.problem));
        }
        this.field(row,`Shot ${shot.number} change`,shot.cut===null?'custom':shot.cut?'cut':'continue',value=>{
          if(value!=='custom')this.applyShot({kind:'set-cut',shot:shot.number,cut:value==='cut'},'shot-change:'+shot.number);
        },{options:[['cut','Cut'],['continue','Continue without a cut'],['custom','Existing wording']],poolKey:`shot-change:${shot.number}`});
      }
      const index=entries.findIndex(e=>e.kind==='narrative'&&e.shot===shot.number);
      if(index>=0) {
        const entry=entries[index],body=entry.value.text.replace(/^At \d+:[0-5]\d\.\d{3},\s*/i,'');
        const label=`Shot ${shot.number} description`;
        const fieldId=`${editor.video().id}:${this.section}:shot-${shot.number}:shot_description`;
        const inp=this.field(row,label,body,text=>this.edit(this.section,index,this.section+':'+index,'narrative',{text}),{area:true,poolKey:`shot-desc:${shot.number}`,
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
      if(pooled) this._endPool(row);
      else head.append(this._trashAction(`Delete Shot ${shot.number}`,()=>this.applyShot({kind:'remove',shot:shot.number},'shot-remove:'+shot.number)));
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
    if(pooled) {
      const addSlot=this._acquire(parent,'add-shot',()=>{
        const b=button('Add shot',()=>addSlot.onClick?.());
        return {node:b,onClick:null};
      });
      addSlot.onClick=()=>{
        if(!this.canLeave())return;
        if(!timing.shots.length)return this.applyShot({kind:'append',seconds:0,text:''});
        this.newShot=true;this.drafts.set('shot:new',{text:''});this.render();
      };
    } else {
      parent.append(button('Add shot',()=>{
        if(!this.canLeave())return;
        if(!timing.shots.length)return this.applyShot({kind:'append',seconds:0,text:''});
        this.newShot=true;this.drafts.set('shot:new',{text:''});this.render();
      }));
    }
  }
  _shotCameraCues(section,shot) {
    const video=this.editor.video?.();
    if(this._usesSpecMode(video)) {
      const spec=this._currentSpec(video);
      const s=spec.shots.find(item=>item.number===shot)??spec.shots[0];
      if(!s)return {};
      const title=(v)=>v?v[0].toUpperCase()+v.slice(1):'';
      const cues={};
      if(s.composition.shot_size)cues.shot_size=s.composition.shot_size;
      if(s.composition.framing)cues.composition=s.composition.framing;
      if(s.camera_chain.position)cues.camera_position=s.camera_chain.position;
      if(s.camera_chain.movement)cues.camera_movement=s.camera_chain.movement;
      if(s.camera_chain.direction)cues.camera_direction=s.camera_chain.direction;
      if(s.camera_chain.secondary_movement)cues.camera_secondary_movement=s.camera_chain.secondary_movement;
      if(s.camera_chain.secondary_direction)cues.camera_secondary_direction=s.camera_chain.secondary_direction;
      if(s.camera_chain.speed)cues.camera_speed=title(s.camera_chain.speed);
      if(s.camera_chain.amplitude)cues.camera_amplitude=title(s.camera_chain.amplitude);
      if(s.camera_chain.subject_followed)cues.camera_subject=s.camera_chain.subject_followed;
      if(s.camera_chain.focus)cues.focus=s.camera_chain.focus;
      if(s.camera_chain.depth_of_field)cues.depth_of_field=s.camera_chain.depth_of_field;
      return cues;
    }
    const parsed=readPromptFields(video?.prompt??'',{tags:this.tags()});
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
  _applyStructuredCameraPatch(shot,patch,selection=null,{clear=false,ctx=null}={}) {
    const video=this.editor.video?.();
    if(!video||this.editor.readOnly?.length)return {ok:false,error:'This prompt is read-only or changed.'};
    if(ctx&&(video.id!==ctx.videoId||JSON.stringify(video.prompt_spec??null)!==ctx.openedSpecJson)) {
      return {ok:false,error:'The prompt changed. Close and reopen the camera picker before applying.'};
    }
    this.editor.flushTyping?.();
    const ok=this._mutateSpec(draft=>{
      const target=draft.shots.find(s=>s.number===shot)??draft.shots[0];
      if(!target)return;
      if(clear) {
        target.composition={framing_id:'',shot_size:'',framing:''};
        target.camera_chain={
          ...target.camera_chain,
          movement_id:'',variant_id:'',position:'',movement:'',direction:'',speed:'',amplitude:'',
          secondary_movement_id:'',secondary_variant_id:'',secondary_movement:'',secondary_direction:'',
          depth_of_field:'',
        };
        return;
      }
      const moveTouched=selection?selection.movementTouched!==false:true;
      if(selection) {
        target.composition.framing_id=selection.framingId||'';
      }
      if(Object.hasOwn(patch,'shot_size'))target.composition.shot_size=String(patch.shot_size??'');
      if(Object.hasOwn(patch,'composition'))target.composition.framing=String(patch.composition??'');
      if(Object.hasOwn(patch,'camera_position'))target.camera_chain.position=String(patch.camera_position??'');
      if(Object.hasOwn(patch,'depth_of_field'))target.camera_chain.depth_of_field=String(patch.depth_of_field??'');
      if(moveTouched) {
        if(selection) {
          target.camera_chain.movement_id=selection.movementId||'';
          target.camera_chain.variant_id=selection.variantId||'';
          target.camera_chain.secondary_movement_id=selection.secondaryMovementId||'';
          target.camera_chain.secondary_variant_id=selection.secondaryVariantId||'';
        }
        if(Object.hasOwn(patch,'camera_movement'))target.camera_chain.movement=String(patch.camera_movement??'');
        if(Object.hasOwn(patch,'camera_direction'))target.camera_chain.direction=String(patch.camera_direction??'');
        if(Object.hasOwn(patch,'camera_speed'))target.camera_chain.speed=String(patch.camera_speed??'').trim().toLowerCase();
        if(Object.hasOwn(patch,'camera_amplitude'))target.camera_chain.amplitude=String(patch.camera_amplitude??'').trim().toLowerCase();
        if(Object.hasOwn(patch,'camera_secondary_movement'))target.camera_chain.secondary_movement=String(patch.camera_secondary_movement??'');
        if(Object.hasOwn(patch,'camera_secondary_direction'))target.camera_chain.secondary_direction=String(patch.camera_secondary_direction??'');
        if(selection?.movementId==='move-static') {
          target.camera_chain.direction='';
          target.camera_chain.speed='';
          target.camera_chain.amplitude='';
          target.camera_chain.secondary_movement_id='';
          target.camera_chain.secondary_variant_id='';
          target.camera_chain.secondary_movement='';
          target.camera_chain.secondary_direction='';
        }
      }
    },{structural:true,rerender:true});
    return ok?{ok:true}:{ok:false,error:'This prompt is read-only or changed.'};
  }
  applyCameraPatch(section,shot,patch,{pinAdvanced=true,ctx=null,selection=null}={}) {
    const video=this.editor.video?.();
    if(!video||this.editor.readOnly?.length)return {ok:false,error:'This prompt is read-only or changed.'};
    if(this._usesSpecMode(video)) {
      return this._applyStructuredCameraPatch(shot,patch,selection,{ctx});
    }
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
  openCameraPicker(section,shot,initialMode='framing',{initialMoveSlot=null}={}) {
    const video=this.editor.video?.();
    if(!video||this.editor.readOnly?.length)return;
    if(!this.canLeave())return;
    const specMode=this._usesSpecMode(video);
    const currentCues=this._shotCameraCues(section,shot);
    let initialSelection=null;
    if(specMode) {
      const spec=this._currentSpec(video);
      const s=spec.shots.find(item=>item.number===shot)??spec.shots[0];
      if(s) {
        initialSelection={
          framingId:s.composition.framing_id||null,
          movementId:s.camera_chain.movement_id||null,
          variantId:s.camera_chain.variant_id||null,
          secondaryMovementId:s.camera_chain.secondary_movement_id||null,
          secondaryVariantId:s.camera_chain.secondary_variant_id||null,
          secondaryMovement:s.camera_chain.secondary_movement||'',
          secondaryDirection:s.camera_chain.secondary_direction||'',
          cameraSpeed:s.camera_chain.speed||null,
          cameraAmplitude:s.camera_chain.amplitude||null,
        };
      }
    }
    this.cameraPicker??=new CameraPickerModal({
      onApply:(patch,selection)=>this.applyCameraPatch(this._pickerCtx?.section,this._pickerCtx?.shot,patch,{pinAdvanced:true,ctx:this._pickerCtx,selection}),
      onClear:()=>{
        const live=this.editor.video?.();
        if(this._usesSpecMode(live)) {
          return this._applyStructuredCameraPatch(this._pickerCtx?.shot,{},null,{clear:true,ctx:this._pickerCtx});
        }
        const clearPatch=Object.fromEntries(CAMERA_CUE_KEYS.filter(k=>SHOT_FIELDS.some(f=>f.key===k)).map(k=>[k,'']));
        return this.applyCameraPatch(this._pickerCtx?.section,this._pickerCtx?.shot,clearPatch,{pinAdvanced:false,ctx:this._pickerCtx});
      },
      onClose:()=>{this._pickerCtx=null;},
    });
    this._pickerCtx={section,shot,videoId:video.id,openedSource:video.prompt,openedSpecJson:JSON.stringify(video.prompt_spec??null)};
    this.cameraPicker.open({
      shotNumber:shot,
      initialMode,
      currentCues,
      initialSelection,
      allowCombine:specMode,
      initialMoveSlot,
      readOnly:Boolean(this.editor.readOnly?.length),
    });
  }
  _iconAction(iconName,label,action,disabled=false) {
    const b=iconButton(iconName,label,()=>b._h3pfAction?.());
    b._h3pfAction=action;
    b.classList.add('h3pf-icon-btn');
    b.disabled=Boolean(disabled);
    return b;
  }
  _trashAction(label,action,disabled=Boolean(this.editor.readOnly?.length)) {
    const b=this._iconAction('trash',label,action,disabled);
    b.classList.add('h3pf-icon-danger');
    return b;
  }
  _buildCameraBar(section,shot,{framing='',movement='',angle='',lens='',count=0}={}) {
    const ro=Boolean(this.editor.readOnly?.length);
    const camBar=el('div','h3pf-cam-bar');
    const camTop=el('div','h3pf-cam-top');
    camTop.append(
      el('span','h3pf-cam-label',`Shot ${shot} Camera`),
      this._iconAction('camera',`Pick camera for Shot ${shot}`,()=>this.openCameraPicker(section,shot,'framing'),ro),
    );
    const pills=el('div','h3pf-cam-pills');
    const addPill=(kind,mode,prefix,value,tip)=>{
      const pill=el('button','h3pf-cam-pill');
      pill.type='button';
      pill.disabled=ro;
      pill.dataset.camKind=kind;
      pill.dataset.camMode=mode;
      if(prefix)pill.append(el('span','h3pf-cam-pill-k',`${prefix}:`),` ${value}`);
      else {
        pill.classList.add('muted');
        pill.textContent=value;
      }
      pill.title=tip;
      setAccessibleLabel(pill,{description:tip});
      pill.addEventListener('click',()=>this.openCameraPicker(section,shot,mode));
      pills.append(pill);
    };
    const clean=v=>String(v??'').trim();
    const fVal=clean(framing),mVal=clean(movement),aVal=clean(angle),lVal=clean(lens);
    if(fVal)addPill('framing','framing','Framing',fVal,`Edit framing for Shot ${shot} in Camera Picker (${fVal})`);
    if(mVal)addPill('movement','movement','Move',mVal,`Edit camera movement for Shot ${shot} in Camera Picker (${mVal})`);
    if(aVal)addPill('angle','framing','Angle',aVal,`Edit camera angle for Shot ${shot} in Camera Picker (${aVal})`);
    if(lVal)addPill('lens','framing','Lens',lVal,`Edit lens and focus for Shot ${shot} in Camera Picker (${lVal})`);
    if(!fVal&&!mVal&&!aVal&&!lVal) {
      addPill('empty','framing','',count?`${count} camera cue${count===1?'':'s'} set`:'No camera cues set',
        `Open Camera Picker for Shot ${shot}`);
    }
    camBar.append(camTop,pills);
    return camBar;
  }
  _definedSubjects() {
    const video=this.editor.video?.();
    const cast=this.editor.box?.()?.cast??{};
    const entities=Array.isArray(this.editor.state?.bible?.entities)?this.editor.state.bible.entities:[];
    if(this._usesSpecMode(video)) {
      const spec=this._currentSpec(video);
      const out=[],seen=new Set();
      for(const def of spec.subject_definitions??[]) {
        const target=def.target;
        if(!target||!target.startsWith('<Subject ')||seen.has(target))continue;
        seen.add(target);
        const entityId=cast[target];
        const name=entityId?entities.find(e=>e.id===entityId)?.name??'':'';
        out.push({target,name,description:String(def.description??'').trim()});
      }
      return out;
    }
    const defs=(readPromptFields(this.source,{tags:this.tags()}).sections.find(s=>s.key==='subject_definitions')?.entries??[])
      .filter(e=>e.kind==='definition'&&String(e.value.target??'').startsWith('<Subject '));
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
    const camOpts={
      framing:summary.framing,
      movement:summary.movement,
      angle:camMap.camera_position??'',
      lens:camMap.depth_of_field||camMap.focus||'',
      count:summary.count,
    };
    if(this._pooling&&parent._h3pfPool) {
      const camSig=JSON.stringify([this.section,shot,camOpts,Boolean(this.editor.readOnly?.length)]);
      const camSlot=this._acquire(parent,`cam:${shot}`,()=>({node:this._buildCameraBar(this.section,shot,camOpts),sig:camSig}));
      if(camSlot.sig!==camSig) {
        const nextBar=this._buildCameraBar(this.section,shot,camOpts);
        if(typeof camSlot.node.replaceWith==='function')camSlot.node.replaceWith(nextBar);
        else if(camSlot.node.parentNode?.replaceChild)camSlot.node.parentNode.replaceChild(nextBar,camSlot.node);
        else if(camSlot.node.parentNode) {
          const kids=[...camSlot.node.parentNode.childNodes];
          const idx=kids.indexOf(camSlot.node);
          if(idx>=0){kids[idx]=nextBar;camSlot.node.parentNode.replaceChildren(...kids);}
        }
        camSlot.node=nextBar;
        camSlot.sig=camSig;
      }
    } else {
      parent.append(this._buildCameraBar(this.section,shot,camOpts));
    }
    for(const entry of entries.filter(e=>e.shot===shot&&e.kind==='existing'))this.row(parent,this.section,entry,entries.indexOf(entry),this.section+':'+entries.indexOf(entry));
    const dialogues=entries.filter(e=>e.shot===shot&&e.kind==='dialogue');
    dialogues.forEach((entry,i)=>this.dialogueRow(parent,shot,entry,entries.indexOf(entry),this.section+':'+entries.indexOf(entry),i+1,{collector,entryOrdinal:i}));
    this.newRows.filter(r=>r.kind==='dialogue'&&r.shot===shot).forEach((entry,i)=>this.dialogueRow(parent,shot,entry,null,entry.key,dialogues.length+i+1,{collector,entryOrdinal:null}));
    const canAddDlg=this.editor.video().dialogue==='manual'||!this._hasRecordingCues();
    if(canAddDlg) {
      const addLegacyDlg=()=>{
        const curVideo=this.editor.video();
        if(!curVideo||this.editor.readOnly?.length)return;
        if(curVideo.dialogue!=='manual') {
          if(!this.canLeave())return;
          this.editor.host?.undoStep?.();
          curVideo.dialogue='manual';
          this.editor.commit?.();
          this.editor.host?.undoStep?.();
        }
        this.newRows.push({section:this.section,kind:'dialogue',shot,key:'dialogue:new:'+ ++ids,
          value:{speakers:[],identity:'',language:'',text:'',index:null}});
        this.render();
      };
      if(this._pooling&&parent._h3pfPool) {
        const dlgSlot=this._acquire(parent,`add-dlg:${shot}`,()=>{
          const b=button('Add dialogue',()=>dlgSlot.onClick?.());
          return {node:b,onClick:null};
        });
        dlgSlot.onClick=addLegacyDlg;
      } else {
        parent.append(button('Add dialogue',addLegacyDlg));
      }
    }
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
    const manual=this._canEditDialogue(this.editor.video()),videoId=this.editor.video().id;
    const row=el('fieldset','h3pf-row h3pf-dlg-row');row.disabled=!manual;row.setAttribute('aria-label',title);
    row.append(el('legend','h3ci-sr',title));
    const edit=patch=>this.edit(this.section,index,key,'dialogue',patch);
    const head=el('div','h3pf-row-head');
    head.append(el('strong',null,title),this._trashAction('Remove dialogue',()=>edit(null),!manual||Boolean(this.editor.readOnly?.length)));
    row.append(head);parent.append(row);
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
  }
  row(parent,section,entry,index,key,{collector=null,entryOrdinal=null}={}) {
    const pooled=this._pooling&&Boolean(parent._h3pfPool);
    let row;
    if(pooled) {
      const rowSlot=this._acquire(parent,`row:${key}:${entry.kind}`,()=>({node:el('div','h3pf-row')}));
      row=rowSlot.node;
      this._beginPool(row);
    } else {
      row=el('div','h3pf-row');parent.append(row);
    }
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
      if(pooled) {
        const titleSlot=this._acquire(row,'def-title',()=>({node:el('strong',null,'')}));
        setText(titleSlot.node,value.target);
      } else {
        row.append(el('strong',null,value.target));
      }
      const descLabel=`${value.target} description`;
      const defIcon=(iconName,label,action)=>this._iconAction(iconName,label,action);
      const defActions=[
        defIcon('addSource','Add source',()=>{this.drafts.set(key,{value:{...value,sources:[...(value.sources??[]),{slot:'',role:''}]}});this.render();}),
        ...(this.editor.box()?.cast?.[value.target]?[defIcon('unlink','Unlink from Cast',async()=>{
          await this.editor.cast.change({action:'apply',bible:this.editor.state.bible,links:{[this.editor.box().id]:{[value.target]:null}}});
        })]:[]),
        this._trashAction('Remove entry',()=>edit(null)),
      ];
      const fieldId=`${videoId}:${section}:${key}:subject_description`;
      const itemLabel=()=>(this.drafts.get(key)?.value??entry.value).target||'';
      const descInp=this.field(row,descLabel,value.description,description=>edit({description}),{area:true,actions:defActions,poolKey:'def-desc',
        assist:{id:fieldId,fieldKey:'subject_description',label:descLabel,
          shotNumber:null,itemIndex:null,itemLabel,suggestions:null,
          onAccept:description=>this.edit(section,index,key,kind,{description},null,{structural:true})}});
      if(collector&&(index!=null||this._isCompleteNewRow('definition',value))) {
        collector.push({id:fieldId,fieldKey:'subject_description',label:descLabel,shotNumber:null,itemIndex:null,itemLabel,clearable:false,
          suggestions:null,getValue:()=>descInp.value,kind:'definition',section,entryOrdinal,rowKey:key,draftKey:index==null?key:null,draftValue:index==null?value:null});
      }
      for(const [at,source] of (value.sources??[]).entries()) {
        const update=patch=>this.edit(section,index,key,kind,current=>({sources:current.sources.map((s,i)=>i===at?{...s,...patch}:s)}));
        this.field(row,`${value.target} source ${at+1}`,source.slot,slot=>update({slot}),{options:(this.editor.referenceOptions?.()??[]).map(r=>[r.name,r.title||r.name]),poolKey:`def-src:${at}`});
        this.field(row,`${value.target} source ${at+1} role`,source.role,role=>update({role}),{suggestions:['appearance','environment','clothing','style','object','pose'],poolKey:`def-role:${at}`});
      }
      if(pooled) this._endPool(row);
      return;
    } else if(kind==='retention') {
      const targets=[...new Set([...(readPromptFields(this.source).sections.find(s=>s.key==='subject_definitions')?.entries??[]).filter(e=>e.kind==='definition').map(e=>e.value.target),
        ...(this.editor.referenceOptions?.()??[]).map(r=>'@'+r.name),value.target].filter(Boolean))];
      this.field(row,'Reference',value.target,target=>edit({target}),{options:targets,actions:[this._trashAction('Remove entry',()=>edit(null))]});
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
      this.field(row,'Task types',value.taskTypes??[],chosen=>this.edit(section,index,key,kind,current=>({taskTypes:[...chosen,...current.taskTypes.filter(t=>!SUMMARY_TASKS.includes(t))]})),{options:SUMMARY_TASKS,multiple:true,actions:[this._trashAction('Remove entry',()=>edit(null))]});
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
        actions:kind!=='narrative'?[this._trashAction('Remove entry',()=>edit(null))]:null,
        assist:eligible?{id:fieldId,fieldKey:section,label,
          shotNumber:null,itemIndex:null,itemLabel:'',suggestions:null,
          onAccept:text=>this.edit(section,index,key,kind,{text},null,{structural:true})}:null});
      if(collector&&!entry.shot&&section==='overall_soundscape') {
        collector.push({id:fieldId,fieldKey:'overall_soundscape',label,shotNumber:null,itemIndex:null,itemLabel:'',clearable:true,
          suggestions:null,getValue:()=>inp.value,kind:'existing',section,entryOrdinal,rowKey:key,draftKey:index==null?key:null,draftValue:index==null?value:null});
      }
    }
    if(pooled) this._endPool(row);
  }
  _applySpecBlockFields(descriptors,proposalsMap) {
    const video=this.editor.video?.();
    if(!video||this.editor.readOnly?.length)return {ok:false,error:'This prompt is read-only or changed.'};
    this.editor.flushTyping?.();
    const prevDialogue=video.dialogue;
    const ok=this._mutateSpec(draft=>{
      for(const d of descriptors) {
        const current=String(d.getValue?.()??'');
        const proposed=proposalsMap.has(d.id)?String(proposalsMap.get(d.id)??''):current;
        if(proposed===current)continue;
        d.apply?.(draft,proposed);
        if(!draft.advanced&&this._isAdvancedOnlyPath(d.fieldPath)&&proposed.trim()) {
          draft.advanced=true;
          this.advancedPins.delete(video.id);
        }
      }
    },{structural:true,rerender:true});
    if(!ok)video.dialogue=prevDialogue;
    return ok?{ok:true}:{ok:false,error:'This prompt is read-only or changed.'};
  }
  _specField(parent,{label,value,fieldKey,fieldPath,shotNumber=null,itemIndex=null,itemLabel='',area=true,suggestions=null,actions=null,placeholder='',apply,collector=null,clearable=true,autocomplete=null}) {
    const videoId=this.editor.video().id;
    const fieldId=`${videoId}:spec:${fieldPath}`;
    const commit=(text,{structural=false}={})=>{
      const willAutoEnable=!this._currentSpec().advanced&&this._isAdvancedOnlyPath(fieldPath)&&Boolean(String(text??'').trim());
      this._mutateSpec(draft=>{
        apply(draft,text);
        if(willAutoEnable&&!draft.advanced) {
          draft.advanced=true;
          this.advancedPins.delete(videoId);
        }
      },{structural,rerender:structural||willAutoEnable});
    };
    const inp=this.field(parent,label,value??'',text=>commit(text,{structural:false}),{
      area,
      suggestions:autocomplete?null:suggestions,
      actions,
      assist:{
        id:fieldId,fieldKey,fieldPath,label,
        shotNumber,itemIndex,itemLabel,suggestions,
        onAccept:text=>commit(text,{structural:true}),
      },
    });
    if(fieldPath)this.controlsByPath.set(fieldPath,inp);
    if(placeholder)inp.placeholder=placeholder;
    const inputWrap=inp.parentNode;
    if(autocomplete==='speed') {
      const opts=[
        {value:'slow',label:'Slow',hint:'Unrushed, gradual camera motion'},
        {value:'normal',label:'Normal',hint:'Natural steady pace'},
        {value:'fast',label:'Fast',hint:'Brisk, urgent movement'},
      ];
      this._attachAutocomplete(inp,inputWrap,{
        getState:()=>({options:opts}),
        onPick:text=>commit(text,{structural:true}),
      });
    } else if(autocomplete==='amplitude') {
      const opts=[
        {value:'small',label:'Small',hint:'Subtle shift or tight travel'},
        {value:'normal',label:'Normal',hint:'Standard travel distance'},
        {value:'large',label:'Large',hint:'Wide sweeping camera traverse'},
      ];
      this._attachAutocomplete(inp,inputWrap,{
        getState:()=>({options:opts}),
        onPick:text=>commit(text,{structural:true}),
      });
    } else if(autocomplete==='subject') {
      const getRec=()=>recommendCameraSubjects(this._shotCameraCues('shots',shotNumber),this._definedSubjects());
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
        onPick:text=>commit(text,{structural:true}),
      });
    }
    if(collector) {
      collector.push({
        id:fieldId,fieldKey,fieldPath,label,shotNumber,itemIndex,itemLabel,clearable,
        suggestions,getValue:()=>inp.value,apply,
      });
    }
    return inp;
  }
  _specDialogueRow(parent,shotIdx,shotNum,dlg,dlgIdx,isDraft,draftKey,collector) {
    const video=this.editor.video(),manual=this._canEditDialogue(video),videoId=video.id;
    const title=`Shot ${shotNum} dialogue ${dlgIdx+1}`;
    const row=el('fieldset','h3pf-row h3pf-dlg-row');row.disabled=!manual;row.setAttribute('aria-label',title);
    row.append(el('legend','h3ci-sr',title));
    const mutateDialogue=(mutator,opts)=>{
      const curVideo=this.editor.video?.();
      if(!curVideo)return false;
      const prevDialogue=curVideo.dialogue;
      if(curVideo.dialogue!=='manual')curVideo.dialogue='manual';
      const ok=this._mutateSpec(mutator,opts);
      if(!ok)curVideo.dialogue=prevDialogue;
      return ok;
    };
    const remove=()=>{
      if(!manual||this.editor.readOnly?.length)return;
      if(isDraft) {
        this.newRows=this.newRows.filter(r=>r.key!==draftKey);
        this.drafts.delete(draftKey);
        this.render();
        return;
      }
      mutateDialogue(draft=>{
        draft.shots[shotIdx]?.dialogue?.splice(dlgIdx,1);
      },{structural:true,rerender:true});
    };
    const head=el('div','h3pf-row-head');
    head.append(el('strong',null,title),this._trashAction('Remove dialogue',remove,!manual||Boolean(this.editor.readOnly?.length)));
    row.append(head);parent.append(row);
    const update=(patch,{structural=false}={})=>{
      if(!manual)return;
      if(isDraft) {
        const cur=this.drafts.get(draftKey)?.value??dlg;
        const nextVal={...cur,...patch};
        if(nextVal.text?.trim()) {
          if(!mutateDialogue(draft=>{
            draft.shots[shotIdx].dialogue.push(nextVal);
          },{structural:true,rerender:false}))return;
          this.newRows=this.newRows.filter(r=>r.key!==draftKey);
          this.drafts.delete(draftKey);
          this.render();
        } else {
          this.drafts.set(draftKey,{value:nextVal});
          const pending=this.newRows.find(r=>r.key===draftKey);
          if(pending)pending.value=nextVal;
        }
        return;
      }
      mutateDialogue(draft=>{
        const target=draft.shots[shotIdx]?.dialogue?.[dlgIdx];
        if(!target)return;
        Object.assign(target,patch);
      },{structural,rerender:structural});
    };
    const value=isDraft?(this.drafts.get(draftKey)?.value??dlg):dlg;
    const dialogueMeta=()=>({
      speakers:value.speakers??[],identity:value.identity??'',language:value.language??'',
      voiceover:Boolean(value.voiceover),singing:Boolean(value.singing),
    });
    const deliverySug=['Quietly','Whispering','Shouting','Breathless','Measured'];
    const subjects=this._definedSubjects().map(s=>s.target);
    this.field(row,title+' speaker IDs',(value.speakers??['S1']).join(', '),text=>update({speakers:text.split(/[,\s]+/).filter(Boolean)}),{suggestions:['S1','S2','S3']});
    const identityInp=this.field(row,title+' speaker',value.identity??'',identity=>update({identity}),{suggestions:subjects});
    if(!isDraft)this.controlsByPath.set(`shots[${shotIdx}].dialogue[${dlgIdx}].identity`,identityInp);
    this.field(row,title+' language',value.language??'English',language=>update({language}),{suggestions:['English','Spanish','Portuguese','French','Dutch','German','Japanese','Chinese','Korean']});
    const wordsPath=`shots[${shotIdx}].dialogue[${dlgIdx}].text`;
    const wordsId=`${videoId}:spec:${wordsPath}`;
    const wordsInp=this.field(row,title+' words',value.text??'',text=>update({text}),{area:true,
      assist:manual?{id:wordsId,fieldKey:'dialogue_words',fieldPath:wordsPath,label:title+' words',
        shotNumber:shotNum,itemIndex:dlgIdx+1,itemLabel:'',dialogueMeta,suggestions:null,
        onAccept:text=>update({text},{structural:true})}:null});
    if(!isDraft)this.controlsByPath.set(wordsPath,wordsInp);
    const delivPath=`shots[${shotIdx}].dialogue[${dlgIdx}].delivery`;
    const delivId=`${videoId}:spec:${delivPath}`;
    const delivInp=this.field(row,title+' delivery',value.delivery??'',delivery=>update({delivery}),{suggestions:deliverySug,
      assist:manual?{id:delivId,fieldKey:'dialogue_delivery',fieldPath:delivPath,label:title+' delivery',
        shotNumber:shotNum,itemIndex:dlgIdx+1,itemLabel:'',dialogueMeta,suggestions:deliverySug,
        onAccept:delivery=>update({delivery},{structural:true})}:null});
    if(!isDraft)this.controlsByPath.set(delivPath,delivInp);
    if(collector&&manual&&!isDraft) {
      collector.push({id:wordsId,fieldKey:'dialogue_words',fieldPath:wordsPath,label:title+' words',shotNumber:shotNum,itemIndex:dlgIdx+1,itemLabel:'',clearable:false,suggestions:null,dialogueMeta,
        getValue:()=>wordsInp.value,apply:(draft,v)=>{const cur=this.editor.video?.();if(cur&&cur.dialogue!=='manual')cur.dialogue='manual';if(draft.shots[shotIdx]?.dialogue?.[dlgIdx])draft.shots[shotIdx].dialogue[dlgIdx].text=v;}});
      collector.push({id:delivId,fieldKey:'dialogue_delivery',fieldPath:delivPath,label:title+' delivery',shotNumber:shotNum,itemIndex:dlgIdx+1,itemLabel:'',clearable:true,suggestions:deliverySug,dialogueMeta,
        getValue:()=>delivInp.value,apply:(draft,v)=>{const cur=this.editor.video?.();if(cur&&cur.dialogue!=='manual')cur.dialogue='manual';if(draft.shots[shotIdx]?.dialogue?.[dlgIdx])draft.shots[shotIdx].dialogue[dlgIdx].delivery=v;}});
    }
    for(const [name,label] of [['voiceover','Off-screen voiceover'],['singing','Singing'],['from_previous','Continues from previous shot'],['to_next','Continues into next shot'],['cutoff','Cut off at the end']]) {
      const wrap=el('label','h3pf-actions'),input=el('input');input.type='checkbox';input.checked=!!value[name];input.setAttribute('aria-label',title+' '+label);
      input.addEventListener('change',()=>update({[name]:input.checked,...(input.checked?{voiceover:{singing:false},singing:{voiceover:false},to_next:{cutoff:false},cutoff:{to_next:false}}[name]??{}:{})},{structural:true}));
      wrap.append(input,el('span',null,label));row.append(wrap);
    }
  }
  _specShotsTab(parent,spec) {
    const editor=this.editor,video=editor.video(),ro=Boolean(editor.readOnly?.length);
    const timing=shotTiming(editor.state,editor.selected,editor.host.context(),editor.pickedLayer?.()?.id??null);
    const styleSug=SHOT_FIELDS.find(f=>f.key==='style')?.suggestions??null;
    const allFields=[];
    const pooled=this._pooling&&Boolean(parent._h3pfPool);
    if(pooled) {
      const carrySlot=this._acquire(parent,'spec-carry',()=>({node:el('p','h3ct-hint','')}));
      carrySlot.node.hidden=!timing.carry;
      if(timing.carry)setText(carrySlot.node,`Times are in this clip’s playback. H3’s prompt also includes ${(timing.carry/24).toFixed(3)} s of replay.`);
      const showDlg=video.dialogue!=='manual'&&this._hasRecordingCues();
      if(showDlg) {
        this._acquire(parent,'spec-dlg-hint',()=>({node:el('p','h3ct-hint','Dialogue comes from recording cues. Choose Typed in the prompt to add or edit manual dialogue.')}));
        this._acquire(parent,'spec-dlg-btn',()=>{
          const b=button('Use typed dialogue',()=>{if(!this.canLeave()||this.editor.readOnly?.length)return;this.editor.host.undoStep?.();this.editor.video().dialogue='manual';this.editor.commit();this.editor.host.undoStep?.();this.render();});
          return {node:b};
        });
      }
    } else {
      if(timing.carry)parent.append(el('p','h3ct-hint',`Times are in this clip’s playback. H3’s prompt also includes ${(timing.carry/24).toFixed(3)} s of replay.`));
      if(video.dialogue!=='manual'&&this._hasRecordingCues()) {
        parent.append(el('p','h3ct-hint','Dialogue comes from recording cues. Choose Typed in the prompt to add or edit manual dialogue.'));
        parent.append(button('Use typed dialogue',()=>{if(!this.canLeave()||ro)return;editor.host.undoStep?.();video.dialogue='manual';editor.commit();editor.host.undoStep?.();this.render();}));
      }
    }
    let clipStyleRow;
    if(pooled) {
      clipStyleRow=this._acquire(parent,'spec-clip-style',()=>({node:el('div','h3pf-row')})).node;
      this._beginPool(clipStyleRow);
    } else {
      clipStyleRow=el('div','h3pf-row');
    }
    this._specField(clipStyleRow,{
      label:'Clip style',
      value:spec.style,
      fieldKey:'style',
      fieldPath:'style',
      area:false,
      suggestions:styleSug,
      placeholder:'Overall visual style for this clip (optional)…',
      apply:(draft,v)=>{draft.style=v;},
    });
    if(pooled) this._endPool(clipStyleRow);
    else parent.append(clipStyleRow);
    spec.shots.forEach((shot,si)=>{
      const shotNum=shot.number??(si+1);
      const tShot=timing.shots[si]??{number:shotNum,seconds:si?shot.start_ms/1000:0,cut:shot.transition==='cut'?true:shot.transition==='continue'?false:null};
      let row,head,delBtn=null;
      if(pooled) {
        const shotSlot=this._acquire(parent,`spec-shot:${shotNum}`,()=>{
          const sec=el('section','h3pf-row');
          const h=el('div','h3pf-row-head');
          const st=el('strong',null,`Shot ${shotNum}`);
          const del=this._trashAction(`Delete Shot ${shotNum}`,()=>{},ro);
          h.append(st,del);sec.append(h);
          return {node:sec,head:h,title:st,del};
        });
        row=shotSlot.node;head=shotSlot.head;delBtn=shotSlot.del;
        row.setAttribute('aria-label',`Shot ${shotNum}`);
        setText(shotSlot.title,`Shot ${shotNum}`);
        delBtn.hidden=spec.shots.length<=1;
        delBtn.disabled=ro;
        delBtn._h3pfAction=()=>this.applyShot({kind:'remove',shot:shotNum},'shot-remove:'+shotNum);
        this._beginPool(row);
      } else {
        row=el('section','h3pf-row');row.setAttribute('aria-label',`Shot ${shotNum}`);
        head=el('div','h3pf-row-head');head.append(el('strong',null,`Shot ${shotNum}`));row.append(head);parent.append(row);
      }
      const shotFields=[];

      if(shotNum!==1) {
        const key='shot-start:'+shotNum,draft=this.drafts.get(key);
        const input=this.field(row,`Shot ${shotNum} start (seconds)`,draft?.text??tShot.seconds??'',text=>{
          this.drafts.set(key,{text,source:this.source});this.draftMessage('Start not applied yet. Leave the field or press Apply start to apply it.');
        },{poolKey:`spec-start:${shotNum}`});
        input.type='number';input.min='0';input.max=String(timing.duration);input.step='0.001';
        const apply=()=>this.applyShot({kind:'set-start',shot:shotNum,seconds:input.value.trim()===''?NaN:Number(input.value)},key);
        if(pooled) {
          input._h3pfApply=apply;
          if(!input._h3pfStartBound) {
            input._h3pfStartBound=true;
            input.addEventListener('change',()=>input._h3pfApply?.());
            input.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();input._h3pfApply?.();}});
          }
          this._acquire(row,`spec-apply-start:${shotNum}`,()=>({node:button('Apply start',()=>input._h3pfApply?.())}));
        } else {
          input.addEventListener('change',apply);input.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();apply();}});
          row.append(button('Apply start',apply));
        }
        this.field(row,`Shot ${shotNum} change`,shot.transition==='continue'?'continue':'cut',value=>{
          this.applyShot({kind:'set-cut',shot:shotNum,cut:value==='cut'},'shot-change:'+shotNum);
        },{options:[['cut','Cut'],['continue','Continue without a cut']],poolKey:`spec-change:${shotNum}`});
      }

      // 1. Camera summary bar + Visual Camera Picker icon
      const framingText=shot.composition.shot_size||shot.composition.framing;
      const moveLabel=shot.camera_chain.movement&&shot.camera_chain.secondary_movement
        ?`${shot.camera_chain.movement} + ${shot.camera_chain.secondary_movement}`
        :(shot.camera_chain.movement||shot.camera_chain.secondary_movement);
      const moveParts=[moveLabel,shot.camera_chain.speed,shot.camera_chain.amplitude].filter(Boolean);
      const moveText=moveParts.join(' · ');
      const camOpts={
        framing:framingText,
        movement:moveText,
        angle:shot.camera_chain.position||'',
        lens:shot.camera_chain.depth_of_field||shot.camera_chain.focus||'',
      };
      if(pooled) {
        const camSig=JSON.stringify(['shots',shotNum,camOpts,ro]);
        const camSlot=this._acquire(row,`spec-cam:${shotNum}`,()=>({node:this._buildCameraBar('shots',shotNum,camOpts),sig:camSig}));
        if(camSlot.sig!==camSig) {
          const nextBar=this._buildCameraBar('shots',shotNum,camOpts);
          if(typeof camSlot.node.replaceWith==='function')camSlot.node.replaceWith(nextBar);
          else if(camSlot.node.parentNode?.replaceChild)camSlot.node.parentNode.replaceChild(nextBar,camSlot.node);
          else if(camSlot.node.parentNode) {
            const kids=[...camSlot.node.parentNode.childNodes];
            const idx=kids.indexOf(camSlot.node);
            if(idx>=0){kids[idx]=nextBar;camSlot.node.parentNode.replaceChildren(...kids);}
          }
          camSlot.node=nextBar;
          camSlot.sig=camSig;
        }
      } else {
        row.append(this._buildCameraBar('shots',shotNum,camOpts));
      }

      // 2. Subject / Scene (compact field 1.A)
      this._specField(row,{
        label:`Shot ${shotNum} Subject / Scene`,
        value:shot.subject_state.summary,
        fieldKey:'subject_state_summary',
        fieldPath:`shots[${si}].subject_state.summary`,
        shotNumber:shotNum,
        placeholder:'Who is in frame and their immediate state or posture…',
        apply:(draft,v)=>{draft.shots[si].subject_state.summary=v;},
        collector:shotFields,
      });

      // 3. Main Action (compact field 1.A)
      this._specField(row,{
        label:`Shot ${shotNum} Main Action`,
        value:shot.action_chain.primary_action,
        fieldKey:'primary_action',
        fieldPath:`shots[${si}].action_chain.primary_action`,
        shotNumber:shotNum,
        placeholder:'Primary physical action happening in this shot…',
        apply:(draft,v)=>{draft.shots[si].action_chain.primary_action=v;},
        collector:shotFields,
      });
      (shot.action_chain.additional_actions??[]).forEach((extra,ai)=>{
        this._specField(row,{
          label:`Shot ${shotNum} Action ${ai+2}`,
          value:extra,
          fieldKey:'action',
          fieldPath:`shots[${si}].action_chain.additional_actions[${ai}]`,
          shotNumber:shotNum,
          itemIndex:ai+2,
          apply:(draft,v)=>{draft.shots[si].action_chain.additional_actions[ai]=v;},
          collector:shotFields,
        });
      });

      // Style & Scene sound
      this._specField(row,{
        label:`Shot ${shotNum} Style`,
        value:shot.style,
        fieldKey:'style',
        fieldPath:`shots[${si}].style`,
        shotNumber:shotNum,
        area:false,
        suggestions:styleSug,
        apply:(draft,v)=>{draft.shots[si].style=v;},
        collector:shotFields,
      });
      this._specField(row,{
        label:`Shot ${shotNum} Scene sound`,
        value:shot.scene_sound,
        fieldKey:'scene_sound',
        fieldPath:`shots[${si}].scene_sound`,
        shotNumber:shotNum,
        placeholder:'Diegetic sounds heard in this shot…',
        apply:(draft,v)=>{draft.shots[si].scene_sound=v;},
        collector:shotFields,
      });

      // Dialogue rows
      (shot.dialogue??[]).forEach((dlg,di)=>this._specDialogueRow(row,si,shotNum,dlg,di,false,null,shotFields));
      const pendingDlgs=this.newRows.filter(r=>r.kind==='spec_dialogue'&&r.shot===shotNum);
      pendingDlgs.forEach((d,i)=>this._specDialogueRow(row,si,shotNum,d.value,(shot.dialogue?.length??0)+i,true,d.key,null));
      const canAddDlg=video.dialogue==='manual'||!this._hasRecordingCues();
      if(canAddDlg) {
        const addSpecDlg=()=>{
          const curVideo=this.editor.video();
          if(!curVideo||this.editor.readOnly?.length)return;
          if(curVideo.dialogue!=='manual') {
            if(!this.canLeave())return;
            this.editor.host?.undoStep?.();
            curVideo.dialogue='manual';
            this.editor.commit?.();
            this.editor.host?.undoStep?.();
          }
          const draftKey='spec-dialogue:new:'+ ++ids;
          const val={speakers:['S1'],identity:'',language:'English',text:'',delivery:'',voiceover:false,singing:false,from_previous:false,to_next:false,cutoff:false};
          this.newRows.push({section:'shots',kind:'spec_dialogue',shot:shotNum,key:draftKey,value:val});
          this.render();
        };
        if(pooled) {
          const dlgSlot=this._acquire(row,`spec-add-dlg:${shotNum}`,()=>{
            const b=button('Add dialogue',()=>dlgSlot.onClick?.());
            return {node:b,onClick:null};
          });
          dlgSlot.onClick=addSpecDlg;
        } else {
          row.append(button('Add dialogue',addSpecDlg));
        }
      }

      if(shotFields.length&&this.assist.canAssist()) {
        const blockId=`${video.id}:block:shots:shot-${shotNum}`;
        this.assist.attachBlock(row,head,{
          id:blockId,blockKey:'shots',scope:'shot',shotNumber:shotNum,label:`Shot ${shotNum} block`,
          fields:shotFields,onAccept:proposals=>this._applySpecBlockFields(shotFields,proposals),
        });
        allFields.push(...shotFields);
      }
      if(pooled) this._endPool(row);
      else if(spec.shots.length>1) {
        head.append(this._trashAction(`Delete Shot ${shotNum}`,()=>this.applyShot({kind:'remove',shot:shotNum},'shot-remove:'+shotNum),ro));
      }
    });
    if(spec.shots.length>=2&&allFields.length&&this.assist.canAssist()) {
      const head=el('div','h3pf-block-head');head.append(el('strong',null,'All shots — Shots'));parent.prepend(head);
      this.assist.attachBlock(parent,head,{
        id:`${video.id}:block:shots:tab`,blockKey:'shots',scope:'tab',shotNumber:null,label:'All shots — Shots',
        fields:allFields,onAccept:proposals=>this._applySpecBlockFields(allFields,proposals),
      });
    }
    if(this.newShot) {
      const key='shot:new',draft=this.drafts.get(key)??{text:''};
      const input=this.field(parent,'New shot start (seconds)',draft.text??'',text=>{
        this.drafts.set(key,{...draft,text});this.draftMessage('Enter a start after the previous shot, then apply it.');
      });
      input.type='number';input.step='0.001';input.min='0';input.max=String(timing.duration);
      const apply=()=>this.applyShot({kind:'append',seconds:input.value.trim()===''?NaN:Number(input.value),cut:true,text:''},key);
      input.addEventListener('change',apply);parent.append(button('Apply new shot',apply));
    }
    if(pooled) {
      this._acquire(parent,'spec-add-shot',()=>({
        node:button('Add shot',()=>{
          if(!this.canLeave())return;
          this.newShot=true;this.drafts.set('shot:new',{text:''});this.render();
        }),
      }));
    } else {
      parent.append(button('Add shot',()=>{
        if(!this.canLeave())return;
        this.newShot=true;this.drafts.set('shot:new',{text:''});this.render();
      }));
    }
  }
  _specDetailTab(parent,tab,spec) {
    const video=this.editor.video(),videoId=video.id,ro=Boolean(this.editor.readOnly?.length);
    const sugOf=k=>SHOT_FIELDS.find(f=>f.key===k)?.suggestions??null;
    const allFields=[];
    spec.shots.forEach((shot,si)=>{
      const shotNum=shot.number??(si+1);
      const row=el('section','h3pf-row');row.setAttribute('aria-label',`${tab.title} in Shot ${shotNum}`);
      const head=el('div','h3pf-row-head');head.append(el('strong',null,`Shot ${shotNum}`));
      if(tab.key==='detail_camera') {
        head.append(this._iconAction('camera',`Visual picker for Shot ${shotNum}`,()=>this.openCameraPicker('shots',shotNum,'framing'),ro));
      }
      row.append(head);parent.append(row);
      const shotFields=[];

      if(tab.key==='detail_action') {
        // Strict 6-step Action chain order: Initial state -> Trigger -> Primary action (+ extra) -> Displacement -> Contact/reaction -> Final state
        this._specField(row,{
          label:`Shot ${shotNum} Initial state`,value:shot.action_chain.initial_state,
          fieldKey:'initial_state',fieldPath:`shots[${si}].action_chain.initial_state`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].action_chain.initial_state=v;},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Trigger`,value:shot.action_chain.trigger,
          fieldKey:'trigger',fieldPath:`shots[${si}].action_chain.trigger`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].action_chain.trigger=v;},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Primary action`,value:shot.action_chain.primary_action,
          fieldKey:'primary_action',fieldPath:`shots[${si}].action_chain.primary_action`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].action_chain.primary_action=v;},collector:shotFields,
        });
        const slotKey=`${videoId}:${shotNum}:spec_action`;
        const extraCount=Math.max(shot.action_chain.additional_actions.length,this.actionSlots.get(slotKey)??0);
        for(let ai=0;ai<extraCount;ai++) {
          this._specField(row,{
            label:`Shot ${shotNum} Action ${ai+2}`,value:shot.action_chain.additional_actions[ai]??'',
            fieldKey:'action',fieldPath:`shots[${si}].action_chain.additional_actions[${ai}]`,shotNumber:shotNum,itemIndex:ai+2,
            apply:(d,v)=>{
              while(d.shots[si].action_chain.additional_actions.length<=ai)d.shots[si].action_chain.additional_actions.push('');
              d.shots[si].action_chain.additional_actions[ai]=v;
            },collector:shotFields,
          });
        }
        row.append(button(`Add Shot ${shotNum} action`,()=>{this.actionSlots.set(slotKey,extraCount+1);this.render();}));
        this._specField(row,{
          label:`Shot ${shotNum} Displacement / momentum`,value:shot.action_chain.displacement,
          fieldKey:'displacement',fieldPath:`shots[${si}].action_chain.displacement`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].action_chain.displacement=v;},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Contact or reaction`,value:shot.action_chain.contact_or_reaction,
          fieldKey:'contact_or_reaction',fieldPath:`shots[${si}].action_chain.contact_or_reaction`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].action_chain.contact_or_reaction=v;},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Final state`,value:shot.action_chain.final_state,
          fieldKey:'final_state',fieldPath:`shots[${si}].action_chain.final_state`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].action_chain.final_state=v;},collector:shotFields,
        });
      } else if(tab.key==='detail_camera') {
        this._specField(row,{
          label:`Shot ${shotNum} Shot size`,value:shot.composition.shot_size,
          fieldKey:'shot_size',fieldPath:`shots[${si}].composition.shot_size`,shotNumber:shotNum,area:false,suggestions:sugOf('shot_size'),
          apply:(d,v)=>{d.shots[si].composition.shot_size=v;},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Composition`,value:shot.composition.framing,
          fieldKey:'composition',fieldPath:`shots[${si}].composition.framing`,shotNumber:shotNum,
          actions:[this._iconAction('camera',`Browse framing for Shot ${shotNum}`,()=>this.openCameraPicker('shots',shotNum,'framing'),ro)],
          apply:(d,v)=>{d.shots[si].composition.framing=v;d.shots[si].composition.framing_id='';},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Camera position`,value:shot.camera_chain.position,
          fieldKey:'camera_position',fieldPath:`shots[${si}].camera_chain.position`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].camera_chain.position=v;},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Camera movement`,value:shot.camera_chain.movement,
          fieldKey:'camera_movement',fieldPath:`shots[${si}].camera_chain.movement`,shotNumber:shotNum,area:false,suggestions:sugOf('camera_movement'),
          actions:[this._iconAction('motion',`Browse camera movement for Shot ${shotNum}`,()=>this.openCameraPicker('shots',shotNum,'movement'),ro)],
          apply:(d,v)=>{d.shots[si].camera_chain.movement=v;d.shots[si].camera_chain.movement_id='';d.shots[si].camera_chain.variant_id='';},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Camera direction`,value:shot.camera_chain.direction,
          fieldKey:'camera_direction',fieldPath:`shots[${si}].camera_chain.direction`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].camera_chain.direction=v;},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Secondary movement`,value:shot.camera_chain.secondary_movement,
          fieldKey:'camera_secondary_movement',fieldPath:`shots[${si}].camera_chain.secondary_movement`,shotNumber:shotNum,area:false,suggestions:sugOf('camera_movement'),
          actions:[this._iconAction('motion',`Combine 2nd camera movement for Shot ${shotNum}`,()=>this.openCameraPicker('shots',shotNum,'movement',{initialMoveSlot:2}),ro)],
          apply:(d,v)=>{d.shots[si].camera_chain.secondary_movement=v;d.shots[si].camera_chain.secondary_movement_id='';d.shots[si].camera_chain.secondary_variant_id='';},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Secondary direction`,value:shot.camera_chain.secondary_direction,
          fieldKey:'camera_secondary_direction',fieldPath:`shots[${si}].camera_chain.secondary_direction`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].camera_chain.secondary_direction=v;},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Camera speed`,value:shot.camera_chain.speed,
          fieldKey:'camera_speed',fieldPath:`shots[${si}].camera_chain.speed`,shotNumber:shotNum,area:false,autocomplete:'speed',
          apply:(d,v)=>{
            const lc=String(v??'').trim().toLowerCase();
            if(['','slow','normal','fast'].includes(lc))d.shots[si].camera_chain.speed=lc;
          },collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Camera amplitude`,value:shot.camera_chain.amplitude,
          fieldKey:'camera_amplitude',fieldPath:`shots[${si}].camera_chain.amplitude`,shotNumber:shotNum,area:false,autocomplete:'amplitude',
          apply:(d,v)=>{
            const lc=String(v??'').trim().toLowerCase();
            if(['','small','normal','large'].includes(lc))d.shots[si].camera_chain.amplitude=lc;
          },collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Camera subject`,value:shot.camera_chain.subject_followed,
          fieldKey:'camera_subject',fieldPath:`shots[${si}].camera_chain.subject_followed`,shotNumber:shotNum,area:false,autocomplete:'subject',
          apply:(d,v)=>{d.shots[si].camera_chain.subject_followed=v;},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Focus`,value:shot.camera_chain.focus,
          fieldKey:'focus',fieldPath:`shots[${si}].camera_chain.focus`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].camera_chain.focus=v;},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Depth of field`,value:shot.camera_chain.depth_of_field,
          fieldKey:'depth_of_field',fieldPath:`shots[${si}].camera_chain.depth_of_field`,shotNumber:shotNum,area:false,suggestions:sugOf('depth_of_field'),
          apply:(d,v)=>{d.shots[si].camera_chain.depth_of_field=v;},collector:shotFields,
        });
      } else if(tab.key==='detail_effects') {
        this._specField(row,{
          label:`Shot ${shotNum} Physical response`,value:shot.environment_feedback.physical_response,
          fieldKey:'physical_response',fieldPath:`shots[${si}].environment_feedback.physical_response`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].environment_feedback.physical_response=v;},collector:shotFields,
        });
        const effSlot=`${videoId}:${shotNum}:spec_effect`;
        const effCount=Math.max(1,shot.environment_feedback.effects.length,this.effectSlots.get(effSlot)??0);
        for(let ei=0;ei<effCount;ei++) {
          const eff=shot.environment_feedback.effects[ei]??{trigger:'',effect:'',motion:'',response:''};
          const ensure=(d)=>{
            while(d.shots[si].environment_feedback.effects.length<=ei) {
              d.shots[si].environment_feedback.effects.push({trigger:'',effect:'',motion:'',response:''});
            }
            return d.shots[si].environment_feedback.effects[ei];
          };
          for(const [subK,fKey,suffix] of [
            ['trigger','effect_trigger',`Effect ${ei+1} trigger`],
            ['effect','effect',`Effect ${ei+1}`],
            ['motion','effect_motion',`Effect ${ei+1} motion`],
            ['response','effect_response',`Effect ${ei+1} response`],
          ]) {
            this._specField(row,{
              label:`Shot ${shotNum} ${suffix}`,value:eff[subK],
              fieldKey:fKey,fieldPath:`shots[${si}].environment_feedback.effects[${ei}].${subK}`,shotNumber:shotNum,itemIndex:ei+1,
              apply:(d,v)=>{ensure(d)[subK]=v;},collector:shotFields,
            });
          }
        }
        row.append(button(`Add Shot ${shotNum} effect`,()=>{this.effectSlots.set(effSlot,effCount+1);this.render();}));
      } else if(tab.key==='detail_lighting') {
        for(const [subK,label] of [
          ['lighting','Lighting'],['light_direction','Light direction'],['colour_contrast','Colour and contrast'],
          ['reflections','Reflections'],['atmosphere','Atmosphere'],['materials','Materials'],
        ]) {
          this._specField(row,{
            label:`Shot ${shotNum} ${label}`,value:shot.lighting[subK],
            fieldKey:subK,fieldPath:`shots[${si}].lighting.${subK}`,shotNumber:shotNum,
            apply:(d,v)=>{d.shots[si].lighting[subK]=v;},collector:shotFields,
          });
        }
      } else if(tab.key==='detail_acting') {
        this._specField(row,{
          label:`Shot ${shotNum} Subject / Scene`,value:shot.subject_state.summary,
          fieldKey:'subject_state_summary',fieldPath:`shots[${si}].subject_state.summary`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].subject_state.summary=v;},collector:shotFields,
        });
        for(const [subK,label] of [
          ['gaze','Gaze'],['expression','Expression'],['breathing','Breathing'],['posture','Posture'],['hands','Hands'],
        ]) {
          this._specField(row,{
            label:`Shot ${shotNum} ${label}`,value:shot.subject_state[subK],
            fieldKey:subK,fieldPath:`shots[${si}].subject_state.${subK}`,shotNumber:shotNum,
            apply:(d,v)=>{d.shots[si].subject_state[subK]=v;},collector:shotFields,
          });
        }
      } else if(tab.key==='detail_continuity') {
        this._specField(row,{
          label:`Shot ${shotNum} Continuity`,value:shot.continuity.continuity,
          fieldKey:'continuity',fieldPath:`shots[${si}].continuity.continuity`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].continuity.continuity=v;},collector:shotFields,
        });
        this._specField(row,{
          label:`Shot ${shotNum} Recovery`,value:shot.continuity.recovery,
          fieldKey:'recovery',fieldPath:`shots[${si}].continuity.recovery`,shotNumber:shotNum,
          apply:(d,v)=>{d.shots[si].continuity.recovery=v;},collector:shotFields,
        });
        const link=el('div','h3pf-chain-link');
        link.append(
          el('span',null,shot.action_chain.final_state?`Final state (from Action): ${shot.action_chain.final_state}`:'Final state lives at the end of the Action chain.'),
          button('Edit Final state in Action',()=>{
            this.section='detail_action';this.render();
            this.controls.get(`Shot ${shotNum} Final state`)?.focus?.({preventScroll:true});
          }),
        );
        row.append(link);
      }

      if(shotFields.length&&this.assist.canAssist()) {
        this.assist.attachBlock(row,head,{
          id:`${videoId}:block:${tab.key}:shot-${shotNum}`,blockKey:tab.key,scope:'shot',shotNumber:shotNum,
          label:`Shot ${shotNum} ${tab.title} block`,fields:shotFields,
          onAccept:proposals=>this._applySpecBlockFields(shotFields,proposals),
        });
        allFields.push(...shotFields);
      }
    });
    if(spec.shots.length>=2&&allFields.length&&this.assist.canAssist()) {
      const head=el('div','h3pf-block-head');head.append(el('strong',null,`All shots — ${tab.title}`));parent.prepend(head);
      this.assist.attachBlock(parent,head,{
        id:`${videoId}:block:${tab.key}:tab`,blockKey:tab.key,scope:'tab',shotNumber:null,
        label:`All shots — ${tab.title}`,fields:allFields,
        onAccept:proposals=>this._applySpecBlockFields(allFields,proposals),
      });
    }
  }
  _specSubjectsTab(parent,spec) {
    const collector=[];
    const renderDefRow=(def,idx,isDraft,draftKey)=>{
      const row=el('div','h3pf-row');parent.append(row);
      const val=isDraft?(this.drafts.get(draftKey)?.value??def):def;
      const update=(patch,{structural=false,rerender=false}={})=>{
        if(isDraft) {
          const next={...val,...patch};
          if(next.target&&(next.description?.trim()||(next.type&&next.type!=='subject'))) {
            this._mutateSpec(draft=>{
              draft.subject_definitions.push({target:next.target,description:next.description??'',sources:next.sources??[]});
            },{structural:true,rerender:false});
            this.newRows=this.newRows.filter(r=>r.key!==draftKey);
            this.drafts.delete(draftKey);
            this.render();
          } else {
            this.drafts.set(draftKey,{value:next});
            const pending=this.newRows.find(r=>r.key===draftKey);
            if(pending)pending.value=next;
            if(rerender)this.render();
          }
          return;
        }
        this._mutateSpec(draft=>{
          if(draft.subject_definitions[idx])Object.assign(draft.subject_definitions[idx],patch);
        },{structural,rerender});
      };
      if(isDraft) {
        this.field(row,'Definition type',val.type??'subject',type=>{
          const max=Math.max(0,...spec.subject_definitions.map(d=>Number(/<Subject (\d+)>/.exec(d.target)?.[1]??0)));
          const target=type==='subject'?`<Subject ${max+1}>`:'';
          update({type,target},{rerender:true});
        },{options:[['subject','Subject'],['image','Picture'],['video','Video'],['audio','Audio']]});
        if(val.type&&val.type!=='subject') {
          this.field(row,'Definition target',val.target,target=>update({target},{rerender:true}),{
            options:(this.editor.referenceOptions?.()??[]).filter(r=>r.name.startsWith(val.type)).map(r=>['@'+r.name,r.title||r.name]),
          });
        }
      }
      row.append(el('strong',null,val.target||''));
      const sources=isDraft?(val.sources??[]):(this.drafts.get('spec-def-src:'+idx)?.sources??val.sources??[]);
      const defActions=[
        this._iconAction('addSource','Add source',()=>{
          const nextSources=[...sources,{slot:'',role:''}];
          if(isDraft){update({sources:nextSources},{rerender:true});}
          else {
            this.drafts.set('spec-def-src:'+idx,{sources:nextSources});
            this.render();
          }
        }),
        ...(this.editor.box()?.cast?.[val.target]?[this._iconAction('unlink','Unlink from Cast',async()=>{
          await this.editor.cast.change({action:'apply',bible:this.editor.state.bible,links:{[this.editor.box().id]:{[val.target]:null}}});
        })]:[]),
        this._trashAction('Remove entry',()=>{
          if(!isDraft&&this.editor.box()?.cast?.[val.target]){this.draftMessage('Unlink this subject from Cast before deleting its definition.');return;}
          if(isDraft){this.newRows=this.newRows.filter(r=>r.key!==draftKey);this.drafts.delete(draftKey);this.render();return;}
          this._mutateSpec(draft=>{draft.subject_definitions.splice(idx,1);},{structural:true,rerender:true});
        }),
      ];
      const descLabel=`${val.target} description`;
      if(isDraft) {
        this.field(row,descLabel,val.description??'',description=>update({description}),{area:true,actions:defActions});
      } else {
        this._specField(row,{
          label:descLabel,value:val.description,fieldKey:'subject_description',
          fieldPath:`subject_definitions[${idx}].description`,itemLabel:val.target,
          actions:defActions,clearable:false,
          apply:(draft,v)=>{if(draft.subject_definitions[idx])draft.subject_definitions[idx].description=v;},
          collector,
        });
      }
      sources.forEach((src,at)=>{
        const updateSrc=(patch)=>{
          const nextSources=sources.map((s,i)=>i===at?{...s,...patch}:s);
          if(isDraft){update({sources:nextSources});return;}
          if(nextSources.every(s=>s.slot)) {
            this.drafts.delete('spec-def-src:'+idx);
            this._mutateSpec(draft=>{if(draft.subject_definitions[idx])draft.subject_definitions[idx].sources=nextSources;},{structural:true,rerender:true});
          } else {
            this.drafts.set('spec-def-src:'+idx,{sources:nextSources});
          }
        };
        const removeSrc=()=>{
          const nextSources=sources.filter((_,i)=>i!==at);
          if(isDraft){update({sources:nextSources},{rerender:true});return;}
          if(nextSources.every(s=>s.slot)) {
            this.drafts.delete('spec-def-src:'+idx);
            this._mutateSpec(draft=>{if(draft.subject_definitions[idx])draft.subject_definitions[idx].sources=nextSources;},{structural:true,rerender:true});
          } else {
            this.drafts.set('spec-def-src:'+idx,{sources:nextSources});
            this.render();
          }
        };
        this.field(row,`${val.target} source ${at+1}`,src.slot,slot=>updateSrc({slot}),{
          options:(this.editor.referenceOptions?.()??[]).map(r=>[r.name,r.title||r.name]),
          actions:[this._trashAction(`Remove ${val.target} source ${at+1}`,removeSrc)],
        });
        this.field(row,`${val.target} source ${at+1} role`,src.role,role=>updateSrc({role}),{suggestions:['appearance','environment','clothing','style','object','pose']});
      });
    };
    spec.subject_definitions.forEach((def,idx)=>renderDefRow(def,idx,false,null));
    const pending=this.newRows.filter(r=>r.section==='subject_definitions');
    pending.forEach(d=>renderDefRow(d.value,null,true,d.key));
    if(!spec.subject_definitions.length&&!pending.length)parent.append(el('p','h3ct-hint','Empty. Add only the fields this clip needs.'));
    const footer=el('div','h3pf-section-footer');
    if(this.editor.state.bible&&this.editor.cast)footer.append(this.editor.cast.scheduleAdd(this.editor.box()));
    else footer.append(button('Open Cast',()=>this.editor.cast?.open?.(null)));
    const addBtn=button('Add subject / reference',()=>{
      const max=Math.max(0,...spec.subject_definitions.map(d=>Number(/<Subject (\d+)>/.exec(d.target)?.[1]??0)),
        ...[...(this.editor.state.prompt??'').matchAll(/<Subject (\d+)>/g)].map(m=>Number(m[1])));
      const draftKey='spec-def:new:'+ ++ids;
      const val={type:'subject',target:`<Subject ${max+1}>`,description:'',sources:[]};
      this.newRows.push({section:'subject_definitions',kind:'definition',key:draftKey,value:val});
      this.drafts.set(draftKey,{value:val});
      this.render();
    });
    addBtn.title='Add a new Subject, Picture, Video, or Audio definition to subject_definitions';
    this.controlsByPath.set('subject_definitions',addBtn);
    footer.append(addBtn);
    parent.append(footer);
    if(collector.length&&this.assist.canAssist()) {
      const head=el('div','h3pf-block-head');head.append(el('strong',null,'Subjects & references'));parent.prepend(head);
      this.assist.attachBlock(parent,head,{
        id:`${this.editor.video().id}:block:subject_definitions:tab`,blockKey:'subject_definitions',scope:'tab',shotNumber:null,
        label:'Subjects & references',fields:collector,onAccept:proposals=>this._applySpecBlockFields(collector,proposals),
      });
    }
  }
  _specSummaryTab(parent,spec) {
    const row=el('div','h3pf-row');parent.append(row);
    this.field(row,'Task types',spec.task_types??[],chosen=>{
      this._mutateSpec(draft=>{
        const custom=(draft.task_types??[]).filter(t=>!SUMMARY_TASKS.includes(t));
        draft.task_types=[...chosen,...custom];
      },{structural:true});
    },{options:SUMMARY_TASKS,multiple:true});
    const custom=(spec.task_types??[]).filter(t=>!SUMMARY_TASKS.includes(t));
    this.field(row,'Custom task types',custom.join(' + '),text=>{
      this._mutateSpec(draft=>{
        const std=(draft.task_types??[]).filter(t=>SUMMARY_TASKS.includes(t));
        draft.task_types=[...std,...text.split(/\s*\+\s*/).filter(Boolean)];
      });
    });
    this._specField(row,{
      label:'Summary',value:spec.summary,fieldKey:'summary',fieldPath:'summary',
      placeholder:'High-level story/subject intent (keep camera-free)…',
      apply:(draft,v)=>{draft.summary=v;},
    });
  }
  _specRetentionTab(parent,spec) {
    const collector=[];
    const targets=[...new Set([
      ...spec.subject_definitions.map(d=>d.target),
      ...(this.editor.referenceOptions?.()??[]).map(r=>'@'+r.name),
    ].filter(Boolean))];
    const shotNums=spec.shots.map(s=>s.number);
    const renderRet=(item,idx,isDraft,draftKey)=>{
      const row=el('div','h3pf-row');parent.append(row);
      const val=isDraft?(this.drafts.get(draftKey)?.value??item):item;
      const key=isDraft?draftKey:`spec-ret:${idx}`;
      const update=(patch,{structural=false,rerender=false}={})=>{
        if(isDraft) {
          const next={...val,...patch};
          if(next.target&&next.relationship?.trim()) {
            this._mutateSpec(draft=>{draft.retention_analysis.push(next);},{structural:true,rerender:false});
            this.newRows=this.newRows.filter(r=>r.key!==draftKey);
            this.drafts.delete(draftKey);
            this.render();
          } else {
            this.drafts.set(draftKey,{value:next});
            const pending=this.newRows.find(r=>r.key===draftKey);
            if(pending)pending.value=next;
            if(rerender)this.render();
          }
          return;
        }
        this._mutateSpec(draft=>{if(draft.retention_analysis[idx])Object.assign(draft.retention_analysis[idx],patch);},{structural,rerender});
      };
      const targetOpts=[...new Set([...targets,val.target].filter(Boolean))];
      const removeRet=()=>{
        if(isDraft){this.newRows=this.newRows.filter(r=>r.key!==draftKey);this.drafts.delete(draftKey);this.render();return;}
        this._mutateSpec(draft=>{draft.retention_analysis.splice(idx,1);},{structural:true,rerender:true});
      };
      this.field(row,'Reference',val.target,target=>update({target},{structural:true}),{options:targetOpts,actions:[this._trashAction('Remove entry',removeRet)]});
      this.field(row,'Appears in shots',val.shots??[],shots=>update({shots:shots.map(Number)},{structural:true}),{options:shotNums.map(n=>[n,`Shot ${n}`]),multiple:true});
      this.field(row,'Reference role or scope',val.scope??'',scope=>update({scope}),{suggestions:['first frame','keyframe','last frame','composition','storyboard','cut and pacing structure']});
      const markers=/^@(?:audio|video_audio)/.test(val.target)?RETENTION_AUDIO:RETENTION_VISUAL;
      const custom=this.customRelationships.has(key)||!!val.relationship&&!markers.includes(val.relationship);
      this.field(row,'Relationship',custom?'__custom':val.relationship,relationship=>{
        if(relationship==='__custom'){this.customRelationships.add(key);this.render();return;}
        this.customRelationships.delete(key);update({relationship},{structural:true,rerender:custom});
      },{options:[...markers.map(m=>[m,m[0].toUpperCase()+m.slice(1).replaceAll('_',' ')]),['__custom','Custom…']]});
      if(custom) {
        this.field(row,'Custom relationship',markers.includes(val.relationship)?'':val.relationship,relationship=>update({relationship}));
        row.append(el('small','h3ct-hint','Outside the expected H3 vocabulary; written as typed.'));
      }
      if(isDraft) {
        this.field(row,'Retention details',val.detail??'',detail=>update({detail}),{area:true});
      } else {
        this._specField(row,{
          label:'Retention details',value:val.detail,fieldKey:'retention_details',
          fieldPath:`retention_analysis[${idx}].detail`,itemLabel:val.target,
          apply:(draft,v)=>{if(draft.retention_analysis[idx])draft.retention_analysis[idx].detail=v;},
          collector,
        });
      }
    };
    spec.retention_analysis.forEach((item,idx)=>renderRet(item,idx,false,null));
    const pending=this.newRows.filter(r=>r.section==='retention_analysis');
    pending.forEach(d=>renderRet(d.value,null,true,d.key));
    if(!spec.retention_analysis.length&&!pending.length)parent.append(el('p','h3ct-hint','Empty. Add only the fields this clip needs.'));
    const footer=el('div','h3pf-section-footer');
    footer.append(button('Add retention',()=>{
      const draftKey='spec-ret:new:'+ ++ids;
      const val={target:'',shots:[],scope:'',relationship:'',detail:''};
      this.newRows.push({section:'retention_analysis',kind:'retention',key:draftKey,value:val});
      this.drafts.set(draftKey,{value:val});
      this.render();
    }));
    parent.append(footer);
    if(collector.length&&this.assist.canAssist()) {
      const head=el('div','h3pf-block-head');head.append(el('strong',null,'Reference retention'));parent.prepend(head);
      this.assist.attachBlock(parent,head,{
        id:`${this.editor.video().id}:block:retention_analysis:tab`,blockKey:'retention_analysis',scope:'tab',shotNumber:null,
        label:'Reference retention',fields:collector,onAccept:proposals=>this._applySpecBlockFields(collector,proposals),
      });
    }
  }
  _specSoundscapeTab(parent,spec) {
    const collector=[];
    const row=el('div','h3pf-row');parent.append(row);
    this._specField(row,{
      label:'Soundscape',value:spec.overall_soundscape,fieldKey:'overall_soundscape',fieldPath:'overall_soundscape',
      placeholder:'Ambient soundscape across this clip (leave empty for N/A)…',
      apply:(draft,v)=>{draft.overall_soundscape=v;},collector,
    });
    spec.shots.forEach((shot,si)=>{
      const shotNum=shot.number??(si+1);
      const sRow=el('section','h3pf-row');sRow.setAttribute('aria-label',`Scene sound in Shot ${shotNum}`);
      sRow.append(el('strong',null,`Shot ${shotNum}`));parent.append(sRow);
      this._specField(sRow,{
        label:`Shot ${shotNum} Scene sound`,value:shot.scene_sound,fieldKey:'scene_sound',
        fieldPath:`shots[${si}].scene_sound`,shotNumber:shotNum,
        apply:(draft,v)=>{draft.shots[si].scene_sound=v;},collector,
      });
    });
    if(collector.length&&this.assist.canAssist()) {
      const head=el('div','h3pf-block-head');head.append(el('strong',null,'Soundscape block'));parent.prepend(head);
      this.assist.attachBlock(parent,head,{
        id:`${this.editor.video().id}:block:overall_soundscape:tab`,blockKey:'overall_soundscape',scope:'tab',shotNumber:null,
        label:'Soundscape block',fields:collector,onAccept:proposals=>this._applySpecBlockFields(collector,proposals),
      });
    }
  }
  _specMusicTab(parent,spec) {
    const row=el('div','h3pf-row');parent.append(row);
    this._specField(row,{
      label:'Background music',value:spec.non_diegetic_music,fieldKey:'non_diegetic_music',fieldPath:'non_diegetic_music',
      placeholder:'Non-diegetic score / music cues (leave empty for N/A)…',
      apply:(draft,v)=>{draft.non_diegetic_music=v;},
    });
  }
  _specAlignmentTab(parent,spec) {
    spec.alignment.forEach((line,i)=>{
      const row=el('div','h3pf-row');parent.append(row);
      this.field(row,`Alignment ${i+1}`,line,text=>{
        this._mutateSpec(draft=>{draft.alignment[i]=text;});
      },{area:true,actions:[this._trashAction('Remove entry',()=>{
        this._mutateSpec(draft=>{draft.alignment.splice(i,1);},{structural:true,rerender:true});
      })]});
    });
  }
  _specTabEmpty(name,spec) {
    if(name==='subject_definitions')return !spec.subject_definitions.length;
    if(name==='summary')return !(spec.summary||spec.task_types.length);
    if(name==='retention_analysis')return !spec.retention_analysis.length;
    if(name==='shots')return !(spec.style||spec.shots.some(s=>s.subject_state.summary||s.action_chain.primary_action||s.composition.framing||s.composition.shot_size||s.camera_chain.movement||s.camera_chain.secondary_movement||s.style||s.dialogue.length||s.scene_sound));
    if(name==='overall_soundscape')return !(spec.overall_soundscape||spec.shots.some(s=>s.scene_sound));
    if(name==='non_diegetic_music')return !spec.non_diegetic_music;
    if(name==='alignment')return !spec.alignment.length;
    if(name==='detail_action')return !spec.shots.some(s=>s.action_chain.initial_state||s.action_chain.trigger||s.action_chain.primary_action||s.action_chain.additional_actions.length||s.action_chain.displacement||s.action_chain.contact_or_reaction||s.action_chain.final_state);
    if(name==='detail_camera')return !spec.shots.some(s=>s.composition.shot_size||s.composition.framing||s.camera_chain.position||s.camera_chain.movement||s.camera_chain.direction||s.camera_chain.secondary_movement||s.camera_chain.secondary_direction||s.camera_chain.speed||s.camera_chain.amplitude||s.camera_chain.subject_followed||s.camera_chain.focus||s.camera_chain.depth_of_field);
    if(name==='detail_effects')return !spec.shots.some(s=>s.environment_feedback.physical_response||s.environment_feedback.effects.length);
    if(name==='detail_lighting')return !spec.shots.some(s=>Object.values(s.lighting).some(Boolean));
    if(name==='detail_acting')return !spec.shots.some(s=>Object.values(s.subject_state).some(Boolean));
    if(name==='detail_continuity')return !spec.shots.some(s=>s.continuity.continuity||s.continuity.recovery||s.action_chain.final_state);
    return true;
  }
  _countHiddenAdvancedFields(spec) {
    let n=0;
    for(const s of spec.shots) {
      for(const k of ['initial_state','trigger','displacement','contact_or_reaction','final_state'])if(s.action_chain[k])n++;
      for(const k of ['gaze','expression','breathing','posture','hands'])if(s.subject_state[k])n++;
      if(s.environment_feedback.physical_response)n++;
      n+=s.environment_feedback.effects.length;
      for(const k of ['light_direction','colour_contrast','reflections','atmosphere','materials'])if(s.lighting[k])n++;
      if(s.continuity.continuity)n++;
      if(s.continuity.recovery)n++;
    }
    return n;
  }
  render() {
    const video=this.editor.video?.();
    if(!video){this.destroy();this.cameraPicker?.close?.();this.assist.reset();return;}
    if(this._presetsVideoId!==undefined&&this._presetsVideoId!==video.id) {
      this._lastPresetTitle='';
      if(this._presetsOpen)this._closePresetsPopover();
    }
    this._presetsVideoId=video.id;
    if(this.cameraPicker?.isOpen?.()&&(video.id!==this._pickerCtx?.videoId||this.editor.readOnly?.length)){this.cameraPicker.close();}
    if(!this._aiStatusRequested&&this.editor.host?.refreshTextAiStatus&&!this.editor.host?.aiSettingsChecked?.()){
      this._aiStatusRequested=true;this.editor.host.refreshTextAiStatus();
    }
    this.assist.beginRender(video.id);
    const active=document.activeElement,key=this.root.contains(active)?active.dataset?.key:null;
    const selection=key&&typeof active.selectionStart==='number'?[active.selectionStart,active.selectionEnd]:null;
    const savedScroll=[];
    for(let p=this.root.parentNode;p;p=p.parentNode)if((p.scrollTop||0)>0)savedScroll.push([p,p.scrollTop]);
    this.source=video.prompt;this.root.disabled=!!this.editor.readOnly?.length;this.controls.clear();this.controlsByPath.clear();
    const specMode=this._usesSpecMode(video);
    const spec=specMode?this._currentSpec(video):null;
    const parsed=specMode?null:readPromptFields(this.source,{tags:this.tags()});
    const cues=specMode?[]:parsed.sections.flatMap(s=>s.entries.map(entry=>({section:s.key,entry})))
      .filter(({entry})=>entry.kind==='cue'&&SHOT_FIELDS.find(f=>f.key===entry.value.key)?.advanced&&entry.value.text.trim());
    this._lastCues=cues;
    const pin=this.advancedPins.get(video.id);
    const isAdvancedPeek=specMode&&this._isStructured(video)&&!spec.advanced&&pin===true&&!this.editor.readOnly?.length;
    if(specMode) {
      this.advanced=this.editor.readOnly?.length&&pin!==undefined?pin:(this._isStructured(video)?Boolean(spec.advanced)||pin===true:pin===true);
    } else {
      this.advanced=this.editor.readOnly?.length&&pin!==undefined?pin:cues.length>0||pin===true;
    }
    const visual=specMode?'shots':(parsed.sections.some(s=>s.key==='detailed_description')
      ||(parsed.sections.some(s=>['subject_definitions','summary','retention_analysis'].includes(s.key))
        &&!parsed.sections.some(s=>s.key==='integrated_multimodal_description'))
      ?'detailed_description':'integrated_multimodal_description');
    const shotEntries=specMode?[]:parsed.sections.filter(s=>s.key===visual).flatMap(s=>s.entries);
    const keys=specMode
      ?['subject_definitions','summary','retention_analysis','shots',...(this.advanced?DETAIL_TABS.map(t=>t.key):[]),'overall_soundscape','non_diegetic_music',...(spec.alignment.length?['alignment']:[])]
      :['subject_definitions','summary','retention_analysis',visual,...this.advanced?DETAIL_TABS.map(t=>t.key):[],'overall_soundscape','non_diegetic_music',...(parsed.sections.some(s=>s.key==='existing'||s.key==='alignment')?['existing']:[])];
    this._currentKeys=keys;
    if(specMode&&(this.section==='detailed_description'||this.section==='integrated_multimodal_description'))this.section='shots';
    if(!specMode&&this.section==='shots')this.section=visual;
    this.section??=specMode?(spec.subject_definitions.length?'subject_definitions':'shots'):(parsed.sections[0]?.key??visual);
    if(!specMode&&this.section==='alignment')this.section='existing';
    if(!keys.includes(this.section))this.section=visual;
    const hasSceneSound=specMode?false:shotEntries.some(e=>e.kind==='cue'&&e.value.key==='scene_sound'&&e.value.text.trim());
    const shell=this._ensureShell();
    this._a11yPrefix??=`h3pf-${++nextPromptFormId}`;
    const {legend,tabs,syncTabScroll,tabPool,advanced,legacyBanner,convertBtn,aiBtn,noticeEl,noticeText,advPeekEl,panel}=shell;
    let activeTabEl=null;
    const activeTabs=[];
    const tabEntries=[];
    for(const name of keys) {
      let tab=tabPool.get(name);
      if(!tab) {
        tab=button('',()=>{if(!this.canLeave())return;this.section=name;this.render();});
        const detailMeta=DETAIL_TABS.find(t=>t.key===name);
        decorateIcon(tab,detailMeta?.icon??SECTION_ICONS[name]??'text',titleOf(name),{text:true});
        tab.setAttribute('role','tab');
        tabPool.set(name,tab);
      }
      tab.hidden=false;
      const detailMeta=DETAIL_TABS.find(t=>t.key===name);
      const isEmpty=specMode
        ?this._specTabEmpty(name,spec)
        :(detailMeta?!shotEntries.some(e=>e.kind==='cue'&&detailMeta.fields.includes(e.value.key)&&e.value.text.trim())
          :!(parsed.sections.filter(s=>s.key===name).some(s=>s.entries.some(e=>e.range.before.trim()))||name==='overall_soundscape'&&hasSceneSound));
      tab.classList.toggle('empty',isEmpty);
      if(name===this.section)activeTabEl=tab;
      activeTabs.push(tab);
      tabEntries.push({key:name,tab});
    }
    syncChildren(tabs,activeTabs);
    this.controls.set('Advanced',advanced.head);
    const hiddenCount=specMode?(this._isStructured(video)&&!this.advanced?this._countHiddenAdvancedFields(spec):0):(!this.advanced?cues.length:0);
    advanced.set(isAdvancedPeek?false:this.advanced,{state:isAdvancedPeek?'Preview (off)':(hiddenCount?`${hiddenCount} hidden`:'')});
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

    const showLegacy=!specMode&&typeof this.editor.convertPromptToStructured==='function';
    legacyBanner.hidden=!showLegacy;
    if(showLegacy) {
      convertBtn.disabled=Boolean(this.editor.readOnly?.length);
      const showAi=Boolean(this.editor.host?.hasTextAi?.()&&this.editor.host?.convertPrompt);
      aiBtn.hidden=!showAi;
      aiBtn.disabled=Boolean(this.editor.readOnly?.length);
    }
    const showNotice=this._conversionNotice?.videoId===video.id;
    noticeEl.hidden=!showNotice;
    if(showNotice)setText(noticeText,this._conversionNotice.text);
    advPeekEl.hidden=!isAdvancedPeek;

    this._syncWarningsBar(specMode&&this._isStructured(video)?spec:null);
    this.syncTriggerWords();
    this._renderPresetsPopover();
    setText(this.note,this.message);
    const hasDrafts=this.hasDrafts();
    this.discardButton.hidden=!hasDrafts;
    const rootChildren=[legend,this._shell.triggerNotice];
    if(showLegacy)rootChildren.push(legacyBanner);
    if(showNotice)rootChildren.push(noticeEl);
    if(isAdvancedPeek)rootChildren.push(advPeekEl);
    rootChildren.push(this._warningsEl,this.note);
    if(hasDrafts)rootChildren.push(this.discardButton);
    rootChildren.push(panel);
    syncChildren(this.root,rootChildren);
    const wantPanelLabel=titleOf(this.section);
    if(panel.getAttribute('aria-label')!==wantPanelLabel)panel.setAttribute('aria-label',wantPanelLabel);
    const tabsKey=keys.join('|');
    if(!this._sectionTabs||this._sectionTabsKey!==tabsKey) {
      this._sectionTabs?.destroy?.();
      this._sectionTabs=bindTablist({
        container:tabs,
        tabs:tabEntries,
        panel,
        activeKey:this.section,
        prefix:this._a11yPrefix,
        label:'Prompt sections',
        canSelect:()=>this.canLeave(),
        onSelect:(nextSection,{viaKeyboard})=>{
          this._focusSectionTab=viaKeyboard?nextSection:null;
          this.section=nextSection;
          this.render();
        },
      });
      this._sectionTabsKey=tabsKey;
    } else {
      this._sectionTabs.sync(this.section);
    }

    const detail=DETAIL_TABS.find(t=>t.key===this.section);
    const canPool=!this.assist.canAssist()&&!this.drafts.size&&!this.newRows.length&&!this.newShot&&(
      specMode
        ? (this.section==='shots'&&video.dialogue!=='manual'&&!spec.shots.some(s=>(s.dialogue?.length??0)>0))
        : (!detail&&this.section!=='overall_soundscape'&&video.dialogue!=='manual'&&!shotEntries.some(e=>e.kind==='dialogue'||e.kind==='existing')&&!(this.section==='subject_definitions'&&this.editor.state.bible&&this.editor.cast))
    );
    const nextPanelKey=canPool?`${specMode?'spec':'legacy'}:${this.section}:${this.editor.readOnly?.length?1:0}`:null;
    if(!canPool||this._panelKey!==nextPanelKey) {
      this._resetPanel();
      this._panelKey=nextPanelKey;
    }
    this._pooling=canPool;
    if(canPool)this._beginPool(panel);
    let body=panel;
    const finish=()=>{
      if(canPool) {
        if(body!==panel)this._endPool(body);
        this._endPool(panel);
      }
      this._pooling=false;
      this.assist.endRender();
      for(const [node,top] of savedScroll)node.scrollTop=top;
      if(this._focusSectionTab){
        const focusTab=this._focusSectionTab;
        this._focusSectionTab=null;
        this._sectionTabs?.focus(focusTab);
      }else{
        const restored=this.controls.get(key);
        if(restored){restored.focus?.({preventScroll:true});if(selection)restored.setSelectionRange?.(...selection);}
      }
      this._suppressAcFocusKey=null;
    };
    if(specMode) {
      if(detail)this._specDetailTab(body,detail,spec);
      else if(this.section==='shots')this._specShotsTab(body,spec);
      else if(this.section==='subject_definitions')this._specSubjectsTab(body,spec);
      else if(this.section==='summary')this._specSummaryTab(body,spec);
      else if(this.section==='retention_analysis')this._specRetentionTab(body,spec);
      else if(this.section==='overall_soundscape')this._specSoundscapeTab(body,spec);
      else if(this.section==='non_diegetic_music')this._specMusicTab(body,spec);
      else if(this.section==='alignment')this._specAlignmentTab(body,spec);
      finish();return;
    }
    if(detail) {
      this.detailTab(body,detail,visual,shotEntries);
      finish();return;
    }
    let includeSoundscape = true;
    if(['summary','overall_soundscape','non_diegetic_music'].includes(this.section)) {
      const selected=promptSections(this.source)?.find(s=>s.key===this.section);
      let block;
      if(canPool) {
        const blockSlot=this._acquire(panel,'include-block',()=>{
          const b=new SwitchSection('Include in prompt',{onToggle:on=>{
            const curVideo=this.editor.video?.();
            if(!curVideo||this.editor.readOnly?.length)return;
            const current=promptSections(curVideo.prompt)?.find(s=>s.key===this.section);
            if(!current)return;
            const stashKey=curVideo.id+':'+this.section;
            const before=curVideo.prompt.slice(current.bodyStart,current.end);
            if(!on)this.sectionStash.set(stashKey,before);
            const text=on?this.sectionStash.get(stashKey)??before:'\n\n';
            const source=curVideo.prompt,next=replacePromptRanges(source,[{start:current.bodyStart,end:current.end,before,text}]);
            this.editor.applyPrompt(source,next,{structural:true});this.render();
          }});
          return {node:b.root,block:b};
        });
        block=blockSlot.block;
        body=block.body;
        this._beginPool(body);
      } else {
        const stashKey=video.id+':'+this.section;
        block=new SwitchSection('Include in prompt',{onToggle:on=>{
          const current=promptSections(video.prompt)?.find(s=>s.key===this.section);
          if(!current||this.editor.readOnly?.length)return;
          const before=video.prompt.slice(current.bodyStart,current.end);
          if(!on)this.sectionStash.set(stashKey,before);
          const text=on?this.sectionStash.get(stashKey)??before:'\n\n';
          const source=video.prompt,next=replacePromptRanges(source,[{start:current.bodyStart,end:current.end,before,text}]);
          this.editor.applyPrompt(source,next,{structural:true});this.render();
        }});
        body.append(block.root);body=block.body;
      }
      const on=!selected||selected.fields.some(f=>f.value.trim());
      if(this.section==='overall_soundscape')includeSoundscape=on;
      block.set(on);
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
    const kind=this.section==='subject_definitions'?'definition':this.section==='retention_analysis'?'retention':this.section==='summary'?'summary':'existing';
    if(canPool) {
      const emptySlot=this._acquire(body,'empty-hint',()=>({node:el('p','h3ct-hint','Empty. Add only the fields this clip needs.')}));
      emptySlot.node.hidden=shown>0;
      const footerSlot=this._acquire(body,'section-footer',()=>{
        const f=el('div','h3pf-section-footer');
        if(this.section==='subject_definitions') {
          f.append(button('Open Cast',()=>this.editor.cast?.open?.(null)));
        }
        if(this.section!=='existing') {
          const addBtn=button(kind==='definition'?'Add subject / reference':kind==='retention'?'Add retention':kind==='summary'?'Add summary':'Add text',()=>{
            const max=Math.max(0,...[...`${this.source} ${this.editor.state.prompt??''}`.matchAll(/<Subject (\d+)>/g)].map(m=>Number(m[1])));
            const value=kind==='definition'?{target:`<Subject ${max+1}>`,description:'',sources:[]}:kind==='retention'?{target:'',shots:[],scope:'',relationship:'',detail:''}:kind==='summary'?{taskTypes:[],text:''}:{text:''};
            const draft={section:this.section,kind,key:'new:'+ ++ids,value};this.newRows.push(draft);this.drafts.set(draft.key,{value});this.render();
          });
          if(kind==='definition')addBtn.title='Add a new Subject, Picture, Video, or Audio definition to subject_definitions';
          f.append(addBtn);
        }
        return {node:f};
      });
      footerSlot.node.hidden=!footerSlot.node.childNodes.length;
    } else {
      if(!shown)body.append(el('p','h3ct-hint','Empty. Add only the fields this clip needs.'));
      const footer=el('div','h3pf-section-footer');
      if(this.section==='subject_definitions') {
        if(this.editor.state.bible&&this.editor.cast)footer.append(this.editor.cast.scheduleAdd(this.editor.box()));
        else footer.append(button('Open Cast',()=>this.editor.cast?.open?.(null)));
      }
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
    }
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
