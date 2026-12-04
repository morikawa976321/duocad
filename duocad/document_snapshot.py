"""文書を開くときに再生を省くための、再生結果のスナップショット(issue #309)。

操作ログが正で、これはそこから作り直せる派生物。文書を開くたびにログを OCCT で計算し直すと、49 操作の文書で 10 秒前後かかる
(docs/PERFORMANCE.md 8章)ので、再生し終えた文書(ボディの形・スケッチ・パラメータ・最適化条件)を `models/.snapshots/` に預ける。

- **鍵**は「文書のファイルのバイト列の SHA-256」と「このパッケージのコードの指紋」。ファイルが1バイトでも違う(別の編集・別の版の保存)、
  コードが変わった(形状演算の結果が変わりうる)、OCP・Python の版が違うスナップショットは使わず、通常の再生へ落とす。
- 形は BinTools(面の添字の数え方が保たれる。三角形分割は形の塊に入れず、測った控えとして別に載せる)、それ以外は pickle。pickle の中の `TopoDS_Shape` と `Mesh` は
  別の塊へ出す(`persistent_id`)。読む側は `duocad` の自前のクラスだけを組み立てる(`_Reader.find_class`)。
- 表示・非表示は保存の対象外(`Body.visible` の docstring)なので、載せるときに表示へ戻す。
- **載せるもの(ボディごとの測った控え)**: 面数・体積・境界箱と、開いた直後の最初の配信が使う粗さ(`DocumentView.document_recipe`)の
  三角形分割。再生を省いても、開いた直後の `state_meta`(境界箱・体積)と `delta`(三角形分割)が数秒〜数十秒かかっていたため
  (13 MB の STEP 取り込みで 20 秒 + 8 秒)。形の同一性に結んで画面側へ戻す(`DocumentView.adopt_warm`)。揃っていないボディは開いた後に測る。
  スケッチの領域(検出と塗りの三角形)も同じ理由で載せる(線 16 本分のスケッチ 16 枚で 0.9 秒。`DocumentView.adopt_warm_sketches`)。
- **載せないもの**: undo 用の「操作前の形」(`verbs/_common.SNAPSHOTS`)。最初に必要になった時点でログを再生して作り直す
  (`verbs/_common.HYDRATORS`、`Session._register_history_hydrator`)。
"""
from __future__ import annotations

import functools
import hashlib
import io
import json
import os
import pickle
import struct
import sys
from array import array
from dataclasses import dataclass, field, replace
from itertools import accumulate
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from . import kernel_brep
from .document import Body, Mesh
from .packed_list import PackedList
from .parameter_table import ParameterTable

FORMAT_VERSION = 3
_MAGIC = b"DUOCADSNAP\n"

#: 再生にこれ以上かかる文書にだけスナップショットを作る(小さな文書は再生が速く、毎回の書き出しが無駄になる)。[秒]
#: 実測の目安: 押し出し2回の文書で約2秒、押し出し4・フィレット4・面取り1の文書で約10秒、数十 ms の文書は不要。
#: 環境変数 `DUOCAD_SNAPSHOT_MIN_BUILD_SECONDS` で変えられる(先読みの子プロセスにも継がれる。テストが 0 にする)。
MIN_BUILD_SECONDS = float(os.environ.get("DUOCAD_SNAPSHOT_MIN_BUILD_SECONDS", "0.5"))

_SHAPE = "s"
_MESH = "m"
_FACES = "t"


class SnapshotError(Exception):
    """スナップショットを使えない(壊れている・鍵が合わない・版が違う)。呼び手は通常の再生へ落とす。"""


class SnapshotLight(SnapshotError):
    """鍵は合うが、中身の無い「再生が速い」の印(`light_marker`)。再生で開くのが正しく、捨てない。"""


class FaceBlob:
    """三角形分割の塊(`pack_faces` の出力)。`_Writer.persistent_id` が別の塊へ出す目印。"""

    __slots__ = ("data",)

    def __init__(self, data: bytes) -> None:
        self.data = data


def _bytes_of(values: array) -> bytes:
    if sys.byteorder != "little":
        values = array(values.typecode, values)
        values.byteswap()
    return values.tobytes()


def _array_of(code: str, data: bytes) -> array:
    values = array(code)
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    return values


#: 面の辞書が持つ項目。これだけ(と `serial`)でなければ詰めない(`pack_faces` が `ValueError`)。
_FACE_KEYS = frozenset({"index", "kind", "area", "centroid", "normal", "positions", "indices", "serial"})


def pack_faces(faces: List[dict]) -> bytes:
    """面の三角形の並び(`kernel.tessellate_faces` の面の辞書。`serial` は載せない)を1つの塊にする。

    `[u32 面の数][u32 分類の表の長さ][分類の表: JSON][u32 × 面の数: 添字][u32 × 面の数: 分類][f64 × 7 × 面の数: 面積・重心・法線]
    [u32 × 面の数: 節点の座標の数][u32 × 面の数: 三角形の添字の数][f64: 節点][u32: 添字]`。節点は倍精度のまま(配信が丸める float32 より前の値で、
    測り直したのと同じ値を返す)。面の辞書が知らない項目を持つときは `ValueError`(捨てて開いた後に測る)。
    """
    kinds: Dict[str, int] = {}
    kind_ids = array("I")
    scalars = array("d")
    position_counts = array("I")
    index_counts = array("I")
    positions = array("d")
    indices = array("I")
    for face in faces:
        if not face.keys() <= _FACE_KEYS:
            raise ValueError(f"詰められない項目: {sorted(set(face) - _FACE_KEYS)}")
        if len(face["centroid"]) != 3 or len(face["normal"]) != 3:
            raise ValueError("重心・法線は 3 成分でなければ詰められない")  # 7 つ組の刻みが崩れて以降の面を読み違える
        kind_ids.append(kinds.setdefault(face["kind"], len(kinds)))
        scalars.append(face["area"])
        scalars.extend(face["centroid"])
        scalars.extend(face["normal"])
        position_counts.append(len(face["positions"]))
        index_counts.append(len(face["indices"]))
        positions.extend(face["positions"])
        indices.extend(face["indices"])
    table = json.dumps(list(kinds), ensure_ascii=False).encode("utf-8")
    return b"".join([
        struct.pack("<II", len(faces), len(table)),
        table,
        _bytes_of(array("I", (face["index"] for face in faces))),
        _bytes_of(kind_ids),
        _bytes_of(scalars),
        _bytes_of(position_counts),
        _bytes_of(index_counts),
        _bytes_of(positions),
        _bytes_of(indices),
    ])


def unpack_faces(data: bytes) -> List[dict]:
    """`pack_faces` の逆。`serial` は付かない(受け取る側が新しく振る)。長さが合わなければ `SnapshotError`。
    三角形の list は配信の生バイトを添えて返す(`PackedList`。リトルエンディアンの環境だけ)。"""
    count, table_length = struct.unpack_from("<II", data, 0)
    offset = 8
    table = json.loads(data[offset : offset + table_length].decode("utf-8"))
    offset += table_length

    def take(code: str, size: int, number: int) -> array:
        nonlocal offset
        end = offset + size * number
        if end > len(data):
            raise SnapshotError("三角形分割の塊が途中で切れている")
        values = _array_of(code, data[offset:end])
        offset = end
        return values

    face_indices = take("I", 4, count)
    kind_ids = take("I", 4, count)
    scalars = take("d", 8, 7 * count).tolist()
    position_counts = take("I", 4, count)
    index_counts = take("I", 4, count)
    position_total, index_total = sum(position_counts), sum(index_counts)
    if len(data) != offset + 8 * position_total + 4 * index_total:
        raise SnapshotError("三角形分割の塊の長さが合わない")
    position_bytes = data[offset : offset + 8 * position_total]
    index_bytes = data[offset + 8 * position_total :]
    positions = _array_of("d", position_bytes).tolist()
    indices = _array_of("I", index_bytes).tolist()
    little = sys.byteorder == "little"
    if little:
        wire_positions = np.frombuffer(position_bytes, dtype="<f8").astype("<f4").tobytes()
    position_ends = list(accumulate(position_counts, initial=0))
    index_ends = list(accumulate(index_counts, initial=0))
    faces: List[dict] = []
    for number, (face_index, kind_id, at_position, next_position, at_index, next_index) in enumerate(
        zip(face_indices, kind_ids, position_ends, position_ends[1:], index_ends, index_ends[1:])
    ):
        base = 7 * number
        face_positions = PackedList(positions[at_position:next_position])
        face_triangles = PackedList(indices[at_index:next_index])
        if little:
            face_positions.wire = wire_positions[4 * at_position : 4 * next_position]
            face_triangles.wire = index_bytes[4 * at_index : 4 * next_index]
        faces.append({
            "index": face_index,
            "kind": table[kind_id],
            "area": scalars[base],
            "centroid": scalars[base + 1 : base + 4],
            "normal": scalars[base + 4 : base + 7],
            "positions": face_positions,
            "indices": face_triangles,
        })
    return faces


_NO_NORMAL = (0.0, 0.0, 0.0)


def pack_regions(regions: List[dict]) -> bytes:
    """スケッチの領域(`region.fill` の戻り値の辞書)を、面と同じ詰め方で1つの塊にする(法線と分類は使わない)。"""
    return pack_faces([
        {"index": item["index"], "kind": "", "area": item["area"], "centroid": item["centroid"], "normal": _NO_NORMAL,
         "positions": item["positions"], "indices": item["indices"]}
        for item in regions
    ])


def unpack_regions(data: bytes) -> List[dict]:
    """`pack_regions` の逆。"""
    return [
        {"index": face["index"], "area": face["area"], "centroid": face["centroid"], "positions": face["positions"], "indices": face["indices"]}
        for face in unpack_faces(data)
    ]


@functools.lru_cache(maxsize=1)
def code_fingerprint() -> str:
    """このパッケージのコード・OCP・Python の版の指紋。どれかが変わればスナップショットは使わない(形状演算の結果が変わりうる)。"""
    try:
        ocp_version = kernel_brep.ocp_version()
    except Exception:  # noqa: BLE001 - 版が取れなくても鍵は作る
        ocp_version = "?"
    digest = hashlib.sha256()
    digest.update(f"{FORMAT_VERSION}|{sys.version_info[:3]}|{ocp_version}".encode())
    root = Path(__file__).resolve().parent
    for path in sorted(root.rglob("*.py")):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def file_digest(data: bytes) -> str:
    """文書のファイルのバイト列の鍵。"""
    return hashlib.sha256(data).hexdigest()


class Memo:
    """塊(形・メッシュ)の直列化の使い回し。**同じ物のままなら書き直さない**(操作のたびに全ボディの BinTools を書かない)。

    鍵は物の id で、物そのものを持って `is` で照合する(id の使い回しで別の物に当たらない)。
    """

    def __init__(self) -> None:
        self._entries: Dict[int, tuple] = {}
        #: 三角形分割の塊。鍵は面ごとの `serial`(測るたび・写すたびに新しく振るので、同じ並びなら中身も同じ)。
        self._faces: Dict[tuple, bytes] = {}

    def faces(self, faces: List[dict]) -> tuple:
        """`(鍵, 三角形分割の塊)`。`serial` の無い面が混ざっていれば覚えられず、鍵は None。"""
        key = self._face_key(faces)
        if key is None:
            return None, pack_faces(faces)
        data = self._faces.get(key)
        if data is None:
            data = self._faces[key] = pack_faces(faces)
        return key, data

    def seed_faces(self, faces: List[dict], data: bytes) -> None:
        """スナップショットから戻した面(`serial` を振った後)の塊を、読んだままのバイト列で覚えさせる(最初の自動保存が詰め直さない)。"""
        key = self._face_key(faces)
        if key is not None:
            self._faces[key] = data

    @staticmethod
    def _face_key(faces: List[dict]) -> Optional[tuple]:
        key = tuple((face["index"], face.get("serial")) for face in faces)
        return None if any(serial is None for _, serial in key) else key

    def get(self, obj: Any, make: Any) -> bytes:
        hit = self._entries.get(id(obj))
        if hit is not None and hit[0] is obj:
            return hit[1]
        data = make(obj)
        self._entries[id(obj)] = (obj, data)
        return data

    def seed(self, obj: Any, data: bytes) -> None:
        """スナップショットから読んだ物と、読んだままのバイト列を覚えさせる(離れるときと最初の自動保存が書き直さない)。"""
        self._entries[id(obj)] = (obj, data)

    def keep_only(self, objs: List[Any], faces: Optional[List[tuple]] = None) -> None:
        """今の文書にある物だけを残す(消えたボディの形を持ち続けない)。`faces` は今の三角形分割の塊の鍵。"""
        live = {id(obj) for obj in objs}
        for key in [key for key in self._entries if key not in live]:
            del self._entries[key]
        if faces is not None:
            wanted = set(faces)
            for key in [key for key in self._faces if key not in wanted]:
                del self._faces[key]


class _Writer(pickle.Pickler):
    def __init__(self, stream: io.BytesIO, memo: Memo) -> None:
        super().__init__(stream, protocol=pickle.HIGHEST_PROTOCOL)
        self._memo = memo
        self.blobs: List[tuple] = []  # (kind, bytes)
        self.objects: List[Any] = []
        self._index: Dict[int, int] = {}

    def persistent_id(self, obj: Any) -> Any:
        if kernel_brep.is_shape(obj):
            kind, make = _SHAPE, kernel_brep.shape_to_bytes
        elif isinstance(obj, Mesh):
            kind, make = _MESH, lambda mesh: pickle.dumps(mesh, protocol=pickle.HIGHEST_PROTOCOL)
        elif isinstance(obj, FaceBlob):
            number = self._index.get(id(obj))
            if number is None:
                number = len(self.blobs)
                self._index[id(obj)] = number
                self.blobs.append((_FACES, obj.data))
                self.objects.append(obj)
            return (_FACES, number)
        else:
            return None
        number = self._index.get(id(obj))
        if number is None:
            number = len(self.blobs)
            self._index[id(obj)] = number
            self.blobs.append((kind, self._memo.get(obj, make)))
            self.objects.append(obj)
        return (kind, number)


class _Reader(pickle.Unpickler):
    def __init__(self, stream: io.BytesIO, blobs: List[Any]) -> None:
        super().__init__(stream)
        self._blobs = blobs

    def persistent_load(self, pid: Any) -> Any:
        kind, number = pid
        return self._blobs[number]

    def find_class(self, module: str, name: str) -> Any:
        """`duocad` の自前のクラスと、組み込みの入れ物だけを組み立てる(`models/` に置かれたファイルから任意のコードを走らせない)。"""
        if module == "builtins" and name in {"set", "frozenset", "tuple", "list", "dict", "complex", "slice", "range"}:
            return super().find_class(module, name)
        if module == "duocad" or module.startswith("duocad."):
            found = super().find_class(module, name)
            if isinstance(found, type) and found.__module__ == module:
                return found
        raise pickle.UnpicklingError(f"スナップショットに許していない型: {module}.{name}")


@dataclass
class Captured:
    """ファイルへ書く前の写し(主スレッドで作り、書き手スレッドで `pack` する)。"""

    header: dict
    state: bytes
    blobs: List[tuple]

    def pack(self, file_sha256: str) -> bytes:
        header = dict(self.header, file_sha256=file_sha256, state=len(self.state), blobs=[[kind, len(data)] for kind, data in self.blobs])
        head = json.dumps(header, ensure_ascii=False).encode("utf-8")
        parts = [_MAGIC, struct.pack("<I", len(head)), head, self.state]
        parts.extend(data for _, data in self.blobs)
        return b"".join(parts)


@dataclass
class Restored:
    bodies: List[Body]
    sketches: list
    parameters: ParameterTable
    optimize: dict
    numbering: Dict[str, int]
    build_seconds: float
    operation_count: int
    #: ボディごとの測った控え(`document.bodies` の順。`DocumentView.export_warm` と同じ形。三角形分割は面の辞書へ戻してある)と、
    #: それを測るのにかかった時間・載っていた量(`capture`)。
    warm: List[Optional[dict]] = field(default_factory=list)
    warm_seconds: float = 0.0
    warm_richness: int = 0
    #: スケッチごとの領域の控え(`document.sketches` の順。`DocumentView.export_warm_sketches` と同じ形。塊は list に戻してある)
    warm_sketches: List[Optional[dict]] = field(default_factory=list)
    #: 読んだ形・メッシュと、そのバイト列(`Memo.seed` へ渡す)
    seeds: List[tuple] = field(default_factory=list)


def light_marker() -> Captured:
    """「この鍵の文書は再生が速く、スナップショットは要らない」の印(先読みが毎回調べ直さないため。`snapshot_prebuild`)。"""
    return Captured(header={"format": FORMAT_VERSION, "code": code_fingerprint(), "light": True}, state=b"", blobs=[])


def header_status(data: bytes, file_sha256: str) -> str:
    """鍵の合うスナップショットか(読み込まずに先頭だけ見る)。"ready"(使える。測った控えも揃っている)・"partial"(使えるが、測った控えが揃っていない)・"light"(速いの印)・
    "missing"(無い・合わない・壊れている)。"""
    try:
        if not data.startswith(_MAGIC):
            return "missing"
        offset = len(_MAGIC)
        (head_length,) = struct.unpack_from("<I", data, offset)
        header = json.loads(data[offset + 4 : offset + 4 + head_length].decode("utf-8"))
        if header.get("format") != FORMAT_VERSION or header.get("code") != code_fingerprint() or header.get("file_sha256") != file_sha256:
            return "missing"
        if header.get("light"):
            return "light"
        return "ready" if (header.get("warm") or {}).get("full") else "partial"
    except Exception:  # noqa: BLE001 - 壊れたものは無いのと同じ
        return "missing"


def _warm_records(bodies: List[Body], warm: Optional[list], memo: Memo) -> tuple:
    """`(ボディごとの控え, 載せた量, 揃っているか, 三角形分割の塊の鍵)`。三角形分割は塊にして載せる(詰められなければそのボディの分だけ捨てる)。

    揃っている = すべての B-rep ボディが、面数・体積・境界箱と、全面ぶんの三角形分割(取れなかった面を含む)を持つ。"""
    if not warm or len(warm) != len(bodies):
        warm = [None] * len(bodies)
    records: List[Optional[dict]] = []
    richness = 0
    full = True
    keys: List[tuple] = []
    for body, item in zip(bodies, warm):
        if body.mesh is not None or body.shape is None:
            records.append(None)
            continue
        record = {key: value for key, value in (item or {}).items() if key != "faces"}
        held = (item or {}).get("faces")
        if held is not None:
            try:
                key, data = memo.faces(held["faces"])
                record["faces"] = {
                    "recipe": tuple(held["recipe"]),
                    "closed": held["closed"],
                    "failed": list(held["failed"]),
                    "count": len(held["faces"]),
                    "box": held.get("box"),
                    "blob": FaceBlob(data),
                }
                if key is not None:
                    keys.append(key)
            except Exception:  # noqa: BLE001 - 控えは派生物。詰められないボディは開いた後に測る
                pass
        faces = record.get("faces")
        richness += sum(name in record for name in ("face_count", "volume", "bbox")) + (faces["count"] if faces else 0)
        full = full and faces is not None and all(name in record for name in ("face_count", "volume", "bbox")) and (
            faces["count"] + len(faces["failed"]) == record["face_count"]
        )
        records.append(record or None)
    return records, richness, full, keys


def _restored_warm(records: Any, body_count: int) -> List[Optional[dict]]:
    """`_warm_records` の逆。三角形分割の塊が読めないボディは三角形分割だけ捨てる(控えは派生物。形は使える)。"""
    if not isinstance(records, list) or len(records) != body_count:
        return [None] * body_count
    restored: List[Optional[dict]] = []
    for record in records:
        if not record:
            restored.append(None)
            continue
        record = dict(record)
        held = record.pop("faces", None)
        if held is not None:
            try:
                record["faces"] = {
                    "recipe": (float(held["recipe"][0]), float(held["recipe"][1])), "closed": held["closed"],
                    "failed": [int(index) for index in held["failed"]], "box": held.get("box"),
                    "faces": unpack_faces(held["blob"]), "blob": held["blob"],
                }
            except Exception:  # noqa: BLE001
                pass
        restored.append(record)
    return restored


def _sketch_records(count: int, warm: Optional[list]) -> tuple:
    """`(スケッチごとの控え, 載せた量, 揃っているか)`。領域は塊にして載せる(詰められなければそのスケッチの分だけ捨てる)。
    揃っている = すべてのスケッチが控えを持つ(図形の無いスケッチも、空の領域の控えを持つ)。"""
    if not warm or len(warm) != count:
        warm = [None] * count
    records: List[Optional[dict]] = []
    for item in warm:
        try:
            records.append({
                "digest": str(item["digest"]),
                "deviation": None if item["deviation"] is None else float(item["deviation"]),
                "failures": [[str(kind), str(message)] for kind, message in item["failures"]],
                # 戻した控えをそのまま預け直すときは、読んだままの塊を使う(詰め直さない)
                "regions": FaceBlob(item["blob"] if item.get("blob") is not None else pack_regions(item["regions"])),
            } if item is not None else None)
        except Exception:  # noqa: BLE001 - 控えは派生物。詰められないスケッチは開いた後に測る
            records.append(None)
    return records, sum(record is not None for record in records), all(record is not None for record in records)


def _restored_sketches(records: Any, count: int) -> List[Optional[dict]]:
    """`_sketch_records` の逆。塊が読めないスケッチは捨てる(控えは派生物。スケッチそのものは使える)。"""
    if not isinstance(records, list) or len(records) != count:
        return [None] * count
    restored: List[Optional[dict]] = []
    for record in records:
        try:
            restored.append({**record, "regions": unpack_regions(record["regions"]), "blob": record["regions"]} if record else None)
        except Exception:  # noqa: BLE001
            restored.append(None)
    return restored


def capture(
    document: Any,
    *,
    memo: Memo,
    build_seconds: float,
    warm: Optional[list] = None,
    warm_seconds: float = 0.0,
    warm_sketches: Optional[list] = None,
) -> Captured:
    """今の文書の状態を写す(主スレッドで呼ぶ。書き換えと競合しないよう、読むだけで速く済む形にしてある)。

    `warm` は `DocumentView.export_warm` の戻り値(ボディごとの測った控え)、`warm_sketches` は `export_warm_sketches` の戻り値
    (スケッチごとの領域の控え)、`warm_seconds` はそれらを測るのにかかった時間。
    例外は呼び手が握りつぶしてよい(スナップショットは無くても文書は開ける)。
    """
    bodies = [replace(body, visible=True) for body in document.bodies]
    sketches = [replace(sketch, visible=True) for sketch in document.sketches]
    records, richness, full, face_keys = _warm_records(bodies, warm, memo)
    sketch_records, sketch_richness, sketches_full = _sketch_records(len(sketches), warm_sketches)
    richness += sketch_richness
    full = full and sketches_full
    state = {
        "bodies": bodies,
        "sketches": sketches,
        "parameters": dict(document.parameters),
        "optimize": dict(vars(document.optimize)),
        "warm": records,
        "warm_sketches": sketch_records,
    }
    stream = io.BytesIO()
    writer = _Writer(stream, memo)
    writer.dump(state)
    memo.keep_only(writer.objects, faces=face_keys)
    header = {
        "format": FORMAT_VERSION,
        "code": code_fingerprint(),
        "build_seconds": float(build_seconds),
        "operations": len(document.log.entries),
        "numbering": document.log.numbering(),
        "warm": {"full": bool(full), "richness": int(richness), "seconds": float(warm_seconds)},
    }
    return Captured(header=header, state=stream.getvalue(), blobs=writer.blobs)


def restore(data: bytes, *, file_sha256: str, operation_count: int) -> Restored:
    """`Captured.pack` の出力から文書の状態を作る。使えなければ `SnapshotError`(壊れている・鍵が合わない・版が違う)。"""
    try:
        return _restore(data, file_sha256=file_sha256, operation_count=operation_count)
    except SnapshotError:
        raise
    except Exception as error:  # noqa: BLE001 - 壊れ方は問わず「使えない」に畳む
        raise SnapshotError(f"スナップショットを読めない: {type(error).__name__}: {error}") from error


def _restore(data: bytes, *, file_sha256: str, operation_count: int) -> Restored:
    if not data.startswith(_MAGIC):
        raise SnapshotError("スナップショットの形式ではない")
    offset = len(_MAGIC)
    (head_length,) = struct.unpack_from("<I", data, offset)
    offset += 4
    header = json.loads(data[offset : offset + head_length].decode("utf-8"))
    offset += head_length
    if header.get("format") != FORMAT_VERSION:
        raise SnapshotError("スナップショットの版が違う")
    if header.get("code") != code_fingerprint():
        raise SnapshotError("スナップショットを作ったコード・OCP の版が今と違う")
    if header.get("file_sha256") != file_sha256:
        raise SnapshotError("スナップショットを作った後に文書のファイルが変わった")
    if header.get("light"):
        raise SnapshotLight("再生が速い文書の印")
    if header.get("operations") != operation_count:
        raise SnapshotError("スナップショットの操作数が文書と合わない")
    state_end = offset + int(header["state"])
    state_bytes = data[offset:state_end]
    offset = state_end
    blobs: List[Any] = []
    seeds: List[tuple] = []
    for kind, length in header["blobs"]:
        chunk = data[offset : offset + int(length)]
        if len(chunk) != int(length):
            raise SnapshotError("スナップショットが途中で切れている")
        offset += int(length)
        if kind == _FACES:
            blobs.append(chunk)
            continue
        loaded = kernel_brep.shape_from_bytes(chunk) if kind == _SHAPE else _Reader(io.BytesIO(chunk), []).load()
        blobs.append(loaded)
        seeds.append((loaded, chunk))
    if offset != len(data):
        raise SnapshotError("スナップショットの長さが合わない")
    state = _Reader(io.BytesIO(state_bytes), blobs).load()
    parameters = ParameterTable(state["parameters"])
    warm_header = header.get("warm") or {}
    return Restored(
        warm=_restored_warm(state.get("warm"), len(state["bodies"])),
        warm_sketches=_restored_sketches(state.get("warm_sketches"), len(state["sketches"])),
        seeds=seeds,
        warm_seconds=float(warm_header.get("seconds", 0.0)),
        warm_richness=int(warm_header.get("richness", 0)),
        bodies=list(state["bodies"]),
        sketches=list(state["sketches"]),
        parameters=parameters,
        optimize=dict(state["optimize"]),
        numbering={str(kind): int(number) for kind, number in (header.get("numbering") or {}).items()},
        build_seconds=float(header.get("build_seconds", 0.0)),
        operation_count=int(header["operations"]),
    )
