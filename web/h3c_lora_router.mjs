// Live LiteGraph detection and one-click wiring for H3C_ClipLoraRouter.
// Pure graph helpers kept in an ES module so they can be unit-tested in Node and shared by h3c_timeline.js.

const MODEL_CONSUMER_TYPES = new Set([
  'MiniMaxH3SigmaShift',
  'H3C_ContinuityProtection',
  'BasicGuider',
  'CFGGuider',
  'DualCFGGuider',
  'BasicScheduler',
  'KSampler',
  'KSamplerAdvanced',
  'SamplerCustom',
  'SamplerCustomAdvanced',
]);

function getLink(graph, id) {
  if (id == null || !graph?.links) return null;
  if (typeof graph.links.get === 'function') return graph.links.get(id) ?? null;
  return graph.links[id] ?? null;
}

function getNodes(graph) {
  return [...(graph?.nodes ?? graph?._nodes ?? [])];
}

function isActiveNode(node) {
  return Boolean(node) && node.mode !== 2 && node.mode !== 4;
}

function findInputSlot(node, name, fallback = -1) {
  const inputs = node?.inputs ?? [];
  const idx = inputs.findIndex((p) => p?.name === name);
  return idx >= 0 ? idx : fallback;
}

function findOutputSlot(node, name, fallback = -1) {
  const outputs = node?.outputs ?? [];
  const idx = outputs.findIndex((p) => p?.name === name);
  return idx >= 0 ? idx : fallback;
}

function findWidget(node, name) {
  return node?.widgets?.find((w) => w?.name === name) ?? null;
}

function readWidgetValue(node, name, fallbackIndex = -1) {
  const widget = findWidget(node, name);
  if (widget && widget.value !== undefined) return widget.value;
  if (node?.widgets_values_named && Object.prototype.hasOwnProperty.call(node.widgets_values_named, name)) {
    return node.widgets_values_named[name];
  }
  if (fallbackIndex >= 0 && Array.isArray(node?.widgets_values) && fallbackIndex < node.widgets_values.length) {
    return node.widgets_values[fallbackIndex];
  }
  return undefined;
}

function writeWidgetValue(node, name, value, fallbackIndex = -1) {
  if (value === undefined) return;
  const widget = findWidget(node, name);
  if (widget) {
    widget.value = value;
  } else if (fallbackIndex >= 0 && Array.isArray(node?.widgets_values)) {
    node.widgets_values[fallbackIndex] = value;
  }
  if (node?.widgets_values_named && typeof node.widgets_values_named === 'object') {
    node.widgets_values_named[name] = value;
  }
}

function ensureInputSlot(node, name, type) {
  let slot = findInputSlot(node, name, -1);
  if (slot >= 0) return slot;
  const widget = findWidget(node, name);
  if (widget && typeof node?.convertWidgetToInput === 'function') {
    node.convertWidgetToInput(widget);
    slot = findInputSlot(node, name, -1);
    if (slot >= 0) return slot;
  }
  if (typeof node?.addInput === 'function') {
    node.addInput(name, type, widget ? { widget: { name } } : undefined);
    slot = findInputSlot(node, name, -1);
  }
  return slot;
}

function isNestedTopology(graph, rootGraph) {
  if (!graph) return false;
  if (rootGraph && graph !== rootGraph) return true;
  const subgraphs = [...(rootGraph?.subgraphs?.values?.() ?? graph?.subgraphs?.values?.() ?? [])];
  if (!subgraphs.length) return false;
  const ids = new Set(subgraphs.map((g) => g.id));
  return getNodes(rootGraph ?? graph).some((n) => ids.has(n?.type));
}

function downstreamFrom(startNode) {
  const graph = startNode?.graph;
  const reached = new Set();
  if (!startNode || !graph) return reached;
  const pending = [startNode];
  while (pending.length) {
    const node = pending.pop();
    if (!node || reached.has(node) || node.mode === 2) continue;
    reached.add(node);
    for (const port of node.outputs ?? []) {
      for (const id of port?.links ?? []) {
        const link = getLink(graph, id);
        if (!link) continue;
        const target = graph.getNodeById?.(link.target_id);
        if (target) pending.push(target);
      }
    }
  }
  return reached;
}

function upstreamHasType(graph, startId, types, seen = new Set()) {
  if (startId == null || seen.has(startId)) return false;
  seen.add(startId);
  const node = graph?.getNodeById?.(startId);
  if (!node || node.mode === 2) return false;
  if (types.has(node.type) && node.mode !== 4) return true;
  for (const inp of node.inputs ?? []) {
    const link = getLink(graph, inp?.link);
    if (link && upstreamHasType(graph, link.origin_id, types, seen)) return true;
  }
  return false;
}

// Returns true when an active H3C_ClipLoraRouter is wired downstream of `timelineNode`
// with both its `segment` and `model` inputs connected and its `model` output feeding at least one node.
export function findClipLoraRouter(timelineNode) {
  const graph = timelineNode?.graph;
  if (!timelineNode || !graph) return false;
  const reached = downstreamFrom(timelineNode);
  for (const node of reached) {
    if (node.type !== 'H3C_ClipLoraRouter' || !isActiveNode(node)) continue;
    const modelInSlot = findInputSlot(node, 'model', 0);
    const segInSlot = findInputSlot(node, 'segment', 1);
    const modelOutSlot = findOutputSlot(node, 'model', 0);
    const hasModelIn = node.inputs?.[modelInSlot]?.link != null;
    const hasSegIn = node.inputs?.[segInSlot]?.link != null;
    const hasModelOut = (node.outputs?.[modelOutSlot]?.links?.length ?? 0) > 0;
    if (hasModelIn && hasSegIn && hasModelOut) return true;
  }
  return false;
}

// Compiled-prompt check for nested subgraph topologies (mirroring hasVideoOutput in h3c_stills.mjs).
export function compiledClipLoraRouter({ output } = {}, timelineId) {
  if (!output || timelineId == null) return false;
  const depends = (id, seen = new Set()) => {
    if (String(id) === String(timelineId)) return true;
    if (seen.has(id)) return false;
    seen.add(id);
    return Object.values(output?.[id]?.inputs ?? {}).some(
      (v) => Array.isArray(v) && v.length === 2 && typeof v[0] === 'string' && depends(v[0], seen),
    );
  };
  const consumedIds = new Set();
  for (const node of Object.values(output)) {
    for (const v of Object.values(node?.inputs ?? {})) {
      if (Array.isArray(v) && v.length === 2 && typeof v[0] === 'string') consumedIds.add(v[0]);
    }
  }
  return Object.entries(output).some(([id, node]) => (
    node?.class_type === 'H3C_ClipLoraRouter'
    && consumedIds.has(id)
    && Array.isArray(node?.inputs?.model)
    && depends(id)
  ));
}

function connectNodes(srcNode, srcSlot, dstNode, dstSlot) {
  if (!srcNode || !dstNode || srcSlot < 0 || dstSlot < 0) return false;
  if (typeof srcNode.connect === 'function') {
    srcNode.connect(srcSlot, dstNode, dstSlot);
    return true;
  }
  return false;
}

function placeBesideTimeline(router, timelineNode) {
  const tx = Number(timelineNode?.pos?.[0] ?? 0);
  const ty = Number(timelineNode?.pos?.[1] ?? 0);
  const tw = Number(timelineNode?.size?.[0] ?? 420);
  router.pos = [Math.round(tx + tw + 60), Math.round(ty)];
}

// Splices an H3C_ClipLoraRouter into the active video model chain with Undo support.
// Falls back safely on nested/ambiguous graphs by placing the router beside H3C_Timeline with `segment` connected.
export function wireClipLoraRouterGraph(timelineNode, {
  graph = timelineNode?.graph,
  rootGraph = graph,
  createNode = () => globalThis.LiteGraph?.createNode?.('H3C_ClipLoraRouter'),
  undoStep = null,
  notify = null,
} = {}) {
  if (!timelineNode || !graph) {
    return { ok: false, wired: false, reason: 'no_graph', message: 'Timeline graph is unavailable.' };
  }
  if (findClipLoraRouter(timelineNode)) {
    return { ok: true, wired: true, alreadyConnected: true };
  }

  const segOutSlot = findOutputSlot(timelineNode, 'segment', 3);
  if (segOutSlot < 0) {
    return { ok: false, wired: false, reason: 'no_segment_output', message: 'Timeline node has no segment output.' };
  }

  const nested = isNestedTopology(graph, rootGraph);
  const allNodes = getNodes(graph);
  const downstream = downstreamFrom(timelineNode);

  // 1. Check for a single active H3C_ContinuationModel fed by this H3C_Timeline.
  const contNodes = nested ? [] : allNodes.filter(
    (n) => n.type === 'H3C_ContinuationModel' && isActiveNode(n) && downstream.has(n),
  );

  // 2. Otherwise find candidate model consumers mirroring profiles.py tiering.
  let splicePlan = null;
  if (!nested && contNodes.length === 1) {
    const cont = contNodes[0];
    const mIn = getLink(graph, cont.inputs?.[findInputSlot(cont, 'model', 0)]?.link);
    const cIn = getLink(graph, cont.inputs?.[findInputSlot(cont, 'continuation_model', 1)]?.link);
    const seamStrengthSlot = findInputSlot(cont, 'seam_lora_strength', -1);
    const seamScopedSlot = findInputSlot(cont, 'seam_lora_scoped', -1);
    const seamStrengthIn = seamStrengthSlot >= 0 ? getLink(graph, cont.inputs?.[seamStrengthSlot]?.link) : null;
    const seamScopedIn = seamScopedSlot >= 0 ? getLink(graph, cont.inputs?.[seamScopedSlot]?.link) : null;
    const contOutSlot = findOutputSlot(cont, 'model', 0);
    const outLinks = [...(cont.outputs?.[contOutSlot]?.links ?? [])]
      .map((id) => getLink(graph, id))
      .filter(Boolean);
    if (mIn && outLinks.length > 0) {
      splicePlan = {
        kind: 'continuation',
        contNode: cont,
        modelSrc: { node: graph.getNodeById(mIn.origin_id), slot: mIn.origin_slot },
        contModelSrc: cIn ? { node: graph.getNodeById(cIn.origin_id), slot: cIn.origin_slot } : null,
        seamLora: [
          {
            name: 'seam_lora_strength',
            type: 'FLOAT',
            widgetIndex: 0,
            value: readWidgetValue(cont, 'seam_lora_strength', 0),
            src: seamStrengthIn ? { node: graph.getNodeById(seamStrengthIn.origin_id), slot: seamStrengthIn.origin_slot } : null,
          },
          {
            name: 'seam_lora_scoped',
            type: 'BOOLEAN',
            widgetIndex: 1,
            value: readWidgetValue(cont, 'seam_lora_scoped', 1),
            src: seamScopedIn ? { node: graph.getNodeById(seamScopedIn.origin_id), slot: seamScopedIn.origin_slot } : null,
          },
        ],
        targets: outLinks.map((l) => ({ node: graph.getNodeById(l.target_id), slot: l.target_slot })).filter((t) => t.node),
        anchorPos: cont.pos ? [Math.round(cont.pos[0] + 40), Math.round(cont.pos[1] + 90)] : null,
      };
    }
  } else if (!nested && contNodes.length === 0) {
    const candidates = [];
    for (const node of allNodes) {
      if (!isActiveNode(node) || !MODEL_CONSUMER_TYPES.has(node.type)) continue;
      const modelSlot = findInputSlot(node, 'model', -1);
      if (modelSlot < 0) continue;
      const link = getLink(graph, node.inputs?.[modelSlot]?.link);
      if (!link) continue;
      const srcNode = graph.getNodeById?.(link.origin_id);
      if (!srcNode) continue;

      let tier = 4;
      if (node.type === 'MiniMaxH3SigmaShift') {
        tier = 0;
      } else if (upstreamHasType(graph, link.origin_id, new Set(['H3C_ContinuationModel', 'H3C_ClipLoraRouter']))) {
        tier = 1;
      } else if (downstream.has(node)) {
        tier = 2;
      } else {
        const nodeDown = downstreamFrom(node);
        if ([...nodeDown].some((d) => d !== node && downstream.has(d))) tier = 3;
      }
      candidates.push({
        tier,
        node,
        modelSlot,
        srcKey: `${link.origin_id}:${link.origin_slot}`,
        srcNode,
        srcSlot: link.origin_slot,
      });
    }

    if (candidates.length > 0) {
      const bestTier = Math.min(...candidates.map((c) => c.tier));
      const bestAtTier = candidates.filter((c) => c.tier === bestTier);
      const uniqueSources = new Set(bestAtTier.map((c) => c.srcKey));
      if (uniqueSources.size === 1) {
        const [sourceKey] = uniqueSources;
        const first = bestAtTier[0];
        const consumers = candidates.filter((c) => c.srcKey === sourceKey && (bestTier === 4 || c.tier < 4));
        const sx = Number(first.srcNode.pos?.[0] ?? 0);
        const sy = Number(first.srcNode.pos?.[1] ?? 0);
        const cx = Number(first.node.pos?.[0] ?? sx + 360);
        const cy = Number(first.node.pos?.[1] ?? sy);
        splicePlan = {
          kind: 'single',
          modelSrc: { node: first.srcNode, slot: first.srcSlot },
          contModelSrc: null,
          targets: consumers.map((c) => ({ node: c.node, slot: c.modelSlot })),
          anchorPos: [Math.round((sx + cx) / 2), Math.round((sy + cy) / 2)],
        };
      }
    }
  }

  const router = createNode();
  if (!router) {
    return {
      ok: false,
      wired: false,
      reason: 'create_failed',
      message: 'Could not create H3C_ClipLoraRouter node. Ensure the H3 Continuity extension is loaded.',
    };
  }

  undoStep?.();
  try {
    if (splicePlan?.anchorPos) {
      router.pos = splicePlan.anchorPos;
    } else {
      placeBesideTimeline(router, timelineNode);
    }
    graph.add(router);

    const routerModelIn = findInputSlot(router, 'model', 0);
    const routerSegIn = findInputSlot(router, 'segment', 1);
    const routerClipIn = findInputSlot(router, 'clip', 2);
    const routerContIn = findInputSlot(router, 'continuation_model', 3);
    const routerModelOut = findOutputSlot(router, 'model', 0);
    const routerClipOut = findOutputSlot(router, 'clip', 1);

    connectNodes(timelineNode, segOutSlot, router, routerSegIn);

    if (splicePlan) {
      connectNodes(splicePlan.modelSrc.node, splicePlan.modelSrc.slot, router, routerModelIn);
      if (splicePlan.contModelSrc?.node) {
        connectNodes(splicePlan.contModelSrc.node, splicePlan.contModelSrc.slot, router, routerContIn);
      }
      for (const setting of splicePlan.seamLora ?? []) {
        writeWidgetValue(router, setting.name, setting.value, setting.widgetIndex);
        if (setting.src?.node) {
          const targetSlot = ensureInputSlot(router, setting.name, setting.type);
          if (targetSlot >= 0) {
            connectNodes(setting.src.node, setting.src.slot, router, targetSlot);
          }
        }
      }
      for (const target of splicePlan.targets) {
        connectNodes(router, routerModelOut, target.node, target.slot);
      }

      // Optional CLIP splice: only wire downstream CLIP consumers (never H3C_Timeline itself, to avoid cycles).
      const tlClipSlot = findInputSlot(timelineNode, 'clip', -1);
      const tlClipLink = tlClipSlot >= 0 ? getLink(graph, timelineNode.inputs?.[tlClipSlot]?.link) : null;
      if (tlClipLink && routerClipIn >= 0 && routerClipOut >= 0) {
        const clipSrc = graph.getNodeById?.(tlClipLink.origin_id);
        const clipConsumers = [];
        for (const node of downstream) {
          if (node === timelineNode || node === router || !isActiveNode(node)) continue;
          const cSlot = findInputSlot(node, 'clip', -1);
          if (cSlot < 0) continue;
          const cLink = getLink(graph, node.inputs?.[cSlot]?.link);
          if (cLink && cLink.origin_id === tlClipLink.origin_id && cLink.origin_slot === tlClipLink.origin_slot) {
            clipConsumers.push({ node, slot: cSlot });
          }
        }
        if (clipSrc && clipConsumers.length > 0) {
          connectNodes(clipSrc, tlClipLink.origin_slot, router, routerClipIn);
          for (const target of clipConsumers) {
            connectNodes(router, routerClipOut, target.node, target.slot);
          }
        }
      }

      graph.setDirtyCanvas?.(true, true);
      undoStep?.();
      return {
        ok: true,
        wired: true,
        fallback: false,
        router,
        message: 'Inserted and wired H3 Clip LoRA Router into the active model chain.',
      };
    }

    // Safe fallback: router is placed beside H3C_Timeline with `segment` connected.
    graph.setDirtyCanvas?.(true, true);
    undoStep?.();
    const detail = nested
      ? 'Placed H3 Clip LoRA Router beside Timeline (subgraph detected). Connect your video model link through its model input and output.'
      : 'Placed H3 Clip LoRA Router beside Timeline. Connect your video model link through its model input and output.';
    notify?.({ severity: 'info', summary: 'H3 Clip LoRA Router', detail, life: 6000 });
    return {
      ok: true,
      wired: false,
      fallback: true,
      router,
      message: detail,
    };
  } catch (error) {
    undoStep?.();
    return {
      ok: false,
      wired: false,
      reason: 'exception',
      message: error?.message || 'Could not wire H3 Clip LoRA Router.',
    };
  }
}
