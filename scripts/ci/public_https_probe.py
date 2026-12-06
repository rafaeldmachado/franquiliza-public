"""Check verified public HTTPS reachability, independent of API application status."""

import http.client
import socket
import ssl
import sys

HOST = "api.github.com"


def check_https(address: str, timeout: float = 15) -> int:
    # Retain certificate/hostname verification; an HTTP error still proves egress.
    context = ssl.create_default_context()
    with socket.create_connection((address, 443), timeout=timeout) as connection:
        with context.wrap_socket(connection, server_hostname=HOST) as tls:
            tls.sendall(
                b"GET / HTTP/1.1\r\nHost: api.github.com\r\n"
                b"User-Agent: FranquilizaFirewallTest/1.0\r\nConnection: close\r\n\r\n"
            )
            # Parse the complete status line instead of assuming one TLS read
            # contains it all. Public runners can receive rate-limit/error codes.
            with http.client.HTTPResponse(tls) as response:
                response.begin()
                if not 100 <= response.status <= 599:
                    raise ValueError("Invalid status from public HTTPS endpoint")
                return response.status


if __name__ == "__main__":
    status = check_https(sys.argv[1])
    print(f"Public HTTPS reached {HOST}: HTTP {status}")
