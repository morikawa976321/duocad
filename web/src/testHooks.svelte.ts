/**
 * 自動テスト(scripts/smoke*.mjs)がブラウザの中を見るための穴 `window.__duocad`。常に生やす(ローカル専用)。
 * **キー名は1つも変えない**(`web/scripts/*.mjs` が読む)。読む本の無いキーは置かない(足すときは読む本と一緒に)。下の `$effect` が `ctx` の getter を読み、値が変わるたびに組み直す。
 * **`installTestHooks` は App の `<script>` 最上位(コンポーネント初期化中)で呼ぶ。** `onMount` の中だと `$effect` の持ち主が変わる。
 */
import type { Point2 } from './commands/command'
import type { ConnectionStatus, EdgesPayload, ServerState, SketchState } from './session'
import type { Viewport } from './viewport'

export interface TestHookContext {
  viewport: () => Viewport | null
  status: () => ConnectionStatus
  model: () => ServerState | null
  partBodies: () => ServerState['bodies']
  previewing: () => boolean
  messages: () => string[]
  errorLog: () => string[]
  stateEpoch: () => number
  modeKind: () => string
  sketches: () => SketchState[]
  sketchId: () => string | null
  hoverPoint: () => Point2 | null
  edges: () => Record<string, EdgesPayload>
}

export function installTestHooks(ctx: TestHookContext): void {
  $effect(() => {
    const viewport = ctx.viewport
    const model = ctx.model()
    const edges = ctx.edges()
    ;(window as unknown as Record<string, unknown>).__duocad = {
      ready: ctx.status() === 'open' && model !== null,
      state: model,
      parts: ctx.partBodies(),
      getGeometry: (bodyId: string) => viewport()?.getGeometry(bodyId) ?? null,
      // 選択の正はコア。ここは共有集合の写し。
      selection: model?.selection ?? null,
      // 作業空間(起動中のコマンド・モード)もコアが正(issue #153)。画面はこれに従う。
      command: model?.command ?? null,
      previewing: ctx.previewing(),
      messages: ctx.messages(),
      // エラーはトーストで消えるので控えを渡す。画面に出ている札の文言は `#toasts` の DOM が正。
      errors: ctx.errorLog(),
      projectFace: (bodyId: string, faceIndex: number) => viewport()?.project(bodyId, faceIndex) ?? null,
      frameAll: () => viewport()?.frameAll(),
      // カメラの姿勢と世界座標の投影先。`projectFace` は遮蔽された面に null を返すので、
      // 見えていない側を含む比較(上面と下面のどちらが画面で上か)には使えない。
      cameraPose: () => viewport()?.cameraPose() ?? null,
      // 可変解像度の目標偏差と分割数(見た目の滑らかさは目でしか分からない)。
      viewResolution: () => viewport()?.viewResolution() ?? null,
      // 状態配信を受けた回数。測り直しの往復が終わったかを外から見る唯一の手段。
      stateEpoch: ctx.stateEpoch(),
      // 今のモード(`'idle' | 'sketch-pending' | 'sketch' | 'optimize'`)。`optimizeMode` と `activeSketch`
      // だけでは貼る先待ちが通常モードと同じ見え方になる。
      mode: ctx.modeKind(),
      sketches: ctx.sketches(),
      activeSketch: ctx.sketchId(),
      sketch: ctx.sketches().find((item) => item.sketch_id === ctx.sketchId()) ?? null,
      hoverPoint: ctx.hoverPoint(),
      // 第2引数でスケッチを指定すると通常モードでも射影できる。コマンドを移るとツールバーの高さが変わり
      // 画素は持ち越せないので、同じ世界座標を指し直すのに使う。
      projectSketchPoint: (u: number, v: number, targetSketchId?: string) => {
        const target = targetSketchId ?? ctx.sketchId()
        return target === null ? null : (viewport()?.projectSketchPoint(target, u, v) ?? null)
      },
      // 取り寄せた辺(ボディの ID → 折れ線。カーソルの近くのボディから届く)。
      edges,
      // 実際にその画素でその辺が取れるときだけ座標を返す(辺がまだ届いていなければ null)。
      projectEdge: (bodyId: string, edgeIndex: number) =>
        viewport()?.projectEdge(bodyId, edgeIndex) ?? null,
      // 画面が知っているその辺の連なり(フィレット・面取りの間だけ。届いていなければ null)。
      edgeChain: (bodyId: string, edgeIndex: number) => viewport()?.edgeChain({ bodyId, edgeIndex }) ?? null,
      sketchRebuilds: () => viewport()?.sketchRebuilds() ?? 0,
      drawCalls: () => viewport()?.drawCalls() ?? null,
      renderCount: () => viewport()?.renderCount() ?? null,
      // ホバー強調で今明るくしているもの。
      hoveredRef: () => viewport()?.hoveredRef() ?? null,
    }
  })
}
