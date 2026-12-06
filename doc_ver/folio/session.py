import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
from queue import Empty, Queue
import secrets
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, build_opener
import webbrowser

from .remote import NoRedirect


def credentials():
    if sys.platform == "win32":
        from keyring.backends.Windows import WinVaultKeyring

        return WinVaultKeyring()
    from keyring.backends.SecretService import Keyring

    return Keyring()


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
        credentials().set_password("Doc-Ver", server, data["refresh_token"])
    return data


def refresh_token(server):
    vault = credentials()
    refresh = vault.get_password("Doc-Ver", server)
    if not refresh:
        refresh = vault.get_password("Folio History", server)
        if refresh:
            vault.set_password("Doc-Ver", server, refresh)
            vault.delete_password("Folio History", server)
    return refresh


def login(server, register=False):
    server = origin(server)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    codes = Queue()

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            uri = urlsplit(self.path)
            fields = parse_qs(uri.query)
            if uri.path != "/callback" or fields.get("state") != [state] or not fields.get("code"):
                self.send_error(400)
                return
            codes.put(fields["code"][0])
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(
                b'<!doctype html><html lang="en"><meta charset="utf-8"><title>Doc-Ver</title>'
                b'<meta name="viewport" content="width=device-width,initial-scale=1">'
                b'<style>body{font:16px/1.6 Segoe UI,sans-serif;background:#f6f8fa;color:#24292f;display:grid;place-items:center;min-height:90vh}'
                b'main{max-width:420px;padding:40px;border:1px solid #d0d7de;border-radius:12px;background:white}a{color:#0969da}</style>'
                b'<main><p>Doc-Ver</p><h1>Continue in Doc-Ver</h1><p>Your authorization was received. '
                b'The application will finish signing in. You can close this tab.</p>'
                b'<a href="docver://open">Open Doc-Ver</a></main></html>'
            )

    with ThreadingHTTPServer(("127.0.0.1", 0), Callback) as callback:
        query = urlencode(dict(challenge=challenge, state=state, port=callback.server_port))
        listener = Thread(target=callback.serve_forever, daemon=True)
        listener.start()
        try:
            destination = "/desktop/authorize/?" + query
            if register:
                destination = "/register/?" + urlencode({"next": destination})
            if not webbrowser.open(server + destination):
                raise ValueError("Could not open the browser. Check your default browser and start sign-in again.")
            code = codes.get(timeout=180)
        except Empty:
            raise ValueError("Desktop sign-in timed out. Start sign-in again in Doc-Ver.") from None
        finally:
            callback.shutdown()
            listener.join()
    return exchange(server, dict(grant_type="authorization_code", code=code, verifier=verifier))


def saved_identity(server, username, email):
    refresh = refresh_token(server)
    if not refresh:
        return {}
    if username and email:
        return {"username": username, "email": email}
    # Older installations did not cache the account email.
    try:
        return exchange(server, dict(grant_type="refresh_token", refresh_token=refresh))
    except HTTPError as error:
        if error.code == 401:
            return {}
        raise


def access(server):
    refresh = refresh_token(server)
    if not refresh:
        raise ValueError("Sign in to this server before synchronizing.")
    return exchange(server, dict(grant_type="refresh_token", refresh_token=refresh))["access_token"]


def logout(server):
    refresh = refresh_token(server)
    if refresh:
        try:
            exchange(server, dict(grant_type="revoke", refresh_token=refresh))
        except HTTPError as error:
            if error.code != 401:
                raise
        credentials().delete_password("Doc-Ver", server)
