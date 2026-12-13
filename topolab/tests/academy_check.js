// Loads the academy data files in a bare VM (no DOM) and prints a JSON report; used by tests/test_academy.py
const fs = require('fs'), vm = require('vm'), path = require('path');
const dir = process.argv[2];
const src = ['viz', 'gloss', 'lessons', 'bank', 'bank2', 'bank3', 'bank4', 'bank5', 'cases', 'checks'].map(n => fs.readFileSync(path.join(dir, `academy-${n}.js`), 'utf8')).join('\n;\n');
const ctx = { console, window: { addEventListener() {} }, document: {}, performance: { now: () => 0 }, requestAnimationFrame() {}, fetch: () => { ctx.__fetches = (ctx.__fetches || 0) + 1; return Promise.reject(new Error('no server')) }, Math, JSON, Set, Array, Object, String, Number, Promise };
vm.createContext(ctx);
const out = vm.runInContext(src + `
;(async () => {
  const rep = { bank: bankStats(), tiers: TIERS.length, lessons: TIERS.map(t => t.lessons.length), missing: [], badq: 0, conflicts: 0, weakBad: 0, bias: [], extreme: 0,  nowhy: 0, exProblems: [], vizMissing: [] };
  TIERS.forEach(t => t.lessons.forEach(l => {
    (l.body.match(/\\{\\{([^}]+)\\}\\}/g) || []).forEach(x => { if (!GLOSS[x.slice(2, -2).toLowerCase()]) rep.missing.push(x) });
    (l.body.match(/data-v="([^"]+)"/g) || []).forEach(x => { const n = x.slice(8, -1); if (n.startsWith('scene:') ? !SCENES[n.slice(6)] : !VIZ[n]) rep.vizMissing.push(l.id + ':' + n) });
    if (!l.obj.length || !l.recap.length) rep.missing.push('empty ' + l.id);
  }));
  for (let t = 0; t < 6; t++) BANK[t].forEach(q => { const b = qBuild(q); if (b.opts.length < 2 || b.a < 0 || new Set(b.opts).size != b.opts.length || !q.q) rep.badq++ });
  for (let t = 0; t < 6; t++) for (let k = 0; k < 150; k++) { const [e] = await drawExercises(t, 1); if (!e.f.length || !e.why) rep.exProblems.push(t + ':' + e.title); e.f.forEach(f => { if (f.o && !f.o.map(String).includes(String(f.a))) rep.exProblems.push(t + ':' + e.title + ':' + f.l) }) }
  const seen = {}; for (let t = 0; t < 6; t++) BANK[t].forEach(q => { if (seen[q.q] !== undefined && seen[q.q] !== q.c) rep.conflicts++; seen[q.q] = q.c; if (!q.why) rep.nowhy++ });
  for (let t = 0; t < 6; t++) { let lg = 0, n = 0; for (let r = 0; r < 8; r++) BANK[t].forEach(q => { if (!q.w) return; const b = qBuild(q); n++; const m = Math.max(...b.opts.filter((_, i) => i != b.a).map(x => x.length)); const L = b.opts[b.a].length; if (L > m) lg++; if (L > 40 && L > m * 1.6) rep.extreme++ }); rep.bias.push(lg / n) }
  TIERS.forEach(t => t.lessons.forEach(l => { const c = CHECKS[l.id] || []; if (c.length < 2) rep.missing.push('no checks ' + l.id); c.forEach(r => { const p = r.split('|'); if (p.length != 6 || new Set(p.slice(1, 5)).size != 4 || !p[5]) rep.missing.push('bad check ' + l.id + ': ' + p[0]) }) }));
  for (let t = 0; t < 6; t++) { const tps = [...new Set(BANK[t].map(q => q.tp))].slice(0, 2); for (let k = 0; k < 20; k++) drawTopics(t, tps, 5).forEach(q => { if (!tps.includes(q.tp)) rep.weakBad++ }); if (!drawTopics(t, tps, 5).length) rep.weakBad++ }
  const prog = /topolab|[/]api[/]|the analyser|this program/i; rep.coupled = [];
  TIERS.forEach(t => t.lessons.forEach(l => { if (prog.test(l.body.replace(/<div class="prog">.*?<[/]div>/gs, '') + l.obj.join() + l.recap.join() + (l.cli || []).flat().join() + (l.mistakes || []).join())) rep.coupled.push('lesson ' + l.id) }));
  Object.keys(CHECKS).forEach(k => CHECKS[k].forEach(r => { if (prog.test(r)) rep.coupled.push('check ' + k) }));
  for (let t = 0; t < 6; t++) BANK[t].forEach(q => { if (prog.test(q.q + q.c + (q.w || []).join() + q.why)) rep.coupled.push('question ' + q.q.slice(0, 40)) });
  rep.progBlocks = TIERS.reduce((a, t) => a + t.lessons.filter(l => l.body.includes('class="prog"')).length, 0);
  rep.tools = [];
  const sc = subnetCalc('192.168.10.77/26'); if (!sc || sc.network != '192.168.10.64' || sc.broadcast != '192.168.10.127' || sc.mask != '255.255.255.192' || sc.wildcard != '0.0.0.63' || sc.first != '192.168.10.65' || sc.last != '192.168.10.126' || sc.hosts != 62) rep.tools.push('/26');
  const s24 = subnetCalc('10.1.2.3/24'); if (!s24 || s24.network != '10.1.2.0' || s24.broadcast != '10.1.2.255' || s24.hosts != 254) rep.tools.push('/24');
  const s30 = subnetCalc('172.16.0.5/30'); if (!s30 || s30.network != '172.16.0.4' || s30.last != '172.16.0.6' || s30.hosts != 2) rep.tools.push('/30');
  const s32 = subnetCalc('1.2.3.4/32'); if (!s32 || s32.hosts != 1 || s32.network != '1.2.3.4') rep.tools.push('/32');
  const s0 = subnetCalc('8.8.8.8/0'); if (!s0 || s0.network != '0.0.0.0' || s0.broadcast != '255.255.255.255') rep.tools.push('/0');
  if (subnetCalc('300.1.1.1/24') || subnetCalc('1.1.1.1/33') || subnetCalc('nonsense')) rep.tools.push('invalid');
  const c = convertNum('0xFF'); if (!c || c.dec != '255' || c.bin != '0b11111111') rep.tools.push('hex');
  const d = convertNum('10'); if (!d || d.hex != '0xA' || d.bin != '0b1010') rep.tools.push('dec');
  const b = convertNum('0b11000000'); if (!b || b.dec != '192' || b.hex != '0xC0') rep.tools.push('bin');
  if (convertNum('abc') || convertNum('0xZZ')) rep.tools.push('badnum');
  rep.cases = [];
  CASES.forEach(c => {
    if (!c.title || !c.intro || !c.steps.length || !c.root || !c.root.fix) rep.cases.push('incomplete ' + c.id);
    c.steps.forEach((s, i) => {
      if (s.opts.length != 4 || s.opts.filter(o => o.g).length != 1 || s.opts.some(o => !o.t || !o.o) || !s.why) rep.cases.push(c.id + ' step ' + i);
    });
    if (c.root.opts.length != 4 || c.root.opts.filter(o => o.g).length != 1) rep.cases.push(c.id + ' root');
    if (/topolab|[/]api[/]|the analyser|this program/i.test(JSON.stringify(c))) rep.cases.push(c.id + ' mentions the program');
  });
  if (CASES.length < 3) rep.cases.push('too few cases');
  rep.exProblems = [...new Set(rep.exProblems)];
  return JSON.stringify(rep);
})()`, ctx);
out.then(s => console.log(s));
