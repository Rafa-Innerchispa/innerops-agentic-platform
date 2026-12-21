/* InnerOS Control Center UI — Safe DOM Rendering (textContent only).
 * Tokens stay strictly in closure memory; never persisted to URL or browser storage.
 */
(function () {
  'use strict';

  var memToken = '';
  var mode = 'live';

  function $(id) { return document.getElementById(id); }

  function clear(el) {
    while (el && el.firstChild) el.removeChild(el.firstChild);
  }

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = String(text);
    return n;
  }

  function badgeClass(prov) {
    var p = String(prov || 'OFFLINE').toUpperCase();
    if (p === 'LIVE' || p === 'APPROVED' || p === 'READY') return 'badge badge-live';
    if (p === 'STALE' || p === 'PENDING_APPROVAL') return 'badge badge-stale';
    if (p === 'DEMO') return 'badge badge-demo';
    return 'badge badge-offline';
  }

  function setBadge(id, prov) {
    var n = $(id);
    if (!n) return;
    var label = String(prov || 'OFFLINE').toUpperCase();
    n.className = badgeClass(label);
    n.textContent = label;
  }

  function setBanner(kind, text) {
    var b = $('cc-banner');
    if (!b) return;
    b.className = 'banner' + (kind ? ' show ' + kind : '');
    b.textContent = text || '';
  }

  function authHeaders() {
    var t = (memToken || '').trim();
    return t ? { 'X-InnerOS-Token': t } : {};
  }

  async function apiGet(path) {
    var res = await fetch(path, {
      headers: authHeaders(),
      credentials: 'same-origin',
      cache: 'no-store'
    });
    var data = null;
    try { data = await res.json(); } catch (_) { data = null; }
    return { ok: res.ok, status: res.status, data: data };
  }

  var DEMO_PAYLOAD = {
    provenance: 'DEMO',
    role: 'owner',
    tenant_id: 'demo-tenant',
    nodes: [
      {
        node_id: 'intel',
        label: 'Primary Control Node (Demo)',
        hostname: 'node-primary-demo',
        role: 'control_plane_&_studio',
        provenance: 'DEMO',
        observed_at: '2026-12-01T00:00:00Z',
        cpu: { cores: 8, load_1m: 1.12 },
        ram: { used_gb: 10.2, total_gb: 31.0, percent: 32.9 },
        disk: { used_gb: 420.0, total_gb: 877.0, percent: 47.9 },
        gpu: { available: true, name: 'Demo Workstation GPU 12GB', vram_used_gb: 0.9, vram_total_gb: 12.0, vram_percent: 7.5, temperature_c: 44 },
        services_summary: '7/7 demo healthy',
        services: [
          { id: 'portal', name: 'Control Center API', ok: true, http_status: 200, provenance: 'DEMO' },
          { id: 'oauth', name: 'Unified SSO OAuth', ok: true, http_status: 200, provenance: 'DEMO' },
          { id: 'mcp_router', name: 'MCP Router Gateway', ok: true, http_status: 200, provenance: 'DEMO' }
        ]
      },
      {
        node_id: 'amd',
        label: 'AI Compute Node (Demo)',
        hostname: 'node-compute-demo',
        role: 'llm_single_writer_&_compute',
        provenance: 'DEMO',
        observed_at: '2026-12-01T00:00:00Z',
        cpu: { cores: 16, load_1m: 0.84 },
        ram: { used_gb: 18.4, total_gb: 30.0, percent: 61.3 },
        disk: { used_gb: 310.0, total_gb: 466.0, percent: 66.5 },
        gpu: { available: true, name: 'Demo AI Compute GPU 32GB', vram_used_gb: 25.8, vram_total_gb: 32.0, vram_percent: 80.6, temperature_c: 36 },
        vllm_models: ['Qwen3-Coder-30B-Instruct-AWQ (Demo)'],
        services_summary: '5/5 demo healthy',
        services: [
          { id: 'vllm_qwen', name: 'vLLM Local Coder 30B', ok: true, http_status: 200, provenance: 'DEMO' },
          { id: 'mcp_amd', name: 'Compute Node MCP', ok: true, http_status: 200, provenance: 'DEMO' },
          { id: 'ghostbridge', name: 'Private Telemetry Bridge', ok: true, http_status: 200, provenance: 'DEMO' }
        ]
      }
    ],
    studio: {
      provenance: 'DEMO',
      privacy_policy: 'Demo mode: synthetic metadata only; private voice samples are never exposed.',
      voice_models: [
        { id: 'xtts:demo', name: 'Coqui XTTS-v2 (Demo Profile)', hardware: 'GPU CUDA', status: 'ready' },
        { id: 'piper:es', name: 'Piper Neural TTS', hardware: 'CPU ONNX', status: 'ready' }
      ],
      asr_models: [{ id: 'whisper:asr', name: 'Whisper ASR', hardware: 'Local Docker', status: 'ready' }],
      video_models: [{ id: 'wav2lip:gan', name: 'Wav2Lip-GAN Face Sync', hardware: 'GPU CUDA', status: 'ready' }]
    },
    mcp: {
      provenance: 'DEMO',
      catalog_version: '2.71.0-demo',
      total_tools: 729,
      router_gateway_ok: true,
      profiles: [
        { id: 'chatgpt_compact', label: 'Compact External Client Profile', tool_count: 25 },
        { id: 'audiovisual_studio', label: 'Audiovisual Studio (XTTS/Piper/Wav2Lip)', tool_count: 8 },
        { id: 'ide_ops', label: 'IDE Operations Profile', tool_count: 24 }
      ]
    },
    ha_backup: { provenance: 'DEMO', mongodb_ok: true, temporal_ok: true, nats_ok: true },
    security: { audit_chain_valid: true, audit_chain_blocks: 3, pending_approvals: 1 },
    approvals: [
      { approval_id: 'cc_appr_demo0001', action: 'recovery.verify_ledger', target: 'homelab.sqlite3', status: 'PENDING_APPROVAL' }
    ],
    audit: [
      { event_type: 'approval.requested', actor: 'demo_operator', role: 'operator', target: 'intel:recovery.verify_ledger', hash: 'a'.repeat(64) }
    ]
  };

  function makeMeter(label, valueText, pct) {
    var wrap = el('div', 'meter-row');
    var top = el('div', 'meter-label');
    top.appendChild(el('span', null, label));
    top.appendChild(el('span', null, valueText));
    var track = el('div', 'meter-track');
    var fill = el('div', 'meter-fill');
    fill.style.width = Math.max(0, Math.min(100, Number(pct) || 0)) + '%';
    track.appendChild(fill);
    wrap.appendChild(top);
    wrap.appendChild(track);
    return wrap;
  }

  function renderOverview(data, approvals, auditEvents) {
    var prov = data.provenance || 'OFFLINE';
    setBadge('global-provenance', prov);
    $('active-role').textContent = 'ROLE: ' + String(data.role || 'guest').toUpperCase();
    var subEl = $('brand-subtitle');
    if (subEl) {
      if (data.hosted_node) {
        subEl.textContent = 'Hosted on: ' + String(data.hosted_node).toUpperCase() + ' (' + (data.hosted_on || 'local') + ') · Dual-Node Active/Standby · Fail-Closed RBAC';
      } else if (prov === 'DEMO') {
        subEl.textContent = 'Sanitized Demo Mode · Dual-Node Active/Standby Preview';
      }
    }

    var nodes = Array.isArray(data.nodes) ? data.nodes : [];
    var liveNodes = nodes.filter(function (n) { return n.provenance === 'LIVE' || n.provenance === 'DEMO'; }).length;
    setBadge('kpi-fleet-badge', prov);
    $('kpi-fleet-val').textContent = liveNodes + ' / ' + nodes.length + ' Nodes';
    $('kpi-fleet-sub').textContent = nodes.map(function (n) { return n.node_id.toUpperCase() + ': ' + n.services_summary; }).join(' · ') || 'No node data';

    var mcp = data.mcp || {};
    setBadge('kpi-mcp-badge', mcp.provenance || prov);
    $('kpi-mcp-val').textContent = (mcp.total_tools || 0) + ' Tools';
    $('kpi-mcp-sub').textContent = 'v' + (mcp.catalog_version || '—') + ' · ' + ((mcp.profiles || []).length) + ' profiles';

    var st = data.studio || {};
    var stCount = (st.voice_models || []).length + (st.asr_models || []).length + (st.video_models || []).length;
    setBadge('kpi-studio-badge', st.provenance || prov);
    $('kpi-studio-val').textContent = stCount + ' Engines';
    $('kpi-studio-sub').textContent = 'XTTS-v2 · Piper · Wav2Lip · Whisper';

    var sec = data.security || {};
    setBadge('kpi-audit-badge', sec.audit_chain_valid ? prov : 'OFFLINE');
    $('kpi-audit-val').textContent = (sec.audit_chain_blocks || 0) + ' Blocks';
    $('kpi-audit-sub').textContent = 'Pending approvals: ' + (sec.pending_approvals || 0);

    // 1. Dual-Node Fleet cards
    var grid = $('nodes-grid');
    clear(grid);
    nodes.forEach(function (n) {
      var card = el('div', 'card');
      var head = el('div', 'card-head');
      var left = el('div');
      left.appendChild(el('div', 'card-title', n.label || n.node_id));
      left.appendChild(el('div', 'card-sub', (n.hostname || 'unknown') + ' · ' + (n.role || '')));
      head.appendChild(left);
      head.appendChild(el('span', badgeClass(n.provenance), n.provenance || 'OFFLINE'));
      card.appendChild(head);

      var cpu = n.cpu || {};
      var ram = n.ram || {};
      var disk = n.disk || {};
      var gpu = n.gpu || {};
      card.appendChild(makeMeter('CPU Load (' + (cpu.cores || 0) + ' cores)', '1m: ' + (cpu.load_1m || 0), cpu.cores ? (cpu.load_1m / cpu.cores) * 100 : 0));
      card.appendChild(makeMeter('RAM', (ram.used_gb || 0) + ' / ' + (ram.total_gb || 0) + ' GiB (' + (ram.percent || 0) + '%)', ram.percent || 0));
      card.appendChild(makeMeter('Disk /', (disk.used_gb || 0) + ' / ' + (disk.total_gb || 0) + ' GB (' + (disk.percent || 0) + '%)', disk.percent || 0));
      if (gpu.available) {
        card.appendChild(makeMeter('GPU · ' + gpu.name, (gpu.vram_used_gb || 0) + ' / ' + (gpu.vram_total_gb || 0) + ' GB · ' + (gpu.temperature_c || 0) + '°C', gpu.vram_percent || 0));
      } else {
        card.appendChild(el('div', 'card-sub', 'GPU: unavailable (' + (gpu.reason || 'not detected') + ')'));
      }
      card.appendChild(el('div', 'card-sub', 'Services: ' + (n.services_summary || '—') + ' · Observed: ' + (n.observed_at || '—')));
      grid.appendChild(card);
    });

    // 2. Services matrix
    var stBody = $('services-tbody');
    clear(stBody);
    nodes.forEach(function (n) {
      (n.services || []).forEach(function (s) {
        var tr = el('tr');
        tr.appendChild(el('td', 'mono', n.node_id.toUpperCase()));
        tr.appendChild(el('td', null, s.name));
        tr.appendChild(el('td', 'mono', s.http_status != null ? 'HTTP ' + s.http_status : 'UNREACHABLE'));
        var tdP = el('td');
        tdP.appendChild(el('span', badgeClass(s.provenance), s.provenance));
        tr.appendChild(tdP);
        stBody.appendChild(tr);
      });
    });

    // 3. Models & vLLM
    var mBody = $('models-tbody');
    clear(mBody);
    nodes.forEach(function (n) {
      (n.vllm_models || []).forEach(function (m) {
        var tr = el('tr');
        tr.appendChild(el('td', 'mono', n.node_id.toUpperCase()));
        tr.appendChild(el('td', 'mono', m));
        tr.appendChild(el('td', null, (n.gpu && n.gpu.name) || 'ROCm vLLM'));
        var tdS = el('td');
        tdS.appendChild(el('span', badgeClass(n.provenance), n.provenance));
        tr.appendChild(tdS);
        mBody.appendChild(tr);
      });
    });
    if (!mBody.firstChild) {
      var emptyM = el('tr');
      var tdM = el('td', 'mono', 'No active vLLM models reported.');
      tdM.colSpan = 4;
      emptyM.appendChild(tdM);
      mBody.appendChild(emptyM);
    }

    // 4. Studio
    $('studio-privacy-note').textContent = st.privacy_policy || 'Private samples isolated on host.';
    var studioBody = $('studio-tbody');
    clear(studioBody);
    [
      ['Voice Synthesis', st.voice_models || []],
      ['Speech Recognition', st.asr_models || []],
      ['Video Lip-Sync', st.video_models || []]
    ].forEach(function (group) {
      group[1].forEach(function (m) {
        var tr = el('tr');
        tr.appendChild(el('td', null, group[0]));
        tr.appendChild(el('td', 'mono', m.id));
        tr.appendChild(el('td', null, m.name));
        tr.appendChild(el('td', null, m.hardware || '—'));
        var tdSt = el('td');
        tdSt.appendChild(el('span', badgeClass(m.status === 'ready' ? (st.provenance || 'LIVE') : 'OFFLINE'), m.status || 'unknown'));
        tr.appendChild(tdSt);
        studioBody.appendChild(tr);
      });
    });

    // 6. MCP Profiles
    $('mcp-summary-sub').textContent = 'Catalog v' + (mcp.catalog_version || '—') + ' · Router: ' + (mcp.router_gateway_ok ? 'ONLINE' : 'OFFLINE');
    var mcpBody = $('mcp-tbody');
    clear(mcpBody);
    (mcp.profiles || []).forEach(function (p) {
      var tr = el('tr');
      tr.appendChild(el('td', 'mono', p.id));
      tr.appendChild(el('td', null, p.label));
      tr.appendChild(el('td', 'mono', String(p.tool_count)));
      mcpBody.appendChild(tr);
    });

    // 7. Approvals & Audit
    var ha = data.ha_backup || {};
    $('ha-summary-sub').textContent = 'MongoDB: ' + (ha.mongodb_ok ? 'UP' : 'DOWN') + ' · Temporal: ' + (ha.temporal_ok ? 'UP' : 'DOWN') + ' · NATS: ' + (ha.nats_ok ? 'UP' : 'DOWN');
    var apprBody = $('approvals-tbody');
    clear(apprBody);
    (approvals || []).forEach(function (a) {
      var tr = el('tr');
      tr.appendChild(el('td', 'mono', a.approval_id));
      tr.appendChild(el('td', 'mono', a.action));
      tr.appendChild(el('td', 'mono', a.target));
      var tdS = el('td');
      tdS.appendChild(el('span', badgeClass(a.status), a.status));
      tr.appendChild(tdS);
      apprBody.appendChild(tr);
    });
    if (!apprBody.firstChild) {
      var rEmpty = el('tr');
      var dEmpty = el('td', 'mono', 'No pending or historical approvals.');
      dEmpty.colSpan = 4;
      rEmpty.appendChild(dEmpty);
      apprBody.appendChild(rEmpty);
    }

    var audBody = $('audit-tbody');
    clear(audBody);
    (auditEvents || []).forEach(function (ev) {
      var tr = el('tr');
      tr.appendChild(el('td', 'mono', ev.event_type));
      tr.appendChild(el('td', 'mono', (ev.actor || '—') + ' (' + (ev.role || '—') + ')'));
      tr.appendChild(el('td', 'mono', ev.target || '—'));
      tr.appendChild(el('td', 'mono', ev.hash ? String(ev.hash).slice(0, 14) + '…' : '—'));
      audBody.appendChild(tr);
    });
  }

  async function syncLive() {
    if (mode === 'demo') {
      setBanner('demo', 'SANITIZED DEMO MODE — Synthetic data only. Switch to Sync Live with valid credentials for real Intel + AMD telemetry.');
      renderOverview(DEMO_PAYLOAD, DEMO_PAYLOAD.approvals, DEMO_PAYLOAD.audit);
      return;
    }
    var btn = $('cc-sync-btn');
    btn.disabled = true;
    try {
      var ov = await apiGet('/api/control-center/overview');
      if (ov.status === 401 || ov.status === 403 || ov.status === 503) {
        setBanner('auth', 'Authentication required (HTTP ' + ov.status + '). Enter a valid Operator or Owner token in memory above, or use Sanitized Demo.');
        setBadge('global-provenance', 'OFFLINE');
        return;
      }
      if (!ov.ok || !ov.data) throw new Error('HTTP ' + ov.status);
      setBanner('', '');
      var ap = await apiGet('/api/control-center/approvals');
      var au = await apiGet('/api/control-center/audit');
      renderOverview(ov.data, ap.ok ? ap.data : [], (au.ok && au.data) ? au.data.events : []);
    } catch (err) {
      setBanner('offline', 'Control Center backend unreachable (' + String(err) + '). No health state is faked.');
      setBadge('global-provenance', 'OFFLINE');
    } finally {
      btn.disabled = false;
    }
  }

  // Tab switching
  document.querySelectorAll('.tab').forEach(function (btn) {
    btn.addEventListener('click', function () {
      document.querySelectorAll('.tab').forEach(function (t) {
        t.classList.remove('active');
        t.setAttribute('aria-selected', 'false');
      });
      document.querySelectorAll('.pane').forEach(function (p) { p.classList.remove('active'); });
      btn.classList.add('active');
      btn.setAttribute('aria-selected', 'true');
      var target = $(btn.getAttribute('data-pane'));
      if (target) target.classList.add('active');
    });
  });

  $('cc-token-input').addEventListener('change', function (e) {
    memToken = e.target.value;
    mode = 'live';
    syncLive();
  });
  $('cc-sync-btn').addEventListener('click', function () {
    memToken = $('cc-token-input').value;
    mode = 'live';
    syncLive();
  });
  $('cc-demo-btn').addEventListener('click', function () {
    mode = mode === 'demo' ? 'live' : 'demo';
    $('cc-demo-btn').textContent = mode === 'demo' ? 'Exit Demo' : 'Sanitized Demo';
    syncLive();
  });

  $('load-logs-btn').addEventListener('click', async function () {
    var unit = $('log-unit-select').value;
    if (mode === 'demo') {
      $('logs-output').textContent = '[DEMO] ' + unit + ' active (running) — secrets redacted.';
      return;
    }
    var r = await apiGet('/api/control-center/logs/' + encodeURIComponent(unit) + '?lines=30');
    $('logs-output').textContent = r.ok && r.data ? (r.data.lines || []).join('\n') || '(no lines)' : 'HTTP ' + r.status + ' — access denied or unavailable.';
  });

  $('load-files-btn').addEventListener('click', async function () {
    var root = $('file-root-select').value;
    var tbody = $('files-tbody');
    clear(tbody);
    if (mode === 'demo') {
      var tr = el('tr');
      tr.appendChild(el('td', 'mono', 'demo_artifact_sample.wav'));
      tr.appendChild(el('td', null, 'file'));
      tr.appendChild(el('td', 'mono', '1048576'));
      tr.appendChild(el('td', 'mono', '2026-12-01T00:00:00Z'));
      tbody.appendChild(tr);
      return;
    }
    var r = await apiGet('/api/control-center/files?root=' + encodeURIComponent(root));
    if (!r.ok || !r.data) {
      var trErr = el('tr');
      var tdErr = el('td', 'mono', 'HTTP ' + r.status + ' — access denied or root unavailable.');
      tdErr.colSpan = 4;
      trErr.appendChild(tdErr);
      tbody.appendChild(trErr);
      return;
    }
    (r.data.entries || []).forEach(function (entry) {
      var tr = el('tr');
      tr.appendChild(el('td', 'mono', entry.name));
      tr.appendChild(el('td', null, entry.kind));
      tr.appendChild(el('td', 'mono', String(entry.size_bytes)));
      tr.appendChild(el('td', 'mono', entry.modified_at));
      tbody.appendChild(tr);
    });
  });

  $('appr-create-btn').addEventListener('click', async function () {
    if (mode === 'demo') {
      setBanner('demo', 'Demo mode cannot create real approval requests.');
      return;
    }
    var action = $('appr-action-select').value;
    var target = ($('appr-target-input').value || '').trim();
    var res = await fetch('/api/control-center/approvals/request', {
      method: 'POST',
      headers: Object.assign({ 'Content-Type': 'application/json' }, authHeaders()),
      credentials: 'same-origin',
      body: JSON.stringify({ action: action, target: target, node: 'intel', ttl_seconds: 120, reason: 'Control Center UI request' })
    });
    if (res.ok) {
      syncLive();
    } else {
      setBanner('auth', 'Approval request rejected (HTTP ' + res.status + ').');
    }
  });

  if (/[?&]demo=1\b/.test(location.search)) {
    mode = 'demo';
    $('cc-demo-btn').textContent = 'Exit Demo';
  }
  syncLive();
}());
