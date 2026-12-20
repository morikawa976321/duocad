"""レベルセットの 1/1 → 1/2 格子の受け渡しの直し(12/20)。start.attach の後に attach する。

k6 は、1/1 格子で安全率 3.9 の形を 1/2 格子へ移すと、最小幅の開きで部材が切れかけて 0.25 になり、25 反復の 14 回を回復に使って 27.5k で時間切れになった。
1. 移した場の安全率が SF_START 未満なら、届くまで場を一様に太らせてから始める。
2. 反復は ITERS まで。持ち越す形(安全率が目標以上で最も軽い)が PATIENCE 回更新されなければ打ち切る。
値は自分で置いた。
"""
import numpy as np

import core

SF_START, OFFS = 1.5, (0.0, 0.15, 0.3, 0.5, 0.75, 1.0, 1.4)


def attach(mod, iters=45):
    old = mod.evolve

    def evolve(case, psi, n, log, *a, last=False, **k):
        if last:
            return old(case, psi, n, log, *a, last=last, **k)
        got = []
        for o in OFFS:
            p = np.clip(psi - o, -1.0, 1.0)
            p[case.keep], p[~case.domain] = -1.0, 1.0
            mat, ok = mod.project(case, p)
            sf = core.strength(case, mat, want_field=False).get("sf") if ok else None
            log(f"受け渡し: off=+{o:.2f} vol={mat.sum() * case.fine.spacing ** 3:8.0f} sf={sf}")
            if sf is not None:
                got.append((sf, p))
                if sf >= SF_START:
                    break
        if got:
            psi = got[-1][1] if got[-1][0] >= SF_START else max(got, key=lambda t: t[0])[1]
        return old(case, psi, max(n, iters), log, *a, last=last, **k)

    mod.evolve = evolve
