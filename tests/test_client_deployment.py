import os
import tempfile
import unittest

from print_tunnel_client_deployment import build_config, refresh_server_endpoint


class ClientDeploymentTests(unittest.TestCase):
    def test_builds_isolated_config_for_each_server(self):
        with tempfile.TemporaryDirectory() as root:
            server = {"server_id": "12345678-abcd-1234-abcd-123456789012",
                      "ip": "192.168.1.10", "hostname": "PRINT-SRV-1"}
            printer = {"name": "Office Printer", "driver": "Vendor Driver", "port": 9201,
                       "printer_id": "11111111-2222-4333-8444-555555555555"}
            credential_dir = os.path.join(root, "servers", server["server_id"])
            os.makedirs(credential_dir)
            for name in ("server.crt", "server.token", "client.crt", "client.key"):
                with open(os.path.join(credential_dir, name), "w", encoding="utf-8") as stream:
                    stream.write("test-only")
            config = build_config(server, printer, root)
            self.assertEqual(config["server_hostname"], "PRINT-SRV-1")
            self.assertEqual(config["token_file"], os.path.join(credential_dir, "server.token"))
            self.assertEqual(config["ca_file"], os.path.join(credential_dir, "server.crt"))
            self.assertEqual(config["remote_port"], 9201)
            self.assertTrue(12000 <= config["local_port"] <= 51999)


    def test_refreshes_endpoint_for_same_trusted_server(self):
        import json
        with tempfile.TemporaryDirectory() as root:
            server_id = "12345678-abcd-1234-abcd-123456789012"
            config_dir = os.path.join(root, "configs")
            os.makedirs(config_dir)
            config_path = os.path.join(config_dir, server_id + "_9201.json")
            with open(config_path, "w", encoding="utf-8") as stream:
                json.dump({"server_id": server_id, "remote_port": 9201, "server_ip": "192.168.1.10"}, stream)
            self.assertTrue(refresh_server_endpoint({"server_id": server_id, "ip": "192.168.1.22", "hostname": "PRINT-SRV"}, {"port": 9201}, config_dir))
            with open(config_path, "r", encoding="utf-8") as stream:
                self.assertEqual(json.load(stream)["server_ip"], "192.168.1.22")

    def test_endpoint_refresh_does_not_create_config_for_unknown_server(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertFalse(refresh_server_endpoint({"server_id": "12345678-abcd-1234-abcd-123456789012", "ip": "192.168.1.22"}, {"port": 9201}, root))

    def test_refuses_unprovisioned_server(self):
        with tempfile.TemporaryDirectory() as root:
            server = {"server_id": "12345678-abcd-1234-abcd-123456789012",
                      "ip": "192.168.1.10", "hostname": "PRINT-SRV-1"}
            printer = {"name": "Office Printer", "driver": "Vendor Driver", "port": 9201,
                       "printer_id": "11111111-2222-4333-8444-555555555555"}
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
                             {"name": "P", "driver": "D", "port": 9100, "printer_id": "11111111-2222-4333-8444-555555555555"}, root)


if __name__ == "__main__":
    unittest.main()
