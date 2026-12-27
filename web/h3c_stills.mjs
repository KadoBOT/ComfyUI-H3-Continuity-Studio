import {ImageJobClient} from './h3c_image_jobs.mjs?v=23d3e1bb0ccf';
import {cloneJSON} from './h3c_project.mjs?v=e208a8947e2d';
// h3_continuity/ph3_image_nodes.py describes the same recipe; keep the two in step.
export const SELF_RECIPE_CLASS = 'H3C_PH3ImageStill';
const SELF_RECIPE = {version:2, adapter:'pixels', label:'P-H3-Image', reference_limit:8, reference_label:'<Picture {index}>'};
const SELF_RECIPES = {[SELF_RECIPE_CLASS]:SELF_RECIPE,
  H3C_MiniMaxH3ImageStill:{...SELF_RECIPE,label:'MiniMax H3 Image'}};
const isLink = value => Array.isArray(value) && value.length===2 && typeof value[0]==='string' && Number.isInteger(value[1]) && value[1]>=0;
const isRerouteType = type => type==='Reroute' || type==='Reroute (rgthree)';
const SWITCH_TYPES = new Set(['LazySwitchKJ','ComfySwitchNode','ComfySoftSwitchNode','easy imageSwitch','BranchNode',
  'easy anythingIndexSwitch','easy imageIndexSwitch','ImpactSwitch','ImageMaskSwitch','Any Switch (rgthree)']);
const PRIMITIVE_CONTROL_TYPES = new Set(['PrimitiveBoolean','PrimitiveInt','PrimitiveFloat','PrimitiveString','PrimitiveStringMultiline',
  'easy boolean','easy int','easy float','easy string']);

function resolveControl(output, value, seen = new Set()) {
  if (!isLink(value)) return {ok:true, value};
  const [id, slot] = value;
  if (seen.has(id)) return {ok:false};
  const node = output[id];
  if (!node) return {ok:false};
  const nextSeen = new Set(seen); nextSeen.add(id);
  const ct = node.class_type, inputs = node.inputs ?? {};
  if (PRIMITIVE_CONTROL_TYPES.has(ct) && slot===0) return resolveControl(output, inputs.value, nextSeen);
  if (ct==='CustomCombo') {
    if (slot===0) return resolveControl(output, inputs.choice, nextSeen);
    if (slot===1) {
      const choice = resolveControl(output, inputs.choice, nextSeen);
      const options = Object.keys(inputs)
        .map(key => { const match = /^option(\d+)$/.exec(key); return match ? [Number(match[1]), key] : null; })
        .filter(Boolean).sort((a,b) => a[0]-b[0]);
      if (choice.ok && typeof choice.value==='string' && options.length) {
        const hit = options.find(([,key]) => inputs[key]===choice.value);
        if (hit) return {ok:true, value:hit[0]-1};
      }
      const idx = resolveControl(output, inputs.index, nextSeen);
      return idx.ok && Number.isInteger(idx.value) && idx.value>=0 ? idx : {ok:false};
    }
    return {ok:false};
  }
  if (ct==='ComfyNotNode' && slot===0) {
    const inner = resolveControl(output, inputs.value, nextSeen);
    return inner.ok ? {ok:true, value:!inner.value} : {ok:false};
  }
  if (ct==='InvertBooleanNode' && slot===0) {
    const inner = resolveControl(output, inputs.boolean, nextSeen);
    return inner.ok ? {ok:true, value:!inner.value} : {ok:false};
  }
  if ((ct==='ComfyAndNode' || ct==='ComfyOrNode') && slot===0) {
    const entries = Object.entries(inputs).filter(([key]) => key.startsWith('values.'));
    if (!entries.length) return {ok:false};
    const resolved = entries.map(([,val]) => resolveControl(output, val, nextSeen));
    if (resolved.some(item => !item.ok)) return {ok:false};
    return {ok:true, value:ct==='ComfyAndNode' ? resolved.every(item => Boolean(item.value)) : resolved.some(item => Boolean(item.value))};
  }
  if (ct==='easy mathInt' && slot===0) {
    const a = resolveControl(output, inputs.a, nextSeen), b = resolveControl(output, inputs.b, nextSeen), op = resolveControl(output, inputs.operation, nextSeen);
    if (!a.ok || !b.ok || !op.ok || !Number.isInteger(a.value) || !Number.isInteger(b.value)) return {ok:false};
    const ops = {
      add: () => a.value + b.value,
      subtract: () => a.value - b.value,
      multiply: () => a.value * b.value,
      divide: () => b.value ? Math.floor(a.value / b.value) : null,
      modulo: () => b.value ? ((a.value % b.value) + b.value) % b.value : null,
      power: () => a.value ** b.value,
    };
    const calc = ops[op.value];
    if (!calc) return {ok:false};
    const result = calc();
    return Number.isInteger(result) ? {ok:true, value:result} : {ok:false};
  }
  if (SWITCH_TYPES.has(ct) && slot===0) {
    const picked = selectSwitchInput(output, node, nextSeen);
    return picked.ok ? resolveControl(output, picked.link, nextSeen) : {ok:false};
  }
  return {ok:false};
}

function selectSwitchInput(output, node, seen) {
  const ct = node.class_type, inputs = node.inputs ?? {};
  if (ct==='LazySwitchKJ' || ct==='ComfySwitchNode') {
    const sel = resolveControl(output, inputs.switch, seen);
    if (!sel.ok || typeof sel.value!=='boolean') return {ok:false};
    return {ok:true, link:inputs[sel.value ? 'on_true' : 'on_false']};
  }
  if (ct==='ComfySoftSwitchNode') {
    if (inputs.on_false==null && inputs.on_true!=null) return {ok:true, link:inputs.on_true};
    if (inputs.on_true==null && inputs.on_false!=null) return {ok:true, link:inputs.on_false};
    const sel = resolveControl(output, inputs.switch, seen);
    if (!sel.ok || typeof sel.value!=='boolean') return {ok:false};
    return {ok:true, link:inputs[sel.value ? 'on_true' : 'on_false']};
  }
  if (ct==='easy imageSwitch') {
    const sel = resolveControl(output, inputs.boolean, seen);
    if (!sel.ok || typeof sel.value!=='boolean') return {ok:false};
    return {ok:true, link:inputs[sel.value ? 'image_a' : 'image_b']};
  }
  if (ct==='BranchNode') {
    const sel = resolveControl(output, inputs.branch, seen);
    const names = inputs.branch_names;
    if (!sel.ok || typeof sel.value!=='string' || !Array.isArray(names)) return {ok:false};
    const idx = names.indexOf(sel.value);
    if (idx<0) return {ok:false};
    return {ok:true, link:inputs[`autogrow.branch${idx}`] ?? inputs[`branch${idx}`]};
  }
  if (ct==='easy anythingIndexSwitch' || ct==='easy imageIndexSwitch') {
    const sel = resolveControl(output, inputs.index, seen);
    if (!sel.ok || !Number.isInteger(sel.value) || sel.value<0) return {ok:false};
    const prefix = ct==='easy imageIndexSwitch' ? 'image' : 'value';
    return {ok:true, link:inputs[`${prefix}${sel.value}`]};
  }
  if (ct==='ImpactSwitch' || ct==='ImageMaskSwitch') {
    const sel = resolveControl(output, inputs.select, seen);
    if (!sel.ok || !Number.isInteger(sel.value) || sel.value<1) return {ok:false};
    const prefix = ct==='ImageMaskSwitch' ? 'images' : 'input';
    return {ok:true, link:inputs[`${prefix}${sel.value}`]};
  }
  if (ct==='Any Switch (rgthree)') {
    const keys = Object.keys(inputs)
      .map(key => { const match = /^any_(\d+)$/.exec(key); return match ? [Number(match[1]), key] : null; })
      .filter(Boolean).sort((a,b) => a[0]-b[0]);
    const found = keys.find(([,key]) => isLink(inputs[key]) && !!output[inputs[key][0]]);
    return {ok:true, link:found ? inputs[found[1]] : null};
  }
  return {ok:false};
}

function resolveSwitchLink(output, link, fail, {forRecipe = false} = {}) {
  const switches = new Set();
  while (isLink(link) && SWITCH_TYPES.has(output[link[0]]?.class_type)) {
    if (link[1]!==0 || switches.has(link[0])) {
      fail(forRecipe ? 'still_recipe switch connection is invalid or cyclic' : 'the switch connection is invalid or cyclic');
    }
    switches.add(link[0]);
    const node = output[link[0]];
    const picked = selectSwitchInput(output, node, new Set(switches));
    if (!picked.ok) {
      if (forRecipe && node.class_type==='LazySwitchKJ') {
        fail('recipe switch must use a literal boolean or native PrimitiveBoolean control');
      }
      const title = node._meta?.title || node.class_type;
      fail(`switch "${title}" control must use a literal value, primitive, or Custom Combo`);
    }
    link = picked.link;
  }
  return link;
}

// Resolve explicit local locators against this snapshot, never against saved execution IDs.
export function captureRecipe({workflow, output}, timelineId) {
  const fail = message => {throw new Error(`Still recipe: ${message}`);};
  let link = output?.[String(timelineId)]?.inputs?.still_recipe;
  if (link == null) return captureWorkflow({workflow, output}, timelineId);
  link = resolveSwitchLink(output, link, fail, {forRecipe:true});
  // Ready-made image nodes expose their own recipe at slot 1.
  const selfRecipe = SELF_RECIPES[output[link?.[0]]?.class_type];
  const own = Array.isArray(link) && link.length===2 && typeof link[0]==='string' && link[1]===1 && !!selfRecipe;
  if (!own && (!Array.isArray(link) || link.length!==2 || typeof link[0]!=='string' || link[1]!==0)) fail('still_recipe must connect to H3 Still Recipe or P-H3-Image Still or MiniMax H3 Image Still');
  const adapter = output[link[0]];
  if (!own && adapter?.class_type !== 'H3C_StillRecipe') fail('still_recipe must connect to H3 Still Recipe or P-H3-Image Still or MiniMax H3 Image Still');
  const image = own ? [link[0], 0] : adapter.inputs.image;
  if (!Array.isArray(image) || image.length!==2 || typeof image[0]!=='string' || !Number.isInteger(image[1]) || image[1]<0 || !output[image[0]]) fail('image output is missing or muted');
  const definitions = new Map((workflow.definitions?.subgraphs ?? []).map(g=>[g.id,g]));
  function locate(path) {
    let graph = workflow, node;
    for (let i=0;i<path.length;i++) {
      node = graph?.nodes?.find(n=>String(n.id)===String(path[i]));
      if (!node || node.mode === 2 || node.mode === 4) return null;
      if (i < path.length-1) graph = definitions.get(node.type);
    }
    return {node, graph};
  }
  let ownerPath = String(link[0]).split(':'), input = 'image', originPath;
  if (own) {
    if (!locate(ownerPath)) fail('image output is missing or muted');
    originPath = ownerPath;
    ownerPath = [];
  }
  // Native grouping may put the adapter behind one or more subgraph input boundaries.
  while (ownerPath.length) {
    const found = locate(ownerPath);
    const socket = typeof input==='number' ? found?.node.inputs?.[input] : found?.node.inputs?.find(i=>i.name===input);
    const wire = found?.graph.links?.find(l=>String(Array.isArray(l)?l[0]:l.id)===String(socket?.link));
    if (!wire) fail('image connection is missing');
    const origin = Array.isArray(wire)?wire[1]:wire.origin_id;
    if (String(origin)===String(found.graph.inputNode?.id)) {
      ownerPath=ownerPath.slice(0,-1);
      input=Array.isArray(wire)?wire[2]:wire.origin_slot;
    } else {
      originPath=[...ownerPath.slice(0,-1),String(origin)];
      break;
    }
  }
  if (!originPath) fail('image connection is missing');
  const generator = locate(originPath)?.node;
  // The connected subgraph defines the local namespace; a flat recipe uses its containing graph.
  const base = definitions.has(generator?.type) ? originPath : originPath.slice(0,-1);
  let bindings;
  if (own) {
    const self = {node:[originPath.at(-1)]}, at = input => ({...self, input});
    bindings = {...selfRecipe, prompt:at('prompt'), instruction:at('instruction'), seed:at('seed'),
      size:{width:[at('width')], height:[at('height')]},
      references:Array.from({length:SELF_RECIPE.reference_limit}, (_, i)=>at(`images.image_${i+1}`))};
  } else try {bindings=JSON.parse(adapter.inputs.bindings);} catch {fail('bindings must be valid JSON');}
  if (!bindings || typeof bindings !== 'object' || Array.isArray(bindings)) fail('bindings must be an object');
  function resolve(locator, label, isOutput=false) {
    const port = isOutput ? `output ${locator?.output}` : locator?.input;
    const invalid = () => fail(`${label} (${port ?? 'port'}) is missing, muted or invalid`);
    if (!Array.isArray(locator?.node) || !locator.node.length || locator.node.some(id=>!['string','number'].includes(typeof id)||String(id).includes(':'))) invalid();
    const path = [...base,...locator.node.map(String)], id=path.join(':'), live=locate(path);
    if (!live || !output[id] || output[id].class_type!==live.node.type) invalid();
    if (isOutput) {
      if (locator.output!==0) invalid();
      return {node:id,output:0};
    }
    if (typeof port!=='string' || !(Object.hasOwn(output[id].inputs,port) || live.node.inputs?.some(i=>i.name===port))) invalid();
    return {node:id,input:port};
  }
  const list = (value,label) => {
    if (!Array.isArray(value)) fail(`${label} must be a locator array`);
    return value.map((loc,index)=>resolve(loc,`${label}[${index}]`));
  };
  const version=bindings.version ?? 1, kind=bindings.adapter ?? 'h3';
  if (![1,2].includes(version) || !['h3','pixels'].includes(kind)) fail('unsupported recipe version or adapter');
  // P-H3 declares all eight autogrow ports even when ComfyUI only shows the first empty socket.
  const references=own ? bindings.references.map(({input})=>({node:String(image[0]),input})) : list(bindings.references,'references');
  const promptPort=resolve(bindings.prompt,'prompt');
  if(kind==='pixels'&&bindings.reference_label==='Image {index}'&&output[promptPort.node]?.class_type==='TextEncodeQwenImage21')bindings.reference_label='<image{index}>';
  if (version===2 && (!Number.isInteger(bindings.reference_limit) || bindings.reference_limit<0 || bindings.reference_limit>references.length)) fail('reference_limit exceeds declared ports');
  if (version===2 && (typeof bindings.reference_label!=='string' || !bindings.reference_label.includes('{index}'))) fail('reference_label must contain {index}');
  return {version,...(version===2?{adapter:kind,reference_limit:bindings.reference_limit,reference_label:bindings.reference_label,label:bindings.label ?? 'Image generator'}:{}),output:[String(image[0]),image[1]],bindings:{
    prompt:resolve(bindings.prompt,'prompt'),instruction:resolve(bindings.instruction,'instruction'),
    seed:resolve(bindings.seed,'seed'),
    size:{width:list(bindings.size?.width,'size.width'),height:list(bindings.size?.height,'size.height')},
    references,...(bindings.conditioning?{conditioning:resolve(bindings.conditioning,'conditioning',true)}:version===1?{conditioning:resolve(bindings.conditioning,'conditioning',true)}:{}),
    ...(bindings.negative?{negative:resolve(bindings.negative,'negative')}:{}),
  }};
}


// The names a connected image workflow gives its inputs are its contract: no recipe node and no written bindings.
// Text the workflow adds to every prompt stays inside it: the Studio's own instruction field is already part of the prompt it sends.
const CONTROL_NAMES = {prompt:['prompt','positive_prompt'], negative:['negative','negative_prompt'], seed:['seed','noise_seed'],
  width:['width'], height:['height']};
const REFERENCE_LABELS = [[['TextEncodeQwenImage21'],'<image{index}>'],
  [['PH3ImageConditioning','MiniMaxH3ImageConditioning','H3C_PH3ImageStill','H3C_MiniMaxH3ImageStill'],'<Picture {index}>']];
export const DEFAULT_REFERENCE_LABEL = 'image {index}';

// still_image takes the IMAGE output of a native subgraph, or of one node that has its own prompt and seed inputs,
// optionally routed through switches, combo selectors, reroutes, or post-processing nodes.
export function captureWorkflow({workflow, output}, timelineId) {
  const fail = message => {throw new Error(`Still workflow: ${message}`);};
  let image = output?.[String(timelineId)]?.inputs?.still_image;
  if (image == null) return null;
  if (!isLink(image) || !output[image[0]]) fail('the image output is missing or muted');
  const switchedAtTimeline = SWITCH_TYPES.has(output[image[0]]?.class_type);
  image = resolveSwitchLink(output, image, fail);
  if (!isLink(image) || !output[image[0]]) fail(switchedAtTimeline ? 'the selected switch branch is not connected or muted' : 'the image output is missing or muted');
  const definitions = new Map((workflow.definitions?.subgraphs ?? []).map(g=>[g.id,g]));
  const wires = graph => (graph?.links ?? []).map(l=>Array.isArray(l)?{id:l[0],origin_id:l[1],origin_slot:l[2],target_id:l[3],target_slot:l[4]}:l);
  const nonEmpty = value => typeof value==='string' && value.trim() ? value.trim() : null;
  const locate = path => {
    let graph = workflow, node;
    for (let i=0;i<path.length;i++) {
      node = graph?.nodes?.find(n=>String(n.id)===String(path[i]));
      if (!node) return null;
      if (node.mode===2 || node.mode===4) return {node, graph, muted:true};
      if (i < path.length-1) graph = definitions.get(node.type);
    }
    return {node, graph, muted:false};
  };
  const timelinePath = String(timelineId).split(':');
  const timelineLoc = locate(timelinePath);
  const timeline = timelineLoc && !timelineLoc.muted ? timelineLoc.node : null;
  const timelineGraphPath = timelinePath.slice(0,-1);
  // Every inner input one subgraph input reaches, through nested subgraphs, reroutes, wireless Get/Set, and bypassed nodes.
  function targets(graph, prefix, slot) {
    const graphWires = wires(graph), seen = new Set(), out = [];
    const pushTarget = (nodeId, inputName) => {
      if (!inputName || !output[nodeId]) return;
      if (!out.some(t => t.node===nodeId && t.input===inputName)) out.push({node:nodeId, input:inputName});
    };
    const followFrom = (originId, originSlot) => {
      const key = `${originId}:${originSlot}`;
      if (seen.has(key)) return;
      seen.add(key);
      for (const l of graphWires) {
        if (String(l.origin_id)!==String(originId) || l.origin_slot!==originSlot) continue;
        const node = graph.nodes?.find(n=>String(n.id)===String(l.target_id));
        if (!node || node.mode===2) continue;
        if (isRerouteType(node.type)) { followFrom(node.id, 0); continue; }
        if (node.type==='SetNode') {
          const varName = node.widgets_values?.[0];
          if (varName != null) {
            for (const getter of graph.nodes ?? []) {
              if (getter.type==='GetNode' && getter.mode!==2 && getter.widgets_values?.[0]===varName) followFrom(getter.id, 0);
            }
          }
          continue;
        }
        if (node.mode===4) {
          const inType = node.inputs?.[l.target_slot]?.type;
          const outIdx = (node.outputs ?? []).findIndex(o => o.type===inType || o.type==='*' || inType==='*');
          followFrom(node.id, outIdx>=0 ? outIdx : 0);
          continue;
        }
        const inner = definitions.get(node.type), id = [...prefix, String(l.target_id)];
        if (inner) {
          for (const t of targets(inner, id, l.target_slot)) pushTarget(t.node, t.input);
          continue;
        }
        const name = node.inputs?.[l.target_slot]?.name;
        pushTarget(id.join(':'), name);
      }
    };
    followFrom(graph.inputNode?.id, slot);
    return out;
  }
  const inspectCandidate = (path, generator) => {
    const definition = definitions.get(generator.type);
    const nodeId = path.join(':');
    const instanceInputs = generator.inputs ?? [];
    const ports = definition
      ? (definition.inputs ?? []).map((input, slot) => {
          const inst = instanceInputs.find(item => item.name===input.name)
            ?? (instanceInputs.length===(definition.inputs?.length ?? 0) ? instanceInputs[slot] : null);
          const display = nonEmpty(inst?.label) ?? nonEmpty(input.label) ?? nonEmpty(inst?.localized_name) ?? nonEmpty(input.localized_name) ?? nonEmpty(input.name) ?? '';
          return {name:input.name, display, type:input.type ?? inst?.type, to:targets(definition, path, slot)};
        })
      : [...new Map([...Object.keys(output[nodeId]?.inputs ?? {}).map(name=>[name,{name}]),
          ...instanceInputs.map(input=>[input.name,input])]).values()]
          .map(input => ({
            name:input.name,
            display:nonEmpty(input.label) ?? nonEmpty(input.localized_name) ?? nonEmpty(input.name) ?? '',
            type:input.type,
            to:[{node:nodeId, input:input.name}],
          }));
    const matchControl = (port, key, field) =>
      port.type!=='IMAGE' && CONTROL_NAMES[key].includes(String(port[field] ?? '').trim().toLowerCase()) && port.to.length;
    const named = key => ports.find(port => matchControl(port, key, 'display')) ?? ports.find(port => matchControl(port, key, 'name'));
    return {path, generator, definition, ports, named, promptPort:named('prompt'), seedPort:named('seed')};
  };
  const recipeOutput = [image[0], image[1]];
  let cursor = image, stepped = false, matched = null, bestPartial = null, firstCandidate = null;
  const visited = new Set();
  while (isLink(cursor) && output[cursor[0]]) {
    if (stepped) {
      cursor = resolveSwitchLink(output, cursor, fail);
      if (!isLink(cursor) || !output[cursor[0]]) break;
    }
    if (visited.has(cursor[0])) break;
    visited.add(cursor[0]);
    const segments = cursor[0].split(':');
    for (let i=1;i<=segments.length;i++) {
      if (locate(segments.slice(0,i))?.muted) fail('the image output is missing or muted');
    }
    let common = 0;
    while (common < timelineGraphPath.length && common < segments.length-1 && timelineGraphPath[common]===segments[common]) common++;
    const outerLoc = locate(segments.slice(0, common+1));
    if (!outerLoc) {
      if (!stepped) fail('the image output is missing or muted');
      break;
    }
    let partialHere = false;
    for (let len=common+1;len<=segments.length;len++) {
      const candidatePath = segments.slice(0, len);
      const loc = locate(candidatePath);
      if (!loc) continue;
      const cand = inspectCandidate(candidatePath, loc.node);
      if (!firstCandidate) firstCandidate = cand;
      if (cand.promptPort && cand.seedPort) { matched = cand; break; }
      if (cand.promptPort || cand.seedPort) {
        partialHere = true;
        if (!bestPartial) bestPartial = cand;
      }
    }
    if (matched || partialHere) break;
    // Step upstream through a single-image post-processor (keeping recipeOutput at the post-processed output).
    const leaf = locate(segments)?.node;
    const apiInputs = output[cursor[0]]?.inputs ?? {};
    const imageInputs = (leaf?.inputs ?? []).filter(input =>
      (input.type==='IMAGE' || input.type==='*') && isLink(apiInputs[input.name]) && !!output[apiInputs[input.name][0]]);
    if (imageInputs.length!==1) break;
    cursor = apiInputs[imageInputs[0].name];
    stepped = true;
  }
  if (!matched) {
    const report = bestPartial ?? firstCandidate;
    if (!report) fail('the image output is missing or muted');
    const how = report.definition ? `Name an input of the "${report.definition.name ?? 'image'}" subgraph` : 'Select the image nodes, choose Convert to Subgraph, and name one of its inputs';
    if (!report.promptPort) fail(`there is no text input named prompt. ${how} "prompt".`);
    if (!report.seedPort) fail(`there is no number input named seed, so every candidate would be the same picture. ${how} "seed".`);
  }
  const {path, generator, definition, ports, named} = matched;
  const locator = to => to.length>1 ? {...to[0], more:to.slice(1)} : to[0];
  const references = ports.filter(port=>port.type==='IMAGE' && port.to.length).map(port=>locator(port.to));
  const scope = path.join(':'), classes = new Set(Object.entries(output).filter(([id])=>id===scope || id.startsWith(scope+':')).map(([,node])=>node.class_type));
  const chosen = timeline?.properties?.h3c_still_reference_label;
  if (chosen != null && (typeof chosen!=='string' || !chosen.includes('{index}'))) fail('the Timeline property h3c_still_reference_label must contain {index}');
  const reference_label = chosen ?? REFERENCE_LABELS.find(([names])=>names.some(name=>classes.has(name)))?.[1] ?? DEFAULT_REFERENCE_LABEL;
  const optional = key => named(key) ? {[key]:locator(named(key).to)} : {};
  return {version:2, adapter:'pixels', auto:true, reference_limit:references.length, reference_label,
    label:definition?.name ?? generator.title ?? generator.type, output:recipeOutput,
    bindings:{prompt:locator(named('prompt').to), seed:locator(named('seed').to), ...optional('negative'),
      size:{width:named('width')?.to ?? [], height:named('height')?.to ?? []}, references}};
}

// Root IDs are direct; shared nested definitions need an unambiguous current instance.
export function captureTimelineId(snapshot, nodeId, {root = false} = {}) {
  const local=String(nodeId),output=snapshot.output ?? {};
  if (root) {
    if (output[local]?.class_type!=='H3C_Timeline') throw new Error('Still Timeline instance is missing or muted.');
    return local;
  }
  const candidates=Object.keys(output).filter(id=>id.endsWith(':'+local)&&output[id]?.class_type==='H3C_Timeline');
  if (candidates.length!==1) throw new Error(`Still Timeline instance is ${candidates.length?'ambiguous across copied native groups':'missing or muted'}.`);
  return candidates[0];
}

export function captureStillBody(snapshot, timelineId, request) {
  return {...stillTimelineBody(snapshot,timelineId,request),
    workflow:{ui:cloneJSON(snapshot.workflow),api:cloneJSON(snapshot.output),timeline_node:timelineId}};
}

// The request with the Timeline's literal name, text and context frames, without a copy of the workflow.
export function stillTimelineBody(snapshot, timelineId, request) {
  const inputs=snapshot.output[timelineId].inputs;
  const scalar=name=>{
    const fail=()=>{throw new Error(`Still Timeline ${name} must use a literal value or a native primitive control with a literal value.`);};
    let value=inputs[name];
    if (Array.isArray(value)) {
      const producer=snapshot.output[value[0]];
      if (value.length!==2 || value[1]!==0 || !/^Primitive(Int|Float|Boolean|String|StringMultiline)$/.test(producer?.class_type ?? '')) fail();
      value=producer.inputs?.value;
    }
    if (value==null || typeof value==='object') fail();
    return value;
  };
  const settings={context_frames:scalar('context_frames')};
  return {...structuredClone(request),name:scalar('name'),timeline:scalar('timeline'),settings};
}

const sameTarget = (a,b) => a?.kind===b?.kind && a?.shot===b?.shot;

export class StillClient extends ImageJobClient {
  constructor({request,read,write,capture,context,owner}) {
    super({request,capture,context,owner,receipts:()=>read().still_requests??[],
      identify:prepared=>({box:prepared.request.box,target:structuredClone(prepared.request.target)})});
    Object.assign(this,{read,write});
  }
  async save(receipt,context=this.context?.(),options={}) {
    if(context!==this.context?.())throw Error("The generation changed while processing this still.");
    const state=structuredClone(this.read());
    const receipts=state.still_requests??=[];
    const index=receipts.findIndex(item=>item.request_id===receipt.request_id && item.prompt_id===receipt.prompt_id);
    if(index<0) receipts.push(structuredClone(receipt));
    else {
      receipts[index]={...receipts[index],...structuredClone(receipt)};
      if(!('error' in receipt)) delete receipts[index].error;
    }
    if(receipt.state==='complete') {
      const box=state.boxes.find(box=>box.id===receipt.box);
      if(box) {
        if (receipt.target?.kind === 'patch_frame') {
          const patch = (box.patches ?? []).find(item => item.id === receipt.target.patch);
          const file = receipt.images?.[0]?.file;
          if (patch && file) {
            const targetFrame = Number.isInteger(receipt.target?.frame)
              ? receipt.target.frame
              : (Number.isInteger(patch.guide_frame) ? patch.guide_frame : patch.in_frame);
            const clonedFile = structuredClone(file);
            if (Array.isArray(patch.keyframe_guides)) {
              const entry = patch.keyframe_guides.find(item => item && item.frame === targetFrame);
              if (entry) {
                entry.image = clonedFile;
              } else if (Number.isInteger(targetFrame) && targetFrame >= patch.in_frame && targetFrame < patch.out_frame) {
                patch.keyframe_guides.push({ frame: targetFrame, image: clonedFile, retouch_prompt: '' });
                patch.keyframe_guides.sort((a, b) => a.frame - b.frame);
              }
              if (patch.keyframe_guides.length > 0) {
                patch.guide_frame = patch.keyframe_guides[0].frame;
                patch.keyframe_image = patch.keyframe_guides[0].image ? structuredClone(patch.keyframe_guides[0].image) : null;
              }
            } else {
              patch.keyframe_guides = [{ frame: targetFrame, image: clonedFile, retouch_prompt: '' }];
              patch.guide_frame = targetFrame;
              patch.keyframe_image = structuredClone(file);
            }
          }
        } else {
          let preview=box.previews?.find(item=>sameTarget(item.target ?? (item.shot===1?{kind:'first'}:{kind:'shot',shot:item.shot}),receipt.target));
          if(!preview) (box.previews??=[]).push(preview={target:structuredClone(receipt.target),frame:receipt.provenance.frame});
          const images=preview.images??=[];
          for(const image of receipt.images??[]) if(!images.some(item=>item.prompt_id===image.prompt_id && item.batch_index===image.batch_index)) images.push(structuredClone(image));
        }
      }
    }
    await this.write(state,options);
    return receipt;
  }

}

export function isolateVideoPrompt(snapshot,timelineId,outputs) {
  const copy=cloneJSON(snapshot),graph=copy.output,keep=new Set();
  // Validation follows raw/lazy links too, so detach before walking dependencies.
  for(const node of Object.values(graph)) if(node.class_type==='H3C_Timeline') {delete node.inputs.still_recipe;delete node.inputs.still_image;}
  function visit(id) {
    if(keep.has(id)) return;
    if(!graph[id]) throw new Error(`Video input ${id} is missing.`);
    keep.add(id);
    for(const value of Object.values(graph[id].inputs??{})) if(Array.isArray(value)&&value.length===2&&typeof value[0]==='string'&&Number.isInteger(value[1])) visit(value[0]);
  }
  outputs.forEach(visit);
  if(!keep.has(timelineId)) throw new Error('No video output is connected to this Timeline.');
  for(const id of keep) {
    const node=graph[id];
    if(node.class_type!=='H3LabSaveSegment' || node.inputs.segment?.[0]!==timelineId) continue;
    const enabled=node.inputs.enabled;
    const operation=Array.isArray(enabled)&&enabled[1]===2?graph[enabled[0]]:null;
    if(enabled===false || (operation?.class_type==='H3LabOperation' && operation.inputs.operation!=='Generate next / selected'))
      throw new Error('Set the H3 Lab operation to "Generate next / selected" to save this clip in the Timeline.');
  }
  copy.output=Object.fromEntries(Object.entries(graph).filter(([id])=>keep.has(id)));
  return copy;
}

export function videoOutputs(snapshot,timelineId,definitions) {
  const graph=snapshot.output;
  function depends(id,seen=new Set()) {
    if(id===timelineId) return true;
    if(seen.has(id)) return false;seen.add(id);
    return Object.values(graph[id]?.inputs??{}).some(value=>Array.isArray(value)&&value.length===2&&typeof value[0]==='string'&&depends(value[0],seen));
  }
  return Object.keys(graph).filter(id=>definitions[graph[id].class_type]?.output_node && depends(id));
}

export function recipeControls(snapshot,recipe) {
  function value(locator,computed=false) {
    if(!locator)return undefined;
    let value=snapshot.output[locator.node].inputs[locator.input];
    const seen=new Set();
    while(Array.isArray(value)) {
      const node=snapshot.output[value[0]];
      if(value[1]!==0 || seen.has(value[0]) || !/^Primitive(Int|Float|Boolean|String|StringMultiline)$/.test(node?.class_type??'')) {
        if(computed)return undefined;
        throw new Error('Still controls must use native primitive values.');
      }
      seen.add(value[0]);
      value=node.inputs.value;
    }
    return value;
  }
  const additionalReferences=[],sceneMaps=[];
  if(recipe.adapter==='pixels') (recipe.bindings.references??[]).forEach((locator,index)=>{
    const link=snapshot.output[locator.node]?.inputs[locator.input];
    if(!(Array.isArray(link)&&link.length===2&&typeof link[0]==='string'&&Number.isInteger(link[1])&&link[1]>=0&&snapshot.output[link[0]]))return;
    (snapshot.output[link[0]].class_type==='H3C_SceneMap'&&link[1]===0?sceneMaps:additionalReferences).push(`@still${index+1}`);
  });
  return {instruction:String(value(recipe.bindings.instruction)??''),seed:value(recipe.bindings.seed,recipe.auto),...(recipe.version===2?{width:value(recipe.bindings.size.width.at(-1),true),height:value(recipe.bindings.size.height.at(-1),true),label:recipe.label??'Image generator',adapter:recipe.adapter??'h3',referenceLabel:recipe.reference_label}:{}),...(additionalReferences.length?{additionalReferences}:{}),...(sceneMaps.length?{sceneMaps}:{})};
}

// The wiring a compiled prompt follows, read from the live graph: serializing the workflow instead takes several ms on
// a large one, and the Studio asks on every redraw. nested: the graph holds a subgraph instance.
export function graphWiring(graph){
 const nodes=graph=>[...(graph?.nodes??graph?._nodes??[])];
 const links=graph=>[...(graph?.links?.values?.()??Object.values(graph?.links??{}))]
  .map(link=>Array.isArray(link)?link.slice(0,5):[link.id,link.origin_id,link.origin_slot,link.target_id,link.target_slot]);
 const ports=node=>[node.id,node.type,node.mode,node.inputs?.map(port=>port.link),node.outputs?.map(port=>port.links)];
 const groups=[...(graph?.subgraphs?.values?.()??[])],ids=new Set(groups.map(group=>group.id));
 return {nested:nodes(graph).some(node=>ids.has(node.type)),
  signature:JSON.stringify([graph?.id,nodes(graph).map(ports),links(graph),groups.map(group=>[group.id,nodes(group).map(ports),links(group)])])};
}

// Graph capability, including native nested instances after graphToPrompt compilation.
export function hasVideoOutput({output},timelineId){
 const depends=(id,seen=new Set())=>{
  if(String(id)===String(timelineId))return true;
  if(seen.has(id))return false;seen.add(id);
  return Object.values(output?.[id]?.inputs??{}).some(v=>Array.isArray(v)&&v.length===2&&typeof v[0]==='string'&&depends(v[0],seen));
 };
 return Object.entries(output??{}).some(([id,node])=>['H3C_SaveSegment','SaveVideo','VHS_VideoCombine','SaveAnimatedPNG','SaveAnimatedWEBP'].includes(node.class_type)&&depends(id));
}
