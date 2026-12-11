/* Virtual Office. Crisp canvas pixel art, no external images and no CDN.
   The room plan, VLANs and corridor routes come from GET /api/office. */
"use strict";
(function () {
  const FONT = {
    A: ["010", "101", "111", "101", "101"], B: ["110", "101", "110", "101", "110"],
    C: ["011", "100", "100", "100", "011"], D: ["110", "101", "101", "101", "110"],
    E: ["111", "100", "110", "100", "111"], F: ["111", "100", "110", "100", "100"],
    G: ["011", "100", "101", "101", "011"], H: ["101", "101", "111", "101", "101"],
    I: ["111", "010", "010", "010", "111"], J: ["001", "001", "001", "101", "010"],
    K: ["101", "110", "100", "110", "101"], L: ["100", "100", "100", "100", "111"],
    M: ["101", "111", "111", "101", "101"], N: ["110", "101", "101", "101", "101"],
    O: ["010", "101", "101", "101", "010"], P: ["110", "101", "110", "100", "100"],
    Q: ["010", "101", "101", "011", "001"], R: ["110", "101", "110", "101", "101"],
    S: ["011", "100", "010", "001", "110"], T: ["111", "010", "010", "010", "010"],
    U: ["101", "101", "101", "101", "010"], V: ["101", "101", "101", "010", "010"],
    W: ["101", "101", "111", "111", "101"], X: ["101", "101", "010", "101", "101"],
    Y: ["101", "101", "010", "010", "010"], Z: ["111", "001", "010", "100", "111"],
    "0": ["111", "101", "101", "101", "111"], "1": ["010", "110", "010", "010", "111"],
    "2": ["111", "001", "111", "100", "111"], "3": ["111", "001", "111", "001", "111"],
    "4": ["101", "101", "111", "001", "001"], "5": ["111", "100", "111", "001", "111"],
    "6": ["111", "100", "111", "101", "111"], "7": ["111", "001", "001", "001", "001"],
    "8": ["111", "101", "111", "101", "111"], "9": ["111", "101", "111", "001", "111"],
    "-": ["000", "000", "111", "000", "000"], " ": ["000", "000", "000", "000", "000"]
  };

  const OFF = {
    data: null, room: null, user: null, playing: !REDUCE, frame: 0,
    cam: {scale: 1, x: 0, y: 0}, raf: 0, bound: false, active: false, userZoom: false,
    hits: [], focus: null, ptr: null
  };

  function hash(x, y) {
    let n = (Math.imul(x | 0, 374761393) + Math.imul(y | 0, 668265263)) | 0;
    n = Math.imul(n ^ (n >>> 13), 1274126177);
    return (n ^ (n >>> 16)) >>> 0;
  }
  function rect(ctx, x, y, w, h, color) {
    ctx.fillStyle = color;
    ctx.fillRect(x | 0, y | 0, w | 0, h | 0);
  }
  function text(ctx, str, x, y, color, scale) {
    const s = scale || 1;
    let cx = x | 0;
    const up = String(str || "").toUpperCase();
    for (let i = 0; i < up.length; i++) {
      const g = FONT[up[i]];
      if (g) {
        for (let row = 0; row < g.length; row++) {
          for (let col = 0; col < g[row].length; col++) {
            if (g[row][col] === "1") rect(ctx, cx + col * s, y + row * s, s, s, color);
          }
        }
      }
      cx += 3 * s + s;
    }
  }
  function textWidth(str, scale) {
    const s = scale || 1;
    return String(str || "").length * (3 * s + s);
  }
  function roomBy(id) {
    return OFF.data.rooms.find(r => r.id === id);
  }
  function tile() { return OFF.data.geometry.tile; }
  function stateOf(room) {
    if (!OFF.room) return "idle";
    if (room.id === OFF.room) return "selected";
    const src = roomBy(OFF.room);
    return src && src.reaches.indexOf(room.id) >= 0 ? "open" : "blocked";
  }

  function woodTile(ctx, x, y, T, kind) {
    const pals = {
      piso: ["#e7d29a", "#d7bc78", "#c9a85e"],
      home: ["#d9a56e", "#c48d56", "#e2b888"],
      lab: ["#d2c09a", "#c0aa7e", "#b89a68"],
      admin: ["#d2ae74", "#c09558", "#e4c48e"],
      wood: ["#c9a56c", "#b68d54", "#dfc08a"],
      iot: ["#8b9084", "#7a8074", "#6c7268"]
    };
    const pal = pals[kind] || pals.wood;
    if (kind === "piso") {
      rect(ctx, x, y, T, T, pal[0]);
      rect(ctx, x, y, T, 1, pal[2]);
      rect(ctx, x, y, 1, T, pal[2]);
      if (hash(x, y) % 8 === 0) rect(ctx, x + 4, y + 4, 2, 2, "#f3e2b0");
      return;
    }
    if (kind === "iot") {
      rect(ctx, x, y, T, T, pal[0]);
      rect(ctx, x, y + T - 1, T, 1, pal[2]);
      rect(ctx, x + T - 1, y, 1, T, pal[2]);
      return;
    }
    rect(ctx, x, y, T, T, pal[0]);
    const seam = (Math.floor(y / 8) + Math.floor(x / 32)) % 2;
    rect(ctx, x, y + (seam ? 0 : 8), T, 1, pal[1]);
    if (Math.floor(x / T) % 2 === 0) rect(ctx, x, y, 1, T, "rgba(80,50,20,0.28)");
    if (hash(x, y) % 17 === 0) rect(ctx, x + 3, y + 3, 2, 1, pal[2]);
  }
  function raisedTile(ctx, x, y, T, kind) {
    const server = kind === "server";
    rect(ctx, x, y, T, T, server ? "#3a4654" : "#3d5248");
    rect(ctx, x, y, T, 1, server ? "#2a3340" : "#2a3c34");
    rect(ctx, x, y, 1, T, server ? "#2a3340" : "#2a3c34");
    if (hash(x >> 4, y >> 4) % 6 === 0) rect(ctx, x + 2, y + 2, T - 4, T - 4, server ? "#516474" : "#547564");
  }
  function marbleTile(ctx, x, y, T) {
    rect(ctx, x, y, T, T, "#1b202a");
    rect(ctx, x, y, T, 1, "#12161e");
    rect(ctx, x, y, 1, T, "#12161e");
    const h = hash(x >> 4, y >> 4);
    if (h % 5 === 0) rect(ctx, x + 2, y + (h % 8), 11, 1, "#3a4456");
    if (h % 7 === 0) rect(ctx, x + (h % 6), y + 3, 1, 9, "#323c4e");
  }
  function wallTile(ctx, x, y, T) {
    rect(ctx, x, y, T, T, "#e6d8c4");
    rect(ctx, x, y, T, 2, "#f7f1e6");
    rect(ctx, x, y + T - 4, T, 4, "#5e4636");
    rect(ctx, x, y + T - 6, T, 2, "#cbb89e");
  }
  function doorOpen(ctx, x, y, T) {
    marbleTile(ctx, x, y, T);
    rect(ctx, x, y + T - 3, T, 3, "#8d6844");
    rect(ctx, x, y, 2, T, "#f4ecdf");
    rect(ctx, x + T - 2, y, 2, T, "#6a5040");
  }
  function doorShut(ctx, x, y, T, frame) {
    rect(ctx, x, y, T, T, "#6a4630");
    rect(ctx, x + 2, y + 2, T - 4, T - 5, "#8b5e3c");
    rect(ctx, x + T - 6, y + 7, 2, 2, "#e6c56a");
    if (((frame >> 4) + x) % 8 === 0) rect(ctx, x + 4, y + 4, 2, 2, "#ff5d6c");
  }

  function drawRack(ctx, px, py, label, frame, i) {
    rect(ctx, px, py, 32, 32, "#121820");
    rect(ctx, px, py, 32, 2, "#314050");
    rect(ctx, px, py + 30, 32, 2, "#0a0e14");
    for (let row = 0; row < 4; row++) {
      const y = py + 3 + row * 6;
      rect(ctx, px + 2, y, 28, 5, "#1b2430");
      for (let c = 0; c < 4; c++) {
        const blink = ((frame >> 3) + row * 2 + c * 3 + i) % 9 === 0;
        const amber = ((frame >> 4) + c + i + row) % 13 === 0;
        rect(ctx, px + 4 + c * 6, y + 1, 3, 2, blink ? "#24180c" : amber ? "#ffb020" : "#3dff6a");
      }
    }
    text(ctx, String(label || "").replace("-", ""), px + 2, py + 26, "#9eb0c0", 1);
  }
  function drawPlant(ctx, px, py) {
    rect(ctx, px + 4, py + 9, 8, 6, "#c4784a");
    rect(ctx, px + 5, py + 8, 6, 2, "#a8643c");
    rect(ctx, px + 2, py + 4, 5, 5, "#1c7436");
    rect(ctx, px + 8, py + 2, 6, 6, "#2e9a48");
    rect(ctx, px + 5, py + 5, 4, 4, "#145c2c");
    rect(ctx, px + 7, py + 1, 2, 3, "#49c86a");
  }
  function drawScreen(ctx, px, py, frame) {
    rect(ctx, px, py, 32, 24, "#161b22");
    rect(ctx, px + 2, py + 2, 28, 16, "#0c3340");
    const shift = (frame >> 3) % 14;
    rect(ctx, px + 4, py + 5, 6 + shift, 2, "#3ecfff");
    rect(ctx, px + 4, py + 9, 18, 2, "#1f8f62");
    rect(ctx, px + 4, py + 13, 8, 2, "#ffd15a");
    rect(ctx, px + 12, py + 20, 8, 3, "#2a3138");
  }
  function drawCooler(ctx, px, py) {
    rect(ctx, px + 3, py + 1, 10, 14, "#d5e2ea");
    rect(ctx, px + 4, py + 3, 8, 6, "#8fd0ea");
    rect(ctx, px + 6, py + 11, 4, 3, "#8aa0aa");
    rect(ctx, px + 2, py + 14, 12, 2, "#5c6a72");
  }
  function drawDome(ctx, px, py, frame) {
    rect(ctx, px + 3, py + 1, 10, 3, "#d8dce0");
    rect(ctx, px + 4, py + 4, 8, 5, "#22282e");
    rect(ctx, px + 7, py + 5, 2, 2, ((frame >> 4) & 1) ? "#ff4d5e" : "#7a3038");
  }
  function drawDesk(ctx, px, py, screen, frame) {
    rect(ctx, px + 4, py + 30, 40, 6, "rgba(0,0,0,0.28)");
    rect(ctx, px + 5, py + 16, 38, 14, "#7a5230");
    rect(ctx, px + 5, py + 16, 38, 2, "#e0bc8a");
    rect(ctx, px + 7, py + 19, 34, 8, "#684428");
    rect(ctx, px + 14, py + 1, 20, 16, "#171c22");
    rect(ctx, px + 16, py + 3, 16, 11, screen || "#3ecfff");
    const scan = (frame >> 2) % 9;
    rect(ctx, px + 16, py + 4 + scan, 16, 1, "rgba(255,255,255,0.45)");
    rect(ctx, px + 22, py + 17, 4, 3, "#12161c");
    rect(ctx, px + 12, py + 22, 18, 3, "#2c333c");
  }
  function drawPerson(ctx, x, y, user, frame) {
    const bob = (frame >> 5) & 1;
    const typ = (frame >> 3) & 1;
    const Y = y + bob;
    rect(ctx, x + 1, Y + 15, 12, 3, "rgba(0,0,0,0.35)");
    rect(ctx, x + 2, Y + 9, 10, 6, user.shirt || "#3d6fbf");
    rect(ctx, x + 2, Y + 14, 4, 3, "#243044");
    rect(ctx, x + 8, Y + 14, 4, 3, "#243044");
    rect(ctx, x + 3, Y + 2, 8, 7, user.skin || "#f0c7a0");
    rect(ctx, x + 3, Y, 8, 3, user.hair || "#241c16");
    rect(ctx, x + 5, Y + 5, 1, 1, "#1a120e");
    rect(ctx, x + 8, Y + 5, 1, 1, "#1a120e");
    rect(ctx, x, Y + 10 + typ, 2, 2, user.skin || "#f0c7a0");
    rect(ctx, x + 12, Y + 10 + (typ ^ 1), 2, 2, user.skin || "#f0c7a0");
  }
  function drawBubble(ctx, x, y, label) {
    const s = 2;
    const w = textWidth(label, s) + 4;
    const h = 5 * s + 4;
    rect(ctx, x, y, w, h, "#10141c");
    rect(ctx, x, y, w, 1, "#ffe14a");
    rect(ctx, x, y + h - 1, w, 1, "#ffe14a");
    rect(ctx, x, y, 1, h, "#ffe14a");
    rect(ctx, x + w - 1, y, 1, h, "#ffe14a");
    text(ctx, label, x + 2, y + 2, "#ffe14a", s);
  }
  function drawChair(ctx, px, py) {
    rect(ctx, px + 15, py + 34, 16, 8, "#242b36");
    rect(ctx, px + 17, py + 32, 12, 4, "#3a4454");
  }

  function paintWorld(ctx) {
    const g = OFF.data.geometry;
    const T = g.tile;
    const rooms = OFF.data.rooms;
    OFF.hits = [];
    OFF.focus = null;
    ctx.fillStyle = "#100e0c";
    ctx.fillRect(0, 0, g.width, g.height);
    const x0 = Math.min.apply(null, rooms.map(r => r.bounds.x));
    const y0 = Math.min.apply(null, rooms.map(r => r.bounds.y));
    const x1 = Math.max.apply(null, rooms.map(r => r.bounds.x + r.bounds.w));
    const y1 = Math.max.apply(null, rooms.map(r => r.bounds.y + r.bounds.h));

    function owner(tx, ty) {
      for (let i = 0; i < rooms.length; i++) {
        const b = rooms[i].bounds;
        if (tx >= b.x && tx < b.x + b.w && ty >= b.y && ty < b.y + b.h) return rooms[i];
      }
      return null;
    }
    function isDoor(room, tx, ty) {
      return room.door.some(d => d.x === tx && d.y === ty);
    }
    function isInterior(room, tx, ty) {
      const n = room.interior;
      return tx >= n.x && tx < n.x + n.w && ty >= n.y && ty < n.y + n.h;
    }

    for (let ty = y0; ty < y1; ty++) {
      for (let tx = x0; tx < x1; tx++) {
        const px = tx * T, py = ty * T;
        const room = owner(tx, ty);
        if (!room) marbleTile(ctx, px, py, T);
        else if (isDoor(room, tx, ty)) {
          if (stateOf(room) === "blocked") doorShut(ctx, px, py, T, OFF.frame);
          else doorOpen(ctx, px, py, T);
        } else if (isInterior(room, tx, ty)) {
          if (room.floor === "raised" || room.floor === "server") raisedTile(ctx, px, py, T, room.floor);
          else woodTile(ctx, px, py, T, room.floor);
        } else wallTile(ctx, px, py, T);
      }
    }

    rooms.forEach(room => {
      const inn = room.interior;
      (room.props || []).forEach(p => {
        const px = (inn.x + p.x) * T, py = (inn.y + p.y) * T;
        if (p.kind === "plant") drawPlant(ctx, px, py);
        else if (p.kind === "screen") drawScreen(ctx, px, py, OFF.frame);
        else if (p.kind === "cooler") drawCooler(ctx, px, py);
        else if (p.kind === "dome") drawDome(ctx, px, py, OFF.frame);
      });
      (room.racks || []).forEach((rack, i) => {
        drawRack(ctx, (inn.x + rack.x) * T, (inn.y + rack.y) * T, rack.label, OFF.frame, i + room.col);
      });
      (room.desks || []).forEach(desk => {
        const user = room.users[desk.user];
        if (!user) return;
        const px = (inn.x + desk.x) * T, py = (inn.y + desk.y) * T;
        drawChair(ctx, px, py);
        drawDesk(ctx, px, py, user.screen, OFF.frame);
        drawPerson(ctx, px + 16, py + 24, user, OFF.frame);
        drawBubble(ctx, px + 2, py - 14, user.bubble);
        OFF.hits.push({room: room.id, user: desk.user, x: px, y: py, w: desk.w * T, h: desk.h * T});
        if (OFF.room === room.id && OFF.user === desk.user) OFF.focus = {x: px, y: py, w: desk.w * T, h: desk.h * T};
      });
    });

    if (OFF.room) {
      rooms.forEach(room => {
        if (stateOf(room) !== "blocked") return;
        const n = room.interior;
        rect(ctx, n.x * T, n.y * T, n.w * T, n.h * T, "rgba(6,4,10,0.62)");
      });
      const src = roomBy(OFF.room);
      (src.reaches || []).forEach(id => {
        const path = (src.routes || {})[id] || [];
        path.forEach(p => rect(ctx, p.x * T, p.y * T, T, T, "rgba(64,255,190,0.34)"));
        strokePath(ctx, path, "rgba(190,255,230,0.85)");
        packets(ctx, path);
      });
      rooms.forEach(room => {
        const st = stateOf(room);
        if (st === "open") outline(ctx, room.bounds, "#3dffb0", 3);
        else if (st === "selected") outline(ctx, room.bounds, "#3df0ff", 3);
      });
    }
    if (OFF.focus) {
      outlinePx(ctx, OFF.focus.x - 1, OFF.focus.y - 1, OFF.focus.w + 2, OFF.focus.h + 2, "#3df0ff", 1);
    }
    rooms.forEach(room => {
      drawPlaque(ctx, room);
      if (room.door_side !== "north") drawWindow(ctx, room);
    });
  }

  function outline(ctx, b, color, width) {
    const T = tile();
    outlinePx(ctx, b.x * T - 3, b.y * T - 3, b.w * T + 6, b.h * T + 6, color, width);
  }
  function outlinePx(ctx, x, y, w, h, color, width) {
    rect(ctx, x, y, w, width, color);
    rect(ctx, x, y + h - width, w, width, color);
    rect(ctx, x, y, width, h, color);
    rect(ctx, x + w - width, y, width, h, color);
  }
  function drawPlaque(ctx, room) {
    const T = tile();
    const label = room.short;
    const x = (room.bounds.x + 1) * T + 3;
    const y = room.bounds.y * T + 3;
    text(ctx, label, x, y, "#3a2a1c", 2);
  }
  function drawWindow(ctx, room) {
    const T = tile();
    const x = (room.bounds.x + room.bounds.w - 6) * T;
    const y = room.bounds.y * T + 4;
    rect(ctx, x, y, 22, 8, "#8ec8d4");
    rect(ctx, x + 10, y, 1, 8, "#f6f0e6");
    rect(ctx, x, y + 3, 22, 1, "#f6f0e6");
    rect(ctx, x, y, 22, 1, "#5e4636");
  }
  function pathPoints(path) {
    const T = tile();
    return path.map(p => ({x: (p.x + 0.5) * T, y: (p.y + 0.5) * T}));
  }
  function pathLen(pts) {
    let n = 0;
    for (let i = 0; i < pts.length - 1; i++) n += Math.hypot(pts[i + 1].x - pts[i].x, pts[i + 1].y - pts[i].y);
    return n;
  }
  function along(pts, dist) {
    let left = dist;
    for (let i = 0; i < pts.length - 1; i++) {
      const a = pts[i], b = pts[i + 1];
      const dx = b.x - a.x, dy = b.y - a.y;
      const len = Math.hypot(dx, dy) || 1;
      if (left <= len) {
        const t = left / len;
        return {x: a.x + dx * t, y: a.y + dy * t, dx: dx / len, dy: dy / len};
      }
      left -= len;
    }
    const a = pts[pts.length - 2], b = pts[pts.length - 1];
    const dx = b.x - a.x, dy = b.y - a.y, len = Math.hypot(dx, dy) || 1;
    return {x: b.x, y: b.y, dx: dx / len, dy: dy / len};
  }
  function strokePath(ctx, path, color) {
    if (!path || path.length < 2) return;
    const pts = pathPoints(path);
    ctx.fillStyle = color;
    for (let i = 0; i < pts.length - 1; i++) {
      const a = pts[i], b = pts[i + 1];
      const steps = Math.max(1, Math.round(Math.hypot(b.x - a.x, b.y - a.y) / 2));
      for (let s = 0; s <= steps; s++) {
        const t = s / steps;
        rect(ctx, a.x + (b.x - a.x) * t - 1, a.y + (b.y - a.y) * t - 1, 3, 3, color);
      }
    }
  }
  function packets(ctx, path) {
    if (!path || path.length < 2) return;
    const pts = pathPoints(path);
    const span = pathLen(pts);
    if (span < 4) return;
    const n = Math.max(2, Math.floor(span / 48));
    for (let i = 0; i < n; i++) {
      const d = (OFF.frame * 1.15 + i * (span / n)) % span;
      const tx = along(pts, d);
      const rx = along(pts, (span - d + span) % span);
      const ox = -tx.dy * 4, oy = tx.dx * 4;
      rect(ctx, tx.x + ox - 2, tx.y + oy - 1, 5, 3, "#ffe14a");
      rect(ctx, rx.x - ox - 2, rx.y - oy - 1, 5, 3, "#3dff7a");
    }
  }

  function draw() {
    if (!OFF.data) return;
    const g = OFF.data.geometry;
    if (!OFF.off || OFF.off.width !== g.width) {
      OFF.off = document.createElement("canvas");
      OFF.off.width = g.width;
      OFF.off.height = g.height;
    }
    const ctx = OFF.off.getContext("2d");
    ctx.imageSmoothingEnabled = false;
    paintWorld(ctx);
    const view = $("#officeView"), canvas = $("#officeCanvas");
    if (!view || !canvas) return;
    const w = Math.max(10, view.clientWidth), h = Math.max(10, view.clientHeight);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    const vctx = canvas.getContext("2d");
    vctx.imageSmoothingEnabled = false;
    vctx.fillStyle = "#100e0c";
    vctx.fillRect(0, 0, w, h);
    vctx.drawImage(OFF.off, OFF.cam.x | 0, OFF.cam.y | 0, g.width * OFF.cam.scale, g.height * OFF.cam.scale);
    const z = $("#officeZoom");
    if (z) z.textContent = "×" + OFF.cam.scale;
  }

  function fit() {
    const view = $("#officeView");
    if (!view || !OFF.data) return;
    const g = OFF.data.geometry;
    const sx = view.clientWidth / g.width, sy = view.clientHeight / g.height;
    OFF.cam.scale = Math.max(1, Math.min(4, Math.floor(Math.min(sx, sy)) || 1));
    OFF.cam.x = Math.floor((view.clientWidth - g.width * OFF.cam.scale) / 2);
    OFF.cam.y = Math.floor((view.clientHeight - g.height * OFF.cam.scale) / 2);
    OFF.userZoom = false;
  }
  function zoomAt(cx, cy, dir) {
    const next = Math.max(1, Math.min(4, OFF.cam.scale + dir));
    if (next === OFF.cam.scale) return;
    const wx = (cx - OFF.cam.x) / OFF.cam.scale, wy = (cy - OFF.cam.y) / OFF.cam.scale;
    OFF.cam.scale = next;
    OFF.cam.x = Math.floor(cx - wx * next);
    OFF.cam.y = Math.floor(cy - wy * next);
    OFF.userZoom = true;
    draw();
  }
  function pick(cx, cy) {
    const wx = (cx - OFF.cam.x) / OFF.cam.scale, wy = (cy - OFF.cam.y) / OFF.cam.scale;
    for (let i = OFF.hits.length - 1; i >= 0; i--) {
      const h = OFF.hits[i];
      if (wx >= h.x && wx < h.x + h.w && wy >= h.y && wy < h.y + h.h) {
        officeSelect(h.room, h.user);
        return;
      }
    }
    const T = tile();
    const tx = Math.floor(wx / T), ty = Math.floor(wy / T);
    const room = OFF.data.rooms.find(r => tx >= r.bounds.x && tx < r.bounds.x + r.bounds.w && ty >= r.bounds.y && ty < r.bounds.y + r.bounds.h);
    if (room) officeSelect(room.id, null);
  }

  function vlanLine(room) {
    return room.vlans.map(v => "VLAN " + v.id).join(" · ");
  }
  function inspector() {
    const el = $("#officeInspector");
    if (!el || !OFF.data) return;
    el.dataset.room = OFF.room || "";
    const room = OFF.room ? roomBy(OFF.room) : null;
    let html;
    if (!room) {
      html = "<h2>Virtual Office</h2><p class=\"muted\">Nine rooms, one per lab segment. Click a room or a person at a desk. The room you pick gets a cyan border. Rooms it can reach light green, with yellow TX and green RX packets in the hall. Blocked rooms dim and their doors shut.</p>";
      OFF.data.rooms.forEach(r => {
        html += "<button type=\"button\" class=\"ocard\" data-go=\"" + esc(r.id) + "\"><b>" + esc(r.name) + "</b><div class=\"cite\">" + esc(vlanLine(r) + " · " + r.subnet) + "</div></button>";
      });
    } else {
      const names = id => { const o = roomBy(id); return o ? o.name : id; };
      html = "<h2>" + esc(room.name) + "</h2>";
      html += "<div class=\"cite\">" + esc(vlanLine(room)) + "</div>";
      html += "<p><b>Subnet</b> " + esc(room.subnet) + "<br><b>Gateway</b> " + esc(room.gateway) + "</p>";
      html += "<p>" + esc(room.basis) + "</p>";
      html += "<h3>Allowed</h3><div>";
      if (!room.reaches.length) html += "<span class=\"cite\">none</span>";
      room.reaches.forEach(id => { html += "<button type=\"button\" class=\"otag\" data-go=\"" + esc(id) + "\">" + esc(names(id)) + "</button>"; });
      html += "</div><h3>Blocked</h3><div>";
      if (!room.blocked.length) html += "<span class=\"cite\">none — full NOC access</span>";
      room.blocked.forEach(id => { html += "<button type=\"button\" class=\"otag bad\" data-go=\"" + esc(id) + "\">" + esc(names(id)) + "</button>"; });
      html += "</div><h3>Cubicles</h3><div class=\"ocards\">";
      room.users.forEach((u, i) => {
        const on = OFF.user === i ? " on" : "";
        html += "<button type=\"button\" class=\"ocard" + on + "\" data-roomid=\"" + esc(room.id) + "\" data-user=\"" + i + "\"><b>" + esc(u.name) + "</b> <span class=\"obubble\">" + esc(u.bubble) + "</span>";
        html += "<div>" + esc(u.device) + " · " + esc(u.role) + "</div>";
        html += "<div class=\"cite\">" + esc(u.ip) + " · " + esc(u.activity) + " · " + esc(u.rate) + "</div></button>";
      });
      html += "</div>";
      if (room.gear && room.gear.length) {
        html += "<h3>Gear</h3>";
        room.gear.forEach(g => { html += "<div class=\"cite\">" + esc(g.name) + " · " + esc(g.ip) + " · " + esc(g.note || "") + "</div>"; });
      }
      html += "<p><button type=\"button\" class=\"ghost small\" data-go=\"\">All rooms</button></p>";
    }
    el.innerHTML = html;
    $$("[data-go]", el).forEach(b => b.addEventListener("click", () => officeSelect(b.dataset.go || null, null)));
    $$("[data-user]", el).forEach(b => b.addEventListener("click", () => officeSelect(b.dataset.roomid, Number(b.dataset.user))));
  }

  function loop() {
    cancelAnimationFrame(OFF.raf);
    const step = () => {
      if (!OFF.playing || !OFF.active) return;
      OFF.frame++;
      draw();
      OFF.raf = requestAnimationFrame(step);
    };
    OFF.raf = requestAnimationFrame(step);
  }
  function bind() {
    if (OFF.bound) return;
    OFF.bound = true;
    const canvas = $("#officeCanvas");
    $("#officePlay").addEventListener("click", () => {
      OFF.playing = !OFF.playing;
      $("#officePlay").textContent = OFF.playing ? "Pause" : "Play";
      if (OFF.playing) loop();
      else cancelAnimationFrame(OFF.raf);
      draw();
    });
    $("#officeIn").addEventListener("click", () => zoomAt(canvas.width / 2, canvas.height / 2, 1));
    $("#officeOut").addEventListener("click", () => zoomAt(canvas.width / 2, canvas.height / 2, -1));
    $("#officeFit").addEventListener("click", () => { fit(); draw(); });
    canvas.addEventListener("pointerdown", ev => {
      OFF.ptr = {id: ev.pointerId, x: ev.clientX, y: ev.clientY, cx: OFF.cam.x, cy: OFF.cam.y, moved: false};
      canvas.setPointerCapture(ev.pointerId);
    });
    canvas.addEventListener("pointermove", ev => {
      const p = OFF.ptr;
      if (!p || p.id !== ev.pointerId) return;
      const dx = ev.clientX - p.x, dy = ev.clientY - p.y;
      if (Math.abs(dx) + Math.abs(dy) > 4) p.moved = true;
      if (p.moved) { OFF.cam.x = p.cx + dx; OFF.cam.y = p.cy + dy; OFF.userZoom = true; draw(); }
    });
    canvas.addEventListener("pointerup", ev => {
      const p = OFF.ptr;
      if (!p || p.id !== ev.pointerId) return;
      const moved = p.moved;
      OFF.ptr = null;
      if (!moved) pick(ev.offsetX, ev.offsetY);
    });
    canvas.addEventListener("wheel", ev => {
      if (!$("#tab-office").classList.contains("on")) return;
      ev.preventDefault();
      zoomAt(ev.offsetX, ev.offsetY, ev.deltaY < 0 ? 1 : -1);
    }, {passive: false});
    window.addEventListener("resize", () => {
      if (!OFF.active) return;
      if (!OFF.userZoom) fit();
      draw();
    });
    if (!OFF.playing) $("#officePlay").textContent = "Play";
  }

  window.officeSelect = function (id, userIndex) {
    OFF.room = id || null;
    OFF.user = userIndex == null || userIndex === "" ? null : Number(userIndex);
    const view = $("#officeView");
    if (view) view.dataset.room = OFF.room || "";
    inspector();
    draw();
  };
  window.officeRoomCenter = function (id) {
    const room = roomBy(id);
    if (!room) return null;
    const T = tile();
    const wx = (room.bounds.x + room.bounds.w / 2) * T;
    const wy = (room.bounds.y + room.bounds.h / 2) * T;
    return {x: OFF.cam.x + wx * OFF.cam.scale, y: OFF.cam.y + wy * OFF.cam.scale};
  };
  window.officeShow = async function () {
    try {
      if (!OFF.data) OFF.data = await api("office");
      OFF.active = true;
      bind();
      inspector();
      requestAnimationFrame(() => {
        if (!OFF.userZoom) fit();
        draw();
        if (OFF.playing) loop();
      });
    } catch (e) { toast(e.message); }
  };
  window.officeHide = function () {
    OFF.active = false;
    cancelAnimationFrame(OFF.raf);
  };
})();
