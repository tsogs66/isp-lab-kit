/* Cabinet on the Cables page: two 12U racks you can turn. ISP routers and end users stay outside. */
"use strict";

const CAB = {plan: null, yaw: 28};

async function renderCabinet() {
  const host = $("#cabinetView");
  if (!host) return;
  if (!CAB.plan) {
    try { CAB.plan = await api("cabinet"); }
    catch (e) { host.innerHTML = '<div class="verdict bad">' + esc(e.message) + "</div>"; return; }
  }
  const p = CAB.plan;
  host.innerHTML =
    '<div class="cab-stage"><div class="cab-tools">' +
    '<button type="button" class="small" data-yaw="0">Front</button>' +
    '<button type="button" class="small" data-yaw="180">Rear</button>' +
    '<button type="button" class="small" data-yaw="90">Left duct</button>' +
    '<button type="button" class="small" data-yaw="-90">Right duct</button>' +
    '<input id="cabYaw" type="range" min="0" max="360" value="' + ((CAB.yaw % 360) + 360) % 360 + '">' +
    '<span class="cite" id="cabAng"></span></div>' +
    '<div class="cab-scene" id="cabScene"></div></div>' +
    '<div class="cab-plan" id="cabPlan"></div>';
  const scene = $("#cabScene");
  p.racks.forEach(r => scene.appendChild(rackBox(r, p)));
  $("#cabPlan").innerHTML = p.outside.map(group => outsideCard(group)).join("") + planHtml(p);
  host.querySelectorAll("[data-yaw]").forEach(b => b.onclick = () => setYaw(Number(b.dataset.yaw)));
  $("#cabYaw").oninput = e => setYaw(Number(e.target.value));
  host.querySelectorAll("[data-lesson]").forEach(b => b.onclick = () => openTutorial(b.dataset.lesson));
  setYaw(CAB.yaw);
}

function setYaw(deg) {
  CAB.yaw = deg;
  document.querySelectorAll(".rack-box").forEach(el => { el.style.transform = "rotateY(" + deg + "deg)"; });
  const ang = $("#cabAng"), slider = $("#cabYaw");
  if (ang) ang.textContent = ((deg % 360) + 360) % 360 + "°";
  if (slider) slider.value = String(((deg % 360) + 360) % 360);
}

function rackBox(rack, plan) {
  const box = document.createElement("div");
  box.className = "rack-box";
  const cables = plan.cables.filter(c => c.rack === rack.id);
  box.innerHTML =
    face(rack, "front", false) +
    face(rack, "back", true) +
    duct(rack, "left", cables) +
    duct(rack, "right", cables);
  return box;
}

function face(rack, side, rear) {
  const UH = 42;
  let slots = "";
  rack.items.forEach(it => {
    const bottom = (it.u - 1) * UH;
    const h = it.units * UH - 1;
    const ports = it.kind === "patch" ? '<span class="ports24">' + Array(24).fill("<i></i>").join("") + "</span>" : "";
    slots += '<div class="u-slot kind-' + it.kind + '" style="bottom:' + bottom + "px;height:" + h + 'px" title="' + esc(it.note) + '">' +
      '<i class="u-num">' + it.u + "</i><b>" + esc(it.name) + "</b><span>" + esc(rear ? "rear" : it.role) + "</span>" + ports + "</div>";
  });
  return '<div class="rack-face ' + side + '"><div class="rack-rail l"></div><div class="rack-rail r"></div>' +
    '<div class="rack-title">' + esc(rack.title) + (rear ? " · rear" : " · front") + "</div>" + slots + "</div>";
}

function duct(rack, side, cables) {
  const mine = cables.filter(c => c.duct === side);
  const html = mine.map(c => '<div class="strand" style="background:' + c.color + '" title="' + esc(c.name + " — " + c.note) + '"></div><div>' + esc(c.name) + "</div>").join("");
  return '<div class="rack-face ' + side + '"><div class="duct"><b>' + (side === "left" ? "Left manager" : "Right manager") + "</b>" +
    (html || '<p class="cite">No bundle in this duct.</p>') + "</div></div>";
}

function outsideCard(group) {
  if (group.id === "isp") {
    const onts = group.devices.map(d =>
      '<div class="ont" style="border-color:' + d.color + '"><div class="pon" title="PON fiber"></div><b>' + esc(d.name) + "</b>" +
      '<div class="cite">' + esc(d.model) + "</div><div class=\"lans\"><i></i><i></i><i></i><i></i></div>" +
      '<div class="cite">PP-WAN ' + d.panel + "</div></div>").join("");
    return '<div class="out-card"><h3>' + esc(group.title) + "</h3><p>" + esc(group.note) + "</p>" + onts +
      '<p><button type="button" class="small" data-lesson="isp-ont">Lab and physical steps</button></p></div>';
  }
  const rows = group.devices.map(d => "<li><b>" + esc(d.name) + "</b> <span class=\"cite\">PP-USER " + d.panel + " · " + esc(d.note) + "</span></li>").join("");
  return '<div class="out-card"><h3>' + esc(group.title) + "</h3><p>" + esc(group.note) + "</p><ul>" + rows + "</ul>" +
    '<p><button type="button" class="small" data-lesson="end-user">Lab and physical steps</button></p></div>';
}

function planHtml(p) {
  let h = "<h3>Cable plan</h3><p class=\"cite\">" + esc(p.note) + "</p>";
  h += "<h3>Terms</h3>" + p.lessons.map(l => "<p><b>" + esc(l.term) + ".</b> " + esc(l.text) + "</p>").join("");
  h += "<h3>Dressed cables</h3><table><tr><th>Cable</th><th>Duct</th><th>Path</th></tr>" +
    p.cables.map(c => "<tr><td>" + esc(c.name) + "</td><td>" + esc(c.duct) + "</td><td>" + esc(c.frm) + " → " + esc(c.to) + "</td></tr>").join("") +
    "</table>";
  return h;
}

function openTutorial(id) {
  const t = (CAB.plan.tutorials || []).find(x => x.id === id);
  if (!t) return;
  panel("<h2>" + esc(t.title) + "</h2><h3>Lab mode</h3><ul>" + t.lab.map(s => "<li>" + esc(s) + "</li>").join("") +
    "</ul><h3>Physical mode</h3><ul>" + t.physical.map(s => "<li>" + esc(s) + "</li>").join("") + "</ul>");
}

window.renderCabinet = renderCabinet;
