<script lang="ts">
  /**
   * アプリ層の組み立て — 接続・ビューポート・パネルを繋ぐ。
   * 引数を集める状態機械は `commands/CommandHost.svelte` に1つだけある。
   *
   * 選択の正はコアにある(docs/DESIGN_DECISIONS.md「層の分け方」)。ここは `state.selection` を
   * 描き直すだけで、選択の値を覚えない。責務は、ピック→コアの選択への翻訳(修飾キーで
   * 追加・除去・置き換え)と、previewController が指示する送信・幽霊の描画。
   */
  import { onMount, tick, untrack } from 'svelte'
  import CommandHost from './commands/CommandHost.svelte'
  import { sharedArgsChangeNote } from './sharedArgsController'
  import { appendedEntries } from './logTail'
  import { createPreviewController, type PreviewInput } from './previewController'
  import { clearEdit, expectedItems, modifyEdit, selectionDiff, toggleEdit, type SelectionEdit } from './selectionEdits'
  import { createFaceKinds } from './faceKinds'
  import {
    bodyRef,
    commandRequest,
    datumKind,
    datumRef,
    edgeRef,
    faceRef,
    measureItemRef,
    pickedRefOf,
    refKey,
    refsOfKind,
    regionRef,
    sameRef,
    sketchEntityRef,
    vertexRef,
    type CommandCategory,
    type BuiltCommandRequest,
    type PickTarget,
    type Point2,
    type SelectableKind,
  } from './commands/command'
  import { categoryOf } from './commands/category'
  import { boxTakes, foldRef, foldRefs, grainOf, hoverGrainOf, NO_GRAIN, pointPickTakes, type SelectionGrain } from './commands/grain'
  import {
    MOVE_BODY,
    SKETCH_FEATURE_COMMANDS,
    SOLID_FEATURE_COMMANDS,
    needsSketchId,
  } from './commands/features'
  import { entityPointKeys, ghostCopies, snapSketchPoint } from './entityKinds'
  import { IMPORT_STEP } from './commands/files'
  import { isImeKey, isTextEntry, ownsEscapeKey } from './keys'
  import { INTERFERENCE } from './commands/interference'
  import { MEASURE } from './commands/measure'
  import { SELECT_SHARP_EDGES } from './commands/selectSharpEdges'
  import type { MeasureItem, MeasurePayload } from './session'
  import {
    OPTIMIZE_EMPTY_START_VERBS,
    OPTIMIZE_MODE_COMMANDS,
    OPTIMIZE_PRESET_ROLE,
    OPTIMIZE_ROLE_LABEL,
  } from './commands/optimize'
  import OptimizePanel from './OptimizePanel.svelte'
  import SelectionInfoPanel from './SelectionInfoPanel.svelte'
  import { optimizeNoticeFor, type OptimizeNotice } from './optimizeNotice'
  import { chosenStep, snapMinWidth } from './minWidth'
  import { buildSketchDraws } from './sketchDraws'
  import { installTestHooks } from './testHooks.svelte'
  import { bodyGhostRotation, ghostSources, resolvePicksForGhost, type GhostContext } from './ghostArgs'
  import {
    DEFAULT_SKETCH_COMMAND_ID,
    SKETCH_COMMANDS,
    SKETCH_CREATE,
    SKETCH_PENDING_COMMANDS,
    ghostEntity,
    runsOutsideSketch,
    runsWithoutSketchId,
  } from './commands/sketch'
  import ChannelBadge from './ChannelBadge.svelte'
  import { reloadIfServerReplaced } from './serverRestart.svelte'
  import FilesPanel from './FilesPanel.svelte'
  import StartScreen from './StartScreen.svelte'
  import BrowserPanel, { planeLabel } from './BrowserPanel.svelte'
  import Toast, { fail, errorLog, inform, withdraw } from './Toast.svelte'
  import {
    loadDataPanelOpen,
    loadPanelWidths,
    loadSidebarOpen,
    saveDataPanelOpen,
    savePanelWidths,
    saveSidebarOpen,
  } from './viewSettings'
  import PanelResizer from './PanelResizer.svelte'
  import { fitPanelWidths, PANEL_LIMITS, resizePanel, type Side } from './panelWidths'
  import {
    createSession,
    type Applied,
    type BasePlaneName,
    type BodyGeometry,
    type DatumName,
    type BodyRef,
    type ConnectionStatus,
    type EdgeChainsPayload,
    type EdgesPayload,
    type FaceChainsPayload,
    type FemStatus,
    type OptimizeConditionsReport,
    type OptimizeDebugPayload,
    type OptimizeProgress,
    type OptimizeResolutionPayload,
    type OptimizeResultPayload,
    type OptimizeStepMeta,
    type OptimizeStepVoxels,
    type PreviewPayload,
    type SelectionRef,
    type ServerState,
    type ShapeRef,
    type VerticesPayload,
  } from './session'
  import AiPanel from './AiPanel.svelte'
  import { createAiChat } from './aiChat.svelte'
  import {
    anyDebugFlag,
    debugKindsFor,
    readDebugFlags,
    type DebugFlags,
  } from './debugFlags'
  import SettingsDialog from './SettingsDialog.svelte'
  import { createDisplaySettings } from './displaySettings.svelte'
  import { createDocumentFiles } from './documentFiles.svelte'
  import { createFaceChains, suggestedAdditions } from './faceChains'
  import { createInterference } from './interference.svelte'
  import InterferencePanel from './InterferencePanel.svelte'
  import { createMeasurement } from './measurement.svelte'
  import { createSelectionInfo } from './selectionInfo.svelte'
  import { createServerWait } from './serverWait.svelte'
  import { createSketchGuideRequests } from './sketchGuideRequests.svelte'
  import WaitBar from './WaitBar.svelte'
  import FileDrop from './FileDrop.svelte'
  import {
    createViewport,
    type BoxSelectEvent,
    type PickEvent,
    type SketchEntityHit,
    type Viewport,
  } from './viewport'
  import type { PickKind, PickShapes, SketchGuideHit, ViewSnapshot } from './viewportTypes'
  import type { FeatureHandleSpec } from './commands/handleValue'
  import type { CommandRequest } from './generated/protocol'

  /**
   * ツールバーの中身(モードごと)。領域押し出しはソリッド側・スケッチ側の両方に載る。
   * `sketch_create` は載せない: verbの行に置くと、押すと戻ってくる操作と同じ見た目で
   * モードを切り替えるボタンになるため、モードの行(`.mode-row`)に置く(`mode` のdocstring)。
   */
  const SOLID_COMMANDS = [
    ...SOLID_FEATURE_COMMANDS,
    // `file` 分類はこの1つだけ(理由は `commands/files.ts`)。
    IMPORT_STEP,
    // 測定は verb ではなく `query`(文書もログも変えない)。通常モードだけ(`commands/measure.ts`)。
    MEASURE,
    // 干渉チェックも `query`。引数なしでその場で走り、結果は右のパネル(`InterferencePanel`)とビューポートの層に出る。
    INTERFERENCE,
    // 鋭い辺の選択は `selection`(選択を置き換えるだけ)。通常モードだけ(`commands/selectSharpEdges.ts`)。
    SELECT_SHARP_EDGES,
  ]
  const SKETCH_MODE_COMMANDS = [...SKETCH_COMMANDS, ...SKETCH_FEATURE_COMMANDS]

  /**
   * verb名 -> そのコマンドの分類。送信経路の分岐はこれだけで決まる。
   * モードごとの一覧を全部含めること: 漏れると `runCommand` がそのモードのverbを
   * 「未知のコマンド」で断る(`SKETCH_PENDING_COMMANDS` を足し忘れると即これを踏む)。
   */
  const CATEGORY_OF: Map<string, CommandCategory> = new Map(
    [
      ...SOLID_COMMANDS,
      ...SKETCH_PENDING_COMMANDS,
      ...SKETCH_MODE_COMMANDS,
      ...OPTIMIZE_MODE_COMMANDS,
    ].map((command) => [command.id, categoryOf(command)]),
  )
  /** verb名 -> その選択の粒度(`grain.ts`)。起動したときの選択を畳むのに使う(`onCommandStart`)。 */
  const GRAIN_OF: Map<string, SelectionGrain> = new Map(
    [
      ...SOLID_COMMANDS,
      ...SKETCH_PENDING_COMMANDS,
      ...SKETCH_MODE_COMMANDS,
      ...OPTIMIZE_MODE_COMMANDS,
    ].map((command) => [command.id, grainOf(command)]),
  )

  let container: HTMLDivElement
  let viewport: Viewport | null = null

  let status = $state<ConnectionStatus>('connecting')
  let connectionEpoch = 0
  let model = $state<ServerState | null>(null)
  let messages = $state<string[]>([])

  /** 送信中のコマンドの `client_op`(応答が返るまでの間だけ生きる)。 */
  let pendingOp = $state<number | null>(null)
  let dropUploading = $state(false)
  let dropSince = $state<number | null>(null)
  let opCounter = 0

  /** 画面にサーバ計算の幽霊が出ているか(テスト用フックが見る)。 */
  let previewing = $state(false)
  /** この画面が送ったコマンドの起動・終了の数。代案(`PreviewPayload.suggestion`)は、送った後に起動・終了を頼んでいたら使わない。 */
  let commandRequests = 0
  /** 最後に送ったプレビューの番号と、そのときの `commandRequests`。 */
  let previewAsked: { id: number; commands: number } | null = null
  const preview = createPreviewController({
    send(verb, args, id) {
      previewAsked = { id, commands: commandRequests }
      // スケッチの verb は確定と同じく編集中のスケッチを足す。
      const sketchVerb = CATEGORY_OF.get(verb) === 'sketch' && !runsOutsideSketch(verb) && !runsWithoutSketchId(verb)
      session.preview(verb, sketchVerb && sketchId !== null ? { ...args, sketch_id: sketchId } : args, id)
    },
    local: (verb, args) => showLocalGhost(verb, resolvePicksForGhost(ghostContext(), verb, args)),
    render: handlePreview,
    clear() {
      previewing = false
      viewport?.clearPreview()
      // 空配列なら宛先によらず消える。通常モードのサーバ幽霊も対象。
      viewport?.showSketchGhosts(sketchId ?? '', [])
    },
    hidden: () => { previewing = false },
    now: () => performance.now(),
    setTimer: (callback, delay) => setTimeout(callback, delay),
    clearTimer: (timer) => clearTimeout(timer),
  })

  // ---------------------------------------------------------------- モード(verbより1つ上の次元)
  /** スケッチを抜けたときの戻り先(最適化モード中にスケッチ名クリックで入ったら、抜けて最適化へ戻る)。 */
  type ResumeMode = 'idle' | 'optimize'
  /**
   * モード = 文書のどの部分系を編集対象にしているか(通常=ボディ群 / スケッチ=`sketches[i]` /
   * 最適化=`Document.optimize`)。verb = その対象に1操作を適用すること。次元が違うので
   * モードの行(`.mode-row`)が上、verbの行(`CommandHost`)が下。
   *
   * タグ付きユニオンにしたのは、スケッチと最適化モードが同時に真になる状態を書けなくするため。
   * `sketch-pending` はスケッチモードに入ったが、まだどのスケッチも開いていない状態(貼る先のクリック待ち)。
   *
   * 正はサーバの作業空間(`state.mode`。issue #153)で、ここは派生。画面はモードを自分で持たず、入る・出るは
   * `enter_sketch` / `leave_sketch` / `enter_optimize` / `leave_optimize` でサーバへ頼み、配信で変わる(AI の `enter_sketch` や
   * `sketch_create` でも同じ経路で変わる)。`sketch-pending` はサーバでは「通常モードで `sketch_create` を構えている」。
   * `Document` にはモードが無く、verb は毎回 `sketch_id` を明示で受け、MCP のツール一覧はモードによらず固定のまま。
   * モード遷移は undo/操作ログのどれとも一致しない(選択と同じ短命の共有状態)。
   */
  type Mode = { kind: 'idle' } | { kind: 'sketch-pending' } | { kind: 'sketch'; id: string } | { kind: 'optimize' }
  const mode = $derived.by<Mode>(() => {
    const server = model?.mode ?? { kind: 'idle' }
    if (server.kind === 'sketch') return { kind: 'sketch', id: server.sketch_id }
    if (server.kind === 'optimize') return { kind: 'optimize' }
    const pending = model?.command?.verb
    if (pending !== undefined && runsOutsideSketch(pending)) return { kind: 'sketch-pending' }
    return { kind: 'idle' }
  })
  /** スケッチを抜けたときの戻り先(最適化モードから入ったスケッチを抜けたら最適化モードへ戻る)。サーバは通常へ戻すので、こちらから入り直す。 */
  let resumeMemory: ResumeMode = 'idle'

  /**
   * 今どのスケッチを編集しているか(null なら編集していない)。`mode` からの派生。
   * `sketch-pending` では null のままなので、「基準平面を指せるのは `sketchId === null` のときだけ」
   * 等の規律(`wantsBasePlanes`)がそのまま貼る先待ちに効く。
   */
  const sketchId = $derived(mode.kind === 'sketch' ? mode.id : null)
  /** ポインタが指しているスケッチ平面上の点(確定前の線を見せるためだけ)。 */
  let hoverPoint = $state<Point2 | null>(null)
  /** コマンド層への参照(クリックで集めた点を渡す・失敗したら打った値を戻す)。 */
  let host = $state<{
    addPoint(u: number, v: number): boolean
    wantsPoint(): boolean
    wantsPlane(): boolean
    setBasePlane(name: BasePlaneName): boolean
    useSelectionAsPlane(what: 'face' | 'sketch'): boolean
    wantsPick(): PickTarget | null
    wantsPickDatum(): boolean
    setPick(ref: SelectionRef): boolean
    commitFailed(sendOnly?: boolean): void
    reconnected(): void
    commandSucceeded(): void
    previewFailed(message: string, input: PreviewInput): boolean
    previewSucceeded(): void
    refusesFace(bodyId: string, faceIndex: number): string | null
    undoLastPoint(): boolean
    evictionsFor(ref: SelectionRef, items: SelectionRef[]): SelectionRef[]
    isEmptyArgField(target: EventTarget | null): boolean
    setHandleValue(value: number): void
  } | null>(null)

  const faceKinds = createFaceKinds()

  /**
   * この版で形状最適化を使えるか(安定版は使えない。サーバが接続のたびに送る `optimize_status` の `available`)。`null` はまだ聞いていない ——
   * 入口は出さず、ステップの取り直し(安定版では断られてエラーのトーストになる)も頼まない。聞いた直後の `onOptimizeStatus` が頼み直す。
   * **接続が切れても `null` に戻さない**: 繋ぎ直しは最初に教わった URL へ行く(`session.ts` の `knownWebSocketUrl`)ので、同じタブで別の版の
   * サーバに繋がることは無く、答えは変わらない。
   * 戻すと、繋ぎ直すたびに最適化モードの画面が一度消え、起動中のコマンドの状態と食い違う(sol の指摘で確かめた)。
   */
  let shapeOptimizationAvailable = $state<boolean | null>(null)
  function askOptimizeSteps(): void {
    if (shapeOptimizationAvailable === true) session.optimizeSteps()
  }
  /**
   * 形状最適化モードの画面を出すか。モードは対応する文書実体が無いので画面側だけの状態(バックエンドには知らせない)。
   * 使えると聞くまで(接続し直した直後を含む)は、モードを保ったまま画面と問い合わせを止める。
   */
  const optimizeMode = $derived(mode.kind === 'optimize' && shapeOptimizationAvailable === true)
  /** コマンドの行を作り直す鍵。最適化モードでも画面を止めている間は通常の行を出すので、行の顔ぶれが変わるたびに作り直す(起動中のコマンドを別の一覧へ持ち越さない)。 */
  const commandRowKey = $derived(mode.kind === 'optimize' && !optimizeMode ? 'idle' : mode.kind)
  /**
   * 直近にトーストへ出した `stale` の鍵(`role:body:index:code`)。`code` を含めないと、
   * `hidden`(出さない側)で記録された対象が後で `fingerprint`/`missing`(出す側)に変わっても
   * 「既に見た」と誤判定され二度と通知されない。消えたら忘れる(次に見た集合で作り直す)。
   */
  let seenStaleKeys = new Set<string>()

  // ---------------------------------------------------------------- D: 辺とフィーチャ
  /** 起動中のコマンドが選択から取る種別(`CommandHost` が知らせる)。 */
  let wantedKinds = $state<SelectableKind[]>([])
  /**
   * 起動中のコマンド(無起動・スケッチの既定「選ぶ」は null)。`CommandHost` の
   * `onStart` / `onEnd` と `onModeChanged` だけが書く。描画に使わない。
   *
   * 起動中は素のクリックが選択のトグルになり(`toggleOnlyMode`)、終わると選択を全解除する
   * (`onCommandEnd`)。保持/除外ソリッド・拘束面の集合 verb は既存の割り当てが選択状態で現れ、
   * 測定は対象がちょうど2つなので、置き換えのままだと成り立たない。
   */
  let activeVerb: string | null = null
  /** 集合 verb の起動時に表示へ戻した非表示ボディの `set_visible` の応答待ち。全部戻ってから既存の割り当てを選択に並べる(`onCommandStart`)。 */
  let pendingOptimizePreset: { role: 'preserve_bodies' | 'exclude_bodies' | 'fixtures'; ops: Set<number> } | null = null
  /** 起動中のコマンドが基準平面を要求しているか(`CommandHost` が知らせる)。要求している間だけ指せる。 */
  let wantedPlane = $state(false)
  /** 起動中のコマンドが図形の直接ピックを待っている種別(`CommandHost` が知らせる)。待っている間だけ指せる。 */
  let wantedPick = $state<PickTarget | null>(null)
  /** 待っているピック引数が原点パーツも受けるか(`PickArgSpec.datum`)。 */
  let wantedPickDatum = $state(false)
  /**
   * 起動中のコマンドが頂点そのものを対象にするか(`SelectionArgSpec.pickVertices`。測定)。
   * `wantedPick === 'vertex'` と同じ扱いで、対象ボディの頂点を候補に出し、辺より先に取る。
   */
  let wantedVertices = $state(false)
  /** 起動中のコマンドが受ける面・辺の形(`SelectionArgSpec.shapes`。測定の平らな面・直線の辺)。 */
  let wantedShapes = $state<PickShapes>({ faces: null, edges: null })
  /** 起動中のコマンドが出す矢印のハンドル(押し出し・フィレット。issue #356)。 */
  let wantedHandle = $state<FeatureHandleSpec | null>(null)
  /** 起動中のコマンドが持ち主(ボディ・図形)ごとに効くか(`CommandHost` が知らせる)。クリックとホバーをその粒度へ畳む。 */
  let wantedGrain = $state<SelectionGrain>(NO_GRAIN)
  /** 取り寄せた辺(body_id -> その版の折れ線)。カーソルの近くのボディから頼む(`requestPickData`)。 */
  let edges = $state<Record<string, EdgesPayload>>({})
  /** 取り寄せ中のもの(`${body_id}:${revision}`)。同じ要求を何度も投げないため。 */
  let edgesAsked = new Set<string>()
  /** 取り寄せた辺の連なり(body_id -> その形の連なりの全部)。辺を渡し直したら覚えさせ直す。描画の依存ではないので `$state` にしない。 */
  let edgeChains: Record<string, { shape_revision: number; chains: number[][] }> = {}
  /** 連なりを頼んだ辺(`${body_id}:${shape_revision}:${辺の添字}`)。 */
  let edgeChainsAsked = new Set<string>()
  /** 丸めの面の連なり(「面の削除」でクリックを広げる)。 */
  const faceChains = createFaceChains({
    shapeRevisionOf: (bodyId) => model?.bodies.find((body) => body.body_id === bodyId)?.shape_revision,
    send: (bodyId, faces) => session.getFaceChains(bodyId, faces),
  })
  /**
   * 連なりが届くまで待たせているクリック・矩形選択(新しいものが古いものを置き換える)。待たせている間は確定させない
   * (`CommandHost` の `busy`。確定が先に届くと、待たせたクリックの辺を入れずに丸める)。
   */
  let pendingChainPick = $state<(() => boolean) | null>(null)
  /** 頂点の座標(カーソルの近くのボディと、選択に頂点が入っているボディの分だけ取り寄せる)。 */
  let vertices = $state<Record<string, VerticesPayload>>({})
  /** 取り寄せ中のもの(辺と同じ形の印)。 */
  let verticesAsked = new Set<string>()

  // ---------------------------------------------------------------- E: ファイルと履歴
  /** ファイル操作と `duocad/models/` の一覧。応答待ち(`pendingOp`)はこちらの持ち物なので貸す。 */
  const files = createDocumentFiles({
    sendCommand: (...request) => session.sendCommand(...request),
    nextOp,
    hold: (op) => (pendingOp = op),
    release: releasePending,
    note,
    inform,
    // トップ画面も一覧を見せているので、そちらが出ている間も取り直す。
    panelOpen: () => dataPanelOpen || showStart,
    captureThumbnail: () => viewport?.captureThumbnail() ?? null,
    connected: () => status === 'open',
  })
  /**
   * 今の文書がそのままファイルに載っているか(ヘッダの `#save-state`。サーバの写し `Session.saved`)。
   * 自動保存が書けなかったときだけ false。無題で何も変えていない文書は true。
   */
  const saved = $derived(model?.saved ?? true)
  /** 文書を開いているか(`state.document_open`)。最初の状態が届くまでは false(閉じて起動したサーバでツールバーが一瞬出るのを防ぐ)。 */
  const documentOpen = $derived(model?.document_open ?? false)
  /** トップ画面を出すか。状態が届いて、閉じていると分かったときだけ。 */
  const showStart = $derived(model !== null && !model.document_open)
  /** 直前の状態で開いていたか(閉じた瞬間だけ後片付けをする。`handleState`)。 */
  let wasDocumentOpen = false
  /**
   * 左サイドバー(ファイル一覧)を出しているか。見た目だけの状態でコアには送らない。
   * 開閉のたびに `.viewport` の寸法が変わり射影が変わる(`viewport.ts` の `applySize`)ので、
   * 画面座標を使い回す側(実機検査)は開閉を挟んだら取り直すこと。
   */
  let dataPanelOpen = $state(loadDataPanelOpen())
  /** 右サイドバー(`AiPanel` だけ)を開いているか。`{#if}` で `<aside>` ごと出し分け。`.viewport` のサイズ指定は動かさず、flex の配分だけが変わる(左と同じ)。 */
  let sidebarOpen = $state(loadSidebarOpen())
  let aiPanel: { focusInput(): void } | undefined = $state()
  $effect(() => saveDataPanelOpen(dataPanelOpen))
  $effect(() => saveSidebarOpen(sidebarOpen))
  /** 左右サイドバーの好みの幅(境界のつまみで変える)と、窓に収めて実際に出す幅(`panelWidths.ts`)。 */
  let panelPreferred = $state(loadPanelWidths())
  let mainWidth = $state(0)
  const panelOpen = $derived({ left: dataPanelOpen, right: sidebarOpen })
  const panelWidths = $derived(fitPanelWidths(mainWidth, panelPreferred, panelOpen))
  const panelResizeHandlers = (side: Side) => ({
    onresize: (width: number) => (panelPreferred = resizePanel(side, width, mainWidth, panelPreferred, panelOpen)),
    oncommit: () => savePanelWidths(panelPreferred),
    onreset: () => {
      panelPreferred = { ...panelPreferred, [side]: PANEL_LIMITS[side].initial }
      savePanelWidths(panelPreferred)
    },
  })
  /** 起動中のコマンドのパネルを入れる列(`CommandHost` の `panelSlot`)。 */
  let rightColumn = $state<HTMLElement | null>(null)

  /** 設定ダイアログ(`SettingsDialog.svelte`)を出しているか。見た目だけの状態。 */
  let settingsOpen = $state(false)
  /** 形状最適化の CG を解く装置の設定(サーバの `fem_status`)。 */
  let femStatus = $state<FemStatus | null>(null)
  /** 画角・原点ギズモ・断面(どれも文書の状態ではない)。 */
  const display = createDisplaySettings({ fail })
  /**
   * この画面が出した `client_op` の控え。パラメータの打ち直しや可視性の切り替えは
   * `pendingOp` を立てない経路なので、`pendingOp` では自分の操作を照合できない。
   * 返ってきた `applied.client_op` で照合する。
   */
  const myClientOps = new Set<number>()
  /** 直前に「面の削除」の代案で広げた選択の鍵(`suggestedAdditions`)。 */
  let widenedDeletion: string | null = null
  /**
   * この画面が送って、配信がまだ返ってこない選択の変更(`client_op` -> 選択への効き方。`null` はサーバが決める変更)。
   * 並びは送った順で、サーバが処理する順でもある。差分は `currentItems()` がこれを重ねた選択に対して組む。
   * クリックは手元に溜めずすぐ送る: 溜めた分は、後から送る要求(確定・中断・取り消し)より遅れて届いて効いてしまう。
   */
  const selectionOpsInFlight = new Map<number, SelectionEdit | null>()
  /** 代案で選択を広げた変更の `client_op`。返ってくるまで確定させない(広げた範囲が画面に出る前の Enter で確定しない)。 */
  let wideningOp = $state<number | null>(null)
  /**
   * この画面のクリックで選択が変わった回数(コマンド層の「即適用」の引き金)。
   * Enterの要らないコマンド(`command.ts` の `needsEnter`)の引き金は人がこの画面で指したことでなければならない。
   * 選択集合はAIも `modify_selection` で書き換えられるので、選択の個数だけを見ると人が触っていないのに文書が変わる。
   * 数だけを渡すのは、コマンド層に「誰が変えたか」の判断を持ち込まないため。
   */
  let selfSelections = $state(0)
  /**
   * いまのコマンドが画面で起動した時点で、送り終えていた最後の `client_op`。その応答は起動より前の操作のものなので
   * `selfSelections` に数えない(数えると、中断の直前に押した分の応答が、起動し直した後に届いて即適用を引く)。
   */
  let opsBeforeCommand = 0
  /**
   * 送った `select_face_boundaries` の op(返るまで送り直さない)。人のクリックではないので `selfSelections` に数えない
   * (数えると、繋ぎ直した後の空振りの応答が別の画面で起動された即適用の verb を確定させる)。
   */
  let faceBoundaryOp: number | null = null

  // ---------------------------------------------------------------- G: アプリ内AIエージェント
  /** AI パネルの本体(会話欄)を出しているか。サイドバーを閉じるとパネルごと消えるので、開き直したら開いた状態に戻す。 */
  let aiPanelOpen = $state(true)
  $effect(() => {
    if (!sidebarOpen) aiPanelOpen = true
  })
  const ai = createAiChat({
    send: (text) => session.aiSend(text),
    fail,
    inform,
    hidden: () => !sidebarOpen || !aiPanelOpen,
  })

  const serverWait = createServerWait()
  let serverSince = $state<number | null>(null)
  $effect(() => {
    const times = [serverSince, dropSince].filter((time): time is number => time !== null)
    serverWait.update(times.length === 0 ? null : Math.min(...times))
  })
  // `FileDrop` は取り込みへ渡したあと `since` を残す。その応答か失敗で `pendingOp` が解けたら、ここで消す。
  $effect(() => {
    if (!dropUploading && pendingOp === null) dropSince = null
  })

  const session = createSession({
    onState: handleState,
    onWaiting: (oldestSentAt) => {
      serverSince = oldestSentAt
    },
    onError: (wireMessage, where, clientOp, previewId, kind) => {
      // サーバは `例外名: 本文` で返す(MCP と同じ形)。入力の誤り・断りは例外名が使う人に何も言わないので、画面に出すときだけ落とす。
      const message = kind === 'refusal' || kind === 'history_edge' ? wireMessage.replace(/^[A-Za-z_]\w*: /, '') : wireMessage
      // プレビューの断りは待ちの1行に出す(トーストにすると打ち替えるたびに積もる)。後から送った要求があれば古い断りで、
      // 捨てる(消すと、その後の要求の応答まで捨てる)。
      if (where === 'preview') {
        const failed = preview.failed(previewId ?? null)
        if (failed === null) return
        preview.clear()
        if (host?.previewFailed(message, failed) !== true) fail(`エラー[preview] ${message}`)
        return
      }
      // 干渉チェックの要求の失敗(対象が足りない等)。待ちバーも `pendingOp` も使っていないので、実行中の表示を解くだけ。
      if (where === 'check_interference') {
        interference.onError(clientOp)
        fail(message)
        return
      }
      // サムネイルは裏の要求。`pendingOp` を解くと、待っていた操作の確定より先に次の Enter が通る。
      if (where === 'save_thumbnail' || where === 'get_thumbnail') {
        files.dropThumbnailRequests()
        fail(`エラー[${where}] ${message}`)
        return
      }
      // `send` はverbではなく「繋がっていないので送れなかった」で、繋がっていないことに気づく唯一の札。
      // 内部の語を頭に付けない。
      // 履歴の端での取り消し・やり直しは壊れたのではないので赤い札にしない(判定はサーバ。印は `kind`)。
      if (kind === 'history_edge') inform(message)
      else fail(where === 'send' ? message : `エラー[${where}] ${message}`)
      // 待ちを解くのは、待っている操作そのものが失敗したときと、送れなかったときだけ。確定の直前に送った
      // プレビューなどの失敗で解くと、確定がまだサーバで走っている間に次の Enter が通る。
      if (where === 'send') {
        pendingOp = null
        // 送れなかった選択の変更の配信は来ない。残すと、繋ぎ直しの試行中に送って失敗しその試行が成功したとき、
        // 以後の選択の差分が、届かなかった変更を重ねた選択に対して組まれ続ける(`onStatus` の切断時だけでは捨てられない)。
        selectionOpsInFlight.clear()
        wideningOp = null
      } else {
        settleSelectionOp(clientOp ?? null)
        releasePending(clientOp ?? null)
      }
      if (where === 'preview') preview.clear()
      // 辺の取り寄せが失敗したら「頼んだ」印も消す(次に起動したときに取り直せる)
      if (where === 'get_edges' || where === 'send') edgesAsked.clear()
      if (where === 'get_edge_chains' || where === 'send') {
        edgeChainsAsked.clear()
        pendingChainPick = null
      }
      if (where === 'get_face_chains' || where === 'send') {
        faceChains.forgetAsked()
        pendingChainPick = null
      }
      if (where === 'get_vertices' || where === 'send') verticesAsked.clear()
      // 失敗してもやり直せる状態で返る: 選択も起動中のコマンドと打った値もコア側(`state.command`)にあり、
      // 失敗では消えない(OCCTのフィレットは半径に対して単調でなく、近い値で打ち直すのが実際の使い方)。
      const category = CATEGORY_OF.get(where)
      if (category === 'feature' || category === 'sketch' || where === 'send') host?.commitFailed(where === 'send')
    },
    onWarning: (message) => fail(`警告 ${message}`),
    onReconnected: () => void reloadIfServerReplaced(),
    onConnectionRestored: (failureNotice) => {
      if (failureNotice !== null) withdraw(failureNotice)
      inform('再接続した')
    },
    onStatus: (next) => {
      // 切断・再接続の試行は黙る(`session.ts` が「開けなかった試行」だけトーストへ回す)。
      if (next !== status) connectionEpoch += 1
      status = next
      // (再)接続したら今のAI設定を取り直す(切れている間に別の画面が `ai_configure` した可能性がある)。
      if (next === 'open') session.aiGetStatus()
      if (next === 'open') {
        session.femGetStatus()
        host?.reconnected()
      }
      // 人が最初の依頼を打っている間に、AIへツール定義を読ませておく(遅い機種で分単位かかる)。
      if (next === 'open') session.aiPrepare()
      // `models/` の一覧も取り直す(サーバの再起動・別セッションの保存で増減しうる)。
      if (next === 'open') files.refresh()
      // 応答待ちの最中に切れたら、その `client_op` はもう返ってこない。捨てないと
      // Enterが永久に拒否される(`onerror` を伴わない正常クローズで踏む)。
      if (next !== 'open' && pendingOp !== null) {
        pendingOp = null
        preview.clear()
      }
      // 選択の変更の配信も同じく返ってこない(残すと以後の差分が、届かなかった変更を重ねた選択に対して組まれ続ける)。
      if (next !== 'open') {
        selectionOpsInFlight.clear()
        wideningOp = null
        preview.disconnect()
      }
      // 切断中の要求は捨てられるが `edgesAsked` には残る。残すと再接続後も版が同じなら
      // 「もう頼んだ」と判断して二度と取りに行かず、そのBodyの辺が出ないままになる。
      if (next !== 'open') {
        edgesAsked.clear()
        edgeChainsAsked.clear()
        faceChains.forgetAsked()
        pendingChainPick = null
        verticesAsked.clear()
        files.dropThumbnailRequests()
        // 実行の押下への返事はもう来ない。走っているかは繋ぎ直したときの `optimize_status` で取り直す。
        optimizeStarting = false
      }
    },
    onPreview: preview.receive,
    onEdges: handleEdges,
    onEdgeChains: handleEdgeChains,
    onFaceChains: handleFaceChains,
    onVertices: handleVertices,
    // 断られたとき(`onError` の `get_edges` などの分岐)と同じく「頼んだ」印と待たせたクリックを消す(また見えたら取り直せる)。
    onPickDataStale: (kind) => {
      if (kind === 'edges') edgesAsked.clear()
      else if (kind === 'vertices') verticesAsked.clear()
      else {
        if (kind === 'edge_chains') edgeChainsAsked.clear()
        else faceChains.forgetAsked()
        pendingChainPick = null
      }
    },
    onMeasure: handleMeasure,
    onSelectionInfo: (payload) => selectionInfo.onResult(payload),
    onSketchGuides: (payload) => sketchGuides.onResult(payload),
    onInterference: (payload) => interference.onResult(payload),
    onFile: files.onFile,
    onAiStatus: ai.onStatus,
    onAiToolCall: ai.onToolCall,
    onAiResult: ai.onResult,
    onAiError: ai.onError,
    onAiHistory: ai.onHistory,
    onFemStatus: (next) => (femStatus = next),
    onOptimizeConditions: (report) => (optimizeConditions = report),
    onOptimizeResolution: (payload) => {
      optimizeResolution = payload
      // 段は応答で遅れて届く。要素サイズが変わると最小幅の段も引き直されるので、選んでいた幅を新しい段へ寄せる。
      const step = chosenStep(payload, optimizeElementSizeMm)
      if (step !== null) optimizeMinWidthMm = snapMinWidth(step.min_width_steps_mm, optimizeMinWidthMm)
    },
    onOptimizeStatus: (running, cancelling, finishing, available) => {
      shapeOptimizationAvailable = available
      // 使えないサーバに繋ぎ直したら、最適化モードとステップの表示に居残らない(断られる口を叩き続ける)。
      // スケッチの戻り先(`resume`)は `exitSketch` が同じ印で見る。
      if (!available) {
        if (mode.kind === 'optimize') session.leaveOptimize(nextOp())
        clearSearchSteps()
      }
      optimizeFinishing = running && finishing
      // 接続し直すと、待っていた形の返事は来ない。待ちを畳んで頼み直せるようにする(`$state` なので取得の `$effect` が走り直す)。
      searchStepVoxelsPending = null
      // 走り終わった・接続し直した・文書を切り替えた後は、その文書のステップを取り直す(走っている間は進捗で増える)。
      if (!running || searchSteps.length === 0) askOptimizeSteps()
      // 控えの確定はサーバが受け付けてから(押した瞬間だと、断られた押下が走っている実行の控えを上書きする)。
      if (running && optimizeStarting && optimizeStartingSettings !== null) optimizeRunSettings = optimizeStartingSettings
      optimizeStartingSettings = null
      optimizeRunning = running
      optimizeStarting = false
      // 中断中の印は走っている間だけ(畳まないと次の実行が中断表示から始まって見える)。
      optimizeCancelling = running && cancelling ? true : running ? optimizeCancelling : false
      // `running` は「いま開いている文書で走っているか」(サーバの `optimization_status`)。
      // 走らせたまま別の文書へ移ると偽になるので、その文書に進捗の行を残さない。
      if (!running) {
        optimizeProgress = null
        return
      }
      if (optimizeRunSettings !== null && optimizeRunSettings.name === files.currentName) {
        optimizeElementSizeMm = optimizeRunSettings.elementSizeMm
        optimizeMinWidthMm = optimizeRunSettings.minWidthMm
      }
      // 文書の差し替えで欄が空になっている(`resetOptimizeView`)。取り直しの `$effect` は
      // 実行中には問い合わせないので、ここで1回だけ頼む(でないと実行の終わりまで「確認している…」のまま)。
      if (optimizeConditions === null || optimizeResolution === null) {
        session.optimizeConditions()
        session.optimizeResolution(optimizeElementSizeMm)
      }
      // 走らせている文書へ戻ったら、実行中の表示が見えるモードへ入る(編集が断られる理由を画面に出す)。
      if (mode.kind === 'idle') session.enterOptimize(nextOp())
    },
    onOptimizeProgress: (event) => {
      // 前の実行の進捗が後から届くことがある(別の接続への配信待ち)。識別子は新しいほど大きい(`optimize_steps.py`)ので、
      // 表示を変える前に捨てる(捨てないと「このステップで仕上げる」が受け付けの閉じた後に押せて見える)。
      const run = event.run ?? event.step?.run
      if (run !== undefined && (run === searchStepsStaleRun || (searchStepsRun !== null && run < searchStepsRun))) return
      optimizeProgress = event
      const step = event.step
      if (step === undefined) return
      if (step.run !== searchStepsRun) {
        // 新しい実行の最初の進捗(前の実行の一覧が遅れて戻っていても、ここで切り替える)。
        searchSteps = []
        searchStepsRun = step.run
        searchStepSelected = null
        searchStepVoxels = null
      }
      if (step.index === searchSteps.length) searchSteps = [...searchSteps, step]
      else if (step.index > searchSteps.length) session.optimizeSteps() // 取りこぼした(接続し直した直後など)
    },
    onOptimizeSteps: (steps, finishable) => {
      const run = steps[0]?.run ?? null
      // 新しい実行を始めた後に届いた、前の実行の一覧は捨てる。
      if (run !== null && (run === searchStepsStaleRun || (searchStepsRun !== null && run < searchStepsRun))) return
      if (run !== searchStepsRun) {
        searchStepSelected = null
        searchStepVoxels = null
      }
      searchSteps = steps
      searchStepsRun = run
      searchStepsFinishable = finishable
      if (searchStepSelected !== null && searchStepSelected >= steps.length) searchStepSelected = null
    },
    onOptimizeStepVoxels: (payload) => {
      searchStepVoxelsPending = null
      // 別の実行の形(遅れて届いた返事)は捨てる。
      if (payload.run !== undefined && payload.run !== searchStepsRun) return
      searchStepVoxels = payload
    },
    onOptimizeDebug: handleOptimizeDebug,
    onOptimizeResult: handleOptimizeResult,
    onOptimizeError: (message, problems, cancelled, alreadyRunning) => {
      optimizeStarting = false
      optimizeStartingSettings = null
      optimizeFinishing = false
      // 別の実行が走っているという断りは、その実行の表示(進捗の行も通知)を消さない。
      if (alreadyRunning) {
        fail(`最適化: ${message}`)
        return
      }
      optimizeProgress = null
      // 中断はエラーではないのでトーストは出さず、パネルにだけ残す。
      if (cancelled) {
        optimizeNotice = {
          kind: 'info',
          lines: ['中断した。文書は1ビットも変わっていない(結果のボディは足していない)'],
        }
        return
      }
      // デバッグ表示は消さない(失敗したときこそ塊と節点を見たい)。次の実行が `runOptimization()` の先頭で消す。
      optimizeNotice = { kind: 'bad', lines: [message, ...problems] }
      fail(`最適化: ${message}`)
    },
  })

  // ---------------------------------------------------------------- H: 形状最適化を走らせる
  // `state.optimize`(条件の置かれ方)とは別の口。ここにあるのは実行可否・解像度・進捗・結果で、
  // どれも操作ログに載らない(`duocad/catalog.py` の `category="protocol"`)。
  let optimizeConditions = $state<OptimizeConditionsReport | null>(null)
  let optimizeResolution = $state<OptimizeResolutionPayload | null>(null)
  /** 要素サイズの入力[mm]。`null` = 空欄 = 既定(上限側、いちばん粗い)。範囲の判定はサーバー(`selected_error`)。 */
  let optimizeElementSizeMm = $state<number | null>(null)
  /** 選んでいる最小幅の段[mm](`min_width_steps_mm` のどれか)。`null` = 既定(いちばん細い段)。 */
  let optimizeMinWidthMm = $state<number | null>(null)
  let optimizeRunning = $state(false)
  /** 実行を押してからサーバの返事(`optimize_status` / `optimize_error`)が届くまで。二度押しを止める。 */
  let optimizeStarting = $state(false)
  /** 走っている、または走り出すところ。文書を変える操作を画面から出さない(サーバも断る)。 */
  const optimizeBusy = $derived(optimizeRunning || optimizeStarting)
  let optimizeCancelling = $state(false)
  let optimizeProgress = $state<OptimizeProgress | null>(null)
  type OptimizeRunSettings = { name: string | null; elementSizeMm: number | null; minWidthMm: number | null }
  /** 次に走らせるまで消えない通知(トーストは時間で消える)。 */
  let optimizeNotice = $state<OptimizeNotice | null>(null)
  /** 走らせたときの設定と文書。別の文書へ移ると欄は既定へ戻る(`resetOptimizeView`)ので、走らせた文書へ戻ったときにここから戻す。 */
  let optimizeRunSettings: OptimizeRunSettings | null = null
  /** 実行を押してからサーバが受け付けるまでの控え(`onOptimizeStatus` が `optimizeRunSettings` へ確定する)。 */
  let optimizeStartingSettings: OptimizeRunSettings | null = null

  /** いま効いている段(`chosenStep`。入力した値への応答がまだなら `null` で、実行させない)。 */
  const optimizeStep = $derived(chosenStep(optimizeResolution, optimizeElementSizeMm))

  // ---------------------------------------------------------------- H3: 探索のステップを切り替えて見る・選んで仕上げる
  // 正はサーバ(`duocad/optimize_steps.py`)。一覧は走っている間は進捗の `step` で伸び、終わった後・文書を切り替えた後は
  // `optimizeSteps()` で取り直す。形(表面のセル)は選んだときだけ1つずつ取りに行く(全部を配ると数十MBになる)。
  /** いま開いている文書の直近の実行のステップ。 */
  let searchSteps = $state.raw<OptimizeStepMeta[]>([])
  /** `searchSteps` の実行の識別子と、新しい実行を始めたときに捨てた前の実行の識別子(遅れて届く返事を見分ける)。 */
  let searchStepsRun: string | null = null
  let searchStepsStaleRun: string | null = null
  /** 実行の後に仕上げられるか(探索が合格形を出して終わった実行)。 */
  let searchStepsFinishable = $state(false)
  /** 選んでいるステップ。`null` は最新を追う。 */
  let searchStepSelected = $state<number | null>(null)
  /** ステップの形をボクセルで見ているか。 */
  let searchStepsShown = $state(false)
  let searchStepVoxels = $state.raw<OptimizeStepVoxels | null>(null)
  /** 返事を待っている形の番号(待つ間は次を頼まない。返事が来たら下の `$effect` が今の選択と比べ直す)。 */
  let searchStepVoxelsPending = $state<number | null>(null)
  /** 「このステップで仕上げる」を伝えた後、結果が届くまで。 */
  let optimizeFinishing = $state(false)
  const searchStepShownIndex = $derived(
    searchSteps.length === 0 ? null : (searchStepSelected ?? searchSteps.length - 1),
  )

  $effect(() => {
    if (shapeOptimizationAvailable !== true) return
    const wanted = searchStepsShown ? searchStepShownIndex : null
    const have = searchStepVoxels !== null && searchStepVoxels.run === searchStepsRun ? searchStepVoxels.index : null
    if (wanted === null || wanted === have || searchStepVoxelsPending !== null) return
    searchStepVoxelsPending = wanted
    session.optimizeStepVoxels(wanted)
  })

  function clearSearchSteps(): void {
    searchStepsRun = null
    searchSteps = []
    searchStepsFinishable = false
    searchStepSelected = null
    searchStepVoxels = null
    searchStepVoxelsPending = null
  }

  function finishOptimization(): void {
    if (searchSteps.length === 0 || optimizeFinishing || optimizeCancelling) return
    optimizeFinishing = true
    session.finishOptimization(searchStepSelected, debugKindsFor(debugFlags))
  }

  function runOptimization(): void {
    if (optimizeBusy) return
    optimizeStarting = true
    optimizeProgress = null
    optimizeNotice = null
    // 前の実行のデバッグ表示とステップを捨ててから走らせる(残すと古い塊が重なって見える)。
    clearOptimizeDebug()
    // 前の実行の一覧・形が遅れて届いたら捨てる印(文書を開き直したときに同じ実行の一覧を取り直すのは捨てない)。
    if (searchStepsRun !== null) searchStepsStaleRun = searchStepsRun
    clearSearchSteps()
    optimizeStartingSettings = { name: files.currentName, elementSizeMm: optimizeElementSizeMm, minWidthMm: optimizeMinWidthMm }
    session.runOptimization({
      elementSizeMm: optimizeStep?.element_size_mm ?? null,
      minWidthMm: optimizeMinWidthMm,
      debug: debugKindsFor(debugFlags),
    })
  }

  /** 最小幅の段を選んだ。 */
  function handleOptimizeMinWidth(value: number | null): void {
    optimizeMinWidthMm = value
  }

  /** 要素サイズの入力が変わった。その値の段はサーバーに聞く(格子の数え方は画面が持たない)。読めない入力は `null` が来る前に欄が止める。 */
  function handleOptimizeElementSize(value: number | null): void {
    optimizeElementSizeMm = value
    session.optimizeResolution(value)
  }

  /** 文書を差し替えたとき、前の文書について出していた最適化の表示を戻す。 */
  function resetOptimizeView(): void {
    optimizeNotice = null
    optimizeProgress = null
    optimizeElementSizeMm = null
    optimizeMinWidthMm = null
    optimizeResolution = null
    optimizeConditions = null
    clearOptimizeDebug()
    clearSearchSteps()
    // 開き直した文書の直近の実行のステップを取り直す(走っていない文書では状態の配信が来ないので、ここで頼む)。
    askOptimizeSteps()
  }

  // ---------------------------------------------------------------- H2: 開発用のデバッグ表示
  // URLパラメータでだけ出る(`debugFlags.ts`)。フラグが無ければ `session.runOptimization` に
  // 空配列を渡すだけで、製品の既定の画面は変わらない。材料はいま走らせた最適化そのものから来る。
  const debugFlags: DebugFlags = readDebugFlags(
    typeof location === 'undefined' ? '' : location.search,
  )
  // `$state.raw`: 深い `$state` にすると最大15万要素の配列がプロキシで包まれ、下の `$effect` が読むたびに要素ごとの追跡を払う。
  let optimizeDebugSpace = $state.raw<OptimizeDebugPayload | null>(null)
  let optimizeDebugRho = $state.raw<OptimizeDebugPayload | null>(null)
  let optimizeDebugAnchors = $state.raw<OptimizeDebugPayload | null>(null)
  /** `?voxel=1` のときだけ入る、隠す結果ボディ。表示だけ。 */
  let optimizeDebugHiddenBodyId = $state<string | null>(null)

  function clearOptimizeDebug(): void {
    optimizeDebugSpace = null
    optimizeDebugRho = null
    optimizeDebugAnchors = null
    optimizeDebugHiddenBodyId = null
  }

  /** デバッグ配信が届いた。塊は `stage: 'derive'`、面アンカーは `stage: 'mapping'`、密度場は `stage: 'final'` で各1回。同じ `kind` は後から来たほうで置き換える。 */
  function handleOptimizeDebug(payload: OptimizeDebugPayload): void {
    if (payload.kind === 'space') optimizeDebugSpace = payload
    else if (payload.kind === 'rho') optimizeDebugRho = payload
    else if (payload.kind === 'anchors') optimizeDebugAnchors = payload
  }

  /** デバッグ表示をビューポートへ当てる。フラグが無ければ呼ばない(既定の画面には触れる経路が無い)。 */
  $effect(() => {
    const step = searchStepsShown ? searchStepVoxels : null
    const stepVoxels =
      step?.grid && step.elements
        ? {
            grid: step.grid,
            elements: step.elements,
            total: step.total ?? step.elements.length,
            shown: step.shown ?? step.elements.length,
            stride: step.stride ?? 1,
          }
        : null
    const target = viewport
    if (!anyDebugFlag(debugFlags)) {
      // フラグが無い既定の画面では、ステップの形だけを出す(見ていなければ何も出さない)。
      target?.setOptimizeDebug(stepVoxels === null ? null : { space: null, rho: stepVoxels, anchors: null, hiddenBodyId: null })
      return
    }
    // 依存を先に読み切ってから呼ぶ。`viewport?.setOptimizeDebug({...})` と直接書くと、初回に
    // `viewport` が未定義だとオプショナル連鎖が引数の評価ごと飛ばし、依存を1つも登録できず
    // 二度と再実行されない(症状は「何も出ない」で、型検査にもコンソールにも出ない)。
    const voxels = (payload: OptimizeDebugPayload | null, want: boolean) =>
      want && payload?.elements
        ? {
            grid: payload.grid,
            elements: payload.elements,
            total: payload.total ?? payload.elements.length,
            shown: payload.shown ?? payload.elements.length,
            stride: payload.stride ?? 1,
          }
        : null
    const next = {
      space: voxels(optimizeDebugSpace, debugFlags.space),
      rho: stepVoxels ?? voxels(optimizeDebugRho, debugFlags.voxel),
      anchors:
        debugFlags.anchors && optimizeDebugAnchors?.fixed && optimizeDebugAnchors.load
          ? {
              // 格子も渡す(球の半径が要素サイズで決まる。`?debug=anchors` 単独でも同じ大きさにする)。
              grid: optimizeDebugAnchors.grid,
              fixed: optimizeDebugAnchors.fixed,
              load: optimizeDebugAnchors.load,
            }
          : null,
      hiddenBodyId: optimizeDebugHiddenBodyId,
    }
    target?.setOptimizeDebug(next)
  })

  /**
   * 結果を受けた。`state` が `'done'` かそれ以外かで分かれる(`docs/contracts/ui-optimize-integration.md`「最適化の配線」)。
   * `'done'` 以外は文書が変わらないので、そのことを通知に書く。`warning` のトーストは気づかせる役で、読み返す役は通知。
   */
  function handleOptimizeResult(result: OptimizeResultPayload): void {
    optimizeProgress = null
    optimizeFinishing = false
    optimizeNotice = optimizeNoticeFor(result) // 文の組み立ては `optimizeNotice.ts`
    if (result.state === 'done') {
      note(`最適化が終わった: ${result.name}`)
      // `?voxel=1`: 平滑化メッシュへ差し替えず、ボクセルのまま止める。結果は文書に入るメッシュボディなので
      // 表示だけ隠す。隠す相手の `body_id` は結果が届いてから分かるため、数十msだけ両方が見える(過渡として受け入れ)。
      if (debugFlags.voxel && result.body_id) optimizeDebugHiddenBodyId = result.body_id
    }
  }

  /** 情報を1行、`messages` に積む(画面には出さず、`window.__duocad.messages` で読めるだけ)。エラーは `fail()` を使う(Toast.svelte のdocstring)。 */
  function note(message: string): void {
    if (!message) return
    messages = [message, ...messages].slice(0, 4)
  }
  // ---------------------------------------------------------------- 操作の番号と応答待ち
  function nextOp(): number {
    opCounter += 1
    myClientOps.add(opCounter)
    return opCounter
  }

  /**
   * 番号を取って応答待ち(`pendingOp`)にし、verb を送る(`runCommand` の sketch / feature / query)。
   * ファイル操作は `files.run`(文書を変える verb のときだけ待つ)で、ここは通さない。
   */
  function sendTracked(...request: CommandRequest): void {
    const op = nextOp()
    pendingOp = op
    session.sendCommand(...[...request, op])
  }

  /** `sendTracked` と同じだが、文書の世代が `generation` のままのときだけサーバに実行させる。 */
  function sendTrackedFor(generation: number, ...request: CommandRequest): void {
    const op = nextOp()
    pendingOp = op
    session.sendCommandFor(generation, ...[...request, op])
  }

  /** 自分が出して待っている操作の応答なら待ちを解く(解いたら true)。 */
  function releasePending(clientOp: number | null): boolean {
    if (clientOp === null || clientOp !== pendingOp) return false
    pendingOp = null
    return true
  }

  // ---------------------------------------------------------------- コアからの状態
  /** 前の状態から、ボディの形(`shape_revision`)・顔ぶれが変わったか。粗さだけの配信(カメラ由来)では偽。 */
  function shapesChanged(previous: ServerState | null, next: ServerState): boolean {
    if (previous === null || previous.bodies.length !== next.bodies.length) return true
    const before = new Map(previous.bodies.map((body) => [body.body_id, body.shape_revision]))
    return next.bodies.some((body) => before.get(body.body_id) !== body.shape_revision)
  }

  function handleState(next: ServerState, changed: BodyGeometry[], applied: Applied | null): void {
    const previous = model
    model = next
    // 文書が替わったら(開く・新規・閉じる。別のタブの操作も含む)、前の文書のスケッチの戻り先と「前のモード」を捨てる。
    // 捨てないと、最適化モードから入ったスケッチのまま文書を切り替えたときに、新しい文書を最適化モードへ入れてしまう
    // (`seenMode` が前の文書の最適化モードのままだと `onModeChanged` が戻り先を書き直す)。
    if (previous !== null && previous.generation !== next.generation) {
      resumeMemory = 'idle'
      modeCrossedDocument = true
      viewport?.reapplyResolution() // サーバは文書の切り替えで見え方を捨てる
    }
    files.onState(next)
    // 待たせたクリックの状況(コマンド・ボディの版)が変わっていれば捨てる(古い版の連なりは届いても使わないので、
    // ここで捨てないと確定が待たされ続ける)。
    if (pendingChainPick?.()) pendingChainPick = null
    // 状態が1通届くたびに1つ増える番号(実機検査用の穴。`__duocad.stateEpoch`)。無いと
    // 「往復が終わっていない」と「もう変わらない」を外から区別できない。
    stateEpoch += 1

    // 差分更新: 版が変わったBodyだけを渡す(§2)。カメラ由来の配信(形の版 `shape_revision` が同じで粗さだけ変わった)では
    // サーバ投機実行の幽霊を残す: 投機実行の結果は粗さに依らず、投げ直すと大きな部品では1回1秒かかる(issue #169)。
    const shapesMoved = shapesChanged(previous, next)
    faceKinds.update(changed, next.bodies.map((body) => body.body_id))
    viewport?.update(
      changed.map((body) => ({ bodyId: body.body_id, geometry: body.geometry })),
      { keepPreview: !shapesMoved },
    )
    // 文書から消えたBodyはビューポートからも取り除く。
    viewport?.prune(next.bodies.map((body) => body.body_id))
    // ローカルのボディ幽霊は viewport.update が組み直す。サーバ計算分だけ再送する。
    if (changed.length > 0 && shapesMoved) preview.shapesChanged()

    drawHighlight()
    // スケッチも「コアが持ち、ここは描き直すだけ」。直後の `lookAtSketch` が平面の枠を要るので $effect ではなく同期に描く。
    drawSketches()
    // 閉じた(別のタブが閉じた・文書が消された場合も含む)。前の文書の最適化の表示・断面・測定を持ち越さない
    // (モードはサーバが作業空間ごと空に戻す)。
    if (wasDocumentOpen && !next.document_open) {
      resetOptimizeView()
      display.closeSection()
      measure.clear()
    }
    wasDocumentOpen = next.document_open

    // 作業空間(起動中のコマンド・モード)は画面が自分で持たず配信に従う(issue #153)。外(AI か別の画面)からの変更は
    // 札で知らせる: 自分の操作の応答(`client_op` が自分のもの)でなければ外からの変更。
    const own = applied !== null && applied.client_op !== null && myClientOps.has(applied.client_op)
    if (!own && previous !== null) noteWorkspaceChange(previous, next)
    if (applied && (applied.change === 'command' || applied.change === 'mode')) {
      releasePending(applied.client_op)
      return
    }
    // 選択の変更イベントはverbの適用ではない(`change: "selection"`。session.ts の `Applied`)。
    if (applied && applied.change === 'selection') {
      // この画面が出した選択変更だけを数える(`selfSelections`)。AIが書き換えた選択は即適用の引き金にならない。
      if (
        applied.client_op !== null &&
        myClientOps.has(applied.client_op) &&
        applied.client_op !== faceBoundaryOp &&
        applied.client_op > opsBeforeCommand
      ) {
        selfSelections += 1
      }
      settleSelectionOp(applied.client_op)
      // 鋭い辺の選択は成否を待つ入力欄が無いので、自分の応答が届いた時点で無起動へ戻す(選択は残す。`onCommandEnd`)。断られたら入力欄を残す。
      if (releasePending(applied.client_op) && activeVerb === SELECT_SHARP_EDGES.id) host?.commandSucceeded()
      return
    }
    if (applied && applied.change === 'visibility') {
      // 表示切り替えは `pendingOp` を立てないので、自分の操作かは `myClientOps` が持つ。
      releasePending(applied.client_op)
      // 集合 verb の起動時に表示へ戻したボディが全部戻ったら、既存の割り当てを並べる(`onCommandStart`)。
      const preset = pendingOptimizePreset
      if (preset !== null && applied.client_op !== null && preset.ops.delete(applied.client_op) && preset.ops.size === 0) {
        pendingOptimizePreset = null
        presetSelection(next.optimize[preset.role])
      }
      return
    }
    if (applied && applied.change === 'document') {
      // 開いた(`open_document`)か新規にした(`new_document`)。ファイル名を追い、一覧も取り直す。
      // 前の文書の最適化の表示を持ち越さない(段の添字は目盛りが文書ごとに違うので既定へ戻す)。
      resetOptimizeView()
      display.closeSection() // 断面はその場限り(文書が替わったら切らない状態へ)
      // 視点を合わせ直すのは open_document だけ(文書のスケールが不連続に変わるのは import_step と同じくここだけ。
      // 実測: 小さな部品→大きな板を保存して開き直すと前の視点のまま端が画面外に出た)。新規は空の文書で合わせる内容が無く、
      // 基準グリッドだけ縮める(`viewport.resetGrid` のヒステリシス許可)。
      if (applied.action === 'close') {
        note('文書を閉じた')
      } else if (applied.name !== null) {
        viewport?.frameAll()
      } else {
        viewport?.resetGrid()
      }
      if (applied.action !== 'close') {
        note(applied.name === null ? '新規の文書にした' : `開いた: ${applied.name}`)
      }
      releasePending(applied.client_op)
      files.refresh()
      if (own && applied.action === 'new') {
        const generation = next.generation
        void tick().then(() => {
          if (model?.generation !== generation) return
          const field = document.querySelector<HTMLInputElement>('#file-name-input')
          if (document.activeElement !== field && isTextEntry(document.activeElement)) return
          field?.focus()
          field?.select()
        })
      }
      return
    }
    if (applied) {
      // 共有の undo は AI の操作も戻すので、何が戻ったかを言う。MCP からの undo は `applied` が届かない(`Server._on_core_change`)。
      if (applied.verb === 'undo') inform(`取り消した: ${commandLabel(applied.undone)}`)
      if (applied.verb === 'redo') inform(`やり直した: ${commandLabel(applied.redone)}`)
      // 取り消したあとの新しい操作で、やり直せる分が消えた(自動保存でファイルからも消える)。
      if (applied.verb !== undefined && applied.discarded_redo !== undefined) {
        inform(`やり直し ${applied.discarded_redo} 件を捨てた`)
      }
      // 形が変わったボディの面・辺を指していた構えの引数は、サーバが外している(欄の指定は配信で消える)。
      const droppedArgs = applied.verb === undefined ? [] : (applied.dropped_args ?? [])
      if (droppedArgs.length > 0 && next.command !== null) {
        const verb = next.command.verb
        inform(`形が変わったので「${droppedArgs.map((name) => argLabel(verb, name)).join('」「')}」の指定を外した`)
      }
      // 作ったスケッチへはサーバが誰の操作でも入れる(`Session._settle_workspace`)。ここでは入らない。
      if (applied.verb === 'import_step') {
        // 読み込んだモデル全体が入る視点へ合わせ直す。文書のスケールが不連続に変わるのはインポートだけ
        // (実測: 対角約640mmのSTEPで端が画面外に出た)で、ふつうの編集で視点が跳ぶと妨げになるので他へ広げない。
        // ジオメトリはこの関数の先頭の `viewport?.update(changed...)` で届いている(`duocad/net/ws.py` の `_push`)。
        viewport?.frameAll()
        const count = applied.body_ids?.length ?? 0
        note(`STEPを読み込んだ(${count}部品)。そのまま面をクリックして押し出せる`)
      }
      if (applied.verb === 'import_svg') {
        const [width, height] = applied.size_mm
        const regions = applied.region_count === 0 ? '閉じた領域が無い' : `領域 ${applied.region_count} 個`
        const skipped = applied.skipped === '' ? '' : `。取り込めなかった: ${applied.skipped}`
        inform(`SVGを読み込んだ: ${width.toFixed(1)} × ${height.toFixed(1)} mm、図形 ${applied.entity_count} 個、${regions}${skipped}`)
        viewport?.frameSketchEntities(applied.sketch_id, applied.entity_ids)
      }
      if (applied.verb === 'thread') inform(`ねじを刻んだ: D${applied.diameter} P${applied.pitch}`)
      if (releasePending(applied.client_op)) {
        // CommandHostが出した確定が成功したと確認できたので、ここで初めて無起動へ戻す(`commit()` の時点では
        // 成否が分からず、先に戻すとOCCTのフィレット失敗時の打ち直しが壊れる)。`CATEGORY_OF` に無い verb
        // (`FilesPanel` が直接送るぶん)は素通りする: 別コマンドに入力中の CommandHost を外の操作の成功で畳まない。
        const category = CATEGORY_OF.get(applied.verb)
        if (category === 'sketch' || category === 'feature' || category === 'file') {
          host?.commandSucceeded()
        }
        // 荷重の2つは確定のたびに選択を空へ戻す(`OPTIMIZE_EMPTY_START_VERBS`)。上書き代入なので、
        // 残すと次の確定が前の面の大きさ・向きまで書き換える。起動時に空にするだけでは同じverbの連続使用が漏れる。
        if (OPTIMIZE_EMPTY_START_VERBS.has(applied.verb)) presetSelection([])
      }
    }
  }

  function handlePreview(payload: PreviewPayload): void {
    viewport?.showPreview(
      payload.bodies.map((body) => ({ bodyId: body.body_id, geometry: body.geometry })),
      payload.removed_bodies,
      payload.removal.map((part) => part.geometry),
    )
    const ghost = payload.sketch_ghost
    if (ghost !== null) {
      // 分裂は確定時にトーストで拒まれる形。入力中はトーストを出さず色だけで知らせる。
      viewport?.showSketchGhosts(ghost.sketch_id, ghost.entities, ghost.pieces === 1 ? 'normal' : 'warn')
    }
    previewing = payload.bodies.length > 0 || payload.removed_bodies.length > 0 || (ghost?.entities.length ?? 0) > 0
    host?.previewSucceeded()
    const current = previewAsked?.id === payload.preview_id && previewAsked.commands === commandRequests
    if (payload.suggestion !== null && faceChainCommand && current) widenToSuggestion(payload.suggestion)
  }

  function settleSelectionOp(clientOp: number | null): void {
    if (clientOp === null) return
    selectionOpsInFlight.delete(clientOp)
    if (clientOp === wideningOp) wideningOp = null
  }

  /**
   * 選んだ面では消せなかったので、サーバが見つけた消せる範囲まで選択を広げる(橙で見せ、確定は本人の Enter)。
   * 送った選び直しがまだ返っていない間の代案は、古い選択に対するものなので使わない。
   */
  function widenToSuggestion(suggestion: NonNullable<PreviewPayload['suggestion']>): void {
    if (selectionOpsInFlight.size > 0 || wideningOp !== null) return
    const wider = suggestedAdditions(suggestion, refsOfKind(currentItems(), 'face'), widenedDeletion)
    if (wider === null) return
    widenedDeletion = wider.key
    wideningOp = modifySelection(wider.add.map((index) => faceRef(suggestion.body_id, index)), [])
    note(`選んだ面だけでは消せなかったので、消せる範囲まで選択を広げた(${wider.add.length} 面を追加)。範囲を確かめて Enter で確定`)
  }

  function handleEdges(payload: EdgesPayload): void {
    edges = { ...edges, [payload.body_id]: payload }
  }

  function handleEdgeChains(payload: EdgeChainsPayload): void {
    if (!sameShape(payload.body_id, payload)) {
      if (pendingChainPick?.()) pendingChainPick = null
      return // 古い形の連なりは使わない(辺と同じ §7)
    }
    const known = edgeChains[payload.body_id]
    const chains = known?.shape_revision === payload.shape_revision ? [...known.chains, ...payload.chains] : payload.chains
    edgeChains[payload.body_id] = { shape_revision: payload.shape_revision, chains }
    viewport?.setEdgeChains(payload.body_id, payload.chains)
    if (pendingChainPick?.()) pendingChainPick = null
  }

  function handleFaceChains(payload: FaceChainsPayload): void {
    faceChains.remember(payload)
    if (pendingChainPick?.()) pendingChainPick = null
  }

  /** 辺の連なりを頼む(同じ形の同じ辺は2度頼まない。連なりは形にだけ依存する)。形の版の分からないボディは頼まない。 */
  function requestEdgeChains(bodyId: string, indices: number[]): void {
    const shape = model?.bodies.find((item) => item.body_id === bodyId)?.shape_revision
    if (shape === undefined) return
    const missing = indices.filter((index) => !edgeChainsAsked.has(`${bodyId}:${shape}:${index}`))
    if (missing.length === 0) return
    for (const index of missing) edgeChainsAsked.add(`${bodyId}:${shape}:${index}`)
    session.getEdgeChains(bodyId, missing)
  }

  function handleVertices(payload: VerticesPayload): void {
    vertices = { ...vertices, [payload.body_id]: payload }
  }

  // ---------------------------------------------------------------- 測定(verbではない)
  const measure = createMeasurement({
    selection: () => selection?.items ?? [],
    modeKind: () => mode.kind,
    viewport: () => viewport,
    fail,
  })

  const MESH_UNMEASURABLE = 'メッシュボディは測れない(頂点・辺・面を持たない)'

  /** 断られた測定で外す項目(`onCommandEnd` が読んで捨てる)。測れた側は残し、次の1つを指せば測り直せる。 */
  let measureRefused: SelectionRef[] | null = null

  function handleMeasure(payload: MeasurePayload): void {
    // 結果を先に入れる(`commandSucceeded()` が呼ぶ `onCommandEnd` が結果の有無で選択を残すかを決める)。
    measure.onResult(payload)
    if (releasePending(payload.client_op)) {
      // 添字は応答の `items`(コアが測った選択)の並び。画面の選択はまだ古い配信のことがあるので、項目から参照を作って外す
      // (選択に無い参照の除外はコアが空振りにする)。
      const refused = (payload.between_error_items ?? []).flatMap((at) => {
        const item = payload.items[at] as MeasureItem | undefined
        return item === undefined ? [] : [measureItemRef(item)]
      })
      measureRefused = refused.length > 0 ? refused : null
      // 測定は成否を待つ入力欄が無いので、返事が来た時点で無起動へ戻してよい
      host?.commandSucceeded()
    }
  }

  // ---------------------------------------------------------------- 干渉チェック(issue #186。verbではない)
  const interference = createInterference({
    send: (clearance, clientOp) => session.checkInterference(clearance, clientOp),
    cancel: () => session.cancelInterference(),
    nextOp,
    // サーバの `Session.interference_job` の `revision` と同じ作り。
    revision: () => (model === null ? null : `${model.generation}.${model.applied_count}.${model.log.length}`),
    generation: () => model?.generation ?? null,
    connected: () => status === 'open',
    modeKind: () => mode.kind,
    viewport: () => viewport,
    bodyName: (bodyId) => model?.bodies.find((body) => body.body_id === bodyId)?.name ?? null,
    selectBodies: selectInterferingBodies,
    fail,
  })

  /** 干渉の行の2つを選ぶ。隠したボディはコアが選択に入れない(1つでも混ぜると選択の変更ごと断られる)ので外して知らせる。 */
  function selectInterferingBodies(bodyIds: string[]): void {
    const hidden = bodyIds.filter((bodyId) => model?.bodies.find((body) => body.body_id === bodyId)?.visible !== true)
    if (hidden.length > 0) {
      const names = hidden.map((bodyId) => model?.bodies.find((body) => body.body_id === bodyId)?.name ?? bodyId)
      fail(`隠したボディは選べない: ${names.join('・')}`)
    }
    const shown = bodyIds.filter((bodyId) => !hidden.includes(bodyId))
    if (shown.length > 0) presetSelection(shown.map((bodyId) => bodyRef(bodyId)))
  }

  // ---------------------------------------------------------------- 選択情報(issue #140。verbではない)
  const selectionInfo = createSelectionInfo({
    selection: () => selection?.items ?? [],
    // 文書を変える操作(人・AI・undo/redo)は必ずこのどちらかを動かす。
    documentVersion: () => `${model?.applied_count ?? 0}/${model?.redo_count ?? 0}`,
    connected: () => status === 'open',
    request: (requestId) => session.inspectSelection(requestId),
  })
  // ---------------------------------------------------------------- スケッチの吸着先(ボディ由来。verbではない)
  const sketchGuides = createSketchGuideRequests({
    sketchId: () => sketchId,
    frame: (id) => sketches.find((item) => item.sketch_id === id)?.frame,
    shapes: () =>
      (model?.bodies ?? [])
        .filter((body) => body.visible && body.kind !== 'mesh')
        .map((body) => `${body.body_id}:${body.shape_revision}`),
    connected: () => status === 'open',
    request: (id, requestId) => session.getSketchGuides(id, requestId),
    show: (guides) => viewport?.setSketchGuides(guides),
  })
  const selectionInfoNames = {
    body: (bodyId: string) => model?.bodies.find((body) => body.body_id === bodyId)?.name ?? bodyId,
    sketch: (id: string) => sketches.find((item) => item.sketch_id === id)?.name ?? id,
    entity: (id: string, entityId: string) => {
      const position = sketches.find((item) => item.sketch_id === id)?.entities.findIndex((e) => e.entity_id === entityId)
      return position === undefined || position < 0 ? entityId : `#${position + 1}`
    },
  }

  // ---------------------------------------------------------------- 選択(コアを叩くだけ)
  const selection = $derived(model?.selection ?? null)
  /** 形状最適化の条件(第3のモード)。正はコア(`duocad/optimize.py`)。 */
  const optimize = $derived(model?.optimize ?? null)
  /**
   * 反復のverbが引数で取る図形のID。共有選択集合から導く。点で選んでも辺で選んでも図形1つを指す。
   * コア側では引数のまま(`duocad/catalog.py` の `pattern_rectangular` の note)。
   */
  const selectedEntities = $derived([
    ...new Set(
      refsOfKind(selection?.items ?? [], 'sketch_entity')
        // 編集中のスケッチのものだけ(反復verbは `sketch_id` と `entities` を別々に送るので、混ざると
        // 他スケッチの図形IDを渡す)。`enterSketch` が他の選択を外すのが本筋で、ここは二重の守り。
        .filter((item) => item.sketch === sketchId)
        .map((item) => item.entity),
    ),
  ])

  const selectedFaces = $derived(refsOfKind(selection?.items ?? [], 'face'))
  /** 選択中のボディ(形状最適化の保持/除外を決めているあいだだけ現れる)。 */
  const selectedBodies = $derived(refsOfKind(selection?.items ?? [], 'body'))
  /**
   * `move_body` の幽霊を出す対象のボディ。コアの `selection.require_bodies` の写し(面・辺・頂点・ボディの参照から
   * `body` を逆引きし、最初に現れた順で重複を畳む)。指し方を問わず動くボディを答える: 絞ると
   * 「面で指したら幽霊が出ないのに実行すると動く」になる。
   */
  const ghostBodyIds = $derived([
    ...new Set(
      (selection?.items ?? [])
        .filter((item): item is ShapeRef | BodyRef => 'body' in item)
        .map((item) => item.body),
    ),
  ])
  /** 選択中の辺(裏に回っても透かして強調する)。 */
  const selectedEdges = $derived(refsOfKind(selection?.items ?? [], 'edge'))

  /** 選択中の頂点(3Dにマーカーで出る)。 */
  const selectedVertices = $derived(refsOfKind(selection?.items ?? [], 'vertex'))

  /** 選択中の原点パーツ(原点ギズモを選択の色で描く)。 */
  const selectedDatums = $derived(refsOfKind(selection?.items ?? [], 'datum'))

  /**
   * 届いた辺・頂点が今の形のものか(サーバが応答に載せた形の版 `shape_revision` で見る)。版 `revision` は粗さ(カメラ)でも
   * 上がるので、版が違っても形が同じなら添字はそのまま使える。形が違う添字は別の辺・頂点を指す(§7)。
   */
  function sameShape(bodyId: string, payload: { shape_revision: number }): boolean {
    const body = model?.bodies.find((item) => item.body_id === bodyId)
    return body !== undefined && payload.shape_revision === body.shape_revision
  }

  /**
   * 取り寄せた辺・頂点(`edges` / `vertices`)のうち、今の形のもの(`sameShape`)だけを返す。
   * `requireVisible` は頂点の側だけ(隠れたボディの頂点はサーバが断る)。
   * `$effect` の中から呼ぶと `model` と手元の値の両方が依存に入る(`?.` で短絡する前に読む)。
   */
  function freshPayload<T extends { revision: number; shape_revision: number }>(
    cache: Record<string, T>,
    bodyId: string,
    options: { requireVisible?: boolean } = {},
  ): T | null {
    const body = model?.bodies.find((item) => item.body_id === bodyId)
    const known = cache[bodyId]
    if (!body || (options.requireVisible === true && !body.visible)) return null
    return known !== undefined && sameShape(bodyId, known) ? known : null
  }

  /** 同じ鍵(`${body}:${revision}`)で2度頼まない(`edgesAsked` / `verticesAsked`)。 */
  function requestOnce(asked: Set<string>, key: string, send: () => void): void {
    if (asked.has(key)) return
    asked.add(key)
    send()
  }

  /**
   * 起動中のコマンドが直接ピック(`PickArgSpec`)で指したもの(ブーリアンのターゲット・鏡映面・回転軸の辺・スケッチの軸線など)。
   * 選択には入らないので、配信された引数から引いて選択と一緒に光らせる。
   */
  const pickedRefs = $derived.by(() => {
    const verb = model?.command?.verb
    const specs = verb === undefined ? [] : (commandDefinition(verb)?.args ?? [])
    return Object.entries(model?.command?.args ?? {}).flatMap(([name, value]) => {
      const ref = pickedRefOf(value)
      const spec = specs.find((item) => item.name === name)
      const shown = ref === null ? null : completePickedRef(ref, spec?.kind === 'pick' ? spec.target : null)
      return shown === null ? [] : [shown]
    })
  })

  /**
   * 配信されたピックの参照を、強調が読む完全な形にする。コアは AI が省いて置いた形(`kind` の無い `{body, index}`、
   * `point` の無い `{sketch, entity}`)をそのまま配るので、種類は引数の `target` から補う。点を待つ引数で点を省いたら、
   * コアは種別の最初の点を使う(`duocad/verbs/move_sketch.py` の `_point_of`)ので、その点を光らせる。
   */
  function completePickedRef(ref: SelectionRef, target: PickTarget | null): SelectionRef | null {
    if ('datum' in ref) return ref
    if ('sketch' in ref) {
      if (!('entity' in ref)) return ref
      // 線分を待つ引数は、点が付いていてもコアは図形全体を使う(鏡映の軸・回転体の軸)。
      if (target === 'sketchEntity') return { ...ref, point: null }
      if (target !== 'sketchPoint') return { ...ref, point: ref.point ?? null }
      if (ref.point !== undefined && ref.point !== null) return ref
      const kind = sketches.find((item) => item.sketch_id === ref.sketch)?.entities.find((item) => item.entity_id === ref.entity)?.kind
      const first = kind === undefined ? undefined : entityPointKeys()[kind]?.[0]?.[0]
      return first === undefined ? null : { ...ref, point: first }
    }
    // `kind: null` もコアは省いたのと同じに読む。
    const kind = (ref as { kind?: string | null }).kind
    if (kind !== undefined && kind !== null) return ref
    if (target === 'face' || target === 'edge' || target === 'vertex') return { ...(ref as ShapeRef), kind: target }
    return target === 'body' ? bodyRef((ref as ShapeRef).body) : null
  }

  function drawHighlight(): void {
    const faces = [...selectedFaces, ...refsOfKind(pickedRefs, 'face')]
    const edgeRefs = [...selectedEdges, ...refsOfKind(pickedRefs, 'edge')]
    const vertexRefs = [...selectedVertices, ...refsOfKind(pickedRefs, 'vertex')]
    viewport?.highlight(faces.map((item) => ({ bodyId: item.body, faceIndex: item.index })))
    // 選択が勝つ: ボディが選ばれているあいだは保持/除外の役割色より優先(`viewport.applyFaceMaterials` が実体)。
    viewport?.highlightBodies([...selectedBodies, ...refsOfKind(pickedRefs, 'body')].map((item) => item.body))
    viewport?.highlightEdges(edgeRefs.map((item) => ({ bodyId: item.body, edgeIndex: item.index })))
    viewport?.highlightVertices(vertexRefs.map((item) => ({ bodyId: item.body, vertexIndex: item.index })))
    viewport?.highlightDatums([...selectedDatums, ...refsOfKind(pickedRefs, 'datum')].map((item) => item.datum))
  }

  // ---------------------------------------------------------------- D: 辺・頂点を取りに行く
  /** メッシュボディは辺も頂点も持たない(サーバが「mesh body」と断る)。空で渡して「届いている」扱いにする。 */
  const NO_EDGES = { revision: 0, deviation: 0, edges: [] }
  const NO_VERTICES = { revision: 0, vertices: [] }

  /**
   * カーソルの近く(または矩形選択の中)のボディの辺・頂点を頼む(`viewport.onPickDataWanted`)。見えているボディだけ
   * (写しが古く、サーバで既に隠れていた・無くなっていたものは `hidden` / `gone` で返る)。辺は版ごと(粗さがズームで変わる)、頂点は形の版ごとに頼む(座標は粗さで変わらない)。
   */
  function requestPickData(bodyIds: readonly string[]): void {
    for (const bodyId of bodyIds) {
      const body = model?.bodies.find((item) => item.body_id === bodyId)
      if (!body || !body.visible || body.kind === 'mesh') continue
      const key = `${bodyId}:${body.revision}`
      if (edges[bodyId]?.revision !== body.revision) {
        requestOnce(edgesAsked, key, () => session.getEdges(bodyId))
      }
      const knownVertices = vertices[bodyId]
      if (knownVertices === undefined || !sameShape(bodyId, knownVertices)) {
        requestOnce(verticesAsked, `${bodyId}:shape:${body.shape_revision}`, () => session.getVertices(bodyId))
      }
    }
  }

  /** 選択とピックの引数に入った辺・頂点のボディの分も頼む(強調して描くのに座標が要る。AI が選んだものはカーソルが近くにない)。 */
  $effect(() => {
    const picked = [...refsOfKind(pickedRefs, 'edge'), ...refsOfKind(pickedRefs, 'vertex')]
    requestPickData([...new Set([...selectedEdges, ...selectedVertices, ...picked].map((item) => item.body))])
  })

  /**
   * 届いた辺・頂点を画面へ渡す。今の形のもの(`sameShape`)だけ: 形が変わったボディは捨て、カーソルが近づけば
   * 頼み直す。辺を渡し直すと連なりも忘れるので、同じ版の連なりを覚えさせ直す。
   */
  $effect(() => {
    const bodies = model?.bodies ?? []
    const knownEdges = edges
    const knownVertices = vertices
    if (viewport === null) return
    for (const body of bodies) {
      const bodyId = body.body_id
      if (!body.visible) {
        viewport.setBodyEdges(bodyId, null)
        viewport.setBodyVertices(bodyId, null)
        continue
      }
      if (body.kind === 'mesh') {
        viewport.setBodyEdges(bodyId, NO_EDGES)
        viewport.setBodyVertices(bodyId, NO_VERTICES)
        continue
      }
      const edgesOfBody = knownEdges[bodyId]
      const usableEdges = edgesOfBody !== undefined && sameShape(bodyId, edgesOfBody) ? edgesOfBody : null
      viewport.setBodyEdges(bodyId, usableEdges)
      const verticesOfBody = knownVertices[bodyId]
      viewport.setBodyVertices(
        bodyId,
        verticesOfBody !== undefined && sameShape(bodyId, verticesOfBody) ? verticesOfBody : null,
      )
      const chains = edgeChains[bodyId]
      if (usableEdges !== null && chains?.shape_revision === usableEdges.shape_revision) viewport.setEdgeChains(bodyId, chains.chains)
    }
    drawHighlight()
  })

  /**
   * 基準3平面を指せるのはスケッチのコマンドを起動している間だけ。
   * スケッチモード中は、奥の基準平面を掴むと線が引けなくなるので出さない。
   */
  const wantsBasePlanes = $derived(sketchId === null && wantedPlane)

  $effect(() => {
    // 先に読んでから渡す。`viewport?.showBasePlanes(wantsBasePlanes)` と書くと、初回(`onMount` 前で
    // `viewport` が null)に `?.` が短絡して `wantsBasePlanes` を読まず、依存が空のまま二度と再実行されない
    // (実測で踏んだ。起動しても平面が指せない)。
    const on = wantsBasePlanes
    viewport?.showBasePlanes(on)
  })

  /** 選択の種類から画面で指す種類へ(ボディ参照は面のクリックを畳んで作る。`solidClickRef`)。 */
  const PICK_KINDS_OF: Record<SelectableKind, PickKind[]> = {
    face: ['face'],
    edge: ['edge'],
    vertex: ['vertex'],
    region: ['region'],
    sketch_entity: ['sketchPoint', 'sketchLine'],
    body: ['face'],
    datum: ['datumPoint', 'datumAxis', 'datumPlane'],
  }
  const PICK_TARGET_KINDS: Record<PickTarget, PickKind[]> = {
    face: ['face'],
    body: ['face'],
    edge: ['edge'],
    vertex: ['vertex'],
    sketchPoint: ['sketchPoint'],
    sketchEntity: ['sketchLine', 'sketchPoint'],
  }
  /**
   * 原点パーツも受けるピック引数(`PickArgSpec.datum`)が足す的: 頂点・スケッチの点には原点、辺・スケッチの線分には軸、
   * 面には平面(コアの `datum.point_of` / `line_of` / `plane_name_of`)。
   */
  const PICK_TARGET_DATUM_KINDS: Record<PickTarget, PickKind[]> = {
    face: ['datumPlane'],
    body: [],
    edge: ['datumAxis'],
    vertex: ['datumPoint'],
    sketchPoint: ['datumPoint'],
    sketchEntity: ['datumAxis'],
  }
  const EVERY_PICK_KIND: PickKind[] = [
    'face',
    'edge',
    'vertex',
    'region',
    'sketchPoint',
    'sketchLine',
    'datumPoint',
    'datumAxis',
    'datumPlane',
  ]
  /** 直接ピックで待っているものより細かい的(`pickKinds` が待っている間だけ外す)。 */
  const FINER_THAN: Record<PickTarget, PickKind[]> = {
    face: ['edge', 'vertex', 'sketchPoint', 'sketchLine', 'datumPoint', 'datumAxis'],
    body: ['edge', 'vertex', 'sketchPoint', 'sketchLine', 'datumPoint', 'datumAxis'],
    edge: ['vertex', 'sketchPoint', 'datumPoint'],
    vertex: [],
    sketchPoint: [],
    sketchEntity: ['sketchPoint', 'vertex', 'datumPoint'],
  }

  /**
   * スケッチモードの外で指せる種類(docs/DESIGN_DECISIONS.md「見えるものはすべてさわれる」)。コマンドを起動していなければ
   * 見えているもの全部、起動中はそのコマンドが受け付ける種類だけ(選択の引数と直接ピックの待ちの和)。スケッチを貼る先
   * 待ちは面・原点の平面・スケッチの領域と図形(そのスケッチの平面を指す)だけ(基準平面は `wantsBasePlanes`)。最適化モードで何も起動していなければ面だけ(保持・拘束を選ぶ場)。
   * スケッチモード中は見ない(編集中のスケッチの中身だけを指す。`viewport.setActiveSketch`)。
   */
  const pickKinds = $derived.by((): PickKind[] => {
    if (wantedPlane) return ['face', 'datumPlane', 'region', 'sketchLine', 'sketchPoint']
    // ローカルのコマンド(測定)は `model.command` に現れないが、受け付ける種類は `wantedKinds` で届く
    const commandActive =
      (model?.command ?? null) !== null || wantedKinds.length > 0 || wantedPick !== null || wantedVertices
    if (!commandActive) return mode.kind === 'optimize' ? ['face'] : EVERY_PICK_KIND
    const kinds = new Set<PickKind>()
    for (const kind of wantedKinds) {
      // ボディごとに効くコマンドは面を押せば足りる(`body` が面を足す)。辺・頂点を的に残すと、辺の際を押したときだけ辺が光る。
      if (wantedGrain.body && (kind === 'face' || kind === 'edge' || kind === 'vertex')) continue
      for (const pick of PICK_KINDS_OF[kind]) kinds.add(pick)
    }
    if (wantedPick !== null) for (const pick of PICK_TARGET_KINDS[wantedPick]) kinds.add(pick)
    if (wantedPick !== null && wantedPickDatum) for (const pick of PICK_TARGET_DATUM_KINDS[wantedPick]) kinds.add(pick)
    if (wantedVertices) kinds.add('vertex')
    // 直接ピックを待っている間は、待っているものより細かい的を外す: 細かい方が先に取られ(`resolveHit`)、鏡映面を
    // 狙った素のクリックが辺に、回転軸を狙ったクリックが辺の端の頂点に取られて対象の選択を置き換える
    for (const finer of wantedPick === null ? [] : FINER_THAN[wantedPick]) kinds.delete(finer)
    return [...kinds]
  })

  $effect(() => {
    const kinds = pickKinds
    viewport?.setPickKinds(kinds)
  })

  $effect(() => {
    const shapes = wantedShapes
    viewport?.setPickShapes(shapes)
  })

  $effect(() => {
    const handle = wantedHandle
    viewport?.setFeatureHandle(handle)
  })

  /**
   * 辺・頂点が届くのを待っている矩形選択(`onBoxSelect`)と、引いたときの視点。新しいクリック・矩形選択・コマンドの起動で
   * 捨てる(後の操作の結果を古い矩形が上書きしない)。集め直しは引いたときの視点で行う(画面の矩形は引いたときの視点のもの)。
   * 画面の寸法が変わっていたら捨てる。
   */
  let pendingBox = $state<{ event: BoxSelectEvent; view: ViewSnapshot | null } | null>(null)

  $effect(() => {
    const waiting = pendingBox
    if (waiting === null) return
    const ready = waiting.event.pendingBodies.every((bodyId) => {
      const body = model?.bodies.find((item) => item.body_id === bodyId)
      if (!body || !body.visible || body.kind === 'mesh') return true
      return freshPayload(edges, bodyId) !== null && freshPayload(vertices, bodyId) !== null
    })
    if (!ready) return
    pendingBox = null
    // 画面へ渡す側の `$effect` が先に走り終えてから集め直す(同じ配信で両方が走る順序は決まっていない)。
    // 集め直しで新たに足りないボディが出ても待たない(届かないボディで矩形選択が止まり続けないように)。
    setTimeout(() => {
      if (viewport === null || waiting.view === null || !viewport.fitsView(waiting.view)) return
      onBoxSelect({ ...viewport.collectInBoxAs(waiting.event.rect, waiting.view), pendingBodies: [], mode: waiting.event.mode })
    }, 0)
  })

  /**
   * 辺だけを食うコマンド(フィレット・面取り)の起動中か。辺は連なりで選ぶ(`viewport.groupEdgeChains`。
   * OCCTはこの2つを辺1本から連なり全体へ広げてかけるので、1本ずつだと光った所より広く丸まる)。
   */
  const edgeOnlyCommand = $derived(
    sketchId === null && wantedKinds.length > 0 && wantedKinds.every((kind) => kind === 'edge'),
  )

  $effect(() => {
    const on = edgeOnlyCommand
    viewport?.groupEdgeChains(on)
  })

  $effect(() => {
    const grain = hoverGrainOf(wantedGrain, wantedPick)
    viewport?.setHoverGrain(grain)
  })
  function modifySelection(add: SelectionRef[], remove: SelectionRef[]): number | null {
    if (add.length === 0 && remove.length === 0) return null
    const op = nextOp()
    selectionOpsInFlight.set(op, modifyEdit(add, remove))
    session.modifySelection(add, remove, op)
    return op
  }

  /**
   * 1つの参照を選択集合の編集へ翻訳する(面・辺・領域で同じ規則)。Shift / Ctrl=トグル、修飾なし=置き換え。
   * 除外専用の修飾キーは無い。置き換えは、1つだけ選んでいるものを再クリックしたら外す。
   * 置き換えのとき自分自身は remove に入れない: コアは remove を後に適用するので足したそばから外れる(`duocad/selection.py` の契約)。
   */
  function editSelection(ref: SelectionRef, mode: PickEvent['mode']): void {
    const current = currentItems()
    const already = current.some((item) => sameRef(item, ref))
    if (mode === 'toggle') {
      // 個数の上限がある引数(ねじ・測定)は、上限を超えるクリックを追加でなく置き換え(最古を外す)にする。
      const evicted = already ? [] : (host?.evictionsFor(ref, current) ?? [])
      if (evicted.length > 0) {
        modifySelection([ref], evicted)
        return
      }
      const op = nextOp()
      selectionOpsInFlight.set(op, toggleEdit(ref))
      session.toggleSelection([ref], op)
    } else if (already && current.length === 1) modifySelection([], [ref])
    else selectOnly(ref)
  }

  /**
   * ウィンドウ選択(左ドラッグ)を選択集合の編集へ翻訳する。修飾なし=囲んだものだけが選ばれている状態にする
   * (空の矩形は「全部外す」)。Shift / Ctrl=囲んだものを1つずつトグルする。
   * 1回の `modify_selection` にまとめる(参照ごとに送ると20個囲んで20往復になる)。
   * 突き合わせは `refKey` の `Set`(総当たりM×Nは、画面全体を囲む実測2835面のドラッグを大きな選択の上へ重ねたときだけ効く)。
   */
  /**
   * 当たった面を選択の参照へ翻訳する。メッシュボディだけはボディ参照へ畳む:
   * メッシュに指せる面は無い(`selection.modify_selection` が断る)が、ボディ単位なら選べる。
   */
  function pickedRef(bodyId: string, faceIndex: number): SelectionRef {
    if (meshBodyIds.has(bodyId)) return bodyRef(bodyId)
    return faceRef(bodyId, faceIndex)
  }

  /**
   * 素のクリック・矩形選択をトグルとして読むか(`onPick` と `onBoxSelect` で共有)。
   * 集合 verb は既存の割り当てが選択状態で現れる集合代入で、置き換えだと他の割り当てを全部外す。
   * 測定は対象がちょうど2つなので、2つ目のクリックが1つ目を消しては揃わない。立つのは起動中(`activeVerb`)だけ。
   */
  function toggleOnlyMode(mode: PickEvent['mode']): PickEvent['mode'] {
    return commandClickToggles() ? 'toggle' : mode
  }

  /**
   * コマンド起動中の素のクリックをトグルにするか。構えた verb はサーバの `state.command` が正(モードの作り直しで
   * `activeVerb` が null に戻った後も、構えが残っていればトグル)。`activeVerb` はローカルのコマンド(測定)の分。
   */
  function commandClickToggles(): boolean {
    return activeVerb !== null || (model?.command ?? null) !== null
  }

  /**
   * 当たった面を、起動中のコマンドの粒度の参照へ翻訳する(`grain.ts`)。ボディごとに効くコマンドの間はボディの参照:
   * 面のまま選ぶと、保持/除外ソリッドでは `require_selected_bodies` が面を無視して集合が黙って空になり、
   * 移動・ブーリアンなどでは光った面と効くボディが食い違う。
   */
  function solidClickRef(bodyId: string, faceIndex: number): SelectionRef {
    if (wantedGrain.body) return bodyRef(bodyId)
    return pickedRef(bodyId, faceIndex)
  }

  /** スケッチの図形の参照を、起動中のコマンドの粒度へ畳む(図形ごとに効くコマンドの間と、閉曲線は点を落とす)。 */
  function sketchClickRef(sketchId: string, entityId: string, point: string | null): SelectionRef {
    return foldRef(sketchEntityRef(sketchId, entityId, point), wantedGrain, entityKindOf)
  }

  function entityKindOf(sketchId: string, entityId: string): string | undefined {
    const sketch = sketches.find((item) => item.sketch_id === sketchId)
    return sketch?.entities.find((item) => item.entity_id === entityId)?.kind
  }

  /** 矩形選択のまとまりを粒度へ畳み、同じ持ち主に畳まれたまとまりを1つにする(同じボディの面と辺を囲んでも1つ)。 */
  function foldUnits(units: SelectionRef[][]): SelectionRef[][] {
    const seen = new Set<string>()
    return units
      .map((unit) => foldRefs(unit, wantedGrain, entityKindOf))
      .filter((unit) => {
        const key = unit.map(refKey).join('|')
        if (seen.has(key)) return false
        seen.add(key)
        return true
      })
  }

  function onBoxSelect(event: BoxSelectEvent): void {
    // 辺・頂点がまだ届いていないボディが矩形に掛かっていたら、届いてから同じ矩形で集め直す(`pendingBox`)
    if (event.pendingBodies.length > 0) {
      pendingBox = { event, view: viewport?.viewSnapshot() ?? null }
      return
    }
    pendingBox = null
    if (activeVerb === MEASURE.id && event.faces.some((item) => meshBodyIds.has(item.bodyId))) {
      fail(MESH_UNMEASURABLE)
      onBoxSelect({ ...event, faces: event.faces.filter((item) => !meshBodyIds.has(item.bodyId)) })
      return
    }
    const mode = toggleOnlyMode(event.mode)
    // 辺は連なりごとのまとまり(連なりの辺を2本囲んでも1つ)。トグルはまとまり単位(`toggleUnits`)。
    // 連なりの分からない辺があれば、届くまで選択ごと待たせる(1本だけ入れると連なりが割れる)。
    const unknown = event.edges.filter((item) => edgeChainRefs(item.bodyId, item.edgeIndex) === null)
    if (unknown.length > 0) {
      deferUntilChains(unknown, () => onBoxSelect(event))
      return
    }
    const chainUnits = new Map<string, SelectionRef[]>()
    for (const item of event.edges) {
      const unit = edgeChainRefs(item.bodyId, item.edgeIndex) ?? [edgeRef(item.bodyId, item.edgeIndex)]
      chainUnits.set(refKey(unit[0]), unit)
    }
    const units: SelectionRef[][] = foldUnits([
      ...event.faces.map((item) => [solidClickRef(item.bodyId, item.faceIndex)]),
      ...chainUnits.values(),
      ...event.vertices.map((item) => [vertexRef(item.bodyId, item.vertexIndex)]),
      ...event.regions.map((item) => [regionRef(item.sketchId, item.index)]),
      ...event.sketchEntities
        .map((item) => sketchEntityRef(item.sketchId, item.entityId, item.point))
        .filter((ref) => boxTakes(ref, wantedGrain, entityKindOf))
        .map((ref) => [ref]),
    ])
    const picked = units.flat()
    const current = currentItems()
    const currentKeys = new Set(current.map(refKey))
    if (mode === 'toggle') {
      const { add, remove } = toggleUnits(units, currentKeys)
      modifySelection(add, remove)
      return
    }
    if (picked.length === 0) {
      if (current.length > 0) clearSelection()
      return
    }
    const pickedKeys = new Set(picked.map(refKey))
    modifySelection(
      picked,
      current.filter((item) => !pickedKeys.has(refKey(item))),
    )
  }

  /**
   * その参照だけが選ばれている状態にする(常に置き換え。再クリックで外さない)。
   * `editSelection` と違いトグルの判定を通らない: スケッチを貼る先として面を指す経路が直接呼ぶ。
   * 選択済みの面の再クリックで解除に落ちると、直後の `sketch_create` が「面が選ばれていない」で失敗する。
   */
  function selectOnly(ref: SelectionRef): void {
    const current = currentItems()
    modifySelection([ref], current.filter((item) => !sameRef(item, ref)))
  }

  /**
   * 選択を粒度の持ち主へ畳む。粒度は `CommandHost` の知らせ(`wantedGrain`)を待たずに引数で受ける: 起動の瞬間は
   * まだ前のコマンドの粒度が残っている。
   */
  function foldSelection(grain: SelectionGrain): void {
    const current = currentItems()
    const folded = foldRefs(current, grain, entityKindOf)
    if (folded.length === current.length && folded.every((ref, index) => sameRef(ref, current[index]))) return
    presetSelection(folded)
  }

  /** `selectOnly` の複数版 —— 選択集合を `refs` そのものに置き換える。 */
  function presetSelection(refs: SelectionRef[]): void {
    const current = currentItems()
    // `onBoxSelect` と同じ理由で `Set` 引き(保持/除外ソリッドは数百件になりうる)。
    const refKeys = new Set(refs.map(refKey))
    modifySelection(
      refs,
      current.filter((item) => !refKeys.has(refKey(item))),
    )
  }

  /**
   * コマンドが起動した(`CommandHost.start`)。
   * 集合代入の3つは、起動した役割の既存の割り当て(`state.optimize` の該当配列。`duocad/optimize.py` の契約で
   * そのまま `modifySelection` へ渡せる)を選択状態にして見せる。荷重の2つは空にする(`OPTIMIZE_EMPTY_START_VERBS`)。
   * それ以外は、起動前に選んであったもの(AI が選んだ面も)をそのコマンドの粒度へ畳む(`foldSelection`)。
   */
  function onCommandStart(verb: string): void {
    opsBeforeCommand = opCounter
    measure.clear() // 次の操作に入ったら、前の測定の札は用済み
    pendingOptimizePreset = null
    // 別のverbへ直接移ったら前のverbの終わりとして選択を空にする(`onCommandEnd`)。同じverbの押し直しは終わりではない。
    // `model === null` の早期returnより前に置く(起動そのものは文書が無くても起きる)。
    const switched = activeVerb !== null && activeVerb !== verb
    activeVerb = verb === DEFAULT_SKETCH_COMMAND_ID ? null : verb
    if (model === null) return
    // 荷重の2つは空から始める。「何もしない」ではなく「空を代入する」でなければ前のverbの選択が残る。
    if (OPTIMIZE_EMPTY_START_VERBS.has(verb)) {
      presetSelection([])
      return
    }
    const role = OPTIMIZE_PRESET_ROLE[verb]
    if (role === undefined) {
      // 集合代入の3つは下の `presetSelection` が置き換えるので、ここへ来るのはそれ以外だけ。
      if (switched) clearSelectionIfAny()
      else foldSelection(GRAIN_OF.get(verb) ?? NO_GRAIN)
      return
    }
    // 非表示のボディに付いた割り当ては選択に並ばない(`state.optimize` の配列は指せるものだけ)。集合 verb は
    // 集合全体を置き換えるので、並ばなかった割り当ては確定で黙って消える。先にそのボディを表示へ戻して並べる。
    const hidden = [
      ...new Set(
        model.optimize.stale.filter((item) => item.role === role && item.code === 'hidden').map((item) => item.body),
      ),
    ]
    if (hidden.length === 0) {
      presetSelection(model.optimize[role])
      return
    }
    const ops = new Set<number>()
    for (const bodyId of hidden) {
      const op = nextOp()
      ops.add(op)
      session.setVisible(bodyId, true, op)
    }
    pendingOptimizePreset = { role, ops }
    note(`非表示だった${OPTIMIZE_ROLE_LABEL[role]}のボディ ${hidden.length} 個を表示した(割り当てを選択に並べるため)`)
  }

  /** 選択が空だと言い切れないときだけ全解除を送る(サーバが決める変更が返っていない間は、空に見えても送る)。 */
  function clearSelectionIfAny(): void {
    const unknown = [...selectionOpsInFlight.values()].includes(null)
    if (unknown || currentItems().length > 0) clearSelection()
  }

  // ---------------------------------------------------------------- 作業空間(起動中のコマンド・モード。issue #153)
  // 画面は起動中の verb と引数を自分で持たず、サーバへ送って配信された `state.command` に従う(`CommandHost.svelte`)。
  // 応答待ち(`pendingOp`)にはしない: 文書もビューポートも変わらない。
  function beginCommand(verb: string, args: Record<string, unknown>): void {
    pendingChainPick = null // 前のコマンドで待たせたクリックを次のコマンドへ持ち越さない
    pendingBox = null
    commandRequests += 1
    session.beginCommand(verb, args, nextOp())
  }

  function setCommandArgs(args: Record<string, unknown>): void {
    session.setCommandArgs(args, nextOp())
  }

  function endCommand(): void {
    // 中断を送った時点で捨てる(連なりの応答は中断の配信より先に届くので、届いてからでは起動中に見える)。
    pendingChainPick = null
    pendingBox = null
    commandRequests += 1
    session.endCommand(nextOp())
  }

  /** 全モードのコマンド定義から verb の定義を引く。 */
  function commandDefinition(verb: string) {
    return [...SOLID_COMMANDS, ...SKETCH_PENDING_COMMANDS, ...SKETCH_MODE_COMMANDS, ...OPTIMIZE_MODE_COMMANDS].find(
      (command) => command.id === verb,
    )
  }

  /** 全モードのコマンド定義から表示名を引く(無ければ verb 名のまま)。 */
  function commandLabel(verb: string): string {
    return commandDefinition(verb)?.label ?? verb
  }

  function argLabel(verb: string, name: string): string {
    return commandDefinition(verb)?.args.find((spec) => spec.name === name)?.label ?? name
  }

  /** 外(AI か別の画面)が作業空間を変えたら1行で知らせる。自分の操作の応答では呼ばない(`handleState`)。 */
  function noteWorkspaceChange(before: ServerState, after: ServerState): void {
    const was = before.command
    const now = after.command
    if (was === null && now !== null) {
      note(`外から「${commandLabel(now.verb)}」が起動された(AI か別の画面)`)
    } else if (was !== null && now === null) {
      // 別の verb の適用(スケッチを作る等)でも畳まれる。外からの変更は `applied` が届かないので、増えたログで見る。
      note(
        appendedEntries(before.log, after.log).some((entry) => entry.verb === was.verb)
          ? `外から「${commandLabel(was.verb)}」が確定された(AI か別の画面)`
          : `外から「${commandLabel(was.verb)}」が畳まれた(AI か別の画面)`,
      )
    } else if (was !== null && now !== null) {
      if (was.verb !== now.verb) {
        note(`外から「${commandLabel(now.verb)}」に切り替えられた(AI か別の画面)`)
      } else {
        const message = sharedArgsChangeNote(was.args, now.args, commandLabel(now.verb), (name) => argLabel(now.verb, name))
        if (message !== null) note(message)
      }
    }
    if (JSON.stringify(before.mode) !== JSON.stringify(after.mode)) {
      const target = after.mode
      note(
        target.kind === 'sketch'
          ? `外からスケッチ ${sketches.find((item) => item.sketch_id === target.sketch_id)?.name ?? target.sketch_id} の編集に移った`
          : target.kind === 'optimize'
            ? '外から形状最適化モードに移った'
            : '外から通常モードに戻った',
      )
    }
  }

  function clearSelection(): void {
    const op = nextOp()
    selectionOpsInFlight.set(op, clearEdit)
    session.clearSelection(op)
  }

  /**
   * 選択集合の差分を組むときに読む今の選択: 配信済みの選択に、送って返っていない変更を送った順に重ねたもの(`expectedItems`)。
   * サーバは1接続の要求を順に処理するので、いま送る要求が届く時点の選択はこれになる。
   * 配信済みの `selection` だけを読むと、返る前の次の操作が古い選択に対して差分を組む: Esc直後に唯一選ばれていた要素を
   * クリックすると解除と判定されて選ばれず、上限つきの引数(ねじ・測定)への連続クリックは同じ最古を外す要求が重なって上限を超える。
   * 見込みが外れるのは、ほかの画面・AI が同時に選択を変えたとき、送った変更が断られたとき、サーバが決める変更
   * (確定・取り消しでの全解除、`selectFaceBoundaries`)が返っていないとき。外れても上限の超過は `overflowNote` が確定を止める。
   * 表示(ハイライト・件数)は配信どおりの `selection` を使う。
   */
  function currentItems(): SelectionRef[] {
    return expectedItems(selection?.items ?? [], selectionOpsInFlight.values())
  }

  /**
   * コマンドが終わった(`CommandHost.onEnd`: Esc・中断ボタン・確定成功)。選択を全解除する。
   * 形を変えるverbの確定ではコアが先に空にしているので効くのは中断と、形を変えない確定(集合代入・測定の失敗等)。
   * 測定の成功だけは残す(読み札と3Dの線は測った選択が変わるまで残る。`measurement.svelte.ts`)。
   * 測定が断られたら、測れない項目だけを外す(`measureRefused`)。
   * `activeVerb === null` は、`onModeChanged` が先に起動を畳んだ後に遅れて届いた通知で、選択に触らない。
   */
  function onCommandEnd(verb: string, staged: boolean): void {
    if (activeVerb === null) return
    activeVerb = null
    widenedDeletion = null
    wideningOp = null
    faceChains.forgetPicks()
    if (verb === MEASURE.id) {
      const refused = measureRefused
      measureRefused = null
      if (measure.current !== null) return
      if (refused !== null) {
        modifySelection([], refused)
        return
      }
    }
    // 干渉チェックは選択が対象を決める。走らせた後も選択を残す(続けて隙間を変えて再検査できる)。
    if (verb === INTERFERENCE.id) return
    // 鋭い辺の選択は結果が選択そのもの。終えても残す(続けてフィレット・面取りへ渡す)。
    if (verb === SELECT_SHARP_EDGES.id) return
    if (staged) clearSelectionAsOfCommandEnd()
    else clearSelectionIfAny()
  }

  /**
   * 構えた verb の終わりが配信で届いたときの全解除: 終わった時点の選択(いま配信済みの選択)を外し、その後に送った変更は残す。
   * 返っていない変更は、どれも終わりより後にサーバで効く(応答は送った順に届くので、終わりより前の分は届き終えている)。
   * `clear_selection` をいま送ると、終わりの要求の後に押した分(Esc の直後のクリック)まで外れる。
   */
  function clearSelectionAsOfCommandEnd(): void {
    const kept = expectedItems([], selectionOpsInFlight.values())
    if (kept.length === 0) {
      clearSelectionIfAny()
      return
    }
    const { add, remove } = selectionDiff(currentItems(), kept)
    modifySelection(add, remove)
  }

  /**
   * `CommandHost` の `onWants`。無起動の `command.args` は常に `[]` なので、`kinds` が空 =
   * 中断/確定成功/モード切替のどれかで降りた、とみなして集合 verb の並べ直し待ちを捨てる。
   */
  function onWantsKinds(kinds: SelectableKind[]): void {
    wantedKinds = kinds
    if (kinds.length === 0) pendingOptimizePreset = null
  }

  /**
   * 辺だけを食うコマンドの起動中に選択に面があれば、外してその外周の辺を連なりで入れる(辺は残す。面は指せなくなるので
   * 外す手が無い)。コアが1回の選択の変更で行う(`Session.select_face_boundaries`)。起動の瞬間ではなく状態で決めるのは、
   * 送った要求が切断で失われても繋ぎ直した時点でもう一度送るため(残った面は確定で黙って無視され、外周が丸まらない)。
   * 失敗したら選択も接続も変わらないので送り直さない(断りはトーストに出る)。
   */
  $effect(() => {
    if (!edgeOnlyCommand || status !== 'open' || selectedFaces.length === 0) return
    untrack(() => {
      if (faceBoundaryOp !== null && selectionOpsInFlight.has(faceBoundaryOp)) return
      faceBoundaryOp = nextOp()
      selectionOpsInFlight.set(faceBoundaryOp, null)
      session.selectFaceBoundaries(faceBoundaryOp)
    })
  })

  /** 辺の参照を、連なり(`viewport.edgeChain`)の全部の参照へ広げる。連なりがまだ届いていなければ null。 */
  function edgeChainRefs(bodyId: string, edgeIndex: number): SelectionRef[] | null {
    if (viewport === null) return [edgeRef(bodyId, edgeIndex)]
    const indices = viewport.edgeChain({ bodyId, edgeIndex })
    return indices === null ? null : indices.map((index) => edgeRef(bodyId, index))
  }

  /**
   * 連なりの分からない辺を指したクリック・矩形選択を、連なりが届くまで待たせる。待たせるのは最後の1件だけ。
   * 届いたとき、指した時点の状況(辺の連なりの単位で扱うコマンドの起動中・そのボディの形の版)が
   * 変わっていれば捨てる(別の形の同じ添字の辺や、隠して画面から消えた辺を選ばない。形の版は可視性でも上がる。
   * 粗さだけの版(カメラ由来)では捨てない: 添字は変わらない)。
   */
  function deferUntilChains(items: Array<{ bodyId: string; edgeIndex: number }>, run: () => void): void {
    const revisionOf = (bodyId: string) => model?.bodies.find((body) => body.body_id === bodyId)?.shape_revision
    const pickedAt = new Map(items.map((item) => [item.bodyId, revisionOf(item.bodyId)]))
    pendingChainPick = () => {
      if (!edgeOnlyCommand) return true
      for (const [bodyId, revision] of pickedAt) {
        if (revisionOf(bodyId) !== revision) return true
      }
      if (items.some((item) => edgeChainRefs(item.bodyId, item.edgeIndex) === null)) return false
      run()
      return true
    }
    for (const bodyId of new Set(items.map((item) => item.bodyId))) {
      requestEdgeChains(bodyId, items.filter((item) => item.bodyId === bodyId).map((item) => item.edgeIndex))
    }
  }

  /**
   * 起動した瞬間に選ばれていた辺を連なりへ広げる(辺を1本選んでからフィレット・面取りを押す順でも、光った所と実際にかかる範囲が
   * 揃う)。広げるのは起動の1回だけ: `edgeOnlyCommand` 以外を追跡しないので、起動後のクリックや外した辺は広げ直さない。
   */
  $effect(() => {
    if (!edgeOnlyCommand) return
    untrack(() => {
      const edges = refsOfKind(currentItems(), 'edge').map((ref) => ({ bodyId: ref.body, edgeIndex: ref.index }))
      if (edges.length === 0) return
      const widen = () => {
        const current = new Set(currentItems().map(refKey))
        const add = edges.flatMap((edge) => edgeChainRefs(edge.bodyId, edge.edgeIndex) ?? []).filter((ref) => !current.has(refKey(ref)))
        modifySelection(add, [])
      }
      if (edges.every((edge) => edgeChainRefs(edge.bodyId, edge.edgeIndex) !== null)) widen()
      else deferUntilChains(edges, widen)
    })
  })

  /**
   * 「面の削除」の起動中か。丸めの面は、つながった丸め全体を1つの単位として選ぶ(`faceChains`)。確定の前に、どこまで消えるかが
   * 選択の強調で見える(本人の決定 2026-10-23。docs/FACE_EDIT.md カード b)。
   */
  const faceChainCommand = $derived(sketchId === null && model?.command?.verb === 'delete_faces')

  /** 面の参照を、丸めの連なりの全部の参照へ広げる。連なりがまだ届いていなければ null。 */
  function faceChainRefs(bodyId: string, faceIndex: number): SelectionRef[] | null {
    const chain = faceChains.chainOf(bodyId, faceIndex)
    return chain === null ? null : chain.map((index) => faceRef(bodyId, index))
  }

  /** 起点 `faceIndex` の連なりを外すときに残す面(選択に残るほかの起点の継ぎ面。`FaceChains.sharedWith`)の参照の鍵。 */
  function sharedFaceKeys(bodyId: string, faceIndex: number): Set<string> {
    const selected = refsOfKind(currentItems(), 'face').filter((ref) => ref.body === bodyId).map((ref) => ref.index)
    return new Set([...faceChains.sharedWith(bodyId, faceIndex, selected)].map((index) => refKey(faceRef(bodyId, index))))
  }

  /** 連なりの分からない面を指したクリックを、連なりが届くまで待たせる(`deferUntilChains` の面版。捨てる条件も同じ)。 */
  function deferUntilFaceChains(faces: Array<{ bodyId: string; faceIndex: number }>, run: () => void): void {
    const revisionOf = (bodyId: string) => model?.bodies.find((body) => body.body_id === bodyId)?.shape_revision
    const pickedAt = new Map(faces.map((face) => [face.bodyId, revisionOf(face.bodyId)]))
    pendingChainPick = () => {
      if (!faceChainCommand) return true
      for (const [bodyId, revision] of pickedAt) {
        if (revisionOf(bodyId) !== revision) return true
      }
      if (faces.some((face) => faceChainRefs(face.bodyId, face.faceIndex) === null)) return false
      run()
      return true
    }
    for (const bodyId of new Set(faces.map((face) => face.bodyId))) {
      faceChains.request(bodyId, faces.filter((face) => face.bodyId === bodyId).map((face) => face.faceIndex))
    }
  }

  /** 起動した時点で選ばれていた面も連なりへ広げる(面を選んでから「面の削除」を押す順でも、どこまで消えるかが見える)。 */
  $effect(() => {
    if (!faceChainCommand) return
    untrack(() => {
      const faces = refsOfKind(currentItems(), 'face').map((ref) => ({ bodyId: ref.body, faceIndex: ref.index }))
      if (faces.length === 0) return
      const widen = () => {
        const current = new Set(currentItems().map(refKey))
        const add = faces.flatMap((face) => faceChainRefs(face.bodyId, face.faceIndex) ?? []).filter((ref) => !current.has(refKey(ref)))
        for (const face of faces) faceChains.picked(face.bodyId, face.faceIndex, true)
        modifySelection(add, [])
      }
      if (faces.every((face) => faceChainRefs(face.bodyId, face.faceIndex) !== null)) widen()
      else deferUntilFaceChains(faces, widen)
    })
  })

  /**
   * 参照のまとまり(連なり、または参照1つ)ごとにトグルする。全部入っていれば全部外し、そうでなければ欠けている分を足す
   * (1本ずつトグルすると、一部だけ入っていた連なりが入れ替わるだけになる)。
   */
  function toggleUnits(units: SelectionRef[][], currentKeys: Set<string>): { add: SelectionRef[]; remove: SelectionRef[] } {
    const add: SelectionRef[] = []
    const remove: SelectionRef[] = []
    for (const unit of units) {
      if (unit.every((ref) => currentKeys.has(refKey(ref)))) remove.push(...unit)
      else add.push(...unit.filter((ref) => !currentKeys.has(refKey(ref))))
    }
    return { add, remove }
  }

  /** 連なり(辺、または丸めの面)を1つの単位として選択を編集する(`editSelection` の連なり版。トグルは `toggleUnits`)。 */
  function editChain(refs: SelectionRef[], mode: PickEvent['mode'], keep: Set<string> = new Set()): void {
    if (refs.length === 1) {
      editSelection(refs[0], mode)
      return
    }
    const current = currentItems()
    const currentKeys = new Set(current.map(refKey))
    const allIn = refs.every((ref) => currentKeys.has(refKey(ref)))
    if (mode === 'toggle') {
      const { add, remove } = toggleUnits([refs], currentKeys)
      modifySelection(add, remove.filter((ref) => !keep.has(refKey(ref))))
      return
    }
    if (allIn && current.length === refs.length) {
      modifySelection([], refs)
      return
    }
    const keys = new Set(refs.map(refKey))
    modifySelection(refs, current.filter((item) => !keys.has(refKey(item))))
  }

  /** ピックを選択集合の編集へ翻訳する。ここが作るのは「何を足して何を引くか」だけで、結果はコアから返ってくる。 */
  function onPick(event: PickEvent): void {
    pendingBox = null // 待たせた矩形選択が、後のクリックの結果を上書きしない
    if (sketchId !== null) {
      onSketchPick(event)
      return
    }
    const current = currentItems()
    // スケッチを貼る先を待っているとき。基準平面はその場で決まり、面は「選択を置き換えたうえで `'face'` を入れる」。
    // 送るのは選択が確定して配信されてからで、その待ち受けは `CommandHost` が持つ。
    if (host?.wantsPlane()) {
      if (event.plane !== null) {
        host.setBasePlane(event.plane)
        return
      }
      if (event.datum !== null && datumKind(event.datum) === 'plane') {
        host.setBasePlane(event.datum as BasePlaneName)
        return
      }
      if (event.hit !== null) {
        // メッシュボディには貼れない(平面が取れない。`sketch.resolve_plane` が断る)。
        // ボディ参照へ畳んでも `sketch_create` は面を要求するので、畳まずに理由を出す。
        if (meshBodyIds.has(event.hit.bodyId)) {
          fail('メッシュボディにはスケッチを貼れない(平面が取れない)。基準平面かほかのソリッドの面を指す')
          return
        }
        host.useSelectionAsPlane('face')
        selectOnly(faceRef(event.hit.bodyId, event.hit.faceIndex))
        return
      }
      // スケッチの領域・図形はそのスケッチの平面を指す(コアの `sketch.plane_from_selection` がスケッチへ畳む)。
      const sketchTarget =
        event.sketchEntity !== null
          ? sketchEntityRef(event.sketchEntity.sketchId, event.sketchEntity.entityId, event.sketchEntity.point)
          : event.region !== null
            ? regionRef(event.region.sketchId, event.region.index)
            : null
      if (sketchTarget !== null) {
        host.useSelectionAsPlane('sketch')
        selectOnly(sketchTarget)
        return
      }
      // 何も無い所をクリックしたら、通常どおり選択解除だけして待ち続ける(下へ落とす)
    }
    // コマンドが辺・頂点を直接待っているとき(回転軸・回転中心)。下の辺・頂点の分岐より前に置く: 後だと
    // 指した辺が共有選択へ入り、コアの `require_bodies` が軸に使った部品まで動かす対象に数える。
    // 待っているものが当たらなかったクリックは素通りさせる(対象の選び直し・解除ができる)。
    // 修飾キー付きは行かない: 待っている間も対象を足す・外す手が要る(素のクリックだけを食う)。
    if (host !== null && event.mode === 'replace') {
      const wants = host.wantsPick()
      if (wants === 'edge' && event.edge !== null) {
        host.setPick(edgeRef(event.edge.bodyId, event.edge.edgeIndex))
        return
      }
      if (wants === 'vertex' && event.vertex !== null) {
        host.setPick(vertexRef(event.vertex.bodyId, event.vertex.vertexIndex))
        return
      }
      if (wants === 'face' && event.hit !== null) {
        host.setPick(faceRef(event.hit.bodyId, event.hit.faceIndex))
        return
      }
      if (wants === 'body' && event.hit !== null) {
        host.setPick(bodyRef(event.hit.bodyId))
        return
      }
      if (event.datum !== null && pickTakesDatum(wants, event.datum)) {
        host.setPick(datumRef(event.datum))
        return
      }
      // スケッチの点・図形を待つ通常モードのコマンド(ロフトの収束点)。読み方はスケッチモードの `onSketchPick` と同じ:
      // 点は当たった点をそのまま、図形は点を落として図形1つに畳む。
      const sketchHit = event.sketchEntity
      if (wants === 'sketchPoint' && sketchHit !== null && sketchHit.point !== null) {
        host.setPick(sketchEntityRef(sketchHit.sketchId, sketchHit.entityId, sketchHit.point))
        return
      }
      if (wants === 'sketchEntity' && sketchHit !== null) {
        host.setPick(sketchEntityRef(sketchHit.sketchId, sketchHit.entityId, null))
        return
      }
    }
    // メッシュボディは測れない(面も辺も頂点も持たず、ボディ参照へ畳むとコアの選択に数の外の項目が入る)。矩形選択も同じ(`onBoxSelect`)。
    if (activeVerb === MEASURE.id && event.hit !== null && meshBodyIds.has(event.hit.bodyId)) {
      fail(MESH_UNMEASURABLE)
      return
    }
    // 素クリックのトグル(`toggleOnlyMode`)はどの種類にも効かせる(測定は辺・頂点でも測る)。
    // 来るのは今指せる種類(`pickKinds`)だけ: コマンドの起動中はそのコマンドが受け付けるものに絞られている。
    const pickMode: PickEvent['mode'] = toggleOnlyMode(event.mode)
    if (editSolidEdgeOrVertex(event, pickMode)) return
    if (event.datum !== null) {
      editSelection(datumRef(event.datum), pickMode)
      return
    }
    // スケッチの図形(点・線)。通常モードでは見えている全スケッチの図形が来る(スケッチモードは `onSketchPick`)。
    if (event.sketchEntity !== null) {
      const hit = event.sketchEntity
      editSelection(sketchClickRef(hit.sketchId, hit.entityId, hit.point), pickMode)
      return
    }
    if (event.region !== null) {
      editSelection(regionRef(event.region.sketchId, event.region.index), pickMode)
      return
    }
    if (event.hit === null) {
      // 何もない所を素でクリック = 選択解除(修飾キー付きは空振りにする)。
      // コマンド起動中は選択を変えない(外したいものは足すのと同じクリックで外す)。
      if (commandClickToggles()) return
      if (event.mode === 'replace' && current.length > 0) clearSelection()
      else if (event.mode === 'replace') note('面を外した')
      return
    }
    if (faceChainCommand && !meshBodyIds.has(event.hit.bodyId)) {
      const face = event.hit
      const pick = () => {
        const refs = faceChainRefs(face.bodyId, face.faceIndex)!
        const selected = new Set(currentItems().map(refKey))
        const removing = refs.every((ref) => selected.has(refKey(ref)))
        editChain(refs, pickMode, removing ? sharedFaceKeys(face.bodyId, face.faceIndex) : new Set())
        faceChains.picked(face.bodyId, face.faceIndex, !removing)
      }
      if (faceChainRefs(face.bodyId, face.faceIndex) === null) deferUntilFaceChains([face], pick)
      else pick()
      return
    }
    const refused = host?.refusesFace(event.hit.bodyId, event.hit.faceIndex) ?? null
    if (refused !== null) {
      inform(refused)
      return
    }
    editSelection(solidClickRef(event.hit.bodyId, event.hit.faceIndex), pickMode)
  }

  /** 直接ピックの待ちが、この原点パーツを受けるか(`PICK_TARGET_DATUM_KINDS` と同じ対応)。 */
  function pickTakesDatum(wants: PickTarget | null, name: DatumName): boolean {
    if (host === null || !host.wantsPickDatum()) return false
    const kind = datumKind(name)
    if (wants === 'vertex' || wants === 'sketchPoint') return kind === 'point'
    if (wants === 'edge' || wants === 'sketchEntity') return kind === 'line'
    if (wants === 'face') return kind === 'plane'
    return false
  }

  /** スケッチモードの素のクリックで原点パーツを選択へ入れるか: 何も起動していないか、起動中のコマンドが原点パーツを受けるとき。 */
  function sketchDatumSelectable(): boolean {
    if (wantedKinds.length > 0) return wantedKinds.includes('datum')
    return (model?.command ?? null) === null && wantedPick === null
  }

  /** ソリッドの辺・頂点のピックを選択の編集へ(当たっていれば true)。通常モードと、スケッチモードの投影の起動中が使う。 */
  function editSolidEdgeOrVertex(event: PickEvent, pickMode: PickEvent['mode']): boolean {
    // ボディごとに効くコマンドの間に辺・頂点が当たるのは、回転軸・中心を待つあいだの修飾キー付きクリックだけ。
    const part = event.edge ?? event.vertex
    if (wantedGrain.body && part !== null) {
      editSelection(bodyRef(part.bodyId), pickMode)
      return true
    }
    // 辺は連なりで扱うコマンド(フィレット・面取り)の起動中だけ連なりの単位(`edgeChainRefs`)、それ以外は1本。
    if (event.edge !== null) {
      const edge = event.edge
      const refs = edgeChainRefs(edge.bodyId, edge.edgeIndex)
      if (refs === null) deferUntilChains([edge], () => editChain(edgeChainRefs(edge.bodyId, edge.edgeIndex)!, pickMode))
      else editChain(refs, pickMode)
      return true
    }
    if (event.vertex !== null) {
      editSelection(vertexRef(event.vertex.bodyId, event.vertex.vertexIndex), pickMode)
      return true
    }
    return false
  }

  /**
   * スケッチモード中にソリッドを指すか: 起動中のコマンドが受けるのがソリッドの部分(面・辺・頂点・ボディ)だけのとき
   * (投影)。スケッチの図形も受けるコマンド(削除)はスケッチの中身を指したまま。
   */
  const SOLID_KINDS: ReadonlySet<SelectableKind> = new Set(['face', 'edge', 'vertex', 'body'])
  const solidPickInSketch = $derived(
    sketchId !== null && wantedKinds.length > 0 && wantedKinds.every((kind) => SOLID_KINDS.has(kind)),
  )

  $effect(() => {
    const on = solidPickInSketch
    viewport?.setSolidPickInSketch(on)
  })

  // ---------------------------------------------------------------- C: スケッチ
  const sketches = $derived(model?.sketches ?? [])
  /** 今編集しているスケッチ(ツールバーの札が読む)。モード外・まだ届いていなければ null。 */
  const activeSketch = $derived(
    sketches.find((item) => item.sketch_id === sketchId) ?? null,
  )

  /** 文書にボディも図形も無いか(隠したものも数える。`viewport.lookAtSketch` の寄せ先)。 */
  function documentEmpty(): boolean {
    return (model?.bodies.length ?? 0) === 0 && sketches.every((item) => item.entities.length === 0)
  }

  function drawSketches(): void {
    viewport?.showSketches(buildSketchDraws(sketches, selection, sketchId, refsOfKind(pickedRefs, 'sketch_entity')))
  }

  /**
   * モードの入れ替わり(配信に従う)の後始末。
   * 行き先で使えない選択はサーバが外す(`Session._apply_mode`)。
   */
  let seenMode: Mode = { kind: 'idle' }
  /** 文書が替わった直後の配信(`handleState` が立てる)。前の文書のモードと同じ種類でも後始末(活性スケッチの解除など)を走らせ、戻り先は書き直さない。 */
  let modeCrossedDocument = false
  $effect(() => {
    const next = mode
    const prev = seenMode
    const crossed = modeCrossedDocument
    const same = prev.kind === next.kind && (next.kind !== 'sketch' || (prev.kind === 'sketch' && prev.id === next.id))
    if (same && !crossed) return
    modeCrossedDocument = false
    seenMode = next
    untrack(() => onModeChanged(prev, next, crossed))
  })

  function onModeChanged(prev: Mode, next: Mode, crossedDocument: boolean): void {
    // 確定前の姿を持ち越さない。モードが変わると下の `{#key commandRowKey}` が `CommandHost` ごと作り直すので
    // 子の再生成より先に消す。旧モードの幽霊を次のモードへ持ち越さない。
    preview.clear()
    const nextSketch = next.kind === 'sketch' ? next.id : null
    // `CommandHost` が作り直されるので、起動中だったコマンドは終わりの通知なしに消える。
    activeVerb = null
    hoverPoint = null
    viewport?.setActiveSketch(nextSketch)
    // どの遷移でも同期に描き直す(入る側は直後の `lookAtSketch` が平面の枠を要る。`handleState` と同じ)。
    // 抜ける側にも要る: 抜けたスケッチの点マーカーが次の状態配信まで残り、手前に浮いてクリックを奪いうる。
    drawSketches()
    if (next.kind === 'sketch') viewport?.lookAtSketch(next.id, { emptyDocument: documentEmpty() })
    // スケッチの戻り先: 最適化モードから入ったら、抜けたときに最適化モードへ入り直す。文書をまたいだ遷移では前の文書の
    // モードを「前」として読まない(`handleState` が戻り先を捨てた直後に、ここで書き直さない)。
    if (crossedDocument) return
    if (next.kind === 'sketch' || next.kind === 'sketch-pending') {
      if (prev.kind === 'optimize') resumeMemory = 'optimize'
      else if (prev.kind === 'idle') resumeMemory = 'idle'
    } else if (next.kind === 'idle' && prev.kind !== 'optimize' && resumeMemory === 'optimize') {
      resumeMemory = 'idle'
      if (shapeOptimizationAvailable === true) session.enterOptimize(nextOp())
    }
  }

  /** スケッチモードへ入る(まだ貼る先は決まっていない)= `sketch_create` を構える。`sketch-pending` では `SKETCH_PENDING_COMMANDS` が起動済みで現れる。 */
  function startSketchMode(): void {
    beginCommand(SKETCH_CREATE.id, {})
  }

  /** そのスケッチを開く(ブラウザパネルのスケッチ名クリック)。作った直後はサーバが入れるので呼ばれない。 */
  function enterSketch(id: string): void {
    // 隠したスケッチに入るときは先に表示へ戻す(拒否しない)。編集中のスケッチは `buildSketchDraws` が
    // 可視性に関わらず描くので、サーバの往復を待たずに入ってよい。抜けた後も表示のまま。
    const target = sketches.find((item) => item.sketch_id === id)
    if (target !== undefined && !target.visible) setSketchVisible(id, true)
    if (model?.mode.kind === 'sketch' && model.mode.sketch_id === id) return
    session.enterSketch(id, nextOp())
  }

  /** ブラウザパネルのスケッチ名クリック。最適化が走っている間はモードを抜けさせない(パネルごと中断ボタンが消える)。 */
  function enterSketchFromBrowser(id: string): void {
    if (optimizeBusy) {
      fail('形状最適化の実行中はスケッチへ入れない(終わるか中断してから)')
      return
    }
    enterSketch(id)
  }

  /** スケッチモードを抜ける。貼る先待ちなら構えた `sketch_create` を畳む(Esc と同じ)。最適化モードへの戻りは `onModeChanged`。 */
  function exitSketch(): void {
    if (mode.kind === 'sketch-pending') {
      endCommand()
      return
    }
    if (model?.mode.kind === 'sketch') session.leaveSketch(nextOp())
  }

  /** 第3のモード(形状最適化)へ入る。「形状最適化」ボタンから(スケッチと同じ作法)。 */
  function enterOptimizeMode(): void {
    if (model?.mode.kind !== 'optimize') session.enterOptimize(nextOp())
  }

  /** 第3のモードを抜けて通常モードへ戻る。 */
  function exitOptimizeMode(): void {
    if (model?.mode.kind === 'optimize') session.leaveOptimize(nextOp())
  }

  /**
   * スケッチモードのクリック。描いている最中は点、そうでなければ領域の選択。
   * 点を待つコマンドの起動中は、領域の上を押しても点になる(既存の領域の内側に線を引けないと分割できない)。
   */
  function onSketchPick(event: PickEvent): void {
    if (solidPickInSketch) {
      // 投影の起動中: 当たるのはソリッドだけ(`viewport.setSolidPickInSketch`)。素のクリックは足す・外す。
      const pickMode = toggleOnlyMode(event.mode)
      if (editSolidEdgeOrVertex(event, pickMode)) return
      if (event.hit !== null) editSelection(solidClickRef(event.hit.bodyId, event.hit.faceIndex), pickMode)
      return
    }
    if (event.pointRefused === 'shallow' && host?.wantsPoint()) {
      inform('平面を浅い角度で見ているので点を置けない。視点を平面に向けてから置く')
      return
    }
    if (event.point && host?.wantsPoint()) {
      // 当たっている図形へ落としてから渡す。幽霊(`hoverPoint`)も同じ関数を通るので、吸い付いて見える位置と確定結果はずれない。
      const [u, v] = snappedPlanePoint(event.point.u, event.point.v, event.sketchEntity, event.sketchGuide, event.datumAt)
      if (host.addPoint(u, v)) return
    }
    // 図形の当たりが無いときだけ原点パーツ(図形はスケッチの中身なので先に取る)。
    if (event.sketchEntity === null && event.datum !== null && host !== null && event.mode === 'replace') {
      if (pickTakesDatum(host.wantsPick(), event.datum)) {
        host.setPick(datumRef(event.datum))
        return
      }
    }
    // コマンドがスケッチの点・図形を直接待っているとき(回転中心・鏡映軸)。3Dの辺・頂点と同じ規律で
    // 共有選択への翻訳より前に置く(中心や軸に使うものが選択へ入ると、それ自体が動かす/鏡映する対象になる)。
    if (event.sketchEntity && host !== null && event.mode === 'replace') {
      const hit = event.sketchEntity
      const wants = host.wantsPick()
      if (wants === 'sketchPoint') {
        const ref = sketchEntityRef(hit.sketchId, hit.entityId, hit.point)
        if (!pointPickTakes(ref, entityKindOf)) {
          inform('閉曲線の線の途中は点として使えない。線分・曲線の端か、円弧の中心を押す')
          return
        }
        if (host.setPick(ref)) return
      }
      // 軸に要るのは線分そのものなので、端点の近くを押しても点を落として図形へ畳む(`point` を残すとコアの `mirror_sketch_entities` が軸として読めない)。
      if (wants === 'sketchEntity' && host.setPick(sketchEntityRef(hit.sketchId, hit.entityId, null))) {
        return
      }
    }
    // 図形は領域より先(点・辺は領域の縁に乗っているので、領域が勝つと端点を掴めない)。
    const pickMode = commandClickToggles() ? 'toggle' : event.mode
    if (event.sketchEntity) {
      const hit = event.sketchEntity
      editSelection(sketchClickRef(hit.sketchId, hit.entityId, hit.point), pickMode)
      return
    }
    if (event.datum !== null && sketchDatumSelectable()) {
      editSelection(datumRef(event.datum), pickMode)
      return
    }
    if (event.region) {
      editSelection(regionRef(event.region.sketchId, event.region.index), pickMode)
      return
    }
    if (commandClickToggles()) return
    if (event.mode === 'replace' && currentItems().length > 0) {
      clearSelection()
    }
  }
  // ---------------------------------------------------------------- コマンド層との繋ぎ
  /** 揃った引数をサーバへ送る。経路はコマンドの分類(`categoryOf`)だけで決まり、知らない名前はここで断る。 */
  function runCommand(...request: BuiltCommandRequest): void {
    const [verb] = request
    const category = CATEGORY_OF.get(verb)
    if (category === undefined || category === 'ui') {
      // `ui`(スケッチの「選ぶ」)は何も送らない道具なので、通常ここへは来ない。
      fail(`未知のコマンド: ${verb}`)
      return
    }
    switch (category) {
      // -------------------------------------------------------------- C: スケッチ
      case 'sketch': {
        // `sketch_create` だけはスケッチモードの外で走る(入っていることを要求すると永久に起動できない)。
        // 反復の `needsSketchId`(分類は feature だが `sketch_id` が要る)の裏返しの位置にいる。
        if (runsOutsideSketch(verb)) {
          sendTracked(...commandRequest(request))
          return
        }
        if (sketchId === null) {
          fail('スケッチモードに入っていない')
          return
        }
        viewport?.showSketchGhosts(sketchId, []) // 本物を頼んだので幽霊は消す
        // 引数名はコマンド定義とサーバの宣言で揃っているので詰め替えない。
        // `move_sketch_entities` だけは `sketch_id` を足さない(選んだ参照が持っている。`runsWithoutSketchId`)。
        sendTracked(...commandRequest(request, runsWithoutSketchId(verb) ? undefined : sketchId))
        return
      }
      // -------------------------------------------------------------- D: フィーチャ
      case 'feature': {
        if (needsSketchId(verb) && sketchId === null) {
          fail('スケッチモードに入っていない(反復はスケッチの図形が対象)')
          return
        }
        sendTracked(...commandRequest(request, needsSketchId(verb) ? sketchId ?? undefined : undefined))
        return
      }
      // -------------------------------------------------------------- F: ファイル
      case 'file': {
        // `FilesPanel` と同じ口(`files.run`)へ流す(二重化すると応答待ちの解き方に差が生まれる)。
        files.run(...commandRequest(request))
        return
      }
      // -------------------------------------------------------------- 選択の編集(鋭い辺の選択)
      case 'selection': {
        // 返事は選択の変更イベント。確定が通ったときの無起動への戻しは `handleState`。
        sendTracked(...commandRequest(request))
        return
      }
      // -------------------------------------------------------------- 測定(読み取り専用)
      case 'query': {
        if (verb === INTERFERENCE.id) {
          // 数秒〜2分かかりうるので、確定の待ち(`pendingOp`)にはせず、コマンドはすぐ無起動へ戻す。返事は右のパネルが待つ。
          interference.run()
          setTimeout(() => host?.commandSucceeded(), 0)
          return
        }
        // verb と同じ口で送る。返事は状態配信ではなく `{type:'measure'}` で、`handleMeasure` が `client_op` を突き合わせる。
        sendTracked(...commandRequest(request))
        return
      }
      default: {
        // 分類を1つ足すとここで型が落ちる(送り方を書かずに分類だけ増やせない)。
        const unhandled: never = category
        fail(`送り方が決まっていない分類: ${String(unhandled)}`)
      }
    }
  }
  /** 幽霊の解決に要る手元の状態(`ghostArgs.ts`)。辺・頂点は版を照合した後の値だけ渡す(`freshPayload`)。 */
  function ghostContext(): GhostContext {
    return {
      sketches,
      editingId: sketchId,
      selection,
      edgesOf: (bodyId) => freshPayload(edges, bodyId),
      verticesOf: (bodyId) => freshPayload(vertices, bodyId),
    }
  }

  /**
   * カーソルの生の (u,v) を、当たっているスケッチの図形・ボディ由来の吸着先・原点パーツか1mmグリッドへ落とす(スナップ)。
   * クリック(`onSketchPick` の `addPoint`)と幽霊(`hoverPoint`)は必ずこの関数を通すこと。段の規則は
   * `entityKinds.snapSketchPoint` の1か所(viewport のカーソル強調も通る)。1mm への丸めは点を待っているときだけ。
   * `hit` と `guide` は同時に立たない(`viewport.ts` の `sketchSnapAt`)。
   */
  function snappedPlanePoint(
    u: number,
    v: number,
    hit: SketchEntityHit | null,
    guide: SketchGuideHit | null,
    datumAt: readonly [number, number] | null = null,
  ): Point2 {
    // 原点パーツへの吸い付きは図形・ボディ由来の吸着先より下(どちらかが当たっていればそちらが勝つ。`viewport.sketchDatumAt` が計算済み)。
    if (hit === null && guide === null && datumAt !== null) return [datumAt[0], datumAt[1]]
    return snapSketchPoint(
      u,
      v,
      guide ?? hit,
      (entityId) =>
        sketches
          .find((item) => item.sketch_id === hit?.sketchId)
          ?.entities.find((item) => item.entity_id === entityId),
      viewport?.viewResolution(),
      host?.wantsPoint() === true,
    )
  }

  /**
   * ブラウザだけで描く確定前の姿(`preview: 'local'`)の3経路: これから打つ図形(`ghostEntity`)、
   * 既にある図形の変換後(`ghostCopies`)、既にあるボディの変換後(`move_body`。スケッチの外で走る唯一の経路)。
   * どれもサーバへ何も投げない(Escで中断しても文書が変わらないことを構造で成立させる)。
   */
  function showLocalGhost(verb: string, args: Record<string, unknown>): void {
    const view = viewport
    if (view === null) return
    if (verb === MOVE_BODY.id) {
      // コアの `selection.require_bodies` と同じ導き方(ずれると幽霊と結果が別のボディになる)。空配列でも必ず呼ぶ(古い幽霊を残さない)。
      if (args.mode === 'rotate') {
        const rotate = bodyGhostRotation(args)
        view.showBodyGhosts(
          rotate === null
            ? []
            : ghostBodyIds.map((bodyId) => ({ bodyId, offset: [0, 0, 0] as [number, number, number], rotate })),
        )
        return
      }
      const offset = [args.dx, args.dy, args.dz]
      if (!offset.every((value) => typeof value === 'number' && Number.isFinite(value))) {
        view.showBodyGhosts([])
        return
      }
      view.showBodyGhosts(
        ghostBodyIds.map((bodyId) => ({ bodyId, offset: offset as [number, number, number] })),
      )
      return
    }
    if (sketchId === null) return
    const single = ghostEntity(verb, args)
    if (single !== null) {
      view.showSketchGhosts(sketchId, [single])
      return
    }
    // 空配列でも呼ぶ(対象が消えた・値が使えないときに古い幽霊を残さない)。
    view.showSketchGhosts(sketchId, ghostCopies(verb, args, ghostSources(ghostContext(), verb, args)))
  }

  function onWindowKeydown(event: KeyboardEvent): void {
    // Esc は測定の札と選択を消す(本人判断 2026-11-05、issue #271)。コマンドの中断は `CommandHost` が同じキーで別に見る
    // (中断でも選択は全解除なので、起動中に両方が走っても結果は同じ)。入力欄・ダイアログの Esc はその欄のもの。
    if (event.key === 'Escape') {
      if (isImeKey(event)) return
      measure.clear()
      const focused = event.target instanceof HTMLElement ? event.target : null
      if (!ownsEscapeKey(focused)) clearSelectionIfAny()
      return
    }
    // F は全体表示。修飾キーつき・押しっぱなし・入力欄の中では効かせない。
    if (event.key.toLowerCase() === 'f' && !(event.ctrlKey || event.metaKey || event.altKey || event.shiftKey || event.repeat)) {
      if (documentOpen && !isImeKey(event) && !ownsEscapeKey(event.target as HTMLElement | null)) viewport?.frameVisible()
      return
    }
    if (!(event.ctrlKey || event.metaKey)) return
    const key = event.key.toLowerCase()
    if (key !== 'z' && key !== 'y' && key !== 's') return
    // 編集中のフィールドではブラウザ標準のテキスト取り消しに任せ、文書のundo/redoは発火しない
    // (`CommandHost.onKeydown` と同じ判定)。BUTTONとチェックボックスは除外しない: フォーカスが乗っているだけなら
    // Ctrl+Zは文書のundoでよい(既存の実機検査が固定している)。戻るのは直前のverbで、可視性は操作ログに載らない(`duocad/selection.py` の `set_visible`)。
    const target = event.target as HTMLElement | null
    const isTextEditingField =
      target?.tagName === 'TEXTAREA' ||
      (target?.tagName === 'INPUT' && !['checkbox', 'radio', 'range'].includes((target as HTMLInputElement).type))
    // Ctrl+S は今の文書を手で書き直す(`files.save`)。保存は自動で済んでいる(issue #5)ので普段は何も変わらないが、
    // 自動保存が書けなかったときの押し直しと、ブラウザの「ページを保存」を止めるために残す。
    // `preventDefault()` はフォーカスがどこにあっても必ず通す(止めないとページ保存ダイアログが開き、保存が起きたか見えなくなる)。
    // ここだけ `isTextEditingField` で抜けない: Ctrl+S にテキスト編集としての意味は無く、譲る相手がページ保存ダイアログしか
    // いないので、見送ると何も起きない死んだキーになる。
    if (key === 's') {
      event.preventDefault()
      files.save()
      return
    }
    if (!documentOpen) return
    // 文字が入っている欄ではブラウザ標準の取り消しに任せる。コマンドの引数の欄が空なら、奪っても失う文字が無いのでアプリへ回す。
    if (isTextEditingField && host?.isEmptyArgField(target) !== true) return
    // キーの押しっぱなし(自動反復)では働かせない。1 回の押下で 1 回だけ戻す・やり直す。
    if (event.repeat) {
      event.preventDefault()
      return
    }
    // 打ちかけの点があるときの Ctrl+Z は、文書でなく最後の1点を戻す(コマンドは開いたまま)。
    if (key === 'z' && !event.shiftKey && host?.undoLastPoint() === true) {
      event.preventDefault()
      return
    }
    // 実行中は送らない(サーバも `DocumentBusy` で断る。Undo した条件のまま結果が足される)。
    if (optimizeBusy) {
      event.preventDefault()
      fail('形状最適化の実行中は取り消し・やり直しできない(終わるか中断してから)')
      return
    }
    // サーバは1接続の要求を順に処理するので、確定の後ろに並んだ取り消しは、確定が断られると1つ前の成功した操作を戻す。
    if (pendingOp !== null) {
      event.preventDefault()
      inform('確定の応答待ちなので、取り消し・やり直しは終わってから')
      return
    }
    event.preventDefault()
    // ここへ来るキーは z か y だけ。Shift+Z はやり直し。
    if (key === 'z' && !event.shiftKey) session.undo(nextOp())
    else session.redo(nextOp())
  }

  // ---------------------------------------------------------------- 可視性(パーツ一覧から)
  // コアの `set_visible` verb を呼ぶだけ(アプリ層に可視性の状態を持たせない)。
  const partBodies = $derived(model?.bodies ?? [])
  /**
   * 面を持たないボディ(三角形メッシュ)のID。`duocad.document.MESH_KIND` と同じ綴り。
   * ピックの畳み込み(`pickedRef`)に要る: viewport はメッシュも1枚の面(添字1)として描くので、素直に翻訳すると
   * コアの `modify_selection` が断り、ドラッグの一括選択はまとめて1回で送るのでメッシュが1つ入るだけで選択が丸ごと落ちる
   * (`docs/contracts/ui-optimize-integration.md`「編集 verb を効かせない」)。
   */
  const meshBodyIds = $derived(
    new Set(partBodies.filter((body) => body.kind === 'mesh').map((body) => body.body_id)),
  )

  function setVisible(bodyId: string, visible: boolean): void {
    session.setVisible(bodyId, visible, nextOp())
  }

  function showAllParts(): void {
    for (const body of partBodies) if (!body.visible) setVisible(body.body_id, true)
  }

  function hideAllParts(): void {
    for (const body of partBodies) if (body.visible) setVisible(body.body_id, false)
  }

  /** スケッチの表示/非表示(ボディの `setVisible` と同じ経路。コアの `set_sketch_visible`)。 */
  function setSketchVisible(id: string, visible: boolean): void {
    session.setSketchVisible(id, visible, nextOp())
  }

  function showAllSketches(): void {
    for (const item of sketches) if (!item.visible) setSketchVisible(item.sketch_id, true)
  }

  /** ブラウザの行の名前(コアの `rename`。ボディもスケッチも同じ口)。 */
  function renameItem(target: string, name: string): void {
    sendTracked('rename', { target, name })
  }

  /** ブラウザの行の ✕(コアの `delete_items`)。選択は使わない。 */
  function deleteBody(id: string): void {
    sendTracked('delete_items', { bodies: [id] })
  }

  /** 編集中のスケッチを消すときは先に抜ける(消えた後の配信でも抜けるが、待たずに描くのをやめる)。 */
  function deleteSketch(id: string): void {
    if (id === sketchId) exitSketch()
    sendTracked('delete_items', { sketches: [id] })
  }

  /** 編集中のスケッチは残す(行のトグルが無効なのと同じ線。`BrowserPanel.svelte`)。 */
  function hideAllSketches(): void {
    for (const item of sketches) {
      if (item.visible && item.sketch_id !== sketchId) setSketchVisible(item.sketch_id, false)
    }
  }

  onMount(() => {
    viewport = createViewport(container)
    display.attach(viewport)
    viewport.onPick(onPick)
    viewport.onBoxSelect(onBoxSelect)
    viewport.onEdgeChainWanted((ref) => requestEdgeChains(ref.bodyId, [ref.edgeIndex]))
    viewport.onPickDataWanted(requestPickData)
    viewport.onFeatureHandleDrag((value) => host?.setHandleValue(value))
    viewport.onPlaneMove((point, hit, datumAt, guide) => {
      hoverPoint = point === null ? null : snappedPlanePoint(point.u, point.v, hit, guide, datumAt)
    })
    // 可変解像度: ズームで見え方が変わったらサーバへ知らせ、ソリッド・辺・領域をその粗さで測り直させる。
    // スケッチの折れ線はビューポート側が自分で折り直す。連打の抑制も向こうが持っている。
    viewport.onResolutionChange(sendViewResolution)
    session.start()
    return () => {
      preview.dispose()
      session.dispose()
      serverWait.dispose()
      viewport?.dispose()
      viewport = null
    }
  })

  /**
   * 今の見え方をサーバへ知らせる(可変解像度)。繋がっていないときは黙って捨てる:
   * `session.send` の「操作を送れなかった」札は人が起こした操作向けで、ホイールを回しただけで出るのは誤報。
   */
  function sendViewResolution(resolution: {
    worldPerPixel: number
    sizeHint: number
    focus?: Record<string, number[] | null> | null
  }): void {
    if (status !== 'open') return
    session.setViewResolution(resolution.worldPerPixel, resolution.sizeHint, resolution.focus ?? null)
  }

  // 繋がった(繋ぎ直した)ら今の見え方をもう一度知らせる。サーバ側の目標精度はセッションの持ち物で、
  // サーバが立ち上がり直すと既定の粗さへ戻るため。
  $effect(() => {
    if (status !== 'open') return
    const resolution = viewport?.viewResolution()
    if (resolution && resolution.worldPerPixel > 0) sendViewResolution(resolution)
  })

  // 選択が変わったら描き直す
  $effect(() => {
    void selection
    drawHighlight()
    // スケッチはここで描き直さない(`handleState` で描き直し済み。ここにも置くと全スケッチのジオメトリを2回作り直す)。
  })

  /**
   * 形状最適化(第3のモード)の見た目を描き直す。モードを抜けているあいだは描かない。
   * `viewport.ts` の `FaceRef` はコアの `ShapeRef` と形が違う(`{bodyId, faceIndex}`)のでここで詰め替える。
   */
  $effect(() => {
    if (!optimizeMode || optimize === null) {
      viewport?.setOptimizeState(null)
      return
    }
    viewport?.setOptimizeState({
      preserveBodies: optimize.preserve_bodies.map((item) => item.body),
      excludeBodies: optimize.exclude_bodies.map((item) => item.body),
      fixtures: optimize.fixtures.map((item) => ({ bodyId: item.body, faceIndex: item.index })),
      // 面ごとの how を `(body, index)` で突き合わせる。`loads`(いま指せる面)と `load_specs`(文書が持つ how)は
      // 長さが違いうる(荷重面のボディを隠すと前者からだけ消える)。突き合わない面は描かない。
      loads: optimize.loads.flatMap((item) => {
        const spec = optimize.load_specs.find(
          (one) => one.body === item.body && one.index === item.index,
        )
        return spec === undefined
          ? []
          : [{
              bodyId: item.body,
              faceIndex: item.index,
              magnitude: spec.magnitude,
              direction: spec.direction,
              vector: spec.vector,
            }]
      }),
    })
  })

  /**
   * 最適化モードにいる間、条件の点検と解像度の目盛りを取り直す。引き金はモードの出入りと `state.optimize` の変化で、
   * どちらも軽い(点検は文書を舐めるだけ、解像度は条件面のbboxを数枚測るだけ)。走っている最中は聞き直さない。
   */
  $effect(() => {
    void optimize
    if (!optimizeMode || status !== 'open' || optimizeBusy || shapeOptimizationAvailable !== true) return
    session.optimizeConditions()
    session.optimizeResolution(untrack(() => optimizeElementSizeMm))
  })

  /**
   * `state.optimize.stale`(いま使えない割り当て)をトーストで知らせる。`code` で分岐する(`duocad/optimize.py` の契約):
   * `"hidden"` は部品を隠すたびに出るので出さない側、`"fingerprint"`/`"missing"` は出す側。モードに関係なく見る
   * (割り当てを壊すのは他のverb)。鍵に `code` を含める理由は `seenStaleKeys`。
   */
  $effect(() => {
    if (shapeOptimizationAvailable !== true) return // 形状最適化を出さない版では、その条件の警告も出さない
    const stale = optimize?.stale ?? []
    const next = new Set<string>()
    for (const item of stale) {
      const key = `${item.role}:${item.body}:${item.index ?? ''}:${item.code}`
      next.add(key)
      if (item.code !== 'hidden' && !seenStaleKeys.has(key)) fail(item.reason)
    }
    seenStaleKeys = next
  })

  /** 状態配信を受けた回数(`handleState` が増やす。実機検査が往復の完了を知る)。 */
  let stateEpoch = $state(0)

  // 自動テスト(scripts/smoke*.mjs)がブラウザの中を見るための穴 `window.__duocad`(中身は testHooks.svelte.ts)。
  installTestHooks({
    viewport: () => viewport,
    status: () => status,
    model: () => model,
    partBodies: () => partBodies,
    previewing: () => previewing,
    messages: () => messages,
    errorLog,
    stateEpoch: () => stateEpoch,
    modeKind: () => mode.kind,
    sketches: () => sketches,
    sketchId: () => sketchId,
    hoverPoint: () => hoverPoint,
    edges: () => edges,
  })
</script>

<svelte:window onkeydown={onWindowKeydown} />
<FileDrop
  context={() => ({
    connected: status === 'open', documentOpen, mode: commandRowKey,
    waiting: serverSince !== null || pendingOp !== null || optimizeBusy || pendingChainPick !== null || wideningOp !== null,
    commandActive: commandClickToggles(),
    key: JSON.stringify([connectionEpoch, model?.generation, mode]), sketchId,
  })}
  onImport={(verb, path, id) => {
    // `key` の照合は、まだ届いていない切り替え(別の画面・MCP が文書を替えた直後)を見られない。照合を通った今の世代を
    // 付けて送り、サーバにも照合させる。`model` が無ければ -1(どの世代とも合わないので、サーバが断る)。
    const generation = model?.generation ?? -1
    if (verb === 'import_svg' && id !== null) sendTrackedFor(generation, 'import_svg', { path, sketch_id: id })
    else if (verb === 'import_step') sendTrackedFor(generation, 'import_step', { path })
  }}
  bind:busy={dropUploading}
  bind:since={dropSince}
/>

<div class="app">
  <header>
    <!-- 開発版の札(窓を取り違えたら最初に目に入る左端) / 安定版の更新ボタン(右端の「AI」の隣へ寄せる。`styles.css` の `#update-button`)(`ChannelBadge.svelte`)。 -->
    <ChannelBadge />
    <!-- 左サイドバー(ファイル一覧)の開閉。畳むとパネルが画面から消えるので、外に手を出す場所が要る。 -->
    <button
      id="data-panel-toggle"
      class="tag"
      class:on={dataPanelOpen}
      onclick={() => (dataPanelOpen = !dataPanelOpen)}
      title="ファイル一覧の表示/非表示"
      aria-pressed={dataPanelOpen}
    >
      ファイル
    </button>
    <!-- 現在開いているファイル名。名前の無い文書は「(無題)」。書けているかは隣の `#save-state` が言う。 -->
    {#if documentOpen}
      <span id="current-file" class="dim">{files.currentName ?? '(無題)'}</span>
    {/if}
    <!-- 自動保存が書けなかったときだけ出る札(`state.saved`。issue #5)。「保存済み」は黙っていてよく、人の手が要る「未保存」だけを出す(Ctrl+S で書き直せる)。 -->
    {#if documentOpen && !saved}
      <span id="save-state" class="tag on" title="自動保存が書けなかった(Ctrl+Sで書き直す)">未保存</span>
    {/if}
    <!-- 常設の指標は出さない。接続状態は操作したのに送れなかった瞬間にトーストで言う(`session.ts` の `send`)。
         部品数・操作数は人の判断に使わない。プレビュー中の印は、幽霊自身が示す見え方を目指す(`previewing` は実機検査が見る)。 -->
    <!-- 設定ダイアログの開閉トグル。一度決めたらほとんど変更しない設定はここへまとめる(作業中に切り替えるものはその場のパネル)。
         ダイアログは非モーダル(`show()`)で開いている間もこのボタンが押せるので、そのまま閉じる口にする。
         idは `settings-open` のまま(実機検査が名前で掴んでいる)。 -->
    <button
      id="settings-open"
      class="tag"
      onclick={() => {
        settingsOpen = !settingsOpen
        // GPU が使えず CPU へ戻ったことは配られないので、開くたびに取り直す。
        if (settingsOpen) session.femGetStatus()
      }}
      title={settingsOpen ? '設定を閉じる' : '設定を開く'}
    >
      設定
    </button>
    <!-- 右サイドバー(AI)の開閉。ヘッダーの右端(`margin-left:auto` で押し出すので、間に何を足しても右端に残る)。 -->
    <button
      id="sidebar-toggle"
      class="tag end"
      class:on={sidebarOpen}
      onclick={async () => {
        sidebarOpen = !sidebarOpen
        if (sidebarOpen) {
          await tick()
          aiPanel?.focusInput()
        }
      }}
      title="AIパネルの表示/非表示"
      aria-pressed={sidebarOpen}
    >
      AI
    </button>
  </header>

  <!-- コマンドのツールバー。モードが変わったらコマンド層を作り直す(集めかけの引数を持ち越さない)。
       閉じている(トップ画面)間はツールバーごと出さない(灰色の道具が並ぶと「開いているが使えない」に見える)。 -->
  {#if documentOpen}
    <section class="toolbar">
      <!-- モードの行(`.mode-row`)。入口・札・「抜ける」がここに揃い、verbは下の `CommandHost` にだけ並ぶ。 -->
      {#if mode.kind === 'idle'}
        <div class="mode-row">
          <!-- 行の見出し。下の `CommandHost` の「コマンド」と同じ `.label` の列に揃える(揃わないと、モードとverbが「同じ形のボタンの帯」2本に見える)。 -->
          <span class="label">モード</span>
          <!-- スケッチの入口。idはコマンドボタンと同じ `sketch-create` のまま(実機検査が叩く口)。
               両方が同時にDOMへ出ることはない(この行は通常モードだけ、コマンドボタンは貼る先待ちのときだけ)。 -->
          <button
            id="sketch-create"
            onclick={startSketchMode}
            title="スケッチモードに入る(このあと貼る先の基準平面か面をクリックする)"
          >
            スケッチ
          </button>
          <!-- 形状最適化(第3のモード)への入口。viewport上に「これをクリックすれば入れる」実物が無いのでボタンを置く(UI指針1の裏返し)。 -->
          {#if shapeOptimizationAvailable === true}
            <button
              id="optimize-enter"
              onclick={enterOptimizeMode}
              title="形状最適化モードに入る(保持/除外ソリッド・拘束面・荷重面を決める)"
            >
              形状最適化
            </button>
          {/if}
        </div>
      {/if}
      <!-- スケッチモードだが、まだどのスケッチも開いていない(貼る先のクリック待ち)。下の `CommandHost` には構えている verb(`sketch_create` か `sketch_create_offset`)が起動済みで出ている。 -->
      {#if mode.kind === 'sketch-pending'}
        <div class="mode-row">
          <span class="label">スケッチ</span>
          <span id="sketch-mode" class="tag on">貼る先を選んでいる</span>
          <button id="sketch-exit" title="スケッチモードを抜ける" onclick={exitSketch}>抜ける</button>
        </div>
      {/if}
      <!-- スケッチモードの札とモード操作。idは実機検査が叩く口。 -->
      {#if mode.kind === 'sketch' && activeSketch}
        <div class="mode-row">
          <span class="label">スケッチ</span>
          <span id="sketch-mode" class="tag on">
            編集中 {planeLabel(activeSketch.plane, '面に貼ったスケッチ')}
            ・図形 {activeSketch.entities.length} ・領域 {activeSketch.regions.length}
          </span>
          <button
            id="sketch-look"
            title="スケッチの平面を正面から見る"
            onclick={() => sketchId && viewport?.lookAtSketch(sketchId, { emptyDocument: documentEmpty() })}
          >
            正面から見る
          </button>
          <button id="sketch-exit" title="スケッチモードを抜ける" onclick={exitSketch}>抜ける</button>
        </div>
      {/if}
      {#if optimizeMode}
        <div class="mode-row">
          <span class="label">形状最適化</span>
          <span id="optimize-mode" class="tag on">
            保持 {optimize?.preserve_bodies.length ?? 0} ・除外 {optimize?.exclude_bodies.length ?? 0}
            ・拘束 {optimize?.fixtures.length ?? 0} ・荷重 {optimize?.loads.length ?? 0}
          </span>
          <!-- 走っている間は抜けさせない(抜けるとパネルごと中断ボタンが消え、止める手段がゼロになる)。 -->
          <button id="optimize-exit" title="形状最適化モードを抜ける" disabled={optimizeBusy} onclick={exitOptimizeMode}>
            抜ける
          </button>
        </div>
      {/if}
      <!-- verbの行。鍵はモードのタグそのもの(スケッチAからBへ移るときは作り直さない。`commandRowKey`)。 -->
      {#key commandRowKey}
        <CommandHost
          bind:this={host}
          {selection}
          busy={dropUploading || pendingOp !== null || optimizeBusy || pendingChainPick !== null || wideningOp !== null}
          {selfSelections}
          commands={mode.kind === 'sketch'
            ? SKETCH_MODE_COMMANDS
            : mode.kind === 'sketch-pending'
              ? SKETCH_PENDING_COMMANDS
              : optimizeMode
                ? OPTIMIZE_MODE_COMMANDS
                : SOLID_COMMANDS}
          defaultCommandId={mode.kind === 'sketch' ? DEFAULT_SKETCH_COMMAND_ID : undefined}
          startCommandId={mode.kind === 'sketch-pending' ? (model?.command?.verb ?? SKETCH_CREATE.id) : undefined}
          hover={hoverPoint}
          entities={selectedEntities}
          shared={model?.command ?? null}
          onBegin={beginCommand}
          onSetArgs={setCommandArgs}
          onEndShared={endCommand}
          onRun={runCommand}
          {preview}
          onNote={note}
          onStart={onCommandStart}
          onEnd={onCommandEnd}
          onWants={onWantsKinds}
          onWantsPlane={(wants) => (wantedPlane = wants)}
          onWantsPoint={(wants) => viewport?.setSketchCursorWanted(wants)}
          onWantsPick={(target, datum) => {
            wantedPick = target
            wantedPickDatum = datum
          }}
          onWantsVertices={(wants) => (wantedVertices = wants)}
          onWantsShapes={(shapes) => (wantedShapes = shapes)}
          onWantsGrain={(grain) => (wantedGrain = grain)}
          onWantsHandle={(spec) => (wantedHandle = spec)}
          onDeselect={(refs) => modifySelection([], refs)}
          faceKindOf={faceKinds.kindOf}
          panelSlot={rightColumn}
        />
      {/key}
    </section>
  {/if}

  <!-- 左右サイドバーの幅は `panelWidths` が正。閉じている側は 0px(右が 0 だとトーストが右端へ寄る。`Toast.svelte`)。 -->
  <div
    class="main"
    bind:clientWidth={mainWidth}
    style:--data-panel-w="{panelWidths.left}px"
    style:--sidebar-w="{panelWidths.right}px"
  >
    <!-- 左サイドバー: 保存済みファイルの一覧。開閉で変わるのは flex の配分だけで、`.viewport` 自身のサイズ指定は動かない(styles.css の不変条件)。 -->
    {#if dataPanelOpen}
      <aside class="data-panel">
        <FilesPanel
          documents={files.list}
          currentName={files.currentName}
          {documentOpen}
          onRename={files.rename}
          onOpen={files.open}
          onNew={files.create}
          onClose={files.close}
          onCopy={files.copy}
          onDelete={files.remove}
          onExportStep={files.exportStep}
          onExportStl={files.exportStl}
          thumbnailUrl={files.thumbnailUrl}
          onNeedThumbnail={files.wantThumbnail}
          lastCopied={files.lastCopied}
          generation={files.generation}
        />
      </aside>
    {/if}

    <!-- ビューポートと、その上に浮かぶブラウザの入れ物。`.stage` が浮かせる側の位置の基準で、大きさを決めるのは
         `.viewport` だけ(ブラウザは position:absolute でフローの外なので、開閉してもカメラのアスペクトに触らない)。 -->
    <div class="stage">
      <!-- canvas はこの div の中で three.js が作る。Svelte はここの中身を触らない -->
      <div class="viewport" bind:this={container}></div>
      <WaitBar visible={serverWait.visible} />

      <!-- 最初の状態が届く前も覆う(出さないとグリッドが一瞬見えてから消える)。 -->
      {#if !documentOpen}
        <StartScreen
          waiting={!showStart}
          documents={files.list}
          filesPanelOpen={dataPanelOpen}
          onOpen={files.open}
          onNew={files.create}
          onShowFiles={() => (dataPanelOpen = true)}
          thumbnailUrl={files.thumbnailUrl}
          onNeedThumbnail={files.wantThumbnail}
        />
      {/if}

      <!-- 測定の読み札(issue #10)。結果があるときだけ浮く(docs/UI.md「常設の指標を置かない」)。 -->
      {#if measure.text !== ''}
        <div id="measure-result" class="measure-readout">{measure.text}</div>
      {/if}

      <!-- ビューキューブの下の列。上に起動中のコマンドのパネル(`CommandHost` が差し込む)、下に干渉チェックの結果が積まれる。 -->
      <div class="right-column" bind:this={rightColumn}>
        {#if documentOpen}
          <InterferencePanel {interference} />
        {/if}
      </div>

      {#if documentOpen}
        <SelectionInfoPanel
          item={selectionInfo.item}
          error={selectionInfo.error}
          names={selectionInfoNames}
        />
        <BrowserPanel
          generation={model?.generation ?? null}
          bodies={partBodies}
          hoverEnabled={mode.kind === 'idle' && model?.command == null && wantedKinds.length === 0 && wantedPick === null && !wantedVertices && pendingOp === null && !previewing}
          onHoverBody={(bodyId) => viewport?.setBrowserHover(bodyId)}
          {sketches}
          activeSketchId={sketchId}
          originVisible={display.originVisible}
          section={display.section}
          onToggle={setVisible}
          onShowAll={showAllParts}
          onHideAll={hideAllParts}
          onEnterSketch={enterSketchFromBrowser}
          onToggleSketch={setSketchVisible}
          onShowAllSketches={showAllSketches}
          onHideAllSketches={hideAllSketches}
          onToggleOrigin={display.applyOriginVisible}
          onRename={renameItem}
          onDeleteBody={deleteBody}
          onDeleteSketch={deleteSketch}
          onSectionToggle={display.toggleSection}
          onSectionPlane={display.setSectionPlane}
          onSectionPosition={display.setSectionPosition}
          onSectionInvert={display.setSectionInverted}
        />
      {/if}

      <!-- 形状最適化を走らせるパネル。最適化モードのあいだだけ出す。`.stage` 内の position:absolute なので `.viewport` の寸法には触らない(styles.css の不変条件)。 -->
      {#if optimizeMode}
        <OptimizePanel
          conditions={optimizeConditions}
          resolution={optimizeResolution}
          elementSizeMm={optimizeElementSizeMm}
          minWidthMm={optimizeMinWidthMm}
          running={optimizeBusy}
          cancelling={optimizeCancelling}
          progress={optimizeProgress}
          notice={optimizeNotice}
          onElementSize={handleOptimizeElementSize}
          onMinWidth={handleOptimizeMinWidth}
          onRun={runOptimization}
          onCancel={() => session.cancelOptimization()}
          {searchSteps}
          stepIndex={searchStepShownIndex}
          stepFollowsLatest={searchStepSelected === null}
          stepsShown={searchStepsShown}
          stepVoxels={searchStepVoxels}
          finishable={searchStepsFinishable}
          finishing={optimizeFinishing}
          onSelectStep={(index) => (searchStepSelected = index)}
          onShowSteps={(shown) => (searchStepsShown = shown)}
          onFinish={finishOptimization}
        />
      {/if}

      <!-- 設定ダイアログ。`.stage` の中に置くのはブラウザの右に出すため(左右のサイドバーを開閉してもブラウザとの隣接が保たれる)。
           画面右上の `position: fixed` だとAIサイドバーを閉じたときビューキューブの70%を覆った(実測)。大きさは持たない。 -->
      <SettingsDialog
        open={settingsOpen}
        fov={display.fov}
        onFov={display.applyFov}
        aiStatus={ai.status}
        onSetApiKey={(key) => session.aiSetApiKey(key)}
        {femStatus}
        onFemDevice={(device) => session.femSetDevice(device)}
        showGpu={shapeOptimizationAvailable === true}
        onClose={() => (settingsOpen = false)}
      />
    </div>

    <!-- 右サイドバー。AiPanel だけ(完全にAI専用)。`{#if}` で `<aside>` ごと出し分け、`.viewport` のサイズ指定は動かさず flex の配分だけが変わる。 -->
    {#if sidebarOpen}
      <aside class="sidebar">
        <AiPanel
          bind:this={aiPanel}
          status={ai.status}
          connection={status}
          transcript={ai.transcript}
          commandOf={commandDefinition}
          bind:draft={ai.draft}
          bind:open={aiPanelOpen}
          onSend={ai.send}
          onCancel={() => session.aiCancel()}
          onReset={() => {
            session.aiReset()
            session.aiPrepare()
          }}
          onConfigure={(providerKind, baseUrl) => {
            session.aiConfigure(providerKind, baseUrl)
            // 設定を変えると会話が作り直されるので、新しい相手にも読ませておく。
            session.aiPrepare()
          }}
          onSetThinking={(thinking) => session.aiSetThinking(thinking)}
        />
      </aside>
    {/if}

    <!-- 境界のつまみ。position:absolute でフローの外にいるので `.viewport` の寸法には触らない。 -->
    {#if dataPanelOpen}
      <PanelResizer side="left" width={panelWidths.left} {...panelResizeHandlers('left')} />
    {/if}
    {#if sidebarOpen}
      <PanelResizer side="right" width={panelWidths.right} {...panelResizeHandlers('right')} />
    {/if}

    <!-- エラーの札。大きさは持たない(position:absolute)ので `.viewport` の寸法には触らない。出す側は `fail()` の1本だけ。 -->
    <Toast />
  </div>
</div>
