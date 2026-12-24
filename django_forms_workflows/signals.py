"""
Signal handlers for django-forms-workflows.

Handles automatic UserProfile creation, LDAP attribute synchronization,
and SSO user attribute syncing.
"""

import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in
from django.db.backends.signals import connection_created
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone

logger = logging.getLogger(__name__)
User = get_user_model()


@receiver(connection_created)
def configure_sqlite_wal(sender, connection, **kwargs):
    """
    Ensure SQLite connections always operate in WAL mode with a 60s busy timeout
    to prevent 'database is locked' errors under concurrent read/write traffic.
    """
    if connection.vendor == 'sqlite':
        try:
            with connection.cursor() as cursor:
                cursor.execute('PRAGMA journal_mode=WAL;')
                cursor.execute('PRAGMA busy_timeout=60000;')
                cursor.execute('PRAGMA synchronous=NORMAL;')
        except Exception as e:
            logger.warning("Could not set SQLite WAL pragma on connection: %s", e)


def get_ldap_attribute(user, attr_name, ldap_attr_name=None):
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
            if ldap_attr_name in attrs:
                value = attrs[ldap_attr_name]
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


def sync_ldap_attributes(user, profile=None):
    """
    Sync LDAP attributes to UserProfile.

    Args:
        user: Django User object
        profile: UserProfile object (optional, will be fetched if not provided)

    Returns:
        UserProfile object or None if sync failed
    """
    from django_forms_workflows.models import UserProfile

    # Get or create profile
    if profile is None:
        profile, created = UserProfile.objects.get_or_create(user=user)
    else:
        created = False

    # Check if LDAP sync is enabled
    forms_workflows_settings = getattr(settings, "FORMS_WORKFLOWS", {})
    ldap_sync_settings = forms_workflows_settings.get("LDAP_SYNC", {})

    if not ldap_sync_settings.get("enabled", False):
        return profile

    # Get LDAP attribute mappings
    attribute_mappings = ldap_sync_settings.get(
        "attributes",
        {
            "employee_id": "extensionAttribute1",
            "department": "department",
            "title": "title",
            "phone": "telephoneNumber",
            "manager_dn": "manager",
        },
    )

    # Sync each attribute
    updated = False
    for profile_field, ldap_attr in attribute_mappings.items():
        if hasattr(profile, profile_field):
            value = get_ldap_attribute(user, profile_field, ldap_attr)
            if value:
                current_value = getattr(profile, profile_field, "")
                if current_value != value:
                    setattr(profile, profile_field, value)
                    updated = True
                    logger.debug(
                        f"Updated {profile_field} for {user.username}: {value}"
                    )

    # Update sync timestamp if any changes were made
    if updated or created:
        profile.ldap_last_sync = timezone.now()
        profile.save()
        logger.info(f"LDAP attributes synced for user {user.username}")

    return profile


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    """
    Create UserProfile when User is created.

    This ensures every user has a profile.
    """
    from django_forms_workflows.models import UserProfile

    if kwargs.get("raw"):
        return

    if created:
        UserProfile.objects.get_or_create(user=instance)
        logger.debug(f"Created UserProfile for {instance.username}")


@receiver(user_logged_in)
def sync_ldap_on_login(sender, user, request, **kwargs):
    """
    Sync LDAP attributes to UserProfile when user logs in.

    This keeps the profile up-to-date with LDAP data.
    Only runs if LDAP_SYNC.sync_on_login is True in settings.
    """
    forms_workflows_settings = getattr(settings, "FORMS_WORKFLOWS", {})
    ldap_sync_settings = forms_workflows_settings.get("LDAP_SYNC", {})

    if ldap_sync_settings.get("sync_on_login", False):
        try:
            sync_ldap_attributes(user)
        except Exception as e:
            logger.error(f"Error syncing LDAP attributes for {user.username}: {e}")


# ============================================================
# SSO Signal Handlers
# ============================================================


def sync_sso_attributes_to_profile(user, details, response=None):
    """
    Sync SSO attributes to UserProfile.

    Args:
        user: Django User object
        details: Dict of user details from SSO provider
        response: Raw response from SSO provider (optional)

    Returns:
        UserProfile object or None if sync failed
    """
    from django_forms_workflows.models import UserProfile
    from django_forms_workflows.sso_backends import get_sso_settings

    sso_settings = get_sso_settings()

    if not sso_settings.get("update_user_on_login", True):
        return None

    # Get or create profile
    profile, created = UserProfile.objects.get_or_create(user=user)

    # Merge details with response if available
    all_attrs = {**details}
    if response and isinstance(response, dict):
        all_attrs.update(response)

    attr_map = sso_settings.get("attr_map", {})

    # Update profile fields based on attribute mapping
    updated = False
    for django_field, sso_field in attr_map.items():
        if django_field.startswith("profile."):
            profile_field = django_field.replace("profile.", "")
            value = all_attrs.get(sso_field)
            if value and hasattr(profile, profile_field):
                current_value = getattr(profile, profile_field, "")
                if current_value != value:
                    setattr(profile, profile_field, value)
                    updated = True
                    logger.debug(
                        f"Updated {profile_field} for {user.username}: {value}"
                    )

    if updated or created:
        profile.save()
        logger.info(f"SSO attributes synced for user {user.username}")

    return profile


def is_sso_authentication(request):
    """
    Check if the current authentication is from an SSO provider.

    Args:
        request: Django request object

    Returns:
        bool: True if authentication is from SSO, False otherwise
    """
    # Check for social-auth session data
    if hasattr(request, "session"):
        return bool(request.session.get("social_auth_last_login_backend"))
    return False


# ============================================================
# Change-History Tracking (configuration models)
# ============================================================


def register_change_tracking():
    """Register configuration models for automatic change tracking."""
    from django_forms_workflows.history import track_model_changes
    from django_forms_workflows.models import (
        FormDefinition,
        FormField,
        FormSubmission,
        WorkflowDefinition,
        WorkflowStage,
    )

    for model in (
        FormDefinition,
        FormField,
        WorkflowDefinition,
        WorkflowStage,
        FormSubmission,
    ):
        track_model_changes(model)


register_change_tracking()


@receiver(user_logged_in)
def sync_sso_on_login(sender, user, request, **kwargs):
    """
    Sync SSO attributes to UserProfile when user logs in via SSO.

    This runs after social-auth pipeline and keeps the profile
    in sync with SSO provider data.
    """
    # Check if this is an SSO login
    if not is_sso_authentication(request):
        return

    try:
        # Get SSO backend and user details from session
        backend = request.session.get("social_auth_last_login_backend", "")
        logger.info(f"SSO login detected for {user.username} via {backend}")

        # The actual sync happens in the pipeline (sso_backends.sync_user_profile)
        # This signal is for additional processing if needed

    except Exception as e:
        logger.error(f"Error in SSO login signal for {user.username}: {e}")


# ── Master Item Barang & Jasa <-> SharedOptionList Synchronization ──
import threading

_master_sync_state = threading.local()


def _is_syncing_master_items():
    return getattr(_master_sync_state, "active", False)


def set_master_item_sync_suppressed(flag: bool):
    _master_sync_state.suppressed = bool(flag)


def _is_sync_suppressed():
    return getattr(_master_sync_state, "suppressed", False)


def sync_master_items_to_shared_option_list():
    """Mirror all active MasterItemBiaya rows into SharedOptionList(slug='master-item-biaya')."""
    if _is_syncing_master_items():
        return 0
    _master_sync_state.active = True
    try:
        from .models import MasterItemBiaya, SharedOptionList

        rows = list(
            MasterItemBiaya.objects.filter(is_active=True)
            .order_by("tipe", "kategori", "nama_item")
            .values(
                "id",
                "nama_item",
                "tipe",
                "kategori",
                "sub_kategori",
                "pic_pusat",
                "default_satuan",
                "kode_coa",
                "kode_jde",
                "nama_coa",
            )
        )
        payload = [
            {
                "id": r["id"],
                "value": r["nama_item"],
                "label": r["nama_item"],
                "nama_item": r["nama_item"],
                "tipe": r["tipe"],
                "kategori": r["kategori"],
                "sub_kategori": r["sub_kategori"],
                "pic_pusat": r["pic_pusat"],
                "default_satuan": r["default_satuan"],
                "kode_coa": r["kode_coa"],
                "kode_jde": r["kode_jde"],
                "nama_coa": r["nama_coa"],
                "is_active": True,
            }
            for r in rows
        ]
        sol, created = SharedOptionList.objects.get_or_create(
            slug="master-item-biaya",
            defaults={
                "name": "Master Item Barang & Jasa",
                "is_active": True,
                "items": payload,
            },
        )
        if not created:
            sol.items = payload
            sol.save(update_fields=["items", "updated_at"])
        return len(payload)
    except Exception as exc:
        logger.warning(f"Failed to sync MasterItemBiaya -> SharedOptionList: {exc}")
        return 0
    finally:
        _master_sync_state.active = False


def sync_kategori_pic_to_master_items(sol_instance):
    """Propagate PIC Pusat changes from SharedOptionList('kategori-barang-pic') to MasterItemBiaya."""
    if _is_syncing_master_items() or not sol_instance or not isinstance(sol_instance.items, list):
        return 0
    _master_sync_state.active = True
    total_updated = 0
    try:
        from .models import MasterItemBiaya

        for it in sol_instance.items:
            if not isinstance(it, dict):
                continue
            kat = str(it.get("value") or it.get("label") or "").strip()
            pic = str(it.get("pic") or "").strip()
            coa = str(it.get("kode_coa") or "").strip()
            if kat and pic:
                updated = (
                    MasterItemBiaya.objects.filter(kategori=kat)
                    .exclude(pic_pusat=pic)
                    .update(pic_pusat=pic)
                )
                total_updated += updated
            if kat and coa:
                updated_coa = (
                    MasterItemBiaya.objects.filter(kategori=kat, kode_coa="")
                    .update(kode_coa=coa)
                )
                total_updated += updated_coa
    except Exception as exc:
        logger.warning(f"Failed to sync kategori-barang-pic -> MasterItemBiaya: {exc}")
    finally:
        _master_sync_state.active = False

    if total_updated > 0:
        sync_master_items_to_shared_option_list()
    return total_updated


def _register_master_item_sync_signals():
    from django.db.models.signals import post_delete, post_save
    from .models import MasterItemBiaya, SharedOptionList

    @receiver(post_save, sender=MasterItemBiaya, weak=False)
    def _on_master_item_save(sender, instance, **kwargs):
        if not _is_sync_suppressed() and not _is_syncing_master_items():
            sync_master_items_to_shared_option_list()

    @receiver(post_delete, sender=MasterItemBiaya, weak=False)
    def _on_master_item_delete(sender, instance, **kwargs):
        if not _is_sync_suppressed() and not _is_syncing_master_items():
            sync_master_items_to_shared_option_list()

    @receiver(post_save, sender=SharedOptionList, weak=False)
    def _on_shared_option_list_save(sender, instance, **kwargs):
        if (
            instance.slug == "kategori-barang-pic"
            and not _is_sync_suppressed()
            and not _is_syncing_master_items()
        ):
            sync_kategori_pic_to_master_items(instance)


_register_master_item_sync_signals()


def _register_company_bank_cache_signals():
    from django.db.models.signals import post_delete, post_save
    from .models import CompanyBankAccount

    def _clear_bank_cache(sender, instance, **kwargs):
        from .company_profiles import invalidate_company_bank_cache
        invalidate_company_bank_cache()

    post_save.connect(_clear_bank_cache, sender=CompanyBankAccount, weak=False, dispatch_uid="rw_company_bank_save_cache")
    post_delete.connect(_clear_bank_cache, sender=CompanyBankAccount, weak=False, dispatch_uid="rw_company_bank_delete_cache")


_register_company_bank_cache_signals()

