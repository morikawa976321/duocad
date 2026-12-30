<script lang="ts">
  import { isImeKey } from './keys'
  import { withoutSuffix } from './SuffixField.svelte'

  /**
   * ファイル一覧のカードのタイトルを、その場で打ち替える欄。タイトルの文字の位置は動かさず、枠だけを足す。
   * 長い名前は折り返して全部見せるので `textarea` にする(改行は受け取らない)。
   * 拡張子は欄の外に固定で出し、送るときに `withSuffix` で付けるのは呼ぶ側(`SuffixField.svelte` と同じ)。
   */
  let {
    value = $bindable(''),
    suffix,
    placeholder = '',
    onsubmit,
    oncancel,
    onleave,
  }: {
    value?: string
    suffix: string
    /** 空のあいだ拡張子の代わりに出す文字。 */
    placeholder?: string
    onsubmit: () => void
    oncancel: () => void
    /** 欄の外を押した。欄が消えるときにも遅れて届く。 */
    onleave: () => void
  } = $props()

  function focusSelect(field: HTMLTextAreaElement): void {
    field.focus()
    field.select()
  }

  let field = $state<HTMLTextAreaElement>()

  /** 入力欄は文字の幅しか無い。枠の中の残り(拡張子と余白)を押しても、フォーカスを外さずカーソルを端へ置く。 */
  function onFrameDown(event: MouseEvent): void {
    if (field === undefined || event.target === field) return
    event.preventDefault()
    const at = event.clientX < field.getBoundingClientRect().left ? 0 : value.length
    field.setSelectionRange(at, at)
  }

  /** Enter・Esc は窓まで届かせない: 起動中のコマンドの確定・中断になる。 */
  function onKey(event: KeyboardEvent): void {
    if (isImeKey(event) || (event.key !== 'Enter' && event.key !== 'Escape')) return
    event.preventDefault()
    event.stopPropagation()
    if (event.key === 'Escape') oncancel()
    else if (!event.repeat) onsubmit()
  }
</script>

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<label class="name-field" onmousedown={onFrameDown}>
  <textarea
    bind:this={field}
    rows="1"
    aria-label="文書の名前"
    autocomplete="off"
    spellcheck="false"
    {placeholder}
    bind:value
    use:focusSelect
    onkeydown={onKey}
    oninput={(event) => {
      const line = value.replace(/[\r\n]+/g, '')
      const pasted = event instanceof InputEvent && event.inputType === 'insertFromPaste'
      value = pasted ? withoutSuffix(line, suffix) : line
    }}
    onblur={(event) => {
      // 別のウィンドウへ移ったときも blur は届くが、フォーカスは欄に残っている。打ちかけの名前で確定しない。
      if (document.activeElement !== event.currentTarget) onleave()
    }}
  ></textarea>
  {#if value !== '' || placeholder === ''}
    <span class="suffix" aria-hidden="true">{suffix}</span>
  {/if}
</label>

<style>
  /* 枠と内側の余白のぶんを負の margin で外へ出し、中の文字をタイトルと同じ位置に置く。 */
  .name-field {
    display: flex;
    align-items: flex-end;
    margin: -4px 0 -4px -6px;
    padding: 3px 5px;
    background: var(--input-bg);
    border: 1px solid var(--accent);
    cursor: text;
  }

  textarea {
    field-sizing: content;
    flex: 0 1 auto;
    min-width: 2px;
    padding: 0;
    font: inherit;
    color: var(--text);
    background: none;
    border: none;
    outline: none;
    resize: none;
    overflow: hidden;
    word-break: break-all;
  }

  .suffix {
    flex: 0 0 auto;
    color: var(--dim);
    user-select: none;
  }
</style>
