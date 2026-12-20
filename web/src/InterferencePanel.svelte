<script lang="ts">
  /**
   * 干渉チェックの結果のパネル(issue #186)。ビューポート右に浮かぶ。隙間の欄と再検査、組の一覧(見出しは干渉・隙間不足・未確定・接触の4つ。
   * 接触だけ畳む)。行を選ぶとビューポートがその組を強調し、その行に「寄せる」「選ぶ」が出る(`interference.svelte.ts`)。
   * 持つのは開閉と畳みの見た目だけ。畳んでも結果は残る(下の面を指すために退かす手。✕ は結果も捨てる)。
   */
  import IconButton from './IconButton.svelte'
  import type { Interference } from './interference.svelte'
  import { MARK_HINTS } from './interferenceGroups'
  import { isImeKey } from './keys'

  let { interference }: { interference: Interference } = $props()

  const result = $derived(interference.result)
  let folded = $state(false)

  function onKey(event: KeyboardEvent): void {
    if (event.key !== 'Enter' || isImeKey(event)) return
    event.preventDefault()
    if (interference.running) return
    interference.run()
  }
</script>

{#if interference.open}
  <aside id="interference-panel" class="floating-panel" class:folded>
    <!-- `<header>` にしない: styles.css の `header` はアプリ上端の帯の規則で、余白と下線が付く。 -->
    <div class="head">
      <IconButton
        id="interference-fold"
        icon={folded ? 'right' : 'down'}
        label={folded ? '干渉チェックを開く' : '干渉チェックを畳む'}
        aria-expanded={!folded}
        onclick={() => (folded = !folded)}
      />
      <strong>干渉チェック</strong>
      {#if folded && interference.running}<span class="dim">検査中…</span>{/if}
      <IconButton
        id="interference-close"
        icon="close"
        label="干渉チェックを閉じる(結果も消える)"
        onclick={() => interference.close()}
      />
    </div>
    {#if !folded}
      <div class="clearance">
        <label for="interference-clearance">隙間</label>
        <input
          id="interference-clearance"
          type="text"
          inputmode="decimal"
          autocomplete="off"
          spellcheck="false"
          bind:value={interference.clearanceText}
          onkeydown={onKey}
        />
        <span class="unit">mm</span>
        <button type="button" id="interference-run" disabled={interference.running} onclick={() => interference.run()}>
          {interference.running ? '検査中…' : '再検査'}
        </button>
      </div>
      {#if interference.notice !== ''}
        <div class="notice" id="interference-notice">{interference.notice}</div>
      {/if}
      {#if result !== null}
        {#each interference.summary as line (line)}
          <div class="summary">{line}</div>
        {/each}
        <div class="groups">
          {#each interference.groups as group (group.key)}
            <details open={group.open} class="group {group.key}" data-group={group.key}>
              <summary>{group.heading} <span class="count">{group.rows.length}</span></summary>
              {#each group.rows as row (row.key)}
                <button
                  type="button"
                  class="row"
                  class:picked={interference.selectedKey === row.key}
                  data-pair={row.key}
                  onclick={() => interference.select(row.key)}
                >
                  <span class="names" title={row.title}>{row.title}</span>
                  <span class="detail">{row.detail}</span>
                  {#each row.marks as mark (mark)}<span class="mark" title={MARK_HINTS[mark]}>{mark}</span>{/each}
                </button>
                {#if interference.selectedKey === row.key}
                  <div class="row-actions">
                    <button type="button" class="interference-frame" onclick={() => interference.frameRow(row.key)}>寄せる</button>
                    <button type="button" class="interference-select" onclick={() => interference.selectRow(row.key)}>この2つを選ぶ</button>
                  </div>
                {/if}
              {/each}
            </details>
          {/each}
        </div>
      {/if}
    {/if}
  </aside>
{/if}

<style>
  /* `.stage` が位置の基準。ビューキューブの下に置く(右上)。ビューポートの寸法には触れない(styles.css の不変条件)。 */
  #interference-panel {
    position: absolute;
    top: calc(190px + var(--toolbar-overlay-h, 0px));
    right: 10px;
    z-index: 5;
    width: 300px;
    max-height: calc(100% - 210px - var(--toolbar-overlay-h, 0px));
    overflow: auto;
    font-variant-numeric: tabular-nums;
  }

  #interference-panel.folded {
    width: auto;
  }

  .head {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-bottom: 6px;
  }

  .folded .head {
    margin-bottom: 0;
  }

  .dim {
    color: var(--dim);
  }

  /* 見出しの高さを文字の1行ぶんのまま保ち、左右はアイコンの周りの空きを外へ逃がす。 */
  .head > :global(.icon-button) {
    margin-block: calc((1lh - var(--icon-button)) / 2);
  }

  .head > :global(#interference-fold) {
    margin-inline: -8px -2px;
  }

  .head > :global(#interference-close) {
    margin-inline: auto -8px;
  }

  .row-actions {
    display: flex;
    gap: 6px;
    padding: 2px 6px 4px 8px;
    border-left: 2px solid var(--accent);
  }

  .clearance {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-bottom: 6px;
  }

  .clearance input {
    width: 4.5em;
  }

  .unit {
    color: var(--dim);
  }

  .notice {
    margin-bottom: 6px;
    color: var(--bad);
  }

  .summary {
    color: var(--dim);
    margin-bottom: 2px;
  }

  .groups {
    margin-top: 6px;
  }

  summary {
    cursor: pointer;
    padding: 2px 0;
  }

  .overlap > summary {
    color: var(--bad);
  }

  .short > summary,
  .unknown > summary {
    color: var(--accent);
  }

  .count {
    color: var(--dim);
    margin-left: 4px;
  }

  .row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 2px 8px;
    width: 100%;
    text-align: left;
    padding: 3px 6px;
    background: transparent;
    border: 0;
    border-left: 2px solid transparent;
  }

  .row:hover {
    background: color-mix(in oklab, var(--text) 8%, transparent);
  }

  .row.picked {
    border-left-color: var(--accent);
    background: color-mix(in oklab, var(--accent) 14%, transparent);
  }

  .names {
    flex: 1 1 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .detail {
    color: var(--dim);
  }

  .mark {
    padding: 0 4px;
    border: 1px solid var(--line);
    border-radius: 3px;
    font-size: 0.85em;
    color: var(--dim);
  }
</style>
