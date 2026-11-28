# -*- coding: utf-8 -*-
"""Print Tunnel V2 client. Requires matching local printer driver and admin rights."""
import json, socket, subprocess, threading, tkinter as tk
from tkinter import messagebox

UDP_PORT = 9102

class App:
    def __init__(self, root):
        self.root, self.stop = root, threading.Event()
        self.root.title("Print Tunnel V2 - Client"); self.root.geometry("570x430")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.server, self.printers = None, []
        tk.Label(root,text="Print Tunnel V2 | Client",font=("Arial",14,"bold")).pack(pady=10)
        self.status=tk.Label(root,text="Searching for server...",bg="#ffc107",pady=8)
        self.status.pack(fill="x",padx=12)
        self.items=tk.Listbox(root,height=12); self.items.pack(fill="both",expand=True,padx=12,pady=10)
        self.install=tk.Button(root,text="Install selected printer",command=self.install_selected,state="disabled")
        self.install.pack(fill="x",padx=12,pady=10)
        threading.Thread(target=self.discovery,daemon=True).start()

    def discovery(self):
        sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1); sock.bind(("",UDP_PORT)); sock.settimeout(1)
        while not self.stop.is_set():
            try:
                data,addr=sock.recvfrom(65535); info=json.loads(data.decode("utf-8"))
                if info.get("protocol") != 2: continue
                self.server=info.get("server") or addr[0]; self.printers=info.get("printers",[])
                self.root.after(0,self.refresh)
            except socket.timeout: pass
            except Exception: pass
        sock.close()

    def refresh(self):
        self.items.delete(0,"end")
        for p in self.printers: self.items.insert("end","%s (TCP %s)"%(p.get("name"),p.get("port")))
        if self.server and self.printers:
            self.status.configure(text="Connected: "+self.server,bg="#198754",fg="white")
            self.install.configure(state="normal")
        else:
            self.status.configure(text="Server not found",bg="#dc3545",fg="white")
            self.install.configure(state="disabled")

    def install_selected(self):
        sel=self.items.curselection()
        if not sel: return
        p=self.printers[sel[0]]
        try:
            out=subprocess.check_output(["powershell","-NoProfile","-Command",
                "Get-PrinterDriver | Select-Object -ExpandProperty Name"],stderr=subprocess.STDOUT)
            drivers=[x.strip() for x in out.decode("utf-8","replace").splitlines() if x.strip()]
        except Exception: drivers=[]
        if not drivers:
            messagebox.showerror("Print Tunnel","Install the manufacturer's printer driver on this PC first."); return
        self.choose_driver(drivers,p)

    def choose_driver(self,drivers,printer):
        win=tk.Toplevel(self.root); win.title("Choose matching printer driver"); win.geometry("460x350")
        tk.Label(win,text="Choose the driver matching the physical printer:").pack(pady=8)
        box=tk.Listbox(win); box.pack(fill="both",expand=True,padx=10,pady=8)
        for d in drivers: box.insert("end",d)
        def go():
            s=box.curselection()
            if s:
                driver=drivers[s[0]]; win.destroy()
                threading.Thread(target=self.create_queue,args=(printer,driver),daemon=True).start()
        tk.Button(win,text="Install",command=go).pack(pady=8)
        win.transient(self.root); win.grab_set()

    def create_queue(self,p,driver):
        try:
            name="PrintTunnel_%s"%int(p["port"])
            virtual="Tunnel - "+p["name"]
            # WMI creates a Standard TCP/IP port with an explicit raw TCP port.
            ps = r"""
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
"""%(name,self.server,int(p["port"]),virtual.replace("'","''"),driver.replace("'","''"))
            subprocess.check_call(["powershell","-NoProfile","-Command",ps])
            self.root.after(0,lambda:messagebox.showinfo("Print Tunnel","Installed: %s\nUse the normal Windows print dialog (Ctrl+P)."%virtual))
        except Exception as exc:
            msg=str(exc); self.root.after(0,lambda:messagebox.showerror("Installation failed",msg))

    def close(self):
        self.stop.set(); self.root.destroy()

if __name__=="__main__":
    root=tk.Tk(); app=App(root); root.mainloop()
