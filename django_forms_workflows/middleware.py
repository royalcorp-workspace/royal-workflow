from datetime import datetime, timedelta

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone


class SignAsGMMiddleware:
    """
    Scoped temporary delegation middleware for PIC Pusat -> General Manager Sign As.

    Only switches request.user in-memory on the explicitly permitted submission
    and approval task URLs, never modifying session auth or account ownership.
    """

    MAX_SESSION_MINUTES = 30

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        ctx = request.session.get("sign_as_gm") if hasattr(request, "session") else None
        if not ctx or not getattr(request, "user", None) or not request.user.is_authenticated:
            return self.get_response(request)

        # Ensure current authenticated user matches the original PIC Pusat initiator
        if request.user.id != ctx.get("original_user_id"):
            request.session.pop("sign_as_gm", None)
            return self.get_response(request)

        # Enforce timeout
        started_str = ctx.get("started_at")
        if started_str:
            try:
                started_dt = datetime.fromisoformat(started_str)
                if timezone.is_naive(started_dt):
                    started_dt = timezone.make_aware(started_dt, timezone.get_current_timezone())
                if timezone.now() - started_dt > timedelta(minutes=self.MAX_SESSION_MINUTES):
                    request.session.pop("sign_as_gm", None)
                    messages.warning(request, "Sesi Sign As General Manager telah berakhir (timeout). Anda kembali ke akun PIC Pusat.")
                    return self.get_response(request)
            except (ValueError, TypeError):
                pass

        User = get_user_model()
        gm_user = User.objects.filter(id=ctx.get("target_gm_id"), is_active=True).first()
        if not gm_user:
            request.session.pop("sign_as_gm", None)
            return self.get_response(request)

        sub_id = ctx.get("submission_id")
        task_id = ctx.get("task_id")
        path = request.path

        # Static/media/favicon pass through without altering user
        if path.startswith("/static/") or path.startswith("/media/") or path == "/favicon.ico":
            return self.get_response(request)

        allowed_paths = {
            f"/forms/approvals/{task_id}/approve/",
            f"/forms/submissions/{sub_id}/",
            f"/forms/submissions/{sub_id}/pdf/",
            "/forms/sign-as-gm/exit/",
        }

        if path not in allowed_paths:
            messages.warning(
                request,
                "Akses Sign As General Manager hanya berlaku untuk pengajuan ini. "
                "Klik 'Kembali ke Akun PIC Pusat' jika ingin keluar.",
            )
            return redirect(reverse("forms_workflows:approve_submission", args=[task_id]))

        request._sign_as_original_user = request.user
        request.sign_as_gm = ctx
        request.user = gm_user
        if hasattr(request, "_rw_user_groups_bundle"):
            delattr(request, "_rw_user_groups_bundle")

        return self.get_response(request)
