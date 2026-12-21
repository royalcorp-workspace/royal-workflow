from django.db import migrations


DEFAULT_ITEMS = [
    # ── Barang: ATK ──
    ("Kertas HVS A4 75/80 gr", "Barang", "ATK", "Rina Kartika", "Rim"),
    ("Kertas HVS F4 75/80 gr", "Barang", "ATK", "Rina Kartika", "Rim"),
    ("Pulpen Gel Hitam/Biru", "Barang", "ATK", "Rina Kartika", "Box"),
    ("Binder Clip & Paper Clip", "Barang", "ATK", "Rina Kartika", "Pack"),
    ("Buku Ekspedisi / Agenda", "Barang", "ATK", "Rina Kartika", "Pcs"),
    ("Tinta / Toner Printer", "Barang", "ATK", "Rina Kartika", "Unit"),
    ("Spidol Boardmarker", "Barang", "ATK", "Rina Kartika", "Pcs"),
    ("Map Folio / Stopmap / Bantex", "Barang", "ATK", "Rina Kartika", "Pcs"),
    ("Lakban Bening / Coklat", "Barang", "ATK", "Rina Kartika", "Roll"),
    ("Gunting / Cutter / Penggaris", "Barang", "ATK", "Rina Kartika", "Pcs"),
    # ── Barang: Perlengkapan Kantor & RT ──
    ("Air Minum Galon", "Barang", "Perlengkapan Kantor & RT", "Rina Kartika", "Galon"),
    ("Paket Kopi, Teh, Gula", "Barang", "Perlengkapan Kantor & RT", "Rina Kartika", "Pack"),
    ("Tissue Roll / Facial Tissue", "Barang", "Perlengkapan Kantor & RT", "Rina Kartika", "Pack"),
    ("Sabun Cuci Tangan & Piring", "Barang", "Perlengkapan Kantor & RT", "Rina Kartika", "Botol"),
    ("Pembersih Lantai & Karbol", "Barang", "Perlengkapan Kantor & RT", "Rina Kartika", "Botol"),
    ("Kantong Sampah Plastik Hitam", "Barang", "Perlengkapan Kantor & RT", "Rina Kartika", "Pack"),
    ("Sapu, Pel & Kain Lap", "Barang", "Perlengkapan Kantor & RT", "Rina Kartika", "Set"),
    ("Pengharum Ruangan", "Barang", "Perlengkapan Kantor & RT", "Rina Kartika", "Pcs"),
    ("Tempat Sampah Pedal", "Barang", "Perlengkapan Kantor & RT", "Rina Kartika", "Unit"),
    # ── Barang: IT & Elektronik ──
    ("Mouse", "Barang", "IT & Elektronik", "Budi Santoso", "Unit"),
    ("Keyboard", "Barang", "IT & Elektronik", "Budi Santoso", "Unit"),
    ("Kabel LAN Cat6 + RJ45", "Barang", "IT & Elektronik", "Budi Santoso", "Meter"),
    ("Flashdisk USB 32GB / 64GB", "Barang", "IT & Elektronik", "Budi Santoso", "Pcs"),
    ("Adaptor / Charger Laptop / PC", "Barang", "IT & Elektronik", "Budi Santoso", "Unit"),
    ("Kabel HDMI / VGA Converter", "Barang", "IT & Elektronik", "Budi Santoso", "Pcs"),
    ("Router / Switch Hub", "Barang", "IT & Elektronik", "Budi Santoso", "Unit"),
    ("Headset / Web Camera", "Barang", "IT & Elektronik", "Budi Santoso", "Unit"),
    ("Lampu LED Downlight / Tube", "Barang", "IT & Elektronik", "Budi Santoso", "Pcs"),
    # ── Barang: Bahan Baku ──
    ("Bahan Baku Produksi Utama", "Barang", "Bahan Baku", "Budi Santoso", "Unit"),
    ("Bahan Baku Pembantu / Kemasan", "Barang", "Bahan Baku", "Budi Santoso", "Pack"),
    ("Material Pendukung Operasional", "Barang", "Bahan Baku", "Budi Santoso", "Unit"),
    # ── Jasa: Perawatan & Perbaikan (Maintenance) ──
    ("Service Printer", "Jasa", "IT & Elektronik", "Budi Santoso", "Kegiatan"),
    ("Cuci & Servis Berkala AC", "Jasa", "Perawatan & Perbaikan (Maintenance)", "Hendra Wijaya", "Unit"),
    ("Tambah / Isi Freon AC", "Jasa", "Perawatan & Perbaikan (Maintenance)", "Hendra Wijaya", "Unit"),
    ("Perbaikan Kran, Pipa Air & Sanitasi", "Jasa", "Perawatan & Perbaikan (Maintenance)", "Hendra Wijaya", "Kegiatan"),
    ("Servis Rolling Door / Kaca Toko", "Jasa", "Perawatan & Perbaikan (Maintenance)", "Hendra Wijaya", "Kegiatan"),
    ("Perbaikan Stop Kontak / Kelistrikan", "Jasa", "Perawatan & Perbaikan (Maintenance)", "Hendra Wijaya", "Kegiatan"),
    ("Pengecatan Tembok / Plafon", "Jasa", "Perawatan & Perbaikan (Maintenance)", "Hendra Wijaya", "Kegiatan"),
    # ── Jasa: Operasional & Transportasi ──
    ("BBM Operasional Kendaraan", "Jasa", "Operasional & Transportasi", "Agus Prasetyo", "Liter"),
    ("Ganti Oli Mesin Kendaraan", "Jasa", "Operasional & Transportasi", "Agus Prasetyo", "Unit"),
    ("Servis Berkala & Tune Up Kendaraan", "Jasa", "Operasional & Transportasi", "Agus Prasetyo", "Unit"),
    ("Tambal Ban & Perawatan Ban", "Jasa", "Operasional & Transportasi", "Agus Prasetyo", "Kegiatan"),
    ("Biaya Parkir & Tol Operasional", "Jasa", "Operasional & Transportasi", "Agus Prasetyo", "Kegiatan"),
    ("Cuci Kendaraan Operasional", "Jasa", "Operasional & Transportasi", "Agus Prasetyo", "Unit"),
    # ── Jasa: Marketing & Promosi ──
    ("Cetak Spanduk / Banner / X-Banner", "Jasa", "Marketing & Promosi", "Dian Permata", "Pcs"),
    ("Cetak Brosur / Flyer Penjualan", "Jasa", "Marketing & Promosi", "Dian Permata", "Pack"),
    ("Konsumsi Event Pameran Cabang", "Jasa", "Marketing & Promosi", "Dian Permata", "Kegiatan"),
    ("Sewa Tenda / Booth Promosi", "Jasa", "Marketing & Promosi", "Dian Permata", "Unit"),
]


def seed_master_items(apps, schema_editor):
    MasterItemBiaya = apps.get_model("django_forms_workflows", "MasterItemBiaya")
    SharedOptionList = apps.get_model("django_forms_workflows", "SharedOptionList")

    pic_by_kat = {}
    sol = SharedOptionList.objects.filter(slug="kategori-barang-pic").first()
    if sol and isinstance(sol.items, list):
        for it in sol.items:
            if isinstance(it, dict):
                k = str(it.get("value") or it.get("label") or "").strip()
                p = str(it.get("pic") or "").strip()
                if k and p:
                    pic_by_kat[k] = p

    for nama_item, tipe, kategori, default_pic, default_satuan in DEFAULT_ITEMS:
        pic = pic_by_kat.get(kategori) or default_pic
        MasterItemBiaya.objects.get_or_create(
            nama_item=nama_item,
            tipe=tipe,
            defaults={
                "kategori": kategori,
                "pic_pusat": pic,
                "default_satuan": default_satuan,
                "is_active": True,
            },
        )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("django_forms_workflows", "0109_masteritembiaya"),
    ]

    operations = [
        migrations.RunPython(seed_master_items, noop_reverse),
    ]
