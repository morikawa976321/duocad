/**
 * 軸に沿って掴んで動かす矢印のハンドル。断面(`sectionView.ts`)と押し出し・フィレット(`featureHandle.ts`)が共有する:
 * 見た目・画面上の寸法・ホバーの明るさ・当たり・画面に収める寄せ方・ドラッグ量の求め方をここで揃える。
 * 置き場と値の意味は使う側が持つ。判断の理由は docs/VIEWPORT.md「断面」「押し出し・フィレットの矢印」。
 */
import * as THREE from 'three'

import { distSqPointSegment } from './screenPick'
import { HOVER_LIGHTEN, SECTION_HANDLE, SECTION_HANDLE_COLOR, lighten } from './viewportConstants'

export type ScreenPoint = { x: number; y: number }
/** 世界座標 → コンテナ内の画素。カメラの裏だけ null(画面外でも返す)。 */
export type ProjectToScreen = (point: THREE.Vector3) => ScreenPoint | null

/** コンテナ内の画素の矩形(左上原点)。 */
export interface ScreenRect {
  left: number
  top: number
  right: number
  bottom: number
}

const Y_AXIS = new THREE.Vector3(0, 1, 0)
/** 視線と軸のなす角がこれより浅いとドラッグ量が発散するので、その間は動かさない(sin²。約6度)。 */
const DRAG_PARALLEL_LIMIT = 0.01
/** 根元から円錐の先までの画面上の長さ[px]。 */
const ARROW_LENGTH_PX = SECTION_HANDLE.shaftLength + SECTION_HANDLE.coneLength
/** 寄せ直す回数の上限。透視では寄せた先で矢印の画面上の向きが少し変わるので、1回では縁に掛かることがある。 */
const FIT_STEPS = 4
/** 毎フレームの寄せ直しで、これより動いたら描き直させる[px]。カメラの行列の 1e-8 ほどの揺れでは描き直さない。 */
const REDRAW_PX = 0.01

export interface ArrowMesh {
  /** 根元が原点・+Y 向きの矢印。`scale` に1画素ぶんの世界長さを入れると画面上の寸法が `SECTION_HANDLE` になる。 */
  readonly object: THREE.Group
  /** 根元と向き(単位ベクトル)を置く。 */
  place(base: THREE.Vector3, direction: THREE.Vector3): void
  /** ホバー中・ドラッグ中は明るくする。 */
  setLit(lit: boolean): void
  dispose(): void
}

export function createArrowMesh(renderOrder: number): ArrowMesh {
  const object = new THREE.Group()
  object.renderOrder = renderOrder
  const material = new THREE.MeshBasicMaterial({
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
    const mesh = new THREE.Mesh(geometry, material)
    mesh.raycast = () => {}
    object.add(mesh)
  }
  return {
    object,
    place(base, direction) {
      object.position.copy(base)
      object.quaternion.setFromUnitVectors(Y_AXIS, direction)
    },
    setLit(lit) {
      material.color.setHex(lit ? lighten(SECTION_HANDLE_COLOR, HOVER_LIGHTEN) : SECTION_HANDLE_COLOR)
    },
    dispose() {
      shaftGeometry.dispose()
      coneGeometry.dispose()
      material.dispose()
    },
  }
}

const rightScratch = new THREE.Vector3()
const pointScratch = new THREE.Vector3()

/** `at` での1画素ぶんの世界長さ(カメラの右方向に1mm動かして測る。透視でも正投影でも同じ式)。 */
export function worldPerPixelOn(camera: THREE.Camera, project: ProjectToScreen, at: THREE.Vector3): number | null {
  const right = rightScratch.setFromMatrixColumn(camera.matrixWorld, 0).normalize()
  const a = project(at)
  const b = project(pointScratch.copy(at).add(right))
  if (a === null || b === null) return null
  const pixels = Math.hypot(b.x - a.x, b.y - a.y)
  return pixels > 1e-9 ? 1 / pixels : null
}

/** 矢印(根元 → 円錐の先)の画面上の線分。どちらかの端がカメラの裏なら null。 */
export function arrowScreenSegment(
  project: ProjectToScreen,
  base: THREE.Vector3,
  direction: THREE.Vector3,
  worldPerPixel: number,
): { a: ScreenPoint; b: ScreenPoint } | null {
  const a = project(base)
  const b = project(pointScratch.copy(base).addScaledVector(direction, ARROW_LENGTH_PX * worldPerPixel))
  return a === null || b === null ? null : { a, b }
}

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
export function fitSegmentInRect(base: ScreenPoint, tip: ScreenPoint, area: ScreenRect, margin: number): ScreenPoint {
  return {
    x: base.x + shiftInto(base.x, tip.x, area.left + margin, area.right - margin),
    y: base.y + shiftInto(base.y, tip.y, area.top + margin, area.bottom - margin),
  }
}

/** 矢印を画面に収めるために読むもの。 */
export interface ArrowView {
  camera: THREE.PerspectiveCamera | THREE.OrthographicCamera
  /** その画素を通るレイ。使い回しの実体なので受け取ったらすぐ読む。 */
  rayAt(offsetX: number, offsetY: number): THREE.Ray
  project: ProjectToScreen
}

const eye = new THREE.Vector3()
const forward = new THREE.Vector3()
const depthScratch = new THREE.Vector3()

/**
 * 根元が `home`・向きが `direction` の矢印が `area` に収まるよう寄せた根元を `out` へ書く(収まっていれば `home` のまま)。
 * 寄せるのは `home` と同じ奥行きのまま画面上で平行移動する向きで、軸や平面の上ではない。理由は docs/VIEWPORT.md「断面」。
 * カメラの行列は呼び手が新しくしておく。
 */
export function fitArrowBase(
  out: THREE.Vector3,
  home: THREE.Vector3,
  direction: THREE.Vector3,
  view: ArrowView,
  area: ScreenRect,
): void {
  const { camera, project } = view
  eye.setFromMatrixPosition(camera.matrixWorld)
  forward.setFromMatrixColumn(camera.matrixWorld, 2).negate().normalize()
  const minDepth = camera.near * 2
  const maxDepth = camera.far / 2
  const homeDepth = depthScratch.copy(home).sub(eye).dot(forward)
  // 透視でカメラの裏・手前すぎる根元は、同じ距離だけ前へ出す(横の位置は保つ)
  let depth =
    homeDepth >= minDepth && homeDepth <= maxDepth
      ? homeDepth
      : THREE.MathUtils.clamp(home.distanceTo(eye), minDepth, maxDepth)
  out.copy(home).addScaledVector(forward, depth - homeDepth)
  // カメラを向いた矢印の先が near を越えるなら、越えなくなるまで奥へ下げる(越えると先が切れ、射影できず掴めない)。
  // 先までの奥行きの差は、透視では根元の奥行きに比例し、正投影では一定。
  const lean = direction.dot(forward)
  const leanScale = lean < 0 ? worldPerPixelOn(camera, project, out) : null
  if (leanScale !== null) {
    const reach = -lean * ARROW_LENGTH_PX * leanScale
    if (depth - reach < minDepth) {
      const ratio = reach / depth
      const needed = 'isPerspectiveCamera' in camera ? (ratio < 1 ? minDepth / (1 - ratio) : depth) : minDepth + reach
      const next = Math.min(needed, maxDepth)
      out.addScaledVector(forward, next - depth)
      depth = next
    }
  }
  // 根元を、画素 `target` を通るレイの上で奥行き `depth` の点へ。
  const moveTo = (target: ScreenPoint): boolean => {
    const ray = view.rayAt(target.x, target.y)
    const along = ray.direction.dot(forward)
    if (along <= 0) return false
    const originDepth = depthScratch.copy(ray.origin).sub(eye).dot(forward)
    out.copy(ray.origin).addScaledVector(ray.direction, (depth - originDepth) / along)
    return true
  }
  // 先に根元の点だけを範囲へ入れる。範囲の遠い外では透視で矢印の見かけが大きく歪み、その形で寄せると
  // 縁から離れすぎるか、反対側へ跳ねて収まらない。
  const start = project(out)
  if (start === null || !moveTo(fitSegmentInRect(start, start, area, SECTION_HANDLE.edgeMargin))) return
  for (let step = 0; step < FIT_STEPS; step += 1) {
    const scale = worldPerPixelOn(camera, project, out)
    const segment = scale === null ? null : arrowScreenSegment(project, out, direction, scale)
    if (segment === null) return
    const target = fitSegmentInRect(segment.a, segment.b, area, SECTION_HANDLE.edgeMargin)
    if (target.x === segment.a.x && target.y === segment.a.y) return
    if (!moveTo(target)) return
  }
}

/** 毎フレームの置き直しで、描き直しが要るほど矢印が動いた・大きさが変わったか(`scale` は1画素ぶんの世界長さ)。 */
export function arrowMovedOnScreen(
  previousBase: THREE.Vector3,
  base: THREE.Vector3,
  previousScale: number,
  scale: number,
): boolean {
  return (
    base.distanceTo(previousBase) / scale > REDRAW_PX ||
    Math.abs(previousScale - scale) * ARROW_LENGTH_PX > REDRAW_PX * scale
  )
}

/** 画面の点が矢印の当たり(線分のまわり `SECTION_HANDLE.pickRadius` の筒)に入るか。 */
export function hitsArrow(segment: { a: ScreenPoint; b: ScreenPoint }, x: number, y: number): boolean {
  const { a, b } = segment
  return distSqPointSegment(x, y, a.x, a.y, b.x, b.y) <= SECTION_HANDLE.pickRadius ** 2
}

const offsetScratch = new THREE.Vector3()

/**
 * レイに最も近い、`origin` を通る `axis`(単位ベクトル)上の点の座標(`origin` からの符号付き距離)。
 * 視線と軸がほぼ平行なら null(ドラッグ量が発散する)。
 */
export function nearestAxisParameter(ray: THREE.Ray, origin: THREE.Vector3, axis: THREE.Vector3): number | null {
  const w = offsetScratch.copy(ray.origin).sub(origin)
  const b = ray.direction.dot(axis)
  const denominator = 1 - b * b
  if (denominator < DRAG_PARALLEL_LIMIT) return null
  return (axis.dot(w) - b * ray.direction.dot(w)) / denominator
}

export interface AxisDrag {
  /** 掴んだ所から軸の正の向きへの移動量[mm]。動かさない(視線と軸がほぼ平行・起点を決め直した)なら null。 */
  delta(ray: THREE.Ray): number | null
}

/**
 * `origin` を通る `axis` に沿ったドラッグ。`ray` は掴んだ画素のレイ。
 * 真正面から掴んだ(視線と軸がほぼ平行)ときは、動かせる角度になった所を起点にする(値が跳ばない)。
 */
export function createAxisDrag(origin: THREE.Vector3, axis: THREE.Vector3, ray: THREE.Ray): AxisDrag {
  const fixedOrigin = origin.clone()
  const fixedAxis = axis.clone().normalize()
  let start = nearestAxisParameter(ray, fixedOrigin, fixedAxis)
  return {
    delta(next) {
      const s = nearestAxisParameter(next, fixedOrigin, fixedAxis)
      if (s === null) return null
      if (start === null) {
        start = s
        return null
      }
      return s - start
    },
  }
}
