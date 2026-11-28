# Print Tunnel

Windows LAN printer sharing over a local network. Each USB printer remains attached to its own Windows server computer; multiple clients can discover and use printers from multiple servers.

## Architecture (protocol v3 - secure bridge)

- UDP 9102: version 3 automatic server discovery and heartbeat.
- TCP 9200-9299: one TLS-protected framed job endpoint per printer on each server.
- The client installs a Windows printer port to 127.0.0.1; a local bridge captures the RAW stream, persists it, then forwards it using TLS.
- Each server advertises its stable server ID, IP (from the UDP sender), printer name, installed Windows driver name, and dedicated TCP port.
- The client lists printers from every live server and creates a Windows Standard TCP/IP port on loopback for the selected printer; the local bridge forwards jobs securely.
- A separate queue and worker per printer prevents one printer's jobs from being routed to another printer.
- Each printer queue processes jobs sequentially; multiple clients can submit jobs concurrently.
- Job frames include a UUID, printer target, byte length, SHA-256 digest and HMAC-SHA256 authentication.
- The server stores each accepted job in SQLite (WAL + FULL synchronous) and acknowledges durable receipt only after the file is flushed and the ledger entry is committed.
- Repeated submissions with the same UUID and digest are deduplicated; mismatched payloads are rejected.
- The client keeps a local durable spool and retries failed network transfers using the same job UUID.

## Requirements

- Windows 10/11 (Windows PowerShell and Windows Print Spooler).
- Python 3.10 or newer.
- The printer must already be installed and working on its server computer.
- The same compatible Windows printer driver must also be installed on each client before adding that printer.
- Install required TLS and optional tray dependencies: `python -m pip install -r requirements.txt`.

## Run

On the computer connected to the USB printer:

```powershell
python PrintServer_Tunnel.py
```

On each client computer:

```powershell
python PrintClient_Tunnel.py
```

Approve the Windows administrator prompt when installing a printer. The client does not silently replace the Windows default printer.

## Network

Allow UDP 9102 and TCP 9200-9299 on the **Private** Windows Firewall profile. The server attempts to create these firewall rules; if it is not elevated, create them from an Administrator PowerShell window:

```powershell
New-NetFirewallRule -DisplayName "Print Tunnel Discovery" -Direction Inbound -Protocol UDP -LocalPort 9102 -Profile Private -Action Allow
New-NetFirewallRule -DisplayName "Print Tunnel Printer Ports" -Direction Inbound -Protocol TCP -LocalPort 9200-9299 -Profile Private -Action Allow
```

All computers must be on the same broadcast domain/VLAN for UDP broadcast discovery. Across VLANs, configure a DHCP/IP helper or add a future unicast discovery relay.

## Important compatibility and safety notes

- This version transports RAW printer data. It is intended for printers whose installed Windows driver outputs a compatible RAW language (for example, PCL or PostScript). The same vendor/model driver should be installed on the client and server.
- A driver is not copied or installed automatically. If the driver is missing on a client, install it from the printer manufacturer first.
- Discovery is not authentication. Use this only on a trusted private LAN and do not expose these ports to the Internet.
- The server does not purge the Windows print queue and does not force the computer's power/network adapter settings.
- A received job is retained in the server cache if Windows rejects the print submission; review the server log before manually retrying to avoid duplicate output.
- This is an initial multi-server/multi-client transport implementation; validate with the exact printer models and Windows driver packages before production deployment.


## Automatic startup on Windows sign-in

From PowerShell in the project folder, create a shortcut for the current Windows user:

```powershell
powershell -ExecutionPolicy Bypass -File .\install_startup.ps1 -Role server
```

Use `-Role client` on client computers. To remove automatic startup, delete the corresponding **Print Tunnel server/client** shortcut from the current user's Startup folder (`shell:startup`). This starts the app at user sign-in; it is not a Windows service and does not run before login.

## Automatic printer refresh and recovery

- The server rescans installed Windows printers every 30 seconds and advertises current Windows-reported status and queue count.
- Newly detected printers receive their own listener and print queue without restarting the server.
- Complete cached RAW jobs are requeued after an unexpected server restart.
- The client expires servers that stop sending heartbeats and displays the status/queue fields reported by Windows.

Windows status values are driver/spooler reports. They do not guarantee accurate toner/ink levels or identify every physical fault; those details require a model-specific vendor interface.


## Secure transport setup (protocol v3)

Install dependencies on both server and client computers:

```powershell
python -m pip install -r requirements.txt
```

On first server startup, Print Tunnel generates a self-signed TLS certificate and a random 256-bit-class URL-safe authentication token under:

`C:\ProgramData\PrintTunnel\server.crt`
`C:\ProgramData\PrintTunnel\server.key`
`C:\ProgramData\PrintTunnel\server.token`

**Provision each client securely before installing a shared printer:**

1. Transfer each server's `server.crt` and `server.token` to the client through a trusted offline method or authenticated administrative file share. Never send the token over an untrusted channel.
2. On the client, create `C:\ProgramData\PrintTunnel\servers\<server_id>\` using the exact server ID shown by discovery.
3. Save that server's certificate as `server.crt` and its token as `server.token` in that server-specific folder. Never reuse credentials between servers.
4. Start the client. It automatically installs discovered printers only when credentials for that exact server are provisioned. Windows may request administrator approval.
5. The bridge uses the matching server-specific certificate and token. Repeat independently for every server.

The client trusts the exact copied self-signed certificate as its TLS trust anchor. Protect the server private key and token with Windows ACLs and administrator-only access. Rotate the token/certificate by provisioning the replacement securely to all clients and restarting the server and bridges.

## Delivery semantics and limitations

- A server ACK with status `RECEIVED` means the complete job was hash-verified and durably recorded in the server ledger. It does **not** mean paper has physically emerged.
- If a connection fails before the ACK, the client retries the same UUID. The server deduplicates it if it was already committed.
- If the server crashes while a job is in `PRINTING`, it is marked `NEEDS_REVIEW` and is not automatically replayed. Check the physical printer before manually retrying.
- No software-only protocol can guarantee exactly-once physical printing across power loss at the printer/spooler boundary. This design avoids blind retries and exposes ambiguous jobs for review rather than risking duplicate pages.
- TLS 1.2 or newer encrypts transport. HMAC-SHA256 authenticates jobs. The discovery beacon itself is not authenticated; clients must use only trusted LANs and securely provisioned certificates/tokens.
- The local proxy is a background process and must remain running while printing. The startup installer adds a separate bridge shortcut for client computers.
- Windows printer drivers must be installed locally on each client and must output a RAW-compatible printer language for this forwarding mode.
- This version has not yet been validated against your physical printer models. Test a short page, a multi-page document, concurrent clients, cable/network loss and server restart before production use.


## Automatic printer deployment (client update)

- Automatic deployment is enabled by default. Each discovered printer is considered independently; installation proceeds only if that server's certificate and token exist under `C:\ProgramData\PrintTunnel\servers\<server_id>\`.
- A UDP discovery beacon is only a locator, never proof of identity. The bridge validates the TLS certificate against that server's copied certificate and validates the certificate hostname against the discovered server hostname. Job HMAC uses that server's own token.
- Each server/printer pair gets a distinct Windows queue, loopback port and local durable spool folder. Credentials and spool data are isolated per server.
- The required Windows printer driver must already be installed. The client does not download or silently install drivers.
- Windows may display an administrator approval prompt when a printer queue is created; the user/admin must approve it.
- To disable automatic installation, create an empty `auto_install.disabled` file inside `C:\ProgramData\PrintTunnel\`. Remove it to re-enable deployment.
- Legacy setups using one shared `client.token` are not automatically migrated. Provision each server into its own folder before using automatic installation.
- Deployment is attempted once per server/printer during a client process lifetime. After fixing missing credentials, driver or permissions, restart the client to retry.


## Live printer and server health monitoring

- The client expires a server from its online list after six seconds without a discovery beacon and displays an offline notice. When the same trusted server ID is rediscovered, it is reported as reconnected and its latest IP/hostname endpoint is atomically written to the existing per-server/per-printer bridge configuration.
- The local RAW bridge reloads that endpoint before sending each queued job. TLS certificate validation and the per-server HMAC token remain mandatory after an IP change; discovery alone never grants trust.
- The local TCP listener automatically retries binding/listening after an interruption. Durable jobs remain on disk and the sender retries network failures without creating a new job ID.
- The server refreshes Windows printer status and queue counts every ten seconds, publishes its current printer list every 1.5 seconds, and logs status transitions. A disappeared printer is removed from discovery; an offline Windows queue remains visible with its reported status.
- This monitoring is best-effort and LAN broadcast discovery is limited to networks that pass UDP broadcast traffic. Firewalls, VLAN boundaries, sleep settings, Windows spooler state and printer drivers can still affect reachability.


## Persistent server and printer identities

- The server stores its stable UUID in `C:\ProgramData\PrintTunnel\server_id`. On first upgrade, the previous deterministic server UUID is migrated into this file so existing per-server credential folders and enrolled clients are not invalidated.
- Each Windows printer queue receives its own persistent `printer_id`, stored in `identities.sqlite3`. Two queues using the same manufacturer/model remain distinct.
- The current identity type is `windows_queue`: it identifies the configured Windows queue, not cryptographic proof of a physical USB device. USB serial/PnP instance identifiers are not guaranteed to be exposed for every printer and require device-specific Windows mapping before they can be treated as hardware identity.
- Do not delete `server_id` or `identities.sqlite3` during upgrades or backups. Restoring these files preserves server and queue identity.
- The identity-only phase initially lacked client mutual TLS; the later section below documents the implemented per-client mTLS enrollment and printer ACL workflow.


## Per-client mutual TLS authentication and printer permissions

The secure job listener now requires a client certificate (TLS mutual authentication). A valid server certificate/token alone is no longer sufficient to submit a job.

### Enroll a client (run on the printer server)

Run from an elevated PowerShell window in the project folder. Use the stable `printer_id` shown in the server's discovery beacon/log or the client discovery list. Repeat `--printer-id` to authorize more than one printer:

```powershell
python enroll_print_client.py --name "Office PC 01" --printer-id "11111111-2222-4333-8444-555555555555" --output "C:\\PrintTunnelEnrollments\\Office-PC-01"
```

The enrollment folder contains `server.crt`, `server.token`, `client.crt`, `client.key` and `enrollment.json`. Transfer it using a protected administrative share or offline media. On the client, place these files in:

```
C:\\ProgramData\\PrintTunnel\\servers\\<server_id>\\
```

Keep `client.key` secret and readable only by the intended client account and administrators. Never copy one client's private key to another device. The enrollment utility registers the certificate fingerprint and printer allow-list in the server's `clients.sqlite3` database. The server private key remains on the server.

### Revoke a client or change its printer access

Run these commands on the server:

```powershell
python manage_print_clients.py --revoke-client "<client_uuid>"
python manage_print_clients.py --grant-printer "<client_uuid>" "<printer_uuid>"
python manage_print_clients.py --revoke-printer "<client_uuid>" "<printer_uuid>"
```

Revoking a client disables its certificate immediately for new TLS print sessions. Printer permissions are checked against the authenticated certificate and the exact `printer_id` included in the signed job metadata. The job HMAC also covers the printer UUID, preventing a job from being redirected to another queue without invalidating its signature. Decisions are recorded in `clients.sqlite3` (`print_audit` table).

### Security and migration notes

- Existing client installations that have only `server.crt` and `server.token` will no longer be able to submit jobs. Enroll each client and provision its own `client.crt` and `client.key` before upgrading that client.
- Every client must have a distinct certificate and private key. Never reuse credentials across client computers.
- The current self-signed server certificate also acts as the local signing trust anchor for client certificates. Protect `server.key` as a CA private key. Replacing it requires re-enrolling clients.
- The current printer identity is a persistent Windows queue UUID, not a guaranteed physical USB serial number. A model/brand match is never used as authorization.
- Discovery beacons remain unauthenticated locators. A discovered server cannot install itself as trusted: the client still requires manually provisioned per-server trust and client credentials.
- Protect `clients.sqlite3`, `server.key`, client private keys and enrollment exports with Windows ACLs and backups. This code does not yet integrate private keys with Windows Certificate Store/DPAPI; enrollment file transfer and ACL hardening remain administrator responsibilities.
- A failed mutual-TLS handshake is rejected before job bytes are accepted. A trusted but unenrolled, revoked, or printer-unauthorized certificate is rejected before the job is stored.


## Build standalone Windows EXE files

The repository includes `build_windows_exe.bat` to build two separate executables:

- `dist\\PrintTunnel_Server.exe` — install/run on each Windows computer that has its own USB printer.
- `dist\\PrintTunnel_Client.exe` — run on client computers. The client EXE also starts its own silent local RAW/TLS bridge process when a printer is deployed; a separate Python installation or proxy EXE is not needed.

### Build steps

1. On a Windows build computer, install Python 3.10 or newer and enable the Python Launcher (`py`).
2. Download/clone this repository and switch to branch `feature/windows-exe-packaging`.
3. Double-click `build_windows_exe.bat`.
4. When the build succeeds, find both files in the `dist` folder.

The script installs the packages from `requirements.txt` and PyInstaller, then creates one-file, windowed executables. Build on Windows for Windows; these executables are not cross-compiled from Linux/macOS.

### Deployment and security

- Copy only the server executable to printer-host computers and only the client executable to client computers.
- Keep server identity, SQLite databases, TLS private keys, tokens, client certificates and spool files in `C:\\ProgramData\\PrintTunnel`; they are runtime data and must not be embedded in the executable.
- Enroll each client separately on each server and copy its enrollment package securely to `C:\\ProgramData\\PrintTunnel\\servers\\<server_id>\\`.
- The client executable's bridge mode is started internally using the `--proxy` argument and runs without opening a second GUI window.
- Windows printer driver installation and printer queue creation may still require administrator approval. Required printer drivers must be installed on the client.
- The build script creates the executables; it does not sign them. For organization-wide deployment, sign the EXE files with a trusted Windows code-signing certificate.

### Validation note

The packaging configuration is committed, but the EXE artifacts must be built and smoke-tested on a Windows machine. Verify server startup, client discovery, client enrollment, printer installation, printing, tray behavior, restart recovery and antivirus/SmartScreen behavior before production rollout.


## Zero-touch LAN mode

- Start the server on the PC connected to the USB printer, then start the client on another PC on the same LAN.
- The server includes its TLS certificate and per-installation job token in its LAN discovery beacon.
- The client saves these automatically under `C:\ProgramData\PrintTunnel\servers\<server_id>\` and prepares discovered printer queues.
- Manual certificate/token copying and per-client enrollment are not required in this mode.

**Trust boundary:** this mode intentionally allows every device that can receive the LAN beacon and reach the printer ports. Any such device can obtain the token and submit print jobs. Use only on a trusted, isolated Private LAN, never guest/public Wi-Fi or a network with untrusted devices. Discovery is not independently authenticated, so a hostile device on the same LAN could spoof the first beacon. Use mutual per-client authentication instead where that risk is unacceptable.

Windows may still request administrator approval when adding a printer queue, and the matching driver must already be installed on the client. This change removes manual certificate/token setup; it cannot bypass Windows security prompts or install unavailable vendor drivers.

## Zero-touch reliability and startup (latest behavior)

- The first discovery of a server pins its certificate and token to that stable server ID. Subsequent beacons with changed credentials are rejected instead of silently replacing the pin. This is trust-on-first-use (TOFU): the first UDP beacon is not independently authenticated.
- The server and client register themselves to start at the current Windows user's next sign-in. The client starts and supervises one local bridge process; its lock prevents duplicate bridge supervisors.
- Printer installation requests are serialized so several discovered printers do not trigger stacked UAC prompts. Failed installation attempts are retried with bounded backoff rather than being permanently marked complete.
- The client waits for the elevated Windows printer setup to finish and reports missing drivers, UAC cancellation and installation errors. The bridge starts after the elevated installation succeeds.
- This default open-LAN mode deliberately permits any device on the trusted LAN to print. Do not use guest Wi-Fi, public networks or LANs with untrusted devices. A hostile device could impersonate the server during the very first UDP discovery; TOFU only protects against later silent credential changes.
- Startup registration is per-user and begins after sign-in; it is not a Windows service and does not run before login. Windows may still require administrator approval once to install each printer queue. The correct vendor driver must already be installed on the client.
- Re-keying a server requires an administrator to remove that server's specific pinned folder under `C:\\ProgramData\\PrintTunnel\\servers\\` on each client before rediscovery. Never delete the whole PrintTunnel state folder because it contains identities and queued jobs.
- CI compilation and unit tests cannot validate USB hardware, Windows driver behavior, firewall policy, SmartScreen or real printed output. Test on the actual PCs and printer models before relying on it.
