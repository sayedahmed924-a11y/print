"""Authenticated, TLS-protected, idempotent Print Tunnel job transport."""
import hashlib
import hmac
import json
import os
import secrets
import socket
import sqlite3
import struct
import tempfile
from contextlib import contextmanager
import time
import uuid

MAX_HEADER = 16 * 1024
MAX_JOB_BYTES = 1024 * 1024 * 1024


def recv_exact(sock, size):
    chunks = []
    remaining = size
    while remaining:
        part = sock.recv(min(65536, remaining))
        if not part:
            raise ConnectionError("Peer closed the connection before the frame was complete")
        chunks.append(part)
        remaining -= len(part)
    return b"".join(chunks)


def send_frame(sock, metadata, stream, length):
    header = json.dumps(metadata, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(header) > MAX_HEADER:
        raise ValueError("Frame header too large")
    sock.sendall(struct.pack("!I", len(header)) + header)
    remaining = length
    while remaining:
        chunk = stream.read(min(65536, remaining))
        if not chunk:
            raise IOError("Local job file ended unexpectedly")
        sock.sendall(chunk)
        remaining -= len(chunk)


def read_frame_header(sock):
    size = struct.unpack("!I", recv_exact(sock, 4))[0]
    if not 1 <= size <= MAX_HEADER:
        raise ValueError("Invalid frame header length")
    data = json.loads(recv_exact(sock, size).decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid frame metadata")
    return data


def calculate_hmac(token, job_id, printer_port, length, digest, printer_id=""):
    message = f"{job_id}\n{printer_port}\n{printer_id}\n{length}\n{digest}".encode("utf-8")
    return hmac.new(token.encode("utf-8"), message, hashlib.sha256).hexdigest()


def ensure_token(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        value = secrets.token_urlsafe(32)
        with open(path, "x", encoding="utf-8") as stream:
            stream.write(value)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    with open(path, "r", encoding="utf-8") as stream:
        token = stream.read().strip()
    if len(token) < 32:
        raise RuntimeError("Print Tunnel token file is invalid; it must contain at least 32 characters.")
    return token


class JobLedger:
    """SQLite-backed deduplication ledger. A job ID is accepted only once."""
    def __init__(self, database_path):
        os.makedirs(os.path.dirname(database_path), exist_ok=True)
        self.database_path = database_path
        self.lock = __import__("threading").RLock()
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                printer_port INTEGER NOT NULL,
                printer_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                byte_length INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                error TEXT
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, created_at)")

    @contextmanager
    def connect(self):
        """Yield a SQLite connection and always close its file handle (important on Windows)."""
        db = sqlite3.connect(self.database_path, timeout=30)
        try:
            db.execute("PRAGMA synchronous=FULL")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def get(self, job_id):
        with self.lock, self.connect() as db:
            row = db.execute("SELECT job_id, status, sha256 FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if not row:
            return None
        return {"job_id": row[0], "status": row[1], "sha256": row[2]}

    def accept(self, job_id, printer_port, printer_name, path, length, digest):
        now = time.time()
        with self.lock, self.connect() as db:
            existing = db.execute("SELECT status, sha256, printer_port FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if existing:
                if existing[2] != printer_port:
                    raise ValueError("Job ID collision: printer target differs from the previously accepted job")
                if not hmac.compare_digest(existing[1], digest):
                    raise ValueError("Job ID collision: digest does not match the previously accepted job")
                return {"job_id": job_id, "status": existing[0], "duplicate": True}
            db.execute(
                "INSERT INTO jobs VALUES (?, ?, ?, ?, ?, ?, 'RECEIVED', ?, ?, NULL)",
                (job_id, printer_port, printer_name, path, length, digest, now, now)
            )
        return {"job_id": job_id, "status": "RECEIVED", "duplicate": False}

    def update(self, job_id, status, error=None):
        with self.lock, self.connect() as db:
            db.execute(
                "UPDATE jobs SET status=?, error=?, updated_at=? WHERE job_id=?",
                (status, error, time.time(), job_id)
            )

    def pending(self):
        with self.lock, self.connect() as db:
            return db.execute(
                "SELECT job_id, printer_port, printer_name, file_path, status FROM jobs "
                "WHERE status IN ('RECEIVED','RETRYABLE') ORDER BY created_at"
            ).fetchall()

    def mark_interrupted(self):
        # Never silently replay a job that may already have reached the physical printer.
        with self.lock, self.connect() as db:
            db.execute(
                "UPDATE jobs SET status='NEEDS_REVIEW', error='Server stopped while job was being submitted; check printer before retrying', updated_at=? WHERE status='PRINTING'",
                (time.time(),)
            )


def receive_job(sock, token, ledger, cache_dir, printer, auth_store=None, client_certificate=None):
    metadata = read_frame_header(sock)
    job_id = metadata.get("job_id")
    length = metadata.get("length")
    digest_expected = metadata.get("sha256")
    signature = metadata.get("hmac")
    port = metadata.get("printer_port")
    printer_id = metadata.get("printer_id")
    if not isinstance(job_id, str) or len(job_id) > 64:
        raise ValueError("Invalid job ID")
    try:
        uuid.UUID(job_id)
    except ValueError as exc:
        raise ValueError("Job ID must be a UUID") from exc
    if port != printer["port"]:
        raise ValueError("Job targets a different printer port")
    if not isinstance(printer_id, str) or printer_id != printer.get("printer_id"):
        raise PermissionError("Job targets an unknown or mismatched printer identity")
    if not isinstance(length, int) or not 1 <= length <= MAX_JOB_BYTES:
        raise ValueError("Invalid job size")
    if not isinstance(digest_expected, str) or len(digest_expected) != 64:
        raise ValueError("Invalid SHA-256 digest")
    expected_hmac = calculate_hmac(token, job_id, port, length, digest_expected, printer_id)
    if not isinstance(signature, str) or not hmac.compare_digest(signature, expected_hmac):
        raise PermissionError("Invalid client authentication token")
    if auth_store is not None or client_certificate:
        if auth_store is None or not client_certificate:
            raise PermissionError("A verified client certificate is required")
        client_id = auth_store.authorize(client_certificate, printer_id, job_id)
        if not client_id:
            raise PermissionError("Client certificate is not enrolled, has been revoked, or lacks printer permission")
    # If both are absent, the server explicitly selected zero-touch LAN mode.
    # The HMAC above still binds the job to this server's installation token.

    os.makedirs(cache_dir, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=f"{port}_{job_id}_", suffix=".part", dir=cache_dir)
    digest = hashlib.sha256()
    remaining = length
    final_path = None
    try:
        with os.fdopen(fd, "wb") as stream:
            while remaining:
                chunk = recv_exact(sock, min(65536, remaining))
                stream.write(chunk)
                digest.update(chunk)
                remaining -= len(chunk)
            stream.flush()
            os.fsync(stream.fileno())
        actual = digest.hexdigest()
        if not hmac.compare_digest(actual, digest_expected):
            raise ValueError("Print job SHA-256 verification failed")
        # Keep each incoming attempt in a unique file. A duplicate UUID must never
        # overwrite or delete the original queued file.
        final_path = temp_path[:-5] + ".raw"
        os.replace(temp_path, final_path)
        result = ledger.accept(job_id, port, printer["name"], final_path, length, actual)
        if result["duplicate"]:
            try:
                os.remove(final_path)
            except OSError:
                pass
        return result
    except Exception:
        for candidate in (temp_path, final_path):
            if candidate:
                try:
                    os.remove(candidate)
                except OSError:
                    pass
        raise


def send_ack(sock, result):
    data = json.dumps(result, separators=(",", ":")).encode("utf-8")
    sock.sendall(struct.pack("!I", len(data)) + data)


def receive_ack(sock):
    size = struct.unpack("!I", recv_exact(sock, 4))[0]
    if not 1 <= size <= MAX_HEADER:
        raise ValueError("Invalid acknowledgement")
    ack = json.loads(recv_exact(sock, size).decode("utf-8"))
    if not isinstance(ack, dict) or not ack.get("job_id"):
        raise ValueError("Invalid acknowledgement payload")
    return ack
