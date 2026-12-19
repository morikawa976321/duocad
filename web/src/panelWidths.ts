/**
 * 左右サイドバーの幅(境界のつまみ `PanelResizer.svelte` で変える)。幅の正はここで、CSS は `.main` に渡された
 * `--data-panel-w` / `--sidebar-w` を読むだけ。
 *
 * 持つ値は2種類ある: 保存する「好みの幅」と、画面に出す「実際の幅」。窓が狭くて両方を好みの幅で出すと
 * ビューポートが `VIEWPORT_MIN_WIDTH` を割るときだけ、実際の幅を好みより狭くする(好みは書き換えない —
 * 窓を広げ直せば戻る)。
 */

export type Side = 'left' | 'right'
export type PanelPair = Record<Side, number>

export interface PanelLimits {
  min: number
  max: number
  initial: number
}

/** 左はファイル一覧、右は AI パネル。`initial` はつまみのダブルクリックで戻る幅。 */
export const PANEL_LIMITS: Record<Side, PanelLimits> = {
  left: { min: 200, max: 600, initial: 336 },
  right: { min: 240, max: 600, initial: 300 },
}

/**
 * サイドバーを広げてもビューポートに残す幅。frameToContent はアスペクト比を見ずモデルの対角線だけで
 * 距離を決めるので、ビューポートが細るほど「画面の中に無い」判定が出やすくなる。
 * 実機検査の窓(1280px)で両方を初期幅で開いても、この下限には掛からない(336 + 300 + 480 < 1280)。
 */
export const VIEWPORT_MIN_WIDTH = 480

const other = (side: Side): Side => (side === 'left' ? 'right' : 'left')

/** `[min, max]` に収めて整数に丸める。`max < min`(場所が足りない)なら `min`。数でない値は `fallback`。 */
export function clampWidth(width: number, min: number, max: number, fallback = min): number {
  if (!Number.isFinite(width)) return fallback
  return Math.round(Math.min(Math.max(width, min), Math.max(min, max)))
}

/** 保存値などを、そのサイドバー自身の上下限に収める。 */
export function clampToLimits(side: Side, width: number): number {
  const { min, max, initial } = PANEL_LIMITS[side]
  return clampWidth(width, min, max, initial)
}

/**
 * 画面に出す幅。閉じている側は 0(トーストが右端へ寄るのに `--sidebar-w` の 0 を使う)。
 * ビューポートが `VIEWPORT_MIN_WIDTH` を割るぶんは、両方を下限へ向けて余裕(好みの幅 − 下限)の比で削る。
 * 下限より下へは削らない — それでも足りない窓ではビューポートが痩せる(固定幅だったころと同じ)。
 * `mainWidth` が 0 以下(まだ測っていない)なら削らない。
 */
export function fitPanelWidths(mainWidth: number, preferred: PanelPair, open: Record<Side, boolean>): PanelPair {
  const shown: PanelPair = {
    left: open.left ? clampToLimits('left', preferred.left) : 0,
    right: open.right ? clampToLimits('right', preferred.right) : 0,
  }
  if (mainWidth <= 0) return shown
  const overflow = shown.left + shown.right + VIEWPORT_MIN_WIDTH - mainWidth
  if (overflow <= 0) return shown
  const slackLeft = open.left ? shown.left - PANEL_LIMITS.left.min : 0
  const slackRight = open.right ? shown.right - PANEL_LIMITS.right.min : 0
  const slack = slackLeft + slackRight
  if (slack <= 0) return shown
  const cut = Math.min(overflow, slack)
  const cutLeft = Math.round((cut * slackLeft) / slack)
  return { left: shown.left - cutLeft, right: shown.right - Math.round(cut - cutLeft) }
}

/**
 * `side` を `requested` の幅へ動かしたあとの好みの幅。ビューポートに `VIEWPORT_MIN_WIDTH` を残す幅で止める。
 * 反対側が窓の狭さで削られて出ているなら、その出ている幅を反対側の好みにする —— 好みのままにしておくと、
 * 動かした側まで `fitPanelWidths` に削られて、つまみがポインタから離れる。
 */
export function resizePanel(
  side: Side,
  requested: number,
  mainWidth: number,
  preferred: PanelPair,
  open: Record<Side, boolean>,
): PanelPair {
  const opposite = other(side)
  const shown = fitPanelWidths(mainWidth, preferred, open)
  const { min, max } = PANEL_LIMITS[side]
  const room = mainWidth > 0 ? mainWidth - shown[opposite] - VIEWPORT_MIN_WIDTH : max
  const next = { ...preferred, [side]: clampWidth(requested, min, Math.min(max, room), shown[side]) }
  if (open[opposite]) next[opposite] = shown[opposite]
  return next
}
