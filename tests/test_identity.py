import os
import tempfile
import unittest
import uuid

from print_tunnel_identity import ensure_server_id, PrinterIdentityStore


class IdentityTests(unittest.TestCase):
    def test_server_id_persists_and_is_uuid(self):
        with tempfile.TemporaryDirectory() as root:
            first = ensure_server_id(root)
            self.assertEqual(first, ensure_server_id(root))
            self.assertEqual(first, str(uuid.UUID(first)))

    def test_legacy_server_id_is_preserved_on_migration(self):
        with tempfile.TemporaryDirectory() as root:
            legacy = str(uuid.uuid5(uuid.NAMESPACE_DNS, "old-host-old-mac"))
            self.assertEqual(legacy, ensure_server_id(root, legacy))
            self.assertEqual(legacy, ensure_server_id(root, str(uuid.uuid4())))

    def test_printer_ids_are_distinct_and_persistent(self):
        with tempfile.TemporaryDirectory() as root:
            store = PrinterIdentityStore(os.path.join(root, "identity.sqlite3"))
            first = store.identify("HP LaserJet", "USB\\VID_03F0&PID_1234\\ABC")
            second = store.identify("HP LaserJet Copy", "USB\\VID_03F0&PID_1234\\DEF")
            self.assertNotEqual(first["printer_id"], second["printer_id"])
            self.assertEqual(first["printer_id"], store.identify("HP LaserJet")["printer_id"])
            self.assertEqual("windows_queue", first["identity_type"])


if __name__ == "__main__":
    unittest.main()
