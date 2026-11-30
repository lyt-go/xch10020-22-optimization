"""岩样移交领域服务。

核心约束（对应实验室接样现场）：

1. 一件实物 = 一个 `delivery_id`，由“来源孔 + 岩样编号”确定；岩样编号
   只在孔内唯一，BH-23 的 R-55 与 BH-28 的 R-55 是两件不同的实物。
2. 清单行保存出单时的岩样记录 ID、来源孔和袋标快照，绝不按袋号去重。
3. 清单按 `request_key` 幂等：下载中断后重试拿回同一张清单，不会把
   同号异孔的条目追加进来。
4. 袋标有版本：R-56 是误贴后作废的第 1 版，R-55 是现场重打的当前版。
   受理只认可“当前”袋标，但会告知作废版本和可受理版本。
5. 一个交付件只受理一次；两张清单同时到达时，第二张只能回查到第一次
   受理的清单和试验，不会重复开试验。
6. 受理时如发现该实物此前已按旧袋标录入过试验，不重复建试验，而是把
   原试验挂到受理记录上并要求复核原袋标。
"""
from __future__ import annotations

import csv
import io
import json
import sqlite3
from typing import Any

from app.handover_store import handover_store, new_id, now_iso

CURRENT_LABEL = "当前"
ACCEPTED = "已受理"


class HandoverError(Exception):
    def __init__(self, code: str, message: str, **detail: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


def _norm(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def _module_rows(db: sqlite3.Connection, name: str) -> list[dict[str, Any]]:
    row = db.execute("SELECT records FROM modules WHERE name=?", (name,)).fetchone()
    return json.loads(row[0]) if row else []


def _save_module_rows(db: sqlite3.Connection, name: str, rows: list[dict[str, Any]]) -> None:
    db.execute(
        "UPDATE modules SET records=? WHERE name=?",
        (json.dumps(rows, ensure_ascii=False), name),
    )


def _label_view(row: sqlite3.Row | dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "label_id": row["label_id"],
        "label_no": row["label_no"],
        "version": row["version"],
        "status": row["status"],
        "printed_at": row["printed_at"],
        "note": row["note"],
    }


def _current_label(db: sqlite3.Connection, delivery_id: str) -> sqlite3.Row | None:
    return db.execute(
        "SELECT * FROM handover_bag_label "
        "WHERE delivery_id=? AND status=? ORDER BY version DESC LIMIT 1",
        (delivery_id, CURRENT_LABEL),
    ).fetchone()


def _labels_of(db: sqlite3.Connection, delivery_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM handover_bag_label WHERE delivery_id=? ORDER BY version",
        (delivery_id,),
    ).fetchall()
    return [_label_view(row) for row in rows]  # type: ignore[misc]


def _acceptance_of(db: sqlite3.Connection, delivery_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM handover_acceptance WHERE delivery_id=?", (delivery_id,)
    ).fetchone()
    if row is None:
        return None
    result = {key: row[key] for key in row.keys() if key != "snapshot_json"}
    result["review_original_label"] = bool(result["review_original_label"])
    result["snapshot"] = json.loads(row["snapshot_json"])
    return result


def _delivery_view(db: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    current = _current_label(db, row["delivery_id"])
    acceptance = _acceptance_of(db, row["delivery_id"])
    return {
        "delivery_id": row["delivery_id"],
        "borehole": row["borehole"],
        "rock_sample_id": row["rock_sample_id"],
        "rock_sample_no": row["rock_sample_no"],
        "rock_name": row["rock_name"],
        "source_status": row["source_status"],
        "status": row["status"],
        "created_at": row["created_at"],
        "labels": _labels_of(db, row["delivery_id"]),
        "current_label": _label_view(current),
        "acceptance": acceptance,
    }


def _find_delivery(db: sqlite3.Connection, delivery_id: str) -> sqlite3.Row | None:
    return db.execute(
        "SELECT * FROM handover_delivery WHERE delivery_id=?", (delivery_id,)
    ).fetchone()


def _manifest_header(db: sqlite3.Connection, manifest_no: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM handover_manifest WHERE manifest_no=?", (manifest_no,)
    ).fetchone()
    if row is None:
        return None
    items = db.execute(
        "SELECT * FROM handover_manifest_item WHERE manifest_no=? "
        "ORDER BY borehole, rock_sample_no",
        (manifest_no,),
    ).fetchall()
    return {
        "manifest_no": row["manifest_no"],
        "request_key": row["request_key"],
        "created_at": row["created_at"],
        "created_by": row["created_by"],
        "status": row["status"],
        "items": [dict(item) for item in items],
    }


def _manifest_seq(db: sqlite3.Connection, prefix: str) -> str:
    row = db.execute(
        "SELECT manifest_no FROM handover_manifest WHERE manifest_no LIKE ? "
        "ORDER BY manifest_no DESC LIMIT 1",
        (f"{prefix}%",),
    ).fetchone()
    next_no = int(row[0].rsplit("-", 1)[1]) + 1 if row else 1
    return f"{prefix}{next_no:02d}"


def list_deliveries(
    *,
    borehole: str = "",
    rock_sample_no: str = "",
    label_no: str = "",
    delivery_id: str = "",
    status: str = "",
    keyword: str = "",
) -> list[dict[str, Any]]:
    with handover_store.read() as db:
        clauses: list[str] = []
        params: list[Any] = []
        if borehole:
            clauses.append("upper(borehole) LIKE ?")
            params.append(f"%{borehole.upper()}%")
        if rock_sample_no:
            clauses.append("upper(rock_sample_no) LIKE ?")
            params.append(f"%{rock_sample_no.upper()}%")
        if delivery_id:
            clauses.append("delivery_id = ?")
            params.append(delivery_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if label_no:
            clauses.append(
                "delivery_id IN (SELECT delivery_id FROM handover_bag_label "
                "WHERE upper(label_no) LIKE ?)"
            )
            params.append(f"%{label_no.upper()}%")
        if keyword:
            clauses.append(
                "(upper(delivery_id) LIKE ? OR upper(borehole) LIKE ? "
                "OR upper(rock_sample_no) LIKE ? OR upper(rock_name) LIKE ?)"
            )
            params.extend([f"%{keyword.upper()}%"] * 4)
        sql = "SELECT * FROM handover_delivery"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY borehole, rock_sample_no, delivery_id"
        rows = db.execute(sql, params).fetchall()
        return [_delivery_view(db, row) for row in rows]


def get_delivery(delivery_id: str) -> dict[str, Any] | None:
    with handover_store.read() as db:
        row = _find_delivery(db, delivery_id)
        return _delivery_view(db, row) if row else None


def delivery_trace(delivery_id: str) -> dict[str, Any] | None:
    """回查一件实物的全部依据：原岩样记录、袋标版本、清单、受理和试验。"""
    with handover_store.read() as db:
        row = _find_delivery(db, delivery_id)
        if row is None:
            return None
        delivery = _delivery_view(db, row)
        record = next(
            (
                item
                for item in _module_rows(db, "rock_sample")
                if int(item.get("id", 0)) == int(row["rock_sample_id"])
            ),
            None,
        )
        manifests = db.execute(
            "SELECT DISTINCT manifest_no FROM handover_manifest_item "
            "WHERE delivery_id=? ORDER BY manifest_no",
            (delivery_id,),
        ).fetchall()
        lab_tests = [
            test
            for test in _module_rows(db, "lab_test")
            if _test_matches_delivery(test, row["borehole"], row["rock_sample_no"], _labels_of(db, delivery_id))
        ]
        return {
            **delivery,
            "rock_sample_record": record,
            "manifests": [manifest[0] for manifest in manifests],
            "lab_tests": lab_tests,
        }


def _test_matches_delivery(
    test: dict[str, Any], borehole: str, rock_sample_no: str, labels: list[dict[str, Any]]
) -> bool:
    """判断一条试验记录是否属于这件实物。

    样品编号可能是“孔号/岩样编号”“孔号/袋标号”，也可能只是裸编号。
    裸编号无法区分同号异孔，只在系统里该编号唯一时才认。
    """
    sample = _norm(test.get("样品编号"))
    if not sample:
        return False
    identifiers = {_norm(rock_sample_no)} | {_norm(label["label_no"]) for label in labels}
    if "/" in sample:
        prefix, _, suffix = sample.partition("/")
        return prefix == _norm(borehole) and suffix in identifiers
    return sample in identifiers and sample == _norm(rock_sample_no)


def create_manifest(
    *,
    request_key: str,
    delivery_ids: list[str] | None = None,
    boreholes: list[str] | None = None,
    created_by: str = "",
) -> tuple[dict[str, Any], bool]:
    """生成（或按 request_key 取回）一张移交清单。

    返回 (清单, 是否复用已有清单)。同一 request_key 永不改写旧清单，
    因此下载重试只回到本次清单，不会把别的孔同号岩样并进来。
    """
    key = _norm(request_key)
    if not key:
        raise HandoverError("invalid_request", "缺少 request_key，无法保证重试不换单")
    with handover_store.edit() as db:
        existing = db.execute(
            "SELECT manifest_no FROM handover_manifest WHERE request_key=?", (key,)
        ).fetchone()
        if existing:
            return _manifest_header(db, existing["manifest_no"]), True  # type: ignore[return-value]

        sql = "SELECT * FROM handover_delivery"
        clauses: list[str] = []
        params: list[Any] = []
        if delivery_ids:
            placeholders = ",".join("?" for _ in delivery_ids)
            clauses.append(f"delivery_id IN ({placeholders})")
            params.extend(delivery_ids)
        if boreholes:
            placeholders = ",".join("?" for _ in boreholes)
            clauses.append(f"upper(borehole) IN ({placeholders})")
            params.extend(borehole.upper() for borehole in boreholes)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY borehole, rock_sample_no, delivery_id"
        deliveries = db.execute(sql, params).fetchall()
        if not deliveries:
            raise HandoverError("empty_manifest", "没有匹配的交付件，未生成清单")

        missing = [row["delivery_id"] for row in deliveries if _current_label(db, row["delivery_id"]) is None]
        if missing:
            raise HandoverError(
                "label_missing",
                f"交付件 {'、'.join(missing)} 没有当前有效袋标，不能出移交清单",
            )

        manifest_no = _manifest_seq(db, f"HM-{now_iso()[:10].replace('-', '')}-")
        db.execute(
            "INSERT INTO handover_manifest (manifest_no, request_key, created_at, created_by, status) "
            "VALUES (?,?,?,?,?)",
            (manifest_no, key, now_iso(), created_by, "待接收"),
        )
        for row in deliveries:
            label = _current_label(db, row["delivery_id"])
            assert label is not None, f"{row['delivery_id']} 缺少当前袋标"
            db.execute(
                "INSERT INTO handover_manifest_item "
                "(manifest_no, delivery_id, borehole, rock_sample_id, rock_sample_no, rock_name, "
                " label_id, label_no, label_version, label_status) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    manifest_no, row["delivery_id"], row["borehole"], row["rock_sample_id"],
                    row["rock_sample_no"], row["rock_name"], label["label_id"],
                    label["label_no"], label["version"], label["status"],
                ),
            )
        return _manifest_header(db, manifest_no), False  # type: ignore[return-value]


def get_manifest(manifest_no: str) -> dict[str, Any] | None:
    with handover_store.read() as db:
        return _manifest_header(db, manifest_no)


def list_manifests(limit: int = 50) -> list[dict[str, Any]]:
    with handover_store.read() as db:
        rows = db.execute(
            "SELECT * FROM handover_manifest ORDER BY created_at DESC, manifest_no DESC LIMIT ?",
            (limit,),
        ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            items = db.execute(
                "SELECT * FROM handover_manifest_item WHERE manifest_no=? "
                "ORDER BY borehole, rock_sample_no",
                (row["manifest_no"],),
            ).fetchall()
            accepted = db.execute(
                "SELECT COUNT(*) FROM handover_acceptance WHERE manifest_no=?",
                (row["manifest_no"],),
            ).fetchone()[0]
            result.append({
                **{key: row[key] for key in row.keys()},
                "item_count": len(items),
                "accepted_count": accepted,
                "items": [dict(item) for item in items],
            })
        return result


def manifest_csv(manifest_no: str) -> str | None:
    with handover_store.read() as db:
        manifest = _manifest_header(db, manifest_no)
        if manifest is None:
            return None
        rows: list[list[Any]] = []
        for index, item in enumerate(manifest["items"], start=1):
            delivery = _find_delivery(db, item["delivery_id"])
            acceptance = _acceptance_of(db, item["delivery_id"])
            current = _current_label(db, item["delivery_id"])
            rows.append([
                index,
                item["delivery_id"],
                item["borehole"],
                item["rock_sample_id"],
                item["rock_sample_no"],
                item["rock_name"],
                item["label_no"],
                item["label_version"],
                item["label_status"],
                current["label_no"] if current else "",
                current["version"] if current else "",
                "已受理" if acceptance else "待接收",
                acceptance["manifest_no"] if acceptance else "",
                acceptance["lab_test_no"] if acceptance else "",
            ])

    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([
        "序号", "交付件编号", "来源孔", "岩样记录ID", "岩样编号", "岩石名称",
        "清单袋标号", "袋标版本", "袋标状态", "当前可受理袋标", "可受理版本",
        "受理状态", "实际受理清单", "试验编号",
    ])
    for row in rows:
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in row
        ])
    return output.getvalue()


def _reject(db: sqlite3.Connection, outcome: str, message: str, **detail: Any) -> dict[str, Any]:
    delivery_id = detail.pop("delivery_id", "")
    manifest_no = detail.pop("manifest_no", "")
    scanned = detail.pop("scanned_label", "")
    db.execute(
        "INSERT INTO handover_attempt "
        "(attempt_id, delivery_id, manifest_no, scanned_label, outcome, message, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (new_id("TRY"), delivery_id, manifest_no, scanned, outcome, message, now_iso()),
    )
    return {"ok": False, "outcome": outcome, "message": message, **detail}


def _next_lab_test_no(db: sqlite3.Connection, manifest_no: str, delivery_id: str) -> str:
    tests = _module_rows(db, "lab_test")
    used = {_norm(test.get("试验编号")) for test in tests}
    digest = manifest_no.rsplit("-", 1)[-1].lstrip("0") or "0"
    token = delivery_id.removeprefix("DLV-").replace("-", "")
    for index in range(1, 1000):
        candidate = f"LAB-{digest}-{token}"
        if index > 1:
            candidate = f"{candidate}-{index}"
        if _norm(candidate) not in used:
            return candidate
    raise HandoverError("lab_test_conflict", "无法生成试验编号")


def accept(
    *,
    manifest_no: str,
    delivery_id: str,
    scanned_label: str,
    borehole: str = "",
    reviewer: str = "",
    note: str = "",
) -> dict[str, Any]:
    """试验室接收一件实物；只成功受理一次，并回查既有试验。"""
    scanned = _norm(scanned_label)
    if not manifest_no or not delivery_id or not scanned:
        with handover_store.edit() as db:
            return _reject(
                db, "invalid_request", "清单号、交付件编号和扫描袋标均为必填",
                delivery_id=delivery_id, manifest_no=manifest_no, scanned_label=scanned_label,
            )

    with handover_store.edit() as db:
        manifest = _manifest_header(db, manifest_no)
        if manifest is None:
            return _reject(
                db, "manifest_not_found", f"移交清单 {manifest_no} 不存在",
                delivery_id=delivery_id, manifest_no=manifest_no, scanned_label=scanned_label,
            )
        item = next(
            (row for row in manifest["items"] if row["delivery_id"] == delivery_id), None
        )
        if item is None:
            return _reject(
                db, "manifest_mismatch",
                f"交付件 {delivery_id} 不在清单 {manifest_no} 中，请按实物所属清单接样",
                delivery_id=delivery_id, manifest_no=manifest_no, scanned_label=scanned_label,
            )
        delivery = _find_delivery(db, delivery_id)
        if delivery is None:
            return _reject(
                db, "delivery_not_found", f"交付件 {delivery_id} 不存在",
                delivery_id=delivery_id, manifest_no=manifest_no, scanned_label=scanned_label,
            )
        if borehole and _norm(borehole) != _norm(delivery["borehole"]):
            return _reject(
                db, "not_same_sample",
                f"来源孔 {borehole} 与交付件 {delivery['borehole']} 不符，不能按同一岩样受理",
                delivery_id=delivery_id, manifest_no=manifest_no, scanned_label=scanned_label,
                delivery=_delivery_view(db, delivery),
            )

        # 1) 交付件还是不是原鉴定记录那件岩样
        record = next(
            (
                row for row in _module_rows(db, "rock_sample")
                if int(row.get("id", 0)) == int(delivery["rock_sample_id"])
            ),
            None,
        )
        if (
            record is None
            or _norm(record.get("岩样编号")) != _norm(delivery["rock_sample_no"])
            or _norm(record.get("取样钻孔")) != _norm(delivery["borehole"])
        ):
            return _reject(
                db, "sample_changed",
                f"交付件 {delivery['borehole']}/{delivery['rock_sample_no']} 与原岩样记录不一致，需重新核对",
                delivery_id=delivery_id, manifest_no=manifest_no, scanned_label=scanned_label,
                delivery=_delivery_view(db, delivery),
            )

        # 2) 扫描袋标属于哪件实物、哪个版本
        label_rows = db.execute(
            "SELECT * FROM handover_bag_label WHERE upper(label_no)=upper(?)",
            (scanned_label.strip(),),
        ).fetchall()
        own = [row for row in label_rows if row["delivery_id"] == delivery_id]
        others = [row for row in label_rows if row["delivery_id"] != delivery_id]

        if not own:
            if others:
                candidates = []
                for row in others:
                    other = _find_delivery(db, row["delivery_id"])
                    if other is not None:
                        candidates.append({
                            "delivery_id": other["delivery_id"],
                            "borehole": other["borehole"],
                            "rock_sample_no": other["rock_sample_no"],
                            "label_no": row["label_no"],
                            "label_status": row["status"],
                        })
                same_number = any(
                    _norm(candidate["rock_sample_no"]) == _norm(delivery["rock_sample_no"])
                    for candidate in candidates
                )
                message = (
                    f"扫描袋标 {scanned_label} 属于其他来源孔，与交付件 "
                    f"{delivery['borehole']}/{delivery['rock_sample_no']} 不是同一岩样"
                    if same_number
                    else f"扫描袋标 {scanned_label} 不属于交付件 {delivery_id}"
                )
                return _reject(
                    db, "not_same_sample", message,
                    delivery_id=delivery_id, manifest_no=manifest_no,
                    scanned_label=scanned_label, candidates=candidates,
                )
            return _reject(
                db, "unknown_label", f"系统没有袋标 {scanned_label} 的打印记录",
                delivery_id=delivery_id, manifest_no=manifest_no, scanned_label=scanned_label,
            )

        label = own[0]
        current = _current_label(db, delivery_id)
        if label["status"] != CURRENT_LABEL:
            state = label["status"] if label["status"].startswith("已") else f"已{label['status']}"
            current_text = (
                f"当前可受理袋标为 {current['label_no']}（第{current['version']}版），请重扫"
                if current is not None
                else "当前没有可受理袋标，请联系现场重打"
            )
            return _reject(
                db, "label_superseded",
                f"袋标 {label['label_no']}（第{label['version']}版）{state}，{current_text}",
                delivery_id=delivery_id, manifest_no=manifest_no, scanned_label=scanned_label,
                acceptable_label=_label_view(current),
                stale_label=_label_view(label),
                delivery=_delivery_view(db, delivery),
            )

        # 3) 已经受理过就不再开试验
        existing_acceptance = _acceptance_of(db, delivery_id)
        if existing_acceptance:
            return _reject(
                db, "already_accepted",
                f"该件已于 {existing_acceptance['accepted_at']} 按清单 "
                f"{existing_acceptance['manifest_no']} 受理，试验 {existing_acceptance['lab_test_no']} "
                "已存在，本次不重复开试验",
                delivery_id=delivery_id, manifest_no=manifest_no, scanned_label=scanned_label,
                acceptance=existing_acceptance,
            )

        labels = _labels_of(db, delivery_id)
        tests = _module_rows(db, "lab_test")
        related = [
            test for test in tests
            if _test_matches_delivery(test, delivery["borehole"], delivery["rock_sample_no"], labels)
        ]
        # 裸岩样编号无法区分同号异孔；只有全库唯一时才允许算作本件的既有试验。
        bare = _norm(delivery["rock_sample_no"])
        exclusive = _delivery_for_sample_no(db, delivery["rock_sample_no"]) == delivery_id
        related = [
            test for test in related
            if _norm(test.get("样品编号")) != bare or exclusive
        ]

        review_original_label = False
        lab_test: dict[str, Any] | None = None
        if related:
            lab_test = related[0]
            referenced = _norm(lab_test.get("样品编号"))
            # 既有试验的样品编号若仍停在某个旧袋标上（如误贴的 R-56），
            # 说明它当时按旧标签接样，需要人工复核原袋标。
            current_refs = {
                _norm(f"{delivery['borehole']}/{delivery['rock_sample_no']}"),
                *{
                    _norm(f"{delivery['borehole']}/{label['label_no']}")
                    for label in labels if label["status"] == CURRENT_LABEL
                },
            }
            stale_refs = {
                _norm(f"{delivery['borehole']}/{label['label_no']}")
                for label in labels if label["status"] != CURRENT_LABEL
            }
            # 裸岩样编号仍可能停在旧袋标上：试验备注里记着 R-56 的录入依据。
            stale_notes = [
                _norm(f"袋标 {label['label_no']}") for label in labels
                if label["status"] != CURRENT_LABEL
            ]
            note_text = _norm(lab_test.get("备注说明"))
            review_original_label = (
                referenced in stale_refs and referenced not in current_refs
            ) or any(token in note_text for token in stale_notes)
        else:
            test_no = _next_lab_test_no(db, manifest_no, delivery_id)
            lab_test = {
                "id": max((int(test.get("id", 0)) for test in tests), default=0) + 1,
                "status": "待试验",
                "pending": True,
                "abnormal": False,
                "试验编号": test_no,
                "样品编号": f"{delivery['borehole']}/{delivery['rock_sample_no']}",
                "试验项目": "岩样鉴定复核试验",
                "试验方法": "按移交清单接样",
                "试验结果": "",
                "试验人": reviewer or "试验室",
                "试验日期": now_iso()[:10],
                "备注说明": (
                    f"按移交清单 {manifest_no} 受理；洞号 {delivery['borehole']}；"
                    f"袋标 {label['label_no']}（第{label['version']}版）"
                ),
            }
            tests.append(lab_test)
            _save_module_rows(db, "lab_test", tests)

        accepted_at = now_iso()
        acceptance_id = new_id("ACC")
        snapshot = {
            "manifest_no": manifest_no,
            "manifest_created_at": manifest["created_at"],
            "request_key": manifest["request_key"],
            "item": item,
            "delivery": {
                "delivery_id": delivery["delivery_id"],
                "borehole": delivery["borehole"],
                "rock_sample_id": delivery["rock_sample_id"],
                "rock_sample_no": delivery["rock_sample_no"],
                "rock_name": delivery["rock_name"],
            },
            "scanned_label": scanned_label.strip(),
            "accepted_label": _label_view(label),
            "current_label_at_acceptance": _label_view(current),
            "manifest_label_at_issue": {
                "label_id": item["label_id"],
                "label_no": item["label_no"],
                "version": item["label_version"],
                "status": item["label_status"],
            },
            "lab_test_no": lab_test["试验编号"],
            "lab_test_ref": lab_test.get("样品编号", ""),
            "accepted_at": accepted_at,
            "reviewer": reviewer,
            "note": note,
        }
        db.execute(
            "INSERT INTO handover_acceptance "
            "(acceptance_id, delivery_id, manifest_no, scanned_label, label_id, label_no, "
            " label_version, borehole, rock_sample_id, rock_sample_no, lab_test_id, lab_test_no, "
            " review_original_label, accepted_at, snapshot_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                acceptance_id, delivery_id, manifest_no, scanned_label.strip(), label["label_id"],
                label["label_no"], label["version"], delivery["borehole"],
                delivery["rock_sample_id"], delivery["rock_sample_no"], lab_test["id"],
                lab_test["试验编号"], 1 if review_original_label else 0, accepted_at,
                json.dumps(snapshot, ensure_ascii=False),
            ),
        )
        db.execute(
            "UPDATE handover_delivery SET status=? WHERE delivery_id=?",
            (ACCEPTED, delivery_id),
        )
        db.execute(
            "UPDATE handover_manifest SET status=? WHERE manifest_no=?",
            ("部分接收" if len(manifest["items"]) > 1 else "已接收", manifest_no),
        )
        db.execute(
            "INSERT INTO handover_attempt "
            "(attempt_id, delivery_id, manifest_no, scanned_label, outcome, message, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (new_id("TRY"), delivery_id, manifest_no, scanned_label.strip(), "accepted",
             "已受理", accepted_at),
        )

        return {
            "ok": True,
            "outcome": "accepted",
            "message": (
                f"已受理 {delivery['borehole']}/{delivery['rock_sample_no']}，"
                f"袋标 {label['label_no']}（第{label['version']}版）"
                + ("；既有试验按旧袋标录入，需复核原袋标" if review_original_label else "")
            ),
            "acceptance_id": acceptance_id,
            "delivery": _delivery_view(db, delivery),
            "lab_test": lab_test,
            "review_original_label": review_original_label,
            "manifest_item": item,
            "accepted_label": _label_view(label),
            "snapshot": snapshot,
        }


def _delivery_for_sample_no(db: sqlite3.Connection, rock_sample_no: str) -> str | None:
    rows = db.execute(
        "SELECT delivery_id FROM handover_delivery WHERE upper(rock_sample_no)=upper(?)",
        (rock_sample_no,),
    ).fetchall()
    return rows[0]["delivery_id"] if len(rows) == 1 else None


def get_acceptance(acceptance_id: str) -> dict[str, Any] | None:
    with handover_store.read() as db:
        row = db.execute(
            "SELECT * FROM handover_acceptance WHERE acceptance_id=?", (acceptance_id,)
        ).fetchone()
        if row is None:
            return None
        result = {key: row[key] for key in row.keys() if key != "snapshot_json"}
        result["review_original_label"] = bool(result["review_original_label"])
        result["snapshot"] = json.loads(row["snapshot_json"])
        return result


def review_acceptance(acceptance_id: str, *, reviewer: str = "", note: str = "") -> dict[str, Any] | None:
    """记录“已按旧袋标录入的试验经人工复核可信”这一结论，保留原快照。"""
    with handover_store.edit() as db:
        row = db.execute(
            "SELECT * FROM handover_acceptance WHERE acceptance_id=?", (acceptance_id,)
        ).fetchone()
        if row is None:
            return None
        reviewed_at = now_iso()
        snapshot = json.loads(row["snapshot_json"])
        snapshot["review"] = {
            "reviewer": reviewer,
            "note": note,
            "reviewed_at": reviewed_at,
            "original_label": snapshot.get("accepted_label", {}).get("label_no", ""),
            "recorded_test_ref": snapshot.get("lab_test_ref", ""),
        }
        db.execute(
            "UPDATE handover_acceptance SET review_original_label=0, reviewed_at=?, "
            "reviewed_by=?, review_note=?, snapshot_json=? WHERE acceptance_id=?",
            (reviewed_at, reviewer, note, json.dumps(snapshot, ensure_ascii=False), acceptance_id),
        )
        updated = db.execute(
            "SELECT * FROM handover_acceptance WHERE acceptance_id=?", (acceptance_id,)
        ).fetchone()
        result = {key: updated[key] for key in updated.keys() if key != "snapshot_json"}
        result["review_original_label"] = bool(result["review_original_label"])
        result["snapshot"] = json.loads(updated["snapshot_json"])
        return result


def attempts(delivery_id: str = "", manifest_no: str = "") -> list[dict[str, Any]]:
    with handover_store.read() as db:
        clauses: list[str] = []
        params: list[Any] = []
        if delivery_id:
            clauses.append("delivery_id=?")
            params.append(delivery_id)
        if manifest_no:
            clauses.append("manifest_no=?")
            params.append(manifest_no)
        sql = "SELECT * FROM handover_attempt"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC, attempt_id DESC"
        return [dict(row) for row in db.execute(sql, params).fetchall()]
