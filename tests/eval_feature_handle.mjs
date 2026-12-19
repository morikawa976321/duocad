/** 押し出し・フィレットの矢印(issue #356): ドラッグ量から距離・半径への変換と、矢印の置き場の求め方が想定どおり。 */
import assert from 'node:assert/strict'
import './ts_resolve_hook.mjs'

const THREE = await import(new URL('../web/node_modules/three/build/three.module.js', import.meta.url).href)
const { draggedHandleValue, formatHandleValue, HANDLE_VALUE_STEP } = await import('../web/src/commands/handleValue.ts')
const { createAxisDrag, nearestAxisParameter } = await import('../web/src/axisHandle.ts')
const { areaCentroidNormal, createFeatureHandle, nearestFacesBisector } = await import('../web/src/featureHandle.ts')

const near = (actual, expected, label) => assert.ok(Math.abs(actual - expected) < 1e-9, `${label}: ${actual} != ${expected}`)
const nearVector = (actual, expected, label) => {
  near(actual.x, expected[0], `${label}.x`)
  near(actual.y, expected[1], `${label}.y`)
  near(actual.z, expected[2], `${label}.z`)
}

// ---------------------------------------------------------------- ドラッグ量 → 値
assert.equal(draggedHandleValue('extrude', 10, 2.3456), 12.35)
assert.equal(draggedHandleValue('extrude', 1, -3), -2, '押し出しは0を越えて負へ行ける')
assert.equal(draggedHandleValue('extrude', 0.004, -0.005), null, '0に丸まる距離は送らない(コアが断る)')
assert.equal(draggedHandleValue('extrude', 5, NaN), null)
assert.equal(draggedHandleValue('fillet', 2, 0.5), 2.5)
assert.equal(draggedHandleValue('fillet', 1, -5), HANDLE_VALUE_STEP, '半径は刻みより小さくしない')
assert.equal(draggedHandleValue('fillet', 0, 0), HANDLE_VALUE_STEP)
assert.equal(formatHandleValue(12.35), '12.35')
assert.equal(formatHandleValue(-2), '-2')
assert.equal(formatHandleValue(0.1 + 0.2), '0.3')

// ---------------------------------------------------------------- 軸に沿ったドラッグ
const origin = new THREE.Vector3(0, 0, 0)
const zAxis = new THREE.Vector3(0, 0, 1)
const sideRay = (z) => new THREE.Ray(new THREE.Vector3(5, 0, z), new THREE.Vector3(-1, 0, 0))
near(nearestAxisParameter(sideRay(3), origin, zAxis), 3, '横から見たレイは軸の同じ高さを指す')
assert.equal(nearestAxisParameter(new THREE.Ray(new THREE.Vector3(1, 0, 0), zAxis), origin, zAxis), null, '視線と軸が平行なら動かさない')

const drag = createAxisDrag(origin, zAxis, sideRay(1))
near(drag.delta(sideRay(4)), 3, '掴んだ所からの移動量')
near(drag.delta(sideRay(-1)), -2, '逆向きは負')

const headOn = createAxisDrag(origin, zAxis, new THREE.Ray(new THREE.Vector3(0, 0, 10), new THREE.Vector3(0, 0, -1)))
assert.equal(headOn.delta(sideRay(7)), null, '真正面から掴んだら、動かせる角度になった所を起点にする')
near(headOn.delta(sideRay(9)), 2, '起点からの移動量(跳ばない)')

// ---------------------------------------------------------------- 置き場: 面積重心と法線
const identity = new THREE.Matrix4()
// 2×2 と 1×1 の正方形(z=2 の平面、+Z 向きの巻き)。頂点の平均ではなく面積で重みを付ける。
const squares = {
  positions: [0, 0, 2, 2, 0, 2, 2, 2, 2, 0, 2, 2, 2, 0, 2, 3, 0, 2, 3, 1, 2, 2, 1, 2],
  indices: [0, 1, 2, 0, 2, 3, 4, 5, 6, 4, 6, 7],
  matrix: identity,
}
const measured = areaCentroidNormal([squares])
nearVector(measured.center, [(4 * 1 + 1 * 2.5) / 5, (4 * 1 + 1 * 0.5) / 5, 2], '面積重心')
nearVector(measured.normal, [0, 0, 1], '巻き向きの法線')
const moved = areaCentroidNormal([{ ...squares, matrix: new THREE.Matrix4().makeTranslation(10, 0, 0) }])
near(moved.center.x, measured.center.x + 10, '行列で世界座標へ移す')
assert.equal(areaCentroidNormal([{ positions: [0, 0, 0, 1, 0, 0, 2, 0, 0], indices: [0, 1, 2], matrix: identity }]), null, '面積0')

// ---------------------------------------------------------------- 置き場: 辺を挟む2面の二等分
// 単位立方体の上面(+Z)・右面(+X)・左面(-X)。上面と右面の境の辺の中点で測る。
const top = { positions: [0, 0, 1, 1, 0, 1, 1, 1, 1, 0, 1, 1], indices: [0, 1, 2, 0, 2, 3] }
const right = { positions: [1, 0, 0, 1, 1, 0, 1, 1, 1, 1, 0, 1], indices: [0, 1, 2, 0, 2, 3] }
const left = { positions: [0, 0, 0, 0, 0, 1, 0, 1, 1, 0, 1, 0], indices: [0, 1, 2, 0, 2, 3] }
const edgeMid = new THREE.Vector3(1, 0.5, 1)
nearVector(nearestFacesBisector(edgeMid, [left, top, right]), [Math.SQRT1_2, 0, Math.SQRT1_2], '2面の外向きの法線の二等分')
nearVector(nearestFacesBisector(edgeMid, [top]), [0, 0, 1], '面が1つならその法線')
const bottomFlipped = { positions: [0, 0, 1, 0, 1, 1, 1, 1, 1, 1, 0, 1], indices: [0, 1, 2, 0, 2, 3] }
assert.equal(nearestFacesBisector(new THREE.Vector3(0.5, 0.5, 1), [top, bottomFlipped]), null, '背中合わせの2面は向きが決まらない')
assert.equal(nearestFacesBisector(edgeMid, []), null)

// ---------------------------------------------------------------- 矢印を掴んで動かす(1画素 = 1mm の正投影)
// カメラは -Y から原点を見る(画面の右が +X、上が +Z)。100×100 画素で ±50mm。
const camera = new THREE.OrthographicCamera(-50, 50, 50, -50, 0.1, 1000)
camera.position.set(0, -100, 0)
camera.up.set(0, 0, 1)
camera.lookAt(0, 0, 0)
camera.updateMatrixWorld()
const raycaster = new THREE.Raycaster()
const project = (point) => {
  const ndc = point.clone().project(camera)
  return { x: ((ndc.x + 1) / 2) * 100, y: ((1 - ndc.y) / 2) * 100 }
}
const rayAt = (x, y) => {
  raycaster.setFromCamera(new THREE.Vector2((x / 100) * 2 - 1, -(y / 100) * 2 + 1), camera)
  return raycaster.ray
}
const pixelOfZ = (z) => 50 - z

let anchor = { origin: new THREE.Vector3(0, 0, 0), axis: new THREE.Vector3(0, 0, 1) }
const dragged = []
// 収める範囲は広く取り、置き場の検査に画面への寄せを混ぜない(寄せは下の段)
const handle = createFeatureHandle({
  rayAt,
  camera: () => camera,
  project,
  handleArea: () => ({ left: -1e4, top: -1e4, right: 1e4, bottom: 1e4 }),
  anchorOf: () => anchor,
  onDrag: (value) => dragged.push(value),
  pickChanged() {},
})
const face = [{ body: 'b1', kind: 'face', index: 3 }]

handle.setSpec({ kind: 'extrude', targets: face, value: 5 })
handle.update()
assert.ok(handle.object.visible)
nearVector(handle.object.position, [0, 0, 5], '根元は値0の点 + 向き × 値')
assert.ok(handle.handleAt(50, pixelOfZ(10)), '矢印の軸の上は当たる')
assert.ok(!handle.handleAt(80, pixelOfZ(10)), '軸から離れた所は当たらない')

assert.ok(handle.pointerDown(50, pixelOfZ(10)))
handle.pointerMove(50, pixelOfZ(12.5))
assert.deepEqual(dragged, [7.5], '上へ2.5mm 動かすと距離が2.5増える')
nearVector(handle.object.position, [0, 0, 7.5], 'ドラッグ中は手元の値で動く')
handle.setSpec({ kind: 'extrude', targets: face, value: 5 })
nearVector(handle.object.position, [0, 0, 7.5], 'ドラッグ中に遅れて届いた欄の値では戻らない')
handle.pointerMove(50, pixelOfZ(2))
assert.equal(dragged.at(-1), -3, '0を越えて負の距離')
const arrowDirection = new THREE.Vector3(0, 1, 0).applyQuaternion(handle.object.quaternion)
nearVector(arrowDirection, [0, 0, -1], '負の距離では矢印が反対を向く')
handle.pointerUp()
assert.ok(!handle.dragging())

handle.setSpec({ kind: 'extrude', targets: face, value: 20 })
nearVector(handle.object.position, [0, 0, 20], '欄の値が変わると矢印が動く')
handle.setSpec({ kind: 'extrude', targets: face, value: null })
nearVector(handle.object.position, [0, 0, 0], '欄が空なら値0の位置')

anchor = { origin: new THREE.Vector3(10, 0, 0), axis: new THREE.Vector3(Math.SQRT1_2, 0, Math.SQRT1_2) }
const edge = [{ body: 'b1', kind: 'edge', index: 7 }]
handle.setSpec({ kind: 'fillet', targets: edge, value: 2 })
nearVector(handle.object.position, [10 + 2 * Math.SQRT1_2, 0, 2 * Math.SQRT1_2], '対象が変わると置き場を求め直す')
const grab = project(handle.object.position.clone().addScaledVector(anchor.axis, 10))
assert.ok(handle.pointerDown(grab.x, grab.y))
handle.pointerMove(grab.x - 50, grab.y + 50)
assert.equal(dragged.at(-1), HANDLE_VALUE_STEP, '半径は刻みに留まる')
handle.pointerUp()

anchor = null
handle.geometryChanged()
handle.update()
assert.ok(!handle.object.visible, '置き場が求まらなくなったら消す')
assert.ok(!handle.handleAt(grab.x, grab.y))

anchor = { origin: new THREE.Vector3(), axis: new THREE.Vector3(0, 0, 1) }
handle.setSpec({ kind: 'extrude', targets: face, value: 1 })
assert.ok(handle.object.visible)
handle.setSpec(null)
assert.ok(!handle.object.visible, 'コマンドが終われば消す')
handle.dispose()

// ---------------------------------------------------------------- 画面に収める(断面と同じ寄せ。issue #355)
// 落ちたら、画面の外へ伸びた押し出し・フィレットの矢印が掴めないまま残る。400×400 画素で ±200mm、上が +Z。
const wide = new THREE.OrthographicCamera(-200, 200, 200, -200, 0.1, 1000)
wide.position.set(0, -100, 0)
wide.up.set(0, 0, 1)
wide.lookAt(0, 0, 0)
wide.updateMatrixWorld()
const wideProject = (point) => {
  const ndc = point.clone().project(wide)
  return { x: ((ndc.x + 1) / 2) * 400, y: ((1 - ndc.y) / 2) * 400 }
}
const wideRayAt = (x, y) => {
  raycaster.setFromCamera(new THREE.Vector2((x / 400) * 2 - 1, -(y / 400) * 2 + 1), wide)
  return raycaster.ray
}
const fitted = []
const fitting = createFeatureHandle({
  rayAt: wideRayAt,
  camera: () => wide,
  project: wideProject,
  handleArea: () => ({ left: 0, top: 0, right: 400, bottom: 400 }),
  anchorOf: () => ({ origin: new THREE.Vector3(0, 0, 150), axis: new THREE.Vector3(0, 0, 1) }),
  onDrag: (value) => fitted.push(value),
  pickChanged() {},
})
fitting.setSpec({ kind: 'extrude', targets: face, value: 10 })
// 値の置き場は z=160(画素 y=40)で、88画素の矢印の先が上の縁を越える
assert.equal(fitting.update(), true, '寄せたら描き直させる')
const edgeMargin = 16
const fittedBase = wideProject(fitting.object.position)
near(fittedBase.y - 88, edgeMargin, '矢印の先が上の縁の内側に入る')
near(fittedBase.x, 200, '横には動かさない')
assert.equal(fitting.update(), false, '収まった後は描き直させない')
assert.ok(fitting.pointerDown(200, fittedBase.y - 40), '寄せた矢印を掴める')
fitting.pointerMove(200, fittedBase.y - 50)
assert.deepEqual(fitted, [20], '寄せた矢印でも、動かした画素ぶん値が変わる')
near(wideProject(fitting.object.position).y, fittedBase.y - 10, 'ドラッグ中は掴んだ根元から軸に沿って動く(カーソルの下から滑らない)')
fitting.pointerUp()
fitting.update()
near(wideProject(fitting.object.position).y, fittedBase.y, '離すと寄せ直す')
fitting.dispose()

console.log('feature handle passed')
