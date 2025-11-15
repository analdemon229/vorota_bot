import os
from pathlib import Path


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

