"""
Capa de acceso a datos — SQLite.
Tablas: users, login_events, barix_sessions
"""

import contextlib
import sqlite3

from werkzeug.security import check_password_hash, generate_password_hash

DB_PATH = "barix_server.db"


@contextlib.contextmanager
def _db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with _db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                username     TEXT    UNIQUE NOT NULL,
                password_hash TEXT   NOT NULL,
                role         TEXT    NOT NULL DEFAULT 'viewer',
                created_at   TEXT    DEFAULT (datetime('now', 'localtime')),
                last_login   TEXT
            );

            CREATE TABLE IF NOT EXISTS login_events (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                username     TEXT,
                ip_address   TEXT,
                success      INTEGER,
                timestamp    TEXT DEFAULT (datetime('now', 'localtime'))
            );

            CREATE TABLE IF NOT EXISTS barix_sessions (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                remote_ip       TEXT,
                remote_port     INTEGER,
                connected_at    TEXT DEFAULT (datetime('now', 'localtime')),
                disconnected_at TEXT,
                bytes_received  INTEGER DEFAULT 0,
                wav_file        TEXT
            );
        """)

        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count == 0:
            default_password = "admin123"
            conn.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                ("admin", generate_password_hash(default_password), "admin"),
            )
            print("\n" + "=" * 50)
            print("  USUARIO ADMIN CREADO")
            print(f"  Usuario   : admin")
            print(f"  Contraseña: {default_password}")
            print("  *** CAMBIALA INMEDIATAMENTE ***")
            print("=" * 50 + "\n")


# ── Autenticación ──────────────────────────────────────

def authenticate_user(username: str, password: str) -> dict | None:
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
    if row and check_password_hash(row["password_hash"], password):
        return dict(row)
    return None


def update_last_login(username: str):
    with _db() as conn:
        conn.execute(
            "UPDATE users SET last_login = datetime('now','localtime') WHERE username = ?",
            (username,),
        )


# ── Login events ───────────────────────────────────────

def log_login_event(username: str, ip_address: str, success: bool):
    with _db() as conn:
        conn.execute(
            "INSERT INTO login_events (username, ip_address, success) VALUES (?, ?, ?)",
            (username, ip_address, int(success)),
        )


def get_login_events(limit: int = 30) -> list[dict]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM login_events ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


# ── Barix sessions ─────────────────────────────────────

def start_barix_session(remote_ip: str, remote_port: int) -> int:
    with _db() as conn:
        cur = conn.execute(
            "INSERT INTO barix_sessions (remote_ip, remote_port) VALUES (?, ?)",
            (remote_ip, remote_port),
        )
        return cur.lastrowid


def end_barix_session(session_id: int, bytes_received: int, wav_file: str | None = None):
    with _db() as conn:
        conn.execute(
            """UPDATE barix_sessions
               SET disconnected_at = datetime('now','localtime'),
                   bytes_received  = ?,
                   wav_file        = ?
               WHERE id = ?""",
            (bytes_received, wav_file, session_id),
        )


def get_barix_sessions(limit: int = 20) -> list[dict]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM barix_sessions ORDER BY connected_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


# ── Gestión de usuarios (admin) ────────────────────────

def get_users() -> list[dict]:
    with _db() as conn:
        rows = conn.execute(
            "SELECT id, username, role, created_at, last_login FROM users ORDER BY id"
        ).fetchall()
    return [dict(r) for r in rows]


def create_user(username: str, password: str, role: str = "viewer") -> bool:
    try:
        with _db() as conn:
            conn.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                (username, generate_password_hash(password), role),
            )
        return True
    except sqlite3.IntegrityError:
        return False


def delete_user(user_id: int):
    with _db() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


def change_password(username: str, new_password: str):
    with _db() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE username = ?",
            (generate_password_hash(new_password), username),
        )
