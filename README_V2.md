# Print Tunnel V2.1

V2.1 reliability update on a separate development branch. Original V1 files remain unchanged.

## Improvements
- A deterministic TCP port (9200-9299) is assigned from the printer name, keeping routes stable when Windows changes printer enumeration order.
- UDP discovery advertises the LAN interface address and printer list.
- Completed incoming jobs are flushed to disk before being queued to the Windows spooler.
- Per-printer workers automatically scan the cache after startup and retry failed submissions every 15 seconds.
- Explicit ctypes signatures protect Windows spooler handles and pointers on 64-bit systems.
- Incoming jobs are limited to 512 MB with a 90-second socket inactivity timeout.
- UI log updates are performed on the Tkinter main thread.

## Requirements and cautions
- Windows 7 or later and Python 3.8+.
- Install the correct manufacturer driver on each client. The client driver must produce data compatible with the physical printer on the server.
- Run with permissions needed to manage printer queues.
- Allow UDP 9102 and TCP 9200-9299 through the server firewall.
- Use only on a trusted LAN: this stage does not encrypt traffic or authenticate clients.

## Firewall setup
Run `Setup-PrintTunnel-Firewall.ps1` as Administrator on the server. It opens UDP 9102 and TCP 9200-9299 only for the Private firewall profile. Run `Remove-PrintTunnel-Firewall.ps1` to remove these rules. Set the LAN network profile to Private before setup.

## Run
1. Run PrintServer_V2.py on the server.
2. Run PrintClient_V2.py on each client and install the matching driver queue.
3. Print from Word or a browser through the normal Windows print dialog (Ctrl+P).

## Recovery
Completed pending jobs are stored in PrintTunnelCache as p<port>_<id>.raw. They are retried automatically while the server runs and after restart. Do not delete these files until resolved.

Windows spooler acceptance does not guarantee physical output. Verify driver and printer-language compatibility on actual devices.
