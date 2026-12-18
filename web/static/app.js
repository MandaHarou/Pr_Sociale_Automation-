const state = {
  tab: "dashboard",
  dashboard: null,
  accounts: [],
  worker: null,
  stats: null,
  eventSource: null,
};

const TAB_META = {
  dashboard: ["Vue d'ensemble", "Pilotage de la flotte Instagram & API PR.SOCIAL v1"],
  accounts: ["Comptes Instagram", "Liaison API, proxys, sessions sessionid, confirmation & quotas"],
  worker: ["Worker & Logs", "Exécution automatisée, logs en direct & diagnostic Doctor"],
  stats: ["Statistiques & Historique", "Analyse des gains et journalisation earnings_log.csv"],
  settings: ["Clés API & Réglages", "Gestion multi-clés PR.SOCIAL et paramètres du bot"],
};

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtUsd(val, digits = 5) {
  return "$" + Number(val || 0).toFixed(digits);
}

function toast(msg, type = "ok") {
  const stack = document.getElementById("toast-stack");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  stack.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

async function apiFetch(url, options = {}) {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const detail = data?.detail;
    const message = typeof detail === "object" ? detail?.message || detail?.code : detail || `HTTP ${resp.status}`;
    throw new Error(message || `HTTP ${resp.status}`);
  }
  return data;
}

function switchTab(tab) {
  state.tab = tab;
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
  const [title, sub] = TAB_META[tab] || ["PR.SOCIAL", ""];
  document.getElementById("page-title").textContent = title;
  document.getElementById("page-subtitle").textContent = sub;
  document.getElementById("sidebar").classList.remove("open");

  if (tab === "dashboard") loadDashboard();
  if (tab === "accounts") loadAccounts();
  if (tab === "worker") { loadWorkerStatus(); connectLogStream(); }
  if (tab === "stats") loadStats();
  if (tab === "settings") loadSettingsAndKeys();
}

function updateTopPills(dash) {
  const pillApi = document.getElementById("pill-api");
  const pillKey = document.getElementById("pill-key");
  const pillWorker = document.getElementById("pill-worker");

  if (dash.api?.connected && dash.api?.health?.ok) {
    pillApi.className = "pill pill-ok";
    pillApi.textContent = `API v${dash.api.health.version || "1"} (Redis ${dash.api.health.redis ? "OK" : "KO"})`;
  } else {
    pillApi.className = "pill pill-warn";
    pillApi.textContent = `API: ${dash.api?.error || "non connectée"}`;
  }

  if (dash.keys?.has_active_token) {
    pillKey.className = "pill pill-ok";
    pillKey.textContent = `Clé: ${dash.keys.active_masked}`;
  } else {
    pillKey.className = "pill pill-err";
    pillKey.textContent = "Aucune clé PR.SOCIAL";
  }

  updateWorkerControls(dash.worker);
}

function updateWorkerControls(worker) {
  if (!worker) return;
  state.worker = worker;
  const pill = document.getElementById("pill-worker");
  const running = worker.state === "running" || worker.state === "stopping";
  pill.className = `pill ${worker.state === "running" ? "pill-ok" : worker.state === "stopping" ? "pill-warn" : "pill-neutral"}`;
  pill.textContent = `Worker: ${worker.state}`;

  const badges = [document.getElementById("dash-worker-badge"), document.getElementById("worker-badge")];
  badges.forEach((b) => {
    if (!b) return;
    b.className = `badge ${worker.state === "running" ? "badge-ok" : worker.state === "stopping" ? "badge-warn" : ""}`;
    b.textContent = worker.state + (worker.dry_run && running ? " (dry-run)" : "");
  });

  document.getElementById("dash-btn-start").classList.toggle("hidden", running);
  document.getElementById("dash-btn-stop").classList.toggle("hidden", !running);
  document.getElementById("wk-btn-start").classList.toggle("hidden", running);
  document.getElementById("wk-btn-start-dry").classList.toggle("hidden", running);
  document.getElementById("wk-btn-stop").classList.toggle("hidden", !running);

  const metaHtml = `
    <span>Cycles: <strong>${worker.loops_completed}</strong></span>
    <span>Dernier cycle: <strong>${worker.last_cycle_reported}</strong></span>
    <span>Total session: <strong>${worker.total_reported}</strong></span>
    ${worker.last_error ? `<span class="badge badge-err">Erreur: ${esc(worker.last_error)}</span>` : ""}
  `;
  document.getElementById("dash-worker-meta").innerHTML = metaHtml;
  document.getElementById("worker-metrics").innerHTML = metaHtml;
}

function renderDailyChart(series) {
  const el = document.getElementById("daily-chart");
  if (!series || !series.length) {
    el.innerHTML = `<p class="muted">Aucune donnée d'exécution enregistrée.</p>`;
    return;
  }
  const maxTasks = Math.max(1, ...series.map((d) => d.tasks));
  const w = 560;
  const h = 175;
  const barW = Math.floor((w - 20) / series.length) - 6;

  const bars = series.map((d, i) => {
    const bh = Math.max(3, Math.round((d.tasks / maxTasks) * 120));
    const x = 14 + i * (barW + 6);
    const y = 135 - bh;
    const label = d.date.slice(5);
    return `
      <g>
        <title>${esc(d.date)}: ${d.tasks} tâche(s), ${d.validated} validée(s), ${fmtUsd(d.usd)}</title>
        <rect x="${x}" y="${y}" width="${barW}" height="${bh}" rx="4" fill="${d.tasks > 0 ? "#6366f1" : "#22304a"}"></rect>
        <text x="${x + barW / 2}" y="154" text-anchor="middle" fill="#8ea0bd" font-size="9">${esc(label)}</text>
      </g>
    `;
  }).join("");

  el.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}">${bars}</svg>`;
}

function statusBadge(status) {
  if (["passed", "confirmed", "on_check", "settled", "skipped"].includes(status)) {
    return `<span class="badge badge-ok">${esc(status)}</span>`;
  }
  if (["pending", "checking", "waiting"].includes(status)) {
    return `<span class="badge badge-warn">${esc(status)}</span>`;
  }
  if (status === "failed" || status === "canceled" || String(status).startsWith("ignored") || String(status).startsWith("error:")) {
    return `<span class="badge badge-err">${esc(status)}</span>`;
  }
  return `<span class="badge">${esc(status || "none")}</span>`;
}

async function loadDashboard() {
  try {
    const dash = await apiFetch("/api/dashboard");
    state.dashboard = dash;
    updateTopPills(dash);

    const banner = document.getElementById("onboarding-banner");
    if (!dash.keys.has_active_token) {
      banner.classList.remove("hidden");
      banner.innerHTML = `
        <div><strong>Étape 1 requise :</strong> Ajoutez votre clé API PR.SOCIAL (<code>prsa_...</code>) pour activer la flotte.</div>
        <button class="btn btn-primary btn-sm" id="banner-goto-keys">Ajouter une clé API</button>
      `;
      document.getElementById("banner-goto-keys").onclick = () => switchTab("settings");
    } else if (dash.api.connected && dash.api.accounts_total === 0) {
      banner.classList.remove("hidden");
      banner.innerHTML = `
        <div><strong>Étape 2 :</strong> Reliez votre premier compte Instagram pour commencer à recevoir des tâches.</div>
        <button class="btn btn-primary btn-sm" id="banner-goto-acc">Ajouter un compte Instagram</button>
      `;
      document.getElementById("banner-goto-acc").onclick = () => switchTab("accounts");
    } else {
      banner.classList.add("hidden");
    }

    document.getElementById("kpi-today-usd").textContent = fmtUsd(dash.stats.today_estimated_usd);
    document.getElementById("kpi-today-tasks").textContent = `${dash.stats.today_count} tâche(s) aujourd'hui`;
    document.getElementById("kpi-total-usd").textContent = fmtUsd(dash.stats.total_estimated_usd);
    document.getElementById("kpi-success-rate").textContent = `Taux de succès: ${dash.stats.success_rate}% (${dash.stats.validated_count}/${dash.stats.total_count})`;
    document.getElementById("kpi-potential-usd").textContent = fmtUsd(dash.api.daily_potential_usd, 4);
    document.getElementById("kpi-ready-accounts").textContent = `${dash.api.ready_count} / ${dash.api.accounts_total}`;
    document.getElementById("kpi-confirmed-accounts").textContent = `${dash.api.confirmed_count} confirmé(s) sur PR.SOCIAL`;

    renderDailyChart(dash.stats.daily_series);

    const svcs = dash.api.services || [];
    document.getElementById("services-count").textContent = `${svcs.length} service(s)`;
    document.getElementById("dash-services-body").innerHTML = svcs.length
      ? svcs.map((s) => `
          <tr>
            <td class="mono">#${esc(s.service_id)}</td>
            <td>${esc(s.name)}</td>
            <td><span class="badge badge-info">${esc(s.action)}</span></td>
            <td class="mono">${fmtUsd(s.reward, 5)}</td>
            <td class="mono">${esc(s.available)}</td>
            <td class="mono">${esc(s.delay)}s</td>
          </tr>
        `).join("")
      : `<tr><td colspan="6" class="muted">Aucun service Instagram disponible actuellement.</td></tr>`;

    const recent = dash.stats.recent || [];
    document.getElementById("dash-recent-body").innerHTML = recent.length
      ? recent.slice(0, 8).map((r) => `
          <tr>
            <td class="mono small">${esc(r.timestamp_utc.slice(0, 19).replace("T", " "))}</td>
            <td>@${esc(r.account)}</td>
            <td>${esc(r.action)}</td>
            <td>${statusBadge(r.status)}</td>
            <td class="mono">${fmtUsd(r.reward, 5)}</td>
          </tr>
        `).join("")
      : `<tr><td colspan="5" class="muted">Aucune exécution enregistrée.</td></tr>`;
  } catch (err) {
    toast(err.message, "err");
  }
}

function renderQuotaBar(label, block) {
  if (!block) return "";
  const hUsed = block.hour?.used || 0;
  const hCap = block.hour?.cap || 0;
  const dUsed = block.day?.used || 0;
  const dCap = block.day?.cap || 0;
  const pct = dCap > 0 ? Math.min(100, Math.round((dUsed / dCap) * 100)) : 0;
  return `
    <div class="quota-row">
      <span class="muted">${esc(label)}</span>
      <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
      <span class="mono">${hUsed}/${hCap}h · ${dUsed}/${dCap}j</span>
    </div>
  `;
}

function renderAccountsList() {
  const query = (document.getElementById("accounts-search").value || "").trim().toLowerCase();
  const filtered = state.accounts.filter((a) => !query || a.username.includes(query));
  document.getElementById("accounts-count").textContent = String(state.accounts.length);
  const container = document.getElementById("accounts-list");

  if (!filtered.length) {
    container.innerHTML = `<p class="muted">Aucun compte Instagram configuré. Ajoutez votre premier compte ci-dessus.</p>`;
    return;
  }

  container.innerHTML = filtered.map((a) => `
    <div class="account-card">
      <div class="account-top">
        <div>
          <div class="account-name">@${esc(a.username)} ${a.country ? `<span class="badge">${esc(a.country)}</span>` : ""}</div>
          <div class="muted small">
            ${a.masked_proxy ? `Proxy: <span class="mono">${esc(a.masked_proxy)}</span>` : "Sans proxy local"}
            · Tâches: <strong>${esc(a.tasks_completed)}</strong>
          </div>
        </div>
        <span class="badge ${a.enabled ? "badge-ok" : "badge-warn"}">${a.enabled ? "Actif" : "En pause"}</span>
      </div>

      <div class="badges-wrap">
        <span class="badge ${a.linked_on_api ? "badge-ok" : "badge-warn"}">${a.linked_on_api ? "Lié API" : "Local uniquement"}</span>
        <span>Check: ${statusBadge(a.check_status)}</span>
        <span>Confirm: ${statusBadge(a.confirm_required ? a.confirm_state : "confirmed")}</span>
        <span class="badge ${a.has_local_session ? "badge-ok" : "badge-err"}">${a.has_local_session ? "Session IG OK" : "Session manquante"}</span>
        ${a.limits?.warmup ? `<span class="badge badge-info">Warmup 50%</span>` : ""}
      </div>
      ${a.check_reason ? `<div class="muted small">Raison check: <code>${esc(a.check_reason)}</code></div>` : ""}

      <div class="quota-box">
        ${renderQuotaBar("Follow", a.limits?.follow)}
        ${renderQuotaBar("Like", a.limits?.like)}
      </div>

      <div class="btn-row wrap">
        <button class="btn btn-primary btn-sm" data-acc-action="session" data-user="${esc(a.username)}">Importer sessionid</button>
        ${a.confirm_required && a.confirm_state !== "confirmed"
          ? `<button class="btn btn-secondary btn-sm" data-acc-action="confirm" data-user="${esc(a.username)}">Confirmer (1er Like)</button>`
          : ""}
        <button class="btn btn-secondary btn-sm" data-acc-action="toggle" data-user="${esc(a.username)}" data-enabled="${a.enabled}">${a.enabled ? "Pause" : "Activer"}</button>
        <button class="btn btn-secondary btn-sm" data-acc-action="edit" data-user="${esc(a.username)}">Proxy / Pays</button>
        <button class="btn btn-danger btn-sm" data-acc-action="unlink" data-user="${esc(a.username)}">Délier</button>
      </div>
    </div>
  `).join("");
}

async function loadAccounts() {
  try {
    const data = await apiFetch("/api/accounts");
    state.accounts = data.accounts || [];
    renderAccountsList();
  } catch (err) {
    toast(err.message, "err");
  }
}

function openModal(title, html, onReady) {
  document.getElementById("modal-title").textContent = title;
  document.getElementById("modal-body").innerHTML = html;
  document.getElementById("modal-backdrop").classList.remove("hidden");
  if (onReady) onReady();
}

function closeModal() {
  document.getElementById("modal-backdrop").classList.add("hidden");
  document.getElementById("modal-body").innerHTML = "";
}

function openSessionModal(username) {
  openModal(
    `Importer sessionid pour @${username}`,
    `
      <p class="muted small">
        Connectez-vous à <strong>instagram.com</strong> dans votre navigateur, ouvrez DevTools (<code>F12</code> → Application/Stockage → Cookies), copiez la valeur du cookie <code>sessionid</code> et collez-la ci-dessous.
      </p>
      <form id="modal-session-form" class="stack">
        <div class="field">
          <label for="modal-sessionid">Valeur du cookie sessionid</label>
          <input id="modal-sessionid" type="password" placeholder="Collez le sessionid Instagram..." required />
        </div>
        <label class="checkbox-inline">
          <input id="modal-verify-session" type="checkbox" checked />
          <span>Vérifier la validité sur Instagram immédiatement</span>
        </label>
        <button type="submit" class="btn btn-primary">Enregistrer la session</button>
      </form>
    `,
    () => {
      document.getElementById("modal-session-form").onsubmit = async (e) => {
        e.preventDefault();
        const btn = e.target.querySelector("button[type=submit]");
        btn.disabled = true;
        btn.textContent = "Vérification...";
        try {
          const res = await apiFetch(`/api/accounts/${encodeURIComponent(username)}/session`, {
            method: "POST",
            body: JSON.stringify({
              sessionid: document.getElementById("modal-sessionid").value,
              verify: document.getElementById("modal-verify-session").checked,
            }),
          });
          toast(res.message, res.ok ? "ok" : "err");
          if (res.ok) {
            closeModal();
            loadAccounts();
          }
        } catch (err) {
          toast(err.message, "err");
        } finally {
          btn.disabled = false;
          btn.textContent = "Enregistrer la session";
        }
      };
    },
  );
}

function openEditAccountModal(acc) {
  openModal(
    `Modifier @${acc.username}`,
    `
      <form id="modal-edit-form" class="stack">
        <div class="field">
          <label for="edit-country">Code pays ISO-2 (laisser vide pour aucun)</label>
          <input id="edit-country" type="text" maxlength="2" value="${esc(acc.country || "")}" placeholder="FR, US..." />
        </div>
        <div class="field">
          <label for="edit-proxy">Nouveau Proxy (laisser vide pour conserver l'actuel : ${esc(acc.masked_proxy || "aucun")})</label>
          <input id="edit-proxy" type="text" placeholder="http://user:pass@ip:port" />
        </div>
        <label class="checkbox-inline">
          <input id="edit-clear-proxy" type="checkbox" />
          <span>Supprimer le proxy configuré</span>
        </label>
        <button type="submit" class="btn btn-primary">Enregistrer</button>
      </form>
    `,
    () => {
      document.getElementById("modal-edit-form").onsubmit = async (e) => {
        e.preventDefault();
        const clearProxy = document.getElementById("edit-clear-proxy").checked;
        const rawProxy = document.getElementById("edit-proxy").value.trim();
        const payload = {
          country: document.getElementById("edit-country").value.trim(),
        };
        if (clearProxy) payload.proxy = "";
        else if (rawProxy) payload.proxy = rawProxy;
        try {
          await apiFetch(`/api/accounts/${encodeURIComponent(acc.username)}`, {
            method: "PATCH",
            body: JSON.stringify(payload),
          });
          toast(`Paramètres mis à jour pour @${acc.username}`);
          closeModal();
          loadAccounts();
        } catch (err) {
          toast(err.message, "err");
        }
      };
    },
  );
}

function openUnlinkModal(username) {
  openModal(
    `Délier @${username}`,
    `
      <p>Confirmez-vous le déliement du compte <strong>@${esc(username)}</strong> de votre clé API PR.SOCIAL ?</p>
      <p class="muted small">Note : si le compte a été banni après des gains récents, PR.SOCIAL peut demander un retour via <em>Dashboard → Return</em>.</p>
      <label class="checkbox-inline">
        <input id="modal-remove-local" type="checkbox" checked />
        <span>Retirer aussi de <code>accounts.json</code></span>
      </label>
      <div class="btn-row">
        <button class="btn btn-danger" id="modal-confirm-unlink">Délier maintenant</button>
        <button class="btn btn-secondary" id="modal-cancel-unlink">Annuler</button>
      </div>
    `,
    () => {
      document.getElementById("modal-cancel-unlink").onclick = closeModal;
      document.getElementById("modal-confirm-unlink").onclick = async () => {
        try {
          const res = await apiFetch(`/api/accounts/${encodeURIComponent(username)}/unlink`, {
            method: "POST",
            body: JSON.stringify({ remove_local: document.getElementById("modal-remove-local").checked }),
          });
          const r = res.result || {};
          if (r.return_needed?.length) {
            toast(`Retour requis avant déliement (${JSON.stringify(r.return_needed)})`, "err");
          } else {
            toast(`Compte @${username} délié (unlinked=${r.unlinked || 0}).`);
          }
          closeModal();
          loadAccounts();
        } catch (err) {
          toast(err.message, "err");
        }
      };
    },
  );
}

async function loadWorkerStatus() {
  try {
    const st = await apiFetch("/api/worker/status");
    updateWorkerControls(st);
  } catch (err) {
    toast(err.message, "err");
  }
}

function appendLogEntry(entry) {
  const box = document.getElementById("live-logs");
  const line = document.createElement("div");
  const lvl = entry.level === "error" ? "log-error" : entry.level === "warn" ? "log-warn" : "log-info";
  line.className = `log-line ${lvl}`;
  const ts = document.createElement("span");
  ts.className = "log-ts";
  ts.textContent = (entry.ts || "").slice(11, 19);
  const msg = document.createElement("span");
  msg.textContent = entry.message || "";
  line.appendChild(ts);
  line.appendChild(msg);
  box.appendChild(line);
  while (box.children.length > 400) box.removeChild(box.firstChild);
  if (document.getElementById("logs-autoscroll").checked) {
    box.scrollTop = box.scrollHeight;
  }
}

function connectLogStream() {
  if (state.eventSource) return;
  document.getElementById("live-logs").innerHTML = "";
  const es = new EventSource("/api/worker/logs/stream");
  es.onmessage = (ev) => {
    try {
      const entry = JSON.parse(ev.data);
      appendLogEntry(entry);
    } catch (_) {}
  };
  es.onerror = () => {
    // Reconnect automatically on next view or browser retry.
  };
  state.eventSource = es;
}

async function runDoctor() {
  const container = document.getElementById("doctor-results");
  container.innerHTML = `<p class="muted">Diagnostic en cours...</p>`;
  try {
    const res = await apiFetch("/api/doctor");
    const checksHtml = (res.checks || []).map((c) => `
      <div class="doctor-item">
        <div>
          <strong>${esc(c.label)}</strong>
          <div class="muted small mono">${esc(c.detail)}</div>
        </div>
        <span class="badge ${c.ok ? "badge-ok" : "badge-err"}">${c.ok ? "OK" : "ÉCHEC"}</span>
      </div>
    `).join("");
    const accsHtml = (res.accounts || []).map((a) => `
      <div class="doctor-item">
        <span>@${esc(a.username)} ${a.enabled ? "" : "(pause)"}</span>
        <span class="badge ${a.has_session ? "badge-ok" : "badge-warn"}">${a.has_session ? "Session locale OUI" : "Session NON"}</span>
      </div>
    `).join("");
    container.innerHTML = checksHtml + accsHtml;
  } catch (err) {
    container.innerHTML = `<p class="badge badge-err">${esc(err.message)}</p>`;
  }
}

async function loadStats() {
  const account = document.getElementById("filter-account").value;
  const action = document.getElementById("filter-action").value;
  const statusVal = document.getElementById("filter-status").value;
  const params = new URLSearchParams({ limit: "200" });
  if (account) params.set("account", account);
  if (action) params.set("action", action);
  if (statusVal) params.set("status_filter", statusVal);

  try {
    const st = await apiFetch(`/api/stats?${params.toString()}`);
    state.stats = st;

    const accSel = document.getElementById("filter-account");
    const prev = accSel.value;
    const accNames = (st.by_account || []).map((a) => a.account).filter(Boolean);
    accSel.innerHTML = `<option value="">Tous les comptes</option>` +
      accNames.map((n) => `<option value="${esc(n)}">@${esc(n)}</option>`).join("");
    accSel.value = prev;

    document.getElementById("stats-kpis").innerHTML = `
      <div class="kpi-card"><div class="kpi-label">Total tâches</div><div class="kpi-value mono">${st.total_count}</div><div class="kpi-meta">${st.today_count} aujourd'hui</div></div>
      <div class="kpi-card"><div class="kpi-label">Validées (on_check/payées)</div><div class="kpi-value mono">${st.validated_count}</div><div class="kpi-meta">Succès ${st.success_rate}%</div></div>
      <div class="kpi-card"><div class="kpi-label">Liens morts / Ignorées</div><div class="kpi-value mono">${st.canceled_count} / ${st.ignored_count}</div><div class="kpi-meta">${st.error_count} erreur(s)</div></div>
      <div class="kpi-card"><div class="kpi-label">Gains cumulés</div><div class="kpi-value mono">${fmtUsd(st.total_estimated_usd)}</div><div class="kpi-meta">Aujourd'hui ${fmtUsd(st.today_estimated_usd)}</div></div>
    `;

    document.getElementById("stats-by-action").innerHTML = (st.by_action || []).length
      ? st.by_action.map((r) => `<tr><td>${esc(r.action)}</td><td class="mono">${r.count}</td><td class="mono">${r.validated}</td><td class="mono">${fmtUsd(r.usd)}</td></tr>`).join("")
      : `<tr><td colspan="4" class="muted">Aucune donnée</td></tr>`;

    document.getElementById("stats-by-account").innerHTML = (st.by_account || []).length
      ? st.by_account.map((r) => `<tr><td>@${esc(r.account)}</td><td class="mono">${r.count}</td><td class="mono">${r.validated}</td><td class="mono">${fmtUsd(r.usd)}</td></tr>`).join("")
      : `<tr><td colspan="4" class="muted">Aucune donnée</td></tr>`;

    document.getElementById("stats-history-body").innerHTML = (st.recent || []).length
      ? st.recent.map((r) => `
          <tr>
            <td class="mono small">${esc(r.timestamp_utc.slice(0, 19).replace("T", " "))}</td>
            <td class="mono">${esc(r.order_id)}</td>
            <td>@${esc(r.account)}</td>
            <td class="mono">#${esc(r.service_id)}</td>
            <td>${esc(r.action)}</td>
            <td>${statusBadge(r.status)}</td>
            <td class="mono">${fmtUsd(r.reward, 5)}</td>
          </tr>
        `).join("")
      : `<tr><td colspan="7" class="muted">Aucune entrée trouvée.</td></tr>`;
  } catch (err) {
    toast(err.message, "err");
  }
}

function renderKeys(keysData) {
  const container = document.getElementById("keys-list");
  const list = keysData.keys || [];
  if (!list.length) {
    container.innerHTML = `<p class="muted">Aucune clé API enregistrée.</p>`;
    return;
  }
  container.innerHTML = list.map((k) => `
    <div class="key-item ${k.active ? "active" : ""}">
      <div>
        <div><strong>${esc(k.label)}</strong> ${k.active ? `<span class="badge badge-ok">Active</span>` : ""}</div>
        <div class="muted mono small">${esc(k.masked_token)}</div>
      </div>
      <div class="btn-row">
        ${!k.active ? `<button class="btn btn-secondary btn-sm" data-key-select="${esc(k.id)}">Utiliser</button>` : ""}
        <button class="btn btn-danger btn-sm" data-key-delete="${esc(k.id)}">Supprimer</button>
      </div>
    </div>
  `).join("");
}

async function loadSettingsAndKeys() {
  try {
    const [keysData, settings] = await Promise.all([apiFetch("/api/keys"), apiFetch("/api/settings")]);
    renderKeys(keysData);
    document.getElementById("set-batch").value = settings.batch_size ?? 20;
    document.getElementById("set-ttl").value = settings.ttl_safety_sec ?? 520;
    document.getElementById("set-poll-min").value = settings.poll_interval_sec?.[0] ?? 20;
    document.getElementById("set-poll-max").value = settings.poll_interval_sec?.[1] ?? 45;
    document.getElementById("set-jit-min").value = settings.action_jitter_sec?.[0] ?? 2;
    document.getElementById("set-jit-max").value = settings.action_jitter_sec?.[1] ?? 6;
    document.getElementById("set-program").value = settings.program_header || "";
    document.getElementById("set-follow-first").checked = !!settings.prefer_follow_first;
    document.getElementById("set-headless").checked = !!settings.headless;
  } catch (err) {
    toast(err.message, "err");
  }
}

async function startWorker(dryRun) {
  try {
    const res = await apiFetch("/api/worker/start", { method: "POST", body: JSON.stringify({ dry_run: dryRun }) });
    updateWorkerControls(res.worker);
    toast(`Worker démarré (${dryRun ? "dry-run" : "production"}).`);
  } catch (err) {
    toast(err.message, "err");
  }
}

async function stopWorker() {
  try {
    const res = await apiFetch("/api/worker/stop", { method: "POST" });
    updateWorkerControls(res.worker);
    toast("Arrêt du worker demandé.");
  } catch (err) {
    toast(err.message, "err");
  }
}

async function runWorkerOnce(dryRun) {
  toast(`Exécution d'un cycle ${dryRun ? "dry-run" : "réel"} en cours...`);
  try {
    const res = await apiFetch("/api/worker/once", { method: "POST", body: JSON.stringify({ dry_run: dryRun }) });
    toast(`Cycle terminé : ${res.reported} ordre(s) rapporté(s).`);
    loadDashboard();
  } catch (err) {
    toast(err.message, "err");
  }
}

function bindEvents() {
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.addEventListener("click", () => switchTab(b.dataset.tab));
  });
  document.querySelectorAll("[data-goto]").forEach((b) => {
    b.addEventListener("click", () => switchTab(b.dataset.goto));
  });
  document.getElementById("mobile-menu-btn").addEventListener("click", () => {
    document.getElementById("sidebar").classList.toggle("open");
  });
  document.getElementById("btn-global-refresh").addEventListener("click", () => switchTab(state.tab));
  document.getElementById("modal-close").addEventListener("click", closeModal);
  document.getElementById("modal-backdrop").addEventListener("click", (e) => {
    if (e.target.id === "modal-backdrop") closeModal();
  });

  // Dashboard & Worker buttons
  document.getElementById("dash-btn-start").onclick = () => startWorker(false);
  document.getElementById("dash-btn-stop").onclick = stopWorker;
  document.getElementById("dash-btn-once").onclick = () => runWorkerOnce(false);
  document.getElementById("dash-btn-dry").onclick = () => runWorkerOnce(true);

  document.getElementById("wk-btn-start").onclick = () => startWorker(false);
  document.getElementById("wk-btn-start-dry").onclick = () => startWorker(true);
  document.getElementById("wk-btn-stop").onclick = stopWorker;
  document.getElementById("wk-btn-once").onclick = () => runWorkerOnce(false);
  document.getElementById("wk-btn-dry").onclick = () => runWorkerOnce(true);
  document.getElementById("btn-run-doctor").onclick = runDoctor;
  document.getElementById("btn-clear-log-view").onclick = () => {
    document.getElementById("live-logs").innerHTML = "";
  };

  // Accounts form & actions
  document.getElementById("form-add-account").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const res = await apiFetch("/api/accounts", {
        method: "POST",
        body: JSON.stringify({
          username: document.getElementById("acc-username").value,
          country: document.getElementById("acc-country").value || null,
          proxy: document.getElementById("acc-proxy").value || null,
          enabled: true,
          sync_remote: document.getElementById("acc-sync-remote").checked,
        }),
      });
      if (res.sync_error) toast(`Compte ajouté localement, erreur sync API: ${res.sync_error}`, "err");
      else toast(`Compte @${res.account.username} ajouté et synchronisé.`);
      document.getElementById("acc-username").value = "";
      document.getElementById("acc-proxy").value = "";
      loadAccounts();
    } catch (err) {
      toast(err.message, "err");
    }
  };

  document.getElementById("btn-sync-all").onclick = async () => {
    try {
      const res = await apiFetch("/api/accounts/sync", { method: "POST" });
      const r = res.result || {};
      toast(`Sync OK (ajoutés=${r.added || 0}, déjà liés=${r.already_yours || 0}, file=${r.check_queued || 0}).`);
      loadAccounts();
    } catch (err) {
      toast(err.message, "err");
    }
  };

  document.getElementById("accounts-search").addEventListener("input", renderAccountsList);

  document.getElementById("accounts-list").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-acc-action]");
    if (!btn) return;
    const action = btn.dataset.accAction;
    const user = btn.dataset.user;
    const acc = state.accounts.find((x) => x.username === user);
    if (!acc) return;

    if (action === "session") openSessionModal(user);
    if (action === "edit") openEditAccountModal(acc);
    if (action === "unlink") openUnlinkModal(user);
    if (action === "toggle") {
      try {
        await apiFetch(`/api/accounts/${encodeURIComponent(user)}`, {
          method: "PATCH",
          body: JSON.stringify({ enabled: btn.dataset.enabled !== "true" }),
        });
        toast(`Statut local de @${user} mis à jour.`);
        loadAccounts();
      } catch (err) {
        toast(err.message, "err");
      }
    }
    if (action === "confirm") {
      btn.disabled = true;
      toast(`Confirmation en cours pour @${user}...`);
      try {
        await apiFetch(`/api/accounts/${encodeURIComponent(user)}/confirm`, { method: "POST" });
        toast(`Confirmation traitée pour @${user}.`);
        loadAccounts();
      } catch (err) {
        toast(err.message, "err");
      } finally {
        btn.disabled = false;
      }
    }
  });

  // Stats filters
  ["filter-account", "filter-action", "filter-status"].forEach((id) => {
    document.getElementById(id).addEventListener("change", loadStats);
  });

  // Keys & Settings
  document.getElementById("btn-toggle-token").onclick = () => {
    const inp = document.getElementById("key-token");
    const btn = document.getElementById("btn-toggle-token");
    const show = inp.type === "password";
    inp.type = show ? "text" : "password";
    btn.textContent = show ? "Masquer" : "Afficher";
  };

  document.getElementById("form-add-key").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const res = await apiFetch("/api/keys", {
        method: "POST",
        body: JSON.stringify({
          label: document.getElementById("key-label").value,
          token: document.getElementById("key-token").value,
        }),
      });
      toast(`Clé '${res.key.label}' ajoutée et activée.`);
      document.getElementById("key-label").value = "";
      document.getElementById("key-token").value = "";
      renderKeys(res);
      loadDashboard();
    } catch (err) {
      toast(err.message, "err");
    }
  };

  document.getElementById("keys-list").addEventListener("click", async (e) => {
    const sel = e.target.closest("[data-key-select]");
    const del = e.target.closest("[data-key-delete]");
    if (sel) {
      try {
        const res = await apiFetch(`/api/keys/${encodeURIComponent(sel.dataset.keySelect)}/select`, { method: "POST" });
        toast(`Clé '${res.key.label}' activée.`);
        renderKeys(res);
        loadDashboard();
      } catch (err) {
        toast(err.message, "err");
      }
    }
    if (del) {
      try {
        const res = await apiFetch(`/api/keys/${encodeURIComponent(del.dataset.keyDelete)}`, { method: "DELETE" });
        toast("Clé supprimée.");
        renderKeys(res);
        loadDashboard();
      } catch (err) {
        toast(err.message, "err");
      }
    }
  });

  document.getElementById("form-settings").onsubmit = async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/api/settings", {
        method: "PUT",
        body: JSON.stringify({
          batch_size: Number(document.getElementById("set-batch").value),
          ttl_safety_sec: Number(document.getElementById("set-ttl").value),
          poll_interval_sec: [
            Number(document.getElementById("set-poll-min").value),
            Number(document.getElementById("set-poll-max").value),
          ],
          action_jitter_sec: [
            Number(document.getElementById("set-jit-min").value),
            Number(document.getElementById("set-jit-max").value),
          ],
          program_header: document.getElementById("set-program").value.trim(),
          prefer_follow_first: document.getElementById("set-follow-first").checked,
          headless: document.getElementById("set-headless").checked,
        }),
      });
      toast("Paramètres sauvegardés dans accounts.json.");
    } catch (err) {
      toast(err.message, "err");
    }
  };
}

document.addEventListener("DOMContentLoaded", () => {
  bindEvents();
  loadDashboard();
  setInterval(() => {
    if (state.tab === "worker" || state.tab === "dashboard") {
      loadWorkerStatus();
    }
  }, 6000);
});
