/**
 * template-builder.js
 * CGo Voice 可视化报站条件模板拼装器与 DAG 编译器（纯原生 JS，零打包依赖）
 *
 * 与 CGo-Vitool trainlcd-voice.js 同源支持：
 *  - {{var}} 变量插值（含 nextTransfers -> next.transfers 驼峰别名兼容）
 *  - {{#if cond}}...{{else}}...{{/if}} 条件分支
 *  - 可视化积木流拼装 <-> 源码无损双向切换
 *  - 一键将模板 + 站点清单编译为共享公共短语节点的标准 { nodes, voicelines, edges } 连线拓扑
 */
(function initCGoVoiceTemplateBuilder(global) {
  'use strict';

  const TEMPLATE_VAR_ALIASES = Object.freeze({
    nextTransfers: 'next.transfers',
    nextTransfersEn: 'next.transfersEn',
    currentTransfers: 'current.transfers',
    currentTransfersEn: 'current.transfersEn',
    nextCn: 'next.cn',
    nextEn: 'next.en',
    currentCn: 'current.cn',
    currentEn: 'current.en',
    terminusCn: 'terminus.cn',
    terminusEn: 'terminus.en',
    lineCn: 'line.cn',
    lineEn: 'line.en',
  });

  const TEMPLATE_VARIABLES = Object.freeze([
    { key: 'next.cn', label: '下一站名（中文）', shortLabel: '下一站名', lang: 'zh', sample: '草桥' },
    { key: 'next.en', label: '下一站名（英文）', shortLabel: 'Next Station', lang: 'en', sample: 'Caoqiao' },
    { key: 'current.cn', label: '当前站名（中文）', shortLabel: '当前站名', lang: 'zh', sample: '大兴新城' },
    { key: 'current.en', label: '当前站名（英文）', shortLabel: 'Current Station', lang: 'en', sample: 'Daxing Xincheng' },
    { key: 'next.transfers', label: '下一站换乘线路（中文）', shortLabel: '下站换乘', lang: 'zh', sample: '10号线、19号线' },
    { key: 'next.transfersEn', label: '下一站换乘线路（英文）', shortLabel: 'Next Transfers', lang: 'en', sample: 'Line 10, Line 19' },
    { key: 'current.transfers', label: '本站换乘线路（中文）', shortLabel: '本站换乘', lang: 'zh', sample: '10号线' },
    { key: 'current.transfersEn', label: '本站换乘线路（英文）', shortLabel: 'Curr Transfers', lang: 'en', sample: 'Line 10' },
    { key: 'doorSideCn', label: '开门侧（中文）', shortLabel: '开门侧', lang: 'zh', sample: '左侧车门' },
    { key: 'doorSideEn', label: '开门侧（英文）', shortLabel: 'Door Side', lang: 'en', sample: 'left side' },
    { key: 'terminus.cn', label: '终点站名（中文）', shortLabel: '终点站', lang: 'zh', sample: '大兴机场' },
    { key: 'terminus.en', label: '终点站名（英文）', shortLabel: 'Terminus', lang: 'en', sample: 'Daxing Airport' },
    { key: 'line.cn', label: '线路名称（中文）', shortLabel: '线路名', lang: 'zh', sample: '大兴机场线' },
    { key: 'line.en', label: '线路名称（英文）', shortLabel: 'Line Name', lang: 'en', sample: 'Daxing Airport Express' },
  ]);

  const TEMPLATE_CONDITIONS = Object.freeze([
    {
      key: 'next.transfers',
      label: '下一站可换乘',
      defaultThen: [
        { type: 'text', value: '换乘 ' },
        { type: 'var', key: 'next.transfers' },
        { type: 'text', value: '的乘客。请准备下车' },
      ],
      defaultThenEn: [
        { type: 'text', value: ' Change here for ' },
        { type: 'var', key: 'next.transfersEn' },
        { type: 'text', value: '.' },
      ],
    },
    {
      key: 'next.transfersEn',
      label: '下一站可换乘（英文）',
      defaultThen: [
        { type: 'text', value: ' Change here for ' },
        { type: 'var', key: 'next.transfersEn' },
        { type: 'text', value: '.' },
      ],
    },
    {
      key: 'current.transfers',
      label: '本站可换乘',
      defaultThen: [
        { type: 'text', value: '换乘 ' },
        { type: 'var', key: 'current.transfers' },
        { type: 'text', value: '的乘客，请从' },
        { type: 'var', key: 'doorSideCn' },
        { type: 'text', value: '下车。' },
      ],
    },
    {
      key: 'current.transfersEn',
      label: '本站可换乘（英文）',
      defaultThen: [
        { type: 'text', value: ' Transfer to ' },
        { type: 'var', key: 'current.transfersEn' },
        { type: 'text', value: '.' },
      ],
    },
    {
      key: 'isTerminus',
      label: '到达终点站',
      defaultThen: [{ type: 'text', value: '本次列车终点站到了，请携带好随身物品下车。' }],
      defaultThenEn: [{ type: 'text', value: ' This train terminates here.' }],
    },
    {
      key: 'isDoorLeft',
      label: '左侧车门开启',
      defaultThen: [{ type: 'text', value: '请从左侧车门下车。' }],
      defaultThenEn: [{ type: 'text', value: ' Doors will open on the left.' }],
    },
    {
      key: 'isDoorRight',
      label: '右侧车门开启',
      defaultThen: [{ type: 'text', value: '请从右侧车门下车。' }],
      defaultThenEn: [{ type: 'text', value: ' Doors will open on the right.' }],
    },
    {
      key: 'isDoorBoth',
      label: '双侧车门开启',
      defaultThen: [{ type: 'text', value: '两侧车门将打开，请注意安全。' }],
      defaultThenEn: [{ type: 'text', value: ' Doors will open on both sides.' }],
    },
  ]);

  const SLOT_DEFS = Object.freeze([
    { key: 'departing', label: '下一站（中）', lang: 'zh' },
    { key: 'departingEn', label: '下一站（英）', lang: 'en' },
    { key: 'approaching', label: '即将到站（中）', lang: 'zh' },
    { key: 'approachingEn', label: '即将到站（英）', lang: 'en' },
    { key: 'arrived', label: '到站（中）', lang: 'zh' },
    { key: 'arrivedEn', label: '到站（英）', lang: 'en' },
  ]);

  const TEMPLATE_PRESETS = Object.freeze([
    {
      id: 'beijing',
      label: '北京标准',
      templates: {
        departing: '下一站。{{next.cn}}。{{#if next.transfers}}换乘 {{next.transfers}}的乘客。请准备下车{{/if}}',
        departingEn: 'The next station is {{next.en}}.{{#if next.transfersEn}} Change here for {{next.transfersEn}}.{{/if}}',
        approaching: '列车即将到达。{{next.cn}}站。',
        approachingEn: 'We are now arriving at {{next.en}}.',
        arrived: '{{current.cn}}站到了。',
        arrivedEn: '{{current.en}} Station.',
      },
    },
    {
      id: 'withDoor',
      label: '含开门侧提示',
      templates: {
        departing: '下一站。{{next.cn}}。{{#if next.transfers}}换乘 {{next.transfers}}的乘客。请准备下车。{{/if}}',
        departingEn: 'The next station is {{next.en}}.{{#if next.transfersEn}} Change here for {{next.transfersEn}}.{{/if}}',
        approaching: '列车即将到达。{{next.cn}}站。请从{{doorSideCn}}下车。',
        approachingEn: 'We are now arriving at {{next.en}}. Please exit from the {{doorSideEn}}.',
        arrived: '{{current.cn}}站到了。{{#if current.transfers}}可换乘 {{current.transfers}}。{{/if}}',
        arrivedEn: '{{current.en}} Station.{{#if current.transfersEn}} Transfer to {{current.transfersEn}}.{{/if}}',
      },
    },
    {
      id: 'concise',
      label: '精简播报',
      templates: {
        departing: '下一站，{{next.cn}}。',
        departingEn: 'Next station, {{next.en}}.',
        approaching: '即将到达{{next.cn}}。',
        approachingEn: 'Arriving at {{next.en}}.',
        arrived: '{{current.cn}}到了。',
        arrivedEn: '{{current.en}}.',
      },
    },
  ]);

  const DEFAULT_STATIONS_TEXT = [
    '丽泽商务区, Lize Business District, 14号线、16号线, left',
    '草桥, Caoqiao, 10号线、19号线, left',
    '大兴新城, Daxing Xincheng, , right',
    '大兴机场, Daxing Airport, , both',
  ].join('\n');

  function canonicalizeKey(key) {
    const k = String(key || '').trim();
    return TEMPLATE_VAR_ALIASES[k] || k;
  }

  function resolveVar(vars, key) {
    if (!vars || !key) return undefined;
    const k = String(key).trim();
    if (Object.prototype.hasOwnProperty.call(vars, k)) return vars[k];
    const canon = canonicalizeKey(k);
    if (canon !== k && Object.prototype.hasOwnProperty.call(vars, canon)) return vars[canon];
    return undefined;
  }

  function parseBroadcastTemplate(templateStr) {
    const src = String(templateStr || '');
    const tokenRe = /\{\{\s*(#if\s+([\w.]+)|\/if|else|([\w.]+))\s*\}\}/g;
    const root = [];
    const stack = [{ list: root, ifNode: null }];
    let lastIdx = 0;
    let m;

    const pushText = (txt) => {
      if (!txt) return;
      const cur = stack[stack.length - 1].list;
      if (cur.length > 0 && cur[cur.length - 1].type === 'text') {
        cur[cur.length - 1].value += txt;
      } else {
        cur.push({ type: 'text', value: txt });
      }
    };

    while ((m = tokenRe.exec(src)) !== null) {
      if (m.index > lastIdx) pushText(src.slice(lastIdx, m.index));
      const head = m[1];
      if (head.startsWith('#if')) {
        const ifNode = {
          type: 'if',
          condition: canonicalizeKey(m[2]),
          thenNodes: [],
          elseNodes: [],
        };
        stack[stack.length - 1].list.push(ifNode);
        stack.push({ list: ifNode.thenNodes, ifNode });
      } else if (head === 'else') {
        const top = stack[stack.length - 1];
        if (top.ifNode) top.list = top.ifNode.elseNodes;
        else pushText(m[0]);
      } else if (head === '/if') {
        if (stack.length > 1) stack.pop();
        else pushText(m[0]);
      } else if (m[3]) {
        stack[stack.length - 1].list.push({ type: 'var', key: canonicalizeKey(m[3]) });
      }
      lastIdx = tokenRe.lastIndex;
    }
    if (lastIdx < src.length) pushText(src.slice(lastIdx));
    return root;
  }

  function serializeBroadcastTemplate(astNodes) {
    if (!Array.isArray(astNodes)) return '';
    return astNodes.map((node) => {
      if (!node) return '';
      if (node.type === 'text') return String(node.value || '');
      if (node.type === 'var') return `{{${canonicalizeKey(node.key)}}}`;
      if (node.type === 'if') {
        const cond = canonicalizeKey(node.condition);
        const thenStr = serializeBroadcastTemplate(node.thenNodes);
        const elseStr = Array.isArray(node.elseNodes) && node.elseNodes.length > 0
          ? `{{else}}${serializeBroadcastTemplate(node.elseNodes)}`
          : '';
        return `{{#if ${cond}}}${thenStr}${elseStr}{{/if}}`;
      }
      return '';
    }).join('');
  }

  function validateBroadcastTemplate(templateStr) {
    const src = String(templateStr || '');
    const tokenRe = /\{\{\s*(#if\s+([\w.]+)|\/if|else|([\w.]+))\s*\}\}/g;
    const knownKeys = new Set([
      ...TEMPLATE_VARIABLES.map((v) => v.key),
      ...TEMPLATE_CONDITIONS.map((c) => c.key),
      'isFirstStation',
    ]);
    const warnings = [];
    let depth = 0;
    let m;
    while ((m = tokenRe.exec(src)) !== null) {
      const head = m[1];
      if (head.startsWith('#if')) {
        depth += 1;
        if (!knownKeys.has(canonicalizeKey(m[2]))) warnings.push(`未知条件：${m[2]}`);
      } else if (head === 'else') {
        if (depth === 0) warnings.push('存在孤立的 {{else}}');
      } else if (head === '/if') {
        if (depth === 0) warnings.push('存在多余的 {{/if}}');
        else depth -= 1;
      } else if (m[3] && !knownKeys.has(canonicalizeKey(m[3]))) {
        warnings.push(`未知变量：${m[3]}`);
      }
    }
    if (depth > 0) warnings.push(`有 ${depth} 个条件块缺少 {{/if}}`);
    return { valid: warnings.length === 0, warnings };
  }

  function evaluateAst(astNodes, vars) {
    if (!Array.isArray(astNodes)) return '';
    let out = '';
    for (const node of astNodes) {
      if (!node) continue;
      if (node.type === 'text') out += String(node.value || '');
      else if (node.type === 'var') {
        const val = resolveVar(vars, node.key);
        out += val !== undefined && val !== null ? String(val) : '';
      } else if (node.type === 'if') {
        out += evaluateAst(resolveVar(vars, node.condition) ? node.thenNodes : node.elseNodes, vars);
      }
    }
    return out;
  }

  function normalizeDupStation(text) {
    return String(text || '')
      .replace(/([\u4e00-\u9fff0-9A-Za-z])站{2,}(?![台厅口点停名牌长内外间务])/g, '$1站')
      .replace(/\b(Station)(?:\s+Station)+\b/gi, '$1')
      .replace(/(?<!\.)\.{2}(?!\.)/g, '.')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function renderBroadcastText(template, vars = {}) {
    return normalizeDupStation(evaluateAst(parseBroadcastTemplate(template), vars));
  }

  function parseStationsText(rawText) {
    const lines = String(rawText || '').split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    return lines.map((line, idx) => {
      const parts = line.split(/[,，]/).map((p) => p.trim());
      const cn = parts[0] || `站点${idx + 1}`;
      const en = parts[1] || '';
      const tsfRaw = parts[2] || '';
      const doorRaw = (parts[3] || 'left').toLowerCase();
      const transfers = tsfRaw ? tsfRaw.split(/[、/；;]+/).map((t) => t.trim()).filter(Boolean) : [];
      const doorSide = ['left', 'right', 'both'].includes(doorRaw) ? doorRaw : 'left';
      return {
        id: `S${idx + 1}`,
        cn,
        en,
        transfers,
        transfersEn: transfers.map((t) => {
          const m = t.match(/^(\d+)\s*号线$/);
          return m ? `Line ${m[1]}` : t;
        }),
        doorSide,
      };
    });
  }

  function astReferencesNext(astNodes) {
    if (!Array.isArray(astNodes)) return false;
    for (const n of astNodes) {
      if (!n) continue;
      if (n.type === 'var' && String(n.key || '').startsWith('next.')) return true;
      if (n.type === 'if') {
        if (String(n.condition || '').startsWith('next.')) return true;
        if (astReferencesNext(n.thenNodes) || astReferencesNext(n.elseNodes)) return true;
      }
    }
    return false;
  }

  function buildStationVars(stations, idx, lineName = '地铁线路', lineEn = 'Metro Line', slotKey = '') {
    const cur = stations[idx] || {};
    const isArrivedSlot = String(slotKey || '').startsWith('arrived');
    const isNextSlot = !isArrivedSlot && (String(slotKey || '').startsWith('departing') || String(slotKey || '').startsWith('approaching'));
    const next = stations[idx + 1] || cur;
    const term = stations[stations.length - 1] || next || cur;
    const doorMapCn = { left: '左侧车门', right: '右侧车门', both: '两侧车门' };
    const doorMapEn = { left: 'left side', right: 'right side', both: 'both sides' };
    const d = (isArrivedSlot ? cur.doorSide : next.doorSide) || cur.doorSide || 'left';
    const isTerminus = isNextSlot
      ? (stations.length >= 2 ? idx + 1 === stations.length - 1 : idx >= stations.length - 1)
      : (idx >= stations.length - 1);
    const listCn = (arr) => (Array.isArray(arr) ? arr.filter(Boolean).join('、') : String(arr || ''));
    const listEn = (arr) => (Array.isArray(arr) ? arr.filter(Boolean).join(', ') : String(arr || ''));
    return {
      'line.cn': lineName,
      'line.en': lineEn,
      'terminus.cn': term.cn || '',
      'terminus.en': term.en || '',
      'current.cn': cur.cn || '',
      'current.en': cur.en || '',
      'current.transfers': listCn(cur.transfers),
      'current.transfersEn': listEn(cur.transfersEn || cur.transfers),
      'next.cn': next.cn || '',
      'next.en': next.en || '',
      'next.transfers': listCn(next.transfers),
      'next.transfersEn': listEn(next.transfersEn || next.transfers),
      doorSideCn: doorMapCn[d] || '左侧车门',
      doorSideEn: doorMapEn[d] || 'left side',
      isTerminus,
      isFirstStation: idx === 0,
      isDoorLeft: d === 'left',
      isDoorRight: d === 'right',
      isDoorBoth: d === 'both',
    };
  }

  const PURE_PUNCT_RE = /^[\s。，、,.!?;:！？；：—\-·…]+$/;

  /**
   * 核心编译器：将条件模板 AST + 站点清单编译为共享公共短语节点的 CGo-Voice DAG 拓扑
   * - 纯标点静态段并入相邻节点，绝不生成孤立标点 TTS 节点
   * - 去重键包含 AST 槽位路径 (slotPath)，同槽位跨站复用、不同槽位绝不产生 DAG 环路
   * - 引用 next.* 的离站/进站模板只遍历真实区间 0..len-2，避免终点重复支路
   */
  function compileTemplateToVoiceGraph(templateStr, stations, opts = {}) {
    const ast = parseBroadcastTemplate(templateStr);
    const list = Array.isArray(stations) && stations.length ? stations : [];
    const lineName = opts.lineName || '地铁线路';
    const lineEn = opts.lineEn || 'Metro Line';
    const voiceId = opts.voiceId || null;
    const rawSlotKey = String(opts.slotKey || '');
    const isNextMode = rawSlotKey
      ? !rawSlotKey.startsWith('arrived') && (rawSlotKey.startsWith('departing') || rawSlotKey.startsWith('approaching'))
      : astReferencesNext(ast);
    const effectiveSlotKey = rawSlotKey || (isNextMode ? 'departing' : 'arrived');

    const nodes = [];
    const sharedTextNodeMap = new Map();
    const voicelines = {};
    const edgeSet = new Set();
    const edges = [];

    const ensureSharedNode = (kind, text, slotPath) => {
      const clean = String(text || '').trim();
      if (!clean || PURE_PUNCT_RE.test(clean)) return null;
      const cacheKey = `${slotPath}::${kind}::${clean}`;
      if (sharedTextNodeMap.has(cacheKey)) return sharedTextNodeMap.get(cacheKey);
      const id = `tpl_${kind}_${sharedTextNodeMap.size + 1}`;
      const node = {
        id,
        label: kind === 'static' ? `固定段: ${clean.slice(0, 10)}` : `变量: ${clean.slice(0, 12)}`,
        text: clean,
        voiceId,
        speed: null,
        x: 60,
        y: 60,
        calibrationAudioId: null,
        relayMode: kind === 'static' ? 'relay' : null,
      };
      sharedTextNodeMap.set(cacheKey, node);
      nodes.push(node);
      return node;
    };

    const flattenSegments = (astList, vars, pathPrefix, out) => {
      for (let idx = 0; idx < astList.length; idx += 1) {
        const n = astList[idx];
        if (!n) continue;
        const p = pathPrefix ? `${pathPrefix}.${idx}` : `${idx}`;
        if (n.type === 'text') {
          const t = String(n.value || '').trim();
          if (t) out.push({ kind: 'static', text: t, slotPath: p, isPunct: PURE_PUNCT_RE.test(t) });
        } else if (n.type === 'var') {
          const v = resolveVar(vars, n.key);
          const clean = v !== undefined && v !== null ? String(v).trim() : '';
          if (clean) out.push({ kind: 'var', text: clean, varKey: n.key, slotPath: p, isPunct: false });
        } else if (n.type === 'if') {
          const ok = Boolean(resolveVar(vars, n.condition));
          flattenSegments(ok ? n.thenNodes : n.elseNodes, vars, `${p}.${ok ? 'then' : 'else'}`, out);
        }
      }
    };

    const mergePurePunctuation = (rawSegs) => {
      const merged = [];
      let pendingPrefixPunct = '';
      for (const seg of rawSegs) {
        if (seg.isPunct) {
          if (merged.length > 0) {
            merged[merged.length - 1].text += seg.text;
          } else {
            pendingPrefixPunct += seg.text;
          }
          continue;
        }
        merged.push({
          ...seg,
          text: pendingPrefixPunct ? `${pendingPrefixPunct}${seg.text}` : seg.text,
        });
        pendingPrefixPunct = '';
      }
      return merged;
    };

    const branchCount = isNextMode && list.length >= 2 ? list.length - 1 : list.length;
    for (let i = 0; i < branchCount; i += 1) {
      const vars = buildStationVars(list, i, lineName, lineEn, effectiveSlotKey);
      const rawSegs = [];
      flattenSegments(ast, vars, '', rawSegs);
      const segs = mergePurePunctuation(rawSegs);
      if (!segs.length) continue;

      const branchNodes = [];
      segs.forEach((seg) => {
        const node = ensureSharedNode(seg.kind, seg.text, seg.slotPath);
        if (node) branchNodes.push(node);
      });
      if (!branchNodes.length) continue;

      const branchKey = `voiceline_${i + 1}`;
      const branchEdges = [];
      for (let k = 0; k < branchNodes.length - 1; k += 1) {
        const fromId = branchNodes[k].id;
        const toId = branchNodes[k + 1].id;
        if (fromId === toId) continue;
        const e = { from: fromId, to: toId };
        branchEdges.push(e);
        const ek = `${e.from}->${e.to}`;
        if (!edgeSet.has(ek)) {
          edgeSet.add(ek);
          edges.push(e);
        }
      }
      voicelines[branchKey] = branchEdges;
      branchNodes.forEach((node, colIdx) => {
        node.x = 80 + colIdx * 280;
        node.y = 80 + i * 110;
      });
    }

    return { nodes, voicelines, edges };
  }

  // ==================== 浏览器弹窗交互控制 ====================

  const builderState = {
    activeSlot: 'departing',
    mode: 'visual', // 'visual' | 'source'
    simTransfer: 'auto', // 'auto' | 'with' | 'without'
    simTerminus: false,
    templates: { ...TEMPLATE_PRESETS[0].templates },
    stationsText: DEFAULT_STATIONS_TEXT,
    importedLineName: '大兴机场线',
    importedMeta: null,
  };

  function escHtml(s) {
    return String(s || '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function saveImportedTrainLcdTemplateContext(data) {
    if (!data || typeof data !== 'object') return;
    if (data.voiceTemplates && typeof data.voiceTemplates === 'object') {
      builderState.templates = { ...builderState.templates, ...data.voiceTemplates };
    }
    if (data.line) builderState.importedLineName = String(data.line);
    if (Array.isArray(data.stationsMeta) && data.stationsMeta.length > 0) {
      builderState.importedMeta = data.stationsMeta;
      builderState.stationsText = data.stationsMeta
        .map((st) => `${st.cn || ''}, ${st.en || ''}, ${(st.transfers || []).join('、')}, ${st.doorSide === 'auto' ? 'left' : (st.doorSide || 'left')}`)
        .join('\n');
    }
  }

  function resolveAstList(root, pathStr) {
    if (!pathStr) return root;
    const parts = pathStr.split('.');
    let cur = root;
    for (let i = 0; i < parts.length; i += 1) {
      const seg = parts[i];
      if (seg === 'then' || seg === 'else') continue;
      const idx = Number(seg);
      const node = cur?.[idx];
      if (!node || node.type !== 'if') return null;
      const br = parts[i + 1];
      if (br === 'then') cur = node.thenNodes;
      else if (br === 'else') cur = node.elseNodes;
      else return null;
    }
    return cur;
  }

  function resolveAstParentAndIndex(root, pathStr) {
    const parts = String(pathStr || '').split('.');
    const idx = Number(parts.pop());
    return { parentList: resolveAstList(root, parts.join('.')), idx };
  }

  function renderBlockFlowHtml(nodes, pathPrefix, isEnSlot) {
    const varLabel = (k) => TEMPLATE_VARIABLES.find((v) => v.key === k)?.shortLabel || k;
    const list = Array.isArray(nodes) ? nodes : [];
    if (!list.length) {
      return '<span class="tpl-builder-empty">空，点击下方按钮拼装积木</span>';
    }
    return list.map((node, idx) => {
      const p = pathPrefix ? `${pathPrefix}.${idx}` : `${idx}`;
      if (!node) return '';
      if (node.type === 'text') {
        const sz = Math.max(5, Math.min(28, String(node.value || '').length + 2));
        return `<span class="tpl-chip is-text">
          <input type="text" class="tpl-chip-input" data-tb-text="${p}" value="${escHtml(node.value || '')}" size="${sz}" aria-label="文本段">
          <button type="button" class="tpl-chip-del" data-tb-del="${p}" title="删除文本段" aria-label="删除文本段"><cgo-icon name="close" size="11"></cgo-icon></button>
        </span>`;
      }
      if (node.type === 'var') {
        return `<span class="tpl-chip is-var" title="变量：{{${escHtml(node.key)}}}">
          <cgo-icon name="tag" size="11"></cgo-icon>
          <span>${escHtml(varLabel(node.key))}</span>
          <button type="button" class="tpl-chip-del" data-tb-del="${p}" title="移除变量" aria-label="移除变量"><cgo-icon name="close" size="11"></cgo-icon></button>
        </span>`;
      }
      if (node.type === 'if') {
        const hasElse = Array.isArray(node.elseNodes) && node.elseNodes.length > 0;
        const condOpts = TEMPLATE_CONDITIONS.map((c) => `<option value="${escHtml(c.key)}"${c.key === node.condition ? ' selected' : ''}>${escHtml(c.label)}</option>`).join('');
        return `<div class="tpl-cond-card">
          <div class="tpl-cond-head">
            <span class="tpl-cond-title">
              <span>如果</span>
              <select class="cgo-native-input tpl-cond-select" data-tb-cond="${p}" aria-label="选择条件">${condOpts}</select>
            </span>
            <span class="tpl-cond-actions">
              <button type="button" class="tpl-add-btn" data-tb-toggle-else="${p}">${hasElse ? '删否则' : '加否则'}</button>
              <button type="button" class="tpl-chip-del" data-tb-del="${p}" title="删除条件块" aria-label="删除条件块"><cgo-icon name="close" size="12"></cgo-icon></button>
            </span>
          </div>
          <div class="tpl-branch-lbl">满足条件时播报：</div>
          <div class="tpl-flow">${renderBlockFlowHtml(node.thenNodes, `${p}.then`, isEnSlot)}</div>
          <div class="tpl-palette">
            <button type="button" class="tpl-add-btn" data-tb-add-text="${p}.then"><cgo-icon name="add" size="11"></cgo-icon><span>文本</span></button>
            <button type="button" class="tpl-add-btn" data-tb-add-var="${p}.then" data-var-key="${isEnSlot ? 'next.transfersEn' : 'next.transfers'}"><cgo-icon name="tag" size="11"></cgo-icon><span>换乘</span></button>
            <button type="button" class="tpl-add-btn" data-tb-add-var="${p}.then" data-var-key="${isEnSlot ? 'doorSideEn' : 'doorSideCn'}"><cgo-icon name="tag" size="11"></cgo-icon><span>开门侧</span></button>
          </div>
          ${hasElse ? `
            <div class="tpl-branch-lbl">否则播报：</div>
            <div class="tpl-flow">${renderBlockFlowHtml(node.elseNodes, `${p}.else`, isEnSlot)}</div>
            <div class="tpl-palette">
              <button type="button" class="tpl-add-btn" data-tb-add-text="${p}.else"><cgo-icon name="add" size="11"></cgo-icon><span>文本</span></button>
              <button type="button" class="tpl-add-btn" data-tb-add-var="${p}.else" data-var-key="${isEnSlot ? 'doorSideEn' : 'doorSideCn'}"><cgo-icon name="tag" size="11"></cgo-icon><span>开门侧</span></button>
            </div>
          ` : ''}
        </div>`;
      }
      return '';
    }).join('');
  }

  function renderTemplateBuilderBody() {
    const body = global.document?.getElementById('templateBuilderBody');
    if (!body) return;
    const slotKey = builderState.activeSlot;
    const slotMeta = SLOT_DEFS.find((d) => d.key === slotKey) || SLOT_DEFS[0];
    const isEnSlot = slotMeta.lang === 'en';
    const rawTpl = builderState.templates[slotKey] || '';
    const ast = parseBroadcastTemplate(rawTpl);
    const valRes = validateBroadcastTemplate(rawTpl);

    const stations = parseStationsText(builderState.stationsText);
    const sampleVars = buildStationVars(stations.length ? stations : parseStationsText(DEFAULT_STATIONS_TEXT), 0, builderState.importedLineName, 'Metro Line', slotKey);
    if (builderState.simTransfer === 'with') {
      sampleVars['next.transfers'] = '10号线、19号线';
      sampleVars['next.transfersEn'] = 'Line 10, Line 19';
      sampleVars['current.transfers'] = '10号线';
      sampleVars['current.transfersEn'] = 'Line 10';
    } else if (builderState.simTransfer === 'without') {
      sampleVars['next.transfers'] = '';
      sampleVars['next.transfersEn'] = '';
      sampleVars['current.transfers'] = '';
      sampleVars['current.transfersEn'] = '';
    }
    if (builderState.simTerminus) sampleVars.isTerminus = true;
    const previewOut = renderBroadcastText(rawTpl, sampleVars);

    const varBtns = TEMPLATE_VARIABLES
      .filter((v) => v.lang === (isEnSlot ? 'en' : 'zh'))
      .map((v) => `<button type="button" class="tpl-add-btn" data-tb-add-var="" data-var-key="${escHtml(v.key)}" title="插入 {{${escHtml(v.key)}}}"><cgo-icon name="tag" size="11"></cgo-icon><span>${escHtml(v.shortLabel)}</span></button>`)
      .join('');
    const transferCondKey = slotKey.startsWith('arrived')
      ? (isEnSlot ? 'current.transfersEn' : 'current.transfers')
      : (isEnSlot ? 'next.transfersEn' : 'next.transfers');

    body.innerHTML = `
      <div class="tpl-builder-grid">
        <div class="tpl-builder-col">
          <div class="tpl-builder-bar">
            <div class="tpl-slot-tabs" role="tablist" aria-label="播报场景">
              ${SLOT_DEFS.map((d) => `<button type="button" class="tpl-tab-btn${d.key === slotKey ? ' is-active' : ''}" data-tb-slot="${d.key}">${escHtml(d.label)}</button>`).join('')}
            </div>
          </div>
          <div class="tpl-builder-bar">
            <div class="tpl-preset-group">
              <select id="tbPresetSelect" class="cgo-native-input tpl-preset-select" aria-label="选择话术预设">
                ${TEMPLATE_PRESETS.map((p) => `<option value="${escHtml(p.id)}">${escHtml(p.label)}</option>`).join('')}
              </select>
              <button type="button" class="tpl-add-btn" id="tbApplyPresetBtn">套用预设</button>
            </div>
            <div class="tpl-mode-seg" role="group" aria-label="编辑模式">
              <button type="button" class="tpl-mode-btn${builderState.mode === 'visual' ? ' is-active' : ''}" data-tb-mode="visual" aria-pressed="${builderState.mode === 'visual'}">可视化拼装</button>
              <button type="button" class="tpl-mode-btn${builderState.mode === 'source' ? ' is-active' : ''}" data-tb-mode="source" aria-pressed="${builderState.mode === 'source'}">源码</button>
            </div>
          </div>

          ${builderState.mode === 'visual' ? `
            <div class="tpl-flow tpl-flow-root">${renderBlockFlowHtml(ast, '', isEnSlot)}</div>
            <div class="tpl-palette" role="toolbar" aria-label="点击按钮插入积木">
              <button type="button" class="tpl-add-btn" data-tb-add-text=""><cgo-icon name="add" size="11"></cgo-icon><span>文本</span></button>
              ${varBtns}
              <button type="button" class="tpl-add-btn is-cond" data-tb-add-cond="${transferCondKey}"><cgo-icon name="puzzle" size="11"></cgo-icon><span>若有换乘</span></button>
              <button type="button" class="tpl-add-btn is-cond" data-tb-add-cond="isTerminus"><cgo-icon name="puzzle" size="11"></cgo-icon><span>若为终点</span></button>
              <button type="button" class="tpl-add-btn is-cond" data-tb-add-cond="isDoorLeft"><cgo-icon name="puzzle" size="11"></cgo-icon><span>按开门侧</span></button>
            </div>
          ` : `
            <textarea id="tbSourceTextarea" class="cgo-native-input tpl-source-ta" rows="6">${escHtml(rawTpl)}</textarea>
          `}

          <div class="tpl-preview-box">
            <div class="tpl-preview-head">
              <strong>实时成句预览</strong>
              <span class="tpl-sim-switches">
                <button type="button" class="tpl-add-btn${builderState.simTransfer === 'auto' ? ' is-cond' : ''}" data-tb-sim-tsf="auto">按真实站</button>
                <button type="button" class="tpl-add-btn${builderState.simTransfer === 'with' ? ' is-cond' : ''}" data-tb-sim-tsf="with">有换乘</button>
                <button type="button" class="tpl-add-btn${builderState.simTransfer === 'without' ? ' is-cond' : ''}" data-tb-sim-tsf="without">无换乘</button>
                <button type="button" class="tpl-add-btn${builderState.simTerminus ? ' is-cond' : ''}" id="tbSimTermBtn">终点站</button>
              </span>
            </div>
            <div class="tpl-preview-text" id="tbPreviewText">${escHtml(previewOut || '（空）')}</div>
            <div class="tpl-warn" id="tbPreviewWarn"${valRes.valid ? ' hidden' : ''}><cgo-icon name="warning" size="12"></cgo-icon><span>${escHtml(valRes.warnings.join('；'))}</span></div>
          </div>
        </div>

        <div class="tpl-builder-col">
          <div class="tpl-builder-bar">
            <strong>线路站点清单（每行：站名, 英文, 换乘, 开门侧）</strong>
            <span class="tpl-cond-actions">
              <button type="button" class="tpl-add-btn" id="tbLoadSampleStations">样例线路</button>
              ${builderState.importedMeta ? '<button type="button" class="tpl-add-btn is-cond" id="tbLoadImportedStations">载入 TrainLCD 数据</button>' : ''}
            </span>
          </div>
          <textarea id="tbStationsTextarea" class="cgo-native-input tpl-stations-ta" rows="10" placeholder="站名, 英文名, 换乘线路(顿号分隔), left/right/both">${escHtml(builderState.stationsText)}</textarea>
          <div class="tpl-builder-hint">
            <cgo-icon name="sparkle" size="13"></cgo-icon>
            <span>生成后将自动复用相同的固定播报短语节点，并仅在满足条件（如有换乘）时连接对应分支。</span>
          </div>
          <div class="tpl-builder-footer">
            <cgo-button variant="secondary" size="sm" onclick="closeTemplateBuilderModal()">取消</cgo-button>
            <cgo-button variant="primary" size="sm" icon="route" id="tbGenerateGraphBtn">一键生成连线拓扑到画布</cgo-button>
          </div>
        </div>
      </div>
    `;

    bindTemplateBuilderEvents(body);
  }

  function updateBuilderPreviewDom() {
    const slotKey = builderState.activeSlot;
    const rawTpl = builderState.templates[slotKey] || '';
    const stations = parseStationsText(builderState.stationsText);
    const sampleVars = buildStationVars(stations.length ? stations : parseStationsText(DEFAULT_STATIONS_TEXT), 0, builderState.importedLineName, 'Metro Line', slotKey);
    if (builderState.simTransfer === 'with') {
      sampleVars['next.transfers'] = '10号线、19号线';
      sampleVars['next.transfersEn'] = 'Line 10, Line 19';
      sampleVars['current.transfers'] = '10号线';
      sampleVars['current.transfersEn'] = 'Line 10';
    } else if (builderState.simTransfer === 'without') {
      sampleVars['next.transfers'] = '';
      sampleVars['next.transfersEn'] = '';
      sampleVars['current.transfers'] = '';
      sampleVars['current.transfersEn'] = '';
    }
    if (builderState.simTerminus) sampleVars.isTerminus = true;
    const textEl = global.document?.getElementById('tbPreviewText');
    if (textEl) textEl.textContent = renderBroadcastText(rawTpl, sampleVars) || '（空）';
    const warnEl = global.document?.getElementById('tbPreviewWarn');
    if (warnEl) {
      const valRes = validateBroadcastTemplate(rawTpl);
      warnEl.hidden = valRes.valid;
      const span = warnEl.querySelector('span');
      if (span) span.textContent = valRes.warnings.join('；');
    }
  }

  function mutateCurrentAst(fn, rerender = true) {
    const slotKey = builderState.activeSlot;
    const ast = parseBroadcastTemplate(builderState.templates[slotKey] || '');
    fn(ast);
    builderState.templates[slotKey] = serializeBroadcastTemplate(ast);
    if (rerender) renderTemplateBuilderBody();
  }

  function bindTemplateBuilderEvents(body) {
    body.querySelectorAll('[data-tb-slot]').forEach((btn) => {
      btn.addEventListener('click', () => {
        builderState.activeSlot = btn.getAttribute('data-tb-slot') || 'departing';
        renderTemplateBuilderBody();
      });
    });
    body.querySelectorAll('[data-tb-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        builderState.mode = btn.getAttribute('data-tb-mode') === 'source' ? 'source' : 'visual';
        renderTemplateBuilderBody();
      });
    });
    body.querySelector('#tbApplyPresetBtn')?.addEventListener('click', () => {
      const pid = body.querySelector('#tbPresetSelect')?.value || 'beijing';
      const p = TEMPLATE_PRESETS.find((x) => x.id === pid);
      if (p) {
        builderState.templates = { ...p.templates };
        renderTemplateBuilderBody();
      }
    });
    body.querySelectorAll('[data-tb-sim-tsf]').forEach((btn) => {
      btn.addEventListener('click', () => {
        builderState.simTransfer = btn.getAttribute('data-tb-sim-tsf') || 'auto';
        renderTemplateBuilderBody();
      });
    });
    body.querySelector('#tbSimTermBtn')?.addEventListener('click', () => {
      builderState.simTerminus = !builderState.simTerminus;
      renderTemplateBuilderBody();
    });
    body.querySelector('#tbSourceTextarea')?.addEventListener('input', (e) => {
      builderState.templates[builderState.activeSlot] = e.target.value;
      updateBuilderPreviewDom();
    });
    body.querySelector('#tbSourceTextarea')?.addEventListener('change', () => renderTemplateBuilderBody());
    body.querySelector('#tbStationsTextarea')?.addEventListener('input', (e) => {
      builderState.stationsText = e.target.value;
    });
    body.querySelector('#tbLoadSampleStations')?.addEventListener('click', () => {
      builderState.stationsText = DEFAULT_STATIONS_TEXT;
      builderState.importedLineName = '大兴机场线';
      renderTemplateBuilderBody();
    });
    body.querySelector('#tbLoadImportedStations')?.addEventListener('click', () => {
      if (Array.isArray(builderState.importedMeta)) {
        builderState.stationsText = builderState.importedMeta
          .map((st) => `${st.cn || ''}, ${st.en || ''}, ${(st.transfers || []).join('、')}, ${st.doorSide === 'auto' ? 'left' : (st.doorSide || 'left')}`)
          .join('\n');
        renderTemplateBuilderBody();
      }
    });
    body.querySelectorAll('[data-tb-text]').forEach((inp) => {
      const p = inp.getAttribute('data-tb-text');
      inp.addEventListener('input', () => {
        inp.size = Math.max(5, Math.min(28, inp.value.length + 2));
        mutateCurrentAst((ast) => {
          const { parentList, idx } = resolveAstParentAndIndex(ast, p);
          if (parentList?.[idx] && parentList[idx].type === 'text') parentList[idx].value = inp.value;
        }, false);
        updateBuilderPreviewDom();
      });
      inp.addEventListener('change', () => renderTemplateBuilderBody());
    });
    body.querySelectorAll('[data-tb-del]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const p = btn.getAttribute('data-tb-del');
        mutateCurrentAst((ast) => {
          const { parentList, idx } = resolveAstParentAndIndex(ast, p);
          if (parentList && idx >= 0 && idx < parentList.length) parentList.splice(idx, 1);
        });
      });
    });
    body.querySelectorAll('[data-tb-cond]').forEach((sel) => {
      sel.addEventListener('change', () => {
        const p = sel.getAttribute('data-tb-cond');
        mutateCurrentAst((ast) => {
          const { parentList, idx } = resolveAstParentAndIndex(ast, p);
          if (parentList?.[idx] && parentList[idx].type === 'if') parentList[idx].condition = sel.value;
        });
      });
    });
    body.querySelectorAll('[data-tb-toggle-else]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const p = btn.getAttribute('data-tb-toggle-else');
        const isEn = SLOT_DEFS.find((d) => d.key === builderState.activeSlot)?.lang === 'en';
        mutateCurrentAst((ast) => {
          const { parentList, idx } = resolveAstParentAndIndex(ast, p);
          const n = parentList?.[idx];
          if (!n || n.type !== 'if') return;
          n.elseNodes = (Array.isArray(n.elseNodes) && n.elseNodes.length > 0) ? [] : [{ type: 'text', value: isEn ? ' ' : '。' }];
        });
      });
    });
    body.querySelectorAll('[data-tb-add-text]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const p = btn.getAttribute('data-tb-add-text') || '';
        mutateCurrentAst((ast) => {
          const list = resolveAstList(ast, p);
          if (list) list.push({ type: 'text', value: '，' });
        });
      });
    });
    body.querySelectorAll('[data-tb-add-var]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const p = btn.getAttribute('data-tb-add-var') || '';
        const k = btn.getAttribute('data-var-key') || 'next.cn';
        mutateCurrentAst((ast) => {
          const list = resolveAstList(ast, p);
          if (list) list.push({ type: 'var', key: k });
        });
      });
    });
    body.querySelectorAll('[data-tb-add-cond]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const ck = btn.getAttribute('data-tb-add-cond') || 'next.transfers';
        const isEn = SLOT_DEFS.find((d) => d.key === builderState.activeSlot)?.lang === 'en';
        const meta = TEMPLATE_CONDITIONS.find((c) => c.key === ck);
        const defThen = isEn && meta?.defaultThenEn ? meta.defaultThenEn : (meta?.defaultThen || [{ type: 'text', value: '' }]);
        mutateCurrentAst((ast) => {
          ast.push({
            type: 'if',
            condition: ck,
            thenNodes: defThen.map((n) => ({ ...n })),
            elseNodes: [],
          });
        });
      });
    });
    body.querySelector('#tbGenerateGraphBtn')?.addEventListener('click', () => {
      const stations = parseStationsText(builderState.stationsText);
      if (!stations.length) {
        global.showToast?.('请至少输入一座车站', 'warning');
        return;
      }
      const tplStr = builderState.templates[builderState.activeSlot] || '';
      const compiled = compileTemplateToVoiceGraph(tplStr, stations, {
        lineName: builderState.importedLineName,
        slotKey: builderState.activeSlot,
      });
      if (typeof global.loadGraphFromJson === 'function') {
        global.loadGraphFromJson(compiled);
        if (typeof global.autoLayoutNodes === 'function') global.autoLayoutNodes();
        if (typeof global.resolveGraphBranches === 'function') global.resolveGraphBranches();
        if (typeof global.renderPhrasesTable === 'function') global.renderPhrasesTable();
      }
      closeTemplateBuilderModal();
      const bCount = Object.keys(compiled.voicelines || {}).length;
      global.showToast?.(`已按条件模板生成 ${compiled.nodes.length} 个短语节点与 ${bCount} 条播报支路`, 'success');
    });
  }

  function onTemplateBuilderKeydown(e) {
    if (e.key === 'Escape') {
      closeTemplateBuilderModal();
    }
  }

  function openTemplateBuilderModal() {
    const overlay = global.document?.getElementById('templateBuilderOverlay');
    if (!overlay) return;
    overlay.style.display = 'block';
    overlay.classList.remove('hidden');
    overlay.classList.add('open');
    global.document?.addEventListener?.('keydown', onTemplateBuilderKeydown);
    renderTemplateBuilderBody();
  }

  function closeTemplateBuilderModal(e) {
    const overlay = global.document?.getElementById('templateBuilderOverlay');
    if (!overlay) return;
    if (e && e.target && e.target !== overlay && !e.target.closest?.('.dialog-close-btn')) {
      return;
    }
    overlay.classList.remove('open');
    overlay.classList.add('hidden');
    overlay.style.display = 'none';
    global.document?.removeEventListener?.('keydown', onTemplateBuilderKeydown);
  }

  const api = Object.freeze({
    TEMPLATE_VARIABLES,
    TEMPLATE_CONDITIONS,
    TEMPLATE_PRESETS,
    SLOT_DEFS,
    parseBroadcastTemplate,
    serializeBroadcastTemplate,
    validateBroadcastTemplate,
    renderBroadcastText,
    parseStationsText,
    buildStationVars,
    compileTemplateToVoiceGraph,
    saveImportedTrainLcdTemplateContext,
    openTemplateBuilderModal,
    closeTemplateBuilderModal,
  });

  global.CGoVoiceTemplateBuilder = api;
  global.openTemplateBuilderModal = openTemplateBuilderModal;
  global.closeTemplateBuilderModal = closeTemplateBuilderModal;
  global.saveImportedTrainLcdTemplateContext = saveImportedTrainLcdTemplateContext;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
