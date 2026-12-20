"""lsc7 = lsc6(run2g.py)+ floor.py(採点が数えない太さの点を直さない・粗い格子で落ちた形は細かい格子を解かない)。引数は run2e.py と同じ。"""
import sys

import floor
import ladder
import repair
import run2e
import start

ladder.attach(run2e)
repair.attach(run2e)
start.attach(run2e)
floor.attach(run2e)
if __name__ == "__main__":
    if "--alpha" in sys.argv:
        ladder.lower_alpha_in_argv(sys.argv, sys.argv[1])
    run2e.main()
