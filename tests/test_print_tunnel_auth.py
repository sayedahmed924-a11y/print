import os
import tempfile
import unittest
import uuid

from print_tunnel_auth import ClientAuthStore


class ClientAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = ClientAuthStore(os.path.join(self.temp.name, "clients.sqlite3"))
        self.cert = b"fake-but-stable-test-certificate-der"
        self.fingerprint = self.store.fingerprint(self.cert)
        self.client = str(uuid.uuid4())
        self.allowed = str(uuid.uuid4())
        self.denied = str(uuid.uuid4())
        self.store.enroll(self.client, self.fingerprint, "Office PC", [self.allowed])

    def test_enrolled_client_can_print_only_allowed_printer(self):
        self.assertEqual(self.client, self.store.authorize(self.cert, self.allowed, "job-1"))
        self.assertIsNone(self.store.authorize(self.cert, self.denied, "job-2"))

    def test_revoked_client_is_denied(self):
        self.assertTrue(self.store.revoke(self.client))
        self.assertIsNone(self.store.authorize(self.cert, self.allowed, "job-3"))
        self.assertFalse(self.store.revoke(self.client))

    def test_printer_permission_can_be_revoked_and_granted(self):
        self.assertTrue(self.store.revoke_printer(self.client, self.allowed))
        self.assertIsNone(self.store.authorize(self.cert, self.allowed))
        self.store.grant(self.client, self.denied)
        self.assertEqual(self.client, self.store.authorize(self.cert, self.denied))

    def test_unknown_certificate_is_denied(self):
        self.assertIsNone(self.store.authorize(b"unknown-client-certificate", self.allowed))


if __name__ == "__main__":
    unittest.main()
