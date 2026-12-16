# lshybrid(レベルセットの多点出発と組み合わせ)のメモ

- **`job.py wait` は、ログの末尾に cp932 で出せない文字(²・³ など)があると例外で落ち、終了コード 1 になる**(仕事そのものは終わっている)。
  `PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe LAB/job.py wait ...` で呼ぶ。
- clone に `models/`(git 管理外)が無いと `bench_common.load_problem` が落ちる。`cp -r LAB/lanes/levelset/models ./models`。
- レベルセット 2 回目のコードは clone の `topopt_checks/nonvoxel/lanes/levelset/ls/` に入っている(`run2.py <case>` で 1 条件)。依存は pypardiso・pyamg・scikit-image だけ。
- 1 本の最大メモリ(Windows の peak working set)は、dilution120 の `run2.py` 全体で **5.1 GB**。仕上げの 0.5 mm 格子の安全率(PARDISO の分解)が効く。
  `--mem 1.5` の申告では足りない。粗い段(2 mm → 1 mm)だけなら小さい(測定は REPORT_r3.md)。
- 負荷のあるときの `job.py` は、メモリ申告の大きい仕事が先頭で詰まると後ろが 10 分以上動かない。申告は実測の最大に合わせる(過大に申告しない)。
- **job.py の順番待ちは実質「古い順にだけ始まる」**(5 分以上待っている前の仕事があると、後ろの小さい仕事は抜けない)。12/16 夜は 1 本が始まるまで 1〜2 時間かかった。
  新しい仕事を足すより、走っている仕事に一覧ファイルを読み直させて(`r3/ls/worker.py`・`score_worker.py`)後から行を足す方が速い。
- 1 本のピーク: レベルセットの粗い段(2 mm → 1 mm)1.4 GB、仕上げ(0.667 mm)5.5 GB(hanger90 の仕上げも 5.5)、score2 は dilution120 で 2.3 GB、dilution300・hanger90 で 4.1〜5.5 GB。
- サブエージェントとして走ると、`REPORT_r3.md` などの報告書ファイルの Write がハーネスに拒否される(`Subagents should return findings as text`)。報告は最後の返答に書く。
- 仕上げの自己判定(0.667・0.5 mm の安全率 ≥ 2.0 と最小幅)は score2 とほぼ同じ: 51 件中 50 件で合格が一致、合格どうしの体積差は ±1.3%。score2 を待てない探索の中間評価に使える。
