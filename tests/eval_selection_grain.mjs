/**
 * `web/src/commands/grain.ts`(選択の粒度)と、ボディを直接ピックする口(`command.ts` の `pickedRefOf` / `pickedLabel`)を
 * **実際に評価する**口。`tests/test_ts_evaluators.py` が `node` でこれを走らせる。
 *
 * 落ちたら、ボディ・図形ごとに効くコマンドの起動中に、押した面・辺・点がそのまま選ばれ(光ったものと効くものが食い違う)、
 * またはボディで指したブーリアンのターゲットが「未指定」のまま確定できない。
 */
import assert from 'node:assert/strict'

import './ts_resolve_hook.mjs'

const { boxTakes, foldRef, foldRefs, grainOf, hoverGrainOf, NO_GRAIN, pointPickTakes } = await import('../web/src/commands/grain.ts')
const { pickedLabel, pickedRefOf } = await import('../web/src/commands/command.ts')
const features = await import('../web/src/commands/features.ts')
const sketch = await import('../web/src/commands/sketch.ts')
const { MEASURE } = await import('../web/src/commands/measure.ts')

const BODY = { body: true, entity: false, path: true }
const ENTITY = { body: false, entity: true, path: true }
const noPoints = () => 'line'

// ============================================================== コマンド定義から粒度を読む
assert.deepEqual(grainOf(null), NO_GRAIN, '無起動は畳まない')
for (const command of [features.MOVE_BODY, features.MIRROR_BODY, features.SPLIT_BODY, features.BOOLEAN_BODY]) {
  assert.equal(grainOf(command).body, true, `${command.id} はボディ単位で選ぶ`)
}
assert.deepEqual(grainOf(features.DELETE_SELECTION), { body: true, entity: true, path: true }, '削除はボディも図形も丸ごと')
assert.equal(grainOf(features.PATTERN_RECTANGULAR).entity, true, '反復の `entities` は図形単位')
assert.equal(grainOf(sketch.MIRROR_SKETCH_ENTITIES).entity, true, 'スケッチの鏡映は図形単位')
assert.deepEqual(grainOf(sketch.MOVE_SKETCH_ENTITIES), NO_GRAIN, 'スケッチの移動は点だけを動かせるので点のまま')
assert.deepEqual(grainOf(features.FILLET), NO_GRAIN, 'フィレットは辺のまま')
assert.deepEqual(grainOf(features.SHELL_BODY), NO_GRAIN, 'シェルは抜く面のまま')

// ============================================================== 1つを畳む
const face = { body: 'a', kind: 'face', index: 3 }
const edge = { body: 'a', kind: 'edge', index: 5 }
const vertex = { body: 'b', kind: 'vertex', index: 1 }
const bodyA = { body: 'a', kind: 'body', index: null }
const region = { sketch: 's', index: 1 }
const endpoint = { sketch: 's', entity: 'line', point: 'x0' }
const wholeLine = { sketch: 's', entity: 'line', point: null }

assert.deepEqual(foldRef(face, BODY, noPoints), bodyA, '面はボディへ')
assert.deepEqual(foldRef(edge, BODY, noPoints), bodyA, '辺もボディへ')
assert.deepEqual(foldRef(vertex, BODY, noPoints), { body: 'b', kind: 'body', index: null }, '頂点もボディへ')
assert.equal(foldRef(face, NO_GRAIN, noPoints), face, '粒度が無ければそのまま')
assert.equal(foldRef(face, ENTITY, noPoints), face, '図形単位はソリッドの部分を畳まない')
assert.equal(foldRef(region, BODY, noPoints), region, '領域は畳まない')
assert.deepEqual(foldRef(endpoint, ENTITY, noPoints), wholeLine, '線の端点は線へ')
assert.equal(foldRef(endpoint, BODY, noPoints), endpoint, 'ボディ単位は図形の点を畳まない')
const lonePoint = { sketch: 's', entity: 'p', point: 'cx' }
assert.equal(
  foldRef(lonePoint, ENTITY, (sketchId, entityId) => (sketchId === 's' && entityId === 'p' ? 'point' : undefined)),
  lonePoint,
  '点の図形の点は畳まない(コアが `point` 無しを cx へ書き直すので、畳むと鍵が食い違う)',
)

// ============================================================== 閉曲線の点は、点の位置を読むコマンドの間だけ点のまま
const MEASURING = { body: false, entity: false, path: false }
const isPath = () => 'path'
const joint = { sketch: 's', entity: 'loop', point: '3.x0' }
const wholeLoop = { sketch: 's', entity: 'loop', point: null }
assert.deepEqual(grainOf(MEASURE), MEASURING, '測定は閉曲線の点を測れる')
assert.deepEqual(foldRef(joint, NO_GRAIN, isPath), wholeLoop, '何も起動していなければ、端点の近くを押しても閉曲線全体')
assert.deepEqual(foldRef(joint, grainOf(sketch.MOVE_SKETCH_ENTITIES), isPath), wholeLoop, '閉曲線の点は動かせないので、移動でも全体')
assert.equal(foldRef(joint, MEASURING, isPath), joint, '測定の間は点のまま')
assert.equal(foldRef(endpoint, NO_GRAIN, noPoints), endpoint, '線の端点は畳まない(点だけを動かせる)')
assert.equal(boxTakes(wholeLoop, NO_GRAIN, isPath), true, '区間がまるごと入った閉曲線は矩形で選べる')
assert.equal(boxTakes(joint, NO_GRAIN, isPath), false, '端が1つ入っただけの閉曲線は矩形で選ばない')
assert.equal(boxTakes(joint, ENTITY, isPath), false, '図形単位のコマンドの間も同じ')
assert.equal(boxTakes(joint, MEASURING, isPath), true, '測定の間は囲んだ点を選べる')
assert.equal(boxTakes(endpoint, ENTITY, noPoints), true, '線は端だけ囲んでも今までどおり')

// ============================================================== 並びを畳む
assert.deepEqual(
  foldRefs([face, edge, vertex, { body: 'a', kind: 'face', index: 4 }], BODY, noPoints),
  [bodyA, { body: 'b', kind: 'body', index: null }],
  '同じボディは1つ(最初に現れた順。コアの `require_bodies` と同じ)',
)
assert.deepEqual(
  foldRefs([endpoint, wholeLine, { sketch: 's', entity: 'line', point: 'x1' }], ENTITY, noPoints),
  [wholeLine],
  '同じ図形の点と線は1つ',
)

// ============================================================== ホバーは次のクリックで入るものに揃える
assert.deepEqual(hoverGrainOf(BODY, null), BODY, '選択を待つ間はボディ全体')
assert.deepEqual(hoverGrainOf(BODY, 'face'), NO_GRAIN, '鏡映面・切る平面の面1枚を待つ間は面1枚')
assert.deepEqual(hoverGrainOf(BODY, 'edge'), BODY, '回転軸の辺を待つ間も、面を押せばボディが入る')
assert.deepEqual(hoverGrainOf(NO_GRAIN, 'body'), BODY, 'ボディのピックはボディ全体')
assert.deepEqual(hoverGrainOf(ENTITY, 'sketchPoint'), MEASURING, '回転中心の点を待つ間は、閉曲線の点も点')
assert.deepEqual(hoverGrainOf(NO_GRAIN, 'sketchEntity'), ENTITY, '軸・平面に線を待つ間は線まるごと')

// ============================================================== 回転の中心に点を待つ
const loopOrLine = (_, entity) => (entity === 'loop' ? 'path' : 'line')
const pressed = (entity, point) => ({ sketch: 's', entity, point })
assert.equal(pointPickTakes(pressed('loop', null), loopOrLine), false, '閉曲線の線の途中は、確定してからコアに断られる')
assert.equal(pointPickTakes(pressed('loop', '0.x0'), loopOrLine), true, '閉曲線の区間の点は受け取る')
assert.equal(pointPickTakes(pressed('line', null), loopOrLine), true, '線分は線の途中でも、コアが最初の点を使う')

// ============================================================== ボディを直接ピックする
assert.deepEqual(pickedRefOf(bodyA), bodyA, 'ボディの参照はピックの値になる')
assert.deepEqual(
  pickedRefOf({ body: 'a', kind: 'body' }),
  { body: 'a', kind: 'body' },
  '添字の無いボディ参照も値になる(AI が共有引数に置く形。コアの `target_ref` も受ける)',
)
assert.equal(pickedRefOf({ body: 'a', kind: 'body', index: 2 }), null, '添字付きのボディ参照は値にしない')
assert.equal(pickedRefOf({ body: 'a', kind: 'face' }), null, '添字の無い面は値にしない')
assert.equal(pickedLabel(bodyA, 'body'), 'ボディ1つ')
assert.equal(pickedLabel(face, 'face'), '面 3', '面のピックの表示は変わらない')
