"""Custom Bumper UI error views & middleware for Royal Workflow (403, 404, 500, 503)."""

import logging
from django.shortcuts import render

logger = logging.getLogger(__name__)

_ERROR_TEMPLATES = {
    403: "403.html",
    404: "404.html",
    500: "500.html",
    503: "503.html",
}
_EXCLUDED_PREFIXES = ("/api/", "/static/", "/media/", "/_nested_admin/", "/error/")


def custom_403(request, exception=None):
    return render(request, "403.html", status=403)


def custom_404(request, exception=None):
    return render(request, "404.html", status=404)


def custom_500(request):
    return render(request, "500.html", status=500)


def custom_503(request):
    return render(request, "503.html", status=503)


class BumperErrorPageMiddleware:
    """
    Ensure HTML error responses (403, 404, 500, 503) render the uniform
    Bumper UI even when DEBUG=True, while preserving JSON/API/AJAX responses
    and logging unhandled exceptions on the server.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        status = getattr(response, "status_code", 200)
        if status not in _ERROR_TEMPLATES:
            return response

        path = (request.path or "").lower()
        if path.startswith(_EXCLUDED_PREFIXES) or path.endswith("/data/"):
            return response
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return response
        if "text/html" not in (response.get("Content-Type") or ""):
            return response

        try:
            return render(request, _ERROR_TEMPLATES[status], status=status)
        except Exception:
            logger.exception("Failed to render Bumper UI for status %s", status)
            return response

