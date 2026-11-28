# -*- coding: utf-8 -*-
import unittest
from PrintTunnel_Discovery import AdaptiveDiscovery


class FixedRandom:
    def uniform(self, low, high):
        return high


class AdaptiveDiscoveryTests(unittest.TestCase):
    def test_starts_immediately_and_backs_off(self):
        scheduler = AdaptiveDiscovery(base_interval=1, max_interval=5, jitter=0, rng=FixedRandom())
        self.assertTrue(scheduler.due(0))
        scheduler.mark_probe(0)
        self.assertFalse(scheduler.due(0.9))
        self.assertTrue(scheduler.due(1.0))
        scheduler.mark_probe(1.0)
        self.assertAlmostEqual(scheduler.interval, 2.89)

    def test_success_resets_schedule(self):
        scheduler = AdaptiveDiscovery(base_interval=1, max_interval=8, jitter=0, rng=FixedRandom())
        scheduler.mark_probe(0)
        scheduler.mark_probe(1)
        scheduler.mark_success(2.0)
        self.assertEqual(scheduler.interval, 1)
        self.assertFalse(scheduler.due(2.99))
        self.assertTrue(scheduler.due(3.0))

    def test_invalid_bounds(self):
        with self.assertRaises(ValueError):
            AdaptiveDiscovery(base_interval=3, max_interval=2)


if __name__ == "__main__":
    unittest.main()
