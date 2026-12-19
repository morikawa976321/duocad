/**
 * 軸に沿って掴んで動かす矢印のハンドル。断面(`sectionView.ts`)と押し出し・フィレット(`featureHandle.ts`)が共有する:
 * 見た目・画面上の寸法・ホバーの明るさ・当たり・ドラッグ量の求め方をここで揃える。置き場と値の意味は使う側が持つ。
 * 判断の理由は docs/VIEWPORT.md「断面」「押し出し・フィレットの矢印」。
 */
import * as THREE from 'three'

import { distSqPointSegment } from './screenPick'
import { HOVER_LIGHTEN, SECTION_HANDLE, SECTION_HANDLE_COLOR, lighten } from './viewportConstants'

export type ScreenPoint = { x: number; y: number }
/** 世界座標 → コンテナ内の画素。カメラの裏だけ null(画面外でも返す)。 */
export type ProjectToScreen = (point: THREE.Vector3) => ScreenPoint | null

const Y_AXIS = new THREE.Vector3(0, 1, 0)
/** 視線と軸のなす角がこれより浅いとドラッグ量が発散するので、その間は動かさない(sin²。約6度)。 */
const DRAG_PARALLEL_LIMIT = 0.01
/** 根元から円錐の先までの画面上の長さ[px]。 */
const ARROW_LENGTH_PX = SECTION_HANDLE.shaftLength + SECTION_HANDLE.coneLength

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
