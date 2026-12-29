/**
 * スケッチのコマンド定義。状態機械・数値入力・中断は `CommandHost.svelte` の1つを使い回す。
 * 骨格の点(point)引数は、スケッチ平面をクリックして (u,v) を集める第3の集め方。
 *
 * 幽霊はブラウザで描く(`preview: 'local'`): 図形の形はブラウザ側で分かっており、サーバへ送らないので「Escで中断しても文書が変わらない」が構造的に成立する。
 * `sketch_id` はここでは付けない(今どのスケッチモードに居るかで決まる。`App.svelte` が送信時に足す)。
 */
import {
  buildPathArgs,
  isPlaneArgValue,
  pathLike,
  planeFromSelection,
  pickedRefOf,
  positive,
  type ArgValues,
  type CommandDef,
  type CommandVariants,
  type Point2,
} from './command'
import { angleArg, buildMove, copyOptions, isRotateMode, modeOptions, offsetArg } from './moveMode'
import {
  arcFromPoints,
  circleFromPoints,
  ellipseFromPoints,
  lineAngleDeg,
  lineFromPoints,
  lineLength,
  rectFromPoints,
  centerRectFromPoints,
} from './sketchGeometry'

/** 幽霊の組み立ては `../entityKinds` の唯一の表にある(README.md「モジュールとimport境界」)。ここは再エクスポートだけ。 */
export { ghostEntity } from '../entityKinds'

/** 打っていない `fromPoints` の寸法は `undefined`(集めた点から導く合図)。 */
function typed(values: ArgValues, name: string): number | undefined {
  const value = values[name]
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined
}

/** 0 だけを断る寸法(負は逆向き)。もう一方の寸法を打っていない負は、2つの値を見る `build` が断る。 */
function signedDimension(label: string): (value: number) => string | null {
  return (value) => (value === 0 ? `${label}は0以外の値(負は逆向き)` : null)
}

/**
 * 線分。寸法は長さ・角度(度・反時計回り・スケッチ平面のX軸から。`add_arc` と同じ規約)。サーバへ送るのは `p0`/`p1` だけ。
 * 長さと角度を両方打てば終点は待たない(楕円と同じ。始点のクリックで確定する)。
 */
export const ADD_LINE: CommandDef<'add_line'> = {
  id: 'add_line',
  label: '線分',
  buttonId: 'sketch-line',
  title: '始点と終点を指して線分を描く',
  preview: 'local',
  args: [
    { kind: 'point', name: 'p0', label: '始点' },
    {
      kind: 'point',
      name: 'p1',
      label: '終点',
      typedInstead: '長さと角度',
      when: (values) => typed(values, 'length') === undefined || typed(values, 'angle_deg') === undefined,
    },
    {
      kind: 'number',
      name: 'length',
      label: '長さ',
      unit: 'mm',
      inputId: 'sketch-line-length',
      reject: positive('長さ'),
      fromPoints: true,
      // `build` は p0/p1 だけを送るので、長さは名前で引けない(NumberArgSpec.live)。
      live: (args) => {
        const p0 = args.p0 as Point2 | undefined
        const p1 = args.p1 as Point2 | undefined
        return p0 && p1 ? lineLength(p0, p1) : null
      },
    },
    {
      kind: 'number',
      name: 'angle_deg',
      label: '角度',
      unit: '°',
      inputId: 'sketch-line-angle',
      reject: () => null,
      fromPoints: true,
      live: (args) => {
        const p0 = args.p0 as Point2 | undefined
        const p1 = args.p1 as Point2 | undefined
        return p0 && p1 ? lineAngleDeg(p0, p1) : null
      },
    },
  ],
  build(values) {
    const p0 = values.p0 as Point2 | undefined
    const p1 = values.p1 as Point2 | undefined
    const length = typed(values, 'length')
    const angle = typed(values, 'angle_deg')
    if (!p0 || (!p1 && (length === undefined || angle === undefined))) return { ok: false, reason: '2点が要る' }
    // 長さと角度が両方あれば終点の位置は使われない。
    const line = lineFromPoints(p0, p1 ?? p0, length, angle)
    if (line === null) return { ok: false, invalid: true, reason: '長さは0より大きい値' }
    return { ok: true, args: { p0: line.p0, p1: line.p1 } }
  },
}

/** 点。1クリックで置く(引数が点1つだけなので Enter を待たない)。 */
export const ADD_POINT: CommandDef<'add_point'> = {
  id: 'add_point',
  label: '点',
  buttonId: 'sketch-point',
  title: '点を置く',
  preview: 'none',
  args: [{ kind: 'point', name: 'point', label: '位置' }],
  build(values) {
    const point = values.point as Point2 | undefined
    if (!point) return { ok: false, reason: '置く位置をクリックする' }
    return { ok: true, args: { point } }
  },
}

/** 円。直径を打てば円周の点は待たない(中心のクリックで確定する)。 */
export const ADD_CIRCLE: CommandDef<'add_circle'> = {
  id: 'add_circle',
  label: '円',
  buttonId: 'sketch-circle',
  title: '中心と半径で円を描く',
  preview: 'local',
  args: [
    { kind: 'point', name: 'center', label: '中心' },
    {
      kind: 'point',
      name: 'rim',
      label: '円周の1点',
      typedInstead: '直径',
      when: (values) => typed(values, 'diameter') === undefined,
    },
    {
      kind: 'number',
      name: 'diameter',
      label: '直径',
      unit: 'mm',
      inputId: 'sketch-diameter',
      reject: positive('直径'),
      fromPoints: true,
    },
  ],
  build(values) {
    const center = values.center as Point2 | undefined
    const rim = values.rim as Point2 | undefined
    const diameter = typed(values, 'diameter')
    if (!center || (!rim && diameter === undefined)) return { ok: false, reason: '中心と円周の点が要る' }
    // 直径があれば円周の点は使われない。
    const circle = circleFromPoints(center, rim ?? center, diameter)
    if (circle === null) return { ok: false, invalid: true, reason: '直径は0より大きい値' }
    return { ok: true, args: { center: circle.center, diameter: circle.diameter } }
  },
}

/**
 * 楕円。中心 → 1本目の軸の端 → 2本目の軸の長さの3クリック(幾何は `sketchGeometry.ts` の `ellipseFromPoints`)。
 * 寸法を打ってあれば、それで決まる点はもう待たない(横の直径と角度を打てば2点目、縦の直径を打てば3点目が要らない)。
 */
export const ADD_ELLIPSE: CommandDef<'add_ellipse'> = {
  id: 'add_ellipse',
  label: '楕円',
  buttonId: 'sketch-ellipse',
  title: '中心と大きさを決めて楕円を描く',
  preview: 'local',
  args: [
    { kind: 'point', name: 'center', label: '中心' },
    {
      kind: 'point',
      name: 'axis_end',
      label: '1本目の軸の端',
      typedInstead: '横の直径と角度',
      when: (values) => typed(values, 'width') === undefined || typed(values, 'angle') === undefined,
    },
    {
      kind: 'point',
      name: 'via',
      label: '2本目の軸の長さ',
      typedInstead: '縦の直径',
      when: (values) => typed(values, 'height') === undefined,
    },
    {
      kind: 'number',
      name: 'width',
      label: '横の直径',
      unit: 'mm',
      inputId: 'sketch-ellipse-width',
      reject: positive('横の直径'),
      fromPoints: true,
    },
    {
      kind: 'number',
      name: 'height',
      label: '縦の直径',
      unit: 'mm',
      inputId: 'sketch-ellipse-height',
      reject: positive('縦の直径'),
      fromPoints: true,
    },
    {
      kind: 'number',
      name: 'angle',
      label: '角度',
      unit: '°',
      inputId: 'sketch-ellipse-angle',
      reject: () => null,
      fromPoints: true,
    },
  ],
  build(values) {
    const center = values.center as Point2 | undefined
    if (!center) return { ok: false, reason: '中心が要る' }
    const ellipse = ellipseFromPoints(center, values.axis_end as Point2 | undefined, values.via as Point2 | undefined, {
      width: typed(values, 'width'),
      height: typed(values, 'height'),
      angle: typed(values, 'angle'),
    })
    if (ellipse === null) return { ok: false, invalid: true, reason: '縦と横の直径は0より大きい値' }
    return { ok: true, args: ellipse }
  },
}

/**
 * 長方形。指し方は「角」(1点目が角、2点目が対角)か「中心」(1点目が中心、2点目が角)を選ぶ(`add_rectangle` の `anchor`)。
 * 傾きは欄に打つ(空欄は 0)。2点目は傾けた軸の向きに読む。
 */
export const ADD_RECTANGLE: CommandDef<'add_rectangle'> = {
  id: 'add_rectangle',
  label: '長方形',
  buttonId: 'sketch-rectangle',
  title: '角と対角、または中心と角を指して長方形を描く',
  preview: 'local',
  args: [
    {
      kind: 'choice',
      name: 'anchor',
      label: '指し方',
      default: 'corner',
      beforePoints: true,
      options: [
        { value: 'corner', label: '角', buttonId: 'sketch-rect-anchor-corner', title: '角と対角を指す' },
        { value: 'center', label: '中心', buttonId: 'sketch-rect-anchor-center', title: '中心と角を指す' },
      ],
    },
    { kind: 'point', name: 'corner', label: '1つ目の角', when: (values) => values.anchor !== 'center' },
    { kind: 'point', name: 'opposite', label: '対角', when: (values) => values.anchor !== 'center' },
    { kind: 'point', name: 'center', label: '中心', when: (values) => values.anchor === 'center' },
    { kind: 'point', name: 'rim', label: '角', when: (values) => values.anchor === 'center' },
    {
      kind: 'number',
      name: 'width',
      label: '幅',
      unit: 'mm',
      inputId: 'sketch-width',
      reject: signedDimension('幅'),
      fromPoints: true,
      hint: '幅と高さを両方打つと、負の値で逆向きに伸ばせる',
    },
    {
      kind: 'number',
      name: 'height',
      label: '高さ',
      unit: 'mm',
      inputId: 'sketch-height',
      reject: signedDimension('高さ'),
      fromPoints: true,
      hint: '幅と高さを両方打つと、負の値で逆向きに伸ばせる',
    },
    {
      kind: 'number',
      name: 'angle',
      label: '傾き',
      unit: '°',
      inputId: 'sketch-rect-angle',
      reject: () => null,
      fromPoints: true,
      hint: '空欄は0。反時計まわり。幅と高さは傾けた向きに測る',
    },
  ],
  build(values) {
    const centered = values.anchor === 'center'
    const first = (centered ? values.center : values.corner) as Point2 | undefined
    const second = (centered ? values.rim : values.opposite) as Point2 | undefined
    if (!first || !second) return { ok: false, reason: centered ? '中心と角の2点が要る' : '角と対角の2点が要る' }
    const angle = typed(values, 'angle') ?? 0
    if (centered) {
      const rect = centerRectFromPoints(first, second, typed(values, 'width'), typed(values, 'height'), angle)
      if (rect === null) return { ok: false, invalid: true, reason: '幅と高さは0より大きい値' }
      return { ok: true, args: { anchor: 'center', center: rect.center, width: rect.width, height: rect.height, angle } }
    }
    const rect = rectFromPoints(first, second, typed(values, 'width'), typed(values, 'height'), angle)
    if (rect === null) {
      const w = typed(values, 'width')
      const h = typed(values, 'height')
      const negativeAlone = (w === undefined || h === undefined) && ((w ?? 0) < 0 || (h ?? 0) < 0)
      return {
        ok: false,
        invalid: true,
        reason: negativeAlone ? '負の値で逆向きにできるのは幅と高さを両方打ったとき' : '幅と高さは0より大きい値(両方打てば負は逆向き)',
      }
    }
    return { ok: true, args: { corner: rect.corner, width: rect.width, height: rect.height, angle } }
  },
}

/** 円弧。3点目は中心ではなく円弧上の点で、開始角・終了角は始点と終点から決まる。幾何は `sketchGeometry.ts` の `arcFromPoints`。 */
export const ADD_ARC: CommandDef<'add_arc'> = {
  id: 'add_arc',
  label: '円弧',
  buttonId: 'sketch-arc',
  title: '始点・終点・半径で円弧を描く',
  preview: 'local',
  args: [
    { kind: 'point', name: 'p0', label: '始点' },
    { kind: 'point', name: 'p1', label: '終点' },
    { kind: 'point', name: 'via', label: '円弧上の点' },
    {
      kind: 'number',
      name: 'radius',
      label: '半径',
      unit: 'mm',
      inputId: 'sketch-arc-radius',
      reject: positive('半径'),
      fromPoints: true,
    },
  ],
  build(values) {
    const p0 = values.p0 as Point2 | undefined
    const p1 = values.p1 as Point2 | undefined
    const via = values.via as Point2 | undefined
    if (!p0 || !p1 || !via) return { ok: false, reason: '始点・終点・円弧上の点が要る' }
    const arc = arcFromPoints(p0, p1, via, typed(values, 'radius'))
    if (arc === null) return { ok: false, invalid: true, reason: '3点が一直線か、半径が弦の半分より小さい' }
    return {
      ok: true,
      args: {
        center: arc.center,
        radius: arc.radius,
        start_deg: arc.start_deg,
        end_deg: arc.end_deg,
      },
    }
  },
}

/** SVGの図形をいま開いているスケッチへ足す。引数はパスだけ(`scale` は単位の合わないSVG用の逃げ道で、常に出すと毎回1.0と打つ欄が増える。`catalog` の `ws=False`)。 */
export const IMPORT_SVG: CommandDef<'import_svg'> = {
  // id == サーバのコマンド名 == ログのverb名。
  id: 'import_svg',
  label: 'SVG読み込み',
  buttonId: 'sketch-import-svg',
  title: 'SVGの図形をスケッチへ取り込む',
  preview: 'none',
  args: [
    {
      kind: 'text',
      name: 'path',
      label: 'SVG',
      inputId: 'sketch-svg-path',
      placeholder: 'logo',
      reject: pathLike('SVGのパス'),
    },
  ],
  build: buildPathArgs('.svg'),
}

/**
 * スケッチを作る(「スケッチ」を押して貼る先をクリックする2手)。
 * 分類は `sketch` だが `sketch_id` を取らず、まだどのスケッチも開いていない状態(スケッチモードの貼る先待ち `sketch-pending`)で走る唯一のverb。
 * 反復(`pattern_*`)の裏返しで、`App.svelte` の送信経路は `needsSketchId`(features.ts)と下の `runsOutsideSketch` で捌く。
 *
 * 基準平面のボタンは置かない(UI指針1「実物をクリックできるものにボタンを作らない」)。
 * 面・スケッチに貼るときの `build` は `{}` を返す: 参照を引数に入れると対象集合の指定方法が2つになる(サーバは `sketch.plane_from_selection` で選択から取り、2つなら `SelectionAmbiguous`)。
 */
export const SKETCH_CREATE: CommandDef<'sketch_create'> = {
  id: 'sketch_create',
  label: 'スケッチ',
  buttonId: 'sketch-create',
  title: '平面か面を指してスケッチを始める',
  preview: 'none',
  // 引数名 `target` はWSに載る名前(`base_plane`)とわざと変えてある: 値は「基準平面名」か「面は選択にある」で、`base_plane` だと後者が嘘になる。
  args: [{ kind: 'plane', name: 'target', label: 'スケッチを貼る先' }],
  build(values) {
    const plane = values.target
    if (!isPlaneArgValue(plane)) return { ok: false, reason: '貼る先が決まっていない' }
    return { ok: true, args: planeFromSelection(plane) ? {} : { base_plane: plane } }
  },
}

/**
 * オフセット平面にスケッチを作る。貼る先の指し方は `SKETCH_CREATE` と同じだが `distance` を持つので Enter が要る。
 * 別verbなのは、`sketch_create` に足すとその即適用まで変わるため(`duocad/sketch.py` の `sketch_create` docstring)。
 */
export const SKETCH_CREATE_OFFSET: CommandDef<'sketch_create_offset'> = {
  id: 'sketch_create_offset',
  label: 'スケッチ(オフセット平面)',
  buttonId: 'sketch-create-offset',
  title: '基準平面から離した平面にスケッチを始める',
  preview: 'none',
  args: [
    // 引数名 `target` は `SKETCH_CREATE` と同じ理由。
    { kind: 'plane', name: 'target', label: '基準となる平面' },
    {
      kind: 'number',
      name: 'distance',
      label: 'オフセット距離', short: '距離',
      unit: 'mm',
      inputId: 'sketch-create-offset-distance',
      reject: () => null,
    },
  ],
  build(values) {
    const plane = values.target
    const distance = values.distance
    if (!isPlaneArgValue(plane)) return { ok: false, reason: '基準となる平面が決まっていない' }
    if (typeof distance !== 'number') return { ok: false, reason: 'オフセット距離が数値でない' }
    return {
      ok: true,
      args: planeFromSelection(plane) ? { distance } : { base_plane: plane, distance },
    }
  },
}

/** スケッチモードの貼る先待ち(`sketch-pending`)のツールバー。`App.svelte` が `startCommandId` でどちらかを起動済みにして入る。 */
export const SKETCH_PENDING_COMMANDS: CommandDef[] = [SKETCH_CREATE, SKETCH_CREATE_OFFSET]

/** そのverbがまだどのスケッチも開いていない状態で走るか(`sketch_id` を足さずに送るか)。`needsSketchId`(features.ts)の裏返し。導出せず列挙なので、新しいスケッチverbの既定は `sketch_id` 付きのまま。 */
export function runsOutsideSketch(verb: string): boolean {
  return verb === SKETCH_CREATE.id || verb === SKETCH_CREATE_OFFSET.id
}

/**
 * スケッチの点・辺の平行移動 / 回転 / 複製。対象はコアの選択から取る。
 * どのスケッチかは選んだ参照が持つので `sketch_id` を取らない(`runsWithoutSketchId`)。
 * 複製するか・並進か回転かの既定は `move_body` と同じ。回転軸は無い(2Dなので常に平面の法線。`duocad/verbs/move_sketch.py`)。中心は省略可で、既定はコアが決める(対象の代表点の平均)。
 */
export const MOVE_SKETCH_ENTITIES: CommandDef<'move_sketch_entities'> = {
  id: 'move_sketch_entities',
  label: '動かす',
  buttonId: 'sketch-move',
  title: '点・辺を並進・回転で動かす',
  // 幽霊の対象は引数に無いので、`App.svelte` が同じ選択集合から導く(`ghostSources`)。
  preview: 'local',
  args: [
    {
      kind: 'selection',
      name: 'target',
      label: '動かす点・辺',
      shapeKind: 'sketch_entity',
      min: 1,
      max: null,
    },
    { kind: 'choice', name: 'copy', label: '元の図形', options: copyOptions('sketch-move'), default: 'move' },
    { kind: 'choice', name: 'mode', label: '動かし方', options: modeOptions('sketch-move'), default: 'translate' },
    { kind: 'number', ...offsetArg('dx', 'sketch-move', () => null) },
    { kind: 'number', ...offsetArg('dy', 'sketch-move', () => null) },
    {
      kind: 'pick',
      name: 'center_entity',
      label: '回転中心の点', short: '回転中心',
      target: 'sketchPoint',
      datum: true,
      buttonId: 'sketch-move-center',
      optional: true,
      when: isRotateMode,
    },
    { kind: 'number', ...angleArg('sketch-move') },
  ],
  build(values) {
    return buildMove(values, {
      missingTarget: (given) => (((given.target ?? []) as unknown[]).length === 0 ? '点も辺も選ばれていない' : null),
      axes: ['dx', 'dy'],
      zeroReason: 'X・Yのどちらかに移動量を打つ',
      rotateArgs: (angle, given) => {
        // 中心は参照のまま送る: 点の座標を出す規則(`point` 省略なら最初の点)はコアの `_point_of` が正で、数値に潰すと規則が2つになる。
        const center = pickedRefOf(given.center_entity)
        return { ok: true, args: { mode: 'rotate', angle, ...(center === null ? {} : { center_entity: center }) } }
      },
    })
  },
}

/**
 * スケッチ図形の鏡映複製。軸は既存の線分を1本クリックして指す。
 * 軸は共有選択集合を経由しない別チャンネル(`PickArgSpec`)で受ける: 載せると `require_sketch_entities` が軸の線分まで対象に数え、画面の件数と結果が食い違う。
 * 軸の既定は無いので、対象が揃うと軸のピックが開く。対象を選び直せるのは修飾キー付きクリックがピックへ行かないから(`App.svelte` の `onSketchPick`)。
 * 幽霊はサーバが文書を変えずに計算する(`preview_mirror_sketch_entities`)。対象は何個でも選べるので確定はEnter(`needsEnter`)。
 */
export const MIRROR_SKETCH_ENTITIES: CommandDef<'mirror_sketch_entities'> = {
  id: 'mirror_sketch_entities',
  label: '鏡映複製',
  buttonId: 'sketch-mirror',
  title: '図形を線分を軸に鏡映して複製する',
  preview: 'server',
  args: [
    {
      kind: 'selection',
      name: 'target',
      label: '鏡映する図形',
      shapeKind: 'sketch_entity',
      wholeEntities: true,
      min: 1,
      max: null,
    },
    {
      kind: 'pick',
      name: 'axis',
      label: '鏡映軸の線分', short: '鏡映軸',
      target: 'sketchEntity',
      datum: true,
      buttonId: 'sketch-mirror-axis',
    },
  ],
  build(values) {
    const targets = (values.target ?? []) as unknown[]
    if (targets.length === 0) return { ok: false, reason: '点も辺も選ばれていない' }
    // 参照のまま送る(`move_sketch_entities` の中心と同じ)。
    const axis = pickedRefOf(values.axis)
    if (axis === null) return { ok: false, reason: '鏡映軸の線分が指されていない' }
    return { ok: true, args: { axis } }
  },
}

/**
 * 選んだ複数の領域を、へこみに沿って包む単一の領域線を同じスケッチへ足す。
 * R(追従半径)と d(オフセット)はどちらも既定 0 mm で、R = d = 0 なら選択領域の和集合そのもの。R は幅 2R 未満の隙間とへこみを埋め、d は正で外へ・負で内へ動かす。
 * 結果が1つの領域にならないときはコアが個数を添えて拒む(確定時のみ、トーストで見える)。入力中の幽霊はサーバが文書を変えずに計算し(`preview_envelope_regions`)、分裂している間は警告色。
 * 対象の領域は選択から取り、`sketch_id` は選んだ領域が持つ(`runsWithoutSketchId`)。
 */
export const ENVELOPE_REGIONS: CommandDef<'envelope_regions'> = {
  id: 'envelope_regions',
  label: '包む',
  buttonId: 'sketch-envelope',
  title: '選んだ領域を包む1つの領域線を足す',
  preview: 'server',
  args: [
    {
      kind: 'selection',
      name: 'regions',
      label: '包む領域',
      shapeKind: 'region',
      min: 1,
      max: null,
    },
    {
      kind: 'number',
      name: 'radius',
      label: '埋める半径',
      hint: '幅が半径の2倍より狭い隙間とへこみを埋める',
      unit: 'mm',
      inputId: 'sketch-envelope-radius',
      reject: (value) => (value < 0 ? '埋める半径は 0 以上' : null),
      default: 0,
    },
    {
      kind: 'number',
      name: 'offset',
      label: '広げる量',
      hint: '正で外へ・負で内へ動かす',
      unit: 'mm',
      inputId: 'sketch-envelope-offset',
      reject: () => null,
      default: 0,
    },
  ],
  build(values) {
    const regions = (values.regions ?? []) as unknown[]
    const radius = values.radius
    const offset = values.offset
    if (regions.length === 0) return { ok: false, reason: '領域が選ばれていない' }
    if (typeof radius !== 'number') return { ok: false, reason: '埋める半径が数値でない' }
    if (typeof offset !== 'number') return { ok: false, reason: '広げる量が数値でない' }
    return { ok: true, args: { radius, offset } }
  },
}

/** 投影の「辺・面 / ボディ」。ボタンは「投影」1つで、ボディを選ぶ側は `project_outline` を起動し直す。 */
const PROJECT_VARIANTS: CommandVariants = {
  label: '選ぶ単位',
  options: [
    { id: 'project_to_sketch', label: '辺・面', buttonId: 'sketch-project-parts', title: '選んだ辺・面をそのまま写す' },
    { id: 'project_outline', label: 'ボディ', buttonId: 'sketch-project-bodies', title: '選んだボディの外形(影の境界)を写す' },
  ],
}

/**
 * 選んだソリッドの辺(1本ずつ)と面(外周と穴のループ)を、編集中のスケッチの平面へ写した図形として足す(Fusion の「投影」)。
 * 起動中はスケッチの中身の代わりにソリッドの面・辺を指す(`App.svelte` の `solidPickInSketch`)。写した図形は普通の図形で、
 * 元の形に追従しない。入力中の幽霊はサーバが文書を変えずに計算する(`preview_project_to_sketch`)。
 */
export const PROJECT_TO_SKETCH: CommandDef<'project_to_sketch'> = {
  id: 'project_to_sketch',
  label: '投影',
  buttonId: 'sketch-project',
  title: 'ボディの辺・面か、ボディの外形をスケッチ平面に投影する',
  variants: PROJECT_VARIANTS,
  preview: 'server',
  args: [
    {
      kind: 'selection',
      name: 'targets',
      label: '写す辺・面',
      shapeKind: 'edge',
      kinds: ['edge', 'face'],
      min: 1,
      max: null,
    },
  ],
  build(values) {
    const targets = (values.targets ?? []) as unknown[]
    if (targets.length === 0) return { ok: false, reason: '写す辺・面が選ばれていない' }
    return { ok: true, args: {} }
  },
}

/**
 * 選んだボディを、編集中のスケッチの平面の法線方向から見た外形(影の境界。外周と貫通した穴)を図形として足す。
 * 面をクリックするとそのボディを指す(`shapeKind: 'body'`。`grain.ts`)。ボタンは持たず、投影の「ボディ」で入る。
 */
export const PROJECT_OUTLINE: CommandDef<'project_outline'> = {
  id: 'project_outline',
  label: '外形を投影',
  buttonId: 'sketch-project-outline',
  title: 'ボディの外形をスケッチ平面に投影する',
  hidden: true,
  variants: PROJECT_VARIANTS,
  preview: 'server',
  args: [
    {
      kind: 'selection',
      name: 'bodies',
      label: '外形を写すボディ',
      shapeKind: 'body',
      min: 1,
      max: null,
    },
  ],
  build(values) {
    const bodies = (values.bodies ?? []) as unknown[]
    if (bodies.length === 0) return { ok: false, reason: 'ボディが選ばれていない' }
    return { ok: true, args: {} }
  },
}

/** そのverbがスケッチモードの中で走るのに `sketch_id` を取らないか(どのスケッチかは選んだ参照 `{sketch, entity, point}` / `{sketch, index}` が持つ)。`runsOutsideSketch` の隣。導出せず列挙。 */
export function runsWithoutSketchId(verb: string): boolean {
  return verb === MOVE_SKETCH_ENTITIES.id || verb === MIRROR_SKETCH_ENTITIES.id || verb === ENVELOPE_REGIONS.id
}

/**
 * 何も描かないコマンド(スケッチモードの既定)。既定でないと、描くコマンドが常に点を待ち、領域を狙ったクリックが図形の頂点になる。
 * 確定が成功するとここへ戻る(`CommandHost.svelte` の `commandSucceeded()`)。
 */
export const SELECT_IN_SKETCH: CommandDef = {
  id: 'select_in_sketch',
  label: '選ぶ',
  buttonId: 'sketch-select',
  title: '領域や図形をクリックして選ぶ',
  // 領域を直接クリックして選べるのでボタンは出さない。Escや確定後はここへ戻る。
  hidden: true,
  preview: 'none',
  args: [],
  build: () => ({ ok: false, reason: '領域をクリックして選ぶ(図形を描くなら上のボタン)' }),
}

/** スケッチモードのツールバー。既定は「選ぶ」。 */
export const SKETCH_COMMANDS: CommandDef[] = [
  SELECT_IN_SKETCH,
  ADD_LINE,
  ADD_CIRCLE,
  ADD_ELLIPSE,
  ADD_RECTANGLE,
  ADD_ARC,
  ADD_POINT,
  MOVE_SKETCH_ENTITIES,
  MIRROR_SKETCH_ENTITIES,
  ENVELOPE_REGIONS,
  PROJECT_TO_SKETCH,
  PROJECT_OUTLINE,
  IMPORT_SVG,
]
export const DEFAULT_SKETCH_COMMAND_ID = SELECT_IN_SKETCH.id
