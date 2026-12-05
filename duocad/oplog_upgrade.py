"""古い版の保存ファイルを今の版の操作へ書き換える(`OpLog.from_payload` が読む前に通す)。

版ごとの差は操作の `args` の中のキーと値だけで、操作の並びと ID は変えない。

- **version 2 → 3**: 円の `radius` を `diameter`(値は2倍)へ。キーの位置は変えない。
- **version 3 → 4**: `import_step` の生テキストの `step` を、縮めた `step_gzip_base64`(`embedded_step`)へ。キーの位置は変えない。
"""
from __future__ import annotations

import copy
from typing import Any, Dict, List

from . import embedded_step


def upgrade_operations(version: int, operations: List[Any]) -> List[Any]:
    """`version` の操作の並びを今の版へ写して返す(元の並びは書き換えない)。"""
    upgraded = copy.deepcopy(operations)
    if version <= 2:
        for operation in upgraded:
            if isinstance(operation, dict):
                _circle_radius_to_diameter(operation.get("args"))
    if version <= 3:
        for operation in upgraded:
            if isinstance(operation, dict) and operation.get("verb") == "import_step":
                _pack_step_text(operation)
    return upgraded


def _pack_step_text(operation: Dict[str, Any]) -> None:
    """`import_step` の `args["step"]` を同じ位置の `args["step_gzip_base64"]` にする(文字列でなければ触らない)。"""
    args = operation.get("args")
    if not isinstance(args, dict) or not isinstance(args.get("step"), str):
        return
    operation["args"] = {
        (embedded_step.ARG if key == "step" else key): (embedded_step.pack(value) if key == "step" else value)
        for key, value in args.items()
    }


def _circle_radius_to_diameter(node: Any) -> None:
    """`{"kind": "circle", "params"|"refs": {...}}` を全部探して `radius` を `diameter` へ書き換える。

    図形を記録する操作(`add_circle`・`import_svg`・`envelope_regions`・`delete` の退避)はどれもこの形で持つ。
    `delete_items` の退避だけはスケッチごとに名前つきの値を `values` に別に持つので、そこも2倍にする。
    """
    if isinstance(node, list):
        for item in node:
            _circle_radius_to_diameter(item)
        return
    if not isinstance(node, dict):
        return
    values = node.get("values") if isinstance(node.get("values"), dict) else None
    if node.get("kind") == "circle":
        for key in ("params", "refs"):
            params = node.get(key)
            if isinstance(params, dict) and "radius" in params:
                node[key] = _renamed(params, values)
    for key, child in node.items():
        if key == "entities" and values is not None and isinstance(child, list):
            for entity in child:
                if isinstance(entity, dict) and entity.get("kind") == "circle" and isinstance(entity.get("refs"), dict):
                    if "radius" in entity["refs"]:
                        entity["refs"] = _renamed(entity["refs"], values)
            continue
        _circle_radius_to_diameter(child)


def _renamed(params: Dict[str, Any], values: Any) -> Dict[str, Any]:
    """`radius` を同じ位置の `diameter` にした写し。値が名前つきの値への参照なら `values` 側を2倍にする。"""
    renamed: Dict[str, Any] = {}
    for key, value in params.items():
        if key != "radius":
            renamed[key] = value
        elif isinstance(value, str):
            if isinstance(values, dict) and value in values:
                values[value] = 2.0 * float(values[value])
            renamed["diameter"] = value
        else:
            renamed["diameter"] = 2.0 * float(value)
    return renamed
