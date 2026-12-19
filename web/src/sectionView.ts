/**
 * 断面表示(issue #6)。基準3平面の1枚でボディを切り、切り口を塗り、法線方向の矢印(ハンドル)の
 * ドラッグで位置を動かす。状態の正は App で、ここは写すだけ。判断の理由は docs/VIEWPORT.md「断面」。
 *
 * 切り口はステンシルの偶奇で塗るので、閉じた立体でしか正しくない(開いたシェルでは板がはみ出す・欠ける)。
 *
 * three.js のレイキャストはクリップ平面を見ない。切られた側が指せないことは viewport が
 * `cut` / `keeps` / `signedDistance` で判定する。`cut` の偶奇の規則は描画のステンシルと揃えてある。
 */
import * as THREE from 'three'

import { distSqPointSegment } from './screenPick'
import type { BasePlaneName } from './session'
import {
  BASE_PLANES,
  DEPTH_BIAS_LAYER,
  HOME_VIEW_OFFSET,
  HOVER_LIGHTEN,
  LAYER,
  SECTION_CAP_COLOR,
  SECTION_FRAME_COLOR,
  SECTION_FRAME_MARGIN_MIN_MM,
  SECTION_FRAME_MARGIN_RATIO,
  SECTION_HANDLE,
  SECTION_HANDLE_COLOR,
  lighten,
  withDepthBias,
} from './viewportConstants'
import type { SectionState } from './viewportTypes'

/** コンテナ内の画素の矩形(左上原点)。 */
export interface ScreenRect {
  left: number
  top: number
  right: number
  bottom: number
}

export interface SectionViewDeps {
  /** その画素を通るレイ。使い回しの実体なので受け取ったらすぐ読む。 */
  rayAt(offsetX: number, offsetY: number): THREE.Ray
  /** いま使っているカメラ(透視と正投影で差し替わる)。 */
  camera(): THREE.PerspectiveCamera | THREE.OrthographicCamera
  /** 世界座標 → コンテナ内の画素。カメラの裏だけ null(画面外でも返す)。 */
  project(point: THREE.Vector3): { x: number; y: number } | null
  /** ハンドルを収める範囲。浮いているパネルに覆われて掴めない所は外してある。 */
  handleArea(): ScreenRect
  /** ハンドルのドラッグで位置が動いた。 */
  onDrag(position: number): void
  /** 「何が指せるか」が変わった(viewport のホバーの世代番号を進める)。 */
  pickChanged(): void
}

/**
 * レイと断面の関係。`kept` / `cut` はレイ全体が残る側 / 切られた側にある。
 * 平面をよぎるなら、よぎるレイ距離 `t` と、レイの始点が残る側か。
 */
export type SectionCut = 'kept' | 'cut' | { originKept: boolean; t: number }

export interface SectionView {
  /** シーンへ足すオブジェクト(`root` にも `gridRoot` にも入れない)。 */
  readonly object: THREE.Group
  /** ボディ側の材質に渡す共有配列。ON のあいだだけ平面が1枚入る。 */
  readonly clipPlanes: THREE.Plane[]
  setState(state: SectionState): void
  /** 枠・切り口・ハンドルの置き場を決める内容の外接箱。 */
  setContent(box: THREE.Box3): void
  /** ボディの面ジオメトリ(切り口の判定用。ON のときだけ結合メッシュを作る)。 */
  setBody(bodyId: string, geometries: readonly THREE.BufferGeometry[]): void
  removeBody(bodyId: string): void
  setBodyVisible(bodyId: string, visible: boolean): void
  cut(ray: THREE.Ray): SectionCut
  /** その点が残る側か(OFF なら常に true)。 */
  keeps(point: THREE.Vector3): boolean
  /** OFF なら null(呼び出し側が判定そのものを省ける)。 */
  keepsFilter(): ((point: THREE.Vector3) => boolean) | null
  /** 残る側が正の符号付き距離[mm]。OFF なら null。 */
  signedDistance(): ((point: THREE.Vector3) => number) | null
  handleAt(offsetX: number, offsetY: number): boolean
  /** ハンドルの上なら掴んで true。 */
  pointerDown(offsetX: number, offsetY: number): boolean
  pointerMove(offsetX: number, offsetY: number): void
  pointerUp(): void
  dragging(): boolean
  setHover(hovered: boolean): void
  /**
   * 毎フレーム。ハンドルの見かけの大きさを画素で保ち、画面に収める。描き直しが要るほど動いたら true
   * (カメラが止まった後・パネルの開閉・寸法の変更では、ほかに描き直す契機が無い)。
   */
  update(): boolean
  dispose(): void
}

const Y_AXIS = new THREE.Vector3(0, 1, 0)
/** 視線と法線のなす角がこれより浅いとドラッグ量が発散するので、その間は動かさない(sin²)。 */
const DRAG_PARALLEL_LIMIT = 0.01
/** 寄せ直す回数の上限。透視では寄せた先で矢印の画面上の向きが少し変わるので、1回では縁に掛かることがある。 */
const FIT_STEPS = 4
/** 矢印の画面上の長さ[px]。 */
const ARROW_PX = SECTION_HANDLE.shaftLength + SECTION_HANDLE.coneLength
/** 毎フレームの寄せ直しで、これより動いたら描き直させる[px]。カメラの行列の 1e-8 ほどの揺れでは描き直さない。 */
const REDRAW_PX = 0.01

/** 線分を平行移動して [lo, hi] に収める移動量(1軸ぶん)。収まらない長さなら中央に置く。 */
function shiftInto(a: number, b: number, lo: number, hi: number): number {
  const low = lo - Math.min(a, b)
  const high = hi - Math.max(a, b)
  if (low > high) return (low + high) / 2
  return Math.min(Math.max(0, low), high)
}

/**
 * 画面上の線分 `base`→`tip` を平行移動だけで `area` の縁から `margin` 内側へ収めたときの `base` の行き先。
 * 収まっていれば(縁ちょうどを含む)同じ座標を返す。
 */
export function fitSegmentInRect(
  base: { x: number; y: number },
  tip: { x: number; y: number },
  area: ScreenRect,
  margin: number,
): { x: number; y: number } {
  return {
    x: base.x + shiftInto(base.x, tip.x, area.left + margin, area.right - margin),
    y: base.y + shiftInto(base.y, tip.y, area.top + margin, area.bottom - margin),
  }
}

function planeSpec(plane: BasePlaneName): (typeof BASE_PLANES)[number] {
  const spec = BASE_PLANES.find((candidate) => candidate.name === plane)
  if (!spec) throw new Error(`未知の基準平面: ${plane}`)
  return spec
}

/** 面ごとのジオメトリを位置と添字だけの1本へ(描く回数をボディあたり1回にする)。 */
function mergePositions(geometries: readonly THREE.BufferGeometry[]): THREE.BufferGeometry {
  let vertexCount = 0
  let indexCount = 0
  for (const geometry of geometries) {
    const count = geometry.getAttribute('position').count
    vertexCount += count
    indexCount += geometry.getIndex()?.count ?? count
  }
  const positions = new Float32Array(vertexCount * 3)
  const indices = new Uint32Array(indexCount)
  let vertexOffset = 0
  let indexOffset = 0
  for (const geometry of geometries) {
    const position = geometry.getAttribute('position')
    for (let at = 0; at < position.count; at += 1) {
      positions[(vertexOffset + at) * 3] = position.getX(at)
      positions[(vertexOffset + at) * 3 + 1] = position.getY(at)
      positions[(vertexOffset + at) * 3 + 2] = position.getZ(at)
    }
    const index = geometry.getIndex()
    const count = index?.count ?? position.count
    for (let at = 0; at < count; at += 1) {
      indices[indexOffset + at] = vertexOffset + (index ? index.getX(at) : at)
    }
    vertexOffset += position.count
    indexOffset += count
  }
  const merged = new THREE.BufferGeometry()
  merged.setAttribute('position', new THREE.BufferAttribute(positions, 3))
  merged.setIndex(new THREE.BufferAttribute(indices, 1))
  merged.computeBoundingSphere()
  return merged
}

export function createSectionView(deps: SectionViewDeps): SectionView {
  const group = new THREE.Group()
  group.visible = false

  let state: SectionState = { on: false, plane: 'XY', position: 0, inverted: false }
  let axis = 2
  let keepSign: 1 | -1 = -1
  const axisUnit = new THREE.Vector3(0, 0, 1)
  /** ハンドルの向き(切られる側)。 */
  const arrowDir = new THREE.Vector3(0, 0, 1)
  /** 内容の外接箱の中心を平面へ落とした点。ハンドルが画面に収まっていれば根元はここ。 */
  const home = new THREE.Vector3()
  /** ハンドルの根元(`place`)。 */
  const base = new THREE.Vector3()
  const content = new THREE.Box3()

  const plane = new THREE.Plane()
  const clipPlanes: THREE.Plane[] = []

  // ------------------------------------------------------------------ 切り口の判定メッシュ
  const stencilRoot = new THREE.Group()
  group.add(stencilRoot)
  const bodyGeometries = new Map<string, readonly THREE.BufferGeometry[]>()
  const stencilMeshes = new Map<string, { mesh: THREE.Mesh; cap: THREE.Mesh }>()
  const hiddenBodies = new Set<string>()
  const stencilMaterial = new THREE.MeshBasicMaterial({
    side: THREE.DoubleSide,
    colorWrite: false,
    depthWrite: false,
    depthTest: false,
    stencilWrite: true,
    stencilFunc: THREE.AlwaysStencilFunc,
    stencilWriteMask: 1,
    stencilFail: THREE.InvertStencilOp,
    stencilZFail: THREE.InvertStencilOp,
    stencilZPass: THREE.InvertStencilOp,
    clippingPlanes: clipPlanes,
  })

  function orderStencilPairs(): void {
    const step = (LAYER.sectionCap - LAYER.sectionStencil) / (2 * stencilMeshes.size + 1)
    let index = 0
    for (const { mesh, cap } of stencilMeshes.values()) {
      mesh.renderOrder = LAYER.sectionStencil + step * index++
      cap.renderOrder = LAYER.sectionStencil + step * index++
    }
  }

  function disposeStencil(bodyId: string): void {
    const entry = stencilMeshes.get(bodyId)
    if (!entry) return
    stencilRoot.remove(entry.mesh, entry.cap)
    entry.mesh.geometry.dispose()
    stencilMeshes.delete(bodyId)
    orderStencilPairs()
  }

  function buildStencil(bodyId: string): void {
    disposeStencil(bodyId)
    const geometries = bodyGeometries.get(bodyId)
    if (!geometries || geometries.length === 0) return
    const mesh = new THREE.Mesh(mergePositions(geometries), stencilMaterial)
    const cap = new THREE.Mesh(capGeometry, capMaterial)
    mesh.raycast = () => {}
    cap.raycast = () => {}
    mesh.visible = !hiddenBodies.has(bodyId)
    cap.visible = mesh.visible && hasContent()
    stencilRoot.add(mesh, cap)
    stencilMeshes.set(bodyId, { mesh, cap })
    orderStencilPairs()
  }

  // ------------------------------------------------------------------ 切り口の板・枠
  const cornerPositions = new Float32Array(12)
  const capGeometry = new THREE.BufferGeometry()
  capGeometry.setAttribute('position', new THREE.BufferAttribute(cornerPositions, 3))
  capGeometry.setAttribute('normal', new THREE.BufferAttribute(new Float32Array(12), 3))
  capGeometry.setIndex([0, 1, 2, 0, 2, 3])
  const capMaterial = new THREE.MeshLambertMaterial({
    color: SECTION_CAP_COLOR,
    side: THREE.DoubleSide,
    stencilWrite: true,
    stencilRef: 0,
    stencilFunc: THREE.NotEqualStencilFunc,
    stencilWriteMask: 1,
    stencilFuncMask: 1,
    // 遮蔽されて深度検査に落ちた画素も、次のボディを描く前に消す。
    stencilFail: THREE.ZeroStencilOp,
    stencilZFail: THREE.ZeroStencilOp,
    stencilZPass: THREE.ZeroStencilOp,
  })

  const frameGeometry = new THREE.BufferGeometry()
  frameGeometry.setAttribute('position', new THREE.BufferAttribute(cornerPositions, 3))
  const frameMaterial = withDepthBias(
    new THREE.LineBasicMaterial({ color: SECTION_FRAME_COLOR, transparent: true, depthWrite: false }),
    DEPTH_BIAS_LAYER.sectionFrame,
  )
  const frame = new THREE.LineLoop(frameGeometry, frameMaterial)
  frame.renderOrder = LAYER.sectionFrame
  frame.raycast = () => {}
  group.add(frame)

  // ------------------------------------------------------------------ ハンドル(矢印)
  const handle = new THREE.Group()
  handle.renderOrder = LAYER.sectionHandle
  const handleMaterial = new THREE.MeshBasicMaterial({
    color: SECTION_HANDLE_COLOR,
    // 指せるもの(A群)と同じく深度を見ない。透明の列へ入れるのは後から描く装飾に上書きさせないため。
    depthTest: false,
    depthWrite: false,
    transparent: true,
  })
  const shaftGeometry = new THREE.CylinderGeometry(
    SECTION_HANDLE.shaftRadius,
    SECTION_HANDLE.shaftRadius,
    SECTION_HANDLE.shaftLength,
    12,
  ).translate(0, SECTION_HANDLE.shaftLength / 2, 0)
  const coneGeometry = new THREE.ConeGeometry(SECTION_HANDLE.coneRadius, SECTION_HANDLE.coneLength, 16).translate(
    0,
    SECTION_HANDLE.shaftLength + SECTION_HANDLE.coneLength / 2,
    0,
  )
  for (const geometry of [shaftGeometry, coneGeometry]) {
    const mesh = new THREE.Mesh(geometry, handleMaterial)
    mesh.raycast = () => {}
    handle.add(mesh)
  }
  group.add(handle)

  let hovered = false
  /** `base` / `basePosition` は掴んだときの根元と位置(ドラッグ中の根元はその軸の上を動く)。 */
  let drag: { startS: number | null; startPosition: number; base: THREE.Vector3; basePosition: number } | null = null

  function applyHandleColor(): void {
    handleMaterial.color.setHex(
      hovered || drag !== null ? lighten(SECTION_HANDLE_COLOR, HOVER_LIGHTEN) : SECTION_HANDLE_COLOR,
    )
  }

  // ------------------------------------------------------------------ 状態の反映
  function signed(point: THREE.Vector3): number {
    return keepSign * (point.getComponent(axis) - state.position)
  }

  function keeps(point: THREE.Vector3): boolean {
    return !state.on || signed(point) >= 0
  }

  function hasContent(): boolean {
    return state.on && !content.isEmpty()
  }

  function rebuildShape(): void {
    const visible = hasContent()
    for (const [bodyId, entry] of stencilMeshes) entry.cap.visible = visible && !hiddenBodies.has(bodyId)
    frame.visible = visible
    handle.visible = visible
    if (!visible) return
    const spec = planeSpec(state.plane)
    const uAxis = spec.u.indexOf(1)
    const vAxis = spec.v.indexOf(1)
    const uMin = content.min.getComponent(uAxis)
    const uMax = content.max.getComponent(uAxis)
    const vMin = content.min.getComponent(vAxis)
    const vMax = content.max.getComponent(vAxis)
    const margin = Math.max(SECTION_FRAME_MARGIN_RATIO * Math.max(uMax - uMin, vMax - vMin), SECTION_FRAME_MARGIN_MIN_MM)
    const corners = [
      [uMin - margin, vMin - margin],
      [uMax + margin, vMin - margin],
      [uMax + margin, vMax + margin],
      [uMin - margin, vMax + margin],
    ]
    const normals = capGeometry.getAttribute('normal') as THREE.BufferAttribute
    const point = new THREE.Vector3()
    corners.forEach(([u, v], at) => {
      point.setComponent(uAxis, u)
      point.setComponent(vAxis, v)
      point.setComponent(axis, state.position)
      cornerPositions.set([point.x, point.y, point.z], at * 3)
      normals.setXYZ(at, axisUnit.x, axisUnit.y, axisUnit.z)
    })
    capGeometry.getAttribute('position').needsUpdate = true
    normals.needsUpdate = true
    capGeometry.computeBoundingSphere()
    frameGeometry.getAttribute('position').needsUpdate = true
    frameGeometry.computeBoundingSphere()

    content.getCenter(home)
    home.setComponent(axis, state.position)
    place(false)
    handle.quaternion.setFromUnitVectors(Y_AXIS, arrowDir)
  }

  function refresh(): void {
    const spec = planeSpec(state.plane)
    axis = spec.normal.indexOf(1)
    axisUnit.set(spec.normal[0], spec.normal[1], spec.normal[2])
    // 反転なしで消すのはホームビューのカメラがいる側
    const homeSide: 1 | -1 = HOME_VIEW_OFFSET.getComponent(axis) >= 0 ? 1 : -1
    keepSign = state.inverted ? homeSide : (-homeSide as 1 | -1)
    plane.normal.copy(axisUnit).multiplyScalar(keepSign)
    plane.constant = -keepSign * state.position
    arrowDir.copy(axisUnit).multiplyScalar(-keepSign)
    group.visible = state.on
    rebuildShape()
    deps.pickChanged()
  }

  // ------------------------------------------------------------------ ハンドルの当たりとドラッグ
  const scratchA = new THREE.Vector3()
  const scratchB = new THREE.Vector3()

  /** `at` での1画素ぶんの世界長さ(カメラの右方向に1mm動かして測る。透視でも正投影でも同じ式)。 */
  function worldPerPixelAt(at: THREE.Vector3): number | null {
    const right = scratchA.setFromMatrixColumn(deps.camera().matrixWorld, 0).normalize()
    const a = deps.project(at)
    const b = deps.project(scratchB.copy(at).add(right))
    if (a === null || b === null) return null
    const pixels = Math.hypot(b.x - a.x, b.y - a.y)
    return pixels > 1e-9 ? 1 / pixels : null
  }

  function handleSegment(): { a: { x: number; y: number }; b: { x: number; y: number }; scale: number } | null {
    if (!hasContent()) return null
    const scale = worldPerPixelAt(base)
    if (scale === null) return null
    const a = deps.project(base)
    const b = deps.project(scratchB.copy(base).addScaledVector(arrowDir, ARROW_PX * scale))
    if (a === null || b === null) return null
    return { a, b, scale }
  }

  /**
   * 根元を決め直す。`fit` なら矢印が `handleArea` に収まるよう寄せる(カメラを読むので毎フレームの `update` だけ)。
   * 寄せるのは `home` と同じ奥行きのまま画面上で平行移動する向きで、平面の上ではない。理由は docs/VIEWPORT.md「断面」。
   */
  function place(fit: boolean): void {
    if (drag !== null) base.copy(drag.base).addScaledVector(axisUnit, state.position - drag.basePosition)
    else if (fit) fitToArea()
    else base.copy(home)
    handle.position.copy(base)
  }

  const eye = new THREE.Vector3()
  const forward = new THREE.Vector3()
  const scratchC = new THREE.Vector3()
  const previousBase = new THREE.Vector3()

  function fitToArea(): void {
    const camera = deps.camera()
    eye.setFromMatrixPosition(camera.matrixWorld)
    forward.setFromMatrixColumn(camera.matrixWorld, 2).negate().normalize()
    const minDepth = camera.near * 2
    const maxDepth = camera.far / 2
    const homeDepth = scratchC.copy(home).sub(eye).dot(forward)
    // 透視でカメラの裏・手前すぎる根元は、同じ距離だけ前へ出す(横の位置は保つ)
    let depth =
      homeDepth >= minDepth && homeDepth <= maxDepth
        ? homeDepth
        : THREE.MathUtils.clamp(home.distanceTo(eye), minDepth, maxDepth)
    base.copy(home).addScaledVector(forward, depth - homeDepth)
    // カメラを向いた矢印の先が near を越えるなら、越えなくなるまで奥へ下げる(越えると先が切れ、射影できず掴めない)。
    // 先までの奥行きの差は、透視では根元の奥行きに比例し、正投影では一定。
    const lean = arrowDir.dot(forward)
    const scale = lean < 0 ? worldPerPixelAt(base) : null
    if (scale !== null) {
      const reach = -lean * ARROW_PX * scale
      if (depth - reach < minDepth) {
        const ratio = reach / depth
        const needed = 'isPerspectiveCamera' in camera ? (ratio < 1 ? minDepth / (1 - ratio) : depth) : minDepth + reach
        const next = Math.min(needed, maxDepth)
        base.addScaledVector(forward, next - depth)
        depth = next
      }
    }
    // 先に根元の点だけを範囲へ入れる。範囲の遠い外では透視で矢印の見かけが大きく歪み、その形で寄せると
    // 縁から離れすぎるか、反対側へ跳ねて収まらない。
    const area = deps.handleArea()
    const start = deps.project(base)
    if (start === null || !moveTo(fitSegmentInRect(start, start, area, SECTION_HANDLE.edgeMargin), depth)) return
    for (let step = 0; step < FIT_STEPS; step += 1) {
      const segment = handleSegment()
      if (segment === null) return
      const target = fitSegmentInRect(segment.a, segment.b, area, SECTION_HANDLE.edgeMargin)
      if (target.x === segment.a.x && target.y === segment.a.y) return
      if (!moveTo(target, depth)) return
    }
  }

  /** 根元を、画素 `target` を通るレイの上で奥行き `depth` の点へ。`fitToArea` が `eye` / `forward` を埋めてから呼ぶ。 */
  function moveTo(target: { x: number; y: number }, depth: number): boolean {
    const ray = deps.rayAt(target.x, target.y)
    const along = ray.direction.dot(forward)
    if (along <= 0) return false
    const originDepth = scratchC.copy(ray.origin).sub(eye).dot(forward)
    base.copy(ray.origin).addScaledVector(ray.direction, (depth - originDepth) / along)
    return true
  }

  function handleAt(offsetX: number, offsetY: number): boolean {
    const segment = handleSegment()
    if (segment === null) return false
    const { a, b } = segment
    return distSqPointSegment(offsetX, offsetY, a.x, a.y, b.x, b.y) <= SECTION_HANDLE.pickRadius ** 2
  }

  /** レイに最も近い、`origin` を通る法線軸上の点の座標(`origin` からの符号付き距離)。 */
  function axisParameter(ray: THREE.Ray, origin: THREE.Vector3): number | null {
    const w = scratchA.copy(ray.origin).sub(origin)
    const b = ray.direction.dot(axisUnit)
    const denominator = 1 - b * b
    if (denominator < DRAG_PARALLEL_LIMIT) return null
    return (axisUnit.dot(w) - b * ray.direction.dot(w)) / denominator
  }

  // ------------------------------------------------------------------ 公開
  return {
    object: group,
    clipPlanes,
    setState(next) {
      if (
        next.on === state.on &&
        next.plane === state.plane &&
        next.position === state.position &&
        next.inverted === state.inverted
      ) {
        return
      }
      const wasOn = state.on
      state = { ...next }
      if (state.on !== wasOn) {
        if (state.on) {
          clipPlanes.push(plane)
          for (const bodyId of bodyGeometries.keys()) buildStencil(bodyId)
        } else {
          clipPlanes.length = 0
          for (const bodyId of [...stencilMeshes.keys()]) disposeStencil(bodyId)
          drag = null
          applyHandleColor()
        }
      }
      refresh()
    },
    setContent(box) {
      if (box.equals(content)) return
      content.copy(box)
      rebuildShape()
    },
    setBody(bodyId, geometries) {
      bodyGeometries.set(bodyId, geometries)
      if (state.on) buildStencil(bodyId)
    },
    removeBody(bodyId) {
      bodyGeometries.delete(bodyId)
      hiddenBodies.delete(bodyId)
      disposeStencil(bodyId)
    },
    setBodyVisible(bodyId, visible) {
      if (visible) hiddenBodies.delete(bodyId)
      else hiddenBodies.add(bodyId)
      const entry = stencilMeshes.get(bodyId)
      if (entry) {
        entry.mesh.visible = visible
        entry.cap.visible = visible && hasContent()
      }
    },
    cut(ray) {
      if (!state.on) return 'kept'
      const originDistance = signed(ray.origin)
      const approach = keepSign * ray.direction.getComponent(axis)
      const t = Math.abs(approach) < 1e-12 ? -1 : -originDistance / approach
      if (t <= 0) return originDistance >= 0 ? 'kept' : 'cut'
      return { originKept: originDistance >= 0, t }
    },
    keeps,
    keepsFilter() {
      return state.on ? keeps : null
    },
    signedDistance() {
      return state.on ? signed : null
    },
    handleAt,
    pointerDown(offsetX, offsetY) {
      if (!handleAt(offsetX, offsetY)) return false
      const origin = base.clone()
      drag = {
        startS: axisParameter(deps.rayAt(offsetX, offsetY), origin),
        startPosition: state.position,
        base: origin,
        basePosition: state.position,
      }
      applyHandleColor()
      return true
    },
    pointerMove(offsetX, offsetY) {
      if (drag === null) return
      const s = axisParameter(deps.rayAt(offsetX, offsetY), drag.base)
      if (s === null) return
      if (drag.startS === null) {
        // 真正面から掴んだ: 動かせる角度になった所を起点にする(跳ばない)
        drag.startS = s
        drag.startPosition = state.position
        return
      }
      const position = drag.startPosition + (s - drag.startS)
      if (!Number.isFinite(position) || position === state.position) return
      state = { ...state, position }
      refresh()
      deps.onDrag(position)
    },
    pointerUp() {
      drag = null
      applyHandleColor()
    },
    dragging() {
      return drag !== null
    },
    setHover(next) {
      if (hovered === next) return
      hovered = next
      applyHandleColor()
    },
    update() {
      if (!handle.visible) return false
      // 描画より前に呼ばれ、カメラの行列は描画で初めて新しくなるので、先に更新してから読む(読まないと1フレーム遅れる)
      deps.camera().updateMatrixWorld()
      previousBase.copy(base)
      const previousScale = handle.scale.x
      place(true)
      const scale = worldPerPixelAt(base)
      if (scale === null) return false
      handle.scale.setScalar(scale)
      return base.distanceTo(previousBase) / scale > REDRAW_PX || Math.abs(previousScale - scale) * ARROW_PX > REDRAW_PX * scale
    },
    dispose() {
      for (const bodyId of [...stencilMeshes.keys()]) disposeStencil(bodyId)
      stencilMaterial.dispose()
      capGeometry.dispose()
      capMaterial.dispose()
      frameGeometry.dispose()
      frameMaterial.dispose()
      shaftGeometry.dispose()
      coneGeometry.dispose()
      handleMaterial.dispose()
    },
  }
}
