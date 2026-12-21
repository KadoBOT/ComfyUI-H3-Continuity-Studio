import {promptSections,replacePromptRanges} from './h3c_prompt_sections.mjs?v=1f35473e5668';
import CAMERA_CATALOG from './h3c_camera_catalog.mjs?v=50b4a4398871';

const uniqueList=items=>[...new Set(items.filter(Boolean))];
export const CAMERA_COMPOSITION_SUGGESTIONS=uniqueList(CAMERA_CATALOG.compositionSuggestions);
export const CAMERA_SHOT_SIZE_SUGGESTIONS=uniqueList(CAMERA_CATALOG.framing.map(p=>p.cues.shot_size));
export const CAMERA_MOVEMENT_SUGGESTIONS=uniqueList(CAMERA_CATALOG.movements.flatMap(m=>m.variants.map(v=>v.cues.camera_movement)));

export const RETENTION_VISUAL=['fully_preserved','partially_preserved','attribute_transfer','weak_reference'];
export const RETENTION_AUDIO=['fully_copy','partially_copy','reference','weak_reference'];
export const SUMMARY_TASKS=['keyframe completion','reference generation','video editing','video continuation','audio reuse','audio reference'];
export const SECTION_TITLES={subject_definitions:'Subjects & references',summary:'Summary',retention_analysis:'Reference retention',
  integrated_multimodal_description:'Shots',detailed_description:'Shots',overall_soundscape:'Soundscape',non_diegetic_music:'Background music'};
const ORDER=['subject_definitions','summary','retention_analysis','integrated_multimodal_description','detailed_description','overall_soundscape','non_diegetic_music'];
export const withoutDialogue=text=>text.replace(/<d>[\s\S]*?(?:<\/d>|$)/g,m=>' '.repeat(m.length));
const labelPattern='(?:<(?:Subject|Picture|Video|Audio) [1-9]\\d*>|@(?:image|video_audio|video|audio)[1-9]\\d*)';
const targetOf=(target,tags)=>target.startsWith('<Subject ')||target.startsWith('@')?target:
  tags.filter(t=>t.tag===target).length===1?'@'+tags.find(t=>t.tag===target).name:null;
const range=(source,start,end)=>({start,end,before:source.slice(start,end)});
const entryOf=(source,part,kind,value,shot=null)=>({kind,shot,range:range(source,part.entryStart??part.start,part.entryEnd??part.end),value});
const descriptor=(key,prefix,rank,advanced=true,suggestions=[],repeatable=false)=>({key,prefix,rank,advanced,suggestions,repeatable});
export const SHOT_FIELDS=[
  descriptor('style','Style',0,false,['Live-action','Modern digital','2D animation','3D CG','Claymation','Watercolor','Vintage film (stylized FX)']),
  descriptor('composition','Composition',10,true,CAMERA_COMPOSITION_SUGGESTIONS),
  descriptor('initial_state','Initial state',20),descriptor('trigger','Trigger',30),descriptor('action','Action',40,true,[],true),
  descriptor('contact','Contact',50),descriptor('reaction','Reaction',60),descriptor('shot_size','Shot size',70,true,CAMERA_SHOT_SIZE_SUGGESTIONS),
  descriptor('camera_position','Camera position',80),
  descriptor('camera_movement','Camera movement',90,true,CAMERA_MOVEMENT_SUGGESTIONS),
  descriptor('camera_direction','Camera direction',100),descriptor('camera_speed','Camera speed',110,true,['Slow','Normal','Fast']),
  descriptor('camera_amplitude','Camera amplitude',120,true,['Small','Normal','Large']),descriptor('camera_subject','Camera subject',130),descriptor('focus','Focus',140),
  descriptor('effect_trigger','Effect N trigger',150),descriptor('effect','Effect N',160,true,['Sparks','Smoke','Dust','Debris','Water','Energy','Explosion','Lightning']),
  descriptor('effect_motion','Effect N motion',170),descriptor('effect_response','Effect N response',180),descriptor('physical_response','Physical response',180),
  descriptor('lighting','Lighting',190,true,['Natural daylight','Warm tungsten','Cool overcast','Side light','Backlight','Soft even key']),descriptor('light_direction','Light direction',200),
  descriptor('colour_contrast','Colour and contrast',210),descriptor('reflections','Reflections',220),descriptor('atmosphere','Atmosphere',230),
  descriptor('materials','Materials',240),descriptor('depth_of_field','Depth of field',250),descriptor('gaze','Gaze',260),descriptor('expression','Expression',270),
  descriptor('breathing','Breathing',280),descriptor('posture','Posture',290),descriptor('hands','Hands',300),descriptor('continuity','Continuity',310),
  descriptor('recovery','Recovery',320),descriptor('end_state','End state',330),descriptor('dialogue','Dialogue',340,false,[],true),descriptor('scene_sound','Scene sound',350,false),
];
const dialogueTail=" while the corresponding on-screen characters' lips remain completely closed.";
const audioTail=' The audio continues seamlessly across the cut.';
const cueText=text=>text.split(/(<d>[\s\S]*?(?:<\/d>|$))/g).map(p=>p.startsWith('<d>')?p:p.replace(/\r?\n/g,'\n  ')).join('');
const unindent=text=>text.split(/(<d>[\s\S]*?(?:<\/d>|$))/g).map(p=>p.startsWith('<d>')?p:p.replace(/\r?\n {2}/g,'\n')).join('');
function nativeSpeech(text) {
  const lead=/^([\s\S]*?)\((S[1-9]\d*(?:,S[1-9]\d*)*)\)(?:,\s*([\s\S]*?),)?\s+(says in an off-screen voiceover|sings|says):\s*<d>\[([^\]\r\n]+)\] ?/.exec(text);
  if(!lead)return null;
  const close=text.indexOf('</d>',lead[0].length);if(close<0)return null;
  let words=text.slice(lead[0].length,close),end=close+4;
  const fromPrevious=words.startsWith('<scenetrans>'),toNext=words.endsWith('<scenetrans>'),cutoff=words.endsWith('<cutoff>');
  if(fromPrevious)words=words.slice(12);if(toNext)words=words.slice(0,-12);else if(cutoff)words=words.slice(0,-8);
  const voiceover=lead[4].includes('voiceover');
  if(voiceover){const tail=/^ while (?:the corresponding on-screen characters'|his|her|their|the character's) lips remain completely closed\./.exec(text.slice(end));if(!tail)return null;end+=tail[0].length;}
  for(const tail of [audioTail,' The audio continues seamlessly.'])if(text.slice(end).startsWith(tail)){end+=tail.length;break;}
  return {end,value:{speakers:lead[2].split(','),identity:lead[1].trim(),language:lead[5],text:words,delivery:lead[3]??'',
    voiceover,singing:lead[4]==='sings',fromPrevious,toNext,cutoff,key:'dialogue',index:null}};
}
function speechText(value) {
  if(!value.speakers?.length||value.speakers.some(s=>!/^S[1-9]\d*$/.test(s))||!value.language?.trim()||/[\[\]\r\n<>]/.test(value.language))
    throw new Error('Enter stable speaker IDs such as S1 and a language for this dialogue.');
  if(value.text.includes('</d>'))throw new Error('Use Raw text to edit literal dialogue delimiters.');
  if(value.toNext&&value.cutoff)throw new Error('Choose whether to continue or cut off this dialogue.');
  let words=value.text;
  if(value.fromPrevious&&!words.startsWith('<scenetrans>'))words='<scenetrans>'+words;
  if(value.toNext&&!words.endsWith('<scenetrans>'))words+='<scenetrans>';
  if(value.cutoff&&!words.endsWith('<cutoff>'))words+='<cutoff>';
  const action=value.voiceover?'says in an off-screen voiceover':value.singing?'sings':'says';
  return `${value.identity?value.identity+' ':''}(${value.speakers.join(',')})${value.delivery?', '+value.delivery+',':''} ${action}: <d>[${value.language}] ${words}</d>`
    +(value.voiceover?dialogueTail:'')+(value.fromPrevious||value.toNext?audioTail:'');
}
function splitNativeSpeech(source,entry) {
  if(entry.kind!=='narrative')return [entry];
  const raw=entry.range.before,masked=withoutDialogue(raw),entries=[];let cursor=0;
  for(const candidate of masked.matchAll(/<Subject [1-9]\d*>(?: and <Subject [1-9]\d*>)* \(S[1-9]\d*(?:,S[1-9]\d*)*\)/g)) {
    if(candidate.index<cursor)continue;
    const speech=nativeSpeech(raw.slice(candidate.index));if(!speech)continue;
    const end=raw.slice(0,candidate.index).trimEnd().length;
    if(end>cursor){const text=raw.slice(cursor,end);entries.push({kind:cursor?'existing':'narrative',shot:entry.shot,
      range:range(source,entry.range.start+cursor,entry.range.start+end),value:{text:cursor?text:text.replace(/^\[Shot \d+\]\s*/,'').replace(/^At \d+:[0-5]\d\.\d{3},\s*/i,'')}});}
    entries.push({kind:'dialogue',shot:entry.shot,range:range(source,entry.range.start+candidate.index,entry.range.start+candidate.index+speech.end),value:speech.value});
    cursor=candidate.index+speech.end;
  }
  if(!cursor)return [entry];
  if(raw.slice(cursor).trim())entries.push({kind:'existing',shot:entry.shot,range:range(source,entry.range.start+cursor,entry.range.end),value:{text:raw.slice(cursor)}});
  return entries;
}
const escape=text=>text.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
const cueRank=value=>{
  const field=SHOT_FIELDS.find(f=>f.key===value.key);
  return field.prefix.includes(' N')?150+(value.index??1)/100+field.rank/100000:field.rank+(value.index??0)/1000;
};
function shotFields(source,part,shot) {
  const masked=withoutDialogue(source),matches=[];
  for(const field of SHOT_FIELDS) {
    let pattern=escape(field.prefix).replace(' N',' ([1-9]\\d*)');
    if(field.repeatable)pattern+='(?: ([1-9]\\d*))?';
    for(const match of masked.slice(part.start,part.end).matchAll(new RegExp('^'+pattern+':[ \\t]*','gm')))
      matches.push({start:part.start+match.index,body:part.start+match.index+match[0].length,field,index:match[1]?Number(match[1]):null});
  }
  matches.sort((a,b)=>a.start-b.start);
  if(!matches.length)return splitNativeSpeech(source,entryOf(source,part,'narrative',{text:part.value.replace(/^At \d+:[0-5]\d\.\d{3},\s*/i,'')},shot));
  const entries=[],end=source.slice(0,matches[0].start).trimEnd().length;
  entries.push({kind:'narrative',shot,range:range(source,part.entryStart??part.start,end),
    value:{text:source.slice(part.start,end).replace(/^At \d+:[0-5]\d\.\d{3},\s*/i,'')}});
  matches.forEach((m,i)=>{
    const end=source.slice(0,matches[i+1]?.start??part.end).trimEnd().length;
    const duplicate=matches.filter(other=>other.field.key===m.field.key&&other.index===m.index).length>1;
    const body=unindent(source.slice(m.body,end)),speech=m.field.key==='dialogue'?nativeSpeech(body):null;
    const kind=duplicate||m.field.key==='dialogue'&&(!speech||speech.end!==body.length)?'existing':speech?'dialogue':'cue';
    entries.push({kind,shot,range:range(source,m.start,end),value:kind==='existing'?{text:source.slice(m.start,end)}:
      speech?{...speech.value,index:m.index}:{key:m.field.key,index:m.index,text:body}});
  });
  return entries.flatMap(e=>splitNativeSpeech(source,e));
}

export function readPromptFields(source,{tags=[]}={}) {
  let parsed=promptSections(source);
  if(!parsed) {
    const markers=[...withoutDialogue(source).matchAll(/^[ \t]*(\[Shot ([1-9]\d*)\])(?=\s|$)/gm)];
    if(!markers.length)return {source,problems:[],sections:source.trim()?[{key:'integrated_multimodal_description',entries:[{kind:'existing',shot:null,range:range(source,0,source.length),value:{text:source}}]}]:[]};
    const fields=[];
    if(source.slice(0,markers[0].index).trim())fields.push({start:0,end:markers[0].index,value:source.slice(0,markers[0].index),label:'Existing text'});
    markers.forEach((m,i)=>{const start=m.index+m[0].length,body=start+source.slice(start).match(/^\s*/)[0].length,end=source.slice(0,markers[i+1]?.index??source.length).trimEnd().length;
      fields.push({entryStart:m.index,entryEnd:end,start:body,end,label:m[1],value:source.slice(body,end)});});
    parsed=[{key:'integrated_multimodal_description',fields}];
  }
  const sections=parsed.map(section=>({key:section.key,entries:section.fields.flatMap(part=>{
    const raw=source.slice(part.entryStart??part.start,part.entryEnd??part.end);
    const definition=new RegExp(`^(${labelPattern})\\s+is\\s+([\\s\\S]+)$`).exec(raw);
    if(section.key==='subject_definitions'&&definition) {
      const target=targetOf(definition[1],tags);
      if(target) {
        let description=definition[2],sources=[],match;
        while((match=/; (?:([^;\r\n]*?) )?reference: @((?:image|video_audio|video|audio)\d+)$/.exec(description))) {
          sources.unshift({slot:match[2],role:match[1]??''});description=description.slice(0,match.index);
        }
        return entryOf(source,part,'definition',{target,description,sources});
      }
    }
    const retention=new RegExp(`^(${labelPattern})\\s*(?:\\(([^)]*)\\))?\\s*:\\s*([^\\n]+?)(?:\\s+-\\s+([\\s\\S]*))?$`).exec(raw);
    if(section.key==='retention_analysis'&&retention) {
      const target=targetOf(retention[1],tags);
      const scope=retention[2]??'';
      if(target)return entryOf(source,part,'retention',{target,shots:[...scope.matchAll(/\[Shot (\d+)\]/g)].map(m=>Number(m[1])),
        scope:scope.replace(/appears in\s*/,'').replace(/\[Shot \d+\](?:,\s*)?/g,'').trim(),relationship:retention[3],detail:retention[4]??''});
    }
    if(section.key==='summary') {
      const prefix=/^\[([^\]]*)\]\s*/.exec(part.value);
      return entryOf(source,part,'summary',{taskTypes:prefix?prefix[1].split(/\s*\+\s*/):[],text:prefix?part.value.slice(prefix[0].length):part.value});
    }
    const shot=/^\[Shot (\d+)\]$/.exec(part.label);
    return shot?shotFields(source,part,Number(shot[1])):entryOf(source,part,'existing',{text:part.value});
  })}));
  return {source,sections,problems:[]};
}

function serialize(kind,value) {
  if(kind==='definition') {
    if(!value.target||!value.description?.trim())throw new Error('Choose a target and describe it first.');
    if((value.sources??[]).some(s=>!s.slot))throw new Error('Choose the source for this reference.');
    return `${value.target} is ${value.description}`+(value.sources??[]).map(s=>`; ${s.role?s.role+' ':''}reference: @${s.slot.replace(/^@/,'')}`).join('');
  }
  if(kind==='retention') {
    if(!value.target||!value.relationship?.trim())throw new Error('Choose a reference and relationship first.');
    const shots=[...new Set(value.shots??[])].sort((a,b)=>a-b).map(n=>`[Shot ${n}]`).join(', ');
    const where=shots?`${value.target.startsWith('<Subject ')?'appears in ':''}${shots}${value.scope?' '+value.scope:''}`:value.scope;
    return `${value.target}${where?` (${where})`:''}: ${value.relationship}${value.detail?' - '+value.detail:''}`;
  }
  if(kind==='summary')return `${value.taskTypes?.length?'['+value.taskTypes.join(' + ')+'] ':''}${value.text??''}`;
  return value.text??'';
}

function addSection(source,key,text) {
  const sections=promptSections(source);
  if(!sections&&source.trim()) {
    const visual=['subject_definitions','summary','retention_analysis'].includes(key)?'detailed_description':'integrated_multimodal_description';
    source=`${visual}:\n${source}`;
  } else if(sections&&['subject_definitions','summary','retention_analysis'].includes(key)
    &&sections.some(s=>s.key==='integrated_multimodal_description')&&!sections.some(s=>s.key==='detailed_description')) {
    const imd=sections.find(s=>s.key==='integrated_multimodal_description');
    source=source.slice(0,imd.headerStart)+source.slice(imd.headerStart).replace(/^([ \t]*)integrated_multimodal_description([ \t]*:)/,'$1detailed_description$2');
  }
  const parsed=promptSections(source)??[];
  if(new RegExp(`^\\s*${key}:`,'m').test(withoutDialogue(source)))throw new Error('Resolve duplicate or ambiguous sections in Existing text first.');
  const next=parsed.find(s=>ORDER.indexOf(s.key)>ORDER.indexOf(key)&&ORDER.includes(s.key));
  const at=next?.headerStart??source.length;
  const trimmed=source.slice(0,at).trimEnd().length;
  const lead=trimmed?'\n\n':'';
  const tail=next?'\n\n':'';
  return source.slice(0,trimmed)+lead+`${key}:\n${text}`+tail+source.slice(at);
}

export function writePromptField(source,edit,{tags=[]}={}) {
  if(source!==edit.expectedSource)throw new Error('The prompt changed. Reopen this field before editing.');
  const {entry,kind,value,section}=edit;
  if(entry&&value&&JSON.stringify(entry.value)===JSON.stringify(value))return source;
  if(kind==='dialogue') {
    if(value===null||!value.text?.trim())return entry?replacePromptRanges(source,[{...entry.range,text:''}]):source;
    if(entry) {
      const removed=entry.value.speakers.filter(s=>!value.speakers.includes(s)),rest=source.slice(0,entry.range.start)+source.slice(entry.range.end);
      if([...withoutDialogue(rest).matchAll(/\((S\d+(?:,S\d+)*)\)/g)].some(m=>m[1].split(',').some(s=>removed.includes(s))))throw new Error('This speaker ID is still used elsewhere. Update those references first.');
    }
    const native=speechText(value);
    if(entry){const prefix=/^Dialogue(?: \d+)?:\s*/.exec(entry.range.before);return replacePromptRanges(source,[{...entry.range,text:(prefix?.[0]??'')+cueText(native)}]);}
    const dialogues=readPromptFields(source,{tags}).sections.find(s=>s.key===section)?.entries.filter(e=>e.shot===edit.shot&&e.kind==='dialogue')??[];
    const index=value.index??(dialogues.length?Math.max(1,...dialogues.map(e=>e.value.index??1))+1:null);
    return writePromptField(source,{...edit,kind:'cue',value:{key:'dialogue',index,text:native}},{tags});
  }
  if(kind==='cue') {
    if(value===null||!value.text?.trim())return entry?replacePromptRanges(source,[{...entry.range,text:''}]):source;
    const field=SHOT_FIELDS.find(f=>f.key===value.key);
    if(!field||field.prefix.includes(' N')&&(!Number.isInteger(value.index)||value.index<1))throw new Error('Choose a valid detail and positive item number.');
    const prefix=field.prefix.replace(' N',' '+value.index)+(field.repeatable&&value.index?' '+value.index:'');
    const text=prefix+': '+cueText(value.text);
    // A cue's range ends before trailing spaces, so a space typed at the end of the field would otherwise stay behind.
    const tail=entry?/^[ \t]*/.exec(source.slice(entry.range.end))[0]:'';
    if(entry)return replacePromptRanges(source,[{start:entry.range.start,end:entry.range.end+tail.length,before:entry.range.before+tail,text}]);
    const entries=readPromptFields(source,{tags}).sections.find(s=>s.key===section)?.entries.filter(e=>e.shot===edit.shot)??[];
    if(!entries.length) {
      if(edit.shot!==1)throw new Error('Add a shot before adding details.');
      const parsed=promptSections(source);
      if(!parsed) {
        const prose=source.trim();
        return `${section}:\n[Shot 1]${prose?' '+prose:''}\n${text}`;
      }
      const existing=parsed.find(s=>s.key==='detailed_description'||s.key==='integrated_multimodal_description');
      if(existing) {
        const end=existing.end??source.length,at=source.slice(0,end).trimEnd().length;
        return replacePromptRanges(source,[{start:at,end:at,before:'',text:(source[at-1]==='\n'?'':'\n')+`[Shot 1]\n${text}`}]);
      }
      const visual=parsed.some(s=>['subject_definitions','summary','retention_analysis'].includes(s.key))?'detailed_description':'integrated_multimodal_description';
      return addSection(source,visual,`[Shot 1]\n${text}`);
    }
    const cues=entries.filter(e=>e.kind==='cue'||e.kind==='dialogue'),singleton=cues.find(e=>e.value.key===value.key&&e.value.index===null);
    const patches=[];
    if(field.repeatable&&value.index&&singleton&&!cues.some(e=>e.value.key===value.key&&e.value.index===1))patches.push({...singleton.range,text:singleton.range.before.replace(new RegExp('^'+escape(field.prefix)+':[ \\t]*'),field.prefix+' 1: ')});
    const next=cues.find(e=>cueRank(e.value)>cueRank(value));
    const at=next?.range.start??Math.max(...entries.map(e=>e.range.end));
    patches.push({start:at,end:at,before:'',text:(source[at-1]==='\n'?'':'\n')+text+(next?'\n':'')});
    return replacePromptRanges(source,patches);
  }
  if(value===null) {
    if(!entry)return source;
    if(kind==='definition') {
      const rest=source.slice(0,entry.range.start)+source.slice(entry.range.end);
      if(withoutDialogue(rest).includes(entry.value.target))throw new Error('This subject/reference is still used in the prompt. Remove those uses first.');
    }
    return replacePromptRanges(source,[{...entry.range,text:''}]);
  }
  let text=serialize(kind,value);
  if(entry) {
    if(kind==='narrative') {
      // Existing shot labels and their original boundary remain owned by the shot editor.
      const label=/^\[Shot \d+\]\s*/.exec(entry.range.before);
      const clock=/^At \d+:[0-5]\d\.\d{3},\s*/i.exec(entry.range.before.slice(label?.[0].length??0));
      if(label) {
        const lead=text&&!/\s$/.test(label[0])?label[0]+' ':label[0];
        text=lead+(clock?(clock[0].endsWith(',')?clock[0]+' ':clock[0]):'')+text;
      }
    }
    return replacePromptRanges(source,[{...entry.range,text}]);
  }
  if(!text.trim())return source;
  const parsed=promptSections(source),existing=parsed?.find(s=>s.key===section);
  if(!existing)return addSection(source,section,text);
  const end=existing.end??source.length,empty=existing.fields.every(f=>!f.value.trim());
  const at=empty?end:source.slice(0,end).trimEnd().length;
  return replacePromptRanges(source,[{start:at,end:at,before:'',text:(source[at-1]==='\n'?'':'\n')+text}]);
}
