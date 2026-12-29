// Copyright (C) 2026 Troy Scafuro
// SPDX-License-Identifier: AGPL-3.0-only

// Same Three.js markers, strata colors and additive particle trails as Network Galaxy.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import * as TX from './textures.js';

const TAU = Math.PI * 2;
const V = THREE.Vector3;
const { clamp } = THREE.MathUtils;
const colors = { query: '#ffd75e', db: '#f47fb6', table: '#4f7dff', index: '#8b5cf6', host: '#19c9a0' };
const levels = { critical: '#ff4d6d', warning: '#ffb547', ok: '#a8ecff' };
const text = { critical: '#ff9aae', warning: '#ffd08a', ok: '#f2f6ff' };
const radial = (r, angle, y = 0) => new V(r * Math.cos(angle), y, r * Math.sin(angle));
const add = { transparent: true, blending: THREE.AdditiveBlending, depthWrite: false };
const rate = (n) => n.table.reads + n.table.writes;
const total = (tables) => tables.reduce((s, n) => s + rate(n), 0);

function sprite(group, map, pos, width, color, opacity = 1) {
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ ...add, map, color, opacity }));
  s.position.copy(pos);
  s.scale.set(width, width, 1);
  group.add(s);
  return s;
}

function line(group, points, color, opacity, dash) {
  const settings = { ...add, color, opacity };
  const mat = dash
    ? new THREE.LineDashedMaterial({ ...settings, dashSize: dash, gapSize: 2 })
    : new THREE.LineBasicMaterial(settings);
  const l = new THREE.Line(new THREE.BufferGeometry().setFromPoints(points), mat);
  if (dash) l.computeLineDistances();
  group.add(l);
  return l;
}

// A single points buffer for all moving trails, with the suite's soft-edged particle shader.
class Particles {
  constructor(group, capacity, scale) {
    this.geom = new THREE.BufferGeometry();
    this.pos = new THREE.Float32BufferAttribute(new Float32Array(capacity * 3), 3);
    this.col = new THREE.Float32BufferAttribute(new Float32Array(capacity * 4), 4);
    this.sizes = new THREE.Float32BufferAttribute(new Float32Array(capacity), 1);
    this.geom.setAttribute('position', this.pos);
    this.geom.setAttribute('pcolor', this.col);
    this.geom.setAttribute('size', this.sizes);
    const mat = new THREE.ShaderMaterial({
      ...add,
      uniforms: { uScale: scale },
      vertexShader: `
        attribute float size; attribute vec4 pcolor; varying vec4 vColor; uniform float uScale;
        void main(){ vColor = pcolor; vec4 mv = modelViewMatrix * vec4(position, 1.0);
          gl_PointSize = size * uScale / max(1.0, -mv.z); gl_Position = projectionMatrix * mv; }`,
      fragmentShader: `
        varying vec4 vColor;
        void main(){ vec2 c = gl_PointCoord - 0.5; float d = length(c); if (d > 0.5) discard;
          float a = pow(1.0 - d * 2.0, 1.7); gl_FragColor = vec4(vColor.rgb * (0.7 + 0.8 * a), vColor.a * a); }`,
    });
    const points = new THREE.Points(this.geom, mat);
    points.frustumCulled = false;
    group.add(points);
    this.count = 0;
  }
  push(p, c, alpha, size) {
    const i = this.count++;
    this.pos.setXYZ(i, p.x, p.y, p.z);
    this.col.setXYZW(i, c.r, c.g, c.b, alpha);
    this.sizes.setX(i, size);
  }
  flush() {
    this.geom.setDrawRange(0, this.count);
    this.pos.needsUpdate = this.col.needsUpdate = this.sizes.needsUpdate = true;
    this.count = 0;
  }
}

function starfield(scene, scale) {
  const stars = new Particles(scene, 2600, scale);
  const white = new THREE.Color('#d4e0ff');
  for (let i = 0; i < 2600; i++) {
    const p = new V().randomDirection().multiplyScalar(1500 + Math.random() * 1500);
    stars.push(p, white, 0.35 + Math.random() * 0.5, 4 + Math.random() * 7);
  }
  stars.flush();
}

export class MapScene {
  constructor(canvas, onPick, onGroup, onHover) {
    this.canvas = canvas;
    this.labelHost = document.getElementById('mapLabels');
    this.labels = true;
    this.play = !matchMedia('(prefers-reduced-motion: reduce)').matches;
    this.mode = 'Health';
    this.time = 0;
    this.hits = [];
    this.scene = new THREE.Scene();
    this.root = new THREE.Group();
    this.scene.add(this.root);
    this.camera = new THREE.PerspectiveCamera(40, 1, 1, 6000);
    this.scale = { value: 800 };
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    this.renderer.setClearColor(0x03050c);
    this.controls = new OrbitControls(this.camera, canvas);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.09;
    this.controls.enablePan = false;
    this.controls.minDistance = 115;
    this.controls.maxDistance = 1800;
    this.controls.addEventListener('change', () => {
      this.dirty = true;
    });
    starfield(this.scene, this.scale);
    this.bind(onPick, onGroup, onHover);
    new ResizeObserver(() => this.resize()).observe(canvas);
    let last = 0;
    this.renderer.setAnimationLoop((now) => {
      if (!this.visible || !this.w) return;
      this.controls.update();
      if (!this.dirty && (!this.play || now - last < 30)) return;
      if (this.play) this.time += Math.min(now - last, 80) / 1000;
      last = now;
      if (this.dirty) this.style();
      this.animate();
      this.renderer.render(this.scene, this.camera);
      if (this.dirty) this.placeLabels();
      this.dirty = false;
    });
  }

  bind(onPick, onGroup, onHover) {
    const c = this.canvas;
    const target = (e) => {
      const x = e.offsetX,
        y = e.offsetY;
      return (
        this.hits.find(
          (p) => p.box && x >= p.box.x && x <= p.box.x + p.box.w && y >= p.box.y && y <= p.box.y + p.box.h,
        ) || this.hits.find((p) => Math.hypot(x - p.x, y - p.y) < p.r)
      );
    };
    let start;
    c.onpointerdown = (e) => {
      start = { x: e.clientX, y: e.clientY };
      c.style.cursor = 'grabbing';
      onHover(null);
    };
    c.onpointermove = (e) => {
      if (e.buttons) return;
      const p = target(e);
      if (this.hover !== p?.id) {
        this.hover = p?.id;
        this.dirty = true;
      }
      c.style.cursor = p ? 'pointer' : 'grab';
      onHover(p?.node, e, p?.hint);
    };
    c.onpointerleave = () => {
      this.hover = null;
      onHover(null);
      this.dirty = true;
    };
    c.onpointerup = (e) => {
      if (start && Math.hypot(start.x - e.clientX, start.y - e.clientY) < 5) {
        const p = target(e);
        if (p?.group) onGroup(p.group === this.data.db ? '' : p.group);
        else onPick(p?.node?.id);
      }
      c.style.cursor = 'grab';
      start = null;
    };
    c.onpointercancel = () => {
      start = null;
    };
    c.onkeydown = (e) => {
      if (['+', '=', '-', '0'].includes(e.key)) this.zoom(e.key === '0' ? 0 : e.key === '-' ? 0.85 : 1.2);
      if (['ArrowLeft', 'ArrowRight'].includes(e.key)) {
        this.camera.position.applyAxisAngle(new V(0, 1, 0), e.key === 'ArrowLeft' ? -0.15 : 0.15);
        this.controls.update();
      }
    };
  }

  resize() {
    const { clientWidth: w, clientHeight: h } = this.canvas;
    if (!w || !h || (this.w === w && this.h === h)) return;
    this.w = w;
    this.h = h;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.scale.value = (h * this.renderer.getPixelRatio()) / (2 * Math.tan((this.camera.fov * Math.PI) / 360));
    this.dirty = true;
    if (this.visible) {
      if (this.stack && this.layerSpacing() !== this.spacing) this.rebuild();
      this.frame();
    }
  }

  frame() {
    const { w, h, camera, stack } = this;
    const narrow = w < 600;
    const f = Math.tan((camera.fov * Math.PI) / 360);
    const radius = stack ? 165 : 174;
    const usableHeight = Math.max(220, h - (narrow ? 170 : 135));
    const dist = Math.max(
      (radius * h) / (Math.max(w - 35, 240) * f),
      ((stack ? 131 : 128) * h) / (usableHeight * f),
    );
    const angle = stack ? 0.355 : narrow ? 1.15 : 0.7;
    camera.position.set(0, Math.sin(angle) * dist, Math.cos(angle) * dist);
    camera.zoom = 1;
    camera.setViewOffset(w, h, stack && !narrow ? -Math.min(52, w * 0.05) : 0, stack ? 12 : 28, w, h);
    this.controls.target.set(0, 0, 0);
    this.controls.update();
    this.dirty = true;
  }

  zoom(factor) {
    if (!factor) return this.frame();
    const p = this.camera.position;
    p.setLength(clamp(p.length() / factor, this.controls.minDistance, this.controls.maxDistance));
    this.controls.update();
  }

  update(data) {
    this.visible = ['galaxy', 'strata'].includes(data.view);
    this.data = data;
    if (!this.visible) return;
    this.stack = data.view === 'strata';
    this.byId = new Map(data.tables.map((n) => [n.id, n]));
    const key = [data.view, ...this.byId.keys()].join('|');
    if (key !== this.key) {
      this.key = key;
      this.rebuild();
      this.frame();
    }
    this.dirty = true;
  }

  marker(kind, pos, id, caption, color, width, hint = '') {
    const map = { table: TX.star, query: TX.hexOutline, index: TX.hexOutline, db: TX.diamond }[kind];
    const glow = sprite(this.root, TX.glow(), pos, width * (kind === 'table' ? 4 : 2), color, 0.6);
    const core = map ? sprite(this.root, map(), pos, width, color) : null;
    const m = { kind, pos, id, glow, core, width, hint };
    if (kind === 'table') m.ring = sprite(this.root, TX.ring(), pos, 13, '#ffffff', 0);
    if (kind === 'db') m.group = id;
    if (caption) {
      const el = document.createElement('div');
      el.className = 'lbl ' + kind;
      const name = document.createElement('div');
      name.className = 'n';
      name.textContent = caption;
      const metric = document.createElement('div');
      metric.className = 'm';
      el.append(name, metric);
      this.labelHost.append(el);
      m.el = el;
      m.metric = metric;
    }
    this.markers.push(m);
    return m;
  }

  layer(kind, title, summary, y, r) {
    const color = colors[kind];
    const disc = new THREE.Mesh(
      new THREE.PlaneGeometry(2 * r, 2 * r),
      new THREE.MeshBasicMaterial({
        ...add,
        map: TX.planeFill(),
        color,
        opacity: 0.14,
        side: THREE.DoubleSide,
      }),
    );
    disc.rotation.x = -Math.PI / 2;
    disc.position.y = y;
    this.root.add(disc);
    line(
      this.root,
      Array.from({ length: 129 }, (_, i) => radial(r, (TAU * i) / 128, y)),
      color,
      0.6,
    );
    const el = document.createElement('div');
    el.className = 'lbl layer';
    el.style.color = color;
    el.innerHTML = `<div class="n">${title}</div><div class="m">${summary}</div>`;
    this.labelHost.append(el);
    this.layers.push({ el, y, r });
  }

  link(from, to, color, arch, ids, kind = 'flow') {
    const mid = from.clone().lerp(to, 0.5);
    mid.y += arch;
    const curve = new THREE.QuadraticBezierCurve3(from, mid, to);
    const dash = kind === 'observed' ? 3 : kind === 'inferred' ? 0.55 : 0;
    const path = line(this.root, curve.getPoints(32), color, 0.33, dash);
    this.links.push({ curve, path, ids, kind, color: new THREE.Color(color), phase: this.links.length * 0.37 });
  }

  // Let stacked layers use the extra vertical space on a phone.
  layerSpacing() {
    return clamp(((this.h - 130) / this.w) * 1.32, 1, 2.2);
  }

  rebuild() {
    // Sprites share geometry and cached textures. Only dispose the per-map allocations.
    this.root.traverse((o) => {
      if (!o.isSprite) o.geometry?.dispose();
      o.material?.dispose();
    });
    this.root.clear();
    this.labelHost.replaceChildren();
    this.markers = [];
    this.layers = [];
    this.links = [];
    const { groups, tables, edges, server, findings } = this.data;
    const multi = groups.length > 1;
    const stack = this.stack;
    const gap = (this.spacing = this.layerSpacing());
    const hostPos = new V(0, stack ? -98 * gap : 0, 0);
    const host = this.marker('host', hostPos, server, server, '#c6fff0', 18);
    host.metric.textContent = 'MySQL 8.0';
    const box = new THREE.BoxGeometry(18, 7, 11);
    const wire = new THREE.LineSegments(
      new THREE.EdgesGeometry(box),
      new THREE.LineBasicMaterial({ ...add, color: '#c6fff0' }),
    );
    wire.position.copy(hostPos);
    this.root.add(wire);
    box.dispose();
    const positions = new Map();
    if (stack) {
      const count = (level) => findings.filter((f) => f.severity === level).length;
      const indexCount = tables.reduce((n, t) => n + t.table.indexes.length, 0);
      this.layer('query', 'Queries', tables.length + ' patterns', 94 * gap, 137);
      this.layer('db', 'Databases', groups.length + ' in view', 48 * gap, 74);
      this.layer(
        'table',
        'Tables',
        tables.length + ' · ' + count('critical') + ' critical · ' + count('warning') + ' warning',
        0,
        115,
      );
      this.layer('index', 'Indexes', indexCount + ' indexes', -51 * gap, 93);
      this.layer('host', 'Server', '1 instance', -98 * gap, 49);
    } else this.dust(groups);

    groups.forEach(({ name, color }, i) => {
      const members = tables.filter((n) => n.namespace === name);
      const center = (TAU * i) / groups.length - 0.52;
      const dbPos = stack ? radial(multi ? 52 : 0, center, 48 * gap) : radial(multi ? 51 : 46, center, 4);
      const db = this.marker('db', dbPos, name, name, colors.db, 16);
      db.members = members.map((n) => n.id);
      if (!stack) this.link(dbPos, hostPos, color, 12, db.members);
      members.forEach((node, j) => {
        const id = node.id;
        // Each database occupies a sector. Two staggered rows keep related tables together.
        const angle = stack
          ? center + ((j - 2.5) * TAU) / tables.length
          : multi
            ? center + ((j % 3) - 1) * 0.57 + (j >= 3 ? 0.29 : -0.12)
            : center + ((j + 0.5) * TAU) / members.length;
        // Stagger dense samples so adjacent tables don't occupy the same point on screen.
        const dense = members.length > 32;
        const pos = stack
          ? radial(dense ? 53 + (j % 4) * 18 : 102, angle)
          : radial(dense ? 72 + (j % 4) * 25 : multi ? (j < 3 ? 89 : 138) : 122, angle, Math.sin(j * 7) * 3);
        positions.set(id, pos);
        const width = (dense ? 4 : 6) + Math.log2(1 + node.table.mb / 900) * 1.55;
        const m = this.marker('table', pos, id, node.name, levels.ok, width);
        m.dbColor = color;
        this.link(dbPos, pos, stack ? '#ffafda' : color, stack ? 4 : 21, [id]);
        if (!stack) return;
        const query = radial(dense && j % 2 ? 112 : 131, angle, 94 * gap);
        this.marker('query', query, id, null, colors.query, dense ? 7 : 12, 'Query pattern');
        this.link(query, dbPos, colors.query, 8, [id]);
        const keys = node.table.indexes;
        keys.forEach((key, k) => {
          const idx = radial(
            dense ? 40 + k * 14 + (j % 2) * 7 : 79,
            angle + (k - (keys.length - 1) / 2) * 0.075,
            -51 * gap,
          );
          this.marker(
            'index',
            idx,
            id,
            null,
            colors.index,
            dense ? 4 : 6,
            (k ? 'Index · ' : 'Primary key · ') + key,
          );
          this.link(pos, idx, '#9985ff', 0, [id], 'drop');
          if (k === 0) this.link(idx, hostPos, colors.host, 0, [id], 'drop');
        });
      });
    });
    for (const e of edges) {
      const a = positions.get(e.source),
        b = positions.get(e.target);
      if (a && b) this.link(a, b, '#92cbff', stack ? 15 : 26, [e.source, e.target], e.type);
    }
    this.trails = new Particles(this.root, this.links.length * 32, this.scale);
  }

  dust(groups) {
    const dust = new Particles(this.root, 3400, this.scale);
    const white = new THREE.Color('#c8dcff');
    const gauss = () => Math.random() + Math.random() + Math.random() - 1.5;
    sprite(this.root, TX.nebula(), new V(), 165, '#9fc4ff', 0.53);
    for (let i = 0; i < 520; i++) {
      dust.push(radial(gauss() * 68, TAU * Math.random(), gauss() * 7), white, 0.25, 1 + Math.random() * 3);
    }
    for (const r of [52, 89, 138, 164]) {
      for (let i = 0; i < 155; i++) dust.push(radial(r, (TAU * i) / 155), white, 0.36, 2.3);
    }
    groups.forEach(({ color }, i) => {
      const c = new THREE.Color(color);
      for (let k = 0; k < 660; k++) {
        const r = 30 + Math.random() * 119;
        const a = (TAU * i) / groups.length - 0.52 + (r - 90) * 0.007 + gauss() * (groups.length === 1 ? 5 : 1.03);
        dust.push(radial(r, a, gauss() * 7), c, 0.13 + Math.random() * 0.27, 1.6 + Math.random() * 3.6);
      }
    });
    dust.flush();
  }

  style() {
    const selected = this.hover || this.data.selected;
    const active = this.byId.get(selected);
    const related = new Set([selected]);
    for (const e of this.data.edges) {
      if (e.source === selected || e.target === selected) {
        related.add(e.target);
        related.add(e.source);
      }
    }
    const inFocus = (id) => !selected || related.has(id) || this.byId.get(id)?.namespace === selected;
    for (const m of this.markers) {
      const n = this.byId.get(m.id);
      const lit = m.kind === 'host' || inFocus(m.id) || (m.group === active?.namespace && m.kind === 'db');
      const focus = m.id === selected;
      m.node = n;
      m.opacity = lit ? 1 : 0.18;
      m.glow.material.opacity = 0.55 * m.opacity;
      if (m.core) m.core.material.opacity = m.opacity;
      if (m.el) m.el.style.opacity = lit ? '1' : '.22';
      if (m.kind === 'db') {
        m.metric.textContent = m.members.length + ' tables';
      }
      if (m.kind !== 'table') continue;
      const level = n.risk.level;
      const ops = rate(n);
      const tint =
        this.mode === 'Activity'
          ? ops > 550
            ? '#ff9c67'
            : ops > 260
              ? '#c88aff'
              : '#62deff'
          : this.mode === 'Database'
            ? m.dbColor
            : levels[level];
      m.core.material.color.set(tint).lerp(new THREE.Color('#ffffff'), level === 'ok' ? 0.68 : 0.14);
      m.glow.material.color.set(tint);
      m.ring.material.color.set(focus ? '#ffffff' : levels[level]);
      m.ring.material.opacity = focus ? 0.95 : level === 'ok' ? 0 : 0.68 * m.opacity;
      m.el.style.color = text[level];
      m.metric.textContent =
        level === 'ok'
          ? ops.toLocaleString('en-US') + ' ops/s'
          : this.data.findings.find((f) => f.subject === n.id)?.category === 'storage'
            ? 'Storage growth'
            : n.table.p95 + ' ms p95';
    }
    for (const l of this.links) {
      const members = l.ids.map((id) => this.byId.get(id));
      const amount = clamp(total(members) / 850, 0, 1);
      const bright = l.ids.some((id) => id === selected || this.byId.get(id).namespace === selected);
      const dim = selected && !bright;
      const drop = l.kind === 'drop';
      const strength = this.byId.size > 32 && !bright ? 0.33 : drop ? 0.65 : this.stack ? 0.86 : 1;
      l.opacity = dim ? 0.07 : strength * (0.48 + amount * 0.52);
      l.path.material.opacity = bright ? 0.92 : dim ? 0.055 : strength * (0.26 + amount * 0.35);
      l.count = l.kind === 'inferred' ? 0 : drop ? 2 : Math.round(2 + amount * 6);
      l.speed = 0.14 + 0.24 * amount;
      l.size = (drop ? 2.15 : this.stack ? 4.15 : 5.45) * (bright ? 1.2 : 1);
    }
  }

  animate() {
    const t = this.time;
    const p = new V();
    for (const m of this.markers) {
      if (m.kind !== 'table') continue;
      const pulse = m.node.risk.level === 'critical' ? 1 + 0.2 * Math.sin(t * 4) : 1;
      const d = m.width * 4 * pulse;
      m.glow.scale.set(d, d, 1);
      m.ring.scale.set(13 * pulse, 13 * pulse, 1);
    }
    for (const l of this.links) {
      for (let i = 0; i < l.count; i++) {
        const head = (t * l.speed + l.phase + i / l.count) % 1;
        for (let k = 0; k < 4; k++) {
          const u = head - k * 0.012;
          if (u < 0) break;
          l.curve.getPoint(u, p);
          this.trails.push(p, l.color, l.opacity * (1 - k * 0.23), l.size * (1 - k * 0.12));
        }
      }
    }
    this.trails.flush();
  }

  placeLabels() {
    const { w, h, camera } = this;
    const project = (p) => {
      const v = p.clone().project(camera);
      return { x: ((v.x + 1) * w) / 2, y: ((1 - v.y) * h) / 2, z: v.z };
    };
    const boxes = [];
    const reserved = (el) => {
      const r = el.getBoundingClientRect(),
        base = this.canvas.getBoundingClientRect();
      boxes.push({ x: r.x - base.x, y: r.y - base.y, w: r.width, h: r.height });
    };
    for (const selector of ['#legend', '#controls', '#zoom']) reserved(document.querySelector(selector));
    for (const { el, y, r } of this.layers) {
      el.hidden = !this.labels;
      if (!this.labels) continue;
      const left = new V(-1, 0, 0).applyQuaternion(camera.quaternion).multiplyScalar(r);
      left.y = y;
      const pt = project(left);
      const x = Math.max(8, pt.x - el.offsetWidth - 26);
      const dy = x === 8 ? -30 : 0;
      el.style.transform = `translate(${x}px,${pt.y + dy - el.offsetHeight / 2}px)`;
      reserved(el);
    }
    const items = this.markers.map((m) => ({
      ...project(m.pos),
      m,
      id: m.id,
      group: m.group,
      node: m.node,
      hint: m.hint,
      r: m.kind === 'index' ? 6 : m.kind === 'query' ? 10 : 14,
    }));
    this.hits = items.filter((p) => p.m.kind !== 'host' && p.z < 1).sort((a, b) => a.z - b.z);
    for (const { x, y, m } of items) {
      if (m.kind === 'index') continue;
      const s = m.kind === 'table' ? 7 : 11;
      boxes.push({ x: x - s, y: y - s, w: 2 * s, h: 2 * s });
    }
    const rank = (p) =>
      p.id === this.data.selected
        ? 5
        : p.m.kind === 'host'
          ? 4
          : p.m.group
            ? 3
            : p.node?.risk.level !== 'ok'
              ? 2
              : 1;
    for (const p of items.filter((p) => p.m.el).sort((a, b) => rank(b) - rank(a))) {
      const { el, metric, kind } = p.m;
      el.hidden = true;
      if (!this.labels || p.z > 1 || p.x < 0 || p.y < 0 || p.x > w || p.y > h) continue;
      el.hidden = false;
      const compact =
        (kind === 'table' && (this.stack || w < 680) && p.id !== this.data.selected) || (this.stack && w < 680);
      const pad = kind === 'table' ? 12 : 16;
      let placed = false;
      for (const two of compact ? [false] : [true, false]) {
        metric.hidden = !two;
        const width = el.offsetWidth,
          height = el.offsetHeight;
        const choices = [
          [-width / 2, -height - pad],
          [-width / 2, pad],
          [pad, -height / 2],
          [-width - pad, -height / 2],
        ];
        for (const [dx, dy] of choices) {
          const x = p.x + dx,
            y = p.y + dy;
          if (
            x < 3 ||
            y < 2 ||
            x + width > w - 3 ||
            y + height > h - 2 ||
            boxes.some((b) => x < b.x + b.w + 3 && x + width > b.x - 3 && y < b.y + b.h + 2 && y + height > b.y - 2)
          )
            continue;
          el.style.transform = `translate(${Math.round(x)}px,${Math.round(y)}px)`;
          p.box = { x, y, w: width, h: height };
          boxes.push(p.box);
          placed = true;
          break;
        }
        if (placed) break;
      }
      el.hidden = !placed;
    }
  }
}
