// The 3D grove: a cone tree in layers. You at the core (L0), themes on the first
// plate (L1), threads above them (L2), notes and books in the canopy (L3).
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
import { CSS2DRenderer, CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';

const LAYER_Y = [0, 24, 46, 64];
const LAYER_NAMES = ['', 'L1 · THEMES', 'L2 · THREADS', 'L3 · NOTES & BOOKS'];
const MOMENTUM = { active: 1, cooling: 0.62, undated: 0.55, dormant: 0.28 };
const BOOK = new THREE.Color('#ffc46b');
const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;

function radialTexture(stops) {
  const c = document.createElement('canvas');
  c.width = c.height = 128;
  const g = c.getContext('2d');
  const grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  stops.forEach(([at, a]) => grad.addColorStop(at, `rgba(255,255,255,${a})`));
  g.fillStyle = grad;
  g.fillRect(0, 0, 128, 128);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}
const GLOW = radialTexture([[0, 1], [0.15, 0.7], [0.45, 0.12], [1, 0]]);
const DOT = radialTexture([[0, 1], [0.35, 0.9], [0.6, 0.25], [1, 0]]);
const PLATE = radialTexture([[0, 0], [0.55, 0.05], [0.93, 0.32], [1, 0]]);

function hash01(s) {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return ((h >>> 0) % 10000) / 10000;
}

function ageFactor(day, today) {
  if (!day) return 0.45;
  const days = (Date.parse(today) - Date.parse(day)) / 864e5;
  if (!(days >= 0)) return 1;
  return days <= 45 ? 1 : Math.max(0.3, 1 - (days - 45) / 900);
}

function label(text, cls, color, sub) {
  const el = document.createElement('div');
  el.className = `lbl ${cls}`;
  el.textContent = text;
  if (color) el.style.color = color;
  if (sub) {
    const s = document.createElement('small');
    s.textContent = sub;
    el.appendChild(s);
  }
  return new CSS2DObject(el);
}

const additive = (opts) => ({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, ...opts });

export function createScene(stage, labelHost) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  stage.appendChild(renderer.domElement);
  const labels = new CSS2DRenderer({ element: labelHost });

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x03050b);
  scene.fog = new THREE.FogExp2(0x03050b, 0.0042);
  const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 3000);
  const controls = new OrbitControls(camera, renderer.domElement);
  Object.assign(controls, { enableDamping: true, dampingFactor: 0.06, autoRotate: !reduceMotion, autoRotateSpeed: 0.3,
                            minDistance: 8, maxDistance: 700, maxPolarAngle: Math.PI * 0.92 });

  const composer = new EffectComposer(renderer);
  composer.addPass(new RenderPass(scene, camera));
  const bloom = new UnrealBloomPass(new THREE.Vector2(1, 1), 0.62, 0.5, 0.22);
  composer.addPass(bloom);
  composer.addPass(new OutputPass());

  // distant stars
  {
    const n = 1800, pos = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      const r = 300 + Math.random() * 500, th = Math.random() * Math.PI * 2, ph = Math.acos(2 * Math.random() - 1);
      pos.set([r * Math.sin(ph) * Math.cos(th), r * Math.cos(ph) * 0.6, r * Math.sin(ph) * Math.sin(th)], i * 3);
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    scene.add(new THREE.Points(g, new THREE.PointsMaterial({ color: 0x5c75a8, size: 1.4, sizeAttenuation: false, transparent: true, opacity: 0.55, fog: false })));
  }

  const world = new THREE.Group();
  scene.add(world);
  let groups = {}, nodes = [], pickables = [], notePoints = null, bookMeshes = [], bridgePulses = [], tweens = null;
  let halo = null, selectCb = () => {}, focusState = null, grove = null, overview = null, idleTimer = 0;
  const raycaster = new THREE.Raycaster();
  raycaster.params.Points.threshold = 0.9;

  function clear() {
    world.traverse((o) => {
      o.geometry?.dispose?.();
      if (o.material && ![GLOW, DOT, PLATE].includes(o.material.map)) o.material.dispose?.();
    });
    world.clear();
    groups = {}; nodes = []; pickables = []; notePoints = null; bookMeshes = []; bridgePulses = []; halo = null;
  }

  function group(key) {
    groups[key] = new THREE.Group();
    world.add(groups[key]);
    return groups[key];
  }

  function glow(color, scale, opacity) {
    const s = new THREE.Sprite(new THREE.SpriteMaterial(additive({ map: GLOW, color, opacity })));
    s.scale.setScalar(scale);
    return s;
  }

  function tube(curve, radius, color, opacity, parent) {
    const m = new THREE.Mesh(new THREE.TubeGeometry(curve, 48, radius, 6, false),
                             new THREE.MeshBasicMaterial(additive({ color, opacity })));
    m.userData.baseOpacity = opacity;
    parent.add(m);
    return m;
  }

  function plate(y, radius, name, parent) {
    const disc = new THREE.Mesh(new THREE.CircleGeometry(radius, 96),
                                new THREE.MeshBasicMaterial(additive({ map: PLATE, color: 0x3a7bd5, opacity: 0.16, side: THREE.DoubleSide })));
    disc.rotation.x = -Math.PI / 2;
    disc.position.y = y;
    parent.add(disc);
    for (const [r, o] of [[radius, 0.35], [radius * 0.985, 0.12]]) {
      const pts = new THREE.EllipseCurve(0, 0, r, r).getPoints(160).map((p) => new THREE.Vector3(p.x, y, p.y));
      parent.add(new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(pts),
                                    new THREE.LineBasicMaterial(additive({ color: 0x5fa8ff, opacity: o }))));
    }
    const ticks = [];
    for (let i = 0; i < 72; i++) {
      const a = (i / 72) * Math.PI * 2, len = i % 6 === 0 ? 2.2 : 0.9;
      ticks.push(new THREE.Vector3(Math.cos(a) * radius, y, Math.sin(a) * radius),
                 new THREE.Vector3(Math.cos(a) * (radius - len), y, Math.sin(a) * (radius - len)));
    }
    parent.add(new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(ticks),
                                      new THREE.LineBasicMaterial(additive({ color: 0x5fa8ff, opacity: 0.3 }))));
    if (name) {
      const l = label(name, 'lbl-layer');
      l.position.set(radius + 3, y, 0);
      parent.add(l);
    }
  }

  function build(data) {
    clear();
    grove = data;
    const themes = data.themes, today = data.meta.today;
    const g1 = group('1'), g2 = group('2'), g3 = group('3'), gb = group('bridges'), gv = group('voices'), g0 = group('0');

    const footprint = themes.map((t) => 7 + 2.3 * Math.max(1, t.threads.length));
    const total = footprint.reduce((a, r) => a + r + 6, 0);
    const R1 = Math.max(20, total / Math.PI);
    const outer = R1 + Math.max(...footprint, 8) + 9;
    let acc = 0;

    // L0: you
    const core = new THREE.Mesh(new THREE.IcosahedronGeometry(2.4, 1),
                                new THREE.MeshBasicMaterial({ color: 0x9fe8ff, wireframe: true, transparent: true, opacity: 0.9 }));
    core.userData.spin = true;
    g0.add(core, glow(0x7fdcff, 12, 0.6));
    const coreDot = new THREE.Mesh(new THREE.SphereGeometry(0.8, 24, 12), new THREE.MeshBasicMaterial({ color: 0x9fe8ff }));
    g0.add(coreDot);
    const you = label('YOU', 'lbl-theme', '#9fe8ff', `${data.counts.notes} notes · ${data.counts.books} books`);
    you.position.set(0, -6, 0);
    g0.add(you);
    const floor = new THREE.PolarGridHelper(R1 * 0.75, 16, 6, 96, 0x16305a, 0x0d1d38);
    floor.material.transparent = true;
    floor.material.opacity = 0.5;
    floor.position.y = -1;
    g0.add(floor);

    plate(LAYER_Y[1], R1 + 6, LAYER_NAMES[1], g1);
    plate(LAYER_Y[2], outer, LAYER_NAMES[2], g2);
    plate(LAYER_Y[3], outer + 4, LAYER_NAMES[3], g3);

    const notePos = [], noteCol = [], noteMeta = [], linePos = [], lineCol = [];
    const books = { read: [], other: [] };
    const themePos = {};

    themes.forEach((t, i) => {
      const span = ((footprint[i] + 6) / total) * Math.PI * 2;
      const a = acc + span / 2;
      acc += span;
      const color = new THREE.Color(t.color);
      const m = MOMENTUM[t.momentum] ?? 0.5;
      const pos = new THREE.Vector3(Math.cos(a) * R1, LAYER_Y[1], Math.sin(a) * R1);
      themePos[t.name] = pos;
      const r = Math.min(4.6, 1.2 + 0.42 * Math.sqrt(t.notes + t.books_read * 0.5));

      const orb = new THREE.Mesh(new THREE.SphereGeometry(r, 32, 16), new THREE.MeshBasicMaterial({ color: color.clone().multiplyScalar(0.35 + m) }));
      orb.position.copy(pos);
      const halo1 = glow(color, r * 4.5, 0.7 * m);
      halo1.position.copy(pos);
      const info = { type: 'theme', theme: t.name, label: t.name, sub: `${t.notes} notes · ${t.momentum}` };
      orb.userData = { ...info, base: orb.material.color.clone(), glow: halo1, pulse: t.momentum === 'active', r };
      g1.add(orb, halo1);
      pickables.push(orb);
      const tl = label(t.name, 'lbl-theme', t.color, `${t.notes} notes · ${t.momentum}`);
      tl.position.set(pos.x, pos.y - r - 3.2, pos.z);
      g1.add(tl);
      nodes.push({ kind: 'theme', theme: t.name, obj: orb, label: tl, pos });

      const branch = new THREE.CubicBezierCurve3(new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, LAYER_Y[1] * 0.55, 0),
        new THREE.Vector3(pos.x * 0.45, LAYER_Y[1] * 0.95, pos.z * 0.45), pos);
      const bt = tube(branch, 0.12 + 0.05 * Math.sqrt(t.notes), color, 0.55 * m + 0.15, g1);
      nodes.push({ kind: 'edge', theme: t.name, obj: bt });

      const n = t.threads.length, tr = footprint[i] - 3;
      t.threads.forEach((th, j) => {
        const ta = a + (j / n) * Math.PI * 2 + (n > 1 ? 0 : 0.0);
        const tp = new THREE.Vector3(pos.x + Math.cos(ta) * tr * (n > 1 ? 1 : 0.4), LAYER_Y[2], pos.z + Math.sin(ta) * tr * (n > 1 ? 1 : 0.4));
        const tm = MOMENTUM[th.momentum] ?? 0.5;
        const tcol = color.clone().lerp(new THREE.Color(0xffffff), 0.25);
        const sr = Math.min(2.2, 0.55 + 0.24 * Math.sqrt(th.notes.length + th.books.length * 0.5));
        const node = new THREE.Mesh(new THREE.SphereGeometry(sr, 24, 12), new THREE.MeshBasicMaterial({ color: tcol.clone().multiplyScalar(0.3 + tm) }));
        node.position.copy(tp);
        const h2 = glow(tcol, sr * 5, 0.7 * tm);
        h2.position.copy(tp);
        node.userData = { type: 'thread', theme: t.name, thread: th.name, label: th.name,
                          sub: `${t.name} · ${th.notes.length} notes`, base: node.material.color.clone(), glow: h2 };
        g2.add(node, h2);
        pickables.push(node);
        const ll = label(th.name, 'lbl-thread', '#cfe0ff');
        ll.position.set(tp.x, tp.y + sr + 1.2, tp.z);
        g2.add(ll);
        nodes.push({ kind: 'thread', theme: t.name, thread: th.name, obj: node, label: ll, pos: tp });
        const twig = new THREE.QuadraticBezierCurve3(pos, new THREE.Vector3(pos.x + (tp.x - pos.x) * 0.15, LAYER_Y[2] - 2, pos.z + (tp.z - pos.z) * 0.15), tp);
        const tt = tube(twig, 0.05 + 0.03 * Math.sqrt(th.notes.length), color, 0.4 * tm + 0.1, g2);
        nodes.push({ kind: 'edge', theme: t.name, thread: th.name, obj: tt });

        th.notes.forEach((id, k) => {
          const it = data.items[id];
          const ang = k * 2.39996 + hash01(id) * 0.3, rad = 1.3 + 0.6 * Math.sqrt(k + 1);
          const p = [tp.x + Math.cos(ang) * rad, LAYER_Y[3] + (hash01(id + 'y') - 0.5) * 3 + ageFactor(it.date, today) * 2, tp.z + Math.sin(ang) * rad];
          notePos.push(...p);
          const c = color.clone().lerp(new THREE.Color(0xffffff), 0.15).multiplyScalar(0.25 + ageFactor(it.date, today));
          noteCol.push(c.r, c.g, c.b);
          noteMeta.push({ id, theme: t.name, thread: th.name, also: it.also, base: c });
          linePos.push(tp.x, tp.y, tp.z, ...p);
          lineCol.push(c.r * 0.5, c.g * 0.5, c.b * 0.5, c.r * 0.5, c.g * 0.5, c.b * 0.5);
        });
        th.books.forEach((id, k) => {
          const it = data.items[id];
          const ang = k * 2.39996 + 1.2, rad = 1.6 + 0.55 * Math.sqrt(k + 1);
          const p = new THREE.Vector3(tp.x + Math.cos(ang) * rad, LAYER_Y[3] - 5 - (k % 3) * 0.6, tp.z + Math.sin(ang) * rad);
          (it.shelf === 'read' ? books.read : books.other).push({ id, theme: t.name, thread: th.name, p, m: tm });
        });
      });
    });

    if (notePos.length) {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(notePos, 3));
      g.setAttribute('color', new THREE.Float32BufferAttribute(noteCol, 3));
      notePoints = new THREE.Points(g, new THREE.PointsMaterial(additive({ size: 1.5, map: DOT, vertexColors: true })));
      notePoints.userData = { type: 'notes', meta: noteMeta };
      g3.add(notePoints);
      pickables.push(notePoints);
      const lg = new THREE.BufferGeometry();
      lg.setAttribute('position', new THREE.Float32BufferAttribute(linePos, 3));
      lg.setAttribute('color', new THREE.Float32BufferAttribute(lineCol, 3));
      const lines = new THREE.LineSegments(lg, new THREE.LineBasicMaterial(additive({ vertexColors: true, opacity: 0.35 })));
      lines.userData.noteLines = true;
      g3.add(lines);
    }

    for (const [shelf, list] of Object.entries(books)) {
      if (!list.length) continue;
      const mesh = new THREE.InstancedMesh(new THREE.OctahedronGeometry(0.62),
        new THREE.MeshBasicMaterial({ color: 0xffffff, wireframe: shelf !== 'read', transparent: true, opacity: 0.95 }), list.length);
      const mtx = new THREE.Matrix4();
      list.forEach((b, i) => {
        mtx.makeRotationY(hash01(b.id) * Math.PI);
        mtx.setPosition(b.p);
        mesh.setMatrixAt(i, mtx);
        b.base = BOOK.clone().multiplyScalar(shelf === 'read' ? 0.55 + 0.45 * b.m : 0.6);
        mesh.setColorAt(i, b.base);
      });
      mesh.userData = { type: 'books', list };
      g3.add(mesh);
      pickables.push(mesh);
      bookMeshes.push(mesh);
    }

    // bridges arc over the top of the tree, between the themes they connect
    for (const b of data.bridges) {
      const pa = themePos[b.a], pb = themePos[b.b];
      if (!pa || !pb) continue;
      const mid = pa.clone().add(pb).multiplyScalar(0.5);
      const ctrl = new THREE.Vector3(mid.x * 0.3, LAYER_Y[1] + 12 + pa.distanceTo(pb) * 0.22, mid.z * 0.3);
      const curve = new THREE.QuadraticBezierCurve3(pa, ctrl, pb);
      const arc = tube(curve, 0.06 + 0.05 * Math.log2(1 + b.count), new THREE.Color(0xbfe9ff), 0.55, gb);
      arc.userData = { ...arc.userData, type: 'bridge', a: b.a, b: b.b, label: `${b.a} ↔ ${b.b}`, sub: `${b.count} notes link these themes` };
      pickables.push(arc);
      nodes.push({ kind: 'bridge', a: b.a, b: b.b, obj: arc, pos: curve.getPoint(0.5) });
      for (let k = 0; k < Math.min(3, b.count); k++) {
        const s = glow(0xe8f8ff, 2.2, 0.9);
        s.userData = { curve, offset: k / Math.min(3, b.count) };
        gb.add(s);
        bridgePulses.push(s);
      }
    }

    // other blygs you quote: distant voices on an outer ring, tied to the themes where you quote them
    const voices = data.voices || [];
    voices.forEach((v, i) => {
      const a = (i / voices.length) * Math.PI * 2 + 0.3, rad = outer + 22;
      const p = new THREE.Vector3(Math.cos(a) * rad, LAYER_Y[1] + 8, Math.sin(a) * rad);
      const gem = new THREE.Mesh(new THREE.OctahedronGeometry(0.9 + 0.25 * Math.sqrt(v.count)),
                                 new THREE.MeshBasicMaterial({ color: 0xd6c8ff, wireframe: true, transparent: true, opacity: 0.9 }));
      gem.position.copy(p);
      const shine = glow(0xb9a6ff, 5, 0.5);
      shine.position.copy(p);
      gem.userData = { type: 'voice', origin: v.origin, base: gem.material.color.clone(), glow: shine, spin: true };
      gv.add(gem, shine);
      pickables.push(gem);
      const l = label(v.source, 'lbl-thread voice', '#d6c8ff');
      l.position.set(p.x, p.y + 2.4, p.z);
      gv.add(l);
      nodes.push({ kind: 'voice', origin: v.origin, themes: Object.keys(v.themes), obj: gem, label: l, pos: p });
      for (const [theme, n] of Object.entries(v.themes)) {
        const tp = themePos[theme];
        if (!tp) continue;
        const mid = p.clone().add(tp).multiplyScalar(0.5);
        mid.y += 8;
        const edge = tube(new THREE.QuadraticBezierCurve3(p, mid, tp), 0.03 + 0.02 * Math.sqrt(n), new THREE.Color(0xb9a6ff), 0.35, gv);
        nodes.push({ kind: 'voiceEdge', origin: v.origin, theme, obj: edge });
      }
    });

    // items no theme could hold drift around the outside, in grey, so nothing is hidden
    if (data.unplaced.length) {
      const pos = [], rad = outer + 10;
      data.unplaced.forEach((id, i) => {
        const a = (i / data.unplaced.length) * Math.PI * 2;
        pos.push(Math.cos(a) * rad, LAYER_Y[3] - 2 + hash01(id) * 3, Math.sin(a) * rad);
      });
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
      const drift = new THREE.Points(g, new THREE.PointsMaterial(additive({ size: 1.2, map: DOT, color: 0x6b7a96 })));
      drift.userData = { type: 'unplaced', ids: data.unplaced, drift: true };
      g3.add(drift);
      pickables.push(drift);
      const l = label(`NOT YET PLACED · ${data.unplaced.length}`, 'lbl-layer');
      l.position.set(-rad, LAYER_Y[3] + 3, 0);
      g3.add(l);
    }

    halo = new THREE.Sprite(new THREE.SpriteMaterial(additive({ map: GLOW, color: 0xffffff, opacity: 0 })));
    world.add(halo);

    // a low, side-on view so the layers read as stacked planes rather than one disc
    const dist = outer * 2.6;
    overview = { pos: new THREE.Vector3(dist * 0.6, LAYER_Y[1] + dist * 0.22, dist * 0.78), target: new THREE.Vector3(0, LAYER_Y[1] + 4, 0) };
    camera.position.copy(overview.pos);
    controls.target.copy(overview.target);
    applyFocus();
  }

  // ---------------------------------------------------------------- focus

  function isLit(theme, thread) {
    const f = focusState;
    if (!f) return true;
    if (f.voice) return theme in (grove.voices.find((v) => v.origin === f.voice)?.themes || {});
    if (f.bridge) return f.bridge.includes(theme);
    if (f.item) {
      const it = grove.items[f.item];
      return it && (it.theme === theme || it.also === theme) && (!thread || it.theme !== theme || it.thread === thread);
    }
    if (f.theme && f.theme !== theme) return false;
    return !f.thread || !thread || f.thread === thread;
  }

  function applyFocus() {
    for (const n of nodes) {
      const f = focusState;
      let lit;
      if (n.kind === 'bridge') lit = !f || (f.bridge && f.bridge.includes(n.a) && f.bridge.includes(n.b)) || [n.a, n.b].includes(f.theme);
      else if (n.kind === 'voice') lit = !f || f.voice === n.origin || n.themes.includes(f.theme);
      else if (n.kind === 'voiceEdge') lit = !f || f.voice === n.origin || f.theme === n.theme;
      else lit = isLit(n.theme, n.thread);
      const k = lit ? 1 : 0.12;
      const ud = n.obj.userData;
      if (ud.base) n.obj.material.color.copy(ud.base).multiplyScalar(k);
      if (ud.baseOpacity !== undefined) n.obj.material.opacity = ud.baseOpacity * (lit ? 1 : 0.15);
      if (ud.glow) ud.glow.material.opacity = (ud.glowBase ??= ud.glow.material.opacity) * k;
      n.label?.element.classList.toggle('dim', !lit);
      // thread labels crowd the plate, so they appear only for the theme in focus
      if (n.kind === 'thread') n.label.element.classList.toggle('shown', Boolean(f && lit));
    }
    if (notePoints) {
      const col = notePoints.geometry.attributes.color;
      notePoints.userData.meta.forEach((m, i) => {
        const lit = focusState?.item ? m.id === focusState.item || isLit(m.theme, m.thread) : isLit(m.theme, m.thread) || isLit(m.also);
        const c = m.base.clone().multiplyScalar(lit ? 1 : 0.1);
        col.setXYZ(i, c.r, c.g, c.b);
      });
      col.needsUpdate = true;
    }
    for (const mesh of bookMeshes) {
      mesh.userData.list.forEach((b, i) => mesh.setColorAt(i, b.base.clone().multiplyScalar(isLit(b.theme, b.thread) ? 1 : 0.1)));
      mesh.instanceColor.needsUpdate = true;
    }
  }

  function positionOf(sel) {
    if (!sel) return null;
    if (sel.item) {
      if (notePoints) {
        const i = notePoints.userData.meta.findIndex((m) => m.id === sel.item);
        if (i >= 0) return new THREE.Vector3().fromBufferAttribute(notePoints.geometry.attributes.position, i);
      }
      for (const mesh of bookMeshes) {
        const b = mesh.userData.list.find((x) => x.id === sel.item);
        if (b) return b.p.clone();
      }
      return null;
    }
    if (sel.voice) return nodes.find((n) => n.kind === 'voice' && n.origin === sel.voice)?.pos.clone();
    if (sel.bridge) return nodes.find((n) => n.kind === 'bridge' && sel.bridge.includes(n.a) && sel.bridge.includes(n.b))?.pos.clone();
    if (sel.thread) return nodes.find((n) => n.kind === 'thread' && n.theme === sel.theme && n.thread === sel.thread)?.pos.clone();
    return nodes.find((n) => n.kind === 'theme' && n.theme === sel.theme)?.pos.clone();
  }

  function flyTo(target, distance) {
    const dir = camera.position.clone().sub(controls.target).normalize();
    tweens = { t: 0, fromPos: camera.position.clone(), fromTarget: controls.target.clone(),
               toTarget: target.clone(), toPos: target.clone().add(dir.multiplyScalar(distance)) };
  }

  function focus(sel) {
    focusState = sel && Object.keys(sel).length ? sel : null;
    applyFocus();
    const p = positionOf(focusState);
    halo.material.opacity = p ? 0.5 : 0;
    if (p) {
      halo.position.copy(p);
      halo.scale.setScalar(focusState.item ? 4 : focusState.thread ? 6 : focusState.voice ? 5 : 9);
      const themeOnly = focusState.theme && !focusState.thread && !focusState.item;
      // a theme is framed together with its threads one plate up
      const aim = themeOnly ? p.clone().setY((LAYER_Y[1] + LAYER_Y[2]) / 2) : p;
      flyTo(aim, focusState.item ? 18 : focusState.thread ? 30 : focusState.bridge ? 70 : focusState.voice ? 55 : 64);
    } else if (overview) {
      tweens = { t: 0, fromPos: camera.position.clone(), fromTarget: controls.target.clone(), toPos: overview.pos.clone(), toTarget: overview.target.clone() };
    }
  }

  // ---------------------------------------------------------------- picking

  const pointer = new THREE.Vector2();
  let downAt = null, hoverCb = () => {};

  function pick(ev) {
    const rect = renderer.domElement.getBoundingClientRect();
    pointer.set(((ev.clientX - rect.left) / rect.width) * 2 - 1, -((ev.clientY - rect.top) / rect.height) * 2 + 1);
    raycaster.setFromCamera(pointer, camera);
    const visible = pickables.filter((o) => o.parent?.visible);
    for (const hit of raycaster.intersectObjects(visible, false)) {
      const ud = hit.object.userData;
      if (ud.type === 'notes') {
        const m = ud.meta[hit.index];
        return { type: 'item', item: m.id };
      }
      if (ud.type === 'books') return { type: 'item', item: ud.list[hit.instanceId].id };
      if (ud.type === 'unplaced') return { type: 'item', item: ud.ids[hit.index] };
      if (ud.type === 'theme') return { type: 'theme', theme: ud.theme };
      if (ud.type === 'thread') return { type: 'thread', theme: ud.theme, thread: ud.thread };
      if (ud.type === 'bridge') return { type: 'bridge', bridge: [ud.a, ud.b] };
      if (ud.type === 'voice') return { type: 'voice', voice: ud.origin };
    }
    return null;
  }

  function describe(hit) {
    if (!hit) return null;
    if (hit.type === 'item') {
      const it = grove.items[hit.item];
      const where = it.theme ? `${it.theme} · ${it.thread}` : 'not yet placed';
      return { title: it.title, sub: it.kind === 'book' ? `${it.author} · ${it.shelf} · ${where}` : `${it.date || 'undated'} · ${where}` };
    }
    if (hit.type === 'theme') {
      const t = grove.themes.find((x) => x.name === hit.theme);
      return { title: t.name, sub: `${t.notes} notes · ${t.books_read} books read · ${t.momentum}` };
    }
    if (hit.type === 'thread') return { title: hit.thread, sub: hit.theme };
    if (hit.type === 'voice') {
      const v = grove.voices.find((x) => x.origin === hit.voice);
      return { title: v.source, sub: `another blyg · quoted ${v.count}× · in ${Object.keys(v.themes).join(', ') || 'no theme'}` };
    }
    const b = grove.bridges.find((x) => hit.bridge.includes(x.a) && hit.bridge.includes(x.b));
    return { title: `${b.a} ↔ ${b.b}`, sub: `${b.count} notes link these themes` };
  }

  renderer.domElement.addEventListener('pointerdown', (ev) => {
    downAt = [ev.clientX, ev.clientY];
    controls.autoRotate = false;
    clearTimeout(idleTimer);
  });
  renderer.domElement.addEventListener('pointerup', (ev) => {
    if (downAt && Math.hypot(ev.clientX - downAt[0], ev.clientY - downAt[1]) < 5) {
      const hit = pick(ev);
      const { type, ...sel } = hit || {};
      selectCb(hit ? { type, ...sel } : null);
    }
    downAt = null;
    if (!reduceMotion) idleTimer = setTimeout(() => { controls.autoRotate = true; }, 25000);
  });
  let hoverFrame = 0;
  renderer.domElement.addEventListener('pointermove', (ev) => {
    if (hoverFrame || downAt) return;
    hoverFrame = requestAnimationFrame(() => {
      hoverFrame = 0;
      const d = grove ? describe(pick(ev)) : null;
      renderer.domElement.style.cursor = d ? 'pointer' : '';
      hoverCb(d, ev.clientX, ev.clientY);
    });
  });

  // ---------------------------------------------------------------- loop

  function resize() {
    const w = stage.clientWidth || window.innerWidth, h = stage.clientHeight || window.innerHeight;
    renderer.setSize(w, h);
    composer.setSize(w, h);
    bloom.setSize(w, h);
    labels.setSize(w, h);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  }
  new ResizeObserver(resize).observe(stage);
  resize();

  const timer = new THREE.Timer();
  renderer.setAnimationLoop((now) => {
    timer.update(now);
    const t = timer.getElapsed();
    if (tweens) {
      tweens.t = Math.min(1, tweens.t + 0.022);
      const e = 1 - Math.pow(1 - tweens.t, 3);
      camera.position.lerpVectors(tweens.fromPos, tweens.toPos, e);
      controls.target.lerpVectors(tweens.fromTarget, tweens.toTarget, e);
      if (tweens.t >= 1) tweens = null;
    }
    controls.update();
    if (!reduceMotion) {
      world.traverse((o) => {
        if (o.userData.spin) o.rotation.y = t * 0.3;
        if (o.userData.pulse && o.userData.glow) o.userData.glow.scale.setScalar(o.userData.r * 4.5 * (1 + 0.09 * Math.sin(t * 2.2)));
        if (o.userData.drift) o.rotation.y = t * 0.01;
      });
      for (const s of bridgePulses) s.position.copy(s.userData.curve.getPoint((t * 0.12 + s.userData.offset) % 1));
      if (halo && halo.material.opacity) halo.material.opacity = 0.35 + 0.15 * Math.sin(t * 3);
    }
    composer.render();
    labels.render(scene, camera);
  });

  return {
    load: build,
    focus,
    setLayer(key, on) {
      const g = groups[key];
      if (!g) return;
      g.visible = on;
      g.traverse((o) => { if (o.isCSS2DObject) o.visible = on; });
    },
    onSelect(fn) { selectCb = fn; },
    onHover(fn) { hoverCb = fn; },
  };
}
