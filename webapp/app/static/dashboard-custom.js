/* Dashboard personnalise : choix, ordre et filtres des blocs, enregistres par utilisateur.
   Charge apres le script de dashboard.html, dont il reutilise $, fmt, esc, draw, PAL et valueLabels. */
(() => {
const main = document.querySelector('.main'), kpis = main.querySelector('.kpis');
const parking = main.querySelector('.r1');
const mine = main.appendChild(document.createElement('div'));
mine.className = 'mine'; mine.hidden = true;

const PERIODS = {'24h':'Last 24 hours', '7d':'Last 7 days', '30d':'Last 30 days', 'all':'All time'};
const EXTRA = {
  'top-errors':            {title:'Top Errors', icon:'i-warn', filters:['service','period']},
  'logs-over-time':        {title:'Logs over Time', icon:'i-pulse', filters:['service','period']},
  'payments':              {title:'Payments', icon:'i-check', filters:['period'], donut:true},
  'service-response-time': {title:'Response Time by Service', icon:'i-timer', filters:['period']},
};
const TITLES = {'total-logs':'Total Logs Indexed','logs-today':'Logs Today','errors':'Error & Critical Logs',
  'files':'Uploaded Files','response-time':'Avg. Response Time','severity':'Logs by Severity','services':'Logs by Service',
  'status-codes':'HTTP Status Distribution','health':'Infrastructure Health','recent-logs':'Recent Application Logs'};
const words = s => { const t = String(s).replace(/_/g, ' '); return t.charAt(0).toUpperCase() + t.slice(1); };

// Blocs supplementaires, masques tant que l'utilisateur ne les choisit pas
const extras = document.createElement('div');
extras.hidden = true;
main.appendChild(extras);
for (const [id, b] of Object.entries(EXTRA)) {
  const canvas = `<div class="ch"><canvas id="c-${id}"></canvas>${b.donut ? `<div class="dc"><b id="n-${id}"></b><span>Payments</span></div>` : ''}</div>`;
  extras.insertAdjacentHTML('beforeend', `<div class="card" data-block="${id}">
    <div class="ch-head"><svg class="ic"><use href="#${b.icon}"/></svg><div><h3>${b.title}</h3><p id="p-${id}"></p></div></div>
    <div class="ch" style="display:flex"><div class="${b.donut ? 'donut' : 'ch'}" id="b-${id}">${b.donut ? canvas + `<div class="legend" id="l-${id}"></div>` : canvas}</div><div class="note" id="e-${id}" hidden></div></div></div>`);
}
const element = id => document.querySelector(`[data-block="${id}"]`);
const isKpi = id => element(id).classList.contains('kpi');
const ALL = [...document.querySelectorAll('[data-block]')].map(e => e.dataset.block);
const STANDARD = ALL.filter(id => !EXTRA[id]).map(id => ({id}));

let blocks = null; // null : dashboard d'origine

async function api(method, body) {
  const r = await fetch('/api/dashboard', {method, headers: body ? {'Content-Type':'application/json'} : {}, body: body && JSON.stringify(body)});
  const data = r.status === 204 ? {} : await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || 'Service unavailable. Try again in a moment.');
  return data;
}

function apply() {
  blocks = blocks.filter(b => ALL.includes(b.id));
  const shown = new Set(blocks.map(b => b.id));
  ALL.forEach(id => {
    const e = element(id);
    if (isKpi(id)) e.hidden = !shown.has(id);
    else if (!shown.has(id)) (EXTRA[id] ? extras : parking).appendChild(e);
  });
  blocks.forEach(b => (isKpi(b.id) ? kpis : mine).appendChild(element(b.id)));
  const count = blocks.filter(b => isKpi(b.id)).length;
  kpis.style.setProperty('--count', count);
  kpis.hidden = !count;
  mine.hidden = !mine.children.length;
  main.querySelector('.sec').hidden = mine.hidden;
  main.classList.add('custom');
  loadExtras();
}

function loadExtras() { (blocks || []).filter(b => EXTRA[b.id]).forEach(loadExtra); }

async function loadExtra(b) {
  const {id} = b, note = $('e-' + id), body = $('b-' + id);
  const say = text => { note.textContent = text; note.hidden = !text; body.style.visibility = text ? 'hidden' : ''; };
  const info = [b.service, PERIODS[b.period]].filter(Boolean).join(' · ');
  $('p-' + id).textContent = info;
  try {
    const query = new URLSearchParams({period: b.period, ...(b.service && {service: b.service})});
    const r = await fetch(`/api/dashboard/blocks/${id}?${query}`);
    if (!r.ok) throw new Error();
    const d = await r.json();
    if (!d.total || !d.items.length) return say(id === 'top-errors' ? 'No errors in this period' : 'No data in this period');
    say('');
    if (id === 'payments') $('p-' + id).textContent = `${info} · ${fmt(d.failed)} failed`;
    DRAW[id](id, d, b);
  } catch (e) { say('Data unavailable'); }
}

const base = () => {
  const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
  return {rem, small: {size: Math.round(rem * .72)}};
};
function bars(id, d, colour, unit) {
  const {rem, small} = base(), values = d.items.map(x => Math.round(x.value));
  draw('c-' + id, {type:'bar', plugins:[valueLabels],
    data:{labels:d.items.map(x => id === 'top-errors' ? words(x.label) : x.label), datasets:[{data:values, backgroundColor:colour, borderRadius:5, barPercentage:.72, categoryPercentage:.95}]},
    options:{indexAxis:'y', responsive:true, maintainAspectRatio:false, layout:{padding:{right:Math.round(rem * 3.2)}},
      plugins:{legend:{display:false}, tooltip:{callbacks:{label:c => fmt(c.raw) + unit}}},
      scales:{x:{beginAtZero:true, grid:{color:'#f6f6ec'}, border:{display:false}, ticks:{precision:0, maxTicksLimit:6, maxRotation:0, font:small}},
        y:{grid:{display:false}, border:{display:false}, ticks:{font:{weight:'600'}}}}}});
}
const DRAW = {
  'top-errors': (id, d) => bars(id, d, '#d9483b', ' errors'),
  'service-response-time': (id, d) => { $('p-' + id).textContent += ' · average in ms'; bars(id, d, '#e0951f', ' ms'); },
  'logs-over-time': (id, d, b) => {
    const {small} = base(), hourly = b.period === '24h' || b.period === '7d';
    $('p-' + id).textContent += hourly ? ' · per hour' : ' · per day';
    const label = ms => { const t = new Date(ms), day = `${mon(t)} ${t.getDate()}`, hour = p2(t.getHours()) + ':00';
      return b.period === '24h' ? hour : hourly ? `${day}, ${hour}` : day; };
    draw('c-' + id, {type:'line',
      data:{labels:d.items.map(x => label(x.label)), datasets:[{data:d.items.map(x => x.value), borderColor:'#76882a', backgroundColor:'rgba(118,136,42,.14)', fill:true, borderWidth:2, tension:.25, pointRadius:0, pointHitRadius:12}]},
      options:{responsive:true, maintainAspectRatio:false, interaction:{mode:'index', intersect:false},
        plugins:{legend:{display:false}, tooltip:{callbacks:{label:c => fmt(c.raw) + ' logs'}}},
        scales:{y:{beginAtZero:true, grid:{color:'#f6f6ec'}, border:{display:false}, ticks:{precision:0, maxTicksLimit:6, font:small}},
          x:{grid:{display:false}, border:{display:false}, ticks:{maxRotation:0, autoSkipPadding:18, font:small}}}}});
  },
  'payments': (id, d) => {
    const sum = d.items.reduce((a, x) => a + x.value, 0);
    $('n-' + id).textContent = fmt(d.total);
    draw('c-' + id, {type:'doughnut',
      data:{labels:d.items.map(x => words(x.label)), datasets:[{data:d.items.map(x => x.value), backgroundColor:PAL, borderWidth:2, borderColor:'#fff'}]},
      options:{responsive:true, maintainAspectRatio:false, cutout:'66%', plugins:{legend:{display:false}}}});
    $('l-' + id).innerHTML = d.items.map((x, i) => `<div class="lg" style="grid-template-columns:.85rem auto"><i style="background:${PAL[i]}"></i><span>${esc(words(x.label))}<br><em>${fmt(x.value)} (${(x.value / sum * 100).toFixed(1)}%)</em></span></div>`).join('');
  },
};

// Fenetre Customize
document.body.insertAdjacentHTML('beforeend', `<dialog id="customize" aria-labelledby="czTitle">
  <header><h2 id="czTitle">Customize dashboard</h2><p>Choose what you want to see. Only your own dashboard changes.</p></header>
  <div class="body"><h3>Key figures</h3><ul id="czKpi"></ul><h3>Charts and tables</h3><ul id="czCards"></ul></div>
  <footer><button class="btn light" type="button" id="czReset">Reset</button><span class="problem" id="czProblem" role="alert"></span>
    <button class="btn light" type="button" id="czCancel">Cancel</button><button class="btn" type="button" id="czSave">Save</button></footer></dialog>`);
const box = $('customize'), lists = [$('czKpi'), $('czCards')];
let services = [];

function row(id, chosen) {
  const b = EXTRA[id], values = chosen || {period:'7d'}, name = b ? b.title : TITLES[id];
  const option = (v, t, current) => `<option value="${esc(v)}"${v === (current || '') ? ' selected' : ''}>${esc(t)}</option>`;
  const names = values.service && !services.includes(values.service) ? [...services, values.service] : services;
  const li = document.createElement('li');
  li.dataset.id = id;
  li.className = chosen ? '' : 'off';
  li.innerHTML = `<label><input type="checkbox"${chosen ? ' checked' : ''}>${esc(name)}${b ? '<em>Optional</em>' : ''}</label>`
    + (b?.filters.includes('service') ? `<select data-filter="service" aria-label="Service for ${esc(name)}">${option('', 'All services', values.service)}${names.map(s => option(s, s, values.service)).join('')}</select>` : '')
    + (b ? `<select data-filter="period" aria-label="Period for ${esc(name)}">${Object.entries(PERIODS).map(([v, t]) => option(v, t, values.period)).join('')}</select>` : '')
    + `<button class="move" type="button" data-step="-1" aria-label="Move ${esc(name)} up">↑</button><button class="move" type="button" data-step="1" aria-label="Move ${esc(name)} down">↓</button>`;
  return li;
}
function limits() {
  lists.forEach(ul => ul.querySelectorAll('li').forEach(li => {
    li.querySelector('[data-step="-1"]').disabled = !li.previousElementSibling;
    li.querySelector('[data-step="1"]').disabled = !li.nextElementSibling;
  }));
}
async function open() {
  try { services = (await (await fetch('/stats')).json()).logs_by_service.map(x => x.key).sort(); } catch (e) { services = []; }
  const chosen = blocks || STANDARD, ids = chosen.map(b => b.id);
  lists.forEach(ul => ul.replaceChildren());
  [...ids, ...ALL.filter(id => !ids.includes(id))].forEach(id =>
    lists[isKpi(id) ? 0 : 1].appendChild(row(id, chosen.find(b => b.id === id))));
  limits();
  $('czProblem').textContent = '';
  if (!box.open) box.showModal();
}
box.addEventListener('click', e => {
  const button = e.target.closest('.move');
  if (!button) return;
  const li = button.closest('li');
  if (button.dataset.step === '-1') li.previousElementSibling?.before(li); else li.nextElementSibling?.after(li);
  limits();
  (button.disabled ? li.querySelector('.move:not(:disabled)') : button)?.focus();
});
box.addEventListener('change', e => {
  const li = e.target.closest('li');
  if (e.target.type === 'checkbox') li.classList.toggle('off', !e.target.checked);
});
async function run(action) {
  const buttons = [$('czSave'), $('czReset')];
  buttons.forEach(b => b.disabled = true);
  try { await action(); } catch (e) { $('czProblem').textContent = e.message; }
  buttons.forEach(b => b.disabled = false);
}
$('customizeBtn').addEventListener('click', open);
$('czCancel').addEventListener('click', () => box.close());
$('czReset').addEventListener('click', () => run(async () => { await api('DELETE'); location.reload(); }));
$('czSave').addEventListener('click', () => run(async () => {
  const chosen = [...box.querySelectorAll('li')].filter(li => li.querySelector('input').checked).map(li => ({
    id: li.dataset.id, ...Object.fromEntries([...li.querySelectorAll('select')].map(s => [s.dataset.filter, s.value]))}));
  if (!chosen.length) throw new Error('Choose at least one block.');
  blocks = (await api('PUT', {blocks: chosen})).blocks;
  apply();
  box.close();
}));

api('GET').then(d => { if (d.blocks) { blocks = d.blocks; apply(); } }).catch(() => {});
main.querySelector('.actions .btn:not(.light)').addEventListener('click', loadExtras);
setInterval(loadExtras, 60000);
let timer;
window.addEventListener('resize', () => { clearTimeout(timer); timer = setTimeout(loadExtras, 300); });
})();
