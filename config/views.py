"""
Views for main application and overrides for django_forms_workflows.
"""
from django.contrib.auth.decorators import login_required
from django.db import models
from django.http import JsonResponse
from django.shortcuts import render, redirect
from django.utils import timezone
from django_forms_workflows.models import (
    FormDefinition,
    FormSubmission,
    FormField,
    ApprovalTask,
)
from django_forms_workflows.views import (
    _build_grouped_forms,
    _get_accessible_category_pks,
    form_submit as upstream_form_submit,
)
from django_forms_workflows.forms import DynamicForm

# Configure DynamicForm to disable crispy's outer <form> wrapper and default buttons,
# allowing templates to render the semantic <form> container with unified action buttons.
_orig_dynamic_form_init = DynamicForm.__init__

def _patched_dynamic_form_init(self, *args, **kwargs):
    _orig_dynamic_form_init(self, *args, **kwargs)
    if hasattr(self, 'helper') and self.helper:
        self.helper.form_tag = False
        if hasattr(self.helper, 'layout') and hasattr(self.helper.layout, 'fields'):
            self.helper.layout.fields = [
                elem for elem in self.helper.layout.fields
                if not (hasattr(elem, 'css_class') and 'mt-4' in getattr(elem, 'css_class', ''))
            ]

DynamicForm.__init__ = _patched_dynamic_form_init


@login_required
def custom_form_list(request):
    """
    Enhanced form list view with comprehensive search filtering:
    Q(name__icontains=q) | Q(description__icontains=q) | Q(category__name__icontains=q).
    """
    if request.user.is_staff or request.user.is_superuser:
        forms = FormDefinition.objects.filter(
            is_active=True, is_listed=True
        ).select_related("category")
        if not request.user.is_superuser:
            from django_forms_workflows.utils import RESTRICTED_INITIATOR_SLUGS, user_can_initiate_form
            accessible_cat_pks = _get_accessible_category_pks(request.user)
            forms = forms.filter(
                models.Q(category__isnull=True)
                | models.Q(category_id__in=accessible_cat_pks)
            )
            for restricted_slug in RESTRICTED_INITIATOR_SLUGS:
                r_fd = FormDefinition.objects.filter(slug=restricted_slug).first()
                if r_fd and not user_can_initiate_form(request.user, r_fd):
                    forms = forms.exclude(slug=restricted_slug)
    else:
        from django_forms_workflows.utils import RESTRICTED_INITIATOR_SLUGS, user_can_initiate_form
        user_groups = request.user.groups.all()
        accessible_cat_pks = _get_accessible_category_pks(request.user)
        forms = (
            FormDefinition.objects.filter(is_active=True, is_listed=True)
            .annotate(
                submit_group_count=models.Count("submit_groups", distinct=True),
                view_group_count=models.Count("view_groups", distinct=True),
            )
            .filter(
                models.Q(view_groups__in=user_groups) | models.Q(view_group_count=0)
            )
            .filter(
                models.Q(submit_groups__in=user_groups) | models.Q(submit_group_count=0)
            )
            .filter(
                models.Q(category__isnull=True)
                | models.Q(category_id__in=accessible_cat_pks)
            )
            .distinct()
            .select_related("category")
        )
        for restricted_slug in RESTRICTED_INITIATOR_SLUGS:
            r_fd = FormDefinition.objects.filter(slug=restricted_slug).first()
            if r_fd and not user_can_initiate_form(request.user, r_fd):
                forms = forms.exclude(slug=restricted_slug)

    # Capture search query parameter
    q = (request.GET.get("q") or request.GET.get("search") or "").strip()
    if q:
        forms = forms.filter(
            models.Q(name__icontains=q)
            | models.Q(description__icontains=q)
            | models.Q(category__name__icontains=q)
        )

    grouped_forms = _build_grouped_forms(forms)

    return render(
        request,
        "django_forms_workflows/form_list.html",
        {
            "forms": forms,
            "grouped_forms": grouped_forms,
            "search_query": q,
            "q": q,
        },
    )


def custom_form_submit(request, slug):
    """
    Enhanced form submission view supporting both standard POST and action="draft"/"submit"
    from the unified button bar, plus auto-numbering for permohonan-kontrak.
    """
    import datetime

    if request.method == "POST":
        post = request.POST.copy()
        action = post.get("action")
        if action == "draft" and "save_draft" not in post:
            post["save_draft"] = "Save Draft"

        if slug == "permohonan-kontrak":
            ep = getattr(request.user, "employee_profile", None)
            if ep:
                if not post.get("cabang") and ep.branch:
                    post["cabang"] = ep.branch
                if not post.get("perusahaan") and ep.company:
                    post["perusahaan"] = ep.company
            today = datetime.date.today()
            current_spk = post.get("nomor_spk", "").strip()
            if not current_spk or "OTOMATIS" in current_spk.upper() or current_spk.startswith("AUTO-") or "{" in current_spk or current_spk.startswith("SPK-") or "No." in current_spk or "/SK-" not in current_spk:
                from django_forms_workflows.company_profiles import format_official_spk_number, get_next_spk_sequence, resolve_company_profile
                comp_prof = resolve_company_profile(
                    form_data={"cabang": post.get("cabang"), "brand": post.get("brand"), "perusahaan": post.get("perusahaan")},
                    user=request.user,
                )
                perusahaan_val = post.get("perusahaan") or comp_prof.get("display_name", "PT Anugrah Cemerlang Abadi")
                brand_val = post.get("brand") or "Lady Americana"
                cabang_val = post.get("cabang") or (ep.branch if ep else "PUSAT")
                seq = get_next_spk_sequence(
                    cabang=cabang_val,
                    brand=brand_val,
                    perusahaan=perusahaan_val,
                    year=today.year,
                    form_slug="permohonan-kontrak",
                    company_profile=comp_prof,
                )
                post["nomor_spk"] = format_official_spk_number(
                    nomor=seq,
                    brand=brand_val,
                    cabang=cabang_val,
                    date_val=today,
                    company_profile=comp_prof,
                    perusahaan=perusahaan_val,
                )

            if not post.get("kota_penandatanganan"):
                from django_forms_workflows.views import resolve_default_signing_city
                post["kota_penandatanganan"] = resolve_default_signing_city(
                    user=request.user,
                    branch=post.get("cabang"),
                    company=post.get("perusahaan"),
                )

        request.POST = post

    response = upstream_form_submit(request, slug)

    if slug == "permohonan-kontrak" and request.method == "POST":
        latest = FormSubmission.objects.filter(form_definition__slug="permohonan-kontrak").order_by("-id").first()
        if latest and latest.form_data:
            updated = False
            spk = str(latest.form_data.get("nomor_spk") or "").strip()
            if not spk or "OTOMATIS" in spk.upper() or spk.startswith("AUTO-") or "{" in spk or spk.startswith("SPK-") or "No." in spk or "/SK-" not in spk:
                from django_forms_workflows.company_profiles import format_official_spk_number, get_next_spk_sequence, resolve_company_profile
                comp_prof = resolve_company_profile(
                    form_data=latest.form_data,
                    user=latest.submitter,
                )
                perusahaan_val = latest.form_data.get("perusahaan") or comp_prof.get("display_name", "PT Anugrah Cemerlang Abadi")
                brand_val = latest.form_data.get("brand") or "Lady Americana"
                cabang_val = latest.form_data.get("cabang") or "PUSAT"
                tgl = latest.submitted_at.date() if latest.submitted_at else datetime.date.today()
                seq = get_next_spk_sequence(
                    cabang=cabang_val,
                    brand=brand_val,
                    perusahaan=perusahaan_val,
                    year=tgl.year,
                    form_slug="permohonan-kontrak",
                    exclude_submission_id=latest.id,
                    company_profile=comp_prof,
                )
                latest.form_data["nomor_spk"] = format_official_spk_number(
                    nomor=seq,
                    brand=brand_val,
                    cabang=cabang_val,
                    date_val=tgl,
                    company_profile=comp_prof,
                    perusahaan=perusahaan_val,
                )
                updated = True

            if not latest.form_data.get("kota_penandatanganan"):
                from django_forms_workflows.views import resolve_default_signing_city
                latest.form_data["kota_penandatanganan"] = resolve_default_signing_city(
                    user=latest.submitter,
                    branch=latest.form_data.get("cabang"),
                    company=latest.form_data.get("perusahaan"),
                )
                updated = True

            if updated:
                latest.save(update_fields=["form_data"])

        is_rev = bool(request.POST.get("revision_id") or request.POST.get("revision"))
        # Ensure post-submission redirect ALWAYS routes directly to the Kontrak Toko submission hub,
        # unless it is a revision resubmit which redirects to submission_detail.
        if not is_rev and hasattr(response, "status_code") and response.status_code in (301, 302):
            return redirect("/forms/permohonan-kontrak/")

    return response


@login_required
def custom_my_submissions(request):
    """
    Route My Submissions to an authorized submission hub for initiators,
    or to Approval Inbox for approver-only users.
    """
    from django_forms_workflows.models import StageApprovalGroup
    from django_forms_workflows.utils import RESTRICTED_INITIATOR_SLUGS, user_can_initiate_form

    for target_slug in RESTRICTED_INITIATOR_SLUGS:
        fd = FormDefinition.objects.filter(slug=target_slug, is_active=True).first()
        if fd and user_can_initiate_form(request.user, fd):
            return redirect(f"/forms/{target_slug}/")

    user_groups = request.user.groups.all()
    is_approver = (
        request.user.is_staff
        or ApprovalTask.objects.filter(
            models.Q(assigned_to=request.user) | models.Q(assigned_group__in=user_groups)
        )
        .exclude(
            workflow_stage__order=5,
            submission__form_definition__slug="pengajuan-biaya",
        )
        .exists()
        or StageApprovalGroup.objects.filter(group__in=user_groups)
        .exclude(
            stage__order=5,
            stage__workflow__form_definition__slug="pengajuan-biaya",
        )
        .exists()
    )
    if is_approver:
        return redirect("forms_workflows:approval_inbox")
    return redirect("forms_workflows:form_list")


@login_required
def custom_my_submissions_ajax(request):
    """
    Server-side DataTables JSON for My Submissions with status filtering,
    active workflow step/assignee info, and clean enterprise action buttons.
    """
    import re
    from django.http import JsonResponse
    from django.urls import reverse
    from django.utils.html import escape
    from django_forms_workflows.models import FormSubmission, FormField, ApprovalTask
    from django_forms_workflows.views import _dt_params, _cat_html

    draw, start, length, search, col_name, order_dir = _dt_params(request)
    params = request.POST if request.method == "POST" else request.GET
    status_filter = params.get("status", "").strip().lower()
    category_slug = params.get("category", "").strip()

    user_groups = request.user.groups.all()
    privileged_form_ids = (
        FormDefinition.objects.filter(
            models.Q(reviewer_groups__in=user_groups)
            | models.Q(admin_groups__in=user_groups)
        )
        .values_list("id", flat=True)
        .distinct()
    )
    qs = FormSubmission.objects.filter(
        models.Q(submitter=request.user)
        | models.Q(
            form_definition__in=privileged_form_ids,
            status__in=[
                "submitted",
                "pending_approval",
                "needs_revision",
                "approved",
                "rejected",
                "withdrawn",
            ],
        )
    ).distinct()

    records_total = qs.count()

    # Filter by status
    if status_filter == "draft":
        qs = qs.filter(status="draft")
    elif status_filter == "pending":
        qs = qs.filter(status__in=["submitted", "pending_approval"])
    elif status_filter == "approved":
        qs = qs.filter(status="approved")
    elif status_filter == "rejected":
        qs = qs.filter(status="rejected")
    elif status_filter in ("needs_revision", "revisi"):
        qs = qs.filter(status="needs_revision")
    elif status_filter and status_filter != "all":
        qs = qs.filter(status=status_filter)

    # Filter by category
    if category_slug:
        qs = qs.filter(form_definition__category__slug=category_slug)

    # Search
    if search:
        qs = qs.filter(
            models.Q(id__icontains=search)
            | models.Q(form_definition__name__icontains=search)
            | models.Q(form_definition__category__name__icontains=search)
            | models.Q(status__icontains=search)
            | models.Q(current_step__icontains=search)
        )

    records_filtered = qs.count()

    # Ordering
    sort_map = {
        "id": "id",
        "form": "form_definition__name",
        "status": "status",
        "submitted_at": "submitted_at",
    }
    order_field = sort_map.get(col_name, "submitted_at")
    prefix = "" if order_dir == "asc" else "-"
    qs = qs.order_by(f"{prefix}{order_field}", "-id")

    page_qs = qs.select_related(
        "form_definition__category"
    ).prefetch_related(
        "form_definition__workflows",
        "approval_tasks__assigned_to",
        "approval_tasks__assigned_group",
        "approval_tasks__workflow_stage",
        "signing_tokens",
    )[start : start + length]

    data = []
    for sub in page_qs:
        wf = getattr(sub.form_definition, "workflow", None)
        can_exp = wf and wf.allow_bulk_export
        det_url = reverse("forms_workflows:submission_detail", args=[sub.id])
        cat = getattr(sub.form_definition, "category", None)
        tokens = sorted(
            list(sub.signing_tokens.all()),
            key=lambda tk: tk.created_at,
            reverse=True,
        )
        latest_tok = tokens[0] if tokens else None
        has_newer_internal_rev = any(
            t.status in ("returned", "needs_revision", "rejected")
            and t.completed_by_id is not None
            and (not latest_tok or (t.completed_at and t.completed_at >= latest_tok.created_at))
            for t in sub.approval_tasks.all()
        )
        is_toko_revision = bool(
            sub.status == "needs_revision"
            and sub.form_definition
            and sub.form_definition.slug == "permohonan-kontrak"
            and latest_tok
            and latest_tok.status == "rejected"
            and not has_newer_internal_rev
        )

        # Action Buttons: Solid dark neutral primary action (btn btn-sm btn-dark) + standard outline secondary action (btn btn-sm btn-outline-secondary)
        actions_parts = []
        if sub.status == "draft":
            submit_url = reverse("forms_workflows:form_submit", args=[sub.form_definition.slug]) + f"?draft_id={sub.id}"
            discard_url = reverse("forms_workflows:discard_draft", args=[sub.id])
            actions_parts.append(
                f'<a href="{submit_url}" class="btn btn-sm btn-dark"><i class="bi bi-pencil me-1"></i>Continue</a>'
            )
            actions_parts.append(
                f'<a href="{discard_url}" class="btn btn-sm btn-outline-secondary"><i class="bi bi-trash3 me-1"></i>Discard</a>'
            )
        elif sub.status in ("submitted", "pending_approval"):
            actions_parts.append(
                f'<a href="{det_url}" class="btn btn-sm btn-dark"><i class="bi bi-eye me-1"></i>View</a>'
            )
            if sub.form_definition.allow_withdrawal:
                withdraw_url = reverse("forms_workflows:withdraw_submission", args=[sub.id])
                actions_parts.append(
                    f'<a href="{withdraw_url}" class="btn btn-sm btn-outline-secondary"><i class="bi bi-x-circle me-1"></i>Withdraw</a>'
                )
        elif sub.status == "needs_revision":
            if is_toko_revision:
                toko_label = escape(latest_tok.signer_name or (sub.form_data or {}).get("nama_toko") or "Mitra Toko")
                current_step_text = f'<span class="text-dark small fw-medium"><i class="bi bi-arrow-return-left me-1"></i>Revisi Diminta Toko ({toko_label})</span>'
            else:
                current_step_text = '<span class="text-dark small fw-medium"><i class="bi bi-pencil-square me-1"></i>Menunggu Perbaikan Pengaju</span>'
        elif sub.status == "approved":
            actions_parts.append(
                f'<a href="{det_url}" class="btn btn-sm btn-dark"><i class="bi bi-eye me-1"></i>View</a>'
            )
            pdf_gen = sub.form_definition.pdf_generation
            if pdf_gen in ("anytime", "post_approval"):
                pdf_url = reverse("forms_workflows:submission_pdf", args=[sub.id])
                actions_parts.append(
                    f'<a href="{pdf_url}" target="_blank" class="btn btn-sm btn-outline-secondary"><i class="bi bi-file-earmark-pdf me-1"></i>PDF</a>'
                )
        elif sub.status in ("rejected", "withdrawn"):
            actions_parts.append(
                f'<a href="{det_url}" class="btn btn-sm btn-dark"><i class="bi bi-eye me-1"></i>View</a>'
            )
            if sub.form_definition.allow_resubmit:
                resubmit_url = reverse("forms_workflows:resubmit_submission", args=[sub.id])
                actions_parts.append(
                    f'<a href="{resubmit_url}" class="btn btn-sm btn-outline-secondary"><i class="bi bi-arrow-repeat me-1"></i>Resubmit</a>'
                )
        elif sub.status == "needs_revision":
            actions_parts.append(
                f'<a href="{det_url}" class="btn btn-sm btn-dark"><i class="bi bi-eye me-1"></i>View</a>'
            )
            if sub.submitter == request.user:
                rev_url = reverse("forms_workflows:form_submit", args=[sub.form_definition.slug]) + f"?revision={sub.id}"
                actions_parts.append(
                    f'<a href="{rev_url}" class="btn btn-sm btn-warning text-dark fw-semibold"><i class="bi bi-pencil-square me-1"></i>Perbaiki</a>'
                )
        else:
            actions_parts.append(
                f'<a href="{det_url}" class="btn btn-sm btn-dark"><i class="bi bi-eye me-1"></i>View</a>'
            )

        # Current step / assignee display
        current_step_text = "—"
        if sub.status == "draft":
            current_step_text = '<span class="text-muted small">Draft (Not submitted)</span>'
        elif sub.status in ("submitted", "pending_approval"):
            active_task = next((t for t in sub.approval_tasks.all() if t.status == "pending"), None)
            if active_task:
                assignee = (
                    active_task.assigned_to.get_full_name() or active_task.assigned_to.username
                    if active_task.assigned_to
                    else (active_task.assigned_group.name if active_task.assigned_group else "Unassigned")
                )
                step_name = active_task.display_label
                step_name = re.sub(r'^(Step \d+:\s*)(Step \d+:\s*)+', r'\1', step_name)
                current_step_text = (
                    f'<div class="d-flex flex-column py-0.5">'
                    f'<span class="text-dark fw-medium" style="font-size: 13px;">{escape(step_name)}</span>'
                    f'<span class="text-muted small mt-0.5" style="font-size: 12px;"><i class="bi bi-person-badge me-1"></i>{escape(assignee)}</span>'
                    f'</div>'
                )
            elif sub.current_step:
                current_step_text = f'<span class="text-dark fw-medium" style="font-size: 13px;">{escape(sub.current_step)}</span>'
            else:
                current_step_text = '<span class="text-secondary small">Pending Review</span>'
        elif sub.status == "needs_revision":
            if is_toko_revision:
                toko_label = escape(latest_tok.signer_name or (sub.form_data or {}).get("nama_toko") or "Mitra Toko")
                current_step_text = f'<span class="text-dark small fw-medium"><i class="bi bi-arrow-return-left me-1"></i>Revisi Diminta Toko ({toko_label})</span>'
            else:
                current_step_text = '<span class="text-dark small fw-medium"><i class="bi bi-pencil-square me-1"></i>Menunggu Perbaikan Pengaju</span>'
        elif sub.status == "approved":
            current_step_text = '<span class="text-success small fw-medium"><i class="bi bi-check-circle me-1"></i>Workflow Completed</span>'
        elif sub.status == "rejected":
            current_step_text = '<span class="text-danger small fw-medium"><i class="bi bi-x-circle me-1"></i>Request Rejected</span>'
        elif sub.status == "withdrawn":
            current_step_text = '<span class="text-muted small"><i class="bi bi-dash-circle me-1"></i>Request Withdrawn</span>'

        # Status badge
        # Standard pill badge: flat light background, thin border, dark legible text
        status_badges = {
            "draft": '<span class="badge-status-pill badge-status-draft">Draft</span>',
            "submitted": '<span class="badge-status-pill badge-status-submitted">Submitted</span>',
            "pending_approval": '<span class="badge-status-pill badge-status-pending">Pending Approval</span>',
            "needs_revision": (
                '<span class="badge-status-pill badge-status-revisi">Revisi Diminta Toko</span>'
                if is_toko_revision
                else '<span class="badge-status-pill badge-status-revisi">Needs Revision</span>'
            ),
            "approved": '<span class="badge-status-pill badge-status-approved">Approved</span>',
            "rejected": '<span class="badge-status-pill badge-status-rejected">Rejected</span>',
            "withdrawn": '<span class="badge-status-pill badge-status-withdrawn">Withdrawn</span>',
        }
        status_html = status_badges.get(
            sub.status,
            f'<span class="badge-status-pill badge-status-draft">{escape(sub.status.title())}</span>'
        )

        submitted_html = (
            timezone.localtime(sub.submitted_at).strftime("%Y-%m-%d %H:%M")
            if sub.submitted_at
            else "—"
        )

        row = {
            "DT_RowId": f"row_{sub.id}",
            "checkbox": (
                f'<input type="checkbox" name="submission_ids" value="{sub.id}" class="form-check-input export-check">'
                if can_exp
                else ""
            ),
            "id": str(sub.id),
            "form": escape(sub.form_definition.name),
            "category": _cat_html(cat),
            "current_step": current_step_text,
            "status": status_html,
            "submitted_at": submitted_html,
            "actions": f'<div class="d-inline-flex align-items-center justify-content-end gap-2 text-nowrap">{" ".join(actions_parts)}</div>',
        }
        data.append(row)

    return JsonResponse(
        {
            "draw": draw,
            "recordsTotal": records_total,
            "recordsFiltered": records_filtered,
            "data": data,
        }
    )


@login_required
def toggle_notification_preference(request):
    """
    API endpoint to toggle user email notifications preference via background AJAX.
    """
    import json
    from django_forms_workflows.models import UserNotificationPreference, NotificationRule

    if request.method == "POST":
        try:
            body = json.loads(request.body.decode("utf-8")) if request.body else {}
        except Exception:
            body = request.POST

        enabled = body.get("enabled")
        if isinstance(enabled, str):
            enabled = enabled.lower() in ("true", "1", "yes", "on")
        elif not isinstance(enabled, bool):
            enabled = True

        request.session["notifications_enabled"] = enabled

        if enabled:
            # Unmute: clear muted preferences for current user
            UserNotificationPreference.objects.filter(user=request.user).delete()
        else:
            # Mute: mark notification rules as muted for current user
            all_rules = NotificationRule.objects.all()
            for rule in all_rules:
                UserNotificationPreference.objects.update_or_create(
                    user=request.user,
                    rule=rule,
                    defaults={"muted": True},
                )

        return JsonResponse({"success": True, "enabled": enabled})

    # GET returns current status
    is_muted = UserNotificationPreference.objects.filter(user=request.user, muted=True).exists()
    current_enabled = request.session.get("notifications_enabled", not is_muted)
    return JsonResponse({"success": True, "enabled": current_enabled})


def _normalize_jde_address(alamat: str) -> str:
    """
    Normalisasi format alamat JDE:
    Mengubah pemisah tanda hubung (– atau - yang diapit spasi) menjadi tanda koma standar ', '.
    Contoh: 'JL. JEND. SUDIRMAN NO. 510 CIROYOM – ANDIR – BANDUNG'
         -> 'JL. JEND. SUDIRMAN NO. 510 CIROYOM, ANDIR, BANDUNG'
    """
    if not alamat:
        return ""
    import re
    cleaned = re.sub(r'\s*[\u2013\u2014\-]\s*', ', ', str(alamat))
    cleaned = re.sub(r',\s*,+', ',', cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip(', ')
    return cleaned


def _extract_city_from_address(alamat: str) -> str:
    """
    Ekstrak kota dari segmen terakhir alamat toko JDE.
    Contoh: '... CIROYOM – ANDIR – BANDUNG' -> 'Bandung'
    """
    if not alamat:
        return ""
    import re
    # Split by en-dash, em-dash, hyphen, or comma
    parts = re.split(r'[\u2013\u2014\-,]+', str(alamat))
    if parts:
        candidate = parts[-1].strip()
        candidate = re.sub(r'^\s*(KOTA|KABUPATEN|KAB\.)\s*', '', candidate, flags=re.IGNORECASE)
        candidate = re.sub(r'\s*\d{5}\s*$', '', candidate).strip()
        if len(candidate) >= 3:
            return candidate.title()
    return ""


def jde_customer_lookup(request):
    """
    Live API endpoint proxy for JDE Orchestrator customer lookup (/api/lookup/jde-customer/).
    Connects to JDE Orchestrator REST service (Get_Customer) with caching and graceful fallbacks.
    """
    import re
    import requests
    from django.conf import settings
    from django.core.cache import cache

    code = (
        request.GET.get("code")
        or request.GET.get("q")
        or request.GET.get("search")
        or request.GET.get("value")
        or ""
    ).strip()

    if not code:
        return JsonResponse({
            "success": False,
            "message": "Kode customer wajib diisi.",
        }, status=400)

    # 1. Cek layer cache terlebih dahulu
    cache_key = f"jde_customer_{code}"
    cached_customer = cache.get(cache_key)
    if cached_customer:
        return JsonResponse({
            "success": True,
            "found": True,
            "cached": True,
            "customer": cached_customer,
            "data": cached_customer,
        })

    # 2. Panggilan HTTP ke JDE Orchestrator
    jde_url = getattr(settings, 'JDE_ORCHESTRATOR_URL', 'http://192.215.215.99:9282/jderest/v3/orchestrator/Get_Customer')
    jde_user = getattr(settings, 'JDE_USERNAME', 'UDO')
    jde_pass = getattr(settings, 'JDE_PASSWORD', 'udoroyal')
    jde_env = getattr(settings, 'JDE_ENVIRONMENT', 'JPY920')
    jde_role = getattr(settings, 'JDE_ROLE', '*ALL')
    jde_timeout = getattr(settings, 'JDE_API_TIMEOUT', 10)
    jde_cache_timeout = getattr(settings, 'JDE_CACHE_TIMEOUT', 600)

    payload = {
        "username": jde_user,
        "password": jde_pass,
        "environment": jde_env,
        "role": jde_role,
        "CustomerCode": code,
    }

    try:
        resp = requests.post(
            jde_url,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=jde_timeout,
        )

        if resp.status_code == 200:
            jde_data = resp.json()

            # Verifikasi apakah JDE mengembalikan error payload atau data kosong
            if jde_data.get("status") == "ERROR" or (not jde_data.get("nama_toko") and not jde_data.get("alamat_lengkap")):
                return JsonResponse({
                    "success": False,
                    "found": False,
                    "message": f"Customer JDE dengan kode '{code}' tidak ditemukan.",
                }, status=404)

            raw_alamat = jde_data.get("alamat_lengkap") or ""
            normalized_alamat = _normalize_jde_address(raw_alamat)
            extracted_city = _extract_city_from_address(raw_alamat)

            # Parse payment terms (misal '045' -> 45)
            raw_top = jde_data.get("payment_terms") or ""
            top_days = None
            top_digits = re.sub(r'\D', '', str(raw_top))
            if top_digits:
                try:
                    top_days = int(top_digits)
                except ValueError:
                    top_days = None

            # Parse nama_pemilik, email, dan nik dari JDE
            raw_nama_pemilik = str(jde_data.get("nama_pemilik") or "").strip()
            nama_pemilik = "" if raw_nama_pemilik in ("", "-", "—") else raw_nama_pemilik

            raw_email = str(jde_data.get("email") or "").strip().lower()
            email = "" if raw_email in ("", "-", "—") else raw_email

            raw_nik = str(jde_data.get("nik") or jde_data.get("nomor_nik") or "").strip()
            nik_digits = re.sub(r'\D', '', raw_nik)
            nik = nik_digits if len(nik_digits) == 16 else (nik_digits if nik_digits else "")

            raw_nama_parent = str(
                jde_data.get("nama_toko_parent")
                or jde_data.get("nama_parent")
                or jde_data.get("parent_name")
                or jde_data.get("parent_customer")
                or ""
            ).strip()
            nama_toko_parent = "" if raw_nama_parent in ("", "-", "—") else raw_nama_parent

            raw_address_number = str(
                jde_data.get("address_number")
                or jde_data.get("an8")
                or jde_data.get("kode_customer")
                or code
            ).strip()

            customer = {
                "customer_code": jde_data.get("kode_customer") or code,
                "kode_customer": jde_data.get("kode_customer") or code,
                "address_number": raw_address_number,
                "nama_customer": jde_data.get("nama_customer") or jde_data.get("nama_toko") or "",
                "nama_toko": jde_data.get("nama_toko") or "",
                "nama_toko_parent": nama_toko_parent,
                "nama_pemilik": nama_pemilik,
                "alamat_lengkap": normalized_alamat,
                "alamat_toko": normalized_alamat,
                "raw_alamat": raw_alamat,
                "no_telepon": jde_data.get("no_telepon") or "",
                "npwp": jde_data.get("npwp") or "",
                "nomor_npwp": jde_data.get("npwp") or "",
                "status_npwp": jde_data.get("status_npwp") or "",
                "payment_terms": raw_top,
                "top_days": top_days,
                "kota": extracted_city,
                "nik": nik,
                "nomor_nik": nik,
                "email": email,
            }

            # Simpan ke cache
            cache.set(cache_key, customer, timeout=jde_cache_timeout)

            return JsonResponse({
                "success": True,
                "found": True,
                "customer": customer,
                "data": customer,
            })

        elif resp.status_code == 500:
            return JsonResponse({
                "success": False,
                "found": False,
                "message": f"Customer JDE dengan kode '{code}' tidak ditemukan.",
            }, status=404)

        else:
            return JsonResponse({
                "success": False,
                "found": False,
                "message": f"Layanan JDE mengembalikan status HTTP {resp.status_code}.",
            }, status=resp.status_code)

    except requests.Timeout:
        return JsonResponse({
            "success": False,
            "found": False,
            "error": "timeout",
            "message": "Koneksi ke JDE Orchestrator melebihi batas waktu (timeout). Silakan coba lagi.",
        }, status=504)

    except requests.ConnectionError:
        # Fallback ke mock data jika dalam environment development/offline
        mock_fallback = {
            "100107": {
                "kode_customer": "100107",
                "nama_customer": "Yudi Cahyadi",
                "nama_toko": "Yudi Cahyadi",
                "nama_toko_parent": "",
                "npwp": "000000000000000",
                "status_npwp": "Valid",
                "payment_terms": "045",
                "alamat_lengkap": "Jl. Dayeuh Kolot Bandung",
                "no_telepon": "6285860313007",
                "nik": "3204321002760002",
                "nama_pemilik": "Yudi Cahyadi",
                "email": "yudiaman37@gmail.com",
            },
            "100228": {
                "kode_customer": "100228",
                "nama_customer": "VERONICA SB ( GAYA ABADI )",
                "nama_toko": "VERONICA SB ( GAYA ABADI )",
                "nama_toko_parent": "GAYA ABADI GROUP",
                "npwp": "094389459428000",
                "status_npwp": "Valid",
                "payment_terms": "045",
                "alamat_lengkap": "JL. JEND. SUDIRMAN NO. 510 CIROYOM – ANDIR – BANDUNG",
                "no_telepon": "6285220031919",
                "nik": "",
                "nama_pemilik": "Veronica SB",
                "email": "",
            }
        }
        if code in mock_fallback:
            mf = mock_fallback[code]
            raw_alamat = mf.get("alamat_lengkap", "")
            normalized_alamat = _normalize_jde_address(raw_alamat)

            raw_nama_pemilik = str(mf.get("nama_pemilik") or "").strip()
            nama_pemilik = "" if raw_nama_pemilik in ("", "-", "—") else raw_nama_pemilik

            raw_email = str(mf.get("email") or "").strip().lower()
            email = "" if raw_email in ("", "-", "—") else raw_email

            raw_nik = str(mf.get("nik") or mf.get("nomor_nik") or "").strip()
            nik_digits = re.sub(r'\D', '', raw_nik)
            nik = nik_digits if len(nik_digits) == 16 else (nik_digits if nik_digits else "")

            customer = {
                "customer_code": mf["kode_customer"],
                "kode_customer": mf["kode_customer"],
                "nama_customer": mf.get("nama_customer") or mf["nama_toko"],
                "nama_toko": mf["nama_toko"],
                "nama_toko_parent": mf.get("nama_toko_parent") or "",
                "nama_pemilik": nama_pemilik,
                "alamat_lengkap": normalized_alamat,
                "alamat_toko": normalized_alamat,
                "raw_alamat": raw_alamat,
                "no_telepon": mf["no_telepon"],
                "npwp": mf["npwp"],
                "nomor_npwp": mf["npwp"],
                "status_npwp": mf["status_npwp"],
                "payment_terms": mf["payment_terms"],
                "top_days": 45,
                "kota": _extract_city_from_address(raw_alamat),
                "nik": nik,
                "nomor_nik": nik,
                "email": email,
            }
            return JsonResponse({
                "success": True,
                "found": True,
                "offline_fallback": True,
                "customer": customer,
                "data": customer,
            })

        return JsonResponse({
            "success": False,
            "found": False,
            "error": "offline",
            "offline": True,
            "message": "Server JDE Orchestrator (192.215.215.99) tidak dapat dijangkau. Silakan periksa koneksi VPN/jaringan.",
        }, status=503)

    except Exception as e:
        return JsonResponse({
            "success": False,
            "found": False,
            "message": f"Terjadi kesalahan saat menghubungi JDE: {str(e)}",
        }, status=500)




