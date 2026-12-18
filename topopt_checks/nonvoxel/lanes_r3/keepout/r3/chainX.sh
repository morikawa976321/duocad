#!/bin/sh
# 1本の仕事として順に回す(同時に走らせる数を2本までに抑えるため)。
PY=.venv/Scripts/python.exe
SC=<lab>/ref/score2.py
sh r3/batch3.sh
sh r3/batch5.sh
$PY $SC dilution120 r3/out/e2e/S2_dilution120.npz --json r3/out/score/S2_dilution120.json > /dev/null
$PY -m pytest tests/topopt/test_design_space.py tests/topopt/test_member_volume_gate.py tests/topopt/test_optimize_backend.py tests/topopt/test_optimize_steps.py tests/topopt/test_auto_keepout.py -q -o addopts= --topopt -x
$PY r3/warn_check.py hanger_bar_attachment_200n.json hanger90 S1+L4 <lab>/ref/baseline/hanger90.npz
sh r3/batch4.sh
