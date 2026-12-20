<script module lang="ts">
  export interface SegmentOption<T extends string> {
    value: T
    label: string
    /** ボタンの `id`(Tab の移動先と実機検査が引く)。 */
    id: string
    title?: string
  }
</script>

<script lang="ts" generics="T extends string">
  /** 並んだボタンから1つを選ぶ。`value` がどれとも一致しなければ未選択。 */
  let {
    options,
    value,
    label,
    small = false,
    disabled = false,
    onselect,
  }: {
    options: ReadonlyArray<SegmentOption<T>>
    value: T | null | undefined
    /** 並び全体の名前(読み上げ用)。 */
    label: string
    /** パネルの中の低い形。幅いっぱいに等分する。 */
    small?: boolean
    disabled?: boolean
    onselect: (value: T) => void
  } = $props()

  function select(event: MouseEvent & { currentTarget: HTMLButtonElement }, next: T): void {
    // 押したボタンにフォーカスが残ると、続けて押す Enter がそのボタンの操作になり、コマンドを確定できない。
    event.currentTarget.blur()
    onselect(next)
  }
</script>

<div class="segmented" class:small role="group" aria-label={label}>
  {#each options as option (option.value)}
    <button
      type="button"
      id={option.id}
      class:tag={small}
      class:on={option.value === value}
      aria-pressed={option.value === value}
      title={option.title}
      {disabled}
      onclick={(event) => select(event, option.value)}
    >
      {option.label}
    </button>
  {/each}
</div>

<style>
  .segmented {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 8px;
  }

  .segmented button {
    flex: 0 0 auto;
  }

  .segmented.small {
    gap: 4px;
  }

  .segmented.small button {
    flex: 1 1 auto;
  }
</style>
