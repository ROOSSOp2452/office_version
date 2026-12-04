class SearchIndexMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        match = getattr(request, "resolver_match", None)
        if not match or match.url_name not in {"home", "about", "contact", "landing", "sitemap", "robots", "desktop_download_select", "release_history"}:
            response["X-Robots-Tag"] = "noindex, nofollow"
        return response
