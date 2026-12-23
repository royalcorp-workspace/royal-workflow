"""
Context processors for django_forms_workflows.
"""

from django.conf import settings
from django.core.cache import cache
from django.db.models import Q


def get_request_user_groups(request):
    """Memoize user groups, sorted group IDs, and group names on request."""
    cached = getattr(request, "_rw_user_groups_bundle", None)
    if cached is not None:
        return cached

    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        bundle = ([], (), set())
    else:
        groups = list(user.groups.all())
        group_ids = tuple(sorted(g.id for g in groups))
        group_names = {g.name for g in groups}
        bundle = (groups, group_ids, group_names)

    request._rw_user_groups_bundle = bundle
    return bundle


def forms_workflows(request):
    """
    Inject package-level settings into every template context.

    Adds:
        site_name (str): Human-readable name of the site, used in page
            titles, the navbar brand, and the footer.  Configured via::

                FORMS_WORKFLOWS = {
                    'SITE_NAME': 'My Organisation Workflows',
                    ...
                }

            Defaults to ``"Django Forms Workflows"`` when not set.

        user_is_approver (bool): True when the current user is superuser/staff
            or has ever been assigned an ApprovalTask (directly or via a
            group).  Used to gate the Approvals nav link so it is only shown
            to users who have an approver role.
    """
    fw_settings = getattr(settings, "FORMS_WORKFLOWS", {})

    user_is_approver = False
    user_can_access_dashboard = False
    sidebar_categories = []
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        user_groups, user_group_ids, user_group_names = get_request_user_groups(request)
        from .models import ApprovalTask, GroupMenuConfig, StageApprovalGroup

        menu_configs = list(
            GroupMenuConfig.objects.filter(group_id__in=user_group_ids).prefetch_related(
                "allowed_categories", "allowed_forms"
            )
        )
        explicit_approval_vals = [
            mc.can_access_approvals
            for mc in menu_configs
            if mc.can_access_approvals is not None
        ]
        explicit_cat_ids = {
            cat.id
            for mc in menu_configs
            for cat in mc.allowed_categories.all()
        }
        explicit_form_ids = {
            frm.id
            for mc in menu_configs
            for frm in mc.allowed_forms.all()
        }

        if user.is_superuser:
            user_is_approver = True
            user_can_access_dashboard = True
        else:
            user_can_access_dashboard = any(mc.can_access_dashboard for mc in menu_configs)

            if True in explicit_approval_vals:
                user_is_approver = True
            elif explicit_approval_vals and all(v is False for v in explicit_approval_vals):
                user_is_approver = False
            else:
                # Roles that are strictly Pemohon / Submitter (no managerial approval authority)
                is_only_kasir = (
                    "Kasir Cabang (Pemohon)" in user_group_names
                    and not user_group_names.intersection({
                        "Sales Area Manager",
                        "Branch Manager",
                        "Atasan Cabang (Manager Cabang)",
                        "Area Sales Manager (L1)",
                        "PIC Pusat (Operasional & Umum)",
                        "Atasan PIC Pusat (Head of Division)",
                        "General Manager Sales",
                        "Finance (Transfer & Pencairan)",
                        "Finance (Verifikasi Realisasi Closing)",
                        "Regional Sales Operation Manager (L2)",
                        "Direksi",
                    })
                )

                if is_only_kasir:
                    user_is_approver = False
                elif user.is_staff and not is_only_kasir:
                    user_is_approver = True
                else:
                    user_is_approver = (
                        ApprovalTask.objects.filter(
                            Q(assigned_to=user) | Q(assigned_group__in=user_groups)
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

        sidebar_ver = cache.get("rw:sidebar_version", 1)
        sidebar_cache_key = (
            f"rw:sidebar:v6:{sidebar_ver}:{user.id}:{int(user.is_superuser)}:"
            f"{int(user.is_staff)}:{','.join(map(str, user_group_ids))}"
        )
        cached_sidebar = cache.get(sidebar_cache_key)
        if cached_sidebar is not None:
            sidebar_categories = cached_sidebar
        else:
            try:
                from .models import FormCategory, FormDefinition
                from django.urls import reverse

                from .utils import (
                    RESTRICTED_INITIATOR_SLUGS,
                    user_can_access_category,
                    user_can_initiate_form,
                )

                # Fetch active forms accessible to the user
                if user.is_superuser:
                    forms_qs = (
                        FormDefinition.objects.filter(is_active=True)
                        .select_related("category")
                        .order_by("category__order", "category__name", "name")
                    )
                elif explicit_form_ids:
                    forms_qs = (
                        FormDefinition.objects.filter(
                            is_active=True, id__in=explicit_form_ids
                        )
                        .select_related("category")
                        .order_by("category__order", "category__name", "name")
                    )
                    if explicit_cat_ids:
                        forms_qs = forms_qs.filter(category_id__in=explicit_cat_ids)
                else:
                    access_filter = (
                        # 1. Standard submit or view access
                        Q(submit_groups__in=user_groups)
                        | Q(view_groups__in=user_groups)
                        # 2. Reviewer or Admin groups access
                        | Q(reviewer_groups__in=user_groups)
                        | Q(admin_groups__in=user_groups)
                        # 3. Workflow stage approver group access
                        | Q(workflows__stages__approval_groups__in=user_groups)
                        # 4. User has submitted or has pending/historical approval tasks
                        | Q(submissions__submitter=user)
                        | Q(submissions__approval_tasks__assigned_to=user)
                        | Q(submissions__approval_tasks__assigned_group__in=user_groups)
                        # 5. Publicly open form (both view and submit are unrestricted)
                        | (Q(view_groups__isnull=True) & Q(submit_groups__isnull=True))
                    )

                    forms_qs = (
                        FormDefinition.objects.filter(is_active=True)
                        .filter(access_filter)
                        .select_related("category")
                        .distinct()
                        .order_by("category__order", "category__name", "name")
                    )
                    if explicit_cat_ids:
                        forms_qs = forms_qs.filter(category_id__in=explicit_cat_ids)

                cat_map = {}
                for form in forms_qs:
                    if not user.is_superuser:
                        if form.id not in explicit_form_ids:
                            if (
                                form.category_id
                                and form.category_id not in explicit_cat_ids
                                and not user_can_access_category(user, form.category)
                            ):
                                continue
                            if form.slug in RESTRICTED_INITIATOR_SLUGS and not user_can_initiate_form(user, form):
                                continue

                    cat = form.category
                    cat_key = cat.id if cat else 0
                    if cat_key not in cat_map:
                        cat_name = cat.name if cat else "General"
                        if "sales" in cat_name.lower():
                            cat_name = "Sales & Marketing"
                        cat_map[cat_key] = {
                            "category": cat,
                            "category_name": cat_name,
                            "forms": [],
                        }

                    try:
                        hub_url = reverse("forms_workflows:form_submission_hub", kwargs={"slug": form.slug})
                    except Exception:
                        hub_url = f"/forms/{form.slug}/"

                    cat_map[cat_key]["forms"].append({
                        "slug": form.slug,
                        "name": form.name,
                        "hub_url": hub_url,
                    })

                sidebar_categories = [c for c in cat_map.values() if c.get("forms")]
                cache.set(sidebar_cache_key, sidebar_categories, 60)
            except Exception:
                sidebar_categories = []

    return {
        "site_name": fw_settings.get("SITE_NAME", "Django Forms Workflows"),
        "user_is_approver": user_is_approver,
        "user_can_access_dashboard": user_can_access_dashboard,
        "sidebar_categories": sidebar_categories,
    }
