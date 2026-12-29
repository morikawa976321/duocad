/**
 * 鋭い辺を選択(issue #316)—— verb ではなく選択の編集。文書もログも変えない。
 * 角度(度)を入れて Enter を押すと、見えているソリッドのうち二面角(2つの面のなす角。凸でも凹でも箱の角は 90°、滑らかな継ぎ目は 180°)が
 * その角度より鋭い辺を全部選ぶ。選択は置き換わり、そのまま `fillet` / `chamfer` へ渡せる。空欄は 180(滑らかでない辺すべて)。
 * 「より鋭い」なので 90 を入れても箱の角(ちょうど 90°)は選ばれない。選ぶなら 91 以上。
 * 送るのは `{cmd:'select_sharp_edges', angle, client_op}`、返事は選択の変更イベント(`App.svelte` の `handleState` が見て、選択を残して無起動へ戻す)。
 * 角度の範囲はコアの `selection.select_sharp_edges` の写し。
 */
import type { CommandDef } from './command'

export const SELECT_SHARP_EDGES: CommandDef<'select_sharp_edges'> = {
  id: 'select_sharp_edges',
  label: '鋭い辺を選択',
  buttonId: 'select-sharp-edges',
  title: '二面角が指定の角度より鋭い辺を全部選ぶ',
  preview: 'none',
  args: [
    {
      kind: 'number',
      name: 'angle',
      label: 'この角度より鋭い(空欄は180)', short: '角度',
      unit: '°',
      inputId: 'select-sharp-edges-angle',
      default: 180,
      reject: (value) => (value > 0 && value <= 180 ? null : '角度は0より大きく180以下(箱の角は90、滑らかな継ぎ目は180)'),
      hint: '2つの面のなす角。箱の角は90°、面取りの切り口は135°。空欄は180(滑らかでない辺すべて)。90を入れても箱の角は選ばれない(91以上)',
    },
  ],
  build(values) {
    const angle = values.angle
    if (typeof angle !== 'number') return { ok: false, reason: '角度が数値でない' }
    return { ok: true, args: { angle } }
  },
}
