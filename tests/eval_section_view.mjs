/** 断面の対象の差し替え・非表示・再開で描画資源と表示状態が食い違わない。 */
import assert from 'node:assert/strict'
import './ts_resolve_hook.mjs'

const THREE = await import(new URL('../web/node_modules/three/build/three.module.js', import.meta.url).href)
const { createSectionView } = await import('../web/src/sectionView.ts')
const section = createSectionView({ pickChanged() {} })
const geometry = new THREE.BoxGeometry(10, 10, 10)
const content = new THREE.Box3(new THREE.Vector3(-5, -5, -5), new THREE.Vector3(5, 5, 5))
const state = { on: true, plane: 'XY', position: 0, inverted: false }
for (let i = 0; i < 25; i++) section.setBody(String(i), [geometry])
section.setContent(content)
section.setState(state)

function meshes() {
  const result = []
  section.object.traverse((object) => {
    if (object.isMesh && object.material.stencilWrite) result.push(object)
  })
  return result.sort((a, b) => a.renderOrder - b.renderOrder)
}

assert.equal(meshes().length, 50)
for (let i = 0; i < 50; i += 2) {
  const [stencil, cap] = meshes().slice(i, i + 2)
  assert.equal(stencil.material.colorWrite, false)
  assert.equal(cap.material.stencilFunc, THREE.NotEqualStencilFunc)
  assert.equal(cap.material.stencilZFail, THREE.ZeroStencilOp)
  assert.equal(cap.material.stencilZPass, THREE.ZeroStencilOp)
  assert.ok(stencil.renderOrder < cap.renderOrder)
  if (i + 2 < 50) assert.ok(cap.renderOrder < meshes()[i + 2].renderOrder)
}
const firstPair = meshes().slice(0, 2)
section.setBodyVisible('0', false)
assert.ok(firstPair.every((mesh) => !mesh.visible))
section.setContent(new THREE.Box3())
section.setBodyVisible('0', true)
assert.equal(firstPair[1].visible, false)
section.setContent(content)
assert.equal(firstPair[1].visible, true)

let disposed = 0
firstPair[0].geometry.addEventListener('dispose', () => disposed++)
section.setBody('0', [geometry])
assert.equal(disposed, 1)
assert.equal(meshes().length, 50)
section.removeBody('8')
assert.equal(meshes().length, 48)
section.setState({ ...state, on: false })
assert.equal(meshes().length, 0)
assert.equal(section.clipPlanes.length, 0)
section.setBodyVisible('0', false)
section.setState(state)
assert.equal(meshes().length, 48)
assert.equal(meshes().filter((mesh) => mesh.visible).length, 46)
section.dispose()
assert.equal(meshes().length, 0)
geometry.dispose()
console.log('sectionView.ts: lifecycle passed')

// 深度の寄せ(withDepthBias)は描く位置だけを動かす。mvPosition を書き換えると断面のクリップがずれ、切り口のすぐ奥の点の印が消える。
const { withDepthBias } = await import('../web/src/viewportConstants.ts')
const shader = { vertexShader: '#include <project_vertex>' }
withDepthBias(new THREE.PointsMaterial(), 4).onBeforeCompile(shader)
const writesViewPosition = /mvPosition(\.\w+)?\s*[-+*/]?=[^=]/
assert.match('mvPosition.xyz *= 0.5;', writesViewPosition)
assert.ok(shader.vertexShader.includes('gl_Position = projectionMatrix * biasedPosition'), '深度の寄せが入っていない')
assert.doesNotMatch(shader.vertexShader, writesViewPosition, 'mvPosition を書き換えている')

// 矢印を画面に収める寄せ方(issue #355)。落ちたら、縁を越えた矢印が掴めないまま残るか、収まっている矢印が動く。
const { fitSegmentInRect } = await import('../web/src/sectionView.ts')
const { SECTION_HANDLE } = await import('../web/src/viewportConstants.ts')
const screen = { left: 0, top: 0, right: 800, bottom: 600 }
const fit = (base, tip, area = screen) => fitSegmentInRect(base, tip, area, 16)
assert.deepEqual(fit({ x: 400, y: 300 }, { x: 400, y: 212 }), { x: 400, y: 300 })
assert.deepEqual(fit({ x: 16, y: 300 }, { x: 16, y: 212 }), { x: 16, y: 300 }, '左の縁ちょうど')
assert.deepEqual(fit({ x: 400, y: 104 }, { x: 400, y: 16 }), { x: 400, y: 104 }, '上の縁ちょうど')
assert.deepEqual(fit({ x: 784, y: 584 }, { x: 784, y: 496 }), { x: 784, y: 584 }, '右下の角ちょうど')
assert.deepEqual(fit({ x: -50, y: 300 }, { x: -50, y: 212 }), { x: 16, y: 300 }, '左の外')
assert.deepEqual(fit({ x: -30, y: -20 }, { x: -30, y: -108 }), { x: 16, y: 104 }, '左上の外')
assert.deepEqual(fit({ x: 900, y: 50 }, { x: 900, y: -38 }), { x: 784, y: 104 }, '右上の外')
assert.deepEqual(fit({ x: -5, y: 700 }, { x: -5, y: 612 }), { x: 16, y: 584 }, '左下の外')
assert.deepEqual(fit({ x: 850, y: 650 }, { x: 850, y: 562 }), { x: 784, y: 584 }, '右下の外')
assert.deepEqual(fit({ x: 790, y: 300 }, { x: 850, y: 240 }), { x: 724, y: 300 }, '先だけ右へはみ出す')
assert.deepEqual(fit({ x: 0, y: 50 }, { x: 200, y: 50 }, { left: 0, top: 0, right: 100, bottom: 100 }), { x: -50, y: 50 }, '長すぎれば中央')
assert.deepEqual(
  fit({ x: 100, y: 20 }, { x: 100, y: -68 }, { left: 242, top: 40, right: 800, bottom: 600 }),
  { x: 258, y: 144 },
  '浮いたパネルの下を外した範囲',
)

// カメラ越しの寄せ: 寄せた矢印は範囲に収まり、奥行きは寄せる前のまま、ドラッグ1画素あたりの位置の変化も変わらない。
const WIDTH = 800
const HEIGHT = 600
const raycaster = new THREE.Raycaster()
let camera
const dragged = []
const view = createSectionView({
  rayAt(x, y) {
    raycaster.setFromCamera(new THREE.Vector2((x / WIDTH) * 2 - 1, -(y / HEIGHT) * 2 + 1), camera)
    return raycaster.ray
  },
  camera: () => camera,
  project(point) {
    const ndc = point.clone().project(camera)
    if (ndc.z < -1 || ndc.z > 1) return null
    return { x: ((ndc.x + 1) / 2) * WIDTH, y: ((1 - ndc.y) / 2) * HEIGHT }
  },
  handleArea: () => screen,
  onDrag: (position) => dragged.push(position),
  pickChanged() {},
})
const handle = view.object.children.find((child) => child.children.some((mesh) => mesh.geometry?.type === 'ConeGeometry'))
const ARROW_PX = SECTION_HANDLE.shaftLength + SECTION_HANDLE.coneLength
view.setContent(content)
view.setState(state)

function aim(next, eye, target) {
  camera = next
  camera.up.set(0, 0, 1)
  camera.position.copy(eye)
  camera.lookAt(target)
  camera.updateProjectionMatrix()
  camera.updateMatrixWorld()
  view.update()
  handle.updateMatrixWorld()
  const base = handle.getWorldPosition(new THREE.Vector3())
  const toPixel = (point) => {
    const ndc = point.clone().project(camera)
    return { x: ((ndc.x + 1) / 2) * WIDTH, y: ((1 - ndc.y) / 2) * HEIGHT }
  }
  return { base, a: toPixel(base), b: toPixel(handle.localToWorld(new THREE.Vector3(0, ARROW_PX, 0))) }
}
function assertInside({ a, b }, label) {
  for (const point of [a, b]) {
    assert.ok(point.x >= 16 - 0.5 && point.x <= WIDTH - 16 + 0.5, `${label}: x=${point.x}`)
    assert.ok(point.y >= 16 - 0.5 && point.y <= HEIGHT - 16 + 0.5, `${label}: y=${point.y}`)
  }
  const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
  assert.ok(view.handleAt(mid.x, mid.y), `${label}: 描いた矢印の上で掴めない`)
}
const depthOf = (point) => point.clone().applyMatrix4(camera.matrixWorldInverse).z
const perspective = new THREE.PerspectiveCamera(45, WIDTH / HEIGHT, 0.1, 10000)

let placed = aim(perspective, new THREE.Vector3(0, -100, 50), new THREE.Vector3(0, 0, 0))
assert.ok(placed.base.distanceTo(new THREE.Vector3(0, 0, 0)) < 1e-9, '画面に収まる矢印は動かさない')

placed = aim(perspective, new THREE.Vector3(200, -100, 50), new THREE.Vector3(200, 0, 0))
assertInside(placed, '透視・左の外')
assert.ok(Math.abs(depthOf(placed.base) - depthOf(new THREE.Vector3(0, 0, 0))) < 1e-6, '寄せると奥行きが変わる')

placed = aim(perspective, new THREE.Vector3(0, 50, 0), new THREE.Vector3(0, 100, 0))
assertInside(placed, '透視・カメラの裏')

// 正投影で平面を真横から見る(標準の視点): 平面は画面上の線になる。寄せた根元は平面の上に残る。
const ortho = new THREE.OrthographicCamera(-40, 40, 30, -30, 0.1, 10000)
function dragBy(pixels) {
  const { a, b } = aim(ortho, ortho.position.clone(), ortho.position.clone().add(new THREE.Vector3(0, 100, 0)))
  const length = Math.hypot(b.x - a.x, b.y - a.y)
  const along = { x: (b.x - a.x) / length, y: (b.y - a.y) / length }
  const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
  dragged.length = 0
  assert.ok(view.pointerDown(mid.x, mid.y))
  view.pointerMove(mid.x + along.x * pixels, mid.y + along.y * pixels)
  view.pointerUp()
  const moved = dragged.at(-1) - state.position
  view.setState(state)
  return moved
}
ortho.position.set(0, -100, 0)
const unshifted = dragBy(30)
placed = aim(ortho, new THREE.Vector3(300, -100, 0), new THREE.Vector3(300, 0, 0))
assertInside(placed, '正投影・真横・右の外')
assert.ok(Math.abs(placed.base.z - state.position) < 1e-9, '真横から見た平面で、寄せた根元が平面を外れた')
assert.ok(Math.abs(dragBy(30) - unshifted) < 1e-9, '寄せた矢印のドラッグで位置の変わり方が変わった')
assert.ok(Math.abs(unshifted) > 0)
view.dispose()
console.log('sectionView.ts: handle fit passed')
