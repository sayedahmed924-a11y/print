# -*- coding: utf-8 -*-
"""Print Tunnel V2 server: LAN discovery + one RAW TCP endpoint per Windows printer."""
import ctypes, json, os, queue, socket, socketserver, threading, time, uuid
try:
    import win32print
except ImportError:
    win32print = None

APP_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(APP_DIR, "PrintTunnelQueue")
DISCOVERY_PORT, FIRST_PRINTER_PORT, MAX_PRINTERS = 9102, 9200, 40
MAX_JOB_BYTES = 512 * 1024 * 1024
MAX_SIMULTANEOUS_CLIENTS = 64
STOP = threading.Event()
JOBS = queue.Queue()
CLIENT_SLOTS = threading.BoundedSemaphore(MAX_SIMULTANEOUS_CLIENTS)
ACTIVE_CLIENTS = set()
ACTIVE_LOCK = threading.Lock()

def log(message):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), message)
    print(line, flush=True)
    try:
        with open(os.path.join(APP_DIR, "PrintTunnelServer.log"), "a", encoding="utf-8") as f: f.write(line + "\n")
    except Exception: pass

def enumerate_printers():
    if win32print is None: raise RuntimeError("Install pywin32: pip install pywin32")
    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    found = []
    for item in win32print.EnumPrinters(flags):
        name = item[2]
        try:
            h = win32print.OpenPrinter(name)
            try:
                info = win32print.GetPrinter(h, 2)
                found.append({"name": name, "driver": info.get("pDriverName") or ""})
            finally: win32print.ClosePrinter(h)
        except Exception: found.append({"name": name, "driver": ""})
    return found[:MAX_PRINTERS]

def submit_raw(printer_name, path):
    h = win32print.OpenPrinter(printer_name)
    try:
        job = win32print.StartDocPrinter(h, 1, ("Print Tunnel job", None, "RAW"))
        try:
            win32print.StartPagePrinter(h)
            with open(path, "rb") as src:
                while True:
                    chunk = src.read(262144)
                    if not chunk: break
                    win32print.WritePrinter(h, chunk)
            win32print.EndPagePrinter(h)
        except Exception:
            try: win32print.AbortPrinter(h)
            except Exception: pass
            raise
        finally: win32print.EndDocPrinter(h)
        return job
    finally: win32print.ClosePrinter(h)

class RawJobHandler(socketserver.BaseRequestHandler):
    def handle(self):
        remote_ip = self.client_address[0]
        if not CLIENT_SLOTS.acquire(False):
            log("Rejected connection from %s: server reached its %d simultaneous-connection limit" %
                (remote_ip, MAX_SIMULTANEOUS_CLIENTS))
            return
        with ACTIVE_LOCK:
            ACTIVE_CLIENTS.add(remote_ip)
            active_count = len(ACTIVE_CLIENTS)
        printer = self.server.printer_name
        job_id = uuid.uuid4().hex
        partial = os.path.join(CACHE_DIR, job_id + ".part")
        ready = os.path.join(CACHE_DIR, job_id + ".job")
        total = 0
        try:
            self.request.settimeout(120)
            with open(partial, "wb") as target:
                while not STOP.is_set():
                    data = self.request.recv(262144)
                    if not data: break
                    total += len(data)
                    if total > MAX_JOB_BYTES: raise ValueError("Job exceeds 512 MB")
                    target.write(data)
                target.flush()
                os.fsync(target.fileno())
            if total == 0:
                try: os.remove(partial)
                except OSError: pass
                return
            meta = {"printer": printer, "file": ready, "bytes": total,
                    "created": time.time(), "client_ip": remote_ip}
            tmp = ready + ".json.tmp"
            with open(tmp, "w", encoding="utf-8") as f: json.dump(meta, f)
            os.replace(partial, ready)
            os.replace(tmp, ready + ".json")
            JOBS.put(meta)
            log("Accepted job from %s for [%s], %d bytes; active client IPs=%d; job=%s" %
                (remote_ip, printer, total, active_count, job_id))
        except Exception as exc:
            log("Receive failed from %s for [%s]: %s" % (remote_ip, printer, exc))
            try: os.remove(partial)
            except OSError: pass
        finally:
            with ACTIVE_LOCK:
                ACTIVE_CLIENTS.discard(remote_ip)
            CLIENT_SLOTS.release()

class ThreadedRawServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True

def recover_jobs():
    os.makedirs(CACHE_DIR, exist_ok=True)
    for name in os.listdir(CACHE_DIR):
        if name.endswith(".job.json"):
            try:
                with open(os.path.join(CACHE_DIR, name), "r", encoding="utf-8") as f: item = json.load(f)
                if os.path.isfile(item.get("file", "")): JOBS.put(item)
            except Exception as exc: log("Queue recovery error: %s" % exc)

def job_worker():
    while not STOP.is_set():
        try: item = JOBS.get(timeout=1)
        except queue.Empty: continue
        try:
            submit_raw(item["printer"], item["file"])
            os.remove(item["file"])
            os.remove(item["file"] + ".json")
            log("Submitted to Windows Spooler: [%s]" % item["printer"])
        except Exception as exc:
            log("Submission failed; retained for retry [%s]: %s" % (item["printer"], exc))
            STOP.wait(5)
            JOBS.put(item)
        finally: JOBS.task_done()

def discovery_loop(printer_map):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    while not STOP.is_set():
        try:
            payload = {"service": "PRINT_TUNNEL_V2", "host": socket.gethostname(),
                       "printers": printer_map, "active_clients": len(ACTIVE_CLIENTS), "max_simultaneous_jobs": MAX_SIMULTANEOUS_CLIENTS, "time": int(time.time())}
            sock.sendto(json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                        ("255.255.255.255", DISCOVERY_PORT))
        except Exception as exc: log("Discovery error: %s" % exc)
        STOP.wait(2)
    sock.close()

def run_tray():
    try:
        import pystray
        from PIL import Image, ImageDraw
        image = Image.new("RGB", (64, 64), "white")
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((8, 8, 56, 56), radius=9, fill="#155eef")
        draw.text((23, 21), "P", fill="white")
        icon = pystray.Icon("PrintTunnelServer", image, "Print Tunnel Server",
            menu=pystray.Menu(pystray.MenuItem("Exit", lambda icon, item: (STOP.set(), icon.stop()))))
        icon.run()
    except ImportError:
        log("Install pystray and pillow for tray mode; running in console.")
        while not STOP.wait(1): pass

def main():
    if os.name != "nt" or win32print is None: raise SystemExit("Windows + pywin32 required.")
    os.makedirs(CACHE_DIR, exist_ok=True)
    try: ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    except Exception: pass
    printers = enumerate_printers()
    if not printers: raise SystemExit("No Windows printers detected.")
    servers, mapping = [], []
    for index, printer in enumerate(printers):
        port = FIRST_PRINTER_PORT + index
        srv = ThreadedRawServer(("0.0.0.0", port), RawJobHandler)
        srv.printer_name = printer["name"]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        mapping.append({"name": printer["name"], "driver": printer["driver"], "port": port})
        log("Listening for [%s] on TCP %d" % (printer["name"], port))
    recover_jobs()
    threading.Thread(target=job_worker, daemon=True).start()
    threading.Thread(target=discovery_loop, args=(mapping,), daemon=True).start()
    log("V2 server running; multi-client mode enabled (up to %d simultaneous incoming print connections)." % MAX_SIMULTANEOUS_CLIENTS)
    try: run_tray()
    finally:
        STOP.set()
        for srv in servers: srv.shutdown(); srv.server_close()
        try: ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        except Exception: pass

if __name__ == "__main__": main()
