// Copyright (C) 2026 Troy Scafuro
// SPDX-License-Identifier: AGPL-3.0-only

// The world map's page: where on Earth the other end of the network's traffic is.
//
// Data: GET api/v1/plugins/worldmap (the last hour) and api/v1/plugins/worldmap/map?window=15m|1h|24h.
// The outline of the world is web/data/world-110m.json (Natural Earth, public domain).
//
// Each kind of traffic is a layer that can be switched off: what the firewall turned away, who is
// using the port forwards, where devices are talking to, what was stopped on the way out, and the
// VPN. A line runs between home and each place, moving the way the traffic goes.
//
// The page is built once and then updated in place, so the map keeps its zoom and what is selected
// across the module's refreshes. It draws only while it is showing.
import { esc, fmtAgo, fmtByteRate, fmtDur, fmtNum, plural } from '../format.js';

const STYLE = {
  blockedIn: { color: '#ff4d6d', unit: ['attempt turned away', 'attempts turned away'], short: 'turned away' },
  inbound: { color: '#ffb547', unit: ['connection', 'connections'], short: 'through port forwards' },
  outbound: { color: '#4fd1ff', unit: ['connection', 'connections'], short: 'your devices talk to' },
  blockedOut: { color: '#c58bff', unit: ['attempt stopped', 'attempts stopped'], short: 'stopped on the way out' },
  vpn: { color: '#5ee6a8', unit: ['connection or knock', 'connections and knocks'], short: 'VPN' },
};
const WINDOW_LABEL = { '15m': '15 min', '1h': '1 hour', '24h': '24 hours' };
const HOME = '#a8ecff';
const LAND = '#131b3d';
const BLOCKED = '#ff4d6d';
const SMALL_COUNTRY = 30;            // px on screen: under this a blocked country gets a ring round it too
const MAX_ARCS = 110;                 // lines drawn per layer; every place still gets its dot
const RAD = Math.PI / 180;
// Miller's projection: a flat map that keeps the far north from taking over the picture.
const projX = (lon) => lon * RAD + Math.PI;
const rawY = (lat) => 1.25 * Math.log(Math.tan(Math.PI / 4 + 0.4 * Math.max(-57, Math.min(84, lat)) * RAD));
const TOP = rawY(84);
const projY = (lat) => TOP - rawY(lat);
const WORLD_W = 2 * Math.PI;
const WORLD_H = TOP - rawY(-57);

const pref = (k, dflt) => { try { const v = localStorage.getItem('ng.worldmap.' + k); return v == null ? dflt : JSON.parse(v); } catch { return dflt; } };
const savePref = (k, v) => { try { localStorage.setItem('ng.worldmap.' + k, JSON.stringify(v)); } catch { /* storage unavailable */ } };
const rgba = (hex, a) => `rgba(${parseInt(hex.slice(1, 3), 16)}, ${parseInt(hex.slice(3, 5), 16)}, ${parseInt(hex.slice(5, 7), 16)}, ${a})`;
const placeName = (p) => [p.city !== p.country ? p.city : '', p.region && p.region !== p.city ? p.region : '', p.country].filter(Boolean).join(', ');

export default class WorldMapPanel {
  constructor(el, ctx) {
    this.el = el;
    this.ctx = ctx;            // { base, copy(text), getJSON(path), onShowOnMap(nodeId), actions }
    this.window = WINDOW_LABEL[pref('window', '1h')] ? pref('window', '1h') : '1h';
    this.off = new Set(pref('off', []));
    this.map = null;           // what the server sent for this.window
    this.world = null;         // the outline: [{ id, name, path, box }]
    this.view = { k: 1, cx: WORLD_W / 2, cy: WORLD_H / 2 };
    this.sel = null;           // { layer, key } for a place, or { cc } for a country
    this.hover = null;
    this.hits = [];
    this.dirty = true;
    this.still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    this.filled = false;                 // the map is laid over the whole window (full screen where the browser has none)
  }

  // Badge on the tab: the places database could not be fetched.
  static badge(data) {
    const err = data?.database?.places?.error && !data.database.places.ready;
    return { count: err ? 1 : 0, level: 'warning', title: err ? 'The places database could not be fetched' : '' };
  }

  // ------------------------------------------------------------------ building the page (once)
  _build() {
    this.el.classList.add('wm');
    this.el.innerHTML = `
      <div class="wm-head">
        <div class="vp-verdict"><span class="orb"></span><div><div class="v1"></div><div class="v2"></div></div></div>
        <div class="seg wm-windows" role="tablist" aria-label="How far back the firewall layers look">
          <span class="eyebrow">Look back</span>
          ${Object.entries(WINDOW_LABEL).map(([id, t]) => `<button data-window="${id}" role="tab">${t}</button>`).join('')}
        </div>
      </div>
      <div class="wm-layers" role="group" aria-label="What is shown on the map"></div>
      <div class="wm-map">
        <canvas aria-label="Map of the world"></canvas>
        <div class="wm-tools">
          <button class="btn small" data-tool="in" title="Zoom in">+</button>
          <button class="btn small" data-tool="out" title="Zoom out">−</button>
          <button class="btn small" data-tool="reset" title="Show the whole world again">Whole world</button>
          <button class="btn small" data-tool="full" title="Fill the screen with the map">Full screen</button>
        </div>
        <div class="wm-note" hidden></div>
        <div class="wm-tip glass" hidden></div>
        <div class="wm-card glass" hidden></div>
      </div>
      <div class="wm-lists"><div class="wm-countries"></div><div class="wm-places"></div></div>
      <div class="vp-note wm-foot"></div>`;
    this.$ = (q) => this.el.querySelector(q);
    this.canvas = this.$('canvas');
    this.g = this.canvas.getContext('2d');
    this.base = document.createElement('canvas');       // the land and its shading: redrawn only when something changes
    this.probe = document.createElement('canvas').getContext('2d');
    this.box = this.$('.wm-map');

    this.$('.wm-windows').addEventListener('click', (ev) => {
      const b = ev.target.closest('[data-window]');
      if (!b || b.dataset.window === this.window) return;
      this.window = b.dataset.window;
      savePref('window', this.window);
      this._head();
      this._fetch();
    });
    this.$('.wm-layers').addEventListener('click', (ev) => {
      const b = ev.target.closest('[data-layer]');
      if (!b) return;
      const id = b.dataset.layer;
      if (this.off.has(id)) this.off.delete(id); else this.off.add(id);
      savePref('off', [...this.off]);
      if (this.sel && this.sel.layer === id) this.sel = null;
      this._update();
    });
    this.$('.wm-tools').addEventListener('click', (ev) => {
      const t = ev.target.closest('[data-tool]')?.dataset.tool;
      if (t === 'in') this._zoom(1.6);
      else if (t === 'out') this._zoom(1 / 1.6);
      else if (t === 'reset') { this.view = { k: 1, cx: WORLD_W / 2, cy: WORLD_H / 2 }; this.dirty = true; }
      else if (t === 'full') this._toggleFull();
    });
    this.$('.wm-card').addEventListener('click', (ev) => {
      if (ev.target.closest('[data-close]')) { this.sel = null; this._card(); this._lists(); this.dirty = true; }
      const m = ev.target.closest('[data-map]');
      if (m) this.ctx.onShowOnMap(m.dataset.map);
    });
    this.$('.wm-lists').addEventListener('click', (ev) => {
      const row = ev.target.closest('[data-cc], [data-place]');
      if (!row) return;
      if (row.dataset.place) {
        const [layer, key] = row.dataset.place.split('|');
        this.sel = { layer, key };
        const p = this._point(this.sel);
        if (p) this._centre(p.lon, p.lat);
      } else {
        this.sel = { cc: row.dataset.cc };
      }
      this._card();
      this._lists();
      this.dirty = true;
      this.box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    });
    this._pointer();
    new ResizeObserver(() => { this.dirty = true; }).observe(this.box);
    document.addEventListener('fullscreenchange', () => { this.dirty = true; this._fullLabel(); });
    document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && this.filled) this._fill(false); });
    this.built = true;
  }

  _pointer() {
    const c = this.canvas;
    let drag = null;
    c.addEventListener('pointerdown', (ev) => {
      drag = { x: ev.clientX, y: ev.clientY, cx: this.view.cx, cy: this.view.cy, moved: false };
      c.setPointerCapture(ev.pointerId);
    });
    c.addEventListener('pointermove', (ev) => {
      const r = c.getBoundingClientRect();
      const x = ev.clientX - r.left, y = ev.clientY - r.top;
      if (drag) {
        const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
        if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
        if (drag.moved) {
          this.view.cx = drag.cx - dx / this.s;
          this.view.cy = drag.cy - dy / this.s;
          this.dirty = true;
          this._tip(null);
          return;
        }
      }
      const hit = this._hit(x, y);
      const same = JSON.stringify(hit && (hit.cc || [hit.layer, hit.key])) === JSON.stringify(this.hover && (this.hover.cc || [this.hover.layer, this.hover.key]));
      this.hover = hit;
      c.style.cursor = hit ? 'pointer' : drag?.moved ? 'grabbing' : 'grab';
      if (!same) this.dirty = true;
      this._tip(hit, x, y);
    });
    const up = (ev) => {
      if (drag && !drag.moved) {
        const r = c.getBoundingClientRect();
        const hit = this._hit(ev.clientX - r.left, ev.clientY - r.top);
        this.sel = hit ? (hit.cc ? { cc: hit.cc } : { layer: hit.layer, key: hit.key }) : null;
        this._card();
        this._lists();
        this.dirty = true;
      }
      drag = null;
    };
    c.addEventListener('pointerup', up);
    c.addEventListener('pointercancel', () => { drag = null; });
    c.addEventListener('pointerleave', () => { this.hover = null; this._tip(null); this.dirty = true; });
    c.addEventListener('wheel', (ev) => {
      ev.preventDefault();
      const r = c.getBoundingClientRect();
      this._zoom(Math.exp(-ev.deltaY * 0.0016), ev.clientX - r.left, ev.clientY - r.top);
    }, { passive: false });
    c.addEventListener('dblclick', (ev) => {
      const r = c.getBoundingClientRect();
      this._zoom(1.8, ev.clientX - r.left, ev.clientY - r.top);
    });
  }

  // ------------------------------------------------------------------ data
  async _world() {
    if (this.world || this._worldAsked) return;
    this._worldAsked = true;
    try {
      const res = await fetch(new URL('../../data/world-110m.json', import.meta.url));
      if (!res.ok) throw new Error(res.statusText);
      const data = await res.json();
      const sc = data.scale || 10;
      this.world = data.countries.map((c) => {
        const path = new Path2D();
        let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
        for (const ring of c.rings) {
          for (let i = 0; i < ring.length; i += 2) {
            const x = projX(ring[i] / sc), y = projY(ring[i + 1] / sc);
            if (i === 0) path.moveTo(x, y); else path.lineTo(x, y);
            if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
          }
          path.closePath();
        }
        return { id: c.id, name: c.name, path, box: [x0, y0, x1, y1] };
      });
      this.dirty = true;
    } catch (err) {
      this._worldAsked = false;
      console.warn('world map: the outline did not load', err);
    }
  }

  async _fetch() {
    const want = this.window;
    try {
      const map = await this.ctx.getJSON(`api/v1/plugins/worldmap/map?window=${want}`);
      if (want !== this.window) return;
      this.map = map;
    } catch (err) {
      if (want === this.window) this.error = err.message;
    }
    this._update();
  }

  render(data) {
    if (!this.built) this._build();
    this._world();
    if (data) {
      this.status = data;
      if (data.window === this.window) this.map = data;
      else if (!this.map || this.map.window !== this.window || Date.now() / 1000 - this.map.at > 20) this._fetch();
    }
    this._update();
    this._run();
  }

  // Full screen. The browser's own where it has one. A phone's browser often has none for a page (Safari on an iPhone),
  // and a frame may not be allowed it: there the map is laid over the whole window instead, and the page this one is
  // framed in (the suite bar) is asked to give up its bar for as long.
  _toggleFull() {
    if (document.fullscreenElement) { document.exitFullscreen(); return; }
    if (this.filled) { this._fill(false); return; }
    if (document.fullscreenEnabled && this.box.requestFullscreen) this.box.requestFullscreen().catch(() => this._fill(true));
    else this._fill(true);
  }

  _fill(on) {
    if (on === this.filled) return;
    this.filled = on;
    this.el.classList.toggle('wm-filled', on);
    if (window.parent !== window) window.parent.postMessage({ source: 'network-galaxy', type: 'fill', on }, '*');
    this._fullLabel();
    this.dirty = true;
  }

  _fullLabel() {
    const b = this.$('[data-tool="full"]');
    const on = this.filled || !!document.fullscreenElement;
    b.textContent = on ? 'Exit full screen' : 'Full screen';
    b.title = on ? 'Back to the page' : 'Fill the screen with the map';
    b.setAttribute('aria-pressed', String(on));
  }

  // Block state changed (a block was added or lifted): the card shows it, and a blocked country is drawn struck out, in a red border.
  refreshActions() { if (this.built) { this._card(); this.dirty = true; } }

  // The countries that are blocked as a whole, by code.
  _blocked() {
    return new Set((this.ctx.actions?.blocks?.entries || []).filter((e) => String(e.target).startsWith('country:')).map((e) => e.target.slice(8)));
  }

  layers() { return (this.map?.layers || []).filter((l) => !this.off.has(l.id)); }

  _point(sel) {
    const layer = (this.map?.layers || []).find((l) => l.id === sel?.layer);
    return layer?.points.find((p) => this._key(p) === sel.key) || null;
  }

  _key(p) { return `${p.lat},${p.lon}`; }

  // 0..1 for how much a place matters within its layer, on a log scale.
  _weight(layer, p) {
    const v = layer.byRate ? p.bps : p.count;
    const top = layer._top ?? (layer._top = Math.max(1, ...layer.points.map((q) => (layer.byRate ? q.bps : q.count))));
    return Math.max(0.08, Math.log1p(v) / Math.log1p(top));
  }

  // ------------------------------------------------------------------ the parts around the map
  _update() {
    if (!this.built) return;
    this._head();
    this._chips();
    this._note();
    this._lists();
    this._card();
    this._foot();
    this.dirty = true;
  }

  _head() {
    this.el.querySelectorAll('[data-window]').forEach((b) => b.classList.toggle('on', b.dataset.window === this.window));
    const m = this.map;
    const v = this.$('.vp-verdict');
    if (!m || m.window !== this.window) {
      v.className = 'vp-verdict';
      this.$('.v1').textContent = this.error ? 'The map could not be loaded' : 'Loading…';
      this.$('.v2').textContent = this.error || '';
      return;
    }
    const by = Object.fromEntries(m.layers.map((l) => [l.id, l]));
    const fw = by.blockedIn, out = by.outbound, inb = by.inbound;
    const span = `the last ${m.windows.find((w) => w.id === m.window)?.title || 'hour'}`;
    const badOut = out?.knownBad || 0;
    let v1, bits = [];
    if (badOut) v1 = `${plural(badOut, 'address')} on a threat list ${badOut === 1 ? 'is' : 'are'} being talked to`;
    else if (fw?.total) v1 = `${plural(fw.total, 'connection attempt')} turned away in ${span}`;
    else v1 = `Nothing was turned away in ${span}`;
    if (fw?.total) {
      bits.push(`${badOut ? `${plural(fw.total, 'attempt')} turned away in ${span}, ` : ''}from ${plural(fw.addresses, 'address', 'addresses')} in ${plural(fw.countries.length, 'country', 'countries')}`);
      if (fw.knownBad) bits.push(`${fmtNum(fw.knownBad)} of them on a threat list`);
    }
    if (inb?.addresses) bits.push(`${plural(inb.addresses, 'address', 'addresses')} using your port forwards now`);
    if (out?.addresses) bits.push(`your devices are talking to ${plural(out.countries.length, 'country', 'countries')}`);
    if (m.mode === 'sample') bits.push('sample data: made-up addresses in made-up places');
    v.className = `vp-verdict ${badOut ? 'bad' : 'on'}`;
    this.$('.v1').textContent = v1;
    this.$('.v2').textContent = bits.join(' · ');
  }

  _chips() {
    const m = this.map;
    if (!m) return;
    const span = m.windows.find((w) => w.id === m.window)?.title || 'hour';
    this.$('.wm-layers').innerHTML = m.layers.map((l) => {
      const st = STYLE[l.id] || { color: '#9fb3ff' };
      const n = l.byRate && l.bps ? fmtByteRate(l.bps) : fmtNum(l.total);
      const when = l.history ? `in the last ${span}` : 'right now';
      const tip = `${l.title}, ${when}: ${plural(l.addresses, 'address', 'addresses')}`
        + (l.unplaced ? `, ${fmtNum(l.unplaced)} of them with no known place` : '') + (l.more ? `. The busiest ${fmtNum(l.points.length)} places are drawn.` : '');
      return `<button class="wm-chip ${this.off.has(l.id) ? '' : 'on'}" data-layer="${esc(l.id)}" style="--c:${st.color}" aria-pressed="${!this.off.has(l.id)}" title="${esc(tip)}">
        <span class="wm-sw"></span><span class="t">${esc(l.title)}</span><span class="n">${esc(n)}</span><span class="w">${l.history ? esc(WINDOW_LABEL[m.window] || '') : 'now'}</span></button>`;
    }).join('');
  }

  _note() {
    const m = this.map, el = this.$('.wm-note');
    const db = m?.database;
    let text = '';
    if (m && !m.ready) {
      const p = db?.places || {};
      if (p.fetching) text = `Getting the places database (${db.detail === 'city' ? 'about 60 MB' : 'about 4 MB'}). The map fills in when it has arrived.`;
      else if (p.error) text = `Nothing can be placed yet. The places database ${p.error}. It is tried again every 6 hours; ${m.settings} has the options.`;
      else text = 'Getting the places database…';
    } else if (m && !m.home) {
      text = m.homeWhy ? `Home is not on the map: ${m.homeWhy}. Set it under ${m.settings}.` : '';
    }
    el.hidden = !text;
    el.textContent = text;
    el.classList.toggle('low', !!(m && m.ready));
  }

  _lists() {
    const m = this.map;
    if (!m) return;
    const active = this.layers();
    // Countries: one row per country, a column per layer that is showing.
    const rows = new Map();
    for (const l of active) {
      for (const c of l.countries) {
        const r = rows.get(c.cc) || { cc: c.cc, name: c.name, by: {}, rank: 0 };
        r.by[l.id] = c;
        r.rank += l.byRate ? Math.log1p(c.bps) : Math.log1p(c.count) * (l.id === 'blockedIn' ? 2 : 1);
        rows.set(c.cc, r);
      }
    }
    const top = [...rows.values()].sort((a, b) => b.rank - a.rank).slice(0, 12);
    const cell = (l, c) => (!c ? '<td class="n dim">–</td>' : `<td class="n" style="color:${STYLE[l.id]?.color}">${l.byRate && c.bps ? esc(fmtByteRate(c.bps)) : fmtNum(c.count)}</td>`);
    this.$('.wm-countries').innerHTML = `<h2 class="vp-h">Countries</h2>${!top.length ? '<div class="vp-empty">Nothing to place yet.</div>'
      : `<table class="pl-table wm-table"><thead><tr><th>Country</th>${active.map((l) => `<th class="n" title="${esc(l.title)}">${esc(STYLE[l.id]?.short || l.title)}</th>`).join('')}</tr></thead>
        <tbody>${top.map((r) => `<tr data-cc="${esc(r.cc)}" class="${this.sel?.cc === r.cc ? 'sel' : ''}"><td>${esc(r.name)}</td>${active.map((l) => cell(l, r.by[l.id])).join('')}</tr>`).join('')}</tbody></table>
        ${rows.size > top.length ? `<div class="vp-note">And ${plural(rows.size - top.length, 'more country', 'more countries')}.</div>` : ''}`}`;

    // Places: the heaviest of each layer that is showing.
    const places = [];
    for (const l of active) for (const p of l.points.slice(0, 6)) places.push({ l, p });
    places.sort((a, b) => this._weight(b.l, b.p) - this._weight(a.l, a.p) || b.p.count - a.p.count);
    this.$('.wm-places').innerHTML = `<h2 class="vp-h">Busiest places</h2>${!places.length ? '<div class="vp-empty">Nothing to place yet.</div>'
      : `<table class="pl-table wm-table"><thead><tr><th>Place</th><th>What</th><th class="n">How much</th><th class="n">Addresses</th></tr></thead>
        <tbody>${places.slice(0, 14).map(({ l, p }) => `<tr data-place="${esc(l.id)}|${esc(this._key(p))}" class="${this.sel?.layer === l.id && this.sel.key === this._key(p) ? 'sel' : ''}">
          <td>${esc(placeName(p))}${p.knownBad ? ' <span class="tag bad" title="At least one address here is on a threat list">threat list</span>' : ''}</td>
          <td><span class="wm-dot" style="--c:${STYLE[l.id]?.color}"></span>${esc(STYLE[l.id]?.short || l.title)}</td>
          <td class="n">${l.byRate && p.bps ? esc(fmtByteRate(p.bps)) : fmtNum(p.count)}</td><td class="n">${fmtNum(p.addresses)}</td></tr>`).join('')}</tbody></table>`}`;
  }

  _addressHtml(l, a) {
    const st = STYLE[l.id] || {};
    const lines = [];
    const owner = [a.org, a.asn ? `AS${a.asn}` : ''].filter(Boolean).join(' · ');
    if (owner) lines.push(esc(owner));
    if (l.id === 'outbound') lines.push(esc([a.names.join(', ') || 'no name seen', a.devices.length ? `used by ${a.devices.join(', ')}` : ''].filter(Boolean).join(' · ')));
    else if (l.id === 'inbound') lines.push(esc(`to ${a.devices.join(', ') || 'a device'}${a.ports.length ? ` on ${a.ports.join(', ')}` : ''}`));
    else if (l.id === 'blockedOut') lines.push(esc(`${a.devices.length ? `from ${a.devices.join(', ')}` : ''}${a.ports.length ? ` · port ${a.ports.join(', ')}` : ''}`));
    else if (l.id === 'vpn') lines.push(esc([a.what, a.names.join(', ')].filter(Boolean).join(' · ')));
    else if (a.ports.length) lines.push(esc(`knocked on ${a.ports.join(', ')}`));
    if (a.lastS != null) lines.push(esc(`last seen ${fmtAgo(a.lastS)}`));
    const much = l.byRate && a.bps ? fmtByteRate(a.bps) : plural(a.count, ...(st.unit || ['time', 'times']));
    const ctl = a.blockable && this.ctx.actions ? this.ctx.actions.renderControl({ key: `wm:${a.ip}`, targets: [{ target: a.ip }],
      label: a.org || a.ip, reason: `World map: ${l.title.toLowerCase()}` }) : '';
    return `<li><div class="a1"><span class="mono">${esc(a.ip)}</span>${a.knownBad ? '<span class="tag bad">threat list</span>' : ''}<span class="n">${esc(much)}</span></div>
      ${lines.filter(Boolean).map((t) => `<div class="a2">${t}</div>`).join('')}
      <div class="a3"><a class="out" href="https://www.abuseipdb.com/check/${encodeURIComponent(a.ip)}" target="_blank" rel="noopener noreferrer"
        title="Opens abuseipdb.com with this address, to see whether others have reported it">Check on AbuseIPDB ↗</a></div>${ctl}</li>`;
  }

  _card() {
    const el = this.$('.wm-card');
    const m = this.map;
    let html = '';
    if (m && this.sel?.cc) {
      const cc = this.sel.cc;
      const name = this.world?.find((c) => c.id === cc)?.name || m.layers.flatMap((l) => l.countries).find((c) => c.cc === cc)?.name || cc;
      const parts = this.layers().map((l) => ({ l, c: l.countries.find((c) => c.cc === cc) })).filter((x) => x.c);
      const found = [];
      for (const l of this.layers()) for (const p of l.points) if (p.cc === cc) for (const a of p.top) found.push({ l, a });
      found.sort((x, y) => (y.a.knownBad - x.a.knownBad) || (y.a.bps - x.a.bps) || (y.a.count - x.a.count));
      // Blocking the country itself. What your own devices are doing there is worth knowing first.
      const using = [...new Set((m.layers.find((l) => l.id === 'outbound')?.points || []).filter((p) => p.cc === cc).flatMap((p) => p.top.flatMap((a) => a.devices)))];
      const land = this.ctx.actions && m.home?.cc !== cc ? this.ctx.actions.renderControl({ key: `wmc:${cc}`, targets: [{ target: `country:${cc}` }],
        title: name, reason: 'World map: country block',
        note: using.length ? `Talking to ${name} right now: ${using.slice(0, 6).join(', ')}${using.length > 6 ? ` and ${using.length - 6} more` : ''}. They lose that.` : '' }) : '';
      html = `<div class="h"><span class="t">${esc(name)}</span><button class="x" data-close aria-label="Close">×</button></div>
        ${m.home?.cc === cc ? '<div class="dim">Your own connection is here.</div>' : ''}${land}
        ${parts.length ? `<ul class="by">${parts.map(({ l, c }) => `<li><span class="wm-dot" style="--c:${STYLE[l.id]?.color}"></span>${esc(l.title)}:
          <b>${l.byRate && c.bps ? esc(fmtByteRate(c.bps)) : fmtNum(c.count)}</b> <span class="dim">· ${plural(c.addresses, 'address', 'addresses')}${c.knownBad ? ` · ${fmtNum(c.knownBad)} on a threat list` : ''}</span></li>`).join('')}</ul>`
      : '<div class="dim">Nothing on the layers that are showing.</div>'}
        ${found.length ? `<ul class="addrs">${found.slice(0, 5).map(({ l, a }) => this._addressHtml(l, a)).join('')}</ul>` : ''}`;
    } else if (m && this.sel?.layer) {
      const l = m.layers.find((x) => x.id === this.sel.layer);
      const p = l && !this.off.has(l.id) ? this._point(this.sel) : null;
      if (p) {
        const st = STYLE[l.id] || {};
        const much = l.byRate && p.bps ? `${fmtByteRate(p.bps)} over ${plural(p.count, 'connection')}` : plural(p.count, ...(st.unit || ['time', 'times']));
        html = `<div class="h"><span class="wm-dot" style="--c:${st.color}"></span><span class="t">${esc(placeName(p))}</span><button class="x" data-close aria-label="Close">×</button></div>
          <div class="sub">${esc(l.title)}${l.history ? ` · last ${esc(WINDOW_LABEL[m.window] || '')}` : ' · now'} · ${esc(much)} · ${plural(p.addresses, 'address', 'addresses')}
            ${p.knownBad ? ` · <span class="c">${fmtNum(p.knownBad)} on a threat list</span>` : ''}${p.precise ? '' : ' · <span class="dim">only the country is known</span>'}</div>
          <ul class="addrs">${p.top.map((a) => this._addressHtml(l, a)).join('')}</ul>
          ${p.addresses > p.top.length ? `<div class="dim more">And ${plural(p.addresses - p.top.length, 'more address', 'more addresses')} here.</div>` : ''}`;
      }
    }
    if (!html && this.sel) this.sel = this.sel.cc ? this.sel : null;
    el.hidden = !html;
    if (html) {
      const top = el.scrollTop;
      el.innerHTML = html;
      el.scrollTop = top;
    }
  }

  _foot() {
    const m = this.map;
    if (!m) return;
    const db = m.database || {};
    const bits = ['Every address is looked up in a database kept by this module; none is sent anywhere.'];
    if (db.places?.ready && db.places.built) bits.push(`Places as of ${new Date(db.places.built * 1000).toLocaleDateString(undefined, { month: 'long', year: 'numeric', timeZone: 'UTC' })}${db.detail === 'country' ? ' (country only)' : ''}.`);
    bits.push('A place is where the address is registered, usually right to the city for home lines and often only the data centre for anything hosted.');
    if (m.historyS != null && m.window === '24h' && m.historyS < 86400) bits.push(`The firewall's history is kept in memory and goes back ${fmtDur(m.historyS)} so far.`);
    const credit = db.credit ? ` <a class="out" href="${esc(db.credit.url)}" target="_blank" rel="noopener noreferrer">${esc(db.credit.text)}</a> ·` : '';
    this.$('.wm-foot').innerHTML = `${esc(bits.join(' '))}${credit} Outline of the world: Natural Earth.`;
  }

  _tip(hit, x, y) {
    const el = this.$('.wm-tip');
    if (!hit || !this.map) { el.hidden = true; return; }
    let html;
    if (hit.cc) {
      const lines = this.layers().map((l) => ({ l, c: l.countries.find((c) => c.cc === hit.cc) })).filter((v) => v.c)
        .map(({ l, c }) => `<div><span class="wm-dot" style="--c:${STYLE[l.id]?.color}"></span>${esc(STYLE[l.id]?.short || l.title)}: <b>${l.byRate && c.bps ? esc(fmtByteRate(c.bps)) : fmtNum(c.count)}</b></div>`);
      html = `<div class="t">${esc(hit.name)}</div>${this._blocked().has(hit.cc) ? '<div class="c">⛔ blocked as a whole</div>' : ''}${lines.join('') || '<div class="dim">nothing here</div>'}`;
    } else {
      const { l, p } = hit;
      html = `<div class="t">${esc(placeName(p))}</div><div><span class="wm-dot" style="--c:${STYLE[l.id]?.color}"></span>${esc(l.title)}</div>
        <div><b>${l.byRate && p.bps ? esc(fmtByteRate(p.bps)) : fmtNum(p.count)}</b> <span class="dim">· ${plural(p.addresses, 'address', 'addresses')}</span></div>`;
    }
    el.innerHTML = html;
    el.hidden = false;
    const w = this.box.clientWidth, h = this.box.clientHeight;
    el.style.left = `${Math.min(w - el.offsetWidth - 8, x + 14)}px`;
    el.style.top = `${Math.min(h - el.offsetHeight - 8, y + 14)}px`;
  }

  // ------------------------------------------------------------------ the view
  _measure() {
    const w = this.box.clientWidth, h = this.box.clientHeight;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    if (this.canvas.width !== Math.round(w * dpr) || this.canvas.height !== Math.round(h * dpr)) {
      this.canvas.width = this.base.width = Math.round(w * dpr);
      this.canvas.height = this.base.height = Math.round(h * dpr);
      this.dirty = true;
    }
    this.w = w; this.h = h; this.dpr = dpr;
    const s0 = Math.min(w / WORLD_W, h / WORLD_H);
    const v = this.view;
    v.k = Math.max(1, Math.min(14, v.k));
    this.s = s0 * v.k;
    // Keep the world in the frame: no dragging it off the edge, and centred while it is smaller than the frame.
    const hw = w / (2 * this.s), hh = h / (2 * this.s);
    v.cx = hw >= WORLD_W / 2 ? WORLD_W / 2 : Math.max(hw, Math.min(WORLD_W - hw, v.cx));
    v.cy = hh >= WORLD_H / 2 ? WORLD_H / 2 : Math.max(hh, Math.min(WORLD_H - hh, v.cy));
    this.ox = w / 2 - v.cx * this.s;
    this.oy = h / 2 - v.cy * this.s;
  }

  _xy(lon, lat) { return [projX(lon) * this.s + this.ox, projY(lat) * this.s + this.oy]; }

  _zoom(factor, x = this.w / 2, y = this.h / 2) {
    const v = this.view;
    const ux = (x - this.ox) / this.s, uy = (y - this.oy) / this.s;
    const k = Math.max(1, Math.min(14, v.k * factor));
    const s = (this.s / v.k) * k;
    v.cx = ux - (x - this.w / 2) / s;
    v.cy = uy - (y - this.h / 2) / s;
    v.k = k;
    this.dirty = true;
  }

  _centre(lon, lat) {
    this.view.cx = projX(lon);
    this.view.cy = projY(lat);
    if (this.view.k < 2.2) this.view.k = 2.2;
    this.dirty = true;
  }

  _hit(x, y) {
    let best = null, bestD = Infinity;
    for (const h of this.hits) {
      const d = Math.hypot(h.x - x, h.y - y);
      if (d <= Math.max(h.r, 5) + 3 && d < bestD) { best = h; bestD = d; }
    }
    if (best) return best;
    if (!this.world) return null;
    const ux = (x - this.ox) / this.s, uy = (y - this.oy) / this.s;
    for (const c of this.world) {
      if (!c.id || ux < c.box[0] || ux > c.box[2] || uy < c.box[1] || uy > c.box[3]) continue;
      if (this.probe.isPointInPath(c.path, ux, uy)) return { cc: c.id, name: c.name };
    }
    return null;
  }

  // ------------------------------------------------------------------ drawing
  _run() {
    if (this.running) return;
    this.running = true;
    const tick = (t) => {
      if (this.el.hidden || !this.el.isConnected) { this.running = false; if (this.filled) this._fill(false); return; }
      this._frame(t / 1000);
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  // The land, shaded by how much each country has on the layers that are showing.
  _base() {
    const g = this.base.getContext('2d');
    const { w, h, dpr, s } = this;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const sky = g.createLinearGradient(0, 0, 0, h);
    sky.addColorStop(0, '#060a1c'); sky.addColorStop(1, '#03050f');
    g.fillStyle = sky;
    g.fillRect(0, 0, w, h);
    g.strokeStyle = 'rgba(130, 165, 255, 0.055)';
    g.lineWidth = 1;
    g.beginPath();
    for (let lon = -180; lon <= 180; lon += 30) { const x = projX(lon) * s + this.ox; g.moveTo(x, this.oy); g.lineTo(x, WORLD_H * s + this.oy); }
    for (let lat = -30; lat <= 60; lat += 30) { const y = projY(lat) * s + this.oy; g.moveTo(this.ox, y); g.lineTo(WORLD_W * s + this.ox, y); }
    g.stroke();
    if (!this.world) return;
    // The layer that shades a country is the one it matters most on.
    const heat = new Map();
    for (const l of this.layers()) {
      const top = Math.max(1, ...l.countries.map((c) => (l.byRate ? c.bps : c.count)));
      for (const c of l.countries) {
        const a = Math.log1p(l.byRate ? c.bps : c.count) / Math.log1p(top);
        const had = heat.get(c.cc);
        if (a > 0 && (!had || a > had.a)) heat.set(c.cc, { a, color: STYLE[l.id]?.color || '#9fb3ff' });
      }
    }
    g.setTransform(dpr * s, 0, 0, dpr * s, dpr * this.ox, dpr * this.oy);
    g.lineJoin = 'round';
    g.lineWidth = 0.7 / s;
    for (const c of this.world) {
      g.fillStyle = LAND;
      g.fill(c.path);
      const hot = heat.get(c.id);
      if (hot) { g.fillStyle = rgba(hot.color, 0.1 + 0.3 * hot.a); g.fill(c.path); }
      g.strokeStyle = hot ? rgba(hot.color, 0.45) : 'rgba(130, 165, 255, 0.22)';
      g.stroke(c.path);
    }
    // A country that is blocked as a whole is struck out. Its red border is drawn each frame, over this.
    const blocked = this._blocked();
    this.struck = blocked.size ? this.world.filter((c) => blocked.has(c.id)) : [];
    if (blocked.size) {
      if (!this.hatch) {
        const t = document.createElement('canvas');
        t.width = t.height = 8;
        const h = t.getContext('2d');
        h.strokeStyle = 'rgba(255, 77, 109, 0.75)'; h.lineWidth = 1.4;
        h.beginPath(); h.moveTo(-2, 10); h.lineTo(10, -2); h.moveTo(-2, 2); h.lineTo(2, -2); h.moveTo(6, 10); h.lineTo(10, 6); h.stroke();
        this.hatch = g.createPattern(t, 'repeat');
      }
      this.hatch.setTransform(new DOMMatrix().scale(1 / (dpr * s)));
      for (const c of this.world) {
        if (!blocked.has(c.id)) continue;
        g.fillStyle = 'rgba(3, 5, 15, 0.55)'; g.fill(c.path);
        g.fillStyle = this.hatch; g.fill(c.path);
        g.lineWidth = 1.3 / s; g.strokeStyle = 'rgba(255, 77, 109, 0.9)'; g.stroke(c.path);
      }
    }
    const pick = this.sel?.cc || this.hover?.cc;
    const c = pick && this.world.find((x) => x.id === pick);
    if (c) { g.lineWidth = 1.6 / s; g.strokeStyle = 'rgba(228, 235, 255, 0.85)'; g.stroke(c.path); }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  // Blocked countries get a red border that beats, so they stand out from the countries that are only busy. One too
  // small on screen for a border to show gets a ring round it as well.
  _struck(g, t) {
    if (!this.struck?.length) return;
    const { dpr, s } = this;
    const beat = this.still ? 0.6 : 0.5 + 0.5 * Math.sin(t * 3.4);
    g.setTransform(dpr * s, 0, 0, dpr * s, dpr * this.ox, dpr * this.oy);
    g.lineJoin = 'round';
    for (const c of this.struck) {
      g.strokeStyle = rgba(BLOCKED, 0.14 + 0.3 * beat); g.lineWidth = (3.5 + 4.5 * beat) / s; g.stroke(c.path);
      g.strokeStyle = rgba(BLOCKED, 0.55 + 0.45 * beat); g.lineWidth = (1.2 + 1.1 * beat) / s; g.stroke(c.path);
    }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const out = this.still ? 0.35 : (t * 0.75) % 1;
    for (const c of this.struck) {
      const size = Math.max(c.box[2] - c.box[0], c.box[3] - c.box[1]) * s;
      if (size >= SMALL_COUNTRY) continue;
      const x = (c.box[0] + c.box[2]) / 2 * s + this.ox, y = (c.box[1] + c.box[3]) / 2 * s + this.oy;
      const r = size / 2 + 5;
      g.lineWidth = 1.6;
      g.strokeStyle = rgba(BLOCKED, 0.5 + 0.4 * beat);
      g.beginPath(); g.arc(x, y, r, 0, 6.283); g.stroke();
      g.strokeStyle = rgba(BLOCKED, 0.8 * (1 - out));
      g.beginPath(); g.arc(x, y, r + out * 14, 0, 6.283); g.stroke();
    }
  }

  _frame(t) {
    this._measure();
    if (!this.w || !this.h) return;
    if (this.dirty) { this._base(); this.dirty = false; this._place(); }
    const g = this.g;
    g.setTransform(1, 0, 0, 1, 0, 0);
    g.drawImage(this.base, 0, 0);
    g.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    this._struck(g, t);

    // Lines between home and each place, with a light running along each the way the traffic goes.
    g.globalCompositeOperation = 'lighter';
    g.lineCap = 'round';
    for (const a of this.arcs) {
      const on = a.sel || !this.focus;
      g.strokeStyle = rgba(a.color, (0.1 + 0.3 * a.wt) * (on ? 1 : 0.25));
      g.lineWidth = 0.8 + 1.5 * a.wt + (a.sel ? 1 : 0);
      g.beginPath();
      g.moveTo(a.x0, a.y0);
      g.quadraticCurveTo(a.cx, a.cy, a.x1, a.y1);
      g.stroke();
      if (this.still || !on) continue;
      const head = (t * a.speed + a.phase) % 1;
      for (let i = 0; i < 6; i++) {
        const u = head - i * 0.018;
        if (u < 0) break;
        const v = 1 - u;
        g.fillStyle = rgba(a.color, 0.9 * (1 - i / 6));
        g.beginPath();
        g.arc(v * v * a.x0 + 2 * v * u * a.cx + u * u * a.x1, v * v * a.y0 + 2 * v * u * a.cy + u * u * a.y1, (1.2 + 1.3 * a.wt) * (1 - i / 9), 0, 6.283);
        g.fill();
      }
    }
    g.globalCompositeOperation = 'source-over';

    // The places.
    for (const d of this.hits) {
      const on = d.sel || !this.focus;
      g.fillStyle = rgba(d.color, on ? 0.16 : 0.05);
      g.beginPath(); g.arc(d.x, d.y, d.r * 2.2, 0, 6.283); g.fill();
      g.fillStyle = rgba(d.color, on ? 0.95 : 0.3);
      g.beginPath(); g.arc(d.x, d.y, d.r, 0, 6.283); g.fill();
      if (d.p.knownBad && d.l.id !== 'blockedIn') {
        g.strokeStyle = 'rgba(255, 77, 109, 0.95)'; g.lineWidth = 1.5;
        g.beginPath(); g.arc(d.x, d.y, d.r + 2.5, 0, 6.283); g.stroke();
      }
      if (d.sel || d.hov) {
        g.strokeStyle = 'rgba(228, 235, 255, 0.95)'; g.lineWidth = 1.4;
        g.beginPath(); g.arc(d.x, d.y, d.r + 4 + (this.still ? 0 : Math.sin(t * 4) * 1.2), 0, 6.283); g.stroke();
        const label = placeName(d.p).split(', ').slice(0, 2).join(', ');
        g.font = '600 11.5px Inter, system-ui, sans-serif';
        g.lineWidth = 3.5; g.lineJoin = 'round';
        g.strokeStyle = 'rgba(3, 5, 15, 0.9)';
        g.strokeText(label, d.x + d.r + 8, d.y + 4);
        g.fillStyle = 'rgba(228, 235, 255, 0.95)';
        g.fillText(label, d.x + d.r + 8, d.y + 4);
      }
    }

    // Home.
    if (this.homeXY) {
      const [x, y] = this.homeXY;
      const pulse = this.still ? 0.5 : (t * 0.6) % 1;
      g.strokeStyle = rgba(HOME, 0.6 * (1 - pulse)); g.lineWidth = 1.5;
      g.beginPath(); g.arc(x, y, 6 + pulse * 14, 0, 6.283); g.stroke();
      g.fillStyle = rgba(HOME, 0.25);
      g.beginPath(); g.arc(x, y, 9, 0, 6.283); g.fill();
      g.fillStyle = HOME;
      g.beginPath(); g.arc(x, y, 4.2, 0, 6.283); g.fill();
      g.font = '700 12px Inter, system-ui, sans-serif';
      g.lineWidth = 3.5; g.lineJoin = 'round';
      g.strokeStyle = 'rgba(3, 5, 15, 0.9)';
      g.strokeText('Home', x + 12, y - 9);
      g.fillStyle = HOME;
      g.fillText('Home', x + 12, y - 9);
    }
  }

  // Where everything sits on the screen for the view as it is now.
  _place() {
    const m = this.map;
    this.hits = [];
    this.arcs = [];
    this.homeXY = null;
    this.focus = !!this.sel?.layer;
    if (!m) return;
    const home = m.home ? this._xy(m.home.lon, m.home.lat) : null;
    this.homeXY = home;
    for (const l of this.layers()) {
      const color = STYLE[l.id]?.color || '#9fb3ff';
      l.points.forEach((p, i) => {
        const [x, y] = this._xy(p.lon, p.lat);
        const wt = this._weight(l, p);
        const key = this._key(p);
        const sel = this.sel?.layer === l.id && this.sel.key === key;
        const hov = this.hover?.layer === l.id && this.hover.key === key;
        this.hits.push({ x, y, r: 2.3 + 4.2 * wt, color, l, p, layer: l.id, key, sel, hov });
        if (!home || (i >= MAX_ARCS && !sel)) return;
        const [fx, fy, tx, ty] = l.way === 'out' ? [home[0], home[1], x, y] : [x, y, home[0], home[1]];
        const dx = tx - fx, dy = ty - fy;
        const len = Math.hypot(dx, dy);
        if (len < 6) return;
        // The line bows upwards, more the longer it is.
        let nx = -dy / len, ny = dx / len;
        if (ny > 0) { nx = -nx; ny = -ny; }
        const lift = Math.min(len * 0.22, 160);
        this.arcs.push({ x0: fx, y0: fy, x1: tx, y1: ty, cx: (fx + tx) / 2 + nx * lift, cy: (fy + ty) / 2 + ny * lift, color, wt, sel,
          speed: 0.16 + 0.22 * wt, phase: ((p.lat * 13.37 + p.lon * 7.77) % 1 + 1) % 1 });
      });
    }
    // Heavier places are drawn last, so they sit on top; the one picked sits on top of all.
    this.hits.sort((a, b) => (a.sel - b.sel) || (a.r - b.r));
    this.arcs.sort((a, b) => (a.sel - b.sel) || (a.wt - b.wt));
  }
}
