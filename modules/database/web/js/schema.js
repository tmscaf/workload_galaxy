// Copyright (C) 2026 Troy Scafuro
// SPDX-License-Identifier: AGPL-3.0-only

import { icon, number, legend } from './views.js';

export const modes = ['Structure', 'Activity', 'Contention', 'Latency'];
const time = (tick, seconds) => new Date(tick * seconds * 1000).toLocaleTimeString([], { hour12: false });
const duration = (ms) => (ms >= 1000 ? (ms / 1000).toFixed(1) + ' s' : ms + ' ms');
const ops = (t) => t.reads + t.writes;
const rate = (t) => ops(t) / t.baseline;
const label = (id) => id.split('.')[1];
const txName = (t) => 'TX ' + t.id;
const ramp = (v, warn, hot) => (v >= hot ? 'critical' : v >= warn ? 'warning' : 'ok');

function status(t, mode) {
  if (mode === 'Activity') return ramp(rate(t), 2, 5);
  if (mode === 'Contention') return ramp(t.waiting, 1, 5);
  if (mode === 'Latency') return ramp(t.p95, 100, 300);
  return 'ok';
}

function metric(t, mode) {
  if (mode === 'Activity') return rate(t).toFixed(1) + '× usual';
  if (mode === 'Latency') return number(t.p95) + ' ms';
  return t.waiting ? t.waiting + ' waiting' : 'No waits';
}

// A simulated transaction waits for one owner. Follow transaction IDs, never a schema link.
function chain(transactions, id) {
  const byId = new Map(transactions.map((t) => [t.id, t]));
  const result = [];
  while (byId.has(id)) {
    const tx = byId.get(id);
    result.push(tx);
    byId.delete(id);
    id = tx.waitsFor;
  }
  return result;
}

function tracePanel(path, transactions) {
  const root = path.at(-1);
  const choices = transactions
    .filter((t) => t.waitsFor)
    .map(
      (t) =>
        `<option value="${t.id}" ${path[0].id === t.id ? 'selected' : ''}>${txName(t)} · ${label(t.table)} · ${duration(t.waitMs)}</option>`,
    );
  return `<div class="chain">
    <div class="row">
      <div class="inline"><strong>Waiting transaction</strong>
        <select aria-label="Waiting transaction" id="waiter">${choices.join('')}</select></div>
      <button class="action" data-clear-trace>Clear trace</button>
    </div>
    <div class="steps">${path
      .map(
        (t) => `<div><strong>${txName(t)} · ${t.owner}</strong>
      <small>${t.waitsFor ? 'Waiting ' + duration(t.waitMs) + ' on ' + label(t.table) : 'Root blocker · ' + label(t.table) + ' locked for ' + duration(t.heldMs)}</small>
      </div>`,
      )
      .join('<span class="arrow">→</span>')}</div>
    <div class="traceAction"><code>${txName(root)} &nbsp; ${root.query}</code>
      <button class="action" data-node="${root.table}" data-issue="locks">Troubleshoot ${label(root.table)} →</button></div>
  </div>`;
}

function workload(nodes, mode, transactions, path) {
  if (path.length) return tracePanel(path, transactions);
  if (mode === 'Structure') return legend(null, true);
  const by = (n) => (mode === 'Activity' ? ops(n.table) : mode === 'Latency' ? n.table.p95 : n.table.waiting);
  const top = nodes.reduce((a, b) => (by(a) >= by(b) ? a : b));
  const t = top.table;
  const count = transactions.filter((tx) => tx.waitsFor).length;
  const longest = Math.max(0, ...transactions.map((tx) => tx.waitMs || 0));
  if (mode === 'Contention') {
    const waiter =
      transactions.find(
        (tx) => tx.waitsFor && transactions.some((other) => other.id === tx.waitsFor && other.waitsFor),
      ) || transactions.find((tx) => tx.waitsFor);
    return count
      ? `<strong class="alert">${count} waiting · ${new Set(transactions.map((t) => t.waitsFor).filter(Boolean)).size} blocking</strong>
        <span>Oldest wait ${duration(longest)}</span><button class="action" data-follow="${waiter.id}">Follow blocker →</button>`
      : `<span>No lock waits in ${top.namespace}</span><button class="action" data-incident="inventory">Try inventory lock →</button>`;
  }
  if (mode === 'Latency')
    return `<strong>Highest p95 · ${top.name} &nbsp; ${number(t.p95)} ms</strong>
    <span>Amber ≥100 ms &nbsp; · &nbsp; Red ≥300 ms</span>`;
  return `<strong>Busiest · ${top.name} &nbsp; ${number(ops(t))} ops/s</strong>
    <span>Amber ≥2× &nbsp; · &nbsp; Red ≥5× usual load</span>`;
}

function spark(history) {
  const totals = history.map(([r, w]) => r + w);
  const max = Math.max(1, ...totals);
  const path = totals.map((v, i) => `${i ? 'L' : 'M'}${i * 3},${(19 - (v * 18) / max).toFixed(1)}`).join(' ');
  return `<svg viewBox="0 0 177 20" class="spark" preserveAspectRatio="none" aria-label="Table activity, last five minutes">
    <path d="${path} V20 H0Z" fill="currentColor" opacity=".12"/>
    <path d="${path}" fill="none" stroke="currentColor" stroke-width="1.4" vector-effect="non-scaling-stroke"/></svg>`;
}

function card(n, mode, edges, path, selected, compact) {
  const t = n.table;
  const structure = mode === 'Structure';
  const role = path.length
    ? n.id === path.at(-1).table
      ? 'root'
      : path.some((tx) => tx.table === n.id)
        ? 'dependent'
        : 'unrelated'
    : '';
  const classes = [status(t, mode), role, selected === n.id ? 'selected' : ''].join(' ');
  if (compact) {
    const value =
      structure || (mode === 'Contention' && !t.waiting)
        ? ''
        : mode === 'Activity'
          ? number(ops(t)) + ' ops/s'
          : metric(t, mode);
    const hint = [
      n.id,
      number(ops(t)) + ' ops/s',
      metric(t, 'Activity'),
      number(t.p95) + ' ms p95',
      t.waiting + ' waiting',
    ].join(' · ');
    return `<button class="${classes}" data-node="${n.id}" title="${structure ? n.id + ' · ' + t.columns.join(', ') : hint}">
       <span class="miniName${n.name.length > 11 ? ' long' : ''}">${n.name}</span>
       <span class="miniMetric">${role === 'root' ? 'Root blocker' : value}</span>
    </button>`;
  }
  const columns = t.columns
    .map((col) => {
      const link = edges.find((e) => e.source === n.id && e.column === col);
      const tag =
        col === 'id'
          ? 'PK'
          : link?.type === 'foreign'
            ? 'FK'
            : link?.type === 'observed'
              ? 'JOIN'
              : link
                ? '?'
                : '';
      return `<span class="row col" data-col="${col}">${col}<small>${tag}</small></span>`;
    })
    .join('');
  const metrics = `<span class="metrics">
      ${spark(t.history)}
      <span class="row"><span class="reads">${number(t.reads)} R/s</span><span class="writes">${number(t.writes)} W/s</span><span>${number(t.p95)} ms p95</span></span>
      <span class="row queue"><span>${t.waiting} waiting · ${t.blockers} blocking</span><span>${t.oldestMs ? duration(t.oldestMs) + ' oldest' : '—'}</span></span>
    </span>`;
  return `<button class="${classes}" data-node="${n.id}">
    <span class="head inline">${icon('table')}${n.name}<small>${role === 'root' ? 'Root blocker' : structure ? '' : metric(t, mode)}</small></span>
    ${structure ? '' : metrics}${columns}</button>`;
}

function timeline(data, playback) {
  const { points, seconds } = playback.timeline;
  const tick = data.sample.tick;
  const max = Math.max(...points.map((p) => p[1]));
  const bars = points
    .map(
      ([, value, waits], i) =>
        `<rect x="${i}" y="${100 - (value / max) * 98}" width=".83" height="${(value / max) * 98}" fill="${waits ? '#ff4d6d' : '#4fd1ff'}" />`,
    )
    .join('');
  const ranges = [
    [5, '5m'],
    [15, '15m'],
    [60, '1h'],
    [360, '6h'],
    [1440, '24h'],
  ];
  return `<div class="timeline">
    <div class="row">
      <div class="inline">
        <button class="action ${playback.live ? 'now' : ''}" data-live>● Live</button>
        <button class="action" data-replay>${playback.playing ? 'Ⅱ Pause' : '▶ Replay'}</button>
        <time>${time(tick, seconds)}</time>
      </div>
      <small>Server ops/s · <span class="alert">Red = lock waits</span></small>
      <div class="tabbar">${ranges.map(([v, l]) => `<button class="${v === playback.minutes ? 'active' : ''}" data-range="${v}">${l}</button>`).join('')}</div>
    </div>
    <div class="scrub">
      <svg viewBox="0 0 ${points.length} 100" preserveAspectRatio="none">${bars}</svg>
      <input id="sampleTime" aria-label="Sample time" type="range" min="${points[0][0]}" max="${points.at(-1)[0]}" value="${tick}" aria-valuetext="${time(tick, seconds)}">
    </div>
    <div class="row"><small>${time(points[0][0], seconds)}</small><small>Simulated · ${(points[1][0] - points[0][0]) * seconds}s samples</small><small>${time(points.at(-1)[0], seconds)}</small></div>
  </div>`;
}

export function schema(data, playback) {
  const { db, all, groups, edges, sample, selected } = data;
  const target = db || sample.db;
  const nodes = all.filter((n) => n.namespace === target);
  const color = groups.find((g) => g.name === target).color;
  const transactions = sample.transactions.filter((t) => t.table.startsWith(target + '.'));
  const path = chain(transactions, playback.trace);
  const mode = playback.mode;
  const large = !!nodes[0].table.area;
  const compact = large && !playback.expanded;
  const layout = large
    ? `<div class="tabbar">
     <button data-layout="overview" aria-pressed="${compact}" class="${compact ? 'active' : ''}">Overview</button>
     <button data-layout="cards" aria-pressed="${!compact}" class="${compact ? '' : 'active'}">Full cards</button>
   </div>`
    : '';
  const sampleUrl = new URLSearchParams(location.search);
  for (const key of ['db', 'id', 'mode', 'incident', 'titan', 'layout']) sampleUrl.delete(key);
  sampleUrl.set('view', 'schema');
  if (!large) {
    sampleUrl.set('titan', '1');
    sampleUrl.set('incident', 'auction');
  }
  const switcher = `<a class="dataset" href="?${sampleUrl}">${large ? '← Small samples' : 'Titan · 100 tables →'}</a>`;
  const dbButtons = groups.map(
    (g) => `<button data-db="${g.name}" class="${target === g.name ? 'active' : ''}">${g.name}</button>`,
  );
  const modeButtons = modes.map(
    (m) =>
      `<button data-mode="${m}" aria-pressed="${m === mode}" class="${m === mode ? 'active' : ''}">${m}</button>`,
  );
  const choices = playback.timeline.jumps.map((j) => `<option value="${j.key}">${j.label}</option>`);
  const cards = nodes
    .map((n, i) => {
      const area = n.table.area;
      const areaLabel = area && nodes[i - 1]?.table.area !== area ? `<span class="areaLabel">${area}</span>` : '';
      return areaLabel + card(n, mode, edges, path, selected, compact);
    })
    .join('');
  return `<div class="schemaView ${large ? 'wideSchema' : ''}" data-target="${target}" data-overlay="${mode}">
    <div class="row schemaHead"><div class="inline"><h1>Schema</h1>${large ? `<strong class="datasetTitle">${target} · ${nodes.length} tables</strong>` : ''}</div>
      <div class="inline samples">${large ? layout : `<div class="tabbar">${dbButtons.join('')}</div>`}${switcher}</div></div>
    <div class="row modebar"><div class="tabbar">${modeButtons.join('')}</div>
      <label>Scenario <select aria-label="Jump to scenario" id="incident"><option value="">${sample.label} · ${playback.live ? 'Live' : playback.playing ? 'Replay' : 'Paused'}</option>${choices.join('')}</select></label>
    </div>
    <div class="row summary">${workload(nodes, mode, transactions, path)}</div>
    <div class="scroll"><div class="schema ${compact ? 'compact' : ''}" style="--c:${color}"><svg></svg>
      ${cards}</div></div>
    ${mode === 'Structure' ? '' : `<div class="schemaKey">${legend(null, true)}<span>${mode === 'Contention' ? '<b class="alert">→ Waits for</b> · ' : ''}${compact ? edges.length + ' relationships' : '<b class="reads">R/s reads</b> · <b class="writes">W/s writes</b> · 5 min trend'}</span></div>`}
    ${timeline(data, playback)}</div>`;
}

export function connectors(root, data, playback) {
  const svg = root.querySelector('.schema>svg');
  if (!svg) return;
  const origin = svg.getBoundingClientRect();
  const links = [];
  const mode = playback.mode;
  const byId = new Map(data.nodes.map((n) => [n.id, n.table]));
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const grid = svg.parentElement;
  const compact = grid.classList.contains('compact');
  const wide = grid.closest('.wideSchema');
  const style = getComputedStyle(grid);
  const gap = parseFloat(style.columnGap);
  const laneOffset = parseFloat(style.rowGap) / 2;
  const cards = new Map([...grid.querySelectorAll('button[data-node]')].map((el) => [el.dataset.node, el]));
  const selected = grid.querySelector('.selected')?.dataset.node;
  const col = (id, name) => {
    const el = cards.get(id);
    return (compact ? el : el?.querySelector(`[data-col="${name}"]`))?.getBoundingClientRect();
  };
  for (const e of data.edges) {
    const a = col(e.source, e.column),
      b = col(e.target, 'id');
    if (!a || !b) continue;
    const y = a.top + a.height / 2 - origin.top,
      v = b.top + b.height / 2 - origin.top;
    const right = b.left > a.left + 3,
      vertical = Math.abs(b.left - a.left) < 3;
    let x = (right ? a.right : a.left) - origin.left;
    let u = (right || vertical ? b.left : b.right) - origin.left;
    const sameRow = Math.abs(cards.get(e.source).offsetTop - cards.get(e.target).offsetTop) < 2;
    const mid = vertical ? x - Math.min(16, gap / 2) : sameRow ? (x + u) / 2 : (x + u) / 2 + 10;
    let path = `M${x} ${y}H${mid}V${v}H${u}`;
    const focus = selected === e.source || selected === e.target;
    if (wide && !vertical && (!sameRow || Math.abs(x - u) > gap + 2)) {
      // Route past intervening cards in the gutters, never through their labels.
      const turn = ((right ? 1 : -1) * gap) / 2;
      const lane = cards.get(e.source).getBoundingClientRect().top - origin.top - laneOffset;
      path = `M${x} ${y}H${x + turn}V${lane}H${u - turn}V${v}H${u}`;
    } else if (!wide && vertical && x < 20) {
      x += a.width;
      u += b.width;
      path = `M${x} ${y}h18V${v}H${u}`;
    }
    const dash = e.type === 'observed' ? '6 4' : e.type === 'inferred' ? '2 5' : '';
    const source = byId.get(e.source);
    const delay = mode === 'Latency' && source.p95 >= 100;
    const color = wide && focus ? '#b5f0ff' : delay ? '#ffb547' : 'var(--c)';
    // Only observed joins carry illustrative flow. Schema links never imply a lock dependency.
    const busy = (!wide || !selected || focus) && e.flow && ['Activity', 'Latency'].includes(mode);
    const particles =
      busy && !reduced
        ? [e.flow.reads, e.flow.writes]
            .map((n, i) => {
              const seconds = (3 / (1 + Math.min(6, n / 160))).toFixed(2);
              const power = Math.min(1, 0.35 + Math.sqrt(n / 550));
              const tint = delay ? '#ffb547' : i ? '#b091ff' : '#65ceff';
              return `<circle r="${2 + power * 1.6}" opacity="${power}" fill="${tint}" stroke="none" style="filter:drop-shadow(0 0 4px ${tint})"><animateMotion path="${path}" dur="${seconds}s" begin="-${i + 0.3}s" repeatCount="indefinite"/></circle>`;
            })
            .join('')
        : '';
    let opacity = busy ? 1 : wide ? 0.33 : 0.67;
    if (wide && selected) opacity = focus ? 1 : 0.1;
    if (playback.trace) opacity = 0.18;
    links.push(`<g stroke="${color}" fill="${color}" opacity="${opacity}"><title>${e.details[0]}</title>
      <path d="${path}" fill="none" stroke-width="${busy ? 1.5 + Math.min(2, (e.flow.reads + e.flow.writes) / 500) : 1.4}" stroke-dasharray="${dash}"/>
      <circle cx="${x}" cy="${y}" r="${compact ? 1.6 : 3}"/><circle cx="${u}" cy="${v}" r="${compact ? 1.6 : 3}"/>${particles}</g>`);
  }
  if (mode === 'Contention') {
    const tx = data.sample.transactions;
    const trace = chain(tx, playback.trace);
    const drawn = new Set();
    for (const waiter of trace.length ? trace : tx) {
      const owner = tx.find((t) => t.id === waiter.waitsFor);
      if (!owner || owner.table === waiter.table || drawn.has(waiter.table)) continue;
      const box = (id) => cards.get(id)?.getBoundingClientRect();
      const a = box(waiter.table),
        b = box(owner.table);
      if (!a || !b) continue;
      drawn.add(waiter.table);
      const vertical = Math.abs(a.left - b.left) < 2;
      const right = b.left > a.left;
      const x = (vertical ? a.left + a.width / 2 : right ? a.right : a.left) - origin.left;
      const y = (vertical ? a.bottom : a.top + (compact ? a.height / 2 : 45)) - origin.top;
      const d = vertical
        ? `M${x} ${y}V${b.top - origin.top - 4}`
        : `M${x} ${y}H${(right ? b.left - 2 : b.right + 2) - origin.left}`;
      links.push(`<defs><marker id="lockEnd" markerWidth="7" markerHeight="7" refX="6" refY="3" orient="auto"><path d="M0 0 L6 3 L0 6Z" fill="#ff4d6d"/></marker></defs>
       <path class="waitEdge" stroke="#ff4d6d" stroke-width="2" marker-end="url(#lockEnd)" d="${d}"/>`);
    }
  }
  svg.innerHTML = links.join('');
}
