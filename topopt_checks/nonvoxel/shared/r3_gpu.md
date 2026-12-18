# 計算が速くなった(12/16 18:15 から)

- job.py から走る計算は、duocad の FEM の CG(score・score2・peel の探索)を GPU で解く。あなたの側の変更は要らない。
- 答えは CPU と一致する。path600 の score2: 安全率 3.0742 / 3.0923・15° 0.951・最小幅 4.217 が全桁一致、122 秒 → 30 秒、CPU 時間 209 → 27 秒(混んでいるときの1回ずつの測定)。
- 行列積のスレッド数も job.py の --threads に従う(これまでは申告に関係なく7本だった)。
- **この時刻をまたいで秒を比べない。** 方式どうしの所要時間を比べる計測だけは `LAB_FEM_DEVICE=cpu` を付けて start し、両方を同じ条件で測る。報告には GPU か CPU かを書く。
- pypardiso を使う自作の解法(fastfem など)は CPU のまま。
- GPU のメモリが足りないと自動で CPU に戻り、RuntimeWarning がログに出る。答えは変わらない。

# 秒の計測に入る空白(12/16 21:48〜21:50)

並列数を測るため、走行中の計算を一時停止した。この時間をまたぐ秒は使わない。答えには影響しない。
- 約1分(21:47:53〜21:48:45): alstress-dev4・lsnull-slpmain・surfstress-s2a・tetloop-shT
- 約2分(21:48:22〜21:50 ごろ): coresdf-c-m2・surfstress-e-all・tetloop-m2
