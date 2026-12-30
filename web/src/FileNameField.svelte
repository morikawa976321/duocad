<script lang="ts">
  import { documentTitle } from './documentTitle'
  import { isImeKey } from './keys'

  /**
   * ファイル一覧のカードのタイトルを、その場で打ち替える欄。タイトルの文字の位置は動かさず、枠だけを足す。
   * 長い名前は折り返して全部見せるので `textarea` にする(改行は受け取らない)。
   * 拡張子は見せない。送るときに `withSuffix` で付けるのは呼ぶ側(`SuffixField.svelte` と同じ)。
   */
  let {
    value = $bindable(''),
    placeholder = '',
    onsubmit,
    oncancel,
    onleave,
  }: {
    value?: string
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

  /** Enter・Esc は窓まで届かせない: 起動中のコマンドの確定・中断になる。 */
  function onKey(event: KeyboardEvent): void {
    if (isImeKey(event) || (event.key !== 'Enter' && event.key !== 'Escape')) return
    event.preventDefault()
    event.stopPropagation()
    if (event.key === 'Escape') oncancel()
    else if (!event.repeat) onsubmit()
  }
</script>

<textarea
  class="name-field"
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
    value = pasted ? documentTitle(line) : line
  }}
  onblur={(event) => {
    // 別のウィンドウへ移ったときも blur は届くが、フォーカスは欄に残っている。打ちかけの名前で確定しない。
    if (document.activeElement !== event.currentTarget) onleave()
  }}
></textarea>

<style>
  /* 枠と内側の余白のぶんを負の margin で外へ出し、中の文字をタイトルと同じ位置に置く。 */
  .name-field {
    field-sizing: content;
    margin: -4px 0 -4px -6px;
    padding: 3px 5px;
    font: inherit;
    color: var(--text);
    background: var(--input-bg);
    border: 1px solid var(--accent);
    outline: none;
    resize: none;
    overflow: hidden;
    word-break: break-all;
  }
</style>
