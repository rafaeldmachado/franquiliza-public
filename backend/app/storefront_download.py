"""Download a bounded image from a previously approved HTTPS origin."""

from contextlib import closing
from http.client import HTTPException as ProtocolError, HTTPSConnection
from ipaddress import ip_address
import socket
import ssl
from time import monotonic
from urllib.parse import urlsplit

from fastapi import HTTPException

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
DOWNLOAD_TIMEOUT = 10
TLS = ssl.create_default_context()


class PublicConnection(HTTPSConnection):
    def __init__(self, hostname, address, timeout):
        super().__init__(hostname, timeout=timeout, context=TLS)
        self.address = address

    def connect(self):
        # Keep the TLS server name while connecting to the checked IP.
        peer = socket.create_connection((self.address, 443), self.timeout)
        try:
            self.sock = TLS.wrap_socket(peer, server_hostname=self.host)
        except OSError:
            peer.close()
            raise


def request_image(connection, target, deadline):
    connection.request(
        "GET",
        target,
        headers={
            "Accept": "image/jpeg, image/png, image/webp",
            "User-Agent": "FranquilizaDeploy/1.0",
        },
    )
    with connection.getresponse() as response:
        # A redirect would require another origin approval and DNS check.
        if response.status != 200:
            raise HTTPException(422, "A origem não forneceu a imagem.")
        content = bytearray()
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError()
            if connection.sock:
                connection.sock.settimeout(remaining)
            block = response.read1(65536)
            if not block:
                return content
            if len(content) + len(block) > MAX_UPLOAD_BYTES:
                raise HTTPException(413, "A imagem deve ter até 5 MB")
            content.extend(block)


def download_image(url):
    deadline = monotonic() + DOWNLOAD_TIMEOUT
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
        ):
            raise HTTPException(422, "Informe uma origem HTTPS autorizada.")
        addresses = dict.fromkeys(
            item[4][0]
            for item in socket.getaddrinfo(
                parsed.hostname, 443, type=socket.SOCK_STREAM
            )
        )
        if not addresses or not all(
            ip_address(address).is_global for address in addresses
        ):
            raise HTTPException(422, "A origem precisa usar um endereço público.")
        target = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
        for address in addresses:
            try:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    break
                with closing(
                    PublicConnection(parsed.hostname, address, remaining)
                ) as connection:
                    return request_image(connection, target, deadline)
            except (OSError, ProtocolError):
                continue
    except (OSError, ValueError, ProtocolError):
        pass
    raise HTTPException(422, "Não foi possível baixar a imagem da origem.")
