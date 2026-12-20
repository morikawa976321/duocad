/**
 * `web/src/selectionInfoText.ts` の `selectionInfoRows` のうち、面の行を**実際に評価する**口。
 * `tests/test_ts_evaluators.py` が `node` でこれを走らせる。
 *
 * 半径はサーバが円筒・球・トーラスの面にだけ載せる(`duocad/measure.py`)。画面は載っていれば出し、
 * 載っていなければ行ごと出さない(平面に「半径 undefined mm」が出ないこと)。
 */
import assert from 'node:assert/strict'
import './ts_resolve_hook.mjs'

const { selectionInfoRows, selectionInfoTitle } = await import('../web/src/selectionInfoText.ts')

const face = (surface_kind, extra = {}) => ({
  kind: 'face',
  body: 'box',
  index: 1,
  surface_kind,
  area: 12.5,
  normal: [0, 0, 1],
  center: [1, 2, 3],
  ...extra,
})

const labels = (item) => selectionInfoRows(item).map((row) => row.label)

assert.deepEqual(
  selectionInfoRows(face('cylinder_partial', { radius: 3 })).slice(0, 3),
  [
    { label: '種類', value: '円筒(部分)' },
    { label: '半径', value: '3.000 mm' },
    { label: '面積', value: '12.500 mm²' },
  ],
  '半径は種類の次、面積の前に出る',
)
assert.deepEqual(labels(face('plane')), ['種類', '面積', '法線', '面積重心'], '半径の無い平面に半径の行を出さない')
assert.ok(!labels(face('torus')).includes('半径'), '半径が載っていなければ(自由曲面・円錐など)行を出さない')
assert.equal(
  selectionInfoRows(face('torus', { radius: 1.5 })).find((row) => row.label === '半径')?.value,
  '1.500 mm',
  'トーラスの半径も同じ行で出る',
)
assert.equal(
  selectionInfoRows(face('other', { radius: 0 })).find((row) => row.label === '半径')?.value,
  '0.000 mm',
  '0 でも載っていれば出す(「無い」と取り違えない)',
)

// 閉曲線: 見出しに区間の数、行に種別ごとの本数。区間の値は並べない
const names = { body: () => '', sketch: () => 'スケッチ1', entity: () => '#4' }
const segment = (kind) => ({ kind, params: {} })
const loop = {
  kind: 'sketch_entity', sketch: 's', entity: 'e', entity_kind: 'path', point: null,
  params: { segments: [segment('line'), segment('arc'), segment('line')] },
}
assert.equal(selectionInfoTitle(loop, names), '閉曲線(3本) #4 · スケッチ1')
assert.deepEqual(selectionInfoRows(loop), [{ label: '区間', value: '線分 2本・円弧 1本' }])
// コアは点の項目に `params` を載せない(`measure.py`)
const { params: _, ...loopPoint } = { ...loop, point: '2.x1' }
assert.equal(selectionInfoTitle(loopPoint, names), '点 · スケッチ1 / 閉曲線 #4の区間 2 の終点')

console.log('OK: selectionInfoText')
