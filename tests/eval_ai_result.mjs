/**
 * `web/src/aiResult.ts`(AIパネルが `ai_result` を文字にする純関数)を**実際に評価する**口。
 * `tests/test_ts_evaluators.py` が `node` でこれを走らせる。
 *
 * 落ちたら、AIが失敗した理由(`ai_result.detail`)が画面に出ない(provider_error は固定文の「接続に失敗した」だけで、
 * API キー無効・URL 違い・通信断の区別が付かない)か、理由が無い固定文で言い切っている。
 */
import assert from 'node:assert/strict'

import './ts_resolve_hook.mjs'

const {
  hiddenResultNotice,
  inputBlockedReason,
  needsResetMark,
  restoredEntries,
  resultDetail,
  resultLine,
  toolFailureReason,
  usageLine,
} = await import('../web/src/aiResult.ts')

// 接続の失敗: 固定文に理由(接続できなかったURLとOSのエラー)を添える。
const providerError = { status: 'provider_error', text: '', detail: 'HTTP 401: invalid x-api-key' }
assert.equal(resultLine(providerError), '接続に失敗した')
assert.equal(resultDetail(providerError), 'HTTP 401: invalid x-api-key')

// 止まった: 「理由不明」と言い切らない。生の停止理由を添える。
const stopped = { status: 'stopped', text: '', detail: "stop_reason='pause_turn'" }
assert.ok(!resultLine(stopped).includes('理由不明'), '理由があるのに理由不明と言っている')
assert.equal(resultDetail(stopped), "stop_reason='pause_turn'")

// 文脈長の超過も数値が detail にある。
assert.equal(resultDetail({ status: 'context_overflow', text: '', detail: 'n_ctx 4096 を超えた' }), 'n_ctx 4096 を超えた')

// 本文があればそれを出す(固定文で上書きしない)。
assert.equal(resultLine({ status: 'completed', text: 'できた', detail: '' }), 'できた')
assert.equal(resultLine({ status: 'refusal', text: 'お断りします', detail: "stop_reason='refusal'" }), 'お断りします')

// 固定文と同じ内容の detail は足さない(中断・時間切れ)。正常終了にも出さない。
assert.equal(resultDetail({ status: 'cancelled', text: '', detail: '中断フラグが立った' }), '')
assert.equal(resultDetail({ status: 'completed', text: 'ok', detail: '' }), '')
assert.equal(resultDetail({ status: 'provider_error', text: '', detail: '' }), '', '理由が空なら行ごと出さない')

// 長い理由は折りたたむ(会話欄を押し流さない)。改行・連続空白は1つの空白に。
const long = resultDetail({ status: 'provider_error', text: '', detail: `a\n\n  b ${'x'.repeat(1000)}` })
assert.ok(long.startsWith('a b x'), long.slice(0, 20))
assert.ok(long.length <= 241 && long.endsWith('…'), `折りたたまれていない: ${long.length}`)

// 知らない状態は状態名をそのまま出す(空行にしない)。
assert.equal(resultLine({ status: 'brand_new', text: '', detail: '' }), 'brand_new')

// ✗ の行の理由: 封筒の message を出す。封筒でない失敗も空にしない。
assert.equal(
  toolFailureReason({ error: { code: 'invalid_argument', message: '半径が大きすぎる', tool: 'fillet', exception: 'ValueError' } }),
  '半径が大きすぎる',
)
assert.equal(toolFailureReason({ error: 'ツールが無い' }), 'ツールが無い')
assert.equal(toolFailureReason({ unexpected: 1 }), '{"unexpected":1}')
assert.equal(toolFailureReason(undefined), '')
assert.ok(toolFailureReason({ error: { message: 'x'.repeat(1000) } }).endsWith('…'), '長い理由が折りたたまれていない')

// 閉じている間の札: 何が起きたかを AI の頭で言い、長い本文は短く切る。
const longNotice = hiddenResultNotice({ status: 'completed', text: `一行目\n${'あ'.repeat(500)}` })
assert.ok(longNotice.length <= 'AI: '.length + 81 && longNotice.endsWith('…'), `札が長すぎる: ${longNotice.length}`)

// 入力を止める理由: 切断中は(ai_status が残っていても)送らせない。送れなかった発話が会話欄に残り、入力欄だけ空になる。
assert.equal(inputBlockedReason('open', true), null)
assert.equal(inputBlockedReason('open', false), '接続を待っている')
for (const connection of ['connecting', 'closed']) {
  assert.ok(inputBlockedReason(connection, true) !== null, `${connection} の間は送れないはず`)
  assert.ok(inputBlockedReason(connection, false) !== null)
}

// 鍵の無い Claude には送らせない(接続が先に効く)。
assert.ok(inputBlockedReason('open', true, true)?.includes('APIキーが未設定'), '鍵が無いのに送れてしまう')
assert.equal(inputBlockedReason('open', true, false), null)
assert.equal(inputBlockedReason('closed', true, true), 'サーバに繋がっていない(繋ぎ直している)')

// 使用量: Claude の input_tokens はキャッシュと別枠なので、足し算と読める形で出す。
assert.equal(usageLine({}), '')
assert.equal(usageLine(undefined), '')

// 再読込した画面・別のタブ: サーバが覚えている会話(ai_history)を行にする。走っている依頼は発話だけ(進捗と返答は後から届く)。
const history = {
  requests: [
    { prompt: '箱を作って', reply: '作った' },
    { prompt: '穴を開けて', reply: null, ran: 2 },
    { prompt: '色を変えて', reply: null, ran: 0 },
  ],
  runningPrompt: '面取りして',
}
assert.deepEqual(restoredEntries([], history), [
  { kind: 'user', text: '箱を作って' },
  { kind: 'reply', text: '作った' },
  { kind: 'user', text: '穴を開けて' },
  { kind: 'unfinished', text: 'この依頼は最後まで進まなかった(ツールは2回実行した)' },
  { kind: 'user', text: '色を変えて' },
  { kind: 'unfinished', text: 'この依頼は最後まで進まなかった(ツールは実行していない)' },
  { kind: 'user', text: '面取りして' },
])
// 同じ画面の繋ぎ直しは会話欄が残っているので、足すと二重になる。
assert.deepEqual(restoredEntries([{ kind: 'user', text: '箱を作って' }], history), [])

// 「新しい会話」の区切り: 上に行があるときに1本だけ。
assert.equal(needsResetMark([]), false)
assert.equal(needsResetMark([{ kind: 'user', text: 'a' }]), true)
assert.equal(needsResetMark([{ kind: 'user', text: 'a' }, { kind: 'reset' }]), false)

console.log('aiResult.ts: 全ての想定を満たした')
