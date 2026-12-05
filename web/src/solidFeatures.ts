/**
 * ソリッドの辺と頂点: 見えているボディ全部の折れ線・座標を持ち、画面で当たるものを返し、ホバー中と選択中のものだけ描く。
 *
 * 辺・頂点はサーバから取り寄せる(`DocumentView.edges` / `vertices`。状態の配信には入らない)ので、届いたボディの分だけ
 * 指せる。画面はカーソルの近くのボディの分を頼む(`viewport.ts` の `onPickDataWanted`)。
 *
 * **普段は描かない**: 見た目の辺はボディの境界線(`bodyMesh.ts` の `EdgesGeometry`)が受け持つ。描くのはホバー中・
 * 選択中の辺と頂点だけで、裏に回った部分も薄く描く(選んだものは裏に回っても見える。AI が選んだ裏のものを人が
 * 確かめられる)。描き方は `featureMarks.ts`。
 */
import * as THREE from 'three'

import { createFeatureMarks, markColor, type MarkState } from './featureMarks'
import { closestOnPolyline, screenHitOfPoint, type PickPolyline, type ScreenHit, type ScreenProjector } from './polylinePick'
import type { EdgeGeometry, VertexGeometry } from './session'
import type { EdgeRef, VertexRef } from './viewportTypes'

/** 1ボディぶんの辺(`EdgesPayload` の中身)。 */
export interface BodyEdges {
  revision: number
  /** 折れ線の弦の偏差[mm](遮蔽の許しに使う)。 */
  deviation: number
  edges: EdgeGeometry[]
}

/** 1ボディぶんの頂点(`VerticesPayload` の中身)。 */
export interface BodyVertices {
  revision: number
  vertices: VertexGeometry[]
}

export interface EdgeCandidate extends ScreenHit {
  ref: EdgeRef
  /** 辺の形(サーバの `edges[i].kind`。`line` / `circle` …)。 */
  kind: string
  /** その辺の折れ線の偏差[mm]。 */
  deviation: number
}

export interface VertexCandidate extends ScreenHit {
  ref: VertexRef
}

export interface SolidFeaturesDeps {
  /** 断面のクリップ平面(共有配列)。描く辺・頂点も切る。 */
  clipPlanes: THREE.Plane[]
  /** その球が画面でカーソルに掛かりうるか(`occlusion.sphereNear`。掛からないボディ・辺は折れ線を歩かない)。 */
  sphereNear(sphere: THREE.Sphere, x: number, y: number, radiusPx: number, projector: ScreenProjector): boolean
  /** 描くものが変わった(描き直しを頼む)。 */
  invalidate(): void
  /** プレビューが消す相手のボディか(当たり・矩形選択から外す。フィレットなど元のボディを残すプレビューは含まない)。 */
  hiddenByPreview(bodyId: string): boolean
}

export interface SolidFeatures {
  /** 描く辺・頂点のグループ。`scene` へ足すのは呼び出し側。 */
  object: THREE.Group
  /** そのボディの辺を差し替える(null で捨てる)。同じものを渡されたら何もしない。差し替えたら true。 */
  setEdges(bodyId: string, data: BodyEdges | null): boolean
  setVertices(bodyId: string, data: BodyVertices | null): boolean
  hasEdges(bodyId: string): boolean
  hasVertices(bodyId: string): boolean
  /** 当たり半径の内側の辺(距離順ではない)。`bodies` を渡せばそのボディだけ。 */
  edgeCandidates(
    x: number,
    y: number,
    radiusPx: number,
    projector: ScreenProjector,
    clip: ((point: THREE.Vector3) => number) | null,
  ): EdgeCandidate[]
  vertexCandidates(
    x: number,
    y: number,
    radiusPx: number,
    projector: ScreenProjector,
    keep: ((point: THREE.Vector3) => boolean) | null,
  ): VertexCandidate[]
  /** 辺・頂点のホバーを差し替える。変わったら true。 */
  setHover(edge: EdgeRef | null, vertex: VertexRef | null): boolean
  highlightEdges(refs: EdgeRef[]): void
  highlightVertices(refs: VertexRef[]): void
  /** 辺を連なりの単位で扱うか(フィレット・面取りの起動中)。 */
  groupChains(on: boolean): void
  /** 辺の連なり(連なりで扱わない間はその1本だけ。まだ分からなければ null)。 */
  chainOf(ref: EdgeRef): number[] | null
  setChains(bodyId: string, chains: number[][]): void
  onChainWanted(listener: (ref: EdgeRef) => void): void
  /** そのボディの辺1本ずつ(矩形選択)。 */
  forEachEdge(visit: (ref: EdgeRef, points: Float32Array, deviation: number, kind: string) => void): void
  forEachVertex(visit: (ref: VertexRef, point: THREE.Vector3) => void): void
  /** 辺の折れ線の道のりの `fraction` の位置(0=始点 1=終点)。無ければ null。 */
  edgePoint(ref: EdgeRef, fraction: number): THREE.Vector3 | null
  /** その辺・頂点を今描いている色(16進。描いていなければ null)。実機検査フック専用。 */
  drawnColor(ref: EdgeRef | VertexRef): number | null
  dispose(): void
}

interface EdgeEntry {
  index: number
  kind: string
  points: Float32Array
  sphere: THREE.Sphere
}

interface BodyEdgeEntry {
  source: BodyEdges
  edges: EdgeEntry[]
  sphere: THREE.Sphere
}

interface BodyVertexEntry {
  source: BodyVertices
  vertices: Array<{ index: number; point: THREE.Vector3 }>
  sphere: THREE.Sphere
}

/**
 * 点を `Box3.expandByPoint` で囲んで `getBoundingSphere` したのと同じ球(点が無ければ半径 -1)。点ごとに `Vector3` を通すと、
 * ズームで QR1 の辺を受けたとき 7〜8 ms かかっていた(実測)ので、同じ式を数のまま計算する。
 */
export function sphereOf(points: ArrayLike<number>): THREE.Sphere {
  let minX = Infinity
  let minY = Infinity
  let minZ = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  let maxZ = -Infinity
  for (let at = 0; at + 2 < points.length; at += 3) {
    const x = points[at]
    const y = points[at + 1]
    const z = points[at + 2]
    minX = Math.min(minX, x)
    minY = Math.min(minY, y)
    minZ = Math.min(minZ, z)
    maxX = Math.max(maxX, x)
    maxY = Math.max(maxY, y)
    maxZ = Math.max(maxZ, z)
  }
  if (maxX < minX || maxY < minY || maxZ < minZ) return new THREE.Sphere(new THREE.Vector3(), -1)
  const dx = maxX - minX
  const dy = maxY - minY
  const dz = maxZ - minZ
  return new THREE.Sphere(
    new THREE.Vector3((minX + maxX) * 0.5, (minY + maxY) * 0.5, (minZ + maxZ) * 0.5),
    Math.sqrt(dx * dx + dy * dy + dz * dz) * 0.5,
  )
}

function float32Polyline(points: Float32Array): PickPolyline {
  return {
    count: Math.floor(points.length / 3),
    at(index, out) {
      out.set(points[index * 3], points[index * 3 + 1], points[index * 3 + 2])
    },
  }
}

const edgeKey = (bodyId: string, edgeIndex: number) => `${bodyId}|${edgeIndex}`

export function createSolidFeatures(deps: SolidFeaturesDeps): SolidFeatures {
  const object = new THREE.Group()
  const edgeData = new Map<string, BodyEdgeEntry>()
  const vertexData = new Map<string, BodyVertexEntry>()

  // ------------------------------------------------------------ 当たり
  const sphereNear = deps.sphereNear

  function edgeCandidates(
    x: number,
    y: number,
    radiusPx: number,
    projector: ScreenProjector,
    clip: ((point: THREE.Vector3) => number) | null,
  ): EdgeCandidate[] {
    const limit = radiusPx * radiusPx
    const found: EdgeCandidate[] = []
    for (const [bodyId, entry] of edgeData) {
      if (deps.hiddenByPreview(bodyId) || !sphereNear(entry.sphere, x, y, radiusPx, projector)) continue
      for (const edge of entry.edges) {
        if (!sphereNear(edge.sphere, x, y, radiusPx, projector)) continue
        const hit = closestOnPolyline(x, y, float32Polyline(edge.points), projector, clip)
        if (hit === null || hit.distSq > limit) continue
        found.push({ ...hit, ref: { bodyId, edgeIndex: edge.index }, kind: edge.kind, deviation: entry.source.deviation })
      }
    }
    return found
  }

  function vertexCandidates(
    x: number,
    y: number,
    radiusPx: number,
    projector: ScreenProjector,
    keep: ((point: THREE.Vector3) => boolean) | null,
  ): VertexCandidate[] {
    const limit = radiusPx * radiusPx
    const found: VertexCandidate[] = []
    for (const [bodyId, entry] of vertexData) {
      if (deps.hiddenByPreview(bodyId) || !sphereNear(entry.sphere, x, y, radiusPx, projector)) continue
      for (const vertex of entry.vertices) {
        if (keep !== null && !keep(vertex.point)) continue
        const hit = screenHitOfPoint(x, y, vertex.point, projector)
        if (hit === null || hit.distSq > limit) continue
        found.push({ ...hit, ref: { bodyId, vertexIndex: vertex.index } })
      }
    }
    return found
  }

  // ------------------------------------------------------------ 描く(ホバー中・選択中だけ)
  const marks = createFeatureMarks(deps.clipPlanes)
  object.add(marks.object)
  /** 描いている辺・頂点(鍵 -> 状態)。 */
  let drawnEdges = new Map<string, MarkState>()
  let drawnVertices = new Map<string, MarkState>()

  const stateOf = (hovered: boolean, selected: boolean): MarkState => (selected ? (hovered ? 'both' : 'selected') : 'hover')

  let hoverEdge: EdgeRef | null = null
  let hoverVertex: VertexRef | null = null
  let selectedEdges: EdgeRef[] = []
  let selectedVertices: VertexRef[] = []
  let chainsWanted = false
  const chainsOf = new Map<string, Map<number, number[]>>()
  let chainWanted: ((ref: EdgeRef) => void) | null = null

  function chainOf(ref: EdgeRef): number[] | null {
    if (!chainsWanted) return [ref.edgeIndex]
    return chainsOf.get(ref.bodyId)?.get(ref.edgeIndex) ?? null
  }

  function edgeEntry(ref: EdgeRef): EdgeEntry | undefined {
    return edgeData.get(ref.bodyId)?.edges.find((edge) => edge.index === ref.edgeIndex)
  }

  function redraw(): void {
    const hovered = new Set<string>()
    if (hoverEdge !== null) {
      const chain = chainOf(hoverEdge)
      // 連なりがまだ分からない間はその1本だけ光らせ、取り寄せを頼む(届くと `setChains` が塗り直す)
      if (chain === null) chainWanted?.(hoverEdge)
      for (const index of chain ?? [hoverEdge.edgeIndex]) hovered.add(edgeKey(hoverEdge.bodyId, index))
    }
    const selected = new Set(selectedEdges.map((ref) => edgeKey(ref.bodyId, ref.edgeIndex)))
    const polylines: Record<MarkState, Float32Array[]> = { hover: [], selected: [], both: [] }
    drawnEdges = new Map()
    for (const key of new Set([...selected, ...hovered])) {
      const [bodyId, index] = key.split('|')
      const edge = edgeEntry({ bodyId, edgeIndex: Number(index) })
      // 2点(=6要素)未満は線にならない
      if (edge === undefined || edge.points.length < 6) continue
      const state = stateOf(hovered.has(key), selected.has(key))
      drawnEdges.set(key, state)
      polylines[state].push(edge.points)
    }
    marks.setEdges(polylines)

    const hoveredVertex = hoverVertex === null ? '' : vertexKey(hoverVertex)
    const selectedVertexKeys = new Set(selectedVertices.map(vertexKey))
    const points: Record<MarkState, THREE.Vector3[]> = { hover: [], selected: [], both: [] }
    drawnVertices = new Map()
    for (const key of new Set([...selectedVertexKeys, ...(hoveredVertex === '' ? [] : [hoveredVertex])])) {
      const [bodyId, index] = key.split('|')
      const point = vertexPoint({ bodyId, vertexIndex: Number(index) })
      if (point === null) continue
      const state = stateOf(key === hoveredVertex, selectedVertexKeys.has(key))
      drawnVertices.set(key, state)
      points[state].push(point)
    }
    marks.setVertices(points)
    deps.invalidate()
  }

  const vertexKey = (ref: VertexRef) => `${ref.bodyId}|${ref.vertexIndex}`

  function vertexPoint(ref: VertexRef): THREE.Vector3 | null {
    return vertexData.get(ref.bodyId)?.vertices.find((vertex) => vertex.index === ref.vertexIndex)?.point ?? null
  }

  function setEdges(bodyId: string, data: BodyEdges | null): boolean {
    const known = edgeData.get(bodyId)
    if ((known?.source ?? null) === data) return false
    if (data === null) edgeData.delete(bodyId)
    else {
      const edges = data.edges.filter((edge) => !edge.degenerate).map((edge) => {
        const points = edge.points instanceof Float32Array ? edge.points : new Float32Array(edge.points)
        return { index: edge.index, kind: edge.kind, points, sphere: sphereOf(points) }
      })
      const all: number[] = []
      for (const edge of edges) {
        if (edge.sphere.radius < 0) continue
        const { center, radius } = edge.sphere
        all.push(center.x - radius, center.y, center.z, center.x + radius, center.y, center.z)
        all.push(center.x, center.y - radius, center.z, center.x, center.y + radius, center.z)
        all.push(center.x, center.y, center.z - radius, center.x, center.y, center.z + radius)
      }
      edgeData.set(bodyId, { source: data, edges, sphere: sphereOf(all) })
    }
    // 形(精度)が変わったので連なりを捨てる(版つきで届き直す)
    chainsOf.delete(bodyId)
    redraw()
    return true
  }

  function setVertices(bodyId: string, data: BodyVertices | null): boolean {
    const known = vertexData.get(bodyId)
    if ((known?.source ?? null) === data) return false
    if (data === null) vertexData.delete(bodyId)
    else {
      const vertices = data.vertices
        .filter((vertex) => vertex.point.length >= 3)
        .map((vertex) => ({ index: vertex.index, point: new THREE.Vector3(vertex.point[0], vertex.point[1], vertex.point[2]) }))
      const flat: number[] = []
      for (const vertex of vertices) flat.push(vertex.point.x, vertex.point.y, vertex.point.z)
      vertexData.set(bodyId, { source: data, vertices, sphere: sphereOf(flat) })
    }
    redraw()
    return true
  }

  return {
    object,
    setEdges,
    setVertices,
    hasEdges: (bodyId) => edgeData.has(bodyId),
    hasVertices: (bodyId) => vertexData.has(bodyId),
    edgeCandidates,
    vertexCandidates,
    setHover(edge, vertex) {
      const same =
        hoverEdge?.bodyId === edge?.bodyId &&
        hoverEdge?.edgeIndex === edge?.edgeIndex &&
        hoverVertex?.bodyId === vertex?.bodyId &&
        hoverVertex?.vertexIndex === vertex?.vertexIndex
      if (same) return false
      hoverEdge = edge
      hoverVertex = vertex
      redraw()
      return true
    },
    highlightEdges(refs) {
      selectedEdges = refs
      redraw()
    },
    highlightVertices(refs) {
      selectedVertices = refs
      redraw()
    },
    groupChains(on) {
      if (chainsWanted === on) return
      chainsWanted = on
      redraw()
    },
    chainOf,
    setChains(bodyId, chains) {
      let known = chainsOf.get(bodyId)
      if (known === undefined) {
        known = new Map()
        chainsOf.set(bodyId, known)
      }
      for (const members of chains) {
        for (const index of members) known.set(index, members)
      }
      redraw()
    },
    onChainWanted(listener) {
      chainWanted = listener
    },
    forEachEdge(visit) {
      for (const [bodyId, entry] of edgeData) {
        if (deps.hiddenByPreview(bodyId)) continue
        for (const edge of entry.edges) visit({ bodyId, edgeIndex: edge.index }, edge.points, entry.source.deviation, edge.kind)
      }
    },
    forEachVertex(visit) {
      for (const [bodyId, entry] of vertexData) {
        if (deps.hiddenByPreview(bodyId)) continue
        for (const vertex of entry.vertices) visit({ bodyId, vertexIndex: vertex.index }, vertex.point)
      }
    },
    edgePoint(ref, fraction) {
      const edge = edgeEntry(ref)
      if (edge === undefined) return null
      const count = Math.floor(edge.points.length / 3)
      if (count < 2) return null
      const at = fraction * (count - 1)
      const first = Math.min(Math.floor(at), count - 2)
      const t = at - first
      const a = new THREE.Vector3(edge.points[first * 3], edge.points[first * 3 + 1], edge.points[first * 3 + 2])
      const b = new THREE.Vector3(edge.points[first * 3 + 3], edge.points[first * 3 + 4], edge.points[first * 3 + 5])
      return a.lerp(b, t)
    },
    drawnColor(ref) {
      const state = 'edgeIndex' in ref ? drawnEdges.get(edgeKey(ref.bodyId, ref.edgeIndex)) : drawnVertices.get(vertexKey(ref))
      return state === undefined ? null : markColor(state)
    },
    dispose() {
      marks.dispose()
    },
  }
}
