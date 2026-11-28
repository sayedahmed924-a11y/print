# -*- coding: utf-8 -*-
"""Print Tunnel V3 client: automatic discovery, heartbeat and reconnect."""
import json, socket, subprocess, threading, time, tkinter as tk
from PrintTunnel_Tray import TrayController
from PrintTunnel_Discovery import AdaptiveDiscovery
from tkinter import messagebox

UDP_PORT, HEALTH_PORT = 9102, 9199
HEARTBEAT_SECONDS, HEALTH_SECONDS, ONLINE_TIMEOUT = 2.0, 3.0, 6.0

class App:
    def __init__(self,root):
        self.root,self.stop=root,threading.Event()
        self.lock=threading.RLock()
        self.server=None; self.printers=[]; self.last_ack=0
        self.connected=False; self.last_health=False; self.last_health_check=0
        self.last_queue_sync=0; self.queue_sync_busy=False; self.printer_signature=None
        self.device=socket.gethostname()
        root.title("Print Tunnel Client"); root.geometry("500x300")
        root.protocol("WM_DELETE_WINDOW",self.hide_window)
        tk.Label(root,text="Print Tunnel V3 | Automatic LAN Client",font=("Arial",14,"bold")).pack(pady=10)
        self.status=tk.Label(root,text="Searching for Print Tunnel server...",bg="#ffc107",pady=9)
        self.status.pack(fill="x",padx=12)
        self.detail=tk.Label(root,text="Automatic discovery and reconnection enabled",anchor="w")
        self.detail.pack(fill="x",padx=12,pady=5)
        self.items=tk.Listbox(root,height=12); self.items.pack(fill="both",expand=True,padx=12,pady=8)
        self.install=tk.Button(root,text="Install selected printer (one time)",command=self.install_selected,state="disabled")
        self.install.pack(fill="x",padx=12,pady=10)
        self.note=tk.Label(root,text="Automatic printer sync | Print normally with Ctrl+P.",fg="#555")
        self.note.pack(pady=(0,8))
        self.tray=TrayController(__file__,"Print Tunnel Client",self.tray_status,self.show_window,self.close)
        root.withdraw()
        threading.Thread(target=self.connection_loop,daemon=True).start()
        self.root.after(1000,self.ui_tick)

    def connection_loop(self):
        sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        try:
            sock.bind(("",UDP_PORT))
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1)
            sock.settimeout(0.5)
        except Exception as exc:
            msg=str(exc)
            self.root.after(0,lambda:self.set_offline("Cannot open discovery port: %s"%msg))
            sock.close(); return
        last_hello=0
        discovery=AdaptiveDiscovery(base_interval=1.0,max_interval=12.0,jitter=0.20)
        while not self.stop.is_set():
            now=time.time()
            mono_now=time.monotonic()
            if discovery.due(mono_now):
                try:
                    probe={"type":"HELLO","protocol":3,"device":self.device,"discovery":"broadcast"}
                    sock.sendto(json.dumps(probe).encode("utf-8"),("255.255.255.255",UDP_PORT))
                except Exception:
                    pass
                discovery.mark_probe(mono_now)
            with self.lock:
                server=self.server
                ack_age=now-self.last_ack
            if server and now-last_hello>=HEARTBEAT_SECONDS:
                try:
                    packet={"type":"HELLO","protocol":3,"device":self.device}
                    sock.sendto(json.dumps(packet).encode("utf-8"),(server,UDP_PORT))
                except Exception:
                    pass
                last_hello=now
            try:
                data,addr=sock.recvfrom(65535)
                info=json.loads(data.decode("utf-8"))
                if info.get("protocol")!=3:
                    continue
                kind=info.get("type")
                if kind=="BEACON":
                    discovery.mark_success(mono_now)
                    host=info.get("server") or addr[0]
                    with self.lock:
                        changed=host!=self.server
                        self.server=host
                        if changed:
                            self.connected=False
                            self.printers=[]
                    if changed or now-last_hello>=0.5:
                        hello={"type":"HELLO","protocol":3,"device":self.device}
                        sock.sendto(json.dumps(hello).encode("utf-8"),(host,UDP_PORT))
                        last_hello=now
                elif kind=="ACK":
                    discovery.mark_success(mono_now)
                    with self.lock:
                        self.server=info.get("server") or addr[0]
                        self.printers=self.valid_printers(info.get("printers",[]))
                        signature=tuple(sorted((p["name"],p["port"],p["driver"]) for p in self.printers))
                        changed=signature!=self.printer_signature
                        self.printer_signature=signature
                        self.last_ack=time.time()
                    if (changed or time.time()-self.last_queue_sync>=20) and not self.queue_sync_busy:
                        self.queue_sync_busy=True
                        threading.Thread(target=self.sync_printer_queues,daemon=True).start()
            except socket.timeout:
                pass
            except Exception:
                pass
            with self.lock:
                server=self.server
                alive=time.time()-self.last_ack<=ONLINE_TIMEOUT
            if server and alive:
                if now-self.last_health_check>=HEALTH_SECONDS:
                    healthy=self.check_tcp(server)
                    self.last_health_check=time.time()
                    with self.lock:
                        self.last_health=healthy
                        self.connected=bool(alive and healthy)
                else:
                    with self.lock:
                        self.connected=bool(alive and self.last_health)
            else:
                with self.lock:
                    self.connected=False
                    self.last_health=False
                self.last_health_check=0
            self.stop.wait(1.0)
        sock.close()

    def valid_printers(self,items):
        valid=[]
        for p in items:
            if not isinstance(p,dict): continue
            name,port=p.get("name"),p.get("port")
            if isinstance(name,str) and name and isinstance(port,int) and 9200<=port<=9299:
                valid.append({"name":name,"port":port,"driver":str(p.get("driver") or "")})
        return valid

    def tray_status(self):
        with self.lock:
            state="Connected" if self.connected else "Searching for server"
            return "%s | %d printer(s)"%(state,len(self.printers))

    def show_window(self):
        self.root.after(0,self.root.deiconify)

    def hide_window(self):
        self.root.withdraw()

    def sync_printer_queues(self):
        try:
            with self.lock:
                printers=list(self.printers); server=self.server
            if not server: return
            try:
                raw=subprocess.check_output(["powershell","-NoProfile","-Command",
                    "Get-WmiObject Win32_PrinterDriver | Select-Object -ExpandProperty Name | ConvertTo-Json -Compress"],
                    stderr=subprocess.STDOUT)
                available=json.loads(raw.decode("utf-8","replace"))
                if isinstance(available,str): available=[available]
                available=set(str(x) for x in (available or []))
            except Exception:
                available=set()
            for p in printers:
                driver=p.get("driver","")
                if not driver or driver not in available:
                    continue
                port_name="PrintTunnel_%s"%int(p["port"])
                queue_name="Tunnel - "+p["name"]
                def q(v): return str(v).replace("'","''")
                ps=r"""
$ErrorActionPreference='Stop'
$pn='%s'; $hostName='%s'; $number=%d; $queue='%s'; $driverName='%s'
$port=Get-WmiObject Win32_TCPIPPrinterPort -Filter "Name='$pn'"
if(-not $port){
  $port=([wmiclass]'Win32_TCPIPPrinterPort').CreateInstance()
  $port.Name=$pn; $port.Protocol=1; $port.PortNumber=$number
  $port.SNMPEnabled=$false
}
$port.HostAddress=$hostName
$null=$port.Put()
$pr=Get-WmiObject Win32_Printer -Filter "Name='$queue'"
if(-not $pr){
  $pr=([wmiclass]'Win32_Printer').CreateInstance()
  $pr.Name=$queue; $pr.DriverName=$driverName
}
$pr.PortName=$pn; $pr.Network=$false; $pr.Shared=$false
$null=$pr.Put()
"""%(q(port_name),q(server),int(p["port"]),q(queue_name),q(driver))
                subprocess.check_call(["powershell","-NoProfile","-Command",ps],
                                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            self.last_queue_sync=time.time()
        except Exception as exc:
            try: self.tray.icon.notify(str(exc)[:180],"Print Tunnel")
            except Exception: pass
        finally:
            self.queue_sync_busy=False

    def check_tcp(self,host):
        try:
            with socket.create_connection((host,HEALTH_PORT),timeout=1.5) as conn:
                conn.settimeout(1.5); conn.sendall(b"PING\n")
                return conn.recv(32).strip()==b"PONG"
        except Exception:
            return False

    def ui_tick(self):
        with self.lock:
            server=self.server; printers=list(self.printers)
            connected=self.connected; ack_age=time.time()-self.last_ack
            health=self.last_health
        selected=None
        cur=self.items.curselection()
        if cur: selected=cur[0]
        self.items.delete(0,"end")
        for p in printers:
            self.items.insert("end","%s (TCP %s)"%(p["name"],p["port"]))
        if selected is not None and selected<len(printers):
            self.items.selection_set(selected)
        if connected:
            self.status.configure(text="CONNECTED - server and TCP health confirmed",bg="#198754",fg="white")
            self.detail.configure(text="Server: %s | %d printer(s) | heartbeat active"%(server,len(printers)))
            self.install.configure(state="normal" if printers else "disabled")
        elif server and ack_age<=ONLINE_TIMEOUT:
            self.status.configure(text="SERVER DISCOVERED - checking TCP connection",bg="#ffc107",fg="black")
            self.detail.configure(text="Server: %s | TCP health: %s"%(server,"OK" if health else "waiting"))
            self.install.configure(state="disabled")
        else:
            self.status.configure(text="DISCONNECTED - searching and reconnecting automatically",bg="#dc3545",fg="white")
            self.detail.configure(text="No live server connection. No manual IP entry or restart is required.")
            self.install.configure(state="disabled")
        if not self.stop.is_set(): self.root.after(1000,self.ui_tick)

    def install_selected(self):
        with self.lock: printers=list(self.printers); server=self.server
        sel=self.items.curselection()
        if not sel or not server or sel[0]>=len(printers): return
        p=printers[sel[0]]
        try:
            out=subprocess.check_output(["powershell","-NoProfile","-Command",
                "Get-WmiObject Win32_PrinterDriver | Select-Object -ExpandProperty Name"],stderr=subprocess.STDOUT)
            drivers=[x.strip() for x in out.decode("utf-8","replace").splitlines() if x.strip()]
        except Exception: drivers=[]
        if not drivers:
            messagebox.showerror("Print Tunnel","Install the manufacturer's printer driver on this PC first."); return
        self.choose_driver(drivers,p,server)

    def choose_driver(self,drivers,printer,server):
        win=tk.Toplevel(self.root); win.title("Choose matching printer driver"); win.geometry("460x350")
        tk.Label(win,text="Choose the driver matching the physical printer:").pack(pady=8)
        box=tk.Listbox(win); box.pack(fill="both",expand=True,padx=10,pady=8)
        for d in drivers: box.insert("end",d)
        def go():
            sel=box.curselection()
            if sel:
                driver=drivers[sel[0]]; win.destroy()
                threading.Thread(target=self.create_queue,args=(printer,driver,server),daemon=True).start()
        tk.Button(win,text="Install",command=go).pack(pady=8)
        win.transient(self.root); win.grab_set()

    def create_queue(self,p,driver,server):
        try:
            port_name="PrintTunnel_%s"%int(p["port"])
            queue_name="Tunnel - "+p["name"]
            def quote(v): return str(v).replace("'","''")
            ps=r"""
$ErrorActionPreference='Stop'
$pn='%s'; $hostName='%s'; $number=%d; $queue='%s'; $driverName='%s'
$port=Get-WmiObject Win32_TCPIPPrinterPort -Filter "Name='$pn'"
if(-not $port){
  $port=([wmiclass]'Win32_TCPIPPrinterPort').CreateInstance()
  $port.Name=$pn; $port.HostAddress=$hostName; $port.Protocol=1
  $port.PortNumber=$number; $port.SNMPEnabled=$false; $null=$port.Put()
}
if(-not (Get-WmiObject Win32_Printer -Filter "Name='$queue'")){
  $pr=([wmiclass]'Win32_Printer').CreateInstance()
  $pr.Name=$queue; $pr.DriverName=$driverName; $pr.PortName=$pn
  $pr.Network=$false; $pr.Shared=$false; $null=$pr.Put()
}
"""%(quote(port_name),quote(server),int(p["port"]),quote(queue_name),quote(driver))
            subprocess.check_call(["powershell","-NoProfile","-Command",ps])
            self.root.after(0,lambda:messagebox.showinfo("Print Tunnel","Installed: %s\nConnection will be maintained automatically. Use Ctrl+P."%queue_name))
        except Exception as exc:
            msg=str(exc); self.root.after(0,lambda:messagebox.showerror("Installation failed",msg))

    def set_offline(self,msg):
        self.status.configure(text=msg,bg="#dc3545",fg="white")

    def close(self):
        self.stop.set()
        try: self.tray.stop()
        except Exception: pass
        self.root.destroy()

if __name__=="__main__":
    root=tk.Tk(); app=App(root); root.mainloop()
