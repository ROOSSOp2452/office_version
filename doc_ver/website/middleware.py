class SearchIndexMiddleware:
    INDEXABLE_NAMES = {
        "home", "about", "contact", "landing", "sitemap", "robots",
        "desktop_download_select", "release_history", "document_version_control",
        "document_comparison", "git_for_documents",
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        match = getattr(request, "resolver_match", None)
        if (match and match.url_name == "sitemap" and response.status_code == 200
                and request.method in ("GET", "HEAD")):
            response.headers.pop("X-Robots-Tag", None)
            return response
        if (response.status_code >= 400 or request.method not in ("GET", "HEAD") or not match
                or match.url_name not in self.INDEXABLE_NAMES):
            response["X-Robots-Tag"] = "noindex, nofollow"
        return response
