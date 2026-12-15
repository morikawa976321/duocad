"""4 条件の提出物をまとめて作り直す(コマンド 1 つ)。各条件の初期体積は、この担当で合格した設計部の体積の近く。

    .venv/Scripts/python.exe -u -m tetopt.all [case ...]
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: 提出物を作った設定(設計部の体積の初期値 [mm3] ほか)。探索はここから安全率 2.1 を狙って動かす。
ARGS = {'dilution120': ['--vt0', '3500', '--seat', '2.0'], 'dilution300': ['--vt0', '19500', '--seat', '-1', '--rounds', '2'],
        'path600': ['--vt0', '4000'], 'path3000': ['--vt0', '15000', '--stress-k', '2']}


def main():
    cases = sys.argv[1:] or list(ARGS)
    for case in cases:
        log = ROOT / 'work' / f'search_{case}.log'
        log.parent.mkdir(exist_ok=True)
        with open(log, 'w', encoding='utf-8') as fh:
            subprocess.run([sys.executable, '-u', '-m', 'tetopt.search', case, *ARGS[case]],
                           cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT, check=False)
        print(case, 'done; log', log)


if __name__ == '__main__':
    main()
