import unittest

from print_tunnel_health import ServerHealthMonitor


class ServerHealthTests(unittest.TestCase):
    def test_server_expires_after_timeout(self):
        monitor = ServerHealthMonitor(timeout_seconds=5)
        self.assertEqual(monitor.seen("server-a", 10), "reconnected")
        self.assertEqual(monitor.expire(14), [])
        self.assertEqual(monitor.expire(16), ["server-a"])
        self.assertFalse(monitor.is_online("server-a"))

    def test_server_reconnection_is_reported(self):
        monitor = ServerHealthMonitor(timeout_seconds=5)
        self.assertEqual(monitor.seen("server-a", 10), "reconnected")
        self.assertEqual(monitor.seen("server-a", 12), "online")
        self.assertEqual(monitor.expire(18), ["server-a"])
        self.assertEqual(monitor.seen("server-a", 19), "reconnected")

    def test_multiple_servers_are_tracked_independently(self):
        monitor = ServerHealthMonitor(timeout_seconds=5)
        monitor.seen("server-a", 10)
        monitor.seen("server-b", 12)
        self.assertEqual(monitor.expire(16), ["server-a"])
        self.assertTrue(monitor.is_online("server-b"))


if __name__ == "__main__":
    unittest.main()
