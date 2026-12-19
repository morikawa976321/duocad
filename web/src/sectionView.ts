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

import {
  arrowMovedOnScreen,
  arrowScreenSegment,
  createArrowMesh,
  fitArrowBase,
  hitsArrow,
  nearestAxisParameter,
  worldPerPixelOn,
  type ScreenRect,
} from './axisHandle'
import type { BasePlaneName } from './session'
import {
  BASE_PLANES,
  DEPTH_BIAS_LAYER,
  HOME_VIEW_OFFSET,
  LAYER,
  SECTION_CAP_COLOR,
  SECTION_FRAME_COLOR,
  SECTION_FRAME_MARGIN_MIN_MM,
  SECTION_FRAME_MARGIN_RATIO,
  withDepthBias,
} from './viewportConstants'
import type { SectionState } from './viewportTypes'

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
  const arrow = createArrowMesh(LAYER.sectionHandle)
  const handle = arrow.object
  group.add(handle)

  let hovered = false
  /** `base` / `basePosition` は掴んだときの根元と位置(ドラッグ中の根元はその軸の上を動く)。 */
  let drag: { startS: number | null; startPosition: number; base: THREE.Vector3; basePosition: number } | null = null

  function applyHandleColor(): void {
    arrow.setLit(hovered || drag !== null)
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
  function worldPerPixelAt(at: THREE.Vector3): number | null {
    return worldPerPixelOn(deps.camera(), deps.project, at)
  }

  function handleSegment(): { a: { x: number; y: number }; b: { x: number; y: number }; scale: number } | null {
    if (!hasContent()) return null
    const scale = worldPerPixelAt(base)
    if (scale === null) return null
    const segment = arrowScreenSegment(deps.project, base, arrowDir, scale)
    return segment === null ? null : { ...segment, scale }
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

  const previousBase = new THREE.Vector3()

  function fitToArea(): void {
    const view = { camera: deps.camera(), rayAt: deps.rayAt, project: deps.project }
    fitArrowBase(base, home, arrowDir, view, deps.handleArea())
  }

  function handleAt(offsetX: number, offsetY: number): boolean {
    const segment = handleSegment()
    if (segment === null) return false
    return hitsArrow(segment, offsetX, offsetY)
  }

  function axisParameter(ray: THREE.Ray, origin: THREE.Vector3): number | null {
    return nearestAxisParameter(ray, origin, axisUnit)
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
      return arrowMovedOnScreen(previousBase, base, previousScale, scale)
    },
    dispose() {
      for (const bodyId of [...stencilMeshes.keys()]) disposeStencil(bodyId)
      stencilMaterial.dispose()
      capGeometry.dispose()
      capMaterial.dispose()
      frameGeometry.dispose()
      frameMaterial.dispose()
      arrow.dispose()
    },
  }
}
