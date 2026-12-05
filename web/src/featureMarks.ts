/**
 * ホバー中・選択中の辺と頂点の描画(`solidFeatures.ts` が何を描くかを決め、ここは描き方だけを持つ)。
 *
 * 1つの印を複数の描画で重ねる: 隠れた部分(手前に何かある所)は細く薄く、見えている部分は暗い縁 → 本体 → (ホバー中の
 * 選択済みだけ)芯。縁があるので、明るい面・橙に塗った選択面・色つきの軸線の上でも輪郭が残る。
 *
 * 辺は状態ごとに全部の折れ線を1つのジオメトリへまとめる(フィレット対象を一括で選んでも描画呼び出しが増えない)。
 * まとめるので、縁は全部引いてから本体を引け、辺どうしの継ぎ目に縁の切れ込みが出ない。
 */
import * as THREE from 'three'
import { LineMaterial } from 'three/examples/jsm/lines/LineMaterial.js'
import { LineSegments2 } from 'three/examples/jsm/lines/LineSegments2.js'
import { LineSegmentsGeometry } from 'three/examples/jsm/lines/LineSegmentsGeometry.js'

import { withLineDepthBias } from './sketchLine'
import {
  DEPTH_BIAS_LAYER, FEATURE_MARK_CASING_COLOR, FEATURE_MARK_CASING_PX, FEATURE_MARK_CORE_PX, FEATURE_MARK_HIDDEN_OPACITY,
  FEATURE_MARK_HIDDEN_PX, FEATURE_MARK_WIDTH_PX, HIGHLIGHT_COLOR, HOVER_LIGHTEN, LAYER, PICK_EDGE_COLOR, VERTEX_MARK_PX,
  lighten, withDepthBias,
} from './viewportConstants'

/** `hover`=カーソルの下だけ、`selected`=選択だけ、`both`=選択済みがカーソルの下。 */
export type MarkState = 'hover' | 'selected' | 'both'

const STATES: readonly MarkState[] = ['selected', 'hover', 'both']

const HOVER_COLOR = lighten(PICK_EDGE_COLOR, HOVER_LIGHTEN)

/** 印の本体の色(16進)。 */
export function markColor(state: MarkState): number {
  return state === 'hover' ? HOVER_COLOR : HIGHLIGHT_COLOR
}

export interface FeatureMarks {
  /** `scene` へ足すのは呼び出し側。 */
  object: THREE.Group
  /** 状態ごとの折れ線(xyz の並び)を差し替える。同じ配列の並びなら作り直さない。 */
  setEdges(polylines: Record<MarkState, Float32Array[]>): void
  setVertices(points: Record<MarkState, THREE.Vector3[]>): void
  dispose(): void
}

/** 折れ線の束を線分の並び(1区間=6要素)にする。 */
function segmentsOf(polylines: Float32Array[]): Float32Array {
  let total = 0
  for (const points of polylines) total += Math.max(0, Math.floor(points.length / 3) - 1) * 6
  const out = new Float32Array(total)
  let at = 0
  for (const points of polylines) {
    for (let from = 0; from + 5 < points.length; from += 3) {
      out.set(points.subarray(from, from + 6), at)
      at += 6
    }
  }
  return out
}

interface Pass {
  /** `LAYER.featureMark` の中の順序。 */
  order: number
  material: THREE.Material
}

export function createFeatureMarks(clippingPlanes: THREE.Plane[]): FeatureMarks {
  const object = new THREE.Group()
  const materials: THREE.Material[] = []
  const own = <T extends THREE.Material>(material: T): T => {
    materials.push(material)
    return material
  }

  // **全部を透明の側で描く**: グリッド・軸線・原点ギズモは透明の側にあり、不透明の側に置くと後から上塗りされる
  // (床に接した辺の強調が格子や軸の色になる)。
  function lineMaterial(color: number, linewidth: number, opacity = 1): LineMaterial {
    return own(
      withLineDepthBias(
        new LineMaterial({ color, linewidth, opacity, transparent: true, clippingPlanes }),
        DEPTH_BIAS_LAYER.featureMark,
      ),
    )
  }
  function hiddenLineMaterial(color: number): LineMaterial {
    const material = lineMaterial(color, FEATURE_MARK_HIDDEN_PX, FEATURE_MARK_HIDDEN_OPACITY)
    material.depthFunc = THREE.GreaterDepth
    return material
  }
  function pointMaterial(color: number, size: number, opacity = 1): THREE.PointsMaterial {
    return own(
      withDepthBias(
        new THREE.PointsMaterial({
          color, size, opacity, sizeAttenuation: false, transparent: true, depthWrite: false, clippingPlanes,
        }),
        DEPTH_BIAS_LAYER.featureMark,
      ),
    )
  }
  function hiddenPointMaterial(color: number): THREE.PointsMaterial {
    const material = pointMaterial(color, VERTEX_MARK_PX * 2 - 2, FEATURE_MARK_HIDDEN_OPACITY)
    material.depthFunc = THREE.GreaterDepth
    return material
  }

  // 順序: 隠れた部分 → 全状態の縁 → ホバー → 選択 → 選択済みのホバー → 芯。
  // 縁を全部先に引き、芯を最後に引くので、別のボディの同じ場所の辺(片方を選択・片方をホバー)でも橙の中に芯が残る。
  const casing = (state: MarkState): Pass => ({
    order: 1,
    material: lineMaterial(FEATURE_MARK_CASING_COLOR, FEATURE_MARK_WIDTH_PX[state] + FEATURE_MARK_CASING_PX),
  })
  const bodyOrder: Record<MarkState, number> = { hover: 2, selected: 3, both: 4 }
  const edgePassesOf = (state: MarkState): Pass[] => {
    const passes: Pass[] = [
      { order: 0, material: hiddenLineMaterial(markColor(state)) },
      casing(state),
      { order: bodyOrder[state], material: lineMaterial(markColor(state), FEATURE_MARK_WIDTH_PX[state]) },
    ]
    if (state !== 'selected') passes.push({ order: 5, material: lineMaterial(HOVER_COLOR, FEATURE_MARK_CORE_PX) })
    return passes
  }
  const edgePasses: Record<MarkState, Pass[]> = {
    selected: edgePassesOf('selected'),
    hover: edgePassesOf('hover'),
    both: edgePassesOf('both'),
  }
  const vertexPasses = (state: MarkState): Pass[] => {
    const size = VERTEX_MARK_PX * 2 + (state === 'selected' ? 0 : 2)
    const passes: Pass[] = [
      { order: 6, material: hiddenPointMaterial(markColor(state)) },
      { order: 7, material: pointMaterial(FEATURE_MARK_CASING_COLOR, size + FEATURE_MARK_CASING_PX) },
      { order: 6 + bodyOrder[state], material: pointMaterial(markColor(state), size) },
    ]
    if (state !== 'selected') passes.push({ order: 11, material: pointMaterial(HOVER_COLOR, VERTEX_MARK_PX) })
    return passes
  }
  const pointPasses: Record<MarkState, Pass[]> = {
    selected: vertexPasses('selected'),
    hover: vertexPasses('hover'),
    both: vertexPasses('both'),
  }

  interface Batch {
    source: readonly unknown[]
    geometry: THREE.BufferGeometry
    objects: THREE.Object3D[]
  }
  const edgeBatches = new Map<MarkState, Batch>()
  const vertexBatches = new Map<MarkState, Batch>()

  function drop(batches: Map<MarkState, Batch>, state: MarkState): void {
    const batch = batches.get(state)
    if (batch === undefined) return
    object.remove(...batch.objects)
    batch.geometry.dispose()
    batches.delete(state)
  }

  function replace<Item>(
    batches: Map<MarkState, Batch>,
    state: MarkState,
    items: Item[],
    same: (a: Item, b: Item) => boolean,
    build: () => { geometry: THREE.BufferGeometry; objects: THREE.Object3D[] },
  ): void {
    const known = batches.get(state)
    if (known !== undefined && known.source.length === items.length && items.every((item, at) => same(item, known.source[at] as Item))) {
      return
    }
    drop(batches, state)
    if (items.length === 0) return
    const batch = { source: items, ...build() }
    object.add(...batch.objects)
    batches.set(state, batch)
  }

  function ordered<T extends THREE.Object3D>(drawn: T, pass: Pass): T {
    drawn.renderOrder = LAYER.featureMark + pass.order * 0.01
    drawn.raycast = () => {}
    return drawn
  }

  return {
    object,
    setEdges(polylines) {
      for (const state of STATES) {
        replace(edgeBatches, state, polylines[state], (a, b) => a === b, () => {
          const geometry = new LineSegmentsGeometry().setPositions(segmentsOf(polylines[state]))
          const objects = edgePasses[state].map((pass) => ordered(new LineSegments2(geometry, pass.material as LineMaterial), pass))
          return { geometry, objects }
        })
      }
    },
    setVertices(points) {
      for (const state of STATES) {
        replace(vertexBatches, state, points[state], (a, b) => a.equals(b), () => {
          const geometry = new THREE.BufferGeometry().setFromPoints(points[state])
          const objects = pointPasses[state].map((pass) => ordered(new THREE.Points(geometry, pass.material), pass))
          return { geometry, objects }
        })
      }
    },
    dispose() {
      for (const state of STATES) {
        drop(edgeBatches, state)
        drop(vertexBatches, state)
      }
      for (const material of materials) material.dispose()
    },
  }
}
