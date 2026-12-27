/**
 * CGo Voice (CGo 播音工厂) - 基于 CGoUI、微软 Office Ribbon 与 苹果无边记 (Apple Freeform) 架构的前端核心逻辑
 */

// =====================================================================
// 全局公共工具：本地算力端点解析、Toast 提示与剪贴板
// =====================================================================
const DEFAULT_LOCAL_API_BASE = 'http://127.0.0.1:7860';
const API_BASE_STORAGE_KEY = 'cgo_voice_api_base';
const API_TOKEN_STORAGE_KEY = 'cgo_voice_api_token';

function isPrivateOrLocalHostname(host) {
  if (!host) return true;
  const h = host.toLowerCase();
  if (h === '127.0.0.1' || h === 'localhost' || h === '::1' || h === '[::1]' || h.endsWith('.local')) {
    return true;
  }
  if (/^10\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(h)) return true;
  if (/^192\.168\.\d{1,3}\.\d{1,3}$/.test(h)) return true;
  if (/^172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}$/.test(h)) return true;
  if (/^100\.(6[4-9]|[7-9]\d|1[0-1]\d|12[0-7])\.\d{1,3}\.\d{1,3}$/.test(h)) return true;
  return false;
}

function isLocalOriginHost() {
  const host = (window.location && window.location.hostname) || '';
  const port = (window.location && window.location.port) || '';
  return isPrivateOrLocalHostname(host) || port === '7860';
}

function resolveInitialApiBase() {
  try {
    const params = new URLSearchParams(window.location.search || '');
    const tokenParam = (params.get('token') || '').trim();
    if (tokenParam) {
      localStorage.setItem(API_TOKEN_STORAGE_KEY, tokenParam);
      params.delete('token');
      const nextSearch = params.toString();
      const nextUrl = `${window.location.pathname}${nextSearch ? '?' + nextSearch : ''}${window.location.hash || ''}`;
      window.history.replaceState(null, '', nextUrl);
    }
    const apiParam = (params.get('api') || '').trim();
    if (apiParam === 'reset' || apiParam === 'local') {
      localStorage.removeItem(API_BASE_STORAGE_KEY);
    } else if (/^https?:\/\//i.test(apiParam)) {
      const cleaned = apiParam.replace(/\/+$/, '');
      localStorage.setItem(API_BASE_STORAGE_KEY, cleaned);
      return cleaned;
    }
    const saved = (localStorage.getItem(API_BASE_STORAGE_KEY) || '').trim();
    if (/^https?:\/\//i.test(saved)) {
      return saved.replace(/\/+$/, '');
    }
  } catch (_) { }
  return isLocalOriginHost() ? '' : DEFAULT_LOCAL_API_BASE;
}

let API_BASE = resolveInitialApiBase();

function getApiToken() {
  try {
    return (localStorage.getItem(API_TOKEN_STORAGE_KEY) || '').trim();
  } catch (_) {
    return '';
  }
}

function setApiToken(token) {
  try {
    const clean = (token || '').trim();
    if (clean) localStorage.setItem(API_TOKEN_STORAGE_KEY, clean);
    else localStorage.removeItem(API_TOKEN_STORAGE_KEY);
  } catch (_) { }
}

function apiUrl(path) {
  if (!path || typeof path !== 'string') return path;
  if (/^https?:\/\//i.test(path) || path.startsWith('blob:') || path.startsWith('data:')) {
    return path;
  }
  const normalized = path.startsWith('/') ? path : `/${path}`;
  return API_BASE ? `${API_BASE}${normalized}` : normalized;
}

function apiMediaUrl(path) {
  const url = apiUrl(path);
  const token = getApiToken();
  if (!token || !url || url.startsWith('blob:') || url.startsWith('data:')) return url;
  const sep = url.includes('?') ? '&' : '?';
  return `${url}${sep}token=${encodeURIComponent(token)}`;
}

async function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {});
  const token = getApiToken();
  if (token && !headers.has('X-CGo-Token')) {
    headers.set('X-CGo-Token', token);
  }
  const res = await fetch(apiUrl(path), { ...options, headers });
  if (res.status === 401) {
    document.getElementById('mobileTokenFieldWrap')?.classList.remove('hidden');
    if (isMobileMode()) {
      showToast('需要算力主机访问口令，请在「算力」页填写口令后重试', 'warning', 4500);
    } else {
      const entered = window.prompt('该算力主机启用了访问口令 (--token)，请输入口令：', token);
      if (entered !== null && entered.trim()) {
        setApiToken(entered.trim());
        const retryHeaders = new Headers(options.headers || {});
        retryHeaders.set('X-CGo-Token', entered.trim());
        return await fetch(apiUrl(path), { ...options, headers: retryHeaders });
      }
    }
  }
  return res;
}

async function applyLocalComputeEndpoint(rawUrl) {
  const trimmed = (rawUrl || '').trim().replace(/\/+$/, '');
  if (!trimmed) {
    localStorage.removeItem(API_BASE_STORAGE_KEY);
    API_BASE = isLocalOriginHost() ? '' : DEFAULT_LOCAL_API_BASE;
  } else if (/^https?:\/\//i.test(trimmed)) {
    localStorage.setItem(API_BASE_STORAGE_KEY, trimmed);
    API_BASE = trimmed;
  } else {
    showToast('请输入以 http:// 或 https:// 开头的有效本地算力地址', 'warning');
    return;
  }
  window.systemHardwareInfo = null;
  await initSystemStatus();
  loadVoices();
  if (document.getElementById('hardwareOverlay')?.style.display === 'block') {
    openHardwareModal();
  }
}
window.applyLocalComputeEndpoint = applyLocalComputeEndpoint;

// 仅在线版：本地算力下载与启动统一向导控制
function updateOnlineGuideStatus() {
  const badge = document.getElementById('onlineGuideConnBadge');
  const input = document.getElementById('onlineGuideEndpointInput');
  if (input) {
    input.value = API_BASE || DEFAULT_LOCAL_API_BASE;
  }
  if (!badge) return;
  if (window.systemHardwareInfo) {
    badge.setAttribute('variant', 'success');
    badge.innerText = `已连接 (${window.systemHardwareInfo.short_name || window.systemHardwareInfo.device})`;
  } else {
    badge.setAttribute('variant', 'warning');
    badge.innerText = '未连接本地算力';
  }
}

function switchOnlineGuideOs(os) {
  const isWin = os === 'win';
  const btnWin = document.getElementById('guideTabWin');
  const btnMac = document.getElementById('guideTabMac');
  if (btnWin) btnWin.classList.toggle('active', isWin);
  if (btnMac) btnMac.classList.toggle('active', !isWin);
  document.querySelectorAll('.guide-os-win').forEach(el => el.classList.toggle('hidden', !isWin));
  document.querySelectorAll('.guide-os-mac').forEach(el => el.classList.toggle('hidden', isWin));
}
window.switchOnlineGuideOs = switchOnlineGuideOs;

function openOnlineGuideModal() {
  const overlay = document.getElementById('onlineGuideOverlay');
  if (!overlay) return;
  const isWin = /Win/i.test(navigator.platform || navigator.userAgent || '');
  switchOnlineGuideOs(isWin ? 'win' : 'mac');
  updateOnlineGuideStatus();
  overlay.style.display = 'block';
}
window.openOnlineGuideModal = openOnlineGuideModal;

function closeOnlineGuideModal(e) {
  if (e && e.target && e.target !== document.getElementById('onlineGuideOverlay') && !e.target.classList.contains('dialog-close-btn')) {
    return;
  }
  const overlay = document.getElementById('onlineGuideOverlay');
  if (overlay) overlay.style.display = 'none';
}
window.closeOnlineGuideModal = closeOnlineGuideModal;

function dismissOnlineGuideAuto() {
  localStorage.setItem('cgo_voice_hide_online_guide', 'true');
  closeOnlineGuideModal();
  showToast('已关闭自动弹出，随时可点击顶部「本地算力教程」重新打开', 'info');
}
window.dismissOnlineGuideAuto = dismissOnlineGuideAuto;

function showToast(message, type = 'info', duration = 3000) {
  let toastEl = document.querySelector('cgo-toast');
  if (!toastEl) {
    toastEl = document.createElement('cgo-toast');
    document.body.appendChild(toastEl);
  }
  if (typeof toastEl.show === 'function') {
    return toastEl.show(message, type, duration);
  }
  // Fallback 浮层
  let fallback = document.getElementById('cgo-fallback-toast');
  if (!fallback) {
    fallback = document.createElement('div');
    fallback.id = 'cgo-fallback-toast';
    fallback.style.cssText = 'position:fixed;top:20px;right:20px;z-index:99999;transition:all 0.3s;display:flex;flex-direction:column;gap:8px;pointer-events:none;';
    document.body.appendChild(fallback);
  }
  const item = document.createElement('div');
  const bgMap = { success: 'var(--success-color, #10b981)', danger: 'var(--danger-color, #ef4444)', warning: 'var(--warning-color, #f59e0b)', info: 'var(--primary-color, #00263b)' };
  item.style.cssText = 'background:' + (bgMap[type] || '#00263b') + ';color:#fff;padding:8px 16px;border-radius:6px;font-size:var(--font-size-base-sub, 12px);font-weight:600;box-shadow:0 4px 12px rgba(0,0,0,0.15);pointer-events:auto;';
  item.textContent = message;
  fallback.appendChild(item);
  setTimeout(() => {
    item.style.opacity = '0';
    setTimeout(() => item.remove(), 300);
  }, duration);
}

async function copyText(text, successTip = '已复制到剪贴板') {
  if (!text) return false;
  try {
    if (navigator?.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
    }
    if (successTip) showToast(successTip, 'success');
    return true;
  } catch (err) {
    showToast('复制失败，请手动选择复制', 'danger');
    return false;
  }
}


// 全局应用状态
let state = {
  voices: [],
  selectedVoiceId: null,
  activeAudioTab: 'record',
  recordedBlob: null,
  previewObjectUrl: null,
  isSubmittingVoice: false,
  classicPollTimer: null,

  // 经典朗读状态
  playbackRates: [1.0, 1.25, 1.5, 2.0, 0.75],
  currentRateIdx: 0,
  isMasterPlaying: false,
  masterBlobUrl: null
};

// 样例文本库
const SAMPLES = {
  prose: `走在深秋的林间小道上，脚下是松软的落叶，踩上去发出沙沙的声响。阳光透过稀疏的枝丫洒下来，斑驳地铺在地面上。`,
  tech: `大语言模型与语音合成技术的深度融合，正在重构人机自然交互的边界。通过几秒钟的极简音频采样，深度声学模型便能解耦声色特征与语言韵律。`,
  story: `风雪呼啸的寒夜，客栈的木门被狂风吹得吱呀作响。少年抖落斗篷上的积雪，在炭火旁缓缓坐下。`
};

// 初始化 Ribbon 交互微细节 (双击折叠、快捷键、历史折叠状态恢复)
function initRibbonInteractions() {
  // 恢复之前保存的折叠状态
  if (localStorage.getItem('office_ribbon_collapsed') === 'true') {
    toggleRibbonCollapse(true);
  }

  // 双击 Ribbon 选项卡按钮折叠/展开
  document.querySelectorAll('.ribbon-tab-btn').forEach(btn => {
    btn.addEventListener('dblclick', (e) => {
      e.preventDefault();
      toggleRibbonCollapse();
    });
  });

  // 键盘快捷键 F1 打开关于与帮助；Ctrl+F1 / Cmd+F1 快速折叠/展开 Ribbon
  window.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && (e.key === 'F1' || e.keyCode === 112)) {
      e.preventDefault();
      toggleRibbonCollapse();
    } else if (e.key === 'F1' || e.keyCode === 112) {
      e.preventDefault();
      openAboutHelpModal();
    }
  });
}

// 全局缓存硬件与模型状态
window.systemHardwareInfo = null;
window.systemModelStatus = null;
window.systemComputeLatencyMs = null;
let modelDownloadPollTimer = null;

// 检查系统状态与硬件探针
async function initSystemStatus() {
  const t0 = performance.now();
  try {
    const res = await fetch(apiUrl('/api/status'));
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    window.systemComputeLatencyMs = Math.max(1, Math.round(performance.now() - t0));
    window.systemHardwareInfo = data;
    window.systemModelStatus = data.model_details;
    updateOnlineGuideStatus();
    if (API_BASE) recordRecentEndpoint(API_BASE);
    if (data.network && data.network.auth_required) {
      document.getElementById('mobileTokenFieldWrap')?.classList.remove('hidden');
    }
    updateMobileComputeUI();
    refreshDesktopMobileInbox(false);

    // 1. 更新硬件算力角标
    const deviceBadge = document.getElementById('deviceStatusBadge');
    if (deviceBadge && data.device_name) {
      deviceBadge.innerText = data.device_name;
    }

    // 2. 更新 Ribbon 中的后端标签
    const backendBadge = document.getElementById('ribbonBackendBadge');
    if (backendBadge) {
      if (data.device === 'cuda') {
        backendBadge.innerText = 'NVIDIA CUDA (FP16)';
      } else if (data.device === 'mps') {
        backendBadge.innerText = 'Metal MPS';
      } else {
        backendBadge.innerText = '多核 CPU (16步)';
      }
    }

    // 3. 更新底模状态角标
    const modelBadge = document.getElementById('modelStatusBadge');
    const modelItem = document.getElementById('statusModelItem');
    if (modelBadge && modelItem) {
      if (data.models_ready) {
        modelBadge.innerText = '声学底模已就绪';
        modelItem.classList.remove('warning');
      } else {
        modelBadge.innerText = '底模未就绪 (点击获取)';
        modelItem.classList.add('warning');
        // 首次启动若未就绪，温和提示
        if (!sessionStorage.getItem('model_hub_prompted')) {
          sessionStorage.setItem('model_hub_prompted', 'true');
          showToast('检测到声学大模型尚未下载，点击底部状态栏可一键高速配置', 'warning');
        }
      }
    }
  } catch (err) {
    console.warn('Status fetch error:', err);
    window.systemComputeLatencyMs = null;
    window.systemHardwareInfo = null;
    updateOnlineGuideStatus();
    updateMobileComputeUI();
    const deviceBadge = document.getElementById('deviceStatusBadge');
    const modelBadge = document.getElementById('modelStatusBadge');
    const modelItem = document.getElementById('statusModelItem');
    if (deviceBadge) deviceBadge.innerText = '未连接本地算力 (点击查看教程)';
    if (modelBadge) modelBadge.innerText = '等待本地引擎';
    if (modelItem) modelItem.classList.add('warning');
    if (!isMobileMode() && !isLocalOriginHost() && !localStorage.getItem('cgo_voice_hide_online_guide') && !sessionStorage.getItem('online_guide_auto_opened')) {
      sessionStorage.setItem('online_guide_auto_opened', 'true');
      openOnlineGuideModal();
    } else if (API_BASE && !sessionStorage.getItem('local_engine_prompted')) {
      sessionStorage.setItem('local_engine_prompted', 'true');
      showToast(`当前未连接到算力服务 (${API_BASE})`, 'warning', 4500);
    }
  }
}

// 打开模型管理中心弹窗
async function openModelHubModal() {
  const overlay = document.getElementById('modelHubOverlay');
  if (overlay) {
    overlay.style.display = 'block';
    await checkModelHubStatus();
  }
}

// 关闭模型管理中心弹窗
function closeModelHubModal(e) {
  if (e && e.target && e.target !== document.getElementById('modelHubOverlay') && !e.target.classList.contains('dialog-close-btn')) {
    return;
  }
  const overlay = document.getElementById('modelHubOverlay');
  if (overlay) overlay.style.display = 'none';
}

// 检查模型状态
async function checkModelHubStatus(isManual = false) {
  const recheckBtn = document.getElementById('recheckStatusBtn');
  const recheckIcon = document.getElementById('recheckStatusIcon');
  if (isManual && recheckBtn && recheckIcon) {
    recheckBtn.disabled = true;
    recheckIcon.classList.add('cgo-spin');
  }

  try {
    const res = await apiFetch('/api/models/status');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    window.systemModelStatus = data;

    renderModelCards(data);

    // 同步底部状态栏
    const modelBadge = document.getElementById('modelStatusBadge');
    const modelItem = document.getElementById('statusModelItem');
    if (modelBadge && modelItem) {
      if (data.all_ready) {
        modelBadge.innerText = '声学底模已就绪';
        modelItem.classList.remove('warning');
      } else {
        modelBadge.innerText = '底模未就绪 (点击获取)';
        modelItem.classList.add('warning');
      }
    }

    if (isManual) {
      showToast(data.all_ready ? '所有声学底模均已完整就绪！' : '部分模型尚未就绪，可点击一键下载', data.all_ready ? 'success' : 'info');
    }
  } catch (err) {
    console.error('Failed to check model status:', err);
    if (isManual) showToast('模型状态探测失败: ' + err.message, 'danger');
  } finally {
    if (isManual && recheckBtn && recheckIcon) {
      setTimeout(() => {
        recheckBtn.disabled = false;
        recheckIcon.classList.remove('cgo-spin');
      }, 400);
    }
  }
}

// 辅助函数：友好缩短并美化模型缓存路径
function formatModelPath(path) {
  if (!path) return '未就绪';
  if (path === 'ModelScope Cache') return 'ModelScope 官方缓存 (自动就绪)';
  // 将常见的 macOS / Linux 用户目录路径前缀缩短为 ~
  let p = path.replace(/^\/(?:Users|home)\/[^\/]+/, '~');
  // 提取长哈希快照路径中的关键信息，消除几十位十六进制的视觉噪音
  p = p.replace(/\/snapshots\/[a-f0-9]{20,}\//, '/.../');
  return p;
}

// 渲染模型组件列表
function renderModelCards(data) {
  const container = document.getElementById('modelSpecsContainer');
  if (!container) return;

  const models = [
    { key: 'f5_tts', ...data.f5_tts },
    { key: 'vocos', ...data.vocos },
    { key: 'asr', ...data.asr }
  ];
  if (data.chatterbox_vc) {
    models.push({ key: 'chatterbox_vc', ...data.chatterbox_vc });
  }

  container.innerHTML = models.map(m => {
    const formattedPath = formatModelPath(m.path);
    const optTag = m.optional ? ' <span style="font-size:10px;opacity:0.7;">(可选)</span>' : '';
    return `
      <div class="model-spec-card ${m.ready ? 'is-ready' : 'is-missing'}">
        <div class="model-spec-main">
          <div class="model-spec-icon-badge ${m.ready ? 'ready' : 'missing'}">
            <cgo-icon name="${m.ready ? 'check-circle' : 'time'}" size="18"></cgo-icon>
          </div>
          <div class="model-spec-content">
            <div class="model-spec-header-line">
              <span class="model-spec-name" title="${escapeHtml(m.name)}">${escapeHtml(m.name)}${optTag}</span>
              <span class="model-spec-size-badge">${escapeHtml(m.approx_size)}</span>
            </div>
            <div class="model-spec-sub-line">
              ${m.ready ? `
                <span class="model-spec-path-label">已缓存:</span>
                <span class="model-spec-path-pill" title="${escapeHtml(m.path || '本地已缓存')}">
                  <span class="path-text">${escapeHtml(formattedPath)}</span>
                </span>
              ` : `
                <span class="model-spec-missing-pill">
                  <span class="missing-dot"></span> 待下载（缺少本地权重）
                </span>
              `}
            </div>
          </div>
        </div>
        <div class="model-spec-status-col">
          <div class="model-status-chip ${m.ready ? 'ready' : 'missing'}">
            <span class="status-chip-dot"></span>
            <span class="status-chip-text">${m.ready ? '已就绪' : '未就绪'}</span>
          </div>
        </div>
      </div>
    `;
  }).join('');
}

// 触发后台下载任务
async function triggerModelDownload() {
  const btn = document.getElementById('startDownloadBtn');
  const mirrorEl = document.getElementById('modelMirrorSelect');
  const mirror = mirrorEl ? mirrorEl.value : 'https://hf-mirror.com';

  const formData = new FormData();
  formData.append('mirror', mirror);

  try {
    if (btn) {
      btn.disabled = true;
      btn.innerHTML = '<cgo-icon name="time" size="14" class="cgo-spin"></cgo-icon> <span>正在提交请求...</span>';
    }
    const res = await apiFetch('/api/models/download', {
      method: 'POST',
      body: formData
    });
    const result = await res.json();
    showToast(result.message, 'info');

    const progressRow = document.getElementById('modelDownloadProgressRow');
    if (progressRow) progressRow.style.display = 'block';
    startPollingModelDownload();
  } catch (e) {
    showToast('启动下载任务失败: ' + e.message, 'danger');
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = '<cgo-icon name="download" size="14"></cgo-icon> <span>一键高速下载全部底模</span>';
    }
  }
}

// 轮询下载进度
function startPollingModelDownload() {
  if (modelDownloadPollTimer) clearInterval(modelDownloadPollTimer);

  modelDownloadPollTimer = setInterval(async () => {
    try {
      const res = await apiFetch('/api/models/progress');
      if (!res.ok) return;
      const data = await res.json();

      const textEl = document.getElementById('modelProgressText');
      const pctEl = document.getElementById('modelProgressPct');
      const barEl = document.getElementById('modelProgressBar');
      const btn = document.getElementById('startDownloadBtn');

      if (textEl) textEl.innerText = data.message;
      if (pctEl) pctEl.innerText = `${data.progress}%`;
      if (barEl) barEl.style.width = `${data.progress}%`;

      if (data.status === 'success') {
        clearInterval(modelDownloadPollTimer);
        if (btn) {
          btn.disabled = false;
          btn.innerHTML = '<cgo-icon name="check" size="14"></cgo-icon> <span>下载完成，已就绪</span>';
        }
        showToast('声学底模与 ASR 组件下载完成！', 'success');
        checkModelHubStatus();
      } else if (data.status === 'failed') {
        clearInterval(modelDownloadPollTimer);
        if (btn) {
          btn.disabled = false;
          btn.innerHTML = '<cgo-icon name="refresh" size="14"></cgo-icon> <span>重新尝试下载</span>';
        }
        showToast('下载中断：' + data.message, 'danger');
      }
    } catch (err) {
      console.warn('Progress fetch error:', err);
    }
  }, 1000);
}

// 打开硬件拓扑详情弹窗
function openHardwareModal() {
  const overlay = document.getElementById('hardwareOverlay');
  if (!overlay) return;
  overlay.style.display = 'block';

  const hw = window.systemHardwareInfo;
  const card = document.getElementById('hardwareInfoCard');
  const tipBox = document.getElementById('hardwareTipBox');
  if (!card) return;

  const currentEndpoint = API_BASE || window.location.origin;
  const endpointConfigHtml = (!isLocalOriginHost() || API_BASE) ? `
    <div style="background: var(--card-bg); border: 1px solid var(--office-border); border-radius: 8px; padding: 12px 14px;">
      <div style="font-size: 12px; font-weight: 600; margin-bottom: 6px; color: var(--text-main);">本地算力服务地址 (Local Compute Endpoint)</div>
      <div style="display: flex; gap: 8px; align-items: center;">
        <input type="text" id="localComputeEndpointInput" class="cgo-native-input" value="${escapeHtml(API_BASE || DEFAULT_LOCAL_API_BASE)}" placeholder="http://127.0.0.1:7860" style="flex: 1; font-size: 12px;" />
        <cgo-button variant="primary" size="sm" onclick="applyLocalComputeEndpoint(document.getElementById('localComputeEndpointInput')?.value)">重新连接</cgo-button>
      </div>
    </div>
  ` : '';

  if (!hw) {
    card.innerHTML = `
      <div style="background: var(--card-bg); border: 1px solid var(--office-border); border-radius: 8px; padding: 14px;">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
          <span style="font-size: 14px; font-weight: 600;">算力连接状态:</span>
          <cgo-badge variant="danger">未连接</cgo-badge>
        </div>
        <div style="font-size: 13px; color: var(--text-main); line-height: 1.6;">
          当前无法访问本地算力接口 <code>${escapeHtml(currentEndpoint)}</code>。请确保您已在本机运行 <strong>CGo Voice</strong> 服务端（<code>./start.sh</code> 或 <code>start.bat</code>）。
        </div>
      </div>
      ${endpointConfigHtml}
    `;
    if (tipBox) {
      tipBox.style.background = 'rgba(216, 59, 1, 0.08)';
      tipBox.style.border = '1px solid rgba(216, 59, 1, 0.2)';
      tipBox.style.color = 'var(--text-main)';
      tipBox.innerHTML = '<strong><cgo-icon name="info" size="13" style="vertical-align: -2px;"></cgo-icon> 线上界面 + 本地算力指引：</strong> 需在本机下载并启动 CGo Voice 算力服务，推荐使用 Chrome / Edge 浏览器。 <a href="javascript:void(0)" onclick="closeHardwareModal(); openOnlineGuideModal();" style="color: var(--primary-color, #0078d4); font-weight: 600; text-decoration: underline;">打开完整下载与启动教程</a>';
    }
    return;
  }

  const isCuda = hw.device === 'cuda';
  const isMps = hw.device === 'mps';

  card.innerHTML = `
    <div style="background: var(--card-bg); border: 1px solid var(--office-border); border-radius: 8px; padding: 14px;">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
        <span style="font-size: 14px; font-weight: 600;">当前活跃设备:</span>
        <cgo-badge variant="${isCuda ? 'success' : isMps ? 'info' : 'warning'}">${hw.device.toUpperCase()}</cgo-badge>
      </div>
      <div style="font-size: 15px; font-weight: 700; color: var(--office-excel-primary); margin-bottom: 6px;">
        ${escapeHtml(hw.device_name)}
      </div>
      <div style="font-size: 12px; color: var(--text-light); line-height: 1.6;">
        <div>加速架构: <strong>${escapeHtml(hw.acceleration)}</strong></div>
        <div>计算精度: <strong>${escapeHtml(hw.precision.toUpperCase())}</strong></div>
        <div>声学大模型: <strong>${escapeHtml(hw.engine)}</strong></div>
      </div>
    </div>
    ${endpointConfigHtml}
  `;

  if (tipBox) {
    if (isCuda) {
      tipBox.style.background = 'rgba(16, 124, 65, 0.08)';
      tipBox.style.border = '1px solid rgba(16, 124, 65, 0.2)';
      tipBox.style.color = 'var(--text-main)';
      tipBox.innerHTML = '<strong><cgo-icon name="sparkle" size="13" style="vertical-align: -2px;"></cgo-icon> NVIDIA CUDA 性能调优就绪：</strong> 当前处于极致高吞吐推理模式，支持原生半精度 (FP16) 连续流匹配。短语生成延迟预计 < 0.5 秒。';
    } else if (isMps) {
      tipBox.style.background = 'rgba(0, 120, 212, 0.08)';
      tipBox.style.border = '1px solid rgba(0, 120, 212, 0.2)';
      tipBox.style.color = 'var(--text-main)';
      tipBox.innerHTML = '<strong><cgo-icon name="view-grid" size="13" style="vertical-align: -2px;"></cgo-icon> Apple Silicon Metal MPS 加速就绪：</strong> 充分利用统一内存 (Unified Memory) 架构与 Neural Engine 协处理器，秒级高保真声音复刻。';
    } else {
      tipBox.style.background = 'rgba(216, 59, 1, 0.08)';
      tipBox.style.border = '1px solid rgba(216, 59, 1, 0.2)';
      tipBox.style.color = 'var(--text-main)';
      tipBox.innerHTML = '<strong><cgo-icon name="settings" size="13" style="vertical-align: -2px;"></cgo-icon> 纯 CPU 计算模式：</strong> 未检测到可用独显。系统已自动启用 16 步高效流匹配求解算法，以确保在 Intel/AMD CPU 上保持流畅度。';
    }
  }
}

// 关闭硬件拓扑详情弹窗
function closeHardwareModal(e) {
  if (e && e.target && e.target !== document.getElementById('hardwareOverlay') && !e.target.classList.contains('dialog-close-btn')) {
    return;
  }
  const overlay = document.getElementById('hardwareOverlay');
  if (overlay) overlay.style.display = 'none';
}

// 打开关于与帮助详情弹窗
function openAboutHelpModal() {
  const overlay = document.getElementById('aboutHelpOverlay');
  if (overlay) overlay.style.display = 'block';
}

// 关闭关于与帮助详情弹窗
function closeAboutHelpModal(e) {
  if (e && e.target && e.target !== document.getElementById('aboutHelpOverlay') && !e.target.classList.contains('dialog-close-btn')) {
    return;
  }
  const overlay = document.getElementById('aboutHelpOverlay');
  if (overlay) overlay.style.display = 'none';
}

window.openAboutHelpModal = openAboutHelpModal;
window.closeAboutHelpModal = closeAboutHelpModal;

// 同步顶部全局音色试听按钮绑定
function syncActiveVoicePreviewBtn() {
  const previewBtn = document.getElementById('previewActiveAudioBtn');
  if (!previewBtn) return;
  const v = (state.voices || []).find(item => item.id === state.selectedVoiceId) || state.voices?.[0] || null;
  if (v) {
    previewBtn.onclick = (e) => playVoiceAudio(e, v.audio_filename);
  } else {
    previewBtn.onclick = null;
  }
}

// 加载音色列表
async function loadVoices() {
  try {
    const res = await apiFetch('/api/voices');
    const data = await res.json();
    state.voices = Array.isArray(data) ? data : [];

    const hasSelected = state.voices.some(v => v.id === state.selectedVoiceId);
    if (!hasSelected) {
      state.selectedVoiceId = state.voices.length > 0 ? state.voices[0].id : null;
    }

    renderGlobalVoiceSelect();
    renderVoiceList();
    updateAllNodeVoiceSelects();
    syncActiveVoicePreviewBtn();
    syncMobileVoiceUI();
    if (typeof refreshVcTargetVoiceOptions === 'function') refreshVcTargetVoiceOptions();
  } catch (err) {
    console.error('Failed to load voices:', err);
    syncMobileVoiceUI();
  }
}

// 渲染标题栏全局音色选择器
function renderGlobalVoiceSelect() {
  const sel = document.getElementById('titleGlobalVoiceSelect');
  if (!sel) return;
  sel.innerHTML = state.voices.map(v => {
    return `<option value="${v.id}" ${v.id === state.selectedVoiceId ? 'selected' : ''}>${escapeHtml(v.name)}</option>`;
  }).join('');
}

// 切换当前全局音色
function selectVoice(voiceId) {
  state.selectedVoiceId = voiceId;
  renderGlobalVoiceSelect();
  renderVoiceList();
  syncActiveVoicePreviewBtn();
  syncMobileVoiceUI();
}

// 播放参考音色原声
let previewAudio = new Audio();
function playVoiceAudio(event, filename) {
  if (event) event.stopPropagation();
  if (!filename || filename === 'null' || filename === 'undefined') return;
  const url = apiMediaUrl(`/voices/${filename}`);
  if (previewAudio.src === url && !previewAudio.paused) {
    previewAudio.pause();
  } else {
    previewAudio.src = url;
    previewAudio.play().catch(e => console.log('Audio play error:', e));
  }
}

// ==========================================================================
// 微软 Office Ribbon 选项卡切换
// ==========================================================================

// ==========================================================================
// 微软 Office Ribbon 选项卡切换与折叠系统
// ==========================================================================

function switchRibbonTab(tabName) {
  const tabs = ['wiring', 'phrases', 'voices', 'reader', 'vc'];
  tabs.forEach(t => {
    const btn = document.getElementById(`ribTab${t.charAt(0).toUpperCase() + t.slice(1)}`);
    if (btn) {
      if (t === tabName) btn.classList.add('active');
      else btn.classList.remove('active');
    }
  });

  // 联动切换 Ribbon 工具栏内的专属命令分组
  document.querySelectorAll('.ribbon-tab-content-group').forEach(group => {
    group.classList.remove('active');
  });
  const activeRibbonGroup = document.getElementById(`ribbonGroupSet_${tabName}`);
  if (activeRibbonGroup) {
    activeRibbonGroup.classList.add('active');
  }

  const canvasWrap = document.getElementById('mainCanvasWrapper');
  const phrasesPanel = document.getElementById('phrasesTablePanel');
  const voicesPanel = document.getElementById('voicesStudioPanel');
  const readerPanel = document.getElementById('readerStudioPanel');
  const vcPanel = document.getElementById('vcStudioPanel');

  canvasWrap.classList.add('hidden');
  phrasesPanel.classList.add('hidden');
  voicesPanel.classList.add('hidden');
  readerPanel.classList.add('hidden');
  if (vcPanel) vcPanel.classList.add('hidden');

  if (tabName === 'wiring') {
    canvasWrap.classList.remove('hidden');
    renderWires();
    updateWorldTransform();
  } else if (tabName === 'phrases') {
    phrasesPanel.classList.remove('hidden');
    renderPhrasesTable();
  } else if (tabName === 'voices') {
    voicesPanel.classList.remove('hidden');
    renderVoiceList();
  } else if (tabName === 'reader') {
    readerPanel.classList.remove('hidden');
  } else if (tabName === 'vc' && vcPanel) {
    vcPanel.classList.remove('hidden');
    if (typeof refreshVcTargetVoiceOptions === 'function') refreshVcTargetVoiceOptions();
    if (typeof refreshVcStatus === 'function') refreshVcStatus(false);
  }

  // 联动切换底部状态栏各选项卡的专属统计指标
  tabs.forEach(t => {
    const statGroup = document.getElementById(`statusStats_${t}`);
    if (statGroup) {
      if (t === tabName) statGroup.classList.remove('hidden');
      else statGroup.classList.add('hidden');
    }
  });

  updateRibbonMetrics();
}

// 切换 Ribbon 功能区折叠/展开
function toggleRibbonCollapse(forceState = null) {
  const container = document.getElementById('officeRibbonContainer');
  const icon = document.getElementById('ribbonCollapseIcon');
  const label = document.getElementById('ribbonCollapseLabel');
  if (!container) return;

  const shouldCollapse = forceState !== null ? forceState : !container.classList.contains('collapsed');
  if (shouldCollapse) {
    container.classList.add('collapsed');
    if (icon) icon.setAttribute('name', 'expand-more');
    if (label) label.innerText = '展开功能区';
    localStorage.setItem('office_ribbon_collapsed', 'true');
  } else {
    container.classList.remove('collapsed');
    if (icon) icon.setAttribute('name', 'expand-less');
    if (label) label.innerText = '折叠功能区';
    localStorage.removeItem('office_ribbon_collapsed');
  }

  // 尺寸变化后平滑重新渲染电线与视口
  setTimeout(() => {
    renderWires();
    updateWorldTransform();
  }, 260);
}

// 获取当前全局语速设置
function getGlobalSpeed() {
  const slider = document.getElementById('speedSlider');
  const val = slider ? parseFloat(slider.value) : 1.0;
  return Number.isFinite(val) ? val : 1.0;
}

// 声学语速滑块同步 (桌面共享控件与移动端 Sheet 双向同步)
function onSpeedSliderChange(val) {
  const num = typeof val === 'number' ? val : parseFloat(val);
  const clamped = Math.min(1.8, Math.max(0.6, parseFloat(num.toFixed(1))));
  const v = clamped.toFixed(1) + 'x';
  const speedValEl = document.getElementById('speedVal');
  if (speedValEl) speedValEl.innerText = v;
  document.querySelectorAll('.mobileCurrentSpeedText').forEach(el => {
    el.innerText = v;
  });
  ['speedSlider', 'mobileSpeedSlider'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = clamped.toFixed(1);
  });
}

// 语速步进微调 (+/- 0.1x)
function stepSpeed(delta) {
  const slider = document.getElementById('speedSlider');
  const currentVal = slider ? parseFloat(slider.value) : 1.0;
  onSpeedSliderChange(currentVal + delta);
}

// ==========================================================================
// 音色库与声音克隆中心视图 (Voices Tab)
// ==========================================================================

function renderVoiceList() {
  const container = document.getElementById('voiceListContainer');
  if (!container) return;

  if (state.voices.length === 0) {
    container.innerHTML = `<div style="color: var(--text-light);">暂无音色数据</div>`;
    return;
  }

  container.innerHTML = state.voices.map(v => {
    const isSel = v.id === state.selectedVoiceId;
    return `
      <div class="voice-row-card ${isSel ? 'active' : ''}" onclick="selectVoice('${v.id}')">
        <div style="flex: 1; min-width: 0;">
          <div style="display: flex; align-items: center; gap: 8px;">
            <strong style="font-size: 14px;">${escapeHtml(v.name)}</strong>
            <cgo-badge variant="${v.is_preset ? 'info' : 'brand-vitool'}">${v.is_preset ? '官方预设' : '我的克隆'}</cgo-badge>
            ${isSel ? `<cgo-badge variant="success">当前全局</cgo-badge>` : ''}
          </div>
          <div style="font-size: 12px; color: var(--text-light); margin-top: 4px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">“${escapeHtml(v.prompt_text)}”</div>
        </div>
        <div style="display: flex; gap: 6px; align-items: center;">
          <cgo-button variant="ghost" size="sm" icon="play" onclick="playVoiceAudio(event, '${v.audio_filename}')">试听</cgo-button>
          ${!v.is_preset ? `<cgo-button variant="danger" size="sm" icon="delete" onclick="handleDeleteVoice(event, '${v.id}')">删除</cgo-button>` : ''}
        </div>
      </div>
    `;
  }).join('');
}

async function handleDeleteVoice(event, voiceId) {
  if (event) event.stopPropagation();
  const targetVoice = (state.voices || []).find(v => v.id === voiceId);
  const voiceName = targetVoice ? targetVoice.name : voiceId;
  if (!confirm(`确定要删除声音「${voiceName}」吗？`)) return;
  try {
    const res = await apiFetch(`/api/voices/${encodeURIComponent(voiceId)}`, { method: 'DELETE' });
    if (!res.ok) throw new Error('删除失败');
    showToast(`声音「${voiceName}」已删除`, 'info');
    await loadVoices();
  } catch (err) {
    showToast('删除失败：' + err.message, 'danger');
  }
}

async function handleClearVoiceLibrary() {
  const customVoices = (state.voices || []).filter(v => !v.is_preset);
  if (customVoices.length === 0) {
    showToast('当前音色库中没有自定义克隆声音需要清空', 'info');
    return;
  }
  if (!confirm(`确定要清空所有自定义克隆声音吗（共 ${customVoices.length} 个）？\n注意：此操作将删除克隆录音文件，无法恢复！`)) {
    return;
  }

  const clearBtn = document.getElementById('clearVoicesBtn');
  if (clearBtn) {
    clearBtn.setAttribute('loading', '');
    clearBtn.disabled = true;
  }

  try {
    const res = await apiFetch('/api/voices/clear', { method: 'POST' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);

    showToast(`已成功清空 ${customVoices.length} 个克隆声音`, 'success');
    await loadVoices();
    if (state.voices.length > 0) {
      selectVoice(state.voices[0].id);
    }
  } catch (err) {
    showToast('清空失败：' + err.message, 'danger');
  } finally {
    if (clearBtn) {
      clearBtn.removeAttribute('loading');
      clearBtn.disabled = false;
    }
  }
}

async function handleResetVoiceLibrary() {
  if (!confirm('确定要重置音色库为官方默认示例声音吗？\n所有自定义克隆声音将被移除，并恢复初始示例音色。')) {
    return;
  }

  const resetBtn = document.getElementById('resetVoicesBtn');
  if (resetBtn) {
    resetBtn.setAttribute('loading', '');
    resetBtn.disabled = true;
  }

  try {
    const res = await apiFetch('/api/voices/reset', { method: 'POST' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);

    showToast('已恢复官方默认预设音色库', 'success');
    await loadVoices();
    if (state.voices.length > 0) {
      selectVoice(state.voices[0].id);
    }
  } catch (err) {
    showToast('重置失败：' + err.message, 'danger');
  } finally {
    if (resetBtn) {
      resetBtn.removeAttribute('loading');
      resetBtn.disabled = false;
    }
  }
}

function switchAudioSource(tab) {
  state.activeAudioTab = tab;
  const btnRec = document.getElementById('subtabRecord');
  const btnUpl = document.getElementById('subtabUpload');
  const areaRec = document.getElementById('recordArea');
  const areaUpl = document.getElementById('uploadArea');

  if (tab === 'record') {
    btnRec.classList.add('active');
    btnUpl.classList.remove('active');
    areaRec.classList.remove('hidden');
    areaUpl.classList.add('hidden');
  } else {
    btnRec.classList.remove('active');
    btnUpl.classList.add('active');
    areaRec.classList.add('hidden');
    areaUpl.classList.remove('hidden');
  }
}

function _getBlobExtension(blob) {
  if (!blob) return 'wav';
  if (blob.name && blob.name.includes('.')) {
    const ext = blob.name.split('.').pop().toLowerCase().replace(/[^a-z0-9]/g, '');
    if (ext) return ext;
  }
  const mime = (blob.type || '').toLowerCase();
  if (mime.includes('webm')) return 'webm';
  if (mime.includes('ogg')) return 'ogg';
  if (mime.includes('mp4') || mime.includes('m4a')) return 'm4a';
  if (mime.includes('mpeg') || mime.includes('mp3')) return 'mp3';
  return 'wav';
}

// 桌面与移动端共享的麦克风录制 + 频谱可视化控制器（防重入防泄漏）
function createRecorderController(opts) {
  const ctrl = {
    isRecording: false,
    isStarting: false,
    mediaRecorder: null,
    audioChunks: [],
    recordStream: null,
    timerInterval: null,
    seconds: 0,
    audioContext: null,
    analyser: null,
    animFrameId: null
  };

  function cleanupResources() {
    if (ctrl.animFrameId) {
      cancelAnimationFrame(ctrl.animFrameId);
      ctrl.animFrameId = null;
    }
    if (ctrl.audioContext) {
      ctrl.audioContext.close().catch(() => { });
      ctrl.audioContext = null;
      ctrl.analyser = null;
    }
    if (ctrl.recordStream) {
      ctrl.recordStream.getTracks().forEach(t => t.stop());
      ctrl.recordStream = null;
    }
    if (ctrl.timerInterval) {
      clearInterval(ctrl.timerInterval);
      ctrl.timerInterval = null;
    }
  }

  function startVisualizer(stream) {
    const canvas = document.getElementById(opts.canvasId);
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!canvas || !AudioCtx) return;
    try {
      const ctx = new AudioCtx();
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = opts.fftSize || 128;
      source.connect(analyser);
      ctrl.audioContext = ctx;
      ctrl.analyser = analyser;

      const cctx = canvas.getContext('2d');
      const data = new Uint8Array(analyser.frequencyBinCount);
      const bgColor = opts.bgColor || '#000000';
      const draw = () => {
        if (!ctrl.isRecording || !ctrl.analyser) return;
        ctrl.animFrameId = requestAnimationFrame(draw);
        analyser.getByteFrequencyData(data);
        cctx.fillStyle = bgColor;
        cctx.fillRect(0, 0, canvas.width, canvas.height);
        const barW = Math.max(2, canvas.width / data.length);
        for (let i = 0; i < data.length; i++) {
          const h = (data[i] / 255) * canvas.height;
          cctx.fillStyle = '#38bdf8';
          cctx.fillRect(i * barW, canvas.height - h, Math.max(1, barW - 2), h);
        }
      };
      draw();
    } catch (e) {
      console.warn('Visualizer init error:', e);
    }
  }

  ctrl.toggle = async () => {
    if (ctrl.isStarting) return;
    if (!ctrl.isRecording) {
      if (opts.canStart && !opts.canStart()) return;
      ctrl.isStarting = true;
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        ctrl.recordStream = stream;
        ctrl.mediaRecorder = new MediaRecorder(stream);
        ctrl.audioChunks = [];
        ctrl.mediaRecorder.ondataavailable = (e) => {
          if (e.data && e.data.size > 0) ctrl.audioChunks.push(e.data);
        };
        ctrl.mediaRecorder.onstop = () => {
          const mime = ctrl.mediaRecorder?.mimeType || 'audio/webm';
          const blob = new Blob(ctrl.audioChunks, { type: mime });
          cleanupResources();
          if (blob.size > 0) {
            opts.onCaptured(blob);
          } else {
            if (opts.onEmpty) opts.onEmpty();
            showToast('未录制到有效音频数据，请重试', 'warning');
          }
        };
        ctrl.mediaRecorder.start();
        ctrl.isRecording = true;
        ctrl.seconds = 0;
        const timerEl = document.getElementById(opts.timerId);
        if (timerEl) timerEl.innerText = formatTime(0);
        ctrl.timerInterval = setInterval(() => {
          ctrl.seconds++;
          if (timerEl) timerEl.innerText = formatTime(ctrl.seconds);
        }, 1000);
        startVisualizer(stream);
        if (opts.onStart) opts.onStart();
      } catch (e) {
        cleanupResources();
        if (opts.onError) opts.onError(e);
      } finally {
        ctrl.isStarting = false;
      }
    } else {
      ctrl.isRecording = false;
      if (ctrl.timerInterval) {
        clearInterval(ctrl.timerInterval);
        ctrl.timerInterval = null;
      }
      if (ctrl.mediaRecorder && ctrl.mediaRecorder.state !== 'inactive') {
        ctrl.mediaRecorder.stop();
      } else {
        cleanupResources();
      }
      if (opts.onStop) opts.onStop();
    }
  };

  return ctrl;
}

function _setPreviewAudioBlob(blob) {
  if (state.previewObjectUrl) {
    URL.revokeObjectURL(state.previewObjectUrl);
    state.previewObjectUrl = null;
  }
  state.recordedBlob = blob;
  const player = document.getElementById('audioPreviewPlayer');
  const prevWrap = document.getElementById('readyAudioPreview');
  if (blob && player && prevWrap) {
    const url = URL.createObjectURL(blob);
    state.previewObjectUrl = url;
    player.src = url;
    prevWrap.classList.remove('hidden');
  }
}

const desktopRecorder = createRecorderController({
  canvasId: 'recordVisualizer',
  timerId: 'recordTimer',
  fftSize: 128,
  bgColor: '#000000',
  onStart: () => {
    const btn = document.getElementById('recordBtn');
    if (btn) btn.innerText = '停止录音';
  },
  onStop: () => {
    const btn = document.getElementById('recordBtn');
    if (btn) btn.innerText = '重新录制';
  },
  onCaptured: (blob) => _setPreviewAudioBlob(blob),
  onError: (e) => showToast('无法访问麦克风：' + e.message, 'danger')
});

function toggleRecording() {
  return desktopRecorder.toggle();
}

function handleFileSelected(event) {
  const file = event.target.files[0];
  if (!file) return;
  _setPreviewAudioBlob(file);
}

async function autoTranscribeAudio() {
  if (!state.recordedBlob) {
    showToast('请先完成录音或上传音频文件！', 'warning');
    return;
  }
  const promptEl = document.getElementById('promptText');
  promptEl.placeholder = '正在深度声学识别台词...';

  try {
    const formData = new FormData();
    const ext = _getBlobExtension(state.recordedBlob);
    formData.append('audio_file', state.recordedBlob, `speech.${ext}`);
    const res = await apiFetch('/api/transcribe', { method: 'POST', body: formData });
    const data = await res.json();
    if (data.status === 'success' && data.text) {
      promptEl.value = data.text;
    } else {
      promptEl.placeholder = data.error ? `识别失败: ${data.error}` : '未识别出文字，请手动输入台词';
    }
  } catch (err) {
    showToast('识别失败：' + err.message, 'danger');
  }
}

async function handleCloneSubmit(event) {
  if (event && event.preventDefault) event.preventDefault();
  if (state.isSubmittingVoice) return;

  const nameInput = document.getElementById('newVoiceName');
  const promptInput = document.getElementById('promptText');
  const name = nameInput ? nameInput.value.trim() : '';
  const promptText = promptInput ? promptInput.value.trim() : '';

  if (!name) {
    showToast('请输入音色名称！', 'warning');
    nameInput?.focus();
    return;
  }

  if (!state.recordedBlob) {
    showToast('请录制或上传参考音频！', 'warning');
    return;
  }

  if (!promptText) {
    showToast('请输入或自动识别参考音频台词！', 'warning');
    promptInput?.focus();
    return;
  }

  state.isSubmittingVoice = true;
  const submitBtn = document.getElementById('saveVoiceBtn');
  if (submitBtn) {
    submitBtn.setAttribute('loading', '');
    submitBtn.disabled = true;
  }

  const formData = new FormData();
  formData.append('name', name);
  formData.append('prompt_text', promptText);
  const ext = _getBlobExtension(state.recordedBlob);
  formData.append('audio_file', state.recordedBlob, `sample.${ext}`);

  try {
    const res = await apiFetch('/api/voices', { method: 'POST', body: formData });
    if (!res.ok) {
      let detail = '克隆创建失败';
      try {
        const errJson = await res.json();
        if (errJson && errJson.detail) detail = errJson.detail;
      } catch (_) { }
      throw new Error(detail);
    }
    const newVoice = await res.json();
    showToast(`声音「${newVoice.name}」克隆成功！已设为当前全局音色。`, "success");

    // 重置输入表单与音频预览
    if (nameInput) nameInput.value = '';
    if (promptInput) promptInput.value = '';
    state.recordedBlob = null;
    if (state.previewObjectUrl) {
      URL.revokeObjectURL(state.previewObjectUrl);
      state.previewObjectUrl = null;
    }
    const fileInput = document.getElementById('audioFileInput');
    if (fileInput) fileInput.value = '';
    const prevWrap = document.getElementById('readyAudioPreview');
    if (prevWrap) prevWrap.classList.add('hidden');
    const audioPlayer = document.getElementById('audioPreviewPlayer');
    if (audioPlayer) {
      audioPlayer.pause();
      audioPlayer.src = '';
    }

    await loadVoices();
    selectVoice(newVoice.id);
  } catch (e) {
    showToast('克隆失败：' + e.message, 'danger');
  } finally {
    state.isSubmittingVoice = false;
    if (submitBtn) {
      submitBtn.removeAttribute('loading');
      submitBtn.disabled = false;
    }
  }
}

// ==========================================================================
// 经典长文本朗读视图 (Reader Tab)
// ==========================================================================

function loadSampleText(type) {
  const input = document.getElementById('ttsTextInput');
  const mobInput = document.getElementById('mobileReaderInput');
  if (SAMPLES[type]) {
    if (input) input.value = SAMPLES[type];
    if (mobInput) mobInput.value = SAMPLES[type];
    updateTextStats();
  }
}

function updateTextStats() {
  const input = document.getElementById('ttsTextInput');
  const text = input ? input.value : '';
  const mobInput = document.getElementById('mobileReaderInput');
  if (mobInput && document.activeElement !== mobInput && mobInput.value !== text) {
    mobInput.value = text;
  }
  const charCount = document.getElementById('charCount');
  const estDuration = document.getElementById('estDuration');
  const estSegments = document.getElementById('estSegments');

  const charBadge = document.getElementById('ribbonCharCountBadge');
  const segBadge = document.getElementById('ribbonSegmentCountBadge');
  const durBadge = document.getElementById('ribbonEstDurationBadge');

  const chars = text.length;
  const duration = Math.round(chars / 4.2);
  const segments = (text.match(/[。！？；\n!?;]+/g) || []).length || (text ? 1 : 0);

  if (charCount) charCount.innerText = chars;
  if (estDuration) estDuration.innerText = duration;
  if (estSegments) estSegments.innerText = segments;

  const mobChars = document.getElementById('mobileCharCount');
  const mobDur = document.getElementById('mobileEstDuration');
  const mobSeg = document.getElementById('mobileEstSegments');
  if (mobChars) mobChars.innerText = chars;
  if (mobDur) mobDur.innerText = duration;
  if (mobSeg) mobSeg.innerText = segments;

  if (charBadge) charBadge.innerText = `${chars} 字`;
  if (segBadge) segBadge.innerText = `${segments} 句`;
  if (durBadge) durBadge.innerText = `${duration} 秒`;
}

function clearText() {
  const input = document.getElementById('ttsTextInput');
  if (input) input.value = '';
  const mobInput = document.getElementById('mobileReaderInput');
  if (mobInput) mobInput.value = '';
  const list = document.getElementById('segmentCardsList');
  if (list) list.innerHTML = '';
  const mobList = document.getElementById('mobileReaderSegments');
  if (mobList) mobList.innerHTML = '';
  updateTextStats();
}

function _setReaderSynthBusy(busy) {
  const btn1 = document.getElementById('generateBtn');
  const btn2 = document.getElementById('readerRibbonSynthBtn');
  const btn3 = document.getElementById('mobileReaderSynthBtn');
  if (btn1) btn1.disabled = busy;
  if (btn2) btn2.disabled = busy;
  if (btn3) btn3.disabled = busy;
}

async function startSynthesis() {
  const input = document.getElementById('ttsTextInput');
  const text = input ? input.value.trim() : '';
  if (!text) {
    showToast('请输入待朗读的内容！', 'warning');
    return;
  }
  if (!state.selectedVoiceId) {
    showToast('请先选择或克隆一个音色！', 'warning');
    return;
  }

  _setReaderSynthBusy(true);
  try {
    const res = await apiFetch('/api/synthesize', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text: text,
        voice_id: state.selectedVoiceId,
        speed: getGlobalSpeed()
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || `HTTP ${res.status}`);
    }
    pollClassicTask(data.task_id);
  } catch (e) {
    _setReaderSynthBusy(false);
    showToast('启动失败：' + e.message, 'danger');
  }
}

function pollClassicTask(taskId) {
  if (state.classicPollTimer) {
    clearInterval(state.classicPollTimer);
    state.classicPollTimer = null;
  }

  state.classicPollTimer = pollTaskStatus(taskId, {
    intervalMs: 400,
    onTick: (task) => {
      const list = document.getElementById('segmentCardsList');
      if (list) {
        list.innerHTML = (task.segments || []).map(seg => `
          <div style="background: var(--card-bg); border: 1px solid var(--office-border); padding: 8px 12px; margin-bottom: 6px; border-radius: 4px; display: flex; justify-content: space-between;">
            <span>${escapeHtml(seg.text)}</span>
            <span>${seg.status === 'done' ? '完成' : (seg.status === 'error' ? '失败' : '处理中')}</span>
          </div>
        `).join('');
      }
      if (typeof syncMobileReaderSegments === 'function') {
        syncMobileReaderSegments(task.segments || []);
      }
    },
    onCompleted: (task) => {
      state.classicPollTimer = null;
      _setReaderSynthBusy(false);
      if (task.audio_url && task.audio_url !== 'null' && task.audio_url !== 'undefined') {
        loadMasterAudio(task.audio_url, '长文本朗读母带');
      }
    },
    onError: (task) => {
      state.classicPollTimer = null;
      _setReaderSynthBusy(false);
      showToast('朗读合成失败：' + (task.error || '未知异常'), 'danger');
    },
    onAbort: (reason) => {
      state.classicPollTimer = null;
      _setReaderSynthBusy(false);
      console.warn(`[CGo Voice] 任务 ${taskId} 停止轮询: ${reason}`);
    }
  });
}

// ==========================================================================
// 底部常驻 Master 音频播放器
// ==========================================================================

function loadMasterAudio(audioUrl, title, downloadExt = 'wav') {
  if (!audioUrl || audioUrl === 'null' || audioUrl === 'undefined' || typeof audioUrl !== 'string' || !audioUrl.trim()) {
    console.warn('loadMasterAudio: 忽略无效音频地址', audioUrl);
    return;
  }

  const bar = document.getElementById('masterPlayerBar');
  const audio = document.getElementById('masterAudioElement');
  const titleEl = document.getElementById('masterTrackTitle');
  const dlLink = document.getElementById('downloadAudioLink');

  const resolvedUrl = apiMediaUrl(audioUrl);
  if (state.masterBlobUrl && state.masterBlobUrl !== resolvedUrl) {
    URL.revokeObjectURL(state.masterBlobUrl);
    state.masterBlobUrl = null;
  }
  if (resolvedUrl.startsWith('blob:')) {
    state.masterBlobUrl = resolvedUrl;
  }

  if (bar) bar.classList.remove('hidden');
  if (audio) {
    audio.src = resolvedUrl;
    audio.play().then(() => {
      state.isMasterPlaying = true;
      updateMasterPlayIcon();
    }).catch(e => {
      state.isMasterPlaying = false;
      updateMasterPlayIcon();
      console.log('Autoplay prevented:', e);
    });
  }
  if (titleEl) titleEl.innerText = title || '音频母带';
  if (dlLink) {
    dlLink.href = resolvedUrl;
    const safeExt = String(downloadExt || 'wav').replace(/[^a-z0-9]/gi, '') || 'wav';
    dlLink.download = `${title || 'master'}.${safeExt}`;
  }
}

function closeMasterPlayer() {
  const bar = document.getElementById('masterPlayerBar');
  const audio = document.getElementById('masterAudioElement');
  if (audio) {
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
  }
  if (state.masterBlobUrl) {
    URL.revokeObjectURL(state.masterBlobUrl);
    state.masterBlobUrl = null;
  }
  state.isMasterPlaying = false;
  updateMasterPlayIcon();
  if (bar) bar.classList.add('hidden');
}
window.closeMasterPlayer = closeMasterPlayer;

function initMasterAudioEvents() {
  const audio = document.getElementById('masterAudioElement');
  const curTime = document.getElementById('masterCurTime');
  const totalTime = document.getElementById('masterTotalTime');
  const seekFill = document.getElementById('masterSeekFill');

  if (!audio) return;

  audio.ontimeupdate = () => {
    if (audio.duration) {
      const pct = (audio.currentTime / audio.duration) * 100;
      if (seekFill) seekFill.style.width = `${pct}%`;
      if (curTime) curTime.innerText = formatTime(audio.currentTime);
      if (totalTime) totalTime.innerText = formatTime(audio.duration);
    }
  };

  audio.onended = () => {
    state.isMasterPlaying = false;
    updateMasterPlayIcon();
  };
}

function toggleMasterPlay() {
  const audio = document.getElementById('masterAudioElement');
  if (!audio || !audio.getAttribute('src')) {
    showToast('暂无可播放的母带音频', 'warning');
    return;
  }
  if (audio.paused) {
    audio.play().then(() => {
      state.isMasterPlaying = true;
      updateMasterPlayIcon();
    }).catch(e => {
      state.isMasterPlaying = false;
      updateMasterPlayIcon();
      console.warn('Audio play error:', e);
    });
  } else {
    audio.pause();
    state.isMasterPlaying = false;
    updateMasterPlayIcon();
  }
}

function updateMasterPlayIcon() {
  const icon = document.getElementById('masterPlayIcon');
  if (icon) {
    icon.innerHTML = state.isMasterPlaying
      ? '<cgo-icon name="pause" size="14"></cgo-icon>'
      : '<cgo-icon name="play" size="14"></cgo-icon>';
  }
}

function seekRelative(delta) {
  const audio = document.getElementById('masterAudioElement');
  if (audio.duration) {
    audio.currentTime = Math.max(0, Math.min(audio.duration, audio.currentTime + delta));
  }
}

function seekMasterAudio(event) {
  const track = document.getElementById('masterSeekBar');
  const rect = track.getBoundingClientRect();
  const clickX = event.clientX - rect.left;
  const pct = clickX / rect.width;
  const audio = document.getElementById('masterAudioElement');
  if (audio.duration) {
    audio.currentTime = audio.duration * pct;
  }
}

function cyclePlaybackRate() {
  state.currentRateIdx = (state.currentRateIdx + 1) % state.playbackRates.length;
  const rate = state.playbackRates[state.currentRateIdx];
  const audio = document.getElementById('masterAudioElement');
  audio.playbackRate = rate;
  document.getElementById('playbackRateBtn').innerText = `${rate}x`;
}

function formatTime(sec) {
  if (isNaN(sec)) return '00:00';
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function escapeHtml(text) {
  if (!text) return '';
  return text.replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

