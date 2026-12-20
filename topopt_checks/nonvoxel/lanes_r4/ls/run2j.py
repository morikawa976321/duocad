"""lsc9 = lsc8(run2i.py)+ handoff.py(格子を細かくするときの受け渡し)。引数は run2e.py と同じ。"""
import sys

import deskin
import floor
import handoff
import ladder
import repair
import run2e
import start

ladder.attach(run2e)
repair.attach(run2e)
start.attach(run2e)
floor.attach(run2e)
deskin.attach(run2e)
handoff.attach(run2e)
if __name__ == "__main__":
    if "--keep" not in sys.argv:   # 仕上げで少し足せば通るので、余裕 1 割(2.2)ではなく目標ちょうどの形を持ち越す
        sys.argv += ["--keep", "2.02"]
    if "--alpha" in sys.argv:
        ladder.lower_alpha_in_argv(sys.argv, sys.argv[1])
    run2e.main()
