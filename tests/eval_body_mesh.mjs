/**
 * ボディの境界線(`bodyMesh.ts`)は面の縁だけを描き、同じ面の内側で三角形が折れていても線にしない。
 * 落ちたら: 細い曲面の三角形の辺が、帯の上に三角形のはしご状の線として出る(docs/WEB_PITFALLS.md)。
 */
import assert from 'node:assert/strict'
import './ts_resolve_hook.mjs'
const THREE = await import('../web/node_modules/three/build/three.module.js')
const { buildBodyMesh } = await import('../web/src/bodyMesh.ts')

// 1枚の面の中で 60° 折れる帯(平らな2枚の四角を1つの面にしたもの)。折れ目の辺は (0,0,0)-(0,1,0)
const positions = new Float32Array([
  -1, 0, 0, 0, 0, 0, 0.5, 0, 0.866, //
  -1, 1, 0, 0, 1, 0, 0.5, 1, 0.866,
])
const indices = new Uint32Array([0, 1, 4, 0, 4, 3, 1, 2, 5, 1, 5, 4])
const payload = {
  deviation: 0.1,
  face_count: 1,
  bbox: { min: [-1, 0, 0], max: [0.5, 1, 0.866], center: [0, 0.5, 0.4], diagonal: 2 },
  faces: [{ index: 1, kind: 'bspline', area: 2, centroid: [0, 0.5, 0.4], normal: [0, 0, 1], positions, indices }],
  untriangulated: [],
}
const material = new THREE.MeshLambertMaterial()
const body = buildBodyMesh('b', payload, { smooth: material, flat: material }, new THREE.LineBasicMaterial(), 0x9aa6b2)

const array = body.lines.geometry.getAttribute('position').array
const key = (at) => [array[at], array[at + 1], array[at + 2]].map((v) => v.toFixed(3)).join(',')
const drawn = new Set()
for (let at = 0; at < array.length; at += 6) {
  const [a, b] = [key(at), key(at + 3)]
  drawn.add(a < b ? `${a}|${b}` : `${b}|${a}`)
}
assert.equal(array.length / 6, 6, '面の縁の6本だけが線になる(折れ目と対角線は線にならない)')
const fold = ['0.000,0.000,0.000', '0.000,1.000,0.000'].sort().join('|')
assert.ok(!drawn.has(fold), '同じ面の内側で 60° 折れた辺が線になっている')
console.log('ok')
