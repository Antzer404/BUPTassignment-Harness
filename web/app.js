/* ==========================================================================
 * MiniWorkBuddy · 前端应用（原生 ES2020，无框架、无构建、无外部依赖）
 *
 * 结构：
 *   1. 常量与兜底数据      2. 运行时状态            3. 基础工具（转义/格式化/图标）
 *   4. API 封装与错误       5. Toast / 无障碍播报    6. 数据加载（health/skills/samples/sessions）
 *   7. 输入区渲染与交互     8. 会话列表              9. 任务状态模型与事件归约
 *  10. 消息流与任务卡渲染  11. 产物面板与预览        12. 确认弹窗 / 预览放大弹窗
 *  13. SSE 订阅与断线恢复  14. 会话切换与恢复        15. 任务动作（发送/取消/确认）
 *  16. 事件绑定与初始化
 *
 * 约定：
 *   - 所有动态内容进入 HTML 前一律经过 esc()；URL 中的 id 用 encodeURIComponent。
 *   - SSE 事件信封 {seq,type,task_id,session_id,ts,data}；按 seq 去重，重连带 after=lastSeq。
 *   - 终态事件后关闭 EventSource，并刷新会话详情与产物列表。
 * ========================================================================== */
(() => {
  'use strict';

  /* ======================================================================
   * 1. 常量与兜底数据
   * ====================================================================== */

  const TOOL_META = {
    list_files: { label: '读取文件列表', icon: 'i-folder' },
    read_file: { label: '读取文件', icon: 'i-file-text' },
    write_file: { label: '写入文件', icon: 'i-file-plus' },
    delete_file: { label: '删除文件', icon: 'i-trash' },
    analyze_data: { label: '分析数据', icon: 'i-chart' },
    generate_outline: { label: '生成大纲', icon: 'i-list' },
    draft_slides: { label: '撰写幻灯片', icon: 'i-layout' },
    revise_deck: { label: '修订内容', icon: 'i-edit' },
    review_deck: { label: '内容审校', icon: 'i-eye' },
    render_pptx: { label: '渲染 PPTX', icon: 'i-presentation' },
    render_preview: { label: '生成网页预览', icon: 'i-monitor' },
    validate_deck: { label: '校验成品', icon: 'i-shield' },
    confirm_action: { label: '等待确认', icon: 'i-shield-alert' },
    finalize: { label: '整理结果', icon: 'i-check' },
  };

  const KIND_META = {
    pptx: { group: 'pptx', groupLabel: 'PPT 成品', label: 'PPTX 成品', icon: 'i-presentation', order: 1 },
    preview: { group: 'preview', groupLabel: '网页预览', label: '网页预览', icon: 'i-monitor', order: 2 },
    outline: { group: 'outline', groupLabel: '大纲', label: '内容大纲', icon: 'i-list', order: 3 },
    notes: { group: 'notes', groupLabel: '备注', label: '演讲备注', icon: 'i-edit', order: 4 },
    deck: { group: 'deck', groupLabel: '结构 JSON', label: '幻灯片结构', icon: 'i-braces', order: 5 },
    file: { group: 'file', groupLabel: '其他文件', label: '文件', icon: 'i-file-text', order: 6 },
  };

  const STATUS_META = {
    queued: { label: '排队中', cls: 'is-queued' },
    running: { label: '执行中', cls: 'is-running' },
    completed: { label: '已完成', cls: 'is-completed' },
    failed: { label: '失败', cls: 'is-failed' },
    cancelled: { label: '已取消', cls: 'is-cancelled' },
  };

  const TERMINAL_EVENTS = new Set(['task.completed', 'task.failed', 'task.cancelled']);
  const TERMINAL_STATUSES = new Set(['completed', 'failed', 'cancelled']);
  const LIVE_STATUSES = new Set(['queued', 'running']);
  const MAX_ATTEMPTS = 3;
  const MAX_INPUT_LEN = 2000;

  /** 内置风格兜底：与 skills/<id>/skill.json 保持一致；/api/skills 成功后覆盖。 */
  const SKILL_FALLBACK = [
    {
      id: 'business-blue', name: '商务蓝',
      description: '稳重、专业的商务汇报风格：深蓝封面、蓝色主强调、圆角卡片与角标装饰。',
      example_prompt: '帮我做一份 2026 年第三季度新能源汽车市场分析汇报，10 页左右，用商务风。',
      default_slide_count: 10, theme: { colors: { primary: '#1D4ED8', accent: '#0EA5E9' } },
    },
    {
      id: 'academic-ink', name: '学术墨绿',
      description: '纸感米白底、墨绿主色与宋体标题，克制严谨，适合课程答辩与研究汇报。',
      example_prompt: '帮我做一份关于大学生 AI 工具使用调研的课程答辩 PPT，12 页，学术风格。',
      default_slide_count: 12, theme: { colors: { primary: '#14532D', accent: '#B45309' } },
    },
    {
      id: 'minimal-ink', name: '极简墨白',
      description: '白底黑字、大面积留白与朱红点缀，安静克制，适合观点分享与个人演讲。',
      example_prompt: '帮我做一份 8 页的「如何用 AI 高效学习」主题分享，极简风格，观点鲜明。',
      default_slide_count: 8, theme: { colors: { primary: '#141414', accent: '#C2410C' } },
    },
    {
      id: 'tech-night', name: '科技夜',
      description: '深色背景、青色霓虹强调与点阵装饰，对比强烈，适合产品发布与技术分享。',
      example_prompt: '帮我做一份 10 页的 AI 学习助手产品路演，科技夜风格，要有数据和对比。',
      default_slide_count: 10, theme: { colors: { primary: '#22D3EE', accent: '#A78BFA' } },
    },
    {
      id: 'vibrant-orange', name: '活力橙',
      description: '暖橙主色、深棕封面与柔和色块，轻快有亲和力，适合活动策划与创意提案。',
      example_prompt: '帮我做一份 9 页的校园 AI 学习互助计划活动策划，活力橙风格，要有时间安排和预算。',
      default_slide_count: 9, theme: { colors: { primary: '#EA580C', accent: '#F59E0B' } },
    },
  ];

  /** 内置示例素材兜底：与 data/samples/manifest.json 保持一致；/api/samples 成功后覆盖。 */
  const SAMPLE_FALLBACK = [
    {
      id: 'ev_sales_q3', name: '2026Q3 新能源汽车销量明细', kind: 'csv', file: '新能源汽车销量_2026Q3.csv',
      description: '6 个品牌 × 华东/华南/华北/西南 4 个区域 × 2026 年 7-9 月，共 72 行；含销量(辆)、同比增长(%)、均价(万元)。',
      suggested_skill: 'business-blue', suggested_prompt: '帮我做一份 2026 年第三季度新能源汽车市场分析汇报，10 页左右，用商务风。',
    },
    {
      id: 'ai_survey', name: '大学生 AI 工具使用调研数据', kind: 'xlsx', file: '大学生AI工具使用调研.xlsx',
      description: '452 份有效问卷，5 个工作表：样本概览、使用情况、频次分布、分专业差异、问题与期待。',
      suggested_skill: 'academic-ink', suggested_prompt: '帮我做一份关于大学生 AI 工具使用调研的课程答辩 PPT，12 页，学术风格。',
    },
    {
      id: 'ai_notes', name: 'AI 辅助学习调研笔记', kind: 'md', file: 'AI辅助学习_调研笔记.md',
      description: '访谈与观察笔记：AI 辅助学习的典型用法、误区、访谈摘录与改进建议。',
      suggested_skill: 'minimal-ink', suggested_prompt: '帮我做一份 8 页的「如何用 AI 高效学习」主题分享，极简风格，观点鲜明。',
    },
  ];

  /* ======================================================================
   * 2. 运行时状态（不持久化到 localStorage；会话由后端保存）
   * ====================================================================== */

  const state = {
    health: null,
    healthError: false,
    healthTimer: null,

    skills: [],
    defaultSkillId: 'business-blue',
    samples: [],

    sessions: [],
    sessionsLoaded: false,
    sessionsLoading: false,
    sessionsError: null,

    activeSessionId: null,
    session: null,
    sessionLoading: false,
    sessionError: null,

    taskStates: new Map(), // taskId -> taskState（仅当前会话）
    taskOrder: [],         // 当前会话的任务展示顺序
    collapsedPlans: new Set(),

    selectedSkillId: null,
    selectedSampleIds: new Set(),

    selectedArtifactId: null,
    selectionExplicit: false,
    previewText: new Map(), // artifactId -> {status:'loading'|'loaded'|'error', text?, error?}

    sending: false,
    sendError: null,
    creatingSession: false,

    subscription: null,       // 当前唯一 SSE 订阅
    confirmModal: null,       // {taskId, confirmId}
    confirmReturnFocus: null,
    dismissedConfirm: null,   // {taskId, confirmId}
    previewModalArtifactId: null,
    previewReturnFocus: null,

    tickTimer: null,
    recovering: false,
  };

  /* ======================================================================
   * 3. 基础工具
   * ====================================================================== */

  const $ = (id) => document.getElementById(id);

  const ESC_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  function esc(value) {
    if (value === null || value === undefined) return '';
    return String(value).replace(/[&<>"']/g, (ch) => ESC_MAP[ch]);
  }

  const SAFE_COLOR_RE = /^#[0-9a-fA-F]{3,8}$/;
  function safeColor(value, fallback) {
    return typeof value === 'string' && SAFE_COLOR_RE.test(value.trim()) ? value.trim() : fallback;
  }

  /** 内联 SVG 图标（name 仅来自内部常量，不接受用户输入）。 */
  function icon(name, cls) {
    return `<svg class="icon${cls ? ' ' + cls : ''}" aria-hidden="true"><use href="#${name}"></use></svg>`;
  }

  function toolMeta(tool) {
    const meta = TOOL_META[tool];
    if (meta) return meta;
    return { label: tool ? String(tool) : '工具调用', icon: 'i-tool' };
  }

  function truncateText(text, max) {
    const s = String(text || '').replace(/\s+/g, ' ').trim();
    const limit = max || 42;
    return s.length > limit ? s.slice(0, limit - 1) + '…' : s;
  }

  function shortTaskId(id) {
    const s = String(id || '');
    return s.length > 18 ? s.slice(0, 16) + '…' : s;
  }

  function parseTime(value) {
    if (value === null || value === undefined || value === '') return null;
    if (typeof value === 'number') {
      const ms = value < 1e12 ? value * 1000 : value;
      const d = new Date(ms);
      return isNaN(d.getTime()) ? null : d;
    }
    const d = new Date(value);
    return isNaN(d.getTime()) ? null : d;
  }

  function fmtRelative(value) {
    const d = parseTime(value);
    if (!d) return '';
    const diff = Date.now() - d.getTime();
    if (diff < 45 * 1000) return '刚刚';
    if (diff < 3600 * 1000) return Math.max(1, Math.floor(diff / 60000)) + ' 分钟前';
    if (diff < 86400 * 1000) return Math.floor(diff / 3600000) + ' 小时前';
    if (diff < 7 * 86400 * 1000) return Math.floor(diff / 86400000) + ' 天前';
    return fmtShortDate(d);
  }

  function fmtShortDate(d) {
    const now = new Date();
    const sameYear = d.getFullYear() === now.getFullYear();
    return `${sameYear ? '' : d.getFullYear() + '年'}${d.getMonth() + 1}月${d.getDate()}日`;
  }

  function fmtBytes(value) {
    const n = Number(value);
    if (!isFinite(n) || n < 0) return '';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) {
      const kb = n / 1024;
      return (kb < 10 ? kb.toFixed(1) : Math.round(kb)) + ' KB';
    }
    return (n / 1024 / 1024).toFixed(1) + ' MB';
  }

  function fmtDuration(ms) {
    const n = Number(ms);
    if (!isFinite(n) || n < 0) return '';
    if (n < 1000) return Math.round(n) + ' ms';
    if (n < 60000) {
      const sec = n / 1000;
      return (sec >= 10 ? Math.round(sec) : sec.toFixed(1).replace(/\.0$/, '')) + ' s';
    }
    const m = Math.floor(n / 60000);
    const s = Math.round((n % 60000) / 1000);
    return `${m} 分 ${s} 秒`;
  }

  function fmtClock(seconds) {
    const t = Math.max(0, Math.ceil(seconds));
    const m = Math.floor(t / 60);
    const s = t % 60;
    return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  }

  function isTerminalStatus(status) {
    return TERMINAL_STATUSES.has(status);
  }
  function isLiveStatus(status) {
    return LIVE_STATUSES.has(status);
  }
  function normalizeStatus(status) {
    const s = String(status || '');
    if (s === 'running' || s === 'completed' || s === 'failed' || s === 'cancelled' || s === 'queued') return s;
    return 'queued';
  }
  function toCount(value) {
    if (Array.isArray(value)) return value.length;
    const n = Number(value);
    return Number.isFinite(n) && n > 0 ? n : 0;
  }
  function prefersReducedMotion() {
    try { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch (_) { return false; }
  }
  function scrollBehavior() {
    return prefersReducedMotion() ? 'auto' : 'smooth';
  }

  // 焦点保持：重渲染时按 data-focus-key 还原焦点
  function captureFocusKey() {
    const active = document.activeElement;
    return active && active.getAttribute ? active.getAttribute('data-focus-key') : null;
  }
  function focusSelector(key) {
    return `[data-focus-key="${String(key).replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"]`;
  }
  function restoreFocusKey(key, root) {
    if (!key) return;
    const scope = root || document;
    let target = null;
    try { target = scope.querySelector(focusSelector(key)); } catch (_) { target = null; }
    if (target && !target.disabled && target.isConnected) {
      try { target.focus({ preventScroll: true }); } catch (_) { /* ignore */ }
    }
  }

  function skillMeta(id) {
    if (!id) return null;
    return state.skills.find((s) => s.id === id) || null;
  }
  function skillName(id) {
    const meta = skillMeta(id);
    return meta ? meta.name : (id ? String(id) : '');
  }
  function skillColors(skillOrId) {
    const skill = typeof skillOrId === 'string' ? skillMeta(skillOrId) : skillOrId;
    const colors = (skill && skill.theme && skill.theme.colors) || {};
    const fallback = (SKILL_FALLBACK.find((s) => s.id === (skill && skill.id)) || {}).theme;
    const fb = (fallback && fallback.colors) || {};
    return {
      primary: safeColor(colors.primary, safeColor(fb.primary, '#1D4ED8')),
      accent: safeColor(colors.accent, safeColor(fb.accent, '#0EA5E9')),
    };
  }
  function skillDot(skillOrId) {
    const c = skillColors(skillOrId);
    return `<span class="skill-dot" style="background:linear-gradient(135deg, ${c.primary}, ${c.accent})" aria-hidden="true"></span>`;
  }
  function currentSkillId() {
    if (state.selectedSkillId && skillMeta(state.selectedSkillId)) return state.selectedSkillId;
    if (state.defaultSkillId && skillMeta(state.defaultSkillId)) return state.defaultSkillId;
    return state.skills[0] ? state.skills[0].id : null;
  }
  function currentSkill() {
    const id = currentSkillId();
    return id ? skillMeta(id) : null;
  }

  function sampleById(id) {
    if (!id) return null;
    return state.samples.find((s) => s.id === id) || null;
  }
  function normalizeSkill(raw) {
    const colors = (raw && raw.theme && raw.theme.colors) || {};
    const fb = (SKILL_FALLBACK.find((s) => s.id === raw.id) || {}).theme;
    const fbColors = (fb && fb.colors) || {};
    return {
      id: String((raw && raw.id) || ''),
      name: String((raw && raw.name) || (raw && raw.id) || '未命名风格'),
      description: String((raw && raw.description) || ''),
      tags: Array.isArray(raw && raw.tags) ? raw.tags : [],
      example_prompt: String((raw && raw.example_prompt) || ''),
      default_slide_count: Number(raw && raw.default_slide_count) || 0,
      theme: {
        colors: {
          primary: safeColor(colors.primary, safeColor(fbColors.primary, '#1D4ED8')),
          accent: safeColor(colors.accent, safeColor(fbColors.accent, '#0EA5E9')),
        },
      },
    };
  }
  function normalizeSample(raw) {
    return {
      id: String((raw && raw.id) || ''),
      name: String((raw && raw.name) || (raw && raw.id) || '示例素材'),
      kind: String((raw && raw.kind) || 'file').toLowerCase(),
      file: String((raw && raw.file) || ''),
      description: String((raw && raw.description) || ''),
      suggested_skill: String((raw && raw.suggested_skill) || ''),
      suggested_prompt: String((raw && raw.suggested_prompt) || ''),
    };
  }
  function sampleKindLabel(kind) {
    switch (kind) {
      case 'csv': return 'CSV 数据';
      case 'xlsx': case 'xls': return 'Excel 表格';
      case 'md': return 'Markdown 笔记';
      case 'json': return 'JSON 数据';
      case 'txt': return '文本';
      case 'pdf': return 'PDF 文档';
      default: return kind ? kind.toUpperCase() : '数据文件';
    }
  }
  function sampleIcon(kind) {
    if (kind === 'md' || kind === 'txt' || kind === 'pdf') return 'i-file-text';
    return 'i-database';
  }

  /* ======================================================================
   * 4. API 封装
   * ====================================================================== */

  class ApiError extends Error {
    constructor(message, status, code) {
      super(message);
      this.name = 'ApiError';
      this.status = status;
      this.code = code || 'http_error';
    }
  }

  const API = {
    async request(path, options) {
      const opts = options || {};
      const init = { method: opts.method || 'GET', headers: { Accept: 'application/json', ...opts.headers } };
      if (opts.body !== undefined) {
        init.headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(opts.body);
      }
      let res;
      try {
        res = await fetch(path, init);
      } catch (err) {
        throw new ApiError('无法连接后端服务，请确认后端已启动', 0, 'network_error');
      }
      if (res.status === 204) return null;
      let data = null;
      const ct = res.headers.get('content-type') || '';
      if (ct.indexOf('application/json') !== -1) {
        try { data = await res.json(); } catch (_) { data = null; }
      }
      if (!res.ok) {
        const msg = (data && data.error && data.error.message) || `请求失败（HTTP ${res.status}）`;
        throw new ApiError(msg, res.status, (data && data.error && data.error.code) || 'http_error');
      }
      return data;
    },
    getHealth() { return API.request('/api/health'); },
    getSkills() { return API.request('/api/skills'); },
    getSamples() { return API.request('/api/samples'); },
    getSessions() { return API.request('/api/sessions'); },
    createSession(body) { return API.request('/api/sessions', { method: 'POST', body: body || {} }); },
    getSession(sid) { return API.request(`/api/sessions/${encodeURIComponent(sid)}`); },
    createTask(body) { return API.request('/api/tasks', { method: 'POST', body }); },
    getTask(tid) { return API.request(`/api/tasks/${encodeURIComponent(tid)}`); },
    confirmTask(tid, body) { return API.request(`/api/tasks/${encodeURIComponent(tid)}/confirm`, { method: 'POST', body }); },
    cancelTask(tid) { return API.request(`/api/tasks/${encodeURIComponent(tid)}/cancel`, { method: 'POST', body: {} }); },
  };

  function rawUrl(art) {
    return `/api/artifacts/${encodeURIComponent(art.id)}/raw`;
  }
  function downloadUrl(art) {
    return `/api/artifacts/${encodeURIComponent(art.id)}/download`;
  }

  async function fetchArtifactText(art) {
    let res;
    try {
      res = await fetch(rawUrl(art), { headers: { Accept: 'text/plain, text/markdown, */*' } });
    } catch (_) {
      throw new Error('无法连接后端服务');
    }
    if (!res.ok) {
      let msg = `加载失败（HTTP ${res.status}）`;
      try {
        const data = await res.json();
        if (data && data.error && data.error.message) msg = data.error.message;
      } catch (_) { /* ignore */ }
      throw new Error(msg);
    }
    return res.text();
  }

  /* ======================================================================
   * 5. Toast / 无障碍播报
   * ====================================================================== */

  const TOAST_ICON = { info: 'i-info', success: 'i-check', warn: 'i-alert', error: 'i-alert' };

  function toast(message, type, options) {
    const stack = $('toastStack');
    if (!stack) return;
    const kind = type || 'info';
    const opts = options || {};
    while (stack.children.length >= 4) stack.removeChild(stack.firstElementChild);
    const node = document.createElement('div');
    node.className = `toast is-${kind}`;
    node.setAttribute('role', kind === 'error' ? 'alert' : 'status');
    node.innerHTML = `${icon(TOAST_ICON[kind] || 'i-info', 'toast-icon')}<div class="toast-text"></div><button type="button" class="toast-close" aria-label="关闭提示">${icon('i-x')}</button>`;
    node.querySelector('.toast-text').textContent = String(message || '');
    let removed = false;
    const remove = () => {
      if (removed || !node.isConnected) return;
      removed = true;
      node.classList.add('is-leaving');
      setTimeout(() => { if (node.isConnected) node.remove(); }, 240);
    };
    node.querySelector('.toast-close').addEventListener('click', remove);
    stack.appendChild(node);
    const timeout = opts.timeout != null ? opts.timeout
      : (kind === 'error' ? 6000 : kind === 'warn' ? 5000 : 3800);
    setTimeout(remove, timeout);
  }

  function announce(text) {
    const region = $('liveRegion');
    if (!region) return;
    region.textContent = '';
    setTimeout(() => { region.textContent = String(text || ''); }, 40);
  }

  /* ======================================================================
   * 6. 数据加载
   * ====================================================================== */

  function renderHealth() {
    const pill = $('healthPill');
    const text = $('healthText');
    if (!pill || !text) return;
    pill.classList.remove('is-ok', 'is-warn', 'is-error', 'is-loading');
    const health = state.health;
    if (state.healthError || !health) {
      pill.classList.add('is-error');
      text.textContent = '后端未连接';
      pill.title = '无法连接后端服务，点击重试';

      return;
    }
    const keyOk = health.api_key_configured !== false;
    const llmOk = health.llm_configured !== false;
    $('guideBanner').hidden = health.mode !== 'fake' && keyOk && llmOk;
    if (health.mode === 'fake') {
      pill.classList.add('is-warn');
      text.textContent = '离线演示';
      pill.title = '使用模拟内容，点击查看教程';
    } else if (!keyOk || !llmOk) {
      pill.classList.add('is-warn');
      text.textContent = '未配置 API Key';
      pill.title = '后端已连接，但尚未配置 API Key（或 LLM 未启用），任务可能无法调用模型。点击重新检测。';
    } else {
      pill.classList.add('is-ok');
      text.textContent = `已连接 · ${health.model || '模型就绪'}`;
      pill.title = `后端已连接：${health.model || '未知模型'} · v${health.version || '?'} · 点击重新检测`;
    }
    updateComposer();
  }

  async function loadHealth(options) {
    const opts = options || {};
    const wasError = state.healthError === true;
    const hadOk = !!state.health && !state.healthError;
    try {
      const health = await API.getHealth();
      state.health = health || null;
      state.healthError = !health;
      renderHealth();
      if (wasError && health) scheduleRecovery();
      return health;
    } catch (_) {
      state.health = null;
      state.healthError = true;
      renderHealth();
      if (hadOk && !opts.silent) toast('与后端的连接已断开，请检查后端服务是否仍在运行', 'error', 4500);
      return null;
    }
  }

  function scheduleRecovery() {
    if (state.recovering) return;
    state.recovering = true;
    (async () => {
      try {
        await Promise.allSettled([loadSkills(), loadSamples(), loadSessions({ silent: true })]);
        if (state.activeSessionId && (state.sessionError || !state.session)) {
          await openSession(state.activeSessionId, { force: true, quiet: true });
        }
      } finally {
        state.recovering = false;
      }
    })();
  }

  async function onHealthClick() {
    const health = await loadHealth({ silent: true });
    if (!health) {
      toast('无法连接后端服务，请确认后端已启动', 'error');
      return;
    }
    const ok = health.api_key_configured !== false && health.llm_configured !== false;
    toast(
      `后端已连接 · 模型 ${health.model || '未知'}${ok ? '' : ' · 未配置 API Key'}`,
      ok ? 'success' : 'warn',
      { timeout: 2600 }
    );
  }

  async function loadSkills() {
    try {
      const data = await API.getSkills();
      const list = Array.isArray(data && data.skills) ? data.skills : [];
      if (list.length) {
        state.skills = list.map(normalizeSkill).filter((s) => s.id);
        if (data.default_skill_id) state.defaultSkillId = String(data.default_skill_id);
      }
    } catch (_) { /* 保留内置兜底 */ }
    if (!state.skills.length) state.skills = SKILL_FALLBACK.map(normalizeSkill);
    if (state.selectedSkillId && !skillMeta(state.selectedSkillId)) state.selectedSkillId = null;
    renderSkills();
    renderSkillHint();
  }

  async function loadSamples() {
    try {
      const data = await API.getSamples();
      const list = Array.isArray(data && data.samples) ? data.samples : [];
      if (list.length) state.samples = list.map(normalizeSample).filter((s) => s.id);
    } catch (_) { /* 保留内置兜底 */ }
    if (!state.samples.length) state.samples = SAMPLE_FALLBACK.map(normalizeSample);
    for (const id of Array.from(state.selectedSampleIds)) {
      if (!sampleById(id)) state.selectedSampleIds.delete(id);
    }
    renderSamples();
  }

  async function loadSessions(options) {
    const opts = options || {};
    if (!state.sessionsLoaded) {
      state.sessionsLoading = true;
      renderSessions();
    }
    try {
      const data = await API.getSessions();
      const list = Array.isArray(data && data.sessions) ? data.sessions : [];
      state.sessions = list;
      state.sessionsError = null;
      state.sessionsLoaded = true;
      state.sessionsLoading = false;
      renderSessions();
      return list;
    } catch (err) {
      state.sessionsLoading = false;
      state.sessionsError = (err && err.message) || '会话列表加载失败';
      renderSessions();
      if (!opts.silent && state.sessionsLoaded) toast(state.sessionsError, 'error');
      return null;
    }
  }

  /* ======================================================================
   * 7. 输入区渲染与交互
   * ====================================================================== */

  function autoGrowInput() {
    const input = $('promptInput');
    if (!input) return;
    input.style.height = 'auto';
    const height = Math.min(input.scrollHeight || 28, 190);
    input.style.height = Math.max(height, 28) + 'px';
  }

  function focusInput() {
    const input = $('promptInput');
    if (!input) return;
    try {
      input.focus({ preventScroll: true });
      const len = input.value.length;
      input.setSelectionRange(len, len);
    } catch (_) { /* ignore */ }
  }

  function showComposerError(message) {
    state.sendError = String(message || '');
    const box = $('composerError'), text = $('composerErrorText'), composer = $('composer');
    if (text) text.textContent = state.sendError;
    if (box) box.hidden = !state.sendError;
    if (composer) composer.classList.toggle('has-error', !!state.sendError);
  }
  function clearComposerError() {
    if (!state.sendError) {
      const box = $('composerError');
      if (box && !box.hidden) box.hidden = true;
      return;
    }
    state.sendError = null;
    const box = $('composerError'), composer = $('composer');
    if (box) box.hidden = true;
    if (composer) composer.classList.remove('has-error');
  }

  function currentRunningTask() {
    for (let i = state.taskOrder.length - 1; i >= 0; i -= 1) {
      const ts = state.taskStates.get(state.taskOrder[i]);
      if (ts && isLiveStatus(ts.status) && !ts.finishedHandled) return ts;
    }
    for (const ts of state.taskStates.values()) {
      if (ts && isLiveStatus(ts.status) && !ts.finishedHandled) return ts;
    }
    return null;
  }

  function updateMaterialCount() {
    const names = new Set((state.session?.files || []).map(f => f.name));
    for (const id of state.selectedSampleIds) names.add(sampleById(id)?.file || id);
    $('chooseMaterial').textContent = names.size ? '素材 · ' + names.size : '素材';
  }

  function updateComposer() {
    updateMaterialCount();
    const input = $('promptInput');
    const sendBtn = $('sendBtn');
    const label = $('sendLabel');
    const runHint = $('runHint');
    if (!input || !sendBtn) return;
    const running = currentRunningTask();
    const sending = !!state.sending;
    const hasText = !!(input.value || '').trim();
    const blocked = state.sessionLoading || !!state.sessionError;
    const canSend = hasText && !running && !sending && !blocked;
    sendBtn.disabled = !canSend;
    sendBtn.classList.toggle('is-loading', sending);
    sendBtn.setAttribute('aria-busy', sending ? 'true' : 'false');
    if (label) label.textContent = sending ? '提交中…' : state.health?.mode === 'fake' ? '离线试做' : '生成 PPT';
    if (runHint) {
      if (sending) {
        runHint.hidden = false;
        runHint.textContent = '正在提交任务…';
      } else if (running) {
        runHint.hidden = false;
        runHint.textContent = running.cancelRequested ? '正在取消当前任务…' : '当前任务执行中，请稍候或取消';
      } else if (blocked) {
        runHint.hidden = true;
        runHint.textContent = '';
      } else {
        runHint.hidden = true;
        runHint.textContent = '';
      }
    }
  }

  function renderSkills() {
    const list = $('skillList');
    if (!list) return;
    const focusKey = captureFocusKey();
    const current = state.selectedSkillId;
    list.innerHTML = state.skills.map((s) => {
      const sel = s.id === current;
      const c = skillColors(s);
      return `<button type="button" class="skill-card${sel ? ' is-selected' : ''}" data-action="select-skill" data-skill-id="${esc(s.id)}" data-focus-key="skill-${esc(s.id)}" aria-pressed="${sel}" title="${esc(s.name + (s.description ? '：' + s.description : ''))}">
        <span class="skill-dot" style="background:linear-gradient(135deg, ${c.primary}, ${c.accent})" aria-hidden="true"></span>
        <span class="skill-text"><span class="skill-name">${esc(s.name)}</span><span class="skill-desc">${esc(s.description || '')}</span></span>
      </button>`;
    }).join('');
    restoreFocusKey(focusKey, list);
  }

  function renderSkillHint() {
    const skill = currentSkill();
    $('chooseStyle').textContent = state.selectedSkillId ? '风格 · ' + skill.name : '风格';
    $('chooseStyle').title = skill?.name || '自动匹配';
    $('autoStyle').setAttribute('aria-pressed', String(!state.selectedSkillId));
    $('removePack').hidden = !state.selectedSkillId?.startsWith('user-');
    $('exportPack').disabled = !state.selectedSkillId;
    $('skillHint').hidden = !state.selectedSkillId;
    const text = $('skillHintText');
    const btn = $('btnFillExample');
    const hint = $('skillHint');
    if (!skill) {
      if (text) text.textContent = '选择一种风格，生成结果会应用对应主题。';
      if (btn) btn.hidden = true;
      return;
    }
    if (text) {
      text.textContent = skill.example_prompt
        ? `示例提示：${skill.example_prompt}`
        : (skill.description || '选择一种风格，生成结果会应用对应主题。');
    }
    if (btn) btn.hidden = !skill.example_prompt;
    if (hint) hint.title = skill.description || '';
  }

  function selectSkill(id) {
    if (!skillMeta(id)) return;
    if (state.selectedSkillId === id) return;
    state.selectedSkillId = id;
    // Keep DOM identity, keyboard focus and horizontal scroll during selection.
    for (const card of document.querySelectorAll('#skillList [data-skill-id]')) {
      const selected = card.dataset.skillId === id;
      card.classList.toggle('is-selected', selected);
      card.setAttribute('aria-pressed', String(selected));
    }
    renderSkillHint();
  }

  function fillExample(skillId) {
    if (skillId && skillMeta(skillId)) {
      state.selectedSkillId = skillId;
      renderSkills();
      renderSkillHint();
    }
    const skill = currentSkill();
    if (!skill || !skill.example_prompt) {
      toast('当前风格暂无示例提示词，请直接输入你的任务', 'info', 2400);
      return;
    }
    const input = $('promptInput');
    if (!input) return;
    input.value = skill.example_prompt;
    autoGrowInput();
    clearComposerError();
    updateComposer();
    focusInput();
    announce('已填入示例提示词');
  }

  function applyPromptCard(card) {
    const prompt = card.getAttribute('data-prompt') || '';
    if (!prompt) return;
    const skillId = card.getAttribute('data-skill') || '';
    const sampleId = card.getAttribute('data-sample') || '';
    const input = $('promptInput');
    if (!input) return;
    input.value = prompt;
    autoGrowInput();
    clearComposerError();
    if (skillId && skillMeta(skillId)) state.selectedSkillId = skillId;
    state.selectedSampleIds.clear();
    let picked = sampleId ? sampleById(sampleId) : null;
    if (!picked && skillId) picked = state.samples.find((s) => s.suggested_skill === skillId) || null;
    if (picked) state.selectedSampleIds.add(picked.id);
    renderSkills();
    renderSkillHint();
    renderSamples();
    updateComposer();
    focusInput();
    announce('已填入示例提示词');
  }

  function renderSamples() {
    const emptyGrid = $('emptySamples');
    if (!emptyGrid) return;
    const focusKey = captureFocusKey();
    const samples = state.samples;
    const section = emptyGrid.closest('.sample-section');
    if (section) section.hidden = samples.length === 0;

    emptyGrid.innerHTML = samples.map((s) => {
      const sel = state.selectedSampleIds.has(s.id);
      return `<button type="button" class="sample-card${sel ? ' is-selected' : ''}" data-action="toggle-sample" data-sample-id="${esc(s.id)}" data-focus-key="sample-empty-${esc(s.id)}" aria-pressed="${sel}" title="${esc((s.description || '') + (s.file ? ' · ' + s.file : ''))}">
        <span class="sample-icon" aria-hidden="true">${icon(sampleIcon(s.kind))}</span>
        <span class="sample-main">
          <span class="sample-name">${esc(s.name)}</span>
          <span class="sample-desc">${esc(s.description || '')}</span>
          <span class="sample-kind">${esc(sampleKindLabel(s.kind))}${s.file ? ' · ' + esc(s.file) : ''}</span>
        </span>
        <span class="sample-check" aria-hidden="true">${icon('i-check')}</span>
      </button>`;
    }).join('');

    const composerSamples = $('composerSamples');
    const chips = $('sampleChips');
    if (composerSamples) composerSamples.hidden = samples.length === 0;
    if (chips) {
      chips.innerHTML = samples.map((s) => {
        const sel = state.selectedSampleIds.has(s.id);
        return `<button type="button" class="sample-chip${sel ? ' is-selected' : ''}" data-action="toggle-sample" data-sample-id="${esc(s.id)}" data-focus-key="sample-chip-${esc(s.id)}" aria-pressed="${sel}" title="${esc((s.description || '') + (s.file ? '\n' + s.file : ''))}">${icon(sel ? 'i-check' : sampleIcon(s.kind))}<span class="chip-name">${esc(s.name)}</span></button>`;
      }).join('');
    }

    const selected = samples.filter((s) => state.selectedSampleIds.has(s.id));
    const hint = $('emptySampleHint');
    const hintText = $('emptySampleHintText');
    if (hint) {
      hint.hidden = selected.length === 0;
      if (selected.length && hintText) {
        hintText.textContent = `已选 ${selected.length} 个素材：${selected.map((s) => s.name).join('、')}。将附带数据文件，Agent 会先读取 / 分析后再规划内容。`;
      }
    }
    updateMaterialCount();
    const composerHint = $('composerSampleHint');
    if (composerHint) composerHint.hidden = selected.length === 0;

    restoreFocusKey(focusKey, document);
  }

  function toggleSample(id) {
    if (!sampleById(id)) return;
    if (state.selectedSampleIds.has(id)) state.selectedSampleIds.delete(id);
    else state.selectedSampleIds.add(id);
    renderSamples();
  }

  /* ======================================================================
   * 8. 会话列表
   * ====================================================================== */

  function renderSessionItem(s) {
    const active = s.id === state.activeSessionId;
    const ts = s.latest_task_id ? state.taskStates.get(s.latest_task_id) : null;
    const running = !!(ts && isLiveStatus(ts.status) && !ts.finishedHandled);
    const title = s.title || s.deck_title || '新会话';
    const meta = [];
    if (running) meta.push('<span class="si-running">执行中</span>');
    if (Number(s.artifact_count) > 0) meta.push(`<span class="si-chip">${icon('i-panel')}${esc(String(s.artifact_count))} 产物</span>`);
    if (Number(s.version) > 0) meta.push(`<span class="si-chip">${icon('i-layers')}v${esc(String(s.version))}</span>`);
    if (s.last_mode === 'fake') meta.push('<span class="si-chip">试做</span>');
    const time = s.updated_at || s.created_at;
    if (time) meta.push(`<span data-rel-time="${esc(time)}">${esc(fmtRelative(time))}</span>`);
    return `<button type="button" class="session-item${active ? ' is-active' : ''}" data-action="open-session" data-session-id="${esc(s.id)}" data-focus-key="session-${esc(s.id)}" aria-current="${active ? 'true' : 'false'}" title="${esc(title)}">
      <span class="si-title">${esc(title)}</span>
      <span class="si-meta">${meta.join('<span class="dot-sep"></span>')}</span>
    </button>`;
  }

  let folder = 'active';
  function chooseFolder(value) {
    folder = value;
    document.querySelectorAll('[data-folder]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.folder === value)));
    renderSessions();
  }
  function manageSession(id) {
    const item = state.sessions.find(s => s.id === id);
    if (!item) return;
    const dlg = document.createElement('dialog');
    dlg.className = 'ym-dialog session-dialog';
    dlg.innerHTML = `<form method="dialog"><button class="btn btn-ghost">关闭</button></form>
      <h2>管理会话</h2><p></p><div class="ym-actions"></div>`;
    dlg.querySelector('p').textContent = item.title;
    const choices = folder === 'trash' ? [['active','恢复'],['purge','永久删除']] :
      [folder === 'active' ? ['archived','归档'] : ['active','取消归档'], ['trash','移入回收站']];
    for (const [target,label] of choices) {
      const button = document.createElement('button');
      button.className = 'btn btn-soft';
      button.textContent = label;
      if (['trash','purge'].includes(target)) button.classList.add('ym-danger');
      button.onclick = async () => {
        const purge = target === 'purge';
        if (purge && !confirm('永久删除此会话及其全部素材、历史版本和成品？此操作无法撤销。')) return;
        button.disabled = true;
        try {
          await API.request('/api/sessions/' + encodeURIComponent(id), purge ?
            {method:'DELETE',headers:{'X-Confirm-Delete':id}} : {method:'PATCH',body:{folder:target}});
          dlg.close();
          if (state.activeSessionId === id) goHome();
          await loadSessions({silent:true});
          toast(label+'成功','success');
        } catch (error) { dlg.querySelector('p').textContent = error.message; button.disabled = false; }
      };
      dlg.querySelector('.ym-actions').append(button);
    }
    dlg.onclose = () => dlg.remove();
    dlg.onkeydown = e => e.stopPropagation();
    document.body.append(dlg);
    dlg.showModal();
  }

  function renderSessions() {
    const list = $('sessionList');
    if (!list) return;
    const focusKey = captureFocusKey();
    const countEl = $('sessionCount');
    const visible = state.sessions.filter(s => (s.folder || 'active') === folder);
    if (countEl) countEl.textContent = String(visible.length);
    let html = '';
    if (state.sessionsLoading) {
      html = Array.from({ length: 4 }).map(() => '<div class="session-skeleton" aria-hidden="true"><div class="sk-line w70"></div><div class="sk-line short"></div></div>').join('');
    } else if (state.sessionsError && !state.sessions.length) {
      html = `<div class="side-empty">${icon('i-alert')}<strong>会话列表加载失败</strong><p>${esc(state.sessionsError)}</p><button type="button" class="btn btn-soft btn-sm" data-action="retry-sessions">${icon('i-refresh')}重试</button></div>`;
    } else if (!visible.length && folder !== 'active') {
      html = '<div class="side-empty">这里还没有会话</div>';
    } else if (!visible.length) {
      html = `<div class="side-empty">${icon('i-chat')}<strong>还没有会话</strong><p>点击「新建会话」开始，<br>或直接在右侧输入一句话。</p><button type="button" class="btn btn-soft btn-sm" data-action="new-session">${icon('i-plus')}新建会话</button></div>`;
    } else {
      html = visible.map(s => `<div class="session-row">${renderSessionItem(s)}
        <button class="icon-btn" data-action="manage" data-session-id="${esc(s.id)}" aria-label="管理会话 ${esc(s.title)}">•••</button></div>`).join('');
    }
    list.innerHTML = html;
    restoreFocusKey(focusKey, list);
  }

  /* ======================================================================
   * 9. 任务状态模型与事件归约
   * ====================================================================== */

  function createEmptyTaskState(task, meta) {
    const m = meta || {};
    return {
      id: task.id,
      sessionId: task.session_id || state.activeSessionId || null,
      instruction: task.instruction || '',
      status: normalizeStatus(task.status),
      skillId: task.skill_id || null,
      createdAt: task.created_at || null,
      startedAt: task.started_at || null,
      finishedAt: task.finished_at || null,
      plan: null,
      items: [],
      artifacts: [],
      summary: null,
      error: null,
      errorCode: null,
      validation: null,
      review: null,
      confirm: null,
      lastSeq: 0,
      durationMs: null,
      slideCount: null,
      replans: 0,
      repairRounds: 0,
      currentRepairRound: 0,
      cancelRequested: false,
      finishedHandled: false,
      loadError: null,
      loaded: false,
      live: false,
      local: !!m.local,
      meta: {
        sampleNames: Array.isArray(m.sampleNames) ? m.sampleNames.slice() : [],
        sampleIds: Array.isArray(m.sampleIds) ? m.sampleIds.slice() : [],
        requestSkillId: m.requestSkillId || null,
      },
    };
  }

  function makeStepItem(def, index, extra) {
    const ex = extra || {};
    return {
      type: 'step',
      id: def.id,
      index: index || 0,
      title: def.title || toolMeta(def.tool).label,
      tool: def.tool || '',
      purpose: def.purpose || '',
      args: def.args || {},
      status: 'pending',
      attempts: 0,
      attempt: 0,
      repair: !!ex.repair,
      round: ex.round || null,
      durationMs: null,
      summary: null,
      error: null,
      artifacts: [],
    };
  }

  function findStepItem(tstate, stepId) {
    if (!stepId || !tstate || !Array.isArray(tstate.items)) return null;
    for (let i = tstate.items.length - 1; i >= 0; i -= 1) {
      const it = tstate.items[i];
      if (it && it.type === 'step' && it.id === stepId) return it;
    }
    return null;
  }

  function nextStepIndex(tstate) {
    let max = 0;
    for (const it of (tstate.items || [])) {
      if (it && it.type === 'step') max = Math.max(max, Number(it.index) || 0);
    }
    return max + 1;
  }

  function mapRuntimeStatus(rt) {
    if (!rt) return 'pending';
    const s = rt.status;
    if (s === 'done' || s === 'failed' || s === 'skipped') return s;
    return 'pending';
  }

  /** 由任务快照（GET /api/tasks/{tid}）重建时间线。 */
  function itemsFromSnapshot(task) {
    const items = [];
    const planSteps = Array.isArray(task && task.plan && task.plan.steps) ? task.plan.steps : [];
    const runtimeSteps = Array.isArray(task && task.steps) ? task.steps : [];
    const planIds = new Set(planSteps.map((s) => s && s.id).filter(Boolean));
    const runtimeById = new Map();
    for (const r of runtimeSteps) if (r && r.id) runtimeById.set(r.id, r);
    // 不在 plan 里的运行时步骤：多为重规划新增步骤或修复轮步骤
    const extras = runtimeSteps.filter((r) => r && r.id && !planIds.has(r.id));
    const hasExtras = extras.length > 0;

    let index = 0;
    const pushStep = (def, rt, extra) => {
      index += 1;
      const item = makeStepItem({
        id: def.id,
        title: (rt && rt.title) || def.title,
        tool: (rt && rt.tool) || def.tool,
        purpose: def.purpose || '',
        args: def.args || {},
      }, index, extra);
      if (rt) {
        item.status = mapRuntimeStatus(rt);
        item.summary = rt.summary || null;
        item.error = rt.error || null;
        item.durationMs = rt.duration_ms != null ? rt.duration_ms : null;
        item.attempts = Number(rt.attempts) || 0;
        item.attempt = item.attempts;
        item.repair = !!rt.repair || !!item.repair;
        item.artifacts = Array.isArray(rt.artifacts) ? rt.artifacts.slice() : [];
      }
      items.push(item);
      return item;
    };

    let repairOpen = false;
    let roundCounter = 0;
    const pushRepairRow = (round) => {
      items.push({
        type: 'replan', kind: 'repair', round,
        reason: '根据校验 / 审校反馈自动修复问题，并重新生成成品。',
        failedStepId: null,
      });
    };

    for (const def of planSteps) {
      if (!def || !def.id) continue;
      const rt = runtimeById.get(def.id);
      // 存在重规划新增步骤时，未执行的原计划步骤视为已被替换
      if (!rt && hasExtras) continue;
      if (rt && rt.repair) {
        if (!repairOpen) {
          roundCounter += 1;
          repairOpen = true;
          pushRepairRow(roundCounter);
        }
        pushStep(def, rt, { repair: true, round: roundCounter });
      } else {
        repairOpen = false;
        pushStep(def, rt);
      }
    }

    for (const rt of extras) {
      if (rt.repair) {
        if (!repairOpen) {
          roundCounter += 1;
          repairOpen = true;
          pushRepairRow(roundCounter);
        }
        pushStep(rt, rt, { repair: true, round: roundCounter });
      } else {
        repairOpen = false;
        items.push({
          type: 'replan', kind: 'replan', round: null,
          reason: '执行过程中计划发生了调整，已替换后续步骤。',
          failedStepId: null,
        });
        pushStep(rt, rt);
      }
    }
    return items;
  }

  function confirmFromPayload(c) {
    const raw = c || {};
    return {
      confirmId: raw.confirm_id || raw.confirmId || '',
      tool: raw.tool || '',
      title: raw.title || '确认操作',
      message: raw.message || '',
      detail: raw.detail || '',
      expiresAt: raw.expires_at || null,
      timeoutSeconds: raw.timeout_seconds != null ? raw.timeout_seconds : null,
      submitted: null,
      approved: undefined,
      resolved: false,
      reason: null,
    };
  }

  function computeDuration(ts) {
    if (ts && ts.durationMs != null) return ts.durationMs;
    if (ts && ts.finishedAt) {
      const a = parseTime(ts.createdAt);
      const b = parseTime(ts.finishedAt);
      if (a && b) return Math.max(0, b.getTime() - a.getTime());
    }
    return null;
  }

  function finalizeItems(ts) {
    if (!ts || !isTerminalStatus(ts.status)) return;
    for (const it of (ts.items || [])) {
      if (!it || it.type !== 'step') continue;
      if (it.status === 'pending') it.status = 'unexecuted';
      else if (it.status === 'running' || it.status === 'retrying') {
        it.status = ts.status === 'completed' ? 'done' : (ts.status === 'cancelled' ? 'skipped' : 'failed');
      }
    }
  }

  function taskStateFromSnapshot(task, meta) {
    const ts = createEmptyTaskState(task, meta);
    ts.loaded = true;
    ts.loadError = null;
    ts.status = normalizeStatus(task.status);
    ts.plan = task.plan || null;
    ts.instruction = task.instruction || ts.instruction;
    ts.skillId = task.skill_id || (task.plan && task.plan.skill_id) || ts.skillId;
    ts.startedAt = task.started_at || null;
    ts.finishedAt = task.finished_at || null;
    ts.lastSeq = Number(task.last_seq) || 0;
    ts.summary = task.summary || null;
    ts.error = task.error || null;
    ts.errorCode = task.error_code || null;
    ts.validation = task.validation || null;
    ts.review = task.review || null;
    ts.slideCount = task.plan && task.plan.slide_count != null ? Number(task.plan.slide_count) : null;
    ts.replans = toCount(task.replans);
    ts.repairRounds = toCount(task.repair_rounds);
    ts.durationMs = task.duration_ms != null ? Number(task.duration_ms) : null;
    if (ts.durationMs == null && isTerminalStatus(ts.status)) ts.durationMs = computeDuration(ts);
    ts.items = itemsFromSnapshot(task);
    // 汇总产物：任务级产物 ∪ 步骤级产物
    const artMap = new Map();
    const addArt = (a) => { if (a && a.id && !artMap.has(a.id)) artMap.set(a.id, a); };
    (Array.isArray(task.artifacts) ? task.artifacts : []).forEach(addArt);
    for (const step of (Array.isArray(task.steps) ? task.steps : [])) {
      if (step && Array.isArray(step.artifacts)) step.artifacts.forEach(addArt);
    }
    ts.artifacts = Array.from(artMap.values());
    if (task.confirm && (task.confirm.confirm_id || task.confirm.confirmId)) ts.confirm = confirmFromPayload(task.confirm);
    const repairRows = (ts.items || []).filter((i) => i.type === 'replan' && i.kind === 'repair').map((i) => Number(i.round) || 0);
    if (repairRows.length) ts.repairRounds = Math.max(ts.repairRounds, Math.max.apply(null, repairRows));
    const replanRows = (ts.items || []).filter((i) => i.type === 'replan' && i.kind === 'replan').length;
    ts.replans = Math.max(ts.replans, replanRows);
    ts.live = isLiveStatus(ts.status);
    if (isTerminalStatus(ts.status)) finalizeItems(ts);
    return ts;
  }

  /** 应用任务快照（SSE 兜底 / 恢复 / 轮询）。保留已提交的确认等本地状态。 */
  function applySnapshot(snap, options) {
    const opts = options || {};
    if (!snap || !snap.id) return null;
    const existing = state.taskStates.get(snap.id) || null;
    const snapSeq = Number(snap.last_seq) || 0;

    // 已有终态事件，但快照滞后（仍为运行中）：保留终态
    if (existing && isTerminalStatus(existing.status) && !isTerminalStatus(normalizeStatus(snap.status))) {
      if (Array.isArray(snap.artifacts)) mergeTaskArtifacts(existing, snap.artifacts);
      return existing;
    }
    // 事件流已领先于快照：保留更完整的实时执行状态
    if (existing && existing.loaded && existing.lastSeq > snapSeq && isLiveStatus(existing.status)) {
      if (isTerminalStatus(normalizeStatus(snap.status))) {
        existing.status = normalizeStatus(snap.status);
        existing.finishedAt = snap.finished_at || existing.finishedAt;
        existing.summary = snap.summary || existing.summary;
        existing.error = snap.error || existing.error;
        existing.validation = snap.validation || existing.validation;
        existing.review = snap.review || existing.review;
        existing.durationMs = snap.duration_ms != null ? Number(snap.duration_ms) : computeDuration(existing);
        finalizeItems(existing);
        existing.live = false;
      }
      if (Array.isArray(snap.artifacts)) mergeTaskArtifacts(existing, snap.artifacts);
      return existing;
    }

    const prevConfirm = existing ? existing.confirm : null;
    const prevMeta = existing ? existing.meta : {};
    const ts = taskStateFromSnapshot(snap, prevMeta);
    ts.local = !!(existing && existing.local);
    ts.cancelRequested = !!(existing && existing.cancelRequested && isLiveStatus(ts.status));
    ts.finishedHandled = false;
    ts.live = opts.live != null ? !!opts.live : isLiveStatus(ts.status);

    // 确认状态继承
    if (ts.confirm && prevConfirm && prevConfirm.confirmId === ts.confirm.confirmId && !prevConfirm.resolved) {
      if (prevConfirm.submitted) {
        ts.confirm.submitted = prevConfirm.submitted;
        ts.confirm.approved = prevConfirm.approved;
      }
    } else if (!ts.confirm && prevConfirm) {
      if (prevConfirm.resolved) {
        ts.confirm = prevConfirm; // 保留已解决记录用于内联展示
      } else {
        // 快照里已无待确认项，但本地尚未收到 confirm.resolved：按已处理收尾
        ts.confirm = {
          ...prevConfirm,
          resolved: true,
          approved: prevConfirm.submitted ? !!prevConfirm.approved : false,
          reason: prevConfirm.submitted ? 'user' : (ts.status === 'cancelled' ? 'cancelled' : 'timeout'),
          submitted: null,
        };
      }
    }

    state.taskStates.set(ts.id, ts);
    if (!state.taskOrder.includes(ts.id)) state.taskOrder.push(ts.id);
    if (state.session && state.session.id === ts.sessionId) mergeTaskArtifacts(ts, ts.artifacts);
    return ts;
  }

  function mergeArtifactLists(base, incoming) {
    const out = Array.isArray(base) ? base.slice() : [];
    if (!Array.isArray(incoming)) return out;
    for (const a of incoming) {
      if (a && a.id && !out.some((x) => x && x.id === a.id)) out.push(a);
    }
    return out;
  }

  /**
   * 会话级产物去重规则：与后端 executor 的 SINGLETON_ARTIFACT_KINDS 保持一致。
   * 同一 kind 只保留最新一份；普通文件按路径覆盖；旧的 artifact 仍留在任务历史里，
   * 供时间线步骤回顾（点击时由 resolveArtifact 映射到当前产物）。
   */
  const SESSION_SINGLETON_KINDS = new Set(['pptx', 'preview', 'deck', 'outline', 'notes']);

  function upsertSessionArtifact(sess, a) {
    if (!sess || !a || !a.id) return false;
    if (!Array.isArray(sess.artifacts)) sess.artifacts = [];
    const before = sess.artifacts.map((x) => (x && x.id) || '').join(',');
    const sameAs = (x) => {
      if (!x || !x.id || x.id === a.id) return false;
      if (SESSION_SINGLETON_KINDS.has(a.kind)) return x.kind === a.kind;
      if (a.kind === 'file' && x.kind === 'file' && x.path && a.path) return x.path === a.path;
      return false;
    };
    const next = sess.artifacts.filter((x) => x && x.id && x.id !== a.id && !sameAs(x));
    next.push(a);
    sess.artifacts = next;
    return next.map((x) => (x && x.id) || '').join(',') !== before;
  }

  function mergeTaskArtifacts(tstate, list) {
    if (!tstate || !Array.isArray(list)) return false;
    let changed = false;
    if (!Array.isArray(tstate.artifacts)) tstate.artifacts = [];
    for (const a of list) {
      if (!a || !a.id) continue;
      if (!tstate.artifacts.some((x) => x && x.id === a.id)) {
        tstate.artifacts.push(a);
        changed = true;
      }
      const sess = state.session;
      if (sess && sess.id === tstate.sessionId) {
        if (upsertSessionArtifact(sess, a)) changed = true;
      }
    }
    return changed;
  }

  /**
   * 事件归约：把单条 SSE 事件应用到任务状态。返回 {changed, terminal, duplicate}。
   * 仅修改 tstate（以及通过 mergeTaskArtifacts 合并会话产物），不做 DOM 副作用。
   */
  function applyEvent(tstate, ev) {
    if (!tstate || !ev || typeof ev !== 'object') return { changed: false, terminal: false, duplicate: false };
    const seq = Number(ev.seq);
    if (Number.isFinite(seq)) {
      if (seq <= tstate.lastSeq) return { changed: false, terminal: false, duplicate: true };
      tstate.lastSeq = seq;
    }
    const type = ev.type;
    const data = ev.data || {};
    let changed = true;

    switch (type) {
      case 'task.created': {
        if (data.instruction) tstate.instruction = data.instruction;
        if (data.skill_id) tstate.skillId = data.skill_id;
        if (data.session_id) tstate.sessionId = data.session_id;
        break;
      }
      case 'plan.created': {
        tstate.plan = {
          intent: data.intent || '',
          title: data.title || '',
          topic: data.topic || '',
          summary: data.summary || '',
          skill_id: data.skill_id || tstate.skillId || '',
          slide_count: data.slide_count != null ? Number(data.slide_count) : null,
          steps: Array.isArray(data.steps) ? data.steps : [],
        };
        if (data.skill_id) tstate.skillId = data.skill_id;
        if (data.slide_count != null) tstate.slideCount = Number(data.slide_count);
        tstate.items = tstate.plan.steps.map((s, i) => makeStepItem(s, i + 1));
        tstate.startedAt = tstate.startedAt || ev.ts || null;
        tstate.currentRepairRound = 0;
        if (isLiveStatus(tstate.status)) tstate.status = 'running';
        break;
      }
      case 'plan.replanned': {
        const isRepair = Number(data.round) > 0;
        const round = isRepair ? Number(data.round) : null;
        const reason = data.reason || (isRepair ? '根据校验 / 审校反馈自动修复问题，并重新生成成品。' : '执行过程中计划发生调整');
        // 重规划替换尚未执行的旧步骤
        tstate.items = (tstate.items || []).filter((it) => !(it && it.type === 'step' && it.status === 'pending'));
        tstate.items.push({
          type: 'replan',
          kind: isRepair ? 'repair' : 'replan',
          round,
          reason,
          failedStepId: data.failed_step_id || null,
        });
        if (isRepair) {
          tstate.repairRounds = Math.max(Number(tstate.repairRounds) || 0, round);
          tstate.currentRepairRound = round;
        } else {
          tstate.currentRepairRound = 0;
          tstate.replans = Math.max(Number(tstate.replans) || 0, 0) + 1;
        }
        const newSteps = Array.isArray(data.steps) ? data.steps : [];
        for (const s of newSteps) {
          if (!s || !s.id) continue;
          const existing = findStepItem(tstate, s.id);
          if (existing) {
            if (s.title) existing.title = s.title;
            if (s.tool) existing.tool = s.tool;
            if (s.purpose) existing.purpose = s.purpose;
            if (s.args && typeof s.args === 'object') existing.args = s.args;
            if (isRepair) { existing.repair = true; existing.round = round; }
          } else {
            tstate.items.push(makeStepItem(s, nextStepIndex(tstate), {
              repair: isRepair,
              round: isRepair ? round : null,
            }));
          }
        }
        break;
      }
      case 'step.started': {
        let item = findStepItem(tstate, data.step_id);
        const isRepair = !!data.repair;
        if (!item) {
          const round = isRepair ? (tstate.currentRepairRound || ((Number(tstate.repairRounds) || 0) + 1)) : null;
          if (isRepair) {
            const hasRow = (tstate.items || []).some((it) => it && it.type === 'replan' && it.kind === 'repair' && it.round === round);
            if (!hasRow) {
              tstate.items.push({
                type: 'replan', kind: 'repair', round,
                reason: '根据校验 / 审校反馈自动修复问题，并重新生成成品。',
                failedStepId: null,
              });
            }
            tstate.repairRounds = Math.max(Number(tstate.repairRounds) || 0, round);
            tstate.currentRepairRound = round;
          } else {
            tstate.items.push({
              type: 'replan', kind: 'replan', round: null,
              reason: '执行过程中计划发生调整，已加入新的步骤。',
              failedStepId: null,
            });
            tstate.currentRepairRound = 0;
          }
          item = makeStepItem({
            id: data.step_id || `step_${(tstate.items || []).length + 1}`,
            title: data.title,
            tool: data.tool,
            purpose: data.purpose || '',
            args: data.args || {},
          }, nextStepIndex(tstate), { repair: isRepair, round: isRepair ? round : null });
          tstate.items.push(item);
        }
        if (data.tool) item.tool = data.tool;
        if (data.title) item.title = data.title;
        if (data.purpose) item.purpose = data.purpose;
        if (data.args && typeof data.args === 'object') item.args = data.args;
        if (data.repair != null) item.repair = !!data.repair;
        if (isRepair && item.round == null) item.round = tstate.currentRepairRound || 1;
        const attempt = Number(data.attempt) || 1;
        item.attempt = attempt;
        item.attempts = Math.max(Number(item.attempts) || 0, attempt);
        item.status = 'running';
        item.startedAt = ev.ts || null;
        break;
      }
      case 'step.retry': {
        const item = findStepItem(tstate, data.step_id);
        if (item) {
          item.status = 'retrying';
          item.error = data.error || item.error || '执行失败，准备重试';
          const n = Number(data.attempt) || 0;
          if (n > 0) {
            item.attempts = Math.max(Number(item.attempts) || 1, n);
            item.attempt = Math.max(Number(item.attempt) || 1, n);
          }
          if (data.delay_ms != null) item.retryDelayMs = data.delay_ms;
        }
        break;
      }
      case 'step.finished': {
        const item = findStepItem(tstate, data.step_id);
        if (item) {
          if (data.title) item.title = data.title;
          if (data.tool) item.tool = data.tool;
          const st = data.status === 'done' || data.status === 'failed' || data.status === 'skipped'
            ? data.status
            : (data.error ? 'failed' : 'done');
          item.status = st;
          if (data.summary != null) item.summary = data.summary;
          if (data.duration_ms != null) item.durationMs = data.duration_ms;
          if (data.attempts != null) {
            item.attempts = Number(data.attempts) || item.attempts;
            item.attempt = item.attempts;
          }
          if (data.repair != null) item.repair = !!data.repair;
          item.error = data.error || null;
          if (Array.isArray(data.artifacts)) {
            item.artifacts = mergeArtifactLists(item.artifacts || [], data.artifacts);
            mergeTaskArtifacts(tstate, data.artifacts);
          }
        } else if (Array.isArray(data.artifacts)) {
          mergeTaskArtifacts(tstate, data.artifacts);
        }
        break;
      }
      case 'confirm.required': {
        tstate.confirm = {
          confirmId: data.confirm_id || '',
          tool: data.tool || '',
          title: data.title || '确认操作',
          message: data.message || '',
          detail: data.detail || '',
          expiresAt: data.expires_at || null,
          timeoutSeconds: data.timeout_seconds != null ? data.timeout_seconds : null,
          submitted: null,
          approved: undefined,
          resolved: false,
          reason: null,
        };
        break;
      }
      case 'confirm.resolved': {
        const c = tstate.confirm;
        if (c && c.confirmId === data.confirm_id) {
          c.resolved = true;
          c.approved = !!data.approved;
          c.reason = data.reason || 'user';
          c.submitted = null;
        } else if (!c) {
          tstate.confirm = {
            confirmId: data.confirm_id || '',
            tool: data.tool || '',
            title: '确认操作',
            message: '',
            detail: '',
            expiresAt: null,
            timeoutSeconds: null,
            submitted: null,
            approved: !!data.approved,
            resolved: true,
            reason: data.reason || 'user',
          };
        }
        break;
      }
      case 'artifact.created': {
        if (data.artifact) mergeTaskArtifacts(tstate, [data.artifact]);
        break;
      }
      case 'session.updated': {
        applySessionUpdate(data);
        break;
      }
      case 'task.completed': {
        tstate.status = 'completed';
        tstate.finishedAt = ev.ts || tstate.finishedAt || new Date().toISOString();
        tstate.summary = data.summary || tstate.summary;
        tstate.validation = data.validation || tstate.validation;
        tstate.review = data.review || tstate.review;
        if (data.slide_count != null) tstate.slideCount = Number(data.slide_count);
        if (data.duration_ms != null) tstate.durationMs = Number(data.duration_ms);
        else tstate.durationMs = computeDuration(tstate);
        const repairs = toCount(data.repairs != null ? data.repairs : data.repair_rounds);
        if (repairs) tstate.repairRounds = Math.max(Number(tstate.repairRounds) || 0, repairs);
        const replans = toCount(data.replans);
        if (replans) tstate.replans = Math.max(Number(tstate.replans) || 0, replans);
        tstate.error = null;
        tstate.cancelRequested = false;
        if (Array.isArray(data.artifacts)) mergeTaskArtifacts(tstate, data.artifacts);
        break;
      }
      case 'task.failed': {
        tstate.status = 'failed';
        tstate.finishedAt = ev.ts || tstate.finishedAt || new Date().toISOString();
        tstate.error = data.error || '任务执行失败';
        tstate.errorCode = data.error_code || null;
        if (data.duration_ms != null) tstate.durationMs = Number(data.duration_ms);
        else tstate.durationMs = computeDuration(tstate);
        const replans = toCount(data.replans);
        if (replans) tstate.replans = Math.max(Number(tstate.replans) || 0, replans);
        tstate.cancelRequested = false;
        if (Array.isArray(data.artifacts)) mergeTaskArtifacts(tstate, data.artifacts);
        break;
      }
      case 'task.cancelled': {
        tstate.status = 'cancelled';
        tstate.finishedAt = ev.ts || tstate.finishedAt || new Date().toISOString();
        if (data.duration_ms != null) tstate.durationMs = Number(data.duration_ms);
        else tstate.durationMs = computeDuration(tstate);
        const replans = toCount(data.replans);
        if (replans) tstate.replans = Math.max(Number(tstate.replans) || 0, replans);
        tstate.cancelRequested = false;
        tstate.error = null;
        if (Array.isArray(data.artifacts)) mergeTaskArtifacts(tstate, data.artifacts);
        break;
      }
      default: {
        changed = false;
        break;
      }
    }
    return { changed, terminal: TERMINAL_EVENTS.has(type), duplicate: false };
  }

  function applySessionUpdate(data) {
    if (!data) return;
    const sid = data.session_id || data.id || null;
    const sess = state.session;
    if (sess && (!sid || sess.id === sid)) {
      if (data.title) sess.title = data.title;
      if (data.deck_title) sess.deck_title = data.deck_title;
      if (data.version != null) sess.version = data.version;
      if (data.latest_task_id) sess.latest_task_id = data.latest_task_id;
      if (data.artifact_count != null) sess.artifact_count = data.artifact_count;
    }
    const item = state.sessions.find((s) => s.id === sid);
    if (item) {
      if (data.title) item.title = data.title;
      if (data.deck_title) item.deck_title = data.deck_title;
      if (data.version != null) item.version = data.version;
      if (data.latest_task_id) item.latest_task_id = data.latest_task_id;
      if (data.artifact_count != null) item.artifact_count = data.artifact_count;
      item.updated_at = new Date().toISOString();
    }
  }

  /* ======================================================================
   * 10. 消息流与任务卡渲染
   * ====================================================================== */

  function hasSessionContent() {
    const sess = state.session;
    if (!sess) return state.taskStates.size > 0;
    return (Array.isArray(sess.messages) && sess.messages.length > 0)
      || (Array.isArray(sess.tasks) && sess.tasks.length > 0)
      || state.taskStates.size > 0
      || state.taskOrder.length > 0;
  }

  function computeMainView() {
    const loading = !!state.sessionLoading;
    const error = !loading && !!state.sessionError;
    const active = !!state.activeSessionId;
    const hasContent = hasSessionContent();
    const showEmpty = !loading && !error && (!active || !state.session || !hasContent);
    const showStream = !loading && !error && active && !!state.session && hasContent;
    return { loading, error, showEmpty, showStream };
  }

  function updateMainVisibility() {
    const view = computeMainView();
    const empty = $('emptyState'), stream = $('messageStream');
    const loading = $('mainLoading'), error = $('mainError');
    if (empty) empty.hidden = !view.showEmpty;
    if (stream) stream.hidden = !view.showStream;
    if (loading) loading.hidden = !view.loading;
    if (error) error.hidden = !view.error;
    if (view.error) {
      const text = $('mainErrorText');
      if (text) text.textContent = state.sessionError || '会话加载失败';
    }
    // 页面标题随会话标题变化
    const title = state.session && (state.session.title || state.session.deck_title);
    document.title = (title ? truncateText(title, 28) + ' · ' : '') + '页鸣';
  }

  function scrollToBottom(smooth) {
    const el = $('chatScroll');
    if (!el) return;
    requestAnimationFrame(() => {
      // 注意：.chat-scroll 上有 CSS scroll-behavior:smooth，behavior:'auto' 会被当成平滑动画，
      // 动画未结束时若遇到 scrollTop 还原（如终态后 refreshActiveSession 的渲染）会被打断并停在旧位置。
      // 因此非平滑场景显式使用 'instant'。
      if (smooth && !prefersReducedMotion()) {
        try {
          el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
          return;
        } catch (_) { /* fall through to instant */ }
      }
      try {
        el.scrollTo({ top: el.scrollHeight, behavior: 'instant' });
      } catch (_) {
        el.scrollTop = el.scrollHeight;
      }
      // 若同一帧内后续渲染又撑高了内容，再补一次（幂等）
      if (el.scrollHeight - el.scrollTop - el.clientHeight > 2) {
        try { el.scrollTo({ top: el.scrollHeight, behavior: 'instant' }); } catch (_) { el.scrollTop = el.scrollHeight; }
      }
    });
  }

  function renderMessages(options) {
    const opts = options || {};
    const scroll = opts.scroll || 'auto';
    const scrollEl = $('chatScroll');
    const stream = $('messageStream');
    if (!scrollEl || !stream) return;
    const prevTop = scrollEl.scrollTop;
    const nearBottom = scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight < 160;
    const focusKey = captureFocusKey();
    const view = computeMainView();
    stream.innerHTML = view.showStream ? buildMessagesHTML() : '';
    updateMainVisibility();
    if (focusKey && view.showStream) restoreFocusKey(focusKey, stream);
    if (view.showEmpty) {
      if (scroll === 'bottom') scrollEl.scrollTo({ top: 0, behavior: 'instant' });
      return;
    }
    if (scroll === 'bottom') scrollToBottom(false);
    else if (scroll === 'none') {
      // 保持滚动位置：同样要避开 CSS 平滑滚动，否则旧位置会被动画延迟应用
      try { scrollEl.scrollTo({ top: prevTop, behavior: 'instant' }); } catch (_) { scrollEl.scrollTop = prevTop; }
    }
    else if (nearBottom) scrollToBottom(false);
  }

  function renderUserMessage(message, tstate) {
    const content = (message && message.content) || (tstate && tstate.instruction) || '';
    const skillId = (tstate && tstate.skillId) || (message && message.skill_id) || null;
    const name = skillId ? skillName(skillId) : '';
    const sampleNames = (tstate && tstate.meta && Array.isArray(tstate.meta.sampleNames)) ? tstate.meta.sampleNames : [];
    const time = (message && message.at) || (tstate && tstate.createdAt) || null;
    const tags = [];
    if (name) {
      tags.push(`<span class="meta-tag" title="PPT 风格">${skillDot(skillId)}${esc(name)}</span>`);
    }
    if (sampleNames.length) {
      tags.push(`<span class="meta-tag" title="随任务附带的示例素材">${icon('i-database')}${esc(sampleNames.join('、'))}</span>`);
    }
    if (time) {
      tags.push(`<span class="meta-time" data-rel-time="${esc(time)}">${esc(fmtRelative(time))}</span>`);
    }
    return `<div class="msg user">
      <div class="user-bubble">${esc(content)}</div>
      ${tags.length ? `<div class="user-meta">${tags.join('')}</div>` : ''}
    </div>`;
  }

  function statusInfo(tstate) {
    if (tstate.cancelRequested && isLiveStatus(tstate.status)) return { label: '正在取消…', cls: 'is-warn' };
    const meta = STATUS_META[tstate.status];
    if (meta) return meta;
    return { label: tstate.status || '处理中', cls: 'is-queued' };
  }

  function buildMessagesHTML() {
    const sess = state.session;
    const messages = sess && Array.isArray(sess.messages) ? sess.messages : [];
    const out = [];
    const rendered = new Set();
    for (const m of messages) {
      if (!m || m.role !== 'user') continue;
      const ts = m.task_id ? state.taskStates.get(m.task_id) : null;
      out.push(renderUserMessage(m, ts));
      if (ts) {
        out.push(renderTaskCard(ts));
        rendered.add(ts.id);
      }
    }
    const ordered = state.taskOrder.slice();
    for (const id of state.taskStates.keys()) {
      if (!ordered.includes(id)) ordered.push(id);
    }
    for (const id of ordered) {
      if (rendered.has(id)) continue;
      const ts = state.taskStates.get(id);
      if (!ts) continue;
      out.push(renderUserMessage({ role: 'user', content: ts.instruction || '（未记录任务描述）', at: ts.createdAt, task_id: ts.id }, ts));
      out.push(renderTaskCard(ts));
      rendered.add(id);
    }
    return out.join('');
  }

  function renderTaskCard(ts) {
    const live = isLiveStatus(ts.status) && !ts.finishedHandled;
    const st = statusInfo(ts);
    const plan = ts.plan;
    const title = (plan && plan.title) || truncateText(ts.instruction || '演示文稿任务', 46);
    const skillId = (plan && plan.skill_id) || ts.skillId;
    const skill = skillId ? skillName(skillId) : '';
    const created = ts.createdAt;
    const showBody = !(ts.loadError && !ts.loaded);
    const hasPlanPanel = !!plan || live;

    const parts = [];
    parts.push(`<div class="task-card${live ? ' is-running' : ''}${ts.status === 'failed' ? ' is-failed' : ''}" data-task-card="${esc(ts.id)}">`);
    if (live) parts.push('<div class="task-progress" aria-hidden="true"></div>');

    // 头部
    parts.push(`<div class="task-head">
      <div class="task-head-main">
        <div class="task-avatar" aria-hidden="true">${icon('i-spark')}</div>
        <div class="task-title-wrap">
          <div class="task-title">${esc(title)}</div>
          <div class="task-meta">
            ${skill ? `<span class="meta-item" title="PPT 风格">${skillDot(skillId)}${esc(skill)}</span>` : ''}
            ${plan && plan.slide_count ? `<span class="meta-item">${icon('i-layers')}${esc(String(plan.slide_count))} 页</span>` : ''}
            ${created ? `<span class="meta-item">${icon('i-clock')}<span data-rel-time="${esc(created)}">${esc(fmtRelative(created))}</span></span>` : ''}
            <span class="task-id" title="任务 ID：${esc(ts.id)}">${esc(shortTaskId(ts.id))}</span>
          </div>
        </div>
      </div>
      <div class="task-head-right">
        <span class="status-badge ${st.cls}" role="status">${esc(st.label)}</span>
        ${live ? `<button type="button" class="btn-cancel" data-action="cancel-task" data-task-id="${esc(ts.id)}" data-focus-key="cancel-${esc(ts.id)}" ${ts.cancelRequested ? 'disabled' : ''} title="${ts.cancelRequested ? '正在请求取消任务' : '取消当前任务'}">${icon(ts.cancelRequested ? 'i-clock' : 'i-stop')}${ts.cancelRequested ? '正在取消…' : '取消任务'}</button>` : ''}
      </div>
    </div>`);

    if (ts.loadError) parts.push(renderTaskInlineError(ts));

    if (showBody) {
      if (hasPlanPanel) parts.push(renderPlanPanel(ts));
      if (ts.confirm) parts.push(renderConfirmInline(ts));
      if (isTerminalStatus(ts.status)) parts.push(renderResult(ts));
    }
    parts.push('</div>');
    return parts.join('');
  }

  function renderTaskInlineError(ts) {
    return `<div class="task-inline-error" role="alert">
      ${icon('i-alert')}
      <span>${esc(ts.loadError || '任务详情加载失败')}</span>
      <button type="button" class="btn btn-outline" data-action="reload-task" data-task-id="${esc(ts.id)}" data-focus-key="reload-${esc(ts.id)}">${icon('i-refresh')}重新加载</button>
    </div>`;
  }

  function renderPlanPanel(ts) {
    const plan = ts.plan;
    const collapsed = state.collapsedPlans.has(ts.id);
    const steps = (ts.items || []).filter((it) => it && it.type === 'step');
    const stepCount = steps.length;
    const skillId = (plan && plan.skill_id) || ts.skillId;
    const skill = skillId ? skillName(skillId) : '—';
    const pages = plan && plan.slide_count ? `${plan.slide_count} 页` : '—';
    const intentMap = { create: '新建演示文稿', revise: '修订现有演示文稿' };
    const intentLabel = plan ? (intentMap[plan.intent] || plan.intent || '—') : '—';
    const subParts = [];
    if (plan && plan.title) subParts.push(plan.title);
    if (plan || skillId) subParts.push(skill);
    if (plan && plan.slide_count) subParts.push(pages);
    const sub = plan ? subParts.join(' · ') : 'Agent 正在分析需求，规划执行步骤…';
    const titleText = plan ? '执行计划' : '正在规划执行步骤';
    const countBadge = stepCount ? `<span class="plan-count">${stepCount} 步</span>` : '';
    const bodyId = `plan-body-${esc(ts.id)}`;
    const fieldsHtml = plan ? `
      <div class="plan-fields">
        <div class="pf-item"><span class="pf-label">任务意图</span><span class="pf-value">${esc(intentLabel)}</span></div>
        <div class="pf-item"><span class="pf-label">PPT 标题</span><span class="pf-value">${esc(plan.title || '—')}</span></div>
        <div class="pf-item pf-wide"><span class="pf-label">意图摘要</span><span class="pf-value">${esc(plan.summary || '—')}</span></div>
        <div class="pf-item"><span class="pf-label">应用风格</span><span class="pf-value">${esc(skill)}</span></div>
        <div class="pf-item"><span class="pf-label">预计页数</span><span class="pf-value">${esc(pages)}</span></div>
      </div>` : '<div class="plan-empty">正在分析需求并生成执行计划…</div>';
    const timelineHtml = renderTimeline(ts);
    return `<div class="plan-panel">
      <button type="button" class="plan-head" data-action="toggle-plan" data-task-id="${esc(ts.id)}" data-focus-key="toggle-plan-${esc(ts.id)}" aria-expanded="${collapsed ? 'false' : 'true'}" aria-controls="${bodyId}">
        <span class="plan-icon" aria-hidden="true">${plan ? icon('i-target') : '<span class="mini-spin"></span>'}</span>
        <span class="plan-head-main">
          <span class="plan-head-title">${titleText}${countBadge}</span>
          <span class="plan-head-sub">${esc(sub)}</span>
        </span>
        ${icon('i-chevron-down', 'plan-chevron')}
      </button>
      <div class="plan-body" id="${bodyId}" ${collapsed ? 'hidden' : ''}>
        ${fieldsHtml}
        ${timelineHtml}
      </div>
    </div>`;
  }

  function renderTimeline(ts) {
    const items = ts.items || [];
    if (!items.length) return '';
    let html = '<div class="timeline">';
    let stepNo = 0;
    for (const it of items) {
      if (!it) continue;
      if (it.type === 'replan') {
        html += renderReplanItem(it);
      } else {
        stepNo += 1;
        html += renderStepItem(it, stepNo);
      }
    }
    html += '</div>';
    return html;
  }

  function renderReplanItem(it) {
    const isRepair = it.kind === 'repair';
    const tag = isRepair ? `自动修复 · 第 ${Number(it.round) || 1} 轮` : '计划调整';
    const reason = it.reason || (isRepair ? '根据校验结果自动修复' : '执行过程中计划发生调整');
    return `<div class="tl-item is-replan">
      <div class="tl-rail"><span class="tl-node is-replan" aria-hidden="true">${icon(isRepair ? 'i-refresh' : 'i-target')}</span></div>
      <div class="tl-body">
        <div class="replan-row">
          <span class="replan-tag">${esc(tag)}</span>
          <span class="replan-text"><b>计划已调整：</b>${esc(reason)}</span>
        </div>
      </div>
    </div>`;
  }

  function renderStepItem(it, stepNo) {
    const tool = toolMeta(it.tool);
    const status = it.status || 'pending';
    const att = Math.max(Number(it.attempts) || 0, Number(it.attempt) || 0);
    let nodeCls = 'is-pending';
    let nodeInner = icon('i-clock');
    if (status === 'done') { nodeCls = 'is-done'; nodeInner = icon('i-check'); }
    else if (status === 'running') { nodeCls = 'is-running'; nodeInner = '<span class="mini-spin" aria-hidden="true"></span>'; }
    else if (status === 'retrying') { nodeCls = 'is-retrying'; nodeInner = '<span class="mini-spin" aria-hidden="true"></span>'; }
    else if (status === 'failed') { nodeCls = 'is-failed'; nodeInner = icon('i-x'); }
    else if (status === 'skipped') { nodeCls = 'is-skipped'; nodeInner = icon('i-minus'); }
    else if (status === 'unexecuted') { nodeCls = 'is-skipped'; nodeInner = icon('i-minus'); }

    // 右侧徽标
    const right = [];
    if (it.repair) {
      const round = Number(it.round) || 1;
      right.push(`<span class="tl-badge repair">${icon('i-refresh')}自动修复 · 第 ${round} 轮</span>`);
    }
    if (status === 'retrying') right.push('<span class="tl-attempts">准备重试…</span>');
    else if (att > 1) right.push(`<span class="tl-attempts">第 ${Math.min(att, 99)}/${MAX_ATTEMPTS} 次尝试</span>`);
    if (it.durationMs != null) right.push(`<span class="tl-duration">${esc(fmtDuration(it.durationMs))}</span>`);

    const showError = !!it.error && (status === 'failed' || status === 'retrying' || (status === 'running' && att > 1));
    const pendingText = status === 'pending'
      ? `<div class="tl-pending">${icon('i-clock')}等待执行</div>`
      : (status === 'unexecuted' ? `<div class="tl-pending">${icon('i-minus')}未执行（任务已结束）</div>` : '');

    let artifactsHtml = '';
    if (Array.isArray(it.artifacts) && it.artifacts.length) {
      artifactsHtml = `<div class="tl-artifacts">${it.artifacts.map((a) => {
        if (!a || !a.id) return '';
        const label = a.label || (KIND_META[a.kind] ? KIND_META[a.kind].label : (a.filename || '产物'));
        return `<button type="button" class="tl-art" data-action="select-artifact" data-artifact-id="${esc(a.id)}" title="在产物面板查看：${esc(a.filename || label)}">${icon(artifactIcon(a))}<span>${esc(label)}</span></button>`;
      }).join('')}</div>`;
    }

    return `<div class="tl-item${it.repair ? ' is-repair' : ''} is-${esc(status)}">
      <div class="tl-rail"><span class="tl-node ${nodeCls}" aria-hidden="true">${nodeInner}</span></div>
      <div class="tl-body">
        <div class="tl-head">
          <span class="tl-index">${String(stepNo).padStart(2, '0')}</span>
          <span class="tl-tool">${icon(tool.icon)}${esc(tool.label)}</span>
          <span class="tl-title">${esc(it.title || tool.label)}</span>
          ${right.length ? `<span class="tl-right">${right.join('')}</span>` : ''}
        </div>
        ${it.purpose ? `<div class="tl-purpose">${esc(it.purpose)}</div>` : ''}
        ${it.summary ? `<div class="tl-summary">${esc(it.summary)}</div>` : ''}
        ${showError ? `<div class="tl-error">${esc(it.error)}</div>` : ''}
        ${pendingText}
        ${artifactsHtml}
      </div>
    </div>`;
  }

  function confirmCountdownText(confirm) {
    if (!confirm) return '';
    const exp = parseTime(confirm.expiresAt);
    if (!exp) return '等待处理';
    const rem = exp.getTime() - Date.now();
    if (rem <= 0) return '已超时';
    return `剩余 ${fmtClock(rem / 1000)}`;
  }
  function isConfirmExpired(confirm) {
    if (!confirm) return false;
    const exp = parseTime(confirm.expiresAt);
    if (!exp) return false;
    return exp.getTime() - Date.now() <= 0;
  }

  function confirmResolvedInfo(confirm) {
    const reason = confirm.reason || 'user';
    if (reason === 'timeout') return { icon: 'i-clock', cls: '', text: '确认超时，已自动拒绝，该步骤被跳过。' };
    if (reason === 'cancelled') return { icon: 'i-stop', cls: '', text: '任务已取消，该确认已失效。' };
    if (confirm.approved) return { icon: 'i-check', cls: 'is-ok', text: '已允许执行，Agent 继续执行该步骤。' };
    return { icon: 'i-x', cls: '', text: '已拒绝执行，该步骤被跳过。' };
  }

  function renderConfirmInline(ts) {
    const c = ts.confirm;
    if (!c) return '';
    const tool = toolMeta(c.tool);
    const expired = !c.resolved && isConfirmExpired(c);
    const expAttr = c.expiresAt || '';
    const countdownHtml = `<span class="ci-countdown" data-expires-at="${esc(expAttr)}" data-expired="${expired ? '1' : '0'}">${icon('i-clock')}<span data-countdown-text>${esc(confirmCountdownText(c))}</span></span>`;

    if (c.resolved) {
      const info = confirmResolvedInfo(c);
      return `<div class="confirm-inline is-resolved" data-confirm-inline="${esc(ts.id)}">
        <div class="ci-icon" aria-hidden="true">${icon(info.icon)}</div>
        <div class="ci-body">
          <div class="ci-kicker">确认结果</div>
          <div class="ci-title">${esc(c.title || '确认操作')}</div>
          <div class="ci-msg">${esc(c.message || '')}</div>
          ${c.detail ? `<div class="ci-detail"><span class="detail-label">对象</span><code>${esc(c.detail)}</code></div>` : ''}
          <div class="ci-meta"><span>工具：<strong>${esc(tool.label)}</strong></span></div>
          <div class="ci-resolved">${icon(info.icon)}${esc(info.text)}</div>
        </div>
      </div>`;
    }

    const submitted = c.submitted;
    const disabled = !!submitted || expired;
    let noteHtml = '';
    if (submitted) {
      noteHtml = `<div class="ci-note"><span class="mini-spin" aria-hidden="true"></span><span>已提交你的选择，等待服务端确认…</span></div>`;
    } else if (expired) {
      noteHtml = `<div class="ci-note is-danger">${icon('i-alert')}<span>确认已超时，服务端将按「拒绝」处理并跳过该步骤…</span></div>`;
    } else if (state.dismissedConfirm && state.dismissedConfirm.confirmId === c.confirmId) {
      noteHtml = `<div class="ci-note">${icon('i-info')}<span>确认弹窗已收起，可直接在下方按钮完成确认。</span></div>`;
    }

    return `<div class="confirm-inline" data-confirm-inline="${esc(ts.id)}" role="group" aria-label="需要你的确认">
      <div class="ci-icon" aria-hidden="true">${icon('i-shield-alert')}</div>
      <div class="ci-body">
        <div class="ci-kicker">需要你的确认 · 危险操作</div>
        <div class="ci-title">${esc(c.title || '确认操作')}</div>
        <div class="ci-msg">${esc(c.message || '')}</div>
        ${c.detail ? `<div class="ci-detail"><span class="detail-label">对象</span><code>${esc(c.detail)}</code></div>` : ''}
        <div class="ci-meta">
          <span>工具：<strong>${esc(tool.label)}</strong></span>
          ${countdownHtml}
        </div>
        ${noteHtml}
        <div class="ci-actions">
          <button type="button" class="btn btn-outline" data-action="confirm-deny" data-task-id="${esc(ts.id)}" data-confirm-id="${esc(c.confirmId)}" data-focus-key="ci-deny-${esc(ts.id)}" ${disabled ? 'disabled' : ''}>${icon('i-x')}<span>${submitted === 'deny' ? '提交中…' : '拒绝'}</span></button>
          <button type="button" class="btn btn-primary" data-action="confirm-approve" data-task-id="${esc(ts.id)}" data-confirm-id="${esc(c.confirmId)}" data-focus-key="ci-approve-${esc(ts.id)}" ${disabled ? 'disabled' : ''}>${icon('i-check')}<span>${submitted === 'approve' ? '提交中…' : '允许执行'}</span></button>
        </div>
      </div>
    </div>`;
  }

  function validationSummary(validation) {
    if (!validation || typeof validation !== 'object') return '';
    const issues = Array.isArray(validation.issues) ? validation.issues : [];
    if (validation.ok) return '成品校验通过';
    if (issues.length) return `成品校验：${issues.length} 项待关注`;
    return '成品校验未通过';
  }
  function reviewSummary(review) {
    if (!review || typeof review !== 'object') return '';
    const scoreNum = Number(review.score);
    const score = review.score != null && isFinite(scoreNum) ? ` · ${scoreNum} 分` : '';
    const verdict = review.verdict === 'pass' ? '通过' : (review.verdict === 'revise' ? '建议修订' : '');
    return `内容审校${verdict ? '：' + verdict : ''}${score}`;
  }

  function renderResult(ts) {
    const arts = artifactsForTask(ts);
    const pptx = latestOfKind(arts, 'pptx');
    const preview = latestOfKind(arts, 'preview');
    const deckTitle = (state.session && state.session.deck_title) || (ts.plan && ts.plan.title) || '';
    const dur = computeDuration(ts);
    const metaItems = [];
    const pushMeta = (name, text) => {
      if (text) metaItems.push(`<span class="meta-item">${icon(name)}${esc(text)}</span>`);
    };

    if (ts.status === 'completed') {
      const pages = ts.slideCount != null ? ts.slideCount : (ts.plan && ts.plan.slide_count);
      pushMeta('i-layers', pages ? `${pages} 页` : '');
      pushMeta('i-clock', dur != null ? `耗时 ${fmtDuration(dur)}` : '');
      pushMeta('i-refresh', ts.replans ? `重规划 ${ts.replans} 次` : '');
      pushMeta('i-shield', ts.repairRounds ? `自动修复 ${ts.repairRounds} 轮` : '');
      pushMeta('i-shield', validationSummary(ts.validation));
      pushMeta('i-eye', reviewSummary(ts.review));
      const actions = [];
      if (pptx) actions.push(`<a class="btn btn-primary" href="${downloadUrl(pptx)}" title="下载 ${esc(pptx.filename || 'PPTX')}">${icon('i-download')}下载 PPTX</a>`);
      if (preview) actions.push(`<button type="button" class="btn btn-soft" data-action="preview-artifact" data-artifact-id="${esc(preview.id)}" data-focus-key="result-preview-${esc(ts.id)}">${icon('i-monitor')}查看网页预览</button>`);
      const deck = latestOfKind(arts, 'deck');
      if (deck && deck.id === latestOfKind(allArtifacts(), 'deck')?.id) {
        actions.push(`<button type="button" class="btn btn-soft" data-edit="${esc(deck.id)}" data-theme="${esc(ts.skillId || '')}">${icon('i-edit')}编辑文稿</button>`);
      }
      if (deck) actions.push(`<button type="button" class="btn btn-soft" data-rehearse="${rawUrl(deck)}">${icon('i-clock')}演讲排练</button>`);
      actions.push(`<a class="btn btn-ghost" href="/api/tasks/${encodeURIComponent(ts.id)}/record" download>${icon('i-download')}执行记录</a>`);
      if (arts.length) actions.push(`<button type="button" class="btn btn-ghost" data-action="open-artifacts">${icon('i-panel')}查看全部产物</button>`);
      actions.push(`<button type="button" class="btn btn-ghost" data-action="copy-summary" data-task-id="${esc(ts.id)}" data-focus-key="copy-${esc(ts.id)}">${icon('i-copy')}复制总结</button>`);
      return `<div class="task-result is-success">
        <div class="result-icon" aria-hidden="true">${icon('i-check')}</div>
        <div class="result-body">
          <div class="result-title">${esc(deckTitle ? `「${deckTitle}」已生成` : '演示文稿已生成')}</div>
          ${ts.summary ? `<div class="result-summary">${esc(ts.summary)}</div>` : ''}
          ${metaItems.length ? `<div class="result-meta">${metaItems.join('')}</div>` : ''}
          <div class="result-actions">${actions.join('')}</div>
        </div>
      </div>`;
    }

    if (ts.status === 'failed') {
      pushMeta('i-clock', dur != null ? `耗时 ${fmtDuration(dur)}` : '');
      pushMeta('i-refresh', ts.replans ? `重规划 ${ts.replans} 次` : '');
      pushMeta('i-file-text', arts.length ? `已保留 ${arts.length} 个产物` : '');
      const actions = [];
      if (pptx) actions.push(`<a class="btn btn-primary" href="${downloadUrl(pptx)}">${icon('i-download')}下载已生成的 PPTX</a>`);
      if (arts.length) actions.push(`<button type="button" class="btn btn-soft" data-action="open-artifacts">${icon('i-panel')}查看已生成产物</button>`);
      actions.push(`<button type="button" class="btn btn-ghost" data-action="fill-example" data-skill-id="${esc(ts.skillId || '')}" data-focus-key="retry-fill-${esc(ts.id)}">${icon('i-refresh')}改用示例提示词重试</button>`);
      return `<div class="task-result is-failed">
        <div class="result-icon" aria-hidden="true">${icon('i-alert')}</div>
        <div class="result-body">
          <div class="result-title">任务执行失败</div>
          <div class="result-error">${esc(ts.error || '任务执行失败，请稍后重试或调整描述后重新发送。')}</div>
          ${metaItems.length ? `<div class="result-meta">${metaItems.join('')}</div>` : ''}
          <div class="result-actions">${actions.join('')}</div>
        </div>
      </div>`;
    }

    // cancelled
    pushMeta('i-clock', dur != null ? `耗时 ${fmtDuration(dur)}` : '');
    pushMeta('i-file-text', arts.length ? `已保留 ${arts.length} 个产物` : '');
    const actions = [];
    if (pptx) actions.push(`<a class="btn btn-primary" href="${downloadUrl(pptx)}">${icon('i-download')}下载已生成的 PPTX</a>`);
    if (arts.length) actions.push(`<button type="button" class="btn btn-soft" data-action="open-artifacts">${icon('i-panel')}查看已生成产物</button>`);
    return `<div class="task-result is-cancelled">
      <div class="result-icon" aria-hidden="true">${icon('i-stop')}</div>
      <div class="result-body">
        <div class="result-title">任务已取消</div>
        <div class="result-summary">你已取消该任务。已生成的产物会保留在产物面板中，可继续预览或下载；如需新的版本，可直接重新发送任务。</div>
        ${metaItems.length ? `<div class="result-meta">${metaItems.join('')}</div>` : ''}
        ${actions.length ? `<div class="result-actions">${actions.join('')}</div>` : ''}
      </div>
    </div>`;
  }

  /* ======================================================================
   * 11. 产物面板与预览
   * ====================================================================== */

  const mqArtifacts = window.matchMedia('(max-width: 1240px)');
  const mqSidebar = window.matchMedia('(max-width: 1100px)');

  function isArtifactsOverlay() { return mqArtifacts.matches; }
  function isSidebarOverlay() { return mqSidebar.matches; }

  function compareArtifacts(a, b) {
    const va = Number(a && a.version) || 0;
    const vb = Number(b && b.version) || 0;
    if (va !== vb) return vb - va;
    const ta = parseTime(a && a.created_at);
    const tb = parseTime(b && b.created_at);
    return (tb ? tb.getTime() : 0) - (ta ? ta.getTime() : 0);
  }

  function artifactIcon(art) {
    const kind = art && art.kind ? art.kind : 'file';
    if (kind !== 'file') return (KIND_META[kind] || KIND_META.file).icon;
    const name = String((art && (art.filename || art.label)) || '').toLowerCase();
    if (/\.(md|txt|log)$/.test(name)) return 'i-file-text';
    if (/\.json$/.test(name)) return 'i-braces';
    if (/\.(html?|htm)$/.test(name)) return 'i-monitor';
    if (/\.pptx?$/.test(name)) return 'i-presentation';
    if (/\.(csv|xlsx?)$/.test(name)) return 'i-chart';
    return 'i-file-text';
  }

  function isTextKind(art) {
    if (!art) return false;
    if (art.kind === 'outline' || art.kind === 'notes') return true;
    if (art.kind === 'file' && /\.(md|txt|log)$/i.test(String(art.filename || ''))) return true;
    return false;
  }

  function allArtifacts() {
    const sess = state.session;
    const map = new Map();
    // 会话产物列表（服务端 session.artifacts 为权威；运行中由 artifact.created 实时维护）即“当前产物”。
    if (sess && Array.isArray(sess.artifacts) && sess.artifacts.length) {
      for (const a of sess.artifacts) if (a && a.id && !map.has(a.id)) map.set(a.id, a);
      return Array.from(map.values());
    }
    // 兜底：会话产物尚未同步时，从各任务产物按同一套去重规则归并出“当前产物”。
    const ordered = [];
    const put = (a) => {
      if (!a || !a.id) return;
      for (let i = ordered.length - 1; i >= 0; i -= 1) {
        const x = ordered[i];
        const same = x.id === a.id
          || (SESSION_SINGLETON_KINDS.has(a.kind) && x.kind === a.kind)
          || (a.kind === 'file' && x.kind === 'file' && x.path && a.path && x.path === a.path);
        if (same) ordered.splice(i, 1);
      }
      ordered.push(a);
    };
    for (const ts of state.taskStates.values()) {
      if (!ts || !Array.isArray(ts.artifacts)) continue;
      if (sess && ts.sessionId && ts.sessionId !== sess.id) continue;
      for (const a of ts.artifacts) put(a);
    }
    for (const a of ordered) if (a && a.id && !map.has(a.id)) map.set(a.id, a);
    return Array.from(map.values());
  }

  function artifactsForTask(ts) {
    const map = new Map();
    const add = (a) => { if (a && a.id && !map.has(a.id)) map.set(a.id, a); };
    if (ts && Array.isArray(ts.artifacts)) ts.artifacts.forEach(add);
    const sess = state.session;
    if (sess && Array.isArray(sess.artifacts)) {
      for (const a of sess.artifacts) {
        if (a && a.task_id === ts.id) add(a);
      }
    }
    return Array.from(map.values());
  }

  function latestOfKind(list, kind) {
    const arr = (list || []).filter((a) => a && a.kind === kind);
    if (!arr.length) return null;
    arr.sort(compareArtifacts);
    return arr[0];
  }

  function ensureArtifactSelection() {
    const arts = allArtifacts();
    if (!arts.length) {
      state.selectedArtifactId = null;
      state.selectionExplicit = false;
      return;
    }
    const latestPreview = latestOfKind(arts, 'preview');
    const current = resolveArtifact(state.selectedArtifactId);
    if (state.selectionExplicit && current) {
      // 用户已显式选择：保留选择；若选中的是网页预览，跟随最新版本
      state.selectedArtifactId = current.id;
      if (current.kind === 'preview' && latestPreview && latestPreview.id !== current.id) {
        state.selectedArtifactId = latestPreview.id;
      }
      return;
    }
    if (latestPreview) {
      state.selectedArtifactId = latestPreview.id;
      return;
    }
    if (current) return;
    const latestPptx = latestOfKind(arts, 'pptx');
    const sorted = arts.slice().sort(compareArtifacts);
    state.selectedArtifactId = (latestPptx || sorted[0]).id;
  }

  function selectedArtifact() {
    return resolveArtifact(state.selectedArtifactId);
  }

  /** 把（可能已被新版本取代的）产物 id 解析到当前产物：优先同路径，其次同 kind。 */
  function resolveArtifact(aid) {
    if (!aid) return null;
    const arts = allArtifacts();
    const direct = arts.find((a) => a.id === aid) || null;
    if (direct) return direct;
    for (const ts of state.taskStates.values()) {
      const old = (ts.artifacts || []).find((a) => a && a.id === aid);
      if (!old) continue;
      const byPath = old.path ? arts.find((a) => a.path === old.path) : null;
      if (byPath) return byPath;
      if (SESSION_SINGLETON_KINDS.has(old.kind)) {
        const cur = latestOfKind(arts, old.kind);
        if (cur) return cur;
      }
      return old;
    }
    return null;
  }

  function syncSessionArtifactsFromTasks() {
    const sess = state.session;
    if (!sess) return;
    if (!Array.isArray(sess.artifacts)) sess.artifacts = [];
    // 以服务端 session.artifacts 为准；仅当它为空时用任务产物兜底，避免把已被取代的旧产物重新塞回列表。
    if (sess.artifacts.length) return;
    for (const ts of state.taskStates.values()) {
      if (!ts || ts.sessionId !== sess.id) continue;
      for (const a of (ts.artifacts || [])) upsertSessionArtifact(sess, a);
    }
  }

  function renderArtifactsPanel() {
    const arts = allArtifacts();
    const count = String(arts.length);
    const ac = $('artifactCount');
    const pc = $('panelCount');
    if (ac) ac.textContent = count;
    if (pc) pc.textContent = count;
    renderPreviewSection();
    renderArtifactList();
  }

  function refreshArtifacts() {
    ensureArtifactSelection();
    renderArtifactsPanel();
  }

  function renderPreviewEmpty(live) {
    return `<div class="preview-empty">
      <div class="preview-empty-icon" aria-hidden="true">${icon(live ? 'i-spark' : 'i-presentation')}</div>
      <div class="preview-empty-title">${live ? '正在生成产物…' : '成品会出现在这里'}</div>
      <div class="preview-empty-text">${live
        ? 'Agent 正在规划并执行步骤，生成的 PPT、网页预览与大纲会自动出现在这里。'
        : '生成完成后，PPT 与网页预览会出现在这里，可在线预览并下载。'}</div>
    </div>`;
  }

  function renderPreviewCard(art) {
    const url = rawUrl(art);
    const dl = downloadUrl(art);
    const label = art.label || '网页预览';
    const live = !!currentRunningTask();
    return `<div class="preview-card" data-artifact-id="${esc(art.id)}">
      <div class="preview-head">
        <div class="preview-head-title">${icon('i-monitor')}<span>${esc(label)}</span>${art.version != null ? `<span class="preview-ver">v${esc(String(art.version))}</span>` : ''}${live ? '<span class="live-tag">生成中</span>' : ''}</div>
        <div class="preview-head-actions">
          <button type="button" class="icon-btn sm" data-action="expand-preview" data-artifact-id="${esc(art.id)}" data-focus-key="expand-${esc(art.id)}" title="放大预览" aria-label="放大预览">${icon('i-maximize')}</button>
          <a class="icon-btn sm" href="${url}" target="_blank" rel="noopener" title="在新标签页打开" aria-label="在新标签页打开">${icon('i-external')}</a>
        </div>
      </div>
      <div class="preview-frame">
        <div class="preview-frame-loading" data-preview-loading><span class="mini-spin" aria-hidden="true"></span>正在加载网页预览…</div>
        <iframe title="${esc(label)}" sandbox="" src="${url}" data-preview-frame></iframe>
      </div>
      <div class="preview-foot">
        <span class="file-name" title="${esc(art.filename || '')}">${esc(art.filename || '')}</span>
        <div class="preview-actions">
          <button type="button" class="preview-action" data-action="expand-preview" data-artifact-id="${esc(art.id)}" data-focus-key="expand2-${esc(art.id)}">${icon('i-maximize')}放大查看</button>
          <a class="preview-action ghost" href="${dl}" title="下载网页预览 HTML">${icon('i-download')}下载 HTML</a>
        </div>
      </div>
    </div>`;
  }

  function renderPptxCard(art, preview, deckTitle) {
    const label = art.label || 'PPTX 成品';
    const title = deckTitle || label || '演示文稿';
    const meta = [];
    if (art.size != null) meta.push(`<span>${esc(fmtBytes(art.size))}</span>`);
    if (art.version != null) meta.push(`<span>v${esc(String(art.version))}</span>`);
    meta.push('<span>PowerPoint / WPS 可打开</span>');
    return `<div class="pptx-card" data-artifact-id="${esc(art.id)}">
      <div class="pptx-visual">
        <div class="pptx-visual-icon" aria-hidden="true">${icon('i-presentation')}</div>
        <div class="pptx-visual-text">
          <div class="pptx-visual-kicker">PPTX 成品</div>
          <div class="pptx-visual-title">${esc(title)}</div>
        </div>
      </div>
      <div class="pptx-meta-row">
        <div class="pptx-file-icon" aria-hidden="true">${icon('i-file-plus')}</div>
        <div class="pptx-info">
          <div class="pptx-label">${esc(label)}</div>
          <div class="pptx-filename">${esc(art.filename || '')}</div>
          <div class="pptx-meta">${meta.join('<span class="dot-sep"></span>')}</div>
        </div>
      </div>
      <div class="pptx-actions">
        <a class="btn btn-primary" href="${downloadUrl(art)}" title="下载 ${esc(art.filename || 'PPTX')}">${icon('i-download')}下载 PPTX</a>
        ${preview ? `<button type="button" class="btn btn-outline" data-action="preview-artifact" data-artifact-id="${esc(preview.id)}" data-focus-key="pptx-preview-${esc(art.id)}">${icon('i-eye')}查看网页预览</button>` : ''}
      </div>
      <p class="pptx-note">${icon('i-info')}<span>用 PowerPoint 或 WPS 打开即可编辑与放映${preview ? '；想快速查看排版效果，可切换到网页预览。' : '。'}</span></p>
    </div>`;
  }

  function renderTextPreview(art, entry) {
    const meta = KIND_META[art.kind] || KIND_META.file;
    const label = art.label || meta.label;
    const iconName = art.kind === 'outline' ? 'i-list' : (art.kind === 'notes' ? 'i-edit' : artifactIcon(art));
    const kindWord = art.kind === 'outline' ? '大纲' : (art.kind === 'notes' ? '备注' : '文本');
    let body = '';
    if (!entry || entry.status === 'loading') {
      body = `<div class="text-preview-body is-loading"><span class="mini-spin" aria-hidden="true"></span>正在加载${esc(kindWord)}…</div>`;
    } else if (entry.status === 'error') {
      body = `<div class="text-preview-error">${icon('i-alert')}<span>${esc(entry.error || '加载失败')}</span><button type="button" class="btn btn-outline" data-action="retry-text" data-artifact-id="${esc(art.id)}" data-focus-key="retry-text-${esc(art.id)}">${icon('i-refresh')}重试</button></div>`;
    } else {
      body = `<div class="text-preview-body"><pre>${esc(entry.text || '（内容为空）')}</pre></div>`;
    }
    return `<div class="text-preview" data-artifact-id="${esc(art.id)}">
      <div class="text-preview-head">
        <div class="text-preview-title">${icon(iconName)}<span>${esc(label)}</span>${art.version != null ? `<span class="preview-ver">v${esc(String(art.version))}</span>` : ''}</div>
        <div class="preview-head-actions">
          <a class="icon-btn sm" href="${rawUrl(art)}" target="_blank" rel="noopener" title="在新标签页查看原文" aria-label="在新标签页查看原文">${icon('i-external')}</a>
          <a class="icon-btn sm" href="${downloadUrl(art)}" title="下载文件" aria-label="下载文件">${icon('i-download')}</a>
        </div>
      </div>
      ${body}
      <div class="preview-foot">
        <span class="file-name" title="${esc(art.filename || '')}">${esc(art.filename || '')}</span>
        <div class="preview-actions">
          <a class="preview-action ghost" href="${downloadUrl(art)}">${icon('i-download')}下载</a>
        </div>
      </div>
    </div>`;
  }

  function renderFileCard(art) {
    const label = art.label || '文件';
    const meta = [];
    if (art.size != null) meta.push(`<span>${esc(fmtBytes(art.size))}</span>`);
    if (art.created_at) meta.push(`<span data-rel-time="${esc(art.created_at)}">${esc(fmtRelative(art.created_at))}</span>`);
    return `<div class="file-card" data-artifact-id="${esc(art.id)}">
      <div class="file-card-icon" aria-hidden="true">${icon(artifactIcon(art))}</div>
      <div class="file-card-body">
        <div class="file-card-title">${esc(label)}${art.version != null ? ` <span class="preview-ver">v${esc(String(art.version))}</span>` : ''}</div>
        <div class="file-card-name">${esc(art.filename || '')}</div>
        ${meta.length ? `<div class="ai-meta" style="margin-top:6px">${meta.join('<span class="dot-sep"></span>')}</div>` : ''}
        <div class="file-card-actions">
          <a class="btn btn-primary" href="${downloadUrl(art)}">${icon('i-download')}下载文件</a>
          <a class="btn btn-outline" href="${rawUrl(art)}" target="_blank" rel="noopener">${icon('i-external')}新窗口查看</a>
        </div>
      </div>
    </div>`;
  }

  function renderPreviewSection() {
    const section = $('previewSection');
    if (!section) return;
    const arts = allArtifacts();
    const sel = selectedArtifact();
    const live = !!currentRunningTask();

    if (!sel) {
      const sig = `empty|${live ? 'run' : 'idle'}|${arts.length}`;
      if (section.dataset.sig === sig) return;
      section.dataset.sig = sig;
      section.innerHTML = renderPreviewEmpty(live);
      return;
    }

    if (sel.kind === 'preview') {
      const sig = `preview|${sel.id}|${sel.version || ''}|${live ? 'run' : 'idle'}`;
      if (section.dataset.sig === sig) return;
      section.dataset.sig = sig;
      section.innerHTML = renderPreviewCard(sel);
      const loader = section.querySelector('[data-preview-loading]');
      if (loader) {
        setTimeout(() => { if (loader.isConnected) loader.classList.add('is-hidden'); }, 9000);
      }
      return;
    }

    if (sel.kind === 'pptx') {
      const preview = latestOfKind(arts, 'preview');
      const ts = state.taskStates.get(sel.task_id);
      const deckTitle = (state.session && state.session.deck_title) || (ts && ts.plan && ts.plan.title) || '';
      const sig = `pptx|${sel.id}|${sel.version || ''}|${preview ? preview.id + ':' + (preview.version || '') : ''}|${deckTitle}`;
      if (section.dataset.sig === sig) return;
      section.dataset.sig = sig;
      section.innerHTML = renderPptxCard(sel, preview, deckTitle);
      return;
    }

    if (isTextKind(sel)) {
      let entry = state.previewText.get(sel.id);
      if (!entry) {
        entry = { status: 'loading' };
        state.previewText.set(sel.id, entry);
        fetchArtifactTextInto(sel);
      }
      const sig = `text|${sel.id}|${sel.version || ''}|${entry.status}`;
      if (section.dataset.sig === sig) return;
      section.dataset.sig = sig;
      section.innerHTML = renderTextPreview(sel, entry);
      return;
    }

    // 其余类型（deck / 其他文件）：文件卡
    const sig = `file|${sel.id}|${sel.version || ''}`;
    if (section.dataset.sig === sig) return;
    section.dataset.sig = sig;
    section.innerHTML = renderFileCard(sel);
  }

  async function fetchArtifactTextInto(art) {
    try {
      const text = await fetchArtifactText(art);
      state.previewText.set(art.id, { status: 'loaded', text });
    } catch (err) {
      state.previewText.set(art.id, { status: 'error', error: (err && err.message) || '加载失败' });
    }
    if (state.selectedArtifactId === art.id) renderPreviewSection();
  }

  function renderArtifactItem(art) {
    const kind = KIND_META[art.kind] ? art.kind : 'file';
    const meta = KIND_META[kind];
    const sel = art.id === state.selectedArtifactId;
    const label = art.label || meta.label;
    const metaParts = [];
    if (art.size != null) metaParts.push(`<span>${esc(fmtBytes(art.size))}</span>`);
    if (art.created_at) metaParts.push(`<span data-rel-time="${esc(art.created_at)}">${esc(fmtRelative(art.created_at))}</span>`);
    return `<div class="artifact-item${sel ? ' is-selected' : ''}" data-artifact-item="${esc(art.id)}">
      <button type="button" class="artifact-select" data-action="select-artifact" data-artifact-id="${esc(art.id)}" data-focus-key="art-${esc(art.id)}" aria-pressed="${sel}" title="查看 ${esc(label)}">
        <span class="ai-icon kind-${esc(kind)}" aria-hidden="true">${icon(artifactIcon(art))}</span>
        <span class="ai-main">
          <span class="ai-label"><span>${esc(label)}</span>${art.version != null ? `<span class="ai-badge">v${esc(String(art.version))}</span>` : ''}</span>
          <span class="ai-file" title="${esc(art.filename || '')}">${esc(art.filename || '')}</span>
          ${metaParts.length ? `<span class="ai-meta">${metaParts.join('<span class="dot-sep"></span>')}</span>` : ''}
        </span>
      </button>
      <div class="ai-actions">
        <a class="ai-dl" href="${downloadUrl(art)}" title="下载 ${esc(art.filename || label)}" aria-label="下载 ${esc(art.filename || label)}">${icon('i-download')}</a>
      </div>
    </div>`;
  }

  function renderArtifactList() {
    const section = $('artifactListSection');
    if (!section) return;
    const arts = allArtifacts();
    const sig = arts.map((a) => `${a.id}:${a.version || 0}`).sort().join(',') + '|' + (state.selectedArtifactId || '');
    if (section.dataset.sig === sig) return;
    section.dataset.sig = sig;
    if (!arts.length) {
      section.innerHTML = '';
      return;
    }
    const focusKey = captureFocusKey();
    const groups = new Map();
    for (const art of arts) {
      const meta = KIND_META[art.kind] || KIND_META.file;
      if (!groups.has(meta.group)) groups.set(meta.group, { label: meta.groupLabel, order: meta.order, items: [] });
      groups.get(meta.group).items.push(art);
    }
    const ordered = Array.from(groups.values()).sort((x, y) => x.order - y.order);
    let html = '';
    for (const group of ordered) {
      const items = group.items.slice().sort(compareArtifacts);
      html += `<div class="artifact-group"><div class="ag-head"><span class="ag-name">${esc(group.label)}</span><span class="ag-count">${items.length}</span></div>`;
      html += items.map(renderArtifactItem).join('');
      html += '</div>';
    }
    section.innerHTML = html;
    restoreFocusKey(focusKey, section);
  }

  /* ======================================================================
   * 12. 确认弹窗 / 预览放大弹窗 / 抽屉
   * ====================================================================== */

  function pendingConfirmInfo() {
    if (state.confirmModal) {
      const ts = state.taskStates.get(state.confirmModal.taskId);
      const c = ts && ts.confirm;
      if (c && c.confirmId === state.confirmModal.confirmId && !c.resolved) return { tstate: ts, confirm: c };
      return null;
    }
    for (const ts of state.taskStates.values()) {
      const c = ts && ts.confirm;
      if (c && !c.resolved && !c.submitted && isLiveStatus(ts.status)) return { tstate: ts, confirm: c };
    }
    return null;
  }

  function updateConfirmModal() {
    const layer = $('confirmModal');
    if (!layer) return;
    if (!state.confirmModal) {
      layer.hidden = true;
      return;
    }
    const info = pendingConfirmInfo();
    if (!info) {
      // 待确认项已解决/消失
      state.confirmModal = null;
      layer.hidden = true;
      const rf = state.confirmReturnFocus;
      state.confirmReturnFocus = null;
      if (rf && rf.isConnected) {
        try { rf.focus({ preventScroll: true }); } catch (_) { /* ignore */ }
      }
      return;
    }
    const { tstate, confirm } = info;
    const tool = toolMeta(confirm.tool);
    const expired = isConfirmExpired(confirm);
    const exp = parseTime(confirm.expiresAt);
    const rem = exp ? exp.getTime() - Date.now() : null;
    const submitted = confirm.submitted;

    const titleEl = $('confirmTitle');
    const msgEl = $('confirmMessage');
    const detailEl = $('confirmDetail');
    const detailText = $('confirmDetailText');
    const toolEl = $('confirmTool');
    const countdown = $('confirmCountdown');
    const note = $('confirmNote');
    const deny = $('confirmDenyBtn');
    const approve = $('confirmApproveBtn');
    const denyLabel = $('confirmDenyLabel');
    const approveLabel = $('confirmApproveLabel');

    if (titleEl) titleEl.textContent = confirm.title || `确认执行 ${tool.label}`;
    if (msgEl) msgEl.textContent = confirm.message || '该操作存在一定风险，请确认是否继续执行。';
    if (detailEl && detailText) {
      if (confirm.detail) {
        detailEl.hidden = false;
        detailText.textContent = String(confirm.detail);
      } else {
        detailEl.hidden = true;
        detailText.textContent = '';
      }
    }
    if (toolEl) toolEl.textContent = `${tool.label}（${confirm.tool || 'tool'}）`;
    if (countdown) {
      countdown.setAttribute('data-expires-at', confirm.expiresAt || '');
      countdown.setAttribute('data-expired', expired ? '1' : '0');
      countdown.classList.toggle('is-expired', expired);
      countdown.classList.toggle('is-urgent', !expired && rem != null && rem <= 30000);
      countdown.innerHTML = `${icon('i-clock')}<span data-countdown-text>${esc(confirmCountdownText(confirm))}</span>`;
    }
    if (note) {
      let noteText = '';
      let noteCls = 'warn';
      if (submitted && !confirm.resolved) {
        noteText = '已提交你的选择，等待服务端确认…';
        noteCls = 'warn';
      } else if (expired) {
        noteText = '确认已超时，服务端将按「拒绝」处理，并跳过该步骤…';
        noteCls = 'danger';
      }
      if (noteText) {
        note.hidden = false;
        note.className = `confirm-note ${noteCls}`;
        note.innerHTML = `${icon('i-alert')}<span>${esc(noteText)}</span>`;
      } else {
        note.hidden = true;
        note.innerHTML = '';
      }
    }
    const disabled = !!submitted || expired;
    if (deny) {
      deny.disabled = disabled;
      deny.dataset.taskId = tstate.id;
      deny.dataset.confirmId = confirm.confirmId;
    }
    if (approve) {
      approve.disabled = disabled;
      approve.dataset.taskId = tstate.id;
      approve.dataset.confirmId = confirm.confirmId;
    }
    if (denyLabel) denyLabel.textContent = submitted === 'deny' ? '提交中…' : '拒绝';
    if (approveLabel) approveLabel.textContent = submitted === 'approve' ? '提交中…' : '允许执行';
    layer.hidden = false;
  }

  function openConfirmModal(tstate) {
    const c = tstate && tstate.confirm;
    if (!c || c.resolved) return;
    // 避免两个弹窗重叠：先收起预览放大弹窗
    if ($('previewModal') && !$('previewModal').hidden) closePreviewModal({ restoreFocus: false });
    state.confirmModal = { taskId: tstate.id, confirmId: c.confirmId };
    state.dismissedConfirm = null;
    state.confirmReturnFocus = document.activeElement;
    updateConfirmModal();
    // 默认焦点放在更安全的「拒绝」上
    setTimeout(() => {
      const deny = $('confirmDenyBtn');
      if (deny && !deny.disabled) { try { deny.focus({ preventScroll: true }); } catch (_) { /* ignore */ } }
    }, 40);
    renderMessages({ scroll: 'none' });
    announce('任务需要你的确认，请选择允许执行或拒绝');
  }

  function dismissConfirmModal(options) {
    const opts = options || {};
    if (!$('confirmModal') || $('confirmModal').hidden) return;
    const modal = state.confirmModal;
    state.confirmModal = null;
    $('confirmModal').hidden = true;
    if (modal) state.dismissedConfirm = { taskId: modal.taskId, confirmId: modal.confirmId };
    const rf = state.confirmReturnFocus;
    state.confirmReturnFocus = null;
    if (opts.restoreFocus !== false && rf && rf.isConnected) {
      try { rf.focus({ preventScroll: true }); } catch (_) { /* ignore */ }
    }
    renderMessages({ scroll: 'none' });
    const c = modal ? state.taskStates.get(modal.taskId) : null;
    if (c && c.confirm && !c.confirm.resolved) {
      toast('已收起确认框，可在任务卡片中继续处理确认', 'info', 2600);
    }
  }

  function closeConfirmModalForTask(taskId) {
    if (state.confirmModal && state.confirmModal.taskId === taskId) {
      state.confirmModal = null;
      const layer = $('confirmModal');
      if (layer) layer.hidden = true;
      const rf = state.confirmReturnFocus;
      state.confirmReturnFocus = null;
      if (rf && rf.isConnected) {
        try { rf.focus({ preventScroll: true }); } catch (_) { /* ignore */ }
      }
    }
  }

  function maybeOpenPendingConfirm() {
    if (state.confirmModal) { updateConfirmModal(); return; }
    for (const ts of state.taskStates.values()) {
      const c = ts && ts.confirm;
      if (c && !c.resolved && !c.submitted && isLiveStatus(ts.status) && !isConfirmExpired(c)) {
        openConfirmModal(ts);
        return;
      }
    }
  }

  function openPreviewModal(art) {
    if (!art || art.kind !== 'preview') return;
    const layer = $('previewModal');
    if (!layer) return;
    if (!$('confirmModal').hidden) dismissConfirmModal({ restoreFocus: false });
    state.previewModalArtifactId = art.id;
    state.previewReturnFocus = document.activeElement;
    const title = $('previewModalTitle');
    const ver = $('previewModalVer');
    const openLink = $('previewModalOpen');
    const dlLink = $('previewModalDownload');
    const frame = $('previewModalFrame');
    if (title) title.textContent = art.label || '网页预览';
    if (ver) ver.textContent = art.version != null ? `v${art.version}` : '';
    if (openLink) openLink.href = rawUrl(art);
    if (dlLink) dlLink.href = downloadUrl(art);
    if (frame) frame.src = rawUrl(art);
    layer.hidden = false;
    setTimeout(() => {
      const btn = $('btnClosePreviewModal');
      if (btn) { try { btn.focus({ preventScroll: true }); } catch (_) { /* ignore */ } }
    }, 40);
  }

  function closePreviewModal(options) {
    const opts = options || {};
    const layer = $('previewModal');
    if (!layer || layer.hidden) return;
    layer.hidden = true;
    const frame = $('previewModalFrame');
    if (frame) frame.src = 'about:blank';
    state.previewModalArtifactId = null;
    const rf = state.previewReturnFocus;
    state.previewReturnFocus = null;
    if (opts.restoreFocus !== false && rf && rf.isConnected) {
      try { rf.focus({ preventScroll: true }); } catch (_) { /* ignore */ }
    }
  }

  function syncArtifactToggle() {
    const btn = $('btnArtifacts');
    if (!btn) return;
    const overlay = isArtifactsOverlay();
    const open = overlay ? document.body.classList.contains('artifacts-open') : !document.body.classList.contains('artifacts-collapsed');
    const changed = btn.getAttribute('aria-expanded') !== String(open);
    if (changed && overlay && open) $('btnClosePanel')?.focus({ preventScroll: true });
    if (changed && !open && $('artifactsPanel')?.contains(document.activeElement)) {
      btn.focus({ preventScroll: true });
    }
    btn.setAttribute('aria-expanded', String(open));
    btn.classList.toggle('is-active', overlay && open);
  }

  function openArtifactsPanel() {
    if (isArtifactsOverlay()) document.body.classList.add('artifacts-open');
    else document.body.classList.remove('artifacts-collapsed');
    syncArtifactToggle();
    const ps = $('panelScroll');
    if (ps) {
      try { ps.scrollTo({ top: 0, behavior: scrollBehavior() }); } catch (_) { ps.scrollTop = 0; }
    }
  }

  function closeArtifactsPanel() {
    if (isArtifactsOverlay()) document.body.classList.remove('artifacts-open');
    else document.body.classList.add('artifacts-collapsed');
    syncArtifactToggle();
  }

  function openSidebarDrawer() {
    document.body.classList.add('sidebar-open');
    $('btnCloseSidebar')?.focus({ preventScroll: true });
    const btn = $('btnMenu');
    if (btn) btn.setAttribute('aria-expanded', 'true');
  }
  function closeSidebarDrawer() {
    const wasOpen = document.body.classList.contains('sidebar-open');
    document.body.classList.remove('sidebar-open');
    if (wasOpen && isSidebarOverlay()) $('btnMenu')?.focus({ preventScroll: true });
    const btn = $('btnMenu');
    if (btn) btn.setAttribute('aria-expanded', 'false');
  }

  /* ======================================================================
   * 13. SSE 订阅与断线恢复
   * ====================================================================== */

  function closeSubscription() {
    const sub = state.subscription;
    if (!sub) return;
    sub.closed = true;
    state.subscription = null;
    if (sub.es) {
      try { sub.es.close(); } catch (_) { /* ignore */ }
      sub.es = null;
    }
    if (sub.retryTimer) { clearTimeout(sub.retryTimer); sub.retryTimer = null; }
    if (sub.pollTimer) { clearInterval(sub.pollTimer); sub.pollTimer = null; }
  }

  /**
   * 订阅任务事件流。同一时刻只保留一个订阅；再次调用会先关闭旧订阅。
   * 返回 { close } 句柄。
   */
  function subscribeTask(taskId, afterSeq) {
    closeSubscription();
    const sub = {
      taskId,
      es: null,
      closed: false,
      retries: 0,
      retryTimer: null,
      pollTimer: null,
      pollBusy: false,
    };
    state.subscription = sub;
    const ts = state.taskStates.get(taskId);
    if (ts) ts.live = true;
    openEventSource(sub, Math.max(0, Number(afterSeq) || 0));
    return { close: closeSubscription };
  }

  function openEventSource(sub, afterSeq) {
    if (sub.closed) return;
    const taskId = sub.taskId;
    const ts = state.taskStates.get(taskId);
    if (!ts) { closeSubscription(); return; }
    if (isTerminalStatus(ts.status)) { finishTask(ts); return; }
    if (sub.es) {
      try { sub.es.close(); } catch (_) { /* ignore */ }
      sub.es = null;
    }
    let es;
    try {
      es = new EventSource(`/api/tasks/${encodeURIComponent(taskId)}/events?after=${Math.max(0, Math.floor(afterSeq))}`);
    } catch (_) {
      startPolling(sub);
      return;
    }
    sub.es = es;
    ts.live = true;

    es.onmessage = (event) => {
      if (sub.closed || sub.es !== es) return;
      let ev = null;
      try { ev = JSON.parse(event.data); } catch (_) { return; }
      if (!ev || typeof ev !== 'object') return;
      sub.retries = 0;
      handleTaskEvent(taskId, ev);
    };

    es.onerror = () => {
      if (sub.closed || sub.es !== es) return;
      try { es.close(); } catch (_) { /* ignore */ }
      sub.es = null;
      const current = state.taskStates.get(taskId);
      if (!current) { closeSubscription(); return; }
      // 已收到终态事件（或任务已终态）：直接收尾
      if (isTerminalStatus(current.status)) { finishTask(current); return; }
      // 可能原因：服务端返回 204（任务已终态）、网络抖动、服务重启。先 GET 任务兜底。
      sub.retries += 1;
      if (sub.retries > 5) { startPolling(sub); return; }
      const delay = Math.min(400 * sub.retries, 2500);
      sub.retryTimer = setTimeout(async () => {
        sub.retryTimer = null;
        if (sub.closed) return;
        const before = state.taskStates.get(taskId);
        if (!before) { closeSubscription(); return; }
        if (isTerminalStatus(before.status)) { finishTask(before); return; }
        try {
          const data = await API.getTask(taskId);
          if (sub.closed) return;
          const snap = data && data.task;
          if (!snap || !snap.id) throw new Error('empty task');
          const beforeSnap = state.taskStates.get(taskId);
          applySnapshot(snap, { live: isLiveStatus(snap.status) });
          const after = state.taskStates.get(taskId);
          if (!after) { closeSubscription(); return; }
          if (isTerminalStatus(after.status)) {
            finalizeItems(after);
            finishTask(after);
            return;
          }
          const nextAfter = Math.max(Number(after.lastSeq) || 0, Number(snap.last_seq) || 0, beforeSnap ? Number(beforeSnap.lastSeq) || 0 : 0);
          openEventSource(sub, nextAfter);
        } catch (_) {
          if (sub.closed) return;
          // 继续退避重连；多次失败后降级为轮询 GET 任务
          if (sub.retries > 5) { startPolling(sub); return; }
          sub.retryTimer = setTimeout(() => {
            sub.retryTimer = null;
            if (sub.closed) return;
            const cur = state.taskStates.get(taskId);
            if (!cur) { closeSubscription(); return; }
            openEventSource(sub, Number(cur.lastSeq) || 0);
          }, 1200);
        }
      }, delay);
    };
  }

  function startPolling(sub) {
    if (sub.closed || sub.pollTimer) return;
    const tick = async () => {
      if (sub.closed || sub.pollBusy) return;
      sub.pollBusy = true;
      try {
        const data = await API.getTask(sub.taskId);
        if (sub.closed) return;
        const snap = data && data.task;
        if (!snap || !snap.id) return;
        const ts = state.taskStates.get(sub.taskId);
        if (!ts) { closeSubscription(); return; }
        applySnapshot(snap, { live: isLiveStatus(snap.status) });
        const cur = state.taskStates.get(sub.taskId);
        if (!cur) { closeSubscription(); return; }
        refreshArtifacts();
        renderMessages({ scroll: 'auto' });
        updateComposer();
        if (isTerminalStatus(cur.status)) {
          finalizeItems(cur);
          finishTask(cur);
        }
      } catch (_) { /* 保持轮询，等待后端恢复 */ }
      finally { sub.pollBusy = false; }
    };
    sub.pollTimer = setInterval(tick, 1500);
    tick();
  }

  function finishTask(tstate) {
    if (!tstate) return;
    if (state.subscription && state.subscription.taskId === tstate.id) closeSubscription();
    if (tstate.finishedHandled) return;
    tstate.finishedHandled = true;
    tstate.live = false;
    const title = (tstate.plan && tstate.plan.title) || '任务';
    if (tstate.status === 'completed') announce(`任务完成：${title}`);
    else if (tstate.status === 'failed') announce('任务失败');
    else if (tstate.status === 'cancelled') announce('任务已取消');
    updateComposer();
    if (state.activeSessionId && (!tstate.sessionId || tstate.sessionId === state.activeSessionId)) {
      refreshActiveSession({ silent: true });
    } else {
      loadSessions({ silent: true });
    }
  }

  function handleConfirmResolved(tstate, data) {
    const c = tstate ? tstate.confirm : null;
    const modalMatch = !!(state.confirmModal && state.confirmModal.confirmId === data.confirm_id);
    const confirmMatch = !!(c && c.confirmId === data.confirm_id);
    if (!confirmMatch && !modalMatch) return;
    if (state.dismissedConfirm && state.dismissedConfirm.confirmId === data.confirm_id) state.dismissedConfirm = null;
    if (modalMatch) {
      state.confirmModal = null;
      const layer = $('confirmModal');
      if (layer) layer.hidden = true;
      const rf = state.confirmReturnFocus;
      state.confirmReturnFocus = null;
      if (rf && rf.isConnected) {
        try { rf.focus({ preventScroll: true }); } catch (_) { /* ignore */ }
      }
    }
    const toolLabel = toolMeta(data.tool || (c && c.tool)).label;
    const reason = data.reason || 'user';
    if (reason === 'cancelled') toast('任务已取消，该确认已失效', 'info', 2800);
    else if (reason === 'timeout') toast(`确认超时：已按拒绝处理（${toolLabel}）`, 'warn', 4200);
    else if (data.approved) toast(`已允许执行：${toolLabel}`, 'success', 2600);
    else toast(`已拒绝：${toolLabel}，该步骤将被跳过`, 'info', 3000);
  }

  function handleTaskEvent(taskId, ev) {
    const tstate = state.taskStates.get(taskId);
    if (!tstate || !ev || typeof ev !== 'object') return;
    const type = ev.type;
    const data = ev.data || {};
    const result = applyEvent(tstate, ev);
    if (!result.changed) return;
    const terminal = result.terminal;
    const isCurrent = !!state.activeSessionId && (tstate.sessionId === state.activeSessionId || !tstate.sessionId);

    if (type === 'confirm.resolved') handleConfirmResolved(tstate, data);

    if (terminal) {
      finalizeItems(tstate);
      tstate.live = false;
      if (tstate.confirm && !tstate.confirm.resolved) {
        tstate.confirm = {
          ...tstate.confirm,
          resolved: true,
          approved: false,
          reason: tstate.status === 'cancelled' ? 'cancelled' : 'timeout',
          submitted: null,
        };
      }
      if (state.confirmModal && state.confirmModal.taskId === taskId) closeConfirmModalForTask(taskId);
    }

    if (isCurrent) {
      renderMessages({ scroll: 'auto' });
      if (type === 'artifact.created' || type === 'step.finished' || terminal || type === 'confirm.resolved') {
        refreshArtifacts();
      }
      if (type === 'session.updated' || terminal) renderSessions();
      updateComposer();
    } else {
      refreshArtifacts();
      renderSessions();
    }

    if (type === 'confirm.required') {
      if (tstate.confirm && !tstate.confirm.resolved && !isConfirmExpired(tstate.confirm)) {
        if (!state.confirmModal) openConfirmModal(tstate);
        else updateConfirmModal();
      } else if (tstate.confirm && !tstate.confirm.resolved) {
        // 已过期：等 confirm.resolved(timeout) 收尾，内联卡片保持禁用
        renderMessages({ scroll: 'none' });
      }
      announce('任务需要你的确认，请查看确认弹窗');
    }

    if (terminal) {
      if (tstate.status === 'completed') toast('演示文稿已生成，可在产物面板预览与下载', 'success', { timeout: 3200 });
      else if (tstate.status === 'failed') toast(`任务失败：${tstate.error || '未知错误'}`, 'error', { timeout: 6000 });
      else if (tstate.status === 'cancelled') toast('任务已取消，已生成的产物会保留', 'info', { timeout: 3000 });
      finishTask(tstate);
    }
  }

  /* ======================================================================
   * 14. 会话切换与恢复
   * ====================================================================== */

  function normalizeSession(sess) {
    const s = sess || {};
    return {
      ...s,
      messages: Array.isArray(s.messages) ? s.messages : [],
      artifacts: Array.isArray(s.artifacts) ? s.artifacts : [],
      tasks: Array.isArray(s.tasks) ? s.tasks : [],
      files: Array.isArray(s.files) ? s.files : [],
    };
  }

  function isSessionEmpty(sess) {
    if (!sess) return true;
    return (!Array.isArray(sess.messages) || sess.messages.length === 0)
      && (!Array.isArray(sess.tasks) || sess.tasks.length === 0)
      && !sess.latest_task_id;
  }

  function setHash(sessionId) {
    try {
      const url = new URL(window.location.href);
      url.hash = sessionId ? 's=' + encodeURIComponent(sessionId) : '';
      const next = url.pathname + url.search + url.hash;
      window.history.replaceState(null, '', next);
    } catch (_) { /* ignore */ }
  }
  function parseHash() {
    const raw = String(window.location.hash || '').replace(/^#/, '');
    if (!raw) return null;
    const match = /(?:^|&)s=([^&]+)/.exec(raw);
    if (!match) return null;
    try { return decodeURIComponent(match[1]); } catch (_) { return match[1]; }
  }

  function clearSessionScopedState() {
    closeSubscription();
    state.taskStates.clear();
    state.taskOrder = [];
    state.previewText.clear();
    state.collapsedPlans.clear();
    state.selectedArtifactId = null;
    state.selectionExplicit = false;
    state.dismissedConfirm = null;
    state.confirmModal = null;
    state.confirmReturnFocus = null;
    const confirmLayer = $('confirmModal');
    if (confirmLayer) confirmLayer.hidden = true;
    closePreviewModal({ restoreFocus: false });
    state.sessionError = null;
    state.sessionLoading = false;
    state.sendError = null;
    const box = $('composerError');
    if (box) box.hidden = true;
    const composer = $('composer');
    if (composer) composer.classList.remove('has-error');
    const pv = $('previewSection');
    if (pv) { pv.dataset.sig = ''; pv.innerHTML = ''; }
    const al = $('artifactListSection');
    if (al) { al.dataset.sig = ''; al.innerHTML = ''; }
    const stream = $('messageStream');
    if (stream) stream.innerHTML = '';
  }

  async function hydrateSessionTasks(sess) {
    const tasks = Array.isArray(sess && sess.tasks) ? sess.tasks : [];
    const ids = tasks.map((t) => t && t.id).filter(Boolean);
    // 丢弃不属于当前会话的任务状态（本地刚创建的任务除外）
    for (const id of Array.from(state.taskStates.keys())) {
      const ts = state.taskStates.get(id);
      if (!ts.local && ids.indexOf(id) === -1) state.taskStates.delete(id);
    }
    const order = ids.slice();
    for (const [id, ts] of state.taskStates) {
      if (ts && ts.local && order.indexOf(id) === -1) order.push(id);
    }
    state.taskOrder = order;

    const jobs = tasks.map(async (item) => {
      if (!item || !item.id) return;
      const existing = state.taskStates.get(item.id) || null;
      const listStatus = normalizeStatus(item.status);
      const needFetch = !existing
        || !!existing.loadError
        || isLiveStatus(existing.status)
        || existing.status !== listStatus;
      if (!needFetch) return;
      try {
        const data = await API.getTask(item.id);
        if (state.activeSessionId && state.session && state.session.id !== state.activeSessionId) return;
        const snap = data && data.task;
        if (!snap || !snap.id) throw new Error('任务数据缺失');
        if (!existing) {
          const ts = taskStateFromSnapshot(snap, {});
          ts.live = isLiveStatus(ts.status);
          state.taskStates.set(item.id, ts);
        } else {
          existing.loadError = null;
          applySnapshot(snap, { live: isLiveStatus(snap.status) });
        }
      } catch (err) {
        const base = existing || createEmptyTaskState({
          id: item.id,
          instruction: item.instruction || '',
          skill_id: item.skill_id || null,
          created_at: item.created_at || null,
          status: listStatus,
        }, {});
        base.loadError = (err && err.message) || '任务详情加载失败';
        base.status = base.status || listStatus;
        state.taskStates.set(item.id, base);
      }
    });
    await Promise.all(jobs);
  }

  async function openSession(sessionId, options) {
    const opts = options || {};
    if (!sessionId || state.sessions.some(s => s.id === sessionId && s.folder === 'trash')) return false;
    const quiet = !!opts.quiet;
    const force = !!opts.force;

    // 已加载的当前会话：非强制刷新时直接返回
    if (state.activeSessionId === sessionId && state.session && state.session.id === sessionId && !state.sessionError && !force) {
      if (isSidebarOverlay()) closeSidebarDrawer();
      return true;
    }

    const switching = state.activeSessionId !== sessionId;
    if (switching) {
      clearSessionScopedState();
      state.session = null;
      state.sessionError = null;
    } else {
      closeSubscription();
      state.sessionError = null;
    }
    state.activeSessionId = sessionId;
    setHash(sessionId);
    renderSessions();
    state.sessionLoading = true;
    renderMessages({ scroll: 'none' });
    updateComposer();
    if (isSidebarOverlay()) closeSidebarDrawer();

    try {
      const data = await API.getSession(sessionId);
      if (state.activeSessionId !== sessionId) return false;
      const sess = data && data.session;
      if (!sess || !sess.id) throw new Error('会话数据缺失，请稍后重试');
      state.session = normalizeSession(sess);
      state.sessionLoading = false;
      await hydrateSessionTasks(state.session);
      if (state.activeSessionId !== sessionId) return false;
      syncSessionArtifactsFromTasks();
      ensureArtifactSelection();
      renderMessages({ scroll: 'bottom' });
      refreshArtifacts();
      renderSessions();
      updateComposer();
      maybeOpenPendingConfirm();
      const run = currentRunningTask();
      if (run && !state.subscription && !run.finishedHandled) {
        run.live = true;
        subscribeTask(run.id, Number(run.lastSeq) || 0);
      }
      if (isSessionEmpty(state.session) && !run) {
        setTimeout(() => { if (state.activeSessionId === sessionId) focusInput(); }, 60);
      }
      return true;
    } catch (err) {
      if (state.activeSessionId !== sessionId) return false;
      state.sessionLoading = false;
      if (err instanceof ApiError && err.status === 404) {
        state.activeSessionId = null;
        state.session = null;
        state.sessionError = null;
        setHash(null);
        state.sessions = state.sessions.filter((s) => s.id !== sessionId);
        renderSessions();
        renderMessages({ scroll: 'none' });
        refreshArtifacts();
        updateComposer();
        if (!quiet) toast('会话不存在或已被删除', 'warn', 3000);
        loadSessions({ silent: true });
        return false;
      }
      state.sessionError = (err && err.message) || '会话加载失败';
      renderMessages({ scroll: 'none' });
      updateComposer();
      if (!quiet) toast(state.sessionError, 'error');
      if (err instanceof ApiError && err.status === 0) loadHealth({ silent: true });
      return false;
    }
  }

  async function refreshActiveSession(options) {
    const opts = options || {};
    const sid = state.activeSessionId;
    if (!sid) return;
    try {
      const data = await API.getSession(sid);
      if (state.activeSessionId !== sid) return;
      const sess = data && data.session;
      if (!sess || !sess.id) return;
      state.session = normalizeSession(sess);
      await hydrateSessionTasks(state.session);
      if (state.activeSessionId !== sid) return;
      syncSessionArtifactsFromTasks();
      ensureArtifactSelection();
      // 服务端刷新（终态收尾、重试、取消后等）：用户原本在底部则继续跟随到底，向上翻阅时保持当前位置
      renderMessages({ scroll: 'auto' });
      refreshArtifacts();
      renderSessions();
      updateComposer();
      maybeOpenPendingConfirm();
      const run = currentRunningTask();
      if (run && !state.subscription && !run.finishedHandled) {
        run.live = true;
        subscribeTask(run.id, Number(run.lastSeq) || 0);
      }
    } catch (err) {
      if (!opts.silent) toast((err && err.message) || '刷新会话失败', 'warn');
      if (err instanceof ApiError && err.status === 0) loadHealth({ silent: true });
    }
  }

  function goHome() {
    closeSubscription();
    clearSessionScopedState();
    state.activeSessionId = null;
    state.session = null;
    state.sessionError = null;
    state.sessionLoading = false;
    setHash(null);
    renderSessions();
    renderMessages({ scroll: 'none' });
    refreshArtifacts();
    updateComposer();
    focusInput();
  }

  async function createNewSession() {
    chooseFolder('active');
    if (state.creatingSession) return;
    closeSidebarDrawer();
    // 当前已是空会话：直接复用并聚焦输入框
    if (state.activeSessionId && state.session && isSessionEmpty(state.session) && !currentRunningTask()) {
      focusInput();
      return;
    }
    state.creatingSession = true;
    setNewSessionLoading(true);
    try {
      const data = await API.createSession({});
      const sess = data && data.session;
      if (!sess || !sess.id) throw new Error('创建会话失败：响应缺少会话信息');
      const item = {
        id: sess.id,
        title: sess.title || '新会话',
        created_at: sess.created_at || new Date().toISOString(),
        updated_at: sess.updated_at || sess.created_at || new Date().toISOString(),
        version: 0,
        deck_title: null,
        message_count: 0,
        artifact_count: 0,
        latest_task_id: null,
      };
      state.sessions = [item, ...state.sessions.filter((s) => s.id !== sess.id)];
      state.sessionsLoaded = true;
      await openSession(sess.id, { quiet: true, force: true });
      focusInput();
      announce('已新建会话');
    } catch (err) {
      const msg = (err && err.message) || '新建会话失败，请稍后重试';
      toast(msg, 'error');
      if (err instanceof ApiError && err.status === 0) loadHealth({ silent: true });
    } finally {
      state.creatingSession = false;
      setNewSessionLoading(false);
    }
  }

  function setNewSessionLoading(on) {
    const b1 = $('btnNewSession');
    const b2 = $('btnNewSessionSide');
    if (b1) {
      b1.disabled = !!on;
      b1.classList.toggle('is-loading', !!on);
    }
    if (b2) b2.disabled = !!on;
  }

  /* ======================================================================
   * 15. 任务动作
   * ====================================================================== */

  function emptyLocalSession(sessionId, instruction) {
    const now = new Date().toISOString();
    return {
      id: sessionId,
      title: truncateText(instruction || '新会话', 24),
      created_at: now,
      updated_at: now,
      version: 0,
      deck_title: null,
      messages: [],
      files: [],
      artifacts: [],
      latest_task_id: null,
      tasks: [],
    };
  }

  document.addEventListener('click', event => {
    const button = event.target.closest('[data-edit]');
    if (!button) return;
    const sid = state.activeSessionId;
    window.openDeckEditor(button.dataset.edit, API, async edit => {
      if (sid !== state.activeSessionId) throw Error('请返回原会话');
      return sendTask(edit, button.dataset.theme);
    });
  });

  async function sendTask(edit, theme) {
    if (state.sending) return;
    const input = $('promptInput');
    if (!input) return;
    const instruction = edit ? `保存编辑稿（${edit.slides.length} 页）` : String(input.value || '').trim();
    if (!instruction) {
      showComposerError('请先描述你想做的 PPT 任务');
      updateComposer();
      focusInput();
      return;
    }
    if (instruction.length > MAX_INPUT_LEN) {
      showComposerError(`任务描述过长（${instruction.length} 字），请控制在 ${MAX_INPUT_LEN} 字以内`);
      updateComposer();
      return;
    }
    const running = currentRunningTask();
    if (running) {
      showComposerError('当前任务执行中，请稍候或取消后再发送新任务');
      updateComposer();
      return;
    }
    if (state.sessionLoading || state.sessionError) return;

    const lastMode = state.sessions.find(s => s.id === state.activeSessionId)?.last_mode;
    if (!edit && lastMode && state.health && lastMode !== state.health.mode &&
        !confirm('该会话来自另一种模型模式。继续会沿用之前的内容与素材，是否继续？')) return;
    const skillId = theme || state.selectedSkillId || null;
    const sampleIds = edit ? [] : Array.from(state.selectedSampleIds);
    const sampleNames = sampleIds.map((id) => {
      const s = sampleById(id);
      return s ? s.name : id;
    });
    const payload = { instruction, edit, skill_id: skillId, sample_ids: sampleIds };
    if (state.activeSessionId) payload.session_id = state.activeSessionId;

    state.sending = true;
    clearComposerError();
    updateComposer();

    try {
      const data = await API.createTask(payload);
      const task = data && data.task;
      if (!task || !task.id) throw new Error('创建任务失败：响应缺少任务信息');

      const sid = task.session_id || state.activeSessionId;
      if (sid && state.activeSessionId !== sid) {
        // 无会话直接发任务：后端已自动建会话
        if (state.activeSessionId) clearSessionScopedState();
        state.activeSessionId = sid;
        setHash(sid);
      }
      if (sid && (!state.session || state.session.id !== sid)) {
        state.session = emptyLocalSession(sid, instruction);
      }

      const tstate = createEmptyTaskState({
        id: task.id,
        session_id: sid,
        instruction: task.instruction || instruction,
        status: task.status || 'queued',
        skill_id: task.skill_id || skillId,
        created_at: task.created_at || new Date().toISOString(),
      }, { sampleNames, sampleIds, requestSkillId: skillId, local: true });
      tstate.local = true;
      tstate.live = true;
      state.taskStates.set(task.id, tstate);
      if (!state.taskOrder.includes(task.id)) state.taskOrder.push(task.id);

      if (state.session) {
        const now = new Date().toISOString();
        if (!Array.isArray(state.session.tasks)) state.session.tasks = [];
        if (!state.session.tasks.some((t) => t && t.id === task.id)) {
          state.session.tasks.push({
            id: task.id,
            instruction,
            status: tstate.status,
            created_at: task.created_at || now,
            finished_at: null,
          });
        }
        if (!Array.isArray(state.session.messages)) state.session.messages = [];
        state.session.messages.push({ role: 'user', content: instruction, at: now, task_id: task.id });
        state.session.latest_task_id = task.id;
        if (!state.session.title || state.session.title === '新会话') {
          state.session.title = truncateText(instruction, 24);
        }
      }

      // 清空输入与素材选择（风格保留，方便连续生成）
      if (!edit) input.value = '';
      autoGrowInput();
      if (!edit) state.selectedSampleIds.clear();
      state.sendError = null;
      renderSamples();
      renderMessages({ scroll: 'bottom' });
      refreshArtifacts();
      renderSessions();
      updateComposer();
      announce('任务已提交，Agent 正在规划执行步骤');

      // 后台刷新会话列表（标题 / 最新任务等）
      loadSessions({ silent: true });

      // 建立实时订阅：新任务从 after=0 开始
      subscribeTask(task.id, 0);
      return true;
    } catch (err) {
      if (edit) throw err;
      const msg = (err && err.message) || '发送失败，请稍后重试';
      showComposerError(msg);
      updateComposer();
      toast(msg, 'error');
      if (err instanceof ApiError) {
        if (err.status === 409) {
          // 会话中已有运行中的任务：重新同步会话，挂上运行中任务的 SSE
          await loadSessions({ silent: true });
          if (state.activeSessionId) await openSession(state.activeSessionId, { force: true, quiet: true });
        } else if (err.status === 404 && payload.session_id) {
          state.activeSessionId = null;
          state.session = null;
          setHash(null);
          await loadSessions({ silent: true });
          renderMessages({ scroll: 'none' });
          updateComposer();
        } else if (err.status === 0) {
          loadHealth({ silent: true });
        }
      }
    } finally {
      state.sending = false;
      updateComposer();
    }
  }

  function scheduleCancelFallback(taskId, attempt) {
    const n = attempt || 1;
    setTimeout(async () => {
      const ts = state.taskStates.get(taskId);
      if (!ts || !isLiveStatus(ts.status) || ts.finishedHandled) return;
      try {
        const data = await API.getTask(taskId);
        const snap = data && data.task;
        if (!snap || !snap.id) return;
        applySnapshot(snap, { live: isLiveStatus(snap.status) });
        const cur = state.taskStates.get(taskId);
        if (!cur) return;
        refreshArtifacts();
        renderMessages({ scroll: 'auto' });
        updateComposer();
        if (isTerminalStatus(cur.status)) {
          finalizeItems(cur);
          finishTask(cur);
        } else if (n < 2) {
          scheduleCancelFallback(taskId, n + 1);
        }
      } catch (_) {
        // 由 SSE / 轮询兜底
        if (n < 2) scheduleCancelFallback(taskId, n + 1);
      }
    }, n === 1 ? 5000 : 3500);
  }

  async function cancelTask(taskId) {
    const ts = state.taskStates.get(taskId);
    if (!ts) return;
    if (!isLiveStatus(ts.status) || ts.cancelRequested) return;
    ts.cancelRequested = true;
    renderMessages({ scroll: 'none' });
    updateComposer();
    announce('正在取消任务');
    try {
      await API.cancelTask(taskId);
      toast('已请求取消任务，等待服务端收尾…', 'info', { timeout: 2600 });
      scheduleCancelFallback(taskId);
    } catch (err) {
      ts.cancelRequested = false;
      const msg = (err && err.message) || '取消任务失败';
      toast(msg, 'error');
      if (err instanceof ApiError && (err.status === 409 || err.status === 404)) {
        await reloadTaskSnapshot(taskId);
        await refreshActiveSession({ silent: true });
      } else if (err instanceof ApiError && err.status === 0) {
        loadHealth({ silent: true });
      }
      renderMessages({ scroll: 'none' });
      updateComposer();
    }
  }

  function scheduleConfirmFallback(taskId, confirmId) {
    const check = (attempt) => {
      setTimeout(async () => {
        const ts = state.taskStates.get(taskId);
        const c = ts && ts.confirm;
        if (!ts || !c || c.confirmId !== confirmId || c.resolved) return;
        try {
          const data = await API.getTask(taskId);
          const snap = data && data.task;
          if (!snap || !snap.id) return;
          const snapConfirm = snap.confirm;
          if (!snapConfirm || snapConfirm.confirm_id !== confirmId || isTerminalStatus(normalizeStatus(snap.status))) {
            applySnapshot(snap, { live: isLiveStatus(snap.status) });
            const cur = state.taskStates.get(taskId);
            if (!cur) return;
            refreshArtifacts();
            renderMessages({ scroll: 'none' });
            updateComposer();
            if (isTerminalStatus(cur.status)) {
              finalizeItems(cur);
              finishTask(cur);
            }
          } else if (attempt < 2) {
            check(attempt + 1);
          }
        } catch (_) {
          if (attempt < 2) check(attempt + 1);
        }
      }, attempt === 1 ? 3200 : 2400);
    };
    check(1);
  }

  async function confirmAction(approve, taskId, confirmId) {
    const ts = taskId ? state.taskStates.get(taskId) : null;
    const c = ts && ts.confirm;
    if (!ts || !c || c.confirmId !== confirmId) {
      const info = pendingConfirmInfo();
      if (info && info.confirm.confirmId === confirmId) {
        return confirmAction(approve, info.tstate.id, confirmId);
      }
      toast('该确认已失效或已被处理', 'warn', 2600);
      return;
    }
    if (c.resolved || c.submitted) return;
    if (isConfirmExpired(c)) {
      toast('确认已超时，请稍候查看任务状态', 'warn', 2600);
      updateConfirmModal();
      renderMessages({ scroll: 'none' });
      return;
    }
    c.submitted = approve ? 'approve' : 'deny';
    c.approved = !!approve;
    state.dismissedConfirm = null;
    if (state.confirmModal && state.confirmModal.taskId === taskId) updateConfirmModal();
    renderMessages({ scroll: 'none' });

    try {
      await API.confirmTask(taskId, { confirm_id: confirmId, approve: !!approve });
      // 等待 confirm.resolved；若事件丢失则用 GET 任务兜底
      scheduleConfirmFallback(taskId, confirmId);
    } catch (err) {
      if (state.taskStates.get(taskId) === ts && ts.confirm === c) {
        c.submitted = null;
        c.approved = undefined;
      }
      const msg = (err && err.message) || '确认提交失败';
      toast(msg, 'error');
      if (err instanceof ApiError && (err.status === 409 || err.status === 404)) {
        await reloadTaskSnapshot(taskId);
        await refreshActiveSession({ silent: true });
      } else if (err instanceof ApiError && err.status === 0) {
        loadHealth({ silent: true });
      }
      updateConfirmModal();
      renderMessages({ scroll: 'none' });
    }
  }

  async function reloadTaskSnapshot(taskId) {
    const ts = state.taskStates.get(taskId);
    if (!ts) return null;
    try {
      const data = await API.getTask(taskId);
      const snap = data && data.task;
      if (!snap || !snap.id) return null;
      const fresh = applySnapshot(snap, { live: isLiveStatus(snap.status) });
      refreshArtifacts();
      renderMessages({ scroll: 'auto' });
      updateComposer();
      if (fresh && isTerminalStatus(fresh.status)) {
        finalizeItems(fresh);
        finishTask(fresh);
      }
      return fresh;
    } catch (err) {
      return null;
    }
  }

  async function reloadTask(taskId) {
    const ts = state.taskStates.get(taskId);
    if (!ts) return;
    ts.loadError = null;
    renderMessages({ scroll: 'none' });
    try {
      const data = await API.getTask(taskId);
      const snap = data && data.task;
      if (!snap || !snap.id) throw new Error('任务详情缺失');
      const fresh = applySnapshot(snap, { live: isLiveStatus(snap.status) });
      if (!fresh) throw new Error('任务详情缺失');
      refreshArtifacts();
      renderMessages({ scroll: 'auto' });
      updateComposer();
      if (isLiveStatus(fresh.status) && !state.subscription && !fresh.finishedHandled) {
        fresh.live = true;
        subscribeTask(fresh.id, Number(fresh.lastSeq) || 0);
      }
      if (isTerminalStatus(fresh.status)) {
        finalizeItems(fresh);
        finishTask(fresh);
      }
    } catch (err) {
      ts.loadError = (err && err.message) || '任务详情加载失败';
      renderMessages({ scroll: 'none' });
      toast(ts.loadError, 'error');
    }
  }

  function togglePlan(taskId) {
    if (state.collapsedPlans.has(taskId)) state.collapsedPlans.delete(taskId);
    else state.collapsedPlans.add(taskId);
    renderMessages({ scroll: 'none' });
  }

  function selectArtifact(artifactId, options) {
    const opts = options || {};
    if (!artifactId) return;
    // 旧版本产物（已被同 kind 的新版本取代）会映射到当前产物。
    const art = resolveArtifact(artifactId);
    if (!art) {
      toast('该产物尚未同步到产物列表，请稍后重试', 'warn', 2600);
      return;
    }
    if (opts.explicit !== false) state.selectionExplicit = true;
    state.selectedArtifactId = art.id;
    if (isArtifactsOverlay()) document.body.classList.add('artifacts-open');
    else document.body.classList.remove('artifacts-collapsed');
    syncArtifactToggle();
    renderArtifactsPanel();
    const ps = $('panelScroll');
    if (ps) {
      try { ps.scrollTo({ top: 0, behavior: scrollBehavior() }); } catch (_) { ps.scrollTop = 0; }
    }
  }

  function onPreviewArtifact(artifactId) {
    const art = resolveArtifact(artifactId);
    if (!art) { toast('预览尚未就绪，请稍候', 'warn', 2600); return; }
    if (art.kind === 'preview') {
      selectArtifact(art.id, { explicit: true });
      openPreviewModal(art);
    } else {
      selectArtifact(art.id, { explicit: true });
    }
  }

  function onExpandPreview(artifactId) {
    const art = resolveArtifact(artifactId);
    if (!art || art.kind !== 'preview') return;
    openPreviewModal(art);
  }

  function retryTextPreview(artifactId) {
    if (!artifactId) return;
    state.previewText.delete(artifactId);
    renderPreviewSection();
  }

  async function copyText(text) {
    const value = String(text || '');
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(value);
        return true;
      }
    } catch (_) { /* fall through */ }
    try {
      const ta = document.createElement('textarea');
      ta.value = value;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.left = '-9999px';
      ta.style.top = '0';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch (_) { ok = false; }
      ta.remove();
      return ok;
    } catch (_) {
      return false;
    }
  }

  async function copySummary(taskId) {
    const ts = state.taskStates.get(taskId);
    if (!ts) return;
    const deckTitle = (ts.plan && ts.plan.title) || (state.session && state.session.deck_title) || '';
    const pieces = [];
    if (deckTitle) pieces.push(`《${deckTitle}》`);
    if (ts.summary) pieces.push(ts.summary);
    const text = pieces.join('\n\n') || ts.summary || '（暂无总结内容）';
    const ok = await copyText(text);
    if (ok) toast('总结已复制到剪贴板', 'success', { timeout: 2200 });
    else toast('复制失败，请手动选择文本复制', 'warn', 2800);
  }

  /* ======================================================================
   * 16. 事件绑定与初始化
   * ====================================================================== */

  function bindMediaListeners() {
    const onChange = () => {
      if (!isArtifactsOverlay()) document.body.classList.remove('artifacts-open');
      if (!isSidebarOverlay()) closeSidebarDrawer();
      syncArtifactToggle();
    };
    try {
      if (mqArtifacts.addEventListener) {
        mqArtifacts.addEventListener('change', onChange);
        mqSidebar.addEventListener('change', onChange);
      } else {
        mqArtifacts.addListener(onChange);
        mqSidebar.addListener(onChange);
      }
    } catch (_) { /* 旧浏览器忽略 */ }
  }

  function trapFocus(event, root) {
    if (!root) return;
    const nodes = Array.from(root.querySelectorAll('button:not([disabled]), a[href], textarea, input, [tabindex]:not([tabindex="-1"])'))
      .filter((el) => !el.hidden && (el.offsetParent !== null || el.getClientRects().length > 0));
    if (!nodes.length) return;
    const first = nodes[0];
    const last = nodes[nodes.length - 1];
    if (!root.contains(document.activeElement)) {
      event.preventDefault();
      first.focus();
      return;
    }
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  function handleEscape() {
    const confirmLayer = $('confirmModal');
    if (confirmLayer && !confirmLayer.hidden) { dismissConfirmModal(); return; }
    const previewLayer = $('previewModal');
    if (previewLayer && !previewLayer.hidden) { closePreviewModal(); return; }
    const adv = $('advancedBox');
    if (adv && adv.open) { adv.open = false; return; }
    if (isSidebarOverlay() && document.body.classList.contains('sidebar-open')) { closeSidebarDrawer(); return; }
    if (isArtifactsOverlay() && document.body.classList.contains('artifacts-open')) { closeArtifactsPanel(); return; }
  }

  function onDocumentClick(event) {
    // 1) 弹窗遮罩（data-close）
    const closer = event.target.closest ? event.target.closest('[data-close]') : null;
    if (closer) {
      const which = closer.getAttribute('data-close');
      if (which === 'confirm') dismissConfirmModal();
      else if (which === 'preview') closePreviewModal();
      return;
    }
    // 2) 点击「高级信息」以外区域时收起 popover
    const adv = $('advancedBox');
    if (adv && adv.open && !adv.contains(event.target)) adv.open = false;

    // 3) data-action 委托
    const trigger = event.target.closest ? event.target.closest('[data-action]') : null;
    if (!trigger) return;
    if (trigger.disabled) return;
    const action = trigger.getAttribute('data-action');
    switch (action) {
      case 'toggle-sample': toggleSample(trigger.getAttribute('data-sample-id')); break;
      case 'select-skill': selectSkill(trigger.getAttribute('data-skill-id')); break;
      case 'new-session': createNewSession(); break;
      case 'manage': manageSession(trigger.dataset.sessionId); break;
      case 'open-session': if (folder === 'trash') { manageSession(trigger.dataset.sessionId); break; } openSession(trigger.getAttribute('data-session-id')); break;
      case 'toggle-plan': togglePlan(trigger.getAttribute('data-task-id')); break;
      case 'cancel-task': cancelTask(trigger.getAttribute('data-task-id')); break;
      case 'confirm-approve': confirmAction(true, trigger.getAttribute('data-task-id'), trigger.getAttribute('data-confirm-id')); break;
      case 'confirm-deny': confirmAction(false, trigger.getAttribute('data-task-id'), trigger.getAttribute('data-confirm-id')); break;
      case 'reload-task': reloadTask(trigger.getAttribute('data-task-id')); break;
      case 'select-artifact': selectArtifact(trigger.getAttribute('data-artifact-id'), { explicit: true }); break;
      case 'preview-artifact': onPreviewArtifact(trigger.getAttribute('data-artifact-id')); break;
      case 'expand-preview': onExpandPreview(trigger.getAttribute('data-artifact-id')); break;
      case 'open-artifacts': openArtifactsPanel(); break;
      case 'copy-summary': copySummary(trigger.getAttribute('data-task-id')); break;
      case 'retry-text': retryTextPreview(trigger.getAttribute('data-artifact-id')); break;
      case 'retry-sessions': loadSessions({ silent: false }); break;
      case 'fill-example': fillExample(trigger.getAttribute('data-skill-id') || null); break;
      default: break;
    }
  }

  function showInputs() {
    const files = state.session?.files || [];
    $('attachedFiles').textContent = files.length ? '会话文件 · ' + files.map(f => f.name).join('、') : '';
    $('uploadStatus').textContent = '';
  }

  async function uploadInputs(event) {
    const files = Array.from(event.target.files);
    event.target.value = '';
    if (!files.length) return;
    const status = $('uploadStatus');
    if (files.length > 8 || files.some(f => f.size > 20 * 1024 * 1024)) {
      status.textContent = '每次最多 8 个文件，每个不超过 20 MB';
      return;
    }
    if (currentRunningTask()) { status.textContent = '请等待本次任务完成'; return; }
    event.target.disabled = true;
    try {
      if (!state.activeSessionId) await createNewSession();
      const sid = state.activeSessionId;
      if (!sid || !state.session) throw Error('请先创建会话');
      if (files.some(f => state.session.files?.some(item => item.name === f.name))
          && !confirm('会话中存在同名文件，是否替换会话中的副本？')) return;
      const body = new FormData();
      files.forEach(f => body.append('file', f));
      status.textContent = '正在导入…';
      const response = await fetch('/api/sessions/' + encodeURIComponent(sid) + '/files', {method:'POST',body});
      const result = await response.json();
      if (!response.ok) throw Error(result.error?.message || '文件导入失败');
      if (sid !== state.activeSessionId) return;
      const byName = new Map((state.session.files || []).map(f => [f.name,f]));
      result.files.forEach(f => byName.set(f.name,f));
      state.session.files = Array.from(byName.values());
      showInputs();
      updateComposer();
      status.textContent = '已加入当前会话。请在任务中说明如何使用这些资料。';
    } catch (error) { status.textContent = error.message; }
    finally { event.target.disabled = false; }
  }

  const tutorial = [
    ['从一句话开始','写清主题、听众和页数。下面的示例只在你点击后填入。未配置密钥时，离线试做将使用模拟内容，不会请求真实模型。'],
    ['选择素材与风格','点「素材」上传文件或选择示例数据，点「风格」匹配或创建技能。自由描述语气、配色与结构，生成前可随时更换。'],
    ['查看执行与修复','生成后展开步骤，查看读表、计算、渲染和校验过程。遇到需要确认的操作时，可批准或拒绝。'],
    ['编辑、排练与交付','从最新成品进入编辑文稿，拖动排序或重新生成单页。排练时可分配时间、下载讲稿。历史成品可在会话内查看，暂时不用的会话可以归档。']
  ];
  function bindWorkspace() {
    $('inputFiles').onchange = uploadInputs;
    let tip = 0;
    function renderTip(n) {
      tip = n;
      $('guideHeading').textContent = tutorial[n][0];
      $('guideText').textContent = tutorial[n][1];
      $('guideProgress').value = n+1;
      $('prevTip').disabled = n === 0;
      $('nextTip').textContent = n === tutorial.length-1 ? '开始创作' : '下一步';
      $('examples').hidden = n !== 0;
    }
    $('prevTip').onclick = () => renderTip(tip-1);
    $('nextTip').onclick = () => {
      if (tip < tutorial.length-1) renderTip(tip+1);
      else { $('guide').close(); focusInput(); }
    };
    function open(id) {
      for (const modal of document.querySelectorAll('.ym-dialog[open]')) modal.close();
      if (id === 'guide') renderTip(0);
      if (id === 'materialPicker') showInputs();
      if (id === 'preferences') {
        const h = state.health;
        $('modelInfo').textContent = h ? `页鸣 v${h.version} · ${h.mode === 'fake' ? '离线演示' : h.model}` : '正在连接';
        $('sourceConfig').hidden = !!window.yeming;
        $('openWorks').hidden = !window.yeming;
      }
      $(id).showModal();
    }
    for (const modal of document.querySelectorAll('.ym-dialog')) modal.onkeydown = event => event.stopPropagation();
    for (const button of document.querySelectorAll('[data-show]')) button.onclick = () => open(button.dataset.show);
    for (const button of document.querySelectorAll('[data-config]')) button.onclick = () => {
      if (!window.yeming) return open('preferences');
      if (currentRunningTask()) return alert('请先等待任务结束再修改模型设置');
      button.closest('dialog').close();
      window.yeming.settings();
    };
    $('openWorks').onclick = () => window.yeming?.files();
    for (const id of ['enterSend','reopen']) {
      const box = $(id);
      box.checked = window.yeming ? window.yeming.defaults[id] !== false : localStorage.getItem(id) !== 'false';
      box.onchange = () => window.yeming ? window.yeming.preference(id, box.checked) : localStorage.setItem(id, String(box.checked));
    }
    $('autoStyle').onclick = () => {
      state.selectedSkillId = null;
      renderSkills();
      renderSkillHint();
    };
  }
  function bindEvents() {
    bindWorkspace();
    window.bindLibrary({api:API, current:currentSkillId, refresh:loadSkills, choose:selectSkill});
    document.querySelectorAll('[data-folder]').forEach(b => b.onclick = () => chooseFolder(b.dataset.folder));
    // 全局委托
    document.addEventListener('click', onDocumentClick);

    // 顶部栏
    const btnMenu = $('btnMenu');
    if (btnMenu) btnMenu.addEventListener('click', openSidebarDrawer);
    const btnCloseSidebar = $('btnCloseSidebar');
    if (btnCloseSidebar) btnCloseSidebar.addEventListener('click', closeSidebarDrawer);
    const sidebarBackdrop = $('sidebarBackdrop');
    if (sidebarBackdrop) sidebarBackdrop.addEventListener('click', closeSidebarDrawer);

    const healthPill = $('healthPill');
    if (healthPill) healthPill.onclick = () => state.health?.mode === 'fake' ? $('guideBanner').click() : onHealthClick();

    const btnNewSession = $('btnNewSession');
    if (btnNewSession) btnNewSession.addEventListener('click', createNewSession);
    const btnNewSessionSide = $('btnNewSessionSide');
    if (btnNewSessionSide) btnNewSessionSide.addEventListener('click', createNewSession);

    // 产物面板开关 / 收起
    const btnArtifacts = $('btnArtifacts');
    if (btnArtifacts) {
      btnArtifacts.addEventListener('click', () => {
        if (isArtifactsOverlay()) document.body.classList.toggle('artifacts-open');
        else document.body.classList.toggle('artifacts-collapsed');
        syncArtifactToggle();
      });
    }
    const btnCollapsePanel = $('btnCollapsePanel');
    if (btnCollapsePanel) btnCollapsePanel.addEventListener('click', closeArtifactsPanel);
    const btnClosePanel = $('btnClosePanel');
    if (btnClosePanel) btnClosePanel.addEventListener('click', closeArtifactsPanel);
    const artifactsBackdrop = $('artifactsBackdrop');
    if (artifactsBackdrop) artifactsBackdrop.addEventListener('click', closeArtifactsPanel);

    // 空状态：示例提示词卡片
    const promptGrid = $('promptGrid');
    if (promptGrid) {
      promptGrid.addEventListener('click', (event) => {
        const card = event.target.closest ? event.target.closest('.prompt-card') : null;
        if (card) { $('guide').close(); applyPromptCard(card); }
      });
    }

    // 输入区
    const input = $('promptInput');
    if (input) {
      input.addEventListener('input', () => {
        autoGrowInput();
        if (state.sendError) clearComposerError();
        updateComposer();
      });
      input.addEventListener('keydown', (event) => {
        if (event.key !== 'Enter') return;
        if (event.isComposing || event.keyCode === 229) return;
        if (event.shiftKey || !$('enterSend').checked) return;
        event.preventDefault();
        const running = currentRunningTask();
        if (running) {
          if (String(input.value || '').trim()) toast('当前任务执行中，请稍候或取消', 'warn', 2400);
          return;
        }
        if (state.sending) return;
        const sendBtn = $('sendBtn');
        if (sendBtn && sendBtn.disabled) {
          if (!String(input.value || '').trim()) {
            showComposerError('请先描述你想做的 PPT 任务');
            updateComposer();
          }
          return;
        }
        sendTask();
      });
    }
    const sendBtn = $('sendBtn');
    if (sendBtn) sendBtn.addEventListener('click', () => sendTask());
    const btnFillExample = $('btnFillExample');
    if (btnFillExample) btnFillExample.addEventListener('click', () => { $('stylePicker').close(); fillExample(null); });

    // 主区错误 / 空会话恢复
    const btnRetrySession = $('btnRetrySession');
    if (btnRetrySession) {
      btnRetrySession.addEventListener('click', () => {
        if (state.activeSessionId) openSession(state.activeSessionId, { force: true });
        else loadSessions({ silent: false });
      });
    }
    const btnBackHome = $('btnBackHome');
    if (btnBackHome) btnBackHome.addEventListener('click', goHome);

    // 确认弹窗
    const btnConfirmX = $('btnConfirmX');
    if (btnConfirmX) btnConfirmX.addEventListener('click', () => dismissConfirmModal());
    const confirmApprove = $('confirmApproveBtn');
    if (confirmApprove) {
      confirmApprove.addEventListener('click', () => {
        const info = pendingConfirmInfo();
        if (info) confirmAction(true, info.tstate.id, info.confirm.confirmId);
      });
    }
    const confirmDeny = $('confirmDenyBtn');
    if (confirmDeny) {
      confirmDeny.addEventListener('click', () => {
        const info = pendingConfirmInfo();
        if (info) confirmAction(false, info.tstate.id, info.confirm.confirmId);
      });
    }

    // 预览放大弹窗
    const btnClosePreviewModal = $('btnClosePreviewModal');
    if (btnClosePreviewModal) btnClosePreviewModal.addEventListener('click', () => closePreviewModal());

    // 页面内图片/iframe 加载完成：隐藏预览 loading 遮罩
    const previewSection = $('previewSection');
    if (previewSection) {
      previewSection.addEventListener('load', (event) => {
        const target = event.target;
        if (target && target.tagName === 'IFRAME' && target.hasAttribute && target.hasAttribute('data-preview-frame')) {
          const wrap = target.closest ? target.closest('.preview-frame') : null;
          const loader = wrap ? wrap.querySelector('[data-preview-loading]') : null;
          if (loader) {
            loader.classList.add('is-hidden');
            setTimeout(() => { if (loader.isConnected) loader.remove(); }, 360);
          }
        }
      }, true);
    }

    // 键盘：Esc 关闭、Tab 焦点陷阱
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        if (event.defaultPrevented) return;
        handleEscape();
        return;
      }
      if (event.key === 'Tab') {
        const confirmLayer = $('confirmModal');
        if (confirmLayer && !confirmLayer.hidden) {
          trapFocus(event, confirmLayer.querySelector('.confirm-modal'));
          return;
        }
        const previewLayer = $('previewModal');
        if (previewLayer && !previewLayer.hidden) {
          trapFocus(event, previewLayer.querySelector('.preview-modal'));
        }
      }
    });

    // 手动改 hash 时切换会话
    window.addEventListener('hashchange', () => {
      const sid = parseHash();
      if (sid && sid !== state.activeSessionId) openSession(sid, { force: true, quiet: true });
    });

    // 关闭页面时释放事件流
    window.addEventListener('beforeunload', () => { closeSubscription(); });

    bindMediaListeners();
  }

  function ensureFallbackData() {
    if (!Array.isArray(state.skills) || !state.skills.length) {
      state.skills = SKILL_FALLBACK.map(normalizeSkill);
    }
    if (!Array.isArray(state.samples) || !state.samples.length) {
      state.samples = SAMPLE_FALLBACK.map(normalizeSample);
    }
    if (!state.defaultSkillId) state.defaultSkillId = 'business-blue';
  }

  function tickRelativeTimes() {
    const nodes = document.querySelectorAll('[data-rel-time]');
    nodes.forEach((node) => {
      const raw = node.getAttribute('data-rel-time');
      const text = fmtRelative(raw);
      if (text && node.textContent !== text) node.textContent = text;
    });
  }

  function tickCountdowns() {
    const nodes = document.querySelectorAll('[data-expires-at]');
    if (!nodes.length) return;
    const now = Date.now();
    let flipped = false;
    nodes.forEach((node) => {
      const exp = parseTime(node.getAttribute('data-expires-at'));
      if (!exp) return;
      const rem = exp.getTime() - now;
      const expired = rem <= 0;
      const was = node.getAttribute('data-expired') === '1';
      if (expired !== was) {
        node.setAttribute('data-expired', expired ? '1' : '0');
        flipped = true;
      }
      node.classList.toggle('is-urgent', !expired && rem <= 30000);
      node.classList.toggle('is-expired', expired);
      const label = expired ? '已超时' : `剩余 ${fmtClock(rem / 1000)}`;
      const inner = node.querySelector('[data-countdown-text]');
      if (inner) {
        if (inner.textContent !== label) inner.textContent = label;
      } else if (node.textContent !== label) {
        node.textContent = label;
      }
    });
    if (flipped) {
      // 到期状态翻转：同步按钮禁用 / 内联提示 / 弹窗状态
      renderMessages({ scroll: 'none' });
      if (state.confirmModal) updateConfirmModal();
      announce('确认已超时');
    }
  }

  function startTicker() {
    if (state.tickTimer) clearInterval(state.tickTimer);
    state.tickTimer = setInterval(() => {
      try { tickCountdowns(); } catch (_) { /* ignore */ }
      try { tickRelativeTimes(); } catch (_) { /* ignore */ }
    }, 500);
  }

  async function bootstrapSelection() {
    const hashSid = parseHash();
    if (hashSid) {
      const ok = await openSession(hashSid, { quiet: false });
      if (ok) return;
      // 404 时 openSession 已清空 activeSessionId；其他错误保留错误界面
      if (state.activeSessionId) return;
    }
    const first = $('reopen').checked && state.sessions.find(s =>
      (s.folder || 'active') === 'active' && s.last_mode !== 'fake' && state.health?.mode !== 'fake');
    if (first && first.id) {
      await openSession(first.id, { quiet: true });
    } else {
      renderMessages({ scroll: 'none' });
      refreshArtifacts();
      updateComposer();
    }
  }

  async function init() {
    ensureFallbackData();
    bindEvents();
    syncArtifactToggle();
    // 首屏先渲染兜底内容，保证后端未就绪时界面依然完整可用
    renderHealth();
    renderSkills();
    renderSkillHint();
    renderSamples();
    renderSessions();
    renderMessages({ scroll: 'none' });
    refreshArtifacts();
    updateComposer();
    startTicker();

    await Promise.allSettled([
      loadHealth({ silent: true }),
      loadSkills(),
      loadSamples(),
      loadSessions({ silent: true }),
    ]);
    await bootstrapSelection();
    updateComposer();

    if (state.healthTimer) clearInterval(state.healthTimer);
    state.healthTimer = setInterval(() => { loadHealth(); }, 25000);
    state.initialized = true;
  }

  // 调试句柄（便于联调；不参与业务逻辑）
  window.__mwb = {
    state,
    openSession,
    refresh: () => openSession(state.activeSessionId, { force: true, quiet: true }),
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
