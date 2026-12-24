from django.urls import include, path

from . import signing_views
from . import views
from .payments import views as payment_views
from .reporting_views import analytics_dashboard, analytics_export_csv
from .sso_backends import is_sso_available
from .sync_views import sync_export_view, sync_import_view

app_name = "forms_workflows"

urlpatterns = [
    # Public signing portal for external store partners (Stage 4 SPK)
    path(
        "spk/sign/<str:token>/",
        signing_views.public_spk_signing_view,
        name="public_spk_signing",
    ),
    path(
        "spk/sign/<str:token>/submit/",
        signing_views.public_spk_submit_signature,
        name="public_spk_submit_signature",
    ),
    path(
        "spk/sign/<str:token>/reject/",
        signing_views.public_spk_reject_view,
        name="public_spk_reject",
    ),
    # Pengajuan Biaya dynamic configuration & budget endpoint
    path(
        "pengajuan-biaya/config/",
        views.pengajuan_biaya_config,
        name="pengajuan_biaya_config",
    ),
    path(
        "pengajuan-biaya/items/search/",
        views.pengajuan_biaya_items_search,
        name="pengajuan_biaya_items_search",
    ),
    # Release Credit Limit dynamic workflow & review endpoints
    path(
        "release-credit-limit/evaluate-matrix/",
        views.release_credit_limit_evaluate_matrix,
        name="rcl_evaluate_matrix",
    ),
    path(
        "release-credit-limit/review/<int:submission_id>/",
        views.release_credit_limit_review_action,
        name="rcl_review_action",
    ),
    path(
        "release-credit-limit/attachment/<int:submission_id>/<int:index>/",
        views.release_credit_limit_attachment,
        name="rcl_attachment",
    ),
    # Form list and submission
    path("", views.form_list, name="form_list"),
    path("<slug:slug>/submit/", views.form_submit, name="form_submit"),
    path("<slug:slug>/embed/", views.form_embed, name="form_embed"),
    path("<slug:slug>/qr/", views.form_qr_code, name="form_qr_code"),
    path("<slug:slug>/auto-save/", views.form_auto_save, name="form_auto_save"),
    path("<slug:slug>/preview-pdf/", views.form_preview_pdf, name="form_preview_pdf"),
    path("<slug:slug>/next-spk-number/", views.form_next_spk_number, name="form_next_spk_number"),
    # Batch import
    path(
        "<slug:slug>/batch-template/",
        views.batch_template_download,
        name="batch_template_download",
    ),
    path(
        "<slug:slug>/batch-import/",
        views.batch_import_upload,
        name="batch_import_upload",
    ),
    # User submissions
    path("my-submissions/", views.my_submissions, name="my_submissions"),
    path(
        "submissions/<int:submission_id>/",
        views.submission_detail,
        name="submission_detail",
    ),
    path(
        "submissions/<int:submission_id>/push-notification/",
        views.push_stage_notification,
        name="push_stage_notification",
    ),
    path(
        "approvals/bulk-push-notifications/",
        views.bulk_push_stage_notifications,
        name="bulk_push_stage_notifications",
    ),
    path(
        "submissions/<int:submission_id>/withdraw/",
        views.withdraw_submission,
        name="withdraw_submission",
    ),
    path(
        "submissions/<int:submission_id>/discard/",
        views.discard_draft,
        name="discard_draft",
    ),
    path(
        "submissions/<int:submission_id>/resubmit/",
        views.resubmit_submission,
        name="resubmit_submission",
    ),
    path(
        "pengajuan-biaya/export-excel/",
        views.export_pengajuan_biaya_excel,
        name="export_pengajuan_biaya_excel",
    ),
    path(
        "submissions/<int:submission_id>/submit-realisasi-biaya/",
        views.submit_realisasi_biaya,
        name="submit_realisasi_biaya",
    ),
    path(
        "submissions/<int:submission_id>/pdf/",
        views.submission_pdf,
        name="submission_pdf",
    ),
    path(
        "submissions/<int:submission_id>/pdf/<str:filename>",
        views.submission_pdf,
        name="submission_pdf_named",
    ),
    path(
        "submissions/<int:submission_id>/retry-ematerai/",
        views.retry_ematerai_stamping,
        name="retry_ematerai_stamping",
    ),
    # Managed file download
    path(
        "files/<int:file_id>/download/",
        views.download_managed_file,
        name="download_managed_file",
    ),

    # Bulk export
    path(
        "submissions/bulk-export/",
        views.bulk_export_submissions,
        name="bulk_export_submissions",
    ),
    path(
        "submissions/bulk-export-pdf/",
        views.bulk_export_submissions_pdf,
        name="bulk_export_submissions_pdf",
    ),
    # Sync API
    path("forms-sync/export/", sync_export_view, name="sync_export"),
    path("forms-sync/import/", sync_import_view, name="sync_import"),
    # Sub-workflow instances
    path(
        "sub-workflows/<int:instance_id>/",
        views.sub_workflow_detail,
        name="sub_workflow_detail",
    ),
    # Approvals
    path("approvals/", views.approval_inbox, name="approval_inbox"),
    path("approvals/completed/", views.completed_approvals, name="completed_approvals"),
    path(
        "approvals/<int:task_id>/approve/",
        views.approve_submission,
        name="approve_submission",
    ),
    path(
        "approvals/<int:task_id>/reassign/",
        views.reassign_task,
        name="reassign_task",
    ),
    # Custom success page (per-submission, supports answer piping)
    path(
        "submissions/<int:submission_id>/success/",
        views.submission_success,
        name="submission_success",
    ),
    # Public form submission confirmation (no login required)
    path(
        "submitted/",
        views.public_submission_confirmation,
        name="public_submission_confirmation",
    ),
    # Payment
    path(
        "payments/<int:submission_id>/initiate/",
        payment_views.initiate_payment,
        name="payment_initiate",
    ),
    path(
        "payments/<int:payment_record_id>/confirm/",
        payment_views.confirm_payment,
        name="payment_confirm",
    ),
    path(
        "payments/<int:submission_id>/return/",
        payment_views.payment_return,
        name="payment_return",
    ),
    path(
        "payments/<int:submission_id>/cancel/",
        payment_views.payment_cancel,
        name="payment_cancel",
    ),
    path(
        "payments/webhook/<str:provider_name>/",
        payment_views.payment_webhook,
        name="payment_webhook",
    ),
    # Analytics dashboard
    path("analytics/", analytics_dashboard, name="analytics_dashboard"),
    path("analytics/export/", analytics_export_csv, name="analytics_export_csv"),
    # Notification preferences (self-service per-user opt-out)
    path(
        "preferences/notifications/",
        views.notification_preferences,
        name="notification_preferences",
    ),
    # User self-service profile & password management
    path("profile/", views.user_profile, name="user_profile"),
    # Authenticated storage file proxy (handles private MinIO/S3 & local media)
    path("files/view/", views.serve_storage_file, name="serve_storage_file"),
    # Form submission hub (direct landing from sidebar menu)
    path("<slug:slug>/", views.form_submission_hub, name="form_submission_hub"),
    # Server-side DataTables AJAX endpoints
    path("my-submissions/data/", views.my_submissions_ajax, name="my_submissions_ajax"),
    path("approvals/data/", views.approval_inbox_ajax, name="approval_inbox_ajax"),
    path(
        "approvals/completed/data/",
        views.completed_approvals_ajax,
        name="completed_approvals_ajax",
    ),
]

# Conditionally include SSO URLs if SSO dependencies are available
if is_sso_available():
    urlpatterns += [
        path("sso/", include("django_forms_workflows.sso_urls")),
    ]
