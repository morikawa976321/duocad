<script lang="ts">
  /** 線画のアイコン。色は置いた先の `color` を継ぎ、大きさは `size`(CSS の長さ)で渡す。 */
  type IconName = 'copy' | 'trash' | 'check' | 'cube'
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
