#!/bin/bash
# 裏取り: 種 0 をやり直した T の形を四面体の物差しで測る。
cd <lab>/lanes/tetloop
export PYTHONIOENCODING=utf-8
P=.venv/Scripts/python.exe
O=r3/out
for c in dilution120 path600; do
  while [ ! -f $O/score2_rep_${c}_T_seed0.json ]; do sleep 30; done
  $P r3/measure.py $c=$O/rep_${c}_T_seed0.npz=$O/m_rep_${c}_T_seed0.json --what loop,fine --seeds 1,2,3
done
