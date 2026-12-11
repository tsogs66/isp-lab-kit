/* Network Builder login page (no inline script, so a strict CSP can be added). */
"use strict";
document.getElementById("f").onsubmit = async ev => {
  ev.preventDefault();
  const e = document.getElementById("e"), b = document.getElementById("b");
  e.classList.add("hidden"); b.disabled = true;
  try {
    const r = await fetch("/api/login", {method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({user: document.getElementById("u").value, password: document.getElementById("p").value})});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || ("HTTP " + r.status));
    const next = new URLSearchParams(location.search).get("next") || location.hash || "";
    location.href = "/" + (/^#[a-z]+$/.test(next) ? next : "");
  } catch (x) { e.textContent = x.message; e.classList.remove("hidden"); document.getElementById("p").value = ""; }
  b.disabled = false;
};
