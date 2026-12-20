<script module lang="ts">
  import type { SketchState } from './session'

  /** スケッチの平面の表示名。面に貼ったものの文言だけ場所で違う(ブラウザは「面」、ツールバーは「面に貼ったスケッチ」)。 */
  export function planeLabel(plane: SketchState['plane'], faceLabel = '面'): string {
    if (plane.kind === 'base') return plane.name
    if (plane.kind === 'offset') return `オフセット ${plane.distance} mm`
    if (plane.kind === 'sketch') return 'スケッチの平面'
    return faceLabel
  }
</script>

<script lang="ts">
  /**
   * ブラウザ — ビューポート左上に浮かぶ、モデルの中身の一覧(Fusion 360の「ブラウザ」に対応)。
   * 状態はコアが持つ。`bodies`(`state.bodies` のうち `kind==="solid"`)と `sketches`(`state.sketches`)を描くだけで、
   * 可視性もローカルに持たない。持つのは折りたたみの開閉だけ(見た目)。
   * 今は「モデル」と「スケッチ」の2区分をフラットに並べるだけ(入れ子のツリー化と「コンストラクション」は将来。
   * 見出しを先に立てておかないと、後からツリーにするとき一覧の作り直しになる)。
   * `position: absolute` で `.stage` の上に浮くので、開閉してもカメラのアスペクトは変わらない
   * (`Toast.svelte` と同じ。`styles.css` の「ビューポートのサイズを変えるのは .viewport だけ」)。
   */
  import { isImeKey } from './keys'
  import { renameTarget } from './renameDraft'
  import type { BasePlaneName, BodyMeta } from './session'
  import type { SectionState } from './viewport'

  let {
    generation,
    bodies,
    hoverEnabled,
    onHoverBody,
    sketches,
    activeSketchId,
    originVisible,
    section,
    onToggle,
    onShowAll,
    onHideAll,
    onEnterSketch,
    onToggleSketch,
    onShowAllSketches,
    onHideAllSketches,
    onToggleOrigin,
    onRename,
    onDeleteBody,
    onDeleteSketch,
    onSectionToggle,
    onSectionPlane,
    onSectionPosition,
    onSectionInvert,
  }: {
    generation: number | null
    bodies: BodyMeta[]
    hoverEnabled: boolean
    onHoverBody: (bodyId: string | null) => void
    sketches: SketchState[]
    /** 編集中のスケッチ(無ければ null)。 */
    activeSketchId: string | null
    /** 常設の原点ギズモが出ているか。文書の状態ではなく画面設定(`viewSettings.ts` が localStorage へ持つ)。 */
    originVisible: boolean
    onToggle: (bodyId: string, visible: boolean) => void
    onShowAll: () => void
    onHideAll: () => void
    /** 隠したスケッチも入れる(入る側が表示へ戻す)。 */
    onEnterSketch: (sketchId: string) => void
    onToggleSketch: (sketchId: string, visible: boolean) => void
    onShowAllSketches: () => void
    onHideAllSketches: () => void
    onToggleOrigin: (visible: boolean) => void
    onRename: (target: string, name: string) => void
    /** 確認は挟まない: 1回の Ctrl+Z で戻る。 */
    onDeleteBody: (bodyId: string) => void
    onDeleteSketch: (sketchId: string) => void
    /** 断面表示(issue #6)。原点と同じく画面側の状態で、App が持つ。 */
    section: SectionState
    onSectionToggle: (on: boolean) => void
    onSectionPlane: (plane: BasePlaneName) => void
    /** 数式のまま渡す(評価と失敗のトーストは App)。受け付けたら true。欄は結果によらず状態に戻す(`commitPosition`)。 */
    onSectionPosition: (text: string) => boolean
    onSectionInvert: (inverted: boolean) => void
  } = $props()

  const SECTION_PLANES: readonly BasePlaneName[] = ['XY', 'XZ', 'YZ']

  function sectionAxis(plane: BasePlaneName): string {
    return plane === 'XY' ? 'Z' : plane === 'XZ' ? 'Y' : 'X'
  }

  function formatPosition(value: number): string {
    return String(Number(value.toFixed(2)))
  }

  function commitPosition(event: Event): void {
    const input = event.target as HTMLInputElement
    onSectionPosition(input.value)
    // 欄を状態に戻す。同じ値に評価される式(`10/2` → 5 のまま)では Svelte が欄を書き直さないのでここで戻す。
    // 読めない式(`abc`・`1/0`)は位置が変わらない(理由はトーストが言う)ので、不正な文字を欄に残さず直前の位置に戻す。
    input.value = formatPosition(section.position)
  }

  function blurOnEnter(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !isImeKey(event)) (event.target as HTMLInputElement).blur()
  }

  let open = $state(true)
  /** 「モデル」「スケッチ」の一覧ごとの畳み。再読み込みで開いた状態に戻る。 */
  let bodiesOpen = $state(true)
  let sketchesOpen = $state(true)

  /** 名前を書き換えている行の ID。下書きは別の状態に持つ: `{id, draft}` を1つにして `bind:value={draft}` にすると、
   *  欄を閉じた瞬間に消えかけの欄の束縛が null を読んで TypeError を投げる(実機で確認)。 */
  let renamingId = $state<string | null>(null)
  let draft = $state('')
  let renameGeneration: number | null = null

  /** ⋮ のメニュー(名前を変える・削除)を開いている行の ID。 */
  let menuId = $state<string | null>(null)
  let menuTop = $state(0)
  let menuPointerY = $state(0)
  let panelEl = $state<HTMLElement>()
  let menuEl = $state<HTMLDivElement>()

  type MenuTarget = { id: string; name: string; kind: 'body' | 'sketch' }

  const menuTarget = $derived.by((): MenuTarget | null => {
    if (menuId === null) return null
    const body = bodies.find((b) => b.body_id === menuId)
    if (body) return { id: body.body_id, name: body.name, kind: 'body' }
    const sketch = sketches.find((s) => s.sketch_id === menuId)
    if (sketch) return { id: sketch.sketch_id, name: sketchLabel(sketch), kind: 'sketch' }
    return null
  })

  $effect.pre(() => {
    if (renameGeneration === generation) return
    renameGeneration = generation
    renamingId = null
    draft = ''
    menuId = null
  })

  function rowOf(id: string): HTMLElement | null {
    return panelEl?.querySelector<HTMLElement>(`[data-row-id="${CSS.escape(id)}"]`) ?? null
  }

  /** 基準はパネルの枠の内側(`.row-menu` の包含ブロック)。 */
  function placeMenu(panel: HTMLElement, row: HTMLElement): void {
    const rect = row.getBoundingClientRect()
    menuTop = rect.top - (panel.getBoundingClientRect().top + panel.clientTop) - 4
    menuPointerY = 4 + rect.height / 2
  }

  // 開いている間に行が動いたら(Ctrl+Z で上の行が戻る・断面の欄が開く)付いていき、行が無くなったら(一覧を畳む・消える)閉じる。
  $effect(() => {
    void [bodies, sketches, section.on, bodiesOpen, sketchesOpen, open]
    if (menuId === null || panelEl === undefined) return
    const row = rowOf(menuId)
    if (row === null) menuId = null
    else placeMenu(panelEl, row)
  })

  // ⋮ の上の押下では閉じない: その ⋮ の click が開閉と行の切り替えをする。
  $effect(() => {
    if (menuId === null) return
    const onDown = (event: PointerEvent) => {
      const target = event.target as Element | null
      if (menuEl?.contains(target) || target?.closest?.('.row-menu-toggle')) return
      menuId = null
    }
    window.addEventListener('pointerdown', onDown, true)
    return () => window.removeEventListener('pointerdown', onDown, true)
  })

  function toggleMenu(id: string): void {
    menuId = menuId === id ? null : id
  }

  function focusMenu(menu: HTMLElement): void {
    menu.focus()
  }

  /** Esc・Enter は窓まで届かせない: `CommandHost` の窓の keydown が、Esc で起動中のコマンドを中断し、ボタンでない所の Enter でコマンドを確定する。 */
  function menuKey(event: KeyboardEvent): void {
    if (event.key === 'Escape' && menuId !== null) {
      event.stopPropagation()
      const row = rowOf(menuId)
      menuId = null
      row?.querySelector<HTMLElement>('.row-menu-toggle')?.focus()
    } else if (event.key === 'Enter') {
      event.stopPropagation()
    } else if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && menuEl !== undefined) {
      event.preventDefault()
      const items = [...menuEl.querySelectorAll<HTMLButtonElement>('.menu-item')]
      const at = items.indexOf(document.activeElement as HTMLButtonElement)
      const next = event.key === 'ArrowDown' ? (at + 1) % items.length : at <= 0 ? items.length - 1 : at - 1
      items[next].focus()
    }
  }

  function renameFromMenu(target: MenuTarget): void {
    menuId = null
    startRename(target.id, target.name)
  }

  function deleteFromMenu(target: MenuTarget): void {
    menuId = null
    if (target.kind === 'body') onDeleteBody(target.id)
    else onDeleteSketch(target.id)
  }

  function startRename(id: string, current: string): void {
    draft = current
    renamingId = id
  }

  /** 空・今と同じなら送らずに閉じる(前後の空白は落として送る。`renameTarget`)。`id` で自分の行かを確かめる: Enter で閉じた欄の blur は DOM から外れるときに遅れて届き、
   *  その間に別の行で「名前を変える」が押されていると、相手の行の下書きを自分の名前で確定してしまう。 */
  function commitRename(id: string, current: string): void {
    if (renamingId !== id || renameGeneration !== generation) return
    renamingId = null
    const next = renameTarget(draft, current)
    if (next !== null) onRename(id, next)
  }

  /** Esc は窓まで届かせない: `CommandHost` の窓の keydown が入力欄の Esc も拾って、起動中のコマンドまで中断する。 */
  function renameKey(event: KeyboardEvent, id: string, current: string): void {
    // IME の変換中の Enter(候補の確定)・Esc(変換の取り消し)は名前の確定・取り消しではない。
    if (isImeKey(event)) return
    if (event.key === 'Enter') commitRename(id, current)
    else if (event.key === 'Escape') {
      event.stopPropagation()
      renamingId = null
    }
  }

  function focusSelect(input: HTMLInputElement): void {
    input.focus()
    input.select()
  }

  function sketchLabel(sketch: SketchState): string {
    return sketch.name ?? `スケッチ(${planeLabel(sketch.plane)})`
  }


  function hoverBody(node: HTMLElement, bodyId: string | null) {
    let hovered = false
    const enter = () => {
      hovered = true
      onHoverBody(bodyId)
    }
    const leave = () => {
      hovered = false
      onHoverBody(null)
    }
    node.addEventListener('pointerenter', enter)
    node.addEventListener('pointerleave', leave)
    return {
      update(next: string | null) {
        bodyId = next
        if (hovered) onHoverBody(bodyId)
      },
      destroy() {
        node.removeEventListener('pointerenter', enter)
        node.removeEventListener('pointerleave', leave)
        if (hovered) onHoverBody(null)
      },
    }
  }

</script>

{#snippet menuToggle(id: string)}
  <button
    class="row-menu-toggle"
    class:open={menuId === id}
    onclick={() => toggleMenu(id)}
    aria-haspopup="menu"
    aria-expanded={menuId === id}
    title="名前を変える・削除"
  >
    <svg width="4" height="14" viewBox="0 0 4 14" fill="currentColor" aria-hidden="true">
      <circle cx="2" cy="2" r="1.5" /><circle cx="2" cy="7" r="1.5" /><circle cx="2" cy="12" r="1.5" />
    </svg>
  </button>
{/snippet}

<!-- `browser-panel` のクラスは viewport.ts の `browserPanelRight` が探す(断面のハンドルをこの列の外へ出す)。 -->
<aside class="browser-panel" class:collapsed={!open} bind:this={panelEl}>
  <div class="browser-header">
    <button
      id="browser-collapse"
      class="caret"
      onclick={() => (open = !open)}
      title={open ? '畳む' : '開く'}
      aria-expanded={open}
    >
      {open ? '▾' : '▸'}
    </button>
    <strong>ブラウザ</strong>
  </div>

  {#if open}
    <div class="browser-body" onscroll={() => (menuId = null)}>
      <div class="group">
        <div class="group-head">
          <span class="group-name">原点</span>
          <label class="check-hit">
            <input
              id="origin-visible-toggle"
              type="checkbox"
              checked={originVisible}
              onchange={(event) => onToggleOrigin((event.target as HTMLInputElement).checked)}
              title={originVisible ? '原点・軸・平面を隠す' : '原点・軸・平面を表示'}
            />
          </label>
        </div>
      </div>

      <div class="group">
        <div class="group-head">
          <span class="group-name">断面</span>
          <label class="check-hit">
            <input
              id="section-toggle"
              type="checkbox"
              checked={section.on}
              onchange={(event) => onSectionToggle((event.target as HTMLInputElement).checked)}
              title={section.on ? '断面をやめる' : '断面で切る'}
            />
          </label>
        </div>
        {#if section.on}
          <div class="section-controls">
            <div class="section-planes">
              {#each SECTION_PLANES as plane (plane)}
                <button
                  id={`section-plane-${plane}`}
                  class="tag"
                  class:on={section.plane === plane}
                  onclick={() => onSectionPlane(plane)}
                  title={`${plane} 平面で切る`}
                >
                  {plane}
                </button>
              {/each}
            </div>
            <label class="section-row">
              <span class="dim">{sectionAxis(section.plane)}</span>
              <input
                id="section-position"
                type="text"
                value={formatPosition(section.position)}
                onchange={commitPosition}
                onkeydown={blurOnEnter}
                title="平面の位置(単位は mm)。数式も打てる"
              />
              <span class="dim">mm</span>
            </label>
            <label class="section-row section-invert">
              <input
                id="section-invert"
                type="checkbox"
                checked={section.inverted}
                onchange={(event) => onSectionInvert((event.target as HTMLInputElement).checked)}
              />
              反転
            </label>
          </div>
        {/if}
      </div>

      <div class="group">
        <div class="group-head">
          <button
            id="parts-group-toggle"
            class="group-toggle"
            onclick={() => (bodiesOpen = !bodiesOpen)}
            aria-expanded={bodiesOpen}
            title={bodiesOpen ? 'ボディの一覧を畳む' : 'ボディの一覧を開く'}
          >
            {bodiesOpen ? '▾' : '▸'} ボディ
          </button>
        </div>
        {#if bodiesOpen}
          <div class="group-bulk">
            <button id="parts-show-all" onclick={onShowAll}>全表示</button>
            <button id="parts-hide-all" onclick={onHideAll}>全非表示</button>
          </div>
          <ul class="parts-list">
            {#if bodies.length === 0}
              <li class="empty dim">ボディが無い</li>
            {/if}
            {#each bodies as body (body.body_id)}
              <li
                class="parts-row"
                class:hidden-row={!body.visible}
                class:menu-target={menuId === body.body_id}
                data-row-id={body.body_id}
                use:hoverBody={body.visible && hoverEnabled ? body.body_id : null}
              >
                {#if renamingId === body.body_id}
                  <input
                    class="rename-input"
                    type="text"
                    bind:value={draft}
                    use:focusSelect
                    onkeydown={(event) => renameKey(event, body.body_id, body.name)}
                    onblur={() => commitRename(body.body_id, body.name)}
                  />
                {:else}
                  <label class="check-hit">
                    <input
                      type="checkbox"
                      checked={body.visible}
                      onchange={(event) =>
                        onToggle(body.body_id, (event.target as HTMLInputElement).checked)}
                      title={body.visible ? 'このボディを隠す' : 'このボディを表示'}
                    />
                  </label>
                  <span class="parts-name">{body.name}</span>
                  {@render menuToggle(body.body_id)}
                {/if}
              </li>
            {/each}
          </ul>
        {/if}
      </div>

      <div class="group">
        <div class="group-head">
          <button
            id="sketches-group-toggle"
            class="group-toggle"
            onclick={() => (sketchesOpen = !sketchesOpen)}
            aria-expanded={sketchesOpen}
            title={sketchesOpen ? 'スケッチの一覧を畳む' : 'スケッチの一覧を開く'}
          >
            {sketchesOpen ? '▾' : '▸'} スケッチ
          </button>
        </div>
        {#if sketchesOpen}
          <div class="group-bulk">
            <button id="sketches-show-all" onclick={onShowAllSketches}>全表示</button>
            <button id="sketches-hide-all" onclick={onHideAllSketches}>全非表示</button>
          </div>
          <ul class="sketch-list" id="browser-sketches">
            {#if sketches.length === 0}
              <li class="empty dim">スケッチが無い</li>
            {/if}
            {#each sketches as sketch (sketch.sketch_id)}
              <li
                class="sketch-row"
                class:active={sketch.sketch_id === activeSketchId}
                class:row-active={sketch.sketch_id === activeSketchId}
                class:hidden-row={!sketch.visible}
                class:menu-target={menuId === sketch.sketch_id}
                data-sketch-id={sketch.sketch_id}
                data-row-id={sketch.sketch_id}
              >
                <!-- 編集中のスケッチは隠せない(トグルを無効にする): 描いている最中に自分の図形が消えると、次のクリックが何を指すか分からなくなる。 -->
                <label class="check-hit">
                  <input
                    type="checkbox"
                    checked={sketch.visible}
                    disabled={sketch.sketch_id === activeSketchId}
                    onchange={(event) =>
                      onToggleSketch(sketch.sketch_id, (event.target as HTMLInputElement).checked)}
                    title={sketch.sketch_id === activeSketchId
                      ? '編集中のスケッチは隠せない'
                      : sketch.visible
                        ? 'このスケッチを隠す'
                        : 'このスケッチを表示'}
                  />
                </label>
                {#if renamingId === sketch.sketch_id}
                  <input
                    class="rename-input"
                    type="text"
                    bind:value={draft}
                    use:focusSelect
                    onkeydown={(event) => renameKey(event, sketch.sketch_id, sketchLabel(sketch))}
                    onblur={() => commitRename(sketch.sketch_id, sketchLabel(sketch))}
                  />
                {:else}
                  <button
                    class="sketch-name row-button"
                    onclick={() => onEnterSketch(sketch.sketch_id)}
                    title={`${planeLabel(sketch.plane)} — ` +
                      (sketch.visible
                        ? 'クリックでこのスケッチに入る'
                        : 'クリックで表示に戻してこのスケッチに入る')}
                  >
                    {sketchLabel(sketch)}
                  </button>
                  {#if sketch.sketch_id === activeSketchId}
                    <span class="tag on">編集中</span>
                  {/if}
                  {@render menuToggle(sketch.sketch_id)}
                {/if}
              </li>
            {/each}
          </ul>
        {/if}
      </div>
    </div>

    {#if menuTarget}
      {@const target = menuTarget}
      <!-- `.browser-body` の中に置くと、縦スクロールの箱がはみ出しを切る。パネルの直下に置いて右の外へ出す。
           行を切り替えたら作り直す: 押した ⋮ に移ったフォーカスを、`focusMenu` でメニューへ戻すため。 -->
      {#key target.id}
        <div
          class="row-menu"
          role="menu"
          tabindex="-1"
          bind:this={menuEl}
          use:focusMenu
          style:top={`${menuTop}px`}
          style:--pointer-y={`${menuPointerY}px`}
          onkeydown={menuKey}
        >
          <div class="row-menu-title meta dim">{target.name}</div>
          <button class="menu-item" role="menuitem" onclick={() => renameFromMenu(target)}>名前を変える</button>
          <button
            class="menu-item"
            role="menuitem"
            onclick={() => deleteFromMenu(target)}
            title={target.kind === 'body'
              ? 'このボディを削除(Ctrl+Zで戻る)'
              : 'このスケッチを図形ごと削除(押し出したボディは残る。Ctrl+Zで戻る)'}>削除</button
          >
        </div>
      {/key}
    {/if}
  {/if}
</aside>

<style>
  /* `.stage` が位置の基準(App.svelte で position:relative)。 */
  .browser-panel {
    position: absolute;
    top: calc(10px + var(--toolbar-overlay-h, 0px));
    left: 10px;
    z-index: 5;
    /* 幅は `styles.css` の `:root` が持つ(設定ダイアログの位置がこれを見る)。 */
    width: var(--browser-panel-w);
    /* 下端は同じ列の下に浮くパネル(`OptimizePanel.svelte` の `--browser-bottom-reserve`、
       `SelectionInfoPanel.svelte` の `--selection-info-reserve`)の手前で止める。
       上端は verb の引数行のぶん下がっているので、そのぶんも引く。 */
    max-height: calc(
      100% - 20px - var(--toolbar-overlay-h, 0px) - var(--browser-bottom-reserve, 0px) -
        var(--selection-info-reserve, 0px)
    );
    display: flex;
    flex-direction: column;
    min-height: 0;
    background: color-mix(in oklab, var(--panel) 88%, transparent);
    border: 1px solid var(--line);
    box-shadow: 0 6px 18px oklch(0% 0 0 / 0.45);
  }

  .browser-panel.collapsed {
    width: auto;
  }

  .browser-header {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 5px 8px;
    border-bottom: 1px solid var(--line);
    flex: 0 0 auto;
  }

  /* 畳むボタンの押せる範囲を見出し行の高さいっぱいまで広げる(見た目の寸法は変えない)。 */
  #browser-collapse {
    position: relative;
  }

  #browser-collapse::after {
    content: '';
    position: absolute;
    inset: -5px -4px -5px -8px;
  }

  .browser-panel.collapsed .browser-header {
    border-bottom: none;
  }

  .browser-body {
    flex: 1 1 auto;
    min-height: 0;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
  }

  .group {
    display: flex;
    flex-direction: column;
    /* 縮ませない: 縦のflexである `.browser-body` の中では既定の `flex-shrink: 1` が効いて区分が中身より低く潰れ、
       リストが枠の外へ溢れて下の区分と重なる。スクロールは `.browser-body` が1つ持つ。 */
    flex: 0 0 auto;
  }

  .group + .group {
    border-top: 1px solid var(--line);
  }

  .group-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 6px;
    padding: 4px 8px;
    background: var(--line-soft);
  }

  .group-name {
    color: var(--text);
  }

  /* 見出しの名前側を丸ごと押せる面にする(右の件数は押せない)。 */
  .group-toggle {
    flex: 1 1 auto;
    padding: 0;
    border: none;
    background: none;
    color: var(--text);
    text-align: left;
  }

  .group-bulk {
    display: flex;
    gap: 4px;
    padding: 4px 8px;
  }

  .group-bulk button {
    flex: 1 1 auto;
    padding: 2px 4px;
  }

  .section-controls {
    display: flex;
    flex-direction: column;
    gap: 4px;
    padding: 4px 8px;
  }

  .section-planes {
    display: flex;
    gap: 4px;
  }

  .section-planes button {
    flex: 1 1 auto;
  }

  .section-row {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .section-invert {
    cursor: pointer;
  }

  .section-row input[type='text'] {
    flex: 1 1 auto;
    min-width: 0;
  }

  .parts-list,
  .sketch-list {
    list-style: none;
    margin: 0;
    padding: 0;
  }

  .parts-row,
  .sketch-row {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 2px 8px;
  }

  .parts-row.hidden-row,
  .sketch-row.hidden-row {
    color: var(--dim);
  }

  .sketch-row.hidden-row .sketch-name {
    color: var(--dim);
  }

  .parts-name {
    flex: 1 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  /* 行ごとに並ぶので面を持たない(`.caret` と同じ扱い)。 */
  .row-menu-toggle {
    flex: 0 0 auto;
    padding: 0 6px;
    background: none;
    color: var(--dim);
    visibility: hidden;
  }

  .row-menu-toggle svg {
    vertical-align: middle;
  }

  .parts-row:hover .row-menu-toggle,
  .sketch-row:hover .row-menu-toggle,
  .row-menu-toggle:focus-visible,
  .row-menu-toggle.open {
    visibility: visible;
  }

  .row-menu-toggle:not(:disabled):hover {
    color: var(--accent);
    border-color: transparent;
  }

  .row-menu-toggle.open {
    color: var(--accent);
    background: var(--accent-soft);
  }

  .menu-target {
    box-shadow: inset 0 0 0 1px var(--accent-line);
  }

  .row-menu {
    position: absolute;
    left: calc(100% + 8px);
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

  /* チェックの周りを押せる面にする。padding と負の margin が相殺するので、行の寸法と並びは変わらない。
     名前の文字までは広げない: 名前を押して誤って隠す事故を避けるため。 */
  .check-hit {
    display: flex;
    flex: 0 0 auto;
    padding: 3px 5px;
    margin: -3px -5px;
  }

  .rename-input {
    flex: 1 1 auto;
    min-width: 0;
  }

  .empty {
    padding: 3px 8px;
  }
</style>
