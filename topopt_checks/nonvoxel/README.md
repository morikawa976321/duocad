# 非ボクセル形状最適化の試作と検算（2026-12-14）

「ボクセルの材料削除」以外の方式で形状最適化を作れるかを、方式ごとに別の担当（Claude Opus 5.5）が並行して試作した記録。
結果と判断は [docs/TOPOPT_SDF_REMODEL.md](../../docs/TOPOPT_SDF_REMODEL.md) にある（事前の調査が8節、1・2回目の結果と四面体での検算が9節、3回目が10節）。

製品のコードではなく、pytest はここを走らせない。

## 結論（1・2回目）

3回目（2026-12-16〜17）の結論は 10 節、乱数の題材で堅牢さを比べ直した結論は 11 節、3方式を作り直した5回目（`lanes_r4/`、2026-12-19〜21）の結論は 12 節にある。合格形を一番多く出したのは芯骨格の改良版で、レベルセットは見送る。

体積 mm³（小さいほど軽い）。今の方式（除外つき）と同じ合否を通った形の中で一番軽いもの。

| 条件 | 今の方式 | 試作で一番軽い合格 |
|---|---|---|
| `dilution 120N` | 15,091 | 10,624（レベルセット1回目） |
| `dilution 300N` | 19,524 | 18,423（レベルセット2回目） |
| `path 600N` | 10,403 | 10,365（レベルセット1回目） |
| `path 3000N` | 解なし | 合格なし |
| 実機モデル 90N | 142,418 | 合格なし（今の方式も最小幅は不合格） |

- 軽くなるのはレベルセットの `dilution` だけで、幅は設定しだい（`dilution 120N` は条件ごとに手を入れると −30%、全条件を同じ設定にすると −12%）。
- ボクセルの安全率と、体に合わせた四面体の網目で解いた表面の値の差は1割ほど（9.6 節）。

## 方式ごとのコードと報告

| フォルダ | 方式 | 報告 | 追加で要る部品 |
|---|---|---|---|
| `lanes/levelset/` | 境界をレベルセットで持つ（解析は格子）。`ls/` が2回目、`ls_round1/` が1回目 | [1回目](lanes/levelset/REPORT.md)・[2回目](lanes/levelset/REPORT2.md) | pypardiso、pyamg |
| `lanes/neural/` | ニューラルネットの陰関数 | [REPORT](lanes/neural/REPORT.md) | torch、pypardiso |
| `lanes/designer/` | LLM が設計者として CAD コードを直し続ける | [REPORT](lanes/designer/REPORT.md) | なし |
| `lanes/groundstructure/` | 骨組み配置（LP）→肉付け→境界の仕上げ | [1回目](lanes/groundstructure/REPORT.md)・[2回目](lanes/groundstructure/REPORT2.md) | なし |
| `lanes/surface/` | 表面を成長・削り（生物成長法） | [REPORT](lanes/surface/REPORT.md) | なし |
| `lanes/components/` | 棒の位置と太さを変数にする | [REPORT](lanes/components/REPORT.md) | なし |
| `lanes/cadparam/` | CAD の寸法を CMA-ES で最適化 | [REPORT](lanes/cadparam/REPORT.md) | cma、matplotlib |
| `lanes/tetdensity/` | 四面体の密度法（解析もボクセルを使わない） | [REPORT](lanes/tetdensity/REPORT.md) | tetgen、pypardiso、pyamg |
| `lanes/bodyfit/` | 完成形を2次四面体で解き直す検算 | [REPORT2](lanes/bodyfit/REPORT2.md) | tetgen、pytetwild、pyvista、pymeshlab、fast-simplification、pypardiso、pyamg |

- 報告は担当が書いたまま。担当の結論を親が採らなかった所は 9 節に書いてある。
- `lanes/bodyfit/REPORT2.md` の3・4章の四面体の値は誤りを含む（同じ報告の 9-1 節）。使える値は `results_r3/`。
- **tetgen は AGPL、pymeshlab は GPL。** 製品に持ち込まない。

## 3回目の担当（`lanes_r3/`）

| フォルダ | 調べたこと |
|---|---|
| `coresdf/` | 芯骨格 SDF（`topopt_checks/sdf_remodel/`）の採点し直しと作り直し |
| `lsnull/` | レベルセットの更新の制約つき最適化と、0.667 mm 格子での更新の延長 |
| `lshybrid/` | レベルセットの多点出発、今の方式との組み合わせ |
| `alstress/` | 応力制約つき密度法（拡張ラグランジュ） |
| `cutcell/` | 切断セルの解析 |
| `tetloop/` | 反復の中で2次四面体を解く |
| `surfstress/` | 今の方式の探索で応力を測る位置と、余裕の係数 |
| `tilt/` | 荷重の傾き |
| `widthshift/` | 最小幅の測り方と、格子の原点による揺れ |
| `keepout/` | 置けない所の自動判定（製品への差分は `product_changes.patch`） |
| `relight/` | 1回目の単発の方式の採点し直しと修理 |
| `review/` | まとめ（10節）の独立した検証。10.3 までで止まっている |
| `robust/` | 乱数の題材で全部の方式の堅牢さを比べ、芯骨格と今の方式の改良版を作って確かめた（11節） |
| `_parent/` | 親による採点し直しと四面体の値、所要時間の測定 |

- 各フォルダの `REPORT.md` は担当が書いたまま。文献調査は `shared/r3_survey.md`、担当への指示は `briefs/r3/`。
- 担当は Claude Sonnet（`tetloop` だけ Claude Opus 5.5 を API の課金で）。途中で親の処理が落ち、10人は引き継ぎ書つきの別の担当に替わっている。

## 他の CAD との比較

`mitcad/` は、試作の改善に使った6部品を MitCad の形状最適化でも作り、同じ採点で比べた道具と結果（2026-12-30）。

## 共通の道具

| 場所 | 中身 |
|---|---|
| `ref/score.py` | 1回目の採点（製品の `finalize` → `final_check`） |
| `ref/score2.py` | 2回目の採点（除外・0.5 mm 格子・最小幅・実機モデルを追加） |
| `ref/keepout.py` | ボルト穴・座面・固定端面の向こうの除外 |
| `ref/*_check.py`、`ref/peak_compare.py` | 細かい格子・すき間・連結成分・コンプライアンスの確かめ |
| `ref/baseline*/`、`ref/rescored/` | 今の方式の基準値と、各提出物の採点結果（JSON） |
| `briefs/`、`shared/` | 担当に渡した指示と、担当どうしの共有メモ |
| `run.py`、`progress.py`、`audit.py` | 担当を API キーの課金で並列に走らせ、進みと操作を確かめる |

## 走らせ方

リポジトリの根から、`duocad` と `bench_common` を読めるようにして走らせる。

```powershell
$env:PYTHONPATH = "$PWD;$PWD\topopt_checks\sdf_remodel"
```

採点（追加の部品なし）:

```powershell
.\.venv\Scripts\python.exe topopt_checks\nonvoxel\ref\score2.py dilution120 <形.npz>
```

レベルセット2回目（pypardiso と pyamg を足した venv で、約2分）:

```powershell
python topopt_checks\nonvoxel\lanes\levelset\ls\run2.py dilution120 --out <形.npz>
```

1回目の `dilution 120N`（10,624 mm³）は `lanes\levelset\ls_round1\lsopt.py dilution120` で作り直せる（約7分。形は `lanes\levelset\ls_out\` に出る）。

## 残していないもの・作り直せないもの

- **形のデータ（`.npz`）・ログ・会話記録は入れていない。** 形はコードを走らせて作り直す。
- 1回目の `path 600N`（10,365）と `dilution 300N`（15,342）は、担当が途中でコードを直したので同じ形にならない（9.4 節）。
- `.sh` と一部の探り用スクリプトは、担当の作業用 clone（`lanes/<名前>/` に `.venv` がある形）を前提にした当時の記録。
- 文章と JSON の中の `<lab>` は作業フォルダ、`<mf>` はその親を指す。
- コードは `d9768125` の `duocad` に対して書いた。今後の `duocad` の変更で動かなくなりうる。
- `run.py` を使うには `claude` CLI と、API キー1行のファイルを指す環境変数 `NONVOXEL_KEY_FILE` が要る。**実費がかかる。**
