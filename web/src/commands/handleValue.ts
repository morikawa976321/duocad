/**
 * 押し出し・フィレットの操作中に出す矢印のハンドル(issue #356)の、コマンド側の取り決め。
 * 矢印の置き場と向きはビューポート(`featureHandle.ts`)、数値欄への書き込みは `CommandHost.svelte` の `setHandleValue`。
 */
import type { SelectionRef } from '../session'

/** 矢印を出すコマンドの種類。置き場の求め方と値の規則が種類ごとに違う。 */
export type FeatureHandleKind = 'extrude' | 'fillet'

/** コマンド定義に書く矢印の宣言。`arg` は数値引数、`targets` は置き場を決める選択引数の名前。 */
export interface FeatureHandleDef {
  kind: FeatureHandleKind
  arg: string
  targets: string
}

/** ビューポートへ渡す、いま出す矢印。`value` は数値欄が空・読めないとき null(置き場は値0として扱う)。 */
export interface FeatureHandleSpec {
  kind: FeatureHandleKind
  targets: readonly SelectionRef[]
  value: number | null
}

/** ドラッグで決まる値の小数の桁数。断面の位置の欄(`BrowserPanel.svelte` の `formatPosition`)と同じ。 */
const HANDLE_VALUE_DECIMALS = 2
const HANDLE_VALUE_SCALE = 10 ** HANDLE_VALUE_DECIMALS
/** 同・刻み[mm]。フィレットの半径はこれより小さくしない。 */
export const HANDLE_VALUE_STEP = 1 / HANDLE_VALUE_SCALE

/**
 * 掴んだときの値 `start` から、矢印の値が増える向きへ `delta`[mm] 動かしたときの値。値を変えないなら null。
 * 押し出しの距離は0にしない(コアが断る)。0に丸まる間は null を返して前の値に留め、0を越えれば符号が変わる。
 * フィレットの半径は正だけなので、刻みより小さくなる所では刻みに留める。
 */
export function draggedHandleValue(kind: FeatureHandleKind, start: number, delta: number): number | null {
  const raw = start + delta
  if (!Number.isFinite(raw)) return null
  // `+ 0` は -0 を 0 にする(欄に「-0」と出さない)。
  const rounded = Math.round(raw * HANDLE_VALUE_SCALE) / HANDLE_VALUE_SCALE + 0
  if (kind === 'extrude') return rounded === 0 ? null : rounded
  return Math.max(rounded, HANDLE_VALUE_STEP)
}

/** 矢印で決めた値を数値欄の文字列へ。 */
export function formatHandleValue(value: number): string {
  return String(Number(value.toFixed(HANDLE_VALUE_DECIMALS)))
}
