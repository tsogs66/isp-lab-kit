/* Realistic cabinet mockup: steel 12U racks, 24-port patch panels, brush strips,
   cables dressed in the side managers. ISP routers and end users stay outside. */
"use strict";

const CAB = {plan: null, view: "front"};
const UH = 36;

async function renderCabinet() {
  const host = $("#cabinetView");
  if (!host) return;
  if (!CAB.plan) {
    try { CAB.plan = await api("cabinet"); }
    catch (e) { host.innerHTML = '<div class="verdict bad">' + esc(e.message) + "</div>"; return; }
  }
  host.innerHTML =
    '<div class="cab-bar">' +
    '<button type="button" class="small" data-view="front">Front</button>' +
    '<button type="button" class="small" data-view="rear">Rear</button>' +
    '<button type="button" class="small" data-view="left">Left manager</button>' +
    '<button type="button" class="small" data-view="right">Right manager</button>' +
    '<span class="cite">U1 is the bottom. Long runs end on the patch panel. Short cords stay inside the rack.</span></div>' +
    '<div class="cab-scroll"><div id="cabDraw"></div></div>' +
    '<div class="cab-plan" id="cabPlan"></div>';
  drawCabView();
  $("#cabPlan").innerHTML = sideHtml(CAB.plan);
  host.querySelectorAll("[data-view]").forEach(b => b.onclick = () => { CAB.view = b.dataset.view; drawCabView(); markView(); });
  host.querySelectorAll("[data-lesson]").forEach(b => b.onclick = () => openTutorial(b.dataset.lesson));
  markView();
}

function markView() {
  document.querySelectorAll("#cabinetView [data-view]").forEach(b => b.classList.toggle("on", b.dataset.view === CAB.view));
}

function drawCabView() {
  const el = $("#cabDraw");
  if (!el) return;
  const p = CAB.plan;
  if (CAB.view === "front") el.innerHTML = frontScene(p);
  else if (CAB.view === "rear") el.innerHTML = rearScene(p);
  else el.innerHTML = ductScene(p, CAB.view === "left" ? "left" : "right");
}

function uY(u, units, top) {
  return top + (12 - (u + units - 1)) * UH;
}

function frontScene(p) {
  const rackA = p.racks[0], rackB = p.racks[1];
  const rw = 620, gap = 70, ox = 16, oy = 48;
  const W = ox + 210 + rw + gap + rw + 230;
  const H = oy + 12 * UH + 70;
  let s = svgOpen(W, H);
  s += '<text class="cab-h" x="16" y="22">Cabinet — front. Outside gear is not racked.</text>';
  s += ispShelf(p, 16, oy + 80);
  s += rackFront(rackA, p, 230, oy);
  s += rackFront(rackB, p, 230 + rw + gap, oy);
  s += userShelf(p, 230 + rw + gap + rw + 16, oy + 70);
  s += "</svg>";
  return s;
}

function rackFront(rack, plan, x, y) {
  const DW = 52, EW = 500, H = 12 * UH;
  let s = "";
  s += rect(x, y - 18, DW + EW + DW, H + 28, "#2a3038", "#111");
  s += '<text class="cab-lab" x="' + (x + 8) + '" y="' + (y - 4) + '">' + esc(rack.title) + "</text>";
  s += rail(x + DW - 10, y, H);
  s += rail(x + DW + EW, y, H);
  s += ductStrip(x + 4, y, DW - 8, H, plan.cables.filter(c => c.rack === rack.id && c.duct === "left"), "L");
  s += ductStrip(x + DW + EW + 4, y, DW - 8, H, plan.cables.filter(c => c.rack === rack.id && c.duct === "right"), "R");
  rack.items.forEach(it => {
    const iy = y + uY(it.u, it.units, 0);
    const ih = it.units * UH - 2;
    const ix = x + DW;
    if (it.kind === "brush") s += brush(ix, iy, EW, ih, it);
    else if (it.kind === "patch") s += patchPanel(ix, iy, EW, ih, it, rack.id);
    else s += deviceFace(ix, iy, EW, ih, it);
    s += '<text class="u-mark" x="' + (x + DW - 4) + '" y="' + (iy + 11) + '" text-anchor="end">' + it.u + "</text>";
  });
  return s;
}

function brush(x, y, w, h, it) {
  let s = rect(x + 2, y + 1, w - 4, h - 2, "#1c1f24", "#3a414a");
  s += '<text class="face-name" x="' + (x + 8) + '" y="' + (y + h / 2 + 3) + '">' + esc(it.name) + "</text>";
  for (let i = 0; i < 46; i++) {
    const bx = x + 78 + i * ((w - 100) / 46);
    s += '<line x1="' + bx + '" y1="' + (y + 3) + '" x2="' + (bx + 2) + '" y2="' + (y + h - 4) + '" stroke="#6b7280" stroke-width="1.2"/>';
  }
  return s;
}

function patchPanel(x, y, w, h, it, rackId) {
  let s = rect(x + 2, y + 1, w - 4, h - 2, "#d5d8de", "#8b9098");
  s += '<text class="face-name dark" x="' + (x + 8) + '" y="' + (y + 12) + '">' + esc(it.name) + " · 24</text>";
  const colors = rackId === "A"
    ? ["#3d8bfd", "#ff8a3d", "#3dffb0", "#c084fc", "#ff5d6c", "#3d8bfd", "#ff8a3d", "#3dffb0", "#c084fc", "#ff5d6c"]
    : ["#7ee7ff", "#7ee7ff", "#e7f4ff", "#e7f4ff", "#c9f0d8", "#f9caca", "#ffd48a", "#ffd48a", "#ffe14a"];
  const jw = 16, gap = 3, x0 = x + 8;
  const jy = y + 16;
  for (let i = 0; i < 24; i++) {
    const jx = x0 + i * (jw + gap);
    const used = i < colors.length;
    s += rect(jx, jy, jw, 14, used ? "#1a1d22" : "#8e939b", used ? colors[i] : "#5c6370");
    s += rect(jx + 4, jy + 3, 8, 7, used ? colors[i] : "#c5c8ce", "none");
  }
  return s;
}

function deviceFace(x, y, w, h, it) {
  const tall = it.units > 1;
  let s = rect(x + 2, y + 1, w - 4, h - 2, "#141c28", "#6a7c90");
  s += '<text class="face-name" x="' + (x + 8) + '" y="' + (y + 14) + '">' + esc(it.name) + "</text>";
  const ports = it.name.indexOf("SW-A") === 0 || it.name.indexOf("SW-B") === 0 ? 16 : it.name.indexOf("OLT") === 0 ? 8 : 6;
  const px = x + w - 12 - ports * 13;
  const py = y + (tall ? 22 : 16);
  for (let i = 0; i < ports; i++) {
    const sfp = (it.name.indexOf("SW-A") === 0 || it.name.indexOf("SW-B") === 0) && i >= ports - 4;
    s += rect(px + i * 13, py, 10, 8, "#0c1218", sfp ? "#e0b050" : "#9eb0c4");
  }
  return s;
}

function rail(x, y, h) {
  let s = rect(x, y, 10, h, "#4a5562", "#1b2026");
  for (let i = 0; i < 12; i++) s += rect(x + 2, y + i * UH + 8, 6, 8, "#1b2026", "#111");
  return s;
}

function ductStrip(x, y, w, h, cables, tag) {
  let s = rect(x, y, w, h, "#12171c", "#2c3540");
  s += '<text class="duct-tag" x="' + (x + 4) + '" y="' + (y + 12) + '">' + tag + "</text>";
  const n = Math.max(cables.length, 1);
  cables.forEach((c, i) => {
    const cy = y + 22 + i * Math.min(28, (h - 30) / n);
    s += '<line x1="' + (x + 6) + '" y1="' + cy + '" x2="' + (x + w - 6) + '" y2="' + cy + '" stroke="' + c.color + '" stroke-width="4" stroke-linecap="round"/>';
  });
  for (let b = 0; b < 4; b++) {
    const by = y + 40 + b * (h / 5);
    s += '<line x1="' + (x + 2) + '" y1="' + by + '" x2="' + (x + w - 2) + '" y2="' + by + '" stroke="#c9a227" stroke-width="2"/>';
  }
  return s;
}

function ispShelf(p, x, y) {
  let s = '<text class="cab-lab" x="' + x + '" y="' + y + '">Outside the cabinet</text>';
  s += '<text class="cab-lab" x="' + x + '" y="' + (y + 14) + '">Huawei HG8145X6-10</text>';
  p.isps.forEach((d, i) => {
    const oy = y + 24 + i * 62;
    s += rect(x, oy, 190, 56, "#f4f1ea", "#c8c2b4");
    s += rect(x + 8, oy + 22, 16, 9, "#111", "#ffe14a");
    s += '<text class="ont-lab" x="' + (x + 8) + '" y="' + (oy + 16) + '">PON</text>';
    for (let k = 0; k < 4; k++) s += rect(x + 32 + k * 14, oy + 36, 11, 9, "#222", d.color);
    s += '<text class="ont-lab" x="' + (x + 96) + '" y="' + (oy + 16) + '">' + esc(d.name) + "</text>";
    s += '<text class="ont-model" x="' + (x + 96) + '" y="' + (oy + 30) + '">HG8145X6-10</text>';
    s += '<text class="ont-lab" x="' + (x + 96) + '" y="' + (oy + 46) + '">PP-WAN ' + d.panel + "</text>";
  });
  return s;
}

function userShelf(p, x, y) {
  let s = '<text class="cab-lab" x="' + x + '" y="' + y + '">Outside · end users</text>';
  p.ends.forEach((d, i) => {
    const oy = y + 16 + i * 28;
    s += rect(x, oy, 200, 24, "#162033", "#3df0ff");
    s += '<text class="face-name" x="' + (x + 6) + '" y="' + (oy + 16) + '">' + esc(d.name) + "</text>";
    s += '<text class="face-role" x="' + (x + 194) + '" y="' + (oy + 16) + '" text-anchor="end">PP-USER ' + d.panel + "</text>";
  });
  return s;
}

function rearScene(p) {
  const rw = 620, gap = 70, ox = 16, oy = 36;
  const W = ox + rw + gap + rw + 40;
  const H = oy + 12 * UH + 40;
  let s = svgOpen(W, H);
  s += '<text class="cab-h" x="16" y="22">Rear. Power on the left of each unit. SYNC stays on the rear, between the two firewalls.</text>';
  p.racks.forEach((rack, i) => { s += rackRear(rack, ox + i * (rw + gap), oy); });
  s += "</svg>";
  return s;
}

function rackRear(rack, x, y) {
  const DW = 52, EW = 500, H = 12 * UH;
  let s = rect(x, y - 18, DW + EW + DW, H + 28, "#1a1e24", "#111");
  s += '<text class="cab-lab" x="' + (x + 8) + '" y="' + (y - 4) + '">' + esc(rack.title) + " · rear</text>";
  s += rect(x + 8, y, 28, H, "#2a2418", "#6b5420");
  rack.items.forEach(it => {
    if (it.kind !== "device") return;
    const iy = y + uY(it.u, it.units, 0);
    const ih = it.units * UH - 2;
    s += rect(x + DW, iy, EW, ih, "#12161c", "#3a4450");
    s += '<text class="face-name" x="' + (x + DW + 10) + '" y="' + (iy + ih / 2 + 4) + '">' + esc(it.name) + " rear</text>";
    s += rect(x + DW + EW - 36, iy + 6, 22, Math.max(10, ih - 12), "#111", "#e7c27a");
    s += '<line x1="' + (x + 22) + '" y1="' + (iy + ih / 2) + '" x2="' + (x + DW + EW - 14) + '" y2="' + (iy + ih / 2) + '" stroke="#111" stroke-width="3"/>';
  });
  const main = rack.items.find(it => it.name === "pfSense MAIN");
  const bkp = rack.items.find(it => it.name === "pfSense BACKUP");
  if (main && bkp) {
    const y1 = y + uY(main.u, 1, 0) + UH / 2;
    const y2 = y + uY(bkp.u, 1, 0) + UH / 2;
    s += '<path d="M ' + (x + DW + 80) + " " + y1 + " C " + (x + DW + 140) + " " + y1 + ", " + (x + DW + 140) + " " + y2 + ", " + (x + DW + 80) + " " + y2 + '" fill="none" stroke="#9ad7ff" stroke-width="4"/>';
    s += '<text class="face-role" x="' + (x + DW + 150) + '" y="' + ((y1 + y2) / 2) + '">SYNC pair, rear only</text>';
  }
  return s;
}

function ductScene(p, side) {
  const W = 980, H = 520;
  let s = svgOpen(W, H);
  s += '<text class="cab-h" x="16" y="22">' + (side === "left" ? "Left vertical manager" : "Right vertical manager") + ". Velcro every 4U. Labels face the aisle.</text>";
  p.racks.forEach((rack, i) => {
    const x = 30 + i * 470;
    s += '<text class="cab-lab" x="' + x + '" y="48">' + esc(rack.title) + "</text>";
    s += rect(x, 60, 420, 430, "#10161c", "#2c3540");
    const mine = p.cables.filter(c => c.rack === rack.id && c.duct === side);
    if (!mine.length) s += '<text class="face-role" x="' + (x + 16) + '" y="90">No bundle in this duct.</text>';
    mine.forEach((c, n) => {
      const y = 80 + n * 36;
      s += '<line x1="' + (x + 16) + '" y1="' + (y + 8) + '" x2="' + (x + 280) + '" y2="' + (y + 8) + '" stroke="' + c.color + '" stroke-width="8" stroke-linecap="round"/>';
      s += '<text class="face-name" x="' + (x + 16) + '" y="' + (y + 24) + '">' + esc(c.name) + "</text>";
      s += '<text class="face-role" x="' + (x + 300) + '" y="' + (y + 14) + '">' + esc(c.frm) + " → " + esc(c.to) + "</text>";
    });
    for (let b = 0; b < 5; b++) s += '<line x1="' + (x + 8) + '" y1="' + (100 + b * 70) + '" x2="' + (x + 300) + '" y2="' + (100 + b * 70) + '" stroke="#c9a227" stroke-width="3"/>';
  });
  s += "</svg>";
  return s;
}

function svgOpen(w, h) {
  return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' + w + " " + h + '" width="' + w + '" height="' + h + '" class="cab-svg">';
}
function rect(x, y, w, h, fill, stroke) {
  return '<rect x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '" rx="2" fill="' + fill + '" stroke="' + stroke + '" stroke-width="1"/>';
}

function sideHtml(p) {
  let h = p.outside.map(group => outsideCard(group)).join("");
  h += "<h3>Cable plan</h3><p class=\"cite\">" + esc(p.note) + "</p>";
  h += p.lessons.map(l => "<p><b>" + esc(l.term) + ".</b> " + esc(l.text) + "</p>").join("");
  return h;
}

function outsideCard(group) {
  return '<div class="out-card"><h3>' + esc(group.title) + "</h3><p>" + esc(group.note) + "</p>" +
    '<p><button type="button" class="small" data-lesson="' + (group.id === "isp" ? "isp-ont" : "end-user") + '">Lab and physical steps</button></p></div>';
}

function openTutorial(id) {
  const t = (CAB.plan.tutorials || []).find(x => x.id === id);
  if (!t) return;
  panel("<h2>" + esc(t.title) + "</h2><h3>Lab mode</h3><ul>" + t.lab.map(s => "<li>" + esc(s) + "</li>").join("") +
    "</ul><h3>Physical mode</h3><ul>" + t.physical.map(s => "<li>" + esc(s) + "</li>").join("") + "</ul>");
}

window.renderCabinet = renderCabinet;
