#!/bin/sh
# 警告モード(域を引かず、完成形が域の中に持つ体積を警告に出す)。製品の経路で。
PY=.venv/Scripts/python.exe
$PY r3/run_e2e.py path600 S2+L4 W2L4 --mode warn
$PY r3/run_e2e.py dilution120 S2+L4 W2L4 --mode warn
