// Marker images own editable still prompts, candidates and the acceptance transaction. Queue recovery belongs to the host.
import {frameTargets, applyFrameGuide, endpointGuide, endpointReference, resolveLoopTargetInfo} from './h3c_shot_preview.mjs?v=e971cafb290f';
import {parseState, serialize, newSeed, isFresh, continuingFollower, isLoopClosing, isLoopEnabled, firstClipIndex, lastClipIndex} from './h3c_timeline_model.mjs?v=e971cafb290f';
import {StillPromptPreparation,preparedStillPrompt} from './h3c_still_prompt_preparation.mjs?v=122c7ed509a9';

import {seedValue} from './h3c_project.mjs?v=13b1a5354f5a';
import {decorateIcon,icon,setIconLabel} from './h3c_icons.mjs?v=f6b3f1bd27c2';
import {openImageLightbox} from './h3c_reference_pictures.mjs?v=930935229f1d';
import {setText,syncChildren} from './h3c_dom.mjs?v=59dbfd6fe908';
import {SwitchSection} from './h3c_switch_section.mjs?v=3555e2f9c2d9';
import {promptSections} from './h3c_prompt_sections.mjs?v=1f35473e5668';
import {OPTIONAL_SOCKET_COPY, formatUnwiredSocketGuidance, missingSocketFromError} from './h3c_copy.mjs?v=9c6375399648';

const MEMORY_LABELS = {scene: 'Same scene', scene_tail: 'Scene tail', selected: 'Selected moments', cast: 'Cast'};
const key = target => target?.kind === 'shot' ? `shot:${target.shot}` : (target?.kind ?? '');
export const targetLabel = target => target?.kind === 'shot' ? `Shot ${target.shot}` : target?.kind === 'last' ? 'Last' : target?.kind === 'patch_frame' ? `Patch f${target.frame ?? 0}` : 'First';
const itemTarget = item => item.target ?? (item.shot === 1 ? {kind:'first'} : {kind:'shot',shot:item.shot});
import {acceptSceneAnchor,selectSceneAnchor,sceneAnchor} from './h3c_still_scene.mjs?v=0906bb5de9d7';
import {registerEditorForCapture} from './h3c_frame_capture.mjs?v=3b8a9fc96118';

const guideLabel = (state, guide) => {
  const index=state.boxes.findIndex(box=>box.id===guide.box);
  return `Clip ${index<0?guide.box:index+1} · ${targetLabel(guide.target)}`;
};

// A status flag describes matching settings. Saved video presence (also in archived takes) answers the boundary question.
export function boundarySnapshot(state, boxId, status, lists) {
  const index = state.boxes.findIndex(box => box.id === boxId);
  const a = state.boxes[index - 1]?.id, b = state.boxes[index]?.id;
  const rendered = id => !!status?.boxes?.find(box => box.id === id)?.video?.file
    || !!lists[id]?.in_use || (lists[id]?.takes ?? []).some(take => !!take.video);
  const result = {a,b,renderedA:!!a && rendered(a),renderedB:!!b && rendered(b)};
  const previous = status?.boxes?.find(box => box.id === a), selected = lists[a]?.in_use;
  if (selected?.created && previous?.video?.file?.v === selected.created && previous.thumb?.v === selected.created)
    result.ending = {box:a,take:String(selected.created),created:selected.created,file:structuredClone(previous.thumb)};
  return result;
}

function el(tag, text, className) {
  const node = document.createElement(tag);if (text != null) node.textContent=text;if (className) node.className=className;return node;
}
function field(label, control) {
  const node=el('label',null,'h3ct-field');node.hidden=control.hidden;node.style.cssText='flex-direction:column;align-items:stretch';node.append(el('span',label,'h3ct-label'),control);return node;
}
function button(label, run) {
  const node=el('button',label,'h3ct-button');node.type='button';
  node.addEventListener('click',event=>{event.preventDefault();Promise.resolve().then(run).catch(error=>node.dispatchEvent(
    new CustomEvent('h3c-image-error',{bubbles:true,detail:error.message})));});return node;
}

// An image file dropped on `node` goes to onFile. The zone keeps file drops to itself: ComfyUI loads a file dropped
// anywhere else on the page.
export function imageDrop(node, onFile) {
  const files=event=>event.dataTransfer?.types?.includes('Files');
  const over=on=>node.classList.toggle('h3ct-drop-over',on);
  node.addEventListener('dragover',event=>{if(!files(event))return;event.preventDefault();event.stopPropagation();event.dataTransfer.dropEffect='copy';over(true);});
  node.addEventListener('dragleave',event=>{if(!node.contains(event.relatedTarget))over(false);});
  node.addEventListener('drop',event=>{
    over(false);if(!files(event))return;event.preventDefault();event.stopPropagation();
    const file=[...event.dataTransfer.files].find(item=>item.type.startsWith('image/'));
    if(file)onFile(file);
  });
}

export class FrameImages {
  constructor(editor, {isStillBatchBusy = null} = {}) {
    this.editor=editor;this.host=editor.host;this.target={kind:'first'};this.boxId=null;
    registerEditorForCapture(editor);
    this.isStillBatchBusy=isStillBatchBusy;
    this.root=el('div',null,'h3ct-frame-images');
    this.root.addEventListener('h3c-image-error',event=>this.note(event.detail));
    this.titleEl=el('strong');this.titleEl.tabIndex=-1;this.promptEl=el('textarea',null,'h3ct-text');this.promptEl.rows=5;
    this.promptEl.setAttribute('aria-label','Frame image prompt');
    this.promptEl.placeholder='Leave blank to use the clip video prompt.';
    this.sourcePins=[];this.continuity=null;
    this.boundaryHintEl=el('p',null,'h3ct-hint');
    this.continuityBody=el('div',null,'h3ct-continuity-body');
    this.continuitySection=new SwitchSection('Continuity',{className:'h3ct-image-continuity',onToggle:on=>{
      this.saveField('still_continuity',on?undefined:'off');
      if(on&&this.host.stillSources) {
        const boxId=this.boxId,target=structuredClone(this.target);
        this.pendingSources=false;
        this.lastSourcesKey=this.sourcesKey(boxId,target);
        const ready=this.sourcesReady=this.loadSources();
        ready.catch(error=>{if(this.sourcesReady===ready&&this.boxId===boxId&&key(this.target)===key(target))this.note(error.message);});
      }
    }});
    this.continuitySection.body.append(this.continuityBody);
    this.seedEl=el('input',null,'h3ct-note');this.seedEl.type='text';this.seedEl.inputMode='numeric';
    this.seedEl.setAttribute('aria-label','Image seed');this.seedEl.placeholder='Random for each candidate';
    this.seedEl.addEventListener('change',()=>{
      this.seedEdited=true;
      const seed=this.seedEl.value===''?undefined:seedValue(this.seedEl.value);
      if(this.seedEl.value!==''&&seed===undefined) {this.note('Image seed must be an unsigned 64-bit integer.');return;}
      this.saveField('still_seed',seed);
    });
    this.promptEl.addEventListener('input',()=>{this.promptEditing=true;this.preparation.invalidate();this.renderGenerateControls();});
    this.promptEl.addEventListener('change',()=>{this.promptEditing=false;this.saveField('still_prompt',this.promptEl.value);});
    this.uploadButton=decorateIcon(button('',()=>this.chooseUpload()),'upload','Upload guide…');
    this.uploadButton.title='Upload a picture as this frame’s guide. You can also drop one on the image.';
    this.generateButton=decorateIcon(button('',()=>this.generate()),'stills','Generate candidates',{text:true});
    this.settingsButton=decorateIcon(button('',async()=>{try{await this.host.openStillGenerator?.();}catch(error){this.note(error.message);}}),'settings','Generator settings');
    this.settingsButton.title='Open the connected generator in the graph to change models, sampler settings or LoRAs.';
    this.settingsButton.hidden=!this.host.openStillGenerator;
    this.generateButton.classList.add('h3ct-primary');
    const actions=el('div',null,'h3ct-row h3ct-image-actions');actions.append(this.generateButton,this.uploadButton,this.settingsButton);
    this.additionalReferencesEl=el('p',null,'h3ct-hint');this.additionalReferencesEl.hidden=true;
    this.acceptedEl=el('div',null,'h3ct-image-hero');imageDrop(this.acceptedEl,file=>{
      const blocked=this.disabledLastMessage();
      if(blocked) {
        this.note(blocked);
        return;
      }
      this.upload(file).catch(error=>this.note(error.message));
    });
    this.candidatesEl=el('div',null,'h3ct-candidates');this.endingEl=el('div',null,'h3ct-row');
    this.recoveryEl=el('div');
    this.noteEl=el('p',null,'h3ct-hint');this.noteEl.setAttribute('role','status');
    this.socketCalloutEl=el('div',null,'h3c-socket-callout');
    const socketCalloutBody=el('div',null,'h3c-socket-callout-body');
    const socketCalloutIcon=el('span','⚠','h3c-socket-callout-icon');
    socketCalloutIcon.setAttribute('aria-hidden','true');
    this.socketCalloutTextEl=el('p',formatUnwiredSocketGuidance('still_image','stillPreparation'),'h3c-socket-callout-text');
    socketCalloutBody.append(socketCalloutIcon,this.socketCalloutTextEl);
    const socketCalloutActions=el('div',null,'h3c-socket-callout-actions');
    this.revealSocketButton=button(OPTIONAL_SOCKET_COPY.still_image.revealLabel,()=>this.host?.revealOptionalSocket?.('still_image'));
    this.revealSocketButton.classList.add('h3ct-primary','h3c-socket-reveal-btn');
    this.revealSocketButton.title=OPTIONAL_SOCKET_COPY.still_image.revealTooltip;
    this.revealSocketButton.hidden=true;
    socketCalloutActions.append(this.revealSocketButton);
    this.socketCalloutEl.append(socketCalloutBody,socketCalloutActions);
    this.socketCalloutEl.hidden=true;
    this.preparation=new StillPromptPreparation(editor,()=>{this.promptEditing=false;this.render();});
    this.promptExcerpt=el('p',null,'h3ct-prompt-excerpt');
    this.promptSummary=el('div',null,'h3ct-prompt-summary');
    this.promptSummary.append(field('Frame image prompt',this.promptEl),this.promptExcerpt);
    this.seedSection=new SwitchSection('Fixed image seed',{className:'h3ct-image-seed',onToggle:on=>{
      this.seedEdited=true;this.seedEl.value=on?String(newSeed()):'';this.saveField('still_seed',on?seedValue(this.seedEl.value):undefined);
    }});
    this.seedSection.body.append(field('Image seed',this.seedEl));
    this.candidateTitle=el('strong',null,'h3ct-candidate-title');
    this.candidateHint=el('p','Candidates stay separate until you choose Use as guide.','h3ct-hint');
    const head=el('div',null,'h3ct-row h3ct-image-head');head.append(this.titleEl);
    // Candidates sit right under the image so a finished generation can be chosen without scrolling past the prompt.
    this.candidatePicker=el('div',null,'h3ct-candidate-picker');this.candidatePicker.append(this.candidateTitle,this.candidatesEl,this.candidateHint);
    this.root.append(head,this.acceptedEl,this.candidatePicker,actions,this.noteEl,this.socketCalloutEl,this.continuitySection.root,this.boundaryHintEl,this.endingEl,this.additionalReferencesEl,this.promptSummary,
      this.seedSection.root,this.recoveryEl);
    this.candidateCounts=new Map();
  }
  _syncSocketCallout(noteText=this.noteEl?.textContent??'') {
    const canReveal=typeof this.host?.revealOptionalSocket==='function';
    const missingFromNote=missingSocketFromError(noteText)==='still_image';
    const show=canReveal&&(this.recipeAvailable===false||missingFromNote);
    if (this.socketCalloutEl) this.socketCalloutEl.hidden=!show;
    if (this.revealSocketButton) this.revealSocketButton.hidden=!show;
    if (this.socketCalloutTextEl) {
      setText(this.socketCalloutTextEl,formatUnwiredSocketGuidance('still_image','stillPreparation'));
      this.socketCalloutTextEl.hidden=missingFromNote&&Boolean(String(noteText).trim());
    }
  }
  note(text) {
    setText(this.noteEl,text);
    this._syncSocketCallout(text);
    if (this.editor.uploadNote) {setText(this.editor.uploadNote,text);this.editor.uploadNote.hidden=!text;}
  }
  batchBusy() {
    return !!(this.isStillBatchBusy?.() || this.editor?.isStillBatchBusy?.());
  }
  disabledLastFollower(boxId=this.boxId,target=this.target) {
    if(target?.kind!=='last') return null;
    const index=this.editor.state.boxes.findIndex(box=>box.id===boxId);
    return index<0 ? null : continuingFollower(this.editor.state,index);
  }
  isLoopLinkedLast(boxId=this.boxId,target=this.target) {
    if(target?.kind!=='last') return false;
    const index=this.editor.state.boxes.findIndex(box=>box.id===boxId);
    return index>=0 && isLoopClosing(this.editor.state,index);
  }
  disabledLastMessage(boxId=this.boxId,target=this.target,verb='Edit') {
    const index=this.editor.state.boxes.findIndex(box=>box.id===boxId);
    const continuousNext=this.disabledLastFollower(boxId,target);
    if(continuousNext!==null) {
      return `Clip ${index+1}'s Last frame is disabled because Clip ${continuousNext+1} continues it. ${verb} Clip ${continuousNext+1}'s First frame instead.`;
    }
    if(this.isLoopLinkedLast(boxId,target)) {
      const firstNum=(firstClipIndex(this.editor.state)??0)+1;
      return `Clip ${index+1}'s Last frame is linked to Clip ${firstNum}'s First frame because Loop to start is enabled. ${verb} Clip ${firstNum}'s First frame or turn off Loop to start.`;
    }
    return '';
  }
  jumpToTarget(boxIndex,target) {
    const nextBox=this.editor.state.boxes[boxIndex];
    if(!nextBox) return;
    if(typeof this.editor.openStillTarget==='function') {
      this.editor.openStillTarget(nextBox.id,target);
      return;
    }
    this.editor.selected=boxIndex;
    this.editor.selectedShot=target.shot??1;
    this.open(nextBox.id,target,{active:this.isTabActive()});
    this.editor.renderTrack?.();
    this.editor.renderPanel?.();
  }
  live() {
    const editor=this.editor, selectedId=editor.box()?.id;
    const saved=parseState(this.host.read());
    if (serialize(saved)!==serialize(editor.state)) {
      editor.state=saved;
      editor.setRippleMarkers?.(editor.rippleMarkers!==false);
      const index=saved.boxes.findIndex(box=>box.id===selectedId);
      editor.selected=index>=0?index:Math.min(editor.selected,Math.max(0,saved.boxes.length-1));
    }
    return editor.state;
  }
  location(boxId=this.boxId,target=this.target) {
    const state=this.editor.state,index=state.boxes.findIndex(box=>box.id===boxId);
    const resolved=index<0?null:frameTargets(state,index,this.host.context()).find(item=>key(item.target)===key(target));
    if (!resolved) throw new Error('The selected target was removed or its timing is unreadable.');
    return {box:state.boxes[index],index,...resolved};
  }
  sourcesKey(boxId=this.boxId,target=this.target) {
    const rev=this.editor.editRevision;
    return {
      boxId,
      target:key(target),
      context:this.host.referenceContext?.(),
      revision:rev!==undefined?rev:this.host.read?.(),
      status:this.editor.status,
    };
  }
  sameSourcesKey(a,b) {
    return !!a&&!!b&&a.boxId===b.boxId&&a.target===b.target
      &&a.context===b.context&&a.revision===b.revision&&a.status===b.status;
  }
  isTabActive(options={}) {
    if (options.active!==undefined) return !!options.active;
    return this.editor?.activeTab===undefined ? true : this.editor.activeTab==='still';
  }
  open(boxId,target,options={}) {
    if (target.kind==='shot'&&target.shot===1) target={kind:'first'};
    const moved=this.boxId!==boxId||key(this.target)!==key(target);
    const active=this.isTabActive(options);
    if (active) this.host.touchStills?.();
    this.boxId=boxId;this.target=structuredClone(target);
    if (moved) {
      this.endingLoad?.abort();this.endingLoad=null;
      this.sourceLoad?.abort();this.sourceLoad=null;
      this.promptEditing=false;
      this.previousGuide=null;
      this.continuity=null;
      this.sourcePins=[];
      if (this.endingEl.firstChild) this.endingEl.replaceChildren();
      this.lastSourcesKey=null;
      const saved=this.location().box.previews?.find(item=>key(itemTarget(item))===key(target));
      this.controlLoad=null;this.controlsLoading=false;
      this.recipeAvailable=undefined;this.seedEdited=false;this.seedEl.value=saved?.still_seed==null?'':String(saved.still_seed);
      this.note('');
      for(const details of this.root.querySelectorAll(':scope > details')) details.open=false;
      this.pendingControls=true;
      this.pendingEnding=true;
      this.pendingSources=true;
    }
    this.render();
    if (!active) return;
    if (moved||this.pendingControls||(this.recipeAvailable===undefined&&!this.controlsLoading)) {
      this.pendingControls=false;
      this.refreshControls();
    }
    if (moved||this.pendingEnding) {
      this.pendingEnding=false;
      this.showEnding().catch(error=>this.note(error.message));
    }
    const currentKey=this.sourcesKey(boxId,this.target);
    if (options.reload===true||this.pendingSources||this.sourcesFailed||!this.sameSourcesKey(this.lastSourcesKey,currentKey)) {
      this.pendingSources=false;
      this.lastSourcesKey=currentKey;
      const sourcesReady=this.sourcesReady=this.loadSources();sourcesReady.catch(error=>{
        if(this.sourcesReady===sourcesReady&&this.boxId===boxId&&key(this.target)===key(target)) this.note(error.message);
      });
    }
  }
  onTabActivated() {
    if (!this.boxId) return;
    const box=this.editor.state.boxes.find(b=>b.id===this.boxId);
    if (!box) return;
    this.host.touchStills?.();
    if (this.pendingControls||(this.recipeAvailable===undefined&&!this.controlsLoading)) {
      this.pendingControls=false;
      this.refreshControls();
    }
    if (this.pendingEnding) {
      this.pendingEnding=false;
      this.showEnding().catch(error=>this.note(error.message));
    }
    const currentKey=this.sourcesKey(this.boxId,this.target);
    if (this.pendingSources||this.sourcesFailed||!this.sameSourcesKey(this.lastSourcesKey,currentKey)) {
      this.pendingSources=false;
      this.lastSourcesKey=currentKey;
      const boxId=this.boxId,target=structuredClone(this.target);
      const sourcesReady=this.sourcesReady=this.loadSources();sourcesReady.catch(error=>{
        if(this.sourcesReady===sourcesReady&&this.boxId===boxId&&key(this.target)===key(target)) this.note(error.message);
      });
    }
  }
  refreshControls() {
    const box=this.editor.state.boxes.find(box=>box.id===this.boxId);
    if(!box) return;
    const boxId=this.boxId,stamp=key(this.target);
    const ready=this.controlsReady=this.loadControls();
    ready.catch(error=>{
      if(this.controlsReady===ready&&this.boxId===boxId&&key(this.target)===stamp) this.note(error.message);
    });
    return ready;
  }
  async loadControls() {
    if(!this.host.stillControls) return;
    const boxId=this.boxId,stamp=key(this.target);
    const generation=this.host.referenceContext?.(),load=this.controlLoad={};
    this.controlsLoading=true;
    this.controlsFailed=false;
    let controls;
    try {controls=await this.host.stillControls();}
    catch(error) {if(this.controlLoad===load&&generation===this.host.referenceContext?.()&&boxId===this.boxId&&stamp===key(this.target)) this.controlsFailed=true;throw error;}
    finally {if(this.controlLoad===load) this.controlsLoading=false;}
    if(this.controlLoad!==load||generation!==this.host.referenceContext?.()||boxId!==this.boxId||stamp!==key(this.target)) return;
    this.recipeAvailable=!!controls;
    this.generatorLabel=controls?.label;this.adapter=controls?.adapter;this.referenceLabel=controls?.referenceLabel;this.seedScope=controls?.seedScope;
    this.additionalReferences=controls?.additionalReferences??[];this.sceneMaps=controls?.sceneMaps??[];
    this.render();
  }
  saveField(field,value) {
    if(this.disabledLastFollower()!==null||this.isLoopLinkedLast()) return;
    this.live();const {box,frame}=this.location();
    if(field==='still_prompt'&&typeof value==='string') {
      this.promptEditing=false;
    }
    this.host.undoStep?.();
    let saved=box.previews?.find(item=>key(itemTarget(item))===key(this.target));
    if(!saved) (box.previews??=[]).push(saved={target:structuredClone(this.target),frame});
    if(value===undefined) delete saved[field];else saved[field]=value;
    this.editor.commit(false);this.host.undoStep?.();this.render();
  }
  async loadSources() {
    if (!this.host.stillSources) return;
    const box=this.boxId,target=structuredClone(this.target),stamp=key(target),{frame}=this.location(),load=new AbortController();
    const generation=this.host.referenceContext?.();
    this.sourceLoad?.abort();this.sourceLoad=load;this.sourcesFailed=false;
    let result;
    try {
      result=await this.host.stillSources({box,target,frame},{signal:load.signal});
      if (!result.ok) throw new Error(result.error ?? 'Could not read saved continuity sources.');
    } catch(error) {
      if(generation!==this.host.referenceContext?.()||this.sourceLoad!==load||this.boxId!==box||key(this.target)!==stamp) return;
      this.sourcesFailed=true;
      throw error;
    }
    if (generation!==this.host.referenceContext?.()||this.sourceLoad!==load || this.boxId!==box || key(this.target)!==stamp) return;
    this.live?.();
    this.previousGuide=structuredClone(result.guide_source??null);
    this.continuity=structuredClone(result.continuity??null);
    this.sourcePins=structuredClone(result.choices ?? []);
    this.render();
  }
  renderContinuity(box, index, saved) {
    const locked = !!(this.editor.readOnly?.length);
    const optedOut = saved?.still_continuity === 'off';
    const continuing = !isFresh(this.editor.state, index);
    const memory = box.memory ?? 'off';
    const fallbackSummary = continuing ? 'Continue · previous clip' : (MEMORY_LABELS[memory] ?? memory);
    const info = this.continuity;
    if (optedOut) {
      this.continuitySection.set(false, {
        disabled: locked,
        state: 'Off for this shot',
        title: 'Video continuity is disabled for this shot. Turn on to inherit Clip Settings.',
      });
      if (this.continuityBody.childNodes.length) this.continuityBody.replaceChildren();
      return;
    }
    const useInfo = !!info && info.reason !== 'disabled_on_still';
    const active = useInfo ? !!info.active : (continuing || (memory !== 'off' && (index > 0 || this.target.kind !== 'first')));
    if (!active) {
      this.continuitySection.set(false, {
        disabled: true,
        state: (useInfo && info.summary) || 'Off (Visual memory is off)',
        title: 'Turn on Visual memory in Clip Settings (or set this clip to Continue) to carry video continuity into stills.',
      });
      if (this.continuityBody.childNodes.length) this.continuityBody.replaceChildren();
      return;
    }
    const summary = ((useInfo && info.summary) || fallbackSummary) + (useInfo && info.vl_available ? ' · VL' : '');
    this.continuitySection.set(true, {
      disabled: locked,
      state: summary,
      title: 'Inherits video continuity from Clip Settings. Turn off to generate this shot without video continuity.',
    });
    const texts = [];
    for (const src of (useInfo ? info.sources : null) ?? []) {
      const where = src.kind === 'guide' ? `Clip ${src.clip}` : `Clip ${src.clip} frame ${src.frame}`;
      texts.push(`${where} · ${src.label}`);
    }
    for (const miss of (useInfo ? info.missing : null) ?? []) {
      texts.push(`Clip ${miss.clip} · ${miss.label} (not rendered yet)`);
    }
    texts.push(useInfo && info.vl_available
      ? 'Inherits Clip Settings → Visual memory with VL continuity notes.'
      : 'Inherits Clip Settings → Visual memory.');
    this._continuityRows ??= [];
    while (this._continuityRows.length < texts.length) {
      this._continuityRows.push(el('p', '', 'h3ct-hint'));
    }
    const activeRows = [];
    for (let i = 0; i < texts.length; i++) {
      const p = this._continuityRows[i];
      setText(p, texts[i]);
      activeRows.push(p);
    }
    syncChildren(this.continuityBody, activeRows);
  }
  render() {
    const box=this.editor.state.boxes.find(box=>box.id===this.boxId);
    this.renderRecovery();
    this.root.hidden=!box && !(this.editor.state.still_requests?.length);if (!box) return;
    const index=this.editor.state.boxes.indexOf(box);
    const continuousNext=this.disabledLastFollower(this.boxId,this.target);
    const loopLinked=continuousNext===null && this.isLoopLinkedLast(this.boxId,this.target);
    const saved=box.previews?.find(item=>key(itemTarget(item))===key(this.target));
    this.root.classList.toggle('h3ct-last-disabled',continuousNext!==null||loopLinked);
    this.root.classList.toggle('h3ct-last-loop',loopLinked);
    if(continuousNext!==null) {
      const nextBox=this.editor.state.boxes[continuousNext];
      setText(this.titleEl,`Clip ${index+1} · Last frame (uses Clip ${continuousNext+1} First)`);
      this.uploadButton.disabled=true;
      this.promptEl.disabled=true;
      this.seedEl.disabled=true;
      this.additionalReferencesEl.hidden=true;
      this.promptSummary.hidden=true;
      this.seedSection.set(this.seedEl.value!=='',{disabled:true,state:'Disabled while continuous'});
      this.continuitySection.set(false,{disabled:true,state:`Linked to Clip ${continuousNext+1} · First`,
        title:`Clip ${index+1} continues into Clip ${continuousNext+1}, so its Last frame always uses Clip ${continuousNext+1}'s First frame.`});
      this.continuityBody.replaceChildren();
      this.renderGenerateControls();
      this.preparation.render(this.boxId,this.target);
      const hasPreserved=!!(box.last||saved?.guide||saved?.still_prompt||saved?.images?.length);
      this.boundaryHintEl.hidden=false;
      setText(this.boundaryHintEl,`Last frame disabled (continuous): Clip ${index+1}'s last frame always uses Clip ${continuousNext+1}'s First frame.`
        +(hasPreserved?` Your saved Last frame data for Clip ${index+1} is preserved and will reactivate if Clip ${continuousNext+1} is switched to Cut.`:''));
      this.acceptedEl.replaceChildren();this.candidatesEl.replaceChildren();
      const delegated=endpointGuide(this.editor.state,index,this.host.context(),'last');
      const nextSaved=nextBox?.previews?.find(item=>key(itemTarget(item))==='first');
      const preview=delegated?.guide??nextSaved?.images?.[0]?.file??nextSaved?.image;
      if(preview) {
        this.acceptedEl.append(this.image(preview,`Clip ${continuousNext+1} · First frame`));
        const caption=el('div',null,'h3ct-row');
        caption.append(el('span',delegated?.guide?`Using Clip ${continuousNext+1} · First frame`:`Previewing Clip ${continuousNext+1} · First candidate`,delegated?.guide?'h3ct-guide-status':'h3ct-hint'));
        this.acceptedEl.append(caption);
      } else {
        const empty=el('div',null,'h3ct-image-empty');
        const art=el('span',null,'h3ct-image-empty-icon');art.append(icon('image'));
        empty.append(art,el('span',`Linked to Clip ${continuousNext+1} · First`),el('small',`Clip ${continuousNext+1}'s First frame has no guide yet.`));
        this.acceptedEl.append(empty);
      }
      const jump=button(`Edit Clip ${continuousNext+1} · First frame →`,()=>this.jumpToTarget(continuousNext,{kind:'first'}));
      jump.classList.add('h3ct-primary');
      const jumpRow=el('div',null,'h3ct-row');jumpRow.append(jump);
      this.acceptedEl.append(jumpRow);
      this.root.classList.remove('h3ct-has-candidates');
      this.candidatePicker.hidden=true;
      this.candidateTitle.hidden=true;
      this.candidateHint.hidden=true;
      return;
    }
    if(loopLinked) {
      const loopInfo=resolveLoopTargetInfo(this.editor.state,{
        status:this.editor.status,
        images:this.host.connected?.().images??[],
        context:this.host.context(),
        boxIndex:index,
      });
      const clipNum=loopInfo?.clipNumber??1;
      const firstIdx=loopInfo?.firstIndex??0;
      setText(this.titleEl,`Clip ${index+1} · Last frame (loops to Clip ${clipNum} First)`);
      this.uploadButton.disabled=true;
      this.promptEl.disabled=true;
      this.seedEl.disabled=true;
      this.additionalReferencesEl.hidden=true;
      this.promptSummary.hidden=true;
      this.seedSection.set(this.seedEl.value!=='',{disabled:true,state:'Disabled while Loop to start is on'});
      this.continuitySection.set(false,{disabled:true,state:`Linked to Clip ${clipNum} · First`,
        title:`Loop to start links Clip ${index+1}'s Last frame to Clip ${clipNum}'s opening frame.`});
      this.continuityBody.replaceChildren();
      this.renderGenerateControls();
      this.preparation.render(this.boxId,this.target);
      const hasPreserved=!!(box.last||saved?.guide||saved?.still_prompt||saved?.images?.length);
      this.boundaryHintEl.hidden=false;
      const parts=[];
      if(loopInfo?.stale) {
        parts.push(`Clip ${clipNum}'s opening frame changed after Clip ${index+1} was rendered. Re-render Clip ${index+1} to restore a seamless loop.`);
      } else if(loopInfo&&!loopInfo.ready) {
        parts.push(loopInfo.reason||`Clip ${clipNum} has no rendered frame 0 or First frame yet.`);
      } else if(loopInfo?.singleClip) {
        parts.push(`Loop to start (single clip): Clip ${clipNum}'s Last frame is linked to its authored First frame, and the duplicate closing frame is trimmed on full-video export.`);
      } else {
        parts.push(`Loop to start: Clip ${index+1}'s Last frame automatically uses ${loopInfo?.sourceLabel??`Clip ${clipNum} · First frame`} so the video loops seamlessly.`);
      }
      if(loopInfo?.tailTrimmed) {
        parts.push(`Right trim is active on Clip ${index+1}, so the 1-frame loop seam trim is paused.`);
      }
      if(hasPreserved) {
        parts.push(`Your saved Last frame data for Clip ${index+1} is preserved and will reactivate if Loop to start is turned off.`);
      }
      setText(this.boundaryHintEl,parts.join(' '));
      this.acceptedEl.replaceChildren();this.candidatesEl.replaceChildren();
      if(loopInfo?.file||loopInfo?.previewUrl) {
        this.acceptedEl.append(this.image(loopInfo.file,`Clip ${clipNum} · First frame`,loopInfo.previewUrl));
        const caption=el('div',null,'h3ct-row');
        const statusText=loopInfo.stale
          ? `Outdated · ${loopInfo.sourceLabel} changed`
          : `Using ${loopInfo.sourceLabel}`;
        caption.append(el('span',statusText,loopInfo.stale?'h3ct-hint h3ct-loop-text-stale':'h3ct-guide-status'));
        this.acceptedEl.append(caption);
      } else {
        const empty=el('div',null,'h3ct-image-empty');
        const art=el('span',null,'h3ct-image-empty-icon');art.append(icon('loop'));
        empty.append(
          art,
          el('span',`Linked to Clip ${clipNum} · First`),
          el('small',loopInfo?.reason||`Clip ${clipNum} has no rendered frame 0 or First guide yet.`),
        );
        this.acceptedEl.append(empty);
      }
      const jump=button(`Edit Clip ${clipNum} · First frame →`,()=>this.jumpToTarget(firstIdx,{kind:'first'}));
      jump.classList.add('h3ct-primary');
      const turnOff=button('Turn off Loop to start',()=>this.editor.setLoopToStart?.(false));
      turnOff.disabled=!!(this.editor.readOnly?.length)||typeof this.editor.setLoopToStart!=='function';
      const jumpRow=el('div',null,'h3ct-row');jumpRow.append(jump,turnOff);
      this.acceptedEl.append(jumpRow);
      this.root.classList.remove('h3ct-has-candidates');
      this.candidatePicker.hidden=true;
      this.candidateTitle.hidden=true;
      this.candidateHint.hidden=true;
      return;
    }
    this.promptEl.disabled=false;
    this.seedEl.disabled=false;
    this.promptSummary.hidden=false;
    const stillName=this.target.kind!=='shot'&&this.editor.runsFlf?.(index)?`${targetLabel(this.target)} frame`:targetLabel(this.target);
    setText(this.titleEl,`Clip ${index+1} · ${stillName} image${this.generatorLabel?` · ${this.generatorLabel}`:''}`);
    this.uploadButton.disabled=typeof this.host.importGuide!=='function';
    const additionalReferences=this.additionalReferences??[],sceneMaps=this.sceneMaps??[];
    this.additionalReferencesEl.hidden=!additionalReferences.length&&!sceneMaps.length;
    setText(this.additionalReferencesEl,[
      additionalReferences.length?`Connected picture aliases: ${additionalReferences.join(', ')}. Mention an alias in the frame image prompt to include that picture.`:'',
      sceneMaps.length?`Blocking map included as ${sceneMaps.join(', ')}: its camera and who stands where are described to the model automatically, unless the clip prompt names ${sceneMaps[0]} itself. Best for wide shots; each reference adds about 35 s.`:'',
    ].filter(Boolean).join(' '));
    if(!this.promptEditing) {
      const prompt=this.framePrompt();
      if(this.promptEl.value!==prompt) this.promptEl.value=prompt;
    }
    this.renderGenerateControls();
    this.preparation.render(this.boxId,this.target);
    this.seedSection.set(this.seedEl.value!=='',{disabled:false,state:this.seedEl.value?'':'Random for each candidate'});
    this.renderContinuity(box,index,saved);
    const paired=this.target.kind==='first'&&!isFresh(this.editor.state,index)?`Clip ${index}'s Last frame`:null;
    const loopSource=this.target.kind==='first'&&isLoopEnabled(this.editor.state)&&firstClipIndex(this.editor.state)===index
      ? lastClipIndex(this.editor.state) : null;
    const boundaryNotes=[
      paired?`Continuous boundary: this First frame also supplies ${paired}.`:'',
      loopSource!==null?`Loop to start: Clip ${loopSource+1}'s Last frame also links to this opening frame.`:'',
    ].filter(Boolean).join(' ');
    this.boundaryHintEl.hidden=!boundaryNotes;
    setText(this.boundaryHintEl,boundaryNotes);
    const guide=this.currentGuide(saved)?.guide;
    const reference=!guide?endpointReference(this.editor.state,index,this.target.kind,this.host.connected().images):null;
    const frameMode=this.target.kind!=='shot'&&!!this.editor.runsFlf?.(index);
    const preview=guide??reference?.mediaFile??saved?.images?.[0]?.file??saved?.image;
    const anchors=this.editor.state.continuity?.anchors??[];
    const acceptedKey=JSON.stringify([
      preview??null,
      reference?{name:reference.name,preview:reference.preview??null}:null,
      Boolean(guide),
      frameMode,
      Boolean(!guide&&!reference&&saved?.images?.[0]),
      Boolean(anchors.length&&this.host.pinGuide),
      anchors.length?anchors.map(a=>[guideLabel(this.editor.state,a),a.place??'']):null,
    ]);
    if (this._acceptedKey!==acceptedKey) {
      this._acceptedKey=acceptedKey;
      this.acceptedEl.replaceChildren();
      if(preview||reference?.preview) {
        this.acceptedEl.append(this.image(preview,reference?`Frame @${reference.name}`:guide?(frameMode?'Accepted frame':'Accepted guide'):'Candidate',reference?.preview));
        const caption=el('div',null,'h3ct-row');caption.append(el('span',reference?`Frame in use · @${reference.name} · Change in Settings`:guide?(frameMode?'Frame in use':'Guide in use'):'Candidate preview',guide||reference?'h3ct-guide-status':'h3ct-hint'));
        const previewed=!guide&&!reference?saved?.images?.[0]:null;
        if(previewed){const use=button('Use as guide',()=>this.accept(previewed.file,{candidate:previewed}));use.classList.add('h3ct-primary');caption.append(use);}
        if(guide) caption.append(button(frameMode?'Remove frame':'Remove guide',()=>this.removeGuide()),button('Use as scene anchor',()=>this.useSceneAnchor(guide)));
        this.acceptedEl.append(caption);
      } else {
        const empty=el('div',null,'h3ct-image-empty');
        const art=el('span',null,'h3ct-image-empty-icon');art.append(icon('image'));
        empty.append(art,el('span','No image yet'),el('small','Generate candidates, upload a guide or drop an image here.'));
        this.acceptedEl.append(empty);
      }
      if(anchors.length&&this.host.pinGuide){
        const select=el('select',null,'h3ct-note');select.setAttribute('aria-label','Accepted scene anchor');
        const empty=el('option','Choose an accepted scene anchor');empty.value='';select.append(empty);
        anchors.forEach((anchor,at)=>{const option=el('option',guideLabel(this.editor.state,anchor)+(anchor.place?` · ${anchor.place}`:''));option.value=String(at);select.append(option);});
        const choose=button('Use selected scene anchor',()=>{if(select.value==='')throw Error('Choose an accepted scene anchor.');return this.useAcceptedAnchor(structuredClone(anchors[Number(select.value)]));});
        const row=el('div',null,'h3ct-row');row.append(select,choose);this.acceptedEl.append(row);
      }
    }
    const count=saved?.images?.length??0,countKey=`${this.boxId}:${key(this.target)}`,before=this.candidateCounts.get(countKey);
    this.candidateCounts.set(countKey,count);
    this.root.classList.toggle('h3ct-has-candidates',count>0);
    setText(this.candidateTitle,`Candidates · ${count} · choose one to use as the guide`);
    this.candidatePicker.hidden=!count;
    this.candidateTitle.hidden=!count;
    this.candidateHint.hidden=!count;
    if(before!==undefined&&count>before) {
      // A generation just finished: say so and bring the new candidates into view.
      this.note(`${count-before} new candidate${count-before===1?'':'s'} ready. Choose Use as guide on the one you want.`);
      queueMicrotask(()=>this.candidatePicker.scrollIntoView?.({block:'nearest',behavior:'smooth'}));
    }
    if (count===0 && !this.candidatesEl.firstChild) return;
    this.candidatesEl.replaceChildren();
    for (const [index,candidate] of (saved?.images ?? []).entries()) {
      const card=el('article',null,'h3ct-candidate');
      const use=button('Use as guide',()=>this.accept(candidate.file,{candidate}));use.classList.add('h3ct-primary');
      card.append(this.image(candidate.file,'Candidate'),el('strong',`Candidate ${index+1}`),use);
      const changed=[];
      const anchor=sceneAnchor(this.editor.state,this.editor.state.boxes.findIndex(b=>b.id===this.boxId));
      const used=(candidate.references??[]).find(ref=>ref.roles?.includes('scene anchor'));
      if(used&&(used.sha256!==anchor?.sha256||used.revision!==anchor?.revision))changed.push('scene anchor');
      if ((candidate.prompt??'')!==this.candidatePrompt()) changed.push('prompt');
      if (String(candidate.seed??'')!==this.seedEl.value) changed.push('seed');
      const details=el('details',null,'h3ct-image-details h3ct-hint'),source=candidate.source;
      details.append(el('summary','Render details'),el('p',`Seed: ${candidate.seed??'Native default'} · Batch index ${candidate.batch_index??'unknown'}`),
        el('p',source?`Source: ${source.sequence} / ${source.box} · ${source.created} · frame ${source.moment}`:
          candidate.guide_source?`Source: Accepted guide · ${guideLabel(this.editor.state,candidate.guide_source)}`:'Source: Prompt and references only'));
      if(candidate.continuity) {
        const c=candidate.continuity;
        const refs=(c.refs??[]).map(ref=>{
          const token=ref.label??ref.slot??ref.kind??'Image';
          const clip=ref.clip??(Number.isInteger(ref.box)?ref.box+1:null);
          const where=clip!=null?`Clip ${clip}${ref.kind==='guide'?' guide':ref.frame!=null?` frame ${ref.frame}`:''}`:'';
          return where?`${token} (${where})`:token;
        }).join(', ');
        details.append(el('p',`Continuity: ${c.mode??'auto'}${c.applied?(refs?` · ${refs}`:' · applied'):' · not applied'}`));
        if(c.skipped?.length) details.append(el('p','Skipped continuity: '+c.skipped.map(item=>`${item.label??(Number.isInteger(item.box)?`Clip ${item.box+1}`:'reference')} (${item.reason??'skipped'})`).join(', ')));
        if(c.vl_summary) details.append(el('p',`VL continuity: ${c.vl_summary}`));
      }
      if(candidate.references?.length)details.append(el('p','References: '+candidate.references.map(ref=>`${ref.label??ref.slot??'Image'} — ${(ref.roles??[]).join(', ')}`).join('; ')));
      const prompt=el('p',`Original prompt: ${candidate.prompt??''}`);prompt.style.whiteSpace='pre-wrap';details.append(prompt);
      if (candidate.effective_prompt && candidate.effective_prompt!==candidate.prompt) {
        const conditioning=el('details'),text=el('p',candidate.effective_prompt);text.style.whiteSpace='pre-wrap';
        conditioning.append(el('summary','Executed image prompt'),text);details.append(conditioning);
      }
      details.append(button('Remove candidate',()=>this.removeCandidate(index)));
      if (changed.length) card.append(el('span',`Differs from current ${changed.join(', ')}.`,'h3ct-hint'));
      card.append(details);this.candidatesEl.append(card);
    }
  }
  framePrompt() {
    if(this.promptEditing) return this.promptEl.value;
    const {box}=this.location();
    const saved=box.previews?.find(item=>key(itemTarget(item))===key(this.target));
    return saved?.still_prompt??preparedStillPrompt(this.editor.state,this.boxId,this.target)?.prompt??'';
  }
  candidatePrompt() {
    const prompt=this.framePrompt();
    return prompt.trim()?prompt:this.location().box.prompt;
  }
  renderGenerateControls() {
    const boxIndex=this.boxId?this.editor.state.boxes.findIndex(box=>box.id===this.boxId):-1;
    if(boxIndex<0||!frameTargets(this.editor.state,boxIndex,this.host.context()).some(item=>key(item.target)===key(this.target))) {
      this.generateButton.disabled=true;
      return;
    }
    const continuousNext=this.disabledLastFollower();
    const loopLinked=continuousNext===null && this.isLoopLinkedLast();
    const batchBusy=this.batchBusy();
    if(continuousNext!==null||loopLinked) {
      this.promptExcerpt.hidden=true;
      this.generateButton.disabled=true;
      setIconLabel(this.generateButton,'Generate candidates');
      const firstNum=(firstClipIndex(this.editor.state)??0)+1;
      this.generateButton.title=continuousNext!==null
        ? `Disabled while Clip ${continuousNext+1} continues this clip. Edit Clip ${continuousNext+1} · First instead.`
        : `Disabled while Loop to start is enabled. Edit Clip ${firstNum} · First or turn off Loop to start.`;
      return;
    }
    const loc=this.location(),source=this.candidatePrompt(),empty=!source.trim();
    this.promptExcerpt.hidden=!!this.framePrompt().trim();
    if(!this.promptExcerpt.hidden) {
      const summary=promptSections(source)?.find(section=>section.key==='summary');
      const excerpt=summary?summary.fields.map(part=>part.value.trim()).filter(Boolean).join(' '):source.trim();
      if(this.target.kind==='last'&&excerpt) {
        const durS=Math.round(((loc.box.frames??0)/24)*10)/10;
        const ending=(loc.box.ending_summary??'').trim();
        const endMatch=[...source.matchAll(/^End state:\s*(.+)$/gim)].at(-1);
        const endCue=ending||endMatch?.[1]?.trim()||excerpt;
        setText(this.promptExcerpt,`Using end state (${durS}s): ${endCue}`);
      } else {
        setText(this.promptExcerpt,excerpt?`Using video prompt: ${excerpt}`:'Enter a frame image prompt or a clip video prompt.');
      }
    }
    this.generateButton.disabled=!!this.generating||batchBusy||empty||typeof this.host.generateStill!=='function'||this.recipeAvailable===false;
    setIconLabel(this.generateButton,this.generating?'Generating candidates…':'Generate candidates');
    this.generateButton.title=this.generating?'Preparing or submitting still candidates.':batchBusy?'Still batch generation is running.':empty?'Enter a frame image prompt or a clip video prompt.':
      this.generateButton.disabled?formatUnwiredSocketGuidance('still_image','stillPreparation'):'Generate image candidates for this frame';
    this._syncSocketCallout();
  }
  renderRecovery() {
    const owner=this.editor.state.boxes.length?this.root:this.editor.root;
    if(this.recoveryEl.parentElement!==owner) owner.append(this.recoveryEl);
    this.recoveryEl.replaceChildren();
    for(const receipt of this.editor.state.still_requests??[]) {
      const index=this.editor.state.boxes.findIndex(box=>box.id===receipt.box);
      if (receipt.target?.kind === 'patch_frame') {
        if (receipt.state !== 'complete') this.recoveryEl.append(el('p', `Still ${receipt.box} / ${targetLabel(receipt.target)}: ${receipt.state}${receipt.error ? ' - ' + receipt.error : ''}`));
        continue;
      }
      const assigned=index>=0 && frameTargets(this.editor.state,index,this.host.context()).some(item=>key(item.target)===key(receipt.target));
      if(receipt.state!=='complete') this.recoveryEl.append(el('p',`Still ${receipt.box} / ${targetLabel(receipt.target)}: ${receipt.state}${receipt.error?' - '+receipt.error:''}`));
      if(!assigned) for(const candidate of Array.isArray(receipt.images)?receipt.images:[]) {
        if(!candidate||typeof candidate!=='object'||!candidate.file) continue;
        const link=el('a','Open unassigned candidate');link.href=this.host.viewUrl(candidate.file);link.target='_blank';link.rel='noopener';
        const row=el('div',null,'h3ct-row');row.append(this.image(candidate.file,'Unassigned candidate'),el('span',`Unassigned candidate: ${receipt.box} / ${targetLabel(receipt.target)}`),link,
          button('Copy candidate prompt',()=>navigator.clipboard.writeText(candidate.prompt??'')));
        this.recoveryEl.append(row);
      }
    }
  }
  image(file,label,url) {
    const img=el('img');img.src=url??this.host.viewUrl(file);img.alt=label;img.draggable=false;
    const thumbnail=button('',()=>this.previewImage(file,label,thumbnail,url));thumbnail.classList.add('h3ct-image-thumbnail');
    thumbnail.setAttribute('aria-label',`Preview ${label}`);thumbnail.setAttribute('aria-haspopup','dialog');thumbnail.title=`Preview ${label}`;
    thumbnail.append(img);return thumbnail;
  }
  previewImage(file,label,opener,url) {
    this.destroy();
    const dialog=this.previewDialog=openImageLightbox({
      src:url??this.host.viewUrl(file),
      title:label,
      opener:null,
      className:'h3ct-image-preview',
      mount:this.root,
      onClose:()=>{
        if(this.previewDialog===dialog) {
          this.previewDialog=null;
          (opener?.isConnected?opener:this.uploadButton.disabled?this.titleEl:this.uploadButton)?.focus?.({preventScroll:true});
        }
      },
    });
  }
  destroy() {
    this.endingLoad?.abort();this.endingLoad=null;
    this.sourceLoad?.abort();this.sourceLoad=null;
    const dialog=this.previewDialog;this.previewDialog=null;dialog?.close?.();dialog?.remove?.();
  }
  chooseUpload() {
    const blocked=this.disabledLastMessage(this.boxId,this.target,'Edit');
    if(blocked) {
      this.note(blocked);
      return;
    }
    const input=el('input');input.type='file';input.accept='image/*';
    const boxId=this.boxId,target=structuredClone(this.target);
    input.addEventListener('change',()=>{if(input.files[0]) this.upload(input.files[0],boxId,target).catch(error=>this.note(error.message));});input.click();
  }
  async upload(file,boxId=this.boxId,target=structuredClone(this.target)) {
    const blocked=this.disabledLastMessage(boxId,target,'Set');
    if(blocked) throw new Error(blocked);
    const imported=await this.host.importGuide(file);
    return this.accept(imported,{boxId,target});
  }
  async accept(file,{boxId=this.boxId,target=structuredClone(this.target),reuseEnding=false,candidate}={}) {
    const blocked=this.disabledLastMessage(boxId,target,'Set');
    if(blocked) throw new Error(blocked);
    let boundary,pinned;
    const checkAnchor=()=>{const anchor=sceneAnchor(this.editor.state,this.editor.state.boxes.findIndex(b=>b.id===boxId)),used=(candidate?.references??[]).find(ref=>ref.roles?.includes('scene anchor'));
      if(used&&(used.sha256!==anchor?.sha256||used.revision!==anchor?.revision))throw Error('The scene anchor changed. Regenerate this candidate before using it as a guide.');};
    for (let attempt=0;attempt<3;attempt++) {
      this.live();checkAnchor();const {index}=this.location(boxId,target);
      const before=serialize(this.editor.state);
      const next=this.editor.state.boxes[index+1];
      [boundary,pinned]=await Promise.all([this.host.readBoundary?.(target.kind==='last'&&next&&!next.cut?next.id:boxId),this.host.pinGuide?.(file)]);
      this.live();checkAnchor();this.location(boxId,target);
      if (before===serialize(this.editor.state)) break;
      if (attempt===2) throw new Error('The Timeline keeps changing. Accept this guide again after the edit settles.');
    }
    checkAnchor();
    // Validate and build on a copy; no mutation or undo entry on rejection.
    const state=structuredClone(this.editor.state);
    const result=applyFrameGuide(state,boxId,target,file,{context:this.host.context(),boundary:reuseEnding?{...boundary,reuseEnding}:boundary});
    if(pinned&&!reuseEnding)acceptSceneAnchor(state,boxId,target,pinned);
    this.host.undoStep?.();this.editor.state=state;this.editor.commit();this.host.undoStep?.();
    this.render();this.note(reuseEnding?'Using the verified predecessor ending.':'Guide accepted.');return result;
  }
  async useSceneAnchor(file) {
    this.live();const boxId=this.boxId,target=structuredClone(this.target),before=serialize(this.editor.state);
    if(!this.host.pinGuide)throw Error('Scene anchor pinning is unavailable.');
    const image=await this.host.pinGuide(file);this.live();
    if(before!==serialize(this.editor.state))throw Error('The accepted scene changed. Select its anchor again.');
    const state=structuredClone(this.editor.state);selectSceneAnchor(state,boxId,{...image,box:boxId,target});
    this.host.undoStep?.();this.editor.state=state;this.editor.commit();this.host.undoStep?.();this.render();this.note('Scene anchor selected.');
  }

  async useAcceptedAnchor(anchor) {
    this.live();const boxId=this.boxId,before=serialize(this.editor.state);
    const image=await this.host.pinGuide(anchor.file);this.live();
    if(before!==serialize(this.editor.state)||image.sha256!==anchor.sha256)throw Error('The accepted scene anchor changed. Select it again.');
    const state=structuredClone(this.editor.state);selectSceneAnchor(state,boxId,{...anchor,...image});
    this.host.undoStep?.();this.editor.state=state;this.editor.commit();this.host.undoStep?.();this.render();this.note('Scene anchor selected for this scene.');
  }

  async showEnding() {
    this.endingLoad?.abort();
    this.endingLoad=null;
    this.endingEl.replaceChildren();
    const index=this.editor.state.boxes.findIndex(box=>box.id===this.boxId);
    if (this.target.kind!=='first'||!this.host.readBoundary||index<1) return;
    // Fast-path: when status is fresh and the predecessor has no rendered video/thumb, no verified ending exists.
    const status=!this.editor.stale&&this.editor.status?.ok&&!this.editor.status.unavailable?this.editor.status:null;
    if (status) {
      const prevBox=this.editor.state.boxes[index-1];
      const prevStatus=this.editor.statusOf?.(prevBox)??status.boxes?.find(item=>item.id===prevBox?.id);
      if (!prevStatus?.video?.file||!prevStatus?.thumb) return;
    }
    const boxId=this.boxId;
    const load=this.endingLoad=new AbortController();
    // Reading the boundary asks the server for the Timeline's status and two clips' takes, so it waits like the sources do.
    try {
      await this.host.stillsSettled?.(load.signal);
    } catch(error) {
      if (load.signal.aborted||error?.name==='AbortError') return;
      throw error;
    }
    if (this.endingLoad!==load||load.signal.aborted||this.boxId!==boxId||this.target.kind!=='first') return;
    let boundary;
    try {
      boundary=await this.host.readBoundary(boxId,{signal:load.signal});
    } catch(error) {
      if (load.signal.aborted||error?.name==='AbortError') return;
      throw error;
    }
    if (this.endingLoad!==load||load.signal.aborted||this.boxId!==boxId||this.target.kind!=='first'||!boundary?.ending) return;
    const file=boundary.ending.file;
    this.endingEl.append(this.image(file,'Verified predecessor ending'),button('Use saved predecessor ending',()=>this.accept(file,{boxId,target:{kind:'first'},reuseEnding:true})));
  }
  async generate() {
    if(this.generating||this.batchBusy()) return;
    const boxId=this.boxId,target=structuredClone(this.target);
    const blocked=this.disabledLastMessage(boxId,target,'Generate');
    if(blocked) {
      this.note(blocked);
      throw new Error(blocked);
    }
    this.generating=true;this.render();this.note('Preparing still candidate generation…');
    try {
      if(this.sourcesFailed||this.pendingSources) {
        this.pendingSources=false;
        this.lastSourcesKey=this.sourcesKey(boxId,target);
        this.sourcesReady=this.loadSources();
      }
      this.refreshControls();
      let sourcesReady;
      do {
        sourcesReady=this.sourcesReady;
        try {await Promise.all([sourcesReady,this.controlsReady]);}
        catch(error) {if(sourcesReady===this.sourcesReady) throw error;}
      } while(sourcesReady!==this.sourcesReady);
      if(boxId!==this.boxId || key(target)!==key(this.target)) throw new Error('The selected still target changed. Generate from the current target.');
      const missing=await this.host.referenceReadiness?.(boxId)??[];
      if(missing.length){await this.host.openReferencePreparation(missing);this.note('Prepare and approve the missing references, or disable their preparation requirement.');return;}
      if(boxId!==this.boxId || key(target)!==key(this.target)) throw new Error('The selected still target changed. Generate from the current target.');
      this.live();
      const {box,frame}=this.location(boxId,target);
      const saved=box.previews?.find(item=>key(itemTarget(item))===key(target));
      const seed=this.seedEl.value===''?undefined:seedValue(this.seedEl.value);
      if(this.seedEl.value!=='' && seed===undefined) throw new Error('Image seed must be an unsigned 64-bit integer.');
      const prompt=this.candidatePrompt();if(!prompt.trim())throw new Error('Enter a frame image prompt or a clip video prompt before generating candidates.');
      const request={box:boxId,target,frame,prompt,seed:seed??newSeed(),source:null,
        ...(saved?.still_continuity==='off'?{continuity:'off'}:{})};
      this.note('Submitting still candidates…');
      const receipt=await this.host.generateStill(request);
      this.live();this.note(`Still request ${receipt.state}. Results remain candidates until accepted.`);
      return receipt;
    } catch(error) {this.note(error.message);throw error;}
    finally {this.generating=false;this.render();}
  }
  removeCandidate(index) {
    this.live();const {box}=this.location();const saved=box.previews?.find(item=>key(itemTarget(item))===key(this.target));
    if (!saved?.images?.[index]) return;
    this.host.undoStep?.();saved.images.splice(index,1);this.editor.commit();this.host.undoStep?.();this.render();
  }
  // The guide shown for the current target: its own, or for First/Last a free Frame guide on that same frame.
  // When Last is disabled by a continuous follower, always resolves to the next clip's First guide.
  currentGuide(saved) {
    const index=this.editor.state.boxes.findIndex(box=>box.id===this.boxId);
    if(this.target.kind==='last'&&index>=0&&(continuingFollower(this.editor.state,index)!==null||isLoopClosing(this.editor.state,index))) {
      return endpointGuide(this.editor.state,index,this.host.context(),'last');
    }
    if(saved?.guide) return {preview:saved,guide:saved.guide};
    if(this.target.kind==='shot') return null;
    return index<0?null:endpointGuide(this.editor.state,index,this.host.context(),this.target.kind);
  }
  removeGuide() {
    if(this.disabledLastFollower()!==null||this.isLoopLinkedLast()) return;
    this.live();const {box}=this.location();
    const current=this.currentGuide(box.previews?.find(item=>key(itemTarget(item))===key(this.target)));
    const saved=current?.preview;
    if (!saved?.guide) return;
    this.host.undoStep?.();delete saved.guide;
    if(!saved.target&&!saved.images?.length&&!saved.image) box.previews=box.previews.filter(item=>item!==saved);
    if(this.editor.state.continuity)this.editor.state.continuity.anchors=this.editor.state.continuity.anchors.filter(anchor=>!(anchor.box===box.id&&key(anchor.target)===key(this.target)));
    this.editor.commit();this.host.undoStep?.();this.render();
  }
}
