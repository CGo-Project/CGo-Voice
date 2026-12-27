/**
 * CGo Voice - 移动端伴侣壳层、桌面协同收件箱与启动入口
 */

// ==========================================================================
// 移动端伴侣模式 (Mobile Companion) & 桌面端协同收件箱
// ==========================================================================
const RECENT_ENDPOINTS_KEY = 'cgo_voice_recent_endpoints';

const mobileState = {
  activeTab: 'capture',
  captureMode: 'clone',
  capturedBlob: null,
  capturePreviewUrl: null,
  pathPollTimer: null,
  isSynthesizingPath: false,
  guideMode: 'lan',
  drag: {
    active: false,
    nodeId: null,
    pointerId: null
  }
};

function isMobilePlatform() {
  if (typeof navigator === 'undefined') return false;
  const ua = navigator.userAgent || '';
  if (navigator.userAgentData && navigator.userAgentData.mobile === true) return true;
  if (/iPhone|iPad|iPod|Android|HarmonyOS|OpenHarmony|HMSCore|Mobile|Tablet|Phone|Windows Phone/i.test(ua)) return true;
  return navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1 && !window.MSStream;
}

function isMobileMode() {
  const narrow = Boolean(window.matchMedia && window.matchMedia('(max-width: 768px)').matches);
  return isMobilePlatform() || narrow;
}

function syncMobileModeAttr() {
  const root = document.documentElement;
  if (!root) return;
  if (isMobilePlatform()) root.setAttribute('data-mobile-platform', 'true');
  else root.removeAttribute('data-mobile-platform');

  if (isMobileMode()) root.setAttribute('data-mobile-mode', 'true');
  else root.removeAttribute('data-mobile-mode');
}

function syncThemeColorMeta() {
  const theme = document.documentElement.getAttribute('data-theme');
  const lightMeta = document.querySelector('meta[name="theme-color"][media*="light"]');
  const darkMeta = document.querySelector('meta[name="theme-color"][media*="dark"]');
  if (theme === 'dark') {
    if (lightMeta) lightMeta.setAttribute('content', '#1f2020');
    if (darkMeta) darkMeta.setAttribute('content', '#1f2020');
  } else if (theme === 'light') {
    if (lightMeta) lightMeta.setAttribute('content', '#ffffff');
    if (darkMeta) darkMeta.setAttribute('content', '#ffffff');
  } else {
    if (lightMeta) lightMeta.setAttribute('content', '#ffffff');
    if (darkMeta) darkMeta.setAttribute('content', '#1f2020');
  }
}

function initThemeColorSync() {
  syncThemeColorMeta();
  const observer = new MutationObserver(syncThemeColorMeta);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
}

function initDialogClosedByFallback() {
  if ('closedBy' in HTMLDialogElement.prototype) return;
  const isOutside = (e, dialog) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  document.querySelectorAll('dialog[closedby="any"]').forEach(dialog => {
    let pressedOutside = false;
    dialog.addEventListener('pointerdown', (e) => {
      pressedOutside = isOutside(e, dialog);
    });
    dialog.addEventListener('pointerup', (e) => {
      if (pressedOutside && isOutside(e, dialog)) dialog.close();
      pressedOutside = false;
    });
  });
}

function _getDefaultMobileInputEndpoint() {
  let saved = '';
  try { saved = (localStorage.getItem(API_BASE_STORAGE_KEY) || '').trim(); } catch (_) { }
  if (saved) return saved;
  return isLocalOriginHost() ? window.location.origin : '';
}

function _bindDelegatedClickHandlers() {
  const queueList = document.getElementById('mobileQueueList');
  if (queueList && !queueList.dataset.bound) {
    queueList.dataset.bound = '1';
    queueList.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-queue-action]');
      if (!btn) return;
      const id = btn.dataset.id;
      if (btn.dataset.queueAction === 'play') playQueuedCapture(id);
      else if (btn.dataset.queueAction === 'delete') deleteQueuedCapture(id);
    });
  }

  const recentList = document.getElementById('mobileRecentEndpoints');
  if (recentList && !recentList.dataset.bound) {
    recentList.dataset.bound = '1';
    recentList.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-endpoint-url]');
      if (btn) connectMobileEndpoint(btn.dataset.endpointUrl);
    });
  }

  const lanBox = document.getElementById('desktopSyncLanBox');
  if (lanBox && !lanBox.dataset.bound) {
    lanBox.dataset.bound = '1';
    lanBox.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-copy-val]');
      if (btn) copyText(btn.dataset.copyVal, btn.dataset.copyTip || '已复制');
    });
  }

  const inboxList = document.getElementById('desktopMobileDraftsList');
  if (inboxList && !inboxList.dataset.bound) {
    inboxList.dataset.bound = '1';
    inboxList.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-draft-action]');
      if (!btn) return;
      const id = btn.dataset.draftId;
      const action = btn.dataset.draftAction;
      if (action === 'import') importMobilePathDraft(id);
      else if (action === 'play') loadMasterAudio(btn.dataset.audioUrl, btn.dataset.draftTitle || '补录干声');
      else if (action === 'send-vc') sendMobileDraftToVc(id);
      else if (action === 'delete') deleteMobileDraft(id);
    });
  }
}

function initMobileCompanion() {
  const endpointInput = document.getElementById('mobileEndpointInput');
  if (endpointInput) {
    endpointInput.value = _getDefaultMobileInputEndpoint();
    checkMobileMixedContentHint(endpointInput.value);
  }
  const tokenInput = document.getElementById('mobileTokenInput');
  if (tokenInput) {
    const savedTok = getApiToken();
    tokenInput.value = savedTok;
    if (savedTok) document.getElementById('mobileTokenFieldWrap')?.classList.remove('hidden');
  }
  const canMic = Boolean(window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  const micTip = document.getElementById('mobileMicFallbackTip');
  if (micTip) micTip.classList.toggle('hidden', canMic);

  _bindDelegatedClickHandlers();
  renderMobileRecentEndpoints();
  renderMobileQueue();
  updateMobileComputeUI();
  syncMobileVoiceUI();
}

function switchMobileTab(tabName) {
  mobileState.activeTab = tabName;
  ['capture', 'path', 'reader', 'compute'].forEach(t => {
    const panel = document.getElementById(`mobileTab_${t}`);
    const btn = document.getElementById(`mobileNavBtn_${t}`);
    if (panel) panel.classList.toggle('active', t === tabName);
    if (btn) btn.classList.toggle('active', t === tabName);
  });
  if (tabName === 'path') renderMobilePathTrack();
  if (tabName === 'reader') updateTextStats();
  if (tabName === 'compute') updateMobileComputeUI();
}
window.switchMobileTab = switchMobileTab;

function switchMobileCaptureMode(mode) {
  mobileState.captureMode = mode === 'redub' ? 'redub' : 'clone';
  const isClone = mobileState.captureMode === 'clone';
  const btnClone = document.getElementById('mobileCapModeClone');
  const btnRedub = document.getElementById('mobileCapModeRedub');
  if (btnClone) {
    btnClone.classList.toggle('active', isClone);
    btnClone.setAttribute('aria-selected', isClone ? 'true' : 'false');
  }
  if (btnRedub) {
    btnRedub.classList.toggle('active', !isClone);
    btnRedub.setAttribute('aria-selected', !isClone ? 'true' : 'false');
  }
  document.getElementById('mobileCloneFields')?.classList.toggle('hidden', !isClone);
  document.getElementById('mobileRedubFields')?.classList.toggle('hidden', isClone);
  if (!isClone) refreshMobileRedubOptions();
}
window.switchMobileCaptureMode = switchMobileCaptureMode;

function refreshMobileRedubOptions() {
  const sel = document.getElementById('mobileRedubPhraseSelect');
  if (!sel || document.activeElement === sel) return;
  const prev = sel.value;
  const opts = (graphState.nodes || []).map(n => {
    const label = `${n.label || n.id}: ${(n.text || '').slice(0, 18)}`;
    return `<option value="${escapeHtml(n.id)}">${escapeHtml(label)}</option>`;
  });
  opts.push('<option value="__custom__">自定义补录片段</option>');
  sel.innerHTML = opts.join('');
  if ([...sel.options].some(o => o.value === prev)) {
    sel.value = prev;
  }
  onMobileRedubPhraseChange(sel.value);
}

function onMobileRedubPhraseChange(val) {
  const customWrap = document.getElementById('mobileRedubCustomTitleWrap');
  const transcriptEl = document.getElementById('mobileRedubTranscript');
  const isCustom = val === '__custom__';
  if (customWrap) customWrap.classList.toggle('hidden', !isCustom);
  if (!isCustom && transcriptEl && !transcriptEl.value.trim()) {
    const node = (graphState.nodes || []).find(n => n.id === val);
    if (node && node.text) transcriptEl.placeholder = `原台词：${node.text}`;
  }
}
window.onMobileRedubPhraseChange = onMobileRedubPhraseChange;

function _setMobileCaptureBlob(blob) {
  if (mobileState.capturePreviewUrl) {
    URL.revokeObjectURL(mobileState.capturePreviewUrl);
    mobileState.capturePreviewUrl = null;
  }
  mobileState.capturedBlob = blob;
  const wrap = document.getElementById('mobileCapturePreviewWrap');
  const player = document.getElementById('mobileCapturePreview');
  if (blob && wrap && player) {
    const url = URL.createObjectURL(blob);
    mobileState.capturePreviewUrl = url;
    player.src = url;
    wrap.classList.remove('hidden');
  } else if (wrap && player) {
    player.pause();
    player.src = '';
    wrap.classList.add('hidden');
  }
}

function clearMobileCapturedAudio() {
  _setMobileCaptureBlob(null);
  const timerEl = document.getElementById('mobileRecordTimer');
  if (timerEl) timerEl.innerText = '00:00';
  const hintEl = document.getElementById('mobileRecordHint');
  if (hintEl) hintEl.innerText = '点击开始录制 3~10 秒清晰人声';
}
window.clearMobileCapturedAudio = clearMobileCapturedAudio;

const mobileRecorder = createRecorderController({
  canvasId: 'mobileRecordCanvas',
  timerId: 'mobileRecordTimer',
  fftSize: 64,
  bgColor: '#0b1219',
  canStart: () => {
    if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      document.getElementById('mobileMicFallbackTip')?.classList.remove('hidden');
      showToast('当前非 HTTPS 环境无法网页录音，请点下方「系统录音」', 'warning');
      return false;
    }
    return true;
  },
  onStart: () => {
    document.getElementById('mobileRecordBtn')?.classList.add('recording');
    const hint = document.getElementById('mobileRecordHint');
    if (hint) hint.innerText = '正在采音中，建议录制 3~10 秒后点击停止';
  },
  onStop: () => {
    document.getElementById('mobileRecordBtn')?.classList.remove('recording');
  },
  onEmpty: () => {
    const hint = document.getElementById('mobileRecordHint');
    if (hint) hint.innerText = '点击开始录制 3~10 秒清晰人声';
  },
  onCaptured: (blob) => {
    _setMobileCaptureBlob(blob);
    const hint = document.getElementById('mobileRecordHint');
    if (hint) hint.innerText = '采音已完成，可下方试听或识词后上传';
  },
  onError: (e) => showToast('麦克风启动失败：' + e.message, 'danger')
});

function toggleMobileRecording() {
  return mobileRecorder.toggle();
}
window.toggleMobileRecording = toggleMobileRecording;

function handleMobileAudioFile(event) {
  const file = event.target.files && event.target.files[0];
  if (!file) return;
  _setMobileCaptureBlob(file);
  const hint = document.getElementById('mobileRecordHint');
  if (hint) hint.innerText = `已载入音频：${file.name}`;
  event.target.value = '';
}
window.handleMobileAudioFile = handleMobileAudioFile;

async function mobileAutoTranscribe(mode) {
  if (!mobileState.capturedBlob) {
    showToast('请先录制或导入音频', 'warning');
    return;
  }
  if (!window.systemHardwareInfo) {
    showToast('AI 识词需要连接算力计算机', 'warning');
    return;
  }
  const targetEl = document.getElementById(mode === 'redub' ? 'mobileRedubTranscript' : 'mobileClonePrompt');
  if (targetEl) targetEl.placeholder = '正在调用 FunASR 识别台词...';
  try {
    const fd = new FormData();
    const ext = _getBlobExtension(mobileState.capturedBlob);
    fd.append('audio_file', mobileState.capturedBlob, `mobile.${ext}`);
    const res = await apiFetch('/api/transcribe', { method: 'POST', body: fd });
    const data = await res.json();
    if (res.ok && data.status === 'success' && data.text) {
      if (targetEl) targetEl.value = data.text;
      showToast('台词识别完成', 'success');
    } else {
      showToast(data.detail || data.error || '未能识别出有效台词', 'warning');
    }
  } catch (e) {
    showToast('识别请求失败：' + e.message, 'danger');
  }
}
window.mobileAutoTranscribe = mobileAutoTranscribe;

// IndexedDB 离线采音暂存队列（连接复用缓存）
const mobileQueueDB = {
  _dbPromise: null,
  open() {
    if (this._dbPromise) return this._dbPromise;
    this._dbPromise = new Promise((resolve, reject) => {
      if (!window.indexedDB) {
        this._dbPromise = null;
        reject(new Error('当前浏览器不支持 IndexedDB'));
        return;
      }
      const req = indexedDB.open('cgo_voice_companion', 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains('captures')) {
          db.createObjectStore('captures', { keyPath: 'id' });
        }
      };
      req.onsuccess = () => {
        const db = req.result;
        db.onclose = () => { this._dbPromise = null; };
        db.onversionchange = () => { db.close(); this._dbPromise = null; };
        resolve(db);
      };
      req.onerror = () => {
        this._dbPromise = null;
        reject(req.error);
      };
    });
    return this._dbPromise;
  },
  async add(item) {
    const db = await this.open();
    return new Promise((resolve, reject) => {
      const tx = db.transaction('captures', 'readwrite');
      tx.objectStore('captures').put(item);
      tx.oncomplete = () => resolve(true);
      tx.onerror = () => reject(tx.error);
    });
  },
  async list() {
    const db = await this.open();
    return new Promise((resolve, reject) => {
      const tx = db.transaction('captures', 'readonly');
      const req = tx.objectStore('captures').getAll();
      req.onsuccess = () => resolve((req.result || []).sort((a, b) => (b.createdAt || 0) - (a.createdAt || 0)));
      req.onerror = () => reject(req.error);
    });
  },
  async remove(id) {
    const db = await this.open();
    return new Promise((resolve, reject) => {
      const tx = db.transaction('captures', 'readwrite');
      tx.objectStore('captures').delete(id);
      tx.oncomplete = () => resolve(true);
      tx.onerror = () => reject(tx.error);
    });
  }
};

async function renderMobileQueue() {
  const card = document.getElementById('mobileQueueCard');
  const listEl = document.getElementById('mobileQueueList');
  const badge = document.getElementById('mobileQueueCountBadge');
  if (!card || !listEl) return;
  try {
    const items = await mobileQueueDB.list();
    if (badge) badge.innerText = String(items.length);
    if (items.length === 0) {
      card.classList.add('hidden');
      listEl.innerHTML = '';
      return;
    }
    card.classList.remove('hidden');
    listEl.innerHTML = items.map(item => `
      <div class="mobile-queue-item">
        <div class="mobile-voice-item-main">
          <div class="mobile-voice-item-name">
            <span>${escapeHtml(item.title)}</span>
            <cgo-badge variant="${item.mode === 'clone' ? 'info' : 'warning'}">${item.mode === 'clone' ? '克隆音色' : '补录干声'}</cgo-badge>
          </div>
          <div class="mobile-voice-item-prompt">${escapeHtml(item.text || '暂无台词备注')}</div>
        </div>
        <div class="mobile-path-block-actions">
          <button type="button" class="mobile-icon-btn" data-queue-action="play" data-id="${escapeHtml(item.id)}" aria-label="试听暂存录音">
            <cgo-icon name="play" size="14" aria-hidden="true"></cgo-icon>
          </button>
          <button type="button" class="mobile-icon-btn danger" data-queue-action="delete" data-id="${escapeHtml(item.id)}" aria-label="删除暂存录音">
            <cgo-icon name="delete" size="14" aria-hidden="true"></cgo-icon>
          </button>
        </div>
      </div>
    `).join('');
  } catch (_) {
    card.classList.add('hidden');
  }
}

async function playQueuedCapture(id) {
  const items = await mobileQueueDB.list();
  const item = items.find(x => x.id === id);
  if (!item || !item.blob) return;
  const url = URL.createObjectURL(item.blob);
  loadMasterAudio(url, item.title, _getBlobExtension(item.blob));
}
window.playQueuedCapture = playQueuedCapture;

async function deleteQueuedCapture(id) {
  await mobileQueueDB.remove(id);
  await renderMobileQueue();
}
window.deleteQueuedCapture = deleteQueuedCapture;

async function _uploadCapturePayload(item) {
  const ext = _getBlobExtension(item.blob);
  if (item.mode === 'clone') {
    let promptText = (item.text || '').trim();
    if (!promptText) {
      const asrFd = new FormData();
      asrFd.append('audio_file', item.blob, `queue.${ext}`);
      const asrRes = await apiFetch('/api/transcribe', { method: 'POST', body: asrFd });
      const asrData = await asrRes.json().catch(() => ({}));
      if (asrRes.ok && asrData.status === 'success' && asrData.text) {
        promptText = asrData.text.trim();
      }
    }
    if (!promptText) {
      throw new Error('克隆音色缺少参考台词且自动识词未识别出内容，请删除重录或补填台词');
    }
    const fd = new FormData();
    fd.append('name', item.title);
    fd.append('prompt_text', promptText);
    fd.append('audio_file', item.blob, `clone.${ext}`);
    const res = await apiFetch('/api/voices', { method: 'POST', body: fd });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return await res.json();
  }

  const fd = new FormData();
  fd.append('title', item.title);
  fd.append('phrase_label', item.phraseLabel || '');
  fd.append('transcript', item.text || '');
  fd.append('audio_file', item.blob, `take.${ext}`);
  const res = await apiFetch('/api/mobile/drafts/take', { method: 'POST', body: fd });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `HTTP ${res.status}`);
  }
  return await res.json();
}

async function submitMobileCapture(forceQueue) {
  if (!mobileState.capturedBlob) {
    showToast('请先录制或导入参考音频', 'warning');
    return;
  }
  const isClone = mobileState.captureMode === 'clone';
  let title = '';
  let text = '';
  let phraseLabel = '';

  if (isClone) {
    title = (document.getElementById('mobileCloneName')?.value || '').trim();
    text = (document.getElementById('mobileClonePrompt')?.value || '').trim();
    if (!title) {
      showToast('请输入音色名称', 'warning');
      return;
    }
    if (!forceQueue && !text) {
      showToast('请输入参考台词或点击 AI 识词', 'warning');
      return;
    }
  } else {
    const selVal = document.getElementById('mobileRedubPhraseSelect')?.value || '__custom__';
    const node = (graphState.nodes || []).find(n => n.id === selVal);
    phraseLabel = node ? (node.label || node.id) : '';
    const customTitle = (document.getElementById('mobileRedubTitle')?.value || '').trim();
    title = node ? `补录 ${node.label}: ${(node.text || '').slice(0, 12)}` : (customTitle || '移动端补录干声');
    text = (document.getElementById('mobileRedubTranscript')?.value || '').trim();
  }

  const item = {
    id: `cap_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
    mode: isClone ? 'clone' : 'redub',
    title,
    text,
    phraseLabel,
    blob: mobileState.capturedBlob,
    createdAt: Date.now()
  };

  if (forceQueue || !window.systemHardwareInfo) {
    try {
      await mobileQueueDB.add(item);
      await renderMobileQueue();
      clearMobileCapturedAudio();
      showToast(forceQueue ? '已暂存到本机离线队列' : '未连接算力计算机，已自动暂存到本机队列', 'info');
    } catch (e) {
      showToast('离线暂存失败：' + e.message, 'danger');
    }
    return;
  }

  const btn = document.getElementById(isClone ? 'mobileCloneSubmitBtn' : 'mobileRedubSubmitBtn');
  if (btn) btn.disabled = true;
  try {
    const res = await _uploadCapturePayload(item);
    clearMobileCapturedAudio();
    if (isClone) {
      if (document.getElementById('mobileCloneName')) document.getElementById('mobileCloneName').value = '';
      if (document.getElementById('mobileClonePrompt')) document.getElementById('mobileClonePrompt').value = '';
      await loadVoices();
      if (res && res.id) selectVoice(res.id);
      showToast(`音色「${title}」已克隆并设为全局音色`, 'success');
    } else {
      if (document.getElementById('mobileRedubTitle')) document.getElementById('mobileRedubTitle').value = '';
      if (document.getElementById('mobileRedubTranscript')) document.getElementById('mobileRedubTranscript').value = '';
      showToast('补录干声已推送至电脑端收件箱', 'success');
    }
  } catch (e) {
    showToast('上传失败：' + e.message, 'danger');
  } finally {
    if (btn) btn.disabled = false;
  }
}
window.submitMobileCapture = submitMobileCapture;

async function syncMobileQueueToCompute() {
  if (!window.systemHardwareInfo) {
    showToast('请先在「算力」页连接算力计算机', 'warning');
    switchMobileTab('compute');
    return;
  }
  const items = await mobileQueueDB.list();
  if (items.length === 0) return;
  let okCount = 0;
  for (const item of items) {
    try {
      await _uploadCapturePayload(item);
      await mobileQueueDB.remove(item.id);
      okCount++;
    } catch (e) {
      showToast(`同步「${item.title}」失败：${e.message}`, 'danger');
      break;
    }
  }
  await renderMobileQueue();
  if (okCount > 0) {
    await loadVoices();
    showToast(`已成功同步 ${okCount} 条采音到算力计算机`, 'success');
  }
}
window.syncMobileQueueToCompute = syncMobileQueueToCompute;

// 音色与语速同步与底部 Sheet
function syncMobileVoiceUI() {
  const active = (state.voices || []).find(v => v.id === state.selectedVoiceId) || state.voices?.[0] || null;
  document.querySelectorAll('.mobileCurrentVoiceName').forEach(el => {
    el.innerText = active ? active.name : '未加载音色';
  });

  const renderItems = () => {
    if (!state.voices || state.voices.length === 0) {
      return '<div class="mobile-empty-note">连接算力计算机后自动加载音色库</div>';
    }
    return state.voices.map(v => {
      const isSel = v.id === state.selectedVoiceId;
      return `
        <div class="mobile-voice-item ${isSel ? 'active' : ''}" onclick="selectVoice('${v.id}')">
          <div class="mobile-voice-item-main">
            <div class="mobile-voice-item-name">
              <span>${escapeHtml(v.name)}</span>
              ${isSel ? '<cgo-badge variant="success">当前</cgo-badge>' : ''}
            </div>
            <div class="mobile-voice-item-prompt">${escapeHtml(v.prompt_text || '')}</div>
          </div>
          <button type="button" class="mobile-icon-btn" onclick="playVoiceAudio(event, '${v.audio_filename}')" aria-label="试听音色 ${escapeHtml(v.name)}">
            <cgo-icon name="play" size="14" aria-hidden="true"></cgo-icon>
          </button>
        </div>
      `;
    }).join('');
  };

  const quickList = document.getElementById('mobileQuickVoiceList');
  if (quickList) quickList.innerHTML = renderItems();
  const sheetList = document.getElementById('mobileSheetVoiceList');
  if (sheetList) sheetList.innerHTML = renderItems();
}

function openMobileVoiceSheet() {
  syncMobileVoiceUI();
  const dialog = document.getElementById('mobileVoiceSheet');
  if (dialog && typeof dialog.showModal === 'function') {
    dialog.showModal();
  }
}
window.openMobileVoiceSheet = openMobileVoiceSheet;

// ==========================================================================
// 移动端积木拖拽简易路径
// ==========================================================================
function _syncLinearPathEdges() {
  const nodes = graphState.nodes || [];
  const edges = [];
  for (let i = 0; i < nodes.length - 1; i++) {
    edges.push({ from: nodes[i].id, to: nodes[i + 1].id });
  }
  graphState.edges = edges;
  graphState.voicelines = null;
}

function _refreshGraphAfterMobileEdit() {
  renderCanvasNodes();
  resolveGraphBranches();
  renderWires();
  renderBranchCards();
  renderPhrasesTable();
  updateRibbonMetrics();
}

function _updateMobilePathPreviewOnly() {
  const preview = document.getElementById('mobilePathPreviewText');
  const countBadge = document.getElementById('mobilePathCountBadge');
  const nodes = graphState.nodes || [];
  if (countBadge) countBadge.innerText = `${nodes.length} 段`;
  if (preview) {
    const full = nodes.map(n => (n.text || '').trim()).filter(Boolean).join('');
    preview.innerText = full || '请从上方添加或拖动短语积木组成简易播报路径';
  }
}

function renderMobilePathTrack() {
  const track = document.getElementById('mobilePathTrack');
  if (!track) return;

  _updateMobilePathPreviewOnly();
  // 正在输入编辑某一段短语时绝不重建 track DOM，防止输入法与焦点中断
  if (document.activeElement && track.contains(document.activeElement)) {
    return;
  }

  const nodes = graphState.nodes || [];
  if (nodes.length === 0) {
    track.innerHTML = '<div class="mobile-empty-note">当前路径为空，可输入短语或点击上方常用积木快速拼装</div>';
    return;
  }

  track.innerHTML = nodes.map((n, idx) => `
    <div class="mobile-path-block" data-node-id="${escapeHtml(n.id)}" data-idx="${idx}">
      <div class="mobile-drag-handle" role="button" tabindex="0" aria-label="按住上下拖动或按上下方向键排序第 ${idx + 1} 段">
        <cgo-icon name="drag" size="18" aria-hidden="true"></cgo-icon>
        <span class="mobile-drag-step-num">#${idx + 1}</span>
      </div>
      <div class="mobile-path-block-body">
        <div class="mobile-path-block-top">
          <cgo-badge variant="info">${escapeHtml(n.label || `P${idx + 1}`)}</cgo-badge>
          <div class="mobile-path-block-actions">
            <button type="button" class="mobile-icon-btn" onclick="moveMobilePathNode(${idx}, -1)" ${idx === 0 ? 'disabled' : ''} aria-label="上移">
              <cgo-icon name="arrow-up" size="14" aria-hidden="true"></cgo-icon>
            </button>
            <button type="button" class="mobile-icon-btn" onclick="moveMobilePathNode(${idx}, 1)" ${idx === nodes.length - 1 ? 'disabled' : ''} aria-label="下移">
              <cgo-icon name="arrow-down" size="14" aria-hidden="true"></cgo-icon>
            </button>
            <button type="button" class="mobile-icon-btn" onclick="previewSinglePhrase('${n.id}', this)" aria-label="试听该段">
              <cgo-icon name="play" size="14" aria-hidden="true"></cgo-icon>
            </button>
            <button type="button" class="mobile-icon-btn danger" onclick="removeMobilePathNode('${n.id}')" aria-label="删除该段">
              <cgo-icon name="delete" size="14" aria-hidden="true"></cgo-icon>
            </button>
          </div>
        </div>
        <textarea class="mobile-textarea" rows="2" aria-label="短语 ${idx + 1} 文本"
          oninput="updateMobilePathNodeText('${n.id}', this.value)">${escapeHtml(n.text || '')}</textarea>
      </div>
    </div>
  `).join('');

  _bindMobileDragHandles(track);
}

function _bindMobileDragHandles(track) {
  track.querySelectorAll('.mobile-drag-handle').forEach(handle => {
    handle.addEventListener('keydown', (e) => {
      const card = handle.closest('.mobile-path-block');
      const idx = card ? parseInt(card.getAttribute('data-idx'), 10) : -1;
      if (idx < 0) return;
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        moveMobilePathNode(idx, -1);
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        moveMobilePathNode(idx, 1);
      }
    });

    handle.addEventListener('pointerdown', (e) => {
      const card = handle.closest('.mobile-path-block');
      if (!card || mobileState.drag.active) return;
      e.preventDefault();
      const nodeId = card.getAttribute('data-node-id');
      const activePointerId = e.pointerId;
      mobileState.drag.active = true;
      mobileState.drag.nodeId = nodeId;
      mobileState.drag.pointerId = activePointerId;
      card.classList.add('is-dragging');

      const onMove = (ev) => {
        if (!mobileState.drag.active || ev.pointerId !== activePointerId) return;
        const blocks = Array.from(track.querySelectorAll('.mobile-path-block'));
        const draggingEl = blocks.find(b => b.getAttribute('data-node-id') === nodeId);
        if (!draggingEl) return;
        for (const other of blocks) {
          if (other === draggingEl) continue;
          const rect = other.getBoundingClientRect();
          const midY = rect.top + rect.height / 2;
          const dragRect = draggingEl.getBoundingClientRect();
          if (ev.clientY < midY && dragRect.top > rect.top) {
            track.insertBefore(draggingEl, other);
            break;
          } else if (ev.clientY > midY && dragRect.top < rect.top) {
            track.insertBefore(draggingEl, other.nextSibling);
            break;
          }
        }
      };

      const finishDrag = (ev) => {
        if (!mobileState.drag.active) return;
        if (ev && ev.pointerId !== undefined && ev.pointerId !== activePointerId) return;
        mobileState.drag.active = false;
        mobileState.drag.nodeId = null;
        mobileState.drag.pointerId = null;
        card.classList.remove('is-dragging');
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', finishDrag);
        window.removeEventListener('pointercancel', finishDrag);

        const orderedIds = Array.from(track.querySelectorAll('.mobile-path-block')).map(el => el.getAttribute('data-node-id'));
        const nodeMap = {};
        (graphState.nodes || []).forEach(n => { nodeMap[n.id] = n; });
        graphState.nodes = orderedIds.map(id => nodeMap[id]).filter(Boolean);
        graphState.nodes.forEach((n, i) => {
          n.x = 60 + i * 280;
          n.y = 180;
        });
        _syncLinearPathEdges();
        _refreshGraphAfterMobileEdit();
      };

      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', finishDrag);
      window.addEventListener('pointercancel', finishDrag);
    });
  });
}

function moveMobilePathNode(index, delta) {
  const nodes = graphState.nodes || [];
  const target = index + delta;
  if (target < 0 || target >= nodes.length) return;
  const tmp = nodes[index];
  nodes[index] = nodes[target];
  nodes[target] = tmp;
  nodes.forEach((n, i) => {
    n.x = 60 + i * 280;
    n.y = 180;
  });
  _syncLinearPathEdges();
  _refreshGraphAfterMobileEdit();
}
window.moveMobilePathNode = moveMobilePathNode;

function addMobileQuickPhrase(text) {
  const clean = (text || '').trim();
  if (!clean) return;
  const idx = (graphState.nodes || []).length;
  const newNode = {
    id: `mnode_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
    label: `P${idx + 1}`,
    text: clean,
    voiceId: null,
    speed: null,
    x: 60 + idx * 280,
    y: 180
  };
  graphState.nodes.push(newNode);
  _syncLinearPathEdges();
  _refreshGraphAfterMobileEdit();
}
window.addMobileQuickPhrase = addMobileQuickPhrase;

function addMobilePhraseFromInput() {
  const input = document.getElementById('mobileNewPhraseInput');
  const val = input ? input.value.trim() : '';
  if (!val) {
    showToast('请先输入短语文字', 'warning');
    return;
  }
  addMobileQuickPhrase(val);
  if (input) input.value = '';
}
window.addMobilePhraseFromInput = addMobilePhraseFromInput;

function updateMobilePathNodeText(nodeId, text) {
  onPhraseNodeTextChange(nodeId, text);
  _updateMobilePathPreviewOnly();
}
window.updateMobilePathNodeText = updateMobilePathNodeText;

function removeMobilePathNode(nodeId) {
  graphState.nodes = (graphState.nodes || []).filter(n => n.id !== nodeId);
  _syncLinearPathEdges();
  _refreshGraphAfterMobileEdit();
}
window.removeMobilePathNode = removeMobilePathNode;

function loadMobileDemoPath(silent = false) {
  resetGraphInteractionState();
  graphState.nodes = [
    { id: 'mp_1', label: 'P1', text: '欢迎乘坐北京地铁大兴机场线。', voiceId: null, speed: null, x: 60, y: 180 },
    { id: 'mp_2', label: 'P2', text: '下一站，草桥。', voiceId: null, speed: null, x: 340, y: 180 },
    { id: 'mp_3', label: 'P3', text: '请从左侧车门下车，携带好随身物品。', voiceId: null, speed: null, x: 620, y: 180 }
  ];
  _syncLinearPathEdges();
  _refreshGraphAfterMobileEdit();
  if (!silent) showToast('已载入移动端单线地铁示例路径', 'success');
}
window.loadMobileDemoPath = loadMobileDemoPath;

function clearMobilePath() {
  resetGraphInteractionState();
  graphState.nodes = [];
  graphState.edges = [];
  graphState.voicelines = {};
  _refreshGraphAfterMobileEdit();
}
window.clearMobilePath = clearMobilePath;

async function synthesizeMobilePath() {
  if (mobileState.isSynthesizingPath) return;
  if (!window.systemHardwareInfo) {
    showToast('请先在「算力」页连接算力计算机', 'warning');
    switchMobileTab('compute');
    return;
  }
  const activeNodes = (graphState.nodes || []).filter(n => (n.text || '').trim());
  if (activeNodes.length === 0) {
    showToast('请先添加至少一段有效短语', 'warning');
    return;
  }
  const btn = document.getElementById('mobilePathSynthBtn');
  mobileState.isSynthesizingPath = true;
  if (btn) btn.disabled = true;

  const resetPathBtn = () => {
    mobileState.pathPollTimer = null;
    mobileState.isSynthesizingPath = false;
    if (btn) btn.disabled = false;
  };

  const edges = [];
  for (let i = 0; i < activeNodes.length - 1; i++) {
    edges.push({ from_id: activeNodes[i].id, to_id: activeNodes[i + 1].id, from: activeNodes[i].id, to: activeNodes[i + 1].id });
  }
  const branchIds = activeNodes.map(n => n.id);
  const branchLabels = activeNodes.map(n => n.label || n.id);

  try {
    const res = await apiFetch('/api/graph/synthesize', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        nodes: activeNodes.map(n => ({
          id: n.id,
          label: n.label,
          text: n.text,
          voice_id: n.voiceId || null,
          speed: (typeof n.speed === 'number' && n.speed > 0) ? n.speed : null
        })),
        edges,
        branches: [{ id: 1, title: '移动端简易路径', path_labels: branchLabels, path_node_ids: branchIds, full_text: activeNodes.map(n => n.text.trim()).join('') }],
        pass_through_mode: true,
        global_voice_id: state.selectedVoiceId || '',
        global_speed: getGlobalSpeed()
      })
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);

    if (mobileState.pathPollTimer) clearInterval(mobileState.pathPollTimer);
    mobileState.pathPollTimer = pollTaskStatus(data.task_id, {
      intervalMs: 450,
      onCompleted: (task) => {
        resetPathBtn();
        const b = task.branches && task.branches[0];
        if (b && b.audio_url) {
          loadMasterAudio(b.audio_url, '移动端简易路径');
          showToast('路径合成完成', 'success');
        } else {
          showToast('合成已完成但未返回音频', 'warning');
        }
      },
      onError: (task) => {
        resetPathBtn();
        showToast('合成失败：' + (task.error || '未知错误'), 'danger');
      },
      onAbort: (reason) => {
        resetPathBtn();
        showToast('合成轮询已中断：' + reason, 'warning');
      }
    });
  } catch (e) {
    resetPathBtn();
    showToast('合成发起失败：' + e.message, 'danger');
  }
}
window.synthesizeMobilePath = synthesizeMobilePath;

async function pushMobilePathToDesktop() {
  if (!window.systemHardwareInfo) {
    showToast('请先在「算力」页连接算力计算机', 'warning');
    switchMobileTab('compute');
    return;
  }
  const activeNodes = (graphState.nodes || []).filter(n => (n.text || '').trim());
  if (activeNodes.length === 0) {
    showToast('请先添加至少一段有效短语', 'warning');
    return;
  }
  const nodesPayload = activeNodes.map((n, i) => ({
    id: n.id,
    label: n.label || `P${i + 1}`,
    text: n.text.trim(),
    voiceId: n.voiceId || null,
    speed: (typeof n.speed === 'number' && n.speed > 0) ? n.speed : null,
    x: 60 + i * 280,
    y: 180
  }));
  const edgesPayload = [];
  for (let i = 0; i < nodesPayload.length - 1; i++) {
    edgesPayload.push({ from: nodesPayload[i].id, to: nodesPayload[i + 1].id });
  }
  const summary = nodesPayload.map(n => n.text).join('');
  const btn = document.getElementById('mobilePathPushBtn');
  if (btn) btn.disabled = true;
  try {
    const res = await apiFetch('/api/mobile/drafts/path', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: `移动端路径 (${nodesPayload.length}段)`,
        nodes: nodesPayload,
        edges: edgesPayload,
        summary
      })
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    showToast('已推送路径草稿，可在电脑端「移动端协同」一键载入画布', 'success');
    refreshDesktopMobileInbox(false);
  } catch (e) {
    showToast('推送失败：' + e.message, 'danger');
  } finally {
    if (btn) btn.disabled = false;
  }
}
window.pushMobilePathToDesktop = pushMobilePathToDesktop;

// 移动端快读联动
function onMobileReaderInput(val) {
  const desktopInput = document.getElementById('ttsTextInput');
  if (desktopInput) desktopInput.value = val;
  updateTextStats();
}
window.onMobileReaderInput = onMobileReaderInput;

function syncMobileReaderSegments(segments) {
  const container = document.getElementById('mobileReaderSegments');
  if (!container) return;
  container.innerHTML = (segments || []).map(seg => `
    <div class="mobile-reader-seg-item">
      <span>${escapeHtml(seg.text)}</span>
      <cgo-badge variant="${seg.status === 'done' ? 'success' : (seg.status === 'error' ? 'danger' : 'info')}">${seg.status === 'done' ? '完成' : (seg.status === 'error' ? '失败' : '处理中')}</cgo-badge>
    </div>
  `).join('');
}

// ==========================================================================
// 移动端算力连接中心 & 混合内容检测
// ==========================================================================
function updateMobileComputeUI() {
  const hw = window.systemHardwareInfo;
  const pill = document.getElementById('mobileConnPillBtn');
  const pillLabel = document.getElementById('mobileConnPillLabel');
  const banner = document.getElementById('mobileOfflineBanner');
  const badge = document.getElementById('mobileComputeStatusBadge');
  const metaBody = document.getElementById('mobileComputeMetaBody');

  if (hw) {
    if (pill) {
      pill.classList.add('connected');
      pill.classList.remove('offline');
    }
    if (pillLabel) pillLabel.innerText = hw.short_name || hw.device.toUpperCase();
    if (banner) banner.classList.add('hidden');
    if (badge) {
      badge.setAttribute('variant', 'success');
      badge.innerText = '已连接';
    }
    if (metaBody) {
      const rtt = window.systemComputeLatencyMs ? `${window.systemComputeLatencyMs} ms` : '正常';
      const endpointLabel = API_BASE || window.location.origin;
      metaBody.innerHTML = `
        <div><strong>算力主机：</strong>${escapeHtml(hw.device_name || hw.device)}</div>
        <div><strong>加速架构：</strong>${escapeHtml(hw.acceleration || '')} · 精度 ${escapeHtml((hw.precision || 'fp32').toUpperCase())}</div>
        <div><strong>连接节点：</strong><code>${escapeHtml(endpointLabel)}</code>（延迟 ${rtt}）</div>
        <div><strong>声学底模：</strong>${hw.models_ready ? '全部就绪' : '部分未就绪（可点击下方底模状态下载）'}</div>
      `;
    }
  } else {
    if (pill) {
      pill.classList.remove('connected');
      pill.classList.add('offline');
    }
    if (pillLabel) pillLabel.innerText = '未连接算力';
    if (banner) banner.classList.remove('hidden');
    if (badge) {
      badge.setAttribute('variant', 'danger');
      badge.innerText = '未连接';
    }
    if (metaBody) {
      const endpointLabel = API_BASE || (isLocalOriginHost() ? window.location.origin : '未配置算力地址');
      metaBody.innerHTML = `
        <p>当前未连接到算力计算机（当前节点：<code>${escapeHtml(endpointLabel)}</code>）。请参照下方配对指南在电脑端启动服务后连接。</p>
      `;
    }
  }
}

function checkMobileMixedContentHint(rawUrl) {
  const alertBox = document.getElementById('mobileMixedContentAlert');
  if (!alertBox) return;
  const trimmed = (rawUrl || '').trim();
  const isHttpsPage = window.location && window.location.protocol === 'https:';
  const isHttpTarget = /^http:\/\//i.test(trimmed);
  alertBox.classList.toggle('hidden', !(isHttpsPage && isHttpTarget));
}
window.checkMobileMixedContentHint = checkMobileMixedContentHint;

function openLanUrlDirectly() {
  const raw = (document.getElementById('mobileEndpointInput')?.value || '').trim().replace(/\/+$/, '');
  if (!/^https?:\/\//i.test(raw)) {
    showToast('请先输入有效的局域网地址（如 http://192.168.1.20:7860）', 'warning');
    return;
  }
  window.location.href = raw;
}
window.openLanUrlDirectly = openLanUrlDirectly;

async function pingMobileCompute() {
  const tokenInput = document.getElementById('mobileTokenInput');
  if (tokenInput) setApiToken(tokenInput.value);
  await initSystemStatus();
  await loadVoices();
  if (window.systemHardwareInfo) {
    showToast(`算力正常，延迟 ${window.systemComputeLatencyMs || '-'} ms`, 'success');
  } else {
    showToast('算力服务未响应，请检查地址与端口', 'danger');
  }
}
window.pingMobileCompute = pingMobileCompute;

async function connectMobileEndpoint(customUrl = null) {
  const input = document.getElementById('mobileEndpointInput');
  const tokenInput = document.getElementById('mobileTokenInput');
  if (tokenInput) setApiToken(tokenInput.value);

  const raw = customUrl !== null ? customUrl : (input ? input.value : '');
  const trimmed = (raw || '').trim().replace(/\/+$/, '');
  if (input && customUrl !== null) input.value = trimmed;
  checkMobileMixedContentHint(trimmed);

  if (!trimmed) {
    await resetMobileEndpoint();
    return;
  }
  if (!/^https?:\/\//i.test(trimmed)) {
    showToast('请输入以 http:// 或 https:// 开头的地址', 'warning');
    return;
  }
  await applyLocalComputeEndpoint(trimmed);
  if (window.systemHardwareInfo) {
    showToast(`已连接算力：${window.systemHardwareInfo.short_name || window.systemHardwareInfo.device}`, 'success');
  } else {
    showToast('未能连上该算力地址，请确认电脑服务与端口已放行', 'danger');
  }
}
window.connectMobileEndpoint = connectMobileEndpoint;

async function resetMobileEndpoint() {
  await applyLocalComputeEndpoint('');
  const input = document.getElementById('mobileEndpointInput');
  if (input) {
    input.value = _getDefaultMobileInputEndpoint();
    checkMobileMixedContentHint(input.value);
  }
}
window.resetMobileEndpoint = resetMobileEndpoint;

function recordRecentEndpoint(url) {
  if (!url || !/^https?:\/\//i.test(url)) return;
  try {
    const clean = url.replace(/\/+$/, '');
    const list = JSON.parse(localStorage.getItem(RECENT_ENDPOINTS_KEY) || '[]');
    const next = [clean, ...(Array.isArray(list) ? list.filter(x => x !== clean) : [])].slice(0, 5);
    localStorage.setItem(RECENT_ENDPOINTS_KEY, JSON.stringify(next));
    renderMobileRecentEndpoints();
  } catch (_) { }
}

function renderMobileRecentEndpoints() {
  const wrap = document.getElementById('mobileRecentWrap');
  const listEl = document.getElementById('mobileRecentEndpoints');
  if (!wrap || !listEl) return;
  let items = [];
  try {
    items = JSON.parse(localStorage.getItem(RECENT_ENDPOINTS_KEY) || '[]');
  } catch (_) { }
  if (!Array.isArray(items) || items.length === 0) {
    wrap.classList.add('hidden');
    return;
  }
  wrap.classList.remove('hidden');
  listEl.innerHTML = items.map(u => `
    <button type="button" class="mobile-recent-chip" data-endpoint-url="${escapeHtml(u)}">
      <span>${escapeHtml(u)}</span>
      <cgo-icon name="chevron-right" size="14" aria-hidden="true"></cgo-icon>
    </button>
  `).join('');
}

function switchMobileGuideMode(mode) {
  mobileState.guideMode = mode === 'remote' ? 'remote' : 'lan';
  const isLan = mobileState.guideMode === 'lan';
  const btnLan = document.getElementById('mobileGuideTabLan');
  const btnRem = document.getElementById('mobileGuideTabRemote');
  if (btnLan) {
    btnLan.classList.toggle('active', isLan);
    btnLan.setAttribute('aria-selected', isLan ? 'true' : 'false');
  }
  if (btnRem) {
    btnRem.classList.toggle('active', !isLan);
    btnRem.setAttribute('aria-selected', !isLan ? 'true' : 'false');
  }
  document.getElementById('mobileGuideLanBody')?.classList.toggle('hidden', !isLan);
  document.getElementById('mobileGuideRemoteBody')?.classList.toggle('hidden', isLan);
}
window.switchMobileGuideMode = switchMobileGuideMode;

// ==========================================================================
// 桌面端：移动端协同与草稿收件箱
// ==========================================================================
function _renderDesktopSyncLanBox() {
  const box = document.getElementById('desktopSyncLanBox');
  if (!box) return;
  const net = window.systemHardwareInfo?.network;
  if (!net) {
    box.innerHTML = '<div>尚未连接到算力后端服务，连接后可查看本机局域网配对地址。</div>';
    return;
  }
  if (net.lan_accessible && Array.isArray(net.lan_urls) && net.lan_urls.length > 0) {
    box.innerHTML = `
      <div><strong>局域网服务已开启：</strong>用手机浏览器打开下方任意同 Wi-Fi 地址，即可进入移动端伴侣版：</div>
      ${net.lan_urls.map(u => `
        <div class="desktop-sync-url-row">
          <code>${escapeHtml(u)}</code>
          <button type="button" class="nav-btn" data-copy-val="${escapeHtml(u)}" data-copy-tip="已复制手机访问地址">
            <cgo-icon name="copy" size="12" aria-hidden="true"></cgo-icon> 复制地址
          </button>
        </div>
      `).join('')}
    `;
  } else {
    box.innerHTML = `
      <div><strong>当前仅限本机访问 (${escapeHtml(net.bind_host || '127.0.0.1')}:${net.bind_port || 7860})：</strong>如需手机在同 Wi-Fi 下直连，请重启服务时加上 <code>--lan</code> 参数：</div>
      <div class="desktop-sync-url-row">
        <code>./start.sh --lan</code>
        <button type="button" class="nav-btn" data-copy-val="./start.sh --lan" data-copy-tip="已复制 macOS/Linux 启动命令">
          <cgo-icon name="copy" size="12" aria-hidden="true"></cgo-icon> 复制
        </button>
      </div>
      <div class="desktop-sync-url-row">
        <code>start.bat --lan</code>
        <button type="button" class="nav-btn" data-copy-val="start.bat --lan" data-copy-tip="已复制 Windows 启动命令">
          <cgo-icon name="copy" size="12" aria-hidden="true"></cgo-icon> 复制
        </button>
      </div>
    `;
  }
}

async function refreshDesktopMobileInbox(showFeedback = false) {
  const listEl = document.getElementById('desktopMobileDraftsList');
  const badge = document.getElementById('desktopMobileInboxBadge');
  try {
    const res = await apiFetch('/api/mobile/drafts');
    if (!res.ok) return;
    const data = await res.json();
    const drafts = Array.isArray(data.drafts) ? data.drafts : [];
    window._cachedMobileDrafts = drafts;

    if (badge) {
      badge.innerText = String(drafts.length);
      badge.classList.toggle('hidden', drafts.length === 0);
    }

    if (!listEl) return;
    if (drafts.length === 0) {
      listEl.innerHTML = '<div class="empty-hint">暂无来自移动端的路径草稿或补录干声</div>';
      return;
    }

    listEl.innerHTML = drafts.map(d => {
      const isPath = d.type === 'path';
      const detail = isPath ? (d.summary || '') : (d.transcript || '未填写台词备注');
      const resolvedAudio = isPath ? '' : apiMediaUrl(d.audio_url || '');
      return `
        <div class="desktop-inbox-item">
          <div class="desktop-inbox-item-top">
            <div class="desktop-inbox-item-meta">
              <cgo-badge variant="${isPath ? 'info' : 'warning'}">${isPath ? '路径草稿' : '补录干声'}</cgo-badge>
              <strong>${escapeHtml(d.title || '未命名')}</strong>
            </div>
            <div class="desktop-inbox-item-actions">
              ${isPath ? `
                <button type="button" class="nav-btn" data-draft-action="import" data-draft-id="${escapeHtml(d.id)}">
                  <cgo-icon name="upload" size="13" aria-hidden="true"></cgo-icon> 载入画布
                </button>
              ` : `
                <button type="button" class="nav-btn" data-draft-action="play" data-audio-url="${escapeHtml(d.audio_url || '')}" data-draft-title="${escapeHtml(d.title || '补录干声')}">
                  <cgo-icon name="play" size="13" aria-hidden="true"></cgo-icon> 试听
                </button>
                <button type="button" class="nav-btn" data-draft-action="send-vc" data-draft-id="${escapeHtml(d.id)}">
                  <cgo-icon name="transfer" size="13" aria-hidden="true"></cgo-icon> 发送到声线重配
                </button>
                <a class="nav-btn" href="${escapeHtml(resolvedAudio)}" download="${escapeHtml(d.audio_filename || 'take.wav')}">
                  <cgo-icon name="download" size="13" aria-hidden="true"></cgo-icon> 下载
                </a>
              `}
              <button type="button" class="nav-btn" data-draft-action="delete" data-draft-id="${escapeHtml(d.id)}">
                <cgo-icon name="delete" size="13" aria-hidden="true"></cgo-icon> 删除
              </button>
            </div>
          </div>
          <div class="desktop-inbox-item-summary">${escapeHtml(detail)}</div>
        </div>
      `;
    }).join('');

    if (showFeedback) showToast(`已刷新收件箱（共 ${drafts.length} 条）`, 'info');
  } catch (e) {
    if (showFeedback) showToast('刷新收件箱失败：' + e.message, 'danger');
  }
}
window.refreshDesktopMobileInbox = refreshDesktopMobileInbox;

async function openDesktopMobileSyncDialog() {
  _renderDesktopSyncLanBox();
  const dialog = document.getElementById('desktopMobileSyncDialog');
  if (dialog && typeof dialog.showModal === 'function') {
    dialog.showModal();
  }
  await refreshDesktopMobileInbox(false);
}
window.openDesktopMobileSyncDialog = openDesktopMobileSyncDialog;

function importMobilePathDraft(draftId) {
  const drafts = window._cachedMobileDrafts || [];
  const draft = drafts.find(d => d.id === draftId && d.type === 'path');
  if (!draft) {
    showToast('未找到对应的路径草稿', 'warning');
    return;
  }
  const ok = loadGraphFromJson({ nodes: draft.nodes, edges: draft.edges || [] });
  if (ok) {
    switchRibbonTab('wiring');
    autoLayoutNodes();
    setTimeout(() => zoomToFit(), 60);
    const dialog = document.getElementById('desktopMobileSyncDialog');
    if (dialog && dialog.open) dialog.close();
  }
}
window.importMobilePathDraft = importMobilePathDraft;

async function deleteMobileDraft(draftId) {
  try {
    const res = await apiFetch(`/api/mobile/drafts/${encodeURIComponent(draftId)}`, { method: 'DELETE' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    await refreshDesktopMobileInbox(false);
    showToast('已删除该条协同记录', 'info');
  } catch (e) {
    showToast('删除失败：' + e.message, 'danger');
  }
}
window.deleteMobileDraft = deleteMobileDraft;

// 页面初始化
document.addEventListener('DOMContentLoaded', () => {
  syncMobileModeAttr();
  if (window.matchMedia) {
    const mq = window.matchMedia('(max-width: 768px)');
    const onMqChange = () => {
      syncMobileModeAttr();
      if (isMobileMode()) {
        renderMobilePathTrack();
        updateMobileComputeUI();
      }
    };
    if (typeof mq.addEventListener === 'function') mq.addEventListener('change', onMqChange);
    else if (typeof mq.addListener === 'function') mq.addListener(onMqChange);
  }
  if (!isLocalOriginHost()) {
    const guideBtn = document.getElementById('openOnlineGuideBtn');
    if (guideBtn) guideBtn.classList.remove('hidden');
  }
  initThemeColorSync();
  initDialogClosedByFallback();
  initMobileCompanion();
  initSystemStatus();
  loadVoices();
  if (typeof refreshVcStatus === 'function') refreshVcStatus(false);
  initMasterAudioEvents();
  initFreeformCanvasEvents();
  initRibbonInteractions();

  // 移动模式默认加载单线 3 段示例；桌面端默认加载 13 节点大兴机场线拓扑模板
  if (isMobileMode()) {
    loadMobileDemoPath(true);
  } else {
    loadSubwayTemplate();
  }

  // 初始自适应一次视口
  setTimeout(() => {
    zoomToFit();
    updateRibbonMetrics();
  }, 120);
});

