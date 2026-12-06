"""
Unit Tests for Network Health Monitoring Dashboard
Run with: python -m unittest test_network_monitor.py
"""

import unittest
from unittest.mock import patch, MagicMock
import network_monitor as nm


class TestNetworkMonitor(unittest.TestCase):
    def test_host_validation_accepts_valid_inputs(self):
        self.assertTrue(nm.is_valid_host_input("8.8.8.8"))
        self.assertTrue(nm.is_valid_host_input("192.168.1.1"))
        self.assertTrue(nm.is_valid_host_input("google.com"))
        self.assertTrue(nm.is_valid_host_input("sub.domain-test.org"))
        self.assertTrue(nm.is_valid_host_input("::1"))

    def test_host_validation_rejects_malformed_or_unsafe_inputs(self):
        self.assertFalse(nm.is_valid_host_input(""))
        self.assertFalse(nm.is_valid_host_input("-c 10 8.8.8.8"))
        self.assertFalse(nm.is_valid_host_input("8.8.8.8; rm -rf /"))
        self.assertFalse(nm.is_valid_host_input("host with spaces"))

    @patch("network_monitor.subprocess.run")
    def test_check_host_online_parses_latency(self, mock_run):
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "Reply from 8.8.8.8: bytes=32 time=14.6ms TTL=117"
        mock_proc.stderr = ""
        mock_run.return_value = mock_proc

        online, latency, detail = nm.check_host("8.8.8.8")
        self.assertTrue(online)
        self.assertEqual(latency, 14.6)
        self.assertIn("Reachable", detail)

    @patch("network_monitor.subprocess.run")
    def test_check_host_offline_timeout(self, mock_run):
        mock_proc = MagicMock()
        mock_proc.returncode = 1
        mock_proc.stdout = "Request timed out."
        mock_proc.stderr = ""
        mock_run.return_value = mock_proc

        online, latency, detail = nm.check_host("10.255.255.1")
        self.assertFalse(online)
        self.assertIsNone(latency)
        self.assertIn("timed out", detail.lower())


if __name__ == "__main__":
    unittest.main()
