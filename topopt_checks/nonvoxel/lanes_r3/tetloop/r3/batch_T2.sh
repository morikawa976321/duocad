#!/bin/bash
# 段取り3(反復全体)の T。
cd <lab>/lanes/tetloop
export LS_AMG_CELLS=50000 PYTHONIOENCODING=utf-8
P=.venv/Scripts/python.exe
for c in dilution120 path600 dilution300; do
  $P r3/tloop.py $c --arm T --tag s3_${c}_T
done
