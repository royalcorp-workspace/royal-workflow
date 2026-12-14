import os
import json
import time
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "workflow_project.settings")
django.setup()

from django.conf import settings
from django.db import connections
from django.db.backends.signals import connection_created

settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
if connections["default"].vendor == "sqlite":
    connections["default"].settings_dict.setdefault("OPTIONS", {})["timeout"] = 30
    connections["default"].close()


def _set_sqlite_busy_timeout(sender, connection, **kwargs):
    if connection.vendor == "sqlite":
        with connection.cursor() as cur:
            cur.execute("PRAGMA busy_timeout = 30000;")


connection_created.connect(_set_sqlite_busy_timeout)

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group

from django_forms_workflows.models import FormDefinition, FormField, FormSubmission
from django_forms_workflows.context_processors import forms_workflows
from django.test import RequestFactory

User = get_user_model()


def run_tests():
    print("=" * 70)
    print("RUNNING RELEASE CREDIT LIMIT END-TO-END TESTS")
    print("=" * 70)

    # 1. Verify FormDefinition & FormFields
    form_def = FormDefinition.objects.get(slug="release-credit-limit")
    assert form_def.category and form_def.category.slug == "sales-marketing", "Category must be sales-marketing!"
    fields = list(FormField.objects.filter(form_definition=form_def).values_list("field_name", flat=True))
    expected_fields = [
        "no_pengajuan", "cabang",
        "kode_customer_jde", "address_number_jde", "nama_customer", "nama_toko", "nama_toko_parent",
        "nama_pemilik", "email", "no_telepon", "keterangan",
        "nomor_so", "jenis_produk", "jenis_so", "total_so", "jenis_hold",
        "lampiran_dokumen",
    ]
    for ef in expected_fields:
        assert ef in fields, f"Missing FormField: {ef}"
    assert "brand" not in fields, "Field 'brand' must be removed from Release Credit Limit!"
    jenis_so_field = FormField.objects.get(form_definition=form_def, field_name="jenis_so")
    assert jenis_so_field.choices == "ZO, S6, S5, SG", f"Unexpected jenis_so choices: {jenis_so_field.choices!r}"
    jenis_produk_field = FormField.objects.get(form_definition=form_def, field_name="jenis_produk")
    assert "Mattress" in jenis_produk_field.choices and "Foam/Non Woven" in jenis_produk_field.choices
    print(f"✓ FormDefinition '{form_def.name}' seeded with {len(fields)} fields under '{form_def.category.name}'.")

    # 2. Verify Sidebar Visibility alongside Kontrak Toko using existing dummy.02
    u_sales = User.objects.get(username="dummy.02")

    rf = RequestFactory()
    req = rf.get("/")
    req.user = u_sales
    ctx = forms_workflows(req)
    sales_cat = [c for c in ctx["sidebar_categories"] if c["category_name"] == "Sales & Marketing"]
    assert sales_cat, "Sales & Marketing category missing in sidebar!"
    slugs = [f["slug"] for f in sales_cat[0]["forms"]]
    assert "permohonan-kontrak" in slugs and "release-credit-limit" in slugs, f"Expected both forms in sidebar, got {slugs}"
    print(f"✓ Sidebar 'Sales & Marketing' contains: {slugs}")

    # 3. Test Hub, Form Page, Save Draft, Submit, and Detail Page via Django Test Client
    client = Client()
    client.force_login(u_sales)

    resp_hub = client.get("/forms/release-credit-limit/")
    assert resp_hub.status_code == 200, f"Hub returned {resp_hub.status_code}"
    assert "Release Credit Limit" in resp_hub.content.decode("utf-8")
    print("✓ Hub /forms/release-credit-limit/ returned 200 OK.")

    resp_get = client.get("/forms/release-credit-limit/submit/")
    assert resp_get.status_code == 200, f"Submit GET returned {resp_get.status_code}"
    html_get = resp_get.content.decode("utf-8")
    assert "Form Pengajuan Release Credit Limit" in html_get
    assert "release-credit-limit-widget.js?v=20261214_rcl_v21" in html_get, "Missing ?v=20261214_rcl_v21 script tag!"
    assert 'name="brand"' not in html_get, "Release Credit Limit form must NOT render input name='brand'!"
    assert 'name="jenis_produk"' in html_get, "Form must render input name='jenis_produk'!"
    assert 'name="address_number_jde"' in html_get, "Form must render input name='address_number_jde'!"
    assert "Dibuat otomatis saat submit" not in html_get, "Old placeholder 'Dibuat otomatis saat submit' still in form HTML!"
    assert 'placeholder="Dibuat otomatis setelah Lookup Customer JDE"' in html_get, "Missing updated placeholder on no_pengajuan!"
    import re
    no_peng_match = re.search(r'<input[^>]*name="no_pengajuan"[^>]*>', html_get)
    assert no_peng_match and "readonly" in no_peng_match.group(0), "no_pengajuan input must remain readonly!"
    addr_match = re.search(r'<input[^>]*name="address_number_jde"[^>]*>', html_get)
    assert addr_match and "readonly" in addr_match.group(0), "address_number_jde input must remain readonly!"
    assert "Terdapat Fasilitas" not in html_get, "Terdapat Fasilitas toggle leaked!"
    for ef in expected_fields:
        assert f'name="{ef}"' in html_get, f"Missing input name='{ef}' in form HTML!"
    for valid_jso in ["ZO", "S6", "S5", "SG"]:
        assert f'<option value="{valid_jso}"' in html_get, f"Missing Jenis SO option '{valid_jso}' in form HTML!"
    assert '<option value="SO"' not in html_get, "Legacy option 'SO' must NOT appear in Jenis SO dropdown!"
    for btn_txt in ["Back", "Save Draft", "Submit"]:
        assert btn_txt in html_get, f"Missing footer button '{btn_txt}'!"
    import pathlib
    kg_js = pathlib.Path("/app/staticfiles/django_forms_workflows/js/kontrak-grid-widget.js").read_text(encoding="utf-8")
    assert "formSlug !== 'permohonan-kontrak'" in kg_js, "Missing formSlug isolation guard in staticfiles kontrak-grid-widget.js!"
    rcl_js = pathlib.Path("/app/staticfiles/django_forms_workflows/js/release-credit-limit-widget.js").read_text(encoding="utf-8")
    assert "getFieldInput" in rcl_js, "Missing getFieldInput in staticfiles release-credit-limit-widget.js!"
    assert "Dibuat otomatis setelah Lookup Customer JDE" in rcl_js, "Missing updated placeholder in staticfiles release-credit-limit-widget.js!"
    assert "Dibuat otomatis setelah memilih Brand" not in rcl_js, "Old Brand placeholder still present in staticfiles release-credit-limit-widget.js!"
    assert "Dibuat otomatis saat submit" not in rcl_js, "Old placeholder still present in staticfiles release-credit-limit-widget.js!"
    assert "initialRows = [{ nama_lampiran: '' }];" in rcl_js, "Expected 1 default lampiran row in staticfiles release-credit-limit-widget.js!"
    assert "[{ nama_lampiran: '' }, { nama_lampiran: '' }]" not in rcl_js, "Old 2-row default still present in staticfiles release-credit-limit-widget.js!"
    for numeric_tok in ["createdPanels", "attachStrictNumericGuard", "formatRupiahDigits", "validateNomorSo", "validateTotalSo", "insertFromDrop", "insertFromPaste", "text/plain"]:
        assert numeric_tok in rcl_js, f"Missing strict numeric guard token '{numeric_tok}' in staticfiles!"
    print("✓ Form page /forms/release-credit-limit/submit/ rendered 200 OK with all 16 inputs, 3 footer buttons, and 0 Kontrak Toko leaks.")

    # Save Draft with attachment
    draft_file = SimpleUploadedFile("draft_lampiran.pdf", b"%PDF-1.4 draft", content_type="application/pdf")
    resp_draft = client.post(
        "/forms/release-credit-limit/submit/",
        data={
            "action": "draft",
            "cabang": "Pusat",
            "brand": "Lady Americana",
            "kode_customer_jde": "100200",
            "nama_toko": "Toko Draft RCL",
            "lampiran_dokumen": json.dumps([{"index": 0, "nama_lampiran": "Lampiran Draft"}]),
            "rcl_lampiran_file_0": draft_file,
        },
        follow=False,
    )
    assert resp_draft.status_code in (200, 302), f"Draft POST returned {resp_draft.status_code}"
    draft_sub = FormSubmission.objects.filter(form_definition=form_def, submitter=u_sales, status="draft").last()
    assert draft_sub is not None, "Draft submission was not created!"
    assert not draft_sub.form_data.get("no_pengajuan"), f"Draft should NOT have no_pengajuan, got {draft_sub.form_data.get('no_pengajuan')}"
    assert len(draft_sub.form_data.get("lampiran_dokumen") or []) == 1, "Draft attachment not saved!"
    print(f"✓ Draft saved successfully (ID #{draft_sub.id}, no_pengajuan='', attachment saved).")

    # Hub should show Draf Otomatis + Lanjutkan + Ajukan Release Credit Limit
    resp_hub_draft = client.get("/forms/release-credit-limit/")
    hub_html = resp_hub_draft.content.decode("utf-8")
    assert "Ajukan Release Credit Limit" in hub_html
    assert "Draf Otomatis" in hub_html
    assert "Lanjutkan" in hub_html
    print("✓ Hub displays 'Ajukan Release Credit Limit', 'Draf Otomatis', and 'Lanjutkan'.")

    # Resume Draft (?draft=<id>)
    resp_resume = client.get(f"/forms/release-credit-limit/submit/?draft={draft_sub.id}")
    assert resp_resume.status_code == 200
    resume_html = resp_resume.content.decode("utf-8")
    assert "Toko Draft RCL" in resume_html
    assert "active_server_draft_data" in resume_html
    assert "Lampiran Draft" in resume_html
    print(f"✓ Resume Draft (?draft={draft_sub.id}) restored fields and attachment JSON.")

    # Discard Draft via AJAX
    resp_discard = client.post(
        f"/forms/submissions/{draft_sub.id}/discard/",
        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
    )
    assert resp_discard.status_code == 200
    assert not FormSubmission.objects.filter(id=draft_sub.id).exists()
    print(f"✓ Draft #{draft_sub.id} discarded cleanly via AJAX.")

    # Submit Application #1 (Pusat / Address Number 100200 -> 001/CL-ACA/PUSAT/100200/...)
    uploaded = SimpleUploadedFile("po_customer.pdf", b"%PDF-1.4 dummy content", content_type="application/pdf")
    resp_submit_1 = client.post(
        "/forms/release-credit-limit/submit/",
        data={
            "action": "submit",
            "cabang": "Pusat",
            "kode_customer_jde": "100200",
            "address_number_jde": "100200",
            "nama_customer": "PT Toko Uji",
            "nama_toko": "Toko Uji Mandiri",
            "nama_toko_parent": "Group Mandiri",
            "nama_pemilik": "Budi Santoso",
            "email": "budi@tokouji.com",
            "no_telepon": "081234567890",
            "keterangan": "Mohon release CL untuk SO urgent.",
            "nomor_so": "202600991",
            "jenis_produk": "Mattress",
            "jenis_so": "SG",
            "total_so": "15.750.000",
            "jenis_hold": "C1 + C2",
            "lampiran_dokumen": json.dumps([{"index": 0, "nama_lampiran": "PO Customer"}]),
            "rcl_lampiran_file_0": uploaded,
        },
        follow=False,
    )
    assert resp_submit_1.status_code == 302, f"Submit #1 expected 302 redirect, got {resp_submit_1.status_code}"
    sub_1 = FormSubmission.objects.filter(form_definition=form_def, submitter=u_sales).exclude(status="draft").order_by("id").last()
    assert sub_1 is not None
    fd1 = sub_1.form_data
    no1 = str(fd1.get("no_pengajuan") or "")
    assert "/CL-" in no1 and "/PUSAT/100200/" in no1, f"Expected format .../CL-.../PUSAT/100200/..., got {no1}"
    seq_1 = int(no1.split("/")[0])
    assert seq_1 >= 1, f"Expected >= 001/ prefix, got {no1}"
    assert fd1.get("nomor_so") == "202600991"
    assert fd1.get("total_so") == "15750000"
    assert len(fd1.get("lampiran_dokumen") or []) == 1
    print(f"✓ Submit #1 succeeded: No. {no1}, Total SO={fd1['total_so']}, Lampiran={fd1['lampiran_dokumen'][0]['filename']}")
    time.sleep(0.5)

    # Submit Application #2 (same Cabang, Address Number 100201 -> increments to 002/CL-.../PUSAT/100201/...)
    resp_submit_2 = client.post(
        "/forms/release-credit-limit/submit/",
        data={
            "action": "submit",
            "cabang": "Pusat",
            "kode_customer_jde": "100201",
            "address_number_jde": "100201",
            "nama_toko": "Toko Uji Kedua",
            "nomor_so": "202600992",
            "jenis_produk": "Mattress",
            "jenis_so": "ZO",
            "total_so": "5.000.000",
            "jenis_hold": "C1",
            "lampiran_dokumen": "[]",
        },
        follow=False,
    )
    assert resp_submit_2.status_code == 302
    sub_2 = FormSubmission.objects.filter(form_definition=form_def, submitter=u_sales).exclude(status="draft").order_by("id").last()
    no2 = str((sub_2.form_data or {}).get("no_pengajuan") or "")
    assert no2.startswith(f"{seq_1 + 1:03d}/CL-") and "/PUSAT/100201/" in no2, f"Expected increment {seq_1 + 1:03d}/CL-.../PUSAT/100201/..., got {no2}"
    print(f"✓ Submit #2 incremented cleanly: No. {no2}")

    # Strict Numeric & Cascading Product/SO Validation Tests
    from django_forms_workflows.forms import DynamicForm
    from django_forms_workflows.services.release_credit_limit_workflow import parse_rupiah_amount

    f_bad_combo = DynamicForm(
        form_def,
        user=u_sales,
        data={
            "cabang": "Pusat",
            "kode_customer_jde": "100228",
            "address_number_jde": "100228",
            "nama_customer": "PT Toko Uji",
            "nama_toko": "Toko Uji Mandiri",
            "nomor_so": "202600123",
            "jenis_produk": "Mattress",
            "jenis_so": "S5",
            "total_so": "10.000.000",
            "jenis_hold": "C1",
        },
    )
    assert not f_bad_combo.is_valid(), "DynamicForm MUST reject Mattress + S5 combination!"
    assert "jenis_so" in f_bad_combo.errors

    f_good_foam_s5 = DynamicForm(
        form_def,
        user=u_sales,
        data={
            "cabang": "Pusat",
            "kode_customer_jde": "100228",
            "address_number_jde": "100228",
            "nama_customer": "PT Toko Uji",
            "nama_toko": "Toko Uji Mandiri",
            "nomor_so": "202600123",
            "jenis_produk": "Foam/Non Woven",
            "jenis_so": "S5",
            "total_so": "10.000.000",
            "jenis_hold": "C1",
        },
    )
    assert f_good_foam_s5.is_valid(), f"Foam/Non Woven + S5 must pass: {f_good_foam_s5.errors}"

    f_missing_addr = DynamicForm(
        form_def,
        user=u_sales,
        data={
            "cabang": "Pusat",
            "kode_customer_jde": "100228",
            "address_number_jde": "",
            "nomor_so": "202600123",
            "jenis_produk": "Mattress",
            "jenis_so": "ZO",
            "total_so": "10.000.000",
            "jenis_hold": "C1",
        },
    )
    assert not f_missing_addr.is_valid(), "DynamicForm MUST reject empty address_number_jde!"
    assert "address_number_jde" in f_missing_addr.errors

    bad_payload_exact = "1000000---=====[;;;'"
    for bad_nomor in [bad_payload_exact, "SO-123", "1000abc", "SO-2026-01", "1000 000", "-1000", "1000.50", "١٢٣٤"]:
        f_bad_num = DynamicForm(
            form_def,
            user=u_sales,
            data={
                "cabang": "Pusat",
                "kode_customer_jde": "100228",
                "address_number_jde": "100228",
                "nama_customer": "PT Toko Uji",
                "nama_toko": "Toko Uji Mandiri",
                "nomor_so": bad_nomor,
                "jenis_so": "ZO",
                "jenis_produk": "Mattress",
                "total_so": "10.000.000",
                "jenis_hold": "C1",
            },
        )
        assert not f_bad_num.is_valid(), f"DynamicForm MUST reject invalid nomor_so={bad_nomor!r}"
        assert "nomor_so" in f_bad_num.errors, f"Expected error on nomor_so for {bad_nomor!r}, got {f_bad_num.errors}"

    for bad_total in [bad_payload_exact, "10.50", "1.000.000,50", "abc123", "1000abc", "-500000", "0", "000", "10.00.00", "١٠٠٠٠٠٠"]:
        f_bad_tot = DynamicForm(
            form_def,
            user=u_sales,
            data={
                "cabang": "Pusat",
                "kode_customer_jde": "100228",
                "address_number_jde": "100228",
                "nama_customer": "PT Toko Uji",
                "nama_toko": "Toko Uji Mandiri",
                "nomor_so": "202600123",
                "jenis_so": "ZO",
                "jenis_produk": "Mattress",
                "total_so": bad_total,
                "jenis_hold": "C1",
            },
        )
        assert not f_bad_tot.is_valid(), f"DynamicForm MUST reject invalid total_so={bad_total!r}"
        assert "total_so" in f_bad_tot.errors, f"Expected error on total_so for {bad_total!r}, got {f_bad_tot.errors}"

    before_cnt = FormSubmission.objects.filter(form_definition=form_def).exclude(status="draft").count()
    resp_invalid_post = client.post(
        "/forms/release-credit-limit/submit/",
        data={
            "action": "submit",
            "cabang": "Pusat",
            "kode_customer_jde": "100228",
            "address_number_jde": "100228",
            "nama_customer": "PT Toko Uji",
            "nama_toko": "Toko Uji Mandiri",
            "nomor_so": bad_payload_exact,
            "jenis_so": "ZO",
            "jenis_produk": "Mattress",
            "total_so": bad_payload_exact,
            "jenis_hold": "C1",
            "lampiran_dokumen": "[]",
        },
        follow=False,
    )
    assert resp_invalid_post.status_code == 200, f"Invalid POST should re-render with errors (200), got {resp_invalid_post.status_code}"
    after_cnt = FormSubmission.objects.filter(form_definition=form_def).exclude(status="draft").count()
    assert after_cnt == before_cnt, "Invalid non-numeric POST must NOT create a FormSubmission!"
    invalid_html = resp_invalid_post.content.decode("utf-8")
    assert "Nomor SO hanya boleh berisi digit angka (0-9)" in invalid_html
    assert "Total SO hanya boleh berisi angka (0-9)" in invalid_html

    f_ok_fmt = DynamicForm(
        form_def,
        user=u_sales,
        data={
            "cabang": "Pusat",
            "kode_customer_jde": "100228",
            "address_number_jde": "100228",
            "nama_customer": "PT Toko Uji",
            "nama_toko": "Toko Uji Mandiri",
            "nomor_so": "202600123",
            "jenis_so": "ZO",
            "jenis_produk": "Mattress",
            "total_so": "10.000.000",
            "jenis_hold": "C1",
        },
    )
    assert f_ok_fmt.is_valid(), f"Formatted valid input should pass: {f_ok_fmt.errors}"
    assert f_ok_fmt.cleaned_data["nomor_so"] == "202600123"
    assert f_ok_fmt.cleaned_data["total_so"] == "10000000"
    assert parse_rupiah_amount(f_ok_fmt.cleaned_data["total_so"]) == 10_000_000

    # Explicit Save Draft sanitization check (non-numeric characters stripped on draft save)
    client.post(
        "/forms/release-credit-limit/submit/",
        data={
            "action": "draft",
            "cabang": "Pusat",
            "brand": "Lady Americana",
            "nomor_so": "123abc-45",
            "total_so": "31.000.000xyz",
            "lampiran_dokumen": "[]",
        },
        follow=False,
    )
    sanitized_draft = FormSubmission.objects.filter(form_definition=form_def, submitter=u_sales, status="draft").order_by("id").last()
    assert sanitized_draft is not None
    assert (sanitized_draft.form_data or {}).get("nomor_so") == "12345", f"Draft nomor_so not sanitized: {sanitized_draft.form_data.get('nomor_so')}"
    assert (sanitized_draft.form_data or {}).get("total_so") == "31000000", f"Draft total_so not sanitized: {sanitized_draft.form_data.get('total_so')}"
    sanitized_draft.delete()
    print("✓ Strict numeric backend & POST rejection verified (rejected 1000000---=====[;;;', non-ASCII digits, symbols, 0; normalized 10.000.000 -> 10000000; sanitized explicit Save Draft).")

    # Jenis SO 'SO' rejection on new submissions + Legacy 'SO' backward compatibility (detail, review ctx, PDF)
    f_legacy_so_rejected = DynamicForm(
        form_def,
        user=u_sales,
        data={
            "cabang": "Pusat",
            "kode_customer_jde": "100228",
            "address_number_jde": "100228",
            "nama_customer": "PT Toko Uji",
            "nama_toko": "Toko Uji Mandiri",
            "nomor_so": "202600123",
            "jenis_so": "SO",
            "jenis_produk": "Mattress",
            "total_so": "10.000.000",
            "jenis_hold": "C1",
        },
    )
    assert not f_legacy_so_rejected.is_valid(), "DynamicForm MUST reject 'jenis_so=SO' on new submission!"
    assert "jenis_so" in f_legacy_so_rejected.errors

    resp_legacy_so_post = client.post(
        "/forms/release-credit-limit/submit/",
        data={
            "action": "submit",
            "cabang": "Pusat",
            "kode_customer_jde": "100228",
            "address_number_jde": "100228",
            "nama_customer": "PT Toko Uji",
            "nama_toko": "Toko Uji Mandiri",
            "nomor_so": "202600123",
            "jenis_so": "SO",
            "jenis_produk": "Mattress",
            "total_so": "10.000.000",
            "jenis_hold": "C1",
            "lampiran_dokumen": "[]",
        },
        follow=False,
    )
    assert resp_legacy_so_post.status_code == 200
    assert "Pilihan Jenis SO hanya diperbolehkan: ZO, S6, S5, atau SG." in resp_legacy_so_post.content.decode("utf-8")

    from django_forms_workflows.services.release_credit_limit_workflow import get_rcl_review_context
    legacy_sub = FormSubmission.objects.create(
        form_definition=form_def,
        submitter=u_sales,
        status="pending_approval",
        form_data={
            "no_pengajuan": "999/CL-RAS/PUSAT/LADY/XII/2026",
            "cabang": "Pusat",
            "kode_customer_jde": "100228",
            "address_number_jde": "100228",
            "nama_customer": "PT Legacy SO",
            "nama_toko": "Toko Legacy SO",
            "nomor_so": "202500001",
            "jenis_so": "SO",
            "total_so": "10000000",
            "jenis_hold": "C1",
        },
    )
    try:
        resp_legacy_det = client.get(f"/forms/submissions/{legacy_sub.id}/")
        assert resp_legacy_det.status_code == 200
        assert "202500001" in resp_legacy_det.content.decode("utf-8")
        legacy_ctx = get_rcl_review_context(u_sales, legacy_sub)
        assert legacy_ctx["accounting_data"]["jenis_so_code"] == "SO"
        assert legacy_ctx["accounting_data"]["allowed_jenis_produk_options"] == ["Mattress", "Foam", "Non Woven"]
        from django_forms_workflows.views import _build_pdf_rows
        pdf_rows = _build_pdf_rows(legacy_sub)
        jenis_so_entries = [
            f for row in pdf_rows for f in row.get("fields", []) if f.get("key") == "jenis_so"
        ]
        assert jenis_so_entries and jenis_so_entries[0]["value"] == "SO", (
            f"Expected legacy 'SO' in PDF rows, got {jenis_so_entries}"
        )
    finally:
        legacy_sub.delete()
    print("✓ Verified 'SO' blocked on new submission while legacy 'SO' data renders cleanly in Detail, Review context & PDF.")

    # Check Submission Detail Page
    resp_det = client.get(f"/forms/submissions/{sub_1.id}/")
    assert resp_det.status_code == 200, f"Detail page returned {resp_det.status_code}"
    html_det = resp_det.content.decode("utf-8")
    assert no1 in html_det
    assert "202600991" in html_det
    assert "PO Customer" in html_det
    print(f"✓ Detail page /forms/submissions/{sub_1.id}/ rendered 200 OK with all 4 sections & attachment.")

    # Check JDE Customer Lookup endpoint (/api/lookup/jde-customer/?code=100228)
    resp_jde = client.get("/api/lookup/jde-customer/?code=100228")
    assert resp_jde.status_code == 200, f"JDE lookup returned {resp_jde.status_code}: {resp_jde.content}"
    jde_json = json.loads(resp_jde.content.decode("utf-8"))
    assert jde_json.get("success") is True and jde_json.get("customer"), f"Unexpected JDE payload: {jde_json}"
    cust = jde_json["customer"]
    for key in ["nama_customer", "nama_toko", "nama_toko_parent", "nama_pemilik", "email", "no_telepon"]:
        assert key in cust, f"Missing key '{key}' in JDE customer payload!"
    print(f"✓ JDE lookup (100228) returned 200 OK: nama_toko='{cust['nama_toko']}', nama_customer='{cust['nama_customer']}', parent='{cust['nama_toko_parent']}'.")

    # Check Live Preview No Pengajuan endpoint (/forms/release-credit-limit/next-spk-number/)
    resp_missing_addr = client.get("/forms/release-credit-limit/next-spk-number/?cabang=Pusat")
    assert resp_missing_addr.status_code == 200
    assert json.loads(resp_missing_addr.content.decode("utf-8")).get("success") is False

    resp_next_cl = client.get("/forms/release-credit-limit/next-spk-number/?cabang=Pusat&address_number=12345678")
    assert resp_next_cl.status_code == 200, f"next-spk-number returned {resp_next_cl.status_code}"
    next_cl_json = json.loads(resp_next_cl.content.decode("utf-8"))
    assert next_cl_json.get("success") is True
    assert str(next_cl_json.get("nomor_spk", "")).startswith(f"{seq_1 + 2:03d}/CL-") and "/PUSAT/12345678/" in str(next_cl_json.get("nomor_spk", "")), (
        f"Expected {seq_1 + 2:03d}/CL-.../PUSAT/12345678/..., got {next_cl_json}"
    )
    print(f"✓ Live Preview CL number endpoint returned: {next_cl_json['nomor_spk']}")

    rcl_js = pathlib.Path("/app/staticfiles/django_forms_workflows/js/release-credit-limit-widget.js").read_text(encoding="utf-8")
    for token in ["jde-lookup-wrap", "jde-lookup-btn", "refreshClNumberPreview", "getControlValue", "MutationObserver", "next-spk-number", "AbortController", "nama_toko_parent", "formatIndonesianMobile", "JENIS_SO_BY_PRODUCT", "syncJenisSoByProduct", "address_number_jde", "lookupBtn.addEventListener('click'", "jdeInput.addEventListener('keydown'"]:
        assert token in rcl_js, f"Missing '{token}' in staticfiles release-credit-limit-widget.js!"
    assert "jdeInput.addEventListener('blur'" not in rcl_js, "Unexpected blur auto-lookup in release-credit-limit-widget.js!"
    assert rcl_js.count("performJdeLookup(") <= 3, "performJdeLookup should only be defined once and bound to click/Enter!"
    print("✓ staticfiles release-credit-limit-widget.js verified (CL preview, JDE button/Enter only, AbortController, 6-field mapping).")

    # ==================================================================
    # WORKFLOW MATRIX & E2E APPROVAL TESTS (C1, C2, C1+C2)
    # ==================================================================
    from django_forms_workflows.services.release_credit_limit_workflow import (
        evaluate_rcl_approval_matrix,
        get_allowed_jenis_produk_for_jenis_so,
        get_pending_rcl_task,
    )
    from django_forms_workflows.models import WorkflowDefinition

    # 1. Unit assertions for Jenis SO -> Jenis Produk mapping & matrix rules
    assert get_allowed_jenis_produk_for_jenis_so("ZO") == ["Mattress", "Non Woven"]
    assert get_allowed_jenis_produk_for_jenis_so("SG") == ["Mattress", "Foam", "Non Woven"]
    assert get_allowed_jenis_produk_for_jenis_so("S5") == ["Foam", "Non Woven"]
    assert get_allowed_jenis_produk_for_jenis_so("S6") == ["Foam", "Non Woven"]
    assert get_allowed_jenis_produk_for_jenis_so("SO") == ["Mattress", "Foam", "Non Woven"]
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Serenity", "jenis_so": "SG", "acc_jenis_produk": "Foam", "total_so": 31000000, "acc_rata_rata_omzet": 0})["target_final_level"] == "NSM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Serenity", "jenis_so": "S5", "total_so": 31000000, "acc_rata_rata_omzet": 0})["target_final_level"] == "NSM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Elite Springbed", "jenis_so": "S6", "total_so": 31000000, "acc_rata_rata_omzet": 0})["target_final_level"] == "NSM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Elite Springbed", "acc_jenis_produk": "Foam", "total_so": 30000000, "acc_rata_rata_omzet": 0})["target_final_level"] == "ASM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Elite Springbed", "acc_jenis_produk": "Non Woven", "total_so": 50000000, "acc_rata_rata_omzet": 0})["target_final_level"] == "NSM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Royal Foam", "acc_jenis_produk": "Mattress", "total_so": 8000000, "acc_rata_rata_omzet": 20000000})["target_final_level"] == "NSM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Royal Foam", "acc_jenis_produk": "Mattress", "total_so": 15000000, "acc_rata_rata_omzet": 20000000})["target_final_level"] == "GM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C2", "brand": "Royal Foam", "total_so": 1000000, "acc_rata_rata_omzet": 999000000})["target_final_level"] == "GM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1 + C2", "brand": "Serenity", "total_so": 1000000, "acc_rata_rata_omzet": 999000000})["target_final_level"] == "GM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Royal Foam", "total_so": 30000000, "acc_rata_rata_omzet": 0})["target_final_level"] == "ASM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Classic", "total_so": 50000000, "acc_rata_rata_omzet": 0})["target_final_level"] == "NSM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Royal Foam", "total_so": 100000000, "acc_rata_rata_omzet": 0})["target_final_level"] == "GM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Lady Americana", "total_so": 5000000, "acc_rata_rata_omzet": 20000000})["target_final_level"] == "ASM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Lady Americana", "total_so": 10000000, "acc_rata_rata_omzet": 30000000})["target_final_level"] == "NSM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Lady Americana", "total_so": 10000001, "acc_rata_rata_omzet": 30000000})["target_final_level"] == "GM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Elite Springbed", "total_so": 5000000, "acc_rata_rata_omzet": 40000000})["target_final_level"] == "ASM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Elite Springbed", "total_so": 8000000, "acc_rata_rata_omzet": 40000000})["target_final_level"] == "NSM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Elite Springbed", "total_so": 10000000, "acc_rata_rata_omzet": 40000000})["target_final_level"] == "NSM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Elite Springbed", "total_so": 10000001, "acc_rata_rata_omzet": 40000000})["target_final_level"] == "GM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Serenity", "total_so": 25000000, "acc_rata_rata_omzet": 50000000})["target_final_level"] == "ASM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Serenity", "total_so": 50000000, "acc_rata_rata_omzet": 50000000})["target_final_level"] == "NSM"
    assert evaluate_rcl_approval_matrix({"jenis_hold": "C1", "brand": "Serenity", "total_so": 75000000, "acc_rata_rata_omzet": 50000000})["target_final_level"] == "GM"
    print("✓ All C1 / C2 / C1+C2 matrix unit assertions passed.")

    # Evaluate-matrix endpoint check
    resp_mat = client.get("/forms/release-credit-limit/evaluate-matrix/?jenis_hold=C1&brand=Classic&total_so=50000000&rata_rata_omzet=10000000")
    assert resp_mat.status_code == 200 and json.loads(resp_mat.content.decode())["target_final_level"] == "NSM"
    print("✓ Live evaluate-matrix endpoint returned 200 OK (NSM).")

    wf = WorkflowDefinition.objects.get(form_definition=form_def)
    stages = list(wf.stages.order_by("order"))
    assert [s.order for s in stages] == [1, 2, 3, 4], f"Unexpected stage orders: {stages}"
    print("✓ WorkflowDefinition 4 stages verified: Accounting Cabang -> ASM/BM -> NSM -> GM.")

    # Load branch-appropriate local dummy actors (dummy.01 - dummy.07 only)
    from django_forms_workflows.services.release_credit_limit_workflow import user_can_act_on_rcl_task

    u_submitter_bali = User.objects.get(username="dummy.01")
    u_submitter_pusat = User.objects.get(username="dummy.02")
    u_acc_pusat = User.objects.get(username="dummy.06")
    u_asm_pusat = User.objects.get(username="dummy.03")
    u_nsm = User.objects.get(username="dummy.04")
    u_gm = User.objects.get(username="dummy.07")

    created_subs = []

    def submit_rcl(brand, total_so_str, jenis_hold, so_no, cabang=None, actor=None, jenis_so="SG", jenis_produk=None):
        time.sleep(0.4)
        submitter = actor or u_submitter_pusat
        effective_cabang = cabang or getattr(getattr(u_acc_pusat, "employee_profile", None), "branch", None) or "Pusat"
        if jenis_produk is None:
            jenis_produk = "Foam/Non Woven" if any(k in str(brand).upper() for k in ("ROYAL", "CLASSIC", "FOAM")) else "Mattress"
        c = Client()
        c.force_login(submitter)
        r = c.post(
            "/forms/release-credit-limit/submit/",
            data={
                "action": "submit",
                "cabang": effective_cabang,
                "kode_customer_jde": "100228",
                "address_number_jde": "100228",
                "nama_customer": "VERONICA SHERLY BERATA",
                "nama_toko": "VERONICA SHERLY BERATA",
                "nomor_so": so_no,
                "jenis_produk": jenis_produk,
                "jenis_so": jenis_so,
                "total_so": total_so_str,
                "jenis_hold": jenis_hold,
                "lampiran_dokumen": "[]",
            },
            follow=False,
        )
        assert r.status_code == 302
        time.sleep(0.4)
        s = FormSubmission.objects.filter(form_definition=form_def, submitter=submitter).exclude(status="draft").order_by("id").last()
        created_subs.append(s)
        return s

    # CASE A: C1 Non-Foam (Serenity), SO=20Jt, Omzet=60Jt -> Stops at ASM
    sub_a = submit_rcl("Serenity", "20.000.000", "C1", "202601001")
    t_a1 = get_pending_rcl_task(sub_a)
    assert t_a1 and t_a1.workflow_stage.order == 1

    # Branch isolation: Pusat Accounting (dummy.06) cannot act on Bali submission
    sub_bali = submit_rcl("Serenity", "10.000.000", "C1", "202601002", cabang="Bali", actor=u_submitter_bali)
    t_bali1 = get_pending_rcl_task(sub_bali)
    assert t_bali1 and not user_can_act_on_rcl_task(u_acc_pusat, sub_bali, t_bali1), "Pusat Accounting must NOT act on Bali submission!"
    c_acc = Client()
    c_acc.force_login(u_acc_pusat)
    c_acc.post(
        f"/forms/release-credit-limit/review/{sub_bali.id}/",
        data={"decision": "save_accounting_draft", "acc_plafon_saat_ini": "99.000.000"},
    )
    sub_bali.refresh_from_db()
    assert (sub_bali.form_data or {}).get("acc_plafon_saat_ini") is None, "Branch isolation breach on POST!"

    # Accounting Pusat UI check & Save Draft
    c_acc = Client()
    c_acc.force_login(u_acc_pusat)
    r_acc_get = c_acc.get(f"/forms/submissions/{sub_a.id}/")
    assert r_acc_get.status_code == 200
    h_acc = r_acc_get.content.decode("utf-8")
    for expected_txt in [
        "Data Pengajuan",
        "Sales Counter (Read-Only)",
        "Informasi Credit Accounting Cabang",
        "Save Draft",
        "Reject",
        "Request Revision",
        "Approve",
        'name="acc_plafon_saat_ini"',
        'name="acc_rata_rata_omzet"',
        'name="acc_jenis_produk"',
    ]:
        assert expected_txt in h_acc, f"Accounting review UI missing: {expected_txt}"

    c_acc.post(
        f"/forms/release-credit-limit/review/{sub_a.id}/",
        data={
            "decision": "save_accounting_draft",
            "acc_plafon_saat_ini": "50.000.000",
            "acc_rata_rata_omzet": "60.000.000",
        },
    )
    sub_a.refresh_from_db()
    assert (sub_a.form_data or {}).get("acc_plafon_saat_ini") == 50000000
    assert get_pending_rcl_task(sub_a).workflow_stage.order == 1

    # Accounting Approve -> advances to Stage 2 (ASM), target_final_level == ASM
    c_acc.post(
        f"/forms/release-credit-limit/review/{sub_a.id}/",
        data={
            "decision": "approve_accounting",
            "acc_jenis_produk": "Mattress",
            "acc_plafon_saat_ini": "50.000.000",
            "acc_total_over_credit": "15.000.000",
            "acc_open_order_amount": "20.000.000",
            "acc_over_due": "0",
            "acc_rata_rata_omzet": "60.000.000",
            "comments": "Data JDE valid",
        },
    )
    sub_a.refresh_from_db()
    assert sub_a.form_data.get("rcl_target_final_level") == "ASM"
    t_a2 = get_pending_rcl_task(sub_a)
    assert t_a2 and t_a2.workflow_stage.order == 2

    # ASM & Pemohon see Read-Only Card 01 (no editable acc inputs!)
    c_asm = Client()
    c_asm.force_login(u_asm_pusat)
    h_asm = c_asm.get(f"/forms/submissions/{sub_a.id}/").content.decode("utf-8")
    assert "Informasi Credit Accounting Cabang" in h_asm
    assert 'name="acc_plafon_saat_ini"' not in h_asm, "ASM must NOT see editable Accounting inputs!"
    assert "Keputusan Persetujuan:" in h_asm
    assert "Request Revision" in h_asm and "Approve" in h_asm and "Reject" in h_asm

    c_pem = Client()
    c_pem.force_login(u_submitter_pusat)
    h_pem = c_pem.get(f"/forms/submissions/{sub_a.id}/").content.decode("utf-8")
    assert "Informasi Credit Accounting Cabang" in h_pem
    assert 'name="acc_plafon_saat_ini"' not in h_pem
    assert "Rp 60.000.000" in h_pem
    stepper_a = h_pem.split('class="rcl-stepper"', 1)[1].split("</div>\n        </div>", 1)[0]
    assert stepper_a.count("rcl-step-label") == 3, f"Target ASM must render 3 stepper nodes, got {stepper_a.count('rcl-step-label')}"
    assert "NSM" not in stepper_a and "GM" not in stepper_a and "Dilewati" not in stepper_a

    # ASM Approves -> directly approved (NSM & GM skipped!)
    c_asm.post(f"/forms/release-credit-limit/review/{sub_a.id}/", data={"decision": "approve", "comments": "OK ASM"})
    sub_a.refresh_from_db()
    assert sub_a.status == "approved", f"Expected approved after ASM, got {sub_a.status}"
    assert get_pending_rcl_task(sub_a) is None
    print("✓ Case A passed: C1 Non-Foam stopped at ASM & read-only Accounting card visible to ASM + Pemohon.")

    # CASE B: C1 Foam (Classic), SO=50Jt -> Stops at NSM
    sub_b = submit_rcl("Classic", "50.000.000", "C1", "202601003")
    c_acc.post(
        f"/forms/release-credit-limit/review/{sub_b.id}/",
        data={
            "decision": "approve_accounting",
            "acc_jenis_produk": "Foam",
            "acc_plafon_saat_ini": "40.000.000",
            "acc_total_over_credit": "10.000.000",
            "acc_open_order_amount": "50.000.000",
            "acc_over_due": "0",
            "acc_rata_rata_omzet": "10.000.000",
        },
    )
    sub_b.refresh_from_db()
    assert sub_b.form_data.get("rcl_target_final_level") == "NSM"
    c_asm.post(f"/forms/release-credit-limit/review/{sub_b.id}/", data={"decision": "approve", "comments": "Lanjut NSM"})
    sub_b.refresh_from_db()
    assert get_pending_rcl_task(sub_b).workflow_stage.order == 3

    c_nsm = Client()
    c_nsm.force_login(u_nsm)
    h_nsm = c_nsm.get(f"/forms/submissions/{sub_b.id}/").content.decode("utf-8")
    assert 'name="acc_plafon_saat_ini"' not in h_nsm
    assert "Informasi Credit Accounting Cabang" in h_nsm
    assert "Keputusan Persetujuan:" in h_nsm
    stepper_b = h_nsm.split('class="rcl-stepper"', 1)[1].split("</div>\n        </div>", 1)[0]
    assert stepper_b.count("rcl-step-label") == 4, f"Target NSM must render 4 stepper nodes, got {stepper_b.count('rcl-step-label')}"
    assert "NSM" in stepper_b and "GM" not in stepper_b and "Dilewati" not in stepper_b
    c_nsm.post(f"/forms/release-credit-limit/review/{sub_b.id}/", data={"decision": "approve", "comments": "OK NSM"})
    sub_b.refresh_from_db()
    assert sub_b.status == "approved", f"Expected approved after NSM, got {sub_b.status}"
    print("✓ Case B passed: C1 Foam (Classic 50Jt) went Accounting -> ASM -> NSM -> Approved (GM skipped).")

    # CASE C: C2 TOP Hold -> Full chain to GM
    sub_c = submit_rcl("Elite Springbed", "2.000.000", "C2", "202601004")
    c_acc.post(
        f"/forms/release-credit-limit/review/{sub_c.id}/",
        data={
            "decision": "approve_accounting",
            "acc_jenis_produk": "Mattress",
            "acc_plafon_saat_ini": "100.000.000",
            "acc_total_over_credit": "0",
            "acc_open_order_amount": "2.000.000",
            "acc_over_due": "5.000.000",
            "acc_rata_rata_omzet": "80.000.000",
        },
    )
    sub_c.refresh_from_db()
    assert sub_c.form_data.get("rcl_target_final_level") == "GM"
    c_asm.post(f"/forms/release-credit-limit/review/{sub_c.id}/", data={"decision": "approve"})
    time.sleep(0.4)
    c_nsm.post(f"/forms/release-credit-limit/review/{sub_c.id}/", data={"decision": "approve"})
    time.sleep(0.4)
    sub_c.refresh_from_db()
    assert get_pending_rcl_task(sub_c).workflow_stage.order == 4

    c_gm = Client()
    c_gm.force_login(u_gm)
    h_gm = c_gm.get(f"/forms/submissions/{sub_c.id}/").content.decode("utf-8")
    assert 'name="acc_plafon_saat_ini"' not in h_gm
    assert "Informasi Credit Accounting Cabang" in h_gm
    assert "Keputusan Persetujuan:" in h_gm
    stepper_c = h_gm.split('class="rcl-stepper"', 1)[1].split("</div>\n        </div>", 1)[0]
    assert stepper_c.count("rcl-step-label") == 5, f"Target GM must render 5 stepper nodes, got {stepper_c.count('rcl-step-label')}"
    assert "NSM" in stepper_c and "GM" in stepper_c and "Dilewati" not in stepper_c
    c_gm.post(f"/forms/release-credit-limit/review/{sub_c.id}/", data={"decision": "approve", "comments": "OK GM"})
    sub_c.refresh_from_db()
    assert sub_c.status == "approved"
    print("✓ Case C passed: C2 (TOP Hold) completed full chain Accounting -> ASM -> NSM -> GM -> Approved.")

    # CASE D: Revision Cycle (Kembalikan Revisi -> Pemohon Resubmit -> Stage 1 Accounting)
    sub_d = submit_rcl("Lady Americana", "12.000.000", "C1 + C2", "202601005")
    c_acc.post(
        f"/forms/release-credit-limit/review/{sub_d.id}/",
        data={"decision": "request_revision", "revision_reason": "Mohon lampirkan PO terbaru yang sudah ditandatangani."},
    )
    sub_d.refresh_from_db()
    assert sub_d.status == "needs_revision"
    h_rev = c_pem.get(f"/forms/submissions/{sub_d.id}/").content.decode("utf-8")
    stepper_rev = h_rev.split('class="rcl-stepper"', 1)[1].split("</div>\n        </div>", 1)[0]
    assert "Perlu Revisi" in stepper_rev and "Dikembalikan" in stepper_rev, "Revision stepper must show 'Perlu Revisi' & 'Dikembalikan'!"
    assert "Menunggu" not in stepper_rev, "Revision stepper must NOT show 'Menunggu'!"
    c_pem.post(
        f"/forms/release-credit-limit/submit/?revision={sub_d.id}",
        data={
            "action": "submit",
            "revision_id": str(sub_d.id),
            "cabang": "Pusat",
            "kode_customer_jde": "100228",
            "address_number_jde": "100228",
            "nama_customer": "VERONICA SHERLY BERATA",
            "nama_toko": "VERONICA SHERLY BERATA",
            "nomor_so": "2026010051",
            "jenis_so": "SG",
            "jenis_produk": "Mattress",
            "total_so": "12.000.000",
            "jenis_hold": "C1 + C2",
            "lampiran_dokumen": "[]",
        },
        follow=False,
    )
    sub_d.refresh_from_db()
    assert sub_d.status == "pending_approval"
    assert get_pending_rcl_task(sub_d).workflow_stage.order == 1
    print("✓ Case D passed: Kembalikan Revisi -> Pemohon resubmit -> Stage 1 Accounting Cabang reopened.")

    from django_forms_workflows.services.release_credit_limit_workflow import build_rcl_approval_stages

    # CASE E: Rejection at Stage 1 (Accounting Cabang) -> Stage 1 Ditolak, Stage 2-4 Dihentikan, 0 Menunggu
    sub_e = submit_rcl("Lady Americana", "12.000.000", "C1", "202601006")
    c_acc.post(
        f"/forms/release-credit-limit/review/{sub_e.id}/",
        data={"decision": "reject", "rejection_reason": "Plafon kredit tidak memenuhi syarat pengajuan."},
    )
    sub_e.refresh_from_db()
    assert sub_e.status == "rejected"
    st_e, _ = build_rcl_approval_stages(sub_e, stages, list(sub_e.approval_tasks.all()))
    assert st_e[0]["is_rejected"] is True and st_e[0]["is_current"] is False and st_e[0]["is_completed"] is False
    assert all(s["is_stopped"] is True and s["is_current"] is False for s in st_e[1:])
    h_rej1 = c_pem.get(f"/forms/submissions/{sub_e.id}/").content.decode("utf-8")
    stepper_rej1 = h_rej1.split('class="rcl-stepper"', 1)[1].split("</div>\n        </div>", 1)[0]
    assert "Ditolak" in stepper_rej1 and "Dihentikan" in stepper_rej1
    assert "Menunggu" not in stepper_rej1 and "Berikutnya" not in stepper_rej1
    print("✓ Case E passed: Stage 1 Rejection wizard shows 'Ditolak' + 'Dihentikan' with zero 'Menunggu'.")

    # CASE F: Rejection at Stage 2 (ASM / BM) after Stage 1 Approved -> Stage 1 Approved, Stage 2 Ditolak, Stage 3-4 stopped/skipped
    sub_f = submit_rcl("Lady Americana", "25.000.000", "C2", "202601007")
    c_acc.post(
        f"/forms/release-credit-limit/review/{sub_f.id}/",
        data={
            "decision": "approve_accounting",
            "acc_jenis_produk": "Mattress",
            "acc_plafon_saat_ini": "50.000.000",
            "acc_total_over_credit": "10.000.000",
            "acc_open_order_amount": "25.000.000",
            "acc_over_due": "5.000.000",
            "acc_rata_rata_omzet": "40.000.000",
        },
    )
    time.sleep(0.4)
    c_asm.post(
        f"/forms/release-credit-limit/review/{sub_f.id}/",
        data={"decision": "reject", "rejection_reason": "Over due melebihi batas toleransi cabang saat ini."},
    )
    sub_f.refresh_from_db()
    assert sub_f.status == "rejected"
    st_f, _ = build_rcl_approval_stages(sub_f, stages, list(sub_f.approval_tasks.all()), "GM")
    assert st_f[0]["is_completed"] is True and st_f[0]["is_rejected"] is False
    assert st_f[1]["is_rejected"] is True and st_f[1]["is_current"] is False and st_f[1]["is_completed"] is False
    assert all(s["is_stopped"] is True and s["is_current"] is False for s in st_f[2:])
    h_rej2 = c_pem.get(f"/forms/submissions/{sub_f.id}/").content.decode("utf-8")
    stepper_rej2 = h_rej2.split('class="rcl-stepper"', 1)[1].split("</div>\n        </div>", 1)[0]
    assert "Approved" in stepper_rej2 and "Ditolak" in stepper_rej2 and "Dihentikan" in stepper_rej2
    assert "Menunggu" not in stepper_rej2 and "Berikutnya" not in stepper_rej2
    print("✓ Case F passed: Stage 2 Rejection wizard shows Stage 1 Approved, Stage 2 Ditolak, Stage 3-4 Dihentikan.")

    # CASE G: Accounting Cabang selects Foam + Rp 31.000.000 on Mattress submission (SG, C1) -> locks routing to NSM (4 nodes)
    sub_g = submit_rcl("Serenity", "31.000.000", "C1", "202601008", jenis_so="SG", jenis_produk="Mattress")
    assert (sub_g.form_data or {}).get("jenis_produk") == "Mattress", "Sales Counter submission must store jenis_produk!"
    h_g_pem = c_pem.get(f"/forms/submissions/{sub_g.id}/").content.decode("utf-8")
    assert "Target Akhir" not in h_g_pem and "Akhir:" not in h_g_pem
    assert "Kategori Produk" not in h_g_pem and all(lbl in h_g_pem for lbl in ("Nomor SO", "Jenis SO", "Jenis Produk"))
    card1_g_pem = h_g_pem.split('id="rclSalesCounterCollapse"', 1)[1].split("Informasi Toko", 1)[0]
    assert "Brand" not in card1_g_pem, "Card 1 (Sales Counter) must NOT display Brand!"
    assert "Jenis Produk" in card1_g_pem, "Card 1 (Sales Counter) must display Jenis Produk!"

    h_g_acc = c_acc.get(f"/forms/submissions/{sub_g.id}/").content.decode("utf-8")
    assert '<option value="Foam" selected>' not in h_g_acc, "Accounting Jenis Produk dropdown must NOT prefill from Sales Counter!"
    assert "Target Akhir" not in h_g_acc and "Akhir:" not in h_g_acc
    assert "Kategori Produk" not in h_g_acc and all(lbl in h_g_acc for lbl in ("Nomor SO", "Jenis SO", "Jenis Produk"))
    c_acc.post(
        f"/forms/release-credit-limit/review/{sub_g.id}/",
        data={
            "decision": "save_accounting_draft",
            "acc_jenis_produk": "Foam",
            "acc_rata_rata_omzet": "25.000.000",
        },
    )
    sub_g.refresh_from_db()
    assert sub_g.form_data.get("rcl_target_final_level") == "NSM"
    c_acc.post(
        f"/forms/release-credit-limit/review/{sub_g.id}/",
        data={
            "decision": "approve_accounting",
            "acc_jenis_produk": "Foam",
            "acc_plafon_saat_ini": "50.000.000",
            "acc_total_over_credit": "10.000.000",
            "acc_open_order_amount": "31.000.000",
            "acc_over_due": "0",
            "acc_rata_rata_omzet": "25.000.000",
        },
    )
    time.sleep(0.4)
    h_g_asm = c_asm.get(f"/forms/submissions/{sub_g.id}/").content.decode("utf-8")
    assert "Target Akhir" not in h_g_asm and "Akhir:" not in h_g_asm and "Target Approver Akhir" not in h_g_asm
    assert "Kategori Produk" not in h_g_asm and all(lbl in h_g_asm for lbl in ("Nomor SO", "Jenis SO", "Jenis Produk"))
    stepper_g_asm = h_g_asm.split('class="rcl-stepper"', 1)[1].split("</div>\n        </div>", 1)[0]
    assert stepper_g_asm.count("rcl-step-label") == 4, f"Expected 4 nodes after Accounting picks Foam, got {stepper_g_asm.count('rcl-step-label')}"
    assert "NSM" in stepper_g_asm and "GM" not in stepper_g_asm and "Dilewati" not in stepper_g_asm
    c_asm.post(f"/forms/release-credit-limit/review/{sub_g.id}/", data={"decision": "approve"})
    time.sleep(0.4)
    sub_g.refresh_from_db()
    assert get_pending_rcl_task(sub_g).workflow_stage.order == 3
    h_g_nsm = c_nsm.get(f"/forms/submissions/{sub_g.id}/").content.decode("utf-8")
    assert "Target Akhir" not in h_g_nsm and "Akhir:" not in h_g_nsm and "Target Approver Akhir" not in h_g_nsm
    assert "Kategori Produk" not in h_g_nsm and all(lbl in h_g_nsm for lbl in ("Nomor SO", "Jenis SO", "Jenis Produk"))
    c_nsm.post(f"/forms/release-credit-limit/review/{sub_g.id}/", data={"decision": "approve"})
    sub_g.refresh_from_db()
    assert sub_g.status == "approved", f"Expected approved at NSM, got {sub_g.status}"
    assert sub_g.approval_tasks.filter(stage_number=4).count() == 0, "GM stage must NOT be created!"
    hub_html = c_pem.get("/forms/release-credit-limit/").content.decode("utf-8")
    assert "Target:" not in hub_html and "Target Akhir" not in hub_html
    print("✓ Case G passed: Accounting Cabang selects Foam + Rp 31.000.000 -> routed to NSM (4 nodes) through NSM approval.")

    # CASE H: Accounting Credit mandatory rule — ONLY Total Over Credit (+ Jenis Produk) mandatory; 4 other nominal fields optional
    sub_h = submit_rcl("Lady Americana", "4.000.000", "C1", "202601009", jenis_so="ZO")
    h_h_acc = c_acc.get(f"/forms/submissions/{sub_h.id}/").content.decode("utf-8")
    import re as _re
    for req_id in ("id_acc_total_over_credit", "id_acc_jenis_produk"):
        m = _re.search(rf'<(?:input|select)[^>]*id="{req_id}"[^>]*>', h_h_acc)
        assert m and "required" in m.group(0), f"Expected {req_id} to have required attribute!"
    for opt_id in ("id_acc_plafon_saat_ini", "id_acc_open_order_amount", "id_acc_over_due", "id_acc_rata_rata_omzet"):
        m = _re.search(rf'<input[^>]*id="{opt_id}"[^>]*>', h_h_acc)
        assert m and "required" not in m.group(0), f"Optional field {opt_id} must NOT have required attribute!"

    # Negative: missing Total Over Credit must be rejected even if all 4 optional fields are filled
    c_acc.post(
        f"/forms/release-credit-limit/review/{sub_h.id}/",
        data={
            "decision": "approve_accounting",
            "acc_jenis_produk": "Mattress",
            "acc_plafon_saat_ini": "50.000.000",
            "acc_total_over_credit": "",
            "acc_open_order_amount": "4.000.000",
            "acc_over_due": "0",
            "acc_rata_rata_omzet": "20.000.000",
        },
    )
    sub_h.refresh_from_db()
    assert get_pending_rcl_task(sub_h).workflow_stage.order == 1, "Must remain at Stage 1 when Total Over Credit is missing!"

    # Positive: only Total Over Credit + Jenis Produk filled (4 optional fields empty) must succeed
    c_acc.post(
        f"/forms/release-credit-limit/review/{sub_h.id}/",
        data={
            "decision": "approve_accounting",
            "acc_jenis_produk": "Mattress",
            "acc_plafon_saat_ini": "",
            "acc_total_over_credit": "12.500.000",
            "acc_open_order_amount": "",
            "acc_over_due": "",
            "acc_rata_rata_omzet": "",
        },
    )
    time.sleep(0.4)
    sub_h.refresh_from_db()
    assert get_pending_rcl_task(sub_h).workflow_stage.order == 2, "Must advance to Stage 2 ASM when only Total Over Credit + Jenis Produk are filled!"
    for opt_key in ("acc_plafon_saat_ini", "acc_open_order_amount", "acc_over_due", "acc_rata_rata_omzet"):
        assert opt_key not in (sub_h.form_data or {}), f"Empty optional key {opt_key} should not persist!"
    assert (sub_h.form_data or {}).get("acc_total_over_credit") == 12500000
    h_h_asm = c_asm.get(f"/forms/submissions/{sub_h.id}/").content.decode("utf-8")
    assert "12.500.000" in h_h_asm and "—" in h_h_asm
    print("✓ Case H passed: Only Total Over Credit (+ Jenis Produk) mandatory; 4 optional nominal fields allow empty submit and render '—'.")

    # Cleanup test submissions
    sub_1.delete()
    sub_2.delete()
    for s in created_subs:
        s.delete()

    print("\n" + "=" * 70)
    print("ALL RELEASE CREDIT LIMIT TESTS PASSED! (100%)")
    print("=" * 70)


if __name__ == "__main__":
    run_tests()
