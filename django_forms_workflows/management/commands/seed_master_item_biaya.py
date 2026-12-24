"""
Idempotent seeder for MasterItemBiaya (Master Item Barang & Jasa) without
requiring an external Excel file.

Usage:
    python manage.py seed_master_item_biaya
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from django_forms_workflows.models import MasterItemBiaya
from django_forms_workflows.signals import (
    set_master_item_sync_suppressed,
    sync_master_items_to_shared_option_list,
)


DEFAULT_SEED_FILE = (
    Path(__file__).resolve().parents[2] / "data" / "master_item_biaya_seed.json"
)


class Command(BaseCommand):
    help = "Seed MasterItemBiaya (Master Item Barang & Jasa) secara idempoten dari JSON bawaan repo."

    def add_arguments(self, parser):
        parser.add_argument(
            "--file",
            type=str,
            default=str(DEFAULT_SEED_FILE),
            help="Path opsional ke file JSON seed MasterItemBiaya.",
        )

    def handle(self, *args, **options):
        seed_path = Path(options["file"])
        if not seed_path.exists():
            raise CommandError(f"Seed file tidak ditemukan: {seed_path}")

        with seed_path.open("r", encoding="utf-8") as fh:
            rows = json.load(fh)

        created_count = 0
        updated_count = 0
        unchanged_count = 0

        set_master_item_sync_suppressed(True)
        try:
            with transaction.atomic():
                for row in rows:
                    nama_item = str(row.get("nama_item") or "").strip()[:255]
                    tipe = str(row.get("tipe") or "").strip()
                    if not nama_item or tipe not in ("Barang", "Jasa"):
                        continue

                    defaults = {
                        "kategori": str(row.get("kategori") or "").strip()[:100],
                        "pic_pusat": str(row.get("pic_pusat") or "").strip()[:150],
                        "default_satuan": str(row.get("default_satuan") or "Unit").strip()[:50],
                        "sub_kategori": str(row.get("sub_kategori") or "").strip()[:255],
                        "kode_coa": str(row.get("kode_coa") or "").strip()[:50],
                        "kode_jde": str(row.get("kode_jde") or "").strip()[:50],
                        "nama_coa": str(row.get("nama_coa") or "").strip()[:255],
                        "is_active": bool(row.get("is_active", True)),
                    }

                    obj, created = MasterItemBiaya.objects.get_or_create(
                        nama_item=nama_item,
                        tipe=tipe,
                        defaults=defaults,
                    )
                    if created:
                        created_count += 1
                    else:
                        changed = False
                        for field, val in defaults.items():
                            if getattr(obj, field) != val:
                                setattr(obj, field, val)
                                changed = True
                        if changed:
                            obj.save()
                            updated_count += 1
                        else:
                            unchanged_count += 1
        finally:
            set_master_item_sync_suppressed(False)

        synced_count = sync_master_items_to_shared_option_list()
        self.stdout.write(
            self.style.SUCCESS(
                f"Seed MasterItemBiaya selesai: created={created_count}, "
                f"updated={updated_count}, unchanged={unchanged_count}, "
                f"total={MasterItemBiaya.objects.count()}, "
                f"synced_to_shared_option_list={synced_count}"
            )
        )
