/**
 * 押し出し・フィレットの操作中に出す矢印のハンドル(issue #356)。掴んで動かすと距離・半径が変わる。
 * 見た目・画面上の寸法・当たり・ドラッグ量の求め方は断面と共有(`axisHandle.ts`)、ドラッグ量から値への規則は
 * `commands/handleValue.ts`。状態の正は数値欄で、ここは写すだけ(動かした値は `onDrag` で返し、欄から戻ってくる)。
 *
 * 置き場は「値0の点 `origin` + 値の正の向き `axis` × 値」。根元が値と一緒に動くので、掴んだ所がカーソルの下に残る。
 * 画面に収まらなければ断面と同じく寄せる(`fitArrowBase`)。置き場の求め方(重心・法線・二等分)は
 * docs/VIEWPORT.md「押し出し・フィレットの矢印」。
 */
import * as THREE from 'three'

import {
  arrowMovedOnScreen,
  arrowScreenSegment,
  createArrowMesh,
  createAxisDrag,
  fitArrowBase,
  hitsArrow,
  worldPerPixelOn,
  type AxisDrag,
  type ProjectToScreen,
  type ScreenRect,
} from './axisHandle'
import type { BodyMesh, FaceSpan } from './bodyMesh'
import { draggedHandleValue, type FeatureHandleSpec } from './commands/handleValue'
import { frameVector } from './planeMath'
import type { SelectionRef } from './session'
import type { SketchScene } from './sketchLayer'
import { LAYER } from './viewportConstants'

/** 矢印の置き場。値0のときの根元と、値が増える向き(単位ベクトル)。 */
export interface HandleAnchor {
  origin: THREE.Vector3
  axis: THREE.Vector3
}

export interface FeatureHandleDeps {
  /** その画素を通るレイ。使い回しの実体なので受け取ったらすぐ読む。 */
  rayAt(offsetX: number, offsetY: number): THREE.Ray
  camera(): THREE.PerspectiveCamera | THREE.OrthographicCamera
  project: ProjectToScreen
  /** 矢印を収める範囲。浮いているパネルに覆われて掴めない所は外してある。 */
  handleArea(): ScreenRect
  /** 対象(選んだ面・領域・辺)から置き場を求める。形がまだ届いていない・求まらないなら null(矢印を出さない)。 */
  anchorOf(spec: FeatureHandleSpec): HandleAnchor | null
  /** 矢印のドラッグで値が変わった。 */
  onDrag(value: number): void
  /** 「何が指せるか」が変わった(viewport のホバーの世代番号を進める)。 */
  pickChanged(): void
}

export interface FeatureHandle {
  readonly object: THREE.Group
  setSpec(spec: FeatureHandleSpec | null): void
  /** 置き場の元(ボディ・辺・スケッチ)が変わった。次の `update` で置き直す。 */
  geometryChanged(): void
  handleAt(offsetX: number, offsetY: number): boolean
  /** 矢印の上なら掴んで true。 */
  pointerDown(offsetX: number, offsetY: number): boolean
  pointerMove(offsetX: number, offsetY: number): void
  pointerUp(): void
  dragging(): boolean
  setHover(hovered: boolean): void
  /** 毎フレーム。置き場の求め直し、矢印の見かけの大きさを画素で保つことと画面に収めること。描き直しが要るほど動いたら true。 */
  update(): boolean
  dispose(): void
}

/** 対象の同一性の鍵(値だけが変わったときは置き場を求め直さない)。 */
function targetsKey(spec: FeatureHandleSpec): string {
  return `${spec.kind}|${spec.targets.map((ref) => JSON.stringify(ref)).join(';')}`
}

export function createFeatureHandle(deps: FeatureHandleDeps): FeatureHandle {
  const arrow = createArrowMesh(LAYER.featureHandle)
  const object = arrow.object
  object.visible = false

  let spec: FeatureHandleSpec | null = null
  let key = ''
  let anchor: HandleAnchor | null = null
  let anchorStale = false
  /** 矢印が表している値(欄が空・読めないときは0の位置に置く)。 */
  let value = 0
  /** 値の置き場。矢印が画面に収まっていれば根元はここ。 */
  const home = new THREE.Vector3()
  /** 矢印の根元。 */
  const base = new THREE.Vector3()
  const direction = new THREE.Vector3()
  const previousBase = new THREE.Vector3()
  let hovered = false
  /** `base` は掴んだときの根元(ドラッグ中の根元はその軸の上を値の差だけ動く)。 */
  let drag: { axis: AxisDrag; startValue: number; base: THREE.Vector3 } | null = null

  function applyLit(): void {
    arrow.setLit(hovered || drag !== null)
  }

  /** 根元を決め直す。`fit` なら画面に収める(カメラを読むので毎フレームの `update` だけ)。 */
  function position(fit: boolean): void {
    if (spec === null || anchor === null) return
    home.copy(anchor.origin).addScaledVector(anchor.axis, value)
    direction.copy(anchor.axis).multiplyScalar(spec.kind === 'extrude' && value < 0 ? -1 : 1)
    if (drag !== null) base.copy(drag.base).addScaledVector(anchor.axis, value - drag.startValue)
    else if (fit) fitArrowBase(base, home, direction, { camera: deps.camera(), rayAt: deps.rayAt, project: deps.project }, deps.handleArea())
    else base.copy(home)
    arrow.place(base, direction)
  }

  /** 値・対象が変わった。 */
  function place(): void {
    position(false)
    object.visible = spec !== null && anchor !== null
    deps.pickChanged()
  }

  function resolve(): void {
    anchorStale = false
    anchor = spec === null ? null : deps.anchorOf(spec)
    if (anchor === null) drag = null
    place()
    applyLit()
  }

  function segment(): { a: { x: number; y: number }; b: { x: number; y: number } } | null {
    if (!object.visible) return null
    const scale = worldPerPixelOn(deps.camera(), deps.project, base)
    return scale === null ? null : arrowScreenSegment(deps.project, base, direction, scale)
  }

  function handleAt(offsetX: number, offsetY: number): boolean {
    const hit = segment()
    return hit !== null && hitsArrow(hit, offsetX, offsetY)
  }

  return {
    object,
    setSpec(next) {
      if (next === null) {
        if (spec === null) return
        spec = null
        key = ''
        drag = null
        resolve()
        return
      }
      const nextKey = targetsKey(next)
      const nextValue = next.value ?? 0
      if (spec !== null && nextKey === key) {
        spec = next
        // ドラッグ中は手元の値が正(欄から戻ってくるのは自分が送った値で、届くのは遅れる)。
        if (drag !== null || nextValue === value) return
        value = nextValue
        place()
        return
      }
      spec = next
      key = nextKey
      value = nextValue
      drag = null
      resolve()
    },
    geometryChanged() {
      if (spec !== null) anchorStale = true
    },
    handleAt,
    pointerDown(offsetX, offsetY) {
      if (anchor === null || !handleAt(offsetX, offsetY)) return false
      drag = { axis: createAxisDrag(base, anchor.axis, deps.rayAt(offsetX, offsetY)), startValue: value, base: base.clone() }
      applyLit()
      return true
    },
    pointerMove(offsetX, offsetY) {
      if (drag === null || spec === null) return
      const delta = drag.axis.delta(deps.rayAt(offsetX, offsetY))
      if (delta === null) return
      const next = draggedHandleValue(spec.kind, drag.startValue, delta)
      if (next === null || next === value) return
      value = next
      place()
      deps.onDrag(next)
    },
    pointerUp() {
      drag = null
      applyLit()
    },
    dragging() {
      return drag !== null
    },
    setHover(next) {
      if (hovered === next) return
      hovered = next
      applyLit()
    },
    update() {
      if (anchorStale) resolve()
      if (!object.visible) return false
      // 描画より前に呼ばれ、カメラの行列は描画で初めて新しくなるので、先に更新してから読む(読まないと1フレーム遅れる)
      const camera = deps.camera()
      camera.updateMatrixWorld()
      previousBase.copy(base)
      const previousScale = object.scale.x
      position(true)
      const scale = worldPerPixelOn(camera, deps.project, base)
      if (scale === null) return false
      object.scale.setScalar(scale)
      return arrowMovedOnScreen(previousBase, base, previousScale, scale)
    },
    dispose() {
      arrow.dispose()
    },
  }
}

// ------------------------------------------------------------------ 置き場の求め方(viewport が形を渡して呼ぶ)

/** 三角形の集まり。`indices` は3つで1枚、`positions` は xyz の並び、`matrix` は位置を世界座標へ移す行列。 */
export interface TriangleSet {
  positions: ArrayLike<number>
  indices: ArrayLike<number>
  matrix: THREE.Matrix4
}

const va = new THREE.Vector3()
const vb = new THREE.Vector3()
const vc = new THREE.Vector3()
const edgeAB = new THREE.Vector3()
const edgeAC = new THREE.Vector3()

/**
 * 面積で重みを付けた重心と法線(法線の向きは三角形の巻き向き。コアの `kernel.tessellate` は外向きに揃えて配る)。
 * 頂点の平均にしないのは、細かく割られた所(曲がった縁の近く)へ重心が寄るため。面積が0なら null。
 */
export function areaCentroidNormal(sets: readonly TriangleSet[]): { center: THREE.Vector3; normal: THREE.Vector3 } | null {
  const center = new THREE.Vector3()
  const normal = new THREE.Vector3()
  let area = 0
  for (const { positions, indices, matrix } of sets) {
    for (let at = 0; at + 2 < indices.length; at += 3) {
      va.fromArray(positions, indices[at] * 3).applyMatrix4(matrix)
      vb.fromArray(positions, indices[at + 1] * 3).applyMatrix4(matrix)
      vc.fromArray(positions, indices[at + 2] * 3).applyMatrix4(matrix)
      const cross = edgeAB.subVectors(vb, va).cross(edgeAC.subVectors(vc, va))
      const twice = cross.length()
      if (twice === 0) continue
      normal.add(cross)
      center.addScaledVector(va.add(vb).add(vc), twice / 6)
      area += twice / 2
    }
  }
  if (area === 0 || normal.lengthSq() === 0) return null
  return { center: center.divideScalar(area), normal: normal.normalize() }
}

/** 1面ぶんの三角形(位置は `nearestFacesBisector` に渡す点と同じ座標系)。`sphere` があれば遠い面を飛ばす。 */
export interface FaceTriangles {
  positions: ArrayLike<number>
  indices: ArrayLike<number>
  sphere?: THREE.Sphere
}

const triangle = new THREE.Triangle()
const closest = new THREE.Vector3()

/**
 * `point` に近い順の2面の、それぞれ最寄りの三角形の法線(巻き向き=外向き)を足した向き(単位ベクトル)。
 * 辺の上の点なら辺を挟む2面が距離ほぼ0で先に来るので、2面の外向きの法線の二等分になる(フィレットの矢印の向き)。
 * 面が1つならその面の法線。打ち消し合う(2面が背中合わせ)・面が無いなら null。
 */
export function nearestFacesBisector(point: THREE.Vector3, faces: readonly FaceTriangles[]): THREE.Vector3 | null {
  const best: Array<{ distance: number; normal: THREE.Vector3 }> = []
  const cutoff = (): number => (best.length < 2 ? Infinity : best[1].distance)
  for (const { positions, indices, sphere } of faces) {
    if (sphere !== undefined && sphere.distanceToPoint(point) > cutoff()) continue
    let faceDistance = Infinity
    const faceNormal = new THREE.Vector3()
    for (let at = 0; at + 2 < indices.length; at += 3) {
      triangle.a.fromArray(positions, indices[at] * 3)
      triangle.b.fromArray(positions, indices[at + 1] * 3)
      triangle.c.fromArray(positions, indices[at + 2] * 3)
      const distance = triangle.closestPointToPoint(point, closest).distanceTo(point)
      if (distance >= faceDistance || triangle.getArea() === 0) continue
      faceDistance = distance
      triangle.getNormal(faceNormal)
    }
    if (faceDistance === Infinity) continue
    best.push({ distance: faceDistance, normal: faceNormal })
    best.sort((left, right) => left.distance - right.distance)
    best.length = Math.min(best.length, 2)
  }
  if (best.length === 0) return null
  const sum = best.reduce((total, entry) => total.add(entry.normal), new THREE.Vector3())
  return sum.lengthSq() < 1e-12 ? null : sum.normalize()
}

function isFaceRef(ref: SelectionRef): ref is { body: string; kind: 'face'; index: number } {
  return 'kind' in ref && ref.kind === 'face'
}

function isEdgeRef(ref: SelectionRef): ref is { body: string; kind: 'edge'; index: number } {
  return 'kind' in ref && ref.kind === 'edge'
}

function isRegionRef(ref: SelectionRef): ref is { sketch: string; index: number } {
  return 'sketch' in ref && !('entity' in ref)
}

/** 置き場を測る元(viewport が持っている、いま描いている形)。 */
export interface AnchorSources {
  body(bodyId: string): BodyMesh | undefined
  /** 辺の折れ線の道のりの `fraction` の位置。辺がまだ届いていなければ null。 */
  edgePoint(bodyId: string, edgeIndex: number, fraction: number): THREE.Vector3 | null
  sketch(sketchId: string): Pick<SketchScene, 'frame' | 'regionMeshes'> | undefined
}

/** ボディの1面ぶんの三角形の添字(まとめた添字配列の一部。書き換えない)。 */
function faceIndices(body: BodyMesh, span: FaceSpan): ArrayLike<number> | null {
  const indices = body.mesh.geometry.getIndex()?.array
  return indices === undefined ? null : indices.subarray(span.triangleStart * 3, (span.triangleStart + span.triangleCount) * 3)
}

/**
 * 矢印の置き場。形がまだ届いていない・求まらないなら null。
 * 押し出し: 選んだ面・領域を合わせた面積重心。正の向きは面なら外向きの法線、領域ならスケッチの法線(コアの距離の符号と同じ)。
 * フィレット: 1本目の辺の道のりの中点。正の向きは辺を挟む2面の外向きの法線の二等分。
 */
export function featureAnchor(spec: FeatureHandleSpec, sources: AnchorSources): HandleAnchor | null {
  if (spec.kind === 'fillet') {
    const edge = spec.targets.find(isEdgeRef)
    const body = edge === undefined ? undefined : sources.body(edge.body)
    const point = edge === undefined ? null : sources.edgePoint(edge.body, edge.index, 0.5)
    if (body === undefined || point === null) return null
    const positions = body.mesh.geometry.getAttribute('position').array
    const faces: FaceTriangles[] = []
    for (const span of body.faces) {
      const indices = faceIndices(body, span)
      if (indices !== null) faces.push({ positions, indices, sphere: span.sphere })
    }
    const local = point.clone().applyMatrix4(body.mesh.matrixWorld.clone().invert())
    const axis = nearestFacesBisector(local, faces)
    return axis === null ? null : { origin: point, axis: axis.transformDirection(body.mesh.matrixWorld) }
  }
  const sets: TriangleSet[] = []
  let sketchNormal: THREE.Vector3 | null = null
  for (const ref of spec.targets) {
    if (isRegionRef(ref)) {
      const scene = sources.sketch(ref.sketch)
      const mesh = scene?.regionMeshes.find((candidate) => candidate.userData.regionIndex === ref.index)
      const indices = mesh?.geometry.getIndex()?.array
      if (scene === undefined || mesh === undefined || indices === undefined) return null
      sets.push({ positions: mesh.geometry.getAttribute('position').array, indices, matrix: mesh.matrixWorld })
      sketchNormal = frameVector(scene.frame.normal).normalize()
    } else if (isFaceRef(ref)) {
      const body = sources.body(ref.body)
      const span = body?.faceOf(ref.index)
      const indices = body === undefined || span === undefined ? null : faceIndices(body, span)
      if (body === undefined || indices === null) return null
      sets.push({ positions: body.mesh.geometry.getAttribute('position').array, indices, matrix: body.mesh.matrixWorld })
    } else {
      return null
    }
  }
  const measured = areaCentroidNormal(sets)
  return measured === null ? null : { origin: measured.center, axis: sketchNormal ?? measured.normal }
}
