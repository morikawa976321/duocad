<script lang="ts">
  /**
   * ファイルパネル — `App.svelte` の左サイドバー(`.data-panel`)の中身。`duocad/models/` の一覧を見せ、クリック1つで開く。
   * `BrowserPanel.svelte` と同じ作りで状態はコアが持つ(`documents` は `list_documents` の写し)。保存・開く・一覧は
   * `documentFiles.svelte.ts` が `session.sendCommand(...)` で直接送る(`CommandHost` は経由しない: 一覧のクリックは
   * 「対象を選ぶ」そのもので、引数収集の状態機械を通す理由が無い)。
   * ブラウザのネイティブファイルダイアログ(File System Access API)は使わない: ファイルを書くのはサーバ側のPythonで、ブラウザがハンドルを持っても噛み合わない。
   *
   * 保存は1操作ごとに自動(issue #5、本人判断 2026-09-16)。保存ボタンは無く、名前は行のタイトルをその場で打ち替えて変える
   * (`rename_document`。開いていない文書も変えられる。無題は最初の変更で `untitled-<n>.json` が付く)。別名で複製したければ行の「複製」。
   * 上書きの口はどこにも無い: 既存名への改名はサーバが拒否する(操作ログが唯一の正なので、潰したファイルは復旧できない)。
   * 開くにも「新規」(`onNew`)にも確認を挟まない(名前つきの文書は自動保存済みで失うものが無く、一覧のクリック1つで移れるのに新規だけ確認すると挙動が割れる)。
   *
   * 一覧の1行は正方形のサムネイル・ファイル名・作成日時・更新日時(本人指示 2026-10-04)。サムネイルから日時までが1つの「開く」ボタンで、
   * 右上の ⋮ で名前を変える・複製・削除のメニューを出す(`RowMenu.svelte`。ブラウザの行と共通)。サムネイルは行が見えたときに `onNeedThumbnail` で取りに行かせる(撮るのは `documentFiles.svelte.ts`)。
   * 作成日時を持たない既存ファイルは「—」(docs/UI.md)。まだファイルの無い無題の文書は、先頭に仮の行で出す(名前を付ける場所になる)。
   *
   * 複製・削除(issue #17)はディスク上のファイルの整理で、いま編集している文書は変わらない。複製先は行の直下の欄に `<元の名前>-copy` を
   * 先埋めして Enter で確定(既にあればサーバが拒否)。削除は `models/.trash/` への移動(`Session.delete_document`)で、
   * 画面から戻す口は無いので2段階で聞く(「削除」→ 行の直下に「本当に削除」。モーダルは出さない)。
   * 編集中のファイルも削除でき、文書は閉じてトップ画面へ戻るので確認の文言でそれを言う。
   *
   * 一覧の下は書き出し(STEP・STL)だけ。文書を変えない(操作ログに載らず undo の対象でもない)ので、ここでよい。
   * STEP/SVG 読み込みは文書を変えるverbなのでここには無い(`commands/files.ts` の `IMPORT_STEP`、`commands/sketch.ts` の `IMPORT_SVG`)。
   *
   * 名前とパスの欄は拡張子を打たせない(`SuffixField.svelte`。`.json` / `.step` / `.stl` は欄の右に固定で、送るときに付ける。本人指示 2026-10-07)。
   * 書き出しのパス欄は送信後も消さず、既定は今の文書のファイル名。文書が替わったら(`generation` が進んだら)その文書の名前に入れ直す
   * (前の文書の名前が残ると、別の文書の書き出しが前のファイルを上書きする)。
   * 改名欄と複製欄は今の名前(複製は `<元の名前>-copy`)を先埋めして選んだ状態で出し、Esc で取り消す。送っても欄は消さず、
   * 断られたら打った名前が残る(改名は送った名前が一覧に載ったら、複製は成功の応答 `lastCopied` が来たら閉じる)。
   * 改名欄は外を押しても確定する(ブラウザの行と同じ)。使えない名前のまま外を押したら元の名前へ戻す。
   */
  import { tick, untrack } from 'svelte'
  import { pathLike, unquotePath } from './commands/command'
  import { documentTitle } from './documentTitle'
  import FileNameField from './FileNameField.svelte'
  import { formatStamp } from './formatStamp'
  import Icon from './Icon.svelte'
  import IconButton from './IconButton.svelte'
  import { isImeKey } from './keys'
  import RowMenu, { type RowMenuItem } from './RowMenu.svelte'
  import type { DocumentInfo } from './session'
  import SuffixField, { withSuffix, withoutSuffix } from './SuffixField.svelte'

  let {
    documents,
    currentName,
    documentOpen,
    onRename,
    onOpen,
    onNew,
    onCopy,
    onDelete,
    onExportStep,
    onExportStl,
    thumbnailUrl,
    onNeedThumbnail,
    lastCopied,
    generation,
  }: {
    documents: DocumentInfo[]
    /** サーバの `state.current_name` の写し(無ければ `null`)。名前は文字で出さず(ヘッダの `#current-file` と二重になる)、一覧の当該行を光らせる(`BrowserPanel.svelte` の `.sketch-row.active` と同じ形)。 */
    currentName: string | null
    /** 文書を開いているか。閉じている(トップ画面)間は、今の文書に向けた口(改名・書き出し)を出さない。 */
    documentOpen: boolean
    /** `source` は改名するファイル。null はいま編集している無題の文書(ファイルがまだ無い)。既存名を渡してもサーバが拒否する。 */
    onRename: (source: string | null, name: string) => void
    onOpen: (name: string) => void
    onNew: () => void
    onCopy: (source: string, dest: string) => void
    /** 編集中のファイルなら、消した後で文書が閉じる。 */
    onDelete: (name: string) => void
    onExportStep: (path: string) => void
    /** 粗さは固定で選べない。 */
    onExportStl: (path: string) => void
    /** 無ければ null(仮の絵を出す)。 */
    thumbnailUrl: (name: string) => string | null
    onNeedThumbnail: (name: string, version: number | null) => void
    /** 最後に成功した複製(`documentFiles.lastCopied`)。成功のたびに別のオブジェクトになる。 */
    lastCopied: { name: string } | null
    /** 文書の世代(`documentFiles.generation`)。改名では進まない。 */
    generation: number
  } = $props()

  function currentStem(): string {
    return currentName === null ? '' : documentTitle(currentName)
  }

  /** `duocad/document_name.py` の `MAX_NAME_UNITS`(ファイル名の上限255から、書き込みが足す `.png.writing` の12を引いた値)の写し。 */
  const MAX_NAME_UNITS = 243

  /**
   * 打った名前(拡張子 `.json` は送るときに付く)が使える形か。最終判定はサーバ(`Session._resolve_document_name` の `is_relative_to` 検査と
   * `duocad/document_name.py` の文字・長さの検査)で、ここは明らかに拒まれる形を早く言う入力補助。実在・既存名は見ない: `documents` は `list_documents` を最後に呼んだ時点の写しでしかなく、
   * 正はサーバの `rename_document`(拒否は `onError` -> `fail()` のトースト1枚。新しい通知経路を作らない)。
   */
  function nameProblem(text: string): string | null {
    const trimmed = text.trim()
    if (trimmed === '') return 'ファイル名を打つ(例: model)'
    if (trimmed.includes('/') || trimmed.includes('\\')) return '区切り文字は使えない(ファイル名だけ)'
    if (trimmed.includes(':')) return "':' は使えない(ドライブ指定・代替ストリームの入口になる)"
    const forbidden = [...trimmed].find((char) => '<>"|?*'.includes(char) || char.charCodeAt(0) < 0x20)
    if (forbidden !== undefined) {
      return forbidden.charCodeAt(0) < 0x20 ? '制御文字は使えない' : `'${forbidden}' は使えない(Windowsのファイル名に使えない文字)`
    }
    if (trimmed === '.' || trimmed === '..') return '使えないファイル名'
    if (withoutSuffix(trimmed, '.json') === '') return 'ファイル名を打つ(例: model)'
    if (withSuffix(trimmed, '.json').length > MAX_NAME_UNITS) {
      return `名前が長すぎる(拡張子込みで${MAX_NAME_UNITS}文字まで。保存の一時ファイルの名前が上限を超える)`
    }
    return null
  }

  /** 一覧の1行。`name` が空なのは、まだファイルの無い無題の文書(仮の行)。 */
  type FileRow = { key: string; open: boolean; file: DocumentInfo }

  /**
   * 開いている文書の行の鍵。ファイル名を鍵にすると、改名欄に打っている間に自動保存が無題へ名前を付けたとき、
   * 行が作り直されて打ちかけの名前とフォーカスが消える。
   */
  const OPEN_KEY = 'open'
  const UNSAVED: FileRow = { key: OPEN_KEY, open: true, file: { name: '', mtime: 0, created: null, thumb: null } }

  const rows = $derived.by((): FileRow[] => {
    const saved = [...documents]
      .sort((a, b) => b.mtime - a.mtime)
      .map((file) => {
        const open = file.name === currentName
        return { key: open ? OPEN_KEY : file.name, open, file }
      })
    return documentOpen && currentName === null ? [UNSAVED, ...saved] : saved
  })

  /** ⋮ のメニューを開いている行の鍵。 */
  let menuKey = $state<string | null>(null)
  const menuRow = $derived(rows.find((row) => row.key === menuKey) ?? null)
  /** タイトルを打ち替えている行の鍵。複製・削除の確認中の行と同時には立たない。 */
  let renamingKey = $state<string | null>(null)
  let renameDraft = $state('')
  /** 送って応答を待っている新しい名前。 */
  let renameSent = $state<string | null>(null)
  const renamingRow = $derived(rows.find((row) => row.key === renamingKey) ?? null)

  const renameUnchanged = $derived.by(() => {
    const name = renamingRow?.file.name ?? ''
    if (name === '') return renameDraft.trim() === ''
    // 先埋めとの文字列の一致も見る: `part.json.json` の先埋め `part.json` は `withSuffix` すると別名になる。
    return renameDraft === documentTitle(name) || withSuffix(renameDraft, '.json') === name
  })

  /** 既にある名前は手元の一覧でも見て、送る前に欄の下で言う。一覧に出ないファイル(壊れたもの)と重なったときはサーバが断る。 */
  const renameProblem = $derived.by(() => {
    if (renamingRow === null || renameUnchanged) return null
    const problem = nameProblem(renameDraft)
    if (problem !== null) return problem
    const dest = withSuffix(renameDraft, '.json')
    return documents.some((file) => file.name === dest) ? `${documentTitle(dest)} は既にある(別の名前にする)` : null
  })

  function startRename(row: FileRow): void {
    cancelRowActions()
    renamingKey = row.key
    renameDraft = documentTitle(row.file.name)
  }

  function cancelRename(): void {
    renamingKey = null
    renameDraft = ''
    renameSent = null
  }

  function submitRename(): void {
    if (renamingRow === null || renameProblem !== null) return
    if (renameUnchanged) {
      cancelRename()
      return
    }
    renameSent = withSuffix(renameDraft, '.json')
    onRename(renamingRow.file.name === '' ? null : renamingRow.file.name, renameSent)
  }

  /** `key` で自分の行かを確かめる: 閉じた欄の blur は DOM から外れるときに遅れて届き、その間に別の行の改名が始まっていることがある。 */
  function leaveRename(key: string): void {
    if (renamingKey !== key) return
    if (renameProblem !== null || renameSent === withSuffix(renameDraft, '.json')) cancelRename()
    else submitRename()
  }

  $effect(() => {
    if (renamingKey === null) return
    if (renamingRow === null || documents.some((file) => file.name === renameSent)) cancelRename()
  })

  // 文書が替わったら、打ちかけの名前とメニューを捨てる(開いている文書の行は鍵が同じなので、残すと次の文書へ移る)。
  $effect.pre(() => {
    void generation
    untrack(() => {
      cancelRename()
      menuKey = null
    })
  })

  /** 「新規」の直後に、仮の行のタイトルを打てる状態にする(`App.svelte` が呼ぶ)。 */
  export function nameNewDocument(): void {
    if (documentOpen && currentName === null) startRename(UNSAVED)
  }

  /**
   * 行が一覧の見える範囲(+少し先)に入ったらサムネイルを求め、見えている間に版が上がったら求め直す(`update`)。
   * 引数は値で受ける: 関数を渡すと Svelte は中の `file.thumb` を読まないので、版が上がっても `update` が呼ばれない(svelte 5.56 のコンパイル結果で確認)。
   */
  function whenVisible(node: HTMLElement, wanted: { name: string; thumb: number | null }) {
    let visible = false
    let current = wanted
    const observer = new IntersectionObserver(
      (entries) => {
        visible = entries.some((entry) => entry.isIntersecting)
        if (visible) onNeedThumbnail(current.name, current.thumb)
      },
      { root: node.closest('.list'), rootMargin: '200px 0px' },
    )
    observer.observe(node)
    return {
      update(next: { name: string; thumb: number | null }) {
        current = next
        if (visible) onNeedThumbnail(current.name, current.thumb)
      },
      destroy() {
        observer.disconnect()
      },
    }
  }

  function menuItems(row: FileRow): RowMenuItem[] {
    const { name } = row.file
    if (name === '') return [{ label: '名前を付ける', title: 'この文書に名前を付ける', run: () => startRename(row) }]
    return [
      { label: '名前を変える', title: 'このファイルの名前を変える', run: () => startRename(row) },
      { label: '複製', title: 'このファイルを別名で複製', run: () => startCopy(name) },
      { label: '削除', title: 'このファイルをゴミ箱へ移す(次に確認が出る)', run: () => startDelete(name) },
    ]
  }

  /** 複製の名前を打っている元の行。削除の確認中の行と同時には立たない。 */
  let copyingFrom = $state<string | null>(null)
  let copyName = $state('')
  let deletingName = $state<string | null>(null)
  /** 送って応答を待っている複製先と、送った時点の `lastCopied`。それより後に同じ名前の成功が来たら欄を閉じる(`thenOpen` なら複製先を開く)。 */
  let copySent = $state<{ dest: string; before: { name: string } | null; thenOpen: boolean } | null>(null)

  $effect(() => {
    if (copySent !== null && lastCopied !== copySent.before && lastCopied?.name === copySent.dest) {
      const { dest, thenOpen } = copySent
      cancelRowActions()
      if (thenOpen) untrack(() => onOpen(dest))
    }
  })

  /** 複製先の先埋め: `<元の名前>-copy`(既にあれば `-copy2` …)。手元の一覧で見るだけで、存在の正はサーバ。 */
  function suggestCopyName(source: string): string {
    const stem = documentTitle(source)
    const taken = new Set(documents.map((file) => file.name))
    let candidate = `${stem}-copy`
    for (let n = 2; taken.has(`${candidate}.json`); n += 1) candidate = `${stem}-copy${n}`
    return candidate
  }

  function startCopy(source: string): void {
    cancelRowActions()
    copyingFrom = source
    copyName = suggestCopyName(source)
    // 欄はこの後のDOM更新で現れる(Svelteの更新は非同期)。
    void tick().then(() => {
      const field = document.querySelector<HTMLInputElement>('#file-copy-name')
      field?.focus()
      field?.select()
    })
  }

  const copyProblem = $derived(nameProblem(copyName))

  function submitCopy(thenOpen = false): void {
    if (copyingFrom === null || copyProblem !== null) return
    const dest = withSuffix(copyName, '.json')
    copySent = { dest, before: lastCopied, thenOpen }
    onCopy(copyingFrom, dest)
  }

  function cancelRowActions(): void {
    cancelRename()
    copyingFrom = null
    copyName = ''
    copySent = null
    deletingName = null
  }

  function startDelete(name: string): void {
    cancelRowActions()
    deletingName = name
    // 既定は「やめる」: 押し間違えの Enter で消えない。
    void tick().then(() => document.querySelector<HTMLButtonElement>('.confirm-row .files-row-cancel')?.focus())
  }

  /** 確認行のボタンで押した Esc は確認を閉じるだけにする(窓の Esc は選択と起動中のコマンドまで畳む)。 */
  function onConfirmKey(event: KeyboardEvent): void {
    if (event.key !== 'Escape' || isImeKey(event)) return
    event.preventDefault()
    event.stopPropagation()
    cancelRowActions()
  }

  function confirmDelete(): void {
    if (deletingName === null) return
    onDelete(deletingName)
    deletingName = null
  }

  /**
   * 空と、ファイル名の無いパス(`sub/` は拡張子を付けると `sub/.step` になる)だけを弾く(`nameProblem` は掛けない)。
   * 相対パスはサーバが `export/` 基準に解決する(保存の `models/` とは別の置き場)。
   */
  const pathProblem = pathLike('パス')

  function exportPathProblem(text: string, suffix: string): string | null {
    const empty = pathProblem(text)
    if (empty !== null) return empty
    const fileName = withoutSuffix(unquotePath(text), suffix).split(/[\\/]/).pop() ?? ''
    return fileName === '' ? 'ファイル名まで打つ' : null
  }

  let exportStepPath = $state('')
  /** 使えない値のまま Enter を押した。欄が空でも理由を出す。 */
  let exportStepAsked = $state(false)
  const exportStepProblem = $derived(exportPathProblem(exportStepPath, '.step'))

  function submitExportStep(): void {
    if (exportStepProblem !== null) {
      exportStepAsked = true
      return
    }
    onExportStep(withSuffix(unquotePath(exportStepPath), '.step'))
  }

  let exportStlPath = $state('')
  let exportStlAsked = $state(false)
  const exportStlProblem = $derived(exportPathProblem(exportStlPath, '.stl'))

  function submitExportStl(): void {
    if (exportStlProblem !== null) {
      exportStlAsked = true
      return
    }
    onExportStl(withSuffix(unquotePath(exportStlPath), '.stl'))
  }

  let seenGeneration: number | null = null
  let defaultStem = ''
  // 欄の既定は今の文書のファイル名。文書が替わったら入れ直し、同じ文書の中では名前が付く・変わるときも、
  // 既定のまま触っていない欄だけ追わせる(打った名前は残す)。
  $effect.pre(() => {
    const stem = currentStem()
    const changed = seenGeneration === null || generation !== seenGeneration
    untrack(() => {
      if (changed || exportStepPath === defaultStem) exportStepPath = stem
      if (changed || exportStlPath === defaultStem) exportStlPath = stem
      if (changed) {
        exportStepAsked = false
        exportStlAsked = false
      }
    })
    seenGeneration = generation
    defaultStem = stem
  })

  function onRowEnter(event: KeyboardEvent, submit: () => void): void {
    if (event.key !== 'Enter' || isImeKey(event)) return
    event.preventDefault()
    submit()
  }
</script>

{#snippet thumbnail(name: string)}
  {@const url = thumbnailUrl(name)}
  <span class="files-thumb">
    {#if url !== null}
      <img src={url} alt="" draggable="false" />
    {:else}
      <Icon name="cube" size="24px" />
    {/if}
  </span>
{/snippet}

<section class="files-panel">
  <div class="row">
    <button
      id="file-new"
      onclick={onNew}
      title="空の無題の文書から始める(今の文書はファイルに残る。「未保存」の札が出ているときは先に書き直し、書けなければ切り替えない)"
    >
      新規
    </button>
  </div>

  <div class="list" id="files-list" onscroll={() => (menuKey = null)}>
    {#if rows.length === 0}
      <span class="value empty dim">models/ にファイルが無い</span>
    {/if}
    {#each rows as row (row.key)}
      <!-- `active` は実機検査が行の印として読む。見た目は `row-active`(styles.css)。 -->
      {@const file = row.file}
      {@const unsaved = file.name === ''}
      <div
        class="files-row"
        class:active={row.open}
        class:row-active={row.open}
        class:menu-target={menuKey === row.key || renamingKey === row.key}
        data-row-id={row.key}
        use:whenVisible={{ name: file.name, thumb: file.thumb }}
      >
        {#if renamingKey === row.key}
          <div class="files-open">
            {@render thumbnail(file.name)}
            <span class="files-text renaming">
              <FileNameField
                bind:value={renameDraft}
                placeholder={unsaved ? '無題' : ''}
                onsubmit={submitRename}
                oncancel={cancelRename}
                onleave={() => leaveRename(row.key)}
              />
              <span class="files-rename-note hint" class:dim={renameProblem === null} class:bad={renameProblem !== null}>
                {renameProblem ?? `Enter で確定・Esc で${unsaved ? '無題のまま' : '取り消し'}`}
              </span>
            </span>
          </div>
        {:else}
          <!-- 開いている行は押せない(本人判断 2026-11-05、issue #275)。押すと開き直しになり、選択と起動中のコマンドが飛ぶ。 -->
          <button
            class="files-open"
            disabled={row.open}
            onclick={() => onOpen(file.name)}
            title={unsaved ? '無題の文書を編集中' : `${documentTitle(file.name)} を${row.open ? '編集中' : '開く'}`}
          >
            {@render thumbnail(file.name)}
            <span class="files-text">
              {#if unsaved}
                <span class="files-name">無題</span>
                <span class="files-date">最初の変更で名前が自動で付く</span>
              {:else}
                <span class="files-name">{documentTitle(file.name)}</span>
                <span class="files-date">作成日時 {formatStamp(file.created)}</span>
                <span class="files-date">更新日時 {formatStamp(file.mtime)}</span>
              {/if}
            </span>
          </button>
          <IconButton
            class="row-menu-toggle"
            icon="menu"
            label={unsaved ? '名前を付ける' : '名前を変える・複製・削除'}
            active={menuKey === row.key}
            onclick={() => (menuKey = menuKey === row.key ? null : row.key)}
            aria-haspopup="menu"
            aria-expanded={menuKey === row.key}
          />
        {/if}
      </div>
      {#if deletingName === file.name}
        <div class="new-row confirm-row">
          <!-- 幅240pxの行に収まる長さにする(長いと末尾が切れて読めない)。 -->
          <span class="confirm-text" title={file.name === currentName ? '開いている文書。閉じてゴミ箱へ移す' : undefined}>
            {file.name === currentName ? '閉じて削除' : 'ゴミ箱へ移す'}
          </span>
          <button
            class="files-delete-confirm"
            onclick={confirmDelete}
            onkeydown={onConfirmKey}
            title="models/.trash へ移す(画面からは戻せない)"
          >
            本当に削除
          </button>
          <button class="files-row-cancel" onclick={cancelRowActions} onkeydown={onConfirmKey}>やめる</button>
        </div>
      {/if}
      {#if copyingFrom === file.name}
        <div class="new-row copy-row">
          <SuffixField
            id="file-copy-name"
            suffix=".json"
            showSuffix={false}
            bind:value={copyName}
            selectOnFocus
            onkeydown={(event) => {
              if (event.key === 'Escape' && !isImeKey(event)) {
                event.preventDefault()
                cancelRowActions()
                return
              }
              onRowEnter(event, () => submitCopy())
            }}
          />
          <button id="file-copy-confirm" onclick={() => submitCopy()} disabled={copyProblem !== null}>複製</button>
          <button id="file-copy-open" onclick={() => submitCopy(true)} disabled={copyProblem !== null}>
            複製して開く
          </button>
          <button class="files-row-cancel" onclick={cancelRowActions}>やめる</button>
        </div>
        {#if copyName !== '' && copyProblem !== null}
          <span class="hint bad">{copyProblem}</span>
        {/if}
      {/if}
    {/each}
  </div>

  {#if documentOpen}
    <div class="io-section">
      <div class="new-row">
        <SuffixField
          id="file-export-step-path"
          suffix=".step"
          placeholder="part"
          bind:value={exportStepPath}
          onkeydown={(event) => onRowEnter(event, submitExportStep)}
        />
        <button
          id="file-export-step"
          onclick={submitExportStep}
          disabled={exportStepProblem !== null}
          title={exportStepProblem ?? undefined}
        >
          STEP書き出し
        </button>
      </div>
      {#if (exportStepPath !== '' || exportStepAsked) && exportStepProblem !== null}
        <span class="hint bad">{exportStepProblem}</span>
      {/if}

      <div class="new-row">
        <SuffixField
          id="file-export-stl-path"
          suffix=".stl"
          placeholder="part"
          bind:value={exportStlPath}
          onkeydown={(event) => onRowEnter(event, submitExportStl)}
        />
        <button
          id="file-export-stl"
          onclick={submitExportStl}
          disabled={exportStlProblem !== null}
          title={exportStlProblem ?? undefined}
        >
          STL書き出し
        </button>
      </div>
      {#if (exportStlPath !== '' || exportStlAsked) && exportStlProblem !== null}
        <span class="hint bad">{exportStlProblem}</span>
      {/if}
    </div>
  {/if}
</section>

<!-- `.files-panel` は溢れを切るので、その外(`.data-panel` の直下)に置く。 -->
{#if menuRow !== null}
  <RowMenu
    rowId={menuRow.key}
    name={menuRow.file.name === '' ? '無題' : documentTitle(menuRow.file.name)}
    items={menuItems(menuRow)}
    track={[rows, copyingFrom, deletingName, renamingKey, renameProblem]}
    onclose={() => (menuKey = null)}
  />
{/if}

<style>
  /* 左サイドバーの高さを受け取り、余った分は `.list` が持つ。溢れるのは `.list` の中だけなので `.viewport` の寸法には触らない。 */
  .files-panel {
    display: flex;
    flex-direction: column;
    gap: 4px;
    flex: 1 1 auto;
    min-height: 0;
    overflow: hidden;
    padding: 6px 8px;
  }

  .row {
    display: flex;
    align-items: center;
    gap: 8px;
    flex: 0 0 auto;
  }

  .row button {
    flex: 0 0 auto;
  }

  .new-row {
    display: flex;
    gap: 4px;
    flex: 0 0 auto;
  }

  .new-row button {
    flex: 0 0 auto;
  }

  /* 名前の欄を1行ぶん使い、ボタン3つ(複製・複製して開く・やめる)は次の行に並べる(同じ行だと欄が50px ほどに潰れる)。 */
  .copy-row {
    flex-wrap: wrap;
  }

  .copy-row :global(.suffix-field) {
    flex: 1 1 100%;
  }

  .list {
    flex: 1 1 auto;
    min-height: 0;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .files-row {
    display: flex;
    align-items: stretch;
    gap: 2px;
  }

  .files-open {
    flex: 1 1 auto;
    min-width: 0;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 3px 4px;
    border: 1px solid transparent;
    text-align: left;
    background: none;
  }

  button.files-open:not(:disabled):hover {
    background: var(--control-bg);
  }

  /* 押せない理由は「今開いている」ことで、行の印(`row-active`)が既に言っている。薄めると開いている文書が沈んで見える。 */
  button.files-open:disabled {
    color: inherit;
    background: none;
    cursor: default;
  }

  .files-thumb {
    flex: 0 0 auto;
    width: 67px;
    height: 67px;
    display: grid;
    place-items: center;
    background: var(--bg);
    border: 1px solid var(--line-soft);
    color: var(--dim-2);
  }

  .files-thumb img {
    display: block;
    width: 100%;
    height: 100%;
    object-fit: contain;
  }

  .files-text {
    flex: 1 1 auto;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  /* タイトル1行と日時2行ぶんの高さを保つ(名前を変える間も、タイトルとカードの高さが動かない)。 */
  .files-text.renaming {
    min-height: calc(1.5 * var(--fs) + 3 * var(--fs-meta) + 4px);
  }

  .files-rename-note {
    margin-top: 2px;
  }

  .files-name,
  .files-date {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .files-date {
    font-size: var(--fs-meta);
    color: var(--dim);
    font-variant-numeric: tabular-nums;
  }

  .files-row > :global(.row-menu-toggle) {
    align-self: flex-start;
  }

  .files-row-cancel,
  .files-delete-confirm {
    flex: 0 0 auto;
    padding: 1px 4px;
    font-size: var(--fs-meta);
    background: none;
    color: var(--dim);
    border: 1px solid transparent;
  }

  .files-row-cancel:hover {
    color: var(--text);
  }

  .files-delete-confirm {
    color: var(--accent);
    border-color: var(--accent);
  }

  .copy-row,
  .confirm-row {
    padding-left: 12px;
  }

  .confirm-row {
    align-items: center;
  }

  .confirm-text {
    flex: 1 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: var(--fs-meta);
    color: var(--dim);
  }

  /* `.list` は伸縮する(flex:1)のでスクロールを持つ。この区切りから下は縮まない(flex:0 0 auto)。 */
  .io-section {
    display: flex;
    flex-direction: column;
    gap: 4px;
    flex: 0 0 auto;
    border-top: 1px solid var(--line);
    padding-top: 6px;
  }
</style>
