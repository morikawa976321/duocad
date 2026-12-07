/**
 * スケッチの描く5verbが、集めた点と打った寸法から形を出す純関数。`sketch.ts` から切り出してあるのは、
 * ここだけが `import type` しか持たず `node` で直接評価できるため(`tests/eval_sketch_geometry.mjs`)。
 * 打った寸法が優先で、空欄は集めた点から導く。作れない形は `null`(呼び出し側が理由を出す)。
 */
import type { Point2 } from '../session'

const DEG = 180 / Math.PI

function dimension(typed: number | undefined, fallback: number): number {
  return typed === undefined ? fallback : typed
}

/** 中心 `c` から見た点 `p` の角度(度・反時計回り・X軸から・[0,360))。 */
function angleDeg(c: Point2, p: Point2): number {
  return ((Math.atan2(p[1] - c[1], p[0] - c[0]) * DEG) % 360 + 360) % 360
}

function cross(ax: number, ay: number, bx: number, by: number): number {
  return ax * by - ay * bx
}

/** 線分の終点。角度は度・反時計回り・スケッチ平面のX軸から(`add_arc` と同じ規約)。角度だけ打てば長さはマウスまで。長さ0は作れない。 */
export function lineFromPoints(
  p0: Point2,
  p1: Point2,
  typedLength: number | undefined,
  typedAngleDeg: number | undefined,
): { p0: Point2; p1: Point2 } | null {
  const du = p1[0] - p0[0]
  const dv = p1[1] - p0[1]
  const length = dimension(typedLength, Math.hypot(du, dv))
  const angle = dimension(typedAngleDeg, Math.atan2(dv, du) * DEG)
  if (!(length > 0)) return null
  const [cos, sin] = unitAtDeg(angle)
  return { p0, p1: [p0[0] + length * cos, p0[1] + length * sin] }
}

/** 90度の倍数は厳密な (cos, sin) を返す(`Math.cos(Math.PI/2)` は 6e-17 で、90度の線の終点の座標に 1e-15 台のずれが入る)。 */
function unitAtDeg(deg: number): [number, number] {
  const turn = ((deg % 360) + 360) % 360
  if (turn % 90 === 0) return [[1, 0], [0, 1], [-1, 0], [0, -1]][turn / 90] as [number, number]
  const rad = deg / DEG
  return [Math.cos(rad), Math.sin(rad)]
}

/**
 * 線分の長さ・角度(表示専用。`add_line` の `NumberArgSpec.live` から呼ぶ)。`build` が送るのは `p0`/`p1` だけで
 * `length`/`angle_deg` は畳まれて消えるため、空欄の薄字に出す値は `p0`/`p1` から作り直す。
 */
export function lineLength(p0: Point2, p1: Point2): number {
  return Math.hypot(p1[0] - p0[0], p1[1] - p0[1])
}

export function lineAngleDeg(p0: Point2, p1: Point2): number {
  return angleDeg(p0, p1)
}

/** `from` から見た `to` を、傾き `angle`(度・反時計)の長方形の軸の座標 [幅の向き, 高さの向き] にする。 */
function alongTilted(from: Point2, to: Point2, angle: number): [number, number] {
  const [cos, sin] = unitAtDeg(angle)
  const dx = to[0] - from[0]
  const dy = to[1] - from[1]
  return [dx * cos + dy * sin, dy * cos - dx * sin]
}

/**
 * 1つ目の角と対角から、傾き `angle` の長方形。幅と高さは傾けた軸の向きに測る。返す `corner` は基準の角。
 * 幅と高さを両方打ったときは打った符号が向きを決める(正は軸の正の側、負は逆側。マウスの位置は見ない)。
 * 片方しか打っていなければ、打った寸法も「引いた向き」へ伸ばす(符号は対角がどちら側かで決まる)ので、負は作れない。
 * `opposite === corner`(点を1つ置いて寸法だけ打つ経路)では正側。
 */
export function rectFromPoints(
  corner: Point2,
  opposite: Point2,
  typedWidth: number | undefined,
  typedHeight: number | undefined,
  angle = 0,
): { corner: Point2; width: number; height: number } | null {
  const both = typedWidth !== undefined && typedHeight !== undefined
  const [du, dv] = alongTilted(corner, opposite, angle)
  const width = both ? Math.abs(typedWidth) : dimension(typedWidth, Math.abs(du))
  const height = both ? Math.abs(typedHeight) : dimension(typedHeight, Math.abs(dv))
  if (!(width > 0) || !(height > 0)) return null
  const u = (both ? typedWidth : du) < 0 ? -width : 0
  const v = (both ? typedHeight : dv) < 0 ? -height : 0
  const [cos, sin] = unitAtDeg(angle)
  return { corner: [corner[0] + u * cos - v * sin, corner[1] + u * sin + v * cos], width, height }
}

/** 中心と角の1点から、傾き `angle` の長方形の全幅と全高。打った寸法の符号は見ない(中心から両側へ伸びる)。 */
export function centerRectFromPoints(
  center: Point2,
  rim: Point2,
  typedWidth: number | undefined,
  typedHeight: number | undefined,
  angle = 0,
): { center: Point2; width: number; height: number } | null {
  const [du, dv] = alongTilted(center, rim, angle)
  const width = Math.abs(dimension(typedWidth, 2 * Math.abs(du)))
  const height = Math.abs(dimension(typedHeight, 2 * Math.abs(dv)))
  if (!(width > 0) || !(height > 0)) return null
  return { center, width, height }
}

export function circleFromPoints(
  center: Point2,
  rim: Point2,
  typedDiameter: number | undefined,
): { center: Point2; diameter: number } | null {
  const diameter = dimension(typedDiameter, 2 * Math.hypot(rim[0] - center[0], rim[1] - center[1]))
  if (!(diameter > 0)) return null
  return { center, diameter }
}

/**
 * 中心・1本目の軸の端・2本目の軸の長さを決める点から `add_ellipse` の引数を出す。
 * 1本目の軸の端が向き(`angle`)と `width`(中心までの距離の2倍)を、3点目が `height`(1本目の軸の直線からの距離の2倍)を決める。
 * 打った寸法が優先で、寸法を打ってあれば対応する点は無くてよい(`sketch.ts` の `when`)。点も寸法も無い寸法があれば `null`。
 */
export function ellipseFromPoints(
  center: Point2,
  axisEnd: Point2 | undefined,
  via: Point2 | undefined,
  typed: { width?: number; height?: number; angle?: number },
): { center: Point2; width: number; height: number; angle: number } | null {
  const axisAngle = axisEnd ? Math.atan2(axisEnd[1] - center[1], axisEnd[0] - center[0]) * DEG : 0
  const angle = dimension(typed.angle, axisAngle)
  const width = typed.width ?? (axisEnd ? 2 * Math.hypot(axisEnd[0] - center[0], axisEnd[1] - center[1]) : NaN)
  const rad = angle / DEG
  const height =
    typed.height ??
    (via ? 2 * Math.abs(cross(Math.cos(rad), Math.sin(rad), via[0] - center[0], via[1] - center[1])) : NaN)
  if (!(width > 0) || !(height > 0)) return null
  return { center, width, height, angle }
}

function circumcenter(a: Point2, b: Point2, c: Point2): Point2 | null {
  const d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
  if (d === 0) return null
  const sa = a[0] * a[0] + a[1] * a[1]
  const sb = b[0] * b[0] + b[1] * b[1]
  const sc = c[0] * c[0] + c[1] * c[1]
  return [
    (sa * (b[1] - c[1]) + sb * (c[1] - a[1]) + sc * (a[1] - b[1])) / d,
    (sa * (c[0] - b[0]) + sb * (a[0] - c[0]) + sc * (b[0] - a[0])) / d,
  ]
}

/**
 * 始点・終点・円弧上の点(と半径)から `add_arc` の引数を出す。
 *
 * 層をまたぐ契約: `duocad/kernel_sketch.py` の弧は `sweep = (end_deg - start_deg) % 360` で必ず反時計回りだが、
 * 幽霊(`entityKinds.ts` の `arcPoints`)は差の符号どおりに描く。そのため常に `start_deg <= end_deg` を出す
 * (時計回りの弧は始点と終点を入れ替える。`end_deg` は360を超えうるが、どちらも差しか見ない)。
 * 向きは弧の中点が `via` と同じ側かで決める(優弧/劣弧の大小比較ではちょうど半円で破れる)。
 */
export function arcFromPoints(
  p0: Point2,
  p1: Point2,
  via: Point2,
  typedRadius: number | undefined,
): { center: Point2; radius: number; start_deg: number; end_deg: number } | null {
  const du = p1[0] - p0[0]
  const dv = p1[1] - p0[1]
  const chord = Math.hypot(du, dv)
  if (chord === 0) return null
  const side = cross(du, dv, via[0] - p0[0], via[1] - p0[1])
  if (side === 0) return null
  const found = circumcenter(p0, p1, via)
  if (found === null) return null

  // 中心が `via` と同じ側にある ⇔ 優弧。半径を打ち直したときの向きの引き継ぎに使う。
  const major = Math.sign(cross(du, dv, found[0] - p0[0], found[1] - p0[1])) === Math.sign(side)
  let center = found
  let radius = Math.hypot(found[0] - p0[0], found[1] - p0[1])

  if (typedRadius !== undefined) {
    const half = chord / 2
    if (!(typedRadius >= half)) return null
    radius = typedRadius
    const offset = Math.sqrt(radius * radius - half * half)
    // p0→p1 の左向き単位法線。`via` はもう円の上に無いので、side と major だけを引き継ぐ。
    const shift = (major ? 1 : -1) * Math.sign(side) * offset
    center = [
      (p0[0] + p1[0]) / 2 + shift * (-dv / chord),
      (p0[1] + p1[1]) / 2 + shift * (du / chord),
    ]
  }

  const a0 = angleDeg(center, p0)
  const a1 = angleDeg(center, p1)
  const sweep = (a1 - a0 + 360) % 360
  const mid = (a0 + sweep / 2) / DEG
  const midPoint: Point2 = [
    center[0] + radius * Math.cos(mid),
    center[1] + radius * Math.sin(mid),
  ]
  const forward = cross(du, dv, midPoint[0] - p0[0], midPoint[1] - p0[1]) * side > 0
  return forward
    ? { center, radius, start_deg: a0, end_deg: a0 + sweep }
    : { center, radius, start_deg: a1, end_deg: a1 + (360 - sweep) }
}
