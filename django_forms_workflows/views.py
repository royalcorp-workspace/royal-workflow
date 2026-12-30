"""
Views for Django Form Workflows

This module provides the core views for form submission, approval workflows,
and submission management.
"""

import json
import logging
import math
import mimetypes
import os
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.storage import default_storage
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.db import models
from django.http import FileResponse, Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape
from django.views.decorators.clickjacking import xframe_options_exempt, xframe_options_sameorigin
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .forms import DynamicForm
from .models import (
    ApprovalTask,
    AuditLog,
    ContractSigningToken,
    FormDefinition,
    FormField,
    FormSubmission,
    TaskDelegation,
)
from .utils import (
    RESTRICTED_INITIATOR_SLUGS,
    check_rate_limit,
    user_can_access_category,
    user_can_approve,
    user_can_initiate_form,
    user_can_initiate_kontrak_toko,
    user_can_initiate_pengajuan_biaya,
    user_can_submit_form,
    user_can_view_form,
)

logger = logging.getLogger(__name__)


def _get_latest_revision_context(submission):
    """Resolve the latest revision/rejection task and normalized UI metadata reliably."""
    if not submission:
        return None, None

    last_revision_task = (
        submission.approval_tasks.select_related("completed_by", "workflow_stage")
        .filter(
            models.Q(status__in=["returned", "needs_revision", "rejected"])
            | models.Q(decision__in=["request_revision", "reject", "send_back"])
        )
        .order_by(models.F("completed_at").desc(nulls_last=True), "-id")
        .first()
    )

    signing_tokens_mgr = getattr(submission, "signing_tokens", None)
    latest_token = signing_tokens_mgr.order_by("-created_at").first() if signing_tokens_mgr else None
    is_store_revision = bool(
        latest_token
        and latest_token.status == "rejected"
        and (
            not last_revision_task
            or (
                last_revision_task.completed_by_id is None
                and (
                    not last_revision_task.completed_at
                    or latest_token.created_at <= last_revision_task.completed_at
                    or latest_token.task_id == last_revision_task.id
                )
            )
        )
    )

    revision_notice_meta = None
    if is_store_revision and latest_token:
        toko_actor = (
            f"Mitra Toko ({latest_token.signer_name})"
            if latest_token.signer_name
            else (
                f"Mitra Toko ({(submission.form_data or {}).get('nama_toko')})"
                if (submission.form_data or {}).get("nama_toko")
                else "Mitra Toko"
            )
        )
        note_text = str(latest_token.rejection_reason or "").strip()
        if not note_text and last_revision_task and last_revision_task.comments:
            note_text = str(last_revision_task.comments).strip()
        revision_notice_meta = {
            "is_store_revision": True,
            "reviewer_name": toko_actor,
            "stage_name": "Portal Tanda Tangan Toko",
            "completed_at": (last_revision_task.completed_at if last_revision_task else None) or latest_token.created_at,
            "comments": note_text,
        }
    elif last_revision_task:
        rev_user = last_revision_task.completed_by
        rev_name = (
            (rev_user.get_full_name() or rev_user.username)
            if rev_user
            else (last_revision_task.assigned_group.name if last_revision_task.assigned_group else "Peninjau")
        )
        stage_name = last_revision_task.workflow_stage.name if last_revision_task.workflow_stage else ""
        revision_notice_meta = {
            "is_store_revision": False,
            "reviewer_name": rev_name,
            "stage_name": stage_name,
            "completed_at": last_revision_task.completed_at or last_revision_task.created_at,
            "comments": str(last_revision_task.comments or "").strip(),
        }
    elif submission.status == "needs_revision":
        rev_log = (
            AuditLog.objects.filter(
                object_type="FormSubmission",
                object_id=submission.id,
                action__in=["request_revision", "reject", "send_back"],
            )
            .select_related("user")
            .order_by("-created_at")
            .first()
        )
        if rev_log:
            changes = rev_log.changes if isinstance(rev_log.changes, dict) else {}
            rev_user = rev_log.user
            rev_name = (rev_user.get_full_name() or rev_user.username) if rev_user else (changes.get("signer") or "Peninjau")
            note_text = str(changes.get("reason") or changes.get("rejection_reason") or rev_log.comments or "").strip()
            revision_notice_meta = {
                "is_store_revision": bool(changes.get("source") == "public_signing_portal"),
                "reviewer_name": rev_name,
                "stage_name": str(changes.get("stage") or ""),
                "completed_at": rev_log.created_at,
                "comments": note_text,
            }

    return last_revision_task, revision_notice_meta


def _render_kontrak_approver_only_forbidden(request, form_def):
    """Return a clean HTTP 403 response (without traceback) when an approver-only role accesses restricted initiator routes."""
    is_ajax = (
        request.headers.get("x-requested-with") == "XMLHttpRequest"
        or request.content_type == "application/json"
    )
    form_name = getattr(form_def, "name", None) or "modul ini"
    if is_ajax:
        return JsonResponse(
            {
                "success": False,
                "error": f"Akses ditolak: Role Anda hanya memiliki kewenangan sebagai Approver / Reviewer untuk {form_name}.",
            },
            status=403,
        )
    return render(
        request,
        "django_forms_workflows/kontrak_access_denied.html",
        {"form_def": form_def},
        status=403,
    )


def _get_accessible_category_pks(user):
    """Return the set of FormCategory PKs the user is permitted to access.

    A category is accessible when the user satisfies the group restriction at
    **every** level of the ancestor chain:

    * If a category has its own ``allowed_groups``, the user must be in at
      least one of them.
    * If a category has *no* ``allowed_groups`` of its own, access is
      inherited from the parent (or granted freely if there is no parent).

    This means sub-categories without explicit groups automatically inherit
    their parent's restriction, so adding "Students - All" to Student Services
    automatically gates On-Campus and Online as well.
    """
    from .models import FormCategory

    user_group_ids = set(user.groups.values_list("id", flat=True))

    all_cats = list(
        FormCategory.objects.prefetch_related("allowed_groups").order_by("id")
    )
    cat_by_pk = {cat.pk: cat for cat in all_cats}
    # Map each category to its set of required group IDs
    cat_groups = {
        cat.pk: set(cat.allowed_groups.values_list("id", flat=True)) for cat in all_cats
    }

    _cache = {}  # pk -> bool

    def _can_access(cat_pk):
        if cat_pk in _cache:
            return _cache[cat_pk]
        cat = cat_by_pk[cat_pk]
        groups = cat_groups[cat_pk]
        if groups:
            # Has own restriction — user must be in at least one group
            result = bool(user_group_ids & groups)
        elif cat.parent_id is None:
            # Top-level with no restriction — open to all authenticated users
            result = True
        else:
            # Inherit from parent
            result = _can_access(cat.parent_id)
        _cache[cat_pk] = result
        return result

    for cat in all_cats:
        _can_access(cat.pk)

    return {pk for pk, ok in _cache.items() if ok}


def _build_grouped_forms(forms):
    """
    Return a hierarchical list of category-tree nodes for rendering grouped forms.

    Each node in the returned list is a dict::

        {
            "category":   FormCategory | None,   # None = uncategorised bucket
            "forms":      [FormDefinition, ...], # forms directly under this category
            "children":   [node, ...],           # child category nodes (same structure)
            "total_count": int,                  # total forms visible (direct + descendants)
        }

    Only categories that contain at least one visible form (directly or via a
    descendant) are included.  Uncategorised forms are appended as the final
    node with ``"category": None``.

    The tree is built with a single call to ``FormCategory.objects.all()``
    plus the already-filtered ``forms`` queryset, so the number of SQL
    queries is small and constant regardless of nesting depth.
    """
    from .models import FormCategory

    # ---- 1. Bucket forms by category pk --------------------------------
    ordered = forms.order_by(
        "category__order",
        "category__name",
        "name",
    ).select_related("category")

    forms_by_cat = {}  # cat_pk -> [FormDefinition]
    uncategorised = []

    for form in ordered:
        if form.category_id is None:
            uncategorised.append(form)
        else:
            forms_by_cat.setdefault(form.category_id, []).append(form)

    if not forms_by_cat and not uncategorised:
        return []

    # ---- 2. Load all categories and build parent → children map --------
    all_cats = {
        cat.pk: cat for cat in FormCategory.objects.all().order_by("order", "name")
    }
    children_by_parent = {}  # parent_pk | None -> [FormCategory]
    for cat in all_cats.values():
        children_by_parent.setdefault(cat.parent_id, []).append(cat)

    # ---- 3. Determine which categories have visible forms (memoised) ----
    _has_forms_cache = {}

    def _subtree_has_forms(cat_pk):
        if cat_pk in _has_forms_cache:
            return _has_forms_cache[cat_pk]
        result = cat_pk in forms_by_cat
        if not result:
            for child in children_by_parent.get(cat_pk, []):
                if _subtree_has_forms(child.pk):
                    result = True
                    break
        _has_forms_cache[cat_pk] = result
        return result

    # ---- 4. Recursively assemble the tree with total count ------
    def _build_subtree(cat):
        visible_children = [
            _build_subtree(child)
            for child in children_by_parent.get(cat.pk, [])
            if _subtree_has_forms(child.pk)
        ]
        # Count direct forms + all forms in child categories
        direct_count = len(forms_by_cat.get(cat.pk, []))
        children_count = sum(child.get("total_count", 0) for child in visible_children)
        return {
            "category": cat,
            "forms": forms_by_cat.get(cat.pk, []),
            "children": visible_children,
            "total_count": direct_count + children_count,
        }

    top_level = [
        _build_subtree(cat)
        for cat in children_by_parent.get(None, [])
        if _subtree_has_forms(cat.pk)
    ]

    if uncategorised:
        top_level.append(
            {
                "category": None,
                "forms": uncategorised,
                "children": [],
                "total_count": len(uncategorised),
            }
        )

    return top_level


def resolve_default_signing_city(user=None, branch=None, company=None):
    """
    Resolve default signing city.
    Berdasarkan standardisasi baku operasional Royal Group, seluruh SPK (tanpa kecuali)
    menggunakan Kota Penandatanganan baku: "Bandung" (readonly).
    """
    return "Bandung"


def form_list(request):
    """List all active forms the current user has access to.

    For non-staff users two layers of group filtering are applied:

    1. **Form-level** — the user must be in ``submit_groups``, or the form
       has no ``submit_groups`` restriction.
    2. **Category-level** — the full ancestor chain is checked via
       :func:`_get_accessible_category_pks`.  A category with no
       ``allowed_groups`` of its own inherits the restriction of the nearest
       ancestor that has groups set.  A root category with no groups is open
       to all authenticated users.

    Staff / superusers bypass both filters and see every active form.

    Anonymous users only see forms with ``requires_login=False``.

    Context variables
    -----------------
    forms
        Raw queryset (for templates that just want a flat list).
    grouped_forms
        Ordered list of ``(FormCategory | None, [FormDefinition, ...])``.
    """
    if not request.user.is_authenticated:
        # Anonymous users — only public forms
        forms = FormDefinition.objects.filter(
            is_active=True, is_listed=True, requires_login=False
        ).select_related("category")
    elif request.user.is_staff or request.user.is_superuser:
        forms = FormDefinition.objects.filter(
            is_active=True, is_listed=True
        ).select_related("category")
        if not request.user.is_superuser:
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
        user_groups = request.user.groups.all()
        accessible_cat_pks = _get_accessible_category_pks(request.user)
        forms = (
            FormDefinition.objects.filter(is_active=True, is_listed=True)
            # Annotate group counts to distinguish "no restriction" from "restricted"
            .annotate(
                submit_group_count=models.Count("submit_groups", distinct=True),
                view_group_count=models.Count("view_groups", distinct=True),
            )
            # Form-level: user in view_groups OR form has no view restriction
            .filter(
                models.Q(view_groups__in=user_groups) | models.Q(view_group_count=0)
            )
            # Form-level: user in submit_groups OR form has no submit restriction
            .filter(
                models.Q(submit_groups__in=user_groups) | models.Q(submit_group_count=0)
            )
            # Category-level: no category, or category accessible via hierarchy
            # _get_accessible_category_pks walks the parent chain, so a child
            # category with no allowed_groups inherits its parent's restriction.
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

    # --- Optional name search ---
    search_query = request.GET.get("q", "").strip()
    if search_query:
        forms = forms.filter(name__icontains=search_query)

    grouped_forms = _build_grouped_forms(forms)

    return render(
        request,
        "django_forms_workflows/form_list.html",
        {
            "forms": forms,
            "grouped_forms": grouped_forms,
            "search_query": search_query,
        },
    )


def form_qr_code(request, slug):
    """Return a QR-code image (SVG or PNG) encoding the form's submit URL.

    Query parameters
    ----------------
    format : ``svg`` (default) or ``png``
    size   : module scale factor for PNG (default 8)

    The view is intentionally public so QR images can be embedded in printed
    materials without authentication.
    """
    # Resolve (and 404-guard) the form before checking for the optional package
    # so that an inactive/missing slug always returns 404 regardless of whether
    # segno is installed.
    form_def = get_object_or_404(FormDefinition, slug=slug, is_active=True)
    if (
        request.user.is_authenticated
        and form_def.slug in RESTRICTED_INITIATOR_SLUGS
        and not user_can_initiate_form(request.user, form_def)
    ):
        return _render_kontrak_approver_only_forbidden(request, form_def)

    try:
        import segno  # type: ignore
    except ImportError:
        segno = None

    if segno is None:
        return HttpResponse(
            "QR code generation requires the 'segno' package. "
            "Install it with: pip install django-forms-workflows[qr]",
            status=501,
            content_type="text/plain",
        )

    submit_url = request.build_absolute_uri(
        reverse("forms_workflows:form_submit", args=[form_def.slug])
    )

    qr = segno.make(submit_url)

    fmt = request.GET.get("format", "svg").lower()
    if fmt == "png":
        import io

        scale = int(request.GET.get("size", 8))
        buf = io.BytesIO()
        qr.save(buf, kind="png", scale=scale, border=2)
        buf.seek(0)
        response = HttpResponse(buf.getvalue(), content_type="image/png")
        response["Content-Disposition"] = f'inline; filename="{form_def.slug}-qr.png"'
        return response

    # Default: SVG
    import io

    buf = io.BytesIO()
    qr.save(buf, kind="svg", scale=4, border=2, svgclass="qr-code")
    buf.seek(0)
    response = HttpResponse(buf.getvalue(), content_type="image/svg+xml")
    response["Content-Disposition"] = f'inline; filename="{form_def.slug}-qr.svg"'
    return response


def _process_release_credit_limit_data(form_data, submission_pk, request, is_submit=True):
    """
    Normalizes form_data for 'release-credit-limit':
    1. Auto-generates no_pengajuan (RCL/YYYY/MM/XXXX) on submit if blank.
    2. Normalizes total_so numeric digits.
    3. Saves uploaded dynamic attachment files (rcl_lampiran_file_*) into lampiran_dokumen JSON.
    """
    import re as _re
    now = timezone.now()
    if is_submit:
        curr_no = str(form_data.get("no_pengajuan") or "").strip()
        cabang = form_data.get("cabang") or "PUSAT"
        cab_clean = str(cabang).strip().upper().replace(" ", "") or "PUSAT"
        addr_raw = str(form_data.get("address_number_jde") or "").strip()
        addr_clean = _re.sub(r"[^A-Za-z0-9_-]", "", addr_raw).upper()

        needs_regen = (
            not curr_no
            or "otomatis" in curr_no.lower()
            or "/CL-" not in curr_no.upper()
            or (addr_clean and f"/{addr_clean}/" not in curr_no.upper())
            or f"/{cab_clean}/" not in curr_no.upper()
        )
        if addr_clean and needs_regen:
            from .company_profiles import (
                format_official_cl_number,
                get_next_spk_sequence,
                resolve_company_profile,
            )

            req_user = getattr(request, "user", None)
            from django.db import transaction as _rcl_tx
            with _rcl_tx.atomic():
                FormDefinition.objects.select_for_update().filter(
                    slug="release-credit-limit"
                ).first()
                c_prof = resolve_company_profile(form_data=form_data, user=req_user)
                seq = get_next_spk_sequence(
                    cabang=cabang,
                    brand=None,
                    year=now.year,
                    form_slug="release-credit-limit",
                    exclude_submission_id=submission_pk,
                    company_profile=c_prof,
                )
                no_gen = format_official_cl_number(
                    nomor=seq,
                    cabang=cabang,
                    address_number=addr_clean,
                    date_val=now,
                    company_profile=c_prof,
                )
                form_data["no_pengajuan"] = no_gen
                form_data["nomor_pengajuan"] = no_gen

    # ═══ Process nested SO items ═══
    so_items_raw = form_data.get("so_items", "[]")
    so_items = []
    try:
        so_items = json.loads(so_items_raw) if isinstance(so_items_raw, str) else so_items_raw
        if not isinstance(so_items, list):
            so_items = []
    except (json.JSONDecodeError, TypeError):
        so_items = []
    
    # If so_items is populated, extract legacy fields for compatibility
    if so_items:
        all_jenis_so = []
        all_nomor_so = []
        total_sum = 0
        
        for block in so_items:
            if isinstance(block, dict):
                jenis_so_val = str(block.get("jenis_so", "")).strip().upper()
                if jenis_so_val:
                    all_jenis_so.append(jenis_so_val)
                
                orders = block.get("orders", [])
                if isinstance(orders, list):
                    for order in orders:
                        if isinstance(order, dict):
                            nomor_so_val = str(order.get("nomor_so", "")).strip()
                            if nomor_so_val:
                                all_nomor_so.append(nomor_so_val)
                            
                            total_so_val = order.get("total_so", 0)
                            if total_so_val:
                                try:
                                    total_sum += int(total_so_val)
                                except (ValueError, TypeError):
                                    pass
        
        # Sync legacy fields from nested structure
        unique_jenis_so = sorted(set(all_jenis_so))
        form_data["jenis_so"] = ", ".join(unique_jenis_so)
        form_data["nomor_so"] = ", ".join(sorted(set(all_nomor_so)))
        form_data["total_so"] = str(total_sum)
    else:
        # Fallback: process legacy fields if so_items is empty
        raw_nomor = str(form_data.get("nomor_so") or "").strip()
        if raw_nomor:
            nomor_digits = _re.sub(r"[^0-9]", "", raw_nomor)
            form_data["nomor_so"] = nomor_digits

        raw_total = str(form_data.get("total_so") or "").strip()
        if raw_total:
            digits = _re.sub(r"[^0-9]", "", raw_total)
            form_data["total_so"] = digits

    raw_lampiran = form_data.get("lampiran_dokumen")
    items = []
    if isinstance(raw_lampiran, list):
        items = raw_lampiran
    elif isinstance(raw_lampiran, str) and raw_lampiran.strip().startswith("["):
        try:
            items = json.loads(raw_lampiran)
        except Exception:
            items = []

    cleaned_items = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        nama_lamp = str(item.get("nama_lampiran") or "").strip()
        file_key = f"rcl_lampiran_file_{idx}"
        uploaded = request.FILES.get(file_key) if request and hasattr(request, "FILES") else None
        if uploaded:
            saved_path = save_uploaded_file(uploaded, file_key, submission_pk or 0)
            cleaned_items.append({
                "index": idx,
                "nama_lampiran": nama_lamp or uploaded.name,
                "filename": uploaded.name,
                "path": saved_path,
                "size": getattr(uploaded, "size", 0),
            })
        elif item.get("path") or nama_lamp:
            cleaned_items.append({
                "index": idx,
                "nama_lampiran": nama_lamp,
                "filename": item.get("filename") or "",
                "path": item.get("path") or "",
                "size": item.get("size", 0),
            })

    # Also capture any extra uploaded files beyond initial JSON rows
    if request and hasattr(request, "FILES"):
        for fkey, fobj in request.FILES.items():
            if fkey.startswith("rcl_lampiran_file_"):
                try:
                    fidx = int(fkey.rsplit("_", 1)[-1])
                except ValueError:
                    continue
                if not any(it.get("index") == fidx for it in cleaned_items):
                    saved_path = save_uploaded_file(fobj, fkey, submission_pk or 0)
                    cleaned_items.append({
                        "index": fidx,
                        "nama_lampiran": fobj.name,
                        "filename": fobj.name,
                        "path": saved_path,
                        "size": getattr(fobj, "size", 0),
                    })

    form_data["lampiran_dokumen"] = cleaned_items

    from .services.release_credit_limit_workflow import (
        evaluate_rcl_approval_matrix,
        sync_rcl_total_so_from_nested,
    )

    if is_submit:
        # === SYNC total_so from nested so_items ===
        form_data = sync_rcl_total_so_from_nested(form_data)
        form_data["rcl_hierarchy_locked"] = False

        matrix = evaluate_rcl_approval_matrix(form_data)
        form_data["rcl_target_final_level"] = "" if matrix.get("hierarchy_pending") else matrix["target_final_level"]
        form_data["rcl_target_final_label"] = matrix["target_final_label"]
        form_data["rcl_product_category"] = matrix["product_category_label"]
        form_data["rcl_matrix_reason"] = matrix["matrix_reason"]

    return form_data


def _get_pengajuan_biaya_master_config(cabang=None, exclude_submission_id=None):
    """Load dynamic Kategori-PIC mapping, Satuan options, and real-time Branch Budget Limits from DB."""
    from .models import SharedOptionList

    default_kategori_map = {
        "ATK": {"pic": "Rina Kartika", "tipe": "Barang", "kode_coa": "7501"},
        "Perlengkapan Kantor & RT": {"pic": "Rina Kartika", "tipe": "Barang", "kode_coa": "7999"},
        "IT & Elektronik": {"pic": "Budi Santoso", "tipe": "Barang", "kode_coa": "7507"},
        "Bahan Baku": {"pic": "Budi Santoso", "tipe": "Barang", "kode_coa": "5000"},
        "Perawatan & Perbaikan (Maintenance)": {"pic": "Hendra Wijaya", "tipe": "Non-Barang", "kode_coa": "7509"},
        "Operasional & Transportasi": {"pic": "Agus Prasetyo", "tipe": "Non-Barang", "kode_coa": "7201"},
        "Marketing & Promosi": {"pic": "Dian Permata", "tipe": "Non-Barang", "kode_coa": "6999"},
    }
    kategori_map = {}
    sol_kat = SharedOptionList.objects.filter(slug="kategori-barang-pic", is_active=True).first()
    if sol_kat and isinstance(sol_kat.items, list):
        for item in sol_kat.items:
            if isinstance(item, dict):
                val = str(item.get("value") or item.get("label") or "").strip()
                pic_val = str(item.get("pic") or "").strip()
                tipe_val = str(item.get("tipe") or "").strip()
                coa_val = str(item.get("kode_coa") or "").strip()
                if val:
                    def_entry = default_kategori_map.get(val, {})
                    kategori_map[val] = {
                        "pic": pic_val or def_entry.get("pic", "Rina Kartika"),
                        "tipe": tipe_val if tipe_val in ("Barang", "Non-Barang") else def_entry.get("tipe", "Barang"),
                        "kode_coa": coa_val or def_entry.get("kode_coa", ""),
                    }
            elif isinstance(item, str) and item.strip():
                val = item.strip()
                def_entry = default_kategori_map.get(val, {})
                kategori_map[val] = {
                    "pic": def_entry.get("pic", "Rina Kartika"),
                    "tipe": def_entry.get("tipe", "Barang"),
                    "kode_coa": def_entry.get("kode_coa", ""),
                }
    if not kategori_map:
        kategori_map = default_kategori_map

    default_satuan = [
        "Pcs", "Rim", "Box", "Pack", "Unit", "Set", "Roll",
        "Galon", "Botol", "Liter", "Bulan", "Kegiatan", "Lusin", "Meter",
    ]
    satuan_options = []
    sol_sat = SharedOptionList.objects.filter(slug="satuan-biaya", is_active=True).first()
    if sol_sat and isinstance(sol_sat.items, list):
        for item in sol_sat.items:
            if isinstance(item, dict):
                v = str(item.get("value") or item.get("label") or "").strip()
                if v:
                    satuan_options.append(v)
            elif isinstance(item, str) and item.strip():
                satuan_options.append(item.strip())
    if not satuan_options:
        satuan_options = default_satuan

    limit_anggaran = 1000000
    limit_periode = "mingguan"
    cabang_str = str(cabang or "").strip()
    sol_lim = SharedOptionList.objects.filter(slug="plafon-limit-cabang", is_active=True).first()
    if sol_lim and isinstance(sol_lim.items, list):
        default_item = None
        matched_item = None
        for item in sol_lim.items:
            if isinstance(item, dict):
                c_name = str(item.get("value") or item.get("label") or "").strip()
                if c_name.upper() == "DEFAULT":
                    default_item = item
                if cabang_str and c_name.lower() == cabang_str.lower():
                    matched_item = item
                    break
        chosen_item = matched_item or default_item
        if chosen_item:
            try:
                raw_lim = chosen_item.get("limit")
                if raw_lim is None:
                    raw_lim = chosen_item.get("limit_anggaran", 1000000)
                limit_anggaran = int(float(raw_lim))
            except (ValueError, TypeError):
                pass
            raw_per = str(chosen_item.get("periode") or "mingguan").strip().lower()
            if raw_per in ("mingguan", "bulanan", "harian"):
                limit_periode = raw_per

    # Real-time limit_terpakai from submitted/pending/approved Pengajuan Biaya in configured period
    limit_terpakai = 0
    local_now = timezone.localtime(timezone.now())
    if limit_periode == "harian":
        period_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif limit_periode == "bulanan":
        period_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        period_start = (local_now - timedelta(days=local_now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )

    qs = FormSubmission.objects.filter(
        form_definition__slug="pengajuan-biaya",
        status__in=["submitted", "pending_approval", "approved"],
        created_at__gte=period_start,
    )
    if exclude_submission_id:
        qs = qs.exclude(pk=exclude_submission_id)
    if cabang_str:
        qs = qs.filter(form_data__cabang__iexact=cabang_str)
    for fd in qs.values_list("form_data", flat=True):
        if isinstance(fd, dict):
            try:
                nom = float(str(fd.get("realisasi_nominal") or fd.get("total_nominal") or 0).replace(",", ""))
                if nom > 0:
                    limit_terpakai += int(nom)
            except (ValueError, TypeError):
                pass

    default_va = [
        {"provider": "BCA Virtual Account", "nomor_va": ""},
        {"provider": "Mandiri Virtual Account", "nomor_va": ""},
        {"provider": "BRI Virtual Account (BRIVA)", "nomor_va": ""},
    ]
    va_options = []
    sol_va = SharedOptionList.objects.filter(slug="provider-va", is_active=True).first()
    if sol_va and isinstance(sol_va.items, list):
        for item in sol_va.items:
            if isinstance(item, dict):
                item_cab = str(item.get("cabang") or "").strip()
                prov = str(item.get("value") or item.get("label") or "").strip()
                no_va = str(item.get("nomor_va") or "").strip()
                if not prov:
                    continue
                if not cabang_str or not item_cab or item_cab.upper() == "ALL" or item_cab.lower() == cabang_str.lower():
                    va_options.append({"provider": prov, "nomor_va": no_va})
            elif isinstance(item, str) and item.strip():
                va_options.append({"provider": item.strip(), "nomor_va": ""})
    if not va_options:
        va_options = default_va

    # Active Master Item Barang & Jasa from DB (zero hardcode)
    from .models import MasterItemBiaya
    master_items = list(
        MasterItemBiaya.objects.filter(is_active=True)
        .values("id", "nama_item", "tipe", "kategori", "sub_kategori", "pic_pusat", "default_satuan")
        .order_by("tipe", "nama_item")
    )

    sisa_limit = max(0, limit_anggaran - limit_terpakai)
    periode_labels = {"mingguan": "Mingguan", "bulanan": "Bulanan", "harian": "Harian"}
    return {
        "kategori_mapping": kategori_map,
        "satuan_options": satuan_options,
        "va_options": va_options,
        "master_items": master_items,
        "limit_anggaran": limit_anggaran,
        "limit_terpakai": limit_terpakai,
        "sisa_limit": sisa_limit,
        "limit_periode": limit_periode,
        "limit_periode_label": periode_labels.get(limit_periode, "Mingguan"),
    }


def _validate_pengajuan_biaya_limit(submission):
    """Return (True, '') when total_nominal <= sisa_limit, else (False, error_message)."""
    fd = submission.form_data or {}
    total_nom_val = int(fd.get("total_nominal") or 0)
    sisa_lim_val = int(fd.get("sisa_limit") or 0)
    lim_ang_val = int(fd.get("limit_anggaran") or 0)
    lim_per_lbl = str(fd.get("limit_periode_label") or "Mingguan").lower()
    if lim_ang_val > 0 and total_nom_val > sisa_lim_val:
        fmt_tot = f"Rp {total_nom_val:,}".replace(",", ".")
        fmt_sisa = f"Rp {sisa_lim_val:,}".replace(",", ".")
        fmt_lim = f"Rp {lim_ang_val:,}".replace(",", ".")
        return False, (
            f"Total pengajuan ({fmt_tot}) melebihi sisa limit {lim_per_lbl} cabang "
            f"({fmt_sisa} dari batas {fmt_lim})."
        )
    return True, ""


def _validate_pengajuan_biaya_single_pic_data(form_data):
    """Ensure all items in Pengajuan Biaya form_data belong to a single PIC Pusat."""
    from .models import MasterItemBiaya

    fd = form_data or {}
    raw_items = fd.get("items_data", "[]")
    items_list = []
    if isinstance(raw_items, str):
        try:
            items_list = json.loads(raw_items)
        except Exception:
            items_list = []
    elif isinstance(raw_items, list):
        items_list = raw_items

    master_cfg = _get_pengajuan_biaya_master_config(cabang=fd.get("cabang"))
    kat_map = master_cfg.get("kategori_mapping", {})
    selected_kat = str(fd.get("kategori_barang") or fd.get("kategori_biaya") or "").strip()
    expected_pic = str((kat_map.get(selected_kat) or {}).get("pic") or "").strip()

    pics = []
    for it in items_list:
        if not isinstance(it, dict):
            continue
        resolved_pic = ""
        m_id = it.get("master_item_id")
        if m_id:
            m_obj = MasterItemBiaya.objects.filter(pk=m_id).values("pic_pusat", "kategori").first()
            if m_obj:
                resolved_pic = str(m_obj.get("pic_pusat") or "").strip()
        if not resolved_pic:
            it_kat = str(it.get("kategori") or it.get("kategori_barang") or "").strip()
            if it_kat and it_kat in kat_map:
                resolved_pic = str(kat_map[it_kat].get("pic") or "").strip()
        if not resolved_pic:
            resolved_pic = str(it.get("pic") or "").strip()
        if resolved_pic and resolved_pic not in pics:
            pics.append(resolved_pic)

    if len(pics) > 1:
        return False, (
            f"Satu pengajuan hanya dapat ditujukan ke 1 PIC Pusat (ditemukan: {', '.join(pics)}). "
            "Silakan pisahkan ke pengajuan berbeda untuk PIC lain."
        )
    if expected_pic and pics and pics[0].lower() != expected_pic.lower():
        return False, (
            f"Item yang dipilih milik PIC {pics[0]}, tidak sesuai dengan kategori {selected_kat} (PIC: {expected_pic})."
        )
    return True, ""


def _validate_pengajuan_biaya_single_pic(submission):
    """Ensure all items in a Pengajuan Biaya submission belong to a single PIC Pusat."""
    return _validate_pengajuan_biaya_single_pic_data(submission.form_data or {})


def _user_can_access_pengajuan_biaya_config(user) -> bool:
    """Allow superusers, Pengajuan Biaya initiators, or active Pengajuan Biaya approvers."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    pb_fd = FormDefinition.objects.filter(slug="pengajuan-biaya").first()
    if pb_fd and user_can_initiate_pengajuan_biaya(user, pb_fd):
        return True
    user_groups = user.groups.all()
    if ApprovalTask.objects.filter(
        submission__form_definition__slug="pengajuan-biaya"
    ).filter(models.Q(assigned_to=user) | models.Q(assigned_group__in=user_groups)).exists():
        return True
    from .models import StageApprovalGroup
    if StageApprovalGroup.objects.filter(
        stage__workflow__form_definition__slug="pengajuan-biaya",
        group__in=user_groups,
    ).exists():
        return True
    return user.groups.filter(
        name__in=[
            "Atasan Cabang (Manager Cabang)",
            "PIC Pusat (Operasional & Umum)",
            "Atasan PIC Pusat (Head of Division)",
            "Finance (Transfer & Pencairan)",
            "Finance (Verifikasi Realisasi Closing)",
            "Finance Team",
        ]
    ).exists()


@login_required
def pengajuan_biaya_config(request):
    """Return dynamic Kategori-PIC, Satuan, and real-time Branch Budget config as JSON."""
    if not _user_can_access_pengajuan_biaya_config(request.user):
        return JsonResponse(
            {"success": False, "error": "Akses ditolak untuk konfigurasi Pengajuan Biaya."},
            status=403,
        )
    cabang = request.GET.get("cabang", "").strip()
    exclude_id = request.GET.get("exclude_id", "").strip()
    try:
        exclude_pk = int(exclude_id) if exclude_id else None
    except ValueError:
        exclude_pk = None
    cfg = _get_pengajuan_biaya_master_config(cabang=cabang, exclude_submission_id=exclude_pk)
    return JsonResponse(cfg)


@login_required
def pengajuan_biaya_items_search(request):
    """Search active MasterItemBiaya records for autocomplete on Pengajuan Biaya form."""
    from django.db.models import Q
    from .models import MasterItemBiaya

    q = str(request.GET.get("q") or "").strip()
    tipe = str(request.GET.get("tipe") or "").strip()
    pic_filter = str(request.GET.get("pic") or "").strip()
    kategori_filter = str(request.GET.get("kategori") or "").strip()
    qs = MasterItemBiaya.objects.filter(is_active=True)
    if tipe in ("Barang", "Jasa"):
        qs = qs.filter(tipe=tipe)
    if kategori_filter:
        qs = qs.filter(kategori__iexact=kategori_filter)
    elif pic_filter:
        qs = qs.filter(pic_pusat__iexact=pic_filter)
    if q:
        qs = qs.filter(
            Q(nama_item__icontains=q)
            | Q(kategori__icontains=q)
            | Q(sub_kategori__icontains=q)
            | Q(pic_pusat__icontains=q)
        )
    results = list(
        qs.values("id", "nama_item", "tipe", "kategori", "sub_kategori", "pic_pusat", "default_satuan")
        .order_by("nama_item")[:20]
    )
    return JsonResponse({"results": results})


def _generate_fpb_number(user=None, cabang=None, tanggal_str=None, submission_pk=None):
    """Generate official FPB number: FPB-[CABANG/UNIT KERJA]-[MMYY]-[NOMOR URUT]."""
    now = timezone.now()
    cabang_raw = str(cabang or "").strip()
    if not cabang_raw and user and getattr(user, "is_authenticated", False):
        ep = getattr(user, "employee_profile", None)
        if ep:
            cabang_raw = str(getattr(ep, "branch", "") or getattr(ep, "department", "") or "").strip()
    cabang_code = re.sub(r"\s+", " ", cabang_raw).upper() if cabang_raw else "PUSAT"

    periode = now.strftime("%m%y")
    tgl_str = str(tanggal_str or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", tgl_str):
        try:
            from datetime import datetime as _dt
            periode = _dt.strptime(tgl_str, "%Y-%m-%d").strftime("%m%y")
        except Exception:
            pass

    if submission_pk:
        seq = int(submission_pk)
    else:
        max_seq = 0
        existing_nos = FormSubmission.objects.filter(
            form_definition__slug="pengajuan-biaya"
        ).values_list("form_data__nomor_pengajuan", flat=True)
        for no_val in existing_nos:
            if no_val:
                m = re.search(r"-(\d{4,})$", str(no_val).strip())
                if m:
                    max_seq = max(max_seq, int(m.group(1)))
        last_id = FormSubmission.objects.order_by("-id").values_list("id", flat=True).first() or 0
        seq = max(max_seq, int(last_id)) + 1

    return f"FPB-{cabang_code}-{periode}-{seq:04d}"


def _process_pengajuan_biaya_data(form_data, submission_pk, request):
    """
    Normalizes and synchronizes form_data for 'pengajuan-biaya'
    matching the 5 standardized sections:
    1. Informasi Pengajuan (nomor, tanggal, cabang, kategori_barang, pic, catatan)
    2. Informasi Limit (limit_anggaran, limit_terpakai, sisa_limit, total_nominal)
    3. Detail Item Pengajuan (items_data JSON, rincian_item summary)
    4. Informasi Pencairan Dana (metode_pembayaran, nama_bank, nomor_rekening)
    5. Lampiran (lampiran_list, lampiran_data, dokumen_pendukung)
    """
    now = timezone.now()
    if not form_data.get("tanggal_pengajuan"):
        form_data["tanggal_pengajuan"] = now.strftime("%Y-%m-%d")

    # Enforce Cabang from logged-in user's employee_profile when non-superuser
    req_user = getattr(request, "user", None) if request else None
    if req_user and getattr(req_user, "is_authenticated", False) and not getattr(req_user, "is_superuser", False):
        ep = getattr(req_user, "employee_profile", None)
        user_branch = str(getattr(ep, "branch", "") or "").strip() if ep else ""
        if user_branch:
            form_data["cabang"] = user_branch

    curr_no = str(form_data.get("nomor_pengajuan") or "").strip()
    if not curr_no or "AUTO" in curr_no.upper() or curr_no == "Auto Number" or curr_no.startswith("PB/"):
        form_data["nomor_pengajuan"] = _generate_fpb_number(
            user=getattr(request, "user", None) if request else None,
            cabang=form_data.get("cabang"),
            tanggal_str=form_data.get("tanggal_pengajuan"),
            submission_pk=submission_pk,
        )

    if not form_data.get("tanggal_transfer_dana"):
        form_data["tanggal_transfer_dana"] = now.strftime("%Y-%m-%d")

    # Inisiator (Pemohon)
    if request and hasattr(request, "user") and request.user.is_authenticated:
        form_data["inisiator_username"] = request.user.username
        form_data["inisiator_nama"] = request.user.get_full_name() or request.user.username

    # Mapping Kategori Barang -> PIC (Dinamis dari DB SharedOptionList 'kategori-barang-pic')
    cabang = form_data.get("cabang") or "Cabang"
    master_cfg = _get_pengajuan_biaya_master_config(
        cabang=cabang, exclude_submission_id=submission_pk
    )
    kat_map = master_cfg["kategori_mapping"]
    legacy_div_names = {
        "General Affair (GA)",
        "IT Support / Infrastructure",
        "Building & Facility Management",
        "Logistik & Operasional",
        "Marketing & Promo Support",
    }
    kategori = form_data.get("kategori_barang") or form_data.get("kategori_biaya") or "ATK"
    mapped_info = kat_map.get(kategori) or {}
    mapped_pic = mapped_info.get("pic") or "Rina Kartika"
    mapped_coa = mapped_info.get("kode_coa") or ""
    raw_pic = str(form_data.get("pic") or "").strip()
    if not raw_pic or raw_pic in legacy_div_names or kategori in kat_map:
        pic = mapped_pic
    else:
        pic = raw_pic
    form_data["kategori_barang"] = kategori
    form_data["kategori_biaya"] = kategori
    form_data["pic"] = pic
    form_data["nama_pic"] = pic
    if mapped_coa or not form_data.get("kode_coa"):
        form_data["kode_coa"] = mapped_coa

    # Sync real-time Limit Anggaran Cabang dari DB
    form_data["limit_anggaran"] = master_cfg["limit_anggaran"]
    form_data["limit_terpakai"] = master_cfg["limit_terpakai"]
    form_data["sisa_limit"] = master_cfg["sisa_limit"]
    form_data["limit_periode"] = master_cfg.get("limit_periode", "mingguan")
    form_data["limit_periode_label"] = master_cfg.get("limit_periode_label", "Mingguan")

    if not form_data.get("nama_kegiatan"):
        form_data["nama_kegiatan"] = f"Pengajuan Biaya {kategori} - {cabang}"

    # Sync metode pembayaran & bersihkan field yang tidak relevan untuk Tunai/Kas Kecil
    metode = form_data.get("metode_pembayaran") or form_data.get("metode_pencairan") or "Transfer Rekening Bank"
    form_data["metode_pembayaran"] = metode
    form_data["metode_pencairan"] = metode
    metode_lower = str(metode).lower()
    if "kas kecil" in metode_lower or "tunai" in metode_lower or "petty cash" in metode_lower or "cash" in metode_lower:
        form_data["nama_bank"] = ""
        form_data["nomor_rekening"] = ""
    elif "virtual account" in metode_lower or "va" in metode_lower:
        va_name = str(form_data.get("nama_bank") or "").strip()
        va_num = str(form_data.get("nomor_rekening") or "").strip()
        cab_val = str(form_data.get("cabang") or "").strip() or "ALL"
        if va_name:
            from .models import SharedOptionList
            sol_va = SharedOptionList.objects.filter(slug="provider-va").first()
            if sol_va and isinstance(sol_va.items, list):
                exists_for_cabang = any(
                    isinstance(it, dict)
                    and str(it.get("value") or it.get("label") or "").strip().lower() == va_name.lower()
                    and str(it.get("cabang") or "ALL").strip().lower() in (cab_val.lower(), "all")
                    for it in sol_va.items
                )
                if not exists_for_cabang:
                    sol_va.items = list(sol_va.items) + [{
                        "cabang": cab_val,
                        "value": va_name,
                        "label": va_name,
                        "nomor_va": va_num,
                    }]
                    sol_va.save(update_fields=["items", "updated_at"])

    catatan = form_data.get("catatan_pengajuan") or form_data.get("catatan_justifikasi") or ""
    form_data["catatan_pengajuan"] = catatan
    form_data["catatan_justifikasi"] = catatan

    # Items calculation
    raw_items = form_data.get("items_data", "[]")
    items_list = []
    if isinstance(raw_items, str):
        try:
            items_list = json.loads(raw_items)
        except Exception:
            items_list = []
    elif isinstance(raw_items, list):
        items_list = raw_items

    calc_total = 0
    subtotal_barang = 0
    subtotal_jasa = 0
    rincian_lines = []
    norm_items = []
    unique_kats = []
    unique_pics = []
    unique_tipes = []
    for idx, it in enumerate(items_list, 1):
        if isinstance(it, dict):
            nama_item = str(it.get("nama_item") or it.get("nama") or it.get("Nama Item") or it.get("deskripsi") or f"Item {idx}").strip()
            desc = str(it.get("deskripsi") or nama_item).strip()
            it_kat = str(it.get("kategori") or it.get("kategori_barang") or kategori).strip()
            kat_info = kat_map.get(it_kat) or {}
            raw_tipe = str(it.get("tipe") or kat_info.get("tipe") or "Barang").strip()
            if raw_tipe == "Non-Barang":
                it_tipe = "Jasa"
            elif raw_tipe in ("Barang", "Jasa"):
                it_tipe = raw_tipe
            else:
                it_tipe = "Barang"
            it_pic = str(it.get("pic") or kat_info.get("pic") or pic).strip()
            if it_kat and it_kat not in unique_kats:
                unique_kats.append(it_kat)
            if it_pic and it_pic not in unique_pics:
                unique_pics.append(it_pic)
            if it_tipe and it_tipe not in unique_tipes:
                unique_tipes.append(it_tipe)
            if it_tipe == "Jasa":
                qty = 1
                satuan = str(it.get("satuan") or it.get("Satuan") or "Kegiatan").strip()
            else:
                try:
                    qty = max(1, int(it.get("qty") or it.get("Qty") or 1))
                except (ValueError, TypeError):
                    qty = 1
                satuan = str(it.get("satuan") or it.get("Satuan") or "Unit").strip()
            try:
                harga = int(it.get("harga_satuan") or it.get("harga") or it.get("Harga Satuan") or 0)
            except (ValueError, TypeError):
                harga = 0
            subtotal = qty * harga
            if it_tipe == "Jasa":
                subtotal_jasa += subtotal
            else:
                subtotal_barang += subtotal
            norm_items.append({
                "no": idx,
                "master_item_id": it.get("master_item_id"),
                "tipe": it_tipe,
                "kategori": it_kat,
                "pic": it_pic,
                "nama_item": nama_item,
                "nama": nama_item,
                "deskripsi": desc,
                "qty": qty,
                "satuan": satuan,
                "harga_satuan": harga,
                "harga": harga,
                "subtotal": subtotal,
            })
            calc_total += subtotal
            if it_tipe == "Jasa":
                rincian_lines.append(
                    f"{idx}. [Jasa - {it_kat} | PIC: {it_pic}] {nama_item} - {desc} = Rp {subtotal:,}".replace(",", ".")
                )
            else:
                rincian_lines.append(
                    f"{idx}. [Barang - {it_kat} | PIC: {it_pic}] {nama_item} - {desc} ({qty} @ Rp {harga:,}) = Rp {subtotal:,}".replace(",", ".")
                )

    if unique_kats:
        form_data["kategori_barang"] = unique_kats[0]
        form_data["kategori_biaya"] = unique_kats[0]
        sel_kat_info = kat_map.get(unique_kats[0]) or {}
        if sel_kat_info.get("kode_coa"):
            form_data["kode_coa"] = sel_kat_info["kode_coa"]
    if unique_pics:
        form_data["pic"] = unique_pics[0]
        form_data["nama_pic"] = unique_pics[0]
    if len(unique_tipes) > 1:
        form_data["jenis_pengajuan"] = "Barang & Jasa"
    elif len(unique_tipes) == 1:
        form_data["jenis_pengajuan"] = unique_tipes[0]
    else:
        form_data["jenis_pengajuan"] = str(form_data.get("jenis_pengajuan") or "Barang")

    form_data["subtotal_barang"] = subtotal_barang
    form_data["subtotal_jasa"] = subtotal_jasa
    if calc_total > 0 or not form_data.get("total_nominal"):
        form_data["total_nominal"] = calc_total
    form_data["items_data"] = json.dumps(norm_items)
    if rincian_lines:
        form_data["rincian_item"] = "\n".join(rincian_lines)

    # Multi-attachment files: collect all uploaded files (single dokumen_pendukung and lampiran_files)
    lampiran_names = request.POST.getlist("lampiran_nama") or request.POST.getlist("lampiran_nama[]")
    lampiran_files = request.FILES.getlist("lampiran_file") or request.FILES.getlist("lampiran_file[]")
    single_dok = request.FILES.get("dokumen_pendukung")

    existing_lampiran = []
    raw_lamp_data = form_data.get("lampiran_data")
    if isinstance(raw_lamp_data, str) and raw_lamp_data:
        try:
            parsed = json.loads(raw_lamp_data)
            if isinstance(parsed, list):
                existing_lampiran = parsed
        except Exception:
            pass
    elif isinstance(raw_lamp_data, list):
        existing_lampiran = raw_lamp_data

    all_uploaded_files = []
    if single_dok:
        all_uploaded_files.append((single_dok, "dokumen_pendukung", single_dok.name))

    # Align lampiran_names with rows that actually selected a file when metadata is provided
    selected_names = []
    new_meta_rows = [m for m in existing_lampiran if isinstance(m, dict) and "file_selected" in m]
    if new_meta_rows:
        selected_names = [
            str(m.get("nama") or "").strip()
            for m in new_meta_rows
            if m.get("file_selected")
        ]
    for idx_f, f_obj in enumerate(lampiran_files):
        label = (
            selected_names[idx_f]
            if idx_f < len(selected_names) and selected_names[idx_f]
            else (lampiran_names[idx_f] if idx_f < len(lampiran_names) and lampiran_names[idx_f] else f_obj.name)
        )
        all_uploaded_files.append((f_obj, f"lampiran_{idx_f}", label))

    lampiran_list = [
        it for it in existing_lampiran
        if isinstance(it, dict) and (it.get("path") or it.get("url") or it.get("filename"))
    ]
    for f_obj, f_prefix, doc_label in all_uploaded_files:
        ser = _serialize_single_file(f_obj, f_prefix, submission_pk)
        lampiran_list.append({
            "nama": doc_label or f_obj.name,
            "filename": ser.get("filename"),
            "path": ser.get("path"),
            "size": ser.get("size"),
            "content_type": ser.get("content_type"),
        })

    if lampiran_list:
        form_data["lampiran_list"] = lampiran_list
        form_data["lampiran_data"] = json.dumps(lampiran_list)
        if not form_data.get("dokumen_pendukung") and lampiran_list[0].get("path"):
            form_data["dokumen_pendukung"] = lampiran_list[0]["path"]
    else:
        form_data["lampiran_list"] = []
        form_data["lampiran_data"] = "[]"

    return form_data


def form_submit(request, slug):
    """Submit a form — supports both authenticated and anonymous (public) access."""
    form_def = get_object_or_404(FormDefinition, slug=slug, is_active=True)
    is_anonymous = not request.user.is_authenticated

    # ── Authentication gate ─────────────────────────────────────────────
    if is_anonymous:
        if form_def.requires_login:
            from django.contrib.auth.views import redirect_to_login

            return redirect_to_login(request.get_full_path())
    revision_id_param = (
        request.GET.get("revision_id")
        or request.GET.get("revision")
        or request.POST.get("revision_id")
        or request.POST.get("revision")
    )
    revision_submission = None
    if revision_id_param:
        if is_anonymous:
            return HttpResponseForbidden("Anda harus masuk untuk merevisi pengajuan.")
        try:
            revision_submission = FormSubmission.objects.filter(
                id=revision_id_param, form_definition=form_def
            ).first()
        except (ValueError, TypeError):
            revision_submission = None

        if not revision_submission:
            messages.error(request, "Pengajuan revisi tidak ditemukan.")
            return redirect("forms_workflows:form_list")

        # Exclusivity check: strictly original submitter only
        if revision_submission.submitter != request.user:
            return HttpResponseForbidden(
                "Akses Ditolak: Hak akses revisi bersifat eksklusif hanya untuk Admin Sales Cabang (inisiator tiket asli)."
            )

        if revision_submission.status != "needs_revision":
            messages.warning(
                request, "Pengajuan ini tidak berstatus membutuhkan revisi."
            )
            return redirect(
                "forms_workflows:submission_detail",
                submission_id=revision_submission.id,
            )
    else:
        # Authenticated permission checks for new submissions
        if form_def.category_id and not request.user.is_superuser and not user_can_access_category(request.user, form_def.category):
            return _render_kontrak_approver_only_forbidden(request, form_def)
        if form_def.slug in RESTRICTED_INITIATOR_SLUGS and not user_can_initiate_form(request.user, form_def):
            return _render_kontrak_approver_only_forbidden(request, form_def)
        if not user_can_view_form(request.user, form_def):
            messages.error(request, "Anda tidak memiliki izin untuk mengakses formulir ini.")
            return redirect("forms_workflows:form_list")
        if not user_can_submit_form(request.user, form_def):
            messages.error(request, "Anda tidak memiliki izin untuk mengirimkan formulir ini.")
            return redirect("forms_workflows:form_list")

    # ── Submission controls ─────────────────────────────────────────────
    if form_def.close_date and timezone.now() >= form_def.close_date:
        messages.error(request, "Formulir ini tidak lagi menerima pengajuan baru.")
        return redirect("forms_workflows:form_list")

    if not revision_submission:
        if form_def.max_submissions is not None:
            submitted_count = (
                FormSubmission.objects.filter(form_definition=form_def)
                .exclude(status="draft")
                .count()
            )
            if submitted_count >= form_def.max_submissions:
                messages.error(
                    request, "Formulir ini telah mencapai jumlah maksimum pengajuan."
                )
                return redirect("forms_workflows:form_list")

        if form_def.one_per_user and not is_anonymous:
            existing = (
                FormSubmission.objects.filter(
                    form_definition=form_def, submitter=request.user
                )
                .exclude(status__in=["draft", "withdrawn"])
                .exists()
            )
            if existing:
                messages.error(request, "Anda sudah mengirimkan formulir ini sebelumnya.")
                return redirect("forms_workflows:form_submission_hub", slug=form_def.slug)

    # Drafts are only loaded when explicitly requested via draft_id / draft parameter
    draft = None
    active_server_draft = None
    if not revision_submission:
        draft_id_param = request.GET.get("draft_id") or request.GET.get("draft") or request.POST.get("draft_id")
        if not is_anonymous and draft_id_param:
            try:
                draft = FormSubmission.objects.filter(
                    id=draft_id_param, form_definition=form_def, submitter=request.user, status="draft"
                ).first()
            except (ValueError, TypeError):
                draft = None
        elif not is_anonymous and form_def.slug != "release-credit-limit":
            active_server_draft = FormSubmission.objects.filter(
                form_definition=form_def, submitter=request.user, status="draft"
            ).order_by("-id").first()

    user_or_none = request.user if not is_anonymous else None

    if request.method == "POST":
        # ── Rate limit anonymous submissions ────────────────────────────
        if is_anonymous and not check_rate_limit(request, slug):
            return render(
                request,
                "django_forms_workflows/rate_limited.html",
                {"form_def": form_def},
                status=429,
            )

        # ------------------------------------------------------------------ #
        # Draft save: only for authenticated users.                          #
        # ------------------------------------------------------------------ #
        if ("save_draft" in request.POST or request.POST.get("action") == "draft") and not is_anonymous:
            if revision_submission:
                messages.warning(
                    request,
                    "Pengajuan dalam mode revisi tidak dapat disimpan sebagai draf terpisah. Silakan periksa kembali isian lalu klik 'Kirim Ulang Revisi'.",
                )
                return redirect(request.get_full_path())

            _skip = {"csrfmiddlewaretoken", "save_draft", "submit", "action", "_stashed_files", "draft_id"}
            raw_data = {}
            for k in request.POST:
                if k in _skip:
                    continue
                values = request.POST.getlist(k)
                raw_data[k] = values[0] if len(values) == 1 else values

            # Recover previously-stashed file metadata so it persists in draft.
            prev_stashed = request.POST.get("_stashed_files")
            if prev_stashed:
                try:
                    prev = json.loads(prev_stashed)
                    if isinstance(prev, dict):
                        raw_data.update(prev)
                except (json.JSONDecodeError, TypeError):
                    # Ignore malformed client metadata; draft data remains usable.
                    pass

            if form_def.slug == "permohonan-kontrak":
                # ↓↓↓ NORMALIZE alur_proses_kontrak: Convert checkbox boolean to string values ↓↓↓
                alur_val = raw_data.get("alur_proses_kontrak") or request.POST.get("alur_proses_kontrak")
                if alur_val in (True, "true", "True", "on", "1", "manual_upload"):
                    raw_data["alur_proses_kontrak"] = "manual_upload"
                else:
                    raw_data["alur_proses_kontrak"] = "normal"
                
                is_supp = bool(request.POST.get("is_support_provided"))
                raw_data["is_support_provided"] = is_supp
                raw_data["has_support"] = is_supp
                if not is_supp:
                    raw_data["tier_support"] = "[]"
                    raw_data["support_promosi"] = ""
                    raw_data["pct_support_promo"] = ""
                    raw_data["frekuensi_pencairan"] = ""
                    raw_data["syarat_pencairan"] = ""
                    raw_data["komponen_biaya"] = ""
                    raw_data["pengecualian_ketentuan_support"] = ""
                if not raw_data.get("perusahaan") or str(raw_data.get("perusahaan")).strip() in ("", "-- Select --", "—"):
                    from .company_profiles import resolve_company_profile
                    comp_prof = resolve_company_profile(form_data=raw_data, user=request.user)
                    raw_data["perusahaan"] = comp_prof.get("display_name", "PT Anugrah Cemerlang Abadi")
            elif form_def.slug == "pengajuan-biaya":
                m_val = str(raw_data.get("metode_pembayaran") or "").lower()
                if "kas kecil" in m_val or "tunai" in m_val or "petty cash" in m_val or "cash" in m_val:
                    raw_data["nama_bank"] = ""
                    raw_data["nomor_rekening"] = ""
            elif form_def.slug == "release-credit-limit":
                import re as _re_rcl
                for numeric_key in ("nomor_so", "total_so"):
                    if numeric_key in raw_data and raw_data[numeric_key] is not None:
                        raw_data[numeric_key] = _re_rcl.sub(r"[^0-9]", "", str(raw_data[numeric_key] or ""))

            if draft:
                draft.form_data = raw_data
                draft.submission_ip = get_client_ip(request)
                draft.user_agent = request.META.get("HTTP_USER_AGENT", "")
                draft.save(update_fields=["form_data", "submission_ip", "user_agent"])
                draft_obj = draft
                created = False
            else:
                draft_obj = FormSubmission.objects.create(
                    form_definition=form_def,
                    submitter=request.user,
                    status="draft",
                    form_data=raw_data,
                    submission_ip=get_client_ip(request),
                    user_agent=request.META.get("HTTP_USER_AGENT", ""),
                )
                created = True

            # Persist uploaded files with the draft
            if form_def.slug == "release-credit-limit":
                draft_obj.form_data = _process_release_credit_limit_data(
                    draft_obj.form_data, draft_obj.pk, request, is_submit=False
                )
                draft_obj.save(update_fields=["form_data"])
            elif request.FILES:
                _save_draft_files(request.FILES, draft_obj, form_def)

            AuditLog.objects.create(
                action="update" if not created else "create",
                object_type="FormSubmission",
                object_id=draft_obj.id,
                user=request.user,
                user_ip=get_client_ip(request),
                comments="Saved as draft",
            )
            messages.success(request, "Draf pengajuan berhasil disimpan.")
            return redirect("forms_workflows:form_submission_hub", slug=form_def.slug)

        # ------------------------------------------------------------------ #
        # Full submission: validate then save.                                #
        # ------------------------------------------------------------------ #

        # Eagerly persist uploaded files so they survive a validation failure.
        stashed_files = (
            _stash_uploaded_files(request.FILES, form_def) if request.FILES else {}
        )

        # Recover previously-stashed file metadata from the hidden input
        # (carried forward from a prior validation-failure render).
        prev_stashed = request.POST.get("_stashed_files")
        if prev_stashed:
            try:
                prev = json.loads(prev_stashed)
                if isinstance(prev, dict):
                    for k, v in prev.items():
                        stashed_files.setdefault(k, v)
            except (json.JSONDecodeError, TypeError):
                # Ignore malformed client metadata and keep newly stashed uploads.
                pass

        form = DynamicForm(
            form_definition=form_def,
            user=user_or_none,
            data=request.POST,
            files=request.FILES,
            stashed_files=stashed_files or None,
            is_revision=revision_submission is not None,
            revision_id=revision_submission.id if revision_submission else None,
        )

        if form.is_valid() and form_def.slug == "pengajuan-biaya":
            m_val = str(form.cleaned_data.get("metode_pembayaran") or "").strip().lower()
            is_tunai_m = ("kas kecil" in m_val or "tunai" in m_val or "petty cash" in m_val or "cash" in m_val)
            if not is_tunai_m and not str(form.cleaned_data.get("nama_bank") or "").strip():
                form.add_error("nama_bank", "Nama Bank / Nomor Virtual Account wajib diisi untuk metode pembayaran ini.")
            if not request.user.is_superuser:
                ep_post = getattr(request.user, "employee_profile", None)
                u_branch = str(getattr(ep_post, "branch", "") or "").strip() if ep_post else ""
                if not u_branch:
                    form.add_error("cabang", "Akun Anda belum memiliki mapping Cabang pada profil karyawan. Silakan hubungi Administrator.")
                else:
                    sub_branch = str(form.cleaned_data.get("cabang") or "").strip()
                    if sub_branch and sub_branch.lower() != u_branch.lower():
                        form.add_error("cabang", f"Cabang harus sesuai dengan cabang akun Anda ({u_branch}).")
                    else:
                        form.cleaned_data["cabang"] = u_branch

        if form.is_valid():
            if revision_submission:
                _existing_files = dict(stashed_files)
                if revision_submission.form_data:
                    for k, v in revision_submission.form_data.items():
                        if isinstance(v, dict) and v.get("filename"):
                            _existing_files.setdefault(k, v)
                        elif isinstance(v, list) and v and isinstance(v[0], dict):
                            _existing_files.setdefault(k, v)

                updated_data = serialize_form_data(
                    form.cleaned_data,
                    submission_id=revision_submission.pk,
                    existing_file_data=_existing_files or None,
                )
                updated_data = _re_evaluate_calculated_fields(
                    updated_data, form_def
                )
                if form_def.slug == "permohonan-kontrak":
                    # ↓↓↓ NORMALIZE alur_proses_kontrak: Convert checkbox boolean to string values ↓↓↓
                    alur_val = updated_data.get("alur_proses_kontrak")
                    if alur_val in (True, "true", "True", "on", "1", "manual_upload"):
                        updated_data["alur_proses_kontrak"] = "manual_upload"
                    else:
                        updated_data["alur_proses_kontrak"] = "normal"
                    
                    is_supp = bool(updated_data.get("is_support_provided"))
                    updated_data["is_support_provided"] = is_supp
                    updated_data["has_support"] = is_supp
                    if not is_supp:
                        updated_data["tier_support"] = "[]"
                        updated_data["support_promosi"] = ""
                        updated_data["pct_support_promo"] = ""
                        updated_data["frekuensi_pencairan"] = ""
                        updated_data["syarat_pencairan"] = ""
                        updated_data["komponen_biaya"] = ""
                        updated_data["pengecualian_ketentuan_support"] = ""
                    if not updated_data.get("perusahaan") or str(updated_data.get("perusahaan")).strip() in ("", "-- Select --", "—"):
                        from .company_profiles import resolve_company_profile
                        comp_prof = resolve_company_profile(form_data=updated_data, user=request.user)
                        updated_data["perusahaan"] = comp_prof.get("display_name", "PT Anugrah Cemerlang Abadi")
                    if updated_data.get("tanggal_mulai") and updated_data.get("tanggal_berakhir"):
                        from .company_profiles import calculate_contract_duration
                        calc_durasi = calculate_contract_duration(
                            updated_data.get("tanggal_mulai"),
                            updated_data.get("tanggal_berakhir"),
                        )
                        if calc_durasi:
                            updated_data["durasi"] = calc_durasi

                if form_def.slug == "pengajuan-biaya":
                    updated_data = _process_pengajuan_biaya_data(updated_data, revision_submission.pk, request)
                    ok_pic, err_pic = _validate_pengajuan_biaya_single_pic_data(updated_data)
                    if not ok_pic:
                        messages.error(request, err_pic)
                        return redirect("forms_workflows:form_submit", slug=form_def.slug)
                elif form_def.slug == "release-credit-limit":
                    updated_data = _process_release_credit_limit_data(updated_data, revision_submission.pk, request, is_submit=True)

                from .workflow_engine import handle_resubmit_revision

                handle_resubmit_revision(revision_submission, updated_data, user=request.user)

                messages.success(
                    request,
                    f"Revisi SPK #{revision_submission.id} berhasil dikirim ulang ke Tahap 1 (ASM).",
                )
                return redirect(
                    "forms_workflows:submission_detail",
                    submission_id=revision_submission.id,
                )

            if form_def.slug == "pengajuan-biaya":
                ok_pic_pre, err_pic_pre = _validate_pengajuan_biaya_single_pic_data(form.cleaned_data)
                if not ok_pic_pre:
                    messages.error(request, err_pic_pre)
                    return redirect("forms_workflows:form_submit", slug=form_def.slug)

            submission = draft or FormSubmission(
                form_definition=form_def,
                submitter=user_or_none,
                submission_ip=get_client_ip(request),
                user_agent=request.META.get("HTTP_USER_AGENT", ""),
            )
            if not submission.pk:
                submission.form_data = {}
                submission.save()

            # Merge stashed files with any draft file data so files
            # uploaded on a previous attempt are preserved.
            _existing_files = dict(stashed_files)
            if draft and draft.form_data:
                for k, v in draft.form_data.items():
                    if isinstance(v, dict) and v.get("filename"):
                        _existing_files.setdefault(k, v)
                    elif isinstance(v, list) and v and isinstance(v[0], dict):
                        _existing_files.setdefault(k, v)

            submission.form_data = serialize_form_data(
                form.cleaned_data,
                submission_id=submission.pk,
                existing_file_data=_existing_files or None,
            )
            if form_def.slug == "permohonan-kontrak":
                # ↓↓↓ NORMALIZE alur_proses_kontrak: Convert checkbox boolean to string values ↓↓↓
                alur_val = submission.form_data.get("alur_proses_kontrak")
                if alur_val in (True, "true", "True", "on", "1", "manual_upload"):
                    submission.form_data["alur_proses_kontrak"] = "manual_upload"
                else:
                    submission.form_data["alur_proses_kontrak"] = "normal"
                
                from .company_profiles import (
                    calculate_contract_duration,
                    format_official_spk_number,
                    get_next_spk_sequence,
                    resolve_company_profile,
                )
                if submission.form_data.get("tanggal_mulai") and submission.form_data.get("tanggal_berakhir"):
                    calc_durasi = calculate_contract_duration(
                        submission.form_data.get("tanggal_mulai"),
                        submission.form_data.get("tanggal_berakhir"),
                    )
                    if calc_durasi:
                        submission.form_data["durasi"] = calc_durasi
                import re
                cabang = submission.form_data.get("cabang") or "PUSAT"
                brand = submission.form_data.get("brand") or "LADY"
                perusahaan = submission.form_data.get("perusahaan")
                current_spk = str(submission.form_data.get("nomor_spk") or "").strip()
                m_curr = re.match(r"^(?:No\.\s*)?(\d+)/", current_spk) if current_spk else None

                from django.db import transaction
                with transaction.atomic():
                    FormDefinition.objects.select_for_update().get(pk=form_def.pk)
                    ep = getattr(request.user, "employee_profile", None)
                    user_company = ep.company if ep and ep.company else None
                    if not perusahaan or str(perusahaan).strip() in ("", "-- Select --", "—"):
                        perusahaan = user_company
                    comp_prof = resolve_company_profile(
                        form_data={"cabang": cabang, "brand": brand, "perusahaan": perusahaan},
                        user=request.user,
                    )
                    if not perusahaan or str(perusahaan).strip() in ("", "-- Select --", "—"):
                        perusahaan = user_company or comp_prof.get("display_name", "PT Anugrah Cemerlang Abadi")
                    submission.form_data["perusahaan"] = perusahaan

                    latest_seq = get_next_spk_sequence(
                        cabang=cabang,
                        brand=None,
                        perusahaan=perusahaan,
                        year=timezone.now().year,
                        form_slug=form_def.slug,
                        exclude_submission_id=submission.id,
                        company_profile=comp_prof,
                    )
                    
                    already_taken = False
                    if current_spk and not ("OTOMATIS" in current_spk.upper() or current_spk.startswith("AUTO-") or "{" in current_spk or current_spk.startswith("SPK-") or "____" in current_spk):
                        already_taken = FormSubmission.objects.filter(
                            form_definition=form_def,
                            form_data__nomor_spk=current_spk,
                        ).exclude(id=submission.id).exclude(status__in=["draft", "withdrawn"]).exists()

                    if already_taken or not current_spk or not m_curr or "OTOMATIS" in current_spk.upper() or current_spk.startswith("AUTO-") or "{" in current_spk or current_spk.startswith("SPK-") or "____" in current_spk:
                        assigned_seq = latest_seq
                    else:
                        curr_num = int(m_curr.group(1))
                        assigned_seq = curr_num

                    candidate_spk = format_official_spk_number(
                        nomor=assigned_seq,
                        brand=brand,
                        cabang=cabang,
                        date_val=timezone.now(),
                        company_profile=comp_prof,
                        perusahaan=perusahaan,
                    )
                    # Collision guard loop to guarantee zero duplicate SPK numbers against active/submitted forms
                    while FormSubmission.objects.filter(
                        form_definition=form_def,
                        form_data__nomor_spk=candidate_spk,
                    ).exclude(id=submission.id).exclude(status__in=["draft", "withdrawn"]).exists():
                        assigned_seq += 1
                        candidate_spk = format_official_spk_number(
                            nomor=assigned_seq,
                            brand=brand,
                            cabang=cabang,
                            date_val=timezone.now(),
                            company_profile=comp_prof,
                            perusahaan=perusahaan,
                        )

                    submission.form_data["nomor_spk"] = candidate_spk

                if not submission.form_data.get("kota_penandatanganan") or form_def.slug == "permohonan-kontrak":
                    submission.form_data["kota_penandatanganan"] = "Bandung"
                is_supp = bool(submission.form_data.get("is_support_provided"))
                submission.form_data["is_support_provided"] = is_supp
                submission.form_data["has_support"] = is_supp
                if not is_supp:
                    submission.form_data["tier_support"] = "[]"
                    submission.form_data["support_promosi"] = ""
                    submission.form_data["pct_support_promo"] = ""
                    submission.form_data["frekuensi_pencairan"] = ""
                    submission.form_data["syarat_pencairan"] = ""
                    submission.form_data["komponen_biaya"] = ""
                    submission.form_data["pengecualian_ketentuan_support"] = ""
            if form_def.slug == "pengajuan-biaya":
                submission.form_data = _process_pengajuan_biaya_data(submission.form_data, submission.pk, request)
                submission.save(update_fields=["form_data"])
                ok_pic, err_pic = _validate_pengajuan_biaya_single_pic(submission)
                if not ok_pic:
                    messages.error(request, err_pic)
                    return redirect("forms_workflows:form_submit", slug=form_def.slug)
                ok_lim, err_lim = _validate_pengajuan_biaya_limit(submission)
                if not ok_lim:
                    messages.error(request, err_lim)
                    return redirect("forms_workflows:form_submit", slug=form_def.slug)
            elif form_def.slug == "release-credit-limit":
                submission.form_data = _process_release_credit_limit_data(submission.form_data, submission.pk, request, is_submit=True)
                submission.save(update_fields=["form_data"])

            submission.form_data = _re_evaluate_calculated_fields(
                submission.form_data, form_def
            )

            # ── Payment gate ──────────────────────────────────────────
            if form_def.payment_enabled and form_def.payment_provider:
                submission.status = "pending_payment"
                submission.save()
                AuditLog.objects.create(
                    action="submit",
                    object_type="FormSubmission",
                    object_id=submission.id,
                    user=user_or_none,
                    user_ip=get_client_ip(request),
                    comments="Form validated, redirecting to payment",
                )
                return redirect(
                    "forms_workflows:payment_initiate",
                    submission_id=submission.id,
                )

            submission.status = "submitted"
            submission.submitted_at = timezone.now()
            submission.save()

            if form_def.slug == "permohonan-kontrak" and submission.submitter:
                FormSubmission.objects.filter(
                    form_definition=form_def,
                    submitter=submission.submitter,
                    status="draft",
                ).exclude(id=submission.id).delete()

            AuditLog.objects.create(
                action="submit",
                object_type="FormSubmission",
                object_id=submission.id,
                user=user_or_none,
                user_ip=get_client_ip(request),
                comments="Form submitted" + (" (anonymous)" if is_anonymous else ""),
            )

            create_approval_tasks(submission)

            # ── Success page / redirect routing ────────────────────────────
            form_data = submission.form_data or {}

            # 1. Check conditional redirect rules first
            if form_def.success_redirect_rules:
                from .conditions import evaluate_conditions

                rules = form_def.success_redirect_rules
                if isinstance(rules, list):
                    for rule in rules:
                        url = rule.pop("url", "")
                        if url and evaluate_conditions(rule, form_data):
                            rule["url"] = url  # restore for future evals
                            return redirect(_pipe_answer_tokens(url, form_data))
                        rule["url"] = url

            # 2. Static redirect URL
            if form_def.success_redirect_url:
                return redirect(
                    _pipe_answer_tokens(form_def.success_redirect_url, form_data)
                )

            # 3. Custom success message (rendered on a dedicated page)
            if form_def.success_message:
                return redirect(
                    reverse(
                        "forms_workflows:submission_success",
                        kwargs={"submission_id": submission.id},
                    )
                )

            # 4. Default behaviour
            if is_anonymous:
                return redirect(
                    "forms_workflows:public_submission_confirmation",
                )

            messages.success(request, "Formulir berhasil dikirimkan.")
            return redirect("forms_workflows:form_submission_hub", slug=form_def.slug)
    else:
        if revision_submission:
            initial_data = revision_submission.form_data or {}
            form = DynamicForm(
                form_definition=form_def,
                user=user_or_none,
                initial_data=initial_data,
                is_revision=True,
                revision_id=revision_submission.id,
            )
        else:
            initial_data = dict(draft.form_data) if draft and draft.form_data else {}
            if user_or_none and not draft:
                ep = getattr(user_or_none, "employee_profile", None)
                if ep:
                    if ep.branch:
                        initial_data.setdefault("cabang", ep.branch)
                    if ep.company:
                        initial_data.setdefault("perusahaan", ep.company)
                signing_city = resolve_default_signing_city(user_or_none)
                if signing_city:
                    initial_data.setdefault("kota_penandatanganan", signing_city)
                if form_def.slug == "pengajuan-biaya":
                    today_str = timezone.now().strftime("%Y-%m-%d")
                    if not initial_data.get("tanggal_pengajuan"):
                        initial_data["tanggal_pengajuan"] = today_str
                    if not initial_data.get("tanggal_transfer_dana"):
                        initial_data["tanggal_transfer_dana"] = today_str
                    curr_no = str(initial_data.get("nomor_pengajuan") or "").strip()
                    if not curr_no or curr_no == "Auto Number" or "AUTO" in curr_no.upper() or curr_no.startswith("PB/"):
                        initial_data["nomor_pengajuan"] = _generate_fpb_number(
                            user=user_or_none,
                            cabang=initial_data.get("cabang"),
                            tanggal_str=initial_data.get("tanggal_pengajuan"),
                        )
                    dyn_cfg = _get_pengajuan_biaya_master_config(cabang=initial_data.get("cabang"))
                    init_kat = initial_data.get("kategori_barang") or "ATK"
                    init_pic = (dyn_cfg["kategori_mapping"].get(init_kat) or {}).get("pic") or "Rina Kartika"
                    if not initial_data.get("pic") or initial_data.get("pic") == "General Affair (GA)":
                        initial_data["pic"] = init_pic
                    initial_data.setdefault("limit_anggaran", dyn_cfg["limit_anggaran"])
                    initial_data.setdefault("limit_terpakai", dyn_cfg["limit_terpakai"])
                    initial_data.setdefault("sisa_limit", dyn_cfg["sisa_limit"])
                if form_def.slug == "permohonan-kontrak":
                    initial_data["kota_penandatanganan"] = "Bandung"
                    from .company_profiles import (
                        get_next_spk_sequence,
                        format_official_spk_number,
                        resolve_company_profile,
                    )
                    cabang = initial_data.get("cabang") or (ep.branch if ep and ep.branch else "PUSAT")
                    initial_data["cabang"] = cabang
                    brand = initial_data.get("brand")
                    today = timezone.now().date()
                    comp_prof = resolve_company_profile(form_data=initial_data, user=user_or_none)
                    if not initial_data.get("perusahaan") or str(initial_data.get("perusahaan")).strip() in ("", "-- Select --", "—"):
                        initial_data["perusahaan"] = comp_prof.get("display_name", "PT Anugrah Cemerlang Abadi")
                    if cabang:
                        seq = get_next_spk_sequence(
                            cabang=cabang,
                            brand=None,
                            perusahaan=initial_data.get("perusahaan"),
                            year=today.year,
                            form_slug=form_def.slug,
                            company_profile=comp_prof,
                        )
                        initial_data.setdefault(
                            "nomor_spk",
                            format_official_spk_number(
                                nomor=seq,
                                brand=brand,
                                cabang=cabang,
                                date_val=today,
                                company_profile=comp_prof,
                                perusahaan=initial_data.get("perusahaan"),
                            ),
                        )
                    else:
                        initial_data["nomor_spk"] = ""
            form = DynamicForm(
                form_definition=form_def, user=user_or_none, initial_data=initial_data
            )

    form_enhancements_config = json.dumps(form.get_enhancements_config())

    captcha_site_key = ""
    if form_def.enable_captcha:
        from django.conf import settings as django_settings

        captcha_site_key = getattr(
            django_settings, "FORMS_WORKFLOWS_CAPTCHA_SITE_KEY", ""
        )

    last_revision_task = None
    revision_notice_meta = None
    if revision_submission:
        last_revision_task, revision_notice_meta = _get_latest_revision_context(revision_submission)

    _pb_ep = getattr(user_or_none, "employee_profile", None) if user_or_none else None
    _pb_user_branch = str(getattr(_pb_ep, "branch", "") or "").strip() if _pb_ep else ""
    _pb_missing_branch = bool(
        form_def.slug == "pengajuan-biaya"
        and user_or_none
        and not getattr(user_or_none, "is_superuser", False)
        and not _pb_user_branch
    )

    rcl_posted_so_items = None
    if request.method == "POST" and form_def.slug == "release-credit-limit":
        raw_so_post = request.POST.get("so_items")
        if raw_so_post:
            try:
                parsed_so = json.loads(raw_so_post)
                if isinstance(parsed_so, list):
                    rcl_posted_so_items = parsed_so
            except (json.JSONDecodeError, TypeError):
                rcl_posted_so_items = None

    company_bank_payload = None
    brand_options_payload = None
    if form_def.slug == "permohonan-kontrak":
        from .company_profiles import get_company_bank_accounts_frontend_payload
        company_bank_payload = get_company_bank_accounts_frontend_payload()
        brand_field = form_def.fields.filter(field_name="brand").select_related("shared_option_list").first()
        opts = []
        if brand_field and brand_field.shared_option_list and isinstance(brand_field.shared_option_list.items, list):
            for it in brand_field.shared_option_list.items:
                if isinstance(it, dict):
                    val = str(it.get("value") or it.get("label") or "").strip()
                    lbl = str(it.get("label") or val).strip()
                else:
                    val = str(it or "").strip()
                    lbl = val
                if val:
                    opts.append({"value": val, "label": lbl})
        brand_options_payload = opts

    return render(
        request,
        "django_forms_workflows/form_submit.html",
        {
            "form_def": form_def,
            "form": form,
            "is_draft": draft is not None,
            "draft_id": draft.id if draft else None,
            "draft": draft,
            "active_server_draft": active_server_draft,
            "rcl_posted_so_items": rcl_posted_so_items,
            "is_revision": revision_submission is not None,
            "revision_id": revision_submission.id if revision_submission else None,
            "revision_submission": revision_submission,
            "last_revision_task": last_revision_task,
            "revision_notice_meta": revision_notice_meta,
            "form_enhancements_config": form_enhancements_config,
            "is_anonymous": is_anonymous,
            "captcha_site_key": captcha_site_key,
            "pengajuan_biaya_user_branch": _pb_user_branch,
            "pengajuan_biaya_missing_branch": _pb_missing_branch,
            "company_bank_payload": company_bank_payload,
            "brand_options_payload": brand_options_payload,
        },
    )


@xframe_options_exempt
def form_embed(request, slug):
    """Render a form in a minimal layout for iframe embedding."""
    form_def = get_object_or_404(FormDefinition, slug=slug, is_active=True)

    if not form_def.embed_enabled:
        return HttpResponseForbidden("Embedding is not enabled for this form.")

    is_anonymous = not request.user.is_authenticated

    # Authentication gate (same as form_submit but no redirect — just 403)
    if not is_anonymous:
        if not user_can_view_form(request.user, form_def) or not user_can_submit_form(
            request.user, form_def
        ):
            return HttpResponseForbidden("Permission denied.")

    # Submission controls
    if form_def.close_date and timezone.now() >= form_def.close_date:
        return render(
            request,
            "django_forms_workflows/embed_success.html",
            {
                "form_def": form_def,
                "success_message": "This form is no longer accepting submissions.",
            },
        )
    if form_def.max_submissions is not None:
        count = (
            FormSubmission.objects.filter(form_definition=form_def)
            .exclude(status="draft")
            .count()
        )
        if count >= form_def.max_submissions:
            return render(
                request,
                "django_forms_workflows/embed_success.html",
                {
                    "form_def": form_def,
                    "success_message": (
                        "This form has reached its maximum number of submissions."
                    ),
                },
            )

    user_or_none = request.user if not is_anonymous else None
    theme = request.GET.get("theme", "")
    # Sanitise accent_color to a valid hex colour to prevent CSS injection
    _raw_accent = request.GET.get("accent_color", "")
    accent_color = (
        _raw_accent if re.fullmatch(r"#[0-9a-fA-F]{3,8}", _raw_accent) else ""
    )

    if request.method == "POST":
        # Rate limit anonymous
        if is_anonymous and not check_rate_limit(request, slug):
            return render(
                request,
                "django_forms_workflows/embed_success.html",
                {
                    "form_def": form_def,
                    "success_message": (
                        "Too many submissions. Please try again later."
                    ),
                },
            )

        stashed_files = (
            _stash_uploaded_files(request.FILES, form_def) if request.FILES else {}
        )

        form = DynamicForm(
            form_definition=form_def,
            user=user_or_none,
            data=request.POST,
            files=request.FILES,
            stashed_files=stashed_files or None,
        )

        if form.is_valid() and form_def.slug == "pengajuan-biaya":
            m_val = str(form.cleaned_data.get("metode_pembayaran") or "").strip().lower()
            is_tunai_m = ("kas kecil" in m_val or "tunai" in m_val or "petty cash" in m_val or "cash" in m_val)
            if not is_tunai_m and not str(form.cleaned_data.get("nama_bank") or "").strip():
                form.add_error("nama_bank", "Nama Bank / Nomor Virtual Account wajib diisi untuk metode pembayaran ini.")
            if not request.user.is_superuser:
                ep_post = getattr(request.user, "employee_profile", None)
                u_branch = str(getattr(ep_post, "branch", "") or "").strip() if ep_post else ""
                if not u_branch:
                    form.add_error("cabang", "Akun Anda belum memiliki mapping Cabang pada profil karyawan. Silakan hubungi Administrator.")
                else:
                    sub_branch = str(form.cleaned_data.get("cabang") or "").strip()
                    if sub_branch and sub_branch.lower() != u_branch.lower():
                        form.add_error("cabang", f"Cabang harus sesuai dengan cabang akun Anda ({u_branch}).")
                    else:
                        form.cleaned_data["cabang"] = u_branch

        if form.is_valid():
            submission = FormSubmission(
                form_definition=form_def,
                submitter=user_or_none,
                submission_ip=get_client_ip(request),
                user_agent=request.META.get("HTTP_USER_AGENT", ""),
            )
            submission.form_data = {}
            submission.save()

            submission.form_data = serialize_form_data(
                form.cleaned_data,
                submission_id=submission.pk,
                existing_file_data=stashed_files or None,
            )
            if form_def.slug == "pengajuan-biaya":
                submission.form_data = _process_pengajuan_biaya_data(submission.form_data, submission.pk, request)
                submission.save(update_fields=["form_data"])
                ok_pic, err_pic = _validate_pengajuan_biaya_single_pic(submission)
                if not ok_pic:
                    messages.error(request, err_pic)
                    return redirect("forms_workflows:form_submit", slug=form_def.slug)
                ok_lim, err_lim = _validate_pengajuan_biaya_limit(submission)
                if not ok_lim:
                    messages.error(request, err_lim)
                    return redirect("forms_workflows:form_submit", slug=form_def.slug)
            elif form_def.slug == "release-credit-limit":
                submission.form_data = _process_release_credit_limit_data(submission.form_data, submission.pk, request, is_submit=True)
                submission.save(update_fields=["form_data"])

            submission.form_data = _re_evaluate_calculated_fields(
                submission.form_data, form_def
            )

            # Payment gate
            if form_def.payment_enabled and form_def.payment_provider:
                submission.status = "pending_payment"
                submission.save()
                return redirect(
                    reverse(
                        "forms_workflows:payment_initiate",
                        kwargs={"submission_id": submission.id},
                    )
                )

            submission.status = "submitted"
            submission.submitted_at = timezone.now()
            submission.save()

            if form_def.slug == "permohonan-kontrak" and submission.submitter:
                FormSubmission.objects.filter(
                    form_definition=form_def,
                    submitter=submission.submitter,
                    status="draft",
                ).exclude(id=submission.id).delete()

            AuditLog.objects.create(
                action="submit",
                object_type="FormSubmission",
                object_id=submission.id,
                user=user_or_none,
                user_ip=get_client_ip(request),
                comments="Form submitted (embed)",
            )
            create_approval_tasks(submission)

            # Render inline success (no redirect)
            success_message = ""
            if form_def.success_message:
                success_message = _pipe_answer_tokens(
                    form_def.success_message, submission.form_data or {}
                )

            return render(
                request,
                "django_forms_workflows/embed_success.html",
                {
                    "form_def": form_def,
                    "submission": submission,
                    "success_message": success_message,
                    "theme": theme,
                    "accent_color": accent_color,
                },
            )
    else:
        form = DynamicForm(form_definition=form_def, user=user_or_none)

    form_enhancements_config = json.dumps(form.get_enhancements_config())

    captcha_site_key = ""
    if form_def.enable_captcha:
        from django.conf import settings as django_settings

        captcha_site_key = getattr(
            django_settings, "FORMS_WORKFLOWS_CAPTCHA_SITE_KEY", ""
        )

    response = render(
        request,
        "django_forms_workflows/form_embed.html",
        {
            "form_def": form_def,
            "form": form,
            "form_enhancements_config": form_enhancements_config,
            "captcha_site_key": captcha_site_key,
            "theme": theme,
            "accent_color": accent_color,
        },
    )

    # Handle cross-origin CSRF cookie for third-party iframe
    if hasattr(request, "META"):
        from django.conf import settings as django_settings

        response.set_cookie(
            django_settings.CSRF_COOKIE_NAME,
            request.META.get("CSRF_COOKIE", ""),
            samesite="None",
            secure=True,
            httponly=False,
        )

    return response


def _pipe_answer_tokens(text, form_data):
    """Replace {field_name} tokens in *text* with values from *form_data*.

    Unresolved tokens are replaced with an empty string so the output is
    always safe to display or use as a URL.
    """

    def _repl(m):
        val = form_data.get(m.group(1), "")
        if isinstance(val, list):
            return ", ".join(str(v) for v in val)
        return str(val)

    return re.sub(r"\{(\w+)\}", _repl, text)


def submission_success(request, submission_id):
    """Custom success page with answer-piped content."""
    submission = get_object_or_404(FormSubmission, id=submission_id)
    form_def = submission.form_definition
    form_data = submission.form_data or {}

    rendered_message = _pipe_answer_tokens(form_def.success_message, form_data)

    return render(
        request,
        "django_forms_workflows/submission_success.html",
        {
            "form_def": form_def,
            "submission": submission,
            "success_message": rendered_message,
        },
    )


def public_submission_confirmation(request):
    """Thank-you page shown after an anonymous (public) form submission."""
    return render(request, "django_forms_workflows/public_submission_confirmation.html")


@require_http_methods(["POST"])
def form_auto_save(request, slug):
    """Auto-save form draft via AJAX (authenticated users only)."""
    if not request.user.is_authenticated:
        return JsonResponse(
            {"success": False, "error": "Login required for draft saving"},
            status=403,
        )
    form_def = get_object_or_404(FormDefinition, slug=slug, is_active=True)

    # Check permissions — view access is a prerequisite for submit access
    if not user_can_view_form(request.user, form_def) or not user_can_submit_form(
        request.user, form_def
    ):
        return JsonResponse(
            {"success": False, "error": "Permission denied"}, status=403
        )

    try:
        # Parse JSON data and strip any browser/Django meta-keys that should
        # never be stored as form data (defense-in-depth alongside the JS fix).
        _auto_save_skip = {"csrfmiddlewaretoken", "save_draft", "submit", "draft_id"}
        raw = json.loads(request.body)
        data = {k: v for k, v in raw.items() if k not in _auto_save_skip}

        # Defense-in-depth: Never allow auto-save to write or update drafts when editing a revision
        is_revision_request = bool(
            raw.get("revision_id")
            or raw.get("revision")
            or request.GET.get("revision_id")
            or request.GET.get("revision")
            or request.POST.get("revision_id")
            or request.POST.get("revision")
        )
        if is_revision_request:
            return JsonResponse({
                "success": True,
                "draft_id": None,
                "ignored": True,
                "message": "Auto-save is disabled in revision mode."
            })

        # Upsert draft.  We avoid update_or_create so we can set
        # _skip_change_history *before* save() fires the signal.
        explicit_draft_id = (
            raw.get("draft_id")
            or request.GET.get("draft_id")
            or request.GET.get("draft")
        )
        draft = None
        if explicit_draft_id:
            try:
                draft = FormSubmission.objects.filter(
                    id=explicit_draft_id,
                    form_definition=form_def,
                    submitter=request.user,
                    status="draft",
                ).first()
            except (ValueError, TypeError):
                draft = None
            if not draft:
                return JsonResponse({
                    "success": True,
                    "draft_id": None,
                    "ignored": True,
                    "message": "Draft sudah tidak aktif.",
                })
        elif form_def.slug != "release-credit-limit":
            draft = FormSubmission.objects.filter(
                form_definition=form_def,
                submitter=request.user,
                status="draft",
            ).order_by("-id").first()
        if not draft:
            # Lazy creation guard: Only persist if user has entered substantive data
            substantive_keys = [
                "kode_customer_jde", "nama_toko", "nama_pemilik",
                "nomor_nik", "nomor_npwp", "nomor_identitas", "no_telepon", "alamat_toko"
            ]
            has_substantive = any(bool(str(data.get(k, "")).strip()) for k in substantive_keys)
            if not has_substantive:
                return JsonResponse({
                    "success": True,
                    "draft_id": None,
                    "ignored": True,
                    "message": "Form empty or only defaults, draft creation skipped."
                })
            draft = FormSubmission(
                form_definition=form_def,
                submitter=request.user,
                status="draft",
            )

        if form_def.slug == "permohonan-kontrak":
            from .company_profiles import (
                format_official_spk_number,
                get_next_spk_sequence,
                resolve_company_profile,
            )
            import re
            brand = data.get("brand")
            if not brand or str(brand).strip() in ("", "-- Select --", "—"):
                data["nomor_spk"] = ""
            else:
                cabang = data.get("cabang") or "PUSAT"
                perusahaan = data.get("perusahaan")
                today = timezone.now().date()
                current_spk = str(data.get("nomor_spk", "")).strip()
                m_curr = re.match(r"^(?:No\.\s*)?(\d+)/", current_spk) if current_spk else None
                need_assign = (
                    not current_spk
                    or "OTOMATIS" in current_spk.upper()
                    or current_spk.startswith("AUTO-")
                    or "{" in current_spk
                    or current_spk.startswith("SPK-")
                    or "____" in current_spk
                    or "No." in current_spk
                    or "/SK-" not in current_spk
                )

                comp_prof = resolve_company_profile(form_data=data, user=request.user)
                if not perusahaan or str(perusahaan).strip() in ("", "-- Select --", "—"):
                    ep = getattr(request.user, "employee_profile", None)
                    user_company = ep.company if ep and ep.company else None
                    perusahaan = user_company or comp_prof.get("display_name", "PT Anugrah Cemerlang Abadi")
                    data["perusahaan"] = perusahaan

                if need_assign:
                    if m_curr:
                        seq = int(m_curr.group(1))
                    else:
                        seq = get_next_spk_sequence(
                            cabang=cabang,
                            brand=None,
                            perusahaan=perusahaan,
                            year=today.year,
                            form_slug=form_def.slug,
                            exclude_submission_id=draft.id if draft.pk else None,
                            company_profile=comp_prof,
                        )
                    data["nomor_spk"] = format_official_spk_number(
                        nomor=seq,
                        brand=brand,
                        cabang=cabang,
                        date_val=today,
                        company_profile=comp_prof,
                        perusahaan=perusahaan,
                    )

        elif form_def.slug == "release-credit-limit":
            import re as _re_rcl
            for numeric_key in ("nomor_so", "total_so", "kode_customer_jde", "no_telepon"):
                if numeric_key in data and data[numeric_key] is not None:
                    data[numeric_key] = _re_rcl.sub(r"[^0-9]", "", str(data[numeric_key]))
            if "so_items" in data:
                try:
                    raw_items = json.loads(data["so_items"]) if isinstance(data["so_items"], str) else data["so_items"]
                    if isinstance(raw_items, list):
                        for blk in raw_items:
                            if isinstance(blk, dict) and isinstance(blk.get("orders"), list):
                                for ord_row in blk["orders"]:
                                    if isinstance(ord_row, dict):
                                        if "nomor_so" in ord_row:
                                            ord_row["nomor_so"] = _re_rcl.sub(r"[^0-9]", "", str(ord_row.get("nomor_so") or ""))
                                        if "total_so" in ord_row:
                                            t_digits = _re_rcl.sub(r"[^0-9]", "", str(ord_row.get("total_so") or ""))
                                            ord_row["total_so"] = int(t_digits) if t_digits else 0
                        data["so_items"] = json.dumps(raw_items)
                except (json.JSONDecodeError, TypeError, ValueError):
                    pass

        draft.form_data = data
        draft.submission_ip = get_client_ip(request)
        draft.user_agent = request.META.get("HTTP_USER_AGENT", "")

        # Skip audit logging for auto-saves — they fire every
        # ~30 seconds and would generate excessive AuditLog /
        # ChangeHistory rows.  The draft is already persisted;
        # a proper AuditLog entry is written on explicit "Save Draft"
        # or "Submit".
        draft._skip_change_history = True
        draft.save()

        return JsonResponse(
            {
                "success": True,
                "message": "Draft saved",
                "draft_id": draft.id,
                "saved_at": draft.created_at.isoformat(),
            }
        )

    except Exception:
        logger.error(f"Auto-save error for form {slug}", exc_info=True)
        return JsonResponse(
            {"success": False, "error": "An internal error occurred."}, status=500
        )


def _is_global_admin_user(user) -> bool:
    """Return True if user is Superuser or member of MIS (full cross-form & cross-branch access)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    return bool(getattr(user, "is_superuser", False) or user.groups.filter(name="MIS").exists())


def _is_branch_scoped_role_name(group_name: str) -> bool:
    """Return True if group name represents a branch-scoped approver role."""
    name_lower = (group_name or "").strip().lower()
    if not name_lower:
        return False
    national_tokens = (
        "sales national manager",
        "regional sales operation manager",
        "general manager sales",
        "direksi",
        "commercial director",
        "sales support",
        "legal team",
        "mis",
        "pic pusat",
        "atasan pic pusat",
    )
    if any(t in name_lower for t in national_tokens):
        return False
    branch_tokens = (
        "accounting",
        "accounting cabang",
        "finance accounting tax",
        "finance and accounting",
        "sales area manager",
        "branch manager",
        "area sales manager",
        "kasir cabang",
        "atasan cabang",
        "manager cabang",
    )
    return any(t in name_lower for t in branch_tokens)


def _get_user_profile_branch(user):
    ep = getattr(user, "employee_profile", None)
    br = getattr(ep, "branch", None) if ep else None
    return str(br).strip() if br and str(br).strip() else None


def _filter_tasks_for_user_scope(tasks_qs, user):
    """Enforce stage-membership and branch isolation on ApprovalTask querysets."""
    if _is_global_admin_user(user):
        return tasks_qs

    from .services.branch_resolver import branch_matches, resolve_submission_branch

    user_groups = user.groups.all()
    delegated_ids = list(
        TaskDelegation.objects.filter(delegated_to=user, status="pending").values_list("task_id", flat=True)
    )
    delegated_id_set = set(delegated_ids)

    scoped_qs = tasks_qs.exclude(
        workflow_stage__order=5,
        submission__form_definition__slug="pengajuan-biaya"
    ).filter(
        models.Q(assigned_to=user)
        | models.Q(completed_by=user)
        | models.Q(id__in=delegated_ids)
        | (
            models.Q(assigned_group__in=user_groups, assigned_to__isnull=True)
            & models.Q(
                workflow_stage__stageapprovalgroup__group__in=user_groups,
                workflow_stage__stageapprovalgroup__role="approval",
                workflow_stage__stageapprovalgroup__group_id=models.F("assigned_group_id"),
            )
        )
    ).distinct()

    user_branch = _get_user_profile_branch(user)
    if not user_branch:
        return scoped_qs

    allowed_ids = []
    for t in scoped_qs.select_related(
        "submission__submitter__employee_profile",
        "assigned_group",
        "workflow_stage",
    ):
        if t.assigned_to_id == user.id or t.completed_by_id == user.id or t.id in delegated_id_set:
            allowed_ids.append(t.id)
            continue
        if t.assigned_to_id is not None:
            continue
        grp_name = t.assigned_group.name if t.assigned_group else ""
        if grp_name and _is_branch_scoped_role_name(grp_name):
            sub_branch = resolve_submission_branch(t.submission)
            if not branch_matches(sub_branch, user_branch):
                continue
        allowed_ids.append(t.id)
    return tasks_qs.filter(id__in=allowed_ids)


def _filter_completed_submissions_for_user_scope(user, history_statuses):
    """Return FormSubmission queryset scoped to stages & branches user is authorized for."""
    if _is_global_admin_user(user):
        return FormSubmission.objects.filter(status__in=history_statuses)

    from .services.branch_resolver import branch_matches, resolve_submission_branch

    user_groups = user.groups.all()
    user_branch = _get_user_profile_branch(user)

    candidate_tasks = (
        ApprovalTask.objects.filter(
            status__in=["pending", "approved", "rejected"],
            submission__status__in=history_statuses,
        )
        .filter(
            models.Q(assigned_to=user)
            | models.Q(completed_by=user)
            | models.Q(delegations__delegated_to=user)
            | (
                models.Q(assigned_group__in=user_groups)
                & models.Q(
                    workflow_stage__stageapprovalgroup__group__in=user_groups,
                    workflow_stage__stageapprovalgroup__role="approval",
                    workflow_stage__stageapprovalgroup__group_id=models.F("assigned_group_id"),
                )
            )
        )
        .select_related("submission__submitter__employee_profile", "assigned_group")
        .distinct()
    )

    allowed_task_sub_ids = set()
    for t in candidate_tasks:
        if t.assigned_to_id == user.id or t.completed_by_id == user.id:
            allowed_task_sub_ids.add(t.submission_id)
            continue
        if t.delegations.filter(delegated_to=user).exists():
            allowed_task_sub_ids.add(t.submission_id)
            continue
        grp_name = t.assigned_group.name if t.assigned_group else ""
        if user_branch and grp_name and _is_branch_scoped_role_name(grp_name):
            sub_branch = resolve_submission_branch(t.submission)
            if not branch_matches(sub_branch, user_branch):
                continue
        allowed_task_sub_ids.add(t.submission_id)

    admin_form_ids = list(
        FormDefinition.objects.filter(admin_groups__in=user_groups).values_list("id", flat=True).distinct()
    )

    return FormSubmission.objects.filter(
        models.Q(id__in=allowed_task_sub_ids)
        | models.Q(submitter=user, status__in=history_statuses)
        | models.Q(form_definition_id__in=admin_form_ids, status__in=history_statuses)
    ).distinct()


def _filter_hub_submissions_for_user_scope(form_def, user):
    """Return FormSubmission queryset for form_submission_hub respecting stage & branch isolation."""
    from .models import StageApprovalGroup
    from .services.branch_resolver import branch_matches, resolve_submission_branch

    user_groups = user.groups.all()
    if _is_global_admin_user(user) or form_def.admin_groups.filter(id__in=user_groups).exists():
        return FormSubmission.objects.filter(form_definition=form_def).filter(
            ~models.Q(status="draft") | models.Q(submitter=user)
        )

    stage_group_names = list(
        StageApprovalGroup.objects.filter(
            stage__workflow__form_definition=form_def,
            role="approval",
            group__in=user_groups,
        )
        .values_list("group__name", flat=True)
        .distinct()
    )
    direct_sub_ids = list(
        ApprovalTask.objects.filter(submission__form_definition=form_def)
        .filter(models.Q(assigned_to=user) | models.Q(completed_by=user) | models.Q(delegations__delegated_to=user))
        .values_list("submission_id", flat=True)
        .distinct()
    )

    user_branch = _get_user_profile_branch(user)

    if not stage_group_names and not direct_sub_ids:
        qs = FormSubmission.objects.filter(form_definition=form_def, submitter=user)
        if user_branch:
            matched_ids = [
                sub.id
                for sub in qs.select_related("submitter__employee_profile")
                if branch_matches(resolve_submission_branch(sub), user_branch)
            ]
            return qs.filter(id__in=matched_ids)
        return qs

    has_national_stage_role = any(not _is_branch_scoped_role_name(gn) for gn in stage_group_names)

    base_qs = FormSubmission.objects.filter(form_definition=form_def).filter(
        ~models.Q(status="draft") | models.Q(submitter=user)
    )
    if has_national_stage_role or not user_branch:
        return base_qs

    # Strictly branch-scoped users only see submissions matching their branch
    allowed_ids = [
        sub.id
        for sub in base_qs.select_related("submitter__employee_profile")
        if branch_matches(resolve_submission_branch(sub), user_branch)
    ]
    return base_qs.filter(id__in=allowed_ids)


@login_required
def form_submission_hub(request, slug):
    """
    Direct Form Submission Hub view.
    Renders a unified submissions table for a specific form definition,
    with header CTA to create a new submission, search bar, status filtering, and sorting.
    """
    form_def = get_object_or_404(FormDefinition, slug=slug, is_active=True)
    user = request.user
    if form_def.category_id and not user.is_superuser and not user_can_access_category(user, form_def.category):
        return _render_kontrak_approver_only_forbidden(request, form_def)
    if form_def.slug in RESTRICTED_INITIATOR_SLUGS and not user_can_initiate_form(user, form_def):
        return _render_kontrak_approver_only_forbidden(request, form_def)
    user_groups = user.groups.all()

    submissions_qs = _filter_hub_submissions_for_user_scope(form_def, user)

    # Filter Bar: Input pencarian: placeholder "Cari no. SPK / toko..."
    search_query = request.GET.get("q", "").strip()
    if search_query:
        submissions_qs = submissions_qs.filter(
            _build_submission_search_q(search_query, form_def.slug, active_pic_only=True)
        ).distinct()

    # Filter Bar: Dropdown filter stage alur statis lurus (SPK Kontrak Toko)
    stage_filter = request.GET.get("stage_filter", "").strip().lower()
    status_filter = request.GET.get("status", "all").strip().lower()

    has_joined_filter = False
    if stage_filter == "stage_1_asm":
        submissions_qs = submissions_qs.filter(
            status__in=["pending_approval", "submitted"],
            approval_tasks__status="pending",
            approval_tasks__workflow_stage__order=1,
        )
        has_joined_filter = True
    elif stage_filter == "stage_2_support":
        submissions_qs = submissions_qs.filter(
            status__in=["pending_approval", "submitted"],
            approval_tasks__status="pending",
            approval_tasks__workflow_stage__order=2,
        )
        has_joined_filter = True
    elif stage_filter == "stage_3_rsom":
        submissions_qs = submissions_qs.filter(
            status__in=["pending_approval", "submitted"],
            approval_tasks__status="pending",
            approval_tasks__workflow_stage__order=3,
        )
        has_joined_filter = True
    elif stage_filter == "waiting_toko":
        submissions_qs = submissions_qs.filter(
            status__in=["pending_approval", "submitted"],
            approval_tasks__status="pending",
            approval_tasks__workflow_stage__order=4,
        ).exclude(signing_tokens__status="signed").exclude(form_data__ttd_toko_image__isnull=False)
        has_joined_filter = True
    elif stage_filter == "stage_4_direksi":
        submissions_qs = submissions_qs.filter(
            status__in=["pending_approval", "submitted"],
            approval_tasks__status="pending",
            approval_tasks__workflow_stage__order=4,
        ).filter(
            models.Q(signing_tokens__status="signed") | models.Q(form_data__ttd_toko_image__isnull=False)
        )
        has_joined_filter = True
    elif stage_filter == "approved":
        submissions_qs = submissions_qs.filter(status="approved")
    elif stage_filter == "rejected":
        submissions_qs = submissions_qs.filter(status="rejected")
    elif stage_filter == "needs_revision":
        submissions_qs = submissions_qs.filter(status="needs_revision")
    elif stage_filter == "draft":
        submissions_qs = submissions_qs.filter(status="draft")
    elif status_filter and status_filter != "all":
        # Fallback to status_filter if stage_filter is not explicitly set
        if status_filter in ["menunggu", "pending", "pending_approval"]:
            submissions_qs = submissions_qs.filter(status__in=["pending_approval", "submitted"])
        elif status_filter in ["needs_revision", "revisi"]:
            submissions_qs = submissions_qs.filter(status="needs_revision")
        elif status_filter in ["disetujui", "approved"]:
            submissions_qs = submissions_qs.filter(status="approved")
        elif status_filter in ["ditolak", "rejected"]:
            submissions_qs = submissions_qs.filter(status="rejected")
        elif status_filter in ["draft"]:
            submissions_qs = submissions_qs.filter(status="draft")

    date_from = request.GET.get("date_from", "").strip()
    date_to = request.GET.get("date_to", "").strip()
    if date_from:
        try:
            submissions_qs = submissions_qs.filter(created_at__date__gte=date.fromisoformat(date_from))
        except ValueError:
            date_from = ""
    if date_to:
        try:
            submissions_qs = submissions_qs.filter(created_at__date__lte=date.fromisoformat(date_to))
        except ValueError:
            date_to = ""

    if has_joined_filter:
        submissions_qs = submissions_qs.distinct()

    # Dynamic options for Right Drawer Advanced Filters (per workflow)
    from .models import FormField, WorkflowStage

    cabang_set = set()
    kategori_set = set()
    jenis_set = set()
    jenis_pengajuan_set = set()
    metode_set = set()
    pic_set = set()
    brand_set = set()
    perusahaan_set = set()
    channel_set = set()
    jenis_pencairan_set = set()
    jenis_produk_set = set()
    jenis_so_set = set()
    pemohon_map = {}

    # Seed choices from FormField definitions so dropdowns work even with 0 submissions
    for _ff_name, _ff_choices in FormField.objects.filter(form_definition=form_def).values_list("field_name", "choices"):
        if not _ff_choices:
            continue
        _items = []
        if isinstance(_ff_choices, list):
            for _c in _ff_choices:
                if isinstance(_c, dict):
                    _items.append(str(_c.get("label") or _c.get("value") or "").strip())
                elif isinstance(_c, (list, tuple)) and _c:
                    _items.append(str(_c[0]).strip())
                else:
                    _items.append(str(_c).strip())
        elif isinstance(_ff_choices, str):
            _items = [x.strip() for x in _ff_choices.splitlines() if x.strip()]
        for _val in _items:
            if not _val:
                continue
            if _ff_name == "cabang":
                cabang_set.add(_val)
            elif _ff_name == "brand":
                brand_set.add(_val)
            elif _ff_name == "perusahaan":
                perusahaan_set.add(_val)
            elif _ff_name == "channel":
                channel_set.add(_val)
            elif _ff_name == "jenis_pencairan_insentif":
                jenis_pencairan_set.add(_val)
            elif _ff_name == "jenis_hold" and form_def.slug == "release-credit-limit":
                jenis_set.add(_val)
            elif _ff_name == "jenis_produk":
                jenis_produk_set.add(_val)
            elif _ff_name == "jenis_so":
                jenis_so_set.add(_val)

    for _sub_id, _sub_uid, _u_fn, _u_ln, _u_name, _fd in submissions_qs.values_list(
        "id",
        "submitter_id",
        "submitter__first_name",
        "submitter__last_name",
        "submitter__username",
        "form_data",
    ):
        if _sub_uid and _sub_uid not in pemohon_map:
            _full = f"{_u_fn or ''} {_u_ln or ''}".strip() or (_u_name or f"User #{_sub_uid}")
            pemohon_map[_sub_uid] = _full
        if not isinstance(_fd, dict):
            continue
        _cab = str(_fd.get("cabang") or "").strip()
        if _cab:
            cabang_set.add(_cab)
        if form_def.slug == "pengajuan-biaya":
            _kat = str(_fd.get("kategori_barang") or "").strip()
            for _part in _kat.split(","):
                _p = _part.strip()
                if _p:
                    kategori_set.add(_p)
            _jp = str(_fd.get("jenis_pengajuan") or "").strip()
            if _jp:
                jenis_pengajuan_set.add(_jp)
            _mp = str(_fd.get("metode_pembayaran") or _fd.get("metode_pencairan") or "").strip()
            if _mp:
                metode_set.add(_mp)
            _pic = str(_fd.get("nama_pic") or _fd.get("pic") or "").strip()
            if _pic:
                pic_set.add(_pic)
        elif form_def.slug == "release-credit-limit":
            _jh = str(_fd.get("jenis_hold") or "").strip()
            if _jh:
                jenis_set.add(_jh)
            _br = str(_fd.get("brand") or "").strip()
            if _br:
                brand_set.add(_br)
            _jprod = str(_fd.get("jenis_produk") or "").strip()
            if _jprod:
                jenis_produk_set.add(_jprod)
            _jso = str(_fd.get("jenis_so") or "").strip()
            if _jso:
                jenis_so_set.add(_jso)
        elif form_def.slug == "permohonan-kontrak":
            _jk = str(_fd.get("jenis_kontrak") or "").strip()
            if _jk:
                jenis_set.add(_jk)
            _br = str(_fd.get("brand") or "").strip()
            if _br:
                brand_set.add(_br)
            _pr = str(_fd.get("perusahaan") or "").strip()
            if _pr:
                perusahaan_set.add(_pr)
            _ch = str(_fd.get("channel") or "").strip()
            if _ch:
                channel_set.add(_ch)
            _jpi = str(_fd.get("jenis_pencairan_insentif") or "").strip()
            if _jpi:
                jenis_pencairan_set.add(_jpi)

    cabang_options = sorted(cabang_set)
    kategori_options = sorted(kategori_set)
    jenis_options = sorted(jenis_set) if jenis_set else (
        ["Baru", "Perpanjangan"] if form_def.slug == "permohonan-kontrak" else []
    )
    jenis_pengajuan_options = sorted(jenis_pengajuan_set)
    metode_options = sorted(metode_set)
    pic_options = sorted(pic_set)
    brand_options = sorted(brand_set)
    perusahaan_options = sorted(perusahaan_set)
    channel_options = sorted(channel_set)
    jenis_pencairan_options = sorted(jenis_pencairan_set)
    jenis_produk_options = sorted(jenis_produk_set)
    jenis_so_options = sorted(jenis_so_set)
    pemohon_options = sorted(
        [{"id": uid, "name": uname} for uid, uname in pemohon_map.items()],
        key=lambda x: x["name"].lower(),
    )

    tahapan_options = []
    if form_def.slug != "permohonan-kontrak":
        tahapan_options = list(
            WorkflowStage.objects.filter(workflow__form_definition=form_def)
            .order_by("order", "id")
            .values("id", "name", "order")
        )

    pemohon_filter = request.GET.get("pemohon", "").strip()
    if pemohon_filter.isdigit():
        submissions_qs = submissions_qs.filter(submitter_id=int(pemohon_filter))
    else:
        pemohon_filter = ""

    tahapan_aktif_filter = request.GET.get("tahapan_aktif", "").strip()
    if tahapan_aktif_filter.isdigit() and form_def.slug != "permohonan-kontrak":
        submissions_qs = submissions_qs.filter(
            status__in=["pending_approval", "submitted"],
            approval_tasks__status="pending",
            approval_tasks__workflow_stage_id=int(tahapan_aktif_filter),
        ).distinct()
    else:
        tahapan_aktif_filter = ""

    cabang_filter = request.GET.get("cabang", "").strip()
    if cabang_filter:
        submissions_qs = submissions_qs.filter(form_data__cabang__iexact=cabang_filter)

    kategori_filter = request.GET.get("kategori", "").strip()
    if kategori_filter and form_def.slug == "pengajuan-biaya":
        submissions_qs = submissions_qs.filter(form_data__kategori_barang__icontains=kategori_filter)

    jenis_pengajuan_filter = request.GET.get("jenis_pengajuan", "").strip()
    if jenis_pengajuan_filter and form_def.slug == "pengajuan-biaya":
        submissions_qs = submissions_qs.filter(form_data__jenis_pengajuan__iexact=jenis_pengajuan_filter)

    metode_filter = request.GET.get("metode", "").strip()
    if metode_filter and form_def.slug == "pengajuan-biaya":
        submissions_qs = submissions_qs.filter(
            models.Q(form_data__metode_pembayaran__iexact=metode_filter)
            | models.Q(form_data__metode_pencairan__iexact=metode_filter)
        )

    pic_filter = request.GET.get("pic", "").strip()
    if pic_filter and form_def.slug == "pengajuan-biaya":
        submissions_qs = submissions_qs.filter(
            models.Q(form_data__nama_pic__iexact=pic_filter)
            | models.Q(form_data__pic__iexact=pic_filter)
        )

    status_transfer_filter = request.GET.get("status_transfer", "").strip().lower()
    if status_transfer_filter == "sudah" and form_def.slug == "pengajuan-biaya":
        submissions_qs = submissions_qs.filter(
            (
                models.Q(form_data__tanggal_transfer_dana__isnull=False)
                & ~models.Q(form_data__tanggal_transfer_dana="")
            )
            | models.Q(form_data__status_transfer_dana__iexact="sudah")
            | models.Q(form_data__status_transfer_dana__iexact="transferred")
        )
    elif status_transfer_filter == "belum" and form_def.slug == "pengajuan-biaya":
        submissions_qs = submissions_qs.exclude(
            (
                models.Q(form_data__tanggal_transfer_dana__isnull=False)
                & ~models.Q(form_data__tanggal_transfer_dana="")
            )
            | models.Q(form_data__status_transfer_dana__iexact="sudah")
            | models.Q(form_data__status_transfer_dana__iexact="transferred")
        )
    else:
        status_transfer_filter = ""

    gm_mode_filter = request.GET.get("gm_mode", "").strip().lower()
    if gm_mode_filter == "manual" and form_def.slug == "pengajuan-biaya":
        submissions_qs = submissions_qs.filter(
            models.Q(form_data__gm_approval_mode__iexact="manual")
            | models.Q(form_data__gm_manual_approved=True)
        )
    elif gm_mode_filter == "digital" and form_def.slug == "pengajuan-biaya":
        submissions_qs = submissions_qs.exclude(
            models.Q(form_data__gm_approval_mode__iexact="manual")
            | models.Q(form_data__gm_manual_approved=True)
        )
    else:
        gm_mode_filter = ""

    nominal_min_raw = request.GET.get("nominal_min", "").strip()
    nominal_max_raw = request.GET.get("nominal_max", "").strip()
    nominal_min = None
    nominal_max = None
    if form_def.slug in ("pengajuan-biaya", "release-credit-limit") and (nominal_min_raw or nominal_max_raw):
        import re as _re
        try:
            nominal_min = int(_re.sub(r"[^\d]", "", nominal_min_raw)) if nominal_min_raw else None
        except ValueError:
            nominal_min = None
            nominal_min_raw = ""
        try:
            nominal_max = int(_re.sub(r"[^\d]", "", nominal_max_raw)) if nominal_max_raw else None
        except ValueError:
            nominal_max = None
            nominal_max_raw = ""
        if nominal_min is not None or nominal_max is not None:
            _nom_key = "total_so" if form_def.slug == "release-credit-limit" else "total_nominal"
            matched_ids = []
            for _sid, _sfd in submissions_qs.values_list("id", "form_data"):
                _raw_nom = (_sfd or {}).get(_nom_key) if isinstance(_sfd, dict) else 0
                try:
                    if isinstance(_raw_nom, (int, float)):
                        _val = int(_raw_nom)
                    else:
                        _digits = _re.sub(r"[^\d]", "", str(_raw_nom or "0"))
                        _val = int(_digits) if _digits else 0
                except Exception:
                    _val = 0
                if nominal_min is not None and _val < nominal_min:
                    continue
                if nominal_max is not None and _val > nominal_max:
                    continue
                matched_ids.append(_sid)
            submissions_qs = submissions_qs.filter(id__in=matched_ids)

    jenis_filter = request.GET.get("jenis", "").strip()
    if jenis_filter:
        if form_def.slug == "release-credit-limit":
            submissions_qs = submissions_qs.filter(form_data__jenis_hold__iexact=jenis_filter)
        elif form_def.slug == "permohonan-kontrak":
            submissions_qs = submissions_qs.filter(form_data__jenis_kontrak__iexact=jenis_filter)

    brand_filter = request.GET.get("brand", "").strip()
    if brand_filter and form_def.slug in ("permohonan-kontrak", "release-credit-limit"):
        submissions_qs = submissions_qs.filter(form_data__brand__iexact=brand_filter)

    perusahaan_filter = request.GET.get("perusahaan", "").strip()
    if perusahaan_filter and form_def.slug == "permohonan-kontrak":
        submissions_qs = submissions_qs.filter(form_data__perusahaan__iexact=perusahaan_filter)

    channel_filter = request.GET.get("channel", "").strip()
    if channel_filter and form_def.slug == "permohonan-kontrak":
        submissions_qs = submissions_qs.filter(form_data__channel__iexact=channel_filter)

    jenis_pencairan_filter = request.GET.get("jenis_pencairan", "").strip()
    if jenis_pencairan_filter and form_def.slug == "permohonan-kontrak":
        submissions_qs = submissions_qs.filter(form_data__jenis_pencairan_insentif__iexact=jenis_pencairan_filter)

    alur_kontrak_filter = request.GET.get("alur_kontrak", "").strip().lower()
    if alur_kontrak_filter == "manual" and form_def.slug == "permohonan-kontrak":
        submissions_qs = submissions_qs.filter(
            models.Q(form_data__alur_proses_kontrak__icontains="manual")
            | models.Q(form_data__alur_proses_kontrak=True)
        )
    elif alur_kontrak_filter == "digital" and form_def.slug == "permohonan-kontrak":
        submissions_qs = submissions_qs.exclude(
            models.Q(form_data__alur_proses_kontrak__icontains="manual")
            | models.Q(form_data__alur_proses_kontrak=True)
        )
    else:
        alur_kontrak_filter = ""

    jenis_produk_filter = request.GET.get("jenis_produk", "").strip()
    if jenis_produk_filter and form_def.slug == "release-credit-limit":
        submissions_qs = submissions_qs.filter(form_data__jenis_produk__iexact=jenis_produk_filter)

    jenis_so_filter = request.GET.get("jenis_so", "").strip()
    if jenis_so_filter and form_def.slug == "release-credit-limit":
        submissions_qs = submissions_qs.filter(form_data__jenis_so__iexact=jenis_so_filter)

    toko_filter = request.GET.get("toko", "").strip()
    if toko_filter and form_def.slug in ("permohonan-kontrak", "release-credit-limit"):
        submissions_qs = submissions_qs.filter(
            models.Q(form_data__nama_toko__icontains=toko_filter)
            | models.Q(form_data__nama_customer__icontains=toko_filter)
            | models.Q(form_data__kode_customer_jde__icontains=toko_filter)
        )

    # Eager loading anti N+1: Prefetch tasks with stage and assignees, and signing tokens
    from django.db.models import Prefetch

    tasks_prefetch = Prefetch(
        "approval_tasks",
        queryset=ApprovalTask.objects.select_related(
            "workflow_stage", "assigned_to", "assigned_group", "completed_by"
        ).order_by("-id"),
    )
    tokens_prefetch = Prefetch(
        "signing_tokens",
        queryset=ContractSigningToken.objects.order_by("-id"),
    )

    # ═══ SORTING (Default: Opsi 1 Prioritas Aksi — Revisi -> Draft -> Menunggu -> Selesai) ═══
    from django.db.models import Case, IntegerField, When

    sort_by = request.GET.get("sort", "priority").strip().lower()
    if sort_by == "oldest":
        submissions_qs = submissions_qs.order_by("created_at", "id")
    elif sort_by == "newest":
        submissions_qs = submissions_qs.order_by("-created_at", "-id")
    elif sort_by == "status":
        submissions_qs = submissions_qs.order_by("status", "-created_at", "-id")
    else:
        sort_by = "priority"
        submissions_qs = submissions_qs.annotate(
            _status_priority=Case(
                When(status="needs_revision", then=0),
                When(status="draft", then=1),
                When(status__in=["pending_approval", "submitted"], then=2),
                When(status__in=["approved", "rejected"], then=3),
                default=4,
                output_field=IntegerField(),
            )
        ).order_by("_status_priority", "-created_at", "-id")

    submissions_qs = (
        submissions_qs.select_related(
            "submitter", "form_definition", "form_definition__category"
        )
        .prefetch_related(tasks_prefetch, tokens_prefetch)
    )

    # Whitelist & parse per_page (default 15, options [10, 15, 25, 50, 100])
    PER_PAGE_CHOICES = [10, 15, 25, 50, 100]
    DEFAULT_PER_PAGE = 15
    try:
        per_page = int(request.GET.get("per_page", DEFAULT_PER_PAGE))
        if per_page not in PER_PAGE_CHOICES:
            per_page = DEFAULT_PER_PAGE
    except (ValueError, TypeError):
        per_page = DEFAULT_PER_PAGE

    paginator = Paginator(submissions_qs, per_page)
    page_number = request.GET.get("page", 1)
    try:
        page_obj = paginator.page(page_number)
    except PageNotAnInteger:
        page_obj = paginator.page(1)
    except EmptyPage:
        page_obj = paginator.page(paginator.num_pages)

    elided_page_range = paginator.get_elided_page_range(
        number=page_obj.number,
        on_each_side=1,
        on_ends=1,
    )

    # Query string preservation for pagination links (strip 'page')
    query_params = request.GET.copy()
    if "page" in query_params:
        del query_params["page"]
    query_params_no_page = query_params.urlencode()
    
    # Detect if any filters/search are active (non-default)
    has_active_filters = bool(
        search_query or 
        (status_filter and status_filter != "all") or 
        stage_filter or
        (per_page != DEFAULT_PER_PAGE)
    )

    user_id = user.id
    user_group_ids = set(user.groups.values_list("id", flat=True))

    # Transform to unified table rows (active page only)
    rows = []
    for sub in page_obj.object_list:
        fd = sub.form_data or {}
        all_tasks = list(sub.approval_tasks.all())
        pending_tasks = [t for t in all_tasks if t.status == "pending"]
        active_task = pending_tasks[0] if pending_tasks else None

        tokens = list(sub.signing_tokens.all())
        latest_token = tokens[0] if tokens else None
        is_token_signed = (latest_token and latest_token.status == "signed") or bool(fd.get("ttd_toko_image"))

        # 1. No. SPK / No. Pengajuan (semi-bold)
        cabang = fd.get("cabang") or ""
        if sub.form_definition and sub.form_definition.slug == "release-credit-limit":
            spk_no = fd.get("no_pengajuan") or fd.get("nomor_pengajuan")
            if not spk_no:
                spk_no = "Draf Otomatis" if sub.status == "draft" else f"RCL-{sub.id:04d}"
            toko = fd.get("nama_toko") or fd.get("nama_customer") or fd.get("kode_customer_jde") or "—"
            jenis = fd.get("jenis_hold") or "—"
        elif sub.form_definition and sub.form_definition.slug == "pengajuan-biaya":
            spk_no = fd.get("nomor_pengajuan") or f"PB-{sub.id:04d}"
            toko = ""
            jenis = fd.get("kategori_barang") or "Operasional"
        else:
            spk_no = fd.get("nomor_spk") or f"SPK-{sub.id:04d}"
            if sub.form_definition and sub.form_definition.slug == "permohonan-kontrak":
                spk_str = str(spk_no).strip()
                if not spk_str or "No." in spk_str or "/SK-" not in spk_str or spk_str.startswith("SPK-"):
                    try:
                        from .company_profiles import format_official_spk_number, resolve_company_profile
                        import re
                        m_spk = re.search(r"(\d+)", spk_str)
                        seq_val = int(m_spk.group(1)) if m_spk else sub.id
                        c_prof = resolve_company_profile(form_data=fd, user=sub.user)
                        spk_no = format_official_spk_number(
                            nomor=seq_val,
                            brand=fd.get("brand") or "LADY",
                            cabang=fd.get("cabang") or "PUSAT",
                            date_val=sub.submitted_at or sub.created_at,
                            company_profile=c_prof,
                            perusahaan=fd.get("perusahaan"),
                        )
                    except Exception:
                        pass

            # 2. Toko / Dealer
            toko = fd.get("nama_toko") or fd.get("kode_customer_jde") or "—"

            # 3. Jenis (Baru / Perpanjangan)
            jenis = fd.get("jenis_kontrak")
            if not jenis:
                if fd.get("chk_lampiran_spk_lalu") or "perpanjangan" in str(fd.get("info_kontrak_lama", "")).lower():
                    jenis = "Perpanjangan"
                else:
                    jenis = "Baru"

        # 4. Tanggal Diajukan
        tanggal = sub.submitted_at or sub.created_at

        # 5. Status & PIC Aktif (Dinamis per Stage Tanpa Data Dummy)
        status_raw = sub.status
        status_subtext = ""
        if status_raw in ["pending_approval", "submitted"]:
            if active_task and active_task.workflow_stage:
                s_order = active_task.workflow_stage.order
                pic_user = active_task.assigned_to
                pic_user_name = (pic_user.get_full_name() or pic_user.username) if pic_user else ""
                is_spk_form = bool(sub.form_definition and sub.form_definition.slug == "permohonan-kontrak")
                is_rcl_form = bool(sub.form_definition and sub.form_definition.slug == "release-credit-limit")

                if is_rcl_form:
                    cab_label = fd.get("cabang") or ""
                    if s_order == 1:
                        stage_desc = "Review Accounting Cabang"
                        pic_name = pic_user_name or (f"Accounting ({cab_label})" if cab_label else "Accounting Cabang")
                        status_label = f"Menunggu Review Accounting — {cab_label}" if cab_label else "Menunggu Review Accounting"
                    elif s_order == 2:
                        stage_desc = "Approval ASM / BM"
                        pic_name = pic_user_name or (f"ASM/BM ({cab_label})" if cab_label else "ASM / BM")
                        status_label = f"Menunggu ASM / BM — {cab_label}" if cab_label else "Menunggu ASM / BM"
                    elif s_order == 3:
                        stage_desc = "Approval NSM"
                        pic_name = pic_user_name or "NSM"
                        status_label = "Menunggu NSM"
                    elif s_order == 4:
                        stage_desc = "Approval GM"
                        pic_name = pic_user_name or "GM Sales"
                        status_label = "Menunggu GM"
                    else:
                        stage_desc = active_task.workflow_stage.name or "Menunggu Review"
                        pic_name = pic_user_name or "-"
                        status_label = stage_desc
                    status_subtext = f"Cabang: {cab_label}" if cab_label else ""
                    badge_class = "badge-status-menunggu"
                elif is_spk_form and s_order == 1:
                    stage_desc = "Review ASM"
                    pic_name = pic_user_name or "-"
                    status_subtext = f"PIC: {pic_user_name}" if pic_user_name else ""
                    status_label = f"Menunggu Review ASM — {pic_user_name}" if pic_user_name else "Menunggu Review ASM"
                    badge_class = "badge-status-menunggu"
                elif is_spk_form and s_order == 2:
                    stage_desc = "Review Sales Support"
                    pic_name = pic_user_name or "-"
                    status_subtext = f"PIC: {pic_user_name}" if pic_user_name else ""
                    status_label = f"Menunggu Review Sales Support — {pic_user_name}" if pic_user_name else "Menunggu Review Sales Support"
                    badge_class = "badge-status-menunggu"
                elif is_spk_form and s_order == 3:
                    stage_desc = "Review RSOM"
                    pic_name = pic_user_name or "-"
                    status_subtext = f"PIC: {pic_user_name}" if pic_user_name else ""
                    status_label = f"Menunggu Review RSOM — {pic_user_name}" if pic_user_name else "Menunggu Review RSOM"
                    badge_class = "badge-status-menunggu"
                elif is_spk_form and s_order == 4:
                    if not is_token_signed:
                        toko_name = fd.get("nama_toko") or fd.get("nama_pemilik") or ""
                        stage_desc = "Menunggu TTD Toko"
                        pic_name = toko_name or "-"
                        status_subtext = f"Mitra: {toko_name}" if toko_name else ""
                        status_label = f"Menunggu TTD Mitra Toko — {toko_name}" if toko_name else "Menunggu TTD Mitra Toko"
                        badge_class = "badge-status-waiting-toko"
                    else:
                        stage_desc = "Approval Direksi"
                        pic_name = pic_user_name or "-"
                        status_subtext = f"PIC: {pic_user_name}" if pic_user_name else ""
                        status_label = f"Menunggu Approval Direksi — {pic_user_name}" if pic_user_name else "Menunggu Approval Direksi"
                        badge_class = "badge-status-direksi"
                elif bool(sub.form_definition and sub.form_definition.slug == "pengajuan-biaya"):
                    stage_desc = active_task.workflow_stage.name or "Menunggu Review"
                    pic_name = pic_user_name or "-"
                    status_label = "Menunggu Review"
                    status_subtext = stage_desc
                    badge_class = "badge-status-menunggu"
                else:
                    stage_desc = active_task.workflow_stage.name or "Menunggu Review"
                    pic_name = pic_user_name or "-"
                    status_subtext = f"PIC: {pic_user_name}" if pic_user_name else ""
                    status_label = f"{stage_desc} — {pic_user_name}" if pic_user_name else stage_desc
                    badge_class = "badge-status-menunggu"
            else:
                stage_desc = "Menunggu Review"
                pic_name = "-"
                status_subtext = ""
                status_label = "Menunggu Review"
                badge_class = "badge-status-menunggu"

        elif status_raw == "needs_revision":
            rev_tasks = sorted(
                [
                    t
                    for t in all_tasks
                    if t.status in ("returned", "needs_revision", "rejected")
                    and (t.comments or t.completed_by)
                ],
                key=lambda t: (t.completed_at or t.created_at),
                reverse=True,
            )
            latest_rev_task = rev_tasks[0] if rev_tasks else None
            is_toko_rev = bool(
                sub.form_definition
                and sub.form_definition.slug == "permohonan-kontrak"
                and latest_token
                and latest_token.status == "rejected"
                and (not latest_rev_task or latest_rev_task.completed_by_id is None)
            )
            if is_toko_rev:
                toko_pic = latest_token.signer_name or fd.get("nama_toko") or "Mitra Toko"
                stage_desc = "Revisi Diminta Toko"
                pic_name = toko_pic
                status_subtext = f"Oleh: {toko_pic}"
                status_label = f"Revisi Diminta Toko ({toko_pic})"
                badge_class = "badge-status-revisi"
            else:
                rev_by = latest_rev_task.completed_by if latest_rev_task and latest_rev_task.completed_by else None
                rev_by_name = (rev_by.get_full_name() or rev_by.username) if rev_by else ""
                stage_desc = "Perlu Revisi"
                pic_name = rev_by_name or "-"
                status_subtext = f"Oleh: {rev_by_name}" if rev_by_name else ""
                status_label = (
                    "Perlu Revisi"
                    if bool(sub.form_definition and sub.form_definition.slug == "pengajuan-biaya")
                    else (f"Perlu Revisi (oleh {rev_by_name})" if rev_by_name else "Perlu Revisi")
                )
                badge_class = "badge-status-revisi"

        elif status_raw == "approved":
            stage_desc = "Disetujui"
            pic_name = "-"
            status_subtext = ""
            status_label = "Disetujui"
            badge_class = "badge-status-disetujui"

        elif status_raw == "rejected":
            stage_desc = "Ditolak"
            pic_name = "-"
            status_subtext = ""
            status_label = "Ditolak"
            badge_class = "badge-status-ditolak"

        elif status_raw == "draft":
            stage_desc = "Draft"
            sub_user = sub.submitter
            pic_name = (sub_user.get_full_name() or sub_user.username) if sub_user else "-"
            status_subtext = ""
            status_label = "Draft"
            badge_class = "badge-status-draft"

        elif status_raw == "withdrawn":
            stage_desc = "Ditarik"
            pic_name = "-"
            status_subtext = ""
            status_label = "Ditarik"
            badge_class = "badge-status-draft"

        else:
            stage_desc = sub.get_status_display()
            pic_name = "-"
            status_subtext = ""
            status_label = sub.get_status_display()
            badge_class = "badge-status-draft"

        # 6. Aksi (Link "Detail" / "Review" / "Perbaiki")
        if status_raw == "draft" and sub.submitter_id == user.id:
            action_url = reverse("forms_workflows:form_submit", kwargs={"slug": form_def.slug}) + f"?draft={sub.id}"
            action_label = "Lanjutkan Draft"
            action_is_review = False
        elif status_raw == "needs_revision" and sub.submitter_id == user.id:
            action_url = reverse("forms_workflows:form_submit", kwargs={"slug": form_def.slug}) + f"?revision={sub.id}"
            action_label = "Perbaiki"
            action_is_review = False
        else:
            action_url = reverse("forms_workflows:submission_detail", kwargs={"submission_id": sub.id})
            action_is_review = False
            if active_task:
                if sub.form_definition and sub.form_definition.slug == "release-credit-limit":
                    from .services.release_credit_limit_workflow import user_can_act_on_rcl_task

                    action_is_review = user_can_act_on_rcl_task(user, sub, active_task)
                elif active_task.assigned_to_id == user_id or (active_task.assigned_group_id and active_task.assigned_group_id in user_group_ids):
                    action_is_review = True
            action_label = "Review" if action_is_review else "Detail"

        rows.append({
            "submission": sub,
            "status_raw": status_raw,
            "spk_no": spk_no,
            "toko": toko,
            "jenis": jenis,
            "cabang": cabang,
            "tanggal": tanggal,
            "stage_desc": stage_desc,
            "status_label": status_label,
            "status_subtext": status_subtext,
            "pic_name": pic_name,
            "badge_class": badge_class,
            "action_url": action_url,
            "action_label": action_label,
            "action_is_review": action_is_review,
        })

    # Build pagination info text (Bahasa Indonesia)
    if paginator.count > 0:
        pagination_info = f"Menampilkan {page_obj.start_index()}–{page_obj.end_index()} dari {paginator.count} data"
    else:
        pagination_info = "Menampilkan 0 dari 0 data"

    return render(
        request,
        "django_forms_workflows/form_submission_hub.html",
        {
            "form_def": form_def,
            "can_submit": user_can_submit_form(user, form_def),
            "rows": rows,
            "total_count": paginator.count,
            "page_obj": page_obj,
            "paginator": paginator,
            "elided_page_range": elided_page_range,
            "per_page": per_page,
            "query_params_no_page": query_params_no_page,
            "search_query": search_query,
            "status_filter": status_filter,
            "stage_filter": stage_filter,
            "sort_by": sort_by,
            "date_from": date_from,
            "date_to": date_to,
            "cabang_filter": cabang_filter,
            "kategori_filter": kategori_filter,
            "jenis_filter": jenis_filter,
            "pemohon_filter": pemohon_filter,
            "tahapan_aktif_filter": tahapan_aktif_filter,
            "jenis_pengajuan_filter": jenis_pengajuan_filter,
            "metode_filter": metode_filter,
            "pic_filter": pic_filter,
            "status_transfer_filter": status_transfer_filter,
            "gm_mode_filter": gm_mode_filter,
            "nominal_min": nominal_min_raw,
            "nominal_max": nominal_max_raw,
            "brand_filter": brand_filter,
            "perusahaan_filter": perusahaan_filter,
            "channel_filter": channel_filter,
            "jenis_pencairan_filter": jenis_pencairan_filter,
            "alur_kontrak_filter": alur_kontrak_filter,
            "jenis_produk_filter": jenis_produk_filter,
            "jenis_so_filter": jenis_so_filter,
            "toko_filter": toko_filter,
            "cabang_options": cabang_options,
            "kategori_options": kategori_options,
            "jenis_options": jenis_options,
            "pemohon_options": pemohon_options,
            "tahapan_options": tahapan_options,
            "jenis_pengajuan_options": jenis_pengajuan_options,
            "metode_options": metode_options,
            "pic_options": pic_options,
            "brand_options": brand_options,
            "perusahaan_options": perusahaan_options,
            "channel_options": channel_options,
            "jenis_pencairan_options": jenis_pencairan_options,
            "jenis_produk_options": jenis_produk_options,
            "jenis_so_options": jenis_so_options,
            "can_export_pengajuan_biaya": (
                form_def.slug == "pengajuan-biaya" and _user_can_export_pengajuan_biaya(user)
            ),
            "submit_url": reverse("forms_workflows:form_submit", kwargs={"slug": form_def.slug}),
        },
    )


@login_required
def my_submissions(request):
    """
    Decommissioned My Submissions view.
    Redirects directly to the centralized Kontrak Toko submission hub.
    """
    return redirect("/forms/permohonan-kontrak/")


def _is_manual_contract_flow(submission) -> bool:
    """Return True when submission uses Manual / Offline contract upload flow."""
    if not submission:
        return False
    from .services.ematerai import EMeteraiService

    return EMeteraiService.is_manual_contract_flow(submission)


def user_can_manage_ematerai(user, submission=None) -> bool:
    """Check if the user has permission to manage (retry/stamp) e-Meterai on SPK submissions.

    STRICT BUSINESS RULE:
    - Never enabled for Manual / Offline contract flow (uses uploaded signed document).
    - Action is exclusively restricted to:
      - Superusers
      - Members of 'Administrator' group
      - Members of 'Sales Support' group

    ASM, RSOM, Pemohon, GM, Direksi, and all other roles are strictly excluded.
    """
    if not user or not user.is_authenticated:
        return False
    if submission is not None and _is_manual_contract_flow(submission):
        return False
    if user.is_superuser:
        return True

    return user.groups.filter(
        models.Q(name__iexact="Sales Support")
        | models.Q(name__iexact="Administrator")
    ).exists()


@login_required
def submission_detail(request, submission_id):
    """View submission details"""
    submission = get_object_or_404(FormSubmission, id=submission_id)

    # Check permissions - user must be submitter, approver, admin, or reviewer
    form_def_early = submission.form_definition
    is_reviewer = request.user.groups.filter(
        id__in=form_def_early.reviewer_groups.all()
    ).exists()
    is_sales_support = (
        getattr(form_def_early, "slug", "") == "permohonan-kontrak"
        and request.user.groups.filter(name="Sales Support").exists()
    )
    is_approver_user = (
        request.user.is_superuser
        or is_reviewer
        or is_sales_support
        or user_can_approve(request.user, submission)
        or request.user.groups.filter(id__in=form_def_early.admin_groups.all()).exists()
        or submission.approval_tasks.filter(
            models.Q(assigned_to=request.user)
            | models.Q(assigned_group__in=request.user.groups.all())
            | models.Q(completed_by=request.user)
        ).exists()
    )
    can_view = (
        submission.submitter == request.user
        or is_approver_user
    )

    if not can_view:
        return HttpResponseForbidden(
            "You don't have permission to view this submission."
        )

    if not _is_global_admin_user(request.user):
        user_branch = _get_user_profile_branch(request.user)
        user_group_names = list(request.user.groups.values_list("name", flat=True))
        has_national_role = any(not _is_branch_scoped_role_name(gn) for gn in user_group_names)
        if user_branch and not has_national_role:
            from .services.branch_resolver import branch_matches, resolve_submission_branch
            if not branch_matches(resolve_submission_branch(submission), user_branch):
                return HttpResponseForbidden(
                    "Anda tidak memiliki akses untuk melihat pengajuan dari cabang lain."
                )

    # Get approval tasks with related objects for efficient rendering
    approval_tasks = submission.approval_tasks.select_related(
        "workflow_stage", "assigned_to", "assigned_group", "completed_by"
    ).prefetch_related(
        "delegations__delegated_to", "delegations__delegated_by"
    ).order_by("created_at", "id")

    # Build stage groups if any tasks are linked to a workflow stage.
    # Separate parent-workflow tasks from sub-workflow tasks so they
    # render in distinct sections.
    stage_groups = None
    sub_workflow_groups = None
    workflow = getattr(submission.form_definition, "workflow", None)
    if approval_tasks.filter(workflow_stage__isnull=False).exists():
        # Determine which stage IDs belong to the parent workflow
        parent_stage_ids = set()
        if workflow:
            parent_stage_ids = set(workflow.stages.values_list("id", flat=True))

        parent_groups: dict = {}
        sub_groups: dict = {}
        collapse = bool(
            workflow and getattr(workflow, "collapse_parallel_stages", False)
        )
        for task in approval_tasks:
            if not task.workflow_stage_id:
                continue
            is_parent = task.workflow_stage_id in parent_stage_ids
            target = parent_groups if is_parent else sub_groups
            # When collapse_parallel_stages is enabled on the workflow,
            # parent tasks at the same order number share a single card.
            # Otherwise (default) every distinct workflow_stage gets its own card.
            if is_parent and collapse:
                stage_key = task.stage_number or 0
            else:
                stage_key = task.workflow_stage_id
            if stage_key not in target:
                stage_name = (
                    task.workflow_stage.name
                    if task.workflow_stage
                    else f"Stage {task.stage_number or 0}"
                )
                target[stage_key] = {
                    "number": task.stage_number or 0,
                    "name": stage_name,
                    "display_label": task.display_label,
                    "approval_logic": (
                        task.workflow_stage.approval_logic
                        if task.workflow_stage
                        else "all"
                    ),
                    "tasks": [],
                    "approved_count": 0,
                    "rejected_count": 0,
                    "total_count": 0,
                    "has_multiple_stages": False,
                }
            group = target[stage_key]
            # Enrich task with its stage name for the "Step" column
            task.step_display_name = (
                task.workflow_stage.name
                if task.workflow_stage
                else f"Stage {task.stage_number or 0}"
            )
            group["tasks"].append(task)
            group["total_count"] += 1
            if task.status == "approved":
                group["approved_count"] += 1
            elif task.status == "rejected":
                group["rejected_count"] += 1

        # When collapsed, detect groups that merged multiple parallel stages
        # so the template can omit the per-stage name in the card header.
        if collapse:
            for group in parent_groups.values():
                stage_ids = {t.workflow_stage_id for t in group["tasks"]}
                if len(stage_ids) > 1:
                    group["has_multiple_stages"] = True

        if parent_groups:
            stage_groups = sorted(parent_groups.values(), key=lambda x: x["number"])
        if sub_groups:
            sub_workflow_groups = sorted(sub_groups.values(), key=lambda x: x["number"])
            # Resolve the user-facing section label from SubWorkflowDefinition
            if workflow:
                sub_wf_config = getattr(workflow, "sub_workflow_config", None)
                if sub_wf_config and sub_wf_config.section_label:
                    for sg in sub_workflow_groups:
                        sg["section_label"] = sub_wf_config.section_label
                elif sub_wf_config:
                    sg_name = sub_wf_config.sub_workflow.form_definition.name
                    for sg in sub_workflow_groups:
                        sg["section_label"] = sg_name

    # Build per-instance stage groups so each sub-workflow instance is
    # rendered as its own section with stage cards (matching parent style).
    sub_workflow_instance_stages = None
    sub_wfs = list(
        submission.sub_workflows.select_related("definition")
        .prefetch_related(
            "approval_tasks__workflow_stage",
            "approval_tasks__assigned_to",
            "approval_tasks__assigned_group",
            "approval_tasks__completed_by",
        )
        .order_by("index")
    )
    if sub_wfs:
        instance_sections = []
        for swf in sub_wfs:
            tasks = list(
                swf.approval_tasks.select_related("workflow_stage").order_by(
                    "stage_number", "id"
                )
            )
            # Group tasks by workflow_stage (like parent stage_groups)
            stage_map: dict = {}
            inst_approved = 0
            inst_rejected = 0
            inst_total = 0
            for task in tasks:
                stage_key = task.workflow_stage_id or f"flat_{task.stage_number}"
                if stage_key not in stage_map:
                    stage_name = (
                        task.workflow_stage.name
                        if task.workflow_stage
                        else f"Step {task.stage_number or 1}"
                    )
                    approval_logic = (
                        task.workflow_stage.approval_logic
                        if task.workflow_stage
                        else "all"
                    )
                    stage_map[stage_key] = {
                        "number": task.stage_number or 0,
                        "name": stage_name,
                        "display_label": task.display_label,
                        "approval_logic": approval_logic,
                        "tasks": [],
                        "approved_count": 0,
                        "rejected_count": 0,
                        "total_count": 0,
                    }
                stage_map[stage_key]["tasks"].append(task)
                stage_map[stage_key]["total_count"] += 1
                inst_total += 1
                if task.status == "approved":
                    stage_map[stage_key]["approved_count"] += 1
                    inst_approved += 1
                elif task.status == "rejected":
                    stage_map[stage_key]["rejected_count"] += 1
                    inst_rejected += 1

            instance_sections.append(
                {
                    "instance": swf,
                    "label": swf.label,
                    "stage_groups": sorted(
                        stage_map.values(), key=lambda x: x["number"]
                    ),
                    "approved_count": inst_approved,
                    "rejected_count": inst_rejected,
                    "total_count": inst_total,
                }
            )
        sub_workflow_instance_stages = instance_sections

    # Resolve fresh presigned URLs for any file-upload fields
    form_data = _resolve_form_data_urls(submission.form_data)
    can_view_pwvm_section = _user_can_view_pwvm_section(request.user)
    if getattr(submission.form_definition, "slug", "") == "pengajuan-biaya" and not can_view_pwvm_section:
        pwvm_restricted_keys = {
            "nomor_ppvm", "nomor_pwvm", "realisasi_nominal", "catatan_realisasi",
            "lampiran_realisasi", "status_transfer_dana", "tanggal_transfer_dana",
            "nominal_transfer", "nomor_referensi_transfer",
        }
        form_data = {k: v for k, v in (form_data or {}).items() if k not in pwvm_restricted_keys}
    if submission.form_definition and submission.form_definition.slug == "permohonan-kontrak":
        spk_str = str(form_data.get("nomor_spk") or "").strip()
        if not spk_str or "No." in spk_str or "/SK-" not in spk_str or spk_str.startswith("SPK-"):
            try:
                from .company_profiles import format_official_spk_number, resolve_company_profile
                import re
                m_spk = re.search(r"(\d+)", spk_str)
                seq_val = int(m_spk.group(1)) if m_spk else submission.id
                c_prof = resolve_company_profile(form_data=form_data, user=submission.user)
                form_data["nomor_spk"] = format_official_spk_number(
                    nomor=seq_val,
                    brand=form_data.get("brand") or "LADY",
                    cabang=form_data.get("cabang") or "PUSAT",
                    date_val=submission.submitted_at or submission.created_at,
                    company_profile=c_prof,
                    perusahaan=form_data.get("perusahaan"),
                )
            except Exception:
                pass
    form_data_ordered = _build_ordered_form_data(submission, form_data)

    # Resolve presigned URLs for model-level attachments (e.g. migrated SP files)
    resolved_attachments = _resolve_attachments(submission.attachments)

    # Collect stage-scoped field names so the template can exclude them from
    # the main "Form Data" table and render them in their own sections.
    approval_field_names = list(
        submission.form_definition.fields.filter(
            workflow_stage__isnull=False
        ).values_list("field_name", flat=True)
    )
    approval_step_sections = _build_approval_step_sections(submission)
    task_fields_map = {
        s["task_id"]: s.get("flat_fields") or s.get("fields", [])
        for s in approval_step_sections
        if s.get("task_id")
    }
    for t in approval_tasks:
        t.step_fields = task_fields_map.get(t.id, [])

    # Elevated viewers (approvers / admins / superusers) may download PDFs of
    # post_approval forms even before the submission is fully approved.
    form_def = submission.form_definition
    can_approve_pdf = (
        form_def.pdf_generation != "none"
        and form_def.slug != "release-credit-limit"
        and (
            request.user.is_superuser
            or user_can_approve(request.user, submission)
            or request.user.groups.filter(id__in=form_def.admin_groups.all()).exists()
            or is_reviewer
        )
    )

    # Privacy: hide approval history from the submitter when configured.
    # Approvers, admins, and reviewers always see the full history.
    is_submitter_only = (
        submission.submitter_id is not None
        and submission.submitter_id == request.user.pk
        and not request.user.is_superuser
        and not user_can_approve(request.user, submission)
        and not request.user.groups.filter(id__in=form_def.admin_groups.all()).exists()
        and not is_reviewer
    )
    hide_approval_history = bool(
        workflow and workflow.hide_approval_history and is_submitter_only
    )

    active_tasks_count = sum(1 for t in approval_tasks if t.status != "skipped")
    skipped_tasks_count = sum(1 for t in approval_tasks if t.status == "skipped")

    rcl_ctx = None
    if form_def and form_def.slug == "release-credit-limit":
        from .services.release_credit_limit_workflow import get_rcl_review_context

        rcl_ctx = get_rcl_review_context(request.user, submission, form_data)

    # Build linear approval stages for visual stepper tracking in submission_detail
    approval_stages = []
    workflow_mode = "none"
    current_stage_number = 1
    if workflow:
        stages = list(workflow.stages.order_by("order"))
        if stages:
            workflow_mode = "staged"
            pending_task = approval_tasks.filter(status="pending").first()
            if pending_task:
                current_stage_number = pending_task.stage_number or 1
            elif submission.status == "approved":
                current_stage_number = len(stages)
            else:
                current_stage_number = 1

            all_sub_tasks = list(approval_tasks)
            if form_def and form_def.slug == "release-credit-limit":
                from .services.release_credit_limit_workflow import build_rcl_approval_stages

                is_rcl_hierarchy_pending = bool(
                    (rcl_ctx or {}).get("matrix", {}).get("hierarchy_pending")
                )
                rcl_target_level = (
                    ""
                    if is_rcl_hierarchy_pending
                    else str(
                        (rcl_ctx or {}).get("matrix", {}).get("target_final_level")
                        or form_data.get("rcl_target_final_level")
                        or ""
                    ).strip().upper()
                )
                approval_stages, current_stage_number = build_rcl_approval_stages(
                    submission,
                    stages,
                    all_sub_tasks,
                    rcl_target_level,
                    exclude_skipped=True,
                    hierarchy_pending=is_rcl_hierarchy_pending,
                )
            elif form_def and form_def.slug == "permohonan-kontrak":
                approval_stages, current_stage_number = _build_kontrak_approval_stages(
                    submission, stages, all_sub_tasks
                )
            else:
                approval_stages = _build_staged_approval_wizard(
                    submission, stages, all_sub_tasks, current_stage_number
                )

    audit_history_rows = (
        rcl_ctx["history_rows"]
        if rcl_ctx
        else [
            {
                "is_pending_merged": False,
                "task": t,
                "pending_actors": [],
                "pending_actors_text": "",
                "is_multi_group": False,
            }
            for t in approval_tasks
        ]
    )

    signing_token = getattr(submission, "signing_tokens", None)
    if signing_token:
        signing_token = signing_token.order_by("-created_at").first()
    signing_url = signing_token.get_signing_url(request) if signing_token else None

    last_revision_task, revision_notice_meta = _get_latest_revision_context(submission)
    is_store_revision = bool(
        revision_notice_meta and revision_notice_meta.get("is_store_revision")
    )

    ematerai_friendly_error = ""
    stamped_doc = getattr(submission, "stamped_document", None)
    if stamped_doc and stamped_doc.status == "failed" and stamped_doc.error_message:
        from .services.ematerai import EMeteraiService

        doc_no_lbl = (
            (submission.form_data or {}).get("nomor_spk")
            or f"#{submission.id}"
        )
        ematerai_friendly_error = EMeteraiService.format_user_error(
            stamped_doc.error_message,
            doc_no=doc_no_lbl,
            context="detail",
        )

    # PWVM & Transfer Dana section visibility: only Kasir Cabang, Finance, and Superuser
    can_view_pwvm_section = _user_can_view_pwvm_section(request.user)
    if getattr(form_def, "slug", "") == "pengajuan-biaya" and not can_view_pwvm_section:
        pwvm_restricted_keys = {
            "nomor_ppvm", "nomor_pwvm", "realisasi_nominal", "catatan_realisasi",
            "lampiran_realisasi", "status_transfer_dana", "tanggal_transfer_dana",
            "nominal_transfer", "nomor_referensi_transfer",
        }
        form_data = {k: v for k, v in (form_data or {}).items() if k not in pwvm_restricted_keys}

    # ── Push Notification Context (Stage-Configurable per Workflow) ──
    from django.core.cache import cache
    from .services.contract_notification_service import resolve_active_stage_push_target

    can_push_notification = False
    push_target_info = None
    push_cooldown_remaining = 0
    push_cooldown_until = ""

    if (
        getattr(form_def_early, "slug", "") in ("permohonan-kontrak", "pengajuan-biaya", "release-credit-limit")
        and submission.status in ["pending_approval", "submitted"]
        and _user_can_push_notifications(request.user)
    ):
        push_target_info = resolve_active_stage_push_target(submission)
        if not push_target_info.get("disabled_by_stage"):
            can_push_notification = True
            _cd_info = _get_push_cooldown_info(submission.id)
            push_cooldown_remaining = _cd_info["remaining_seconds"]
            push_cooldown_until = _cd_info["cooldown_until"] or ""

    return render(
        request,
        "django_forms_workflows/submission_detail.html",
        {
            "submission": submission,
            "doc_number_label": _get_submission_doc_number_label(submission),
            "approval_tasks": approval_tasks,
            "audit_history_rows": audit_history_rows,
            "active_tasks_count": active_tasks_count,
            "skipped_tasks_count": skipped_tasks_count,
            "stage_groups": stage_groups,
            "workflow_name_label": (
                workflow.name_label if workflow and workflow.name_label else None
            ),
            "sub_workflow_groups": sub_workflow_groups,
            "sub_workflow_instance_stages": sub_workflow_instance_stages,
            "form_data": form_data,
            "form_data_ordered": form_data_ordered,
            "resolved_attachments": resolved_attachments,
            "approval_field_names": approval_field_names,
            "approval_step_sections": approval_step_sections,
            "can_approve_pdf": can_approve_pdf,
            "can_manage_ematerai": user_can_manage_ematerai(request.user, submission),
            "is_manual_contract_flow": _is_manual_contract_flow(submission),
            "signing_token": signing_token,
            "signing_url": signing_url,
            "last_revision_task": last_revision_task,
            "revision_notice_meta": revision_notice_meta,
            "is_store_revision": is_store_revision,
            "ematerai_friendly_error": ematerai_friendly_error,
            "hide_approval_history": hide_approval_history,
            "is_approver_user": is_approver_user,
            "can_submit_this_form": user_can_submit_form(request.user, form_def) if form_def else False,
            "workflow_mode": workflow_mode,
            "approval_stages": approval_stages,
            "current_stage_number": current_stage_number,
            "total_stages": len(approval_stages),
            "can_push_notification": can_push_notification,
            "push_target_info": push_target_info,
            "push_cooldown_remaining": push_cooldown_remaining,
            "push_cooldown_until": push_cooldown_until,
            "can_view_pwvm_section": can_view_pwvm_section,
            "can_view_biaya_coa": _user_can_view_biaya_coa(request.user),
            "rcl_ctx": rcl_ctx,
        },
    )


@login_required
def release_credit_limit_evaluate_matrix(request):
    """Return real-time target final approver preview for Release Credit Limit."""
    from .services.release_credit_limit_workflow import (
        PENDING_HIERARCHY_TEXT,
        STAGE_ACCOUNTING,
        evaluate_rcl_approval_matrix,
    )

    result = evaluate_rcl_approval_matrix(
        {
            "jenis_hold": request.GET.get("jenis_hold", "C1"),
            "brand": request.GET.get("brand", ""),
            "jenis_so": request.GET.get("jenis_so", ""),
            "jenis_produk": request.GET.get("jenis_produk", ""),
            "acc_jenis_produk": request.GET.get("acc_jenis_produk", ""),
            "total_so": request.GET.get("total_so", 0),
            "acc_rata_rata_omzet": request.GET.get("rata_rata_omzet", ""),
        }
    )

    if result.get("hierarchy_pending"):
        upcoming_stages = [
            {
                "number": 2,
                "name": PENDING_HIERARCHY_TEXT,
                "is_pending_hierarchy": True,
            }
        ]
        progress_total = 2
        progress_header_label = PENDING_HIERARCHY_TEXT
        next_stage_preview_label = PENDING_HIERARCHY_TEXT
    else:
        target_upper = str(result.get("target_final_level") or "GM").strip().upper()
        max_order = 2 if target_upper == "ASM" else (3 if target_upper == "NSM" else 4)
        stage_name_map = {
            2: "Approval ASM / BM",
            3: "Approval NSM",
            4: "Approval GM",
        }
        from .models import WorkflowStage

        for st in WorkflowStage.objects.filter(
            workflow__form_definition__slug="release-credit-limit",
            order__gt=STAGE_ACCOUNTING,
        ).order_by("order"):
            stage_name_map[st.order] = st.name
        upcoming_stages = [
            {
                "number": ord_num,
                "name": stage_name_map.get(ord_num, f"Stage {ord_num}"),
                "is_pending_hierarchy": False,
            }
            for ord_num in range(2, max_order + 1)
        ]
        progress_total = 1 + max_order
        progress_header_label = f"Tahap 2 dari {progress_total}"
        next_stage_preview_label = stage_name_map.get(2, "Approval ASM / BM")

    return JsonResponse(
        {
            "success": True,
            **result,
            "upcoming_stages": upcoming_stages,
            "progress_total": progress_total,
            "progress_header_label": progress_header_label,
            "next_stage_preview_label": next_stage_preview_label,
        }
    )


@login_required
def release_credit_limit_review_action(request, submission_id):
    """Handle Accounting Cabang (Stage 1) and ASM/NSM/GM (Stage 2-4) actions on Release Credit Limit."""
    if request.method != "POST":
        return redirect("forms_workflows:submission_detail", submission_id=submission_id)

    submission = get_object_or_404(FormSubmission, id=submission_id)
    form_def = submission.form_definition
    if not form_def or form_def.slug != "release-credit-limit":
        messages.error(request, "Endpoint ini hanya berlaku untuk Release Credit Limit.")
        return redirect("forms_workflows:submission_detail", submission_id=submission.id)

    if submission.status not in ("pending_approval", "submitted"):
        messages.warning(request, "Pengajuan ini tidak sedang dalam status menunggu review/persetujuan.")
        return redirect("forms_workflows:submission_detail", submission_id=submission.id)

    from .services.release_credit_limit_workflow import (
        STAGE_ACCOUNTING,
        STAGE_ASM,
        STAGE_GM,
        STAGE_NSM,
        evaluate_rcl_approval_matrix,
        format_wib_timestamp,
        get_allowed_jenis_produk_for_jenis_so,
        get_pending_rcl_task,
        normalize_acc_jenis_produk,
        parse_rupiah_amount,
        sync_rcl_total_so_from_nested,
        user_can_act_on_rcl_task,
    )
    from .workflow_engine import handle_approval, handle_rejection, handle_request_revision

    pending_task = get_pending_rcl_task(submission)
    if not pending_task or not user_can_act_on_rcl_task(request.user, submission, pending_task):
        messages.error(
            request,
            "Anda tidak memiliki wewenang atau bukan PIC cabang aktif untuk menindak tahapan ini.",
        )
        return redirect("forms_workflows:submission_detail", submission_id=submission.id)

    stage_order = (
        pending_task.workflow_stage.order
        if pending_task.workflow_stage_id and pending_task.workflow_stage
        else pending_task.stage_number
    )
    decision = (request.POST.get("decision") or "").strip()
    comments = (request.POST.get("comments") or "").strip()

    acc_field_map = [
        ("acc_plafon_saat_ini", "Plafon Saat Ini"),
        ("acc_total_over_credit", "Total Over Credit"),
        ("acc_open_order_amount", "Open Order Amount"),
        ("acc_over_due", "Over Due"),
        ("acc_rata_rata_omzet", "Rata-rata Omzet Toko"),
    ]

    def _parse_strict_rcl_rupiah(raw_str: str, label: str) -> int:
        s = re.sub(r"(?i)^\s*rp\.?\s*", "", str(raw_str or "").strip()).strip()
        if not s:
            return 0
        if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)", s):
            raise ValueError(f"{label} hanya boleh berisi angka (0-9).")
        return int(s.replace(".", ""))

    if decision == "save_accounting_draft":
        if stage_order != STAGE_ACCOUNTING:
            messages.error(request, "Hanya Accounting Cabang pada tahap awal yang dapat menyimpan draft credit.")
            return redirect("forms_workflows:submission_detail", submission_id=submission.id)

        fd = dict(submission.form_data or {})
        invalid_numeric_errors = []
        for key, lbl in acc_field_map:
            raw_val = (request.POST.get(key) or "").strip()
            if raw_val != "":
                try:
                    fd[key] = _parse_strict_rcl_rupiah(raw_val, lbl)
                except ValueError as num_err:
                    invalid_numeric_errors.append(str(num_err))
            elif key in request.POST:
                fd.pop(key, None)

        if invalid_numeric_errors:
            messages.error(request, " ".join(invalid_numeric_errors))
            return redirect("forms_workflows:submission_detail", submission_id=submission.id)

        # === SYNC total_so from nested so_items before re-evaluating matrix ===
        fd = sync_rcl_total_so_from_nested(fd)
        fd["rcl_hierarchy_locked"] = False

        matrix = evaluate_rcl_approval_matrix(fd)
        fd["rcl_target_final_level"] = "" if matrix.get("hierarchy_pending") else matrix["target_final_level"]
        fd["rcl_target_final_label"] = matrix["target_final_label"]
        fd["rcl_product_category"] = matrix["product_category_label"]
        fd["rcl_matrix_reason"] = matrix["matrix_reason"]

        submission.form_data = fd
        submission.save(update_fields=["form_data"])

        AuditLog.objects.create(
            action="update",
            object_type="FormSubmission",
            object_id=submission.id,
            user=request.user,
            user_ip=get_client_ip(request),
            changes={
                "accounting_draft_saved": True,
                "stage": "Review Accounting Cabang",
                "jenis_produk": fd.get("jenis_produk") or fd.get("acc_jenis_produk") or "",
            },
        )
        messages.success(request, "Draft informasi credit Accounting Cabang berhasil disimpan.")
        return redirect("forms_workflows:submission_detail", submission_id=submission.id)

    if decision == "request_revision":
        revision_reason = (
            request.POST.get("revision_reason")
            or request.POST.get("comments")
            or ""
        ).strip()
        if len(revision_reason) < 10:
            messages.error(
                request,
                "Catatan / alasan pengembalian revisi wajib diisi minimal 10 karakter.",
            )
            return redirect("forms_workflows:submission_detail", submission_id=submission.id)

        handle_request_revision(submission, pending_task, revision_reason, request.user)
        submitter_name = (
            submission.submitter.get_full_name() or submission.submitter.username
            if submission.submitter
            else "Pemohon"
        )
        messages.warning(
            request,
            f"Pengajuan {submission.form_data.get('no_pengajuan') or f'#{submission.id}'} dikembalikan ke {submitter_name} untuk revisi.",
        )
        return redirect("forms_workflows:submission_detail", submission_id=submission.id)

    if decision == "reject":
        rejection_reason = (
            request.POST.get("rejection_reason")
            or request.POST.get("comments")
            or ""
        ).strip()
        if len(rejection_reason) < 10:
            messages.error(
                request,
                "Alasan penolakan wajib diisi minimal 10 karakter.",
            )
            return redirect("forms_workflows:submission_detail", submission_id=submission.id)

        pending_task.status = "rejected"
        pending_task.completed_by = request.user
        pending_task.completed_at = timezone.now()
        pending_task.comments = rejection_reason
        pending_task.decision = "reject"
        pending_task.save()

        # In RCL, sibling tasks in the same multi-group stage share 'any' logic;
        # a single authorized rejection must veto immediately rather than waiting on siblings.
        if pending_task.workflow_stage_id:
            submission.approval_tasks.filter(
                workflow_stage=pending_task.workflow_stage,
                status="pending",
            ).exclude(id=pending_task.id).update(status="skipped")

        workflow = pending_task.workflow_stage.workflow if pending_task.workflow_stage else form_def.workflow
        handle_rejection(submission, pending_task, workflow)

        AuditLog.objects.create(
            action="reject",
            object_type="FormSubmission",
            object_id=submission.id,
            user=request.user,
            user_ip=get_client_ip(request),
            changes={
                "task_id": pending_task.id,
                "stage": pending_task.workflow_stage.name if pending_task.workflow_stage else f"Stage {stage_order}",
                "rejection_reason": rejection_reason,
            },
        )
        doc_no = (submission.form_data or {}).get("no_pengajuan") or f"#{submission.id}"
        messages.warning(request, f"Pengajuan {doc_no} telah ditolak.")
        return redirect("forms_workflows:submission_detail", submission_id=submission.id)

    if decision == "approve_accounting":
        if stage_order != STAGE_ACCOUNTING:
            messages.error(request, "Tahap saat ini bukan Review Accounting Cabang.")
            return redirect("forms_workflows:submission_detail", submission_id=submission.id)

        fd = dict(submission.form_data or {})
        missing_labels = []
        invalid_numeric_errors = []
        mandatory_acc_keys = {"acc_total_over_credit", "acc_rata_rata_omzet"}
        positive_acc_keys = {"acc_total_over_credit", "acc_rata_rata_omzet"}
        for key, lbl in acc_field_map:
            raw_val = (request.POST.get(key) or "").strip()
            if raw_val == "":
                if key in mandatory_acc_keys:
                    missing_labels.append(lbl)
                elif key in request.POST:
                    fd.pop(key, None)
                continue
            try:
                parsed_num = _parse_strict_rcl_rupiah(raw_val, lbl)
            except ValueError as num_err:
                invalid_numeric_errors.append(str(num_err))
                continue
            if key in positive_acc_keys and parsed_num <= 0:
                missing_labels.append(lbl)
            else:
                fd[key] = parsed_num

        if invalid_numeric_errors:
            messages.error(request, " ".join(invalid_numeric_errors))
            return redirect("forms_workflows:submission_detail", submission_id=submission.id)

        if missing_labels:
            messages.error(
                request,
                f"Informasi credit Accounting Cabang wajib diisi: {', '.join(missing_labels)}.",
            )
            return redirect("forms_workflows:submission_detail", submission_id=submission.id)

        fd["acc_reviewed_by"] = request.user.get_full_name() or request.user.username
        fd["acc_reviewed_at"] = format_wib_timestamp(timezone.now())

        # === SYNC total_so from nested so_items before re-evaluating matrix ===
        fd = sync_rcl_total_so_from_nested(fd)

        matrix = evaluate_rcl_approval_matrix(fd)
        if matrix.get("hierarchy_pending") or not matrix.get("target_final_level"):
            messages.error(
                request,
                "Rata-rata Omzet Toko wajib diisi lebih dari Rp 0 sebelum menentukan alur persetujuan.",
            )
            return redirect("forms_workflows:submission_detail", submission_id=submission.id)

        fd["rcl_target_final_level"] = matrix["target_final_level"]
        fd["rcl_target_final_label"] = matrix["target_final_label"]
        fd["rcl_product_category"] = matrix["product_category_label"]
        fd["rcl_matrix_reason"] = matrix["matrix_reason"]
        fd["rcl_hierarchy_locked"] = True

        submission.form_data = fd
        submission.save(update_fields=["form_data"])

        pending_task.status = "approved"
        pending_task.completed_by = request.user
        pending_task.completed_at = timezone.now()
        pending_task.comments = comments
        pending_task.decision = "approve"
        pending_task.save()

        workflow = pending_task.workflow_stage.workflow if pending_task.workflow_stage else form_def.workflow
        handle_approval(submission, pending_task, workflow)

        AuditLog.objects.create(
            action="approve",
            object_type="FormSubmission",
            object_id=submission.id,
            user=request.user,
            user_ip=get_client_ip(request),
            changes={
                "task_id": pending_task.id,
                "stage": "Review Accounting Cabang",
                "jenis_produk": fd.get("jenis_produk") or fd.get("acc_jenis_produk") or "",
                "target_final_level": matrix["target_final_level"],
                "matrix_reason": matrix["matrix_reason"],
            },
        )
        messages.success(
            request,
            "Data credit Accounting Cabang disimpan. Pengajuan diteruskan ke ASM / BM.",
        )
        return redirect("forms_workflows:submission_detail", submission_id=submission.id)

    if decision == "approve":
        if stage_order not in (STAGE_ASM, STAGE_NSM, STAGE_GM):
            messages.error(request, "Keputusan ini hanya untuk tahap ASM / NSM / GM.")
            return redirect("forms_workflows:submission_detail", submission_id=submission.id)

        orig_fd = submission.form_data or {}
        fd = sync_rcl_total_so_from_nested(orig_fd)
        is_locked = bool(orig_fd.get("rcl_hierarchy_locked")) and str(
            orig_fd.get("rcl_target_final_level") or ""
        ).strip().upper() in ("ASM", "NSM", "GM")
        if is_locked:
            if fd.get("total_so") != orig_fd.get("total_so"):
                submission.form_data = fd
                submission.save(update_fields=["form_data"])
        else:
            matrix = evaluate_rcl_approval_matrix(fd)
            if not matrix.get("hierarchy_pending") and matrix.get("target_final_level"):
                desired_meta = {
                    "rcl_target_final_level": matrix["target_final_level"],
                    "rcl_target_final_label": matrix["target_final_label"],
                    "rcl_product_category": matrix["product_category_label"],
                    "rcl_matrix_reason": matrix["matrix_reason"],
                }
                if any(fd.get(k) != v for k, v in desired_meta.items()) or fd.get("total_so") != orig_fd.get("total_so"):
                    fd.update(desired_meta)
                    submission.form_data = fd
                    submission.save(update_fields=["form_data"])

        pending_task.status = "approved"
        pending_task.completed_by = request.user
        pending_task.completed_at = timezone.now()
        pending_task.comments = comments
        pending_task.decision = "approve"
        pending_task.save()

        workflow = pending_task.workflow_stage.workflow if pending_task.workflow_stage else form_def.workflow
        handle_approval(submission, pending_task, workflow)

        AuditLog.objects.create(
            action="approve",
            object_type="FormSubmission",
            object_id=submission.id,
            user=request.user,
            user_ip=get_client_ip(request),
            changes={
                "task_id": pending_task.id,
                "stage": pending_task.workflow_stage.name if pending_task.workflow_stage else f"Stage {stage_order}",
                "comments": comments,
            },
        )

        submission.refresh_from_db()
        doc_no = (submission.form_data or {}).get("no_pengajuan") or f"#{submission.id}"
        if submission.status == "approved":
            messages.success(
                request,
                f"Pengajuan {doc_no} telah disetujui penuh dan berstatus Siap Release Credit Limit JDE.",
            )
        else:
            next_task = get_pending_rcl_task(submission)
            next_name = next_task.workflow_stage.name if (next_task and next_task.workflow_stage) else "tahap berikutnya"
            messages.success(
                request,
                f"Persetujuan untuk {doc_no} berhasil dicatat dan diteruskan ke {next_name}.",
            )
        return redirect("forms_workflows:submission_detail", submission_id=submission.id)

    messages.error(request, "Aksi tidak dikenali.")
    return redirect("forms_workflows:submission_detail", submission_id=submission.id)


@login_required
@xframe_options_sameorigin
def release_credit_limit_attachment(request, submission_id, index):
    """Serve Release Credit Limit attachment in inline preview or download mode."""
    submission = get_object_or_404(FormSubmission, id=submission_id)
    form_def = submission.form_definition
    if getattr(form_def, "slug", "") != "release-credit-limit":
        raise Http404("Lampiran hanya tersedia untuk Release Credit Limit.")

    user_groups = request.user.groups.all()
    can_view = (
        request.user.is_superuser
        or _is_global_admin_user(request.user)
        or submission.submitter == request.user
        or user_groups.filter(id__in=form_def.reviewer_groups.all()).exists()
        or user_groups.filter(id__in=form_def.admin_groups.all()).exists()
        or user_can_approve(request.user, submission)
        or submission.approval_tasks.filter(
            models.Q(assigned_to=request.user)
            | models.Q(assigned_group__in=user_groups)
            | models.Q(completed_by=request.user)
        ).exists()
    )
    if not can_view:
        return HttpResponseForbidden("Anda tidak memiliki akses ke lampiran ini.")

    lampiran = (submission.form_data or {}).get("lampiran_dokumen") or []
    if not isinstance(lampiran, list) or index < 0 or index >= len(lampiran):
        raise Http404("Lampiran tidak ditemukan.")

    item = lampiran[index] or {}
    rel_path = str(item.get("path") or "").lstrip("/\\")
    if not rel_path:
        raise Http404("Path lampiran tidak valid.")

    # Guard against path traversal outside MEDIA_ROOT
    norm_rel = os.path.normpath(rel_path).replace("\\", "/")
    if norm_rel.startswith("..") or os.path.isabs(norm_rel):
        raise Http404("Path lampiran tidak valid.")

    filename = item.get("filename") or os.path.basename(norm_rel) or f"lampiran_{index + 1}"
    mode = (request.GET.get("mode") or "preview").strip().lower()
    as_attachment = mode == "download"

    if default_storage.exists(norm_rel):
        file_obj = default_storage.open(norm_rel, "rb")
    else:
        media_root = os.path.abspath(str(settings.MEDIA_ROOT))
        abs_path = os.path.abspath(os.path.join(media_root, norm_rel))
        if not abs_path.startswith(media_root + os.sep) or not os.path.isfile(abs_path):
            raise Http404("File lampiran tidak ditemukan di server.")
        file_obj = open(abs_path, "rb")

    content_type, _ = mimetypes.guess_type(filename or norm_rel)
    if not content_type:
        content_type = "application/octet-stream"

    response = FileResponse(
        file_obj,
        as_attachment=as_attachment,
        filename=filename,
        content_type=content_type,
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _build_staged_approval_wizard(submission, stages, all_sub_tasks, current_stage_number):
    """Build ordered approval_stages list with role, actor, timestamp, and status flags."""
    tasks_by_stage: dict = {}
    for t in all_sub_tasks:
        tasks_by_stage.setdefault(t.workflow_stage_id, []).append(t)

    halted = False
    approval_stages = []
    total = len(stages)
    for i, stage in enumerate(stages, start=1):
        stage_tasks = tasks_by_stage.get(stage.id, [])
        approved_tasks = [t for t in stage_tasks if t.status == "approved"]
        rejected_tasks = [t for t in stage_tasks if t.status == "rejected"]
        returned_tasks = [t for t in stage_tasks if t.status in ("returned", "needs_revision")]
        skipped_tasks = [t for t in stage_tasks if t.status == "skipped"]
        pending_tasks = [t for t in stage_tasks if t.status == "pending"]

        approved_count = len(approved_tasks)
        is_rejected = bool(rejected_tasks) or (
            submission.status == "rejected" and not approved_tasks and i == current_stage_number
        )
        is_returned = (not is_rejected) and (
            bool(returned_tasks)
            or (submission.status == "needs_revision" and not approved_tasks and i == current_stage_number)
        )
        is_skipped_manual = (
            (not is_rejected)
            and (not is_returned)
            and (not pending_tasks)
            and approved_count == 0
            and bool(skipped_tasks)
            and not halted
            and (i < current_stage_number or submission.status == "approved")
        )
        is_completed = (
            (not is_rejected)
            and (not is_returned)
            and (not is_skipped_manual)
            and approved_count > 0
            and not pending_tasks
        )
        is_current = (
            (not halted)
            and (not is_rejected)
            and (not is_returned)
            and (not is_completed)
            and (not is_skipped_manual)
            and submission.status not in ("approved", "rejected", "needs_revision", "withdrawn")
            and (bool(pending_tasks) or i == current_stage_number)
        )
        is_stopped = halted and not (is_completed or is_rejected or is_returned)
        is_pending = (
            (not halted)
            and (not is_rejected)
            and (not is_returned)
            and (not is_completed)
            and (not is_skipped_manual)
            and (not is_current)
            and submission.status not in ("approved", "rejected", "needs_revision", "withdrawn")
        )

        if is_rejected or is_returned or submission.status in ("rejected", "needs_revision", "withdrawn") and (is_rejected or is_returned):
            halted = True

        first_grp = stage.approval_groups.first()
        role_name = first_grp.name if first_grp else stage.name

        done_pool = rejected_tasks or returned_tasks or approved_tasks or skipped_tasks
        last_done = sorted(
            done_pool,
            key=lambda t: (t.completed_at or t.created_at),
        )[-1] if done_pool else None

        actor_name = ""
        action_time = None
        if last_done:
            if last_done.completed_by:
                actor_name = last_done.completed_by.get_full_name() or last_done.completed_by.username
            elif last_done.assigned_to:
                actor_name = last_done.assigned_to.get_full_name() or last_done.assigned_to.username
            elif last_done.assigned_group:
                actor_name = last_done.assigned_group.name
            action_time = last_done.completed_at
        elif pending_tasks:
            pt = pending_tasks[0]
            if pt.assigned_to:
                actor_name = pt.assigned_to.get_full_name() or pt.assigned_to.username
            elif pt.assigned_group:
                actor_name = pt.assigned_group.name
        elif role_name:
            actor_name = role_name

        if is_rejected:
            status_label = "Ditolak"
        elif is_returned:
            status_label = "Dikembalikan Revisi"
        elif is_skipped_manual:
            status_label = "Selesai (TTD Manual)"
        elif is_completed:
            status_label = "Disetujui / Selesai"
        elif is_current:
            status_label = "Sedang Diproses"
        elif is_stopped:
            status_label = "Tertunda" if submission.status == "needs_revision" else "Dihentikan"
        else:
            status_label = "Berikutnya"

        approval_stages.append(
            {
                "number": i,
                "name": stage.name,
                "role_name": role_name,
                "actor_name": actor_name,
                "action_time": action_time,
                "status_label": status_label,
                "approval_logic": stage.approval_logic,
                "total_stages": total,
                "is_current": is_current,
                "is_completed": is_completed,
                "is_rejected": is_rejected,
                "is_returned": is_returned,
                "is_skipped_by_matrix": is_skipped_manual,
                "is_stopped": is_stopped,
                "is_pending": is_pending,
                "tasks": stage_tasks,
                "approved_count": approved_count,
                "total_count": len(stage_tasks),
            }
        )
    return approval_stages


def _build_kontrak_approval_stages(submission, stages, all_sub_tasks):
    """Build dynamic Approval Pipeline for Kontrak Toko (Digital vs Manual flow)."""
    fd = submission.form_data or {}
    alur_raw = fd.get("alur_proses_kontrak")
    is_manual = (
        alur_raw in (True, "true", "True", "1", "on", "manual_upload", "manual")
        or str(alur_raw or "").strip().lower() in ("manual_upload", "manual", "offline", "true", "1", "on")
    )

    stages_by_order = {s.order: s for s in stages}
    tasks_by_stage: dict = {}
    for t in all_sub_tasks:
        tasks_by_stage.setdefault(t.workflow_stage_id, []).append(t)

    if is_manual:
        manual_db_stages = [s for s in stages if s.order in (1, 2, 3, 5)]
        fallback_curr = 1
        for idx_m, st_m in enumerate(manual_db_stages, start=1):
            if any(t.status == "pending" for t in tasks_by_stage.get(st_m.id, [])):
                fallback_curr = idx_m
                break
        if submission.status == "approved":
            fallback_curr = len(manual_db_stages)

        built = _build_staged_approval_wizard(submission, manual_db_stages, all_sub_tasks, fallback_curr)
        for item in built:
            if "Upload Kontrak" in item["name"] and item["is_completed"]:
                item["pill_label"] = "Uploaded"
        active_num = fallback_curr
        for item in built:
            if item["is_current"] or item["is_rejected"] or item["is_returned"]:
                active_num = item["number"]
                break
        if submission.status == "approved" and built:
            active_num = len(built)
        return built, active_num

    # ── Alur Normal / Digital (5 steps: ASM -> Sales Support -> RSOM -> TTD Toko -> Direksi) ──
    pre_stages = [s for s in stages if s.order in (1, 2, 3)]
    st4 = stages_by_order.get(4)
    st4_tasks = tasks_by_stage.get(st4.id, []) if st4 else []
    st4_pending = [t for t in st4_tasks if t.status == "pending"]
    st4_approved = [t for t in st4_tasks if t.status == "approved"]
    st4_rejected = [t for t in st4_tasks if t.status == "rejected"]
    st4_returned = [t for t in st4_tasks if t.status in ("returned", "needs_revision")]

    fallback_pre = 1
    for idx_p, st_p in enumerate(pre_stages, start=1):
        if any(t.status == "pending" for t in tasks_by_stage.get(st_p.id, [])):
            fallback_pre = idx_p
            break
    if st4_pending or st4_approved or submission.status == "approved":
        fallback_pre = 4

    result_stages = _build_staged_approval_wizard(submission, pre_stages, all_sub_tasks, fallback_pre)
    halted = any(s["is_rejected"] or s["is_returned"] or s["is_stopped"] for s in result_stages)
    st3_completed = any(s["number"] == 3 and s["is_completed"] for s in result_stages)

    tokens = list(submission.signing_tokens.order_by("-created_at"))
    signed_tok = next((tk for tk in tokens if tk.status == "signed"), None)
    latest_tok = tokens[0] if tokens else None
    is_toko_signed = bool(signed_tok or fd.get("ttd_toko_image"))

    # Step 4: Penandatanganan Toko
    toko_completed = (not halted) and (
        is_toko_signed or bool(st4_approved) or submission.status == "approved"
    )
    toko_returned = (
        (not halted)
        and (not toko_completed)
        and bool(latest_tok and latest_tok.status == "rejected")
        and submission.status not in ("rejected", "withdrawn")
    )
    toko_current = (
        (not halted)
        and (not toko_completed)
        and (not toko_returned)
        and submission.status not in ("approved", "rejected", "needs_revision", "withdrawn")
        and (bool(st4_pending) or st3_completed)
    )
    toko_stopped = halted
    toko_pending = not (toko_completed or toko_returned or toko_current or toko_stopped)

    if toko_completed:
        toko_actor = (
            (signed_tok.signer_name if signed_tok and signed_tok.signer_name else "")
            or fd.get("ttd_toko_signer_name")
            or fd.get("nama_pemilik")
            or fd.get("nama_toko")
            or "Mitra Toko"
        )
        toko_time = signed_tok.signed_at if (signed_tok and signed_tok.signed_at) else None
        toko_time_str = fd.get("ttd_toko_signed_at") or "" if not toko_time else ""
        toko_status_lbl = "Ditandatangani Toko"
        toko_pill = "Signed"
    elif toko_returned:
        toko_actor = (
            (latest_tok.signer_name if latest_tok and latest_tok.signer_name else "")
            or fd.get("nama_toko")
            or "Mitra Toko"
        )
        toko_time = None
        toko_time_str = ""
        toko_status_lbl = "Catatan Revisi Toko"
        toko_pill = "Revisi Toko"
    else:
        toko_actor = fd.get("nama_toko") or fd.get("nama_pemilik") or "Mitra Toko"
        toko_time = None
        toko_time_str = ""
        toko_status_lbl = "Menunggu TTD Toko" if toko_current else "Berikutnya"
        toko_pill = "Menunggu TTD" if toko_current else ""

    if toko_returned:
        halted = True

    result_stages.append(
        {
            "number": 4,
            "name": "Penandatanganan Toko",
            "role_name": "Mitra Toko",
            "actor_name": toko_actor,
            "action_time": toko_time,
            "action_time_str": toko_time_str,
            "status_label": toko_status_lbl,
            "pill_label": toko_pill,
            "approval_logic": "any",
            "total_stages": 5,
            "is_current": toko_current,
            "is_completed": toko_completed,
            "is_rejected": False,
            "is_returned": toko_returned,
            "is_skipped_by_matrix": False,
            "is_stopped": toko_stopped,
            "is_pending": toko_pending,
            "tasks": [],
            "approved_count": 1 if toko_completed else 0,
            "total_count": 1,
        }
    )

    # Step 5: Approval & TTD Direksi (from DB stage order=4)
    dir_rejected = bool(st4_rejected)
    dir_returned = (not dir_rejected) and (not toko_returned) and bool(st4_returned)
    dir_completed = (not dir_rejected) and (not dir_returned) and (
        bool(st4_approved) or submission.status == "approved"
    )
    dir_current = (
        (not halted)
        and (not dir_rejected)
        and (not dir_returned)
        and (not dir_completed)
        and toko_completed
        and bool(st4_pending)
        and submission.status not in ("approved", "rejected", "needs_revision", "withdrawn")
    )
    dir_stopped = halted and not (dir_completed or dir_rejected or dir_returned)
    dir_pending = not (dir_completed or dir_rejected or dir_returned or dir_current or dir_stopped)

    dir_role = "Direksi"
    if st4:
        first_g = st4.approval_groups.first()
        if first_g:
            dir_role = first_g.name

    dir_done_pool = st4_rejected or st4_returned or st4_approved
    dir_last_done = (
        sorted(dir_done_pool, key=lambda t: (t.completed_at or t.created_at))[-1]
        if dir_done_pool
        else None
    )
    dir_actor = ""
    dir_time = None
    if dir_last_done:
        if dir_last_done.completed_by:
            dir_actor = dir_last_done.completed_by.get_full_name() or dir_last_done.completed_by.username
        elif dir_last_done.assigned_to:
            dir_actor = dir_last_done.assigned_to.get_full_name() or dir_last_done.assigned_to.username
        elif dir_last_done.assigned_group:
            dir_actor = dir_last_done.assigned_group.name
        dir_time = dir_last_done.completed_at
    elif st4_pending:
        pt = st4_pending[0]
        if pt.assigned_to:
            dir_actor = pt.assigned_to.get_full_name() or pt.assigned_to.username
        elif pt.assigned_group:
            dir_actor = pt.assigned_group.name
    if not dir_actor:
        dir_actor = dir_role

    if dir_rejected:
        dir_status_lbl = "Ditolak"
        dir_pill = "Ditolak"
    elif dir_returned:
        dir_status_lbl = "Dikembalikan Revisi"
        dir_pill = "Revisi"
    elif dir_completed:
        dir_status_lbl = "Disahkan Direksi"
        dir_pill = "Approved"
    elif dir_current:
        dir_status_lbl = "Menunggu Pengesahan Direksi"
        dir_pill = "Aktif"
    elif dir_stopped:
        dir_status_lbl = "Tertunda"
        dir_pill = ""
    else:
        dir_status_lbl = "Berikutnya"
        dir_pill = ""

    result_stages.append(
        {
            "number": 5,
            "name": "Approval & TTD Direksi",
            "role_name": dir_role,
            "actor_name": dir_actor,
            "action_time": dir_time,
            "action_time_str": "",
            "status_label": dir_status_lbl,
            "pill_label": dir_pill,
            "approval_logic": st4.approval_logic if st4 else "any",
            "total_stages": 5,
            "is_current": dir_current,
            "is_completed": dir_completed,
            "is_rejected": dir_rejected,
            "is_returned": dir_returned,
            "is_skipped_by_matrix": False,
            "is_stopped": dir_stopped,
            "is_pending": dir_pending,
            "tasks": st4_tasks,
            "approved_count": len(st4_approved),
            "total_count": len(st4_tasks) or 1,
        }
    )

    for s_item in result_stages:
        s_item["total_stages"] = 5

    active_num = 1
    for s_item in result_stages:
        if s_item["is_current"] or s_item["is_rejected"] or s_item["is_returned"]:
            active_num = s_item["number"]
            break
    if submission.status == "approved":
        active_num = 5

    return result_stages, active_num


def _user_can_view_pwvm_section(user) -> bool:
    """Return True only for Kasir Cabang, Finance roles, or Superuser."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return user.groups.filter(
        name__in=[
            "Kasir Cabang (Pemohon)",
            "Finance (Transfer & Pencairan)",
            "Finance (Verifikasi Realisasi Closing)",
        ]
    ).exists()


def _user_can_view_biaya_coa(user) -> bool:
    """Return True only for Finance roles or Admin (Superuser)."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return user.groups.filter(
        name__in=[
            "Finance (Transfer & Pencairan)",
            "Finance (Verifikasi Realisasi Closing)",
            "Finance Team",
            "Finance",
            "Finance Accounting Tax",
            "Finance And Accounting",
        ]
    ).exists()


def _user_can_push_notifications(user) -> bool:
    """Return True if user is Superuser, Staff, or belongs to Sales Support."""
    if not user or not user.is_authenticated:
        return False
    return (
        user.is_superuser
        or user.is_staff
        or user.groups.filter(name="Sales Support").exists()
    )


def _is_ajax_request(request) -> bool:
    return (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in (request.headers.get("Accept") or "")
    )


PUSH_COOLDOWN_SECONDS = 60


def _get_push_cooldown_map(submission_ids) -> dict[int, dict]:
    """Batch-fetch active push notification cooldown info from PostgreSQL AuditLog."""
    ids = [int(sid) for sid in submission_ids if sid]
    if not ids:
        return {}

    now = timezone.now()
    cutoff = now - timedelta(seconds=PUSH_COOLDOWN_SECONDS)
    logs = (
        AuditLog.objects.filter(
            object_type="FormSubmission",
            object_id__in=ids,
            changes__notification_pushed=True,
            created_at__gte=cutoff,
        )
        .order_by("object_id", "-created_at")
        .values("object_id", "created_at")
    )

    result = {}
    server_now_iso = now.isoformat()
    for row in logs:
        sid = row["object_id"]
        if sid in result:
            continue
        last_sent = row["created_at"]
        if not last_sent:
            continue
        cooldown_until = last_sent + timedelta(seconds=PUSH_COOLDOWN_SECONDS)
        remaining = max(0, int(math.ceil(max(0.0, (cooldown_until - now).total_seconds()))))
        if remaining > 0:
            result[sid] = {
                "remaining_seconds": remaining,
                "cooldown_until": cooldown_until.isoformat(),
                "server_now": server_now_iso,
            }
    return result


def _get_push_cooldown_info(submission_id: int) -> dict:
    """Return cooldown metadata for a single submission from PostgreSQL AuditLog."""
    cd_map = _get_push_cooldown_map([submission_id])
    if submission_id in cd_map:
        return cd_map[submission_id]
    return {
        "remaining_seconds": 0,
        "cooldown_until": None,
        "server_now": timezone.now().isoformat(),
    }


def _get_push_cooldown_remaining(submission_id: int) -> int:
    """Return remaining seconds (ceiling) for manual push notification cooldown."""
    return _get_push_cooldown_info(submission_id)["remaining_seconds"]


def _execute_single_push_notification(submission, user, client_ip: str, custom_note: str = "") -> dict:
    """Shared helper to validate, lock per-submission, enforce 60s DB cooldown, send reminder, and record AuditLog."""
    from django.db import transaction
    from .services.contract_notification_service import send_manual_stage_reminder

    form_def = submission.form_definition
    if not form_def or form_def.slug not in ("permohonan-kontrak", "pengajuan-biaya", "release-credit-limit"):
        return {"success": False, "status_code": 400, "message": "Fitur push notifikasi tidak tersedia untuk formulir ini."}

    if submission.status not in ["pending_approval", "submitted"]:
        return {"success": False, "status_code": 400, "message": "Push notifikasi hanya dapat dikirimkan untuk pengajuan yang sedang aktif berjalan."}

    with transaction.atomic():
        locked_sub = FormSubmission.objects.select_for_update().get(pk=submission.pk)
        if locked_sub.status not in ["pending_approval", "submitted"]:
            return {
                "success": False,
                "status_code": 400,
                "message": "Push notifikasi hanya dapat dikirimkan untuk pengajuan yang sedang aktif berjalan.",
            }

        cd_info = _get_push_cooldown_info(locked_sub.id)
        remaining = cd_info["remaining_seconds"]
        if remaining > 0:
            return {
                "success": False,
                "cooldown": True,
                "cooldown_remaining": remaining,
                "remaining_seconds": remaining,
                "cooldown_until": cd_info["cooldown_until"],
                "server_now": cd_info["server_now"],
                "status_code": 429,
                "message": f"Pengingat baru saja dikirimkan. Mohon tunggu {remaining} detik sebelum mengirimkan push notifikasi berikutnya.",
            }

        try:
            result = send_manual_stage_reminder(locked_sub, user, custom_note=custom_note)
        except Exception as exc:
            logger.exception("Error sending manual push notification for submission #%s: %s", locked_sub.id, exc)
            return {
                "success": False,
                "status_code": 500,
                "message": "Gagal mengirimkan push notifikasi pengingat. Silakan coba lagi.",
            }

        if result.get("success"):
            audit_log = AuditLog.objects.create(
                action="comment",
                object_type="FormSubmission",
                object_id=locked_sub.id,
                user=user,
                user_ip=client_ip,
                comments=(
                    f"Sales Support ({user.get_full_name() or user.username}) "
                    f"mengirimkan pengingat manual ke {result.get('stage_label', 'Stage Aktif')} "
                    f"({result.get('recipient_summary', '-')})."
                ),
                changes={
                    "notification_pushed": True,
                    "target": result.get("stage_label"),
                    "custom_note": custom_note or "",
                },
            )
            sent_at = audit_log.created_at or timezone.now()
            cooldown_until = sent_at + timedelta(seconds=PUSH_COOLDOWN_SECONDS)
            return {
                "success": True,
                "status_code": 200,
                "cooldown_remaining": PUSH_COOLDOWN_SECONDS,
                "remaining_seconds": PUSH_COOLDOWN_SECONDS,
                "cooldown_until": cooldown_until.isoformat(),
                "server_now": sent_at.isoformat(),
                "message": result["message"],
                "stage_label": result.get("stage_label", ""),
                "recipient_summary": result.get("recipient_summary", ""),
                "recipient_emails": result.get("recipient_emails", []),
            }

        return {
            "success": False,
            "status_code": 400,
            "message": result.get("message", "Gagal mengirimkan push notifikasi pengingat."),
        }


@login_required
@require_http_methods(["POST"])
def push_stage_notification(request, submission_id):
    """
    Manual push notification trigger for Sales Support to remind the currently active stage approver / store.
    Supports both traditional form redirect (detail page) and AJAX JSON response (Approvals Inbox).
    """
    submission = get_object_or_404(FormSubmission, id=submission_id)
    is_ajax = _is_ajax_request(request)

    if not _user_can_push_notifications(request.user):
        msg = "Hanya Sales Support atau Administrator yang berhak mengirimkan push notifikasi pengingat."
        return JsonResponse({"success": False, "message": msg}, status=403) if is_ajax else HttpResponseForbidden(msg)

    custom_note = ""
    if request.content_type == "application/json":
        try:
            body_data = json.loads(request.body.decode("utf-8") or "{}")
            custom_note = (body_data.get("note") or "").strip()
        except Exception:
            custom_note = ""
    else:
        custom_note = (request.POST.get("note") or "").strip()

    res = _execute_single_push_notification(
        submission, request.user, get_client_ip(request), custom_note=custom_note
    )

    if is_ajax:
        return JsonResponse(res, status=res.get("status_code", 200))

    if res.get("success"):
        messages.success(request, res["message"])
    elif res.get("cooldown"):
        messages.warning(request, res["message"])
    else:
        messages.error(request, res.get("message", "Gagal mengirimkan push notifikasi pengingat."))

    return redirect("forms_workflows:submission_detail", submission_id=submission.id)


@login_required
@require_http_methods(["POST"])
def bulk_push_stage_notifications(request):
    """
    Bulk manual push notification trigger from Approvals Inbox floating selection bar.
    Processes multiple submission_ids safely, skipping invalid/completed/cooldown items.
    """
    if not _user_can_push_notifications(request.user):
        return JsonResponse(
            {"success": False, "message": "Hanya Sales Support atau Administrator yang berhak mengirimkan push notifikasi."},
            status=403,
        )

    raw_ids = []
    custom_note = ""
    if request.content_type == "application/json":
        try:
            body_data = json.loads(request.body.decode("utf-8") or "{}")
            raw_ids = body_data.get("submission_ids") or []
            custom_note = (body_data.get("note") or "").strip()
        except Exception:
            raw_ids = []
    else:
        raw_ids = request.POST.getlist("submission_ids")
        custom_note = (request.POST.get("note") or "").strip()

    # Deduplicate while preserving order
    unique_ids = []
    seen = set()
    for val in raw_ids:
        try:
            sid = int(val)
            if sid not in seen:
                seen.add(sid)
                unique_ids.append(sid)
        except (TypeError, ValueError):
            continue

    if not unique_ids:
        return JsonResponse(
            {"success": False, "message": "Pilih minimal 1 pengajuan untuk dikirimkan push notifikasi."},
            status=400,
        )

    submissions_map = {
        s.id: s
        for s in FormSubmission.objects.select_related("form_definition", "submitter")
        .prefetch_related("approval_tasks", "signing_tokens")
        .filter(id__in=unique_ids)
    }

    client_ip = get_client_ip(request)
    sent_count = 0
    skipped_count = 0
    details = []

    for sid in unique_ids:
        sub = submissions_map.get(sid)
        if not sub:
            skipped_count += 1
            details.append({"submission_id": sid, "success": False, "reason": "Pengajuan tidak ditemukan."})
            continue

        res = _execute_single_push_notification(sub, request.user, client_ip, custom_note=custom_note)
        if res.get("success"):
            sent_count += 1
            details.append({
                "submission_id": sid,
                "success": True,
                "remaining_seconds": res.get("remaining_seconds", PUSH_COOLDOWN_SECONDS),
                "cooldown_remaining": res.get("cooldown_remaining", PUSH_COOLDOWN_SECONDS),
                "cooldown_until": res.get("cooldown_until"),
                "stage_label": res.get("stage_label", ""),
                "recipient_summary": res.get("recipient_summary", ""),
            })
        else:
            skipped_count += 1
            details.append({
                "submission_id": sid,
                "success": False,
                "cooldown": bool(res.get("cooldown")),
                "remaining_seconds": res.get("remaining_seconds", 0),
                "cooldown_remaining": res.get("cooldown_remaining", 0),
                "cooldown_until": res.get("cooldown_until"),
                "reason": res.get("message", "Dilewati."),
            })

    total_selected = len(unique_ids)
    if sent_count > 0:
        summary_msg = f"Berhasil mengirim pengingat untuk {sent_count} dari {total_selected} pengajuan terpilih."
        if skipped_count > 0:
            summary_msg += f" ({skipped_count} item dilewati karena tidak aktif/cooldown)."
    else:
        summary_msg = f"Tidak ada pengingat yang terkirim ({skipped_count} dari {total_selected} item dilewati karena tidak aktif/cooldown)."

    return JsonResponse({
        "success": sent_count > 0,
        "sent_count": sent_count,
        "skipped_count": skipped_count,
        "total_selected": total_selected,
        "message": summary_msg,
        "details": details,
    })


@login_required
def approval_inbox(request):
    """View pending approvals, optionally filtered by form category.

    Accepts an optional ``?category=<slug>`` query parameter to narrow the
    task list to a single form category.  The template also receives a
    ``category_counts`` list so the UI can render a filter-pill bar showing
    how many pending tasks belong to each category.
    """
    # ── Role-scope filter ─────────────────────────────────────────────────
    # ?role=mine (default)  – tasks the user is directly assigned to.
    # ?role=reviewing       – pending tasks for forms where the user is in
    #                         reviewer_groups (read-only on click-through).
    # ?role=overseeing      – pending tasks for forms where the user is in
    #                         admin_groups (can act on behalf of the assignee).
    # Filters are exclusive (replace, not additive). Pills are only rendered
    # for roles the user actually has memberships for.
    user_groups = request.user.groups.all()
    user_group_names = set(user_groups.values_list("name", flat=True))
    is_super = _is_global_admin_user(request.user)

    # Restriksi Role Kasir Cabang (Pemohon): Kasir tidak memiliki akses ke menu / inbox Approvals
    if "Kasir Cabang (Pemohon)" in user_group_names and not is_super:
        if not user_group_names.intersection({
            "Sales Area Manager", "Branch Manager",
            "Atasan Cabang (Manager Cabang)", "Area Sales Manager (L1)",
            "PIC Pusat (Operasional & Umum)", "Atasan PIC Pusat (Head of Division)",
            "General Manager Sales", "Finance (Transfer & Pencairan)",
            "Finance (Verifikasi Realisasi Closing)", "Regional Sales Operation Manager (L2)", "Direksi"
        }):
            messages.warning(request, "Role Kasir Cabang tidak memiliki akses ke menu Approvals.")
            return redirect("forms_workflows:form_submission_hub", slug="pengajuan-biaya")

    reviewer_form_ids = list(
        FormDefinition.objects.filter(reviewer_groups__in=user_groups)
        .values_list("id", flat=True)
        .distinct()
    )
    admin_form_ids = list(
        FormDefinition.objects.filter(admin_groups__in=user_groups)
        .values_list("id", flat=True)
        .distinct()
    )

    if is_super:
        if not reviewer_form_ids:
            reviewer_form_ids = list(
                FormDefinition.objects.filter(reviewer_groups__isnull=False)
                .values_list("id", flat=True)
                .distinct()
            )
        if not admin_form_ids:
            admin_form_ids = list(
                FormDefinition.objects.filter(admin_groups__isnull=False)
                .values_list("id", flat=True)
                .distinct()
            )

    available_role_filters = []
    if reviewer_form_ids:
        available_role_filters.append("reviewing")
    if admin_form_ids:
        available_role_filters.append("overseeing")

    requested_role = request.GET.get("role", "").strip().lower()
    if requested_role in available_role_filters:
        active_role = requested_role
    else:
        active_role = "mine"

    if is_super:
        if active_role == "reviewing":
            base_tasks = ApprovalTask.objects.filter(
                status="pending",
                submission__form_definition_id__in=reviewer_form_ids,
            )
        elif active_role == "overseeing":
            base_tasks = ApprovalTask.objects.filter(
                status="pending",
                submission__form_definition_id__in=admin_form_ids,
            )
        else:
            base_tasks = ApprovalTask.objects.filter(status="pending")
    elif active_role == "reviewing":
        base_tasks = ApprovalTask.objects.filter(
            status="pending",
            submission__form_definition_id__in=reviewer_form_ids,
        )
    elif active_role == "overseeing":
        base_tasks = ApprovalTask.objects.filter(
            status="pending",
            submission__form_definition_id__in=admin_form_ids,
        )
    else:  # "mine"
        base_tasks = _filter_tasks_for_user_scope(
            ApprovalTask.objects.filter(status="pending"),
            request.user,
        )

    # --- Category counts (for the filter bar) ---
    raw_counts = (
        base_tasks.values(
            "submission__form_definition__category__pk",
            "submission__form_definition__category__name",
            "submission__form_definition__category__slug",
            "submission__form_definition__category__icon",
            "submission__form_definition__category__order",
        )
        .annotate(count=models.Count("id"))
        .order_by(
            "submission__form_definition__category__order",
            "submission__form_definition__category__name",
        )
    )

    category_counts = []
    for row in raw_counts:
        slug = row["submission__form_definition__category__slug"]
        if slug:  # only include categorised entries in the filter bar
            category_counts.append(
                {
                    "name": row["submission__form_definition__category__name"],
                    "slug": slug,
                    "icon": row["submission__form_definition__category__icon"] or "",
                    "count": row["count"],
                }
            )

    total_tasks_count = base_tasks.count()

    # --- Completed count for cross-tab badge (must mirror completed_approvals) ---
    _history_statuses = ["approved", "pending_approval", "rejected", "withdrawn"]
    if request.user.is_superuser:
        completed_count = FormSubmission.objects.filter(
            status__in=_history_statuses
        ).count()
    else:
        _completed_task_sub_ids = (
            ApprovalTask.objects.filter(
                models.Q(assigned_to=request.user)
                | models.Q(assigned_group__in=user_groups),
                status__in=["pending", "approved", "rejected"],
            )
            .values_list("submission_id", flat=True)
            .distinct()
        )
        _privileged_form_ids = (
            FormDefinition.objects.filter(
                models.Q(reviewer_groups__in=user_groups)
                | models.Q(admin_groups__in=user_groups)
            )
            .values_list("id", flat=True)
            .distinct()
        )
        completed_count = (
            FormSubmission.objects.filter(
                models.Q(id__in=_completed_task_sub_ids)
                | models.Q(
                    form_definition__in=_privileged_form_ids,
                    status__in=_history_statuses,
                )
            )
            .distinct()
            .count()
        )

    # --- Apply optional category filter ---
    category_slug = request.GET.get("category", "").strip()
    active_category = None

    if category_slug:
        display_tasks = base_tasks.filter(
            submission__form_definition__category__slug=category_slug
        )
        active_category = next(
            (c for c in category_counts if c["slug"] == category_slug), None
        )

    # --- Form counts within the active category (for the form-level filter bar) ---
    form_slug = request.GET.get("form", "").strip()
    form_counts = []
    active_form = None

    if category_slug:
        raw_form_counts = (
            display_tasks.values(
                "submission__form_definition__pk",
                "submission__form_definition__name",
                "submission__form_definition__slug",
            )
            .annotate(count=models.Count("id"))
            .order_by("submission__form_definition__name")
        )
        form_counts = [
            {
                "name": r["submission__form_definition__name"],
                "slug": r["submission__form_definition__slug"],
                "count": r["count"],
            }
            for r in raw_form_counts
            if r["submission__form_definition__slug"]
        ]
        if form_slug:
            active_form = next((f for f in form_counts if f["slug"] == form_slug), None)

    # --- Form fields for the column picker (only when a specific form is active) ---
    form_fields = []
    if form_slug and active_form:
        try:
            form_def_obj = FormDefinition.objects.get(slug=form_slug)
            form_fields = list(
                FormField.objects.filter(form_definition=form_def_obj)
                .exclude(
                    field_type__in=[
                        "section",
                        "display_text",
                        "file",
                        "multifile",
                        "signature",
                    ]
                )
                .order_by("order")
                .values("field_name", "field_label")
            )
        except FormDefinition.DoesNotExist:
            logger.debug(
                "FormDefinition not found when loading export fields for approval inbox"
            )

    any_exportable = base_tasks.filter(
        submission__form_definition__workflows__allow_bulk_export=True
    ).exists()
    any_pdf_exportable = base_tasks.filter(
        submission__form_definition__workflows__allow_bulk_pdf_export=True
    ).exists()

    can_push_notifications = (
        _user_can_push_notifications(request.user)
        and base_tasks.filter(
            submission__form_definition__slug__in=(
                "permohonan-kontrak",
                "pengajuan-biaya",
                "release-credit-limit",
            ),
            submission__status__in=("pending_approval", "submitted"),
        )
        .filter(
            models.Q(workflow_stage__isnull=True)
            | models.Q(workflow_stage__allow_push_notification=True)
        )
        .exists()
    )

    # Compute default sort column index for DataTables (submitted_at)
    _exp_off = 1 if (any_exportable or any_pdf_exportable or can_push_notifications) else 0
    _cat_off = 0 if category_slug else 1
    # columns: [checkbox?] [category?] actions form submitter step_num assigned submitted_at
    default_sort_col = _exp_off + _cat_off + 1 + 4  # index of submitted_at

    return render(
        request,
        "django_forms_workflows/approval_inbox.html",
        {
            "category_counts": category_counts,
            "active_category": active_category,
            "category_slug": category_slug,
            "total_tasks_count": total_tasks_count,
            "completed_count": completed_count,
            "form_counts": form_counts,
            "form_slug": form_slug,
            "active_form": active_form,
            "form_fields": form_fields,
            "any_exportable": any_exportable,
            "any_pdf_exportable": any_pdf_exportable,
            "can_push_notifications": can_push_notifications,
            "can_export_pengajuan_biaya": _user_can_export_pengajuan_biaya(request.user),
            "default_sort_col": default_sort_col,
            # Role-scope filter (None or "reviewing" or "overseeing");
            # available_role_filters is the set the user has access to so
            # the template only renders pills the user can actually use.
            "active_role": active_role,
            "available_role_filters": available_role_filters,
            # Pre-built query-string fragment so category/form pills can
            # preserve the active role across navigation. Empty for "mine"
            # (default), "role=reviewing" / "role=overseeing" otherwise.
            # Templates use `?{{ role_qs }}` for the "All" pill and
            # `?{% if role_qs %}{{ role_qs }}&{% endif %}category=...` to
            # chain additional params.
            "role_qs": (f"role={active_role}" if active_role != "mine" else ""),
        },
    )


@login_required
def approve_submission(request, task_id):
    """Approve or reject a submission"""
    task = get_object_or_404(ApprovalTask, id=task_id)
    submission = task.submission
    form_def = submission.form_definition

    if getattr(form_def, "slug", "") == "release-credit-limit" and request.method == "GET":
        return redirect("forms_workflows:submission_detail", submission_id=submission.id)

    # ── Restriksi Role Kasir Cabang (Pemohon) ──
    user_groups = request.user.groups.all()
    user_group_names = set(user_groups.values_list("name", flat=True))
    if "Kasir Cabang (Pemohon)" in user_group_names and not _is_global_admin_user(request.user):
        if not user_group_names.intersection({
            "Sales Area Manager", "Branch Manager",
            "Atasan Cabang (Manager Cabang)", "Area Sales Manager (L1)",
            "PIC Pusat (Operasional & Umum)", "Atasan PIC Pusat (Head of Division)",
            "General Manager Sales", "Finance (Transfer & Pencairan)",
            "Finance (Verifikasi Realisasi Closing)", "Regional Sales Operation Manager (L2)", "Direksi"
        }):
            if task.workflow_stage and task.workflow_stage.order == 5 and getattr(form_def, "slug", "") == "pengajuan-biaya":
                messages.info(request, "Silakan masukkan Laporan Realisasi dan Nomor PWVM melalui halaman detail pengajuan.")
                return redirect("forms_workflows:submission_detail", submission_id=submission.id)
            if request.method == "POST":
                from django.http import HttpResponseForbidden
                return HttpResponseForbidden("Role Kasir Cabang tidak memiliki kewenangan approval.")
            messages.error(request, "Role Kasir Cabang tidak memiliki kewenangan approval.")
            return redirect("forms_workflows:submission_detail", submission_id=submission.id)

    # For sub-workflow tasks, approval step fields belong to the sub-workflow's
    # form definition, not the parent form.  Use field_form_def for all field
    # lookups and ApprovalStepForm construction; keep form_def for everything else.
    if task.sub_workflow_instance_id:
        field_form_def = (
            task.sub_workflow_instance.definition.sub_workflow.form_definition
        )
    else:
        field_form_def = form_def

    # ── Permission tiers ──────────────────────────────────────────────────
    # Assignee/group-member: the originally-targeted approver. Always can act.
    # Admin (member of form_def.admin_groups): can act on behalf of the
    #   assignee — useful when the assignee is unavailable / unable to use
    #   the system. The audit trail records the actor via task.completed_by
    #   while task.assigned_to / assigned_group is preserved.
    # Reviewer (member of form_def.reviewer_groups): read-only access — may
    #   view the approval page (data, comments, history) but the decision
    #   form and send-back panel are hidden, and POST is rejected.
    # Delegated Staff: staff member assigned by manager to perform sub-review.
    active_delegation = (
        task.delegations.filter(status="pending")
        .select_related("delegated_to", "delegated_by")
        .first()
    )
    is_delegated_staff = bool(
        active_delegation and active_delegation.delegated_to == request.user
    )
    completed_delegation = (
        task.delegations.filter(status="completed")
        .select_related("delegated_to", "delegated_by")
        .order_by("-completed_at")
        .first()
    )

    is_assignee = task.assigned_to == request.user or (
        task.assigned_group and task.assigned_group in request.user.groups.all()
    ) or (
        task.workflow_stage and task.workflow_stage.order == 5 and submission.submitter == request.user
    ) or (
        getattr(form_def, "slug", "") == "pengajuan-biaya"
        and task.stage_number == 1
        and bool(user_group_names.intersection({"Sales Area Manager", "Branch Manager", "Atasan Cabang (Manager Cabang)"}))
    )
    is_admin = request.user.groups.filter(id__in=form_def.admin_groups.all()).exists()
    is_reviewer = request.user.groups.filter(
        id__in=form_def.reviewer_groups.all()
    ).exists()
    is_completed_by_me = (task.completed_by == request.user)
    has_submission_history_access = (
        submission.submitter == request.user
        or submission.approval_tasks.filter(
            models.Q(assigned_to=request.user)
            | models.Q(assigned_group__in=request.user.groups.all())
            | models.Q(completed_by=request.user)
        ).exists()
    )
    can_act = is_assignee or is_admin or request.user.is_superuser or is_delegated_staff
    can_view = can_act or is_reviewer or is_completed_by_me or has_submission_history_access
    read_only = can_view and not can_act
    acting_on_behalf = (
        can_act
        and not is_assignee
        and not request.user.is_superuser
        and not is_delegated_staff
    )

    if not can_view:
        messages.error(request, "You don't have permission to view this approval step.")
        return redirect("forms_workflows:approval_inbox")

    is_completed_task = (task.status != "pending")
    if is_completed_task:
        if request.method == "POST":
            messages.warning(request, "Tugas ini telah selesai diproses.")
            return redirect("forms_workflows:submission_detail", submission_id=submission.id)
        # GET request: allow past approver / reviewer to view in Read-Only mode
        read_only = True
        can_act = False

    if request.method == "POST" and read_only:
        messages.error(request, "You don't have permission to action this step.")
        return redirect("forms_workflows:approve_submission", task_id=task_id)

    # Pre-compute the assignee display label for the "acting on behalf of"
    # banner. Falls back to the group name when the task is group-assigned.
    if task.assigned_to:
        assignee_display = task.assigned_to.get_full_name() or task.assigned_to.username
    elif task.assigned_group:
        assignee_display = f"group {task.assigned_group.name}"
    else:
        assignee_display = ""

    # Check if this form has stage-scoped fields for the current task.
    has_approval_step_fields = (
        task.workflow_stage_id
        and field_form_def.fields.filter(workflow_stage_id=task.workflow_stage_id)
        .exclude(field_type="section")
        .exists()
    )

    # Check if this stage allows editing the original submission data.
    allow_edit_form_data = bool(
        task.workflow_stage_id
        and task.workflow_stage
        and task.workflow_stage.allow_edit_form_data
    )

    approval_step_form = None
    editable_form = None

    if request.method == "POST":
        decision = request.POST.get("decision")
        comments = request.POST.get("comments", "")

        if decision not in [
            "approve",
            "approve_skip_gm",
            "reject",
            "send_back",
            "request_revision",
            "delegate",
            "complete_delegation",
            "recall_delegation",
        ]:
            messages.error(request, "Invalid decision.")
            return redirect("forms_workflows:approve_submission", task_id=task_id)

        is_skip_gm_manual = (
            decision == "approve_skip_gm"
            and getattr(form_def, "slug", "") == "pengajuan-biaya"
            and task.workflow_stage
            and task.workflow_stage.order == 2
        )
        if is_skip_gm_manual:
            decision = "approve"

        # ── Action: Delegate to Staff ──
        if decision == "delegate":
            if not (is_assignee or is_admin or request.user.is_superuser):
                messages.error(request, "Anda tidak memiliki wewenang untuk mendelegasikan tugas ini.")
                return redirect("forms_workflows:approve_submission", task_id=task_id)

            delegated_to_id = request.POST.get("delegated_to_id")
            instructions = request.POST.get("instructions", "").strip()

            if not delegated_to_id:
                messages.error(request, "Silakan pilih staf penerima delegasi.")
                return redirect("forms_workflows:approve_submission", task_id=task_id)

            if not instructions:
                messages.error(request, "Instruksi telaah untuk staf wajib diisi.")
                return redirect("forms_workflows:approve_submission", task_id=task_id)

            from django.contrib.auth import get_user_model
            UserModel = get_user_model()
            try:
                target_user = UserModel.objects.get(pk=delegated_to_id)
            except UserModel.DoesNotExist:
                messages.error(request, "Staf penerima delegasi tidak ditemukan.")
                return redirect("forms_workflows:approve_submission", task_id=task_id)

            if target_user == request.user:
                messages.error(request, "Anda tidak dapat mendelegasikan tugas ke diri sendiri.")
                return redirect("forms_workflows:approve_submission", task_id=task_id)

            task.delegations.filter(status="pending").update(
                status="recalled", completed_at=timezone.now()
            )

            TaskDelegation.objects.create(
                task=task,
                delegated_by=request.user,
                delegated_to=target_user,
                instructions=instructions,
                status="pending",
            )

            AuditLog.objects.create(
                action="delegate",
                object_type="ApprovalTask",
                object_id=task.id,
                user=request.user,
                user_ip=get_client_ip(request),
                changes={
                    "delegated_to": target_user.username,
                    "instructions": instructions,
                },
            )

            messages.success(
                request,
                f"Tugas persetujuan berhasil didelegasikan kepada {target_user.get_full_name() or target_user.username} "
                f"untuk telaah awal sebelum eksekusi.",
            )
            return redirect("forms_workflows:approval_inbox")

        # ── Action: Complete Delegated Staff Review ──
        if decision == "complete_delegation":
            if not is_delegated_staff or not active_delegation:
                messages.error(request, "Anda bukan staf penerima delegasi untuk tugas ini.")
                return redirect("forms_workflows:approve_submission", task_id=task_id)

            staff_notes = request.POST.get("staff_notes", "").strip()
            if not staff_notes:
                messages.error(request, "Catatan / rekomendasi hasil telaah staf wajib diisi.")
                return redirect("forms_workflows:approve_submission", task_id=task_id)

            staff_sig = (
                request.POST.get("staff_signature")
                or request.POST.get("e_signature_stamp")
                or ""
            ).strip()

            active_delegation.status = "completed"
            active_delegation.completed_at = timezone.now()
            active_delegation.staff_notes = staff_notes
            active_delegation.staff_signature = staff_sig
            active_delegation.save()

            # Record in submission form_data for review sheet display
            submission.form_data = submission.form_data or {}
            del_history = list(submission.form_data.get("delegation_history") or [])
            del_history.append({
                "task_id": task.id,
                "stage_name": task.display_label,
                "delegated_by": active_delegation.delegated_by.get_full_name() or active_delegation.delegated_by.username,
                "delegated_to": request.user.get_full_name() or request.user.username,
                "instructions": active_delegation.instructions,
                "staff_notes": staff_notes,
                "has_paraf": bool(staff_sig),
                "completed_at": timezone.now().strftime("%d %b %Y, %H:%M WIB"),
            })
            submission.form_data["delegation_history"] = del_history
            submission.save(update_fields=["form_data"])

            AuditLog.objects.create(
                action="delegation_complete",
                object_type="ApprovalTask",
                object_id=task.id,
                user=request.user,
                user_ip=get_client_ip(request),
                changes={
                    "staff_notes": staff_notes,
                    "delegated_by": active_delegation.delegated_by.username,
                },
            )

            messages.success(
                request,
                f"Telaah staf berhasil diselesaikan. Tugas telah dikembalikan ke atasan "
                f"({active_delegation.delegated_by.get_full_name() or active_delegation.delegated_by.username}) untuk persetujuan akhir.",
            )
            return redirect("forms_workflows:approval_inbox")

        # ── Action: Recall Delegation ──
        if decision == "recall_delegation":
            if active_delegation and (
                active_delegation.delegated_by == request.user
                or request.user.is_superuser
                or is_admin
            ):
                active_delegation.status = "recalled"
                active_delegation.completed_at = timezone.now()
                active_delegation.save()

                AuditLog.objects.create(
                    action="delegation_recall",
                    object_type="ApprovalTask",
                    object_id=task.id,
                    user=request.user,
                    user_ip=get_client_ip(request),
                    changes={"recalled_by": request.user.username},
                )
                messages.info(
                    request,
                    "Delegasi tugas berhasil ditarik kembali. Anda dapat langsung meninjau dan mengeksekusi persetujuan.",
                )
            return redirect("forms_workflows:approve_submission", task_id=task_id)

        # ── Guard: Prevent direct approval if actively delegated to staff ──
        if decision == "approve" and active_delegation and not is_delegated_staff:
            messages.warning(
                request,
                f"Tugas ini sedang ditelaah oleh staf ({active_delegation.delegated_to.get_full_name() or active_delegation.delegated_to.username}). "
                "Tarik kembali delegasi jika Anda ingin menyetujui langsung tanpa menunggu telaah staf.",
            )
            return redirect("forms_workflows:approve_submission", task_id=task_id)

        if decision == "approve" and is_delegated_staff:
            messages.warning(
                request,
                "Sebagai staf penerima delegasi, gunakan tombol 'Selesaikan Telaah Staf' untuk menyerahkan hasil telaah ke atasan.",
            )
            return redirect("forms_workflows:approve_submission", task_id=task_id)

        # Guardrail: For SPK (permohonan-kontrak) at Stage 4 (Direksi), manual approval is blocked
        # until the store partner has signed via the public portal.
        if decision == "approve" and task.workflow_stage and getattr(form_def, "slug", "") == "permohonan-kontrak":
            if (
                task.workflow_stage.order == 4
                or "direksi" in (task.workflow_stage.name or "").lower()
            ):
                from .workflow_engine import ensure_signing_token_for_stage
                token = ensure_signing_token_for_stage(submission, task.workflow_stage, task)
                token_signed = token and token.status == "signed"
                form_has_sign = bool((submission.form_data or {}).get("ttd_toko_image"))
                if not (token_signed or form_has_sign):
                    messages.warning(
                        request,
                        "Pihak mitra toko belum menandatangani draf SPK via portal publik. "
                        "Persetujuan Direksi hanya dapat dilakukan setelah mitra toko menyelesaikan tanda tangan digital."
                    )
                    return redirect("forms_workflows:approve_submission", task_id=task_id)

        # Final Reject path (Pengajuan Biaya or explicit final_reject=1)
        if decision == "reject" and (
            getattr(form_def, "slug", "") == "pengajuan-biaya"
            or request.POST.get("final_reject") == "1"
        ):
            rejection_reason = (request.POST.get("comments", "") or request.POST.get("rejection_reason", "")).strip()
            if len(rejection_reason) < 10:
                messages.error(
                    request, "Alasan penolakan wajib diisi minimal 10 karakter."
                )
                return redirect("forms_workflows:approve_submission", task_id=task_id)

            rejector_name = request.user.get_full_name() or request.user.username
            stage_name = task.workflow_stage.name if task.workflow_stage else f"Stage {task.stage_number}"
            now_str = timezone.now().strftime("%d %b %Y, %H:%M WIB")

            submission.form_data = submission.form_data or {}
            submission.form_data["rejected_info"] = {
                "rejected_by": rejector_name,
                "rejected_username": request.user.username,
                "rejected_stage": stage_name,
                "rejected_stage_order": task.workflow_stage.order if task.workflow_stage else task.stage_number,
                "rejected_at": now_str,
                "rejection_reason": rejection_reason,
            }
            submission.save(update_fields=["form_data"])

            task.status = "rejected"
            task.completed_by = request.user
            task.completed_at = timezone.now()
            task.comments = rejection_reason
            task.decision = "reject"
            task.save()

            from .workflow_engine import handle_rejection
            handle_rejection(submission, task, form_def.workflow)

            AuditLog.objects.create(
                action="reject",
                object_type="ApprovalTask",
                object_id=task.id,
                user=request.user,
                user_ip=get_client_ip(request),
                comments=rejection_reason,
                changes={
                    "submission_id": submission.id,
                    "stage": stage_name,
                    "rejection_reason": rejection_reason,
                },
            )

            messages.warning(
                request,
                f"Pengajuan #{submission.id} telah ditolak oleh {rejector_name} pada tahap {stage_name}. Proses workflow dihentikan.",
            )
            return redirect("forms_workflows:approval_inbox")

        # Reject / Revision request path — approver requests changes from the original submitter (Admin Sales Cabang)
        if decision in ["request_revision", "reject"]:
            revision_reason = (request.POST.get("comments", "") or request.POST.get("revision_reason", "")).strip()
            if len(revision_reason) < 10:
                messages.error(
                    request, "Catatan / alasan revisi untuk pemohon wajib diisi minimal 10 karakter."
                )
                return redirect("forms_workflows:approve_submission", task_id=task_id)

            from .workflow_engine import handle_request_revision

            handle_request_revision(submission, task, revision_reason, request.user)

            submitter_name = (
                submission.submitter.get_full_name() or submission.submitter.username
                if submission.submitter
                else "Admin Sales Cabang"
            )
            messages.warning(
                request,
                f"Pengajuan SPK #{submission.id} dikembalikan ke {submitter_name} untuk perbaikan / revisi data.",
            )
            return redirect("forms_workflows:approval_inbox")

        # Send-back path — no approval-step-field validation needed.
        if decision == "send_back":
            send_back_reason = request.POST.get("send_back_reason", "").strip()
            send_back_stage_id = request.POST.get("send_back_stage_id", "").strip()
            if not send_back_reason:
                messages.error(
                    request, "A reason is required when sending back for correction."
                )
                return redirect("forms_workflows:approve_submission", task_id=task_id)
            if not send_back_stage_id:
                messages.error(request, "Please select a stage to send back to.")
                return redirect("forms_workflows:approve_submission", task_id=task_id)

            from .models import WorkflowStage
            from .workflow_engine import handle_send_back, handle_sub_workflow_send_back

            try:
                target_stage = WorkflowStage.objects.get(pk=send_back_stage_id)
            except WorkflowStage.DoesNotExist:
                messages.error(request, "Invalid target stage selected.")
                return redirect("forms_workflows:approve_submission", task_id=task_id)

            # Verify the target stage belongs to the same workflow and is truly prior.
            current_stage = task.workflow_stage
            if (
                current_stage is None
                or target_stage.workflow_id != current_stage.workflow_id
            ):
                messages.error(
                    request, "Target stage does not belong to this workflow."
                )
                return redirect("forms_workflows:approve_submission", task_id=task_id)
            if target_stage.order >= current_stage.order:
                messages.error(request, "You can only send back to a prior stage.")
                return redirect("forms_workflows:approve_submission", task_id=task_id)

            task.status = "returned"
            task.decision = "send_back"
            task.comments = send_back_reason
            task.completed_by = request.user
            task.completed_at = timezone.now()
            task.save()

            if task.sub_workflow_instance_id:
                handle_sub_workflow_send_back(task, target_stage)
            else:
                handle_send_back(submission, task, target_stage)

            AuditLog.objects.create(
                action="send_back",
                object_type="FormSubmission",
                object_id=submission.id,
                user=request.user,
                user_ip=get_client_ip(request),
                changes={
                    "task_id": task.id,
                    "target_stage": target_stage.name,
                    "reason": send_back_reason,
                },
            )
            messages.success(
                request,
                f'Submission returned to "{target_stage.name}" for correction.',
            )
            return redirect("forms_workflows:approval_inbox")

        # ↓↓↓ FILE UPLOAD HANDLING FOR SALES SUPPORT UPLOAD STAGE ↓↓↓
        if (
            decision == "approve"
            and task.workflow_stage
            and task.workflow_stage.name == "Menunggu Upload Kontrak Ditandatangani"
        ):
            import os
            import hashlib
            from .models import ManagedFile
            from django.core.files.storage import default_storage
            
            # Validate mandatory file upload
            uploaded_file = request.FILES.get("contract_file")
            if not uploaded_file:
                messages.error(
                    request,
                    "File kontrak ditandatangani wajib diunggah untuk menyelesaikan tahap ini."
                )
                return redirect("forms_workflows:approve_submission", task_id=task.id)
            
            # Validate file extension
            allowed_extensions = [".pdf", ".jpg", ".jpeg", ".png"]
            file_ext = os.path.splitext(uploaded_file.name)[1].lower()
            if file_ext not in allowed_extensions:
                messages.error(
                    request,
                    f"Format file tidak didukung. Gunakan: {', '.join(allowed_extensions)}"
                )
                return redirect("forms_workflows:approve_submission", task_id=task.id)
            
            # Validate file size (> 0 and <= 10 MB)
            if uploaded_file.size <= 0:
                messages.error(
                    request,
                    "File kontrak tidak boleh kosong (0 byte)."
                )
                return redirect("forms_workflows:approve_submission", task_id=task.id)

            max_size = 10 * 1024 * 1024  # 10 MB
            if uploaded_file.size > max_size:
                messages.error(
                    request,
                    "Ukuran file melebihi batas maksimal 10 MB."
                )
                return redirect("forms_workflows:approve_submission", task_id=task.id)

            # Validate magic bytes (file header) and always seek(0) back before storage save
            header_bytes = uploaded_file.read(16)
            uploaded_file.seek(0)
            valid_magic = False
            if file_ext == ".pdf":
                valid_magic = header_bytes.startswith(b"%PDF-")
            elif file_ext in (".jpg", ".jpeg"):
                valid_magic = header_bytes.startswith(b"\xff\xd8\xff")
            elif file_ext == ".png":
                valid_magic = header_bytes.startswith(b"\x89PNG\r\n\x1a\n")
            if not valid_magic:
                messages.error(
                    request,
                    "Isi file tidak sesuai dengan format PDF, JPG, atau PNG yang valid."
                )
                return redirect("forms_workflows:approve_submission", task_id=task.id)
            
            # Generate unique filename to prevent collisions
            timestamp = timezone.now().strftime("%Y%m%d_%H%M%S")
            safe_filename = f"kontrak_signed_{submission.id}_{timestamp}{file_ext}"
            storage_path = f"submissions/{submission.id}/contracts/{safe_filename}"
            
            # Save file to storage
            file_path = default_storage.save(storage_path, uploaded_file)
            
            # Calculate file hash for integrity
            uploaded_file.seek(0)
            file_hash = hashlib.sha256(uploaded_file.read()).hexdigest()
            uploaded_file.seek(0)
            
            # Determine MIME type
            mime_map = {
                ".pdf": "application/pdf",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".png": "image/png",
            }
            mime_type = mime_map.get(file_ext, "application/octet-stream")
            
            # Create ManagedFile record
            managed_file = ManagedFile.objects.create(
                submission=submission,
                original_filename=uploaded_file.name,
                stored_filename=safe_filename,
                file_path=file_path,
                file_size=uploaded_file.size,
                mime_type=mime_type,
                file_hash=file_hash,
                uploaded_by=request.user,
                status="approved",  # Auto-approved for upload stage
                metadata={
                    "upload_stage": "Sales Support Upload",
                    "upload_stage_order": task.workflow_stage.order,
                    "description": "Kontrak Ditandatangani (Offline)",
                    "is_contract_document": True,
                },
            )
            
            # Create AuditLog entry for file upload
            uploader_name = request.user.get_full_name() or request.user.username
            upload_time = timezone.now().strftime("%d %b %Y, %H:%M WIB")
            
            AuditLog.objects.create(
                action="file_upload",
                object_type="ApprovalTask",
                object_id=task.id,
                user=request.user,
                user_ip=get_client_ip(request),
                comments=f"Dokumen kontrak ditandatangani diunggah oleh {uploader_name} pada {upload_time}",
                changes={
                    "submission_id": submission.id,
                    "stage": task.workflow_stage.name,
                    "filename": uploaded_file.name,
                    "file_size": uploaded_file.size,
                    "file_hash": file_hash,
                    "managed_file_id": managed_file.id,
                },
            )
        
        # If there are approval step fields and decision is approve, validate them
        if has_approval_step_fields and decision == "approve":
            from .forms import ApprovalStepForm

            approval_step_form = ApprovalStepForm(
                form_definition=field_form_def,
                submission=submission,
                approval_task=task,
                user=request.user,
                data=request.POST,
                files=request.FILES,
            )

            if not approval_step_form.is_valid():
                messages.error(
                    request, "Please correct the errors in the approval fields."
                )
                _fd = _resolve_form_data_urls(submission.form_data)
                _ctx = {
                    "task": task,
                    "submission": submission,
                    "read_only": read_only,
                    "acting_on_behalf": acting_on_behalf,
                    "assignee_display": assignee_display,
                    "approval_step_form": approval_step_form,
                    "has_approval_step_fields": has_approval_step_fields,
                    "allow_edit_form_data": allow_edit_form_data,
                    "form_data": _fd,
                    "form_data_ordered": _build_ordered_form_data(submission, _fd),
                    "resolved_attachments": _resolve_attachments(
                        submission.attachments
                    ),
                }
                if allow_edit_form_data:
                    from .forms import DynamicForm

                    _ctx["editable_form"] = DynamicForm(
                        form_def,
                        user=request.user,
                        initial_data=submission.form_data,
                        data=request.POST,
                        files=request.FILES,
                    )
                return render(
                    request,
                    "django_forms_workflows/approve.html",
                    _ctx,
                )

            # Update submission form_data with approval step fields.
            # For sub-workflow tasks, remap generic field names to indexed names
            # (e.g. payment_type → payment_type_1) so multiple payments don't overwrite each other.
            updated_data = approval_step_form.get_updated_form_data()
            if task.sub_workflow_instance_id:
                idx = task.sub_workflow_instance.index
                stage_field_names = set(
                    field_form_def.fields.filter(
                        workflow_stage_id=task.workflow_stage_id
                    ).values_list("field_name", flat=True)
                )
                updated_data = {
                    (f"{k}_{idx}" if k in stage_field_names else k): v
                    for k, v in updated_data.items()
                }
            submission.form_data = updated_data
            if getattr(form_def, "slug", "") == "pengajuan-biaya" and task.stage_number == 4 and decision == "approve":
                raw_nom = updated_data.get("nominal_transfer") or request.POST.get("nominal_transfer") or ""
                cleaned_nom = "".join(ch for ch in str(raw_nom) if ch.isdigit())
                nom_val = int(cleaned_nom) if cleaned_nom else 0
                if nom_val <= 0:
                    messages.error(request, "Nominal Transfer wajib diisi dan harus lebih dari Rp 0.")
                    return redirect("forms_workflows:approve_submission", task_id=task_id)
                updated_data["nominal_transfer"] = nom_val
                submission.form_data = updated_data
                submission.form_data["status_transfer_dana"] = "Berhasil"
            submission.save()

        # If this stage allows editing form data, validate and merge on approve
        if allow_edit_form_data and decision == "approve":
            from .forms import DynamicForm

            editable_form = DynamicForm(
                form_def,
                user=request.user,
                initial_data=submission.form_data,
                data=request.POST,
                files=request.FILES,
            )
            if not editable_form.is_valid():
                messages.error(
                    request, "Please correct the errors in the submission data."
                )
                _fd = _resolve_form_data_urls(submission.form_data)
                _ctx = {
                    "can_manage_ematerai": user_can_manage_ematerai(request.user, submission),
                    "is_manual_contract_flow": _is_manual_contract_flow(submission),
            "task": task,
                    "submission": submission,
                    "read_only": read_only,
                    "acting_on_behalf": acting_on_behalf,
                    "assignee_display": assignee_display,
                    "editable_form": editable_form,
                    "allow_edit_form_data": allow_edit_form_data,
                    "has_approval_step_fields": has_approval_step_fields,
                    "form_data": _fd,
                    "form_data_ordered": _build_ordered_form_data(submission, _fd),
                    "resolved_attachments": _resolve_attachments(
                        submission.attachments
                    ),
                }
                if has_approval_step_fields:
                    from .forms import ApprovalStepForm

                    _ctx["approval_step_form"] = ApprovalStepForm(
                        form_definition=field_form_def,
                        submission=submission,
                        approval_task=task,
                        user=request.user,
                        data=request.POST,
                        files=request.FILES,
                    )
                return render(
                    request,
                    "django_forms_workflows/approve.html",
                    _ctx,
                )
            # Merge edited fields into submission data, preserving any
            # approval-step fields that are not part of the original form.
            edited_data = serialize_form_data(
                editable_form.cleaned_data, submission_id=submission.id
            )
            # Log the form_data diff before overwriting
            old_form_data = dict(submission.form_data)
            submission.form_data.update(edited_data)
            from .models import ChangeHistory

            ChangeHistory.log_json_diff(
                submission,
                "form_data",
                old_form_data,
                submission.form_data,
                user=request.user,
            )
            submission.save()

        # Capture Direksi signature + E-Signature / Digital Approval Stamp in a single DB write
        import time as _time_perf
        _t_approve_start = _time_perf.perf_counter()
        direksi_sig = (request.POST.get("ttd_direksi_image") or request.POST.get("signature_direksi") or "").strip()
        e_sig = (
            request.POST.get("e_signature_stamp")
            or request.POST.get("approval_stamp")
            or request.POST.get("signature_data")
            or ""
        ).strip()
        if decision == "approve":
            submission.form_data = submission.form_data or {}
            if direksi_sig:
                submission.form_data["ttd_direksi_image"] = direksi_sig
            stamps = dict(submission.form_data.get("e_signatures") or {})
            stage_order = task.workflow_stage.order if task.workflow_stage else (task.stage_number or 1)
            stage_key = f"stage_{stage_order}"

            signer_display = request.user.get_full_name() or request.user.username
            now_str = timezone.now().strftime("%d %b %Y, %H:%M WIB")
            stamps[stage_key] = {
                "approver_name": signer_display,
                "approver_username": request.user.username,
                "stage_name": task.workflow_stage.name if task.workflow_stage else f"Stage {stage_order}",
                "stage_order": stage_order,
                "stamped_at": now_str,
                "stamp_type": "digital_signature_stamp",
                "signature_image": e_sig if (e_sig and e_sig.startswith("data:image")) else None,
                "is_stamped": True,
            }
            submission.form_data["e_signatures"] = stamps
            submission.save(update_fields=["form_data"])

        # Update task
        task.status = "approved" if decision == "approve" else "rejected"
        task.completed_by = request.user
        task.completed_at = timezone.now()
        task.comments = comments
        task.decision = decision
        task.save()

        # Update submission status
        workflow = form_def.workflow

        is_manual_flow = (
            getattr(form_def, "slug", "") == "permohonan-kontrak"
            and _is_manual_contract_flow(submission)
        )
        if is_manual_flow:
            submission._skip_async_ematerai = True

        is_direksi_approval = (
            decision == "approve"
            and getattr(form_def, "slug", "") == "permohonan-kontrak"
            and not is_manual_flow
            and task.workflow_stage
            and task.workflow_stage.order == 4
        )

        if task.sub_workflow_instance_id:
            # Sub-workflow task — dispatch to sub-workflow engine
            from .workflow_engine import (
                handle_sub_workflow_approval,
                handle_sub_workflow_rejection,
            )

            if decision == "reject":
                handle_sub_workflow_rejection(task)
            else:
                handle_sub_workflow_approval(task)
        elif decision == "reject":
            from .workflow_engine import handle_rejection

            handle_rejection(submission, task, workflow)
        else:
            # Approval - check workflow logic
            from .workflow_engine import handle_approval

            if is_direksi_approval:
                submission._skip_async_ematerai = True

            handle_approval(submission, task, workflow)

        # Auto-skip Stage 3 (GM Pusat) with full audit & task log when PIC Pusat confirms manual GM signature
        if is_skip_gm_manual and not task.sub_workflow_instance_id:
            from .workflow_engine import handle_approval as _handle_approval_skip

            gm_task = submission.approval_tasks.filter(
                status="pending", workflow_stage__order=3
            ).order_by("-id").first()
            signer_display = request.user.get_full_name() or request.user.username
            now_ts = timezone.now()
            now_str = now_ts.strftime("%d %b %Y, %H:%M WIB")
            skip_comment = f"Di-skip otomatis: GM sudah tanda tangan manual di lapangan (dicatat oleh {signer_display})."
            if comments:
                skip_comment += f" Catatan: {comments}"

            if gm_task:
                gm_task.status = "approved"
                gm_task.decision = "approve"
                gm_task.completed_by = request.user
                gm_task.completed_at = now_ts
                gm_task.comments = skip_comment
                gm_task.save()

                submission.form_data = submission.form_data or {}
                gm_doc_file = request.FILES.get("gm_manual_doc")
                gm_doc_meta = {}
                if gm_doc_file:
                    safe_name = os.path.basename(gm_doc_file.name)
                    saved_path = default_storage.save(
                        f"pengajuan_biaya/gm_manual/sub_{submission.id}_{safe_name}",
                        gm_doc_file,
                    )
                    gm_doc_meta = {
                        "filename": safe_name,
                        "path": saved_path,
                        "recorded_by": signer_display,
                        "recorded_at": now_str,
                    }

                stamps = dict(submission.form_data.get("e_signatures") or {})
                stamps["stage_3"] = {
                    "approver_name": "General Manager (TTD Manual)",
                    "approver_username": request.user.username,
                    "stage_name": gm_task.workflow_stage.name if gm_task.workflow_stage else "Review Pengajuan oleh GM Pusat",
                    "stage_order": 3,
                    "stamped_at": now_str,
                    "stamp_type": "manual_field_signature",
                    "recorded_by": signer_display,
                    "is_stamped": True,
                }
                submission.form_data["e_signatures"] = stamps
                submission.form_data["gm_manual_approved"] = True
                submission.form_data["gm_approval_mode"] = "manual"
                submission.form_data["gm_manual_recorded_by"] = signer_display
                if gm_doc_meta:
                    submission.form_data["gm_manual_doc"] = gm_doc_meta
                submission.save(update_fields=["form_data"])

                gm_task.submission = submission
                _handle_approval_skip(submission, gm_task, workflow)
                submission.refresh_from_db()
                submission.form_data = submission.form_data or {}
                submission.form_data["e_signatures"] = stamps
                submission.form_data["gm_manual_approved"] = True
                submission.form_data["gm_approval_mode"] = "manual"
                submission.form_data["gm_manual_recorded_by"] = signer_display
                if gm_doc_meta:
                    submission.form_data["gm_manual_doc"] = gm_doc_meta
                submission.save(update_fields=["form_data"])

                # Real-time email notification alert to GM Pusat
                try:
                    from django.core.mail import send_mail
                    gm_emails = []
                    if gm_task.workflow_stage:
                        for grp in gm_task.workflow_stage.approval_groups.all():
                            for u_gm in grp.user_set.filter(is_active=True):
                                if u_gm.email and u_gm.email not in gm_emails:
                                    gm_emails.append(u_gm.email)
                    if gm_emails:
                        detail_url = request.build_absolute_uri(
                            reverse("forms_workflows:submission_detail", args=[submission.id])
                        )
                        no_fpb = submission.form_data.get("nomor_pengajuan") or f"#{submission.id}"
                        nom_val = int(submission.form_data.get("total_nominal") or 0)
                        fmt_nom = f"Rp {nom_val:,}".replace(",", ".")
                        send_mail(
                            subject=f"[Pengajuan Biaya] Pemberitahuan TTD Manual GM - {no_fpb}",
                            message=(
                                f"Pengajuan Biaya {no_fpb} sebesar {fmt_nom} telah dilanjutkan ke Finance "
                                f"oleh {signer_display} dengan status GM Sudah TTD Manual (bukti terlampir).\n\n"
                                f"Jika Anda tidak menandatangani dokumen tersebut, Anda dapat menariknya kembali "
                                f"ke Approval Digital GM melalui tautan berikut:\n{detail_url}"
                            ),
                            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@royalcorp.co.id"),
                            recipient_list=gm_emails,
                            fail_silently=True,
                        )
                except Exception as mail_err:
                    logger.warning("Failed sending GM manual skip alert email: %s", mail_err)

                AuditLog.objects.create(
                    action="approve_skip_gm",
                    object_type="FormSubmission",
                    object_id=submission.id,
                    user=request.user,
                    user_ip=get_client_ip(request),
                    changes={
                        "task_id": task.id,
                        "skipped_gm_task_id": gm_task.id,
                        "gm_manual_approval": True,
                        "gm_manual_doc": gm_doc_meta.get("filename", ""),
                        "recorded_by": signer_display,
                        "comments": comments,
                    },
                )

        # Log audit
        audit_changes = {"task_id": task.id, "comments": comments}
        if acting_on_behalf:
            audit_changes["acting_on_behalf"] = True
            audit_changes["assignee"] = assignee_display
        AuditLog.objects.create(
            action="approve" if decision == "approve" else "reject",
            object_type="FormSubmission",
            object_id=submission.id,
            user=request.user,
            user_ip=get_client_ip(request),
            changes=audit_changes,
        )

        stage_name = task.workflow_stage.name if task.workflow_stage else ""
        doc_no = (
            submission.form_data.get("nomor_spk")
            or submission.form_data.get("nomor_dokumen")
            or f"#{submission.id}"
        )

        if is_direksi_approval:
            _t_workflow_done = _time_perf.perf_counter()
            # Direct synchronous e-Meterai stamping for final SPK Direksi approval
            try:
                from .services.ematerai import EMeteraiService

                stamped_doc = EMeteraiService.stamp_submission(
                    submission=submission,
                    user=request.user,
                )
                _t_stamp_done = _time_perf.perf_counter()
                logger.info(
                    "[PERF] Direksi final approval sub #%s: pre_stamp=%.3fs, stamp_submission=%.3fs, total=%.3fs",
                    submission.id,
                    _t_workflow_done - _t_approve_start,
                    _t_stamp_done - _t_workflow_done,
                    _t_stamp_done - _t_approve_start,
                )
                if stamped_doc and stamped_doc.status == "stamped":
                    messages.success(
                        request,
                        f"Pengajuan {doc_no} berhasil disetujui dan e-Meterai resmi telah berhasil dibubuhkan pada dokumen SPK.",
                    )
                else:
                    friendly_err = EMeteraiService.format_user_error(
                        stamped_doc.error_message if stamped_doc else "",
                        doc_no=doc_no,
                        context="flash",
                    ) or (
                        f"Pengajuan {doc_no} berhasil disetujui, namun pembubuhan e-Meterai mengalami kendala. "
                        "Silakan coba proses ulang pada halaman detail."
                    )
                    messages.warning(request, friendly_err)
            except Exception as stamp_exc:
                logger.error(
                    "Direct synchronous e-meterai stamping error for sub #%s: %s",
                    submission.id,
                    stamp_exc,
                    exc_info=True,
                )
                from .services.ematerai import EMeteraiService

                friendly_err = EMeteraiService.format_user_error(
                    str(stamp_exc),
                    doc_no=doc_no,
                    context="flash",
                )
                messages.warning(request, friendly_err)
            return redirect("forms_workflows:submission_detail", submission_id=submission.id)

        if decision == "approve":
            stage_info = f" ({stage_name})" if stage_name else ""
            messages.success(request, f"Pengajuan {doc_no} berhasil disetujui{stage_info}.")
        else:
            messages.warning(request, f"Pengajuan {doc_no} ditolak.")
        return redirect("forms_workflows:approval_inbox")

    # GET request - create the approval step form if needed
    if has_approval_step_fields:
        from .forms import ApprovalStepForm

        approval_step_form = ApprovalStepForm(
            form_definition=field_form_def,
            submission=submission,
            approval_task=task,
            user=request.user,
        )

    # Build the editable form data form if the stage allows it
    if allow_edit_form_data:
        from .forms import DynamicForm

        editable_form = DynamicForm(
            form_def,
            user=request.user,
            initial_data=submission.form_data,
        )

    # Build approval progress context from workflow stages
    all_approval_field_names: list = []
    approval_stages: list = []
    parallel_tasks: list = []
    workflow_mode = "none"
    current_stage_number = task.stage_number or 1
    workflow = form_def.workflow
    rcl_ctx = None
    if form_def and form_def.slug == "release-credit-limit":
        from .services.release_credit_limit_workflow import get_rcl_review_context

        rcl_ctx = get_rcl_review_context(request.user, submission)

    if workflow:
        stages = list(workflow.stages.order_by("order"))

        if stages:
            # -------- staged workflow --------
            workflow_mode = "staged"
            all_sub_tasks = list(
                submission.approval_tasks.select_related(
                    "workflow_stage", "assigned_group", "assigned_to"
                ).all()
            )
            if form_def and form_def.slug == "release-credit-limit":
                from .services.release_credit_limit_workflow import build_rcl_approval_stages

                is_rcl_hierarchy_pending = bool(
                    (rcl_ctx or {}).get("matrix", {}).get("hierarchy_pending")
                )
                rcl_target_level = (
                    ""
                    if is_rcl_hierarchy_pending
                    else str(
                        (rcl_ctx or {}).get("matrix", {}).get("target_final_level")
                        or (submission.form_data or {}).get("rcl_target_final_level")
                        or ""
                    ).strip().upper()
                )
                approval_stages, current_stage_number = build_rcl_approval_stages(
                    submission,
                    stages,
                    all_sub_tasks,
                    rcl_target_level,
                    exclude_skipped=True,
                    hierarchy_pending=is_rcl_hierarchy_pending,
                )
            elif form_def and form_def.slug == "permohonan-kontrak":
                approval_stages, current_stage_number = _build_kontrak_approval_stages(
                    submission, stages, all_sub_tasks
                )
            else:
                approval_stages = _build_staged_approval_wizard(
                    submission, stages, all_sub_tasks, current_stage_number
                )

            # Collect stage-scoped field names so the template can exclude
            # them from the read-only "Submission Data" table.
            all_approval_field_names = list(
                form_def.fields.filter(workflow_stage__isnull=False).values_list(
                    "field_name", flat=True
                )
            )

        elif submission.approval_tasks.filter(assigned_group__isnull=False).exists():
            # -------- legacy unstaged parallel tasks --------
            workflow_mode = "all"
            for t in submission.approval_tasks.filter(
                assigned_group__isnull=False
            ).select_related("assigned_group"):
                parallel_tasks.append(
                    {
                        "task": t,
                        "group_name": t.assigned_group.name
                        if t.assigned_group
                        else "—",
                        "is_current": t.id == task.id,
                    }
                )

    # Resolve fresh presigned URLs for any file-upload fields
    form_data = _resolve_form_data_urls(submission.form_data)
    can_view_pwvm_section = _user_can_view_pwvm_section(request.user)
    if getattr(submission.form_definition, "slug", "") == "pengajuan-biaya" and not can_view_pwvm_section:
        pwvm_restricted_keys = {
            "nomor_ppvm", "nomor_pwvm", "realisasi_nominal", "catatan_realisasi",
            "lampiran_realisasi", "status_transfer_dana", "tanggal_transfer_dana",
            "nominal_transfer", "nomor_referensi_transfer",
        }
        form_data = {k: v for k, v in (form_data or {}).items() if k not in pwvm_restricted_keys}
    if submission.form_definition and submission.form_definition.slug == "permohonan-kontrak":
        spk_str = str(form_data.get("nomor_spk") or "").strip()
        if not spk_str or "No." in spk_str or "/SK-" not in spk_str or spk_str.startswith("SPK-"):
            try:
                from .company_profiles import format_official_spk_number, resolve_company_profile
                import re
                m_spk = re.search(r"(\d+)", spk_str)
                seq_val = int(m_spk.group(1)) if m_spk else submission.id
                c_prof = resolve_company_profile(form_data=form_data, user=submission.user)
                form_data["nomor_spk"] = format_official_spk_number(
                    nomor=seq_val,
                    brand=form_data.get("brand") or "LADY",
                    cabang=form_data.get("cabang") or "PUSAT",
                    date_val=submission.submitted_at or submission.created_at,
                    company_profile=c_prof,
                    perusahaan=form_data.get("perusahaan"),
                )
            except Exception:
                pass
    form_data_ordered = _build_ordered_form_data(submission, form_data)

    # Resolve presigned URLs for model-level attachments (e.g. migrated SP files)
    resolved_attachments = _resolve_attachments(submission.attachments)

    # Resolve the approve-button label from the stage (each parallel stage
    # has its own label, so no per-group override is needed).
    approve_label = (
        task.workflow_stage.approve_label
        if task.workflow_stage and task.workflow_stage.approve_label
        else ""
    )

    # Build the list of prior stages the approver may send back to.
    # For sub-workflow tasks we look at the sub-workflow's own stage set.
    send_back_stages: list = []
    if task.workflow_stage and task.workflow_stage.allow_send_back is not None:
        # current task's stage is NOT a send-back target for itself; only
        # stages with a *lower* order value and allow_send_back=True qualify.
        current_order = task.workflow_stage.order
        if task.sub_workflow_instance_id:
            sub_wf = task.sub_workflow_instance.definition.sub_workflow
            send_back_stages = list(
                sub_wf.stages.filter(
                    allow_send_back=True, order__lt=current_order
                ).order_by("order")
            )
        else:
            wf_for_send_back = task.workflow_stage.workflow
            send_back_stages = list(
                wf_for_send_back.stages.filter(
                    allow_send_back=True, order__lt=current_order
                ).order_by("order")
            )

    # Build completed approval step sections so stage 2+ approvers can see
    # prior approval step field data (with file URLs resolved).
    approval_step_sections = _build_approval_step_sections(submission)

    approval_form_enhancements_config = (
        json.dumps(approval_step_form.get_enhancements_config())
        if approval_step_form is not None
        else "null"
    )

    # Signing token for Stage 4 (Direksi) / External store signature portal
    signing_token = None
    if task.workflow_stage and (
        task.workflow_stage.order == 4
        or "direksi" in (task.workflow_stage.name or "").lower()
        or "ttd toko" in (task.workflow_stage.name or "").lower()
    ):
        from .workflow_engine import ensure_signing_token_for_stage
        signing_token = ensure_signing_token_for_stage(submission, task.workflow_stage, task)
    else:
        signing_token = getattr(submission, "signing_tokens", None)
        if signing_token:
            signing_token = signing_token.order_by("-created_at").first()

    signing_url = signing_token.get_signing_url(request) if signing_token else None

    ematerai_friendly_error = ""
    stamped_doc = getattr(submission, "stamped_document", None)
    if stamped_doc and stamped_doc.status == "failed" and stamped_doc.error_message:
        from .services.ematerai import EMeteraiService

        doc_no_lbl = (
            (submission.form_data or {}).get("nomor_spk")
            or f"#{submission.id}"
        )
        ematerai_friendly_error = EMeteraiService.format_user_error(
            stamped_doc.error_message,
            doc_no=doc_no_lbl,
            context="detail",
        )

    # Render document template preview if available (e.g. SPK document with store signature)
    rendered_doc_html = None
    form_def = submission.form_definition
    if form_def.slug == "permohonan-kontrak":
        from .company_profiles import resolve_spk_document_template
        doc_template = resolve_spk_document_template(form_def, submission=submission)
    else:
        doc_template = form_def.document_templates.filter(is_active=True).first()

    if doc_template:
        try:
            rendered_doc_html = doc_template.render(submission)
        except Exception as exc:
            logger.error("Error rendering document template in approve view: %s", exc)
            rendered_doc_html = None

    # Prepare HRMS-enriched delegation candidate list
    from django.contrib.auth import get_user_model
    UserModel = get_user_model()
    raw_candidates = (
        UserModel.objects.filter(is_active=True)
        .exclude(id=request.user.id)
        .select_related("employee_profile")
        .order_by("first_name", "username")
    )
    user_ep = getattr(request.user, "employee_profile", None)
    delegation_candidates = []
    for u in raw_candidates:
        ep = getattr(u, "employee_profile", None)
        pos = getattr(ep, "position", "") if ep else ""
        dept = getattr(ep, "department", "") if ep else ""
        nik = getattr(ep, "nik", "") if ep else ""
        is_subordinate = False
        is_same_dept = False
        if ep:
            if ep.supervisor_1 == request.user or ep.supervisor_2 == request.user:
                is_subordinate = True
            if user_ep and user_ep.department and ep.department == user_ep.department:
                is_same_dept = True
        delegation_candidates.append({
            "user": u,
            "id": u.id,
            "name": u.get_full_name() or u.username,
            "username": u.username,
            "position": pos or "Staff / Karyawan",
            "department": dept or "Umum",
            "nik": nik,
            "is_subordinate": is_subordinate,
            "is_same_dept": is_same_dept,
        })
    delegation_candidates.sort(
        key=lambda c: (not c["is_subordinate"], not c["is_same_dept"], c["name"])
    )

    return render(
        request,
        "django_forms_workflows/approve.html",
        {
            "task": task,
            "submission": submission,
            "doc_number_label": _get_submission_doc_number_label(submission),
            "can_manage_ematerai": user_can_manage_ematerai(request.user, submission),
            "is_manual_contract_flow": _is_manual_contract_flow(submission),
            "rendered_doc_html": rendered_doc_html,
            "signing_token": signing_token,
            "signing_url": signing_url,
            "ematerai_friendly_error": ematerai_friendly_error,
            "approval_step_form": approval_step_form,
            "approval_form_enhancements_config": approval_form_enhancements_config,
            "has_approval_step_fields": has_approval_step_fields,
            "allow_edit_form_data": allow_edit_form_data,
            "editable_form": editable_form,
            "approval_field_names": all_approval_field_names,
            # staged
            "approval_stages": approval_stages,
            "current_stage_number": current_stage_number,
            "total_stages": len(approval_stages),
            # parallel legacy
            "parallel_tasks": parallel_tasks,
            # shared
            "workflow_mode": workflow_mode,
            "form_data": form_data,
            "form_data_ordered": form_data_ordered,
            "resolved_attachments": resolved_attachments,
            "rcl_ctx": rcl_ctx,
            # prior approval step responses
            "approval_step_sections": approval_step_sections,
            # custom button label
            "approve_label": approve_label,
            # sub-workflow context (None for regular tasks)
            "sub_workflow_instance": task.sub_workflow_instance,
            # send-back targets (empty list → panel hidden in template)
            "send_back_stages": send_back_stages,
            # reassign option
            "allow_reassign": bool(
                task.workflow_stage and task.workflow_stage.allow_reassign
            ),
            # hide the public decision comment textarea
            "hide_comment_field": bool(
                task.workflow_stage and task.workflow_stage.hide_comment_field
            ),
            # Permission tier flags (see approve_submission permission tiers).
            "read_only": read_only,
            "is_completed_task": is_completed_task,
            "acting_on_behalf": acting_on_behalf,
            "assignee_display": assignee_display,
            # Sub-review / HRMS Delegation support
            "active_delegation": active_delegation,
            "is_delegated_staff": is_delegated_staff,
            "completed_delegation": completed_delegation,
            "delegation_candidates": delegation_candidates,
            "can_view_pwvm_section": can_view_pwvm_section,
            "can_view_biaya_coa": _user_can_view_biaya_coa(request.user),
        },
    )


@login_required
def reassign_task(request, task_id):
    """Reassign an approval task to another member of the stage's approval groups."""
    from django.contrib.auth import get_user_model

    user_model = get_user_model()
    task = get_object_or_404(ApprovalTask, id=task_id)

    if task.status != "pending":
        messages.warning(request, "This task has already been processed.")
        return redirect("forms_workflows:approval_inbox")

    stage = task.workflow_stage
    if not stage or not stage.allow_reassign:
        messages.error(request, "Reassignment is not enabled for this approval step.")
        return redirect("forms_workflows:approval_inbox")

    # Permission: current assignee, any member of the stage's reassignment
    # groups (falls back to approval groups), or superuser can reassign.
    reassign_groups = list(stage.get_reassignment_groups())
    reassign_group_ids = {g.pk for g in reassign_groups}
    can_reassign = (
        task.assigned_to == request.user
        or request.user.groups.filter(pk__in=reassign_group_ids).exists()
        or request.user.is_superuser
    )
    if not can_reassign:
        messages.error(request, "You don't have permission to reassign this task.")
        return redirect("forms_workflows:approval_inbox")

    if request.method == "POST":
        new_assignee_id = request.POST.get("new_assignee_id", "").strip()
        if not new_assignee_id:
            messages.error(request, "Please select a user to reassign to.")
            return redirect("forms_workflows:reassign_task", task_id=task_id)

        try:
            new_assignee = user_model.objects.get(pk=new_assignee_id)
        except user_model.DoesNotExist:
            messages.error(request, "Selected user not found.")
            return redirect("forms_workflows:reassign_task", task_id=task_id)

        # Validate the new assignee is in one of the stage's reassignment groups
        if not new_assignee.groups.filter(pk__in=reassign_group_ids).exists():
            messages.error(
                request,
                "The selected user is not a member of any reassignment group for this stage.",
            )
            return redirect("forms_workflows:reassign_task", task_id=task_id)

        # Clear `assigned_group` alongside setting `assigned_to`. A task
        # ending up with BOTH set leaks the group label in any consumer
        # that prefers the group field (the inbox AJAX serializer used to
        # render "Online Operations" instead of "Jane Doe" after a
        # group→individual reassignment), and breaks
        # `notify_stage_groups` resolution (which relies on the
        # group-fallback marker `assigned_to_id IS NULL`).
        old_assignee = task.assigned_to
        old_group = task.assigned_group
        task.assigned_to = new_assignee
        task.assigned_group = None
        task.save(update_fields=["assigned_to", "assigned_group"])

        AuditLog.objects.create(
            action="reassign",
            object_type="ApprovalTask",
            object_id=task.id,
            user=request.user,
            user_ip=get_client_ip(request),
            changes={
                "old_assignee": old_assignee.username if old_assignee else None,
                "old_group": old_group.name if old_group else None,
                "new_assignee": new_assignee.username,
                "submission_id": task.submission_id,
            },
        )

        # Notify the new assignee
        from .workflow_engine import _notify_task_request

        _notify_task_request(task)

        messages.success(
            request,
            f"Task reassigned to {new_assignee.get_full_name() or new_assignee.username}.",
        )
        return redirect("forms_workflows:approval_inbox")

    # GET — show reassignment form with eligible users
    eligible_users = (
        user_model.objects.filter(groups__pk__in=reassign_group_ids, is_active=True)
        .distinct()
        .order_by("last_name", "first_name", "username")
    )

    return render(
        request,
        "django_forms_workflows/reassign_task.html",
        {
            "task": task,
            "submission": task.submission,
            "stage": stage,
            "eligible_users": eligible_users,
        },
    )


@login_required
def sub_workflow_detail(request, instance_id):
    """View details of a single sub-workflow instance (e.g. Payment 1)."""
    from .models import SubWorkflowInstance

    instance = get_object_or_404(SubWorkflowInstance, id=instance_id)
    submission = instance.parent_submission

    can_view = (
        submission.submitter == request.user
        or request.user.is_superuser
        or user_can_approve(request.user, submission)
        or request.user.groups.filter(
            id__in=submission.form_definition.admin_groups.all()
        ).exists()
        or request.user.groups.filter(
            id__in=submission.form_definition.reviewer_groups.all()
        ).exists()
    )
    if not can_view:
        messages.error(request, "You don't have permission to view this.")
        return redirect("forms_workflows:form_submission_hub", slug=submission.form_definition.slug)

    tasks = instance.approval_tasks.select_related(
        "assigned_to", "assigned_group", "completed_by", "workflow_stage"
    ).order_by("created_at")

    return render(
        request,
        "django_forms_workflows/sub_workflow_detail.html",
        {
            "instance": instance,
            "submission": submission,
            "tasks": tasks,
            "form_data_slice": instance.form_data_slice,
        },
    )


@login_required
def completed_approvals(request):
    """View completed submissions where the user was part of the approval workflow.

    Shows submissions with status approved/rejected/withdrawn where the current
    user had an ApprovalTask assigned directly or via group membership.  This
    provides a history / audit view for approvers, which is especially important
    for business-process workflows (e.g. PCN) where data retention matters.

    Accepts an optional ``?category=<slug>`` query parameter and an optional
    ``?form=<slug>`` query parameter for narrowing the list.
    """
    _history_statuses = ["approved", "pending_approval", "rejected", "withdrawn"]
    user_groups = request.user.groups.all()
    base_submissions = _filter_completed_submissions_for_user_scope(
        request.user, _history_statuses
    )

    # --- Category counts (for the filter bar) ---
    raw_counts = (
        base_submissions.values(
            "form_definition__category__pk",
            "form_definition__category__name",
            "form_definition__category__slug",
            "form_definition__category__icon",
            "form_definition__category__order",
        )
        .annotate(count=models.Count("id"))
        .order_by(
            "form_definition__category__order",
            "form_definition__category__name",
        )
    )

    category_counts = []
    for row in raw_counts:
        slug = row["form_definition__category__slug"]
        if slug:
            category_counts.append(
                {
                    "name": row["form_definition__category__name"],
                    "slug": slug,
                    "icon": row["form_definition__category__icon"] or "",
                    "count": row["count"],
                }
            )

    # Derive from the aggregation we already ran — saves a redundant COUNT(*) query
    total_count = sum(c["count"] for c in category_counts)

    # --- Pending tasks count for cross-tab badge ---
    pending_tasks_count = _filter_tasks_for_user_scope(
        ApprovalTask.objects.filter(status="pending"),
        request.user,
    ).count()

    # --- Apply optional category filter ---
    category_slug = request.GET.get("category", "").strip()
    active_category = None
    if category_slug:
        filtered_submissions = base_submissions.filter(
            form_definition__category__slug=category_slug
        )
        active_category = next(
            (c for c in category_counts if c["slug"] == category_slug), None
        )

    # --- Form counts within the active category (for the form-level filter bar) ---
    form_slug = request.GET.get("form", "").strip()
    form_counts = []
    active_form = None

    if category_slug:
        raw_form_counts = (
            filtered_submissions.values(
                "form_definition__pk",
                "form_definition__name",
                "form_definition__slug",
            )
            .annotate(count=models.Count("id"))
            .order_by("form_definition__name")
        )
        form_counts = [
            {
                "name": r["form_definition__name"],
                "slug": r["form_definition__slug"],
                "count": r["count"],
            }
            for r in raw_form_counts
            if r["form_definition__slug"]
        ]
        if form_slug:
            active_form = next((f for f in form_counts if f["slug"] == form_slug), None)

    status_filter = request.GET.get("status", "").strip()

    # --- Bulk export flags (fast EXISTS — no full queryset fetch needed) ---
    any_exportable = base_submissions.filter(
        form_definition__workflows__allow_bulk_export=True
    ).exists()
    any_pdf_exportable = base_submissions.filter(
        form_definition__workflows__allow_bulk_pdf_export=True
    ).exists()

    # --- Form fields for column picker (when a specific form is filtered) ---
    form_fields = []
    if form_slug and active_form:
        try:
            form_def_obj = FormDefinition.objects.get(slug=form_slug)
            form_fields = list(
                FormField.objects.filter(form_definition=form_def_obj)
                .exclude(
                    field_type__in=[
                        "section",
                        "display_text",
                        "file",
                        "multifile",
                        "signature",
                    ]
                )
                .order_by("order")
                .values("field_name", "field_label")
            )
        except FormDefinition.DoesNotExist:
            logger.debug(
                "FormDefinition not found when loading export fields for completed tasks"
            )

    # Compute default sort column index for DataTables (completed_at)
    _exp_off = 1 if (any_exportable or any_pdf_exportable) else 0
    _cat_off = 0 if category_slug else 1
    # columns: [checkbox?] actions [category?] form submitter status submitted_at completed_at
    default_sort_col = _exp_off + 1 + _cat_off + 4  # index of completed_at

    return render(
        request,
        "django_forms_workflows/completed_approvals.html",
        {
            "category_counts": category_counts,
            "active_category": active_category,
            "category_slug": category_slug,
            "total_count": total_count,
            "pending_tasks_count": pending_tasks_count,
            "form_counts": form_counts,
            "form_slug": form_slug,
            "active_form": active_form,
            "status_filter": status_filter,
            "any_exportable": any_exportable,
            "any_pdf_exportable": any_pdf_exportable,
            "can_push_notifications": False,
            "can_export_pengajuan_biaya": _user_can_export_pengajuan_biaya(request.user),
            "form_fields": form_fields,
            "default_sort_col": default_sort_col,
        },
    )


@login_required
def withdraw_submission(request, submission_id):
    """Withdraw a submission"""
    submission = get_object_or_404(FormSubmission, id=submission_id)

    # Only submitter can withdraw
    if submission.submitter != request.user:
        return HttpResponseForbidden("You can only withdraw your own submissions.")

    # Check if withdrawal is allowed
    if not submission.form_definition.allow_withdrawal:
        messages.error(request, "This form does not allow withdrawal.")
        return redirect(
            "forms_workflows:submission_detail", submission_id=submission_id
        )

    # Can only withdraw if not yet approved/rejected
    if submission.status in ["approved", "rejected", "withdrawn"]:
        messages.error(request, "This submission cannot be withdrawn.")
        return redirect(
            "forms_workflows:submission_detail", submission_id=submission_id
        )

    if request.method == "POST":
        submission.status = "withdrawn"
        submission.completed_at = timezone.now()
        submission.save()

        # Cancel pending approval tasks
        submission.approval_tasks.filter(status="pending").update(status="skipped")

        # Log audit
        AuditLog.objects.create(
            action="withdraw",
            object_type="FormSubmission",
            object_id=submission.id,
            user=request.user,
            user_ip=get_client_ip(request),
            comments="Submission withdrawn by submitter",
        )

        # Dispatch form_withdrawn notification rules.
        from .workflow_engine import _dispatch_notification_rules

        _dispatch_notification_rules(submission, "form_withdrawn")

        messages.success(request, "Submission withdrawn successfully.")
        return redirect("forms_workflows:form_submission_hub", slug=submission.form_definition.slug)

    return render(
        request,
        "django_forms_workflows/withdraw_confirm.html",
        {"submission": submission},
    )


@login_required
def discard_draft(request, submission_id):
    """Permanently delete a draft submission owned by the current user."""
    submission = get_object_or_404(FormSubmission, id=submission_id)
    is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest" or request.META.get("HTTP_X_REQUESTED_WITH") == "XMLHttpRequest"

    # Only the submitter may discard their own draft
    if submission.submitter != request.user:
        if is_ajax:
            return JsonResponse({"success": False, "error": "Akses ditolak."}, status=403)
        return HttpResponseForbidden("You can only discard your own drafts.")

    # Must actually be a draft
    if submission.status != "draft":
        if is_ajax:
            return JsonResponse({"success": False, "error": "Hanya draf yang dapat dibuang."}, status=400)
        messages.error(request, "Only drafts can be discarded.")
        return redirect(
            "forms_workflows:submission_detail", submission_id=submission_id
        )

    if request.method == "POST":
        form_name = submission.form_definition.name
        submission.delete()

        AuditLog.objects.create(
            action="update",
            object_type="FormSubmission",
            object_id=submission_id,
            user=request.user,
            user_ip=get_client_ip(request),
            comments=f'Draft discarded for form "{form_name}"',
        )

        if is_ajax:
            return JsonResponse({"success": True, "message": "Draft discarded successfully."})

        messages.success(request, "Draft discarded.")
        if submission.form_definition:
            return redirect("forms_workflows:form_submission_hub", slug=submission.form_definition.slug)
        return redirect("forms_workflows:form_submission_hub", slug="permohonan-kontrak")

    return render(
        request,
        "django_forms_workflows/discard_draft_confirm.html",
        {"submission": submission},
    )


@login_required
def resubmit_submission(request, submission_id):
    """Create a new draft pre-filled with data from a rejected or withdrawn submission.

    When ``allow_resubmit`` is enabled on the form definition, the original
    submitter can initiate a new submission that starts with the old form data
    already populated so they only need to correct whatever caused the rejection
    or withdrawal, rather than re-entering everything from scratch.

    GET  – display a confirmation page.
    POST – create (or overwrite) a draft submission with the old form data, then
           redirect to the form submission page where the user can review and edit
           before submitting.
    """
    submission = get_object_or_404(FormSubmission, id=submission_id)
    form_def = submission.form_definition

    # Only the original submitter may resubmit
    if submission.submitter != request.user:
        return HttpResponseForbidden("You can only resubmit your own submissions.")
    if form_def.slug in RESTRICTED_INITIATOR_SLUGS and not user_can_initiate_form(request.user, form_def):
        return _render_kontrak_approver_only_forbidden(request, form_def)

    # Check the form is configured to allow resubmission
    if not form_def.allow_resubmit:
        messages.error(request, "This form does not allow resubmission.")
        return redirect(
            "forms_workflows:submission_detail", submission_id=submission_id
        )

    # Only rejected or withdrawn submissions can be resubmitted
    if submission.status not in ("rejected", "withdrawn"):
        messages.error(
            request, "Only rejected or withdrawn submissions can be resubmitted."
        )
        return redirect(
            "forms_workflows:submission_detail", submission_id=submission_id
        )

    # Check if the user already has an existing draft for this form
    existing_draft = FormSubmission.objects.filter(
        form_definition=form_def, submitter=request.user, status="draft"
    ).first()

    if request.method == "POST":
        # Strip file-upload entries from the prefill data — browsers cannot
        # pre-populate file inputs, so carrying forward stale file metadata
        # would only confuse the DynamicForm validation on re-submission.
        prefill_data = {
            k: v
            for k, v in (submission.form_data or {}).items()
            if not (isinstance(v, dict) and "path" in v)
        }

        if existing_draft:
            # Overwrite the existing draft with the old submission's data
            existing_draft.form_data = prefill_data
            existing_draft.save()
            draft = existing_draft
            messages.info(
                request,
                "Your existing draft has been replaced with data from your previous "
                f"submission #{submission.id}. Please review all fields before submitting.",
            )
        else:
            draft = FormSubmission.objects.create(
                form_definition=form_def,
                submitter=request.user,
                status="draft",
                form_data=prefill_data,
                submission_ip=get_client_ip(request),
                user_agent=request.META.get("HTTP_USER_AGENT", ""),
            )
            messages.success(
                request,
                f"A draft has been created from your previous submission #{submission.id}. "
                "Please review and update the fields before submitting.",
            )

        # Audit log
        AuditLog.objects.create(
            action="create",
            object_type="FormSubmission",
            object_id=str(draft.id),
            user=request.user,
            details=f"Created draft from submission #{submission.id}",
            ip_address=get_client_ip(request),
        )

        return redirect("forms_workflows:form_submit", slug=form_def.slug)

    return render(
        request,
        "django_forms_workflows/resubmit_confirm.html",
        {
            "submission": submission,
            "existing_draft": existing_draft,
        },
    )


@login_required
@require_http_methods(["POST"])
def submit_realisasi_biaya(request, submission_id):
    """
    Pemohon inputs Nomor PWVM (JDE) and Realisasi report on Stage 5 of Pengajuan Biaya.
    Validates mandatory Nomor PWVM, updates submission form_data, and advances workflow to Stage 6 (Finance Pusat Closing).
    """
    submission = get_object_or_404(FormSubmission, id=submission_id)
    form_def = submission.form_definition

    if getattr(form_def, "slug", "") != "pengajuan-biaya":
        messages.error(request, "Endpoint ini hanya untuk formulir Pengajuan Biaya.")
        return redirect("forms_workflows:submission_detail", submission_id=submission_id)

    # Permission check: Submitter or superuser/staff
    is_submitter = (submission.submitter == request.user)
    if not (is_submitter or request.user.is_superuser or request.user.is_staff):
        return HttpResponseForbidden("Hanya Pemohon yang berwenang mengisi Laporan Realisasi.")

    if submission.current_stage_order != 5:
        messages.warning(request, f"Pengajuan tidak berada pada tahap input realisasi (saat ini tahap {submission.current_stage_order}).")
        return redirect("forms_workflows:submission_detail", submission_id=submission_id)

    nomor_pwvm = (request.POST.get("nomor_pwvm") or request.POST.get("nomor_ppvm") or "").strip()
    if not nomor_pwvm:
        messages.error(request, "Nomor Dokumen PWVM (JDE) wajib diisi sebelum submit laporan realisasi.")
        return redirect("forms_workflows:submission_detail", submission_id=submission_id)

    submission.form_data = submission.form_data or {}
    submission.form_data["nomor_ppvm"] = nomor_pwvm
    submission.form_data["nomor_pwvm"] = nomor_pwvm
    submission.form_data["realisasi_submitted_at"] = timezone.now().strftime("%d %b %Y, %H:%M WIB")
    submission.save(update_fields=["form_data"])

    # Complete Stage 5 approval task and advance workflow to Stage 6 (Finance Closing)
    task = submission.approval_tasks.filter(status="pending", workflow_stage__order=5).first()
    if not task:
        task = submission.approval_tasks.filter(status="pending").first()

    if task:
        task.status = "approved"
        task.decision = "approve"
        task.completed_by = request.user
        task.completed_at = timezone.now()
        task.comments = f"No. PWVM '{nomor_pwvm}' diserahkan oleh Pemohon."
        task.save()

        from .workflow_engine import handle_approval
        workflow = task.workflow_stage.workflow if (task.workflow_stage and task.workflow_stage.workflow) else getattr(submission.form_definition, "workflow", None)
        if workflow:
            handle_approval(submission, task, workflow)

        # Ensure Stage 6 (Finance) task exists and is assigned properly
        from .models import WorkflowStage
        stage6 = WorkflowStage.objects.filter(workflow=workflow, order=6).first() if workflow else None
        if stage6:
            if not submission.approval_tasks.filter(status="pending", workflow_stage=stage6).exists():
                grp6 = stage6.approval_groups.first()
                ApprovalTask.objects.create(
                    submission=submission,
                    workflow_stage=stage6,
                    assigned_group=grp6,
                    stage_number=6,
                    step_number=6,
                    step_name=stage6.name,
                    status="pending",
                )
            submission.status = "pending_approval"
            submission.current_step = 6
            submission.save(update_fields=["status", "current_step"])

    AuditLog.objects.create(
        action="realisasi_submitted",
        object_type="FormSubmission",
        object_id=str(submission.id),
        user=request.user,
        user_ip=get_client_ip(request),
        changes={
            "nomor_pwvm": nomor_pwvm,
            "nominal_transfer": submission.form_data.get("nominal_transfer"),
        },
    )

    messages.success(
        request,
        f"Laporan Realisasi dengan No. Dokumen PWVM (JDE) '{nomor_pwvm}' berhasil diserahkan dan diteruskan ke Finance Pusat untuk penutupan akhir (Closing)."
    )
    return redirect("forms_workflows:submission_detail", submission_id=submission_id)


def _user_can_export_pengajuan_biaya(user) -> bool:
    """Return True if user belongs to a Finance group or is superuser."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return user.groups.filter(name__icontains="finance").exists()


@login_required
def export_pengajuan_biaya_excel(request):
    """Export Pengajuan Biaya submissions to Excel (.xlsx) for Finance monitoring & reconciliation."""
    if not _user_can_export_pengajuan_biaya(request.user):
        return HttpResponseForbidden("Hanya role Finance atau Administrator yang berhak mengekspor data Pengajuan Biaya.")

    import io
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    form_def = get_object_or_404(FormDefinition, slug="pengajuan-biaya")
    qs = FormSubmission.objects.filter(form_definition=form_def).select_related("submitter").prefetch_related(
        "approval_tasks__workflow_stage"
    ).order_by("-created_at")

    search_query = request.GET.get("q", "").strip()
    if search_query:
        qs = qs.filter(
            _build_submission_search_q(search_query, "pengajuan-biaya", active_pic_only=True)
        ).distinct()

    status_filter = request.GET.get("status", "all").strip().lower()
    if status_filter in ("menunggu", "pending", "pending_approval"):
        qs = qs.filter(status__in=["pending_approval", "submitted"])
    elif status_filter in ("needs_revision", "revisi"):
        qs = qs.filter(status="needs_revision")
    elif status_filter in ("disetujui", "approved"):
        qs = qs.filter(status="approved")
    elif status_filter in ("ditolak", "rejected"):
        qs = qs.filter(status="rejected")
    elif status_filter == "draft":
        qs = qs.filter(status="draft")
    elif status_filter == "withdrawn":
        qs = qs.filter(status="withdrawn")
    else:
        qs = qs.exclude(status="draft")

    date_from = request.GET.get("date_from", "").strip()
    date_to = request.GET.get("date_to", "").strip()
    if date_from:
        try:
            qs = qs.filter(created_at__date__gte=date.fromisoformat(date_from))
        except ValueError:
            pass
    if date_to:
        try:
            qs = qs.filter(created_at__date__lte=date.fromisoformat(date_to))
        except ValueError:
            pass

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Pengajuan Biaya"

    headers = [
        "No",
        "No. Pengajuan",
        "Tanggal Pengajuan",
        "Cabang",
        "Pemohon",
        "Jenis Pengajuan",
        "Kategori",
        "PIC Pusat",
        "Rincian Item",
        "Total Pengajuan (Rp)",
        "Metode Pembayaran",
        "Nama Bank / Provider VA",
        "No. Rekening / VA",
        "Status",
        "Stage Saat Ini",
        "Status Transfer Dana",
        "Tanggal Transfer (Finance)",
        "Nominal Transfer (Rp)",
        "No. Referensi Transfer",
        "No. PWVM (JDE)",
        "Tanggal Input PWVM",
    ]
    ws.append(headers)

    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=10)
    thin_side = Side(border_style="thin", color="CBD5E1")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    for col_idx in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=col_idx)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = cell_border
    ws.row_dimensions[1].height = 24
    ws.freeze_panes = "A2"

    status_labels = {
        "pending_approval": "Pending Approval",
        "submitted": "Submitted",
        "approved": "Disetujui / Selesai",
        "rejected": "Ditolak",
        "needs_revision": "Perlu Revisi",
        "draft": "Draft",
        "withdrawn": "Dibatalkan",
    }

    for idx, sub in enumerate(qs, start=1):
        fd = sub.form_data or {}
        pending_t = next((t for t in sub.approval_tasks.all() if t.status == "pending"), None)
        stage_name = (
            pending_t.workflow_stage.name
            if (pending_t and pending_t.workflow_stage)
            else ("Selesai" if sub.status == "approved" else status_labels.get(sub.status, sub.status))
        )
        pemohon = (
            (sub.submitter.get_full_name() or sub.submitter.username)
            if sub.submitter
            else "-"
        )
        tgl_str = (
            fd.get("tanggal_pengajuan")
            or (timezone.localtime(sub.created_at).strftime("%Y-%m-%d") if sub.created_at else "-")
        )
        try:
            tot_nom = int(float(str(fd.get("total_nominal") or 0).replace(",", "")))
        except (ValueError, TypeError):
            tot_nom = 0
        try:
            nom_trf = int(float(str(fd.get("nominal_transfer") or 0).replace(",", "")))
        except (ValueError, TypeError):
            nom_trf = 0

        raw_st_trf = str(fd.get("status_transfer_dana") or "").strip().lower()
        is_transferred = (
            "sudah" in raw_st_trf
            or "berhasil" in raw_st_trf
            or sub.status == "approved"
            or sub.current_stage_order > 4
            or nom_trf > 0
            or bool(str(fd.get("tanggal_transfer_dana") or "").strip())
        )
        transfer_status_label = "Sudah Ditransfer" if is_transferred else "Belum Ditransfer"

        row_vals = [
            idx,
            fd.get("nomor_pengajuan") or f"#{sub.id}",
            tgl_str,
            fd.get("cabang") or "-",
            pemohon,
            fd.get("jenis_pengajuan") or "Barang",
            fd.get("kategori_barang") or "-",
            fd.get("pic") or "-",
            fd.get("rincian_item") or "-",
            tot_nom,
            fd.get("metode_pembayaran") or "-",
            fd.get("nama_bank") or "-",
            fd.get("nomor_rekening") or "-",
            status_labels.get(sub.status, sub.status),
            stage_name,
            transfer_status_label,
            fd.get("tanggal_transfer_dana") or "-",
            nom_trf,
            fd.get("nomor_referensi_transfer") or "-",
            fd.get("nomor_pwvm") or fd.get("nomor_ppvm") or "-",
            fd.get("realisasi_submitted_at") or "-",
        ]
        ws.append(row_vals)
        r_num = idx + 1
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=r_num, column=col_idx)
            cell.border = cell_border
            if col_idx in (10, 18):
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="right", vertical="top")
            elif col_idx in (1, 3, 17):
                cell.alignment = Alignment(horizontal="center", vertical="top")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=(col_idx == 9))

    col_widths = [6, 26, 15, 22, 20, 18, 28, 24, 42, 18, 22, 22, 20, 18, 32, 20, 18, 18, 22, 20, 20]
    for i, w in enumerate(col_widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    AuditLog.objects.create(
        action="export_biaya",
        object_type="FormDefinition",
        object_id=form_def.id,
        user=request.user,
        user_ip=get_client_ip(request),
        changes={
            "status_filter": status_filter,
            "date_from": date_from,
            "date_to": date_to,
            "search": search_query,
            "row_count": qs.count(),
        },
    )

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    ts = timezone.localtime(timezone.now()).strftime("%Y%m%d_%H%M")
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="Export_Pengajuan_Biaya_{ts}.xlsx"'
    return resp


def _resolve_spk_pdf_filename(submission_or_data, submission_id=None, suffix="") -> str:
    """
    Generate an official, sanitized PDF filename based on the submission's official SPK number.
    Replaces illegal filename/path characters with hyphens.
    Example: '001/SK-RAS/PUSAT/ELITE/XI/2026' -> 'SPK-001-SK-RAS-PUSAT-ELITE-XI-2026.pdf'
    """
    import re
    if hasattr(submission_or_data, "form_data"):
        form_data = submission_or_data.form_data or {}
        sub_id = getattr(submission_or_data, "id", None) or submission_id
    elif isinstance(submission_or_data, dict):
        form_data = submission_or_data
        sub_id = submission_id
    else:
        form_data = {}
        sub_id = submission_id

    spk_raw = str(form_data.get("nomor_spk") or "").strip()
    if not spk_raw or spk_raw.startswith("OTOMATIS") or spk_raw == "—" or "/" not in spk_raw or "No." in spk_raw or "/SK-" not in spk_raw:
        try:
            from .company_profiles import format_official_spk_number
            spk_raw = format_official_spk_number(
                nomor=form_data.get("nomor_spk") or sub_id or 1,
                brand=form_data.get("brand"),
                cabang=form_data.get("cabang"),
                perusahaan=form_data.get("perusahaan"),
                submission_id=sub_id,
            )
        except Exception:
            spk_raw = ""

    # Sanitize characters not allowed in filenames: / \ : * ? " < > | and spaces
    sanitized = re.sub(r'[/\\?%*:|"<>\s]+', '-', spk_raw).strip('-')
    if not sanitized:
        sanitized = f"Submission_{sub_id}" if sub_id else "SPK-Draft"

    prefix = "SPK-" if not sanitized.upper().startswith("SPK-") else ""
    sfx = f"_{suffix}" if suffix else ""
    return f"{prefix}{sanitized}{sfx}.pdf"


@csrf_exempt
def form_preview_pdf(request, slug):
    """
    Generate a dynamic in-memory PDF stream preview for the current form state
    without saving to the database (True WYSIWYG Parity).
    Accepts AJAX POST with FormData or JSON payload.
    """
    import io
    import json
    from django.http import HttpResponse, HttpResponseBadRequest
    from .models import FormDefinition, FormSubmission

    form_def = get_object_or_404(FormDefinition, slug=slug)
    if form_def.slug in RESTRICTED_INITIATOR_SLUGS:
        if not request.user.is_authenticated or not user_can_initiate_form(request.user, form_def):
            return _render_kontrak_approver_only_forbidden(request, form_def)

    if request.method != "POST":
        return HttpResponseBadRequest("Only POST method is allowed for PDF preview.")

    # Parse incoming payload
    form_data = {}
    if request.content_type and "application/json" in request.content_type:
        try:
            form_data = json.loads(request.body.decode("utf-8"))
        except Exception:
            form_data = {}
    else:
        for key in request.POST:
            val = request.POST.get(key)
            # Try parsing JSON values for complex grid fields
            if key in ["target_incentive", "discount_scheme", "tier_support", "lampiran_aset", "komponen_biaya"]:
                try:
                    parsed = json.loads(val)
                    form_data[key] = parsed
                except Exception:
                    form_data[key] = val
            else:
                form_data[key] = val

    # Build transient in-memory FormSubmission instance (unsaved)
    temp_submission = FormSubmission(
        form_definition=form_def,
        form_data=form_data,
        status="draft",
        submitter=request.user if request.user.is_authenticated else None,
    )
    temp_submission.id = 0  # Dummy ID for formatting

    filename = _resolve_spk_pdf_filename(form_data, suffix="preview")

    # 1. Generate PDF bytes via EMeteraiService (canonical ReportLab engine)
    try:
        from .services.ematerai import EMeteraiService
        show_placeholder = not EMeteraiService.is_manual_contract_flow(temp_submission)
        pdf_bytes, page_count = EMeteraiService.generate_spk_pdf_bytes(
            temp_submission, show_emeterai_placeholder=show_placeholder
        )
        if pdf_bytes and pdf_bytes.startswith(b"%PDF"):
            response = HttpResponse(pdf_bytes, content_type="application/pdf")
            response["Content-Disposition"] = f'inline; filename="{filename}"'
            response["X-Page-Count"] = str(page_count)
            response["Access-Control-Expose-Headers"] = "Content-Disposition, X-Page-Count"
            return response
    except Exception as e:
        logger.warning("ReportLab preview PDF generation failed for %s: %s", slug, e)

    # 2. Fallback to WeasyPrint if available
    try:
        from weasyprint import HTML
        from .company_profiles import resolve_spk_document_template
        template = resolve_spk_document_template(form_def, submission=temp_submission)
        if template:
            html_string = template.render(temp_submission)
            pdf_bytes = HTML(string=html_string, base_url=request.build_absolute_uri("/")).write_pdf()
            response = HttpResponse(pdf_bytes, content_type="application/pdf")
            response["Content-Disposition"] = f'inline; filename="{filename}"'
            response["Access-Control-Expose-Headers"] = "Content-Disposition"
            return response
    except Exception as weasy_err:
        logger.warning("WeasyPrint preview fallback failed for %s: %s", slug, weasy_err)

    return HttpResponseBadRequest("Unable to generate PDF preview at this time.")


@login_required
def form_next_spk_number(request, slug):
    """
    Return the next SPK number sequence for the given branch, brand, company, and year.
    Used by the form wizard to display accurate sequence on load and branch/brand change.
    """
    from django.http import JsonResponse
    from .company_profiles import (
        get_next_spk_sequence,
        format_official_spk_number,
        resolve_company_profile,
    )

    form_def = get_object_or_404(FormDefinition, slug=slug)
    if form_def.slug in RESTRICTED_INITIATOR_SLUGS and not user_can_initiate_form(request.user, form_def):
        return JsonResponse(
            {"success": False, "error": "Akses ditolak: Role Anda tidak memiliki izin inisiasi modul ini."},
            status=403,
        )
    ep = getattr(request.user, "employee_profile", None)
    user_branch = ep.branch if ep and ep.branch else "PUSAT"
    user_company = ep.company if ep and ep.company else None

    cabang = request.GET.get("cabang") or user_branch
    perusahaan = request.GET.get("perusahaan") or user_company
    year_str = request.GET.get("year")
    try:
        year = int(year_str) if year_str else timezone.now().year
    except (ValueError, TypeError):
        year = timezone.now().year

    draft_id_param = (
        request.GET.get("draft_id")
        or request.GET.get("draft")
        or request.GET.get("exclude_id")
    )
    exclude_id = None
    if draft_id_param:
        try:
            exclude_id = int(draft_id_param)
        except (ValueError, TypeError):
            exclude_id = None

    if form_def.slug == "release-credit-limit":
        import re as _re_cl
        from .company_profiles import format_official_cl_number

        address_number = (
            request.GET.get("address_number")
            or request.GET.get("address_number_jde")
            or ""
        ).strip()
        addr_clean = _re_cl.sub(r"[^A-Za-z0-9_-]", "", address_number).upper()
        if not addr_clean:
            return JsonResponse({
                "success": False,
                "error": "Lookup Customer JDE wajib dilakukan terlebih dahulu.",
                "nomor_spk": "",
                "sequence": None,
            })

        comp_prof = resolve_company_profile(
            form_data={"cabang": cabang, "perusahaan": perusahaan},
            user=request.user,
        )
        if not perusahaan or str(perusahaan).strip() in ("", "-- Select --", "—"):
            perusahaan = user_company or comp_prof.get("display_name", "PT Anugrah Cemerlang Abadi")

        if exclude_id:
            existing_draft = FormSubmission.objects.filter(id=exclude_id, form_definition=form_def).first()
            if existing_draft and existing_draft.form_data:
                existing_cl = str(
                    existing_draft.form_data.get("no_pengajuan")
                    or existing_draft.form_data.get("nomor_pengajuan")
                    or ""
                ).strip()
                if existing_cl and not any(x in existing_cl.upper() for x in ["OTOMATIS", "AUTO-", "____", "{"]):
                    if existing_draft.status != "draft":
                        return JsonResponse({
                            "success": True,
                            "sequence": None,
                            "sequence_str": "",
                            "nomor_spk": existing_cl,
                            "cabang": cabang,
                            "address_number": addr_clean,
                            "perusahaan": perusahaan,
                            "year": year,
                            "is_locked_draft": True,
                        })
                    req_cab = str(cabang or "PUSAT").strip().upper().replace(" ", "")
                    saved_cab = str(existing_draft.form_data.get("cabang") or "").strip().upper().replace(" ", "")
                    saved_addr = _re_cl.sub(
                        r"[^A-Za-z0-9_-]",
                        "",
                        str(existing_draft.form_data.get("address_number_jde") or "").strip(),
                    ).upper()
                    cab_ok = f"/{req_cab}/" in existing_cl.upper() and (not saved_cab or saved_cab == req_cab)
                    addr_ok = f"/{addr_clean}/" in existing_cl.upper() and (not saved_addr or saved_addr == addr_clean)
                    if cab_ok and addr_ok:
                        return JsonResponse({
                            "success": True,
                            "sequence": None,
                            "sequence_str": "",
                            "nomor_spk": existing_cl,
                            "cabang": cabang,
                            "address_number": addr_clean,
                            "perusahaan": perusahaan,
                            "year": year,
                            "is_locked_draft": True,
                        })

        next_seq = get_next_spk_sequence(
            cabang=cabang,
            brand=None,
            perusahaan=perusahaan,
            year=year,
            form_slug=form_def.slug,
            exclude_submission_id=exclude_id,
            company_profile=comp_prof,
        )
        nomor_cl = format_official_cl_number(
            nomor=next_seq,
            cabang=cabang,
            address_number=addr_clean,
            date_val=timezone.now().date(),
            company_profile=comp_prof,
            perusahaan=perusahaan,
        )
        return JsonResponse({
            "success": True,
            "sequence": next_seq,
            "sequence_str": f"{next_seq:03d}",
            "nomor_spk": nomor_cl,
            "cabang": cabang,
            "address_number": addr_clean,
            "perusahaan": perusahaan,
            "year": year,
        })

    brand = request.GET.get("brand") or ""

    comp_prof = resolve_company_profile(
        form_data={"cabang": cabang, "brand": brand, "perusahaan": perusahaan},
        user=request.user,
    )
    if not perusahaan or str(perusahaan).strip() in ("", "-- Select --", "—"):
        perusahaan = user_company or comp_prof.get("display_name", "PT Anugrah Cemerlang Abadi")

    doc_prefix = "SK"

    if exclude_id:
        existing_draft = FormSubmission.objects.filter(id=exclude_id, form_definition=form_def).first()
        if existing_draft and existing_draft.form_data:
            existing_spk = str(
                existing_draft.form_data.get("nomor_spk")
                or existing_draft.form_data.get("no_pengajuan")
                or ""
            ).strip()
            if existing_spk and not any(x in existing_spk.upper() for x in ["OTOMATIS", "AUTO-", "____", "{"]):
                if existing_draft.status != "draft":
                    return JsonResponse({
                        "success": True,
                        "sequence": None,
                        "sequence_str": "",
                        "nomor_spk": existing_spk,
                        "cabang": cabang,
                        "brand": brand,
                        "perusahaan": perusahaan,
                        "year": year,
                        "is_locked_draft": True,
                    })
                if "No." in existing_spk or f"/{doc_prefix}-" not in existing_spk:
                    import re
                    m_spk = re.search(r"(\d+)", existing_spk)
                    seq_num = int(m_spk.group(1)) if m_spk else 1
                    existing_spk = format_official_spk_number(
                        nomor=seq_num,
                        brand=brand,
                        cabang=cabang,
                        date_val=existing_draft.created_at or timezone.now().date(),
                        company_profile=comp_prof,
                        perusahaan=perusahaan,
                        doc_prefix=doc_prefix,
                    )

                req_cab = str(cabang or "PUSAT").strip().upper().replace(" ", "")
                saved_cab = str(existing_draft.form_data.get("cabang") or "").strip().upper().replace(" ", "")
                pt_code = comp_prof.get("short_code", "RAS") if isinstance(comp_prof, dict) else "RAS"
                cab_ok = f"/{req_cab}/" in existing_spk.upper() and (not saved_cab or saved_cab == req_cab)
                pt_ok = f"/{doc_prefix}-{pt_code}/" in existing_spk.upper()

                if cab_ok and pt_ok:
                    return JsonResponse({
                        "success": True,
                        "sequence": None,
                        "sequence_str": "",
                        "nomor_spk": existing_spk,
                        "cabang": cabang,
                        "brand": brand,
                        "perusahaan": perusahaan,
                        "year": year,
                        "is_locked_draft": True,
                    })

    next_seq = get_next_spk_sequence(
        cabang=cabang,
        brand=None,
        perusahaan=perusahaan,
        year=year,
        form_slug=form_def.slug,
        exclude_submission_id=exclude_id,
        company_profile=comp_prof,
    )
    nomor_spk = format_official_spk_number(
        nomor=next_seq,
        brand=brand,
        cabang=cabang,
        date_val=timezone.now().date(),
        company_profile=comp_prof,
        perusahaan=perusahaan,
        doc_prefix=doc_prefix,
    )
    return JsonResponse({
        "success": True,
        "sequence": next_seq,
        "sequence_str": f"{next_seq:03d}",
        "nomor_spk": nomor_spk,
        "cabang": cabang,
        "brand": brand,
        "perusahaan": perusahaan,
        "year": year,
    })


@login_required
@xframe_options_sameorigin
def submission_pdf(request, submission_id, filename=None):
    """Generate and serve a PDF of a form submission.

    Respects the ``pdf_generation`` setting on the form definition:
      - ``none``          – PDF download is disabled; returns 403.
      - ``anytime``       – PDF is available as soon as the form is submitted.
      - ``post_approval`` – PDF is only available once the submission is approved.
    """
    import io
    from django.http import FileResponse

    submission = get_object_or_404(FormSubmission, id=submission_id)
    form_def = submission.form_definition

    # --- permission check (same as submission_detail) ---
    is_reviewer = request.user.groups.filter(
        id__in=form_def.reviewer_groups.all()
    ).exists()
    can_view = (
        submission.submitter == request.user
        or request.user.is_superuser
        or user_can_approve(request.user, submission)
        or request.user.groups.filter(id__in=form_def.admin_groups.all()).exists()
        or is_reviewer
    )
    if not can_view:
        return HttpResponseForbidden(
            "You don't have permission to view this submission."
        )

    if not _is_global_admin_user(request.user):
        user_branch = _get_user_profile_branch(request.user)
        user_group_names = list(request.user.groups.values_list("name", flat=True))
        has_national_role = any(not _is_branch_scoped_role_name(gn) for gn in user_group_names)
        if user_branch and not has_national_role:
            from .services.branch_resolver import branch_matches, resolve_submission_branch
            if not branch_matches(resolve_submission_branch(submission), user_branch):
                return HttpResponseForbidden(
                    "Anda tidak memiliki akses untuk melihat pengajuan dari cabang lain."
                )

    # --- pdf_generation setting check ---
    pdf_setting = form_def.pdf_generation
    if pdf_setting == "none":
        return HttpResponseForbidden("PDF generation is not enabled for this form.")

    if pdf_setting == "post_approval" and submission.status != "approved":
        # Approvers, admins, reviewers, and superusers may download pending
        # submissions. Only the submitter themselves must wait until approved.
        is_elevated = (
            request.user.is_superuser
            or user_can_approve(request.user, submission)
            or request.user.groups.filter(id__in=form_def.admin_groups.all()).exists()
            or is_reviewer
            or form_def.slug == "permohonan-kontrak"
        )
        if not is_elevated:
            return HttpResponseForbidden(
                "PDF is only available after the submission has been approved."
            )

    # --- privacy: mirror hide_approval_history logic from submission_detail ---
    workflow = getattr(form_def, "workflow", None)
    is_submitter_only = (
        submission.submitter_id is not None
        and submission.submitter_id == request.user.pk
        and not request.user.is_superuser
        and not user_can_approve(request.user, submission)
        and not request.user.groups.filter(id__in=form_def.admin_groups.all()).exists()
        and not is_reviewer
    )
    hide_approval_history = bool(
        workflow and workflow.hide_approval_history and is_submitter_only
    )

    # Determine dynamic filename with guaranteed official SPK naming & .pdf extension
    if form_def.slug == "permohonan-kontrak":
        effective_filename = _resolve_spk_pdf_filename(submission)
    elif form_def.slug == "pengajuan-biaya":
        import re
        no_peng = (submission.form_data or {}).get("nomor_pengajuan") or f"Sub-{submission.id}"
        clean_no = re.sub(r'[/\\?%*:|"<>\s]+', '-', str(no_peng)).strip('-')
        effective_filename = f"Pengajuan-Biaya-{clean_no}.pdf"
    elif filename:
        effective_filename = filename
    else:
        effective_filename = f"submission_{submission_id}.pdf"
    if not effective_filename.lower().endswith(".pdf"):
        effective_filename += ".pdf"

    is_download = request.GET.get("download") in ["1", "true", "True", True]
    is_preview = (
        request.GET.get("preview") in ["1", "true", "True", True]
        or request.GET.get("inline") in ["1", "true", "True", True]
    )
    is_sync = request.GET.get("sync") in ["1", "true", "True", True] or request.GET.get("refresh") in ["1", "true", "True", True]
    as_attachment = is_download and not is_preview

    if is_sync and hasattr(submission, "stamped_document") and not _is_manual_contract_flow(submission):
        try:
            from .services.ematerai import EMeteraiService
            EMeteraiService.stamp_submission(submission=submission, force_retry=True, user=request.user)
            submission.refresh_from_db()
        except Exception as sync_exc:
            logger.warning("Failed to auto-sync stamped document for sub #%s: %s", submission_id, sync_exc)

    # --- check if submission already has an official e-Meterai stamped PDF ---
    if hasattr(submission, "stamped_document"):
        stamped_doc = submission.stamped_document
        if (
            stamped_doc.status == "stamped"
            and stamped_doc.stamped_file
            and stamped_doc.stamped_file.name
        ):
            try:
                if stamped_doc.stamped_file.storage.exists(stamped_doc.stamped_file.name):
                    content = stamped_doc.stamped_file.read()
                    f_name = stamped_doc.file_name or _resolve_spk_pdf_filename(submission, suffix="stamped")
                    if not f_name.lower().endswith(".pdf"):
                        f_name += ".pdf"
                    response = FileResponse(
                        io.BytesIO(content),
                        as_attachment=as_attachment,
                        filename=f_name,
                        content_type="application/pdf",
                    )
                    response["Access-Control-Expose-Headers"] = "Content-Disposition"
                    return response
            except Exception as e:
                logger.warning("Error serving stamped file for sub #%s: %s", submission_id, e)

    # --- Untuk form permohonan-kontrak: prioritaskan ReportLab generator dari EMeteraiService ---
    # Memastikan dokumen cetak/unduhan 100% konsisten (pixel-perfect) dengan e-Meterai dan live preview
    if form_def.slug == "permohonan-kontrak":
        try:
            from .services.ematerai import EMeteraiService
            pdf_bytes, page_count = EMeteraiService.generate_spk_pdf_bytes(
                submission, show_emeterai_placeholder=False
            )
            if pdf_bytes and pdf_bytes.startswith(b"%PDF"):
                response = FileResponse(
                    io.BytesIO(pdf_bytes),
                    as_attachment=as_attachment,
                    filename=effective_filename,
                    content_type="application/pdf",
                )
                response["Access-Control-Expose-Headers"] = "Content-Disposition, X-Page-Count"
                response["X-Page-Count"] = str(page_count)
                return response
        except Exception as rl_err:
            logger.warning(
                "ReportLab PDF generation failed for SPK submission #%s: %s. Falling back to template HTML.",
                submission_id,
                rl_err,
            )

    # --- check for custom document template ---
    from .models import DocumentTemplate

    template_id = request.GET.get("template")
    custom_template = None
    if template_id:
        custom_template = DocumentTemplate.objects.filter(
            id=template_id, form_definition=form_def, is_active=True
        ).first()
    if not custom_template:
        if form_def.slug == "permohonan-kontrak":
            from .company_profiles import resolve_spk_document_template
            custom_template = resolve_spk_document_template(form_def, submission=submission)
        else:
            custom_template = DocumentTemplate.objects.filter(
                form_definition=form_def, is_default=True, is_active=True
            ).first()

    if custom_template:
        # --- custom document template path ---
        html_string = custom_template.render(submission)
        if form_def.slug != "permohonan-kontrak" and not filename:
            template_name = custom_template.name.replace(" ", "_").lower()
            effective_filename = f"{template_name}_{submission_id}.pdf"
    elif form_def.slug == "pengajuan-biaya":
        import json
        form_data = submission.form_data or {}
        raw_items = form_data.get("items_data", "[]")
        items_list = []
        if isinstance(raw_items, str):
            try:
                items_list = json.loads(raw_items)
            except Exception:
                items_list = []
        elif isinstance(raw_items, list):
            items_list = raw_items

        norm_items = []
        for it in items_list:
            if isinstance(it, dict):
                norm_items.append({
                    "tipe": it.get("tipe") or "Barang",
                    "kategori": it.get("kategori") or form_data.get("kategori_barang") or "-",
                    "pic": it.get("pic") or form_data.get("pic") or "-",
                    "nama": it.get("nama") or it.get("Nama Item") or it.get("deskripsi") or "Item Kebutuhan",
                    "tujuan": it.get("tujuan") or it.get("Tujuan") or "Kebutuhan operasional kantor",
                    "qty": it.get("qty") or it.get("Qty") or 1,
                    "satuan": it.get("satuan") or it.get("Satuan") or "PCS",
                    "harga": it.get("harga") or it.get("Harga Satuan") or 0,
                    "subtotal": it.get("subtotal") or it.get("Subtotal") or 0,
                })

        from django.template.loader import render_to_string

        html_string = render_to_string(
            "django_forms_workflows/pengajuan_biaya_pdf.html",
            {
                "submission": submission,
                "form_def": form_def,
                "form_data": form_data,
                "items_list": norm_items,
                "request": request,
            },
        )
    else:
        # --- default built-in PDF layout ---
        pdf_rows = _build_pdf_rows(
            submission, hide_approval_history=hide_approval_history
        )
        approval_step_sections = (
            _build_approval_step_sections(submission)
            if not hide_approval_history
            else []
        )

        from django.template.loader import render_to_string

        html_string = render_to_string(
            "django_forms_workflows/submission_pdf.html",
            {
                "submission": submission,
                "form_def": form_def,
                "pdf_rows": pdf_rows,
                "approval_step_sections": approval_step_sections,
                "hide_approval_history": hide_approval_history,
                "resolved_attachments": _resolve_attachments(submission.attachments),
                "request": request,
            },
        )

    # --- convert HTML to PDF using WeasyPrint (with graceful ReportLab fallback) ---
    try:
        from weasyprint import HTML

        base_url = request.build_absolute_uri("/")
        pdf_bytes = HTML(string=html_string, base_url=base_url).write_pdf()

        response = FileResponse(
            io.BytesIO(pdf_bytes),
            as_attachment=as_attachment,
            filename=effective_filename,
            content_type="application/pdf",
        )
        response["Access-Control-Expose-Headers"] = "Content-Disposition"
        return response
    except Exception as exc:
        logger.warning(
            "WeasyPrint unavailable or failed on current system for submission %s: %s. Attempting fallback.",
            submission_id,
            exc,
        )
        try:
            from .services.ematerai import EMeteraiService
            pdf_bytes, _ = EMeteraiService.generate_spk_pdf_bytes(
                submission, show_emeterai_placeholder=False
            )
            if pdf_bytes and pdf_bytes.startswith(b"%PDF"):
                response = FileResponse(
                    io.BytesIO(pdf_bytes),
                    as_attachment=as_attachment,
                    filename=effective_filename,
                    content_type="application/pdf",
                )
                response["Access-Control-Expose-Headers"] = "Content-Disposition"
                return response
        except Exception as rl_exc:
            logger.warning(
                "ReportLab PDF generation failed for submission %s: %s",
                submission_id,
                rl_exc,
            )

        doc_title = (
            custom_template.name
            if custom_template
            else f"Submission #{submission.id} – {form_def.name}"
        )
        fallback_html = _render_print_preview_fallback(
            html_string, title=doc_title, submission_id=submission.id, download_filename=effective_filename
        )
        return HttpResponse(fallback_html, content_type="text/html; charset=utf-8")



def _render_print_preview_fallback(html_string, title="Cetak Dokumen", submission_id=None, download_filename=None):
    """Render a clean, professional print-preview HTML page when WeasyPrint is unavailable.

    Provides an interactive floating top action bar with 'Cetak / Unduh PDF'
    and 'Kembali' buttons that automatically disappears during printing (@media print).
    """
    sub_text = f" (Submission #{submission_id})" if submission_id else ""
    dl_name = download_filename or (f"SPK_Submission_{submission_id}.pdf" if submission_id else "document.pdf")
    toolbar_html = f"""
    <div class="no-print d-print-none print-preview-bar" style="position: sticky; top: 0; left: 0; right: 0; z-index: 99999; background: #0f172a; color: #f8fafc; padding: 12px 24px; box-shadow: 0 4px 14px rgba(0,0,0,0.2); display: flex; justify-content: space-between; align-items: center; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;">
        <div style="display: flex; align-items: center; gap: 12px;">
            <span style="background: #0284c7; color: #ffffff; font-size: 11px; font-weight: 700; padding: 4px 8px; border-radius: 4px; text-transform: uppercase; letter-spacing: 0.5px;">Print Preview</span>
            <span style="font-weight: 600; font-size: 14px; color: #f8fafc;">{title}{sub_text}</span>
            <span style="font-size: 12px; color: #94a3b8;">· Gunakan menu cetak browser untuk menyimpan PDF</span>
        </div>
        <div style="display: flex; gap: 10px; align-items: center;">
            <button type="button" onclick="window.history.back()" style="background: #334155; color: #f8fafc; border: 1px solid #475569; padding: 7px 14px; border-radius: 6px; font-size: 13px; font-weight: 500; cursor: pointer; transition: all 0.15s;">
                ← Kembali
            </button>
            <button type="button" onclick="window.print()" style="background: #334155; color: #f8fafc; border: 1px solid #475569; padding: 7px 14px; border-radius: 6px; font-size: 13px; font-weight: 500; cursor: pointer; transition: all 0.15s;">
                🖨️ Cetak
            </button>
            <a href="?download=1" download="{dl_name}" style="background: #0284c7; color: #ffffff; text-decoration: none; border: none; padding: 7px 18px; border-radius: 6px; font-size: 13px; font-weight: 600; cursor: pointer; box-shadow: 0 2px 6px rgba(2,132,199,0.4); display: inline-flex; align-items: center; gap: 6px; transition: all 0.15s;">
                ⬇️ Unduh PDF
            </a>
        </div>
    </div>
    <style>
        @media print {{
            .no-print, .d-print-none, .print-preview-bar {{
                display: none !important;
            }}
            body {{
                margin: 0 !important;
                padding: 0 !important;
                background: #ffffff !important;
                -webkit-print-color-adjust: exact !important;
                print-color-adjust: exact !important;
            }}
            @page {{
                margin: 12mm 15mm !important;
                size: auto;
            }}
            .spk-paper-preview {{
                box-shadow: none !important;
                border: none !important;
                margin: 0 !important;
                padding: 0 !important;
                max-width: 100% !important;
            }}
        }}
        @media screen {{
            body {{
                background-color: #f1f5f9;
                margin: 0;
                padding: 0;
            }}
            .spk-paper-preview {{
                max-width: 860px !important;
                margin: 28px auto !important;
                background: #ffffff !important;
                padding: 48px !important;
                border-radius: 8px !important;
                box-shadow: 0 4px 20px rgba(0,0,0,0.08) !important;
            }}
        }}
    </style>
    """

    import re
    if re.search(r'<body[^>]*>', html_string, re.IGNORECASE):
        return re.sub(r'(<body[^>]*>)', r'\1' + toolbar_html, html_string, count=1, flags=re.IGNORECASE)
    else:
        return f"""<!DOCTYPE html>
<html lang="id">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{title}</title>
</head>
<body>
    {toolbar_html}
    <div style="padding: 20px 0;">
        {html_string}
    </div>
</body>
</html>"""


# Helper functions

# Field types where free-text search makes no sense (binary / structural)
_NONSEARCHABLE_FIELD_TYPES = frozenset(
    {"section", "file", "multifile", "hidden", "checkbox", "signature"}
)


def _form_data_search_q(form_slug, search, field_prefix="form_data"):
    """Return a Q() that icontains-searches every text-like key in form_data.

    Only meaningful when a specific form is already selected (``form_slug`` is
    set), so the queryset is scoped to one form_definition and the row count is
    small.  The GIN index on form_data covers @> containment; for icontains the
    index reduces the pages PostgreSQL must scan when extracting individual keys
    via ->>.

    ``field_prefix`` controls the ORM traversal path:

    * ``"form_data"``             – direct FormSubmission querysets
    * ``"submission__form_data"`` – ApprovalTask querysets (inbox view)
    """
    if not form_slug or not search:
        return models.Q()
    try:
        fd = FormDefinition.objects.get(slug=form_slug)
    except FormDefinition.DoesNotExist:
        return models.Q()
    field_names = (
        FormField.objects.filter(form_definition=fd)
        .exclude(field_type__in=_NONSEARCHABLE_FIELD_TYPES)
        .values_list("field_name", flat=True)
    )
    q = models.Q()
    for fn in field_names:
        q |= models.Q(**{f"{field_prefix}__{fn}__icontains": search})
    return q


_SEARCH_FORM_DATA_KEYS = (
    "nomor_spk",
    "no_surat",
    "brand",
    "kota",
    "cabang",
    "area",
    "perusahaan",
    "nama_toko",
    "nama_dealer",
    "nama_pemilik",
    "kode_customer_jde",
    "jenis_pengajuan",
    "jenis_kontrak",
    "jenis_hold",
    "kategori_barang",
    "jenis_so",
    "nomor_pengajuan",
    "no_pengajuan",
    "nomor_so",
    "nama_customer",
    "nama_kegiatan",
)


def _get_submission_doc_number_label(sub) -> str:
    """Return official document number (nomor_spk / no_pengajuan / etc.) or fallback form name."""
    fd = getattr(sub, "form_data", None) or {}
    doc_no = str(
        fd.get("nomor_spk")
        or fd.get("no_pengajuan")
        or fd.get("nomor_pengajuan")
        or fd.get("nomor_dokumen")
        or fd.get("ticket_no")
        or ""
    ).strip()
    if doc_no:
        return doc_no
    fdef = getattr(sub, "form_definition", None)
    return getattr(fdef, "name", None) or f"#{sub.id}"


def _resolve_search_user_and_group_ids(search: str) -> tuple[list[int], list[int]]:
    """Pre-resolve matching User IDs (including Concat full name) and Group IDs
    whose own group name matches the search keyword (without expanding user
    memberships into unrelated stage groups)."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django.db.models import Value
    from django.db.models.functions import Concat

    user_model = get_user_model()
    matching_user_ids = list(
        user_model.objects.annotate(
            full_name=Concat("first_name", Value(" "), "last_name")
        )
        .filter(
            models.Q(username__icontains=search)
            | models.Q(first_name__icontains=search)
            | models.Q(last_name__icontains=search)
            | models.Q(full_name__icontains=search)
        )
        .values_list("id", flat=True)
    )
    matching_group_ids = list(
        Group.objects.filter(name__icontains=search)
        .values_list("id", flat=True)
        .distinct()
    )
    return matching_user_ids, matching_group_ids


def _build_form_data_keys_q(search: str, field_prefix: str = "form_data") -> models.Q:
    """Build Q across displayed SPK/toko/pengajuan & metadata JSON keys (no raw JSON dump)."""
    q = models.Q()
    for key in _SEARCH_FORM_DATA_KEYS:
        q |= models.Q(**{f"{field_prefix}__{key}__icontains": search})
    return q


def _build_stage_keyword_q(
    search: str, task_prefix: str = "", submission_prefix: str = "", form_slug: str = ""
) -> models.Q:
    """Map display status/stage/contract-type labels to targeted ORM filters."""
    s_low = search.strip().lower()
    q = models.Q()
    stage_order_field = f"{task_prefix}workflow_stage__order"
    status_field = f"{submission_prefix}status"
    form_slug_field = f"{submission_prefix}form_definition__slug"

    def _stage_q(order_val: int, slug_filter: str = "") -> models.Q:
        cond = models.Q(**{stage_order_field: order_val})
        if task_prefix:
            cond &= models.Q(**{f"{task_prefix}status": "pending"})
        if slug_filter:
            cond &= models.Q(**{form_slug_field: slug_filter})
        elif form_slug:
            cond &= models.Q(**{form_slug_field: form_slug})
        return cond

    if "asm" in s_low:
        q |= _stage_q(1, "permohonan-kontrak") | _stage_q(2, "release-credit-limit")
    if "sales support" in s_low or "support" in s_low:
        q |= _stage_q(2, "permohonan-kontrak")
    if "rsom" in s_low:
        q |= _stage_q(3, "permohonan-kontrak")
    if any(kw in s_low for kw in ("ttd", "mitra", "toko")):
        q |= _stage_q(4, "permohonan-kontrak") & ~(
            models.Q(**{f"{submission_prefix}signing_tokens__status": "signed"})
            | models.Q(**{f"{submission_prefix}form_data__ttd_toko_image__isnull": False})
        )
    if "direksi" in s_low:
        q |= _stage_q(4, "permohonan-kontrak") & (
            models.Q(**{f"{submission_prefix}signing_tokens__status": "signed"})
            | models.Q(**{f"{submission_prefix}form_data__ttd_toko_image__isnull": False})
        )
    if "perpanjangan" in s_low:
        q |= (
            models.Q(**{f"{submission_prefix}form_data__info_kontrak_lama__icontains": "perpanjangan"})
            | models.Q(**{f"{submission_prefix}form_data__chk_lampiran_spk_lalu": True})
            | models.Q(**{f"{submission_prefix}form_data__chk_lampiran_spk_lalu": "on"})
        )
    if "disetujui" in s_low or "approved" in s_low:
        q |= models.Q(**{status_field: "approved"})
    if "ditolak" in s_low or "rejected" in s_low:
        q |= models.Q(**{status_field: "rejected"})
    if "revisi" in s_low:
        q |= models.Q(**{status_field: "needs_revision"})
    if "draft" in s_low:
        q |= models.Q(**{status_field: "draft"})
    return q


def _extract_prefixed_submission_id(search: str) -> int | None:
    """Extract numeric ID from fallback codes like 'SPK-0228', 'PB-0012', or 'RCL-0359'."""
    s = search.strip()
    if s.isdigit():
        return int(s)
    m = re.fullmatch(r"(?:spk|pb|rcl)-0*(\d+)", s, re.IGNORECASE)
    return int(m.group(1)) if m else None


def _build_submission_search_q(
    search: str, form_slug: str = "", active_pic_only: bool = False
) -> models.Q:
    """Build targeted search Q for FormSubmission querysets (hub & history)."""
    matching_user_ids, matching_group_ids = _resolve_search_user_and_group_ids(search)
    if active_pic_only:
        q = (
            models.Q(
                approval_tasks__status="pending",
                approval_tasks__step_name__icontains=search,
            )
            | models.Q(
                approval_tasks__status="pending",
                approval_tasks__workflow_stage__name__icontains=search,
            )
            | _build_form_data_keys_q(search, field_prefix="form_data")
            | _build_stage_keyword_q(
                search,
                task_prefix="approval_tasks__",
                submission_prefix="",
                form_slug=form_slug,
            )
        )
    else:
        q = (
            models.Q(form_definition__name__icontains=search)
            | models.Q(status__icontains=search)
            | models.Q(approval_tasks__step_name__icontains=search)
            | models.Q(approval_tasks__workflow_stage__name__icontains=search)
            | _build_form_data_keys_q(search, field_prefix="form_data")
            | _build_stage_keyword_q(
                search,
                task_prefix="approval_tasks__",
                submission_prefix="",
                form_slug=form_slug,
            )
        )
    sub_id_match = _extract_prefixed_submission_id(search)
    if sub_id_match is not None:
        q |= models.Q(id=sub_id_match)
    if matching_user_ids:
        if active_pic_only:
            q |= (
                models.Q(submitter_id__in=matching_user_ids)
                | models.Q(
                    status__in=["pending_approval", "submitted"],
                    approval_tasks__status="pending",
                    approval_tasks__assigned_to_id__in=matching_user_ids,
                )
                | models.Q(
                    status="needs_revision",
                    approval_tasks__status__in=["needs_revision", "rejected", "returned"],
                    approval_tasks__completed_by_id__in=matching_user_ids,
                )
            )
        else:
            q |= (
                models.Q(submitter_id__in=matching_user_ids)
                | models.Q(approval_tasks__assigned_to_id__in=matching_user_ids)
                | models.Q(approval_tasks__completed_by_id__in=matching_user_ids)
            )
    if matching_group_ids:
        if active_pic_only:
            q |= models.Q(
                status__in=["pending_approval", "submitted"],
                approval_tasks__status="pending",
                approval_tasks__assigned_to__isnull=True,
                approval_tasks__assigned_group_id__in=matching_group_ids,
            )
        else:
            q |= models.Q(approval_tasks__assigned_group_id__in=matching_group_ids)
    if form_slug and not active_pic_only:
        q |= _form_data_search_q(form_slug, search, field_prefix="form_data")
    return q


def _build_task_search_q(search: str, form_slug: str = "") -> models.Q:
    """Build targeted search Q for ApprovalTask querysets (pending inbox)."""
    matching_user_ids, matching_group_ids = _resolve_search_user_and_group_ids(search)
    q = (
        models.Q(submission__form_definition__name__icontains=search)
        | models.Q(step_name__icontains=search)
        | models.Q(workflow_stage__name__icontains=search)
        | _build_form_data_keys_q(search, field_prefix="submission__form_data")
        | _build_stage_keyword_q(
            search,
            task_prefix="",
            submission_prefix="submission__",
            form_slug=form_slug,
        )
    )
    sub_id_match = _extract_prefixed_submission_id(search)
    if sub_id_match is not None:
        q |= models.Q(submission__id=sub_id_match)
    if matching_user_ids:
        q |= (
            models.Q(submission__submitter_id__in=matching_user_ids)
            | models.Q(assigned_to_id__in=matching_user_ids)
            | models.Q(completed_by_id__in=matching_user_ids)
        )
    if matching_group_ids:
        q |= models.Q(assigned_group_id__in=matching_group_ids)
    if form_slug:
        q |= _form_data_search_q(
            form_slug, search, field_prefix="submission__form_data"
        )
    return q


def _serialize_single_file(file_obj, key, submission_id):
    """Serialize a single file upload to a storable dict."""
    file_path = save_uploaded_file(file_obj, key, submission_id)
    if file_path:
        return {
            "filename": file_obj.name,
            "path": file_path,
            "size": file_obj.size if hasattr(file_obj, "size") else 0,
            "content_type": (
                file_obj.content_type
                if hasattr(file_obj, "content_type")
                else "application/octet-stream"
            ),
        }
    # Fallback if save fails — still return a dict so the template can
    # display the filename (even without a downloadable URL).
    return {
        "filename": file_obj.name,
        "path": None,
        "size": file_obj.size if hasattr(file_obj, "size") else 0,
        "content_type": (
            file_obj.content_type
            if hasattr(file_obj, "content_type")
            else "application/octet-stream"
        ),
        "upload_failed": True,
    }


def _parse_spreadsheet(file_obj):
    """Parse a CSV or Excel upload into a list of row dicts.

    Returns a dict with keys ``headers`` (list) and ``rows`` (list of dicts).
    Falls back gracefully if openpyxl is not installed.
    """
    import csv
    import io

    name = getattr(file_obj, "name", "")
    file_obj.seek(0)

    if name.lower().endswith(".csv"):
        text = file_obj.read().decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(text))
        headers = reader.fieldnames or []
        rows = [dict(row) for row in reader]
        return {"headers": list(headers), "rows": rows}

    # Excel: .xlsx or .xls
    try:
        import openpyxl

        wb = openpyxl.load_workbook(
            io.BytesIO(file_obj.read()), read_only=True, data_only=True
        )
        ws = wb.active
        row_iter = iter(ws.rows)
        header_row = next(row_iter, None)
        if header_row is None:
            return {"headers": [], "rows": []}
        headers = [str(c.value or "") for c in header_row]
        rows = []
        for row in row_iter:
            rows.append(
                {
                    headers[i]: (str(c.value) if c.value is not None else "")
                    for i, c in enumerate(row)
                }
            )
        wb.close()
        return {"headers": headers, "rows": rows}
    except ImportError:
        logger.warning("openpyxl not installed; cannot parse Excel upload for field.")
        return {"headers": [], "rows": [], "error": "openpyxl not installed"}


def _save_draft_files(files, draft_obj, form_def):
    """Persist uploaded files from *request.FILES* into the draft's form_data.

    Called during the draft-save path so that file uploads are not lost when a
    user clicks "Save Draft" instead of "Submit".
    """
    file_field_names = set(
        form_def.fields.filter(
            field_type__in=("file", "multifile", "spreadsheet")
        ).values_list("field_name", flat=True)
    )
    for field_name in files:
        if field_name not in file_field_names:
            continue
        file_list = files.getlist(field_name)
        if len(file_list) > 1:
            # multifile
            draft_obj.form_data[field_name] = [
                _serialize_single_file(f, f"{field_name}_{i}", draft_obj.pk)
                for i, f in enumerate(file_list)
            ]
        else:
            draft_obj.form_data[field_name] = _serialize_single_file(
                file_list[0], field_name, draft_obj.pk
            )
    draft_obj.save()


def _stash_uploaded_files(files, form_def):
    """Save uploaded files to storage eagerly (before validation).

    Returns a dict of ``{field_name: file_info_dict}`` for every file field
    found in *files*.  The caller should merge this into the form's
    ``initial_data`` on a validation-failure re-render so that the template
    can display the already-uploaded filename and the file field can be made
    optional.
    """
    file_field_names = set(
        form_def.fields.filter(
            field_type__in=("file", "multifile", "spreadsheet")
        ).values_list("field_name", flat=True)
    )
    stashed = {}
    for field_name in files:
        if field_name not in file_field_names:
            continue
        file_list = files.getlist(field_name)
        if len(file_list) > 1:
            stashed[field_name] = [
                _serialize_single_file(f, f"{field_name}_{i}", "pending")
                for i, f in enumerate(file_list)
            ]
        else:
            stashed[field_name] = _serialize_single_file(
                file_list[0], field_name, "pending"
            )
    return stashed


def serialize_form_data(data, submission_id=None, existing_file_data=None):
    """
    Convert form data to JSON-serializable format.

    For file uploads, saves the file to storage and stores the filename,
    storage path, size, and content-type.  The URL is intentionally NOT
    stored here — presigned S3/Spaces URLs expire and must be generated
    on-demand at render time via ``_resolve_form_data_urls()``.

    Multi-file fields (``multifile`` type) are stored as a JSON list of
    the same per-file dict format used for single file uploads.

    Spreadsheet fields (``spreadsheet`` type) are parsed and stored as a
    dict with ``headers`` and ``rows`` keys.

    If *existing_file_data* is supplied (a dict of ``{field_name: file_info}``),
    any file field whose cleaned value is empty will carry forward the
    previously-uploaded file metadata instead of storing ``None``.
    """
    existing_file_data = existing_file_data or {}
    serialized = {}
    for key, value in data.items():
        if key == "_stashed_files":
            continue
        if isinstance(value, date | datetime | time):
            serialized[key] = value.isoformat()
        elif isinstance(value, Decimal):
            serialized[key] = str(value)
        elif isinstance(value, list) and value and hasattr(value[0], "read"):
            # Multi-file upload: list of file objects
            serialized[key] = [
                _serialize_single_file(f, f"{key}_{i}", submission_id)
                for i, f in enumerate(value)
            ]
        elif hasattr(value, "read"):
            name = getattr(value, "name", "")
            if name.lower().endswith((".csv", ".xlsx", ".xls")):
                serialized[key] = _parse_spreadsheet(value)
            else:
                serialized[key] = _serialize_single_file(value, key, submission_id)
        elif not value and key in existing_file_data:
            # No new file uploaded — carry forward the previously-stored file.
            serialized[key] = existing_file_data[key]
        else:
            serialized[key] = value
    return serialized


def _re_evaluate_calculated_fields(form_data: dict, form_def) -> dict:
    """Re-evaluate all ``calculated`` fields using the server-side formula.

    This runs after ``serialize_form_data`` so all sibling field values are
    already present in *form_data*, giving the formula evaluator a complete
    picture even when the client-side JS was not able to compute it.
    """
    from .forms import _evaluate_formula

    for field_def in form_def.fields.filter(field_type="calculated"):
        if field_def.formula:
            form_data[field_def.field_name] = _evaluate_formula(
                field_def.formula, form_data
            )
    return form_data


def save_uploaded_file(file_obj, field_name, submission_id=None):
    """
    Save an uploaded file to storage.

    Returns the storage path or None if save fails.
    """
    try:
        # Generate a unique path for the file
        timestamp = timezone.now().strftime("%Y%m%d_%H%M%S")
        sub_id = submission_id or "temp"

        # Sanitize filename
        original_name = file_obj.name
        # Remove any path components from the filename
        safe_name = original_name.replace("/", "_").replace("\\", "_")

        # Build storage path: uploads/<submission_id>/<timestamp>_<filename>
        storage_path = f"uploads/{sub_id}/{field_name}_{timestamp}_{safe_name}"

        # Save to storage (will use S3/Spaces if configured via STORAGES)
        saved_path = default_storage.save(storage_path, file_obj)

        logger.info(f"Saved uploaded file to: {saved_path}")
        return saved_path

    except Exception as e:
        logger.error(f"Failed to save uploaded file: {e}", exc_info=True)
        return None


def _resolve_storage_local_path(clean_path: str):
    """Return safe local MEDIA_ROOT file path if it exists on disk, else None."""
    import os
    from django.conf import settings

    if not getattr(settings, "MEDIA_ROOT", None) or not clean_path:
        return None
    media_root = os.path.realpath(settings.MEDIA_ROOT)
    local_path = os.path.realpath(os.path.join(media_root, clean_path))
    if local_path.startswith(media_root + os.sep) and os.path.isfile(local_path):
        return local_path
    return None


def _storage_file_exists(path_str: str) -> bool:
    """Return True if path_str exists in default_storage or local MEDIA_ROOT."""
    import posixpath

    raw_path = str(path_str or "").strip().lstrip("/")
    if not raw_path or ".." in raw_path.split("/"):
        return False
    clean_path = posixpath.normpath(raw_path).lstrip("/")
    if clean_path.startswith(".."):
        return False
    try:
        if default_storage.exists(clean_path):
            return True
    except Exception:
        pass
    return _resolve_storage_local_path(clean_path) is not None


def _build_storage_proxy_url(path_str: str) -> str:
    """Return an authenticated Django proxy URL for a stored media/S3/MinIO path."""
    from urllib.parse import quote

    s = str(path_str or "").strip().lstrip("/")
    if not s:
        return ""
    return f"/forms/files/view/?path={quote(s, safe='/')}"


@login_required
def serve_storage_file(request):
    """Stream an uploaded file from default_storage (MinIO/S3) with local MEDIA_ROOT fallback."""
    import mimetypes
    import posixpath
    from django.http import FileResponse, HttpResponseNotFound

    raw_path = str(request.GET.get("path") or "").strip().lstrip("/")
    if not raw_path or ".." in raw_path.split("/"):
        return HttpResponseNotFound("File tidak ditemukan.")
    clean_path = posixpath.normpath(raw_path).lstrip("/")
    if clean_path.startswith(".."):
        return HttpResponseNotFound("File tidak ditemukan.")

    fh = None
    if default_storage.exists(clean_path):
        fh = default_storage.open(clean_path, "rb")
    else:
        local_path = _resolve_storage_local_path(clean_path)
        if local_path:
            fh = open(local_path, "rb")

    if fh is None:
        if str(request.GET.get("download") or "").strip() == "1":
            return HttpResponseNotFound("File tidak ditemukan.")
        return HttpResponse(
            "<div style='font-family:sans-serif;padding:28px 16px;color:#64748b;text-align:center;font-size:13px;'>File lampiran tidak tersedia di storage.</div>",
            content_type="text/html; charset=utf-8",
        )

    content_type, _ = mimetypes.guess_type(clean_path)
    filename = posixpath.basename(clean_path) or "document"
    as_attachment = str(request.GET.get("download") or "").strip() == "1"
    resp = FileResponse(fh, content_type=content_type or "application/octet-stream")
    disp = "attachment" if as_attachment else "inline"
    resp["Content-Disposition"] = f'{disp}; filename="{filename}"'
    return resp


def get_file_url(file_info):
    """
    Get a URL for accessing an uploaded file.

    Handles both old format (just filename) and new format (dict with path).
    Also handles plain path strings (e.g. from FormSubmission.attachments).
    """
    if isinstance(file_info, dict) and file_info.get("path"):
        p = str(file_info["path"]).strip()
        if p.startswith(("http://", "https://", "/")):
            return p
        return _build_storage_proxy_url(p)
    elif isinstance(file_info, str) and "/" in file_info:
        p = str(file_info).strip()
        if p.startswith(("http://", "https://", "/")):
            return p
        return _build_storage_proxy_url(p)
    return None


def _extract_choice_val_and_label(choice):
    """Safely extract (value, label) from a choice item whether it is a dict, tuple/list, or str."""
    if isinstance(choice, dict):
        val = choice.get("value", choice.get("id", choice.get("key", "")))
        lbl = choice.get("label", choice.get("name", choice.get("text", val)))
        return str(val) if val is not None else "", str(lbl) if lbl is not None else ""
    elif isinstance(choice, (tuple, list)):
        val = choice[0] if len(choice) > 0 else ""
        lbl = choice[1] if len(choice) > 1 else val
        return str(val) if val is not None else "", str(lbl) if lbl is not None else ""
    elif choice is not None:
        val = str(choice).strip()
        return val, val
    return "", ""


def _get_choice_label(field, value):
    """Resolve a stored field value to its human-readable display string.

    Handles:
    * ``currency`` fields – formats the raw Decimal/float as ``$1,234.56``.
    * ``select`` / ``radio`` fields – maps the stored option *value* to its
      human-readable *label* (e.g. ``"200"`` → ``"S26 - Payroll"``).
    * ``multiselect`` / ``checkboxes`` fields – maps each element of the stored
      list to its label.

    Returns the original value unchanged when no transformation applies.
    """
    # --- Currency formatting ---------------------------------------------------
    if field.field_type == "currency":
        if value in (None, ""):
            return value
        try:
            from decimal import Decimal, InvalidOperation

            amt = Decimal(str(value))
            return f"${amt:,.2f}"
        except (InvalidOperation, TypeError, ValueError):
            return value

    # --- Choice-based fields ---------------------------------------------------
    choices = field.choices
    if not choices or not isinstance(choices, list):
        return value

    if field.field_type in ("select", "radio"):
        str_val = str(value) if value is not None else ""
        for choice in choices:
            c_val, c_lbl = _extract_choice_val_and_label(choice)
            if c_val == str_val:
                return c_lbl
        return value

    if field.field_type in ("multiselect", "multiselect_list", "checkboxes"):
        label_map = {}
        for c in choices:
            c_val, c_lbl = _extract_choice_val_and_label(c)
            label_map[c_val] = c_lbl
        if isinstance(value, list):
            return [label_map.get(str(v), v) for v in value]
        return value

    return value


def _display_text_hidden(field, form_data):
    """Return True if a ``display_text`` field is hidden by its conditional rules.

    Mirrors the ``show``/``hide`` evaluation in ``DynamicForm.clean`` so the
    submission detail and PDF views render display text only when the
    front-end JS would have shown it.
    """
    rules = field.conditional_rules
    if not rules:
        return False

    if isinstance(rules, str):
        try:
            rules = json.loads(rules)
        except json.JSONDecodeError:
            return False

    if not rules:
        return False

    from .conditions import evaluate_conditions

    rule_list = rules if isinstance(rules, list) else [rules]
    data = form_data or {}

    for rule in rule_list:
        if not isinstance(rule, dict):
            continue
        action = rule.get("action", "show")
        condition_met = evaluate_conditions(rule, data)
        if action == "show" and not condition_met:
            return True
        if action == "hide" and condition_met:
            return True

    return False


def _build_ordered_form_data(submission, form_data):
    """
    Return form data as an ordered list of row dicts, respecting FormField.order.

    Includes section headers and groups consecutive same-width fields into
    side-by-side rows, mirroring the layout configured by the form designer.

    Each row is a dict with one of the following shapes:

    ``{'type': 'section',  'label': str}``
        A section header.

    ``{'type': 'full',  'fields': [entry]}``
        A single field rendered full width.

    ``{'type': 'pair',  'fields': [entry, entry]}``
        Two half-width fields rendered side-by-side.

    ``{'type': 'triple',  'fields': [entry, entry, entry]}``
        Three third-width fields rendered side-by-side.

    ``{'type': 'quad',  'fields': [entry, entry, entry, entry]}``
        Four quarter-width fields rendered side-by-side.

    Where ``entry`` is ``{'label', 'key', 'value', 'width'}``.

    For choice-based fields the stored raw value is replaced by its
    human-readable label so the detail table shows "S26 - Payroll" instead
    of "200".
    """
    if not form_data:
        return []

    rows: list = []
    pending_half: list = []
    pending_third: list = []
    pending_fourth: list = []
    seen_keys: set = set()
    stage_field_names: set = set()

    def _flush_half():
        if len(pending_half) == 2:
            rows.append({"type": "pair", "fields": list(pending_half)})
        elif len(pending_half) == 1:
            rows.append({"type": "full", "fields": list(pending_half)})
        pending_half.clear()

    def _flush_third():
        while len(pending_third) >= 3:
            rows.append({"type": "triple", "fields": pending_third[:3]})
            del pending_third[:3]
        for entry in pending_third:
            rows.append({"type": "full", "fields": [entry]})
        pending_third.clear()

    def _flush_fourth():
        while len(pending_fourth) >= 4:
            rows.append({"type": "quad", "fields": pending_fourth[:4]})
            del pending_fourth[:4]
        for entry in pending_fourth:
            rows.append({"type": "full", "fields": [entry]})
        pending_fourth.clear()

    for field in submission.form_definition.fields.order_by("order"):
        # Stage-scoped fields (including section headers) belong in their
        # own approval-step sections, not the main form data table.
        if field.workflow_stage_id is not None:
            if field.field_type != "section":
                seen_keys.add(field.field_name)
                stage_field_names.add(field.field_name)
            continue

        if field.field_type == "section":
            _flush_half()
            _flush_third()
            _flush_fourth()
            rows.append({"type": "section", "label": field.field_label})
            continue

        if field.field_type == "display_text":
            seen_keys.add(field.field_name)
            if _display_text_hidden(field, form_data):
                continue
            _flush_half()
            _flush_third()
            _flush_fourth()
            rows.append(
                {
                    "type": "display_text",
                    "label": field.field_label,
                    "value": field.default_value or "",
                }
            )
            continue

        key = field.field_name
        if key not in form_data:
            continue

        seen_keys.add(key)
        entry = {
            "label": field.field_label,
            "key": key,
            "value": _get_choice_label(field, form_data[key]),
            "width": field.width,
            "help_text": field.help_text if field.show_help_text_in_detail else "",
        }

        if field.width == "half":
            _flush_third()
            _flush_fourth()
            pending_half.append(entry)
            if len(pending_half) == 2:
                rows.append({"type": "pair", "fields": list(pending_half)})
                pending_half.clear()
        elif field.width == "third":
            _flush_half()
            _flush_fourth()
            pending_third.append(entry)
            if len(pending_third) == 3:
                rows.append({"type": "triple", "fields": list(pending_third)})
                pending_third.clear()
        elif field.width == "fourth":
            _flush_half()
            _flush_third()
            pending_fourth.append(entry)
            if len(pending_fourth) == 4:
                rows.append({"type": "quad", "fields": list(pending_fourth)})
                pending_fourth.clear()
        else:
            _flush_half()
            _flush_third()
            _flush_fourth()
            rows.append({"type": "full", "fields": [entry]})

    _flush_half()
    _flush_third()
    _flush_fourth()

    # Append any form_data keys not covered by field definitions (legacy
    # entries, etc.) — but NOT stage-scoped fields.
    def _is_stage_field(k):
        if k in stage_field_names:
            return True
        parts = k.rsplit("_", 1)
        return len(parts) == 2 and parts[1].isdigit() and parts[0] in stage_field_names

    for key, value in form_data.items():
        if key not in seen_keys and not _is_stage_field(key):
            rows.append(
                {
                    "type": "full",
                    "fields": [
                        {
                            "label": key.replace("_", " ").title(),
                            "key": key,
                            "value": value,
                            "width": "full",
                        }
                    ],
                }
            )

    return rows


def _build_pdf_rows(submission, hide_approval_history=False):
    """Return form fields grouped into display rows for PDF rendering.

    Unlike :func:`_build_ordered_form_data`, this helper:
    * includes ``section`` fields so section headers appear in the PDF.
    * groups consecutive half-width fields into side-by-side *pair* rows.
    * groups consecutive third-width fields into side-by-side *triple* rows.

    Each row is a dict with one of the following shapes:

    ``{'type': 'section',  'label': str}``
        A section header row spanning the full table width.

    ``{'type': 'full',  'fields': [entry]}``
        A single field rendered across the full row width.

    ``{'type': 'pair',  'fields': [entry, entry]}``
        Two half-width fields rendered side-by-side.

    ``{'type': 'triple',  'fields': [entry, entry, entry]}``
        Three third-width fields rendered side-by-side.

    Where ``entry`` is ``{'label', 'key', 'value', 'width'}``.
    """
    form_data = submission.form_data or {}
    rows = []
    pending_half: list = []
    pending_third: list = []

    def flush_half():
        if len(pending_half) == 2:
            rows.append({"type": "pair", "fields": list(pending_half)})
        elif len(pending_half) == 1:
            rows.append({"type": "full", "fields": list(pending_half)})
        pending_half.clear()

    def flush_third():
        while len(pending_third) >= 3:
            rows.append({"type": "triple", "fields": pending_third[:3]})
            del pending_third[:3]
        # 1 or 2 leftover thirds → fall back to full-width rows
        for fd in pending_third:
            rows.append({"type": "full", "fields": [fd]})
        pending_third.clear()

    seen_keys: set = set()

    # Collect ALL stage-scoped field base names so the fallback loop can
    # also exclude indexed variants (e.g. payment_type_1, payment_type_2)
    # produced by sub-workflow instances.
    stage_field_names: set = set()

    for field in submission.form_definition.fields.order_by("order"):
        # Stage-scoped fields (including section headers) are rendered in
        # their own dedicated approval-step sections — they must NOT appear
        # in the main form data table.  This check MUST come before the
        # section-type check below.
        if field.workflow_stage_id is not None:
            if field.field_type != "section":
                seen_keys.add(field.field_name)
                stage_field_names.add(field.field_name)
            continue

        if field.field_type == "section":
            flush_half()
            flush_third()
            rows.append({"type": "section", "label": field.field_label})
            continue

        if field.field_type == "display_text":
            seen_keys.add(field.field_name)
            if _display_text_hidden(field, form_data):
                continue
            flush_half()
            flush_third()
            rows.append(
                {
                    "type": "display_text",
                    "label": field.field_label,
                    "value": field.default_value or "",
                }
            )
            continue

        key = field.field_name

        if key not in form_data:
            continue

        seen_keys.add(key)
        fd = {
            "label": field.field_label,
            "key": key,
            "value": _get_choice_label(field, form_data[key]),
            "width": field.width,
            "help_text": field.help_text if field.show_help_text_in_detail else "",
        }

        if field.width == "half":
            flush_third()
            pending_half.append(fd)
            if len(pending_half) == 2:
                rows.append({"type": "pair", "fields": list(pending_half)})
                pending_half.clear()
        elif field.width == "third":
            flush_half()
            pending_third.append(fd)
            if len(pending_third) == 3:
                rows.append({"type": "triple", "fields": list(pending_third)})
                pending_third.clear()
        else:
            flush_half()
            flush_third()
            rows.append({"type": "full", "fields": [fd]})

    flush_half()
    flush_third()

    # Append any form_data keys not covered by field definitions (legacy
    # entries, manually-added keys, etc.) so nothing is silently dropped.
    # BUT skip keys that belong to stage-scoped fields — they have their
    # own dedicated approval-step sections and must not leak into the main
    # form data table.  We also check indexed variants (e.g. field_name_1)
    # produced by sub-workflow instances.
    def _is_stage_field(k):
        if k in stage_field_names:
            return True
        # Check for indexed suffix: "base_name_<int>"
        parts = k.rsplit("_", 1)
        return len(parts) == 2 and parts[1].isdigit() and parts[0] in stage_field_names

    for key, value in form_data.items():
        if key not in seen_keys and not _is_stage_field(key):
            rows.append(
                {
                    "type": "full",
                    "fields": [
                        {
                            "label": key.replace("_", " ").title(),
                            "key": key,
                            "value": value,
                            "width": "full",
                        }
                    ],
                }
            )

    return rows


def _group_fields_into_rows(flat_fields):
    """Group a flat list of field entries into width-aware rows.

    Each entry in *flat_fields* must have a ``_type`` key:
    * ``"section"``      → emitted as ``{"type": "section", "label": …}``
    * ``"display_text"`` → emitted as ``{"type": "display_text", …}``
    * ``"data"``         → grouped by ``width`` into pair / triple / full rows
                           using the same schema as ``_form_data_rows.html``.
    """
    rows: list = []
    pending_half: list = []
    pending_third: list = []

    def _flush_half():
        if pending_half:
            rows.append({"type": "pair", "fields": list(pending_half)})
            pending_half.clear()

    def _flush_third():
        while len(pending_third) >= 3:
            rows.append({"type": "triple", "fields": list(pending_third[:3])})
            del pending_third[:3]
        for leftover in pending_third:
            rows.append({"type": "full", "fields": [leftover]})
        pending_third.clear()

    for entry in flat_fields:
        t = entry.get("_type", "data")
        if t == "section":
            _flush_half()
            _flush_third()
            rows.append({"type": "section", "label": entry["label"]})
            continue
        if t == "display_text":
            _flush_half()
            _flush_third()
            rows.append(
                {
                    "type": "display_text",
                    "label": entry["label"],
                    "value": entry.get("value", ""),
                }
            )
            continue

        # Regular data field — strip the internal _type key before storing.
        field_entry = {k: v for k, v in entry.items() if k != "_type"}
        width = entry.get("width", "full")

        if width == "half":
            _flush_third()
            pending_half.append(field_entry)
            if len(pending_half) == 2:
                rows.append({"type": "pair", "fields": list(pending_half)})
                pending_half.clear()
        elif width == "third":
            _flush_half()
            pending_third.append(field_entry)
            if len(pending_third) == 3:
                rows.append({"type": "triple", "fields": list(pending_third)})
                pending_third.clear()
        else:
            _flush_half()
            _flush_third()
            rows.append({"type": "full", "fields": [field_entry]})

    _flush_half()
    _flush_third()
    return rows


def _build_approval_step_sections(submission):
    """Return one section per completed approval task for display in detail and PDF.

    Each returned dict has the shape::

        {
            "step_number":   int,
            "step_name":     str,
            "status":        "approved" | "rejected",
            "group_name":    str | None,
            "completed_by":  str | None,
            "completed_at":  datetime | None,
            "assigned_to":   str,        # display label of the targeted approver
            "is_surrogate":  bool,       # True when actor != assignee (admin override)
            "comments":      str,
            "fields": [{"label": str, "key": str, "value": any}, ...],
        }

    Fields are resolved via ``FormField.workflow_stage`` FK.

    Parallel stages (multiple WorkflowStage rows at the same ``order``) each
    produce their own section because each task carries its own workflow_stage FK.

    Includes both "approved" and "rejected" tasks so rejected submissions still
    show the approver's responses.
    """
    from collections import defaultdict

    form_data = _resolve_form_data_urls(submission.form_data or {})

    # Fields keyed by workflow_stage_id.  Store enough metadata to resolve
    # choice labels (select/radio/multiselect/checkboxes) at display time.
    # Section headers are included so they render in completed-step displays.
    fields_by_stage: dict = defaultdict(list)
    for field in submission.form_definition.fields.filter(
        workflow_stage__isnull=False
    ).order_by("order"):
        fields_by_stage[field.workflow_stage_id].append(
            {
                "label": field.field_label,
                "key": field.field_name,
                "field_type": field.field_type,
                "choices": field.choices,
                "width": field.width or "full",
                "help_text": (
                    field.help_text if field.show_help_text_in_detail else ""
                ),
            }
        )

    # All completed/rejected tasks ordered for display.
    completed_tasks = list(
        submission.approval_tasks.filter(status__in=("approved", "rejected"))
        .select_related("completed_by", "assigned_group", "workflow_stage")
        .order_by("stage_number", "step_number", "completed_at")
    )

    if not completed_tasks and not fields_by_stage:
        return []

    sections = []
    for task in completed_tasks:
        field_defs = fields_by_stage.get(task.workflow_stage_id, [])

        # For sub-workflow tasks the generic field names are stored with an index
        # suffix (e.g. payment_type → payment_type_1).  Resolve the real key before
        # looking up the value.
        swi_index = (
            task.sub_workflow_instance.index
            if task.sub_workflow_instance_id and task.sub_workflow_instance
            else None
        )

        # Build a flat list of resolved field entries, then group into
        # width-aware rows (same format as _form_data_rows.html expects).
        flat_fields = []
        for f in field_defs:
            if f.get("field_type") == "section":
                flat_fields.append({"_type": "section", "label": f["label"]})
                continue
            if f.get("field_type") == "display_text":
                flat_fields.append(
                    {
                        "_type": "display_text",
                        "label": f["label"],
                        "value": form_data.get(f["key"], ""),
                    }
                )
                continue
            lookup_key = f"{f['key']}_{swi_index}" if swi_index else f["key"]
            # Always render stage-scoped fields so the section structure the
            # form designer configured is preserved. Fields the approver
            # left blank render with an empty value rather than being
            # dropped (which left orphan section headers with nothing
            # beneath them).
            raw_value = form_data.get(lookup_key, "")
            field_type = f.get("field_type", "")
            if field_type == "currency" and raw_value not in (None, ""):
                try:
                    from decimal import Decimal, InvalidOperation

                    raw_value = f"${Decimal(str(raw_value)):,.2f}"
                except (InvalidOperation, TypeError, ValueError):
                    logger.debug("Could not format currency value %r", raw_value)
            elif f.get("choices") and isinstance(f["choices"], list):
                if field_type in ("select", "radio"):
                    str_val = str(raw_value) if raw_value is not None else ""
                    for choice in f["choices"]:
                        c_val, c_lbl = _extract_choice_val_and_label(choice)
                        if c_val == str_val:
                            raw_value = c_lbl
                            break
                elif field_type in (
                    "multiselect",
                    "multiselect_list",
                    "checkboxes",
                ) and isinstance(raw_value, list):
                    label_map = {}
                    for c in f["choices"]:
                        c_val, c_lbl = _extract_choice_val_and_label(c)
                        label_map[c_val] = c_lbl
                    raw_value = [label_map.get(str(v), v) for v in raw_value]
            flat_fields.append(
                {
                    "_type": "data",
                    "label": f["label"],
                    "key": lookup_key,
                    "value": raw_value,
                    "width": f.get("width", "full"),
                    "help_text": f.get("help_text", ""),
                }
            )

        # Group flat_fields into width-aware rows for _form_data_rows.html
        visible_fields = _group_fields_into_rows(flat_fields)

        completed_by = None
        if task.completed_by:
            completed_by = (
                task.completed_by.get_full_name() or task.completed_by.username
            )

        # Surrogate detection: when the actor isn't the assignee (or member
        # of the assigned group), an admin acted on behalf of the targeted
        # approver. Surface enough info for templates to render an
        # "on behalf of {assignee}" badge.
        assignee_label = ""
        if task.assigned_to:
            assignee_label = (
                task.assigned_to.get_full_name() or task.assigned_to.username
            )
        elif task.assigned_group:
            assignee_label = f"group {task.assigned_group.name}"
        is_surrogate = False
        if task.completed_by_id:
            actor_is_assignee = task.completed_by_id == task.assigned_to_id
            actor_in_group = bool(
                task.assigned_group_id
                and task.completed_by.groups.filter(id=task.assigned_group_id).exists()
            )
            is_surrogate = bool(assignee_label) and not (
                actor_is_assignee or actor_in_group
            )

        # Section header: use the task's centralised display_label so the
        # section header matches the inbox / approve / PDF rendering exactly.
        stage_order = task.stage_number or task.step_number or 1
        step_name = task.step_name or f"Step {stage_order}"

        sections.append(
            {
                "task_id": task.id,
                "step_number": stage_order,
                "step_name": step_name,
                "display_label": task.display_label,
                "status": task.status,
                "group_name": (
                    task.assigned_group.name if task.assigned_group else None
                ),
                "completed_by": completed_by,
                "completed_at": task.completed_at,
                "assigned_to": assignee_label,
                "is_surrogate": is_surrogate,
                "comments": task.comments or "",
                "fields": visible_fields,
                "flat_fields": [
                    f for f in flat_fields if f.get("_type") == "data" and f.get("value")
                ],
            }
        )

    return sections


def _resolve_form_data_urls(form_data):
    """
    Return a copy of form_data with fresh presigned URLs injected for every
    file-upload entry (i.e. any dict value that contains a ``path`` key).

    Presigned S3/Spaces URLs expire and must never be stored in the database.
    This helper is called in views immediately before rendering a template so
    that the template always receives a valid, unexpired URL.

    Values that are not file-upload dicts are passed through unchanged.
    """
    if not form_data:
        return {}
    resolved = {}
    for key, value in form_data.items():
        if isinstance(value, dict) and "path" in value:
            # Single file upload — build a fresh copy with a newly-generated URL
            entry = dict(value)  # shallow copy so we don't mutate the model field
            entry["url"] = get_file_url(value)  # may be None if storage is unavailable
            entry["file_exists"] = _storage_file_exists(value.get("path"))
            resolved[key] = entry
        elif (
            isinstance(value, list)
            and value
            and isinstance(value[0], dict)
            and "path" in value[0]
        ):
            # Multi-file upload — resolve URLs for each file in the list
            resolved[key] = [
                {**f, "url": get_file_url(f), "file_exists": _storage_file_exists(f.get("path"))}
                for f in value
            ]
        else:
            resolved[key] = value

    if "items_data" in form_data and "items_list" not in resolved:
        raw_it = form_data.get("items_data")
        if isinstance(raw_it, str):
            try:
                resolved["items_list"] = json.loads(raw_it) if raw_it.strip() not in ("", "[]") else []
            except Exception:
                resolved["items_list"] = []
        elif isinstance(raw_it, list):
            resolved["items_list"] = raw_it
        else:
            resolved["items_list"] = []

    # Sanitize each item in items_list to guarantee keys exist & split Barang vs Jasa
    if "items_list" in resolved and isinstance(resolved["items_list"], list):
        clean_items = []
        items_barang = []
        items_jasa = []
        sub_barang = 0
        sub_jasa = 0
        for it in resolved["items_list"]:
            if isinstance(it, dict):
                c_it = dict(it)
                nama_val = str(c_it.get("nama_item") or c_it.get("nama") or c_it.get("deskripsi") or "Item").strip()
                d_val = str(c_it.get("deskripsi") or nama_val).strip()
                c_it["nama_item"] = nama_val
                c_it["nama"] = nama_val
                c_it["deskripsi"] = d_val
                raw_t = str(c_it.get("tipe") or "Barang").strip()
                norm_t = "Jasa" if raw_t in ("Jasa", "Non-Barang") else "Barang"
                c_it["tipe"] = norm_t
                c_it["qty"] = c_it.get("qty") or 1
                c_it["satuan"] = c_it.get("satuan") or ("Kegiatan" if norm_t == "Jasa" else "Pcs")
                h_val = c_it.get("harga_satuan") if c_it.get("harga_satuan") is not None else (c_it.get("harga") or 0)
                c_it["harga_satuan"] = h_val
                c_it["harga"] = h_val
                try:
                    c_it["subtotal"] = c_it.get("subtotal") if c_it.get("subtotal") is not None else (float(c_it["qty"]) * float(h_val))
                except Exception:
                    c_it["subtotal"] = 0
                clean_items.append(c_it)
                if norm_t == "Jasa":
                    items_jasa.append(c_it)
                    try:
                        sub_jasa += int(round(float(c_it["subtotal"] or 0)))
                    except Exception:
                        pass
                else:
                    items_barang.append(c_it)
                    try:
                        sub_barang += int(round(float(c_it["subtotal"] or 0)))
                    except Exception:
                        pass
            else:
                clean_items.append(it)
        resolved["items_list"] = clean_items
        resolved["items_barang"] = items_barang
        resolved["items_jasa"] = items_jasa
        resolved["subtotal_barang"] = sub_barang
        resolved["subtotal_jasa"] = sub_jasa

    # Normalize and resolve multi-attachment lampiran_list safely to prevent VariableDoesNotExist
    raw_lamp = form_data.get("lampiran_list")
    if not raw_lamp and form_data.get("lampiran_data"):
        raw_lamp = form_data.get("lampiran_data")
    if isinstance(raw_lamp, str):
        try:
            raw_lamp = json.loads(raw_lamp) if raw_lamp.strip() not in ("", "[]") else []
        except Exception:
            raw_lamp = []
    if isinstance(raw_lamp, list):
        sanitized_lamp = []
        for item in raw_lamp:
            if isinstance(item, dict):
                c = dict(item)
                path_val = str(c.get("path") or "").strip()
                filename_val = str(c.get("filename") or (path_val.rsplit("/", 1)[-1] if path_val else "")).strip()
                url_val = get_file_url(path_val) if path_val else (c.get("url") or "")
                nama_val = str(c.get("nama") or filename_val or "Dokumen Lampiran").strip()
                c["nama"] = nama_val
                c["filename"] = filename_val
                c["path"] = path_val
                c["url"] = url_val
                c["file_exists"] = _storage_file_exists(path_val)
                sanitized_lamp.append(c)
            elif isinstance(item, str) and item.strip():
                p = item.strip()
                fname = p.rsplit("/", 1)[-1]
                sanitized_lamp.append({
                    "nama": fname,
                    "filename": fname,
                    "path": p,
                    "url": get_file_url(p) or f"/media/{p}",
                    "file_exists": _storage_file_exists(p),
                })
        resolved["lampiran_list"] = sanitized_lamp
    else:
        resolved.setdefault("lampiran_list", [])

    resolved.setdefault("e_signatures", resolved.get("e_signatures") or {})
    resolved.setdefault("kategori_barang", resolved.get("kategori_biaya") or "ATK")
    resolved.setdefault("kategori_biaya", resolved.get("kategori_barang") or "ATK")
    if not resolved.get("kode_coa"):
        try:
            kat_name = str(resolved.get("kategori_barang") or "").strip()
            kat_cfg = _get_pengajuan_biaya_master_config().get("kategori_mapping", {})
            resolved["kode_coa"] = (kat_cfg.get(kat_name) or {}).get("kode_coa", "")
        except Exception:
            resolved.setdefault("kode_coa", "")
    resolved.setdefault("pic", resolved.get("nama_pic") or "Rina Kartika")
    resolved.setdefault("nama_pic", resolved.get("pic") or "Rina Kartika")
    resolved.setdefault("catatan_pengajuan", resolved.get("catatan_justifikasi") or "")
    resolved.setdefault("catatan_justifikasi", resolved.get("catatan_pengajuan") or "")
    resolved.setdefault("metode_pembayaran", resolved.get("metode_pencairan") or "Transfer Rekening Bank")
    resolved.setdefault("metode_pencairan", resolved.get("metode_pembayaran") or "Transfer Rekening Bank")
    resolved.setdefault("nama_bank", "")
    resolved.setdefault("nomor_rekening", "")
    resolved.setdefault("cabang", "Kantor Pusat / Holding")
    resolved.setdefault("nomor_pengajuan", "")
    resolved.setdefault("tanggal_pengajuan", "")
    resolved.setdefault("tanggal_transfer_dana", timezone.now().strftime("%Y-%m-%d"))
    resolved.setdefault("realisasi_nominal", 0)
    return resolved


def _resolve_attachments(attachments):
    """Resolve model-level attachments (e.g. migrated SharePoint files) to
    a list of dicts with ``filename``, ``path``, and ``url`` keys suitable
    for rendering download links in templates.

    ``attachments`` is a JSON list of storage path strings stored on
    ``FormSubmission.attachments``.
    """
    if not attachments:
        return []
    resolved = []
    for path_str in attachments:
        if not isinstance(path_str, str):
            continue
        filename = path_str.rsplit("/", 1)[-1] if "/" in path_str else path_str
        url = get_file_url(path_str)
        resolved.append(
            {
                "filename": filename,
                "path": path_str,
                "url": url,
            }
        )
    return resolved


def get_client_ip(request):
    """Get client IP address from request"""
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        ip = x_forwarded_for.split(",")[0]
    else:
        ip = request.META.get("REMOTE_ADDR")
    return ip


@login_required
@require_http_methods(["POST"])
def bulk_export_submissions(request):
    """Export selected submissions to an Excel spreadsheet.

    Expects a POST body with a JSON list of submission IDs.
    Only submissions whose WorkflowDefinition has ``allow_bulk_export=True``
    are included.  The user must have view permission on each submission
    (same rules as ``submission_detail``).
    """
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
    except ImportError:
        return HttpResponse(
            "Excel export requires the openpyxl package. "
            "Install it with: pip install openpyxl",
            status=501,
        )

    # Parse submission IDs from form data
    submission_ids_raw = request.POST.getlist("submission_ids")
    if not submission_ids_raw:
        # Also accept JSON body
        try:
            body = json.loads(request.body)
            submission_ids_raw = body.get("submission_ids", [])
        except (json.JSONDecodeError, AttributeError):
            logger.debug("Could not parse bulk export request body as JSON")

    try:
        submission_ids = [int(sid) for sid in submission_ids_raw]
    except (ValueError, TypeError):
        return HttpResponse("Invalid submission IDs.", status=400)

    if not submission_ids:
        return HttpResponse("No submissions selected.", status=400)

    # Fetch submissions that are bulk-exportable
    submissions = (
        FormSubmission.objects.filter(id__in=submission_ids)
        .filter(form_definition__workflows__allow_bulk_export=True)
        .select_related("form_definition", "submitter")
        .order_by("form_definition__name", "-submitted_at")
    )

    # Permission check — only include submissions the user may view
    allowed = []
    for sub in submissions:
        can_view = (
            sub.submitter == request.user
            or request.user.is_superuser
            or user_can_approve(request.user, sub)
            or request.user.groups.filter(
                id__in=sub.form_definition.admin_groups.all()
            ).exists()
            or request.user.groups.filter(
                id__in=sub.form_definition.reviewer_groups.all()
            ).exists()
        )
        if can_view:
            allowed.append(sub)

    if not allowed:
        return HttpResponse("No exportable submissions found.", status=404)

    # Group submissions by form definition
    from collections import OrderedDict

    by_form: OrderedDict = OrderedDict()
    for sub in allowed:
        fd = sub.form_definition
        if fd.id not in by_form:
            by_form[fd.id] = {"form_def": fd, "submissions": []}
        by_form[fd.id]["submissions"].append(sub)

    # Build workbook — one sheet per form type
    wb = Workbook()
    # Remove default sheet
    wb.remove(wb.active)

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(
        start_color="4472C4", end_color="4472C4", fill_type="solid"
    )

    for group in by_form.values():
        fd = group["form_def"]
        subs = group["submissions"]

        # Sheet name (max 31 chars for Excel)
        sheet_name = fd.name[:31]
        ws = wb.create_sheet(title=sheet_name)

        # Determine columns from form field definitions
        fields = list(
            fd.fields.exclude(field_type__in=["section", "display_text"]).order_by(
                "order"
            )
        )
        field_names = [f.field_name for f in fields]
        field_labels = [f.field_label for f in fields]

        # Build headers: metadata columns + form field columns
        headers = [
            "Submission ID",
            "Submitter",
            "Status",
            "Submitted At",
            "Completed At",
        ]
        headers.extend(field_labels)

        for col_idx, header in enumerate(headers, start=1):
            cell = ws.cell(row=1, column=col_idx, value=header)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", wrap_text=True)

        # Write data rows
        for row_idx, sub in enumerate(subs, start=2):
            ws.cell(row=row_idx, column=1, value=sub.id)
            ws.cell(
                row=row_idx,
                column=2,
                value=_submitter_label(sub),
            )
            ws.cell(row=row_idx, column=3, value=sub.get_status_display())
            ws.cell(
                row=row_idx,
                column=4,
                value=timezone.localtime(sub.submitted_at).strftime("%Y-%m-%d %H:%M")
                if sub.submitted_at
                else "",
            )
            ws.cell(
                row=row_idx,
                column=5,
                value=timezone.localtime(sub.completed_at).strftime("%Y-%m-%d %H:%M")
                if sub.completed_at
                else "",
            )

            form_data = sub.form_data or {}
            for field_col, fname in enumerate(field_names, start=6):
                value = form_data.get(fname, "")
                # Handle file upload dicts — just output filename
                if isinstance(value, dict) and "filename" in value:
                    value = value["filename"]
                # Handle multi-file upload lists — output comma-separated filenames
                elif (
                    isinstance(value, list)
                    and value
                    and isinstance(value[0], dict)
                    and "filename" in value[0]
                ):
                    value = ", ".join(f["filename"] for f in value)
                # Handle lists (multiselect, checkboxes)
                elif isinstance(value, list):
                    value = ", ".join(str(v) for v in value)
                ws.cell(
                    row=row_idx, column=field_col, value=str(value) if value else ""
                )

        # Auto-size columns (approximate)
        for col_idx in range(1, len(headers) + 1):
            max_len = len(str(ws.cell(row=1, column=col_idx).value or ""))
            for row_idx in range(2, len(subs) + 2):
                cell_len = len(str(ws.cell(row=row_idx, column=col_idx).value or ""))
                if cell_len > max_len:
                    max_len = cell_len
            ws.column_dimensions[
                ws.cell(row=1, column=col_idx).column_letter
            ].width = min(max_len + 4, 50)

    # Serialize workbook to response
    from io import BytesIO

    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="submissions_export.xlsx"'
    return response


@login_required
@require_http_methods(["POST"])
def bulk_export_submissions_pdf(request):
    """Export selected submissions to a single merged PDF.

    Renders each submission using the same field layout as the individual PDF
    view, then concatenates all of them into one document via WeasyPrint
    (one HTML render → one PDF, separated by CSS page-breaks).

    Only submissions whose WorkflowDefinition has ``allow_bulk_pdf_export=True``
    are included.  The user must have view permission on each submission.
    """
    try:
        from weasyprint import HTML as WeasyPrintHTML  # noqa: N811
    except ImportError:
        return HttpResponse(
            "PDF generation requires the weasyprint package. "
            "Install it with: pip install weasyprint",
            status=501,
        )

    # Parse submission IDs from form data (same pattern as Excel export)
    submission_ids_raw = request.POST.getlist("submission_ids")
    if not submission_ids_raw:
        try:
            body = json.loads(request.body)
            submission_ids_raw = body.get("submission_ids", [])
        except (json.JSONDecodeError, AttributeError):
            logger.debug("Could not parse bulk PDF request body as JSON")

    try:
        submission_ids = [int(sid) for sid in submission_ids_raw]
    except (ValueError, TypeError):
        return HttpResponse("Invalid submission IDs.", status=400)

    if not submission_ids:
        return HttpResponse("No submissions selected.", status=400)

    # Fetch only bulk-pdf-exportable submissions
    submissions = (
        FormSubmission.objects.filter(id__in=submission_ids)
        .filter(form_definition__workflows__allow_bulk_pdf_export=True)
        .select_related("form_definition", "submitter")
        .order_by("form_definition__name", "-submitted_at")
    )

    # Permission check — only include submissions the user may view
    allowed = []
    for sub in submissions:
        can_view = (
            (sub.submitter_id is not None and sub.submitter_id == request.user.pk)
            or request.user.is_superuser
            or user_can_approve(request.user, sub)
            or request.user.groups.filter(
                id__in=sub.form_definition.admin_groups.all()
            ).exists()
            or request.user.groups.filter(
                id__in=sub.form_definition.reviewer_groups.all()
            ).exists()
        )
        if can_view:
            allowed.append(sub)

    if not allowed:
        return HttpResponse("No exportable submissions found.", status=404)

    # Build per-submission context items, respecting privacy settings
    submission_items = []
    for sub in allowed:
        form_def = sub.form_definition
        is_submitter_only = (
            sub.submitter_id is not None
            and sub.submitter_id == request.user.pk
            and not request.user.is_superuser
            and not user_can_approve(request.user, sub)
            and not request.user.groups.filter(
                id__in=form_def.admin_groups.all()
            ).exists()
        )
        hide = getattr(form_def, "hide_approval_history", False) and is_submitter_only
        submission_items.append(
            {
                "submission": sub,
                "form_def": form_def,
                "pdf_rows": _build_pdf_rows(sub, hide_approval_history=hide),
                "approval_step_sections": (
                    _build_approval_step_sections(sub) if not hide else []
                ),
                "hide_approval_history": hide,
            }
        )

    # Render all submissions into one HTML document
    from django.template.loader import render_to_string

    html_string = render_to_string(
        "django_forms_workflows/submission_bulk_pdf.html",
        {
            "submissions": submission_items,
            "form_def": allowed[0].form_definition,
            "request": request,
        },
    )

    try:
        base_url = request.build_absolute_uri("/")
        pdf_bytes = WeasyPrintHTML(string=html_string, base_url=base_url).write_pdf()
    except Exception as exc:
        logger.error("WeasyPrint bulk PDF error: %s", exc)
        return HttpResponse("An error occurred while generating the PDF.", status=500)

    filename = f"submissions_bulk_export_{len(allowed)}.pdf"
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


# ---------------------------------------------------------------------------
# Shared helpers for server-side DataTables AJAX endpoints
# ---------------------------------------------------------------------------

_STATUS_BADGE = {
    "approved": '<span class="badge-status-pill badge-status-approved"><span class="badge-status-dot me-1" style="background:#22c55e;width:6px;height:6px;border-radius:50%;display:inline-block;"></span>Disetujui</span>',
    "rejected": '<span class="badge-status-pill badge-status-rejected"><span class="badge-status-dot me-1" style="background:#ef4444;width:6px;height:6px;border-radius:50%;display:inline-block;"></span>Ditolak</span>',
    "withdrawn": '<span class="badge-status-pill badge-status-withdrawn"><span class="badge-status-dot me-1" style="background:#71717a;width:6px;height:6px;border-radius:50%;display:inline-block;"></span>Ditarik</span>',
    "pending_approval": '<span class="badge-status-pill badge-status-pending"><span class="badge-status-dot me-1" style="background:#f59e0b;width:6px;height:6px;border-radius:50%;display:inline-block;"></span>Menunggu Persetujuan</span>',
    "needs_revision": '<span class="badge-status-pill badge-status-needs_revision"><span class="badge-status-dot me-1" style="background:#ea580c;width:6px;height:6px;border-radius:50%;display:inline-block;"></span>Perlu Revisi</span>',
    "submitted": '<span class="badge-status-pill badge-status-submitted"><span class="badge-status-dot me-1" style="background:#0284c7;width:6px;height:6px;border-radius:50%;display:inline-block;"></span>Diajukan</span>',
    "draft": '<span class="badge-status-pill badge-status-draft"><span class="badge-status-dot me-1" style="background:#94a3b8;width:6px;height:6px;border-radius:50%;display:inline-block;"></span>Draft</span>',
}

# Columns the AJAX endpoints are allowed to sort by (whitelist prevents injection)
_COMPLETED_SORTABLE = {
    "form_definition__category__name",
    "form_definition__name",
    "submitter__last_name",
    "status",
    "submitted_at",
    "completed_at",
}
_INBOX_SORTABLE = {
    "submission__form_definition__category__name",
    "submission__form_definition__name",
    "submission__submitter__last_name",
    "stage_number",
    "workflow_stage__name",
    "assigned_group__name",
    "submission__submitted_at",
}
_MY_SUB_SORTABLE = {
    "form_definition__category__name",
    "form_definition__name",
    "status",
    "submitted_at",
}


def _dt_params(request):
    """Extract common DataTables server-side request parameters.

    DataTables AJAX calls are sent as POST to keep the column metadata out of
    the request line (GET query-strings with many columns can exceed gunicorn's
    4094-byte limit and return HTTP 400).  Falls back to GET for backwards
    compatibility.
    """
    params = request.POST if request.method == "POST" else request.GET
    try:
        draw = int(params.get("draw", 1))
    except (ValueError, TypeError):
        draw = 1
    try:
        start = max(int(params.get("start", 0)), 0)
    except (ValueError, TypeError):
        start = 0
    try:
        length = min(max(int(params.get("length", 25)), 1), 1000)
    except (ValueError, TypeError):
        length = 25
    search = params.get("search[value]", "").strip()
    try:
        order_col = int(params.get("order[0][column]", 0))
    except (ValueError, TypeError):
        order_col = 0
    order_dir = params.get("order[0][dir]", "desc")
    col_name = params.get(f"columns[{order_col}][name]", "")
    return draw, start, length, search, col_name, order_dir


def _cat_html(cat):
    if not cat:
        return '<span class="text-muted">—</span>'
    return f"{escape(cat.name)}"


def _submitter_label(submission):
    """Return a display name for a submission's submitter, or "Anonymous"
    when the submission was made through a public/anonymous form.
    Callers should escape() the result if rendering into HTML."""
    user = submission.submitter
    if user is None:
        return "Anonymous"
    return user.get_full_name() or user.username


# ---------------------------------------------------------------------------
# AJAX: completed_approvals
# ---------------------------------------------------------------------------


@login_required
@require_http_methods(["GET", "POST"])
def completed_approvals_ajax(request):
    """Server-side DataTables JSON for the approval history view."""
    draw, start, length, search, col_name, order_dir = _dt_params(request)
    params = request.POST if request.method == "POST" else request.GET
    category_slug = params.get("category", "").strip()
    form_slug = params.get("form", "").strip()
    status_filter = params.get("status", "").strip()
    stage_filter = params.get("stage_filter", "").strip().lower()

    # --- Base queryset (mirrors permission logic of completed_approvals view) ---
    _history_statuses = ["approved", "pending_approval", "rejected", "withdrawn"]
    qs = _filter_completed_submissions_for_user_scope(request.user, _history_statuses)

    records_total = qs.count()

    # --- URL-level & Stage filters ---
    if category_slug:
        qs = qs.filter(form_definition__category__slug=category_slug)
    if form_slug:
        qs = qs.filter(form_definition__slug=form_slug)
    if status_filter in ("pending_approval", "approved", "rejected", "withdrawn"):
        qs = qs.filter(status=status_filter)

    if stage_filter:
        if stage_filter == "stage_1_asm":
            qs = qs.filter(approval_tasks__workflow_stage__order=1)
        elif stage_filter == "stage_2_support":
            qs = qs.filter(approval_tasks__workflow_stage__order=2)
        elif stage_filter == "stage_3_rsom":
            qs = qs.filter(approval_tasks__workflow_stage__order=3)
        elif stage_filter == "waiting_toko":
            qs = qs.filter(approval_tasks__workflow_stage__order=4).exclude(
                models.Q(signing_tokens__status="signed")
                | models.Q(form_data__ttd_toko_image__isnull=False)
            )
        elif stage_filter == "stage_4_direksi":
            qs = qs.filter(approval_tasks__workflow_stage__order=4).filter(
                models.Q(signing_tokens__status="signed")
                | models.Q(form_data__ttd_toko_image__isnull=False)
            )
        elif stage_filter == "approved":
            qs = qs.filter(status="approved")
        elif stage_filter == "rejected":
            qs = qs.filter(status="rejected")
        qs = qs.distinct()

    # --- Search ---
    if search:
        qs = qs.filter(_build_submission_search_q(search, form_slug)).distinct()

    date_from = params.get("date_from", "").strip()
    date_to = params.get("date_to", "").strip()
    cabang_filter = params.get("cabang", "").strip()
    if date_from:
        try:
            qs = qs.filter(submitted_at__date__gte=date.fromisoformat(date_from))
        except ValueError:
            date_from = ""
    if date_to:
        try:
            qs = qs.filter(submitted_at__date__lte=date.fromisoformat(date_to))
        except ValueError:
            date_to = ""
    if cabang_filter:
        qs = qs.filter(form_data__cabang__iexact=cabang_filter)

    has_active_filter = bool(
        category_slug
        or form_slug
        or (status_filter in ("pending_approval", "approved", "rejected", "withdrawn"))
        or stage_filter
        or date_from
        or date_to
        or cabang_filter
        or search
    )
    records_filtered = qs.count() if has_active_filter else records_total

    # --- Ordering ---
    if not col_name or col_name not in _COMPLETED_SORTABLE or col_name == "completed_at":
        if order_dir == "asc":
            qs = qs.order_by(models.F("completed_at").asc(nulls_first=True), "id")
        else:
            qs = qs.order_by(models.F("completed_at").desc(nulls_last=True), "-id")
    else:
        prefix = "" if order_dir == "asc" else "-"
        qs = qs.order_by(f"{prefix}{col_name}", "-id")

    # --- Extra form-field columns ---
    extra_fields = []
    if form_slug:
        try:
            fd = FormDefinition.objects.get(slug=form_slug)
            extra_fields = list(
                FormField.objects.filter(form_definition=fd)
                .exclude(
                    field_type__in=[
                        "section",
                        "display_text",
                        "file",
                        "multifile",
                        "signature",
                    ]
                )
                .order_by("order")
                .values("field_name")
            )
        except FormDefinition.DoesNotExist:
            logger.debug(
                "FormDefinition not found when loading filter fields for all submissions list"
            )

    # --- Page slice ---
    base_qs = qs.select_related(
        "form_definition__category", "submitter"
    ).prefetch_related("form_definition__workflows")
    # Only defer form_data when we don't need it (no per-form column expansion).
    # .defer(None) is invalid Django — conditionally apply instead.
    if not form_slug:
        base_qs = base_qs.defer("form_data")
    page_qs = base_qs[start : start + length]

    # --- Serialise rows ---
    data = []
    for sub in page_qs:
        wf = getattr(sub.form_definition, "workflow", None)
        can_exp = wf and (wf.allow_bulk_export or wf.allow_bulk_pdf_export)
        det_url = reverse("forms_workflows:submission_detail", args=[sub.id])
        row = {
            "DT_RowId": f"row_{sub.id}",
            "checkbox": (
                f'<input type="checkbox" name="submission_ids" value="{sub.id}" class="export-check">'
                if can_exp
                else ""
            ),
            "actions": (
                f'<a href="{det_url}" class="btn btn-sm btn-outline-secondary">'
                f'<i class="bi bi-eye"></i> Detail</a>'
            ),
            "category": _cat_html(getattr(sub.form_definition, "category", None)),
            "form": escape(_get_submission_doc_number_label(sub)),
            "submitter": escape(_submitter_label(sub)),
            "status": _STATUS_BADGE.get(
                sub.status,
                f'<span class="badge bg-light text-dark">{escape(sub.status)}</span>',
            ),
            "submitted_at": timezone.localtime(sub.submitted_at).strftime("%Y-%m-%d %H:%M")
            if sub.submitted_at
            else "—",
            "completed_at": timezone.localtime(sub.completed_at).strftime("%Y-%m-%d %H:%M")
            if sub.completed_at
            else '<span class="text-muted">—</span>',
        }
        if extra_fields and sub.form_data:
            for ef in extra_fields:
                fn = ef["field_name"]
                row[fn] = escape(str(sub.form_data.get(fn, "") or "")) or "—"
        data.append(row)

    return JsonResponse(
        {
            "draw": draw,
            "recordsTotal": records_total,
            "recordsFiltered": records_filtered,
            "data": data,
        }
    )


# ---------------------------------------------------------------------------
# AJAX: approval_inbox
# ---------------------------------------------------------------------------


@login_required
@require_http_methods(["GET", "POST"])
def approval_inbox_ajax(request):
    """Server-side DataTables JSON for the pending approval inbox."""
    draw, start, length, search, col_name, order_dir = _dt_params(request)
    params = request.POST if request.method == "POST" else request.GET
    category_slug = params.get("category", "").strip()
    form_slug = params.get("form", "").strip()
    requested_role = params.get("role", "").strip().lower()
    stage_filter = params.get("stage_filter", "").strip().lower()

    # --- Base queryset ---
    # Mirrors the role-scope logic in approval_inbox(): the same `?role=`
    # query-string the page sends in its data: param drives which tasks the
    # AJAX endpoint returns, so the table contents stay aligned with the
    # active filter pill.
    user_groups = request.user.groups.all()
    user_group_ids = set(user_groups.values_list("id", flat=True))
    user_group_names = set(user_groups.values_list("name", flat=True))
    is_super = _is_global_admin_user(request.user)

    # Restriksi Kasir Cabang pada AJAX inbox
    if "Kasir Cabang (Pemohon)" in user_group_names and not is_super:
        if not user_group_names.intersection({
            "Sales Area Manager", "Branch Manager",
            "Atasan Cabang (Manager Cabang)", "Area Sales Manager (L1)",
            "PIC Pusat (Operasional & Umum)", "Atasan PIC Pusat (Head of Division)",
            "General Manager Sales", "Finance (Transfer & Pencairan)",
            "Finance (Verifikasi Realisasi Closing)", "Regional Sales Operation Manager (L2)", "Direksi"
        }):
            return JsonResponse({"draw": draw, "recordsTotal": 0, "recordsFiltered": 0, "data": []})
    if requested_role == "reviewing":
        privileged_form_ids = list(
            FormDefinition.objects.filter(reviewer_groups__in=user_groups)
            .values_list("id", flat=True)
            .distinct()
        )
        if is_super and not privileged_form_ids:
            privileged_form_ids = list(
                FormDefinition.objects.filter(reviewer_groups__isnull=False)
                .values_list("id", flat=True)
                .distinct()
            )
        qs = ApprovalTask.objects.filter(
            status="pending",
            submission__form_definition_id__in=privileged_form_ids,
        )
    elif requested_role == "overseeing":
        privileged_form_ids = list(
            FormDefinition.objects.filter(admin_groups__in=user_groups)
            .values_list("id", flat=True)
            .distinct()
        )
        if is_super and not privileged_form_ids:
            privileged_form_ids = list(
                FormDefinition.objects.filter(admin_groups__isnull=False)
                .values_list("id", flat=True)
                .distinct()
            )
        qs = ApprovalTask.objects.filter(
            status="pending",
            submission__form_definition_id__in=privileged_form_ids,
        )
    elif is_super:
        qs = ApprovalTask.objects.filter(status="pending")
    else:
        qs = _filter_tasks_for_user_scope(
            ApprovalTask.objects.filter(status="pending"),
            request.user,
        )

    qs = qs.exclude(submission__status="draft")
    records_total = qs.count()

    # --- URL & Stage filters ---
    if category_slug:
        qs = qs.filter(submission__form_definition__category__slug=category_slug)
    if form_slug:
        qs = qs.filter(submission__form_definition__slug=form_slug)

    if stage_filter:
        if stage_filter == "stage_1_asm":
            qs = qs.filter(workflow_stage__order=1)
        elif stage_filter == "stage_2_support":
            qs = qs.filter(workflow_stage__order=2)
        elif stage_filter == "stage_3_rsom":
            qs = qs.filter(workflow_stage__order=3)
        elif stage_filter == "waiting_toko":
            qs = qs.filter(workflow_stage__order=4).exclude(
                models.Q(submission__signing_tokens__status="signed")
                | models.Q(submission__form_data__ttd_toko_image__isnull=False)
            )
        elif stage_filter == "stage_4_direksi":
            qs = qs.filter(workflow_stage__order=4).filter(
                models.Q(submission__signing_tokens__status="signed")
                | models.Q(submission__form_data__ttd_toko_image__isnull=False)
            ).distinct()

    # --- Search ---
    if search:
        qs = qs.filter(_build_task_search_q(search, form_slug)).distinct()

    date_from = params.get("date_from", "").strip()
    date_to = params.get("date_to", "").strip()
    cabang_filter = params.get("cabang", "").strip()
    if date_from:
        try:
            qs = qs.filter(submission__submitted_at__date__gte=date.fromisoformat(date_from))
        except ValueError:
            date_from = ""
    if date_to:
        try:
            qs = qs.filter(submission__submitted_at__date__lte=date.fromisoformat(date_to))
        except ValueError:
            date_to = ""
    if cabang_filter:
        qs = qs.filter(submission__form_data__cabang__iexact=cabang_filter)

    has_active_filter = bool(category_slug or form_slug or stage_filter or date_from or date_to or cabang_filter or search)
    records_filtered = qs.count() if has_active_filter else records_total

    # --- Ordering ---
    if col_name not in _INBOX_SORTABLE:
        col_name = "submission__submitted_at"
    prefix = "" if order_dir == "asc" else "-"
    qs = qs.order_by(f"{prefix}{col_name}")

    # --- Extra fields ---
    extra_fields = []
    if form_slug:
        try:
            fd = FormDefinition.objects.get(slug=form_slug)
            extra_fields = list(
                FormField.objects.filter(form_definition=fd)
                .exclude(
                    field_type__in=[
                        "section",
                        "display_text",
                        "file",
                        "multifile",
                        "signature",
                    ]
                )
                .order_by("order")
                .values("field_name")
            )
        except FormDefinition.DoesNotExist:
            logger.debug(
                "FormDefinition not found when loading filter fields for pending submissions list"
            )

    # --- Page slice ---
    page_qs = qs.select_related(
        "submission__form_definition__category",
        "submission__submitter",
        "workflow_stage",
        "assigned_group",
        "assigned_to",
        "sub_workflow_instance",
    ).prefetch_related(
        "submission__form_definition__workflows",
        "delegations__delegated_to",
        "delegations__delegated_by",
        "submission__signing_tokens",
    )
    # Defer heavy jsonb TOAST column when neither custom columns nor Kontrak Toko row renderer access form_data
    if not extra_fields and form_slug and form_slug != "permohonan-kontrak":
        page_qs = page_qs.defer("submission__form_data")
    page_tasks = list(page_qs[start : start + length])

    # --- Serialise ---
    can_push_user = _user_can_push_notifications(request.user)
    push_cooldown_map = (
        _get_push_cooldown_map([t.submission_id for t in page_tasks])
        if can_push_user and page_tasks
        else {}
    )
    data = []
    for task in page_tasks:
        sub = task.submission
        wf = getattr(sub.form_definition, "workflow", None)
        can_exp = wf and (wf.allow_bulk_export or wf.allow_bulk_pdf_export)
        is_push_eligible_form = bool(
            sub.form_definition
            and sub.form_definition.slug
            in ("permohonan-kontrak", "pengajuan-biaya", "release-credit-limit")
        )
        stage_allows_push = (
            task.workflow_stage.allow_push_notification
            if task.workflow_stage
            else True
        )
        can_push_row = (
            can_push_user
            and is_push_eligible_form
            and stage_allows_push
            and sub.status in ("pending_approval", "submitted")
        )
        approve_url = reverse("forms_workflows:approve_submission", args=[task.id])
        det_url = reverse("forms_workflows:submission_detail", args=[sub.id])

        # Standardised label used across inbox, approve page, submission
        # detail, and PDFs — driven by ApprovalTask.display_label so any
        # format change happens in one place.
        stage_name = task.display_label

        # Check sub-review delegation status
        active_del = next((d for d in task.delegations.all() if d.status == "pending"), None)
        completed_del = next((d for d in task.delegations.all() if d.status == "completed"), None)

        # Determine task ownership / actionability
        can_act_as_assignee = (
            task.assigned_to_id == request.user.id
            or (task.assigned_group_id in user_group_ids and not task.assigned_to_id)
            or any(d.delegated_to_id == request.user.id and d.status == "pending" for d in task.delegations.all())
        )

        is_monitoring_scope = (requested_role == "reviewing")

        if is_monitoring_scope and not can_act_as_assignee:
            step_badge = ""
            action_btn = (
                f'<a href="{det_url}" class="btn-action-view">'
                f'<i class="bi bi-eye"></i> Detail</a>'
            )
        elif active_del and active_del.delegated_to_id == request.user.id:
            del_by_name = active_del.delegated_by.get_full_name() or active_del.delegated_by.username
            step_badge = (
                f'<span class="badge bg-warning text-dark me-1" title="Tugas delegasi telaah awal dari {escape(del_by_name)}">'
                f'<i class="bi bi-person-gear"></i> Delegasi dari: {escape(del_by_name)}</span><br>'
            )
            action_btn = (
                f'<a href="{approve_url}" class="btn btn-sm btn-warning text-dark fw-semibold">'
                f'<i class="bi bi-journal-check"></i> Telaah Delegasi</a>'
            )
        elif active_del:
            del_to_name = active_del.delegated_to.get_full_name() or active_del.delegated_to.username
            step_badge = (
                f'<span class="badge bg-secondary me-1" title="Sedang ditelaah oleh staf {escape(del_to_name)}">'
                f'<i class="bi bi-hourglass-split"></i> Didelegasikan ke: {escape(del_to_name)}</span><br>'
            )
            action_btn = (
                f'<a href="{approve_url}" class="btn-action-view">'
                f'<i class="bi bi-eye"></i> Pantau / Aksi</a>'
            )
        elif completed_del:
            del_to_name = completed_del.delegated_to.get_full_name() or completed_del.delegated_to.username
            step_badge = (
                f'<span class="badge bg-info text-white me-1" title="Telaah staf ({escape(del_to_name)}) telah selesai. Siap dieksekusi.">'
                f'<i class="bi bi-check2-all"></i> Telaah Staf Selesai</span><br>'
            )
            action_btn = (
                f'<a href="{approve_url}" class="btn-action-review fw-semibold">'
                f'<i class="bi bi-check2-circle"></i> Eksekusi Approval</a>'
            )
        else:
            step_badge = ""
            action_btn = (
                f'<a href="{approve_url}" class="btn-action-review">'
                f'<i class="bi bi-check-circle"></i> Review</a>'
            )

        # Kontrak Toko stage and assigned formatting
        is_kontrak_toko = bool(sub.form_definition and sub.form_definition.slug == "permohonan-kontrak")
        if is_kontrak_toko and task.workflow_stage:
            s_order = task.workflow_stage.order
            tokens = list(sub.signing_tokens.all())
            latest_token = tokens[0] if tokens else None
            fd = sub.form_data or {}
            is_token_signed = (latest_token and latest_token.status == "signed") or bool(fd.get("ttd_toko_image"))

            if s_order == 1:
                step_val = (
                    '<span class="badge badge-status-menunggu"><span class="badge-status-dot"></span>Menunggu Review ASM</span>'
                    '<div class="text-muted" style="font-size: 11.5px; margin-top: 3px;">Step 1: Review SPK oleh ASM</div>'
                )
                assigned_val = escape(
                    (task.assigned_to.get_full_name() or task.assigned_to.username)
                    if task.assigned_to
                    else (task.assigned_group.name if task.assigned_group else "—")
                )
            elif s_order == 2:
                step_val = (
                    '<span class="badge badge-status-menunggu"><span class="badge-status-dot"></span>Menunggu Review Sales Support</span>'
                    '<div class="text-muted" style="font-size: 11.5px; margin-top: 3px;">Step 2: Review & Penomoran SPK</div>'
                )
                assigned_val = escape(
                    (task.assigned_to.get_full_name() or task.assigned_to.username)
                    if task.assigned_to
                    else (task.assigned_group.name if task.assigned_group else "—")
                )
            elif s_order == 3:
                step_val = (
                    '<span class="badge badge-status-menunggu"><span class="badge-status-dot"></span>Menunggu Review RSOM</span>'
                    '<div class="text-muted" style="font-size: 11.5px; margin-top: 3px;">Step 3: Review SPK oleh RSOM</div>'
                )
                assigned_val = escape(
                    (task.assigned_to.get_full_name() or task.assigned_to.username)
                    if task.assigned_to
                    else (task.assigned_group.name if task.assigned_group else "—")
                )
            elif s_order == 4:
                if not is_token_signed:
                    toko_name = fd.get("nama_toko") or fd.get("nama_pemilik") or ""
                    step_val = (
                        '<span class="badge badge-status-waiting-toko"><span class="badge-status-dot"></span>Menunggu TTD Mitra Toko</span>'
                        '<div class="text-muted" style="font-size: 11.5px; margin-top: 3px;">Step 4: Final Review & Approval</div>'
                    )
                    assigned_val = (
                        f'<span class="badge badge-status-waiting-toko px-2 py-1" style="font-size: 12px;">'
                        f'<i class="bi bi-shop me-1"></i>Mitra: {escape(toko_name or "Toko")}</span>'
                    )
                else:
                    step_val = (
                        '<span class="badge badge-status-direksi"><span class="badge-status-dot"></span>Menunggu Approval Direksi</span>'
                        '<div class="text-muted" style="font-size: 11.5px; margin-top: 3px;">Step 4: Final Review & Approval</div>'
                    )
                    assigned_val = escape(
                        (task.assigned_to.get_full_name() or task.assigned_to.username)
                        if task.assigned_to
                        else (task.assigned_group.name if task.assigned_group else "Direksi")
                    )
            else:
                step_val = step_badge + escape(stage_name)
                assigned_val = escape(
                    (task.assigned_to.get_full_name() or task.assigned_to.username)
                    if task.assigned_to
                    else (task.assigned_group.name if task.assigned_group else "—")
                )
        else:
            step_val = step_badge + escape(stage_name)
            assigned_val = escape(
                (task.assigned_to.get_full_name() or task.assigned_to.username)
                if task.assigned_to
                else (task.assigned_group.name if task.assigned_group else "—")
            )

        if can_push_row:
            push_url = reverse("forms_workflows:push_stage_notification", args=[sub.id])
            spk_label = escape((sub.form_data or {}).get("nomor_spk") or f"SPK #{sub.id}")
            toko_label = escape((sub.form_data or {}).get("nama_toko") or "Mitra Toko")
            cd_info = push_cooldown_map.get(sub.id) or {}
            cd_rem = int(cd_info.get("remaining_seconds") or 0)
            cd_until = escape(cd_info.get("cooldown_until") or "")
            cd_disabled = " disabled" if cd_rem > 0 else ""
            cd_label = f"Push ({cd_rem}s)" if cd_rem > 0 else "Push"
            push_btn = (
                f'<button type="button" class="btn btn-sm btn-outline-warning text-dark fw-semibold ms-1 js-btn-push-notif" '
                f'data-submission-id="{sub.id}" data-push-url="{push_url}" '
                f'data-spk="{spk_label}" data-toko="{toko_label}" '
                f'data-cooldown-remaining="{cd_rem}" data-cooldown-until="{cd_until}"'
                f'{cd_disabled} '
                f'title="Push Notifikasi pengingat ke PIC stage aktif">'
                f'<i class="bi bi-bell-fill"></i> {cd_label}</button>'
            )
            action_btn = f"{action_btn}{push_btn}"

        row = {
            "DT_RowId": f"row_{task.id}",
            "checkbox": (
                f'<input type="checkbox" name="submission_ids" value="{sub.id}" class="export-check" data-can-push="{"1" if can_push_row else "0"}">'
                if (can_exp or can_push_row)
                else ""
            ),
            "category": _cat_html(getattr(sub.form_definition, "category", None)),
            "actions": action_btn,
            "form": escape(_get_submission_doc_number_label(sub)),
            "submitter": escape(_submitter_label(sub)),
            "step_num": step_val,
            "assigned": assigned_val,
            "submitted_at": timezone.localtime(sub.submitted_at).strftime("%Y-%m-%d %H:%M")
            if sub.submitted_at
            else "—",
        }
        if extra_fields and sub.form_data:
            for ef in extra_fields:
                fn = ef["field_name"]
                row[fn] = escape(str(sub.form_data.get(fn, "") or "")) or "—"
        data.append(row)

    return JsonResponse(
        {
            "draw": draw,
            "recordsTotal": records_total,
            "recordsFiltered": records_filtered,
            "data": data,
        }
    )


# ---------------------------------------------------------------------------
# AJAX: my_submissions
# ---------------------------------------------------------------------------


@login_required
@require_http_methods(["GET", "POST"])
def my_submissions_ajax(request):
    """Server-side DataTables JSON for the user's own submissions."""
    draw, start, length, search, col_name, order_dir = _dt_params(request)
    params = request.POST if request.method == "POST" else request.GET
    category_slug = params.get("category", "").strip()
    form_slug = params.get("form", "").strip()

    _user_groups = request.user.groups.all()
    privileged_form_ids = (
        FormDefinition.objects.filter(
            models.Q(reviewer_groups__in=_user_groups)
            | models.Q(admin_groups__in=_user_groups)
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

    if category_slug:
        qs = qs.filter(form_definition__category__slug=category_slug)
    if form_slug:
        qs = qs.filter(form_definition__slug=form_slug)

    if search:
        qs = qs.filter(
            models.Q(form_definition__name__icontains=search)
            | models.Q(status__icontains=search)
            | models.Q(form_data__icontains=search)
            | _form_data_search_q(form_slug, search, field_prefix="form_data")
        )

    has_active_filter = bool(category_slug or form_slug or search)
    records_filtered = qs.count() if has_active_filter else records_total

    if col_name not in _MY_SUB_SORTABLE:
        col_name = "submitted_at"
    prefix = "" if order_dir == "asc" else "-"
    qs = qs.order_by(f"{prefix}{col_name}")

    # Extra form-field columns (only when a specific form is selected)
    extra_fields = []
    if form_slug:
        try:
            fd = FormDefinition.objects.get(slug=form_slug)
            extra_fields = list(
                FormField.objects.filter(form_definition=fd)
                .exclude(
                    field_type__in=[
                        "section",
                        "display_text",
                        "file",
                        "multifile",
                        "signature",
                    ]
                )
                .order_by("order")
                .values("field_name")
            )
        except FormDefinition.DoesNotExist:
            logger.debug(
                "FormDefinition not found when loading filter fields for submitted submissions list"
            )

    base_qs = qs.select_related("form_definition__category").prefetch_related(
        "form_definition__workflows",
        "signing_tokens",
        "approval_tasks",
    )
    if not form_slug:
        base_qs = base_qs.defer("form_data")
    page_qs = base_qs[start : start + length]

    data = []
    for sub in page_qs:
        wf = getattr(sub.form_definition, "workflow", None)
        can_exp = wf and wf.allow_bulk_export
        det_url = reverse("forms_workflows:submission_detail", args=[sub.id])
        cat = getattr(sub.form_definition, "category", None)

        actions_parts = [
            f'<a href="{det_url}" class="btn btn-sm btn-outline-primary">'
            f'<i class="bi bi-eye"></i> Detail</a>'
        ]
        if sub.status == "draft":
            submit_url = reverse(
                "forms_workflows:form_submit", args=[sub.form_definition.slug]
            )
            discard_url = reverse("forms_workflows:discard_draft", args=[sub.id])
            actions_parts.append(
                f'<a href="{submit_url}" class="btn btn-sm btn-outline-secondary">'
                f'<i class="bi bi-pencil"></i> Continue</a>'
            )
            actions_parts.append(
                f'<a href="{discard_url}" class="btn btn-sm btn-outline-danger">'
                f'<i class="bi bi-trash3"></i> Discard</a>'
            )
        if (
            sub.status in ("submitted", "pending_approval")
            and sub.form_definition.allow_withdrawal
        ):
            withdraw_url = reverse("forms_workflows:withdraw_submission", args=[sub.id])
            actions_parts.append(
                f'<a href="{withdraw_url}" class="btn btn-sm btn-outline-danger">'
                f'<i class="bi bi-x-circle"></i> Withdraw</a>'
            )
        if (
            sub.status in ("rejected", "withdrawn")
            and sub.form_definition.allow_resubmit
        ):
            resubmit_url = reverse("forms_workflows:resubmit_submission", args=[sub.id])
            actions_parts.append(
                f'<a href="{resubmit_url}" class="btn btn-sm btn-outline-info">'
                f'<i class="bi bi-arrow-repeat"></i> Resubmit</a>'
            )
        if sub.status == "needs_revision" and sub.submitter == request.user:
            revise_url = f"{reverse('forms_workflows:form_submit', args=[sub.form_definition.slug])}?revision_id={sub.id}"
            actions_parts.append(
                f'<a href="{revise_url}" class="btn btn-sm btn-warning fw-semibold">'
                f'<i class="bi bi-pencil-square"></i> Revisi</a>'
            )

        submitted_html = (
            timezone.localtime(sub.submitted_at).strftime("%Y-%m-%d %H:%M")
            if sub.submitted_at
            else '<em class="text-muted">Not submitted</em>'
        )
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
        if (
            sub.status == "needs_revision"
            and sub.form_definition
            and sub.form_definition.slug == "permohonan-kontrak"
            and latest_tok
            and latest_tok.status == "rejected"
            and not has_newer_internal_rev
        ):
            status_html = '<span class="badge bg-warning text-dark"><i class="bi bi-arrow-return-left me-1"></i>Revisi Diminta Toko</span>'
        else:
            status_html = _STATUS_BADGE.get(
                sub.status,
                f'<span class="badge bg-light text-dark">{escape(sub.status)}</span>',
            )

        row = {
            "DT_RowId": f"row_{sub.id}",
            "checkbox": (
                f'<input type="checkbox" name="submission_ids" value="{sub.id}" class="export-check">'
                if can_exp
                else ""
            ),
            "id": str(sub.id),
            "actions": " ".join(actions_parts),
            "category": _cat_html(cat),
            "form": escape(_get_submission_doc_number_label(sub)),
            "status": status_html,
            "submitted_at": submitted_html,
        }
        if extra_fields and sub.form_data:
            for ef in extra_fields:
                row[ef["field_name"]] = escape(
                    str(sub.form_data.get(ef["field_name"], ""))
                )
        data.append(row)

    return JsonResponse(
        {
            "draw": draw,
            "recordsTotal": records_total,
            "recordsFiltered": records_filtered,
            "data": data,
        }
    )


# ---------------------------------------------------------------------------
# Batch Import: Excel template download
# ---------------------------------------------------------------------------

#: Field types excluded from the batch import template (can't be filled via Excel)
_BATCH_EXCLUDED_TYPES = frozenset(
    ["section", "file", "multifile", "calculated", "spreadsheet", "signature"]
)

#: Field types that accept multiple values (pipe-separated in the Excel template)
_BATCH_MULTI_SELECT_TYPES = frozenset(["checkboxes", "multiselect", "multiselect_list"])


def _get_batch_fields(form_def):
    """Return the ordered queryset of FormFields eligible for batch import."""
    return (
        form_def.fields.filter(workflow_stage__isnull=True)
        .exclude(field_type__in=_BATCH_EXCLUDED_TYPES)
        .order_by("order", "field_name")
    )


def _parse_field_choices(field):
    """Return a list of (value, label) tuples for select/radio/checkbox fields."""
    choices_raw = field.choices
    if not choices_raw:
        return []
    if isinstance(choices_raw, list):
        result = []
        for item in choices_raw:
            if isinstance(item, dict):
                result.append((str(item.get("value", "")), str(item.get("label", ""))))
            else:
                result.append((str(item), str(item)))
        return result
    if isinstance(choices_raw, str):
        return [(c.strip(), c.strip()) for c in choices_raw.split(",") if c.strip()]
    return []


@login_required
def batch_template_download(request, slug):
    """Generate and download a dynamic Excel template for batch form submission.

    The workbook contains three sheets:
    - **Data** – one header row (field labels) with column widths and data-validation
      hints; users fill the rows below.  Required columns are marked with an asterisk.
    - **Instructions** – a human-readable guide explaining the file format and rules.
    - **Choices Reference** – for every select / radio / checkbox field the allowed
      values are listed so the user can copy them into the Data sheet.
    """
    try:
        import openpyxl
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter
    except ImportError:
        messages.error(
            request,
            "Excel generation requires the openpyxl package. "
            "Install it with: pip install openpyxl",
        )
        return redirect("forms_workflows:form_submit", slug=slug)

    form_def = get_object_or_404(FormDefinition, slug=slug, is_active=True)

    if not form_def.allow_batch_import:
        messages.error(request, "Batch import is not enabled for this form.")
        return redirect("forms_workflows:form_submit", slug=slug)

    if form_def.slug in RESTRICTED_INITIATOR_SLUGS and not user_can_initiate_form(request.user, form_def):
        return _render_kontrak_approver_only_forbidden(request, form_def)

    if not user_can_view_form(request.user, form_def) or not user_can_submit_form(
        request.user, form_def
    ):
        messages.error(request, "You don't have permission to access this form.")
        return redirect("forms_workflows:form_list")

    fields = list(_get_batch_fields(form_def))
    wb = openpyxl.Workbook()

    # ── Sheet 1: Data ───────────────────────────────────────────────────────
    ws_data = wb.active
    ws_data.title = "Data"

    header_fill_req = PatternFill("solid", fgColor="D32F2F")  # red – required
    header_fill_opt = PatternFill("solid", fgColor="1565C0")  # blue – optional
    header_font = Font(color="FFFFFF", bold=True, size=11)
    thin_side = Side(style="thin", color="AAAAAA")
    thin_border = Border(
        left=thin_side, right=thin_side, top=thin_side, bottom=thin_side
    )
    header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)

    choice_fields_with_choices = []  # collected for Choices Reference sheet

    for col_idx, field in enumerate(fields, start=1):
        is_req = field.required
        label = field.field_label
        header_text = f"{'* ' if is_req else ''}{label}\n({field.field_name})"

        cell = ws_data.cell(row=1, column=col_idx, value=header_text)
        cell.fill = header_fill_req if is_req else header_fill_opt
        cell.font = header_font
        cell.alignment = header_align
        cell.border = thin_border

        # Auto-size column (min 18, max 40 chars wide)
        col_width = max(18, min(40, len(label) + 4))
        ws_data.column_dimensions[get_column_letter(col_idx)].width = col_width

        choices = _parse_field_choices(field)
        if choices and field.field_type in (
            "select",
            "radio",
            "checkboxes",
            "multiselect",
            "multiselect_list",
        ):
            choice_fields_with_choices.append((field, choices, col_idx))

    # Freeze header row and set row height
    ws_data.freeze_panes = "A2"
    ws_data.row_dimensions[1].height = 40

    # ── Sheet 2: Instructions ───────────────────────────────────────────────
    ws_instr = wb.create_sheet("Instructions")
    instr_title_font = Font(bold=True, size=14, color="1565C0")
    instr_header_font = Font(bold=True, size=11)
    instr_lines = [
        ("Batch Import Instructions", instr_title_font),
        (f"Form: {form_def.name}", instr_header_font),
        ("", None),
        ("How to fill out the Data sheet:", instr_header_font),
        ("1. Fill in one submission per row starting from row 2.", None),
        (
            "2. Columns marked with * in RED are REQUIRED — you must provide a value.",
            None,
        ),
        ("3. BLUE columns are optional — you may leave them blank.", None),
        ("4. Date fields: use YYYY-MM-DD format (e.g. 2026-03-25).", None),
        ("5. Date-time fields: use YYYY-MM-DD HH:MM format.", None),
        ("6. Time fields: use HH:MM format (24-hour).", None),
        ("7. Checkbox (single) fields: enter TRUE or FALSE.", None),
        (
            "8. Multiple-select fields: separate values with a pipe character |  "
            "(e.g. Option A|Option B).",
            None,
        ),
        (
            "9. For select/radio/checkbox fields, see the 'Choices Reference' sheet "
            "for the exact allowed values — copy and paste them to avoid errors.",
            None,
        ),
        ("10. Do NOT modify the header row or add extra sheets.", None),
        ("11. File upload fields are not supported in batch import.", None),
        ("", None),
        (
            "After filling in the sheet, save the file and upload it on the form page.",
            None,
        ),
        (
            "Each row will be validated individually. A results summary will be displayed.",
            None,
        ),
        ("", None),
        (f"Generated: {timezone.now().strftime('%Y-%m-%d %H:%M')}", None),
    ]
    ws_instr.column_dimensions["A"].width = 80
    for row_idx, (text, font) in enumerate(instr_lines, start=1):
        cell = ws_instr.cell(row=row_idx, column=1, value=text)
        if font:
            cell.font = font
        cell.alignment = Alignment(wrap_text=True)

    # ── Sheet 3: Choices Reference ──────────────────────────────────────────
    ws_choices = wb.create_sheet("Choices Reference")
    ch_header_font = Font(bold=True, size=11, color="FFFFFF")
    ch_fill = PatternFill("solid", fgColor="37474F")
    ws_choices.column_dimensions["A"].width = 30
    ws_choices.column_dimensions["B"].width = 20
    ws_choices.column_dimensions["C"].width = 35

    # Header row
    for col_idx, heading in enumerate(
        ["Field Label", "Field Name", "Allowed Values (copy exactly)"], start=1
    ):
        hcell = ws_choices.cell(row=1, column=col_idx, value=heading)
        hcell.font = ch_header_font
        hcell.fill = ch_fill
        hcell.alignment = Alignment(horizontal="center")

    choices_row = 2
    for field, choices, _ in choice_fields_with_choices:
        choice_values = " | ".join(v for v, _ in choices)
        ws_choices.cell(row=choices_row, column=1, value=field.field_label)
        ws_choices.cell(row=choices_row, column=2, value=field.field_name)
        ws_choices.cell(row=choices_row, column=3, value=choice_values)
        choices_row += 1

    # ── Serve the workbook ──────────────────────────────────────────────────
    import io

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    safe_slug = slug.replace("-", "_")
    filename = f"batch_template_{safe_slug}.xlsx"
    response = HttpResponse(
        buffer.read(),
        content_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


# ---------------------------------------------------------------------------
# Batch Import: Upload and validate
# ---------------------------------------------------------------------------


@login_required
@require_http_methods(["POST"])
def batch_import_upload(request, slug):
    """Accept an uploaded batch import Excel file, validate every row against
    the form's rules (same as individual submission), and render a results page.

    Rows that pass validation are saved as submitted FormSubmissions (and their
    approval workflows started).  Rows with errors are reported back to the user
    with precise row/column references so they can correct and re-upload.
    """
    try:
        import openpyxl
    except ImportError:
        messages.error(
            request,
            "Excel processing requires the openpyxl package. "
            "Install it with: pip install openpyxl",
        )
        return redirect("forms_workflows:form_submit", slug=slug)

    form_def = get_object_or_404(FormDefinition, slug=slug, is_active=True)

    if not form_def.allow_batch_import:
        messages.error(request, "Batch import is not enabled for this form.")
        return redirect("forms_workflows:form_submit", slug=slug)

    if form_def.slug in RESTRICTED_INITIATOR_SLUGS and not user_can_initiate_form(request.user, form_def):
        return _render_kontrak_approver_only_forbidden(request, form_def)

    if not user_can_view_form(request.user, form_def) or not user_can_submit_form(
        request.user, form_def
    ):
        messages.error(request, "You don't have permission to submit this form.")
        return redirect("forms_workflows:form_list")

    uploaded_file = request.FILES.get("batch_file")
    if not uploaded_file:
        messages.error(request, "Please select an Excel file to upload.")
        return redirect("forms_workflows:form_submit", slug=slug)

    # ── Parse workbook ──────────────────────────────────────────────────────
    try:
        wb = openpyxl.load_workbook(uploaded_file, read_only=True, data_only=True)
    except Exception as exc:
        messages.error(request, f"Could not read Excel file: {exc}")
        return redirect("forms_workflows:form_submit", slug=slug)

    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if len(rows) < 2:
        messages.error(
            request,
            "The uploaded file has no data rows. "
            "Please fill in at least one row below the header.",
        )
        return redirect("forms_workflows:form_submit", slug=slug)

    # ── Map header columns to field names ───────────────────────────────────
    header_row = rows[0]
    eligible_fields = list(_get_batch_fields(form_def))
    field_by_name = {f.field_name: f for f in eligible_fields}

    # Build col_index → field_name mapping by parsing header text "(field_name)"
    import re as _re

    col_to_field = {}
    col_labels = {}  # col_index → human label for error display
    for col_idx, header_val in enumerate(header_row):
        if header_val is None:
            continue
        raw = str(header_val).strip()
        # Header format: "* Label\n(field_name)" or "Label\n(field_name)"
        match = _re.search(r"\((\w+)\)", raw)
        if match:
            fn = match.group(1)
            if fn in field_by_name:
                col_to_field[col_idx] = fn
                # Strip the asterisk/newline for a clean label
                label_clean = (
                    _re.sub(r"\([^)]+\)", "", raw).strip().lstrip("* ").strip()
                )
                col_labels[col_idx] = label_clean or fn

    if not col_to_field:
        messages.error(
            request,
            "No recognised field columns found. "
            "Please download and use the official batch template.",
        )
        return redirect("forms_workflows:form_submit", slug=slug)

    # ── Validate and submit each data row ───────────────────────────────────
    results = []  # list of dicts per row
    success_count = 0
    error_count = 0

    for data_row_idx, row in enumerate(rows[1:], start=2):
        # Skip completely empty rows
        if all(v is None or str(v).strip() == "" for v in row):
            continue

        # Build POST-like dict for DynamicForm
        post_data = {}
        for col_idx, field_name in col_to_field.items():
            raw_val = row[col_idx] if col_idx < len(row) else None
            field_obj = field_by_name[field_name]

            if raw_val is None or str(raw_val).strip() == "":
                cell_value = ""
            else:
                cell_value = str(raw_val).strip()

            if field_obj.field_type in _BATCH_MULTI_SELECT_TYPES:
                # Pipe-separated values → list
                post_data[field_name] = [
                    v.strip() for v in cell_value.split("|") if v.strip()
                ]
            elif field_obj.field_type == "checkbox":
                # Normalise TRUE/FALSE
                post_data[field_name] = (
                    "true" if cell_value.lower() in ("true", "yes", "1") else ""
                )
            else:
                post_data[field_name] = cell_value

        # Run through DynamicForm validation (no files for batch)
        form = DynamicForm(
            form_definition=form_def,
            user=request.user,
            data=post_data,
            files=None,
        )

        if form.is_valid() and form_def.slug == "pengajuan-biaya":
            m_val = str(form.cleaned_data.get("metode_pembayaran") or "").strip().lower()
            is_tunai_m = ("kas kecil" in m_val or "tunai" in m_val or "petty cash" in m_val or "cash" in m_val)
            if not is_tunai_m and not str(form.cleaned_data.get("nama_bank") or "").strip():
                form.add_error("nama_bank", "Nama Bank / Nomor Virtual Account wajib diisi untuk metode pembayaran ini.")
            if not request.user.is_superuser:
                ep_post = getattr(request.user, "employee_profile", None)
                u_branch = str(getattr(ep_post, "branch", "") or "").strip() if ep_post else ""
                if not u_branch:
                    form.add_error("cabang", "Akun Anda belum memiliki mapping Cabang pada profil karyawan. Silakan hubungi Administrator.")
                else:
                    sub_branch = str(form.cleaned_data.get("cabang") or "").strip()
                    if sub_branch and sub_branch.lower() != u_branch.lower():
                        form.add_error("cabang", f"Cabang harus sesuai dengan cabang akun Anda ({u_branch}).")
                    else:
                        form.cleaned_data["cabang"] = u_branch

        if form.is_valid():
            # Create and save the submission
            submission = FormSubmission(
                form_definition=form_def,
                submitter=request.user,
                submission_ip=get_client_ip(request),
                user_agent=request.META.get("HTTP_USER_AGENT", ""),
            )
            submission.form_data = {}
            submission.save()
            submission.form_data = serialize_form_data(
                form.cleaned_data, submission_id=submission.pk
            )
            if form_def.slug == "pengajuan-biaya":
                submission.form_data = _process_pengajuan_biaya_data(submission.form_data, submission.pk, request)
                submission.save(update_fields=["form_data"])
                ok_pic, err_pic = _validate_pengajuan_biaya_single_pic(submission)
                if not ok_pic:
                    messages.error(request, err_pic)
                    return redirect("forms_workflows:form_submit", slug=form_def.slug)
                ok_lim, err_lim = _validate_pengajuan_biaya_limit(submission)
                if not ok_lim:
                    messages.error(request, err_lim)
                    return redirect("forms_workflows:form_submit", slug=form_def.slug)
            elif form_def.slug == "release-credit-limit":
                submission.form_data = _process_release_credit_limit_data(submission.form_data, submission.pk, request, is_submit=True)
                submission.save(update_fields=["form_data"])

            submission.form_data = _re_evaluate_calculated_fields(
                submission.form_data, form_def
            )
            submission.status = "submitted"
            submission.submitted_at = timezone.now()
            submission.save()

            if form_def.slug == "permohonan-kontrak" and submission.submitter:
                FormSubmission.objects.filter(
                    form_definition=form_def,
                    submitter=submission.submitter,
                    status="draft",
                ).exclude(id=submission.id).delete()

            AuditLog.objects.create(
                action="submit",
                object_type="FormSubmission",
                object_id=submission.id,
                user=request.user,
                user_ip=get_client_ip(request),
                comments=f"Batch import — row {data_row_idx}",
            )
            create_approval_tasks(submission)

            success_count += 1
            results.append(
                {
                    "row": data_row_idx,
                    "status": "success",
                    "submission_id": submission.id,
                    "errors": [],
                }
            )
        else:
            error_count += 1
            # Build friendly error list with column references
            field_errors = []
            for field_name, error_list in form.errors.items():
                # Reverse-map field_name → column label
                col_label = field_name
                for ci, fn in col_to_field.items():
                    if fn == field_name:
                        col_label = col_labels.get(ci, field_name)
                        break
                for err in error_list:
                    field_errors.append(
                        {"column": col_label, "field_name": field_name, "message": err}
                    )
            results.append(
                {
                    "row": data_row_idx,
                    "status": "error",
                    "submission_id": None,
                    "errors": field_errors,
                }
            )

    return render(
        request,
        "django_forms_workflows/batch_import_result.html",
        {
            "form_def": form_def,
            "results": results,
            "success_count": success_count,
            "error_count": error_count,
            "total_count": success_count + error_count,
        },
    )


def create_approval_tasks(submission):
    """
    Create approval tasks based on workflow definition.

    This is a placeholder - the actual implementation should be in workflow_engine.py
    """
    try:
        from .conditions import extract_target_value

        if submission.form_data and isinstance(submission.form_data, dict):
            target_val = extract_target_value(submission.form_data)
            if target_val and submission.form_data.get("nilai_target") != target_val:
                submission.form_data["nilai_target"] = target_val
                submission.save(update_fields=["form_data"])

        from .workflow_engine import create_workflow_tasks

        create_workflow_tasks(submission)
    except ImportError:
        logger.warning("Workflow engine not available")
        # No approval needed, mark as approved
        submission.status = "approved"
        submission.completed_at = timezone.now()
        submission.save()


# ---------------------------------------------------------------------------
# Notification preferences
# ---------------------------------------------------------------------------


def _notification_rules_for_user(user):
    """Return NotificationRule queryset where ``user`` is a group-based recipient.

    Covers rules that target the user through:
      - ``notify_groups`` (explicit M2M with auth.Group), OR
      - ``notify_stage_groups`` + a ``StageApprovalGroup`` the user belongs to
        (stage-scoped rule), OR
      - ``notify_stage_groups`` + workflow-scoped rule (stage is null) where
        the user is in a ``StageApprovalGroup`` of *any* stage in that workflow.

    Dynamic-assignee, submitter, email-field, and static-email sources are
    excluded because they are contextual to a specific submission and not
    amenable to advance opt-out from a preferences page.
    """
    from .models import NotificationRule, StageApprovalGroup

    user_group_ids = list(user.groups.values_list("id", flat=True))
    if not user_group_ids:
        return NotificationRule.objects.none()

    stage_ids_for_user = list(
        StageApprovalGroup.objects.filter(group_id__in=user_group_ids).values_list(
            "stage_id", flat=True
        )
    )
    workflow_ids_for_user = list(
        StageApprovalGroup.objects.filter(group_id__in=user_group_ids).values_list(
            "stage__workflow_id", flat=True
        )
    )

    q = models.Q(notify_groups__in=user_group_ids)
    if stage_ids_for_user:
        q |= models.Q(notify_stage_groups=True, stage_id__in=stage_ids_for_user)
    if workflow_ids_for_user:
        q |= models.Q(
            notify_stage_groups=True,
            stage__isnull=True,
            workflow_id__in=workflow_ids_for_user,
        )

    return (
        NotificationRule.objects.filter(q)
        .select_related("workflow__form_definition", "stage")
        .distinct()
    )


# User-facing labels for the preferences page. The model's ``EVENT_TYPES``
# labels include admin-oriented parentheticals (e.g. "Workflow Approved
# (final decision)") that make sense when building rules but are noisy for
# end users managing their own preferences.
_FRIENDLY_EVENT_LABELS: dict = {
    "submission_received": "Submission Received",
    "approval_request": "Approval Request",
    "stage_decision": "Stage Decision",
    "workflow_approved": "Workflow Approved",
    "workflow_denied": "Workflow Denied",
    "form_withdrawn": "Form Withdrawn",
    "approval_reminder": "Approval Reminder",
    "escalation": "Escalation",
}


@login_required
def notification_preferences(request):
    """Show the signed-in user every NotificationRule they would receive and
    let them mute or unmute each one. Per-rule granularity.
    """
    from .models import UserNotificationPreference

    rules = _notification_rules_for_user(request.user)

    if request.method == "POST":
        # Expected POST payload: list of rule ids under ``muted_rules``
        # (checked boxes). Anything missing from the payload but present in
        # the user's eligible rules is treated as "subscribed" (record deleted).
        eligible_ids = set(rules.values_list("id", flat=True))
        posted_muted_ids = {
            int(v) for v in request.POST.getlist("muted_rules") if v.isdigit()
        }
        # Only act on rules the user is actually eligible for — prevents a
        # crafted POST from muting arbitrary rules.
        muted_ids = posted_muted_ids & eligible_ids
        unmuted_ids = eligible_ids - muted_ids

        for rule_id in muted_ids:
            UserNotificationPreference.objects.update_or_create(
                user=request.user,
                rule_id=rule_id,
                defaults={"muted": True},
            )
        if unmuted_ids:
            UserNotificationPreference.objects.filter(
                user=request.user,
                rule_id__in=unmuted_ids,
            ).delete()

        messages.success(request, "Notification preferences updated.")
        return redirect("forms_workflows:notification_preferences")

    muted_rule_ids = set(
        request.user.notification_preferences.filter(muted=True).values_list(
            "rule_id", flat=True
        )
    )

    # Group for display: workflow → list of rules.
    grouped: dict = {}
    for rule in rules:
        key = rule.workflow_id
        bucket = grouped.setdefault(
            key,
            {
                "workflow": rule.workflow,
                "form_name": rule.workflow.form_definition.name
                if rule.workflow.form_definition_id
                else "(no form)",
                "rules": [],
            },
        )
        bucket["rules"].append(
            {
                "rule": rule,
                "muted": rule.id in muted_rule_ids,
                "reason": _rule_delivery_reason(rule, request.user),
                "event_label": _FRIENDLY_EVENT_LABELS.get(
                    rule.event, rule.get_event_display()
                ),
            }
        )

    groups_list = sorted(grouped.values(), key=lambda b: b["form_name"].lower())

    return render(
        request,
        "django_forms_workflows/notification_preferences.html",
        {
            "workflow_groups": groups_list,
            "total_rules": sum(len(b["rules"]) for b in groups_list),
            "muted_count": len(muted_rule_ids),
        },
    )


def _rule_delivery_reason(rule, user):
    """Short human-readable explanation of *why* ``user`` would receive ``rule``.

    Used in the preferences UI so the user understands which group membership
    or assignment is triggering delivery.
    """
    from .models import StageApprovalGroup

    reasons: list[str] = []

    user_group_ids = set(user.groups.values_list("id", flat=True))
    rule_group_ids = set(rule.notify_groups.values_list("id", flat=True))
    overlap = user_group_ids & rule_group_ids
    if overlap:
        names = list(user.groups.filter(id__in=overlap).values_list("name", flat=True))
        reasons.append("Member of group: " + ", ".join(names))

    if rule.notify_stage_groups:
        if rule.stage_id:
            stage_group_ids = set(
                StageApprovalGroup.objects.filter(stage_id=rule.stage_id).values_list(
                    "group_id", flat=True
                )
            )
            common = stage_group_ids & user_group_ids
            if common:
                names = list(
                    user.groups.filter(id__in=common).values_list("name", flat=True)
                )
                reasons.append(
                    f"Approver for stage “{rule.stage.name}” via: " + ", ".join(names)
                )
        else:
            stage_group_ids = set(
                StageApprovalGroup.objects.filter(
                    stage__workflow_id=rule.workflow_id
                ).values_list("group_id", flat=True)
            )
            common = stage_group_ids & user_group_ids
            if common:
                names = list(
                    user.groups.filter(id__in=common).values_list("name", flat=True)
                )
                reasons.append("Approver in this workflow via: " + ", ".join(names))

    return " · ".join(reasons) if reasons else "—"


from django.views.decorators.http import require_POST


@login_required
@require_POST
def retry_ematerai_stamping(request, submission_id):
    """Manually trigger or retry e-Meterai stamping for an approved SPK submission (Non-blocking / Asynchronous)."""
    submission = get_object_or_404(FormSubmission, id=submission_id)

    if _is_manual_contract_flow(submission):
        messages.info(
            request,
            "Pengajuan Alur Manual (Offline) menggunakan dokumen kontrak unggahan dan tidak memerlukan pembubuhan e-Meterai otomatis.",
        )
        return redirect("forms_workflows:submission_detail", submission_id=submission.id)

    if not user_can_manage_ematerai(request.user, submission):
        messages.error(request, "Anda tidak memiliki wewenang untuk mengelola atau membubuhkan e-Meterai.")
        return HttpResponseForbidden("Forbidden: Akses e-Meterai terbatas untuk Sales Support dan Administrator.")

    if submission.status != "approved":
        messages.error(
            request,
            "e-Meterai hanya dapat dibubuhkan setelah dokumen SPK disetujui penuh oleh Direksi (Status: Approved)."
        )
        referer = request.META.get("HTTP_REFERER")
        if referer and ("approve" in referer or "submissions" in referer):
            return redirect(referer)
        return redirect("forms_workflows:submission_detail", submission_id=submission.id)

    from .models import StampedContractDocument
    from .services.ematerai import EMeteraiService

    # Cegah double submission jika proses latar belakang sedang berjalan
    stamped_doc = getattr(submission, "stamped_document", None)
    if stamped_doc and stamped_doc.status in ("pending", "in_progress"):
        messages.warning(
            request,
            "Pembubuhan e-Meterai sedang diproses di latar belakang. Silakan tunggu beberapa saat dan muat ulang halaman."
        )
        referer = request.META.get("HTTP_REFERER")
        if referer and ("approve" in referer or "submissions" in referer):
            return redirect(referer)
        return redirect("forms_workflows:submission_detail", submission_id=submission.id)

    # Reset status ke "pending" dan bersihkan pesan error sebelumnya,
    # sambil tetap mempertahankan provider_document_id agar fitur Direct Download Recovery (0 kuota) tetap bekerja
    if not stamped_doc:
        stamped_doc, _ = StampedContractDocument.objects.get_or_create(
            submission=submission,
            defaults={"status": "pending", "provider": getattr(settings, "EMATERAI_PROVIDER", "mock")},
        )
    stamped_doc.status = "pending"
    stamped_doc.error_message = ""
    stamped_doc.save(update_fields=["status", "error_message", "updated_at"])

    # Jalankan proses pembubuhan & unduhan di background thread non-blocking
    EMeteraiService.stamp_submission_async(
        submission_id=submission.id,
        force_retry=True,
        user_id=request.user.id,
    )

    messages.info(
        request,
        "Permintaan pembubuhan e-Meterai sedang diproses di latar belakang. Halaman akan memperbarui status secara otomatis saat selesai."
    )

    referer = request.META.get("HTTP_REFERER")
    if referer and ("approve" in referer or "submissions" in referer):
        return redirect(referer)
    return redirect("forms_workflows:submission_detail", submission_id=submission.id)




@login_required
@xframe_options_sameorigin
def download_managed_file(request, file_id):
    """
    Download a managed file uploaded during workflow.
    
    Security:
    - User must be authenticated
    - User must have access to the submission (submitter, approver, or admin)
    """
    from .models import ManagedFile
    
    # Get the managed file
    managed_file = get_object_or_404(ManagedFile, id=file_id)
    submission = managed_file.submission
    
    # Check access permissions
    user = request.user
    has_access = False
    
    # Check if user is the submitter
    if submission.submitter == user:
        has_access = True
    
    # Check if user is a superuser
    if user.is_superuser:
        has_access = True
    
    # Check if user has approval tasks for this submission
    if not has_access:
        user_group_ids = set(user.groups.values_list("id", flat=True))
        has_approval_task = ApprovalTask.objects.filter(
            submission=submission,
        ).filter(
            models.Q(assigned_to=user) |
            models.Q(assigned_group_id__in=user_group_ids)
        ).exists()
        if has_approval_task:
            has_access = True
    
    # Check if user can view the form
    if not has_access:
        if user_can_view_form(user, submission.form_definition):
            has_access = True
    
    if not has_access:
        return HttpResponseForbidden("Anda tidak memiliki izin untuk mengunduh file ini.")
    
    # Get the file from storage
    try:
        file_obj = default_storage.open(managed_file.file_path, 'rb')
    except FileNotFoundError:
        raise Http404("File tidak ditemukan di storage.")
    
    # Determine content type accurately (supporting inline PDF / image preview)
    lower_name = (managed_file.original_filename or "").lower()
    guessed_type = mimetypes.guess_type(managed_file.original_filename or "")[0]
    if lower_name.endswith(".pdf"):
        guessed_type = "application/pdf"
    elif lower_name.endswith((".jpg", ".jpeg")):
        guessed_type = "image/jpeg"
    elif lower_name.endswith(".png"):
        guessed_type = "image/png"

    stored_mime = (managed_file.mime_type or "").strip()
    if stored_mime and stored_mime != "application/octet-stream":
        content_type = stored_mime
    else:
        content_type = guessed_type or "application/octet-stream"

    is_inline = str(request.GET.get("inline", "")).lower() in ("1", "true", "yes") or str(
        request.GET.get("preview", "")
    ).lower() in ("1", "true", "yes")

    # Create response (inline for embedded live preview, attachment for explicit download)
    response = FileResponse(
        file_obj,
        as_attachment=not is_inline,
        filename=managed_file.original_filename,
        content_type=content_type,
    )

    if not is_inline:
        AuditLog.objects.create(
            action="download",
            object_type="ManagedFile",
            object_id=managed_file.id,
            user=user,
            user_ip=get_client_ip(request),
            comments=f"Downloaded file: {managed_file.original_filename}",
        )

    return response


@login_required
def user_profile(request):
    """Halaman Profil Saya: pembaruan data akun (nama, email) & ubah password."""
    from django.contrib.auth import get_user_model, update_session_auth_hash
    from django.contrib.auth.forms import PasswordChangeForm
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email

    user = request.user
    UserModel = get_user_model()
    password_form = PasswordChangeForm(user)

    if request.method == "POST":
        action = request.POST.get("action", "").strip()
        if action == "update_profile":
            first_name = request.POST.get("first_name", "").strip()
            last_name = request.POST.get("last_name", "").strip()
            email = request.POST.get("email", "").strip()

            if email:
                try:
                    validate_email(email)
                except ValidationError:
                    messages.error(request, "Format alamat email tidak valid.")
                    return redirect("forms_workflows:user_profile")

                if (
                    UserModel.objects.filter(email__iexact=email)
                    .exclude(pk=user.pk)
                    .exists()
                ):
                    messages.error(
                        request, "Email tersebut sudah digunakan oleh akun lain."
                    )
                    return redirect("forms_workflows:user_profile")

            user.first_name = first_name
            user.last_name = last_name
            user.email = email
            user.save(update_fields=["first_name", "last_name", "email"])
            messages.success(request, "Informasi profil berhasil diperbarui.")
            return redirect("forms_workflows:user_profile")

        elif action == "change_password":
            password_form = PasswordChangeForm(user, request.POST)
            if password_form.is_valid():
                updated_user = password_form.save()
                update_session_auth_hash(request, updated_user)
                messages.success(request, "Password berhasil diubah.")
                return redirect("forms_workflows:user_profile")
            else:
                messages.error(
                    request,
                    "Gagal mengubah password. Periksa kembali isian di bawah ini.",
                )

    forms_profile = getattr(user, "forms_profile", None)
    user_groups = list(user.groups.values_list("name", flat=True))
    return render(
        request,
        "django_forms_workflows/user_profile.html",
        {
            "password_form": password_form,
            "forms_profile": forms_profile,
            "user_groups": user_groups,
        },
    )
