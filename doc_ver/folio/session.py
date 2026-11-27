import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, build_opener
import webbrowser

from .remote import NoRedirect


def credentials():
    from keyring.backends.Windows import WinVaultKeyring

    return WinVaultKeyring()


def origin(value):
    parts = urlsplit(value.strip())
    if (
        not parts.hostname
        or parts.username
        or parts.password
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or not (
            parts.scheme == "https"
            or parts.scheme == "http"
            and parts.hostname in ("127.0.0.1", "localhost", "::1")
        )
    ):
        raise ValueError("Enter an HTTPS server address or a local development server.")
    return f"{parts.scheme}://{parts.netloc}"


def exchange(server, fields):
    request = Request(server + "/api/desktop/token/", data=urlencode(fields).encode())
    with build_opener(NoRedirect()).open(request, timeout=30) as response:
        data = json.load(response)
    if "refresh_token" in data:
        credentials().set_password("Folio History", server, data["refresh_token"])
    return data


def login(server):
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    code = []

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            uri = urlsplit(self.path)
            fields = parse_qs(uri.query)
            if uri.path != "/callback" or fields.get("state") != [state] or not fields.get("code"):
                self.send_error(400)
                return
            code.append(fields["code"][0])
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"Return to Folio Desktop to continue.")

    with HTTPServer(("127.0.0.1", 0), Callback) as callback:
        callback.timeout = 1
        query = urlencode(dict(challenge=challenge, state=state, port=callback.server_port))
        webbrowser.open(server + "/desktop/authorize/?" + query)
        deadline = time.monotonic() + 180
        while not code and time.monotonic() < deadline:
            callback.handle_request()
    if not code:
        raise ValueError("Desktop sign-in timed out.")
    return exchange(server, dict(grant_type="authorization_code", code=code[0], verifier=verifier))


def access(server):
    refresh = credentials().get_password("Folio History", server)
    if not refresh:
        raise ValueError("Sign in to this server before synchronizing.")
    return exchange(server, dict(grant_type="refresh_token", refresh_token=refresh))["access_token"]


def logout(server):
    refresh = credentials().get_password("Folio History", server)
    if refresh:
        from urllib.error import HTTPError

        try:
            exchange(server, dict(grant_type="revoke", refresh_token=refresh))
        except HTTPError as error:
            if error.code != 401:
                raise
        credentials().delete_password("Folio History", server)
