"""Admin utility: enroll one client with a dedicated mTLS certificate and printer ACL."""
import argparse
import json
import os
import uuid

from print_tunnel_auth import ClientAuthStore, create_client_certificate

ROOT = os.path.join(os.environ.get("PROGRAMDATA", r"C:\\ProgramData"), "PrintTunnel")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True, help="Human-readable client/device name")
    parser.add_argument("--printer-id", action="append", required=True, help="Allowed printer UUID; repeat for multiple printers")
    parser.add_argument("--output", required=True, help="Secure folder to copy to the client device")
    args = parser.parse_args()

    server_id_path = os.path.join(ROOT, "server_id")
    with open(server_id_path, "r", encoding="ascii") as stream:
        server_id = str(uuid.UUID(stream.read().strip()))
    client_id = str(uuid.uuid4())
    output = os.path.abspath(args.output)
    os.makedirs(output, exist_ok=True)
    cert_path = os.path.join(output, "client.crt")
    key_path = os.path.join(output, "client.key")
    _, fingerprint = create_client_certificate(
        client_id, args.name, os.path.join(ROOT, "server.crt"),
        os.path.join(ROOT, "server.key"), cert_path, key_path
    )
    store = ClientAuthStore(os.path.join(ROOT, "clients.sqlite3"))
    store.enroll(client_id, fingerprint, args.name, args.printer_id)
    for filename in ("server.crt", "server.token"):
        source = os.path.join(ROOT, filename)
        with open(source, "rb") as src, open(os.path.join(output, filename), "wb") as dst:
            dst.write(src.read())
    with open(os.path.join(output, "enrollment.json"), "w", encoding="utf-8") as stream:
        json.dump({"server_id": server_id, "client_id": client_id,
                   "display_name": args.name, "allowed_printer_ids": args.printer_id},
                  stream, ensure_ascii=False, indent=2)
    print("Client enrolled.")
    print("Client ID:", client_id)
    print("Certificate SHA-256:", fingerprint)
    print("Copy the enrollment folder securely to the client device's")
    print(r"C:\\ProgramData\\PrintTunnel\\servers\\" + server_id)
    print("Protect client.key; never send it through an untrusted channel.")


if __name__ == "__main__":
    main()
