<script lang="ts">
  /**
   * サイドバーとビューポートの境界のつまみ。`.main`(position:relative)の中に absolute で置き、フローの外にいる ——
   * flex の子にすると、つまみの幅だけ `.viewport` が痩せて射影が変わる(styles.css 冒頭の不変条件)。
   * 幅の上下限と窓への収め方は呼び手(`panelWidths.ts`)が決める。ここはポインタとキーを「望む幅」に直して渡すだけ。
   */
  import { PANEL_LIMITS, type Side } from './panelWidths'

  let {
    side,
    width,
    onresize,
    oncommit,
    onreset,
  }: {
    side: Side
    /** いま画面に出ている幅。 */
    width: number
    /** 望む幅を渡す(上下限に収めるのは呼び手)。 */
    onresize: (width: number) => void
    /** ドラッグかキー操作で幅が決まったとき。保存の合図。 */
    oncommit: () => void
    /** ダブルクリック: 初期幅へ戻す。 */
    onreset: () => void
  } = $props()

  /** 矢印キー1回で動かす幅。 */
  const KEY_STEP = 16

  /** 掴んでいるポインタと、掴んだ点から境界までのずれ(掴んだ瞬間に境界がポインタへ跳ばないように持ち越す)。 */
  let drag: { pointerId: number; offset: number } | null = $state(null)

  /** ポインタの x から測った、この側のサイドバーの幅(`.main` の外縁から)。 */
  function widthAt(handle: HTMLElement, clientX: number): number {
    const main = (handle.offsetParent ?? handle).getBoundingClientRect()
    return side === 'left' ? clientX - main.left : main.right - clientX
  }

  function onpointerdown(event: PointerEvent & { currentTarget: HTMLElement }): void {
    // 掴んでいる間に触れた2本目の指で、掴み手を入れ替えない。
    if (event.button !== 0 || drag !== null) return
    // 文字の範囲選択を始めない。
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    drag = { pointerId: event.pointerId, offset: width - widthAt(event.currentTarget, event.clientX) }
  }

  function onpointermove(event: PointerEvent & { currentTarget: HTMLElement }): void {
    if (drag === null || event.pointerId !== drag.pointerId) return
    onresize(widthAt(event.currentTarget, event.clientX) + drag.offset)
  }

  /** `pointerup` のあとに `lostpointercapture` も届くので、2度目は `drag` が空で素通りする。 */
  function finish(event: PointerEvent): void {
    if (drag === null || event.pointerId !== drag.pointerId) return
    drag = null
    oncommit()
  }

  function onkeydown(event: KeyboardEvent): void {
    const grow = side === 'left' ? 'ArrowRight' : 'ArrowLeft'
    const shrink = side === 'left' ? 'ArrowLeft' : 'ArrowRight'
    // 修飾キー付き(Alt+← はブラウザの「戻る」)はブラウザのものとして通す。
    if (event.altKey || event.ctrlKey || event.metaKey) return
    if (event.key !== grow && event.key !== shrink) return
    event.preventDefault()
    onresize(width + (event.key === grow ? KEY_STEP : -KEY_STEP))
    oncommit()
  }
</script>

<!-- WAI-ARIA ではフォーカスできる separator は操作できる部品(値を aria-valuenow で持つ)だが、Svelte の a11y 検査は
     separator を常に操作できない役割として扱うので、その2つの警告だけを外す。 -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
<div
  class="panel-resizer {side}"
  class:dragging={drag !== null}
  role="separator"
  aria-orientation="vertical"
  aria-label={side === 'left' ? 'ファイル一覧の幅' : 'AIパネルの幅'}
  aria-valuenow={width}
  aria-valuemin={PANEL_LIMITS[side].min}
  aria-valuemax={PANEL_LIMITS[side].max}
  tabindex="0"
  title="ドラッグで幅を変える(ダブルクリックで元の幅)"
  {onpointerdown}
  {onpointermove}
  onpointerup={finish}
  onpointercancel={finish}
  onlostpointercapture={finish}
  ondblclick={onreset}
  {onkeydown}
></div>

<style>
  /* 境界線(サイドバーの border)を中心に左右 4px ずつ掴める。 */
  .panel-resizer {
    position: absolute;
    top: var(--toolbar-overlay-h, 0px);
    bottom: 0;
    width: 9px;
    cursor: col-resize;
    touch-action: none;
    /* 開始画面(5)の上: 文書を開く前でも幅を変えられる。ブラウザ(5)とは位置が重ならない。設定ダイアログ(10)より下。 */
    z-index: 6;
  }
  .panel-resizer.left {
    left: calc(var(--data-panel-w) - 5px);
  }
  .panel-resizer.right {
    right: calc(var(--sidebar-w) - 5px);
  }
  /* 掴めることは境界線の色で言う。つまみの面は透明のまま(ビューポートの端を塗らない)。 */
  .panel-resizer::after {
    content: '';
    position: absolute;
    top: 0;
    bottom: 0;
    left: 4px;
    width: 1px;
  }
  .panel-resizer:hover::after,
  .panel-resizer:focus-visible::after {
    background: var(--accent-line);
  }
  .panel-resizer.dragging::after {
    background: var(--accent);
  }
  .panel-resizer:focus-visible {
    outline: none;
  }
</style>
