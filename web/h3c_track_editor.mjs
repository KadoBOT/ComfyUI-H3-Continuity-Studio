import {OverlapInspector} from './h3c_overlap_inspector.mjs?v=92d0f0f6117e';
import {hasCheckIssue} from './h3c_check.mjs?v=8abe04f8e175';
import * as tracks from './h3c_tracks.mjs?v=f03e4eec6bae';
import * as model from './h3c_timeline_model.mjs?v=a857f59032fa';
import {resolveLoopTargetInfo} from './h3c_shot_preview.mjs?v=a857f59032fa';
import {icon,iconButton} from './h3c_icons.mjs?v=614983894ecd';
import {replaceChanged} from './h3c_dom.mjs?v=59dbfd6fe908';
import {attachAccessibleSlider,formatFrameTime,preserveHandleFocus} from './h3c_accessible_handle.mjs?v=623d7a13445c';
import {isVideoFile,hasVideoDragFiles} from './h3c_video_import.mjs?v=96d0a5637e7b';
import {resolveSnap,resolveSnapFrame,isSnapBypass,createPercentTrackAdapter,bindPointerDrag} from './h3c_timeline_interactions.mjs?v=4e0341a885b5';
import {canGenerativeExtend} from './h3c_generative_extend.mjs?v=6c7857e722ab';
import {formatExtendButtonTooltip,formatPendingExtendBadge} from './h3c_extend_dialog.mjs?v=f4ca2aa99048';
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n;};
// A lane's type as an icon and its number, with the full name for screen readers and as a tooltip.
function laneLabel(track) {
 const label=el('span','h3ct-track-name');label.title=track.name;
 if(!['video','audio','text'].includes(track.type)){label.textContent=track.name;return label;}
 label.append(icon(track.type));
 const number=/\d+$/.exec(track.name??'')?.[0];if(number)label.append(el('span','h3ct-track-number',number));
 label.append(el('span','h3ci-sr',track.name));return label;
}
const laneAction=(name,label,action)=>{const button=iconButton(name,label,action);button.classList.add('h3ct-lane-action');return button;};

export function snapPlacement(state,{id,track,start,end,tolerance=4,bypass=false,playhead=null,audioLanes=null,edge='move',excludeIds=null,grid=null}) {
 return resolveSnap(state,{id,track,start,end,tolerance,bypass,playhead,audioLanes,edge,excludeIds,grid});
}
export function placeClip(state,id,track,start) {
 const existing=state.boxes.find(b=>b.id===id);
 if(!existing)throw Error('This clip no longer exists.');
 if(tracks.isTrackLocked(state,existing.track))throw Error(tracks.trackLockedMessage(state,existing.track));
 if(track&&tracks.isTrackLocked(state,track))throw Error(tracks.trackLockedMessage(state,track));
 const trial=structuredClone(state),box=trial.boxes.find(b=>b.id===id);
 if(!box)throw Error('This clip no longer exists.');Object.assign(box,{track,start:Math.max(0,Math.round(start))});
 const summary=tracks.reconcileOverlapSwitches(trial,{duration:(_,i)=>model.visibleFrames(trial,i)});
 tracks.validate(trial,(_,i)=>model.visibleFrames(trial,i));
 Object.assign(state.boxes.find(b=>b.id===id),{track:box.track,start:box.start});
 if(Array.isArray(state.overlap_switches))state.overlap_switches=trial.overlap_switches;
 if(summary.changed)tracks.recordReconcileSummary(state,summary);
}
// Each kept bridge as the clip it leaves and the clip it leads into, to notice an edit that pulls them apart.
function bridgeEnds(state){return model.keptBridges(state).map(b=>{const index=state.boxes.findIndex(x=>x.id===b.before);return {after:b.before,before:state.boxes[tracks.previousIndex(state,index)]?.id};});}
export function visibleSpans(state, trackIndex = null) {
 const spans=trackIndex?.placements??tracks.placements(state),priority=new Map((state.tracks??[{id:'legacy'}]).map((t,i)=>[t.id,i])),result=[];
 const boundaries=[...new Set([0,...spans.flatMap(p=>[p.start,p.end]),...(state.overlap_switches??[]).map(s=>s.at)])].sort((a,b)=>a-b);
 const sorted=[...spans].sort((a,b)=>a.start-b.start);
 const active=[]; let cursor=0;
 const switches=state.overlap_switches??[];
 for(let i=0;i<boundaries.length-1;i++) {
  const start=boundaries[i],end=boundaries[i+1];
  while(cursor<sorted.length&&sorted[cursor].start<=start){if(sorted[cursor].end>start)active.push(sorted[cursor]);cursor++;}
  let write=0;
  for(let k=0;k<active.length;k++)if(active[k].end>start)active[write++]=active[k];
  active.length=write;
  if(active.length>1)active.sort((a,b)=>priority.get(a.track)-priority.get(b.track));
  let top=active.at(-1);
  if(top&&switches.length){
   for(const sw of switches)if(top&&[sw.from,sw.to].includes(top.id)&&[sw.from,sw.to].every(id=>active.some(p=>p.id===id)))top=active.find(p=>p.id===(start<sw.at?sw.from:sw.to));
  }
  const id=top?.id??null,last=result.at(-1);if(last&&last.id===id)last.end=end;else result.push({start,end,id});
 }
 return result;
}
export function overlapPairs(placements, indexById = new Map(placements.map((p, i) => [p.id, i]))) {
 const byStart=[...placements].sort((a,b)=>a.start-b.start||a.end-b.end);
 const pairs=[],active=[];
 for(const item of byStart){
  let write=0;
  for(let k=0;k<active.length;k++)if(active[k].end>item.start)active[write++]=active[k];
  active.length=write;
  const itemIdx=indexById.get(item.id)??0;
  for(const other of active){
   if(other.track===item.track)continue;
   const start=Math.max(other.start,item.start),end=Math.min(other.end,item.end);
   if(end<=start)continue;
   const otherIdx=indexById.get(other.id)??0;
   const a=otherIdx<itemIdx?other:item,b=a===other?item:other;
   pairs.push({a,b,start,end});
  }
  active.push(item);
 }
 pairs.sort((p,q)=>(indexById.get(p.a.id)-indexById.get(q.a.id))||(indexById.get(p.b.id)-indexById.get(q.b.id)));
 return pairs;
}
const CSS=`
.h3ct-still-prompt-preparation>.h3ct-project-instructions{display:none}.h3ct-still-prompt-preparation{display:flex;align-items:center;gap:6px;flex-wrap:wrap}.h3ct-still-prompt-preparation>.h3ct-hint{margin:0;font-size:12px}.h3ct-project-instructions textarea{width:100%;min-height:140px}.h3ci-button{display:inline-flex;align-items:center;justify-content:center;gap:5px;min-width:28px;min-height:28px;padding:4px 6px!important;flex-shrink:0}
.h3ci-button svg{flex-shrink:0;pointer-events:none}.h3ci-sr{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
.h3ci-button:focus-visible,.h3ct-track-clip:focus-visible{outline:2px solid #9dbef1;outline-offset:2px}
.h3ct-track-editor{position:relative;min-height:48px;background:#15171c;--track-head:var(--h3ct-track-head,96px)}
.h3ct-track-row{display:grid;grid-template-columns:var(--track-head) minmax(0,1fr);min-height:48px;border-bottom:1px solid #343a46}
.h3ct-track-head{position:sticky;left:0;z-index:7;display:flex;align-items:center;gap:var(--h3c-target-gap,4px);padding:0 2px 0 8px;background:#242932;border-right:1px solid #2c313c;min-width:0;overflow:hidden;font-size:12px;color:#aab1bd}
.h3ct-track-name{flex:1;display:flex;align-items:center;gap:3px;min-width:0;overflow:hidden;white-space:nowrap}.h3ct-track-name svg{flex:0 0 auto;width:15px;height:15px}
.h3ct-track-number{font:600 11px/1 system-ui;color:#c3cad4}.h3ct-track-body{position:relative;min-height:48px;min-width:0;background:#13161b}
.h3ct-lane .h3ci-button.h3ct-lane-action{min-width:var(--h3c-target-min,24px);min-height:var(--h3c-target-min,24px);padding:3px!important;color:#8b93a1;background:transparent;border-color:transparent}
.h3ct-lane .h3ci-button.h3ct-lane-action:hover:not(:disabled){color:#e8ecf2;background:#ffffff14;filter:none}.h3ct-lane-action svg{width:14px;height:14px}
.h3ct-lane-action.h3ct-lane-delete{opacity:0}.h3ct-track-head:hover .h3ct-lane-delete,.h3ct-lane-header:hover .h3ct-lane-delete,.h3ct-lane-delete:focus-visible{opacity:1}
.h3ct-lane-action.h3ct-lane-lock{opacity:.65}.h3ct-track-head:hover .h3ct-lane-lock,.h3ct-lane-action.h3ct-lane-lock:focus-visible,.h3ct-lane-action.h3ct-lane-lock.is-active{opacity:1}
.h3ct-lane .h3ci-button.h3ct-lane-action.h3ct-lane-lock.is-active{color:#f0c674;background:rgba(240,198,116,.14);border-color:rgba(240,198,116,.4)}
.h3ct-track-row.is-locked>.h3ct-track-head{background:#21252e;color:#7f8794}.h3ct-track-row.is-locked>.h3ct-track-head .h3ct-track-name,.h3ct-track-row.is-locked>.h3ct-track-head .h3ct-lane-delete{opacity:.5}
.h3ct-track-row.is-locked>.h3ct-track-body::after,.h3ct-audio-lane.is-locked::after{content:"";position:absolute;inset:0;pointer-events:none;z-index:6;background:repeating-linear-gradient(-45deg,rgba(240,198,116,.07) 0,rgba(240,198,116,.07) 6px,transparent 6px,transparent 14px)}
.h3ct-track-row.is-locked .h3ct-track-clip{cursor:not-allowed}
.h3ct-audio-lane-btn.h3ct-audio-lock svg{width:12px;height:12px;display:block}
.h3ct-audio-lane-btn.h3ct-audio-lock.is-active{color:#f0c674;background:rgba(240,198,116,.16);border-color:rgba(240,198,116,.45)}
.h3ct-audio-lane-head.is-locked .h3ct-audio-lane-slot,.h3ct-audio-lane-head.is-locked .h3ct-track-name{opacity:.55}
.h3ct-track-row.selected>.h3ct-track-head{background:#30405a}.h3ct-track-clip{position:absolute;top:4px;bottom:4px;background:#263c36;border:1px solid #4c6f66;border-radius:4px;overflow:hidden;color:#eef3f8;cursor:grab;touch-action:none;padding:3px 6px;text-align:left;font:12px/1.3 system-ui;transition:border-color .12s ease,background-color .12s ease}
.h3ct-track-clip:hover{border-color:#749e93;background:#2c463f}
.h3ct-track-row:nth-child(even) .h3ct-track-clip{background:#473e25;border-color:#847445}
.h3ct-track-row:nth-child(even) .h3ct-track-clip:hover{border-color:#ad995e;background:#53482b}
.h3ct-track-clip.selected{outline:2px solid #9dbef1;outline-offset:-2px;border-color:#729cdd}.h3ct-track-clip.multi-selected{outline:2px dashed #9dbef1;outline-offset:-2px}.h3ct-track-clip.h3ct-dimmed{opacity:.28;filter:saturate(.45)}
.h3ct-track-clip.is-disabled{background:var(--h3c-surface-low,#181c23);border-style:dashed;border-color:var(--h3c-border-control,#6b768c)}.h3ct-track-clip.is-disabled img{filter:grayscale(.85) brightness(.48)}.h3ct-track-clip.is-disabled .h3ct-clip-title{color:var(--h3c-text-muted,#9ca5b5)}.h3ct-track-clip .h3ct-disabled-badge{position:static;margin-left:3px;flex:0 0 auto}
.h3ct-track-clip.trimmed-left{border-left:2px dotted #9dbef1}.h3ct-track-clip.trimmed-right{border-right:2px dotted #9dbef1}
.h3ct-track-clip.outdated{border-style:dashed}.h3ct-track-clip.missing{background:#3a2b1c;border-color:#d9a04a;border-style:dashed}.h3ct-track-clip.cut{border-left:3px solid #e6e6e6}.h3ct-track-clip.new-scene{border-left:3px double #f0c674}
.h3ct-track-body.h3ct-drop-over{outline:2px dashed #729cdd;outline-offset:-2px;background:rgba(114,156,221,.12)}
.h3ct-track-body .h3ct-video-drop-slot{position:absolute;top:4px;bottom:4px;min-height:0;padding:0 10px;border:1.5px dashed #4a5568;border-radius:6px;background:rgba(93,155,255,.04);color:#9aa7bd;font:500 11px/1 system-ui,sans-serif;display:inline-flex;align-items:center;justify-content:center;gap:5px;cursor:pointer;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;transition:border-color .15s,background-color .15s,color .15s}
.h3ct-track-body .h3ct-video-drop-slot svg{width:13px;height:13px;flex:0 0 13px;pointer-events:none}
.h3ct-track-body .h3ct-video-drop-slot:hover:not(:disabled){border-color:#6ea8ff;background:rgba(93,155,255,.12);color:#dce8ff}
.h3ct-track-body .h3ct-video-drop-slot.h3ct-drop-over,.h3ct-track-body.h3ct-drop-over .h3ct-video-drop-slot{border-color:#7cc0ff;background:rgba(93,155,255,.22);color:#fff}
.h3ct-track-body .h3ct-video-drop-slot:focus-visible{outline:2px solid #8fbcff;outline-offset:1px}
.h3ct-track-body .h3ct-video-drop-slot:disabled{opacity:.45;cursor:default}
.h3ct-track-clip.problem{border-color:#e0605a;box-shadow:inset 0 0 0 1px #e0605a}.h3ct-track-clip.warning:not(.problem){border-color:#d9a04a}
.h3ct-track-clip[data-clip-color]{box-shadow:inset 0 3px 0 0 var(--h3c-clip-color)}
.h3ct-track-clip.problem[data-clip-color]{box-shadow:inset 0 3px 0 0 var(--h3c-clip-color),inset 0 0 0 1px #e0605a}
.h3ct-clip-ctx-menu{position:fixed;z-index:1600;min-width:210px;padding:8px 10px;border:1px solid #3c4454;border-radius:8px;background:#1c212b;color:#e8ecf5;box-shadow:0 14px 32px rgba(0,0,0,.72);display:flex;flex-direction:column;gap:6px;font:12px/1.3 system-ui,sans-serif}
.h3ct-clip-ctx-sep{height:1px;background:#2f3644;margin:2px 0}
.h3ct-clip-ctx-item{display:flex;align-items:center;justify-content:space-between;width:100%;min-height:max(28px,var(--h3c-target-min,24px));padding:5px 8px;border:0;border-radius:6px;background:transparent;color:#e8ecf5;font:500 12px/1.25 system-ui,sans-serif;text-align:left;cursor:pointer}
.h3ct-clip-ctx-item:hover:not(:disabled){background:#2a3242;color:#ffffff}
.h3ct-clip-ctx-item:disabled{opacity:.45;cursor:default}
.h3ct-clip-ctx-item:focus-visible{outline:2px solid #8fbcff;outline-offset:1px}
.h3ct-clip-ctx-title{font-size:10px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:#9aa4b4}
.h3ct-clip-ctx-colors{display:flex;align-items:center;gap:4px;flex-wrap:wrap}
.h3ct-clip-ctx-swatch{width:24px;height:24px;padding:0;border:2px solid transparent;border-radius:999px;background:transparent;cursor:pointer;display:inline-flex;align-items:center;justify-content:center}
.h3ct-clip-ctx-swatch::before{content:"";width:14px;height:14px;border-radius:999px;background:var(--swatch-color,#4EA1F3);border:1px solid rgba(0,0,0,.45);forced-color-adjust:none}
.h3ct-clip-ctx-swatch[aria-pressed="true"]{border-color:#fff;background:rgba(255,255,255,.12)}
.h3ct-clip-ctx-swatch:focus-visible{outline:2px solid #7aa2f7;outline-offset:1px}
.h3ct-clip-ctx-swatch:disabled{opacity:.45;cursor:default}
.h3ct-clip-ctx-clear{min-height:var(--h3c-target-min,24px);padding:2px 7px;border-radius:5px;border:1px solid #3c4454;background:transparent;color:#b8c2d2;font-size:11px;cursor:pointer}
.h3ct-clip-ctx-clear:hover:not(:disabled){background:rgba(255,255,255,.08);color:#eef2f9}
.h3ct-clip-ctx-clear:disabled{opacity:.42;cursor:default}
.h3ct-track-clip img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;opacity:.62;pointer-events:none;z-index:0;transition:opacity .12s ease}
.h3ct-track-clip:hover img,.h3ct-track-clip.selected img{opacity:.76}
.h3ct-track-clip.has-thumb::before{content:"";position:absolute;inset:0;z-index:1;pointer-events:none;background:linear-gradient(90deg,rgba(15,17,22,.88) 0%,rgba(15,17,22,.58) 48%,rgba(15,17,22,.16) 100%)}
.h3ct-track-clip span{position:relative}
.h3ct-track-clip .h3ct-boxlabel{position:relative;z-index:2;display:inline-flex;align-items:center;gap:5px;max-width:100%;padding:1px 8px 0 0;overflow:hidden;white-space:nowrap;pointer-events:none;text-shadow:0 1px 2px rgba(0,0,0,.85)}
.h3ct-track-clip .h3ct-clip-title{font-weight:600;font-size:11px;color:#f1f5fb;letter-spacing:.01em;flex:0 0 auto}
.h3ct-track-clip .h3ct-clip-meta{display:inline-flex;align-items:center;padding:0 5px;border-radius:999px;background:rgba(15,17,22,.66);border:1px solid rgba(255,255,255,.15);color:#d3dce9;font-size:10px;font-weight:500;line-height:15px;font-variant-numeric:tabular-nums;flex:0 0 auto;text-shadow:none}
.h3ct-track-clip .h3ct-clip-meta.is-done{border-color:rgba(124,212,167,.36);color:#bcecd3}
.h3ct-track-clip .h3ct-clip-meta.is-next{border-color:rgba(196,154,58,.48);color:#f3d796}
.h3ct-track-clip .h3ct-clip-meta.is-warn{border-color:rgba(217,160,74,.58);background:rgba(58,43,28,.8);color:#f6d499}
.h3ct-track-clip .h3ct-stack-badge{flex:0 0 auto}
.h3ct-track-clip .h3ct-stripes{position:absolute;left:0;right:0;bottom:0;z-index:2;pointer-events:none}.h3ct-track-clip .h3ct-stripe .on{position:absolute;top:0;bottom:0}
.h3ct-track-clip .h3ct-handle{position:absolute;right:0;top:0;bottom:0;width:min(var(--h3c-target-min,24px),35%);cursor:ew-resize;background:transparent;z-index:3;transition:background-color .12s ease,border-color .12s ease}
.h3ct-track-clip .h3ct-handle::after{content:"";position:absolute;top:50%;bottom:auto;right:4px;left:auto;width:2px;height:14px;transform:translateY(-50%);border-radius:2px;background:rgba(223,227,234,.6);opacity:0;pointer-events:none;transition:opacity .12s ease,background-color .12s ease,box-shadow .12s ease}
.h3ct-track-clip:hover .h3ct-handle::after,.h3ct-track-clip:focus-within .h3ct-handle::after,.h3ct-track-clip.selected .h3ct-handle::after{opacity:.75}
.h3ct-track-clip .h3ct-handle:hover{background:linear-gradient(270deg,rgba(61,107,184,.28) 0,rgba(61,107,184,.28) 8px,transparent 8px)}
.h3ct-track-clip .h3ct-handle:hover::after{opacity:1;background:#9dbef1;box-shadow:0 0 6px rgba(157,190,241,.75)}
.h3ct-track-clip .h3ct-handle.left{left:0;right:auto;border-left:2px solid transparent}.h3ct-track-clip .h3ct-handle.right{right:0;left:auto;border-right:2px solid transparent}
.h3ct-track-clip .h3ct-handle.left::after{left:4px;right:auto}.h3ct-track-clip .h3ct-handle.right::after{right:4px;left:auto}
.h3ct-track-clip .h3ct-handle.left:hover{background:linear-gradient(90deg,rgba(61,107,184,.28) 0,rgba(61,107,184,.28) 8px,transparent 8px);border-left-color:#9dbef1}.h3ct-track-clip .h3ct-handle.right:hover{border-right-color:#9dbef1}
.h3ct-track-add{display:flex;align-items:center;gap:6px;position:sticky;left:0;padding:6px 8px;width:max-content;color:#c3cad4;font-size:12px}
.h3ct-track-footer{flex:0 0 auto;background:#1d2027;border-top:1px solid #3c4350}.h3ct-track-message{margin:0;padding:0 8px;max-width:80ch;color:#edbd83;font-size:12px}.h3ct-track-message:empty{display:none}.h3ct-snap-guide{position:absolute;top:0;bottom:0;width:1px;background:#c8dfff;pointer-events:none;z-index:5}
.h3ct-track-clip.is-slipping{outline:2px solid #f0c674;outline-offset:-2px;cursor:ew-resize}
.h3ct-slip-preview{position:absolute;right:6px;bottom:4px;z-index:6;padding:1px 6px;border-radius:999px;background:rgba(15,17,22,.9);border:1px solid #f0c674;color:#fae0a2;font:600 10px/15px system-ui,sans-serif;font-variant-numeric:tabular-nums;pointer-events:none;white-space:nowrap;box-shadow:0 2px 6px rgba(0,0,0,.45)}
.h3ct-expand-cue{position:absolute;right:8px;top:50%;transform:translateY(-50%);z-index:4;display:inline-flex;align-items:center;gap:4px;padding:3px 9px;border-radius:999px;border:1px solid rgba(157,190,241,.48);background:rgba(21,25,34,.92);color:#cfe1ff;font:600 11px/1.2 system-ui,sans-serif;cursor:pointer;white-space:nowrap}
.h3ct-expand-cue:hover{border-color:#9dbef1;background:#26334a;color:#fff}
.h3ct-track-editor .h3ct-empty{position:absolute;inset:4px 6px;padding:0;display:flex;align-items:center;gap:6px;pointer-events:none}.h3ct-track-editor .h3ct-empty>*{pointer-events:auto}.h3ct-track-editor .h3ct-empty .h3ct-video-drop-slot{position:static;top:auto;bottom:auto;height:100%;width:clamp(140px,32%,260px);flex:0 1 auto}.h3ct-track-editor .h3ct-button{white-space:nowrap}
.h3ct-lane.h3ct-independent>.h3ct-track{display:none!important}
.h3ct-lane.h3ct-independent>.h3ct-stack:not(.h3ct-stack-tray){margin-left:var(--h3ct-track-head,68px);width:calc(100% * var(--h3ct-zoom,1) - var(--h3ct-track-head,68px))}
.h3ct-lane.h3ct-independent>.h3ct-stills,.h3ct-lane.h3ct-independent>.h3ct-ruler,.h3ct-lane>.h3ct-track-editor{width:calc(100% * var(--h3ct-zoom,1))}
.h3ct-independent>.h3ct-audio .h3ct-audio-lanes>.h3ct-audio-lane{margin-left:var(--h3ct-track-head,68px);width:calc(100% - var(--h3ct-track-head,68px));overflow:visible}
.h3ct-independent .h3ct-lane-header{position:sticky;left:0;margin-left:calc(-1 * var(--h3ct-track-head,68px));width:var(--h3ct-track-head,68px);height:100%;display:flex;align-items:center;gap:var(--h3c-target-gap,4px);background:#242932;border-right:1px solid #2c313c;padding:0 2px 0 8px;z-index:7;overflow:hidden;font-size:12px;color:#aab1bd}
.h3ct-lane.h3ct-independent{--h3ct-track-head:116px;--h3ct-playhead-offset:var(--h3ct-track-head)}
.h3ct-independent .h3ct-audio>.h3ct-row,.h3ct-independent .h3ct-text-lane{display:none!important}
.h3ct-independent .h3ct-audio .h3ct-audio-lanes>.h3ct-row{display:none!important}
.h3cx-track{flex-direction:column}.h3cx-track>.h3ct-lane{flex:1;min-height:0;overflow:auto;display:flex;flex-direction:column;border-radius:3px}.h3cx-track>.h3ct-lane>*{flex-shrink:0}.h3cx-track>.h3ct-lane>.h3ct-track-editor{flex:0 0 auto;min-height:0}.h3cx-track>.h3ct-hint{margin-bottom:0}.h3ct-track-editor .h3ct-text-cue{position:absolute;top:8px;bottom:8px;background:#4b405e;color:#f0e7fc;border:1px solid #847297;padding:3px;overflow:hidden;font:12px system-ui}
@media(pointer:coarse){.h3ci-button{min-height:var(--h3c-target-coarse,44px);min-width:var(--h3c-target-coarse,44px)}.h3ct-lane .h3ci-button.h3ct-lane-action{min-height:32px;min-width:32px;padding:4px!important}.h3ct-lane,.h3ct-lane.h3ct-independent{--h3ct-track-head:136px}.h3ct-track-row,.h3ct-track-body{min-height:56px}.h3ct-lane-action.h3ct-lane-delete{opacity:1}.h3ct-track-clip .h3ct-handle::after{opacity:.7}}
`;
export class TrackEditor {
 constructor(editor) {
  this.editor=editor;this.expanded=false;this.selectedTrack=null;
  this.root=el('div','h3ct-track-editor');this.rows=el('div');this.add=el('div','h3ct-track-add');this.message=el('p','h3ct-track-message');this.message.setAttribute('role','status');
  this.add.append(el('span',null,'Add lane'));
  for(const type of tracks.TYPES){const button=iconButton(type,`Add ${type} lane`,()=>this.addLane(type));button.dataset.laneType=type;this.add.append(button);}
  this.footer=el('div','h3ct-track-footer');this.footer.append(this.add,this.message);
  this.overlap=new OverlapInspector(editor);this.root.append(this.rows,this.overlap.root);
  if(!document.getElementById('h3ct-track-editor-style')){const style=el('style');style.id='h3ct-track-editor-style';style.textContent=CSS;document.head.append(style);}
 }
 mutate(operation, {reconcileMarkers=true}={}) {
  if(this.editor.promptDraftsReady?.()===false)return false;
  if(this.editor.readOnly.length)return false;
  const state=structuredClone(this.editor.state),id=this.editor.box()?.id,bridged=bridgeEnds(state);
  const ripple=this.editor.rippleMarkers!==false;
  model.setMarkerRipple(state,ripple);
  const beforeMarkers=reconcileMarkers&&ripple&&state.markers?.length?model.snapshotClipPlacements(state):null;
  try{const selected=model.withSuppressedMarkerReconcile(state,()=>operation(state));tracks.reconcileOverlapSwitches(state,{duration:(_,i)=>model.visibleFrames(state,i)});tracks.validate(state,(_,i)=>model.visibleFrames(state,i));model.clearNonLastLoop(state);
   if(reconcileMarkers&&state.markers?.length){if(beforeMarkers)model.reconcileMarkers(state,beforeMarkers,{ripple});else model.clampMarkers(state);}
   const kept=new Set(model.keptBridges(state).map(b=>b.before));
   if(bridged.some(({before,after})=>[before,after].every(x=>state.boxes.some(b=>b.id===x))&&!kept.has(after)))throw Error('That would separate a clip from its insertion bridge. Remove the bridge first.');const notice=tracks.formatSwitchReconcileNotice(tracks.consumeReconcileSummary(state));this.editor.host.undoStep?.();this.editor.state=state;this.editor.selected=Math.max(0,state.boxes.findIndex(b=>b.id===(selected??id)));this.editor.commit();this.editor.host.undoStep?.();this.message.textContent=notice;return true;}
  catch(error){this.message.textContent=error.message;return false;}
 }
 addLane(type) {
  let id;
  if(!this.mutate(state=>{id=tracks.addTrack(state,type);this.selectedTrack=id;}))return;
  this.expanded=true;this.render(this.span);this.editor.placePlayhead?.(this.span);
  if(type==='audio'){this.editor.audioLanes.pendingTrack=id;this.editor.audioLanes.upload.click();}
  if(type==='text'){this.editor.audioLanes.selectedTextTrack=id;this.editor.audioLanes.textUpload.click();}
 }
 notifyLocked(trackId) {
  const msg=tracks.trackLockedMessage(this.editor.state,trackId);
  this.message.textContent=msg;
  this.editor.host?.showToast?.(msg);
  return false;
 }
 toggleTrackLock(id) {
  if(this.editor.readOnly.length)return false;
  const track=tracks.findTrack(this.editor.state,id);
  if(!track)return false;
  const nextLocked=!tracks.isTrackLocked(this.editor.state,id);
  const ok=this.mutate(state=>{tracks.setTrackLocked(state,id,nextLocked);});
  if(ok)this.editor.host?.showToast?.(nextLocked?`Locked ${track.name}`:`Unlocked ${track.name}`);
  return ok;
 }
 removeLane(id) {
  if(this.editor.readOnly.length)return;
  if(tracks.isTrackLocked(this.editor.state,id))return this.notifyLocked(id);
  const state=this.editor.state,track=state.tracks.find(t=>t.id===id),contents=tracks.trackContents(state,id);
  const hadContents=Object.values(contents).some(Boolean);
  const ok=this.mutate(state=>{const gone=state.boxes.filter(b=>b.track===id).map(b=>b.id);tracks.removeTrack(state,id);model.forgetBoxes(state,gone);});
  if(ok&&track)this.editor.host?.showUndoToast?.(hadContents?`Deleted ${track.name} and its contents`:`Deleted ${track.name}`);
 }
 addClip() {
  const targetTrack=this.editor.state.tracks?.find(t=>t.id===this.selectedTrack&&t.type==='video')??this.editor.state.tracks?.find(t=>t.type==='video');
  if(targetTrack&&tracks.isTrackLocked(this.editor.state,targetTrack.id))return this.notifyLocked(targetTrack.id);
  this.mutate(state=>{
   const track=state.tracks.find(t=>t.id===this.selectedTrack&&t.type==='video')??state.tracks.find(t=>t.type==='video');
   const id=track?.id??tracks.addTrack(state,'video');this.selectedTrack=id;
   const context=this.editor.host.context();
   const sameTrack=tracks.placements(state).filter(p=>p.track===id).sort((a,b)=>a.start-b.start);
   let start=Math.max(0,Math.round(this.editor.playheadFrame??tracks.durationFrames(state)));
   const resolveAt=(at)=>{
    const prev=sameTrack.find(p=>p.end===at);
    const prevBox=prev?state.boxes.find(b=>b.id===prev.id):null;
    const continues=!!prevBox&&!prevBox.layers?.length;
    return {continues,frames:model.defaultFrames(!continues,context)};
   };
   for(const p of sameTrack){
    const {frames}=resolveAt(start);
    if(p.end>start&&p.start<start+frames)start=p.end;
   }
   const {continues,frames}=resolveAt(start);
   const box={id:model.newId(state),track:id,start,frames,cut:!continues,memory:state.bible?'cast':'scene',prompt:'',seed:model.newSeed(),first:'',last:''};
   state.boxes.push(box);return box.id;
  });this.editor.inspectClip({reveal: !this.editor.expandedTimeline?.active});
 }
 move(delta) {
  const step=delta<0?-1:delta>0?1:0;
  if(!step)return;
  this.editor.syncSelectedIds?.();
  const activeBox=this.editor.box?.();
  const selectedIds=this.editor.selectedIds?.size>0
   ?new Set(this.editor.selectedIds)
   :(activeBox?new Set([activeBox.id]):new Set());
  if(!selectedIds.size)return;
  const lockedBox=this.editor.state.boxes.find(b=>selectedIds.has(b.id)&&tracks.isBoxOnLockedTrack(this.editor.state,b));
  if(lockedBox)return this.notifyLocked(lockedBox.track);
  const selIndices=this.editor.state.boxes.map((b,i)=>selectedIds.has(b.id)?i:-1).filter(i=>i>=0);
  const bounds=tracks.moveBounds(this.editor.state,selIndices);
  if((step<0&&!bounds.canMoveEarlier)||(step>0&&!bounds.canMoveLater))return;
  const ok=this.mutate(state=>{
   const seenTracks=new Set();
   let moved=false;
   for(let i=0;i<state.boxes.length;i++){
    const box=state.boxes[i];
    if(!selectedIds.has(box.id)||seenTracks.has(box.track))continue;
    seenTracks.add(box.track);
    const order=[...tracks.trackIndices(state,i)];
    if(step<0){
     for(let pos=1;pos<order.length;pos++){
      const curIdx=order[pos],prevIdx=order[pos-1];
      if(!selectedIds.has(state.boxes[curIdx].id)||selectedIds.has(state.boxes[prevIdx].id))continue;
      const first=state.boxes[prevIdx],last=state.boxes[curIdx];
      const firstLen=tracks.visibleLength(first),lastLen=tracks.visibleLength(last);
      const gap=last.start-first.start-firstLen,start=first.start;
      last.start=start;first.start=start+lastLen+gap;
      order[pos-1]=curIdx;order[pos]=prevIdx;
      moved=true;
     }
    }else{
     for(let pos=order.length-2;pos>=0;pos--){
      const curIdx=order[pos],nextIdx=order[pos+1];
      if(!selectedIds.has(state.boxes[curIdx].id)||selectedIds.has(state.boxes[nextIdx].id))continue;
      const first=state.boxes[curIdx],last=state.boxes[nextIdx];
      const firstLen=tracks.visibleLength(first),lastLen=tracks.visibleLength(last);
      const gap=last.start-first.start-firstLen,start=first.start;
      last.start=start;first.start=start+lastLen+gap;
      order[pos]=nextIdx;order[pos+1]=curIdx;
      moved=true;
     }
    }
   }
   if(moved)model.normalize(state,this.editor.host.context());
   return activeBox?.id;
  });
  if(ok&&selectedIds.size>1){
   this.editor.selectedIds=new Set(selectedIds);
   this.editor.selectionAnchor=this.editor.selected;
  }
  this.editor.inspectClip();
 }
 moveGroup(deltaFrames,ids=null) {
  const delta=Math.round(Number(deltaFrames)||0);
  if(!delta)return false;
  const targets=ids?new Set(ids):new Set(this.editor.selectedIds?.size?[...this.editor.selectedIds]:(this.editor.box()?[this.editor.box().id]:[]));
  if(!targets.size)return false;
  return this.mutate(state=>{
   const chosen=state.boxes.filter(b=>targets.has(b.id));
   if(!chosen.length)return;
   const lockedBox=chosen.find(b=>tracks.isBoxOnLockedTrack(state,b));
   if(lockedBox)throw Error(tracks.trackLockedMessage(state,lockedBox.track));
   const minStart=Math.min(...chosen.map(b=>b.start));
   const clamped=Math.max(-minStart,delta);
   for(const b of chosen)b.start=Math.max(0,b.start+clamped);
   return this.editor.box()?.id??chosen[0].id;
  });
 }
 duplicate() {
  this.editor.syncSelectedIds?.();
  const targetIds=this.editor.selectedIds?.size>1?[...this.editor.selectedIds]:null;
   if(targetIds){
    let createdIds=[];
    const ok=this.mutate(state=>{
     const targetSet=new Set(targetIds);
     const chosen=state.boxes
      .map((b,i)=>({box:b,index:i}))
      .filter(({box})=>targetSet.has(box.id))
      .sort((a,b)=>a.box.start-b.box.start||a.index-b.index);
     if(!chosen.length)return;
     const lockedItem=chosen.find(({box})=>tracks.isBoxOnLockedTrack(state,box));
     if(lockedItem)throw Error(tracks.trackLockedMessage(state,lockedItem.box.track));
     const context=this.editor.host.context();
     const byTrack=new Map();
     for(const item of chosen){
      const list=byTrack.get(item.box.track)??[];
      list.push(item.box);
      byTrack.set(item.box.track,list);
     }
     const trackBounds=new Map();
     for(const [trackId,list] of byTrack.entries()){
      const minStart=Math.min(...list.map(b=>b.start));
      const maxEnd=Math.max(...list.map(b=>b.start+tracks.visibleLength(b)));
      trackBounds.set(trackId,{minStart,maxEnd});
     }
     createdIds=[];
     for(const {box:orig} of chosen){
      const origIdx=state.boxes.indexOf(orig);
      const copyIdx=model.duplicateBox(state,origIdx,context);
      const copy=state.boxes[copyIdx];
      copy.cut=true;
      copy.frames=model.playedFrames(copy.frames,copy.exact||copy.imported===true,true);
      const bounds=trackBounds.get(orig.track);
      copy.start=bounds.maxEnd+(orig.start-bounds.minStart);
      const copyLen=tracks.visibleLength(copy);
      for(const p of tracks.placements(state,(_,i)=>model.visibleFrames(state,i)).filter(p=>p.track===copy.track&&p.id!==copy.id).sort((a,b)=>a.start-b.start)){
       if(p.end>copy.start&&p.start<copy.start+copyLen)copy.start=p.end;
      }
      createdIds.push(copy.id);
     }
     return createdIds[0];
    });
    if(ok&&createdIds.length){
     this.editor.selectedIds=new Set(createdIds);
     this.editor.selectionAnchor=this.editor.selected;
     this.editor.renderTrack();
     this.editor.renderPanel();
     this.editor.inspectClip();
    }
    return;
   }
   this.mutate(state=>{
    const original=state.boxes[this.editor.selected];
    if(tracks.isBoxOnLockedTrack(state,original))throw Error(tracks.trackLockedMessage(state,original?.track));
    const index=model.duplicateBox(state,this.editor.selected,this.editor.host.context()),copy=state.boxes[index];
   copy.cut=true;
   copy.frames=model.playedFrames(copy.frames,copy.exact||copy.imported===true,true);
   copy.start=original.start+tracks.visibleLength(original);
   const copyLen=tracks.visibleLength(copy);
   for(const p of tracks.placements(state,(_,i)=>model.visibleFrames(state,i)).filter(p=>p.track===copy.track&&p.id!==copy.id).sort((a,b)=>a.start-b.start))if(p.end>copy.start&&p.start<copy.start+copyLen)copy.start=p.end;
   return copy.id;
  });this.editor.inspectClip();
 }
 removeClip() {
  return this.deleteSelected({lift:false});
 }
 deleteSelected({lift=false,ids=null}={}) {
  const targetIds=ids?.length?[...ids]:(this.editor.selectedIds?.size?[...this.editor.selectedIds]:(this.editor.box()?[this.editor.box().id]:[]));
  if(!targetIds.length)return false;
  const gone=new Set(targetIds);
  const lockedTarget=this.editor.state.boxes.find(b=>gone.has(b.id)&&tracks.isBoxOnLockedTrack(this.editor.state,b));
  if(lockedTarget)return this.notifyLocked(lockedTarget.track);
  const ok=this.mutate(state=>{
   const removedByTrack=new Map();
   for(const box of state.boxes){
    if(!gone.has(box.id))continue;
    const list=removedByTrack.get(box.track)??[];
    list.push({start:box.start,visible:tracks.visibleLength(box)});
    removedByTrack.set(box.track,list);
   }
   const staleBridges=new Set(bridgeEnds(state).filter(({before,after})=>gone.has(before)||gone.has(after)).map(e=>e.after));
   const firstGone=state.boxes.findIndex(b=>gone.has(b.id));
   state.boxes=state.boxes.filter(b=>!gone.has(b.id));
   if(!lift){
    for(const box of state.boxes){
     const removed=removedByTrack.get(box.track);
     if(!removed?.length)continue;
     const shift=removed.filter(r=>r.start+r.visible<=box.start).reduce((sum,r)=>sum+r.visible,0);
     if(shift>0)box.start=Math.max(0,box.start-shift);
    }
   }
   state.overlap_switches=state.overlap_switches?.filter(s=>!gone.has(s.from)&&!gone.has(s.to))??[];
   if(state.bridges)state.bridges=state.bridges.filter(b=>!staleBridges.has(b.before));
   model.forgetBoxes(state,[...gone]);
   model.normalize(state,this.editor.host.context());
   return state.boxes[Math.min(Math.max(0,firstGone),state.boxes.length-1)]?.id;
  });
  if(ok){
   this.editor.selectedIds=this.editor.box()?new Set([this.editor.box().id]):new Set();
   this.editor.selectionAnchor=this.editor.selected;
   this.editor.inspectClip();
  }
  return ok;
 }
 decorateAudio() {
  const audio=this.editor.audioLanes,state=this.editor.state;
  audio.header.hidden=true;audio.textLane.hidden=!audio.text||tracks.enabled(state);
  const lanes=[...audio.lanes.children].filter(n=>n.classList.contains('h3ct-audio-lane')&&!n.classList.contains('h3ct-row'));
  for(const [index,lane] of lanes.entries()){
   const recording=audio.clips[index];if(!recording)continue;
   const track=state.tracks?.find(t=>t.id===recording.track);
   const locked=track?.locked===true;
   // Taking a header out and putting a new one in restyles the whole ComfyUI page, so one that already says the same stays.
   const signature=JSON.stringify([recording.slot,recording.track,track?.name??index,tracks.enabled(state),locked]);
   const host=tracks.enabled(state)&&lane._audioHeadTop?lane._audioHeadTop:lane;
   if(lane._trackHeader?.parentNode===host&&lane._trackSignature===signature)continue;
   lane._trackHeader?.remove();
   const header=el('div','h3ct-lane-header');
   header.append(laneLabel({type:'audio',name:track?.name??`Audio ${index+1}`}));
   const remove=laneAction('trash',`Delete ${track?.name??'audio lane'}`,()=>{
    if(this.editor.readOnly?.length)return;
    if(track&&tracks.isTrackLocked(this.editor.state,track.id))return this.notifyLocked(track.id);
    const ok=this.mutate(state=>{tracks.enableTracks(state);const clip=state.audio_clips.find(c=>c.slot===recording.slot);if(clip)tracks.removeTrack(state,clip.track);});
    if(ok)this.editor.host?.showUndoToast?.(`Deleted ${track?.name??'audio lane'}`);
   });
   remove.disabled=(this.editor.readOnly?.length??0)>0||locked;
   remove.classList.add('h3ct-lane-delete');header.append(remove);
   if(tracks.enabled(state)&&lane._audioHeadTop){
    header.classList.add('in-audio-head');
    lane._audioHeadTop.replaceChildren(header);
   }else{
    if(lane._audioHeadTop&&![...(lane._audioHeadTop.children??[])].some(c=>c.classList?.contains('h3ct-audio-lane-slot'))){
     lane._audioHeadTop.replaceChildren(el('span','h3ct-audio-lane-slot',`@${recording.slot}`));
    }
    if(!tracks.enabled(state)){header.style.marginLeft='0';header.style.position='absolute';header.style.right='0';}
    lane.prepend(header);
   }
   lane._trackHeader=header;lane._trackSignature=signature;
  }
 }
 render(span, cache = null) {
  const state=this.editor.state,active=tracks.enabled(state),rows=[];
  this.editor.laneEl.classList.toggle('h3ct-independent',active);
  this.add.querySelectorAll?.('button').forEach(b=>b.disabled=this.editor.readOnly.length>0);
  if(!active){this.span=span??Math.max(1,model.totalFrames(state,cache?.renderIndex?.trackIndex));if(this.rows.firstChild)this.rows.replaceChildren();return;}
  const renderIndex=cache?.renderIndex??model.buildAudioIndex(state),trackIndex=renderIndex.trackIndex;
  this.span=span??Math.max(1,trackIndex.durationFrames);
  const connectedSets=cache?.connectedSets??this.editor.connectedSets();
  const context=this.editor.host.context();
  const described=cache?.described??new Array(state.boxes.length);
  const ctx={renderIndex,trackIndex,connectedSets,context,described,continuityReports:cache?.continuityReports??null};
  const videoTracks=state.tracks.filter(t=>t.type==='video');
  const canImport=!this.editor.readOnly.length&&typeof this.editor.host?.importVideo==='function';
  const master=this.row({id:'combined',type:'video',name:'All video lanes'},false);
  const toggle=laneAction(this.expanded?'collapse':'expand',this.expanded?'Collapse video lanes':'Expand video lanes',()=>{this.expanded=!this.expanded;this.render(this.span);this.editor.placePlayhead?.(this.span);});toggle.setAttribute('aria-expanded',String(this.expanded));master.head.append(toggle);
  const masterTrack=videoTracks.find(t=>t.id===this.selectedTrack)??videoTracks[0]??null;
  this.attachVideoDrop(master.body,masterTrack?.id??null);
  for(const p of visibleSpans(state,trackIndex))if(p.id)this.clip(master.body,trackIndex.indexById.get(p.id)??-1,p.start,p.end,false,ctx);
  if(this.editor.buildBridgeOverlayNodes)master.body.append(...this.editor.buildBridgeOverlayNodes(this.span,{trackIndex}));
  if(this.editor.buildRangeOverlayNodes)master.body.append(...this.editor.buildRangeOverlayNodes(this.span));
  if(!this.expanded&&canImport&&masterTrack){
   const masterTail=trackIndex.durationFrames;
   master.body.append(this.videoDropSlot(masterTrack,masterTail,{isEmpty:masterTail===0&&!state.boxes.length,inEmptyWrap:false,body:master.body}));
  }
  if(!this.expanded){
   const cue=el('button','h3ct-expand-cue','Expand lanes to edit');
   cue.type='button';
   cue.dataset.action='expand-lanes-cue';
   cue.title='Expand individual video lanes to drag, trim, or slip clips';
   cue.addEventListener('pointerdown',event=>event.stopPropagation());
   cue.addEventListener('click',event=>{event.preventDefault();event.stopPropagation();this.expanded=true;this.render(this.span);this.editor.placePlayhead?.(this.span);});
   master.body.append(cue);
  }
  rows.push(master.root);
  const placements=trackIndex.placements,pairs=overlapPairs(placements,trackIndex.indexById);
  if(pairs.length){
   const row=this.row({id:'overlaps',name:'Overlaps'},false);row.root.classList.add('h3ct-overlap-row');
   for(const pair of pairs){const ai=(trackIndex.indexById.get(pair.a.id)??-1)+1,bi=(trackIndex.indexById.get(pair.b.id)??-1)+1;
    const button=iconButton('video',`Edit overlap between clips ${ai} and ${bi}`,()=>this.overlap.show(button.dataset.from,button.dataset.to));button.classList.add('h3ct-overlap-mark');button.dataset.from=pair.a.id;button.dataset.to=pair.b.id;button.append(el('span',null,`${ai} / ${bi}`));button.style.left=`${100*pair.start/this.span}%`;button.style.maxWidth=`${Math.max(28,100*(pair.end-pair.start)/this.span)}%`;row.body.append(button);
   }rows.push(row.root);
  }
  if(this.expanded)for(const track of [...videoTracks].reverse()){
   const row=this.row(track);
   row.root.classList.toggle('selected',this.selectedTrack===track.id);
   row.head.addEventListener('click',()=>{this.selectedTrack=track.id;this.render(this.span);});
   row.body.addEventListener('pointerdown',event=>{if(event.target===row.body)this.editor.marqueeStart?.(event,row.body,{trackId:track.id});});
   this.attachVideoDrop(row.body,track.id);
   const trackBoxes=trackIndex.byTrack.get(track.id)??[];
   for(const idx of trackBoxes){const p=placements[idx];this.clip(row.body,idx,p.start,p.end,true,ctx);}
   for(let k=0;k<trackBoxes.length-1;k++){
    const leftIdx=trackBoxes[k],rightIdx=trackBoxes[k+1];
    const leftSpan=placements[leftIdx],rightSpan=placements[rightIdx];
    if(leftSpan.end!==rightSpan.start)continue;
    if(!this.editor.isClipRendered?.(leftIdx)||!this.editor.isClipRendered?.(rightIdx))continue;
    const leftBoxId=state.boxes[leftIdx].id,rightBoxId=state.boxes[rightIdx].id;
    const seam=el('div','h3ct-seam-handle');
    seam.dataset.seamLeft=String(leftIdx);seam.dataset.seamRight=String(rightIdx);
    seam.title=`Drag side or use Arrow keys to trim Clip ${leftIdx+1} / Clip ${rightIdx+1}; Shift+Drag or Shift+Arrow to slide seam`;
    seam.style.left=`${100*leftSpan.end/this.span}%`;
    seam.addEventListener('pointerdown',event=>{
     if(event.button!==0)return;
     if(event.shiftKey){this.slideDrag(event,leftIdx,rightIdx,seam,row.body);return;}
     const sRect=seam.getBoundingClientRect();
     let center;
     if(sRect.width>0){center=sRect.left+sRect.width/2;}
     else{const bRect=row.body.getBoundingClientRect();center=bRect.left+(leftSpan.end/this.span)*bRect.width;}
     const onLeft=event.clientX<center;
     const targetIdx=onLeft?leftIdx:rightIdx,targetBox=state.boxes[targetIdx];
     const targetEl=[...(row.body.children??[])].find(n=>n.dataset?.boxId===targetBox?.id)??seam;
     this.trimDrag(event,targetIdx,targetEl,row.body,onLeft?'right':'left');
    });
    attachAccessibleSlider(seam,{
     handleKey:`track-seam-${leftBoxId}-${rightBoxId}`,
     label:()=>{const l=this.editor.state.boxes.findIndex(b=>b.id===leftBoxId),r=this.editor.state.boxes.findIndex(b=>b.id===rightBoxId);return `Seam ${(l>=0?l:leftIdx)+1}-${(r>=0?r:rightIdx)+1}`;},
     hintKind:'seam',
     isDisabled:()=>this.editor.readOnly.length>0,
     getMin:()=>{const l=this.editor.state.boxes.findIndex(b=>b.id===leftBoxId);if(l<0)return 0;const b=this.editor.state.boxes[l];return (Number.isInteger(b.trim_in)&&b.trim_in>0?b.trim_in:0)+1;},
     getMax:()=>{const l=this.editor.state.boxes.findIndex(b=>b.id===leftBoxId);return l>=0?model.renderedFrames(this.editor.state,l):1;},
     getValue:()=>{const l=this.editor.state.boxes.findIndex(b=>b.id===leftBoxId);if(l<0)return 0;const b=this.editor.state.boxes[l],t=model.renderedFrames(this.editor.state,l);return Number.isInteger(b.trim_out)?Math.min(t,b.trim_out):t;},
     step:1,coarseStep:10,
     formatValue:v=>`Seam ${formatFrameTime(v,model.FPS)}`,
     onChange:next=>this.nudgeTrim(leftBoxId,'right',next),
     onShiftStep:delta=>this.nudgeSlide(leftBoxId,rightBoxId,delta),
    });
    row.body.append(seam);
   }
   if(this.editor.buildBridgeOverlayNodes)row.body.append(...this.editor.buildBridgeOverlayNodes(this.span,{trackId:track.id,trackIndex}));
   if(this.editor.buildRangeOverlayNodes)row.body.append(...this.editor.buildRangeOverlayNodes(this.span,{trackId:track.id}));
   const tailStart=trackBoxes.length?placements[trackBoxes[trackBoxes.length-1]].end:0;
   if(!trackBoxes.length){
    const empty=el('div','h3ct-empty');
    const add=iconButton('plus',`Add clip to ${track.name}`,()=>{if(tracks.isTrackLocked(this.editor.state,track.id))return this.notifyLocked(track.id);this.selectedTrack=track.id;this.addClip();});
    add.disabled=this.editor.readOnly.length>0||track.locked===true;
    empty.append(add);
    if(canImport&&track.locked!==true)empty.append(this.videoDropSlot(track,0,{isEmpty:true,inEmptyWrap:true,body:row.body}));
    row.body.append(empty);
   }else if(canImport&&track.locked!==true){
    row.body.append(this.videoDropSlot(track,tailStart,{isEmpty:false,inEmptyWrap:false,body:row.body}));
   }
   rows.push(row.root);
  }
  const readOnly=this.editor.readOnly.length>0||this.editor.promptDraftsReady?.()===false;
  for(const track of state.tracks.filter(t=>t.type==='text')){
   const row=this.row(track),attachment=state.text_lanes?.find(t=>t.track===track.id)?.attachment;
   row.head.addEventListener('click',()=>{this.editor.audioLanes.selectedTextTrack=track.id;this.editor.audioLanes.renderText();this.editor.audioLanes.selectText();});
   if(attachment)for(const cue of attachment.cues??[]){const mark=el('button','h3ct-text-cue',cue.text);mark.title=cue.text;const clock=attachment.sync_audio?state.audio_clips?.find(c=>c.slot===attachment.audio_slot):attachment;if(!clock)continue;const start=(clock.start+cue.start-clock.source_start)*24;mark.style.left=`${100*start/this.span}%`;mark.style.width=`${100*(cue.end-cue.start)*24/this.span}%`;mark.addEventListener('click',()=>row.head.click());row.body.append(mark);}
   else {const uploadBtn=iconButton('upload',`Import timed text into ${track.name}`,()=>{if(this.editor.readOnly.length||this.editor.promptDraftsReady?.()===false)return;if(tracks.isTrackLocked(this.editor.state,track.id))return this.notifyLocked(track.id);this.editor.audioLanes.selectedTextTrack=track.id;this.editor.audioLanes.textUpload.click();});uploadBtn.disabled=readOnly||track.locked===true;row.body.append(uploadBtn);}rows.push(row.root);
  }
  for(const track of state.tracks.filter(t=>t.type==='audio'&&!state.audio_clips?.some(c=>c.track===t.id))){const row=this.row(track);const uploadBtn=iconButton('upload',`Add audio to ${track.name}`,()=>{if(this.editor.readOnly.length||this.editor.promptDraftsReady?.()===false)return;if(tracks.isTrackLocked(this.editor.state,track.id))return this.notifyLocked(track.id);this.editor.audioLanes.pendingTrack=track.id;this.editor.audioLanes.upload.click();});uploadBtn.disabled=readOnly||track.locked===true;row.body.append(uploadBtn);rows.push(row.root);}
  preserveHandleFocus(this.rows,()=>{replaceChanged(this.rows,rows,row=>row.dataset.track);});
 }
 videoDropSlot(track,tailStart,{isEmpty=false,inEmptyWrap=false,body=null}={}) {
  const slot=el('button','h3ct-video-drop-slot');
  slot.type='button';
  slot.dataset.dropSlot=track.id;
  slot.dataset.tailStart=String(tailStart);
  slot.disabled=this.editor.readOnly.length>0||this.editor.importingVideos;
  const label=isEmpty?'Drop or click to add video':'Add video';
  slot.setAttribute('aria-label',`${label} to ${track.name}`);
  slot.title=`Click or drop video files to add to ${track.name}`;
  slot.append(icon('plus'),el('span',null,label));
  if(!inEmptyWrap){
   const leftPct=100*tailStart/this.span;
   const remPct=100*Math.max(0,this.span-tailStart)/this.span;
   slot.style.left=tailStart===0?'6px':`calc(${leftPct}% + 6px)`;
   slot.style.width=tailStart===0?'clamp(160px, calc(100% - 12px), 240px)':`clamp(96px, calc(${remPct}% - 12px), 220px)`;
   slot.style.maxWidth=tailStart===0?'calc(100% - 12px)':`calc(${remPct}% - 12px)`;
   slot.style.top='4px';
   slot.style.bottom='4px';
  }
  slot.addEventListener('pointerdown',event=>event.stopPropagation());
  slot.addEventListener('click',event=>{
   event.preventDefault();event.stopPropagation();
   const targetTrack=slot.dataset.dropSlot||track.id;
   this.selectedTrack=targetTrack;
   this.editor.chooseImportVideos?.({trackId:targetTrack});
  });
  slot.addEventListener('dragover',event=>{
   if(this.editor.readOnly.length||this.editor.importingVideos||typeof this.editor.host?.importVideo!=='function')return;
   if(!hasVideoDragFiles(event.dataTransfer))return;
   event.preventDefault();
   if(event.dataTransfer)event.dataTransfer.dropEffect='copy';
   slot.classList.add('h3ct-drop-over');
  });
  slot.addEventListener('dragleave',event=>{
   if(event.target===slot||!slot.contains(event.relatedTarget))slot.classList.remove('h3ct-drop-over');
  });
  slot.addEventListener('drop',event=>{
   slot.classList.remove('h3ct-drop-over');
   body?.classList.remove('h3ct-drop-over');
   if(event._h3cVideoDropHandled)return;
   if(this.editor.readOnly.length||this.editor.importingVideos||typeof this.editor.host?.importVideo!=='function')return;
   const videoFiles=Array.from(event.dataTransfer?.files??[]).filter(isVideoFile);
   if(!videoFiles.length)return;
   event._h3cVideoDropHandled=true;
   event.preventDefault();
   event.stopPropagation();
   const targetTrack=slot.dataset.dropSlot||track.id;
   if(targetTrack)this.selectedTrack=targetTrack;
   this.editor.importVideoFiles?.(videoFiles,{trackId:targetTrack});
  });
  return slot;
 }
 attachVideoDrop(body,trackId) {
  body.addEventListener('dragover',event=>{
   if(this.editor.readOnly.length||this.editor.importingVideos||typeof this.editor.host?.importVideo!=='function')return;
   if(trackId&&tracks.isTrackLocked(this.editor.state,trackId))return;
   if(!hasVideoDragFiles(event.dataTransfer))return;
   event.preventDefault();
   if(event.dataTransfer)event.dataTransfer.dropEffect='copy';
   body.classList.add('h3ct-drop-over');
  });
  body.addEventListener('dragleave',event=>{
   if(event.target===body||!body.contains(event.relatedTarget))body.classList.remove('h3ct-drop-over');
  });
  body.addEventListener('drop',event=>{
   body.classList.remove('h3ct-drop-over');
   if(event._h3cVideoDropHandled)return;
   if(this.editor.readOnly.length||this.editor.importingVideos||typeof this.editor.host?.importVideo!=='function')return;
   const videoFiles=Array.from(event.dataTransfer?.files??[]).filter(isVideoFile);
   if(!videoFiles.length)return;
   event._h3cVideoDropHandled=true;
   event.preventDefault();
   event.stopPropagation();
   if(trackId&&tracks.isTrackLocked(this.editor.state,trackId))return this.notifyLocked(trackId);
   if(trackId)this.selectedTrack=trackId;
   this.editor.importVideoFiles?.(videoFiles,{trackId});
  });
 }
 row(track,deletable=true) {
  const locked=track?.locked===true;
  const root=el('div','h3ct-track-row'),head=el('div','h3ct-track-head'),body=el('div','h3ct-track-body');
  root.dataset.track=track.id;
  root.classList.toggle('is-locked',locked);
  head.append(laneLabel(track));
  if(deletable){
   const lockBtn=laneAction(locked?'lock':'unlock',locked?`Unlock ${track.name}`:`Lock ${track.name}`,event=>{event?.stopPropagation?.();this.toggleTrackLock(track.id);});
   lockBtn.classList.add('h3ct-lane-lock');
   lockBtn.classList.toggle('is-active',locked);
   lockBtn.dataset.trackLock=track.id;
   lockBtn.setAttribute('aria-pressed',String(locked));
   lockBtn.disabled=this.editor.readOnly.length>0;
   head.append(lockBtn);
   const remove=laneAction('trash',`Delete ${track.name}`,event=>{event?.stopPropagation?.();this.removeLane(track.id);});
   remove.classList.add('h3ct-lane-delete');
   remove.disabled=this.editor.readOnly.length>0||locked;
   head.append(remove);
  }
  root.append(head,body);return {root,head,body};
 }
 clip(body,index,start,end,editable,ctx=null) {
  const state=this.editor.state,box=state.boxes[index];if(!box)return;
  const context=ctx?.context??this.editor.host.context();
  const info=ctx?(ctx.described[index]??=this.editor.describe(index,ctx.connectedSets,context,ctx.renderIndex))
   :this.editor.describe(index,this.editor.connectedSets(),context);
  const status=this.editor.statusOf(box),seamWarnings=(this.editor.stale?null:status?.seam_warnings)??[];
  const checkIssue=!this.editor.stale&&hasCheckIssue(status?.check);
  const hasPrev=tracks.previousIndex(state,index,false,ctx?.trackIndex)!=null,cutMark=hasPrev&&!!box.cut;
  const hasWarning=info.warnings.length>0||seamWarnings.length>0||checkIssue;
  const visible=Math.max(1,end-start);
  const renderedTotal=model.renderedFrames(state,index);
  const isRendered=Boolean(this.editor.isClipRendered?.(index));
  const isTrimmedLeft=Number.isInteger(box.trim_in)&&box.trim_in>0;
  const isTrimmedRight=Number.isInteger(box.trim_out)&&box.trim_out<renderedTotal;
  const inSelection=Boolean(this.editor.selectedIds?.has(box.id));
  const isDisabled=model.clipDisabled(box);
  const item=el('div','h3ct-track-clip');item.tabIndex=0;item.setAttribute('role','button');item.setAttribute('aria-label',isDisabled?`Clip ${index+1}, disabled`:`Clip ${index+1}`);
  const isImported=model.isImported(state,index);
  const isMissing=status?.status==='missing';
  const isLoopClosing=model.isLoopClosing(state,index,ctx?.trackIndex);
  const loopInfo=isLoopClosing?resolveLoopTargetInfo(state,{
    status:this.editor.status,
    images:ctx?.connected?.images??this.editor.host?.connected?.().images??[],
    context,
    trackIndex:ctx?.trackIndex??null,
    boxIndex:index,
  }):null;
  item.dataset.boxId=box.id;item.dataset.rendered=isRendered?'1':'0';item.dataset.index=String(index);item.dataset.disabled=isDisabled?'1':'0';
  item.dataset.loop=!isLoopClosing?'':loopInfo?.stale?'stale':(loopInfo&&!loopInfo.ready)?'warn':'on';
  const clipColor=model.clipColor(box);
  if(clipColor){
   item.dataset.clipColor=clipColor;
   if(typeof item.style?.setProperty==='function')item.style.setProperty('--h3c-clip-color',clipColor);
   else item.style['--h3c-clip-color']=clipColor;
  }
  const matchSet=this.editor.timelineIndex?.getMatchSet?.()??null;
  const isDimmed=Boolean(matchSet&&!matchSet.has(box.id));
  item.dataset.filterMatch=!matchSet?'':(isDimmed?'0':'1');
  if(status)item.classList.add(status.status);
  item.classList.toggle('h3ct-dimmed',isDimmed);
  item.classList.toggle('is-disabled',isDisabled);
  item.classList.toggle('imported',isImported);
  item.classList.toggle('loop-closing',isLoopClosing);
  item.classList.toggle('selected',index===this.editor.selected||inSelection);
  item.classList.toggle('multi-selected',(this.editor.selectedIds?.size??0)>1&&inSelection);
  item.classList.toggle('trimmed-left',isTrimmedLeft);
  item.classList.toggle('trimmed-right',isTrimmedRight);
  item.classList.toggle('problem',info.problems.length>0);
  item.classList.toggle('warning',hasWarning);
  item.classList.toggle('cut',cutMark);
  item.classList.toggle('new-scene',cutMark&&!!box.new_scene);
  item.style.left=`${100*start/this.span}%`;item.style.width=`${100*visible/this.span}%`;
  item.title=[`Clip ${index+1}: ${model.lengthLabel(state,index,context)}`,
   isDisabled?'Disabled (skipped in playback & export; press D to enable)':'',
   isImported?`Imported${box.import_name?` · ${box.import_name}`:''}${status?.video?.width&&status?.video?.height?` · ${status.video.width}×${status.video.height}`:''}`:info.mode,
   isLoopClosing?`Loop to start: ${loopInfo?.stale?`outdated (Clip ${loopInfo.clipNumber} changed)`:loopInfo?.ready?loopInfo.sourceLabel:(loopInfo?.reason||'needs Clip 1 opening frame')}`:'',
   status?.status==='outdated'?`Outdated take, still playing: ${status.reason??'the box changed since it was rendered'} Regenerate it to update it.`:status?.reason,
   box.prompt.trim().slice(0,160),...info.problems,...seamWarnings.map(w=>w.message),
   checkIssue?'Continuity check found issues (open Takes → Continuity check).':'',...info.warnings].filter(Boolean).join('\n');
  const thumb=status?.thumb;
  item.classList.toggle('has-thumb',Boolean(thumb));
  if(thumb){const img=el('img');img.dataset.src=this.editor.host.viewUrl(thumb);img.alt='';img.draggable=false;item.append(img);}
  const mark={done:' ✓',next:' ●',outdated:' ⟳',missing:' ⚠'}[status?.status]??'';
  const warn=!info.problems.length&&(seamWarnings.length>0||checkIssue)?' ⚠':'';
  const takeCount=Number(status?.takes)>1?` · ${status.takes}t`:'';
  const label=el('span','h3ct-boxlabel');
  label.append(el('span','h3ct-clip-title',`${cutMark?'✂ ':''}#${index+1}`));
  const meta=el('span','h3ct-clip-meta',`${model.seconds(visible)}s${takeCount}${mark}${warn}`);
  if(status?.status==='outdated'||status?.status==='missing'||warn)meta.classList.add('is-warn');
  else if(status?.status==='done')meta.classList.add('is-done');
  else if(status?.status==='next')meta.classList.add('is-next');
  label.append(meta);
  if(isDisabled)label.append(el('span','h3ct-disabled-badge','Disabled'));
  if(isMissing)label.append(el('span','h3ct-missing-badge','Missing video'));
  else if(isImported)label.append(el('span','h3ct-imported-badge','Imported'));
  if(isLoopClosing){
   const badgeState=loopInfo?.stale?' stale':(loopInfo&&!loopInfo.ready)?' warn':'';
   const badgeText=loopInfo?.stale?'⟳ Loop':(loopInfo&&!loopInfo.ready)?'⚠ Loop':'↻ Loop';
   const badge=el('span',`h3ct-loop-badge${badgeState}`,badgeText);
   badge.title=loopInfo?.stale
    ? `Loop to start: Clip ${loopInfo.clipNumber} changed — re-render Clip ${index+1}`
    : (loopInfo&&!loopInfo.ready)
     ? `Loop to start: ${loopInfo.reason||`needs Clip ${loopInfo.clipNumber} opening frame`}`
     : `Loop to start: closes seamlessly into ${loopInfo?.sourceLabel??'Clip 1 frame 0'}`;
   label.append(badge);
  }
  this.editor.drawContinuityBadge?.(label,index,visible,this.span,0,ctx?.continuityReports);
  const pendingExtend=formatPendingExtendBadge(box,status?.status);
  if(pendingExtend){
   const trackLocked=tracks.isBoxOnLockedTrack(this.editor.state,box);
   const trackLockedMessage=trackLocked?tracks.trackLockedMessage(this.editor.state,box.track):'';
   if(!this.editor.readOnly?.length&&!trackLocked){
    const extBadge=el('button','h3ct-extend-badge',pendingExtend.label);
    extBadge.type='button';
    extBadge.dataset.extendBadge=box.id;
    extBadge.setAttribute('aria-label',pendingExtend.ariaLabel(index+1));
    extBadge.title=pendingExtend.title({readOnly:false,trackLocked:false});
    extBadge.addEventListener('pointerdown',event=>event.stopPropagation());
    extBadge.addEventListener('click',event=>{
     event.stopPropagation();
     this.editor.openExtendDialog?.(index,{direction:pendingExtend.direction,anchorEl:extBadge});
    });
    label.append(extBadge);
   }else{
    const extBadge=el('span','h3ct-extend-badge',pendingExtend.label);
    extBadge.dataset.extendBadge=box.id;
    extBadge.title=pendingExtend.title({readOnly:Boolean(this.editor.readOnly?.length),trackLocked,trackLockedMessage});
    label.append(extBadge);
   }
  }
  item.append(label);
  if(box.layers?.length||box.patches?.length)this.editor.drawStack?.(item,label,index);
  item.addEventListener('click',event=>{event.stopPropagation();const idx=Number(item.dataset.index);this.selectedTrack=this.editor.state.boxes[idx]?.track??this.selectedTrack;this.editor.selectClip(idx,event);});
  item.addEventListener('contextmenu',event=>{event.preventDefault();event.stopPropagation();const idx=Number(item.dataset.index);this._openClipContextMenu(idx,item,event);});
  item.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();event.stopPropagation();this.editor.selectClip(Number(item.dataset.index),event);}});
  if(!editable){
   item.classList.add('is-combined-preview');
   item.addEventListener('dblclick',event=>{event.preventDefault();event.stopPropagation();this.expanded=true;this.render(this.span);this.editor.placePlayhead?.(this.span);});
  }
  if(editable){
   item.addEventListener('pointerdown',event=>{
    const idx=Number(item.dataset.index);
    if(isRendered&&event.shiftKey&&(isTrimmedLeft||isTrimmedRight))return this.slipDrag(event,idx,item,item.parentNode);
    return this.drag(event,idx,item,item.parentNode,false);
   });
   if(isRendered){
    const boxId=box.id;
    const leftHandle=el('div','h3ct-handle left');leftHandle.dataset.trimEdge='left';
    leftHandle.title='Drag or use Arrow keys to trim In (Shift+Arrow slides shared seam)';
    leftHandle.addEventListener('pointerdown',event=>this.trimDrag(event,Number(item.dataset.index),item,item.parentNode,'left'));
    attachAccessibleSlider(leftHandle,{
     handleKey:`track-trim-in-${boxId}`,
     label:()=>{const i=this.editor.state.boxes.findIndex(b=>b.id===boxId);return `Clip ${(i>=0?i:index)+1} trim In`;},
     hintKind:'trim',
     isDisabled:()=>this.editor.readOnly.length>0,
     getMin:()=>0,
     getMax:()=>{const i=this.editor.state.boxes.findIndex(b=>b.id===boxId);if(i<0)return 0;const b=this.editor.state.boxes[i],t=model.renderedFrames(this.editor.state,i);return Math.max(0,(Number.isInteger(b.trim_out)?Math.min(t,b.trim_out):t)-1);},
     getValue:()=>{const b=this.editor.state.boxes.find(x=>x.id===boxId);return Number.isInteger(b?.trim_in)&&b.trim_in>0?b.trim_in:0;},
     step:1,coarseStep:10,
     formatValue:v=>`In ${formatFrameTime(v,model.FPS)}`,
     onChange:next=>this.nudgeTrim(boxId,'left',next),
     onShiftStep:delta=>this.nudgeTrimOrSlide(boxId,'left',delta),
    });
    const rightHandle=el('div','h3ct-handle right');rightHandle.dataset.trimEdge='right';
    rightHandle.title='Drag or use Arrow keys to trim Out (Shift+Arrow slides shared seam)';
    rightHandle.addEventListener('pointerdown',event=>this.trimDrag(event,Number(item.dataset.index),item,item.parentNode,'right'));
    attachAccessibleSlider(rightHandle,{
     handleKey:`track-trim-out-${boxId}`,
     label:()=>{const i=this.editor.state.boxes.findIndex(b=>b.id===boxId);return `Clip ${(i>=0?i:index)+1} trim Out`;},
     hintKind:'trim',
     isDisabled:()=>this.editor.readOnly.length>0,
     getMin:()=>{const b=this.editor.state.boxes.find(x=>x.id===boxId);return (Number.isInteger(b?.trim_in)&&b.trim_in>0?b.trim_in:0)+1;},
     getMax:()=>{const i=this.editor.state.boxes.findIndex(b=>b.id===boxId);return i>=0?model.renderedFrames(this.editor.state,i):1;},
     getValue:()=>{const i=this.editor.state.boxes.findIndex(b=>b.id===boxId);if(i<0)return 0;const b=this.editor.state.boxes[i],t=model.renderedFrames(this.editor.state,i);return Number.isInteger(b.trim_out)?Math.min(t,b.trim_out):t;},
     step:1,coarseStep:10,
     formatValue:v=>`Out ${formatFrameTime(v,model.FPS)}`,
     onChange:next=>this.nudgeTrim(boxId,'right',next),
     onShiftStep:delta=>this.nudgeTrimOrSlide(boxId,'right',delta),
    });
    item.append(leftHandle,rightHandle);
   }else{
    const boxId=box.id;
    const handle=el('div','h3ct-handle');handle.title='Drag or use Arrow keys to change the length';
    handle.addEventListener('pointerdown',event=>this.drag(event,Number(item.dataset.index),item,item.parentNode,true));
    attachAccessibleSlider(handle,{
     handleKey:`track-resize-${boxId}`,
     label:()=>{const i=this.editor.state.boxes.findIndex(b=>b.id===boxId);return `Clip ${(i>=0?i:index)+1} duration`;},
     hintKind:'resize',
     isDisabled:()=>this.editor.readOnly.length>0,
     getMin:()=>{const i=this.editor.state.boxes.findIndex(b=>b.id===boxId);if(i<0)return 1;const b=this.editor.state.boxes[i];return b.exact?1:model.limits(model.isFresh(this.editor.state,i),this.editor.host.context(),model.maxFrames(this.editor.state)).min;},
     getMax:()=>{const i=this.editor.state.boxes.findIndex(b=>b.id===boxId);if(i<0)return model.MAX_FRAMES;return model.limits(model.isFresh(this.editor.state,i),this.editor.host.context(),model.maxFrames(this.editor.state)).max;},
     getValue:()=>{const i=this.editor.state.boxes.findIndex(b=>b.id===boxId);return i>=0?model.visibleFrames(this.editor.state,i):0;},
     getStep:()=>this.editor.state.boxes.find(b=>b.id===boxId)?.exact?1:model.GRID,
     getCoarseStep:()=>this.editor.state.boxes.find(b=>b.id===boxId)?.exact?model.FPS:model.GRID*2,
     formatValue:v=>formatFrameTime(v,model.FPS),
     onChange:next=>this.nudgeResize(boxId,next),
    });
    item.append(handle);
   }
  }
  body.append(item);
 }
 nudgeTrim(boxId,edge,nextVal) {
  const idx=this.editor.state.boxes.findIndex(b=>b.id===boxId);
  if(idx<0)return;
  this.mutate(state=>{model.trimClip(state,idx,edge==='left'?{trim_in:nextVal}:{trim_out:nextVal});return boxId;});
 }
 nudgeSlide(leftBoxId,rightBoxId,delta) {
  if(!delta)return;
  const l=this.editor.state.boxes.findIndex(b=>b.id===leftBoxId),r=this.editor.state.boxes.findIndex(b=>b.id===rightBoxId);
  if(l<0||r<0)return;
  this.mutate(state=>{model.slideSeam(state,l,r,delta);return leftBoxId;});
 }
 nudgeTrimOrSlide(boxId,edge,delta) {
  const idx=this.editor.state.boxes.findIndex(b=>b.id===boxId);
  if(idx<0)return;
  const neighbor=edge==='right'?tracks.followingIndex(this.editor.state,idx):tracks.previousIndex(this.editor.state,idx,true);
  if(neighbor!=null&&this.editor.isClipRendered?.(neighbor)){
   const l=edge==='right'?idx:neighbor,r=edge==='right'?neighbor:idx;
   const lb=this.editor.state.boxes[l],rb=this.editor.state.boxes[r];
   if(lb&&rb&&lb.start+tracks.visibleLength(lb)===rb.start){this.nudgeSlide(lb.id,rb.id,delta);return;}
  }
  const b=this.editor.state.boxes[idx],t=model.renderedFrames(this.editor.state,idx);
  const cur=edge==='left'?(Number.isInteger(b.trim_in)&&b.trim_in>0?b.trim_in:0):(Number.isInteger(b.trim_out)?Math.min(t,b.trim_out):t);
  this.nudgeTrim(boxId,edge,cur+delta*10);
 }
 nudgeResize(boxId,targetFrames) {
  const idx=this.editor.state.boxes.findIndex(b=>b.id===boxId);
  if(idx<0)return;
  const box=this.editor.state.boxes[idx],fresh=model.isFresh(this.editor.state,idx),context=this.editor.host.context();
  const next=box.exact?model.fitExact(targetFrames,fresh,context,model.maxFrames(this.editor.state)):model.snapFrames(targetFrames,fresh,context,model.maxFrames(this.editor.state));
  if(next===box.frames)return;
  this.mutate(state=>{const b=state.boxes.find(x=>x.id===boxId);if(!b)return;b.frames=next;placeClip(state,b.id,b.track,b.start);return boxId;});
 }
 trimDrag(event,index,item,body,edge) {
  if(event.button!==0||this.editor.readOnly.length||this.editor.promptDraftsReady?.()===false)return;
  const targetBox=this.editor.state.boxes[index];
  if(targetBox&&tracks.isBoxOnLockedTrack(this.editor.state,targetBox))return this.notifyLocked(targetBox.track);
  if(event.shiftKey){
   const neighbor=edge==='right'?tracks.followingIndex(this.editor.state,index):tracks.previousIndex(this.editor.state,index,true);
   if(neighbor!=null&&this.editor.isClipRendered?.(neighbor)){
    const leftIdx=edge==='right'?index:neighbor,rightIdx=edge==='right'?neighbor:index;
    const leftBox=this.editor.state.boxes[leftIdx],rightBox=this.editor.state.boxes[rightIdx];
    if(leftBox&&rightBox&&leftBox.start+tracks.visibleLength(leftBox)===rightBox.start){
     return this.slideDrag(event,leftIdx,rightIdx,item,body);
    }
   }
  }
  event.preventDefault();event.stopPropagation();
  const box=this.editor.state.boxes[index];if(!box)return;
  const rendered=model.renderedFrames(this.editor.state,index);
  const initIn=Number.isInteger(box.trim_in)&&box.trim_in>0?box.trim_in:0;
  const initOut=Number.isInteger(box.trim_out)?Math.min(rendered,box.trim_out):rendered;
  const initVis=model.visibleFrames(this.editor.state,index);
  const initStart=box.start,initEnd=initStart+initVis;
  const spd=box.freeze?1:model.clipSpeed(box);
  const rev=box.freeze?false:model.clipReverse(box);
  const rect=body.getBoundingClientRect();
  const adapter=createPercentTrackAdapter({span:this.span,widthPx:rect.width});
  const origLeft=item.style.left,origWidth=item.style.width;
  const guide=el('div','h3ct-snap-guide');guide.hidden=true;body.append(guide);
  let pendingTrim=null,mutatedStyle=false;
  const restore=()=>{item.style.left=origLeft;item.style.width=origWidth;};
  bindPointerDrag({
   target:item,
   event,
   onMove:(e,{dx})=>{
    let delta=adapter.deltaPxToFrames(dx);
    const tol=adapter.toleranceFrames(7);
    const snapped=snapPlacement(this.editor.state,{
     id:box.id,track:box.track,
     start:edge==='left'?initStart+delta:initStart,
     end:edge==='right'?initEnd+delta:initEnd,
     tolerance:tol,bypass:isSnapBypass(e),playhead:this.editor.playheadFrame,audioLanes:this.editor.audioLanes,
     edge:edge==='left'?'start':'end',
    });
    if(snapped.guide!==null)delta=edge==='left'?(snapped.start-initStart):(snapped.end-initEnd);
    const srcDelta=spd===1?delta:Math.round(delta*spd);
    const trimArgs=rev
     ?(edge==='left'?{trim_out:initOut-srcDelta}:{trim_in:initIn-srcDelta})
     :(edge==='left'?{trim_in:initIn+srcDelta}:{trim_out:initOut+srcDelta});
    const trial=structuredClone(this.editor.state);
    const res=model.trimClip(trial,index,trimArgs);
    pendingTrim=rev
     ?(edge==='left'?{trim_out:res.trim_out}:{trim_in:res.trim_in})
     :(edge==='left'?{trim_in:res.trim_in}:{trim_out:res.trim_out});
    const tBox=trial.boxes[index];
    adapter.applyGeometry(item,{start:tBox.start,frames:res.visible});
    mutatedStyle=true;
    const guideFrame=snapped.guide!==null?(edge==='left'?tBox.start:tBox.start+res.visible):null;
    adapter.placeGuide(guide,guideFrame);
   },
   onEnd:()=>{
    guide.remove();
    const changed=pendingTrim&&((pendingTrim.trim_in!==undefined&&pendingTrim.trim_in!==initIn)||(pendingTrim.trim_out!==undefined&&pendingTrim.trim_out!==initOut));
    let committed=false;
    if(changed)committed=this.mutate(state=>{model.trimClip(state,index,pendingTrim);return box.id;});
    if(mutatedStyle&&!committed){restore();this.render(this.span);}
   },
   onCancel:()=>{
    guide.remove();
    if(mutatedStyle)restore();
   },
  });
 }
 slipDrag(event,index,item,body) {
  if(event.button!==0||this.editor.readOnly.length||this.editor.promptDraftsReady?.()===false)return;
  const box=this.editor.state.boxes[index];if(!box)return;
  if(tracks.isBoxOnLockedTrack(this.editor.state,box))return this.notifyLocked(box.track);
  event.stopPropagation();
  const rect=body.getBoundingClientRect();
  const adapter=createPercentTrackAdapter({span:this.span,widthPx:rect.width});
  const rendered=model.renderedFrames(this.editor.state,index);
  const initIn=Number.isInteger(box.trim_in)&&box.trim_in>0?box.trim_in:0;
  const initOut=Number.isInteger(box.trim_out)?Math.min(rendered,box.trim_out):rendered;
  let badge=null;
  let pendingDelta=0;
  const cleanupUi=()=>{item.classList.remove('is-slipping');badge?.remove();badge=null;};
  bindPointerDrag({
   target:item,
   event,
   dragThresholdPx:4,
   onStart:(e)=>{
    e?.preventDefault?.();
    badge=el('span','h3ct-slip-preview',`Slip 0f (f${initIn}–f${initOut})`);
    badge.setAttribute('role','status');
    item.classList.add('is-slipping');
    item.append(badge);
   },
   onMove:(_e,{dx})=>{
    const rawDelta=adapter.deltaPxToFrames(dx);
    const trial=structuredClone(this.editor.state);
    const res=model.slipClip(trial,index,rawDelta);
    pendingDelta=res.trim_in-initIn;
    const sign=pendingDelta>0?'+':'';
    if(badge){
     badge.textContent=`Slip ${sign}${pendingDelta}f (f${res.trim_in}–f${res.trim_out})`;
     badge.dataset.slipDelta=String(pendingDelta);
    }
   },
   onEnd:(_e,{dragged})=>{
    if(!dragged)return;
    cleanupUi();
    if(pendingDelta)this.mutate(state=>{model.slipClip(state,index,pendingDelta);return box.id;},{reconcileMarkers:false});
   },
   onCancel:()=>{
    cleanupUi();
   },
  });
 }
 slideDrag(event,leftIndex,rightIndex,targetEl,body) {
  if(event.button!==0||this.editor.readOnly.length||this.editor.promptDraftsReady?.()===false)return;
  const left=this.editor.state.boxes[leftIndex],right=this.editor.state.boxes[rightIndex];
  if(!left||!right)return;
  if(tracks.isBoxOnLockedTrack(this.editor.state,left))return this.notifyLocked(left.track);
  if(tracks.isBoxOnLockedTrack(this.editor.state,right))return this.notifyLocked(right.track);
  event.preventDefault();event.stopPropagation();
  const rect=body.getBoundingClientRect();
  const adapter=createPercentTrackAdapter({span:this.span,widthPx:rect.width});
  const bodyChildren=[...(body.children??[])];
  const leftEl=bodyChildren.find(n=>n.dataset?.boxId===left.id)??null;
  const rightEl=bodyChildren.find(n=>n.dataset?.boxId===right.id)??null;
  const seamEl=targetEl.classList?.contains?.('h3ct-seam-handle')
   ? targetEl
   : bodyChildren.find(n=>n.dataset?.seamLeft===String(leftIndex)&&n.dataset?.seamRight===String(rightIndex))??null;
  const origLeftW=leftEl?.style.width,origRightL=rightEl?.style.left,origRightW=rightEl?.style.width,origSeamL=seamEl?.style.left;
  const guide=el('div','h3ct-snap-guide');guide.hidden=true;body.append(guide);
  const initSeamFrame=right.start;
  let playheadCleared=!Number.isFinite(this.editor.playheadFrame)||Math.round(this.editor.playheadFrame)!==Math.round(initSeamFrame);
  let pendingDelta=0,mutatedStyle=false;
  const restore=()=>{
   if(leftEl)leftEl.style.width=origLeftW;
   if(rightEl){rightEl.style.left=origRightL;rightEl.style.width=origRightW;}
   if(seamEl)seamEl.style.left=origSeamL;
  };
  bindPointerDrag({
   target:targetEl,
   event,
   onMove:(e,{dx})=>{
    let delta=adapter.deltaPxToFrames(dx);
    const tol=adapter.toleranceFrames(7);
    if(!playheadCleared&&Math.abs(delta)>tol)playheadCleared=true;
    const snapped=resolveSnapFrame(this.editor.state,initSeamFrame+delta,{
     excludeIds:[left.id,right.id],
     tolerance:tol,
     bypass:isSnapBypass(e),
     playhead:this.editor.playheadFrame,
     audioLanes:this.editor.audioLanes,
     includePlayhead:playheadCleared,
    });
    if(snapped.guide!==null)delta=snapped.frame-initSeamFrame;
    const trial=structuredClone(this.editor.state);
    try{
     const res=model.slideSeam(trial,leftIndex,rightIndex,delta);
     pendingDelta=res.delta;
     const tLeft=trial.boxes[leftIndex],tRight=trial.boxes[rightIndex];
     if(leftEl)adapter.applyGeometry(leftEl,{frames:tracks.visibleLength(tLeft)});
     if(rightEl)adapter.applyGeometry(rightEl,{start:tRight.start,frames:tracks.visibleLength(tRight)});
     if(seamEl)seamEl.style.left=adapter.frameToPos(tRight.start);
     mutatedStyle=true;
     adapter.placeGuide(guide,snapped.guide!==null?tRight.start:null);
    }catch{
     adapter.placeGuide(guide,null);
    }
   },
   onEnd:()=>{
    guide.remove();
    let committed=false;
    if(pendingDelta)committed=this.mutate(state=>{model.slideSeam(state,leftIndex,rightIndex,pendingDelta);return left.id;});
    if(mutatedStyle&&!committed){restore();this.render(this.span);}
   },
   onCancel:()=>{
    guide.remove();
    if(mutatedStyle)restore();
   },
  });
 }
 drag(event,index,item,body,resize=false) {
  if(event.button!==0||this.editor.readOnly.length||this.editor.promptDraftsReady?.()===false)return;
  const boxCheck=this.editor.state.boxes[index];
  if(boxCheck&&tracks.isBoxOnLockedTrack(this.editor.state,boxCheck)){this.notifyLocked(boxCheck.track);return;}
  event.stopPropagation();
  if(resize)event.preventDefault();
  const box=this.editor.state.boxes[index],initial={...box},initVisible=tracks.visibleLength(initial),rect=body.getBoundingClientRect();
  const adapter=createPercentTrackAdapter({span:this.span,widthPx:rect.width});
  const groupMove=!resize&&(this.editor.selectedIds?.size??0)>1&&this.editor.selectedIds.has(box.id);
  const groupIds=groupMove?[...this.editor.selectedIds]:null;
  const groupMinStart=groupMove?Math.min(...this.editor.state.boxes.filter(b=>this.editor.selectedIds.has(b.id)).map(b=>b.start)):initial.start;
  const groupEls=groupMove
   ? [...(this.rows.querySelectorAll?.('.h3ct-track-clip')??[])]
      .filter(el=>this.editor.selectedIds.has(el.dataset?.boxId)&&el.closest?.('.h3ct-track-row')?.dataset?.track!=='combined')
      .map(el=>({el,start:this.editor.state.boxes.find(b=>b.id===el.dataset.boxId)?.start??0,origLeft:el.style.left}))
   : null;
  const origLeft=item.style.left,origWidth=item.style.width;
  let guide=null,target=null,groupDelta=0,mutatedStyle=false;
  const restore=()=>{
   if(groupEls?.length){for(const entry of groupEls)entry.el.style.left=entry.origLeft;}
   item.style.left=origLeft;item.style.width=origWidth;
  };
  bindPointerDrag({
   target:item,
   event,
   dragThresholdPx:resize?0:4,
   onStart:(e)=>{
    e?.preventDefault?.();
    guide=el('div','h3ct-snap-guide');guide.hidden=true;body.append(guide);
   },
   onMove:(e,{dx})=>{
    const delta=adapter.deltaPxToFrames(dx);
    const tolerance=adapter.toleranceFrames(7);
    const bypass=isSnapBypass(e);
    if(groupMove){
     const rawDelta=Math.max(-groupMinStart,delta);
     const snapped=snapPlacement(this.editor.state,{id:box.id,track:box.track,start:initial.start+rawDelta,end:initial.start+initVisible+rawDelta,tolerance,bypass,playhead:this.editor.playheadFrame,audioLanes:this.editor.audioLanes,edge:'move',excludeIds:groupIds});
     groupDelta=Math.max(-groupMinStart,snapped.start-initial.start);
     if(groupEls?.length){for(const entry of groupEls)entry.el.style.left=adapter.frameToPos(entry.start+groupDelta);}
     else item.style.left=adapter.frameToPos(initial.start+groupDelta);
     mutatedStyle=true;
     adapter.placeGuide(guide,snapped.guide);
     return;
    }
    const grid=resize?{exact:Boolean(box.exact),fresh:model.isFresh(this.editor.state,index),context:this.editor.host.context(),maxFrames:model.maxFrames(this.editor.state)}:null;
    target=snapPlacement(this.editor.state,{id:box.id,track:box.track,start:resize?initial.start:initial.start+delta,end:initial.start+initVisible+delta,tolerance,bypass,playhead:this.editor.playheadFrame,audioLanes:this.editor.audioLanes,edge:resize?'end':'move',grid});
    const over=document.elementFromPoint?.(e.clientX,e.clientY)?.closest?.('.h3ct-track-row')?.dataset?.track;
    target.track=!resize&&this.editor.state.tracks.some(t=>t.id===over&&t.type==='video')?over:box.track;
    adapter.applyGeometry(item,{start:target.start,frames:target.end-target.start});
    mutatedStyle=true;
    adapter.placeGuide(guide,target.guide);
   },
   onEnd:(_e,{dragged})=>{
    if(!dragged)return;
    guide?.remove();
    let committed=false;
    if(groupMove){if(groupDelta)committed=this.moveGroup(groupDelta,groupIds);}
    else if(target){
     const changed=target.start!==initial.start||target.track!==initial.track||(resize&&target.end-target.start!==initial.frames);
     if(changed)committed=this.mutate(state=>{const b=state.boxes.find(b=>b.id===initial.id);if(resize)b.frames=target.end-target.start;placeClip(state,b.id,target.track,target.start);});
    }
    if(mutatedStyle&&!committed){restore();this.render(this.span);}
   },
   onCancel:()=>{
    guide?.remove();
    if(mutatedStyle)restore();
   },
  });
 }
 _closeClipContextMenu(){
  if(this._clipCtxCleanup){this._clipCtxCleanup();this._clipCtxCleanup=null;}
  if(this._clipCtxMenu){this._clipCtxMenu.remove();this._clipCtxMenu=null;}
 }
 _openClipContextMenu(index,anchor,event){
  this._closeClipContextMenu();
  const state=this.editor.state;
  const box=state?.boxes?.[index];
  if(!box)return;
  if(!this.editor.selectedIds?.has(box.id)){
   this.selectedTrack=box.track??this.selectedTrack;
   this.editor.selectClip(index,{});
  }
  const targetIndices=(this.editor.selectedIds?.size>1&&this.editor.selectedIds.has(box.id))
   ? state.boxes.map((_,i)=>i).filter(i=>this.editor.selectedIds.has(state.boxes[i].id))
   : [index];
  const readOnly=Boolean(this.editor.readOnly?.length);
  const colors=[...new Set(targetIndices.map(i=>model.clipColor(state.boxes[i])))];
  const activeColor=colors.length===1?colors[0]:'';
  const anyColor=targetIndices.some(i=>Boolean(model.clipColor(state.boxes[i])));

  const menu=el('div','h3ct-clip-ctx-menu');
  menu.setAttribute('role','menu');
  menu.setAttribute('aria-label','Clip color label');
  menu.dataset.clipCtxMenu='1';
  menu.dataset.clipIndex=String(index);
  const rect=anchor?.getBoundingClientRect?.();
  const x=Number.isFinite(event?.clientX)&&event.clientX>0?event.clientX:Math.round(rect?.left??24);
  const y=Number.isFinite(event?.clientY)&&event.clientY>0?event.clientY:Math.round((rect?.bottom??24)+4);
  menu.style.left=`${x}px`;menu.style.top=`${y}px`;

  menu.append(el('div','h3ct-clip-ctx-title','Color label'));
  const row=el('div','h3ct-clip-ctx-colors');
  row.setAttribute('role','group');
  row.setAttribute('aria-label','Clip color label');
  for(const preset of model.MARKER_COLORS){
   const swatch=el('button','h3ct-clip-ctx-swatch');
   swatch.type='button';
   swatch.dataset.clipColor=preset.color;
   swatch.title=preset.name;
   swatch.setAttribute('aria-label',preset.name);
   swatch.setAttribute('aria-pressed',String(Boolean(activeColor)&&activeColor===preset.color));
   swatch.disabled=readOnly;
   if(typeof swatch.style?.setProperty==='function')swatch.style.setProperty('--swatch-color',preset.color);
   else swatch.style['--swatch-color']=preset.color;
   swatch.addEventListener('click',e=>{
    e.stopPropagation();
    if(readOnly)return;
    this.editor.setClipsColor?.(targetIndices,preset.color);
    this._closeClipContextMenu();
   });
   row.append(swatch);
  }
  const clearBtn=el('button','h3ct-clip-ctx-clear','Clear');
  clearBtn.type='button';
  clearBtn.dataset.action='clear-clip-color';
  clearBtn.setAttribute('aria-label','Clear clip color');
  clearBtn.disabled=readOnly||!anyColor;
  clearBtn.addEventListener('click',e=>{
   e.stopPropagation();
   if(readOnly)return;
   this.editor.setClipsColor?.(targetIndices,'');
   this._closeClipContextMenu();
  });
  row.append(clearBtn);
  menu.append(row);

  const isRendered=Boolean(this.editor.isClipRendered?.(index));
  const ctxFrames=this.editor.host?.context?.()??39;
  const ctxBox=state?.boxes?.[index];
  const trackLocked=tracks.isBoxOnLockedTrack(state,ctxBox);
  const trackLockedMessage=trackLocked?tracks.trackLockedMessage(state,ctxBox?.track):'';
  const headElig=canGenerativeExtend(state,index,'head',{contextFrames:ctxFrames});
  const tailElig=canGenerativeExtend(state,index,'tail',{contextFrames:ctxFrames});
  menu.append(el('div','h3ct-clip-ctx-sep'));
  const addMenuItem=(labelText,action,dir,elig)=>{
   const btn=el('button','h3ct-clip-ctx-item',labelText);
   btn.type='button';
   btn.setAttribute('role','menuitem');
   btn.dataset.action=action;
   btn.disabled=readOnly||trackLocked||!isRendered||!elig.allowed;
   btn.title=formatExtendButtonTooltip(dir,elig,{readOnly,trackLocked,trackLockedMessage,isRendered});
   btn.addEventListener('click',e=>{
    e.stopPropagation();
    if(btn.disabled)return;
    this._closeClipContextMenu();
    this.editor.openExtendDialog?.(index,{direction:dir,anchorEl:anchor});
   });
   menu.append(btn);
  };
  addMenuItem('Extend Head…','extend-head','head',headElig);
  addMenuItem('Extend Tail…','extend-tail','tail',tailElig);

  const host=this.editor.root??document.body;
  host.append(menu);
  this._clipCtxMenu=menu;
  const onDocClick=e=>{if(!menu.contains?.(e.target))this._closeClipContextMenu();};
  const onKey=e=>{if(e.key==='Escape'){e.preventDefault?.();e.stopPropagation?.();this._closeClipContextMenu();anchor?.focus?.();}};
  document.addEventListener('pointerdown',onDocClick,true);
  document.addEventListener('keydown',onKey,true);
  this._clipCtxCleanup=()=>{
   document.removeEventListener('pointerdown',onDocClick,true);
   document.removeEventListener('keydown',onKey,true);
  };
 }
}
