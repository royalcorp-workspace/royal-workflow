import json
import os
from datetime import timedelta
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from django_forms_workflows.models import (
    ApprovalTask,
    FormDefinition,
    FormSubmission,
    SharedOptionList,
    WorkflowStage,
)


class Command(BaseCommand):
    help = "Seed full realistic dummy data for Pengajuan Biaya across all workflow stages and statuses."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete existing pengajuan-biaya submissions before seeding dummy data.",
        )

    def handle(self, *args, **options):
        User = get_user_model()
        form_def = FormDefinition.objects.filter(slug="pengajuan-biaya").first()
        if not form_def:
            self.stderr.write(self.style.ERROR("FormDefinition 'pengajuan-biaya' tidak ditemukan."))
            return

        if options.get("reset"):
            deleted, _ = FormSubmission.objects.filter(form_definition=form_def).delete()
            self.stdout.write(f"Deleted {deleted} existing pengajuan-biaya submissions.")

        # Resolve users
        def get_u(username, fallback=None):
            return User.objects.filter(username=username).first() or fallback

        admin_u = User.objects.filter(is_superuser=True).first() or User.objects.first()
        kasir_u = get_u("kasir.cabang", admin_u)
        staff_u = get_u("staff.operasional", kasir_u)
        asm_u = get_u("area.sales.manager", admin_u)
        pic_u = get_u("pic.pusat", admin_u)
        gm_u = get_u("general.manager", admin_u)
        fin_u = get_u("finance.ops", admin_u)

        stages = {
            st.order: st
            for st in WorkflowStage.objects.filter(workflow=form_def.workflow).order_by("order")
        }

        # Load dynamic PIC & Plafon mapping from SharedOptionList
        pic_map = {}
        sol_kat = SharedOptionList.objects.filter(slug="kategori-barang-pic", is_active=True).first()
        if sol_kat and isinstance(sol_kat.items, list):
            for it in sol_kat.items:
                if isinstance(it, dict) and it.get("value"):
                    pic_map[it["value"]] = it.get("pic", "Rina Kartika")

        plafon_map = {}
        sol_lim = SharedOptionList.objects.filter(slug="plafon-limit-cabang", is_active=True).first()
        if sol_lim and isinstance(sol_lim.items, list):
            for it in sol_lim.items:
                if isinstance(it, dict) and it.get("value"):
                    lim_val = it.get("limit") if it.get("limit") is not None else it.get("limit_anggaran", 10000000)
                    plafon_map[it["value"]] = int(lim_val)

        now = timezone.now()
        mmyy = now.strftime("%m%y")
        today_str = now.strftime("%Y-%m-%d")

        def build_items(rows):
            items = []
            lines = []
            total = 0
            for idx, (desc, qty, sat, harga) in enumerate(rows, start=1):
                sub = qty * harga
                total += sub
                items.append({
                    "no": idx,
                    "deskripsi": desc,
                    "nama": desc,
                    "qty": qty,
                    "satuan": sat,
                    "harga_satuan": harga,
                    "harga": harga,
                    "subtotal": sub,
                })
                lines.append(f"{idx}. {desc} ({qty} {sat} @ Rp {harga:,}) = Rp {sub:,}".replace(",", "."))
            return items, "\n".join(lines), total

        dummy_specs = [
            {
                "nomor": f"FPB-CABANG JAKARTA PUSAT-{mmyy}-0001",
                "submitter": kasir_u,
                "cabang": "Cabang Jakarta Pusat",
                "kategori": "ATK",
                "catatan": "Pengadaan ATK bulanan operasional admin & sales counter Jakarta Pusat.",
                "metode": "Transfer Rekening Bank",
                "bank": "BCA",
                "rek": "5210482910",
                "items": [
                    ("Kertas HVS A4 80gr PaperOne", 10, "Rim", 58000),
                    ("Tinta Printer Epson 003 Black & Color", 6, "Botol", 95000),
                    ("Binder Clip & Paper Clip Set", 12, "Box", 22000),
                ],
                "status": "pending_approval",
                "current_stage": 1,
                "approved_stages": [],
                "days_ago": 1,
            },
            {
                "nomor": f"FPB-CABANG JAKARTA BARAT-{mmyy}-0002",
                "submitter": staff_u,
                "cabang": "Cabang Jakarta Barat",
                "kategori": "IT & Elektronik",
                "catatan": "Penggantian UPS dan kabel LAN workstation kasir cabang Jakarta Barat.",
                "metode": "Transfer Rekening Bank",
                "bank": "Mandiri",
                "rek": "1180004928172",
                "items": [
                    ("UPS APC Back-UPS 650VA", 2, "Unit", 875000),
                    ("Kabel LAN Cat6 Belden + RJ45", 1, "Roll", 450000),
                ],
                "status": "pending_approval",
                "current_stage": 2,
                "approved_stages": [(1, asm_u, "Disetujui ASM, kebutuhan mendesak untuk kasir.")],
                "days_ago": 2,
            },
            {
                "nomor": f"FPB-CABANG BANDUNG-{mmyy}-0003",
                "submitter": kasir_u,
                "cabang": "Cabang Bandung",
                "kategori": "Perawatan & Perbaikan (Maintenance)",
                "catatan": "Servis rutin AC showroom dan perbaikan lampu display utama Bandung.",
                "metode": "Virtual Account / Lainnya",
                "bank": "Mandiri VA",
                "rek": "889081234567890",
                "items": [
                    ("Cuci & Isi Freon AC Split 2 PK", 4, "Unit", 225000),
                    ("Lampu Sorot LED Tracklight 30W", 8, "Pcs", 145000),
                    ("Jasa Teknisi Listrik & Instalasi", 1, "Kegiatan", 350000),
                ],
                "status": "pending_approval",
                "current_stage": 3,
                "approved_stages": [
                    (1, asm_u, "Sesuai jadwal perawatan berkala showroom Bandung."),
                    (2, pic_u, "Harga vendor sudah sesuai standar pusat."),
                ],
                "days_ago": 3,
            },
            {
                "nomor": f"FPB-CABANG SURABAYA-{mmyy}-0004",
                "submitter": staff_u,
                "cabang": "Cabang Surabaya",
                "kategori": "Operasional & Transportasi",
                "catatan": "Biaya BBM armada kirim & tol pengiriman area Sidoarjo-Gresik.",
                "metode": "Cash",
                "bank": "",
                "rek": "",
                "items": [
                    ("BBM Solar Armada Box Pengiriman", 120, "Liter", 6800),
                    ("Saldo E-Toll Operasional Pengiriman", 3, "Unit", 250000),
                ],
                "status": "pending_approval",
                "current_stage": 4,
                "approved_stages": [
                    (1, asm_u, "OK lanjut ke PIC Pusat."),
                    (2, pic_u, "Volume pengiriman sesuai surat jalan."),
                    (3, gm_u, "Disetujui GM untuk pencairan kas kecil."),
                ],
                "days_ago": 4,
            },
            {
                "nomor": f"FPB-KANTOR PUSAT (HO)-{mmyy}-0005",
                "submitter": kasir_u,
                "cabang": "Kantor Pusat (HO)",
                "kategori": "Marketing & Promosi",
                "catatan": "Cetak brosur & X-Banner pameran akhir tahun Royal Corporation.",
                "metode": "Transfer Rekening Bank",
                "bank": "BRI",
                "rek": "032101000482509",
                "items": [
                    ("Cetak Brosur Art Paper 150gr Full Color", 10, "Box", 320000),
                    ("Standing X-Banner + Cetak Flexy", 6, "Set", 165000),
                ],
                "status": "pending_approval",
                "current_stage": 5,
                "approved_stages": [
                    (1, asm_u, "Disetujui ASM."),
                    (2, pic_u, "Design & spesifikasi cetak terverifikasi."),
                    (3, gm_u, "Approved GM untuk materi pameran."),
                    (4, fin_u, "Dana sudah ditransfer ke rekening vendor/pemohon."),
                ],
                "extra": {
                    "status_transfer_dana": "Sudah Ditransfer",
                    "tanggal_transfer_dana": today_str,
                    "nomor_referensi_transfer": "TRF-HO-20261204-882",
                },
                "days_ago": 5,
            },
            {
                "nomor": f"FPB-CABANG JAKARTA PUSAT-{mmyy}-0006",
                "submitter": kasir_u,
                "cabang": "Cabang Jakarta Pusat",
                "kategori": "Perlengkapan Kantor & RT",
                "catatan": "Pengadaan air galon, tissue, dan perlengkapan pantry cabang Jakarta Pusat.",
                "metode": "Cash",
                "bank": "",
                "rek": "",
                "items": [
                    ("Air Minum Galon Isi Ulang", 20, "Galon", 21000),
                    ("Facial Tissue & Tissue Roll", 15, "Pack", 28000),
                    ("Paket Kopi, Teh & Gula Pantry", 2, "Set", 185000),
                ],
                "status": "pending_approval",
                "current_stage": 6,
                "approved_stages": [
                    (1, asm_u, "OK."),
                    (2, pic_u, "Sesuai kebutuhan bulanan pantry."),
                    (3, gm_u, "Disetujui."),
                    (4, fin_u, "Pencairan kas kecil selesai."),
                    (5, kasir_u, "Nota fisik & nomor PWVM sudah diinput."),
                ],
                "extra": {
                    "status_transfer_dana": "Sudah Ditransfer",
                    "tanggal_transfer_dana": today_str,
                    "nomor_referensi_transfer": "PC-JKT-20261203-019",
                    "nomor_ppvm": "PWVM-2026-00841",
                    "realisasi_nominal": 1190000,
                    "catatan_realisasi": "Realisasi sesuai nota toko, selisih Rp 20.000 lebih hemat dari estimasi.",
                },
                "days_ago": 6,
            },
            {
                "nomor": f"FPB-CABANG BANDUNG-{mmyy}-0007",
                "submitter": staff_u,
                "cabang": "Cabang Bandung",
                "kategori": "ATK",
                "catatan": "Kebutuhan map arsip kontrak & materai operasional cabang Bandung.",
                "metode": "Transfer Rekening Bank",
                "bank": "BCA",
                "rek": "2830192837",
                "items": [
                    ("Map Bantex Folio Lever Arch", 24, "Pcs", 34000),
                    ("Lakban Bening & Coklat Packing", 12, "Roll", 18000),
                ],
                "status": "approved",
                "current_stage": None,
                "approved_stages": [
                    (1, asm_u, "Disetujui."),
                    (2, pic_u, "Disetujui."),
                    (3, gm_u, "Disetujui."),
                    (4, fin_u, "Dana ditransfer."),
                    (5, staff_u, "PWVM diinput."),
                    (6, fin_u, "PWVM cocok dengan JDE. Closing selesai."),
                ],
                "extra": {
                    "status_transfer_dana": "Sudah Ditransfer",
                    "tanggal_transfer_dana": today_str,
                    "nomor_referensi_transfer": "TRF-BDG-20261201-410",
                    "nomor_ppvm": "PWVM-2026-00812",
                    "realisasi_nominal": 1032000,
                    "catatan_realisasi": "Semua dokumen realisasi lengkap dan cocok.",
                },
                "days_ago": 8,
            },
            {
                "nomor": f"FPB-CABANG SURABAYA-{mmyy}-0008",
                "submitter": kasir_u,
                "cabang": "Cabang Surabaya",
                "kategori": "IT & Elektronik",
                "catatan": "Pengajuan pembelian monitor tambahan ruang meeting Surabaya.",
                "metode": "Transfer Rekening Bank",
                "bank": "BCA",
                "rek": "0881928374",
                "items": [
                    ("Monitor LED 27 Inch 4K", 2, "Unit", 4250000),
                ],
                "status": "rejected",
                "current_stage": 3,
                "approved_stages": [
                    (1, asm_u, "Diteruskan ke pusat untuk review anggaran."),
                    (2, pic_u, "Spesifikasi dicek."),
                ],
                "rejected_stage": (3, gm_u, "Ditolak: Pembelian aset monitor tidak mendesak dan melebihi prioritas anggaran Q4."),
                "days_ago": 7,
            },
            {
                "nomor": f"FPB-CABANG JAKARTA BARAT-{mmyy}-0009",
                "submitter": kasir_u,
                "cabang": "Cabang Jakarta Barat",
                "kategori": "Perlengkapan Kantor & RT",
                "catatan": "Pembelian alat kebersihan & pengharum ruangan otomatis.",
                "metode": "Cash",
                "bank": "",
                "rek": "",
                "items": [
                    ("Dispenser Pengharum Ruangan + Refill", 5, "Set", 145000),
                    ("Kain Pel Microfiber & Sapu", 4, "Set", 85000),
                ],
                "status": "needs_revision",
                "current_stage": 2,
                "approved_stages": [
                    (1, asm_u, "Disetujui ASM."),
                ],
                "revision_stage": (2, pic_u, "Mohon lampirkan penawaran harga pembanding dan kurangi jumlah dispenser menjadi 3 set."),
                "days_ago": 3,
            },
            {
                "nomor": f"FPB-CABANG JAKARTA PUSAT-{mmyy}-0010",
                "submitter": kasir_u,
                "cabang": "Cabang Jakarta Pusat",
                "kategori": "ATK",
                "catatan": "Draft pengajuan kertas & spidol whiteboard untuk training mingguan.",
                "metode": "Transfer Rekening Bank",
                "bank": "BCA",
                "rek": "5210482910",
                "items": [
                    ("Spidol Boardmarker Snowman Hitam/Biru", 3, "Box", 88000),
                    ("Kertas HVS F4 75gr", 5, "Rim", 62000),
                ],
                "status": "draft",
                "current_stage": None,
                "approved_stages": [],
                "days_ago": 0,
            },
        ]

        # Track cumulative used budget per cabang for active statuses
        used_by_cabang = {}
        created_count = 0

        # Ensure sample dummy attachment files exist in MEDIA_ROOT/pengajuan_biaya/dummy/
        dummy_media_dir = os.path.join(str(settings.MEDIA_ROOT), "pengajuan_biaya", "dummy")
        os.makedirs(dummy_media_dir, exist_ok=True)

        svg_rel_path = "pengajuan_biaya/dummy/nota_pembelian_sample.svg"
        svg_abs_path = os.path.join(str(settings.MEDIA_ROOT), svg_rel_path)
        svg_content = """<svg xmlns="http://www.w3.org/2000/svg" width="700" height="420" viewBox="0 0 700 420">
  <rect width="700" height="420" fill="#ffffff" stroke="#d1d5db" stroke-width="2"/>
  <rect width="700" height="64" fill="#1f2937"/>
  <text x="28" y="40" font-family="Arial, sans-serif" font-size="20" font-weight="bold" fill="#ffffff">NOTA / KUITANSI PEMBELIAN RESMI</text>
  <text x="28" y="102" font-family="Arial, sans-serif" font-size="14" font-weight="bold" fill="#111827">PT ROYAL ABADI SEJAHTERA</text>
  <text x="28" y="126" font-family="Arial, sans-serif" font-size="12" fill="#4b5563">No. Nota: INV-2026-1208-001 | Tanggal: 08 Des 2026</text>
  <line x1="28" y1="145" x2="672" y2="145" stroke="#e5e7eb" stroke-width="1.5"/>
  <text x="28" y="176" font-family="Arial, sans-serif" font-size="13" fill="#111827">1. Pengadaan Operasional &amp; Perlengkapan Kantor</text>
  <text x="520" y="176" font-family="monospace" font-size="13" font-weight="bold" fill="#111827">Rp 1.414.000</text>
  <text x="28" y="206" font-family="Arial, sans-serif" font-size="13" fill="#111827">2. Jasa Servis &amp; Pemeliharaan Berkala</text>
  <text x="520" y="206" font-family="monospace" font-size="13" font-weight="bold" fill="#111827">Rp   996.000</text>
  <line x1="28" y1="240" x2="672" y2="240" stroke="#111827" stroke-width="1.5"/>
  <text x="28" y="274" font-family="Arial, sans-serif" font-size="15" font-weight="bold" fill="#111827">TOTAL PEMBAYARAN</text>
  <text x="505" y="274" font-family="monospace" font-size="16" font-weight="bold" fill="#111827">Rp 2.410.000</text>
  <rect x="470" y="315" width="180" height="65" rx="6" fill="#f3f4f6" stroke="#4b5563" stroke-width="1.5"/>
  <text x="560" y="346" text-anchor="middle" font-family="Arial, sans-serif" font-size="13" font-weight="bold" fill="#111827">LUNAS / PAID</text>
  <text x="560" y="366" text-anchor="middle" font-family="Arial, sans-serif" font-size="10" fill="#4b5563">Verified Sample Attachment</text>
</svg>"""
        with open(svg_abs_path, "w", encoding="utf-8") as fh:
            fh.write(svg_content)

        pdf_rel_path = "pengajuan_biaya/dummy/penawaran_vendor_sample.pdf"
        pdf_abs_path = os.path.join(str(settings.MEDIA_ROOT), pdf_rel_path)
        try:
            import weasyprint
            weasyprint.HTML(string="""
            <html><body style="font-family:Arial,sans-serif;padding:24px;color:#111827;">
              <h2 style="border-bottom:2px solid #111827;padding-bottom:8px;">SURAT PENAWARAN HARGA VENDOR</h2>
              <p><strong>No. Dokumen:</strong> SPH-VND-2026-089</p>
              <p><strong>Kepada:</strong> PT Royal Abadi Sejahtera</p>
              <table style="width:100%;border-collapse:collapse;margin-top:16px;" border="1" cellpadding="6">
                <tr style="background:#1f2937;color:#fff;"><th>No</th><th>Item</th><th>Qty</th><th>Harga</th></tr>
                <tr><td>1</td><td>Paket Material &amp; Jasa Operasional</td><td>1 Paket</td><td align="right">Rp 2.410.000</td></tr>
              </table>
              <p style="margin-top:24px;color:#4b5563;font-size:12px;">Dokumen contoh penawaran resmi untuk verifikasi preview multi-file PDF.</p>
            </body></html>
            """).write_pdf(pdf_abs_path)
        except Exception:
            with open(pdf_abs_path, "wb") as fh:
                fh.write(b"%PDF-1.4\n1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>endobj\nxref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \ntrailer<< /Size 4 /Root 1 0 R >>\nstartxref\n190\n%%EOF")

        sample_multi_lampiran = [
            {
                "nama": "Bukti Nota / Kuitansi Pembelian",
                "filename": "nota_pembelian_sample.svg",
                "path": svg_rel_path,
                "content_type": "image/svg+xml",
            },
            {
                "nama": "Surat Penawaran Harga Vendor (PDF)",
                "filename": "penawaran_vendor_sample.pdf",
                "path": pdf_rel_path,
                "content_type": "application/pdf",
            },
        ]

        for idx_spec, spec in enumerate(dummy_specs):
            cabang = spec["cabang"]
            kategori = spec["kategori"]
            pic_name = pic_map.get(kategori, "Rina Kartika")
            limit_anggaran = plafon_map.get(cabang, 10000000)
            items_list, rincian_text, total_nominal = build_items(spec["items"])

            used_before = used_by_cabang.get(cabang, 0)
            sisa_limit = max(0, limit_anggaran - used_before)

            attach_multi = idx_spec in (0, 2, 4, 6)
            lampiran_list = [dict(x) for x in sample_multi_lampiran] if attach_multi else []

            form_data = {
                "nomor_pengajuan": spec["nomor"],
                "tanggal_pengajuan": (now - timedelta(days=spec["days_ago"])).strftime("%Y-%m-%d"),
                "cabang": cabang,
                "kategori_barang": kategori,
                "pic": pic_name,
                "catatan_pengajuan": spec["catatan"],
                "limit_anggaran": limit_anggaran,
                "limit_terpakai": used_before,
                "sisa_limit": sisa_limit,
                "total_nominal": total_nominal,
                "items_data": items_list,
                "rincian_item": rincian_text,
                "metode_pembayaran": spec["metode"],
                "nama_bank": spec["bank"],
                "nomor_rekening": spec["rek"],
                "lampiran_list": lampiran_list,
                "lampiran_data": json.dumps(lampiran_list),
                "status_transfer_dana": "Belum Ditransfer",
            }
            if spec.get("extra"):
                form_data.update(spec["extra"])

            if spec["status"] in ("submitted", "pending_approval", "approved"):
                used_by_cabang[cabang] = used_before + total_nominal

            submitted_at = None if spec["status"] == "draft" else (now - timedelta(days=spec["days_ago"]))
            completed_at = now if spec["status"] in ("approved", "rejected") else None

            sub = FormSubmission.objects.create(
                form_definition=form_def,
                submitter=spec["submitter"],
                form_data=form_data,
                status=spec["status"],
                current_step=spec["current_stage"] or 1,
                submitted_at=submitted_at,
                completed_at=completed_at,
            )

            # Create historical completed tasks
            for st_num, actor, comment in spec.get("approved_stages", []):
                st_obj = stages.get(st_num)
                if not st_obj:
                    continue
                ApprovalTask.objects.create(
                    submission=sub,
                    workflow_stage=st_obj,
                    assigned_group=st_obj.approval_groups.first(),
                    stage_number=st_num,
                    step_number=st_num,
                    step_name=st_obj.name,
                    status="approved",
                    decision="approved",
                    completed_by=actor,
                    comments=comment,
                    completed_at=now - timedelta(days=max(0, spec["days_ago"] - 1)),
                )

            # Create rejected or revision task if applicable
            if spec.get("rejected_stage"):
                st_num, actor, comment = spec["rejected_stage"]
                st_obj = stages.get(st_num)
                if st_obj:
                    ApprovalTask.objects.create(
                        submission=sub,
                        workflow_stage=st_obj,
                        assigned_group=st_obj.approval_groups.first(),
                        stage_number=st_num,
                        step_number=st_num,
                        step_name=st_obj.name,
                        status="rejected",
                        decision="rejected",
                        completed_by=actor,
                        comments=comment,
                        completed_at=now - timedelta(days=1),
                    )

            if spec.get("revision_stage"):
                st_num, actor, comment = spec["revision_stage"]
                st_obj = stages.get(st_num)
                if st_obj:
                    ApprovalTask.objects.create(
                        submission=sub,
                        workflow_stage=st_obj,
                        assigned_group=st_obj.approval_groups.first(),
                        stage_number=st_num,
                        step_number=st_num,
                        step_name=st_obj.name,
                        status="returned",
                        decision="returned",
                        completed_by=actor,
                        comments=comment,
                        completed_at=now - timedelta(days=1),
                    )

            # Create active pending task if status == pending_approval
            if spec["status"] == "pending_approval" and spec["current_stage"]:
                st_num = spec["current_stage"]
                st_obj = stages.get(st_num)
                if st_obj:
                    ApprovalTask.objects.create(
                        submission=sub,
                        workflow_stage=st_obj,
                        assigned_group=st_obj.approval_groups.first(),
                        stage_number=st_num,
                        step_number=st_num,
                        step_name=st_obj.name,
                        status="pending",
                    )

            created_count += 1

        self.stdout.write(
            self.style.SUCCESS(f"Berhasil membuat {created_count} dummy Pengajuan Biaya lengkap (pending stage 1-6, approved, rejected, revision_requested, draft).")
        )
