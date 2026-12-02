"""形状の検査。検査を呼ぶ段と、操作固有の失敗の扱いは呼び出し側が持つ。"""
from __future__ import annotations

from typing import Any, Optional

from OCP.BOPAlgo import BOPAlgo_CheckerSI
from OCP.BRep import BRep_Tool
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.TopAbs import TopAbs_ShapeEnum, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopoDS import TopoDS, TopoDS_Shape

from .brep_geometry import volume
from .brep_topology import _face_edit_edge_faces, _face_map, indexed_map, subshapes, is_null


#: 「ブーリアンは成功したのに体積が変わっていない」と見なす相対差。OCCT は「成功したが何も
#: 起きていない」を返せるので、ここで止めないと静かに空振りする。
_NO_CHANGE_RTOL = 1e-9


class KernelFailure(ValueError):
    """OCCT が誤った形を返した・作れなかったことを検査が見つけた(入力の誤りではない)。`failure_log` が残す印。"""


#: 結果の体積が取りうる範囲(和・差・積の上下限、回転体のパップスの定理)からのはみ出しを許す幅。入力の体積に対する比で、
#: 置いた値(実測ではない)。壊れた結果(相手が丸ごと落ちる 1726.3 -> 8.41 mm³ など)は桁で外れるので、体積の積分の誤差を
#: 誤検出しない側へ広く取ってある。
VOLUME_BOUNDS_RTOL = 1e-5


def _require_volume_bounds(
    mode: str, volume_target: float, volume_tool: float, volume_after: float, label: str, context: str = ""
) -> None:
    """和(`union`・`join`・`fuse`)・差(`cut`)・積(`intersect`・`common`)の結果の体積が、入力の体積から決まる範囲に入るか。

    和は「大きい方以上、合計以下」、差は「相手を全部引いた量以上、元以下」、積は「小さい方以下」。外れたら `KernelFailure`。
    """
    if mode in ("union", "join", "fuse"):
        low, high = max(volume_target, volume_tool), volume_target + volume_tool
    elif mode == "cut":
        low, high = volume_target - volume_tool, volume_target
    elif mode in ("intersect", "common"):
        low, high = 0.0, min(volume_target, volume_tool)
    else:
        raise ValueError(f"unknown boolean mode for the volume bounds: {mode!r}")
    slack = VOLUME_BOUNDS_RTOL * (abs(volume_target) + abs(volume_tool))
    if not low - slack <= volume_after <= high + slack:
        suffix = f", {context}" if context else ""
        raise KernelFailure(
            f"{label} returned a volume outside the possible range "
            f"({volume_after:.6g} not in [{low:.6g}, {high:.6g}]; target {volume_target:.6g}, tool {volume_tool:.6g}{suffix})"
        )


class Unchanged(ValueError):
    """ブーリアンが通ったのに形が変わらなかった(`_checked_volume`)。押し出しの相手探しは、これを「その相手には届いていない」と読む。"""


def _analyzer_valid(shape: "TopoDS_Shape") -> bool:
    """`BRepCheck_Analyzer` の合否。**直列で**検査する。

    並列(3つ目の引数を True)は同じ形を時々「不正」と答える(ねじを刻んだ円錐の面取りの結果で、並列 60 回中 1 回・直列 20 回中 0 回。
    Linux では 200 回中 8〜11 回。実測 2026-11-04)。文書の再生や確定が揺れて断られるうえ、並列の検査の後でメモリの破損で落ちた例もあった。
    733 面のボディで直列 153 ms・並列 77 ms だが、合否が揺れる方を採らない。
    """
    return BRepCheck_Analyzer(shape, True, False).IsValid()


def _checked_volume(
    result: Any, label: str, *, volume_before: Optional[float] = None, context: str = ""
) -> float:
    """ブーリアンの結果を 空 → 体積>0 → 無変化 の順に検査して体積を返す。

    無変化の検査は `volume_before` を渡したときだけ(押し出しは相手があるときだけ見る。
    `boolean_bodies` と `_blend_edges` は見ない)。`context` は文の括弧に足す(`face 3, distance=5.0` 等)。
    """
    suffix = f", {context}" if context else ""
    if result is None or is_null(result):
        raise ValueError(f"{label} produced an empty shape" + (f" ({context})" if context else ""))
    volume_after = volume(result)
    if volume_after <= 0:
        raise ValueError(f"{label} left nothing solid (volume={volume_after}{suffix})")
    if volume_before is not None and abs(volume_after - volume_before) <= _NO_CHANGE_RTOL * max(
        1.0, abs(volume_before)
    ):
        raise Unchanged(
            f"{label} did not change the shape (volume {volume_before} -> {volume_after}{suffix})"
        )
    return volume_after


def _require_valid(shape: "TopoDS_Shape", label: str, context: str = "") -> None:
    """`BRepCheck_Analyzer` の最後の関門。体積検査を通っても壊れていることがある(曲面の掃引で実測)。
    `_checked_volume` と分けてあるのは、押し出しと union では間に `_unify_same_domain` が入るため。"""
    if not _analyzer_valid(shape):
        suffix = f", {context}" if context else ""
        raise KernelFailure(f"{label} produced an invalid shape (BRepCheck{suffix})")


def _check_tessellation_args(
    shape: Any, deviation: float, angular_deflection: float, *, target: str = "an empty shape"
) -> None:
    """`tessellate` 系3本の引数検査(null・`deviation > 0`・`angular_deflection > 0`)。"""
    if shape is None or is_null(shape):
        raise ValueError(f"cannot tessellate {target}")
    if not deviation > 0:
        raise ValueError(f"deviation must be positive (mm), got {deviation!r}")
    if not angular_deflection > 0:
        raise ValueError(f"angular_deflection must be positive, got {angular_deflection!r}")


def _is_closed_shell(shape: "TopoDS_Shape") -> bool:
    """**閉じた立体か**(すべての辺が2面以上に共有されているか)。

    バックフェイスカリングの安全弁。開いたシェルでは裏向きの面が本当に見えているので、
    閉じた立体でだけ「裏だから粗くてよい」を許す。

    数え方は**面ごとの出現回数**であって、辺の一意な隣接面の数ではない(円筒のシーム辺は同じ
    1面に2回現れるので、一意な面で数えると閉じた円柱が「開いている」になる)。退化辺(極)は数えない。
    """
    if shape is None or is_null(shape):
        return False
    edge_map = indexed_map(shape, TopAbs_ShapeEnum.TopAbs_EDGE)
    total_edges = edge_map.Extent()
    if total_edges == 0:
        return False
    face_map = _face_map(shape)
    if face_map.Extent() == 0:
        return False
    counts = [0] * (total_edges + 1)
    for index in range(1, face_map.Extent() + 1):
        # `indexed_map` にしてはいけない(シーム辺を2回数えるのが要点)
        for raw_edge in subshapes(face_map.FindKey(index), TopAbs_ShapeEnum.TopAbs_EDGE):
            edge = TopoDS.Edge_s(raw_edge)
            if not BRep_Tool.Degenerated_s(edge):
                slot = edge_map.FindIndex(edge)
                if slot > 0:
                    counts[slot] += 1
    return all(count == 0 or count >= 2 for count in counts[1:])


def is_closed_shell(shape: "TopoDS_Shape") -> bool:
    """閉じた立体か(画面でバックフェイスを隠してよいかの判定)。"""
    return _is_closed_shell(shape)


def is_solid(shape: Any) -> bool:
    """形状に SOLID が1個以上含まれるか(`split_solids` と同じ数え方)。"""
    if shape is None or is_null(shape):
        return False
    return indexed_map(shape, TopAbs_ShapeEnum.TopAbs_SOLID).Extent() > 0


def _count_face_interferences(ds, pairs):
    """`pairs`(`BOPDS_Pair`の列)のうち、両端の形状が面であるものだけを数える。

    `BOPAlgo_CheckerSI` の `Interferences()` は種類混在の集計で、頂点/辺を含むペアは許容差が
    触れているだけで無条件にカウントされる。面-面だけは、OCCT自身が実際の交差の有無を確認してから
    数える。型だけで判定し、数値のしきい値は使わない。
    """
    return sum(1 for pair in pairs
               if all(ds.Shape(index).ShapeType() == TopAbs_FACE for index in pair.Indices()))


def inspect_solid(shape):
    solids = subshapes(shape, TopAbs_SOLID) if shape is not None and not is_null(shape) else []
    valid = bool(solids) and _analyzer_valid(shape)
    shells = subshapes(shape, TopAbs_SHELL) if solids else []
    closed = bool(shells) and all(shell.Closed() for shell in shells)
    intersections = None
    if valid and closed:
        checker = BOPAlgo_CheckerSI()
        checker.AddArgument(shape)
        checker.SetLevelOfCheck(5)
        checker.Perform()
        if checker.HasErrors() or checker.HasWarnings():
            raise ValueError('最終ソリッドの自己干渉検査が完了しなかった')
        ds = checker.DS()
        intersections = _count_face_interferences(ds, ds.Interferences())
    return dict(watertight=valid and closed and intersections == 0,
                single_solid=len(solids) == 1, solids=len(solids),
                self_intersections=intersections, valid=valid, closed=closed)


def require_valid_solid(shape: "TopoDS_Shape") -> None:
    """`shape` が非空かつ `BRepCheck_Analyzer` 上妥当でなければ `ValueError`。"""
    if shape is None or is_null(shape) or not _analyzer_valid(shape):
        raise ValueError("shape is null or not a valid solid")


def _face_edit_free_edge_count(shape: Any) -> int:
    """面が1枚しか付かない辺(継ぎ目の辺は同じ面が2回付くので数えない)。"""
    ancestors = _face_edit_edge_faces(shape)
    return sum(
        1
        for i in range(1, ancestors.Extent() + 1)
        if not BRep_Tool.Degenerated_s(TopoDS.Edge_s(ancestors.FindKey(i))) and ancestors.FindFromIndex(i).Size() < 2
    )


def is_valid(shape) -> bool:
    """既定の BRepCheck の合否だけを返す。null や体積の前置検査は加えない。"""
    return _analyzer_valid(shape)
