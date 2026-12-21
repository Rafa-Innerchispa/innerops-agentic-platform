const TZ = "America/Guayaquil";

function fmtTime(ts) {
  if (!ts) return "";
  const d = typeof ts === "number" ? new Date(ts * 1000) : new Date(ts);
  return d.toLocaleString("es-EC", { timeZone: TZ, dateStyle: "short", timeStyle: "short" }) + " (Guayaquil)";
}

function taskShortId(tid) {
  const t = String(tid || "");
  if (!t) return "?";
  const suf = t.replace(/^ops_/, "").slice(-4);
  return t.length > 16 ? `…${suf}` : t;
}

function statusBadge(status) {
  const st = String(status || "?").toLowerCase();
  let cls = "";
  if (["failed", "cancelled", "canceled", "blocked"].includes(st)) cls = "bad";
  else if (["completed", "done"].includes(st)) cls = "ok";
  else if (["pending", "awaiting_owner_decision"].includes(st)) cls = "pend";
  else cls = "";
  return `<span class="badge ${cls}">${st}</span>`;
}

function formatPocket(item) {
  const msg = item.source_message_id || "";
  const ops = item.task_id || "";
  if (msg && ops) return `${msg} ↔ ${ops}`;
  return ops || msg || "?";
}

function formatOwnerRef(item) {
  if (item.owner_pocket_line) return item.owner_pocket_line;
  const pocket = formatPocket(item);
  if (item.owner_reference_line) return `${pocket}\n${item.owner_reference_line}`;
  const parts = [];
  if (item.human_task_id) parts.push(item.human_task_id);
  if (item.correlation_id && item.correlation_id !== item.task_id) parts.push(item.correlation_id);
  if (item.source_message_id) parts.push(item.source_message_id);
  if (item.task_id) parts.push(item.task_id);
  return `${pocket}\n${parts.join(" · ") || "?"}`;
}

function switchTab(name) {
  document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("on", p.id === `panel-${name}`));
  if (name === "request") loadNlConfig();
  scheduleRefresh();
  refreshAll();
}

document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));

function bindOpenTask(card, taskId, { stopSelector } = {}) {
  const tid = String(taskId || "").trim();
  if (!tid) return;
  card.classList.add("clickable");
  card.addEventListener("click", (ev) => {
    if (stopSelector && ev.target.closest(stopSelector)) return;
    if (ev.target.closest("a.btn")) return;
    openTaskModal(tid);
  });
}

function renderCompactTaskCard(item, opts = {}) {
  const card = document.createElement("div");
  card.className = "card";
  const tid = item.task_id || "";
  const provider = String(item.assignee || item.provider || item.preferred_provider || "OPS").toUpperCase();
  const title = (item.title || item.objective || "Sin título").toString().slice(0, 220);
  const corr = item.correlation_id || item.human_task_id || "";
  card.innerHTML = `
    <div class="provider">${provider} ${statusBadge(item.status)}</div>
    <div class="tid"><span class="short-id">${taskShortId(tid)}</span></div>
    <div class="msg" style="font-size:0.78rem;color:var(--muted)">${esc(corr)}</div>
    <div class="msg" style="margin-top:0.35rem;font-size:0.85rem">${esc(title)}</div>
    <div class="when">${fmtTime(item.updated_at || item.created_at)}</div>
    <div class="open-hint">Toca para ver ficha completa →</div>
  `;
  bindOpenTask(card, tid, opts);
  return card;
}

const modalBack = document.getElementById("task-modal-back");
const modalBody = document.getElementById("task-modal-body");
const modalClose = document.getElementById("task-modal-close");

function closeTaskModal() {
  if (modalBack) modalBack.classList.remove("open");
  const u = new URL(window.location.href);
  u.searchParams.delete("task_id");
  window.history.replaceState({}, "", u.pathname + u.search);
}

if (modalClose) modalClose.addEventListener("click", closeTaskModal);
if (modalBack) {
  modalBack.addEventListener("click", (e) => {
    if (e.target === modalBack) closeTaskModal();
  });
}

function esc(s) {
  return String(s || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

async function openTaskModal(taskId) {
  const tid = String(taskId || "").trim();
  if (!tid || !modalBack || !modalBody) return;
  modalBack.classList.add("open");
  modalBody.innerHTML = `<p class="hint">Cargando ${esc(tid)}…</p>`;
  const u = new URL(window.location.href);
  u.searchParams.set("task_id", tid);
  window.history.replaceState({}, "", u.pathname + "?" + u.searchParams.toString());

  try {
    const r = await fetch(`/api/owner-ops/task-bundle?task_id=${encodeURIComponent(tid)}`);
    const b = await r.json();
    if (!b.ok) {
      modalBody.innerHTML = `<div class="banner bad">${esc(b.error || "No encontrada")}</div>`;
      return;
    }
    renderTaskModal(b);
  } catch (e) {
    modalBody.innerHTML = `<div class="banner bad">${esc(e.message)}</div>`;
  }
}

function renderTaskModal(b) {
  const t = b.task || {};
  const d = b.digest || {};
  const retryable = Boolean(b.retryable);
  const timeline = b.timeline || [];
  let tlHtml = "";
  for (const ev of timeline.slice(0, 25)) {
    const who = ev.from || ev.provider || ev.kind || "?";
    const title = ev.title || ev.excerpt || ev.status || "";
    tlHtml += `<div class="tl-item"><div class="tl-who">${esc(who)} · ${esc(ev.kind)}</div><div>${esc(String(title).slice(0, 280))}</div><div class="when">${fmtTime(ev.at)}</div></div>`;
  }
  if (!tlHtml) tlHtml = `<p class="hint">Sin mensajes agrupados aún para esta OPS.</p>`;

  let chain = "";
  if (b.prior_in_chain && b.prior_in_chain.task_id) {
    chain += `<p class="hint">Reintento de: <button type="button" class="close-x" data-open-task="${esc(b.prior_in_chain.task_id)}">${esc(b.prior_in_chain.task_id)}</button></p>`;
  }
  if (b.retry_children && b.retry_children.length) {
    chain += `<p class="hint">Reintentos hijos: ${b.retry_children
      .map((c) => `<button type="button" class="close-x" data-open-task="${esc(c.task_id)}">${esc(taskShortId(c.task_id))} (${esc(c.status)})</button>`)
      .join(" ")}</p>`;
  }

  modalBody.innerHTML = `
    <h2>${esc(t.title || "OPS")}</h2>
    <div>${statusBadge(t.status)} <span class="short-id">${esc(t.task_id)}</span></div>
    <p class="hint" style="margin:0.5rem 0">${esc(b.owner_pocket_line || formatOwnerRef(t))}</p>
    ${chain}
    <div class="msg" style="margin-top:0.65rem;font-size:0.88rem">${esc((t.objective || "").slice(0, 3500))}</div>
    <div class="when">Agente: ${esc(t.assignee || t.preferred_provider)} · nodo ${esc(t.execution_node || "?")} · ${fmtTime(t.updated_at)}</div>
    <div class="msg" style="font-size:0.82rem;margin-top:0.65rem">
      ${d.claim_error ? `<p><strong>claim:</strong> ${esc(d.claim_error)}</p>` : ""}
      ${d.cancel_reason ? `<p><strong>cancel:</strong> ${esc(d.cancel_reason)}</p>` : ""}
      ${d.admission_normalized ? `<p><strong>admisión:</strong> ${esc(d.admission_normalized)}</p>` : ""}
      ${d.commit_sha ? `<p><strong>commit:</strong> ${esc(d.commit_sha)}</p>` : ""}
      ${d.notes_excerpt ? `<p><strong>notas:</strong> ${esc(d.notes_excerpt.slice(0, 800))}</p>` : ""}
    </div>
    <h2 style="margin-top:1rem;font-size:0.95rem">Línea de tiempo (esta OPS)</h2>
    ${tlHtml}
    <div id="retry-banner"></div>
    <div class="row" style="margin-top:0.75rem">
      ${retryable ? `<button type="button" class="btn approve" id="modal-retry-btn">Relanzar OPS</button>` : ""}
      <button type="button" class="btn" id="modal-copy-id">Copiar id</button>
    </div>
  `;

  modalBody.querySelectorAll("[data-open-task]").forEach((btn) => {
    btn.addEventListener("click", () => openTaskModal(btn.getAttribute("data-open-task")));
  });
  const copyBtn = document.getElementById("modal-copy-id");
  if (copyBtn) {
    copyBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(t.task_id);
        copyBtn.textContent = "Copiado";
      } catch (_) {
        copyBtn.textContent = t.task_id;
      }
    });
  }
  const retryBtn = document.getElementById("modal-retry-btn");
  if (retryBtn) {
    retryBtn.addEventListener("click", () => doRetryOps(t.task_id, retryBtn));
  }
}

async function doRetryOps(taskId, btn) {
  const tid = String(taskId || "").trim();
  if (!tid) return;
  if (!confirm(`¿Relanzar ${tid}?\nSe crea una OPS nueva y debe aparecer en Pendientes.`)) return;
  const banner = document.getElementById("retry-banner");
  if (btn) btn.disabled = true;
  if (banner) banner.innerHTML = `<p class="hint">Creando reintento…</p>`;
  try {
    const r = await fetch("/api/owner-ops/retry", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task_id: tid, reason: "owner_pwa_retry" }),
    });
    const d = await r.json();
    if (!d.ok) {
      const msg = d.error === "already_superseded" ? `Ya existe reintento: ${d.superseded_by}` : d.error || JSON.stringify(d);
      if (banner) banner.innerHTML = `<div class="banner bad">${esc(msg)}</div>`;
      if (d.superseded_by) {
        const open = document.createElement("button");
        open.type = "button";
        open.className = "btn approve";
        open.textContent = "Abrir OPS nueva";
        open.style.marginTop = "0.5rem";
        open.addEventListener("click", () => openTaskModal(d.superseded_by));
        banner.appendChild(open);
      }
      if (btn) btn.disabled = false;
      return;
    }
    const newId = d.task_id;
    if (banner) {
      banner.innerHTML = `<div class="banner ok">${esc(d.owner_say_to_user_es || `Nueva OPS: ${newId}`)}</div>`;
    }
    await loadPending();
    await loadTasksList();
    const row = document.createElement("div");
    row.className = "row";
    row.innerHTML = `
      <button type="button" class="btn approve" id="go-pending">Ir a Pendientes</button>
      <button type="button" class="btn" id="open-new">Ver ${esc(taskShortId(newId))}</button>
    `;
    banner.appendChild(row);
    document.getElementById("go-pending").addEventListener("click", () => {
      closeTaskModal();
      switchTab("pending");
    });
    document.getElementById("open-new").addEventListener("click", () => openTaskModal(newId));
  } catch (e) {
    if (banner) banner.innerHTML = `<div class="banner bad">${esc(e.message)}</div>`;
    if (btn) btn.disabled = false;
  }
}

async function loadPending() {
  const list = document.getElementById("list-pending");
  const empty = document.getElementById("empty-pending");
  const status = document.getElementById("status");
  list.innerHTML = "";
  try {
    const r = await fetch("/api/owner-ops/pending");
    const data = await r.json();
    const items = (data.pending || []).filter((x) =>
      ["pending", "awaiting_owner_decision"].includes(String(x.status || ""))
    );
    if (!items.length && data.error) status.textContent = "API pendientes: " + data.error;
    empty.style.display = items.length ? "none" : "block";
    let activeHint = document.getElementById("pending-active-hint");
    if (!activeHint) {
      activeHint = document.createElement("div");
      activeHint.id = "pending-active-hint";
      activeHint.className = "card";
      activeHint.style.display = "none";
      activeHint.style.borderColor = "#0284c7";
      list.parentElement.insertBefore(activeHint, list);
    }
    activeHint.style.display = "none";
    for (const item of items) {
      const tid = item.task_id || item._id;
      const nonce = item.nonce;
      if (!nonce) continue;
      const links = await fetch(
        `/api/owner-ops/sign-links?task_id=${encodeURIComponent(tid)}&nonce=${encodeURIComponent(nonce)}`
      ).then((x) => x.json());
      const card = document.createElement("div");
      card.className = "card clickable";
      const provider = item.provider || "?";
      const pocket = formatPocket(item);
      const subtitle = item.human_task_id || item.correlation_id || "";
      card.innerHTML = `
        <div class="provider">${provider}<span class="badge pend">pendiente</span></div>
        <div class="tid" style="font-size:0.95rem;line-height:1.35"><span class="short-id">${taskShortId(tid)}</span> · ${pocket}</div>
        <div class="msg" style="font-size:0.78rem;color:var(--muted);margin-top:0.35rem">${subtitle}</div>
        <div class="msg">${(item.title || item.objective || "Autorizar ejecución IDE").toString().slice(0, 280)}</div>
        <div class="when">${fmtTime(item.created_at)}</div>
        <div class="open-hint">Toca la tarjeta (fuera de botones) para ficha · o aprueba abajo</div>
        <div class="row">
          <a class="btn approve" href="${links.approve}">Aprobar</a>
          <a class="btn cancel" href="${links.cancel}">Cancelar</a>
        </div>
      `;
      bindOpenTask(card, tid, { stopSelector: ".row" });
      list.appendChild(card);
    }
    status.textContent = `Pendientes: ${items.length} · ${fmtTime(Date.now() / 1000)}`;
    if (!items.length) {
      try {
        const ar = await fetch("/api/owner-ops/active");
        const ad = await ar.json();
        const act = (ad.active || []).filter((x) => String(x.assignee || "").toLowerCase() === "antigravity");
        if (act.length) {
          activeHint.style.display = "block";
          activeHint.innerHTML = `
            <div class="provider">Antigravity <span class="badge ok">en curso</span></div>
            <div class="msg">No hay nada pendiente de aprobar. Mira <strong>En curso</strong> o busca en <strong>Tareas</strong>.</div>
            <div class="row"><a class="btn approve" href="#" onclick="switchTab('active');return false;">Ver En curso</a></div>
          `;
        }
      } catch (_) {
        /* ignore */
      }
    }
  } catch (e) {
    status.textContent = "Error: " + e.message;
  }
}

async function loadActive() {
  const list = document.getElementById("list-active");
  const empty = document.getElementById("empty-active");
  if (!list) return;
  list.innerHTML = "";
  try {
    const r = await fetch("/api/owner-ops/active");
    const data = await r.json();
    const items = data.active || [];
    empty.style.display = items.length ? "none" : "block";
    for (const item of items) {
      list.appendChild(renderCompactTaskCard(item));
    }
  } catch (e) {
    empty.style.display = "block";
    empty.textContent = "No se pudo cargar en curso: " + e.message;
  }
}

async function loadTasksList(query) {
  const list = document.getElementById("list-tasks");
  const empty = document.getElementById("empty-tasks");
  if (!list) return;
  list.innerHTML = "";
  const q = (query || "").trim();
  try {
    let tasks = [];
    if (q.length >= 3) {
      const r = await fetch(`/api/owner-ops/search?q=${encodeURIComponent(q)}&limit=25`);
      const data = await r.json();
      if (!data.ok && data.error === "query_too_short") {
        empty.style.display = "block";
        empty.textContent = "Escribe al menos 3 caracteres (ej. fe48).";
        return;
      }
      tasks = data.tasks || [];
    } else {
      const r = await fetch("/api/owner-ops/tasks-recent?limit=35");
      const data = await r.json();
      tasks = data.tasks || [];
    }
    empty.style.display = tasks.length ? "none" : "block";
    empty.textContent = q ? "Sin coincidencias para: " + q : "No hay OPS recientes.";
    for (const item of tasks) {
      list.appendChild(renderCompactTaskCard(item));
    }
  } catch (e) {
    empty.style.display = "block";
    empty.textContent = "Error: " + e.message;
  }
}

async function loadActivity() {
  const list = document.getElementById("list-activity");
  if (!list) return;
  list.innerHTML = "";
  try {
    const r = await fetch("/api/owner-ops/history?limit=40");
    const data = await r.json();
    const mongo = (data.items || []).filter(
      (row) => !(row.kind === "auth_request" && String(row.status || "") === "pending")
    );
    const ntfy = (data.ntfy_cache || []).map((m) => ({
      kind: "ntfy",
      title: m.title || m.topic,
      message: m.message,
      created_at: m.time,
      provider: "ntfy",
      task_id: (m.message && m.message.match(/ops_[a-f0-9]+/i) || [])[0] || "",
    }));
    const merged = [...mongo, ...ntfy].sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
    merged.slice(0, 35).forEach((row) => {
      const card = document.createElement("div");
      card.className = "card" + (row.task_id ? " clickable" : "");
      const tid = row.task_id || "";
      card.innerHTML = `
        <div class="provider">${row.provider || row.kind || "?"} ${row.status ? statusBadge(row.status) : ""}</div>
        <div class="tid">${esc((row.title || row.human_task_id || tid || "evento").toString().slice(0, 120))}</div>
        ${tid ? `<div class="short-id">${esc(tid)}</div>` : ""}
        ${row.message && row.message !== row.title ? `<div class="msg">${esc(String(row.message).slice(0, 200))}</div>` : ""}
        <div class="when">${fmtTime(row.created_at || row.time)}</div>
      `;
      if (tid) bindOpenTask(card, tid);
      list.appendChild(card);
    });
  } catch (e) {
    list.innerHTML = `<p class="hint">${esc(e.message)}</p>`;
  }
}

const searchInput = document.getElementById("task-search");
const searchBtn = document.getElementById("task-search-btn");
function runTaskSearch() {
  loadTasksList(searchInput ? searchInput.value : "");
}
if (searchBtn) searchBtn.addEventListener("click", runTaskSearch);
if (searchInput) {
  searchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") runTaskSearch();
  });
}

const pwaUrl = document.getElementById("pwa-url");
if (pwaUrl) {
  fetch("/health")
    .then((r) => r.json())
    .then((d) => {
      pwaUrl.textContent = (d.public || window.location.origin) + "/owner-ops/";
    })
    .catch(() => {
      pwaUrl.textContent = window.location.origin + "/owner-ops/";
    });
}

let refreshTimer = null;

function scheduleRefresh() {
  if (refreshTimer) clearInterval(refreshTimer);
  const pendingTab = document.getElementById("panel-pending");
  const active = pendingTab && pendingTab.classList.contains("on");
  const ms = document.hidden ? 25000 : active ? 4000 : 12000;
  refreshTimer = setInterval(refreshAll, ms);
}

const LS_OWNER_KEY = "inneros_owner_pwa_create_key";

async function loadNlConfig() {
  const hint = document.getElementById("nl-hint");
  const keyInput = document.getElementById("nl-key");
  if (!hint) return;
  try {
    const r = await fetch("/api/owner-ops/nl-create-config");
    const d = await r.json();
    hint.textContent = d.hint || "";
    if (keyInput && !keyInput.value) {
      const saved = localStorage.getItem(LS_OWNER_KEY);
      if (saved) keyInput.value = saved;
    }
  } catch (e) {
    hint.textContent = "No se pudo leer configuración: " + e.message;
  }
}

async function submitNlRequest() {
  const textEl = document.getElementById("nl-text");
  const nodeEl = document.getElementById("nl-node");
  const assigneeEl = document.getElementById("nl-assignee");
  const keyEl = document.getElementById("nl-key");
  const result = document.getElementById("nl-result");
  const text = ((textEl && textEl.value) || "").trim();
  if (!text || text.length < 8) {
    result.textContent = "Escribe al menos una frase (8+ caracteres).";
    return;
  }
  const key = ((keyEl && keyEl.value) || "").trim();
  if (key) localStorage.setItem(LS_OWNER_KEY, key);
  result.textContent = "Enviando…";
  try {
    const body = { text };
    if (nodeEl && nodeEl.value) body.execution_node = nodeEl.value;
    if (assigneeEl && assigneeEl.value) body.assignee = assigneeEl.value;
    const headers = { "Content-Type": "application/json" };
    if (key) headers["X-InnerOS-Owner-Key"] = key;
    const r = await fetch("/api/owner-ops/nl-create", { method: "POST", headers, body: JSON.stringify(body) });
    const d = await r.json();
    if (d.ok && d.create && d.create.task_id) {
      result.textContent = `Creada: ${d.create.task_id} → Pendientes si pide autorización.`;
      if (textEl) textEl.value = "";
      switchTab("pending");
    } else {
      result.textContent = (d.create && d.create.error) || d.error || d.hint || JSON.stringify(d);
    }
  } catch (e) {
    result.textContent = "Error: " + e.message;
  }
}

const nlSubmit = document.getElementById("nl-submit");
if (nlSubmit) nlSubmit.addEventListener("click", submitNlRequest);

async function refreshAll() {
  await loadPending();
  await loadActive();
  const tasksPanel = document.getElementById("panel-tasks");
  if (tasksPanel && tasksPanel.classList.contains("on")) {
    await loadTasksList(searchInput ? searchInput.value : "");
    await loadActivity();
  }
  const reqPanel = document.getElementById("panel-request");
  if (reqPanel && reqPanel.classList.contains("on")) await loadNlConfig();
  scheduleRefresh();
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refreshAll();
});

refreshAll();

const deepTask = new URLSearchParams(window.location.search).get("task_id");
if (deepTask) {
  switchTab("tasks");
  openTaskModal(deepTask);
}

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/owner-ops/static/sw.js").catch(() => {});
}