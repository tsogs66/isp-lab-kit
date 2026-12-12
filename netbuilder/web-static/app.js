/* Network Builder frontend (part 1 + v2). Plain JS, no build step. Vendored: cytoscape.min.js, xterm.js. v2 tabs live in v2.js. */
"use strict";
const $ = (s, el) => (el || document).querySelector(s);
const $$ = (s, el) => Array.from((el || document).querySelectorAll(s));
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
const api = async (path, body) => {
  const r = await fetch("/api/" + path, body === undefined ? {credentials: "same-origin"} : {method: "POST", credentials: "same-origin",
    headers: {"Content-Type": "application/json", "X-NB-CSRF": (window.S && S.csrf) || ""}, body: JSON.stringify(body)});
  if (r.status === 401) { location.href = "/login?next=" + encodeURIComponent(location.hash || ""); throw new Error("login required"); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || j.error || ("HTTP " + r.status));
  return j;
};
const toast = (m, ms) => { const t = $("#toast"); t.textContent = m; t.classList.remove("hidden"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hidden"), ms || 3500); };
const panel = html => { $("#panelBody").innerHTML = html; $("#panel").classList.remove("hidden"); $("#panel").scrollTop = 0; };
$("#panelClose").onclick = () => $("#panel").classList.add("hidden");
var S = {csrf: "", user: "", meta: null, inv: null, rack: null, topo: null, cy: null, zoom: 1, edit: false, loaded: {}, cable: null, preview: null, flowRAF: 0, topoView: "basic", linkFilter: ""};
const REDUCE = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function fmtMem(b) { return b ? (b / 1073741824).toFixed(b > 1073741824 ? 1 : 2) + " GB" : "-"; }
function gauge(pct, kicker, value, sub, tone) {
  const p = Math.max(0, Math.min(100, Number(pct) || 0));
  const r = 26, c = 2 * Math.PI * r, dash = (p / 100) * c;
  return '<div class="gauge tone-' + (tone || "info") + '"><svg viewBox="0 0 72 72" aria-hidden="true"><circle class="gtrack" cx="36" cy="36" r="' + r + '"></circle><circle class="gval" cx="36" cy="36" r="' + r + '" stroke-dasharray="' + dash.toFixed(2) + " " + c.toFixed(2) + '" transform="rotate(-90 36 36)"></circle></svg><div class="gtext"><b>' + value + "</b><span>" + kicker + "</span><em>" + sub + "</em></div></div>";
}
function miniRing(pct, label) {
  const p = Math.max(0, Math.min(100, Number(pct) || 0));
  const r = 15, c = 2 * Math.PI * r, dash = (p / 100) * c;
  return '<span class="mring" title="' + esc(label) + " " + Math.round(p) + '%"><svg viewBox="0 0 40 40" aria-hidden="true"><circle class="gtrack" cx="20" cy="20" r="' + r + '"></circle><circle class="gval" cx="20" cy="20" r="' + r + '" stroke-dasharray="' + dash.toFixed(2) + " " + c.toFixed(2) + '" transform="rotate(-90 20 20)"></circle></svg><i>' + esc(label) + "</i></span>";
}
window.gauge = gauge; window.miniRing = miniRing;
function vlanTxt(n) { return n.tag ? "VLAN " + n.tag : (n.trunks ? "trunk " + n.trunks : "untagged"); }

/* ---------------- tabs ---------------- */
$$("#tabs button").forEach(b => b.onclick = () => showTab(b.dataset.tab));
function showTab(t) {
  clearCableFocus();
  $("#panel").classList.add("hidden"); tipHide();
  $$("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === t));
  $$(".tab").forEach(s => s.classList.toggle("on", s.id === "tab-" + t));
  location.hash = t;
  if (t !== "cc" && window.ccStop) ccStop();
  if (t !== "term" && window.termLeaveTab) termLeaveTab();
  if (t !== "office" && window.officeHide) officeHide();
  ({dash: loadDash, topo: loadTopo, rack: loadRack, office: function () { if (window.officeShow) officeShow(); },
    plan: loadPlan, sim: loadSim, qos: loadQos, scen: loadScen, dev: loadDev, log: loadLog,
    cat: loadCat, cc: loadCC, term: loadTermTab})[t]();
}

/* ---------------- port details (shared by every view) ---------------- */
async function portDetails(vmid, idx, fp, swp) {
  try {
    const d = await api("port/" + vmid + "/" + idx);
    const n = d.nic, g = d.guest;
    let h = `<h2>${esc(g.name)} · ${esc(n.key)}</h2><div class="muted">${esc(g.role)} · ${g.kind.toUpperCase()} ${g.vmid} · <span class="dot ${g.status}"></span>${esc(g.status)}</div>`;
    if (n.mismatches.length) h += `<div class="verdict chg">Plan mismatch: ${n.mismatches.map(esc).join(", ")}</div>`;
    if (fp) h += `<div class="verdict ok">Faceplate port <b>${esc(fp.port)}</b> (${esc(fp.model)}) = VM NIC <b>${esc(n.key)}</b> (${esc(n.ifname || (n.planned || {}).ifname || (n.live || {}).name || n.key)})${fp.badge ? " · " + esc(fp.badge) : ""}${fp.speed ? " · connector " + esc(fp.speed) : ""}${fp.note ? `<div class="cite">${esc(fp.note)}</div>` : ""}${refHtml(fp)}</div>`;
    if (swp && swp.speed && swp.media !== "virtual") h += `<div class="cite">Switch port <b>${esc(swp.label)} ${esc(swp.name)}</b> · connector ${esc(swp.speed)}</div>`;
    h += `<table><tr><th>Field</th><th>Planned (kit)</th><th>Live</th><th>State</th></tr>`;
    for (const r of n.details) {
      const st = r.state === "mismatch" ? "MISMATCH" : r.state;
      h += `<tr class="${r.state}"><td>${esc(r.field)}</td><td>${esc(r.planned) || '<span class="muted">-</span>'}${r.src_planned && r.planned ? `<div class="cite">${esc(r.src_planned)}</div>` : ""}</td>
        <td>${esc(r.live) || '<span class="muted">-</span>'}${r.src_live ? `<div class="cite">${esc(r.src_live)}</div>` : ""}</td><td class="st"><span class="tag ${r.state === "match" ? "ok" : r.state === "mismatch" ? "warn" : r.state === "live" ? "live" : "planned"}">${st}</span></td></tr>`;
    }
    h += `</table><p class="cite">"planned" = from the kit (lab.conf, scripts, configs/*, design cable list). "live" = read from Proxmox now. Device-side values (addresses inside pfSense, VyOS, RouterOS) are read in part 2.</p>
      <p><button class="ghost" onclick="planFor(${vmid},${idx})">Plan a change on this port</button></p>`;
    panel(h);
  } catch (e) { toast(e.message); }
}
window.portDetails = portDetails;
window.planFor = (vmid, idx) => { $("#panel").classList.add("hidden"); S.planPreset = {vmid, idx}; showTab("plan"); };

/* ---------------- dashboard ---------------- */
async function loadDash() {
  const el = $("#tab-dash");
  el.innerHTML = '<p class="muted">Loading…</p>';
  try {
    const [inv, checks, links] = await Promise.all([api("inventory"), api("checks"), api("links")]);
    S.inv = inv;
    const run = inv.guests.filter(g => g.status === "running").length, stop = inv.guests.length - run;
    const mm = inv.guests.reduce((a, g) => a + g.nics.reduce((b, n) => b + n.mismatches.length, 0), 0);
    let nics = 0, down = 0, cpuSum = 0, mem = 0, memMax = 0;
    for (const g of inv.guests) { cpuSum += g.cpu || 0; mem += g.mem || 0; memMax += g.maxmem || 0; for (const n of g.nics) { nics++; if (n.live.link_down) down++; } }
    const avgCpu = inv.guests.length ? 100 * cpuSum / inv.guests.length : 0;
    const ramPct = memMax ? 100 * mem / memMax : 0;
    let h = '<div class="gauges">' +
      gauge(inv.guests.length ? 100 * run / inv.guests.length : 0, "SESS", run + "/" + inv.guests.length, "guests up", run ? "ok" : "bad") +
      gauge(avgCpu, "CPU", avgCpu.toFixed(1) + "%", "guest average", avgCpu > 70 ? "warn" : "info") +
      gauge(ramPct, "RAM", ramPct.toFixed(0) + "%", fmtMem(mem) + " / " + fmtMem(memMax), ramPct > 80 ? "warn" : "ok") +
      gauge(nics ? 100 * (nics - down) / nics : 0, "LINK", (nics - down) + "/" + nics, "NICs up", down ? "warn" : "ok") +
      "</div>";
    h += `<div class="kpis"><div class="kpi"><b>${inv.guests.length}</b><span>lab guests</span></div><div class="kpi"><b style="color:var(--ok)">${run}</b><span>running</span></div>
      <div class="kpi"><b style="color:var(--bad)">${stop}</b><span>stopped</span></div><div class="kpi"><b style="color:var(--warn)">${mm}</b><span>plan mismatches</span></div>
      <div class="kpi"><b>${inv.hidden_non_lab}</b><span>non-lab guests (hidden, never touched)</span></div></div>`;
    if (inv.planned_missing.length) h += `<div class="verdict chg">Planned but missing: ${inv.planned_missing.map(g => esc(g.vmid + " " + g.name)).join(", ")}</div>`;
    h += '<h3>Health checks <span class="muted" style="font-weight:400;font-size:12px">(the kit\'s own commands, run on the Proxmox host)</span></h3><div class="grid" id="checks">';
    for (const c of checks) h += checkCard(c);
    h += '</div><h3>Devices</h3><div class="grid">';
    for (const g of inv.guests) {
      const m = g.nics.reduce((b, n) => b + n.mismatches.length, 0);
      const cpu = (g.cpu || 0) * 100, ram = g.maxmem ? 100 * (g.mem || 0) / g.maxmem : 0;
      h += `<div class="card dev ${g.status}" onclick="devDetails(${g.vmid})"><div class="t"><span class="dot ${g.status}"></span>${esc(g.name)}</div>
        <div class="s">${g.kind.toUpperCase()} ${g.vmid} · ${esc(g.status)} · CPU ${(g.cpu * 100).toFixed(1)}% · RAM ${fmtMem(g.mem)}/${fmtMem(g.maxmem)}</div>
        <div class="mrings">${miniRing(cpu, "CPU")}${miniRing(ram, "RAM")}</div>
        <div class="s">${esc(g.role)}</div>${m ? `<span class="tag warn">${m} mismatch</span>` : ""}</div>`;
    }
    h += '</div><h3>Open a GUI</h3><p class="muted">Every lab GUI sits on lab-only networks. Open the SSH tunnel shown under each link from Windows PowerShell, keep it open, then click the link.</p><div class="tiles">';
    for (const l of links) h += `<div class="tile ${l.installed ? "" : "na"}">${l.url && l.installed ? `<a href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.label)}</a>` : `<b>${esc(l.label)}</b>`}
      ${l.installed ? "" : ' <span class="tag">not installed</span>'}<div class="v">${esc(l.via)}</div>${l.note ? `<div class="v">${esc(l.note)}</div>` : ""}</div>`;
    el.innerHTML = h + "</div>";
  } catch (e) { el.innerHTML = '<div class="verdict bad">' + esc(e.message) + "</div>"; }
}
function checkCard(c) {
  const l = c.last;
  return `<div class="card" id="chk-${c.id}"><div class="t"><span class="dot ${l ? l.status : ""}"></span><b>${esc(c.label)}</b></div><div class="s muted">expect: ${esc(c.expect)}</div>
    <div class="s">${l ? `${l.status.toUpperCase()} at ${l.time} (${l.seconds}s)` : "not run yet"}</div>
    <button class="small" onclick="runCheck('${c.id}')">Run</button> ${l ? `<button class="small ghost" onclick='showOut(${JSON.stringify(c.id)})'>Output</button>` : ""}</div>`;
}
window.runCheck = async id => {
  const card = $("#chk-" + id); card.querySelector("button").disabled = true; card.querySelector(".s:nth-of-type(2)") ; toast("Running " + id + "…");
  try { await api("checks/" + id, {}); const cs = await api("checks"); const c = cs.find(x => x.id === id); card.outerHTML = checkCard(c); S.lastChecks = cs; }
  catch (e) { toast(e.message); card.querySelector("button").disabled = false; }
};
window.showOut = async id => { const cs = await api("checks"); const c = cs.find(x => x.id === id); panel(`<h2>${esc(c.label)}</h2><div class="verdict ${c.last.status === "ok" ? "ok" : "bad"}">${c.last.status.toUpperCase()} · rc ${c.last.rc}</div><pre>${esc(c.last.output)}</pre>`); };

/* ---------------- device details / navigator ---------------- */
window.devDetails = async vmid => {
  if (!S.inv) S.inv = await api("inventory");
  const g = S.inv.guests.find(x => x.vmid === vmid);
  let h = `<h2>${esc(g.name)}</h2><div class="muted">${g.kind.toUpperCase()} ${g.vmid} · <span class="dot ${g.status}"></span>${esc(g.status)} · ${esc(g.role)}</div>
    <p>CPU ${(g.cpu * 100).toFixed(1)}% of ${g.cpus} · RAM ${fmtMem(g.mem)} / ${fmtMem(g.maxmem)}</p>`;
  if (g.gui.length) h += "<p>" + g.gui.map(x => x.url ? `<a href="${esc(x.url)}" target="_blank">${esc(x.label)}</a> <span class="cite">(${esc(x.target)})</span>` : `${esc(x.label)}: <code>${esc(x.target)}</code>`).join("<br>") + "</p>";
  h += '<table><tr><th>NIC</th><th>Interface</th><th>Bridge / VLAN</th><th>Cable</th><th>Link</th><th></th></tr>';
  for (const n of g.nics) h += `<tr class="${n.mismatches.length ? "mismatch" : ""}"><td>${n.key}</td><td>${esc((n.planned || {}).ifname || n.live.name || "")}</td><td>${esc(n.live.bridge)}<br><span class="cite">${esc(vlanTxt(n.live))}</span></td>
    <td>${esc((n.planned || {}).cable || "")}</td><td>${n.live.link_down ? '<span class="tag bad">down</span>' : '<span class="tag ok">up</span>'}</td><td><button class="small ghost" onclick="portDetails(${g.vmid},${n.idx})">Details</button></td></tr>`;
  panel(h + "</table>");
};
async function loadDev() {
  const el = $("#tab-dev");
  const inv = S.inv = await api("inventory");
  const run = inv.guests.filter(g => g.status === "running").length;
  let cpuSum = 0, mem = 0, memMax = 0;
  for (const g of inv.guests) { cpuSum += g.cpu || 0; mem += g.mem || 0; memMax += g.maxmem || 0; }
  const avgCpu = inv.guests.length ? 100 * cpuSum / inv.guests.length : 0, ramPct = memMax ? 100 * mem / memMax : 0;
  let h = '<h2>Device navigator</h2><div class="gauges">' +
    gauge(inv.guests.length ? 100 * run / inv.guests.length : 0, "SESS", run + "/" + inv.guests.length, "guests up", "ok") +
    gauge(avgCpu, "CPU", avgCpu.toFixed(1) + "%", "guest average", "info") +
    gauge(ramPct, "RAM", ramPct.toFixed(0) + "%", fmtMem(mem) + " committed", ramPct > 80 ? "warn" : "ok") +
    '</div><div class="toolbar"><input id="devQ" placeholder="filter: name, id, bridge, role…" style="min-width:260px"></div><div class="card" style="overflow:auto"><table id="devT"><tr><th>ID</th><th>Name</th><th>Type</th><th>Status</th><th>CPU</th><th>RAM</th><th>NICs</th><th>Role</th></tr>';
  for (const g of inv.guests) h += `<tr data-q="${esc((g.vmid + " " + g.name + " " + g.role + " " + g.nics.map(n => n.live.bridge).join(" ")).toLowerCase())}" style="cursor:pointer" onclick="devDetails(${g.vmid})">
    <td>${g.vmid}</td><td><b>${esc(g.name)}</b></td><td>${g.kind.toUpperCase()} · ${esc(g.dtype)}</td><td><span class="dot ${g.status}"></span>${esc(g.status)}</td><td>${(g.cpu * 100).toFixed(1)}%</td><td>${fmtMem(g.maxmem)}</td>
    <td>${g.nics.map(n => `<span class="tag ${n.live.link_down ? "bad" : ""}">${n.key}:${esc(n.live.bridge)}${n.live.tag ? "." + n.live.tag : ""}</span>`).join("")}</td><td class="cite">${esc(g.role)}</td></tr>`;
  el.innerHTML = h + `</table></div><p class="cite">${inv.hidden_non_lab} non-lab guest(s) on this host are hidden. The app never reads their config or changes them.</p>`;
  $("#devQ").oninput = e => { const q = e.target.value.toLowerCase(); $$("#devT tr[data-q]").forEach(r => r.style.display = r.dataset.q.includes(q) ? "" : "none"); };
}

/* ---------------- topology (cytoscape) ---------------- */
const TYPE_COL = {pfsense: "#1ee08a", routeros: "#ff5a6a", vyos: "#c084fc", "linux-vm": "#ff8a4a", "linux-ct": "#4aa3ff", switch: "#102033", cloud: "#3a3428"};
/* tiers: internet/ISPs, edge pfSense, BNG/core, distribution, access, subscribers/services */
const TOPO_ROWS = [
  ["internet", "br:labinet"],
  ["g:9011", "g:9012", "g:9013", "g:9014", "g:9015"],
  ["br:labisp1", "br:labisp2", "br:labisp3", "br:labisp4", "br:labisp5"],
  ["g:9021", "br:labsync1", "br:labsync2", "g:9022"],
  ["br:labswa", "g:9031", "br:labswb", "br:labsvc", "g:9799"],
  ["g:9041", "g:9051", "g:9631", "g:9636", "g:9637", "g:9638", "g:9640", "g:9641"],
  ["br:labpon", "br:labolt", "br:labhome", "br:labcctv", "br:lablan"],
  ["g:9033", "g:9032", "g:9740", "g:9742", "g:9744", "g:9745", "g:9746", "g:9750"],
  ["br:labjump"],
  ["g:9650", "br:vmbr1"]
];
function layoutTopo(nodes) {
  const byId = {};
  (nodes || []).forEach(n => { if (n && n.id) byId[n.id] = n; });
  const placed = new Set();
  const X = 172, Y = 138;
  TOPO_ROWS.forEach((row, ri) => {
    const ids = row.filter(id => byId[id]);
    const w = Math.max(0, ids.length - 1) * X;
    ids.forEach((id, i) => { byId[id].x = i * X - w / 2; byId[id].y = ri * Y; placed.add(id); });
  });
  const rest = (nodes || []).filter(n => n && n.id && !placed.has(n.id));
  rest.forEach((n, i) => { n.x = (i % 6) * X - 2.5 * X; n.y = TOPO_ROWS.length * Y + Math.floor(i / 6) * Y; });
}
function topoElements(t, showSetup) {
  /* A NIC on vmbr1 arrives as edge target br:vmbr1 with no node. Create that external bridge, or skip a truly
     dangling edge. Cytoscape throws on a missing end and that used to leave the Topology tab empty. */
  const nodes = t.nodes || (t.nodes = []);
  const have = new Set(nodes.filter(n => n && n.id).map(n => n.id));
  for (const e of t.edges || []) {
    if (!e) continue;
    for (const end of [e.source, e.target]) {
      if (!end || have.has(end) || String(end).indexOf("br:") !== 0) continue;
      const name = String(end).slice(3) || "(no bridge)";
        nodes.push({id: end, label: name + "\nexternal host", type: "switch", external: 1, x: 0, y: 0,
        note: "Read-only host bridge " + name + ". Not a lab switch."});
      have.add(end);
    }
  }
  layoutTopo(nodes);
  const els = [], ids = new Set();
  for (const n of nodes) {
    if (!n || !n.id || ids.has(n.id)) continue;
    ids.add(n.id);
    const x = Number.isFinite(n.x) ? n.x : 0, y = Number.isFinite(n.y) ? n.y : 0;
    els.push({group: "nodes", data: {id: n.id, label: (n.label || n.id) + (n.ips && n.ips.length ? "\n" + n.ips[0] : ""), type: n.type || "device", status: n.status || "", mism: n.mism || 0, vmid: n.vmid || "", external: n.external ? 1 : 0}, position: {x: x, y: y}});
  }
  const pair = {};
  for (const e of t.edges || []) {
    if (!e || !e.id || !e.source || !e.target || ids.has(e.id)) continue;
    if (e.setup && !showSetup) continue;
    if (!ids.has(e.source) || !ids.has(e.target)) continue;
    ids.add(e.id);
    const k = [e.source, e.target].sort().join("~");
    const i = pair[k] || 0; pair[k] = i + 1;
    els.push({group: "edges", data: {id: e.id, source: e.source, target: e.target, label: e.label || "", state: e.state || "up", mism: e.mism || 0, vmid: e.vmid || "", idx: e.idx, trunk: e.trunk ? 1 : 0, host: e.host ? 1 : 0, turn: 14 + (i % 6) * 11, role: e.role || "", role_label: e.role_label || "", color: e.color || "", cable: e.cable || "", vlan: e.vlan || "", speed: e.speed || ""}});
  }
  return els;
}
function topoZoomBy(f) {
  if (!S.cy) return;
  const z = Math.max(0.15, Math.min(2.8, S.cy.zoom() * f));
  S.cy.zoom({level: z, renderedPosition: {x: S.cy.width() / 2, y: S.cy.height() / 2}});
}
function topoZoomLbl() { const el = $("#topoZoom"); if (el && S.cy) el.textContent = Math.round(S.cy.zoom() * 100) + "%"; }
function topoStyle() {
  const style = [
    {selector: "node", style: {"label": "data(label)", "text-wrap": "wrap", "text-max-width": 130, "font-size": 11, "font-family": "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace", "color": "#e7f6ff", "text-outline-color": "#070b12", "text-outline-width": 2, "min-zoomed-font-size": 7, "text-valign": "bottom", "text-margin-y": 6, "background-color": ele => TYPE_COL[ele.data("type")] || "#4aa3ff", "width": 28, "height": 28, "border-width": 2, "border-color": "#9af6ff"}},
    {selector: "node[type='switch']", style: {"shape": "round-rectangle", "width": 108, "height": 30, "font-size": 10, "text-valign": "center", "color": "#e8fbff", "text-margin-y": 0, "text-max-width": 100, "background-color": "#102033", "border-color": "#3df0ff"}},
    {selector: "node[type='cloud']", style: {"shape": "ellipse", "width": 86, "height": 42, "text-valign": "center", "color": "#ffd48a", "background-color": "#1a1408", "border-color": "#ffb020"}},
    {selector: "node[external = 1]", style: {"shape": "round-rectangle", "width": 132, "height": 36, "text-valign": "center", "text-margin-y": 0, "text-max-width": 124, "text-outline-width": 0, "background-color": "#2a2110", "border-color": "#ffb020", "border-style": "dashed", "color": "#ffd48a"}},
    {selector: "node[status='stopped']", style: {"border-color": "#ff5d6c", "opacity": .75}},
    {selector: "node[status='running']", style: {"border-color": "#3dffb0"}},
    {selector: "node[mism > 0]", style: {"border-color": "#ffb020", "border-width": 4}},
    {selector: "edge", style: {"curve-style": "taxi", "taxi-direction": "auto", "taxi-turn": "data(turn)", "taxi-turn-min-distance": 18, "taxi-radius": 8, "width": 2.2, "line-color": "#1ee08a", "source-endpoint": "outside-to-node", "target-endpoint": "outside-to-node", "font-size": 10, "font-family": "ui-monospace, Menlo, Consolas, monospace", "text-rotation": "autorotate", "text-background-color": "#0b1522", "text-background-opacity": .92, "text-background-padding": 2, "color": "#d5f3ff", "opacity": .88, "z-index": 1}},
  ];
  const roles = (S.topo && S.topo.legend) || [];
  if (S.topoView === "links") {
    roles.forEach(r => style.push({selector: "edge[role = '" + r.id + "']", style: {"line-color": r.color, width: 2.8}}));
  } else {
    style.push({selector: "edge[trunk = 1]", style: {"width": 3.6, "line-color": "#c084fc"}});
    style.push({selector: "edge[host = 1]", style: {"width": 4, "line-color": "#59b7ff"}});
  }
  style.push(
    {selector: "edge[state='down']", style: {"line-color": "#ff5d6c", "line-style": "dashed"}},
    {selector: "edge[state='off']", style: {"line-color": "#8b9bb0"}},
    {selector: "edge[mism > 0]", style: {"line-color": "#ffb020"}},
    {selector: "edge.lbl", style: {"label": "data(label)"}},
    {selector: "edge.preview", style: {"width": 4, "line-color": "#bff9ff", "opacity": 1, "z-index": 8}},
    {selector: "node.preview", style: {"border-width": 4, "border-color": "#bff9ff", "underlay-color": "#bff9ff", "underlay-opacity": .28, "underlay-padding": 6}},
    {selector: ".dim", style: {"opacity": .12}},
  );
  if (S.topoView === "links") {
    style.push({selector: "edge.hot", style: {width: 6.5, opacity: 1, "z-index": 12, "line-dash-pattern": [10, 7], "underlay-opacity": .45, "underlay-padding": 6}});
    roles.forEach(r => style.push({selector: "edge.hot[role = '" + r.id + "']", style: {"line-color": r.color, "underlay-color": r.color}}));
  } else {
    style.push({selector: "edge.hot", style: {width: 6, "line-color": "#3df0ff", opacity: 1, "z-index": 10, "line-dash-pattern": [12, 9], "underlay-color": "#3df0ff", "underlay-opacity": .28, "underlay-padding": 5}});
  }
  style.push(
    {selector: "node.lit", style: {"border-width": 5, "border-color": "#3df0ff", "underlay-color": "#3df0ff", "underlay-opacity": .5, "underlay-padding": 10, opacity: 1, "z-index": 9}},
    {selector: ":selected", style: {"overlay-opacity": 0}},
  );
  return style;
}
function paintLegend() {
  const box = $("#linkLegend");
  if (!box) return;
  const show = S.topoView === "links";
  box.classList.toggle("hidden", !show);
  if (!show) { box.innerHTML = ""; return; }
  const roles = (S.topo && S.topo.legend) || [];
  box.innerHTML = roles.map(r => '<button type="button" class="' + (S.linkFilter === r.id ? "on" : "") + '" data-role="' + esc(r.id) + '"><i style="background:' + esc(r.color) + '"></i>' + esc(r.label) + "</button>").join("");
  $$("button", box).forEach(b => b.onclick = () => toggleLegend(b.dataset.role));
}
function applyLegendHighlight() {
  if (!S.cy) return;
  S.cy.elements().removeClass("dim hot lit preview");
  if (!S.linkFilter || S.topoView !== "links") return;
  S.cy.elements().addClass("dim");
  const edges = S.cy.edges('[role = "' + S.linkFilter + '"]');
  edges.removeClass("dim").addClass("hot lbl");
  edges.forEach(e => { e.source().removeClass("dim").addClass("lit"); e.target().removeClass("dim").addClass("lit"); });
}
function toggleLegend(role) {
  S.linkFilter = S.linkFilter === role ? "" : role;
  S.cable = null; S.cableDetails = null;
  topoFlow(false);
  const info = $("#cableInfo");
  if (info) { info.classList.add("hidden"); info.classList.remove("device"); }
  paintLegend();
  if (!S.linkFilter) { if (S.cy) S.cy.elements().removeClass("dim hot lit preview"); return; }
  applyLegendHighlight();
}
function rawTopoNode(id) { return ((S.topo && S.topo.nodes) || []).find(n => n.id === id) || {}; }
function selectTopoNode(node) {
  if (!S.cy || !node || node.empty && node.empty()) return;
  S.linkFilter = "";
  paintLegend();
  S.cy.elements().removeClass("dim hot lit preview");
  S.cy.elements().addClass("dim");
  node.removeClass("dim").addClass("lit");
  node.connectedEdges().forEach(e => {
    e.removeClass("dim").addClass("hot lbl");
    const other = e.source().id() === node.id() ? e.target() : e.source();
    other.removeClass("dim").addClass("lit");
  });
  const raw = rawTopoNode(node.id());
  S.cable = {id: "node:" + node.id(), view: "topo", kind: "device"};
  topoFlow(true);
  const title = String(raw.label || node.data("label") || node.id()).split("\n")[0];
  showDeviceHud(title, raw.access, raw.note || "", raw.vmid || node.data("vmid") || "");
}
function renderTopo() {
  const box = $("#cy");
  const t = S.topo;
  if (!box || !t) return;
  const els = topoElements(t, $("#topoSetup") && $("#topoSetup").checked);
  try {
    if (S.cy) { S.cy.destroy(); S.cy = null; }
    if (box.querySelector && box.querySelector(".verdict")) box.innerHTML = "";
    S.cy = cytoscape({container: box, elements: els, layout: {name: "preset"}, wheelSensitivity: 0.32, minZoom: 0.15, maxZoom: 2.8, boxSelectionEnabled: false, autoungrabify: true, autounselectify: true, style: topoStyle()});
    S.cy.on("tap", "node", ev => selectTopoNode(ev.target));
    S.cy.on("tap", "edge", ev => selectTopoEdge(ev.target));
    S.cy.on("tap", ev => { if (ev.target === S.cy) clearCableFocus(); });
    S.cy.on("mouseover", "edge", ev => { ev.target.addClass("lbl"); if (!S.cable && !S.linkFilter) { S.cy.elements().removeClass("preview"); ev.target.addClass("preview"); ev.target.source().addClass("preview"); ev.target.target().addClass("preview"); } });
    S.cy.on("mouseout", "edge", ev => { if (!$("#topoLabels").checked && !S.linkFilter && !(S.cable && S.cable.kind !== "device" && S.cable.id === ev.target.id())) ev.target.removeClass("lbl"); if (!S.cable && !S.linkFilter) { ev.target.removeClass("preview"); ev.target.source().removeClass("preview"); ev.target.target().removeClass("preview"); } });
    S.cy.on("zoom pan", topoZoomLbl);
    if ($("#topoLabels").checked) S.cy.edges().addClass("lbl");
    if (S.linkFilter && S.topoView === "links") applyLegendHighlight();
    const fit = () => { if (!S.cy) return; S.cy.resize(); S.cy.fit(undefined, 28); topoZoomLbl(); };
    requestAnimationFrame(fit);
    setTimeout(fit, 450);
  } catch (e) {
    S.cy = null;
    box.innerHTML = '<div class="verdict bad">Topology could not be drawn: ' + esc(e.message) + "</div>";
  }
}
function setTopoView(view) {
  S.topoView = view === "links" ? "links" : "basic";
  $$("#topoSub button").forEach(b => b.classList.toggle("on", b.dataset.view === S.topoView));
  S.linkFilter = "";
  S.cable = null;
  topoFlow(false);
  const info = $("#cableInfo");
  if (info) { info.classList.add("hidden"); info.classList.remove("device"); }
  paintLegend();
  if (S.topo) renderTopo();
}
async function loadTopo() {
  clearCableFocus();
  S.linkFilter = "";
  const box = $("#cy");
  let t;
  try { t = await api("topology"); }
  catch (e) { if (box) box.innerHTML = '<div class="verdict bad">' + esc(e.message) + "</div>"; return; }
  S.topo = t;
  paintLegend();
  // Rack and faceplates only enrich the cable panel. A failure there (bad topology.yaml / ports.json) must not blank the map.
  try {
    const jobs = [];
    if (!S.rack) jobs.push(api("rack").then(r => { S.rack = r; }));
    jobs.push(api("faceplates").then(f => { if (f) FACEPLATES = f; }));
    await Promise.all(jobs);
  } catch (e) {}
  S.cableIdx = indexCables(S.rack);
  renderTopo();
}
function selectTopoEdge(edge) {
  if (!S.cy) return;
  S.linkFilter = "";
  paintLegend();
  S.cy.elements().removeClass("dim hot lit preview");
  const d = edge.data();
  const facts = factsFromEdge(d, S.topo.nodes);
  S.cable = {id: edge.id(), view: "topo", kind: "cable", facts: facts};
  S.cy.elements().addClass("dim");
  edge.removeClass("dim").addClass("hot lbl");
  edge.source().removeClass("dim").addClass("lit");
  edge.target().removeClass("dim").addClass("lit");
  topoFlow(true);
  const details = d.vmid ? () => portDetails(d.vmid, d.idx) : () => panel(`<h2>Host link</h2><p>${esc(d.label)}</p><p class="cite">${esc(d.role_label || "Host link")} · host veth/bond (01-host-network.sh). Not a guest NIC.</p>`);
  showCableInfo(facts, details);
}
window.selectTopoNode = selectTopoNode;
window.selectTopoEdge = selectTopoEdge;
window.setTopoView = setTopoView;
function topoFlow(on) {
  if (S.flowRAF) cancelAnimationFrame(S.flowRAF);
  S.flowRAF = 0;
  if (!on || REDUCE || !S.cy) return;
  const step = () => {
    if (!S.cy || !S.cable || S.cable.view !== "topo") return;
    S.flowN = (S.flowN || 0) + 0.7;
    S.cy.edges(".hot").style("line-dash-offset", -S.flowN);
    S.flowRAF = requestAnimationFrame(step);
  };
  S.flowRAF = requestAnimationFrame(step);
}
$("#topoSetup").onchange = loadTopo;
$$("#topoSub button").forEach(b => b.onclick = () => setTopoView(b.dataset.view));
$("#topoLabels").onchange = e => S.cy && (e.target.checked ? S.cy.edges().addClass("lbl") : S.cy.edges().removeClass("lbl"));
$("#topoFit").onclick = () => { if (!S.cy) return; S.cy.fit(undefined, 28); topoZoomLbl(); };
$("#topoIn").onclick = () => topoZoomBy(1.15);
$("#topoOut").onclick = () => topoZoomBy(1 / 1.15);

/* ---------------- cable focus + orthogonal routing ---------------- */
function indexCables(rack) {
  const nic = {};
  if (!rack || !rack.switches) return nic;
  for (const s of rack.switches) for (const p of s.ports || []) {
    if (p && p.occupant) nic[p.occupant.vmid + ":" + p.occupant.idx] = {sw: s, port: p, o: p.occupant};
  }
  return nic;
}
function fpPortOf(vmid, idx) {
  const fp = FACEPLATES[vmid];
  if (!fp) return null;
  for (const row of fp.rows) for (const p of row) if (p.nic === idx) return p;
  return null;
}
function factsFromEdge(d, nodes) {
  const src = nodes.find(n => n.id === d.source), tgt = nodes.find(n => n.id === d.target);
  const srcName = ((src && src.label) || d.source).split("\n")[0];
  const tgtName = ((tgt && tgt.label) || d.target).split("\n")[0];
  if (!d.vmid && d.vmid !== 0) return {id: d.id, aDev: srcName, aPort: "link", bDev: tgtName, bPort: "link", speed: d.speed || "host link", vlan: d.vlan || d.label || "", state: d.state || "up", cable: d.cable || d.id || "", role_label: d.role_label || ""};
  const hit = (S.cableIdx || {})[d.vmid + ":" + d.idx];
  const fp = fpPortOf(d.vmid, d.idx);
  const o = hit && hit.o;
  const vlan = d.vlan || (o ? (o.trunks ? "trunk " + o.trunks : o.tag ? "VLAN " + o.tag : "untagged") : (d.label || ""));
  const speed = d.speed || (hit && hit.port && hit.port.speed) || (fp && fp.speed) || "";
  return {id: d.id, aDev: o ? o.name : srcName, aPort: fp ? fp.port : (o ? (o.ifname || o.key) : "—"), bDev: hit ? hit.sw.label : tgtName, bPort: hit ? hit.port.name : "—", speed: speed, vlan: vlan, state: d.state || "up", cable: (o && o.cable) || d.cable || "", role_label: d.role_label || (o && o.role_label) || ""};
}
function showCableInfo(f, details) {
  S.cableDetails = details || null;
  const st = f.state === "down" ? "bad" : f.state === "off" ? "" : "ok";
  const el = $("#cableInfo");
  if (!el) return;
  el.innerHTML = '<div class="ci-kicker">CABLE ' + esc(f.cable || "LINK") + '</div><div class="ci-route"><span class="ci-end"><b>' + esc(f.aDev) + "</b><i>" + esc(f.aPort) + '</i></span><span class="ci-arrow">→</span><span class="ci-end"><b>' + esc(f.bDev) + "</b><i>" + esc(f.bPort) + '</i></span></div><div class="ci-meta"><span>' + esc(f.role_label || "link") + "</span><span>" + esc(f.speed || "speed n/a") + "</span><span>" + esc(f.vlan || "—") + '</span><span class="tag ' + st + '">' + esc(f.state || "?") + "</span></div>" +
    (details ? '<button class="small" id="ciDet" type="button">Details</button> ' : "") + '<button class="small ghost" id="ciClear" type="button">Clear</button>';
  el.classList.remove("device");
  el.classList.remove("hidden");
  const det = $("#ciDet"); if (det) det.onclick = ev => { ev.stopPropagation(); details(); };
  $("#ciClear").onclick = ev => { ev.stopPropagation(); clearCableFocus(); };
}
function hudLines(title, items, colored) {
  if (!items || !items.length) return "";
  let h = '<div class="ci-sub">' + esc(title) + '</div><ul class="ci-list">';
  for (const it of items) {
    if (colored) h += '<li><i class="swatch" style="background:' + esc(it.color || "#3df0ff") + '"></i><b>' + esc(it.cable || it.role_label || "link") + "</b> " + esc(it.peer || "") + ' <span>' + esc([it.port, it.vlan, it.speed, it.state].filter(Boolean).join(" · ")) + "</span></li>";
    else h += "<li>" + esc(it) + "</li>";
  }
  return h + "</ul>";
}
function showDeviceHud(title, access, note, vmid) {
  const el = $("#cableInfo");
  if (!el) return;
  const a = access || {};
  let h = '<div class="ci-kicker">DEVICE</div><div class="ci-title">' + esc(title) + "</div>";
  if (a.summary) h += '<p class="ci-sum">' + esc(a.summary) + "</p>";
  if (note) h += '<p class="cite">' + esc(note) + "</p>";
  h += hudLines("Connections", a.connections, true);
  h += hudLines("Upstream", a.upstream);
  h += hudLines("Downstream", a.downstream);
  h += hudLines("Peers", a.peers);
  h += hudLines("VLANs", a.vlans);
  h += hudLines("Networks", a.networks);
  h += hudLines("Access", a.reaches);
  h += (vmid ? '<button class="small" id="ciDet" type="button">Ports</button> ' : "") + '<button class="small ghost" id="ciClear" type="button">Clear</button>';
  el.innerHTML = h;
  el.classList.add("device");
  el.classList.remove("hidden");
  const det = $("#ciDet");
  if (det && vmid) det.onclick = ev => { ev.stopPropagation(); devDetails(vmid); };
  $("#ciClear").onclick = ev => { ev.stopPropagation(); clearCableFocus(); };
}
function rackAccess(spec) {
  if (!S.rack || !spec) return null;
  if (spec.vmid != null && spec.vmid !== "") {
    const g = (S.rack.guests || []).find(x => String(x.vmid) === String(spec.vmid));
    return g && g.access;
  }
  const s = (S.rack.switches || []).find(x => x.bridge === spec.bridge);
  return s && s.access;
}
function selectRackDevice(spec) {
  const svg = $("#rack");
  if (!svg || !spec) return;
  const ids = [];
  svg.querySelectorAll(".cable").forEach(el => {
    const cid = el.getAttribute("data-cid");
    if (!cid) return;
    if (spec.vmid != null && spec.vmid !== "" && el.getAttribute("data-vmid") === String(spec.vmid)) ids.push(cid);
    if (spec.bridge && (el.getAttribute("data-bridge") === spec.bridge || el.getAttribute("data-bridge2") === spec.bridge)) ids.push(cid);
  });
  const access = rackAccess(spec);
  const title = spec.name || (spec.vmid != null && spec.vmid !== "" ? "VM " + spec.vmid : spec.bridge);
  S.cable = {id: spec.vmid != null && spec.vmid !== "" ? "dev:" + spec.vmid : "br:" + spec.bridge, view: "rack", kind: "device", cableIds: ids, title: title, access: access, note: spec.note || "", vmid: spec.vmid || ""};
  applyRackFocus();
  showDeviceHud(title, access, spec.note || "", spec.vmid || "");
}
function bindChassis(el, spec) {
  if (!el) return;
  el.style.cursor = "pointer";
  el.addEventListener("click", ev => {
    const t = ev.target;
    if (t.closest && t.closest(".port, .fpwarn, .cable, .cable-hit")) return;
    ev.stopPropagation();
    selectRackDevice(spec);
  });
}
window.selectRackDevice = selectRackDevice;
function clearCableFocus() {
  S.cable = null; S.cableDetails = null; S.preview = null;
  topoFlow(false);
  if (S.cy) {
    S.cy.elements().removeClass("dim hot lit preview");
    if (S.linkFilter && S.topoView === "links") applyLegendHighlight();
  }
  const svg = $("#rack");
  if (svg) {
    svg.classList.remove("focusing");
    svg.querySelectorAll(".cable-flow").forEach(el => el.remove());
    svg.querySelectorAll(".hot,.preview,.dev-hot,.port-hot,.dev-preview,.port-preview").forEach(el => el.classList.remove("hot", "preview", "dev-hot", "port-hot", "dev-preview", "port-preview"));
  }
  const info = $("#cableInfo");
  if (info) { info.classList.add("hidden"); info.classList.remove("device"); }
}
function cssAttr(v) { return String(v == null ? "" : v).replace(/\\/g, "\\\\").replace(/"/g, '\\"'); }
function markEnds(path, portCls, devCls) {
  const svg = $("#rack"); if (!svg || !path) return;
  const vmid = path.getAttribute("data-vmid"), idx = path.getAttribute("data-idx");
  const br = path.getAttribute("data-bridge"), port = path.getAttribute("data-port");
  const br2 = path.getAttribute("data-bridge2"), port2 = path.getAttribute("data-port2");
  const add = (sel, cls) => { try { svg.querySelectorAll(sel).forEach(el => el.classList.add(cls)); } catch (e) {} };
  if (vmid) add('g.faceplate[data-vmid="' + cssAttr(vmid) + '"], g.devbox[data-vmid="' + cssAttr(vmid) + '"]', devCls);
  if (vmid && idx !== null && idx !== "") add('g.port[data-vmid="' + cssAttr(vmid) + '"][data-nic="' + cssAttr(idx) + '"]', portCls);
  if (br) add('g.swbox[data-bridge="' + cssAttr(br) + '"]', devCls);
  if (br && port) add('g.port[data-bridge="' + cssAttr(br) + '"][data-port="' + cssAttr(port) + '"]', portCls);
  if (br2) add('g.swbox[data-bridge="' + cssAttr(br2) + '"]', devCls);
  if (br2 && port2) add('g.port[data-bridge="' + cssAttr(br2) + '"][data-port="' + cssAttr(port2) + '"]', portCls);
}
function applyRackFocus() {
  const svg = $("#rack"); if (!svg) return;
  svg.querySelectorAll(".cable-flow").forEach(el => el.remove());
  svg.querySelectorAll(".hot,.dev-hot,.port-hot").forEach(el => el.classList.remove("hot", "dev-hot", "port-hot"));
  svg.classList.remove("focusing");
  if (!S.cable || S.cable.view !== "rack") return;
  const ids = S.cable.kind === "device" ? (S.cable.cableIds || []) : [S.cable.id];
  const want = {};
  ids.forEach(id => { if (id) want[id] = 1; });
  const paths = [];
  svg.querySelectorAll(".cable").forEach(el => { if (want[el.getAttribute("data-cid")]) paths.push(el); });
  if (!paths.length && S.cable.kind !== "device") return;
  svg.classList.add("focusing");
  const ov = svg.querySelector(".cableoverlay") || sv("g", {class: "cableoverlay"}, svg);
  svg.appendChild(ov);
  paths.forEach(path => {
    path.classList.add("hot");
    markEnds(path, "port-hot", "dev-hot");
    if (!REDUCE && paths.length <= 24) {
      const flow = path.cloneNode(false);
      flow.setAttribute("class", "cable-flow");
      flow.removeAttribute("stroke-dasharray");
      flow.setAttribute("stroke", "#f4feff");
      flow.style.pointerEvents = "none";
      ov.appendChild(flow);
    }
  });
  if (S.cable.kind === "device") {
    if (S.cable.vmid) svg.querySelectorAll('g.faceplate[data-vmid="' + cssAttr(S.cable.vmid) + '"], g.devbox[data-vmid="' + cssAttr(S.cable.vmid) + '"]').forEach(el => el.classList.add("dev-hot"));
    const br = String(S.cable.id || "").indexOf("br:") === 0 ? String(S.cable.id).slice(3) : "";
    if (br) svg.querySelectorAll('g.swbox[data-bridge="' + cssAttr(br) + '"]').forEach(el => el.classList.add("dev-hot"));
  }
  const shown = svg.querySelector(".cable-flow") || paths[0];
  if (shown) requestAnimationFrame(() => scrollPathIntoView(shown));
}
function scrollPathIntoView(path) {
  const wrap = $("#rackWrap"); if (!wrap || !path || !path.getBoundingClientRect) return;
  const pr = path.getBoundingClientRect(), wr = wrap.getBoundingClientRect();
  if (!pr.width && !pr.height) return;
  const cx = pr.left + pr.width / 2, cy = pr.top + Math.min(pr.height / 2, 120);
  if (cx < wr.left + 30 || cx > wr.right - 30 || cy < wr.top + 30 || cy > wr.bottom - 70) {
    wrap.scrollLeft += cx - (wr.left + wr.width / 2);
    wrap.scrollTop += cy - (wr.top + wr.height / 2);
  }
}
function previewRack(cid) {
  if (S.cable || S.preview === cid) return;
  clearRackPreview();
  S.preview = cid;
  const svg = $("#rack"); if (!svg) return;
  let path = null;
  svg.querySelectorAll(".cable").forEach(el => { if (el.getAttribute("data-cid") === cid) path = el; });
  if (!path) return;
  path.classList.add("preview");
  markEnds(path, "port-preview", "dev-preview");
}
function clearRackPreview() {
  S.preview = null;
  const svg = $("#rack"); if (!svg) return;
  svg.querySelectorAll(".preview,.port-preview,.dev-preview").forEach(el => el.classList.remove("preview", "port-preview", "dev-preview"));
}
function ensureGlow(svg) {
  if (svg.querySelector("#nbglow")) return;
  const defs = sv("defs", {}, svg);
  const f = sv("filter", {id: "nbglow", x: "-50%", y: "-50%", width: "200%", height: "200%"}, defs);
  sv("feGaussianBlur", {in: "SourceGraphic", stdDeviation: "2.4", result: "b"}, f);
  const m = sv("feMerge", {}, f);
  sv("feMergeNode", {in: "b"}, m);
  sv("feMergeNode", {in: "SourceGraphic"}, m);
  svg.insertBefore(defs, svg.firstChild);
}
function ortho(pts, rad) {
  const p = [];
  for (const q of pts) {
    if (!p.length || Math.abs(q[0] - p[p.length - 1][0]) > 0.6 || Math.abs(q[1] - p[p.length - 1][1]) > 0.6) p.push(q);
  }
  if (p.length < 2) return "";
  const c = [p[0]];
  for (let i = 1; i < p.length - 1; i++) {
    const a = c[c.length - 1], b = p[i], d = p[i + 1];
    const col = (Math.abs(a[0] - b[0]) < 0.6 && Math.abs(b[0] - d[0]) < 0.6) || (Math.abs(a[1] - b[1]) < 0.6 && Math.abs(b[1] - d[1]) < 0.6);
    if (!col) c.push(b);
  }
  c.push(p[p.length - 1]);
  const n = x => Math.round(x * 10) / 10;
  if (c.length === 2) return "M" + n(c[0][0]) + "," + n(c[0][1]) + " L" + n(c[1][0]) + "," + n(c[1][1]);
  let d = "M" + n(c[0][0]) + "," + n(c[0][1]);
  for (let i = 1; i < c.length - 1; i++) {
    const x0 = c[i - 1][0], y0 = c[i - 1][1], x1 = c[i][0], y1 = c[i][1], x2 = c[i + 1][0], y2 = c[i + 1][1];
    const v1x = x1 - x0, v1y = y1 - y0, v2x = x2 - x1, v2y = y2 - y1;
    const l1 = Math.hypot(v1x, v1y) || 1, l2 = Math.hypot(v2x, v2y) || 1;
    const rr = Math.min(rad, l1 / 2.3, l2 / 2.3);
    if (rr < 1.2) { d += " L" + n(x1) + "," + n(y1); continue; }
    d += " L" + n(x1 - v1x / l1 * rr) + "," + n(y1 - v1y / l1 * rr) + " Q" + n(x1) + "," + n(y1) + " " + n(x1 + v2x / l2 * rr) + "," + n(y1 + v2y / l2 * rr);
  }
  d += " L" + n(c[c.length - 1][0]) + "," + n(c[c.length - 1][1]);
  return d;
}
function segHits(x1, y1, x2, y2, b) {
  const minx = Math.min(x1, x2), maxx = Math.max(x1, x2), miny = Math.min(y1, y2), maxy = Math.max(y1, y2);
  return !(maxx < b.x || minx > b.x + b.w || maxy < b.y || miny > b.y + b.h);
}
function prepareCables(list) {
  const groups = new Map();
  for (const it of list) {
    const aCx = it.aBox.x + it.aBox.w / 2, bCx = it.bBox.x + it.bBox.w / 2;
    const aCy = it.aBox.y + it.aBox.h / 2, bCy = it.bBox.y + it.bBox.h / 2;
    it.vertical = Math.abs(bCy - aCy) >= Math.abs(bCx - aCx) * 0.45;
    const key = it.vertical
      ? "v" + Math.round(Math.min(it.aBox.y + it.aBox.h, it.bBox.y + it.bBox.h) / 28) + ":" + Math.round(Math.max(it.aBox.y, it.bBox.y) / 28)
      : "h" + Math.round(Math.min(it.aBox.x + it.aBox.w, it.bBox.x + it.bBox.w) / 28) + ":" + Math.round(Math.max(it.aBox.x, it.bBox.x) / 28);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(it);
  }
  for (const g of groups.values()) {
    g.sort((p, q) => (p.a.x + p.b.x) - (q.a.x + q.b.x) || p.a.y - q.a.y);
    const s = g[0];
    let gap = 48;
    if (s.vertical) gap = Math.max(18, Math.max(s.aBox.y, s.bBox.y) - Math.min(s.aBox.y + s.aBox.h, s.bBox.y + s.bBox.h));
    else gap = Math.max(18, Math.max(s.aBox.x, s.bBox.x) - Math.min(s.aBox.x + s.aBox.w, s.bBox.x + s.bBox.w));
    const pitch = Math.min(9, Math.max(3.2, (gap - 14) / Math.max(1, g.length)));
    g.forEach((it, i) => { it.lane = i - (g.length - 1) / 2; it.pitch = pitch; });
  }
}
function lineHits(x1, y1, x2, y2, boxes) {
  return boxes.some(b => segHits(x1, y1, x2, y2, b));
}
function clearX(y1, y2, prefer, boxes, bounds) {
  const miny = Math.min(y1, y2), maxy = Math.max(y1, y2);
  const hit = x => boxes.some(b => x >= b.x - 4 && x <= b.x + b.w + 4 && maxy >= b.y - 2 && miny <= b.y + b.h + 2);
  const ok = x => x > bounds.minX + 4 && x < bounds.maxX - 4 && !hit(x);
  if (ok(prefer)) return prefer;
  for (let d = 7; d < 4000; d += 7) {
    if (ok(prefer - d)) return prefer - d;
    if (ok(prefer + d)) return prefer + d;
  }
  return Math.max(bounds.minX + 6, Math.min(bounds.maxX - 6, prefer));
}
function routeLink(a, b, aBox, bBox, lane, pitch, boxes, bounds) {
  const off = Math.max(-26, Math.min(26, (lane || 0) * Math.min(pitch || 6, 7)));
  const others = boxes.filter(bx => bx !== aBox && bx !== bBox);
  const aCx = aBox.x + aBox.w / 2, aCy = aBox.y + aBox.h / 2, bCx = bBox.x + bBox.w / 2, bCy = bBox.y + bBox.h / 2;
  const sideBySide = Math.abs(bCx - aCx) > Math.abs(bCy - aCy) * 1.15 && Math.abs(bCy - aCy) < Math.max(aBox.h, bBox.h);
  let pts;
  if (sideBySide) {
    const left = aCx <= bCx ? aBox : bBox, right = aCx <= bCx ? bBox : aBox;
    const gapL = left.x + left.w + 8, gapR = right.x - 8;
    if (gapR - gapL > 14) {
      let x = Math.min(gapR - 4, Math.max(gapL + 4, (gapL + gapR) / 2 + off));
      if (lineHits(x, Math.min(a.y, b.y), x, Math.max(a.y, b.y), others)) x = clearX(a.y, b.y, x, others, bounds);
      pts = [[a.x, a.y], [x, a.y], [x, b.y], [b.x, b.y]];
    } else {
      const y = Math.max(aBox.y + aBox.h, bBox.y + bBox.h) + 14 + off * 0.4;
      pts = [[a.x, a.y], [a.x, y], [b.x, y], [b.x, b.y]];
    }
  } else {
    const aAbove = aCy <= bCy;
    let yA = aAbove ? aBox.y + aBox.h + 12 : aBox.y - 12;
    let yB = aAbove ? bBox.y - 12 : bBox.y + bBox.h + 12;
    yA += aAbove ? Math.max(0, off) : Math.min(0, off);
    yB += aAbove ? Math.min(0, off) : Math.max(0, off);
    // boxes are close enough to share one channel
    if ((aAbove && yA >= yB - 8) || (!aAbove && yB >= yA - 8)) {
      const top = Math.min(aBox.y + aBox.h, bBox.y + bBox.h), bot = Math.max(aBox.y, bBox.y);
      const mid = top + Math.max(8, (bot - top) / 2) + off * 0.35;
      yA = yB = Math.min(bot - 4, Math.max(top + 4, mid));
    }
    if (yA === yB) pts = [[a.x, a.y], [a.x, yA], [b.x, yA], [b.x, b.y]];
    else {
      let x = clearX(yA, yB, (a.x + b.x) / 2 + off, others, bounds);
      const shifted = x + off * 0.25;
      if (!lineHits(shifted, yA, shifted, yB, others)) x = shifted;
      pts = [[a.x, a.y], [a.x, yA], [x, yA], [x, yB], [b.x, yB], [b.x, b.y]];
    }
  }
  return ortho(pts, 8);
}
function occFacts(o, s, p) {
  const fp = fpPortOf(o.vmid, o.idx), st = stateOf(o);
  return {id: o.vmid + ":" + o.idx, aDev: o.name, aPort: fp ? fp.port : (o.ifname || o.key), bDev: s.label, bPort: p.name,
    speed: (p.speed && p.media !== "virtual" ? p.speed : "") || (fp && fp.speed) || "",
    vlan: o.trunks ? "trunk " + o.trunks : o.tag ? "VLAN " + o.tag : "untagged", state: st, cable: o.cable || "", role_label: o.role_label || ""};
}
function tagNics(nicPos, g, box) {
  for (const n of g.nics) { const p = nicPos[g.vmid + ":" + n.idx]; if (p) p.box = box; }
}
function paintCable(parent, d, cid, attrs, tip, onClick) {
  const hit = sv("path", {d: d, class: "cable-hit", fill: "none", stroke: "transparent", "stroke-width": 12, "data-cid": cid}, parent);
  const path = sv("path", Object.assign({d: d, fill: "none", class: "cable", "data-cid": cid}, attrs), parent);
  const wire = el => {
    el.addEventListener("mousemove", ev => { previewRack(cid); tipShow(ev, tip); });
    el.addEventListener("mouseleave", ev => {
      tipHide();
      const rel = ev.relatedTarget;
      if (rel && rel.getAttribute && rel.getAttribute("data-cid") === cid) return;
      if (S.preview === cid) clearRackPreview();
    });
    el.addEventListener("click", ev => { ev.stopPropagation(); onClick(); });
  };
  wire(hit); wire(path);
  return path;
}

/* ---------------- cables / rack view (SVG) ---------------- */
const NS = "http://www.w3.org/2000/svg";
function sv(tag, attrs, parent) { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (parent) parent.appendChild(e); return e; }
function clipSvgText(el, full, maxW) {
  el.textContent = full;
  let w = full.length * 7.2;
  try { w = el.getComputedTextLength(); } catch (e) {}
  if (w > maxW && full.length > 4) {
    const n = Math.max(4, Math.floor(full.length * maxW / w) - 1);
    el.textContent = full.slice(0, n) + "…";
    const tip = document.createElementNS(NS, "title"); tip.textContent = full; el.appendChild(tip);
  }
}
async function loadRack() {
  [S.rack, FACEPLATES] = await Promise.all([api("rack"), api("faceplates")]);
  const f = $("#rackFilter"), cur = f.value;
  f.innerHTML = '<option value="cabinet">Cabinet (2×12U)</option><option value="equip">All equipment</option><option value="all">All switches</option><option value="core">Core: SW-A, SW-B, vmbr0</option>' + S.rack.switches.map(s => `<option value="${s.bridge}">${esc(s.label)} (${s.bridge})</option>`).join("");
  f.value = cur || "cabinet";
  drawRack();
}
$("#rackFilter").onchange = drawRack; $("#rackSetup").onchange = drawRack;
$("#editMode").onchange = e => { S.edit = e.target.checked; $("#editHint").classList.toggle("hidden", !S.edit); drawRack(); };
function applyRackZoom() {
  const svg = $("#rack"); if (!svg || !svg.viewBox || !svg.viewBox.baseVal.width) return;
  const vb = svg.viewBox.baseVal;
  svg.setAttribute("width", vb.width * S.zoom); svg.setAttribute("height", vb.height * S.zoom);
  const lab = $("#zoomLbl"); if (lab) lab.textContent = Math.round(S.zoom * 100) + "%";
}
function rackFit() {
  const svg = $("#rack"), wrap = $("#rackWrap");
  if (!svg || !wrap || !svg.viewBox.baseVal.width) return;
  const vb = svg.viewBox.baseVal, aw = Math.max(40, wrap.clientWidth - 16), ah = Math.max(40, wrap.clientHeight - 16);
  const both = Math.min(aw / vb.width, ah / vb.height), fitW = aw / vb.width;
  S.zoom = Math.max(0.15, Math.min(1.5, both >= 0.42 ? both : fitW));
  applyRackZoom(); wrap.scrollTo(0, 0);
}
function rackFinish(svg, W, H) {
  ensureGlow(svg);
  const bg = sv("rect", {class: "rackbg", x: -20, y: -20, width: W + 40, height: H + 60, fill: "transparent"});
  svg.insertBefore(bg, svg.firstChild);
  bg.addEventListener("click", () => clearCableFocus());
  svg.setAttribute("viewBox", "0 0 " + W + " " + H);
  applyRackZoom();
  if (S.cable && S.cable.view === "rack") {
    applyRackFocus();
    if (S.cable.kind === "device") showDeviceHud(S.cable.title, S.cable.access, S.cable.note, S.cable.vmid);
    else if (S.cable.facts) showCableInfo(S.cable.facts, S.cable.details);
  }
}
$("#zoomIn").onclick = () => { S.zoom = Math.min(2.4, S.zoom * 1.12); applyRackZoom(); };
$("#zoomOut").onclick = () => { S.zoom = Math.max(0.15, S.zoom / 1.12); applyRackZoom(); };
$("#rackFit").onclick = () => rackFit();
function stateOf(o) { return o.link_down ? "down" : (o.status !== "running" ? "off" : "up"); }
const COL = {up: "#1ee08a", down: "#ff5d6c", off: "#8b9bb0"};
function drawRack() {
  const R = S.rack; if (!R) return;
  const svg = $("#rack"); svg.innerHTML = "";
  const filt = $("#rackFilter").value, setup = $("#rackSetup").checked;
  const cab = $("#cabinetView");
  if (filt === "cabinet") {
    S.zoomFor = "cabinet";
    if (cab) { cab.classList.remove("hidden"); if (window.renderCabinet) renderCabinet(); }
    $("#rackWrap").classList.add("hidden");
    return;
  }
  if (cab) cab.classList.add("hidden");
  $("#rackWrap").classList.remove("hidden");
  const first = S.zoomFor !== filt;
  if (filt === "equip") { S.zoomFor = "equip"; drawAllEquipment(R, svg, setup); if (first) rackFit(); return; }
  S.zoomFor = filt;
  let sws = R.switches.filter(s => setup || s.bridge !== "labjump");
  if (filt === "core") sws = sws.filter(s => ["labswa", "labswb", "labsvc"].includes(s.bridge));
  else if (filt !== "all") sws = sws.filter(s => s.bridge === filt);
  const swSet = new Set(sws.map(s => s.bridge));
  const PW = 30, PH = 24, CX = 330, PER = 14;
  const portPos = {}; let y = 20;
  const swBox = {};
  const boxes = [];
  const swLayer = sv("g", {class: "swlayer"}, svg);   // shifted right below when the left column (wide faceplates) needs room
  for (const s of sws) {
    const rows = Math.ceil(s.ports.length / PER), w = Math.min(PER, s.ports.length) * PW + 20, h = 34 + rows * (PH + 18);
    const x0 = CX + (PER * PW + 20 - w) / 2;
    const box = {x: x0, y: y, w: w, h: h};
    boxes.push(box);
    const g = sv("g", {class: "swbox" + (s.external ? " external" : ""), "data-bridge": s.bridge}, swLayer);
    bindChassis(g, {bridge: s.bridge, name: s.label, note: s.note});
    sv("rect", {x: x0, y, width: w, height: h, rx: 8, fill: "#12263a", stroke: "#3df0ff", "stroke-width": 1.2}, g);
    const t = sv("text", {x: x0 + 10, y: y + 17, fill: "#e7fbff", "font-size": 12, "font-weight": 700}, g);
    clipSvgText(t, s.label + " · " + s.model, w - 18);
    s.ports.forEach((p, i) => {
      const r = Math.floor(i / PER), c = i % PER, px = x0 + 10 + c * PW, py = y + 26 + r * (PH + 18);
      const o = p.occupant, st = o ? stateOf(o) : null;
      const pg = sv("g", {class: "port", "data-bridge": s.bridge, "data-port": p.name}, g);
      const fill = p.mode === "isl" || p.host ? "#4f6b94" : o ? (st === "up" ? "#c9f0d8" : st === "down" ? "#f9caca" : "#dde2ea") : "#0e1726";
      portShape(pg, p.media, px, py, PW - 6, PH - 6, fill, o && o.mismatches && o.mismatches.length ? "#e08a00" : "#6b7d99", o && o.mismatches && o.mismatches.length ? 2.5 : 1);
      const lt = sv("text", {x: px + (PW - 6) / 2, y: py + PH + 4, "text-anchor": "middle", fill: "#c9d4e5", "font-size": 8.5}, pg); lt.textContent = p.name;
      mediaTag(pg, p.media, px + (PW - 6) / 2, py + PH + 12);
      if (p.mode === "access" || p.mode === "trunk") { const vt = sv("text", {x: px + (PW - 6) / 2, y: py + 12, "text-anchor": "middle", fill: o ? "#123" : "#7f93b3", "font-size": 7.5}, pg); vt.textContent = p.mode === "access" ? p.vlan : "T"; }
      portPos[s.bridge + "/" + p.name] = {x: px + (PW - 6) / 2, y: py + (PH - 6) / 2, s, p, box: box};
      pg.addEventListener("mousemove", ev => tipShow(ev, portTip(s, p)));
      pg.addEventListener("mouseleave", tipHide);
      pg.addEventListener("click", () => { if (o) portDetails(o.vmid, o.idx, null, Object.assign({label: s.label}, p)); else panel(`<h2>${esc(s.label)} ${esc(p.name)}</h2>${p.speed && p.media !== "virtual" ? "<p>Connector: <b>" + esc(p.speed) + "</b></p>" : ""}<p>Mode: <b>${esc(p.mode)}</b> ${esc(p.vlan || "")} ${p.cable ? "· cable " + esc(p.cable) : ""}</p><p>${esc(p.host || "Free port")}</p><p><button class="ghost" onclick="simFor('${s.bridge}','${esc(p.name)}')">Plug in a device here (simulate)</button></p>`); });
    });
    swBox[s.bridge] = {x0, y, w, h, box: box};
    y += h + 48;
  }
  // guests attached to the shown switches
  const att = R.guests.filter(g => g.nics.some(n => swSet.has(n.bridge)));
  const left = [], right = [];
  const centerY = g => { const ys = g.nics.filter(n => swSet.has(n.bridge)).map(n => swBox[n.bridge].y); return ys.reduce((a, b) => a + b, 0) / ys.length; };
  att.sort((a, b) => centerY(a) - centerY(b)).forEach((g, i) => (i % 2 ? right : left).push(g));
  const GW = 230;
  const colWidth = list => Math.max(GW, ...list.filter(fpOf).map(g => fpSize(g).w));
  const sideW = {L: colWidth(left), R: colWidth(right)};
  const dx = Math.max(0, 20 + sideW.L + 120 - CX);
  if (dx) {
    swLayer.setAttribute("transform", "translate(" + dx + ",0)");
    for (const k in portPos) portPos[k].x += dx;
    const seen = new Set();
    for (const k in portPos) { const b = portPos[k].box; if (b && !seen.has(b)) { b.x += dx; seen.add(b); } }
    for (const k in swBox) swBox[k].x0 += dx;
  }
  const LX = 20, RX = CX + dx + PER * PW + 20 + 130;
  const nicPos = {};
  const place = (list, x, side) => {
    let gy = 20;
    for (const g of list) {
      const nics = g.nics.filter(n => setup || n.bridge !== "labjump");
      gy = Math.max(gy, centerY(g) - 10);
      if (fpOf(g)) {
        const z = fpSize(g), colW = sideW[side], fx = side === "L" ? x + colW - z.w : x;
        drawFaceplate(svg, g, fx, gy, nicPos);
        const box = {x: fx, y: gy, w: z.w, h: z.h}; boxes.push(box); tagNics(nicPos, g, box);
        gy += z.h + 22;
        continue;
      }
      const h = 26 + nics.length * 20;
      const gg = sv("g", {class: "devbox", "data-vmid": g.vmid}, svg);
      const box = {x: x, y: gy, w: GW, h: h}; boxes.push(box);
      sv("rect", {x, y: gy, width: GW, height: h, rx: 7, fill: "#101a28", stroke: g.status === "running" ? "#3dffb0" : "#ff5d6c", "stroke-width": 1.6}, gg);
      const t = sv("text", {x: x + 8, y: gy + 16, "font-size": 12, "font-weight": 700, fill: "#e7f6ff"}, gg);
      clipSvgText(t, g.name + " (" + g.vmid + ")", GW - 16);
      bindChassis(gg, {vmid: g.vmid, name: g.name});
      nics.forEach((n, i) => {
        const ny = gy + 24 + i * 20, px = side === "L" ? x + GW - 16 : x + 4;
        const ng = sv("g", {class: "port", "data-vmid": g.vmid, "data-nic": n.idx}, gg);
        sv("rect", {x: px, y: ny, width: 12, height: 12, rx: 2, fill: n.link_down ? "#f9caca" : "#c9f0d8", stroke: n.mismatches.length ? "#e08a00" : "#6b7d99", "stroke-width": n.mismatches.length ? 2.5 : 1}, ng);
        const lt = sv("text", {x: side === "L" ? px - 4 : px + 16, y: ny + 10, "text-anchor": side === "L" ? "end" : "start", "font-size": 10, fill: "#c5d7e6"}, ng);
        lt.textContent = n.key + " " + n.ifname + (n.cable ? " · " + n.cable : "");
        nicPos[g.vmid + ":" + n.idx] = {x: side === "L" ? px + 12 : px, y: ny + 6, g, n, box: box};
        ng.addEventListener("click", () => portDetails(g.vmid, n.idx));
        ng.addEventListener("mousemove", ev => tipShow(ev, `${g.name} ${n.key} (${n.ifname})\n${n.bridge} · ${vlanTxt(n)}\nMAC ${n.mac}${n.cable ? "\ncable " + n.cable : ""}\nlink ${n.link_down ? "DOWN" : "up"}${n.mismatches.length ? "\nmismatch: " + n.mismatches.join(", ") : ""}`));
        ng.addEventListener("mouseleave", tipHide);
      });
      gy += h + 12;
    }
    return gy;
  };
  const hL = place(left, LX, "L"), hR = place(right, RX, "R");
  const W = RX + sideW.R + 30, H = Math.max(y, hL, hR) + 56;
  const bounds = {minX: 8, maxX: W - 8, maxY: H - 8};
  const cables = sv("g", {class: "cables"}, svg);
  svg.insertBefore(cables, svg.firstChild);
  const ends = sv("g", {class: "cableends"}, svg);
  const jobs = [];
  for (const s of sws) for (const p of s.ports) {
    const o = p.occupant; if (!o) continue;
    const a = nicPos[o.vmid + ":" + o.idx], b = portPos[s.bridge + "/" + p.name]; if (!a || !b || !a.box || !b.box) continue;
    jobs.push({a: a, b: b, aBox: a.box, bBox: b.box, o: o, s: s, p: p});
  }
  for (const hl of R.host_links) {
    const a = portPos[hl.a[0] + "/" + hl.a[1]], b = portPos[hl.b[0] + "/" + hl.b[1]]; if (!a || !b || !a.box || !b.box) continue;
    jobs.push({a: a, b: b, aBox: a.box, bBox: b.box, hl: hl});
  }
  prepareCables(jobs);
  for (const job of jobs) {
    const d = routeLink(job.a, job.b, job.aBox, job.bBox, job.lane, job.pitch, boxes, bounds);
    if (job.hl) {
      const hl = job.hl, a = job.a, b = job.b, cid = "host:" + hl.id;
      const facts = {id: cid, aDev: a.s.label, aPort: a.p.name, bDev: b.s.label, bPort: b.p.name, speed: a.p.speed || "host link", vlan: hl.label, state: "up", cable: hl.id, role_label: hl.role_label || ""};
      paintCable(cables, d, cid, {stroke: "#59b7ff", "stroke-width": 2.6, opacity: .9, "data-bridge": a.s.bridge, "data-port": a.p.name, "data-bridge2": b.s.bridge, "data-port2": b.p.name}, hl.label + "\nhost link (01-host-network.sh); not editable here", () => {
        S.cable = {id: cid, view: "rack", kind: "cable", facts: facts}; applyRackFocus(); showCableInfo(facts, null);
      });
    } else {
      const o = job.o, s = job.s, p = job.p, b = job.b, st = stateOf(o), col = o.mismatches && o.mismatches.length ? "#ffb020" : COL[st];
      const cid = o.vmid + ":" + o.idx;
      const facts = occFacts(o, s, p);
      const tip = o.name + " " + o.key + " -> " + s.label + " " + p.name + "\n" + facts.vlan + (o.cable ? " · " + o.cable : "") + "\n" + (st === "down" ? "UNPLUGGED (link_down=1)" : st === "off" ? "guest is off" : "link up");
      paintCable(cables, d, cid, {stroke: col, "stroke-width": o.trunks ? 3.6 : 2.1, "stroke-dasharray": st === "down" ? "6 4" : "", opacity: .9, "data-vmid": o.vmid, "data-idx": o.idx, "data-bridge": s.bridge, "data-port": p.name}, tip, () => {
        S.cable = {id: cid, view: "rack", kind: "cable", facts: facts, details: () => portDetails(o.vmid, o.idx, null, Object.assign({label: s.label}, p))};
        applyRackFocus(); showCableInfo(facts, S.cable.details);
        if (S.edit) cableMenu(o, s, p);
      });
      const end = sv("circle", {cx: b.x, cy: b.y, r: S.edit ? 7 : 3.2, fill: col, stroke: "#071018", "stroke-width": 1.2, style: S.edit ? "cursor:grab" : ""}, ends);
      if (S.edit && !s.external) end.addEventListener("pointerdown", ev => startDrag(ev, o, s, p, b, svg));
    }
  }
  rackFinish(svg, W, H);
  if (first) rackFit();
}

/* ---- "All equipment": tiered overview of every switch/bridge faceplate, every VM/CT and every cable ---- */
const EQ_TIERS = [
  {label: "1 · Internet", rows: [[{k: "sw", id: "labinet"}]]},
  {label: "2 · ISP modems + upstream simulators", rows: [[1, 2, 3, 4, 5].map(i => ({k: "guest", id: 9010 + i})), [1, 2, 3, 4, 5].map(i => ({k: "sw", id: "labisp" + i}))]},
  {label: "3 · Edge pfSense HA (+ direct SYNC cables)", rows: [[{k: "guest", id: 9021}, {k: "sw", id: "labsync1"}, {k: "sw", id: "labsync2"}, {k: "guest", id: 9022}]]},
  {label: "4 · Core: SW-A, SW-B, Proxmox vmbr0 + hosted services", rows: [[{k: "sw", id: "labswa"}, {k: "sw", id: "labswb"}],
      [{k: "sw", id: "labsvc"}], [{k: "guests", ids: [9631, 9636, 9637, 9638, 9640, 9641]}]]},
  {label: "5 · Routers: MikroTik BNG, home pfSense, VyOS (ER7206)", rows: [[{k: "guest", id: 9031}, {k: "guest", id: 9041}, {k: "guest", id: 9051}]]},
  {label: "6 · Distribution + home switches, OLT", rows: [[{k: "sw", id: "labpon"}, {k: "sw", id: "labolt"}, {k: "sw", id: "labhome"}, {k: "sw", id: "labcctv"}, {k: "sw", id: "lablan"}]]},
  {label: "7 · Subscribers, home clients, lab PC, admin", rows: [[{k: "guests", ids: [9033, 9032, 9740, 9742, 9744, 9745, 9746, 9750, 9799]}]]},
  {label: "8 · External host (read-only)", rows: [[{k: "guest", id: 9650}, {k: "sw", id: "vmbr1"}]]},
];
const EQ = {PW: 28, PH: 22, PER: 14, GW: 214, GAP: 52, LEFT: 86, CHAN: 76};
function eqSwitchSize(s) {
  const per = Math.min(EQ.PER, Math.max(1, s.ports.length)), rows = Math.ceil(s.ports.length / per);
  return {w: per * EQ.PW + 16, h: 30 + rows * (EQ.PH + 14), per};
}
function eqGuestSize(g, setup) { return fpOf(g) ? fpSize(g) : {w: EQ.GW, h: 24 + g.nics.filter(n => setup || n.bridge !== "labjump").length * 17}; }
function guestCardSize(g, setup) { return eqGuestSize(g, setup); }
/* fit the whole width of the All-equipment view into the visible area (phones: about 0.3) */
function eqFitZoom(R, setup) {
  const wrap = $("#rackWrap"), avail = wrap.clientWidth - 4;
  if (!avail) return;
  const swBy = {}; R.switches.forEach(s => swBy[s.bridge] = s);
  const gBy = {}; R.guests.forEach(g => gBy[g.vmid] = g);
  let maxRowW = 0;
  for (const t of EQ_TIERS) for (const r of t.rows) {
    const ws = r.map(it => it.k === "sw" ? (swBy[it.id] ? eqSwitchSize(swBy[it.id]).w : 0) : it.k === "guest" ? (gBy[it.id] ? EQ.GW : 0)
      : (() => { const n = it.ids.filter(i => gBy[i]).length, per = Math.min(3, n); return per * EQ.GW + (per - 1) * 20; })());
    maxRowW = Math.max(maxRowW, ws.reduce((a, b) => a + b, 0) + (ws.length - 1) * EQ.GAP);
  }
  if (setup && swBy.labjump) maxRowW = Math.max(maxRowW, eqSwitchSize(swBy.labjump).w);
  const W = EQ.LEFT + maxRowW + 90;
  S.zoom = Math.max(.2, Math.min(1, Math.floor(avail / W * 20) / 20));
}
function drawAllEquipment(R, svg, setup) {
  const swBy = {}, gBy = {};
  R.switches.forEach(s => swBy[s.bridge] = s);
  R.guests.forEach(g => gBy[g.vmid] = g);
  const placed = new Set(), portPos = {}, nicPos = {};
  const tiers = EQ_TIERS.map(t => ({label: t.label, rows: t.rows.map(r => r.slice())}));
  if (setup && swBy.labjump) tiers.push({label: "SETUP net (labjump)", rows: [[{k: "sw", id: "labjump"}]], groups: []});
  // items not placed by the tier table (new guests / bridges) go to an extra tier, so nothing is ever hidden
  const known = new Set();
  tiers.forEach(t => t.rows.forEach(r => r.forEach(it => it.k === "guests" ? it.ids.forEach(i => known.add("g" + i)) : known.add((it.k === "sw" ? "s" : "g") + it.id))));
  const extra = [];
  R.switches.forEach(s => { if (!known.has("s" + s.bridge) && (setup || s.bridge !== "labjump")) extra.push({k: "sw", id: s.bridge}); });
  R.guests.forEach(g => { if (!known.has("g" + g.vmid)) extra.push({k: "guest", id: g.vmid}); });
  if (extra.length) tiers.push({label: "Other", rows: [extra.filter(e => e.k === "sw"), extra.filter(e => e.k === "guest")].filter(r => r.length), groups: []});

  // measure
  const sizeOf = it => {
    if (it.k === "sw") return swBy[it.id] ? eqSwitchSize(swBy[it.id]) : null;
    if (it.k === "guest") return gBy[it.id] ? eqGuestSize(gBy[it.id], setup) : null;
    const gs = it.ids.map(i => gBy[i]).filter(Boolean); if (!gs.length) return null;
    const per = Math.min(3, gs.length), rows = Math.ceil(gs.length / per);
    const rh = []; for (let r = 0; r < rows; r++) rh.push(Math.max(...gs.slice(r * per, r * per + per).map(g => eqGuestSize(g, setup).h)));
    return {w: per * EQ.GW + (per - 1) * 20, h: rh.reduce((a, b) => a + b, 0) + (rows - 1) * 20, per, rh};
  };
  // canvas width = widest tier row
  let maxRowW = 0;
  for (const t of tiers) for (const r of t.rows) { const ws = r.map(sizeOf).filter(Boolean); maxRowW = Math.max(maxRowW, ws.reduce((a, b) => a + b.w, 0) + (ws.length - 1) * EQ.GAP); }
  const W = EQ.LEFT + maxRowW + 90;
  let y = 16;
  const boxes = [];
  const cables = sv("g", {class: "cables"}, svg);       // under the chassis; the selected cable is copied on top
  for (const t of tiers) {
    y += 8;
    const tl = sv("text", {class: "tierlab", x: EQ.LEFT, y: y + 14, "font-size": 12, "font-weight": 700, fill: "#7ee7ff"}, svg); tl.textContent = t.label;
    sv("line", {class: "tierline", x1: EQ.LEFT, y1: y + 20, x2: W - 24, y2: y + 20, stroke: "rgba(61,240,255,.28)", "stroke-width": 1}, svg);
    y += 30;
    for (const row of t.rows) {
      const items = row.filter(it => sizeOf(it));
      const sizes = items.map(sizeOf);
      let x = EQ.LEFT + 8;
      const rowH = Math.max(0, ...sizes.map(z => z.h));
      items.forEach((it, i) => {
        const z = sizes[i];
        if (it.k === "sw") drawEqSwitch(svg, swBy[it.id], x, y, z, portPos, boxes);
        else if (it.k === "guest") drawGuestOrFaceplate(svg, gBy[it.id], x, y, setup, nicPos, boxes);
        else {
          const gs = it.ids.map(k => gBy[k]).filter(Boolean);
          gs.forEach((g, j) => {
            const c = j % z.per, r = Math.floor(j / z.per);
            const gy = y + z.rh.slice(0, r).reduce((a, b) => a + b, 0) + r * 20;
            drawGuestOrFaceplate(svg, g, x + c * (EQ.GW + 20), gy, setup, nicPos, boxes);
          });
        }
        x += z.w + EQ.GAP;
      });
      y += rowH + EQ.CHAN;
    }
    y += 12;
  }
  const H = y + 28;
  const bounds = {minX: 10, maxX: W - 10, maxY: H - 10};
  const ends = sv("g", {class: "cableends"}, svg);
  const jobs = [];
  // cables: switch port occupant -> guest NIC
  for (const s of R.switches) {
    if (!setup && s.bridge === "labjump") continue;
    for (const p of s.ports) {
      const o = p.occupant; if (!o) continue;
      const a = nicPos[o.vmid + ":" + o.idx], b = portPos[s.bridge + "/" + p.name]; if (!a || !b || !a.box || !b.box) continue;
      jobs.push({a: a, b: b, aBox: a.box, bBox: b.box, o: o, s: s, p: p});
    }
  }
  for (const hl of R.host_links) {
    const a = portPos[hl.a[0] + "/" + hl.a[1]], b = portPos[hl.b[0] + "/" + hl.b[1]]; if (!a || !b || !a.box || !b.box) continue;
    jobs.push({a: a, b: b, aBox: a.box, bBox: b.box, hl: hl});
  }
  prepareCables(jobs);
  for (const job of jobs) {
    const d = routeLink(job.a, job.b, job.aBox, job.bBox, job.lane, job.pitch, boxes, bounds);
    if (job.hl) {
      const hl = job.hl, a = job.a, b = job.b, cid = "host:" + hl.id;
      const facts = {id: cid, aDev: a.s.label, aPort: a.p.name, bDev: b.s.label, bPort: b.p.name, speed: a.p.speed || "host link", vlan: hl.label, state: "up", cable: hl.id, role_label: hl.role_label || ""};
      paintCable(cables, d, cid, {stroke: "#59b7ff", "stroke-width": 2.6, opacity: .85, "data-bridge": a.s.bridge, "data-port": a.p.name, "data-bridge2": b.s.bridge, "data-port2": b.p.name}, hl.label + "\nhost link (01-host-network.sh); not editable here", () => {
        S.cable = {id: cid, view: "rack", kind: "cable", facts: facts}; applyRackFocus(); showCableInfo(facts, null);
      });
    } else {
      const o = job.o, s = job.s, p = job.p, b = job.b, st = stateOf(o), col = o.mismatches && o.mismatches.length ? "#ffb020" : COL[st];
      const cid = o.vmid + ":" + o.idx;
      const facts = occFacts(o, s, p);
      const label = o.name + " " + o.key + " -> " + s.label + " " + p.name + "\n" + facts.vlan + (o.cable ? " · " + o.cable : "") + "\n" + (st === "down" ? "UNPLUGGED (link_down=1)" : st === "off" ? "guest is off" : "link up");
      paintCable(cables, d, cid, {stroke: col, "stroke-width": o.trunks ? 3.4 : 2, "stroke-dasharray": st === "down" ? "6 4" : "", opacity: .88, "data-vmid": o.vmid, "data-idx": o.idx, "data-bridge": s.bridge, "data-port": p.name}, label, () => {
        S.cable = {id: cid, view: "rack", kind: "cable", facts: facts, details: () => portDetails(o.vmid, o.idx, null, Object.assign({label: s.label}, p))};
        applyRackFocus(); showCableInfo(facts, S.cable.details);
        if (S.edit) cableMenu(o, s, p);
      });
      const end = sv("circle", {cx: b.x, cy: b.y, r: S.edit ? 7 : 3.2, fill: col, stroke: "#071018", "stroke-width": 1.2, style: S.edit ? "cursor:grab" : ""}, ends);
      if (S.edit && !s.external) end.addEventListener("pointerdown", ev => startDrag(ev, o, s, p, b, svg));
    }
  }
  rackFinish(svg, W, H);
}
function drawEqSwitch(svg, s, x, y, z, portPos, boxes) {
  const box = {x: x, y: y, w: z.w, h: z.h};
  if (boxes) boxes.push(box);
  const g = sv("g", {class: "swbox" + (s.external ? " external" : ""), "data-bridge": s.bridge}, svg);
  bindChassis(g, {bridge: s.bridge, name: s.label, note: s.note});
  sv("rect", {x, y, width: z.w, height: z.h, rx: 8, fill: "#12263a", stroke: "#3df0ff", "stroke-width": 1.2}, g);
  const t = sv("text", {x: x + 8, y: y + 17, fill: "#e7fbff", "font-size": 11.5, "font-weight": 700}, g);
  clipSvgText(t, s.label + " · " + s.model, z.w - 16);
  s.ports.forEach((p, i) => {
    const r = Math.floor(i / z.per), c = i % z.per, px = x + 8 + c * EQ.PW, py = y + 24 + r * (EQ.PH + 14);
    const o = p.occupant, st = o ? stateOf(o) : null;
    const pg = sv("g", {class: "port", "data-bridge": s.bridge, "data-port": p.name}, g);
    const fill = p.mode === "isl" || p.host ? "#4f6b94" : o ? (st === "up" ? "#c9f0d8" : st === "down" ? "#f9caca" : "#dde2ea") : "#0e1726";
    portShape(pg, p.media, px, py, EQ.PW - 6, EQ.PH - 6, fill, o && o.mismatches && o.mismatches.length ? "#e08a00" : "#6b7d99", o && o.mismatches && o.mismatches.length ? 2.5 : 1);
    const lt = sv("text", {x: px + (EQ.PW - 6) / 2, y: py + EQ.PH + 3, "text-anchor": "middle", fill: "#c9d4e5", "font-size": 8}, pg); lt.textContent = p.name;
    mediaTag(pg, p.media, px + (EQ.PW - 6) / 2, py + EQ.PH + 11);
    if (p.mode === "access" || p.mode === "trunk") { const vt = sv("text", {x: px + (EQ.PW - 6) / 2, y: py + 11, "text-anchor": "middle", fill: o ? "#123" : "#7f93b3", "font-size": 7}, pg); vt.textContent = p.mode === "access" ? p.vlan : "T"; }
    portPos[s.bridge + "/" + p.name] = {x: px + (EQ.PW - 6) / 2, y: py + (EQ.PH - 6) / 2, s, p, box: box};
    pg.addEventListener("mousemove", ev => tipShow(ev, portTip(s, p)));
    pg.addEventListener("mouseleave", tipHide);
    pg.addEventListener("click", () => { if (o) portDetails(o.vmid, o.idx, null, Object.assign({label: s.label}, p)); else panel("<h2>" + esc(s.label) + " " + esc(p.name) + "</h2>" + (p.speed && p.media !== "virtual" ? "<p>Connector: <b>" + esc(p.speed) + "</b></p>" : "") + "<p>Mode: <b>" + esc(p.mode) + "</b> " + esc(p.vlan || "") + (p.cable ? "· cable " + esc(p.cable) : "") + "</p><p>" + esc(p.host || "Free port") + "</p><p><button class=\"ghost\" onclick=\"simFor('" + s.bridge + "','" + esc(p.name) + "')\">Plug in a device here (simulate)</button></p>"); });
  });
}
function drawGuestOrFaceplate(svg, g, x, y, setup, nicPos, boxes) {
  // if (fpOf(g)) return drawFaceplate(svg, g, x, y, nicPos);
  const drawn = fpOf(g) ? drawFaceplate(svg, g, x, y, nicPos) : drawEqGuest(svg, g, x, y, setup, nicPos);
  const box = {x: x, y: y, w: fpOf(g) ? drawn.w : EQ.GW, h: fpOf(g) ? drawn.h : drawn};
  if (boxes) boxes.push(box);
  tagNics(nicPos, g, box);
  return drawn;
}
function drawEqGuest(svg, g, x, y, setup, nicPos) {
  const nics = g.nics.filter(n => setup || n.bridge !== "labjump");
  const h = 24 + nics.length * 17;
  const gg = sv("g", {class: "devbox", "data-vmid": g.vmid}, svg);
  sv("rect", {x, y, width: EQ.GW, height: h, rx: 7, fill: "#101a28", stroke: g.status === "running" ? "#3dffb0" : "#ff5d6c", "stroke-width": 1.6}, gg);
  const t = sv("text", {x: x + 8, y: y + 16, "font-size": 12, "font-weight": 700, fill: "#e7f6ff"}, gg);
  clipSvgText(t, g.name + " (" + g.vmid + ")", EQ.GW - 16);
  bindChassis(gg, {vmid: g.vmid, name: g.name});
  nics.forEach((n, i) => {
    const ny = y + 22 + i * 17, px = x + 6;
    const ng = sv("g", {class: "port", "data-vmid": g.vmid, "data-nic": n.idx}, gg);
    sv("rect", {x: px, y: ny, width: 11, height: 11, rx: 2, fill: n.link_down ? "#f9caca" : "#c9f0d8", stroke: n.mismatches.length ? "#e08a00" : "#6b7d99", "stroke-width": n.mismatches.length ? 2.5 : 1}, ng);
    const lt = sv("text", {x: px + 15, y: ny + 9.5, "font-size": 9.5, fill: "#c5d7e6"}, ng);
    lt.textContent = n.key + " " + n.ifname + " · " + n.bridge + (n.cable ? " · " + n.cable : "");
    nicPos[g.vmid + ":" + n.idx] = {x: px + 5.5, y: ny + 5.5, g, n};
    ng.addEventListener("click", () => portDetails(g.vmid, n.idx));
    ng.addEventListener("mousemove", ev => tipShow(ev, g.name + " " + n.key + " (" + n.ifname + ")\n" + n.bridge + " · " + vlanTxt(n) + "\nMAC " + n.mac + (n.cable ? "\ncable " + n.cable : "") + "\nlink " + (n.link_down ? "DOWN" : "up") + (n.mismatches.length ? "\nmismatch: " + n.mismatches.join(", ") : "")));
    ng.addEventListener("mouseleave", tipHide);
  });
  return h;
}

/* ---- hardware faceplates for the routers / firewalls (Cables tab) ----
   v2: drawn from the model catalog (GET /api/faceplates). Each device's model comes from topology/kit-default.yaml or the
   Catalog tab ($NB_STATE_DIR/topology.yaml); each VM NIC (netN) is mapped to a real port of that model.
   port = label printed under the port, badge = role badge above it, media = connector glyph, conflicts = catalog/cable mismatches. */
let FACEPLATES = {};
const BADGE_COL = {ISP1: "#c2410c", ISP2: "#c2410c", ISP3: "#c2410c", ISP4: "#c2410c", ISP5: "#c2410c", WAN1: "#c2410c", WAN2: "#c2410c",
  SYNC: "#7c3aed", TRUNK: "#1d4ed8", UPLINK: "#0f766e", LAN: "#15803d", OLT: "#a16207", MGMT: "#475569", SETUP: "#64748b", CCTV: "#be185d"};
const FP = {PW: 50, PH: 26, ROWH: 62, HEAD: 30, PAD: 10, EAR: 16};
function fpOf(g) { return g ? FACEPLATES[g.vmid] : null; }
function fpWarn(fp) { return (fp.conflicts || []).filter(c => c.level === "warn" || c.level === "error"); }
function fpSize(g) {
  const fp = fpOf(g), cols = Math.max(...fp.rows.map(r => r.length));
  const title = g.name + " (" + g.vmid + ") · " + fp.model;
  const ears = fp.ears ? FP.EAR * 2 + 8 : 0;
  return {w: Math.max(cols * FP.PW + FP.PAD * 2, 230, Math.ceil(title.length * 7.4) + 28) + ears, h: FP.HEAD + fp.rows.length * FP.ROWH + 6};
}
function fpNic(g, idx) { return g.nics.find(n => n.idx === idx) || null; }
function fpPortState(g, n) {   // same colours as the switch ports
  if (!n) return "#0e1726";                                   // unused / not in the VM
  if (n.link_down) return "#f9caca";
  if (g.status !== "running") return "#dde2ea";
  return "#c9f0d8";
}
function fpTip(g, fp, p) {
  const n = p.nic == null ? null : fpNic(g, p.nic);
  let t = g.name + " (" + g.vmid + ") · " + fp.model + "\nfaceplate port " + p.port + (p.speed ? "\nconnector " + p.speed : "") + (p.poe ? "\nPoE " + p.poe : "") + (p.overridden ? "\n(port edited in the Catalog tab)" : p.corrected ? "\n(catalog corrected from the datasheet)" : "");
  if (!n) return t + "\nunused (no VM NIC mapped)";
  return t + " = " + n.key + " (" + n.ifname + ")" + (p.badge ? "\nrole " + p.badge : "") + "\n" + n.bridge + " · " + vlanTxt(n) + "\nMAC " + n.mac +
    (n.cable ? "\ncable " + n.cable : "") + "\nlink " + (n.link_down ? "DOWN" : g.status !== "running" ? "guest off" : "up") +
    (n.mismatches.length ? "\nmismatch: " + n.mismatches.join(", ") : "");
}
function fpConflictHtml(fp) {
  const c = fp.conflicts || [];
  if (!c.length) return "";
  return "<h3>Catalog checks</h3>" + c.map(x => `<div class="cite"><span class="tag ${x.level === "info" ? "info" : "warn"}">${esc(x.level)}</span> ${esc(x.text)}${x.url ? ` · <a href="${esc(x.url)}" target="_blank" rel="noopener">source</a>` : ""}</div>`).join("");
}
function refHtml(fp) {
  if (!fp || !fp.ref) return "";
  return `<div class="cite">${esc(fp.ref)}${fp.refUrl ? ` · <a href="${esc(fp.refUrl)}" target="_blank" rel="noopener">${esc(fp.refUrl)}</a>` : ""}</div>`;
}
function fpPortPanel(g, fp, p) {
  const n = p.nic == null ? null : fpNic(g, p.nic);
  if (!n) return panel("<h2>" + esc(g.name) + " · " + esc(p.port) + "</h2><p>" + esc(fp.model) + "</p>" + refHtml(fp) + (p.speed ? "<p>Connector: <b>" + esc(p.speed) + "</b>" + (p.poe ? " · PoE " + esc(p.poe) : "") + "</p>" : "") +
    (p.media === "lab" ? "<p>Lab-only VM NIC: it has no port on the real model (shown in the dashed strip).</p>" : "<p>Unused port: no VM NIC is mapped to it.</p>") + fpConflictHtml(fp) +
    `<p><button class="ghost" onclick="catOpenDevice('${g.vmid}')">Change model or ports in the Catalog tab</button></p>`);
  portDetails(g.vmid, n.idx, {port: p.port, model: fp.model, badge: p.badge || "", speed: p.speed || "", note: p.note || "", ref: fp.ref || "", refUrl: fp.refUrl || ""});
}
function drawFaceplate(svg, g, x, y, nicPos) {
  const fp = fpOf(g), z = fpSize(g);
  const gg = sv("g", {class: "faceplate", "data-vmid": g.vmid}, svg);
  if (fp.ears) {   // 1U rackmount: mounting ears with screw holes on both sides
    for (const ex of [x, x + z.w - FP.EAR]) {
      sv("rect", {x: ex, y, width: FP.EAR, height: z.h, rx: 2, fill: "#8d99ab", stroke: "#4b5768", "stroke-width": 1}, gg);
      for (const hy of [y + 12, y + z.h - 12]) sv("circle", {cx: ex + FP.EAR / 2, cy: hy, r: 3, fill: "#2b3442"}, gg);
    }
  }
  sv("rect", {x: x + (fp.ears ? FP.EAR : 0), y, width: z.w - (fp.ears ? FP.EAR * 2 : 0), height: z.h, rx: fp.ears ? 2 : 8, fill: fp.brand, stroke: g.status === "running" ? "#3dffb0" : "#ff5d6c", "stroke-width": 2.2}, gg);
  const t = sv("text", {x: x + 9 + (fp.ears ? FP.EAR : 0), y: y + 18, fill: "#fff", "font-size": 12, "font-weight": 700}, gg);
  clipSvgText(t, g.name + " (" + g.vmid + ") · " + fp.model, z.w - (fp.ears ? FP.EAR * 2 : 0) - 28);
  bindChassis(gg, {vmid: g.vmid, name: g.name});
  const fw = fpWarn(fp);
  if (fw.length || (fp.conflicts || []).length) {   // catalog / cable check marker (orange = warning, blue = info only)
    const mx = x + z.w - (fp.ears ? FP.EAR : 0) - 16, mg = sv("g", {class: "fpwarn"}, gg);
    sv("circle", {cx: mx, cy: y + 14, r: 8, fill: fw.length ? "#e08a00" : "#3b82f6"}, mg);
    const mt = sv("text", {x: mx, y: y + 18, "text-anchor": "middle", fill: "#fff", "font-size": 11, "font-weight": 800}, mg); mt.textContent = fw.length ? "!" : "i";
    mg.style.cursor = "pointer";
    mg.addEventListener("mousemove", ev => tipShow(ev, (fp.conflicts || []).map(c => c.level + ": " + c.text).join("\n")));
    mg.addEventListener("mouseleave", tipHide);
    mg.addEventListener("click", () => panel("<h2>" + esc(g.name) + " · " + esc(fp.model) + "</h2>" + refHtml(fp) + fpConflictHtml(fp) + `<p><button class="ghost" onclick="catOpenDevice('${g.vmid}')">Open in the Catalog tab</button></p>`));
  }
  fp.rows.forEach((row, ri) => {
    const rowW = row.length * FP.PW, x0 = x + (z.w - rowW) / 2;
    if (row.every(p => p.media === "lab")) {
      sv("rect", {x: x0 - 2, y: y + FP.HEAD + ri * FP.ROWH + 1, width: rowW + 4, height: FP.ROWH - 4, rx: 5, fill: "none", stroke: "#cbd5e1", "stroke-width": 1, "stroke-dasharray": "4 3"}, gg);
      
    }
    row.forEach((p, ci) => {
      const px = x0 + ci * FP.PW + 5, py = y + FP.HEAD + ri * FP.ROWH + 18;
      const n = p.nic == null ? null : fpNic(g, p.nic);
      const pg = sv("g", {class: "port fpport", "data-vmid": g.vmid, "data-fp": p.port, "data-nic": n ? n.idx : ""}, gg);
      pg.style.cursor = "pointer";
      if (p.badge) {
        const bw = Math.max(22, p.badge.length * 5.6 + 6), bx = px + (FP.PW - 10 - bw) / 2;
        sv("rect", {x: bx, y: py - 15, width: bw, height: 12, rx: 3, fill: BADGE_COL[p.badge] || "#475569"}, pg);
        const bt = sv("text", {x: bx + bw / 2, y: py - 6, "text-anchor": "middle", fill: "#fff", "font-size": 7.5, "font-weight": 700}, pg); bt.textContent = p.badge;
      }
      const fill = fpPortState(g, n), stroke = n && n.mismatches.length ? "#e08a00" : "#8fa1bd";
      portShape(pg, p.media, px, py, FP.PW - 10, FP.PH - 6, fill, stroke, n && n.mismatches.length ? 2.5 : 1.2, fp.brand);
      if (n && n.trunks) { const vt = sv("text", {x: px + (FP.PW - 10) / 2, y: py + 15, "text-anchor": "middle", fill: "#123", "font-size": 7.5, "font-weight": 700}, pg); vt.textContent = "T"; }
      const lt = sv("text", {x: px + (FP.PW - 10) / 2, y: py + FP.PH + 5, "text-anchor": "middle", fill: "#e3e9f3", "font-size": 8}, pg); lt.textContent = p.port;
      if (n) {
        const nt = sv("text", {x: px + (FP.PW - 10) / 2, y: py + FP.PH + 15, "text-anchor": "middle", fill: "#aebbd0", "font-size": 7.5}, pg); nt.textContent = n.key;
        mediaTag(pg, p.media, px + (FP.PW - 10) / 2, py + FP.PH + 24);
        nicPos[g.vmid + ":" + n.idx] = {x: px + (FP.PW - 10) / 2, y: py + (FP.PH - 6) / 2, g, n};
      }
      pg.addEventListener("mousemove", ev => tipShow(ev, fpTip(g, fp, p)));
      pg.addEventListener("mouseleave", tipHide);
      pg.addEventListener("click", () => fpPortPanel(g, fp, p));
    });
  });
  return z;
}
/* connector glyphs: RJ45 = square with clip notch; 1G SFP = cage with light outline and a latch line;
   10G SFP+ = cage with a thick gold outline and a gold band; combo = RJ45 with a small SFP cage beside it;
   PON = cage with a violet outline (EPON optical) */
const MEDIA_TAG = {"sfp": "SFP", "sfp+": "SFP+", "sfp28": "SFP28", "qsfp": "QSFP", "combo": "combo", "pon": "PON", "fiber": "fiber"};
const MEDIA_COL = {"sfp": "#dbe7f5", "sfp+": "#f5b82e", "sfp28": "#ef6c3a", "qsfp": "#e2487e", "combo": "#7fd1c8", "pon": "#b48cf0", "fiber": "#9bd36b"};
function portShape(pg, media, x, y, w, h, fill, stroke, sw, bg) {
  if (media === "sfp" || media === "sfp+" || media === "pon" || media === "sfp28" || media === "qsfp" || media === "fiber") {
    const plus = media !== "sfp" && media !== "pon" && media !== "fiber";
    sv("rect", {x: x - 1, y, width: w + 2, height: h, rx: 1.5, fill, stroke: MEDIA_COL[media], "stroke-width": plus ? 2.6 : 1.6}, pg);
    if (plus) sv("rect", {x: x + 1, y: y + h - 5, width: w - 2, height: 3.5, fill: MEDIA_COL[media], opacity: .9}, pg);
    if (media === "qsfp") sv("line", {x1: x + w / 2, y1: y + 6, x2: x + w / 2, y2: y + h - 6, stroke: MEDIA_COL.qsfp, "stroke-width": 1.2}, pg);
    sv("line", {x1: x + 3, y1: y + 4, x2: x + w - 3, y2: y + 4, stroke: media === "pon" ? "#b48cf0" : "#8fa1bd", "stroke-width": 1.2}, pg);
    if (sw && sw > 1.5) sv("rect", {x: x - 1, y, width: w + 2, height: h, rx: 1.5, fill: "none", stroke, "stroke-width": sw}, pg);
  } else if (media === "combo") {
    sv("rect", {x, y, width: w * .58, height: h, rx: 2, fill, stroke: MEDIA_COL.combo, "stroke-width": 1.6}, pg);
    sv("rect", {x: x + (w * .58) / 2 - 4, y, width: 8, height: 3.5, fill: bg || "#26364d"}, pg);
    sv("rect", {x: x + w * .62, y: y + 2, width: w * .38, height: h - 4, rx: 1, fill, stroke: MEDIA_COL.combo, "stroke-width": 1.4}, pg);
  } else if (media === "lab") {
    sv("rect", {x, y, width: w, height: h, rx: 2, fill, stroke: "#cbd5e1", "stroke-width": 1.4, "stroke-dasharray": "3 2"}, pg);
  } else {
    sv("rect", {x, y, width: w, height: h, rx: 2, fill, stroke, "stroke-width": sw || 1}, pg);
    sv("rect", {x: x + w / 2 - 5, y, width: 10, height: 4, fill: bg || "#26364d"}, pg);
  }
}
function mediaTag(pg, media, cx, y) {
  const t = MEDIA_TAG[media]; if (!t) return;
  const el = sv("text", {x: cx, y, "text-anchor": "middle", fill: MEDIA_COL[media], "font-size": 6.5, "font-weight": 700}, pg); el.textContent = t;
}
function portTip(s, p) {
  const o = p.occupant;
  let t = `${s.label} ${p.name} (${s.bridge})` + (p.speed && p.media !== "virtual" ? "\nconnector " + p.speed : "") + `\nmode ${p.mode}${p.vlan ? " " + p.vlan : ""}${p.cable ? "\ncable " + p.cable : ""}${p.host ? "\n" + p.host : ""}`;
  if (o) t += `\n-> ${o.name} ${o.key} (${o.ifname})\n${o.trunks ? "trunk " + o.trunks : o.tag ? "VLAN " + o.tag : "untagged"} · link ${o.link_down ? "DOWN" : "up"}`;
  else if (!p.host && p.mode !== "isl") t += "\nfree";
  return t;
}
function tipShow(ev, text) { const t = $("#tip"); t.textContent = text; t.classList.remove("hidden"); t.style.left = Math.min(ev.clientX + 14, innerWidth - 330) + "px"; t.style.top = (ev.clientY + 14) + "px"; }
function tipHide() { $("#tip").classList.add("hidden"); }
function svgPoint(svg, ev) { const pt = svg.createSVGPoint(); pt.x = ev.clientX; pt.y = ev.clientY; return pt.matrixTransform(svg.getScreenCTM().inverse()); }
function startDrag(ev, o, s, p, b, svg) {
  ev.preventDefault(); tipHide();
  const ln = sv("line", {x1: b.x, y1: b.y, x2: b.x, y2: b.y, stroke: "#2f6fe0", "stroke-width": 3, "stroke-dasharray": "4 3"}, svg);
  let over = null;
  const move = e => { const q = svgPoint(svg, e); ln.setAttribute("x2", q.x); ln.setAttribute("y2", q.y);
    const el = document.elementFromPoint(e.clientX, e.clientY); const pg = el && el.closest && el.closest("g.port[data-bridge]");
    $$("g.drop").forEach(x => x.classList.remove("drop")); over = pg; if (pg) pg.classList.add("drop"); };
  const up = async () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); ln.remove(); $$("g.drop").forEach(x => x.classList.remove("drop"));
    if (!over) return; const nb = over.dataset.bridge, np = over.dataset.port; if (nb === s.bridge && np === p.name) return;
    const target = S.rack.switches.find(x => x.bridge === nb).ports.find(x => x.name === np);
    if (target.occupant) return toast(nb + " " + np + " is in use by " + target.occupant.name);
    preview({vmid: o.vmid, idx: o.idx, action: "move", bridge: nb, port: np}, target); };
  window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
}
function cableMenu(o, s, p) {
  panel(`<h2>Cable: ${esc(o.name)} ${esc(o.key)}</h2><p>${esc(s.label)} ${esc(p.name)} · ${o.trunks ? "trunk " + esc(o.trunks) : o.tag ? "VLAN " + o.tag : "untagged"} · ${o.link_down ? "<b>unplugged</b>" : "plugged"}</p>
    <p>${o.link_down ? `<button onclick='preview(${JSON.stringify({vmid: o.vmid, idx: o.idx, action: "plug"})})'>Plug in (link_down=0)</button>` : `<button class="danger" onclick='preview(${JSON.stringify({vmid: o.vmid, idx: o.idx, action: "unplug"})})'>Unplug (link_down=1)</button>`}
    <button class="ghost" onclick="portDetails(${o.vmid},${o.idx})">Port details</button></p><p class="cite">To move it, drag the round end at the switch to another port.</p>`);
}
async function preview(req, target) {
  try {
    if (target && target.mode === "free") { const t = prompt("Port " + target.name + " is unconfigured. VLAN tag for this cable (blank = keep the current tag):", ""); if (t) req.tag = parseInt(t, 10); }
    const pv = await api("cable/preview", req);
    panel(`<h2>Confirm change</h2><div class="verdict chg">${esc(pv.guest)} ${esc(pv.key)}: ${esc(pv.action)}${pv.port ? " to port " + esc(pv.port) : ""}</div>
      <h3>Exactly what changes</h3><pre>${esc(pv.command)}</pre><div class="cite">Same as: ${esc(pv.api)}</div>
      <table><tr><th>before</th><td><code>${esc(pv.old)}</code></td></tr><tr><th>after</th><td><code>${esc(pv.new)}</code></td></tr></table>
      <h3>Network effect</h3><div class="why">${esc(pv.effect)}</div>${pv.warnings.map(w => `<div class="verdict chg">${esc(w)}</div>`).join("")}
      <h3>Undo</h3><pre>${esc(pv.undo_command)}</pre><p class="cite">Logged to /var/log/netbuilder-actions.log. You can undo it from the Log tab.</p>
      <p><button id="doApply">Apply</button> <button class="ghost" onclick="document.getElementById('panel').classList.add('hidden')">Cancel</button></p>`);
    $("#doApply").onclick = async () => { try { const r = await api("cable/apply", Object.assign({}, req, {token: pv.token})); $("#panel").classList.add("hidden"); toast("Applied: " + r.command, 5000); S.inv = null; await loadRack(); } catch (e) { toast(e.message, 6000); } };
  } catch (e) { toast(e.message, 6000); }
}
window.preview = preview;

/* ---------------- log ---------------- */
async function loadLog() {
  const a = await api("actions");
  let h = '<h2>Action log</h2><p class="muted">Every cable edit, newest first (/var/log/netbuilder-actions.log). Undo restores the previous NIC string, only if nothing changed it since.</p><div class="card" style="overflow:auto"><table><tr><th>Time</th><th>Action</th><th>Guest</th><th>Command</th><th></th></tr>';
  for (const e of a) h += `<tr><td>${esc(e.time)}<div class="cite">${esc(e.mode)}</div></td><td>${esc(e.action)}${e.undoes ? " " + esc(e.undoes) : ""}</td><td>${esc(e.guest)} ${esc(e.key)}</td><td><code>${esc(e.command)}</code><div class="cite">${esc(e.effect)}</div></td>
    <td>${e.action !== "undo" ? `<button class="small ghost" onclick="undo('${e.id}')">Undo</button>` : ""}</td></tr>`;
  $("#tab-log").innerHTML = h + (a.length ? "" : '<tr><td colspan="5" class="muted">No changes yet.</td></tr>') + "</table></div>";
}
window.undo = async id => { if (!confirm("Undo " + id + "?")) return; try { const u = await api("cable/undo/" + id, {}); toast("Undone: " + u.command, 5000); loadLog(); } catch (e) { toast(e.message, 6000); } };

/* ---------------- free switch ports (planner + plug-in) ---------------- */
function freePortOptions(ports, prefer) {
  const free = (ports || []).filter(p => !p.used);
  if (!free.length) return {html: '<option value="" disabled selected>No available ports</option>', count: 0};
  const pick = free.some(p => p.name === prefer) ? prefer : free[0].name;
  const html = free.map(p => '<option value="' + esc(p.name) + '"' + (p.name === pick ? " selected" : "") + ">" + esc(p.name) + " · " + esc(p.mode) + (p.vlan ? " " + esc(p.vlan) : "") + "</option>").join("");
  return {html: html, count: free.length};
}
function paintFreePorts(selectId, badgeId, buttonId, ports, prefer) {
  const r = freePortOptions(ports, prefer);
  const sel = $(selectId);
  if (sel) sel.innerHTML = r.html;
  const badge = $(badgeId);
  if (badge) badge.textContent = r.count + " free";
  const btn = $(buttonId);
  if (btn) btn.disabled = r.count === 0;
  return r;
}

/* ---------------- port planner ---------------- */
async function loadPlan() {
  if (!S.inv) S.inv = await api("inventory");
  const meta = S.simMeta || (S.simMeta = await api("sim/meta"));
  const el = $("#tab-plan");
  const pre = S.planPreset || {vmid: 9041, idx: 2};
  const opts = S.inv.guests.map(g => `<option value="${g.vmid}" ${g.vmid === pre.vmid ? "selected" : ""}>${g.vmid} ${esc(g.name)}</option>`).join("");
  const swOpts = meta.switches.filter(s => s.bridge !== "labinet").map(s => `<option value="${s.bridge}" ${s.bridge === "labswa" ? "selected" : ""}>${esc(s.label)}</option>`).join("");
  el.innerHTML = `<h2>Port planner</h2><p class="muted">Pick a free switch port and the addressing you want. Occupied ports stay out of the list. The app applies nothing: it checks feasibility against the IP plan, the L2 path (bridges, trunks, lagg, ISL, bond0) and the firewall/NAT path, then writes the ordered steps with the exact method per device.</p>
  <div class="card"><div class="form">
    <label>Switch<select id="pSw">${swOpts}</select></label><label>Available port <span id="pFree" class="tag info"></span><select id="pPort"></select></label>
    <label>Guest<select id="pG">${opts}</select></label><label>Guest NIC<select id="pN"></select></label>
    <label>VLAN<input id="pV" value="70" inputmode="numeric"></label><label>IP / prefix<input id="pI" value="10.70.0.1/24"></label>
    <label>Gateway (blank = this port is the gateway)<input id="pGw" value=""></label><label>DNS<input id="pD" value=""></label>
    <label>MTU<input id="pM" value="1500" inputmode="numeric"></label><label>Description<input id="pDesc" value="GUESTWIFI"></label>
    <label><span><input type="checkbox" id="pDh" checked> DHCP server</span><input id="pDs" value="10.70.0.100" placeholder="start"></label>
    <label>DHCP end<input id="pDe" value="10.70.0.200"></label><label>Lease (s)<input id="pDl" value="3600"></label>
    <label><button id="pGo">Make the plan</button></label></div>
    <p class="cite">Examples: <a href="#" data-ex="ok">new VLAN 70 on pfSense home</a> · <a href="#" data-ex="ov">overlapping subnet</a> · <a href="#" data-ex="tr">VLAN missing on a trunk</a></p></div><div id="pOut"></div>`;
  const fillN = () => { const g = S.inv.guests.find(x => x.vmid == $("#pG").value); $("#pN").innerHTML = g.nics.map(n => `<option value="${n.idx}" ${n.idx === pre.idx ? "selected" : ""}>${n.key} ${esc((n.planned || {}).ifname || "")} · ${esc(n.live.bridge)} ${esc(vlanTxt(n.live))}</option>`).join(""); };
  const fillPlanPorts = () => { const s = meta.switches.find(x => x.bridge === $("#pSw").value); paintFreePorts("#pPort", "#pFree", "#pGo", s ? s.ports : [], ""); };
  $("#pG").onchange = fillN; fillN();
  $("#pSw").onchange = fillPlanPorts; fillPlanPorts();
  const EX = {ok: [9041, 2, 70, "10.70.0.1/24", "", "GUESTWIFI", true], ov: [9041, 2, 70, "10.60.0.1/24", "", "BADNET", false], tr: [9638, 0, 21, "10.21.0.5/29", "10.21.0.1", "KUMA-ON-TRMT", false]};
  $$("[data-ex]").forEach(a => a.onclick = e => { e.preventDefault(); const x = EX[a.dataset.ex]; $("#pG").value = x[0]; pre.idx = x[1]; fillN(); $("#pV").value = x[2]; $("#pI").value = x[3]; $("#pGw").value = x[4]; $("#pDesc").value = x[5]; $("#pDh").checked = x[6]; $("#pGo").click(); });
  $("#pGo").onclick = async () => {
    if ($("#pGo").disabled || !$("#pPort").value) return;
    const req = {vmid: +$("#pG").value, idx: +$("#pN").value, vlan: $("#pV").value, ip: $("#pI").value, gateway: $("#pGw").value, dns: $("#pD").value, mtu: +$("#pM").value || 1500, description: $("#pDesc").value,
      dhcp: {enable: $("#pDh").checked, start: $("#pDs").value, end: $("#pDe").value, lease: +$("#pDl").value || 3600}};
    try { const p = await api("plan", req); S.lastPlan = p; $("#pOut").innerHTML = renderPlan(p); const b = $("#pSave"); if (b) b.onclick = async () => { const r = await api("plan/save", p); toast("Saved " + r.saved, 6000); }; }
    catch (e) { $("#pOut").innerHTML = '<div class="verdict bad">' + esc(e.message) + "</div>"; }
  };
  S.planPreset = null;
}
function sevTag(s) { return `<span class="tag ${s === "blocker" ? "bad" : s === "change" ? "warn" : s === "warn" ? "warn" : "info"}">${s}</span>`; }
function renderPlan(p) {
  const f = p.feasibility, cls = !f.ok ? "bad" : f.issues.some(i => i.severity === "change") ? "chg" : "ok";
  let h = `<div class="verdict ${cls}">${esc(f.verdict)}</div><div class="cols"><div class="card"><h3>Feasibility checks</h3>`;
  if (!f.issues.length) h += '<p class="muted">No problems found.</p>';
  for (const i of f.issues) h += `<div style="margin:6px 0">${sevTag(i.severity)} <b>${esc(i.msg)}</b>${i.why ? `<div class="why">${esc(i.why)}</div>` : ""}</div>`;
  h += `</div><div class="card"><h3>Path traced</h3>${p.path.map(x => `<div class="cite">• ${esc(x)}</div>`).join("")}</div></div><h3>Ordered steps</h3>`;
  p.steps.forEach((s, i) => { h += `<div class="step"><span class="n">${i + 1}</span><b>${esc(s.title)}</b> <span class="tag">${esc(s.device)}</span> <span class="tag info">${esc(s.method)}</span>
    ${s.apply && s.apply.length ? `<pre>${esc(s.apply.join("\n"))}</pre>` : ""}${s.gui ? `<div><b>GUI:</b> ${esc(s.gui)}</div>` : ""}<div class="why"><b>Why:</b> ${esc(s.why)}</div></div>`; });
  h += `<div class="cols"><div class="card"><h3>Verify</h3><pre>${esc(p.verify.join("\n"))}</pre></div><div class="card"><h3>Rollback</h3><pre>${esc(p.rollback.join("\n"))}</pre></div></div>
    <p><button id="pSave">Save as scenario YAML</button> <span class="cite">Saved plans appear in the Scenarios tab, ready for the part-2 runner. Nothing is applied.</span></p>`;
  return h;
}

/* ---------------- plug-in simulator ---------------- */
window.simFor = (br, port) => { $("#panel").classList.add("hidden"); S.simPreset = {br, port}; showTab("sim"); };
async function loadSim() {
  const el = $("#tab-sim");
  const meta = S.simMeta || (S.simMeta = await api("sim/meta"));
  const pre = S.simPreset || {br: "lablan", port: "P3"};
  el.innerHTML = `<h2>Plug in a device</h2><p class="muted">Pick a free switch port and a device type. Ports that already have a cable or a guest are hidden. Read-only analysis over the same topology and firewall model as the planner: what it gets, what it can reach (rule by rule), who can reach it, risks, and what-if variants with the steps to do them properly.</p>
    <div class="card"><div class="form"><label>Switch<select id="sB">${meta.switches.filter(s => s.bridge !== "labinet").map(s => `<option value="${s.bridge}" ${s.bridge === pre.br ? "selected" : ""}>${esc(s.label)} · ${esc(s.model)}</option>`).join("")}</select></label>
    <label>Port <span id="sFree" class="tag info"></span><select id="sP"></select></label><label>Device<select id="sD">${meta.device_types.map(d => `<option value="${d.id}">${esc(d.label)}</option>`).join("")}</select></label>
    <label>What-if<select id="sW"><option value="">none</option><option value="vlan">move to access VLAN…</option><option value="trunk">make it a trunk with VLAN…</option></select></label>
    <label>What-if VLAN<input id="sWv" placeholder="e.g. 45" inputmode="numeric"></label><label><button id="sGo">Analyse</button></label></div>
    <p class="cite">Examples (free ports only): <a href="#" data-sx="lablan,P3,pc,,">PC on a lab LAN port</a> · <a href="#" data-sx="labswb,P6,pc,,">PC on a free SW-B port</a> · <a href="#" data-sx="labsvc,v9,server,,">server on a free SERVICES port</a> · <a href="#" data-sx="labswa,P6,pc,,">PC on a free SW-A port</a> · <a href="#" data-sx="labhome,P4,phone,vlan,45">guest phone, what-if VLAN 45</a></p></div><div id="sOut"></div>`;
  const fillP = () => { const s = meta.switches.find(x => x.bridge === $("#sB").value); paintFreePorts("#sP", "#sFree", "#sGo", s ? s.ports : [], pre.port); };
  $("#sB").onchange = fillP; fillP();
  $$("[data-sx]").forEach(a => a.onclick = e => { e.preventDefault(); const x = a.dataset.sx.split(","); $("#sB").value = x[0]; pre.port = x[1]; fillP(); $("#sD").value = x[2]; $("#sW").value = x[3]; $("#sWv").value = x[4]; $("#sGo").click(); });
  $("#sGo").onclick = async () => {
    if ($("#sGo").disabled || !$("#sP").value) return;
    const req = {bridge: $("#sB").value, port: $("#sP").value, device: $("#sD").value};
    if ($("#sW").value && $("#sWv").value) req.whatif = {kind: $("#sW").value, vlan: +$("#sWv").value};
    try { $("#sOut").innerHTML = renderSim(await api("sim", req)); } catch (e) { $("#sOut").innerHTML = '<div class="verdict bad">' + esc(e.message) + "</div>"; }
  };
  S.simPreset = null;
  if (pre) $("#sGo").click();
}
function renderSim(a) {
  const m = a.main, g = m.gets || {};
  let h = `<div class="cols"><div class="card"><h3>What it gets</h3><table>
    <tr><th>Port</th><td>${esc(a.port.switch)} ${esc(a.port.port)} (${esc(a.port.bridge)}) · ${esc(a.port.mode)}${a.port.cable ? " · " + esc(a.port.cable) : ""}</td></tr>
    <tr><th>VLAN</th><td>${m.vlan != null ? "<b>" + m.vlan + "</b> " + esc(m.zone || "") : esc(m.zone || "none")}</td></tr>
    <tr><th>Address</th><td>${esc(g.summary || "")}<br>${g.ip ? "IP " + esc(g.ip) : ""}${g.subnet ? " · subnet " + esc(g.subnet) : ""}</td></tr>
    <tr><th>Gateway / DNS</th><td>${esc(g.gateway || "-")} / ${esc(g.dns || "-")}</td></tr>
    <tr><th>802.1X / port security</th><td>${esc(g.auth || "none in the lab")}</td></tr>
    <tr><th>Internet egress</th><td>${m.egress ? esc(m.egress.gateway) + "<div class='cite'>" + esc(m.egress.nat) + "</div>" : "<span class='res-b'>no internet</span>"}</td></tr>
    <tr><th>Limits</th><td>${(m.limits || []).map(x => "<div class='cite'>• " + esc(x) + "</div>").join("")}</td></tr></table>`;
  if (a.trunk.length) h += `<h3>Trunk: VLANs on this port</h3>${a.trunk.map(t => `<span class="tag ${a.device.tags ? "warn" : ""}">${t.vlan} ${esc(t.zone)}</span>`).join("")}<div class="cite">${a.device.tags ? "This device can tag and read every VLAN listed." : "An untagged device ignores the tagged VLANs."}</div>`;
  h += `</div><div class="card"><h3>Risks and notes</h3>${a.risks.length ? a.risks.map(r => `<div style="margin:6px 0"><span class="tag ${r.level === "high" ? "bad" : r.level === "warn" ? "warn" : "info"}">${r.level}</span> <b>${esc(r.text)}</b><div class="why">${esc(r.why)}</div></div>`).join("") : '<p class="muted">None.</p>'}</div></div>`;
  if (m.outbound && m.outbound.length) {
    h += '<h3>Access matrix</h3><div class="cols"><div class="card" style="overflow:auto"><b>It can reach (outbound)</b><table><tr><th>Target</th><th>Result</th><th>Rule path (first match)</th></tr>';
    for (const r of m.outbound) h += `<tr><td>${esc(r.target)}</td><td class="${r.result === "reachable" ? "res-r" : "res-b"}">${r.result === "reachable" ? "reachable" : "blocked"}${r.ports.length ? "<div class='cite'>" + esc(r.ports.join(", ")) + "</div>" : ""}</td><td class="cite">${esc(r.rule || "")}</td></tr>`;
    h += '</table></div><div class="card" style="overflow:auto"><b>Who can reach it (inbound)</b><table><tr><th>Source</th><th>Result</th><th>Rule path</th></tr>';
    for (const r of m.inbound) h += `<tr><td>${esc(r.source)}</td><td class="${r.result === "reaches me" ? "res-r" : "res-b"}">${esc(r.result)}${r.ports.length ? "<div class='cite'>" + esc(r.ports.join(", ")) + "</div>" : ""}</td><td class="cite">${esc(r.rule || "")}</td></tr>`;
    h += '</table><p class="cite">No port forwards exist in the kit, so nothing on the internet can start a connection in. Replies to outbound traffic are always allowed (stateful).</p></div></div>';
  }
  if (a.whatif) {
    const w = a.whatif;
    h += `<h3>What-if: ${esc(w.label || "")}</h3>`;
    if (w.error) h += `<div class="verdict bad">${esc(w.error)}</div>`;
    else {
      h += `<div class="card"><p>After: <b>${esc(w.after.zone || "no network")}</b> · ${esc((w.after.gets || {}).summary || "")}</p><table><tr><th>Direction</th><th>Item</th><th>Before</th><th>After</th></tr>
        ${w.diff.map(d => `<tr><td>${d.direction}</td><td>${esc(d.item)}</td><td>${esc(d.before)}</td><td class="${/reach/.test(d.after) ? "res-r" : "res-b"}">${esc(d.after)}</td></tr>`).join("") || '<tr><td colspan="4" class="muted">No access change.</td></tr>'}</table></div>`;
      w.steps.forEach((s, i) => h += `<div class="step"><span class="n">${i + 1}</span><b>${esc(s.title)}</b> <span class="tag info">${esc(s.method)}</span><pre>${esc((s.apply || []).join("\n"))}</pre><div class="why"><b>Why:</b> ${esc(s.why)}</div></div>`);
    }
  }
  return h;
}

/* ---------------- QoS ---------------- */
async function loadQos() {
  const q = await api("qos"), el = $("#tab-qos");
  let h = `<h2>QoS</h2><p class="muted">Read-only: what the kit configures today, rules that flag problems, the bufferbloat grade, and ready-made plans. Goal: an A+ bufferbloat grade with LibreQoS (shaping) and LibreNMS (monitoring). Nothing is applied in part 1.</p>
  <div class="cols"><div class="card" style="overflow:auto"><h3>Current QoS state (from the kit)</h3><table><tr><th>Device</th><th>Item</th><th>Exists</th><th>Detail</th></tr>
  ${q.state.map(r => `<tr><td>${esc(r.device)}</td><td>${esc(r.item)}<div class="cite">${esc(r.source)}</div></td><td>${r.exists ? '<span class="tag ok">yes</span>' : '<span class="tag bad">no</span>'}</td><td class="cite">${esc(r.detail)}</td></tr>`).join("")}</table></div>
  <div class="card"><h3>Optimizer hints</h3>${q.hints.map(x => `<div style="margin:7px 0"><span class="tag ${x.level === "high" ? "bad" : x.level === "warn" ? "warn" : "info"}">${x.level}</span> <b>${esc(x.text)}</b><div class="why">${esc(x.why)}</div></div>`).join("")}</div></div>
  <div class="cols"><div class="card"><h3>Bufferbloat grade</h3><p class="cite">${esc(q.grade_note)}</p><table><tr><th>Grade</th><th>Added latency under load</th></tr>
  ${q.grades.map(g => `<tr><td><b>${g.grade}</b></td><td>${g.below_ms ? "< " + g.below_ms + " ms" : "400 ms or more"}</td></tr>`).join("")}</table>
  <p>Calculator: added latency <input id="gMs" value="12" style="width:80px" inputmode="decimal"> ms → <span id="gOut" class="big">?</span></p>
  <p>Lab test (iperf3 load + ping, lab-pc → lab-isp5):</p><pre>${esc(q.runner)}</pre><p class="cite">Needs ISP_SHAPE=1 and iperf3 in both CTs. Then repeat with the real line from a home PC on waveform.com/tools/bufferbloat.</p></div>
  <div class="card"><h3>Plans (scenario YAMLs)</h3>${q.scenarios.map(s => `<div class="step scen" onclick="openScen('${esc(s.id)}')"><b>${esc(s.title)}</b><div class="cite">${esc((s.summary || "").slice(0, 200))}</div></div>`).join("")}</div></div>`;
  el.innerHTML = h;
  const calc = async () => { const r = await api("qos/grade", {added_ms: parseFloat($("#gMs").value)}); $("#gOut").textContent = r.grade; };
  $("#gMs").oninput = calc; calc();
}

/* ---------------- scenarios ---------------- */
async function loadScen() {
  const list = S.scen = await api("scenarios");
  let h = '<h2>Scenarios</h2><p class="muted">Read-only in part 1. Each scenario lists its steps with plan, why, apply, verify and rollback. The runner comes in part 2.</p><div class="grid">';
  for (const s of list) h += `<div class="card scen" onclick="openScen('${esc(s.id)}')"><b>${esc(s.title || s.id)}</b> <span class="tag">${esc(s._origin)}</span><div class="cite">${esc((s.summary || s.briefer || "").slice(0, 180))}</div><div class="cite">${(s.steps || []).length} steps · ${esc(s._file || "")}</div></div>`;
  $("#tab-scen").innerHTML = h + "</div>";
}
window.openScen = async id => {
  const list = S.scen || (S.scen = await api("scenarios"));
  const s = list.find(x => x.id === id); if (!s) return;
  const L = v => Array.isArray(v) ? v : (v ? [v] : []);
  let h = `<h2>${esc(s.title)}</h2><div class="cite">${esc(s._file)} · ${esc(s.status || s.kind || "")}</div>${s.summary ? `<p><b>${esc(s.summary)}</b></p>` : ""}<h3>Briefer</h3><div class="why" style="white-space:pre-line">${esc(s.briefer || "")}</div>`;
  if (s.requirements) h += `<h3>Needs</h3>${L(s.requirements).map(x => "<div class='cite'>• " + esc(x) + "</div>").join("")}`;
  (s.steps || []).forEach((st, i) => {
    const ap = st.apply || {};
    h += `<div class="step"><span class="n">${i + 1}</span><b>${esc(st.title)}</b> ${st.device ? `<span class="tag">${esc(st.device)}</span>` : ""}${ap.method ? `<span class="tag info">${esc(ap.method)}</span>` : ""}
      ${st.plan && st.plan !== st.title ? `<div>${esc(st.plan)}</div>` : ""}<div class="why"><b>Why:</b> ${esc(st.why || "")}</div>${L(ap.commands).length ? `<pre>${esc(L(ap.commands).join("\n"))}</pre>` : ""}${ap.gui ? `<div><b>GUI:</b> ${esc(ap.gui)}</div>` : ""}
      ${L(st.verify).length ? `<div class="cite"><b>Verify:</b> ${L(st.verify).map(esc).join(" · ")}</div>` : ""}${L(st.rollback).length ? `<div class="cite"><b>Rollback:</b> ${L(st.rollback).map(esc).join(" · ")}</div>` : ""}</div>`;
  });
  if (L(s.verify).length) h += `<h3>Verify</h3><pre>${esc(L(s.verify).join("\n"))}</pre>`;
  if (L(s.rollback).length) h += `<h3>Rollback</h3><pre>${esc(L(s.rollback).join("\n"))}</pre>`;
  panel(h);
};

/* ---------------- boot ---------------- */
(async () => {
  try { const s = await (await fetch("/api/session", {credentials: "same-origin"})).json(); if (!s.csrf) { location.href = "/login"; return; } S.csrf = s.csrf; S.user = s.user; } catch (e) { location.href = "/login"; return; }
  try { S.meta = await api("meta"); const b = $("#modeBadge"); b.textContent = S.meta.mode === "mock" ? "MOCK DATA" : "LIVE · Proxmox"; if (S.meta.mode !== "mock") b.classList.add("live");
    if (!S.meta.edit_allowed) { $("#editMode").disabled = true; $(".edit").title = "edits disabled (NB_ALLOW_EDIT=0)"; } } catch (e) { toast(e.message); }
  window.addEventListener("hashchange", () => { const h = location.hash.slice(1); const cur = ($("#tabs button.on") || {}).dataset; if (h && (!cur || cur.tab !== h) && $("#tab-" + h)) showTab(h); });
  const t = (location.hash || "#dash").slice(1).split("?")[0];
  if (!REDUCE) { document.body.classList.add("booting"); setTimeout(() => document.body.classList.remove("booting"), 1300); }
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape" || e.target && (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA" || e.target.tagName === "SELECT")) return;
    if (S.cable || ($("#cableInfo") && !$("#cableInfo").classList.contains("hidden"))) { clearCableFocus(); return; }
    if (S.linkFilter) { S.linkFilter = ""; paintLegend(); if (S.cy) S.cy.elements().removeClass("dim hot lit preview"); return; }
    $("#panel").classList.add("hidden");
  });
  (function rackNav() {
    const wrap = $("#rackWrap"); if (!wrap) return;
    wrap.addEventListener("wheel", ev => {
      if (!$("#tab-rack").classList.contains("on") || !S.rack) return;
      ev.preventDefault();
      const nz = Math.max(0.15, Math.min(2.4, S.zoom * (ev.deltaY < 0 ? 1.08 : 0.92)));
      const rect = wrap.getBoundingClientRect();
      const ox = wrap.scrollLeft + (ev.clientX - rect.left), oy = wrap.scrollTop + (ev.clientY - rect.top);
      const scale = nz / (S.zoom || 1);
      S.zoom = nz; applyRackZoom();
      wrap.scrollLeft = ox * scale - (ev.clientX - rect.left);
      wrap.scrollTop = oy * scale - (ev.clientY - rect.top);
    }, {passive: false});
    let pan = null;
    wrap.addEventListener("pointerdown", ev => {
      if (ev.button) return;
      const tg = ev.target;
      if (tg.closest && tg.closest(".port, .cable, .cable-hit, .fpwarn, .faceplate, .devbox, .swbox, button, a, input, select")) return;
      pan = {x: ev.clientX, y: ev.clientY, sl: wrap.scrollLeft, st: wrap.scrollTop, id: ev.pointerId, moved: false};
      wrap.classList.add("panning");
    });
    wrap.addEventListener("pointermove", ev => {
      if (!pan || ev.pointerId !== pan.id) return;
      const dx = ev.clientX - pan.x, dy = ev.clientY - pan.y;
      if (Math.abs(dx) + Math.abs(dy) > 4) pan.moved = true;
      if (!pan.moved) return;
      wrap.scrollLeft = pan.sl - dx; wrap.scrollTop = pan.st - dy;
    });
    const endPan = ev => { if (!pan || ev.pointerId !== pan.id) return; pan = null; wrap.classList.remove("panning"); };
    wrap.addEventListener("pointerup", endPan);
    wrap.addEventListener("pointercancel", endPan);
    wrap.addEventListener("dblclick", ev => {
      const tg = ev.target;
      if (tg.closest && tg.closest(".port, .cable, .cable-hit, .faceplate, .devbox, .swbox")) return;
      rackFit();
    });
    let pinch = null;
    wrap.addEventListener("touchstart", ev => {
      if (ev.touches.length !== 2) return;
      const a = ev.touches[0], b = ev.touches[1];
      pinch = {d: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY), z: S.zoom};
    }, {passive: true});
    wrap.addEventListener("touchmove", ev => {
      if (!pinch || ev.touches.length !== 2) return;
      ev.preventDefault();
      const a = ev.touches[0], b = ev.touches[1];
      const d = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
      S.zoom = Math.max(0.15, Math.min(2.4, pinch.z * d / (pinch.d || 1)));
      applyRackZoom();
    }, {passive: false});
    wrap.addEventListener("touchend", () => { pinch = null; });
  })();
  if (window.v2Boot) v2Boot();
  showTab(["dash", "topo", "rack", "office", "plan", "sim", "qos", "scen", "dev", "log", "cat", "cc", "term"].includes(t) ? t : "dash");
})();
