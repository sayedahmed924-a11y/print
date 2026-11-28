import os
import tempfile
import unittest

from print_tunnel_client_deployment import build_config


class ClientDeploymentTests(unittest.TestCase):
    def test_builds_isolated_config_for_each_server(self):
        with tempfile.TemporaryDirectory() as root:
            server = {"server_id": "12345678-abcd-1234-abcd-123456789012",
                      "ip": "192.168.1.10", "hostname": "PRINT-SRV-1"}
            printer = {"name": "Office Printer", "driver": "Vendor Driver", "port": 9201}
            credential_dir = os.path.join(root, "servers", server["server_id"])
            os.makedirs(credential_dir)
            for name in ("server.crt", "server.token"):
                with open(os.path.join(credential_dir, name), "w", encoding="utf-8") as stream:
                    stream.write("test-only")
            config = build_config(server, printer, root)
            self.assertEqual(config["server_hostname"], "PRINT-SRV-1")
            self.assertEqual(config["token_file"], os.path.join(credential_dir, "server.token"))
            self.assertEqual(config["ca_file"], os.path.join(credential_dir, "server.crt"))
            self.assertEqual(config["remote_port"], 9201)
            self.assertTrue(12000 <= config["local_port"] <= 51999)

    def test_refuses_unprovisioned_server(self):
        with tempfile.TemporaryDirectory() as root:
            server = {"server_id": "12345678-abcd-1234-abcd-123456789012",
                      "ip": "192.168.1.10", "hostname": "PRINT-SRV-1"}
            printer = {"name": "Office Printer", "driver": "Vendor Driver", "port": 9201}
            with self.assertRaises(FileNotFoundError):
                build_config(server, printer, root)

    def test_rejects_out_of_range_port(self):
        with tempfile.TemporaryDirectory() as root:
            server_id = "12345678-abcd-1234-abcd-123456789012"
            credential_dir = os.path.join(root, "servers", server_id)
            os.makedirs(credential_dir)
            for name in ("server.crt", "server.token"):
                with open(os.path.join(credential_dir, name), "w", encoding="utf-8") as stream:
                    stream.write("test-only")
            with self.assertRaises(ValueError):
                build_config({"server_id": server_id, "ip": "127.0.0.1"},
                             {"name": "P", "driver": "D", "port": 9100}, root)


if __name__ == "__main__":
    unittest.main()
