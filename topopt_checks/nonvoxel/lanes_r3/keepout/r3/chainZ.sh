#!/bin/sh
# 既存のテストのうち build123d(fixtures)を要らないもの + 自分のテスト。
PY=.venv/Scripts/python.exe
$PY -m pytest tests/topopt/test_member_volume_gate.py tests/topopt/test_optimize_steps.py tests/topopt/test_auto_keepout.py -q -o addopts= --topopt
$PY r3/warn_check.py hanger_bar_attachment_200n.json hanger90 S2+W+L4 <lab>/ref/baseline/hanger90.npz
