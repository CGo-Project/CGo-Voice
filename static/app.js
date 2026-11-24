/**
 * CGo Voice (CGo 播音工厂) - 基于 CGoUI、微软 Office Ribbon 与 苹果无边记 (Apple Freeform) 架构的前端核心逻辑
 */

// =====================================================================
// 全局公共工具：本地算力端点解析、Toast 提示与剪贴板
// =====================================================================
const DEFAULT_LOCAL_API_BASE = 'http://127.0.0.1:7860';
const API_BASE_STORAGE_KEY = 'cgo_voice_api_base';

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

function apiUrl(path) {
  if (!path || typeof path !== 'string') return path;
  if (/^https?:\/\//i.test(path) || path.startsWith('blob:') || path.startsWith('data:')) {
    return path;
  }
  const normalized = path.startsWith('/') ? path : `/${path}`;
  return API_BASE ? `${API_BASE}${normalized}` : normalized;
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
  isRecording: false,
  mediaRecorder: null,
  audioChunks: [],
  recordedBlob: null,
  recordTimerInterval: null,
  recordSeconds: 0,
  recordStream: null,
  previewObjectUrl: null,
  isSubmittingVoice: false,
  classicPollTimer: null,
  audioContext: null,
  analyser: null,
  animFrameId: null,

  // 经典朗读状态
  playbackRates: [1.0, 1.25, 1.5, 2.0, 0.75],
  currentRateIdx: 0,
  isMasterPlaying: false
};

// 样例文本库
const SAMPLES = {
  prose: `走在深秋的林间小道上，脚下是松软的落叶，踩上去发出沙沙的声响。阳光透过稀疏的枝丫洒下来，斑驳地铺在地面上。`,
  tech: `大语言模型与语音合成技术的深度融合，正在重构人机自然交互的边界。通过几秒钟的极简音频采样，深度声学模型便能解耦声色特征与语言韵律。`,
  story: `风雪呼啸的寒夜，客栈的木门被狂风吹得吱呀作响。少年抖落斗篷上的积雪，在炭火旁缓缓坐下。`
};

// 拓扑搭线网络核心状态 (集成苹果无边记自由漫游系统)
let graphState = {
  nodes: [], // [{ id, label, text, voiceId, speed, x, y, relayMode }]
  voicelines: {}, // { voiceline_1: [{from, to}, ...], voiceline_2: [...] } 与支路强绑定的拓扑连线
  edges: [], // [{ from: nodeId, to: nodeId }] 扁平去重连线池 (驱动底层渲染与向下兼容)
  activeTaskId: null,
  branches: [], // [{ id, title, path_labels, path_node_ids, full_text, audio_url, status, color }]
  isSynthesizing: false,
  pollTimer: null,

  // 支路专属路径定制与分流绑定表 (解决公共节点开门方向冲突与独立解绑)
  branchOverrides: {}, // { [branchId]: { [fromNodeId]: targetNodeId || '__none__' } }

  // 公共短语智能中继透传模式 (默认开启，防止笛卡尔积组合爆炸)
  passThroughMode: true,
  spotlightBranchId: null, // 当前探照灯聚焦的支路 ID
  filterKeyword: '',       // 支路筛选搜索词

  // 苹果无边记视口系统：平移 (Pan) 与 缩放 (Zoom)
  panX: 40,
  panY: 30,
  zoom: 1.0,
  isPanningCanvas: false,
  panStartClientX: 0,
  panStartClientY: 0,
  panOriginX: 0,
  panOriginY: 0,

  // 节点拖拽状态
  draggingNodeId: null,
  dragStartX: 0,
  dragStartY: 0,
  nodeStartX: 0,
  nodeStartY: 0,

  // 拉电线状态
  connectingFromNodeId: null
};

// 彩虹轨道色彩系统 (支持 30+ 车站高辨识度区分)
function getBranchColor(index, total) {
  const curatedColors = [
    '#10b981', // 翡翠绿
    '#06b6d4', // 霓虹青
    '#3b82f6', // 极光蓝
    '#8b5cf6', // 幻影紫
    '#ec4899', // 霓虹粉
    '#f59e0b', // 琥珀金
    '#f97316', // 活力橙
    '#14b8a6', // 松石绿
    '#6366f1', // 靛青蓝
    '#a855f7', // 亮紫色
    '#ef4444', // 绯红
    '#84cc16', // 柠檬绿
    '#0ea5e9', // 天空蓝
    '#d946ef', // 荧光洋红
    '#eab308'  // 明黄色
  ];
  if (total <= curatedColors.length && index < curatedColors.length) {
    return curatedColors[index];
  }
  // 当有 30 条甚至更多支路时，采用 360° 色相环等分生成
  const hue = Math.round((index * (360 / Math.max(total, 1))) % 360);
  return `hsl(${hue}, 86%, 56%)`;
}

// 页面初始化
document.addEventListener('DOMContentLoaded', () => {
  if (!isLocalOriginHost()) {
    const guideBtn = document.getElementById('openOnlineGuideBtn');
    if (guideBtn) guideBtn.classList.remove('hidden');
  }
  initThemeColorSync();
  initDialogClosedByFallback();
  initMobileCompanion();
  initSystemStatus();
  loadVoices();
  initMasterAudioEvents();
  initFreeformCanvasEvents();
  initRibbonInteractions();

  // 默认直接载入地铁报站模板，下方区域直接呈现搭好的电线
  loadSubwayTemplate();

  // 初始自适应一次视口
  setTimeout(() => {
    zoomToFit();
    updateRibbonMetrics();
  }, 120);
});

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
    if (!isMobileViewport() && !isLocalOriginHost() && !localStorage.getItem('cgo_voice_hide_online_guide') && !sessionStorage.getItem('online_guide_auto_opened')) {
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
    const res = await fetch(apiUrl('/api/models/status'));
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

  container.innerHTML = models.map(m => {
    const formattedPath = formatModelPath(m.path);
    return `
      <div class="model-spec-card ${m.ready ? 'is-ready' : 'is-missing'}">
        <div class="model-spec-main">
          <div class="model-spec-icon-badge ${m.ready ? 'ready' : 'missing'}">
            <cgo-icon name="${m.ready ? 'check-circle' : 'time'}" size="18"></cgo-icon>
          </div>
          <div class="model-spec-content">
            <div class="model-spec-header-line">
              <span class="model-spec-name" title="${escapeHtml(m.name)}">${escapeHtml(m.name)}</span>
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
    const res = await fetch(apiUrl('/api/models/download'), {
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
      const res = await fetch(apiUrl('/api/models/progress'));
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
    const res = await fetch(apiUrl('/api/voices'));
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
  const url = apiUrl(`/voices/${filename}`);
  if (previewAudio.src.endsWith(url) && !previewAudio.paused) {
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
  const tabs = ['wiring', 'phrases', 'voices', 'reader'];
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

  canvasWrap.classList.add('hidden');
  phrasesPanel.classList.add('hidden');
  voicesPanel.classList.add('hidden');
  readerPanel.classList.add('hidden');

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
  const slider = document.getElementById('speedSlider') || document.getElementById('phrasesSpeedSlider');
  const val = slider ? parseFloat(slider.value) : 1.0;
  return Number.isFinite(val) ? val : 1.0;
}

// 声学语速滑块同步 (所有 Tab 保持多向同步)
function onSpeedSliderChange(val) {
  const num = typeof val === 'number' ? val : parseFloat(val);
  const clamped = Math.min(1.8, Math.max(0.6, parseFloat(num.toFixed(1))));
  const v = clamped.toFixed(1) + 'x';
  ['speedVal', 'phrasesSpeedVal', 'voicesSpeedVal', 'readerSpeedVal'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.innerText = v;
  });
  document.querySelectorAll('.mobileCurrentSpeedText').forEach(el => {
    el.innerText = v;
  });
  ['speedSlider', 'phrasesSpeedSlider', 'voicesSpeedSlider', 'readerSpeedSlider', 'mobileSpeedSlider'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = clamped.toFixed(1);
  });
}

// 语速步进微调 (+/- 0.1x)
function stepSpeed(delta) {
  const slider = document.getElementById('speedSlider') || document.getElementById('phrasesSpeedSlider');
  const currentVal = slider ? parseFloat(slider.value) : 1.0;
  const newVal = currentVal + delta;
  onSpeedSliderChange(newVal);
}

// ==========================================================================
// 苹果无边记 (Apple Freeform) 视口漫游与缩放系统
// ==========================================================================

// 更新世界空间变换矩阵
function updateWorldTransform() {
  const world = document.getElementById('freeformWorld');
  const zoomValue = document.getElementById('zoom-value');
  const zoomSlider = document.getElementById('zoom-slider');

  if (world) {
    world.style.transform = `translate(${graphState.panX}px, ${graphState.panY}px) scale(${graphState.zoom})`;
  }
  const pct = `${Math.round(graphState.zoom * 100)}%`;
  if (zoomValue) zoomValue.innerText = pct;
  if (zoomSlider && document.activeElement !== zoomSlider) {
    zoomSlider.value = graphState.zoom.toFixed(2);
  }
}

// 响应状态栏滑块缩放
function handleZoomSlider(newVal) {
  const targetZoom = parseFloat(newVal);
  if (isNaN(targetZoom) || targetZoom <= 0) return;
  const viewport = document.getElementById('canvasViewport');
  if (!viewport) return;
  const rect = viewport.getBoundingClientRect();
  const cx = rect.width / 2;
  const cy = rect.height / 2;

  const oldZoom = graphState.zoom;
  graphState.panX = cx - (cx - graphState.panX) * (targetZoom / oldZoom);
  graphState.panY = cy - (cy - graphState.panY) * (targetZoom / oldZoom);
  graphState.zoom = targetZoom;

  updateWorldTransform();
}

// 自由缩放画布
function zoomCanvas(factor, centerClientX = null, centerClientY = null) {
  const viewport = document.getElementById('canvasViewport');
  if (!viewport) return;
  const rect = viewport.getBoundingClientRect();

  const cx = centerClientX !== null ? centerClientX - rect.left : rect.width / 2;
  const cy = centerClientY !== null ? centerClientY - rect.top : rect.height / 2;

  const oldZoom = graphState.zoom;
  const newZoom = Math.min(2.4, Math.max(0.2, oldZoom * factor));

  // 保持鼠标指针对应的世界空间位置不变
  graphState.panX = cx - (cx - graphState.panX) * (newZoom / oldZoom);
  graphState.panY = cy - (cy - graphState.panY) * (newZoom / oldZoom);
  graphState.zoom = newZoom;

  updateWorldTransform();
}

// 重置缩放为 100%
function resetZoom() {
  const viewport = document.getElementById('canvasViewport');
  if (!viewport) return;
  const rect = viewport.getBoundingClientRect();
  const cx = rect.width / 2;
  const cy = rect.height / 2;

  const oldZoom = graphState.zoom;
  const newZoom = 1.0;
  graphState.panX = cx - (cx - graphState.panX) * (newZoom / oldZoom);
  graphState.panY = cy - (cy - graphState.panY) * (newZoom / oldZoom);
  graphState.zoom = newZoom;

  updateWorldTransform();
}

// 自适应全部节点 (Fit All / 全局概览)
function zoomToFit() {
  if (graphState.nodes.length === 0) {
    resetZoom();
    return;
  }

  const viewport = document.getElementById('canvasViewport');
  if (!viewport) return;
  const rect = viewport.getBoundingClientRect();

  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  graphState.nodes.forEach(n => {
    minX = Math.min(minX, n.x);
    minY = Math.min(minY, n.y);
    maxX = Math.max(maxX, n.x + 230);
    maxY = Math.max(maxY, n.y + 115);
  });

  const nodeW = maxX - minX;
  const nodeH = maxY - minY;
  const pad = 80;

  const targetW = rect.width - pad * 2;
  const targetH = rect.height - pad * 2 - 40; // 留出抽屉余量

  const scaleX = targetW / nodeW;
  const scaleY = targetH / nodeH;
  const fitZoom = Math.min(1.1, Math.max(0.25, Math.min(scaleX, scaleY)));

  graphState.zoom = fitZoom;
  graphState.panX = (rect.width - nodeW * fitZoom) / 2 - minX * fitZoom;
  graphState.panY = (rect.height - 40 - nodeH * fitZoom) / 2 - minY * fitZoom;

  updateWorldTransform();
}

// 绑定苹果无边记视口事件 (滚轮缩放、触控板平移、鼠标抓手漫游)
function initFreeformCanvasEvents() {
  const viewport = document.getElementById('canvasViewport');
  if (!viewport) return;

  // 1. 鼠标滚轮与触控板手势
  viewport.addEventListener('wheel', (e) => {
    e.preventDefault();
    if (e.ctrlKey || e.metaKey) {
      // 触控板捏合或按住 Ctrl/Cmd 滚轮缩放
      const factor = e.deltaY < 0 ? 1.08 : 0.92;
      zoomCanvas(factor, e.clientX, e.clientY);
    } else {
      // 触控板双指滑动或普通滚轮平移
      graphState.panX -= e.deltaX;
      graphState.panY -= e.deltaY;
      updateWorldTransform();
    }
  }, { passive: false });

  // 2. 视口背景抓手拖拽漫游 (Panning) 与空白处点击退出高亮
  viewport.addEventListener('pointerdown', (e) => {
    // 中键 (button === 1) 或 空格键按住时：直接开启漫游
    const isMiddleClick = e.button === 1;
    const isSpacePan = graphState.isSpacePressed;

    if (!isMiddleClick && !isSpacePan) {
      if (e.button !== 0) return;
      // 只有点击在背景网格或视口空白处时才触发画布平移漫游
      if (e.target.closest('.cgo-node-card') || e.target.closest('.freeform-zoom-toolbar') || e.target.closest('.bottom-branch-console') || e.target.closest('.branch-focus-bar') || e.target.closest('.wire-item')) {
        return;
      }
    } else {
      e.preventDefault();
    }

    // 点击了主工作区空白区域：立即退出支路高亮
    if (graphState.spotlightBranchId) {
      clearBranchHighlight();
    }

    graphState.isPanningCanvas = true;
    graphState.panStartClientX = e.clientX;
    graphState.panStartClientY = e.clientY;
    graphState.panOriginX = graphState.panX;
    graphState.panOriginY = graphState.panY;
    viewport.classList.add('panning');
  });

  // 双击空白背景：自适应居中全景展示
  viewport.addEventListener('dblclick', (e) => {
    if (e.target.closest('.cgo-node-card') || e.target.closest('.freeform-zoom-toolbar') || e.target.closest('.bottom-branch-console')) {
      return;
    }
    zoomToFit();
  });

  // 空格键抓手漫游支持
  window.addEventListener('keydown', (e) => {
    if (e.code === 'Space' && !['TEXTAREA', 'INPUT', 'SELECT'].includes(document.activeElement?.tagName)) {
      if (!graphState.isSpacePressed) {
        graphState.isSpacePressed = true;
        viewport.classList.add('space-grabbing');
      }
    }
    // 快捷键放大缩小
    if ((e.metaKey || e.ctrlKey) && (e.key === '=' || e.key === '+')) {
      e.preventDefault();
      zoomCanvas(1.15);
    } else if ((e.metaKey || e.ctrlKey) && e.key === '-') {
      e.preventDefault();
      zoomCanvas(0.85);
    } else if ((e.metaKey || e.ctrlKey) && e.key === '0') {
      e.preventDefault();
      resetZoom();
    }
  });

  window.addEventListener('keyup', (e) => {
    if (e.code === 'Space') {
      graphState.isSpacePressed = false;
      viewport.classList.remove('space-grabbing');
    }
  });

  // 全局指针移动与抬起
  window.addEventListener('pointermove', onGlobalFreeformPointerMove);
  window.addEventListener('pointerup', onGlobalFreeformPointerUp);
  window.addEventListener('pointercancel', onGlobalFreeformPointerUp);
}

function onGlobalFreeformPointerMove(e) {
  const viewport = document.getElementById('canvasViewport');

  // 1. 处理画布平移漫游
  if (graphState.isPanningCanvas) {
    const dx = e.clientX - graphState.panStartClientX;
    const dy = e.clientY - graphState.panStartClientY;
    graphState.panX = graphState.panOriginX + dx;
    graphState.panY = graphState.panOriginY + dy;
    updateWorldTransform();
    return;
  }

  // 2. 处理卡片节点拖拽 (转换为世界空间坐标)
  if (graphState.draggingNodeId) {
    const node = graphState.nodes.find(n => n.id === graphState.draggingNodeId);
    if (node) {
      const dx = (e.clientX - graphState.dragStartX) / graphState.zoom;
      const dy = (e.clientY - graphState.dragStartY) / graphState.zoom;
      node.x = graphState.nodeStartX + dx;
      node.y = graphState.nodeStartY + dy;

      const el = document.getElementById(`canvas-node-${node.id}`);
      if (el) {
        el.style.left = `${node.x}px`;
        el.style.top = `${node.y}px`;
      }
      renderWires();
    }
  }

  // 3. 处理拉电线 (转换为世界空间坐标)
  if (graphState.connectingFromNodeId) {
    updateDraftWireInWorld(e.clientX, e.clientY);
  }
}

function onGlobalFreeformPointerUp(e) {
  const viewport = document.getElementById('canvasViewport');

  if (graphState.isPanningCanvas) {
    graphState.isPanningCanvas = false;
    if (viewport) viewport.classList.remove('panning');
  }

  if (graphState.draggingNodeId) {
    const el = document.getElementById(`canvas-node-${graphState.draggingNodeId}`);
    if (el) el.classList.remove('dragging');
    graphState.draggingNodeId = null;
  }

  if (graphState.connectingFromNodeId) {
    const fromId = graphState.connectingFromNodeId;
    const fromPort = document.getElementById(`port-out-${fromId}`);
    if (fromPort) fromPort.classList.remove('connecting');

    const draft = document.getElementById('tempDraftWire');
    if (draft) {
      draft.classList.add('hidden');
      draft.setAttribute('d', '');
    }

    const targetElement = document.elementFromPoint(e.clientX, e.clientY);
    const targetPort = targetElement ? targetElement.closest('.input-port') : null;

    if (targetPort) {
      const toId = targetPort.getAttribute('data-node-id');
      if (toId && toId !== fromId) {
        const exists = graphState.edges.some(edge => edge.from === fromId && edge.to === toId);
        if (!exists) {
          graphState.edges.push({ from: fromId, to: toId });
          graphState.voicelines = null;
        }

        // 若当前处于某支路高亮状态，且从当前支路途径节点拉出新电线：直接绑定给当前支路
        if (graphState.spotlightBranchId) {
          const bId = graphState.spotlightBranchId;
          const currentBranch = graphState.branches.find(b => b.id === bId);
          if (currentBranch && currentBranch.path_node_ids && currentBranch.path_node_ids.includes(fromId)) {
            graphState.branchOverrides[bId] = graphState.branchOverrides[bId] || {};
            graphState.branchOverrides[bId][fromId] = toId;
          }
        }

        renderCanvasNodes();
        resolveGraphBranches();
        renderWires();
        updateRibbonMetrics();
      }
    }

    document.querySelectorAll('.input-port').forEach(p => p.classList.remove('hover-snap'));
    graphState.connectingFromNodeId = null;
  }
}

// 世界空间实时更新拉出的临时电线
function updateDraftWireInWorld(clientX, clientY) {
  const fromNode = graphState.nodes.find(n => n.id === graphState.connectingFromNodeId);
  if (!fromNode) return;

  const viewport = document.getElementById('canvasViewport');
  if (!viewport) return;
  const rect = viewport.getBoundingClientRect();

  // 转换为世界空间坐标
  const x1 = fromNode.x + 230 + 7;
  const y1 = fromNode.y + 46;
  const worldTargetX = (clientX - rect.left - graphState.panX) / graphState.zoom;
  const worldTargetY = (clientY - rect.top - graphState.panY) / graphState.zoom;

  const dx = Math.max(40, Math.abs(worldTargetX - x1) * 0.5);
  const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${worldTargetX - dx} ${worldTargetY}, ${worldTargetX} ${worldTargetY}`;

  const draft = document.getElementById('tempDraftWire');
  if (draft) draft.setAttribute('d', d);

  // 磁吸判断
  document.querySelectorAll('.input-port').forEach(port => {
    const pRect = port.getBoundingClientRect();
    const dist = Math.hypot(clientX - (pRect.left + 7), clientY - (pRect.top + 7));
    if (dist < 26) port.classList.add('hover-snap');
    else port.classList.remove('hover-snap');
  });
}

// ==========================================================================
// 核心：搭电线网络 (Wiring Flow) 节点与连线操作
// ==========================================================================

// ==========================================================================
// 支路 (Voiceline) 强绑定连线模型核心辅助
// ==========================================================================

// 将边的列表还原为顺序节点序列 (如 [{from:'A', to:'C1'}, {from:'C1', to:'M'}] -> ['A', 'C1', 'M'])
function convertVoicelineEdgesToPath(edgesList) {
  if (!Array.isArray(edgesList) || edgesList.length === 0) return [];
  const nextMap = new Map();
  const inDegree = new Map();
  edgesList.forEach(e => {
    if (!e || !e.from || !e.to) return;
    nextMap.set(e.from, e.to);
    inDegree.set(e.to, (inDegree.get(e.to) || 0) + 1);
    if (!inDegree.has(e.from)) inDegree.set(e.from, 0);
  });

  let start = edgesList[0]?.from;
  for (const [node, deg] of inDegree.entries()) {
    if (deg === 0 && nextMap.has(node)) {
      start = node;
      break;
    }
  }

  const path = [start];
  const visited = new Set([start]);
  let curr = start;
  while (curr && nextMap.has(curr)) {
    const nextNode = nextMap.get(curr);
    if (!nextNode || visited.has(nextNode)) break;
    visited.add(nextNode);
    path.push(nextNode);
    curr = nextNode;
  }
  return path;
}

// 设置与支路强绑定的 voicelines，并自动生成去重的物理连线 edges
function setGraphVoicelines(voicelinesObj) {
  graphState.voicelines = voicelinesObj || {};
  const edgesSet = new Set();
  const edges = [];

  const keys = Object.keys(graphState.voicelines);
  keys.forEach(k => {
    const list = graphState.voicelines[k];
    if (Array.isArray(list)) {
      list.forEach(e => {
        if (e && e.from && e.to) {
          const edgeKey = `${e.from}->${e.to}`;
          if (!edgesSet.has(edgeKey)) {
            edgesSet.add(edgeKey);
            edges.push({ from: String(e.from), to: String(e.to) });
          }
        }
      });
    }
  });

  graphState.edges = edges;
}

// 从当前计算出的 branches 反向同步更新 graphState.voicelines (保证强绑定一致性)
function syncVoicelinesFromBranches() {
  const vl = {};
  if (graphState.branches && graphState.branches.length > 0) {
    graphState.branches.forEach((b, idx) => {
      const vKey = `voiceline_${idx + 1}`;
      const edgesInBranch = [];
      const p = b.path_node_ids || [];
      for (let i = 0; i < p.length - 1; i++) {
        edgesInBranch.push({ from: p[i], to: p[i + 1] });
      }
      vl[vKey] = edgesInBranch;
    });
    graphState.voicelines = vl;
  }
}

// 重置支路交互与高亮/导出状态（模板切换、导入、清空时调用）
function resetGraphInteractionState() {
  graphState.branchOverrides = {};
  graphState.spotlightBranchId = null;
  graphState.activeTaskId = null;

  const exportBtn = document.getElementById('exportZipBtn');
  const drawerExportBtn = document.getElementById('drawerExportZipBtn');
  if (exportBtn) exportBtn.disabled = true;
  if (drawerExportBtn) drawerExportBtn.disabled = true;

  document.querySelectorAll('.cgo-node-card').forEach(el => {
    el.classList.remove('node-spotlight-active', 'node-spotlight-dimmed');
  });
}

// 载入大兴机场线标准模板 (采用支路强绑定的 voiceline 记录格式，告别混杂混乱)
function loadSubwayTemplate() {
  resetGraphInteractionState();
  graphState.nodes = [
    { id: 'node_a', label: 'A', text: '欢迎乘坐"大兴机场线"列车。下一站: ', voiceId: null, speed: 1.0, x: -103, y: 411 },

    // 4个车站
    { id: 'node_c1', label: 'C1', text: '终点站: 丽泽商务区。', voiceId: null, speed: 1.0, x: 268, y: 99 },
    { id: 'node_c2', label: 'C2', text: '草桥。', voiceId: null, speed: 1.0, x: 269, y: 360 },
    { id: 'node_c3', label: 'C3', text: '大兴新城。', voiceId: null, speed: 1.0, x: 289, y: 592 },
    { id: 'node_c4', label: 'C4', text: '终点站：大兴机场。', voiceId: null, speed: 1.0, x: 303, y: 796 },

    // 公共短语 M: 前往
    { id: 'node_m', label: 'M', text: '去往', voiceId: null, speed: 1.0, x: 582, y: 402 },

    // 对应后续换乘/出口
    { id: 'node_j', label: 'J', text: '地铁十四号线、十六号线', voiceId: null, speed: 1.0, x: 868, y: 31 },
    { id: 'node_k', label: 'K', text: '地铁十号线、十九号线', voiceId: null, speed: 1.0, x: 891, y: 243 },
    { id: 'node_l', label: 'L', text: '北京大兴国际机场、国铁大兴机场站', voiceId: null, speed: 1.0, x: 872, y: 562 },
    { id: 'node_n', label: 'N', text: '下车', voiceId: null, speed: 1.0, x: 872, y: 755 },

    // 公共提醒 I: 下车准备
    { id: 'node_i', label: 'I', text: '的乘客，请整理好您的行李物品，做好下车准备。', voiceId: null, speed: 1.0, x: 1186, y: 379 },

    // 车门开启方向
    { id: 'node_g', label: 'G', text: '列车将开启右侧车门。', voiceId: null, speed: 1.0, x: 1501, y: 276 },
    { id: 'node_f', label: 'F', text: '列车将开启左侧车门。', voiceId: null, speed: 1.0, x: 1504, y: 647 }
  ];

  // 支路强绑定格式：按每条完整支路独立定义连线序列 (完全同步自 wiring_flow 标准规范)
  const voiceline_1 = [
    { from: 'node_a', to: 'node_c1' },
    { from: 'node_c1', to: 'node_m' },
    { from: 'node_m', to: 'node_j' },
    { from: 'node_j', to: 'node_i' },
    { from: 'node_i', to: 'node_g' }
  ];

  const voiceline_2 = [
    { from: 'node_a', to: 'node_c2' },
    { from: 'node_c2', to: 'node_m' },
    { from: 'node_m', to: 'node_k' },
    { from: 'node_k', to: 'node_i' },
    { from: 'node_i', to: 'node_g' }
  ];

  const voiceline_3 = [
    { from: 'node_a', to: 'node_c3' },
    { from: 'node_c3', to: 'node_n' },
    { from: 'node_n', to: 'node_i' },
    { from: 'node_i', to: 'node_f' }
  ];

  const voiceline_4 = [
    { from: 'node_a', to: 'node_c4' },
    { from: 'node_c4', to: 'node_m' },
    { from: 'node_m', to: 'node_l' },
    { from: 'node_l', to: 'node_i' },
    { from: 'node_i', to: 'node_g' }
  ];

  setGraphVoicelines({
    voiceline_1,
    voiceline_2,
    voiceline_3,
    voiceline_4
  });

  renderCanvasNodes();
  resolveGraphBranches();
  renderWires();
  updateRibbonMetrics();
  updateWorldTransform();
}

// 载入 30 车站大型干线演示模板 (验证 30 条平行总线排线与探照灯聚焦区分能力，采用 voicelines 强绑定)
function loadLargeSubwayTemplate() {
  resetGraphInteractionState();
  const stationNames = [
    '苹果园', '古城', '八角游乐园', '八宝山', '玉泉路', '五棵松', '万寿路', '公主坟',
    '军事博物馆', '木樨地', '南礼士路', '复兴门', '西单', '天安门西', '天安门东', '王府井',
    '东单', '建国门', '永安里', '国贸', '大望路', '四惠', '四惠东', '高碑店',
    '传媒大学', '双桥', '管庄', '八里桥', '通州北苑', '梨园'
  ];

  const nodes = [
    { id: 'node_prefix', label: 'A', text: '欢迎乘坐1号线，下一站是', voiceId: null, speed: 1.0, x: 40, y: 550 },
    { id: 'node_relay_via', label: 'M', text: '可换乘', voiceId: null, speed: 1.0, x: 620, y: 550 },
    { id: 'node_suffix', label: 'B', text: '下车的乘客请提前做好准备。', voiceId: null, speed: 1.0, x: 1220, y: 550 }
  ];

  const voicelines = {};
  const startY = 20;
  const spacingY = 40;

  stationNames.forEach((name, idx) => {
    const sId = `node_st_${idx + 1}`;
    const tId = `node_trans_${idx + 1}`;
    const currY = startY + idx * spacingY;

    // 车站节点
    nodes.push({
      id: sId,
      label: `S${idx + 1}`,
      text: `${name}站。`,
      voiceId: null,
      speed: 1.0,
      x: 320,
      y: currY
    });

    // 换乘信息节点
    nodes.push({
      id: tId,
      label: `T${idx + 1}`,
      text: `${idx % 2 === 0 ? '地铁' + ((idx % 16) + 2) + '号线' : '地面公交干线'}`,
      voiceId: null,
      speed: 1.0,
      x: 910,
      y: currY
    });

    // 支路强绑定形式
    voicelines[`voiceline_${idx + 1}`] = [
      { from: 'node_prefix', to: sId },
      { from: sId, to: 'node_relay_via' },
      { from: 'node_relay_via', to: tId },
      { from: tId, to: 'node_suffix' }
    ];
  });

  graphState.nodes = nodes;
  setGraphVoicelines(voicelines);

  renderCanvasNodes();
  resolveGraphBranches();
  renderWires();
  updateRibbonMetrics();
  updateWorldTransform();

  setTimeout(() => {
    zoomToFit();
  }, 100);
}

// ==========================================================================
// 拓扑数据保存与载入 (格式完全匹配 loadSubwayTemplate 规范)
// ==========================================================================

// 获取当前连线网络拓扑数据 (统一为 voicelines 强绑定与 nodes 规范)
function getGraphJsonData() {
  syncVoicelinesFromBranches();

  // 若仍没有 voicelines，且有 edges，降级兜底生成
  let voicelines = graphState.voicelines;
  if (!voicelines || Object.keys(voicelines).length === 0) {
    voicelines = {};
    if (graphState.edges.length > 0) {
      voicelines['voiceline_1'] = graphState.edges.map(e => ({ from: e.from, to: e.to }));
    }
  }

  return {
    nodes: graphState.nodes.map(n => ({
      id: n.id,
      label: n.label,
      text: n.text || '',
      voiceId: n.voiceId || null,
      speed: typeof n.speed === 'number' ? n.speed : 1.0,
      x: Math.round(n.x || 0),
      y: Math.round(n.y || 0),
      ...(n.relayMode ? { relayMode: n.relayMode } : {})
    })),
    voicelines: voicelines,
    edges: graphState.edges.map(e => ({
      from: e.from,
      to: e.to
    }))
  };
}

// 将连接的模块和电线保存为 JSON 文件
function saveGraphToJson(fileName) {
  if (!graphState.nodes || graphState.nodes.length === 0) {
    showToast('当前画布上没有短语模块可保存！', 'warning');
    return;
  }
  const data = getGraphJsonData();
  const jsonStr = JSON.stringify(data, null, 2);
  const blob = new Blob([jsonStr], { type: 'application/json;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  const now = new Date();
  const pad = n => String(n).padStart(2, '0');
  const dateStr = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
  a.download = fileName || `wiring_flow_${dateStr}.json`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

// 别名支持
const exportGraphToJson = saveGraphToJson;

// 复制拓扑结构 JSON 到剪贴板 (复用统一 copyText)
async function copyGraphJsonToClipboard() {
  if (!graphState.nodes || graphState.nodes.length === 0) {
    showToast('当前画布上没有短语模块！', 'warning');
    return;
  }
  const data = getGraphJsonData();
  const jsonStr = JSON.stringify(data, null, 2);
  await copyText(jsonStr, '拓扑结构 JSON 已成功复制到剪贴板！');
}

// 载入拓扑 JSON 数据 (支持标准 nodes 与 voicelines 强绑定结构，兼容 edges)
function loadGraphFromJson(data) {
  if (typeof data === 'string') {
    try {
      data = JSON.parse(data);
    } catch (e) {
      showToast('JSON 格式解析失败：' + e.message, 'danger');
      return false;
    }
  }
  if (!data || !Array.isArray(data.nodes) || (!data.voicelines && !Array.isArray(data.edges))) {
    showToast('JSON 格式不符合规范：必须包含 nodes 数组，以及 voicelines 或 edges', 'danger');
    return false;
  }

  resetGraphInteractionState();

  const idMap = new Map();
  const usedIds = new Set();
  graphState.nodes = data.nodes.map((n, idx) => {
    const rawId = n && n.id != null ? String(n.id) : '';
    let baseId = rawId.replace(/[^A-Za-z0-9_-]/g, '');
    if (!baseId) baseId = `node_${idx + 1}`;
    let safeId = baseId;
    let suffix = 2;
    while (usedIds.has(safeId)) {
      safeId = `${baseId}_${suffix++}`;
    }
    usedIds.add(safeId);
    if (rawId) idMap.set(rawId, safeId);

    return {
      id: safeId,
      label: String(n.label || 'Node'),
      text: n.text || '',
      voiceId: n.voiceId || null,
      speed: typeof n.speed === 'number' ? n.speed : 1.0,
      x: typeof n.x === 'number' ? n.x : 60,
      y: typeof n.y === 'number' ? n.y : 60,
      relayMode: n.relayMode || null
    };
  });

  const mapId = (raw) => {
    const key = raw != null ? String(raw) : '';
    return idMap.get(key) || key.replace(/[^A-Za-z0-9_-]/g, '');
  };

  if (data.voicelines && typeof data.voicelines === 'object') {
    // 优先采用与支路强绑定的 voicelines 格式
    const sanitizedVoicelines = {};
    Object.keys(data.voicelines).forEach(k => {
      const list = data.voicelines[k];
      if (Array.isArray(list)) {
        sanitizedVoicelines[k] = list
          .filter(e => e && e.from && e.to)
          .map(e => ({ from: mapId(e.from), to: mapId(e.to) }))
          .filter(e => e.from && e.to);
      }
    });
    setGraphVoicelines(sanitizedVoicelines);
  } else if (Array.isArray(data.edges)) {
    // 兼容历史 edges 格式
    graphState.edges = data.edges
      .filter(e => e && e.from && e.to)
      .map(e => ({ from: mapId(e.from), to: mapId(e.to) }))
      .filter(e => e.from && e.to);
    graphState.voicelines = null;
  }

  renderCanvasNodes();
  resolveGraphBranches();
  renderWires();
  renderBranchCards();
  updateRibbonMetrics();
  updateWorldTransform();
  renderPhrasesTable();
  setTimeout(() => zoomToFit(), 60);

  const vCount = graphState.voicelines ? Object.keys(graphState.voicelines).length : graphState.branches.length;
  showToast(`成功载入拓扑结构：共 ${graphState.nodes.length} 个短语模块，${vCount} 条绑定支路（共 ${graphState.edges.length} 条物理连线）！`, "success");
  return true;
}

// 触发导入本地 JSON 拓扑文件
function triggerImportJson() {
  let fileInput = document.getElementById('graphJsonFileInput');
  if (!fileInput) {
    fileInput = document.createElement('input');
    fileInput.type = 'file';
    fileInput.id = 'graphJsonFileInput';
    fileInput.accept = '.json,application/json';
    fileInput.style.display = 'none';
    fileInput.onchange = handleImportJsonFile;
    document.body.appendChild(fileInput);
  }
  fileInput.click();
}

// 处理本地选择的 JSON 文件
function handleImportJsonFile(event) {
  const file = event.target.files && event.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = function (evt) {
    loadGraphFromJson(evt.target.result);
  };
  reader.readAsText(file, 'utf-8');
  event.target.value = '';
}

window.getGraphJsonData = getGraphJsonData;
window.saveGraphToJson = saveGraphToJson;
window.exportGraphToJson = exportGraphToJson;
window.copyGraphJsonToClipboard = copyGraphJsonToClipboard;
window.loadGraphFromJson = loadGraphFromJson;
window.triggerImportJson = triggerImportJson;
window.handleImportJsonFile = handleImportJsonFile;


// 添加短语节点
function addNewPhraseNode(customLabel = null, customText = '') {
  const existingCount = graphState.nodes.length;
  const letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
  let defaultLabel = customLabel;
  if (!defaultLabel) {
    if (existingCount < letters.length) {
      defaultLabel = letters[existingCount];
    } else {
      defaultLabel = `P${existingCount + 1}`;
    }
  }

  const newId = `node_${Date.now()}_${Math.random().toString(36).substr(2, 4)}`;
  const col = existingCount % 3;
  const row = Math.floor(existingCount / 3);
  const x = 60 + col * 300;
  const y = 60 + row * 130;

  graphState.nodes.push({
    id: newId,
    label: defaultLabel,
    text: customText || '',
    voiceId: null,
    speed: 1.0,
    x: x,
    y: y
  });

  renderCanvasNodes();
  renderWires();
  resolveGraphBranches();
  updateRibbonMetrics();

  setTimeout(() => {
    const el = document.getElementById(`node-textarea-${newId}`);
    if (el) el.focus();
  }, 100);
}

// 复制选中的短语
function duplicateFirstSelectedNode() {
  if (graphState.nodes.length === 0) return;
  const target = graphState.nodes[graphState.nodes.length - 1];
  addNewPhraseNode(`${target.label}*`, target.text);
}

// 删除短语节点
function deletePhraseNode(nodeId) {
  graphState.nodes = graphState.nodes.filter(n => n.id !== nodeId);
  graphState.edges = graphState.edges.filter(e => e.from !== nodeId && e.to !== nodeId);
  graphState.voicelines = null;
  renderCanvasNodes();
  renderWires();
  resolveGraphBranches();
  updateRibbonMetrics();
  renderPhrasesTable();
}

// 清空所有短语
function clearAllPhraseNodes() {
  if (graphState.nodes.length === 0) return;
  if (!confirm('确定要清空所有短语与连线吗？')) return;
  resetGraphInteractionState();
  graphState.nodes = [];
  graphState.edges = [];
  graphState.voicelines = {};
  renderCanvasNodes();
  renderWires();
  resolveGraphBranches();
  updateRibbonMetrics();
  renderPhrasesTable();
}

// 清空所有电线
function clearAllWires() {
  if (graphState.edges.length === 0) return;
  resetGraphInteractionState();
  graphState.edges = [];
  graphState.voicelines = {};
  renderCanvasNodes();
  resolveGraphBranches();
  renderWires();
  updateRibbonMetrics();
}

// 剪断指定电线 (支持多支路共享防护与当前支路独立断开)
function deleteWire(fromId, toId) {
  // 查找经过此电线的所有支路
  const matchingBranches = graphState.branches.filter(b => {
    const p = b.path_node_ids || [];
    for (let i = 0; i < p.length - 1; i++) {
      if (p[i] === fromId && p[i + 1] === toId) return true;
    }
    return false;
  });

  // 如果当前正处于高亮某一支路的状态，且该电线被多条支路共享：
  if (graphState.spotlightBranchId && matchingBranches.some(b => b.id === graphState.spotlightBranchId) && matchingBranches.length > 1) {
    const currentBranchId = graphState.spotlightBranchId;
    const isSingleDisconnect = confirm(
      `【智能防误删保护】\n\n` +
      `检测到当前连线被多条支路（轨道 ${matchingBranches.map(b => b.id).join('、')}）共享使用。\n` +
      `您当前正在查看/编辑【轨道 ${currentBranchId}】。\n\n` +
      `• 点击【确定】：仅从当前【轨道 ${currentBranchId}】中切断该连接（推荐，保留其他轨道不受影响）\n` +
      `• 点击【取消】：彻底从全网删除此物理电线（所有经过的支路都会被断开）`
    );

    if (isSingleDisconnect) {
      graphState.branchOverrides[currentBranchId] = graphState.branchOverrides[currentBranchId] || {};
      graphState.branchOverrides[currentBranchId][fromId] = '__none__';
      resolveGraphBranches();
      renderWires();
      renderBranchCards();
      applyBranchHighlight(currentBranchId);
      return;
    }
  }

  // 否则执行全网物理连线删除
  graphState.edges = graphState.edges.filter(e => !(e.from === fromId && e.to === toId));
  graphState.voicelines = null;
  // 清理相关的 override 状态
  Object.keys(graphState.branchOverrides).forEach(bId => {
    if (graphState.branchOverrides[bId] && graphState.branchOverrides[bId][fromId] === toId) {
      delete graphState.branchOverrides[bId][fromId];
    }
  });

  renderCanvasNodes();
  resolveGraphBranches();
  renderWires();
  renderBranchCards();
  updateRibbonMetrics();
}

// 智能自动排版 (Auto-Layout)
function autoLayoutNodes() {
  if (graphState.nodes.length === 0) return;

  const inDegree = {};
  const adj = {};
  graphState.nodes.forEach(n => {
    inDegree[n.id] = 0;
    adj[n.id] = [];
  });

  graphState.edges.forEach(e => {
    if (adj[e.from] && inDegree[e.to] !== undefined) {
      adj[e.from].push(e.to);
      inDegree[e.to]++;
    }
  });

  const depth = {};
  graphState.nodes.forEach(n => { depth[n.id] = 0; });
  const queue = graphState.nodes.filter(n => inDegree[n.id] === 0).map(n => n.id);
  const visited = new Set(queue);

  while (queue.length > 0) {
    const curr = queue.shift();
    const currDepth = depth[curr];
    (adj[curr] || []).forEach(nxt => {
      depth[nxt] = Math.max(depth[nxt] || 0, currDepth + 1);
      if (!visited.has(nxt)) {
        visited.add(nxt);
        queue.push(nxt);
      }
    });
  }

  const layers = {};
  graphState.nodes.forEach(n => {
    const d = depth[n.id] || 0;
    if (!layers[d]) layers[d] = [];
    layers[d].push(n);
  });

  const layerKeys = Object.keys(layers).map(Number).sort((a, b) => a - b);
  const colWidth = 300;

  layerKeys.forEach((d) => {
    const colNodes = layers[d];
    const totalInCol = colNodes.length;
    colNodes.forEach((node, rowIdx) => {
      node.x = 60 + d * colWidth;
      const spacing = totalInCol > 3 ? 105 : 125;
      node.y = 40 + rowIdx * spacing;
    });
  });

  renderCanvasNodes();
  renderWires();
}

// 更新 Ribbon 状态统计徽标
function updateRibbonMetrics() {
  const phraseBadge = document.getElementById('ribbonPhraseCount');
  const wireBadge = document.getElementById('ribbonWireCount');
  const branchBadge = document.getElementById('ribbonBranchCount');
  const drawerBranchBadge = document.getElementById('drawerBranchCountBadge');
  const floatBadge = document.getElementById('floatingToggleBadge');

  const tablePhraseBadge = document.getElementById('phrasesTableCountBadge');
  const tableWireBadge = document.getElementById('phrasesTableWireCountBadge');
  const tableBranchBadge = document.getElementById('phrasesTableBranchCountBadge');
  const voiceTotalBadge = document.getElementById('ribbonVoiceTotalBadge');

  const nodeLen = graphState.nodes ? graphState.nodes.length : 0;
  const edgeLen = graphState.edges ? graphState.edges.length : 0;
  const branchLen = graphState.branches ? graphState.branches.length : 0;

  if (phraseBadge) phraseBadge.innerText = nodeLen;
  if (wireBadge) wireBadge.innerText = edgeLen;
  if (branchBadge) branchBadge.innerText = `${branchLen} 条`;
  if (drawerBranchBadge) drawerBranchBadge.innerText = `${branchLen} 条支路`;
  if (floatBadge) floatBadge.innerText = `${branchLen} 条支路`;

  if (tablePhraseBadge) tablePhraseBadge.innerText = `${nodeLen} 条`;
  if (tableWireBadge) tableWireBadge.innerText = `${edgeLen} 条`;
  if (tableBranchBadge) tableBranchBadge.innerText = `${branchLen} 条`;
  if (voiceTotalBadge && state.voices) voiceTotalBadge.innerText = `${state.voices.length} 种`;

  updateTextStats();
  if (typeof renderMobilePathTrack === 'function') renderMobilePathTrack();
  if (typeof refreshMobileRedubOptions === 'function') refreshMobileRedubOptions();
}

// 渲染搭电线画布上的 DOM 节点卡片 (纯 CGoUI 架构，支持公共短语中继标识)
function renderCanvasNodes() {
  const container = document.getElementById('canvasNodesLayer');
  if (!container) return;

  const inDegreeMap = {};
  const outDegreeMap = {};
  graphState.nodes.forEach(n => {
    inDegreeMap[n.id] = 0;
    outDegreeMap[n.id] = 0;
  });
  graphState.edges.forEach(e => {
    if (outDegreeMap[e.from] !== undefined) outDegreeMap[e.from]++;
    if (inDegreeMap[e.to] !== undefined) inDegreeMap[e.to]++;
  });

  container.innerHTML = graphState.nodes.map(n => {
    const inDeg = inDegreeMap[n.id] || 0;
    const outDeg = outDegreeMap[n.id] || 0;
    const isRelay = inDeg > 1 && outDeg > 1;

    const relayPill = isRelay ? `
      <span class="node-relay-pill ${graphState.passThroughMode ? '' : 'cross-product'}" 
            onclick="togglePassThroughMode()" 
            title="${graphState.passThroughMode ? '当前为智能1对1中继透传模式（防组合爆炸），点击可切换' : '当前为笛卡尔积全排列组合模式，点击可切换'}">
        <cgo-icon name="train" size="10"></cgo-icon>
        ${graphState.passThroughMode ? `中继透传: ${Math.min(inDeg, outDeg)}通道` : '全组合模式'}
      </span>
    ` : '';

    const voiceOpts = `
      <option value="default" ${!n.voiceId ? 'selected' : ''}>全局音色</option>
      ${state.voices.map(v => `<option value="${v.id}" ${v.id === n.voiceId ? 'selected' : ''}>${escapeHtml(v.name)}</option>`).join('')}
    `;

    return `
      <div class="cgo-node-card" id="canvas-node-${n.id}" style="left: ${n.x}px; top: ${n.y}px;" data-node-id="${n.id}">
        <!-- 接入插孔 (左侧纯净几何端点) -->
        <div class="port input-port" id="port-in-${n.id}" data-node-id="${n.id}" data-port-type="in" title="接入端"></div>

        <div class="node-header-handle" onpointerdown="startDragNode(event, '${n.id}')">
          <div class="node-badge-title">
            <cgo-badge variant="info">${escapeHtml(n.label)}</cgo-badge>
            <span class="node-title-text">短语 ${escapeHtml(n.label)}</span>
            ${relayPill}
          </div>
          <button class="node-delete-x" onclick="deletePhraseNode('${n.id}')" title="删除短语">
            <cgo-icon name="delete" size="12"></cgo-icon>
          </button>
        </div>

        <textarea class="node-phrase-textarea" id="node-textarea-${n.id}" 
                  placeholder="在此输入短语文本..." 
                  oninput="onPhraseNodeTextChange('${n.id}', this.value)">${escapeHtml(n.text)}</textarea>

        <div class="node-footer-row">
          <select class="node-voice-select" id="node-voice-sel-${n.id}" onchange="onPhraseNodeVoiceChange('${n.id}', this.value)" title="选择独立音色">
            ${voiceOpts}
          </select>
          <button class="node-listen-btn" id="node-listen-btn-${n.id}" onclick="previewSinglePhrase('${n.id}')" title="单独试听">
            <cgo-icon name="play" size="11"></cgo-icon> 试听
          </button>
        </div>

        <!-- 串联导出插孔 (右侧纯净几何端点) -->
        <div class="port output-port" id="port-out-${n.id}" data-node-id="${n.id}" data-port-type="out"
             onpointerdown="startConnectWire(event, '${n.id}')" title="导出端 (拖拽出电线)"></div>
      </div>
    `;
  }).join('');
}

// 刷新节点中的音色选择器
function updateAllNodeVoiceSelects() {
  graphState.nodes.forEach(n => {
    const sel = document.getElementById(`node-voice-sel-${n.id}`);
    if (sel) {
      sel.innerHTML = `
        <option value="default" ${!n.voiceId ? 'selected' : ''}>全局音色</option>
        ${state.voices.map(v => `<option value="${v.id}" ${v.id === n.voiceId ? 'selected' : ''}>${escapeHtml(v.name)}</option>`).join('')}
      `;
    }
  });
}

// 渲染所有 SVG 电线 (支持动态引脚阵列、彩虹排线与探照灯聚焦)
function renderWires() {
  const wiresGroup = document.getElementById('wiresGroup');
  if (!wiresGroup) return;

  const nodeMap = {};
  graphState.nodes.forEach(n => { nodeMap[n.id] = n; });

  const nodeWidth = 230;

  // 1. 分别统计并按 Y 坐标排序每个节点的全部入边和出边，实现平行排线 (Bus Ribbon Cable)
  const outEdgesMap = {};
  const inEdgesMap = {};
  graphState.nodes.forEach(n => {
    outEdgesMap[n.id] = [];
    inEdgesMap[n.id] = [];
  });

  graphState.edges.forEach(e => {
    if (nodeMap[e.from] && nodeMap[e.to]) {
      outEdgesMap[e.from].push(e);
      inEdgesMap[e.to].push(e);
    }
  });

  // 出边按目标节点的 Y 坐标自上而下排序
  Object.keys(outEdgesMap).forEach(nid => {
    outEdgesMap[nid].sort((a, b) => {
      const nA = nodeMap[a.to];
      const nB = nodeMap[b.to];
      return (nA.y - nB.y) || (nA.x - nB.x);
    });
  });

  // 入边按源节点的 Y 坐标自上而下排序
  Object.keys(inEdgesMap).forEach(nid => {
    inEdgesMap[nid].sort((a, b) => {
      const nA = nodeMap[a.from];
      const nB = nodeMap[b.from];
      return (nA.y - nB.y) || (nA.x - nB.x);
    });
  });

  wiresGroup.innerHTML = graphState.edges.map(e => {
    const fromNode = nodeMap[e.from];
    const toNode = nodeMap[e.to];
    if (!fromNode || !toNode) return '';

    // 计算出线端口引脚 Y 坐标
    const outList = outEdgesMap[e.from] || [];
    const outTotal = outList.length;
    const outIdx = outList.findIndex(oe => oe.to === e.to);
    const y1 = outTotal <= 1
      ? (fromNode.y + 46)
      : (fromNode.y + 18 + (outIdx / (outTotal - 1)) * 64);

    // 计算入线端口引脚 Y 坐标
    const inList = inEdgesMap[e.to] || [];
    const inTotal = inList.length;
    const inIdx = inList.findIndex(ie => ie.from === e.from);
    const y2 = inTotal <= 1
      ? (toNode.y + 46)
      : (toNode.y + 18 + (inIdx / (inTotal - 1)) * 64);

    const x1 = fromNode.x + nodeWidth + 7;
    const x2 = toNode.x - 7;

    const dx = Math.max(48, Math.abs(x2 - x1) * 0.52);
    const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;

    const midX = (x1 + x2) / 2;
    const midY = (y1 + y2) / 2;

    // 匹配该电线属于哪条支路
    const matchingBranches = graphState.branches.filter(b => {
      const p = b.path_node_ids || [];
      for (let i = 0; i < p.length - 1; i++) {
        if (p[i] === e.from && p[i + 1] === e.to) return true;
      }
      return false;
    });

    // 探照灯聚焦状态检测
    const isSpotlightActive = Boolean(graphState.spotlightBranchId && matchingBranches.some(b => b.id === graphState.spotlightBranchId));
    const isSpotlightDimmed = Boolean(graphState.spotlightBranchId && !isSpotlightActive);
    const spotlightClass = isSpotlightActive ? 'spotlight-active' : (isSpotlightDimmed ? 'spotlight-dimmed' : '');

    // 重点：当处于高亮探照灯状态且当前连线包含在当前高亮支路中时，
    // 该连线必须直接使用当前高亮支路的专属彩虹色与当前支路 ID！
    const activeBranch = graphState.spotlightBranchId ? graphState.branches.find(b => b.id === graphState.spotlightBranchId) : null;
    const primaryBranch = (isSpotlightActive && activeBranch) ? activeBranch : matchingBranches[0];
    const wireColor = primaryBranch ? primaryBranch.color : 'var(--office-primary)';

    // 通道徽标标签：
    // 若当前高亮处于激活态，徽标显示当前高亮支路 ID（如 3）；
    // 若未激活高亮，单支路显示如 1，多支路显示如 1·2·3 或 1+
    let badgeLabel = '';
    if (primaryBranch) {
      if (isSpotlightActive && activeBranch) {
        badgeLabel = `${activeBranch.id}`;
      } else if (matchingBranches.length > 1) {
        badgeLabel = matchingBranches.map(b => b.id).join('·');
        if (badgeLabel.length > 5) badgeLabel = `${matchingBranches[0].id}+`;
      } else {
        badgeLabel = `${primaryBranch.id}`;
      }
    }
    const badgeTitle = matchingBranches.length > 0
      ? matchingBranches.map(b => `${b.title}\n“${b.full_text}”`).join('\n\n')
      : '点击剪断电线';

    const badgeWidth = badgeLabel ? (badgeLabel.length <= 1 ? 20 : Math.max(20, badgeLabel.length * 6.5 + 8)) : 0;
    const deleteOffset = badgeLabel ? (badgeWidth / 2 + 10) : 0;

    return `
      <g class="wire-item ${spotlightClass}" id="wire-${e.from}-${e.to}" data-from="${e.from}" data-to="${e.to}" style="--wire-color: ${wireColor};">
        <path class="canvas-wire-path-outer" d="${d}" style="stroke: ${wireColor};" />
        <path class="canvas-wire-path-core" d="${d}" style="stroke: ${wireColor};" onclick="deleteWire('${e.from}', '${e.to}')" />
        <path class="wire-pulse" d="${d}" style="stroke: #ffffff;" />
        
        ${badgeLabel ? `
          <g class="wire-channel-badge" transform="translate(${midX}, ${midY})" 
             onclick="toggleSelectBranch(${primaryBranch.id})"
             title="${escapeHtml(badgeTitle)}">
            ${badgeLabel.length <= 1 ? `
              <circle cx="0" cy="0" r="10" stroke="${wireColor}" fill="var(--card-bg, #ffffff)" />
            ` : `
              <rect x="${-badgeWidth / 2}" y="-10" width="${badgeWidth}" height="20" rx="10" ry="10" stroke="${wireColor}" fill="var(--card-bg, #ffffff)" />
            `}
            <text x="0" y="0" fill="var(--text-main, #00263b)">${badgeLabel}</text>
          </g>
        ` : ''}

        <g class="wire-delete-badge" transform="translate(${midX + deleteOffset}, ${midY})" onclick="deleteWire('${e.from}', '${e.to}')" title="点击剪断电线">
          <circle cx="0" cy="0" r="8" />
          <text x="0" y="0">×</text>
        </g>
      </g>
    `;
  }).join('');
}

// 开始拖动卡片节点
function startDragNode(e, nodeId) {
  if (e.pointerType === 'mouse' && e.button !== 0) return;
  e.preventDefault();
  e.stopPropagation();

  const node = graphState.nodes.find(n => n.id === nodeId);
  if (!node) return;

  graphState.draggingNodeId = nodeId;
  graphState.dragStartX = e.clientX;
  graphState.dragStartY = e.clientY;
  graphState.nodeStartX = node.x;
  graphState.nodeStartY = node.y;

  const el = document.getElementById(`canvas-node-${nodeId}`);
  if (el) el.classList.add('dragging');
}

// 开始拉电线
function startConnectWire(e, fromNodeId) {
  if (e.pointerType === 'mouse' && e.button !== 0) return;
  e.preventDefault();
  e.stopPropagation();

  graphState.connectingFromNodeId = fromNodeId;
  const fromPort = document.getElementById(`port-out-${fromNodeId}`);
  if (fromPort) fromPort.classList.add('connecting');

  const draft = document.getElementById('tempDraftWire');
  if (draft) {
    draft.classList.remove('hidden');
    updateDraftWireInWorld(e.clientX, e.clientY);
  }
}

let _resolveBranchTimer = null;

// 更新节点文字 (防抖重新求解支路)
function onPhraseNodeTextChange(nodeId, text) {
  const node = graphState.nodes.find(n => n.id === nodeId);
  if (!node) return;
  node.text = text;
  if (_resolveBranchTimer) clearTimeout(_resolveBranchTimer);
  _resolveBranchTimer = setTimeout(() => {
    _resolveBranchTimer = null;
    resolveGraphBranches();
  }, 150);
}

// 短语表格编辑文字时局部同步画布卡片文本，避免全量重建 DOM
function onTablePhraseTextChange(nodeId, text) {
  onPhraseNodeTextChange(nodeId, text);
  const textarea = document.getElementById(`node-textarea-${nodeId}`);
  if (textarea && textarea.value !== text) {
    textarea.value = text;
  }
}

// 更新节点音色
function onPhraseNodeVoiceChange(nodeId, voiceId) {
  const node = graphState.nodes.find(n => n.id === nodeId);
  if (!node) return;
  node.voiceId = voiceId === 'default' ? null : voiceId;
}

// 单句独立快速试听
async function previewSinglePhrase(nodeId) {
  const node = graphState.nodes.find(n => n.id === nodeId);
  if (!node || !node.text.trim()) {
    showToast('请先输入短语内容！', 'warning');
    return;
  }

  const btn = document.getElementById(`node-listen-btn-${nodeId}`);
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = `<cgo-icon name="sparkle" size="11"></cgo-icon> 稍候`;
  }

  try {
    const res = await fetch(apiUrl('/api/phrase/preview'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text: node.text.trim(),
        voice_id: node.voiceId || state.selectedVoiceId,
        speed: node.speed || getGlobalSpeed()
      })
    });
    const data = await res.json();
    if (data.status === 'success' && data.audio_url) {
      const audio = new Audio(apiUrl(data.audio_url));
      audio.play();
    } else {
      throw new Error(data.error || data.detail || '生成失败');
    }
  } catch (err) {
    showToast('试听生成失败：' + err.message, 'danger');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = `<cgo-icon name="play" size="11"></cgo-icon> 试听`;
    }
  }
}

// ==========================================================================
// 支路解析算法与批量合成 (全新升级：智能公共短语中继透传引擎)
// ==========================================================================

function resolveGraphBranches() {
  const container = document.getElementById('branchesCardsContainer');
  const nodeMap = {};
  graphState.nodes.forEach(n => {
    if (n.text.trim()) nodeMap[n.id] = n;
  });

  const adj = {};
  const inEdges = {};
  const inDegree = {};
  const outDegree = {};

  Object.keys(nodeMap).forEach(nid => {
    adj[nid] = [];
    inEdges[nid] = [];
    inDegree[nid] = 0;
    outDegree[nid] = 0;
  });

  graphState.edges.forEach(e => {
    if (nodeMap[e.from] && nodeMap[e.to] && e.from !== e.to) {
      if (!adj[e.from].includes(e.to)) {
        adj[e.from].push(e.to);
        inEdges[e.to].push(e.from);
        inDegree[e.to]++;
        outDegree[e.from]++;
      }
    }
  });

  const startNodes = Object.keys(nodeMap).filter(nid => inDegree[nid] === 0 && outDegree[nid] > 0);
  const endNodes = new Set(Object.keys(nodeMap).filter(nid => outDegree[nid] === 0 && inDegree[nid] > 0));

  const paths = [];
  function dfs(curr, currentPath, visited, currentSlot, currentTotalSlots, branchIndex) {
    if (endNodes.has(curr)) {
      paths.push([...currentPath]);
      return;
    }

    // 目标候选分支按 Y 坐标排序
    const nxtList = (adj[curr] || []).slice().sort((a, b) => {
      return (nodeMap[a].y - nodeMap[b].y) || (nodeMap[a].x - nodeMap[b].x);
    });
    if (!nxtList.length) {
      paths.push([...currentPath]);
      return;
    }

    // 1. 优先检查当前支路是否在此节点有手动指定的走向 (Branch Path Override)
    const currentBranchId = (branchIndex !== null) ? branchIndex + 1 : null;
    const branchOverride = (currentBranchId && graphState.branchOverrides[currentBranchId])
      ? graphState.branchOverrides[currentBranchId][curr]
      : null;

    if (branchOverride) {
      if (branchOverride === '__none__') {
        // 用户明确指定在此节点截断，不继续向下走
        paths.push([...currentPath]);
        return;
      }
      if (nxtList.includes(branchOverride) && !visited.has(branchOverride)) {
        visited.add(branchOverride);
        currentPath.push(branchOverride);
        dfs(branchOverride, currentPath, visited, currentSlot, currentTotalSlots, branchIndex);
        currentPath.pop();
        visited.delete(branchOverride);
        return;
      }
    }

    // 若此前尚未划分分支通道，且当前节点发生分流（如从起点欢迎语分流到各个车站）：
    if (currentSlot === null) {
      if (nxtList.length > 1) {
        nxtList.forEach((nxt, slotIdx) => {
          if (!visited.has(nxt)) {
            visited.add(nxt);
            currentPath.push(nxt);
            dfs(nxt, currentPath, visited, slotIdx, nxtList.length, slotIdx);
            currentPath.pop();
            visited.delete(nxt);
          }
        });
        return;
      }
    } else {
      // 已携带通道槽位：
      if (graphState.passThroughMode && nxtList.length > 1) {
        let targetNxt = null;
        if (nxtList.length === currentTotalSlots) {
          // 入度与出度完全相等（例如 2入2出，4入4出）
          targetNxt = nxtList[currentSlot];
        } else if (currentSlot < nxtList.length) {
          targetNxt = nxtList[currentSlot];
        } else {
          // 出度少于槽位数（例如 3 个车站，下游只有 1 个或 2 个开门方向）：
          // 绝对不要盲目取模！默认保持上游默认第一分支（通常是开右门），
          // 允许用户在右侧卡片一键切换为第二分支（开左门）！
          targetNxt = nxtList[0];
        }

        if (targetNxt && !visited.has(targetNxt)) {
          visited.add(targetNxt);
          currentPath.push(targetNxt);
          dfs(targetNxt, currentPath, visited, currentSlot, currentTotalSlots, branchIndex);
          currentPath.pop();
          visited.delete(targetNxt);
          return;
        }
      }
    }

    nxtList.forEach(nxt => {
      if (!visited.has(nxt)) {
        visited.add(nxt);
        currentPath.push(nxt);
        dfs(nxt, currentPath, visited, currentSlot, currentTotalSlots, branchIndex);
        currentPath.pop();
        visited.delete(nxt);
      }
    });
  }

  // 建立历史音频和状态映射表，避免重新计算拓扑时将已合成的音频丢失
  const oldBranchMap = new Map();
  (graphState.branches || []).forEach(b => {
    const key = (b.path_node_ids || []).join('->');
    if (key && b.audio_url && b.audio_url !== 'null') {
      oldBranchMap.set(key, { audio_url: b.audio_url, status: b.status });
    }
  });

  // 检查是否具备合法的显式 voicelines (优先与支路强绑定精准对齐)
  const explicitKeys = graphState.voicelines ? Object.keys(graphState.voicelines) : [];
  const hasValidVoicelines = explicitKeys.length > 0 && explicitKeys.every(k => {
    const list = graphState.voicelines[k];
    return Array.isArray(list) && list.length > 0 && list.every(e => e && nodeMap[e.from] && nodeMap[e.to]);
  });

  if (hasValidVoicelines && Object.keys(graphState.branchOverrides || {}).length === 0) {
    // 按照 voiceline_1, voiceline_2, ... 的自然顺序排序
    explicitKeys.sort((a, b) => {
      const numA = parseInt(a.replace(/\D+/g, ''), 10) || 0;
      const numB = parseInt(b.replace(/\D+/g, ''), 10) || 0;
      return numA - numB;
    });
    explicitKeys.forEach(k => {
      const p = convertVoicelineEdgesToPath(graphState.voicelines[k]);
      if (p.length > 1) {
        paths.push(p);
      }
    });
  } else {
    startNodes.forEach((s, sIdx) => dfs(s, [s], new Set([s]), null, 1, sIdx));
  }

  graphState.branches = paths.map((p, idx) => {
    const pathNodes = p.map(nid => nodeMap[nid]);
    const pathLabels = pathNodes.map(pn => pn.label || pn.id);
    const combinedText = pathNodes.map(pn => pn.text.trim()).join('');
    const branchColor = getBranchColor(idx, paths.length);
    const key = p.join('->');
    const prev = oldBranchMap.get(key);

    return {
      id: idx + 1,
      title: `支路 ${idx + 1} (${pathLabels.join(' ➔ ')})`,
      path_labels: pathLabels,
      path_node_ids: p,
      full_text: combinedText,
      audio_url: prev ? prev.audio_url : null,
      status: prev ? prev.status : 'ready',
      color: branchColor
    };
  });

  // 反向同步更新 graphState.voicelines，确保内存中的支路结构永远与实际支路保持强绑定
  syncVoicelinesFromBranches();

  updateRibbonMetrics();
  renderBranchCards();
}

// 设置指定支路在某分流节点处的走向 (解决开门方向冲突)
function setBranchForkTarget(branchId, fromId, targetId) {
  graphState.branchOverrides[branchId] = graphState.branchOverrides[branchId] || {};
  graphState.branchOverrides[branchId][fromId] = targetId;
  resolveGraphBranches();
  renderWires();
  renderBranchCards();
  if (graphState.spotlightBranchId === branchId) {
    applyBranchHighlight(branchId);
  }
}

// 仅从当前支路中切断末尾节点 (不破坏全网物理连线)
function disconnectBranchTail(branchId) {
  const branch = graphState.branches.find(b => b.id === branchId);
  if (!branch || !branch.path_node_ids || branch.path_node_ids.length <= 1) return;
  const p = branch.path_node_ids;
  const fromId = p[p.length - 2];

  graphState.branchOverrides[branchId] = graphState.branchOverrides[branchId] || {};
  graphState.branchOverrides[branchId][fromId] = '__none__';

  resolveGraphBranches();
  renderWires();
  renderBranchCards();
  if (graphState.spotlightBranchId === branchId) {
    applyBranchHighlight(branchId);
  }
}

window.setBranchForkTarget = setBranchForkTarget;
window.disconnectBranchTail = disconnectBranchTail;

// 渲染右侧支路卡片列表 (纯点击触发高亮，彻底移除悬停晃动，支持分流微调)
function renderBranchCards() {
  const container = document.getElementById('branchesCardsContainer');
  if (!container) return;

  if (graphState.branches.length === 0) {
    container.innerHTML = `<div class="empty-hint">在左侧搭好电线后，系统将在此列出所有自动检测到的支路</div>`;
    return;
  }

  const nodeMap = {};
  graphState.nodes.forEach(n => { nodeMap[n.id] = n; });

  const adj = {};
  graphState.edges.forEach(e => {
    if (!adj[e.from]) adj[e.from] = [];
    if (!adj[e.from].includes(e.to)) adj[e.from].push(e.to);
  });

  let list = graphState.branches;
  if (graphState.filterKeyword) {
    const kw = graphState.filterKeyword;
    list = list.filter(b => {
      return b.title.toLowerCase().includes(kw) ||
        b.full_text.toLowerCase().includes(kw) ||
        String(b.id) === kw;
    });
  }

  if (list.length === 0) {
    container.innerHTML = `<div class="empty-hint">未找到匹配“${escapeHtml(graphState.filterKeyword)}”的支路，请尝试其他关键词</div>`;
    return;
  }

  container.innerHTML = list.map(b => {
    const color = b.color || 'var(--office-primary)';
    const isSelected = graphState.spotlightBranchId === b.id;

    // 寻找该支路中存在分流候选的节点 (例如公共短语 I 后面连了 G 开右门、F 开左门)
    let forkSectionHtml = '';
    const p = b.path_node_ids || [];
    for (let i = 0; i < p.length - 1; i++) {
      const nid = p[i];
      const outs = adj[nid] || [];
      if (outs.length > 1) {
        const nextInPath = p[i + 1];
        const forkNode = nodeMap[nid];
        forkSectionHtml += `
          <div class="branch-fork-toolbar" onclick="event.stopPropagation()">
            <span class="fork-indicator-label">分支/开门走向:</span>
            <select class="branch-fork-select" onchange="setBranchForkTarget(${b.id}, '${nid}', this.value)" title="为此支路独立指定开门方向或下游短语，不影响其他支路">
              ${outs.map(toId => {
          const toN = nodeMap[toId];
          if (!toN) return '';
          const isCurrent = nextInPath === toId;
          return `<option value="${toId}" ${isCurrent ? 'selected' : ''}>${escapeHtml(toN.label)}: ${escapeHtml(toN.text.slice(0, 12))}</option>`;
        }).join('')}
              <option value="__none__" ${!nextInPath ? 'selected' : ''}>不连接 (在此截断)</option>
            </select>
          </div>
        `;
      }
    }

    return `
      <div class="branch-item-card ${isSelected ? 'spotlight-active' : ''}" 
           id="branch-item-${b.id}"
           style="--branch-card-color: ${color};"
           onclick="toggleSelectBranch(${b.id})"
           title="点击在画布上高亮该支路，点击工作区空白处退出高亮">
        
        <!-- 左侧彩虹轨道色块指示条 -->
        <div class="branch-track-indicator" style="background: ${color};"></div>

        <!-- 顶部行：播放按钮、轨道信息、标题与下载操作 -->
        <div class="branch-card-header-row">
          <div class="branch-card-left-group">
            <button class="branch-quick-play-btn ${!b.audio_url ? 'btn-unready' : ''}" 
                    style="background: ${b.audio_url ? color : '#94a3b8'};" 
                    onclick="event.stopPropagation(); playBranchById(${b.id})" 
                    title="${b.audio_url ? '试听音频' : '尚未合成，请先点击「批量合成支路」'}">
              <cgo-icon name="play" size="14"></cgo-icon>
            </button>
            <div style="display: flex; align-items: center; gap: 6px; overflow: hidden;">
              <span class="branch-channel-badge-pill" style="font-size: var(--font-size-base-sub, 12px); font-weight: 700; color: #fff; background: ${color}; padding: 1px 7px; border-radius: 10px; flex-shrink: 0;">轨道 ${b.id}</span>
              <strong class="branch-title-text" title="${escapeHtml(b.title)}">${escapeHtml(b.title)}</strong>
              ${isSelected ? `<span style="font-size: 10px; color: ${color}; font-weight: 700; flex-shrink: 0;">● 高亮</span>` : ''}
            </div>
          </div>

          <div class="branch-card-actions" onclick="event.stopPropagation()">
            <button class="branch-tail-cut-btn" onclick="event.stopPropagation(); disconnectBranchTail(${b.id})" title="仅从当前支路断开末尾节点（不影响全网其他支路）">
              <cgo-icon name="close" size="11"></cgo-icon> 仅断开当前
            </button>
            ${b.audio_url && b.audio_url !== 'null' ? `
              <a class="cgo-native-dl-btn" href="${apiUrl(b.audio_url)}" download="${escapeHtml(b.title)}.wav">下载</a>
            ` : `<span style="font-size: var(--font-size-base-sub, 12px); color: var(--text-light);">未合成</span>`}
          </div>
        </div>

        <!-- 分支走向微调 (若存在多分支候选) -->
        ${forkSectionHtml}

        <!-- 完整短语预览 -->
        <div class="branch-full-transcript" title="${escapeHtml(b.full_text)}">“${escapeHtml(b.full_text)}”</div>
      </div>
    `;
  }).join('');
}

// 点击面板切换支路高亮
function toggleSelectBranch(branchId) {
  if (graphState.spotlightBranchId === branchId) {
    clearBranchHighlight();
  } else {
    applyBranchHighlight(branchId);
  }
}

// 应用指定支路高亮与视觉隔离
function applyBranchHighlight(branchId) {
  graphState.spotlightBranchId = branchId;
  const branch = graphState.branches.find(b => b.id === branchId);
  const activeColor = branch ? branch.color : 'var(--office-primary)';

  // 1. 高亮途经节点卡片，淡化无关节点
  const pathNodeSet = new Set(branch ? branch.path_node_ids : []);
  graphState.nodes.forEach(n => {
    const nodeEl = document.getElementById(`canvas-node-${n.id}`);
    if (!nodeEl) return;
    if (pathNodeSet.has(n.id)) {
      nodeEl.classList.add('node-spotlight-active');
      nodeEl.classList.remove('node-spotlight-dimmed');
      nodeEl.style.setProperty('--spotlight-color', activeColor);
      nodeEl.style.setProperty('--spotlight-glow', `${activeColor}55`);
    } else {
      nodeEl.classList.remove('node-spotlight-active');
      nodeEl.classList.add('node-spotlight-dimmed');
    }
  });

  // 2. 更新底栏卡片的选中态
  document.querySelectorAll('.branch-item-card').forEach(card => {
    if (card.id === `branch-item-${branchId}`) {
      card.classList.add('spotlight-active');
    } else {
      card.classList.remove('spotlight-active');
    }
  });

  // 3. 彻底刷新连线层，将连线颜色、徽标与层级完全切换至当前支路颜色
  renderWires();
}

// 退出支路高亮，恢复全网正常显示 (点击主工作区空白处触发)
function clearBranchHighlight() {
  graphState.spotlightBranchId = null;

  document.querySelectorAll('.cgo-node-card').forEach(el => {
    el.classList.remove('node-spotlight-active', 'node-spotlight-dimmed');
  });

  document.querySelectorAll('.branch-item-card').forEach(card => {
    card.classList.remove('spotlight-active');
  });

  renderWires();
}

// 保持历史接口兼容
const clearSpotlight = clearBranchHighlight;

// 切换公共短语中继透传模式
function togglePassThroughMode() {
  graphState.passThroughMode = !graphState.passThroughMode;
  const ribbonBtn = document.getElementById('ribbonPassThroughText');
  const drawerBtn = document.getElementById('drawerPassThroughText');
  const statusText = graphState.passThroughMode ? '中继透传: 开启' : '全组合模式';
  const drawerStatusText = graphState.passThroughMode ? '中继透传: 已启用 (防组合爆炸)' : '全组合模式 (笛卡尔积组合)';

  if (ribbonBtn) ribbonBtn.innerText = statusText;
  if (drawerBtn) drawerBtn.innerText = drawerStatusText;

  resolveGraphBranches();
  renderWires();
  renderCanvasNodes();
}

// 搜索筛选支路
function onBranchFilterChange(kw) {
  graphState.filterKeyword = (kw || '').trim().toLowerCase();
  renderBranchCards();
}

// 展开 / 折叠右侧支路管理侧边栏 (Inspector)
function toggleSidebar(forceOpen = null) {
  const sidebar = document.getElementById('rightBranchSidebar');
  const floatBtn = document.getElementById('sidebarFloatingToggleBtn');
  if (!sidebar) return;

  let shouldOpen;
  if (forceOpen === true) {
    shouldOpen = true;
  } else if (forceOpen === false) {
    shouldOpen = false;
  } else {
    shouldOpen = sidebar.classList.contains('collapsed');
  }

  if (shouldOpen) {
    sidebar.classList.remove('collapsed');
    if (floatBtn) floatBtn.classList.add('hidden');
  } else {
    sidebar.classList.add('collapsed');
    if (floatBtn) floatBtn.classList.remove('hidden');
  }
}
const toggleBottomDrawer = toggleSidebar;
window.toggleSidebar = toggleSidebar;
window.toggleBottomDrawer = toggleBottomDrawer;

// 批量合成所有支路
async function startGraphSynthesis() {
  if (graphState.isSynthesizing) {
    return;
  }
  if (graphState.branches.length === 0) {
    showToast('未检测到任何完整的起点到终点支路！请在画布上使用电线连接短语。', 'warning');
    return;
  }

  graphState.isSynthesizing = true;
  toggleBottomDrawer(true);

  const btn = document.getElementById('startGraphSynthBtn');
  const btnText = document.getElementById('startGraphSynthBtnText');
  const progressWrap = document.getElementById('graphProgressWrap');
  const progressStep = document.getElementById('graphProgressStep');
  const progressPct = document.getElementById('graphProgressPct');
  const progressFill = document.getElementById('graphProgressFill');
  const exportBtn = document.getElementById('exportZipBtn');
  const drawerExportBtn = document.getElementById('drawerExportZipBtn');

  if (btn) btn.disabled = true;
  if (btnText) btnText.innerText = '正在批量合成...';
  if (progressWrap) progressWrap.classList.remove('hidden');
  if (progressStep) progressStep.innerText = '正在提交声学拓扑...';
  if (progressPct) progressPct.innerText = '0%';
  if (progressFill) progressFill.style.width = '0%';
  if (exportBtn) exportBtn.disabled = true;
  if (drawerExportBtn) drawerExportBtn.disabled = true;

  try {
    const res = await fetch(apiUrl('/api/graph/synthesize'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        nodes: graphState.nodes.map(n => ({
          id: n.id,
          label: n.label,
          text: n.text,
          voice_id: n.voiceId || null,
          voiceId: n.voiceId || null,
          speed: n.speed || 1.0
        })),
        edges: graphState.edges.map(e => ({
          from_id: e.from || e.from_id,
          to_id: e.to || e.to_id,
          from: e.from || e.from_id,
          to: e.to || e.to_id
        })),
        branches: graphState.branches,
        voicelines: graphState.voicelines,
        pass_through_mode: graphState.passThroughMode,
        global_voice_id: state.selectedVoiceId || '',
        global_speed: getGlobalSpeed()
      })
    });

    const data = await res.json();
    if (!res.ok) {
      let errMsg = '合成发起失败';
      if (typeof data.detail === 'string') {
        errMsg = data.detail;
      } else if (Array.isArray(data.detail)) {
        errMsg = data.detail.map(d => `${d.loc ? d.loc.join('.') : ''}: ${d.msg}`).join('; ');
      }
      throw new Error(errMsg);
    }

    graphState.activeTaskId = data.task_id;
    pollGraphTask(data.task_id);
  } catch (err) {
    graphState.isSynthesizing = false;
    showToast('合成失败：' + err.message, 'danger');
    if (btn) btn.disabled = false;
    if (btnText) btnText.innerText = '批量合成支路';
    if (progressWrap) progressWrap.classList.add('hidden');
  }
}

// 轮询合成进度
function pollGraphTask(taskId) {
  if (graphState.pollTimer) {
    clearInterval(graphState.pollTimer);
    graphState.pollTimer = null;
  }

  const resetGraphUi = (hideProgress = false) => {
    graphState.isSynthesizing = false;
    const progressWrap = document.getElementById('graphProgressWrap');
    const synthBtn = document.getElementById('startGraphSynthBtn');
    const synthBtnText = document.getElementById('startGraphSynthBtnText');
    if (hideProgress && progressWrap) progressWrap.classList.add('hidden');
    if (synthBtn) synthBtn.disabled = false;
    if (synthBtnText) synthBtnText.innerText = '批量合成支路';
  };

  const timer = setInterval(async () => {
    try {
      const res = await fetch(apiUrl(`/api/tasks/${taskId}`));
      if (res.status === 404) {
        clearInterval(timer);
        graphState.pollTimer = null;
        console.warn(`[CGo Voice] 任务 ${taskId} 不存在或服务已重启，停止轮询`);
        resetGraphUi(true);
        return;
      }
      if (!res.ok) return;
      const task = await res.json();

      const progressStep = document.getElementById('graphProgressStep');
      const progressPct = document.getElementById('graphProgressPct');
      const progressFill = document.getElementById('graphProgressFill');

      if (task.step_desc && progressStep) progressStep.innerText = task.step_desc;
      const pct = Math.round((task.progress || 0) * 100);
      if (progressPct) progressPct.innerText = `${pct}%`;
      if (progressFill) progressFill.style.width = `${pct}%`;

      if (task.status === 'completed') {
        clearInterval(timer);
        graphState.pollTimer = null;
        graphState.isSynthesizing = false;
        onGraphSynthesisComplete(task);
      } else if (task.status === 'error') {
        clearInterval(timer);
        graphState.pollTimer = null;
        showToast('合成遇到错误：' + (task.error || '未知异常'), 'danger');
        resetGraphUi(true);
      }
    } catch (e) {
      console.warn('Poll error:', e);
    }
  }, 350);
  graphState.pollTimer = timer;
}

// 合成完成处理
function onGraphSynthesisComplete(task) {
  const btn = document.getElementById('startGraphSynthBtn');
  const btnText = document.getElementById('startGraphSynthBtnText');
  const exportBtn = document.getElementById('exportZipBtn');
  const drawerExportBtn = document.getElementById('drawerExportZipBtn');

  if (btn) btn.disabled = false;
  if (btnText) btnText.innerText = '批量合成支路';
  if (exportBtn) exportBtn.disabled = false;
  if (drawerExportBtn) drawerExportBtn.disabled = false;

  (task.branches || []).forEach(tb => {
    const match = graphState.branches.find(b => b.id === tb.id);
    if (match) {
      match.audio_url = tb.audio_url;
      match.status = tb.status || 'done';
    }
  });

  renderBranchCards();

  if (task.branches && task.branches.length > 0 && task.branches[0].audio_url && task.branches[0].audio_url !== 'null') {
    playBranchAudio(task.branches[0].audio_url, task.branches[0].title);
  }
}

// 播放指定支路音频 (根据支路 ID)
function playBranchById(branchId) {
  const branch = graphState.branches.find(b => b.id === branchId);
  if (!branch) return;
  if (!branch.audio_url || branch.audio_url === 'null' || branch.audio_url === 'undefined') {
    showToast(`轨道 ${branchId} 尚未生成音频，请先点击右上角「批量合成支路」按钮完成推理！`, "warning");
    return;
  }
  loadMasterAudio(branch.audio_url, branch.title);
}
window.playBranchById = playBranchById;

// 播放支路音频
function playBranchAudio(audioUrl, title) {
  if (!audioUrl || audioUrl === 'null' || audioUrl === 'undefined' || !audioUrl.trim()) {
    showToast('该支路尚未合成音频，请先点击「批量合成支路」完成生成！', 'warning');
    return;
  }
  loadMasterAudio(audioUrl, title);
}

// 导出所有支路为 ZIP
function exportGraphZip() {
  if (!graphState.activeTaskId) {
    showToast('请先完成一次批量支路合成！', 'warning');
    return;
  }
  const zipUrl = apiUrl(`/api/graph/export-zip/${graphState.activeTaskId}`);
  const a = document.createElement('a');
  a.href = zipUrl;
  a.download = `cgovoice_branches_${graphState.activeTaskId}.zip`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
}

// ==========================================================================
// 短语表格管理视图 (Phrases Table Tab)
// ==========================================================================

function renderPhrasesTable() {
  const tbody = document.getElementById('phrasesTableBody');
  if (!tbody) return;

  if (graphState.nodes.length === 0) {
    tbody.innerHTML = `<tr><td colspan="5" style="text-align: center; color: var(--text-light); padding: 30px;">暂无短语数据</td></tr>`;
    return;
  }

  tbody.innerHTML = graphState.nodes.map(n => {
    return `
      <tr>
        <td><cgo-badge variant="info">${escapeHtml(n.label)}</cgo-badge></td>
        <td>
          <input type="text" class="cgo-native-input" value="${escapeHtml(n.text)}" 
                 oninput="onTablePhraseTextChange('${n.id}', this.value)">
        </td>
        <td>
          <select class="cgo-native-input" onchange="onPhraseNodeVoiceChange('${n.id}', this.value); renderCanvasNodes();">
            <option value="default" ${!n.voiceId ? 'selected' : ''}>全局音色</option>
            ${state.voices.map(item => `<option value="${item.id}" ${item.id === n.voiceId ? 'selected' : ''}>${escapeHtml(item.name)}</option>`).join('')}
          </select>
        </td>
        <td>
          <cgo-button variant="ghost" size="sm" icon="play" onclick="previewSinglePhrase('${n.id}')">试听</cgo-button>
        </td>
        <td>
          <cgo-button variant="danger" size="sm" icon="delete" onclick="deletePhraseNode('${n.id}')">删除</cgo-button>
        </td>
      </tr>
    `;
  }).join('');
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
    const res = await fetch(apiUrl(`/api/voices/${encodeURIComponent(voiceId)}`), { method: 'DELETE' });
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
    // 优先调用批量清理接口
    let succeeded = false;
    try {
      const res = await fetch(apiUrl('/api/voices/clear'), { method: 'POST' });
      if (res.ok) succeeded = true;
    } catch (_) { }

    // fallback 逐一删除
    if (!succeeded) {
      for (const v of customVoices) {
        await fetch(apiUrl(`/api/voices/${v.id}`), { method: 'DELETE' });
      }
    }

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
    let succeeded = false;
    try {
      const res = await fetch(apiUrl('/api/voices/reset'), { method: 'POST' });
      if (res.ok) succeeded = true;
    } catch (_) { }

    if (!succeeded) {
      const customVoices = (state.voices || []).filter(v => !v.is_preset);
      for (const v of customVoices) {
        await fetch(apiUrl(`/api/voices/${v.id}`), { method: 'DELETE' });
      }
    }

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

function _stopRecordingResources() {
  if (state.animFrameId) {
    cancelAnimationFrame(state.animFrameId);
    state.animFrameId = null;
  }
  if (state.audioContext) {
    state.audioContext.close().catch(() => { });
    state.audioContext = null;
    state.analyser = null;
  }
  if (state.recordStream) {
    state.recordStream.getTracks().forEach(t => t.stop());
    state.recordStream = null;
  }
}

function _startRecordVisualizer(stream) {
  const canvas = document.getElementById('recordVisualizer');
  if (!canvas) return;
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (!AudioCtx) return;

  try {
    const ctx = new AudioCtx();
    const source = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 128;
    source.connect(analyser);
    state.audioContext = ctx;
    state.analyser = analyser;

    const canvasCtx = canvas.getContext('2d');
    const bufferLen = analyser.frequencyBinCount;
    const dataArray = new Uint8Array(bufferLen);

    const draw = () => {
      if (!state.isRecording || !state.analyser) return;
      state.animFrameId = requestAnimationFrame(draw);
      analyser.getByteFrequencyData(dataArray);
      canvasCtx.fillStyle = '#000000';
      canvasCtx.fillRect(0, 0, canvas.width, canvas.height);

      const barWidth = Math.max(2, (canvas.width / bufferLen) * 1.6);
      let x = 0;
      for (let i = 0; i < bufferLen; i++) {
        const barHeight = (dataArray[i] / 255) * canvas.height;
        canvasCtx.fillStyle = '#38bdf8';
        canvasCtx.fillRect(x, canvas.height - barHeight, barWidth - 1, barHeight);
        x += barWidth;
      }
    };
    draw();
  } catch (e) {
    console.warn('Record visualizer init error:', e);
  }
}

async function toggleRecording() {
  const btn = document.getElementById('recordBtn');
  if (!state.isRecording) {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      state.recordStream = stream;
      state.mediaRecorder = new MediaRecorder(stream);
      state.audioChunks = [];

      state.mediaRecorder.ondataavailable = (e) => {
        if (e.data.size > 0) state.audioChunks.push(e.data);
      };

      state.mediaRecorder.onstop = () => {
        const mimeType = state.mediaRecorder?.mimeType || 'audio/webm';
        const blob = new Blob(state.audioChunks, { type: mimeType });
        _setPreviewAudioBlob(blob);
        _stopRecordingResources();
      };

      state.mediaRecorder.start();
      state.isRecording = true;
      btn.innerText = '停止录音';
      startRecordTimer();
      _startRecordVisualizer(stream);
    } catch (e) {
      _stopRecordingResources();
      showToast('无法访问麦克风：' + e.message, 'danger');
    }
  } else {
    state.isRecording = false;
    stopRecordTimer();
    if (state.mediaRecorder && state.mediaRecorder.state !== 'inactive') {
      state.mediaRecorder.stop();
    } else {
      _stopRecordingResources();
    }
    btn.innerText = '重新录制';
  }
}

function startRecordTimer() {
  state.recordSeconds = 0;
  const timer = document.getElementById('recordTimer');
  if (state.recordTimerInterval) clearInterval(state.recordTimerInterval);
  if (timer) timer.innerText = formatTime(0);
  state.recordTimerInterval = setInterval(() => {
    state.recordSeconds++;
    if (timer) timer.innerText = formatTime(state.recordSeconds);
  }, 1000);
}

function stopRecordTimer() {
  clearInterval(state.recordTimerInterval);
  state.recordTimerInterval = null;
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
    const res = await fetch(apiUrl('/api/transcribe'), { method: 'POST', body: formData });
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
    const res = await fetch(apiUrl('/api/voices'), { method: 'POST', body: formData });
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
    const res = await fetch(apiUrl('/api/synthesize'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text: text,
        voice_id: state.selectedVoiceId,
        speed: getGlobalSpeed(),
        temperature: 1.0,
        split_method: 'cut5'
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

  const timer = setInterval(async () => {
    try {
      const res = await fetch(apiUrl(`/api/tasks/${taskId}`));
      if (res.status === 404) {
        clearInterval(timer);
        state.classicPollTimer = null;
        _setReaderSynthBusy(false);
        console.warn(`[CGo Voice] 任务 ${taskId} 不存在，停止轮询`);
        return;
      }
      if (!res.ok) return;
      const task = await res.json();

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

      if (task.status === 'completed') {
        clearInterval(timer);
        state.classicPollTimer = null;
        _setReaderSynthBusy(false);
        if (task.audio_url && task.audio_url !== 'null' && task.audio_url !== 'undefined') {
          loadMasterAudio(task.audio_url, '长文本朗读母带');
        }
      } else if (task.status === 'error') {
        clearInterval(timer);
        state.classicPollTimer = null;
        _setReaderSynthBusy(false);
        showToast('朗读合成失败：' + (task.error || '未知异常'), 'danger');
      }
    } catch (e) {
      console.warn('Classic poll error:', e);
    }
  }, 400);
  state.classicPollTimer = timer;
}

// ==========================================================================
// 底部常驻 Master 音频播放器
// ==========================================================================

function loadMasterAudio(audioUrl, title) {
  if (!audioUrl || audioUrl === 'null' || audioUrl === 'undefined' || typeof audioUrl !== 'string' || !audioUrl.trim()) {
    console.warn('loadMasterAudio: 忽略无效音频地址', audioUrl);
    return;
  }

  const bar = document.getElementById('masterPlayerBar');
  const audio = document.getElementById('masterAudioElement');
  const titleEl = document.getElementById('masterTrackTitle');
  const dlLink = document.getElementById('downloadAudioLink');

  const resolvedUrl = apiUrl(audioUrl);

  if (bar) bar.classList.remove('hidden');
  if (audio) {
    audio.src = resolvedUrl;
    audio.play().then(() => {
      state.isMasterPlaying = true;
      updateMasterPlayIcon();
    }).catch(e => console.log('Autoplay prevented:', e));
  }
  if (titleEl) titleEl.innerText = title || '音频母带';
  if (dlLink) {
    dlLink.href = resolvedUrl;
    dlLink.download = `${title || 'master'}.wav`;
  }
}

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

// ==========================================================================
// 移动端伴侣模式 (Mobile Companion) & 桌面端协同收件箱
// ==========================================================================
const RECENT_ENDPOINTS_KEY = 'cgo_voice_recent_endpoints';

const mobileState = {
  activeTab: 'capture',
  captureMode: 'clone',
  capturedBlob: null,
  capturePreviewUrl: null,
  isRecording: false,
  mediaRecorder: null,
  audioChunks: [],
  recordStream: null,
  recordTimer: null,
  recordSeconds: 0,
  audioContext: null,
  analyser: null,
  animFrameId: null,
  pathPollTimer: null,
  isSynthesizingPath: false,
  guideMode: 'lan',
  drag: {
    active: false,
    nodeId: null,
    pointerId: null,
    startY: 0
  }
};

function isMobileViewport() {
  return window.matchMedia && window.matchMedia('(max-width: 768px)').matches;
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

function initMobileCompanion() {
  const endpointInput = document.getElementById('mobileEndpointInput');
  if (endpointInput) {
    endpointInput.value = API_BASE || window.location.origin;
    checkMobileMixedContentHint(endpointInput.value);
  }
  const canMic = Boolean(window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  const micTip = document.getElementById('mobileMicFallbackTip');
  if (micTip) micTip.classList.toggle('hidden', canMic);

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
  if (!sel) return;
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

function _stopMobileRecResources() {
  if (mobileState.animFrameId) {
    cancelAnimationFrame(mobileState.animFrameId);
    mobileState.animFrameId = null;
  }
  if (mobileState.audioContext) {
    mobileState.audioContext.close().catch(() => { });
    mobileState.audioContext = null;
    mobileState.analyser = null;
  }
  if (mobileState.recordStream) {
    mobileState.recordStream.getTracks().forEach(t => t.stop());
    mobileState.recordStream = null;
  }
  if (mobileState.recordTimer) {
    clearInterval(mobileState.recordTimer);
    mobileState.recordTimer = null;
  }
}

function _startMobileRecVisualizer(stream) {
  const canvas = document.getElementById('mobileRecordCanvas');
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  if (!canvas || !AudioCtx) return;
  try {
    const ctx = new AudioCtx();
    const src = ctx.createMediaStreamSource(stream);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 64;
    src.connect(analyser);
    mobileState.audioContext = ctx;
    mobileState.analyser = analyser;

    const cctx = canvas.getContext('2d');
    const data = new Uint8Array(analyser.frequencyBinCount);
    const draw = () => {
      if (!mobileState.isRecording || !mobileState.analyser) return;
      mobileState.animFrameId = requestAnimationFrame(draw);
      analyser.getByteFrequencyData(data);
      cctx.fillStyle = '#0b1219';
      cctx.fillRect(0, 0, canvas.width, canvas.height);
      const barW = Math.max(3, canvas.width / data.length);
      for (let i = 0; i < data.length; i++) {
        const h = (data[i] / 255) * canvas.height;
        cctx.fillStyle = '#38bdf8';
        cctx.fillRect(i * barW, canvas.height - h, barW - 2, h);
      }
    };
    draw();
  } catch (e) {
    console.warn('Mobile visualizer error:', e);
  }
}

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

async function toggleMobileRecording() {
  const fab = document.getElementById('mobileRecordBtn');
  const hint = document.getElementById('mobileRecordHint');
  const timerEl = document.getElementById('mobileRecordTimer');

  if (!mobileState.isRecording) {
    if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      document.getElementById('mobileMicFallbackTip')?.classList.remove('hidden');
      showToast('当前非 HTTPS 环境无法网页录音，请点下方「系统录音」', 'warning');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mobileState.recordStream = stream;
      mobileState.mediaRecorder = new MediaRecorder(stream);
      mobileState.audioChunks = [];
      mobileState.mediaRecorder.ondataavailable = (e) => {
        if (e.data && e.data.size > 0) mobileState.audioChunks.push(e.data);
      };
      mobileState.mediaRecorder.onstop = () => {
        const mime = mobileState.mediaRecorder?.mimeType || 'audio/webm';
        const blob = new Blob(mobileState.audioChunks, { type: mime });
        _setMobileCaptureBlob(blob);
        _stopMobileRecResources();
      };
      mobileState.mediaRecorder.start();
      mobileState.isRecording = true;
      mobileState.recordSeconds = 0;
      if (timerEl) timerEl.innerText = '00:00';
      if (fab) fab.classList.add('recording');
      if (hint) hint.innerText = '正在采音中，建议录制 3~10 秒后点击停止';
      mobileState.recordTimer = setInterval(() => {
        mobileState.recordSeconds++;
        if (timerEl) timerEl.innerText = formatTime(mobileState.recordSeconds);
      }, 1000);
      _startMobileRecVisualizer(stream);
    } catch (e) {
      _stopMobileRecResources();
      showToast('麦克风启动失败：' + e.message, 'danger');
    }
  } else {
    mobileState.isRecording = false;
    if (fab) fab.classList.remove('recording');
    if (hint) hint.innerText = '采音已完成，可下方试听或识词后上传';
    if (mobileState.mediaRecorder && mobileState.mediaRecorder.state !== 'inactive') {
      mobileState.mediaRecorder.stop();
    } else {
      _stopMobileRecResources();
    }
  }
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
    const res = await fetch(apiUrl('/api/transcribe'), { method: 'POST', body: fd });
    const data = await res.json();
    if (data.status === 'success' && data.text) {
      if (targetEl) targetEl.value = data.text;
      showToast('台词识别完成', 'success');
    } else {
      showToast(data.error || '未能识别出有效台词', 'warning');
    }
  } catch (e) {
    showToast('识别请求失败：' + e.message, 'danger');
  }
}
window.mobileAutoTranscribe = mobileAutoTranscribe;

// IndexedDB 离线采音暂存队列
const mobileQueueDB = {
  open() {
    return new Promise((resolve, reject) => {
      if (!window.indexedDB) {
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
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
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
          <button type="button" class="mobile-icon-btn" onclick="playQueuedCapture('${item.id}')" aria-label="试听暂存录音">
            <cgo-icon name="play" size="14" aria-hidden="true"></cgo-icon>
          </button>
          <button type="button" class="mobile-icon-btn danger" onclick="deleteQueuedCapture('${item.id}')" aria-label="删除暂存录音">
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
  loadMasterAudio(url, item.title);
}
window.playQueuedCapture = playQueuedCapture;

async function deleteQueuedCapture(id) {
  await mobileQueueDB.remove(id);
  await renderMobileQueue();
}
window.deleteQueuedCapture = deleteQueuedCapture;

async function _uploadCapturePayload(item) {
  const ext = _getBlobExtension(item.blob);
  const fd = new FormData();
  if (item.mode === 'clone') {
    fd.append('name', item.title);
    fd.append('prompt_text', item.text || '欢迎乘坐地铁列车。');
    fd.append('audio_file', item.blob, `clone.${ext}`);
    const res = await fetch(apiUrl('/api/voices'), { method: 'POST', body: fd });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return await res.json();
  } else {
    fd.append('title', item.title);
    fd.append('phrase_label', item.phraseLabel || '');
    fd.append('transcript', item.text || '');
    fd.append('audio_file', item.blob, `take.${ext}`);
    const res = await fetch(apiUrl('/api/mobile/drafts/take'), { method: 'POST', body: fd });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return await res.json();
  }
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

function renderMobilePathTrack() {
  const track = document.getElementById('mobilePathTrack');
  const preview = document.getElementById('mobilePathPreviewText');
  const countBadge = document.getElementById('mobilePathCountBadge');
  if (!track) return;

  const nodes = graphState.nodes || [];
  if (countBadge) countBadge.innerText = `${nodes.length} 段`;
  if (preview) {
    const full = nodes.map(n => (n.text || '').trim()).filter(Boolean).join('');
    preview.innerText = full || '请从上方添加或拖动短语积木组成简易播报路径';
  }

  if (nodes.length === 0) {
    track.innerHTML = '<div class="mobile-empty-note">当前路径为空，可输入短语或点击上方常用积木快速拼装</div>';
    return;
  }

  track.innerHTML = nodes.map((n, idx) => `
    <div class="mobile-path-block" data-node-id="${escapeHtml(n.id)}" data-idx="${idx}">
      <div class="mobile-drag-handle" role="button" tabindex="0" aria-label="按住上下拖动排序第 ${idx + 1} 段">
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
            <button type="button" class="mobile-icon-btn" onclick="previewSinglePhrase('${n.id}')" aria-label="试听该段">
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
    handle.addEventListener('pointerdown', (e) => {
      const card = handle.closest('.mobile-path-block');
      if (!card) return;
      e.preventDefault();
      const nodeId = card.getAttribute('data-node-id');
      mobileState.drag.active = true;
      mobileState.drag.nodeId = nodeId;
      mobileState.drag.pointerId = e.pointerId;
      card.classList.add('is-dragging');
      try {
        handle.setPointerCapture(e.pointerId);
      } catch (_) { }

      const onMove = (ev) => {
        if (!mobileState.drag.active) return;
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

      const onUp = () => {
        if (!mobileState.drag.active) return;
        mobileState.drag.active = false;
        handle.removeEventListener('pointermove', onMove);
        handle.removeEventListener('pointerup', onUp);
        handle.removeEventListener('pointercancel', onUp);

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

      handle.addEventListener('pointermove', onMove);
      handle.addEventListener('pointerup', onUp);
      handle.addEventListener('pointercancel', onUp);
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
    speed: 1.0,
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
  const preview = document.getElementById('mobilePathPreviewText');
  if (preview) {
    const full = (graphState.nodes || []).map(n => (n.text || '').trim()).filter(Boolean).join('');
    preview.innerText = full || '请从上方添加或拖动短语积木组成简易播报路径';
  }
}
window.updateMobilePathNodeText = updateMobilePathNodeText;

function removeMobilePathNode(nodeId) {
  graphState.nodes = (graphState.nodes || []).filter(n => n.id !== nodeId);
  _syncLinearPathEdges();
  _refreshGraphAfterMobileEdit();
}
window.removeMobilePathNode = removeMobilePathNode;

function loadMobileDemoPath() {
  resetGraphInteractionState();
  graphState.nodes = [
    { id: 'mp_1', label: 'P1', text: '欢迎乘坐北京地铁大兴机场线。', voiceId: null, speed: 1.0, x: 60, y: 180 },
    { id: 'mp_2', label: 'P2', text: '下一站，草桥。', voiceId: null, speed: 1.0, x: 340, y: 180 },
    { id: 'mp_3', label: 'P3', text: '请从左侧车门下车，携带好随身物品。', voiceId: null, speed: 1.0, x: 620, y: 180 }
  ];
  _syncLinearPathEdges();
  _refreshGraphAfterMobileEdit();
  showToast('已载入移动端单线地铁示例路径', 'success');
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

  const edges = [];
  for (let i = 0; i < activeNodes.length - 1; i++) {
    edges.push({ from_id: activeNodes[i].id, to_id: activeNodes[i + 1].id, from: activeNodes[i].id, to: activeNodes[i + 1].id });
  }
  const branchIds = activeNodes.map(n => n.id);
  const branchLabels = activeNodes.map(n => n.label || n.id);

  try {
    const res = await fetch(apiUrl('/api/graph/synthesize'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        nodes: activeNodes.map(n => ({ id: n.id, label: n.label, text: n.text, voice_id: n.voiceId || null, speed: n.speed || 1.0 })),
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
    mobileState.pathPollTimer = setInterval(async () => {
      try {
        const pollRes = await fetch(apiUrl(`/api/tasks/${data.task_id}`));
        if (!pollRes.ok) return;
        const task = await pollRes.json();
        if (task.status === 'completed') {
          clearInterval(mobileState.pathPollTimer);
          mobileState.pathPollTimer = null;
          mobileState.isSynthesizingPath = false;
          if (btn) btn.disabled = false;
          const b = task.branches && task.branches[0];
          if (b && b.audio_url) {
            loadMasterAudio(b.audio_url, '移动端简易路径');
            showToast('路径合成完成', 'success');
          }
        } else if (task.status === 'error') {
          clearInterval(mobileState.pathPollTimer);
          mobileState.pathPollTimer = null;
          mobileState.isSynthesizingPath = false;
          if (btn) btn.disabled = false;
          showToast('合成失败：' + (task.error || '未知错误'), 'danger');
        }
      } catch (_) { }
    }, 450);
  } catch (e) {
    mobileState.isSynthesizingPath = false;
    if (btn) btn.disabled = false;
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
    speed: typeof n.speed === 'number' ? n.speed : 1.0,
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
    const res = await fetch(apiUrl('/api/mobile/drafts/path'), {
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
      const endpointLabel = API_BASE || window.location.origin;
      metaBody.innerHTML = `
        <p>当前未连接到算力计算机（尝试地址：<code>${escapeHtml(endpointLabel)}</code>）。请参照下方配对指南在电脑端启动服务后重连。</p>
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

async function connectMobileEndpoint(customUrl = null) {
  const input = document.getElementById('mobileEndpointInput');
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
    input.value = API_BASE || window.location.origin;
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
    <button type="button" class="mobile-recent-chip" onclick="connectMobileEndpoint('${escapeHtml(u)}')">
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
          <button type="button" class="nav-btn" onclick="copyText('${escapeHtml(u)}', '已复制手机访问地址')">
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
        <button type="button" class="nav-btn" onclick="copyText('./start.sh --lan', '已复制 macOS/Linux 启动命令')">
          <cgo-icon name="copy" size="12" aria-hidden="true"></cgo-icon> 复制
        </button>
      </div>
      <div class="desktop-sync-url-row">
        <code>start.bat --lan</code>
        <button type="button" class="nav-btn" onclick="copyText('start.bat --lan', '已复制 Windows 启动命令')">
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
    const res = await fetch(apiUrl('/api/mobile/drafts'));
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
      return `
        <div class="desktop-inbox-item">
          <div class="desktop-inbox-item-top">
            <div class="desktop-inbox-item-meta">
              <cgo-badge variant="${isPath ? 'info' : 'warning'}">${isPath ? '路径草稿' : '补录干声'}</cgo-badge>
              <strong>${escapeHtml(d.title || '未命名')}</strong>
            </div>
            <div class="desktop-inbox-item-actions">
              ${isPath ? `
                <button type="button" class="nav-btn" onclick="importMobilePathDraft('${escapeHtml(d.id)}')">
                  <cgo-icon name="upload" size="13" aria-hidden="true"></cgo-icon> 载入画布
                </button>
              ` : `
                <button type="button" class="nav-btn" onclick="loadMasterAudio('${escapeHtml(d.audio_url)}', '${escapeHtml(d.title || '补录干声')}')">
                  <cgo-icon name="play" size="13" aria-hidden="true"></cgo-icon> 试听
                </button>
                <a class="nav-btn" href="${apiUrl(d.audio_url)}" download="${escapeHtml(d.audio_filename || 'take.wav')}">
                  <cgo-icon name="download" size="13" aria-hidden="true"></cgo-icon> 下载
                </a>
              `}
              <button type="button" class="nav-btn" onclick="deleteMobileDraft('${escapeHtml(d.id)}')">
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
    const res = await fetch(apiUrl(`/api/mobile/drafts/${encodeURIComponent(draftId)}`), { method: 'DELETE' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    await refreshDesktopMobileInbox(false);
    showToast('已删除该条协同记录', 'info');
  } catch (e) {
    showToast('删除失败：' + e.message, 'danger');
  }
}
window.deleteMobileDraft = deleteMobileDraft;
