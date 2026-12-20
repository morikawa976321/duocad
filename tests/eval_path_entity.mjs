/**
 * 閉曲線(`path`)の画面側の幾何(`web/src/entityKinds.ts`)。`tests/test_ts_evaluators.py` が `node` でこれを走らせる。
 *
 * 落ちたら、閉曲線の線が区間の継ぎ目で飛ぶ、点を置くときに違う区間へ吸い付く、または幽霊が確定と違う形になる。
 */
import assert from 'node:assert/strict'
import './ts_resolve_hook.mjs'

const { entityMidpoints, entityPieces, entityPoints, entityVisualCorners, ghostCopies, GHOST_COPY_LIMIT, sketchIntersections, snapToEntityGrid, snapToSketchEntity } =
  await import('../web/src/entityKinds.ts')

const line = (x0, y0, x1, y1) => ({ kind: 'line', params: { x0, y0, x1, y1 } })
const arc = (cx, cy, radius, start_deg, end_deg) => ({ kind: 'arc', params: { cx, cy, radius, start_deg, end_deg } })
const near = (a, b, message) => assert.ok(Math.hypot(a[0] - b[0], a[1] - b[1]) < 1e-9, `${message}: ${a} / ${b}`)

// 長穴: 下の線だけ逆向きに持ち、円弧は常に反時計回りなので、区間の向きは1周の向きとそろわない
const slot = { segments: [line(10, 0, 0, 0), arc(10, 5, 5, -90, 90), line(10, 10, 0, 10), arc(0, 5, 5, 90, 270)] }
const pieces = entityPieces('path', slot)
assert.equal(pieces.length, 4)
pieces.forEach((piece, index) => near(piece.at(-1), pieces[(index + 1) % 4][0], `区間 ${index} の終わりが次の始まり`))
const outline = entityPoints('path', slot)
const longest = Math.max(...outline.slice(1).map(([u, v], index) => Math.hypot(u - outline[index][0], v - outline[index][1])))
assert.ok(longest <= 10 + 1e-9, `折れ線に、区間の端どうしを飛び越える線が無い: ${longest}`)
// 逆回りに並んだ1周と、2区間だけの1周(両端が互いに重なる)
const reversed = entityPieces('path', { segments: [...slot.segments].reverse() })
reversed.forEach((piece, index) => near(piece.at(-1), reversed[(index + 1) % 4][0], `逆回り ${index}`))
const half = entityPieces('path', { segments: [line(0, 0, 10, 0), arc(5, 0, 5, 0, 180)] })
near(half[0].at(-1), half[1][0], '2区間')
near(half[1].at(-1), half[0][0], '2区間の閉じ目')

// 吸着: 最も近い区間だけで決める
near(snapToSketchEntity({ kind: 'path', params: slot }, '0.x0', 99, 99), [10, 0], '点の名前はその座標')
near(snapToSketchEntity({ kind: 'path', params: slot }, null, 3.4, 0.2), [3.4, 0], '線の上')
near(snapToEntityGrid('path', slot, 3.4, 0.2), [3, 0], '格子の線との交点')
const short = { segments: [line(0.2, 0.2, 0.8, 0.3), line(0.8, 0.3, 5, 5), line(5, 5, 0.2, 0.2)] }
const onShort = snapToEntityGrid('path', short, 0.4, 0.2)
assert.ok(onShort[0] >= 0.2 && onShort[0] <= 0.8 && onShort[1] <= 0.3, `格子と交わらない区間の上から、離れた区間へ飛ばない: ${onShort}`)
assert.equal(entityMidpoints('path', slot).length, 2, '直線の区間の中点')
assert.ok(entityVisualCorners('path', slot).some(([u, v]) => Math.hypot(u - 10, v - 10) < 1e-9), '円弧の端は角として拾える')
const crossing = sketchIntersections([{ entityId: 'slot', kind: 'path', params: slot }, { entityId: 'cut', ...line(5, -5, 5, 20) }])
assert.deepEqual(crossing.map(({ u, v }) => [u, v]).sort((a, b) => a[1] - b[1]), [[5, 0], [5, 10]], 'ほかの図形との交点')

// 幽霊(形そのものがコアと合うかは tests/test_ghost_agreement.py)
const source = (points) => [{ kind: 'path', params: slot, points }]
assert.deepEqual(ghostCopies('move_sketch_entities', { dx: 1, dy: 2 }, source(['0.x0'])), [], '閉曲線の点だけの移動は描かない(コアも断る)')
assert.deepEqual(ghostCopies('move_sketch_entities', { mode: 'rotate', center: [0, 0], angle: 30 }, source(['0.x0'])), [])
assert.equal(ghostCopies('move_sketch_entities', { dx: 1, dy: 2 }, source([null])).length, 1)
assert.equal(slot.segments[0].params.x0, 10, '元の図形の区間を書き換えない')
const columns = GHOST_COPY_LIMIT / 4
assert.equal(ghostCopies('pattern_rectangular', { dx: 20, dy: 0, nx: columns + 1, ny: 1 }, source()).length, columns, '上限は区間の数で数える')
assert.equal(ghostCopies('pattern_rectangular', { dx: 20, dy: 0, nx: columns + 2, ny: 1 }, source()).length, 0)

console.log('OK: path')
