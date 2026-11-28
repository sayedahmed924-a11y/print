"""Local RAW-port bridge: Windows spooler -> durable TLS job transport."""
import hashlib
import json
import os
import queue
import socket
import ssl
import threading
import time
import msvcrt
import uuid

from print_tunnel_protocol import calculate_hmac, receive_ack, send_frame

ROOT = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "PrintTunnel")
CONFIG_DIR = os.path.join(ROOT, "client_configs")
SPOOL_DIR = os.path.join(ROOT, "client_jobs")
TOKEN_PATH = os.path.join(ROOT, "client.token")
MAX_JOB_BYTES = 1024 * 1024 * 1024


def load_token(config):
    token_path = config.get("token_file") or TOKEN_PATH
    with open(token_path, "r", encoding="utf-8") as stream:
        token = stream.read().strip()
    if len(token) < 32:
        raise RuntimeError("Copy the server.token from the print server to client.token first.")
    return token


class ClientBridge:
    def __init__(self, config, config_path=None):
        self.config = config
        self.config_path = config_path
        self.jobs = queue.Queue()
        os.makedirs(SPOOL_DIR, exist_ok=True)
        self.token = load_token(config)
        self.spool_dir = os.path.join(SPOOL_DIR, str(config.get("server_id", "legacy")), str(config["remote_port"]))
        os.makedirs(self.spool_dir, exist_ok=True)
        self.context = ssl.create_default_context(cafile=config["ca_file"])
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        client_cert = config.get("client_cert_file")
        client_key = config.get("client_key_file")
        if client_cert and client_key and os.path.isfile(client_cert) and os.path.isfile(client_key):
            self.context.load_cert_chain(certfile=client_cert, keyfile=client_key)
        self.worker = threading.Thread(target=self.send_worker, daemon=True)
        self.worker.start()
        for name in os.listdir(self.spool_dir):
            if name.endswith(".job") and os.path.isfile(os.path.join(self.spool_dir, name + ".json")):
                self.jobs.put(os.path.join(self.spool_dir, name))
            elif name.endswith(".job"):
                # An interrupted capture has no complete metadata and is not safe to send.
                print(f"Skipped incomplete local spool file: {name}")
        threading.Thread(target=self.listen, daemon=True).start()

    def listen(self):
        """Keep the Windows loopback RAW port alive if bind/listen is interrupted."""
        while True:
            listener = None
            try:
                listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind(("127.0.0.1", int(self.config["local_port"])))
                listener.listen(32)
                listener.settimeout(2.0)
                print(
                    f"Print Tunnel bridge listening on 127.0.0.1:{self.config['local_port']} "
                    f"for {self.config.get('server_id')}:{self.config['remote_port']}"
                )
                while True:
                    try:
                        conn, _ = listener.accept()
                    except socket.timeout:
                        continue
                    threading.Thread(target=self.capture, args=(conn,), daemon=True).start()
            except OSError as exc:
                print(f"Local printer bridge listener restarting: {exc}")
                time.sleep(3)
            finally:
                if listener is not None:
                    try:
                        listener.close()
                    except OSError:
                        pass

    def capture(self, conn):
        job_id = str(uuid.uuid4())
        path = os.path.join(self.spool_dir, job_id + ".job")
        total = 0
        digest = hashlib.sha256()
        try:
            with conn, open(path, "wb") as stream:
                conn.settimeout(120)
                while True:
                    data = conn.recv(65536)
                    if not data:
                        break
                    total += len(data)
                    if total > MAX_JOB_BYTES:
                        raise ValueError("Job exceeds 1 GB")
                    stream.write(data)
                    digest.update(data)
                stream.flush()
                os.fsync(stream.fileno())
            if total:
                meta_path = path + ".json"
                with open(meta_path, "w", encoding="utf-8") as stream:
                    json.dump({
                        "job_id": job_id, "length": total, "sha256": digest.hexdigest(),
                        "printer_port": int(self.config["remote_port"]),
                        "printer_id": self.config["printer_id"]
                    }, stream)
                self.jobs.put(path)
            else:
                os.remove(path)
        except Exception:
            for candidate in (path, path + ".json"):
                try:
                    os.remove(candidate)
                except OSError:
                    pass

    def send_worker(self):
        while True:
            path = self.jobs.get()
            try:
                self.send_one(path)
            except Exception:
                # Preserve the job for retry; do not silently discard user data.
                time.sleep(5)
                self.jobs.put(path)
            finally:
                self.jobs.task_done()

    def send_one(self, path):
        if self.config_path and os.path.isfile(self.config_path):
            with open(self.config_path, "r", encoding="utf-8") as stream:
                latest_config = json.load(stream)
            if (latest_config.get("server_id") != self.config.get("server_id") or
                    int(latest_config.get("remote_port", -1)) != int(self.config["remote_port"])):
                raise ValueError("Refusing bridge endpoint update with a different server/printer identity")
            self.config = latest_config
        meta_path = path + ".json"
        with open(meta_path, "r", encoding="utf-8") as stream:
            meta = json.load(stream)
        job_id = meta["job_id"]
        signature = calculate_hmac(
            self.token, job_id, meta["printer_port"], meta["length"], meta["sha256"],
            meta["printer_id"]
        )
        header = dict(meta, hmac=signature)
        raw = socket.create_connection(
            (self.config["server_ip"], int(self.config["remote_port"])), timeout=30
        )
        with raw:
            raw.settimeout(120)
            with self.context.wrap_socket(raw, server_hostname=self.config.get("server_hostname") or self.config["server_ip"]) as secure:
                with open(path, "rb") as stream:
                    send_frame(secure, header, stream, meta["length"])
                ack = receive_ack(secure)
                if ack.get("job_id") != job_id or ack.get("status") not in (
                    "RECEIVED", "PRINTING", "SUBMITTED_TO_WINDOWS", "NEEDS_REVIEW"
                ):
                    raise RuntimeError("Server returned an invalid job acknowledgement")
        # RECEIVED is a durable server-side acceptance, not a claim of physical printing.
        os.remove(path)
        os.remove(meta_path)


def main():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    os.makedirs(ROOT, exist_ok=True)
    lock_file = open(os.path.join(ROOT, "client_proxy.lock"), "a+b")
    try:
        msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return
    started = set()
    bridges = []
    while True:
        for name in os.listdir(CONFIG_DIR):
            if not name.endswith(".json") or name in started:
                continue
            try:
                with open(os.path.join(CONFIG_DIR, name), "r", encoding="utf-8") as stream:
                    config = json.load(stream)
                bridges.append(ClientBridge(config, os.path.join(CONFIG_DIR, name)))
                started.add(name)
            except Exception as exc:
                print(f"Cannot start local bridge for {name}: {exc}")
        time.sleep(5)


if __name__ == "__main__":
    main()
