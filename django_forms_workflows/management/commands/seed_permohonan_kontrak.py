"""
Management command to seed the multi-step 'Permohonan Kontrak' (Contract Request) form,
complete with 5 dynamic grid widgets, JDE Customer lookup support, legal contract preview,
and the 4-stage approval workflow.

Usage:
    python manage.py seed_permohonan_kontrak
"""

import datetime
import json
from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django_forms_workflows.models import (
    FormCategory,
    FormDefinition,
    FormField,
    SharedOptionList,
    WorkflowDefinition,
    WorkflowStage,
    StageApprovalGroup,
    DocumentTemplate,
    NotificationRule,
    FormSubmission,
    ApprovalTask,
)

User = get_user_model()


class Command(BaseCommand):
    help = "Seed the Permohonan Kontrak (Sales & Marketing) form and 4-stage workflow."

    def add_arguments(self, parser):
        parser.add_argument(
            "--migrate-stages-only",
            action="store_true",
            help="Hanya migrasikan hierarki urutan stage ke alur statis lurus (ASM -> Sales Support -> RSOM -> Direksi)",
        )
        parser.add_argument(
            "--sync-notifications-only",
            action="store_true",
            help="Hanya sinkronkan NotificationRule permohonan-kontrak ke format standar HTML ROYAL WORKFLOW tanpa menyentuh user/form/submission.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        migrate_stages_only = options.get("migrate_stages_only", False)
        sync_notifications_only = options.get("sync_notifications_only", False)

        if sync_notifications_only:
            workflow = WorkflowDefinition.objects.filter(form_definition__slug="permohonan-kontrak").first()
            if not workflow:
                self.stderr.write("WorkflowDefinition for 'permohonan-kontrak' not found!")
                return
            self._ensure_notification_rules(workflow, None, None)
            self.stdout.write(self.style.SUCCESS("✓ NotificationRule permohonan-kontrak disinkronkan ke template standar HTML!"))
            return

        groups = self._seed_groups()

        if migrate_stages_only:
            self.stdout.write("=================================================================")
            self.stdout.write("Migrating SPK Workflow Stages to Static Linear Flow...")
            self.stdout.write("=================================================================")
            workflow = WorkflowDefinition.objects.filter(form_definition__slug="permohonan-kontrak").first()
            if not workflow:
                self.stderr.write("WorkflowDefinition for 'permohonan-kontrak' not found!")
                return
            self._migrate_to_static_linear_flow(workflow, groups)
            self.stdout.write(self.style.SUCCESS("✓ Berhasil memigrasikan urutan stage ke alur statis lurus!"))
            return

        self.stdout.write("=================================================================")
        self.stdout.write("Seeding 'Permohonan Kontrak' & 4-Stage Approval Workflow...")
        self.stdout.write("=================================================================")

        # 1. Groups & Users
        users = self._seed_users(groups)

        # 2. Shared Option Lists
        sol_cabang = self._ensure_shared_option_list(
            slug="cabang-list",
            name="Daftar Cabang / Area",
            items=[
                "Bali", "Bandung", "Banyumas", "Cirebon", "Jakarta", "Kediri",
                "Lampung", "Makassar", "Manado", "Medan", "Palembang", "Pekanbaru",
                "Pusat", "R1", "R2", "Semarang", "Surabaya", "Tangerang",
            ],
        )
        sol_channel = self._ensure_shared_option_list(
            slug="channel-list",
            name="Daftar Channel Distribusi",
            items=[
                {"value": "Retail Mattress", "label": "Retail Mattress"},
                {"value": "Retail Foam", "label": "Retail Foam"},
                {"value": "Industri", "label": "Industri"},
            ],
        )
        sol_brand = self._ensure_shared_option_list(
            slug="brand-list",
            name="Daftar Brand Royal",
            items=[
                {"value": "Lady Americana", "label": "Lady Americana"},
                {"value": "Elite Springbed", "label": "Elite Springbed"},
                {"value": "Serenity", "label": "Serenity"},
                {"value": "Royal Foam", "label": "Royal Foam"},
                {"value": "Classic", "label": "Classic"},
            ],
        )
        sol_perusahaan = self._ensure_shared_option_list(
            slug="perusahaan-list",
            name="Daftar Perusahaan (Pihak Pertama)",
            items=[
                "PT Royal Abadi Sejahtera",
                "PT Anugrah Cemerlang Abadi",
                "PT Bangun Cipta Primatara",
                "PT Bestari Mulia",
                "PT Cemerlang Abadi Mulia",
            ],
        )
        sol_identitas = self._ensure_shared_option_list(
            slug="jenis-identitas-list",
            name="Daftar Jenis Identitas",
            items=["NIK", "NPWP"],
        )
        sol_pencairan = self._ensure_shared_option_list(
            slug="jenis-pencairan-insentif-list",
            name="Daftar Jenis Pencairan Insentif",
            items=[
                {"value": "Transfer/Giro", "label": "Transfer/Giro"},
                {"value": "Konversi Barang", "label": "Konversi Barang"},
                {"value": "Transfer/Giro atau Konversi Barang", "label": "Transfer/Giro atau Konversi Barang"},
            ],
        )
        sol_komponen_support = self._ensure_shared_option_list(
            slug="komponen-biaya-support-list",
            name="Daftar Komponen Biaya Sales Support",
            items=[
                {"value": "Sewa", "label": "Sewa"},
                {"value": "Listrik", "label": "Listrik"},
                {"value": "Instore", "label": "Instore"},
                {"value": "Pameran", "label": "Pameran"},
                {"value": "Pajak Billboard", "label": "Pajak Billboard"},
                {"value": "Asuransi", "label": "Asuransi"},
            ],
        )

        # 3. Category (Sales & Marketing — isolated to Sales & Marketing + RCL groups)
        category = self._ensure_category(
            slug="sales-marketing",
            name="Sales & Marketing",
            description="Formulir pengajuan kontrak ritel, diskon promo, dan perjanjian kerjasama.",
            icon="bi-graph-up-arrow",
            order=20,
        )
        sales_cat_group_names = [
            "Sales Staff",
            "Sales Support",
            "Sales Area Manager",
            "Branch Manager",
            "General Manager Sales",
            "Sales National Manager",
            "Area Sales Manager (L1)",
            "Regional Sales Operation Manager (L2)",
            "Commercial Director",
            "Direksi",
            "Promotor",
            "Sales And Marketing",
            "Accounting",
            "Accounting Cabang",
            "Finance Accounting Tax",
            "Finance And Accounting",
        ]
        category.allowed_groups.set(Group.objects.filter(name__in=sales_cat_group_names))

        # 4. Form Definition
        form_steps = [
            {
                "title": "Informasi Pengajuan & Toko",
                "fields": [
                    "alur_proses_kontrak", "nomor_spk", "cabang", "channel", "brand", "perusahaan",
                    "kode_customer_jde", "nama_toko", "nama_pemilik", "alamat_toko",
                    "no_telepon", "email", "kota", "nomor_nik", "nomor_npwp",
                    "asset_toko", "market_share"
                ],
            },
            {
                "title": "Detail Kontrak",
                "fields": [
                    "is_sales_support", "komponen_biaya_support", "persen_support",
                    "target_incentive", "jenis_pencairan_insentif",
                    "info_kontrak_lama", "tanggal_mulai", "tanggal_berakhir", "durasi", "grace_period",
                    "discount_scheme",
                    "top", "bank_perusahaan", "nomor_rekening_perusahaan", "atas_nama_rekening", "rekening_perusahaan",
                    "kota_penandatanganan", "tanggal_penandatanganan"
                ],
            },
            {
                "title": "Preview & Konfirmasi",
                "fields": [
                    "preview_contract_tab",
                    "chk_konfirmasi_data", "chk_konfirmasi_preview"
                ],
            },
        ]

        clean_description = (
            "Formulir pengajuan kontrak kerjasama penjualan toko/dealer ritel "
            "untuk penerbitan Surat Perjanjian Kerjasama (SPK) dan persetujuan bertingkat."
        )

        form = self._ensure_form(
            slug="permohonan-kontrak",
            defaults={
                "category": category,
                "name": "Kontrak Toko",
                "description": clean_description,
                "enable_multi_step": True,
                "form_steps": form_steps,
                "allow_save_draft": True,
                "allow_withdrawal": True,
                "allow_resubmit": True,
                "pdf_generation": "anytime",
                "is_active": True,
                "is_listed": True,
            },
        )
        if form.name != "Kontrak Toko" or form.description != clean_description:
            form.name = "Kontrak Toko"
            form.description = clean_description
            form.save(update_fields=["name", "description"])

        # Assign form access groups: Sales Staff & Sales Support (initiators)
        self._set_form_groups(
            form,
            submit_groups=[
                groups["Sales Staff"],
                groups["Sales Support"],
            ],
            view_groups=[
                groups["Sales Staff"],
                groups["Sales Support"],
            ],
            admin_groups=[],
            reviewer_groups=[
                groups["General Manager Sales"],
                groups["Legal Team"],
                groups["Sales Support"],
            ],
        )

        # 5. Form Fields (46 fields)
        field_definitions = self._get_field_definitions(
            sol_cabang, sol_channel, sol_brand, sol_perusahaan, sol_identitas, sol_pencairan, sol_komponen_support
        )
        self._sync_fields(form, field_definitions)

        # 6. Workflow Definition & Stages
        workflow = self._ensure_workflow(
            form,
            name_label="Contract Approval Workflow",
            defaults={
                "requires_approval": True,
                "allow_bulk_export": True,
                "hide_approval_history": False,
            },
        )

        # Run migration to static linear flow (ASM -> Sales Support -> RSOM -> Direksi)
        self._migrate_to_static_linear_flow(workflow, groups)

        # Stage 1: Review SPK oleh ASM (Dinamis: supervisor_1) - Unconditional (Always Run)
        st1 = self._ensure_stage(
            workflow,
            name="Review SPK oleh ASM",
            order=1,
            defaults={
                "approval_logic": "any",
                "requires_manager_approval": True,
                "allow_edit_form_data": False,
                "allow_send_back": True,
                "allow_reassign": True,
                "approve_label": "Setujui (ASM)",
                "trigger_conditions": None,
            },
        )
        self._set_stage_groups(st1, [groups["Sales Area Manager"], groups["Branch Manager"]])

        # Stage 2: Review & Penomoran SPK (Sales Support - Unconditional)
        st2 = self._ensure_stage(
            workflow,
            name="Review & Penomoran SPK (Sales Support)",
            order=2,
            defaults={
                "approval_logic": "any",
                "requires_manager_approval": False,
                "allow_edit_form_data": False,
                "allow_send_back": True,
                "allow_reassign": True,
                "approve_label": "Approve",
                "trigger_conditions": None,
            },
        )
        self._set_stage_groups(st2, [groups["Sales Support"]])

        # Stage 3: Review SPK oleh RSOM (Dinamis: supervisor_2) - Unconditional (Always Run)
        st3 = self._ensure_stage(
            workflow,
            name="Review SPK oleh RSOM",
            order=3,
            defaults={
                "approval_logic": "any",
                "requires_manager_approval": True,
                "allow_edit_form_data": False,
                "allow_send_back": True,
                "allow_reassign": True,
                "approve_label": "Setujui (RSOM)",
                "trigger_conditions": None,
            },
        )
        self._set_stage_groups(st3, [groups["Sales Area Manager"], groups["General Manager Sales"]])

        # Stage 4: Final Review & Approval (Director) - CONDITIONAL (Normal Flow Only)
        st4 = self._ensure_stage(
            workflow,
            name="Final Review & Approval",
            order=4,
            defaults={
                "approval_logic": "any",
                "requires_manager_approval": False,
                "allow_edit_form_data": False,
                "allow_send_back": True,
                "allow_reassign": False,
                "approve_label": "Approve SPK",
                # ↓↓↓ ADD TRIGGER CONDITION FOR NORMAL FLOW ↓↓↓
                "trigger_conditions": {
                    "field": "alur_proses_kontrak",
                    "operator": "equals",
                    "value": "normal"
                },
            },
        )
        self._set_stage_groups(st4, [groups["Direksi"]])

        # Ensure tokens exist for any active/pending Stage 4 tasks (Direksi)
        from django_forms_workflows.workflow_engine import ensure_signing_token_for_stage
        for task in ApprovalTask.objects.filter(workflow_stage=st4, status="pending").select_related("submission"):
            ensure_signing_token_for_stage(task.submission, st4, task)

        # Stage 5: Sales Support Upload File - CONDITIONAL (Manual Flow Only)
        st5 = self._ensure_stage(
            workflow,
            name="Menunggu Upload Kontrak Ditandatangani",
            order=5,
            defaults={
                "approval_logic": "any",
                "requires_manager_approval": False,
                "allow_edit_form_data": False,
                "allow_send_back": False,  # Cannot send back from upload stage
                "allow_reassign": False,   # Cannot reassign upload task
                "approve_label": "Upload & Selesaikan Kontrak",
                # ↓↓↓ TRIGGER CONDITION FOR MANUAL FLOW ↓↓↓
                "trigger_conditions": {
                    "field": "alur_proses_kontrak",
                    "operator": "equals",
                    "value": "manual_upload"
                },
            },
        )
        self._set_stage_groups(st5, [groups["Sales Support"]])

        # 7. Document Template (Surat Perjanjian Kerjasama)
        self._ensure_document_template(form)

        # 8. Notification Rules
        self._ensure_notification_rules(workflow, st1, st4)

        # 9. Clean up any existing submissions with raw markdown in info_kontrak_lama & official SPK format
        for sub in FormSubmission.objects.filter(form_definition=form):
            if sub.form_data:
                updated = False
                for obsolete_chk in [
                    "chk_lampiran_spk_lalu",
                    "chk_asset_toko_diisi",
                    "chk_market_share_diisi",
                    "chk_lampiran_umum",
                ]:
                    if obsolete_chk in sub.form_data:
                        sub.form_data.pop(obsolete_chk, None)
                        updated = True

                val = str(sub.form_data.get("info_kontrak_lama", ""))
                if "[!NOTE]" in val or val.startswith(">"):
                    sub.form_data["info_kontrak_lama"] = (
                        "Status Kontrak: Sistem siap untuk data kontrak tahun sebelumnya. "
                        "Pada pengajuan ini dianggap sebagai kontrak baru / perpanjangan aktif."
                    )
                    updated = True

                spk = str(sub.form_data.get("nomor_spk", ""))
                from django_forms_workflows.company_profiles import format_official_spk_number
                sub.form_data["nomor_spk"] = format_official_spk_number(
                    sub.id,
                    sub.form_data.get("brand", "LADY"),
                    sub.form_data.get("cabang", "Tangerang"),
                    sub.submitted_at or datetime.date.today(),
                )
                updated = True

                if sub.id == 14:
                    sub.form_data["asset_toko"] = json.dumps([
                        {"no": 1, "keterangan": "SENIKMAT MEUBEL", "alamat": "JLN IMAM BONJOL NO 92 SINGARAJA", "status": "Pribadi"}
                    ])
                    sub.form_data["market_share"] = "[]"
                    updated = True

                if updated:
                    sub.save(update_fields=["form_data"])

        # Summary
        self.stdout.write(self.style.SUCCESS("\n[SUCCESS] Seeding Permohonan Kontrak selesai!"))
        self.stdout.write("  • Akun Pengujian (Password: Bandung*123#):")
        self.stdout.write("      - Submitter        : sales.staff")
        self.stdout.write("      - Stage 1 Approver : area.sales.manager (Sales Area Manager / Branch Manager)")
        self.stdout.write("      - Stage 2 Approver : Sales Support (Review & Penomoran SPK)")
        self.stdout.write("      - Stage 3 Approver : general.manager (RSOM / General Manager Sales)")
        self.stdout.write("      - Stage 4 Approver : aalvin / Direksi (Final Review - Normal Flow)")
        self.stdout.write("      - Stage 5 Approver : Sales Support (Upload Kontrak - Manual Flow)")
        self.stdout.write("  • Form Definition : 'permohonan-kontrak' (3 steps, 40 fields with branching workflow)")
        self.stdout.write("  • Mock JDE Lookup : /api/lookup/jde-customer/?code=150731")
        self.stdout.write("  • Document Template: 'Surat Perjanjian Kerjasama' (SPK)")
        self.stdout.write("  • Workflow Stages : 5 stages with branching logic:")
        self.stdout.write("      - Shared Stages (1-3): ASM → Sales Support → RSOM")
        self.stdout.write("      - Normal Flow: Stage 4 (Director)")
        self.stdout.write("      - Manual Flow: Stage 5 (Sales Support Upload)")

    # -------------------------------------------------------------------------
    # Helper Methods
    # -------------------------------------------------------------------------

    def _migrate_to_static_linear_flow(self, workflow, groups):
        """Safely migrate to static linear approval pipeline:
        Stage 1: ASM (order 1)
        Stage 2: Sales Support (order 2)
        Stage 3: RSOM (order 3)
        Stage 4: Direksi (order 4)
        """
        # First, resolve any legacy 5-stage remnants
        st5 = workflow.stages.filter(order=5).first()
        st4 = workflow.stages.filter(order=4).first()
        st3 = workflow.stages.filter(order=3).first()

        if st5:
            if st4 and st4.id != st5.id:
                for task in ApprovalTask.objects.filter(workflow_stage=st4):
                    sub = task.submission
                    if sub and sub.approval_tasks.filter(workflow_stage=st5).exists():
                        task.status = "approved"
                        task.decision = "approve"
                        task.comments = task.comments or "Auto-approved during migration"
                        if not task.completed_at:
                            task.completed_at = timezone.now()
                    task.workflow_stage = st3 or st5
                    task.save()
                st4.delete()
            ApprovalTask.objects.filter(workflow_stage=st5).update(stage_number=4, step_name="Stage 4")
            st5.order = 4
            st5.name = "Final Review & Approval"
            st5.approve_label = "Approve SPK"
            st5.save()

        # Step 1: Identify existing stages by semantic name or current order
        st_asm = workflow.stages.filter(Q(name__icontains="asm") | Q(order=1)).first()
        st_ss = workflow.stages.filter(Q(name__icontains="sales support") | Q(name__icontains="penomoran")).first()
        st_rsom = workflow.stages.filter(Q(name__icontains="rsom")).first()
        st_direksi = workflow.stages.filter(Q(name__icontains="final") | Q(name__icontains="direksi") | Q(order=4)).first()

        if not st_ss:
            st_ss = workflow.stages.filter(order=3).first()
        if not st_rsom:
            st_rsom = workflow.stages.filter(order=2).first()

        # Step 2: Safe order swap using temporary buffer (order 20)
        if st_ss and st_rsom and (st_ss.order != 2 or st_rsom.order != 3):
            # Move Sales Support to buffer
            st_ss.order = 20
            st_ss.save()

            # Move RSOM to order 3
            st_rsom.order = 3
            st_rsom.name = "Review SPK oleh RSOM"
            st_rsom.requires_manager_approval = True
            st_rsom.approve_label = "Setujui (RSOM)"
            st_rsom.save()

            # Move Sales Support to order 2
            st_ss.order = 2
            st_ss.name = "Review & Penomoran SPK (Sales Support)"
            st_ss.requires_manager_approval = False
            st_ss.approve_label = "Approve"
            st_ss.save()

        # Step 3: Align labels, attributes, and approval groups for all 4 stages
        if st_asm:
            st_asm.order = 1
            st_asm.name = "Review SPK oleh ASM"
            st_asm.requires_manager_approval = True
            st_asm.approve_label = "Setujui (ASM)"
            st_asm.save()
            self._set_stage_groups(st_asm, [groups["Sales Area Manager"], groups["Branch Manager"]])
            ApprovalTask.objects.filter(workflow_stage=st_asm).update(stage_number=1, step_name="Stage 1")

        if st_ss:
            st_ss.name = "Review & Penomoran SPK (Sales Support)"
            st_ss.requires_manager_approval = False
            st_ss.approve_label = "Approve"
            st_ss.save()
            self._set_stage_groups(st_ss, [groups["Sales Support"]])
            ApprovalTask.objects.filter(workflow_stage=st_ss).update(stage_number=2, step_name="Stage 2")

        if st_rsom:
            st_rsom.name = "Review SPK oleh RSOM"
            st_rsom.requires_manager_approval = True
            st_rsom.approve_label = "Setujui (RSOM)"
            st_rsom.save()
            self._set_stage_groups(st_rsom, [groups["Sales Area Manager"], groups["General Manager Sales"]])
            ApprovalTask.objects.filter(workflow_stage=st_rsom).update(stage_number=3, step_name="Stage 3")

        if st_direksi:
            st_direksi.order = 4
            st_direksi.name = "Final Review & Approval"
            st_direksi.requires_manager_approval = False
            st_direksi.approve_label = "Approve SPK"
            st_direksi.save()
            self._set_stage_groups(st_direksi, [groups["Direksi"]])
            ApprovalTask.objects.filter(workflow_stage=st_direksi).update(stage_number=4, step_name="Stage 4")

    def _seed_groups(self):
        group_names = [
            "Sales Staff",
            "Sales Area Manager",
            "Branch Manager",
            "General Manager Sales",
            "Commercial Director",
            "Finance Team",
            "Legal Team",
            "Sales Support",
            "Direksi",
            "Sales And Marketing",
        ]
        groups = {}
        for name in group_names:
            grp, _ = Group.objects.get_or_create(name=name)
            groups[name] = grp
        return groups

    def _seed_users(self, groups):
        default_pwd = "Bandung*123#"
        user_specs = [
            {
                "username": "sales.staff",
                "email": "sales.staff@royal.local",
                "first_name": "Sales",
                "last_name": "Staff",
                "is_staff": False,
                "groups": ["Sales Staff"],
            },
            {
                "username": "area.sales.manager",
                "email": "area.sales.manager@royal.local",
                "first_name": "Area",
                "last_name": "Sales Manager",
                "is_staff": True,
                "groups": ["Sales Area Manager", "Branch Manager"],
            },
            {
                "username": "general.manager",
                "email": "general.manager@royal.local",
                "first_name": "General",
                "last_name": "Manager",
                "is_staff": True,
                "groups": ["General Manager Sales", "Commercial Director"],
            },
            {
                "username": "approver.finance",
                "email": "approver.finance@royal.local",
                "first_name": "Finance",
                "last_name": "Approver",
                "is_staff": True,
                "groups": ["Finance Team"],
            },
            {
                "username": "legal.officer",
                "email": "legal.officer@royal.local",
                "first_name": "Legal",
                "last_name": "Officer",
                "is_staff": True,
                "groups": ["Legal Team"],
            },
            {
                "username": "aalvin",
                "email": "aalvin@royalcorp.co.id",
                "first_name": "Alvin",
                "last_name": "Steven",
                "is_staff": False,
                "groups": ["Direksi"],
            },
        ]

        users = {}
        for spec in user_specs:
            user, created = User.objects.get_or_create(
                username=spec["username"],
                defaults={
                    "email": spec["email"],
                    "first_name": spec["first_name"],
                    "last_name": spec["last_name"],
                    "is_staff": spec["is_staff"],
                },
            )
            user.set_password(default_pwd)
            user.is_staff = spec["is_staff"]
            user.save()

            for grp_name in spec["groups"]:
                if grp_name in groups:
                    user.groups.add(groups[grp_name])

            users[spec["username"]] = user

        return users

    def _ensure_shared_option_list(self, slug, name, items):
        sol, _ = SharedOptionList.objects.update_or_create(
            slug=slug,
            defaults={"name": name, "items": items, "is_active": True},
        )
        return sol

    def _ensure_category(self, slug, name, description, icon, order):
        cat, _ = FormCategory.objects.update_or_create(
            slug=slug,
            defaults={
                "name": name,
                "description": description,
                "icon": icon,
                "order": order,
            },
        )
        return cat

    def _ensure_form(self, slug, defaults):
        form, _ = FormDefinition.objects.update_or_create(slug=slug, defaults=defaults)
        return form

    def _set_form_groups(self, form, *, submit_groups, view_groups, admin_groups, reviewer_groups):
        form.submit_groups.set(submit_groups)
        form.view_groups.set(view_groups)
        form.admin_groups.set(admin_groups)
        form.reviewer_groups.set(reviewer_groups)

    def _ensure_field(self, form, field_name, defaults):
        field, _ = FormField.objects.update_or_create(
            form_definition=form,
            field_name=field_name,
            defaults=defaults,
        )
        return field

    def _sync_fields(self, form, field_defs):
        valid_names = set()
        for field_def in field_defs:
            field_copy = dict(field_def)
            field_name = field_copy.pop("field_name")
            valid_names.add(field_name)
            self._ensure_field(form, field_name, field_copy)
        # Delete obsolete fields not in the active definitions
        form.fields.exclude(field_name__in=valid_names).delete()

    def _ensure_workflow(self, form, name_label, defaults):
        wf, _ = WorkflowDefinition.objects.update_or_create(
            form_definition=form,
            name_label=name_label,
            defaults=defaults,
        )
        return wf 

    def _ensure_stage(self, workflow, name, order, defaults):
        st, _ = WorkflowStage.objects.update_or_create(
            workflow=workflow,
            order=order,
            defaults={"name": name, **defaults},
        )
        return st

    def _set_stage_groups(self, stage, groups):
        stage.approval_groups.set(groups)
        for position, grp in enumerate(groups, start=1):
            StageApprovalGroup.objects.update_or_create(
                stage=stage,
                group=grp,
                role="approval",
                defaults={"position": position},
            )

    def _ensure_document_template(self, form):
        spk_standard_html = """
<style>
@page {
    size: A4 portrait;
    margin: 10mm 15mm 14mm 15mm;
    @bottom-center {
        content: "- " counter(page) " -";
        font-family: Arial, 'Liberation Sans', sans-serif;
        font-size: 11pt;
        color: #334155;
    }
}
.spk-page-sheet {
    box-sizing: border-box;
}
</style>
<div class="spk-paper-preview contract-paper-pages" style="font-family: Arial, 'Liberation Sans', sans-serif; font-size: 11pt; line-height: 1.5; color: #111827; max-width: 820px; margin: 0 auto;">
    <!-- ==================== HALAMAN 1 (STANDARD) ==================== -->
    <div class="spk-page-sheet">
        <div class="spk-page-content">
            <!-- KOP SURAT RESMI -->
            <div style="text-align: center; margin-bottom: 20px;">
                <div style="margin-bottom: 8px;">{company_header_logo}</div>
                <h2 style="font-size: 13pt; font-weight: bold; margin: 0; text-transform: uppercase; letter-spacing: 0.5px;">SURAT PERJANJIAN KERJASAMA</h2>
                <div style="font-size: 11pt; font-weight: bold; margin-top: 4px;">{nomor_spk}</div>
            </div>

            <!-- IDENTITAS PARA PIHAK -->
            <p style="margin-bottom: 6px;">Yang bertanda tangan di bawah ini :</p>
            
            <table style="width: 100%; border-collapse: collapse; margin-bottom: 8px; margin-left: 15px;">
                <tr><td style="width: 130px; vertical-align: top;">Nama</td><td style="width: 15px; vertical-align: top;">:</td><td style="font-weight: bold;">{pihak_pertama_nama}</td></tr>
                <tr><td style="vertical-align: top;">Jabatan</td><td style="vertical-align: top;">:</td><td style="font-weight: bold;">{pihak_pertama_jabatan}</td></tr>
                <tr><td style="vertical-align: top;">Alamat</td><td style="vertical-align: top;">:</td><td>{pihak_pertama_alamat}</td></tr>
            </table>
            
            <p style="margin-bottom: 12px;">Selanjutnya disebut sebagai <strong>PIHAK PERTAMA</strong> selaku Produsen produk Springbed merk <strong>“{brand}”</strong></p>

            <table style="width: 100%; border-collapse: collapse; margin-bottom: 8px; margin-left: 15px;">
                <tr><td style="width: 130px; vertical-align: top;">Nama</td><td style="width: 15px; vertical-align: top;">:</td><td style="font-weight: bold;">{nama_pemilik}</td></tr>
                <tr><td style="vertical-align: top;">Pemilik Toko</td><td style="vertical-align: top;">:</td><td style="font-weight: bold;">{nama_toko}</td></tr>
                <tr><td style="vertical-align: top;">Alamat</td><td style="vertical-align: top;">:</td><td>{alamat_toko}</td></tr>
                <tr><td style="vertical-align: top; width: 130px;">NIK</td><td style="vertical-align: top; width: 15px;">:</td><td>{nomor_nik}</td></tr>
                <tr><td style="vertical-align: top; width: 130px;">NPWP</td><td style="vertical-align: top; width: 15px;">:</td><td>{nomor_npwp}</td></tr>
                <tr><td style="vertical-align: top;">Email</td><td style="vertical-align: top;">:</td><td>{email}</td></tr>
            </table>

            <p style="margin-bottom: 12px;">Selanjutnya disebut sebagai <strong>PIHAK KEDUA</strong> Dealer produk Springbed merk <strong>“{brand}”</strong></p>

            <p style="text-align: justify; margin-bottom: 16px;">
                Dalam upaya meningkatkan kerjasama dalam penjualan produk <strong>{brand}</strong>, kedua belah pihak di atas sepakat untuk menandatangani kontrak perjanjian kerja sama dengan mengikuti syarat – syarat dan ketentuan – ketentuan sebagai berikut :
            </p>

            <!-- BAB I -->
            <div style="text-align: center; font-weight: bold; margin-top: 22px; margin-bottom: 8px;">
                BAB I<br>OBJEK PERJANJIAN
            </div>
            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 1</div>
            <p style="text-align: justify; margin-bottom: 12px;">
                <strong>Pihak Pertama</strong> menitipkan/menjual kepada <strong>Pihak Kedua</strong> Produk Springbed dengan merk “ <strong>{brand}</strong> “ untuk dijual oleh <strong>Pihak Kedua</strong> pada tempat yang telah diberitahukan dan disetujui oleh <strong>Pihak Pertama</strong> dengan mengacu pada ketentuan Volume dan Harga Penjualan yang telah di sepakati.
            </p>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 2</div>
            <p style="text-align: justify; margin-bottom: 16px;">
                Omzet penjualan <strong>{brand}</strong> <strong>PIHAK KEDUA</strong> dihitung berdasarkan harga setelah dikurangi potongan retur, discount dan potongan – potongan lainnya (harga netto), berdasarkan price list yang berlaku mulai tanggal 1 Februari 2023 dan mengikuti perubahannya. (Harga tidak mengikat)
            </p>

            <!-- BAB II (11 PASAL VERSION) -->
            <div style="text-align: center; font-weight: bold; margin-top: 22px; margin-bottom: 8px;">
                BAB II<br>VOLUME PENJUALAN dan PENGHARGAAN – PERIODE KONTRAK - SKEMA DISCOUNT
            </div>
            
            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 3</div>
            <div style="margin-top: 0; margin-bottom: 6px;">
                <p style="text-align: justify; margin-bottom: 6px;">(1) Para Pihak sepakat bahwa Target Volume Penjualan produk selama jangka waktu perjanjian, dijelaskan seperti tabel dibawah ini.</p>
            </div>
            <div style="margin-bottom: 6px;">{target_incentive_table}</div>
            <div style="margin-top: 0; margin-bottom: 12px;">
                <p style="text-align: justify; margin-bottom: 0;">(2) Pihak Kedua wajib memenuhi Volume Penjualan yang telah ditentukan dalam perjanjian ini.</p>
            </div>

            {pasal_support_promosi_block}

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">{pasal_periode_num}</div>
            <p style="text-align: justify; margin-bottom: 12px;">
                Perjanjian berlaku untuk Jangka Waktu <strong>{durasi}</strong> terhitung dari sejak tanggal <strong>{tanggal_mulai}</strong> dan akan berakhir pada tanggal <strong>{tanggal_berakhir}</strong>.
            </p>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">{pasal_diskon_num}</div>
            <p style="text-align: justify; margin-bottom: 6px;">
                Skema discount untuk penjualan Produk yang berlaku untuk Pihak Kedua dalam Perjanjian ini adalah sebagai berikut :
            </p>
            <div style="margin-bottom: 12px;">{discount_scheme_table}</div>
        </div>
    </div>

    <!-- ==================== HALAMAN 2 ==================== -->
    <div class="spk-page-sheet">
        <div class="spk-page-content">
            <div style="text-align: center; margin-bottom: 15px;">
                <div style="margin-bottom: 8px;">{company_header_logo}</div>
            </div>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">{pasal_insentif_num}</div>
            <p style="text-align: justify; margin-bottom: 6px;">
                (1) <strong>Pihak Pertama</strong> memberikan Insentif kepada <strong>Pihak Kedua</strong> saat perjanjian ini berakhir, atau ketika target penjualan sudah terpenuhi (mana yang lebih dulu tercapai) dan seluruh kewajiban pembayaran <strong>Pihak Kedua</strong> kepada <strong>Pihak Pertama</strong> telah selesai atau <strong>LUNAS</strong>. Adapun perhitungan insentif adalah sebagai berikut :
            </p>
            <div style="margin: 8px auto; width: 100%; text-align: center;">{incentive_matrix_table}</div>
            <p style="text-align: justify; margin-bottom: 6px;">
                <strong>Insentif yang akan diberikan seperti perhitungan pada tabel di atas.</strong><br>
                (2) Pencairan Insentif yang menjadi hak <strong>Pihak Kedua</strong> dapat diberikan melalui <strong>{jenis_pencairan_insentif}</strong>.
            </p>

            <!-- BAB III -->
            <div style="text-align: center; font-weight: bold; margin-top: 22px; margin-bottom: 8px;">
                BAB III<br>TATA CARA PEMBAYARAN
            </div>
            
            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">{pasal_top_num}</div>
            <p style="text-align: justify; margin-bottom: 8px;">
                Wajib melaksanakan Pembayaran kepada <strong>Pihak Pertama</strong> paling lambat <strong>{top} hari</strong> setelah tanggal pengiriman (selanjutnya disebut “Jangka Waktu Pembayaran”).
            </p>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">{pasal_ket_top_num}</div>
            <div style="text-align: justify; margin-bottom: 8px;">
                <p style="margin-bottom: 3px; text-indent: -18px; padding-left: 18px;">a. Pihak Pertama dalam hal ini dapat menghilangkan diskon TOP jika Pihak Kedua tidak membayar tagihan sesuai dengan jangka waktu pembayaran yang telah diberikan (TOP).</p>
                <p style="margin-bottom: 0; text-indent: -18px; padding-left: 18px;">b. Jika terjadi gagal bayar atau <em>bad debt</em> maka Pihak Pertama berhak menyita asset dari Pihak Kedua jika diperlukan.</p>
            </div>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">{pasal_bayar_num}</div>
            <p style="text-align: justify; margin-bottom: 8px;">
                Sistem pembayaran melalui Transfer atau buka Cek/Giro yang telah di tulis nama <strong>{perusahaan}</strong> dengan Nomer Rekening sesuai yang ada pada Faktur dan Kontra Bon. Serta <strong>TIDAK DIPERKENANKAN</strong> membayar secara <strong>TUNAI</strong> kepada Salesman/Collector/Kepala Depo/ASM/BM atau menitip pembayaran kepada Supir maupun Karyawan lainnya.
            </p>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">{pasal_rek_num}</div>
            <p style="text-align: justify; margin-bottom: 4px;">
                Pembayaran dianggap sah apabila dana telah masuk ke rekening <strong>{perusahaan}</strong>, dengan nomer rekening sbb :
            </p>
            <div style="text-align: center; margin: 6px 0;">
                <table style="margin: 0 auto; border-collapse: collapse; border: none; font-size: 11pt; font-weight: bold;">
                    <tr>
                        <td style="padding: 1px 4px; text-align: left; width: 75px; border: none;">AN</td>
                        <td style="padding: 1px 4px; text-align: center; width: 15px; border: none;">:</td>
                        <td style="padding: 1px 4px; text-align: left; border: none;">{bank_account_name}</td>
                    </tr>
                    <tr>
                        <td style="padding: 1px 4px; text-align: left; border: none;">BANK</td>
                        <td style="padding: 1px 4px; text-align: center; border: none;">:</td>
                        <td style="padding: 1px 4px; text-align: left; border: none;">{bank_name}</td>
                    </tr>
                    <tr>
                        <td style="padding: 1px 4px; text-align: left; border: none;">NO REK</td>
                        <td style="padding: 1px 4px; text-align: center; border: none;">:</td>
                        <td style="padding: 1px 4px; text-align: left; border: none;">{bank_account_no}</td>
                    </tr>
                </table>
            </div>
            <p style="text-align: justify; margin-bottom: 8px;">
                Walaupun nota asli sudah di serahkan / dititipkan oleh salesman maka belum dianggap sebagai pembayaran.
            </p>

            <!-- BAB IV -->
            <div style="text-align: center; font-weight: bold; margin-top: 22px; margin-bottom: 8px;">
                BAB IV<br>ITIKAD BAIK DAN PERSELISIHAN
            </div>
            
            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">{pasal_itikad_num}</div>
            <p style="text-align: justify; margin-bottom: 8px;">
                Para pihak dengan itikad baik dan penuh tanggung jawab menjalankan tugas, hak dan kewajibannya dengan mengindahkan peraturan perundangan yang berlaku.
            </p>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">{pasal_pn_num}</div>
            <p style="text-align: justify; margin-bottom: 10px;">
                Apabila terjadi perselisihan/sengketa diantara Para Pihak terkait dengan isi dan/atau Pelaksanaan Perjanjian ini maka perselisihan tersebut akan di selesaikan terlebih dahulu melalui musyawarah mufakat diantara Para Pihak. Apabila dengan cara musyawarah mufakat tidak dapat dilakukan atau tidak tercapai sesuatu penyelesaian yang baik bagi Para Pihak maka Para Pihak sepakat untuk memilih <strong>{pengadilan_negeri}</strong> sebagai satu satunya domisili hukum yang tetap bagi Para Pihak.
            </p>

            <p style="text-align: justify; margin-bottom: 16px;">
                <strong>DENGAN DEMIKIAN</strong>, Para Pihak telah menandatangani Perjanjian ini dalam 2 (dua) rangkap yang masing-masing berlaku sebagai asli, bermaterai cukup dan berkekuatan hukum yang sama yang dapat dipergunakan secara sah sebagai bukti adanya kesepakatan diantara Para Pihak.
            </p>

            <!-- BLOK TANDA TANGAN -->
            <div style="margin-top: 25px;">
                <div style="text-align: left; margin-bottom: 24px; font-weight: bold;">
                    {kota_penandatanganan}, {tanggal_penandatanganan}
                </div>
                <table class="spk-signatures-table" style="width: 100%; border-collapse: collapse; text-align: center;">
                    <tr>
                        <td style="width: 38%; font-weight: bold; vertical-align: top;">
                            PIHAK PERTAMA<br>
                            {perusahaan}
                        </td>
                        <td style="width: 24%; font-weight: bold; vertical-align: top;">
                            &nbsp;
                        </td>
                        <td style="width: 38%; font-weight: bold; vertical-align: top;">
                            PIHAK KEDUA<br>
                            {nama_toko}
                        </td>
                    </tr>
                    <tr>
                        <td style="height: 85px; vertical-align: middle;">
                            {ttd_direksi_image}
                        </td>
                        <td style="height: 85px; vertical-align: middle; text-align: center;">
                            {ematerai_slot}
                        </td>
                        <td style="height: 85px; vertical-align: middle;">
                            {ttd_toko_image}
                        </td>
                    </tr>
                    <tr>
                        <td style="vertical-align: top;">
                            <div style="border-bottom: 1px solid #111; display: inline-block; min-width: 170px; font-weight: bold;">{pihak_pertama_nama}</div><br>
                            Direktur
                        </td>
                        <td style="vertical-align: top;">
                            &nbsp;
                        </td>
                        <td style="vertical-align: top;">
                            <div style="border-bottom: 1px solid #111; display: inline-block; min-width: 170px; font-weight: bold;">{nama_pemilik}</div><br>
                            Pemilik Toko
                        </td>
                    </tr>
                </table>
            </div>
        </div>
    </div>
</div>
        """

        spk_support_html = """
<style>
@page {
    size: A4 portrait;
    margin: 10mm 15mm 14mm 15mm;
    @bottom-center {
        content: "- " counter(page) " -";
        font-family: Arial, 'Liberation Sans', sans-serif;
        font-size: 11pt;
        color: #334155;
    }
}
.spk-page-sheet {
    box-sizing: border-box;
}
</style>
<div class="spk-paper-preview contract-paper-pages" style="font-family: Arial, 'Liberation Sans', sans-serif; font-size: 11pt; line-height: 1.5; color: #111827; max-width: 820px; margin: 0 auto;">
    <!-- ==================== HALAMAN 1 (SUPPORT PROMOSI) ==================== -->
    <div class="spk-page-sheet">
        <div class="spk-page-content">
            <!-- KOP SURAT RESMI -->
            <div style="text-align: center; margin-bottom: 20px;">
                <div style="margin-bottom: 8px;">{company_header_logo}</div>
                <h2 style="font-size: 13pt; font-weight: bold; margin: 0; text-transform: uppercase; letter-spacing: 0.5px;">SURAT PERJANJIAN KERJASAMA</h2>
                <div style="font-size: 11pt; font-weight: bold; margin-top: 4px;">{nomor_spk}</div>
            </div>

            <!-- IDENTITAS PARA PIHAK -->
            <p style="margin-bottom: 6px;">Yang bertanda tangan di bawah ini :</p>
            
            <table style="width: 100%; border-collapse: collapse; margin-bottom: 8px; margin-left: 15px;">
                <tr><td style="width: 130px; vertical-align: top;">Nama</td><td style="width: 15px; vertical-align: top;">:</td><td style="font-weight: bold;">{pihak_pertama_nama}</td></tr>
                <tr><td style="vertical-align: top;">Jabatan</td><td style="vertical-align: top;">:</td><td style="font-weight: bold;">{pihak_pertama_jabatan}</td></tr>
                <tr><td style="vertical-align: top;">Alamat</td><td style="vertical-align: top;">:</td><td>{pihak_pertama_alamat}</td></tr>
            </table>
            
            <p style="margin-bottom: 12px;">Selanjutnya disebut sebagai <strong>PIHAK PERTAMA</strong> selaku Produsen produk Springbed merk <strong>“{brand}”</strong></p>

            <table style="width: 100%; border-collapse: collapse; margin-bottom: 8px; margin-left: 15px;">
                <tr><td style="width: 130px; vertical-align: top;">Nama</td><td style="width: 15px; vertical-align: top;">:</td><td style="font-weight: bold;">{nama_pemilik}</td></tr>
                <tr><td style="vertical-align: top;">Pemilik Toko</td><td style="vertical-align: top;">:</td><td style="font-weight: bold;">{nama_toko}</td></tr>
                <tr><td style="vertical-align: top;">Alamat</td><td style="vertical-align: top;">:</td><td>{alamat_toko}</td></tr>
                <tr><td style="vertical-align: top; width: 130px;">NIK</td><td style="vertical-align: top; width: 15px;">:</td><td>{nomor_nik}</td></tr>
                <tr><td style="vertical-align: top; width: 130px;">NPWP</td><td style="vertical-align: top; width: 15px;">:</td><td>{nomor_npwp}</td></tr>
                <tr><td style="vertical-align: top;">Email</td><td style="vertical-align: top;">:</td><td>{email}</td></tr>
            </table>

            <p style="margin-bottom: 12px;">Selanjutnya disebut sebagai <strong>PIHAK KEDUA</strong> Dealer produk Springbed merk <strong>“{brand}”</strong></p>

            <p style="text-align: justify; margin-bottom: 16px;">
                Dalam upaya meningkatkan kerjasama dalam penjualan produk <strong>{brand}</strong>, kedua belah pihak di atas sepakat untuk menandatangani kontrak perjanjian kerja sama dengan mengikuti syarat – syarat dan ketentuan – ketentuan sebagai berikut :
            </p>

            <!-- BAB I -->
            <div style="text-align: center; font-weight: bold; margin-top: 22px; margin-bottom: 8px;">
                BAB I<br>OBJEK PERJANJIAN
            </div>
            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 1</div>
            <p style="text-align: justify; margin-bottom: 12px;">
                <strong>Pihak Pertama</strong> menitipkan/menjual kepada <strong>Pihak Kedua</strong> Produk Springbed dengan merk “ <strong>{brand}</strong> “ untuk dijual oleh <strong>Pihak Kedua</strong> pada tempat yang telah diberitahukan dan disetujui oleh <strong>Pihak Pertama</strong> dengan mengacu pada ketentuan Volume dan Harga Penjualan yang telah di sepakati.
            </p>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 2</div>
            <p style="text-align: justify; margin-bottom: 16px;">
                Omzet penjualan <strong>{brand}</strong> <strong>PIHAK KEDUA</strong> dihitung berdasarkan harga setelah dikurangi potongan retur, discount dan potongan – potongan lainnya (harga netto), berdasarkan price list yang berlaku mulai tanggal 1 Februari 2023 dan mengikuti perubahannya. (Harga tidak mengikat)
            </p>

            <!-- BAB II: KONTRAK + SUPPORT PROMOSI (12 PASAL) -->
            <div style="text-align: center; font-weight: bold; margin-top: 22px; margin-bottom: 8px;">
                BAB II<br>VOLUME PENJUALAN dan PENGHARGAAN – PERIODE KONTRAK - SKEMA DISCOUNT
            </div>
            
            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 3</div>
            <div style="margin-top: 0; margin-bottom: 6px;">
                <p style="text-align: justify; margin-bottom: 6px;">(1) Para Pihak sepakat bahwa Target Volume Penjualan produk selama jangka waktu perjanjian, dijelaskan seperti tabel dibawah ini.</p>
            </div>
            <div style="margin-bottom: 6px;">{target_incentive_table}</div>
            <div style="margin-top: 0; margin-bottom: 12px;">
                <p style="text-align: justify; margin-bottom: 0;">(2) Pihak Kedua wajib memenuhi Volume Penjualan yang telah ditentukan dalam perjanjian ini.</p>
            </div>

            <!-- PASAL 4 KHUSUS SUPPORT PROMOSI -->
            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 4</div>
            <ol style="margin-top: 0; margin-bottom: 12px; padding-left: 20px;">
                <li style="text-align: justify; margin-bottom: 4px;">Pihak Pertama memberikan support promosi yang meliputi biaya ({komponen_biaya}) kepada Pihak Kedua sebesar <strong>{pct_support_promo}%</strong>. Support promosi tersebut <strong>TIDAK</strong> meliputi biaya Billboard, Pajak Billboard, dan Backdrop apabila Pihak Kedua membuka cabang baru atau toko baru.</li>
                <li style="text-align: justify; margin-bottom: 4px;">Support promosi ini dapat dicairkan setelah pembayaran <strong>LUNAS</strong>.</li>
            </ol>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 5</div>
            <p style="text-align: justify; margin-bottom: 12px;">
                Perjanjian berlaku untuk Jangka Waktu <strong>{durasi}</strong> terhitung dari sejak tanggal <strong>{tanggal_mulai}</strong> dan akan berakhir pada tanggal <strong>{tanggal_berakhir}</strong>.
            </p>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 6</div>
            <p style="text-align: justify; margin-bottom: 6px;">
                Skema discount untuk penjualan Produk yang berlaku untuk Pihak Kedua dalam Perjanjian ini adalah sebagai berikut :
            </p>
            <div style="margin-bottom: 12px;">{discount_scheme_table}</div>
        </div>
    </div>

    <!-- ==================== HALAMAN 2 (SUPPORT PROMOSI) ==================== -->
    <div class="spk-page-sheet">
        <div class="spk-page-content">
            <div style="text-align: center; margin-bottom: 15px;">
                <div style="margin-bottom: 8px;">{company_header_logo}</div>
            </div>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 7</div>
            <p style="text-align: justify; margin-bottom: 6px;">
                <strong>Pihak Pertama</strong> memberikan kompensasi Insentive Reward kepada <strong>Pihak Kedua</strong> saat perjanjian ini berakhir dan seluruh kewajiban <strong>Pihak Kedua</strong> kepada <strong>Pihak Pertama</strong> telah selesai atau <strong>LUNAS</strong>.<br>
                Adapun rincian perhitungan insentif adalah sebagai berikut :
            </p>
            <div style="background-color: #f8fafc; border: 1px solid #cbd5e1; border-radius: 4px; padding: 8px 12px; margin-bottom: 10px; text-align: justify; font-size: 11pt; line-height: 1.5;">
                {narasi_perhitungan_pasal7}
            </div>
            <div style="margin-left: 15px; margin-bottom: 14px;">
                <p style="margin: 3px 0;">• Target Rp. {target_per_periode} per {frekuensi_bulan} Bulan mendapatkan reward (support promosi) {reward_rate}</p>
                <table style="width: 100%; border-collapse: collapse; margin-top: 4px; font-size: 11pt;">
                    <tr>
                        <td style="width: 220px; padding: 2px 0;">Insentive Reward</td>
                        <td style="width: 18px; text-align: center; padding: 2px 0;">=</td>
                        <td style="width: 110px; padding: 2px 0;">Rp. {insentive_reward_nominal}</td>
                        <td style="padding: 2px 0;">( {reward_rate} x Pencapaian Omzet )</td>
                    </tr>
                    <tr>
                        <td style="padding: 2px 0;">Pph 23 Untuk Insentive Kontrak</td>
                        <td style="text-align: center; padding: 2px 0;">=</td>
                        <td style="padding: 2px 0;">Rp. {pph23_nominal}</td>
                        <td style="padding: 2px 0;">( Reward x {pph23_rate} )</td>
                    </tr>
                    <tr>
                        <td style="padding: 2px 0;">Netto Reward</td>
                        <td style="text-align: center; padding: 2px 0;">=</td>
                        <td style="padding: 2px 0;">Rp. {netto_reward_nominal}</td>
                        <td style="padding: 2px 0;">(Total Insentive – Pph 23)</td>
                    </tr>
                </table>
                <p style="margin-top: 6px; font-weight: bold;">Maka insentive yang dibayarkan adalah sebesar Rp. {netto_reward_nominal}.</p>
            </div>
            <div style="margin: 8px auto; width: 100%; text-align: center;">{tier_support_table}</div>

            <!-- BAB III (PASAL 8, 9, 10) -->
            <div style="text-align: center; font-weight: bold; margin-top: 22px; margin-bottom: 8px;">
                BAB III<br>TATA CARA PEMBAYARAN
            </div>
            
            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 8</div>
            <p style="text-align: justify; margin-bottom: 12px;">
                Wajib melaksanakan Pembayaran kepada <strong>Pihak Pertama</strong> paling lambat <strong>{top} hari</strong> setelah tanggal pengiriman (selanjutnya disebut “Jangka Waktu Pembayaran”).
            </p>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 9</div>
            <p style="text-align: justify; margin-bottom: 12px;">
                Sistem pembayaran melalui Transfer atau buka Cek/Giro yang telah di tulis nama <strong>{perusahaan}</strong> dengan Nomer Rekening ({rekening_perusahaan}) sesuai yang ada pada Faktur dan Kontra Bon. Serta <strong>TIDAK DIPERKENANKAN</strong> membayar secara <strong>TUNAI</strong> kepada Salesman/Collector/Kepala Depo/ASM/BM atau menitip pembayaran kepada Supir maupun Karyawan lainnya.
            </p>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 10</div>
            <p style="text-align: justify; margin-bottom: 6px;">
                Pembayaran dianggap sah apabila dana telah masuk ke rekening <strong>{perusahaan}</strong>, dengan nomer rekening sbb :
            </p>
            <div style="text-align: center; margin: 8px 0;">
                <table style="margin: 0 auto; border-collapse: collapse; border: none; font-size: 11pt; font-weight: bold;">
                    <tr>
                        <td style="padding: 1px 4px; text-align: left; width: 75px; border: none;">AN</td>
                        <td style="padding: 1px 4px; text-align: center; width: 15px; border: none;">:</td>
                        <td style="padding: 1px 4px; text-align: left; border: none;">{bank_account_name}</td>
                    </tr>
                    <tr>
                        <td style="padding: 1px 4px; text-align: left; border: none;">BANK</td>
                        <td style="padding: 1px 4px; text-align: center; border: none;">:</td>
                        <td style="padding: 1px 4px; text-align: left; border: none;">{bank_name}</td>
                    </tr>
                    <tr>
                        <td style="padding: 1px 4px; text-align: left; border: none;">NO REK</td>
                        <td style="padding: 1px 4px; text-align: center; border: none;">:</td>
                        <td style="padding: 1px 4px; text-align: left; border: none;">{bank_account_no}</td>
                    </tr>
                </table>
            </div>
            <p style="text-align: justify; margin-bottom: 12px;">
                Walaupun nota asli sudah di serahkan / dititipkan oleh salesman maka belum dianggap sebagai pembayaran.
            </p>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 11</div>
            <p style="text-align: justify; margin-bottom: 16px;">
                Apabila pembayaran tidak sesuai dengan TOP dan jika terjadi backdate, Pihak Pertama dapat mengambil/menyita aset sesuai dengan piutang.
            </p>

            <!-- BAB IV (PASAL 12 & 13) -->
            <div style="text-align: center; font-weight: bold; margin-top: 22px; margin-bottom: 8px;">
                BAB IV<br>ITIKAD BAIK DAN PERSELISIHAN
            </div>
            
            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 12</div>
            <p style="text-align: justify; margin-bottom: 12px;">
                Para pihak dengan itikad baik dan penuh tanggung jawab menjalankan tugas, hak dan kewajibannya dengan mengindahkan peraturan perundangan yang berlaku.
            </p>

            <div style="text-align: center; font-weight: bold; margin-bottom: 4px; text-decoration: underline;">Pasal 13</div>
            <p style="text-align: justify; margin-bottom: 14px;">
                Apabila terjadi perselisihan/sengketa diantara Para Pihak terkait dengan isi dan/atau Pelaksanaan Perjanjian ini maka perselisihan tersebut akan di selesaikan terlebih dahulu melalui musyawarah mufakat diantara Para Pihak. Apabila dengan cara musyawarah mufakat tidak dapat dilakukan atau tidak tercapai sesuatu penyelesaian yang baik bagi Para Pihak maka Para Pihak sepakat untuk memilih <strong>{pengadilan_negeri}</strong> sebagai satu satunya domisili hukum yang tetap bagi Para Pihak.
            </p>

            <p style="text-align: justify; margin-bottom: 24px;">
                <strong>DENGAN DEMIKIAN</strong>, Para Pihak telah menandatangani Perjanjian ini dalam 2 (dua) rangkap yang masing-masing berlaku sebagai asli, bermaterai cukup dan berkekuatan hukum yang sama yang dapat dipergunakan secara sah sebagai bukti adanya kesepakatan diantara Para Pihak.
            </p>

            <!-- BLOK TANDA TANGAN -->
            <div style="margin-top: 25px;">
                <div style="text-align: left; margin-bottom: 24px; font-weight: bold;">
                    {kota_penandatanganan}, {tanggal_penandatanganan}
                </div>
                <table class="spk-signatures-table" style="width: 100%; border-collapse: collapse; text-align: center;">
                    <tr>
                        <td style="width: 38%; font-weight: bold; vertical-align: top;">
                            PIHAK PERTAMA<br>
                            {perusahaan}
                        </td>
                        <td style="width: 24%; font-weight: bold; vertical-align: top;">
                            &nbsp;
                        </td>
                        <td style="width: 38%; font-weight: bold; vertical-align: top;">
                            PIHAK KEDUA<br>
                            {nama_toko}
                        </td>
                    </tr>
                    <tr>
                        <td style="height: 85px; vertical-align: middle;">
                            {ttd_direksi_image}
                        </td>
                        <td style="height: 85px; vertical-align: middle; text-align: center;">
                            {ematerai_slot}
                        </td>
                        <td style="height: 85px; vertical-align: middle;">
                            {ttd_toko_image}
                        </td>
                    </tr>
                    <tr>
                        <td style="vertical-align: top;">
                            <div style="border-bottom: 1px solid #111; display: inline-block; min-width: 170px; font-weight: bold;">{pihak_pertama_nama}</div><br>
                            Direktur
                        </td>
                        <td style="vertical-align: top;">
                            &nbsp;
                        </td>
                        <td style="vertical-align: top;">
                            <div style="border-bottom: 1px solid #111; display: inline-block; min-width: 170px; font-weight: bold;">{nama_pemilik}</div><br>
                            Pemilik Toko
                        </td>
                    </tr>
                </table>
            </div>
        </div>
    </div>
</div>
        """

        # Register Template 1: Standard (11 Pasal) - Default
        DocumentTemplate.objects.update_or_create(
            form_definition=form,
            name="Surat Perjanjian Kerjasama (Standard)",
            defaults={
                "is_default": True,
                "is_active": True,
                "html_content": spk_standard_html.strip(),
                "page_size": "a4",
            },
        )

        # Register Template 2: Support Promosi (13 Pasal)
        DocumentTemplate.objects.update_or_create(
            form_definition=form,
            name="Surat Perjanjian Kerjasama (Support Promosi)",
            defaults={
                "is_default": False,
                "is_active": True,
                "html_content": spk_standard_html.strip(),
                "page_size": "a4",
            },
        )

        # Also update legacy name 'Surat Perjanjian Kerjasama' if exists for compatibility
        DocumentTemplate.objects.filter(
            form_definition=form,
            name="Surat Perjanjian Kerjasama",
        ).update(
            html_content=spk_standard_html.strip(),
            name="Surat Perjanjian Kerjasama (Standard)",
            is_default=True,
        )

    def _ensure_notification_rules(self, workflow, st1, st4):
        # Bersihkan rule lama yang terkunci kaku pada stage tertentu untuk workflow ini
        workflow.notification_rules.filter(
            event="approval_request",
            stage__isnull=False,
        ).delete()

        rules = [
            {
                "event": "submission_received",
                "stage": None,
                "use_triggering_stage": False,
                "defaults": {
                    "notify_submitter": True,
                    "notify_stage_assignees": False,
                    "notify_stage_groups": False,
                    "subject_template": "Permohonan Kontrak {nomor_spk} Berhasil Diajukan",
                    "body_template": "",
                },
            },
            {
                "event": "approval_request",
                "stage": None,
                "use_triggering_stage": True,
                "defaults": {
                    "use_triggering_stage": True,
                    "notify_submitter": False,
                    "notify_stage_groups": True,
                    "notify_stage_assignees": True,
                    "subject_template": "Persetujuan Diperlukan: Permohonan Kontrak {nomor_spk} - {nama_toko}",
                    "body_template": "",
                },
            },
            {
                "event": "approval_reminder",
                "stage": None,
                "use_triggering_stage": True,
                "defaults": {
                    "use_triggering_stage": True,
                    "notify_submitter": False,
                    "notify_stage_groups": True,
                    "notify_stage_assignees": True,
                    "subject_template": "Pengingat Persetujuan: Permohonan Kontrak {nomor_spk} - {nama_toko}",
                    "body_template": "",
                },
            },
            {
                "event": "submission_returned",
                "stage": None,
                "use_triggering_stage": False,
                "defaults": {
                    "notify_submitter": True,
                    "notify_stage_assignees": False,
                    "notify_stage_groups": False,
                    "subject_template": "Permintaan Revisi: Permohonan Kontrak {nomor_spk} - {nama_toko}",
                    "body_template": "",
                },
            },
            {
                "event": "workflow_denied",
                "stage": None,
                "use_triggering_stage": False,
                "defaults": {
                    "notify_submitter": True,
                    "notify_stage_assignees": False,
                    "notify_stage_groups": False,
                    "subject_template": "Pemberitahuan: Permohonan Kontrak {nomor_spk} - {nama_toko} Ditolak",
                    "body_template": "",
                },
            },
            {
                "event": "workflow_approved",
                "stage": None,
                "use_triggering_stage": False,
                "defaults": {
                    "notify_submitter": True,
                    "notify_stage_assignees": False,
                    "notify_stage_groups": False,
                    "subject_template": "Selamat! Permohonan Kontrak {nomor_spk} Telah Disetujui Penuh",
                    "body_template": "",
                },
            },
        ]

        for r in rules:
            NotificationRule.objects.update_or_create(
                workflow=workflow,
                event=r["event"],
                stage=r["stage"],
                defaults={
                    "use_triggering_stage": r["use_triggering_stage"],
                    **r["defaults"],
                },
            )

    def _get_field_definitions(self, sol_cabang, sol_channel, sol_brand, sol_perusahaan, sol_identitas, sol_pencairan, sol_komponen_support):
        fields = [
            # -----------------------------------------------------------------
            # Step 1: Informasi Pengajuan & Toko
            # -----------------------------------------------------------------
            # ↓↓↓ BRANCHING WORKFLOW: Toggle Switch untuk Pilihan Jalur Proses (di paling atas, 1 baris penuh) ↓↓↓
            {
                "field_name": "alur_proses_kontrak",
                "field_label": "Kontrak Manual / Offline",
                "field_type": "checkbox",
                "width": "full",
                "order": 0.5,  # Di paling atas Step 1, sebelum nomor_spk
                "step_number": 1,
                "required": False,  # Changed to False karena unchecked = "normal" (default)
                "readonly": False,
                "default_value": "",  # Empty string = unchecked = "normal"
                "help_text": "",  # Kosongkan help_text karena deskripsi sudah ada di dalam toggle card
                "css_class": "kontrak-method-toggle-switch",
            },
            {
                "field_name": "nomor_spk",
                "field_label": "Nomor SPK",
                "field_type": "text",
                "width": "half",  # Kembalikan ke half (2 kolom) seperti semula
                "order": 1,
                "step_number": 1,
                "required": False,
                "readonly": True,
                "default_value": "",
                "placeholder": "—",
                "help_text": "Terbit otomatis sesuai penomoran SPK dan Cabang.",
            },
            {
                "field_name": "cabang",
                "field_label": "Cabang / Area",
                "field_type": "select",
                "width": "half",  # Kembalikan ke half (pasangan nomor_spk)
                "order": 2,
                "step_number": 1,
                "required": False,
                "readonly": True,
                "css_class": "field-readonly",
                "shared_option_list": sol_cabang,
                "help_text": "Terkunci otomatis sesuai kantor cabang pemohon.",
            },
            {
                "field_name": "channel",
                "field_label": "Channel Distribusi",
                "field_type": "select",
                "width": "third",
                "order": 3,
                "step_number": 1,
                "required": True,
                "readonly": False,
                "shared_option_list": sol_channel,
                "help_text": "Pilih channel distribusi (Retail Mattress, Retail Foam, Industri).",
            },
            {
                "field_name": "brand",
                "field_label": "Brand Produk",
                "field_type": "text",
                "width": "full",
                "order": 4,
                "step_number": 1,
                "required": True,
                "readonly": False,
                "shared_option_list": sol_brand,
                "help_text": "Pilih minimal satu Brand Produk yang akan disertakan dalam kontrak.",
            },
            {
                "field_name": "perusahaan",
                "field_label": "Perusahaan (Pihak Pertama)",
                "field_type": "select",
                "width": "full",
                "order": 5,
                "step_number": 1,
                "required": False,
                "readonly": True,
                "css_class": "field-readonly d-none",
                "shared_option_list": sol_perusahaan,
                "help_text": "Terkunci otomatis sesuai badan hukum pemohon.",
            },
            {
                "field_name": "kode_customer_jde",
                "field_label": "Kode Customer JDE",
                "field_type": "text",
                "width": "full",
                "order": 6,
                "step_number": 1,
                "required": True,
                "help_text": "Masukkan kode customer JDE (contoh: 150731) lalu klik 'Cari Customer JDE' untuk autofill.",
            },
            {
                "field_name": "nama_toko",
                "field_label": "Nama Toko / Dealer",
                "field_type": "text",
                "width": "half",
                "order": 7,
                "step_number": 1,
                "required": False,
                "readonly": True,
                "help_text": "Autofill dari JDE Customer Lookup (readonly).",
            },
            {
                "field_name": "nama_pemilik",
                "field_label": "Nama Pemilik / Penanggung Jawab",
                "field_type": "text",
                "width": "half",
                "order": 8,
                "step_number": 1,
                "required": False,
                "readonly": False,
                "placeholder": "Masukkan nama lengkap pemilik toko",
                "help_text": "Nama pemilik/penanggung jawab toko (input manual untuk Pihak Kedua SPK).",
            },
            {
                "field_name": "alamat_toko",
                "field_label": "Alamat Lengkap Toko",
                "field_type": "text",
                "width": "half",
                "order": 9,
                "step_number": 1,
                "required": False,
                "readonly": True,
                "help_text": "Autofill dari JDE Customer Lookup (readonly).",
            },
            {
                "field_name": "no_telepon",
                "field_label": "No. Telepon / HP",
                "field_type": "text",
                "width": "half",
                "order": 10,
                "step_number": 1,
                "required": False,
                "readonly": True,
                "help_text": "Autofill dari JDE Customer Lookup (readonly).",
            },
            {
                "field_name": "email",
                "field_label": "Email Toko / Pemilik",
                "field_type": "email",
                "width": "half",
                "order": 11,
                "step_number": 1,
                "required": True,
                "readonly": False,
                "placeholder": "contoh: tokomebel@gmail.com",
                "help_text": "Email aktif toko/pemilik untuk notifikasi kontrak & penandatanganan digital.",
            },
            {
                "field_name": "kota",
                "field_label": "Kota / Kabupaten",
                "field_type": "text",
                "width": "half",
                "order": 12,
                "step_number": 1,
                "required": False,
                "readonly": True,
                "help_text": "Autofill dari JDE Customer Lookup (readonly).",
            },
            {
                "field_name": "nomor_npwp",
                "field_label": "Nomor NPWP Toko / Pemilik",
                "field_type": "text",
                "width": "half",
                "order": 13,
                "step_number": 1,
                "required": True,
                "readonly": False,
                "help_text": "15 atau 16 digit NPWP pemilik/toko (wajib diisi, terisi otomatis dari JDE jika tersedia).",
            },
            {
                "field_name": "nomor_nik",
                "field_label": "Nomor NIK (KTP)",
                "field_type": "text",
                "width": "half",
                "order": 14,
                "step_number": 1,
                "required": True,
                "readonly": False,
                "help_text": "16 digit Nomor Induk Kependudukan (KTP) pemilik toko (wajib diisi, terisi otomatis dari JDE jika tersedia).",
            },
            {
                "field_name": "asset_toko",
                "field_label": "Data Asset Toko",
                "field_type": "textarea",
                "width": "full",
                "order": 15,
                "step_number": 1,
                "required": False,
                "help_text": "Tabel dinamis aset display, neon box, dan papan nama toko.",
            },
            {
                "field_name": "market_share",
                "field_label": "Data Market Share",
                "field_type": "textarea",
                "width": "full",
                "order": 16,
                "step_number": 1,
                "required": False,
                "help_text": "Tabel dinamis estimasi omset penjualan produk vs kompetitor per bulan.",
            },

            # -----------------------------------------------------------------
            # Step 2: Detail Kontrak
            # -----------------------------------------------------------------
            {
                "field_name": "is_sales_support",
                "field_label": "Tipe Kontrak",
                "field_type": "radio",
                "choices": [
                    {"value": "false", "label": "Standar"},
                    {"value": "true", "label": "Sales Support"},
                ],
                "width": "full",
                "order": 20,  # Perbaiki order duplikat
                "step_number": 2,
                "required": False,
                "default_value": "false",
                "help_text": "Pilih Standar untuk 12 Pasal baku atau Sales Support untuk menyisipkan klausul Pasal 4 Support Promosi.",
            },
            {
                "field_name": "komponen_biaya_support",
                "field_label": "Komponen Biaya Support",
                "field_type": "select_multiple",
                "width": "half",
                "order": 21,  # Perbaiki order duplikat
                "step_number": 2,
                "required": False,
                "shared_option_list": sol_komponen_support,
                "help_text": "Pilih komponen biaya promosi resmi yang disupport.",
            },
            {
                "field_name": "persen_support",
                "field_label": "Persentase Support Promosi (%)",
                "field_type": "number",
                "width": "half",
                "order": 22,  # Perbaiki order duplikat
                "step_number": 2,
                "required": False,
                "default_value": "5",
                "placeholder": "5",
                "help_text": "Besaran persentase dukungan promosi (default: 5%).",
            },
            # --- Card 1: Target Penjualan & Skema Insentif (Pasal 3) ---
            {
                "field_name": "target_incentive",
                "field_label": "Tabel Target & Insentif",
                "field_type": "textarea",
                "width": "full",
                "order": 15,
                "step_number": 2,
                "required": False,
                "help_text": "Tabel dinamis skema target penjualan bulanan dan reward insentif.",
            },
            {
                "field_name": "jenis_pencairan_insentif",
                "field_label": "Jenis Pencairan Insentif",
                "field_type": "select",
                "width": "full",
                "order": 16,
                "step_number": 2,
                "required": True,
                "readonly": False,
                "shared_option_list": sol_pencairan,
                "help_text": "Pilih metode pencairan reward insentif toko.",
            },

            # --- Card 2: Periode & Masa Berlaku Kontrak (Pasal 4 / 5) ---
            {
                "field_name": "info_kontrak_lama",
                "field_label": "Informasi Kontrak Sebelumnya",
                "field_type": "display_text",
                "width": "full",
                "order": 17,
                "step_number": 2,
                "required": False,
                "default_value": "Status Kontrak: Sistem siap untuk data kontrak tahun sebelumnya. Pada pengajuan ini dianggap sebagai kontrak baru / perpanjangan aktif.",
            },
            {
                "field_name": "tanggal_mulai",
                "field_label": "Tanggal Mulai",
                "field_type": "date",
                "width": "half",
                "order": 18,
                "step_number": 2,
                "required": True,
            },
            {
                "field_name": "tanggal_berakhir",
                "field_label": "Tanggal Berakhir",
                "field_type": "date",
                "width": "half",
                "order": 19,
                "step_number": 2,
                "required": True,
            },
            {
                "field_name": "durasi",
                "field_label": "Durasi Kontrak",
                "field_type": "text",
                "width": "half",
                "order": 20,
                "step_number": 2,
                "required": False,
                "readonly": True,
                "css_class": "field-readonly",
                "placeholder": "Terhitung otomatis...",
                "help_text": "Dihitung otomatis dari tanggal mulai dan tanggal berakhir kontrak (misal: 1 Tahun, 1 Tahun 1 Bulan).",
            },
            {
                "field_name": "grace_period",
                "field_label": "Grace Period",
                "field_type": "text",
                "width": "half",
                "order": 21,
                "step_number": 2,
                "required": False,
                "readonly": False,
                "default_value": "1 Bulan",
                "placeholder": "1 Bulan",
                "help_text": "Masa tenggang pencapaian target setelah masa kontrak berakhir (default: 1 Bulan).",
            },

            # --- Card 3: Skema Diskon Produk (Pasal 5 / 6) ---
            {
                "field_name": "discount_scheme",
                "field_label": "Tabel Skema Diskon Produk",
                "field_type": "textarea",
                "width": "full",
                "order": 22,
                "step_number": 2,
                "required": False,
                "default_value": json.dumps([
                    {"komponen": "MD1", "nilai": "40%", "tipe": "Persentase", "keterangan": "—"},
                    {"komponen": "MD2", "nilai": "10%", "tipe": "Persentase", "keterangan": "—"},
                    {"komponen": "MTOP", "nilai": "5%",  "tipe": "Persentase", "keterangan": "(TOP)"},
                    {"komponen": "MD4", "nilai": "5%", "tipe": "Persentase", "keterangan": "(Special Price)"},
                    {"komponen": "MTHMT", "nilai": "0%", "tipe": "Persentase", "keterangan": "Program Thematic Yang Berlaku"},
                ]),
                "help_text": "Tabel dinamis rincian komponen potongan harga reguler.",
            },

            # --- Card 4: Tata Cara & Ketentuan Pembayaran (BAB III) ---
            {
                "field_name": "top",
                "field_label": "TOP (Term of Payment)",
                "field_type": "number",
                "width": "half",
                "order": 23,
                "step_number": 2,
                "required": True,
                "readonly": True,
                "placeholder": "Hari Kerja",
                "help_text": "Autofill dari payment terms JDE Customer (readonly).",
            },
            {
                "field_name": "bank_perusahaan",
                "field_label": "Nama Bank",
                "field_type": "text",
                "width": "third",
                "order": 24,
                "step_number": 2,
                "required": False,
                "readonly": True,
                "css_class": "field-readonly",
                "default_value": "BCA Cimahi – Bandung",
                "help_text": "",
            },
            {
                "field_name": "nomor_rekening_perusahaan",
                "field_label": "Nomor Rekening",
                "field_type": "text",
                "width": "third",
                "order": 24,
                "step_number": 2,
                "required": False,
                "readonly": True,
                "css_class": "field-readonly",
                "default_value": "139 8826 999 (IDR)",
                "help_text": "",
            },
            {
                "field_name": "atas_nama_rekening",
                "field_label": "Atas Nama (A/N)",
                "field_type": "text",
                "width": "third",
                "order": 24,
                "step_number": 2,
                "required": False,
                "readonly": True,
                "css_class": "field-readonly",
                "default_value": "PT. ROYAL ABADI SEJAHTERA",
                "help_text": "",
            },
            {
                "field_name": "rekening_perusahaan",
                "field_label": "Rekening Perusahaan",
                "field_type": "hidden",
                "width": "full",
                "order": 24,
                "step_number": 2,
                "required": False,
                "readonly": True,
                "css_class": "field-readonly d-none",
                "default_value": "BCA Cimahi – Bandung 139 8826 999 (IDR) a/n PT. ROYAL ABADI SEJAHTERA",
                "help_text": "",
            },

            # --- Card 5: Ketentuan Akhir & Tempat Pengesahan (BAB IV & Penutup) ---
            {
                "field_name": "kota_penandatanganan",
                "field_label": "Kota Penandatanganan",
                "field_type": "text",
                "width": "half",
                "order": 25,
                "step_number": 2,
                "required": True,
                "readonly": True,
                "css_class": "field-readonly",
                "default_value": "Bandung",
                "help_text": "Terisi otomatis: Bandung (readonly).",
            },
            {
                "field_name": "tanggal_penandatanganan",
                "field_label": "Tanggal Penandatanganan",
                "field_type": "date",
                "width": "half",
                "order": 26,
                "step_number": 2,
                "required": True,
            },

            # -----------------------------------------------------------------
            # Step 3: Preview & Konfirmasi
            # -----------------------------------------------------------------
            {
                "field_name": "preview_contract_tab",
                "field_label": "Preview Surat Perjanjian & Ringkasan",
                "field_type": "display_text",
                "width": "full",
                "order": 27,
                "step_number": 3,
                "required": False,
                "default_value": "",
            },
            {
                "field_name": "chk_konfirmasi_data",
                "field_label": "Saya telah memeriksa seluruh data pengajuan permohonan kontrak dengan benar.",
                "field_type": "checkbox",
                "width": "full",
                "order": 28,
                "step_number": 3,
                "required": True,
            },
            {
                "field_name": "chk_konfirmasi_preview",
                "field_label": "Saya telah memeriksa draft klausul Surat Perjanjian Kerjasama (SPK).",
                "field_type": "checkbox",
                "width": "full",
                "order": 29,
                "step_number": 3,
                "required": True,
            },
        ]
        return fields
 