"""r3/tasks/ に命令を足す。  python r3/addtask.py <順位+名前> <引数...>   (python と r3/ の相対パスは自動で補う)"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LANE = HERE.parent
name, args = sys.argv[1], sys.argv[2:]
py = str(LANE / ".venv" / "Scripts" / "python.exe")
if args[0].endswith(".py"):
    args = [py, str(LANE / args[0])] + args[1:]
(HERE / "tasks").mkdir(exist_ok=True)
(HERE / "tasks" / f"{name}.json").write_text(json.dumps(args, ensure_ascii=False), encoding="utf-8")
print("added", name)
