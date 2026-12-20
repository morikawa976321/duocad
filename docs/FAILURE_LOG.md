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
- **消すときは置き場ごと消す。** 控えを消す・まとめる処理は無い(`tools/failures.py` は読むだけ)。手で消すなら
  `records/`・`documents/`・`steps/` を一緒に消す。`steps/` だけを消すと、それを指す文書が再生できなくなる。`documents/` を消して
  `steps/` が残るのは害が無い(容量が残るだけ)ので、どの文書からも指されない STEP を探して消す処理は作らない。
- この形を知らない古い duocad は `.steps.json.gz` の文書を探さないので、新しい控えの再生は文書が無い(`FileNotFoundError`)で断る。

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
| envelope_regions | オフセットの段ごとに、結果の輪郭が元の輪郭からちょうど R・d の距離にあり、欠けも無い(許容 1e-4 mm) | `kernel_envelope._offset_error` |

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

直す作業は手で行う。以前あった無人の修正(`tools/autofix.py`・ops-daily の工程)は 2026-12-12 に廃止した。
