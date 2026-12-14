"""細格子を使わず、骨組み代理だけで配置を最適化して結果を見る(初期配置の当たりを付ける道具)。"""
import sys, time, numpy as np
sys.path.insert(0, "mmc")
from cases import initial_layout, make_domain, frame_problem
from frame import optimize_layout, prune
name = sys.argv[1]; variant = sys.argv[2] if len(sys.argv) > 2 else "truss"
k0 = float(sys.argv[3]) if len(sys.argv) > 3 else 1.5
dom = make_domain(name); fp = frame_problem(dom)
lay = initial_layout(name, variant)
r_min = dom.case.min_width / 2 + 0.3
t0 = time.perf_counter()
lay, info, k = prune(fp, lay, np.full(len(lay.bars), k0), 40 / 2.05, r_min, 12.0, tilt_sigma=40.0, max_tries=4)
print(round(time.perf_counter() - t0), info)
for (i, j, r) in lay.bars:
    print(np.round(lay.nodes[i], 1), np.round(lay.nodes[j], 1), round(r, 2))
lay.save(f"mmc/runs/frame_{name}_{variant}.json")
dom.case.prob.cleanup()
