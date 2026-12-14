"""
db.py -- SQLite helpers.
Single shared connection with WAL mode and a threading.Lock for writes.
Tables:
  folders : id, local_path, channel_id, channel_title, created_at
  uploads : id, folder_id, filename, filepath, status, error, uploaded_at, tg_message_id
"""
import sqlite3, pathlib, threading, os, sys

DATA_DIR = (
    pathlib.Path(sys.executable).parent / "data"
    if getattr(sys, "frozen", False)
    else pathlib.Path(__file__).parent.parent / "data"
)
DB_PATH = DATA_DIR / "uploads.db"

_conn = None
_lock = threading.Lock()


def _get_conn():
    global _conn
    if _conn is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA synchronous=NORMAL")
        _conn.execute("PRAGMA busy_timeout=5000")
        _create_tables(_conn)
    return _conn


def _create_tables(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS folders (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            local_path    TEXT UNIQUE NOT NULL,
            channel_id    INTEGER,
            channel_title TEXT,
            recursive     INTEGER NOT NULL DEFAULT 0,
            created_at    TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS uploads (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            folder_id     INTEGER NOT NULL REFERENCES folders(id),
            filename      TEXT NOT NULL,
            filepath      TEXT NOT NULL UNIQUE,
            status        TEXT NOT NULL DEFAULT 'pending',
            error         TEXT,
            uploaded_at   TEXT,
            tg_message_id INTEGER
        );
    """)
    conn.commit()


def init():
    with _lock:
        c = _get_conn()
        f_cols = [r[1] for r in c.execute("PRAGMA table_info(folders)").fetchall()]
        if "recursive" not in f_cols:
            c.execute("ALTER TABLE folders ADD COLUMN recursive INTEGER NOT NULL DEFAULT 0")
        cols = [r[1] for r in c.execute("PRAGMA table_info(uploads)").fetchall()]
        if "tg_message_id" not in cols:
            c.execute("ALTER TABLE uploads ADD COLUMN tg_message_id INTEGER")
        # Recover uploads that were interrupted mid-flight by a crash or exit
        c.execute("UPDATE uploads SET status='pending', error=NULL WHERE status='uploading'")
        c.commit()


# folders

def add_folder(local_path, channel_id=None, channel_title=None):
    with _lock:
        c = _get_conn()
        cur = c.execute(
            "INSERT OR IGNORE INTO folders (local_path, channel_id, channel_title) VALUES (?,?,?)",
            (local_path, channel_id, channel_title))
        c.commit()
        if cur.lastrowid:
            return cur.lastrowid
        return c.execute("SELECT id FROM folders WHERE local_path=?", (local_path,)).fetchone()["id"]


def update_folder_channel(folder_id, channel_id, channel_title):
    with _lock:
        c = _get_conn()
        c.execute("UPDATE folders SET channel_id=?, channel_title=? WHERE id=?",
                  (channel_id, channel_title, folder_id))
        c.commit()


def update_folder_recursive(folder_id, recursive: bool):
    with _lock:
        c = _get_conn()
        c.execute("UPDATE folders SET recursive=? WHERE id=?",
                  (1 if recursive else 0, folder_id))
        c.commit()


def remove_folder(folder_id):
    with _lock:
        c = _get_conn()
        c.execute("DELETE FROM uploads WHERE folder_id=?", (folder_id,))
        c.execute("DELETE FROM folders WHERE id=?", (folder_id,))
        c.commit()


def list_folders():
    with _lock:
        return _get_conn().execute("SELECT * FROM folders ORDER BY local_path").fetchall()


def get_folder_by_path(path):
    with _lock:
        return _get_conn().execute("SELECT * FROM folders WHERE local_path=?", (path,)).fetchone()


# uploads

def add_upload(folder_id, filepath):
    filename = os.path.basename(filepath)
    with _lock:
        c = _get_conn()
        cur = c.execute(
            "INSERT OR IGNORE INTO uploads (folder_id, filename, filepath) VALUES (?,?,?)",
            (folder_id, filename, filepath))
        c.commit()
        return cur.lastrowid if cur.lastrowid else None


def set_upload_status(upload_id, status, error=None, tg_message_id=None):
    with _lock:
        c = _get_conn()
        if status == "done":
            c.execute(
                "UPDATE uploads SET status=?, error=NULL, uploaded_at=datetime('now'), tg_message_id=? WHERE id=?",
                (status, tg_message_id, upload_id))
        else:
            c.execute("UPDATE uploads SET status=?, error=? WHERE id=?",
                      (status, error, upload_id))
        c.commit()


def get_upload(upload_id):
    with _lock:
        return _get_conn().execute("SELECT * FROM uploads WHERE id=?", (upload_id,)).fetchone()


def remove_upload(upload_id):
    with _lock:
        c = _get_conn()
        c.execute("DELETE FROM uploads WHERE id=?", (upload_id,))
        c.commit()


def clear_uploads(folder_id, only_done: bool = True):
    with _lock:
        c = _get_conn()
        if only_done:
            c.execute("DELETE FROM uploads WHERE folder_id=? AND status='done'", (folder_id,))
        else:
            c.execute("DELETE FROM uploads WHERE folder_id=? AND status!='uploading'", (folder_id,))
        c.commit()


def get_uploads_for_folder(folder_id):
    with _lock:
        return _get_conn().execute(
            "SELECT * FROM uploads WHERE folder_id=? ORDER BY filename COLLATE NOCASE ASC",
            (folder_id,)).fetchall()


def get_pending_uploads():
    with _lock:
        return _get_conn().execute(
            "SELECT u.*, f.local_path, f.channel_id "
            "FROM uploads u JOIN folders f ON f.id=u.folder_id "
            "WHERE u.status IN ('pending','error') AND f.channel_id IS NOT NULL "
            "ORDER BY u.id").fetchall()


def list_uploads(folder_id=None, limit=100):
    with _lock:
        c = _get_conn()
        if folder_id is not None:
            return c.execute(
                "SELECT * FROM uploads WHERE folder_id=? ORDER BY id DESC LIMIT ?",
                (folder_id, limit)).fetchall()
        return c.execute("SELECT * FROM uploads ORDER BY id DESC LIMIT ?", (limit,)).fetchall()