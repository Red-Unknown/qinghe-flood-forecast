(function () {
  "use strict";

  let currentForecastId = null;

  const $ = (id) => document.getElementById(id);

  async function api(url, opts) {
    const resp = await fetch(url, opts);
    const ct = resp.headers.get("content-type") || "";
    const data = ct.includes("application/json") ? await resp.json() : await resp.text();
    return { ok: resp.ok, status: resp.status, data };
  }

  function fmt(num, digits = 4) {
    return num === null || num === undefined || Number.isNaN(Number(num))
      ? "—"
      : Number(num).toFixed(digits);
  }

  // Tabs
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $("tab-" + btn.dataset.tab).classList.add("active");
    });
  });

  async function loadHealth() {
    const res = await api("/health");
    const pill = $("health-pill");
    if (res.ok && res.data.db === "ok") {
      pill.textContent = "服务正常 · DB OK";
      pill.className = "pill pill-ok";
    } else {
      pill.textContent = "服务异常";
      pill.className = "pill pill-danger";
    }
  }

  async function loadSchemes() {
    const res = await api("/api/v1/schemes?include_archived=true");
    if (!res.ok) return;
    const allItems = res.data.items || [];
    const items = allItems.filter((s) => Number(s.archived || 0) !== 1);
    const active = items.find((s) => Number(s.active) === 1);
    $("active-scheme-pill").textContent = active ? `方案：${active.scheme_id}` : "方案：默认";

    ["fc-scheme", "corr-scheme", "ens-scheme"].forEach((selId) => {
      const sel = $(selId);
      const prev = sel.value;
      sel.innerHTML = `<option value="">使用当前激活方案</option>` +
        items.map((s) => `<option value="${s.scheme_id}">${s.scheme_id}${s.active ? " (激活)" : ""}</option>`).join("");
      if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
    });

    const body = $("scheme-table-body");
    if (!allItems.length) {
      body.innerHTML = `<tr><td colspan="5" class="empty">暂无自定义方案，首次预报将自动初始化默认方案。</td></tr>`;
      return;
    }
    body.innerHTML = allItems.map((s) => {
      const isActive = Number(s.active) === 1;
      const isArchived = Number(s.archived || 0) === 1;
      const badge = isArchived
        ? '<span class="badge badge-skip">已归档</span>'
        : isActive
          ? '<span class="badge badge-ok">激活中</span>'
          : '<span class="badge badge-p1">备用</span>';
      const ops = isArchived
        ? "历史可回放"
        : isActive
          ? "—"
          : `<button class="btn btn-secondary" data-act="${s.scheme_id}">激活</button> ` +
            `<button class="btn btn-ghost" data-del="${s.scheme_id}">归档</button>`;
      return `
      <tr>
        <td>${s.scheme_id}</td>
        <td>${s.model_version}</td>
        <td><code>${s.param_version}</code></td>
        <td>${badge}</td>
        <td>${ops}</td>
      </tr>`;
    }).join("");
    body.querySelectorAll("[data-act]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const r = await api(`/api/v1/schemes/${encodeURIComponent(btn.dataset.act)}/activate`, { method: "POST" });
        $("sch-out").textContent = JSON.stringify(r.data, null, 2);
        await loadSchemes();
      });
    });
    body.querySelectorAll("[data-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const r = await api(`/api/v1/schemes/${encodeURIComponent(btn.dataset.del)}`, { method: "DELETE" });
        $("sch-out").textContent = `归档 HTTP ${r.status}\n` + JSON.stringify(r.data, null, 2);
        await loadSchemes();
      });
    });
  }

  function showForecastDetail(fc) {
    currentForecastId = fc.forecast_id;
    $("kpi-dc").textContent = fmt(fc.dc, 6);
    $("kpi-rmse").textContent = fc.rmse === null || fc.rmse === undefined ? "—" : `${fmt(fc.rmse, 3)} m³/s`;
    $("kpi-peak").textContent = fc.peak_error === null || fc.peak_error === undefined ? "—" : `${fmt(fc.peak_error, 2)}%`;
    $("kpi-time").textContent = fc.time_error === null || fc.time_error === undefined ? "—" : `${fc.time_error} 步`;

    const box = $("fc-alerts-box");
    const thresh = (fc.warnings || []).filter((w) => w.type === "threshold");
    if (thresh.length) {
      const a = thresh[0];
      box.textContent = `[${a.level}] ${a.reason}`;
      box.className = "alert-banner" + (a.level === "P1" ? " p1" : "");
      $("notify-fc-id").value = fc.forecast_id;
    } else {
      box.className = "alert-banner hidden";
    }

    if (fc.status === "success") {
      $("fc-img-box").innerHTML = `<img src="/api/v1/forecasts/${encodeURIComponent(fc.forecast_id)}/hydrograph.svg?t=${Date.now()}" alt="洪水过程线" />`;
      $("btn-issue").disabled = false;
      $("btn-replay").disabled = false;
      $("btn-audit").disabled = false;
    } else {
      $("fc-img-box").innerHTML = `<div class="empty">状态：${fc.status}${fc.error ? " · " + fc.error : ""}</div>`;
      $("btn-issue").disabled = true;
      $("btn-replay").disabled = true;
      $("btn-audit").disabled = false;
    }
  }

  async function loadForecasts() {
    const res = await api("/api/v1/forecasts?limit=20");
    if (!res.ok) return;
    const items = res.data.items || [];
    const body = $("fc-table-body");
    if (!items.length) {
      body.innerHTML = `<tr><td colspan="10" class="empty">暂无预报记录。</td></tr>`;
      return;
    }
    body.innerHTML = items.map((f) => {
      const thresh = (f.warnings || []).filter((w) => w.type === "threshold");
      const badge = thresh.length
        ? `<span class="badge ${thresh[0].level === "P0" ? "badge-p0" : "badge-p1"}">${thresh[0].level}</span>`
        : `<span class="badge badge-ok">正常</span>`;
      const schemeId = (f.scheme && f.scheme.scheme_id) || "—";
      return `
        <tr>
          <td><input type="checkbox" class="cmp-chk" value="${f.forecast_id}" /></td>
          <td><code>${f.forecast_id}</code></td>
          <td>${f.event_id || (f.forecast_id || "").split("-")[0]}</td>
          <td>${schemeId}</td>
          <td>${f.status}</td>
          <td>${fmt(f.dc, 6)}</td>
          <td>${fmt(f.rmse, 3)}</td>
          <td>${badge}</td>
          <td><code>${f.snapshot_id || "—"}</code></td>
          <td><button class="btn btn-ghost" data-view="${f.forecast_id}">查看</button></td>
        </tr>`;
    }).join("");
    body.querySelectorAll("[data-view]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const r = await api(`/api/v1/forecasts/${encodeURIComponent(btn.dataset.view)}`);
        if (r.ok) showForecastDetail(r.data);
      });
    });
  }

  $("btn-run-forecast").addEventListener("click", async () => {
    $("fc-msg").textContent = "计算中…";
    const payload = {
      event_id: $("fc-event").value,
      scheme_id: $("fc-scheme").value || null,
      mode: $("fc-mode").value,
      operator: $("fc-operator").value || "值班预报员",
    };
    const r = await api("/api/v1/forecasts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    $("fc-action-out").textContent = `HTTP ${r.status}\n` + JSON.stringify(r.data, null, 2);
    if (r.status === 201) {
      $("fc-msg").textContent = `预报完成：${r.data.forecast_id}`;
      showForecastDetail(r.data);
      await loadForecasts();
      await loadAlerts();
      await loadSchemes();
    } else if (r.status === 202) {
      $("fc-msg").textContent = `已入队：${r.data.forecast_id}（稍后点击刷新查看）`;
      setTimeout(loadForecasts, 1000);
    } else {
      $("fc-msg").textContent = `失败 (HTTP ${r.status})`;
    }
  });

  $("btn-issue").addEventListener("click", async () => {
    if (!currentForecastId) return;
    const role = $("issue-role").value;
    const r = await api(`/api/v1/forecasts/${encodeURIComponent(currentForecastId)}/issue`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role, operator: $("fc-operator").value || "值班长", note: "工作台复核签发" }),
    });
    $("fc-action-out").textContent = `签发 HTTP ${r.status}\n` + JSON.stringify(r.data, null, 2);
  });

  $("btn-replay").addEventListener("click", async () => {
    if (!currentForecastId) return;
    const r = await api(`/api/v1/forecasts/${encodeURIComponent(currentForecastId)}/replay`, { method: "POST" });
    $("fc-action-out").textContent = `重放 HTTP ${r.status}\n` + JSON.stringify(r.data, null, 2);
  });

  $("btn-audit").addEventListener("click", async () => {
    if (!currentForecastId) return;
    const r = await api(`/api/v1/forecasts/${encodeURIComponent(currentForecastId)}/audit`);
    $("fc-action-out").textContent = `审计 HTTP ${r.status}\n` + JSON.stringify(r.data, null, 2);
  });

  // Tab 2: Ingest
  document.querySelectorAll("[data-fill-event]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const ev = btn.dataset.fillEvent;
      $("ing-event").value = ev;
      $("ing-path").value = `青河流域数据包-学生版/events/${ev}.csv`;
    });
  });

  $("btn-ingest-path").addEventListener("click", async () => {
    const r = await api("/api/v1/ingest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        event_id: $("ing-event").value,
        csv_path: $("ing-path").value,
        strict: $("ing-strict").checked,
      }),
    });
    $("ing-out").textContent = `HTTP ${r.status}\n` + JSON.stringify(r.data, null, 2);
  });

  $("btn-fill-dirty").addEventListener("click", () => {
    $("ing-csv-text").value = [
      "时间,P_青岭(mm),P_石林(mm),P_溪口(mm),P_龙潭(mm),P_白沙(mm),P_梅溪(mm),面雨量P(mm),蒸发皿EM(mm),实测流量Q(m3/s)",
      "2023-07-01 00:00:00,0,0,0,0,0,0,0,1.2,10.5",
      "2023-07-01 06:00:00,-5.0,0,0,0,0,0,-1.1,1.1,10.8",
    ].join("\n");
  });

  $("btn-ingest-text").addEventListener("click", async () => {
    const r = await api("/api/v1/ingest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        event_id: "demo-dirty",
        csv_content: $("ing-csv-text").value,
        strict: true,
      }),
    });
    $("ing-out").textContent = `HTTP ${r.status}\n` + JSON.stringify(r.data, null, 2);
  });

  // Tab 3: Schemes
  $("btn-save-scheme").addEventListener("click", async () => {
    const id = $("sch-id").value.trim();
    if (!id) {
      $("sch-out").textContent = "请先填写方案编号。";
      return;
    }
    const r = await api("/api/v1/schemes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        scheme_id: id,
        model_version: $("sch-model").value,
        param_version: $("sch-param").value,
        basin_config: $("sch-basin").value,
        activate: $("sch-activate").checked,
      }),
    });
    $("sch-out").textContent = `HTTP ${r.status}\n` + JSON.stringify(r.data, null, 2);
    await loadSchemes();
  });

  // Tab 4: O1 Correction & O2 Alerts
  function renderCorrectionSvg(series) {
    if (!series || !series.length) return;
    const W = 560, H = 220, P = 36;
    const vals = [];
    series.forEach((p) => {
      if (p.q_obs !== null) vals.push(p.q_obs);
      vals.push(p.q_open, p.q_corr);
    });
    const maxY = Math.max(...vals, 10) * 1.1;
    const sx = (i) => P + (i / Math.max(series.length - 1, 1)) * (W - 2 * P);
    const sy = (v) => H - P - (v / maxY) * (H - 2 * P);
    const line = (arr, color, dash) => {
      const pts = arr.map((v, i) => (v === null ? null : `${sx(i).toFixed(1)},${sy(v).toFixed(1)}`)).filter(Boolean).join(" ");
      return `<polyline fill="none" stroke="${color}" stroke-width="2" ${dash ? `stroke-dasharray="${dash}"` : ""} points="${pts}" />`;
    };
    $("corr-chart").innerHTML = `
      <svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}">
        <rect x="0" y="0" width="${W}" height="${H}" fill="#fff"/>
        <line x1="${P}" y1="${H - P}" x2="${W - P}" y2="${H - P}" stroke="#cbd5e1"/>
        <line x1="${P}" y1="${P}" x2="${P}" y2="${H - P}" stroke="#cbd5e1"/>
        ${line(series.map((p) => p.q_obs), "#111827", "")}
        ${line(series.map((p) => p.q_open), "#94a3b8", "5,4")}
        ${line(series.map((p) => p.q_corr), "#dc2626", "")}
        <text x="${P + 8}" y="20" font-size="11" fill="#111827">— 实测</text>
        <text x="${P + 68}" y="20" font-size="11" fill="#64748b">-- 开环基线</text>
        <text x="${P + 150}" y="20" font-size="11" fill="#dc2626">— 实时校正</text>
        <text x="4" y="${P + 6}" font-size="10" fill="#64748b">${Math.round(maxY)}</text>
        <text x="14" y="${H - P + 4}" font-size="10" fill="#64748b">0</text>
      </svg>`;
  }

  $("btn-run-corr").addEventListener("click", async () => {
    const r = await api("/api/v1/corrections/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        event_id: $("corr-event").value,
        scheme_id: $("corr-scheme").value || null,
        gain: Number($("corr-gain").value),
        state_bias_scale: Number($("corr-bias").value),
        operator: "值班预报员",
      }),
    });
    if (!r.ok) {
      $("corr-chart").innerHTML = `<div class="empty">失败：${JSON.stringify(r.data)}</div>`;
      return;
    }
    const mo = r.data.metrics_open || {};
    const mc = r.data.metrics_corrected || {};
    const imp = r.data.improvement || {};
    $("corr-open").textContent = `${fmt(mo.dc, 4)} / ${fmt(mo.rmse, 2)}`;
    $("corr-after").textContent = `${fmt(mc.dc, 4)} / ${fmt(mc.rmse, 2)}`;
    $("corr-imp").textContent = imp.rmse_reduction_pct === null ? "—" : `${fmt(imp.rmse_reduction_pct, 2)}%`;
    renderCorrectionSvg(r.data.series);
  });

  async function loadAlerts() {
    const r = await api("/api/v1/alerts?limit=20");
    if (!r.ok) return;
    const alerts = r.data.alerts || [];
    const notifs = r.data.notifications || [];
    $("alerts-body").innerHTML = alerts.length
      ? alerts.map((a) => `
          <tr>
            <td><span class="badge ${a.level === "P0" ? "badge-p0" : "badge-p1"}">${a.level}</span></td>
            <td><code>${a.forecast_id}</code></td>
            <td>${fmt(a.value, 1)}</td>
            <td>${fmt(a.threshold, 0)}</td>
            <td>${(a.ts || "").slice(11, 19)}</td>
          </tr>`).join("")
      : `<tr><td colspan="5" class="empty">暂无超警记录</td></tr>`;
    if (alerts.length && !$("notify-fc-id").value) $("notify-fc-id").value = alerts[0].forecast_id;

    $("notifs-body").innerHTML = notifs.length
      ? notifs.map((n) => `
          <tr>
            <td>${n.channel}</td>
            <td><span class="badge ${n.status === "sent" ? "badge-ok" : n.status === "failed" ? "badge-p0" : "badge-skip"}">${n.status}</span></td>
            <td>${n.target || "—"}</td>
            <td>${n.response_code || n.error || n.message || "—"}</td>
          </tr>`).join("")
      : `<tr><td colspan="4" class="empty">暂无推送回执</td></tr>`;
  }

  $("btn-notify").addEventListener("click", async () => {
    const fid = $("notify-fc-id").value.trim();
    if (!fid) return;
    const r = await api(`/api/v1/alerts/${encodeURIComponent(fid)}/notify`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ webhook_url: $("notify-url").value.trim() || null }),
    });
    $("notify-msg").textContent = r.ok ? `已推送 (${r.data.receipts.length} 条回执)` : `失败：${r.data.detail || r.status}`;
    await loadAlerts();
  });

  // Tab 5: O3 Ensemble
  $("btn-run-ens").addEventListener("click", async () => {
    $("ens-msg").textContent = "并行计算 15 个情景中…";
    const r = await api("/api/v1/ensembles", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        scheme_id: $("ens-scheme").value || null,
        max_workers: Number($("ens-workers").value) || 4,
        operator: $("ens-operator").value || "值班预报员",
      }),
    });
    if (!r.ok) {
      $("ens-msg").textContent = `失败 (HTTP ${r.status})`;
      return;
    }
    const d = r.data;
    const risk = d.risk || {};
    $("ens-msg").textContent = `完成：${d.ensemble_id}`;
    $("ens-warn-prob").textContent = `${(risk.exceed_warning_prob * 100).toFixed(1)}%`;
    $("ens-guar-prob").textContent = `${(risk.exceed_guarantee_prob * 100).toFixed(1)}%`;
    $("ens-peak-range").textContent = `${fmt(risk.peak_min, 0)} ~ ${fmt(risk.peak_max, 0)} m³/s`;
    $("ens-cov-time").textContent = `${risk.obs_coverage_90 === null ? "—" : (risk.obs_coverage_90 * 100).toFixed(1) + "%"} / ${d.elapsed_ms} ms`;
    $("ens-img-box").innerHTML = `<img src="/api/v1/ensembles/${encodeURIComponent(d.ensemble_id)}/fan.png?t=${Date.now()}" alt="集合预报扇形图" />`;
    $("ens-members-body").innerHTML = (d.members || []).map((m) => `
      <tr>
        <td>${m.scenario_id}</td>
        <td>${fmt(m.rain_scale, 1)}</td>
        <td>${m.shift_steps}</td>
        <td>${fmt(m.total_rain_mm, 1)}</td>
        <td>${fmt(m.peak_q, 1)}</td>
        <td>${m.exceed_guarantee ? '<span class="badge badge-p0">P0</span>' : m.exceed_warning ? '<span class="badge badge-p1">P1</span>' : '<span class="badge badge-ok">正常</span>'}</td>
      </tr>`).join("");
  });

  $("btn-compare-forecasts").addEventListener("click", async () => {
    const selected = [...document.querySelectorAll(".cmp-chk:checked")].map((el) => el.value);
    const box = $("fc-compare-box");
    if (selected.length < 2) {
      box.className = "img-box mt-12";
      box.innerHTML = `<div class="empty">请先在表格左侧勾选至少 2 条同场次预报记录。</div>`;
      return;
    }
    const q = encodeURIComponent(selected.join(","));
    const r = await api(`/api/v1/forecasts/compare?forecast_ids=${q}`);
    box.className = "img-box mt-12";
    if (!r.ok) {
      box.innerHTML = `<div class="empty">对比失败：${r.data.detail || r.status}</div>`;
      return;
    }
    $("fc-action-out").textContent = `跨方案对比 (${r.data.event_id})\n` + JSON.stringify(r.data.items, null, 2);
    box.innerHTML = `<img src="/api/v1/forecasts/compare.png?forecast_ids=${q}&t=${Date.now()}" alt="跨方案过程线对比" />`;
  });

  $("btn-reload-forecasts").addEventListener("click", loadForecasts);
  $("btn-reload-alerts").addEventListener("click", loadAlerts);
  $("btn-refresh-all").addEventListener("click", () => {
    loadHealth();
    loadSchemes();
    loadForecasts();
    loadAlerts();
  });

  // Init
  loadHealth();
  loadSchemes();
  loadForecasts();
  loadAlerts();
})();
