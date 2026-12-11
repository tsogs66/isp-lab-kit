/* Network Builder v2 tabs: Catalog (phase 0), Terminal drawer + tab (phase 1), Command center (phase 2) and quick actions (phase 4).
   Plain JS, loaded after app.js (uses its helpers: $, $$, esc, api, panel, toast, sv, portShape, BADGE_COL, MEDIA_TAG). */
"use strict";

/* ================= Catalog ================= */
const CAT = {meta: null, dev: null, devs: [], q: "", vendor: "", cls: "", media: "", source: "", offset: 0, picked: null};
const CLS_TXT = {switch: "Switch", router: "Router", firewall: "Firewall", olt: "OLT", onu: "ONU / modem", ap: "Wireless AP", server: "Server / mini PC", device: "Other"};

function miniFace(rows, brand, opt) {
  opt = opt || {};
  const PW = opt.pw || 40, PH = 20, RH = opt.badges ? 54 : 44, PAD = 8;
  const cols = Math.max(1, ...rows.map(r => r.length));
  const W = Math.max(cols * PW + PAD * 2, 160), H = 22 + rows.length * RH;
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 " + W + " " + H); svg.setAttribute("width", Math.min(W, opt.max || 9999)); svg.classList.add("miniface");
  sv("rect", {x: 0, y: 0, width: W, height: H, rx: 6, fill: brand || "#26364d"}, svg);
  if (opt.title) { const t = sv("text", {x: 8, y: 14, fill: "#fff", "font-size": 10, "font-weight": 700}, svg); t.textContent = opt.title; }
  rows.forEach((row, ri) => {
    const x0 = (W - row.length * PW) / 2;
    row.forEach((p, ci) => {
      const px = x0 + ci * PW + 4, py = 22 + ri * RH + (opt.badges ? 14 : 4);
      const g = sv("g", {class: "port"}, svg);
      if (opt.badges && p.badge) {
        const bw = Math.max(18, p.badge.length * 5 + 6);
        sv("rect", {x: px + (PW - 8 - bw) / 2, y: py - 13, width: bw, height: 10, rx: 2, fill: BADGE_COL[p.badge] || "#475569"}, g);
        const bt = sv("text", {x: px + (PW - 8) / 2, y: py - 5.5, "text-anchor": "middle", fill: "#fff", "font-size": 6.5, "font-weight": 700}, g); bt.textContent = p.badge;
      }
      const fill = p.nic != null && p.nic !== undefined ? "#c9f0d8" : "#0e1726";
      portShape(g, p.media, px, py, PW - 8, PH - 4, fill, p.overridden ? "#e08a00" : "#8fa1bd", p.overridden || p.corrected ? 2 : 1.1, brand);
      const lt = sv("text", {x: px + (PW - 8) / 2, y: py + PH + 6, "text-anchor": "middle", fill: "#e3e9f3", "font-size": 7}, g);
      lt.textContent = String(p.port).length > 9 ? String(p.port).slice(0, 8) + "…" : p.port;
      const tag = MEDIA_TAG[p.media]; if (tag) { const mt = sv("text", {x: px + (PW - 8) / 2, y: py + PH + 14, "text-anchor": "middle", fill: MEDIA_COL[p.media], "font-size": 6, "font-weight": 700}, g); mt.textContent = tag; }
      const tt = document.createElementNS(NS, "title"); tt.textContent = p.port + (p.name && p.name !== p.port ? " (" + p.name + ")" : "") + " · " + (p.speed || p.media) + (p.poe ? " · PoE " + p.poe : "") + (p.nic != null ? " · VM NIC net" + p.nic : ""); g.appendChild(tt);
    });
  });
  return svg;
}

async function loadCat() {
  const el = $("#tab-cat");
  if (!CAT.meta) {
    el.innerHTML = '<p class="muted">Loading the catalog…</p>';
    try { [CAT.meta, CAT.devs] = await Promise.all([api("catalog/meta"), api("topology/devices")]); } catch (e) { el.innerHTML = '<div class="verdict bad">' + esc(e.message) + "</div>"; return; }
    el.innerHTML = '<div class="catgrid"><div class="card catdevs"><h3 style="margin-top:0">Lab devices</h3><div class="cite">Pick a device, then pick a model on the right. Saved to the topology file only: nothing changes in Proxmox.</div><input id="catDevQ" placeholder="filter devices" style="width:100%;margin:6px 0"><div id="catDevList"></div></div>' +
      '<div><div id="catDevice"></div><div class="card"><div class="toolbar catbar"><input id="catQ" placeholder="search model, vendor, part number (e.g. RB5009, ER7206, 8200, CRS)" style="flex:1;min-width:200px">' +
      '<select id="catVendor"><option value="">all vendors</option>' + CAT.meta.vendors.map(v => '<option value="' + esc(v.vendor) + '">' + esc(v.vendor) + " (" + v.count + ")</option>").join("") + "</select>" +
      '<select id="catCls"><option value="">all types</option>' + CAT.meta.classes.map(c => '<option value="' + c + '">' + esc(CLS_TXT[c] || c) + "</option>").join("") + "</select>" +
      '<select id="catMedia"><option value="">any port</option>' + CAT.meta.media.map(m => '<option value="' + m + '">has ' + esc(MEDIA_TAG[m] || m.toUpperCase()) + "</option>").join("") + "</select>" +
      '<select id="catSource"><option value="">all sources</option><option value="netbox">NetBox library</option><option value="custom">kit / generic</option><option value="corrected">corrected from datasheet</option></select></div>' +
      '<div class="cite" id="catCount"></div><div id="catList" class="catlist"></div><div id="catMore"></div>' +
      '<p class="cite">' + esc(CAT.meta.total) + " models · " + esc(CAT.meta.license) + (CAT.meta.meta && CAT.meta.meta.commit ? " · devicetype-library commit " + esc(CAT.meta.meta.commit.slice(0, 12)) : "") + "</p></div></div></div>";
    let tmr;
    const go = () => { clearTimeout(tmr); tmr = setTimeout(() => { CAT.offset = 0; catSearch(); }, 180); };
    $("#catQ").oninput = e => { CAT.q = e.target.value; go(); };
    $("#catVendor").onchange = e => { CAT.vendor = e.target.value; go(); };
    $("#catCls").onchange = e => { CAT.cls = e.target.value; go(); };
    $("#catMedia").onchange = e => { CAT.media = e.target.value; go(); };
    $("#catSource").onchange = e => { CAT.source = e.target.value; go(); };
    $("#catDevQ").oninput = catDevList;
  }
  catDevList(); catSearch();
  if (CAT.dev) catShowDevice(CAT.dev);
}
function catDevList() {
  const q = ($("#catDevQ") || {}).value || "";
  $("#catDevList").innerHTML = CAT.devs.filter(d => !q || (d.name + d.device + d.model).toLowerCase().includes(q.toLowerCase())).map(d =>
    '<div class="catdev' + (CAT.dev === d.device ? " on" : "") + '" onclick="catShowDevice(\'' + esc(d.device) + '\')"><b>' + esc(d.name) + '</b> <span class="muted">' + esc(d.device) + "</span><div class=\"cite\">" +
    (d.model ? esc(d.model) + (d.source === "user" ? ' <span class="tag info">changed</span>' : "") : '<span class="muted">no model (drawn as a plain card)</span>') + "</div></div>").join("");
}
window.catOpenDevice = dev => { $("#panel").classList.add("hidden"); CAT.dev = String(dev); showTab("cat"); };
async function catSearch() {
  try {
    const p = new URLSearchParams({q: CAT.q, vendor: CAT.vendor, cls: CAT.cls, media: CAT.media, source: CAT.source, limit: 48, offset: CAT.offset});
    const r = await api("catalog?" + p.toString());
    $("#catCount").textContent = r.total + " models match" + (r.total > r.items.length + CAT.offset ? " · showing " + (CAT.offset + r.items.length) : "");
    const html = r.items.map(m => '<div class="catcard" onclick="catPreview(\'' + esc(m.id) + '\')"><div class="v">' + esc(m.vendor) + '</div><b>' + esc(m.model) + "</b>" +
      '<div class="cite">' + esc(CLS_TXT[m.cls] || m.cls) + " · " + esc(m.summary) + "</div>" +
      (m.corrected ? '<span class="tag warn">corrected</span>' : "") + (m.source === "custom" ? '<span class="tag info">kit / generic</span>' : "") + "</div>").join("");
    if (CAT.offset) $("#catList").insertAdjacentHTML("beforeend", html); else $("#catList").innerHTML = html || '<p class="muted">No model matches.</p>';
    $("#catMore").innerHTML = r.total > CAT.offset + r.items.length ? '<button class="ghost" id="catMoreB">More</button>' : "";
    if ($("#catMoreB")) $("#catMoreB").onclick = () => { CAT.offset += 48; catSearch(); };
  } catch (e) { toast(e.message); }
}
window.catPreview = async id => {
  try {
    const d = await api("catalog/model/" + encodeURIComponent(id)), m = d.model;
    let h = "<h2>" + esc(m.vendor) + " " + esc(m.model) + "</h2><div class=\"muted\">" + esc(CLS_TXT[m.cls] || m.cls) + (m.u_height ? " · " + m.u_height + "U" : "") + (m.part_number ? " · " + esc(m.part_number) : "") + "</div>";
    h += '<div id="pvFace" class="faceholder"></div>';
    if (m.corrections && m.corrections.length) h += "<h3>Corrected from the datasheet</h3>" + m.corrections.map(c => '<div class="cite"><span class="tag warn">fix</span> ' + esc(c.text) + (c.url ? ' · <a href="' + esc(c.url) + '" target="_blank" rel="noopener">source</a>' : "") + "</div>").join("");
    h += "<h3>Ports</h3><table><tr><th>Port</th><th>Name</th><th>Connector</th><th>PoE</th></tr>" + m.ports.map(p => "<tr><td>" + esc(p.label || p.name) + "</td><td><code>" + esc(p.name) + "</code></td><td>" + esc(p.speed || p.media) + (p.mgmt ? " (mgmt)" : "") + "</td><td>" + esc(p.poe || "") + "</td></tr>").join("") + "</table>";
    const src = m.source_ref || {};
    h += '<p class="cite">' + (m.source === "netbox" ? 'Source: NetBox devicetype-library <code>' + esc(src.file || m.file || "") + "</code> (CC0-1.0)" : "Source: kit catalog (" + esc(m.file || "custom") + ")") + (m.datasheet ? ' · <a href="' + esc(m.datasheet) + '" target="_blank" rel="noopener">datasheet</a>' : "") + (m.ref ? "<br>" + esc(m.ref) : "") + "</p>";
    if (d.used_by.length) h += '<p class="cite">Used by: ' + d.used_by.map(esc).join(", ") + "</p>";
    const dev = CAT.dev && CAT.devs.find(x => x.device === CAT.dev);
    h += dev ? '<p><button id="pvAssign">Use this model for ' + esc(dev.name) + "</button></p><p class=\"cite\">VM NICs are moved onto ports of the same connector type where possible; ports with no matching NIC stay free; NICs left over are drawn in a dashed lab-only strip. Proxmox is not changed.</p>"
             : '<p class="cite">Pick a lab device on the left to assign this model to it.</p>';
    panel(h);
    $("#pvFace").appendChild(miniFace(d.rows, d.brand, {title: m.vendor + " " + m.model, max: 520}));
    if ($("#pvAssign")) $("#pvAssign").onclick = async () => {
      try { await api("topology/assign", {device: CAT.dev, model: id}); toast("Saved: " + dev.name + " is now " + m.vendor + " " + m.model); $("#panel").classList.add("hidden"); CAT.devs = await api("topology/devices"); catDevList(); catShowDevice(CAT.dev); }
      catch (e) { toast(e.message, 6000); }
    };
  } catch (e) { toast(e.message); }
};
window.catShowDevice = async dev => {
  CAT.dev = String(dev); catDevList();
  const box = $("#catDevice"); if (!box) return;
  box.innerHTML = '<div class="card"><p class="muted">Loading…</p></div>';
  try {
    const d = await api("topology/device/" + encodeURIComponent(dev));
    let h = '<div class="card"><div class="toolbar" style="justify-content:space-between"><h3 style="margin:0">' + esc(d.name) + ' <span class="muted">' + esc(d.device) + "</span></h3><span>" +
      (d.entry._source === "user" ? '<button class="ghost small" id="catReset">Reset to kit default</button>' : '<span class="tag">kit default</span>') + "</span></div>";
    let ports = [], conflicts = [];
    if (d.kind === "guest") {
      const fp = d.faceplate;
      if (!fp) h += '<p class="muted">No model assigned: drawn as a plain card. Pick one on the right.</p>';
      else {
        h += '<div class="cite">' + esc(fp.model) + " · " + esc(fp.source === "netbox" ? "NetBox library" : "kit catalog") + "</div><div id=\"devFace\" class=\"faceholder\"></div>";
        ports = fp.rows.flat(); conflicts = fp.conflicts || [];
      }
    } else {
      if (!d.catalog) h += '<p class="muted">Virtual bridge with no hardware model.</p>';
      else { h += '<div class="cite">' + esc(d.catalog.model) + "</div>"; ports = Object.entries(d.ports).map(([k, p]) => Object.assign({port: k}, p)); conflicts = d.conflicts; }
    }
    if (conflicts.length) h += '<h3>Checks</h3>' + conflicts.map(c => '<div class="cite"><span class="tag ' + (c.level === "info" ? "info" : "warn") + '">' + esc(c.level) + "</span> " + esc(c.text) + "</div>").join("");
    if (ports.length) {
      h += '<details class="ovr"' + (d.entry.overrides && Object.keys(d.entry.overrides).length ? " open" : "") + '><summary>Edit ports (per-device overrides)</summary><table><tr><th>Port</th><th>Connector</th><th>Speed</th><th>Label</th><th></th></tr>';
      for (const p of ports.filter(p => p.media !== "lab")) {
        const nm = p.name || p.model_port || p.port;
        h += "<tr><td>" + esc(p.port) + (p.nic != null ? ' <span class="cite">net' + p.nic + "</span>" : "") + (p.overridden ? ' <span class="tag warn">edited</span>' : "") + '</td><td><select data-p="' + esc(nm) + '" data-k="media">' +
          ["rj45", "combo", "sfp", "sfp+", "sfp28", "qsfp", "pon", "fiber"].map(m => "<option" + (m === p.media ? " selected" : "") + ">" + m + "</option>").join("") + '</select></td><td><input data-p="' + esc(nm) + '" data-k="speed" value="' + esc(p.speed || "") + '" size="9"></td>' +
          '<td><input data-p="' + esc(nm) + '" data-k="label" value="' + esc(p.label || p.port || "") + '" size="9"></td><td><button class="small ghost" data-rm="' + esc(nm) + '" title="remove this port">×</button></td></tr>';
      }
      h += '</table><div class="toolbar" style="margin-top:6px"><button class="small" id="ovrSave">Save port edits</button><button class="small ghost" id="ovrAdd">+ add port</button>' +
        (d.entry.overrides || d.entry.add_ports || d.entry.remove_ports ? '<button class="small ghost" id="ovrClear">Clear port edits</button>' : "") + '</div><div class="cite">Edits are stored per device in the topology file. Use them when your unit differs from the catalog (another SKU, a module fitted, a port you never use).</div></details>';
    }
    h += "</div>";
    box.innerHTML = h;
    if (d.kind === "guest" && d.faceplate) $("#devFace").appendChild(miniFace(d.faceplate.rows, d.faceplate.brand, {badges: true, max: 900}));
    if ($("#catReset")) $("#catReset").onclick = async () => { await api("topology/reset", {device: CAT.dev}); CAT.devs = await api("topology/devices"); catShowDevice(CAT.dev); toast("Back to the kit default"); };
    if ($("#ovrSave")) $("#ovrSave").onclick = async () => {
      const ch = {};
      $$("#catDevice [data-p]").forEach(i => { (ch[i.dataset.p] = ch[i.dataset.p] || {})[i.dataset.k] = i.value; });
      const orig = {}; ports.forEach(p => { orig[p.name || p.model_port || p.port] = p; });
      try {
        for (const [nm, c] of Object.entries(ch)) {
          const o = orig[nm] || {}, diff = {};
          if (c.media !== o.media) diff.media = c.media;
          if ((c.speed || "") !== (o.speed || "")) diff.speed = c.speed;
          if ((c.label || "") !== (o.label || o.port || "")) diff.label = c.label;
          if (Object.keys(diff).length) await api("topology/override", {device: CAT.dev, port: nm, change: diff});
        }
        toast("Port edits saved"); catShowDevice(CAT.dev);
      } catch (e) { toast(e.message, 6000); }
    };
    $$("#catDevice [data-rm]").forEach(b => b.onclick = async () => { if (!confirm("Remove port " + b.dataset.rm + " from this device's drawing?")) return; try { await api("topology/override", {device: CAT.dev, remove: b.dataset.rm}); catShowDevice(CAT.dev); } catch (e) { toast(e.message); } });
    if ($("#ovrAdd")) $("#ovrAdd").onclick = async () => {
      const name = prompt("New port name (e.g. SFP+5):"); if (!name) return;
      const media = prompt("Connector: rj45, combo, sfp, sfp+, sfp28, qsfp, pon, fiber", "rj45"); if (!media) return;
      try { await api("topology/override", {device: CAT.dev, add: {name, media, label: name}}); catShowDevice(CAT.dev); } catch (e) { toast(e.message); }
    };
    if ($("#ovrClear")) $("#ovrClear").onclick = async () => { await api("topology/override", {device: CAT.dev, clear: true}); catShowDevice(CAT.dev); };
  } catch (e) { box.innerHTML = '<div class="verdict bad">' + esc(e.message) + "</div>"; }
};

/* ================= Terminal (drawer on every tab + full tab) ================= */
const TERM = {targets: null, sessions: [], cur: null, open: false, enabled: true, root: false, note: ""};
function v2Boot() {
  const flags = (S.meta && S.meta.flags) || {};
  $("#userBox").innerHTML = esc(S.user || "") + ' <button class="small ghost" id="logoutB">Log out</button>';
  $("#logoutB").onclick = async () => { await api("logout", {}).catch(() => {}); location.href = "/login"; };
  if (flags.NB_TERMINAL === false) { $("#termDrawer").classList.add("hidden"); $('#tabs button[data-tab="term"]').title = "terminal is off (NB_TERMINAL=0)"; TERM.enabled = false; }
  $("#termBar").onclick = e => { if (e.target.closest("button,select")) return; termToggle(); };
  $("#termMax").onclick = () => showTab("term");
  $("#termNew").onclick = () => termOpen($("#termTarget").value);
  window.addEventListener("resize", () => termFitAll());
  window.addEventListener("beforeunload", () => TERM.sessions.forEach(s => s.ws && s.ws.close()));
}
function termToggle(force) {
  TERM.open = force === undefined ? !TERM.open : force;
  $("#termDrawer").classList.toggle("open", TERM.open);
  $("#termArrow").textContent = TERM.open ? "▼" : "▲";
  if (TERM.open) { termTargets(); setTimeout(termFitAll, 60); }
}
async function termTargets(force) {
  if (TERM.targets && !force) return TERM.targets;
  const r = await api("term/targets");
  TERM.enabled = r.enabled; TERM.root = r.root; TERM.targets = r.targets; TERM.note = r.note || r.why || "";
  const opts = r.targets.map(t => '<option value="' + esc(t.id) + '"' + (t.status !== "running" ? " disabled" : "") + ">" + esc(t.label) + (t.status !== "running" ? " (off)" : "") + "</option>").join("");
  $$(".termTargetSel").forEach(s => { const v = s.value; s.innerHTML = opts; if (v) s.value = v; });
  return r.targets;
}
function termWsUrl() { return (location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws/term?csrf=" + encodeURIComponent(S.csrf); }
function termOpen(tid) {
  if (!tid) return toast("Pick a device first");
  if (!window.Terminal) return toast("xterm.js did not load");
  const t = (TERM.targets || []).find(x => x.id === tid) || {id: tid, label: tid, guest: tid};
  const s = {id: "s" + Date.now(), target: t, state: "connecting"};
  s.el = document.createElement("div"); s.el.className = "termpane";
  $("#termPanes").appendChild(s.el);
  s.term = new Terminal({fontSize: 13, cursorBlink: !window.matchMedia("(prefers-reduced-motion: reduce)").matches, scrollback: 5000, convertEol: false, fontFamily: "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace",
    theme: {background: "#070e18", foreground: "#d7f6ff", cursor: "#3df0ff", selectionBackground: "#13485c"}});
  s.fit = new FitAddon.FitAddon(); s.term.loadAddon(s.fit); s.term.open(s.el);
  TERM.sessions.push(s); termSelect(s.id); termToggle(true);
  try { s.fit.fit(); } catch (e) {}
  s.ws = new WebSocket(termWsUrl());
  s.ws.onopen = () => s.ws.send(JSON.stringify({t: "open", target: tid, cols: s.term.cols, rows: s.term.rows}));
  s.ws.onmessage = ev => {
    let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
    if (m.t === "out") s.term.write(m.d);
    else if (m.t === "status") { s.state = m.d; termTabs(); }
    else if (m.t === "err") s.term.write("\r\n\x1b[31m" + m.d + "\x1b[0m\r\n");
    else if (m.t === "exit") { s.state = "closed"; s.term.write("\r\n\x1b[90m[session ended: " + m.d + "]\x1b[0m\r\n"); termTabs(); }
  };
  s.ws.onclose = ev => { if (s.state !== "closed") { s.state = "closed"; s.term.write("\r\n\x1b[90m[disconnected" + (ev.code === 4401 ? ": login expired" : ev.code === 4403 ? ": terminal is off" : "") + "]\x1b[0m\r\n"); termTabs(); } };
  s.term.onData(d => { if (s.ws.readyState === 1) s.ws.send(JSON.stringify({t: "in", d})); });
  s.term.onResize(({cols, rows}) => { if (s.ws.readyState === 1) s.ws.send(JSON.stringify({t: "resize", cols, rows})); });
  termTabs();
  setTimeout(() => s.term.focus(), 50);
}
function termSelect(id) {
  TERM.cur = id;
  TERM.sessions.forEach(s => s.el.classList.toggle("on", s.id === id));
  termTabs(); setTimeout(termFitAll, 30);
}
window.termSelect = termSelect;
window.termClose = id => {
  const s = TERM.sessions.find(x => x.id === id); if (!s) return;
  try { s.ws.send(JSON.stringify({t: "close"})); s.ws.close(); } catch (e) {}
  s.term.dispose(); s.el.remove();
  TERM.sessions = TERM.sessions.filter(x => x !== s);
  if (TERM.cur === id) TERM.cur = TERM.sessions.length ? TERM.sessions[TERM.sessions.length - 1].id : null;
  termSelect(TERM.cur);
};
function termTabs() {
  const n = TERM.sessions.length;
  $("#termCount").textContent = n ? n + " open" : "";
  $("#termTabs").innerHTML = TERM.sessions.map(s => '<span class="ttab' + (s.id === TERM.cur ? " on" : "") + '" onclick="termSelect(\'' + s.id + '\')"><i class="dot ' + (s.state === "connected" ? "ok" : s.state === "closed" ? "bad" : "warn") + '"></i>' +
    esc(s.target.guest || s.target.id) + ' <span class="muted">' + esc(s.target.mode || "") + '</span> <b onclick="event.stopPropagation();termClose(\'' + s.id + '\')">×</b></span>').join("") ||
    '<span class="muted">No session. Pick a device and press Open.' + (TERM.note ? " " + esc(TERM.note) : "") + "</span>";
}
function termFitAll() { const s = TERM.sessions.find(x => x.id === TERM.cur); if (s && s.el.offsetParent) { try { s.fit.fit(); } catch (e) {} } }
async function loadTermTab() {
  const el = $("#tab-term");
  // the session area moves from the bottom drawer into this tab (and back when you leave it)
  el.innerHTML = '<div class="toolbar"><b>Terminal</b><select class="termTargetSel" id="termTarget2"></select><button id="termNew2">Open</button><span class="cite">SSH uses the lab key on the server (never sent to the browser). Serial/CT shells run through the root wrapper netbuilder-console (lab VMIDs only). Every session is audited and its output recorded.</span></div><div id="termTabHost" class="termtabhost"></div><div class="cols" style="margin-top:12px"><div class="card"><h3 style="margin-top:0">Allowed targets</h3><div id="termAllow"></div></div><div class="card"><h3 style="margin-top:0">Recordings and audit</h3><div id="termRec"></div></div></div>';
  $("#termTabHost").appendChild($("#termCore")); $("#termDrawer").classList.add("hidden");
  $("#termNew2").onclick = () => termOpen($("#termTarget2").value);
  try {
    const tg = await termTargets(true);
    $("#termAllow").innerHTML = TERM.enabled ? "<table><tr><th>Device</th><th>How</th><th></th></tr>" + tg.map(t => "<tr><td>" + esc(t.guest) + ' <span class="cite">' + t.vmid + "</span></td><td>" + esc(t.mode === "ssh" ? "ssh " + t.user + "@" + t.host : t.mode === "serial" ? "qm terminal " + t.vmid + " (serial0)" : "pct enter " + t.vmid) + '</td><td><button class="small ghost" ' + (t.status !== "running" ? "disabled" : "") + " onclick=\"termOpen('" + esc(t.id) + "')\">Open</button></td></tr>").join("") + "</table>" + (TERM.root ? "" : '<p class="cite">Root consoles are off (NB_TERMINAL_ROOT=0).</p>')
      : '<div class="verdict chg">' + esc(TERM.note) + "</div>";
    const [rec, aud] = await Promise.all([api("term/recordings"), api("audit")]);
    $("#termRec").innerHTML = (rec.length ? "<table><tr><th>When</th><th>Target</th><th>Size</th><th></th></tr>" + rec.slice(0, 12).map(r => "<tr><td>" + esc(r.time) + "</td><td>" + esc(r.title) + "</td><td>" + Math.round(r.bytes / 1024 * 10) / 10 + ' KB</td><td><button class="small ghost" onclick="termReplay(\'' + esc(r.id) + '\')">View</button></td></tr>').join("") + "</table>" : '<p class="muted">No recordings yet.</p>') +
      "<h3>Audit (latest)</h3><table>" + aud.slice(0, 10).map(a => "<tr><td class=\"cite\">" + esc(a.time) + "</td><td>" + esc(a.event) + "</td><td>" + esc(a.user || "") + " " + esc(a.target || a.ip || "") + "</td></tr>").join("") + "</table>";
  } catch (e) { toast(e.message); }
  termTabs(); setTimeout(termFitAll, 50);
}
window.termOpen = termOpen;
window.termReplay = async rid => {
  try { const r = await api("term/recording/" + encodeURIComponent(rid));
    panel("<h2>Recording " + esc(rid) + "</h2><div class=\"cite\">" + esc(r.header.title || "") + " · output only (what was typed with no echo, such as passwords, is never in it)</div><pre>" + esc(r.text.replace(/\x1b\[[0-9;?]*[A-Za-z]/g, "").replace(/\r/g, "")) + "</pre>");
  } catch (e) { toast(e.message); }
};
function termLeaveTab() {
  if ($("#termTabHost") && $("#termCore").parentElement === $("#termTabHost")) { $("#termDrawerBody").appendChild($("#termCore")); }
  if (TERM.enabled) $("#termDrawer").classList.remove("hidden");
}

/* ================= Command center + quick actions ================= */
const CC = {es: null, snap: null, events: [], filter: "", all: false};
function qaClose() { $("#panel").classList.add("hidden"); }
function qaAction(id) {
  return ((CC.snap && CC.snap.quick_actions) || []).find(a => a.id === id) || {id: id, enabled: false, label: id, why: "Command center has not loaded yet."};
}
function qaBlocked(a) {
  panel("<h2>" + esc(a.label) + '</h2><div class="verdict chg">' + esc(a.why) + "</div>" +
    (a.id === "reboot" ? "<p>In live mode the API token needs <b>VM.PowerMgmt</b> on lab guests only. Turn it on with:</p><pre>NB_POWER=1 bash ./scripts/20-netbuilder.sh</pre><p class=\"cite\">NB_MODE=mock runs start, stop, reboot and shutdown with no token, so this page can be used without Proxmox.</p>" : "") +
    '<p><button class="ghost" id="qaCancel">Close</button></p>');
  $("#qaCancel").onclick = qaClose;
}
function diffHtml(diff) {
  return '<pre class="diff">' + String(diff || "").split("\n").map(ln => {
    let c = "";
    if (ln.indexOf("+") === 0 && ln.indexOf("+++") !== 0) c = "diff-add";
    else if (ln.indexOf("-") === 0 && ln.indexOf("---") !== 0) c = "diff-del";
    else if (ln.indexOf("@@") === 0) c = "diff-hunk";
    return '<span class="' + c + '">' + esc(ln) + "</span>";
  }).join("\n") + "</pre>";
}
function fmtBps(b) { if (b == null) return "–"; if (b >= 1e9) return (b / 1e9).toFixed(1) + " Gb/s"; if (b >= 1e6) return (b / 1e6).toFixed(1) + " Mb/s"; if (b >= 1e3) return (b / 1e3).toFixed(0) + " kb/s"; return b + " b/s"; }
function ccStop() { if (CC.es) { CC.es.close(); CC.es = null; } }
window.ccStop = ccStop;
async function loadCC() {
  const el = $("#tab-cc");
  el.innerHTML = '<div class="toolbar"><b>Command center</b><span id="ccLive" class="tag">connecting…</span><span class="cite">Live status from Proxmox and the host. Quick actions ask you to confirm the exact command first.</span></div><div id="ccBody"><p class="muted">Loading…</p></div>';
  try { ccRender(await api("cc/snapshot")); } catch (e) { $("#ccBody").innerHTML = '<div class="verdict bad">' + esc(e.message) + "</div>"; return; }
  ccStop();
  CC.es = new EventSource("/api/cc/stream");
  CC.es.addEventListener("snapshot", ev => { try { ccRender(JSON.parse(ev.data)); $("#ccLive").textContent = "live"; $("#ccLive").className = "tag ok"; } catch (e) {} });
  CC.es.onerror = () => { const l = $("#ccLive"); if (l) { l.textContent = "reconnecting…"; l.className = "tag warn"; } };
}
function ccRender(s) {
  const body = $("#ccBody"); if (!body) return;
  CC.snap = s;
  const seen = new Set(CC.events.map(e => e.id));
  for (const e of s.events) if (!seen.has(e.id)) CC.events.push(e);
  CC.events = CC.events.slice(-200);
  const su = s.summary, cap = s.capacity || {}, host = s.host || {};
  const memPct = host.mem_total ? Math.round(100 * (1 - host.mem_avail / host.mem_total)) : 0;
  const cpuLoad = host.threads ? Math.min(100, Math.round(100 * ((host.load && host.load[0]) || 0) / host.threads)) : 0;
  let h = '<div class="gauges">' +
    gauge(cpuLoad, "CPU", (host.load && host.load[0] != null ? host.load[0] : "–"), esc(host.cpu || "") + (host.threads ? " · " + host.threads + " thr" : ""), cpuLoad > 75 ? "warn" : "info") +
    gauge(memPct, "RAM", memPct + "%", esc(cap.free_gb != null ? cap.free_gb + " GB free" : ""), cap.state === "warn" ? "warn" : cap.state === "bad" ? "bad" : "ok") +
    gauge(su.ping_total ? 100 * su.ping_ok / su.ping_total : 0, "SESS", su.ping_ok + "/" + su.ping_total, "devices answering", su.ping_ok < su.ping_total ? "bad" : "ok") +
    gauge(su.nics ? 100 * (su.nics - su.links_down) / su.nics : 0, "LINK", (su.nics - su.links_down) + "/" + su.nics, "NICs up", su.links_down ? "warn" : "ok") +
    "</div>";
  h += '<div class="ccgrid"><div>';
  h += '<div class="card"><h3 style="margin-top:0">Devices</h3><div class="ccdevs">' + s.guests.map(g => {
    const p = Object.values(s.pings).find(x => x.vmid === g.vmid);
    const cpu = g.status === "running" ? Math.round((g.cpu || 0) * 100) : 0, mem = g.maxmem ? Math.round(100 * (g.mem || 0) / g.maxmem) : 0;
    return '<div class="ccdev ' + g.status + '"><div><i class="dot ' + g.status + '"></i><b>' + esc(g.name) + '</b> <span class="cite">' + g.vmid + " " + esc(g.type || "") + "</span></div>" +
      '<div class="mrings">' + miniRing(cpu, "CPU") + miniRing(mem, "RAM") + "</div>" +
      '<div class="cite">' + (p ? (p.rtt != null ? "ping " + p.rtt + " ms" : '<b style="color:var(--bad)">no ping</b>') + " · " + esc(p.ip) : "") + "</div></div>";
  }).join("") + "</div></div>";
  const nics = s.nics.filter(n => n.cable || n.bridge !== "labjump").sort((a, b) => (b.tx_bps || 0) + (b.rx_bps || 0) - (a.tx_bps || 0) - (a.rx_bps || 0));
  h += '<div class="card"><div class="toolbar" style="justify-content:space-between"><h3 style="margin:0">Cables and links</h3><input id="ccNicQ" placeholder="filter" value="' + esc(CC.filter) + '" size="12"></div><div class="tablewrap"><table class="cctable"><tr><th>Device · NIC</th><th>Cable / port</th><th>Bridge</th><th>Link</th><th>In</th><th>Out</th></tr>' +
    nics.filter(n => !CC.filter || (n.guest + n.key + n.bridge + n.cable + n.port).toLowerCase().includes(CC.filter.toLowerCase())).slice(0, CC.all || CC.filter ? 200 : 15).map(n =>
      "<tr><td>" + esc(n.guest) + " <code>" + esc(n.key) + "</code></td><td>" + esc(n.cable || "") + (n.peer ? '<div class="cite">' + esc(n.peer) + "</div>" : "") + "</td><td>" + esc(n.bridge) + (n.tag ? ' <span class="cite">v' + n.tag + "</span>" : "") +
      '</td><td><span class="tag ' + (n.link_down ? "bad" : n.oper === "up" ? "ok" : "warn") + '">' + (n.link_down ? "unplugged" : esc(n.oper || "?")) + "</span></td><td>" + fmtBps(n.rx_bps) + "</td><td>" + fmtBps(n.tx_bps) + "</td></tr>").join("") +
    '</table></div>' + (!CC.all && !CC.filter && nics.length > 15 ? '<button class="small ghost" onclick="CC.all=true;ccRender(CC.snap)">Show all ' + nics.length + " links</button>" : "") + '<div class="cite">Busiest first. ' + (s.mock ? "MOCK counters (synthetic)." : "Counters from the host's tap/veth interfaces, seen from the guest's side.") + "</div></div>";
  h += "</div><div>";
  h += '<div class="card"><h3 style="margin-top:0">Host</h3><div>' + esc(host.cpu || "") + " · " + esc(host.threads || "") + ' threads</div><div class="cite">load ' + (host.load || []).join(" / ") + " · RAM available " + esc(cap.free_gb) + " GB of " + esc(cap.total_gb) + " GB · running guests commit " + esc(cap.committed_running_gb) + " GB (" + esc(cap.committed_pct) + "%) · " + esc(cap.vcpus_running) + " vCPUs</div>" +
    (cap.messages && cap.messages.length ? cap.messages.map(m => '<div class="verdict chg">' + esc(m) + "</div>").join("") : "") + '<div class="cite">' + esc((cap.rules || {}).note || "") + "</div></div>";
  h += '<div class="card"><h3 style="margin-top:0">Events</h3><div class="ccevents">' + CC.events.slice().reverse().slice(0, 60).map(e => '<div class="ev ' + e.level + '"><span class="cite">' + esc(e.time) + "</span> <b>" + esc(e.source) + "</b> " + esc(e.text) + "</div>").join("") + "</div></div>";
  h += '<div class="card" id="qaCard"><h3 style="margin-top:0">Quick actions</h3><div class="qa-actions">' + (s.quick_actions || []).map(a =>
    '<button type="button" class="small' + (a.enabled ? "" : " ghost") + '" data-qa="' + esc(a.id) + '" title="' + esc(a.why) + '">' + esc(a.label) + "</button>").join("") +
    '</div><div class="cite">Lab guests only (VMID 9000–9799, name lab-*). Nothing runs until the confirm step shows the exact command.</div></div>';
  h += "</div></div>";
  const q = document.activeElement && document.activeElement.id === "ccNicQ";
  body.innerHTML = h;
  const inp = $("#ccNicQ"); inp.oninput = e => { CC.filter = e.target.value; ccRender(CC.snap); const i2 = $("#ccNicQ"); i2.focus(); i2.setSelectionRange(i2.value.length, i2.value.length); };
  if (q) { inp.focus(); inp.setSelectionRange(inp.value.length, inp.value.length); }
  body.querySelectorAll("[data-qa]").forEach(b => { b.onclick = () => qaOpen(b.getAttribute("data-qa")); });
}
function qaGuests() { return ((CC.snap && CC.snap.guests) || []).slice().sort((a, b) => a.vmid - b.vmid); }
function qaNics(vmid) {
  return ((CC.snap && CC.snap.nics) || []).filter(n => String(n.vmid) === String(vmid) && n.bridge && n.bridge.indexOf("vmbr") !== 0);
}
async function qaOpen(id) {
  const a = qaAction(id);
  if (!a.enabled) { qaBlocked(a); return; }
  if (id === "reboot") return qaPower();
  if (id === "shut_port") return qaPort();
  if (id === "run_cmd") return qaRun();
  if (id === "push_config") return qaConfig();
}
async function qaPower() {
  const guests = qaGuests();
  panel('<h2>Reboot guest</h2><p class="cite">Lab guests only (VMID 9000–9799, name lab-*). Non-lab guests are refused. Confirm shows the qm/pct command and the Proxmox API call before anything runs.</p>' +
    '<div class="form"><label>Guest<select id="qaGuest">' + guests.map(g => '<option value="' + g.vmid + '">' + esc(g.name) + " (" + g.vmid + ", " + esc(g.status) + ")</option>").join("") + "</select></label>" +
    '<label>Action<select id="qaAct"><option value="reboot">reboot</option><option value="shutdown">shutdown</option><option value="stop">stop</option><option value="start">start</option></select></label></div>' +
    '<p><button id="qaPrev">Preview</button> <button class="ghost" id="qaCancel">Cancel</button></p>');
  $("#qaCancel").onclick = qaClose;
  $("#qaPrev").onclick = async () => {
    try {
      const pv = await api("cc/power/preview", {vmid: Number($("#qaGuest").value), action: $("#qaAct").value});
      panel('<h2>Confirm ' + esc(pv.action) + "</h2><div class=\"verdict chg\">" + esc(pv.guest) + " · VMID " + pv.vmid + " · " + esc(pv.action) + "</div>" +
        "<p>" + esc(pv.effect) + "</p><p>Command</p><pre>" + esc(pv.command) + "</pre><p>Proxmox API call</p><pre>" + esc(pv.api) + "</pre>" +
        '<p class="cite">' + (pv.mock ? "MOCK: this updates the mock inventory only. No Proxmox call is made." : "The token must have VM.PowerMgmt (NB_POWER=1).") + "</p>" +
        '<p><button id="qaGo"' + (pv.action === "stop" || pv.action === "shutdown" ? ' class="danger"' : "") + ">Run " + esc(pv.action) + '</button> <button class="ghost" id="qaBack">Back</button></p>');
      $("#qaBack").onclick = qaPower;
      $("#qaGo").onclick = async () => {
        try {
          const r = await api("cc/power/apply", {vmid: pv.vmid, action: pv.action, token: pv.token});
          qaClose(); toast(r.action + " " + r.guest + ": " + r.command, 5000);
        } catch (e) { toast(e.message, 6000); }
      };
    } catch (e) { toast(e.message, 7000); }
  };
}
async function qaPort() {
  const guests = qaGuests();
  panel('<h2>Shut / no-shut a port</h2><p class="cite">One lab-bridge NIC. vmbr* and any bridge that is not a lab bridge are refused. The confirm step shows before, after, the qm/pct command, the API call and the undo command.</p>' +
    '<div class="form"><label>Guest<select id="qaGuest">' + guests.map(g => '<option value="' + g.vmid + '">' + esc(g.name) + " (" + g.vmid + ")</option>").join("") + "</select></label>" +
    '<label>NIC<select id="qaNic"></select></label><label>Action<select id="qaShut"><option value="1">Shut (link_down=1)</option><option value="0">No-shut (link_down=0)</option></select></label></div>' +
    '<p><button id="qaPrev">Preview</button> <button class="ghost" id="qaCancel">Cancel</button></p>');
  const syncShut = () => {
    const opt = $("#qaNic").selectedOptions && $("#qaNic").selectedOptions[0];
    if (opt && opt.getAttribute("data-down") === "1") $("#qaShut").value = "0"; else $("#qaShut").value = "1";
  };
  const fillNics = () => {
    const nics = qaNics($("#qaGuest").value);
    $("#qaNic").innerHTML = nics.map(n => '<option value="' + n.idx + '" data-down="' + (n.link_down ? "1" : "0") + '">' + esc(n.key) + " · " + esc(n.bridge) + (n.cable ? " · " + esc(n.cable) : "") + " · " + (n.link_down ? "shut" : "up") + "</option>").join("") || '<option value="">no lab-bridge NIC</option>';
    syncShut();
  };
  $("#qaGuest").onchange = fillNics;
  $("#qaNic").onchange = syncShut;
  fillNics();
  $("#qaCancel").onclick = qaClose;
  $("#qaPrev").onclick = async () => {
    const idx = $("#qaNic").value;
    if (idx === "") { toast("This guest has no lab-bridge NIC"); return; }
    try {
      const pv = await api("cc/port/preview", {vmid: Number($("#qaGuest").value), idx: Number(idx), shut: $("#qaShut").value === "1"});
      panel('<h2>Confirm ' + (pv.shut ? "shut" : "no-shut") + "</h2><div class=\"verdict chg\">" + esc(pv.guest) + " " + esc(pv.key) + "</div>" +
        "<p>Before: <b>" + esc(pv.before_link) + "</b><br>After: <b>" + esc(pv.after_link) + "</b></p>" +
        "<p>Command</p><pre>" + esc(pv.command) + "</pre><p>Proxmox API call</p><pre>" + esc(pv.api) + "</pre>" +
        "<p>Undo</p><pre>" + esc(pv.undo_command) + "</pre><p class=\"cite\">Config digest " + esc(pv.digest || "(none)") + ". Apply is refused if the NIC changed. Logged to the action log, so the Log tab can undo it.</p>" +
        "<p>" + esc(pv.effect) + "</p>" +
        '<p><button id="qaGo"' + (pv.shut ? ' class="danger"' : "") + ">" + (pv.shut ? "Shut port" : "No-shut port") + '</button> <button class="ghost" id="qaBack">Back</button></p>');
      $("#qaBack").onclick = qaPort;
      $("#qaGo").onclick = async () => {
        try {
          const r = await api("cc/port/apply", {vmid: pv.vmid, idx: pv.idx, shut: pv.shut, token: pv.token});
          qaClose(); toast((r.action === "unplug" ? "Shut " : "No-shut ") + r.guest + " " + r.key, 5000);
        } catch (e) { toast(e.message, 6000); }
      };
    } catch (e) { toast(e.message, 7000); }
  };
}
async function qaRun() {
  let tg;
  try { tg = (await api("cc/targets")).targets; } catch (e) { toast(e.message, 6000); return; }
  panel('<h2>Run a command on many devices</h2><p class="cite">Lab SSH allowlist on labjump only: pf-main, pf-backup, pf-home, mt-bng, vyos, subsim, admin. Commands run concurrently. secrets.env, the API token and the lab key are refused and never logged.</p>' +
    '<div class="qa-checks" id="qaTg">' + tg.map(t => '<label><input type="checkbox" value="' + esc(t.id) + '"> ' + esc(t.label) + ' <span class="cite">' + esc(t.guest) + " · " + esc(t.host) + "</span></label>").join("") + "</div>" +
    '<label class="cite">Command<textarea id="qaCmd" class="qa" rows="3" placeholder="show version"></textarea></label>' +
    '<label class="cite">Per-device timeout (seconds) <input id="qaTo" type="number" min="1" max="60" value="15" style="width:80px"></label>' +
    '<p><button id="qaPrev">Review</button> <button class="ghost" id="qaCancel">Cancel</button></p>');
  $("#qaCancel").onclick = qaClose;
  $("#qaPrev").onclick = () => {
    const ids = $$("#qaTg input:checked").map(el => el.value);
    const command = $("#qaCmd").value, timeout = Number($("#qaTo").value || 15);
    if (!ids.length) { toast("Pick at least one device"); return; }
    if (!command.trim()) { toast("Enter a command"); return; }
    panel("<h2>Confirm command</h2><div class=\"verdict chg\">" + ids.length + " device" + (ids.length > 1 ? "s" : "") + "</div>" +
      "<p>Targets</p><pre>" + esc(ids.join(", ")) + "</pre><p>Command</p><pre>" + esc(command) + "</pre>" +
      "<p class=\"cite\">Timeout " + esc(timeout) + "s per device. The audit log records the command and exit codes, not the output. Output shown here is scrubbed.</p>" +
      '<p><button id="qaGo">Run</button> <button class="ghost" id="qaBack">Back</button></p>');
    $("#qaBack").onclick = qaRun;
    $("#qaGo").onclick = async () => {
      try {
        const r = await api("cc/run", {targets: ids, command: command, timeout: timeout});
        const rows = r.results.map(x => "<tr><td>" + esc(x.guest) + ' <span class="cite">' + esc(x.id) + "</span></td><td>" + (x.rc === 0 ? '<span class="tag ok">0</span>' : '<span class="tag bad">' + esc(x.rc) + "</span>") + "</td><td>" + esc(x.seconds) + "s</td><td><pre>" + esc(x.stdout || "") + (x.stderr ? "\n" + esc(x.stderr) : "") + "</pre></td></tr>").join("");
        panel("<h2>Command output</h2><p class=\"cite\">" + esc(r.command) + (r.mock ? " · MOCK (simulated device output)" : " · live SSH") + "</p><div class=\"tablewrap\"><table><tr><th>Device</th><th>Exit</th><th>Time</th><th>Output</th></tr>" + rows + "</table></div><p><button class=\"ghost\" id=\"qaCancel\">Close</button></p>");
        $("#qaCancel").onclick = qaClose;
      } catch (e) { toast(e.message, 7000); }
    };
  };
}
async function qaConfig() {
  let tg;
  try { tg = (await api("cc/targets")).targets; } catch (e) { toast(e.message, 6000); return; }
  panel('<h2>Push config</h2><p class="cite">Pick a lab device, paste a snippet or load a preset / staged plan, then preview the unified diff. Apply saves a timestamped backup under the state dir first. Rollback previews its own diff.</p>' +
    '<div class="form"><label>Device<select id="qaDev">' + tg.map(t => '<option value="' + esc(t.id) + '">' + esc(t.label) + "</option>").join("") + "</select></label>" +
    '<label>Preset<select id="qaPre"><option value="">(paste a snippet)</option></select></label></div>' +
    '<textarea id="qaText" class="qa" rows="8" placeholder="# config snippet"></textarea>' +
    '<div id="qaBaks"></div>' +
    '<p><button id="qaPrev">Preview diff</button> <button class="ghost" id="qaCancel">Cancel</button></p>');
  $("#qaCancel").onclick = qaClose;
  async function loadSide() {
    const id = $("#qaDev").value;
    try {
      const [presets, baks] = await Promise.all([api("cc/config/presets?target=" + encodeURIComponent(id)), api("cc/config/backups?target=" + encodeURIComponent(id))]);
      $("#qaPre").innerHTML = '<option value="">(paste a snippet)</option>' + presets.map(p => '<option value="' + esc(p.id) + '">' + esc(p.title) + "</option>").join("");
      $("#qaBaks").innerHTML = baks.length ? "<h3>Snapshots</h3>" + baks.slice(0, 8).map(b => '<div class="cite">' + esc(b.time || b.id) + " · " + esc(b.id) + ' <button type="button" class="small ghost" data-bak="' + esc(b.id) + '">Rollback</button></div>').join("") : '<p class="cite">No backups yet for this device.</p>';
      $$("#qaBaks [data-bak]").forEach(b => { b.onclick = () => qaRollback(id, b.getAttribute("data-bak")); });
    } catch (e) { toast(e.message, 6000); }
  }
  $("#qaDev").onchange = loadSide;
  $("#qaPre").onchange = async () => {
    const pid = $("#qaPre").value;
    if (!pid) return;
    try {
      const p = await api("cc/config/preset?target=" + encodeURIComponent($("#qaDev").value) + "&id=" + encodeURIComponent(pid));
      $("#qaText").value = p.text;
    } catch (e) { toast(e.message, 6000); }
  };
  $("#qaPrev").onclick = async () => {
    const target = $("#qaDev").value, text = $("#qaText").value;
    try {
      const pv = await api("cc/config/preview", {target: target, text: text});
      qaConfigConfirm(pv, false);
    } catch (e) { toast(e.message, 7000); }
  };
  loadSide();
}
function qaConfigConfirm(pv, rollback) {
  panel("<h2>" + (rollback ? "Confirm rollback" : "Confirm config push") + "</h2><div class=\"verdict chg\">" + esc(pv.guest || pv.target) + " · " + esc(pv.target) + (rollback ? " · restore " + esc(pv.rollback_of) : "") + "</div>" +
    "<p class=\"cite\">" + (pv.kind === "file" ? "This text is stored as a snapshot. On pfSense and Debian it is uploaded as a file and not auto-committed." : "Native " + esc(pv.kind) + " lines are pushed on a live host. Mock mode only saves the snapshot.") + "</p>" +
    diffHtml(pv.diff) +
    '<p><button id="qaGo">' + (rollback ? "Rollback" : "Apply") + '</button> <button class="ghost" id="qaBack">Back</button></p>');
  $("#qaBack").onclick = qaConfig;
  $("#qaGo").onclick = async () => {
    try {
      const path = rollback ? "cc/config/rollback" : "cc/config/apply";
      const body = rollback ? {target: pv.target, backup: pv.rollback_of, token: pv.token} : {target: pv.target, text: pv.after, token: pv.token};
      const r = await api(path, body);
      const note = (r.remote && r.remote.note) || "";
      panel("<h2>" + (rollback ? "Rolled back" : "Applied") + "</h2><div class=\"verdict " + (r.remote && r.remote.ok ? "ok" : "chg") + "\">backup " + esc(r.backup) + "</div>" +
        (note ? "<pre>" + esc(note) + "</pre>" : "") + '<p class="cite">A new snapshot of the previous text is in the backup list. Rollback asks for its own diff before it restores anything.</p><p><button class="ghost" id="qaCancel">Close</button></p>');
      $("#qaCancel").onclick = qaClose;
      toast((rollback ? "Rolled back " : "Applied ") + r.target, 4000);
    } catch (e) { toast(e.message, 7000); }
  };
}
async function qaRollback(target, backup) {
  try {
    const pv = await api("cc/config/rollback/preview", {target: target, backup: backup});
    qaConfigConfirm(pv, true);
  } catch (e) { toast(e.message, 7000); }
}
window.qaOpen = qaOpen;
