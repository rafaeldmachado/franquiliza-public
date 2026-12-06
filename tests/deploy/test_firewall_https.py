"""Public firewall probes must distinguish reachability from API rate limiting."""

import http.client
import importlib.util
import io
from pathlib import Path
import ssl
import unittest
from unittest.mock import MagicMock, patch

SOURCE = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "public_https_probe", SOURCE / "scripts/ci/public_https_probe.py"
)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class FragmentedBytes(io.RawIOBase):
    """Deliver one byte per network read, including a fragmented status line."""

    def __init__(self, value):
        self.value = bytearray(value)

    def readable(self):
        return True

    def readinto(self, target):
        if not self.value:
            return 0
        target[0] = self.value.pop(0)
        return 1


class PublicHTTPSProbeTests(unittest.TestCase):
    def response(self, wire):
        connection = MagicMock()
        tls = MagicMock()
        tls.makefile.return_value = io.BufferedReader(FragmentedBytes(wire))
        context = MagicMock()
        context.wrap_socket.return_value.__enter__.return_value = tls
        return connection, tls, context

    def test_valid_http_statuses_prove_public_egress_even_when_api_is_unavailable(self):
        for status in (200, 301, 401, 403, 429, 503):
            with self.subTest(status=status):
                connection, tls, context = self.response(
                    f"HTTP/1.1 {status} Result\r\nContent-Length: 0\r\n\r\n".encode()
                )
                with (
                    patch.object(probe.socket, "create_connection", return_value=connection) as connect,
                    patch.object(probe.ssl, "create_default_context", return_value=context),
                ):
                    self.assertEqual(probe.check_https("203.0.113.8"), status)
                connect.assert_called_once_with(("203.0.113.8", 443), timeout=15)
                context.wrap_socket.assert_called_once_with(
                    connection.__enter__.return_value, server_hostname="api.github.com"
                )
                self.assertIn(b"Host: api.github.com", tls.sendall.call_args.args[0])

    def test_garbage_and_out_of_range_statuses_still_fail(self):
        for wire in (b"not HTTP\r\n", b"HTTP/1.1 999 Invalid\r\n\r\n"):
            with self.subTest(wire=wire):
                connection, _, context = self.response(wire)
                with (
                    patch.object(probe.socket, "create_connection", return_value=connection),
                    patch.object(probe.ssl, "create_default_context", return_value=context),
                    self.assertRaises((http.client.BadStatusLine, ValueError)),
                ):
                    probe.check_https("203.0.113.8")

    def test_tls_certificate_failures_are_not_accepted_as_connectivity(self):
        connection, _, context = self.response(b"")
        context.wrap_socket.side_effect = ssl.SSLCertVerificationError("invalid certificate")
        with (
            patch.object(probe.socket, "create_connection", return_value=connection),
            patch.object(probe.ssl, "create_default_context", return_value=context),
            self.assertRaises(ssl.SSLCertVerificationError),
        ):
            probe.check_https("203.0.113.8")

    def test_network_failures_are_not_accepted(self):
        with (
            patch.object(probe.socket, "create_connection", side_effect=TimeoutError),
            self.assertRaises(TimeoutError),
        ):
            probe.check_https("203.0.113.8")
