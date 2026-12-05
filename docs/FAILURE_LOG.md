# verb の失敗の記録と改善ループ

OCCT は特定の数値でだけ失敗し、ときには例外を出さずに誤った形を返す。たとえば楕円の輪3つを包むと、R=11.5 と 15 は正しいのに
R=12 だけ面積 478.9(正しくは 1073.9)の形が返った。これを値の網羅で探すのはやめ、**実際の制作で踏んだ失敗を記録し、定期的に見て直す**
(2026-12-02 本人決定)。

## 方針

- **誤った形を黙って返さない。** verb の中で結果が取りうる範囲を確かめ、外れたら `brep_checks.KernelFailure` で断る(下の「判定条件」)。
- **値を網羅するテストは置かない。** 使い捨ての値の振り検査もしない。落ちる値は飛び飛びで、OCCT の版や入力の 1e-14 mm の差でも
  入れ替わるので、固定した格子では次の当たりを踏めない。
- **このループで直したバグには、そのケース1つだけ回帰テストを足す。** 図形は最小に削る。リポジトリは公開しているので、
  記録された文書(本人の作品)をそのまま `tests/` に持ち込まない。

## 何が残るか

`Session(failures_dir=...)` を渡したときだけ、`Session.apply`・`Session.preview`・`Session.preview_job` で verb が失敗すると
`duocad/failure_log.py` が残す。テスト・スクリプトの既定(None)は何も残さない。

| 置き場 | どのサーバ |
|---|---|
| `<data-dir>\failures\` | `--data-dir` を渡したサーバ(安定版は `%USERPROFILE%\mf\duocad-stable\data\failures`) |
| `<models-dir>\..\failures\` | `--models-dir` だけを渡したサーバ(実機検査の使い捨ての workdir。検査がわざと起こす失敗を混ぜない) |
| `<リポジトリ>\failures\` | どちらも渡さない開発版(git の外。`.gitignore`) |

- `records/<key>.json`: verb・引数・選択・確定かプレビューか・例外の型と文・起きた場所(`duocad/<file>:<行> <関数>`)・トレースバック・
  コミット・回数・最初と最後の時刻。同じ文書・選択・verb・引数・例外は1件にまとめて回数を増やす。
- `documents/<sha256>.steps.json.gz`: 失敗した時点の操作ログ(保存ファイルと同じ形)から、STEP の本文を `steps/` へ分けたもの。
  `step_gzip_base64` の値がファイルの名前(`"steps/<sha256>.step.gz"`)に置き換わっていて、`failure_log.document_text` が
  読むときに元の値へ戻す(記録したときの文書と1字も違わない)。同じ文書は1つだけ置き、名前は STEP を戻した文書の sha256。
- `documents/<sha256>.json.gz`: STEP を中に持ったままの文書。STEP の無い文書、分ける前に書いた控え、置き場の名前と同じ形の
  文字列を元から含む文書(分けると読み戻しで取り違える)がこの形になる。読むときは何も戻さない。
- `steps/<sha256>.step.gz`: 文書が取り込んだ STEP の本文。`gunzip` で STEP に戻り、名前はこのファイルの sha256。同じ STEP は1つだけ置く。
- 同じ置き場を2つのサーバが使うと、回数の更新が失われることがある(ロックはプロセスの中だけ)。記録そのものは残る。

**STEP を文書の外に置く理由**: 失敗の控えは失敗のたびに文書全体を写すので、同じ STEP が何度も積み上がる。本番の失敗の控え25件は
どれも同じ STEP(中身の違うものは4つ)を抱えていて、文書ごとに持つと計 76.6 MB、`steps/` に分けると文書 0.88 MB と STEP 3.06 MB
だった(2026-12-06 実測)。version 4 の圧縮は控えには効かない(gzip 済みの本文は控えの gz でそれ以上縮まない)。
保存するモデルの文書は1ファイルで完結させたままで、外に置くのはこの内部用の控えだけ(`docs/DESIGN_DECISIONS.md`)。

- `steps/` を作る前に書いた控えは、STEP を文書の中に持ったまま読める。書き換える移行は無い。
- **消すときは置き場ごと消す。** 控えを消す・まとめる処理は無い(`tools/failures.py` も `tools/autofix.py` も読むだけ)。手で消すなら
  `records/`・`documents/`・`steps/` を一緒に消す。`steps/` だけを消すと、それを指す文書が再生できなくなる。`documents/` を消して
  `steps/` が残るのは害が無い(容量が残るだけ)ので、どの文書からも指されない STEP を探して消す処理は作らない。
- この形を知らない古い duocad は `.steps.json.gz` の文書を探さないので、新しい控えの再生は文書が無い(`FileNotFoundError`)で断る。
  無人の修正は origin の develop で再生するので、push 済みのコードが書いた控えなら読める。

**残す種別**(`failure_log.classify`):

| 種別 | 何か |
|---|---|
| `invariant` | 判定条件が誤った形を見つけた(`KernelFailure`。`_require_valid` の BRepCheck もここ) |
| `kernel` | 子プロセスが断った(`kernel_worker.Refused`)か、`kernel*`・`brep_*`・`worker_process` のモジュールで投げた `ValueError` |
| `timeout` | 期限切れ(`kernel_worker.TimedOut`) |
| `crash` | `ValueError` 以外の例外 |

残さないもの: verbs/・catalog・selection などで投げた `ValueError`(入力の検査で断った)、`Unchanged`、選択が空・曖昧、
`LookupError`、取り消し。カーネルのモジュールの中にも入力の検査はあるので、`kernel` には入力の断りが混ざる。見たら `expected` の印を付ける。

## 判定条件

| verb | 確かめること | 場所 |
|---|---|---|
| boolean_body | 和は「大きい方以上・合計以下」、差は「相手を全部引いた量以上・元以下」、積は「小さい方以下」 | `kernel._boolean_bodies` |
| extrude・revolve(join / cut) | 同じ上下限(相手は柱・回転体を束ねたもの) | `kernel_extrude._combine_region_solids`・`extrude_faces` |
| revolve | 回転体の体積 = 回した角度 × 面積 × 重心から軸までの距離(パップスの定理) | `kernel_extrude._require_pappus` |
| fillet・chamfer | 辺が全部凸なら体積が減り、全部凹なら増える(混ざるときは見ない) | `kernel._built_blend` |
| envelope_regions | 包んだ結果が選んだ領域をはみ出さない | `kernel_sketch._closing` |

許容は入力の体積の 1e-5(`brep_checks.VOLUME_BOUNDS_RTOL`)。置いた値で、実測から決めたものではない。パップスの検算は面積・体積とも
Eps 付きの積分で求める(既定の積分は有理 B スプラインの楕円で 0.4% 外れ、正しい回転体を断った)。fillet の OCCT の結果が
判定条件で断られたときは、`kernel_overflow` の作り方へ回る(`IsDone()=False` のときと同じ)。

## 定期の確認

```powershell
.venv\Scripts\python.exe tools\failures.py list --dir $env:USERPROFILE\mf\duocad-stable\data\failures
.venv\Scripts\python.exe tools\failures.py show <key> --dir ...
.venv\Scripts\python.exe tools\failures.py replay <key> --dir ...
.venv\Scripts\python.exe tools\failures.py mark <key>... --status fixed|expected|wontfix --note "..." --dir ...
```

1. `list` で、まだ印の無い失敗を同じ種類(verb・種別・起きた場所・数値を伏せた例外文)ごとに、回数の多い順に見る。
2. `replay` で、いまの develop のコードで再現するか確かめる。終了コード 0 は再現、1 は成功(もう直っている)、2 は別の失敗。
   安定版の記録を開発用のチェックアウトで再生してよい(記録は読むだけで、安定版のフォルダには書かない)。
3. 再現したものから直す候補を選ぶ。直したら最小の図形で回帰テストを1つ足し、`mark --status fixed` を付ける。
   入力の断りが混ざっていたら `expected`、直さないと決めたら `wontfix`。
4. 印は `--marks`(既定は開発用チェックアウトの `failures/marks.json`)に置く。安定版の `data\` には書かない。
   下の無人の修正に見せたくない記録は、その印の置き場(`--marks C:\Users\tm976\mf\ops\state\duocad-autofix\marks.json`)に付ける。

## 無人の修正(2026-12-02 本人決定)

上の定期の確認を、PR のマージまで無人で回す。毎日 04:00 の ops-daily の最後の工程(`C:\Users\tm976\mf\ops\duocad-autofix.ps1`)が、
専用の clone `C:\Users\tm976\mf\duocad-autofix`(本体のチェックアウトとは別。ワークツリーではない)の中で `tools/autofix.py` を呼ぶ。
**判断は AI、合否は機械**: 直すのはエージェント `duocad-autofix`(`~/.claude/agents/duocad-autofix.md`。Sonnet・xhigh は本人指定)で、
マージするかは下の関門とレビューで決まる。develop → main も自動でマージする(本人決定)。
**検査したものと公開するものを一致させる**: 未追跡のファイルを残さず、無視されたファイルも(依存の `.venv` と `node_modules` を除き)消してから検査し、検査した SHA だけを push し、その SHA でだけ main へマージする。

0. `pending` で、まだ印の無い記録と公開待ちの数を数える。0 なら Claude を起動しない。`run` は毎回 clone を origin/develop のきれいな状態に戻してから始める。
1. 前の回の公開待ち(develop へ push 済みで main へ上がっていないもの)があれば、先に main へのマージを試し、その回はそこで終える。
2. 印の無い記録を最新の develop で再生し、通ったものに `fixed` の印を付ける。再生は `tools/failures.py replay` の最終行 `REPLAY_RESULT: same|different|passed` と終了コードの組で判定する(終了コードだけでは Python の異常終了と重なるため)。
   再生が異常終了・打ち切りになる記録があれば problem で止める(印を付けるまで毎回知らせる)。
3. 安定版の `data\models` の写しで、全作品の形の指紋(`tools/replay_fingerprint.py`)を取る。直す前の指紋はメモリだけに持つ。
   全テストを走らせ、テストごとの結果(通った・飛ばされた・落ちた)を控える。落ちていれば problem で止める。
4. エージェントが記録を分け(入力の断りは `expected`、直さないものは `wontfix`)、回数の最も多い1種類だけを直して回帰テストを1つ足す。
   印を付けられるのは、この回の候補の記録だけ。
5. 関門(1つでも落ちたら止める):
   - 作業ツリーがきれい(未追跡のファイルも無い) / 全コミットがこの回の `Autofix-Run:` の行を持ち、マージコミットでない
   - 守るファイル(`tools/autofix.py` の `PROTECTED_PATHS` と、どこにあっても `.gitignore`・`conftest.py`)・許容の定数・判定条件の行の削除・
     既存テストの書き換え(既存のテストファイルは元の内容を変えずに末尾へ足すだけ)・既存の名前の定義し直し・テストを飛ばす印に触れていない
   - バイナリとテキストでないファイルを足していない / 全コミットの差分(消した行も)・メッセージ・説明に、記録の文書の ID・長い数値・名前が無い
   - 全テストが通り、直す前に走ったテストが1つも欠けず、直す前に飛ばされていなかったテストが飛ばされていない
     (skip・xfail は書き方を問わず、走らせた結果で数える。新しいテストも飛ばされてはいけない)
   - 直した記録の再生が通る / ほかの記録の再生が打ち切り・異常終了にならない / 作品の指紋が一致する / web のビルドと常設の smoke
6. レビュー(`cursor-role.cmd review`、composer)。pass で重い指摘が無いときだけ通す(結果の形が読めなければ止める)。
   落ちたら、理由をエージェントに渡して1回だけ直させ、5・6をやり直す。
7. 関門の間に origin/develop が進んでいたら見送る(翌日やり直す)。進んでいなければ公開待ちを書いてから、検査した SHA を force なしで develop へ push し、
   main へのマージを試す。公開待ちは push の前に書くので、途中で止まっても次の回が、develop に届いていれば印と公開済みの SHA を足し、
   届いていなければ消す(届いたか判定できなければ消さずに problem で止める)。`origin/main..origin/develop` が全部この仕組みが公開したコミット(`published.json`)なら、
   develop → main の PR を作り、検査した先端の SHA に限って(`--match-head-commit`)マージする。人の作業が混ざっていたら develop までで止める。

外部コマンドはすべて上限つきで、打ち切ったら子孫のプロセスごと止める。回全体の予算は `--budget`(秒)。
検出しないもの: 依存(`.venv`・`web/node_modules`)の中身をエージェントが書き換えること。

印(`marks.json`)・公開済みの SHA・公開待ち・各回の作業ファイルは `C:\Users\tm976\mf\ops\state\duocad-autofix\`。
結果は最終行の JSON(`idle` / `deferred` / `passed` / `merged-develop` / `merged-main` / `problem`)で、
problem は ops が知らせ、直しは `autofix/<時刻>` のブランチに残る。マージした回も inbox へ1行知らせる。
安定版には、本人が画面の更新ボタンを押すまで届かない。

試運転は `--no-merge`(関門とレビューまで通して、push もマージもしない。公開待ちが残っていれば試運転せずに見送る)。
