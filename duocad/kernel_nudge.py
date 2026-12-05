"""指定の半径ちょうどでは丸められないとき、半径をわずかにずらして掛け直す(フィレットだけ)。

半径が隣の面の幅や前の丸めの半径と一致すると、OCCT も吸収も断る。0.0001mm ずれれば通ることがあり、duocad は 0.01mm 以内なら
指示どおりとみなすので、ずらした半径で作って使った値を結果に載せる(順序の根拠と実測は docs/decisions.md)。
"""
from __future__ import annotations

import time
from typing import Callable, Dict

#: 指定の半径に足して順に試すずらし幅[mm]。選んだ辺の全部を同じ幅でずらす(1本の連なりの中の半径は1つのまま)。
OFFSETS = (1.0e-4, -1.0e-4, -2.0e-4)

#: 掛け直しを始めない時間[秒]。最初の掛け始めから数え、次の1回が今までで一番長い1回と同じだけかかると越えるなら始めない。
#: 画面・MCP の期限(`kernel_worker.INTERACTIVE_TIMEOUT_S` = 40 秒)が切れると、断りの理由が「返事が無かった」に置き換わる。
BUDGET_S = 30.0


def with_nudges(
    radii: Dict[int, float], attempt: Callable[[Dict[int, float]], dict], clock: Callable[[], float] = time.monotonic
) -> dict:
    """`attempt(radii)` を掛け、`ValueError` で断られたら `OFFSETS` だけずらした半径で掛け直す。

    ずらして通ったときは、結果に `"used_radii": [[辺の添字, 使った半径], ...]`(`radii` と同じ順)を足す。指定の半径で通った
    ときは足さない。どれも通らなければ、指定の半径の断りをそのまま投げる。
    """
    started = clock()
    try:
        return attempt(radii)
    except ValueError as error:
        refusal = error
    longest = clock() - started
    for offset in OFFSETS:
        adjusted = {index: round(radius + offset, 9) for index, radius in radii.items()}
        if min(adjusted.values()) <= 0.0:
            continue
        begun = clock()
        if begun - started + longest > BUDGET_S:
            break
        try:
            result = attempt(adjusted)
        except MemoryError:
            raise
        except Exception:  # noqa: BLE001  掛け直しの失敗は、指定の半径の断りを置き換えない
            longest = max(longest, clock() - begun)
            continue
        return {**result, "used_radii": [[index, value] for index, value in adjusted.items()]}
    raise refusal
