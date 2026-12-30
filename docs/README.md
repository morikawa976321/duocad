# docs/ の索引

入口は [DEVELOPMENT.md](DEVELOPMENT.md)（文書の地図・設計原則・起動手順）。外から読む人向けの案内はリポジトリ直下の [../README.md](../README.md)。ここは `docs/` 配下の一覧。
**いまの挙動の正はコードとテスト**で、文書は「なぜそうしたか」と実測を持つ。同じことを2箇所に書かず、
正を1つ決めて他は参照にする（正を宣言してもコピーは追随しない —— 見つけたらコピーを消す）。
文書はコードと同じリポジトリに置く（誰が直せるかで置き場を決める）。

| 文書 | 何が書いてあるか |
|---|---|
| [DEVELOPMENT.md](DEVELOPMENT.md) | 開発ガイド(入口): 文書の地図・設計原則・起動・自動検査の走らせ方・アーキテクチャとモジュール境界・既知の落とし穴 |
| [MANUAL.md](MANUAL.md) | 使い方（制作用の安定版と開発用の使い分け） |
| [DESIGN_DECISIONS.md](DESIGN_DECISIONS.md) | コア・全体の設計判断と実測（層の分け方・外してはいけない3つ・技術選定の根拠・verb 粒度・図形の表現・保存・性能・テスト方針・方向） |
| [KERNEL_COMMON.md](KERNEL_COMMON.md) | 共通幾何機構の責務・依存方向、層をまたぐ契約、統合しない実装の理由、OCCT の罠、前後一致の実測 |
| [KERNEL_ALTERNATIVES.md](KERNEL_ALTERNATIVES.md) | 幾何カーネルの代替の調査（truck・USD BRep の評価と実測、全体の地図、Rust 等への置き換えの見積もり、当面 OCCT を続ける決定と再検討の見方） |
| [SIMILAR_CADS.md](SIMILAR_CADS.md) | 人と AI が同じ文書を操作する他の 3D CAD の軽い調査（一覧、選択の共有がどこまで同じか） |
| [AI_INTEGRATION.md](AI_INTEGRATION.md) | アプリ内 AI・MCP・ローカル LLM（方向と未決・実測・AI を固定の規則で止めない方針・落とし穴） |
| [LOCAL_LLM_QWEN38.md](LOCAL_LLM_QWEN38.md) | Qwen3.8-27B を dGPU 無しのラップトップで動かしたアプリ内 AI の実測（思考の設定・依頼文・失敗の型・ばらつき対策・スロット保存が効かない理由・測定の運用） |
| [UI.md](UI.md) | 画面と操作の判断（方針・パネル配置・コマンド層・スケッチ入力・見た目） |
| [VIEWPORT.md](VIEWPORT.md) | 3D ビューポート（深度の規約・カメラ・ピック・グリッド・可変解像度と面カリング・ビューキューブ・断面） |
| [PERFORMANCE.md](PERFORMANCE.md) | 基本操作の速さ（1 操作の経路・サーバ単体とブラウザの実測・読み取れること）。物差しは `tools/bench_server_ops.py` と `web/scripts/bench-basic-ops.mjs`。方針は GitHub の `performance` ラベルの Issue |
| [STATUS.md](STATUS.md) / [decisions.md](decisions.md) | autopilot（本人の時間を奪わずに進める作業）の現在地と判断の記録。再開するときに読む |
| [FAILURE_LOG.md](FAILURE_LOG.md) | verb の失敗の記録と改善ループ（値を網羅するテストを置かない方針・判定条件・記録の置き場と種別・定期の確認の手順） |
| [SMOKE_TESTING.md](SMOKE_TESTING.md) | 実機検査（puppeteer）の書き方: 座標・待機・選択・fixture・環境 |
| [WEB_PITFALLS.md](WEB_PITFALLS.md) | three.js / Svelte 5 / DOM / CSS / ブラウザの落とし穴 |
| [QA_LESSONS.md](QA_LESSONS.md) | 検証設計の教訓（緑を根拠にしない・変異検査の読み方・検査の設計） |
| [DEV_NOTES.md](DEV_NOTES.md) | 開発環境と運用（venv・行末・一括編集の道具・減量・デッドコードの洗い出し・測定記録の書き方・タスクの切り方） |
| [STABLE.md](STABLE.md) | 安定版と開発版の分離（配置・ポート・導入・画面からの更新・巻き戻し・制作データの扱い） |
| [TOPOPT.md](TOPOPT.md) | 形状最適化の正（実測・二値探索の方式と契約・設計と画面・受入検査の意味） |
| [TOPOPT_ACCEPTANCE.md](TOPOPT_ACCEPTANCE.md) | 最終形状の合格条件と最終処理の検査（平滑化前の受入検査・平滑化後の自己交差の規則・メッシュ集合演算の採用根拠） |
| [TOPOPT_MIN_WIDTH.md](TOPOPT_MIN_WIDTH.md) | 最小幅の探索規則の追加分（くびれ判定・芯の隣接）と完成形の最小幅・強度の診断 |
| [TOPOPT_THICKNESS.md](TOPOPT_THICKNESS.md) | 厚み1〜4層での安全率のずれと最小幅の保証の実測（節 A〜O） |
| [TOPOPT_TARGET_FACTOR.md](TOPOPT_TARGET_FACTOR.md) | 探索に渡す目標安全率 = 実際の目標 × 2.4 の決定・根拠・実測 |
| [TOPOPT_PRESERVE.md](TOPOPT_PRESERVE.md) | 探索が保持セルを空にしない契約と、その前後の実測（hanger） |
| [TOPOPT_IDLE_MATERIAL.md](TOPOPT_IDLE_MATERIAL.md) | 「仕事をしていない材料」が残る問題の原因の実測・対策案の採否・決定 |
| [TOPOPT_STRESS_GATE_DILUTION.md](TOPOPT_STRESS_GATE_DILUTION.md) | 母数に依らない応力の合否判定（採用した判定・実測・却下した案） |
| [TOPOPT_PEAK_GATE.md](TOPOPT_PEAK_GATE.md) | 完成形のピーク応力が目標を割る問題（#129）: 肉盛りに代わる案の検討・実測と、「割ったら結果を足さない」「0.67 mm 固定の物差し」の決定 |
| [topopt_idle_validation/10_SYNTHESIS.md](topopt_idle_validation/10_SYNTHESIS.md) | 不要材料の改善案の検証の統合報告（各検証は付録 A〜G に畳んである） |
| [topopt_idle_validation/00_COMPACT_MODELS.md](topopt_idle_validation/00_COMPACT_MODELS.md) | 不要材料検証の小型題材2つの定義・認定条件 |
| [TOPOPT_SPEED.md](TOPOPT_SPEED.md) | 形状探索の時間の内訳と速度に関する決定（前計算・warm start・解法の使い分け） |
| [TOPOPT_GPU.md](TOPOPT_GPU.md) | CG を GPU で解く経路（有効にする手順・CPU に戻る条件・ビット一致の範囲） |
| [TOPOPT_MAC_OFFLOAD.md](TOPOPT_MAC_OFFLOAD.md) | 形状最適化の検証を別の Mac に任せる（まるごと通った方式・Windows との一致と機械をまたぐ差・使い方 `macrun.py`・Mac 側の準備と返却） |
| [TOPOPT_RANKING.md](TOPOPT_RANKING.md) | 削る順位の改良の検討（一口単位の順位・完成形検査との食い違い・本人へ出した選択肢） |
| [TOPOPT_STOPPING.md](TOPOPT_STOPPING.md) | 段階4の終了条件の見直し（V=1セルでの帯・忍耐・枯渇・材料の減り方の当てはめ、納品の材料、歩幅の実験、3者の相談） |
| [TOPOPT_CONVERGENCE.md](TOPOPT_CONVERGENCE.md) | 段階4を予算の内で尽きさせる傷の毒（実測・終端の確かめ直し・3者の相談）と、hanger の新条件の警告・低応力の部材・くびれの穴の調査 |
| [TOPOPT_SDF_REMODEL.md](TOPOPT_SDF_REMODEL.md) | 凍結中の形状最適化に対する代替方式（芯骨格付き連続SDF＋双方向H8I9多方向荷重リモデリング）の設計提案と、ほかの方式を含む4回の試作の比較。**今の結論は11節**（試作は `topopt_checks/sdf_remodel/` と `topopt_checks/nonvoxel/`） |
| [TOPOPT_DETOUR.md](TOPOPT_DETOUR.md) | 近い所を大回りでつなぐ不合理な形を出さないための案（方式ごとの実測・棒を組む方式の候補の並べ方の穴・完成形の検査・方式をやめる場合との比較） |
| [topopt-methods-guide.html](topopt-methods-guide.html) | 上の調査で試した23方式の初心者向けの図解（しくみ・たとえ・結果・理由、模式図と実際の形）。ブラウザで開く |
| [topopt-report.html](topopt-report.html) | 上の調査の結果を図で見る資料（題材・方式ごとの形を回して見られる。約 30 MB）。ブラウザで開く |
| [topopt-loop-report.html](topopt-loop-report.html) | 上の調査から選んだ3方式の試作と改善のまとめ（やったこと・結果・決めたこと）。ブラウザで開く |
| [topopt-methods-steps.html](topopt-methods-steps.html) | その3方式が1つの棚受けを作る手順の図解（途中の形を保存して並べた。回して見られる）。ブラウザで開く |
| [topopt-core-peel.html](topopt-core-peel.html) | 削る方式の外し方を、材料のマスから「球の中心(芯)」に変えた試作の図解（しくみ・実際の骨組み・仕上げ後の途中経過）。ブラウザで開く |
| [topopt-side-load.html](topopt-side-load.html) | 設定した荷重以外の向きの力への備えの、今の案の図解（どの向きにも、設定した荷重と同じ大きさまで耐えることを探索中の条件にする。条件あり・なしの形の比較、ほかの決め方との引き換え）。ブラウザで開く |
| [topopt-side-load-options.html](topopt-side-load-options.html) | 上の案を選ぶ前に、力をいつ・どこに・どれだけ・どの向きにかけるかの選択肢と、7 つの組み合わせを作って比べた結果の図解（探索中に条件を入れる案を採り、完成後に太らせる案は採らない）。ブラウザで開く |
| [TOPOPT_RECORDING.md](TOPOPT_RECORDING.md) | 最適化の途中記録（毎回自動で作る診断記録の中身） |
| [THREAD.md](THREAD.md) | ねじ verb の設計（3Dプリント前提、実装済み）: 範囲・3Dプリント前提の4つの決め・引数・形の作り方の実測（螺旋の歯の和が壊れる・面から直接組む）・門と検査。試作は `tools/thread_prototype.py` |
| [THREAD_SIM.md](THREAD_SIM.md) | 3Dプリントねじの山形を計算機の中で評価する方法: 印刷・嵌合・強さの模擬と、試し刷り TP1〜TP5 との突き合わせ |
| [FACE_EDIT.md](FACE_EDIT.md) | 面の削除(#190)と面のオフセット(#183)の方式と実装(画面も実装済み): Defeaturing・面ごとの MakeOffset・自前の組み直し・丸め追従の比較と実測(合成・実物 STEP・規模・GIL・BinTools)、関門、相談役の意見、本人判断カード、実装計画。方式比較の試作は Git `3c3fb655` の `tools/face_edit_probe/` |
| [INTERFERENCE.md](INTERFERENCE.md) | 干渉チェック（Issue #186、実装済み）の方式と実装の記録: 定義と許容差（重なり・微小重なり・接触・隙間）・方式の比較（General Fuse の像の共有を2体ずつ）・実測（PC ケース・ねじ山・メッシュ混在・ボディ数）・相談役の意見・本人判断カード・実装計画。方式比較の試作は Git `3c3fb655` の `tools/interference_probe/` |
| [ELLIPSE.md](ELLIPSE.md) | 楕円 verb（`add_ellipse`）と円の直径化: 本人の決定・`gp_Elips` の長短の罠・保存形式 version 3 と移行・吸着と交点の作り |
| [FILLET_OVERFLOW.md](FILLET_OVERFLOW.md) | フィレットのはみ出しと貫通の吸収(Fusion 360 相当): 肉を別に作って足し引きする作り方・OCCT の結果から切り替える条件・実測・捨てた案・曲率半径を超える半径(#207・#211・#212)の作り方 |
| [CAD_LIBRARY_PITFALLS.md](CAD_LIBRARY_PITFALLS.md) | build123d / OCCT / STEP / `.venv` / MCP サーバの落とし穴（コード側コメントの索引つき） |
| [TOPOPT_GAP_CAUSALITY.md](TOPOPT_GAP_CAUSALITY.md) | 穴口の微細隙間とメッシュ欠損の因果調査（境界交差・最小再現・OCCT内部検査）と、案A（境界交差の検出・共有辺再分割）の設計・実装・実測 |

### contracts/ — 作業タスクの契約の分野別蒸留

完了タスクの「後続への契約」(ソースから読めない不変条件・依存禁止・罠)を分野別に移した文書群。削除済みコードについての契約は外してあり(履歴は git)、現行コードにも当てはまる項目だけを残している。コードとテストで足りる契約は docstring に移し、ここには置かない。

| 文書 | 何が書いてあるか |
|---|---|
| [contracts/topopt-design-space.md](contracts/topopt-design-space.md) | 形状最適化: 設計空間の導出・連結性・bbox・void除去の契約(不変条件・依存禁止・罠) |
| [contracts/topopt-binary-search.md](contracts/topopt-binary-search.md) | 形状最適化: 二値探索の各段(FEM 抽出・受入・初期実行可能解・削減・製品配線)の契約 |
| [contracts/topopt-min-width-peel.md](contracts/topopt-min-width-peel.md) | 形状最適化: 最小幅・芯の連結・射影つき peel の契約 |
| [contracts/topopt-keep-cells.md](contracts/topopt-keep-cells.md) | 形状最適化: 保持セルの exempt / protected の契約 |
| [contracts/ui-selection-viewport.md](contracts/ui-selection-viewport.md) | UI: 選択の鍵・面数カウント・矩形選択・画面ピック・ビューキューブ・FOV・デバッグビューの契約 |
| [contracts/ui-sketch-input.md](contracts/ui-sketch-input.md) | UI: コマンド引数仕様・スケッチ入力・ホバー・ゴースト・グリッド追従の契約 |
| [contracts/ui-optimize-integration.md](contracts/ui-optimize-integration.md) | UI/コア: メッシュ body 種別・最適化バックエンド配線・実行 UI の契約 |
| [contracts/verbs.md](contracts/verbs.md) | verb: move/pattern/mirror/boolean/envelope/extrude とそのプレビューの契約 |
