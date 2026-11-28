"""Admin CLI for revoking clients and changing printer access."""
import argparse
import os
import uuid

from print_tunnel_auth import ClientAuthStore

ROOT = os.path.join(os.environ.get("PROGRAMDATA", r"C:\\ProgramData"), "PrintTunnel")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revoke-client", help="Disable a client UUID immediately")
    parser.add_argument("--grant-printer", nargs=2, metavar=("CLIENT_UUID", "PRINTER_UUID"))
    parser.add_argument("--revoke-printer", nargs=2, metavar=("CLIENT_UUID", "PRINTER_UUID"))
    args = parser.parse_args()
    if not any((args.revoke_client, args.grant_printer, args.revoke_printer)):
        parser.error("Choose a revocation or printer permission action")
    store = ClientAuthStore(os.path.join(ROOT, "clients.sqlite3"))
    if args.revoke_client:
        print("Client revoked." if store.revoke(args.revoke_client) else "Client was not active.")
    if args.grant_printer:
        store.grant(*args.grant_printer)
        print("Printer permission granted.")
    if args.revoke_printer:
        print("Printer permission revoked." if store.revoke_printer(*args.revoke_printer)
              else "Permission was not present.")


if __name__ == "__main__":
    main()
