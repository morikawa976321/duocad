/**
 * `web/src/entityKinds.ts` の `snapSketchPoint`(スケッチの点入力のスナップ3段)を**実際に評価する**口。
 * `tests/test_ts_evaluators.py` が `node` でこれを走らせる。
 *
 * クリック・幽霊・カーソル強調はどれもこの1本を通る(通っていること自体は `smoke-sketch.mjs` が
 * 実ブラウザで見る)。ここで見るのは落ちる先の規則 —— 落ちたら、吸い付いて見える位置か確定する位置が
 * その種別でずれる。
 *
 * 期待値はこのファイルが自前の三角関数で出す(製品の `rectangleCorners` を借りると、同じ間違いを
 * 両側で共有して素通りする)。
 */
import assert from 'node:assert/strict'

import './ts_resolve_hook.mjs'
const { entityHandles, snapSketchPoint, snapToDatumAxis } = await import(new URL('../web/src/entityKinds.ts', import.meta.url).href)
const { viewResolution } = await import(new URL('../web/src/adaptiveResolution.ts', import.meta.url).href)

const ENTITIES = {
  circle: { kind: 'circle', params: { cx: 60, cy: 20, diameter: 20 } },
  ellipse: { kind: 'ellipse', params: { cx: -40, cy: 15, width: 30, height: 12, angle: 25 } },
  rectangle: { kind: 'rectangle', params: { x: 10, y: 10, width: 30, height: 20 } },
  tilted: { kind: 'rectangle', params: { x: 85, y: 5, width: 24, height: 12, angle: 35 } },
  line: { kind: 'line', params: { x0: 0, y0: 0, x1: 10, y1: 0 } },
  shifted: { kind: 'line', params: { x0: 0, y0: 0.5, x1: 10, y1: 0.5 } },
  vertical: { kind: 'line', params: { x0: 3.5, y0: -5, x1: 3.5, y1: 5 } },
  diagonal: { kind: 'line', params: { x0: 0, y0: 0, x1: 10, y1: 10 } },
  slanted: { kind: 'line', params: { x0: 0.3, y0: -0.2, x1: 10.1, y1: 3.4 } },
  cell: { kind: 'line', params: { x0: 0.2, y0: 0.3, x1: 0.7, y1: 0.4 } },
  stub: { kind: 'line', params: { x0: 0, y0: 0, x1: 10.4, y1: 0 } },
  arcEnd: { kind: 'arc', params: { cx: -8, cy: -8, radius: 4, start_deg: 0, end_deg: 120 } },
  arcQuarter: { kind: 'arc', params: { cx: 0, cy: 0, radius: 10, start_deg: 0, end_deg: 90 } },
  arcOff: { kind: 'arc', params: { cx: 3, cy: -2, radius: 5, start_deg: 30, end_deg: 200 } },
  bezier: { kind: 'bezier', params: { x0: 0, y0: 0, cx1: 3.2, cy1: 5.1, cx2: 7.7, cy2: 5.3, x1: 10, y1: 0.3 } },
}
const entityOf = (id) => ENTITIES[id]
const snap = (u, v, hit, roundGrid = true) => snapSketchPoint(u, v, hit, entityOf, undefined, roundGrid)

// ============================================================== 何にも当たっていない
assert.deepEqual(snap(73.4, 5.35, null), [73, 5], '点を待っている間は 1mm へ丸める')
assert.deepEqual(snap(73.4, 5.35, null, false), [73.4, 5.35], '選択のクリックでは丸めない')
assert.deepEqual(snap(1.2, 3.4, { entityId: 'gone', point: null }), [1, 3], '図形が引けなければ丸めへ落ちる')

// ============================================================== snapAt(角・交点)はそのまま
assert.deepEqual(
  snap(1.2, 3.4, { entityId: 'circle', point: null, snapAt: [7.25, 8.5] }),
  [7.25, 8.5],
  'snapAt があれば図形へ射影し直さない',
)

// ============================================================== 点マーカーの上はその点に完全一致
{
  const corner = entityHandles('rectangle', ENTITIES.rectangle.params)[0]
  assert.deepEqual(
    snap(corner.u + 0.31, corner.v - 0.27, { entityId: 'rectangle', point: corner.key }),
    [corner.u, corner.v],
    '点マーカーに当たっていれば、ずれて押してもその点の座標',
  )
  const end = entityHandles('line', ENTITIES.line.params).find((handle) => handle.key === 'x1')
  assert.deepEqual(snap(9.6, 0.4, { entityId: 'line', point: 'x1' }), [end.u, end.v])
}

// ============================================================== 円の線の上は半径ちょうど
{
  const { cx, cy, diameter } = ENTITIES.circle.params
  const radius = diameter / 2
  for (const [u, v] of [[cx + radius + 0.4, cy + 0.4], [cx - 6.8, cy + 7.9], [cx + 0.2, cy - radius + 0.5]]) {
    const [su, sv] = snap(u, v, { entityId: 'circle', point: null })
    assert.ok(
      Math.abs(Math.hypot(su - cx, sv - cy) - radius) < 1e-9,
      `円の上に落ちない: (${u}, ${v}) → (${su}, ${sv})`,
    )
  }
}

// ============================================================== 傾いた長方形は、傾いた辺の上
{
  const { x, y, width, angle } = ENTITIES.tilted.params
  const rad = (angle * Math.PI) / 180
  const start = [x, y]
  const end = [x + width * Math.cos(rad), y + width * Math.sin(rad)]
  const middle = [(start[0] + end[0]) / 2, (start[1] + end[1]) / 2]
  // 辺の中ほどから、辺に垂直な向きへ 0.4mm 外す(軸平行前提の snap なら外接箱の辺へ落ちてミリ単位で外れる)
  const [su, sv] = snap(middle[0] + 0.4 * Math.sin(rad), middle[1] - 0.4 * Math.cos(rad), {
    entityId: 'tilted',
    point: null,
  })
  const du = end[0] - start[0]
  const dv = end[1] - start[1]
  const off = Math.abs((su - start[0]) * dv - (sv - start[1]) * du) / width
  const along = ((su - start[0]) * du + (sv - start[1]) * dv) / width
  assert.ok(off < 1e-9, `傾いた辺に乗らない: 辺からの距離 ${off}mm`)
  assert.ok(along > 0 && along < width, `辺の範囲の外へ落ちた: 辺に沿う位置 ${along}mm`)
}

// ============================================================== 楕円の線の上は楕円そのもの(折れ線の上ではない)
// 以下の楕円の3件は「最近点へ落ちる」規則を見るので、格子の線との交点へ寄せない(roundGrid=false。寄せる側は下の別の節)。
{
  const { cx, cy, width, height, angle } = ENTITIES.ellipse.params
  const rad = (angle * Math.PI) / 180
  const local = (u, v) => [(u - cx) * Math.cos(rad) + (v - cy) * Math.sin(rad), -(u - cx) * Math.sin(rad) + (v - cy) * Math.cos(rad)]
  for (const [u, v] of [[cx + 16, cy + 7], [cx - 3, cy + 6.5], [cx + 1, cy - 9], [cx - 14, cy - 4]]) {
    for (const resolution of [undefined, { angularDeflection: 0.6, chordTolerance: 2 }]) {
      const [su, sv] = snapSketchPoint(u, v, { entityId: 'ellipse', point: null }, entityOf, resolution, false)
      const [x, y] = local(su, sv)
      const residual = Math.abs((x / (width / 2)) ** 2 + (y / (height / 2)) ** 2 - 1)
      assert.ok(residual < 1e-9, `楕円の上に落ちない: (${u}, ${v}) → (${su}, ${sv}) 残差 ${residual}`)
      // 最近点なら、落ちた点からカーソルへの向きは楕円の接線に直交する。
      const tx = -(width / 2) * (y / (height / 2))
      const ty = (height / 2) * (x / (width / 2))
      const [qx, qy] = local(u, v)
      const dot = ((qx - x) * tx + (qy - y) * ty) / (Math.hypot(qx - x, qy - y) * Math.hypot(tx, ty))
      assert.ok(Math.abs(dot) < 1e-9, `楕円の最近点でない: (${u}, ${v}) → (${su}, ${sv}) cos ${dot}`)
    }
  }
}

// 極端に細い楕円を強く拡大しても最近点に落ちる(ニュートン法は反対側の根へ飛んだ。sol レビュー 2026-10-17 の再現値)。
// 答え合わせは楕円を細かく刻んだ点のうち最も近いもの(刻み 2π/2e6 → 最近点の距離の誤差は 1e-9mm 級)。
{
  const flat = { kind: 'ellipse', params: { cx: 0, cy: 0, width: 20, height: 0.002, angle: 0 } }
  const nearest = (u, v) => {
    let best = Infinity
    const steps = 2_000_000
    for (let i = 0; i < steps; i += 1) {
      const t = (2 * Math.PI * i) / steps
      best = Math.min(best, Math.hypot(10 * Math.cos(t) - u, 0.001 * Math.sin(t) - v))
    }
    return best
  }
  const onCurve = [9.999, -0.000014141782065918276]
  // 長軸のごく近くの内側の点(s + 1 の桁落ち・0 除算。sol レビュー 2026-10-17)も入れる。
  for (const [u, v] of [[9.999, -0.00008], onCurve, [3.2, 0.0004], [-9.9995, 0.0002], [3.2, 1e-18], [3.2, 1e-20], [-3.2, -1e-20]]) {
    for (const worldPerPixel of [0.0001, 0.00001]) {
      const [su, sv] = snapSketchPoint(u, v, { entityId: 'flat', point: null }, () => flat, viewResolution(worldPerPixel, 20), false)
      const got = Math.hypot(su - u, sv - v)
      const best = nearest(u, v)
      assert.ok(got <= best + 1e-9, `細い楕円で最近点に落ちない: (${u}, ${v}) → (${su}, ${sv}) 距離 ${got} / 最近 ${best}`)
    }
  }
}

// 回した細い楕円の長軸の上の点(局所座標へ戻す丸めで短軸の座標が 0 近くの微小値になる)。
{
  const turned = { kind: 'ellipse', params: { cx: 1, cy: 2, width: 20, height: 0.002, angle: 30 } }
  const rad = (30 * Math.PI) / 180
  for (const along of [3.2, -7.5, 0.4]) {
    const u = 1 + along * Math.cos(rad)
    const v = 2 + along * Math.sin(rad)
    const [su, sv] = snapSketchPoint(u, v, { entityId: 'turned', point: null }, () => turned, viewResolution(0.00001, 20), false)
    let best = Infinity
    for (let i = 0; i < 2_000_000; i += 1) {
      const t = (2 * Math.PI * i) / 2_000_000
      const x = 10 * Math.cos(t)
      const y = 0.001 * Math.sin(t)
      best = Math.min(best, Math.hypot(1 + x * Math.cos(rad) - y * Math.sin(rad) - u, 2 + x * Math.sin(rad) + y * Math.cos(rad) - v))
    }
    const got = Math.hypot(su - u, sv - v)
    assert.ok(got <= best + 1e-9, `回した細い楕円で最近点に落ちない: 長軸上 ${along} → 距離 ${got} / 最近 ${best}`)
  }
}

// ============================================================== 線の上は、格子の線との交点へ止まる
// 線に当たると 1mm の丸めが消えて、線の上の格子点が置けなかった。期待値は輪郭と全部の格子線の交点を
// このファイルが自前で数え、落とした点にいちばん近いものを取る(製品の「前後4本の格子線だけ見る」絞り込みを借りない)。
const hitOf = (entityId) => ({ entityId, point: null })
assert.deepEqual(snap(7.3, 0.4, hitOf('line')), [7, 0], '水平線の上は線に沿って 1mm の目へ')
assert.deepEqual(snap(7.6, -0.3, hitOf('line')), [8, 0])
assert.deepEqual(snap(7.3, 0.9, hitOf('shifted')), [7, 0.5], '格子線と重ならない水平線でも u の整数へ')
assert.deepEqual(snap(3.9, 2.2, hitOf('vertical')), [3.5, 2], '垂直線は v の整数へ')
assert.deepEqual(snap(3.4, 3.7, hitOf('diagonal')), [4, 4], '45度の線は格子点へ')
assert.deepEqual(snap(10.3, 0.1, hitOf('stub')), [10, 0], '線の端の先(10.4 まで)で、次の目 11 へは行かない')
{
  const [u, v] = snap(10.3, 0.1, hitOf('stub'), false)
  assert.ok(Math.abs(u - 10.3) < 1e-12 && v === 0, `点を待たないクリックは丸めない: ${u}, ${v}`)
}
assert.deepEqual(snap(0.5, 0.5, hitOf('cell')), snap(0.5, 0.5, hitOf('cell'), false), '格子の1目に収まる線は落とした点のまま')
assert.deepEqual(snap(5, 5, hitOf('bezier')), snap(5, 5, hitOf('bezier'), false), 'ベジエは落とした点のまま')

const near = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1])
const isGridCrossing = ([u, v]) => Math.abs(u - Math.round(u)) < 1e-12 || Math.abs(v - Math.round(v)) < 1e-12
const nearestOf = (points, target) => points.reduce((best, point) => (near(point, target) < near(best, target) ? point : best))
const lineCrossings = ({ x0, y0, x1, y1 }) => {
  const out = []
  if (x0 !== x1) for (let k = Math.ceil(Math.min(x0, x1)); k <= Math.floor(Math.max(x0, x1)); k += 1) out.push([k, y0 + ((k - x0) / (x1 - x0)) * (y1 - y0)])
  if (y0 !== y1) for (let k = Math.ceil(Math.min(y0, y1)); k <= Math.floor(Math.max(y0, y1)); k += 1) out.push([x0 + ((k - y0) / (y1 - y0)) * (x1 - x0), k])
  return out
}
const circleCrossings = ({ cx, cy, diameter }) => {
  const radius = diameter / 2
  const out = []
  for (let k = Math.ceil(cx - radius); k <= Math.floor(cx + radius); k += 1) {
    const half = Math.sqrt(Math.max(0, radius * radius - (k - cx) ** 2))
    out.push([k, cy + half], [k, cy - half])
  }
  for (let k = Math.ceil(cy - radius); k <= Math.floor(cy + radius); k += 1) {
    const half = Math.sqrt(Math.max(0, radius * radius - (k - cy) ** 2))
    out.push([cx + half, k], [cx - half, k])
  }
  return out
}

// 斜めの線: カーソルを線に沿って動かしながら法線方向に 0.3mm ずらし、毎回、輪郭の上かつ最も近い交点へ落ちる
{
  const { x0, y0, x1, y1 } = ENTITIES.slanted.params
  const length = Math.hypot(x1 - x0, y1 - y0)
  const [ux, uy] = [(x1 - x0) / length, (y1 - y0) / length]
  const all = lineCrossings(ENTITIES.slanted.params)
  for (let step = 0; step <= 80; step += 1) {
    const along = 0.05 + (step / 80) * (length - 0.1)
    const side = step % 2 === 0 ? 0.3 : -0.3
    const raw = [x0 + ux * along - uy * side, y0 + uy * along + ux * side]
    const foot = [x0 + ux * along, y0 + uy * along]
    const got = snap(raw[0], raw[1], hitOf('slanted'))
    const off = Math.abs((got[0] - x0) * uy - (got[1] - y0) * ux)
    assert.ok(off < 1e-9, `斜めの線から外れた: ${got} 線からの距離 ${off}`)
    assert.ok(isGridCrossing(got), `格子の線の上でない: ${got}`)
    assert.ok(Math.abs(near(got, foot) - near(nearestOf(all, foot), foot)) < 1e-9, `最も近い交点でない: ${raw} → ${got}`)
  }
}

// 円: 角度を振って、半径方向に ±0.4mm ずらす
{
  const { cx, cy, diameter } = ENTITIES.circle.params
  const radius = diameter / 2
  const all = circleCrossings(ENTITIES.circle.params)
  for (let step = 0; step < 49; step += 1) {
    const angle = ((3 + step * 7.3) * Math.PI) / 180
    const side = step % 2 === 0 ? 0.4 : -0.4
    const foot = [cx + radius * Math.cos(angle), cy + radius * Math.sin(angle)]
    const raw = [cx + (radius + side) * Math.cos(angle), cy + (radius + side) * Math.sin(angle)]
    const got = snap(raw[0], raw[1], hitOf('circle'))
    assert.ok(Math.abs(Math.hypot(got[0] - cx, got[1] - cy) - radius) < 1e-9, `円の上でない: ${got}`)
    assert.ok(isGridCrossing(got), `格子の線の上でない: ${got}`)
    assert.ok(Math.abs(near(got, foot) - near(nearestOf(all, foot), foot)) < 1e-9, `最も近い交点でない: ${raw} → ${got}`)
  }
}

// 円弧: 両端の外までカーソルを振る(落とした点は端に丸められる)。端が格子線に載る弧(arcEnd の終端は u=-10、arcQuarter は両端)では、
// 求根が端の交点を浮動小数の誤差で落とし、遠くの交点を返したことがある(composer レビュー 2026-12-09 の再現値 (-10.2, -4.4))
{
  const toRad = (deg) => (deg * Math.PI) / 180
  for (const name of ['arcEnd', 'arcQuarter', 'arcOff']) {
    const { cx, cy, radius, start_deg: start, end_deg: end } = ENTITIES[name].params
    const sweep = end - start
    const at = (deg) => [cx + radius * Math.cos(toRad(deg)), cy + radius * Math.sin(toRad(deg))]
    const inArc = (point) => {
      const deg = (Math.atan2(point[1] - cy, point[0] - cx) * 180) / Math.PI
      const offset = (((deg - start) % 360) + 360) % 360
      return offset <= sweep + 1e-9 || offset >= 360 - 1e-9
    }
    const onGrid = (value) => Math.abs(value - Math.round(value)) < 1e-9
    // 輪郭と全格子線の交点(弧の外の交点は捨て、格子線に載る端は足す)
    const all = circleCrossings({ cx, cy, diameter: radius * 2 }).filter(inArc)
    for (const tip of [at(start), at(end)]) {
      if (onGrid(tip[0])) all.push([Math.round(tip[0]), tip[1]])
      if (onGrid(tip[1])) all.push([tip[0], Math.round(tip[1])])
    }
    for (let step = 0; step <= 40; step += 1) {
      const deg = start - 6 + ((sweep + 12) * step) / 40
      const clamped = Math.min(end, Math.max(start, deg))
      const foot = at(clamped)
      const side = step % 2 === 0 ? 0.3 : -0.3
      const raw = [cx + (radius + side) * Math.cos(toRad(deg)), cy + (radius + side) * Math.sin(toRad(deg))]
      const got = snap(raw[0], raw[1], hitOf(name))
      assert.ok(Math.abs(Math.hypot(got[0] - cx, got[1] - cy) - radius) < 1e-9 && inArc(got), `${name}: 弧の上でない: ${raw} → ${got}`)
      assert.ok(isGridCrossing(got), `${name}: 格子の線の上でない: ${raw} → ${got}`)
      assert.ok(Math.abs(near(got, foot) - near(nearestOf(all, foot), foot)) < 1e-9, `${name}: 最も近い交点でない: ${raw} → ${got}`)
    }
  }
  const [u, v] = snap(-10.2, -4.4, hitOf('arcEnd'))
  assert.ok(u === -10 && Math.abs(v - (-8 + 4 * Math.sin(toRad(120)))) < 1e-9, `弧の終端(格子線に載る)へ寄らない: ${u}, ${v}`)
}

// 楕円と傾いた長方形: 輪郭の上のまま、格子の線の上へ
{
  const { cx, cy, width, height, angle } = ENTITIES.ellipse.params
  const rad = (angle * Math.PI) / 180
  for (const [u, v] of [[cx + 16, cy + 7], [cx - 3, cy + 6.5], [cx + 1, cy - 9], [cx - 14, cy - 4]]) {
    const got = snap(u, v, hitOf('ellipse'))
    const x = (got[0] - cx) * Math.cos(rad) + (got[1] - cy) * Math.sin(rad)
    const y = -(got[0] - cx) * Math.sin(rad) + (got[1] - cy) * Math.cos(rad)
    assert.ok(Math.abs((x / (width / 2)) ** 2 + (y / (height / 2)) ** 2 - 1) < 1e-9, `楕円の上でない: ${got}`)
    assert.ok(isGridCrossing(got), `格子の線の上でない: ${got}`)
  }
  const { x, y, width: w, angle: a } = ENTITIES.tilted.params
  const turn = (a * Math.PI) / 180
  const got = snap(x + (w / 2) * Math.cos(turn) + 0.4 * Math.sin(turn), y + (w / 2) * Math.sin(turn) - 0.4 * Math.cos(turn), hitOf('tilted'))
  const off = Math.abs((got[0] - x) * Math.sin(turn) - (got[1] - y) * Math.cos(turn))
  assert.ok(off < 1e-9 && isGridCrossing(got), `傾いた辺の上の格子の線でない: ${got} 辺からの距離 ${off}`)
}

// ============================================================== 原点の軸(本人判断 2026-11-05: 軸の上も 1mm へ丸める)
// 軸は基準平面のスケッチでは格子線と重なる。丸めないと軸の上の格子点 (20, 0) がマウスで置けなかった(19.99998 になった)
assert.deepEqual(snapToDatumAxis([0, 0], [1, 0], 19.99998, 0.3), [20, 0], 'XY の X 軸: 軸の上の格子点へ')
assert.deepEqual(snapToDatumAxis([0, 0], [0, 1], 0.2, 20.000005), [0, 20], 'XY の Y 軸: 軸の上の格子点へ')
assert.deepEqual(snapToDatumAxis([0, 0], [-1, 0], -7.4, 0), [-7, 0], '軸の向きが負でも同じ点')
assert.deepEqual(snapToDatumAxis([3, -2], [0, 0], 10, 10), [3, -2], '平面に垂直な軸は原点へ')
{
  // 面に貼ったスケッチで斜めに写る軸: 原点から平面上で整数 mm の位置(格子点とは限らない)
  const origin = [1.25, -0.5]
  const [du, dv] = [0.6, 0.8]
  const [su, sv] = snapToDatumAxis(origin, [du * 0.5, dv * 0.5], 1.25 + 6.8 * du + 0.1 * dv, -0.5 + 6.8 * dv - 0.1 * du)
  assert.ok(Math.abs(su - (1.25 + 7 * du)) < 1e-12 && Math.abs(sv - (-0.5 + 7 * dv)) < 1e-12, `斜めの軸の丸め: (${su}, ${sv})`)
}

console.log('ok')
