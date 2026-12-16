#!/bin/bash
# 修正前のコードで走った path600 の T・種2 を、保存済みの 1 mm の場から仕上げ直す。
cd <lab>/lanes/tetloop
export PYTHONIOENCODING=utf-8 LS_AMG_CELLS=50000
P=.venv/Scripts/python.exe
O=r3/out
T_SEED=2 $P r3/tloop.py path600 --arm T --from-psi2 $O/sh_path600_T_seed2_psi2.npy --tag sh_path600_T_seed2_fin
$P <lab>/ref/score2.py path600 $O/sh_path600_T_seed2_fin.npz --json $O/score2_sh_path600_T_seed2_fin.json > /dev/null 2>&1
$P r3/measure.py path600=$O/sh_path600_T_seed2_fin.npz=$O/m_sh_path600_T_seed2_fin.json --what loop,fine --seeds 1,2,3
