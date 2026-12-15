#!/usr/bin/env bash
# 提出メッシュを配置(submissions/<case>.layout.json)から作り直し、公式採点にかける。1 条件 1〜2 分。
cd "$(dirname "$0")/.."
for c in dilution120 dilution300 path600; do
  .venv/Scripts/python.exe mmc/submit.py "$c" "submissions/$c.layout.json"
done
