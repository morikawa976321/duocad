import sys, time, numpy as np
sys.path.insert(0, "mmc")
from frame import FrameProblem
# 片持ち梁: 長さ 50、r=3、先端荷重 100N → 根元 σ = M/Z = 5000/(π·27/4)=235.8
fp = FrameProblem([("A", (-5, -5, -5), (0, 5, 5), "fixed"), ("B", (50, -5, -5), (55, 5, 5), "load")], (50, 0, 0), [(0, 0, -100.0)])
nodes = np.array([[0, 0, 0.0], [50, 0, 0.0]])
t = time.perf_counter(); s = fp.solve(nodes, [(0, 1)], [3.0]); print(s, "expect 235.8 at root", time.perf_counter() - t)
