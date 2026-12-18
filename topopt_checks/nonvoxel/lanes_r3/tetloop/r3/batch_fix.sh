#!/bin/bash
# 記録の不具合(round(inf))でメッシュを保存できなかった揺れの2本を、保存済みの 1 mm の場から仕上げ直す。
cd <lab>/lanes/tetloop
export PYTHONIOENCODING=utf-8 LS_AMG_CELLS=50000
P=.venv/Scripts/python.exe
O=r3/out
$P r3/tloop.py dilution120 --arm V --shift 0.333 --from-psi2 $O/sh_dilution120_V_d333_psi2.npy --tag sh_dilution120_V_d333
$P <lab>/ref/score2.py dilution120 $O/sh_dilution120_V_d333.npz --json $O/score2_sh_dilution120_V_d333.json > /dev/null 2>&1
T_SEED=2 $P r3/tloop.py dilution120 --arm T --from-psi2 $O/sh_dilution120_T_seed2_psi2.npy --tag sh_dilution120_T_seed2_fin
$P <lab>/ref/score2.py dilution120 $O/sh_dilution120_T_seed2_fin.npz --json $O/score2_sh_dilution120_T_seed2_fin.json > /dev/null 2>&1
