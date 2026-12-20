/**
 * 選択の粒度 —— 起動中のコマンドが、指した部分ではなくその持ち主(ボディ・スケッチの図形)ごとに効くか。
 *
 * 層をまたぐ契約: コアは面・辺・頂点からボディを逆引きして効かせ(`selection.require_bodies` / `require_deletable`)、
 * スケッチの点からは図形を逆引きして効かせる(`require_deletable`・`mirror_sketch_entities`・反復の `entities`)。
 * そういうコマンドの起動中に画面が面や点をそのまま選ぶと、光っているものと効くものが食い違う。
 * 起動中は人のクリックと、起動したときの選択を、持ち主の参照へ畳む(`App.svelte`)。
 */
import { bodyRef, refKey, refKind, sketchEntityRef, type CommandDef, type PickTarget } from './command'
import type { SelectionRef, ShapeRef, SketchEntityRef } from '../session'

export interface SelectionGrain {
  /** 面・辺・頂点をボディの参照へ畳む(選択引数の `shapeKind` が `'body'`)。 */
  body: boolean
  /** スケッチの点を図形の参照へ畳む(`entities` 引数か、選択引数の `wholeEntities`)。 */
  entity: boolean
  /**
   * 閉曲線の点だけを図形の参照へ畳む。閉曲線の点は動かせず、選んで使うのは点の位置を読むコマンド(選択引数の
   * `readsPoints`)だけなので、その起動中のほかは常に畳む。
   */
  path: boolean
}

export const NO_GRAIN: SelectionGrain = { body: false, entity: false, path: true }

export function grainOf(command: CommandDef | null): SelectionGrain {
  const args = command?.args ?? []
  return {
    body: args.some((spec) => spec.kind === 'selection' && spec.shapeKind === 'body'),
    entity: args.some(
      (spec) => spec.kind === 'entities' || (spec.kind === 'selection' && spec.wholeEntities === true),
    ),
    path: !args.some((spec) => spec.kind === 'selection' && spec.readsPoints === true),
  }
}

/**
 * ホバーの粒度。次の素のクリックで入るものに揃える: 直接ピックを待っている間はそのピックの単位(鏡映面の「面を選ぶ」は
 * 面1枚、ブーリアンのターゲットはボディ、鏡映軸・分割のスケッチは線まるごと)、それ以外は選択の粒度。
 */
export function hoverGrainOf(grain: SelectionGrain, pick: PickTarget | null): SelectionGrain {
  return {
    body: pick === 'body' || (grain.body && pick !== 'face'),
    entity: pick === 'sketchEntity' || (grain.entity && pick !== 'sketchPoint'),
    path: grain.path && pick !== 'sketchPoint',
  }
}

/** その図形の種別(見つからなければ undefined)。呼び出し側が配信されたスケッチから引く。 */
export type EntityKindOf = (sketchId: string, entityId: string) => string | undefined

/**
 * 参照を粒度の持ち主へ畳む。点の図形の点は畳まない: 図形そのものが点で、コアは `point` の無い参照を
 * `point: 'cx'` へ書き直す(`selection._as_point_of_point_entity`)ので、畳むと画面の鍵とコアの鍵が食い違う。
 */
export function foldRef(ref: SelectionRef, grain: SelectionGrain, kindOf: EntityKindOf): SelectionRef {
  const kind = refKind(ref)
  if (grain.body && (kind === 'face' || kind === 'edge' || kind === 'vertex')) return bodyRef((ref as ShapeRef).body)
  if ((grain.entity || grain.path) && kind === 'sketch_entity') {
    const item = ref as SketchEntityRef
    if ((item.point ?? null) === null) return ref
    const entityKind = kindOf(item.sketch, item.entity)
    const folds = entityKind === 'path' || (grain.entity && entityKind !== 'point')
    if (folds) return sketchEntityRef(item.sketch, item.entity, null)
  }
  return ref
}

/**
 * 矩形に入ったスケッチの図形を選択に入れるか。閉曲線は区間が1本でもまるごと入れば図形全体の参照で来るので、点を図形へ
 * 畳む間は点だけの当たりを捨てる(畳むと、端が1つ入っただけで閉曲線全体が選ばれる)。
 */
export function boxTakes(ref: SketchEntityRef, grain: SelectionGrain, kindOf: EntityKindOf): boolean {
  return ref.point === null || kindOf(ref.sketch, ref.entity) !== 'path' || !(grain.path || grain.entity)
}

/**
 * 点を直接待つ引数(回転の中心)が、押した図形を受け取れるか。ほかの図形は、線の途中を押すとコアが最初の点を使うが、
 * 閉曲線には最初の点が無く、点の無い参照を渡すとコアが断る。
 */
export function pointPickTakes(ref: SketchEntityRef, kindOf: EntityKindOf): boolean {
  return ref.point !== null || kindOf(ref.sketch, ref.entity) !== 'path'
}

/** 並びを畳み、同じ持ち主を1つにする(最初に現れた順。コアの `require_bodies` と同じ)。 */
export function foldRefs(
  refs: readonly SelectionRef[],
  grain: SelectionGrain,
  kindOf: EntityKindOf,
): SelectionRef[] {
  const seen = new Set<string>()
  const folded: SelectionRef[] = []
  for (const ref of refs) {
    const next = foldRef(ref, grain, kindOf)
    const key = refKey(next)
    if (seen.has(key)) continue
    seen.add(key)
    folded.push(next)
  }
  return folded
}
