#!/bin/bash
# 段取り5: T の反復全体を網目の種を変えて回す(種 = fTetWild に渡す頂点の並べ替え)。
cd <lab>/lanes/tetloop
export LS_AMG_CELLS=50000 PYTHONIOENCODING=utf-8
P=.venv/Scripts/python.exe
for s in 1 2; do
  for c in dilution120 path600; do
    T_SEED=$s $P r3/tloop.py $c --arm T --tag sh_${c}_T_seed$s
    $P <lab>/ref/score2.py $c r3/out/sh_${c}_T_seed$s.npz --json r3/out/score2_sh_${c}_T_seed$s.json > /dev/null 2>&1
  done
done
