# Print Tunnel V3

V3 automatic live LAN discovery and reconnect update on a separate development branch. Original V1 files remain unchanged.

## Improvements
- A deterministic TCP port (9200-9299) is assigned from the printer name, keeping routes stable when Windows changes printer enumeration order.
- UDP discovery advertises the LAN interface address and printer list.
- Completed incoming jobs are flushed to disk before being queued to the Windows spooler.
- Per-printer workers automatically scan the cache after startup and retry failed submissions every 15 seconds.
- Explicit ctypes signatures protect Windows spooler handles and pointers on 64-bit systems.
- Incoming jobs are limited to 512 MB with a 90-second socket inactivity timeout.
- UI updates are marshalled through the Tkinter event loop.
- SQLite job history records client IP, reverse-resolved device name, printer, byte count, status, attempts, and last error.
- The dashboard supports manual retry and cancellation of jobs that have not entered the spooler.
- Jobs found in `printing` state after an unexpected server restart are marked `uncertain`, not automatically replayed, to reduce duplicate prints.

## Requirements and cautions
- Windows 7 or later and Python 3.8+.
- Install the correct manufacturer driver on each client. The client driver must produce data compatible with the physical printer on the server.
- Run with permissions needed to manage printer queues.
- Allow UDP 9102 and TCP 9199 and 9200-9299 through the server firewall.
- Use only on a trusted LAN: this stage does not encrypt traffic or authenticate clients.

## Firewall setup
Run `Setup-PrintTunnel-Firewall.ps1` as Administrator on the server. It opens UDP 9102 and TCP 9200-9299 only for the Private firewall profile. Run `Remove-PrintTunnel-Firewall.ps1` to remove these rules. Set the LAN network profile to Private before setup.

## Dashboard and job safety
The server dashboard lists received jobs and their status. `done` means Windows accepted the data into its spooler; it does not prove that paper physically printed. `uncertain` means the server stopped during submission. Check the physical printer and Windows queue before choosing Retry. Manual retry can produce a duplicate if the printer had already accepted the job.

The job database is `PrintTunnelJobs.sqlite3`; do not delete it or the `PrintTunnelCache` folder while jobs need recovery. Cancel removes only the saved cache copy; it cannot retract a job already accepted by Windows.

## Automatic startup
Run `Install-PrintTunnel-Autostart.bat` as Administrator to create a Task Scheduler logon task for the current Windows user. It requires `pythonw.exe` on PATH and starts the dashboard at that user's interactive logon. Run `Remove-PrintTunnel-Autostart.bat` to remove the task. `Start-PrintTunnel-Server.bat` launches the server manually.

## Run
1. Run PrintServer_V2.py on the server.
2. Run PrintClient_V2.py on each client. Discovery, heartbeat and reconnect are automatic; no IP entry is needed.
3. Install the matching printer queue once on each client (administrator rights and a compatible manufacturer driver are required).
4. Print from Word or a browser through the normal Windows print dialog (Ctrl+P).

## Recovery
Completed pending jobs are stored in PrintTunnelCache as p<port>_<id>.raw. They are retried automatically while the server runs and after restart. Do not delete these files until resolved.

Windows spooler acceptance does not guarantee physical output. Verify driver and printer-language compatibility on actual devices.

## Automatic live connection (V3)
The server broadcasts a V3 beacon every second on UDP 9102. Each client replies with HELLO every two seconds. The server records the client's IP/device and returns ACK. The client additionally connects to TCP 9199 and requires a PONG response before showing CONNECTED. If either the heartbeat expires or TCP health check fails, the client shows DISCONNECTED and continues discovery/reconnection in the background. The server dashboard lists connected clients and removes entries after six seconds without heartbeat. Allow inbound UDP 9102 and TCP 9199, 9200-9299 on the server firewall. Existing client printer queues still need to be installed once; subsequent server discovery and reconnection are automatic.

## Live LAN test (V3)
Before testing, run `Setup-PrintTunnel-Firewall.ps1` as Administrator on the server while its network profile is Private. It opens UDP 9102 and TCP 9199 plus the printer ports TCP 9200-9299. Ensure all test PCs are on the same LAN/VLAN and that Wi-Fi client isolation is disabled.

On each test client, close the normal `PrintClient_V2.py` window, then run:

```bat
python PrintTunnel_LAN_Diagnostic.py --duration 60
```

The diagnostic listens for the server beacon, sends HELLO heartbeats, counts ACK replies, and verifies TCP PING/PONG. Run it concurrently on several client PCs to test simultaneous clients. To test reconnect, stop the server, wait until the diagnostic reports DISCONNECTED, start the server again, and confirm it reports CONNECTED without restarting the diagnostic. The diagnostic cannot verify the network while the normal client is binding UDP 9102 on the same PC, so close that client first.

For a local protocol-only check that does not require a server:

```bat
python PrintTunnel_LAN_Diagnostic.py --self-test
```

GitHub Actions also compiles the Python files on Windows with Python 3.8 and runs the protocol self-test. This automated check is not a substitute for the multi-PC LAN test above.
