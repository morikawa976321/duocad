"""閉じた B-rep を分割した三角形の継ぎ目の割れを閉じ、閉じたことを確かめる(STL 書き出しの直前。`io_step._triangles_of`)。

素の numpy だけで、OCCT は使わない。座標は float32 に丸めた値の上で扱う(STL に書く値で閉じていなければ意味が無い)。
割れの出どころ(実測 2026-12-07。実制作の 76 形と合成の 103 形):

- 潰れた面(`kernel_meshing.collapsed_faces`)の両隣の面が、潰れた面の2辺をそれぞれの点数で分ける(T 字の継ぎ目)
- 座標が 0 付近で、float64 の最後の桁だけ違う節点が float32 に丸めても別の値のまま残る
- float32 に丸めると面積が 0 になる三角形
"""
from __future__ import annotations

import itertools

import numpy as np

from .boundary_check import degenerate_mask

#: float32 に丸めた後、開いた辺の節点のうちこれ以内のものを同じ節点にする[mm]。全節点を 1e-6 で寄せると細い面の節点まで
#: 重なって三角形が潰れ、非多様体の辺ができた(合成の形で実測 2026-12-07)。
WELD_MM = 1e-9
#: 開いた辺の内側にこれ以内で載る、開いた辺の節点で、その辺を割る[mm]。
T_JUNCTION_MM = 1e-6
_SPLIT_ROUNDS = 5
_NEIGHBOR_CELLS = list(itertools.product((-1, 0, 1), repeat=3))


def close_cracks(triangles, slit_width: float) -> tuple[np.ndarray, dict]:
    """三角形 (N,3,3) の割れを閉じた三角形と、直した内容 `{"dropped", "welded", "split", "filled"}` を返す。

    直すところ(開いた辺・float32 で面積0の三角形)が無ければ、渡された三角形をそのまま返す(書く値が1ビットも変わらない)。
    直した三角形は float32 で表せる値。残った穴は、幅(2·面積/周長)が `slit_width` 以下の輪だけを塞ぐ。
    直しても開いた辺が残るか、非多様体の辺(3枚以上が使う辺)が直す前より増えたら ValueError。
    """
    tri = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
    points, ids = _nodes(tri.astype(np.float32).astype(np.float64))
    degenerate = degenerate_mask(points[ids])
    uses = _edge_uses(ids, len(points))
    if not degenerate.any() and not (uses == 1).any():
        return tri, {}
    nonmanifold_before = _nonmanifold_edges(ids, len(points))

    ids = ids[~degenerate]
    report = dict(dropped=int(degenerate.sum()), welded=0, split=0, filled=0)
    ids, report["welded"] = _weld_open_nodes(points, ids)
    collapsed = degenerate_mask(points[ids])
    ids = ids[~collapsed]
    report["dropped"] += int(collapsed.sum())
    ids, report["split"] = _split_t_junctions(points, ids)
    ids, report["filled"] = _fill_slits(points, ids, slit_width)

    uses = _edge_uses(ids, len(points))
    open_edges = int((uses == 1).sum())
    if open_edges:
        first = _directed_edges(ids)[np.flatnonzero(uses == 1)[0]]
        raise ValueError(f"継ぎ目が閉じない(開いた辺 {open_edges} 本。1本目の端 {points[first].tolist()}。直した内容 {report})")
    nonmanifold = _nonmanifold_edges(ids, len(points))
    if nonmanifold > nonmanifold_before:
        raise ValueError(f"直すと非多様体の辺が {nonmanifold_before} 本から {nonmanifold} 本に増える(直した内容 {report})")
    return points[ids], report


def _nodes(rounded: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """座標が完全に一致する頂点を1つの節点にした (節点の座標, 三角形ごとの節点の番号 (N,3))。"""
    points, inverse = np.unique(rounded.reshape(-1, 3), axis=0, return_inverse=True)
    return points, inverse.reshape(-1, 3)


def _directed_edges(ids: np.ndarray) -> np.ndarray:
    """三角形の辺 (3N,2)。`i` 番目は三角形 `i % N` の、頂点 `i // N` から次の頂点への辺。"""
    return np.concatenate([ids[:, [0, 1]], ids[:, [1, 2]], ids[:, [2, 0]]])


def _edge_uses(ids: np.ndarray, node_count: int) -> np.ndarray:
    """三角形の辺ごと (3N,) に、その辺(向きを問わない)を使う三角形の辺の数。1 なら開いた辺。"""
    edges = _directed_edges(ids)
    keys = edges.min(axis=1) * node_count + edges.max(axis=1)
    _, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)
    return counts[inverse]


def _nonmanifold_edges(ids: np.ndarray, node_count: int) -> int:
    edges = _directed_edges(ids)
    keys = edges.min(axis=1) * node_count + edges.max(axis=1)
    _, counts = np.unique(keys, return_counts=True)
    return int((counts > 2).sum())


def _open_nodes(ids: np.ndarray, node_count: int) -> tuple[np.ndarray, np.ndarray]:
    """(開いた辺の、三角形の辺としての番号, 開いた辺の節点)。"""
    open_edges = np.flatnonzero(_edge_uses(ids, node_count) == 1)
    return open_edges, np.unique(_directed_edges(ids)[open_edges])


def _weld_open_nodes(points: np.ndarray, ids: np.ndarray) -> tuple[np.ndarray, int]:
    """開いた辺の節点のうち `WELD_MM` 以内のものを、番号の小さい節点へ寄せる。"""
    _, nodes = _open_nodes(ids, len(points))
    cells: dict = {}
    for node, cell in zip(nodes.tolist(), np.floor(points[nodes] / WELD_MM).astype(np.int64).tolist()):
        cells.setdefault(tuple(cell), []).append(node)
    parent = {node: node for node in nodes.tolist()}

    def root(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for (x, y, z), members in cells.items():
        near = [other for dx, dy, dz in _NEIGHBOR_CELLS for other in cells.get((x + dx, y + dy, z + dz), ())]
        for node in members:
            for other in near:
                if other > node and np.linalg.norm(points[node] - points[other]) <= WELD_MM:
                    a, b = root(node), root(other)
                    if a != b:
                        parent[max(a, b)] = min(a, b)
    mapping = np.arange(len(points))
    welded = 0
    for node in parent:
        mapping[node] = root(node)
        welded += mapping[node] != node
    return mapping[ids], int(welded)


def _split_t_junctions(points: np.ndarray, ids: np.ndarray) -> tuple[np.ndarray, int]:
    """開いた辺の内側に `T_JUNCTION_MM` 以内で載る、開いた辺の節点でその辺を割る(三角形をその辺の向かいの頂点から扇に分ける)。"""
    split = 0
    for _ in range(_SPLIT_ROUNDS):
        open_edges, nodes = _open_nodes(ids, len(points))
        if not open_edges.size:
            break
        candidates = points[nodes]
        edges = _directed_edges(ids)
        count = len(ids)
        replaced: dict = {}
        for edge in open_edges.tolist():
            triangle, corner = edge % count, edge // count
            if triangle in replaced:
                continue
            start, end = edges[edge]
            opposite = ids[triangle, (corner + 2) % 3]
            a = points[start]
            direction = points[end] - a
            length2 = float(direction @ direction)
            if length2 == 0.0:
                continue
            along = (candidates - a) @ direction / length2
            distance = np.linalg.norm(candidates - (a + np.outer(along, direction)), axis=1)
            on = (distance <= T_JUNCTION_MM) & (along > 0.0) & (along < 1.0) & (nodes != start) & (nodes != end)
            if not on.any():
                continue
            chain = [start, *nodes[on][np.argsort(along[on])].tolist(), end]
            replaced[triangle] = [(chain[i], chain[i + 1], opposite) for i in range(len(chain) - 1)]
        if not replaced:
            break
        keep = np.ones(count, dtype=bool)
        keep[list(replaced)] = False
        added = np.asarray([part for parts in replaced.values() for part in parts], dtype=ids.dtype)
        ids = np.concatenate([ids[keep], added])
        split += len(replaced)
    return ids, split


def _fill_slits(points: np.ndarray, ids: np.ndarray, slit_width: float) -> tuple[np.ndarray, int]:
    """開いた辺がつくる輪のうち、幅(2·面積/周長)が `slit_width` 以下のものを耳切りで塞ぐ。"""
    added, filled = [], 0
    for loop in _boundary_loops(ids, len(points)):
        corners = points[loop]
        normal = np.cross(corners, np.roll(corners, -1, axis=0)).sum(axis=0)  # 長さが面積の2倍
        perimeter = float(np.linalg.norm(corners - np.roll(corners, -1, axis=0), axis=1).sum())
        if float(np.linalg.norm(normal)) > slit_width * perimeter:
            continue
        ears = _ear_clip(corners, normal)
        if ears is None:
            continue
        added.extend((loop[a], loop[b], loop[c]) for a, b, c in ears)
        filled += 1
    if not added:
        return ids, 0
    return np.concatenate([ids, np.asarray(added, dtype=ids.dtype)]), filled


def _boundary_loops(ids: np.ndarray, node_count: int) -> list[list[int]]:
    """開いた辺を、穴の側から見た向き(三角形の辺の逆向き)にたどった輪の並び。閉じない道は含めない。"""
    open_edges, _ = _open_nodes(ids, node_count)
    following: dict = {}
    for start, end in _directed_edges(ids)[open_edges].tolist():
        following.setdefault(end, []).append(start)
    used: set = set()
    loops = []
    for first in list(following):
        for second in following[first]:
            if (first, second) in used:
                continue
            loop, node, step = [first], first, second
            while True:
                used.add((node, step))
                node = step
                if node == first:
                    loops.append(loop)
                    break
                loop.append(node)
                choices = [other for other in following.get(node, ()) if (node, other) not in used]
                if not choices or len(loop) > len(open_edges):
                    break
                step = choices[0]
    return [loop for loop in loops if len(loop) >= 3]


def _ear_clip(corners: np.ndarray, normal: np.ndarray):
    """輪 `corners` を、法線 `normal`(輪の向きで左回り)の平面へ写して耳切りした三角形 (輪の中の番号の組) の並び。
    耳が見つからなければ None。"""
    length = float(np.linalg.norm(normal))
    if length == 0.0:
        return None
    normal = normal / length
    u = np.cross(normal, (1.0, 0.0, 0.0) if abs(normal[0]) < 0.9 else (0.0, 1.0, 0.0))
    u /= np.linalg.norm(u)
    v = np.cross(normal, u)
    flat = np.stack([corners @ u, corners @ v], axis=1)

    def turn(o: int, a: int, b: int) -> float:
        return float((flat[a, 0] - flat[o, 0]) * (flat[b, 1] - flat[o, 1]) - (flat[a, 1] - flat[o, 1]) * (flat[b, 0] - flat[o, 0]))

    remaining = list(range(len(corners)))
    ears = []
    while len(remaining) > 3:
        for position in range(len(remaining)):
            a, b, c = remaining[position - 1], remaining[position], remaining[(position + 1) % len(remaining)]
            if turn(a, b, c) <= 0.0:
                continue
            if any(turn(a, b, p) >= 0.0 and turn(b, c, p) >= 0.0 and turn(c, a, p) >= 0.0
                   for p in remaining if p not in (a, b, c)):
                continue
            ears.append((a, b, c))
            remaining.pop(position)
            break
        else:
            return None
    ears.append(tuple(remaining))
    return ears
