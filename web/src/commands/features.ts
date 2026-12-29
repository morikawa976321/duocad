/**
 * フィーチャのコマンド定義。`duocad/server.py` の `FEATURE_COMMANDS` に開いた口へ引数の集め方を書くだけ(コアには何も足していない)。
 *
 * 対象集合(領域・辺)はサーバへ送らない。サーバ側の `Session` が自分の選択集合から取る(`selection.require_*`)。
 * 選択引数の定義(`kind: 'selection'`)が残るのは、人がまだ選んでいないことを画面に出し、辺のピッキングを起動するため(`CommandHost` の `onWants`)。
 * スケッチの図形(反復の対象)は、共有選択集合のうち編集中スケッチの図形から `entities` 引数として渡る(`App.svelte` の `selectedEntities`)。
 *
 * 反復にはサーバのプレビューを出さない(変わるのはスケッチの図形でソリッドではない)。幽霊はブラウザだけで描き、規則はコアの写し(docs/contracts/verbs.md)。
 */
import {
  pickedRefOf,
  positive,
  refKind,
  type ArgValues,
  type CommandDef,
  type Point2,
  type SelectionArgSpec,
} from './command'
import { angleArg, buildMove, copyOptions, isRotateMode, modeOptions, offsetArg } from './moveMode'
import type { SelectionRef } from '../session'
import { evaluateExpression } from '../expression'

/** 1以上の整数だけを通す(個数。コアの `verbs/pattern.py` の `is_positive_int` と同じ判定)。 */
function count(label: string, least: number): (value: number) => string | null {
  return (value) => {
    if (!Number.isInteger(value)) return `${label}は整数`
    return value >= least ? null : `${label}は${least}以上`
  }
}

/** 打った値が数値でありさえすればよい引数(移動量は0も負も正当)。 */
function finite(label: string): (value: number) => string | null {
  return (value) => (Number.isFinite(value) ? null : `${label}は数値`)
}

/** 選択引数が空なら理由を返す。値は送らず、「まだ選んでいない」を画面に出すためだけ。 */
function missingSelection(values: ArgValues, name: string, label: string): string | null {
  return ((values[name] ?? []) as SelectionRef[]).length === 0 ? `${label}が選ばれていない` : null
}

/**
 * ボディごとに効く選択引数(コアの `selection.require_bodies` が面・辺・頂点からボディを逆引きする)。
 * `shapeKind: 'body'` が起動中のクリックをボディの参照へ畳む印(`grain.ts`)。面・辺・頂点も `kinds` に残すのは、
 * AI が選んだ部分の参照も対象に数えるため(コアはどれからでも同じボディを指す)。
 */
const BODY_SELECTION: Pick<SelectionArgSpec, 'shapeKind' | 'kinds'> = {
  shapeKind: 'body',
  kinds: ['body', 'face', 'edge', 'vertex'],
}

/**
 * 押し出し(verb `extrude`)。スケッチ編集中は閉領域、通常モードはソリッドの面か領域を選ぶ2つの定義を作る
 * (サーバは選択の種別で分岐し、混在は断る。通常モードの領域は 2026-10-18 本人決定。docs/DESIGN_DECISIONS.md)。
 * 結果(join/cut/new)は人に選ばせる: 既定の join に落ちると「切り取るつもりで足した」が黙って通る。
 * 面の距離は外向きが正(削るには負)。領域の距離は0だけが無効。
 * テーパー角は正で太る・負で細る(Fusion と同じ符号)。0 のときは送らない(テーパーの無い押し出しと同じ args になる)。
 */
function makeExtrude(kind: 'region' | 'face'): CommandDef {
  const isFace = kind === 'face'
  const selectionName = isFace ? 'faces' : 'regions'
  const selectionLabel = isFace ? '押し出す面・領域' : '押し出す領域'
  return {
    id: 'extrude',
    label: '押し出す',
    buttonId: 'extrude',
    title: '選んだ領域・面を距離だけ押し出す',
    preview: 'server',
    handle: { kind: 'extrude', arg: 'distance', targets: selectionName },
    args: [
      isFace
        ? { kind: 'selection', name: selectionName, label: selectionLabel, shapeKind: 'face', kinds: ['face', 'region'], min: 1, max: null }
        : { kind: 'selection', name: selectionName, label: selectionLabel, shapeKind: 'region', min: 1, max: null },
      {
        kind: 'number',
        name: 'distance',
        label: isFace ? '距離' : '距離(正=スケッチの表側)', short: '距離',
        unit: 'mm',
        inputId: 'distance',
        hint: isFace ? '面は正=外向き / 負=削る' : undefined,
        reject: (value) => (value === 0 ? (isFace ? '距離が0(面は正=外向き / 負=削る)' : '距離が0(形が変わらない)') : null),
      },
      {
        kind: 'number',
        name: 'taper',
        label: 'テーパー角',
        unit: '°',
        inputId: 'extrude-taper',
        hint: '正=太る / 負=細る',
        default: 0,
        reject: (value) => (Math.abs(value) <= 89 ? null : 'テーパー角は-89以上89以下'),
      },
      {
        kind: 'choice',
        name: 'mode',
        label: '結果',
        options: [
          { value: 'join', label: '結合', buttonId: 'extrude-mode-join' },
          { value: 'cut', label: '切り取り', buttonId: 'extrude-mode-cut' },
          { value: 'new', label: '新規ボディ', buttonId: 'extrude-mode-new' },
        ],
      },
    ],
    build(values) {
      const empty = missingSelection(values, selectionName, isFace ? '面か領域' : '領域')
      const distance = values.distance
      const taper = values.taper
      const mode = values.mode
      if (empty !== null) return { ok: false, reason: empty }
      // コアの `selection.require_extrude_targets` と同じ断り方を先に出す(押せるのにサーバで断られる、をなくす)
      const targets = (values[selectionName] ?? []) as SelectionRef[]
      const regions = targets.filter((ref) => refKind(ref) === 'region')
      if (regions.length > 0 && regions.length < targets.length) return { ok: false, invalid: true, reason: '面と領域は一緒に押し出せない' }
      if (new Set(regions.map((ref) => ('sketch' in ref ? ref.sketch : ''))).size > 1) {
        return { ok: false, invalid: true, reason: '別々のスケッチの領域は一緒に押し出せない' }
      }
      if (typeof distance !== 'number') return { ok: false, reason: '距離が数値でない' }
      if (typeof taper !== 'number') return { ok: false, reason: 'テーパー角が数値でない' }
      if (typeof mode !== 'string') return { ok: false, reason: '結果が選ばれていない' }
      return { ok: true, args: taper === 0 ? { distance, mode } : { distance, taper, mode } }
    },
  }
}

/** スケッチモードの押し出し(閉領域を選ぶ)。 */
export const EXTRUDE_REGIONS: CommandDef = makeExtrude('region')

/** 通常モードの押し出し(ソリッドの面を選ぶ。同一平面・同一ボディなら何枚でも。または1つのスケッチの領域)。 */
export const EXTRUDE_FACES: CommandDef = makeExtrude('face')

/**
 * 回転体(verb `revolve`)。スケッチ編集中に閉領域を選び、軸をスケッチの x / y 軸か同じスケッチの線分から選ぶ。
 * 線分は共有選択に入れずピックで指す(`MIRROR_SKETCH_ENTITIES` の軸と同じ。選択に入れると領域の選択と混ざる)。
 * 角度は既定 360 で、負なら逆向き。両側(`symmetric`)は画面からは送らない(コアの既定 false)。
 */
export const REVOLVE: CommandDef<'revolve'> = {
  id: 'revolve',
  label: '回転体',
  buttonId: 'revolve',
  title: '領域を軸のまわりに回して立体にする',
  preview: 'server',
  args: [
    { kind: 'selection', name: 'regions', label: '回す領域', shapeKind: 'region', min: 1, max: null },
    {
      kind: 'choice',
      name: 'axis',
      label: '回転軸',
      options: [
        { value: 'x', label: 'x軸', buttonId: 'revolve-axis-x' },
        { value: 'y', label: 'y軸', buttonId: 'revolve-axis-y' },
        // この値はサーバへ行かない(`axis` は x / y のみ)。`axis_line` を出す印で、配信に `axis_line` があれば欄へ戻る。
        { value: 'line', label: '線分を選ぶ', buttonId: 'revolve-axis-line', sends: null, impliedBy: 'axis_line' },
      ],
    },
    {
      kind: 'pick',
      name: 'axis_line',
      label: '回転軸の線分', short: '線分',
      target: 'sketchEntity',
      datum: true,
      buttonId: 'revolve-axis-line-pick',
      when: (values) => values.axis === 'line',
    },
    {
      kind: 'number',
      name: 'angle',
      label: '角度(負=逆向き)', short: '角度',
      unit: '°',
      inputId: 'revolve-angle',
      default: 360,
      reject: (value) => (value !== 0 && Math.abs(value) <= 360 ? null : '角度は0より大きく360以下(負は逆向き)'),
    },
    {
      kind: 'choice',
      name: 'mode',
      label: '結果',
      options: [
        { value: 'join', label: '結合', buttonId: 'revolve-mode-join' },
        { value: 'cut', label: '切り取り', buttonId: 'revolve-mode-cut' },
        { value: 'new', label: '新規ボディ', buttonId: 'revolve-mode-new' },
      ],
    },
  ],
  build(values) {
    const empty = missingSelection(values, 'regions', '領域')
    if (empty !== null) return { ok: false, reason: empty }
    const axisKind = values.axis
    if (typeof axisKind !== 'string') return { ok: false, reason: '回転軸が選ばれていない' }
    const angle = values.angle
    const mode = values.mode
    if (typeof angle !== 'number') return { ok: false, reason: '角度が数値でない' }
    if (typeof mode !== 'string') return { ok: false, reason: '結果が選ばれていない' }
    if (axisKind === 'line') {
      // 参照のまま送る(鏡映の軸と同じ)。線分であることの検査はコアに任せる。
      const line = pickedRefOf(values.axis_line)
      if (line === null) return { ok: false, reason: '回転軸の線分が指されていない' }
      return { ok: true, args: { axis_line: line, angle, mode } }
    }
    return { ok: true, args: { axis: axisKind, angle, mode } }
  },
}

/** 始点のずらし(`shifts`)の欄の文字列を整数の並びへ。空白かカンマ区切り。読めなければ null。 */
export function parseShifts(text: string): number[] | null {
  const parts: string[] = []
  let depth = 0
  let part = ''
  for (const char of text) {
    if (char === '(' || char === '（') depth += 1
    else if (char === ')' || char === '）') depth -= 1
    if (depth < 0) return null
    if (depth === 0 && /[\s,，、]/.test(char)) {
      if (part !== '') parts.push(part)
      part = ''
    } else part += char
  }
  if (depth !== 0) return null
  if (part !== '') parts.push(part)
  const values = parts.map((part) => {
    const result = evaluateExpression(part)
    return result.ok ? result.value : NaN
  })
  return values.every(Number.isInteger) ? values : null
}

/**
 * ロフト(verb `loft`)。通常モードで、別々のスケッチの領域を**つなぐ順に**選ぶ(共有選択は追加順を保ち、コアはその順で使う)。
 * スケッチ編集中に出さないのは、編集中は開いているスケッチの領域しか指せないため(`viewport.regionPickTargets`)。
 * 起動中は領域だけが指せる(`App.svelte` の `pickKinds`)。収束点の「指す」を押している間だけ、スケッチの点も当たる。
 * 収束点(`start_point` / `end_point`)は共有選択に入れずピックで指す(回転体の軸と同じ別チャンネル。点の図形のほか、
 * 線分の端・円や円弧の中心など図形の点ならどれでもよい。断面と同じ平面の点はコアが断る)。断面1つと点1つでもロフトになる。
 * 始点のずらし(`shifts`)は断面の数と同じ個数の整数をカンマ区切りで打つ(空欄はずらさない)。
 */
export const LOFT: CommandDef<'loft'> = {
  id: 'loft',
  label: 'ロフト',
  buttonId: 'loft',
  title: '複数の断面をつないで立体にする',
  preview: 'server',
  args: [
    { kind: 'selection', name: 'regions', label: 'つなぐ断面(順に)', shapeKind: 'region', min: 1, max: null },
    {
      kind: 'choice',
      name: 'mode',
      label: '結果',
      options: [
        { value: 'join', label: '結合', buttonId: 'loft-mode-join' },
        { value: 'cut', label: '切り取り', buttonId: 'loft-mode-cut' },
        { value: 'new', label: '新規ボディ', buttonId: 'loft-mode-new' },
      ],
    },
    { kind: 'pick', name: 'start_point', label: '始端を収束させる点', short: '始端の点', target: 'sketchPoint', datum: true, buttonId: 'loft-start-point', optional: true },
    { kind: 'pick', name: 'end_point', label: '終端を収束させる点', short: '終端の点', target: 'sketchPoint', datum: true, buttonId: 'loft-end-point', optional: true },
    {
      kind: 'text',
      name: 'shifts',
      label: '始点のずらし(断面ごと)', short: 'ずらし',
      inputId: 'loft-shifts',
      placeholder: '0, 1, 0',
      optional: true,
      remember: false,
      reject: (value) => (parseShifts(value) === null ? '始点のずらしは整数をカンマ区切りで' : null),
      toShared: (value) => {
        const shifts = parseShifts(value)
        return shifts === null || shifts.length === 0 ? undefined : shifts
      },
    },
  ],
  build(values) {
    const regions = (values.regions ?? []) as SelectionRef[]
    const start = pickedRefOf(values.start_point)
    const end = pickedRefOf(values.end_point)
    // 断面2つか、断面1つと収束点(コアの `loft_regions` と同じ条件。断面0は選択引数の min が止める)。
    if (regions.length + (start === null ? 0 : 1) + (end === null ? 0 : 1) < 2) {
      return { ok: false, reason: '断面をもう1つ選ぶか、収束点を指す(断面1つなら点が要る)' }
    }
    const mode = values.mode
    if (typeof mode !== 'string') return { ok: false, reason: '結果が選ばれていない' }
    // 指していない点は引数ごと送らない(省略は「収束させない」)。
    const points = { ...(start === null ? {} : { start_point: start }), ...(end === null ? {} : { end_point: end }) }
    const text = typeof values.shifts === 'string' ? values.shifts.trim() : ''
    if (text === '') return { ok: true, args: { mode, ...points } }
    const shifts = parseShifts(text)
    if (shifts === null) return { ok: false, invalid: true, reason: '始点のずらしは整数をカンマ区切りで' }
    if (shifts.length !== regions.length) {
      return { ok: false, invalid: true, reason: `始点のずらしは断面の数(${regions.length})だけ並べる` }
    }
    return { ok: true, args: { mode, ...points, shifts } }
  },
}

/**
 * フィレット。半径は1つで全辺に効く。
 * OCCTのフィレットは例外を投げず `IsDone()=False` で失敗し、半径に対して単調でない(§7。r=10.0 失敗 / r=10.5 成功)。
 * コアが例外へ変換し、`App.svelte` が選択を保持したまま打った値を戻す。
 */
export const FILLET: CommandDef<'fillet'> = {
  id: 'fillet',
  label: 'フィレット',
  buttonId: 'fillet',
  title: '選んだ辺を丸める',
  preview: 'server',
  handle: { kind: 'fillet', arg: 'radius', targets: 'edges' },
  args: [
    { kind: 'selection', name: 'edges', label: 'フィレットする辺', shapeKind: 'edge', min: 1, max: null },
    {
      kind: 'number',
      name: 'radius',
      label: '半径',
      unit: 'mm',
      inputId: 'fillet-radius',
      reject: positive('半径'),
    },
  ],
  build(values) {
    const empty = missingSelection(values, 'edges', '辺')
    const radius = values.radius
    if (empty !== null) return { ok: false, reason: empty }
    if (typeof radius !== 'number') return { ok: false, reason: '半径が数値でない' }
    return { ok: true, args: { radius } }
  },
}

/** 面取り。フィレットと同じ集め方。 */
export const CHAMFER: CommandDef<'chamfer'> = {
  id: 'chamfer',
  label: '面取り',
  buttonId: 'chamfer',
  title: '選んだ辺を斜めに落とす',
  preview: 'server',
  args: [
    { kind: 'selection', name: 'edges', label: '面取りする辺', shapeKind: 'edge', min: 1, max: null },
    {
      kind: 'number',
      name: 'distance',
      label: '長さ',
      unit: 'mm',
      inputId: 'chamfer-distance',
      reject: positive('長さ'),
    },
  ],
  build(values) {
    const empty = missingSelection(values, 'edges', '辺')
    const distance = values.distance
    if (empty !== null) return { ok: false, reason: empty }
    if (typeof distance !== 'number') return { ok: false, reason: '長さが数値でない' }
    return { ok: true, args: { distance } }
  },
}

/** シェル(中空化)。選んだ面を抜き、外形から内側へ同じ厚さの壁を残す。面を選ばない閉じた中空は無い(コアも断る)。 */
export const SHELL_BODY: CommandDef<'shell_body'> = {
  id: 'shell_body',
  label: 'シェル',
  buttonId: 'shell-body',
  title: '選んだ面を抜いて中を空洞にする',
  preview: 'server',
  args: [
    { kind: 'selection', name: 'faces', label: '抜く面', shapeKind: 'face', min: 1, max: null },
    {
      kind: 'number',
      name: 'thickness',
      label: '厚さ',
      unit: 'mm',
      inputId: 'shell-thickness',
      reject: positive('厚さ'),
    },
  ],
  build(values) {
    const empty = missingSelection(values, 'faces', '面')
    const thickness = values.thickness
    if (empty !== null) return { ok: false, reason: empty }
    if (typeof thickness !== 'number') return { ok: false, reason: '厚さが数値でない' }
    return { ok: true, args: { thickness } }
  },
}

/**
 * オフセット(`offset_faces`)。選んだ面を外向き法線へ距離だけ動かし、隣の面はそれぞれ自分の曲面のまま伸縮して付いてくる
 * (押し出しと違い、斜めの隣・曲面・丸めの隣も付いてくる。曲面も選べる)。正で太る、負で痩せる。
 * 端の壁の外面と内面を一緒に選ぶと、サーバが端ごと引き伸ばす(距離は外面が外へ出る量。docs/FACE_EDIT.md「端ごと引き伸ばす」)。
 */
export const OFFSET_FACES: CommandDef<'offset_faces'> = {
  id: 'offset_faces',
  label: 'オフセット',
  buttonId: 'offset-faces',
  title: '選んだ面を距離だけ動かす',
  preview: 'server',
  args: [
    { kind: 'selection', name: 'faces', label: '動かす面', shapeKind: 'face', min: 1, max: null },
    {
      kind: 'number',
      name: 'distance',
      label: '距離(正=肉が増える/穴は細くなる)', short: '距離',
      unit: 'mm',
      inputId: 'offset-faces-distance',
      hint: '端の壁の外面と内面を一緒に選ぶと、壁を厚くせず端ごと引き伸ばす(距離は外面が外へ出る量)',
      reject: (value) => (value === 0 ? '距離が0では面が動かない' : null),
    },
  ],
  build(values) {
    const empty = missingSelection(values, 'faces', '面')
    const distance = values.distance
    if (empty !== null) return { ok: false, reason: empty }
    if (typeof distance !== 'number') return { ok: false, reason: '距離が数値でない' }
    return { ok: true, args: { distance } }
  },
}

/**
 * 面の削除(`delete_faces`)。選んだ面を消し、周りの面をそれぞれ自分の曲面のまま延ばして閉じる(フィレット・面取り・穴・ボスを消す)。
 * 丸めの面は1クリックでつながった丸め全体が選ばれる(`App.svelte` の `faceChainCommand`。verb は選ばれた面だけを消す)。
 * ボディそのものを消すのは「削除する」(`DELETE_SELECTION`)。
 */
export const DELETE_FACES: CommandDef<'delete_faces'> = {
  id: 'delete_faces',
  label: '面の削除',
  buttonId: 'delete-faces',
  title: '選んだ面を削除して周りの面で閉じる',
  preview: 'server',
  args: [{ kind: 'selection', name: 'faces', label: '削除する面', shapeKind: 'face', min: 1, max: null }],
  build(values) {
    const empty = missingSelection(values, 'faces', '面')
    if (empty !== null) return { ok: false, reason: empty }
    return { ok: true, args: {} }
  },
}

/**
 * ねじ(`thread`)。全周の円筒面を1つ選び、山形を3つから選び、隙間は空欄なら既定(山形と、面が軸か穴かでサーバが決める)。
 * 推奨の範囲は山形の選択肢の表示に出す(範囲の外でも確定はでき、サーバが警告のトーストを出す)。上限はピッチで決まるのでサーバが断る。
 */
export const THREAD: CommandDef<'thread'> = {
  id: 'thread',
  label: 'ねじ',
  buttonId: 'thread',
  title: '円筒面にねじ山を刻む',
  preview: 'server',
  args: [
    { kind: 'selection', name: 'faces', label: '全周の円筒面', shapeKind: 'face', surfaceKinds: ['cylinder_full'], min: 1, max: 1 },
    {
      kind: 'choice',
      name: 'profile',
      label: '山形',
      options: [
        { value: 'trapezoid30', label: '30°台形(穴は0.18〜0.20mm)', title: '穴に使うときの推奨の隙間は 0.18〜0.20 mm', buttonId: 'thread-profile-trapezoid30' },
        { value: 'trapezoid45', label: '45°台形(穴は0.11〜0.13mm)', title: '穴に使うときの推奨の隙間は 0.11〜0.13 mm', buttonId: 'thread-profile-trapezoid45' },
      ],
    },
    {
      kind: 'number',
      name: 'clearance',
      label: '隙間',
      unit: 'mm',
      inputId: 'thread-clearance',
      optional: true,
      hint: '空欄なら既定(山形と、軸か穴かで決まる。軸は 0)',
      reject: (value) => (value >= 0 ? null : '隙間は0以上'),
    },
  ],
  build(values) {
    const empty = missingSelection(values, 'faces', '全周の円筒面')
    const profile = values.profile
    const clearance = values.clearance
    if (empty !== null) return { ok: false, reason: empty }
    if (typeof profile !== 'string') return { ok: false, reason: '山形が選ばれていない' }
    if (clearance !== undefined && typeof clearance !== 'number') return { ok: false, reason: '隙間が数値でない' }
    return { ok: true, args: clearance === undefined ? { profile } : { profile, clearance } }
  },
}

/**
 * ソリッドブーリアン。ターゲットはボディ1つを直接ピック(`PickArgSpec`)、ツールは選択(複数)。
 * ターゲットのピックをツール選択より前に置く(`args` の並びが `firstMissingArg` の順序)。ターゲットを選択に入れると `require_bodies` でツールとロールが混ざる。
 * 先に選んであったボディをターゲットに指したら、そのボディはツールの選択から外れる(`PickArgSpec.excludesFrom`)。
 */
export const BOOLEAN_BODY: CommandDef<'boolean_body'> = {
  id: 'boolean_body',
  label: 'ブーリアン',
  buttonId: 'boolean-body',
  title: 'ボディどうしを結合・切り取り・交差する',
  preview: 'server',
  args: [
    {
      kind: 'pick',
      name: 'target_ref',
      label: 'ターゲットボディ', short: 'ターゲット',
      target: 'body',
      buttonId: 'boolean-body-target',
      excludesFrom: 'tools',
    },
    {
      kind: 'selection',
      name: 'tools',
      label: 'ツールボディ', short: 'ツール',
      ...BODY_SELECTION,
      min: 1,
      max: null,
    },
    {
      kind: 'choice',
      name: 'mode',
      label: '演算',
      options: [
        { value: 'union', label: '結合', buttonId: 'boolean-body-union' },
        { value: 'cut', label: '切り取り', buttonId: 'boolean-body-cut' },
        { value: 'intersect', label: '交差', buttonId: 'boolean-body-intersect' },
      ],
    },
    {
      kind: 'choice',
      name: 'keep_tool',
      label: 'ツール', short: '元のツール',
      options: [
        { value: 'remove', label: '削除', buttonId: 'boolean-body-tool-remove', sends: false },
        { value: 'keep', label: '残す', buttonId: 'boolean-body-tool-keep', sends: true },
      ],
      default: 'remove',
    },
  ],
  build(values) {
    const target = pickedRefOf(values.target_ref)
    if (target === null) return { ok: false, reason: 'ターゲットボディが指されていない' }
    const empty = missingSelection(values, 'tools', 'ツールボディ')
    const mode = values.mode
    if (empty !== null) return { ok: false, reason: empty }
    if (typeof mode !== 'string') return { ok: false, reason: '演算が選ばれていない' }
    // 消す(既定)は送らない: 引数の無い今までの呼び出しと同じ形にする。
    return { ok: true, args: values.keep_tool === 'keep' ? { target_ref: target, mode, keep_tool: true } : { target_ref: target, mode } }
  },
}

/** 矩形反復。`nx`/`ny` は元を含めた個数(コアの契約)。`sketch_id` は `App.svelte` が送信時に足す。 */
export const PATTERN_RECTANGULAR: CommandDef<'pattern_rectangular'> = {
  id: 'pattern_rectangular',
  label: '矩形反復',
  buttonId: 'pattern-rectangular',
  title: '図形を縦横に並べて複製する',
  // 変わるのはスケッチの図形でソリッドではないので、サーバの投機実行は形が変わったBodyを返さない(`duocad/catalog.py` の note)。複製の座標は `entityKinds.ts` の表が出す。
  preview: 'local',
  args: [
    { kind: 'entities', name: 'entities', label: '反復する図形', min: 1 },
    {
      kind: 'number',
      name: 'dx',
      label: 'X間隔',
      unit: 'mm',
      inputId: 'pattern-dx',
      reject: () => null, // 0 は「その方向には並べない」で正当
      default: 0,
    },
    {
      kind: 'number',
      name: 'dy',
      label: 'Y間隔',
      unit: 'mm',
      inputId: 'pattern-dy',
      reject: () => null,
      default: 0,
    },
    {
      kind: 'number',
      name: 'nx',
      label: 'X個数',
      unit: '個',
      inputId: 'pattern-nx',
      reject: count('X個数', 1),
      default: 1,
    },
    {
      kind: 'number',
      name: 'ny',
      label: 'Y個数',
      unit: '個',
      inputId: 'pattern-ny',
      reject: count('Y個数', 1),
      default: 1,
    },
  ],
  build(values) {
    const entities = (values.entities ?? []) as string[]
    const dx = values.dx
    const dy = values.dy
    const nx = values.nx
    const ny = values.ny
    if (entities.length === 0) return { ok: false, reason: '図形が選ばれていない' }
    if (
      typeof dx !== 'number' ||
      typeof dy !== 'number' ||
      typeof nx !== 'number' ||
      typeof ny !== 'number'
    ) {
      return { ok: false, reason: '間隔と個数が数値でない' }
    }
    if (dx === 0 && dy === 0 && nx * ny > 1) {
      return { ok: false, invalid: true, reason: '間隔が両方0(複製が元と重なる)' }
    }
    // 片方向だけ間隔0で個数が2以上だと、その方向の1つ目の複製が元と重なる(コアが断る)。
    if (dx === 0 && nx > 1) return { ok: false, invalid: true, reason: 'X間隔が0でX個数が2以上(複製が元と重なる。X間隔を0以外にするかX個数を1にする)' }
    if (dy === 0 && ny > 1) return { ok: false, invalid: true, reason: 'Y間隔が0でY個数が2以上(複製が元と重なる。Y間隔を0以外にするかY個数を1にする)' }
    if (nx === 1 && ny === 1) return { ok: false, reason: 'X個数かY個数を2以上にする(1×1は反復にならない)' }
    return { ok: true, args: { entities, dx, dy, nx, ny } }
  },
}

/**
 * 円形反復。全周(360度)は `360/count`、全周未満は `total_angle/(count-1)` の場合分けをコアが持つ
 * (全周を `count-1` で割ると最後の複製が最初と重なる)。UIは角度と個数をそのまま渡す。
 * 回転中心はスケッチ平面上のクリック(点引数)。中心と図形の中心が一致するとコアが ValueError。
 */
export const PATTERN_CIRCULAR: CommandDef<'pattern_circular'> = {
  id: 'pattern_circular',
  label: '円形反復',
  buttonId: 'pattern-circular',
  title: '図形を中心のまわりに並べて複製する',
  // 回転中心を置くクリックの前から幽霊が出る(`CommandHost` が待っている点をポインタ位置で仮に埋める)。
  preview: 'local',
  args: [
    { kind: 'entities', name: 'entities', label: '反復する図形', min: 1 },
    { kind: 'point', name: 'center', label: '回転中心' },
    {
      kind: 'number',
      name: 'count',
      label: '個数',
      unit: '個',
      inputId: 'pattern-count',
      reject: count('個数', 2),
    },
    {
      kind: 'number',
      name: 'total_angle',
      label: '全角度',
      unit: '°',
      inputId: 'pattern-angle',
      default: 360,
      reject: (value) =>
        value > 0 && value <= 360 ? null : '全角度は 0より大きく360以下',
    },
  ],
  build(values) {
    const entities = (values.entities ?? []) as string[]
    const center = values.center as Point2 | undefined
    const total = values.count
    const angle = values.total_angle
    if (entities.length === 0) return { ok: false, reason: '図形が選ばれていない' }
    if (!center) return { ok: false, reason: '回転中心が要る' }
    if (typeof total !== 'number' || typeof angle !== 'number') {
      return { ok: false, reason: '個数と角度が数値でない' }
    }
    return { ok: true, args: { entities, center, count: total, total_angle: angle } }
  },
}

/**
 * ボディの平行移動 / 回転 / 複製。対象はボディ単位で選ぶ(`BODY_SELECTION`)。
 * 元のボディは「移す」、動かし方は「並進」が既定(選び違えても undo 1回で戻り、形は壊れない。`ChoiceArgSpec.default`)。
 *
 * 回転軸は共有選択集合に入れず別チャンネル(`kind: 'pick'`)で指す: 入れると `require_bodies` が軸にした辺のボディまで動かす対象に数える。
 * 軸はまっすぐな辺か原点の軸をクリックで指す。画面だけの選択肢(X/Y/Z のボタン)は置かない: 共有引数に無い状態を画面が持つと、
 * AI が数値の軸(`axis_dir` + `axis_point`)を置いたときに画面の選択が残り、原点の軸で送り直して位置を上書きする。
 * 中心は省略可で、既定はコアが決める(対象の合成重心)。軸のピックは角度より前に置く(`args` の並びが `firstMissingArg` の順序)。
 */
export const MOVE_BODY: CommandDef<'move_body'> = {
  id: 'move_body',
  label: '動かす',
  buttonId: 'move-body',
  title: 'ボディを並進・回転で動かす',
  // 形は変わらず位置だけが変わるので、届いているメッシュを dx/dy/dz だけずらして半透明で重ねる。元の実体は隠さない(移動前後を並べて見せる)。
  preview: 'local',
  args: [
    {
      kind: 'selection',
      name: 'target',
      label: '動かすボディ',
      ...BODY_SELECTION,
      min: 1,
      max: null,
    },
    { kind: 'choice', name: 'copy', label: '元のボディ', options: copyOptions('move-body'), default: 'move' },
    { kind: 'choice', name: 'mode', label: '動かし方', options: modeOptions('move-body'), default: 'translate' },
    { kind: 'number', ...offsetArg('dx', 'move-body', finite('X')) },
    { kind: 'number', ...offsetArg('dy', 'move-body', finite('Y')) },
    { kind: 'number', ...offsetArg('dz', 'move-body', finite('Z')) },
    {
      kind: 'pick',
      name: 'axis_edge',
      label: '回転軸にする辺か原点の軸', short: '回転軸',
      target: 'edge',
      datum: true,
      buttonId: 'move-body-axis',
      when: isRotateMode,
    },
    {
      kind: 'pick',
      name: 'center_vertex',
      label: '回転中心の頂点', short: '回転中心',
      target: 'vertex',
      datum: true,
      buttonId: 'move-body-center',
      // 省略時の中心はコアが決める(`axis_edge` だけなら辺が乗る直線そのもの)。
      optional: true,
      when: isRotateMode,
    },
    { kind: 'number', ...angleArg('move-body') },
  ],
  build(values) {
    return buildMove(values, {
      missingTarget: (given) => missingSelection(given, 'target', '動かすボディ'),
      axes: ['dx', 'dy', 'dz'],
      zeroReason: 'X・Y・Zのどれかに移動量を打つ',
      rotateArgs: (angle, given) => {
        // 軸は参照のまま送る: 辺が乗る直線を厳密に出せるのはコアだけ(ブラウザの持つのは折れ線)。原点の軸もコアが解く。
        const axis = pickedRefOf(given.axis_edge)
        if (axis === null) return { ok: false, reason: '回転軸にする辺か原点の軸が指されていない' }
        const center = pickedRefOf(given.center_vertex)
        // 指していない中心は引数ごと送らない(既定の合成重心はコアが決める)。
        return {
          ok: true,
          args: { mode: 'rotate', angle, axis_edge: axis, ...(center === null ? {} : { center_vertex: center }) },
        }
      },
    })
  },
}

/**
 * ボディの鏡映複製。常に複製を作る。鏡映面は基準平面(XY/XZ/YZ)か、既存の平らな面1つのクリック(`plane_face`)。
 * 面は共有選択集合を経由しない別チャンネル(`PickArgSpec`)で受ける: 同じ集合に載せると `require_bodies` が鏡に使った面のボディまで複製する。
 * 面のピックは「面を選ぶ」を押した後だけ開く(`when`)ので、3択で済む人の選択クリックは吸われない。
 */
export const MIRROR_BODY: CommandDef<'mirror_body'> = {
  id: 'mirror_body',
  label: '鏡映複製',
  buttonId: 'mirror-body',
  title: 'ボディを面に対して鏡映して複製する',
  preview: 'server',
  args: [
    {
      kind: 'selection',
      name: 'target',
      label: '鏡映するボディ',
      ...BODY_SELECTION,
      min: 1,
      max: null,
    },
    {
      kind: 'choice',
      name: 'base_plane',
      label: '鏡映面',
      options: [
        { value: 'XY', label: 'XY', buttonId: 'mirror-body-xy' },
        { value: 'XZ', label: 'XZ', buttonId: 'mirror-body-xz' },
        { value: 'YZ', label: 'YZ', buttonId: 'mirror-body-yz' },
        // この値はサーバへ行かない(`base_plane` は XY/XZ/YZ のみ)。`plane_face` を出す印で、`build` が読み替える。
        { value: 'face', label: '面', title: '平らな面を指す', buttonId: 'mirror-body-face', sends: null, impliedBy: 'plane_face' },
      ],
    },
    {
      kind: 'pick',
      name: 'plane_face',
      label: '鏡映面にする面', short: '指した面',
      target: 'face',
      datum: true,
      buttonId: 'mirror-body-plane-face',
      when: (values) => values.base_plane === 'face',
    },
  ],
  build(values) {
    const empty = missingSelection(values, 'target', '鏡映するボディ')
    if (empty !== null) return { ok: false, reason: empty }
    const basePlane = values.base_plane
    if (typeof basePlane !== 'string') return { ok: false, reason: '鏡映面が選ばれていない' }
    if (basePlane === 'face') {
      // 参照のまま送る(`move_body` の軸と同じ)。
      const face = pickedRefOf(values.plane_face)
      if (face === null) return { ok: false, reason: '鏡映面にする面が指されていない' }
      return { ok: true, args: { plane_face: face } }
    }
    return { ok: true, args: { base_plane: basePlane } }
  },
}

/**
 * ボディを平面で切って分ける。切る平面は基準平面(XY/XZ/YZ)・既存の平らな面1つ(`plane_face`)・スケッチの線1本(`sketch_id`。その線のスケッチの平面。`sketchEntity` のピックは点を待たない)。
 * 面・図形は共有選択集合を経由しない別チャンネル(`PickArgSpec`)で受ける(鏡映面と同じ理由: 載せると切る平面に使った面のボディまで割られる)。
 * 残す側(`keep`)は法線の向く側を正とする。確定前の姿はサーバの投機実行で出す(切った後の形)。
 */
export const SPLIT_BODY: CommandDef<'split_body'> = {
  id: 'split_body',
  label: 'ボディ分割',
  buttonId: 'split-body',
  title: 'ボディを平面で切って分ける',
  preview: 'server',
  args: [
    {
      kind: 'selection',
      name: 'target',
      label: '割るボディ',
      ...BODY_SELECTION,
      min: 1,
      max: null,
    },
    {
      kind: 'choice',
      name: 'base_plane',
      label: '切る平面',
      options: [
        { value: 'XY', label: 'XY', buttonId: 'split-body-xy' },
        { value: 'XZ', label: 'XZ', buttonId: 'split-body-xz' },
        { value: 'YZ', label: 'YZ', buttonId: 'split-body-yz' },
        // この2つはサーバへ行かない(`base_plane` は XY/XZ/YZ のみ)。`plane_face` / `sketch_id` を出す印で、`build` が読み替える。
        { value: 'face', label: '面', title: '平らな面を指す', buttonId: 'split-body-face', sends: null, impliedBy: 'plane_face' },
        { value: 'sketch', label: 'スケッチ', title: 'スケッチの線を1本指す', buttonId: 'split-body-sketch', sends: null, impliedBy: 'sketch_id' },
      ],
    },
    {
      kind: 'pick',
      name: 'plane_face',
      label: '切る平面にする面', short: '指した面',
      target: 'face',
      datum: true,
      buttonId: 'split-body-plane-face',
      when: (values) => values.base_plane === 'face',
    },
    {
      kind: 'pick',
      name: 'sketch_id',
      label: '切る平面のスケッチ(線を1本指す)', short: 'スケッチ',
      target: 'sketchEntity',
      buttonId: 'split-body-sketch-pick',
      when: (values) => values.base_plane === 'sketch',
    },
    {
      kind: 'choice',
      name: 'keep',
      label: '残す側',
      options: [
        { value: 'both', label: '両側', buttonId: 'split-body-keep-both' },
        {
          value: 'positive',
          label: '法線の側',
          title: '法線 = 切る平面に垂直な向き。その向きの側を残す',
          buttonId: 'split-body-keep-positive',
        },
        { value: 'negative', label: '反対側', buttonId: 'split-body-keep-negative' },
      ],
    },
  ],
  build(values) {
    const empty = missingSelection(values, 'target', '割るボディ')
    if (empty !== null) return { ok: false, reason: empty }
    const basePlane = values.base_plane
    if (typeof basePlane !== 'string') return { ok: false, reason: '切る平面が選ばれていない' }
    const keep = values.keep
    if (typeof keep !== 'string') return { ok: false, reason: '残す側が選ばれていない' }
    if (basePlane === 'face') {
      const face = pickedRefOf(values.plane_face)
      if (face === null) return { ok: false, reason: '切る平面にする面が指されていない' }
      return { ok: true, args: { plane_face: face, keep } }
    }
    if (basePlane === 'sketch') {
      // 図形の参照のまま送る(スケッチの平面の解決はコア。revolve の `axis_line` と同じ)。
      const figure = pickedRefOf(values.sketch_id)
      if (figure === null) return { ok: false, reason: '切る平面のスケッチの図形が指されていない' }
      return { ok: true, args: { sketch_id: figure, keep } }
    }
    return { ok: true, args: { base_plane: basePlane, keep } }
  },
}

/**
 * 削除。通常モードでもスケッチモードでも同じ1つ(コアの verb が1つで、`selection.require_deletable` がボディ由来と図形の両方を1回で畳むため)。
 * `SOLID_FEATURE_COMMANDS` と `commands/sketch.ts` の一覧の両方へ入れる。
 *
 * `kinds` に `region` を入れないのはコアが領域を削除できないから(`duocad/verbs/delete.py`)。
 * コアが食える種別は全部入れる: 絞ると画面が数え落としたボディまで消え、「1個」と言いながら2個消える。
 * 領域は対象の数に数えず、混ざっていても削除は止まらない(`require_deletable` が領域だけ黙って無視する)。領域だけを選んだときはコアが拒否する。
 * 引数は対象だけで、選び終わりは人がEnter(またはボタンの押し直し)で言う(`needsEnter` が `max: null` で真)。
 */
export const DELETE_SELECTION: CommandDef<'delete'> = {
  id: 'delete',
  label: '削除する',
  buttonId: 'delete',
  title: '選んだものを削除する(Delete)',
  preview: 'none',
  args: [
    {
      kind: 'selection',
      name: 'target',
      label: '削除するボディ・図形',
      shapeKind: 'body',
      kinds: ['body', 'face', 'edge', 'vertex', 'sketch_entity'],
      wholeEntities: true,
      min: 1,
      max: null,
    },
  ],
  build(values) {
    const empty = missingSelection(values, 'target', '削除するボディ・図形')
    if (empty !== null) return { ok: false, reason: empty }
    return { ok: true, args: {} }
  },
}

/** 通常モードのフィーチャ一覧。反復はスケッチの図形が対象なのでここには入らない。 */
export const SOLID_FEATURE_COMMANDS: CommandDef[] = [
  EXTRUDE_FACES,
  FILLET,
  CHAMFER,
  SHELL_BODY,
  OFFSET_FACES,
  DELETE_FACES,
  THREAD,
  BOOLEAN_BODY,
  MOVE_BODY,
  MIRROR_BODY,
  SPLIT_BODY,
  LOFT,
  DELETE_SELECTION,
]

/** スケッチモードで足すぶん。押し出しは領域版(同じ id `extrude`・ボタン `#extrude`)。 */
export const SKETCH_FEATURE_COMMANDS: CommandDef[] = [
  EXTRUDE_REGIONS,
  REVOLVE,
  PATTERN_RECTANGULAR,
  PATTERN_CIRCULAR,
  DELETE_SELECTION,
]

/** そのverbがスケッチの図形を対象にするか(`sketch_id` を足して送る必要があるか)。`category` では分けられない: 反復は `entities` を引数で受ける唯一のフィーチャ。 */
export function needsSketchId(verb: string): boolean {
  return verb === PATTERN_RECTANGULAR.id || verb === PATTERN_CIRCULAR.id
}
