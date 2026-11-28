# -*- coding: utf-8 -*-
"""Print Tunnel V2.2 - SQLite job dashboard and cautious recovery."""
import ctypes, glob, json, os, queue, socket, sqlite3, subprocess, threading, time, uuid, zlib, sys
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
from ctypes import wintypes
from PrintTunnel_Tray import TrayController

UDP_PORT, HEALTH_PORT, TCP_BASE, MAX_PRINTERS = 9102, 9199, 9200, 100
CHUNK, MAX_JOB = 65536, 512 * 1024 * 1024
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT_DIR, "PrintTunnelCache")
DB_PATH = os.path.join(ROOT_DIR, "PrintTunnelJobs.sqlite3")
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
    except Exception:
        return []

def installed_printer_details():
    try:
        raw=subprocess.check_output(["powershell","-NoProfile","-Command",
            "Get-WmiObject Win32_Printer | Select-Object Name,DriverName | ConvertTo-Json -Compress"],
            stderr=subprocess.STDOUT)
        data=json.loads(raw.decode("utf-8","replace"))
        if isinstance(data,dict): data=[data]
        return {str(x.get("Name")):str(x.get("DriverName") or "") for x in data if x.get("Name")}
    except Exception:
        return {}

def local_ip():
    s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1",9)); return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()

def spool_raw(printer,path,job_id):
    handle=wintypes.HANDLE()
    if not spool.OpenPrinterW(printer,ctypes.byref(handle),None):
        raise ctypes.WinError(ctypes.get_last_error())
    doc_started=page_started=False
    try:
        info=DOC_INFO_1("PrintTunnel-"+job_id,None,"RAW")
        if not spool.StartDocPrinterW(handle,1,ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        doc_started=True
        if not spool.StartPagePrinter(handle):
            raise ctypes.WinError(ctypes.get_last_error())
        page_started=True
        with open(path,"rb") as f:
            while True:
                data=f.read(CHUNK)
                if not data: break
                buf=ctypes.create_string_buffer(data); written=wintypes.DWORD(0)
                if not spool.WritePrinter(handle,buf,len(data),ctypes.byref(written)):
                    raise ctypes.WinError(ctypes.get_last_error())
                if written.value != len(data):
                    raise IOError("Partial write to Windows spooler")
        if not spool.EndPagePrinter(handle):
            raise ctypes.WinError(ctypes.get_last_error())
        page_started=False
        if not spool.EndDocPrinter(handle):
            raise ctypes.WinError(ctypes.get_last_error())
        doc_started=False
    finally:
        if page_started: spool.EndPagePrinter(handle)
        if doc_started: spool.AbortPrinter(handle)
        spool.ClosePrinter(handle)

class JobStore:
    def __init__(self):
        self.lock=threading.RLock()
        self.db=sqlite3.connect(DB_PATH,check_same_thread=False,timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS jobs(
            id TEXT PRIMARY KEY, received_at TEXT NOT NULL, client_ip TEXT NOT NULL,
            device_name TEXT NOT NULL, printer TEXT NOT NULL, port INTEGER NOT NULL,
            bytes INTEGER NOT NULL, file_path TEXT NOT NULL, status TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, last_error TEXT NOT NULL DEFAULT '')""")
        self.db.execute("UPDATE jobs SET status='uncertain',last_error='Server restarted while job was being submitted; check printer before retry.' WHERE status='printing'")
        self.db.commit()

    def run(self,sql,args=()):
        with self.lock:
            cur=self.db.execute(sql,args); self.db.commit(); return cur

    def add(self,jid,ip,device,printer,port,size,path):
        now=time.strftime("%Y-%m-%d %H:%M:%S")
        self.run("INSERT INTO jobs(id,received_at,client_ip,device_name,printer,port,bytes,file_path,status,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (jid,now,ip,device,printer,port,size,path,"pending",now))

    def rows(self):
        with self.lock:
            return self.db.execute("SELECT id,received_at,client_ip,device_name,printer,bytes,status,attempts,last_error,file_path FROM jobs ORDER BY received_at DESC LIMIT 1000").fetchall()

    def update(self,jid,status,error=""):
        self.run("UPDATE jobs SET status=?,last_error=?,updated_at=? WHERE id=?",
                 (status,error,time.strftime("%Y-%m-%d %H:%M:%S"),jid))

    def attempt(self,jid):
        self.run("UPDATE jobs SET attempts=attempts+1,updated_at=? WHERE id=?",
                 (time.strftime("%Y-%m-%d %H:%M:%S"),jid))

    def claim(self,jid):
        with self.lock:
            cur=self.db.execute("UPDATE jobs SET status='printing',attempts=attempts+1,updated_at=?,last_error='' WHERE id=? AND status='pending'",
                                (time.strftime("%Y-%m-%d %H:%M:%S"),jid))
            self.db.commit()
            return cur.rowcount == 1

    def cancel_pending(self,jid):
        with self.lock:
            cur=self.db.execute("UPDATE jobs SET status='cancelled',last_error='Cancelled by operator',updated_at=? WHERE id=? AND status IN ('pending','failed','uncertain')",
                                (time.strftime("%Y-%m-%d %H:%M:%S"),jid))
            self.db.commit()
            return cur.rowcount == 1

    def close(self):
        with self.lock: self.db.close()

class App:
    def __init__(self,root):
        self.root,self.stop=root,threading.Event()
        self.logs=queue.Queue(); self.clients={}; self.clients_lock=threading.RLock(); os.makedirs(CACHE,exist_ok=True)
        self.store=JobStore()
        root.title("Print Tunnel - Server"); root.geometry("760x420")
        root.protocol("WM_DELETE_WINDOW",self.hide_window)
        self.tray=TrayController(__file__,"Print Tunnel Server",self.tray_status,self.show_window,self.close)
        root.withdraw()
        tk.Label(root,text="Print Tunnel V2.2 | Print Jobs Dashboard",font=("Arial",15,"bold")).pack(pady=8)
        top=ttk.Frame(root); top.pack(fill="x",padx=10)
        self.summary=ttk.Label(top,text="Loading jobs..."); self.summary.pack(side="left")
        ttk.Button(top,text="Refresh",command=self.refresh).pack(side="right",padx=3)
        ttk.Button(top,text="Retry selected",command=self.retry_selected).pack(side="right",padx=3)
        ttk.Button(top,text="Cancel pending",command=self.cancel_selected).pack(side="right",padx=3)
        columns=("time","client","device","printer","size","status","attempts")
        self.table=ttk.Treeview(root,columns=columns,show="headings",height=17,selectmode="browse")
        headings={"time":"Received","client":"Client IP","device":"Device","printer":"Printer","size":"Bytes","status":"Status","attempts":"Attempts"}
        widths={"time":145,"client":110,"device":150,"printer":240,"size":90,"status":110,"attempts":70}
        for col in columns:
            self.table.heading(col,text=headings[col]); self.table.column(col,width=widths[col],anchor="w")
        self.table.pack(fill="both",expand=True,padx=10,pady=8)
        ttk.Label(root,text="Connected clients (live heartbeat):",font=("Arial",10,"bold")).pack(anchor="w",padx=12)
        self.client_table=ttk.Treeview(root,columns=("ip","device","seen"),show="headings",height=4)
        for col,title,width in (("ip","Client IP",140),("device","Device name",260),("seen","Last heartbeat",190)):
            self.client_table.heading(col,text=title); self.client_table.column(col,width=width,anchor="w")
        self.client_table.pack(fill="x",padx=10,pady=(2,6))
        ttk.Label(root,text="Selected job details / last error:").pack(anchor="w",padx=12)
        self.details=tk.Text(root,height=4,wrap="word"); self.details.pack(fill="x",padx=10,pady=(2,8))
        self.table.bind("<<TreeviewSelect>>",self.show_details)
        ttk.Label(root,text="Tip: 'Uncertain' means the server stopped during submission. Check the printer before retrying to avoid duplicates.").pack(anchor="w",padx=12,pady=(0,8))
        self.printers=[]; self.routes={}; self.used_slots=set(); self.printer_drivers={}
        self.sync_printers(force=True)
        root.after(5000,self.periodic_printer_scan)
        if not self.printers: self.log("No installed printers detected.")
        threading.Thread(target=self.beacon,daemon=True).start()
        threading.Thread(target=self.health_listener,daemon=True).start()
        root.after(150,self.flush_logs); self.refresh(); root.after(1000,self.refresh_clients)
        self.log("V2.2 dashboard started. V1 files remain unchanged.")

    def tray_status(self):
        with self.clients_lock:
            return "Server running | %d client(s) | %d printer(s)"%(len(self.clients),len(self.printers))

    def show_window(self):
        self.root.after(0,self.root.deiconify)

    def hide_window(self):
        self.root.withdraw()

    def sync_printers(self,force=False):
        current=installed_printers()
        self.printer_drivers=installed_printer_details()
        if current==self.printers and not force: return
        added=[n for n in current if n not in self.printers]
        removed=[n for n in self.printers if n not in current]
        self.printers=current
        for name in added:
            slot=zlib.crc32(name.encode("utf-8"))%MAX_PRINTERS
            while slot in self.used_slots: slot=(slot+1)%MAX_PRINTERS
            self.used_slots.add(slot); port=TCP_BASE+slot; self.routes[port]=name
            threading.Thread(target=self.listen,args=(name,port),daemon=True).start()
            threading.Thread(target=self.worker,args=(name,port),daemon=True).start()
            self.log("Printer detected: %s -> TCP %d"%(name,port))
        for name in removed:
            for port,route in list(self.routes.items()):
                if route==name: self.routes.pop(port,None)
            self.log("Printer removed: %s"%name)
        if not current: self.log("No installed printers detected.")

    def periodic_printer_scan(self):
        if self.stop.is_set(): return
        try: self.sync_printers()
        except Exception as exc: self.log("Printer scan failed: %s"%exc)
        self.root.after(5000,self.periodic_printer_scan)

    def log(self,msg): self.logs.put("[%s] %s"%(time.strftime("%H:%M:%S"),msg))

    def flush_logs(self):
        while not self.logs.empty():
            line=self.logs.get_nowait()
            if line in ("__REFRESH__","__CLIENTS__"):
                self.refresh()
                continue
            self.details.insert("end",line+"\n")
            self.details.see("end")
            if int(self.details.index("end-1c").split(".")[0])>100:
                self.details.delete("1.0","20.0")
        if not self.stop.is_set(): self.root.after(250,self.flush_logs)

    def refresh(self):
        for item in self.table.get_children(): self.table.delete(item)
        rows=self.store.rows()
        counts={}
        for row in rows:
            jid,received,ip,device,printer,size,status,attempts,error,path=row
            counts[status]=counts.get(status,0)+1
            self.table.insert("","end",iid=jid,values=(received,ip,device,printer,size,status,attempts))
        self.job_summary="Jobs: %d | "%len(rows)+" | ".join("%s: %d"%(k,v) for k,v in sorted(counts.items()))
        self.summary.configure(text=self.job_summary+" | Connected clients: %d"%len(self.clients))
        for item in self.client_table.get_children(): self.client_table.delete(item)
        now=time.time()
        with self.clients_lock:
            live=list(self.clients.items())
            for ip,info in live:
                if now-info["last_seen"]>6:
                    self.clients.pop(ip,None)
            live=list(self.clients.items())
        for ip,info in live:
            self.client_table.insert("","end",values=(ip,info["device"],time.strftime("%H:%M:%S",time.localtime(info["last_seen"]))))

    def refresh_clients(self):
        if self.stop.is_set(): return
        now=time.time()
        with self.clients_lock:
            for ip,info in list(self.clients.items()):
                if now-info["last_seen"]>6:
                    self.clients.pop(ip,None)
            live=list(self.clients.items())
        for item in self.client_table.get_children(): self.client_table.delete(item)
        for ip,info in live:
            self.client_table.insert("","end",values=(ip,info["device"],time.strftime("%H:%M:%S",time.localtime(info["last_seen"]))))
        self.summary.configure(text=getattr(self,"job_summary","Jobs")+" | Connected clients: %d"%len(live))
        self.root.after(1000,self.refresh_clients)

    def show_details(self,event=None):
        sel=self.table.selection()
        if not sel: return
        jid=sel[0]
        row=next((r for r in self.store.rows() if r[0]==jid),None)
        if row:
            self.details.delete("1.0","end")
            self.details.insert("end","Job ID: %s\nStatus: %s\nLast error: %s\nSaved file: %s"%(row[0],row[6],row[8],row[9]))

    def retry_selected(self):
        sel=self.table.selection()
        if not sel: return
        row=next((r for r in self.store.rows() if r[0]==sel[0]),None)
        if not row: return
        jid,status,path=row[0],row[6],row[9]
        if status=="printing":
            messagebox.showwarning("Print Tunnel","This job is already being submitted."); return
        if status=="done":
            messagebox.showwarning("Print Tunnel","This job was accepted by Windows. Use the original application to print it again."); return
        if status=="uncertain" and not messagebox.askyesno("Possible duplicate","Check the physical printer and Windows queue first. Retry may print a duplicate. Continue?"):
            return
        if not os.path.isfile(path):
            messagebox.showerror("Print Tunnel","The saved job file is missing."); return
        self.store.update(jid,"pending","Manual retry requested")
        self.refresh()

    def cancel_selected(self):
        sel=self.table.selection()
        if not sel: return
        row=next((r for r in self.store.rows() if r[0]==sel[0]),None)
        if not row: return
        jid,status,path=row[0],row[6],row[9]
        if status in ("printing","done"):
            messagebox.showwarning("Print Tunnel","Only pending, failed, or uncertain jobs can be cancelled here."); return
        if not messagebox.askyesno("Cancel job","Cancel this saved print job?"): return
        if not self.store.cancel_pending(jid):
            messagebox.showwarning("Print Tunnel","The job has already started or changed status."); return
        try:
            if os.path.exists(path): os.remove(path)
            self.refresh()
        except Exception as exc:
            messagebox.showerror("Print Tunnel",str(exc))

    def beacon(self):
        sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1)
        sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        try:
            sock.bind(("0.0.0.0",UDP_PORT))
            sock.settimeout(0.25)
            next_beacon=0
            while not self.stop.is_set():
                now=time.time()
                if now>=next_beacon:
                    try:
                        msg={"type":"BEACON","protocol":3,"server":local_ip(),
                             "printers":[{"name":n,"port":p,"driver":self.printer_drivers.get(n,"")} for p,n in self.routes.items()]}
                        sock.sendto(json.dumps(msg).encode("utf-8"),("255.255.255.255",UDP_PORT))
                    except Exception as exc: self.log("Discovery broadcast error: %s"%exc)
                    next_beacon=now+1.0
                try:
                    data,addr=sock.recvfrom(8192)
                    packet=json.loads(data.decode("utf-8"))
                    if packet.get("type")=="HELLO" and packet.get("protocol")==3:
                        device=str(packet.get("device") or addr[0])[:128]
                        with self.clients_lock:
                            self.clients[addr[0]]={"device":device,"last_seen":time.time()}
                        response={"type":"ACK","protocol":3,"server":local_ip(),
                                  "printers":[{"name":n,"port":p,"driver":self.printer_drivers.get(n,"")} for p,n in self.routes.items()]}
                        sock.sendto(json.dumps(response).encode("utf-8"),addr)
                        self.logs.put("__CLIENTS__")
                except socket.timeout:
                    pass
                except Exception as exc:
                    self.log("Heartbeat packet error: %s"%exc)
        except Exception as exc:
            self.log("Discovery socket failed: %s"%exc)
        finally:
            sock.close()

    def health_listener(self):
        while not self.stop.is_set():
            srv=None
            try:
                srv=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
                srv.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                srv.bind(("0.0.0.0",HEALTH_PORT)); srv.listen(16); srv.settimeout(1)
                self.log("Health-check listener ready on TCP %d"%HEALTH_PORT)
                while not self.stop.is_set():
                    try: conn,addr=srv.accept()
                    except socket.timeout: continue
                    try:
                        conn.settimeout(2)
                        data=conn.recv(32)
                        if data.strip()==b"PING": conn.sendall(b"PONG\n")
                    except Exception:
                        pass
                    finally: conn.close()
            except Exception as exc:
                self.log("Health listener restarting: %s"%exc); self.stop.wait(2)
            finally:
                if srv: srv.close()

    def listen(self,printer,port):
        while not self.stop.is_set():
            server=None
            try:
                server=socket.socket(socket.AF_INET,socket.SOCK_STREAM); server.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
                server.bind(("0.0.0.0",port)); server.listen(8); server.settimeout(1)
                self.log("Listening on TCP %d for %s"%(port,printer))
                while not self.stop.is_set():
                    try: conn,addr=server.accept()
                    except socket.timeout: continue
                    threading.Thread(target=self.receive,args=(conn,addr,printer,port),daemon=True).start()
            except Exception as exc: self.log("Listener %d restart: %s"%(port,exc)); self.stop.wait(2)
            finally:
                if server: server.close()

    def receive(self,conn,addr,printer,port):
        jid=uuid.uuid4().hex; part=os.path.join(CACHE,"p%d_%s.part"%(port,jid))
        final=os.path.join(CACHE,"p%d_%s.raw"%(port,jid)); size=0
        try:
            conn.settimeout(90)
            with conn,open(part,"wb") as stream:
                while True:
                    block=conn.recv(CHUNK)
                    if not block: break
                    size+=len(block)
                    if size>MAX_JOB: raise ValueError("Job exceeds 512 MB limit")
                    stream.write(block)
                stream.flush(); os.fsync(stream.fileno())
            if not size: raise ValueError("Empty job")
            os.rename(part,final)
            ip=addr[0]
            try: device=socket.gethostbyaddr(ip)[0]
            except Exception: device=ip
            self.store.add(jid,ip,device,printer,port,size,final)
            self.log("Received job %s (%d bytes) from %s"%(jid,size,ip))
            self.logs.put("__REFRESH__")
        except Exception as exc:
            self.log("Receive failed from %s: %s"%(addr[0],exc))
            try:
                if os.path.exists(part): os.remove(part)
            except OSError: pass
        finally:
            try: conn.close()
            except Exception: pass

    def worker(self,printer,port):
        while not self.stop.is_set():
            pending=[]
            for row in self.store.rows():
                jid,status,path=row[0],row[6],row[9]
                if row[4]==printer and status=="pending":
                    pending.append((jid,path))
            if not pending:
                self.stop.wait(1); continue
            for jid,path in pending:
                if self.stop.is_set(): break
                if not os.path.isfile(path):
                    self.store.update(jid,"failed","Saved job file missing")
                    self.logs.put("__REFRESH__"); continue
                if not self.store.claim(jid):
                    continue
                self.logs.put("__REFRESH__")
                try:
                    spool_raw(printer,path,jid)
                    self.store.update(jid,"done","Accepted by Windows spooler; physical output not confirmed")
                    try: os.remove(path)
                    except OSError: pass
                    self.log("Spooler accepted job %s for %s"%(jid,printer))
                except Exception as exc:
                    self.store.update(jid,"failed",str(exc))
                    self.log("Job %s failed: %s"%(jid,exc))
                self.logs.put("__REFRESH__")

    def close(self):
        self.stop.set()
        try: self.tray.stop()
        except Exception: pass
        try: self.store.close()
        except Exception: pass
        self.root.destroy()

if __name__=="__main__":
    root=tk.Tk(); app=App(root); root.mainloop()
