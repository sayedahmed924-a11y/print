import os, tempfile, unittest, uuid
from print_tunnel_lan_trust import pin_server_credentials, ServerIdentityChangedError

class LanTrustTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.server_id = str(uuid.uuid4())
        from cryptography import x509
        from cryptography.x509.oid import NameOID
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from datetime import datetime, timedelta, timezone
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = datetime.now(timezone.utc)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-server")])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(days=10)).sign(key, hashes.SHA256()))
        self.cert = cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
        self.token = "a" * 48
    def tearDown(self): self.temp.cleanup()
    def test_first_pin_and_repeat(self):
        self.assertTrue(pin_server_credentials(self.temp.name, self.server_id, self.cert, self.token))
        self.assertFalse(pin_server_credentials(self.temp.name, self.server_id, self.cert, self.token))
    def test_changed_token_rejected(self):
        pin_server_credentials(self.temp.name, self.server_id, self.cert, self.token)
        with self.assertRaises(ServerIdentityChangedError): pin_server_credentials(self.temp.name, self.server_id, self.cert, "b" * 48)
    def test_malformed_certificate_rejected(self):
        with self.assertRaises(ValueError): pin_server_credentials(self.temp.name, self.server_id, "bad", self.token)
    def test_short_token_rejected(self):
        with self.assertRaises(ValueError): pin_server_credentials(self.temp.name, self.server_id, self.cert, "short")

if __name__ == "__main__": unittest.main()
