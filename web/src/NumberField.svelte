<script lang="ts">
  /**
   * 数値の入力欄。単位を欄の右の外に出す。式も打てるので `type="number"` にしない(打ちかけの「1.」が空文字になる)。
   * 値を読んで反映する時機は使う側が決める(打つたび・欄を離れたとき・Enter)。読めない値の理由も使う側が出し、ここは枠を赤くするだけ。
   */
  import { isImeKey } from './keys'

  type FieldEvent<E extends Event> = E & { currentTarget: HTMLInputElement }

  let {
    id,
    value,
    unit,
    placeholder,
    title,
    disabled = false,
    invalid = false,
    oninput,
    onchange,
    onblur,
    onkeydown,
    onenter,
  }: {
    id: string
    value: string
    unit: string
    placeholder?: string
    title?: string
    disabled?: boolean
    invalid?: boolean
    oninput?: (event: FieldEvent<Event>) => void
    onchange?: (event: FieldEvent<Event>) => void
    onblur?: () => void
    onkeydown?: (event: FieldEvent<KeyboardEvent>) => void
    /** IME の変換の確定と、押しっぱなしの繰り返しを除いた Enter。 */
    onenter?: (event: FieldEvent<KeyboardEvent>) => void
  } = $props()

  function handleKeydown(event: FieldEvent<KeyboardEvent>): void {
    onkeydown?.(event)
    if (onenter === undefined || event.key !== 'Enter' || isImeKey(event)) return
    event.preventDefault()
    if (!event.repeat) onenter(event)
  }
</script>

<span class="number-field">
  <input
    {id}
    type="text"
    inputmode="decimal"
    autocomplete="off"
    spellcheck="false"
    {value}
    {placeholder}
    {title}
    {disabled}
    aria-invalid={invalid}
    {oninput}
    {onchange}
    {onblur}
    onkeydown={handleKeydown}
  />
  <span class="unit" aria-hidden="true">{unit}</span>
</span>

<style>
  .number-field {
    display: inline-flex;
    align-items: center;
    flex: 0 0 auto;
    gap: 5px;
  }

  input {
    flex: 1 1 auto;
    min-width: 0;
  }

  input[aria-invalid='true'] {
    border-color: var(--bad);
    outline-color: var(--bad);
  }

  .unit {
    flex: 0 0 auto;
    color: var(--dim);
  }

  input:disabled,
  input:disabled + .unit {
    color: var(--dim-2);
  }
</style>
