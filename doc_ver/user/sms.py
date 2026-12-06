"""Deliver a verification message to the configured organization's SMS gateway."""
import json
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def deliver(number, code):
    url = settings.SMS_GATEWAY_URL
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ImproperlyConfigured("Configure an HTTPS SMS gateway.")
    payload = json.dumps({"to": number, "message": f"Your Doc-Ver verification code is {code}. It expires in 10 minutes."})
    request = Request(url, data=payload.encode(), headers={"Content-Type": "application/json",
                      "Authorization": "Bearer " + settings.SMS_GATEWAY_TOKEN})
    with build_opener(NoRedirect()).open(request, timeout=10) as response:
        if not 200 <= response.status < 300:
            raise OSError("SMS gateway rejected delivery.")
