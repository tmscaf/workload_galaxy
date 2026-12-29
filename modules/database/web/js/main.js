// Copyright (C) 2026 Troy Scafuro
// SPDX-License-Identifier: AGPL-3.0-only

import { copyCheck } from './guide.js';
import { connectors, modes, schema } from './schema.js';
import { MapScene } from './scene.js';
import { icon, number, size, legend, dbColors, overview, details, activity, triage, dot } from './views.js';

const $ = (selector) => document.querySelector(selector);
const params = new URLSearchParams(location.search);
const titan = params.get('titan') === '1';
const views = ['galaxy', 'strata', 'schema', 'activity', 'triage'];
const state = {
  view: views.find((v) => v === params.get('view')) || 'galaxy',
  db: params.get('db') || '',
  selected: params.get('id'),
  sort: 'reads',
  desc: true,
  severity: 'All',
};
const page = $('#page'),
  detail = $('#detail'),
  input = $('#find'),
  results = $('#results');
let graph,
  latest,
  timeline,
  playbackTimer,
  request = 0,
  dragging = false;
const playback = {
  mode: modes.find((m) => m.toLowerCase() === params.get('mode')) || 'Activity',
  expanded: params.get('layout') === 'cards',
  minutes: 5,
  live: true,
  playing: false,
  trace: null,
  timeline: null,
};
const post = (msg) => {
  if (window.parent !== window) window.parent.postMessage({ source: 'database-galaxy', ...msg }, '*');
};
const scene = new MapScene(
  $('canvas'),
  pick,
  (db) => change(state.view, db),
  (node, e, hint) => {
    const tip = $('#tip');
    tip.hidden = !node;
    if (!node) return;
    tip.innerHTML = `<strong>${node.id}</strong><br><small>${size(node.table.mb)} · ${number(node.table.reads + node.table.writes)} ops/s · ${node.table.p95} ms p95</small>`;
    if (hint) {
      const row = document.createElement('div');
      row.textContent = hint === 'Query pattern' ? node.table.query : hint;
      tip.append(row);
    }
    tip.style.left = Math.max(4, Math.min(scene.w - tip.offsetWidth - 6, e.offsetX + 14)) + 'px';
    tip.style.top = Math.max(4, e.offsetY - tip.offsetHeight - 12) + 'px';
  },
);
document
  .querySelectorAll('[data-icon]')
  .forEach((el) => el.insertAdjacentHTML('afterbegin', icon(el.dataset.icon)));
$('nav').innerHTML = views
  .map(
    (v) =>
      `<button data-view="${v}">${icon(v)}${v[0].toUpperCase() + v.slice(1)}${v === 'triage' ? '<span id="badge"></span>' : ''}</button>`,
  )
  .join('');
if (params.get('embed') === '1') document.body.classList.add('embed');
function motionLabel() {
  $('#motion').innerHTML = icon(scene.play ? 'pause' : 'play') + (scene.play ? 'Pause' : 'Play');
  $('#motion').title = scene.play ? 'Pause map animation' : 'Animate map';
}
motionLabel();

function sync() {
  for (const [name, value] of Object.entries({
    view: state.view,
    db: state.db,
    id: state.selected,
    mode: state.view === 'schema' ? playback.mode.toLowerCase() : null,
    incident: playback.incident,
    layout: titan && playback.expanded ? 'cards' : null,
  })) {
    if (value) params.set(name, value);
    else params.delete(name);
  }
  history.replaceState(null, '', '?' + params);
}

function render(refresh = false) {
  if (!graph) return;
  const groups = graph.namespaces.map((g, i) => ({ name: g.name, color: dbColors[i] }));
  // Resolve deep links and shell selections to names from the current snapshot.
  state.db = groups.find((g) => g.name === state.db)?.name || '';
  const inScope = (n) => !state.db || n.namespace === state.db;
  const all = graph.nodes
    .filter((n) => n.table)
    .sort((a, b) => a.namespace.localeCompare(b.namespace) || a.table.position - b.table.position);
  const tables = all.filter(inScope);
  const current = tables.find((n) => n.id === state.selected);
  state.selected = current?.id || null;
  const data = {
    ...state,
    groups,
    tables,
    all,
    sample: graph.sample,
    edges: graph.edges,
    server: graph.cluster.name,
    findings: graph.findings.filter(inScope),
  };
  const map = ['galaxy', 'strata'].includes(state.view);
  $('#space').hidden = !map;
  page.hidden = map;
  const priorDatabase = page.querySelector('.schemaView')?.dataset.target;
  const previous = page.querySelector('.scroll');
  const scroll = previous?.scrollLeft || 0;
  const scrollTop = previous?.scrollTop || 0;
  const top = page.scrollTop,
    side = detail.scrollTop,
    rail = $('#rail').scrollTop;
  const focus = refresh ? document.activeElement : null;
  const focusKey =
    focus?.closest('#page, #detail, #rail') &&
    [...focus.attributes].find((a) => a.name.startsWith('data-') || a.name === 'id');
  const focusArea = focus?.closest('#page, #detail, #rail');
  if (!refresh) {
    $('#tip').hidden = true;
    $('nav')
      .querySelectorAll('button')
      .forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.view === state.view);
        btn.setAttribute('aria-pressed', btn.dataset.view === state.view);
      });
    $('#legend').innerHTML = legend(scene.mode, false, state.view);
    sync();
  }
  $('#badge').textContent = new Set(data.findings.map((f) => f.subject)).size;
  $('#rail').innerHTML = overview(data);
  $('#rail').scrollTop = rail;
  detail.hidden = !current;
  if (map) {
    if (!refresh) scene.resize();
  } else {
    if (state.view === 'schema') {
      page.innerHTML = schema(data, playback);
      connectors(page, graph, playback);
    } else page.innerHTML = state.view === 'triage' ? triage(data) : activity(data);
    const scroller = page.querySelector('.scroll');
    if (scroller) scroller.scrollTo(scroll, scrollTop);
    page.scrollTop = top;
    const schemaView = page.querySelector('.schemaView');
    if (
      schemaView &&
      ((current && !refresh) || priorDatabase !== schemaView.dataset.target || playback.trace || playback.jumpFocus)
    ) {
      const hot =
        schemaView.querySelector('.schema .selected') ||
        schemaView.querySelector('.schema .root') ||
        schemaView.querySelector('.schema .critical,.schema .warning');
      const viewport = schemaView.querySelector('.scroll');
      if (hot) {
        viewport.scrollLeft +=
          hot.getBoundingClientRect().left -
          viewport.getBoundingClientRect().left -
          (viewport.clientWidth - hot.offsetWidth) / 2;
        viewport.scrollTop +=
          hot.getBoundingClientRect().top -
          viewport.getBoundingClientRect().top -
          (viewport.clientHeight - hot.offsetHeight) / 2;
      } else viewport.scrollTo(0, 0);
      playback.jumpFocus = false;
    }
  }
  scene.update({ ...data, groups: groups.filter((g) => !state.db || g.name === state.db) });
  if (current) {
    const before = detail.querySelector('.guide');
    const expanded =
      refresh && before ? [...before.querySelectorAll('details[open] summary')].map((s) => s.dataset.step) : [];
    detail.innerHTML = details(current, data);
    const after = detail.querySelector('.guide');
    if (after && after.dataset.category === before?.dataset.category) {
      for (const key of expanded) after.querySelector('summary[data-step="' + key + '"]').parentElement.open = true;
    }
    detail.scrollTop = side;
  }
  if (focusKey)
    focusArea.querySelector(`[${focusKey.name}="${CSS.escape(focusKey.value)}"]`)?.focus({ preventScroll: true });
}

function pick(id, issue) {
  if (!graph) return;
  const node = graph.nodes.find((n) => n.id === id && n.table);
  if (node && (state.view === 'schema' || state.db) && node.namespace !== state.db) state.db = node.namespace;

  if (node && playback.playing) stopReplay();
  if (node && playback.trace && !graph.sample.transactions.some((t) => t.table === id)) playback.trace = null;
  scene.hover = null;
  state.selected = node?.id || null;
  state.issue = issue;
  document.body.classList.remove('open');
  render();
  detail.scrollTop = 0;
  post({ type: 'select', id: state.selected });
}

function change(view, db = state.db) {
  if (!views.includes(view)) return;
  if (view !== state.view || db !== state.db) {
    dragging = false;
    page.scrollTop = 0;
    playback.trace = null;
  }
  if (view !== 'schema') goLive(false);
  if (view === 'schema' && !playback.live) stopReplay();
  Object.assign(state, { view, db, selected: null, severity: 'All' });
  scene.hover = null;

  document.body.classList.remove('open');
  render();
  post({ type: 'view', view });
}

document.addEventListener('click', (e) => {
  const el = e.target.closest('button,[data-node]');
  if (!e.target.closest('.search')) results.hidden = true;
  if (e.target.closest('main')) document.body.classList.remove('open');
  if (!el) return;
  const d = el.dataset;
  if (d.copy) return copyCheck(el);
  if (d.layout) {
    playback.expanded = d.layout === 'cards';
    playback.jumpFocus = true;
    render(true);
    sync();
  } else if (d.mode) {
    playback.mode = d.mode;
    playback.trace = null;
    state.selected = null;
    render();
  } else if (d.follow) follow(Number(d.follow));
  else if (d.clearTrace !== undefined) {
    playback.trace = null;
    render();
  } else if (d.live !== undefined) goLive();
  else if (d.replay !== undefined) toggleReplay();
  else if (d.range) range(Number(d.range));
  else if (d.incident) jump(d.incident);
  else if (d.view) change(d.view, d.show);
  else if (d.node) {
    pick(d.node, d.issue);
    input.value = '';
    results.hidden = true;
    input.blur();
  } else if (d.issue) {
    state.issue = d.issue;
    render();
    detail.querySelector('button[data-issue="' + d.issue + '"]').focus({ preventScroll: true });
  } else if (d.db !== undefined) change(state.view, d.db);
  else if (d.severity) {
    state.severity = d.severity;
    state.selected = null;
    render();
  } else if (d.sort) {
    state.desc = d.sort === state.sort ? !state.desc : !['name', 'namespace'].includes(d.sort);
    state.sort = d.sort;
    render();
  } else if (d.zoom) scene.zoom(Number(d.zoom));
  else if (el.id === 'labels') {
    scene.labels = !scene.labels;
    el.setAttribute('aria-pressed', scene.labels);
    scene.dirty = true;
  } else if (el.id === 'motion') {
    scene.play = !scene.play;
    motionLabel();
  } else if (el.id === 'toggle') document.body.classList.toggle('open');
  else if (el.id === 'close') pick(null);
});
$('#color').onchange = (e) => {
  scene.mode = e.target.value;
  scene.dirty = true;
  $('#legend').innerHTML = legend(scene.mode, false, state.view);
};
function search() {
  if (!graph) return;
  const hits = graph.nodes
    .filter((n) => n.table && n.id.toLowerCase().includes(input.value.trim().toLowerCase()))
    .sort((a, b) => a.name.localeCompare(b.name));
  results.innerHTML =
    hits
      .map(
        (n, i) => `<button data-node="${n.id}" class="${i ? '' : 'active'}">
    ${dot(dbColors[graph.namespaces.findIndex((g) => g.name === n.namespace)])}${n.name}<small>${n.namespace}</small></button>`,
      )
      .join('') || 'No matching tables';
  results.hidden = false;
}
input.onfocus = input.oninput = search;
input.onkeydown = (e) => {
  const active = results.querySelector('.active');
  if (e.key === 'Enter') active?.click();
  if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
    e.preventDefault();
    const down = e.key === 'ArrowDown';
    const next = down
      ? active?.nextElementSibling || results.firstElementChild
      : active?.previousElementSibling || results.lastElementChild;
    active?.classList.remove('active');
    next?.classList.add('active');
    next?.scrollIntoView({ block: 'nearest' });
  }
};
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    if (!results.hidden) {
      results.hidden = true;
      input.blur();
    } else {
      document.body.classList.remove('open');
      pick(null);
    }
  }
  if (e.key === '/' && e.target !== input) {
    e.preventDefault();
    input.focus();
  }
});
new ResizeObserver(() => {
  if (graph && state.view === 'schema') connectors(page, graph, playback);
}).observe(page);
window.addEventListener('message', ({ source, data: m }) => {
  if (source !== window.parent || m?.type !== 'database-galaxy:command') return;
  if (m.command === 'select') pick(m.id);
  if (m.command === 'clear') pick(null);
  if (m.command === 'setView') change(m.view);
  if (['setGroups', 'setNamespaces'].includes(m.command)) change(state.view, (m.groups ?? m.namespaces)?.[0] || '');
});
// Replay reads a separate, deterministic sample. The module's live state keeps running.
async function read(path) {
  if (titan) {
    if (path === 'topology') path = 'demo/frame';
    path += (path.includes('?') ? '&' : '?') + 'titan=1';
  }
  const response = await fetch('api/v1/' + path, { cache: 'no-store' });
  if (!response.ok) throw Error(response.status);
  return response.json();
}

function failed(err) {
  console.error(err);
  $('#notice').textContent = 'Sample unavailable. Retrying…';
  $('#notice').hidden = false;
}

function stopReplay() {
  request++;
  clearTimeout(playbackTimer);
  playback.playing = false;
}

function goLive(draw = true) {
  stopReplay();
  playback.incident = null;
  playback.live = true;
  playback.trace = null;
  playback.timeline = timeline;
  graph = latest;
  if (draw) {
    state.selected = null;
    state.db = '';
    render();
  }
}

function follow(id) {
  const tx = graph.sample.transactions.find((t) => t.id === id);
  if (!tx) return;
  stopReplay();
  Object.assign(playback, { trace: id, mode: 'Contention', live: false });
  Object.assign(state, { view: 'schema', db: tx.table.split('.')[0], selected: null });
  render();
  page.scrollTop = 0;
}

async function seek(tick, playing = false, incident = null) {
  const token = ++request;
  playback.live = false;
  playback.trace = null;
  try {
    const frame = await read('demo/frame?tick=' + tick);
    if (token !== request) return;
    playback.incident = incident;
    graph = frame;
    const end = playback.timeline.points.at(-1)[0];
    if (tick >= end) playback.playing = false;
    render(true);
    sync();
    if (playing && playback.playing) playbackTimer = setTimeout(nextFrame, 800);
  } catch (err) {
    if (token !== request) return;
    goLive();
    failed(err);
  }
}
function nextFrame() {
  const { points } = playback.timeline;
  const next = points.find((p) => p[0] > graph.sample.tick) || points[0];
  seek(next[0], true);
}
function toggleReplay() {
  if (playback.playing) {
    stopReplay();
    render();
    return;
  }
  playback.playing = true;
  playback.jumpFocus = true;
  playback.trace = null;
  state.selected = null;
  state.db = '';
  nextFrame();
}
function jump(key, selected = null, mode = null) {
  const event = playback.timeline.jumps.find((j) => j.key === key);
  if (!event) return;
  stopReplay();
  state.db = event.db;
  state.selected = selected;
  state.issue = null;
  playback.jumpFocus = true;
  playback.mode =
    mode ||
    { inventory: 'Contention', auction: 'Contention', login: 'Activity', save: 'Latency' }[key] ||
    'Activity';
  seek(event.tick, false, key);
}
async function range(minutes) {
  stopReplay();
  const token = request;
  try {
    const window = await read('demo/timeline?minutes=' + minutes + '&end=' + latest.sample.tick);
    if (request !== token) return;
    playback.minutes = minutes;
    timeline = window;
    playback.timeline = window;
    if (graph.sample.tick < window.points[0][0]) goLive(false);
    render();
  } catch (err) {
    failed(err);
  }
}

page.addEventListener('input', (e) => {
  if (!e.target.matches('.scrub input')) return;
  dragging = true;
  stopReplay();
  page.querySelector('time').textContent = new Date(
    Number(e.target.value) * playback.timeline.seconds * 1000,
  ).toLocaleTimeString([], { hour12: false });
});
page.addEventListener('change', (e) => {
  if (e.target.id === 'incident') jump(e.target.value);
  else if (e.target.id === 'waiter') follow(Number(e.target.value));
  else if (e.target.matches('.scrub input')) {
    dragging = false;
    state.db = '';
    state.selected = null;
    playback.jumpFocus = true;
    seek(Number(e.target.value));
  }
});
page.addEventListener('pointercancel', () => {
  dragging = false;
});

async function poll() {
  try {
    const first = !graph;
    const next = await read('topology');
    const minutes = playback.minutes;
    const window = await read('demo/timeline?minutes=' + minutes + '&end=' + next.sample.tick);
    if (playback.minutes !== minutes) return;
    latest = next;
    timeline = window;
    if (
      playback.live &&
      !dragging &&
      !(CSS.supports('selector(select:open)') && page.querySelector('select:open'))
    ) {
      graph = latest;
      playback.timeline = window;
      render(!first);
    }
    $('#notice').hidden = true;
    if (first) {
      post({ type: 'ready', view: state.view });
      if (state.view === 'schema' && initialIncident) jump(initialIncident, initialTable, initialMode);
    }
  } catch (err) {
    failed(err);
  } finally {
    setTimeout(poll, 5000);
  }
}
const initialIncident = params.get('incident');
const initialTable = params.get('id');
const initialMode = params.has('mode') ? playback.mode : null;
poll();
