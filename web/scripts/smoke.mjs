/**
 * 実ブラウザでの検査 — 判定は正しくても、画面がそれを通らなくなると**人が何もしていないのに文書が変わる**結線だけを見る
 * (何を smoke に書くかは `docs/SMOKE_TESTING.md` の冒頭)。題材は MCP で作る板1枚。
 *
 *   web> node scripts/smoke.mjs
 *
 *   1. AI が選択を書き換えても、人が起動した即適用のコマンドは走らない(人が指したときだけ走る)
 *   2. 入力欄にフォーカスがある間の Ctrl+Z は、文書を undo しない(欄が空なら undo / redo になる。押しっぱなしは 1 回だけ)
 */
import { fail, ok } from './args.mjs'
import { assertNoAppErrors, frameAll, openApp, sleep, waitOrFail } from './browser.mjs'
import { runSmoke } from './harness.mjs'
import { addExtrudedRect } from './mcp-client.mjs'
import { planarFace } from './pick.mjs'

runSmoke('smoke', { timeout: 60000, mcp: true }, async ({ mcp, browser, url, timeout }) => {
  const { bodyId } = await addExtrudedRect(mcp, { corner: [0, 0], width: 60, height: 20, distance: 5 })
  const { page, consoleErrors } = await openApp(browser, url, {
    timeout,
    until: () => (window.__duocad?.parts ?? []).length >= 1,
  })
  await frameAll(page)

  const waitFor = (check, what, args = []) => waitOrFail(page, check, what, { args, timeout })
  const selectionIs = (indexes, what) =>
    waitFor(
      (expected) => {
        const items = window.__duocad.selection?.items ?? []
        return (
          items.length === expected.length &&
          expected.every((index) => items.some((item) => item.kind === 'face' && item.index === index))
        )
      },
      what,
      [indexes],
    )
  const clearSelection = async () => {
    await mcp.callTool('clear_selection')
    await selectionIs([], '選択を空にできない')
  }
  const wall = await planarFace(page, bodyId, [0, -1, 0])

  // ================================================================ 1. AI の選択では即適用が走らない
  // 即適用(`command.ts` の `needsEnter` が false)の引き金は**人がこの画面で指したこと**でなければ
  // ならない。選択は AI も書き換えられるので、「面が1つ選ばれた」だけで発火させると、人が何も
  // 触っていないのに文書が変わる(`App.svelte` の `selfSelections` を数える `$effect`)。
  const sketchesBefore = await page.evaluate(() => window.__duocad.sketches.length)
  await page.click('#sketch-create') // 起動までは人の1手
  await mcp.callTool('modify_selection', { add: [{ body: bodyId, kind: 'face', index: wall }] })
  await selectionIs([wall], 'AI の選択が画面へ届かない')
  await sleep(1500) // 走るなら「選択の配信 → 適用 → 状態配信」で済む時間
  const afterAi = await page.evaluate(() => {
    const host = document.querySelector('.command-host')
    return {
      sketches: window.__duocad.sketches.length,
      activeSketch: window.__duocad.activeSketch,
      command: host.dataset.command,
      phase: host.dataset.phase,
    }
  })
  if (afterAi.sketches !== sketchesBefore || afterAi.activeSketch !== null) {
    fail('AIが選択を書き換えただけで「スケッチ」が走った')
  }
  // 空振りで緑になっていないこと: コマンドは起動したまま構えている
  if (afterAi.command !== 'sketch_create' || afterAi.phase !== 'collecting') {
    fail(`この検査が空振りしている: ${JSON.stringify(afterAi)}`)
  }
  ok('[1] AIが選択を書き換えても即適用は発火しない(コマンドは構えたまま)')
  await page.click('#sketch-exit')
  await waitFor(() => window.__duocad.mode === 'idle', '貼る先待ちのモードを抜けられない')
  await clearSelection()

  const pressWithControl = async (key) => {
    await page.keyboard.down('Control')
    await page.keyboard.press(key)
    await page.keyboard.up('Control')
  }

  // ================================================================ 2. 入力欄の Ctrl+Z
  // フォーカスが入力欄にあるとき、Ctrl+Z はブラウザ標準のテキスト取り消しに任せ、文書の undo を
  // 発火しない(`App.svelte` の `onWindowKeydown`)。
  const history = () =>
    page.evaluate(() => ({ log: window.__duocad.state.log.length, redo: window.__duocad.state.redo_count }))
  await page.click('#extrude')
  await page.waitForSelector('#distance', { timeout })
  await page.click('#distance')
  await page.type('#distance', '9', { delay: 20 })
  const before = await history()
  if (before.log === 0) fail('入力欄Ctrl+Zの検査が意味を持たない(文書の操作履歴が0件)')
  await pressWithControl('KeyZ')
  // 発火していれば WS 往復のあとで反映される。待たずに比べると「まだ届いていないだけ」を緑と読む
  // (実測で undo 一往復に2秒近くかかることがあり、400ms 待ちでは退行を見逃した)。
  await sleep(3000)
  const after = await history()
  if (after.log !== before.log || after.redo !== before.redo) {
    fail(`入力欄にフォーカスがあるのに Ctrl+Z で文書の undo が発火した: ${JSON.stringify({ before, after })}`)
  }
  // 欄が空なら(奪っても失う文字が無い)Ctrl+Z / Ctrl+Y は欄でなく文書のものになる
  await page.click('#distance', { clickCount: 3 })
  await page.keyboard.press('Backspace')
  await pressWithControl('KeyZ')
  await waitFor((log) => window.__duocad.state.log.length === log - 1, '空の距離欄の Ctrl+Z で文書が undo されない', [before.log])
  await pressWithControl('KeyY')
  await waitFor((log) => window.__duocad.state.log.length === log, '空の距離欄の Ctrl+Y で文書がやり直されない', [before.log])
  // 入力欄の外では文書が undo される(上の検査が「そもそも効かない Ctrl+Z」で緑になっていない裏取り)
  await page.evaluate(() => document.activeElement?.blur?.())
  await pressWithControl('KeyZ')
  await waitFor((log) => window.__duocad.state.log.length === log - 1, '入力欄の外の Ctrl+Z で文書が undo されない', [before.log])
  await pressWithControl('KeyY')
  await waitFor((log) => window.__duocad.state.log.length === log, 'Ctrl+Y で戻らない', [before.log])
  // 押しっぱなし(キーの自動反復)では 1 回しか戻らない
  await page.keyboard.down('Control')
  for (let press = 0; press < 3; press += 1) await page.keyboard.down('KeyZ')
  await page.keyboard.up('KeyZ')
  await page.keyboard.up('Control')
  await waitFor((log) => window.__duocad.state.log.length === log - 1, '押しっぱなしの Ctrl+Z で 1 回も戻らない', [before.log])
  await sleep(1500)
  if ((await history()).log !== before.log - 1) fail('Ctrl+Z の押しっぱなしで 2 回以上戻った')
  await pressWithControl('KeyY')
  await waitFor((log) => window.__duocad.state.log.length === log, 'Ctrl+Y で戻らない', [before.log])
  ok('[2] 入力欄にフォーカスがある間の Ctrl+Z は文書を変えず、外では undo される(押しっぱなしは 1 回だけ)')

  await assertNoAppErrors(page, consoleErrors)
})
