#!/bin/bash
# 裏取り: 種 0 の T の反復全体をもう一度回し、同じ種で体積が再現するかを見る。
cd <lab>/lanes/tetloop
export LS_AMG_CELLS=50000 PYTHONIOENCODING=utf-8
P=.venv/Scripts/python.exe
T_SEED=0 $P r3/tloop.py path600 --arm T --tag rep_path600_T_seed0
$P <lab>/ref/score2.py path600 r3/out/rep_path600_T_seed0.npz --json r3/out/score2_rep_path600_T_seed0.json > /dev/null 2>&1
