// Copyright (C) 2026 Troy Scafuro
// SPDX-License-Identifier: AGPL-3.0-only

import { guide } from './guide.js';

const icons = {
  galaxy: 'M21 12a9 9 0 1 1-9-9 6 6 0 1 1-6 6 4 4 0 1 1 4 4',
  strata: 'M2 7l10-5 10 5-10 5z M2 12l10 5 10-5 M2 17l10 5 10-5',
  schema: 'M8 2h8v6H8z M2 16h7v6H2z M15 16h7v6h-7z M12 8v4 M5 16v-4h14v4',
  activity: 'M2 12h5l3-9 4 18 3-9h5',
  triage: 'M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3z M12 9v4 M12 17h.01',
  search: 'M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0 M16 16l6 6',
  database: 'M3 6a9 3.5 0 1 0 18 0 9 3.5 0 1 0-18 0v12a9 3.5 0 1 0 18 0V6 M3 12a9 3.5 0 0 0 18 0',
  server: 'M3 3h18v7H3z M3 14h18v7H3z M7 6.5h.1 M7 17.5h.1',
  menu: 'M3 5h18 M3 12h18 M3 19h18',
  close: 'M5 5l14 14 M19 5L5 19',
  reset: 'M3 9V3 M3 9h6 M3 9a9 9 0 1 1 .5 7',
  plus: 'M5 12h14 M12 5v14',
  minus: 'M5 12h14',
  tag: 'M3 3h9l10 10-9 9L3 12z M8 8h.1',
  pause: 'M7 5v14 M17 5v14',
  play: 'M6 4v16l14-8z',
  next: 'M9 6l6 6-6 6',
  table: 'M3 4h18v16H3z M3 10h18 M3 15h18 M10 10v10',
};
export const icon = (id) =>
  `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-linejoin="round" stroke-linecap="round" stroke-width="1.8"><path d="${icons[id]}"/></svg>`;
export const number = (n) => n.toLocaleString('en-US');
export const size = (mb) => (mb < 1000 ? mb + ' MB' : (mb / 1000).toFixed(1) + ' GB');
export const dot = (color) => `<i class="dot" style="--c:${color}"></i>`;
export const dbColors = ['#65ceff', '#b091ff', '#52e5bd'];
const readColor = '#65ceff',
  writeColor = '#b091ff';
const relationship = { foreign: 'Foreign key', observed: 'Observed join', inferred: 'Inferred' };
const stat = (label, value) => `<div><strong>${value}</strong><small>${label}</small></div>`;
const key = (title, color) => `<span class="key">${dot(color)}${title}</span>`;
const total = (list) => list.reduce((a, b) => a + b, 0);

export function legend(mode, diagram = false, view) {
  const lines = Object.entries(relationship)
    .map(([type, title]) => `<span class="key"><i class="line ${type}"></i>${title}</span>`)
    .join('');
  if (diagram) return `<div class="legendline">${lines}</div>`;
  const colorKey =
    mode === 'Activity'
      ? key('≤260 ops/s', '#62deff') + key('261–550', '#c88aff') + key('>550', '#ff9c67')
      : (mode === 'Health' ? key('Healthy', '#a8ecff') : '') +
        key('Warning', 'var(--warning)') +
        key('Critical', 'var(--critical)');
  const types =
    view === 'strata' ? '<span class="query-key">⬡ Query</span><span class="index-key">⬢ Index</span>' : '';
  return `<div class="legendline"><span class="db-key">◇ Database</span>${types}<span>Table size = storage</span>${colorKey}</div>
    <div class="legendline">${lines}<span class="hint">Brighter trails = more activity</span></div>`;
}

export function chart(tables, id, large = false) {
  const history = tables[0].table.history.map((_, i) =>
    [0, 1].map((k) => total(tables.map((n) => n.table.history[i][k]))),
  );
  const [reads, writes] = history.at(-1);
  const max = Math.max(...history.flat()) * 1.08;
  const lines = [readColor, writeColor]
    .map((color, k) => {
      const path = history
        .map(
          (pair, i) =>
            (i ? 'L' : 'M') +
            ((i * 600) / (history.length - 1)).toFixed(1) +
            ' ' +
            (100 - (pair[k] * 100) / max).toFixed(1),
        )
        .join(' ');
      return `<defs><linearGradient id="${id}${k}" x2="0" y2="1"><stop stop-color="${color}" stop-opacity=".27"/><stop offset="1" stop-color="${color}" stop-opacity=".01"/></linearGradient></defs>
      <path d="${path}L600 100H0Z" fill="url(#${id}${k})"/>
      <path d="${path}" stroke="${color}" vector-effect="non-scaling-stroke" stroke-width="1.7" fill="none"/>`;
    })
    .join('');
  return `<div data-chart="${id}"><div class="row"><div class="rate">${number(reads + writes)} <small>ops/s</small></div><small>Last 5 min</small></div>
    <svg class="chart" role="img" aria-label="Reads and writes per second, last five minutes" viewBox="0 0 600 100" preserveAspectRatio="none">
    <path d="M0 25H600 M0 50H600 M0 75H600 M0 100H600" stroke="#2c3952" stroke-dasharray="4 6"/>${lines}</svg>
    ${large ? '<div class="row muted"><span>−5 min</span><span>−4 min</span><span>−3 min</span><span>−2 min</span><span>−1 min</span><span>Now</span></div><br>' : ''}
    <div class="row">${key('Reads ' + number(reads), readColor)}${key('Writes ' + number(writes), writeColor)}</div></div>`;
}

export function overview({ all, tables, groups, db, server, findings }) {
  const storage = (arr) => size(total(arr.map((n) => n.table.mb)));
  const choices = [{ name: '', color: 'var(--blue)' }, ...groups];
  return `<section>
    <div class="server">${icon('server')}<div><h3>${server}</h3><small>MySQL 8.0 · Simulated</small></div></div>
    <div class="stats">${stat('Tables', all.length)}${stat('Indexes', total(all.map((n) => n.table.indexes.length)))}${stat('Storage', storage(all))}</div>
    </section>
    <section><h2>${db || 'Server'} activity</h2>${chart(tables, 'rail')}</section>
    <section><h2>Databases</h2><div class="dblist">${choices
      .map(({ name, color }) => {
        const items = all.filter((n) => !name || n.namespace === name);
        return `<button data-db="${name}" style="--c:${color}" class="${db === name ? 'active' : ''}">
        ${icon(name ? 'database' : 'strata')}${name || 'All databases'}<small>${name ? storage(items) : groups.length}</small></button>`;
      })
      .join('')}</div></section>
    <section><h2>Needs attention · ${findings.length}</h2>
      ${findings
        .map(
          (
            f,
          ) => `<button class="hot" data-node="${f.subject}" data-issue="${f.category}">${dot('var(--' + f.severity + ')')}
        <span>${f.subjectName}<span class="muted">${f.category === 'queries' ? 'Slow lookup' : f.category === 'locks' ? 'Lock contention' : f.category === 'latency' ? 'High latency' : 'Storage growth'}</span></span>${icon('next')}</button>`,
        )
        .join('')}
    </section>`;
}

export function details(node, { findings, edges, groups, issue }) {
  const { table: t, namespace: db, id } = node;
  const links = edges.filter((e) => e.source === id || e.target === id);
  const color = groups.find((g) => g.name === db).color;
  return `<div class="row"><span class="inline" style="color:${color}">${icon('database')}${db}</span>
    <button id="close" title="Close details" aria-label="Close details">${icon('close')}</button></div>
    <h1>${node.name}</h1>
    <div class="stats">${stat('Storage', size(t.mb))}${stat('Rows', Intl.NumberFormat('en', { notation: 'compact' }).format(t.rows))}${stat('p95 latency', t.p95 + ' ms')}</div>
    ${guide(node, findings, issue)}
    <section>${chart([node], 'detail')}</section>
    <section><h2>Query pattern</h2><code>${t.query}</code></section>
    <section><h2>Indexes · ${t.indexes.length}</h2>${t.indexes.map((s, i) => `<div class="row col">${s}<small>${i ? 'INDEX' : 'PRIMARY'}</small></div>`).join('')}</section>
    <section><h2>Relationships</h2>${links
      .map(
        (e) => `<button class="linkrow" data-node="${e.source === id ? e.target : e.source}">
      ${e.details[0]} ${icon('next')}</button><small>${relationship[e.type]}</small>`,
      )
      .join('')}</section>
    <section><button data-view="schema" data-show="${db}" class="action">View schema →</button></section>`;
}

const heading = (title, sub, extra = '') =>
  `<div class="row pagehead"><div><h1>${title}</h1><p class="muted">${sub}</p></div>${extra}</div>`;
export function activity({ tables, db, groups, sort, desc }) {
  const cols = {
    name: 'Table',
    namespace: 'Database',
    reads: 'Reads/s',
    writes: 'Writes/s',
    p95: 'p95 (ms)',
    mb: 'Storage',
    rows: 'Rows',
  };
  const value = (n) => n[sort] ?? n.table[sort];
  const rows = [...tables].sort(
    (a, b) =>
      (desc ? -1 : 1) * (typeof value(a) === 'string' ? value(a).localeCompare(value(b)) : value(a) - value(b)),
  );
  return (
    heading('Activity', (db || 'All databases') + ' · Sampled every 5 seconds') +
    `<div class="box">${chart(tables, 'activity', true)}</div>
    <div class="scroll"><table><thead><tr>${Object.entries(cols)
      .map(
        ([k, title]) =>
          `<th><button data-sort="${k}">${title}${k === sort ? (desc ? ' ↓' : ' ↑') : ''}</button></th>`,
      )
      .join('')}</tr></thead>
    <tbody>${rows
      .map(
        (
          n,
        ) => `<tr data-node="${n.id}"><td><button data-node="${n.id}">${dot(groups.find((g) => g.name === n.namespace).color)}${n.name}</button></td>
      <td>${n.namespace}</td><td>${number(n.table.reads)}</td><td>${number(n.table.writes)}</td>
      <td style="color:var(--${n.table.p95 >= 300 ? 'critical' : n.table.p95 >= 100 ? 'warning' : 'ok'})">${n.table.p95}</td><td>${size(n.table.mb)}</td><td>${number(n.table.rows)}</td></tr>`,
      )
      .join('')}</tbody></table></div>`
  );
}

export function triage({ findings, db, severity }) {
  const buttons = ['All', 'Critical', 'Warning']
    .map(
      (s) =>
        `<button data-severity="${s}" class="${s === severity ? 'active' : ''}">${s} ${findings.filter((f) => s === 'All' || s.toLowerCase() === f.severity).length}</button>`,
    )
    .join('');
  const shown = findings.filter((f) => severity === 'All' || severity.toLowerCase() === f.severity);
  return (
    heading('Triage', (db || 'All databases') + ' · Simulated findings', `<div class="tabbar">${buttons}</div>`) +
    (shown
      .map(
        (f) => `<article class="finding" style="--c:var(--${f.severity})">
      <div class="inline eyebrow"><span style="color:var(--c)">${f.severity}</span> · ${f.namespace} / ${f.subjectName}</div>
      <h3>${f.title}</h3><p>${f.detail} ${f.cause}</p><p class="fix"><strong>Next step</strong> · ${f.fix}</p>
      <button class="action" data-node="${f.subject}" data-issue="${f.category}">Inspect ${f.subjectName} →</button></article>`,
      )
      .join('') || '<p>No matching findings.</p>')
  );
}
