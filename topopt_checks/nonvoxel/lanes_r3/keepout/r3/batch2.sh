#!/bin/sh
# path3000: (1) 探索の基準を 2.4 倍から 1.0 倍に緩めたとき、(2) 荷重を 0.4 倍(1200 N)に下げたとき。
PY=.venv/Scripts/python.exe
$PY r3/run_e2e.py path3000 S2 S2f1 --factor 1.0
$PY r3/run_e2e.py path3000 S2 S2ls04 --load-scale 0.4
