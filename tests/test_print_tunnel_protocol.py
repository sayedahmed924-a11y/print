import io
import os
import socket
import tempfile
import threading
import unittest

from print_tunnel_auth import ClientAuthStore
from print_tunnel_protocol import (
    JobLedger,
    calculate_hmac,
    receive_job,
    send_frame,
)


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.token = "unit-test-token-" + ("x" * 40)
        self.ledger = JobLedger(os.path.join(self.temp.name, "jobs.sqlite3"))
        self.printer = {
            "name": "Test Printer", "port": 9234,
            "printer_id": "11111111-2222-4333-8444-555555555555"
        }
        self.auth_store = ClientAuthStore(os.path.join(self.temp.name, "clients.sqlite3"))
        self.client_certificate = b"unit-test-certificate-der"
        self.client_id = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        fingerprint = self.auth_store.fingerprint(self.client_certificate)
        self.auth_store.enroll(
            self.client_id, fingerprint, "Test client", [self.printer["printer_id"]]
        )

    def submit(self, job_id, payload):
        left, right = socket.socketpair()
        digest = __import__("hashlib").sha256(payload).hexdigest()
        metadata = {
            "job_id": job_id,
            "printer_port": self.printer["port"],
            "printer_id": self.printer["printer_id"],
            "length": len(payload),
            "sha256": digest,
            "hmac": calculate_hmac(
                self.token, job_id, self.printer["port"], len(payload), digest,
                self.printer["printer_id"]
            ),
        }
        result = {}
        failure = {}

        def receiver():
            try:
                result.update(receive_job(
                    right, self.token, self.ledger, self.temp.name, self.printer,
                    self.auth_store, self.client_certificate
                ))
            except Exception as exc:
                failure["error"] = exc
            finally:
                right.close()

        thread = threading.Thread(target=receiver)
        thread.start()
        send_frame(left, metadata, io.BytesIO(payload), len(payload))
        left.close()
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive(), "receiver did not finish")
        if "error" in failure:
            raise failure["error"]
        return result

    def test_first_submission_is_durably_accepted(self):
        job_id = "7a9f01bd-2c1a-4b91-9a65-c11ddbcf2d0f"
        payload = b"test printer payload"
        result = self.submit(job_id, payload)
        self.assertEqual(result["status"], "RECEIVED")
        self.assertFalse(result["duplicate"])
        row = self.ledger.pending()[0]
        with open(row[3], "rb") as stream:
            self.assertEqual(stream.read(), payload)

    def test_retry_with_same_uuid_is_deduplicated(self):
        job_id = "7a9f01bd-2c1a-4b91-9a65-c11ddbcf2d0f"
        payload = b"single copy only"
        first = self.submit(job_id, payload)
        stored_path = self.ledger.pending()[0][3]
        second = self.submit(job_id, payload)
        self.assertFalse(first["duplicate"])
        self.assertTrue(second["duplicate"])
        self.assertTrue(os.path.isfile(stored_path))
        self.assertEqual(len(self.ledger.pending()), 1)

    def test_same_uuid_with_different_payload_is_rejected(self):
        job_id = "7a9f01bd-2c1a-4b91-9a65-c11ddbcf2d0f"
        self.submit(job_id, b"original")
        with self.assertRaises(ValueError):
            self.submit(job_id, b"changed")

    def test_hmac_is_bound_to_job_and_printer(self):
        signature = calculate_hmac(self.token, "job-a", 9234, 5, "a" * 64, self.printer["printer_id"])
        self.assertNotEqual(signature, calculate_hmac(self.token, "job-b", 9234, 5, "a" * 64, self.printer["printer_id"]))
        self.assertNotEqual(signature, calculate_hmac(self.token, "job-a", 9235, 5, "a" * 64, self.printer["printer_id"]))
        self.assertNotEqual(signature, calculate_hmac(self.token, "job-a", 9234, 5, "a" * 64, "99999999-2222-4333-8444-555555555555"))


if __name__ == "__main__":
    unittest.main()
