"""閉じた形の三角形の継ぎ目の割れを閉じる(`mesh_repair.close_cracks`)。

落ちたら、STL 書き出しが割れを残したまま書くか、割れの無い形の書く値を変えるか、塞いではいけない穴を塞いでいる。
"""
from __future__ import annotations

import numpy as np
import pytest

from duocad.boundary_check import degenerate_mask
from duocad.mesh_repair import close_cracks

#: 角の番号は 4·ix + 2·iy + iz。四角は外から見て左回り。
_BOX_QUADS = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]


def _corners(low, high):
    return [np.array([(low, high)[ix][0], (low, high)[iy][1], (low, high)[iz][2]], dtype=np.float64)
            for ix in (0, 1) for iy in (0, 1) for iz in (0, 1)]


def _box(low=(0.0, 0.0, 0.0), high=(1.0, 1.0, 1.0), skip_top=False):
    c = _corners(low, high)
    quads = _BOX_QUADS[:-1] if skip_top else _BOX_QUADS
    return [(c[a], c[b], c[d]) for a, b, d, _ in quads] + [(c[a], c[d], c[e]) for a, _, d, e in quads]


def _closed(triangles) -> bool:
    """座標が完全に一致する頂点を同じとみなして、どの辺も逆向きの2枚が1組ずつ使う。"""
    tri = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
    _, inverse = np.unique(tri.reshape(-1, 3), axis=0, return_inverse=True)
    directed: dict = {}
    for a, b, c in inverse.reshape(-1, 3).tolist():
        for edge in ((a, b), (b, c), (c, a)):
            directed[edge] = directed.get(edge, 0) + 1
    return all(count == 1 and (edge[1], edge[0]) in directed for edge, count in directed.items())


def _volume(triangles) -> float:
    tri = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
    return float(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum() / 6.0)


def test_a_closed_mesh_is_returned_bit_for_bit() -> None:
    """座標が float32 で表せない形でも、割れが無ければ丸めずにそのまま返す(STL が画面の三角形と同じまま)。"""
    triangles = np.asarray(_box((0.1, 0.2, 0.3), (10.1, 20.2, 30.3)))
    repaired, report = close_cracks(triangles, 0.01)
    assert report == {}
    assert np.array_equal(repaired, triangles)


def test_a_t_junction_is_split_closed() -> None:
    """潰れた面の両隣が共有辺を別々の点数で分けたときの継ぎ目。"""
    c = _corners((0.0, 0.0, 0.0), (1.0, 1.0, 1.0))
    middle = np.array([1.0, 0.5, 1.0])
    triangles = [t for t in _box() if not (np.array_equal(t[0], c[1]) and np.array_equal(t[1], c[5]) and np.array_equal(t[2], c[7]))]
    triangles += [(c[1], c[5], middle), (c[1], middle, c[7])]
    assert not _closed(triangles), "題材の前提(割れがある)が崩れた"
    repaired, report = close_cracks(triangles, 0.01)
    assert report["split"] == 1
    assert _closed(repaired)
    assert _volume(repaired) == pytest.approx(1.0)


def test_nodes_that_differ_only_near_zero_are_welded() -> None:
    """0 付近では float64 の最後の桁の違いが float32 に丸めても残る。"""
    triangles = _box()
    first = triangles[0]
    triangles[0] = (first[0] + np.array([1e-20, 0.0, 0.0]), first[1], first[2])
    assert np.array_equal(first[0], np.zeros(3)), "題材の前提(原点の角を動かす)が崩れた"
    assert not _closed(np.asarray(triangles).astype(np.float32)), "題材の前提(float32 でも割れが残る)が崩れた"
    repaired, report = close_cracks(triangles, 0.01)
    assert report["welded"] == 1
    assert _closed(repaired)


def test_triangles_that_collapse_in_float32_are_dropped() -> None:
    """float64 では閉じているが、1000 付近の刻み(約6e-5)より近い節点が float32 で重なり、三角形が潰れる。"""
    c = _corners((1000.0, 1000.0, 1000.0), (1001.0, 1001.0, 1001.0))
    near = np.array([1000.00001, 1000.0, 1000.0])
    triangles = [t for t in _box((1000.0, 1000.0, 1000.0), (1001.0, 1001.0, 1001.0))
                 if not any(np.array_equal(t[0], c[a]) and np.array_equal(t[1], c[b]) and np.array_equal(t[2], c[d])
                            for a, b, d in ((0, 4, 5), (0, 6, 4)))]
    triangles += [(c[0], near, c[5]), (near, c[4], c[5]), (c[4], near, c[6]), (near, c[0], c[6])]
    assert _closed(triangles), "題材の前提(float64 では閉じている)が崩れた"
    assert degenerate_mask(np.asarray(triangles).astype(np.float32).astype(np.float64)).any(), "題材の前提(float32 で潰れる)が崩れた"
    repaired, report = close_cracks(triangles, 0.01)
    assert report["dropped"] == 2
    assert _closed(repaired)
    assert not degenerate_mask(repaired).any()
    assert np.array_equal(repaired, repaired.astype(np.float32).astype(np.float64)), "直した三角形は float32 で表せる値"


def _box_with_a_split_top(gap: float):
    """天面を y=0.5 で2つに分け、上側の境界だけを中央で `gap` 持ち上げた形(天面に三角形の隙間が開く)。"""
    lift = np.array([0.5, 0.5 + gap, 1.0])
    p = {name: np.array(xyz, dtype=np.float64) for name, xyz in {
        "a": (0, 0, 1), "b": (1, 0, 1), "c": (1, 0.5, 1), "d": (0, 0.5, 1), "e": (1, 1, 1), "f": (0, 1, 1)}.items()}
    top = [(p["a"], p["b"], p["c"]), (p["a"], p["c"], p["d"]),
           (p["d"], lift, p["f"]), (lift, p["c"], p["e"]), (lift, p["e"], p["f"])]
    return _box(skip_top=True) + top


def test_a_slit_narrower_than_the_deviation_is_filled() -> None:
    triangles = _box_with_a_split_top(1e-4)
    repaired, report = close_cracks(triangles, 0.01)
    assert report["filled"] == 1
    assert _closed(repaired)
    assert _volume(repaired) == pytest.approx(1.0)


def test_a_wide_hole_is_not_filled_and_refuses() -> None:
    """幅が偏差を超える穴は、欠けた面の代わりに平らな三角形を置くことになるので塞がない。"""
    with pytest.raises(ValueError, match="継ぎ目が閉じない"):
        close_cracks(_box_with_a_split_top(0.3), 0.01)
