import os
from pathlib import Path
from typing import Dict


BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "config"
DATA_DIR = BASE_DIR / "data"
TMP_DIR = BASE_DIR / "tmp"


def ensure_dirs() -> None:
    for d in (CONFIG_DIR, DATA_DIR, TMP_DIR):
        d.mkdir(parents=True, exist_ok=True)


def load_bot_token() -> str:
    # Priority: env var -> file
    token = os.getenv("BOT_TOKEN", "").strip()
    if token:
        return token
    path = CONFIG_DIR / "bot_token.txt"
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    return ""


def load_admin_ids() -> set[int]:
    # Priority: env var ADMIN_IDS="1,2,3" -> file
    env_admins = os.getenv("ADMIN_IDS", "").strip()
    ids: set[int] = set()
    if env_admins:
        for p in env_admins.split(','):
            p = p.strip()
            if not p:
                continue
            try:
                ids.add(int(p))
            except ValueError:
                pass
        if ids:
            return ids
    path = CONFIG_DIR / "admin_ids.txt"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                ids.add(int(line))
            except ValueError:
                continue
    return ids


def load_backoffice_ids() -> set[int]:
    env_ids = os.getenv("BACKOFFICE_IDS", "").strip()
    ids: set[int] = set()
    if env_ids:
        for p in env_ids.split(","):
            p = p.strip()
            if not p:
                continue
            try:
                ids.add(int(p))
            except ValueError:
                continue
        if ids:
            return ids
    path = CONFIG_DIR / "backoffice_ids.txt"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                ids.add(int(line))
            except ValueError:
                continue
    return ids


def load_house_admins() -> Dict[str, list[int]]:
    import json

    env_val = os.getenv("HOUSE_ADMINS", "").strip()
    mapping: Dict[str, list[int]] = {}
    if env_val:
        try:
            parsed = json.loads(env_val)
            for house, ids in parsed.items():
                try:
                    house_key = str(house).strip()
                except Exception:
                    continue
                if not house_key:
                    continue
                house_ids: list[int] = []
                for val in ids if isinstance(ids, list) else []:
                    try:
                        house_ids.append(int(val))
                    except (ValueError, TypeError):
                        continue
                if house_ids:
                    mapping[house_key] = house_ids
        except Exception:
            mapping = {}
        if mapping:
            return mapping
    path = CONFIG_DIR / "house_admins.txt"
    if not path.exists():
        return {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            continue
        house, ids_str = line.split(":", 1)
        house = house.strip()
        if not house:
            continue
        ids_list: list[int] = []
        for part in ids_str.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                ids_list.append(int(part))
            except ValueError:
                continue
        if ids_list:
            mapping[house] = ids_list
    return mapping


def get_db_path() -> Path:
    ensure_dirs()
    db_path = os.getenv("DB_PATH")
    if db_path:
        p = Path(db_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    return DATA_DIR / "vorota.db"


def tmp_path(filename: str) -> Path:
    ensure_dirs()
    return TMP_DIR / filename
