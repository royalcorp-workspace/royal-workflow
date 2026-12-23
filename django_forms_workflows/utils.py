"""
Utility functions for django-forms-workflows.

Provides helper functions for permissions, LDAP integration, and workflow logic.
"""

import logging
import re

from django.contrib.auth.models import User
from django.db import models

from .models import FormDefinition, FormSubmission

logger = logging.getLogger(__name__)


def user_can_access_category(user, category) -> bool:
    """Return True if the user satisfies every allowed_groups restriction in the
    category's ancestor chain.

    Mirrors the hierarchy logic in ``_get_accessible_category_pks`` (views.py):
    a category with no ``allowed_groups`` of its own inherits its parent's
    restriction; a root category with no groups is open to all authenticated users.
    """
    cat = category
    while cat is not None:
        try:
            allowed = cat.allowed_groups.all()
            if allowed.exists():
                in_allowed_groups = user.groups.filter(id__in=allowed).exists()
                in_menu_config = cat.group_menu_configs.filter(
                    group__in=user.groups.all()
                ).exists()
                if not in_allowed_groups and not in_menu_config:
                    return False
        except Exception:
            logger.debug("Could not check category allowed_groups", exc_info=True)
        cat = cat.parent if getattr(cat, "parent_id", None) else None
    return True


_RCL_BLOCKED_APPROVER_GROUPS = frozenset({
    "Accounting",
    "Accounting Cabang",
    "Finance Accounting Tax",
    "Finance And Accounting",
    "Finance",
    "Finance Team",
    "Finance (Transfer & Pencairan)",
    "Finance (Verifikasi Realisasi Closing)",
    "Sales Area Manager",
    "Branch Manager",
    "Area Sales Manager (L1)",
    "Sales National Manager",
    "Regional Sales Operation Manager (L2)",
    "General Manager Sales",
    "Commercial Director",
    "Direksi",
    "Legal Team",
    "PIC Pusat (Operasional & Umum)",
    "PIC Operasional & Umum Pusat",
    "Atasan PIC Pusat (Head of Division)",
    "Atasan Cabang (Manager Cabang)",
})

_RCL_INITIATOR_GROUPS = frozenset({
    "Sales Staff",
    "Promotor",
    "Sales Support",
})


def user_can_initiate_kontrak_toko(user, form_def: FormDefinition = None) -> bool:
    """Return True strictly if user is an authorized submitter/initiator for Kontrak Toko.

    Note: ``user.is_staff`` does NOT bypass ``submit_groups`` here because manager/approver
    accounts (ASM, GM, Legal, Finance) carry ``is_staff=True`` without initiator rights.
    Only ``is_superuser``, ``admin_groups``, or explicit ``submit_groups`` members qualify.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True

    user_group_ids = list(user.groups.values_list("id", flat=True))
    if form_def is not None:
        try:
            if form_def.admin_groups.filter(id__in=user_group_ids).exists():
                return True
        except Exception:
            pass

        try:
            has_submit_groups = form_def.submit_groups.exists()
        except Exception:
            has_submit_groups = False

        if has_submit_groups:
            if not form_def.submit_groups.filter(id__in=user_group_ids).exists():
                return False

        if getattr(form_def, "category_id", None):
            try:
                if not user_can_access_category(user, form_def.category):
                    return False
            except Exception:
                pass
    else:
        user_group_names = set(user.groups.values_list("name", flat=True))
        if not (user_group_names & {"Sales Staff", "Sales Support"}):
            return False

    return True


def user_can_initiate_rcl(user, form_def: FormDefinition = None) -> bool:
    """Return True strictly if user is an authorized submitter/initiator for Release Credit Limit.

    Rules:
    - ``is_superuser`` and explicit ``admin_groups`` are always allowed.
    - ``is_staff`` does NOT bypass ``submit_groups``.
    - Accounts belonging to any Accounting/Finance/Approver group (including hybrid
      ``Accounting`` + ``Sales Support`` accounts) are blocked from initiating RCL.
    - Pure ``Sales Staff``, ``Promotor``, and ``Sales Support`` accounts are allowed
      (subject to ``submit_groups`` and category ``allowed_groups``).
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True

    user_group_ids = list(user.groups.values_list("id", flat=True))
    user_group_names = set(user.groups.values_list("name", flat=True))

    if form_def is not None:
        try:
            if form_def.admin_groups.filter(id__in=user_group_ids).exists():
                return True
        except Exception:
            pass

    if user_group_names & _RCL_BLOCKED_APPROVER_GROUPS:
        return False

    if not (user_group_names & _RCL_INITIATOR_GROUPS):
        return False

    if form_def is not None:
        try:
            if form_def.submit_groups.exists():
                if not form_def.submit_groups.filter(id__in=user_group_ids).exists():
                    return False
        except Exception:
            pass

        if getattr(form_def, "category_id", None):
            try:
                if not user_can_access_category(user, form_def.category):
                    return False
            except Exception:
                pass

    return True


RESTRICTED_INITIATOR_SLUGS = (
    "permohonan-kontrak",
    "release-credit-limit",
    "pengajuan-biaya",
)

_BIAYA_BLOCKED_APPROVER_GROUPS = frozenset({
    "Atasan Cabang (Manager Cabang)",
    "PIC Pusat (Operasional & Umum)",
    "PIC Operasional & Umum Pusat",
    "Atasan PIC Pusat (Head of Division)",
    "Finance",
    "Finance Team",
    "Finance (Transfer & Pencairan)",
    "Finance (Verifikasi Realisasi Closing)",
    "Finance Accounting Tax",
    "Finance And Accounting",
    "Accounting",
    "Accounting Cabang",
    "Sales Area Manager",
    "Branch Manager",
    "Area Sales Manager (L1)",
    "Sales National Manager",
    "Regional Sales Operation Manager (L2)",
    "General Manager Sales",
    "Commercial Director",
    "Direksi",
    "Legal Team",
})

_BIAYA_INITIATOR_GROUPS = frozenset({
    "Kasir Cabang (Pemohon)",
})


def user_can_initiate_pengajuan_biaya(user, form_def: FormDefinition = None) -> bool:
    """Return True strictly if user is an authorized submitter/initiator for Pengajuan Biaya.

    Rules (Option A):
    - ``is_superuser`` and explicit ``admin_groups`` are always allowed.
    - ``is_staff`` does NOT bypass ``submit_groups`` or category restrictions.
    - All internal & cross-module approvers (ASM, PIC Pusat, Head of Division,
      Finance, GM, Sales, Legal, etc.) are blocked from initiating new requests.
    - Only ``Kasir Cabang (Pemohon)`` (plus ``submit_groups`` & category
      ``allowed_groups``) may initiate Pengajuan Biaya.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True

    user_group_ids = list(user.groups.values_list("id", flat=True))
    user_group_names = set(user.groups.values_list("name", flat=True))

    if form_def is not None:
        try:
            if form_def.admin_groups.filter(id__in=user_group_ids).exists():
                return True
        except Exception:
            pass

    if user_group_names & _BIAYA_BLOCKED_APPROVER_GROUPS:
        return False

    if not (user_group_names & _BIAYA_INITIATOR_GROUPS):
        return False

    if form_def is not None:
        try:
            if form_def.submit_groups.exists():
                if not form_def.submit_groups.filter(id__in=user_group_ids).exists():
                    return False
        except Exception:
            pass

        if getattr(form_def, "category_id", None):
            try:
                if not user_can_access_category(user, form_def.category):
                    return False
            except Exception:
                pass

    return True


def user_can_initiate_form(user, form_def: FormDefinition) -> bool:
    """Single source of truth for whether a user may initiate/view-hub for a form."""
    slug = getattr(form_def, "slug", "")
    if slug == "permohonan-kontrak":
        return user_can_initiate_kontrak_toko(user, form_def)
    if slug == "release-credit-limit":
        return user_can_initiate_rcl(user, form_def)
    if slug == "pengajuan-biaya":
        return user_can_initiate_pengajuan_biaya(user, form_def)
    return user_can_submit_form(user, form_def)


def user_can_submit_form(user, form_def: FormDefinition) -> bool:
    """Return True if the user is allowed to submit the given form.

    Rules (applied in order):
    0. Anonymous users may submit public forms (requires_login=False).
    1. For ``permohonan-kontrak``, ``release-credit-limit``, and ``pengajuan-biaya``,
       delegate strictly to their dedicated initiator helpers.
    2. Superusers and staff bypass restrictions for other forms.
    3. The user must satisfy the form-level ``submit_groups`` restriction (if any).
    4. The user must satisfy the category-level ``allowed_groups`` restriction for
       every ancestor of the form's category (same hierarchy logic as the form
       list view).  This prevents bypassing category gates by knowing the URL.
    """
    # Anonymous users can only submit public forms
    if user is None or not getattr(user, "is_authenticated", False):
        return not form_def.requires_login

    slug = getattr(form_def, "slug", "")
    if slug == "permohonan-kontrak":
        return user_can_initiate_kontrak_toko(user, form_def)
    if slug == "release-credit-limit":
        return user_can_initiate_rcl(user, form_def)
    if slug == "pengajuan-biaya":
        return user_can_initiate_pengajuan_biaya(user, form_def)

    if getattr(user, "is_superuser", False) or getattr(user, "is_staff", False):
        return True

    # --- form-level: submit_groups ---
    try:
        has_groups = form_def.submit_groups.exists()
    except Exception:
        has_groups = False

    if has_groups:
        user_group_ids = user.groups.values_list("id", flat=True)
        if not form_def.submit_groups.filter(id__in=user_group_ids).exists():
            return False

    # --- category-level: allowed_groups hierarchy ---
    if getattr(form_def, "category_id", None):
        try:
            if not user_can_access_category(user, form_def.category):
                return False
        except Exception:
            logger.debug(
                "Could not check form submit_groups or category hierarchy",
                exc_info=True,
            )

    return True


def user_can_approve(user: User, submission: FormSubmission) -> bool:
    """Return True if the user can approve the given submission.

    Rules:
    - Superusers can approve anything
    - If there is a task assigned directly to the user, they can approve
    - If there is a task assigned to one of the user's groups, they can approve
    """
    if getattr(user, "is_superuser", False):
        return True

    user_groups = user.groups.all()
    if getattr(getattr(submission, "form_definition", None), "slug", "") == "release-credit-limit":
        from .services.release_credit_limit_workflow import is_rcl_user_branch_eligible

        matching_tasks = submission.approval_tasks.select_related("workflow_stage").filter(
            models.Q(assigned_to=user) | models.Q(assigned_group__in=user_groups)
        )
        for t in matching_tasks:
            if t.assigned_to_id == user.id:
                return True
            s_order = (
                t.workflow_stage.order
                if t.workflow_stage_id and t.workflow_stage
                else t.stage_number
            )
            if is_rcl_user_branch_eligible(user, submission, s_order):
                return True
        return False

    return submission.approval_tasks.filter(
        models.Q(assigned_to=user) | models.Q(assigned_group__in=user_groups)
    ).exists()


def get_ldap_attribute(user, attr_name: str, ldap_attr_name: str = None) -> str:
    """
    Get LDAP attribute for a user.

    Args:
        user: Django User object
        attr_name: Name of the attribute to retrieve (for logging)
        ldap_attr_name: Actual LDAP attribute name (defaults to attr_name)

    Returns:
        String value of the attribute or empty string if not found
    """
    if not user:
        return ""

    ldap_attr_name = ldap_attr_name or attr_name

    # Try to get LDAP attributes from user object
    # These would be populated by django-auth-ldap
    ldap_user = getattr(user, "ldap_user", None)
    if ldap_user:
        try:
            attrs = ldap_user.attrs

            # Common LDAP attribute mappings
            attr_map = {
                "department": "department",
                "title": "title",
                "manager": "manager",
                "phone": "telephoneNumber",
                "employee_id": "employeeNumber",
                "email": "mail",
                "first_name": "givenName",
                "last_name": "sn",
                "display_name": "displayName",
            }

            # Use mapping if available, otherwise use provided name
            ldap_attr = attr_map.get(ldap_attr_name, ldap_attr_name)

            if ldap_attr in attrs:
                value = attrs[ldap_attr]
                # LDAP attributes are often lists
                if isinstance(value, list) and value:
                    return (
                        value[0].decode("utf-8")
                        if isinstance(value[0], bytes)
                        else str(value[0])
                    )
                return value.decode("utf-8") if isinstance(value, bytes) else str(value)

        except Exception as e:
            logger.warning(
                f"Error getting LDAP attribute {ldap_attr_name} for user {user.username}: {e}"
            )

    return ""


def get_user_manager(user) -> User | None:
    """
    Get the manager of a user from LDAP or UserProfile.

    Args:
        user: Django User object

    Returns:
        User object of the manager or None
    """
    if not user:
        return None

    # First try to get manager from UserProfile
    try:
        from django_forms_workflows.models import UserProfile

        profile = UserProfile.objects.filter(user=user).first()
        if profile and profile.manager:
            return profile.manager
    except Exception as e:
        logger.debug(f"Could not get manager from UserProfile: {e}")

    # Try to get manager DN from LDAP
    manager_dn = get_ldap_attribute(user, "manager")
    if not manager_dn:
        return None

    # Try to find user by manager DN
    # This is a simplified version - actual implementation depends on LDAP structure
    try:
        # Extract CN from DN (e.g., "CN=John Doe,OU=Users,DC=example,DC=com")
        cn_match = re.search(r"CN=([^,]+)", manager_dn)
        if cn_match:
            manager_cn = cn_match.group(1)

            # Try to find user by full name or username
            # This is a best-effort approach
            manager = User.objects.filter(
                first_name__icontains=manager_cn.split()[0]
            ).first()
            if manager:
                return manager

    except Exception as e:
        logger.warning(f"Error getting manager for user {user.username}: {e}")

    return None


def user_can_view_form(user, form_definition: FormDefinition) -> bool:
    """
    Check if a user can view a specific form.

    Args:
        user: Django User object
        form_definition: FormDefinition object

    Returns:
        Boolean indicating if user can view
    """
    # Public forms can be viewed by anyone
    if not form_definition.requires_login:
        return True

    # Must be authenticated
    if not user or not user.is_authenticated:
        return False

    # Superusers can view any form
    if user.is_superuser:
        return True

    # Check if user is in any of the view groups
    view_groups = form_definition.view_groups.all()
    if not view_groups.exists():
        # No groups specified means any authenticated user can view
        return True

    return user.groups.filter(id__in=view_groups).exists()


def user_can_view_submission(user, submission: FormSubmission) -> bool:
    """
    Check if a user can view a specific submission.

    Args:
        user: Django User object
        submission: FormSubmission object

    Returns:
        Boolean indicating if user can view the submission
    """
    if not user or not user.is_authenticated:
        return False

    # Superusers can view anything
    if user.is_superuser:
        return True

    # Submitter can view their own submission
    if submission.submitter == user:
        return True

    # Approvers can view submissions they need to approve
    if user_can_approve(user, submission):
        return True

    # Form admins can view submissions
    if user.groups.filter(
        id__in=submission.form_definition.admin_groups.all()
    ).exists():
        return True

    # Reviewers can view submissions and approval history
    if user.groups.filter(
        id__in=submission.form_definition.reviewer_groups.all()
    ).exists():
        return True

    return False


def check_escalation_needed(submission: FormSubmission) -> bool:
    """Check if a submission needs escalation.

    The legacy escalation_field/escalation_threshold fields have been removed.
    Escalation should now be modelled as conditional approval stages.
    This stub is kept for backward compatibility with any external callers.
    """
    return False


def sync_ldap_groups():
    """
    Synchronize LDAP groups to Django groups.

    This should be run periodically to keep groups in sync.
    Note: This is a placeholder - actual implementation depends on LDAP structure.
    """
    try:
        from django_auth_ldap.backend import LDAPBackend

        # This would need to be implemented based on your LDAP structure
        # and how you want to sync groups
        logger.info(
            "LDAP group sync is available via backend %s but is not configured",
            LDAPBackend.__name__,
        )

    except ImportError:
        logger.warning("django-auth-ldap not installed, skipping group sync")
    except Exception as e:
        logger.error(f"Error syncing LDAP groups: {e}")


# ── Public-form rate limiting ──────────────────────────────────────────────


def _get_client_ip(request):
    """Extract the real client IP, respecting X-Forwarded-For."""
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "0.0.0.0")


def check_rate_limit(request, form_slug: str) -> bool:
    """Return ``True`` if the request is within the rate limit.

    Uses Django's cache framework (default cache).  The limit is read from
    ``settings.FORMS_WORKFLOWS_PUBLIC_RATE_LIMIT`` and defaults to
    ``"10/hour"``.  Format: ``"<max_requests>/<period>"`` where *period*
    is one of ``minute``, ``hour``, ``day``.

    The cache key is scoped to IP + form slug so one form's limit doesn't
    affect another.
    """
    from django.conf import settings
    from django.core.cache import cache

    limit_str = getattr(settings, "FORMS_WORKFLOWS_PUBLIC_RATE_LIMIT", "10/hour")
    try:
        max_requests, period = limit_str.split("/")
        max_requests = int(max_requests)
    except (ValueError, AttributeError):
        max_requests, period = 10, "hour"

    period_seconds = {"minute": 60, "hour": 3600, "day": 86400}.get(period, 3600)

    ip = _get_client_ip(request)
    cache_key = f"forms_ratelimit:{ip}:{form_slug}"
    current = cache.get(cache_key, 0)

    if current >= max_requests:
        return False  # rate limited

    cache.set(cache_key, current + 1, timeout=period_seconds)
    return True
