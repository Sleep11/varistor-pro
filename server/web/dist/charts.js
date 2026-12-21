/* VaristorPro 精工交互式 Canvas 图表引擎（零外部依赖，HiDPI + 渐变圆角 + 全图悬停联动 + 自适应浅/深主题） */
window.HVCharts = (() => {
  const esc = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (m) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[m]));

  function palette(isDark) {
    return {
      grid: isDark ? "rgba(148, 163, 184, 0.16)" : "rgba(15, 23, 42, 0.09)",
      gridStrong: isDark ? "rgba(148, 163, 184, 0.30)" : "rgba(15, 23, 42, 0.18)",
      text: isDark ? "#a3b3ca" : "#4b5a72",
      textStrong: isDark ? "#f1f5fb" : "#0f172a",
      surface: isDark ? "#121a28" : "#ffffff",
      blue: isDark ? "#4cc2ff" : "#0b63ce",
      blueLight: isDark ? "#72d2ff" : "#3b82f6",
      blueSoft: isDark ? "rgba(76, 194, 255, 0.22)" : "rgba(11, 99, 206, 0.16)",
      indigo: isDark ? "#818cf8" : "#4f46e5",
      green: isDark ? "#4ade80" : "#107c41",
      greenDeep: isDark ? "#16a34a" : "#0b6433",
      greenBox: isDark ? "rgba(74, 222, 128, 0.11)" : "rgba(16, 124, 65, 0.08)",
      red: isDark ? "#f87171" : "#c42b1c",
      redDeep: isDark ? "#dc2626" : "#a42216",
      redSoft: isDark ? "rgba(248, 113, 113, 0.24)" : "rgba(196, 43, 28, 0.18)",
      orange: isDark ? "#fbbf24" : "#d97706",
      orangeDeep: isDark ? "#d97706" : "#b45309",
      teal: isDark ? "#2dd4bf" : "#0d9488",
      purple: isDark ? "#a78bfa" : "#7c3aed",
      band: isDark ? "rgba(251, 191, 36, 0.08)" : "rgba(217, 119, 6, 0.07)",
      hoverBg: isDark ? "rgba(76, 194, 255, 0.10)" : "rgba(11, 99, 206, 0.06)",
    };
  }

  function setupCanvas(canvas, height) {
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const W = Math.max(360, Math.floor(rect.width || 640));
    const H = height;
    canvas.width = W * dpr;
    canvas.height = H * dpr;
    canvas.style.height = `${H}px`;
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, W, H);
    return { ctx, W, H };
  }

  function drawEmpty(ctx, W, H, msg, pal) {
    ctx.fillStyle = pal.text;
    ctx.font = "13px 'Microsoft YaHei UI', sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(msg, W / 2, H / 2);
    ctx.textAlign = "left";
  }

  function roundTopRect(ctx, x, y, w, h, r) {
    if (h <= 0 || w <= 0) return;
    const rad = Math.min(r, w / 2, h);
    ctx.beginPath();
    ctx.moveTo(x, y + h);
    ctx.lineTo(x, y + rad);
    ctx.quadraticCurveTo(x, y, x + rad, y);
    ctx.lineTo(x + w - rad, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
    ctx.lineTo(x + w, y + h);
    ctx.closePath();
  }

  function roundRightRect(ctx, x, y, w, h, r) {
    if (h <= 0 || w <= 0) return;
    const rad = Math.min(r, h / 2, w);
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + w - rad, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
    ctx.lineTo(x + w, y + h - rad);
    ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
    ctx.lineTo(x, y + h);
    ctx.closePath();
  }

  function makeVGrad(ctx, yTop, yBot, topCol, botCol) {
    const g = ctx.createLinearGradient(0, yTop, 0, yBot);
    g.addColorStop(0, topCol);
    g.addColorStop(1, botCol);
    return g;
  }

  function drawSmoothLine(ctx, pts, moveFirst = true) {
    if (!pts.length) return;
    if (moveFirst) ctx.moveTo(pts[0].x, pts[0].y);
    if (pts.length === 1) return;
    for (let i = 0; i < pts.length - 1; i++) {
      const p0 = pts[i];
      const p1 = pts[i + 1];
      const cx = (p0.x + p1.x) / 2;
      ctx.bezierCurveTo(cx, p0.y, cx, p1.y, p1.x, p1.y);
    }
  }

  function positionTip(tipEl, canvas, px, py) {
    const stageW = canvas.clientWidth || 600;
    const stageH = canvas.clientHeight || 280;
    const tipW = tipEl.offsetWidth || 225;
    const tipH = tipEl.offsetHeight || 115;
    const left = px + 14 + tipW > stageW ? Math.max(8, px - tipW - 14) : px + 14;
    const top = Math.max(8, Math.min(stageH - tipH - 8, py - tipH / 2));
    tipEl.style.left = `${left}px`;
    tipEl.style.top = `${top}px`;
  }

  /* --------------------------------------------------------------------------
   * 首页趋势图（3 样式：柱线组合 / 面积趋势 / 有效率占比，支持 14/30/90 天 + 悬停联动）
   * -------------------------------------------------------------------------- */
  function renderDashboardTrend(canvas, tipEl, items, { isDark, style = "combo", days = 14 }) {
    const pal = palette(isDark);
    const { ctx, W, H } = setupCanvas(canvas, 265);
    const list = Array.isArray(items) ? items : [];
    if (!list.length) {
      drawEmpty(ctx, W, H, "暂无测试趋势数据", pal);
      canvas._slots = [];
      return;
    }

    const isRate = style === "rate";
    const pad = { l: 44, r: 44, t: 22, b: 34 };
    const pw = W - pad.l - pad.r;
    const ph = H - pad.t - pad.b;

    const rawMax = Math.max(4, ...list.map((x) => Number(x.total || 0)));
    const yStep = rawMax <= 5 ? 1 : (rawMax <= 12 ? 2 : (rawMax <= 25 ? 5 : Math.ceil(rawMax / 5)));
    const maxVal = isRate ? 100 : Math.max(4, Math.ceil(rawMax / yStep) * yStep);
    const gridSteps = isRate ? 4 : Math.min(5, Math.max(4, Math.round(maxVal / yStep)));

    const mapY = (v) => pad.t + ph - (Math.min(maxVal, Math.max(0, v)) / maxVal) * ph;
    const mapRateY = (pct) => pad.t + ph - (Math.min(100, Math.max(0, pct)) / 100) * ph;
    const bw = pw / list.length;
    const hoverIdx = canvas._hoverIdx ?? -1;

    // 悬停整列高亮背景
    if (hoverIdx >= 0 && hoverIdx < list.length) {
      ctx.fillStyle = pal.hoverBg;
      ctx.fillRect(pad.l + hoverIdx * bw, pad.t, bw, ph);
    }

    // 水平虚线网格 + 左/右轴刻度
    ctx.font = "11px 'Cascadia Mono', Consolas, monospace";
    for (let i = 0; i <= gridSteps; i++) {
      const ratio = i / gridSteps;
      const y = pad.t + ph - ph * ratio;
      ctx.save();
      ctx.strokeStyle = i === 0 ? pal.gridStrong : pal.grid;
      if (i > 0) ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(W - pad.r, y);
      ctx.stroke();
      ctx.restore();

      ctx.fillStyle = pal.text;
      ctx.textAlign = "right";
      const leftTxt = isRate ? `${Math.round(ratio * 100)}%` : `${Math.round(maxVal * ratio)}`;
      ctx.fillText(leftTxt, pad.l - 7, y + 4);

      if (style === "combo") {
        ctx.textAlign = "left";
        ctx.fillStyle = pal.indigo;
        ctx.fillText(`${Math.round(ratio * 100)}%`, W - pad.r + 6, y + 4);
      }
    }
    ctx.textAlign = "left";

    // 单位小标
    ctx.fillStyle = pal.text;
    ctx.font = "10.5px 'Microsoft YaHei UI', sans-serif";
    ctx.fillText(isRate ? "占比(%)" : "片数", 6, 14);
    if (style === "combo") {
      ctx.fillStyle = pal.indigo;
      ctx.textAlign = "right";
      ctx.fillText("有效率", W - 6, 14);
      ctx.textAlign = "left";
    }

    const slots = [];

    if (style === "area") {
      // 样式 2：双平滑面积趋势图（总测试量 vs 有效完成量）
      const totPts = list.map((it, idx) => ({
        x: pad.l + idx * bw + bw / 2,
        y: mapY(Number(it.total || 0)),
      }));
      const valPts = list.map((it, idx) => ({
        x: pad.l + idx * bw + bw / 2,
        y: mapY(Number(it.valid || 0)),
      }));

      // 总量面积（moveFirst=false 保持闭合子路径不产生斜线截断）
      ctx.beginPath();
      ctx.moveTo(totPts[0].x, pad.t + ph);
      ctx.lineTo(totPts[0].x, totPts[0].y);
      drawSmoothLine(ctx, totPts, false);
      ctx.lineTo(totPts[totPts.length - 1].x, pad.t + ph);
      ctx.closePath();
      ctx.fillStyle = makeVGrad(ctx, pad.t, pad.t + ph, isDark ? "rgba(59,158,255,0.24)" : "rgba(11,99,206,0.16)", "rgba(11,99,206,0.01)");
      ctx.fill();

      // 有效量面积
      ctx.beginPath();
      ctx.moveTo(valPts[0].x, pad.t + ph);
      ctx.lineTo(valPts[0].x, valPts[0].y);
      drawSmoothLine(ctx, valPts, false);
      ctx.lineTo(valPts[valPts.length - 1].x, pad.t + ph);
      ctx.closePath();
      ctx.fillStyle = makeVGrad(ctx, pad.t, pad.t + ph, isDark ? "rgba(52,211,153,0.32)" : "rgba(16,185,129,0.22)", "rgba(16,185,129,0.01)");
      ctx.fill();

      // 总量折线
      ctx.save();
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      ctx.beginPath();
      drawSmoothLine(ctx, totPts, true);
      ctx.strokeStyle = pal.blue;
      ctx.lineWidth = list.length > 45 ? 1.6 : 2;
      ctx.setLineDash([4, 3]);
      ctx.stroke();
      ctx.setLineDash([]);

      // 有效量主折线
      ctx.beginPath();
      drawSmoothLine(ctx, valPts, true);
      ctx.strokeStyle = pal.green;
      ctx.lineWidth = list.length > 45 ? 2.0 : 2.4;
      ctx.stroke();
      ctx.restore();

      // 节点圆点（90 天时高亮异常差值点与当前悬停点）
      const showDots = list.length <= 32;
      list.forEach((it, idx) => {
        const isH = idx === hoverIdx;
        const hasDiff = Number(it.total || 0) > Number(it.valid || 0);
        if (showDots || isH) {
          ctx.beginPath();
          ctx.arc(valPts[idx].x, valPts[idx].y, isH ? 5.5 : 3.2, 0, Math.PI * 2);
          ctx.fillStyle = pal.green;
          ctx.fill();
          ctx.strokeStyle = pal.surface;
          ctx.lineWidth = 1.6;
          ctx.stroke();
        }
        if (hasDiff || isH) {
          ctx.beginPath();
          ctx.arc(totPts[idx].x, totPts[idx].y, isH ? 5.2 : (list.length > 45 ? 2.6 : 3.1), 0, Math.PI * 2);
          ctx.fillStyle = hasDiff ? pal.red : pal.blue;
          ctx.fill();
          ctx.strokeStyle = pal.surface;
          ctx.lineWidth = 1.4;
          ctx.stroke();
        }
        slots.push({ x: totPts[idx].x, y: valPts[idx].y, idx, item: it });
      });
    } else if (style === "rate") {
      // 样式 3：每日 100% 有效率堆叠占比柱 + 95% 目标基准线
      const barW = Math.min(34, Math.max(3, bw * (list.length > 40 ? 0.72 : 0.56)));
      list.forEach((it, idx) => {
        const cx = pad.l + idx * bw + bw / 2;
        const x = cx - barW / 2;
        const tot = Number(it.total || 0);
        const val = Number(it.valid || 0);
        const isH = idx === hoverIdx;
        if (tot > 0) {
          const valPct = (val / tot) * 100;
          const invPct = 100 - valPct;
          const hVal = (valPct / 100) * ph;
          const hInv = (invPct / 100) * ph;
          if (hInv > 0.5) {
            roundTopRect(ctx, x, pad.t, barW, hInv, Math.min(5, barW / 2));
            ctx.fillStyle = makeVGrad(ctx, pad.t, pad.t + hInv, "#f87171", "#ef4444");
            ctx.globalAlpha = isH ? 1 : 0.88;
            ctx.fill();
          }
          if (hVal > 0.5) {
            const yVal = pad.t + ph - hVal;
            if (hInv <= 0.5) roundTopRect(ctx, x, yVal, barW, hVal, Math.min(5, barW / 2));
            else { ctx.beginPath(); ctx.rect(x, yVal, barW, hVal); }
            ctx.fillStyle = makeVGrad(ctx, yVal, pad.t + ph, "#34d399", "#059669");
            ctx.globalAlpha = isH ? 1 : 0.92;
            ctx.fill();
          }
          ctx.globalAlpha = 1;
          if (list.length <= 16 && valPct < 100) {
            ctx.fillStyle = pal.textStrong;
            ctx.font = "10px 'Cascadia Mono', Consolas, monospace";
            ctx.textAlign = "center";
            ctx.fillText(`${Math.round(valPct)}%`, cx, pad.t - 5);
            ctx.textAlign = "left";
          }
        } else {
          ctx.fillStyle = pal.grid;
          ctx.fillRect(x, pad.t + ph - 2, barW, 2);
        }
        slots.push({ x: cx, y: tot > 0 ? mapRateY((val / tot) * 100) : pad.t + ph, idx, item: it });
      });

      // 95% 目标线
      const y95 = mapRateY(95);
      ctx.save();
      ctx.strokeStyle = pal.orange;
      ctx.setLineDash([5, 4]);
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.moveTo(pad.l, y95);
      ctx.lineTo(W - pad.r, y95);
      ctx.stroke();
      ctx.fillStyle = pal.orange;
      ctx.font = "10.5px 'Microsoft YaHei UI', sans-serif";
      ctx.fillText("目标 95%", pad.l + 6, y95 - 5);
      ctx.restore();
    } else {
      // 样式 1（默认）：柔和圆角堆叠柱（翡翠绿=有效，珊瑚红=异常/停止）+ 右轴平滑有效率折线
      const barW = Math.min(32, Math.max(3, bw * (list.length > 45 ? 0.72 : 0.56)));
      const ratePts = [];
      list.forEach((it, idx) => {
        const cx = pad.l + idx * bw + bw / 2;
        const x = cx - barW / 2;
        const tot = Number(it.total || 0);
        const val = Number(it.valid || 0);
        const inv = Math.max(0, tot - val);
        const isH = idx === hoverIdx;

        const hVal = (val / maxVal) * ph;
        const hInv = (inv / maxVal) * ph;
        const yVal = pad.t + ph - hVal;
        const yTot = pad.t + ph - hVal - hInv;

        if (hVal > 0.5) {
          if (hInv <= 0.5) {
            roundTopRect(ctx, x, yVal, barW, hVal, Math.min(6, barW / 2));
          } else {
            ctx.beginPath();
            ctx.rect(x, yVal, barW, hVal);
          }
          ctx.fillStyle = makeVGrad(
            ctx,
            yVal,
            pad.t + ph,
            isDark ? "#34d399" : "#10b981",
            isDark ? "#059669" : "#047857"
          );
          ctx.globalAlpha = isH ? 1.0 : 0.90;
          ctx.fill();
        }
        if (hInv > 0.5) {
          roundTopRect(ctx, x, yTot, barW, hInv, Math.min(6, barW / 2));
          ctx.fillStyle = makeVGrad(ctx, yTot, yVal, "#fb923c", "#ef4444");
          ctx.globalAlpha = isH ? 1.0 : 0.92;
          ctx.fill();
        }
        ctx.globalAlpha = 1.0;

        // 顶部数字标注（<=30 天清晰展示）
        if (tot > 0 && (list.length <= 22 || isH)) {
          ctx.fillStyle = isH ? pal.textStrong : pal.text;
          ctx.font = `${isH ? "bold " : ""}10.5px 'Cascadia Mono', Consolas, monospace`;
          ctx.textAlign = "center";
          ctx.fillText(String(tot), cx, yTot - 5);
          ctx.textAlign = "left";
        }

        if (tot > 0) {
          const pct = (val / tot) * 100;
          ratePts.push({ x: cx, y: mapRateY(pct), idx, pct });
        }
        slots.push({ x: cx, y: yTot, idx, item: it });
      });

      // 右轴有效率平滑折线
      if (ratePts.length >= 2) {
        ctx.save();
        ctx.beginPath();
        drawSmoothLine(ctx, ratePts);
        ctx.strokeStyle = pal.indigo;
        ctx.lineWidth = 2;
        ctx.stroke();
        const showDots = list.length <= 32;
        ratePts.forEach((rp) => {
          const isH = rp.idx === hoverIdx;
          if (showDots || isH) {
            ctx.beginPath();
            ctx.arc(rp.x, rp.y, isH ? 5.2 : 3.0, 0, Math.PI * 2);
            ctx.fillStyle = pal.surface;
            ctx.fill();
            ctx.strokeStyle = pal.indigo;
            ctx.lineWidth = isH ? 2.4 : 1.8;
            ctx.stroke();
          }
        });
        ctx.restore();
      }
    }

    // 悬停垂直参考虚线
    if (hoverIdx >= 0 && hoverIdx < slots.length) {
      ctx.save();
      ctx.strokeStyle = pal.blue;
      ctx.setLineDash([3, 3]);
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(slots[hoverIdx].x, pad.t);
      ctx.lineTo(slots[hoverIdx].x, pad.t + ph);
      ctx.stroke();
      ctx.restore();
    }

    // X 轴日期刻度（自适应间隔防重叠）
    const maxLabels = Math.max(5, Math.floor(pw / 58));
    const step = Math.max(1, Math.ceil(list.length / maxLabels));
    ctx.fillStyle = pal.text;
    ctx.font = "10.5px 'Cascadia Mono', Consolas, monospace";
    ctx.textAlign = "center";
    list.forEach((it, idx) => {
      if (idx % step === 0 || idx === list.length - 1) {
        const cx = pad.l + idx * bw + bw / 2;
        if (idx === list.length - 1 && idx % step !== 0 && (idx % step) < step * 0.45) return;
        ctx.fillText(String(it.date || "").slice(5), cx, H - 11);
      }
    });
    ctx.textAlign = "left";

    canvas._slots = slots;
    canvas._pad = pad;
    canvas._bw = bw;
    canvas._rerender = () => renderDashboardTrend(canvas, tipEl, list, { isDark, style, days });

    if (!canvas._boundDashTrend) {
      canvas._boundDashTrend = true;
      canvas.style.cursor = "crosshair";
      canvas.addEventListener("mousemove", (e) => {
        const sl = canvas._slots || [];
        if (!sl.length) return;
        const r = canvas.getBoundingClientRect();
        const mx = e.clientX - r.left;
        const p = canvas._pad;
        if (mx < p.l || mx > r.width - p.r) {
          if (canvas._hoverIdx !== -1) {
            canvas._hoverIdx = -1;
            tipEl.classList.add("hidden");
            canvas._rerender?.();
          }
          return;
        }
        const idx = Math.max(0, Math.min(sl.length - 1, Math.floor((mx - p.l) / canvas._bw)));
        if (idx !== canvas._hoverIdx) {
          canvas._hoverIdx = idx;
          canvas._rerender?.();
        }
        const slot = sl[idx];
        const it = slot.item;
        const tot = Number(it.total || 0);
        const val = Number(it.valid || 0);
        const inv = Math.max(0, tot - val);
        const rateTxt = tot > 0 ? `${((val / tot) * 100).toFixed(1)}%` : "无测试";
        tipEl.innerHTML = `
          <div><b>${esc(it.date)}</b></div>
          <div>总测试量: <span class="mono">${tot} 片</span> ｜ 有效率: <span class="mono ${tot > 0 && inv === 0 ? "tip-ok" : (inv > 0 ? "tip-bad" : "")}">${rateTxt}</span></div>
          <div>有效完成: <span class="mono tip-ok">${val} 片</span> ｜ 异常/停止: <span class="mono ${inv > 0 ? "tip-bad" : ""}">${inv} 片</span></div>
          ${it.u1ma_avg != null ? `<div class="muted">均值 U1mA ${it.u1ma_avg} V ｜ I75 ${it.i75_avg ?? "-"} µA</div>` : `<div class="muted">点击右上角可切换 14/30/90 天或图表样式</div>`}
        `;
        tipEl.classList.remove("hidden");
        positionTip(tipEl, canvas, slot.x, Math.max(42, slot.y));
      });
      canvas.addEventListener("mouseleave", () => {
        canvas._hoverIdx = -1;
        tipEl.classList.add("hidden");
        canvas._rerender?.();
      });
    }
  }

  /* --------------------------------------------------------------------------
   * 质量分析 图 1：多样式工艺分析图（U1mA–I75 散点 / U1mA–α 散点 / 密度热力图）
   * -------------------------------------------------------------------------- */
  function renderScatter(canvas, tipEl, data, { isDark, mode = "u1ma_i75", onSelectRecord }) {
    const pal = palette(isDark);
    const { ctx, W, H } = setupCanvas(canvas, 320);
    const isAlpha = mode === "u1ma_alpha";
    const isDensity = mode === "density";
    const pts = (data?.scatter_points || []).filter((p) => p.u1ma_v != null && (!isAlpha || p.alpha_val != null));
    const spec = data?.active_spec || null;

    if (!pts.length) {
      drawEmpty(ctx, W, H, "当前筛选条件下暂无有效测试点（请放宽日期或取消勾选“隐藏模拟器”）", pal);
      canvas._hitPoints = [];
      return;
    }

    const pad = { l: 58, r: 28, t: 24, b: 40 };
    const pw = W - pad.l - pad.r;
    const ph = H - pad.t - pad.b;

    const xs = pts.map((p) => Number(p.u1ma_v));
    const ys = pts.map((p) => Number(isAlpha ? p.alpha_val : (p.i75_ua ?? 0)));
    let xMin = Math.min(...xs);
    let xMax = Math.max(...xs);
    let yMin = isAlpha ? Math.max(0, Math.min(...ys) - 4) : 0;
    let yMax = Math.max(isAlpha ? 35 : 5, ...ys);

    if (spec && !isAlpha) {
      xMin = Math.min(xMin, Number(spec.u1ma_min_v));
      xMax = Math.max(xMax, Number(spec.u1ma_max_v));
      yMax = Math.max(yMax, Number(spec.i75_max_ua) * 1.15);
    } else if (spec && isAlpha) {
      xMin = Math.min(xMin, Number(spec.u1ma_min_v));
      xMax = Math.max(xMax, Number(spec.u1ma_max_v));
    }
    const xSpan = Math.max(10, xMax - xMin);
    xMin -= xSpan * 0.08;
    xMax += xSpan * 0.08;
    yMax = yMax + Math.max(2, (yMax - yMin) * 0.12);

    const mapX = (x) => pad.l + ((x - xMin) / (xMax - xMin)) * pw;
    const mapY = (y) => pad.t + ph - ((y - yMin) / (yMax - yMin)) * ph;

    // 网格与刻度
    ctx.font = "11px 'Cascadia Mono', Consolas, monospace";
    for (let i = 0; i <= 4; i++) {
      const yVal = yMin + ((yMax - yMin) * i) / 4;
      const y = mapY(yVal);
      ctx.save();
      ctx.strokeStyle = i === 0 ? pal.gridStrong : pal.grid;
      if (i > 0) ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
      ctx.restore();
      ctx.fillStyle = pal.text;
      ctx.textAlign = "right";
      ctx.fillText(`${yVal.toFixed(1)}`, pad.l - 7, y + 4);

      const xVal = xMin + ((xMax - xMin) * i) / 4;
      const x = mapX(xVal);
      ctx.save();
      ctx.strokeStyle = pal.grid;
      ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(x, pad.t); ctx.lineTo(x, pad.t + ph); ctx.stroke();
      ctx.restore();
      ctx.textAlign = "center";
      ctx.fillText(`${xVal.toFixed(0)}V`, x, H - 15);
    }
    ctx.textAlign = "left";
    ctx.fillStyle = pal.text;
    ctx.font = "11.5px 'Microsoft YaHei UI', sans-serif";
    ctx.fillText(isAlpha ? "非线性系数 α" : "I75 (µA)", 6, 15);
    ctx.textAlign = "right";
    ctx.fillText("U1mA (V)", W - pad.r, H - 3);
    ctx.textAlign = "left";

    // 2D 密度热力格（仅密度模式）
    if (isDensity) {
      const cols = 18, rows = 10;
      const grid = Array.from({ length: rows }, () => Array(cols).fill(0));
      let maxCell = 1;
      pts.forEach((p) => {
        const c = Math.max(0, Math.min(cols - 1, Math.floor(((Number(p.u1ma_v) - xMin) / (xMax - xMin)) * cols)));
        const r = Math.max(0, Math.min(rows - 1, Math.floor(((Number(p.i75_ua ?? 0) - yMin) / (yMax - yMin)) * rows)));
        grid[r][c] += 1;
        if (grid[r][c] > maxCell) maxCell = grid[r][c];
      });
      const cw = pw / cols, ch = ph / rows;
      for (let r = 0; r < rows; r++) {
        for (let c = 0; c < cols; c++) {
          const cnt = grid[r][c];
          if (!cnt) continue;
          const intensity = cnt / maxCell;
          const gx = pad.l + c * cw;
          const gy = pad.t + ph - (r + 1) * ch;
          ctx.fillStyle = intensity > 0.65
            ? `rgba(11, 99, 206, ${0.28 + intensity * 0.45})`
            : `rgba(16, 185, 129, ${0.14 + intensity * 0.42})`;
          ctx.fillRect(gx + 1, gy + 1, cw - 2, ch - 2);
          if (cnt >= 2) {
            ctx.fillStyle = pal.textStrong;
            ctx.font = "10px 'Cascadia Mono', Consolas, monospace";
            ctx.textAlign = "center";
            ctx.fillText(String(cnt), gx + cw / 2, gy + ch / 2 + 3.5);
            ctx.textAlign = "left";
          }
        }
      }
    }

    // 工艺规格绿色合格框（或 α 参考线）
    if (spec && !isAlpha) {
      const bx1 = Math.max(pad.l, mapX(Number(spec.u1ma_min_v)));
      const bx2 = Math.min(W - pad.r, mapX(Number(spec.u1ma_max_v)));
      const byTop = Math.max(pad.t, mapY(Number(spec.i75_max_ua)));
      const byBot = mapY(0);
      ctx.save();
      ctx.fillStyle = pal.greenBox;
      ctx.fillRect(bx1, byTop, Math.max(0, bx2 - bx1), byBot - byTop);
      ctx.strokeStyle = pal.green;
      ctx.lineWidth = 1.6;
      ctx.setLineDash([6, 4]);
      ctx.strokeRect(bx1, byTop, Math.max(0, bx2 - bx1), byBot - byTop);
      const specLabel = `合格窗口 ${spec.spec_code}: ${spec.u1ma_min_v}~${spec.u1ma_max_v}V, I75≤${spec.i75_max_ua}µA`;
      ctx.font = "11px 'Cascadia Mono', Consolas, monospace";
      const lw = ctx.measureText(specLabel).width;
      const lx = Math.max(pad.l + 4, Math.min(W - pad.r - lw - 6, bx1 + 4));
      ctx.fillStyle = pal.green;
      ctx.fillText(specLabel, lx, Math.max(pad.t + 12, byTop - 6));
      ctx.restore();
    } else if (isAlpha) {
      const alphaFloor = (spec && spec.alpha_min != null && Number.isFinite(Number(spec.alpha_min)))
        ? Number(spec.alpha_min)
        : null;
      if (alphaFloor != null && alphaFloor >= yMin && alphaFloor <= yMax) {
        const ay = mapY(alphaFloor);
        ctx.save();
        ctx.strokeStyle = pal.orange;
        ctx.setLineDash([5, 4]);
        ctx.lineWidth = 1.4;
        ctx.beginPath(); ctx.moveTo(pad.l, ay); ctx.lineTo(W - pad.r, ay); ctx.stroke();
        ctx.fillStyle = pal.orange;
        ctx.font = "11px 'Cascadia Mono', Consolas, monospace";
        ctx.fillText(`工艺参考下限 α ≥ ${alphaFloor}`, pad.l + 6, ay - 5);
        ctx.restore();
      }
    }

    // 绘制散点 + 悬停十字引导线
    const hitPoints = [];
    const hoverUid = canvas._hoverUid || null;
    let hoverHit = null;
    pts.forEach((p) => {
      const px = mapX(Number(p.u1ma_v));
      const py = mapY(Number(isAlpha ? p.alpha_val : (p.i75_ua ?? 0)));
      const isHover = hoverUid === p.record_uid;
      const color = p.status === "PASS" ? pal.green : (p.status === "FAIL" ? pal.red : pal.blue);
      const r = isHover ? 7.2 : (isDensity ? 3.0 : (p.status === "FAIL" ? 5.2 : 4.4));

      if (isHover) {
        hoverHit = { px, py, color };
      } else {
        ctx.beginPath();
        ctx.arc(px, py, r, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.globalAlpha = isDensity ? 0.55 : 0.86;
        ctx.fill();
        ctx.globalAlpha = 1.0;
        if (p.status === "FAIL" && !isDensity) {
          ctx.strokeStyle = pal.surface;
          ctx.lineWidth = 1.3;
          ctx.stroke();
        }
      }
      hitPoints.push({ px, py, item: p });
    });

    if (hoverHit) {
      ctx.save();
      ctx.strokeStyle = pal.blue;
      ctx.setLineDash([3, 3]);
      ctx.lineWidth = 1.1;
      ctx.beginPath(); ctx.moveTo(hoverHit.px, pad.t); ctx.lineTo(hoverHit.px, pad.t + ph); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(pad.l, hoverHit.py); ctx.lineTo(W - pad.r, hoverHit.py); ctx.stroke();
      ctx.restore();

      ctx.beginPath();
      ctx.arc(hoverHit.px, hoverHit.py, 11, 0, Math.PI * 2);
      ctx.fillStyle = hoverHit.color;
      ctx.globalAlpha = 0.22;
      ctx.fill();
      ctx.globalAlpha = 1;

      ctx.beginPath();
      ctx.arc(hoverHit.px, hoverHit.py, 6.5, 0, Math.PI * 2);
      ctx.fillStyle = hoverHit.color;
      ctx.fill();
      ctx.strokeStyle = pal.textStrong;
      ctx.lineWidth = 2;
      ctx.stroke();
    }

    canvas._hitPoints = hitPoints;
    if (!canvas._boundScatter) {
      canvas._boundScatter = true;
      canvas.style.cursor = "crosshair";
      canvas.addEventListener("mousemove", (e) => {
        const list = canvas._hitPoints || [];
        if (!list.length) return;
        const r = canvas.getBoundingClientRect();
        const mx = e.clientX - r.left, my = e.clientY - r.top;
        let best = null, bestD = 18;
        for (const hp of list) {
          const d = Math.hypot(hp.px - mx, hp.py - my);
          if (d < bestD) { bestD = d; best = hp; }
        }
        const nextUid = best ? best.item.record_uid : null;
        if (nextUid !== canvas._hoverUid) {
          canvas._hoverUid = nextUid;
          canvas._rerender?.();
        }
        if (best) {
          const it = best.item;
          canvas.style.cursor = "pointer";
          tipEl.innerHTML = `
            <div><b>${esc(it.product_id)}</b> · 批次 ${esc(it.batch_id)}</div>
            <div>U1mA: <span class="mono">${it.u1ma_v.toFixed(2)} V</span> ｜ I75: <span class="mono">${it.i75_ua != null ? it.i75_ua.toFixed(2) + " µA" : "-"}</span></div>
            <div>α 系数: <span class="mono">${it.alpha_val != null ? it.alpha_val.toFixed(2) : "-"}</span> ｜ 机台: ${esc(it.device_code)}</div>
            <div>工程师: ${esc(it.owner_name)} ｜ ${it.status === "FAIL" ? `<span class="tip-bad">超差: ${esc(it.fail_reason)}</span>` : `<span class="tip-ok">${esc(it.status)}</span>`}</div>
            <div class="muted">${esc(it.tested_at)} · 点击查看 V-I 曲线</div>
          `;
          tipEl.classList.remove("hidden");
          positionTip(tipEl, canvas, best.px, best.py);
        } else {
          canvas.style.cursor = "crosshair";
          tipEl.classList.add("hidden");
        }
      });
      canvas.addEventListener("mouseleave", () => {
        canvas._hoverUid = null;
        tipEl.classList.add("hidden");
        canvas._rerender?.();
      });
      canvas.addEventListener("click", () => {
        if (canvas._hoverUid && canvas._onSelect) canvas._onSelect(canvas._hoverUid);
      });
    }
    canvas._onSelect = onSelectRecord;
    canvas._rerender = () => renderScatter(canvas, tipEl, data, { isDark, mode, onSelectRecord });
  }

  /* --------------------------------------------------------------------------
   * 质量分析 图 2：SPC 时间序列趋势控制图（±3σ 控制带 + 面积渐变 + MM-DD 日期刻度）
   * -------------------------------------------------------------------------- */
  function renderSPC(canvas, tipEl, data, { isDark, metric, onSelectRecord }) {
    const pal = palette(isDark);
    const { ctx, W, H } = setupCanvas(canvas, 280);
    const field = metric === "i75" ? "i75_ua" : (metric === "alpha" ? "alpha_val" : "u1ma_v");
    const unit = metric === "i75" ? "µA" : (metric === "alpha" ? "" : "V");
    const label = metric === "i75" ? "漏电流 I75" : (metric === "alpha" ? "非线性系数 α" : "压敏电压 U1mA");
    const series = (data?.spc_series || []).filter((p) => p[field] != null);

    if (!series.length) {
      drawEmpty(ctx, W, H, `暂无可绘制的 ${label} 趋势样本`, pal);
      canvas._hitPoints = [];
      return;
    }

    const spec = data?.active_spec || null;
    const vals = series.map((p) => Number(p[field]));
    const mean = vals.reduce((a, b) => a + b, 0) / vals.length;
    const std = Math.sqrt(vals.reduce((a, b) => a + (b - mean) ** 2, 0) / vals.length);

    let yMin = Math.min(...vals);
    let yMax = Math.max(...vals);
    const refLines = [{ y: mean, color: pal.blue, dash: [4, 4], text: `均值 ${mean.toFixed(1)}${unit}` }];
    const ucl = std > 0 && vals.length >= 3 ? mean + 3 * std : null;
    const lcl = std > 0 && vals.length >= 3 && metric !== "i75" && mean - 3 * std > 0 ? mean - 3 * std : null;
    if (ucl != null) refLines.push({ y: ucl, color: pal.orange, dash: [3, 4], text: `+3σ ${ucl.toFixed(1)}` });
    if (lcl != null) refLines.push({ y: lcl, color: pal.orange, dash: [3, 4], text: `-3σ ${lcl.toFixed(1)}` });
    if (spec && metric === "u1ma") {
      refLines.push({ y: Number(spec.u1ma_max_v), color: pal.red, dash: [6, 3], text: `USL ${spec.u1ma_max_v}` });
      refLines.push({ y: Number(spec.u1ma_min_v), color: pal.red, dash: [6, 3], text: `LSL ${spec.u1ma_min_v}` });
    } else if (spec && metric === "i75") {
      refLines.push({ y: Number(spec.i75_max_ua), color: pal.red, dash: [6, 3], text: `上限 ${spec.i75_max_ua}µA` });
    }
    refLines.forEach((rl) => { yMin = Math.min(yMin, rl.y); yMax = Math.max(yMax, rl.y); });
    const span = Math.max(metric === "u1ma" ? 4 : 1, yMax - yMin);
    yMin -= span * 0.12;
    yMax += span * 0.14;
    if (metric === "i75" && yMin < 0) yMin = 0;

    const pad = { l: 58, r: 96, t: 18, b: 36 };
    const pw = W - pad.l - pad.r;
    const ph = H - pad.t - pad.b;
    const mapX = (i) => pad.l + (series.length === 1 ? pw / 2 : (i / (series.length - 1)) * pw);
    const mapY = (v) => pad.t + ph - ((v - yMin) / (yMax - yMin)) * ph;

    // ±3σ 柔和控制带底色
    if (ucl != null) {
      const topY = mapY(ucl);
      const botY = mapY(lcl != null ? lcl : Math.max(0, yMin));
      ctx.fillStyle = pal.band;
      ctx.fillRect(pad.l, topY, pw, Math.max(0, botY - topY));
    }

    // 网格
    ctx.font = "11px 'Cascadia Mono', Consolas, monospace";
    for (let i = 0; i <= 4; i++) {
      const yv = yMin + ((yMax - yMin) * i) / 4;
      const y = mapY(yv);
      ctx.save();
      ctx.strokeStyle = i === 0 ? pal.gridStrong : pal.grid;
      if (i > 0) ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
      ctx.restore();
      ctx.fillStyle = pal.text;
      ctx.textAlign = "right";
      ctx.fillText(`${yv.toFixed(metric === "u1ma" ? 0 : 1)}`, pad.l - 7, y + 4);
    }
    ctx.textAlign = "left";

    // 控制线与规格线（右侧标签自动防重叠）
    const placedLabelYs = [];
    refLines.sort((a, b) => mapY(a.y) - mapY(b.y)).forEach((rl) => {
      const y = mapY(rl.y);
      ctx.save();
      ctx.strokeStyle = rl.color;
      ctx.setLineDash(rl.dash);
      ctx.lineWidth = 1.25;
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
      let ly = y + 3.5;
      for (const py of placedLabelYs) {
        if (Math.abs(ly - py) < 12) ly = py + 12;
      }
      placedLabelYs.push(ly);
      ctx.fillStyle = rl.color;
      ctx.font = "10.5px 'Cascadia Mono', Consolas, monospace";
      ctx.fillText(rl.text, W - pad.r + 6, ly);
      ctx.restore();
    });

    // 曲线与柔和渐变面积
    const lineColor = metric === "i75" ? pal.teal : (metric === "alpha" ? pal.purple : pal.blue);
    const areaTop = metric === "i75" ? "rgba(13,148,136,0.18)" : (metric === "alpha" ? "rgba(124,58,237,0.18)" : "rgba(11,99,206,0.18)");
    ctx.beginPath();
    ctx.moveTo(mapX(0), pad.t + ph);
    series.forEach((p, idx) => ctx.lineTo(mapX(idx), mapY(Number(p[field]))));
    ctx.lineTo(mapX(series.length - 1), pad.t + ph);
    ctx.closePath();
    ctx.fillStyle = makeVGrad(ctx, pad.t, pad.t + ph, areaTop, "rgba(0,0,0,0)");
    ctx.fill();

    ctx.beginPath();
    series.forEach((p, idx) => {
      const x = mapX(idx), y = mapY(Number(p[field]));
      if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = lineColor;
    ctx.lineWidth = 2;
    ctx.stroke();

    // 数据点与 MM-DD 日期刻度
    const hitPoints = [];
    const hoverUid = canvas._hoverUid || null;
    const tickStep = Math.max(1, Math.ceil(series.length / 8));
    series.forEach((p, idx) => {
      const x = mapX(idx), y = mapY(Number(p[field]));
      const isHover = hoverUid === p.record_uid;
      const isBad = p.status === "FAIL";
      ctx.beginPath();
      ctx.arc(x, y, isHover ? 6.2 : (isBad ? 4.4 : 2.8), 0, Math.PI * 2);
      ctx.fillStyle = isBad ? pal.red : lineColor;
      ctx.fill();
      if (isHover || isBad) {
        ctx.strokeStyle = isHover ? pal.textStrong : pal.surface;
        ctx.lineWidth = isHover ? 2 : 1.2;
        ctx.stroke();
      }
      if (idx % tickStep === 0 || idx === series.length - 1) {
        ctx.fillStyle = pal.text;
        ctx.font = "10.5px 'Cascadia Mono', Consolas, monospace";
        ctx.textAlign = "center";
        const dtLbl = String(p.tested_at || "").slice(5, 10) || `#${idx + 1}`;
        ctx.fillText(dtLbl, x, H - 12);
        ctx.textAlign = "left";
      }
      hitPoints.push({ px: x, py: y, item: p, idx: idx + 1 });
    });

    canvas._hitPoints = hitPoints;
    if (!canvas._boundSpc) {
      canvas._boundSpc = true;
      canvas.addEventListener("mousemove", (e) => {
        const list = canvas._hitPoints || [];
        if (!list.length) return;
        const r = canvas.getBoundingClientRect();
        const mx = e.clientX - r.left, my = e.clientY - r.top;
        let best = null, bestD = 18;
        for (const hp of list) {
          const d = Math.hypot(hp.px - mx, hp.py - my);
          if (d < bestD) { bestD = d; best = hp; }
        }
        const nextUid = best ? best.item.record_uid : null;
        if (nextUid !== canvas._hoverUid) {
          canvas._hoverUid = nextUid;
          canvas._rerender?.();
        }
        if (best) {
          const it = best.item;
          canvas.style.cursor = "pointer";
          tipEl.innerHTML = `
            <div><b>#${best.idx} ${esc(it.product_id)}</b> (${esc(it.batch_id)})</div>
            <div>U1mA: <span class="mono">${it.u1ma_v?.toFixed(2) ?? "-"} V</span> ｜ I75: <span class="mono">${it.i75_ua != null ? it.i75_ua.toFixed(2) + " µA" : "-"}</span></div>
            <div>非线性系数 α: <span class="mono">${it.alpha_val != null ? it.alpha_val.toFixed(2) : "-"}</span> ｜ 机台: ${esc(it.device_code)}</div>
            <div class="muted">${esc(it.tested_at)} · 点击看曲线</div>
          `;
          tipEl.classList.remove("hidden");
          positionTip(tipEl, canvas, best.px, best.py);
        } else {
          canvas.style.cursor = "default";
          tipEl.classList.add("hidden");
        }
      });
      canvas.addEventListener("mouseleave", () => {
        canvas._hoverUid = null;
        tipEl.classList.add("hidden");
        canvas._rerender?.();
      });
      canvas.addEventListener("click", () => {
        if (canvas._hoverUid && canvas._onSelect) canvas._onSelect(canvas._hoverUid);
      });
    }
    canvas._onSelect = onSelectRecord;
    canvas._rerender = () => renderSPC(canvas, tipEl, data, { isDark, metric, onSelectRecord });
  }

  /* --------------------------------------------------------------------------
   * 质量分析 图 3：U1mA 分布直方图 / 批次良率与 Cpk（圆角渐变 + 悬停 Tooltip）
   * -------------------------------------------------------------------------- */
  function renderDistOrBatch(canvas, tipEl, data, { isDark, mode }) {
    const pal = palette(isDark);
    const { ctx, W, H } = setupCanvas(canvas, 270);
    const pad = { l: 44, r: 16, t: 30, b: 46 };
    const pw = W - pad.l - pad.r;
    const ph = H - pad.t - pad.b;
    const hoverIdx = canvas._hoverIdx ?? -1;
    const bars = [];

    if (mode === "batch") {
      const items = (data?.batch_comparison || []).slice(0, 9);
      if (!items.length) { drawEmpty(ctx, W, H, "暂无批次数据", pal); canvas._bars = []; return; }
      const bw = pw / items.length;
      ctx.font = "11px 'Cascadia Mono', Consolas, monospace";
      for (let i = 0; i <= 4; i++) {
        const y = pad.t + ph - (ph * i) / 4;
        ctx.save();
        ctx.strokeStyle = i === 0 ? pal.gridStrong : pal.grid;
        if (i > 0) ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
        ctx.restore();
        ctx.fillStyle = pal.text;
        ctx.textAlign = "right";
        ctx.fillText(`${i * 25}%`, pad.l - 6, y + 4);
      }
      ctx.textAlign = "left";
      items.forEach((b, idx) => {
        const rate = b.pass_rate != null ? b.pass_rate : (b.total ? (b.valid / b.total) * 100 : 0);
        const h = (rate / 100) * ph;
        const w = Math.min(44, Math.max(14, bw * 0.54));
        const x = pad.l + idx * bw + (bw - w) / 2;
        const y = pad.t + ph - h;
        const isH = idx === hoverIdx;
        if (isH) {
          ctx.fillStyle = pal.hoverBg;
          ctx.fillRect(pad.l + idx * bw, pad.t, bw, ph);
        }
        const [cTop, cBot] = b.pass_rate == null
          ? [pal.blueLight, pal.blue]
          : (rate >= 95 ? ["#34d399", "#059669"] : (rate >= 85 ? ["#fbbf24", "#d97706"] : ["#f87171", "#dc2626"]));
        roundTopRect(ctx, x, y, w, h, 6);
        ctx.fillStyle = makeVGrad(ctx, y, pad.t + ph, cTop, cBot);
        ctx.globalAlpha = isH ? 1 : 0.92;
        ctx.fill();
        ctx.globalAlpha = 1;

        ctx.textAlign = "center";
        ctx.fillStyle = pal.textStrong;
        ctx.font = "10.5px 'Cascadia Mono', Consolas, monospace";
        ctx.fillText(`${rate.toFixed(0)}%`, x + w / 2, y - 5);
        if (b.cpk != null) {
          ctx.fillStyle = pal.text;
          ctx.fillText(`Cpk ${b.cpk}`, x + w / 2, y - 17);
        }
        ctx.fillStyle = pal.text;
        ctx.fillText(String(b.batch_id).slice(-7), x + w / 2, H - 20);
        if (b.alpha_avg != null) ctx.fillText(`α=${b.alpha_avg}`, x + w / 2, H - 6);
        ctx.textAlign = "left";
        bars.push({ x: pad.l + idx * bw, w: bw, cx: x + w / 2, cy: y, html: `<div><b>批次 ${esc(b.batch_id)}</b></div><div>有效/总量: <span class="mono">${b.valid}/${b.total}</span> ｜ 良率: <span class="mono">${rate.toFixed(1)}%</span></div><div>Cpk: <span class="mono">${b.cpk ?? "-"}</span> ｜ 平均 α: <span class="mono">${b.alpha_avg ?? "-"}</span></div>` });
      });
    } else {
      const bins = data?.histogram || [];
      if (!bins.length) { drawEmpty(ctx, W, H, "暂无 U1mA 分布样本", pal); canvas._bars = []; return; }
      const maxCnt = Math.max(1, ...bins.map((b) => b.count));
      ctx.font = "11px 'Cascadia Mono', Consolas, monospace";
      for (let i = 0; i <= 4; i++) {
        const y = pad.t + ph - (ph * i) / 4;
        ctx.save();
        ctx.strokeStyle = i === 0 ? pal.gridStrong : pal.grid;
        if (i > 0) ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
        ctx.restore();
        ctx.fillStyle = pal.text;
        ctx.textAlign = "right";
        ctx.fillText(`${Math.round((maxCnt * i) / 4)}`, pad.l - 6, y + 4);
      }
      ctx.textAlign = "left";
      const bw = pw / bins.length;
      bins.forEach((b, idx) => {
        const h = (b.count / maxCnt) * ph;
        const w = Math.max(10, bw * 0.68);
        const x = pad.l + idx * bw + (bw - w) / 2;
        const y = pad.t + ph - h;
        const isH = idx === hoverIdx;
        if (isH) {
          ctx.fillStyle = pal.hoverBg;
          ctx.fillRect(pad.l + idx * bw, pad.t, bw, ph);
        }
        roundTopRect(ctx, x, y, w, h, 5);
        ctx.fillStyle = b.in_spec
          ? makeVGrad(ctx, y, pad.t + ph, pal.blueLight, pal.blue)
          : makeVGrad(ctx, y, pad.t + ph, "#f87171", "#dc2626");
        ctx.globalAlpha = isH ? 1 : 0.90;
        ctx.fill();
        ctx.globalAlpha = 1;

        ctx.textAlign = "center";
        if (b.count > 0) {
          ctx.fillStyle = pal.textStrong;
          ctx.fillText(String(b.count), x + w / 2, y - 5);
        }
        if (idx % Math.max(1, Math.ceil(bins.length / 6)) === 0 || idx === bins.length - 1) {
          ctx.fillStyle = pal.text;
          ctx.fillText(b.label, x + w / 2, H - 14);
        }
        ctx.textAlign = "left";
        bars.push({ x: pad.l + idx * bw, w: bw, cx: x + w / 2, cy: y, html: `<div><b>区间 ${esc(b.label)} V</b></div><div>样本数量: <span class="mono">${b.count} 片</span></div><div>规格判定: ${b.in_spec ? `<span class="tip-ok">规格窗口内</span>` : `<span class="tip-bad">超出规格窗口</span>`}</div>` });
      });
    }

    canvas._bars = bars;
    canvas._rerender = () => renderDistOrBatch(canvas, tipEl, data, { isDark, mode });
    if (tipEl && !canvas._boundDist) {
      canvas._boundDist = true;
      canvas.addEventListener("mousemove", (e) => {
        const list = canvas._bars || [];
        if (!list.length) return;
        const r = canvas.getBoundingClientRect();
        const mx = e.clientX - r.left;
        const idx = list.findIndex((b) => mx >= b.x && mx <= b.x + b.w);
        if (idx !== canvas._hoverIdx) {
          canvas._hoverIdx = idx;
          canvas._rerender?.();
        }
        if (idx >= 0) {
          tipEl.innerHTML = list[idx].html;
          tipEl.classList.remove("hidden");
          positionTip(tipEl, canvas, list[idx].cx, Math.max(40, list[idx].cy));
        } else {
          tipEl.classList.add("hidden");
        }
      });
      canvas.addEventListener("mouseleave", () => {
        canvas._hoverIdx = -1;
        tipEl.classList.add("hidden");
        canvas._rerender?.();
      });
    }
  }

  /* --------------------------------------------------------------------------
   * 质量分析 图 4：工程师工作量 / 机台对比 / 异常帕累托（圆角渐变 + 悬停 Tooltip）
   * -------------------------------------------------------------------------- */
  function renderRightChart(canvas, tipEl, data, { isDark, mode }) {
    const pal = palette(isDark);
    const { ctx, W, H } = setupCanvas(canvas, 270);
    const hoverIdx = canvas._hoverIdx ?? -1;
    const hitRows = [];

    if (mode === "pareto") {
      const items = data?.stop_reasons || [];
      if (!items.length) { drawEmpty(ctx, W, H, "当前筛选范围内无异常停止记录（全为 VALID）", pal); canvas._hitRows = []; return; }
      const pad = { l: 42, r: 44, t: 24, b: 44 };
      const pw = W - pad.l - pad.r;
      const ph = H - pad.t - pad.b;
      const maxCnt = Math.max(1, ...items.map((x) => x.count));
      const bw = pw / items.length;

      ctx.font = "10.5px 'Cascadia Mono', Consolas, monospace";
      for (let i = 0; i <= 4; i++) {
        const y = pad.t + ph - (ph * i) / 4;
        ctx.save();
        ctx.strokeStyle = i === 0 ? pal.gridStrong : pal.grid;
        if (i > 0) ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
        ctx.restore();
        ctx.fillStyle = pal.text;
        ctx.textAlign = "right";
        ctx.fillText(`${Math.round((maxCnt * i) / 4)}`, pad.l - 6, y + 4);
        ctx.textAlign = "left";
        ctx.fillStyle = pal.orange;
        ctx.fillText(`${i * 25}%`, W - pad.r + 6, y + 4);
      }
      items.forEach((it, idx) => {
        const h = (it.count / maxCnt) * ph;
        const w = Math.min(44, Math.max(14, bw * 0.54));
        const x = pad.l + idx * bw + (bw - w) / 2;
        const y = pad.t + ph - h;
        const isH = idx === hoverIdx;
        roundTopRect(ctx, x, y, w, h, 6);
        ctx.fillStyle = makeVGrad(ctx, y, pad.t + ph, "#f87171", "#dc2626");
        ctx.globalAlpha = isH ? 1 : 0.86;
        ctx.fill();
        ctx.globalAlpha = 1;
        ctx.textAlign = "center";
        ctx.fillStyle = pal.textStrong;
        ctx.fillText(String(it.count), x + w / 2, y - 5);
        ctx.fillStyle = pal.text;
        ctx.fillText(it.reason.slice(0, 10), x + w / 2, H - 14);
        ctx.textAlign = "left";
        hitRows.push({ type: "col", x: pad.l + idx * bw, w: bw, cx: x + w / 2, cy: y, html: `<div><b>${esc(it.reason)}</b></div><div>触发次数: <span class="mono tip-bad">${it.count} 次</span></div><div>累计占比: <span class="mono">${it.cumulative_pct}%</span></div>` });
      });
      const cumPts = items.map((it, idx) => ({
        x: pad.l + idx * bw + bw / 2,
        y: pad.t + ph - (it.cumulative_pct / 100) * ph,
      }));
      ctx.beginPath();
      drawSmoothLine(ctx, cumPts);
      ctx.strokeStyle = pal.orange;
      ctx.lineWidth = 2.2;
      ctx.stroke();
      cumPts.forEach((pt, idx) => {
        ctx.beginPath(); ctx.arc(pt.x, pt.y, idx === hoverIdx ? 5.5 : 3.6, 0, Math.PI * 2);
        ctx.fillStyle = pal.surface; ctx.fill();
        ctx.strokeStyle = pal.orange; ctx.lineWidth = 2; ctx.stroke();
      });
    } else if (mode === "device") {
      const items = (data?.device_stats || []).slice(0, 6);
      if (!items.length) { drawEmpty(ctx, W, H, "暂无机台对比样本", pal); canvas._hitRows = []; return; }
      const pad = { l: 82, r: 158, t: 18, b: 16 };
      const pw = Math.max(90, W - pad.l - pad.r);
      const ph = H - pad.t - pad.b;
      const maxTot = Math.max(1, ...items.map((x) => x.total));
      const rowH = ph / items.length;
      items.forEach((d, idx) => {
        const ry = pad.t + idx * rowH;
        const y = ry + rowH * 0.24;
        const bh = Math.min(22, rowH * 0.52);
        const wTot = (d.total / maxTot) * pw;
        const wVal = (d.valid / maxTot) * pw;
        const isH = idx === hoverIdx;
        if (isH) {
          ctx.fillStyle = pal.hoverBg;
          ctx.fillRect(4, ry + 2, W - 8, rowH - 4);
        }
        ctx.fillStyle = pal.textStrong;
        ctx.font = "600 12px 'Cascadia Mono', Consolas, monospace";
        ctx.fillText(d.device_code.slice(0, 10), 10, y + bh * 0.72);

        roundRightRect(ctx, pad.l, y, wTot, bh, 5);
        ctx.fillStyle = pal.blueSoft;
        ctx.fill();

        roundRightRect(ctx, pad.l, y, wVal, bh, 5);
        const g = ctx.createLinearGradient(pad.l, 0, pad.l + wVal, 0);
        g.addColorStop(0, "#0d9488");
        g.addColorStop(1, "#2dd4bf");
        ctx.fillStyle = g;
        ctx.fill();

        ctx.fillStyle = pal.text;
        ctx.font = "11px 'Cascadia Mono', Consolas, monospace";
        const uTxt = d.u1ma_avg != null ? `U1=${d.u1ma_avg}V` : "-";
        const aTxt = d.alpha_avg != null ? ` α=${d.alpha_avg}` : "";
        ctx.fillText(`${d.total}片 ${uTxt}${aTxt}`, pad.l + wTot + 8, y + bh * 0.72);
        hitRows.push({ type: "row", y: ry, h: rowH, cx: pad.l + wVal / 2, cy: y + bh / 2, html: `<div><b>机台 ${esc(d.device_code)}</b></div><div>有效/总量: <span class="mono">${d.valid}/${d.total} 片</span></div><div>平均 U1mA: <span class="mono">${d.u1ma_avg ?? "-"} V</span> ｜ 平均 α: <span class="mono">${d.alpha_avg ?? "-"}</span></div>` });
      });
    } else {
      const items = (data?.engineer_stats || []).slice(0, 7);
      if (!items.length) { drawEmpty(ctx, W, H, "暂无人员测试统计数据", pal); canvas._hitRows = []; return; }
      const pad = { l: 68, r: 142, t: 18, b: 16 };
      const pw = Math.max(90, W - pad.l - pad.r);
      const ph = H - pad.t - pad.b;
      const maxTot = Math.max(1, ...items.map((x) => x.total));
      const rowH = ph / items.length;
      items.forEach((e, idx) => {
        const ry = pad.t + idx * rowH;
        const y = ry + rowH * 0.24;
        const bh = Math.min(22, rowH * 0.52);
        const wTot = (e.total / maxTot) * pw;
        const wVal = (e.valid / maxTot) * pw;
        const isH = idx === hoverIdx;
        if (isH) {
          ctx.fillStyle = pal.hoverBg;
          ctx.fillRect(4, ry + 2, W - 8, rowH - 4);
        }
        ctx.fillStyle = pal.textStrong;
        ctx.font = "600 12.5px 'Microsoft YaHei UI', sans-serif";
        ctx.fillText(e.owner_name.slice(0, 6), 10, y + bh * 0.72);

        roundRightRect(ctx, pad.l, y, wTot, bh, 5);
        ctx.fillStyle = pal.blueSoft;
        ctx.fill();

        roundRightRect(ctx, pad.l, y, wVal, bh, 5);
        const g = ctx.createLinearGradient(pad.l, 0, pad.l + wVal, 0);
        g.addColorStop(0, "#059669");
        g.addColorStop(1, "#34d399");
        ctx.fillStyle = g;
        ctx.fill();

        ctx.fillStyle = pal.text;
        ctx.font = "11px 'Cascadia Mono', Consolas, monospace";
        const rateTxt = e.pass_rate != null ? ` 良率${e.pass_rate}%` : ` 有效${e.valid_rate}%`;
        ctx.fillText(`${e.valid}/${e.total}${rateTxt}`, pad.l + wTot + 8, y + bh * 0.72);
        hitRows.push({ type: "row", y: ry, h: rowH, cx: pad.l + wVal / 2, cy: y + bh / 2, html: `<div><b>${esc(e.owner_name)}</b></div><div>有效/总测试: <span class="mono">${e.valid}/${e.total} 片</span></div><div>有效率: <span class="mono tip-ok">${e.valid_rate}%</span>${e.pass_rate != null ? ` ｜ 良率: <span class="mono">${e.pass_rate}%</span>` : ""}</div>` });
      });
    }

    canvas._hitRows = hitRows;
    canvas._rerender = () => renderRightChart(canvas, tipEl, data, { isDark, mode });
    if (tipEl && !canvas._boundRight) {
      canvas._boundRight = true;
      canvas.addEventListener("mousemove", (e) => {
        const list = canvas._hitRows || [];
        if (!list.length) return;
        const r = canvas.getBoundingClientRect();
        const mx = e.clientX - r.left, my = e.clientY - r.top;
        const idx = list.findIndex((it) => (it.type === "col" ? mx >= it.x && mx <= it.x + it.w : my >= it.y && my <= it.y + it.h));
        if (idx !== canvas._hoverIdx) {
          canvas._hoverIdx = idx;
          canvas._rerender?.();
        }
        if (idx >= 0) {
          tipEl.innerHTML = list[idx].html;
          tipEl.classList.remove("hidden");
          positionTip(tipEl, canvas, list[idx].cx, Math.max(40, list[idx].cy));
        } else {
          tipEl.classList.add("hidden");
        }
      });
      canvas.addEventListener("mouseleave", () => {
        canvas._hoverIdx = -1;
        tipEl.classList.add("hidden");
        canvas._rerender?.();
      });
    }
  }

  return { renderDashboardTrend, renderScatter, renderSPC, renderDistOrBatch, renderRightChart };
})();
