# 似ている CAD の軽い調査（2026-12-30）

人と AI が同じ文書を操作する 3D CAD が他にどれだけあるかを見た記録。AI が README・公開文書・ソースの一部・検索結果を読んだもので、
起動したのは SolidCraft と Chili3D の Web 版だけ（下「触った結果」）。開始日は GitHub のリポジトリの作成日。

## 近いもの

| CAD | 形態 | 開始 | AI との関わり |
|---|---|---|---|
| Chili3D（xiangechen/chili3d、AGPL-3.0） | ブラウザ完結、OCCT の WASM | 2022-12 | 画面内の AI と外部の橋渡し。文書・選択・undo を人と共有。パラメトリックな履歴あり |
| SolidCraft（tangency-labs/solidcraft、Apache-2.0） | Windows・macOS・Linux・Web、Rust | 2026-10 | 内蔵 MCP とチャット。アセンブリ・図面・板金まで持つ |
| PartMode（BOMWiki/partmode、AGPL-3.0） | ブラウザ、OCCT の WASM | 2026-08 | 人が許可した AI が、開いている文書を同じスキーマで編集 |
| FluidCAD（Fluid-CAD/FluidCAD、MIT） | OCCT の WASM | 2026-02 | マウス操作とコードが同じファイルを編集。MCP あり |
| MitCad（mitcad/Mitcad、MIT） | デスクトップ、Rust + OCCT | 2026-10 | MCP あり |
| SOMA（Kai-Jungsthoefel/SOMA、GPL-3.0） | デスクトップ、CadQuery | 2026-10 | AI がコードを書き、人は見て指す |
| Zoo Design Studio | 商用 | — | 会話エージェント Zookeeper を内蔵。MCP あり |
| Autodesk Fusion | 商用 | — | 公式の MCP（起動中の Fusion を操作するローカル版と、クラウド版） |
| Onshape | 商用 | — | 公式の MCP（FeatureScript の生成・検証ほか） |

FreeCAD は有志の AI アドオンと MCP がある。Plasticity と Shapr3D は、1回の検索では公式の AI 連携が見つからなかった（無いとは確かめていない）。

## 選択の共有はどこまで同じか

- Chili3D: AI は人の選択を読め、`select_nodes` と `click_view`（画面の座標を突く）で選択を付けられる。フィレットの辺は番号の引数でも渡せる。
- SolidCraft: 人の選択がツールの応答に毎回付き、AI は `select.set` で面・辺を選べる。多くのツールは面・辺を引数でも受ける。
- **人と AI が選択を読み書きし合うこと自体は、duocad だけのものではない。**
- 上の2つの読んだ範囲に見当たらなかったもの: 形を引数で受けず選択だけから取る規則、述語で選んで共有の選択に入れること、
  起動中の verb と打ちかけの引数の共有（`begin_command` / `set_command_args`）。他の CAD ではここまで見ていない。

## 触った結果（Web 版、2026-12-30）

- SolidCraft v0.77.0: 日本語の画面で、付属のサンプル（穴あきのボスが立つ板）を開いてフィレットのプレビューを2つ見た。
  ボスの上縁を肉厚より大きい 7 mm、ボスの根元を板の穴に届く 12 mm で丸め、どちらも断られずに形が出た。
  duocad が [FILLET_OVERFLOW.md](FILLET_OVERFLOW.md) で自前に作った種類の丸めにあたる。確定した形の体積・妥当性は測っていない。
  Web 版の初回読み込みは約 300 MB。
- Chili3D v0.9.0-beta.1: 空の文書を開いただけで、形は作っていない。
- 試していないもの: STEP の読み込み、AI の接続、大きい部品での速さ。

## SolidCraft を土台にして AI 連携だけ載せられるか（2026-12-30、文書だけの確認）

求めているのは AI 連携の緻密さで、カーネルと UI は借り物でよい（本人、2026-12-30）。それを受けて SolidCraft の
`docs/architecture.md`・`docs/mcp.md`・`docs/control-protocol.md`・`docs/agent-chat.md` を読んだ。**動かして確かめてはいない。**

- 作り: 全部 Rust。画面は egui + wgpu、カーネルは自前の solidcore（NVIDIA の SMLib を Rust へ移したもの）。
  拡張は WASM プラグイン、TypeScript のスクリプト（`run_script`）、起動中のアプリを外から動かす操作プロトコル（JSON）。
- 考え方: ボタン・スクリプト・CLI・MCP が同じコマンドを通る。コマンドとしての呼び出しは画面のダイアログを開かない。
  AI は引数を揃えて実行し、測定と巻き戻しで確かめる。人に途中の値を渡して直してもらう専用の仕組みは、単純な穴だけ（`assistant.review_hole`）。

| duocad の仕組み | SolidCraft の上でどうなるか |
|---|---|
| 選択の読み書き | ある（`selection.get` / `select.set`） |
| 述語での選択 | 無い。面・辺の情報を読んで選び、`select.set` へ渡す処理を自作する |
| 形を引数で受けず選択から取る | 無い。自作の MCP 側でその規則を敷く |
| 起動中の verb と途中の引数を読む | ある（`ui.inspect` の `dialog` が、入力欄と、OK で走る引数を返す） |
| AI が verb を起動し、値と確定を人に残す | 一部だけ。`ui.start` でダイアログは開くが、値を渡せるコマンドは限られる（押し出しはスケッチだけで、距離は渡せない） |

`ui.*` は操作プロトコルのもので、公式の MCP の文書には出てこない。使うには操作プロトコルへ直接つなぐ MCP サーバを自作する。
操作プロトコルの互換を保証する記述は、探した範囲では見つからなかった。

## MitCad を土台にする場合（2026-12-30、文書だけの確認）

カーネルは安定して枯れたものがよい（本人、2026-12-30）。OCCT を使う候補のうち、MitCad（v0.98.0、OCCT 8.0.1 に独自の修正を当てたもの、
画面は Qt、MIT）の `docs/mcp.md` を読んだ。**動かして確かめてはいない。** 下の仕組みはどれも公式の MCP にある。

| duocad の仕組み | MitCad |
|---|---|
| 選択の読み書き | `ui_state` の `selection` / `ui_select`。コマンドのパネルが開いていれば、選んだものはその入力欄へ入る |
| 起動中の verb と途中の引数を読む | `ui_state` の `command`（入力欄ごとの値・プレビューの成否） |
| AI が verb を起動し、値と確定を人に残す | `ui_command` に `inputs` を渡し、`finish: "keep_open"` で開いたままにする |
| 述語での選択 | 辺・面の問い合わせの条件（曲線の種類・半径・どの面の間か）をフィレットと面取りに渡せる。選択へ入れるには結果を `ui_select` へ渡す |
| 形を引数で受けず選択から取る | 無い。`model_command` は形を引数で受ける |

弱い所: 2026-10 に始まったばかり。履歴を持たない直接編集は未対応と README にある。

## 形状最適化は他にもあるか（2026-12-30、文書だけの確認）

機能としては珍しくない。**同じ部品で他のツールと比べたことはまだ無い**（duocad の体積の比は、すべて前の duocad との比）。

| duocad の試作がすること | 他にあるか |
|---|---|
| 安全率を決めて、一番軽い形を探す | ある。Fusion の Generative Design、Altair Inspire、MitCad v0.98.0 の Lightest（できた形を解析し直し、足りない面を太らせ、余る面を削る所まで同じ） |
| 荷重の向きがずれても保つ | 研究にある（Senhora・Menezes・Paulino 2023、向きが連続に変わる荷重の最悪の応力）。MitCad では荷重ケースを手で足す |
| 棒の骨組みから始める | 研究にある（トラスの配置の最適化。密度法の結果を骨組みに直す arXiv:1906.07631） |
| 完成した形の厚さを測り、入力した最小幅を割れば不合格にして直す | 調べた範囲では、同じことを書いた文書は見つからない。MitCad は Smallest Member を目安とし、半分ほどまで細くなると書く。Abaqus も正確な最小の厚さは保証できないと書く。SolidWorks は指定した寸法の制限を守ると書く（守り方と測り方は未確認） |

SolidCraft にも外部のプラグインがある（`0ndrec/solidcraft-topopt`、残す体積を決めて一番硬い形を求める方式）。
