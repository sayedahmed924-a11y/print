"""Trusted, per-server automatic Windows printer deployment helpers."""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys


def _safe_id(value):
    value = str(value or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", value):
        raise ValueError("Invalid Print Tunnel server ID")
    return value


def build_config(server, printer, state_dir):
    """Build a bridge config only when this server has separately provisioned credentials."""
    server_id = _safe_id(server["server_id"])
    port = int(printer["port"])
    if not 9200 <= port <= 9299:
        raise ValueError("Invalid remote printer port")
    driver = str(printer.get("driver") or "").strip()
    printer_name = str(printer.get("name") or "").strip()
    if not driver or not printer_name:
        raise ValueError("Printer name and driver are required")
    if not printer.get("printer_id"):
        raise ValueError("Discovered printer is missing its stable printer_id")

    credential_dir = os.path.join(state_dir, "servers", server_id)
    ca_file = os.path.join(credential_dir, "server.crt")
    token_file = os.path.join(credential_dir, "server.token")
    # Trust anchor and token are provisioned automatically from LAN discovery.
    if not all(os.path.isfile(path) for path in (ca_file, token_file)):
        raise FileNotFoundError("The server has not completed automatic LAN provisioning yet.")
    client_cert_file = os.path.join(credential_dir, "client.crt")
    client_key_file = os.path.join(credential_dir, "client.key")

    identity = hashlib.sha256(f"{server_id}:{port}".encode("utf-8")).digest()
    local_port = 12000 + int.from_bytes(identity[:4], "big") % 40000
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "-", printer_name).strip("-")[:90] or "Printer"
    return {
        "server_id": server_id,
        "printer_id": str(printer["printer_id"]),
        "client_cert_file": client_cert_file,
        "client_key_file": client_key_file,
        "server_ip": str(server["ip"]),
        "server_hostname": str(server.get("hostname") or server["ip"]),
        "remote_port": port,
        "local_port": local_port,
        "ca_file": ca_file,
        "token_file": token_file,
        "driver": driver,
        "printer_name": printer_name,
        "queue_name": f"PrintTunnel-{server_id[:8]}-{safe_name}"[:200],
        "port_name": f"PT_{server_id[:8]}_{port}",
    }


def launch_install(config, config_dir, script_dir):
    """Persist the bridge config, request one elevated Windows printer install, start bridge."""
    os.makedirs(config_dir, exist_ok=True)
    os.makedirs(os.path.dirname(config["ca_file"]), exist_ok=True)
    config_path = os.path.join(
        config_dir, f"{config['server_id']}_{config['remote_port']}.json"
    )
    temp_path = config_path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as stream:
        json.dump(config, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp_path, config_path)

    powershell = r"""
$ErrorActionPreference = 'Stop'
$cfg = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('CONFIG_B64')) | ConvertFrom-Json
$driver = Get-PrinterDriver -Name $cfg.driver -ErrorAction SilentlyContinue
if (-not $driver) { throw "Required printer driver is missing: $($cfg.driver)" }
$port = Get-PrinterPort -Name $cfg.port_name -ErrorAction SilentlyContinue
if (-not $port) {
    Add-PrinterPort -Name $cfg.port_name -PrinterHostAddress '127.0.0.1' -PortNumber ([int]$cfg.local_port)
}
$existing = Get-Printer -Name $cfg.queue_name -ErrorAction SilentlyContinue
if ($existing) {
    if ($existing.DriverName -ne $cfg.driver -or $existing.PortName -ne $cfg.port_name) {
        Set-Printer -Name $cfg.queue_name -PortName $cfg.port_name -DriverName $cfg.driver
    }
} else {
    Add-Printer -Name $cfg.queue_name -PortName $cfg.port_name -DriverName $cfg.driver
}
"""
    encoded_config = base64.b64encode(
        json.dumps(config, ensure_ascii=False).encode("utf-8")
    ).decode("ascii")
    powershell = powershell.replace("CONFIG_B64", encoded_config)
    encoded_script = base64.b64encode(powershell.encode("utf-16le")).decode("ascii")

    if sys.platform != "win32":
        raise OSError("Printer deployment is supported on Windows only")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # Wait for the elevated installer so a missing driver, UAC cancellation or
    # Add-Printer failure is reported to the client and can be retried.
    encoded_script_arg = "-NoProfile -ExecutionPolicy Bypass -EncodedCommand " + encoded_script
    launcher = "$p = Start-Process -FilePath powershell.exe -Verb RunAs -Wait -PassThru -ArgumentList " +
        "'" + encoded_script_arg.replace("'", "''") + "' ; exit $p.ExitCode"
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", launcher],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=180, creationflags=flags
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("Windows printer installation timed out") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "Administrator approval was cancelled or printer installation failed").strip()
        raise OSError(detail[-1200:])

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if getattr(sys, "frozen", False):
        # In packaged mode, start a second silent instance of this same EXE.
        subprocess.Popen(
            [sys.executable, "--proxy"], cwd=script_dir,
            creationflags=flags, close_fds=True
        )
    else:
        # Keep source-mode development compatible with a normal Python install.
        import shutil
        pythonw = shutil.which("pythonw.exe")
        if not pythonw:
            candidate = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
            pythonw = candidate if os.path.isfile(candidate) else sys.executable
        proxy_script = os.path.join(script_dir, "print_tunnel_client_proxy.py")
        if not os.path.isfile(proxy_script):
            raise FileNotFoundError("print_tunnel_client_proxy.py was not found")
        subprocess.Popen(
            [pythonw, proxy_script], cwd=script_dir,
            creationflags=flags, close_fds=True
        )
    return config_path



def refresh_server_endpoint(server, printer, config_dir):
    """Atomically refresh a trusted bridge's LAN endpoint after rediscovery."""
    server_id = _safe_id(server["server_id"])
    port = int(printer["port"])
    if not 9200 <= port <= 9299:
        return False
    path = os.path.join(config_dir, f"{server_id}_{port}.json")
    if not os.path.isfile(path):
        return False
    with open(path, "r", encoding="utf-8") as stream:
        config = json.load(stream)
    if config.get("server_id") != server_id or int(config.get("remote_port", -1)) != port:
        raise ValueError("Existing bridge configuration identity does not match discovery")
    config["server_ip"] = str(server["ip"])
    config["server_hostname"] = str(server.get("hostname") or server["ip"])
    temp_path = path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as stream:
        json.dump(config, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp_path, path)
    return True
