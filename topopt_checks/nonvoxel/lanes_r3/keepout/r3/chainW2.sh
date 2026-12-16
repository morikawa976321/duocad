#!/bin/sh
# path3000 の荷重を 0.6 倍・0.5 倍にして、製品の既定の基準(探索 2.4 倍)で形が出るか、出た形の安全率を見る(0.4 倍は出た: S2ls04)。
# chainW.sh は --load-scale 0.$s に 06・05 を渡して 0.06 倍・0.05 倍を回してしまった(その出力は捨てた)。
PY=.venv/Scripts/python.exe
for pair in L60:0.6 L50:0.5; do
  tag=${pair%%:*}
  sc=${pair##*:}
  $PY r3/run_e2e.py path3000 S2 S2$tag --load-scale $sc
  if [ -f r3/out/e2e/S2${tag}_path3000.npz ]; then
    $PY r3/score_scaled.py path3000 $sc r3/out/e2e/S2${tag}_path3000.npz --json r3/out/score/S2${tag}_path3000.json > /dev/null
  fi
done
