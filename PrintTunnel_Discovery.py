# -*- coding: utf-8 -*-
"""Adaptive UDP discovery scheduler for Print Tunnel (Python 3.8 compatible)."""
import random


class AdaptiveDiscovery:
    """Back off broadcast probes while retaining immediate recovery after a beacon/ACK."""

    def __init__(self, base_interval=1.0, max_interval=12.0, jitter=0.20, rng=None):
        if base_interval <= 0 or max_interval < base_interval:
            raise ValueError("Invalid discovery interval bounds")
        if jitter < 0 or jitter >= 1:
            raise ValueError("jitter must be in [0, 1)")
        self.base_interval = float(base_interval)
        self.max_interval = float(max_interval)
        self.jitter = float(jitter)
        self.rng = rng or random
        self.interval = self.base_interval
        self.next_probe = 0.0

    def due(self, now):
        return float(now) >= self.next_probe

    def mark_probe(self, now):
        spread = self.interval * self.jitter
        delay = self.rng.uniform(self.interval - spread, self.interval + spread)
        self.next_probe = float(now) + max(0.05, delay)
        self.interval = min(self.max_interval, self.interval * 1.7)

    def mark_success(self, now):
        self.interval = self.base_interval
        self.next_probe = float(now) + self.base_interval
