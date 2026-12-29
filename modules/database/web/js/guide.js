// Copyright (C) 2026 Troy Scafuro
// SPDX-License-Identifier: AGPL-3.0-only

const names = {
  locks: 'Lock waits',
  latency: 'Write latency',
  queries: 'Slow lookup',
  storage: 'Growth',
  surge: 'Load',
};
const escapeSQL = (text) => text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');

function targets(rows) {
  if (!rows) return '';
  return `<table aria-label="Recovery targets">
    <thead><tr><th>Metric</th><th>Sample</th><th>Usual</th></tr></thead>
    <tbody>${rows.map((r) => `<tr><td>${r.label}</td><td>${r.current}</td><td>${r.usual}</td></tr>`).join('')}</tbody>
  </table>`;
}

export function guide(node, findings, issue) {
  const items = findings.filter((f) => f.subject === node.id);
  if (node.table.surge) items.push({ ...node.table.surge, category: 'surge', severity: 'blue' });
  if (!items.length) return '';
  const priority = ['locks', 'latency', 'surge', 'queries', 'storage'];
  items.sort((a, b) => priority.indexOf(a.category) - priority.indexOf(b.category));
  const f = items.find((item) => item.category === issue) || items[0];
  const target = f.rootTable && f.rootTable !== node.id;
  const choices =
    items.length > 1
      ? `<div class="guideChoices">${items
          .map(
            (item) =>
              `<button data-issue="${item.category}" aria-pressed="${item === f}" style="--c:var(--${item.severity})">${names[item.category]}</button>`,
          )
          .join('')}</div>`
      : '';
  return `<section class="guide" data-category="${f.category}">
    <div class="row"><h2>Troubleshoot</h2>${choices}</div>
    <h3 style="color:var(--${f.severity})">${f.headline}</h3>
    <p class="evidence">${f.detail}</p><p>${f.cause}</p>
    <div class="start"><strong>Start here</strong><p>${f.fix}</p>
      ${
        f.waiter
          ? `<div class="guideActions">
        ${target ? `<button class="action" data-node="${f.rootTable}" data-issue="locks">Inspect ${f.rootTable.split('.')[1]} →</button>` : ''}
        <button class="action" data-follow="${f.waiter}">Follow blocker →</button>
      </div>`
          : ''
      }
    </div>
    <details><summary data-step="check">Check in MySQL 8</summary>
      <div class="row"><small>Read-only example · Simulated names</small>
      <button class="action" data-copy="sql" aria-live="polite">Copy SQL</button></div>
      <code>${escapeSQL(f.check.sql)}</code>
      <p>${f.check.read}</p>
    </details>
    <details><summary data-step="options">What to do next</summary>
      ${f.options.map((option) => `<div class="option"><strong>${option.title}</strong><p>${option.detail}</p></div>`).join('')}
    </details>
    <div class="verify"><strong>Verify recovery</strong><p>${f.verify}</p>${targets(f.targets)}</div>
  </section>`;
}

export async function copyCheck(button) {
  const code = button.closest('details').querySelector('code');
  try {
    await navigator.clipboard.writeText(code.textContent);
    button.textContent = 'Copied';
  } catch {
    window.getSelection().selectAllChildren(code);
    button.textContent = 'Copy selection';
  }
  setTimeout(() => {
    button.textContent = 'Copy SQL';
  }, 2500);
}
