const TZ = "America/Guayaquil";

function fmtTime(ts) {
  if (!ts) return "";
  const d = typeof ts === "number" ? new Date(ts * 1000) : new Date(ts);
  return d.toLocaleString("es-EC", { timeZone: TZ, dateStyle: "short", timeStyle: "short" }) + " (Guayaquil)";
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
  if (item.owner_reference_line) {
    return `${pocket}\n${item.owner_reference_line}`;
  }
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

async function loadPending() {
  const list = document.getElementById("list-pending");
  const empty = document.getElementById("empty-pending");
  const status = document.getElementById("status");
  list.innerHTML = "";
  try {
    const r = await fetch("/api/owner-ops/pending");
    const data = await r.json();
    let items = (data.pending || []).filter((x) =>
      ["pending", "awaiting_owner_decision"].includes(String(x.status || ""))
    );
    if (!items.length && data.error) {
      status.textContent = "API pendientes: " + data.error;
    }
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
      card.className = "card";
      const provider = item.provider || "?";
      const alias = item.human_task_id || "";
      const pocket = formatPocket(item);
      const subtitle = item.human_task_id || item.correlation_id || "";
      card.innerHTML = `
        <div class="provider">${provider}<span class="badge pend">pendiente</span></div>
        <div class="tid" style="font-size:0.95rem;line-height:1.35">${pocket}</div>
        <div class="msg" style="font-size:0.78rem;color:var(--muted);margin-top:0.35rem">${subtitle}</div>
        <div class="when" style="margin-top:0.25rem">Correlación corta = misma que ChatGPT debe citar</div>
        <div class="msg">${(item.title || item.objective || "Autorizar ejecución IDE").toString().slice(0, 280)}</div>
        <div class="when">${fmtTime(item.created_at)}</div>
        <div class="row">
          <a class="btn approve" href="${links.approve}">Aprobar</a>
          <a class="btn cancel" href="${links.cancel}">Cancelar</a>
        </div>
      `;
      list.appendChild(card);
    }
    status.textContent = `Pendientes: ${items.length} · ${fmtTime(Date.now() / 1000)}`;
    if (!items.length) {
      try {
        const ar = await fetch("/api/owner-ops/active");
        const ad = await ar.json();
        const act = (ad.active || []).filter((x) =>
          String(x.assignee || "").toLowerCase() === "antigravity"
        );
        if (act.length) {
          activeHint.style.display = "block";
          activeHint.innerHTML = `
            <div class="provider">Antigravity <span class="badge ok">en curso</span></div>
            <div class="msg">No hay nada pendiente de aprobar: ya autorizaste. Hay <strong>${act.length}</strong> orden(es) Antigravity esperando ejecución — mira la pestaña <strong>En curso</strong>.</div>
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

function renderHistoryItem(row) {
  const card = document.createElement("div");
  card.className = "card";
  let badge = "";
  if (row.kind === "auth_request") {
    const st = row.status || "pending";
    badge = `<span class="badge ${st === "pending" ? "pend" : st === "approved" ? "ok" : "bad"}">${st}</span>`;
  } else if (row.kind === "decision") {
    badge = `<span class="badge ${row.ok ? "ok" : "bad"}">${row.decision || "decision"}</span>`;
  } else if (row.kind === "lifecycle") {
    badge = `<span class="badge ok">${row.event || "evento"}</span>`;
  }
  const title = row.title || row.human_task_id || row.task_id || row.message || "Notificación";
  const body = row.message || row.title || "";
  card.innerHTML = `
    <div class="provider">${row.provider || "InnerOS"} ${badge}</div>
    <div class="tid">${title}</div>
    ${body && body !== title ? `<div class="msg">${body.slice(0, 400)}</div>` : ""}
    <div class="when">${fmtTime(row.created_at || row.time)}</div>
  `;
  return card;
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
      const card = document.createElement("div");
      card.className = "card";
      const provider = String(item.assignee || "?").toUpperCase();
      const st = item.status || "?";
      const pocket = formatPocket(item);
      card.innerHTML = `
        <div class="provider">${provider}<span class="badge ok">${st}</span></div>
        <div class="tid" style="font-size:0.95rem">${pocket}</div>
        <div class="msg" style="font-size:0.78rem;color:var(--muted)">${item.human_task_id || item.correlation_id || ""}</div>
        <div class="msg" style="margin-top:0.35rem">${(item.title || "").slice(0, 220)}</div>
        <div class="when">Desde: ${item.from_agent || "?"} · ${fmtTime(item.updated_at || item.created_at)}</div>
      `;
      list.appendChild(card);
    }
  } catch (e) {
    empty.style.display = "block";
    empty.textContent = "No se pudo cargar en curso: " + e.message;
  }
}

async function loadHistory() {
  const list = document.getElementById("list-history");
  const empty = document.getElementById("empty-history");
  list.innerHTML = "";
  try {
    const r = await fetch("/api/owner-ops/history?limit=50");
    const data = await r.json();
    const mongo = (data.items || []).filter(
      (r) => !(r.kind === "auth_request" && String(r.status || "") === "pending")
    );
    const ntfy = (data.ntfy_cache || []).map((m) => ({
      kind: "ntfy",
      title: m.title || m.topic,
      message: m.message,
      created_at: m.time,
      provider: "ntfy",
    }));
    const merged = [...mongo, ...ntfy].sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
    const seen = new Set();
    const unique = [];
    for (const row of merged) {
      const key = `${row.kind}|${row.task_id || ""}|${row.created_at}|${(row.message || "").slice(0, 40)}`;
      if (seen.has(key)) continue;
      seen.add(key);
      unique.push(row);
    }
    empty.style.display = unique.length ? "none" : "block";
    unique.slice(0, 60).forEach((row) => list.appendChild(renderHistoryItem(row)));
  } catch (e) {
    empty.style.display = "block";
    empty.textContent = "No se pudo cargar historial: " + e.message;
  }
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
  const text = (textEl && textEl.value || "").trim();
  if (!text || text.length < 8) {
    result.textContent = "Escribe al menos una frase (8+ caracteres).";
    return;
  }
  const key = (keyEl && keyEl.value || "").trim();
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
      result.textContent = `Creada: ${d.create.task_id} → pestaña Pendientes si pide autorización.`;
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
  await loadHistory();
  const reqPanel = document.getElementById("panel-request");
  if (reqPanel && reqPanel.classList.contains("on")) await loadNlConfig();
  scheduleRefresh();
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refreshAll();
});

refreshAll();

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/owner-ops/static/sw.js").catch(() => {});
}