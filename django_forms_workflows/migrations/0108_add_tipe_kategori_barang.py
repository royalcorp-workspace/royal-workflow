from django.db import migrations


TIPE_MAP = {
    "ATK": "Barang",
    "Perlengkapan Kantor & RT": "Barang",
    "IT & Komunikasi": "Barang",
    "IT & Elektronik": "Barang",
    "Bahan Baku": "Barang",
    "Pemeliharaan & Gedung (Maintenance)": "Non-Barang",
    "Perawatan & Perbaikan (Maintenance)": "Non-Barang",
    "Operasional Kendaraan & Transportasi": "Non-Barang",
    "Operasional & Transportasi": "Non-Barang",
    "Sales, Marketing & Promosi": "Non-Barang",
    "Marketing & Promosi": "Non-Barang",
}


def add_tipe_to_kategori(apps, schema_editor):
    SharedOptionList = apps.get_model("django_forms_workflows", "SharedOptionList")
    sol = SharedOptionList.objects.filter(slug="kategori-barang-pic").first()
    if not sol or not isinstance(sol.items, list):
        return
    updated = []
    for it in sol.items:
        if isinstance(it, dict):
            val = str(it.get("value") or it.get("label") or "").strip()
            new_it = dict(it)
            if val in TIPE_MAP:
                new_it["tipe"] = TIPE_MAP[val]
            elif not new_it.get("tipe"):
                low = val.lower()
                if any(tok in low for tok in ("maintenance", "perawatan", "pemeliharaan", "transportasi", "kendaraan", "marketing", "promosi", "jasa")):
                    new_it["tipe"] = "Non-Barang"
                else:
                    new_it["tipe"] = "Barang"
            updated.append(new_it)
    sol.items = updated
    sol.save(update_fields=["items"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("django_forms_workflows", "0107_update_plafon_limit_mingguan"),
    ]

    operations = [
        migrations.RunPython(add_tipe_to_kategori, noop_reverse),
    ]
