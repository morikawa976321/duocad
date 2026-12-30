# 形状最適化の検証を別の Mac に任せる

複数のエージェントで検証を並列に回すとデスクトップ PC(Windows、14 スレッド・31.7GB・RTX 5060 Ti)の CPU とメモリが埋まる。
その一部を、手元にある別の Mac(MacBook Pro、Apple M1 Pro・10 コア・32GB、macOS、ssh の接続名は `mbp`)へ移す。
**2026-12-19 時点で、検証用作業場 `duocad-lab` の `one.py`(作る → 傾き採点 → score2 の1本)の方式のうち、peel・plus・plus2・ball-peel・lsc・core・corec・ls・grow・fix-<方式>・gs を、Mac でまるごと流して Windows と照合した(確認していない方式は無い)。**
製品のコード(このリポジトリ)は変えていない。Mac で動かすための道具と修正は、リポジトリの外の `duocad-lab/mac_overlay/` にある(「置き場所」)。

関連: 解法の使い分けは [TOPOPT_SPEED.md](TOPOPT_SPEED.md)、機械をまたぐと答えの末尾が合わない話は [TOPOPT_GPU.md](TOPOPT_GPU.md)。

## 結論

| 方式(`one.py`) | Mac でまるごと通ったか | Windows との一致 | 時間(Mac / Windows) |
|---|---|---|---|
| `peel`(製品そのままの探索) | 題材 r00・r01・r38 | r00・r38 は完全一致(頂点の差 1.6e-12mm 以内)。**r01 は別の形**(下の「機械をまたぐ差」) | 探索の1評価あたり同程度(0.48〜0.90 秒 / 0.53〜0.74 秒) |
| `plus`(傾いた荷重の円錐・球・幅の修理を入れる) | r00 | 完全一致(頂点の差 0)。採点の数値は相対差 2.4e-11 以内 | 全体 1624 秒 / 1135 秒(約 1.4 倍) |
| `plus2`(`plus` が断られたとき条件を変えてやり直す) | r36(全部断られる)・m05(1回やり直して合格) | r36 は記録が完全一致、m05 は形の重なり率 0.999999999 | m05: 373 秒 |
| `ball-peel`(完成形に最小幅の球だけ足す) | r00 | 形は完全一致、数値は相対差 1.5e-10 以内 | 約 200 秒 |
| `lsc`(2回目のレベルセットに傾いた荷重) | r00 | 形の重なり率 1.0、数値は相対差 8.5e-11 以内 | 355 秒 |
| `lsc2`(`lsc` の直し) | m00(合否は Windows と同じく不合格) | 形は完全一致(重なり率 1.0)、数値は相対差 9.1e-12 以内 | 全体 579 秒 |
| `core`(`coresdf` レーン) | r00 | 形は完全一致(重なり率 1.0)、数値は相対差 2.0e-10 以内、合否も同じ | 探索 72 秒 / 157 秒 |
| `corec`(`coresdf` レーン) | r00 | 完全一致、8.4e-12 以内 | 探索 1376 秒 / 622 秒(Mac が約 2.2 倍遅い) |
| `ls`(`lsnull` レーン) | r00 | 完全一致、1.2e-10 以内 | 全体 217 秒 |
| `grow`(`relight` レーン、`peel` の完成形が出発点) | r00 | **別の形**(重なり率 0.985、体積 18200 と 18235 mm³)。合否は同じ(どちらも精密格子の安全率と幅で不合格) | 探索 1617 秒 / 2277 秒 |
| `fix-<方式>`(`relight` レーン) | fix-peel の r00 | 完全一致、数値は 2.0e-9 以内 | 探索 297 秒 / 966 秒 |
| `gs`(`groundstructure` レーン) | r00 | 完全一致、2.9e-10 以内 | 探索 205 秒 / 277 秒 |
| tilt 採点・score2 の段階だけ | r00 など | 数値 1.6e-10 以内 | tilt は Mac が遅いことがある(r01 で 38 秒 / 12 秒) |

- **別レーンの方式(core・corec・ls・grow・fix・gs)の時間の欄は粗い。** Mac は6本同時(core・corec・ls・grow・fix-peel・gs)の最中の値で、Windows はキュー実行時(他のエージェントと競合していた)の値であり、再実行ではない。これらの題材は r00(小さい題材)の1本ずつで、大きい題材での比は未測定。
- **方式×題材の網羅ではない。** 各方式は題材1〜2本ずつ(別レーンの方式は r00 の1本ずつ)で確かめた。
- 同じ題材を Mac で2回流すと、頂点まで同じ結果になる(r01 で確認)。Windows の再実行も同じ。
- 別レーンの6本(core・corec・ls・grow・fix-peel・gs)も同時に流して全部通った(実時間 217〜1755 秒、メモリは測っていない)。
- 3本を同時に流しても、1本あたりの秒は単独のときより 3〜8% しか伸びなかった(peel の r00・r01 と plus の r00)。探索はほぼ1スレッドで(r38 で平均 1.45 コア)、10 コアの Mac に数本並べられる。1プロセスのピークメモリは peel で 1.7〜2.3GB、plus で 4.2GB。swap は使わなかった。

## 機械をまたぐ差(peel の r01・grow の r00)

確かめた中では peel の r01 と grow の r00 だけ、Mac と Windows で探索の道筋が分かれた(grow の r00 は上の表のとおり形の重なり率 0.985。合否は同じ)。以下は peel の r01。評価回数が 426(Windows)と 489(Mac)、体積が 33305 と 33384 mm³、形の重なり率 0.960。
採点の合否の理由も変わる: Windows は最小幅だけ、Mac は最小幅と精密格子の安全率(2.023 が 1.992 に下がり目標を割る)。
同じ機械では毎回同じなので、実行ごとの揺らぎではなく機械の違い(BLAS の丸め方などと見られるが、原因は調べていない)。
peel の r00・r38(評価上限の 1000 回まで)・plus の r00・core・corec・ls・gs・fix-peel は一致したので、常に分かれるわけではない。

**方式を比べる組は、全部を同じ機械で回す。** 1本の途中で機械を混ぜない。結果には機械名を残す(`macrun.py` は `<タグ>.host.txt` に書く)。

**方針(2026-12-19 決定):** 機械が変わるだけで合否が変わる実装は、実装の側の問題として扱う。目標は、機械によって合否が変わらない堅牢な方式にすること。
機械ごとに形や数値が違うこと自体は許容する。上の「同じ機械で比べる」は、堅牢になるまでの暫定の運用で、堅牢化はまだ着手していない
(分かれる原因の調査もしていない)。

## Mac で何が違うか

- **GPU は使えない。** CuPy は入れず、CPU の経路で動く。score2 の CPU 経路は Mac が Windows の CPU より速く、GPU とは並ぶ(下の表)。
- **`pypardiso`(MKL、x86 専用)は動かない。** レーンのコードは `import pypardiso` を直に呼ぶので、同じ名前で `PyPardisoSolver(mtype=2)` の `factorize`・`solve`・`free_memory`・`set_phase`・`set_iparm` を実装した代役モジュール(cvxopt 1.3.3 の CHOLMOD)を、venv の `.pth` で通す。Mac の中に Linux を作っても aarch64 で MKL の wheel が無く、Rosetta も無く、管理者権限も無いので代わりにならない。
- **Windows 専用の API を、Mac 側のコピーにだけ直す**(`macpatch.py`、何度流しても同じ): `memguard.py`(`ctypes.WinDLL`)は何もしない代役に、`tiltlib.peak_mem_gb`(`ctypes.windll`)は `getrusage` に、`one.py` の `.venv/Scripts/python.exe` は `.venv/bin/python` に替える。Windows 側のファイルは変えない。
- **作る段階の解法:** `peel` は製品の経路(`scipy` の直接解法と CG)で、pypardiso を通らない。`plus` 系・`lsc`・傾き採点は代役モジュール(CHOLMOD)を通る。

### 疎直接解法の実測(同じ剛性行列を解く)

`ref/score.py path600` の剛性行列(`K_ff`)を3つの測定格子で取り、Windows の pypardiso と Mac の CHOLMOD で解いた(分解 + 求解の秒。Windows は CPU 負荷 76% の最中)。

| 測定格子 | 自由度 n | 非零数 | Windows pypardiso | Mac CHOLMOD | Mac のピーク |
|---|---|---|---|---|---|
| 1.0mm | 39,573 | 2.4M | 0.33〜0.54 + 0.18〜0.21 | 0.58 + 0.25 | 0.53GB |
| 0.67mm | 128,352 | 8.1M | 1.26〜1.78 + 0.80〜0.91 | 2.5 + 1.29 | 1.76GB |
| 0.5mm | 294,075 | 19.0M | 3.6〜3.8 + 2.6〜2.8 | 7.2 + 4.1 | 4.4GB |

CHOLMOD は pypardiso の約 1.4〜2 倍遅く、`scipy` の `splu` より約 22 倍速い(0.67mm の `splu` は Windows で分解 55.7 秒)。解の相対差は 1.8e-13〜2.8e-12、コンプライアンスは 11〜12 桁一致した。

### score2 の CPU 経路(`ref/score2.py path600`、1本 3 スレッド)

| 条件 | 1本の秒 | 1分あたりの本数 |
|---|---|---|
| Mac 1本 | 35.1 | 1.7 |
| Mac 3本同時 | 35.6 | 5.1 |
| Mac 5本同時 | 51.4 | 5.8 |
| Windows CPU 1本 | 62.5 | 1.0 |
| Windows CPU 3本同時 | 76.4 | 2.4 |
| Windows GPU 1本 | 24.3 | 2.5 |
| Windows GPU 3本同時 | 36.7 | 4.9 |

Mac と Windows の結果は相対差 1.6e-11 以内で、離散の場は一致した。Mac の1本あたりのピークメモリは 3.25GB。

## 使い方

`duocad-lab` は git の外。投げる前に `mac_overlay/machines.py` で空きを見る(読むだけ)。

### どんな台本でも(`job.py start --on mac`、2026-12-30)

デスクトップの順番待ちと同じコマンドに `--on mac` を足すだけで、Mac で流れる。`wait`・`list`・`kill` も同じように使える。

```powershell
python %USERPROFILE%\mf\duocad-lab\job.py start <名前> --on mac --mem 2.5 --threads 2 -- <コマンド>
```

- **台本は Windows 用のままでよい。** `C:/…` と `/c/…` の絶対パス、`.venv/Scripts/python.exe`、`cygpath`、`windll`・`msvcrt`・`creationflags` は Mac の側で読み替える。Mac の bash は 3.2 なので、連想配列を使う台本は zsh の sh 互換で流す。
- **入力は挙げなくてよい。** `duocad-lab` のコードとデータ(約 6.5 万個・12 GB)を Mac の写しに合わせてから使う。初回は約 8 分、2 回目からは変わった分だけで、投げてから結果が戻るまでの上乗せは約 30 秒。`duocad-lab` の外は、コマンドに書いたファイルと同じフォルダの台本だけを送る。ほかは `--in` で挙げる。
- **1 本ごとに専用の作業場で流す。** 始めたあとに書かれたファイルを、全部同じ場所へ戻す。流している間に手元でも変わったファイルは上書きせず、`jobs/<名前>.mac/` に置いて記録に書く。
- **途中で切れても失わない。** 手元の監視役が落ちても Mac の計算は続く。同じ名前・同じコマンドで投げ直すと付き直し、出力を回収する。Mac に無いレーンの環境は、初めて使うときに自動で作る。
- **動かないもの:** NVIDIA の GPU を直接使う計算(FEM は CPU に切り替わる)と、`powershell`・`tasklist` を呼ぶ台本。
- **送らないもの:** 点で始まるファイル(`.env`・`.mcp.json` など)、名前に secret を含むもの、ThinkPad の接続先。環境変数は、台本が読む名前のものだけを渡し、鍵やトークンの名前は渡さない。
- **確かめ:** 芯の仕上げ(kb46、`wrap9.py shaveH`)は、同じ出発形から `macrun.py` で流した形と、網目も場もビット一致。
  完成形の検査(`lanes/loop/diag_side/final_check.py`)は 18 形で、粗い格子の 70 点は確かめた 4 形でデスクトップと 3e-10 以内。細かい格子で押し直す 5 点は、一部だけ 0.01〜0.7 % ずれ、残りは一致する(粗い格子の点から等距離にある面のどれを押すかが機械で替わるためとみられる)。時間は合計 371 秒が 197 秒(どちらもほかの計算と同時)。
  骨組みの探索 `lanes/cutrate/sk.py`(`windll` を使う)と `lanes/seat/lumpsweep.py` も流れた。
- **題材の出発形がデスクトップと Mac で最後の桁だけ違うものがある**(`corec11_kb46_s0.npz` の頂点は 6e-14 mm まで)。`macrun.py` は Mac に置いてある方を、`--on mac` はデスクトップの方を読む。比べる組はどちらか片方の流し方に揃える。

### 題材と方式の一覧(`macrun.py`)

Windows で次を流す(標準ライブラリだけ):

```powershell
python %USERPROFILE%\mf\duocad-lab\mac_overlay\macrun.py <一覧.txt> --jobs 4
```

一覧は `queue1.py` と同じ `方式 題材 タグ [dx dy dz]`。方式は上の表の確認済みのもの、題材は `rand/`・`rand_m/`・`hang/`・`cases4.json` にあるものだけ(それ以外は起動前に断る)。

1. Mac のコードが手元と同じなら送らない。違えば、走っている計算(専用の作業場で動く `--on mac` のものは除く)が全部終わるのを待ってからレーンのコードを tar で送り、`macpatch.py` を当てる。`uv.lock` が変わっていれば Mac の venv を作り直す。
2. `claims/<タグ>` に `mbp` と書いて取る。`queue1.py` のワーカーは `touch` で取るので、取られたタグは互いに飛ばす。
3. Mac で `nohup one.py ...` を起動する(ssh が切れても止まらない)。この一覧から同時に流す本数は `--jobs`(既定は全体の上限と同じ 10)まで。次の1本を始めるのは、ほかのセッションの分と直接始めた計算も数えたうえで、Mac の CPU と空きメモリに余りがあるときだけ(`mac_slots.py` の `short`)で、足りなければ並んだ順に待つ。
4. 終わった本の `out/<タグ>.*` を Windows の `out/` に戻す。`.json` を最後に置く(完了の印)。
5. `plus2`・`ball-peel` は出発点を `out/` から読むので、`plus_<題材>_s0.*`・`peel_<題材>_s0.npz` を先に Mac へ送る。無ければ飛ばす。

- **中断しても Mac の本は止まらない。** 同じ一覧でもう一度流すと、走っている本に付き直し、終わっていれば回収する。Mac 側で印なしに消えた本は、印を外して流し直せる。
- `--dry` で何をするかだけ表示し、`--no-sync` でコードを送らない。`--root` で戻す先を変えられる(試験は別の場所で行った)。
- venv に後から `pip install` した部品は同期しない。
- 戻した結果は普通のタグとして `out/` に並ぶので、`*_s0.score2.json` を拾う集計(`wall4.py`・`audit.py`)にも入る。

## Mac 側の準備と返却

- 作業は Mac のユーザー領域だけ(`~/work/duocad-lab/`・`~/.local`)で行い、管理者権限は使わない。借用機なので、返却時は `~/work`・`~/.local/bin/uv`・`~/.local/bin/uvx`・`~/.local/share/uv`・`~/.local/bin/python3.14` を消す。
- 入れたもの: uv(0.11.7、ハッシュ確認済み)と Python 3.14.4。レーンごとに `uv sync --frozen`(gpu extra なし)→ `uv pip install pyamg cvxopt` → 代役モジュールの `.pth`。 `macrun.py` が同期のとき、tilt・groundstructure・relight・coresdf・lsnull の各レーンで、venv が無ければ作る(uv のキャッシュが効くと数秒)。
- **秘密は送らない。** `*secrets*`・`duocad_settings.json`・`.claude`・`.mcp.json`・`.env*`・`.git`・`.venv` は同期の対象から外してある。接続先の情報はこのリポジトリに書かない。
- Mac 側のコード・venv は、`macrun.py` が送った時点のコピー。他のエージェントが `lanes/*` を更新しても、次に同期するまで反映されない(`--no-sync` のときは古いコードのまま流れる)。

## 置き場所

`duocad-lab/mac_overlay/`(git の外):

| ファイル | 中身 |
|---|---|
| `macrun.py` | 一覧を Mac に渡して流し、結果を戻す(上の「使い方」) |
| `mac_slots.py` | Mac で走行中の計算を数え、始めてよいかと順番を決める(`macrun.py` が ssh で流し込む) |
| `macjob.py`・`mac_ws.py` | `job.py start --on mac` の中身。前者が Windows、後者が Mac で動く |
| `macwin/` | Windows 用の書き方の読み替え(`--on mac` の計算だけに効く) |
| `machines.py` | デスクトップ・Mac・ThinkPad の空き・負荷・電力を見る |
| `macpatch.py` | Mac 側のコピーだけに当てる最小の修正 |
| `pypardiso/__init__.py` | pypardiso の代役(CHOLMOD) |
| `bench/` | 疎直接解法の測定(`kmake.py`・`kbench.py`) |
| `peelcmp_compare.py`・`peelcmp/` | Windows と Mac の出力の照合(形の重なり率・数値の差)と、その入力 |
