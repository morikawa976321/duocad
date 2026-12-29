# スケッチ入力・コマンド引数・ゴースト・グリッドの契約

スケッチを描く入力(クリックと打鍵の両対応)、コマンドの引数仕様(ピック引数・条件付き必須・`fromPoints`)、ホバー強調とスナップ、ローカル幽霊、スケッチ中のグリッド追従、長方形の角度について、ソースから読めない不変条件・依存禁止・罠。
**いまの挙動の正はコードとテスト**。画面と操作の判断は [../UI.md](../UI.md)、グリッドは [../VIEWPORT.md](../VIEWPORT.md)。画面ピックの当たり判定は ui-selection-viewport.md。

---

## コマンド引数仕様(`web/src/commands/command.ts` / `CommandHost.svelte`)

- **`ArgSpecCommon.when?: (values) => boolean`**(条件付き必須)と **`PickArgSpec`**(`kind:'pick'`, `target: PickTarget`(`'edge'|'vertex'|'face'|'body'|'sketchPoint'|'sketchEntity'`), `buttonId`, `optional?`)。値は `SelectionRef` 1つ(edge/vertex/face は `{body, kind, index}`、body は `{body, kind}`、sketchPoint は `{sketch, entity, point}`、sketchEntity は `{sketch, entity}`)。`argApplies` / `pickedRefOf` / `pickedLabel` は `command.ts` の1箇所。ボタン id は `buttonId`(指した中身はこのボタンの文字に出る)、外すボタンは `<buttonId>-clear`。
  - **`when` は肯定形で書く**(`values.mode === 'rotate'`)。`values` は「いま集まっている値」で確定値ではなく、`!== 'translate'` と書くとモード選択前から回転側の引数を要求し始める。
  - **`ArgSpecCommon` に足した種別は必ず `argSatisfied` / `promptFor` / `liveArgs` の3箇所を通る**。呼び出し側で `spec.when?.(values)` を書き直さない(`argApplies` を使う)。
  - 省略できるピックは `firstMissingArg` が指さない。人がボタン(空のうちは「＋名前」)で構える(`armedPick`)のが唯一の入口で、外すボタンが既定へ戻す手。
  - **`needsEnter` は `pick` を「即適用の側」に数える**(対象を1つだけ指すので終わりが機械に分かる)。ピックだけのコマンドは即適用になる。意図しないなら how(数値・選択肢)を足す。点の指し方を選ぶだけの選択肢は `beforePoints`(`default` を持つ)にすると how に数えず、即適用のまま。即適用になる顔ぶれは `tests/test_ui_command_wiring.py::test_which_commands_apply_without_enter` が固定。
  - `MOVE_BODY.args` の**並びが動線**(ピックを角度より前に置くのは「回転を選んだ瞬間に辺が指せる」ため。`firstMissingArg` の順序=何を先に問うか)。
- `CommandHost` のチャンネル: `wantsPick(): PickTarget|null` / `setPick(ref): boolean` / prop `onWantsPick`、App 側 `wantedPick`(`__duocad.wantedPick` は検査用の穴)。`commands/moveMode.ts` の `MOVE_MODE_OPTIONS`/`isTranslateMode`/`isRotateMode`/`rejectAngle` は `features.ts` と `sketch.ts` の両方から使う(片方をもう片方から import しない)。`move_body`/`move_sketch_entities` は `catalog` の `ws="table"` で、回転の引数は `required=False` で表に開いている。
- **ピックした参照を共有選択集合へ入れない。** コアの `require_bodies` は選択からボディを逆引きするので、軸に使った辺を入れると**その部品まで一緒に回る**。`onPick`/`onSketchPick` では `host.wantsPick()` の分岐を `event.edge`/`event.vertex`/`event.sketchEntity` の分岐より**前**に置く。
- **サーバへは参照のまま送り、幽霊の側は数値へ解決する**(非対称が設計の中心)。辺が乗る直線を厳密に出せるのはコアだけで、まっすぐでない辺の拒否(`brep_geometry.edge_axis`)もコア規則がそのまま効く。`showLocalGhost` は**解決済みの数値しか読まない層**で、`App.svelte` の `resolvePicksForGhost(verb, args)` が渡す前に数値へ解決する(辺→`axis_point`/`axis_dir`、頂点→`axis_point`、スケッチの点→`center`)。**省略時の既定(ソリッド=体積重心/スケッチ=代表点の平均)は画面側へ写さない**=指されなければ幽霊を描かない。
- **`brep_geometry.edge_axis` の向きと、配られた折れ線の「始点→終点」の向きは一致する**(同じ `BRepAdaptor_Curve` の媒介変数順。立方体・穴あき・フィレット・合体・L字の直線辺83本で実測)。辺の解決を書き換えたら測り直す(逆だと幽霊だけ逆回りに見える)。
- 曲線の辺を軸に指したときは「幽霊が出ず、確定でコアのエラーが札に出る」(UI 側で先回りして断る判定は無い)。軸の数値直接入力(数値6欄)は無い(MCP の `axis_point`/`axis_dir` は有効)。

## 共有引数と入力表示の同期(`web/src/sharedArgsController.ts`)

- `CommandHost` は `publishedArgs` に表示中の欄・値・`build` の結果を渡す。サーバへ出すのは `COMMAND_PARAMS` にある名前だけで、
  選択・図形ID・平面の補助欄は直接出さず、選択肢の `sends`・文字の `toShared` を通す。揃った `build` の結果が優先する。
- `transitionSharedArgs(state, event)` が受信値(`remote`)・送信と受信を反映した比較用の値(`lastPublished`)・未送信のスナップショット
  (`pending`)・受信時のフォーカス・送信済みキー・表示済み欄・欄へ写せなかったキーを持つ。Workspace の正はサーバにあり、
  この状態は入力表示と通信の調整だけに使う。`createSharedArgsController` が送信・表示・通知と250msのタイマーを実行する。
- 自分の送信の返りは欄へ写さない(数式を数値文字列へ戻さない)。外部更新は非表示の欄にも写すが、フォーカス中の数値・文字欄は
  変えず通知する。blur は待ちを止めて現在値の差分を送り、Enter は差分を追加送信せず現在値で確定する。
- 消えたキーを `null` で外すのは、自分が送ったキーか、一度表示した欄で受信値を写せたキーだけ。一度表示した欄を `when` で
  隠すと消去になり、未表示の欄・欄の無いキー・写せなかった外部値は保つ。`sends: null` / `impliedBy` の逆引きは `syncedChoice`。
  配信から消えた数値・文字・点・ピックは空へ戻すが、平面は `base_plane` が無ければ局所値を保つ。
- 確定は保留送信を取り消し、起動の入れ替わりは同期状態をリセットし、破棄はタイマーを終了する。プレビューの `$effect` は
  共有引数の送信予約より先に置く。同じ250ms待ちでも `preview` → `set_command_args` の順序を変えない。
  固定は `tests/eval_shared_args_controller.mjs`。

## スケッチ入力(クリック・打鍵の両立)(`commands/sketch.ts` / `sketchGeometry.ts`)

- 描く5 verb(`add_line` / `add_rectangle` / `add_circle` / `add_ellipse` / `add_arc`)は**クリックだけでも打鍵だけでも**置ける。寸法欄は `NumberArgSpec.fromPoints?: true`(空欄なら集めた点から導く寸法。値は作らず `build` が点から計算する)で、`commitsGhost(command)`(`fromPoints` 寸法を1つ以上持つか)が「見えている幽霊をそのまま確定してよい」を決める。`CommandHost` は `commitSource`(`built ?? ghostBuilt`)/ `canCommit` を見て、Enter・ボタン押し直しは `ready` ではなく `canCommit` を見る。**サーバの verb 契約は変えない。**
  - 対応: `add_line` = 点 `p0/p1`、寸法 `length`(`sketch-line-length`)/`angle_deg`(`sketch-line-angle`)。`add_rectangle` = 指し方 `anchor`(`#sketch-rect-anchor-corner` / `-center`。既定は角)ごとに点 `corner/opposite` か `center/rim`、`width`/`height`/`angle`(`sketch-rect-angle`)。`add_circle` = `center/rim`、`diameter`(`sketch-diameter`)。`add_ellipse` = `center/axis_end/via`、`width`(`sketch-ellipse-width`)/`height`(`sketch-ellipse-height`)/`angle`(`sketch-ellipse-angle`)。`add_arc` = `p0/p1/via`、`radius`(`sketch-arc-radius`)。`#sketch-arc-start`/`#sketch-arc-end` は無い(角度は始点・終点のクリックで決まる)。
- `add_point`(`#sketch-point`)は点 `point` の1クリックだけで置く(寸法を持たないので Enter も幽霊も無い)。点の図形は辺を持たず
  領域を割らない。描き方は線の端点の取っ手と同じ印で、編集中も編集していないスケッチでも常に描く(編集していないスケッチでは
  立体の裏に回ると隠れる。`sketchLayer.ts` の `sketchPointEntityMaterial`)。選択は常に点 `{sketch, entity, point: "cx"}`
  (`point` を省いた参照もコアが `cx` にする。`selection.select_sketch_entity`)。
- 幾何は `sketchGeometry.ts`(純関数のみ・`import type` しか持たない): `lineFromPoints` / `rectFromPoints` / `circleFromPoints` / `ellipseFromPoints` / `arcFromPoints` / `lineLength` / `lineAngleDeg`(規約 [0,360))。**`sketch.ts` は `node` から直接読めない**(拡張子なしの実行時 import)ので、幾何を `sketchGeometry.ts` に置き `tests/eval_sketch_geometry.mjs` が直に読む。`sketch.ts` へ幾何を戻すと検査が死ぬ。
- **`fromPoints` の `name` は `build` が出す引数のキーと同じにする。** `placeholderFor` がその名前で `ghostBuilt.args` を引いて「いまマウスが指す値」を薄字に出す。ずれても型検査は通り、**プレースホルダが黙って静的に戻るだけ**。
- **円弧の `build` は常に `start_deg <= end_deg` を出す。** `duocad/kernel_sketch.py` は `(end_deg - start_deg) % 360` で必ず反時計回りに掃き、`entityKinds.ts` も同じ式(`arcSweepDeg`。折れ線・吸着・当たり・交点が全部これを通す)で描くので、差が負や360以上の弧(MCP の `add_arc` は範囲を制限しない)でも画面とコアは同じ弧になる。差が360の倍数は画面では一周に描く(コアは長さ0の辺を作れず拒む)。`end_deg` が360超は正常(差だけを見る)。
- **円弧の向きは「弧の中点が `via` と同じ側か」で決める**(優弧/劣弧の大小比較では**ちょうど半円のとき破れる**)。回帰検査の円弧の節はどちらも意図的にちょうど半円の配置。
- **`fromPoints` の数値は `isHowInput` に数えない**(数えると5 verb が Enter 必須へ戻り `test_which_commands_apply_without_enter` が落ちる)。**`argSatisfied` は `fromPoints` の空欄を「揃っている」側に倒す**(判定は `command.ts` の1箇所。呼び出し側で `spec.fromPoints` を書き直さない)。**ただし、打ってあるのに読めない式(`50mm`・`1/0`)が残っている間は `canCommit` を偽にする**(`expression.ts` の `firstUnreadableExpression`。読めない式は値にならず空欄と見分けがつかないので、止めないと打ち間違いが黙って捨てられ、点から導いた別の寸法で確定される。理由は prompt に出る)。
- **`hover`(`App.svelte` の `hoverPoint`)はポインタが canvas から出ても消えない**(`viewport.ts` の `onPointerLeave` は `planeMoveListener` を呼ばない)。「角をクリック→寸法を打つ→Enter」はこの性質に乗っている。`onPointerLeave` で `hoverPoint` を `null` にするとその経路が全部落ちる。
- **楕円・線分・円の点は打った寸法で要らなくなる**(`when`)。`axis_end` は `width` と `angle` を両方打てば、`via` は `height` を打てば、線分の `p1` は `length` と `angle_deg` を両方打てば、円の `rim` は `diameter` を打てば待たない(残りの点のクリックで確定する)。待ちの1行は `PointArgSpec.typedInstead` でその打ち方を添える。**長方形の `opposite` は省かない**(対角の点は幅・高さのほかに、1つ目の角からどちらへ描くかも決める)。2点目を待つ間は幽霊が出ない(幽霊は待っている点が最後の1つのときだけ組む。円弧と同じ)。
- **長方形の傾きは欄に打つ**(空欄は0。2点目は傾けた軸の向きに読むので、幅と高さも傾けた向きに測る。幾何は `sketchGeometry.ts` の `rectFromPoints` / `centerRectFromPoints`)。
- **線分の長さ・角度欄のマウス追従薄字**: `NumberArgSpec.live?(args): number | null`(名前で `build` の結果を引けない寸法だけが持つ。`ADD_LINE` の `length`/`angle_deg`、`args.p0/p1`=`ghostBuilt.args` から作る)。`placeholderFor` の優先順位は「`spec.name` で `build` の結果を引く→引けなければ `spec.live`」。**`live` は表示だけに使い、サーバへ送る引数を増やさない**(`add_line` の `build` 出力は `{p0, p1}` のまま)。`live` が受けるのは `ghostBuilt.args`(打った寸法を織り込んだ点)で生の入力値ではない(打った側の欄は `numberText[spec.name] !== ''` のガードで実入力になる)。`live` は `fromPoints` を持つ数値 spec にしか意味がない(`placeholderFor` が `spec.fromPoints !== true` を先に弾く)。
- 罠: puppeteer の `page.evaluate` から `window.__duocad.sketches` の要素を素のオブジェクトで返すと Svelte 5 の `$state` プロキシで `{}` に潰れる。ブラウザ側で `JSON.stringify` するか数値を向こうで計算して返す。

## ホバー強調とスナップ(`entityKinds.ts` / `App.svelte`)

- **クリック(`addPoint`)と幽霊(`hoverPoint`)は必ず `snappedPlanePoint` → `snapToSketchEntity` を通る**(片方だけ直すと吸い付いて見える位置と確定結果がずれる)。`snappedPlanePoint(u, v, hit, guide, datumAt)` は `App.svelte` の唯一の入口(`onSketchPick` の `addPoint` 直前と、`onMount` の `viewport.onPlaneMove` コールバックの両方)。`snapToSketchEntity(entity, point, u, v)` は `point !== null`(点マーカーに当たり)なら射影せず `entityHandles` の値をそのまま返し、`point === null`(線に当たり)なら `snapToEntity(kind, params, u, v)`(種別ごとの表 `EntityKindSpec.snap`)へ落とし、点を待っているとき(`roundGrid`)はその点から、線が 1mm 格子の線と交わる最も近い点へ寄せる(`snapToEntityGrid`。選択のクリックは寄せない)。`onPlaneMove(listener)` は第2引数 `sketchEntity: SketchEntityHit | null` を持ち、`planePointAt` と同じ `offsetX/offsetY` で `sketchEntityAt` も呼ぶ(`resolveHit` と同一の当たり判定を共有)。`hoveredRef()` の戻り値の `sketchEntity` は実機検査の穴。
- 当たり判定(`resolveHit`/`sketchEntityAt`)の優先順位は点→線→(領域は図形が当たっていれば抑制)。`entityKinds.ts` の `projectToSegment`/`projectToPolyline`/`clampAngleToArc` は非 export。`viewport.ts` の `hoverSketchEntity`/`hoverSketchKey` は内部 state で `hoveredRef().sketchEntity` 経由でしか読めない。
- **スナップの段の優先順位は (1)図形(点マーカー→線)かボディ由来の吸着先 →(2)原点パーツ(`datumAt`)→(3)1mm グリッド。** (2) は `hit` も `guide` も無いときだけ(原点の点なら原点へ、軸なら軸を平面へ落とした直線へ射影して原点からの距離を 1mm へ丸める。`entityKinds.snapToDatumAxis`。2026-11-05 本人判断)。(3) は (1)(2) のどれにも当たらないときだけ。**丸めの門は `host?.wantsPoint()` の1箇所だけ**(点を待っていない選択クリック等では `hoverPoint` も生の座標。丸めは強調ではなく実際に置く座標を変えるので、「ゲートで出し分けない」は (1)(2) の強調にだけ適用)。刻みは1mm固定(`gridScale.ts` の `TIERS` の最小段と一致。**自動追随しない**ので `TIERS[0]` を変えるなら丸め側も手で直す)。丸めは `entityKinds.ts` の `snapSketchPoint` の3段目 `fallback`(`roundGrid ? [Math.round(u), Math.round(v)] : [u,v]`)。検査は `tests/eval_sketch_snap.mjs`。
- **ボディ由来の吸着先(`get_sketch_guides` → `sketchGuideRequests.svelte.ts` → `viewport.setSketchGuides` → `sketchGuides.ts`)は `SketchEntityHit` とは別の当たり `SketchGuideHit` で運ぶ**(`PickEvent.sketchGuide`、`onPlaneMove` の第3引数)。図形の参照を持たないので、選択・ピック引数・ホバーの図形強調へ紛れ込ませない。2つは同時に立たない(`viewport.ts` の `sketchSnapAt` が段ごとに近い方を1つ選ぶ。同着は図形)。当たるのは `setSketchCursorWanted(true)`(= `host.wantsPoint()`)の間だけで、ソリッドを指す投影の起動中は通常のピックの側なので当たらない。
  - 置く座標は**常に `snapAt`**(線に当たったときは、カーソルをその線へ落として格子線との交点へ寄せた点(`snapToEntityGrid`)を当たりの時点で入れる。`sketchSnapAt` が図形の線と競う距離は寄せる前の点(線そのもの)まで測る。寄せた先まで測ると、同じ線に重なる図形がボディ由来の線に必ず負ける)。`snapSketchPoint` は `snapAt` だけを持つ当たりも受け、図形を引かずにそれを返す。App の `snappedPlanePoint` と viewport の `snappedSketchUv` は `guide ?? hit` を渡す(片方だけ直すと幽霊と確定がずれる)。
  - 頼み直すのは編集中のスケッチ・その枠・見えている B-rep のボディの `shape_revision` のどれかが変わったときと繋ぎ直したときだけ(粗さだけの配信では頼まない)。変わった時点で手元の吸着先を捨て、`request_id` が最後のものと違う返事は捨てる。コア側のキャッシュは形の同一性と平面の鍵(`DocumentView._guide_cache`。ボディごとに直近の1平面)。
  - 強調の線はスケッチの線と同じ材質(`createSketchLineMaterial`)で、透明の側で描く。不透明の側だと、1mm の格子線に乗った縁(面に貼ったスケッチでは外周がちょうど格子線に乗ることがよくある)が格子線の色で塗りつぶされて見えない(実測。理由は [../VIEWPORT.md](../VIEWPORT.md)「不変条件「見えるもの＝指せるもの」と深度の規約」)。
- **実機 smoke の罠(空き地)**: 「何にも当たっていない」座標は、**後続の検証が新しく引く線の終点を含めて除外**する。使い回すと既存線の当たり判定を拾い、`Math.round` を経由しない射影誤差(例 `15.000000000000002`)が返る。
- **実機 smoke の罠(近接配置)**: スナップ導入後、新しい図形を近接配置する検査は既存図形の輪郭から**余裕を持って**(目安10mm以上、または実測で確認して)離す。2mm に置くとクリック点が輪郭へ吸い付き、中心間距離が意図の7mmでなく5mmになって「縮めても領域が3→2に戻らない」と表面化した(製品は正しく検査の前提が壊れていた)。切り分けは (a) 実際に送られた `entities[].params` をダンプ、(b) クリック前に同じ画素へマウスを動かして `hoveredRef()` を見る、(c) 輪郭からの距離を振って閾値を実測。閾値はそのカメラ距離・フレーミング固有で一般化できない。サーバ(領域計算)から疑うと遠回り。
- 罠(検査): 既存スケッチへ再入場した直後、`activeSketch` は同期的に更新されるが `lookAtSketch()` のカメラ再フレームは数フレーム遅れ、直後の `projectSketchPoint` は稀に `null`。数フレーム `settle()` で待つ。`modify_selection` の add/remove は原子的に検証される(add が1件でも不正なら全体が拒否される)が、**remove は隠した Body・スケッチを指す参照も外せる**ので、Body を隠す前に選択を空にする必要は無い。

## 長方形の角度(`duocad/kernel_sketch.py` / `sketch.py` / `entityKinds.ts`)

- `rectangle_corners(params) -> [P0=基準の角, P1=P0+width方向, P2=対角, P3=P0+height方向]`(反時計回り)と `rectangle_angle(params)=params.get("angle",0.0)`(実体は `duocad/kernel_sketch.py`)。**長方形の形を読む処理は全部これを通す**(自分で `x+width` を書かない)。`Entity.params["rectangle"]` は `x, y, width, height, angle` の5個で **`angle` は必ず最後**(度・反時計・基準の角まわり)。`EntityKindOps.rotate`/`.mirror` は `Dict[str,float]` を1つ返す(種別は変わらない)。`add_rectangle(doc, sketch_id, corner, width, height, angle=0.0, *, anchor="corner", center=None)`。
- **4隅の規則はコア(`kernel_sketch.rectangle_corners`)と TS(`entityKinds.ts` の `rectangleCorners`)の2箇所にある。片方だけ変えない**(幽霊と確定結果が別の向きになる)。
- **`rectangle.snap()` は `rectangleCorners` の4辺へ射影するので回転に追随する**。スナップ計算は `entityKinds.ts` の `snap()` 1箇所。
- **`angle` の値そのものを期待値にしない**(同じ4隅を張る `angle` と基準の角の組は複数ある。鏡映は基準の角を `P3` の像へ移すので軸平行の鏡映でも `angle=180` が出る)。検算は**4隅の集合**で行う。
- `add_rectangle` の位置は `anchor` で指し方を選ぶ(`"corner"` は `corner`、`"center"` は `center`。合わない組は ValueError)。受け付けた時点で基準の角に直すので、図形と操作ログの形は変わらない。中心から角への変換は `kernel_sketch.rectangle_corner_from_center` と `entityKinds.ts` の `rectangleCornerFromCenter` で揃える。
- **旧文書(`angle` を持たない時代のログ)の長方形は `params` が4個のまま。** `angle` の追加では `FORMAT_VERSION` を上げていない(版 3 は円の直径化)。`params["angle"]` を直接添字で読まず、必ず `kernel.rectangle_angle` / TS `rectangleAngle`(`params.angle ?? 0`)を通す。旧長方形をまるごと回す(`move_sketch_entities` の `mode="rotate"`)と `_write_params` が `angle` を足し、その undo は `previous` に `angle` が無いことから足した `angle` を外す(外さないと undo した文書と再生した文書のキーが食い違う)。
- **罠(例外もログも出さずに壊れる形)**: 旧長方形はキーが少ない。`move_sketch._write_params` は `KeyError('angle')`(書き戻す側で足す。`tests/test_move_verbs.py::test_rotating_a_rectangle_from_a_log_without_angle`)、`mirror_sketch._mirrored_plan` の「元と完全に重なる複製」検査はキー数の違いで常に不一致になり重なった複製を素通しした(元が持つキーだけで比べる。`tests/test_mirror_verbs.py::test_a_rectangle_from_a_log_without_angle_still_refuses_a_self_overlapping_copy`)。旧文書を触る変更では「旧 entity はキーが少ない」を毎回疑う。

## ローカル幽霊(`viewport.update()` / `ghostLayer.ts`)

- **`viewport.update(bodies)` の事後条件**: 呼ぶ前に出ていたローカル幽霊(`showBodyGhosts` で置いたもの=`move_body`)は、呼んだ後も出ている。中身は**届いたばかりの `rawGeometry` から組み直した**メッシュで、組み直す入力(`bodyGhostInfo` の `offset`/`rotate`)は不変。**サーバ投機実行のプレビュー(`showPreview`)は落ちる。** 幽霊が乗っていたボディがこの更新で消えた(`entry.geometry === null`)ぶんは落ちる。`clearPreview()` 自体は変えない(`prune()`・Esc・App の中断はローカル幽霊も一緒に消す)。
- **組み直しは `update()` の末尾**に置く(`refreshContentDiagonal()` の `contentBoxForGrid()` と `frameToContent()` の `Box3.setFromObject(root)` は幽霊も `root` に入るので、前へ動かすと初回フレーミングとグリッド倍率に幽霊が混ざる)。
- **控えるのは `bodyGhostInfo`(指示)であってメッシュではない。** `clearPreview()`→`clearBodyGhosts()` は `bodyGhostInfo` を**新しい配列へ差し替える**(`bodyGhostInfo = []`)ので先に掴んだ参照が生き残る。`length = 0` や `splice` へ変えると救済が**エラーなしに空振りする**。`bodyGhostInfo` は製品の分岐が読む入力。実体は `ghostLayer.ts`。`showLocalGhost`/`previewController` の入力の重複抑止は触らず、救済は受け側 `viewport` に閉じる。
- **「幽霊の対象ボディ集合と `entries` の交差で消さない」判定は成立しない。** `duocad/view.py::body_revision` の鍵に `body_recipe()`(目標精度+face単位 `focus`)が入っており、**カメラを回すと幽霊が乗っているボディ自身の版が上がる**(実測: 右ドラッグ1回で 2→3)。「`applied === null` なら形は変わっていない」も成立しない(`_spawn_push()` の MCP/AI 経路と最適化完了配信が `applied=None` で本物の形を配る)。
- **背景の race**: カメラを動かすと可変解像度が180ms後に配信を起こし、その `viewport.update()` が表示中の幽霊を消し、幽霊は引数が変わらない限り描き直されない(`previewController` の入力の重複抑止)。`move_body`(`showBodyGhosts`)は上の救済で解消。`move_sketch_entities`/`pattern_*`/`add_line` 等のスケッチ幽霊はこの race を踏まない(`viewport.update()` はソリッド側だけを触る。幽霊の所有者は `sketchLayer.ts`。描画指示の更新・解像度の折り直しでは残し、`showSketchGhosts`・`setActiveSketch(null)`・スケッチの除去・`dispose` で消す)。
- **`preview: 'server'` の同じ race は #169 で解消した。** カメラ由来の再配信は形の版 `shape_revision` が変わらないので、`viewport.update(…, { keepPreview: true })` がサーバ投機実行の幽霊を消さずに残す（`ghostLayer.rebuildAround`）。形が本当に変わった配信では消え、プレビューは投げ直される。
- 確定の往復で二重オフセットの幽霊は載らない: `CommandHost.commit()` は共有コマンドの `onRun()` より前に `preview.cancel()` を同期で呼び、`viewport.clearPreview()` まで走る(WS へ送る前に `bodyGhostInfo` が空)。別の主体(AI/MCP)が対象ボディを変えた配信では、幽霊は新しい形の上に同じ offset で組み直される(意図した挙動)。

## スケッチ中のグリッド追従(`gridScale.ts` / `gridPlanes.ts`)

- **`extendUvBoxToPoint(box, point)`**(`gridScale.ts`、状態を持たない純関数)を `boundingSquare` を呼ぶ**前**に噛ませ「内容 ∪ カーソル位置」にする。呼び出し側がキャッシュ(`sketchContentUvBox`/`sketchContentIncludeOrigin`)を持ち、内容が変わるとき(`desiredGridPlanes` の基準平面スケッチ分岐、`refreshGridSketchFrame` の面スケッチ分岐)にだけ更新する。**pointermove では絶対にジオメトリ走査(`contentBoxForGrid`・面メッシュの頂点走査)をしない**(`applyGridPlanes()` も呼ばない軽量経路)。実体は `gridPlanes.ts` のハンドルの `followCursor(point)`。
- 追従が動くのは `sketchGridFrame !== null`(`activeSketchId !== null`)のときだけ。`basePlanesOn`(3平面選択中)・スケッチ外通常表示は触らない。`planeGrids[0]` を直接書き換えているのは、アクティブスケッチ中 `desiredGridPlanes()` が常に単一平面を返す前提の上で、その前提は `App.svelte` の `wantsBasePlanes = sketchId === null && wantedPlane` が保証する(変えるなら「常に index 0」の仮定も見直す)。
- **`sketchContentUvBox === null` のときは、基準平面スケッチか面スケッチかを問わず `followCursor` は何もしない。** 基準平面の空スケッチは原点中心 ±100mm(`BASE_EXTENT`)固定、面の空スケッチは `faceUvBoxOnly` の null 契約(無制限描画 `setBounds(null)`)。空のスケッチ中にカーソルを動かしても描画範囲が変わらない。
- 依存禁止: 面スケッチの `sketchContentUvBox` キャッシュは、**ボディ形状だけが `show()`/`update()` 経由で変わったケースでは再計算されない**(既存の非対称。直すなら `refreshGridSketchFrame`(`viewport.ts`)を `gridPlanes.ts` の `rescale` の後からも呼ぶ形)。追従は**描画範囲(`boundingSquare`)側だけ**で、ピック範囲(`gridScale.ts` の `extentFor`/`BASE_EXTENT`=当たり判定・near/far クリップ用の別の値)には触れない。
- 罠: `web/dist` はビルド成果物(`npm run build` を挟み忘れると偽陰性。`duocad.mcp_server` が配信するのは `vite dev` でなく `web/dist`)。

