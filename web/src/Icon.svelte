<script module lang="ts">
  export type IconName = 'copy' | 'trash' | 'check' | 'close' | 'menu' | 'down' | 'right' | 'cube'
</script>

<script lang="ts">
  /** 線画のアイコン。色は置いた先の `color` を継ぎ、大きさは `size`(CSS の長さ)で渡す。 */
  let { name, size }: { name: IconName; size: string } = $props()
</script>

<svg
  viewBox={name === 'cube' ? '0 0 24 24' : '0 0 16 16'}
  fill="none"
  stroke="currentColor"
  stroke-width={name === 'cube' ? 1.2 : 1.5}
  aria-hidden="true"
  style:width={size}
  style:height={size}
>
  {#if name === 'copy'}
    <rect x="5" y="5" width="9" height="9" />
    <path d="M3 11V3h8" />
  {:else if name === 'trash'}
    <path d="M2.5 4h11M6 4V2.5h4V4M4 4l.7 9.5h6.6L12 4M6.5 6.5v5M9.5 6.5v5" stroke-linejoin="round" />
  {:else if name === 'check'}
    <path d="M3 8.5 L6.5 12 L13 4" stroke-linecap="round" stroke-linejoin="round" />
  {:else if name === 'close'}
    <path d="M4.5 4.5l7 7M11.5 4.5l-7 7" />
  {:else if name === 'menu'}
    <path d="M8 3h.01M8 8h.01M8 13h.01" stroke-width="3" stroke-linecap="round" />
  {:else if name === 'down'}
    <path d="M4.5 6h7L8 10.5z" fill="currentColor" stroke="none" />
  {:else if name === 'right'}
    <path d="M6 4.5v7L10.5 8z" fill="currentColor" stroke="none" />
  {:else}
    <path d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3zM4 7.5l8 4.5 8-4.5M12 12v9" stroke-linejoin="round" />
  {/if}
</svg>

<style>
  svg {
    display: block;
    pointer-events: none;
  }
</style>
