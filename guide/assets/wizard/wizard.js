const TABS = [
  { id: 'guided', label: 'Guided Path' },
  { id: 'nodes', label: 'Custom Nodes' },
  { id: 'matrix', label: 'Views, Joins & Memory' },
  { id: 'mcp', label: 'MCP & Automation' },
];

const NODE_MAP_CACHE = new Map();

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') node.className = v;
    else if (k === 'text') node.textContent = String(v);
    else if (k.startsWith('on') && typeof v === 'function') {
      node.addEventListener(k.slice(2).toLowerCase(), v);
    } else if (k === 'checked') {
      node.checked = Boolean(v);
    } else {
      node.setAttribute(k, v === true ? '' : String(v));
    }
  }
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === undefined || child === null || child === false) continue;
    if (typeof child === 'string' || typeof child === 'number') {
      node.appendChild(document.createTextNode(String(child)));
    } else {
      node.appendChild(child);
    }
  }
  return node;
}

function parseHashState(catalog) {
  const raw = window.location.hash.startsWith('#') ? window.location.hash.slice(1) : window.location.hash;
  const params = new URLSearchParams(raw);
  const validTabs = new Set(TABS.map((t) => t.id));
  const validGoals = new Set(catalog.guided.goals.map((g) => g.id));
  const validIfaces = new Set(catalog.guided.interfaces.map((i) => i.id));
  const validAddons = new Set(catalog.guided.addons.map((a) => a.id));
  const validStages = new Set(catalog.stages.map((s) => s.id));
  const validNodes = new Set(catalog.nodes.map((n) => n.id));
  const validScenarios = new Set(catalog.matrix.scenarios.map((s) => s.id));
  const validClients = new Set(catalog.mcp.clients.map((c) => c.id));
  const validCats = new Set(['all', ...catalog.tool_categories.map((c) => c.id)]);
  const validTools = new Set(catalog.tools.map((t) => t.name));

  const tab = validTabs.has(params.get('tab')) ? params.get('tab') : 'guided';
  const stepNum = Number(params.get('step'));
  const step = stepNum >= 1 && stepNum <= 3 ? stepNum : 1;
  const goal = validGoals.has(params.get('goal')) ? params.get('goal') : catalog.guided.goals[0].id;
  const goalObj = catalog.guided.goals.find((g) => g.id === goal) || catalog.guided.goals[0];
  const iface = validIfaces.has(params.get('iface')) ? params.get('iface') : goalObj.recommended_view;
  const addonsRaw = (params.get('addons') || '').split(',').filter((a) => validAddons.has(a));
  const stage = validStages.has(params.get('stage')) ? params.get('stage') : 'all';
  const node = validNodes.has(params.get('node')) ? params.get('node') : 'H3C_Timeline';
  const nq = params.get('nq') || '';
  const scenario = validScenarios.has(params.get('scenario')) ? params.get('scenario') : '';
  const client = validClients.has(params.get('client')) ? params.get('client') : 'codex';
  const cat = validCats.has(params.get('cat')) ? params.get('cat') : 'all';
  const access = ['all', 'ro', 'rw'].includes(params.get('access')) ? params.get('access') : 'all';
  const tq = params.get('tq') || '';
  const tool = validTools.has(params.get('tool')) ? params.get('tool') : 'h3_capabilities';

  return {
    tab,
    step,
    goal,
    iface,
    addons: addonsRaw,
    stage,
    node,
    nq,
    scenario,
    client,
    cat,
    access,
    tq,
    tool,
    studioUrl: 'http://127.0.0.1:8188',
    checkoutPath: 'C:\\AI Tools\\Continuity Studio',
    workspaceRoot: 'C:\\My Projects',
    useToken: false,
  };
}

function writeHashState(state) {
  const params = new URLSearchParams();
  params.set('tab', state.tab);
  if (state.tab === 'guided') {
    params.set('step', String(state.step));
    params.set('goal', state.goal);
    params.set('iface', state.iface);
    if (state.addons.length) params.set('addons', state.addons.join(','));
  } else if (state.tab === 'nodes') {
    if (state.stage !== 'all') params.set('stage', state.stage);
    params.set('node', state.node);
    if (state.nq) params.set('nq', state.nq);
  } else if (state.tab === 'matrix') {
    if (state.scenario) params.set('scenario', state.scenario);
  } else if (state.tab === 'mcp') {
    params.set('client', state.client);
    if (state.cat !== 'all') params.set('cat', state.cat);
    if (state.access !== 'all') params.set('access', state.access);
    if (state.tq) params.set('tq', state.tq);
    params.set('tool', state.tool);
  }
  const nextHash = '#' + params.toString();
  if (window.location.hash !== nextHash) {
    history.replaceState(null, '', nextHash);
  }
}

async function copyText(text, btn) {
  const original = btn.textContent;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = el('textarea', { style: 'position:fixed;opacity:0' });
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    }
    btn.textContent = 'Copied';
  } catch {
    btn.textContent = 'Select & copy';
  }
  setTimeout(() => {
    btn.textContent = original;
  }, 1400);
}

function uniqueOrdered(list) {
  const seen = new Set();
  const out = [];
  for (const item of list) {
    if (!seen.has(item)) {
      seen.add(item);
      out.push(item);
    }
  }
  return out;
}

function buildClientSnippet(state) {
  const url = (state.studioUrl || 'http://127.0.0.1:8188').trim();
  const repo = (state.checkoutPath || 'C:\\AI Tools\\Continuity Studio').trim();
  const ws = (state.workspaceRoot || 'C:\\My Projects').trim();
  const mcpProject = repo.endsWith('\\') || repo.endsWith('/') ? `${repo}mcp_adapter` : `${repo}\\mcp_adapter`;
  const tokenFlag = state.useToken ? ' --token-env H3C_STUDIO_TOKEN' : '';

  if (state.client === 'codex') {
    const cmd = `codex mcp add h3-continuity -- uv run --project "${mcpProject}" h3c-mcp --studio-url ${url} --workspace-root "${ws}"${tokenFlag}`;
    if (!state.useToken) return { label: 'PowerShell / Terminal', code: cmd };
    return {
      label: 'Codex CLI + config.toml env forwarding',
      code: `${cmd}\n\n# In ~/.codex/config.toml to forward the token cleanly:\n[mcp_servers.h3-continuity]\nenv_vars = ["H3C_STUDIO_TOKEN"]\nstartup_timeout_sec = 30`,
    };
  }

  if (state.client === 'claude') {
    const cmd = `claude mcp add --transport stdio h3-continuity -- uv run --project "${mcpProject}" h3c-mcp --studio-url ${url} --workspace-root "${ws}"${tokenFlag}`;
    if (!state.useToken) return { label: 'PowerShell / Terminal', code: cmd };
    const mcpJson = JSON.stringify({
      mcpServers: {
        'h3-continuity': {
          type: 'stdio',
          command: 'uv',
          args: ['run', '--project', mcpProject, 'h3c-mcp', '--studio-url', url, '--workspace-root', ws, '--token-env', 'H3C_STUDIO_TOKEN'],
          env: { H3C_STUDIO_TOKEN: '${H3C_STUDIO_TOKEN}' },
        },
      },
    }, null, 2);
    return { label: 'Claude Code CLI + .mcp.json', code: `${cmd}\n\n# Or project .mcp.json:\n${mcpJson}` };
  }

  if (state.client === 'antigravity') {
    const args = ['run', '--no-progress', '--quiet', '--project', mcpProject, 'h3c-mcp', '--studio-url', url, '--workspace-root', ws];
    if (state.useToken) args.push('--token-env', 'H3C_STUDIO_TOKEN');
    const cfg = {
      mcpServers: {
        'h3-continuity': {
          command: 'uv',
          args,
          env: { H3C_STUDIO_URL: url },
        },
      },
    };
    return { label: '~/.gemini/config/mcp_config.json', code: JSON.stringify(cfg, null, 2) };
  }

  return {
    label: 'Readiness check & single-shot --call',
    code: `uv run --project "${mcpProject}" h3c-mcp --studio-url ${url} --workspace-root "${ws}"${tokenFlag} --check\n\n'{"kind":"native"}' | uv run --project "${mcpProject}" h3c-mcp --studio-url ${url}${tokenFlag} --call h3_list_projects --arguments -`,
  };
}

function buildToolCliExample(tool, state) {
  const url = (state.studioUrl || 'http://127.0.0.1:8188').trim();
  const repo = (state.checkoutPath || 'C:\\AI Tools\\Continuity Studio').trim();
  const mcpProject = repo.endsWith('\\') || repo.endsWith('/') ? `${repo}mcp_adapter` : `${repo}\\mcp_adapter`;
  const sampleArgs = {};
  for (const p of tool.parameters.slice(0, 3)) {
    if (p === 'target') sampleArgs.target = { kind: 'native', project_id: '<id>', timeline_node: '<node>' };
    else if (p === 'kind') sampleArgs.kind = 'native';
    else if (p === 'uri') sampleArgs.uri = 'skill://h3-continuity-video/SKILL.md';
    else if (p === 'node') sampleArgs.node = 'H3C_Timeline';
    else if (p === 'project_id') sampleArgs.project_id = '<id>';
    else if (p === 'expected_revision') sampleArgs.expected_revision = '<rev>';
    else sampleArgs[p] = `<${p}>`;
  }
  const argJson = JSON.stringify(sampleArgs);
  return `'${argJson}' | uv run --project "${mcpProject}" h3c-mcp --studio-url ${url} --call ${tool.name} --arguments -`;
}

function escapeAttrValue(val) {
  return String(val).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
}

function escapeCssId(id) {
  if (typeof CSS !== 'undefined' && typeof CSS.escape === 'function') {
    return CSS.escape(String(id));
  }
  return String(id).replace(/([^\w-])/g, '\\$1');
}

function captureFocusSelector(root) {
  const active = document.activeElement;
  if (!active || active === document.body || !root.contains(active)) {
    return null;
  }
  if (active.id) {
    return `#${escapeCssId(active.id)}`;
  }
  const dataAttrs = [
    'data-step',
    'data-goal-id',
    'data-iface-id',
    'data-addon-id',
    'data-wizard-prev',
    'data-wizard-reset',
    'data-wizard-next',
    'data-compare-views',
    'data-stage',
    'data-node-id',
    'data-clear-scenario',
    'data-scenario-id',
    'data-client-id',
    'data-access',
    'data-cat',
    'data-tool-name',
  ];
  for (const attr of dataAttrs) {
    if (active.hasAttribute(attr)) {
      return `[${attr}="${escapeAttrValue(active.getAttribute(attr))}"]`;
    }
  }
  if (active.hasAttribute('aria-label')) {
    return `${active.tagName.toLowerCase()}[aria-label="${escapeAttrValue(active.getAttribute('aria-label'))}"]`;
  }
  return null;
}

function renderWizard(root, catalog) {
  for (const n of catalog.nodes) NODE_MAP_CACHE.set(n.id, n);
  let state = parseHashState(catalog);

  function goToNode(nodeId) {
    state.tab = 'nodes';
    state.node = nodeId;
    state.stage = 'all';
    state.nq = '';
    update({ preserveFocusSelector: `[data-node-id="${escapeAttrValue(nodeId)}"]` });
  }

  function goToTool(toolName) {
    state.tab = 'mcp';
    state.tool = toolName;
    state.cat = 'all';
    state.access = 'all';
    state.tq = '';
    update({ preserveFocusSelector: `[data-tool-name="${escapeAttrValue(toolName)}"]` });
  }

  function renderGuidedTab() {
    const goal = catalog.guided.goals.find((g) => g.id === state.goal) || catalog.guided.goals[0];
    const iface = catalog.guided.interfaces.find((i) => i.id === state.iface) || catalog.guided.interfaces[0];
    const activeAddons = catalog.guided.addons.filter((a) => state.addons.includes(a.id));

    const stepsBar = el('div', { class: 'h3w-steps', role: 'navigation', 'aria-label': 'Wizard steps' }, [
      el('button', {
        type: 'button',
        class: 'h3w-step-btn',
        'data-step': '1',
        'aria-current': state.step === 1 ? 'step' : undefined,
        onClick: () => { state.step = 1; update(); },
      }, [el('span', { class: 'h3w-step-num', text: '1' }), 'Project goal']),
      el('button', {
        type: 'button',
        class: 'h3w-step-btn',
        'data-step': '2',
        'aria-current': state.step === 2 ? 'step' : undefined,
        onClick: () => { state.step = 2; update(); },
      }, [el('span', { class: 'h3w-step-num', text: '2' }), 'Interface']),
      el('button', {
        type: 'button',
        class: 'h3w-step-btn',
        'data-step': '3',
        'aria-current': state.step === 3 ? 'step' : undefined,
        onClick: () => { state.step = 3; update(); },
      }, [el('span', { class: 'h3w-step-num', text: '3' }), 'Optional add-ons']),
    ]);

    let stepContent;
    if (state.step === 1) {
      stepContent = el('div', {}, [
        el('div', { class: 'h3w-section-head' }, [
          el('h2', { text: 'What are you building?' }),
          el('span', { class: 'h3w-muted h3w-mono', text: 'Step 1 of 3' }),
        ]),
        el('div', { class: 'h3w-choice-list' }, catalog.guided.goals.map((g) =>
          el('button', {
            type: 'button',
            class: 'h3w-choice',
            'data-goal-id': g.id,
            'aria-pressed': g.id === state.goal ? 'true' : 'false',
            onClick: () => {
              state.goal = g.id;
              state.iface = g.recommended_view;
              update();
            },
          }, [
            el('div', { class: 'h3w-choice-title' }, [
              el('span', { text: g.title }),
              g.id === state.goal ? el('span', { class: 'h3w-badge h3w-badge--accent', text: 'Selected' }) : null,
            ]),
            el('div', { class: 'h3w-choice-desc', text: g.subtitle }),
          ])
        )),
      ]);
    } else if (state.step === 2) {
      stepContent = el('div', {}, [
        el('div', { class: 'h3w-section-head' }, [
          el('h2', { text: 'Choose your preferred interface' }),
          el('span', { class: 'h3w-muted h3w-mono', text: 'Step 2 of 3' }),
        ]),
        el('div', { class: 'h3w-choice-list' }, catalog.guided.interfaces.map((i) => {
          const isRec = i.id === goal.recommended_view;
          return el('button', {
            type: 'button',
            class: 'h3w-choice',
            'data-iface-id': i.id,
            'aria-pressed': i.id === state.iface ? 'true' : 'false',
            onClick: () => {
              state.iface = i.id;
              update();
            },
          }, [
            el('div', { class: 'h3w-choice-title' }, [
              el('span', { text: i.title }),
              isRec ? el('span', { class: 'h3w-badge h3w-badge--ok', text: 'Recommended for goal' }) : null,
            ]),
            el('div', { class: 'h3w-choice-desc', text: `${i.summary} Best for: ${i.best_for}` }),
          ]);
        })),
      ]);
    } else {
      stepContent = el('div', {}, [
        el('div', { class: 'h3w-section-head' }, [
          el('h2', { text: 'Optional add-ons and passes' }),
          el('span', { class: 'h3w-muted h3w-mono', text: 'Step 3 of 3' }),
        ]),
        el('div', { class: 'h3w-choice-list' }, catalog.guided.addons.map((a) => {
          const active = state.addons.includes(a.id);
          return el('button', {
            type: 'button',
            class: 'h3w-choice',
            'data-addon-id': a.id,
            'aria-pressed': active ? 'true' : 'false',
            onClick: () => {
              if (active) state.addons = state.addons.filter((x) => x !== a.id);
              else state.addons = [...state.addons, a.id];
              update();
            },
          }, [
            el('div', { class: 'h3w-choice-title' }, [
              el('span', { text: a.title }),
              el('span', {
                class: active ? 'h3w-badge h3w-badge--accent' : 'h3w-badge',
                text: active ? 'Enabled' : 'Add',
              }),
            ]),
            el('div', { class: 'h3w-choice-desc', text: a.summary }),
          ]);
        })),
      ]);
    }

    const stepFooter = el('div', { class: 'h3w-step-footer' }, [
      el('div', { class: 'h3w-pills' }, [
        el('button', {
          type: 'button',
          class: 'h3w-btn',
          'data-wizard-prev': 'true',
          disabled: state.step === 1,
          onClick: () => { state.step = Math.max(1, state.step - 1); update(); },
          text: 'Previous step',
        }),
        el('button', {
          type: 'button',
          class: 'h3w-btn',
          'data-wizard-reset': 'true',
          onClick: () => {
            state.step = 1;
            state.goal = catalog.guided.goals[0].id;
            state.iface = catalog.guided.goals[0].recommended_view;
            state.addons = [];
            update();
          },
          text: 'Reset',
        }),
      ]),
      state.step < 3
        ? el('button', {
          type: 'button',
          class: 'h3w-btn h3w-btn--primary',
          'data-wizard-next': 'true',
          onClick: () => { state.step = Math.min(3, state.step + 1); update(); },
          text: state.step === 1 ? 'Next: Interface' : 'Next: Optional add-ons',
        })
        : el('span', { class: 'h3w-badge h3w-badge--ok', text: 'Recipe complete' }),
    ]);

    const leftBay = el('div', { class: 'h3w-bay' }, [stepsBar, stepContent, stepFooter]);

    // Build tailored recipe
    const recNodes = uniqueOrdered([
      ...goal.nodes,
      ...activeAddons.flatMap((a) => a.nodes),
    ]);
    const recTools = uniqueOrdered([
      ...goal.tools,
      ...activeAddons.flatMap((a) => a.tools),
    ]);
    const recGuides = [];
    const seenUrls = new Set();
    for (const gLink of [
      { title: `${iface.title} guide`, url: iface.guide_url },
      ...goal.guides,
      ...activeAddons.flatMap((a) => a.guides),
    ]) {
      if (!seenUrls.has(gLink.url)) {
        seenUrls.add(gLink.url);
        recGuides.push(gLink);
      }
    }

    const addonNotes = activeAddons.filter((a) => a.note).map((a) => a.note);

    const recipeBay = el('div', { class: 'h3w-bay', 'aria-live': 'polite', 'data-recipe-panel': 'true' }, [
      el('div', { class: 'h3w-section-head' }, [
        el('h2', { text: `Recipe: ${goal.title}` }),
        el('span', { class: 'h3w-badge h3w-badge--accent', text: iface.title }),
      ]),
      el('div', { class: 'h3w-recipe-block' }, [
        el('div', { class: 'h3w-recipe-label', text: 'Starter workflow & interface' }),
        el('p', { class: 'h3w-choice-desc', style: 'margin:0 0 0.45rem' }, [
          `${iface.summary} Load `,
          el('code', { class: 'h3w-mono', text: catalog.reference_workflow.path }),
          ` in ComfyUI for the full ${catalog.nodes.length}-node reference layout (including TinyVAE preview and FaceRefiner).`,
        ]),
        el('div', { class: 'h3w-pills' }, [
          el('a', { class: 'h3w-btn', href: iface.guide_url, text: `Open ${iface.title} guide` }),
          el('button', {
            type: 'button',
            class: 'h3w-btn',
            'data-compare-views': 'true',
            onClick: () => { state.tab = 'matrix'; update({ preserveFocusSelector: '#h3w-tab-matrix' }); },
            text: 'Compare views & joins',
          }),
        ]),
      ]),
      el('div', { class: 'h3w-recipe-block' }, [
        el('div', { class: 'h3w-recipe-label', text: `ComfyUI nodes to wire (${recNodes.length})` }),
        el('div', { class: 'h3w-pills' }, recNodes.map((nodeId) => {
          const nd = NODE_MAP_CACHE.get(nodeId);
          return el('button', {
            type: 'button',
            class: 'h3w-pill-btn h3w-pill-btn--accent',
            title: nd ? nd.role : nodeId,
            onClick: () => goToNode(nodeId),
            text: nodeId,
          });
        })),
      ]),
      el('div', { class: 'h3w-recipe-block' }, [
        el('div', { class: 'h3w-recipe-label', text: 'Recommended Timeline & continuity settings' }),
        el('dl', { class: 'h3w-kv-list' }, Object.entries(goal.settings).map(([k, v]) =>
          el('div', { class: 'h3w-kv-row' }, [
            el('dt', { text: k }),
            el('dd', { text: v }),
          ])
        )),
        addonNotes.length
          ? el('p', { class: 'h3w-choice-desc', style: 'margin:0.55rem 0 0' }, addonNotes.join(' '))
          : null,
      ]),
      el('div', { class: 'h3w-recipe-block' }, [
        el('div', { class: 'h3w-recipe-label', text: `Matching h3_* MCP tools (${recTools.length})` }),
        el('div', { class: 'h3w-pills' }, recTools.map((toolName) =>
          el('button', {
            type: 'button',
            class: 'h3w-pill-btn',
            onClick: () => goToTool(toolName),
            text: toolName,
          })
        )),
      ]),
      el('div', { class: 'h3w-recipe-block' }, [
        el('div', { class: 'h3w-recipe-label', text: 'Guide chapters' }),
        el('ul', { class: 'h3w-link-list' }, recGuides.map((gLink) =>
          el('li', {}, [el('a', { href: gLink.url, text: gLink.title })])
        )),
      ]),
    ]);

    return el('div', { class: 'h3w-bench' }, [leftBay, recipeBay]);
  }

  function renderNodesTab() {
    const q = state.nq.trim().toLowerCase();
    const filtered = catalog.nodes.filter((n) => {
      if (state.stage !== 'all' && n.stage !== state.stage) return false;
      if (!q) return true;
      const hay = [
        n.id,
        n.display_name,
        n.role,
        n.description,
        ...n.inputs.map((i) => `${i.name} ${i.type}`),
        ...n.outputs.map((o) => `${o.name} ${o.type}`),
      ].join(' ').toLowerCase();
      return hay.includes(q);
    });

    const selected = filtered.find((n) => n.id === state.node)
      || catalog.nodes.find((n) => n.id === state.node)
      || filtered[0]
      || catalog.nodes[0];

    const stageCounts = new Map();
    for (const s of catalog.stages) {
      stageCounts.set(s.id, s.id === 'all' ? catalog.nodes.length : catalog.nodes.filter((n) => n.stage === s.id).length);
    }

    const toolbar = el('div', { class: 'h3w-toolbar' }, [
      el('div', { class: 'h3w-toolbar-row' }, [
        el('div', { class: 'h3w-search-wrap' }, [
          el('input', {
            type: 'search',
            class: 'h3w-input',
            value: state.nq,
            placeholder: `Search all ${catalog.nodes.length} H3C_* nodes, inputs, or outputs...`,
            'aria-label': 'Search custom nodes',
            onInput: (e) => {
              state.nq = e.target.value;
              update({ preserveFocusSelector: '[aria-label="Search custom nodes"]' });
            },
          }),
        ]),
        el('span', { class: 'h3w-badge', text: `${filtered.length} of ${catalog.nodes.length} shown` }),
      ]),
      el('div', { class: 'h3w-toolbar-row', role: 'group', 'aria-label': 'Filter nodes by stage' },
        catalog.stages.map((s) =>
          el('button', {
            type: 'button',
            class: 'h3w-chip',
            'data-stage': s.id,
            'aria-pressed': state.stage === s.id ? 'true' : 'false',
            onClick: () => {
              state.stage = s.id;
              update();
            },
            text: `${s.label} (${stageCounts.get(s.id)})`,
          })
        )
      ),
    ]);

    const listBay = el('div', { class: 'h3w-bay' }, [
      filtered.length
        ? el('div', { class: 'h3w-scroll-list', 'data-node-list': 'true' }, filtered.map((n) =>
          el('button', {
            type: 'button',
            class: 'h3w-item-row',
            'data-node-id': n.id,
            'aria-current': selected && n.id === selected.id ? 'true' : undefined,
            onClick: () => {
              state.node = n.id;
              update();
            },
          }, [
            el('div', { class: 'h3w-item-top' }, [
              el('span', { class: 'h3w-item-title', text: n.display_name }),
              el('span', {
                class: n.is_deprecated || n.is_dev_only ? 'h3w-badge h3w-badge--warn' : 'h3w-badge',
                text: n.id,
              }),
            ]),
            el('div', { class: 'h3w-item-sub', text: n.role }),
          ])
        ))
        : el('div', { class: 'h3w-empty', text: 'No nodes match your current filter. Clear search or switch stage.' }),
    ]);

    const stageLabel = (catalog.stages.find((s) => s.id === selected.stage) || {}).label || selected.stage;

    const renderNeighborChips = (items) => el('div', { class: 'h3w-pills' }, items.map((text) => {
      const match = text.match(/H3C_[A-Za-z0-9_]+/);
      if (match && NODE_MAP_CACHE.has(match[0])) {
        return el('button', {
          type: 'button',
          class: 'h3w-pill-btn h3w-pill-btn--accent',
          onClick: () => goToNode(match[0]),
          text,
        });
      }
      return el('span', { class: 'h3w-badge', text });
    }));

    const detailBay = el('div', { class: 'h3w-bay', 'data-node-detail': 'true', 'aria-live': 'polite' }, [
      el('div', { class: 'h3w-section-head' }, [
        el('div', {}, [
          el('h2', { text: selected.display_name }),
          el('div', { class: 'h3w-mono h3w-muted', text: `${selected.id} · ${selected.module}` }),
        ]),
        el('div', { class: 'h3w-pills' }, [
          el('span', { class: 'h3w-badge h3w-badge--accent', text: stageLabel }),
          selected.is_output_node ? el('span', { class: 'h3w-badge h3w-badge--ok', text: 'Output node' }) : null,
          selected.is_deprecated ? el('span', { class: 'h3w-badge h3w-badge--warn', text: 'Deprecated' }) : null,
          selected.is_dev_only ? el('span', { class: 'h3w-badge h3w-badge--warn', text: 'Internal dev-only' }) : null,
        ]),
      ]),
      el('p', { class: 'h3w-choice-desc', style: 'margin:0 0 0.85rem;font-size:0.85rem;color:var(--h3w-text)' }, selected.description),
      el('div', { class: 'h3w-recipe-block' }, [
        el('div', { class: 'h3w-recipe-label', text: 'Upstream connections' }),
        renderNeighborChips(selected.upstream),
      ]),
      el('div', { class: 'h3w-recipe-block' }, [
        el('div', { class: 'h3w-recipe-label', text: 'Downstream connections' }),
        renderNeighborChips(selected.downstream),
      ]),
      el('div', { class: 'h3w-recipe-block' }, [
        el('div', { class: 'h3w-recipe-label', text: `Inputs (${selected.inputs.length})` }),
        selected.inputs.length
          ? el('div', {
            class: 'h3w-table-wrap',
            tabindex: '0',
            role: 'region',
            'aria-label': `${selected.display_name} inputs table`,
          }, [
            el('table', { class: 'h3w-table' }, [
              el('thead', {}, [
                el('tr', {}, [
                  el('th', { text: 'Socket / Widget' }),
                  el('th', { text: 'Type' }),
                  el('th', { text: 'Flags' }),
                  el('th', { text: 'Default / Notes' }),
                ]),
              ]),
              el('tbody', {}, selected.inputs.map((inp) => {
                const flags = [
                  inp.optional ? 'optional' : 'required',
                  inp.lazy ? 'lazy' : null,
                  inp.advanced ? 'advanced' : null,
                ].filter(Boolean).join(', ');
                const extra = [];
                if (inp.default !== undefined && inp.default !== '') extra.push(`Default: ${JSON.stringify(inp.default)}`);
                if (Array.isArray(inp.options)) extra.push(`Options: ${inp.options.join(' | ')}`);
                if (inp.note) extra.push(inp.note);
                return el('tr', {}, [
                  el('td', { class: 'h3w-mono', text: inp.name }),
                  el('td', { class: 'h3w-mono', text: inp.type }),
                  el('td', { text: flags }),
                  el('td', { text: extra.join(' — ') || '—' }),
                ]);
              })),
            ]),
          ])
          : el('p', { class: 'h3w-muted', style: 'margin:0;font-size:0.82rem', text: 'No user-facing inputs.' }),
      ]),
      el('div', { class: 'h3w-recipe-block' }, [
        el('div', { class: 'h3w-recipe-label', text: `Outputs (${selected.outputs.length})` }),
        selected.outputs.length
          ? el('div', { class: 'h3w-pills' }, selected.outputs.map((o) =>
            el('span', { class: 'h3w-badge h3w-mono', text: `${o.name}: ${o.type}` })
          ))
          : el('p', { class: 'h3w-muted', style: 'margin:0;font-size:0.82rem', text: 'None (output/sink node).' }),
      ]),
      el('div', { class: 'h3w-compare-pair' }, [
        el('div', { class: 'h3w-compare-box' }, [
          el('strong', { text: 'When to use' }),
          el('span', { text: selected.when_to_use }),
        ]),
        el('div', { class: 'h3w-compare-box' }, [
          el('strong', { text: 'When to skip' }),
          el('span', { text: selected.when_to_skip }),
        ]),
      ]),
      el('div', { class: 'h3w-step-footer' }, [
        el('a', { class: 'h3w-btn h3w-btn--primary', href: selected.guide_url, text: 'Read node guide & details' }),
        el('span', { class: 'h3w-muted h3w-mono', text: `Reference: ${catalog.reference_workflow.path}` }),
      ]),
    ]);

    return el('div', {}, [toolbar, el('div', { class: 'h3w-bench h3w-bench--nodes' }, [listBay, detailBay])]);
  }

  function renderMatrixTab() {
    const activeScenario = catalog.matrix.scenarios.find((s) => s.id === state.scenario) || null;

    const scenarioBay = el('div', { class: 'h3w-bay' }, [
      el('div', { class: 'h3w-section-head' }, [
        el('h2', { text: 'Scenario decision helper' }),
        activeScenario
          ? el('button', {
            type: 'button',
            class: 'h3w-btn',
            'data-clear-scenario': 'true',
            onClick: () => { state.scenario = ''; update(); },
            text: 'Clear highlight',
          })
          : el('span', { class: 'h3w-muted', style: 'font-size:0.8rem', text: 'Pick a situation to highlight matching View + Join + Memory' }),
      ]),
      el('div', { class: 'h3w-scenario-grid' }, catalog.matrix.scenarios.map((s) =>
        el('button', {
          type: 'button',
          class: 'h3w-chip',
          'data-scenario-id': s.id,
          'aria-pressed': state.scenario === s.id ? 'true' : 'false',
          onClick: () => {
            state.scenario = state.scenario === s.id ? '' : s.id;
            update();
          },
          text: s.label,
        })
      )),
      activeScenario
        ? el('div', { class: 'h3w-scenario-note', 'aria-live': 'polite' }, [
          el('strong', { text: 'Recommended combination: ' }),
          activeScenario.reason,
        ])
        : null,
    ]);

    const viewsBay = el('div', { class: 'h3w-bay' }, [
      el('div', { class: 'h3w-section-head' }, [
        el('h3', { text: 'Studio Views & Automation (Classic Studio vs Expanded Timeline vs MCP)' }),
        el('span', { class: 'h3w-muted', style: 'font-size:0.8rem', text: 'Classic Studio, Expanded Timeline, and Headless MCP all operate on the exact same Timeline project' }),
      ]),
      el('div', {
        class: 'h3w-table-wrap',
        tabindex: '0',
        role: 'region',
        'aria-label': 'Studio Views and Automation comparison table',
      }, [
        el('table', { class: 'h3w-table' }, [
          el('thead', {}, [
            el('tr', {}, [
              el('th', { text: 'View' }),
              el('th', { text: 'Best for' }),
              el('th', { text: 'Prompts & Bridges' }),
              el('th', { text: 'Audio, Trims & Patches' }),
              el('th', { text: 'Guide' }),
            ]),
          ]),
          el('tbody', {}, catalog.matrix.views.map((v) =>
            el('tr', { class: activeScenario && activeScenario.view === v.id ? 'is-highlighted' : '' }, [
              el('td', {}, [el('strong', { text: v.name }), el('div', { class: 'h3w-muted', style: 'font-size:0.75rem', text: v.layout })]),
              el('td', { text: v.best_for }),
              el('td', { text: `${v.prompts} · ${v.bridges_layers}` }),
              el('td', { text: `${v.audio_text} · ${v.patches_trims}` }),
              el('td', {}, [el('a', { href: v.guide_url, text: 'Open guide' })]),
            ])
          )),
        ]),
      ]),
    ]);

    const joinsBay = el('div', { class: 'h3w-bay' }, [
      el('div', { class: 'h3w-section-head' }, [
        el('h3', { text: 'Join Modes & Bridges' }),
        el('span', { class: 'h3w-muted', style: 'font-size:0.8rem', text: 'How each clip or bridge meets the one before' }),
      ]),
      el('div', {
        class: 'h3w-table-wrap',
        tabindex: '0',
        role: 'region',
        'aria-label': 'Join Modes and Bridges comparison table',
      }, [
        el('table', { class: 'h3w-table' }, [
          el('thead', {}, [
            el('tr', {}, [
              el('th', { text: 'Join / Bridge' }),
              el('th', { text: 'Carried frames' }),
              el('th', { text: 'Duration & Grid' }),
              el('th', { text: 'Audio behavior' }),
              el('th', { text: 'When to use' }),
            ]),
          ]),
          el('tbody', {}, catalog.matrix.joins.map((j) =>
            el('tr', { class: activeScenario && activeScenario.join === j.id ? 'is-highlighted' : '' }, [
              el('td', {}, [
                el('a', { href: j.guide_url, style: 'font-weight:700', text: j.name }),
                el('div', { class: 'h3w-mono h3w-muted', style: 'font-size:0.73rem', text: j.schema_flag }),
              ]),
              el('td', { text: j.carried_frames }),
              el('td', { text: `${j.duration_delta} · ${j.grid}` }),
              el('td', { text: j.audio_behavior }),
              el('td', { text: j.when_to_use }),
            ])
          )),
        ]),
      ]),
    ]);

    const memoryBay = el('div', { class: 'h3w-bay' }, [
      el('div', { class: 'h3w-section-head' }, [
        el('h3', { text: 'Visual Memory Modes (5f native latent windows)' }),
        el('span', { class: 'h3w-muted', style: 'font-size:0.8rem', text: 'Keep rooms, props, and characters consistent across cuts' }),
      ]),
      el('div', {
        class: 'h3w-table-wrap',
        tabindex: '0',
        role: 'region',
        'aria-label': 'Visual Memory Modes comparison table',
      }, [
        el('table', { class: 'h3w-table' }, [
          el('thead', {}, [
            el('tr', {}, [
              el('th', { text: 'Mode' }),
              el('th', { text: 'What H3 sees' }),
              el('th', { text: 'New scene & Speech rules' }),
              el('th', { text: 'Best for' }),
            ]),
          ]),
          el('tbody', {}, catalog.matrix.memory.map((m) =>
            el('tr', { class: activeScenario && activeScenario.memory === m.id ? 'is-highlighted' : '' }, [
              el('td', {}, [
                el('a', { href: m.guide_url, style: 'font-weight:700', text: m.name }),
                el('div', { class: 'h3w-mono h3w-muted', style: 'font-size:0.73rem', text: `memory="${m.schema_val}"` }),
              ]),
              el('td', { text: m.what_h3_sees }),
              el('td', { text: `${m.new_scene_behavior}. ${m.speech_rule}` }),
              el('td', { text: m.best_for }),
            ])
          )),
        ]),
      ]),
    ]);

    return el('div', { class: 'h3w-matrix-stack' }, [scenarioBay, viewsBay, joinsBay, memoryBay]);
  }

  function renderMcpTab() {
    const clientObj = catalog.mcp.clients.find((c) => c.id === state.client) || catalog.mcp.clients[0];
    const snippet = buildClientSnippet(state);

    const configBay = el('div', { class: 'h3w-bay' }, [
      el('div', { class: 'h3w-section-head' }, [
        el('h2', { text: 'Client configurator (h3c-mcp stdio adapter)' }),
        el('a', { class: 'h3w-btn', href: '../automation/mcp/', text: 'Full MCP guide' }),
      ]),
      el('div', { class: 'h3w-toolbar-row', role: 'group', 'aria-label': 'MCP client' },
        catalog.mcp.clients.map((c) =>
          el('button', {
            type: 'button',
            class: 'h3w-chip',
            'data-client-id': c.id,
            'aria-pressed': state.client === c.id ? 'true' : 'false',
            onClick: () => {
              state.client = c.id;
              update();
            },
            text: c.name,
          })
        )
      ),
      el('div', { class: 'h3w-form-grid' }, [
        el('div', { class: 'h3w-field' }, [
          el('label', { for: 'h3w-studio-url', text: 'Studio URL' }),
          el('input', {
            id: 'h3w-studio-url',
            class: 'h3w-input',
            value: state.studioUrl,
            onInput: (e) => { state.studioUrl = e.target.value; update({ preserveFocusSelector: '#h3w-studio-url' }); },
          }),
        ]),
        el('div', { class: 'h3w-field' }, [
          el('label', { for: 'h3w-checkout', text: 'Repository checkout path' }),
          el('input', {
            id: 'h3w-checkout',
            class: 'h3w-input',
            value: state.checkoutPath,
            onInput: (e) => { state.checkoutPath = e.target.value; update({ preserveFocusSelector: '#h3w-checkout' }); },
          }),
        ]),
        el('div', { class: 'h3w-field' }, [
          el('label', { for: 'h3w-workspace', text: 'Allowed workspace root' }),
          el('input', {
            id: 'h3w-workspace',
            class: 'h3w-input',
            value: state.workspaceRoot,
            onInput: (e) => { state.workspaceRoot = e.target.value; update({ preserveFocusSelector: '#h3w-workspace' }); },
          }),
        ]),
      ]),
      el('label', { class: 'h3w-checkbox' }, [
        el('input', {
          id: 'h3w-use-token',
          type: 'checkbox',
          checked: state.useToken,
          onChange: (e) => { state.useToken = e.target.checked; update(); },
        }),
        'Include remote Bearer token flag (--token-env H3C_STUDIO_TOKEN)',
      ]),
      el('div', { class: 'h3w-code-wrap' }, [
        el('div', { class: 'h3w-code-head' }, [
          el('span', { text: `${clientObj.name} — ${snippet.label}` }),
          el('button', {
            type: 'button',
            class: 'h3w-btn',
            onClick: (e) => copyText(snippet.code, e.currentTarget),
            text: 'Copy snippet',
          }),
        ]),
        el('pre', {
          class: 'h3w-pre',
          'data-mcp-snippet': 'true',
          tabindex: '0',
          role: 'region',
          'aria-label': `${clientObj.name} MCP configuration snippet`,
          text: snippet.code,
        }),
      ]),
      el('p', { class: 'h3w-choice-desc', style: 'margin:0.55rem 0 0', text: clientObj.notes }),
    ]);

    // MCP tools catalog
    const tq = state.tq.trim().toLowerCase();
    const filteredTools = catalog.tools.filter((t) => {
      if (state.cat !== 'all' && t.category !== state.cat) return false;
      if (state.access === 'ro' && !t.read_only) return false;
      if (state.access === 'rw' && t.read_only) return false;
      if (!tq) return true;
      const hay = [t.name, t.category_label, t.description, ...t.parameters, ...t.routes].join(' ').toLowerCase();
      return hay.includes(tq);
    });

    const selectedTool = filteredTools.find((t) => t.name === state.tool)
      || catalog.tools.find((t) => t.name === state.tool)
      || filteredTools[0]
      || catalog.tools[0];

    const catCounts = new Map([['all', catalog.tools.length]]);
    for (const c of catalog.tool_categories) {
      catCounts.set(c.id, catalog.tools.filter((t) => t.category === c.id).length);
    }

    const toolToolbar = el('div', { class: 'h3w-toolbar', style: 'margin-top:1rem' }, [
      el('div', { class: 'h3w-section-head', style: 'margin-bottom:0' }, [
        el('h3', { text: `All ${catalog.tools.length} h3_* MCP tools` }),
        el('span', { class: 'h3w-badge', text: `${filteredTools.length} of ${catalog.tools.length} shown` }),
      ]),
      el('div', { class: 'h3w-toolbar-row' }, [
        el('div', { class: 'h3w-search-wrap' }, [
          el('input', {
            type: 'search',
            class: 'h3w-input',
            value: state.tq,
            placeholder: 'Filter tools by name, parameter, route, or description...',
            'aria-label': 'Filter MCP tools',
            onInput: (e) => {
              state.tq = e.target.value;
              update({ preserveFocusSelector: '[aria-label="Filter MCP tools"]' });
            },
          }),
        ]),
        el('div', { class: 'h3w-pills', role: 'group', 'aria-label': 'Filter by access' }, [
          ['all', 'All'],
          ['ro', 'Read-only'],
          ['rw', 'Mutating'],
        ].map(([id, label]) =>
          el('button', {
            type: 'button',
            class: 'h3w-chip',
            'data-access': id,
            'aria-pressed': state.access === id ? 'true' : 'false',
            onClick: () => { state.access = id; update(); },
            text: label,
          })
        )),
      ]),
      el('div', { class: 'h3w-toolbar-row', role: 'group', 'aria-label': 'Filter tools by category' }, [
        el('button', {
          type: 'button',
          class: 'h3w-chip',
          'data-cat': 'all',
          'aria-pressed': state.cat === 'all' ? 'true' : 'false',
          onClick: () => { state.cat = 'all'; update(); },
          text: `All (${catCounts.get('all')})`,
        }),
        ...catalog.tool_categories.map((c) =>
          el('button', {
            type: 'button',
            class: 'h3w-chip',
            'data-cat': c.id,
            'aria-pressed': state.cat === c.id ? 'true' : 'false',
            onClick: () => { state.cat = c.id; update(); },
            text: `${c.label} (${catCounts.get(c.id)})`,
          })
        ),
      ]),
    ]);

    const toolListBay = el('div', { class: 'h3w-bay' }, [
      filteredTools.length
        ? el('div', { class: 'h3w-scroll-list', 'data-tool-list': 'true' }, filteredTools.map((t) =>
          el('button', {
            type: 'button',
            class: 'h3w-item-row',
            'data-tool-name': t.name,
            'aria-current': selectedTool && t.name === selectedTool.name ? 'true' : undefined,
            onClick: () => { state.tool = t.name; update(); },
          }, [
            el('div', { class: 'h3w-item-top' }, [
              el('span', { class: 'h3w-item-title h3w-mono', text: t.name }),
              el('span', {
                class: t.destructive ? 'h3w-badge h3w-badge--warn' : t.read_only ? 'h3w-badge h3w-badge--ok' : 'h3w-badge h3w-badge--accent',
                text: t.read_only ? 'read-only' : t.destructive ? 'destructive' : 'write',
              }),
            ]),
            el('div', { class: 'h3w-item-sub', text: t.description }),
          ])
        ))
        : el('div', { class: 'h3w-empty', text: 'No MCP tools match your filter.' }),
    ]);

    const callSnippet = buildToolCliExample(selectedTool, state);
    const toolDetailBay = el('div', { class: 'h3w-bay', 'data-tool-detail': 'true', 'aria-live': 'polite' }, [
      el('div', { class: 'h3w-section-head' }, [
        el('div', {}, [
          el('h3', { class: 'h3w-mono', text: selectedTool.name }),
          el('div', { class: 'h3w-muted', style: 'font-size:0.78rem', text: selectedTool.category_label }),
        ]),
        el('div', { class: 'h3w-pills' }, [
          el('span', {
            class: selectedTool.read_only ? 'h3w-badge h3w-badge--ok' : 'h3w-badge h3w-badge--accent',
            text: selectedTool.read_only ? 'readOnlyHint' : 'mutating',
          }),
          selectedTool.idempotent ? el('span', { class: 'h3w-badge', text: 'idempotentHint' }) : null,
          selectedTool.destructive ? el('span', { class: 'h3w-badge h3w-badge--warn', text: 'destructiveHint' }) : null,
        ]),
      ]),
      el('p', { style: 'margin:0 0 0.75rem;font-size:0.84rem;line-height:1.45', text: selectedTool.description }),
      el('div', { class: 'h3w-recipe-block' }, [
        el('div', { class: 'h3w-recipe-label', text: `Parameters (${selectedTool.parameters.length})` }),
        selectedTool.parameters.length
          ? el('div', { class: 'h3w-pills' }, selectedTool.parameters.map((p) => el('span', { class: 'h3w-badge h3w-mono', text: p })))
          : el('span', { class: 'h3w-muted', style: 'font-size:0.8rem', text: 'No parameters' }),
      ]),
      el('div', { class: 'h3w-recipe-block' }, [
        el('div', { class: 'h3w-recipe-label', text: `Mapped Studio HTTP routes (${selectedTool.routes.length})` }),
        el('div', { class: 'h3w-pills' }, selectedTool.routes.map((r) => el('span', { class: 'h3w-badge h3w-mono', text: r }))),
      ]),
      el('div', { class: 'h3w-code-wrap' }, [
        el('div', { class: 'h3w-code-head' }, [
          el('span', { text: 'CLI --call example' }),
          el('button', {
            type: 'button',
            class: 'h3w-btn',
            onClick: (e) => copyText(callSnippet, e.currentTarget),
            text: 'Copy call',
          }),
        ]),
        el('pre', {
          class: 'h3w-pre',
          tabindex: '0',
          role: 'region',
          'aria-label': `${selectedTool.name} CLI call example`,
          text: callSnippet,
        }),
      ]),
    ]);

    return el('div', {}, [configBay, toolToolbar, el('div', { class: 'h3w-bench h3w-bench--nodes' }, [toolListBay, toolDetailBay])]);
  }

  function update(opts = {}) {
    writeHashState(state);

    const activeEl = document.activeElement;
    const hadFocusInsideRoot = Boolean(activeEl && activeEl !== document.body && root.contains(activeEl));
    const focusSelector = opts.preserveFocusSelector || (hadFocusInsideRoot ? captureFocusSelector(root) : null);
    let selStart = null;
    let selEnd = null;
    if (focusSelector) {
      const active = (hadFocusInsideRoot && activeEl.matches && activeEl.matches(focusSelector))
        ? activeEl
        : root.querySelector(focusSelector);
      if (active && typeof active.selectionStart === 'number') {
        selStart = active.selectionStart;
        selEnd = active.selectionEnd;
      }
    }

    const tabButtons = TABS.map((t, idx) =>
      el('button', {
        type: 'button',
        role: 'tab',
        id: `h3w-tab-${t.id}`,
        class: 'h3w-tab',
        'aria-selected': state.tab === t.id ? 'true' : 'false',
        'aria-controls': `h3w-panel-${t.id}`,
        tabindex: state.tab === t.id ? '0' : '-1',
        onClick: () => {
          state.tab = t.id;
          update();
        },
        onKeydown: (e) => {
          let nextIdx = null;
          if (e.key === 'ArrowRight') nextIdx = (idx + 1) % TABS.length;
          else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + TABS.length) % TABS.length;
          else if (e.key === 'Home') nextIdx = 0;
          else if (e.key === 'End') nextIdx = TABS.length - 1;
          if (nextIdx !== null) {
            e.preventDefault();
            state.tab = TABS[nextIdx].id;
            update({ preserveFocusSelector: `#h3w-tab-${TABS[nextIdx].id}` });
          }
        },
        text: t.id === 'nodes' ? `${catalog.nodes.length} ${t.label}` : t.label,
      })
    );

    const header = el('div', { class: 'h3w-topbar' }, [
      el('div', { class: 'h3w-brand' }, [
        el('div', { class: 'h3w-title', text: 'H3 Continuity Studio Feature Wizard' }),
        el('p', {
          class: 'h3w-subtitle',
          text: `Interactive reference for ${catalog.nodes.length} ComfyUI nodes, ${catalog.tools.length} MCP tools, and ${catalog.coverage.route_count} HTTP routes (v${catalog.version})`,
        }),
      ]),
      el('div', { class: 'h3w-tablist', role: 'tablist', 'aria-label': 'Wizard sections' }, tabButtons),
    ]);

    const panelContent = state.tab === 'guided'
      ? renderGuidedTab()
      : state.tab === 'nodes'
        ? renderNodesTab()
        : state.tab === 'matrix'
          ? renderMatrixTab()
          : renderMcpTab();

    const panel = el('div', {
      class: 'h3w-panel',
      role: 'tabpanel',
      id: `h3w-panel-${state.tab}`,
      'aria-labelledby': `h3w-tab-${state.tab}`,
    }, [panelContent]);

    root.replaceChildren(header, panel);

    if (focusSelector || hadFocusInsideRoot) {
      let restored = focusSelector ? root.querySelector(focusSelector) : null;
      if (!restored || restored.disabled) {
        restored = root.querySelector('.h3w-step-btn[aria-current="step"]')
          || root.querySelector(`#h3w-tab-${state.tab}`);
      }
      if (restored && typeof restored.focus === 'function') {
        try {
          restored.focus({ preventScroll: true });
        } catch {
          restored.focus();
        }
        if (selStart !== null && typeof restored.setSelectionRange === 'function') {
          restored.setSelectionRange(selStart, selEnd);
        }
      }
    }
  }

  window.addEventListener('hashchange', () => {
    state = { ...state, ...parseHashState(catalog) };
    update();
  });

  update();
}

async function boot() {
  const root = document.getElementById('h3-wizard-root');
  if (!root) return;
  try {
    const catalogUrl = new URL('./catalog.json', import.meta.url);
    const resp = await fetch(catalogUrl.href);
    if (!resp.ok) throw new Error(`HTTP ${resp.status} loading ${catalogUrl.href}`);
    const catalog = await resp.json();
    renderWizard(root, catalog);
  } catch (err) {
    root.replaceChildren(
      el('div', { class: 'h3w-panel' }, [
        el('div', { class: 'h3w-empty' }, [
          el('strong', { text: 'Unable to load the Feature Wizard catalog. ' }),
          String(err && err.message ? err.message : err),
        ]),
      ])
    );
  }
}

boot();
