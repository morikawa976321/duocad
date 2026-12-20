# 5回目の調査のコード（2026-12-19〜21）

剥がし（今の方式の作り直し）・芯骨格の改良版・レベルセットの3方式を、ねじ留めの部品に近い題材で作り直した記録。
結論は [docs/TOPOPT_SDF_REMODEL.md](../../../docs/TOPOPT_SDF_REMODEL.md) の 12 節、途中の試作と採否は [LOG.md](LOG.md) にある。

製品のコードではなく、pytest はここを走らせない。

## 方式と実行口

| 方式 | 探索 | 仕上げまで通したときの名前 |
|---|---|---|
| 剥がし（`pI-hull`） | `ls/peels_v9.py`（`peels_v4.py`〜`v7`・`run2c.py` を読み込む） | `qE-pI-hull` |
| 芯骨格（`corec10`） | `final/sdf_v12.py`（1ファイルで完結。仕上げは `sdf_v11.py` も読み込む） | `sE-corec10` |
| レベルセット（`lsc9`） | `ls/run2j.py`（`run2e.py` に直しの部品を足す） | `qE-lsc9` |

- 共通の仕上げは `final/shaveE.py`（第14版）。`s` は完成前の形から、`q` は探索の距離の場から始める。
- `peels_v8.py`（`pH-hull`）・`sdf_v9.py`（`corec7`）・`sdf_v10.py`・`peels_v6.py`（`pF-hull`）・`run2h.py`（`lsc7`）は、比べる相手にした前の版。
- `loop/freeze_E.sha256` は、調整に使っていない 18 題材を流す前に固定した 33 ファイルのハッシュ。写しは固定したものと同じ中身だが、33 のうち 10 ファイルは改行が CRLF だったので、git から取り出したファイルのハッシュは改行の違いで合わないことがある。

- 固定した後の試作: `final/shaveF.py`＋`fincache2.py`（第15版。大きい題材の時間を減らす）、`final/sdf_v13.py`（`corec11`。設計空間の縁で材料が消える欠陥の直し）、`ls/peels_v12.py`（`pL-hull`。働きの低い部材をまるごと外す）、`ls/peels_v11.py`（`pK-hull`）と `ls/run2m.py`（`lsc11`。どちらも、ぼかしで設計空間の外を数えない）。採否は LOG.md。

- 完成形を測る道具: `final/len_stat.py`（部材の長さと太さ）、`final/skel_rule.py`（骨組みの段階で方式を1つに絞る規則の検証。不採用）、`final/drill_room.py`（太い部材に穴を開ける余地の見積もり。不採用）。`final/shaveE1.py` は第14版を `corec11` に使うための読み込み役。

- 第16版の試作（固定前）: `final/shaveG.py`（大きい題材で進まない計算を省く、時間の上限、補強で届かないときに一様に太らせる、幅を守る範囲を格子の大きさに合わせる）と `final/skip_count.py`（作り直しの見送りの数え上げ）。`final/one9.py` は方式名から各段を呼ぶ入口で、`corec12`（芯骨格の骨組みを2つ作って選ぶ）もここにある。

## そのほか

| ファイル | 中身 |
|---|---|
| `final/gen_real.py`、`final/real/k1〜k6.json` | 調整に使った 6 題材 |
| `final/gen_realb.py`、`final/real/kb00〜kb17.json` | 調整に使っていない 18 題材 |
| `final/cases4.py` | 題材を各方式の実行口へ登録する |
| `final/slab_t.py`、`final/rod_t.py` | 採点の最小幅に必ず通る板と丸棒の太さを、向きごとに数える |
| `final/one.py`、`final/wrap.py`、`final/peels_wrap.py`、`final/queue9.py` | 1本を作って採点する実行口と、一覧を順に流すもの |
| `final/fincache.py`、`final/fixmem.py` | 仕上げの無駄な計算を省く部品と、検査の格子を空きメモリで変えないための部品 |
| `ls/judge.py`、`ls/repair.py`、`ls/floor.py` ほか | 採点の速い写しと、探索の仕上げの直し |
| `loop/cmp.py`、`loop/kb_stats.py`、`loop/kb_table.py` | 比較の表、版どうしの体積の比、3方式の中で一番軽い形との比 |

## そのままでは走らない

作業用のフォルダ（`lanes/<担当>/` に `duocad` の写しと `.venv` がある形）を前提にした当時の写しで、置き場所を直していない。

- 元の置き場所は、`final/` が `lanes/final/`、`ls/` が `lanes/tilt/r3/ls/`（`tiltlib.py` だけ `lanes/tilt/r3/`）、`loop/` が `lanes/loop/`。
- ほかに `lanes/coresdf/`・`lanes/lsnull/`・`lanes/tilt/` の担当のコード（[lanes_r3/](../lanes_r3/) にある）と、`topopt_checks/sdf_remodel/` の `bench_common.py`・`h8i9_fem.py`・`proto_sdf_remodel.py` を読む。
- 追加で要る部品は pypardiso。
- 形のデータ（`.npz`）と実行ログは入れていない。
