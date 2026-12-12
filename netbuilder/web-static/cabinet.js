/* Realistic cabinet mockup: steel 12U racks, 24-port patch panels, brush strips,
   cables dressed in the side managers. ISP routers and end users stay outside. */
"use strict";

const CAB = {plan: null, view: "front"};
const UH = 36, DW = 48, EW = 440;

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
function unitTop(g, u, units) {
  return g.y + uY(u, units, 0);
}

function frontScene(p) {
  const rackA = p.racks[0], rackB = p.racks[1];
  const gA = {x: 220, y: 56}, gB = {x: 820, y: 56};
  const W = 1680, H = 56 + 12 * UH + 56;
  let s = svgOpen(W, H);
  s += defs();
  s += '<text class="cab-h" x="16" y="22">Front of the cabinet. Long cables stop at the patch panel. Short patch cords stay inside.</text>';
  s += ispShelf(p);
  s += rackFront(rackA, p, gA.x, gA.y);
  s += rackFront(rackB, p, gB.x, gB.y);
  s += userShelf(p);
  s += ispCables(p, gA);
  s += userCables(p, gA, gB);
  s += "</svg>";
  return s;
}

function defs() {
  return '<defs><linearGradient id="steel" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#5c6772"/><stop offset="1" stop-color="#2c333b"/></linearGradient>' +
    '<linearGradient id="bezel" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#314052"/><stop offset="1" stop-color="#161d27"/></linearGradient></defs>';
}

function cord(d, color, w) {
  const hi = Math.max(0.7, w * 0.28);
  return '<path d="' + d + '" fill="none" stroke="#07080a" stroke-width="' + (w + 2.6) + '" stroke-linecap="round" stroke-linejoin="round"/>' +
    '<path d="' + d + '" fill="none" stroke="' + color + '" stroke-width="' + w + '" stroke-linecap="round" stroke-linejoin="round"/>' +
    '<path d="' + d + '" fill="none" stroke="#ffffff" stroke-width="' + hi + '" stroke-linecap="round" stroke-linejoin="round" opacity="0.38"/>';
}

function boot(x, y, color) {
  return rect(x - 6, y - 5, 12, 10, color, "#111") + rect(x - 3, y - 2, 6, 4, "#111", "none");
}

function ontBox(i) {
  const x = 12, y = 86 + i * 70;
  return {x: x, y: y, w: 198, h: 62, lanX: x + 198, lanY: y + 42};
}

function ispCables(p, g) {
  const brush = unitTop(g, 1, 1) + 20;
  const panel = unitTop(g, 2, 1);
  const fw = unitTop(g, 4, 1) + 20;
  const ductX = g.x + DW + EW + 20;
  let s = "";
  p.isps.forEach((d, i) => {
    const b = ontBox(i);
    const lane = g.x + 12 + i * 4;
    const jack = jackAt(g, panel, i);
    const jx = jack.x + 7, jy = jack.y + 14;
    s += cord("M " + b.lanX + " " + b.lanY + " H " + lane + " V " + brush + " H " + jx + " V " + jy, d.color, 3.6);
    s += boot(b.lanX - 2, b.lanY, d.color);
    s += boot(jx, jy - 2, d.color);
    const portX = g.x + DW + EW - 20 - (4 - i) * 13;
    s += cord("M " + jx + " " + jack.y + " V " + (panel - 14) + " H " + ductX + " V " + fw + " H " + portX, d.color, 2.6);
    s += boot(portX, fw, d.color);
  });
  return s;
}

const USER_X = 1396;

function deskGear() {
  return {
    server: {x: USER_X, y: 72, w: 230, h: 36},
    ap1: {x: USER_X + 78, y: 122, w: 72, h: 28},
    ap2: {x: USER_X + 158, y: 122, w: 72, h: 28},
    sw: {x: USER_X, y: 168, w: 230, h: 44},
  };
}

function sgPort(k) {
  const sw = deskGear().sw;
  const xs = [16, 52, 114, 194, 214];
  return {x: sw.x + xs[k], y: sw.y + 28};
}

function homerunBox(n) {
  return {x: USER_X, y: 252 + n * 44, w: 230, h: 36};
}

function userCables(p, gA, gB) {
  const g = deskGear();
  const brush = unitTop(gB, 1, 1) + 20;
  const panel = unitTop(gB, 2, 1);
  const duct = gB.x + DW + EW + 22;
  let s = "";
  const p2 = sgPort(1), p3 = sgPort(2), p4 = sgPort(3), p1 = sgPort(0);
  s += cord("M " + p2.x + " " + (g.server.y + g.server.h) + " V " + p2.y, "#7ee7ff", 3);
  s += boot(p2.x, p2.y - 4, "#7ee7ff");
  s += cord("M " + (g.ap1.x + 36) + " " + (g.ap1.y + g.ap1.h) + " V " + p3.y, "#7ee7ff", 3);
  s += boot(p3.x, p3.y - 4, "#7ee7ff");
  s += cord("M " + (g.ap2.x + 36) + " " + (g.ap2.y + g.ap2.h) + " V " + p4.y, "#7ee7ff", 3);
  s += boot(p4.x, p4.y - 4, "#7ee7ff");
  const upJack = jackAt(gB, panel, 7);
  const uj = upJack.x + 7;
  s += cord("M " + p1.x + " " + (p1.y + 8) + " H " + duct + " V " + brush + " H " + uj + " V " + (upJack.y + 14), "#ffe14a", 3.4);
  s += boot(p1.x + 4, p1.y, "#ffe14a");
  s += boot(uj, upJack.y + 12, "#ffe14a");
  const runs = [
    {n: 0, port: 2, u: 4, slot: 0, color: "#e7f4ff"},
    {n: 1, port: 3, u: 4, slot: 1, color: "#d7e6f5"},
    {n: 2, port: 4, u: 5, slot: 0, color: "#c9f0d8"},
    {n: 3, port: 5, u: 6, slot: 0, color: "#f9caca"},
    {n: 4, port: 6, u: 4, slot: 2, color: "#ffd48a"},
  ];
  runs.forEach(r => {
    const box = homerunBox(r.n);
    const y1 = box.y + box.h / 2;
    const jack = jackAt(gB, panel, r.port);
    const jx = jack.x + 7;
    const lane = duct - r.n * 3;
    s += cord("M " + box.x + " " + y1 + " H " + lane + " V " + brush + " H " + jx + " V " + (jack.y + 14), r.color, 3);
    s += boot(box.x + 2, y1, r.color);
    s += boot(jx, jack.y + 12, r.color);
    const swY = unitTop(gB, r.u, 1) + 20;
    const portX = gB.x + DW + EW - 20 - r.slot * 14;
    s += cord("M " + jx + " " + jack.y + " V " + (panel - 14) + " H " + (gB.x + DW + EW + 16) + " V " + swY + " H " + portX, r.color, 2.4);
    s += boot(portX, swY, r.color);
  });
  const mtY = unitTop(gA, 10, 1) + 20;
  const mtX = gA.x + DW + EW - 20;
  const gapX = gA.x + DW + EW + 24;
  s += cord("M " + uj + " " + upJack.y + " V " + (panel - 14) + " H " + (gB.x + 16) + " V " + mtY + " H " + gapX + " H " + mtX, "#ffe14a", 2.6);
  s += boot(mtX, mtY, "#ffe14a");
  return s;
}

function jackAt(g, panelTop, i) {
  const jw = 15, gap = 2, x0 = g.x + DW + 78;
  return {x: x0 + i * (jw + gap), y: panelTop + 16};
}

function rackFront(rack, plan, x, y) {
  const H = 12 * UH;
  let s = "";
  s += rect(x, y - 18, DW + EW + DW, H + 36, "url(#steel)", "#111");
  s += rect(x + 6, y + H + 4, DW + EW + DW - 12, 10, "#1a1e24", "#111");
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
    : [null, null, "#e7f4ff", "#d7e6f5", "#c9f0d8", "#f9caca", "#ffd48a", "#ffe14a"];
  const jw = 15, gap = 2, x0 = x + 78;
  const jy = y + 16;
  for (let i = 0; i < 24; i++) {
    const jx = x0 + i * (jw + gap);
    const used = i < colors.length && colors[i];
    s += rect(jx, jy, jw, 14, used ? "#1a1d22" : "#8e939b", used ? colors[i] : "#5c6370");
    s += rect(jx + 4, jy + 3, 8, 7, used ? colors[i] : "#c5c8ce", "none");
  }
  return s;
}

function deviceFace(x, y, w, h, it) {
  const tall = it.units > 1;
  let s = rect(x + 2, y + 1, w - 4, h - 2, "url(#bezel)", "#8ea0b4");
  s += rect(x + 6, y + 4, 5, 5, "#c5ccd4", "#222");
  s += rect(x + w - 12, y + 4, 5, 5, "#c5ccd4", "#222");
  s += rect(x + 16, y + 6, 4, 4, "#3dffb0", "#0d3");
  s += '<text class="face-name" x="' + (x + 26) + '" y="' + (y + 14) + '">' + esc(it.name) + "</text>";
  for (let v = 0; v < 5; v++) s += rect(x + 14 + v * 5, y + (tall ? 28 : 20), 3, tall ? 22 : 8, "#0e141c", "none");
  const ports = it.name.indexOf("SW-A") === 0 || it.name.indexOf("SW-B") === 0 ? 16 : it.name.indexOf("OLT") === 0 ? 8 : 6;
  const px = x + w - 14 - ports * 13;
  const py = y + (tall ? 24 : 16);
  for (let i = 0; i < ports; i++) {
    const sfp = (it.name.indexOf("SW-A") === 0 || it.name.indexOf("SW-B") === 0) && i >= ports - 4;
    s += rect(px + i * 13, py, 11, 12, "#070b10", sfp ? "#e0b050" : "#c5d2e0");
    s += rect(px + i * 13 + 3, py + 3, 5, 6, sfp ? "#8a6a28" : "#1a2430", "none");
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

function ispShelf(p) {
  let s = '<text class="cab-lab" x="12" y="74">Outside the cabinet · Huawei HG8145X6-10</text>';
  p.isps.forEach((d, i) => {
    const b = ontBox(i);
    s += rect(b.x, b.y, b.w, b.h, "#f6f3ec", "#b7b1a4");
    s += rect(b.x, b.y, 5, b.h, d.color, d.color);
    s += '<text class="ont-lab" x="' + (b.x + 14) + '" y="' + (b.y + 16) + '">' + esc(d.name) + "</text>";
    s += '<text class="ont-model" x="' + (b.x + 14) + '" y="' + (b.y + 30) + '">HG8145X6-10</text>';
    s += rect(b.x + 14, b.y + 38, 12, 14, "#111", "#ffe14a");
    s += '<text class="ont-model" x="' + (b.x + 30) + '" y="' + (b.y + 49) + '">PON</text>';
    for (let k = 0; k < 4; k++) {
      const px = b.x + b.w - 16 - (3 - k) * 15;
      const live = k === 3;
      s += rect(px, b.y + 34, 12, 16, "#161616", live ? d.color : "#6d6d6d");
      s += rect(px + 3, b.y + 37, 6, 9, live ? d.color : "#2a2a2a", "none");
    }
  });
  return s;
}

function userShelf(p) {
  const g = deskGear();
  let s = '<text class="cab-lab" x="' + USER_X + '" y="66">Outside · wifi5 desk and end users</text>';
  s += gear(g.server, p.ends[7].name, "one cable, into SG105E P2", "#162033");
  s += gear(g.ap1, p.ends[0].name, "SG105E P3", "#162033");
  s += gear(g.ap2, p.ends[1].name, "SG105E P4", "#162033");
  s += rect(g.sw.x, g.sw.y, g.sw.w, g.sw.h, "#e8eaee", "#8b919a");
  s += '<text class="ont-lab" x="' + (g.sw.x + 8) + '" y="' + (g.sw.y + 13) + '">' + esc(p.ends[8].name) + "  P1 uplink</text>";
  for (let k = 0; k < 5; k++) {
    const pt = sgPort(k);
    const live = k < 4;
    const col = k === 0 ? "#ffe14a" : "#7ee7ff";
    s += rect(pt.x - 7, pt.y - 6, 14, 12, "#1a1a1a", live ? col : "#8a8a8a");
  }
  const names = [p.ends[2], p.ends[3], p.ends[4], p.ends[5], p.ends[6]];
  names.forEach((d, n) => {
    const b = homerunBox(n);
    s += gear(b, d.name, "PP-USER " + d.panel, "#162033");
    s += rect(b.x + 4, b.y + 12, 10, 12, "#0e141c", "#7ee7ff");
  });
  return s;
}

function gear(b, name, role, fill) {
  return rect(b.x, b.y, b.w, b.h, fill, "#3d5168") +
    '<text class="face-name" x="' + (b.x + 18) + '" y="' + (b.y + 15) + '">' + esc(name) + "</text>" +
    '<text class="face-role" x="' + (b.x + 18) + '" y="' + (b.y + b.h - 6) + '">' + esc(role) + "</text>";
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
