// Заставка в 3D (Three.js): спуск сквозь воду -> камера плывёт вдоль подводной улицы ->
// в конце закусочная «ЕДА» и лаборатория Карен -> камера влетает в окно лаборатории.
// Вся графика — своя и строится кодом: дом-медуза, витая ракушка, подлодка, дом-ёж, коралловая башня, дом из капсул.
// Подключается из site.html (import('/intro3d.js')); если WebGL нет — там остаётся плоская версия.
import * as THREE from 'three';

export function createScene(canvas, { T, W, H, mobile }) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: !mobile, powerPreference: 'high-performance' });
  renderer.setPixelRatio(Math.min(mobile ? 1.5 : 2, devicePixelRatio || 1));
  renderer.setSize(W, H, false);
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.15;
  renderer.shadowMap.enabled = !mobile;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;

  const scene = new THREE.Scene();
  const SURF = new THREE.Color('#62d4f7'), DEEP = new THREE.Color('#1979b3');
  scene.background = SURF.clone();
  scene.fog = new THREE.FogExp2(SURF.clone(), 0.004);
  const camera = new THREE.PerspectiveCamera(50, W / H, 0.1, 600);

  const U = { uTime: { value: 0 }, uCaus: { value: 0.6 } };
  const rnd = (a, b) => a + Math.random() * (b - a);
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const ease = x => 1 - Math.pow(1 - clamp(x, 0, 1), 3);
  const inout = x => { x = clamp(x, 0, 1); return x < .5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2; };
  const V = (x, y, z) => new THREE.Vector3(x, y, z);

  // ---------- материалы ----------
  const INK = new THREE.Color('#071522');
  const inkCache = {};
  function inkMat(th) {   // контур: та же форма, вывернутая наружу по нормалям, — мультяшная обводка
    if (inkCache[th]) return inkCache[th];
    const m = new THREE.MeshBasicMaterial({ color: INK, side: THREE.BackSide });
    m.onBeforeCompile = s => { s.vertexShader = s.vertexShader.replace('#include <begin_vertex>', `#include <begin_vertex>\ntransformed += normal * ${th.toFixed(3)};`); };
    m.customProgramCacheKey = () => 'ink' + th;
    return inkCache[th] = m;
  }
  const ink = (mesh, th = 0.06) => { const o = new THREE.Mesh(mesh.geometry, inkMat(th)); mesh.add(o); return mesh; };
  const M = (color, o = {}) => new THREE.MeshStandardMaterial({ color, roughness: .55, metalness: 0, ...o });
  function caustics(mat) {   // блики солнца на песке и камнях
    mat.onBeforeCompile = s => {
      s.uniforms.uTime = U.uTime; s.uniforms.uCaus = U.uCaus;
      s.vertexShader = s.vertexShader.replace('#include <common>', '#include <common>\nvarying vec3 vWP;')
        .replace('#include <begin_vertex>', '#include <begin_vertex>\nvWP = (modelMatrix * vec4(transformed, 1.0)).xyz;');
      s.fragmentShader = s.fragmentShader.replace('#include <common>', `#include <common>
varying vec3 vWP; uniform float uTime; uniform float uCaus;
float cz(vec2 p){ float c = 0.; vec2 q = p;
  for (int i = 0; i < 3; i++) { float fi = float(i);
    q += vec2(sin(q.y * 1.3 + uTime * .7 + fi), cos(q.x * 1.1 - uTime * .6 + fi * 1.7));
    c += 1. / (1. + abs(sin(q.x) * sin(q.y)) * 7.); }
  return pow(c / 3., 3.); }`)
        .replace('#include <emissivemap_fragment>', '#include <emissivemap_fragment>\ntotalEmissiveRadiance += vec3(.6, .95, 1.) * cz(vWP.xz * .32) * uCaus;');
    };
    return mat;
  }
  const MAT = {
    metal: M('#d6e6ee', { metalness: .7, roughness: .25 }),
    dark: M('#14202b', { roughness: .8 }),
    door: M('#3a2414', { roughness: .9 }),
  };
  const windows = [];   // окна мигают
  function porthole(r, col = '#ffd66e', on = 1.6) {
    const g = new THREE.Group();
    g.add(ink(new THREE.Mesh(new THREE.TorusGeometry(r, r * .22, 10, 28), MAT.metal), .03));
    const gm = new THREE.MeshStandardMaterial({ color: '#0d2236', emissive: col, emissiveIntensity: on, roughness: .15 });
    const gl = new THREE.Mesh(new THREE.CircleGeometry(r, 24), gm); gl.position.z = -r * .05; g.add(gl);
    windows.push({ m: gm, ph: rnd(0, 6.3), base: on, sp: rnd(.6, 1.4) });
    return g;
  }
  function stick(group, obj, pos, nrm) { obj.position.copy(pos); obj.lookAt(pos.clone().add(nrm)); group.add(obj); return obj; }
  function onSphere(group, obj, c, r, dir) { const n = dir.clone().normalize(); return stick(group, obj, c.clone().add(n.clone().multiplyScalar(r)), n); }
  const shadowAll = o => o.traverse(m => { if (m.isMesh && m.material.side !== THREE.BackSide) { m.castShadow = true; m.receiveShadow = true; } });
  const at = (m, v) => { m.position.copy(v); return m; };

  // ---------- дома (свои формы) ----------
  const anim = [];   // что шевелится
  function jellyHouse() {   // дом-медуза на ножках-щупальцах
    const g = new THREE.Group(), c = V(0, 3.4, 0), R = 2.2;
    const bellM = M('#ff6fb5', { emissive: '#ff2d95', emissiveIntensity: .15, roughness: .35 });
    const bell = ink(new THREE.Mesh(new THREE.SphereGeometry(R, 40, 24, 0, Math.PI * 2, 0, Math.PI * .56), bellM));
    bell.position.copy(c); bell.scale.y = .85; g.add(bell);
    const under = new THREE.Mesh(new THREE.CircleGeometry(R * 1.0, 32), M('#c2387f')); under.rotation.x = Math.PI / 2; under.position.y = c.y - .31; g.add(under);
    const rim = ink(new THREE.Mesh(new THREE.TorusGeometry(R * .99, .24, 12, 48), M('#ff9fd0'))); rim.rotation.x = Math.PI / 2; rim.position.y = c.y - .3; g.add(rim);
    const legs = new THREE.Group(); g.add(legs);
    for (let i = 0; i < 6; i++) {
      const a = i / 6 * Math.PI * 2 + .3, r0 = 1.3, r1 = 1.9;
      const curve = new THREE.CatmullRomCurve3([V(Math.cos(a) * r0, c.y - .3, Math.sin(a) * r0), V(Math.cos(a) * 1.7 + .3, 2, Math.sin(a) * 1.7), V(Math.cos(a) * 1.5 - .2, 1, Math.sin(a) * 1.6), V(Math.cos(a) * r1, 0, Math.sin(a) * r1)]);
      legs.add(ink(new THREE.Mesh(new THREE.TubeGeometry(curve, 24, .2, 8), M('#ff8cc6')), .05));
    }
    anim.push(t => { legs.rotation.y = Math.sin(t * .6) * .06; bell.scale.x = bell.scale.z = 1 + Math.sin(t * 1.4) * .025; });
    for (const s of [-1, 1]) onSphere(g, porthole(.42), c, R * .98, V(s * .38, .32, .87).multiply(V(1, 1 / .85, 1)));
    for (let i = 0; i < 7; i++) { const sp = new THREE.Mesh(new THREE.SphereGeometry(.14, 10, 8), M('#ffe1f1', { emissive: '#ffb3dc', emissiveIntensity: .5 }));
      const d = V(rnd(-1, 1), rnd(.55, 1), rnd(-.4, 1)).normalize(); sp.position.copy(c.clone().add(d.multiplyScalar(R * .96))).setY(c.y + (sp.position.y - c.y) * .85); g.add(sp); }
    return g;
  }
  function shellHouse() {   // витая ракушка
    const g = new THREE.Group(), pts = [];
    for (let i = 0; i <= 40; i++) { const y = i / 40 * 6.4, k = 1 - y / 6.4; pts.push(new THREE.Vector2(Math.max(.02, 2.5 * Math.pow(k, .85) + .2 * Math.sin(i * 1.15) * k), y)); }
    const geo = new THREE.LatheGeometry(pts, 56), pos = geo.attributes.position, col = [], A = new THREE.Color('#ff8a3d'), B = new THREE.Color('#ffe2b8'), tmp = new THREE.Color();
    for (let i = 0; i < pos.count; i++) { const x = pos.getX(i), y = pos.getY(i), z = pos.getZ(i), a = Math.atan2(z, x) / (Math.PI * 2);
      const s = (a + y * .28) % 1; tmp.copy(A).lerp(B, (s < 0 ? s + 1 : s) < .32 ? 1 : 0); col.push(tmp.r, tmp.g, tmp.b); }
    geo.setAttribute('color', new THREE.Float32BufferAttribute(col, 3)); geo.computeVertexNormals();
    g.add(ink(new THREE.Mesh(geo, M('#ffffff', { vertexColors: true, roughness: .45 }))));
    const door = new THREE.Mesh(new THREE.CircleGeometry(.7, 24, 0, Math.PI), MAT.door); door.position.set(0, 0, 2.62); door.rotation.x = -.18; g.add(door);
    stick(g, porthole(.38), V(.25, 2.9, 1.62), V(.1, .25, 1));
    return g;
  }
  function subHouse() {     // старая подлодка, лежит на песке
    const g = new THREE.Group(), body = new THREE.Group(); g.add(body);
    const hullM = M('#2bb3a3', { roughness: .45, metalness: .2 });
    const hull = ink(new THREE.Mesh(new THREE.CapsuleGeometry(1.55, 4.4, 10, 28), hullM)); hull.rotation.z = Math.PI / 2; hull.position.y = 1.35; body.add(hull);
    const tower = ink(new THREE.Mesh(new THREE.CapsuleGeometry(.7, .9, 8, 20), hullM)); tower.scale.set(1.5, 1, .8); tower.position.set(-.4, 3.1, 0); body.add(tower);
    const per = ink(new THREE.Mesh(new THREE.CylinderGeometry(.09, .09, 1.4, 10), MAT.metal), .03); per.position.set(-.1, 4.3, 0); body.add(per);
    const per2 = ink(new THREE.Mesh(new THREE.CylinderGeometry(.09, .09, .6, 10), MAT.metal), .03); per2.rotation.z = Math.PI / 2; per2.position.set(.15, 4.95, 0); body.add(per2);
    const band = ink(new THREE.Mesh(new THREE.TorusGeometry(1.57, .12, 8, 36), M('#ff8a3d'))); band.rotation.y = Math.PI / 2; band.position.set(-1.6, 1.35, 0); body.add(band);
    const fin = ink(new THREE.Mesh(new THREE.ConeGeometry(.9, 1.4, 4), M('#ff8a3d'))); fin.rotation.z = -Math.PI / 2; fin.position.set(4.1, 1.35, 0); body.add(fin);
    const prop = new THREE.Group(); prop.position.set(4.9, 1.35, 0); body.add(prop);
    for (let i = 0; i < 3; i++) { const b = ink(new THREE.Mesh(new THREE.BoxGeometry(.08, 1.1, .3), MAT.metal), .03); b.rotation.x = i / 3 * Math.PI * 2; b.position.y = 0; prop.add(b); }
    anim.push((t, dt) => { prop.rotation.x += dt * 1.4; });
    for (let i = 0; i < 3; i++) stick(body, porthole(.38, '#7ff0ff'), V(-1.6 + i * 1.35, 1.45, 1.56), V(0, 0, 1));
    body.rotation.z = .05; body.rotation.x = -.04; g.scale.setScalar(.95);
    return g;
  }
  function urchinHouse() {  // дом-ёж: шар с иголками
    const g = new THREE.Group(), R = 2.1, c = V(0, 1.9, 0);
    g.add(at(ink(new THREE.Mesh(new THREE.SphereGeometry(R, 40, 28), M('#8b5cf6', { roughness: .5 }))), c));
    const N = 110, sp = new THREE.InstancedMesh(new THREE.ConeGeometry(.11, 1.2, 6).translate(0, .6, 0), M('#5a2fb8'), N), q = new THREE.Quaternion(), up = V(0, 1, 0), mtx = new THREE.Matrix4();
    for (let i = 0; i < N; i++) { const y = 1 - (i + .5) / N * 1.35, r = Math.sqrt(Math.max(0, 1 - y * y)), a = i * 2.39996;
      const d = V(Math.cos(a) * r, y, Math.sin(a) * r).normalize(); if (d.z > .55 && d.y < .45) continue;
      q.setFromUnitVectors(up, d); mtx.compose(c.clone().add(d.clone().multiplyScalar(R * .92)), q, V(1, rnd(.8, 1.2), 1)); sp.setMatrixAt(i, mtx); }
    g.add(sp);
    const door = new THREE.Mesh(new THREE.CircleGeometry(.6, 24, 0, Math.PI), MAT.door); door.position.set(0, .05, 1.9); door.rotation.x = -.2; g.add(door);
    for (const s of [-1, 1]) onSphere(g, porthole(.36), c, R * .99, V(s * .45, .35, .82));
    return g;
  }
  function coralTower() {   // коралловая башня с огоньками
    const g = new THREE.Group(), cm = M('#ff7f6e', { roughness: .6 });
    const br = [[V(0, 0, 0), V(.2, 2.5, 0), V(-.1, 5, 0), V(0, 7, 0)], [V(0, 2.6, 0), V(-1.4, 3.4, .2), V(-1.9, 5, 0)], [V(.05, 3.8, 0), V(1.5, 4.6, -.2), V(1.7, 6.1, 0)], [V(-1.6, 4.4, .1), V(-2.4, 5.2, 0), V(-2.3, 6, 0)]];
    br.forEach((p, i) => { const geo = new THREE.TubeGeometry(new THREE.CatmullRomCurve3(p), 30, i ? .32 : .55, 12);
      g.add(ink(new THREE.Mesh(geo, cm), .06)); const tip = p[p.length - 1];
      const bulb = new THREE.Mesh(new THREE.SphereGeometry(i ? .38 : .6, 16, 12), M(i % 2 ? '#7ff0ff' : '#ffd1f0', { emissive: i % 2 ? '#3fe6ff' : '#ff7fd0', emissiveIntensity: 1.3 }));
      bulb.position.copy(tip); g.add(bulb); windows.push({ m: bulb.material, ph: rnd(0, 6), base: 1.3, sp: .5 }); });
    stick(g, porthole(.36), V(.12, 1.7, .5), V(0, 0, 1));
    return g;
  }
  function podsHouse() {    // дом из капсул
    const g = new THREE.Group(), pm = M('#38c6e8', { roughness: .3, metalness: .1 });
    [[0, 1.4, 0, 1.4], [-2.0, 1.1, -.2, 1.1], [1.9, 1.2, -.1, 1.2], [-.9, 3.4, -.1, 1.0], [1.0, 3.3, -.2, .9]].forEach(([x, y, z, r]) => {
      const c = V(x, y, z); g.add(at(ink(new THREE.Mesh(new THREE.SphereGeometry(r, 32, 20), pm)), c));
      onSphere(g, porthole(r * .4, '#7ff0ff'), c, r * .99, V(0, .15, 1)); });
    const tube = ink(new THREE.Mesh(new THREE.CylinderGeometry(.18, .18, 1.6, 10), MAT.metal), .03); tube.position.set(0, 4.6, -.1); g.add(tube);
    return g;
  }
  const KINDS = [jellyHouse, shellHouse, subHouse, urchinHouse, coralTower, podsHouse];

  // ---------- закусочная «ЕДА» ----------
  function textTex(lines, w, h) {
    const c = document.createElement('canvas'); c.width = w; c.height = h; const x = c.getContext('2d');
    const draw = () => { x.clearRect(0, 0, w, h); for (const L of lines) { x.font = L.font; x.textAlign = 'center'; x.textBaseline = 'middle';
      x.lineJoin = 'round'; x.lineWidth = L.stroke || 0; if (L.stroke) { x.strokeStyle = '#071522'; x.strokeText(L.text, w / 2, L.y); }
      x.shadowColor = L.glow || 'transparent'; x.shadowBlur = L.glow ? 30 : 0; x.fillStyle = L.fill; x.fillText(L.text, w / 2, L.y); x.shadowBlur = 0; } tex.needsUpdate = true; };
    const tex = new THREE.CanvasTexture(c); tex.colorSpace = THREE.SRGBColorSpace; draw();
    if (document.fonts) document.fonts.load('900 100px Unbounded').then(draw).catch(() => {});
    return tex;
  }
  let neon = null;
  function diner() {
    const g = new THREE.Group();
    const body = ink(new THREE.Mesh(new THREE.CylinderGeometry(4.3, 4.5, 4.2, 56), M('#1f97a6', { roughness: .5 }))); body.position.y = 2.1; g.add(body);
    for (const [y, c] of [[.35, '#ffe2b8'], [3.9, '#ffe2b8']]) { const b = ink(new THREE.Mesh(new THREE.TorusGeometry(4.45 - y * .03, .16, 8, 56), M(c))); b.rotation.x = Math.PI / 2; b.position.y = y; g.add(b); }
    const roof = ink(new THREE.Mesh(new THREE.SphereGeometry(4.75, 56, 24, 0, Math.PI * 2, 0, Math.PI / 2), M('#ff8a3d', { roughness: .4 }))); roof.scale.y = .5; roof.position.y = 4.2; g.add(roof);
    const ch = ink(new THREE.Mesh(new THREE.CylinderGeometry(.42, .5, 2.2, 16), M('#7d8c96', { metalness: .5, roughness: .4 }))); ch.position.set(2.4, 5.6, -1); g.add(ch);
    for (let i = 0; i < 5; i++) { const a = (i - 2) * .42, n = V(Math.sin(a), 0, Math.cos(a)); if (i === 2) continue;
      stick(g, porthole(.55), V(n.x * 4.42, 2.3, n.z * 4.42), n); }
    const door = ink(new THREE.Mesh(new THREE.BoxGeometry(1.5, 2.6, .3), MAT.door), .04); door.position.set(0, 1.3, 4.62); g.add(door);   // дверь чуть впереди стены
    const knob = new THREE.Mesh(new THREE.SphereGeometry(.1, 8, 6), MAT.metal); knob.position.set(.5, 1.3, 4.82); g.add(knob);
    // вывеска на столбах
    // табличка целиком над куполом: плотный щит, неоновая рамка, надпись с обеих сторон
    const SY = 8.25, SZ = .6;
    const board = ink(new THREE.Mesh(new THREE.BoxGeometry(6.6, 2.6, .35), M('#3b1660', { emissive: '#2a0b40', emissiveIntensity: .5, roughness: .5 }))); board.position.set(0, SY, SZ); g.add(board);
    const fr = new THREE.Shape(); { const w = 3.15, h = 1.15, r = .35; fr.moveTo(-w + r, -h); fr.lineTo(w - r, -h); fr.quadraticCurveTo(w, -h, w, -h + r); fr.lineTo(w, h - r); fr.quadraticCurveTo(w, h, w - r, h); fr.lineTo(-w + r, h); fr.quadraticCurveTo(-w, h, -w, h - r); fr.lineTo(-w, -h + r); fr.quadraticCurveTo(-w, -h, -w + r, -h); }
    const tubeM = new THREE.MeshBasicMaterial({ color: '#ff5fd0', toneMapped: false });
    const tubeGeo = new THREE.TubeGeometry(new THREE.CatmullRomCurve3(fr.getSpacedPoints(80).map(p => V(p.x, p.y, 0)), true), 120, .07, 8, true);
    for (const z of [.19, -.19]) { const tb = new THREE.Mesh(tubeGeo, tubeM); tb.position.set(0, SY, SZ + z); g.add(tb); }
    for (const s of [-1, 1]) { const p = ink(new THREE.Mesh(new THREE.CylinderGeometry(.13, .13, 1.5, 8), MAT.metal), .03); p.position.set(s * 2.3, SY - 2.0, SZ); g.add(p); }
    const tex = textTex([{ text: 'ЕДА', font: '900 150px Unbounded, system-ui, sans-serif', y: 105, fill: '#ffe4f6', glow: '#ff4fc8', stroke: 14 },
                         { text: 'ОТКРЫТО 24/7', font: '800 40px "JetBrains Mono", monospace', y: 215, fill: '#ffe08a' }], 640, 256);
    const signM = new THREE.MeshBasicMaterial({ map: tex, transparent: true, toneMapped: false, fog: false });
    for (const side of [1, -1]) { const sg = new THREE.Mesh(new THREE.PlaneGeometry(6.1, 2.45), signM); sg.position.set(0, SY, SZ + side * .185); if (side < 0) sg.rotation.y = Math.PI; g.add(sg); }
    const pl = new THREE.PointLight('#ff6fd0', 18, 16, 1.6); pl.position.set(0, 8.2, 2.6); g.add(pl);
    const warm = new THREE.PointLight('#ffc070', 26, 18, 1.6); warm.position.set(0, 2.2, 6.5); g.add(warm);
    neon = { m: signM, l: pl, t: tubeM };
    return g;
  }
  // ---------- лаборатория Карен ----------
  let labWin = null;
  const winCanvas = document.createElement('canvas'); winCanvas.width = winCanvas.height = 256;
  const winTex = new THREE.CanvasTexture(winCanvas); winTex.colorSpace = THREE.SRGBColorSpace;
  function drawWin(t) {
    const x = winCanvas.getContext('2d'); x.fillStyle = '#021018'; x.fillRect(0, 0, 256, 256);
    const gr = x.createRadialGradient(128, 128, 10, 128, 128, 130); gr.addColorStop(0, 'rgba(94,242,255,.28)'); gr.addColorStop(1, 'rgba(94,242,255,0)'); x.fillStyle = gr; x.fillRect(0, 0, 256, 256);
    x.strokeStyle = '#7ff6ff'; x.lineWidth = 9; x.shadowColor = '#5ef2ff'; x.shadowBlur = 24; x.lineCap = 'round'; x.beginPath();
    for (let i = 0; i <= 64; i++) { const u = i / 64, px = 24 + u * 208, py = 128 + Math.sin(u * 9 + t * 4) * 34 * Math.sin(u * Math.PI); i ? x.lineTo(px, py) : x.moveTo(px, py); }
    x.stroke(); x.shadowBlur = 0; winTex.needsUpdate = true;
  }
  let antenna = null;
  function lab() {
    const g = new THREE.Group(), steel = M('#9fb2be', { metalness: .75, roughness: .32 });
    const tower = ink(new THREE.Mesh(new THREE.CylinderGeometry(3, 3.25, 11, 56), steel)); tower.position.y = 5.5; g.add(tower);
    for (const i of [1, 2]) { const b = ink(new THREE.Mesh(new THREE.TorusGeometry(3.25 - i * .045, .14, 8, 56), M('#5d6f7b', { metalness: .7, roughness: .4 })), .04); b.rotation.x = Math.PI / 2; b.position.y = i * 2.2; g.add(b); }
    const rv = new THREE.InstancedMesh(new THREE.SphereGeometry(.08, 6, 4), M('#e6eef2', { metalness: .8, roughness: .3 }), 5 * 28), mtx = new THREE.Matrix4(); let k = 0;
    for (let i = 1; i < 6; i++) for (let j = 0; j < 28; j++) { const a = j / 28 * Math.PI * 2, y = i * 2.2 - .35, r = 3.25 - (y / 11) * .25 + .03; if (Math.abs(y - 7) < 2.4 && Math.cos(a) > .55) mtx.makeScale(0, 0, 0); else mtx.makeTranslation(Math.sin(a) * r, y, Math.cos(a) * r); rv.setMatrixAt(k++, mtx); }
    g.add(rv);
    const cap = ink(new THREE.Mesh(new THREE.SphereGeometry(3.25, 48, 20, 0, Math.PI * 2, 0, Math.PI / 2), M('#5d6f7b', { metalness: .7, roughness: .35 }))); cap.scale.y = .45; cap.position.y = 11; g.add(cap);
    const ant = ink(new THREE.Mesh(new THREE.CylinderGeometry(.08, .12, 3, 8), MAT.metal), .03); ant.position.y = 13.8; g.add(ant);
    const bulbM = M('#ff3b3b', { emissive: '#ff2020', emissiveIntensity: 2 }); const bulb = new THREE.Mesh(new THREE.SphereGeometry(.32, 16, 12), bulbM); bulb.position.y = 15.4; g.add(bulb);
    const red = new THREE.PointLight('#ff3030', 14, 14, 1.6); red.position.y = 15.4; g.add(red);
    antenna = { m: bulbM, l: red };
    // большое окно с волной Карен
    const frame = ink(new THREE.Mesh(new THREE.TorusGeometry(1.75, .34, 14, 48), M('#d6e6ee', { metalness: .7, roughness: .22 })), .05);
    frame.position.set(0, 7, 3.2); g.add(frame);
    const glass = new THREE.Mesh(new THREE.CircleGeometry(1.75, 48), new THREE.MeshBasicMaterial({ map: winTex, toneMapped: false })); glass.position.set(0, 7, 3.16); g.add(glass);
    const cyan = new THREE.PointLight('#5ef2ff', 16, 12, 1.6); cyan.position.set(0, 7, 5); g.add(cyan);
    const door = ink(new THREE.Mesh(new THREE.BoxGeometry(1.8, 2.8, .4), M('#1d2a33', { metalness: .6, roughness: .4 })), .04); door.position.set(0, 1.4, 3.4); g.add(door);   // дверь чуть впереди стены
    const step = ink(new THREE.Mesh(new THREE.BoxGeometry(2.6, .3, 1.2), M('#5d6f7b', { metalness: .5 })), .04); step.position.set(0, .15, 3.85); g.add(step);
    labWin = { local: V(0, 7, 3.16) };
    return g;
  }

  // ---------- мир ----------
  scene.add(new THREE.HemisphereLight('#c9f6ff', '#e2bf86', 1.25));
  const sun = new THREE.DirectionalLight('#ffffff', 2.4); sun.castShadow = !mobile;
  sun.shadow.mapSize.set(2048, 2048); Object.assign(sun.shadow.camera, { left: -45, right: 45, top: 30, bottom: -30, near: 1, far: 140 }); sun.shadow.bias = -.0008;
  scene.add(sun, sun.target);

  // песок с дюнами
  const gGeo = new THREE.PlaneGeometry(420, 240, 210, 120); gGeo.rotateX(-Math.PI / 2);
  { const p = gGeo.attributes.position, col = [], a = new THREE.Color('#f2d49c'), b = new THREE.Color('#e3b877'), c = new THREE.Color();
    for (let i = 0; i < p.count; i++) { const x = p.getX(i) + 20, z = p.getZ(i) - 20, flat = clamp(Math.abs(z - 5) / 14, 0, 1);
      const y = (Math.sin(x * .09) * .8 + Math.sin(z * .13 + x * .05) * .7 + Math.sin(x * .31 + z * .2) * .18) * (.25 + .75 * flat) + Math.max(0, -z - 40) * .06;
      p.setXYZ(i, x, y - .3, z); c.copy(a).lerp(b, clamp(.5 + Math.sin(x * .7 + z * .4) * .25 + Math.random() * .25, 0, 1)); col.push(c.r, c.g, c.b); }
    gGeo.setAttribute('color', new THREE.Float32BufferAttribute(col, 3)); gGeo.computeVertexNormals(); }
  const ground = new THREE.Mesh(gGeo, caustics(M('#ffffff', { vertexColors: true, roughness: .95 }))); ground.receiveShadow = true; scene.add(ground);

  // улица и дальний ряд
  const DINER_X = 57, LAB_X = 74;
  let x = -30, i = 0;
  while (x < 46) { const h = KINDS[i++ % KINDS.length](); h.position.set(x, 0, rnd(-8, -5)); h.rotation.y = rnd(-.35, .35); shadowAll(h); scene.add(h); x += rnd(8.5, 11); }
  x = -60; i = 3;
  while (x < 110) { const h = KINDS[i++ % KINDS.length](); h.position.set(x, 0, rnd(-34, -26)); h.rotation.y = rnd(-.5, .5); h.scale.setScalar(rnd(.8, 1.1)); scene.add(h); x += rnd(9, 13); }
  const dn = diner(); dn.position.set(DINER_X, 0, -5); dn.rotation.y = .42; shadowAll(dn); scene.add(dn);
  const lb = lab(); lb.position.set(LAB_X, 0, -7); lb.rotation.y = -.38; shadowAll(lb); scene.add(lb);
  lb.updateMatrixWorld(true);
  const WIN = lb.localToWorld(labWin.local.clone()), WN = V(0, 0, 1).applyQuaternion(lb.quaternion).normalize();

  // камни
  const rockM = caustics(M('#9aa8b3', { roughness: .9 }));
  for (let k = 0; k < 46; k++) { const geo = new THREE.IcosahedronGeometry(1, 1), p = geo.attributes.position;
    for (let j = 0; j < p.count; j++) p.setXYZ(j, p.getX(j) * rnd(.85, 1.15), p.getY(j) * rnd(.6, .9), p.getZ(j) * rnd(.85, 1.15));
    geo.computeVertexNormals(); const r = new THREE.Mesh(geo, rockM), s = rnd(.4, 1.6);
    r.scale.set(s, s * .7, s); r.position.set(rnd(-60, 95), s * .2, Math.random() < .5 ? rnd(2, 14) : rnd(-20, -10)); r.rotation.y = rnd(0, 6); r.castShadow = r.receiveShadow = true; scene.add(r); }
  // кораллы-кустики и морские звёзды
  const cCols = ['#ff7f6e', '#ffb347', '#ff6fb5', '#b388ff', '#5ef2ff'];
  for (let k = 0; k < 40; k++) { const gg = new THREE.Group(), m = M(cCols[k % 5], { roughness: .6 });
    for (let j = 0; j < 4; j++) { const a = j * 1.6 + rnd(0, .5), h = rnd(.8, 1.8); const cyl = ink(new THREE.Mesh(new THREE.CapsuleGeometry(.12, h, 4, 8), m), .04);
      cyl.position.set(Math.cos(a) * .25, h / 2, Math.sin(a) * .25); cyl.rotation.set(Math.sin(a) * .4, 0, Math.cos(a) * .4); gg.add(cyl); }
    gg.position.set(rnd(-60, 95), 0, Math.random() < .6 ? rnd(3, 13) : rnd(-16, -9)); gg.scale.setScalar(rnd(.7, 1.5)); scene.add(gg); }
  const star = new THREE.Shape(); for (let j = 0; j < 10; j++) { const a = j / 10 * Math.PI * 2, r = j % 2 ? .28 : .7; j ? star.lineTo(Math.sin(a) * r, Math.cos(a) * r) : star.moveTo(Math.sin(a) * r, Math.cos(a) * r); }
  const starGeo = new THREE.ExtrudeGeometry(star, { depth: .12, bevelEnabled: true, bevelSize: .06, bevelThickness: .06, bevelSegments: 2 }); starGeo.rotateX(-Math.PI / 2);
  for (let k = 0; k < 16; k++) { const s = ink(new THREE.Mesh(starGeo, M(k % 2 ? '#ff8a3d' : '#ff6fb5', { roughness: .7 })), .04); s.position.set(rnd(-40, 80), .1, rnd(4, 12)); s.rotation.y = rnd(0, 6); scene.add(s); }

  // водоросли: ленты, качаются в шейдере
  const kGeo = new THREE.PlaneGeometry(.55, 1, 1, 14); kGeo.translate(0, .5, 0);
  { const p = kGeo.attributes.position; for (let j = 0; j < p.count; j++) p.setX(j, p.getX(j) * (1 - p.getY(j) * .55)); }
  const kMat = M('#3fbf6a', { side: THREE.DoubleSide, roughness: .6 });
  kMat.onBeforeCompile = s => { s.uniforms.uTime = U.uTime;
    s.vertexShader = s.vertexShader.replace('#include <common>', '#include <common>\nuniform float uTime;').replace('#include <begin_vertex>', `#include <begin_vertex>
float ph = 0.0;
#ifdef USE_INSTANCING
ph = instanceMatrix[3].x * .7 + instanceMatrix[3].z * 1.3;
#endif
float k = position.y;
transformed.x += sin(uTime * 1.25 + ph + k * 2.6) * k * k * .55;
transformed.z += cos(uTime * .9 + ph) * k * k * .25;`); };
  const KN = 520, kelp = new THREE.InstancedMesh(kGeo, kMat, KN), kc = new THREE.Color(), mtx = new THREE.Matrix4(), q = new THREE.Quaternion();
  for (let k = 0; k < KN; k++) { const front = k < KN * .4, xx = rnd(-70, 100), zz = front ? rnd(3, 11) : rnd(-24, -9), h = front ? rnd(1.8, xx > 45 ? 3 : 5.5) : rnd(2.5, 9);
    q.setFromEuler(new THREE.Euler(0, rnd(0, 6.3), 0)); mtx.compose(V(xx, -.2, zz), q, V(rnd(.8, 1.4), h, 1)); kelp.setMatrixAt(k, mtx);
    kelp.setColorAt(k, kc.set(['#4fd97a', '#33b8a5', '#6fe39b', '#2aa383'][k % 4])); }
  scene.add(kelp);

  // лучи света сверху
  const rayMat = new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide, fog: false,
    uniforms: { uFade: { value: 1 } }, vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
    fragmentShader: 'varying vec2 vUv; uniform float uFade; void main(){ float a = pow(vUv.y, 1.6) * (0.5 + 0.5 * sin(vUv.x * 18.85)) * .13 * uFade; gl_FragColor = vec4(.85, .98, 1., a); }' });
  const rays = new THREE.Group(); scene.add(rays);
  for (let k = 0; k < 9; k++) { const c = new THREE.Mesh(new THREE.CylinderGeometry(.6, rnd(4, 8), 110, 24, 1, true), rayMat); c.position.set(rnd(-40, 40), 50, rnd(-30, 5)); c.rotation.z = rnd(-.22, .05); c.userData.ph = rnd(0, 6); rays.add(c); }

  // медузы (фон) и стайки рыб
  const jellies = [];
  for (let k = 0; k < 14; k++) { const gg = new THREE.Group(), col = ['#ff8fd8', '#9f8bff', '#7ff0ff', '#ffb3e6'][k % 4];
    const bell = new THREE.Mesh(new THREE.SphereGeometry(1, 24, 12, 0, Math.PI * 2, 0, Math.PI / 2), new THREE.MeshStandardMaterial({ color: col, emissive: col, emissiveIntensity: .7, transparent: true, opacity: .6, roughness: .2, depthWrite: false }));
    bell.scale.y = .75; gg.add(bell);
    const lm = new THREE.LineBasicMaterial({ color: col, transparent: true, opacity: .5 });
    for (let j = 0; j < 6; j++) { const a = j / 6 * Math.PI * 2, pts = []; for (let s = 0; s <= 10; s++) pts.push(V(Math.cos(a) * .6 + Math.sin(s * .9 + j) * .12, -s * .32, Math.sin(a) * .6)); gg.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), lm)); }
    const desc = k < 8; gg.position.set(desc ? rnd(-55, -15) : rnd(-40, 100), desc ? rnd(14, 70) : rnd(10, 24), desc ? rnd(-18, 8) : rnd(-45, -30));
    gg.scale.setScalar(rnd(.8, 1.8)); gg.userData = { ph: rnd(0, 6), vy: rnd(.3, .7) }; scene.add(gg); jellies.push(gg); }
  const fishGeo = new THREE.SphereGeometry(.42, 14, 10); fishGeo.scale(1, .55, .38);
  const tailGeo = new THREE.ConeGeometry(.26, .42, 4); tailGeo.rotateZ(Math.PI / 2); tailGeo.translate(-.55, 0, 0);
  const schools = [];
  [['#ffa53a', V(-60, 40, -4), V(1, -.05, .1), 4.2, 14], ['#ffd34d', V(10, 20, 6), V(-1, 0, -.05), 3.4, 12], ['#ff7a5c', V(-10, 7, -14), V(1, .02, 0), 3.0, 16], ['#7ff0ff', V(40, 9, -16), V(1, 0, .05), 3.6, 12]]
    .forEach(([col, start, dir, speed, n]) => { const gg = new THREE.Group(), m = M(col, { roughness: .4 }), off = [];
      for (let k = 0; k < n; k++) { const f = new THREE.Group(); f.add(ink(new THREE.Mesh(fishGeo, m), .03)); f.add(ink(new THREE.Mesh(tailGeo, m), .03));
        const eye = new THREE.Mesh(new THREE.SphereGeometry(.06, 6, 4), MAT.dark); eye.position.set(.25, .06, .15); f.add(eye);
        const o = V(rnd(-2.5, 2.5), rnd(-1.2, 1.2), rnd(-1.5, 1.5)); f.position.copy(o); f.userData.ph = rnd(0, 6); gg.add(f); off.push(o); }
      gg.position.copy(start); gg.lookAt(start.clone().add(dir)); gg.rotateY(-Math.PI / 2); scene.add(gg); schools.push({ gg, start, dir: dir.normalize(), speed, off }); });

  // морской снег и пузыри (частицы)
  function sprite(ring) { const c = document.createElement('canvas'); c.width = c.height = 64; const x = c.getContext('2d');
    if (ring) { x.strokeStyle = 'rgba(235,252,255,.95)'; x.lineWidth = 4; x.beginPath(); x.arc(32, 32, 26, 0, 6.3); x.stroke(); x.fillStyle = 'rgba(255,255,255,.9)'; x.beginPath(); x.arc(22, 22, 6, 0, 6.3); x.fill(); x.fillStyle = 'rgba(200,245,255,.15)'; x.beginPath(); x.arc(32, 32, 26, 0, 6.3); x.fill(); }
    else { const gr = x.createRadialGradient(32, 32, 0, 32, 32, 32); gr.addColorStop(0, 'rgba(255,255,255,1)'); gr.addColorStop(1, 'rgba(255,255,255,0)'); x.fillStyle = gr; x.fillRect(0, 0, 64, 64); }
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t; }
  const SN = mobile ? 1200 : 2400, snowP = new Float32Array(SN * 3);
  for (let k = 0; k < SN; k++) { snowP[k * 3] = rnd(-70, 110); snowP[k * 3 + 1] = rnd(0, 80); snowP[k * 3 + 2] = rnd(-40, 30); }
  const snowG = new THREE.BufferGeometry(); snowG.setAttribute('position', new THREE.BufferAttribute(snowP, 3));
  scene.add(new THREE.Points(snowG, new THREE.PointsMaterial({ size: .16, map: sprite(false), transparent: true, opacity: .7, depthWrite: false, color: '#eafcff' })));
  const BN = 500, bubP = new Float32Array(BN * 3), bubV = new Float32Array(BN); let bubI = 0;
  for (let k = 0; k < BN; k++) bubP[k * 3 + 1] = -100;
  const bubG = new THREE.BufferGeometry(); bubG.setAttribute('position', new THREE.BufferAttribute(bubP, 3));
  scene.add(new THREE.Points(bubG, new THREE.PointsMaterial({ size: .55, map: sprite(true), transparent: true, depthWrite: false })));
  const emit = (p, v = rnd(1.5, 3)) => { const k = bubI++ % BN; bubP[k * 3] = p.x + rnd(-.2, .2); bubP[k * 3 + 1] = p.y; bubP[k * 3 + 2] = p.z + rnd(-.2, .2); bubV[k] = v; };
  const chimney = dn.localToWorld(V(2.4, 6.8, -1)), labPipe = lb.localToWorld(V(0, 15.6, 0));

  // ---------- путь камеры ----------
  const P_DESC0 = V(-34, 72, 24), P_DESC1 = V(-34, 7, 22), P_PAN1 = V(60, 5.6, 18), L_PAN1 = V(66, 3.6, -6);
  const P_END = WIN.clone().add(WN.clone().multiplyScalar(.35)), CTRL = WIN.clone().add(WN.clone().multiplyScalar(8)).add(V(0, .5, 0));
  const pos = V(), look = V(), tmp = V(), zFrom = P_PAN1.clone(), lFrom = L_PAN1.clone();
  let lastT = 0;
  const PULL = () => camera.aspect < 1 ? (1 - camera.aspect) * 26 : 0;   // на телефоне камера ещё и чуть дальше
  const FOV = () => camera.aspect < 1 ? 50 + (1 - camera.aspect) * 40 : 50;   // на вертикальном экране телефона камера смотрит шире, чтобы оба здания влезали
  function render(tms) {
    const t = tms / 1000, dt = clamp(t - lastT, 0, .05); lastT = t; U.uTime.value = t;
    const d = ease(tms / T.DESC), pan = inout((tms - T.PAN0) / (T.PAN1 - T.PAN0)), zk = clamp((tms - T.ZOOM0) / (T.ZOOM1 - T.ZOOM0), 0, 1);
    if (zk <= 0) {
      // спуск и проход по улице идут внахлёст: камера опускается и плавно трогается вперёд, без остановки
      // в конце улицы камера плавно останавливается и чуть-чуть дрейфует (стоит перед закусочной и лабораторией)
      const hold = inout((tms - T.PAN1) / (T.ZOOM0 - T.PAN1)), bob = Math.sin(t * .8) * .25 * Math.sin(Math.PI * pan);
      pos.set(-34 + pan * 94 + hold * .8, P_DESC0.y + (P_DESC1.y - P_DESC0.y) * d - pan * 1.4 + bob, P_DESC0.z + (P_DESC1.z - P_DESC0.z) * d - pan * 4 - hold * .6 + PULL() * pan);
      look.set(pos.x + 6 - hold * .5, Math.max(3, pos.y - 12 + d * 4) + pan * .6 + hold * .6, -6);
      camera.fov = FOV(); zFrom.copy(pos); lFrom.copy(look);   // влёт начнётся ровно отсюда, без рывка
    } else {
      const k = inout(zk); tmp.copy(zFrom).multiplyScalar((1 - k) * (1 - k)).addScaledVector(CTRL, 2 * (1 - k) * k).addScaledVector(P_END, k * k);
      pos.copy(tmp); look.copy(lFrom).lerp(WIN, inout(Math.min(1, zk * 1.5))); camera.fov = FOV() * (1 - k * .36);
    }
    camera.position.copy(pos); camera.lookAt(look); camera.updateProjectionMatrix();
    // цвет воды и туман: светлая у поверхности, у дна насыщенная синева
    const depth = clamp((72 - pos.y) / 65, 0, 1);
    scene.background.copy(SURF).lerp(DEEP, depth); scene.fog.color.copy(scene.background); scene.fog.density = .006 + depth * .016;
    rayMat.uniforms.uFade.value = 1.1 - depth * .45; U.uCaus.value = .35 + .4 * (1 - zk);
    rays.position.x = pos.x * .85; rays.children.forEach(r => { r.rotation.z = -.08 + Math.sin(t * .3 + r.userData.ph) * .06; });
    sun.position.set(pos.x + 12, 60, 34); sun.target.position.set(pos.x + 12, 0, -6);
    for (const w of windows) w.m.emissiveIntensity = w.base * (Math.sin(t * w.sp + w.ph) > -.6 ? 1 : .12);
    if (neon) { const on = !(Math.sin(t * 11) < -.9 && Math.sin(t * .8) < -.6); neon.m.color.setScalar(on ? 1.25 : .45); neon.t.color.set(on ? '#ff5fd0' : '#5a2050'); neon.l.intensity = on ? 22 : 4; }
    if (antenna) { const on = Math.sin(t * 3.3) > 0; antenna.m.emissiveIntensity = on ? 2.5 : .2; antenna.l.intensity = on ? 14 : 0; }
    if (pan > .55 || zk > 0) drawWin(t);
    for (const f of anim) f(t, dt);
    jellies.forEach(j => { j.position.y += j.userData.vy * dt; const s = 1 + Math.sin(t * 2 + j.userData.ph) * .07; j.children[0].scale.set(s, .75 / s, s); j.rotation.z = Math.sin(t * .7 + j.userData.ph) * .1; });
    schools.forEach(s => { s.gg.position.copy(s.start).addScaledVector(s.dir, s.speed * t);
      s.gg.children.forEach((f, k) => { const o = s.off[k]; f.position.set(o.x + Math.sin(t * 1.5 + k) * .3, o.y + Math.sin(t * 2 + k * 1.7) * .25, o.z); f.rotation.y = Math.sin(t * 9 + f.userData.ph) * .2; }); });
    for (let k = 0; k < SN; k++) { snowP[k * 3 + 1] -= dt * .25; snowP[k * 3] += Math.sin(t * .5 + k) * dt * .05; if (snowP[k * 3 + 1] < 0) snowP[k * 3 + 1] = 80; }
    snowG.attributes.position.needsUpdate = true;
    if (Math.random() < .5) emit(chimney, rnd(2, 3.5));
    if (Math.random() < .15) emit(labPipe, rnd(1.5, 2.5));
    if (Math.random() < .6) emit(V(pos.x + rnd(-10, 30), 0, rnd(-12, 14)), rnd(1.5, 3.5));
    if (tms < T.DESC) for (let k = 0; k < 4; k++) emit(V(pos.x + rnd(-8, 14), pos.y - rnd(6, 16), rnd(4, 16)), rnd(4, 9));
    for (let k = 0; k < BN; k++) { if (bubP[k * 3 + 1] < -50) continue; bubP[k * 3 + 1] += bubV[k] * dt; bubP[k * 3] += Math.sin(t * 3 + k) * dt * .3; if (bubP[k * 3 + 1] > 90) bubP[k * 3 + 1] = -100; }
    bubG.attributes.position.needsUpdate = true;
    renderer.render(scene, camera);
  }
  function resize(w, h) { renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix(); }
  function dispose() { scene.traverse(o => { if (o.geometry) o.geometry.dispose(); if (o.material) [].concat(o.material).forEach(m => { if (m.map) m.map.dispose(); m.dispose(); }); }); renderer.dispose(); renderer.forceContextLoss(); }
  render(0);
  return { render, resize, dispose };
}
