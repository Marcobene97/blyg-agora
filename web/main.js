import { createScene } from './scene.js';

const $ = (s) => document.querySelector(s);

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'on') Object.entries(v).forEach(([ev, fn]) => el.addEventListener(ev, fn));
    else if (k === 'class') el.className = v;
    else if (v !== undefined && v !== null && v !== false) el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined && c !== false) el.append(c instanceof Node ? c : String(c));
  return el;
}

async function api(path, body) {
  const opts = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Grove': '1' }, body: JSON.stringify(body) };
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok && res.status !== 409) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

function toast(msg, error = false) {
  const t = $('#toast');
  t.textContent = msg;
  t.className = error ? 'error' : '';
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.hidden = true; }, error ? 8000 : 3500);
}

function show(id) {
  for (const s of ['welcome', 'growing', 'grove']) $('#' + s).hidden = s !== id;
}

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

// ------------------------------------------------------------------ reading files in the browser

const NOTE_EXT = /\.(md|markdown|txt)$/i;
const pending = { files: [], goodreads: '', label: '' };

function wanted(path) {
  return NOTE_EXT.test(path) && !path.split('/').some((p) => p.startsWith('.')) && !/\/(logseq\/bak|node_modules)\//.test(path);
}

async function readFiles(list) {
  const files = [];
  let bytes = 0;
  for (const { file, path } of list) {
    if (!wanted(path) || file.size > 2_000_000) continue;
    bytes += file.size;
    if (bytes > 60_000_000 || files.length >= 20000) break;
    files.push({ path, text: await file.text(), modified: new Date(file.lastModified).toISOString().slice(0, 10) });
  }
  return files;
}

async function walk(entry, prefix, out) {
  if (entry.isFile) {
    out.push({ file: await new Promise((res, rej) => entry.file(res, rej)), path: prefix + entry.name });
  } else if (entry.isDirectory && !entry.name.startsWith('.')) {
    const reader = entry.createReader();
    let batch;
    do {
      batch = await new Promise((res, rej) => reader.readEntries(res, rej));
      for (const e of batch) await walk(e, `${prefix}${entry.name}/`, out);
    } while (batch.length);
  }
}

async function takeNotes(list, label) {
  $('#notes-status').textContent = 'Reading…';
  pending.files = await readFiles(list);
  pending.label = label;
  $('#notes-status').textContent = pending.files.length
    ? `${plural(pending.files.length, 'note')} ready from ${label}.`
    : 'No markdown notes found there.';
  updateGrowButton();
}

function setupWelcome() {
  const drop = $('#drop'), input = $('#folder-input');
  $('#pick-folder').addEventListener('click', () => input.click());
  drop.addEventListener('keydown', (e) => { if (e.key === 'Enter') input.click(); });
  input.addEventListener('change', () => {
    const list = [...input.files].map((f) => ({ file: f, path: f.webkitRelativePath || f.name }));
    takeNotes(list, list[0]?.path.split('/')[0] || 'your folder');
  });
  drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', async (e) => {
    e.preventDefault();
    drop.classList.remove('over');
    const out = [];
    for (const item of [...e.dataTransfer.items]) {
      const entry = item.webkitGetAsEntry?.();
      if (entry) await walk(entry, '', out);
    }
    const csv = out.find((x) => /\.csv$/i.test(x.path));
    if (csv) await takeCsv(csv.file);
    takeNotes(out, out[0]?.path.split('/')[0] || 'your folder');
  });
  $('#csv-input').addEventListener('change', (e) => e.target.files[0] && takeCsv(e.target.files[0]));
  $('#blyg-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const url = $('#blyg-url').value.trim();
    if (!url) return;
    const status = $('#blyg-status');
    $('#blyg-add').disabled = true;
    status.textContent = 'Reading the blyg: manifest, archive index, then every item…';
    try {
      const s = await api('/api/blyg', { url });
      status.textContent = `Read. Your library now has ${plural(s.notes, 'note')}.`;
      libraryReady = s.notes + s.books > 0 && !s.sample;
      updateGrowButton();
    } catch (err) {
      status.textContent = `Could not read it: ${err.message}`;
    } finally {
      $('#blyg-add').disabled = false;
    }
  });
  $('#grow-btn').addEventListener('click', () => growFlow(false));
  $('#sample-btn').addEventListener('click', async () => {
    await api('/api/sample', {});
    await runGrow(false);
  });
  $('#cancel-add').addEventListener('click', () => show('grove'));
}

async function takeCsv(file) {
  pending.goodreads = await file.text();
  const rows = Math.max(0, pending.goodreads.trim().split('\n').length - 1);
  $('#books-status').textContent = `${plural(rows, 'book')} ready.`;
  updateGrowButton();
}

let libraryReady = false;
function updateGrowButton() {
  $('#grow-btn').disabled = !(pending.files.length || pending.goodreads || libraryReady);
}

// ------------------------------------------------------------------ choosing a model

let models = { local: [], settings: { provider: 'none' }, keys: {} };

function modelOptions(host) {
  host.replaceChildren();
  const s = models.settings || { provider: 'none' };
  const current = s.provider || (models.local.length ? 'local' : 'none');
  const opt = (value, title, desc, extra, tag) => h('label', { class: 'option' },
    h('input', { type: 'radio', name: host.id + '-model', value, checked: current === value }),
    h('div', {}, h('b', {}, title), tag ? h('span', { class: 'tag' }, tag) : null, h('div', { class: 'muted small' }, desc)),
    extra ? h('div', { class: 'extra' }, ...extra) : null);

  if (models.local.length) {
    const select = h('select', { 'data-field': 'local-model' });
    for (const srv of models.local) {
      for (const m of srv.models) {
        select.append(h('option', { value: `${srv.base_url}\n${m}`, selected: s.base_url === srv.base_url && s.model === m }, `${m}  (${srv.base_url.replace('http://', '').replace('/v1', '')})`));
      }
    }
    host.append(opt('local', 'A model on this computer', 'Private. Nothing leaves this machine.', [select], 'recommended'));
  } else {
    const url = h('input', { type: 'url', 'data-field': 'local-url', placeholder: 'http://127.0.0.1:11434/v1', value: s.provider === 'local' ? s.base_url : '' });
    const name = h('input', { type: 'text', 'data-field': 'local-name', placeholder: 'model name, e.g. llama3.1:8b', value: s.provider === 'local' ? s.model : '' });
    host.append(opt('local', 'A model on this computer', 'None found running. Start Ollama or LM Studio, or enter its address.', [url, name]));
  }
  for (const [value, title, who] of [['openai', 'OpenAI', 'OpenAI'], ['anthropic', 'Anthropic', 'Anthropic']]) {
    const key = h('input', { type: 'password', 'data-field': `${value}-key`, placeholder: models.keys[value] ? 'key saved (leave empty to keep)' : 'API key', autocomplete: 'off' });
    const consent = h('label', { class: 'consent' }, h('input', { type: 'checkbox', 'data-field': `${value}-consent`, checked: s.provider === value && s.allow_cloud }),
      `I agree to send note titles and the first 280 characters of each note to ${who}.`);
    host.append(opt(value, title, 'Better themes on large libraries. Leaves this computer.', [key, consent]));
  }
  host.append(opt('none', 'No model', 'A rough grouping by your own tags, folders or recurring words. A model gives far better themes.'));
}

function readModelChoice(host) {
  const choice = host.querySelector('input[type=radio]:checked')?.value || 'none';
  const field = (f) => host.querySelector(`[data-field="${f}"]`);
  if (choice === 'local') {
    const sel = field('local-model');
    if (sel) {
      const [base_url, model] = sel.value.split('\n');
      return { provider: 'local', base_url, model };
    }
    return { provider: 'local', base_url: field('local-url').value.trim(), model: field('local-name').value.trim() };
  }
  if (choice === 'openai' || choice === 'anthropic') {
    if (!field(`${choice}-consent`).checked) throw new Error('Tick the consent box to use a cloud model, or pick another option.');
    if (!field(`${choice}-key`).value && !models.keys[choice]) throw new Error('Enter an API key.');
    return { provider: choice, api_key: field(`${choice}-key`).value.trim(), allow_cloud: true };
  }
  return { provider: 'none' };
}

async function loadModels() {
  models = await api('/api/models');
  modelOptions($('#model-options'));
  modelOptions($('#settings-models'));
}

// ------------------------------------------------------------------ growing

async function growFlow(rethink) {
  let choice;
  try {
    choice = readModelChoice($('#model-options'));
  } catch (err) {
    return toast(err.message, true);
  }
  $('#grow-btn').disabled = true;
  try {
    const test = await api('/api/settings', { ...choice, test: choice.provider !== 'none' });
    if (!test.ok) throw new Error(`The model did not answer: ${test.error}`);
    if (pending.files.length || pending.goodreads) {
      await api('/api/import', { files: pending.files, goodreads: pending.goodreads });
      pending.files = [];
      pending.goodreads = '';
    }
    await runGrow(rethink);
  } catch (err) {
    toast(err.message, true);
    updateGrowButton();
  }
}

async function runGrow(rethink) {
  show('growing');
  $('#grow-bar').style.width = '0';
  $('#grow-detail').textContent = '';
  await api('/api/grow', { rethink });
  for (;;) {
    await new Promise((r) => setTimeout(r, 600));
    const job = await api('/api/progress');
    $('#grow-stage').textContent = job.stage || 'Working';
    const frac = job.total ? job.done / job.total : 0;
    $('#grow-bar').style.width = `${Math.round(frac * 100)}%`;
    $('#grow-detail').textContent = job.total ? `${job.done} of ${job.total}` : '';
    if (!job.running) {
      if (job.error) {
        toast(job.error, true);
        const state = await api('/api/state');
        return state.has_grove ? openGrove() : (show('welcome'), updateGrowButton());
      }
      return openGrove();
    }
  }
}

// ------------------------------------------------------------------ the grove

let scene = null, grove = null;

function ensureScene() {
  if (scene) return scene;
  scene = createScene($('#stage'), $('#labels'));
  scene.onSelect((sel) => select(sel));
  scene.onHover((d, x, y) => {
    const tip = $('#tooltip');
    if (!d) return void (tip.hidden = true);
    tip.replaceChildren(h('b', {}, d.title), h('span', { class: 'muted' }, d.sub));
    tip.style.left = `${Math.min(x + 14, innerWidth - 330)}px`;
    tip.style.top = `${y + 14}px`;
    tip.hidden = false;
  });
  document.querySelectorAll('#layers input').forEach((cb) => cb.addEventListener('change', () => scene.setLayer(cb.dataset.layer, cb.checked)));
  return scene;
}

async function openGrove() {
  grove = await api('/api/grove');
  const state = await api('/api/state');
  show('grove');
  $('#sample-banner').hidden = !state.library.sample;
  const basis = { model: `sorted by ${grove.meta.model}`, tags: 'grouped by your tags', folders: 'grouped by your folders',
                  years: 'grouped by year', words: 'grouped by your recurring words', sample: 'sample' }[grove.meta.basis] || '';
  $('#meta').textContent = [plural(grove.counts.notes, 'note'), plural(grove.counts.books, 'book'),
    plural(grove.counts.themes, 'theme'), basis].join(' · ');
  try {
    ensureScene().load(grove);
  } catch (err) {
    console.error(err);
    toast('3D view unavailable here (WebGL is off). The panels still work.', true);
  }
  renderOutline();
  renderObservations();
  $('#detail').hidden = true;
  if (grove.meta.warnings?.length) toast(`Some batches fell back to word matching: ${grove.meta.warnings[0]}`, true);
}

function renderOutline() {
  const ul = $('#outline');
  ul.replaceChildren();
  for (const t of grove.themes) {
    const sub = h('ul', { hidden: true }, t.threads.map((th) => h('li', {},
      h('button', { type: 'button', on: { click: () => select({ type: 'thread', theme: t.name, thread: th.name }) } },
        th.name, h('span', { class: 'cnt' }, th.notes.length)))));
    ul.append(h('li', {},
      h('button', { type: 'button', 'data-theme': t.name, on: { click: () => { sub.hidden = !sub.hidden; select({ type: 'theme', theme: t.name }); } } },
        h('span', { class: 'sw', style: `background:${t.color};color:${t.color}` }), t.name, h('span', { class: 'cnt' }, t.notes)),
      sub));
  }
}

function renderObservations() {
  $('#observations').replaceChildren(...grove.observations.slice(0, 4).map((o) =>
    h('button', { class: 'obs', type: 'button', on: { click: () => {
      const f = o.focus || {};
      if (f.theme) select({ type: 'theme', theme: f.theme });
      else if (f.bridge) select({ type: 'bridge', bridge: f.bridge });
      else if (f.item) select({ type: 'item', item: f.item });
      else if (f.voice) select({ type: 'voice', voice: f.voice });
    } } }, o.text)));
}

const momentumChip = (m) => h('span', { class: `chip ${m}` }, m);

function itemButton(id) {
  const it = grove.items[id];
  const sub = it.kind === 'book' ? `${it.author} · ${it.shelf}` : (it.date || 'undated');
  return h('li', {}, h('button', { type: 'button', on: { click: () => select({ type: 'item', item: id }) } }, it.title, h('span', { class: 'sub' }, sub)));
}

function select(sel) {
  if (!grove) return;
  scene?.focus(sel ? { theme: sel.theme, thread: sel.thread, item: sel.item, bridge: sel.bridge, voice: sel.voice } : null);
  document.querySelectorAll('#outline [data-theme]').forEach((b) => b.classList.toggle('on', sel?.theme === b.dataset.theme));
  const panel = $('#detail'), body = $('#detail-body');
  if (!sel) return void (panel.hidden = true);
  body.replaceChildren(...detail(sel).filter(Boolean));
  panel.hidden = false;
  panel.scrollTop = 0;
}

function detail(sel) {
  if (sel.type === 'theme') {
    const t = grove.themes.find((x) => x.name === sel.theme);
    const bridges = grove.bridges.filter((b) => b.a === t.name || b.b === t.name);
    const next = grove.read_next.filter((r) => r.theme === t.name);
    const recent = t.threads.flatMap((th) => th.notes).sort((a, b) => (grove.items[b].date || '').localeCompare(grove.items[a].date || '')).slice(0, 6);
    return [
      h('p', { class: 'd-kicker', style: `color:${t.color}` }, 'Theme'),
      h('h2', { class: 'd-title' }, t.name),
      t.about ? h('p', { class: 'd-about' }, t.about) : null,
      h('div', { class: 'd-stats' }, momentumChip(t.momentum), h('span', { class: 'chip' }, plural(t.notes, 'note')),
        h('span', { class: 'chip' }, `${t.books_read} read`), h('span', { class: 'chip' }, `${t.to_read.length} to read`),
        t.last ? h('span', { class: 'chip' }, `last ${t.last}`) : null),
      t.balance === 'reading-not-writing' ? h('p', { class: 'd-note' }, `You read more about this than you write: ${t.books_read} books read, ${plural(t.notes, 'note')}.`) : null,
      t.balance === 'writing-not-reading' ? h('p', { class: 'd-note' }, `You write about this without reading on it: ${plural(t.notes, 'note')}, no books read.`) : null,
      h('p', { class: 'd-section' }, 'Threads'),
      h('ul', { class: 'd-list' }, t.threads.map((th) => h('li', {}, h('button', { type: 'button', on: { click: () => select({ type: 'thread', theme: t.name, thread: th.name }) } },
        th.name, h('span', { class: 'sub' }, `${plural(th.notes.length, 'note')} · ${plural(th.books.length, 'book')} · ${th.momentum}`))))),
      bridges.length ? h('p', { class: 'd-section' }, 'Bridges') : null,
      bridges.length ? h('ul', { class: 'd-list' }, bridges.map((b) => h('li', {}, h('button', { type: 'button', on: { click: () => select({ type: 'bridge', bridge: [b.a, b.b] }) } },
        `${b.a} ↔ ${b.b}`, h('span', { class: 'sub' }, plural(b.count, 'note')))))) : null,
      next.length ? h('p', { class: 'd-section' }, 'Next from your to-read shelf') : null,
      next.length ? h('ul', { class: 'd-list' }, next.map((r) => itemButton(r.book))) : null,
      recent.length ? h('p', { class: 'd-section' }, 'Most recent notes') : null,
      h('ul', { class: 'd-list' }, recent.map(itemButton)),
      h('button', { class: 'ghost copy', type: 'button', on: { click: () => copyPost(t) } }, 'Copy as blyg post'),
    ];
  }
  if (sel.type === 'voice') {
    const v = grove.voices.find((x) => x.origin === sel.voice);
    return [
      h('p', { class: 'd-kicker' }, 'Another blyg'),
      h('h2', { class: 'd-title' }, v.source),
      h('p', { class: 'd-about' }, `Your writing quotes or answers it ${v.count === 1 ? 'once' : `${v.count} times`}.`),
      h('a', { class: 'd-link', href: v.origin, target: '_blank', rel: 'noopener' }, v.origin.replace(/^https?:\/\//, '')),
      h('p', { class: 'd-section' }, 'Where you quote it'),
      h('ul', { class: 'd-list' }, Object.entries(v.themes).map(([name, n]) => h('li', {},
        h('button', { type: 'button', on: { click: () => select({ type: 'theme', theme: name }) } }, name, h('span', { class: 'sub' }, plural(n, 'quote')))))),
      h('p', { class: 'd-section' }, 'Your items that quote it'),
      h('ul', { class: 'd-list' }, v.items.map(itemButton)),
    ];
  }
  if (sel.type === 'thread') {
    const t = grove.themes.find((x) => x.name === sel.theme);
    const th = t.threads.find((x) => x.name === sel.thread);
    return [
      h('p', { class: 'd-kicker' }, h('button', { class: 'link', type: 'button', on: { click: () => select({ type: 'theme', theme: t.name }) } }, t.name), ' · thread'),
      h('h2', { class: 'd-title' }, th.name),
      th.about ? h('p', { class: 'd-about' }, th.about) : null,
      h('div', { class: 'd-stats' }, momentumChip(th.momentum), h('span', { class: 'chip' }, plural(th.notes.length, 'note')), h('span', { class: 'chip' }, plural(th.books.length, 'book'))),
      th.notes.length ? h('p', { class: 'd-section' }, 'Notes') : null,
      h('ul', { class: 'd-list' }, th.notes.map(itemButton)),
      th.books.length ? h('p', { class: 'd-section' }, 'Books') : null,
      h('ul', { class: 'd-list' }, th.books.map(itemButton)),
    ];
  }
  if (sel.type === 'bridge') {
    const b = grove.bridges.find((x) => sel.bridge.includes(x.a) && sel.bridge.includes(x.b));
    return [
      h('p', { class: 'd-kicker' }, 'Bridge'),
      h('h2', { class: 'd-title' }, `${b.a} ↔ ${b.b}`),
      h('p', { class: 'd-about' }, `${plural(b.count, 'note')} connect these two themes, by linking across them or by sitting in both.`),
      h('ul', { class: 'd-list' }, b.items.map(itemButton)),
    ];
  }
  const it = grove.items[sel.item];
  const reason = grove.read_next.find((r) => r.book === sel.item);
  const where = it.theme
    ? h('p', { class: 'd-kicker' }, h('button', { class: 'link', type: 'button', on: { click: () => select({ type: 'theme', theme: it.theme }) } }, it.theme), ` · ${it.thread}`)
    : h('p', { class: 'd-kicker' }, 'Not yet placed');
  if (it.kind === 'book') {
    return [where, h('h2', { class: 'd-title' }, it.title), h('p', { class: 'd-about' }, it.author),
      h('div', { class: 'd-stats' }, h('span', { class: 'chip' }, it.shelf), it.rating ? h('span', { class: 'chip' }, '★'.repeat(it.rating)) : null),
      reason ? h('p', { class: 'd-note' }, `Suggested because: ${reason.reason}.`) : null];
  }
  return [where, h('h2', { class: 'd-title' }, it.title),
    h('div', { class: 'd-stats' }, h('span', { class: 'chip' }, it.date || 'undated'), ...(it.tags || []).map((t) => h('span', { class: 'chip' }, `#${t}`)),
      it.also ? h('span', { class: 'chip active' }, `also ${it.also}`) : null),
    h('p', { class: 'd-snippet' }, it.snippet),
    it.url ? h('a', { class: 'd-link', href: it.url, target: '_blank', rel: 'noopener' }, 'Open the original') : it.path ? h('p', { class: 'muted small' }, it.path) : null];
}

// A theme as a draft post for your blyg: items from your blyg are quoted with the
// protocol's own transclusion directive, so your client bakes them in on publish.
async function copyPost(t) {
  const lines = [`# ${t.name}`, ''];
  if (t.about) lines.push(t.about, '');
  lines.push(`${plural(t.notes, 'note')} so far; ${t.books_read} ${t.books_read === 1 ? 'book' : 'books'} read on it.`, '');
  for (const th of t.threads) {
    if (!th.notes.length) continue;
    lines.push(`## ${th.name}`, '');
    for (const id of th.notes.slice(0, 3)) {
      const it = grove.items[id];
      lines.push(it.blyg_id ? `![[${it.blyg_id}]]` : `- ${it.title}`, '');
    }
  }
  const text = lines.join('\n').replace(/\n{3,}/g, '\n\n').trim() + '\n';
  try {
    await navigator.clipboard.writeText(text);
    toast('Copied. Paste it into your blyg client to publish.');
  } catch {
    toast('Could not reach the clipboard here.', true);
  }
}

// ------------------------------------------------------------------ chrome

function setupChrome() {
  $('#detail-close').addEventListener('click', () => select(null));
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('#settings').open) select(null); });
  $('#add-btn').addEventListener('click', async () => {
    await loadModels();
    $('#cancel-add').hidden = false;
    show('welcome');
  });
  $('#use-mine').addEventListener('click', () => $('#add-btn').click());
  $('#regrow-btn').addEventListener('click', () => runGrow(false).catch((e) => toast(e.message, true)));
  $('#settings-btn').addEventListener('click', async () => {
    await loadModels();
    $('#settings').showModal();
  });
  let saved = Promise.resolve();
  $('#settings').addEventListener('close', () => {
    saved = (async () => {
      try {
        const choice = readModelChoice($('#settings-models'));
        await api('/api/settings', choice);
        models.settings = choice;
        modelOptions($('#model-options'));
      } catch (err) {
        toast(err.message, true);
      }
    })();
  });
  $('#rethink-btn').addEventListener('click', async () => {
    $('#settings').close();
    await saved;
    runGrow(true).catch((e) => toast(e.message, true));
  });
  $('#reset-btn').addEventListener('click', async () => {
    if (!confirm('Delete your library, themes and settings from this computer? Your original files are not touched.')) return;
    await api('/api/reset', {});
    location.reload();
  });
}

async function boot() {
  setupWelcome();
  setupChrome();
  setInterval(() => api('/api/ping').catch(() => {}), 30000);
  const state = await api('/api/state');
  await loadModels();
  libraryReady = state.library.notes + state.library.books > 0 && !state.library.sample;
  updateGrowButton();
  if (state.has_grove) await openGrove();
  else show('welcome');
}

boot().catch((err) => toast(err.message, true));
