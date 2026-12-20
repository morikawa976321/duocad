<script lang="ts">
  /**
   * 面を持たないアイコンだけのボタン。大きさは `--icon-button` の正方形1種類で、hover の面が押せる範囲になる。
   * `label` は読み上げとツールチップの両方に使う。残りの属性(`id`・`onclick`・`aria-*`・`class`)は `<button>` へ渡す。
   */
  import type { HTMLButtonAttributes } from 'svelte/elements'
  import Icon, { type IconName } from './Icon.svelte'

  let {
    icon,
    label,
    active = false,
    class: className,
    ...rest
  }: Omit<HTMLButtonAttributes, 'children' | 'title' | 'aria-label' | 'type'> & {
    icon: IconName
    label: string
    /** 開いている・済んだ、の印(琥珀)。 */
    active?: boolean
  } = $props()
</script>

<button {...rest} type="button" class={['icon-button', className]} class:active aria-label={label} title={label}>
  <Icon name={icon} size="16px" />
</button>

<style>
  .icon-button {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex: 0 0 auto;
    width: var(--icon-button);
    height: var(--icon-button);
    padding: 0;
    background: none;
    color: var(--dim);
  }

  .icon-button:not(:disabled):hover {
    background: var(--control-bg-hover);
    border-color: transparent;
    color: var(--accent);
  }

  .icon-button:disabled {
    color: var(--dim-2);
  }

  /* 押した直後はポインタが載っているので、hover と同じ詳細度にして後ろに置く。 */
  .icon-button.active:not(:disabled) {
    background: var(--accent-soft);
    color: var(--accent);
  }
</style>
