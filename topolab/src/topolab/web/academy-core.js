/* topolab academy: app shell, progress, lessons, practice, gated exams, certificate. */
'use strict';
const KEY='topolab.academy.v1',PASS_Q=.8,PASS_P=.8,EXAM_Q=20,EXAM_P=5;
let ST={passed:{},read:{},best:{},name:''};try{ST=Object.assign(ST,JSON.parse(localStorage.getItem(KEY)||'{}'))}catch(e){}
const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(ST))}catch(e){}};
const app=()=>$('#app');
const unlocked=i=>i==0||!!ST.passed[i-1];
const lessonsRead=t=>TIERS[t].lessons.filter(l=>ST.read[l.id]).length;
const allRead=t=>lessonsRead(t)==TIERS[t].lessons.length;
const lt=s=>s.replace(/\{\{([^}]+)\}\}/g,(m,t)=>GLOSS[t.toLowerCase()]?`<span class="term" data-t="${esc(t.toLowerCase())}">${t}</span>`:t);
const pct=(a,b)=>b?Math.round(100*a/b):0;
function show(html,after){stopTip();app().innerHTML=html;window.scrollTo(0,0);mount(app());if(after)after();nav()}
function nav(){const h=location.hash||'#/';$$('header nav a').forEach(a=>a.classList.toggle('on',h.startsWith(a.getAttribute('href'))&&a.getAttribute('href')!='#/'||h==a.getAttribute('href')))}
/* ---------- term tooltips ---------- */
let tip=null;function stopTip(){if(tip){tip.remove();tip=null}}
document.addEventListener('click',e=>{const t=e.target.closest('.term');if(!t){if(!e.target.closest('#tip'))stopTip();return}stopTip();const g=GLOSS[t.dataset.t];tip=document.createElement('div');tip.id='tip';tip.innerHTML=`<b>${esc(t.textContent)}</b><br>${esc(g)}`;document.body.appendChild(tip);const r=t.getBoundingClientRect();tip.style.left=Math.max(8,Math.min(innerWidth-330,r.left))+'px';tip.style.top=(r.bottom+window.scrollY+6)+'px'});
/* ---------- routing ---------- */
function route(){const h=(location.hash||'#/').slice(2).split('/');const [a,b,c,d]=h;
  if(!a)return home();if(a=='glossary')return glossary();if(a=='cert')return cert();if(a=='progress')return progress();
  if(a=='t'){const t=+b;if(!TIERS[t])return home();if(!unlocked(t))return locked(t);if(!c)return tier(t);if(c=='l')return lesson(t,+d);if(c=='practice')return practice(t);if(c=='drill')return drill(t);if(c=='exam')return exam(t)}home()}
window.addEventListener('hashchange',route);
/* ---------- pages ---------- */
function home(){const done=Object.keys(ST.passed).length,st=bankStats(),total=Object.values(st).reduce((a,b)=>a+b,0);
  show(`<section class="hero"><h1>From nobody to network technician</h1><p>A structured course in computer networking, Layer 1 to Layer 3 — with interactive visuals, an objective lecture for every topic, and a gate exam at the end of each tier. You must <b>pass a tier to open the next</b>.</p>
  <div class="stats"><div><b>${TIERS.length}</b><span>tiers</span></div><div><b>${TIERS.reduce((a,t)=>a+t.lessons.length,0)}</b><span>lessons</span></div><div><b>${total}</b><span>question bank</span></div><div><b>${done}/${TIERS.length}</b><span>tiers passed</span></div></div></section>
  <h2>Your learning path</h2><div class="path">${TIERS.map(t=>{const u=unlocked(t.id),p=ST.passed[t.id],r=lessonsRead(t.id);return `<a class="tcard ${u?'':'lock'} ${p?'done':''}" href="${u?'#/t/'+t.id:'#/t/'+t.id}"><div class="ti">${p?'✅':u?t.icon:'🔒'}</div><div><b>Tier ${t.id} · ${esc(t.name)}</b><small>${esc(t.sub)}</small><div class="bar"><i style="width:${pct(r,t.lessons.length)}%"></i></div><small>${r}/${t.lessons.length} lessons read${p?` · passed (quiz ${p.q}%, practical ${p.p}/${EXAM_P})`:''}</small></div></a>`}).join('')}</div>
  <h2>How this course works</h2><div class="how"><div><h4>1 · Learn</h4><p>Each lesson explains <i>what</i>, <i>how</i> and <i>why</i>, with an animation or simulator for every key idea, the commands to run, and the mistakes beginners make.</p></div><div><h4>2 · Practise</h4><p>Unlimited random practice questions with instant explanations, plus <b>applied drills</b>: subnetting, cable pin-outs, routing lookups, fault diagnosis.</p></div><div><h4>3 · Prove it</h4><p>The tier exam draws ${EXAM_Q} random questions and ${EXAM_P} practical exercises. You need ${PASS_Q*100}% on the quiz and ${Math.round(PASS_P*EXAM_P)}/${EXAM_P} on the practical to unlock the next tier.</p></div></div>
  <p class="note">Every exam is freshly randomised: question order, answer order and the numbers in each exercise change, so memorising answers does not work — understanding does. All content runs locally in your browser; progress is saved on this device only.</p>`)}
function locked(t){show(`<section class="hero"><h1>🔒 Tier ${t} is locked</h1><p>Pass the Tier ${t-1} exam (<b>${esc(TIERS[t-1].name)}</b>) to open <b>${esc(TIERS[t].name)}</b>. Each tier builds on the one before it.</p><a class="btn" href="#/t/${t-1}">Go to Tier ${t-1}</a></section>`)}
function tier(t){const T=TIERS[t],p=ST.passed[t],r=allRead(t),bs=bankStats()[t];
  show(`<div class="crumb"><a href="#/">Home</a> › Tier ${t}</div><section class="hero small"><h1>${T.icon} Tier ${t} · ${esc(T.name)}</h1><p>${esc(T.goal)}</p></section>
  <h2>Lessons</h2><ol class="lessons">${T.lessons.map((l,i)=>`<li><a href="#/t/${t}/l/${i}"><span class="chk">${ST.read[l.id]?'✔':l.id}</span><b>${esc(l.title)}</b><small>${l.obj.length} objectives</small></a></li>`).join('')}</ol>
  <h2>Assessment</h2><div class="acts"><div class="act"><h4>Practice questions</h4><p>Unlimited random questions from a bank of <b>${bs}</b> unique questions for this tier. Instant feedback with explanations.</p><a class="btn ghost" href="#/t/${t}/practice">Practise</a></div>
  <div class="act"><h4>Applied drills</h4><p>Hands-on exercises with fresh random numbers: calculate, configure on paper, diagnose. Instant feedback.</p><a class="btn ghost" href="#/t/${t}/drill">Open drills</a></div>
  <div class="act gate ${r?'':'off'}"><h4>Tier ${t} exam ${p?'✅ passed':''}</h4><p>${EXAM_Q} random questions + ${EXAM_P} practical exercises. Pass: quiz ≥ ${PASS_Q*100}% and practical ≥ ${Math.round(PASS_P*EXAM_P)}/${EXAM_P}.${r?'':`<br><b>Read all ${T.lessons.length} lessons to unlock this exam</b> (${lessonsRead(t)}/${T.lessons.length}).`}${ST.best[t]?`<br>Best attempt: quiz ${ST.best[t].q}%, practical ${ST.best[t].p}/${EXAM_P}.`:''}</p>${r?`<a class="btn" href="#/t/${t}/exam">${p?'Retake exam':'Start exam'}</a>`:'<span class="btn off">Locked</span>'}</div></div>
  ${p&&t<TIERS.length-1?`<p><a class="btn" href="#/t/${t+1}">Continue to Tier ${t+1} →</a></p>`:''}${p&&t==TIERS.length-1?'<p><a class="btn" href="#/cert">Get your certificate →</a></p>':''}`)}
function lesson(t,i){const T=TIERS[t],L=T.lessons[i];if(!L)return tier(t);
  const prev=i>0?`#/t/${t}/l/${i-1}`:`#/t/${t}`,next=i<T.lessons.length-1?`#/t/${t}/l/${i+1}`:`#/t/${t}`;
  show(`<div class="crumb"><a href="#/">Home</a> › <a href="#/t/${t}">Tier ${t}: ${esc(T.name)}</a> › Lesson ${L.id}</div><article class="lesson"><h1>${esc(L.id)} · ${esc(L.title)}</h1>
  <div class="obj"><b>After this lesson you can:</b><ul>${L.obj.map(o=>`<li>${esc(o)}</li>`).join('')}</ul></div>
  <div class="body">${lt(L.body)}</div>
  ${L.cli&&L.cli.length?`<h3>Try it yourself</h3><table class="kv cli">${L.cli.map(c=>`<tr><td>${esc(c[0])}</td><td><code>${esc(c[1])}</code></td></tr>`).join('')}</table>`:''}
  ${L.mistakes&&L.mistakes.length?`<h3>Common mistakes</h3><ul class="warn">${L.mistakes.map(m=>`<li>${esc(m)}</li>`).join('')}</ul>`:''}
  ${qcHTML(L.id)}
  <h3>Key takeaways</h3><ul class="recap">${L.recap.map(m=>`<li>${esc(m)}</li>`).join('')}</ul>
  <div class="pager"><a class="btn ghost" href="${prev}">← ${i>0?'Previous':'Tier page'}</a><button class="btn" id="done">${ST.read[L.id]?'✔ Understood — next':'Mark as understood — next'}</button></div></article>`,()=>{qcWire();$('#done').onclick=()=>{ST.read[L.id]=1;save();location.hash=next}}); }
/* ---------- in-lesson quick checks (ungraded) ---------- */
const QC={};
function qcHTML(id){const rows=(typeof CHECKS!=='undefined'&&CHECKS[id])||[];if(!rows.length)return '';
  return `<h3>Quick check</h3><p>Not graded. Answer to see whether the idea landed.</p>`+rows.map((r,k)=>{const p=r.split('|'),b=qBuild({q:p[0],c:p[1],w:p.slice(2,5),why:p[5]||'',tp:'check',t:-1});QC[id+'.'+k]=b;
    return `<div class="qc" data-qc="${id}.${k}"><div class="qt">${esc(b.q)}</div>${b.opts.map((o,j)=>`<button class="copt" data-j="${j}">${esc(o)}</button>`).join('')}<div class="cfb"></div></div>`}).join('')}
function qcWire(){$$('.qc').forEach(el=>{const b=QC[el.dataset.qc];el.querySelectorAll('.copt').forEach(btn=>btn.onclick=()=>{if(el.dataset.done)return;const j=+btn.dataset.j;el.dataset.done=1;
  el.querySelectorAll('.copt').forEach((o,i)=>{if(i==b.a)o.classList.add('good');else if(i==j)o.classList.add('bad')});
  $('.cfb',el).innerHTML=(j==b.a?'✔ Correct. ':'✘ Not quite — the answer is highlighted. ')+esc(b.why||'')})})}
/* ---------- question UI ---------- */
function qHTML(q,k,reveal){return `<div class="q" data-k="${k}"><div class="qt"><span class="tp">${esc(q.tp)}</span>${k+1}. ${esc(q.q)}</div>${q.opts.map((o,j)=>`<label class="opt"><input type="radio" name="q${k}" value="${j}"><span>${esc(o)}</span></label>`).join('')}<div class="fb"></div></div>`}
function exHTML(e,k){return `<div class="ex" data-k="${k}"><div class="qt"><span class="tp">Practical</span>${k+1}. <b>${esc(e.title)}</b></div><div class="eh">${e.html}</div><div class="fields">${e.f.map((f,j)=>`<label class="efld"><span>${esc(f.l)}</span>${f.o?`<select data-j="${j}"><option value="">— choose —</option>${f.o.map(o=>`<option>${esc(o)}</option>`).join('')}</select>`:`<input data-j="${j}" autocomplete="off" spellcheck="false" ${f.num?'inputmode="decimal"':''}>`}</label>`).join('')}</div><div class="fb"></div></div>`}
function gradeField(f,v){v=String(v||'').trim();if(!v)return false;if(f.num){const x=parseFloat(v.replace(',','.'));return !isNaN(x)&&near(x,+f.a)}
  const n=f.norm||(s=>s.toLowerCase().replace(/\s+/g,''));try{return n(v)==n(String(f.a))}catch(e){return false}}
function gradeEx(el,e){const ok=e.f.map((f,j)=>{const c=$(`[data-j="${j}"]`,el),good=gradeField(f,c.value);c.classList.toggle('good',good);c.classList.toggle('bad',!good);c.disabled=true;return good});const all=ok.every(Boolean);
  $('.fb',el).innerHTML=`<div class="${all?'okb':'badb'}">${all?'✔ Correct.':'✘ Not quite.'} ${all?'':'Answers: <b>'+e.f.map(f=>esc(f.l)+' = '+esc(f.a)).join('; ')+'</b>. '}${e.why||''}</div>`;return all}
/* ---------- practice ---------- */
function practice(t){let n=0,good=0;const T=TIERS[t];
  const next=()=>{const [q]=draw(t,1);n++;const box=$('#pq');box.innerHTML=qHTML(q,n-1);$$('input',box).forEach(r=>r.onchange=()=>{const k=+r.value,ok=k==q.a;if(ok)good++;$$('.opt',box).forEach((o,j)=>{j==q.a?o.classList.add('good'):j==k&&o.classList.add('bad');$('input',o).disabled=true});$('.fb',box).innerHTML=`<div class="${ok?'okb':'badb'}">${ok?'✔ Correct.':'✘ The answer is: <b>'+esc(q.c)+'</b>.'} ${esc(q.why)}</div><button class="btn" id="nx">Next question →</button>`;$('#sc').textContent=`${good}/${n} correct`;$('#nx').onclick=next})};
  show(`<div class="crumb"><a href="#/">Home</a> › <a href="#/t/${t}">Tier ${t}</a> › Practice</div><h1>Practice · ${esc(T.name)}</h1><p class="note">Random questions, instant explanations. <b id="sc">0/0 correct</b> · <a href="#/t/${t}">back to the tier</a></p><div id="pq"></div>`,next)}
async function drill(t){const T=TIERS[t];let n=0,good=0;
  const next=async()=>{const [e]=await drawExercises(t,1);n++;const box=$('#pq');box.innerHTML=exHTML(e,n-1)+`<button class="btn" id="chk">Check my answer</button>`;$('#chk').onclick=()=>{const ok=gradeEx($('.ex',box),e);if(ok)good++;$('#sc').textContent=`${good}/${n} solved`;$('#chk').outerHTML='<button class="btn" id="nx">Next exercise →</button>';$('#nx').onclick=next}};
  show(`<div class="crumb"><a href="#/">Home</a> › <a href="#/t/${t}">Tier ${t}</a> › Drills</div><h1>Applied drills · ${esc(T.name)}</h1><p class="note">Fresh numbers every time. <b id="sc">0/0 solved</b> · <a href="#/t/${t}">back to the tier</a></p><div id="pq"></div>`,next)}
/* ---------- gated exam ---------- */
async function exam(t){const T=TIERS[t];if(!allRead(t)){location.hash='#/t/'+t;return}
  show(`<h1>Preparing your exam…</h1>`);const qs=draw(t,EXAM_Q),ex=await drawExercises(t,EXAM_P);
  show(`<div class="crumb"><a href="#/">Home</a> › <a href="#/t/${t}">Tier ${t}</a> › Exam</div><h1>Tier ${t} exam · ${esc(T.name)}</h1><p class="note">Part A: ${EXAM_Q} questions (need ${PASS_Q*100}%). Part B: ${EXAM_P} practical exercises (need ${Math.round(PASS_P*EXAM_P)}). No feedback until you submit. Answers can be changed before submitting.</p>
  <h2>Part A · Knowledge</h2><div id="qa">${qs.map((q,k)=>qHTML(q,k)).join('')}</div><h2>Part B · Practical</h2><div id="ea">${ex.map((e,k)=>exHTML(e,k)).join('')}</div><div class="pager"><button class="btn" id="sub">Submit exam</button></div><div id="res"></div>`,()=>{
  $('#sub').onclick=()=>{const un=qs.filter((q,k)=>!$(`input[name=q${k}]:checked`)).length;if(un&&!confirm(un+' question(s) unanswered. Submit anyway?'))return;
    let good=0;qs.forEach((q,k)=>{const el=$(`.q[data-k="${k}"]`),c=$(`input[name=q${k}]:checked`),sel=c?+c.value:-1,ok=sel==q.a;if(ok)good++;$$('.opt',el).forEach((o,j)=>{j==q.a?o.classList.add('good'):j==sel&&o.classList.add('bad');$('input',o).disabled=true});$('.fb',el).innerHTML=`<div class="${ok?'okb':'badb'}">${ok?'✔':'✘ Answer: <b>'+esc(q.c)+'</b>.'} ${esc(q.why)}</div>`});
    let pg=0;ex.forEach((e,k)=>{if(gradeEx($(`.ex[data-k="${k}"]`),e))pg++});
    const qp=Math.round(100*good/qs.length),pass=good/qs.length>=PASS_Q&&pg/ex.length>=PASS_P;const prev=ST.best[t];if(!prev||qp+pg*20>prev.q+prev.p*20)ST.best[t]={q:qp,p:pg};
    if(pass&&!ST.passed[t])ST.passed[t]={q:qp,p:pg,at:Date.now()};save();$('#sub').disabled=true;
    $('#res').innerHTML=`<div class="result ${pass?'pass':'fail'}"><h2>${pass?'🎉 Passed!':'Not yet'}</h2><p>Part A: <b>${good}/${qs.length}</b> (${qp}%) — needs ${PASS_Q*100}%<br>Part B: <b>${pg}/${ex.length}</b> — needs ${Math.round(PASS_P*EXAM_P)}</p>${pass?(t<TIERS.length-1?`<p>Tier ${t+1} is now unlocked.</p><a class="btn" href="#/t/${t+1}">Continue to Tier ${t+1} →</a>`:`<a class="btn" href="#/cert">Get your certificate →</a>`):`<p>Review the explanations above, revisit the lessons you missed, then retake the exam: you will get a different set of questions.</p><a class="btn" href="#/t/${t}">Back to Tier ${t}</a> <a class="btn ghost" href="#/t/${t}/exam" onclick="setTimeout(route,0)">Retake</a>`}</div>`;$('#res').scrollIntoView({behavior:'smooth'})}})}
/* ---------- glossary, progress, certificate ---------- */
function glossary(){const ks=Object.keys(GLOSS).sort();show(`<h1>Glossary</h1><input id="gq" class="search" placeholder="Search ${ks.length} terms…"><dl id="gl">${ks.map(k=>`<dt>${esc(k)}</dt><dd>${esc(GLOSS[k])}</dd>`).join('')}</dl>`,()=>{$('#gq').oninput=e=>{const q=e.target.value.toLowerCase();$$('#gl dt').forEach(d=>{const s=d.textContent.toLowerCase().includes(q)||d.nextSibling.textContent.toLowerCase().includes(q);d.style.display=d.nextSibling.style.display=s?'':'none'})}})}
function progress(){const st=bankStats();show(`<h1>Your progress</h1><table class="kv"><tr><th>Tier</th><th>Lessons read</th><th>Best quiz</th><th>Best practical</th><th>Status</th><th>Question bank</th></tr>${TIERS.map(t=>`<tr><td>${t.id} · ${esc(t.name)}</td><td>${lessonsRead(t.id)}/${t.lessons.length}</td><td>${ST.best[t.id]?ST.best[t.id].q+'%':'—'}</td><td>${ST.best[t.id]?ST.best[t.id].p+'/'+EXAM_P:'—'}</td><td>${ST.passed[t.id]?'✅ passed':unlocked(t.id)?'open':'🔒 locked'}</td><td>${st[t.id]} questions + generated drills</td></tr>`).join('')}</table><p><button class="btn ghost" id="rs">Reset all progress</button></p>`,()=>{$('#rs').onclick=()=>{if(confirm('Erase all progress on this device?')){ST={passed:{},read:{},best:{},name:ST.name};save();route()}}})}
function cert(){const ok=TIERS.every(t=>ST.passed[t.id]);if(!ok){show(`<section class="hero small"><h1>Certificate</h1><p>Pass all ${TIERS.length} tiers to earn the completion certificate. You have passed ${Object.keys(ST.passed).length}.</p><a class="btn" href="#/">Back to the path</a></section>`);return}
  const d=new Date(Math.max(...Object.values(ST.passed).map(p=>p.at||0))).toLocaleDateString();
  show(`<div class="cert"><h4>topolab academy</h4><h1>Certificate of Completion</h1><p>This certifies that</p><input id="nm" value="${esc(ST.name||'')}" placeholder="type your name"><p>has completed all ${TIERS.length} tiers of <b>Computer Networking · Layer 1 to Layer 3</b> and passed every tier exam.</p><ul>${TIERS.map(t=>`<li>Tier ${t.id} · ${esc(t.name)} — quiz ${ST.passed[t.id].q}%, practical ${ST.passed[t.id].p}/${EXAM_P}</li>`).join('')}</ul><p class="sm">${d} · Self-assessed in-browser course; not an industry certification.</p></div><p class="noprint"><button class="btn" onclick="window.print()">Print / save as PDF</button></p>`,()=>{$('#nm').oninput=e=>{ST.name=e.target.value;save()}})}
route();
