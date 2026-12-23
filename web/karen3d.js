/* Карен в 3D для страницы-презентации (Three.js).
   Корпус — по чертежам «Робот «Карен» КАР-00…КАР-08» (размеры в мм): голова 230,6 × 163,1 × 138 + задняя крышка 76,8,
   стойка Ø40 (с лыской 38) × 270,2, платформа 210 × 240 × 56,8 + крышка 13, кронштейны моторов, общая высота 410,1.
   Электроника и колёса стоят на посадочных местах с чертежа, но сами показаны упрощённо.
   На экране — живое лицо Карен (face.js): по умолчанию волна, клик по экрану — другие лица.
   mountKaren3D(root): root содержит .k3d-stage, .k3d-tip и кнопки [data-k3d]. */
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { CSS2DRenderer, CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';

const S = 0.01;   // 1 единица сцены = 100 мм

export function mountKaren3D(root) {
  const stage = root.querySelector('.k3d-stage'), tip = root.querySelector('.k3d-tip');
  const REDUCED = matchMedia('(prefers-reduced-motion: reduce)').matches;

  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  stage.append(renderer.domElement);
  const labels = new CSS2DRenderer();
  Object.assign(labels.domElement.style, { position: 'absolute', inset: '0', pointerEvents: 'none' });
  stage.append(labels.domElement);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 100);
  const HOME = new THREE.Vector3(7.4, 4.9, 9.6), TARGET = new THREE.Vector3(0, 2.05, 0);
  camera.position.copy(HOME);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.target.copy(TARGET);
  controls.enableDamping = true;
  controls.enablePan = false;
  controls.minDistance = 4;
  controls.maxDistance = 18;
  controls.maxPolarAngle = Math.PI * 0.53;
  controls.autoRotate = !REDUCED;
  controls.autoRotateSpeed = 0.7;

  // свет
  scene.add(new THREE.HemisphereLight(0xe4f2ff, 0x16202c, 1.15));
  const key = new THREE.DirectionalLight(0xffffff, 2.3);
  key.position.set(4, 9, 6);
  key.castShadow = true;
  key.shadow.mapSize.set(1024, 1024);
  Object.assign(key.shadow.camera, { left: -4, right: 4, top: 6, bottom: -3, near: 1, far: 25 });
  key.shadow.radius = 5;
  scene.add(key);
  const rim = new THREE.DirectionalLight(0x5ef2ff, 0.7);
  rim.position.set(-6, 4, -5);
  scene.add(rim);
  const ground = new THREE.Mesh(new THREE.CircleGeometry(7, 64), new THREE.ShadowMaterial({ opacity: 0.38 }));
  ground.rotation.x = -Math.PI / 2;
  ground.receiveShadow = true;
  scene.add(ground);

  // материалы
  const std = (color, o = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.55, metalness: 0.05, ...o });
  const M = {
    blue: std(0x2f6fd6, { roughness: 0.6 }), blueDark: std(0x2a63c4, { roughness: 0.6 }),
    gray: std(0xd2d5d9, { roughness: 0.65 }), grayLid: std(0xdfe2e5, { roughness: 0.6 }),
    pole: std(0xc6cbd1, { roughness: 0.4, metalness: 0.2 }), cap: std(0xb9bec4, { roughness: 0.5 }),
    dark: std(0x0b0f14, { roughness: 0.8 }), glass: std(0x05070a, { roughness: 0.15, metalness: 0.3 }),
    tire: std(0x151515, { roughness: 0.92 }), rimY: std(0xf2c400, { roughness: 0.45 }),
    motor: std(0xf5c518, { roughness: 0.5 }), pcb: std(0x1f7a3a, { roughness: 0.6 }),
    red: std(0xc0262d, { roughness: 0.55 }), metal: std(0xc9ced4, { roughness: 0.3, metalness: 0.8 }),
    purple: std(0x5b2a86, { roughness: 0.6 }), panel: std(0x10161d, { roughness: 0.4, metalness: 0.2 }),
    bracket: std(0x8f969e, { roughness: 0.6 }),
  };
  const SHELL = [M.blue, M.blueDark, M.gray, M.grayLid, M.cap];   // эти становятся прозрачными

  // живое лицо Карен на экране
  const faceCanvas = document.createElement('canvas');
  faceCanvas.width = 800; faceCanvas.height = 480;
  const face = window.KarenFace ? window.KarenFace(faceCanvas, { face: 'говорит' }) : null;
  const screenTex = new THREE.CanvasTexture(faceCanvas);
  screenTex.colorSpace = THREE.SRGBColorSpace;
  const screenMat = new THREE.MeshBasicMaterial({ map: screenTex, toneMapped: false });

  // ---------- помощники (всё в мм) ----------
  const parts = [], pickable = [];
  function part(label, offsetMM, ...objs) {
    const g = new THREE.Group();
    objs.forEach(o => g.add(o));
    g.userData = { label, off: new THREE.Vector3(...offsetMM).multiplyScalar(S) };
    g.traverse(o => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; o.userData.label = label; pickable.push(o); } });
    scene.add(g);
    parts.push(g);
    return g;
  }
  const at = (m, x = 0, y = 0, z = 0) => { m.position.set(x * S, y * S, z * S); return m; };
  const mesh = (geo, mat, x, y, z) => at(new THREE.Mesh(geo, mat), x, y, z);
  const box = (w, h, d, mat, x, y, z) => mesh(new THREE.BoxGeometry(w * S, h * S, d * S), mat, x, y, z);
  const rbox = (w, h, d, r, mat, x, y, z) => mesh(new RoundedBoxGeometry(w * S, h * S, d * S, 3, r * S), mat, x, y, z);
  const cyl = (r, h, mat, x, y, z, seg = 32) => mesh(new THREE.CylinderGeometry(r * S, r * S, h * S, seg), mat, x, y, z);
  const faceZ = m => { m.rotation.x = Math.PI / 2; return m; };   // ось цилиндра — вперёд (z)
  const faceX = m => { m.rotation.z = Math.PI / 2; return m; };   // ось цилиндра — вбок (x)
  function rrect(w, h, r, cx = 0, cy = 0, path = new THREE.Shape()) {
    const x = cx - w / 2, y = cy - h / 2;
    path.moveTo(x + r, y); path.lineTo(x + w - r, y); path.quadraticCurveTo(x + w, y, x + w, y + r);
    path.lineTo(x + w, y + h - r); path.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    path.lineTo(x + r, y + h); path.quadraticCurveTo(x, y + h, x, y + h - r);
    path.lineTo(x, y + r); path.quadraticCurveTo(x, y, x + r, y);
    return path;
  }
  const circle = (r, path = new THREE.Path()) => { path.absarc(0, 0, r, 0, Math.PI * 2, false); return path; };
  // экструзия формы (в мм): по оси z (вперёд) или вертикально (вверх по y)
  function extrude(shape, depth, mat, { up = false, bevel = 0 } = {}) {
    const g = new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: bevel > 0, bevelThickness: bevel, bevelSize: bevel, bevelSegments: 2, curveSegments: 24 });
    g.scale(S, S, S);
    if (up) g.rotateX(-Math.PI / 2);   // ось выдавливания -> вверх, ось y формы -> -z
    return new THREE.Mesh(g, mat);
  }
  function ringUp(rOut, inner, h, mat, x, y, z) {   // кольцо/труба вертикально; inner — радиус или готовый Path
    const s = new THREE.Shape(); s.absarc(0, 0, rOut, 0, Math.PI * 2, false);
    s.holes.push(typeof inner === 'number' ? circle(inner) : inner);
    return at(extrude(s, h, mat, { up: true }), x, y, z);
  }
  function dPath(r, flat) {   // лыска снизу (по -y формы), как у стойки КАР-05
    const p = new THREE.Path(), half = Math.sqrt(r * r - flat * flat), a0 = Math.atan2(-flat, half), a1 = Math.atan2(-flat, -half) + Math.PI * 2;
    p.absarc(0, 0, r, a0, a1, false); p.lineTo(half, -flat);
    return p;
  }

  // ---------- высоты по чертежу (мм) ----------
  const FLOOR = 15;                       // дно платформы над полом (колёса Ø65)
  const BASE_H = 56.8, LID_T = 3, COLLAR_H = 13;
  const BASE_TOP = FLOOR + BASE_H;        // 71,8
  const TOTAL = 410.1, HEAD_H = 163.1, HEAD_W = 230.6, HEAD_D = 138, BACK_D = 76.8;
  const HEAD_BOTTOM = FLOOR + TOTAL - HEAD_H, HY = HEAD_BOTTOM + HEAD_H / 2;
  const FZ = 80;                          // передняя плоскость головы
  const WALL = 2.5, UP = 90;              // стенка; на сколько голова поднимается при «разнести»

  // ---------- КАР-01 Голова — корпус ----------
  const SCR_W = 189.5, SCR_H = 109, SCR_Y = 2.6;
  const front = rrect(HEAD_W, HEAD_H, 6);
  front.holes.push(rrect(SCR_W, SCR_H, 5, 0, SCR_Y, new THREE.Path()));
  const frontPlate = at(extrude(front, 3, M.blue, { bevel: 1 }), 0, HY, FZ - 3);
  const walls = rrect(HEAD_W, HEAD_H, 6);
  walls.holes.push(rrect(HEAD_W - 2 * WALL, HEAD_H - 2 * WALL, 4, 0, 0, new THREE.Path()));
  const headWalls = at(extrude(walls, HEAD_D - 3, M.blue), 0, HY, FZ - HEAD_D);
  const corner = [[-1, -1], [1, -1], [-1, 1], [1, 1]].map(([sx, sy]) => faceZ(cyl(4.5, 2, M.blueDark, sx * 106, HY + sy * 72, FZ + 0.6, 20)));
  const camRing = faceZ(cyl(7, 2, M.blueDark, 0, HY + HEAD_H / 2 - 13.5, FZ + 0.6, 24));
  const camHole = faceZ(cyl(4.5, 2.4, M.dark, 0, HY + HEAD_H / 2 - 13.5, FZ + 0.8, 20));
  const micHole = faceZ(cyl(1.4, 2.4, M.dark, 40, HY + HEAD_H / 2 - 12, FZ + 0.8, 12));
  const GZ = FZ - 52.6;                   // решётка динамика на боку — 52,6 мм от передней плоскости
  const SIDE = -1;                        // динамик и решётка — на левой стенке (-x)
  const grille = [];
  for (let row = -4; row <= 4; row++) {
    const n = 9 - Math.abs(row);
    for (let i = 0; i < n; i++) grille.push(faceX(cyl(1.6, 1.2, M.dark, SIDE * (HEAD_W / 2 + 0.2), HY + row * 4.6, GZ + (i - (n - 1) / 2) * 5.2, 10)));
  }
  const grilleScrews = [-30, 30].map(dy => faceX(cyl(3.2, 1.2, M.blueDark, SIDE * (HEAD_W / 2 + 0.2), HY + dy, GZ, 16)));
  part('Голова — корпус (КАР-01)', [0, UP, 0], frontPlate, headWalls, ...corner, camRing, camHole, micHole, ...grille, ...grilleScrews);

  // ---------- КАР-02 Голова — задняя крышка (сужается назад) ----------
  const BZ0 = FZ - HEAD_D;                // стык с корпусом
  const flangeSh = rrect(HEAD_W, HEAD_H, 6);   // рамка: внутри крышка полая
  flangeSh.holes.push(rrect(184 - 2 * WALL, 126 - 2 * WALL, 4, 0, 0, new THREE.Path()));
  const flange = at(extrude(flangeSh, 8, M.blueDark), 0, HY, BZ0 - 8);
  const tray = new THREE.BoxGeometry(184 * S, 126 * S, (BACK_D - 8) * S, 1, 1, 1);
  const pos = tray.attributes.position;
  for (let i = 0; i < pos.count; i++) if (pos.getZ(i) < 0) { pos.setX(i, pos.getX(i) * 180 / 184); pos.setY(i, pos.getY(i) * 111 / 126); }
  tray.computeVertexNormals();
  // без передней грани (+z): крышка открыта к голове и внутри пустая; стенки видны с обеих сторон
  const idx = tray.index.array, pz = tray.groups[4];
  tray.setIndex([...idx.slice(0, pz.start), ...idx.slice(pz.start + pz.count)]);
  tray.clearGroups();
  const trayMat = M.blueDark.clone(); trayMat.side = THREE.DoubleSide;
  const backBox = mesh(tray, trayMat, 0, HY, BZ0 - 8 - (BACK_D - 8) / 2);
  const BACK_Z = BZ0 - BACK_D;
  const backSlots = [];
  for (let i = 0; i < 9; i++) backSlots.push(rbox(5.6, 70, 1.2, 2.5, M.dark, (i - 4) * 14, HY - 2, BACK_Z - 0.2));
  const backHoles = [-30, 50].map(x => faceZ(cyl(4, 1.4, M.dark, x, HY - 44 + 0, BACK_Z - 0.3, 18)));
  part('Голова — задняя крышка (КАР-02)', [0, UP, -110], flange, backBox, ...backSlots, ...backHoles);

  // ---------- экран и электроника головы ----------
  const glass = box(SCR_W - 1, SCR_H - 1, 2, M.glass, 0, HY + SCR_Y, FZ - 4.2);
  const screen = mesh(new THREE.PlaneGeometry(154.2 * S, 85.9 * S), screenMat, 0, HY + SCR_Y, FZ - 3.1);
  screen.userData.isScreen = true;
  const lcdBody = box(192, 111, 8, M.panel, 0, HY + SCR_Y, FZ - 9.5);
  part('Экран Waveshare 7" (800×480) — лицо Карен', [0, UP, 70], glass, screen, lcdBody);

  const PIZ = FZ - 13.5 - 8;              // Pi прикручен к задней стороне экрана (FZ-13,5) на стойках 8 мм
  const pi = box(85, 56, 1.6, M.pcb, 0, HY, PIZ);
  const soc = box(15, 15, 2, M.metal, -12, HY + 6, PIZ - 1.5);
  const usb = [0, 1].map(i => box(17, 15, 14, M.metal, 34, HY - 12 + i * 18, PIZ - 8));
  const eth = box(16, 14, 16, M.metal, 34, HY + 18, PIZ - 9);
  const cooler = faceZ(cyl(14, 7, M.dark, -12, HY + 6, PIZ - 6));
  const standoffs = [[-29, -24.5], [29, -24.5], [-29, 24.5], [29, 24.5]].map(([dx, dy]) => faceZ(cyl(2.5, 8, M.metal, dx, HY + dy, PIZ + 4.8, 12)));
  part('Raspberry Pi 5 (на экране)', [0, UP, 70], pi, soc, ...usb, eth, cooler, ...standoffs);   // выходит вместе с экраном

  // USB-динамик (двойной, чёрный): 100 × 52, с ушками 107, толщина 32,5 = передняя часть 20 + задняя 12,5 со срезанными углами.
  // Стоит вертикально у левой стенки, диффузоры Ø40,5 смотрят в решётку (верхний — напротив неё).
  const spkBlack = std(0x2a2c30, { roughness: 0.4, metalness: 0.35 }), rubber = std(0x0b0b0c, { roughness: 0.9 }), coneM = std(0x111214, { roughness: 0.25, metalness: 0.2 });
  const SXF = HEAD_W / 2 - WALL, SY = HY - 25;              // передняя плоскость динамика и его центр по высоте
  const toX = m => { m.rotation.y = Math.PI / 2; return m; };   // ось выдавливания формы -> вбок (+x)
  const frontSh = rrect(52, 100, 3);
  [-25, 25].forEach(dy => { const h = new THREE.Path(); h.absarc(0, dy, 20.25, 0, Math.PI * 2, false); frontSh.holes.push(h); });
  const X = v => SIDE * v;                                  // зеркально на левую стенку
  const spkFront = at(toX(extrude(frontSh, 20, spkBlack)), SIDE > 0 ? SXF - 20 : -SXF, SY, GZ);
  const c = 6, rw = 46, rh = 92, rearSh = new THREE.Shape();
  rearSh.moveTo(-rw / 2 + c, -rh / 2); rearSh.lineTo(rw / 2 - c, -rh / 2); rearSh.lineTo(rw / 2, -rh / 2 + c); rearSh.lineTo(rw / 2, rh / 2 - c);
  rearSh.lineTo(rw / 2 - c, rh / 2); rearSh.lineTo(-rw / 2 + c, rh / 2); rearSh.lineTo(-rw / 2, rh / 2 - c); rearSh.lineTo(-rw / 2, -rh / 2 + c); rearSh.closePath();
  const spkRear = at(toX(extrude(rearSh, 12.5, spkBlack)), SIDE > 0 ? SXF - 32.5 : -SXF + 20, SY, GZ);
  const drivers = [];
  [25, -25].forEach((dy, i) => {
    const dish = new THREE.Mesh(new THREE.SphereGeometry(20.2 * S, 32, 12, 0, Math.PI * 2, 0, 1.16), coneM);
    dish.material.side = THREE.DoubleSide;
    dish.rotation.z = SIDE * Math.PI / 2;                   // чаша открыта наружу (к решётке)
    drivers.push(at(dish, X(SXF - 0.5 + 8.1), SY + dy, GZ));
    const sur = at(new THREE.Mesh(new THREE.TorusGeometry(18.6 * S, 2.3 * S, 10, 40), rubber), X(SXF - 1), SY + dy, GZ);
    sur.rotation.y = Math.PI / 2;
    drivers.push(sur);
    if (i === 0) drivers.push(faceX(cyl(12.5, 1, rubber, X(SXF - 9), SY + dy, GZ, 32)));   // верхний — с плоским колпачком
  });
  const spkScrews = [[-21, 3], [21, 3], [-21, -3], [21, -3]].map(([dz, dy]) => faceX(cyl(1.6, 0.8, M.metal, X(SXF - 32.6), SY + dy, GZ + dz, 10)));
  const spkEars = [-1, 1].map(sy => box(3, 7, 14, spkBlack, X(SXF - 21.5), SY + sy * 53.5, GZ));
  const spkEarHoles = [-1, 1].map(sy => faceX(cyl(1.5, 3.4, M.dark, X(SXF - 21.5), SY + sy * 53.5, GZ, 12)));
  part('Динамик USB (100 × 52 × 32,5)', [SIDE * 90, UP, 0], spkFront, spkRear, ...drivers, ...spkScrews, ...spkEars, ...spkEarHoles);

  const mic = box(14, 14, 1.6, M.purple, 40, HY + HEAD_H / 2 - 12, FZ - 6);
  const micChip = box(4, 3, 1, M.metal, 40, HY + HEAD_H / 2 - 12, FZ - 4.8);
  part('Микрофон INMP441', [0, UP + 22, 35], mic, micChip);

  // ---------- верх стойки (колпак КАР-06 на модели не показан) ----------
  const CAP_Y = HEAD_BOTTOM + WALL;

  // ---------- КАР-05 Стойка Ø40 с лыской, 270,2 ----------
  const POLE_TOP = CAP_Y + 32, POLE_LEN = 270.2;
  const poleShape = new THREE.Shape(dPath(20, 18).getPoints(48));
  poleShape.holes.push(circle(17));
  const pole = at(extrude(poleShape, POLE_LEN, M.pole, { up: true }), 0, POLE_TOP - POLE_LEN, 0);
  const poleScrews = [12.8, POLE_LEN - 12.8].map(d => faceX(cyl(2, 40.4, M.dark, 0, POLE_TOP - POLE_LEN + d, 0, 10)));
  part('Стойка Ø40 × 270,2 (КАР-05)', [0, UP * 0.6, 0], pole, ...poleScrews);

  // ---------- КАР-03 Платформа — корпус ----------
  const BW = 210, BD = 240;
  const trayShape = rrect(BW, BD, 6);
  trayShape.holes.push(rrect(BW - 2 * WALL, BD - 2 * WALL, 4, 0, 0, new THREE.Path()));
  const baseWalls = at(extrude(trayShape, BASE_H - 3, M.gray, { up: true }), 0, FLOOR + 3, 0);
  const baseFloor = at(extrude(rrect(BW, BD, 6), 3, M.gray, { up: true }), 0, FLOOR, 0);
  const boss = ringUp(26, dPath(20.05, 18), BASE_H - 3, M.gray, 0, FLOOR + 3, 0);
  const ribs = [45, 135, 225, 315].map(a => {
    const r = box(48, 30, 2.5, M.gray, Math.cos(a * Math.PI / 180) * 50, FLOOR + 18, -Math.sin(a * Math.PI / 180) * 50);
    r.rotation.y = a * Math.PI / 180; return r;
  });
  const bayWalls = [];   // ниши моторов по бокам (z 43…120)
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) bayWalls.push(box(2, 40, 76, M.gray, sx * 82, FLOOR + 23, sz * 81));
  const posts = [[-19.5, -19.5], [19.5, -19.5], [-19.5, 19.5], [19.5, 19.5]].map(([x, z]) => cyl(3, 8, M.gray, x, FLOOR + 7, z - 88, 12));
  part('Платформа — корпус (КАР-03)', [0, 0, 0], baseFloor, baseWalls, boss, ...ribs, ...bayWalls, ...posts);

  // ---------- КАР-04 Платформа — крышка ----------
  const lidShape = rrect(BW, BD, 6);
  lidShape.holes.push(dPath(20.05, 18));
  const lid = at(extrude(lidShape, LID_T, M.grayLid, { up: true }), 0, BASE_TOP, 0);
  const collar = ringUp(26, dPath(20.05, 18), COLLAR_H, M.grayLid, 0, BASE_TOP, 0);
  const lidSlots = [0, 1, 2, 3, 4, 5].map(i => box(37, 0.8, 2.6, M.dark, 0, BASE_TOP + LID_T + 0.1, -105 + i * 6));
  const lidHoles = [[-65, -112], [65, -112], [-97, 0], [97, 0], [-65, 112], [65, 112]].map(([x, z]) => cyl(3.15, 0.8, M.dark, x, BASE_TOP + LID_T + 0.1, z, 16));
  part('Платформа — крышка (КАР-04)', [0, 45, 0], lid, collar, ...lidSlots, ...lidHoles);

  // ---------- электроника базы ----------
  const l298 = box(43, 1.6, 43, M.red, 0, FLOOR + 12, -88);
  const sink = box(23, 16, 25, M.dark, 0, FLOOR + 21, -92);
  const fins = [0, 1, 2, 3].map(i => box(23, 4, 1.4, M.dark, 0, FLOOR + 31, -101 + i * 6));
  part('Драйвер моторов L298N', [0, 35, 0], l298, sink, ...fins);
  const power = box(82, 20, 47, M.panel, 0, FLOOR + 13, 93);
  part('Отсек питания', [0, 25, 0], power);

  // ---------- КАР-08 кронштейны, моторы и колёса ----------
  const wheels = [];
  for (const sx of [-1, 1]) for (const sz of [-1, 1]) {
    part('Кронштейн мотора (КАР-08)', [sx * 22, 0, 0], box(7, 28.5, 74.4, M.bracket, sx * 77.5, FLOOR + 3 + 14.25, sz * 81));
    part('Мотор TT', [sx * 40, 0, 0], box(18.5, 22, 70, M.motor, sx * 93, 32.5, sz * 81));
    const spin = new THREE.Group();
    at(spin, sx * 121, 32.5, sz * 96);
    const tire = faceX(cyl(32.5, 27, M.tire, 0, 0, 0, 40));
    const tread = [];
    for (let i = 0; i < 18; i++) {
      const a = i / 18 * Math.PI * 2, t = box(27, 3, 6, M.tire);
      t.position.set(0, Math.sin(a) * 33 * S, Math.cos(a) * 33 * S);
      t.rotation.x = -a;
      tread.push(t);
    }
    const rimM = faceX(cyl(20, 28, M.rimY, 0, 0, 0, 32));
    const hub = faceX(cyl(5, 29, M.dark, 0, 0, 0, 16));
    spin.add(tire, ...tread, rimM, hub);
    wheels.push(spin);
    part('Колесо Ø65', [sx * 80, 0, 0], spin);
  }
  parts.forEach(p => { p.userData.home = p.position.clone(); });

  // ---------- размеры (как на чертеже) ----------
  const dims = new THREE.Group(), dimLabels = [];
  const lineMat = new THREE.LineBasicMaterial({ color: 0x5ef2ff, transparent: true, opacity: 0.85 });
  function dim(a, b, text, tick = [0, 0, 6]) {
    const A = new THREE.Vector3(...a).multiplyScalar(S), B = new THREE.Vector3(...b).multiplyScalar(S), T = new THREE.Vector3(...tick).multiplyScalar(S);
    const pts = [A, B, A.clone().sub(T), A.clone().add(T), B.clone().sub(T), B.clone().add(T)];
    dims.add(new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(pts), lineMat));
    const el = document.createElement('span');
    el.className = 'k3d-dim';
    el.textContent = text;
    const lab = new CSS2DObject(el);
    lab.position.copy(A).add(B).multiplyScalar(0.5);
    dims.add(lab);
    dimLabels.push(lab);
  }
  dim([-150, FLOOR, 0], [-150, FLOOR + TOTAL, 0], '410,1', [6, 0, 0]);
  dim([-HEAD_W / 2, FLOOR + TOTAL + 18, FZ], [HEAD_W / 2, FLOOR + TOTAL + 18, FZ], '230,6', [0, 6, 0]);
  dim([-BW / 2, FLOOR - 8, BD / 2 + 25], [BW / 2, FLOOR - 8, BD / 2 + 25], '210', [0, 0, 6]);
  dim([BW / 2 + 45, FLOOR - 8, -BD / 2], [BW / 2 + 45, FLOOR - 8, BD / 2], '240', [6, 0, 0]);
  dim([HEAD_W / 2 + 18, HEAD_BOTTOM, FZ], [HEAD_W / 2 + 18, HEAD_BOTTOM + HEAD_H, FZ], '163,1', [6, 0, 0]);
  dim([30, BASE_TOP + COLLAR_H + 60, 0], [30, BASE_TOP + COLLAR_H + 60, 0], 'Ø40 × 270,2', [0, 0, 0]);
  dims.visible = false;
  dimLabels.forEach(l => { l.visible = false; });
  scene.add(dims);
  let showDims = false;

  // ---------- управление ----------
  let explode = 0, explodeTarget = 0, driving = false;
  const ctl = name => root.querySelector(`[data-k3d="${name}"]`);
  const orbit = deg => {
    const off = camera.position.clone().sub(controls.target);
    off.applyAxisAngle(new THREE.Vector3(0, 1, 0), THREE.MathUtils.degToRad(deg));
    camera.position.copy(controls.target).add(off);
  };
  const dolly = k => {
    const off = camera.position.clone().sub(controls.target);
    const len = THREE.MathUtils.clamp(off.length() * k, controls.minDistance, controls.maxDistance);
    camera.position.copy(controls.target).add(off.setLength(len));
  };
  let flyTo = null;
  ctl('left')?.addEventListener('click', () => orbit(-30));
  ctl('right')?.addEventListener('click', () => orbit(30));
  ctl('in')?.addEventListener('click', () => dolly(0.82));
  ctl('out')?.addEventListener('click', () => dolly(1.2));
  ctl('reset')?.addEventListener('click', () => { flyTo = HOME.clone(); });
  ctl('spin')?.setAttribute('aria-pressed', controls.autoRotate);
  ctl('spin')?.addEventListener('click', e => { controls.autoRotate = !controls.autoRotate; e.currentTarget.setAttribute('aria-pressed', controls.autoRotate); });
  ctl('dims')?.addEventListener('click', e => { showDims = !showDims; e.currentTarget.setAttribute('aria-pressed', showDims); });
  ctl('clear')?.addEventListener('change', e => {
    const c = e.target.checked;
    SHELL.forEach(m => { m.transparent = c; m.opacity = c ? 0.16 : 1; m.depthWrite = !c; m.needsUpdate = true; });
  });
  ctl('explode')?.addEventListener('input', e => {
    explodeTarget = e.target.value / 100;
    const out = root.querySelector('[data-k3d-out="explode"]');
    if (out) out.textContent = e.target.value + '%';
  });
  ctl('drive')?.addEventListener('click', e => {
    driving = !driving;
    e.currentTarget.setAttribute('aria-pressed', driving);
    e.currentTarget.textContent = driving ? '■ Стоп' : '▶ Ехать';
  });

  // подписи деталей и клик по экрану
  const ray = new THREE.Raycaster(), ptr = new THREE.Vector2();
  let downAt = null, faceI = -1, faceBack = 0;
  const FACES = ['обычное', 'слушает', 'думает', 'подмигивает', 'удивление', 'грусть', 'злость', 'сонная', 'говорит'];
  function hit(ev) {
    const r = renderer.domElement.getBoundingClientRect();
    ptr.set((ev.clientX - r.left) / r.width * 2 - 1, -(ev.clientY - r.top) / r.height * 2 + 1);
    ray.setFromCamera(ptr, camera);
    return ray.intersectObjects(pickable, false)[0];
  }
  renderer.domElement.addEventListener('pointermove', ev => {
    if (ev.buttons) { tip.hidden = true; return; }
    const h = hit(ev);
    if (!h) { tip.hidden = true; renderer.domElement.style.cursor = 'grab'; return; }
    const r = stage.getBoundingClientRect();
    tip.textContent = h.object.userData.isScreen ? 'Экран — нажмите, чтобы сменить лицо' : h.object.userData.label;
    tip.style.left = (ev.clientX - r.left + 14) + 'px';
    tip.style.top = (ev.clientY - r.top + 14) + 'px';
    tip.hidden = false;
    renderer.domElement.style.cursor = h.object.userData.isScreen ? 'pointer' : 'grab';
  });
  renderer.domElement.addEventListener('pointerleave', () => { tip.hidden = true; });
  renderer.domElement.addEventListener('pointerdown', ev => { downAt = [ev.clientX, ev.clientY]; });
  renderer.domElement.addEventListener('pointerup', ev => {
    if (!downAt || Math.hypot(ev.clientX - downAt[0], ev.clientY - downAt[1]) > 5) return;
    const h = hit(ev);
    if (h && h.object.userData.isScreen && face) {
      faceI = (faceI + 1) % FACES.length;
      face.setFace(FACES[faceI]);
      clearTimeout(faceBack);
      faceBack = setTimeout(() => { face.setFace('говорит'); faceI = -1; }, 6000);
    }
  });

  // ---------- кадры ----------
  function resize() {
    const w = stage.clientWidth, h = stage.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    labels.setSize(w, h);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  }
  new ResizeObserver(resize).observe(stage);
  resize();

  let visible = true, last = performance.now();
  new IntersectionObserver(([e]) => { visible = e.isIntersecting; }).observe(stage);
  function frame(now) {
    requestAnimationFrame(frame);
    const dt = Math.min(0.05, (now - last) / 1000);
    last = now;
    if (!visible || document.hidden) return;
    explode += (explodeTarget - explode) * (1 - Math.pow(0.002, dt));
    parts.forEach(p => p.position.copy(p.userData.home).addScaledVector(p.userData.off, explode));
    const dimsOn = showDims && explode < 0.03;   // размеры — только у собранного робота
    if (dims.visible !== dimsOn) { dims.visible = dimsOn; dimLabels.forEach(l => { l.visible = dimsOn; }); }
    if (driving) wheels.forEach(w => { w.rotation.x += dt * 5; });
    if (flyTo) {
      camera.position.lerp(flyTo, 1 - Math.pow(0.001, dt));
      if (camera.position.distanceTo(flyTo) < 0.02) flyTo = null;
    }
    controls.target.y += (TARGET.y + explode * 0.45 - controls.target.y) * (1 - Math.pow(0.01, dt));   // при «разнести» камера смотрит чуть выше
    controls.update();
    screenTex.needsUpdate = true;
    renderer.render(scene, camera);
    labels.render(scene, camera);
  }
  requestAnimationFrame(frame);
  root.classList.add('k3d-ready');
}
