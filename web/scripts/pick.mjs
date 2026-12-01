/**
 * 射影 → 画面座標 → クリック(実機検査が共有する「指す」手)。
 *
 * rect の取得と射影は同じ `page.evaluate` の中で行う: `getBoundingClientRect()` を単体で返すと
 * DOMRect のプロパティは構造化複製に乗らず `rect.left` が undefined になる(SMOKE_TESTING.md「環境」)。
 * 画素は持ち越さず、押す直前に射影し直す: ツールバーの行が変わるとビューポートの高さ=射影が動く
 * (SMOKE_TESTING.md「座標」)。
 *
 * 「その視点で最初に射影できた面」を選ぶ手(`pickAnyFace`)はここに置かない: 検査が視点に暗黙依存する。
 * 対象は法線や寸法で名指しする(SMOKE_TESTING.md)。
 */
import { fail } from './args.mjs'
import { waitFrames } from './browser.mjs'

/**
 * `window.__duocad[kind](...args)` の画面座標(ページ絶対)。射影できなければ null。
 * `kind` は `projectSketchPoint` / `projectFace` / `projectEdge`。
 */
export async function screenOf(page, kind, ...args) {
  return page.evaluate(
    (name, params) => {
      const rect = document.querySelector('.viewport').getBoundingClientRect()
      const position = window.__duocad[name](...params)
      return position ? { x: position.x + rect.left, y: position.y + rect.top } : null
    },
    kind,
    args,
  )
}

/** ページ座標をクリックする。`modifier` は押しながらのキー(`Shift` / `Control`)。 */
export async function clickAt(page, at, { modifier = null } = {}) {
  if (modifier) await page.keyboard.down(modifier)
  await page.mouse.click(at.x, at.y)
  if (modifier) await page.keyboard.up(modifier)
}

/**
 * スケッチ平面の (u,v) の画面座標。`sketchId` を渡すと通常モードでも取れる(省略時は今のスケッチ)。
 * `settle` は射影の前に2フレーム待つ(ツールバーの行が変わると、即クリックは狙いと違う場所を押す)。
 */
export async function sketchPointAt(page, u, v, { sketchId = null, settle = false } = {}) {
  if (settle) await waitFrames(page, 2)
  return sketchId === null
    ? screenOf(page, 'projectSketchPoint', u, v)
    : screenOf(page, 'projectSketchPoint', u, v, sketchId)
}

/**
 * 平らな面を法線の向きで名指す(戻り値は面の添字。形が届くまで待ち、無ければ失敗)。
 * `at` を渡すと、重心の `at.axis` 成分(0/1/2)が `at.value` の面に絞る。複数あれば面積最大。
 */
export async function planarFace(page, bodyId, normal, { at = null, timeout = 30000 } = {}) {
  try {
    const handle = await page.waitForFunction(
      (id, direction, where) => {
        const faces = window.__duocad.getGeometry(id)?.faces ?? []
        const matches = faces.filter(
          (face) =>
            face.kind === 'plane' &&
            face.normal[0] * direction[0] + face.normal[1] * direction[1] + face.normal[2] * direction[2] > 0.9 &&
            (where === null || Math.abs(face.centroid[where.axis] - where.value) < 1e-6),
        )
        if (matches.length === 0) return null
        return matches.reduce((best, face) => (face.area > best.area ? face : best)).index
      },
      { timeout, polling: 50 },
      bodyId,
      normal,
      at,
    )
    return await handle.jsonValue()
  } catch {
    fail(`ボディ ${bodyId} に法線 ${JSON.stringify(normal)} の平らな面が無い`)
  }
}
