from django.test import RequestFactory, SimpleTestCase, TestCase

from .accounts import client_ip, limited
from .models import LoginWindow


class ClientIPResolutionTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_direct_peer_ignores_forwarded_headers(self):
        request = self.factory.get("/", REMOTE_ADDR="198.51.100.9",
                                   HTTP_X_REAL_IP="203.0.113.44",
                                   HTTP_X_FORWARDED_FOR="203.0.113.44")
        self.assertEqual(client_ip(request), "198.51.100.9")

    def test_loopback_proxy_uses_single_valid_overwritten_real_ip(self):
        request = self.factory.get("/", REMOTE_ADDR="127.0.0.1",
                                   HTTP_X_REAL_IP="2001:0db8::1",
                                   HTTP_X_FORWARDED_FOR="198.51.100.9, 203.0.113.9")
        self.assertEqual(client_ip(request), "2001:db8::1")

    def test_malformed_proxy_and_peer_addresses_are_safe(self):
        proxied = self.factory.get("/", REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="198.51.100.1, 203.0.113.1")
        self.assertEqual(client_ip(proxied), "127.0.0.1")
        malformed = self.factory.get("/", REMOTE_ADDR="not-an-ip", HTTP_X_REAL_IP="198.51.100.1")
        self.assertEqual(client_ip(malformed), "unknown")
        self.assertEqual(client_ip(None), "unknown")


class ClientRateLimitIsolationTests(TestCase):
    def test_proxy_visitors_use_independent_rate_buckets(self):
        factory = RequestFactory()
        first = factory.post("/login/", REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="198.51.100.10")
        second = factory.post("/login/", REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="198.51.100.11")
        first_key, second_key = "ip/" + client_ip(first), "ip/" + client_ip(second)
        for _ in range(2):
            self.assertFalse(limited([first_key], 2, 10))
        self.assertTrue(limited([first_key], 2, 10))
        self.assertFalse(limited([second_key], 2, 10))
        self.assertEqual(LoginWindow.objects.count(), 2)
