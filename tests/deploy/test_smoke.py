import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import urllib.error

SOURCE = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("deployment_smoke", SOURCE / "scripts/deploy/smoke.py")
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)
SHA = "a" * 40


class Response(io.BytesIO):
    status = 200

    def __init__(self, body, headers=None):
        super().__init__(json.dumps(body).encode())
        self.headers = headers or {}


class PublicSmokeTests(unittest.TestCase):
    def request(self, request, timeout):
        if request.get_header("User-agent") != "FranquilizaDeploy/1.0":
            raise urllib.error.HTTPError(request.full_url, 403, "Cloudflare 1010", {}, None)
        if request.full_url.endswith("/health"):
            return Response(dict(release=SHA))
        if request.full_url == "https://app.example.com/":
            return Response({}, {"X-Franquiliza-Release": SHA})
        if request.full_url.endswith("openid-configuration"):
            return Response(dict(issuer="https://auth.example.com/realms/franquiliza"))
        raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)

    def test_public_checks_identify_client_and_still_require_anonymous_denial(self):
        with patch.object(smoke.urllib.request, "urlopen", side_effect=self.request) as open_url:
            smoke.check("https://app.example.com", "https://auth.example.com", SHA)
            self.assertEqual(open_url.call_count, 4)

    def test_bad_frontend_release_still_fails(self):
        def request(req, timeout):
            if req.full_url == "https://app.example.com/":
                return Response({}, {"X-Franquiliza-Release": "wrong"})
            return self.request(req, timeout)
        with patch.object(smoke.urllib.request, "urlopen", side_effect=request):
            with self.assertRaisesRegex(AssertionError, "Wrong frontend release"):
                smoke.check("https://app.example.com", "https://auth.example.com", SHA)
