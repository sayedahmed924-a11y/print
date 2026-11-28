"""Small thread-safe LAN server presence tracker."""
import threading


class ServerHealthMonitor:
    def __init__(self, timeout_seconds=6.0):
        self.timeout_seconds = float(timeout_seconds)
        self._last_seen = {}
        self._lock = threading.Lock()

    def seen(self, server_id, now):
        with self._lock:
            was_online = server_id in self._last_seen
            self._last_seen[server_id] = float(now)
            return "reconnected" if not was_online else "online"

    def expire(self, now):
        now = float(now)
        with self._lock:
            expired = [
                server_id for server_id, last_seen in self._last_seen.items()
                if now - last_seen > self.timeout_seconds
            ]
            for server_id in expired:
                del self._last_seen[server_id]
            return expired

    def is_online(self, server_id):
        with self._lock:
            return server_id in self._last_seen
