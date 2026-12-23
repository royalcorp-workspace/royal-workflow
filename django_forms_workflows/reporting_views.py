"""
Advanced reporting and analytics dashboard views.

Provides submission volume, approval turnaround, bottleneck stage
analysis, and status breakdowns — all computed from existing
FormSubmission, ApprovalTask, and WorkflowStage data.
"""

import csv
import json
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Count, F, Max, Min, Q
from django.db.models.functions import TruncDate, TruncMonth
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.safestring import mark_safe

from .models import ApprovalTask, FormDefinition, FormSubmission


def _get_scoped_querysets(user):
    """Return submissions and approval tasks scoped appropriately for the user."""
    if user.is_superuser or user.is_staff:
        submissions_qs = FormSubmission.objects.exclude(status="draft")
        tasks_qs = ApprovalTask.objects.all()
        return submissions_qs, tasks_qs

    submissions_qs = (
        FormSubmission.objects.filter(
            Q(submitter=user)
            | Q(approval_tasks__assigned_to=user)
            | Q(approval_tasks__assigned_group__in=user.groups.all())
        )
        .exclude(status="draft")
        .distinct()
    )
    tasks_qs = ApprovalTask.objects.filter(submission__in=submissions_qs)
    return submissions_qs, tasks_qs


@login_required
def analytics_export_csv(request):
    """Export analytics summary data as CSV (admin only)."""
    if not request.user.is_superuser:
        return HttpResponseForbidden("Akses ditolak. Fitur ini hanya untuk Administrator.")
    range_days = int(request.GET.get("days", 90))
    cutoff = timezone.now() - timedelta(days=range_days)
    form_slug = request.GET.get("form", "")

    submissions_qs, _ = _get_scoped_querysets(request.user)
    if form_slug:
        submissions_qs = submissions_qs.filter(form_definition__slug=form_slug)

    submissions_in_range = submissions_qs.filter(created_at__gte=cutoff)

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = (
        f'attachment; filename="analytics_{range_days}d.csv"'
    )

    writer = csv.writer(response)
    writer.writerow(["Date", "Form", "Status", "Submitter", "Submission ID"])
    for sub in submissions_in_range.select_related(
        "form_definition", "submitter"
    ).order_by("-created_at"):
        writer.writerow(
            [
                timezone.localtime(sub.created_at).strftime("%Y-%m-%d %H:%M")
                if sub.created_at
                else "",
                sub.form_definition.name if sub.form_definition else "",
                sub.status,
                (
                    sub.submitter.get_full_name() or sub.submitter.username
                    if sub.submitter
                    else "Anonymous"
                ),
                sub.id,
            ]
        )

    return response


@login_required
def analytics_dashboard(request):
    """Render the analytics dashboard with submission & approval metrics."""
    from .models import GroupMenuConfig, StageApprovalGroup

    user_groups = request.user.groups.all()
    has_group_dashboard_access = GroupMenuConfig.objects.filter(
        group__in=user_groups, can_access_dashboard=True
    ).exists()

    if not request.user.is_superuser and not has_group_dashboard_access:
        if request.user.is_staff:
            return redirect("forms_workflows:approval_inbox")

        is_approver = (
            ApprovalTask.objects.filter(
                Q(assigned_to=request.user) | Q(assigned_group__in=user_groups)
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

    # ── Time range filter ───────────────────────────────────────────────
    range_days = int(request.GET.get("days", 90))
    cutoff = timezone.now() - timedelta(days=range_days)
    prev_cutoff = cutoff - timedelta(days=range_days)  # Previous period
    form_slug = request.GET.get("form", "")

    # Base querysets (staff/superuser see all workflow data; regular users see own & assigned)
    submissions_qs, tasks_qs = _get_scoped_querysets(request.user)

    if form_slug:
        submissions_qs = submissions_qs.filter(form_definition__slug=form_slug)
        tasks_qs = tasks_qs.filter(submission__form_definition__slug=form_slug)

    submissions_in_range = submissions_qs.filter(created_at__gte=cutoff)
    submissions_prev = submissions_qs.filter(
        created_at__gte=prev_cutoff, created_at__lt=cutoff
    )
    tasks_in_range = tasks_qs.filter(created_at__gte=cutoff)

    # ── 1. Summary cards ────────────────────────────────────────────────
    total_submissions = submissions_in_range.count()
    prev_total = submissions_prev.count()

    status_counts = dict(
        submissions_in_range.values_list("status")
        .annotate(c=Count("id"))
        .values_list("status", "c")
    )
    prev_status_counts = dict(
        submissions_prev.values_list("status")
        .annotate(c=Count("id"))
        .values_list("status", "c")
    )

    pending_count = status_counts.get("pending_approval", 0) + status_counts.get(
        "submitted", 0
    )
    approved_count = status_counts.get("approved", 0)
    rejected_count = status_counts.get("rejected", 0)
    needs_revision_count = status_counts.get("needs_revision", 0)
    withdrawn_count = status_counts.get("withdrawn", 0)

    prev_approved = prev_status_counts.get("approved", 0)
    prev_rejected = prev_status_counts.get("rejected", 0)

    # ── 1b. Period-over-period comparison ───────────────────────────────
    def _pct_change(current, previous):
        if previous == 0:
            return None  # Can't compute change from zero
        return round(((current - previous) / previous) * 100, 1)

    total_change = _pct_change(total_submissions, prev_total)
    approved_change = _pct_change(approved_count, prev_approved)
    rejected_change = _pct_change(rejected_count, prev_rejected)

    # ── 1c. Approval rate ───────────────────────────────────────────────
    decided = approved_count + rejected_count
    approval_rate = round((approved_count / decided) * 100, 1) if decided > 0 else 0
    prev_decided = prev_approved + prev_rejected
    prev_approval_rate = (
        round((prev_approved / prev_decided) * 100, 1) if prev_decided > 0 else None
    )
    approval_rate_change = (
        round(approval_rate - prev_approval_rate, 1)
        if prev_approval_rate is not None
        else None
    )

    # ── 1d. Corporate Financial & Branch Metrics ──────────────────────────
    def _to_float(val):
        try:
            return float(str(val).replace(",", "").strip()) if val not in (None, "") else 0.0
        except (TypeError, ValueError):
            return 0.0

    def _fmt_idr(amount):
        val = int(round(amount))
        return f"{val:,}".replace(",", ".")

    cabang_set = set()
    total_biaya_nominal = 0.0
    pending_biaya_nominal = 0.0
    total_so_nominal = 0.0

    for sub in submissions_in_range.select_related("form_definition").only(
        "status", "form_data", "form_definition__slug"
    ):
        data = sub.form_data if isinstance(sub.form_data, dict) else {}
        cabang = (data.get("cabang") or "").strip()
        if cabang:
            cabang_set.add(cabang)
        slug = sub.form_definition.slug if sub.form_definition else ""
        if slug == "pengajuan-biaya":
            amt = _to_float(data.get("total_nominal"))
            total_biaya_nominal += amt
            if sub.status in ("pending_approval", "submitted", "needs_revision"):
                pending_biaya_nominal += amt
        elif slug == "release-credit-limit":
            total_so_nominal += _to_float(data.get("total_so"))

    total_cabang_count = len(cabang_set)
    total_biaya_display = _fmt_idr(total_biaya_nominal)
    pending_biaya_display = _fmt_idr(pending_biaya_nominal)
    total_so_display = _fmt_idr(total_so_nominal)

    # ── 2. Submissions per day (for line chart) ─────────────────────────
    daily_submissions = list(
        submissions_in_range.annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(count=Count("id"))
        .order_by("day")
    )

    # ── 3. Submissions per month (bar chart) ────────────────────────────
    monthly_submissions = list(
        submissions_qs.annotate(month=TruncMonth("created_at"))
        .values("month")
        .annotate(count=Count("id"))
        .order_by("month")
    )
    # Keep last 12 months
    monthly_submissions = monthly_submissions[-12:]

    # ── 4. Submissions by form (horizontal bar) ─────────────────────────
    by_form = list(
        submissions_in_range.values("form_definition__name")
        .annotate(count=Count("id"))
        .order_by("-count")[:15]
    )

    # ── 5. Status breakdown (doughnut) ──────────────────────────────────
    status_breakdown = list(
        submissions_in_range.values("status")
        .annotate(count=Count("id"))
        .order_by("-count")
    )

    # ── 6. Approval turnaround & task completion counts ───────────────────
    total_tasks_count = tasks_in_range.count()
    pending_tasks_count = tasks_in_range.filter(status="pending").count()
    completed_tasks_qs = tasks_in_range.filter(completed_at__isnull=False)
    completed_tasks_count = completed_tasks_qs.count()
    task_completion_rate = (
        round((completed_tasks_count / total_tasks_count) * 100, 1)
        if total_tasks_count > 0
        else 0
    )

    completed_tasks = completed_tasks_qs.filter(created_at__isnull=False).annotate(
        turnaround=F("completed_at") - F("created_at")
    )

    turnaround_stats = completed_tasks.aggregate(
        avg=Avg("turnaround"),
        fastest=Min("turnaround"),
        slowest=Max("turnaround"),
    )

    def _fmt_td(td):
        if not td:
            return "0"
        total_hours = td.total_seconds() / 3600
        if total_hours < 1:
            return f"{int(td.total_seconds() / 60)} mnt"
        if total_hours < 24:
            return f"{total_hours:.1f} jam"
        return f"{total_hours / 24:.1f} hr"

    turnaround = {
        "avg": _fmt_td(turnaround_stats["avg"]),
        "fastest": _fmt_td(turnaround_stats["fastest"]),
        "slowest": _fmt_td(turnaround_stats["slowest"]),
    }

    # ── 7. Bottleneck stages ────────────────────────────────────────────
    # Stages with the most pending tasks right now for user's submissions
    bottleneck_stages = list(
        tasks_qs.filter(status="pending", workflow_stage__isnull=False)
        .values(
            "workflow_stage__name", "workflow_stage__workflow__form_definition__name"
        )
        .annotate(pending=Count("id"))
        .order_by("-pending")[:10]
    )

    # ── 8. Approval turnaround by stage (for table) ─────────────────────
    stage_turnaround = list(
        completed_tasks.filter(workflow_stage__isnull=False)
        .values(
            "workflow_stage__name", "workflow_stage__workflow__form_definition__name"
        )
        .annotate(
            avg_hours=Avg("turnaround"),
            task_count=Count("id"),
        )
        .order_by("-avg_hours")[:15]
    )
    for row in stage_turnaround:
        row["avg_display"] = _fmt_td(row["avg_hours"])

    # ── 9. Top approvers ────────────────────────────────────────────────
    top_approvers = list(
        tasks_in_range.filter(completed_by__isnull=False)
        .values(
            "completed_by__username",
            "completed_by__first_name",
            "completed_by__last_name",
        )
        .annotate(completed=Count("id"))
        .order_by("-completed")[:10]
    )

    # ── Available forms for filter dropdown ─────────────────────────────
    available_forms = list(
        FormDefinition.objects.filter(is_active=True)
        .values_list("slug", "name")
        .order_by("name")
    )

    # ── 10. Overdue tasks ───────────────────────────────────────────────
    overdue_count = tasks_qs.filter(
        status="pending",
        due_date__isnull=False,
        due_date__lt=timezone.now(),
    ).count()

    # ── Serialize chart data as JSON (dates → strings) ─────────────────
    def _chart_json(data):
        """Convert queryset-style dicts with date keys to JSON-safe strings."""
        serializable = []
        for row in data:
            clean = {}
            for k, v in row.items():
                if hasattr(v, "isoformat"):
                    clean[k] = v.isoformat()
                else:
                    clean[k] = v
            serializable.append(clean)
        return mark_safe(json.dumps(serializable))

    context = {
        "range_days": range_days,
        "form_slug": form_slug,
        "available_forms": available_forms,
        # Summary cards
        "total_submissions": total_submissions,
        "pending_count": pending_count,
        "approved_count": approved_count,
        "rejected_count": rejected_count,
        "needs_revision_count": needs_revision_count,
        "withdrawn_count": withdrawn_count,
        "overdue_count": overdue_count,
        # Corporate financial & branch metrics
        "total_cabang_count": total_cabang_count,
        "total_biaya_display": total_biaya_display,
        "pending_biaya_display": pending_biaya_display,
        "total_so_display": total_so_display,
        # Period comparison
        "total_change": total_change,
        "approved_change": approved_change,
        "rejected_change": rejected_change,
        "approval_rate": approval_rate,
        "approval_rate_change": approval_rate_change,
        # Charts (JSON-serialized for Chart.js)
        "daily_submissions_json": _chart_json(daily_submissions),
        "monthly_submissions_json": _chart_json(monthly_submissions),
        "by_form_json": _chart_json(by_form),
        "status_breakdown_json": _chart_json(status_breakdown),
        # Approval metrics
        "completed_tasks_count": completed_tasks_count,
        "pending_tasks_count": pending_tasks_count,
        "total_tasks_count": total_tasks_count,
        "task_completion_rate": task_completion_rate,
        "turnaround": turnaround,
        "bottleneck_stages": bottleneck_stages,
        "stage_turnaround": stage_turnaround,
        "top_approvers": top_approvers,
    }

    return render(
        request,
        "django_forms_workflows/analytics_dashboard.html",
        context,
    )
