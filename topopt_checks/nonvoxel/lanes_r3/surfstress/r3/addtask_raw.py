"""r3/tasks/ に、そのまま実行するコマンドを足す。  python r3/addtask_raw.py <名前> <コマンド...>"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
(HERE / "tasks").mkdir(exist_ok=True)
(HERE / "tasks" / f"{sys.argv[1]}.json").write_text(json.dumps(sys.argv[2:], ensure_ascii=False), encoding="utf-8")
print("added", sys.argv[1])
