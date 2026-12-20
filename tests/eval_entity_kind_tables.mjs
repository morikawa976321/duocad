/** Python側の表との比較用に、実際のTSの図形種別・点のキーと、標準入力の閉曲線で指せる点を返す。 */
import assert from 'node:assert/strict'
import './ts_resolve_hook.mjs'

const { entityHandles, entityPointKeys } = await import('../web/src/entityKinds.ts')
const keys = entityPointKeys()
const expected = structuredClone(keys)
keys.line[0][0] = '__modified__'
keys.line.push(['extraX', 'extraY'])
delete keys.circle
assert.deepEqual(entityPointKeys(), expected, '返り値の書き換えが内部の点の表を変えた')
const chunks = []
for await (const chunk of process.stdin) chunks.push(chunk)
const path = JSON.parse(Buffer.concat(chunks).toString('utf8'))
process.stdout.write(JSON.stringify({ points: expected, pathHandles: entityHandles('path', path) }))
