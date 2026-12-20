/**
 * スケッチ図形の種別ごとの純フロントエンド処理(表)。「描画用の折れ線化」(`viewport.ts` の `entityPoints`)と「幽霊の組み立て」(`commands/sketch.ts` の `ghostEntity`)を図形種別ごとに1行へ集約する
 * (コアの `duocad/sketch.py` の `_ENTITY_KIND_TABLE` と対になるTS側の唯一の宣言)。
 * 表に無い種別は `entityPoints` が throw。`ghostEntity` は null のまま(幽霊はスケッチのverb以外にも呼ばれる)。
 */

import {
  DEFAULT_RESOLUTION,
  arcSegments,
  bezierSegments,
  type ViewResolution,
} from './adaptiveResolution'

/** 図形の種別。この表のキーが唯一の正。 */
export type EntityKind = 'point' | 'line' | 'circle' | 'ellipse' | 'rectangle' | 'arc' | 'bezier' | 'path'

/** 閉曲線(`path`)のほかの種別の `params`。 */
export type NumericParams = Record<string, number>

/** 閉曲線の区間1つ。1周の順に並ぶが、始点・終点の向きは1周をたどる向きとそろっていない(円弧は常に反時計回り)。 */
export interface PathSegment {
  kind: 'line' | 'arc' | 'bezier'
  params: NumericParams
}

export interface PathParams {
  segments: PathSegment[]
}

/** コアの `Entity.params`(`duocad/sketch.py`)。 */
export type EntityParams = NumericParams | PathParams

export function isPathParams(params: EntityParams | undefined): params is PathParams {
  return Array.isArray((params as PathParams | undefined)?.segments)
}

/**
 * 交点探索用の幾何プリミティブ。直線区間・円・円弧・楕円の4種(`EntityKindSpec.intersectables`)。
 * 角度は度(コアの `Entity.params` と同じ単位)。楕円の `semiU` は `angleDeg` の向きの半径、`semiV` はそれに直交する向きの半径。
 */
export type IntersectableCurve =
  | { kind: 'segment'; a: readonly [number, number]; b: readonly [number, number] }
  | { kind: 'circle'; center: readonly [number, number]; radius: number }
  | { kind: 'arc'; center: readonly [number, number]; radius: number; startDeg: number; endDeg: number }
  | { kind: 'ellipse'; center: readonly [number, number]; semiU: number; semiV: number; angleDeg: number }

/** 図形の点1つ。`key` はコアの参照が持つ `point` の値そのもの。 */
export interface EntityHandle {
  key: string
  u: number
  v: number
}

interface EntityKindSpec<P extends EntityParams = NumericParams> {
  /** この種別を作るverb名(`add_*`。`ghostEntity` の逆引きに使う)。`bezier` は作るverbが無い(`import_svg` だけが作る)ので省略でき、verbが無い種別は幽霊も持たない。 */
  verb?: string
  /** verbの `build()` が作った引数から、コアの `Entity.params` と同じキーへ移し替える。`verb` があるときだけ要る。 */
  fromArgs?(args: Record<string, unknown>): P
  /** `params` を dx/dy だけ平行移動した `params`。コアの `duocad/sketch.py` の `_translate_*` と同じ規則でなければならない(ずれるとプレビューと確定結果が違う場所に出る)。 */
  translate(params: P, dx: number, dy: number): P
  /** `params` を (cx,cy) まわりに `angleDeg` 度(反時計回り)回した姿。種別は変わらない(コアの `EntityKindOps.rotate` と同じ)。`rotateCopies=false` は向きを変えず位置だけ回す。 */
  rotate(
    params: P,
    cx: number,
    cy: number,
    angleDeg: number,
    rotateCopies: boolean,
  ): P
  /** `params` を (u,v) の折れ線へ(円・円弧は分割線で近似)。コアの `Entity.params`(`duocad/sketch.py` の `Entity` docstring)のキーをそのまま読む。`resolution` は今の画面での細かさ(`adaptiveResolution.ts`)。 */
  toPoints(params: P, resolution: ViewResolution): Array<[number, number]>
  /** 折れ線が複数の区間からなる種別だけが持つ、区間ごとの折れ線(1周の順・1周の向き)。つないだものが `toPoints`。 */
  pieces?(params: P, resolution: ViewResolution): Array<Array<[number, number]>>
  /**
   * 動かせる点の (xキー, yキー)。コアの `EntityKindOps.points`(`duocad/sketch.py`)と同じ並びでなければならない(参照が持つ `point` はこのxキーそのもの)。
   * 寸法(半径・幅高さ・角度)は入れない。長方形は基準の角1つだけで、残り3隅は `width`/`height`/`angle` の導出値。
   * 閉曲線は空(1点だけ動かすと開く)。
   */
  pointKeys: ReadonlyArray<readonly [string, string]>
  /** 指せる点(吸着・測定・ロフト・回転の中心)が動かせる点と違う種別だけが持つ。省略は `pointKeys` の点。 */
  handles?(params: P): EntityHandle[]
  /**
   * `pointKeys` にない見た目だけの角(`viewport.ts` の `sketchCornerAt` が `entityVisualCorners` 経由で読む。当たり判定・カーソルの □/× 表示に効く)。
   * 独立に動かせないだけで輪郭上の頂点であり、`snap()` は同じ座標へ厳密に落ちる。省略した種別は追加の角を持たない(円・円弧はサンプル点を角と誤認すると線上に□が出る)。
   */
  visualCorners?(params: P): Array<[number, number]>
  /** 交点探索用の幾何プリミティブ(`sketchIntersections` が図形間の交点に使う)。同じ図形の区間どうし(長方形の隣り合う辺)は対象にしない(`visualCorners` が持つ)。ベジエは持たない(交点に数値的な求根が要る)。 */
  intersectables?(params: P): IntersectableCurve[]
  /**
   * 与えた (u,v) をこの図形の輪郭へ落とす(スナップ)。拘束ではない(duocadは拘束ソルバを持たない。`duocad/sketch.py` の `Entity`)ので、図形を後から動かしても付いていかない。
   * `snapToSketchEntity` からクリック(addPoint)と幽霊(hoverPoint)の両方が呼ぶ(片方だけ直すと吸い付く位置と確定結果がずれる)。
   * `resolution` は当たり判定(`sketchEntityAt`)と同じ折れ線の粗さ(`viewport.viewResolution()`)。bezierのように `toPoints` の近似で当たる種別はずれると「見えている線と落ちる場所が違う」になる。
   */
  snap(params: P, u: number, v: number, resolution: ViewResolution): [number, number]
}

/**
 * 円弧の掃引量[度](反時計回り、(0, 360])。コアは `(end_deg - start_deg) % 360` で掃く(`duocad/kernel_sketch.py` の `_edges_arc`。
 * `sketch.add_arc` は角度を正規化せず格納するので、差が 360 以上や負でも届く)。描画・当たり判定・吸着・交点はこれ1本を通す:
 * 別々の式だと、差が 360 を超える弧で画面とコアが別の弧になる。差が 360 の倍数(0 を含む)は一周として描く(コアは長さ0の辺を作れず拒む)。
 */
export function arcSweepDeg(startDeg: number, endDeg: number): number {
  let sweep = (endDeg - startDeg) % 360
  if (sweep < 0) sweep += 360
  return sweep === 0 ? 360 : sweep
}

/**
 * 円弧を折れ線へ。`start` / `end` は度(コアの `Entity.params`)、分割数の計算はラジアン(`adaptiveResolution.ts` の単位)。
 * ここの `end` は `start` から反時計回りに `arcSweepDeg` 掃いた先の角度(呼ぶ側 `toPoints` が `start + 掃引量` を渡す)。
 * 角度を作る側(`commands/sketch.ts` の `arcFromPoints`)は常に `start_deg <= end_deg` で差が 360 未満を出す。
 */
function arcPoints(
  cx: number,
  cy: number,
  radius: number,
  start: number,
  end: number,
  resolution: ViewResolution,
): Array<[number, number]> {
  const sweep = ((end - start) * Math.PI) / 180
  const steps = arcSegments(radius, sweep, resolution)
  const points: Array<[number, number]> = []
  for (let step = 0; step <= steps; step += 1) {
    const angle = ((start + ((end - start) * step) / steps) * Math.PI) / 180
    points.push([cx + radius * Math.cos(angle), cy + radius * Math.sin(angle)])
  }
  return points
}

/** 3次ベジエを折れ線へ。描画と当たり判定だけの話で、コア側(`kernel_sketch._edges_bezier`)は曲線のままOCCTへ渡す。 */
function bezierPoints(
  x0: number, y0: number,
  cx1: number, cy1: number,
  cx2: number, cy2: number,
  x1: number, y1: number,
  resolution: ViewResolution,
): Array<[number, number]> {
  const steps = bezierSegments([x0, y0], [cx1, cy1], [cx2, cy2], [x1, y1], resolution)
  const points: Array<[number, number]> = []
  for (let step = 0; step <= steps; step += 1) {
    const t = step / steps
    const u = 1 - t
    points.push([
      u * u * u * x0 + 3 * u * u * t * cx1 + 3 * u * t * t * cx2 + t * t * t * x1,
      u * u * u * y0 + 3 * u * u * t * cy1 + 3 * u * t * t * cy2 + t * t * t * y1,
    ])
  }
  return points
}

/** 点 (x,y) を中心 (cx,cy) まわりに `angleDeg` 度だけ反時計回りに回す(コアの `duocad/sketch.py` の `rotate_point` と同じ式)。 */
function rotatePoint(
  x: number,
  y: number,
  cx: number,
  cy: number,
  angleDeg: number,
): [number, number] {
  const rad = (angleDeg * Math.PI) / 180
  const cos = Math.cos(rad)
  const sin = Math.sin(rad)
  const dx = x - cx
  const dy = y - cy
  return [cx + dx * cos - dy * sin, cy + dx * sin + dy * cos]
}

/** 点 (u,v) を線分 (u0,v0)-(u1,v1) へ射影し、両端でクランプする。 */
function projectToSegment(
  u: number,
  v: number,
  u0: number,
  v0: number,
  u1: number,
  v1: number,
): [number, number] {
  const dx = u1 - u0
  const dy = v1 - v0
  const lengthSq = dx * dx + dy * dy
  if (lengthSq === 0) return [u0, v0]
  const t = Math.min(1, Math.max(0, ((u - u0) * dx + (v - v0) * dy) / lengthSq))
  return [u0 + t * dx, v0 + t * dy]
}

/** 点 (u,v) に最も近い線分を折れ線から選び、そこへ射影する(bezierのスナップ近似)。 */
function projectToPolyline(u: number, v: number, points: Array<[number, number]>): [number, number] {
  let best: [number, number] = points[0]
  let bestDistSq = Infinity
  for (let index = 0; index < points.length - 1; index += 1) {
    const [u0, v0] = points[index]
    const [u1, v1] = points[index + 1]
    const candidate = projectToSegment(u, v, u0, v0, u1, v1)
    const distSq = (candidate[0] - u) ** 2 + (candidate[1] - v) ** 2
    if (distSq < bestDistSq) {
      bestDistSq = distSq
      best = candidate
    }
  }
  return best
}

/**
 * 角度(度)を弧 `[startDeg, endDeg]`(`startDeg` から反時計回りに `arcSweepDeg` 掃く。0度またぎ可)へクランプする。弧の外なら円周上で近いほうの端へ寄せる。
 * `%` で正規化する: SVG取り込みなどで角度が異常値になると、反復加算のwhileループは停止しない(`angleWithinArc` のdocstring)。
 */
function clampAngleToArc(angle: number, startDeg: number, endDeg: number): number {
  if (!Number.isFinite(startDeg) || !Number.isFinite(endDeg)) return startDeg
  const span = arcSweepDeg(startDeg, endDeg)
  let offset = (angle - startDeg) % 360
  if (offset < 0) offset += 360
  if (offset <= span) return startDeg + offset
  const distToEnd = offset - span
  const distToStartWrap = 360 - offset
  return distToEnd <= distToStartWrap ? startDeg + span : startDeg
}

/** ベジエの制御点(始点・制御点1・制御点2・終点の順。コアの `BEZIER_KEYS` と同じ)。 */
const BEZIER_KEYS = ['x0', 'y0', 'cx1', 'cy1', 'cx2', 'cy2', 'x1', 'y1'] as const

function bezierControlPoints(params: Record<string, number>): Array<[number, number]> {
  return [
    [params.x0, params.y0],
    [params.cx1, params.cy1],
    [params.cx2, params.cy2],
    [params.x1, params.y1],
  ]
}

function bezierParams(points: Array<[number, number]>): Record<string, number> {
  const flat = points.flat()
  return Object.fromEntries(BEZIER_KEYS.map((key, index) => [key, flat[index]]))
}

// 平行移動は表の外に出してある: `rotate(rotateCopies=false)` が「中心を回した差分だけ平行移動する」形で同じ関数を呼ぶため。コアの `_translate_*` と1対1。
function translateLine(params: Record<string, number>, dx: number, dy: number): Record<string, number> {
  return { x0: params.x0 + dx, y0: params.y0 + dy, x1: params.x1 + dx, y1: params.y1 + dy }
}

function translateAtCenter(
  params: Record<string, number>,
  xKey: string,
  yKey: string,
  dx: number,
  dy: number,
): Record<string, number> {
  // 他のキー(半径・角度)はそのまま持ち越す(コアの `_translate_*` が `dict(params)` を元にするのと同じ)。
  return { ...params, [xKey]: params[xKey] + dx, [yKey]: params[yKey] + dy }
}

function translateBezier(params: Record<string, number>, dx: number, dy: number): Record<string, number> {
  return bezierParams(
    bezierControlPoints(params).map(([px, py]) => [px + dx, py + dy] as [number, number]),
  )
}

/** 長方形の傾き(度・反時計)。キーが無ければ 0(`angle` を持たない時代の操作ログを再生した図形。コアの `kernel_sketch.rectangle_angle`)。 */
function rectangleAngle(params: Record<string, number>): number {
  return params.angle ?? 0
}

/** 長方形の4隅を、基準の角 `(x, y)` から反時計回りに返す。コアの `duocad/kernel_sketch.py` の `rectangle_corners` と同じ規則でなければならない(ずれると幽霊と確定した形が別の場所に出る)。 */
function rectangleCorners(params: Record<string, number>): Array<[number, number]> {
  const { x, y, width, height } = params
  const radians = (rectangleAngle(params) * Math.PI) / 180
  const cosA = Math.cos(radians)
  const sinA = Math.sin(radians)
  const offsets: Array<[number, number]> = [
    [0, 0],
    [width, 0],
    [width, height],
    [0, height],
  ]
  return offsets.map(([ox, oy]) => [x + ox * cosA - oy * sinA, y + ox * sinA + oy * cosA])
}

/** 中心 `center`・傾き `angle`(中心まわり)の長方形の基準の角。コアの `kernel_sketch.rectangle_corner_from_center` と同じ規則でなければならない。 */
function rectangleCornerFromCenter(center: [number, number], width: number, height: number, angle: number): [number, number] {
  const corners = rectangleCorners({ x: 0, y: 0, width, height, angle })
  return [center[0] - (corners[0][0] + corners[2][0]) / 2, center[1] - (corners[0][1] + corners[2][1]) / 2]
}

/** 楕円の局所座標(中心を原点、`angle` の向きを第1軸)と (u,v) の行き来。 */
function ellipseFrame(params: Record<string, number>) {
  const radians = (params.angle * Math.PI) / 180
  const cos = Math.cos(radians)
  const sin = Math.sin(radians)
  const a = params.width / 2
  const b = params.height / 2
  const world = (x: number, y: number): [number, number] => [params.cx + x * cos - y * sin, params.cy + x * sin + y * cos]
  return {
    a,
    b,
    world,
    at: (t: number): [number, number] => world(a * Math.cos(t), b * Math.sin(t)),
    local(u: number, v: number): [number, number] {
      const dx = u - params.cx
      const dy = v - params.cy
      return [dx * cos + dy * sin, -dx * sin + dy * cos]
    },
  }
}

/**
 * 楕円を折れ線へ。分割数は4の倍数にして、軸の端4点(`visualCorners`)が必ず頂点に来るようにする
 * (当たり判定の折れ線上で角に吸い付いたとき、角そのものの座標と食い違わない)。
 */
function ellipsePoints(params: Record<string, number>, resolution: ViewResolution): Array<[number, number]> {
  const frame = ellipseFrame(params)
  const steps = Math.max(4, Math.ceil(arcSegments(Math.max(frame.a, frame.b), 2 * Math.PI, resolution) / 4) * 4)
  const points: Array<[number, number]> = []
  for (let step = 0; step <= steps; step += 1) points.push(frame.at((2 * Math.PI * step) / steps))
  return points
}

/**
 * 第1象限の点 (y0, y1) から、半径 e0 >= e1 の軸平行な楕円の上の最近点(D. Eberly "Distance from a Point to an Ellipse")。
 * 最近点の条件を1変数 s の単調な式 G(s) = 0 にして二分法で解くので、どんなに細い楕円でも反対側の根へ飛ばない
 * (ニュートン法は直径 20×0.002 で約 20mm 先の点を返した。sol レビュー 2026-10-17)。
 */
function closestOnQuarterEllipse(e0: number, e1: number, y0: number, y1: number): [number, number] {
  if (y1 > 0) {
    if (y0 > 0) {
      const z0 = y0 / e0
      const z1 = y1 / e1
      const g = z0 * z0 + z1 * z1 - 1
      if (g === 0) return [y0, y1]
      const r0 = (e0 / e1) * (e0 / e1)
      const n0 = r0 * z0
      // 論文の s ではなく w = s + 1 で解く: 長軸の近くの内側の点では s が -1 に寄り、s + 1 が桁落ちする
      // (直径 20×0.002 の (3.2, 1e-18) で 0.15mm ずれ、1e-20 で 0 除算になった。sol レビュー 2026-10-17)。
      const shift = r0 - 1
      let w0 = z1
      let w1 = g < 0 ? 1 : Math.hypot(n0, z1)
      let w = 1
      for (let iteration = 0; iteration < 1100; iteration += 1) {
        w = (w0 + w1) / 2
        if (w === w0 || w === w1) break
        const ratio0 = n0 / (w + shift)
        const ratio1 = z1 / w
        const value = ratio0 * ratio0 + ratio1 * ratio1 - 1
        if (value > 0) w0 = w
        else if (value < 0) w1 = w
        else break
      }
      return [(r0 * y0) / (w + shift), y1 / w]
    }
    return [0, e1]
  }
  const numer = e0 * y0
  const denom = e0 * e0 - e1 * e1
  if (numer < denom) {
    const ratio = numer / denom
    return [e0 * ratio, e1 * Math.sqrt(1 - ratio * ratio)]
  }
  return [e0, 0]
}

/**
 * (u,v) から楕円上の最近点。折れ線の上ではなく楕円そのものに落とす
 * (折れ線の上に落とすと、その点を端にした線分が楕円の内側で止まり、領域が割れない)。
 */
function projectToEllipse(params: Record<string, number>, u: number, v: number): [number, number] {
  const frame = ellipseFrame(params)
  const [x, y] = frame.local(u, v)
  // 長い方を第1軸にして第1象限で解き、符号を戻す。
  const swapped = frame.b > frame.a
  const [e0, e1] = swapped ? [frame.b, frame.a] : [frame.a, frame.b]
  const [p0, p1] = swapped ? [y, x] : [x, y]
  const [q0, q1] = closestOnQuarterEllipse(e0, e1, Math.abs(p0), Math.abs(p1))
  const lx = Math.sign(p0 || 1) * q0
  const ly = Math.sign(p1 || 1) * q1
  return swapped ? frame.world(ly, lx) : frame.world(lx, ly)
}

/**
 * 閉曲線の区間で指せる点の名前。コアの `sketch.PATH_SEGMENT_POINTS` と同じでなければならない。ベジエの制御点は曲線の上に
 * 無く、描きもしないので入れない。
 */
const PATH_SEGMENT_POINTS: Record<PathSegment['kind'], readonly string[]> = {
  line: ['x0', 'x1'],
  arc: ['cx'],
  bezier: ['x0', 'x1'],
}

function eachSegment(params: PathParams, apply: (segment: PathSegment) => EntityParams): PathParams {
  return {
    segments: params.segments.map((segment) => ({
      kind: segment.kind,
      params: { ...segment.params, ...(apply(segment) as NumericParams) },
    })),
  }
}

/** 区間ごとの折れ線を、前の区間の終わりに近い端から始まるよう向け直して並べる。 */
function pathPieces(params: PathParams, resolution: ViewResolution): Array<Array<[number, number]>> {
  const pieces = params.segments.map((segment) => entityPoints(segment.kind, segment.params, resolution))
  const gap = (a: [number, number], b: [number, number]) => (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
  const last = (piece: Array<[number, number]>) => piece[piece.length - 1]
  const toSecond = (point: [number, number]) => Math.min(gap(point, pieces[1][0]), gap(point, last(pieces[1])))
  if (toSecond(pieces[0][0]) < toSecond(last(pieces[0]))) pieces[0].reverse()
  for (let index = 1; index < pieces.length; index += 1) {
    const end = last(pieces[index - 1])
    if (gap(last(pieces[index]), end) < gap(pieces[index][0], end)) pieces[index].reverse()
  }
  return pieces
}

/** 区間ごとの折れ線を、継ぎ目の点を1つにしてつなぐ。 */
export function joinPieces<T>(pieces: ReadonlyArray<readonly T[]>): T[] {
  return pieces.flatMap((piece, index) => (index === 0 ? piece : piece.slice(1)))
}

/** (u,v) に最も近い区間。 */
function nearestSegment(params: PathParams, u: number, v: number, resolution: ViewResolution): PathSegment {
  let best = params.segments[0]
  let bestDistSq = Infinity
  for (const segment of params.segments) {
    const at = snapToEntity(segment.kind, segment.params, u, v, resolution)
    const distSq = (at[0] - u) ** 2 + (at[1] - v) ** 2
    if (distSq < bestDistSq) {
      bestDistSq = distSq
      best = segment
    }
  }
  return best
}

const ENTITY_KIND_TABLE: Record<Exclude<EntityKind, 'path'>, EntityKindSpec> & { path: EntityKindSpec<PathParams> } = {
  // 点は辺を持たない: 折れ線は1点だけで線にならず(`viewport.ts` は点の印で描く)、交点も持たない
  point: {
    pointKeys: [['cx', 'cy']],
    verb: 'add_point',
    translate: (params, dx, dy) => translateAtCenter(params, 'cx', 'cy', dx, dy),
    rotate(params, cx, cy, angleDeg) {
      const [nx, ny] = rotatePoint(params.cx, params.cy, cx, cy, angleDeg)
      return { ...params, cx: nx, cy: ny }
    },
    fromArgs(args) {
      const point = args.point as [number, number]
      return { cx: point[0], cy: point[1] }
    },
    toPoints(params) {
      return [[params.cx, params.cy]]
    },
    snap(params) {
      return [params.cx, params.cy]
    },
  },
  line: {
    pointKeys: [['x0', 'y0'], ['x1', 'y1']],
    intersectables: (params) => [
      { kind: 'segment', a: [params.x0, params.y0], b: [params.x1, params.y1] },
    ],
    verb: 'add_line',
    translate: translateLine,
    rotate(params, cx, cy, angleDeg, rotateCopies) {
      if (rotateCopies) {
        const [x0, y0] = rotatePoint(params.x0, params.y0, cx, cy, angleDeg)
        const [x1, y1] = rotatePoint(params.x1, params.y1, cx, cy, angleDeg)
        return { x0, y0, x1, y1 }
      }
      const mx = (params.x0 + params.x1) / 2
      const my = (params.y0 + params.y1) / 2
      const [nmx, nmy] = rotatePoint(mx, my, cx, cy, angleDeg)
      return translateLine(params, nmx - mx, nmy - my)
    },
    fromArgs(args) {
      const p0 = args.p0 as [number, number]
      const p1 = args.p1 as [number, number]
      return { x0: p0[0], y0: p0[1], x1: p1[0], y1: p1[1] }
    },
    toPoints(params) {
      return [
        [params.x0, params.y0],
        [params.x1, params.y1],
      ]
    },
    snap(params, u, v) {
      return projectToSegment(u, v, params.x0, params.y0, params.x1, params.y1)
    },
  },
  circle: {
    pointKeys: [['cx', 'cy']],
    intersectables: (params) => [{ kind: 'circle', center: [params.cx, params.cy], radius: params.diameter / 2 }],
    verb: 'add_circle',
    translate: (params, dx, dy) => translateAtCenter(params, 'cx', 'cy', dx, dy),
    rotate(params, cx, cy, angleDeg) {
      // 円は `rotateCopies` を見ない(向きの無い図形。コアの `_rotate_circle`)。
      const [nx, ny] = rotatePoint(params.cx, params.cy, cx, cy, angleDeg)
      return { ...params, cx: nx, cy: ny }
    },
    fromArgs(args) {
      const center = args.center as [number, number]
      return { cx: center[0], cy: center[1], diameter: args.diameter as number }
    },
    toPoints(params, resolution) {
      return arcPoints(params.cx, params.cy, params.diameter / 2, 0, 360, resolution)
    },
    snap(params, u, v) {
      const radius = params.diameter / 2
      const dx = u - params.cx
      const dy = v - params.cy
      const dist = Math.hypot(dx, dy)
      if (dist === 0) return [params.cx + radius, params.cy]
      const scale = radius / dist
      return [params.cx + dx * scale, params.cy + dy * scale]
    },
  },
  ellipse: {
    pointKeys: [['cx', 'cy']],
    // 軸の端4点。中心から見て `angle`・+90°・+180°・+270° の順。
    visualCorners: (params) => {
      const frame = ellipseFrame(params)
      return [0, 1, 2, 3].map((quarter) => frame.at((quarter * Math.PI) / 2))
    },
    intersectables: (params) => [
      {
        kind: 'ellipse',
        center: [params.cx, params.cy],
        semiU: params.width / 2,
        semiV: params.height / 2,
        angleDeg: params.angle,
      },
    ],
    verb: 'add_ellipse',
    translate: (params, dx, dy) => translateAtCenter(params, 'cx', 'cy', dx, dy),
    rotate(params, cx, cy, angleDeg, rotateCopies) {
      // 向きを回すときだけ `angle` も回す(コアの `_rotate_ellipse`)。
      const [nx, ny] = rotatePoint(params.cx, params.cy, cx, cy, angleDeg)
      return { ...params, cx: nx, cy: ny, angle: rotateCopies ? params.angle + angleDeg : params.angle }
    },
    fromArgs(args) {
      const center = args.center as [number, number]
      return {
        cx: center[0],
        cy: center[1],
        width: args.width as number,
        height: args.height as number,
        angle: (args.angle as number | undefined) ?? 0,
      }
    },
    toPoints: ellipsePoints,
    snap: projectToEllipse,
  },
  rectangle: {
    pointKeys: [['x', 'y']],
    visualCorners: rectangleCorners,
    intersectables: (params) => {
      const corners = rectangleCorners(params)
      return [0, 1, 2, 3].map(
        (index): IntersectableCurve => ({ kind: 'segment', a: corners[index], b: corners[(index + 1) % 4] }),
      )
    },
    verb: 'add_rectangle',
    translate: (params, dx, dy) => translateAtCenter(params, 'x', 'y', dx, dy),
    rotate(params, cx, cy, angleDeg, rotateCopies) {
      if (rotateCopies) {
        const [nx, ny] = rotatePoint(params.x, params.y, cx, cy, angleDeg)
        return { ...params, x: nx, y: ny, angle: rectangleAngle(params) + angleDeg }
      }
      const corners = rectangleCorners(params)
      const ecx = (corners[0][0] + corners[2][0]) / 2
      const ecy = (corners[0][1] + corners[2][1]) / 2
      const [ncx, ncy] = rotatePoint(ecx, ecy, cx, cy, angleDeg)
      return translateAtCenter(params, 'x', 'y', ncx - ecx, ncy - ecy)
    },
    fromArgs(args) {
      const width = args.width as number
      const height = args.height as number
      const angle = (args.angle as number | undefined) ?? 0
      const corner =
        args.anchor === 'center'
          ? rectangleCornerFromCenter(args.center as [number, number], width, height, angle)
          : (args.corner as [number, number])
      return { x: corner[0], y: corner[1], width, height, angle }
    },
    toPoints(params) {
      const corners = rectangleCorners(params)
      return [...corners, corners[0]]
    },
    snap(params, u, v) {
      const corners = rectangleCorners(params)
      let best: [number, number] = corners[0]
      let bestDistSq = Infinity
      for (let index = 0; index < 4; index += 1) {
        const [u0, v0] = corners[index]
        const [u1, v1] = corners[(index + 1) % 4]
        const candidate = projectToSegment(u, v, u0, v0, u1, v1)
        const distSq = (candidate[0] - u) ** 2 + (candidate[1] - v) ** 2
        if (distSq < bestDistSq) {
          bestDistSq = distSq
          best = candidate
        }
      }
      return best
    },
  },
  arc: {
    pointKeys: [['cx', 'cy']],
    intersectables: (params) => [
      {
        kind: 'arc',
        center: [params.cx, params.cy],
        radius: params.radius,
        startDeg: params.start_deg,
        endDeg: params.end_deg,
      },
    ],
    verb: 'add_arc',
    translate: (params, dx, dy) => translateAtCenter(params, 'cx', 'cy', dx, dy),
    rotate(params, cx, cy, angleDeg, rotateCopies) {
      const [nx, ny] = rotatePoint(params.cx, params.cy, cx, cy, angleDeg)
      // 向きを回すときだけ開始/終了角も回す(コアの `_rotate_arc`)。
      const start = rotateCopies ? params.start_deg + angleDeg : params.start_deg
      const end = rotateCopies ? params.end_deg + angleDeg : params.end_deg
      return { cx: nx, cy: ny, radius: params.radius, start_deg: start, end_deg: end }
    },
    fromArgs(args) {
      const center = args.center as [number, number]
      return {
        cx: center[0],
        cy: center[1],
        radius: args.radius as number,
        start_deg: args.start_deg as number,
        end_deg: args.end_deg as number,
      }
    },
    toPoints(params, resolution) {
      return arcPoints(
        params.cx,
        params.cy,
        params.radius,
        params.start_deg,
        params.start_deg + arcSweepDeg(params.start_deg, params.end_deg),
        resolution,
      )
    },
    snap(params, u, v) {
      const dx = u - params.cx
      const dy = v - params.cy
      const angle = (Math.atan2(dy, dx) * 180) / Math.PI
      const clamped = clampAngleToArc(angle, params.start_deg, params.end_deg)
      const rad = (clamped * Math.PI) / 180
      return [params.cx + params.radius * Math.cos(rad), params.cy + params.radius * Math.sin(rad)]
    },
  },
  bezier: {
    pointKeys: [['x0', 'y0'], ['cx1', 'cy1'], ['cx2', 'cy2'], ['x1', 'y1']],
    // `verb` を持たない唯一の種別。平行移動と回転は要る(取り込んだSVGの曲線も反復・移動の対象になる)。
    translate: translateBezier,
    rotate(params, cx, cy, angleDeg, rotateCopies) {
      // ベジエはアフィン不変なので制御点を回すだけで厳密に回る(コアの `_rotate_bezier`)。
      if (rotateCopies) {
        return bezierParams(
          bezierControlPoints(params).map(([px, py]) => rotatePoint(px, py, cx, cy, angleDeg)),
        )
      }
      const points = bezierControlPoints(params)
      const mx = points.reduce((sum, point) => sum + point[0], 0) / 4
      const my = points.reduce((sum, point) => sum + point[1], 0) / 4
      const [nmx, nmy] = rotatePoint(mx, my, cx, cy, angleDeg)
      return translateBezier(params, nmx - mx, nmy - my)
    },
    toPoints(params, resolution) {
      return bezierPoints(
        params.x0, params.y0,
        params.cx1, params.cy1,
        params.cx2, params.cy2,
        params.x1, params.y1,
        resolution,
      )
    },
    snap(params, u, v, resolution) {
      // 折れ線の最近傍の線分へ射影する。当たり判定(`sketchEntityAt`)の `handleLines` と同じ `resolution` で折る(`DEFAULT_RESOLUTION` 固定だと既定ズーム以外で当たった線と落ちる座標がずれる)。
      return projectToPolyline(
        u,
        v,
        bezierPoints(
          params.x0, params.y0,
          params.cx1, params.cy1,
          params.cx2, params.cy2,
          params.x1, params.y1,
          resolution,
        ),
      )
    },
  },
  // 作る verb は無い(`envelope_regions` だけが作る)。どの処理も区間ごとに元の種別の処理を呼ぶ。
  path: {
    pointKeys: [],
    handles: (params) =>
      params.segments.flatMap((segment, index) =>
        entityHandles(segment.kind, segment.params)
          .filter((handle) => PATH_SEGMENT_POINTS[segment.kind].includes(handle.key))
          .map((handle) => ({ ...handle, key: `${index}.${handle.key}` })),
      ),
    translate: (params, dx, dy) =>
      eachSegment(params, (segment) => entityKindSpec(segment.kind).translate(segment.params, dx, dy)),
    rotate(params, cx, cy, angleDeg, rotateCopies) {
      // 向きを保つ回転は全体の中心だけを回す(コアの `_rotate_path`)。画面はこの指定を使わないので、写しを持たない。
      if (!rotateCopies) throw new Error('path: rotateCopies=false は画面に実装していない')
      return eachSegment(params, (segment) => entityKindSpec(segment.kind).rotate(segment.params, cx, cy, angleDeg, true))
    },
    toPoints: (params, resolution) => joinPieces(pathPieces(params, resolution)),
    pieces: pathPieces,
    // 円弧の端は点(`handles`)を持たないので、円弧どうしの継ぎ目をここで足す
    visualCorners: (params) =>
      params.segments
        .flatMap((segment) => entityIntersectables(segment.kind, segment.params))
        .filter((curve) => curve.kind === 'arc')
        .flatMap((curve) => curveEnds(curve).map((end) => end.at)),
    intersectables: (params) => params.segments.flatMap((segment) => entityIntersectables(segment.kind, segment.params)),
    snap(params, u, v, resolution) {
      const segment = nearestSegment(params, u, v, resolution)
      return snapToEntity(segment.kind, segment.params, u, v, resolution)
    },
  },
}

// `verb` を持つ種別だけを入れる(`bezier` を `undefined` キーで入れると、verbの綴り間違いがそこへ落ちて幽霊が別の図形になる)。
const VERB_TO_KIND: Record<string, EntityKind> = Object.fromEntries(
  (Object.entries(ENTITY_KIND_TABLE) as Array<[EntityKind, EntityKindSpec<EntityParams>]>)
    .filter(([, spec]) => spec.verb !== undefined)
    .map(([kind, spec]) => [spec.verb as string, kind]),
)

export function entityPointKeys(): Readonly<Record<string, ReadonlyArray<readonly [string, string]>>> {
  return Object.fromEntries(
    Object.entries(ENTITY_KIND_TABLE).map(([kind, spec]) => [
      kind,
      spec.pointKeys.map(([xKey, yKey]) => [xKey, yKey] as const),
    ]),
  )
}

/** 種別と `params` の形の対応はコアが保証する(`Entity.__post_init__`)ので、ここで型を広げて引く。 */
function entityKindSpec(kind: string): EntityKindSpec<EntityParams> {
  const spec = (ENTITY_KIND_TABLE as Record<string, EntityKindSpec<EntityParams>>)[kind]
  if (!spec) throw new Error(`unknown entity kind: ${kind}`)
  return spec
}

/** その図形の指せる点(動かせる点と、閉曲線の区間の点)。コアの `sketch.entity_point_position` が同じ名前を受ける。表に無い種別は例外。 */
export function entityHandles(kind: string, params: EntityParams): EntityHandle[] {
  const spec = entityKindSpec(kind)
  if (spec.handles) return spec.handles(params)
  const values = params as NumericParams
  return spec.pointKeys.map(([xKey, yKey]) => ({ key: xKey, u: values[xKey], v: values[yKey] }))
}

/** 動かせる点を持つか。持たない閉曲線は、点を選んでも図形全体でしか動かない。 */
export function entityHasMovablePoints(kind: string): boolean {
  return entityKindSpec(kind).pointKeys.length > 0
}

/**
 * その図形の点(`pointKeys`)は互いに独立して動くか(2個以上あるか)。
 * 1個の種別(rectangle/circle/arc)は「その点だけ動かす」と「図形全体を動かす」が `move_sketch_entities` 内で同じ処理になる(`duocad/verbs/move_sketch.py` の `_moved_params`、`duocad/sketch.py` の `_translate_rectangle`)ので、点を常時表示すると見た目の非対称だけが残る(本人指摘・2026-09-11)。
 * `viewport.ts` は常時表示かホバー/選択時のみかの判定に使う。ピック可能かどうか(`pickPointsAt` が読む座標)は変えない。
 */
export function entityHasIndependentPoints(kind: string): boolean {
  return entityKindSpec(kind).pointKeys.length > 1
}

/** その図形の「見た目だけの角」(`EntityKindSpec.visualCorners`)を列挙する。`move_sketch_entities` の的にならず、`viewport.ts` の当たり判定が本物の点と同じ優先度で拾う。持たない種別は空配列(正常系なので例外にしない)。 */
export function entityVisualCorners(kind: string, params: EntityParams): Array<[number, number]> {
  return entityKindSpec(kind).visualCorners?.(params) ?? []
}

/** その図形の交点探索用プリミティブ(`EntityKindSpec.intersectables`)を列挙する。持たない種別(ベジエ)は空配列。 */
export function entityIntersectables(kind: string, params: EntityParams): IntersectableCurve[] {
  return entityKindSpec(kind).intersectables?.(params) ?? []
}

/** その図形の直線区間の中点(`viewport.ts` の当たり判定がカーソル強調の垂直ティックに使う)。円・円弧・ベジエは対象外。 */
export function entityMidpoints(
  kind: string,
  params: EntityParams,
): Array<{ u: number; v: number; direction: readonly [number, number] }> {
  const out: Array<{ u: number; v: number; direction: readonly [number, number] }> = []
  for (const curve of entityIntersectables(kind, params)) {
    if (curve.kind !== 'segment') continue
    const dx = curve.b[0] - curve.a[0]
    const dy = curve.b[1] - curve.a[1]
    const length = Math.hypot(dx, dy)
    if (length === 0) continue
    out.push({ u: (curve.a[0] + curve.b[0]) / 2, v: (curve.a[1] + curve.b[1]) / 2, direction: [dx / length, dy / length] })
  }
  return out
}

/** 2線分の交点。端点を含む区間内でだけ返す。平行(分母0)は重なる場合も拾わない(重なりは「一致」で「交点」と意味が違う)。 */
function segmentSegmentIntersection(
  a0: readonly [number, number],
  a1: readonly [number, number],
  b0: readonly [number, number],
  b1: readonly [number, number],
): Array<[number, number]> {
  const dax = a1[0] - a0[0]
  const day = a1[1] - a0[1]
  const dbx = b1[0] - b0[0]
  const dby = b1[1] - b0[1]
  const denom = dax * dby - day * dbx
  if (denom === 0) return []
  const dx = b0[0] - a0[0]
  const dy = b0[1] - a0[1]
  const t = (dx * dby - dy * dbx) / denom
  const s = (dx * day - dy * dax) / denom
  if (t < 0 || t > 1 || s < 0 || s > 1) return []
  return [[a0[0] + t * dax, a0[1] + t * day]]
}

/** 線分と円の交点(0〜2個)。線分の区間内(端点含む)だけを返す。 */
function segmentCircleIntersections(
  a0: readonly [number, number],
  a1: readonly [number, number],
  center: readonly [number, number],
  radius: number,
): Array<[number, number]> {
  const dx = a1[0] - a0[0]
  const dy = a1[1] - a0[1]
  const fx = a0[0] - center[0]
  const fy = a0[1] - center[1]
  const a = dx * dx + dy * dy
  if (a === 0) return []
  const b = 2 * (fx * dx + fy * dy)
  const c = fx * fx + fy * fy - radius * radius
  const discriminant = b * b - 4 * a * c
  if (discriminant < 0) return []
  const sqrtDiscriminant = Math.sqrt(discriminant)
  const out: Array<[number, number]> = []
  for (const t of [(-b - sqrtDiscriminant) / (2 * a), (-b + sqrtDiscriminant) / (2 * a)]) {
    if (t < 0 || t > 1) continue
    out.push([a0[0] + t * dx, a0[1] + t * dy])
  }
  return out
}

/** 円と円の交点(0〜2個)。同心円(距離0)・互いに届かない/内包する場合は交点なし。 */
function circleCircleIntersections(
  c1: readonly [number, number],
  r1: number,
  c2: readonly [number, number],
  r2: number,
): Array<[number, number]> {
  const dx = c2[0] - c1[0]
  const dy = c2[1] - c1[1]
  const d = Math.hypot(dx, dy)
  if (d === 0 || d > r1 + r2 || d < Math.abs(r1 - r2)) return []
  const a = (d * d + r1 * r1 - r2 * r2) / (2 * d)
  const heightSq = r1 * r1 - a * a
  const height = heightSq > 0 ? Math.sqrt(heightSq) : 0
  const mx = c1[0] + (a * dx) / d
  const my = c1[1] + (a * dy) / d
  if (height === 0) return [[mx, my]]
  const ox = -(dy / d) * height
  const oy = (dx / d) * height
  return [[mx + ox, my + oy], [mx - ox, my - oy]]
}

/**
 * 点が中心から見て弧 `[startDeg,endDeg]`(`startDeg` から反時計回りに `arcSweepDeg` 掃く。0度またぎ可)の範囲内にあるか。
 * `%` で正規化する: 反復加算のwhileループは `start_deg`/`end_deg` が異常値(非常に大きい値・`Infinity`)だと停止しない(実測: `smoke-svg.mjs` がハングした)。`Infinity`/`NaN` は比較が全部falseで範囲外に落ちる。
 */
function angleWithinArc(point: readonly [number, number], center: readonly [number, number], startDeg: number, endDeg: number): boolean {
  if (!Number.isFinite(startDeg) || !Number.isFinite(endDeg)) return false
  const angle = (Math.atan2(point[1] - center[1], point[0] - center[0]) * 180) / Math.PI
  const span = arcSweepDeg(startDeg, endDeg)
  let offset = (angle - startDeg) % 360
  if (offset < 0) offset += 360
  return offset <= span
}

type ArcCurve = Extract<IntersectableCurve, { kind: 'arc' }>

type EllipseCurve = Extract<IntersectableCurve, { kind: 'ellipse' }>

/**
 * 線分と楕円の交点(0〜2個)。楕円を単位円へ写す変換(平行移動・回転・軸ごとの縮尺)は線分を線分へ写すので、
 * 線分と円の交点に帰着して元へ戻す。線分のパラメータ t は変換で変わらないので区間の判定もそのまま効く。
 */
function segmentEllipseIntersections(
  a0: readonly [number, number],
  a1: readonly [number, number],
  ellipse: EllipseCurve,
): Array<[number, number]> {
  const radians = (ellipse.angleDeg * Math.PI) / 180
  const cos = Math.cos(radians)
  const sin = Math.sin(radians)
  const toUnit = (point: readonly [number, number]): [number, number] => {
    const dx = point[0] - ellipse.center[0]
    const dy = point[1] - ellipse.center[1]
    return [(dx * cos + dy * sin) / ellipse.semiU, (-dx * sin + dy * cos) / ellipse.semiV]
  }
  const fromUnit = ([x, y]: [number, number]): [number, number] => {
    const lx = x * ellipse.semiU
    const ly = y * ellipse.semiV
    return [ellipse.center[0] + lx * cos - ly * sin, ellipse.center[1] + lx * sin + ly * cos]
  }
  return segmentCircleIntersections(toUnit(a0), toUnit(a1), [0, 0], 1).map(fromUnit)
}

/**
 * 2つの幾何プリミティブ(直線区間・円・円弧・楕円)の交点。どちらが先でも同じ結果になる。
 * 楕円と曲線(円・円弧・楕円)の組は求めない(4次方程式になる。2026-10-17 本人判断で対象外。`docs/ELLIPSE.md`)。
 */
function curveIntersections(a: IntersectableCurve, b: IntersectableCurve): Array<[number, number]> {
  if (a.kind === 'segment' && b.kind === 'ellipse') return segmentEllipseIntersections(a.a, a.b, b)
  if (a.kind === 'ellipse' && b.kind === 'segment') return segmentEllipseIntersections(b.a, b.b, a)
  if (a.kind === 'ellipse' || b.kind === 'ellipse') return []
  if (a.kind === 'segment' && b.kind === 'segment') return segmentSegmentIntersection(a.a, a.b, b.a, b.b)
  if (a.kind === 'segment' && b.kind === 'circle') return segmentCircleIntersections(a.a, a.b, b.center, b.radius)
  if (a.kind === 'circle' && b.kind === 'segment') return segmentCircleIntersections(b.a, b.b, a.center, a.radius)
  if (a.kind === 'circle' && b.kind === 'circle') return circleCircleIntersections(a.center, a.radius, b.center, b.radius)
  const arcFilter = (arc: ArcCurve) => (point: [number, number]) => angleWithinArc(point, arc.center, arc.startDeg, arc.endDeg)
  if (a.kind === 'segment' && b.kind === 'arc') return segmentCircleIntersections(a.a, a.b, b.center, b.radius).filter(arcFilter(b))
  if (a.kind === 'arc' && b.kind === 'segment') return segmentCircleIntersections(b.a, b.b, a.center, a.radius).filter(arcFilter(a))
  if (a.kind === 'circle' && b.kind === 'arc') return circleCircleIntersections(a.center, a.radius, b.center, b.radius).filter(arcFilter(b))
  if (a.kind === 'arc' && b.kind === 'circle') return circleCircleIntersections(a.center, a.radius, b.center, b.radius).filter(arcFilter(a))
  if (a.kind !== 'arc' || b.kind !== 'arc') return [] // ここへ来るのは常に arc×arc のはず
  return circleCircleIntersections(a.center, a.radius, b.center, b.radius)
    .filter(arcFilter(a))
    .filter(arcFilter(b))
}

/**
 * スケッチ内の**異なる図形どうし**の交点を全部列挙する(直線区間・円・円弧の任意の
 * 組み合わせと、楕円と直線区間。`viewport.ts` の `sketchCornerAt` が本物の点・`visualCorners` と
 * 同じ優先度で拾うために読む)。
 *
 * 同じ図形どうしのペアは見ない —— 長方形自身の隣り合う辺が作る交点(=自分の角)は
 * 既に `visualCorners` が持つ。ベジエは `intersectables` が空なので自然に対象外になる
 * (閉じた式で解けない)。
 */
export function sketchIntersections(
  handles: ReadonlyArray<{ entityId: string; kind: string; params: EntityParams }>,
): Array<{ u: number; v: number; entityIds: readonly [string, string] }> {
  const points: Array<{ u: number; v: number; entityIds: readonly [string, string] }> = []
  // 図形ごとの区間と外接矩形を先に1回だけ作り、外接矩形が離れている組は解かない(長方形 150 個で全組 11,175)。
  const prepared = handles.map((handle) => {
    const curves = entityIntersectables(handle.kind, handle.params)
    return { curves, box: curvesBox(curves) }
  })
  for (let i = 0; i < handles.length; i += 1) {
    const { curves: curvesA, box: boxA } = prepared[i]
    if (curvesA.length === 0) continue
    for (let j = i + 1; j < handles.length; j += 1) {
      const { curves: curvesB, box: boxB } = prepared[j]
      if (curvesB.length === 0 || !boxesTouch(boxA, boxB)) continue
      for (const curveA of curvesA) {
        for (const curveB of curvesB) {
          for (const hit of curveIntersections(curveA, curveB)) {
            points.push({ u: hit[0], v: hit[1], entityIds: [handles[i].entityId, handles[j].entityId] })
          }
        }
      }
    }
  }
  return points
}

/**
 * 群 `a` の図形と群 `b` の図形の交点(群の中どうしは見ない)。`index` は `a` の中の添字。スケッチの平面と交わるボディの
 * 吸着先(`sketchGuides.ts`)とスケッチの図形の交点に使う。求める組と解き方は `sketchIntersections` と同じ。
 */
export function intersectionsBetween(
  a: ReadonlyArray<{ kind: string; params: EntityParams }>,
  b: ReadonlyArray<{ kind: string; params: EntityParams }>,
): Array<{ u: number; v: number; index: number }> {
  const points: Array<{ u: number; v: number; index: number }> = []
  const prepare = (item: { kind: string; params: EntityParams }) => {
    const curves = entityIntersectables(item.kind, item.params)
    return { curves, box: curvesBox(curves) }
  }
  const others = b.map(prepare).filter((item) => item.curves.length > 0)
  a.forEach((item, index) => {
    const { curves: curvesA, box: boxA } = prepare(item)
    if (curvesA.length === 0) return
    for (const { curves: curvesB, box: boxB } of others) {
      if (!boxesTouch(boxA, boxB)) continue
      for (const curveA of curvesA) {
        for (const curveB of curvesB) {
          for (const hit of curveIntersections(curveA, curveB)) points.push({ u: hit[0], v: hit[1], index })
        }
      }
    }
  })
  return points
}

/** 区間の外接矩形 `[minU, minV, maxU, maxV]`(円・円弧は円全体、楕円は楕円全体)。 */
function curvesBox(curves: readonly IntersectableCurve[]): [number, number, number, number] {
  let minU = Infinity
  let minV = Infinity
  let maxU = -Infinity
  let maxV = -Infinity
  for (const curve of curves) {
    if (curve.kind === 'segment') {
      minU = Math.min(minU, curve.a[0], curve.b[0])
      maxU = Math.max(maxU, curve.a[0], curve.b[0])
      minV = Math.min(minV, curve.a[1], curve.b[1])
      maxV = Math.max(maxV, curve.a[1], curve.b[1])
    } else if (curve.kind === 'ellipse') {
      const radians = (curve.angleDeg * Math.PI) / 180
      const halfU = Math.hypot(curve.semiU * Math.cos(radians), curve.semiV * Math.sin(radians))
      const halfV = Math.hypot(curve.semiU * Math.sin(radians), curve.semiV * Math.cos(radians))
      minU = Math.min(minU, curve.center[0] - halfU)
      maxU = Math.max(maxU, curve.center[0] + halfU)
      minV = Math.min(minV, curve.center[1] - halfV)
      maxV = Math.max(maxV, curve.center[1] + halfV)
    } else {
      minU = Math.min(minU, curve.center[0] - curve.radius)
      maxU = Math.max(maxU, curve.center[0] + curve.radius)
      minV = Math.min(minV, curve.center[1] - curve.radius)
      maxV = Math.max(maxV, curve.center[1] + curve.radius)
    }
  }
  return [minU, minV, maxU, maxV]
}

/**
 * 外接矩形が重なるか接するか。交点の式(`curveIntersections`)は区間の端を含み許容を持たないので、
 * 丸め誤差で端がわずかに外れた接触を落とさないよう 1e-9 mm 広げて比べる。
 */
function boxesTouch(a: readonly number[], b: readonly number[]): boolean {
  const slack = 1e-9
  return a[0] <= b[2] + slack && b[0] <= a[2] + slack && a[1] <= b[3] + slack && b[1] <= a[3] + slack
}

/**
 * 図形を (u,v) の折れ線にする。表に無い種別は例外(黙って空の折れ線を返さない)。
 *
 * `resolution` を省くと**ズーム連動を入れる前と同じ既定の粗さ**になる。呼ぶのは
 * `viewport.ts` だけで、そちらは常に今のカメラから求めた値を渡す。
 */
export function entityPoints(
  kind: string,
  params: EntityParams,
  resolution: ViewResolution = DEFAULT_RESOLUTION,
): Array<[number, number]> {
  return entityKindSpec(kind).toPoints(params, resolution)
}

/** 図形の折れ線を区間ごとに分けたもの(閉曲線のほかは1本)。`joinPieces` でつなぐと `entityPoints` と同じ。 */
export function entityPieces(
  kind: string,
  params: EntityParams,
  resolution: ViewResolution = DEFAULT_RESOLUTION,
): Array<Array<[number, number]>> {
  const spec = entityKindSpec(kind)
  return spec.pieces?.(params, resolution) ?? [spec.toPoints(params, resolution)]
}

/**
 * 与えた (u,v) をこの図形の輪郭へ落とす(`EntityKindSpec.snap` 参照)。表に無い種別は例外。
 *
 * `resolution` を省くと**当たり判定と揃わない既定の粗さ**になる(`entityPoints` と同じ
 * 注意)。呼ぶのは `snapToSketchEntity` 経由で、そちらが `viewport.viewResolution()` から
 * 今の値を渡す。
 */
export function snapToEntity(
  kind: string,
  params: EntityParams,
  u: number,
  v: number,
  resolution: ViewResolution = DEFAULT_RESOLUTION,
): [number, number] {
  return entityKindSpec(kind).snap(params, u, v, resolution)
}

/**
 * `snapToEntity` で輪郭へ落とした点から、輪郭が 1mm 格子の線(u か v が整数)と交わる点のうち、いちばん近いものへ寄せる。
 * 輪郭の上のまま置ける場所が格子の目に載る(輪郭の上で丸めが消えると、線の上の格子点がマウスで置けない)。
 * 格子の線と交わらない図形(1目に収まる短い図形、`intersectables` を持たないベジエ)は落とした点そのもの。
 *
 * 候補は、落とした点の前後の格子線(u と v それぞれ切り捨て・切り上げの計4本)との交点と、格子線の上にある図形の端。
 * 輪郭が局所的に直線なら最も近い交点は必ずこの4本のどれかの上にある。交点の整数側の座標は格子線の値で置き直す
 * (求根の誤差を残さない)。
 * 端を別に足すのは、求根では端の判定が浮動小数でぶれて、端に載る交点を落とすことがあるため(円弧の終端が格子線に載ると、
 * 落とした点が終端に丸められて座標が整数になり、隣の格子線も見ないまま遠くの交点を返した)。
 * 刻みは `snapSketchPoint` の格子の丸めと同じ 1mm。
 */
export function snapToEntityGrid(
  kind: string,
  params: EntityParams,
  u: number,
  v: number,
  resolution: ViewResolution = DEFAULT_RESOLUTION,
): [number, number] {
  if (isPathParams(params)) {
    // 最も近い区間だけで決める: 全区間の交点を候補にすると、格子線と交わらない区間の上から離れた区間へ飛ぶ
    const segment = nearestSegment(params, u, v, resolution)
    return snapToEntityGrid(segment.kind, segment.params, u, v, resolution)
  }
  const projected = snapToEntity(kind, params, u, v, resolution)
  const curves = entityIntersectables(kind, params)
  if (curves.length === 0) return projected
  const [minU, minV, maxU, maxV] = curvesBox(curves)
  let best = projected
  let bestDistSq = Infinity
  const consider = (point: [number, number]) => {
    const distSq = (point[0] - projected[0]) ** 2 + (point[1] - projected[1]) ** 2
    if (distSq < bestDistSq) {
      bestDistSq = distSq
      best = point
    }
  }
  for (const at of new Set([Math.floor(projected[0]), Math.ceil(projected[0])])) {
    const gridLine: IntersectableCurve = { kind: 'segment', a: [at, minV - 1], b: [at, maxV + 1] }
    for (const curve of curves) for (const hit of curveIntersections(curve, gridLine)) consider([at, hit[1]])
  }
  for (const at of new Set([Math.floor(projected[1]), Math.ceil(projected[1])])) {
    const gridLine: IntersectableCurve = { kind: 'segment', a: [minU - 1, at], b: [maxU + 1, at] }
    for (const curve of curves) for (const hit of curveIntersections(curve, gridLine)) consider([hit[0], at])
  }
  for (const curve of curves) {
    for (const end of curveEnds(curve)) {
      const [endU, endV] = end.at
      if (!end.vertical && onGridLine(endU)) consider([Math.round(endU), endV])
      if (!end.horizontal && onGridLine(endV)) consider([endU, Math.round(endV)])
    }
  }
  return best
}

/** 座標が 1mm 格子の線の上にあるとみなす誤差[mm](浮動小数の丸めだけ格子線から外れた値を、その線の上として扱う)。 */
const GRID_LINE_TOLERANCE_MM = 1e-9

function onGridLine(value: number): boolean {
  return Math.abs(value - Math.round(value)) < GRID_LINE_TOLERANCE_MM
}

/**
 * 線分と円弧の両端。円・楕円は端を持たない。`vertical` / `horizontal` は線分が u 一定 / v 一定の向きのとき真:
 * 整数座標の線分は線全体が格子線の上にあり、端がその格子線の上にあっても交点ではない(線に沿った向きの端は足さない)。
 * 円弧の端は、格子線に接していても触れる点なので常に足す(`segmentCircleIntersections` の接点と同じ扱い)。
 */
function curveEnds(curve: IntersectableCurve): Array<{ at: [number, number]; vertical: boolean; horizontal: boolean }> {
  if (curve.kind === 'segment') {
    const vertical = curve.a[0] === curve.b[0]
    const horizontal = curve.a[1] === curve.b[1]
    return [
      { at: [curve.a[0], curve.a[1]], vertical, horizontal },
      { at: [curve.b[0], curve.b[1]], vertical, horizontal },
    ]
  }
  if (curve.kind !== 'arc') return []
  const at = (deg: number): [number, number] => {
    const radians = (deg * Math.PI) / 180
    return [curve.center[0] + curve.radius * Math.cos(radians), curve.center[1] + curve.radius * Math.sin(radians)]
  }
  return [curve.startDeg, curve.startDeg + arcSweepDeg(curve.startDeg, curve.endDeg)].map((deg) => ({
    at: at(deg),
    vertical: false,
    horizontal: false,
  }))
}

/**
 * スケッチの当たり判定(`SketchEntityHit`)が拾った図形へ (u,v) を落とす。
 *
 * **クリック(`addPoint`)と幽霊(`hoverPoint`)は必ずこの関数を通すこと**(App.svelte
 * 20260906のタスク不変条件) —— 片方だけ直すと、吸い付いて見える位置と確定結果がずれる。
 * 点マーカーに当たっているとき(`point !== null`)は射影せず、`entityHandles` が持つ
 * その点の (u,v) をそのまま返す。
 *
 * `resolution` は**当たり判定(`sketchEntityAt`)が使っている折れ線の粗さ**
 * (`viewport.viewResolution()`)をそのまま渡すこと —— bezierのように `toPoints` の
 * 近似で当たる種別は、ここがずれると「当たった線」と「落ちる座標」が別になる。
 *
 * 線に当たっているとき、`onGrid` なら輪郭が 1mm 格子の線と交わる点へ寄せ(`snapToEntityGrid`)、そうでなければ輪郭への
 * 最近傍点をそのまま返す。
 */
export function snapToSketchEntity(
  entity: { kind: string; params: EntityParams },
  point: string | null,
  u: number,
  v: number,
  resolution: ViewResolution = DEFAULT_RESOLUTION,
  onGrid = false,
): [number, number] {
  if (point !== null) {
    const handle = entityHandles(entity.kind, entity.params).find((item) => item.key === point)
    if (handle) return [handle.u, handle.v]
  }
  return (onGrid ? snapToEntityGrid : snapToEntity)(entity.kind, entity.params, u, v, resolution)
}

/**
 * スケッチの点入力のスナップ **3段**。クリック(`App.svelte` の `snappedPlanePoint` → `addPoint`)、
 * 幽霊(`hoverPoint`)、カーソル強調(`viewport.ts` の `snappedSketchUv`)が**必ずこの1本を通る** ——
 * 別々に書くと、吸い付いて見える位置とクリックで確定する位置が別になる(いちばん困る形の不具合)。
 *
 * 1. `hit.snapAt` があれば**そのまま**(点マーカー・角・交点と、ボディ由来の吸着先 `SketchGuideHit` の全部)。`hit.entityId` の
 *    図形へ射影すると、交点は連続的な最近傍点になるだけでめったに交点そのものへ戻らない(`SketchEntityHit.snapAt`)。
 * 2. 当たった図形へ `snapToSketchEntity`(点マーカー上ならその点、線上なら射影。`roundGrid` のときは射影した点から、
 *    線が 1mm 格子の線と交わる最も近い点へ寄せる)。
 * 3. 何にも当たっていなければ、`roundGrid` のときだけ (u,v) をそれぞれ 1mm へ丸める。
 *
 * 層をまたぐ契約: 2 と 3 の刻み(1mm)は `gridScale.ts` の `TIERS` の最小段と一致させること
 * (`sketchCursorOverlay.GRID_SNAP_TOLERANCE_MM` も同じ刻みを前提にする)。ボディ由来の線(`sketchGuides.ts` の `lineAt`)も
 * 当たりの時点で同じ寄せ方(`snapToEntityGrid`)をして `snapAt` に入れる。
 *
 * `entityOf` は呼び出し側が引く —— App はサーバの `sketches[].entities`、viewport は編集中スケッチの
 * 描画用 `handles`(編集中のスケッチにしか無い)。`resolution` は当たり判定が使っている折れ線の粗さ
 * (`snapToSketchEntity` の注意)。`roundGrid` は App では点を待っているとき(`host.wantsPoint()`)だけ
 * (選択のクリックでは丸めない)、viewport は常に真(カーソル強調を出すのは点を待っている間だけ)。
 */
export function snapSketchPoint(
  u: number,
  v: number,
  hit:
    | { entityId: string; point: string | null; snapAt?: readonly [number, number] }
    | { snapAt: readonly [number, number] }
    | null,
  entityOf: (entityId: string) => { kind: string; params: EntityParams } | undefined,
  resolution: ViewResolution | undefined,
  roundGrid: boolean,
): [number, number] {
  const fallback = (): [number, number] => (roundGrid ? [Math.round(u), Math.round(v)] : [u, v])
  if (hit === null) return fallback()
  if (hit.snapAt) return [hit.snapAt[0], hit.snapAt[1]]
  if (!('entityId' in hit)) return fallback()
  const entity = entityOf(hit.entityId)
  if (!entity) return fallback()
  return snapToSketchEntity(entity, hit.point, u, v, resolution, roundGrid)
}

/**
 * 原点の軸をスケッチ平面へ落とした直線 `origin + t·direction` へ (u,v) を落とし、原点からの平面上の距離を 1mm へ丸めた点
 * (方向が潰れていれば原点)。軸は基準平面のスケッチでは格子線と重なるので、丸めないと軸の上の格子点がマウスで置けない
 * (2026-11-05 本人判断)。刻みは `snapSketchPoint` の格子の丸めと同じ。
 */
export function snapToDatumAxis(
  origin: readonly [number, number],
  direction: readonly [number, number],
  u: number,
  v: number,
): [number, number] {
  const length = Math.hypot(direction[0], direction[1])
  if (length < 1e-9) return [origin[0], origin[1]]
  const du = direction[0] / length
  const dv = direction[1] / length
  const distance = Math.round((u - origin[0]) * du + (v - origin[1]) * dv)
  return [origin[0] + distance * du, origin[1] + distance * dv]
}

/**
 * 確定前の姿(幽霊)を、コアの `Entity` と同じ `{kind, params}` へ翻訳する。
 *
 * `verb` がどの図形種別の追加でもなければ null(スケッチ以外のverbは幽霊を描かない —
 * これは「表に無いkindのエラー」ではなく「そもそも図形を作るverbではない」という正常系)。
 */
export function ghostEntity(
  verb: string,
  args: Record<string, unknown>,
): { kind: EntityKind; params: EntityParams } | null {
  const kind = VERB_TO_KIND[verb]
  if (!kind) return null
  const spec = entityKindSpec(kind)
  // `VERB_TO_KIND` は verb を持つ種別だけなので、ここへ来る種別は必ず `fromArgs` を持つ。
  if (!spec.fromArgs) return null
  return { kind, params: spec.fromArgs(args) }
}

/**
 * 反復・移動の**上限**(幽霊の枚数)。
 *
 * プレビューは打っている途中の値で毎キーストローク組み直す —— `nx`/`ny` に4桁を打った
 * 瞬間に数十万本の折れ線を作ると、確定する前にブラウザが固まる。上限を超えたら
 * **1本も描かない**(途中まで描くと「間隔は合っているのに個数が足りない」に見え、
 * 打ち間違いなのか不具合なのか人には区別できない)。
 *
 * **コア側の上限(`duocad/verbs/pattern.py` の `MAX_PATTERN_COPIES` = 2500)とは別の値**。ここは画面が固まらない
 * ためだけの表示の値で、これを超えても Enter は通り、幽霊を見ないまま複製ができる。コアは複製の総数が
 * 2500 を超える入力を ValueError で断る(桁の取り違えでイベントループが数十秒〜無限に止まるため)。
 */
export const GHOST_COPY_LIMIT = 2000

/**
 * 円形反復の**刻み角**。全周は `total/count`、全周未満は `total/(count-1)`。
 *
 * **コアの `duocad/region.py` の `expanded_entities` と同じ場合分け**である ——
 * 全周を `count-1` で割ると最後の複製が最初と重なる(`pattern_circular` のdocstring)。
 * 360の判定が厳密等価なのも**コアに合わせている**(こちらだけ許容差を持たせると、
 * 359.9999 で幽霊と確定結果が別の刻みになる)。
 */
function circularStep(count: number, totalAngle: number): number {
  if (count <= 1) return 0
  return totalAngle === 360 ? 360 / count : totalAngle / (count - 1)
}

/** 幽霊の上限に数える本数。閉曲線は区間の数で数える(コアの `pattern._check_copy_count` と同じ)。 */
function segmentCount(sources: readonly GhostSource[]): number {
  return sources.reduce((sum, { params }) => sum + (isPathParams(params) ? params.segments.length : 1), 0)
}

function finiteNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

/**
 * 平行移動した `params`。**元の値の上へ重ねて全鍵を揃える** ——
 * `translate` は種別ごとに「変える鍵だけ」を返すものと全部返すものが混在する
 * (コアの `duocad/verbs/move_sketch.py` の `_moved_params` と同じ理由・同じ形)。
 */
function translated(
  kind: string,
  params: EntityParams,
  dx: number,
  dy: number,
): EntityParams {
  return { ...params, ...entityKindSpec(kind).translate(params, dx, dy) }
}

/**
 * その種別の `point`(参照が持つ**xキー**)に対応する (xキー, yキー)。
 * 表に無い点の名前は null(コアの `entity_point_pair` は ValueError だが、こちらは
 * 幽霊なので描かないだけにする —— 打っている最中の状態で例外を投げない)。
 */
function entityPointPair(kind: string, point: string): readonly [string, string] | null {
  return entityKindSpec(kind).pointKeys.find(([xKey]) => xKey === point) ?? null
}

/** 2つの `params` が**完全に同じ**か(コアの `values == current` と同じ厳密比較)。 */
function sameParams(left: EntityParams, right: EntityParams): boolean {
  if (isPathParams(left) || isPathParams(right)) {
    if (!isPathParams(left) || !isPathParams(right) || left.segments.length !== right.segments.length) return false
    return left.segments.every((segment, index) => sameParams(segment.params, right.segments[index].params))
  }
  const keys = Object.keys(left)
  if (keys.length !== Object.keys(right).length) return false
  return keys.every((key) => Object.is(left[key], right[key]))
}

/**
 * `move_sketch_entities` の **`mode="rotate"`** の幽霊
 * (`duocad/verbs/move_sketch.py` の `_rotation_args` / `_rotated_params` / `_copy` の写し)。
 *
 * **中心は数値の `center` [u, v] を渡されたときだけ描く。** コアは省略時に「対象の代表点の
 * 平均」(`_center_of_targets`)を使うが、その規則をここへ写すと**規則が2箇所に増える** ——
 * 種別ごとの代表点(線分は中点・円/弧は中心・長方形は中央・ベジエは制御点の重心)が片方
 * だけ変わった瞬間、幽霊と確定結果が別の場所に出る。**描かないほうが安全**である。
 */
function rotatedTargets(
  args: Record<string, unknown>,
  sources: GhostSource[],
  wholeEntity: boolean,
): Array<{ kind: EntityKind; params: EntityParams }> {
  const center = args.center as unknown
  if (!Array.isArray(center) || center.length !== 2) return []
  const cx = finiteNumber(center[0])
  const cy = finiteNumber(center[1])
  const angleDeg = finiteNumber(args.angle)
  if (cx === null || cy === null || angleDeg === null) return []
  // **360の倍数はコアが ValueError にする**(0度と同じで、複製なら元と重なる)。
  if (angleDeg % 360 === 0) return []
  const out: Array<{ kind: EntityKind; params: EntityParams }> = []
  for (const source of sources) {
    const points = source.points ?? [null]
    // **複製は常に図形まるごと**。動かす側も、図形全体(`null`)が選ばれていれば
    // まるごと(「辺が勝つ」。コアの `_normalize_targets`)。
    if (wholeEntity || points.includes(null)) {
      // **`rotateCopies` は `true`** —— 対象そのものを回すので、「向きを変えず位置だけ回す」
      // (円形反復の複製のための挙動)ではない。
      const rotated = entityKindSpec(source.kind).rotate(source.params, cx, cy, angleDeg, true)
      const params = { ...source.params, ...rotated }
      // 複製が元と完全に重なるのもコアは ValueError(円をその中心まわりに回した場合)。
      if (wholeEntity && sameParams(params, source.params)) return []
      out.push({ kind: source.kind as EntityKind, params })
      continue
    }
    if (!entityHasMovablePoints(source.kind)) continue
    // 選ばれた点だけを回す(種別は変わらない)。同じ図形の複数の点は**積み上げる**
    // (コアの `_apply` と同じ。平行移動側と同じ理由)。
    let params = { ...(source.params as NumericParams) }
    for (const point of points) {
      const pair = entityPointPair(source.kind, point as string)
      if (pair === null) continue
      const [x, y] = rotatePoint(params[pair[0]], params[pair[1]], cx, cy, angleDeg)
      params = { ...params, [pair[0]]: x, [pair[1]]: y }
    }
    out.push({ kind: source.kind as EntityKind, params })
  }
  return out
}

/**
 * `ghostCopies` が受け取る「変換の元になる図形」。
 *
 * `points` は **`move_sketch_entities` だけ**が使う —— この verb の対象は「図形1つ全体」
 * (参照の `point` が `null` = 辺)と「図形の1点」の2種類あり、**どちらかで結果が変わる**
 * (全体なら形を変えずに動き、1点なら線分が伸びる)。反復には点の概念が無いので省略できる。
 */
export interface GhostSource {
  kind: string
  params: EntityParams
  /** 選ばれている点のxキー。`null` は図形1つ全体。省略は「全体」1つと同じ。 */
  points?: Array<string | null>
}

/**
 * **既にある図形**の、確定前の姿(幽霊)。
 *
 * `ghostEntity` との違いは対象である —— あちらは「これから打つ点」から図形を組み立てる
 * (`add_*`)。こちらは**既にスケッチに居る図形**(`sources`)を反復・平行移動・回転した姿を返す
 * (`pattern_rectangular` / `pattern_circular` / `move_sketch_entities`)。
 * どちらでもないverbは空配列(スケッチの図形を触らないverbは幽霊を持たない)。
 *
 * `sources` は**解決済みの数値**を持つ図形(`SketchState.entities` の `kind`/`params`)。
 * 呼び出し側(`App.svelte`)がどれを対象にするかを決める —— 反復は引数の `entities`、
 * 移動は共有選択集合、という違いがあり、その違いはここに持ち込まない。
 * 移動だけは**どの点が選ばれているか**(`GhostSource.points`)も要る(そちらのdocstring)。
 *
 * **反復は「増える分」だけを返す**(格子の (0,0) / 円形の i=0 を出さない)。そこは元の図形が
 * 既に本物の色で描かれている場所で、幽霊を重ねても新しい情報が1つも増えないうえ、
 * 同じ線が2本重なって Z ファイティングになる。
 */
export function ghostCopies(
  verb: string,
  args: Record<string, unknown>,
  sources: GhostSource[],
): Array<{ kind: EntityKind; params: EntityParams }> {
  if (sources.length === 0) return []
  if (verb === 'move_sketch_entities') {
    // **複製は図形まるごと**である(点だけの複製はできない。コアの `_copy`)。
    const wholeEntity = args.copy === true
    if (args.mode === 'rotate') return rotatedTargets(args, sources, wholeEntity)
    const dx = finiteNumber(args.dx)
    const dy = finiteNumber(args.dy)
    if (dx === null || dy === null) return []
    return sources.flatMap((source) => {
      const points = source.points ?? [null]
      // **同じ図形に「辺」と「点」が同時に選ばれていたら辺(全体)が勝つ**
      // (コアの `_normalize_targets`。両方を素直に当てるとその点だけ2回動く)。
      if (wholeEntity || points.includes(null)) {
        return [{ kind: source.kind as EntityKind, params: translated(source.kind, source.params, dx, dy) }]
      }
      if (!entityHasMovablePoints(source.kind)) return [] // コアも断る(閉曲線は1点だけ動かすと開く)
      // 点だけを動かす —— **形が変わる**(線分が伸びる)ので、図形ごと平行移動しては
      // ならない。同じ図形の複数の点は**積み上げてから**1つの姿にする(コアの `_apply`)。
      let params = { ...(source.params as NumericParams) }
      for (const point of points) {
        const pair = entityPointPair(source.kind, point as string)
        if (pair === null) continue
        params = { ...params, [pair[0]]: params[pair[0]] + dx, [pair[1]]: params[pair[1]] + dy }
      }
      return [{ kind: source.kind as EntityKind, params }]
    })
  }
  if (verb === 'pattern_rectangular') {
    const dx = finiteNumber(args.dx)
    const dy = finiteNumber(args.dy)
    const nx = finiteNumber(args.nx)
    const ny = finiteNumber(args.ny)
    if (dx === null || dy === null || nx === null || ny === null) return []
    if (nx < 1 || ny < 1 || !Number.isInteger(nx) || !Number.isInteger(ny)) return []
    if (segmentCount(sources) * (nx * ny - 1) > GHOST_COPY_LIMIT) return []
    const out: Array<{ kind: EntityKind; params: EntityParams }> = []
    for (const source of sources) {
      for (let j = 0; j < ny; j += 1) {
        for (let i = 0; i < nx; i += 1) {
          if (i === 0 && j === 0) continue // 元の図形の位置(docstring)
          out.push({
            kind: source.kind as EntityKind,
            params: translated(source.kind, source.params, i * dx, j * dy),
          })
        }
      }
    }
    return out
  }
  if (verb === 'pattern_circular') {
    const center = args.center as unknown
    if (!Array.isArray(center) || center.length !== 2) return []
    const cx = finiteNumber(center[0])
    const cy = finiteNumber(center[1])
    const count = finiteNumber(args.count)
    const totalAngle = finiteNumber(args.total_angle)
    if (cx === null || cy === null || count === null || totalAngle === null) return []
    if (count < 1 || !Number.isInteger(count)) return []
    if (segmentCount(sources) * (count - 1) > GHOST_COPY_LIMIT) return []
    // **`rotate_copies` は引数に無い** —— UIは送らず、コアの既定(`True`)が効く
    // (`duocad/verbs/pattern.py` の `pattern_circular`)。ここも同じ既定を使う。
    const step = circularStep(count, totalAngle)
    const out: Array<{ kind: EntityKind; params: EntityParams }> = []
    for (const source of sources) {
      const spec = entityKindSpec(source.kind)
      for (let i = 1; i < count; i += 1) {
        out.push({
          kind: source.kind as EntityKind,
          params: spec.rotate(source.params, cx, cy, i * step, true),
        })
      }
    }
    return out
  }
  return []
}
