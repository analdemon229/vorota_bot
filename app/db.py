import csv
import json
import re
import sqlite3
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import get_db_path, tmp_path, ensure_dirs


_PLATE_TRANSLIT = str.maketrans(
    {
        "А": "A",
        "В": "B",
        "Е": "E",
        "К": "K",
        "М": "M",
        "Н": "H",
        "О": "O",
        "Р": "P",
        "С": "C",
        "Т": "T",
        "У": "Y",
        "Х": "X",
    }
)


def normalize_plate_value(value: Optional[str]) -> str:
    if not value:
        return ""
    cleaned = re.sub(r"[\s-]+", "", str(value)).upper()
    return cleaned.translate(_PLATE_TRANSLIT)


@dataclass
class EntryData:
    street: str
    house_number: str
    unit_type: str
    unit: str
    car_make: str
    car_model: str
    plate: str
    driver_name: str
    driver_phone: str

    def as_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["house"] = format_house(self.street, self.house_number)
        return data


def format_house(street: str, house_number: str) -> str:
    street = street.strip()
    house_number = house_number.strip()
    if street and house_number:
        return f"{street}, {house_number}"
    return street or house_number


def entry_data_house_number(data: Dict[str, Any]) -> str:
    house_number = data.get("house_number")
    if house_number:
        return str(house_number)
    house = data.get("house") or ""
    match = re.search(r"\d+", house)
    return match.group(0) if match else ""


class DB:
    def __init__(self) -> None:
        self._conn: Optional[sqlite3.Connection] = None

    async def init(self) -> None:
        ensure_dirs()
        path = get_db_path()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.create_function("normalize_plate", 1, normalize_plate_value)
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
        # phone tasks (phone dispatch queue)
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS phone_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id INTEGER,
                user_id INTEGER,
                tg_id INTEGER,
                username TEXT,
                full_name TEXT,
                phone TEXT,
                action TEXT NOT NULL,
                status INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            """
        )
        # entry tasks (entries dispatch queue)
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS entry_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id INTEGER NOT NULL,
                user_id INTEGER,
                action TEXT NOT NULL,
                target_entry_id INTEGER,
                entry_data TEXT,
                status INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            """
        )
        self._conn.commit()
        # Ensure backward-compatible columns
        self._ensure_user_admin_notified()
        self._ensure_entry_address_columns()
        self._ensure_house_admins_table()

    def _ensure_user_admin_notified(self) -> None:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("PRAGMA table_info(users)")
        cols = {row[1] for row in cur.fetchall()}
        if "admin_notified" not in cols:
            cur.execute("ALTER TABLE users ADD COLUMN admin_notified INTEGER NOT NULL DEFAULT 0")
            self._conn.commit()

    def _ensure_entry_address_columns(self) -> None:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("PRAGMA table_info(entries)")
        cols = {row[1] for row in cur.fetchall()}
        if "street" not in cols:
            cur.execute("ALTER TABLE entries ADD COLUMN street TEXT")
        if "house_number" not in cols:
            cur.execute("ALTER TABLE entries ADD COLUMN house_number TEXT")
        self._conn.commit()

    def _ensure_house_admins_table(self) -> None:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS house_admins (
                user_id INTEGER NOT NULL,
                house_number TEXT NOT NULL,
                UNIQUE(user_id, house_number)
            );
            """
        )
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

    async def list_users_by_role(self, role: str) -> List[sqlite3.Row]:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("SELECT * FROM users WHERE IFNULL(role,'user') = ? ORDER BY id ASC", (role,))
        return cur.fetchall()

    async def set_house_admin_houses(self, tg_id: int, houses: List[str]) -> None:
        user = await self.ensure_user(tg_id, username="", full_name="")
        user_id = user["id"]
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("DELETE FROM house_admins WHERE user_id=?", (user_id,))
        for h in houses:
            cur.execute(
                "INSERT OR IGNORE INTO house_admins (user_id, house_number) VALUES (?, ?)",
                (user_id, h.strip()),
            )
        self._conn.commit()

    async def get_house_admin_houses(self, tg_id: int) -> List[str]:
        user = await self.ensure_user(tg_id, username="", full_name="")
        user_id = user["id"]
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("SELECT house_number FROM house_admins WHERE user_id=?", (user_id,))
        return [row[0] for row in cur.fetchall()]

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
        street = data.get("street") or ""
        house_number = data.get("house_number") or ""
        house = data.get("house") or format_house(street, house_number)
        cur.execute(
            """
            INSERT INTO entries (street, house_number, house, unit_type, unit, car_make, car_model, plate, driver_name, driver_phone, created_by, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                street,
                house_number,
                house,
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
        street = data.get("street") or ""
        house_number = data.get("house_number") or ""
        house = data.get("house") or format_house(street, house_number)
        cur.execute(
            """
            UPDATE entries SET street=?, house_number=?, house=?, unit_type=?, unit=?, car_make=?, car_model=?, plate=?, driver_name=?, driver_phone=?, updated_at=?
            WHERE id=?
            """,
            (
                street,
                house_number,
                house,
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

    async def list_entries(self, limit: int = 50) -> List[sqlite3.Row]:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("SELECT * FROM entries ORDER BY id DESC LIMIT ?", (limit,))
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

    async def find_entries_by_plate(self, plate: str) -> List[sqlite3.Row]:
        assert self._conn is not None
        normalized = normalize_plate_value(plate)
        if not normalized:
            return []
        cur = self._conn.cursor()
        cur.execute(
            """
            SELECT * FROM entries
            WHERE normalize_plate(IFNULL(plate,'')) = ?
            ORDER BY id DESC
            """,
            (normalized,),
        )
        return cur.fetchall()

    async def find_entries_by_unit(self, unit: str) -> List[sqlite3.Row]:
        assert self._conn is not None
        like = f"%{unit.strip()}%"
        cur = self._conn.cursor()
        cur.execute(
            "SELECT * FROM entries WHERE unit LIKE ? ORDER BY id DESC",
            (like,),
        )
        return cur.fetchall()

    async def find_entries_by_driver_phone(self, phone: str) -> List[sqlite3.Row]:
        assert self._conn is not None
        normalized = re.sub(r"[^\d+]", "", phone or "")
        if not normalized:
            return []
        cur = self._conn.cursor()
        cur.execute(
            """
            SELECT * FROM entries
            WHERE REPLACE(REPLACE(IFNULL(driver_phone,''), ' ', ''), '-', '') LIKE ?
            ORDER BY id DESC
            """,
            (f"%{normalized}%",),
        )
        return cur.fetchall()

    async def create_entry_task(
        self,
        request_id: int,
        user_id: Optional[int],
        action: str,
        target_entry_id: Optional[int],
        entry_data: Optional[Dict[str, Any]],
    ) -> int:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            """
            INSERT INTO entry_tasks (request_id, user_id, action, target_entry_id, entry_data, status, created_at)
            VALUES (?, ?, ?, ?, ?, 0, ?)
            """,
            (
                request_id,
                user_id,
                action,
                target_entry_id,
                json.dumps(entry_data or {}, ensure_ascii=False),
                datetime.utcnow().isoformat(),
            ),
        )
        self._conn.commit()
        return cur.lastrowid

    async def list_entry_tasks(self, status: Optional[int] = None) -> List[Dict[str, Any]]:
        assert self._conn is not None
        cur = self._conn.cursor()
        sql = """
            SELECT et.*, u.tg_id, u.username, u.full_name
            FROM entry_tasks et
            LEFT JOIN users u ON et.user_id = u.id
        """
        params: Tuple[Any, ...] = ()
        if status is not None:
            sql += " WHERE et.status=?"
            params = (status,)
        sql += " ORDER BY et.id ASC"
        cur.execute(sql, params)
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

    async def mark_entry_tasks_sent(self, task_ids: List[int]) -> None:
        if not task_ids:
            return
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            f"UPDATE entry_tasks SET status=1 WHERE id IN ({','.join('?' for _ in task_ids)})",
            task_ids,
        )
        self._conn.commit()

    async def delete_entry_tasks(self, task_ids: List[int]) -> None:
        if not task_ids:
            return
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            f"DELETE FROM entry_tasks WHERE id IN ({','.join('?' for _ in task_ids)})",
            task_ids,
        )
        self._conn.commit()

    async def create_phone_task(self, request_id: int, user_row: sqlite3.Row, phone: str, action: str) -> int:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            """
            INSERT INTO phone_tasks (request_id, user_id, tg_id, username, full_name, phone, action, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                request_id,
                user_row["id"] if user_row else None,
                user_row["tg_id"] if user_row else None,
                user_row["username"] if user_row else "",
                user_row["full_name"] if user_row else "",
                phone,
                action,
                datetime.utcnow().isoformat(),
            ),
        )
        self._conn.commit()
        return cur.lastrowid

    async def list_phone_tasks(self, status: Optional[int] = None) -> List[sqlite3.Row]:
        assert self._conn is not None
        cur = self._conn.cursor()
        if status is None:
            cur.execute("SELECT * FROM phone_tasks ORDER BY id ASC")
        else:
            cur.execute("SELECT * FROM phone_tasks WHERE status=? ORDER BY id ASC", (status,))
        return cur.fetchall()

    async def mark_phone_tasks_sent(self, task_ids: List[int]) -> None:
        if not task_ids:
            return
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            f"UPDATE phone_tasks SET status=1 WHERE id IN ({','.join('?' for _ in task_ids)})",
            task_ids,
        )
        self._conn.commit()

    async def delete_phone_tasks(self, task_ids: List[int]) -> None:
        if not task_ids:
            return
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute(
            f"DELETE FROM phone_tasks WHERE id IN ({','.join('?' for _ in task_ids)})",
            task_ids,
        )
        self._conn.commit()

    async def set_user_phone(self, user_id: int, phone: Optional[str]) -> None:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("UPDATE users SET phone=? WHERE id=?", (phone, user_id))
        self._conn.commit()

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

    async def get_change_request(self, req_id: int) -> Optional[Dict[str, Any]]:
        assert self._conn is not None
        cur = self._conn.cursor()
        cur.execute("SELECT * FROM change_requests WHERE id=?", (req_id,))
        row = cur.fetchone()
        if not row:
            return None
        data = dict(row)
        try:
            data["entry_data"] = json.loads(data.get("entry_data") or "{}")
        except Exception:
            data["entry_data"] = {}
        return data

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

        # Resolve author data
        cur.execute("SELECT * FROM users WHERE id=?", (author_id,))
        author_row = cur.fetchone()
        author_tg_id = author_row["tg_id"] if author_row else None

        if action in {"create", "update", "delete"}:
            task_data = entry_data
            if action == "delete":
                snapshot = entry_data or {}
                target_id = req["target_entry_id"]
                if target_id and not snapshot:
                    entry_row = await self.get_entry(target_id)
                    if entry_row:
                        snapshot = dict(entry_row)
                task_data = snapshot
            await self.create_entry_task(
                request_id=req_id,
                user_id=author_id,
                action=action,
                target_entry_id=req["target_entry_id"],
                entry_data=task_data,
            )
        elif action in {"send_msg", "phone_add", "phone_remove"}:
            if action in {"phone_add", "phone_remove"} and author_row:
                await self.create_phone_task(req_id, author_row, entry_data.get("phone", ""), action)
            # For legacy send_msg just mark as approved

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
    async def export_entries(self, house_numbers: Optional[set[str]] = None) -> Tuple[str, str]:
        assert self._conn is not None
        cur = self._conn.cursor()
        filter_clause = ""
        params: list[Any] = []
        houses = None
        if house_numbers:
            houses = {str(h) for h in house_numbers if str(h)}
        if houses:
            placeholders = ",".join("?" for _ in houses)
            filter_clause = f" WHERE IFNULL(house_number,'') IN ({placeholders})"
            params = list(houses)
        cur.execute(
            f"SELECT house, house_number, street, unit_type, unit, car_make, car_model, plate, driver_name, driver_phone FROM entries{filter_clause} ORDER BY id ASC",
            params,
        )
        rows = cur.fetchall()
        pending_tasks = await self.list_entry_tasks(status=0)
        if houses:
            pending_tasks = [
                t for t in pending_tasks if entry_data_house_number(t.get("entry_data") or {}) in houses
            ]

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
            pending_ws = wb.create_sheet("В ожидании")
            pending_ws.append([
                "Действие",
                "Дом",
                "Тип помещения",
                "Номер/название",
                "Марка авто",
                "Модель",
                "Госномер",
                "ФИО водителя",
                "Телефон водителя",
            ])
            for t in pending_tasks:
                data = t.get("entry_data") or {}
                pending_ws.append([
                    t["action"],
                    data.get("house"),
                    data.get("unit_type"),
                    data.get("unit"),
                    data.get("car_make"),
                    data.get("car_model"),
                    data.get("plate"),
                    data.get("driver_name"),
                    data.get("driver_phone"),
                ])
            path = tmp_path("export.xlsx")
            wb.save(path)
            return str(path), "xlsx"
        except Exception:
            pass

        # CSV fallback (Excel-compatible)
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
            writer.writerow([])
            writer.writerow(["Заявки в ожидании"])
            writer.writerow(
                [
                    "Действие",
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
            for t in pending_tasks:
                data = t.get("entry_data") or {}
                writer.writerow(
                    [
                        t["action"],
                        data.get("house"),
                        data.get("unit_type"),
                        data.get("unit"),
                        data.get("car_make"),
                        data.get("car_model"),
                        data.get("plate"),
                        data.get("driver_name"),
                        data.get("driver_phone"),
                    ]
                )
        return str(path), "csv"
