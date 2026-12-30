<script module lang="ts">
  export type RowMenuItem = { label: string; title: string; run: () => void }
</script>

<script lang="ts">
  /**
   * 一覧の行の ⋮ で開くメニュー(ブラウザのボディ・スケッチ、ファイル一覧)。行の右、パネルの外へ出す。
   *
   * 置く側の約束: 位置の基準になるパネル(`position` を持つ要素)の直下に置く —— 一覧の中に置くと、縦スクロールの箱がはみ出しを切る。
   * 行には `data-row-id` を、行の ⋮ には `row-menu-toggle` のクラスを付ける。一覧をスクロールしたら閉じるのも置く側。
   */
  let {
    rowId,
    name,
    items,
    track,
    onclose,
  }: {
    rowId: string
    /** 見出しに出す対象の名前。 */
    name: string
    items: RowMenuItem[]
    /** 変わると行が動く・消えるもの。変わるたびに位置を測り直し、行が無くなっていたら閉じる。 */
    track: unknown
    onclose: () => void
  } = $props()

  let menuEl = $state<HTMLDivElement>()
  let menuTop = $state(0)
  let pointerY = $state(0)

  function rowOf(menu: HTMLElement): HTMLElement | null {
    return menu.offsetParent?.querySelector<HTMLElement>(`[data-row-id="${CSS.escape(rowId)}"]`) ?? null
  }

  $effect(() => {
    void track
    if (menuEl === undefined) return
    const row = rowOf(menuEl)
    if (row === null) {
      onclose()
      return
    }
    const panel = menuEl.offsetParent as HTMLElement
    const rect = row.getBoundingClientRect()
    const toggle = (row.querySelector('.row-menu-toggle') ?? row).getBoundingClientRect()
    const height = menuEl.offsetHeight
    // 一覧の下端の行では、行の高さに揃えると窓の下へはみ出す。
    const top = Math.min(rect.top - 4, window.innerHeight - 8 - height)
    menuTop = top - (panel.getBoundingClientRect().top + panel.clientTop)
    pointerY = Math.min(toggle.top + toggle.height / 2 - top, height - 10)
  })

  // ⋮ の上の押下では閉じない: その ⋮ の click が開閉と行の切り替えをする。
  $effect(() => {
    const onDown = (event: PointerEvent) => {
      const target = event.target as Element | null
      if (menuEl?.contains(target) || target?.closest?.('.row-menu-toggle')) return
      onclose()
    }
    window.addEventListener('pointerdown', onDown, true)
    return () => window.removeEventListener('pointerdown', onDown, true)
  })

  function focusMenu(menu: HTMLElement): void {
    menu.focus()
  }

  /** Esc・Enter は窓まで届かせない: `CommandHost` の窓の keydown が、Esc で起動中のコマンドを中断し、ボタンでない所の Enter でコマンドを確定する。 */
  function onKey(event: KeyboardEvent): void {
    if (menuEl === undefined) return
    if (event.key === 'Escape') {
      event.stopPropagation()
      const row = rowOf(menuEl)
      onclose()
      row?.querySelector<HTMLElement>('.row-menu-toggle')?.focus()
    } else if (event.key === 'Enter') {
      event.stopPropagation()
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const buttons = [...menuEl.querySelectorAll<HTMLButtonElement>('.menu-item')]
      const at = buttons.indexOf(document.activeElement as HTMLButtonElement)
      const next = event.key === 'ArrowDown' ? (at + 1) % buttons.length : at <= 0 ? buttons.length - 1 : at - 1
      buttons[next].focus()
    }
  }

  function choose(item: RowMenuItem): void {
    onclose()
    item.run()
  }
</script>

<!-- 行を切り替えたら作り直す: 押した ⋮ に移ったフォーカスを、`focusMenu` でメニューへ戻すため。 -->
{#key rowId}
  <div
    class="row-menu"
    role="menu"
    tabindex="-1"
    bind:this={menuEl}
    use:focusMenu
    style:top={`${menuTop}px`}
    style:--pointer-y={`${pointerY}px`}
    onkeydown={onKey}
  >
    <div class="row-menu-title meta dim">{name}</div>
    {#each items as item (item.label)}
      <button class="menu-item" role="menuitem" onclick={() => choose(item)} title={item.title}>{item.label}</button>
    {/each}
  </div>
{/key}

<style>
  .row-menu {
    position: absolute;
    left: calc(100% + 8px);
    /* 左サイドバーから出すときは、ビューポートに浮くパネル(ブラウザ 5・境界のつまみ 6・設定 10・待ちバー 11)の上に重なる。トースト(20)より下。 */
    z-index: 12;
    display: flex;
    flex-direction: column;
    min-width: 10.5em;
    max-width: 16em;
    padding: 3px 0;
    background: var(--panel);
    border: 1px solid var(--line);
    box-shadow: 0 6px 18px oklch(0% 0 0 / 0.45);
    outline: none;
  }

  .row-menu::before {
    content: '';
    position: absolute;
    left: -5px;
    top: var(--pointer-y);
    width: 8px;
    height: 8px;
    background: var(--panel);
    border-left: 1px solid var(--line);
    border-bottom: 1px solid var(--line);
    transform: translateY(-50%) rotate(45deg);
  }

  .row-menu-title {
    padding: 1px 12px 4px;
    margin-bottom: 3px;
    border-bottom: 1px solid var(--line-soft);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .menu-item {
    padding: 3px 12px;
    text-align: left;
    white-space: nowrap;
    background: none;
  }

  .menu-item:not(:disabled):hover {
    background: var(--control-bg-hover);
    border-color: transparent;
  }
</style>
