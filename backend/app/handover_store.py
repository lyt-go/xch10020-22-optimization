"""岩样移交与试验室受理的持久化层。

岩样编号只在钻孔内唯一，袋标又会在现场重打，因此移交不能继续以“岩样编号”
或“袋标号”作为行标识。这里用 `delivery_id` 表示一件实物交付件，清单、受理
和试验都围绕它落库；同一袋号跨孔出现时也只是两个不同的 delivery。

本层与通用模块表共用一个 SQLite 文件，但使用独立的关系表：
- handover_delivery      一件实物交付件（绑定原岩样记录和来源孔）
- handover_bag_label     袋标版本（历史作废版本也保留）
- handover_manifest      移交清单（request_key 保证下载重试不换清单）
- handover_manifest_item 清单快照（来源孔、岩样记录、出单时袋标）
- handover_acceptance    受理结果（delivery 唯一，保存清单和袋标快照）
- handover_attempt       接收尝试审计（扫错标签、重复清单等也留痕）
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone

from app.store import store

SCHEMA = """
CREATE TABLE IF NOT EXISTS handover_delivery (
    delivery_id     TEXT PRIMARY KEY,
    rock_sample_id  INTEGER NOT NULL,
    rock_sample_no  TEXT NOT NULL,
    borehole        TEXT NOT NULL,
    rock_name       TEXT NOT NULL DEFAULT '',
    source_status   TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT '待移交',
    created_at      TEXT NOT NULL,
    UNIQUE (borehole, rock_sample_no)
);

CREATE TABLE IF NOT EXISTS handover_bag_label (
    label_id    TEXT PRIMARY KEY,
    delivery_id TEXT NOT NULL REFERENCES handover_delivery(delivery_id),
    label_no    TEXT NOT NULL,
    version     INTEGER NOT NULL,
    status      TEXT NOT NULL,
    printed_at  TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    UNIQUE (delivery_id, label_no, version)
);

CREATE INDEX IF NOT EXISTS idx_handover_label_no
    ON handover_bag_label(label_no);

CREATE TABLE IF NOT EXISTS handover_manifest (
    manifest_no TEXT PRIMARY KEY,
    request_key TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL,
    created_by  TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT '待接收'
);

CREATE TABLE IF NOT EXISTS handover_manifest_item (
    manifest_no    TEXT NOT NULL REFERENCES handover_manifest(manifest_no),
    delivery_id    TEXT NOT NULL REFERENCES handover_delivery(delivery_id),
    borehole       TEXT NOT NULL,
    rock_sample_id INTEGER NOT NULL,
    rock_sample_no TEXT NOT NULL,
    rock_name      TEXT NOT NULL DEFAULT '',
    label_id       TEXT NOT NULL,
    label_no       TEXT NOT NULL,
    label_version  INTEGER NOT NULL,
    label_status   TEXT NOT NULL,
    PRIMARY KEY (manifest_no, delivery_id)
);

CREATE TABLE IF NOT EXISTS handover_acceptance (
    acceptance_id    TEXT PRIMARY KEY,
    delivery_id      TEXT NOT NULL UNIQUE REFERENCES handover_delivery(delivery_id),
    manifest_no      TEXT NOT NULL,
    scanned_label    TEXT NOT NULL,
    label_id         TEXT NOT NULL,
    label_no         TEXT NOT NULL,
    label_version    INTEGER NOT NULL,
    borehole         TEXT NOT NULL,
    rock_sample_id   INTEGER NOT NULL,
    rock_sample_no   TEXT NOT NULL,
    lab_test_id      INTEGER,
    lab_test_no      TEXT NOT NULL,
    review_original_label INTEGER NOT NULL DEFAULT 0,
    reviewed_at      TEXT,
    reviewed_by      TEXT NOT NULL DEFAULT '',
    review_note      TEXT NOT NULL DEFAULT '',
    accepted_at      TEXT NOT NULL,
    snapshot_json    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS handover_attempt (
    attempt_id   TEXT PRIMARY KEY,
    delivery_id  TEXT NOT NULL DEFAULT '',
    manifest_no  TEXT NOT NULL DEFAULT '',
    scanned_label TEXT NOT NULL DEFAULT '',
    outcome      TEXT NOT NULL,
    message      TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_handover_attempt_delivery
    ON handover_attempt(delivery_id);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class HandoverStore:
    def __init__(self) -> None:
        self.path = store.path
        self._init()

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _init(self) -> None:
        with closing(self.connect()) as db, db:
            db.executescript(SCHEMA)
            self._seed(db)

    @contextmanager
    def edit(self):
        """写事务：BEGIN IMMEDIATE 让同一交付件的并发受理串行化。"""
        with closing(self.connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise

    @contextmanager
    def read(self):
        with closing(self.connect()) as db:
            yield db

    def _seed(self, db: sqlite3.Connection) -> None:
        if db.execute("SELECT COUNT(*) FROM handover_delivery").fetchone()[0]:
            return

        deliveries = [
            (
                "DLV-BH23-R55", 4, "R-55", "BH-23", "中风化砂岩", "已鉴定",
                "待移交", "2026-11-29T08:10:00+00:00",
            ),
            (
                "DLV-BH28-R55", 5, "R-55", "BH-28", "强风化泥岩", "已复核",
                "已受理", "2026-11-29T08:12:00+00:00",
            ),
        ]
        db.executemany(
            "INSERT INTO handover_delivery "
            "(delivery_id, rock_sample_id, rock_sample_no, borehole, rock_name, "
            " source_status, status, created_at) VALUES (?,?,?,?,?,?,?,?)",
            deliveries,
        )

        labels = [
            (
                "BL-BH23-R56-V1", "DLV-BH23-R55", "R-56", 1, "已作废",
                "2026-11-28T09:30:00+00:00", "现场误贴，后续已重打 R-55",
            ),
            (
                "BL-BH23-R55-V2", "DLV-BH23-R55", "R-55", 2, "当前",
                "2026-11-30T07:40:00+00:00", "现场重新打印的受理用袋标",
            ),
            (
                "BL-BH28-R55-V1", "DLV-BH28-R55", "R-55", 1, "当前",
                "2026-11-29T08:00:00+00:00", "",
            ),
        ]
        db.executemany(
            "INSERT INTO handover_bag_label "
            "(label_id, delivery_id, label_no, version, status, printed_at, note) "
            "VALUES (?,?,?,?,?,?,?)",
            labels,
        )

        manifests = [
            (
                "HM-20261129-01", "seed-20261129-01", "2026-11-29T08:20:00+00:00",
                "钻探班组长", "待接收",
            ),
            (
                "HM-20261130-02", "seed-20261130-02", "2026-11-30T08:05:00+00:00",
                "钻探班组长", "待接收",
            ),
        ]
        db.executemany(
            "INSERT INTO handover_manifest "
            "(manifest_no, request_key, created_at, created_by, status) "
            "VALUES (?,?,?,?,?)",
            manifests,
        )

        items = [
            (
                "HM-20261129-01", "DLV-BH23-R55", "BH-23", 4, "R-55", "中风化砂岩",
                "BL-BH23-R56-V1", "R-56", 1, "已作废",
            ),
            (
                "HM-20261129-01", "DLV-BH28-R55", "BH-28", 5, "R-55", "强风化泥岩",
                "BL-BH28-R55-V1", "R-55", 1, "当前",
            ),
            (
                "HM-20261130-02", "DLV-BH23-R55", "BH-23", 4, "R-55", "中风化砂岩",
                "BL-BH23-R55-V2", "R-55", 2, "当前",
            ),
            (
                "HM-20261130-02", "DLV-BH28-R55", "BH-28", 5, "R-55", "强风化泥岩",
                "BL-BH28-R55-V1", "R-55", 1, "当前",
            ),
        ]
        db.executemany(
            "INSERT INTO handover_manifest_item "
            "(manifest_no, delivery_id, borehole, rock_sample_id, rock_sample_no, "
            " rock_name, label_id, label_no, label_version, label_status) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            items,
        )

        snapshot = {
            "manifest_no": "HM-20261129-01",
            "manifest_created_at": "2026-11-29T08:20:00+00:00",
            "request_key": "seed-20261129-01",
            "item": {
                "delivery_id": "DLV-BH28-R55",
                "borehole": "BH-28",
                "rock_sample_id": 5,
                "rock_sample_no": "R-55",
                "rock_name": "强风化泥岩",
                "label_id": "BL-BH28-R55-V1",
                "label_no": "R-55",
                "label_version": 1,
                "label_status": "当前",
            },
            "delivery": {
                "delivery_id": "DLV-BH28-R55",
                "borehole": "BH-28",
                "rock_sample_id": 5,
                "rock_sample_no": "R-55",
                "rock_name": "强风化泥岩",
            },
            "scanned_label": "R-55",
            "accepted_label": {
                "label_id": "BL-BH28-R55-V1",
                "label_no": "R-55",
                "version": 1,
                "status": "当前",
            },
            "current_label_at_acceptance": {
                "label_id": "BL-BH28-R55-V1",
                "label_no": "R-55",
                "version": 1,
                "status": "当前",
            },
            "lab_test_no": "LAB-BH28-R55",
            "accepted_at": "2026-11-29T09:00:00+00:00",
        }
        db.execute(
            "INSERT INTO handover_acceptance "
            "(acceptance_id, delivery_id, manifest_no, scanned_label, label_id, "
            " label_no, label_version, borehole, rock_sample_id, rock_sample_no, "
            " lab_test_id, lab_test_no, review_original_label, accepted_at, snapshot_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "ACC-20261129-01", "DLV-BH28-R55", "HM-20261129-01", "R-55",
                "BL-BH28-R55-V1", "R-55", 1, "BH-28", 5, "R-55", 4,
                "LAB-BH28-R55", 0, "2026-11-29T09:00:00+00:00",
                json.dumps(snapshot, ensure_ascii=False),
            ),
        )


handover_store = HandoverStore()


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10].upper()}"
