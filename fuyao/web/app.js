/* 扶摇 FuYao 控制台脚本 —— 零依赖、原生 JS、事件流驱动 */
(function () {
  "use strict";

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  var state = {
    cfg: null,
    meta: null,
    mode: "dry_run",
    running: false,
    demo: false,
    demoDefault: window.__FUYAO_DEMO_DEFAULT__ === true,
    frameSeq: 0,
    frameBusy: false,
    autoFollow: true,
    es: null,
    pendingConfirm: null,
    confirmTimer: null,
    confirmExpire: 0,
    media: null,
    mediaChunks: [],
    recording: false,
    recordingTimer: null,
    lastEscape: 0,
    lastFrameOk: false,
    screenDirty: false,
  };

  // ------------------------------------------------------------------ 工具
  function fmtTime(d) {
    var t = d instanceof Date ? d : new Date();
    return ("0" + t.getHours()).slice(-2) + ":" + ("0" + t.getMinutes()).slice(-2) + ":" + ("0" + t.getSeconds()).slice(-2);
  }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c];
    });
  }
  function toast(msg, kind, ms) {
    var wrap = $("#toastWrap");
    var el = document.createElement("div");
    el.className = "toast" + (kind ? " " + kind : "");
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, ms || 3200);
  }
  function api(path, options) {
    options = options || {};
    var init = { method: options.method || "GET", headers: {} };
    if (options.json !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(options.json);
    } else if (options.body !== undefined) {
      init.body = options.body;
      if (options.contentType) init.headers["Content-Type"] = options.contentType;
    }
    return fetch(path, init).then(function (resp) {
      return resp.json().catch(function () { return { ok: false, error: "响应解析失败" }; }).then(function (data) {
        data._status = resp.status;
        return data;
      });
    }).catch(function (err) {
      return { ok: false, error: "网络错误：" + err.message };
    });
  }
  // 字号用 CSS zoom 整体缩放（px 字号也能等比放大）；老浏览器不支持 zoom 时仅记录状态
  var FONT_ZOOM = { normal: "1", large: "1.12", xlarge: "1.25" };
  function applyUi(theme, fontSize) {
    var t = theme || "auto";
    if (!/^(auto|light|dark)$/.test(t)) t = "auto";
    var f = fontSize || "normal";
    if (!FONT_ZOOM[f]) f = "normal";
    document.documentElement.setAttribute("data-theme", t);
    document.documentElement.setAttribute("data-font", f);
    document.documentElement.style.zoom = FONT_ZOOM[f];
    try {
      localStorage.setItem("fuyao.theme", t);
      localStorage.setItem("fuyao.font", f);
    } catch (e) { /* 隐私模式忽略 */ }
    var selT = $("#uiTheme"), selF = $("#uiFontSize");
    if (selT) selT.value = t;
    if (selF) selF.value = f;
  }
  function setTheme() {
    var t = "auto", f = "normal";
    try {
      t = localStorage.getItem("fuyao.theme") || "auto";
      f = localStorage.getItem("fuyao.font") || "normal";
    } catch (e) { /* 忽略 */ }
    applyUi(t, f);
  }

  // ------------------------------------------------------------------ 状态与渲染
  function applyState(data) {
    if (!data || !data.ok) return;
    state.meta = data;
    state.cfg = data.config;
    if (data.config && data.config.ui) applyUi(data.config.ui.theme, data.config.ui.font_size);
    state.mode = data.mode || "dry_run";
    state.running = !!data.running;
    state.demoDefault = !!data.demo_default;
    renderPlatform();
    renderMode();
    renderProviders(data);
    renderConfig();
    renderSafety(data);
    renderVoice(data);
    renderRunning();
    if (data.logs && data.logs.length && !$("#logList").children.length) {
      data.logs.slice(-60).forEach(function (entry) { appendLog(entry); });
    }
    if (state.demoDefault) {
      $("#btnDemo").classList.add("primary");
      $("#btnDemo").textContent = "退出演示";
    }
  }
  function renderPlatform() {
    var p = state.meta.platform || {};
    var parts = [p.name || "系统"];
    if (p.distro) parts.push(p.distro);
    if (p.arch) parts.push(p.arch);
    $("#platformPill").textContent = parts.join(" · ");
    $("#platformPill").title = "截图后端：" + (p.capture_backend || "未知") + "；输入后端：" + ((p.input && p.input.name) || "未知") +
      (p.wayland ? "；Wayland 会话" : "");
  }
  function renderMode() {
    $$("#modeSeg button").forEach(function (b) {
      b.classList.toggle("on", b.getAttribute("data-mode") === state.mode);
      b.setAttribute("aria-selected", b.getAttribute("data-mode") === state.mode ? "true" : "false");
    });
    $("#guideStrip").hidden = state.mode !== "guide";
  }
  function renderProviders(data) {
    var sel = $("#providerSelect");
    var cur = (data.provider && data.provider.id) || "demo";
    sel.innerHTML = "";
    (data.providers || []).forEach(function (p) {
      var opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = p.name;
      sel.appendChild(opt);
    });
    sel.value = cur;
    applyProviderDefaults(cur, true);
  }
  function findProvider(id) {
    var list = (state.meta && state.meta.providers) || [];
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i];
    return null;
  }
  function applyProviderDefaults(id, keepCurrent) {
    var p = findProvider(id);
    if (!p) return;
    var cfg = state.cfg || {};
    var prov = cfg.provider || {};
    if (keepCurrent && prov.id === id) {
      $("#baseUrl").value = prov.base_url || p.base_url || "";
      $("#modelName").value = prov.model || "";
    } else {
      $("#baseUrl").value = p.base_url || "";
      $("#modelName").value = id === "custom" || id === "demo" ? "" : (p.model || "");
    }
    var isLocal = (id === "ollama" || id === "lmstudio" || id === "local" || id === "demo" || id === "custom");
    $("#baseUrlField").style.display = id === "demo" ? "none" : "";
    $("#apiKey").placeholder = id === "demo" ? "内置演示无需密钥" : (isLocal ? "本地服务可不填（如已开启鉴权则填写）" : "粘贴你的 API Key");
    $("#providerTip").textContent = {
      deepseek: "DeepSeek：国产高性价比，支持视觉的模型请选 deepseek-vl 系列（以官方最新列表为准）。",
      doubao: "豆包（火山方舟）：模型名填推理接入点 ID（ep-xxxx）或官方模型名。",
      qwen: "通义千问（DashScope）：qwen-vl-max / qwen-plus 等；国际版可在下方改接口地址。",
      moonshot: "Kimi（Moonshot）：moonshot-v1 系列，长文本能力强；选视觉模型可看屏幕。",
      zhipu: "智谱 GLM：glm-4v 系列支持看图；接口地址为官方 v4。",
      baichuan: "百川大模型：请以官网控制台提供的模型名为准。",
      ernie: "百度文心：请填写千帆平台接入点与对应密钥。",
      hunyuan: "腾讯混元：请使用混元 OpenAI 兼容接口地址与模型名。",
      xinghuo: "讯飞星火：请使用星火 OpenAI 兼容接口地址与模型名。",
      openai: "OpenAI 兼容接口；如在国内网络受限，请改用国产供应商。",
      ollama: "本地 Ollama：无需密钥、数据不出本机；需安装 ollama 并拉取视觉模型，如 qwen2.5vl。",
      lmstudio: "本地 LM Studio：启动本地服务器（默认 1234 端口），选择已下载的视觉模型。",
      custom: "任意 OpenAI 兼容网关：填写 base_url、模型名与密钥。",
      demo: "内置演示：完全离线、无需密钥，用于上手体验与验证。"
    }[id] || "请填写接口地址与模型名。";
    // 未保存的供应商切换时，先同步提示；由「保存」落盘
    if (!keepCurrent) {
      $("#keyStatus").textContent = "切换后请点击「保存密钥」或「保存模型设置」";
    }
  }
  function renderConfig() {
    var cfg = state.cfg || {};
    var prov = cfg.provider || {};
    var agent = cfg.agent || {};
    $("#visionToggle").checked = prov.vision !== false;
    $("#actionsPerTurn").value = agent.actions_per_turn || 6;
    $("#actionsPerTurnOut").textContent = agent.actions_per_turn || 6;
    $("#maxSteps").value = agent.max_steps || 12;
    $("#maxStepsOut").textContent = agent.max_steps || 12;
    var key = state.meta.key || {};
    $("#keyStatus").textContent = key.set ? ("已配置（" + key.masked + "，保存位置：本机）") : "未配置密钥";
    $("#apiKey").value = "";
    var safety = cfg.safety || {};
    $("#riskyWords").value = (safety.extra_risky_words || []).join(", ");
    $("#blockedApps").value = (safety.blocked_apps || []).join(", ");
    $("#confirmAll").checked = !!safety.require_confirm_for_all;
    $("#confirmSens").checked = safety.confirm_sensitive_shortcuts !== false;
    var hotkeyCfg = cfg.hotkey || {};
    $("#hotkeyEnabled").checked = hotkeyCfg.enabled !== false;
    renderHotkeyStatus();
    $("#confirmTimeout").value = agent.confirm_timeout || 60;
    $("#confirmTimeoutOut").textContent = agent.confirm_timeout || 60;
    $("#providerProxy").value = prov.proxy || "";
    var voice = cfg.voice || {};
    $("#voiceReply").checked = !!agent.voice_reply;
    $("#ttsVoice").value = voice.tts_voice || "";
    $("#sttUrl").value = voice.stt_url || "";
    $("#sttModel").value = voice.stt_model || "SenseVoiceSmall";
    $("#sttLang").value = voice.stt_language || "zh";
    $("#sttKeyEnv").value = voice.stt_key_env || "";
    $("#taskHistory").checked = agent.task_history !== false;
    var ui = cfg.ui || {};
    $("#uiTheme").value = ui.theme || "auto";
    $("#uiFontSize").value = ui.font_size || "normal";
    var priv = cfg.privacy || {};
    $("#telemetry").checked = !!priv.telemetry;
    $("#storeShots").checked = !!priv.store_screenshots;
    $("#keepShots").value = priv.keep_shots || 40;
    $("#keepShotsOut").textContent = priv.keep_shots || 40;
    $("#shotsBox").hidden = !priv.store_screenshots;
    renderCapture(cfg.capture || {}, state.meta.platform || {});
  }
  function renderHotkeyStatus() {
    var hk = (state.meta && state.meta.hotkey) || {};
    var note = $("#hotkeyNote");
    if (!note) return;
    if (hk.available === false) {
      note.textContent = hk.error || "全局热键不可用：界面按钮与 fuyao panic 仍可停止";
      note.className = "muted bad";
    } else if (hk.running) {
      note.textContent = "已启用：" + (hk.describe || "Esc 连按两次") + "，任何窗口都有效";
      note.className = "muted ok";
    } else {
      note.textContent = "未启用（不影响界面紧急停止与 fuyao panic）";
      note.className = "muted";
    }
  }
  function renderCapture(cap, platform) {
    var sel = $("#displaySelect");
    var displays = (platform && platform.displays) || [];
    sel.innerHTML = "";
    if (!displays.length) {
      var opt0 = document.createElement("option");
      opt0.value = "0";
      opt0.textContent = "主显示器（未检测到多显示器信息）";
      sel.appendChild(opt0);
    } else {
      displays.forEach(function (d) {
        var opt = document.createElement("option");
        opt.value = String(d.index);
        opt.textContent = (d.is_main ? "主显示器 · " : "") + (d.name || ("显示器 " + d.index)) +
          "（" + Math.round(d.width_pt || 0) + "×" + Math.round(d.height_pt || 0) + "）";
        sel.appendChild(opt);
      });
    }
    sel.value = String(cap.display || 0);
    $("#captureFormat").value = cap.format || "jpeg";
    $("#maxEdge").value = cap.max_edge || 1280;
    $("#maxEdgeOut").textContent = cap.max_edge || 1280;
    $("#capQuality").value = cap.quality || 82;
    $("#capQualityOut").textContent = cap.quality || 82;
    $("#captureRegion").value = cap.region || "";
    $("#changeWait").value = (state.cfg && state.cfg.agent && state.cfg.agent.change_wait_ms) || 2500;
    $("#changeWaitOut").textContent = (state.cfg && state.cfg.agent && state.cfg.agent.change_wait_ms) || 2500;
    var backend = (platform && platform.capture_backend) || "—";
    var ocr = (state.meta && state.meta.ocr) || {};
    $("#captureStatus").textContent = "截图后端：" + backend + "；本地 OCR：" +
      (ocr.available ? "可用（" + ocr.message + "）" : "未启用（可选）");
  }
  function renderSafety(data) {
    var box = $("#rulesList");
    box.innerHTML = "";
    (data.safety_rules || []).forEach(function (r) {
      var el = document.createElement("div");
      el.className = "rule " + (r.level === "deny" ? "deny" : r.level === "confirm" ? "confirm" : "allow");
      el.innerHTML = "<b>" + esc(r.title) + "</b><span>" + esc(r.text) + "</span>";
      box.appendChild(el);
    });
  }
  function renderVoice(data) {
    var v = data.voice || {};
    var list = $("#voiceList");
    if (list) {
      var cur = $("#ttsVoice") ? $("#ttsVoice").value : "";
      list.innerHTML = "";
      (v.voices || []).forEach(function (item) {
        var opt = document.createElement("option");
        opt.value = item.name || "";
        opt.label = item.raw || item.name || "";
        list.appendChild(opt);
      });
      if (cur && $("#ttsVoice")) $("#ttsVoice").value = cur;
      var note = $("#voiceListNote");
      if (note) {
        note.textContent = (v.voices || []).length
          ? ("已发现 " + v.voices.length + " 个可选音色，点开下拉即可选择。")
          : "未发现可选音色列表；可直接填写系统音色名，或留空使用默认。";
      }
    }
    $("#ttsNote").textContent = v.tts_ok ? ("本地语音播报可用：" + v.tts_note) : ("语音播报不可用：" + v.tts_note);
    $("#sttNote").textContent = v.stt_ok ? ("语音识别已就绪：" + v.stt_message) : v.stt_message;
    $("#micHint").textContent = v.stt_ok
      ? "语音识别已配置：按住麦克风说话，松开后自动转文字并填入任务框。"
      : "未配置语音识别：仍可用文字输入。配置后支持中文语音指令。";
  }
  function renderRunning() {
    $("#btnRun").disabled = state.running;
    $("#btnStop").disabled = !state.running;
    var st = $("#runState");
    st.textContent = state.running ? "正在执行…" : "空闲";
    st.classList.toggle("busy", state.running);
  }

  // ------------------------------------------------------------------ 日志
  var ICONS = { ok: "✓", error: "✕", warn: "!", risk: "⛔", info: "•" };
  function appendLog(entry) {
    var list = $("#logList");
    if (!list) return;
    var el = document.createElement("li");
    var status = entry.status || "info";
    el.className = "log-item " + status;
    el.innerHTML = '<span class="ico" aria-hidden="true">' + (ICONS[status] || "•") + '</span>' +
      '<span><span class="t">' + esc(entry.title || "") + '</span>' +
      (entry.detail ? ' <span class="d">' + esc(entry.detail) + '</span>' : '') + '</span>';
    list.appendChild(el);
    while (list.children.length > 220) list.removeChild(list.firstChild);
    list.scrollTop = list.scrollHeight;
  }
  function appendCmd(data) {
    var list = $("#logList");
    if (!list) return;
    var el = document.createElement("li");
    el.className = "log-item cmd";
    el.innerHTML = '<span></span><span class="cmdline">▶ ' + esc(data.line || "") + "</span>";
    list.appendChild(el);
    while (list.children.length > 220) list.removeChild(list.firstChild);
    list.scrollTop = list.scrollHeight;
  }

  // ------------------------------------------------------------------ 屏幕
  function refreshFrame(demo) {
    if (state.frameBusy) return;
    state.frameBusy = true;
    state.frameSeq += 1;
    var useDemo = demo === true || (demo === undefined && state.demo);
    var url = "/api/frame?t=" + Date.now() + (useDemo ? "&demo=1" : "");
    var img = new Image();
    img.onload = function () {
      var target = $("#screenImg");
      target.src = img.src;
      $("#screenEmpty").hidden = true;
      state.lastFrameOk = true;
      state.frameBusy = false;
      var meta = "最近更新 " + fmtTime() + (useDemo ? " · 演示桌面（离线模拟）" : "");
      if (!useDemo) {
        meta += " · 后端 " + ((state.meta && state.meta.platform && state.meta.platform.capture_backend) || "—");
      }
      $("#screenMeta").textContent = meta;
      if (demo === true) showToastOnce("demo", "演示模式：当前显示的是离线模拟桌面，不会读取真实屏幕。");
    };
    img.onerror = function () {
      state.frameBusy = false;
      state.lastFrameOk = false;
      $("#screenMeta").textContent = "截图失败：" + fmtTime();
    };
    img.src = url;
  }
  var toastOnce = {};
  function showToastOnce(key, msg) {
    if (toastOnce[key]) return;
    toastOnce[key] = true;
    toast(msg, "", 3600);
  }
  function showFrameFromEvent(data) {
    if (!data || !data.image) return;
    var img = $("#screenImg");
    img.src = data.image;
    $("#screenEmpty").hidden = true;
    $("#screenMeta").textContent = "执行中实时画面 · " + (data.label || "") + " · " + fmtTime();
  }
  function flashRings(points) {
    var overlay = $("#overlay");
    if (!overlay) return;
    points.forEach(function (p) {
      if (!p || !p.width || !p.height) return;
      var ring = document.createElement("div");
      ring.className = "ring";
      ring.style.left = (p.x / p.width * 100) + "%";
      ring.style.top = (p.y / p.height * 100) + "%";
      overlay.appendChild(ring);
      setTimeout(function () { if (ring.parentNode) ring.parentNode.removeChild(ring); }, 1300);
    });
  }
  function showPoint(p) {
    var overlay = $("#overlay");
    if (!overlay || !p || !p.width || !p.height) return;
    overlay.innerHTML = "";
    var tip = document.createElement("div");
    tip.className = "pt-tip";
    tip.style.left = (p.x / p.width * 100) + "%";
    tip.style.top = (p.y / p.height * 100) + "%";
    overlay.appendChild(tip);
    if (p.label) {
      var label = document.createElement("div");
      label.className = "pt";
      label.style.left = Math.max(10, Math.min(90, p.x / p.width * 100)) + "%";
      label.style.top = Math.max(8, p.y / p.height * 100 - 4) + "%";
      label.textContent = p.label;
      overlay.appendChild(label);
    }
    setTimeout(function () {
      if (tip.parentNode) tip.parentNode.removeChild(tip);
      if (overlay.children.length === 1 && overlay.firstChild && overlay.firstChild.className === "pt") overlay.innerHTML = "";
    }, 6000);
  }

  // ------------------------------------------------------------------ 事件流
  function connectEvents() {
    if (state.es) { try { state.es.close(); } catch (e) {} }
    if (!window.EventSource) return;
    var es = new EventSource("/api/events");
    state.es = es;
    es.onmessage = function (ev) {
      var msg;
      try { msg = JSON.parse(ev.data); } catch (e) { return; }
      handleEvent(msg);
    };
    es.onerror = function () { /* EventSource 自动重连 */ };
  }
  function handleEvent(msg) {
    var t = msg.type, d = msg.data || {};
    switch (t) {
      case "hello":
        if (state.meta) { state.running = !!d.running; renderRunning(); }
        break;
      case "run_start":
        state.running = true; state.demo = !!d.demo;
        $("#logList").innerHTML = "";
        $("#replyCard").hidden = true;
        $("#overlay").innerHTML = "";
        renderRunning();
        if (d.demo) {
          $("#screenTitle").textContent = "演示桌面（离线模拟）";
          $("#btnDemo").classList.add("primary");
          $("#btnDemo").textContent = "退出演示";
        }
        break;
      case "log":
        appendLog(d);
        break;
      case "command":
        appendCmd(d);
        break;
      case "frame":
        showFrameFromEvent(d);
        break;
      case "reply":
        showReply(d.text || "");
        if (state.cfg && state.cfg.agent && state.cfg.agent.voice_reply) speakText(d.text || "");
        break;
      case "point":
        showPoint(d);
        break;
      case "confirm":
        openConfirm(d);
        break;
      case "confirm_result":
        if (state.pendingConfirm && state.pendingConfirm.id === d.id) closeConfirm();
        break;
      case "done":
        state.running = false;
        renderRunning();
        if (d.summary) showReply(d.summary, "任务总结");
        break;
      case "run_end":
        state.running = false;
        renderRunning();
        $("#btnRun").disabled = false;
        $("#btnStop").disabled = true;
        if (!$(".tab-body[data-panel='history']").hidden) loadHistory();
        break;
      case "panic":
        state.running = false;
        state.mode = "dry_run";
        renderMode();
        renderRunning();
        closeConfirm();
        break;
      case "state":
        if (d.state === "thinking") $("#runState").textContent = "思考中（第 " + (d.step || 1) + " 步）…";
        else if (d.state === "observing") $("#runState").textContent = "观察屏幕（第 " + (d.step || 1) + " 步）…";
        else if (d.state === "unchanged") $("#runState").textContent = "屏幕未变化（第 " + (d.step || 1) + " 步）…";
        else if (d.state === "error") { $("#runState").textContent = "出错"; toast(d.message || "执行出错", "error", 5000); }
        else if (d.state === "paused") { $("#runState").textContent = "已暂停"; toast(d.message || "你接管了鼠标，扶摇已暂停", "", 4000); }
        else if (d.state === "idle" && !state.running) $("#runState").textContent = "空闲";
        break;
    }
  }
  function showReply(text, author) {
    var card = $("#replyCard");
    card.hidden = false;
    $(".reply-author", card).textContent = author || "扶摇";
    $("#replyText").textContent = text;
  }

  // ------------------------------------------------------------------ 确认弹窗
  function openConfirm(d) {
    if (state.pendingConfirm) {
      // 多个确认排队不可能同时出现（串行执行），这里处理极端情况
    }
    state.pendingConfirm = { id: d.id, payload: d };
    $("#confirmTitle").textContent = d.title || "需要确认";
    $("#confirmDetail").textContent = d.detail || "";
    $("#confirmCmd").textContent = d.command || "";
    $("#confirmRisk").textContent = d.risk_label || "高风险";
    $("#confirmModal").hidden = false;
    state.confirmExpire = Date.now() + ((state.meta && state.meta.confirm_timeout) || 60) * 1000;
    clearInterval(state.confirmTimer);
    state.confirmTimer = setInterval(function () {
      var left = Math.max(0, Math.ceil((state.confirmExpire - Date.now()) / 1000));
      $("#confirmTimer").textContent = left > 0 ? ("将在 " + left + " 秒后自动取消") : "已超时";
      if (left <= 0) resolveConfirm(false);
    }, 500);
    if (d.x != null && d.width) flashRings([d]);
    try { $("#btnApprove").focus(); } catch (e) {}
  }
  function closeConfirm() {
    state.pendingConfirm = null;
    clearInterval(state.confirmTimer);
    $("#confirmModal").hidden = true;
  }
  function resolveConfirm(approved) {
    if (!state.pendingConfirm) return;
    var id = state.pendingConfirm.id;
    closeConfirm();
    api("/api/confirm", { method: "POST", json: { id: id, approve: !!approved } }).then(function (r) {
      if (!r.ok) toast(r.error || "确认已失效", "error");
    });
  }

  // ------------------------------------------------------------------ 任务
  function setMode(mode) {
    if (state.running) { toast("任务执行中，请先停止再切换模式", "error"); return; }
    api("/api/config", { method: "POST", json: { patch: { agent: { mode: mode } } } }).then(function (r) {
      if (!r.ok) { toast(r.error || "切换失败", "error"); return; }
      state.mode = mode;
      if (state.cfg) {
        state.cfg.agent = state.cfg.agent || {};
        state.cfg.agent.mode = mode;
      }
      renderMode();
      toast("已切换到「" + ({ dry_run: "演练", guide: "指导", confirm: "陪驾", auto: "自动" }[mode] || mode) + "」模式", "ok");
    });
  }
  function runTask() {
    var task = $("#taskInput").value.trim();
    if (!task) { toast("先告诉扶摇要做什么", "error"); $("#taskInput").focus(); return; }
    if (state.running) { toast("扶摇正在执行，请先停止或稍候", "error"); return; }
    var demo = state.demo;
    if (demo) setDemoUi(true);
    $("#btnRun").disabled = true;
    api("/api/run", { method: "POST", json: { task: task, demo: demo, mode: demo ? "auto" : state.mode } }).then(function (r) {
      if (!r.ok) {
        $("#btnRun").disabled = false;
        toast(r.error || "启动失败", "error", 5000);
        return;
      }
      state.running = true;
      renderRunning();
      $("#screenTitle").textContent = demo ? "演示桌面（离线模拟）" : "当前屏幕";
    });
  }
  function stopTask() {
    if (!state.running) return;
    api("/api/stop", { method: "POST", json: {} }).then(function (r) {
      if (r.ok) toast("已请求停止", "ok");
    });
  }
  function emergencyStop() {
    api("/api/panic", { method: "POST", json: {} }).then(function (r) {
      if (r.ok) {
        state.running = false;
        state.mode = "dry_run";
        renderMode();
        renderRunning();
        closeConfirm();
        toast("已紧急停止，并切回演练模式", "ok", 4000);
      } else {
        toast(r.error || "紧急停止失败", "error");
      }
    });
    if (window.speechSynthesis) { try { window.speechSynthesis.cancel(); } catch (e) {} }
  }
  function setDemoUi(on) {
    state.demo = !!on;
    var btn = $("#btnDemo");
    if (on) {
      btn.classList.add("primary");
      btn.textContent = "退出演示";
      $("#screenTitle").textContent = "演示桌面（离线模拟）";
      refreshFrame(true);
    } else {
      btn.classList.remove("primary");
      btn.textContent = "演示模式";
      $("#screenTitle").textContent = "当前屏幕";
      if (!state.running) refreshFrame(false);
    }
  }

  // ------------------------------------------------------------------ 语音
  function speakText(text) {
    if (!text) return;
    if (state.meta && state.meta.voice && state.meta.voice.tts_ok && state.meta.platform && state.meta.platform.os !== "windows") {
      // 本地 TTS 在服务端执行（macOS say / Linux spd-say）；浏览器再兜底不可取，避免双读
      api("/api/voice/speak", { method: "POST", json: { text: text } }).then(function (r) {
        if (!r.ok) browserSpeak(text);
      });
    } else {
      browserSpeak(text);
    }
  }
  function browserSpeak(text) {
    if (!window.speechSynthesis) return;
    try {
      window.speechSynthesis.cancel();
      var u = new SpeechSynthesisUtterance(text);
      u.lang = "zh-CN"; u.rate = 1.05;
      window.speechSynthesis.speak(u);
    } catch (e) { /* 静默 */ }
  }
  function toggleMic() {
    if (state.recording) { stopRecording(); return; }
    startRecording();
  }
  function startRecording() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      toast("当前浏览器或地址不支持麦克风（需要 http://127.0.0.1 或 HTTPS）", "error", 4500);
      return;
    }
    var voice = (state.meta && state.meta.voice) || {};
    if (!voice.stt_ok) {
      toast("尚未配置语音识别：请在「设置 → 语音」填写识别地址，或直接用文字输入", "error", 4500);
      return;
    }
    navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      var rec = new MediaRecorder(stream);
      state.media = rec; state.mediaChunks = []; state.recording = true;
      rec.ondataavailable = function (e) { if (e.data && e.data.size) state.mediaChunks.push(e.data); };
      rec.onstop = function () {
        stream.getTracks().forEach(function (t) { t.stop(); });
        var blob = new Blob(state.mediaChunks, { type: rec.mimeType || "audio/webm" });
        state.mediaChunks = [];
        if (blob.size < 1000) { toast("录音太短", "error"); return; }
        toast("正在识别…", "", 1800);
        api("/api/voice/stt", { method: "POST", body: blob, contentType: blob.type || "audio/webm" }).then(function (r) {
          if (r.ok && r.text) {
            $("#taskInput").value = r.text;
            toast("识别完成，已填入任务框", "ok");
          } else {
            toast(r.error || "识别失败", "error", 4500);
          }
        });
      };
      rec.start();
      var btn = $("#btnMic");
      btn.classList.add("rec");
      btn.innerHTML = '<span class="mic-dot" aria-hidden="true"></span>松开结束（最长 20 秒）';
      clearTimeout(state.recordingTimer);
      state.recordingTimer = setTimeout(function () { stopRecording(); }, 20000);
    }).catch(function (err) {
      toast("无法访问麦克风：" + (err && err.message ? err.message : "权限被拒绝"), "error", 4500);
    });
  }
  function stopRecording() {
    if (!state.recording) return;
    state.recording = false;
    clearTimeout(state.recordingTimer);
    var btn = $("#btnMic");
    btn.classList.remove("rec");
    btn.innerHTML = '<span class="mic-dot" aria-hidden="true"></span>按住说话';
    if (state.media && state.media.state === "recording") state.media.stop();
  }

  // ------------------------------------------------------------------ 设置保存
  function collectModelPatch() {
    var id = $("#providerSelect").value;
    var p = findProvider(id) || {};
    var patch = {
      provider: {
        id: id,
        name: p.name || id,
        base_url: $("#baseUrl").value.trim(),
        model: $("#modelName").value.trim() || (id === "demo" ? "demo" : ""),
        vision: $("#visionToggle").checked
      },
      agent: {
        actions_per_turn: parseInt($("#actionsPerTurn").value, 10) || 6,
        max_steps: parseInt($("#maxSteps").value, 10) || 12
      }
    };
    return patch;
  }
  function saveModelSettings() {
    var patch = collectModelPatch();
    api("/api/config", { method: "POST", json: { patch: patch } }).then(function (r) {
      if (!r.ok) { toast(r.error || "保存失败", "error"); return; }
      state.cfg = r.config;
      toast("模型设置已保存", "ok");
      refreshState();
    });
  }
  function saveKey() {
    var id = $("#providerSelect").value;
    var key = $("#apiKey").value.trim();
    if (!key) { toast("请先粘贴密钥", "error"); return; }
    // 先保存模型设置，确保 provider 与密钥对应
    api("/api/config", { method: "POST", json: { patch: collectModelPatch() } }).then(function () {
      return api("/api/key", { method: "POST", json: { action: "set", provider: id, key: key } });
    }).then(function (r) {
      if (!r.ok) { toast(r.error || "保存密钥失败", "error"); return; }
      $("#apiKey").value = "";
      toast(r.message || "密钥已保存", "ok");
      refreshState();
    });
  }
  function deleteKey() {
    var id = $("#providerSelect").value;
    if (!confirm("确定删除「" + id + "」的密钥吗？")) return;
    api("/api/key", { method: "POST", json: { action: "delete", provider: id } }).then(function (r) {
      toast(r.ok ? "密钥已删除" : (r.error || "删除失败"), r.ok ? "ok" : "error");
      refreshState();
    });
  }
  function pingModel() {
    var btn = $("#btnPing");
    btn.disabled = true; btn.textContent = "测试中…";
    var p = findProvider($("#providerSelect").value);
    if (p && p.id !== "demo") {
      // 先保存当前模型设置再测
      saveModelSettingsSilent().then(function () { return api("/api/ping", { method: "POST", json: {} }); })
        .then(afterPing, afterPing);
    } else {
      api("/api/ping", { method: "POST", json: {} }).then(afterPing, afterPing);
    }
    function saveModelSettingsSilent() {
      return api("/api/config", { method: "POST", json: { patch: collectModelPatch() } });
    }
    function afterPing(r) {
      btn.disabled = false; btn.textContent = "测试连接";
      if (r && r.ok) { toast(r.message || "连接成功", "ok", 4500); refreshState(); }
      else toast((r && (r.error || r.message)) || "连接失败", "error", 5000);
    }
  }
  function saveSafety() {
    var patch = {
      safety: {
        extra_risky_words: splitList($("#riskyWords").value),
        blocked_apps: splitList($("#blockedApps").value),
        require_confirm_for_all: $("#confirmAll").checked,
        confirm_sensitive_shortcuts: $("#confirmSens").checked
      },
      hotkey: { enabled: $("#hotkeyEnabled").checked },
      agent: { confirm_timeout: parseInt($("#confirmTimeout").value, 10) || 60 },
      provider: { proxy: $("#providerProxy").value.trim() }
    };
    api("/api/config", { method: "POST", json: { patch: patch } }).then(function (r) {
      if (!r.ok) { toast(r.error || "保存失败", "error"); return; }
      toast("安全设置已保存", "ok"); refreshState();
    });
  }
  function saveVoice() {
    var patch = {
      voice: {
        stt_url: $("#sttUrl").value.trim(),
        stt_model: $("#sttModel").value.trim() || "SenseVoiceSmall",
        stt_language: $("#sttLang").value,
        stt_key_env: $("#sttKeyEnv").value.trim(),
        tts_voice: $("#ttsVoice").value.trim()
      },
      agent: { voice_reply: $("#voiceReply").checked }
    };
    api("/api/config", { method: "POST", json: { patch: patch } }).then(function (r) {
      if (!r.ok) { toast(r.error || "保存失败", "error"); return; }
      toast("语音设置已保存", "ok"); refreshState();
    });
  }
  function savePriv() {
    var patch = {
      privacy: {
        telemetry: $("#telemetry").checked,
        store_screenshots: $("#storeShots").checked,
        keep_shots: parseInt($("#keepShots").value, 10) || 40
      },
      agent: { task_history: $("#taskHistory").checked }
    };
    api("/api/config", { method: "POST", json: { patch: patch } }).then(function (r) {
      if (!r.ok) { toast(r.error || "保存失败", "error"); return; }
      $("#shotsBox").hidden = !$("#storeShots").checked;
      if ($("#storeShots").checked) loadShots();
      toast("隐私设置已保存", "ok"); refreshState();
    });
  }
  function saveCapture() {
    var patch = {
      capture: {
        display: parseInt($("#displaySelect").value, 10) || 0,
        format: $("#captureFormat").value,
        max_edge: parseInt($("#maxEdge").value, 10) || 1280,
        quality: parseInt($("#capQuality").value, 10) || 82,
        region: $("#captureRegion").value.trim()
      },
      agent: { change_wait_ms: parseInt($("#changeWait").value, 10) || 0 }
    };
    api("/api/config", { method: "POST", json: { patch: patch } }).then(function (r) {
      if (!r.ok) { toast(r.error || "保存失败", "error"); return; }
      toast("捕捉设置已保存", "ok");
      refreshState().then(function () { refreshFrame(state.demo); });
    });
  }
  function testCapture() {
    var btn = $("#btnTestCapture");
    btn.disabled = true; btn.textContent = "截图中…";
    saveCaptureSilent().then(function () { return api("/api/frame?t=" + Date.now()); })
      .then(function () { /* 图片接口不是 JSON，这里只等保存 */ })
      .catch(function () { /* 忽略 */ })
      .then(function () {
        refreshFrame(state.demo);
        btn.disabled = false; btn.textContent = "截一张试试";
        toast("已按当前设置截取一张屏幕", "ok");
      });
    function saveCaptureSilent() {
      return api("/api/config", { method: "POST", json: { patch: {
        capture: {
          display: parseInt($("#displaySelect").value, 10) || 0,
          format: $("#captureFormat").value,
          max_edge: parseInt($("#maxEdge").value, 10) || 1280,
          quality: parseInt($("#capQuality").value, 10) || 82,
          region: $("#captureRegion").value.trim()
        }
      } } });
    }
  }
  function loadModels() {
    var btn = $("#btnListModels");
    btn.disabled = true; btn.textContent = "查询中…";
    saveModelSettingsSilent().then(function () {
      return api("/api/models", { method: "POST", json: {} });
    }).then(function (r) {
      btn.disabled = false; btn.textContent = "列出";
      if (!r.ok) { toast(r.error || "获取模型列表失败", "error", 5000); return; }
      var list = $("#modelList");
      list.innerHTML = "";
      (r.models || []).forEach(function (name) {
        var opt = document.createElement("option");
        opt.value = name;
        list.appendChild(opt);
      });
      $("#modelListNote").textContent = r.models && r.models.length
        ? ("共 " + r.models.length + " 个模型：点击输入框选择，或直接手填。")
        : (r.message || "接口未返回模型列表，可直接手填模型名。");
      if (r.models && r.models.length === 1 && !$("#modelName").value) $("#modelName").value = r.models[0];
      toast(r.message || "模型列表已更新", "ok");
    }).catch(function () {
      btn.disabled = false; btn.textContent = "列出";
    });
    function saveModelSettingsSilent() {
      return api("/api/config", { method: "POST", json: { patch: collectModelPatch() } });
    }
  }
  function stopSpeak() {
    api("/api/voice/stop", { method: "POST", json: {} }).then(function (r) {
      if (window.speechSynthesis) { try { window.speechSynthesis.cancel(); } catch (e) {} }
      toast(r.message || (r.ok ? "已停止朗读" : "没有正在朗读的语音"), r.ok ? "ok" : "error");
    });
  }
  function testSpeak() {
    api("/api/voice/speak", { method: "POST", json: { text: "你好，我是扶摇。这是一段语音试听。" } }).then(function (r) {
      if (!r.ok) toast(r.message || "当前系统没有可用的本地语音", "error", 4500);
    });
  }
  function saveAppearance() {
    var theme = $("#uiTheme").value;
    var font = $("#uiFontSize").value;
    applyUi(theme, font);
    api("/api/config", { method: "POST", json: { patch: { ui: { theme: theme, font_size: font } } } })
      .then(function (r) {
        if (!r.ok) { toast(r.error || "保存失败", "error"); return; }
        toast("外观设置已保存并生效", "ok");
      });
  }
  function loadShots() {
    api("/api/screenshots").then(function (r) {
      var grid = $("#shotsGrid");
      if (!r.ok) return;
      grid.innerHTML = "";
      if (!r.shots || !r.shots.length) {
        grid.innerHTML = '<span class="muted">还没有保存的截图。</span>';
        return;
      }
      r.shots.slice(0, 24).forEach(function (s) {
        var a = document.createElement("a");
        a.href = "/api/screenshots/" + encodeURIComponent(s.name);
        a.target = "_blank";
        a.rel = "noopener";
        a.className = "shot";
        var img = document.createElement("img");
        img.src = a.href;
        img.alt = s.name;
        img.loading = "lazy";
        a.appendChild(img);
        grid.appendChild(a);
      });
    });
  }
  function loadHistory(keyword) {
    var q = keyword === undefined ? $("#histQuery").value.trim() : keyword;
    api("/api/history?limit=60" + (q ? "&q=" + encodeURIComponent(q) : "")).then(function (r) {
      if (!r.ok) { toast(r.error || "读取历史失败", "error"); return; }
      var st = r.stats || {};
      $("#histStats").textContent = "共 " + (st.total || 0) + " 条 · 成功 " + (st.ok || 0) +
        " · 失败 " + (st.failed || 0) + " · 今天 " + (st.today || 0) + " 条 · 平均 " + (st.avg_elapsed || 0) + " 秒";
      var list = $("#histList");
      list.innerHTML = "";
      if (!r.tasks || !r.tasks.length) {
        list.innerHTML = '<li class="muted">还没有任务记录。运行一次任务后会出现在这里。</li>';
        return;
      }
      r.tasks.forEach(function (row) {
        var li = document.createElement("li");
        li.className = "hist-item " + (row.ok ? "ok" : "warn");
        li.innerHTML = '<div class="hi-main"><b>' + esc(row.task || "") + "</b>" +
          '<span class="hi-meta">' + esc(String(row.ts || "").replace("T", " ").slice(0, 19)) +
          " · " + esc(row.mode || "") + " · " + (row.steps || 0) + " 步 · " + (row.elapsed || 0) + " 秒</span></div>" +
          '<div class="hi-sum">' + esc(row.summary || "") + "</div>";
        li.addEventListener("click", function () { showHistoryDetail(row); });
        list.appendChild(li);
      });
    });
  }
  function showHistoryDetail(row) {
    var box = $("#histDetail");
    var acts = row.actions || [];
    var html = '<div class="hd-head"><b>' + esc(row.task || "") + "</b>" +
      '<button class="btn tiny ghost" id="btnHistClose">收起</button></div>' +
      "<p>" + esc(row.summary || "") + "</p>" +
      '<div class="hd-meta">' + esc(String(row.ts || "").replace("T", " ").slice(0, 19)) +
      " · " + esc(row.mode || "") + " · " + (row.steps || 0) + " 步 · " + (row.elapsed || 0) + " 秒" +
      (row.error ? " · 错误：" + esc(row.error) : "") + "</div>";
    if (acts.length) {
      html += '<ol class="hd-actions">';
      acts.forEach(function (a) {
        html += "<li class=\"" + (a.ok ? "ok" : "bad") + "\">" + esc(a.command || a.describe || "") +
          (a.status ? ' <span class="muted">' + esc(a.status) + "</span>" : "") + "</li>";
      });
      html += "</ol>";
    }
    box.innerHTML = html;
    box.hidden = false;
    var close = $("#btnHistClose");
    if (close) close.addEventListener("click", function () { box.hidden = true; });
  }
  function exportHistory() {
    api("/api/history/export", { method: "POST", json: {} }).then(function (r) {
      toast(r.ok ? (r.message || "已导出") : (r.error || "导出失败"), r.ok ? "ok" : "error", 5000);
    });
  }
  function clearHistory() {
    if (!confirm("确定清空全部任务历史吗？此操作不可撤销。")) return;
    api("/api/history/clear", { method: "POST", json: {} }).then(function (r) {
      toast(r.message || (r.ok ? "已清空" : "清空失败"), r.ok ? "ok" : "error");
      if (r.ok) { loadHistory(); $("#histDetail").hidden = true; }
    });
  }
  function splitList(text) {
    return String(text || "").split(/[,，、\n]/).map(function (s) { return s.trim(); }).filter(Boolean).slice(0, 30);
  }

  // ------------------------------------------------------------------ 自检
  function runChecks(showModal) {
    return api("/api/check", { method: "POST", json: {} }).then(function (r) {
      if (!r.ok) { toast(r.error || "自检失败", "error"); return; }
      var checks = r.checks || [];
      var failed = checks.filter(function (c) { return !c.ok; });
      if (showModal) {
        var box = $("#checkList");
        box.innerHTML = "";
        checks.forEach(function (c) {
          var el = document.createElement("div");
          el.className = "check-item " + (c.ok ? "ok" : "bad");
          el.innerHTML = '<span class="ci-ico" aria-hidden="true">' + (c.ok ? "✓" : "✕") + "</span>" +
            '<div><div class="ci-title">' + esc(c.name) + "</div>" +
            '<div class="ci-detail">' + esc(c.detail || "") + "</div>" +
            (c.ok ? "" : '<div class="ci-howto">修复：' + esc(c.howto || "") + "</div>") + "</div>";
          box.appendChild(el);
        });
        $("#checkModal").hidden = false;
      }
      if (failed.length === 0) toast("全部检查通过，可以开始使用", "ok");
    });
  }
  function refreshState() {
    return api("/api/state").then(function (data) {
      if (data && data._status === 401) {
        toast("需要访问令牌：请使用启动终端打印的带 ?token= 的控制台地址重新打开", "error", 10000);
      } else {
        applyState(data);
      }
      return data;
    });
  }

  // ------------------------------------------------------------------ 事件绑定
  function bind() {
    $("#modeSeg").addEventListener("click", function (e) {
      var btn = e.target.closest("button[data-mode]");
      if (btn) setMode(btn.getAttribute("data-mode"));
    });
    $("#btnRun").addEventListener("click", runTask);
    $("#btnStop").addEventListener("click", stopTask);
    $("#btnEmergency").addEventListener("click", emergencyStop);
    $("#taskInput").addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        runTask();
      }
    });
    $("#chips").addEventListener("click", function (e) {
      var chip = e.target.closest(".chip");
      if (chip) { $("#taskInput").value = chip.getAttribute("data-task") || chip.textContent; $("#taskInput").focus(); }
    });
    $("#btnClearLog").addEventListener("click", function () { $("#logList").innerHTML = ""; });
    $("#btnRefresh").addEventListener("click", function () { refreshFrame(undefined); });
    $("#autoRefresh").addEventListener("change", function (e) { state.autoFollow = e.target.checked; });
    $("#btnDemo").addEventListener("click", function () {
      if (state.running) { toast("任务执行中，请先停止", "error"); return; }
      setDemoUi(!state.demo);
      toast(state.demo ? "已进入演示模式：离线模拟桌面，不碰真实电脑" : "已退出演示模式", "ok");
    });
    $("#btnSettings").addEventListener("click", function () {
      selectTab("model");
      $("#sidePanel").scrollIntoView({ behavior: "smooth", block: "start" });
    });
    $("#tabs").addEventListener("click", function (e) {
      var btn = e.target.closest("button[data-tab]");
      if (btn) selectTab(btn.getAttribute("data-tab"));
    });
    $("#providerSelect").addEventListener("change", function () { applyProviderDefaults(this.value, false); });
    $("#btnEye").addEventListener("click", function () {
      var inp = $("#apiKey");
      var show = inp.type === "password";
      inp.type = show ? "text" : "password";
      this.textContent = show ? "隐藏" : "显示";
    });
    $("#btnSaveKey").addEventListener("click", saveKey);
    $("#btnDelKey").addEventListener("click", deleteKey);
    $("#btnPing").addEventListener("click", pingModel);
    $("#btnListModels").addEventListener("click", loadModels);
    $("#btnSaveSafety").addEventListener("click", saveSafety);
    $("#btnSaveVoice").addEventListener("click", saveVoice);
    $("#btnSavePriv").addEventListener("click", savePriv);
    $("#uiTheme").addEventListener("change", saveAppearance);
    $("#uiFontSize").addEventListener("change", saveAppearance);
    $("#btnSaveCapture").addEventListener("click", saveCapture);
    $("#btnTestCapture").addEventListener("click", testCapture);
    $("#btnStopSpeak").addEventListener("click", stopSpeak);
    $("#btnTestSpeak").addEventListener("click", testSpeak);
    $("#btnShotsRefresh").addEventListener("click", loadShots);
    $("#btnHistRefresh").addEventListener("click", function () { loadHistory(); });
    $("#btnHistSearch").addEventListener("click", function () { loadHistory(); });
    $("#histQuery").addEventListener("keydown", function (e) { if (e.key === "Enter") loadHistory(); });
    $("#btnHistExport").addEventListener("click", exportHistory);
    $("#btnHistClear").addEventListener("click", clearHistory);
    $("#maxEdge").addEventListener("input", function () { $("#maxEdgeOut").textContent = this.value; });
    $("#capQuality").addEventListener("input", function () { $("#capQualityOut").textContent = this.value; });
    $("#changeWait").addEventListener("input", function () { $("#changeWaitOut").textContent = this.value; });
    $("#keepShots").addEventListener("input", function () { $("#keepShotsOut").textContent = this.value; });
    $("#confirmTimeout").addEventListener("input", function () { $("#confirmTimeoutOut").textContent = this.value; });
    $("#actionsPerTurn").addEventListener("input", function () {
      $("#actionsPerTurnOut").textContent = this.value;
    });
    $("#actionsPerTurn").addEventListener("change", saveModelSettings);
    $("#maxSteps").addEventListener("input", function () {
      $("#maxStepsOut").textContent = this.value;
    });
    $("#maxSteps").addEventListener("change", saveModelSettings);
    $("#visionToggle").addEventListener("change", saveModelSettings);
    $("#btnCheck").addEventListener("click", function () { runChecks(true); });
    $("#btnRecheck").addEventListener("click", function () { runChecks(true); });
    $("#btnCloseCheck").addEventListener("click", function () { $("#checkModal").hidden = true; });
    $("#checkModal").addEventListener("click", function (e) { if (e.target === this) this.hidden = true; });
    $("#btnApprove").addEventListener("click", function () { resolveConfirm(true); });
    $("#btnReject").addEventListener("click", function () { resolveConfirm(false); });
    $("#btnMic").addEventListener("mousedown", startRecording);
    $("#btnMic").addEventListener("mouseup", stopRecording);
    $("#btnMic").addEventListener("mouseleave", stopRecording);
    $("#btnMic").addEventListener("touchstart", function (e) { e.preventDefault(); startRecording(); }, { passive: false });
    $("#btnMic").addEventListener("touchend", function (e) { e.preventDefault(); stopRecording(); }, { passive: false });
    document.addEventListener("keydown", function (e) {
      var inField = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target && e.target.tagName) || "");
      if (e.key === "Escape") {
        if (!$("#confirmModal").hidden) { e.preventDefault(); resolveConfirm(false); return; }
        if (!$("#checkModal").hidden) { e.preventDefault(); $("#checkModal").hidden = true; return; }
        var now = Date.now();
        if (now - state.lastEscape < 700) {
          state.lastEscape = 0;
          e.preventDefault();
          emergencyStop();
        } else {
          state.lastEscape = now;
          if (state.running) toast("再按一次 Esc 立即停止并切回演练", "", 1800);
        }
        return;
      }
      if (e.key === "Enter" && !$("#confirmModal").hidden) { e.preventDefault(); resolveConfirm(true); return; }
      if (e.key === "Enter" && inField && e.target.id === "taskInput" && !e.shiftKey && !e.isComposing) {
        e.preventDefault(); runTask();
      }
    });
    window.addEventListener("beforeunload", function () {
      if (state.es) { try { state.es.close(); } catch (e) {} }
    });
  }
  function selectTab(name) {
    $$("#tabs button").forEach(function (b) { b.classList.toggle("on", b.getAttribute("data-tab") === name); });
    $$(".tab-body").forEach(function (b) { b.hidden = b.getAttribute("data-panel") !== name; });
    if (name === "history") loadHistory();
    if (name === "priv" && state.cfg && state.cfg.privacy && state.cfg.privacy.store_screenshots) loadShots();
    if (name === "safety" && state.meta) { renderHotkeyStatus(); }
  }

  function init() {
    setTheme();
    bind();
    refreshState().then(function (data) {
      if (!data || !data.ok) return;
      connectEvents();
      refreshFrame(state.demoDefault);
      if (state.demoDefault) setDemoUi(true);
      setInterval(function () {
        if (state.autoFollow && !state.running && !state.demo) refreshFrame(false);
      }, 3000);
      // 首次使用引导
      if (!state.demoDefault && state.cfg && state.cfg.ui && !state.cfg.ui.onboarding_done) {
        setTimeout(function () {
          toast("第一次使用？先点右上角「权限自检」，或试试「演示模式」", "", 6000);
          api("/api/config", { method: "POST", json: { patch: { ui: { onboarding_done: true } } } });
        }, 900);
      }
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
