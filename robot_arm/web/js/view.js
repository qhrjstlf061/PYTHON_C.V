// 3D 화면 (Three.js). MuJoCo 모델의 상자들을 그대로 그리고, 매 화면마다 위치와 방향을 옮겨 줌
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const GEOM = { PLANE: 0, SPHERE: 2, CAPSULE: 3, ELLIPSOID: 4, CYLINDER: 5, BOX: 6 };

function checkerTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d");
  g.fillStyle = "#d1d1cc"; g.fillRect(0, 0, 64, 64);
  g.fillStyle = "#bfbfba"; g.fillRect(0, 0, 32, 32); g.fillRect(32, 32, 32, 32);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.magFilter = THREE.NearestFilter;
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

export class View {
  constructor(canvas, arm) {
    this.arm = arm;
    const r = (this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true }));
    r.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));   // 너무 높으면 태블릿 GPU가 손 인식과 나눠 쓰느라 느려짐
    r.shadowMap.enabled = true;
    r.shadowMap.type = THREE.PCFShadowMap;
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x2b3038);

    // 로봇 뒤에서 앞을 보는 시점 (파이썬 화면과 같음): 화면 오른쪽 = 로봇 오른쪽
    this.camera = new THREE.PerspectiveCamera(45, 1, 0.01, 10);
    this.camera.up.set(0, 0, 1);
    this.hoop = arm.game === "hoop";
    this.lookat = this.hoop ? new THREE.Vector3(0.2, 0, 0.15) : new THREE.Vector3(0.15, 0, 0.08);   // 골대 모드는 골대까지 보이게
    this.controls = new OrbitControls(this.camera, canvas);
    this.controls.target.copy(this.lookat);
    this.controls.enableDamping = true;
    this.controls.minDistance = 0.25;
    this.controls.maxDistance = 2.0;
    this.controls.maxPolarAngle = Math.PI * 0.49;

    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x445566, 1.6));
    const sun = new THREE.DirectionalLight(0xffffff, 1.8);
    sun.position.set(0.3, 0.4, 1.0);
    sun.castShadow = true;
    sun.shadow.mapSize.set(1024, 1024);
    const sc = sun.shadow.camera;
    sc.left = sc.bottom = -0.5; sc.right = sc.top = 0.5; sc.near = 0.1; sc.far = 3;
    sun.shadow.bias = -0.0005;
    this.scene.add(sun);
    this.scene.add(sun.target);

    this.meshes = [];
    this.buildGeoms();
    this.buildMarkers();
    this.home();
  }

  buildGeoms() {
    const m = this.arm.model;
    const type = m.geom_type, size = m.geom_size, rgba = m.geom_rgba, group = m.geom_group;
    for (let g = 0; g < m.ngeom; g++) {
      if (group[g] > 2) continue;                 // MuJoCo 화면처럼 0~2번 그룹만 그림
      const s = [size[3 * g], size[3 * g + 1], size[3 * g + 2]];
      const col = new THREE.Color(rgba[4 * g], rgba[4 * g + 1], rgba[4 * g + 2]);
      let geo, mat;
      switch (type[g]) {
        case GEOM.PLANE: {
          const w = s[0] > 0 ? 2 * s[0] : 4, h = s[1] > 0 ? 2 * s[1] : 4;
          geo = new THREE.PlaneGeometry(w, h);
          const tex = checkerTexture();
          tex.repeat.set(10, 10);
          mat = new THREE.MeshStandardMaterial({ map: tex, roughness: 0.95 });
          break;
        }
        case GEOM.BOX: geo = new THREE.BoxGeometry(2 * s[0], 2 * s[1], 2 * s[2]); break;
        case GEOM.SPHERE: geo = new THREE.SphereGeometry(s[0], 20, 14); break;
        case GEOM.ELLIPSOID: geo = new THREE.SphereGeometry(1, 20, 14); geo.scale(s[0], s[1], s[2]); break;
        case GEOM.CYLINDER: geo = new THREE.CylinderGeometry(s[0], s[0], 2 * s[1], 24); geo.rotateX(Math.PI / 2); break;
        case GEOM.CAPSULE: geo = new THREE.CapsuleGeometry(s[0], 2 * s[1], 6, 16); geo.rotateX(Math.PI / 2); break;
        default: continue;
      }
      mat = mat || new THREE.MeshStandardMaterial({ color: col, roughness: 0.6, metalness: 0.05 });
      if (rgba[4 * g + 3] < 1) { mat.transparent = true; mat.opacity = rgba[4 * g + 3]; }
      const mesh = new THREE.Mesh(geo, mat);
      mesh.matrixAutoUpdate = false;
      mesh.castShadow = type[g] !== GEOM.PLANE;
      mesh.receiveShadow = true;
      this.scene.add(mesh);
      this.meshes.push([g, mesh]);
    }
  }

  buildMarkers() {
    // 목표 위치 (손이 가리키는 곳): 노란 점 + 바닥까지 점선
    this.target = new THREE.Mesh(new THREE.SphereGeometry(0.006, 16, 10),
      new THREE.MeshBasicMaterial({ color: 0xffd23f, transparent: true, opacity: 0.9, depthTest: false }));
    this.target.renderOrder = 10;
    this.scene.add(this.target);
    const lineGeo = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(), new THREE.Vector3()]);
    this.drop = new THREE.Line(lineGeo, new THREE.LineDashedMaterial({ color: 0xffd23f, dashSize: 0.008, gapSize: 0.006 }));
    this.scene.add(this.drop);
    // 바닥에 그리퍼 바로 아래 위치 표시 (탑이나 블록 위에 맞추기 쉽게)
    //   블록(4cm)보다 조금 크게, 탑이나 팔에 가려도 보이게 맨 위에 그림
    this.ring = new THREE.Mesh(new THREE.RingGeometry(0.025, 0.029, 48),
      new THREE.MeshBasicMaterial({ color: 0xffd23f, transparent: true, opacity: 0.75, side: THREE.DoubleSide, depthTest: false, depthWrite: false }));
    this.ring.renderOrder = 9;
    this.scene.add(this.ring);
  }

  home() {
    // 파이썬 화면과 같은 방향(로봇 뒤, 위에서). 세로 화면이면 더 넓게, 더 위에서 봄
    const a = this.aspect || 1.5;
    const portrait = a < 1;
    const cam = this.camera;
    cam.fov = portrait ? 65 : 45;
    const el = ((portrait ? -50 : -35) * Math.PI) / 180;
    const half = Math.atan(Math.tan(((cam.fov / 2) * Math.PI) / 180) * a);   // 가로 시야의 절반
    const fit = 0.31 / Math.tan(half);                                       // 좌우 약 ±31cm가 보이는 거리
    const dist = (portrait ? Math.max(0.5, fit) : Math.max(0.75, fit)) * (this.hoop ? 1.25 : 1);
    cam.position.set(this.lookat.x - dist * Math.cos(el), this.lookat.y, this.lookat.z - dist * Math.sin(el));
    this.fitOffset();
    this.controls.target.copy(this.lookat);
    this.controls.update();
  }

  resize(w, h) {
    this.renderer.setSize(w, h, false);
    const before = this.aspect;
    this.aspect = w / Math.max(h, 1);
    this.camera.aspect = this.aspect;
    if (before === undefined || (before < 1) !== (this.aspect < 1)) this.home();   // 처음, 또는 화면을 돌렸을 때
    else this.fitOffset();
  }

  // 세로 화면은 아래쪽에 카메라 화면과 버튼이 있어서 로봇을 조금 위로 올려 보여 줌
  fitOffset() {
    const cam = this.camera;
    const w = 1000, h = Math.round(1000 / this.aspect);
    if (this.aspect < 1) cam.setViewOffset(w, h, 0, Math.round(h * 0.07), w, h);
    else cam.clearViewOffset();
    cam.updateProjectionMatrix();
  }

  render(target, locked = false) {
    const d = this.arm.data;
    const xp = d.geom_xpos, xm = d.geom_xmat;
    for (const [g, mesh] of this.meshes) {
      const p = 3 * g, q = 9 * g;
      mesh.matrix.set(xm[q], xm[q + 1], xm[q + 2], xp[p],
        xm[q + 3], xm[q + 4], xm[q + 5], xp[p + 1],
        xm[q + 6], xm[q + 7], xm[q + 8], xp[p + 2],
        0, 0, 0, 1);
    }
    if (target) {
      this.target.position.set(target[0], target[1], target[2]);
      const pos = this.drop.geometry.attributes.position;
      pos.setXYZ(0, target[0], target[1], target[2]);
      pos.setXYZ(1, target[0], target[1], 0.001);
      pos.needsUpdate = true;
      this.drop.computeLineDistances();
      this.ring.position.set(target[0], target[1], 0.0015);
      this.ring.material.color.setHex(locked ? 0x50dc50 : 0xffd23f);   // 맞추기 보조로 자리에 딱 맞으면 초록
    }
    this.controls.update();
    this.renderer.render(this.scene, this.camera);
  }
}

