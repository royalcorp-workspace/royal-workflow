"""
Business logic, dynamic approval matrix evaluator, and review helper
for the 'Release Credit Limit' (release-credit-limit) workflow.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from django.db import models
from django.utils import timezone

from django_forms_workflows.services.branch_resolver import (
    branch_matches,
    resolve_submission_branch,
)

# Brand grouping fallback for C1 (Credit Limit Hold) matrix
FOAM_BRAND_KEYWORDS = ("ROYAL", "FOAM", "CLASSIC", "GRAND", "NON WOVEN", "NON-WOVEN")

# Mapping Jenis SO -> allowed Jenis Produk choices for Accounting Cabang
ALL_RCL_JENIS_PRODUK = ("Mattress", "Foam", "Non Woven")
JENIS_SO_TO_PRODUK_MAP = {
    "ZO": ["Mattress", "Non Woven", "Foam/Non Woven"],
    "SG": ["Mattress", "Foam", "Non Woven", "Foam/Non Woven"],
    "S5": ["Foam", "Non Woven", "Foam/Non Woven"],
    "S6": ["Foam", "Non Woven", "Foam/Non Woven"],
}
PRODUK_TO_JENIS_SO_MAP = {
    "Mattress": ["ZO", "SG"],
    "Foam/Non Woven": ["ZO", "S5", "S6", "SG"],
    "Foam": ["S5", "S6", "SG"],
    "Non Woven": ["ZO", "S5", "S6", "SG"],
}
JENIS_PRODUK_CANONICAL_MAP = {
    "mattress": "Mattress",
    "foam": "Foam",
    "non woven": "Non Woven",
    "non-woven": "Non Woven",
    "nonwoven": "Non Woven",
    "foam/non woven": "Foam/Non Woven",
    "foam / non woven": "Foam/Non Woven",
}

# Stage order constants
STAGE_ACCOUNTING = 1
STAGE_ASM = 2
STAGE_NSM = 3
STAGE_GM = 4

LEVEL_LABELS = {
    "ASM": "ASM / BM",
    "NSM": "NSM",
    "GM": "GM",
}

PENDING_HIERARCHY_TEXT = "Menunggu penentuan alur persetujuan."

_ID_MONTHS_SHORT = {
    1: "Jan",
    2: "Feb",
    3: "Mar",
    4: "Apr",
    5: "Mei",
    6: "Jun",
    7: "Jul",
    8: "Agu",
    9: "Sep",
    10: "Okt",
    11: "Nov",
    12: "Des",
}


def format_wib_timestamp(dt: Any) -> str:
    """Format an aware datetime in active local timezone (Asia/Jakarta / WIB) with Indonesian short month."""
    if not dt:
        return ""
    local_dt = timezone.localtime(dt) if timezone.is_aware(dt) else dt
    month_name = _ID_MONTHS_SHORT.get(local_dt.month, local_dt.strftime("%b"))
    return f"{local_dt.day:02d} {month_name} {local_dt.year}, {local_dt:%H:%M} WIB"


def has_valid_rata_rata_omzet(val: Any) -> bool:
    """Return True strictly when Rata-rata Omzet Toko is a valid numeric Rupiah amount > 0 (Option A)."""
    if val is None or isinstance(val, bool):
        return False
    if isinstance(val, (int, float)):
        return int(val) > 0
    s = str(val).strip()
    if not s or s == "—":
        return False
    s_clean = re.sub(r"(?i)^\s*rp\.?\s*", "", s).strip()
    if not s_clean:
        return False
    if not re.fullmatch(r"[0-9][0-9.]*(?:,[0-9]{1,2})?", s_clean):
        return False
    return parse_rupiah_amount(s_clean) > 0


def parse_rupiah_amount(val: Any) -> int:
    """Parse an integer/float/Rupiah-formatted string (e.g. 'Rp 30.000.000') into int."""
    if val is None or val == "":
        return 0
    if isinstance(val, bool):
        return 0
    if isinstance(val, (int, float)):
        return max(0, int(val))
    s = str(val).strip()
    if not s:
        return 0
    # Strip Rp prefix, spaces, dots (thousand separators); handle decimal comma if present
    s = re.sub(r"(?i)rp\.?", "", s).strip()
    if "," in s and "." in s:
        # Assume Indonesian format 1.000.000,00
        s = s.split(",")[0]
    elif "," in s:
        parts = s.split(",")
        if len(parts[-1]) <= 2:
            s = parts[0]
    digits = re.sub(r"[^\d]", "", s)
    return int(digits) if digits else 0


def format_rupiah_display(val: Any) -> str:
    """Format a numeric value as 'Rp 1.000.000'."""
    num = parse_rupiah_amount(val)
    return f"Rp {num:,}".replace(",", ".")


def normalize_jenis_so(val: Optional[str]) -> str:
    """Extract canonical Jenis SO code ('ZO', 'SG', 'S5', 'S6', 'SO', etc.)."""
    raw = str(val or "").strip().upper()
    if not raw:
        return ""
    m = re.match(r"^(ZO|SG|S5|S6|SO)\b", raw)
    return m.group(1) if m else raw


def get_allowed_jenis_produk_for_jenis_so(jenis_so: Optional[str]) -> list[str]:
    """Return allowed Jenis Produk choices filtered by the submitter's Jenis SO."""
    code = normalize_jenis_so(jenis_so)
    if code in JENIS_SO_TO_PRODUK_MAP:
        return list(JENIS_SO_TO_PRODUK_MAP[code])
    # Fallback for legacy/general 'SO' or blank values so review is never blocked
    return list(ALL_RCL_JENIS_PRODUK)


def get_allowed_jenis_so_for_produk(jenis_produk: Optional[str]) -> list[str]:
    """Return allowed Jenis SO codes for a given Jenis Produk selection."""
    norm = normalize_acc_jenis_produk(jenis_produk) or str(jenis_produk or "").strip()
    if norm in PRODUK_TO_JENIS_SO_MAP:
        return list(PRODUK_TO_JENIS_SO_MAP[norm])
    return []


def normalize_acc_jenis_produk(val: Optional[str]) -> str:
    """Normalize Accounting Cabang's Jenis Produk choice to canonical label."""
    raw = re.sub(r"\s+", " ", str(val or "").strip().lower())
    return JENIS_PRODUK_CANONICAL_MAP.get(raw, "")


def classify_rcl_brand_category(brand: Optional[str]) -> tuple[str, str]:
    """Return (category_code, human_label) fallback derived from a Release Credit Limit brand."""
    b_upper = str(brand or "").strip().upper()
    if any(k in b_upper for k in FOAM_BRAND_KEYWORDS):
        return "FOAM_NON_WOVEN", "Foam / Non Woven"
    return "NON_FOAM_SPRINGBED", "Non-Foam (Springbed)"


def classify_rcl_product_category(
    jenis_produk: Optional[str],
    brand: Optional[str] = None,
    jenis_so: Optional[str] = None,
) -> tuple[str, str]:
    """Classify matrix category from Jenis SO (S5/S6 priority), then Jenis Produk, falling back to brand.
    
    Priority order:
    1. S5/S6 presence in jenis_so → FOAM_NON_WOVEN (highest priority)
    2. Jenis Produk categorization
    3. Brand fallback
    
    Supports both single jenis_so values ('S5') and comma-separated strings ('S5, ZO, SG').
    """
    # Priority 1: Check if jenis_so contains S5 or S6 (strong indicator for Foam/Non-Woven)
    if jenis_so:
        jenis_so_upper = str(jenis_so).strip().upper()
        # Check if S5 or S6 appears anywhere in the string (supports "S5" or "S5, ZO, SG" format)
        if re.search(r'\b(S5|S6)\b', jenis_so_upper):
            return "FOAM_NON_WOVEN", "Foam / Non Woven"
    
    # Priority 2: Classify by jenis_produk
    norm_jp = normalize_acc_jenis_produk(jenis_produk)
    if norm_jp in ("Foam", "Non Woven", "Foam/Non Woven"):
        return "FOAM_NON_WOVEN", "Foam / Non Woven"
    if norm_jp == "Mattress":
        return "NON_FOAM_SPRINGBED", "Non-Foam (Springbed)"
    
    # Priority 3: Fallback to brand classification
    return classify_rcl_brand_category(brand)


def normalize_jenis_hold(val: Optional[str]) -> str:
    """Normalize jenis_hold into 'C1', 'C2', or 'C1 + C2'."""
    raw = str(val or "").strip().upper()
    has_c1 = "C1" in raw
    has_c2 = "C2" in raw
    if has_c1 and has_c2:
        return "C1 + C2"
    if has_c2:
        return "C2"
    return "C1"


def calculate_rcl_accumulated_total_so(form_data: Optional[dict]) -> int:
    """
    Calculate accumulated total SO from nested so_items structure.
    Fallback to form_data["total_so"] for legacy format.
    
    Priority 1: Extract from nested so_items[*].orders[*].total_so if available
    Priority 2: Fallback to legacy form_data["total_so"] field
    
    Args:
        form_data: Dictionary containing form submission data
        
    Returns:
        int: Total accumulated SO in Rupiah
        
    Note:
        This function is idempotent and handles both new nested format and legacy single-SO format
        for backward compatibility.
    """
    fd = form_data or {}
    
    # Priority 1: Try to extract from nested so_items structure
    so_items_raw = fd.get("so_items")
    if so_items_raw:
        try:
            # Parse if it's a JSON string
            if isinstance(so_items_raw, str):
                so_items = json.loads(so_items_raw) if so_items_raw.strip() else []
            else:
                so_items = so_items_raw
            
            # Accumulate total_so from all blocks and orders
            if isinstance(so_items, list) and len(so_items) > 0:
                total = 0
                for block in so_items:
                    if isinstance(block, dict):
                        orders = block.get("orders", [])
                        if isinstance(orders, list):
                            for order in orders:
                                if isinstance(order, dict):
                                    total += parse_rupiah_amount(order.get("total_so", 0))
                
                # Return accumulated total if any orders exist
                if total > 0:
                    return total
        except (json.JSONDecodeError, TypeError, ValueError):
            # Fall through to legacy format if JSON parsing fails
            pass
    
    # Priority 2: Fallback to legacy total_so field
    return parse_rupiah_amount(fd.get("total_so"))


def sync_rcl_total_so_from_nested(form_data: Optional[dict]) -> dict:
    """
    Synchronize and update form_data["total_so"] to be consistent with nested so_items.
    
    If so_items exists and has valid data, recalculate total_so from nested structure.
    If so_items empty/missing, preserve existing total_so value.
    
    Args:
        form_data: Dictionary containing form submission data
        
    Returns:
        dict: Updated form_data with synchronized total_so
        
    Note:
        This function is idempotent - safe to call multiple times without side effects.
        Always creates a new dict (does not mutate input).
    """
    fd = dict(form_data or {})
    accumulated = calculate_rcl_accumulated_total_so(fd)
    
    # Update total_so with accumulated value or preserve existing
    if accumulated > 0:
        fd["total_so"] = str(accumulated)
    else:
        # Keep existing value if accumulation returns 0 (edge case)
        fd["total_so"] = fd.get("total_so", "0")
    
    return fd


def evaluate_rcl_approval_matrix(form_data: Optional[dict]) -> dict:
    """
    Evaluate target final approver ('ASM', 'NSM', or 'GM') for Release Credit Limit.
    
    IMPORTANT: Caller is responsible for ensuring form_data['total_so'] represents
    the ACCUMULATED total from all nested so_items[*].orders[*].total_so.
    Use sync_rcl_total_so_from_nested() before calling this function to synchronize.
    
    Args:
        form_data: Dictionary containing form submission data with pre-calculated total_so
        
    Returns:
        dict: Approval matrix evaluation result containing:
            - jenis_hold_norm: Normalized jenis_hold value
            - jenis_produk: Effective jenis_produk used for evaluation
            - product_category: Category code (FOAM_NON_WOVEN or NON_FOAM_SPRINGBED)
            - product_category_label: Human-readable category label
            - total_so: Total SO amount in Rupiah
            - rata_rata_omzet: Average store omzet in Rupiah
            - target_final_level: Target final approver level (ASM, NSM, or GM)
            - target_final_label: Human-readable label for target level
            - required_levels: List of required approval stages
            - matrix_reason: Business rule explanation for target determination
    """
    fd = form_data or {}
    jenis_hold = normalize_jenis_hold(fd.get("jenis_hold"))
    brand = str(fd.get("brand") or "").strip()
    jenis_so = fd.get("jenis_so")
    effective_jenis_produk = (
        normalize_acc_jenis_produk(fd.get("acc_jenis_produk"))
        or normalize_acc_jenis_produk(fd.get("jenis_produk"))
    )
    cat_code, cat_label = classify_rcl_product_category(
        effective_jenis_produk, brand, jenis_so=jenis_so
    )
    total_so = parse_rupiah_amount(fd.get("total_so"))
    raw_omzet = fd.get("acc_rata_rata_omzet")
    omzet_is_valid = has_valid_rata_rata_omzet(raw_omzet)
    omzet = parse_rupiah_amount(raw_omzet) if omzet_is_valid else 0
    hierarchy_pending = False

    if jenis_hold in ("C2", "C1 + C2"):
        target_level = "GM"
        if jenis_hold == "C2":
            reason = "Jenis Hold C2 (TOP Hold) wajib melalui persetujuan penuh hingga GM."
        else:
            reason = "Jenis Hold C1 + C2 mengikuti aturan terketat (TOP Hold) sehingga wajib hingga GM."
    elif cat_code == "FOAM_NON_WOVEN":
        if total_so <= 30_000_000:
            target_level = "ASM"
            reason = "C1 Foam / Non Woven dengan Total SO <= Rp 30.000.000 berhenti di ASM / BM."
        elif total_so <= 100_000_000:
            target_level = "NSM"
            reason = "C1 Foam / Non Woven dengan Total SO > Rp 30.000.000 s.d. <= Rp 100.000.000 sampai NSM."
        else:
            target_level = "GM"
            reason = "C1 Foam / Non Woven dengan Total SO > Rp 100.000.000 wajib hingga GM."
    else:
        # NON_FOAM_SPRINGBED (Mattress C1): requires valid Rata-rata Omzet Toko (> 0) from Accounting Cabang
        if not omzet_is_valid:
            hierarchy_pending = True
            target_level = ""
            reason = PENDING_HIERARCHY_TEXT
        elif omzet <= 30_000_000:
            if total_so <= 5_000_000:
                target_level = "ASM"
                reason = "C1 Non-Foam (Omzet <= Rp 30 Jt, Total SO <= Rp 5 Jt) berhenti di ASM / BM."
            elif total_so <= 10_000_000:
                target_level = "NSM"
                reason = "C1 Non-Foam (Omzet <= Rp 30 Jt, Total SO > Rp 5 Jt s.d. <= Rp 10 Jt) sampai NSM."
            else:
                target_level = "GM"
                reason = "C1 Non-Foam (Omzet <= Rp 30 Jt, Total SO > Rp 10 Jt) wajib hingga GM."
        elif omzet < 50_000_000:
            if total_so <= 5_000_000:
                target_level = "ASM"
                reason = "C1 Non-Foam (Omzet > Rp 30 Jt s.d. < Rp 50 Jt, Total SO <= Rp 5 Jt) berhenti di ASM / BM."
            elif total_so <= 10_000_000:
                target_level = "NSM"
                reason = "C1 Non-Foam (Omzet > Rp 30 Jt s.d. < Rp 50 Jt, Total SO > Rp 5 Jt s.d. <= Rp 10 Jt) sampai NSM."
            else:
                target_level = "GM"
                reason = "C1 Non-Foam (Omzet > Rp 30 Jt s.d. < Rp 50 Jt, Total SO > Rp 10 Jt) wajib hingga GM."
        else:
            # omzet >= 50_000_000
            if total_so <= 25_000_000:
                target_level = "ASM"
                reason = "C1 Non-Foam (Omzet >= Rp 50 Jt, Total SO <= Rp 25 Jt) berhenti di ASM / BM."
            elif total_so < 75_000_000:
                target_level = "NSM"
                reason = "C1 Non-Foam (Omzet >= Rp 50 Jt, Total SO > Rp 25 Jt s.d. < Rp 75 Jt) sampai NSM."
            else:
                target_level = "GM"
                reason = "C1 Non-Foam (Omzet >= Rp 50 Jt, Total SO >= Rp 75 Jt) wajib hingga GM."

    if hierarchy_pending:
        required_levels = ["ACCOUNTING"]
        target_final_label = PENDING_HIERARCHY_TEXT
    elif target_level == "ASM":
        required_levels = ["ACCOUNTING", "ASM"]
        target_final_label = LEVEL_LABELS[target_level]
    elif target_level == "NSM":
        required_levels = ["ACCOUNTING", "ASM", "NSM"]
        target_final_label = LEVEL_LABELS[target_level]
    else:
        required_levels = ["ACCOUNTING", "ASM", "NSM", "GM"]
        target_final_label = LEVEL_LABELS[target_level]

    return {
        "jenis_hold_norm": jenis_hold,
        "jenis_produk": effective_jenis_produk,
        "product_category": cat_code,
        "product_category_label": cat_label,
        "total_so": total_so,
        "rata_rata_omzet": omzet,
        "omzet_is_valid": omzet_is_valid,
        "hierarchy_pending": hierarchy_pending,
        "target_final_level": target_level,
        "target_final_label": target_final_label,
        "required_levels": required_levels,
        "matrix_reason": reason,
    }


def is_rcl_user_branch_eligible(user, submission, stage_order: Optional[int]) -> bool:
    """Enforce branch matching on Stage 1 (Accounting Cabang) & Stage 2 (ASM/BM)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if stage_order not in (STAGE_ACCOUNTING, STAGE_ASM):
        return True

    sub_branch = resolve_submission_branch(submission)
    if not sub_branch:
        return True

    ep = getattr(user, "employee_profile", None)
    user_branch = getattr(ep, "branch", None) if ep else None
    if not user_branch:
        # Service/test accounts without a branch profile remain eligible if assigned to group
        return True

    return branch_matches(sub_branch, user_branch)


def user_can_act_on_rcl_task(user, submission, task) -> bool:
    """Return True if user is authorized to act on the given Release Credit Limit task."""
    if not task or task.status != "pending":
        return False
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True

    form_def = submission.form_definition
    user_groups = user.groups.all()
    is_admin = user_groups.filter(id__in=form_def.admin_groups.all()).exists()
    if is_admin:
        return True

    is_direct = task.assigned_to_id == user.id
    is_group = bool(
        task.assigned_group_id and user_groups.filter(id=task.assigned_group_id).exists()
    )
    if not (is_direct or is_group):
        return False

    stage_order = (
        task.workflow_stage.order
        if task.workflow_stage_id and task.workflow_stage
        else task.stage_number
    )
    if is_direct:
        return True
    return is_rcl_user_branch_eligible(user, submission, stage_order)


def get_pending_rcl_task(submission):
    """Return the active pending ApprovalTask for a Release Credit Limit submission."""
    return (
        submission.approval_tasks.filter(status="pending")
        .select_related("workflow_stage", "assigned_group", "assigned_to")
        .order_by("stage_number", "id")
        .first()
    )


def get_rcl_review_context(user, submission, form_data: Optional[dict] = None) -> dict:
    """Build template & handler context for Release Credit Limit detail/review page."""
    fd = form_data if form_data is not None else (submission.form_data or {})
    pending_task = get_pending_rcl_task(submission)
    stage_order = None
    if pending_task:
        stage_order = (
            pending_task.workflow_stage.order
            if pending_task.workflow_stage_id and pending_task.workflow_stage
            else pending_task.stage_number
        )

    can_act_current = bool(
        pending_task
        and submission.status in ("pending_approval", "submitted")
        and user_can_act_on_rcl_task(user, submission, pending_task)
    )
    is_accounting_pending_actor = bool(
        can_act_current and stage_order == STAGE_ACCOUNTING
    )
    is_approver_pending_actor = bool(
        can_act_current and stage_order in (STAGE_ASM, STAGE_NSM, STAGE_GM)
    )

    acc_fields_present = any(
        fd.get(k) not in (None, "", "—")
        for k in (
            "acc_plafon_saat_ini",
            "acc_total_over_credit",
            "acc_open_order_amount",
            "acc_over_due",
            "acc_rata_rata_omzet",
            "acc_reviewed_by",
        )
    )

    # Evaluate matrix live before Accounting locks it; preserve locked snapshot once Accounting has approved or finalized
    fd_synced = sync_rcl_total_so_from_nested(fd)
    stored_target = str(fd.get("rcl_target_final_level") or "").strip().upper()
    matrix = evaluate_rcl_approval_matrix(fd_synced)
    is_locked_by_accounting = bool(
        stored_target in LEVEL_LABELS
        and (
            submission.status in ("approved", "rejected", "withdrawn")
            or (
                bool(fd.get("rcl_hierarchy_locked"))
                and stage_order in (STAGE_ASM, STAGE_NSM, STAGE_GM)
            )
        )
    )
    if is_locked_by_accounting:
        matrix["hierarchy_pending"] = False
        matrix["target_final_level"] = stored_target
        matrix["target_final_label"] = fd.get("rcl_target_final_label") or LEVEL_LABELS[stored_target]
        if stored_target == "ASM":
            matrix["required_levels"] = ["ACCOUNTING", "ASM"]
        elif stored_target == "NSM":
            matrix["required_levels"] = ["ACCOUNTING", "ASM", "NSM"]
        else:
            matrix["required_levels"] = ["ACCOUNTING", "ASM", "NSM", "GM"]
        if fd.get("rcl_matrix_reason"):
            matrix["matrix_reason"] = fd.get("rcl_matrix_reason")

    # Determine status pill label for header
    if submission.status == "draft":
        rcl_status_badge = "Draft"
    elif submission.status == "needs_revision":
        rcl_status_badge = "Perlu Revisi"
    elif submission.status == "approved":
        rcl_status_badge = "Disetujui / Siap Release JDE"
    elif submission.status == "rejected":
        rcl_status_badge = "Ditolak"
    elif submission.status == "withdrawn":
        rcl_status_badge = "Ditarik"
    elif stage_order == STAGE_ACCOUNTING:
        rcl_status_badge = "Menunggu Review"
    elif stage_order == STAGE_ASM:
        rcl_status_badge = "Menunggu ASM / BM"
    elif stage_order == STAGE_NSM:
        rcl_status_badge = "Menunggu NSM"
    elif stage_order == STAGE_GM:
        rcl_status_badge = "Menunggu GM"
    else:
        rcl_status_badge = "Pending Approval"

    # Format accounting fields nicely for both input initial value and read-only view
    def _fmt_input(key: str) -> str:
        raw = fd.get(key)
        if raw in (None, "", "—"):
            return ""
        return f"{parse_rupiah_amount(raw):,}".replace(",", ".")

    def _fmt_ro(key: str) -> str:
        raw = fd.get(key)
        if raw in (None, "", "—"):
            return "—"
        return format_rupiah_display(raw)

    jenis_so_code = normalize_jenis_so(fd.get("jenis_so"))
    allowed_jenis_produk_options = get_allowed_jenis_produk_for_jenis_so(fd.get("jenis_so"))
    saved_acc_jenis_produk = normalize_acc_jenis_produk(fd.get("acc_jenis_produk"))
    selected_jenis_produk = (
        saved_acc_jenis_produk if saved_acc_jenis_produk in allowed_jenis_produk_options else ""
    )

    accounting_data = {
        "plafon_saat_ini_input": _fmt_input("acc_plafon_saat_ini"),
        "total_over_credit_input": _fmt_input("acc_total_over_credit"),
        "open_order_amount_input": _fmt_input("acc_open_order_amount"),
        "over_due_input": _fmt_input("acc_over_due"),
        "rata_rata_omzet_input": _fmt_input("acc_rata_rata_omzet"),
        "jenis_produk": selected_jenis_produk,
        "plafon_saat_ini_display": _fmt_ro("acc_plafon_saat_ini"),
        "total_over_credit_display": _fmt_ro("acc_total_over_credit"),
        "open_order_amount_display": _fmt_ro("acc_open_order_amount"),
        "over_due_display": _fmt_ro("acc_over_due"),
        "rata_rata_omzet_display": _fmt_ro("acc_rata_rata_omzet"),
        "jenis_produk_display": saved_acc_jenis_produk or "—",
        "allowed_jenis_produk_options": allowed_jenis_produk_options,
        "jenis_so_code": jenis_so_code,
        "reviewed_by": fd.get("acc_reviewed_by") or "",
        "reviewed_at": fd.get("acc_reviewed_at") or "",
        "has_values": acc_fields_present,
    }

    is_hierarchy_pending = bool(matrix.get("hierarchy_pending"))
    target_lvl = matrix.get("target_final_level", "GM")
    if stage_order == STAGE_ACCOUNTING:
        next_stage_preview_label = (
            PENDING_HIERARCHY_TEXT if is_hierarchy_pending else "Approval ASM / BM"
        )
    elif stage_order == STAGE_ASM:
        next_stage_preview_label = (
            "Disetujui Penuh (Siap Release JDE)"
            if target_lvl == "ASM"
            else "Approval NSM"
        )
    elif stage_order == STAGE_NSM:
        next_stage_preview_label = (
            "Disetujui Penuh (Siap Release JDE)"
            if target_lvl == "NSM"
            else "Approval GM"
        )
    elif stage_order == STAGE_GM:
        next_stage_preview_label = "Disetujui Penuh (Siap Release JDE)"
    else:
        next_stage_preview_label = ""

    raw_lamps = fd.get("lampiran_dokumen") or []
    if not isinstance(raw_lamps, list):
        raw_lamps = []
    lampiran_items = []
    for idx, item in enumerate(raw_lamps):
        if not isinstance(item, dict):
            continue
        fname = str(item.get("filename") or "").strip()
        fpath = str(item.get("path") or "").strip()
        ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else (fpath.rsplit(".", 1)[-1].lower() if "." in fpath else "")
        if ext in ("jpg", "jpeg", "png", "gif", "webp"):
            preview_kind = "image"
        elif ext in ("pdf", "txt", "csv"):
            preview_kind = "iframe"
        else:
            preview_kind = "unsupported"
        lampiran_items.append({
            "index": idx,
            "nama_lampiran": item.get("nama_lampiran") or "Lampiran",
            "filename": fname or "—",
            "path": fpath,
            "ext": ext.upper() if ext else "FILE",
            "preview_kind": preview_kind,
        })

    # Build simplified user-facing approval history rows:
    # - exclude internal/system "skipped" tasks
    # - coalesce parallel "pending" tasks in the same stage into one compact row
    all_tasks = list(
        submission.approval_tasks.select_related(
            "workflow_stage", "assigned_to", "assigned_group", "completed_by"
        )
        .prefetch_related("delegations__delegated_to", "delegations__delegated_by")
        .order_by("created_at", "id")
    )
    # Prefer Stage 1 ApprovalTask.completed_at in WIB so legacy UTC strings in form_data display accurately
    acc_approved_tasks = [
        t
        for t in all_tasks
        if t.status == "approved"
        and t.completed_at
        and (
            (t.workflow_stage_id and t.workflow_stage and t.workflow_stage.order == STAGE_ACCOUNTING)
            or t.stage_number == STAGE_ACCOUNTING
        )
    ]
    if acc_approved_tasks:
        latest_acc_task = max(acc_approved_tasks, key=lambda t: (t.completed_at, t.id or 0))
        accounting_data["reviewed_at"] = format_wib_timestamp(latest_acc_task.completed_at)
    history_rows = []
    pending_stage_map = {}
    for task in all_tasks:
        if task.status == "skipped":
            continue
        if task.status == "pending":
            stage_key = (task.workflow_stage_id, task.stage_number)
            if task.assigned_to:
                actor_name = task.assigned_to.get_full_name() or task.assigned_to.username
            elif task.assigned_group:
                actor_name = task.assigned_group.name
            else:
                actor_name = "Reviewer"

            if stage_key in pending_stage_map:
                entry = pending_stage_map[stage_key]
                if actor_name not in entry["pending_actors"]:
                    entry["pending_actors"].append(actor_name)
                    entry["pending_actors_text"] = ", ".join(entry["pending_actors"])
                    entry["is_multi_group"] = len(entry["pending_actors"]) > 1
            else:
                entry = {
                    "is_pending_merged": True,
                    "task": task,
                    "pending_actors": [actor_name],
                    "pending_actors_text": actor_name,
                    "is_multi_group": False,
                }
                pending_stage_map[stage_key] = entry
                history_rows.append(entry)
        else:
            history_rows.append({
                "is_pending_merged": False,
                "task": task,
                "pending_actors": [],
                "pending_actors_text": "",
                "is_multi_group": False,
            })

    if is_hierarchy_pending:
        progress_total = 2
        progress_step = 1 if submission.status in ("draft", "needs_revision", "withdrawn") else 2
        if submission.status == "rejected":
            progress_header_label = "Ditolak pada Tahap 2"
        elif submission.status == "needs_revision":
            progress_header_label = "Dikembalikan untuk Revisi"
        else:
            progress_header_label = PENDING_HIERARCHY_TEXT
    else:
        required_levels = matrix.get("required_levels") or ["ACCOUNTING", "ASM"]
        progress_total = max(3, 1 + len(required_levels))

        if submission.status in ("draft", "needs_revision", "withdrawn"):
            progress_step = 1
        elif submission.status == "approved":
            progress_step = progress_total
        elif submission.status == "rejected":
            rejected_tasks = [t for t in all_tasks if t.status == "rejected"]
            if rejected_tasks:
                rej_task = max(
                    rejected_tasks,
                    key=lambda t: (t.stage_number or 0, t.id or 0),
                )
                rej_stage = (
                    rej_task.workflow_stage.order
                    if rej_task.workflow_stage_id and rej_task.workflow_stage
                    else (rej_task.stage_number or 1)
                )
                progress_step = 1 + int(rej_stage)
            else:
                max_approved_stage = 0
                for t in all_tasks:
                    if t.status == "approved":
                        st = (
                            t.workflow_stage.order
                            if t.workflow_stage_id and t.workflow_stage
                            else (t.stage_number or 0)
                        )
                        max_approved_stage = max(max_approved_stage, int(st))
                progress_step = 1 + max_approved_stage
        elif pending_task and stage_order:
            progress_step = 1 + int(stage_order)
        else:
            progress_step = 1

        progress_step = max(1, min(int(progress_step), progress_total))

        if submission.status == "rejected":
            progress_header_label = f"Ditolak pada Tahap {progress_step} dari {progress_total}"
        elif submission.status == "needs_revision":
            progress_header_label = f"Dikembalikan untuk Revisi (Tahap 1 dari {progress_total})"
        elif submission.status == "approved":
            progress_header_label = f"Selesai ({progress_total} dari {progress_total} Tahap)"
        else:
            progress_header_label = f"Tahap {progress_step} dari {progress_total}"

    # ═══ Build nested SO items for display (new format) or fallback to legacy ═══
    so_items = fd.get("so_items", [])
    if isinstance(so_items, str):
        try:
            import json
            so_items = json.loads(so_items) if so_items.strip() else []
        except (json.JSONDecodeError, TypeError):
            so_items = []
    
    so_items_display = []
    so_grand_total = 0
    
    if so_items and isinstance(so_items, list):
        # New nested format - build display structure
        for idx, block in enumerate(so_items):
            if not isinstance(block, dict):
                continue
            jenis_so_val = block.get("jenis_so", "")
            orders = block.get("orders", [])
            if not jenis_so_val or not orders:
                continue
            
            block_total = 0
            for order in orders:
                try:
                    order_total = int(order.get("total_so", 0))
                    block_total += order_total
                    so_grand_total += order_total
                except (ValueError, TypeError):
                    pass
            
            so_items_display.append({
                "index": idx,
                "jenis_so": jenis_so_val,
                "orders": orders,
                "order_count": len(orders),
                "subtotal": block_total,
                "subtotal_display": format_rupiah_display(block_total),
            })
    
    # Format grand total for display
    if so_items_display:
        so_grand_total_display = format_rupiah_display(so_grand_total)
    else:
        # Fallback to legacy total_so field
        so_grand_total = int(str(fd.get("total_so", "0")).replace(".", "")) if fd.get("total_so") else 0
        so_grand_total_display = format_rupiah_display(so_grand_total) if so_grand_total else "Rp 0"

    return {
        "pending_task": pending_task,
        "stage_order": stage_order,
        "is_accounting_pending_actor": is_accounting_pending_actor,
        "is_approver_pending_actor": is_approver_pending_actor,
        "can_act_current": can_act_current,
        "accounting_data": accounting_data,
        "matrix": matrix,
        "rcl_status_badge": rcl_status_badge,
        "next_stage_preview_label": next_stage_preview_label,
        "lampiran_items": lampiran_items,
        "history_rows": history_rows,
        "progress_step": progress_step,
        "progress_total": progress_total,
        "progress_header_label": progress_header_label,
        "so_items_display": so_items_display,
        "so_grand_total": so_grand_total,
        "so_grand_total_display": so_grand_total_display,
    }


def _task_stage_order(task) -> int:
    if task.workflow_stage_id and task.workflow_stage:
        return int(task.workflow_stage.order or 0)
    return int(task.stage_number or 0)


def build_rcl_approval_stages(
    submission,
    stages: list,
    all_sub_tasks: list,
    rcl_target_level: str = "",
    exclude_skipped: bool = False,
    hierarchy_pending: bool = False,
) -> tuple[list[dict], int]:
    """Build mutually exclusive wizard stage items for Release Credit Limit.

    Returns ``(approval_stages, current_stage_number)`` with consistent states
    across submission_detail and approve views for approved, rejected,
    needs_revision/returned, active, skipped, and stopped stages.
    """
    tasks_by_stage: dict[int, list] = {}
    for t in all_sub_tasks:
        if t.workflow_stage_id:
            tasks_by_stage.setdefault(t.workflow_stage_id, []).append(t)

    sub_status = getattr(submission, "status", "") or ""
    pending_tasks = [t for t in all_sub_tasks if t.status == "pending"]
    active_stage_order = _task_stage_order(pending_tasks[0]) if pending_tasks else None

    rejected_stage_order = None
    if sub_status == "rejected":
        rej_tasks = [t for t in all_sub_tasks if t.status == "rejected"]
        if rej_tasks:
            latest_rej = max(rej_tasks, key=lambda t: (t.id or 0))
            rejected_stage_order = _task_stage_order(latest_rej)

    returned_stage_order = None
    if sub_status == "needs_revision":
        ret_tasks = [t for t in all_sub_tasks if t.status == "returned"]
        if ret_tasks:
            latest_ret = max(ret_tasks, key=lambda t: (t.id or 0))
            returned_stage_order = _task_stage_order(latest_ret)

    if sub_status == "approved":
        current_stage_number = len(stages)
    elif sub_status == "rejected" and rejected_stage_order:
        current_stage_number = rejected_stage_order
    elif sub_status == "needs_revision" and returned_stage_order:
        current_stage_number = returned_stage_order
    elif active_stage_order:
        current_stage_number = active_stage_order
    else:
        current_stage_number = 1

    target_upper = str(rcl_target_level or "").strip().upper()
    is_undetermined = bool(hierarchy_pending or (not target_upper and sub_status not in ("approved",)))
    approval_stages = []
    for i, stage in enumerate(stages, start=1):
        if is_undetermined and stage.order > STAGE_ACCOUNTING:
            continue

        stage_tasks = tasks_by_stage.get(stage.id, [])
        approved_count = sum(1 for t in stage_tasks if t.status == "approved")

        is_skipped_by_matrix = False
        if not is_undetermined:
            if target_upper == "ASM" and stage.order in (3, 4):
                is_skipped_by_matrix = True
            elif target_upper == "NSM" and stage.order == 4:
                is_skipped_by_matrix = True

        is_rejected = False
        is_returned = False
        is_completed = False
        is_current = False
        is_stopped = False
        is_pending = False

        if is_skipped_by_matrix:
            pass
        elif sub_status == "rejected":
            if rejected_stage_order is not None and stage.order == rejected_stage_order:
                is_rejected = True
            elif rejected_stage_order is not None and stage.order < rejected_stage_order:
                if approved_count > 0:
                    is_completed = True
                else:
                    is_stopped = True
            elif rejected_stage_order is not None and stage.order > rejected_stage_order:
                is_stopped = True
            elif any(t.status == "rejected" for t in stage_tasks):
                is_rejected = True
            else:
                is_stopped = True
        elif sub_status == "needs_revision":
            if returned_stage_order is not None and stage.order == returned_stage_order:
                is_returned = True
            elif returned_stage_order is not None and stage.order < returned_stage_order:
                if approved_count > 0:
                    is_completed = True
                else:
                    is_stopped = True
            else:
                is_stopped = True
        elif sub_status == "approved":
            is_completed = True
        else:
            # Active / in-flight submission
            if active_stage_order is not None:
                if stage.order < active_stage_order and approved_count > 0:
                    is_completed = True
                elif stage.order == active_stage_order:
                    is_current = True
                else:
                    is_pending = True
            elif approved_count > 0 and not any(t.status == "pending" for t in stage_tasks):
                is_completed = True
            else:
                is_pending = True

        if exclude_skipped and is_skipped_by_matrix and not (is_current or is_rejected or is_returned):
            continue

        approval_stages.append(
            {
                "number": i,
                "name": stage.name,
                "approval_logic": stage.approval_logic,
                "total_stages": len(stages),
                "is_current": is_current,
                "is_completed": is_completed,
                "is_rejected": is_rejected,
                "is_returned": is_returned,
                "is_stopped": is_stopped,
                "is_pending": is_pending,
                "is_skipped_by_matrix": is_skipped_by_matrix,
                "is_pending_hierarchy": False,
                "tasks": stage_tasks,
                "approved_count": approved_count,
                "total_count": len(stage_tasks),
            }
        )

    if is_undetermined and sub_status != "rejected":
        approval_stages.append(
            {
                "number": 2,
                "name": PENDING_HIERARCHY_TEXT,
                "approval_logic": "any",
                "total_stages": 2,
                "is_current": False,
                "is_completed": False,
                "is_rejected": False,
                "is_returned": False,
                "is_stopped": False,
                "is_pending": False,
                "is_skipped_by_matrix": False,
                "is_pending_hierarchy": True,
                "tasks": [],
                "approved_count": 0,
                "total_count": 0,
            }
        )
        current_stage_number = 1

    return approval_stages, current_stage_number

