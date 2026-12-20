<script lang="ts">
  /** パネルの見出し。`ontoggle` を渡すと左に開閉の三角、`onclose` を渡すと右端に × が出る。中身(`children`)は題の右に並ぶ。 */
  import type { Snippet } from 'svelte'
  import IconButton from './IconButton.svelte'

  let {
    title,
    open = true,
    toggleId,
    ontoggle,
    closeId,
    closeLabel = `${title}を閉じる`,
    onclose,
    children,
  }: {
    title: string
    open?: boolean
    toggleId?: string
    ontoggle?: () => void
    closeId?: string
    closeLabel?: string
    onclose?: () => void
    children?: Snippet
  } = $props()
</script>

<!-- `<header>` にしない: styles.css の `header` はアプリ上端の帯の規則で、余白と下線が付く。 -->
<div class="panel-header">
  {#if ontoggle}
    <span class="toggle">
      <IconButton
        id={toggleId}
        icon={open ? 'down' : 'right'}
        label={open ? `${title}を畳む` : `${title}を開く`}
        aria-expanded={open}
        onclick={ontoggle}
      />
    </span>
  {/if}
  <strong>{title}</strong>
  {@render children?.()}
  {#if onclose}
    <span class="close">
      <IconButton id={closeId} icon="close" label={closeLabel} onclick={onclose} />
    </span>
  {/if}
</div>

<style>
  .panel-header {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 4px 8px;
    flex: 0 0 auto;
  }

  /* 30px 角の中でアイコンの周りに空く分を外へ逃がし、三角と × の絵をパネルの余白の線に揃える。 */
  .toggle {
    display: flex;
    margin: 0 -4px 0 -8px;
  }

  .close {
    display: flex;
    margin: 0 -8px 0 auto;
  }
</style>
