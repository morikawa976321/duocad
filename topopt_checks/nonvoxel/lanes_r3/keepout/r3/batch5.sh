#!/bin/sh
# 手置き(tier A)の除外で、製品の経路をそのまま回して時間を測り直す。自動の除外の回(S2)と同じ負荷の下で比べるため。
PY=.venv/Scripts/python.exe
$PY r3/run_e2e.py path600 none HA --hand A
$PY r3/run_e2e.py dilution120 none HA --hand A
