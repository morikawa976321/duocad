#!/bin/bash
# 使い方: [PY=<python>] [THREADS=n] jb.sh <名前> <mem GB> <script> [引数...]   (job.py の順番待ち。ログは LAB/jobs/cutcell-<名前>.log)
LAB=<lab>
name=$1; mem=$2; shift 2
cd $LAB/lanes/cutcell
PY=${PY:-.venv/Scripts/python.exe}
.venv/Scripts/python.exe $LAB/job.py start cutcell-$name --mem $mem --threads ${THREADS:-2} -- $PY "$@"
