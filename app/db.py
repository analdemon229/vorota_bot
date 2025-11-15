import json
import sqlite3
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import get_db_path, tmp_path, ensure_dirs


@dataclass
class EntryData:
    house: str
    unit_type: str
    unit: str
    car_make: str
    car_model: str
    plate: str
    driver_name: str
    driver_phone: str

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


class DB:
    def __init__(self) -> None:
        self._conn: Optional[sqlite3.Connection] = None

    async def init(self) -> None:
        ensure_dirs()
        path = get_db_path()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        cur = self._conn.cursor()
        # users
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id INTEGER UNIQUE NOT NULL,
                username TEXT,
                full_name TEXT,
                role TEXT NOT NULL DEFAULT 'user',
                phone TEXT,
                created_at TEXT NOT NULL
            );
            """
        )
        # entries
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                house TEXT NOT NULL,
                unit_type TEXT NOT NULL,
                unit TEXT NOT NULL,
                car_make TEXT,
                car_model TEXT,
                plate TEXT,
                driver_name TEXT,
                driver_phone TEXT,
                created_by INTEGER,
                updated_at TEXT
            );
            """
        )
        # change_requests
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS change_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                target_entry_id INTEGER,
                entry_data TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                resolved_at TEXT,
                approved_by INTEGER,
                note TEXT
            );
            """
        )
        # settings
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )
        # audit
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                user_id INTEGER,
                action TEXT NOT NULL,
                details TEXT
            );
            """
        )
        self._conn.commit()
        # Ensure backward-compatible columns
        self._ensure_user_admin_notified()

    def _ensure_user_admin_notified(self) -> None:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("PRAGMA table_info(users)")
        cols = {row[1] for row in cur.fetchall()}
        if "admin_notified" not in cols:
            cur.execute("ALTER TABLE users ADD COLUMN admin_notified INTEGER NOT NULL DEFAULT 0")
            self._conn.commit()

    # ------------- users -------------
    async def ensure_user(self, tg_id: int, username: str, full_name: str) -> sqlite3.Row:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("SELECT * FROM users WHERE tg_id=?", (tg_id,))
        row = cur.fetchone()
        if row:
            return row
        cur.execute(
            "INSERT INTO users (tg_id, username, full_name, created_at) VALUES (?, ?, ?, ?)",
            (tg_id, username, full_name, datetime.utcnow().isoformat()),
        )
        self._conn.commit()
        cur.execute("SELECT * FROM users WHERE tg_id=?", (tg_id,))
        return cur.fetchone()

    async def set_user_role(self, tg_id: int, role: str) -> None:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("UPDATE users SET role=? WHERE tg_id=?", (role, tg_id))
        self._conn.commit()

    async def get_user_by_tg(self, tg_id: int) -> Optional[sqlite3.Row]:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("SELECT * FROM users WHERE tg_id=?", (tg_id,))
        return cur.fetchone()

    async def list_non_admin_users(self, limit: int = 50) -> List[sqlite3.Row]:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            "SELECT * FROM users WHERE IFNULL(role,'user') <> 'admin' ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        return cur.fetchall()

    async def get_admin_notified(self, tg_id: int) -> int:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("SELECT admin_notified FROM users WHERE tg_id=?", (tg_id,))
        row = cur.fetchone()
        if not row:
            return 0
        try:
            return int(row[0])
        except Exception:
            return 0

    async def set_admin_notified(self, tg_id: int, flag: int) -> None:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("UPDATE users SET admin_notified=? WHERE tg_id=?", (flag, tg_id))
        self._conn.commit()

    # ------------- entries -------------
    async def insert_entry(self, data: Dict[str, Any], created_by: Optional[int]) -> int:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            """
            INSERT INTO entries (house, unit_type, unit, car_make, car_model, plate, driver_name, driver_phone, created_by, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data.get("house"),
                data.get("unit_type"),
                data.get("unit"),
                data.get("car_make"),
                data.get("car_model"),
                data.get("plate"),
                data.get("driver_name"),
                data.get("driver_phone"),
                created_by,
                datetime.utcnow().isoformat(),
            ),
        )
        self._conn.commit()
        return cur.lastrowid

    async def update_entry(self, entry_id: int, data: Dict[str, Any]) -> None:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            """
            UPDATE entries SET house=?, unit_type=?, unit=?, car_make=?, car_model=?, plate=?, driver_name=?, driver_phone=?, updated_at=?
            WHERE id=?
            """,
            (
                data.get("house"),
                data.get("unit_type"),
                data.get("unit"),
                data.get("car_make"),
                data.get("car_model"),
                data.get("plate"),
                data.get("driver_name"),
                data.get("driver_phone"),
                datetime.utcnow().isoformat(),
                entry_id,
            ),
        )
        self._conn.commit()

    async def delete_entry(self, entry_id: int) -> None:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("DELETE FROM entries WHERE id=?", (entry_id,))
        self._conn.commit()

    async def get_entry(self, entry_id: int) -> Optional[sqlite3.Row]:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("SELECT * FROM entries WHERE id=?", (entry_id,))
        return cur.fetchone()

    async def list_user_entries(self, user_id: int) -> List[sqlite3.Row]:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("SELECT * FROM entries WHERE created_by=? ORDER BY id DESC", (user_id,))
        return cur.fetchall()

    async def search_entries(self, q: str, limit: int = 100) -> List[sqlite3.Row]:
        assert self._conn is not None
        cur = self._conn.cursor()
        like = f"%{q}%"
        cur.execute(
            """
            SELECT * FROM entries
            WHERE house LIKE ? OR unit LIKE ? OR unit_type LIKE ? OR car_make LIKE ? OR car_model LIKE ?
               OR plate LIKE ? OR driver_name LIKE ? OR driver_phone LIKE ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (like, like, like, like, like, like, like, like, limit),
        )
        return cur.fetchall()

    # ------------- change requests -------------
    async def create_change_request(
        self,
        user_id: int,
        action: str,
        target_entry_id: Optional[int],
        entry_data: Optional[Dict[str, Any]],
        note: Optional[str],
    ) -> int:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            """
            INSERT INTO change_requests (user_id, action, target_entry_id, entry_data, status, created_at, note)
            VALUES (?, ?, ?, ?, 'pending', ?, ?)
            """,
            (
                user_id,
                action,
                target_entry_id,
                json.dumps(entry_data or {}, ensure_ascii=False),
                datetime.utcnow().isoformat(),
                note,
            ),
        )
        self._conn.commit()
        return cur.lastrowid

    async def list_pending_requests(self, limit: int = 50) -> List[Dict[str, Any]]:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            "SELECT * FROM change_requests WHERE status='pending' ORDER BY id ASC LIMIT ?",
            (limit,),
        )
        rows = cur.fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["entry_data"] = json.loads(d.get("entry_data") or "{}")
            except Exception:
                d["entry_data"] = {}
            out.append(d)
        return out

    async def approve_request(self, req_id: int, approver_tg_id: int) -> Optional[Dict[str, Any]]:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("SELECT * FROM change_requests WHERE id=?", (req_id,))
        req = cur.fetchone()
        if not req or req["status"] != "pending":
            return None
        action = req["action"]
        entry_data = json.loads(req["entry_data"] or "{}")
        author_id = req["user_id"]

        # Resolve author tg_id
        cur.execute("SELECT tg_id FROM users WHERE id=?", (author_id,))
        u = cur.fetchone()
        author_tg_id = u["tg_id"] if u else None

        if action == "create":
            await self.insert_entry(entry_data, created_by=author_id)
        elif action == "update":
            target_id = req["target_entry_id"]
            if target_id:
                await self.update_entry(target_id, entry_data)
        elif action == "delete":
            target_id = req["target_entry_id"]
            if target_id:
                await self.delete_entry(target_id)
        elif action == "send_msg":
            # Mark approved; actual sending handled by bot logic (optional)
            pass

        cur.execute(
            "UPDATE change_requests SET status='approved', resolved_at=?, approved_by=? WHERE id=?",
            (datetime.utcnow().isoformat(), approver_tg_id, req_id),
        )
        self._conn.commit()
        return {"author_tg_id": author_tg_id}

    async def reject_request(self, req_id: int, approver_tg_id: int, note: Optional[str]) -> None:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            "UPDATE change_requests SET status='rejected', resolved_at=?, approved_by=?, note=? WHERE id=?",
            (datetime.utcnow().isoformat(), approver_tg_id, note, req_id),
        )
        self._conn.commit()

    # ------------- settings -------------
    async def set_service_chat_id(self, chat_id: int) -> None:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            "INSERT INTO settings(key, value) VALUES('service_chat_id', ?)\n             ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(chat_id),),
        )
        self._conn.commit()

    async def get_service_chat_id(self) -> Optional[int]:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("SELECT value FROM settings WHERE key='service_chat_id'")
        row = cur.fetchone()
        if not row or not row["value"]:
            return None
        try:
            return int(row["value"])
        except ValueError:
            return None

    # ------------- export -------------
    async def export_entries(self) -> Tuple[str, str]:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            "SELECT house, unit_type, unit, car_make, car_model, plate, driver_name, driver_phone FROM entries ORDER BY id ASC"
        )
        rows = cur.fetchall()

        # Try XLSX export via openpyxl; fallback to CSV
        try:
            import openpyxl  # type: ignore
            from openpyxl import Workbook  # noqa: F401

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.append([
                "Дом",
                "Тип помещения",
                "Номер/название",
                "Марка авто",
                "Модель",
                "Госномер",
                "ФИО водителя",
                "Номер телефона",
            ])
            for r in rows:
                ws.append([r["house"], r["unit_type"], r["unit"], r["car_make"], r["car_model"], r["plate"], r["driver_name"], r["driver_phone"]])
            path = tmp_path("export.xlsx")
            wb.save(path)
            return str(path), "xlsx"
        except Exception:
            pass

        # CSV fallback (Excel-compatible)
        import csv

        path = tmp_path("export.csv")
        with open(path, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f, delimiter=",")
            writer.writerow(
                [
                    "Дом",
                    "Тип помещения",
                    "Номер/название",
                    "Марка авто",
                    "Модель",
                    "Госномер",
                    "ФИО водителя",
                    "Номер телефона",
                ]
            )
            for r in rows:
                writer.writerow(
                    [
                        r["house"],
                        r["unit_type"],
                        r["unit"],
                        r["car_make"],
                        r["car_model"],
                        r["plate"],
                        r["driver_name"],
                        r["driver_phone"],
                    ]
                )
        return str(path), "csv"
