/** 落ちたら、サイドバーの幅の収め方(上下限・ビューポートに残す幅・窓が狭いときの削り方・ドラッグの追従)が崩れている。 */
import assert from 'node:assert/strict'
import { clampToLimits, fitPanelWidths, PANEL_LIMITS, resizePanel, VIEWPORT_MIN_WIDTH } from '../web/src/panelWidths.ts'

const both = { left: true, right: true }
const initial = { left: PANEL_LIMITS.left.initial, right: PANEL_LIMITS.right.initial }

// 保存値の読み直し: 数でない値は初期幅、範囲外は上下限。
assert.equal(clampToLimits('left', Number.NaN), PANEL_LIMITS.left.initial)
assert.equal(clampToLimits('left', 10), PANEL_LIMITS.left.min)
assert.equal(clampToLimits('right', 1e9), PANEL_LIMITS.right.max)

// 実機検査の窓(1280px)では初期幅のまま出る(削ると実機検査の射影が変わる)。閉じた側は 0。
assert.deepEqual(fitPanelWidths(1280, initial, both), initial)
assert.deepEqual(fitPanelWidths(1280, initial, { left: true, right: false }), { left: initial.left, right: 0 })
// 測る前(0・数でない値)は削らない。
assert.deepEqual(fitPanelWidths(0, { left: 600, right: 600 }, both), { left: 600, right: 600 })
assert.deepEqual(fitPanelWidths(Number.NaN, { left: 600, right: 600 }, both), { left: 600, right: 600 })

// 窓が狭いと、余裕(好み − 下限)の比で削ってビューポートに下限を残す。
{
  const main = 1200
  const shown = fitPanelWidths(main, { left: 600, right: 600 }, both)
  assert.equal(shown.left + shown.right + VIEWPORT_MIN_WIDTH, main)
  assert.equal(shown.left - PANEL_LIMITS.left.min > shown.right - PANEL_LIMITS.right.min, true)
}
// 下限より下へは削らない(ビューポートの方が痩せる)。
assert.deepEqual(fitPanelWidths(600, { left: 600, right: 600 }, both), { left: PANEL_LIMITS.left.min, right: PANEL_LIMITS.right.min })

// ドラッグ: 自分の上下限と、ビューポートに残す幅で止まる。
assert.equal(resizePanel('left', 5000, 1920, initial, both).left, PANEL_LIMITS.left.max)
assert.equal(resizePanel('left', 0, 1920, initial, both).left, PANEL_LIMITS.left.min)
assert.equal(resizePanel('left', 600, 1280, initial, both).left, 1280 - initial.right - VIEWPORT_MIN_WIDTH)
assert.equal(resizePanel('right', 450, 1280, initial, { left: false, right: true }).right, 450)

// 反対側が窓の狭さで削られて出ているときも、動かした側はポインタの幅で出る(反対側は出ていた幅を好みにする)。
{
  const main = 1200
  const preferred = { left: 600, right: 600 }
  const before = fitPanelWidths(main, preferred, both)
  const next = resizePanel('left', 300, main, preferred, both)
  assert.deepEqual(fitPanelWidths(main, next, both), { left: 300, right: before.right })
}
console.log('ok')
