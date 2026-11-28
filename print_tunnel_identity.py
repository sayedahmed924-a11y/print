"""Persistent identities for Print Tunnel servers and Windows printer queues.

A queue UUID identifies the configured Windows queue, not necessarily the physical
USB device. Physical PnP identifiers are recorded when Windows exposes them.
"""
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager


def ensure_server_id(state_dir, legacy_id=None):
    os.makedirs(state_dir, exist_ok=True)
    path = os.path.join(state_dir, "server_id")
    if os.path.isfile(path):
        with open(path, "r", encoding="ascii") as stream:
            value = stream.read().strip()
        try:
            return str(uuid.UUID(value))
        except (ValueError, TypeError, AttributeError) as exc:
            raise RuntimeError("Print Tunnel server_id file is invalid; preserve it and repair it before starting.") from exc

    # Preserve the previous deterministic identity on first migration.\n    value = str(uuid.UUID(legacy_id)) if legacy_id else str(uuid.uuid4())
    temporary = path + ".tmp"
    with open(temporary, "x", encoding="ascii") as stream:
        stream.write(value + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(temporary, path)
    except OSError:
        try:
            os.remove(temporary)
        except OSError:
            pass
        if os.path.isfile(path):
            with open(path, "r", encoding="ascii") as stream:
                return str(uuid.UUID(stream.read().strip()))
        raise
    return value


class PrinterIdentityStore:
    def __init__(self, database_path):
        os.makedirs(os.path.dirname(database_path), exist_ok=True)
        self.database_path = database_path
        with self.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS printer_identities (
                queue_name TEXT PRIMARY KEY COLLATE NOCASE,
                printer_id TEXT NOT NULL UNIQUE,
                pnp_instance_id TEXT,
                first_seen REAL NOT NULL,
                last_seen REAL NOT NULL
            )""")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database_path, timeout=30)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def identify(self, queue_name, pnp_instance_id=None):
        if not isinstance(queue_name, str) or not queue_name.strip():
            raise ValueError("A Windows printer queue name is required")
        queue_name = queue_name.strip()
        pnp = str(pnp_instance_id).strip() if pnp_instance_id else None
        with self.connect() as db:
            row = db.execute(
                "SELECT printer_id, pnp_instance_id FROM printer_identities WHERE queue_name=?",
                (queue_name,)
            ).fetchone()
            if row:
                # Keep the queue identity stable. Record hardware identity as evidence,
                # but never silently transfer an existing queue UUID to another device.
                if pnp and pnp != row[1]:
                    db.execute(
                        "UPDATE printer_identities SET pnp_instance_id=?, last_seen=? WHERE queue_name=?",
                        (pnp, time.time(), queue_name)
                    )
                else:
                    db.execute(
                        "UPDATE printer_identities SET last_seen=unixepoch() WHERE queue_name=?",
                        (time.time(), queue_name)
                    )
                return {"printer_id": row[0], "pnp_instance_id": pnp or row[1], "identity_type": "windows_queue"}
            printer_id = str(uuid.uuid4())
            db.execute(
                "INSERT INTO printer_identities(queue_name, printer_id, pnp_instance_id, first_seen, last_seen) VALUES (?, ?, ?, ?, ?)",
                (queue_name, printer_id, pnp, time.time(), time.time())
            )
            return {"printer_id": printer_id, "pnp_instance_id": pnp, "identity_type": "windows_queue"}
