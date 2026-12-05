"""verb `fillet` — 辺を丸める。まっすぐな辺のフィレットは面を1枚増やすだけだが、円い辺の
フィレットは**球ではなくトーラス**になる(半径が全周円筒面の半径以下の場合)。

**OCCTのフィレットは例外を投げずに失敗し、しかも半径に対して単調でない**。`IsDone()` だけでは
不十分で、範囲検査での代用もできない —— 毎回 `IsDone` / 空でない / 体積>0 / `BRepCheck` の全関門を
通す(確認は `kernel.fillet_edges`)。落ちたら操作ごと捨て、文書もログも変えない。

**`edges` は1始まりの辺の添字**で、順序は選択順(昇順ではない)。**面・辺の添字はフィレット・
面取りのたびに形状ごと振り直される**(同じ面が i=5→9 のように動く) —— 生の添字を保存・再利用せず、
`query.describe_edges` / `edges_of_face` から得た直近の添字だけを渡すこと。

`chamfer.py` とは骨格が同じで、違うのは呼ぶkernelの関数と引数の名前だけ。**1モジュールへ統合は
しない** —— verbを分けるのは `oplog.py` にverb名の分岐を書かないため。
"""
from __future__ import annotations

from typing import List, Sequence, Union

from ..document import BodyId, Document
from ..oplog import Operation, register_verb
from ..entry import entry
from ._common import blend_edges, edge_entry, editable_body, normalize_values, reapply_shape, remember, replayed_body, require_blend_minimum, undo_shape

VERB_FILLET = "fillet"


def fillet(
    doc: Document,
    edges: Sequence[int],
    radius: Union[float, Sequence[float]],
    body_id: BodyId,
) -> Operation:
    edge_list = [int(index) for index in edges]
    if not edge_list:
        raise ValueError("fillet requires at least one edge")

    body = editable_body(doc, body_id, what="fillet")
    values, stored_radius = normalize_values(edge_list, radius, label="radius")
    require_blend_minimum(values, label="radius")
    result = blend_edges(body.shape, dict(zip(edge_list, values)), verb=VERB_FILLET)

    previous_shape = body.shape
    body.shape = result["shape"]
    args = {"edges": edge_list, "radius": stored_radius, "body_id": body.id}
    if "used_radii" in result:
        used = dict((int(index), value) for index, value in result["used_radii"])
        # `radius` は打ったまま、使った半径は同じ形(1つの数値か選択順の配列)で `used_radius` に残す
        args["used_radius"] = used[edge_list[0]] if isinstance(stored_radius, float) else [used[index] for index in edge_list]
    operation = doc.log.append(VERB_FILLET, args)
    remember(doc, body.id, operation.seq, previous_shape)
    return operation


def _do_fillet(document: Document, operation: Operation) -> None:
    """redo / replay: 記録された辺と半径で丸め直す(ログには触らない)。"""
    args = operation.args
    edge_list = [int(index) for index in args["edges"]]
    # ずらして作った操作は使った半径で掛ける: 指定の半径で掛け直すと、断りと掛け直しの時間がかかるうえ、後で指定の半径が通る
    # ようになったときに形が変わり、後ろの操作が指す面・辺の添字がずれる。
    values, _ = normalize_values(edge_list, args.get("used_radius", args["radius"]), label="radius")
    body = replayed_body(document, args["body_id"], what="fillet")
    result = blend_edges(body.shape, dict(zip(edge_list, values)), verb=VERB_FILLET, interactive=False)
    reapply_shape(document, body, result, operation)


register_verb(VERB_FILLET, do=_do_fillet, undo=undo_shape)


# --------------------------------------------------------------------------------------
# 入口(`duocad/entry.py`) —— 対象を選択から取り、上の verb を掛け、応答に載せるものを返す
# --------------------------------------------------------------------------------------
@entry(VERB_FILLET)
def _enter_fillet(document: Document, radius: Union[float, Sequence[float]]) -> dict:
    out = edge_entry(document, fillet, radius)
    args = document.log.entries[-1].args
    if "used_radius" in args:
        out["used_radius"] = args["used_radius"]
        out["warning"] = _nudge_notice(args["radius"], args["used_radius"])  # 確定のときだけ警告のトーストに出る
    return out


def _nudge_notice(radius: Union[float, List[float]], used: Union[float, List[float]]) -> str:
    """半径をずらして作ったことを知らせる文。"""
    if isinstance(radius, float):
        return f"フィレット: 半径 {radius:.10g} のままでは丸められないので、{used:.10g} で丸めた"
    return f"フィレット: 指定の半径のままでは丸められないので、どの辺も {used[0] - radius[0]:+.4g} mm ずらして丸めた"
