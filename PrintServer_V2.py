# -*- coding: utf-8 -*-
"""Print Tunnel V2.1 server with durable per-printer queue and retry."""
import ctypes, glob, os, queue, socket, subprocess, threading, time, uuid, json
import tkinter as tk
import zlib
from tkinter import scrolledtext
from ctypes import wintypes

UDP_PORT, TCP_BASE, MAX_PRINTERS = 9102, 9200, 100
CHUNK, MAX_JOB = 65536, 512 * 1024 * 1024
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "PrintTunnelCache")
spool = ctypes.WinDLL("winspool.drv", use_last_error=True)

class DOC_INFO_1(ctypes.Structure):
    _fields_ = [("pDocName", wintypes.LPWSTR), ("pOutputFile", wintypes.LPWSTR), ("pDatatype", wintypes.LPWSTR)]

spool.OpenPrinterW.argtypes=[wintypes.LPWSTR,ctypes.POINTER(wintypes.HANDLE),ctypes.c_void_p]
spool.OpenPrinterW.restype=wintypes.BOOL
spool.StartDocPrinterW.argtypes=[wintypes.HANDLE,wintypes.DWORD,ctypes.c_void_p]
spool.StartDocPrinterW.restype=wintypes.DWORD
spool.StartPagePrinter.argtypes=[wintypes.HANDLE]; spool.StartPagePrinter.restype=wintypes.BOOL
spool.WritePrinter.argtypes=[wintypes.HANDLE,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(wintypes.DWORD)]
spool.WritePrinter.restype=wintypes.BOOL
for fn in ("EndPagePrinter","EndDocPrinter","AbortPrinter","ClosePrinter"):
    getattr(spool,fn).argtypes=[wintypes.HANDLE]
    getattr(spool,fn).restype=wintypes.BOOL

def installed_printers():
    try:
        raw=subprocess.check_output(["powershell","-NoProfile","-Command",
            "Get-WmiObject Win32_Printer | Select-Object -ExpandProperty Name"],stderr=subprocess.STDOUT)
        return [x.strip() for x in raw.decode("utf-8","replace").splitlines() if x.strip()][:MAX_PRINTERS]
    except Exception: return []

def local_ip():
    s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1",9)); return s.getsockname()[0]
    except Exception: return "127.0.0.1"
    finally: s.close()

def spool_raw(printer,path):
    handle=wintypes.HANDLE()
    if not spool.OpenPrinterW(printer,ctypes.byref(handle),None):
        raise ctypes.WinError(ctypes.get_last_error())
    doc_started=page_started=False
    try:
        info=DOC_INFO_1(os.path.basename(path),None,"RAW")
        if not spool.StartDocPrinterW(handle,1,ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        doc_started=True
        if not spool.StartPagePrinter(handle): raise ctypes.WinError(ctypes.get_last_error())
        page_started=True
        with open(path,"rb") as f:
            while True:
                data=f.read(CHUNK)
                if not data: break
                buf=ctypes.create_string_buffer(data); written=wintypes.DWORD(0)
                if not spool.WritePrinter(handle,buf,len(data),ctypes.byref(written)):
                    raise ctypes.WinError(ctypes.get_last_error())
                if written.value != len(data): raise IOError("Partial spooler write")
        if not spool.EndPagePrinter(handle): raise ctypes.WinError(ctypes.get_last_error())
        page_started=False
        if not spool.EndDocPrinter(handle): raise ctypes.WinError(ctypes.get_last_error())
        doc_started=False
    finally:
        if page_started: spool.EndPagePrinter(handle)
        if doc_started: spool.AbortPrinter(handle)
        spool.ClosePrinter(handle)

class App:
    def __init__(self,root):
        self.root,self.stop=root,threading.Event()
        self.logs=queue.Queue(); os.makedirs(CACHE,exist_ok=True)
        root.title("Print Tunnel V2.1 - Server"); root.geometry("680x470")
        root.protocol("WM_DELETE_WINDOW",self.close)
        tk.Label(root,text="Print Tunnel V2.1 | LAN Server",font=("Arial",14,"bold")).pack(pady=8)
        self.view=scrolledtext.ScrolledText(root,state="disabled"); self.view.pack(fill="both",expand=True,padx=12,pady=12)
        self.printers=installed_printers(); self.routes={}
        used=set()
        for name in self.printers:
            slot=zlib.crc32(name.encode("utf-8")) % MAX_PRINTERS
            while slot in used: slot=(slot+1) % MAX_PRINTERS
            used.add(slot)
            port=TCP_BASE+slot; self.routes[port]=name
            threading.Thread(target=self.listen,args=(name,port),daemon=True).start()
            threading.Thread(target=self.retry,args=(name,port),daemon=True).start()
            self.log("Route %s -> TCP %d"%(name,port))
        if not self.printers: self.log("No installed printers detected.")
        threading.Thread(target=self.beacon,daemon=True).start()
        root.after(150,self.flush); self.log("V2.1 server started; V1 files unchanged.")

    def log(self,msg): self.logs.put("[%s] %s"%(time.strftime("%H:%M:%S"),msg))

    def flush(self):
        while not self.logs.empty():
            self.view.configure(state="normal"); self.view.insert("end",self.logs.get_nowait()+"\n")
            self.view.see("end"); self.view.configure(state="disabled")
        if not self.stop.is_set(): self.root.after(150,self.flush)

    def beacon(self):
        s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1)
        while not self.stop.is_set():
            try:
                msg={"protocol":2,"server":local_ip(),"printers":[{"name":n,"port":p} for p,n in self.routes.items()]}
                s.sendto(json.dumps(msg).encode("utf-8"),("255.255.255.255",UDP_PORT))
            except Exception as e: self.log("Beacon error: %s"%e)
            self.stop.wait(2)
        s.close()

    def listen(self,printer,port):
        while not self.stop.is_set():
            s=None
            try:
                s=socket.socket(socket.AF_INET,socket.SOCK_STREAM); s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                s.bind(("0.0.0.0",port)); s.listen(8); s.settimeout(1)
                self.log("Listening TCP %d for %s"%(port,printer))
                while not self.stop.is_set():
                    try: conn,addr=s.accept()
                    except socket.timeout: continue
                    threading.Thread(target=self.receive,args=(conn,addr,port),daemon=True).start()
            except Exception as e: self.log("Listener %d restarting: %s"%(port,e)); self.stop.wait(2)
            finally:
                if s: s.close()

    def receive(self,conn,addr,port):
        jid=uuid.uuid4().hex; part=os.path.join(CACHE,"p%d_%s.part"%(port,jid))
        final=os.path.join(CACHE,"p%d_%s.raw"%(port,jid)); size=0
        try:
            conn.settimeout(90)
            with conn,open(part,"wb") as f:
                while True:
                    data=conn.recv(CHUNK)
                    if not data: break
                    size+=len(data)
                    if size>MAX_JOB: raise ValueError("Job exceeds 512 MB limit")
                    f.write(data)
                f.flush(); os.fsync(f.fileno())
            if not size: raise ValueError("Empty job")
            os.rename(part,final)
            self.log("Queued %s bytes from %s"%(size,addr[0]))
        except Exception as e:
            self.log("Receive error from %s: %s"%(addr[0],e))
            try:
                if os.path.exists(part): os.remove(part)
            except OSError: pass

    def retry(self,printer,port):
        pattern=os.path.join(CACHE,"p%d_*.raw"%port)
        while not self.stop.is_set():
            jobs=sorted(glob.glob(pattern),key=os.path.getmtime)
            if not jobs: self.stop.wait(2); continue
            for path in jobs:
                if self.stop.is_set(): break
                try:
                    self.log("Submitting %s to %s"%(os.path.basename(path),printer))
                    spool_raw(printer,path); os.remove(path)
                    self.log("Accepted by Windows spooler: %s"%os.path.basename(path))
                except Exception as e:
                    self.log("Retry pending for %s: %s"%(os.path.basename(path),e))
                    self.stop.wait(15); break
            self.stop.wait(1)

    def close(self):
        self.stop.set(); self.root.destroy()

if __name__=="__main__":
    root=tk.Tk(); app=App(root); root.mainloop()
