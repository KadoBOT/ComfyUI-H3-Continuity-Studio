// The rules of prepared still prompts, with no page: which source a batch was prepared from, which prompt belongs
// to a clip's target, and when a batch has gone stale. The panel that edits them is h3c_still_prompt_preparation.mjs.
const canonical = target => target?.kind==='shot'&&target.shot===1?{kind:'first'}:target;
const sameTarget = (a,b) => {a=canonical(a);b=canonical(b);return a?.kind===b?.kind&&a?.shot===b?.shot;};
const copy = value => structuredClone(value);
function equal(a,b) {
  if(a===b)return true;
  if(!a||!b||typeof a!=='object'||typeof b!=='object'||Array.isArray(a)!==Array.isArray(b))return false;
  const keys=Object.keys(a);return keys.length===Object.keys(b).length&&keys.every(key=>Object.hasOwn(b,key)&&equal(a[key],b[key]));
}
export {canonical as canonicalTarget, sameTarget};
export const sameStillPromptSource=equal;

export function stillPromptSource(state,instructions='',context=39,references=[]) {
  return {version:1,instructions,context,prompt:state.prompt??'',bible:copy(state.bible??null),
    reference_descriptions:copy(state.reference_descriptions??{}),reference_replacements:copy(state.reference_replacements??{}),
    disabled_refs:copy(state.disabled_refs??[]),pictures:copy(state.pictures??[]),
    refmods:copy(state.refmods??[]),approved_references:(Array.isArray(state.reference_preparation?.assets)?state.reference_preparation.assets:[]).filter(asset=>asset?.approved)
      .map(asset=>({key:asset.key??'',slot:asset.slot??'',included:asset.included!==false,
        candidate_id:asset.approved.candidate_id??'',revision:asset.approved.revision??0})).sort((a,b)=>a.key>b.key?1:a.key<b.key?-1:0),
    boxes:(state.boxes??[]).map(box=>({id:box.id,prompt:box.prompt??'',frames:box.frames??null,exact:!!box.exact,cut:!!box.cut,
      new_scene:!!box.new_scene,first:box.first??'',last:box.last??'',loop_to_start:!!box.loop_to_start,source:copy(box.source??null),
      schedule:copy(box.schedule??null),cast:copy(box.cast??null),join:copy(box.join??null)})),
    references:references.map(ref=>({name:ref.name,file:copy(ref.mediaFile??(ref.file&&typeof ref.file==='object'?ref.file:null)),description:ref.description??''}))};
}
export function preparedStillPrompt(state={},boxId,target) {
  return state.still_prompt_preparation?.prompts?.find(record=>record.members.some(member=>member.box===boxId&&sameTarget(member.target,target)));
}
export function setPreparedStillPrompt(state,boxId,target,prompt) {
  const record=preparedStillPrompt(state,boxId,target);if(!record)return false;
  record.prompt=prompt;
  for(const member of record.members)for(const item of state.boxes.find(box=>box.id===member.box)?.previews??[]) {
    const target=item.target??{kind:'shot',shot:item.shot};
    if(sameTarget(target,member.target)&&Object.hasOwn(item,'still_prompt')) {
      item.previous_still_prompt=item.still_prompt;delete item.still_prompt;
    }
  }
  return true;
}
export function usePreparedStillPrompts(state) {
  let count=0;
  for(const record of state.still_prompt_preparation?.prompts??[])for(const member of record.members)
    for(const item of state.boxes.find(box=>box.id===member.box)?.previews??[]) {
      if(Object.hasOwn(item,'still_prompt')&&sameTarget(item.target??{kind:'shot',shot:item.shot},member.target)) {
        item.previous_still_prompt=item.still_prompt;delete item.still_prompt;count++;
      }
    }
  return count;
}
export function stillPromptsStale(state,source) {
  return !!state.still_prompt_preparation?.prompts?.length&&!equal(state.still_prompt_preparation.source,source);
}
