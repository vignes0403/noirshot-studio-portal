const $ = (id) => document.getElementById(id);
const api = async (path, opts = {}) => {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
  return data;
};
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

let liveTimer = null;
const liveHist = [];
let cachedCat = null;
let selectedJobId = null;

// Navigation (direct sidebar tabs + localStorage persistence)
function activateMainTab(rawTab) {
  let tab = (rawTab || "image").trim();
  if (tab === "launch" || tab === "create") tab = "image";
  const btn = document.querySelector(`.nav-btn[data-tab="${tab}"]`);
  const panel = document.getElementById(`tab-${tab}`);
  if (!btn || !panel) {
    tab = "image";
  }
  const targetBtn = document.querySelector(`.nav-btn[data-tab="${tab}"]`);
  const targetPanel = document.getElementById(`tab-${tab}`);
  if (!targetBtn || !targetPanel) return;

  document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b === targetBtn));
  document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p === targetPanel));
  try { localStorage.setItem("noirshot_active_tab", tab); } catch (_) {}

  if (tab === "image" && typeof refreshImageStudio === "function") refreshImageStudio();
  if (tab === "voice" && typeof refreshAllTrainersUI === "function") refreshAllTrainersUI();
  if (tab === "3d" && typeof refresh3DStatus === "function") refresh3DStatus();
  if (tab === "music") {
    if (typeof refreshAllTrainersUI === "function") refreshAllTrainersUI();
    if (typeof refreshComfyStatus === "function") refreshComfyStatus();
    if (typeof refreshComfyWorkflows === "function") refreshComfyWorkflows();
    if (typeof refreshMusicReferences === "function") refreshMusicReferences();
    if (typeof refreshMusicStatus === "function") refreshMusicStatus();
  }
  if (tab === "deck") {
    if (typeof loadJobs === "function") loadJobs();
    if (typeof loadLatestOutputs === "function") loadLatestOutputs();
  }
  if (tab === "radar") {
    $("btn-refresh-ov")?.onclick?.();
  }
  if (tab === "catalog") {
    if (!cachedCat) loadCatalog(false);
    if (typeof cachedHandoffPrompt !== "undefined" && !cachedHandoffPrompt) $("btn-load-state")?.onclick?.();
  }
  if (tab === "vault") {
    $("btn-refresh-usage")?.onclick?.();
  }
}
window.activateMainTab = activateMainTab;

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.onclick = () => activateMainTab(btn.dataset.tab);
});

// SVG Gauge helper
function gaugeCard(label, pct, valText, sub, color) {
  const p = Math.max(0, Math.min(100, Number(pct) || 0));
  const r = 34, c = 2 * Math.PI * r, off = c * (1 - p / 100);
  return `<div class="gauge-card">
    <svg width="86" height="86" viewBox="0 0 86 86">
      <circle cx="43" cy="43" r="${r}" fill="none" stroke="rgba(127,147,171,0.18)" stroke-width="7"/>
      <circle cx="43" cy="43" r="${r}" fill="none" stroke="${color}" stroke-width="7"
        stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${off.toFixed(1)}"
        stroke-linecap="round" transform="rotate(-90 43 43)"/>
      <text x="43" y="47" text-anchor="middle" fill="#fff" font-size="13" font-family="monospace" font-weight="700">${Math.round(p)}%</text>
    </svg>
    <div class="gauge-val">${esc(valText)}</div>
    <div class="gauge-sub">${esc(label)} · ${esc(sub)}</div>
  </div>`;
}

function drawLiveChart() {
  const cv = $("live-canvas");
  if (!cv) return;
  const ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height;
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = "rgba(22,143,255,0.14)";
  for (let i = 1; i <= 4; i++) {
    const y = (H / 5) * i;
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke();
  }
  if (liveHist.length < 2) return;
  const series = [
    { key: "gpu_percent", max: 100, color: "#168fff", label: "GPU%" },
    { key: "vram_pct", max: 100, color: "#00e5ff", label: "VRAM%" },
    { key: "cpu_percent", max: 100, color: "#10b981", label: "CPU%" },
    { key: "gpu_hotspot_c", max: 100, color: "#f59e0b", label: "GPU°C" },
  ];
  series.forEach((s, idx) => {
    ctx.strokeStyle = s.color; ctx.lineWidth = 2; ctx.beginPath();
    liveHist.forEach((pt, i) => {
      const x = (i / Math.max(1, liveHist.length - 1)) * (W - 20) + 10;
      const v = Math.max(0, Math.min(s.max, Number(pt[s.key]) || 0));
      const y = H - 14 - (v / s.max) * (H - 32);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.fillStyle = s.color; ctx.font = "12px monospace";
    ctx.fillText(s.label, 14 + idx * 78, 16);
  });
}

function applyLiveMetrics(m) {
  if (!m) return;
  const vramPct = (m.vram_used_gib / (m.vram_total_gib || 16)) * 100;
  const ramPct = (m.ram_used_gib / (m.ram_total_gib || 32)) * 100;
  m.vram_pct = vramPct;
  liveHist.push(m);
  if (liveHist.length > 60) liveHist.shift();
  if ($("p-gpu")) $("p-gpu").textContent = `GPU ${Math.round(m.gpu_percent)}%`;
  if ($("p-vram")) $("p-vram").textContent = `VRAM ${m.vram_used_gib.toFixed(2)}/${m.vram_total_gib.toFixed(0)}G`;
  if ($("p-cpu")) $("p-cpu").textContent = `CPU ${m.cpu_percent.toFixed(0)}%`;
  if ($("p-temp")) $("p-temp").textContent = `GPU ${m.gpu_edge_c ?? "-"}°C · CPU ${m.cpu_temp_c ?? "-"}°C`;

  const radarActive = $("tab-radar")?.classList.contains("active");
  if (radarActive) {
    if ($("gauge-grid")) {
      $("gauge-grid").innerHTML = [
        gaugeCard("GPU LOAD", m.gpu_percent, `${m.gpu_power_w ?? "-"}W`, `${m.gpu_fan_rpm ?? 0} RPM`, "#168fff"),
        gaugeCard("VRAM", vramPct, `${m.vram_used_gib.toFixed(2)} GiB`, `GTT ${m.gtt_used_gib.toFixed(2)}G`, "#00e5ff"),
        gaugeCard("CPU", m.cpu_percent, `${m.cpu_temp_c ?? "-"} °C`, "Ryzen 7 5700X", "#10b981"),
        gaugeCard("RAM", ramPct, `${m.ram_used_gib.toFixed(1)} / ${m.ram_total_gib.toFixed(0)}G`, "DDR4", "#a78bfa"),
        gaugeCard("THERMALS", m.gpu_hotspot_c || 30, `${m.gpu_edge_c ?? "-"}/${m.gpu_hotspot_c ?? "-"}°C`, `SSD ${m.ssd_max_c ?? "-"}°C`, "#f59e0b"),
      ].join("");
    }
    if (typeof window.drawLiveChart === "function") window.drawLiveChart();
    else drawLiveChart();
  }
}
window.applyLiveMetrics = applyLiveMetrics;

async function pollLive(force = false) {
  if (!force && document.hidden) return;
  if (!force && window.__mcLiveActive && $("tab-radar")?.classList.contains("active")) return;
  try {
    const m = await api("/diagnostics/live");
    applyLiveMetrics(m);
  } catch (e) { console.error(e); }
}

$("live-switch").onchange = (e) => {
  if (e.target.checked) { pollLive(true); liveTimer = setInterval(() => pollLive(false), 2500); }
  else if (liveTimer) { clearInterval(liveTimer); liveTimer = null; }
};

$("btn-free-vram").onclick = async () => {
  $("btn-free-vram").textContent = "FREEING...";
  try { await api("/studio/free", { method: "POST" }); await pollLive(true); }
  finally { $("btn-free-vram").textContent = "FREE GPU VRAM"; }
};

// Jobs & Inspector
async function loadJobs() {
  const { jobs } = await api("/jobs?limit=25");
  if (!jobs.length) { $("jobs-list").innerHTML = `<div class="card muted">No jobs queued yet.</div>`; return; }
  $("jobs-list").innerHTML = jobs.map((j) => `
    <div class="job-card ${j.id === selectedJobId ? "selected" : ""}" data-id="${esc(j.id)}">
      <div class="job-top">
        <strong>${esc(j.project_slug)} <span class="muted">(${esc(j.id)})</span></strong>
        <span class="badge b-${esc(j.status)}">${esc(j.status)}</span>
      </div>
      <div class="muted" style="margin-top:4px">${esc(friendlyWorkflow(j.workflow))} · ${j.elapsed_s != null ? j.elapsed_s + "s" : "-"} · ${esc(j.updated_at)}</div>
      <div class="stage-row">${(j.stages || []).map((s) => `<span class="stage-pill">${esc(s.stage_name)}: ${esc(s.status)}${s.elapsed_s != null ? " (" + s.elapsed_s + "s)" : ""}</span>`).join("")}</div>
    </div>`).join("");
  document.querySelectorAll(".job-card").forEach((el) => {
    el.onclick = () => inspectJob(el.dataset.id);
  });
  if (selectedJobId) inspectJob(selectedJobId);
}

async function inspectJob(id) {
  selectedJobId = id;
  const [job, files] = await Promise.all([api(`/jobs/${id}`), api(`/jobs/${id}/files`)]);
  const actions = `
    <div class="row-inline" style="margin-bottom:10px">
      ${job.status === "pending_approval" ? `<button class="btn ok" onclick="actJob('${id}','approve',true)">APPROVE [y]</button><button class="btn danger" onclick="actJob('${id}','approve',false)">REJECT [N]</button>` : ""}
      ${(job.status === "failed" || job.status === "rejected") ? `<button class="btn primary" onclick="actJob('${id}','retry')">RETRY FAILED STAGES</button>` : ""}
    </div>`;
  const stages = `<table><tr><th>Stage</th><th>Status</th><th>VRAM MB</th><th>Time</th></tr>` +
    (job.stages || []).map((s) => `<tr><td>${esc(s.stage_name)}</td><td>${esc(s.status)}</td><td>${s.vram_before_mb ?? "-"}→${s.vram_after_mb ?? "-"}</td><td>${s.elapsed_s != null ? s.elapsed_s + "s" : "-"}</td></tr>`).join("") + `</table>`;
  const audioHtml = (files.audio || []).map((f) => `<div style="margin-top:8px"><div class="muted">${esc(f.split("/").pop())}</div><audio controls src="/media?path=${encodeURIComponent(f)}"></audio></div>`).join("");
  const imgHtml = (files.images || []).map((f) => `<img class="preview-img" src="/media?path=${encodeURIComponent(f)}" />`).join("");
  $("job-inspector").innerHTML = `<div class="card-title">${esc(job.project_slug)} // ${esc(job.status.toUpperCase())}</div>${actions}${stages}${job.error ? `<div class="status-msg" style="color:#fca5a5">ERR: ${esc(job.error)}</div>` : ""}${audioHtml}${imgHtml}`;
}

window.actJob = async (id, mode, approved) => {
  if (mode === "approve") await api(`/jobs/${id}/approve`, { method: "POST", body: JSON.stringify({ approved, actor: "mission_control" }) });
  else await api(`/jobs/${id}/retry`, { method: "POST" });
  await loadJobs();
};
$("btn-refresh-jobs").onclick = loadJobs;

// Workflows
$("btn-submit-a").onclick = async () => {
  const script_lines = $("wa-script").value.split("\n").map((s) => s.trim()).filter(Boolean);
  if (!script_lines.length) {
    $("wa-msg").textContent = "ERR: Enter at least one voice script line.";
    return;
  }
  try {
    const j = await api("/jobs", {
      method: "POST",
      body: JSON.stringify({
        workflow: "script_to_assets",
        project_slug: $("wa-slug").value.trim() || "noirshot-cut",
        require_approval: $("wa-appr").checked,
        payload: { script_lines },
      }),
    });
    $("wa-msg").textContent = `QUEUED: ${j.id} (${j.status})`;
    loadJobs();
  } catch (e) { $("wa-msg").textContent = `ERR: ${e.message}`; }
};

$("btn-submit-b").onclick = async () => {
  try {
    const j = await api("/jobs", {
      method: "POST",
      body: JSON.stringify({
        workflow: "tamil_video_to_dub", project_slug: $("wb-slug").value.trim(),
        require_approval: $("wb-appr").checked,
        payload: { input_media: $("wb-media").value.trim(), synthesize_dub: $("wb-dub").checked },
      }),
    });
    $("wb-msg").textContent = `QUEUED: ${j.id} (${j.status})`;
    loadJobs();
  } catch (e) { $("wb-msg").textContent = `ERR: ${e.message}`; }
};

// System Overview
$("btn-refresh-ov").onclick = async () => {
  await pollLive();
  const ov = await api("/diagnostics/overview");
  const drives = ov.storage?.drives || [];
  $("ov-drives").innerHTML = `<table><tr><th>Drive</th><th>Model</th><th>Bus</th><th>Size</th><th>Temp</th></tr>` +
    drives.map((d) => `<tr><td>/dev/${esc(d.name)}</td><td>${esc(d.model)}</td><td>${esc(d.transport)}</td><td>${d.size_gb} GB</td><td>${d.temp_c != null ? d.temp_c + "°C" : "N/A"}</td></tr>`).join("") + `</table>`;
  const mounts = ov.storage?.mounts || [];
  const fans = (ov.thermals?.fans || []).map((f) => `${f.chip}/${f.label}: ${f.rpm} RPM`).join(" · ") || "GPU fan only";
  $("ov-mounts").innerHTML = `<div class="muted" style="margin-bottom:8px">Fans: ${esc(fans)}</div><table><tr><th>Mount</th><th>Used / Total</th><th>Free</th></tr>` +
    mounts.map((m) => `<tr><td>${esc(m.target)}</td><td>${m.mounted ? m.used_gb + " / " + m.size_gb + " GB" : "UNMOUNTED"}</td><td>${m.mounted ? m.avail_gb + " GB (" + m.used_percent + ")" : "-"}</td></tr>`).join("") + `</table>`;
};

// Model & Update Radar
function renderCatalog() {
  if (!cachedCat) return;
  const q = $("cat-filter").value.trim().toLowerCase();
  const fms = (cachedCat.openrouter?.free_models || []).filter((m) => !q || m.id.toLowerCase().includes(q) || m.name.toLowerCase().includes(q));
  $("cat-or").innerHTML = `<div class="muted" style="margin-bottom:8px">Synced: ${esc(cachedCat.updated_utc)} · ${cachedCat.openrouter?.free_count || 0} free models live</div>` +
    `<table><tr><th>Model ID</th><th>Ctx</th><th>Added</th></tr>` +
    fms.map((m) => `<tr><td>${esc(m.id)}</td><td>${Math.round((m.context_length || 0) / 1000)}K</td><td>${esc(m.created_date)}</td></tr>`).join("") + `</table>`;
  const oc = cachedCat.opencode || {};
  const ocModels = (oc.models || []).filter((m) => !q || m.toLowerCase().includes(q));
  $("cat-oc").innerHTML = `<div class="muted" style="margin-bottom:8px">OpenCode: <strong>${esc(oc.version)}</strong> · MCP Linked: <strong>${oc.mcp_linked ? "YES" : "NO"}</strong> · Ollama: ${esc((cachedCat.local?.ollama_installed || []).join(", "))}</div>` +
    `<table><tr><th>Configured OpenCode Model (${ocModels.length})</th></tr>` +
    (ocModels.length ? ocModels.map((m) => `<tr><td>${esc(m)}</td></tr>`).join("") : `<tr><td class="muted">No matching OpenCode models</td></tr>`) + `</table>`;
}
async function loadCatalog(force) {
  $("cat-or").textContent = "Fetching OpenRouter & OpenCode catalogs...";
  cachedCat = await api(`/catalog/live?force=${force}`);
  renderCatalog();
}
$("btn-refresh-cat").onclick = () => loadCatalog(true);
$("cat-filter").oninput = renderCatalog;

// Local AI Deck
$("btn-run-ai").onclick = async () => {
  $("ai-meta").textContent = "Running local inference...";
  $("ai-out").textContent = "...";
  try {
    const r = await api("/reason", {
      method: "POST",
      body: JSON.stringify({ model: $("ai-model").value, system_prompt: $("ai-sys").value, prompt: $("ai-prompt").value, unload_after: $("ai-unload").checked }),
    });
    $("ai-meta").textContent = `${r.model} · ${r.elapsed_s}s · ${r.tok_per_sec} tok/s · Prompt ${r.prompt_tokens} / Out ${r.completion_tokens} tok · VRAM after: ${r.vram_used_mb} MB`;
    $("ai-out").textContent = r.response;
    pollLive();
  } catch (e) { $("ai-meta").textContent = `ERR: ${e.message}`; }
};

// Token Vault
$("btn-refresh-usage").onclick = async () => {
  const u = await api("/usage");
  const ol = u.local_ollama || {}, oc = u.opencode || {}, orr = u.openrouter || {}, agy = u.google_agy || {};
  $("vault-kpis").innerHTML = [
    `<div class="gauge-card"><div class="gauge-val">${(ol.last_7d?.total_tokens || 0).toLocaleString()}</div><div class="gauge-sub">OLLAMA 7D TOKENS (${ol.last_7d?.calls || 0} calls)</div></div>`,
    `<div class="gauge-card"><div class="gauge-val">${(oc.totals?.all_tokens || 0).toLocaleString()}</div><div class="gauge-sub">OPENCODE TOTAL (${oc.totals?.sessions || 0} sessions)</div></div>`,
    `<div class="gauge-card"><div class="gauge-val">${orr.credits ? "$" + orr.credits.balance_usd.toFixed(2) : (orr.status || "-").toUpperCase()}</div><div class="gauge-sub">OPENROUTER BALANCE</div></div>`,
    `<div class="gauge-card"><div class="gauge-val">${orr.activity_30d ? orr.activity_30d.free_requests : "-"}</div><div class="gauge-sub">OPENROUTER 30D :FREE REQS</div></div>`,
  ].join("");
  $("vault-local").innerHTML = `<table><tr><th>Source / Model</th><th>Msgs/Calls</th><th>Total Tokens</th></tr>` +
    (oc.by_model || []).slice(0, 12).map((m) => `<tr><td>OC: ${esc(m.model)}</td><td>${m.messages}</td><td>${m.total_tokens.toLocaleString()}</td></tr>`).join("") +
    (ol.by_model || []).map((m) => `<tr><td>Local: ${esc(m.model)}</td><td>${m.calls}</td><td>${(m.total_tokens || 0).toLocaleString()}</td></tr>`).join("") + `</table>`;
  const cr = orr.credits ? `Balance: $${orr.credits.balance_usd.toFixed(4)} (${orr.credits.free_daily_tier})` : (orr.management_key_note || orr.hint || orr.status);
  $("vault-cloud").innerHTML = `<div class="muted" style="margin-bottom:8px">${esc(cr)}</div><div class="muted">${esc(agy.quota_note || "")}</div>` +
    (orr.activity_30d?.free_by_model?.length ? `<table style="margin-top:10px"><tr><th>OpenRouter Free Model (30d)</th><th>Reqs</th><th>Tokens</th></tr>` +
      orr.activity_30d.free_by_model.map((f) => `<tr><td>${esc(f.model)}</td><td>${f.requests}</td><td>${f.tokens.toLocaleString()}</td></tr>`).join("") + `</table>` : "");
};

// Initial boot
pollLive();
loadJobs();


// --- 05 // LOCAL AI DECK: Projects, Chat Library & Pinned Memory ---
let chatProjects = [], activeProjId = null, activeThreadId = null;

async function loadChatProjects() {
  const { projects } = await api("/chat/projects");
  chatProjects = projects || [];
  $("chat-proj").innerHTML = chatProjects.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("");
  if (!activeProjId && chatProjects.length) activeProjId = chatProjects[0].id;
  if (activeProjId) { $("chat-proj").value = activeProjId; selectProject(activeProjId); }
}

async function selectProject(pid) {
  activeProjId = pid;
  const p = chatProjects.find((x) => x.id === pid);
  if (p) { $("chat-sys").value = p.system_prompt || ""; $("chat-mem").value = p.memory_notes || ""; }
  const { threads } = await api(`/chat/projects/${pid}/threads`);
  if (!threads.length) {
    const nt = await api("/chat/threads", { method: "POST", body: JSON.stringify({ project_id: pid, title: "New Chat", model: $("ai-model").value }) });
    threads.push(nt);
  }
  activeThreadId = threads[0].id;
  renderThreads(threads);
  loadMessages(activeThreadId);
}

function renderThreads(threads) {
  $("chat-threads").innerHTML = threads.map((t) =>
    `<div class="thread-item ${t.id === activeThreadId ? "active" : ""}" data-tid="${esc(t.id)}">${esc(t.title)}</div>`
  ).join("");
  document.querySelectorAll(".thread-item").forEach((el) => {
    el.onclick = () => {
      activeThreadId = el.dataset.tid;
      document.querySelectorAll(".thread-item").forEach((x) => x.classList.toggle("active", x.dataset.tid === activeThreadId));
      loadMessages(activeThreadId);
    };
  });
}

async function loadMessages(tid) {
  const { messages } = await api(`/chat/threads/${tid}/messages`);
  $("chat-stream").innerHTML = messages.length
    ? messages.map((m) => `<div class="msg msg-${esc(m.role)}">${esc(m.content)}</div>`).join("")
    : ($("ai-model") && $("ai-model").value ? `<div class="muted">Thread ready. Send a message to start building local continuity.</div>` : `<div class="muted">Local AI is idle (no model installed). Saved notes and past chats stay available.</div>`);
  $("chat-stream").scrollTop = $("chat-stream").scrollHeight;
}

$("chat-proj").onchange = (e) => selectProject(e.target.value);
$("btn-new-proj").onclick = async () => {
  const name = prompt("New Project Name (e.g., Shorts Scripts, RX 9060 Benchmarks):");
  if (!name) return;
  const p = await api("/chat/projects", { method: "POST", body: JSON.stringify({ name, system_prompt: $("chat-sys").value, memory_notes: "" }) });
  activeProjId = p.id;
  await loadChatProjects();
};
$("btn-save-mem").onclick = async () => {
  if (!activeProjId) return;
  await api(`/chat/projects/${activeProjId}/memory`, { method: "POST", body: JSON.stringify({ system_prompt: $("chat-sys").value, memory_notes: $("chat-mem").value }) });
  $("ai-meta").textContent = "Pinned project memory saved.";
};
$("btn-new-thread").onclick = async () => {
  if (!activeProjId) return;
  const nt = await api("/chat/threads", { method: "POST", body: JSON.stringify({ project_id: activeProjId, title: "New Chat", model: $("ai-model").value }) });
  const { threads } = await api(`/chat/projects/${activeProjId}/threads`);
  activeThreadId = nt.id;
  renderThreads(threads);
  loadMessages(activeThreadId);
};
$("btn-compress-mem").onclick = async () => {
  if (!activeThreadId) return;
  $("ai-meta").textContent = "Compressing chat into pinned project memory...";
  const r = await api(`/chat/threads/${activeThreadId}/compress?model=${encodeURIComponent($("ai-model").value)}`, { method: "POST" });
  $("chat-mem").value = r.memory_notes || "";
  $("ai-meta").textContent = "Memory compressed & pinned.";
};
$("btn-run-ai").onclick = async () => {
  const text = $("ai-prompt").value.trim();
  if (!text || !activeThreadId) return;
  $("ai-prompt").value = "";
  $("ai-meta").textContent = "Generating local reply...";
  try {
    const r = await api(`/chat/threads/${activeThreadId}/send`, {
      method: "POST",
      body: JSON.stringify({ prompt: text, model: $("ai-model").value, unload_after: $("ai-unload").checked }),
    });
    $("ai-meta").textContent = `${r.model} · ${r.elapsed_s}s · ${r.tok_per_sec} tok/s · In ${r.prompt_tokens} / Out ${r.completion_tokens} tok · VRAM: ${r.vram_used_mb} MB`;
    const { threads } = await api(`/chat/projects/${activeProjId}/threads`);
    renderThreads(threads);
    await loadMessages(activeThreadId);
    pollLive();
  } catch (e) { $("ai-meta").textContent = `ERR: ${e.message}`; }
};
loadChatProjects();


// --- NOIRSHOT Prompt Presets (Tab 05) ---
const NOIRSHOT_PRESETS = {
  blueprint: "Topic: [TOPIC]\nGive me 3 high-CTR titles, a 3-word thumbnail concept, a 20-second hook script, and a 5-point outline with OBS/Kdenlive B-roll cues.",
  short: "Turn this into a 45-second NOIRSHOT YouTube Short script with fast visual cues and a looping ending:\n[TOPIC]",
  thumb: "Give 5 thumbnail text options (max 3-4 words each) and safe-zone layout notes (Obsidian #080B10, Electric Blue #168FFF, Soft Platinum #E4E8ED) for:\n[TOPIC]",
  srt: "Clean up this raw Whisper transcript into crisp, natural English voiceover lines and clean SRT pacing without losing technical accuracy:\n\n[TOPIC]",
  vo: "Rewrite this into punchy, natural spoken lines optimized for Qwen3-TTS voice cloning (short breath-friendly sentences, zero fluff):\n\n[TOPIC]",
  community: "Write 2 engaging NOIRSHOT YouTube Community posts (1 poll, 1 behind-the-scenes update) about:\n[TOPIC]",
};

function applyNoirshotPreset() {
  const sel = $("ai-preset");
  const box = $("ai-prompt");
  if (!sel || !box) return;
  const key = sel.value;
  if (!key || !NOIRSHOT_PRESETS[key]) return;
  const cur = box.value.trim();
  const isPreset = Object.values(NOIRSHOT_PRESETS).some((tpl) => cur === tpl);
  const topic = (cur && !isPreset) ? cur : "[TOPIC]";
  box.value = NOIRSHOT_PRESETS[key].replace("[TOPIC]", topic);
  box.focus();
}

if ($("ai-preset")) $("ai-preset").onchange = applyNoirshotPreset;
if ($("btn-apply-preset")) $("btn-apply-preset").onclick = applyNoirshotPreset;


// --- Top HUD Storage & Partition Toggle ---
async function refreshStorageDrawer() {
  const box = $("storage-drawer");
  box.innerHTML = `<div class="muted">Checking /, /mnt/ai_data, /mnt/ai_vault, and Shared1...</div>`;
  try {
    const { partitions } = await api("/diagnostics/storage");
    box.innerHTML = `<div class="kpi-grid">` + partitions.map((p) => {
      const ok = p.mounted && (p.free_gb >= 15 || p.path.includes("Shared1"));
      const badge = !p.mounted
        ? `<span class="badge b-failed">UNMOUNTED</span>`
        : `<span class="badge ${ok ? "b-completed" : "b-pending_approval"}">MOUNTED (${esc(p.mode)})</span>`;
      const detail = p.mounted
        ? `${p.free_gb} GB free / ${p.total_gb} GB (${p.used_pct}% used) · ${esc(p.device)} [${esc(p.fstype)}]`
        : `${esc(p.path)} not mounted`;
      return `<div class="gauge-card" style="align-items:flex-start;text-align:left;padding:10px 12px">
        <div style="display:flex;justify-content:space-between;width:100%;align-items:center;gap:6px">
          <strong style="font-size:0.78rem;color:#e4e8ed">${esc(p.label)}</strong>${badge}
        </div>
        <div class="gauge-sub" style="margin-top:6px">${detail}</div>
      </div>`;
    }).join("") + `</div>`;
  } catch (e) {
    box.innerHTML = `<div class="status-msg" style="color:#fca5a5">ERR: ${esc(e.message)}</div>`;
  }
}

$("btn-storage-toggle").onclick = async () => {
  const box = $("storage-drawer");
  const open = box.style.display === "none";
  box.style.display = open ? "block" : "none";
  $("btn-storage-toggle").classList.toggle("primary", open);
  if (open) await refreshStorageDrawer();
};


// --- HUD Dock & Storage/Cache Drawers ---
let activeHudMode = null;

async function copyText(txt, statusEl, okMsg) {
  try {
    await navigator.clipboard.writeText(txt);
    if (statusEl) statusEl.textContent = okMsg;
  } catch {
    if (statusEl) statusEl.textContent = `Path: ${txt}`;
  }
}

async function renderHudDrawer(mode) {
  const box = $("hud-drawer");
  if (activeHudMode === mode && box.style.display !== "none") {
    box.style.display = "none";
    activeHudMode = null;
    $("btn-dock-toggle").classList.remove("primary");
    $("btn-storage-toggle").classList.remove("primary");
    return;
  }
  activeHudMode = mode;
  box.style.display = "block";
  $("btn-dock-toggle").classList.toggle("primary", mode === "dock");
  $("btn-storage-toggle").classList.toggle("primary", mode === "storage");
  box.innerHTML = `<div class="muted">Querying ${esc(mode)}...</div>`;

  if (mode === "dock") {
    const { services } = await api("/diagnostics/dock");
    box.innerHTML = `<div class="kpi-grid">` + services.map((s) => `
      <div class="gauge-card" style="align-items:flex-start;text-align:left;padding:10px 12px">
        <div style="display:flex;justify-content:space-between;width:100%;align-items:center">
          <strong style="font-size:0.8rem;color:var(--text-strong, #e4e8ed);display:flex;align-items:center;gap:7px">
            <span class="dock-dot ${s.online ? "on" : "off"}"></span>${esc(s.name)} :${s.port}
          </strong>
          <span class="badge ${s.online ? "b-completed" : "b-failed"}">${s.online ? "ONLINE" : "OFFLINE"}</span>
        </div>
        <div class="gauge-sub" style="margin-top:6px;display:flex;flex-wrap:wrap;gap:6px;align-items:center">${s.online
          ? `<a class="btn ok btn-xs" href="${esc(s.url)}" target="_blank" rel="noopener">Open WebUI ↗</a>`
          : (s.launch_endpoint
              ? `<button class="btn primary btn-xs" data-dock-launch="${esc(s.launch_endpoint)}" data-dock-name="${esc(s.name)}" type="button">Launch</button><span class="muted">${esc(s.hint)}</span>`
              : esc(s.hint))}</div>
      </div>`).join("") + `</div>`;
    box.querySelectorAll("[data-dock-launch]").forEach((btn) => {
      btn.onclick = async () => {
        const ep = btn.dataset.dockLaunch;
        const nm = btn.dataset.dockName || "App";
        btn.disabled = true;
        btn.textContent = "Starting…";
        try {
          await api(ep, { method: "POST" });
          activeHudMode = null;
          await renderHudDrawer("dock");
        } catch (e) {
          btn.disabled = false;
          btn.textContent = "Launch";
          alert(`${nm} launch failed: ${e.message}`);
        }
      };
    });
  } else {
    const data = await api("/diagnostics/storage");
    const parts = (data.partitions || []).map((p) => {
      const ok = p.mounted && (p.free_gb >= 15 || p.path.includes("Shared1"));
      const badge = !p.mounted ? `<span class="badge b-failed">UNMOUNTED</span>` : `<span class="badge ${ok ? "b-completed" : "b-pending_approval"}">MOUNTED (${esc(p.mode)})</span>`;
      const detail = p.mounted ? `${p.free_gb} GB free / ${p.total_gb} GB (${p.used_pct}% used) · ${esc(p.device)} [${esc(p.fstype)}]` : `${esc(p.path)} not mounted`;
      return `<div class="gauge-card" style="align-items:flex-start;text-align:left;padding:10px 12px">
        <div style="display:flex;justify-content:space-between;width:100%;align-items:center"><strong style="font-size:0.78rem">${esc(p.label)}</strong>${badge}</div>
        <div class="gauge-sub" style="margin-top:6px">${detail}</div>
      </div>`;
    }).join("");
    const cacheStr = (data.caches || []).map((c) => `${c.name}: ${c.mb} MB`).join(" · ");
    box.innerHTML = `<div class="kpi-grid">${parts}</div><div class="muted" style="margin-top:8px">Read-only caches (ROCm shader caches excluded): ${esc(cacheStr)}</div>`;
  }
}

$("btn-dock-toggle").onclick = () => renderHudDrawer("dock");
$("btn-storage-toggle").onclick = () => renderHudDrawer("storage");

// --- Latest Project Output Drawer ---
let latestProjectDir = "";
async function loadLatestOutputs() {
  const body = $("latest-body");
  if (!body) return;
  try {
    const d = await api("/projects/latest");
    if (!d.exists) { body.textContent = "No project outputs found yet."; return; }
    latestProjectDir = d.project_dir;
    const aud = (d.audio || []).map((f) => `<div style="margin-top:6px"><span class="muted">${esc(f.split("/").pop())}</span><audio controls src="/media?path=${encodeURIComponent(f)}"></audio></div>`).join("");
    const imgs = (d.images || []).map((f) => `<img class="preview-img" style="max-height:170px;margin-right:8px" src="/media?path=${encodeURIComponent(f)}" />`).join("");
    const subs = (d.subtitles || []).map((f) => `<span class="stage-pill">${esc(f.split("/").pop())}</span>`).join(" ");
    const glbs = (d.models || []).map((f) => `<a class="btn" style="margin:6px 6px 0 0;display:inline-block" download href="/media?path=${encodeURIComponent(f)}">GLB: ${esc(f.split("/").pop())}</a>`).join("");
    const provs = (d.provenance || []).map((f) => `<span class="stage-pill">${esc(f.split("/").pop())}</span>`).join(" ");
    const vids = (d.videos || []).map((f) => `<div style="margin-top:8px"><div class="muted">${esc(f.split("/").pop())}</div><video controls playsinline style="max-height:240px;max-width:100%;border-radius:6px;margin-top:4px" src="/media?path=${encodeURIComponent(f)}"></video></div>`).join("");
    body.innerHTML = `<div class="muted" style="margin-bottom:6px">Folder: <strong>${esc(d.project_dir)}</strong> ${subs} ${provs}</div>${glbs}${aud}${vids}<div>${imgs}</div>`;
  } catch (e) { body.textContent = `ERR: ${e.message}`; }
}
if ($("btn-refresh-latest")) $("btn-refresh-latest").onclick = loadLatestOutputs;
if ($("btn-copy-latest-path")) {
  $("btn-copy-latest-path").onclick = async () => {
    try {
      await api("/projects/open-folder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: latestProjectDir || "" }),
      });
    } catch (e) {
      alert(`Could not open folder: ${e.message || e}`);
    }
  };
}
loadLatestOutputs();

// --- OBS Shared1 Clip Picker ---
if ($("btn-scan-obs")) {
  $("btn-scan-obs").onclick = async () => {
    const sel = $("wb-obs-select");
    sel.innerHTML = `<option value="">Scanning Shared1...</option>`;
    const d = await api("/media/obs-clips");
    if (!d.mounted || !d.clips.length) {
      sel.innerHTML = `<option value="">${d.mounted ? "No .mkv/.mp4 clips found in Shared1" : "Shared1 not mounted"}</option>`;
      return;
    }
    sel.innerHTML = d.clips.map((c) => `<option value="${esc(c.path)}">${esc(c.name)} (${c.size_mb} MB · ${esc(c.modified)})</option>`).join("");
    $("wb-media").value = d.clips[0].path;
  };
  $("wb-obs-select").onchange = (e) => { if (e.target.value) $("wb-media").value = e.target.value; };
}

// --- STUDIO_STATE.md Quick-View & Handoff Prompt ---
let cachedHandoffPrompt = "";
if ($("btn-load-state")) {
  $("btn-load-state").onclick = async () => {
    $("state-msg").textContent = "Reading STUDIO_STATE.md...";
    const d = await api("/docs/studio-state");
    cachedHandoffPrompt = d.handoff_prompt || "";
    $("state-viewer").textContent = d.state || "";
    $("state-msg").textContent = "Loaded STUDIO_STATE.md.";
  };
}
if ($("btn-copy-handoff")) {
  $("btn-copy-handoff").onclick = async () => {
    if (!cachedHandoffPrompt) {
      const d = await api("/docs/studio-state");
      cachedHandoffPrompt = d.handoff_prompt || "";
      $("state-viewer").textContent = d.state || "";
    }
    await copyText(cachedHandoffPrompt, $("state-msg"), "Agent Handoff Prompt copied to clipboard.");
  };
}


// --- Global Enter = Submit / Shift+Enter = Newline ---
(() => {
  const submitMap = {
    "ai-prompt": "btn-run-ai",
    "wa-slug": "btn-submit-a",
    "wa-script": "btn-submit-a",
    "wb-slug": "btn-submit-b",
    "wb-media": "btn-submit-b",
    "wd-slug": "btn-submit-d",
    "wd-front": "btn-submit-d",
    "wd-back": "btn-submit-d",
    "wd-prompt": "btn-submit-d",
    "wm-slug": "btn-submit-music",
    "chat-sys": "btn-save-mem",
    "chat-mem": "btn-save-mem",
  };
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
    const el = e.target;
    if (!el || !el.id || !(el.id in submitMap)) return;
    const btn = document.getElementById(submitMap[el.id]);
    if (!btn || btn.disabled) return;
    e.preventDefault();
    btn.click();
  });
})();





// --- Workflow D: AssetFurnace 3D Integration ---
async function refresh3DStatus() {
  const el = $("wd-caps");
  const libEl = $("wd-library");
  if (el) {
    try {
      const s = await api("/3d/status");
      const c = s.components || {};
      el.textContent = [
        s.online ? "3D: ONLINE (:8777)" : "3D: STANDBY (0 VRAM)",
        c.pixal3d_sv?.ready ? `Pixal3D SV (${c.pixal3d_sv.gguf_files})` : "Pixal3D: Missing",
        c.pixal3d_mv?.ready ? "Front+Back: Ready" : "Front+Back: SV Only",
        c.blender_finish?.ready ? "Blender Finish: Ready" : "Blender: Missing",
        c.skintokens_rig?.ready ? "SkinTokens: Ready" : "SkinTokens: Pending",
      ].join(" · ");
    } catch (e) {
      el.textContent = "3D status unavailable";
    }
  }
  if (libEl) {
    try {
      const lib = await api("/3d/library?limit=12");
      const items = lib.items || [];
      if (!items.length) {
        libEl.textContent = "No GLB files in AssetFurnace output yet.";
      } else {
        libEl.innerHTML = items
          .map((it) => `<a class="btn" style="margin:3px 6px 3px 0;display:inline-block" download href="/3d/file?path=${encodeURIComponent(it.rel_path)}">${esc(it.name)} (${esc(it.stage)} · ${it.size_mb} MB)</a>`)
          .join("");
      }
    } catch (e) {
      libEl.textContent = `Library unavailable: ${e.message}`;
    }
  }
}
refresh3DStatus();

if ($("btn-refresh-3d")) $("btn-refresh-3d").onclick = refresh3DStatus;

if ($("btn-launch-3d")) {
  $("btn-launch-3d").onclick = async () => {
    $("wd-msg").textContent = "Freeing 16 GB VRAM and launching AssetFurnace (:8777)...";
    try {
      const s = await api("/3d/launch", { method: "POST" });
      refresh3DStatus();
      $("wd-msg").textContent = `AssetFurnace active at ${s.url}`;
      window.open(s.url, "_blank", "noopener");
    } catch (e) {
      $("wd-msg").textContent = `ERR: ${e.message}`;
    }
  };
}

// --- Workflow M: ComfyUI (:8188), Matchering 2.0, Stem Separation & Legacy ACE Music (:23765) ---
async function refreshComfyStatus() {
  const badge = $("cf-status-badge");
  const caps = $("cf-caps");
  const openBtn = $("btn-open-comfy");
  try {
    const s = await api("/comfyui/status");
    const online = !!s.online;
    if (badge) {
      badge.textContent = online ? `ONLINE :${s.port || 8188}` : "STANDBY";
      badge.style.borderColor = online ? "var(--green)" : "rgba(127,147,171,0.28)";
      badge.style.color = online ? "var(--green)" : "#9db6d1";
    }
    if (openBtn) openBtn.disabled = !online;
    if (caps) {
      const parts = [
        s.version ? `ComfyUI v${s.version}` : "ComfyUI (:8188)",
        s.device ? s.device : "ROCm gfx1200",
      ];
      if (online && s.vram_free_mb != null && s.vram_total_mb != null) {
        parts.push(`VRAM free: ${(s.vram_free_mb / 1024).toFixed(2)} / ${(s.vram_total_mb / 1024).toFixed(2)} GiB`);
      } else if (s.gpu_vram_used_mb != null) {
        parts.push(`GPU VRAM used: ${s.gpu_vram_used_mb} MB`);
      }
      caps.textContent = parts.join(" · ");
    }
  } catch (e) {
    if (badge) badge.textContent = "ERROR";
    if (caps) caps.textContent = `ComfyUI status unavailable: ${e.message}`;
    if (openBtn) openBtn.disabled = true;
  }
}

async function refreshComfyWorkflows() {
  const el = $("cf-workflows");
  if (!el) return;
  try {
    const data = await api("/comfyui/workflows");
    const entries = data.entries || [...(data.workflows || []), ...(data.builtin_models || [])];
    const roleLabel = (item) => item.badge || String(item.role || "WORKFLOW").toUpperCase();
    const roleColor = (role) => {
      if (role === "primary") return "var(--green)";
      if (role === "commercial_backup") return "var(--cyan)";
      return "var(--amber)";
    };
    const cards = entries.map((w) => {
      const copyVal = w.filename || w.name || w.label || "";
      const subText = w.builtin ? "Built-in ComfyUI template" : (w.filename || "");
      return (
        `<div class="chip" style="padding:10px;display:flex;flex-direction:column;gap:6px;white-space:normal">` +
          `<div style="display:flex;justify-content:space-between;gap:6px;align-items:center;flex-wrap:wrap">` +
            `<strong style="color:var(--text)">${esc(w.label || w.name || w.filename)}</strong>` +
            `<span style="font-size:0.63rem;color:${roleColor(w.role)}">${esc(roleLabel(w))}</span>` +
          `</div>` +
          `<span class="muted" style="font-size:0.68rem">${esc(w.note || "")}</span>` +
          `<code style="font-size:0.65rem;opacity:0.8">${esc(subText)}</code>` +
          `<div class="row-inline" style="gap:6px;margin-top:2px;flex-wrap:wrap">` +
            `<button class="btn btn-xs cf-copy-wf" data-copy="${esc(copyVal)}" type="button">Copy</button>` +
            `<button class="btn ok btn-xs cf-launch-open" type="button">Launch &amp; Open</button>` +
          `</div>` +
        `</div>`
      );
    });
    el.innerHTML = cards.length ? cards.join("") : `<div class="muted">No saved workflows found.</div>`;
    el.querySelectorAll(".cf-copy-wf").forEach((b) => {
      b.onclick = () => copyText(b.dataset.copy || "", $("cf-msg"), `Copied: ${b.dataset.copy}`);
    });
    el.querySelectorAll(".cf-launch-open").forEach((b) => {
      b.onclick = async () => {
        b.disabled = true;
        try {
          const st = await api("/comfyui/status");
          if (!st.online) {
            $("cf-msg").textContent = "Launching ComfyUI (:8188)...";
            await api("/comfyui/launch", { method: "POST" });
          }
          await refreshComfyStatus();
          window.open(`http://${location.hostname}:8188`, "_blank", "noopener");
          $("cf-msg").textContent = "ComfyUI opened in a new tab.";
        } catch (e) {
          $("cf-msg").textContent = `ERR: ${e.message}`;
        } finally {
          b.disabled = false;
        }
      };
    });
  } catch (e) {
    el.innerHTML = `<div class="muted">Workflows unavailable: ${esc(e.message)}</div>`;
  }
}

async function refreshMusicReferences() {
  const refDl = $("music-reference-paths");
  const hint = $("mg-ref-hint");
  if (!refDl && !hint) return;
  try {
    const data = await api("/music/references?limit=50");
    const items = data.items || [];
    if (refDl) {
      refDl.innerHTML = items
        .map((it) => `<option value="${esc(it.path)}">${esc(`[ref] ${it.name}`)}</option>`)
        .join("");
    }
    if (hint) {
      hint.textContent = items.length
        ? `${items.length} reference track(s) in /mnt/ai_data/outputs/music/references/ (manual paths also accepted).`
        : "No files in /mnt/ai_data/outputs/music/references/ yet — paste any allowlisted path or drop WAV/FLAC refs there.";
    }
  } catch (e) {
    if (hint) hint.textContent = `References unavailable: ${e.message}`;
  }
}

async function pollMusicJob(job, msgEl, runningLabel) {
  if (typeof loadJobs === "function") loadJobs();
  let cur = job;
  while (cur.status === "queued" || cur.status === "running") {
    await new Promise((res) => setTimeout(res, 1500));
    cur = await api(`/jobs/${encodeURIComponent(job.id)}`);
    if (cur.status === "running" && msgEl) {
      msgEl.textContent = `Running ${job.id} (${runningLabel})...`;
    }
  }
  if (cur.status !== "completed") {
    throw new Error(cur.error || `Job ended with status: ${cur.status}`);
  }
  return cur;
}

function renderMusicSourceTag(src) {
  const s = String(src || "music_bank").toLowerCase();
  const labels = {
    comfyui: { text: "COMFYUI", color: "var(--cyan)" },
    mastered: { text: "MASTERED", color: "var(--green)" },
    stems: { text: "STEMS", color: "var(--amber)" },
    music_bank: { text: "MUSIC_BANK", color: "#9db6d1" },
  };
  const info = labels[s] || { text: s.toUpperCase(), color: "#9db6d1" };
  return `<span class="chip" style="padding:2px 6px;font-size:0.62rem;color:${info.color}">${esc(info.text)}</span>`;
}

async function refreshMusicStatus() {
  const el = $("wm-caps");
  const libEl = $("wm-library");
  const dlEl = $("music-library-paths");
  if (el) {
    try {
      const s = await api("/music/status");
      const dev = s.device || "Vulkan0";
      el.textContent = [
        s.online ? `MUSIC: READY (:23765) · ${dev}` : `MUSIC: STANDBY · ${dev}`,
        s.models_ready ? "GGUF Weights: Ready" : "Weights: Missing",
      ].join(" · ");
    } catch (e) {
      el.textContent = "Music status unavailable";
    }
  }
  if (libEl || dlEl) {
    try {
      const lib = await api("/music/library?limit=30");
      const items = lib.items || [];
      if (dlEl) {
        dlEl.innerHTML = items
          .filter((it) => it.path)
          .map((it) => `<option value="${esc(it.path)}">${esc(`[${it.source || "music"}] ${it.name}`)}</option>`)
          .join("");
      }
      if (libEl) {
        if (!items.length) {
          libEl.textContent = "No tracks in Music Bank / ComfyUI output yet.";
        } else {
          libEl.innerHTML = items
            .map((it) => `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:6px 0">${renderMusicSourceTag(it.source)}<a class="btn btn-xs" download href="${esc(it.audio_url)}">${esc(it.name)} (${it.size_mb} MB)</a><audio controls preload="none" src="${esc(it.audio_url)}" style="height:28px;max-width:340px"></audio></div>`)
            .join("");
        }
      }
    } catch (e) {
      if (libEl) libEl.textContent = `Music library unavailable: ${e.message}`;
    }
  }
}
refreshComfyStatus();
refreshComfyWorkflows();
refreshMusicReferences();
refreshMusicStatus();

let _mgOutNameCustom = false;
if ($("mg-out-name")) {
  $("mg-out-name").addEventListener("input", () => {
    _mgOutNameCustom = true;
  });
}
if ($("mg-target")) {
  const syncTargetHelpers = () => {
    const val = ($("mg-target").value || "").trim();
    if (!val) return;
    if ($("mg-tame-treble")) {
      $("mg-tame-treble").checked = /flowa/i.test(val);
    }
    if ($("mg-out-name") && !_mgOutNameCustom) {
      const base = val.split(/[\\/]/).pop() || "";
      const stem = base.replace(/\.[^.]+$/, "");
      if (stem) $("mg-out-name").value = `${stem}-master`;
    }
  };
  $("mg-target").addEventListener("change", syncTargetHelpers);
  $("mg-target").addEventListener("blur", syncTargetHelpers);
}

if ($("btn-refresh-comfy")) {
  $("btn-refresh-comfy").onclick = () => {
    refreshComfyStatus();
    refreshComfyWorkflows();
  };
}
if ($("btn-open-comfy")) {
  $("btn-open-comfy").onclick = () => {
    window.open(`http://${location.hostname}:8188`, "_blank", "noopener");
  };
}
if ($("btn-launch-comfy")) {
  $("btn-launch-comfy").onclick = async () => {
    const btn = $("btn-launch-comfy");
    btn.disabled = true;
    $("cf-msg").textContent = "Freeing VRAM and launching ComfyUI (:8188)...";
    try {
      const s = await api("/comfyui/launch", { method: "POST" });
      $("cf-msg").textContent = s.online ? `ComfyUI online at ${s.url}` : "ComfyUI launch requested; check status.";
    } catch (e) {
      $("cf-msg").textContent = `ERR: ${e.message}`;
    } finally {
      btn.disabled = false;
      await refreshComfyStatus();
      await refreshComfyWorkflows();
    }
  };
}
if ($("btn-free-comfy")) {
  $("btn-free-comfy").onclick = async () => {
    const btn = $("btn-free-comfy");
    btn.disabled = true;
    $("cf-msg").textContent = "Releasing ComfyUI VRAM...";
    try {
      const res = await api("/comfyui/free-vram", { method: "POST" });
      $("cf-msg").textContent = res.ok ? "ComfyUI models unloaded and VRAM freed." : (res.reason || "ComfyUI is offline.");
    } catch (e) {
      $("cf-msg").textContent = `ERR: ${e.message}`;
    } finally {
      btn.disabled = false;
      await refreshComfyStatus();
      if (typeof pollLive === "function") pollLive(true);
    }
  };
}
if ($("btn-stop-comfy")) {
  $("btn-stop-comfy").onclick = async () => {
    const btn = $("btn-stop-comfy");
    btn.disabled = true;
    $("cf-msg").textContent = "Stopping ComfyUI (:8188)...";
    try {
      const s = await api("/comfyui/stop", { method: "POST" });
      $("cf-msg").textContent = s.online ? "ComfyUI still responding; check logs." : "ComfyUI stopped.";
    } catch (e) {
      $("cf-msg").textContent = `ERR: ${e.message}`;
    } finally {
      btn.disabled = false;
      await refreshComfyStatus();
      if (typeof pollLive === "function") pollLive(true);
    }
  };
}

if ($("btn-submit-master")) {
  $("btn-submit-master").onclick = async () => {
    const targetPath = ($("mg-target").value || "").trim();
    const referencePath = ($("mg-reference").value || "").trim();
    const outName = ($("mg-out-name").value || "").trim() || "noirshot-master";
    const highpass = !!($("mg-highpass") && $("mg-highpass").checked);
    const tameTreble = !!($("mg-tame-treble") && $("mg-tame-treble").checked);
    if (!targetPath || !referencePath) {
      $("mg-msg").textContent = "ERR: Both Target and Reference paths are required.";
      return;
    }
    const btn = $("btn-submit-master");
    btn.disabled = true;
    btn.textContent = "Mastering…";
    $("mg-msg").textContent = "Running Matchering 2.0 job immediately (CPU thread)...";
    $("mg-player").innerHTML = "";
    try {
      const job = await api("/music/master", {
        method: "POST",
        body: JSON.stringify({
          target_path: targetPath,
          reference_path: referencePath,
          out_name: outName,
          highpass,
          tame_treble: tameTreble,
        }),
      });
      const cur = await pollMusicJob(job, $("mg-msg"), "Matchering 2.0 CPU");
      const m = cur.result?.master || {};
      const elapsed = cur.elapsed_s ?? m.elapsed_s ?? "?";
      const b = m.before || {};
      const a = m.after || {};
      const lufsSummary =
        b.lufs != null && a.lufs != null
          ? ` · LUFS ${b.lufs} → ${a.lufs} (${m.lufs_delta >= 0 ? "+" : ""}${m.lufs_delta}) · dBTP ${b.true_peak_dbtp ?? "?"} → ${a.true_peak_dbtp ?? "?"}`
          : "";
      $("mg-msg").textContent = `MASTERED (${elapsed}s): 16-bit (${m.size_mb_16bit ?? "?"} MB) & 24-bit (${m.size_mb_24bit ?? "?"} MB)${lufsSummary}`;
      const abHtml = m.target_audio_url && m.audio_url_24bit
        ? `<div class="row-inline" style="gap:8px;flex-wrap:wrap;margin-top:6px;padding:6px 8px;border:1px solid rgba(255,255,255,0.08);border-radius:4px">` +
            `<button class="btn btn-xs" id="btn-ab-toggle" type="button">A/B: Playing MASTER</button>` +
            `<label class="chk" style="font-size:0.72rem"><input type="checkbox" id="chk-ab-match-vol" checked /> Match Volume</label>` +
            `<audio id="ab-audio-target" preload="metadata" src="${esc(m.target_audio_url)}" style="display:none"></audio>` +
            `<audio id="ab-audio-master" preload="metadata" src="${esc(m.audio_url_24bit)}" style="display:none"></audio>` +
            `<button class="btn ok btn-xs" id="btn-ab-play" type="button">Play / Pause A/B</button>` +
            `<span class="muted" id="ab-vol-note" style="font-size:0.68rem"></span>` +
          `</div>`
        : "";
      $("mg-player").innerHTML =
        `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">` +
          (m.audio_url_24bit ? `<audio controls src="${esc(m.audio_url_24bit)}" style="height:28px"></audio>` : "") +
          (m.audio_url_16bit ? `<a class="btn ok btn-xs" download href="${esc(m.audio_url_16bit)}">Download 16-bit</a>` : "") +
          (m.audio_url_24bit ? `<a class="btn ok btn-xs" download href="${esc(m.audio_url_24bit)}">Download 24-bit</a>` : "") +
          `<button class="btn btn-xs" id="btn-open-master-folder" type="button">Open Folder</button>` +
        `</div>` +
        (m.license_hint ? `<div class="muted" style="font-size:0.68rem;margin-top:4px">${esc(m.license_hint)}</div>` : "") +
        abHtml;
      if ($("btn-open-master-folder")) {
        $("btn-open-master-folder").onclick = () => window.openProjectFolder(m.out_dir || cur.project_dir || "/mnt/ai_data/outputs/music/mastered");
      }
      if ($("btn-ab-toggle") && $("btn-ab-play")) {
        const tAud = $("ab-audio-target");
        const mAud = $("ab-audio-master");
        const volChk = $("chk-ab-match-vol");
        const volNote = $("ab-vol-note");
        let active = "master";
        const delta = (b.lufs != null && a.lufs != null) ? (a.lufs - b.lufs) : 0;
        const applyVol = () => {
          const match = volChk ? volChk.checked : true;
          const atten = Math.min(1.0, Math.max(0.05, Math.pow(10, -Math.abs(delta) / 20)));
          if (!match || !delta) {
            tAud.volume = 1.0;
            mAud.volume = 1.0;
            if (volNote) volNote.textContent = match ? "No LUFS delta" : "Unmatched gain";
          } else if (delta > 0) {
            // Master is louder -> attenuate master
            mAud.volume = atten;
            tAud.volume = 1.0;
            if (volNote) volNote.textContent = `Master attenuated to ${Math.round(atten * 100)}%`;
          } else {
            // Target is louder -> attenuate target
            tAud.volume = atten;
            mAud.volume = 1.0;
            if (volNote) volNote.textContent = `Target attenuated to ${Math.round(atten * 100)}%`;
          }
          tAud.muted = active !== "target";
          mAud.muted = active !== "master";
        };
        applyVol();
        if (volChk) volChk.onchange = applyVol;
        $("btn-ab-play").onclick = () => {
          if (tAud.paused && mAud.paused) {
            const pos = Math.max(tAud.currentTime, mAud.currentTime);
            tAud.currentTime = pos;
            mAud.currentTime = pos;
            applyVol();
            tAud.play().catch(() => {});
            mAud.play().catch(() => {});
          } else {
            tAud.pause();
            mAud.pause();
          }
        };
        $("btn-ab-toggle").onclick = () => {
          active = active === "master" ? "target" : "master";
          $("btn-ab-toggle").textContent = `A/B: Playing ${active.toUpperCase()}`;
          applyVol();
        };
      }
      await refreshMusicStatus();
      if (typeof loadJobs === "function") loadJobs();
    } catch (e) {
      $("mg-msg").textContent = `ERR: ${e.message}`;
      if (typeof loadJobs === "function") loadJobs();
    } finally {
      btn.disabled = false;
      btn.textContent = "Master Track";
    }
  };
}

if ($("btn-submit-separate")) {
  $("btn-submit-separate").onclick = async () => {
    const songPath = ($("sep-song").value || "").trim();
    const fmt = ($("sep-format").value || "flac").trim();
    if (!songPath) {
      $("sep-msg").textContent = "ERR: Song path is required.";
      return;
    }
    const btn = $("btn-submit-separate");
    btn.disabled = true;
    btn.textContent = "Separating…";
    $("sep-msg").textContent = `Queuing stem separation (${fmt.toUpperCase()})...`;
    $("sep-out").innerHTML = "";
    try {
      const job = await api("/music/separate", {
        method: "POST",
        body: JSON.stringify({ song_path: songPath, format: fmt }),
      });
      const cur = await pollMusicJob(job, $("sep-msg"), `Stem separation ${fmt.toUpperCase()}`);
      const st = cur.result?.stems || {};
      const stems = st.stems || [];
      const elapsed = cur.elapsed_s ?? st.elapsed_s ?? "?";
      $("sep-msg").textContent = `SEPARATED (${elapsed}s): ${stems.length} stem(s) → ${st.out_dir || cur.project_dir}`;
      $("sep-out").innerHTML =
        `<div style="display:flex;flex-direction:column;gap:6px">` +
          stems.map((x) => `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><a class="btn ok btn-xs" download href="${esc(x.audio_url)}">${esc(x.name)} (${x.size_mb} MB)</a><audio controls preload="none" src="${esc(x.audio_url)}" style="height:28px;max-width:320px"></audio></div>`).join("") +
          `<div><button class="btn btn-xs" id="btn-open-stems-folder" type="button">Open Folder</button></div>` +
        `</div>`;
      if ($("btn-open-stems-folder")) {
        $("btn-open-stems-folder").onclick = () => window.openProjectFolder(st.out_dir || cur.project_dir || "/mnt/ai_data/outputs/music/stems");
      }
      await refreshMusicStatus();
      if (typeof loadJobs === "function") loadJobs();
      if (typeof pollLive === "function") pollLive(true);
    } catch (e) {
      $("sep-msg").textContent = `ERR: ${e.message}`;
      if (typeof loadJobs === "function") loadJobs();
    } finally {
      btn.disabled = false;
      btn.textContent = "Separate Stems";
    }
  };
}

if ($("btn-refresh-music")) $("btn-refresh-music").onclick = refreshMusicStatus;

if ($("btn-launch-music")) {
  $("btn-launch-music").onclick = async () => {
    $("wm-msg").textContent = "Freeing 16 GB VRAM and launching ACE Music (:23765)...";
    try {
      const s = await api("/music/launch", { method: "POST" });
      refreshMusicStatus();
      $("wm-msg").textContent = `ACE Music active at ${s.url}`;
      window.open(s.url, "_blank", "noopener");
    } catch (e) {
      $("wm-msg").textContent = `ERR: ${e.message}`;
    }
  };
}

if ($("btn-submit-music")) {
  $("btn-submit-music").onclick = async () => {
    const prompt = ($("wm-prompt").value || "").trim();
    if (!prompt) {
      $("wm-msg").textContent = "ERR: Describe the music or riff first.";
      return;
    }
    const btn = $("btn-submit-music");
    const slug = ($("wm-slug").value || "").trim() || "noirshot-track";
    const dur = Number($("wm-duration").value || 30);
    const fmt = $("wm-format").value || "flac";
    btn.disabled = true;
    btn.textContent = "Generating…";
    $("wm-msg").textContent = `Queued ${dur}s ${fmt.toUpperCase()} on Vulkan0 (check Home & Jobs for live progress)...`;
    $("wm-player").innerHTML = "";
    try {
      const job = await api("/jobs", {
        method: "POST",
        body: JSON.stringify({
          workflow: "music",
          project_slug: slug,
          require_approval: false,
          payload: {
            prompt,
            track_name: slug,
            duration: dur,
            format: fmt,
            instrumental: $("wm-inst").checked,
          },
        }),
      });
      if (typeof loadJobs === "function") loadJobs();
      let cur = job;
      while (cur.status === "queued" || cur.status === "running") {
        await new Promise((res) => setTimeout(res, 1500));
        cur = await api(`/jobs/${encodeURIComponent(job.id)}`);
        if (cur.status === "running") {
          $("wm-msg").textContent = `Running ${job.id} (${dur}s ${fmt.toUpperCase()} via ACE Music Vulkan0)...`;
        }
      }
      if (cur.status !== "completed") {
        throw new Error(cur.error || `Job ended with status: ${cur.status}`);
      }
      const r = cur.result?.music || {};
      const outDir = cur.project_dir || "/media/vigneswaran-m/Shared1/Music_Bank";
      const audioUrl = r.audio_url || cur.result?.audio_url || "";
      const outFile = r.file || cur.result?.output_file || outDir;
      const bpm = r.plan?.bpm ? ` · ${r.plan.bpm} BPM` : "";
      const key = r.plan?.keyscale ? ` · ${r.plan.keyscale}` : "";
      const elapsed = cur.elapsed_s ?? r.elapsed_s ?? "?";
      $("wm-msg").textContent = `READY (${elapsed}s): ${outFile} (${r.size_mb ?? "?"} MB${bpm}${key})`;
      $("wm-player").innerHTML =
        `<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">` +
          (audioUrl ? `<audio controls autoplay src="${esc(audioUrl)}"></audio>` : "") +
          (audioUrl ? `<a class="btn ok btn-xs" download href="${esc(audioUrl)}">Download ${esc(r.rel_path || "track")}</a>` : "") +
          `<button class="btn btn-xs" id="btn-open-music-folder" type="button">Open Output Folder</button>` +
        `</div>`;
      if ($("btn-open-music-folder")) {
        $("btn-open-music-folder").onclick = () => window.openProjectFolder(outDir);
      }
      refreshMusicStatus();
      if (typeof loadJobs === "function") loadJobs();
      if (typeof pollLive === "function") pollLive(true);
    } catch (e) {
      $("wm-msg").textContent = `ERR: ${e.message}`;
      if (typeof loadJobs === "function") loadJobs();
    } finally {
      btn.disabled = false;
      btn.textContent = "Generate Music";
    }
  };
}

if ($("btn-submit-d")) {
  $("btn-submit-d").onclick = async () => {
    try {
      const mode = $("wd-mode").value;
      const cleanup = $("wd-cleanup").value;
      const rig = $("wd-rig").value;
      const j = await api("/jobs", {
        method: "POST",
        body: JSON.stringify({
          workflow: "image_or_prompt_to_3d",
          project_slug: $("wd-slug").value.trim() || "asset3d-build",
          require_approval: $("wd-appr").checked,
          payload: {
            input_image: $("wd-front").value.trim(),
            back_image: mode === "front_back" ? $("wd-back").value.trim() : "",
            prompt: $("wd-prompt").value.trim(),
            prop_sheet: mode === "prop_sheet",
            resolution: Number($("wd-res").value || 1024),
            seed: Number($("wd-seed").value || 42),
            remove_bg: $("wd-bg").checked,
            finish_mesh: cleanup !== "none",
            pixel_match: $("wd-pm").checked,
            target_faces: Number($("wd-faces").value || 20000),
            target_height_m: Number($("wd-height").value || 1.8),
            texture_size: Number($("wd-tex").value || 1024),
            cleanup_mode: cleanup === "none" ? "auto" : cleanup,
            upright: $("wd-upright").checked,
            auto_rig: rig !== "none",
            bone_names: rig === "unity" ? "unity" : "standard",
            animation_move: $("wd-move").value,
            in_place: $("wd-inplace").checked,
            export_roblox: $("wd-roblox").checked,
          },
        }),
      });
      $("wd-msg").textContent = `Queued ${j.id} (${j.status}) → ${j.project_dir}`;
      if (typeof loadJobs === "function") loadJobs();
    } catch (e) {
      $("wd-msg").textContent = `ERR: ${e.message}`;
    }
  };
}


// === VOICE INLINE SUB-SWITCHER (VOICEOVER / TAMIL DUB) ===
function friendlyWorkflow(wf) {
  const map = {
    script_to_assets: "Voice (TTS)",
    tamil_video_to_dub: "Tamil → English Dub",
    image_batch: "Image Batch (FLUX 3)",
    image_edit: "Image Edit (FLUX 3)",
    image_or_prompt_to_3d: "3D Models",
    music: "Music & Riffs",
    music_master: "Music Master (Matchering)",
    music_stems: "Stem Separation",
  };
  return map[wf] || wf || "Job";
}

function activateVoiceSubTab(key) {
  const sub = key === "dub" ? "dub" : "voice";
  document.querySelectorAll(".voice-sub-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.voiceSub === sub);
  });
  const pVoice = document.getElementById("gen-pane-voice");
  const pDub = document.getElementById("gen-pane-dub");
  if (pVoice) pVoice.classList.toggle("active", sub === "voice");
  if (pDub) pDub.classList.toggle("active", sub === "dub");
  try { localStorage.setItem("noirshot_voice_subtab", sub); } catch (_) {}
}
window.activateVoiceSubTab = activateVoiceSubTab;

(() => {
  const btns = Array.from(document.querySelectorAll(".voice-sub-btn"));
  if (!btns.length) return;
  btns.forEach((btn) => {
    btn.addEventListener("click", () => activateVoiceSubTab(btn.dataset.voiceSub));
  });
  let savedSub = "voice";
  try { savedSub = localStorage.getItem("noirshot_voice_subtab") || "voice"; } catch (_) {}
  activateVoiceSubTab(savedSub);
})();


// === AUTO-POPULATE MODEL DEFAULTS (3D) ===
(() => {
  const MODE_3D_DEFAULTS = {
    single: {
      faces: "20000", tex: "1024", rig: null, bg: true, pm: true,
      note: "Single Front Picture: 20k game-ready faces · 1024px texture · BiRefNet background removal + Blender cleanup ON.",
    },
    front_back: {
      faces: "20000", tex: "1024", rig: null, bg: true, pm: true,
      note: "Front + Back Pair: Uses multi-view if downloaded (automatically falls back to single front view if SV-only).",
    },
    prop_sheet: {
      faces: "5000", tex: "1024", rig: "none", bg: true, pm: true,
      note: "3×3 Prop Sheet: Auto-set to 5k faces per prop & Static Model (no rig) for clean multi-LOD splitting.",
    },
  };

  function apply3DPreset() {
    const sel = $("wd-mode");
    if (!sel) return;
    const d = MODE_3D_DEFAULTS[sel.value] || MODE_3D_DEFAULTS.single;
    if ($("wd-faces")) $("wd-faces").value = d.faces;
    if ($("wd-tex")) $("wd-tex").value = d.tex;
    if (d.rig !== null && $("wd-rig")) $("wd-rig").value = d.rig;
    if ($("wd-bg")) $("wd-bg").checked = d.bg;
    if ($("wd-pm")) $("wd-pm").checked = d.pm;
    if ($("wd-preset-note")) $("wd-preset-note").textContent = d.note;
  }

  if ($("wd-mode")) {
    $("wd-mode").addEventListener("change", apply3DPreset);
    apply3DPreset();
  }
})();


// === PORTAL V2: THEMES, HOME DASHBOARD, NEWS, SSD THERMALS, HIDPI CHARTS, CLOUD CHAT ===
(() => {
  // 1. 4-Theme Switcher (Extreme Dark, NOIRSHOT Dark, Light Dark, Daylight)
  const themeSel = $("theme-select");
  function applyTheme(name) {
    const valid = ["extreme-dark", "obsidian", "light-dark", "daylight"];
    const t = valid.includes(name) ? name : "obsidian";
    document.documentElement.dataset.theme = t;
    if (themeSel) themeSel.value = t;
    try { localStorage.setItem("noirshot_theme", t); } catch (_) {}
    if (typeof drawLiveChart === "function") drawLiveChart();
  }
  let savedTheme = "obsidian";
  try { savedTheme = localStorage.getItem("noirshot_theme") || "obsidian"; } catch (_) {}
  applyTheme(savedTheme);
  if (themeSel) themeSel.addEventListener("change", () => applyTheme(themeSel.value));

  // 2. Time-Aware Home Greeting & Quick Navigation
  function updateGreeting() {
    const g = $("home-greeting");
    if (!g) return;
    const hr = new Date().getHours();
    const part = hr < 12 ? "Good morning" : hr < 17 ? "Good afternoon" : "Good evening";
    g.innerHTML = `${part}, <span class="accent-name">Vignes</span>`;
  }
  updateGreeting();

  function openTab(tabKey) {
    if (typeof window.activateMainTab === "function") window.activateMainTab(tabKey);
  }

  if ($("btn-new-creation")) $("btn-new-creation").onclick = () => openTab("image");
  if ($("kpi-done")) $("kpi-done").onclick = () => $("latest-drawer")?.scrollIntoView({ behavior: "smooth" });
  if ($("kpi-vram")) $("kpi-vram").onclick = () => openTab("radar");

  document.querySelectorAll("[data-jump-gen]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.jumpGen;
      if (target === "voice" || target === "dub") {
        openTab("voice");
        window.activateVoiceSubTab?.(target);
      } else {
        openTab(target);
      }
    });
  });

  // 3. Workflow Mode Tag Helpers
  function wfBadge(wf) {
    const map = {
      script_to_assets: ["Voice (TTS)", "wf-voice"],
      tamil_video_to_dub: ["Tamil → English Dub", "wf-dub"],
      image_batch: ["Image Batch (FLUX 3)", "wf-voice"],
      image_edit: ["Image Edit (FLUX 3)", "wf-voice"],
      image_or_prompt_to_3d: ["3D Models", "wf-3d"],
      music: ["Music & Riffs", "wf-music"],
    };
    const [label, cls] = map[wf] || [wf || "Job", "wf-voice"];
    return `<span class="wf-tag ${cls}">${esc(label)}</span>`;
  }

  // 4. Streamlined Job Queue with Filters, KPIs, Inline Actions & Collapsible Telemetry
  let activeJobFilter = "all";
  let lastJobsCache = [];

  document.querySelectorAll("#job-filter-bar .f-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      activeJobFilter = chip.dataset.jfilter || "all";
      document.querySelectorAll("#job-filter-bar .f-chip").forEach((c) => c.classList.toggle("active", c === chip));
      renderJobsV2();
    });
  });

  if ($("kpi-pending")) {
    $("kpi-pending").onclick = () => {
      activeJobFilter = "pending_approval";
      document.querySelectorAll("#job-filter-bar .f-chip").forEach((c) =>
        c.classList.toggle("active", c.dataset.jfilter === "pending_approval")
      );
      renderJobsV2();
    };
  }

  window.openProjectFolder = async (path) => {
    try {
      await api("/projects/open-folder", {
        method: "POST",
        body: JSON.stringify({ path: path || "" }),
      });
    } catch (e) {
      console.error(e);
    }
  };

  function renderJobsV2() {
    const listEl = $("jobs-list");
    if (!listEl) return;
    const jobs = lastJobsCache || [];
    const pendingOrActive = jobs.filter((j) => j.status === "pending_approval" || j.status === "running" || j.status === "queued").length;
    const completed = jobs.filter((j) => j.status === "completed").length;
    if ($("kpi-pending-val")) $("kpi-pending-val").textContent = String(pendingOrActive);
    if ($("kpi-done-val")) $("kpi-done-val").textContent = String(completed);

    const shown = jobs.filter((j) => {
      if (activeJobFilter === "all") return true;
      if (activeJobFilter === "running") return j.status === "running" || j.status === "queued";
      return j.status === activeJobFilter;
    });

    if (!shown.length) {
      listEl.innerHTML = `<div class="muted" style="padding:10px 4px">No jobs match "${esc(activeJobFilter)}". Click <strong>+ New Creation</strong> to start one.</div>`;
      return;
    }

    listEl.innerHTML = shown.map((j) => `
      <div class="job-card ${j.id === selectedJobId ? "selected" : ""}" data-id="${esc(j.id)}">
        <div class="job-top">
          <div class="row-inline" style="gap:7px">
            ${wfBadge(j.workflow)}
            <strong>${esc(j.project_slug)}</strong>
          </div>
          <span class="badge b-${esc(j.status)}">${esc(j.status.replace("_", " "))}</span>
        </div>
        <div class="muted" style="margin-top:5px;font-size:0.74rem">
          ${j.elapsed_s != null ? `${j.elapsed_s}s` : "Ready"} · ${esc((j.updated_at || "").replace("T", " ").slice(0, 16))}
        </div>
        <div class="job-inline-actions">
          ${j.status === "pending_approval"
            ? `<button class="btn ok btn-xs" onclick="event.stopPropagation();actJob('${j.id}','approve',true)">Approve</button>
               <button class="btn danger btn-xs" onclick="event.stopPropagation();actJob('${j.id}','approve',false)">Reject</button>`
            : ""}
          ${(j.status === "failed" || j.status === "rejected")
            ? `<button class="btn primary btn-xs" onclick="event.stopPropagation();actJob('${j.id}','retry')">Retry</button>`
            : ""}
          <button class="btn btn-xs" onclick="event.stopPropagation();inspectJob('${j.id}')">Preview</button>
          ${j.project_dir ? `<button class="btn btn-xs" onclick="event.stopPropagation();openProjectFolder('${esc(j.project_dir).replace(/'/g, "\\'")}')">Folder</button>` : ""}
        </div>
      </div>`).join("");

    listEl.querySelectorAll(".job-card").forEach((el) => {
      el.onclick = () => inspectJob(el.dataset.id);
    });
  }

  window.loadJobs = async function loadJobsV2() {
    try {
      const { jobs } = await api("/jobs?limit=30");
      lastJobsCache = jobs || [];
      if (!selectedJobId && lastJobsCache.length) selectedJobId = lastJobsCache[0].id;
      renderJobsV2();
      if (selectedJobId) inspectJob(selectedJobId);
    } catch (e) {
      if ($("jobs-list")) $("jobs-list").innerHTML = `<div class="muted">ERR: ${esc(e.message)}</div>`;
    }
  };

  window.inspectJob = async function inspectJobV2(id) {
    selectedJobId = id;
    document.querySelectorAll("#jobs-list .job-card").forEach((el) => el.classList.toggle("selected", el.dataset.id === id));
    const box = $("job-inspector");
    if (!box) return;
    try {
      const [job, files] = await Promise.all([api(`/jobs/${id}`), api(`/jobs/${id}/files`)]);
      const actions = `
        <div class="row-inline" style="margin-bottom:10px">
          ${job.status === "pending_approval"
            ? `<button class="btn ok" onclick="actJob('${id}','approve',true)">Approve &amp; Run</button>
               <button class="btn danger" onclick="actJob('${id}','approve',false)">Reject</button>`
            : ""}
          ${(job.status === "failed" || job.status === "rejected")
            ? `<button class="btn primary" onclick="actJob('${id}','retry')">Retry Failed Stages</button>`
            : ""}
          ${job.project_dir ? `<button class="btn" onclick="openProjectFolder('${esc(job.project_dir).replace(/'/g, "\\'")}')">Open Folder</button>` : ""}
        </div>`;

      const audioHtml = (files.audio || []).map((f) => `<div style="margin-top:8px"><div class="muted">${esc(f.split("/").pop())}</div><audio controls src="/media?path=${encodeURIComponent(f)}"></audio></div>`).join("");
      const musicHtml = (files.music_audio || []).map((m) => `<div style="margin-top:8px"><div class="muted">${esc(m.name)}</div><div class="row-inline" style="gap:8px;flex-wrap:wrap;margin-top:4px"><audio controls src="${esc(m.audio_url)}"></audio><a class="btn ok btn-xs" download href="${esc(m.audio_url)}">Download</a></div></div>`).join("");
      const videoHtml = (files.videos || []).map((f) => `<div style="margin-top:8px"><div class="muted">${esc(f.split("/").pop())}</div><video controls playsinline style="max-height:240px;width:100%;border-radius:6px;margin-top:4px" src="/media?path=${encodeURIComponent(f)}"></video></div>`).join("");
      const imgHtml = (files.images || []).map((f) => `<img class="preview-img" style="max-height:240px;object-fit:contain" src="/media?path=${encodeURIComponent(f)}" />`).join("");
      const glbHtml = (files.models || []).map((f) => `<a class="btn ok" style="margin:6px 6px 0 0;display:inline-block" download href="/media?path=${encodeURIComponent(f)}">Download 3D GLB: ${esc(f.split("/").pop())}</a>`).join("");
      const subHtml = (files.subtitles || []).map((f) => `<span class="stage-pill">${esc(f.split("/").pop())}</span>`).join(" ");
      const hasMedia = !!(audioHtml || musicHtml || videoHtml || imgHtml || glbHtml || subHtml);

      const stagesTable = (job.stages || []).length
        ? `<table><tr><th>Stage</th><th>Status</th><th>VRAM MB</th><th>Time</th></tr>` +
          (job.stages || []).map((s) => `<tr><td>${esc(s.stage_name)}</td><td>${esc(s.status)}</td><td>${s.vram_before_mb ?? "-"}→${s.vram_after_mb ?? "-"}</td><td>${s.elapsed_s != null ? s.elapsed_s + "s" : "-"}</td></tr>`).join("") + `</table>`
        : `<div class="muted">No stages executed yet.</div>`;

      box.innerHTML = `
        <div class="sec-head" style="margin-bottom:8px">
          <div class="row-inline" style="gap:8px">${wfBadge(job.workflow)} <strong>${esc(job.project_slug)}</strong></div>
          <span class="badge b-${esc(job.status)}">${esc(job.status.replace("_", " "))}</span>
        </div>
        ${actions}
        ${job.error ? `<div class="status-msg" style="color:#fca5a5;margin-bottom:8px">ERR: ${esc(job.error)}</div>` : ""}
        ${hasMedia ? `<div class="stack" style="gap:6px">${subHtml ? `<div>${subHtml}</div>` : ""}${audioHtml}${musicHtml}${videoHtml}${glbHtml ? `<div>${glbHtml}</div>` : ""}${imgHtml}</div>` : `<div class="muted" style="margin:8px 0">No preview files generated yet.</div>`}
        <details class="adv-telemetry">
          <summary>Advanced Telemetry (${(job.stages || []).length} stages · ${job.elapsed_s != null ? job.elapsed_s + "s" : "pending"})</summary>
          <div class="muted" style="font-size:0.72rem;margin-bottom:6px">Job ID: ${esc(job.id)} · Dir: ${esc(job.project_dir)}</div>
          ${stagesTable}
        </details>`;
    } catch (e) {
      box.innerHTML = `<div class="muted">ERR: ${esc(e.message)}</div>`;
    }
  };

  if ($("btn-refresh-jobs")) $("btn-refresh-jobs").onclick = window.loadJobs;

  // 5. Tech & Gaming News Feed on Home Dashboard
  let activeNewsCat = "all";
  async function loadNews(force = false) {
    const el = $("news-list");
    if (!el) return;
    if (force) el.textContent = "Refreshing Tech & Gaming feeds...";
    try {
      const d = await api(`/news/feed?category=${encodeURIComponent(activeNewsCat)}&force=${force}`);
      const items = d.items || [];
      if (!items.length) {
        el.innerHTML = `<div class="muted">No headlines available right now (offline or feeds busy). Click ↻ to retry.</div>`;
        return;
      }
      el.innerHTML = items.slice(0, 10).map((it) => {
        const safeTitle = esc(it.title);
        const catCls = it.category === "gaming" ? "news-cat-gaming" : "news-cat-tech";
        const catLbl = it.category === "gaming" ? "GAMING" : "TECH & AI";
        return `
          <div class="news-item">
            <div class="news-top">
              <span class="${catCls}"><strong>${catLbl}</strong> · ${esc(it.source)}</span>
              <button class="btn btn-xs news-draft-btn" data-headline="${safeTitle}" data-source="${esc(it.source)}">Draft Script →</button>
            </div>
            <a class="news-title" href="${esc(it.link)}" target="_blank" rel="noopener noreferrer">${safeTitle}</a>
          </div>`;
      }).join("");

      el.querySelectorAll(".news-draft-btn").forEach((b) => {
        b.onclick = () => {
          const hl = b.dataset.headline || "";
          const src = b.dataset.source || "";
          openTab("ai");
          if ($("ai-prompt")) {
            $("ai-prompt").value = `Write a crisp 20-second NOIRSHOT Shorts hook & 3 voiceover lines reacting to this story (${src}): "${hl}"`;
            $("ai-prompt").focus();
          }
        };
      });
    } catch (e) {
      el.textContent = `News feed unavailable: ${e.message}`;
    }
  }

  document.querySelectorAll("#news-card [data-ncat]").forEach((chip) => {
    chip.addEventListener("click", () => {
      activeNewsCat = chip.dataset.ncat || "all";
      document.querySelectorAll("#news-card [data-ncat]").forEach((c) => c.classList.toggle("active", c === chip));
      // News feed disabled
    });
  });
  if ($("btn-refresh-news")) $("btn-refresh-news").onclick = () => loadNews(true);

  // 6. All Connected SSD Thermals Live Cards
  async function loadSsdThermals() {
    const grid = $("ssd-thermals-grid");
    const pill = $("ssd-driver-pill");
    if (!grid) return;
    try {
      const d = await api("/diagnostics/ssd-thermals");
      if (pill) pill.textContent = `${d.drive_count || 0} drives · drivetemp: ${d.drivetemp_loaded ? "ACTIVE" : "OFF"}`;
      const drives = d.drives || [];
      if (!drives.length) {
        grid.innerHTML = `<div class="muted">No NVMe or SATA drives detected.</div>`;
        return;
      }
      grid.innerHTML = drives.map((dr) => {
        const t = dr.temp_c;
        const pct = t != null ? Math.max(5, Math.min(100, ((t - 15) / 65) * 100)) : 0;
        const col = t == null ? "#7f93ab" : t >= 60 ? "#ef4444" : t >= 48 ? "#f59e0b" : "#10b981";
        const mps = (dr.mounts || []).length ? dr.mounts.join(", ") : "Unmounted / Windows";
        return `
          <div class="ssd-card">
            <div class="ssd-head">
              <div>
                <div style="font-weight:700;font-size:0.8rem">${esc(dr.device)} <span class="muted">(${esc(dr.bus)} ${esc(dr.media_type)})</span></div>
                <div class="muted" style="font-size:0.7rem">${esc(dr.model)} · ${dr.size_gb ?? "?"} GB</div>
              </div>
              <div class="ssd-temp" style="color:${col}">${t != null ? `${t.toFixed(1)}°C` : "N/A"}</div>
            </div>
            <div class="ssd-bar"><div class="ssd-bar-fill" style="width:${pct.toFixed(1)}%;background:${col}"></div></div>
            <div class="muted" style="font-size:0.68rem">Mounts: ${esc(mps)}</div>
          </div>`;
      }).join("");
    } catch (e) {
      grid.textContent = `SSD thermals error: ${e.message}`;
    }
  }

  // 7. Crisp HiDPI Side-by-Side System Monitor Charts
  function drawHiDPIChart(canvasId, series, yMin, yMax, unit) {
    const cv = $(canvasId);
    if (!cv) return;
    const rect = cv.getBoundingClientRect();
    const cssW = Math.max(280, Math.round(rect.width || cv.parentElement?.clientWidth || 520));
    const cssH = Math.max(180, Math.round(rect.height || 220));
    const dpr = Math.max(1, Math.min(3, window.devicePixelRatio || 1));
    if (cv.width !== Math.round(cssW * dpr) || cv.height !== Math.round(cssH * dpr)) {
      cv.width = Math.round(cssW * dpr);
      cv.height = Math.round(cssH * dpr);
    }
    const ctx = cv.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);

    const isLight = document.documentElement.dataset.theme === "daylight";
    const gridCol = isLight ? "rgba(15,23,42,0.09)" : "rgba(148,163,184,0.14)";
    const textCol = isLight ? "#475569" : "#8ea2bc";
    const padL = 38, padR = 12, padT = 16, padB = 22;
    const plotW = cssW - padL - padR;
    const plotH = cssH - padT - padB;

    ctx.font = "11px JetBrains Mono, monospace";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    const steps = 4;
    for (let i = 0; i <= steps; i++) {
      const frac = i / steps;
      const y = padT + plotH * frac;
      const val = Math.round(yMax - (yMax - yMin) * frac);
      ctx.strokeStyle = gridCol;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(padL, Math.round(y) + 0.5);
      ctx.lineTo(cssW - padR, Math.round(y) + 0.5);
      ctx.stroke();
      ctx.fillStyle = textCol;
      ctx.fillText(`${val}${unit}`, padL - 6, y);
    }

    if (!liveHist.length) return;
    const pts = liveHist.length === 1 ? [liveHist[0], liveHist[0]] : liveHist;
    series.forEach((s) => {
      ctx.beginPath();
      pts.forEach((pt, i) => {
        const x = padL + (i / Math.max(1, pts.length - 1)) * plotW;
        const raw = Number(pt[s.key]);
        const clamped = Math.max(yMin, Math.min(yMax, Number.isFinite(raw) ? raw : yMin));
        const y = padT + plotH * (1 - (clamped - yMin) / (yMax - yMin));
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      });
      ctx.strokeStyle = s.color;
      ctx.lineWidth = 2.2;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      ctx.stroke();

      // Subtle translucent area fill
      ctx.lineTo(padL + plotW, padT + plotH);
      ctx.lineTo(padL, padT + plotH);
      ctx.closePath();
      ctx.fillStyle = s.fill;
      ctx.fill();
    });
  }

  window.drawLiveChart = function drawLiveChartV2() {
    const last = liveHist[liveHist.length - 1] || {};
    if ($("kpi-vram-val") && last.vram_used_gib != null) {
      $("kpi-vram-val").textContent = `${Number(last.vram_used_gib).toFixed(2)} / ${Number(last.vram_total_gib || 16).toFixed(0)}G`;
    }
    if ($("chart-load-legend") && last.gpu_percent != null) {
      $("chart-load-legend").innerHTML =
        `<span style="color:#168fff">GPU ${Math.round(last.gpu_percent)}%</span> · ` +
        `<span style="color:#00e5ff">VRAM ${Math.round(last.vram_pct || 0)}%</span> · ` +
        `<span style="color:#10b981">CPU ${Math.round(last.cpu_percent || 0)}%</span>`;
    }
    if ($("chart-temp-legend") && last.gpu_edge_c != null) {
      $("chart-temp-legend").innerHTML =
        `<span style="color:#38bdf8">GPU ${last.gpu_edge_c ?? "-"}°C</span> · ` +
        `<span style="color:#f59e0b">Hotspot ${last.gpu_hotspot_c ?? "-"}°C</span> · ` +
        `<span style="color:#a855f7">CPU ${last.cpu_temp_c ?? "-"}°C</span> · ` +
        `<span style="color:#10b981">SSD ${last.ssd_max_c ?? "-"}°C</span>`;
    }

    drawHiDPIChart("live-canvas", [
      { key: "gpu_percent", color: "#168fff", fill: "rgba(22,143,255,0.10)" },
      { key: "vram_pct", color: "#00e5ff", fill: "rgba(0,229,255,0.08)" },
      { key: "cpu_percent", color: "#10b981", fill: "rgba(16,185,129,0.08)" },
    ], 0, 100, "%");

    drawHiDPIChart("temp-canvas", [
      { key: "gpu_edge_c", color: "#38bdf8", fill: "rgba(56,189,248,0.08)" },
      { key: "gpu_hotspot_c", color: "#f59e0b", fill: "rgba(245,158,11,0.09)" },
      { key: "cpu_temp_c", color: "#a855f7", fill: "rgba(168,85,247,0.07)" },
      { key: "ssd_max_c", color: "#10b981", fill: "rgba(16,185,129,0.07)" },
    ], 20, 100, "°");
  };

  window.addEventListener("resize", () => {
    if (typeof window.drawLiveChart === "function") window.drawLiveChart();
  });

  // Hook SSD thermals into System Monitor refresh & tab click
  const origOvClick = $("btn-refresh-ov")?.onclick;
  if ($("btn-refresh-ov")) {
    $("btn-refresh-ov").onclick = async (...args) => {
      loadSsdThermals();
      if (typeof origOvClick === "function") await origOvClick(...args);
      if (typeof window.drawLiveChart === "function") window.drawLiveChart();
    };
  }
  document.querySelector('.nav-btn[data-tab="radar"]')?.addEventListener("click", () => {
    setTimeout(() => { loadSsdThermals(); window.drawLiveChart?.(); }, 60);
  });

  // 8. Instant Optimistic Send in Tab 05 Local Chat (fixes 6-7s UI delay)
  if ($("btn-run-ai")) {
    $("btn-run-ai").onclick = async () => {
      const promptEl = $("ai-prompt");
      const streamEl = $("chat-stream");
      const text = (promptEl?.value || "").trim();
      if (!text || !activeThreadId) return;
      promptEl.value = "";

      // Optimistically render user bubble + Thinking bubble immediately
      if (streamEl) {
        const placeholder = streamEl.querySelector(".muted");
        if (placeholder && !streamEl.querySelector(".msg")) streamEl.innerHTML = "";
        streamEl.insertAdjacentHTML(
          "beforeend",
          `<div class="msg msg-user">${esc(text)}</div>` +
          `<div class="msg msg-assistant msg-thinking" id="chat-thinking-bubble">Thinking with ${esc($("ai-model").value)}...</div>`
        );
        streamEl.scrollTop = streamEl.scrollHeight;
      }
      $("ai-meta").textContent = "Generating local reply...";
      $("btn-run-ai").disabled = true;

      try {
        const r = await api(`/chat/threads/${activeThreadId}/send`, {
          method: "POST",
          body: JSON.stringify({
            prompt: text,
            model: $("ai-model").value,
            unload_after: $("ai-unload").checked,
          }),
        });
        $("ai-meta").textContent = `${r.model} · ${r.elapsed_s}s · ${r.tok_per_sec} tok/s · In ${r.prompt_tokens} / Out ${r.completion_tokens} tok · VRAM: ${r.vram_used_mb} MB`;
        const { threads } = await api(`/chat/projects/${activeProjId}/threads`);
        renderThreads(threads);
        await loadMessages(activeThreadId);
        pollLive();
      } catch (e) {
        $("chat-thinking-bubble")?.remove();
        $("ai-meta").textContent = `ERR: ${e.message}`;
      } finally {
        $("btn-run-ai").disabled = false;
        promptEl?.focus();
      }
    };
  }

  // Boot V2 panels
  window.loadJobs();
  // News feed disabled
  loadSsdThermals();
})();


// === STUDIO 2-MODE PROFILE ENGINE (BALANCED / PERFORMANCE) ===
(() => {
  const PROFILES = {
    balanced: {
      summary: "Balanced — Daily efficiency defaults: FLUX 3 Klein 1024px+upsampler · 3D 20k/1K auto · Full Dub · Flow B Music",
      imgSize: "1024x1024", imgUpsampler: true,
      dubVoice: true,
      d3Cleanup: "auto", d3Faces: "20000", d3Res: "1024", d3Tex: "1024",
      chatModel: "",
    },
    performance: {
      summary: "Performance — Max detail defaults: FLUX 3 Klein 1280×720+upsampler · 3D 50k/2K rebuild · Full Dub · Flow B Music",
      imgSize: "1280x720", imgUpsampler: true,
      dubVoice: true,
      d3Cleanup: "rebuild", d3Faces: "50000", d3Res: "1536", d3Tex: "2048",
      chatModel: "",
    },
  };

  function applyStudioProfile(rawKey) {
    // Normalize any legacy "speed" or unknown profile to "balanced"
    const key = rawKey === "performance" ? "performance" : "balanced";
    const p = PROFILES[key];
    window.__nsStudioProfile = key;

    const bar = $("studio-profile-bar");
    if (bar) bar.title = p.summary;
    document.querySelectorAll("#studio-profile-bar .prof-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.profile === key);
    });

    // Image defaults
    if ($("ib-size")) $("ib-size").value = p.imgSize;
    if ($("ib-upsampler")) $("ib-upsampler").checked = p.imgUpsampler;

    // Tamil -> English Dub
    if ($("wb-dub")) $("wb-dub").checked = p.dubVoice;

    // 3D Models
    if ($("wd-cleanup")) $("wd-cleanup").value = p.d3Cleanup;
    if ($("wd-faces")) $("wd-faces").value = p.d3Faces;
    if ($("wd-res")) $("wd-res").value = p.d3Res;
    if ($("wd-tex")) $("wd-tex").value = p.d3Tex;
    if ($("wd-preset-note")) {
      $("wd-preset-note").textContent = `${key.toUpperCase()} mode · ${p.d3Res} res · ${Number(p.d3Faces)/1000}k faces · ${p.d3Tex}px texture · Cleanup: ${p.d3Cleanup}`;
    }

    // Local Chat default model
    if ($("ai-model") && p.chatModel && [...$("ai-model").options].some((o) => o.value === p.chatModel)) $("ai-model").value = p.chatModel;

    try { localStorage.setItem("noirshot_studio_profile", key); } catch (_) {}
  }

  document.querySelectorAll("#studio-profile-bar .prof-btn").forEach((btn) => {
    btn.addEventListener("click", () => applyStudioProfile(btn.dataset.profile));
  });

  let saved = "balanced";
  try { saved = localStorage.getItem("noirshot_studio_profile") || "balanced"; } catch (_) {}
  applyStudioProfile(saved);
})();


// === PORTAL V3: 3 SEPARATE CHARTS, DIGITS-ONLY SSD, VERTICAL CHAT PRESETS ===
(() => {
  // 1. Move NOIRSHOT Prompt Preset switcher from horizontal chat bar -> vertical bottom of left chat sidebar
  function dockPromptPresetsVertically() {
    const chatSide = document.querySelector("#tab-ai .chat-side");
    if (!chatSide || chatSide.querySelector(".chat-preset-dock")) return;

    const selects = Array.from(document.querySelectorAll("#tab-ai select"));
    const presetSel = selects.find((s) =>
      Array.from(s.options || []).some((o) => /preset/i.test(o.textContent || ""))
    );
    if (!presetSel) return;

    const row = presetSel.closest(".row-inline") || presetSel.parentElement;
    if (!row || row.closest(".chat-side")) return;

    const dock = document.createElement("div");
    dock.className = "chat-preset-dock";
    dock.innerHTML = `<div class="chat-preset-dock-title">Prompt Presets</div>`;
    row.classList.add("chat-preset-vertical-row");
    dock.appendChild(row);
    chatSide.appendChild(dock);
  }
  dockPromptPresetsVertically();
  setTimeout(dockPromptPresetsVertically, 250);

  // 2. Digits-only SSD Temperatures (no graph / no bar)
  async function loadSsdDigits() {
    const grid = $("ssd-thermals-grid");
    const pill = $("ssd-driver-pill");
    if (!grid) return;
    grid.className = "ssd-digits-grid";
    try {
      const d = await api("/diagnostics/ssd-thermals");
      if (pill) pill.textContent = `${d.drive_count || 0} drives · drivetemp: ${d.drivetemp_loaded ? "ACTIVE" : "OFF"}`;
      const drives = d.drives || [];
      if (!drives.length) {
        grid.innerHTML = `<div class="muted">No NVMe or SATA drives detected.</div>`;
        return;
      }
      grid.innerHTML = drives.map((dr) => {
        const t = dr.temp_c;
        const col = t == null ? "#7f93ab" : t >= 60 ? "#ef4444" : t >= 48 ? "#f59e0b" : "#10b981";
        const mps = (dr.mounts || []).length ? dr.mounts.join(", ") : "Unmounted";
        return `
          <div class="ssd-digit-card">
            <div style="min-width:0">
              <div style="font-weight:700;font-size:0.78rem">${esc(dr.device)} <span class="muted">(${esc(dr.bus)})</span></div>
              <div class="muted" style="font-size:0.68rem;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(dr.model)}</div>
              <div class="muted" style="font-size:0.66rem">${esc(mps)}</div>
            </div>
            <div class="ssd-digit-val" style="color:${col}">${t != null ? `${t.toFixed(1)}°C` : "N/A"}</div>
          </div>`;
      }).join("");
    } catch (e) {
      grid.textContent = `SSD temp error: ${e.message}`;
    }
  }

  // 3. 3 Separate Crisp HiDPI Graphs: VRAM %, CPU %, System RAM %
  function drawSinglePercentChart(canvasId, values, color, fill) {
    const cv = $(canvasId);
    if (!cv) return;
    const rect = cv.getBoundingClientRect();
    const cssW = Math.max(240, Math.round(rect.width || cv.parentElement?.clientWidth || 340));
    const cssH = Math.max(165, Math.round(rect.height || 195));
    const dpr = Math.max(1, Math.min(3, window.devicePixelRatio || 1));
    if (cv.width !== Math.round(cssW * dpr) || cv.height !== Math.round(cssH * dpr)) {
      cv.width = Math.round(cssW * dpr);
      cv.height = Math.round(cssH * dpr);
    }
    const ctx = cv.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);

    const isLight = document.documentElement.dataset.theme === "daylight";
    const gridCol = isLight ? "rgba(15,23,42,0.09)" : "rgba(148,163,184,0.14)";
    const textCol = isLight ? "#475569" : "#8ea2bc";
    const padL = 38, padR = 12, padT = 14, padB = 18;
    const plotW = cssW - padL - padR;
    const plotH = cssH - padT - padB;

    ctx.font = "11px JetBrains Mono, monospace";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let i = 0; i <= 4; i++) {
      const frac = i / 4;
      const y = padT + plotH * frac;
      const val = Math.round(100 - 100 * frac);
      ctx.strokeStyle = gridCol;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(padL, Math.round(y) + 0.5);
      ctx.lineTo(cssW - padR, Math.round(y) + 0.5);
      ctx.stroke();
      ctx.fillStyle = textCol;
      ctx.fillText(`${val}%`, padL - 6, y);
    }

    if (!values.length) return;
    const pts = values.length === 1 ? [values[0], values[0]] : values;
    ctx.beginPath();
    pts.forEach((raw, i) => {
      const x = padL + (i / Math.max(1, pts.length - 1)) * plotW;
      const clamped = Math.max(0, Math.min(100, Number.isFinite(raw) ? raw : 0));
      const y = padT + plotH * (1 - clamped / 100);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = color;
    ctx.lineWidth = 2.4;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.stroke();

    ctx.lineTo(padL + plotW, padT + plotH);
    ctx.lineTo(padL, padT + plotH);
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();
  }

  window.drawLiveChart = function drawLiveChartV3() {
    if (!$("tab-radar")?.classList.contains("active")) return;
    const last = liveHist[liveHist.length - 1] || {};
    const vramVals = liveHist.map((pt) => Number(pt.vram_pct ?? ((pt.vram_used_gib / (pt.vram_total_gib || 16)) * 100)));
    const cpuVals = liveHist.map((pt) => Number(pt.cpu_percent || 0));
    const ramVals = liveHist.map((pt) => Number((pt.ram_used_gib / (pt.ram_total_gib || 32)) * 100));

    if ($("kpi-vram-val") && last.vram_used_gib != null) {
      $("kpi-vram-val").textContent = `${Number(last.vram_used_gib).toFixed(2)} / ${Number(last.vram_total_gib || 16).toFixed(0)}G`;
    }
    if ($("chart-vram-val") && last.vram_used_gib != null) {
      $("chart-vram-val").innerHTML = `<span style="color:#00e5ff">${Number(last.vram_used_gib).toFixed(2)} / ${Number(last.vram_total_gib || 16).toFixed(0)} GiB (${Math.round(vramVals[vramVals.length - 1] || 0)}%)</span>`;
    }
    if ($("chart-cpu-val") && last.cpu_percent != null) {
      $("chart-cpu-val").innerHTML = `<span style="color:#10b981">${Math.round(last.cpu_percent)}% · ${last.cpu_temp_c ?? "-"}°C</span>`;
    }
    if ($("chart-ram-val") && last.ram_used_gib != null) {
      $("chart-ram-val").innerHTML = `<span style="color:#a78bfa">${Number(last.ram_used_gib).toFixed(1)} / ${Number(last.ram_total_gib || 32).toFixed(0)} GiB (${Math.round(ramVals[ramVals.length - 1] || 0)}%)</span>`;
    }

    drawSinglePercentChart("live-canvas", vramVals, "#00e5ff", "rgba(0,229,255,0.12)");
    drawSinglePercentChart("cpu-canvas", cpuVals, "#10b981", "rgba(16,185,129,0.12)");
    drawSinglePercentChart("ram-canvas", ramVals, "#a78bfa", "rgba(167,139,250,0.12)");
  };

  const prevOv = $("btn-refresh-ov")?.onclick;
  if ($("btn-refresh-ov")) {
    $("btn-refresh-ov").onclick = async (...args) => {
      loadSsdDigits();
      if (typeof prevOv === "function") await prevOv(...args);
      window.drawLiveChart?.();
    };
  }
  document.querySelector('.nav-btn[data-tab="radar"]')?.addEventListener("click", () => {
    setTimeout(() => { loadSsdDigits(); window.drawLiveChart?.(); }, 60);
  });
  document.querySelector('.nav-btn[data-tab="ai"]')?.addEventListener("click", () => {
    setTimeout(dockPromptPresetsVertically, 40);
  });

  loadSsdDigits();
  window.drawLiveChart();
})();


// === PORTAL V4: FLOATING APPS POPOVER & AUTO-CLOSE ===
(() => {
  const dockBtn = $("btn-dock-toggle");
  const dockEl = $("dock-drawer") || $("studio-dock") || document.querySelector("[id*='dock'][class*='card'], [id*='dock-panel']");
  if (!dockBtn || !dockEl) return;

  dockEl.classList.add("dock-popover");
  dockEl.style.display = "none";

  function closeDock() {
    dockEl.style.display = "none";
    dockBtn.classList.remove("primary");
  }

  async function renderCompactDock() {
    dockEl.innerHTML = `<div class="muted" style="padding:6px">Checking studio apps...</div>`;
    try {
      const d = await api("/diagnostics/dock");
      const services = d.services || [];
      dockEl.innerHTML =
        `<div class="sec-head" style="margin-bottom:8px">` +
          `<div class="card-title" style="margin:0">STUDIO APPS</div>` +
          `<button class="btn btn-xs" id="dock-close-x" type="button">✕</button>` +
        `</div>` +
        `<div class="dock-popover-list">` +
        services.map((s) => {
          const on = !!s.online;
          const openBtn = on && s.url
            ? `<a class="btn ok btn-xs" href="${esc(s.url)}" target="_blank" rel="noopener">Open ↗</a>`
            : `<span class="muted" style="font-family:var(--mono);font-size:0.68rem">Standby</span>`;
          return `
            <div class="dock-pop-row">
              <div class="dock-pop-left">
                <span class="dock-dot ${on ? "on" : "off"}"></span>
                <div>
                  <div class="dock-pop-name">${esc(s.name)}</div>
                  <div class="dock-pop-port">:${esc(s.port)} · ${on ? "Online" : "0 VRAM"}</div>
                </div>
              </div>
              ${openBtn}
            </div>`;
        }).join("") +
        `</div>`;
      if ($("dock-close-x")) $("dock-close-x").onclick = closeDock;
    } catch (e) {
      dockEl.innerHTML = `<div class="muted">Apps check failed: ${esc(e.message)}</div>`;
    }
  }

  dockBtn.onclick = (e) => {
    e.stopPropagation();
    const isOpen = dockEl.style.display !== "none";
    if (isOpen) {
      closeDock();
    } else {
      dockEl.style.display = "block";
      dockBtn.classList.add("primary");
      renderCompactDock();
    }
  };

  // Auto-close popover when clicking outside, pressing Esc, or switching tabs
  document.addEventListener("click", (e) => {
    if (dockEl.style.display === "none") return;
    if (dockEl.contains(e.target) || dockBtn.contains(e.target)) return;
    closeDock();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeDock();
  });
  document.querySelectorAll(".nav-btn").forEach((b) => {
    b.addEventListener("click", closeDock);
  });
})();

// === PORTAL V5: REALTIME ACTIVE FLOW BAR ===
(() => {
  const escHtml = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  function fmtClock(sec) {
    const n = Math.max(0, Math.floor(Number(sec) || 0));
    const m = Math.floor(n / 60);
    const s = n % 60;
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }

  function ensureContainers() {
    let banner = document.getElementById("live-flow-banner");
    if (!banner) {
      const deck = document.getElementById("tab-deck");
      if (deck) {
        banner = document.createElement("div");
        banner.id = "live-flow-banner";
        banner.className = "flow-live-banner";
        const splitTarget =
          deck.querySelector(".split-2") ||
          document.getElementById("job-list")?.closest(".card, .split-2, .grid-2") ||
          deck.lastElementChild;
        if (splitTarget && splitTarget.parentElement) {
          splitTarget.parentElement.insertBefore(banner, splitTarget);
        } else {
          deck.appendChild(banner);
        }
      }
    }

    let topPill = document.getElementById("top-flow-pill");
    if (!topPill) {
      const topLeft =
        document.querySelector(".topbar .row-inline") ||
        document.querySelector(".topbar-left") ||
        document.querySelector("header .row-inline") ||
        document.querySelector(".topbar");
      if (topLeft) {
        topPill = document.createElement("button");
        topPill.id = "top-flow-pill";
        topPill.type = "button";
        topPill.className = "top-flow-pill";
        topPill.title = "Jump to active job progress";
        topPill.onclick = () => {
          document.querySelector('.nav-btn[data-tab="deck"]')?.click();
          document.getElementById("live-flow-banner")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        };
        topLeft.appendChild(topPill);
      }
    }
    return { banner, topPill };
  }

  let activeState = null;
  let lastSyncMs = 0;
  let wasActive = false;
  let lastActiveId = null;
  let clearDoneTimer = null;
  let pollTimer = null;
  let actionInFlight = false;

  async function fetchLiveFlow() {
    return await api("/jobs/active-live");
  }

  function buildControlsHtml(d) {
    const jid = escHtml(d.job_id || "");
    const dis = actionInFlight ? "disabled" : "";
    if (!d.active && d.queue_paused) {
      return `<span class="flow-ctrl-group">
        <button type="button" class="flow-ctrl-btn resume" data-flow-action="resume-queue" ${dis}>▶ Resume Queue</button>
      </span>`;
    }
    const isPaused = d.status === "paused" || (d.status === "queued" && d.queue_paused);
    const pauseOrResumeBtn = isPaused
      ? `<button type="button" class="flow-ctrl-btn resume" data-flow-action="resume" data-job-id="${jid}" ${dis}>▶ Resume</button>`
      : d.pause_pending
        ? `<button type="button" class="flow-ctrl-btn resume" data-flow-action="resume" data-job-id="${jid}" title="Pause armed after current stage — click to keep running" ${dis}>⏳ Pausing (Undo)</button>`
        : `<button type="button" class="flow-ctrl-btn pause" data-flow-action="pause" data-job-id="${jid}" title="Pause queue / pause cleanly after current stage" ${dis}>⏸ Pause</button>`;

    const stopLabel = d.cancel_pending ? "Stopping..." : "■ Stop";
    const stopBtn = `<button type="button" class="flow-ctrl-btn stop" data-flow-action="stop" data-job-id="${jid}" title="Stop immediately and free GPU VRAM" ${d.cancel_pending ? "disabled" : dis}>${stopLabel}</button>`;
    return `<span class="flow-ctrl-group">${pauseOrResumeBtn}${stopBtn}</span>`;
  }

  function renderFlowBanner(d) {
    const { banner, topPill } = ensureContainers();
    if (!banner) return;

    if (!d || !d.active) {
      if (d && d.queue_paused) {
        banner.className = "flow-live-banner visible tone-paused";
        banner.innerHTML = `
          <div class="flow-head">
            <div class="flow-title-wrap">
              <span class="flow-live-dot"></span>
              <span class="flow-wf-badge">QUEUE PAUSED</span>
              <span class="flow-slug">All approved flows are held</span>
            </div>
            <div class="flow-metrics">${buildControlsHtml(d)}</div>
          </div>
          <div class="flow-subline">
            <div class="flow-subline-text">↳ Click <strong>Resume Queue</strong> whenever you want approved jobs to start running again.</div>
          </div>`;
        if (topPill) {
          topPill.classList.add("visible");
          topPill.innerHTML = `<span class="flow-live-dot" style="width:7px;height:7px;background:#f59e0b;animation:none"></span><span>QUEUE PAUSED</span>`;
        }
        return;
      }

      if (topPill) topPill.classList.remove("visible");
      if (wasActive && lastActiveId && d && d.latest_id === lastActiveId) {
        const ok = d.latest_status === "completed";
        const cancelled = d.latest_status === "cancelled";
        banner.className = `flow-live-banner visible ${ok ? "tone-done" : (cancelled ? "tone-paused" : "tone-failed")}`;
        const badgeTxt = ok ? "COMPLETED" : (cancelled ? "STOPPED" : escHtml((d.latest_status || "DONE").toUpperCase()));
        const subTxt = ok
          ? "Flow finished cleanly — refreshed job list & Latest Files preview."
          : cancelled
            ? "Stopped by user and VRAM cleared — click Retry on the job card anytime to resume."
            : "Job failed — inspect card details below.";
        banner.innerHTML = `
          <div class="flow-head">
            <div class="flow-title-wrap">
              <span class="flow-live-dot"></span>
              <span class="flow-wf-badge">${badgeTxt}</span>
              <span class="flow-slug">${escHtml(d.latest_slug || lastActiveId)}</span>
            </div>
            <div class="flow-metrics"><span class="flow-pct-pill">${ok ? "100%" : badgeTxt}</span></div>
          </div>
          <div class="flow-bar-track"><div class="flow-bar-fill"></div></div>
          <div class="flow-subline"><div class="flow-subline-text">↳ ${subTxt}</div></div>`;
        clearTimeout(clearDoneTimer);
        clearDoneTimer = setTimeout(() => {
          banner.classList.remove("visible");
        }, 6000);
      } else if (!clearDoneTimer) {
        banner.classList.remove("visible");
      }
      return;
    }

    clearTimeout(clearDoneTimer);
    clearDoneTimer = null;

    const isPaused = d.status === "paused" || (d.status === "queued" && d.queue_paused);
    const tone = isPaused ? "tone-paused" : `tone-${d.workflow_color || "cyan"}`;
    const liveElapsed = isPaused
      ? (Number(d.elapsed_s) || 0)
      : (Number(d.elapsed_s) || 0) + Math.max(0, (Date.now() - lastSyncMs) / 1000);
    const pctText = isPaused
      ? "PAUSED"
      : d.cancel_pending
        ? "STOPPING"
        : d.indeterminate
          ? (d.status === "queued" ? "QUEUED" : "ACTIVE")
          : `${d.percent}%`;
    const stepInfo = (d.sd_steps && Number(d.sd_steps) > 0)
      ? `Step ${d.sd_step ?? 0}/${d.sd_steps}`
      : (d.stage_label || "");
    const etaInfo = d.sd_eta_s ? ` · ETA ${fmtClock(d.sd_eta_s)}` : "";
    const stepsHtml = (d.flow_steps || [])
      .map((st, idx) => {
        const icon = st.state === "done" ? "✓ " : (st.state === "active" ? "● " : "");
        const arrow = idx > 0 ? `<span class="flow-step-arrow">→</span>` : "";
        return `${arrow}<span class="flow-step-pill ${escHtml(st.state || "pending")}">${icon}${escHtml(st.label)}</span>`;
      })
      .join("");

    const ageLabel = isPaused
      ? "paused"
      : d.log_age_s != null
        ? (d.stale ? `quiet ${Math.round(d.log_age_s)}s · heavy load/compile or stalled` : `updated ${Math.round(d.log_age_s)}s ago`)
        : "live";

    banner.className = `flow-live-banner visible ${tone}`;
    banner.innerHTML = `
      <div class="flow-head">
        <div class="flow-title-wrap">
          <span class="flow-live-dot"></span>
          <span class="flow-wf-badge">${escHtml(d.workflow_label)}</span>
          <span class="flow-slug">${escHtml(d.project_slug || d.job_id)}</span>
          <span class="flow-stage-chip">· ${escHtml(stepInfo)}${escHtml(etaInfo)}</span>
        </div>
        <div class="flow-metrics">
          ${buildControlsHtml(d)}
          <span id="flow-live-clock">${fmtClock(liveElapsed)}</span>
          <span class="flow-pct-pill">${escHtml(pctText)}</span>
        </div>
      </div>
      <div class="flow-steps-row">${stepsHtml}</div>
      <div class="flow-bar-track">
        <div class="flow-bar-fill ${d.indeterminate && !isPaused ? "indeterminate" : ""}" style="${d.indeterminate && !isPaused ? "" : `width:${Math.max(5, Math.min(100, Number(d.percent) || 12))}%`}"></div>
      </div>
      <div class="flow-subline ${d.stale ? "stale" : ""}">
        <div class="flow-subline-text" title="${escHtml(d.log_line || "")}">
          ↳ <span class="flow-subline-src">[${escHtml(d.log_source || "Worker")}]</span>${escHtml(d.log_line || "Working...")}
        </div>
        <div class="flow-subline-age">${escHtml(ageLabel)}</div>
      </div>`;

    if (topPill) {
      topPill.classList.add("visible");
      topPill.innerHTML = `<span class="flow-live-dot" style="width:7px;height:7px"></span><span>${escHtml(d.workflow_label)} · ${escHtml(pctText)} · ${fmtClock(liveElapsed)}</span>`;
    }
  }

  setInterval(() => {
    if (document.hidden || !activeState || !activeState.active || activeState.status === "paused") return;
    if (activeState.status === "queued" && activeState.queue_paused) return;
    const liveElapsed = (Number(activeState.elapsed_s) || 0) + Math.max(0, (Date.now() - lastSyncMs) / 1000);
    const clk = document.getElementById("flow-live-clock");
    if (clk) clk.textContent = fmtClock(liveElapsed);
    const pill = document.getElementById("top-flow-pill");
    if (pill && pill.classList.contains("visible")) {
      const pctText = activeState.cancel_pending
        ? "STOPPING"
        : activeState.indeterminate
          ? (activeState.status === "queued" ? "QUEUED" : "ACTIVE")
          : `${activeState.percent}%`;
      pill.innerHTML = `<span class="flow-live-dot" style="width:7px;height:7px"></span><span>${escHtml(activeState.workflow_label)} · ${escHtml(pctText)} · ${fmtClock(liveElapsed)}</span>`;
    }
  }, 1000);

  async function pollActiveFlow(force = false) {
    clearTimeout(pollTimer);
    if (!force && document.hidden) {
      pollTimer = setTimeout(() => pollActiveFlow(false), 10000);
      return;
    }
    try {
      const d = await fetchLiveFlow();
      const nowActive = !!d.active;
      const transitionedDone = wasActive && !nowActive;
      const statusChanged = nowActive && activeState && (
        activeState.status !== d.status ||
        activeState.stage_name !== d.stage_name ||
        activeState.pause_pending !== d.pause_pending ||
        activeState.cancel_pending !== d.cancel_pending
      );

      activeState = d;
      lastSyncMs = Date.now();
      renderFlowBanner(d);

      if (nowActive) {
        wasActive = true;
        lastActiveId = d.job_id;
        if (statusChanged && typeof loadJobs === "function") loadJobs();
      } else if (transitionedDone) {
        wasActive = false;
        if (typeof loadJobs === "function") loadJobs();
        if (typeof loadLatestOutputs === "function") loadLatestOutputs();
      }
      pollTimer = setTimeout(pollActiveFlow, nowActive ? 2000 : 7000);
    } catch (_) {
      pollTimer = setTimeout(pollActiveFlow, 5000);
    }
  }

  document.addEventListener("click", async (e) => {
    const ctrlBtn = e.target?.closest?.("[data-flow-action]");
    if (ctrlBtn) {
      const act = ctrlBtn.dataset.flowAction;
      const jid = ctrlBtn.dataset.jobId || "";
      if (actionInFlight) return;
      actionInFlight = true;
      ctrlBtn.disabled = true;
      try {
        if (act === "pause" && jid) {
          await api(`/jobs/${encodeURIComponent(jid)}/pause`, { method: "POST" });
        } else if (act === "resume" && jid) {
          await api(`/jobs/${encodeURIComponent(jid)}/resume`, { method: "POST" });
        } else if (act === "resume-queue") {
          await api("/worker/resume", { method: "POST" });
        } else if (act === "stop" && jid) {
          ctrlBtn.textContent = "Stopping...";
          await api(`/jobs/${encodeURIComponent(jid)}/stop`, { method: "POST" });
        }
      } catch (err) {
        console.error("Flow control error:", err);
      } finally {
        actionInFlight = false;
        setTimeout(() => {
          pollActiveFlow(true);
          if (typeof loadJobs === "function") loadJobs();
        }, 350);
      }
      return;
    }

    const btn = e.target?.closest?.("button");
    if (!btn) return;
    const txt = (btn.textContent || "").toLowerCase();
    if (txt.includes("approve") || txt.includes("retry") || btn.id === "btn-refresh-jobs") {
      setTimeout(pollActiveFlow, 450);
      setTimeout(pollActiveFlow, 2000);
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) pollActiveFlow(true);
  });

  pollActiveFlow(true);
})();


// === MISSION CENTER MAX-DETAIL SYSTEM MONITOR ===
(() => {
  const MAX_PTS = 60;
  const hist = [];
  let mcTimer = null;
  let mcRateMs = 1000;
  let inFlight = false;

  const el = (id) => document.getElementById(id);
  const fmtRate = (kbps) => {
    const v = Number(kbps) || 0;
    return v >= 1024 ? `${(v / 1024).toFixed(2)} MB/s` : `${v.toFixed(1)} KB/s`;
  };
  const fmtGiB = (v) => (v == null || Number.isNaN(Number(v)) ? "-" : `${Number(v).toFixed(2)} GiB`);

  function drawAreaChart(canvasId, seriesList, yMax, borderRgb) {
    const cv = el(canvasId);
    if (!cv) return;
    const dpr = Math.max(1, window.devicePixelRatio || 1);
    const W = cv.clientWidth || 520;
    const H = cv.clientHeight || 130;
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
      cv.width = Math.round(W * dpr);
      cv.height = Math.round(H * dpr);
    }
    const ctx = cv.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);

    // Background + Mission Center 10x4 grid
    ctx.fillStyle = "rgba(8, 11, 16, 0.72)";
    ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = `rgba(${borderRgb}, 0.16)`;
    ctx.lineWidth = 1;
    for (let i = 1; i < 10; i++) {
      const x = Math.round((W / 10) * i) + 0.5;
      ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke();
    }
    for (let j = 1; j < 4; j++) {
      const y = Math.round((H / 4) * j) + 0.5;
      ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke();
    }

    const n = hist.length;
    if (n < 2) {
      ctx.strokeStyle = `rgba(${borderRgb}, 0.55)`;
      ctx.strokeRect(0.5, 0.5, W - 1, H - 1);
      return;
    }

    const stepX = W / (MAX_PTS - 1);
    const startX = W - (n - 1) * stepX;

    for (const s of seriesList) {
      const pts = [];
      for (let i = 0; i < n; i++) {
        const val = Math.max(0, Math.min(yMax, Number(s.get(hist[i])) || 0));
        const x = startX + i * stepX;
        const y = H - 2 - (val / yMax) * (H - 6);
        pts.push([x, y]);
      }
      if (s.fill) {
        const grad = ctx.createLinearGradient(0, 0, 0, H);
        grad.addColorStop(0, s.fillTop || s.fill);
        grad.addColorStop(1, s.fillBot || "rgba(0,0,0,0.02)");
        ctx.beginPath();
        ctx.moveTo(pts[0][0], H);
        for (const [x, y] of pts) ctx.lineTo(x, y);
        ctx.lineTo(pts[pts.length - 1][0], H);
        ctx.closePath();
        ctx.fillStyle = grad;
        ctx.fill();
      }
      ctx.save();
      ctx.strokeStyle = s.color;
      ctx.lineWidth = s.width || 1.8;
      if (s.dashed) ctx.setLineDash([5, 4]);
      ctx.beginPath();
      pts.forEach(([x, y], idx) => (idx === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)));
      ctx.stroke();
      ctx.restore();
    }

    ctx.strokeStyle = `rgba(${borderRgb}, 0.65)`;
    ctx.lineWidth = 1;
    ctx.strokeRect(0.5, 0.5, W - 1, H - 1);
  }

  function renderMcDeck(m) {
    if (!m || !el("mc-perf-deck")) return;
    hist.push(m);
    if (hist.length > MAX_PTS) hist.shift();

    const vTot = Number(m.vram_total_gib) || 16;
    const gTot = Number(m.gtt_total_gib) || 15.6;
    const rTot = Number(m.ram_total_gib) || 32;
    const vUsed = Number(m.vram_used_gib) || 0;
    const gUsed = Number(m.gtt_used_gib) || 0;
    const rUsed = Number(m.ram_used_gib) || 0;
    const gpuPct = Number(m.gpu_percent) || 0;
    const cpuPct = Number(m.cpu_percent) || 0;
    const ramPct = (rUsed / rTot) * 100;

    // Update top HUD pills too so header stays in sync when on Tab 03
    if (el("p-gpu")) el("p-gpu").textContent = `GPU ${Math.round(gpuPct)}%`;
    if (el("p-vram")) el("p-vram").textContent = `VRAM ${vUsed.toFixed(2)}/${vTot.toFixed(0)}G`;
    if (el("p-cpu")) el("p-cpu").textContent = `CPU ${cpuPct.toFixed(0)}%`;
    if (el("p-temp")) el("p-temp").textContent = `GPU ${m.gpu_edge_c ?? "-"}°C · CPU ${m.cpu_temp_c ?? "-"}°C`;

    // Chart headers
    if (el("mc-lbl-gpu")) el("mc-lbl-gpu").textContent = `${Math.round(gpuPct)}%`;
    if (el("mc-lbl-vram")) el("mc-lbl-vram").textContent = `${vUsed.toFixed(2)} / ${vTot.toFixed(1)} GiB · GTT ${gUsed.toFixed(2)} GiB`;
    if (el("mc-lbl-cpu")) el("mc-lbl-cpu").textContent = `${cpuPct.toFixed(1)}% · ${m.cpu_freq_ghz ?? "-"} GHz`;
    if (el("mc-lbl-ram")) el("mc-lbl-ram").textContent = `${rUsed.toFixed(2)} / ${rTot.toFixed(1)} GiB (${Math.round(ramPct)}%)`;

    // Right-hand Mission Center readout
    if (el("mc-s-util")) el("mc-s-util").textContent = `${Math.round(gpuPct)}%`;
    if (el("mc-s-sclk")) el("mc-s-sclk").textContent = `${m.gpu_sclk_ghz != null ? m.gpu_sclk_ghz.toFixed(2) : "-"} GHz / ${m.gpu_sclk_max_ghz != null ? m.gpu_sclk_max_ghz.toFixed(2) : "-"} GHz`;
    if (el("mc-s-pwr")) el("mc-s-pwr").textContent = `${m.gpu_power_w != null ? Math.round(m.gpu_power_w) : "-"} W / ${m.gpu_power_cap_w != null ? Math.round(m.gpu_power_cap_w) : "-"} W`;
    if (el("mc-s-vram")) el("mc-s-vram").textContent = `${vUsed.toFixed(2)} GiB / ${vTot.toFixed(1)} GiB`;
    if (el("mc-s-gtt")) {
      const gTxt = gUsed < 1 ? `${Math.round(gUsed * 1024)} MiB` : `${gUsed.toFixed(2)} GiB`;
      el("mc-s-gtt").textContent = `${gTxt} / ${gTot.toFixed(1)} GiB`;
    }
    if (el("mc-s-mclk")) el("mc-s-mclk").textContent = `${m.gpu_mclk_ghz != null ? m.gpu_mclk_ghz.toFixed(2) : "-"} GHz / ${m.gpu_mclk_max_ghz != null ? m.gpu_mclk_max_ghz.toFixed(2) : "-"} GHz`;
    if (el("mc-s-temp")) el("mc-s-temp").textContent = `${m.gpu_edge_c != null ? Math.round(m.gpu_edge_c) : "-"} °C`;
    if (el("mc-s-temp-sub")) {
      const memT = m.gpu_mem_c != null ? `${Math.round(m.gpu_mem_c)}°C` : "-";
      el("mc-s-temp-sub").textContent = `Hotspot ${m.gpu_hotspot_c != null ? Math.round(m.gpu_hotspot_c) : "-"}°C · VRAM ${memT} · Fan ${m.gpu_fan_rpm ?? 0} RPM`;
    }
    if (el("mc-s-cpu")) el("mc-s-cpu").textContent = `${m.cpu_freq_ghz != null ? m.cpu_freq_ghz.toFixed(2) : "-"} GHz · ${m.cpu_temp_c != null ? m.cpu_temp_c.toFixed(1) : "-"} °C`;
    if (el("mc-s-mem-sub")) el("mc-s-mem-sub").textContent = `Cache ${fmtGiB(m.ram_cached_gib)} · Swap ${m.swap_used_gib ?? 0}/${m.swap_total_gib ?? 0}G · Load ${m.load_avg || "-"}`;
    if (el("mc-k-pcie-cur")) el("mc-k-pcie-cur").textContent = m.gpu_pcie_cur || "-";
    if (el("mc-k-pcie-max")) el("mc-k-pcie-max").textContent = m.gpu_pcie_max || "-";
    if (el("mc-k-pci-slot")) el("mc-k-pci-slot").textContent = m.gpu_pci_slot || "-";
    if (el("mc-k-driver")) el("mc-k-driver").textContent = m.gpu_driver || "amdgpu";

    // Draw HiDPI charts
    drawAreaChart("mc-cv-gpu", [
      { get: (pt) => pt.gpu_percent, color: "#ef4444", fill: true, fillTop: "rgba(239,68,68,0.34)", fillBot: "rgba(239,68,68,0.03)" },
    ], 100, "239, 68, 68");

    drawAreaChart("mc-cv-vram", [
      { get: (pt) => pt.vram_used_gib, color: "#ef4444", fill: true, fillTop: "rgba(239,68,68,0.28)", fillBot: "rgba(239,68,68,0.02)" },
      { get: (pt) => pt.gtt_used_gib, color: "#38bdf8", dashed: true, width: 1.7 },
    ], Math.max(vTot, gTot), "239, 68, 68");

    drawAreaChart("mc-cv-cpu", [
      { get: (pt) => pt.cpu_percent, color: "#10b981", fill: true, fillTop: "rgba(16,185,129,0.30)", fillBot: "rgba(16,185,129,0.02)" },
    ], 100, "16, 185, 129");

    drawAreaChart("mc-cv-ram", [
      { get: (pt) => ((Number(pt.ram_used_gib) || 0) / (Number(pt.ram_total_gib) || 32)) * 100, color: "#3b82f6", fill: true, fillTop: "rgba(59,130,246,0.30)", fillBot: "rgba(59,130,246,0.02)" },
    ], 100, "59, 130, 246");

    // Drives (digits-only temps + live I/O)
    const dGrid = el("mc-disks-grid");
    if (dGrid && Array.isArray(m.disks)) {
      dGrid.innerHTML = m.disks.map((d) => {
        const tc = d.temp_c;
        const tCls = tc != null && tc >= 60 ? "hot" : (tc != null && tc >= 48 ? "warm" : "");
        return `<div class="mc-disk-pill">
          <div class="mc-disk-top">
            <strong>${esc(d.name)} <span class="muted">(${esc(d.bus)})</span></strong>
            <span class="mc-disk-temp ${tCls}">${tc != null ? tc.toFixed(1) + "°C" : "N/A"}</span>
          </div>
          <div class="mc-disk-meta">${esc(d.model)} · ${d.size_gb} GB</div>
          <div class="mc-disk-meta">Busy ${d.busy_pct}% · R ${d.read_mb_s} · W ${d.write_mb_s} MB/s</div>
        </div>`;
      }).join("");
    }

    // Network
    const nGrid = el("mc-net-grid");
    if (nGrid && Array.isArray(m.net)) {
      nGrid.innerHTML = m.net.length ? m.net.map((n) => `
        <div class="mc-net-pill">
          <div class="mc-disk-top">
            <strong>${esc(n.iface)}</strong>
            <span class="muted" style="font-size:0.7rem">${esc(n.state.toUpperCase())}</span>
          </div>
          <div class="mc-disk-meta">R: ${fmtRate(n.rx_kb_s)} · S: ${fmtRate(n.tx_kb_s)}</div>
        </div>`).join("") : `<div class="muted" style="font-size:0.75rem">No active interfaces</div>`;
    }
  }

  async function mcTick() {
    if (inFlight || document.hidden) return;
    const panel = el("tab-radar");
    if (!panel || !panel.classList.contains("active")) return;
    inFlight = true;
    try {
      const m = await api("/diagnostics/live");
      renderMcDeck(m);
      if (typeof window.applyLiveMetrics === "function") window.applyLiveMetrics(m);
    } catch (e) {
      console.error("mcTick:", e);
    } finally {
      inFlight = false;
    }
  }

  function syncMcTimer() {
    if (mcTimer) { clearInterval(mcTimer); mcTimer = null; }
    const panel = el("tab-radar");
    const active = !!(panel && panel.classList.contains("active") && mcRateMs > 0 && !document.hidden);
    window.__mcLiveActive = active;
    if (!active) return;
    mcTick();
    mcTimer = setInterval(mcTick, mcRateMs);
  }

  // Rate buttons
  document.querySelectorAll(".mc-rate-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".mc-rate-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      mcRateMs = Number(btn.dataset.rate) || 0;
      syncMcTimer();
    });
  });

  // Auto-start when entering 03 // System Monitor, auto-pause immediately on leaving
  const radarPanel = el("tab-radar");
  if (radarPanel) {
    const obs = new MutationObserver(syncMcTimer);
    obs.observe(radarPanel, { attributes: true, attributeFilter: ["class"] });
    document.addEventListener("visibilitychange", syncMcTimer);
    if (radarPanel.classList.contains("active")) syncMcTimer();
  }
})();


// === LOCAL LLM IDLE / AUTO-SYNC ===
async function syncLocalLlmIdleState() {
  const sel = $("ai-model");
  const promptEl = $("ai-prompt");
  const sendBtn = $("btn-run-ai");
  const compBtn = $("btn-compress-mem");
  const unloadEl = $("ai-unload");
  const banner = $("ai-idle-banner");
  const meta = $("ai-meta");
  if (!sel) return;

  let models = [];
  try {
    const data = await api("/models");
    models = Array.isArray(data.llm_models) ? data.llm_models.filter(Boolean) : [];
  } catch (_) {
    models = [];
  }

  if (!models.length) {
    sel.innerHTML = `<option value="">No local LLM installed (Idle)</option>`;
    sel.value = "";
    sel.disabled = true;
    if (promptEl) {
      promptEl.disabled = true;
      promptEl.placeholder = "Local AI is idle — pull an Ollama model later to chat.";
    }
    if (sendBtn) { sendBtn.disabled = true; sendBtn.title = "No local LLM installed"; }
    if (compBtn) { compBtn.disabled = true; compBtn.title = "No local LLM installed"; }
    if (unloadEl) unloadEl.disabled = true;
    if (banner) banner.style.display = "";
    if (meta && !meta.textContent.trim()) meta.textContent = "Status: Idle (no local LLM installed · 0 MB VRAM)";
  } else {
    const prev = sel.value;
    sel.innerHTML = models.map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join("");
    if (models.includes(prev)) sel.value = prev;
    sel.disabled = false;
    if (promptEl) {
      promptEl.disabled = false;
      promptEl.placeholder = "Continue this project chat...";
    }
    if (sendBtn) { sendBtn.disabled = false; sendBtn.title = ""; }
    if (compBtn) { compBtn.disabled = false; compBtn.title = ""; }
    if (unloadEl) unloadEl.disabled = false;
    if (banner) banner.style.display = "none";
  }
}
syncLocalLlmIdleState();


// === PASS 4B: IMAGE STUDIO (DATASETS, LORAS, FLUX 3 KLEIN BATCH & EDIT) ===
(() => {
  if (!$("gen-pane-image")) return;

  async function pollImageJob(job, msgEl, label) {
    let cur = job;
    for (let i = 0; i < 600; i++) {
      await new Promise((r) => setTimeout(r, 1500));
      cur = await api(`/jobs/${job.id}`);
      if (cur.status === "completed") return cur;
      if (cur.status === "failed" || cur.status === "cancelled" || cur.status === "rejected") {
        throw new Error(cur.error || `${label} ${cur.status}`);
      }
      if (msgEl) msgEl.textContent = `${label} (${cur.id}): ${cur.status}...`;
    }
    throw new Error(`${label} timed out while polling`);
  }

  function parsePresetSize(val) {
    const parts = String(val || "1024x1024").split("x").map(Number);
    return (parts[0] && parts[1]) ? [parts[0], parts[1]] : [1024, 1024];
  }

  function fillLoraSelect(selId, items) {
    const sel = $(selId);
    if (!sel) return;
    const prev = sel.value;
    sel.innerHTML = `<option value="">None</option>` +
      items.map((l) => `<option value="${esc(l.name)}">${esc(l.name)} (${l.size_mb} MB)</option>`).join("");
    if (items.some((l) => l.name === prev)) sel.value = prev;
  }

  async function refreshImageTopStatus() {
    let comfyTxt = "ComfyUI offline";
    try {
      const s = await api("/comfyui/status");
      const badge = $("img-comfy-badge");
      if (badge) {
        badge.textContent = s.online ? "ONLINE :8188" : "STANDBY";
        badge.classList.toggle("ok", !!s.online);
      }
      const vram = s.gpu_vram_used_mb != null ? `VRAM ${(s.gpu_vram_used_mb / 1024).toFixed(2)} GiB` : "VRAM n/a";
      comfyTxt = s.online ? `ComfyUI v${s.version || "?"} online · ${vram}` : `ComfyUI standby · ${vram}`;
    } catch (_) {}

    let trainerTxt = "Trainer: Not installed yet";
    try {
      const t = await api("/trainer/status");
      const tb = $("img-trainer-badge");
      const btn = $("btn-trainer-launch");
      if (t.installed) {
        if (tb) tb.textContent = t.online ? "Trainer ONLINE :8888" : "Trainer Ready";
        if (btn) { btn.disabled = false; btn.title = `Launch Unsloth Studio (:8888) from ${t.env_dir || "/mnt/ai_vault/training/envs/unsloth"}`; }
        trainerTxt = t.online ? `Trainer online (:8888)` : `Trainer ready (${t.env_dir || "/mnt/ai_vault/training/envs/unsloth"})`;
      } else {
        if (tb) tb.textContent = "Not installed yet";
        if (btn) { btn.disabled = true; btn.title = `Unsloth Studio not installed yet (${t.env_dir || "/mnt/ai_vault/training/envs/unsloth"})`; }
        trainerTxt = `Trainer: Not installed yet (${t.training_root || "/mnt/ai_vault/training"})`;
      }
    } catch (_) {}

    if ($("img-status-line")) $("img-status-line").textContent = `${comfyTxt} · ${trainerTxt}`;
  }

  async function refreshImageLoras() {
    try {
      const res = await api("/images/loras");
      const items = res.items || [];
      if ($("img-lora-count")) $("img-lora-count").textContent = `${items.length} LoRA${items.length === 1 ? "" : "s"}`;
      fillLoraSelect("ib-lora", items);
      fillLoraSelect("ie-lora", items);
      const box = $("img-loras-list");
      if (box) {
        box.innerHTML = items.length
          ? items.map((l) => `<span class="chip" style="margin-right:6px">${esc(l.name)} · ${l.size_mb} MB</span>`).join("")
          : `<span class="muted">None installed yet — drop trained <code>.safetensors</code> files into <code>/mnt/ai_vault/models/ComfyUI/loras/</code>.</span>`;
      }
    } catch (e) {
      if ($("img-loras-list")) $("img-loras-list").textContent = `ERR: ${e.message}`;
    }
  }

  async function loadDatasetDetail(name) {
    const sum = $("ds-summary");
    const box = $("ds-items");
    if (!name) {
      if (sum) sum.textContent = "0 images · 0 captioned · 0 missing (recommended: 10–50 images per LoRA).";
      if (box) box.innerHTML = "";
      return;
    }
    try {
      const ds = await api(`/images/datasets/${encodeURIComponent(name)}`);
      if (sum) {
        const rec = ds.images < 10 ? "below recommended 10–50" : (ds.images > 50 ? "above recommended 10–50" : "within recommended 10–50");
        sum.textContent = `${ds.images} image${ds.images === 1 ? "" : "s"} · ${ds.captioned} captioned · ${ds.missing_captions} missing (${rec}).`;
      }
      if (!box) return;
      if (!ds.items || !ds.items.length) {
        box.innerHTML = `<div class="muted">Dataset is empty — upload training images above.</div>`;
        return;
      }
      box.innerHTML = ds.items.map((it) => `
        <div style="display:flex;gap:10px;align-items:flex-start;padding:8px;border:1px solid rgba(255,255,255,0.08);border-radius:6px;margin-bottom:6px">
          <img src="${esc(it.url)}" alt="${esc(it.filename)}" style="width:64px;height:64px;object-fit:cover;border-radius:4px;flex-shrink:0" />
          <div style="flex:1;min-width:0">
            <div style="display:flex;justify-content:space-between;gap:8px;align-items:center;margin-bottom:4px">
              <strong style="font-size:0.78rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(it.filename)}</strong>
              <span class="chip" style="font-size:0.62rem">${it.has_caption ? "CAPTIONED" : "MISSING"}</span>
            </div>
            <div class="row-inline" style="gap:6px">
              <input class="inp ds-cap-inp" data-file="${esc(it.filename)}" value="${esc(it.caption)}" placeholder="Describe subject/style for LoRA training..." style="flex:1" />
              <button class="btn ds-cap-save" data-file="${esc(it.filename)}" type="button">Save Caption</button>
            </div>
          </div>
        </div>
      `).join("");
      box.querySelectorAll(".ds-cap-save").forEach((btn) => {
        btn.onclick = async () => {
          const fn = btn.dataset.file;
          const inp = Array.from(box.querySelectorAll(".ds-cap-inp")).find((x) => x.dataset.file === fn);
          const cap = inp ? inp.value : "";
          btn.disabled = true;
          try {
            await api(`/images/datasets/${encodeURIComponent(name)}/caption`, {
              method: "POST",
              body: JSON.stringify({ filename: fn, caption: cap }),
            });
            if ($("ds-msg")) $("ds-msg").textContent = `Saved caption for ${fn}`;
            await loadDatasetDetail(name);
          } catch (e) {
            if ($("ds-msg")) $("ds-msg").textContent = `ERR: ${e.message}`;
          } finally {
            btn.disabled = false;
          }
        };
      });
    } catch (e) {
      if ($("ds-msg")) $("ds-msg").textContent = `ERR: ${e.message}`;
    }
  }

  async function refreshDatasets(selectName) {
    const sel = $("ds-select");
    if (!sel) return;
    try {
      const res = await api("/images/datasets");
      const items = res.items || [];
      const prev = selectName || sel.value;
      if (!items.length) {
        sel.innerHTML = `<option value="">No datasets yet — create one</option>`;
        await loadDatasetDetail("");
        return;
      }
      sel.innerHTML = items.map((d) => `<option value="${esc(d.name)}">${esc(d.name)} (${d.images} img, ${d.captioned} cap)</option>`).join("");
      const active = items.some((d) => d.name === prev) ? prev : items[0].name;
      sel.value = active;
      await loadDatasetDetail(active);
    } catch (e) {
      if ($("ds-msg")) $("ds-msg").textContent = `ERR: ${e.message}`;
    }
  }

  async function refreshImageGallery() {
    const grid = $("img-gallery");
    if (!grid) return;
    try {
      const res = await api("/images/library?limit=24");
      const items = res.items || [];
      if (!items.length) {
        grid.innerHTML = `<div class="muted">No generated or edited images yet.</div>`;
        return;
      }
      grid.innerHTML = items.map((it) => `
        <div style="border:1px solid rgba(255,255,255,0.08);border-radius:6px;overflow:hidden;background:rgba(0,0,0,0.22)">
          <a href="${esc(it.url)}" target="_blank" rel="noopener">
            <img src="${esc(it.url)}" alt="${esc(it.name)}" style="width:100%;aspect-ratio:1/1;object-fit:cover;display:block" />
          </a>
          <div style="padding:6px">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:4px">
              <span class="chip" style="font-size:0.6rem">${esc(it.tag)}</span>
              <span class="muted" style="font-size:0.62rem">${it.size_mb} MB</span>
            </div>
            <div class="muted" style="font-size:0.66rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;margin-top:3px" title="${esc(it.name)}">${esc(it.name)}</div>
          </div>
        </div>
      `).join("");
    } catch (e) {
      grid.innerHTML = `<div class="muted">ERR: ${esc(e.message)}</div>`;
    }
  }

  window.refreshImageStudio = () => Promise.all([
    refreshImageTopStatus(),
    refreshImageLoras(),
    refreshDatasets(),
    refreshImageGallery(),
  ]);

  if ($("ib-lora-strength")) $("ib-lora-strength").oninput = () => { if ($("ib-lora-val")) $("ib-lora-val").textContent = $("ib-lora-strength").value; };
  if ($("ie-lora-strength")) $("ie-lora-strength").oninput = () => { if ($("ie-lora-val")) $("ie-lora-val").textContent = $("ie-lora-strength").value; };

  if ($("btn-img-refresh-all")) $("btn-img-refresh-all").onclick = () => window.refreshImageStudio();
  if ($("btn-img-refresh-loras")) $("btn-img-refresh-loras").onclick = () => refreshImageLoras();
  if ($("btn-img-refresh-gallery")) $("btn-img-refresh-gallery").onclick = () => refreshImageGallery();

  if ($("btn-img-launch-comfy")) {
    $("btn-img-launch-comfy").onclick = async () => {
      $("btn-img-launch-comfy").disabled = true;
      $("img-top-msg").textContent = "Freeing VRAM and launching ComfyUI (:8188)...";
      try {
        const s = await api("/comfyui/launch", { method: "POST" });
        $("img-top-msg").textContent = s.online ? "ComfyUI online (:8188)." : "ComfyUI launch requested.";
      } catch (e) { $("img-top-msg").textContent = `ERR: ${e.message}`; }
      finally { $("btn-img-launch-comfy").disabled = false; refreshImageTopStatus(); }
    };
  }
  if ($("btn-img-free-comfy")) {
    $("btn-img-free-comfy").onclick = async () => {
      $("btn-img-free-comfy").disabled = true;
      $("img-top-msg").textContent = "Unloading ComfyUI models...";
      try {
        const r = await api("/comfyui/free-vram", { method: "POST" });
        $("img-top-msg").textContent = r.ok ? "ComfyUI VRAM freed." : (r.reason || "ComfyUI offline.");
      } catch (e) { $("img-top-msg").textContent = `ERR: ${e.message}`; }
      finally { $("btn-img-free-comfy").disabled = false; refreshImageTopStatus(); }
    };
  }
  if ($("btn-img-stop-comfy")) {
    $("btn-img-stop-comfy").onclick = async () => {
      $("btn-img-stop-comfy").disabled = true;
      $("img-top-msg").textContent = "Stopping ComfyUI (:8188)...";
      try {
        await api("/comfyui/stop", { method: "POST" });
        $("img-top-msg").textContent = "ComfyUI stopped.";
      } catch (e) { $("img-top-msg").textContent = `ERR: ${e.message}`; }
      finally { $("btn-img-stop-comfy").disabled = false; refreshImageTopStatus(); }
    };
  }

  if ($("btn-trainer-launch")) {
    $("btn-trainer-launch").onclick = async () => {
      try {
        await api("/trainer/launch", { method: "POST" });
        $("ds-msg").textContent = "Trainer launched (:8888).";
        refreshImageTopStatus();
      } catch (e) { $("ds-msg").textContent = `ERR: ${e.message}`; }
    };
  }

  if ($("ds-select")) $("ds-select").onchange = () => loadDatasetDetail($("ds-select").value);
  if ($("btn-ds-create")) {
    $("btn-ds-create").onclick = async () => {
      const name = ($("ds-new-name").value || "").trim();
      if (!name) { $("ds-msg").textContent = "ERR: Enter a dataset name."; return; }
      try {
        const ds = await api("/images/datasets", { method: "POST", body: JSON.stringify({ name }) });
        $("ds-new-name").value = "";
        $("ds-msg").textContent = `Created dataset: ${ds.name}`;
        await refreshDatasets(ds.name);
      } catch (e) { $("ds-msg").textContent = `ERR: ${e.message}`; }
    };
  }
  if ($("btn-ds-upload")) {
    $("btn-ds-upload").onclick = async () => {
      const dsName = ($("ds-select").value || "").trim();
      const files = $("ds-upload-files")?.files;
      if (!dsName) { $("ds-msg").textContent = "ERR: Create or select a dataset first."; return; }
      if (!files || !files.length) { $("ds-msg").textContent = "ERR: Choose image file(s) to upload."; return; }
      const fd = new FormData();
      Array.from(files).forEach((f) => fd.append("files", f));
      $("btn-ds-upload").disabled = true;
      try {
        const r = await fetch(`/images/datasets/${encodeURIComponent(dsName)}/upload`, { method: "POST", body: fd });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
        $("ds-upload-files").value = "";
        $("ds-msg").textContent = `Uploaded ${(d.uploaded || []).length} image(s) to ${dsName}`;
        await refreshDatasets(dsName);
      } catch (e) { $("ds-msg").textContent = `ERR: ${e.message}`; }
      finally { $("btn-ds-upload").disabled = false; }
    };
  }
  if ($("btn-img-open-ds-folder")) {
    $("btn-img-open-ds-folder").onclick = () => {
      const ds = ($("ds-select").value || "").trim();
      const target = ds ? `/mnt/ai_vault/training/datasets/images/${ds}` : "/mnt/ai_vault/training/datasets/images";
      window.openProjectFolder(target);
    };
  }
  if ($("btn-img-open-gen-folder")) {
    $("btn-img-open-gen-folder").onclick = () => window.openProjectFolder("/mnt/ai_data/outputs/images");
  }

  if ($("btn-ie-upload")) {
    $("btn-ie-upload").onclick = async () => {
      const file = $("ie-upload-file")?.files?.[0];
      if (!file) { $("ie-msg").textContent = "ERR: Choose a source image first."; return; }
      const fd = new FormData();
      fd.append("file", file);
      $("btn-ie-upload").disabled = true;
      try {
        const r = await fetch("/images/upload", { method: "POST", body: fd });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
        if ($("ie-input-path")) $("ie-input-path").value = d.rel_path || d.path;
        $("ie-msg").textContent = `Staged: ${d.rel_path}`;
      } catch (e) { $("ie-msg").textContent = `ERR: ${e.message}`; }
      finally { $("btn-ie-upload").disabled = false; }
    };
  }

  if ($("btn-img-batch")) {
    $("btn-img-batch").onclick = async () => {
      const prompts = ($("ib-prompts").value || "").split("\n").map((s) => s.trim()).filter(Boolean);
      if (!prompts.length) { $("ib-msg").textContent = "ERR: Enter at least one prompt."; return; }
      const [width, height] = parsePresetSize($("ib-size").value);
      const loraName = $("ib-lora").value || "";
      const btn = $("btn-img-batch");
      btn.disabled = true;
      $("ib-msg").textContent = "Queueing FLUX 3 batch...";
      try {
        const job = await api("/images/batch", {
          method: "POST",
          body: JSON.stringify({
            prompts,
            slug: ($("ib-slug").value || "flux3-batch").trim(),
            variations: Number($("ib-variations").value || 1),
            width, height,
            seed: Number($("ib-seed").value ?? -1),
            steps: 16,
            upsampler: !!$("ib-upsampler").checked,
            lora_name: loraName,
            lora_strength: loraName ? Number($("ib-lora-strength").value || 0.8) : 0.0,
          }),
        });
        $("ib-msg").textContent = `Queued ${job.id} (${job.status})...`;
        const done = await pollImageJob(job, $("ib-msg"), "FLUX 3 Batch");
        const count = done.result?.batch?.count ?? "?";
        $("ib-msg").textContent = `DONE (${done.elapsed_s ?? "?"}s): ${count} PNG(s) saved.`;
        refreshImageGallery();
        refreshImageTopStatus();
        if (typeof loadJobs === "function") loadJobs();
      } catch (e) {
        $("ib-msg").textContent = `ERR: ${e.message}`;
      } finally {
        btn.disabled = false;
      }
    };
  }

  if ($("btn-img-edit")) {
    $("btn-img-edit").onclick = async () => {
      const inputImage = ($("ie-input-path").value || "").trim();
      const prompt = ($("ie-prompt").value || "").trim();
      if (!inputImage || !prompt) { $("ie-msg").textContent = "ERR: Provide both a source image and edit prompt."; return; }
      const [width, height] = parsePresetSize($("ie-size").value);
      const loraName = $("ie-lora").value || "";
      const btn = $("btn-img-edit");
      btn.disabled = true;
      $("ie-msg").textContent = "Queueing FLUX 3 edit...";
      try {
        const job = await api("/images/edit", {
          method: "POST",
          body: JSON.stringify({
            input_image: inputImage,
            prompt,
            output_name: ($("ie-name").value || "flux3-edit").trim(),
            width, height,
            seed: Number($("ie-seed").value ?? -1),
            steps: 16,
            upsampler: !!$("ie-upsampler").checked,
            lora_name: loraName,
            lora_strength: loraName ? Number($("ie-lora-strength").value || 0.8) : 0.0,
          }),
        });
        $("ie-msg").textContent = `Queued ${job.id} (${job.status})...`;
        const done = await pollImageJob(job, $("ie-msg"), "FLUX 3 Edit");
        $("ie-msg").textContent = `DONE (${done.elapsed_s ?? "?"}s): saved edit PNG.`;
        refreshImageGallery();
        refreshImageTopStatus();
        if (typeof loadJobs === "function") loadJobs();
      } catch (e) {
        $("ie-msg").textContent = `ERR: ${e.message}`;
      } finally {
        btn.disabled = false;
      }
    };
  }

  // Boot active sidebar tab (default: Image; migrates legacy launch/create keys)
  let savedMainTab = "image";
  try { savedMainTab = localStorage.getItem("noirshot_active_tab") || "image"; } catch (_) {}
  window.activateMainTab?.(savedMainTab);
})();


// === PASS 5D: VOICE (:8889) & MUSIC (:8890) TRAINER LAUNCH/STOP/OPEN CONTROLS ===
(() => {
  const CARDS = [
    {
      id: "qwen3-tts-ft",
      port: 8889,
      badge: "voice-trainer-badge",
      launch: "btn-voice-trainer-launch",
      stop: "btn-voice-trainer-stop",
      open: "btn-voice-trainer-open",
      msg: "voice-trainer-msg",
    },
    {
      id: "acestep-train",
      port: 8890,
      badge: "music-trainer-badge",
      launch: "btn-music-trainer-launch",
      stop: "btn-music-trainer-stop",
      open: "btn-music-trainer-open",
      msg: "music-trainer-msg",
    },
  ];

  async function refreshAllTrainersUI() {
    try {
      const data = await api("/trainer/status");
      const trainers = data.trainers || {};
      CARDS.forEach((c) => {
        const info = trainers[c.id] || {};
        const badge = $(c.badge);
        const lBtn = $(c.launch);
        const sBtn = $(c.stop);
        const oLink = $(c.open);
        if (badge) {
          badge.textContent = info.online
            ? `ONLINE :${c.port}`
            : (info.installed ? "READY" : "NOT INSTALLED");
          badge.classList.toggle("ok", !!info.online);
        }
        if (lBtn) lBtn.disabled = !info.installed;
        if (sBtn) sBtn.disabled = !info.online;
        if (oLink && info.url) oLink.href = info.url;
      });
    } catch (_) {}
  }
  window.refreshAllTrainersUI = refreshAllTrainersUI;

  CARDS.forEach((c) => {
    const lBtn = $(c.launch);
    const sBtn = $(c.stop);
    const msgEl = () => $(c.msg);
    if (lBtn) {
      lBtn.onclick = async () => {
        lBtn.disabled = true;
        if (msgEl()) msgEl().textContent = `Freeing VRAM and launching ${c.id} (:${c.port})...`;
        try {
          const res = await api("/trainer/launch", {
            method: "POST",
            body: JSON.stringify({ trainer: c.id }),
          });
          const online = !!(res.trainers?.[c.id]?.online);
          if (msgEl()) msgEl().textContent = online ? `${c.id} online (:${c.port}).` : `${c.id} launch requested (check log if still booting).`;
        } catch (e) {
          if (msgEl()) msgEl().textContent = `ERR: ${e.message}`;
        } finally {
          await refreshAllTrainersUI();
        }
      };
    }
    if (sBtn) {
      sBtn.onclick = async () => {
        sBtn.disabled = true;
        if (msgEl()) msgEl().textContent = `Stopping ${c.id} (:${c.port})...`;
        try {
          await api("/trainer/stop", {
            method: "POST",
            body: JSON.stringify({ trainer: c.id }),
          });
          if (msgEl()) msgEl().textContent = `${c.id} stopped.`;
        } catch (e) {
          if (msgEl()) msgEl().textContent = `ERR: ${e.message}`;
        } finally {
          await refreshAllTrainersUI();
        }
      };
    }
  });

  refreshAllTrainersUI();
})();
