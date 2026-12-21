(() => {
  const state = {
    token: localStorage.getItem("hv_token") || "",
    user: null,
    theme: localStorage.getItem("hv_theme") || "light",
    page: "dashboard",
    recScope: "all",
    recPage: 1,
    recSelectedUid: null,
    recDetail: null,
    shareDir: "received",
    engineers: [],
    devices: [],
    analyticsData: null,
    anScatterMode: "u1ma_i75",
    anSpcMetric: "u1ma",
    anDistMode: "hist",
    anRightMode: "engineer",
    dashTrend90d: [],
    dashTrendDays: 14,
    dashTrendStyle: "combo",
    clockOffsetMs: 0,
    clockSource: "本机时钟",
    clockSynced: false,
  };

  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));

  function applyTheme(theme) {
    state.theme = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", state.theme);
    localStorage.setItem("hv_theme", state.theme);
    const btn = $("theme-toggle-btn");
    if (btn) btn.textContent = state.theme === "dark" ? "浅色模式" : "深色模式";
    if (state.page === "dashboard" && state.dashTrend90d.length) drawTrendChart();
    if (state.recDetail) drawVICurve(state.recDetail);
    if (state.page === "analytics" && state.analyticsData) renderAnalyticsCharts();
  }

  function showToast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.classList.remove("hidden");
    clearTimeout(t._timer);
    t._timer = setTimeout(() => t.classList.add("hidden"), 2600);
  }

  async function api(path, options = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
    const res = await fetch(path, { ...options, headers });
    if (res.status === 401 && path !== "/api/v1/auth/login") {
      doLogout(true);
      throw new Error("登录已过期，请重新登录");
    }
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { raw: text }; }
    if (!res.ok) throw new Error(data.detail || data.message || `请求失败 (${res.status})`);
    return data;
  }

  async function downloadFile(url, fallbackName) {
    const res = await fetch(url, { headers: state.token ? { Authorization: `Bearer ${state.token}` } : {} });
    if (!res.ok) throw new Error(`导出失败 (${res.status})`);
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = fallbackName;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(a.href);
  }

  function openModal(title, html) {
    $("modal-title").textContent = title;
    $("modal-body").innerHTML = html;
    $("modal-backdrop").classList.remove("hidden");
  }
  function closeModal() {
    $("modal-backdrop").classList.add("hidden");
  }

  async function syncServerClock(forceNtp = false) {
    try {
      const t0 = Date.now();
      const info = forceNtp
        ? await api("/api/v1/time/sync", { method: "POST" })
        : await fetch("/api/v1/time").then((r) => r.json());
      const t1 = Date.now();
      if (info && info.unix_ms) {
        state.clockOffsetMs = info.unix_ms - (t0 + (t1 - t0) / 2);
        state.clockSynced = !!info.ntp_synced;
        state.clockSource = info.ntp_synced
          ? `NTP(${info.ntp_source}, 偏${info.offset_ms >= 0 ? "+" : ""}${info.offset_ms}ms)`
          : "服务器本地时钟";
        renderTopClock();
        if (forceNtp) showToast(`已向阿里/腾讯 NTP 重新对时：${state.clockSource}`);
      }
    } catch {}
  }

  function authoritativeNow() {
    return new Date(Date.now() + (state.clockOffsetMs || 0));
  }

  function fmtDateTime(d) {
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }

  function renderTopClock() {
    const el = $("top-ntp-clock");
    if (!el) return;
    el.textContent = `${fmtDateTime(authoritativeNow())} · ${state.clockSynced ? "NTP" : "本地"}`;
    el.title = `时间来源：${state.clockSource}（内置阿里云/腾讯云 14 节点，点击立即重对时）`;
  }

  async function refreshHealth() {
    try {
      const h = await fetch("/api/v1/health").then((r) => r.json());
      const ok = h.mysql?.ok && h.redis?.ok;
      $("login-health").textContent = ok ? "MySQL + Redis 运行正常" : "部分组件异常";
      $("st-mysql").textContent = h.mysql?.ok ? "正常" : "异常";
      $("st-mysql").style.color = h.mysql?.ok ? "var(--ok)" : "var(--danger)";
      $("st-redis").textContent = h.redis?.ok ? `正常 (${h.redis.used_memory_human || "-"})` : "异常";
      $("st-redis").style.color = h.redis?.ok ? "var(--ok)" : "var(--danger)";
    } catch {
      $("login-health").textContent = "无法连接后端服务";
    }
  }

  async function doLogin(e) {
    e.preventDefault();
    $("login-error").classList.add("hidden");
    try {
      const data = await api("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify({
          username: $("login-username").value.trim(),
          password: $("login-password").value,
        }),
      });
      state.token = data.token;
      state.user = data.user;
      localStorage.setItem("hv_token", data.token);
      enterApp();
    } catch (err) {
      $("login-error").textContent = err.message;
      $("login-error").classList.remove("hidden");
    }
  }

  async function doLogout(silent = false) {
    if (!silent && state.token) {
      try { await api("/api/v1/auth/logout", { method: "POST" }); } catch {}
    }
    state.token = "";
    state.user = null;
    localStorage.removeItem("hv_token");
    $("app-view").classList.add("hidden");
    $("login-view").classList.remove("hidden");
  }

  async function enterApp(initialPage = "dashboard", initialScope = "") {
    try {
      const me = await api("/api/v1/auth/me");
      state.user = me.user;
    } catch {
      doLogout(true);
      return;
    }
    $("login-view").classList.add("hidden");
    $("app-view").classList.remove("hidden");
    $("user-pill").textContent = `${state.user.display_name} (${state.user.role})`;
    const isAdmin = state.user.role === "ADMIN";
    $("eng-add-btn").classList.toggle("hidden", !isAdmin);
    $("rel-add-btn").classList.toggle("hidden", !isAdmin);
    await Promise.all([loadEngineersRoster(), loadDevicesRoster()]);
    await refreshHealth();
    if (initialScope) {
      state.recScope = initialScope;
      document.querySelectorAll("#record-scope-tabs .seg-btn").forEach((x) => x.classList.toggle("active", x.dataset.scope === initialScope));
    }
    switchPage(initialPage || "dashboard");
  }

  const PAGE_TITLES = {
    dashboard: "总览仪表盘",
    records: "数据中心 · 我的数据",
    analytics: "质量分析图表",
    quality: "批次良率与规格",
    devices: "测试机台台账",
    shares: "分享流转中心",
    feedback: "反馈与建议",
    engineers: "工程师名单",
    releases: "版本与审计",
  };

  function switchPage(page) {
    state.page = page;
    $("page-title").textContent = PAGE_TITLES[page] || page;
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.page === page));
    document.querySelectorAll(".page").forEach((s) => s.classList.toggle("active", s.id === `page-${page}`));
    if (page === "dashboard") loadDashboard();
    if (page === "records") loadRecords();
    if (page === "analytics") loadAnalyticsPage();
    if (page === "quality") loadQualityPage();
    if (page === "devices") loadDevicesPage();
    if (page === "shares") loadShares();
    if (page === "feedback") loadFeedback();
    if (page === "engineers") loadEngineersTable();
    if (page === "releases") { loadReleases(); loadAuditLogs(); }
  }

  async function loadDevicesRoster() {
    try {
      const res = await api("/api/v1/devices?include_retired=false");
      state.devices = res.items || [];
      const sel = $("rec-device-filter");
      if (sel) {
        const cur = sel.value;
        sel.innerHTML = `<option value="">全部机台</option>` + state.devices
          .map((d) => `<option value="${d.id}">${esc(d.device_code)} · ${esc(d.device_name)}</option>`)
          .join("");
        sel.value = cur;
      }
    } catch {}
  }

  async function loadEngineersRoster() {
    try {
      const res = await api("/api/v1/engineers");
      state.engineers = res.items || [];
      const sel = $("detail-share-recipient");
      sel.innerHTML = `<option value="全部同事">全部同事</option>` + state.engineers
        .map((e) => `<option value="${esc(e.display_name)}">${esc(e.display_name)} (${esc(e.emp_code)})</option>`)
        .join("");
    } catch {}
  }

  function stateBadge(st, display) {
    const cls = st === "VALID" ? "badge-green" : (st === "FAULT" ? "badge-red" : (st === "STOPPED" ? "badge-orange" : "badge-gray"));
    return `<span class="badge ${cls}">${esc(display || st || "-")}</span>`;
  }

  // ---- 1. 总览仪表盘 ----
  async function loadDashboard() {
    try {
      const d = await api("/api/v1/dashboard");
      const k = d.kpi;
      $("dash-cache-hint").textContent = d.from_cache ? "Redis 缓存命中 (30s)" : "MySQL 实时统计";
      $("kpi-grid").innerHTML = `
        <div class="kpi-card"><div class="kpi-label">累计测试记录</div><div class="kpi-val c-blue">${k.total_records}</div><div class="kpi-sub">真实串口 ${k.real_serial_records} · 模拟器 ${k.simulator_records}</div></div>
        <div class="kpi-card"><div class="kpi-label">有效测试占比</div><div class="kpi-val c-green">${k.valid_rate}%</div><div class="kpi-sub">有效记录 ${k.valid_records} 条</div></div>
        <div class="kpi-card"><div class="kpi-label">今日新增测试</div><div class="kpi-val">${k.today_records}</div><div class="kpi-sub">总后台全员共享 ${k.hub_records} 条</div></div>
        <div class="kpi-card"><div class="kpi-label">团队分享流转</div><div class="kpi-val c-blue">${k.total_shares}</div><div class="kpi-sub">启用工程师 ${k.active_engineers} 人</div></div>
        <div class="kpi-card"><div class="kpi-label">待处理反馈</div><div class="kpi-val ${k.open_feedbacks > 0 ? "c-orange" : "c-green"}">${k.open_feedbacks}</div><div class="kpi-sub">数据工程 + 软件建议</div></div>
        <div class="kpi-card" id="kpi-devices-card" style="cursor:pointer;" title="点击进入测试机台台账"><div class="kpi-label">在用测试机台</div><div class="kpi-val ${k.calib_alert_devices > 0 ? "c-orange" : "c-green"}">${k.active_devices ?? 0} 台</div><div class="kpi-sub">${k.calib_alert_devices > 0 ? `⚠ ${k.calib_alert_devices} 台即将/已超校准期` : "全部机台校准期内"}</div></div>
      `;
      $("kpi-devices-card")?.addEventListener("click", () => switchPage("devices"));
      state.dashTrend90d = (d.trend_90d && d.trend_90d.length) ? d.trend_90d : (d.trend_14d || []);
      drawTrendChart();
      const fbStatusMap = {
        OPEN: ["badge-orange", "待处理"],
        IN_REVIEW: ["badge-blue", "处理中"],
        RESOLVED: ["badge-green", "已解决"],
        CLOSED: ["badge-gray", "已关闭"],
      };
      $("dash-feedback-list").innerHTML = (d.recent_feedbacks || []).length
        ? d.recent_feedbacks.map((f) => {
          const [bCls, bTxt] = fbStatusMap[f.status] || ["badge-gray", f.status];
          return `
          <div class="mini-item">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
              <b>${f.category === "data_feedback" ? "数据反馈" : "软件建议"} · ${esc(f.submitter_name)}</b>
              <span class="badge ${bCls}">${esc(bTxt)}</span>
            </div>
            <div style="margin-top:5px;">${esc(f.content)}</div>
            <div class="muted mono" style="margin-top:4px;font-size:11.5px;">${esc(f.created_at)}</div>
          </div>`;
        }).join("")
        : `<div class="empty-box">暂无反馈记录</div>`;

      $("dash-recent-tbody").innerHTML = (d.recent_records || []).length
        ? d.recent_records.map((r) => `
          <tr>
            <td class="mono">${esc(r.record_uid)}</td>
            <td><b>${esc(r.product_id || "未填")}</b></td>
            <td>${esc(r.batch_id || "-")}</td>
            <td>${esc(r.owner_name)}</td>
            <td class="mono">${r.u1ma_v != null ? r.u1ma_v.toFixed(2) : "-"}</td>
            <td class="mono">${r.i75_ua != null ? r.i75_ua.toFixed(2) : "-"}</td>
            <td>${stateBadge(r.result_state, r.result_display)}</td>
            <td><span class="badge ${r.run_mode === "真实串口" ? "badge-blue" : "badge-gray"}">${esc(r.run_mode)}</span></td>
            <td class="mono">${esc(r.tested_at)}</td>
            <td><button class="btn btn-ghost btn-sm" data-open-rec="${esc(r.record_uid)}">曲线</button></td>
          </tr>`).join("")
        : `<tr><td colspan="10" class="empty-box">暂无入库数据，在桌面端运行测试并分享/上传后即可在此查看</td></tr>`;

      document.querySelectorAll("[data-open-rec]").forEach((btn) => {
        btn.addEventListener("click", () => {
          state.recSelectedUid = btn.dataset.openRec;
          switchPage("records");
          loadRecordDetail(btn.dataset.openRec);
        });
      });
    } catch (err) {
      showToast(err.message);
    }
  }

  function drawTrendChart() {
    const all = state.dashTrend90d || [];
    const days = state.dashTrendDays || 14;
    const style = state.dashTrendStyle || "combo";
    const items = all.slice(-days);

    const titleEl = $("dash-trend-title");
    if (titleEl) {
      const styleLabel = style === "area" ? "面积趋势" : (style === "rate" ? "有效率占比" : "柱线组合");
      titleEl.textContent = `测试趋势分析 · 近 ${days} 天（${styleLabel}）`;
    }

    const legendEl = $("dash-trend-legend");
    if (legendEl) {
      if (style === "area") {
        legendEl.innerHTML = `
          <span class="legend-item"><span class="legend-line" style="background:var(--primary);"></span>总测试量</span>
          <span class="legend-item"><span class="legend-dot dot-green"></span>有效完成</span>
          <span class="legend-item"><span class="legend-dot dot-red"></span>异常日标记</span>
        `;
      } else if (style === "rate") {
        legendEl.innerHTML = `
          <span class="legend-item"><span class="legend-dot dot-green"></span>有效占比</span>
          <span class="legend-item"><span class="legend-dot dot-red"></span>异常/停止</span>
          <span class="legend-item"><span class="legend-line" style="background:#f59e0b;"></span>95% 目标线</span>
        `;
      } else {
        legendEl.innerHTML = `
          <span class="legend-item"><span class="legend-dot dot-green"></span>有效完成</span>
          <span class="legend-item"><span class="legend-dot dot-red"></span>异常/停止</span>
          <span class="legend-item"><span class="legend-line" style="background:#6366f1;"></span>日有效率</span>
        `;
      }
    }

    if (window.HVCharts?.renderDashboardTrend) {
      window.HVCharts.renderDashboardTrend($("trend-canvas"), $("dash-trend-tip"), items, {
        isDark: state.theme === "dark",
        style,
        days,
      });
    }

    const sumEl = $("dash-trend-summary");
    if (sumEl) {
      const tot = items.reduce((a, x) => a + Number(x.total || 0), 0);
      const val = items.reduce((a, x) => a + Number(x.valid || 0), 0);
      const inv = Math.max(0, tot - val);
      const rate = tot > 0 ? ((val / tot) * 100).toFixed(1) + "%" : "-";
      const activeDays = items.filter((x) => Number(x.total || 0) > 0).length;
      const avgPerDay = activeDays > 0 ? (tot / activeDays).toFixed(1) : "0.0";
      sumEl.innerHTML = `
        <div class="trend-stat"><span>近 ${days} 天总量</span><b class="c-blue">${tot} 片</b></div>
        <div class="trend-stat"><span>有效完成</span><b class="c-green">${val} 片</b></div>
        <div class="trend-stat"><span>异常 / 停止</span><b class="${inv > 0 ? "c-red" : "c-green"}">${inv} 片</b></div>
        <div class="trend-stat"><span>周期有效率</span><b class="${tot && val / tot >= 0.95 ? "c-green" : "c-orange"}">${rate}</b></div>
        <div class="trend-stat"><span>活跃日均产量</span><b>${avgPerDay} 片/天</b></div>
      `;
    }
  }

  // ---- 2. 数据中心 / 我的数据 ----
  function currentRecordQueryParams() {
    const p = new URLSearchParams();
    p.set("scope", state.recScope);
    if ($("rec-keyword").value.trim()) p.set("keyword", $("rec-keyword").value.trim());
    if ($("rec-date-preset").value) p.set("date_preset", $("rec-date-preset").value);
    if ($("rec-result-state").value) p.set("result_state", $("rec-result-state").value);
    if ($("rec-run-mode").value) p.set("run_mode", $("rec-run-mode").value);
    if ($("rec-device-filter")?.value) p.set("device_id", $("rec-device-filter").value);
    if ($("rec-hide-sim")?.checked) p.set("exclude_simulator", "true");
    p.set("page", String(state.recPage));
    p.set("page_size", "15");
    return p;
  }

  async function loadRecords() {
    try {
      const res = await api(`/api/v1/records?${currentRecordQueryParams().toString()}`);
      $("rec-total-label").textContent = `共 ${res.total} 条`;
      const items = res.items || [];
      $("rec-tbody").innerHTML = items.length
        ? items.map((r) => `
          <tr class="${r.record_uid === state.recSelectedUid ? "selected" : ""}" data-uid="${esc(r.record_uid)}">
            <td><b>${esc(r.product_id || "未填产品")}</b><div class="muted">批次 ${esc(r.batch_id || "-")} · #${esc(r.record_uid)}${r.device_code ? ` · 机台 ${esc(r.device_code)}` : ""}</div></td>
            <td>${esc(r.owner_name)}${r.uploaded_to_hub ? '<div class="badge badge-blue" style="margin-top:3px;">总后台</div>' : ""}</td>
            <td class="mono">${r.u1ma_v != null ? r.u1ma_v.toFixed(2) + "V" : "-"}</td>
            <td class="mono">${r.i75_ua != null ? r.i75_ua.toFixed(2) + "µA" : "-"}${r.alpha_val != null ? `<div class="muted">α=${r.alpha_val.toFixed(1)}</div>` : ""}</td>
            <td>${stateBadge(r.result_state, r.result_display)}<div class="muted" style="margin-top:2px;">${esc(r.run_mode)}</div></td>
            <td>${esc((r.note || "").slice(0, 28))}</td>
            <td class="mono">${esc(r.tested_at)}</td>
          </tr>`).join("")
        : `<tr><td colspan="7" class="empty-box">暂无匹配的测试记录</td></tr>`;

      document.querySelectorAll("#rec-tbody tr[data-uid]").forEach((tr) => {
        tr.addEventListener("click", () => {
          state.recSelectedUid = tr.dataset.uid;
          document.querySelectorAll("#rec-tbody tr").forEach((x) => x.classList.remove("selected"));
          tr.classList.add("selected");
          loadRecordDetail(tr.dataset.uid);
        });
      });

      const totalPages = Math.max(1, Math.ceil(res.total / res.page_size));
      $("rec-pager").innerHTML = `
        <button class="btn btn-ghost btn-sm" id="pg-prev" ${state.recPage <= 1 ? "disabled" : ""}>上一页</button>
        <span>第 ${state.recPage} / ${totalPages} 页</span>
        <button class="btn btn-ghost btn-sm" id="pg-next" ${state.recPage >= totalPages ? "disabled" : ""}>下一页</button>
      `;
      $("pg-prev").onclick = () => { if (state.recPage > 1) { state.recPage--; loadRecords(); } };
      $("pg-next").onclick = () => { if (state.recPage < totalPages) { state.recPage++; loadRecords(); } };
    } catch (err) {
      showToast(err.message);
    }
  }

  async function loadRecordDetail(uid) {
    try {
      const res = await api(`/api/v1/records/${encodeURIComponent(uid)}`);
      const r = res.item;
      state.recDetail = r;
      $("detail-empty").classList.add("hidden");
      $("detail-body").classList.remove("hidden");
      $("detail-excel-btn").classList.remove("hidden");
      $("detail-delete-btn").classList.remove("hidden");
      $("detail-title").textContent = `${r.product_id || "未填产品"} · 批次 ${r.batch_id || "-"} (#${r.record_uid})`;

      $("detail-metrics").innerHTML = `
        <div class="metric-tile"><span>U1mA (V)</span><b class="c-blue">${r.u1ma_v != null ? r.u1ma_v.toFixed(2) + " V" : "无效"}</b></div>
        <div class="metric-tile"><span>U0.1mA / 非线性系数 α</span><b>${r.u01ma_v != null ? r.u01ma_v.toFixed(1) + "V" : "-"} / ${r.alpha_val != null ? "α=" + r.alpha_val.toFixed(2) : "-"}</b></div>
        <div class="metric-tile"><span>0.75U1mA / I75</span><b class="c-green">${r.v75_v != null ? r.v75_v.toFixed(1) + "V" : "-"} · ${r.i75_ua != null ? r.i75_ua.toFixed(2) + " µA" : "-"}</b></div>
        <div class="metric-tile"><span>归属 / 机台</span><b>${esc(r.owner_name)} · ${esc(r.device_code || "未绑机台")}</b></div>
        <div class="metric-tile"><span>结果 / 模式</span><b>${esc(r.result_display || r.result_state)} (${esc(r.run_mode)})</b></div>
        <div class="metric-tile"><span>SESSION / 采样点</span><b class="mono">${esc(r.session_code)} · ${r.sample_count}点</b></div>
      `;
      $("detail-note-input").value = r.note || "";
      $("detail-share-hub").checked = !!r.uploaded_to_hub;

      $("detail-note-history").innerHTML = (r.note_history || []).length
        ? r.note_history.slice(0, 5).map((h) => `
          <div class="history-item">
            <b>${esc(h.editor_name)}</b> <span class="muted">${esc(h.created_at)}</span>：
            「${esc(h.old_note || "空")}」 → 「${esc(h.new_note || "空")}」
          </div>`).join("")
        : `<div class="muted">暂无备注修改记录</div>`;

      $("detail-shares-list").innerHTML = (r.shares || []).length
        ? r.shares.map((s) => `
          <div class="history-item">
            <b>${esc(s.sender_name)}</b> → <b>${esc(s.target_label)}</b>
            <span class="badge badge-blue">${esc(s.read_status)}</span>
            <span class="muted">${esc(s.created_at)}</span>
          </div>`).join("")
        : `<div class="muted">尚未分享给其他同事</div>`;

      drawVICurve(r);
    } catch (err) {
      showToast(err.message);
    }
  }

  function drawVICurve(record, hoverIdx = -1) {
    const canvas = $("vi-canvas");
    const samples = record?.samples || [];
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const W = Math.max(360, rect.width || 560);
    const H = 250;
    canvas.width = W * dpr;
    canvas.height = H * dpr;
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, W, H);

    const isDark = state.theme === "dark";
    const pad = { l: 54, r: 28, t: 18, b: 36 };
    const pw = W - pad.l - pad.r;
    const ph = H - pad.t - pad.b;

    if (!samples.length) {
      ctx.fillStyle = isDark ? "#93a2b8" : "#5b6576";
      ctx.font = "13px sans-serif";
      ctx.fillText("该记录暂无归档曲线采样点", pad.l + 40, H / 2);
      return;
    }

    const xs = samples.map((p) => Number(p[1] || 0)); // 默认 I(µA) 为横轴，V(V) 为纵轴（与桌面端默认「电流-电压」一致）
    const ys = samples.map((p) => Number(p[0] || 0));
    const maxX = Math.max(10, ...xs) * 1.05;
    const maxY = Math.max(10, ...ys, record.u1ma_v || 0) * 1.08;
    const mapX = (x) => pad.l + (x / maxX) * pw;
    const mapY = (y) => pad.t + ph - (y / maxY) * ph;

    // 网格
    ctx.strokeStyle = isDark ? "#2c384d" : "#e3e8f0";
    ctx.fillStyle = isDark ? "#93a2b8" : "#5b6576";
    ctx.font = "11px Consolas, monospace";
    for (let i = 0; i <= 4; i++) {
      const y = pad.t + ph - (ph * i) / 4;
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
      ctx.fillText(`${((maxY * i) / 4).toFixed(0)}V`, 4, y + 4);
      const x = pad.l + (pw * i) / 4;
      ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, pad.t + ph); ctx.stroke();
      ctx.textAlign = i === 0 ? "left" : (i === 4 ? "right" : "center");
      ctx.fillText(`${((maxX * i) / 4).toFixed(0)}µA`, x, H - 12);
      ctx.textAlign = "left";
    }

    // U1mA / 0.75U1mA 参考线
    if (record.u1ma_v != null) {
      const yU1 = mapY(record.u1ma_v);
      ctx.save();
      ctx.setLineDash([5, 4]);
      ctx.strokeStyle = isDark ? "#34d399" : "#107c10";
      ctx.beginPath(); ctx.moveTo(pad.l, yU1); ctx.lineTo(W - pad.r, yU1); ctx.stroke();
      ctx.fillStyle = isDark ? "#34d399" : "#107c10";
      ctx.fillText(`U1mA=${record.u1ma_v.toFixed(1)}V`, pad.l + 6, yU1 - 5);
      ctx.restore();
    }
    if (record.v75_v != null) {
      const y75 = mapY(record.v75_v);
      ctx.save();
      ctx.setLineDash([3, 4]);
      ctx.strokeStyle = isDark ? "#fbbf24" : "#c46a0a";
      ctx.beginPath(); ctx.moveTo(pad.l, y75); ctx.lineTo(W - pad.r, y75); ctx.stroke();
      ctx.fillStyle = isDark ? "#fbbf24" : "#c46a0a";
      ctx.fillText(`0.75U1mA=${record.v75_v.toFixed(1)}V`, pad.l + 6, y75 - 5);
      ctx.restore();
    }

    // 渐变面积填充 + 曲线
    const grad = ctx.createLinearGradient(0, pad.t, 0, pad.t + ph);
    grad.addColorStop(0, isDark ? "rgba(71,158,245,0.32)" : "rgba(15,108,189,0.22)");
    grad.addColorStop(1, "rgba(15,108,189,0.01)");
    ctx.beginPath();
    ctx.moveTo(mapX(xs[0]), pad.t + ph);
    for (let i = 0; i < samples.length; i++) ctx.lineTo(mapX(xs[i]), mapY(ys[i]));
    ctx.lineTo(mapX(xs[samples.length - 1]), pad.t + ph);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    ctx.beginPath();
    for (let i = 0; i < samples.length; i++) {
      const px = mapX(xs[i]), py = mapY(ys[i]);
      if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    }
    ctx.strokeStyle = isDark ? "#479ef5" : "#0f6cbd";
    ctx.lineWidth = 2.2;
    ctx.stroke();

    // 悬停十字准星
    if (hoverIdx >= 0 && hoverIdx < samples.length) {
      const px = mapX(xs[hoverIdx]), py = mapY(ys[hoverIdx]);
      ctx.save();
      ctx.setLineDash([3, 3]);
      ctx.strokeStyle = isDark ? "#e2e8f0" : "#334155";
      ctx.beginPath(); ctx.moveTo(px, pad.t); ctx.lineTo(px, pad.t + ph); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(pad.l, py); ctx.lineTo(W - pad.r, py); ctx.stroke();
      ctx.restore();
      ctx.beginPath();
      ctx.arc(px, py, 4.5, 0, Math.PI * 2);
      ctx.fillStyle = isDark ? "#fbbf24" : "#c50f1f";
      ctx.fill();
      const pt = samples[hoverIdx];
      $("curve-hover-readout").textContent = `V=${Number(pt[0]).toFixed(2)}V  I=${Number(pt[1]).toFixed(2)}µA  OUT=${pt[2] ?? "-"}  SEQ=${pt[3] ?? "-"}`;
    }

    canvas._plotMeta = { pad, pw, ph, maxX, maxY, xs, ys };
  }

  $("vi-canvas").addEventListener("mousemove", (ev) => {
    const canvas = $("vi-canvas");
    const m = canvas._plotMeta;
    if (!m || !state.recDetail) return;
    const rect = canvas.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const targetI = ((mx - m.pad.l) / m.pw) * m.maxX;
    let best = 0, bestDist = Infinity;
    for (let i = 0; i < m.xs.length; i++) {
      const d = Math.abs(m.xs[i] - targetI);
      if (d < bestDist) { bestDist = d; best = i; }
    }
    drawVICurve(state.recDetail, best);
  });

  // ---- 2.3 质量分析图表（散点合格框 / SPC / 直方图与批次 / 人员机台与帕累托） ----
  function openRecordFromChart(uid) {
    if (!uid) return;
    state.recSelectedUid = uid;
    switchPage("records");
    loadRecordDetail(uid);
  }

  async function loadAnalyticsPage() {
    try {
      const p = new URLSearchParams();
      if ($("an-date-preset").value) p.set("date_preset", $("an-date-preset").value);
      if ($("an-batch").value) p.set("batch_id", $("an-batch").value);
      if ($("an-engineer").value) p.set("engineer_id", $("an-engineer").value);
      if ($("an-device").value) p.set("device_id", $("an-device").value);
      if ($("an-spec").value) p.set("spec_id", $("an-spec").value);
      if ($("an-keyword").value.trim()) p.set("keyword", $("an-keyword").value.trim());
      p.set("exclude_simulator", $("an-exclude-sim").checked ? "true" : "false");

      const data = await api(`/api/v1/analytics/charts?${p.toString()}`);
      state.analyticsData = data;

      // 填充筛选下拉项（保持当前选中值）
      const opts = data.filter_options || {};
      const fillSel = (id, placeholder, list, valFn, labelFn) => {
        const el = $(id);
        if (!el) return;
        const prev = el.value;
        el.innerHTML = `<option value="">${placeholder}</option>` + (list || [])
          .map((item) => `<option value="${esc(valFn(item))}">${esc(labelFn(item))}</option>`)
          .join("");
        el.value = prev;
      };
      fillSel("an-batch", "全部批次", opts.batches, (b) => b, (b) => b);
      fillSel("an-engineer", "全部工程师", opts.engineers, (e) => e.id, (e) => `${e.display_name} (${e.emp_code})`);
      fillSel("an-device", "全部机台", opts.devices, (d) => d.id, (d) => `${d.device_code} · ${d.device_name}`);
      fillSel("an-spec", "自动匹配工艺规格", opts.specs, (s) => s.id, (s) => `${s.spec_code} (${s.u1ma_min_v}~${s.u1ma_max_v}V)`);

      const s = data.summary || {};
      const spec = data.active_spec;
      $("an-kpi-grid").innerHTML = `
        <div class="kpi-card"><div class="kpi-label">筛选样本 / 有效</div><div class="kpi-val c-blue">${s.valid ?? 0} / ${s.total ?? 0}</div><div class="kpi-sub">有效率 ${s.valid_rate ?? 0}%</div></div>
        <div class="kpi-card"><div class="kpi-label">规格合格率 (PASS)</div><div class="kpi-val ${s.pass_rate == null ? "" : (s.pass_rate >= 95 ? "c-green" : (s.pass_rate >= 85 ? "c-orange" : "c-red"))}">${s.pass_rate != null ? s.pass_rate.toFixed(1) + "%" : "未套规格"}</div><div class="kpi-sub">${spec ? `${esc(spec.spec_code)} · ${s.pass_count}合格 / ${s.fail_count}超差` : "请选择规格模板"}</div></div>
        <div class="kpi-card"><div class="kpi-label">U1mA 均值 ± σ</div><div class="kpi-val">${s.u1ma_avg != null ? s.u1ma_avg.toFixed(1) + "V" : "-"}</div><div class="kpi-sub">标准差 σ = ${s.u1ma_std != null ? s.u1ma_std.toFixed(2) + " V" : "-"}</div></div>
        <div class="kpi-card"><div class="kpi-label">工艺能力指数 Cpk</div><div class="kpi-val ${s.cpk != null && s.cpk >= 1.33 ? "c-green" : (s.cpk != null && s.cpk < 1 ? "c-red" : "c-orange")}">${s.cpk != null ? s.cpk.toFixed(2) : "-"}</div><div class="kpi-sub">建议 ≥ 1.33 表示工艺稳定</div></div>
        <div class="kpi-card"><div class="kpi-label">平均漏电流 I75</div><div class="kpi-val c-green">${s.i75_avg != null ? s.i75_avg.toFixed(2) + "µA" : "-"}</div><div class="kpi-sub">${spec ? `规格上限 ≤ ${spec.i75_max_ua} µA` : "0.75×U1mA 处漏电流"}</div></div>
        <div class="kpi-card"><div class="kpi-label">平均非线性系数 α</div><div class="kpi-val c-blue">${s.alpha_avg != null ? s.alpha_avg.toFixed(2) : "-"}</div><div class="kpi-sub">α = 1 / log10(U1mA / U0.1mA)</div></div>
      `;

      $("an-scatter-sub").textContent = spec
        ? `当前窗口 ${spec.spec_code}（U1mA: ${spec.u1ma_min_v}~${spec.u1ma_max_v}V，I75 ≤ ${spec.i75_max_ua}µA）；点击任意散点直达 V-I 曲线`
        : "未匹配到工艺规格，可在上方下拉手动指定规格以显示绿色合格框；点击散点可看曲线";

      renderAnalyticsCharts();
    } catch (err) {
      showToast(err.message);
    }
  }

  function renderCanvasWhitePng(renderFn, width, height) {
    const off = document.createElement("canvas");
    off.style.width = `${width}px`;
    off.style.height = `${height}px`;
    off.getBoundingClientRect = () => ({ width, height, left: 0, top: 0, right: width, bottom: height });
    renderFn(off);
    const out = document.createElement("canvas");
    out.width = off.width;
    out.height = off.height;
    const ctx = out.getContext("2d");
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, out.width, out.height);
    ctx.drawImage(off, 0, 0);
    return out.toDataURL("image/png");
  }

  function buildBatchQualityReportHtml() {
    const data = state.analyticsData;
    if (!data) { showToast("请先加载质量分析数据"); return null; }
    const s = data.summary || {};
    const spec = data.active_spec;
    const nowStr = fmtDateTime(authoritativeNow());
    const batchLabel = $("an-batch")?.value || (data.batch_comparison?.length === 1 ? data.batch_comparison[0].batch_id : "多批次汇总");
    const reportId = `QCR-${authoritativeNow().toISOString().replace(/[-:TZ.]/g, "").slice(0, 14)}`;

    // 离屏白底高清渲染 3 张核心报告图（打印清晰不耗黑墨）
    const dummyTip = document.createElement("div");
    const scatterImg = renderCanvasWhitePng(
      (c) => window.HVCharts.renderScatter(c, dummyTip, data, { isDark: false, onSelectRecord: () => {} }),
      760, 310
    );
    const spcImg = renderCanvasWhitePng(
      (c) => window.HVCharts.renderSPC(c, dummyTip, data, { isDark: false, metric: state.anSpcMetric, onSelectRecord: () => {} }),
      760, 270
    );
    const histImg = renderCanvasWhitePng(
      (c) => window.HVCharts.renderDistOrBatch(c, dummyTip, data, { isDark: false, mode: "hist" }),
      760, 270
    );

    const failRows = (data.scatter_points || []).filter((p) => p.status === "FAIL");
    const batchRows = (data.batch_comparison || []).slice(0, 20);
    const devRows = (data.device_stats || []).slice(0, 10);
    const engNames = (data.engineer_stats || []).map((e) => e.owner_name).join("、") || "-";
    const devNames = devRows.map((d) => d.device_code).join("、") || "-";

    return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<title>氧化锌电阻片 U1mA 批次质检报告 - ${esc(batchLabel)}</title>
<style>
  @page { size: A4 portrait; margin: 12mm; }
  * { box-sizing: border-box; }
  body { font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif; color: #111827; margin: 0; padding: 18px; background: #fff; font-size: 12.5px; line-height: 1.5; }
  .toolbar { display: flex; gap: 10px; justify-content: flex-end; margin-bottom: 12px; }
  .toolbar button { padding: 7px 14px; border-radius: 6px; border: 1px solid #cbd5e1; background: #0f6cbd; color: #fff; font-weight: 600; cursor: pointer; }
  .toolbar button.sec { background: #f8fafc; color: #111827; }
  @media print { body { padding: 0; } .toolbar { display: none !important; } .section { break-inside: avoid; } }
  .header { border-bottom: 2px solid #0f6cbd; padding-bottom: 10px; margin-bottom: 14px; display: flex; justify-content: space-between; align-items: flex-end; }
  .header h1 { margin: 0 0 4px; font-size: 20px; color: #0b2952; }
  .meta-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px 14px; background: #f8fafd; border: 1px solid #dbe2ec; border-radius: 8px; padding: 10px 12px; margin-bottom: 12px; font-size: 12px; }
  .kpi-grid { display: grid; grid-template-columns: repeat(6, 1fr); gap: 8px; margin-bottom: 14px; }
  .kpi { border: 1px solid #dbe2ec; border-radius: 8px; padding: 8px; text-align: center; background: #fcfdff; }
  .kpi span { display: block; font-size: 11px; color: #64748b; }
  .kpi b { font-size: 16px; font-family: Consolas, monospace; color: #0f6cbd; }
  .kpi b.ok { color: #107c10; } .kpi b.bad { color: #c50f1f; }
  .section { margin-bottom: 14px; }
  .section h2 { font-size: 14px; margin: 0 0 6px; padding-left: 8px; border-left: 4px solid #0f6cbd; color: #0b2952; }
  .chart-img { width: 100%; border: 1px solid #e2e8f0; border-radius: 6px; display: block; }
  table { width: 100%; border-collapse: collapse; font-size: 11.5px; margin-top: 4px; }
  th, td { border: 1px solid #cbd5e1; padding: 5px 7px; text-align: left; }
  th { background: #f1f5f9; font-weight: 700; }
  .mono { font-family: Consolas, monospace; }
  .bad { color: #c50f1f; font-weight: 700; }
  .ok { color: #107c10; font-weight: 700; }
  .sign-row { display: grid; grid-template-columns: repeat(3, 1fr); gap: 18px; margin-top: 22px; padding-top: 12px; border-top: 1px dashed #94a3b8; font-size: 12.5px; }
  .foot-note { margin-top: 14px; font-size: 11px; color: #64748b; }
</style>
</head>
<body>
  <div class="toolbar">
    <button onclick="window.print()">打印 / 另存为 PDF</button>
    <button class="sec" onclick="window.close()">关闭窗口</button>
  </div>
  <div class="header">
    <div>
      <h1>氧化锌电阻片 U1mA 批次质量检验报告</h1>
      <div style="color:#475569;">VaristorPro 氧化锌压敏电阻智能测试总后台自动生成 · 协议 0.3 纯 Decimal 精度</div>
    </div>
    <div style="text-align:right;" class="mono">
      <div>报告单号：<b>${esc(reportId)}</b></div>
      <div>生成时间：${esc(nowStr)}</div>
    </div>
  </div>

  <div class="meta-grid">
    <div><b>检验批次：</b>${esc(batchLabel)}</div>
    <div><b>工艺规格：</b>${spec ? `${esc(spec.spec_code)} (${spec.u1ma_min_v}~${spec.u1ma_max_v}V, I75≤${spec.i75_max_ua}µA)` : "未指定规格窗口"}</div>
    <div><b>检验人：</b>${esc(engNames)}</div>
    <div><b>测试机台：</b>${esc(devNames)}</div>
    <div><b>权威对时源：</b>${esc(state.clockSource)}</div>
    <div><b>操作员：</b>${esc(state.user?.display_name || "-")}</div>
  </div>

  <div class="kpi-grid">
    <div class="kpi"><span>样本 / 有效</span><b>${s.valid ?? 0}/${s.total ?? 0}</b></div>
    <div class="kpi"><span>规格合格率</span><b class="${s.pass_rate != null && s.pass_rate < 95 ? "bad" : "ok"}">${s.pass_rate != null ? s.pass_rate.toFixed(1) + "%" : "-"}</b></div>
    <div class="kpi"><span>U1mA 均值±σ</span><b>${s.u1ma_avg != null ? s.u1ma_avg.toFixed(1) : "-"}±${s.u1ma_std != null ? s.u1ma_std.toFixed(1) : "-"}</b></div>
    <div class="kpi"><span>工艺能力 Cpk</span><b class="${s.cpk != null && s.cpk >= 1.33 ? "ok" : ""}">${s.cpk != null ? s.cpk.toFixed(2) : "-"}</b></div>
    <div class="kpi"><span>平均 I75</span><b class="ok">${s.i75_avg != null ? s.i75_avg.toFixed(2) + "µA" : "-"}</b></div>
    <div class="kpi"><span>平均 α 系数</span><b>${s.alpha_avg != null ? s.alpha_avg.toFixed(2) : "-"}</b></div>
  </div>

  <div class="section">
    <h2>一、U1mA – I75 工艺规格合格框散点图</h2>
    <img class="chart-img" src="${scatterImg}" alt="散点图" />
  </div>

  <div class="section">
    <h2>二、SPC 时间序列趋势控制图（±3σ 与规格限）</h2>
    <img class="chart-img" src="${spcImg}" alt="SPC趋势图" />
  </div>

  <div class="section">
    <h2>三、U1mA 分布直方图</h2>
    <img class="chart-img" src="${histImg}" alt="分布直方图" />
  </div>

  <div class="section">
    <h2>四、批次汇总与测试机台对照</h2>
    <table>
      <thead><tr><th>批次号</th><th>总量/有效</th><th>合格率</th><th>Cpk</th><th>U1mA 均值±σ (V)</th><th>I75 均值 (µA)</th><th>平均 α</th></tr></thead>
      <tbody>
        ${batchRows.length ? batchRows.map((b) => `<tr><td><b>${esc(b.batch_id)}</b></td><td class="mono">${b.total}/${b.valid}</td><td class="mono">${b.pass_rate != null ? b.pass_rate + "%" : "-"}</td><td class="mono">${b.cpk ?? "-"}</td><td class="mono">${b.u1ma_avg ?? "-"} ± ${b.u1ma_std ?? "-"}</td><td class="mono">${b.i75_avg ?? "-"}</td><td class="mono">${b.alpha_avg ?? "-"}</td></tr>`).join("") : `<tr><td colspan="7">无批次统计数据</td></tr>`}
      </tbody>
    </table>
    ${devRows.length ? `<table style="margin-top:8px;"><thead><tr><th>测试机台</th><th>名称</th><th>测片数/有效</th><th>U1mA 均值 (V)</th><th>I75 均值 (µA)</th><th>平均 α</th></tr></thead><tbody>${devRows.map((d) => `<tr><td class="mono"><b>${esc(d.device_code)}</b></td><td>${esc(d.device_name)}</td><td class="mono">${d.total}/${d.valid}</td><td class="mono">${d.u1ma_avg ?? "-"}</td><td class="mono">${d.i75_avg ?? "-"}</td><td class="mono">${d.alpha_avg ?? "-"}</td></tr>`).join("")}</tbody></table>` : ""}
  </div>

  <div class="section">
    <h2>五、超差电阻片（FAIL）明细清单（共 ${failRows.length} 片）</h2>
    <table>
      <thead><tr><th>记录单号</th><th>产品编号</th><th>批次</th><th>机台</th><th>工程师</th><th>U1mA (V)</th><th>I75 (µA)</th><th>α 系数</th><th>超差原因</th><th>测试时间</th></tr></thead>
      <tbody>
        ${failRows.length ? failRows.map((f) => `<tr><td class="mono">${esc(f.record_uid)}</td><td><b>${esc(f.product_id)}</b></td><td>${esc(f.batch_id)}</td><td class="mono">${esc(f.device_code)}</td><td>${esc(f.owner_name)}</td><td class="mono">${f.u1ma_v.toFixed(2)}</td><td class="mono">${f.i75_ua != null ? f.i75_ua.toFixed(2) : "-"}</td><td class="mono">${f.alpha_val != null ? f.alpha_val.toFixed(2) : "-"}</td><td class="bad">${esc(f.fail_reason)}</td><td class="mono">${esc(f.tested_at)}</td></tr>`).join("") : `<tr><td colspan="10" class="ok">当前筛选范围内全部有效样本均符合工艺规格，无超差片。</td></tr>`}
      </tbody>
    </table>
  </div>

  <div class="sign-row">
    <div>检验员签字：____________________</div>
    <div>工艺复核签字：__________________</div>
    <div>批准 / 日期：___________________</div>
  </div>
  <div class="foot-note">声明：本报告数据由 VaristorPro 智能测试总后台依据协议 0.3 采集归档数据自动统计生成；时间戳经阿里云/腾讯云 NTP 多源对时校准；真实高压测试须遵循现场电气安全与计量校准规范。</div>
</body>
</html>`;
  }

  function renderAnalyticsCharts() {
    const data = state.analyticsData;
    if (!data || !window.HVCharts) return;
    const isDark = state.theme === "dark";
    const scTitle = $("an-scatter-title");
    if (scTitle) {
      scTitle.textContent = state.anScatterMode === "u1ma_alpha"
        ? "图 1 · U1mA – 非线性系数 α 关联分布图"
        : (state.anScatterMode === "density"
          ? "图 1 · U1mA – I75 样本密度热力分布图"
          : "图 1 · U1mA – I75 工艺规格合格框散点图");
    }
    window.HVCharts.renderScatter($("an-scatter-canvas"), $("an-scatter-tip"), data, {
      isDark,
      mode: state.anScatterMode,
      onSelectRecord: openRecordFromChart,
    });
    window.HVCharts.renderSPC($("an-spc-canvas"), $("an-spc-tip"), data, {
      isDark,
      metric: state.anSpcMetric,
      onSelectRecord: openRecordFromChart,
    });
    window.HVCharts.renderDistOrBatch($("an-dist-canvas"), $("an-dist-tip"), data, {
      isDark,
      mode: state.anDistMode,
    });
    window.HVCharts.renderRightChart($("an-right-canvas"), $("an-right-tip"), data, {
      isDark,
      mode: state.anRightMode,
    });
  }

  // ---- 2.6 测试机台台账 ----
  function deviceCalibBadge(d) {
    if (!d.next_calib_date) return `<span class="badge badge-gray">未设到期日</span>`;
    if (d.calib_alert === "OVERDUE") return `<span class="badge badge-red">已超期 ${Math.abs(d.calib_days_left)} 天</span>`;
    if (d.calib_alert === "SOON") return `<span class="badge badge-orange">剩余 ${d.calib_days_left} 天到期</span>`;
    return `<span class="badge badge-green">正常 (剩 ${d.calib_days_left} 天)</span>`;
  }

  function deviceStatusBadge(st) {
    const map = {
      ACTIVE: ["badge-green", "在用"],
      MAINTENANCE: ["badge-orange", "维护中"],
      CALIB_DUE: ["badge-red", "待校准"],
      RETIRED: ["badge-gray", "已停用"],
    };
    const [cls, txt] = map[st] || ["badge-gray", st];
    return `<span class="badge ${cls}">${txt}</span>`;
  }

  function openDeviceModal(existing = null) {
    const isEdit = !!existing;
    const engOpts = `<option value="0">未指定</option>` + state.engineers
      .map((e) => `<option value="${e.id}" ${existing && existing.owner_engineer_id === e.id ? "selected" : ""}>${esc(e.display_name)} (${esc(e.emp_code)})</option>`)
      .join("");
    openModal(isEdit ? `编辑测试机台 · ${existing.device_code}` : "登记测试机台", `
      ${isEdit ? "" : `<label>机台编号（唯一，与桌面端一致）<input id="m-dev-code" type="text" placeholder="如 DEV-03" /></label>`}
      <label>机台名称<input id="m-dev-name" type="text" value="${esc(existing?.device_name || "")}" placeholder="如 3号高压直流源测试台" /></label>
      <label>设备型号 / 序列号<div class="inline-form">
        <input id="m-dev-model" type="text" value="${esc(existing?.model || "")}" placeholder="型号 如 HV-10kV" />
        <input id="m-dev-sn" type="text" value="${esc(existing?.serial_no || "")}" placeholder="序列号" />
      </div></label>
      <label>控制板固件 / 工位<div class="inline-form">
        <input id="m-dev-fw" type="text" value="${esc(existing?.firmware_version || "0.3.0")}" placeholder="固件版本" />
        <input id="m-dev-loc" type="text" value="${esc(existing?.location || "")}" placeholder="实验室工位" />
      </div></label>
      <label>责任工程师<select id="m-dev-owner">${engOpts}</select></label>
      <label>上次校准 / 下次到期日期<div class="inline-form">
        <input id="m-dev-lcal" type="date" value="${esc(existing?.last_calib_date || "")}" />
        <input id="m-dev-ncal" type="date" value="${esc(existing?.next_calib_date || "")}" />
      </div></label>
      <label>校准证书号 / 状态<div class="inline-form">
        <input id="m-dev-cert" type="text" value="${esc(existing?.calib_cert_no || "")}" placeholder="校准证书号" />
        <select id="m-dev-status">
          <option value="ACTIVE" ${existing?.status === "ACTIVE" ? "selected" : ""}>在用 (ACTIVE)</option>
          <option value="MAINTENANCE" ${existing?.status === "MAINTENANCE" ? "selected" : ""}>维护中</option>
          <option value="CALIB_DUE" ${existing?.status === "CALIB_DUE" ? "selected" : ""}>待校准</option>
          <option value="RETIRED" ${existing?.status === "RETIRED" ? "selected" : ""}>已停用</option>
        </select>
      </div></label>
      <label>备注<input id="m-dev-note" type="text" value="${esc(existing?.note || "")}" /></label>
      <button class="btn btn-primary" id="m-dev-save">${isEdit ? "保存修改" : "确认登记"}</button>
    `);
    $("m-dev-save").onclick = async () => {
      try {
        const body = {
          device_name: $("m-dev-name").value.trim(),
          model: $("m-dev-model").value.trim(),
          serial_no: $("m-dev-sn").value.trim(),
          firmware_version: $("m-dev-fw").value.trim(),
          location: $("m-dev-loc").value.trim(),
          owner_engineer_id: Number($("m-dev-owner").value) || null,
          last_calib_date: $("m-dev-lcal").value || null,
          next_calib_date: $("m-dev-ncal").value || null,
          calib_cert_no: $("m-dev-cert").value.trim(),
          status: $("m-dev-status").value,
          note: $("m-dev-note").value.trim(),
        };
        if (isEdit) {
          await api(`/api/v1/devices/${existing.id}`, { method: "PATCH", body: JSON.stringify(body) });
          showToast("测试机台信息已更新");
        } else {
          body.device_code = $("m-dev-code").value.trim();
          await api("/api/v1/devices", { method: "POST", body: JSON.stringify(body) });
          showToast("测试机台已登记");
        }
        closeModal();
        await loadDevicesRoster();
        loadDevicesPage();
      } catch (err) { showToast(err.message); }
    };
  }

  async function loadDevicesPage() {
    try {
      const inc = $("dev-show-retired")?.checked ? "true" : "false";
      const res = await api(`/api/v1/devices?include_retired=${inc}`);
      const items = res.items || [];
      const isAdmin = state.user?.role === "ADMIN";
      $("dev-tbody").innerHTML = items.length
        ? items.map((d) => `
          <tr>
            <td><b class="mono">${esc(d.device_code)}</b><div>${esc(d.device_name)}</div></td>
            <td><div>${esc(d.model || "-")}</div><div class="muted mono">SN: ${esc(d.serial_no || "-")} · FW ${esc(d.firmware_version || "-")}</div></td>
            <td>${esc(d.location || "-")}<div class="muted">${esc(d.note || "")}</div></td>
            <td>${esc(d.owner_name || "-")}</td>
            <td>
              <div>${deviceCalibBadge(d)}</div>
              <div class="muted mono" style="margin-top:3px;">${esc(d.last_calib_date || "-")} → ${esc(d.next_calib_date || "-")}</div>
              ${d.calib_cert_no ? `<div class="muted mono">证: ${esc(d.calib_cert_no)}</div>` : ""}
            </td>
            <td class="mono"><b>${d.record_count}</b> 条<div class="muted">${esc(d.latest_tested_at || "暂无记录")}</div></td>
            <td>${deviceStatusBadge(d.status)}</td>
            <td class="btn-group">
              <button class="btn btn-secondary btn-sm" data-edit-dev="${d.id}">编辑/校准</button>
              <button class="btn btn-ghost btn-sm" data-filter-dev="${d.id}">看图表</button>
              ${isAdmin ? `<button class="btn btn-danger btn-sm" data-del-dev="${d.id}">删除</button>` : ""}
            </td>
          </tr>`).join("")
        : `<tr><td colspan="8" class="empty-box">暂无测试机台台账，点击右上角「+ 登记测试机台」添加</td></tr>`;

      const byId = Object.fromEntries(items.map((d) => [String(d.id), d]));
      document.querySelectorAll("[data-edit-dev]").forEach((b) => {
        b.onclick = () => openDeviceModal(byId[b.dataset.editDev]);
      });
      document.querySelectorAll("[data-filter-dev]").forEach((b) => {
        b.onclick = () => {
          switchPage("analytics");
          setTimeout(() => {
            if ($("an-device")) $("an-device").value = b.dataset.filterDev;
            loadAnalyticsPage();
          }, 80);
        };
      });
      document.querySelectorAll("[data-del-dev]").forEach((b) => {
        b.onclick = async () => {
          if (!confirm("确认删除该机台台账？（已关联的历史测试记录将保留，仅清空机台外键）")) return;
          try {
            await api(`/api/v1/devices/${b.dataset.delDev}`, { method: "DELETE" });
            showToast("机台已删除");
            await loadDevicesRoster();
            loadDevicesPage();
          } catch (err) { showToast(err.message); }
        };
      });
    } catch (err) { showToast(err.message); }
  }

  // ---- 2.5 批次良率与规格模板 ----
  async function loadQualityPage() {
    try {
      const p = new URLSearchParams();
      if ($("qual-spec-select").value) p.set("spec_id", $("qual-spec-select").value);
      if ($("qual-date-preset").value) p.set("date_preset", $("qual-date-preset").value);
      if ($("qual-keyword").value.trim()) p.set("keyword", $("qual-keyword").value.trim());
      p.set("exclude_simulator", $("qual-exclude-sim").checked ? "true" : "false");
      const [yieldRes, specsRes] = await Promise.all([
        api(`/api/v1/analytics/batch-yield?${p.toString()}`),
        api(`/api/v1/specs?include_inactive=true`),
      ]);
      const specs = specsRes.items || [];
      const curSpecVal = $("qual-spec-select").value;
      $("qual-spec-select").innerHTML = `<option value="">自动按前缀匹配规格</option>` + specs
        .filter((s) => s.is_active)
        .map((s) => `<option value="${s.id}">${esc(s.spec_code)} (${s.u1ma_min_v}~${s.u1ma_max_v}V)</option>`)
        .join("");
      $("qual-spec-select").value = curSpecVal;

      const rows = yieldRes.items || [];
      $("qual-tbody").innerHTML = rows.length
        ? rows.map((r) => {
          const rateBadge = r.pass_rate == null
            ? `<span class="badge badge-gray">未设规格</span>`
            : `<span class="badge ${r.pass_rate >= 95 ? "badge-green" : (r.pass_rate >= 80 ? "badge-orange" : "badge-red")}">${r.pass_rate.toFixed(1)}%</span>`;
          return `
            <tr>
              <td><b>${esc(r.batch_id)}</b></td>
              <td>${esc(r.sample_product)}</td>
              <td><b>${esc(r.spec_code)}</b><div class="muted">${esc(r.spec_window)}</div></td>
              <td class="mono">${r.total} / ${r.valid_count}</td>
              <td class="mono">${r.pass_count != null ? `<span class="c-green">${r.pass_count}</span> / <span class="c-red">${r.fail_count}</span>` : "-"}</td>
              <td>${rateBadge}${r.cpk != null ? `<div class="muted mono" style="margin-top:2px;">Cpk ${r.cpk}</div>` : ""}</td>
              <td class="mono">${r.u1ma_avg != null ? `${r.u1ma_avg} ± ${r.u1ma_std ?? 0} V` : "-"}<div class="muted">${r.u1ma_min != null ? `${r.u1ma_min}~${r.u1ma_max}` : ""}</div></td>
              <td class="mono">${r.i75_avg != null ? `${r.i75_avg} / ${r.i75_max} µA` : "-"}</td>
              <td class="mono">${r.alpha_avg != null ? `<b>${r.alpha_avg}</b>` : "-"}</td>
              <td class="mono">${esc(r.latest_tested_at || "-")}</td>
            </tr>`;
        }).join("")
        : `<tr><td colspan="10" class="empty-box">当前筛选条件下暂无批次统计数据（如仅运行过模拟器，可取消勾选「隐藏模拟器」查看）</td></tr>`;

      $("spec-tbody").innerHTML = specs.length
        ? specs.map((s) => `
          <tr>
            <td class="mono"><b>${esc(s.spec_code)}</b></td>
            <td class="mono">${esc(s.product_prefix || "-")}</td>
            <td class="mono">${s.u1ma_min_v} ~ ${s.u1ma_max_v} V</td>
            <td class="mono">≤ ${s.i75_max_ua} µA</td>
            <td>${esc(s.description || "-")}</td>
            <td><span class="badge ${s.is_active ? "badge-green" : "badge-gray"}">${s.is_active ? "启用" : "停用"}</span></td>
            <td>
              <button class="btn btn-ghost btn-sm" data-toggle-spec="${s.id}" data-active="${s.is_active ? "1" : "0"}">${s.is_active ? "停用" : "启用"}</button>
            </td>
          </tr>`).join("")
        : `<tr><td colspan="7" class="empty-box">暂无规格模板</td></tr>`;

      document.querySelectorAll("[data-toggle-spec]").forEach((b) => {
        b.onclick = async () => {
          try {
            await api(`/api/v1/specs/${b.dataset.toggleSpec}`, {
              method: "PATCH",
              body: JSON.stringify({ is_active: b.dataset.active !== "1" }),
            });
            showToast("规格状态已更新");
            loadQualityPage();
          } catch (err) { showToast(err.message); }
        };
      });
    } catch (err) {
      showToast(err.message);
    }
  }

  // ---- 3. 分享流转中心 ----
  async function loadShares() {
    try {
      const res = await api(`/api/v1/shares?direction=${encodeURIComponent(state.shareDir)}&page_size=50`);
      $("shares-tbody").innerHTML = (res.items || []).length
        ? res.items.map((s) => `
          <tr>
            <td class="mono">${esc(s.created_at)}</td>
            <td>${esc(s.sender_name)}</td>
            <td><span class="badge ${s.target_type === "HUB" ? "badge-blue" : "badge-green"}">${esc(s.target_label)}</span></td>
            <td><b>${esc(s.product_id || "未填")}</b> / ${esc(s.batch_id || "-")}</td>
            <td class="mono">${s.u1ma_v != null ? s.u1ma_v.toFixed(1) + "V" : "-"} / ${s.i75_ua != null ? s.i75_ua.toFixed(1) + "µA" : "-"}</td>
            <td>${esc(s.share_note || "-")}</td>
            <td><span class="badge ${s.read_status === "UNREAD" ? "badge-orange" : "badge-gray"}">${esc(s.read_status)}</span></td>
            <td class="btn-group">
              <button class="btn btn-ghost btn-sm" data-view-rec="${esc(s.record_uid)}">看曲线</button>
              ${s.read_status === "UNREAD" ? `<button class="btn btn-secondary btn-sm" data-ack-share="${s.id}">标为已读</button>` : ""}
            </td>
          </tr>`).join("")
        : `<tr><td colspan="8" class="empty-box">暂无分享流转记录</td></tr>`;

      document.querySelectorAll("[data-view-rec]").forEach((b) => {
        b.onclick = () => { state.recSelectedUid = b.dataset.viewRec; switchPage("records"); loadRecordDetail(b.dataset.viewRec); };
      });
      document.querySelectorAll("[data-ack-share]").forEach((b) => {
        b.onclick = async () => {
          await api(`/api/v1/shares/${b.dataset.ackShare}/status`, { method: "PATCH", body: JSON.stringify({ read_status: "ACKNOWLEDGED" }) });
          showToast("已确认接收");
          loadShares();
        };
      });
    } catch (err) { showToast(err.message); }
  }

  // ---- 4. 反馈与建议 ----
  async function loadFeedback() {
    try {
      const p = new URLSearchParams();
      if ($("fb-cat-filter").value) p.set("category", $("fb-cat-filter").value);
      if ($("fb-status-filter").value) p.set("status", $("fb-status-filter").value);
      const res = await api(`/api/v1/feedback?${p.toString()}`);
      $("fb-tbody").innerHTML = (res.items || []).length
        ? res.items.map((f) => `
          <tr>
            <td><b class="mono">#${esc(f.feedback_uid)}</b><div class="muted">${esc(f.created_at)}</div></td>
            <td><span class="badge ${f.category === "data_feedback" ? "badge-blue" : "badge-orange"}">${f.category === "data_feedback" ? "数据工程反馈" : "软件建议"}</span></td>
            <td>${(f.tags || []).map((t) => `<span class="badge badge-gray">${esc(t)}</span>`).join(" ")}</td>
            <td><div>${esc(f.content)}</div><div class="muted">提交人：${esc(f.submitter_name)}${f.contact ? " · 联系：" + esc(f.contact) : ""}</div>${f.has_attachment ? `<button class="btn btn-ghost btn-sm" style="margin-top:4px;" data-fb-img="${f.id}">查看现场截图</button>` : ""}</td>
            <td>${f.record_uid ? `<button class="btn btn-ghost btn-sm" data-fb-rec="${esc(f.record_uid)}">#${esc(f.record_uid)}</button>` : "-"}</td>
            <td><span class="badge ${f.status === "RESOLVED" ? "badge-green" : "badge-orange"}">${esc(f.status)}</span></td>
            <td>${esc(f.reply_note || "-")}</td>
            <td><button class="btn btn-secondary btn-sm" data-handle-fb="${f.id}" data-cur-st="${esc(f.status)}" data-cur-reply="${esc(f.reply_note || "")}">处理</button></td>
          </tr>`).join("")
        : `<tr><td colspan="8" class="empty-box">暂无反馈数据</td></tr>`;

      const fbMap = Object.fromEntries((res.items || []).map((x) => [String(x.id), x]));
      document.querySelectorAll("[data-fb-img]").forEach((b) => {
        b.onclick = () => {
          const item = fbMap[b.dataset.fbImg];
          if (!item || !item.attachment_data) return;
          openModal(`反馈现场截图 · #${item.feedback_uid}`, `<img src="${item.attachment_data}" style="max-width:100%;border-radius:8px;border:1px solid var(--border);" alt="现场截图" />`);
        };
      });

      document.querySelectorAll("[data-fb-rec]").forEach((b) => {
        b.onclick = () => { state.recSelectedUid = b.dataset.fbRec; switchPage("records"); loadRecordDetail(b.dataset.fbRec); };
      });
      document.querySelectorAll("[data-handle-fb]").forEach((b) => {
        b.onclick = () => {
          openModal("处理反馈工单", `
            <label>处理状态<select id="m-fb-st">
              <option value="OPEN">待处理 (OPEN)</option>
              <option value="IN_REVIEW">处理中 (IN_REVIEW)</option>
              <option value="RESOLVED">已解决 (RESOLVED)</option>
              <option value="CLOSED">已关闭 (CLOSED)</option>
            </select></label>
            <label>处理回复<textarea id="m-fb-reply" placeholder="输入工程结论或修复说明…">${esc(b.dataset.curReply)}</textarea></label>
            <button class="btn btn-primary" id="m-fb-save">保存处理结果</button>
          `);
          $("m-fb-st").value = b.dataset.curSt;
          $("m-fb-save").onclick = async () => {
            try {
              await api(`/api/v1/feedback/${b.dataset.handleFb}`, {
                method: "PATCH",
                body: JSON.stringify({ status: $("m-fb-st").value, reply_note: $("m-fb-reply").value }),
              });
              closeModal(); showToast("反馈已更新"); loadFeedback();
            } catch (err) { showToast(err.message); }
          };
        };
      });
    } catch (err) { showToast(err.message); }
  }

  // ---- 5. 工程师管理 ----
  async function loadEngineersTable() {
    try {
      const res = await api(`/api/v1/engineers?include_inactive=true`);
      const isAdmin = state.user?.role === "ADMIN";
      $("eng-tbody").innerHTML = (res.items || []).map((e) => `
        <tr>
          <td class="mono">${esc(e.emp_code)}</td>
          <td class="mono">${esc(e.username)}</td>
          <td><b>${esc(e.display_name)}</b></td>
          <td><span class="badge ${e.role === "ADMIN" ? "badge-blue" : "badge-gray"}">${esc(e.role)}</span></td>
          <td>${esc(e.department)}</td>
          <td class="muted">${esc(e.email || "-")} ${e.phone ? "/ " + esc(e.phone) : ""}</td>
          <td><span class="badge ${e.is_active ? "badge-green" : "badge-red"}">${e.is_active ? "启用" : "停用"}</span></td>
          <td class="mono">${esc(e.last_login_at || "-")}</td>
          <td>${isAdmin ? `<button class="btn btn-ghost btn-sm" data-toggle-eng="${e.id}" data-active="${e.is_active ? "1" : "0"}">${e.is_active ? "停用" : "启用"}</button>` : "-"}</td>
        </tr>`).join("");

      document.querySelectorAll("[data-toggle-eng]").forEach((b) => {
        b.onclick = async () => {
          try {
            await api(`/api/v1/engineers/${b.dataset.toggleEng}`, {
              method: "PATCH",
              body: JSON.stringify({ is_active: b.dataset.active !== "1" }),
            });
            showToast("账号状态已更新"); loadEngineersTable(); loadEngineersRoster();
          } catch (err) { showToast(err.message); }
        };
      });
    } catch (err) { showToast(err.message); }
  }

  // ---- 6. 版本发布与审计 ----
  async function loadReleases() {
    try {
      const res = await api("/api/v1/releases");
      $("rel-tbody").innerHTML = (res.items || []).map((r) => `
        <tr>
          <td class="mono"><b>V${esc(r.version)}</b></td>
          <td class="mono">${esc(r.protocol_version)}</td>
          <td><span class="badge badge-blue">${esc(r.channel)}</span></td>
          <td>${r.force_update ? "是" : "否"}</td>
          <td class="mono">${esc(r.published_at)}</td>
          <td style="white-space:pre-line;">${esc(r.changelog)}</td>
        </tr>`).join("");
    } catch (err) { showToast(err.message); }
  }

  async function loadAuditLogs() {
    try {
      const res = await api("/api/v1/audit-logs?page_size=40");
      $("audit-tbody").innerHTML = (res.items || []).map((a) => `
        <tr>
          <td class="mono">${esc(a.created_at)}</td>
          <td>${esc(a.actor_name)}</td>
          <td><span class="badge badge-gray">${esc(a.action)}</span></td>
          <td class="mono">${esc(a.resource_type)}:${esc(a.resource_id)}</td>
          <td class="mono">${esc(a.client_ip || "-")}</td>
          <td class="mono muted">${esc(a.detail ? JSON.stringify(a.detail) : "-")}</td>
        </tr>`).join("");
    } catch (err) { showToast(err.message); }
  }

  // ---- 事件绑定 ----
  $("login-form").addEventListener("submit", doLogin);
  $("logout-btn").addEventListener("click", () => doLogout(false));
  $("change-pwd-btn")?.addEventListener("click", () => {
    openModal("修改当前账号密码", `
      <label>原密码<input id="m-cp-old" type="password" placeholder="请输入当前密码" /></label>
      <label>新密码（至少 6 位）<input id="m-cp-new" type="password" placeholder="请输入新密码" /></label>
      <label>确认新密码<input id="m-cp-new2" type="password" placeholder="请再次输入新密码" /></label>
      <button class="btn btn-primary" id="m-cp-save">确认修改</button>
    `);
    $("m-cp-save").onclick = async () => {
      const oldPwd = $("m-cp-old").value;
      const newPwd = $("m-cp-new").value;
      const newPwd2 = $("m-cp-new2").value;
      if (newPwd.length < 6) { showToast("新密码至少需要 6 位"); return; }
      if (newPwd !== newPwd2) { showToast("两次输入的新密码不一致"); return; }
      try {
        await api("/api/v1/auth/change-password", {
          method: "POST",
          body: JSON.stringify({ old_password: oldPwd, new_password: newPwd }),
        });
        closeModal();
        showToast("密码已修改成功");
      } catch (err) { showToast(err.message); }
    };
  });

  function exportCanvasAsPNG(canvasId, title) {
    const src = $(canvasId);
    if (!src || !src.width || !src.height) { showToast("图表尚未绘制"); return; }
    const dpr = window.devicePixelRatio || 1;
    const headerH = Math.round(40 * dpr);
    const pad = Math.round(14 * dpr);
    const out = document.createElement("canvas");
    out.width = src.width + pad * 2;
    out.height = src.height + headerH + pad * 2;
    const ctx = out.getContext("2d");
    const isDark = state.theme === "dark";
    ctx.fillStyle = isDark ? "#1a2230" : "#ffffff";
    ctx.fillRect(0, 0, out.width, out.height);
    ctx.fillStyle = isDark ? "#edf2f8" : "#111827";
    ctx.font = `bold ${Math.round(15 * dpr)}px 'Microsoft YaHei UI', sans-serif`;
    ctx.fillText(`VaristorPro · ${title}`, pad, Math.round(28 * dpr));
    ctx.fillStyle = isDark ? "#93a2b8" : "#5b6576";
    ctx.font = `${Math.round(11 * dpr)}px Consolas, monospace`;
    ctx.textAlign = "right";
    ctx.fillText(new Date().toLocaleString("zh-CN"), out.width - pad, Math.round(28 * dpr));
    ctx.textAlign = "left";
    ctx.drawImage(src, pad, headerH + pad);
    const a = document.createElement("a");
    a.href = out.toDataURL("image/png");
    a.download = `${title}_${new Date().toISOString().slice(0, 10)}.png`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    showToast(`已导出 ${title}.png`);
  }
  document.querySelectorAll("[data-save-chart]").forEach((btn) => {
    btn.addEventListener("click", () => exportCanvasAsPNG(btn.dataset.saveChart, btn.dataset.chartTitle || "质量分析图表"));
  });
  $("theme-toggle-btn").addEventListener("click", () => applyTheme(state.theme === "dark" ? "light" : "dark"));
  $("login-theme-btn").addEventListener("click", () => applyTheme(state.theme === "dark" ? "light" : "dark"));
  $("modal-close-btn").addEventListener("click", closeModal);
  $("modal-backdrop").addEventListener("click", (e) => { if (e.target.id === "modal-backdrop") closeModal(); });

  document.querySelectorAll(".nav-item").forEach((btn) => btn.addEventListener("click", () => switchPage(btn.dataset.page)));
  document.querySelectorAll("[data-goto]").forEach((btn) => btn.addEventListener("click", () => switchPage(btn.dataset.goto)));

  document.querySelectorAll("#record-scope-tabs .seg-btn").forEach((b) => {
    b.onclick = () => {
      state.recScope = b.dataset.scope; state.recPage = 1;
      document.querySelectorAll("#record-scope-tabs .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
      loadRecords();
    };
  });
  $("rec-search-btn").onclick = () => { state.recPage = 1; loadRecords(); };
  $("rec-keyword").addEventListener("keydown", (e) => { if (e.key === "Enter") { state.recPage = 1; loadRecords(); } });
  $("rec-export-csv-btn").onclick = async () => {
    try {
      await downloadFile(`/api/v1/records/export/csv?${currentRecordQueryParams().toString()}`, `U1mA测试记录_${state.recScope}.csv`);
      showToast("CSV 导出完成");
    } catch (err) { showToast(err.message); }
  };

  $("detail-save-note-btn").onclick = async () => {
    if (!state.recSelectedUid) return;
    try {
      await api(`/api/v1/records/${encodeURIComponent(state.recSelectedUid)}/note`, {
        method: "PATCH",
        body: JSON.stringify({ note: $("detail-note-input").value }),
      });
      showToast("数据备注已保存并写入历史");
      loadRecordDetail(state.recSelectedUid);
      loadRecords();
    } catch (err) { showToast(err.message); }
  };

  $("detail-share-btn").onclick = async () => {
    if (!state.recSelectedUid) return;
    try {
      await api("/api/v1/shares", {
        method: "POST",
        body: JSON.stringify({
          record_uid: state.recSelectedUid,
          share_to_engineer: true,
          recipient: $("detail-share-recipient").value,
          upload_to_hub: $("detail-share-hub").checked,
          share_note: $("detail-share-note")?.value?.trim() || "",
        }),
      });
      if ($("detail-share-note")) $("detail-share-note").value = "";
      showToast("分享已发送（工艺备注未受影响）");
      loadRecordDetail(state.recSelectedUid);
      loadRecords();
    } catch (err) { showToast(err.message); }
  };

  $("rec-hide-sim")?.addEventListener("change", () => { state.recPage = 1; loadRecords(); });
  $("rec-device-filter")?.addEventListener("change", () => { state.recPage = 1; loadRecords(); });

  // 质量分析图表筛选与标签切换
  $("top-ntp-clock")?.addEventListener("click", () => syncServerClock(true));
  $("an-refresh-btn")?.addEventListener("click", loadAnalyticsPage);
  $("an-print-report-btn")?.addEventListener("click", () => {
    const htmlStr = buildBatchQualityReportHtml();
    if (!htmlStr) return;
    const win = window.open("", "_blank");
    if (!win) { showToast("浏览器拦截了弹窗，请允许弹窗或点击「下载报告 HTML」"); return; }
    win.document.open();
    win.document.write(htmlStr);
    win.document.close();
  });
  $("an-download-report-btn")?.addEventListener("click", () => {
    const htmlStr = buildBatchQualityReportHtml();
    if (!htmlStr) return;
    const batch = $("an-batch")?.value || "汇总";
    const blob = new Blob([htmlStr], { type: "text/html;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `U1mA批次质检报告_${batch}_${authoritativeNow().toISOString().slice(0, 10)}.html`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(a.href);
    showToast("A4 质检报告 HTML 已下载（浏览器打开按 Ctrl+P 可另存 PDF）");
  });
  ["an-date-preset", "an-batch", "an-engineer", "an-device", "an-spec", "an-exclude-sim"].forEach((id) => {
    $(id)?.addEventListener("change", loadAnalyticsPage);
  });
  $("an-keyword")?.addEventListener("keydown", (e) => { if (e.key === "Enter") loadAnalyticsPage(); });
  document.querySelectorAll("#an-spc-tabs .seg-btn").forEach((b) => {
    b.onclick = () => {
      state.anSpcMetric = b.dataset.metric;
      document.querySelectorAll("#an-spc-tabs .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
      renderAnalyticsCharts();
    };
  });
  document.querySelectorAll("#an-dist-tabs .seg-btn").forEach((b) => {
    b.onclick = () => {
      state.anDistMode = b.dataset.mode;
      document.querySelectorAll("#an-dist-tabs .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
      renderAnalyticsCharts();
    };
  });
  document.querySelectorAll("#dash-trend-range-tabs .seg-btn").forEach((b) => {
    b.onclick = () => {
      state.dashTrendDays = Number(b.dataset.days) || 14;
      document.querySelectorAll("#dash-trend-range-tabs .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
      drawTrendChart();
    };
  });
  document.querySelectorAll("#dash-trend-style-tabs .seg-btn").forEach((b) => {
    b.onclick = () => {
      state.dashTrendStyle = b.dataset.style || "combo";
      document.querySelectorAll("#dash-trend-style-tabs .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
      drawTrendChart();
    };
  });
  document.querySelectorAll("#an-scatter-mode-tabs .seg-btn").forEach((b) => {
    b.onclick = () => {
      state.anScatterMode = b.dataset.mode || "u1ma_i75";
      document.querySelectorAll("#an-scatter-mode-tabs .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
      renderAnalyticsCharts();
    };
  });
  document.querySelectorAll("#an-right-tabs .seg-btn").forEach((b) => {
    b.onclick = () => {
      state.anRightMode = b.dataset.mode;
      document.querySelectorAll("#an-right-tabs .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
      renderAnalyticsCharts();
    };
  });
  let _resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(_resizeTimer);
    _resizeTimer = setTimeout(() => {
      if (state.page === "dashboard" && state.dashTrend90d.length) drawTrendChart();
      if (state.page === "analytics" && state.analyticsData) renderAnalyticsCharts();
      if (state.page === "records" && state.recDetail) drawVICurve(state.recDetail);
    }, 80);
  });

  // 设备台账事件
  $("dev-refresh-btn")?.addEventListener("click", loadDevicesPage);
  $("dev-show-retired")?.addEventListener("change", loadDevicesPage);
  $("dev-add-btn")?.addEventListener("click", () => openDeviceModal(null));

  $("qual-refresh-btn")?.addEventListener("click", loadQualityPage);
  $("qual-exclude-sim")?.addEventListener("change", loadQualityPage);
  $("qual-spec-select")?.addEventListener("change", loadQualityPage);
  $("qual-date-preset")?.addEventListener("change", loadQualityPage);
  $("spec-add-btn")?.addEventListener("click", () => {
    openModal("新增产品工艺规格模板", `
      <label>规格编号<input id="m-sp-code" type="text" placeholder="如 ZN-680V" /></label>
      <label>匹配产品前缀（自动匹配）<input id="m-sp-prefix" type="text" placeholder="如 ZN-680" /></label>
      <label>U1mA 下限 (V)<input id="m-sp-min" type="text" placeholder="如 650" /></label>
      <label>U1mA 上限 (V)<input id="m-sp-max" type="text" placeholder="如 710" /></label>
      <label>I75 漏电流上限 (µA)<input id="m-sp-i75" type="text" placeholder="如 30" /></label>
      <label>规格说明<input id="m-sp-desc" type="text" placeholder="可选工艺备注" /></label>
      <button class="btn btn-primary" id="m-sp-save">保存规格</button>
    `);
    $("m-sp-save").onclick = async () => {
      try {
        await api("/api/v1/specs", {
          method: "POST",
          body: JSON.stringify({
            spec_code: $("m-sp-code").value.trim(),
            product_prefix: $("m-sp-prefix").value.trim(),
            u1ma_min_v: Number($("m-sp-min").value),
            u1ma_max_v: Number($("m-sp-max").value),
            i75_max_ua: Number($("m-sp-i75").value),
            description: $("m-sp-desc").value.trim(),
          }),
        });
        closeModal(); showToast("工艺规格已添加"); loadQualityPage();
      } catch (err) { showToast(err.message); }
    };
  });

  $("detail-excel-btn").onclick = async () => {
    if (!state.recSelectedUid) return;
    try {
      await downloadFile(`/api/v1/records/${encodeURIComponent(state.recSelectedUid)}/export/excel`, `U1mA测试数据_${state.recSelectedUid}.xlsx`);
      showToast("Excel 导出完成");
    } catch (err) { showToast(err.message); }
  };

  $("detail-delete-btn").onclick = async () => {
    if (!state.recSelectedUid || !confirm("确认删除该测试记录（软删除）？")) return;
    try {
      await api(`/api/v1/records/${encodeURIComponent(state.recSelectedUid)}`, { method: "DELETE" });
      showToast("已删除");
      state.recSelectedUid = null;
      state.recDetail = null;
      $("detail-body").classList.add("hidden");
      $("detail-empty").classList.remove("hidden");
      loadRecords();
    } catch (err) { showToast(err.message); }
  };

  document.querySelectorAll("#share-dir-tabs .seg-btn").forEach((b) => {
    b.onclick = () => {
      state.shareDir = b.dataset.dir;
      document.querySelectorAll("#share-dir-tabs .seg-btn").forEach((x) => x.classList.toggle("active", x === b));
      loadShares();
    };
  });
  $("shares-refresh-btn").onclick = loadShares;
  $("fb-search-btn").onclick = loadFeedback;
  $("audit-refresh-btn").onclick = loadAuditLogs;

  $("fb-new-btn").onclick = () => {
    openModal("新建反馈 / 建议", `
      <label>分类<select id="m-newfb-cat">
        <option value="data_feedback">数据工程反馈</option>
        <option value="software_feedback">软件意见与建议</option>
      </select></label>
      <label>关联记录单号（可选）<input id="m-newfb-rec" type="text" placeholder="如记录单号 12 位 UID" /></label>
      <label>标签（逗号分隔）<input id="m-newfb-tags" type="text" placeholder="如 需复测,曲线存疑" /></label>
      <label>正文<textarea id="m-newfb-content" placeholder="请详细说明问题或建议…"></textarea></label>
      <label>联系方式（可选）<input id="m-newfb-contact" type="text" /></label>
      <button class="btn btn-primary" id="m-newfb-submit">提交反馈</button>
    `);
    $("m-newfb-submit").onclick = async () => {
      try {
        const tags = $("m-newfb-tags").value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
        await api("/api/v1/feedback", {
          method: "POST",
          body: JSON.stringify({
            category: $("m-newfb-cat").value,
            record_uid: $("m-newfb-rec").value.trim() || null,
            tags,
            content: $("m-newfb-content").value.trim(),
            contact: $("m-newfb-contact").value.trim(),
          }),
        });
        closeModal(); showToast("反馈提交成功"); loadFeedback();
      } catch (err) { showToast(err.message); }
    };
  };

  $("eng-add-btn").onclick = () => {
    openModal("新增工程师账号", `
      <label>工号<input id="m-eng-code" type="text" placeholder="如 ENG005" /></label>
      <label>登录账号<input id="m-eng-user" type="text" placeholder="如 liugong" /></label>
      <label>显示姓名<input id="m-eng-name" type="text" placeholder="如 刘工" /></label>
      <label>初始密码<input id="m-eng-pwd" type="password" placeholder="至少 6 位" /></label>
      <label>角色<select id="m-eng-role"><option value="ENGINEER">ENGINEER</option><option value="ADMIN">ADMIN</option><option value="VIEWER">VIEWER</option></select></label>
      <label>部门<input id="m-eng-dept" type="text" value="高压测试组" /></label>
      <button class="btn btn-primary" id="m-eng-save">创建账号</button>
    `);
    $("m-eng-save").onclick = async () => {
      try {
        await api("/api/v1/engineers", {
          method: "POST",
          body: JSON.stringify({
            emp_code: $("m-eng-code").value.trim(),
            username: $("m-eng-user").value.trim(),
            display_name: $("m-eng-name").value.trim(),
            password: $("m-eng-pwd").value,
            role: $("m-eng-role").value,
            department: $("m-eng-dept").value.trim(),
          }),
        });
        closeModal(); showToast("工程师已创建"); loadEngineersTable(); loadEngineersRoster();
      } catch (err) { showToast(err.message); }
    };
  };

  $("rel-add-btn").onclick = () => {
    openModal("发布新版本", `
      <label>版本号<input id="m-rel-ver" type="text" placeholder="如 3.2.0" /></label>
      <label>协议版本<input id="m-rel-proto" type="text" value="0.3" /></label>
      <label>下载地址<input id="m-rel-url" type="text" placeholder="可选，如 http://your-server:18080/downloads/..." /></label>
      <label>更新日志<textarea id="m-rel-log" placeholder="列出本次更新要点…"></textarea></label>
      <button class="btn btn-primary" id="m-rel-save">发布版本</button>
    `);
    $("m-rel-save").onclick = async () => {
      try {
        await api("/api/v1/releases", {
          method: "POST",
          body: JSON.stringify({
            version: $("m-rel-ver").value.trim(),
            protocol_version: $("m-rel-proto").value.trim(),
            download_url: $("m-rel-url").value.trim(),
            changelog: $("m-rel-log").value.trim(),
          }),
        });
        closeModal(); showToast("新版本已发布"); loadReleases();
      } catch (err) { showToast(err.message); }
    };
  };

  // 启动初始化（支持桌面端「我的数据」一次性 SSO 票据免登，换取独立网页会话）
  async function boot() {
    applyTheme(state.theme);
    refreshHealth();
    syncServerClock(false);
    setInterval(renderTopClock, 1000);
    setInterval(() => syncServerClock(false), 600000);

    const qs = new URLSearchParams(window.location.search);
    const ticket = (qs.get("ticket") || "").trim();
    const initPage = (qs.get("page") || "").trim() || (ticket ? "records" : "dashboard");
    const initScope = (qs.get("scope") || "").trim() || (ticket ? "mine" : "");

    if (ticket) {
      // 立刻擦除地址栏中的一次性 ticket，防止刷新或截屏泄漏
      window.history.replaceState({}, document.title, window.location.pathname);
      try {
        const res = await api("/api/v1/auth/sso-exchange", {
          method: "POST",
          body: JSON.stringify({ ticket }),
        });
        state.token = res.token;
        state.user = res.user;
        localStorage.setItem("hv_token", res.token);
        showToast(`已通过 VaristorPro 桌面端安全免登：${res.user.display_name}`);
        await enterApp(initPage, initScope);
        return;
      } catch (err) {
        showToast(err.message || "免登票据已失效，请登录");
      }
    }
    if (state.token) {
      await enterApp(initPage, initScope);
    }
  }
  boot();
})();
