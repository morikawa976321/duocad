<script lang="ts">
  /**
   * ツールバーの1行(見た目は styles.css の `.toolbar-row`)。`label` を渡すと、中身は見出しの右で折り返す。
   * 引数ごとに見出しが要る行は `label` を渡さず、中に `.label` と欄を並べる。
   */
  import type { Snippet } from 'svelte'

  let { label, children }: { label?: string; children: Snippet } = $props()
</script>

<div class="toolbar-row" class:labelled={label !== undefined}>
  {#if label === undefined}
    {@render children()}
  {:else}
    <span class="label">{label}</span>
    <div class="toolbar-row-body">{@render children()}</div>
  {/if}
</div>
