"""
Management command to import official Master Item Barang & Jasa from
Rekap_Jenis_Barang_Jasa_COA_Royal_2025+.xlsx into MasterItemBiaya.

Usage:
    python manage.py import_master_item_biaya /path/to/Rekap_Jenis_Barang_Jasa_COA_Royal_2025+.xlsx
    python manage.py import_master_item_biaya /path/to/file.xlsx --deactivate-missing
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from django_forms_workflows.models import MasterItemBiaya, SharedOptionList


IT_KEYWORDS = (
    "keyboard", "mouse", "ram ", "ram", "ssd", "hdd", "printer", "kabel lan",
    "lan ", "rj45", "router", "switch", "hub", "laptop", "komputer", " pc",
    "pc ", "monitor", "scanner", "barcode", "flashdisk", "adaptor", "hdmi",
    "vga", "usb", "toner", "tinta", "wifi", "wi-fi", "cctv", "ups", "charger",
    "headset", "webcam", "fingerprint", "hardisk", "harddisk", "motherboard",
    "power supply", "psu", "proyektor", "cartridge", "ribbon", "access point",
)
ATK_KEYWORDS = (
    "kertas", "hvs", "pulpen", "pena", "spidol", "binder", "clip", "map ",
    "stopmap", "bantex", "lakban", "gunting", "cutter", "penggaris", "staples",
    "hekter", "buku", "amplop", "nota", "materai", "tinta", "stempel", "atk",
    "label", "pensil", "penghapus", "tipe-x", "tip-x", "lem ", "isoloasi",
    "isolasi", "double tape",
)
RT_KEYWORDS = (
    "galon", "aqua", "air minum", "kopi", "teh", "gula", "tissue", "tisu",
    "sabun", "pembersih", "karbol", "wipol", "pel ", "sapu", "lap ", "sampah",
    "pengharum", "stella", "bayfresh", "pewangi", "kanebo", "gayung", "ember",
    "kamar mandi", "toilet", "closet", "kloset", "konsumsi", "snack", "makan",
)
TRANSPORT_KEYWORDS = (
    "bbm", "bensin", "pertalite", "pertamax", "solar", "oli", "ban ", "tambal",
    "tol ", "parkir", "cuci mobil", "cuci motor", "kendaraan", "servis mobil",
    "service mobil", "tune up", "spooring", "balancing", "aki ", "busi",
    "kanvas", "kampas", "kir ", "stnk", "pajak kendaraan",
)
MKT_KEYWORDS = (
    "spanduk", "banner", "brosur", "flyer", "poster", "stiker", "sticker",
    "pameran", "event", "booth", "tenda", "merchandise", "promosi", "katalog",
    "display", "souvenir", "kaos", "seragam",
)


SUBKATEGORI_TO_KATEGORI = {
    # ATK
    "ATK, Cetakan, Materai & Perlengkapan Kantor": "ATK",
    "ATK & Perlengkapan Administrasi Pabrik": "ATK",
    # Perlengkapan Kantor & RT
    "Perlengkapan Kebersihan & Rumah Tangga Kantor": "Perlengkapan Kantor & RT",
    "Perlengkapan Kebersihan & Sanitasi Pabrik": "Perlengkapan Kantor & RT",
    "Konsumsi Kantor, Pantry & Perlengkapan Umum": "Perlengkapan Kantor & RT",
    "K3, APD & Konsumsi Area Pabrik": "Perlengkapan Kantor & RT",
    "K3, APD & Perlengkapan Keselamatan Pabrik": "Perlengkapan Kantor & RT",
    "Beban Umum & Administrasi Lainnya": "Perlengkapan Kantor & RT",
    "Sumbangan, Iuran Lingkungan & Retribusi": "Perlengkapan Kantor & RT",
    # IT & Elektronik
    "Aset Tetap / Upgrade Perangkat Bernilai >= Rp500rb": "IT & Elektronik",
    "Utilitas Kantor & Komunikasi": "IT & Elektronik",
    # Perawatan & Perbaikan (Maintenance)
    "Pemeliharaan & Perbaikan Mesin/Fasilitas Pabrik": "Perawatan & Perbaikan (Maintenance)",
    "Utilitas Pabrik (Listrik, Air, Gas, Komunikasi)": "Perawatan & Perbaikan (Maintenance)",
    "Overhead Pabrik Lainnya": "Perawatan & Perbaikan (Maintenance)",
    # Operasional & Transportasi
    "BBM, Parkir & Pemeliharaan Kendaraan Operasional": "Operasional & Transportasi",
    "BBM, Pelumas & Pemeliharaan Alat/Kendaraan Pabrik": "Operasional & Transportasi",
    # Marketing & Promosi
    "Beban Promosi, Pemasaran & Operasional Sales": "Marketing & Promosi",
    "Beban Penjualan & Pemasaran Lainnya": "Marketing & Promosi",
    # Bahan Baku
    "Bahan Penolong & Kemasan Produksi/Gudang": "Bahan Baku",
}

SKIP_SUBKATEGORI = {
    "Potongan Pajak / Diskon / Referensi Kas",
}


def _infer_kategori(nama_item, tipe, kat_utama, sub_kat):
    sk_clean = (sub_kat or "").strip()
    nm = f" {(nama_item or '').lower()} "

    # SubKategori yang memang menggabungkan Gedung/AC & Perangkat IT
    if sk_clean == "Pemeliharaan & Perbaikan Gedung, AC & Perangkat IT":
        if any(k in nm for k in IT_KEYWORDS):
            return "IT & Elektronik"
        return "Perawatan & Perbaikan (Maintenance)"

    # Prioritas utama: pemetaan langsung dari SubKategori Biaya (Analisa)
    if sk_clean in SUBKATEGORI_TO_KATEGORI:
        return SUBKATEGORI_TO_KATEGORI[sk_clean]

    # Fallback jika ada SubKategori baru di luar tabel
    sk = sk_clean.lower()
    if "atk" in sk:
        return "ATK"
    if any(k in sk for k in ("kebersihan", "rumah tangga", "konsumsi", "pantry", "k3", "apd", "sanitasi")):
        return "Perlengkapan Kantor & RT"
    if any(k in sk for k in ("bbm", "parkir", "kendaraan", "transportasi")):
        return "Operasional & Transportasi"
    if any(k in sk for k in ("promosi", "pemasaran", "penjualan")):
        return "Marketing & Promosi"
    if any(k in sk for k in ("bahan penolong", "kemasan")):
        return "Bahan Baku"
    if any(k in sk for k in ("aset tetap", "upgrade perangkat", "komunikasi")):
        return "IT & Elektronik"
    if any(k in sk for k in ("pemeliharaan", "perbaikan", "utilitas", "mesin", "gedung", "overhead")):
        return "Perawatan & Perbaikan (Maintenance)"
    return "Perlengkapan Kantor & RT" if tipe == "Barang" else "Perawatan & Perbaikan (Maintenance)"


def _clean_code(val):
    s = str(val or "").strip()
    if s in ("-", "—", "None", "null"):
        return ""
    if s.endswith(".0"):
        s = s[:-2]
    return s


class Command(BaseCommand):
    help = "Import Master Item Barang & Jasa from Rekap_Jenis_Barang_Jasa_COA_Royal_2025+.xlsx"

    def add_arguments(self, parser):
        parser.add_argument("xlsx_path", type=str, help="Path to the Excel file")
        parser.add_argument(
            "--sheet",
            type=str,
            default="Rekap_Jenis_Biaya_COA_2025+",
            help="Worksheet name",
        )
        parser.add_argument(
            "--deactivate-missing",
            action="store_true",
            help="Deactivate existing items that are not present in the Excel file",
        )

    def handle(self, *args, **options):
        try:
            import openpyxl
        except ImportError as exc:
            raise CommandError("openpyxl is required to import Excel files.") from exc

        xlsx_path = options["xlsx_path"]
        sheet_name = options["sheet"]
        deactivate_missing = options["deactivate_missing"]

        try:
            wb = openpyxl.load_workbook(xlsx_path, data_only=True)
        except Exception as exc:
            raise CommandError(f"Failed to open Excel file '{xlsx_path}': {exc}") from exc

        if sheet_name not in wb.sheetnames:
            raise CommandError(f"Sheet '{sheet_name}' not found. Available: {wb.sheetnames}")

        ws = wb[sheet_name]

        # Build live Kategori -> PIC map from DB SharedOptionList
        default_pic_map = {
            "ATK": "Rina Kartika",
            "Perlengkapan Kantor & RT": "Rina Kartika",
            "IT & Elektronik": "Budi Santoso",
            "Bahan Baku": "Budi Santoso",
            "Perawatan & Perbaikan (Maintenance)": "Hendra Wijaya",
            "Operasional & Transportasi": "Agus Prasetyo",
            "Marketing & Promosi": "Dian Permata",
        }
        pic_map = dict(default_pic_map)
        sol_kat = SharedOptionList.objects.filter(slug="kategori-barang-pic", is_active=True).first()
        if sol_kat and isinstance(sol_kat.items, list):
            for it in sol_kat.items:
                if isinstance(it, dict):
                    k = str(it.get("value") or it.get("label") or "").strip()
                    p = str(it.get("pic") or "").strip()
                    if k and p:
                        pic_map[k] = p

        created_count = 0
        updated_count = 0
        skipped_count = 0
        seen_keys = set()

        from django_forms_workflows.signals import (
            set_master_item_sync_suppressed,
            sync_master_items_to_shared_option_list,
        )

        set_master_item_sync_suppressed(True)
        try:
          with transaction.atomic():
            for row_idx, row in enumerate(ws.iter_rows(values_only=True), 1):
                if row_idx <= 4:
                    continue
                if not row or len(row) < 6:
                    continue

                nama_item = str(row[1] or "").strip()
                raw_jenis = str(row[2] or "").strip()
                if not nama_item or raw_jenis not in ("Barang", "Jasa"):
                    skipped_count += 1
                    continue

                # Truncate defensively to model max_length
                nama_item = nama_item[:255]
                kat_utama = str(row[4] or "").strip()
                sub_kat = str(row[5] or "").strip()[:255]
                if sub_kat in SKIP_SUBKATEGORI:
                    skipped_count += 1
                    continue
                kode_coa = _clean_code(row[9] if len(row) > 9 else "")[:50]
                kode_jde = _clean_code(row[10] if len(row) > 10 else "")[:50]
                nama_coa = _clean_code(row[11] if len(row) > 11 else "")[:255]

                dedup_key = (nama_item.lower(), raw_jenis)
                if dedup_key in seen_keys:
                    skipped_count += 1
                    continue
                seen_keys.add(dedup_key)

                kategori = _infer_kategori(nama_item, raw_jenis, kat_utama, sub_kat)
                pic_pusat = pic_map.get(kategori, "Rina Kartika")
                default_satuan = "Kegiatan" if raw_jenis == "Jasa" else "Unit"

                obj, created = MasterItemBiaya.objects.update_or_create(
                    nama_item=nama_item,
                    tipe=raw_jenis,
                    defaults={
                        "kategori": kategori,
                        "pic_pusat": pic_pusat,
                        "default_satuan": default_satuan,
                        "sub_kategori": sub_kat,
                        "kode_coa": kode_coa,
                        "kode_jde": kode_jde,
                        "nama_coa": nama_coa,
                        "is_active": True,
                    },
                )
                if created:
                    created_count += 1
                else:
                    updated_count += 1

            deactivated_count = 0
            if deactivate_missing:
                for item in MasterItemBiaya.objects.filter(is_active=True):
                    if (item.nama_item.lower(), item.tipe) not in seen_keys:
                        item.is_active = False
                        item.save(update_fields=["is_active", "updated_at"])
                        deactivated_count += 1
        finally:
            set_master_item_sync_suppressed(False)

        synced_count = sync_master_items_to_shared_option_list()
        self.stdout.write(
            self.style.SUCCESS(
                f"Import selesai: created={created_count}, updated={updated_count}, "
                f"skipped={skipped_count}, deactivated={deactivated_count}, "
                f"synced_to_shared_option_list={synced_count}"
            )
        )
