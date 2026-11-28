"""Per-client certificate enrollment, revocation, printer ACLs and audit trail."""
import hashlib
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager


class ClientAuthStore:
    def __init__(self, database_path):
        parent = os.path.dirname(database_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.database_path = database_path
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS clients (
                    client_id TEXT PRIMARY KEY,
                    cert_sha256 TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    revoked_at REAL
                );
                CREATE TABLE IF NOT EXISTS client_printers (
                    client_id TEXT NOT NULL REFERENCES clients(client_id),
                    printer_id TEXT NOT NULL,
                    PRIMARY KEY(client_id, printer_id)
                );
                CREATE TABLE IF NOT EXISTS print_audit (
                    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at REAL NOT NULL,
                    client_id TEXT,
                    printer_id TEXT,
                    job_id TEXT,
                    action TEXT NOT NULL,
                    detail TEXT
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database_path, timeout=30)
        db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def fingerprint(certificate_der):
        if not certificate_der:
            raise ValueError("A verified client certificate is required")
        return hashlib.sha256(certificate_der).hexdigest()

    def enroll(self, client_id, fingerprint, display_name, printer_ids):
        client_id = str(uuid.UUID(str(client_id)))
        if not isinstance(fingerprint, str) or len(fingerprint) != 64:
            raise ValueError("Invalid certificate fingerprint")
        if not display_name.strip():
            raise ValueError("Client display name is required")
        ids = sorted({str(uuid.UUID(str(item))) for item in printer_ids})
        if not ids:
            raise ValueError("At least one allowed printer_id is required")
        now = time.time()
        with self.connect() as db:
            db.execute(
                "INSERT INTO clients(client_id,cert_sha256,display_name,enabled,created_at) VALUES(?,?,?,?,?)",
                (client_id, fingerprint.lower(), display_name.strip(), 1, now)
            )
            db.executemany(
                "INSERT INTO client_printers(client_id,printer_id) VALUES(?,?)",
                [(client_id, item) for item in ids]
            )
        return client_id

    def authorize(self, certificate_der, printer_id, job_id=None, audit=True):
        fingerprint = self.fingerprint(certificate_der)
        try:
            printer_id = str(uuid.UUID(str(printer_id)))
        except (ValueError, TypeError, AttributeError):
            if audit:
                self.record(None, None, job_id, "DENIED", "Invalid or missing printer_id")
            return None
        with self.connect() as db:
            row = db.execute(
                "SELECT c.client_id FROM clients c JOIN client_printers p ON p.client_id=c.client_id "
                "WHERE c.cert_sha256=? AND c.enabled=1 AND p.printer_id=?",
                (fingerprint, printer_id)
            ).fetchone()
        client_id = row[0] if row else None
        if audit:
            self.record(client_id, printer_id, job_id, "ALLOWED" if client_id else "DENIED",
                        "Certificate and printer permission verified" if client_id else "Unknown, revoked, or unauthorized client")
        return client_id

    def record(self, client_id, printer_id, job_id, action, detail=None):
        with self.connect() as db:
            db.execute(
                "INSERT INTO print_audit(at,client_id,printer_id,job_id,action,detail) VALUES(?,?,?,?,?,?)",
                (time.time(), client_id, printer_id, job_id, action, detail)
            )

    def revoke(self, client_id):
        with self.connect() as db:
            cursor = db.execute(
                "UPDATE clients SET enabled=0, revoked_at=? WHERE client_id=? AND enabled=1",
                (time.time(), str(uuid.UUID(str(client_id))))
            )
            return cursor.rowcount == 1

    def grant(self, client_id, printer_id):
        with self.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO client_printers(client_id,printer_id) VALUES(?,?)",
                (str(uuid.UUID(str(client_id))), str(uuid.UUID(str(printer_id))))
            )

    def revoke_printer(self, client_id, printer_id):
        with self.connect() as db:
            cursor = db.execute(
                "DELETE FROM client_printers WHERE client_id=? AND printer_id=?",
                (str(uuid.UUID(str(client_id))), str(uuid.UUID(str(printer_id))))
            )
            return cursor.rowcount == 1


def create_client_certificate(client_id, display_name, ca_cert_path, ca_key_path,
                              cert_path, key_path):
    """Create a client-auth certificate signed by this server's private CA key."""
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    client_uuid = str(uuid.UUID(str(client_id)))
    with open(ca_cert_path, "rb") as stream:
        ca_cert = x509.load_pem_x509_certificate(stream.read())
    with open(ca_key_path, "rb") as stream:
        ca_key = serialization.load_pem_private_key(stream.read(), password=None)
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, client_uuid),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, display_name[:64])
    ])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(subject).issuer_name(ca_cert.subject)
        .public_key(private_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
        .add_extension(x509.KeyUsage(
            digital_signature=True, content_commitment=False, key_encipherment=True,
            data_encipherment=False, key_agreement=False, key_cert_sign=False,
            crl_sign=False, encipher_only=None, decipher_only=None
        ), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    os.makedirs(os.path.dirname(cert_path), exist_ok=True)
    os.makedirs(os.path.dirname(key_path), exist_ok=True)
    with open(key_path, "wb") as stream:
        stream.write(private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()
        ))
    with open(cert_path, "wb") as stream:
        stream.write(cert.public_bytes(serialization.Encoding.PEM))
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    der = cert.public_bytes(serialization.Encoding.DER)
    return der, ClientAuthStore.fingerprint(der)
