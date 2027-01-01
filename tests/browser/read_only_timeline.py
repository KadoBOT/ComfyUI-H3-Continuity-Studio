"""A Timeline from a newer Studio stays byte for byte through the real host, story writer, undo and editor UI."""
from pathlib import Path
from urllib.parse import urlparse, unquote
from playwright.sync_api import sync_playwright
import json
import os

ROOT=Path.cwd().resolve()
(ROOT/'.tmp').mkdir(exist_ok=True)

FIXTURE=r'''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{margin:0;background:#15171b;color:#ddd;font:14px Arial}*{box-sizing:border-box}</style></head><body><script>window.confirmCalls=0;window.uploadFetchCalls=0;window.fixtureApp={registerExtension(){},ui:{settings:{getSettingValue:()=>false}},extensionManager:{dialog:{confirm:async()=>{window.confirmCalls+=1;return true;}}}};</script><script type="module">
import {TimelineEditor} from '/web/h3c_timeline_editor.mjs';
import {Studio} from '/web/h3c_studio.mjs';
import {TimelineHistory} from '/web/h3c_history.mjs';
import {parseJSON,stringifyJSON} from '/web/h3c_project.mjs';
import * as model from '/web/h3c_timeline_model.mjs';
import {TimelineHost} from '/web/h3c_timeline.js';
const file=name=>({filename:`${name}.png`,subfolder:'h3_previews',type:'output'});
const NEWER=JSON.stringify({version:1,prompt:'',requires:['video-layers-99'],future:{kept:true},
 story:{title:'Future Story',premise:'A premise from a newer Studio.'},
 audio_clips:[{
  slot:'audio4',file:{filename:'score.wav',subfolder:'h3_audio',type:'input'},title:'score.wav',
  start:0,source_start:0,duration:4,source_duration:6,peaks:[0.2,0.6,0.9,0.4],layer:'music',
  description:'Ambient score',volume_keyframes:[{t_sec:0,gain_db:0},{t_sec:2,gain_db:-3}],
  box_windows:{a:{source_start:0,duration:2}},
 }],
 timed_text:{
  version:1,enabled:true,sync_audio:false,audio_slot:'audio4',start:0,source_start:0,duration:4,
  direction:'Bottom center captions',source_name:'captions.srt',source_sha256:'a'.repeat(64),
  cues:[{id:'c1',start:0,end:1.5,text:'Hello world'},{id:'c2',start:2,end:3.5,text:'Second line'}],
 },
 boxes:[
 {id:'a',frames:71,exact:true,prompt:'A walk.',seed:1,cut:false,flf_refmods:true,
  previews:[{shot:1000,frame:0,guide:file('start')},{shot:1001,frame:70,guide:file('end')}]},
 {id:'b',frames:71,prompt:'Two angles.',seed:1,seed_mode:'randomize',cut:true,
  layers:[{id:'l1',prompt:'The other angle.'}],switch:{at:0.5,fade:6}}]});
const NEWER_TRACKS=JSON.stringify({
 ...JSON.parse(NEWER),
 tracks:[
  {id:'v1',type:'video',name:'Video 1'},
  {id:'a1',type:'audio',name:'Audio 1'},
  {id:'a2',type:'audio',name:'Audio 2'},
  {id:'t1',type:'text',name:'Text 1'},
 ],
 boxes:JSON.parse(NEWER).boxes.map((b,i)=>({...b,track:'v1',start:i*71})),
 audio_clips:JSON.parse(NEWER).audio_clips.map(c=>({...c,track:'a1'})),
});
const EDITABLE=JSON.stringify({...JSON.parse(NEWER),requires:['dialogue-cues-1']});
const NOTE='This Timeline needs a newer H3 Continuity (video-layers-99). It is open read-only so nothing in it is lost; update the node pack to edit or render it.';
window.NOTE=NOTE;window.NEWER=NEWER;window.NEWER_TRACKS=NEWER_TRACKS;
const methods=['configureProject','relayout','showProgress','schedule','changed'];
async function withHosts(run){
 const originals=Object.fromEntries(methods.map(name=>[name,TimelineHost.prototype[name]]));
 for(const name of methods)TimelineHost.prototype[name]=()=>{};
 const made=[];
 try{
  const graph={id:'read-only',_nodes:[]};fixtureApp.graph=fixtureApp.rootGraph=graph;
  const host=text=>{
   const node={id:made.length+1,type:'H3C_Timeline',graph,properties:{},inputs:[],size:[500,400],setDirtyCanvas(){},
    widgets:[{name:'name',value:'read-only'},{name:'timeline',value:text},{name:'context_frames',value:39}],
    addDOMWidget:(name,type,element,options)=>({name,type,options}),addWidget(type,name,value,callback,options){const widget={type,name,value,callback,options};this.widgets.push(widget);return widget;}};
   graph._nodes.push(node);const real=new TimelineHost(node);made.push(real);return real;
  };
  return await run(host);
 }finally{for(const real of made)real.node.onRemoved?.();for(const name of methods)TimelineHost.prototype[name]=originals[name];}
}
const failed=[];
const check=(name,ok)=>{if(!ok)failed.push(name);};
const refuses=async(name,action)=>{try{await action();failed.push(`${name}: no error`);}catch(error){if(error.message!==NOTE)failed.push(`${name}: ${error.message}`);}};
window.hostPaths=()=>withHosts(async host=>{
 const real=host(NEWER),widget=real.widget,editor=real.editor;
 check('construction and load keep the text',widget.value===NEWER);
 check('the editor is read-only',JSON.stringify(editor.readOnly)==='["video-layers-99"]');
 check('the new form refuses read-only edits',editor.applyPrompt(editor.video().prompt,'BAD',{structural:true})===false&&widget.value===NEWER);
 check('Cast assignment refuses a read-only Timeline',await editor.cast.addToClip(editor.box().id,'e1')===false&&widget.value===NEWER);
 window.confirmCalls=0;window.uploadFetchCalls=0;
 await refuses('host uploadAudio',()=>real.uploadAudio(new File(['a'],'clip.wav',{type:'audio/wav'})));
 await refuses('host uploadWhisper',()=>real.uploadWhisper(new File(['1\n00:00:00,000 --> 00:00:01,000\nHi\n'],'sub.srt',{type:'text/plain'}),'a'.repeat(64)));
 await refuses('host uploadProjectAsset',()=>real.uploadProjectAsset(new File(['a'],'clip.wav',{type:'audio/wav'}),'audio'));
 check('host confirmAudioUnlock returns false without dialog',(await real.confirmAudioUnlock())===false&&window.confirmCalls===0);
 check('host upload guards made zero network requests',window.uploadFetchCalls===0);
 editor.state.boxes[1].prompt='Changed.';editor.commit();
 check('an edit is not written',widget.value===NEWER);
 check('an edit is undone',editor.state.boxes[1].prompt==='Two angles.');
 editor.host.write(model.serialize(model.parseState(NEWER)));
 check('a direct editor-host write is refused',widget.value===NEWER);
 check('writeTimeline answers false',real.writeTimeline('{"version":1,"boxes":[]}')===false&&widget.value===NEWER);
 await refuses('still state',()=>real.writeStillState(model.parseState(NEWER)));
 await refuses('host replaceTimeline',()=>real.replaceTimeline('{"version":1,"boxes":[]}'));
 real.node.widgets.find(item=>item.name==='context_frames').value=24;editor.contextChanged();
 check('a context change is not written',widget.value===NEWER);
 check('the undo snapshot is exact',stringifyJSON(real.historyState().timeline)===NEWER);
 check('the text is unchanged at the end',widget.value===NEWER);
 // Undo and redo between whole Timelines: an editable one, edited, then one from a newer Studio loaded over it.
 const other=host(EDITABLE),text=()=>other.widget.value;
 other.editor.state.boxes[1].prompt='Edited.';other.editor.commit();
 const edited=text();
 other.widget.value=NEWER;other.editor.load();
 check('the newer Timeline is loaded as is',text()===NEWER);
 other.history.undo();
 check('undo goes back to the edited Timeline',text()===edited);
 other.history.redo();
 check('redo brings the newer Timeline back byte for byte',text()===NEWER);
 other.history.undo();
 check('undo leaves a newer Timeline for an earlier one',text()===edited);
 return failed.splice(0);
});
window.showEditor=()=>{
 let stored=NEWER;
 window.editorUploadCalls={audio:0,whisper:0,unlock:0};
 const host={read:()=>stored,write:text=>{stored=text;},context:()=>39,settings:()=>({width:512,height:512,context_frames:39}),
  connected:()=>({images:[],audios:[{name:'audio1',title:'Mic',mediaFile:{filename:'mic.wav',subfolder:'',type:'input'}}],videos:[],video_audios:[]}),
  viewUrl:file=>`/view?filename=${encodeURIComponent(file.filename)}`,watch:()=>({running:false}),runningBox:()=>null,
  uploadAudio:async()=>{window.editorUploadCalls.audio+=1;return {file:{filename:'bad.wav',subfolder:'h3_audio',type:'input'},title:'bad.wav',duration:2,peaks:[0.5]};},
  uploadWhisper:async()=>{window.editorUploadCalls.whisper+=1;},
  confirmAudioUnlock:async()=>{window.editorUploadCalls.unlock+=1;return true;},
  title:()=>'Read-only Timeline',titleOf:id=>id,changed(){},story:()=>null,node:{id:1,widgets:[],inputs:[]},hasVideo:()=>true};
 const editor=new TimelineEditor(host);host.editor=editor;document.body.append(editor.root);
 host.history=new TimelineHistory({read:()=>({timeline:parseJSON(stored),settings:{}}),identity:()=>'read-only',
  apply:value=>{stored=stringifyJSON(value.timeline);editor.load();},notify:()=>{},group:()=>null,flush:()=>{}});
 window.editor=editor;window.stored=()=>stored;
 window.openStudio=()=>{const studio=new Studio();studio.open(host);window.studio=studio;return true;};
 window.checkTracksReadOnly=()=>{
  let trackStored=NEWER_TRACKS;
  const trackHost={...host,read:()=>trackStored,write:t=>{trackStored=t;}};
  const trackEditor=new TimelineEditor(trackHost);
  const textBtn=trackEditor.trackEditor.rows.querySelector('button[aria-label="Import timed text into Text 1"]');
  const audioBtn=trackEditor.trackEditor.rows.querySelector('button[aria-label="Add audio to Audio 2"]');
  return Boolean(textBtn?.matches(':disabled')&&audioBtn?.matches(':disabled'));
 };
 return true;
};
window.ready=true;
</script></body></html>'''

with sync_playwright() as p:
    executable=os.environ.get('PLAYWRIGHT_CHROMIUM_EXECUTABLE')
    chrome=Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
    if not executable and chrome.is_file(): executable=str(chrome)
    browser=p.chromium.launch(**({'executable_path':executable} if executable else {}),headless=True,args=['--disable-gpu'])
    page=browser.new_page(viewport={'width':1440,'height':1000},device_scale_factor=1)
    errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
    def route(request):
        path=unquote(urlparse(request.request.url).path)
        if path=='/fixture':return request.fulfill(body=FIXTURE,content_type='text/html')
        if path=='/scripts/app.js':return request.fulfill(body='export const app=window.fixtureApp;',content_type='text/javascript')
        if path=='/scripts/api.js':return request.fulfill(body='export const api={apiURL:path=>path,addEventListener(){},removeEventListener(){},fetchApi:async(url,opts)=>{if(url.includes("/upload/")||url.includes("/assets"))window.uploadFetchCalls=(window.uploadFetchCalls||0)+1;return {status:200,ok:true,text:async()=>"{}",json:async()=>({revision:0,value:null})};}};',content_type='text/javascript')
        target=(ROOT/path.lstrip('/')).resolve()
        if ROOT in target.parents and target.is_file():return request.fulfill(body=target.read_text(encoding='utf-8'),content_type='text/javascript')
        return request.abort()
    page.route('**/*',route);page.goto('https://h3c.test/fixture');page.wait_for_function('window.ready===true')
    host_failures=page.evaluate('hostPaths()')
    page.evaluate('showEditor()')
    # Verify compact view audio/text fieldsets, read-only inspection, and blocked drops before Studio reparenting.
    compact_audio_text=page.evaluate('''()=>{
     const al=editor.audioLanes;
     al.settings.open=true;
     al.textSettings.open=true;
     const headerLocked=al.addButton.matches(':disabled')&&al.connectedSelect.matches(':disabled')&&al.textButton.matches(':disabled')&&!al.textSelect.matches(':disabled');
     const audioLocked=['button','input','select','textarea'].every(tag=>{
      for(const el of al.settings.querySelectorAll(tag)){
       if(el===al.beatButton||el===al.snapInput||el.getAttribute('aria-label')==='Selected audio clip')continue;
       if(!el.matches(':disabled'))return false;
      }
      return true;
     });
     const choose=al.settings.querySelector('select[aria-label="Selected audio clip"]');
     const player=al.settings.querySelector('audio');
     const audioInspect=Boolean(choose&&!choose.matches(':disabled')&&player&&player.controls&&!al.beatButton.matches(':disabled')&&!al.snapInput.matches(':disabled'));
     const tp=al.transcriptPanel;
     tp.selectWordRange(0,0);
     const paperEditButtons=[tp.aiEditBtn,tp.muteBtn,tp.duckBtn,tp.splitBtn];
     const paperEditLocked=paperEditButtons.every(b=>b&&b.matches(':disabled'));
     const textLocked=['button','input','select','textarea'].every(tag=>{
      for(const el of al.textSettings.querySelectorAll(tag)){
       if(tp.root.contains(el)&&!tp.actionsFieldset.contains(el))continue;
       if(!el.matches(':disabled'))return false;
      }
      return true;
     });
     const search=tp.root.querySelector('input.h3ctp-search');
     const wordBtn=tp.root.querySelector('button.h3ctp-word');
     const clipJumpBtn=tp.root.querySelector('button.h3ctp-clip-jump');
     const textSearch=Boolean(search&&!search.matches(':disabled')&&!tp.exportSrtBtn.matches(':disabled')&&!tp.exportVttBtn.matches(':disabled')&&wordBtn&&!wordBtn.matches(':disabled')&&clipJumpBtn&&!clipJumpBtn.matches(':disabled'));
     // Drop audio and subtitle files onto AudioLanes.root when read-only.
     const dtAudio=new DataTransfer();dtAudio.items.add(new File(['abc'],'drop.wav',{type:'audio/wav'}));
     al.root.dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:dtAudio}));
     const dtSrt=new DataTransfer();dtSrt.items.add(new File(['1\\n00:00:00,000 --> 00:00:01,000\\nHi\\n'],'drop.srt',{type:'text/plain'}));
     al.textLane.dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:dtSrt}));
     const dropsBlocked=window.editorUploadCalls.audio===0&&window.editorUploadCalls.whisper===0&&stored()===NEWER;
     return {headerLocked,audioLocked,audioInspect,paperEditLocked,textLocked,textSearch,dropsBlocked};
    }''')
    tracks_empty_locked=page.evaluate('checkTracksReadOnly()')
    page.evaluate('openStudio()')
    note=page.evaluate('NOTE')
    hint=page.get_by_text(note,exact=True)
    shown=hint.count()==1 and hint.is_visible() and page.evaluate("()=>{const box=editor.readOnlyEl.getBoundingClientRect();return box.top>=0&&box.bottom<=innerHeight;}")
    buttons=page.evaluate("()=>Object.fromEntries(['addButton','renderButton','renderNextButton','boxRenderButton'].map(name=>[name,editor[name].disabled]))")
    prompt=page.locator('textarea:visible').first
    before=prompt.input_value()
    if not prompt.is_disabled():
        prompt.click();page.keyboard.type('xy')
    structure_btn = page.get_by_role('button', name='Structure prompt')
    if structure_btn.count() and structure_btn.is_visible():
        structure_btn.click()
    assert page.locator('.h3pf').evaluate('(form)=>form.disabled'), 'the whole prompt form must be disabled'
    typed={'kept':page.evaluate('stored()===NEWER'),'field':prompt.input_value()==before}
    # Verify Studio reparented audioSettings and timedTextSettings keep fieldset locks while inspection/search/playback stay interactive.
    studio_audio_text=page.evaluate('''()=>{
     const al=editor.audioLanes;
     al.selectAudio('audio4');
     const audioLocked=['button','input','select','textarea'].every(tag=>{
      for(const el of al.settings.querySelectorAll(tag)){
       if(el===al.beatButton||el===al.snapInput||el.getAttribute('aria-label')==='Selected audio clip')continue;
       if(!el.matches(':disabled'))return false;
      }
      return true;
     });
     const choose=al.settings.querySelector('select[aria-label="Selected audio clip"]');
     const player=al.settings.querySelector('audio');
     const audioInspect=Boolean(choose&&!choose.matches(':disabled')&&player&&player.controls&&!al.beatButton.matches(':disabled')&&!al.snapInput.matches(':disabled'));
     return {audioLocked,audioInspect};
    }''')
    page.screenshot(path=str(ROOT / '.tmp' / 'read-only-audio-studio.png'))
    studio_text_search=page.evaluate('''()=>{
     const al=editor.audioLanes;
     al.selectText();
     const tp=al.transcriptPanel;
     tp.selectWordRange(0,0);
     const paperEditLocked=[tp.aiEditBtn,tp.muteBtn,tp.duckBtn,tp.splitBtn].every(b=>b&&b.matches(':disabled'));
     const textLocked=['button','input','select','textarea'].every(tag=>{
      for(const el of al.textSettings.querySelectorAll(tag)){
       if(tp.root.contains(el)&&!tp.actionsFieldset.contains(el))continue;
       if(!el.matches(':disabled'))return false;
      }
      return true;
     });
     const search=tp.root.querySelector('input.h3ctp-search');
     const wordBtn=tp.root.querySelector('button.h3ctp-word');
     const clipJumpBtn=tp.root.querySelector('button.h3ctp-clip-jump');
     const inspectEnabled=Boolean(search&&!search.matches(':disabled')&&!tp.exportSrtBtn.matches(':disabled')&&!tp.exportVttBtn.matches(':disabled')&&wordBtn&&!wordBtn.matches(':disabled')&&clipJumpBtn&&!clipJumpBtn.matches(':disabled'));
     if(!inspectEnabled)return {paperEditLocked,textLocked,inspectEnabled,searchWorks:false};
     search.value='Second';
     search.dispatchEvent(new Event('input',{bubbles:true}));
     const matched=tp.root.querySelectorAll('.h3ctp-word.is-match').length;
     return {paperEditLocked,textLocked,inspectEnabled,searchWorks:matched>0&&stored()===NEWER};
    }''')
    page.screenshot(path=str(ROOT / '.tmp' / 'read-only-text-studio.png'))
    page.evaluate("()=>{studio.openFocus('story');studio._storyInputs.title.value='Edited';studio._storyInputs.title.dispatchEvent(new Event('change'));studio.backToViewer();}")
    story_kept=page.evaluate('stored()===NEWER')
    page.screenshot(path=str(ROOT/'.tmp'/'read-only-timeline-1440.png'))
    page.set_viewport_size({'width':390,'height':844})
    page.evaluate('()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
    phone=hint.is_visible() and page.evaluate("()=>{const box=editor.readOnlyEl.getBoundingClientRect();return box.top>=0&&box.bottom<=innerHeight&&document.documentElement.scrollWidth<=innerWidth;}")
    page.screenshot(path=str(ROOT/'.tmp'/'read-only-timeline-390.png'))
    result={'host':host_failures,'story_kept':story_kept,'note_shown':shown,'note_shown_phone':phone,'disabled':buttons,'typing':typed,'compact_audio_text':compact_audio_text,'tracks_empty_locked':tracks_empty_locked,'studio_audio_text':studio_audio_text,'studio_text_search':studio_text_search,'page_errors':errors}
    print(json.dumps(result))
    assert not host_failures and story_kept,result
    assert shown and phone and all(buttons.values()) and all(typed.values()),result
    assert all(compact_audio_text.values()) and tracks_empty_locked and all(studio_audio_text.values()) and all(studio_text_search.values()),result
    assert not errors,result
    print('pass')
    browser.close()
