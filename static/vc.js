/**
 * CGo Voice - 双引擎声线重配 (Zero-Shot VC) 与全站 TTS 语气停顿矫正前端模块
 * 严格遵循纯原生 Web 标准与 CGoUI <cgo-icon> 规范，无打包构建依赖。
 */

const vcState = {
  status: null,
  calibration: null,
  engine: 'chatterbox',
  sourceMode: 'upload',        // 'upload' | 'record' | 'mobile'
  sourceBlob: null,
  sourceMobileDraftId: null,
  sourcePreviewUrl: null,
  sourceDuration: 0,
  targetMode: 'library',       // 'library' | 'upload'
  targetBlob: null,
  targetPreviewUrl: null,
  activeTaskId: null,
  activePollTimer: null,
  lastResult: null,
  abMode: 'after',             // 'before' | 'after'
  chatterboxPollTimer: null,
  seedVcPollTimer: null,

  // 全局语气矫正弹窗状态
  globalCalBlob: null,
  globalCalPreviewUrl: null,
  compareResult: null,
  configSaveTimer: null,

  // 节点级实录精确矫正弹窗状态
  nodeCalTargetId: null,
  nodeCalBlob: null,
  nodeCalPreviewUrl: null,
  nodeCalMobileDraftId: null,
};

function _vcFormatDuration(sec) {
  const s = Number(sec);
  if (!Number.isFinite(s) || s <= 0) return '0.0 秒';
  if (s >= 60) {
    const m = Math.floor(s / 60);
    const rem = Math.round(s % 60);
    return `${m}分${String(rem).padStart(2, '0')}秒`;
  }
  return `${s.toFixed(1)} 秒`;
}

function _vcEstimateBlobDuration(blob, callback) {
  if (!blob) {
    callback(0);
    return;
  }
  const url = URL.createObjectURL(blob);
  const audio = new Audio();
  audio.preload = 'metadata';
  const done = (dur) => {
    URL.revokeObjectURL(url);
    callback(Number.isFinite(dur) ? dur : 0);
  };
  audio.onloadedmetadata = () => done(audio.duration);
  audio.onerror = () => done(0);
  audio.src = url;
}

// ==========================================================================
// 1. 状态探针与配置同步
// ==========================================================================

async function refreshVcStatus(showFeedback = false) {
  try {
    const [vcRes, calRes] = await Promise.all([
      apiFetch('/api/vc/status'),
      apiFetch('/api/calibration/config'),
    ]);
    if (vcRes.ok) {
      vcState.status = await vcRes.json();
      const cfg = vcState.status.config || {};
      vcState.engine = cfg.vc_engine || 'chatterbox';
      _applyVcConfigToControls(cfg);
      _renderVcEngineCards();
    }
    if (calRes.ok) {
      vcState.calibration = await calRes.json();
      _renderTitleCalibrationIndicator();
      _renderGlobalCalibrationState();
    }
    _updateVcStatusBar();
    if (showFeedback) showToast('声线重配引擎状态已刷新', 'info');
  } catch (e) {
    if (showFeedback) showToast('无法获取声线重配状态：' + e.message, 'danger');
  }
}
window.refreshVcStatus = refreshVcStatus;

function _applyVcConfigToControls(cfg) {
  const setVal = (id, val) => {
    const el = document.getElementById(id);
    if (el && val !== undefined && val !== null) el.value = String(val);
  };
  const setChk = (id, val) => {
    const el = document.getElementById(id);
    if (el) el.checked = Boolean(val);
  };
  setVal('vcCbSteps', cfg.chatterbox_steps ?? 10);
  setVal('vcCbChunkSec', cfg.chatterbox_chunk_sec ?? 20);
  setVal('vcSeedMode', cfg.seed_vc_mode || 'v2');
  setVal('vcSeedSteps', cfg.seed_vc_steps ?? 25);
  setVal('vcSeedLengthAdjust', cfg.seed_vc_length_adjust ?? 1.0);
  setVal('vcSeedIntelCfg', cfg.seed_vc_intelligibility_cfg ?? 0.7);
  setVal('vcSeedSimCfg', cfg.seed_vc_similarity_cfg ?? 0.7);
  setChk('vcSeedConvertStyle', cfg.seed_vc_convert_style);
  setChk('vcSeedF0Condition', cfg.seed_vc_f0_condition);
  setChk('vcSeedAutoF0Adjust', cfg.seed_vc_auto_f0_adjust);
  setVal('vcSeedSemiToneShift', cfg.seed_vc_semi_tone_shift ?? 0);

  setVal('seedVcPluginDirInput', cfg.seed_vc_plugin_dir || '');
  setVal('seedVcPythonInput', cfg.seed_vc_python || '');

  const calEng = document.getElementById('calEngineSelect');
  if (calEng) calEng.value = cfg.vc_engine || 'chatterbox';
  onVcSeedModeChange();
  updateVcParamReadouts();
}

function updateVcParamReadouts() {
  const pairs = [
    ['vcCbSteps', 'vcCbStepsVal', ' 步'],
    ['vcCbChunkSec', 'vcCbChunkSecVal', ' 秒'],
    ['vcSeedSteps', 'vcSeedStepsVal', ' 步'],
    ['vcSeedLengthAdjust', 'vcSeedLengthAdjustVal', 'x'],
    ['vcSeedIntelCfg', 'vcSeedIntelCfgVal', ''],
    ['vcSeedSimCfg', 'vcSeedSimCfgVal', ''],
    ['vcSeedSemiToneShift', 'vcSeedSemiToneShiftVal', ' 半音'],
  ];
  pairs.forEach(([inputId, outId, suffix]) => {
    const inp = document.getElementById(inputId);
    const out = document.getElementById(outId);
    if (inp && out) out.innerText = `${inp.value}${suffix}`;
  });
}
window.updateVcParamReadouts = updateVcParamReadouts;

function _renderVcEngineCards() {
  const st = vcState.status;
  const cbCard = document.getElementById('vcEngineCard_chatterbox');
  const svCard = document.getElementById('vcEngineCard_seedvc');
  const cbPanel = document.getElementById('vcParams_chatterbox');
  const svPanel = document.getElementById('vcParams_seedvc');
  const isSeed = vcState.engine === 'seed-vc';

  if (cbCard) cbCard.classList.toggle('active', !isSeed);
  if (svCard) svCard.classList.toggle('active', isSeed);
  if (cbPanel) cbPanel.classList.toggle('hidden', isSeed);
  if (svPanel) svPanel.classList.toggle('hidden', !isSeed);

  const cbBadge = document.getElementById('vcCbStatusBadge');
  const cbAction = document.getElementById('vcCbSetupBtn');
  if (cbBadge && st?.chatterbox) {
    if (st.chatterbox.ready) {
      cbBadge.setAttribute('variant', 'success');
      cbBadge.innerText = '已就绪';
      cbAction?.classList.add('hidden');
    } else if (st.chatterbox.runtime_ready) {
      cbBadge.setAttribute('variant', 'warning');
      cbBadge.innerText = '缺底模 (1.0GB)';
      cbAction?.classList.remove('hidden');
    } else {
      cbBadge.setAttribute('variant', 'warning');
      cbBadge.innerText = '待安装';
      cbAction?.classList.remove('hidden');
    }
  }

  const svBadge = document.getElementById('vcSeedStatusBadge');
  if (svBadge && st?.seed_vc) {
    if (st.seed_vc.ready) {
      svBadge.setAttribute('variant', 'success');
      svBadge.innerText = '已就绪 (外挂)';
    } else if (st.seed_vc.installed) {
      svBadge.setAttribute('variant', 'warning');
      svBadge.innerText = '缺隔离环境';
    } else {
      svBadge.setAttribute('variant', 'info');
      svBadge.innerText = '未安装 (可选)';
    }
  }
}

function _updateVcStatusBar() {
  const engBadge = document.getElementById('vcStatusEngineBadge');
  const cbBadge = document.getElementById('vcStatusCbBadge');
  const svBadge = document.getElementById('vcStatusSeedBadge');
  if (engBadge) {
    engBadge.innerText = vcState.engine === 'seed-vc' ? 'Seed-VC (外挂)' : 'Chatterbox-VC (内置)';
  }
  if (cbBadge && vcState.status?.chatterbox) {
    const ok = vcState.status.chatterbox.ready;
    cbBadge.setAttribute('variant', ok ? 'success' : 'warning');
    cbBadge.innerText = ok ? '就绪' : '待下载';
  }
  if (svBadge && vcState.status?.seed_vc) {
    const ok = vcState.status.seed_vc.ready;
    svBadge.setAttribute('variant', ok ? 'success' : 'info');
    svBadge.innerText = ok ? '就绪' : '未安装';
  }
}

function selectVcEngine(engine, persist = true) {
  vcState.engine = engine === 'seed-vc' ? 'seed-vc' : 'chatterbox';
  _renderVcEngineCards();
  _updateVcStatusBar();
  const calEng = document.getElementById('calEngineSelect');
  if (calEng) calEng.value = vcState.engine;
  if (persist) {
    apiFetch('/api/vc/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ vc_engine: vcState.engine }),
    }).catch(() => { });
  }
}
window.selectVcEngine = selectVcEngine;

function onVcSeedModeChange() {
  const mode = document.getElementById('vcSeedMode')?.value || 'v2';
  const isV1 = mode === 'v1_f0';
  document.getElementById('vcSeedV2Options')?.classList.toggle('hidden', isV1);
  document.getElementById('vcSeedV1Options')?.classList.toggle('hidden', !isV1);
}
window.onVcSeedModeChange = onVcSeedModeChange;

function collectCurrentVcConfigPayload() {
  return {
    vc_engine: vcState.engine,
    chatterbox_steps: parseInt(document.getElementById('vcCbSteps')?.value || '10', 10),
    chatterbox_chunk_sec: parseFloat(document.getElementById('vcCbChunkSec')?.value || '20'),
    seed_vc_mode: document.getElementById('vcSeedMode')?.value || 'v2',
    seed_vc_steps: parseInt(document.getElementById('vcSeedSteps')?.value || '25', 10),
    seed_vc_length_adjust: parseFloat(document.getElementById('vcSeedLengthAdjust')?.value || '1.0'),
    seed_vc_intelligibility_cfg: parseFloat(document.getElementById('vcSeedIntelCfg')?.value || '0.7'),
    seed_vc_similarity_cfg: parseFloat(document.getElementById('vcSeedSimCfg')?.value || '0.7'),
    seed_vc_convert_style: Boolean(document.getElementById('vcSeedConvertStyle')?.checked),
    seed_vc_f0_condition: Boolean(document.getElementById('vcSeedF0Condition')?.checked),
    seed_vc_auto_f0_adjust: Boolean(document.getElementById('vcSeedAutoF0Adjust')?.checked),
    seed_vc_semi_tone_shift: parseInt(document.getElementById('vcSeedSemiToneShift')?.value || '0', 10),
  };
}

function schedulePersistVcConfig() {
  if (vcState.configSaveTimer) clearTimeout(vcState.configSaveTimer);
  vcState.configSaveTimer = setTimeout(() => {
    vcState.configSaveTimer = null;
    apiFetch('/api/vc/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(collectCurrentVcConfigPayload()),
    }).catch(() => { });
  }, 400);
}
window.schedulePersistVcConfig = schedulePersistVcConfig;

function refreshVcTargetVoiceOptions() {
  const sel = document.getElementById('vcTargetVoiceSelect');
  if (!sel) return;
  const voices = state.voices || [];
  const prev = sel.value || state.selectedVoiceId || '';
  sel.innerHTML = voices.map(v => (
    `<option value="${escapeHtml(v.id)}" ${v.id === prev ? 'selected' : ''}>${escapeHtml(v.name)}</option>`
  )).join('');
}
window.refreshVcTargetVoiceOptions = refreshVcTargetVoiceOptions;

function previewVcSelectedTargetVoice() {
  const sel = document.getElementById('vcTargetVoiceSelect');
  const voice = (state.voices || []).find(v => v.id === sel?.value);
  if (!voice) {
    showToast('当前音色库暂无可试听音色', 'warning');
    return;
  }
  playVoiceAudio(null, voice.audio_filename);
}
window.previewVcSelectedTargetVoice = previewVcSelectedTargetVoice;

// ==========================================================================
// 2. 声线重配工坊（独立 VC Studio）输入控制
// ==========================================================================

function switchVcSourceMode(mode) {
  vcState.sourceMode = ['upload', 'record', 'mobile'].includes(mode) ? mode : 'upload';
  ['upload', 'record', 'mobile'].forEach(m => {
    document.getElementById(`vcSrcTab_${m}`)?.classList.toggle('active', vcState.sourceMode === m);
    document.getElementById(`vcSrcArea_${m}`)?.classList.toggle('hidden', vcState.sourceMode !== m);
  });
  if (vcState.sourceMode === 'mobile') {
    refreshVcMobileDraftOptions();
  }
}
window.switchVcSourceMode = switchVcSourceMode;

function switchVcTargetMode(mode) {
  vcState.targetMode = mode === 'upload' ? 'upload' : 'library';
  document.getElementById('vcTgtTab_library')?.classList.toggle('active', vcState.targetMode === 'library');
  document.getElementById('vcTgtTab_upload')?.classList.toggle('active', vcState.targetMode === 'upload');
  document.getElementById('vcTgtArea_library')?.classList.toggle('hidden', vcState.targetMode !== 'library');
  document.getElementById('vcTgtArea_upload')?.classList.toggle('hidden', vcState.targetMode !== 'upload');
}
window.switchVcTargetMode = switchVcTargetMode;

function _setVcSourceBlob(blob, labelText = '') {
  if (vcState.sourcePreviewUrl) {
    URL.revokeObjectURL(vcState.sourcePreviewUrl);
    vcState.sourcePreviewUrl = null;
  }
  vcState.sourceBlob = blob;
  vcState.sourceMobileDraftId = null;

  const wrap = document.getElementById('vcSourcePreviewWrap');
  const player = document.getElementById('vcSourcePreviewPlayer');
  const metaEl = document.getElementById('vcSourceMetaText');
  if (!blob) {
    if (player) { player.pause(); player.src = ''; }
    wrap?.classList.add('hidden');
    if (metaEl) metaEl.innerText = '尚未选择源音频';
    return;
  }

  const url = URL.createObjectURL(blob);
  vcState.sourcePreviewUrl = url;
  if (player) player.src = url;
  wrap?.classList.remove('hidden');

  _vcEstimateBlobDuration(blob, (dur) => {
    vcState.sourceDuration = dur;
    const chunkSec = parseFloat(document.getElementById('vcCbChunkSec')?.value || '20') || 20;
    const estChunks = dur > 0 ? Math.max(1, Math.ceil(dur / chunkSec)) : 1;
    const sizeMb = (blob.size / (1024 * 1024)).toFixed(2);
    const nameStr = labelText || blob.name || '已录制音频';
    if (metaEl) {
      metaEl.innerText = `${nameStr} · ${sizeMb} MB${dur > 0 ? ` · ${_vcFormatDuration(dur)}（内置模式预估 ${estChunks} 段智能分块）` : ''}`;
    }
  });
}

function handleVcSourceFile(event) {
  const file = event.target?.files?.[0];
  if (!file) return;
  _setVcSourceBlob(file, file.name);
}
window.handleVcSourceFile = handleVcSourceFile;

function handleVcSourceDrop(event) {
  event.preventDefault();
  event.currentTarget?.classList.remove('is-dragover');
  const file = event.dataTransfer?.files?.[0];
  if (!file) return;
  _setVcSourceBlob(file, file.name);
}
window.handleVcSourceDrop = handleVcSourceDrop;

function handleVcTargetFile(event) {
  const file = event.target?.files?.[0];
  if (!file) return;
  if (vcState.targetPreviewUrl) {
    URL.revokeObjectURL(vcState.targetPreviewUrl);
    vcState.targetPreviewUrl = null;
  }
  vcState.targetBlob = file;
  const wrap = document.getElementById('vcTargetPreviewWrap');
  const player = document.getElementById('vcTargetPreviewPlayer');
  if (player) {
    const url = URL.createObjectURL(file);
    vcState.targetPreviewUrl = url;
    player.src = url;
  }
  wrap?.classList.remove('hidden');
}
window.handleVcTargetFile = handleVcTargetFile;

const vcSourceRecorder = createRecorderController({
  canvasId: 'vcSourceVisualizer',
  timerId: 'vcSourceTimer',
  fftSize: 96,
  bgColor: '#0b1219',
  onStart: () => {
    const btn = document.getElementById('vcSourceRecordBtn');
    if (btn) btn.innerText = '停止录音';
  },
  onStop: () => {
    const btn = document.getElementById('vcSourceRecordBtn');
    if (btn) btn.innerText = '重新录制';
  },
  onCaptured: (blob) => _setVcSourceBlob(blob, '麦克风实录音频'),
  onError: (e) => showToast('无法访问麦克风：' + e.message, 'danger'),
});

function toggleVcSourceRecording() {
  return vcSourceRecorder.toggle();
}
window.toggleVcSourceRecording = toggleVcSourceRecording;

async function refreshVcMobileDraftOptions(selectId = null) {
  const sel = document.getElementById('vcMobileDraftSelect');
  if (!sel) return;
  try {
    const res = await apiFetch('/api/mobile/drafts');
    if (!res.ok) return;
    const data = await res.json();
    const takes = (data.drafts || []).filter(d => d.type === 'take');
    window._cachedMobileDrafts = data.drafts || [];
    if (takes.length === 0) {
      sel.innerHTML = '<option value="">收件箱暂无移动端补录干声</option>';
      return;
    }
    sel.innerHTML = takes.map(d => (
      `<option value="${escapeHtml(d.id)}" ${d.id === selectId ? 'selected' : ''}>${escapeHtml(d.title || '补录干声')}${d.transcript ? ` — ${escapeHtml(d.transcript.slice(0, 16))}` : ''}</option>`
    )).join('');
    if (selectId) onVcMobileDraftSelected(selectId);
    else if (!vcState.sourceMobileDraftId && takes.length > 0) onVcMobileDraftSelected(takes[0].id);
  } catch (e) {
    console.warn('refreshVcMobileDraftOptions error:', e);
  }
}
window.refreshVcMobileDraftOptions = refreshVcMobileDraftOptions;

function onVcMobileDraftSelected(draftId) {
  if (!draftId) {
    vcState.sourceMobileDraftId = null;
    return;
  }
  const draft = (window._cachedMobileDrafts || []).find(d => d.id === draftId && d.type === 'take');
  if (!draft) return;
  vcState.sourceBlob = null;
  vcState.sourceMobileDraftId = draft.id;
  if (vcState.sourcePreviewUrl) {
    URL.revokeObjectURL(vcState.sourcePreviewUrl);
    vcState.sourcePreviewUrl = null;
  }
  const wrap = document.getElementById('vcSourcePreviewWrap');
  const player = document.getElementById('vcSourcePreviewPlayer');
  const metaEl = document.getElementById('vcSourceMetaText');
  if (player && draft.audio_url) player.src = apiMediaUrl(draft.audio_url);
  wrap?.classList.remove('hidden');
  if (metaEl) metaEl.innerText = `移动端补录干声：${draft.title || draft.id}`;
}
window.onVcMobileDraftSelected = onVcMobileDraftSelected;

function sendMobileDraftToVc(draftId) {
  switchRibbonTab('vc');
  switchVcSourceMode('mobile');
  refreshVcMobileDraftOptions(draftId);
  const dialog = document.getElementById('desktopMobileSyncDialog');
  if (dialog && dialog.open) dialog.close();
  showToast('已将该移动端补录干声载入声线重配工坊', 'success');
}
window.sendMobileDraftToVc = sendMobileDraftToVc;

function clearVcSourceAudio() {
  _setVcSourceBlob(null);
  const fileEl = document.getElementById('vcSourceFileInput');
  if (fileEl) fileEl.value = '';
}
window.clearVcSourceAudio = clearVcSourceAudio;

// ==========================================================================
// 3. 执行声线重配任务与 A/B 试听
// ==========================================================================

async function startVcConversion() {
  if (!vcState.sourceBlob && !vcState.sourceMobileDraftId) {
    showToast('请先上传、录制或从移动端导入待转换的源音频！', 'warning');
    return;
  }

  const fd = new FormData();
  if (vcState.sourceBlob) {
    const ext = _getBlobExtension(vcState.sourceBlob);
    fd.append('source_audio', vcState.sourceBlob, vcState.sourceBlob.name || `source.${ext}`);
  } else {
    fd.append('mobile_draft_id', vcState.sourceMobileDraftId);
  }

  if (vcState.targetMode === 'upload') {
    if (!vcState.targetBlob) {
      showToast('请先上传目标音色参考音频！', 'warning');
      return;
    }
    const tExt = _getBlobExtension(vcState.targetBlob);
    fd.append('target_audio', vcState.targetBlob, vcState.targetBlob.name || `target.${tExt}`);
    const saveChk = document.getElementById('vcSaveTargetAsVoice');
    const saveName = (document.getElementById('vcTargetVoiceName')?.value || '').trim();
    if (saveChk?.checked) {
      fd.append('save_target_as_voice', 'true');
      fd.append('target_voice_name', saveName);
    }
  } else {
    const voiceId = document.getElementById('vcTargetVoiceSelect')?.value || state.selectedVoiceId || '';
    if (!voiceId) {
      showToast('请选择目标音色！', 'warning');
      return;
    }
    fd.append('target_voice_id', voiceId);
  }

  fd.append('engine', vcState.engine);
  fd.append('chatterbox_steps', document.getElementById('vcCbSteps')?.value || '10');
  fd.append('chatterbox_chunk_sec', document.getElementById('vcCbChunkSec')?.value || '20');
  fd.append('seed_vc_mode', document.getElementById('vcSeedMode')?.value || 'v2');
  fd.append('seed_vc_steps', document.getElementById('vcSeedSteps')?.value || '25');
  fd.append('seed_vc_length_adjust', document.getElementById('vcSeedLengthAdjust')?.value || '1.0');
  fd.append('seed_vc_intelligibility_cfg', document.getElementById('vcSeedIntelCfg')?.value || '0.7');
  fd.append('seed_vc_similarity_cfg', document.getElementById('vcSeedSimCfg')?.value || '0.7');
  fd.append('seed_vc_convert_style', document.getElementById('vcSeedConvertStyle')?.checked ? 'true' : 'false');
  fd.append('seed_vc_f0_condition', document.getElementById('vcSeedF0Condition')?.checked ? 'true' : 'false');
  fd.append('seed_vc_auto_f0_adjust', document.getElementById('vcSeedAutoF0Adjust')?.checked ? 'true' : 'false');
  fd.append('seed_vc_semi_tone_shift', document.getElementById('vcSeedSemiToneShift')?.value || '0');

  if (vcState.configSaveTimer) {
    clearTimeout(vcState.configSaveTimer);
    vcState.configSaveTimer = null;
  }
  apiFetch('/api/vc/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(collectCurrentVcConfigPayload()),
  }).catch(() => { });

  const btn = document.getElementById('vcStartConvertBtn');
  const progWrap = document.getElementById('vcProgressWrap');
  const progStep = document.getElementById('vcProgressStep');
  const progPct = document.getElementById('vcProgressPct');
  const progFill = document.getElementById('vcProgressFill');
  if (btn) btn.disabled = true;
  if (progWrap) progWrap.classList.remove('hidden');
  if (progStep) progStep.innerText = '正在上传并提交声线重配任务...';
  if (progPct) progPct.innerText = '5%';
  if (progFill) progFill.style.transform = 'scaleX(0.05)';

  try {
    const res = await apiFetch('/api/vc/convert', { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || `HTTP ${res.status}`);
    }
    if (data.saved_voice) {
      await loadVoices();
      showToast(`目标参考音色「${data.saved_voice.name}」已同步保存到音色库`, 'info');
    }
    vcState.activeTaskId = data.task_id;
    _pollVcTask(data.task_id);
  } catch (e) {
    if (btn) btn.disabled = false;
    if (progStep) progStep.innerText = `启动失败: ${e.message}`;
    showToast('启动声线重配失败：' + e.message, 'danger');
  }
}
window.startVcConversion = startVcConversion;

function _pollVcTask(taskId) {
  if (vcState.activePollTimer) {
    clearInterval(vcState.activePollTimer);
    vcState.activePollTimer = null;
  }
  if (vcState.configSaveTimer) {
    clearTimeout(vcState.configSaveTimer);
    vcState.configSaveTimer = null;
  }
  apiFetch('/api/vc/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(collectCurrentVcConfigPayload()),
  }).catch(() => { });

  const btn = document.getElementById('vcStartConvertBtn');
  const progStep = document.getElementById('vcProgressStep');
  const progPct = document.getElementById('vcProgressPct');
  const progFill = document.getElementById('vcProgressFill');

  vcState.activePollTimer = pollTaskStatus(taskId, {
    intervalMs: 500,
    onTick: (task) => {
      const pct = Math.max(0, Math.min(100, Math.round((task.progress || 0) * 100)));
      if (progStep) progStep.innerText = task.step_desc || '正在执行声线重配...';
      if (progPct) progPct.innerText = `${pct}%`;
      if (progFill) progFill.style.transform = `scaleX(${(pct / 100).toFixed(3)})`;
    },
    onCompleted: (task) => {
      vcState.activePollTimer = null;
      if (btn) btn.disabled = false;
      vcState.lastResult = task;
      _renderVcResult(task);
      showToast(`声线重配完成（耗时 ${task.elapsed || '-'} 秒）`, 'success');
    },
    onError: (task) => {
      vcState.activePollTimer = null;
      if (btn) btn.disabled = false;
      if (progStep) progStep.innerText = `失败: ${task.error || '未知错误'}`;
      showToast('声线重配失败：' + (task.error || '未知错误'), 'danger', 5000);
    },
    onAbort: (reason) => {
      vcState.activePollTimer = null;
      if (btn) btn.disabled = false;
      showToast('任务轮询中断：' + reason, 'warning');
    },
  });
}

function _renderVcResult(task) {
  const wrap = document.getElementById('vcResultCard');
  const meta = document.getElementById('vcResultMeta');
  const dl = document.getElementById('vcDownloadResultLink');
  if (wrap) wrap.classList.remove('hidden');
  if (meta) {
    const engLabel = task.engine === 'seed-vc' ? 'Seed-VC (外挂)' : 'Chatterbox-VC (内置)';
    meta.innerText = `引擎：${engLabel} · 目标：${task.target_name || '-'} · 时长：${_vcFormatDuration(task.duration)} · 分块：${task.chunks || 1} 段 · 耗时：${task.elapsed || '-'} 秒`;
  }
  if (dl && task.audio_url) {
    dl.href = apiMediaUrl(task.audio_url);
    dl.download = `cgovoice_vc_${task.task_id}.wav`;
  }
  switchVcAbTrack('after', false);
}

function switchVcAbTrack(mode, autoPlay = true) {
  vcState.abMode = mode === 'before' ? 'before' : 'after';
  const task = vcState.lastResult;
  if (!task) return;
  const player = document.getElementById('vcAbAudioPlayer');
  const btnBefore = document.getElementById('vcAbBtnBefore');
  const btnAfter = document.getElementById('vcAbBtnAfter');
  if (btnBefore) btnBefore.classList.toggle('active', vcState.abMode === 'before');
  if (btnAfter) btnAfter.classList.toggle('active', vcState.abMode === 'after');
  if (!player) return;

  const targetUrl = vcState.abMode === 'before' ? task.source_audio_url : task.audio_url;
  if (!targetUrl) return;
  const prevTime = player.currentTime || 0;
  player.src = apiMediaUrl(targetUrl);
  player.onloadedmetadata = () => {
    if (prevTime > 0 && player.duration && prevTime < player.duration) {
      player.currentTime = prevTime;
    }
    if (autoPlay) player.play().catch(() => { });
  };
}
window.switchVcAbTrack = switchVcAbTrack;

function loadVcResultIntoMasterPlayer() {
  const task = vcState.lastResult;
  if (!task || !task.audio_url) {
    showToast('暂无可播放的重配结果', 'warning');
    return;
  }
  loadMasterAudio(task.audio_url, `声线重配_${task.target_name || task.task_id}`);
}
window.loadVcResultIntoMasterPlayer = loadVcResultIntoMasterPlayer;

async function promoteVcSourceToGlobalCalibration() {
  const task = vcState.lastResult;
  if (!task || !task.task_id) {
    showToast('请先完成一次声线重配，或直接打开「全局语气矫正」上传范本录音', 'warning');
    return;
  }
  const fd = new FormData();
  fd.append('output_task_id', task.task_id);
  fd.append('enabled', 'true');
  try {
    const res = await apiFetch('/api/calibration/global', { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    vcState.calibration = data.calibration;
    _renderTitleCalibrationIndicator();
    _renderGlobalCalibrationState();
    showToast('已将该源录音设为全局 TTS 语气与停顿矫正范本并开启！', 'success');
  } catch (e) {
    showToast('设为全局范本失败：' + e.message, 'danger');
  }
}
window.promoteVcSourceToGlobalCalibration = promoteVcSourceToGlobalCalibration;

// ==========================================================================
// 4. 内置 Chatterbox-VC 一键部署与外挂 Seed-VC 插件管理
// ==========================================================================

async function triggerChatterboxSetup() {
  const mirror = document.getElementById('modelMirrorSelect')?.value ?? 'https://hf-mirror.com';
  const fd = new FormData();
  fd.append('mirror', mirror);
  const btn = document.getElementById('vcCbSetupBtn');
  const hubBtn = document.getElementById('startVcDownloadBtn');
  if (btn) btn.disabled = true;
  if (hubBtn) hubBtn.disabled = true;

  try {
    if (btn) btn.innerText = '正在启动...';
    const inlineWrap = document.getElementById('vcCbInlineProgressWrap');
    const inlineText = document.getElementById('vcCbInlineProgressText');
    const inlineBar = document.getElementById('vcCbInlineProgressBar');
    if (inlineWrap) inlineWrap.classList.remove('hidden');
    if (inlineText) inlineText.innerText = '正在连接镜像源...';
    if (inlineBar) inlineBar.style.transform = 'scaleX(0.05)';

    const res = await apiFetch('/api/vc/chatterbox/setup', { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    showToast(data.message || '已开始部署内置 Chatterbox-VC', 'info');
    const progRow = document.getElementById('modelDownloadProgressRow');
    if (progRow) progRow.style.display = 'block';
    _pollChatterboxSetup();
  } catch (e) {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = '<cgo-icon name="download" size="12"></cgo-icon> 一键下载底模 (1.0GB)';
    }
    if (hubBtn) hubBtn.disabled = false;
    document.getElementById('vcCbInlineProgressWrap')?.classList.add('hidden');
    showToast('启动 Chatterbox-VC 部署失败：' + e.message, 'danger');
  }
}
window.triggerChatterboxSetup = triggerChatterboxSetup;

function _pollChatterboxSetup() {
  if (vcState.chatterboxPollTimer) clearInterval(vcState.chatterboxPollTimer);
  vcState.chatterboxPollTimer = setInterval(async () => {
    try {
      const res = await apiFetch('/api/vc/chatterbox/setup-progress');
      const data = await res.json();
      const textEl = document.getElementById('modelProgressText');
      const pctEl = document.getElementById('modelProgressPct');
      const barEl = document.getElementById('modelProgressBar');
      const inlineWrap = document.getElementById('vcCbInlineProgressWrap');
      const inlineText = document.getElementById('vcCbInlineProgressText');
      const inlineBar = document.getElementById('vcCbInlineProgressBar');
      const btn = document.getElementById('vcCbSetupBtn');
      const hubBtn = document.getElementById('startVcDownloadBtn');
      const pct = Math.max(0, Math.min(100, Number(data.progress) || 0));

      if (textEl) textEl.innerText = data.message;
      if (pctEl) pctEl.innerText = `${pct}%`;
      if (barEl) barEl.style.width = `${pct}%`;
      if (inlineWrap) inlineWrap.classList.remove('hidden');
      if (inlineText) inlineText.innerText = `${data.message} (${pct}%)`;
      if (inlineBar) inlineBar.style.transform = `scaleX(${(pct / 100).toFixed(3)})`;
      if (btn) btn.innerText = `正在下载 ${pct}%`;

      if (data.status === 'success') {
        clearInterval(vcState.chatterboxPollTimer);
        vcState.chatterboxPollTimer = null;
        if (btn) {
          btn.disabled = false;
          btn.innerHTML = '<cgo-icon name="download" size="12"></cgo-icon> 一键下载底模 (1.0GB)';
        }
        if (hubBtn) hubBtn.disabled = false;
        if (inlineWrap) inlineWrap.classList.add('hidden');
        showToast('内置 Chatterbox-VC 底模已就绪！', 'success');
        await refreshVcStatus(false);
        if (typeof checkModelHubStatus === 'function') checkModelHubStatus(false);
      } else if (data.status === 'failed') {
        clearInterval(vcState.chatterboxPollTimer);
        vcState.chatterboxPollTimer = null;
        if (btn) {
          btn.disabled = false;
          btn.innerHTML = '<cgo-icon name="refresh" size="12"></cgo-icon> 重试下载底模';
        }
        if (hubBtn) hubBtn.disabled = false;
        if (inlineText) inlineText.innerText = data.message || '部署失败';
        showToast(data.message || 'Chatterbox-VC 部署失败', 'danger', 5000);
      }
    } catch (_) { }
  }, 1000);
}

function openSeedVcPluginModal() {
  const overlay = document.getElementById('seedVcPluginOverlay');
  if (!overlay) return;
  overlay.style.display = 'block';
  refreshVcStatus(false);
}
window.openSeedVcPluginModal = openSeedVcPluginModal;

function closeSeedVcPluginModal(e) {
  if (e && e.target && e.target !== document.getElementById('seedVcPluginOverlay') && !e.target.classList.contains('dialog-close-btn')) {
    return;
  }
  const overlay = document.getElementById('seedVcPluginOverlay');
  if (overlay) overlay.style.display = 'none';
}
window.closeSeedVcPluginModal = closeSeedVcPluginModal;

function switchSeedVcModalTab(tab) {
  const isInstall = tab !== 'bind';
  document.getElementById('seedTabInstall')?.classList.toggle('active', isInstall);
  document.getElementById('seedTabBind')?.classList.toggle('active', !isInstall);
  document.getElementById('seedPanelInstall')?.classList.toggle('hidden', !isInstall);
  document.getElementById('seedPanelBind')?.classList.toggle('hidden', isInstall);
}
window.switchSeedVcModalTab = switchSeedVcModalTab;

async function triggerSeedVcInstall() {
  const repoUrl = document.getElementById('seedVcRepoSelect')?.value || 'https://github.com/Plachtaa/seed-vc.git';
  const mirror = document.getElementById('seedVcMirrorSelect')?.value ?? 'https://hf-mirror.com';
  const fd = new FormData();
  fd.append('repo_url', repoUrl);
  fd.append('mirror', mirror);

  const btn = document.getElementById('seedVcInstallBtn');
  const progRow = document.getElementById('seedVcInstallProgressRow');
  if (btn) btn.disabled = true;
  if (progRow) progRow.classList.remove('hidden');
  try {
    const res = await apiFetch('/api/vc/plugins/seed-vc/install', { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    showToast(data.message || 'Seed-VC 外挂隔离安装已启动', 'info');
    _pollSeedVcInstall();
  } catch (e) {
    if (btn) btn.disabled = false;
    showToast('启动安装失败：' + e.message, 'danger');
  }
}
window.triggerSeedVcInstall = triggerSeedVcInstall;

function _pollSeedVcInstall() {
  if (vcState.seedVcPollTimer) clearInterval(vcState.seedVcPollTimer);
  vcState.seedVcPollTimer = setInterval(async () => {
    try {
      const res = await apiFetch('/api/vc/plugins/seed-vc/install-progress');
      const data = await res.json();
      const textEl = document.getElementById('seedVcProgressText');
      const pctEl = document.getElementById('seedVcProgressPct');
      const barEl = document.getElementById('seedVcProgressBar');
      const btn = document.getElementById('seedVcInstallBtn');

      if (textEl) textEl.innerText = data.message;
      if (pctEl) pctEl.innerText = `${data.progress}%`;
      if (barEl) barEl.style.width = `${data.progress}%`;

      if (data.status === 'success') {
        clearInterval(vcState.seedVcPollTimer);
        vcState.seedVcPollTimer = null;
        if (btn) btn.disabled = false;
        showToast('Seed-VC 外挂安装成功！', 'success');
        await refreshVcStatus(false);
      } else if (data.status === 'failed') {
        clearInterval(vcState.seedVcPollTimer);
        vcState.seedVcPollTimer = null;
        if (btn) btn.disabled = false;
        showToast(data.message || 'Seed-VC 安装失败', 'danger', 5000);
      }
    } catch (_) { }
  }, 1000);
}

async function saveSeedVcLocalPaths() {
  const pluginDir = (document.getElementById('seedVcPluginDirInput')?.value || '').trim();
  const pythonPath = (document.getElementById('seedVcPythonInput')?.value || '').trim();
  try {
    const res = await apiFetch('/api/vc/plugins/seed-vc/configure', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ plugin_dir: pluginDir, python_path: pythonPath }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    showToast(data.seed_vc?.ready ? 'Seed-VC 外挂路径校验通过并已保存！' : '路径已保存，请确认解释器环境可用', data.seed_vc?.ready ? 'success' : 'warning');
    await refreshVcStatus(false);
  } catch (e) {
    showToast('保存外挂路径失败：' + e.message, 'danger');
  }
}
window.saveSeedVcLocalPaths = saveSeedVcLocalPaths;

// ==========================================================================
// 5. 全局 TTS 语气与停顿矫正弹窗
// ==========================================================================

function _renderTitleCalibrationIndicator() {
  const btn = document.getElementById('titleCalibrationBtn');
  const txt = document.getElementById('titleCalibrationText');
  if (!btn || !txt) return;
  const enabled = Boolean(vcState.calibration?.global_enabled);
  btn.classList.toggle('cal-active', enabled);
  txt.innerText = enabled ? '语气矫正: 已开启' : '语气矫正: 关闭';
}

function _renderGlobalCalibrationState() {
  const cal = vcState.calibration;
  const toggle = document.getElementById('calGlobalEnabledToggle');
  const badge = document.getElementById('calGlobalStatusBadge');
  const savedWrap = document.getElementById('calSavedAudioWrap');
  const savedPlayer = document.getElementById('calSavedAudioPlayer');
  const savedPrompt = document.getElementById('calPromptTextInput');
  const clearBtn = document.getElementById('calClearGlobalBtn');
  if (!cal) return;

  if (toggle) toggle.checked = Boolean(cal.global_enabled);
  if (badge) {
    if (cal.global_enabled) {
      badge.setAttribute('variant', 'success');
      badge.innerText = `已开启 (${_vcFormatDuration(cal.global_audio_duration)})`;
    } else if (cal.global_audio_url) {
      badge.setAttribute('variant', 'warning');
      badge.innerText = '已配置未启用';
    } else {
      badge.setAttribute('variant', 'info');
      badge.innerText = '未配置范本';
    }
  }
  if (savedWrap && savedPlayer) {
    if (cal.global_audio_url) {
      savedWrap.classList.remove('hidden');
      const ver = cal.global_audio_mtime || Date.now();
      const sep = cal.global_audio_url.includes('?') ? '&' : '?';
      savedPlayer.src = apiMediaUrl(`${cal.global_audio_url}${sep}v=${encodeURIComponent(String(ver))}`);
      clearBtn?.classList.remove('hidden');
    } else {
      savedWrap.classList.add('hidden');
      savedPlayer.src = '';
      clearBtn?.classList.add('hidden');
    }
  }
  if (savedPrompt && !vcState.globalCalBlob && cal.global_prompt_text) {
    savedPrompt.value = cal.global_prompt_text;
  }
}

async function openCalibrationModal() {
  const overlay = document.getElementById('calibrationOverlay');
  if (!overlay) return;
  overlay.style.display = 'block';
  await refreshVcStatus(false);
}
window.openCalibrationModal = openCalibrationModal;

function closeCalibrationModal(e) {
  if (e && e.target && e.target !== document.getElementById('calibrationOverlay') && !e.target.classList.contains('dialog-close-btn')) {
    return;
  }
  const overlay = document.getElementById('calibrationOverlay');
  if (overlay) {
    overlay.querySelectorAll('audio').forEach(a => { a.pause(); });
    overlay.style.display = 'none';
  }
}
window.closeCalibrationModal = closeCalibrationModal;

const calGlobalRecorder = createRecorderController({
  canvasId: 'calGlobalVisualizer',
  timerId: 'calGlobalTimer',
  fftSize: 64,
  bgColor: '#0b1219',
  onStart: () => {
    const btn = document.getElementById('calGlobalRecordBtn');
    if (btn) btn.innerText = '停止录音';
  },
  onStop: () => {
    const btn = document.getElementById('calGlobalRecordBtn');
    if (btn) btn.innerText = '重新录制';
  },
  onCaptured: (blob) => _setGlobalCalBlob(blob),
  onError: (e) => showToast('无法访问麦克风：' + e.message, 'danger'),
});

function toggleCalGlobalRecording() {
  return calGlobalRecorder.toggle();
}
window.toggleCalGlobalRecording = toggleCalGlobalRecording;

function _setGlobalCalBlob(blob) {
  if (vcState.globalCalPreviewUrl) {
    URL.revokeObjectURL(vcState.globalCalPreviewUrl);
    vcState.globalCalPreviewUrl = null;
  }
  vcState.globalCalBlob = blob;
  const wrap = document.getElementById('calNewPreviewWrap');
  const player = document.getElementById('calNewPreviewPlayer');
  if (blob && wrap && player) {
    const url = URL.createObjectURL(blob);
    vcState.globalCalPreviewUrl = url;
    player.src = url;
    wrap.classList.remove('hidden');
    // 首次录制/上传范本时自动预勾选启用开关，避免保存后仍是关闭态
    if (!vcState.calibration?.global_audio_url) {
      const toggle = document.getElementById('calGlobalEnabledToggle');
      if (toggle) toggle.checked = true;
    }
  } else {
    wrap?.classList.add('hidden');
  }
}

function handleCalGlobalFile(event) {
  const file = event.target?.files?.[0];
  if (!file) return;
  _setGlobalCalBlob(file);
  event.target.value = '';
}
window.handleCalGlobalFile = handleCalGlobalFile;

async function autoTranscribeGlobalCal() {
  if (!vcState.globalCalBlob) {
    showToast('请先录制或上传示范音频', 'warning');
    return;
  }
  const promptEl = document.getElementById('calPromptTextInput');
  if (promptEl) promptEl.placeholder = '正在调用 FunASR 识别示范台词...';
  try {
    const fd = new FormData();
    fd.append('audio_file', vcState.globalCalBlob, `guide.${_getBlobExtension(vcState.globalCalBlob)}`);
    const res = await apiFetch('/api/transcribe', { method: 'POST', body: fd });
    const data = await res.json();
    if (res.ok && data.status === 'success' && data.text) {
      if (promptEl) promptEl.value = data.text;
      showToast('示范台词识别完成', 'success');
    } else {
      showToast(data.error || '未能识别出有效台词', 'warning');
    }
  } catch (e) {
    showToast('识别失败：' + e.message, 'danger');
  }
}
window.autoTranscribeGlobalCal = autoTranscribeGlobalCal;

async function saveGlobalCalibration() {
  const promptText = (document.getElementById('calPromptTextInput')?.value || '').trim();
  const engine = document.getElementById('calEngineSelect')?.value || vcState.engine;
  const toggleEl = document.getElementById('calGlobalEnabledToggle');
  const hadSavedGuide = Boolean(vcState.calibration?.global_audio_url);
  const enabled = vcState.globalCalBlob && !hadSavedGuide
    ? (toggleEl ? Boolean(toggleEl.checked) : true)
    : Boolean(toggleEl?.checked ?? false);

  try {
    await apiFetch('/api/vc/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ vc_engine: engine }),
    });
    vcState.engine = engine;

    if (vcState.globalCalBlob) {
      const fd = new FormData();
      fd.append('audio_file', vcState.globalCalBlob, `guide.${_getBlobExtension(vcState.globalCalBlob)}`);
      fd.append('prompt_text', promptText);
      fd.append('enabled', enabled ? 'true' : 'false');
      const res = await apiFetch('/api/calibration/global', { method: 'POST', body: fd });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      vcState.calibration = data.calibration;
      _setGlobalCalBlob(null);
    } else {
      const res = await apiFetch('/api/vc/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ global_prompt_text: promptText, global_enabled: enabled }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      await refreshVcStatus(false);
    }
    _renderTitleCalibrationIndicator();
    _renderGlobalCalibrationState();
    _updateVcStatusBar();
    showToast('全局语气与停顿矫正配置已保存', 'success');
  } catch (e) {
    showToast('保存失败：' + e.message, 'danger');
  }
}
window.saveGlobalCalibration = saveGlobalCalibration;

async function onToggleGlobalCalibration(checked) {
  // 已选中待保存的新示范音频但尚未点击保存时，先本地保留勾选状态
  if (checked && !vcState.calibration?.global_audio_url && vcState.globalCalBlob) {
    showToast('已勾选启用，点击「保存配置」后正式生效', 'info');
    return;
  }
  try {
    const res = await apiFetch('/api/calibration/global/toggle', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: Boolean(checked) }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const toggle = document.getElementById('calGlobalEnabledToggle');
      if (toggle) toggle.checked = false;
      throw new Error(data.detail || `HTTP ${res.status}`);
    }
    vcState.calibration = data.calibration;
    _renderTitleCalibrationIndicator();
    _renderGlobalCalibrationState();
    showToast(checked ? '已开启全局 TTS 语气与停顿矫正' : '已关闭全局 TTS 语气与停顿矫正', 'info');
  } catch (e) {
    showToast(e.message, 'warning');
  }
}
window.onToggleGlobalCalibration = onToggleGlobalCalibration;

async function clearGlobalCalibration() {
  if (!confirm('确定要清除全局语气示范音频并关闭矫正吗？')) return;
  try {
    const res = await apiFetch('/api/calibration/global', { method: 'DELETE' });
    const data = await res.json();
    vcState.calibration = data.calibration;
    _setGlobalCalBlob(null);
    const promptEl = document.getElementById('calPromptTextInput');
    if (promptEl) promptEl.value = '';
    _renderTitleCalibrationIndicator();
    _renderGlobalCalibrationState();
    showToast('已清除全局语气范本', 'info');
  } catch (e) {
    showToast('清除失败：' + e.message, 'danger');
  }
}
window.clearGlobalCalibration = clearGlobalCalibration;

async function runCalibrationCompare() {
  const text = (document.getElementById('calCompareTextInput')?.value || '').trim();
  if (!text) {
    showToast('请输入用于对比试听的测试句', 'warning');
    return;
  }
  const btn = document.getElementById('calCompareRunBtn');
  if (btn) btn.disabled = true;
  try {
    const res = await apiFetch('/api/calibration/compare', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text,
        voice_id: state.selectedVoiceId || null,
        speed: getGlobalSpeed(),
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    vcState.compareResult = data;
    const wrap = document.getElementById('calComparePlayersWrap');
    const rawP = document.getElementById('calCompareRawPlayer');
    const calP = document.getElementById('calCompareCalPlayer');
    if (rawP) rawP.src = apiMediaUrl(data.raw_audio_url);
    if (calP) calP.src = apiMediaUrl(data.calibrated_audio_url);
    wrap?.classList.remove('hidden');
    showToast('对比试听已生成，请分别点击播放感受语气停顿差异', 'success');
  } catch (e) {
    showToast('对比试听生成失败：' + e.message, 'danger', 4500);
  } finally {
    if (btn) btn.disabled = false;
  }
}
window.runCalibrationCompare = runCalibrationCompare;

// ==========================================================================
// 6. 节点/短语级 1 对 1 实录精确矫正弹窗
// ==========================================================================

async function openNodeCalibrationModal(nodeId) {
  const node = (graphState.nodes || []).find(n => n.id === nodeId);
  if (!node) return;
  vcState.nodeCalTargetId = nodeId;
  vcState.nodeCalBlob = null;
  vcState.nodeCalMobileDraftId = null;

  const titleEl = document.getElementById('nodeCalModalTitle');
  const textEl = document.getElementById('nodeCalModalText');
  const badgeEl = document.getElementById('nodeCalCurrentBadge');
  const clearBtn = document.getElementById('nodeCalClearBtn');
  const savedWrap = document.getElementById('nodeCalSavedPreviewWrap');
  const savedPlayer = document.getElementById('nodeCalSavedPreviewPlayer');
  const newWrap = document.getElementById('nodeCalNewPreviewWrap');

  if (titleEl) titleEl.innerText = `单短语精确矫正 · ${node.label || node.id}`;
  if (textEl) textEl.innerText = node.text || '（空文本）';
  if (newWrap) newWrap.classList.add('hidden');

  if (node.calibrationAudioId) {
    if (badgeEl) {
      badgeEl.setAttribute('variant', 'success');
      badgeEl.innerText = '已绑定实录矫正';
    }
    clearBtn?.classList.remove('hidden');
    if (savedWrap && savedPlayer) {
      savedWrap.classList.remove('hidden');
      savedPlayer.src = apiMediaUrl(`/calibrations/${node.calibrationAudioId}.wav`);
    }
  } else {
    if (badgeEl) {
      badgeEl.setAttribute('variant', 'info');
      badgeEl.innerText = '未绑定（走文字朗读）';
    }
    clearBtn?.classList.add('hidden');
    savedWrap?.classList.add('hidden');
  }

  // 加载移动端补录干声供选择
  const mobSel = document.getElementById('nodeCalMobileDraftSelect');
  if (mobSel) {
    try {
      const res = await apiFetch('/api/mobile/drafts');
      const data = await res.json();
      const takes = (data.drafts || []).filter(d => d.type === 'take');
      mobSel.innerHTML = `<option value="">-- 可选：从移动端补录干声选取 --</option>` + takes.map(d => (
        `<option value="${escapeHtml(d.id)}">${escapeHtml(d.title || '补录干声')}</option>`
      )).join('');
    } catch (_) { }
  }

  const overlay = document.getElementById('nodeCalibrationOverlay');
  if (overlay) overlay.style.display = 'block';
}
window.openNodeCalibrationModal = openNodeCalibrationModal;

function closeNodeCalibrationModal(e) {
  if (e && e.target && e.target !== document.getElementById('nodeCalibrationOverlay') && !e.target.classList.contains('dialog-close-btn')) {
    return;
  }
  const overlay = document.getElementById('nodeCalibrationOverlay');
  if (overlay) {
    overlay.querySelectorAll('audio').forEach(a => { a.pause(); });
    overlay.style.display = 'none';
  }
}
window.closeNodeCalibrationModal = closeNodeCalibrationModal;

const nodeCalRecorder = createRecorderController({
  canvasId: 'nodeCalVisualizer',
  timerId: 'nodeCalTimer',
  fftSize: 64,
  bgColor: '#0b1219',
  onStart: () => {
    const btn = document.getElementById('nodeCalRecordBtn');
    if (btn) btn.innerText = '停止录音';
  },
  onStop: () => {
    const btn = document.getElementById('nodeCalRecordBtn');
    if (btn) btn.innerText = '重新录制';
  },
  onCaptured: (blob) => _setNodeCalBlob(blob),
  onError: (e) => showToast('无法访问麦克风：' + e.message, 'danger'),
});

function toggleNodeCalRecording() {
  return nodeCalRecorder.toggle();
}
window.toggleNodeCalRecording = toggleNodeCalRecording;

function _setNodeCalBlob(blob) {
  if (vcState.nodeCalPreviewUrl) {
    URL.revokeObjectURL(vcState.nodeCalPreviewUrl);
    vcState.nodeCalPreviewUrl = null;
  }
  vcState.nodeCalBlob = blob;
  vcState.nodeCalMobileDraftId = null;
  const wrap = document.getElementById('nodeCalNewPreviewWrap');
  const player = document.getElementById('nodeCalNewPreviewPlayer');
  if (blob && wrap && player) {
    const url = URL.createObjectURL(blob);
    vcState.nodeCalPreviewUrl = url;
    player.src = url;
    wrap.classList.remove('hidden');
  } else {
    wrap?.classList.add('hidden');
  }
}

function handleNodeCalFile(event) {
  const file = event.target?.files?.[0];
  if (!file) return;
  _setNodeCalBlob(file);
  event.target.value = '';
}
window.handleNodeCalFile = handleNodeCalFile;

function onNodeCalMobileDraftSelect(draftId) {
  vcState.nodeCalMobileDraftId = draftId || null;
  if (draftId) {
    vcState.nodeCalBlob = null;
    document.getElementById('nodeCalNewPreviewWrap')?.classList.add('hidden');
  }
}
window.onNodeCalMobileDraftSelect = onNodeCalMobileDraftSelect;

async function saveNodeCalibration(options = {}) {
  const keepModalOpen = Boolean(options && options.keepModalOpen);
  const nodeId = vcState.nodeCalTargetId;
  const node = (graphState.nodes || []).find(n => n.id === nodeId);
  if (!node) return false;
  if (!vcState.nodeCalBlob && !vcState.nodeCalMobileDraftId) {
    showToast('请先录制、上传或选择一段移动端补录干声', 'warning');
    return false;
  }
  const fd = new FormData();
  fd.append('label', node.label || node.id);
  if (vcState.nodeCalBlob) {
    fd.append('audio_file', vcState.nodeCalBlob, `node_cal.${_getBlobExtension(vcState.nodeCalBlob)}`);
  } else {
    fd.append('mobile_draft_id', vcState.nodeCalMobileDraftId);
  }
  const btn = document.getElementById('nodeCalSaveBtn');
  if (btn) btn.disabled = true;
  try {
    const res = await apiFetch('/api/calibration/node', { method: 'POST', body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);

    // 若此前绑定过旧录音，静默清理
    const prevId = node.calibrationAudioId;
    node.calibrationAudioId = data.calibration_audio_id;
    if (prevId && prevId !== data.calibration_audio_id) {
      apiFetch(`/api/calibration/node/${encodeURIComponent(prevId)}`, { method: 'DELETE' }).catch(() => { });
    }
    vcState.nodeCalBlob = null;
    vcState.nodeCalMobileDraftId = null;
    renderCanvasNodes();
    renderWires();
    renderPhrasesTable();
    if (!keepModalOpen) {
      closeNodeCalibrationModal();
    } else {
      const badgeEl = document.getElementById('nodeCalCurrentBadge');
      if (badgeEl) {
        badgeEl.setAttribute('variant', 'success');
        badgeEl.innerText = '已绑定实录矫正';
      }
      document.getElementById('nodeCalClearBtn')?.classList.remove('hidden');
      const savedWrap = document.getElementById('nodeCalSavedPreviewWrap');
      const savedPlayer = document.getElementById('nodeCalSavedPreviewPlayer');
      if (savedWrap && savedPlayer) {
        savedWrap.classList.remove('hidden');
        savedPlayer.src = apiMediaUrl(`/calibrations/${data.calibration_audio_id}.wav`);
      }
      document.getElementById('nodeCalNewPreviewWrap')?.classList.add('hidden');
    }
    showToast(`短语「${node.label}」已绑定实录精确矫正！合成时将直接换声并保留停顿。`, 'success');
    return true;
  } catch (e) {
    showToast('绑定实录矫正失败：' + e.message, 'danger');
    return false;
  } finally {
    if (btn) btn.disabled = false;
  }
}
window.saveNodeCalibration = saveNodeCalibration;

async function clearNodeCalibration() {
  const nodeId = vcState.nodeCalTargetId;
  const node = (graphState.nodes || []).find(n => n.id === nodeId);
  if (!node || !node.calibrationAudioId) return;
  const oldId = node.calibrationAudioId;
  node.calibrationAudioId = null;
  try {
    await apiFetch(`/api/calibration/node/${encodeURIComponent(oldId)}`, { method: 'DELETE' });
  } catch (_) { }
  renderCanvasNodes();
  renderWires();
  renderPhrasesTable();
  closeNodeCalibrationModal();
  showToast(`已移除短语「${node.label}」的实录矫正，恢复常规文字朗读`, 'info');
}
window.clearNodeCalibration = clearNodeCalibration;

async function previewNodeCalibrationConverted() {
  const nodeId = vcState.nodeCalTargetId;
  if (!nodeId) return;
  if (vcState.nodeCalBlob || vcState.nodeCalMobileDraftId) {
    const ok = await saveNodeCalibration({ keepModalOpen: true });
    if (!ok) return;
  }
  await previewSinglePhrase(nodeId);
}
window.previewNodeCalibrationConverted = previewNodeCalibrationConverted;
