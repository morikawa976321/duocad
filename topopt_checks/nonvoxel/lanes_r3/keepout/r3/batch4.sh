#!/bin/sh
# path3000 の全材料(自動の除外つき)を、(1) 製品が「探索を始められる荷重」と言った 0.65 倍で採点、(2) 設計空間の余白を 0.2 → 0.6 にして採点。
PY=.venv/Scripts/python.exe
$PY r3/score_scaled.py path3000 0.65 r3/out/full/S2_path3000.npz --json r3/out/score/full_S2_path3000_ls065.json > /dev/null
$PY r3/full_material.py path3000 S2 M06 --margin 0.6
$PY <lab>/ref/score2.py path3000 r3/out/full/M06_path3000.npz --json r3/out/score/full_M06_path3000.json > /dev/null
