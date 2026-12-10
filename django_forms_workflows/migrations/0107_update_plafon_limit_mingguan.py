from django.db import migrations


def update_plafon_limit_mingguan(apps, schema_editor):
    SharedOptionList = apps.get_model("django_forms_workflows", "SharedOptionList")
    sol = SharedOptionList.objects.filter(slug="plafon-limit-cabang").first()
    if not sol:
        SharedOptionList.objects.create(
            slug="plafon-limit-cabang",
            name="Master Plafon Limit Anggaran Cabang",
            items=[
                {"value": "DEFAULT", "label": "DEFAULT", "limit_anggaran": 1000000, "periode": "mingguan"},
            ],
            is_active=True,
        )
        return

    items = list(sol.items) if isinstance(sol.items, list) else []
    new_items = []
    has_default = False
    for it in items:
        if isinstance(it, dict):
            val = str(it.get("value") or it.get("label") or "").strip()
            if val.upper() == "DEFAULT":
                has_default = True
            new_items.append(
                {
                    "value": val,
                    "label": str(it.get("label") or val),
                    "limit_anggaran": 1000000,
                    "periode": "mingguan",
                }
            )
    if not has_default:
        new_items.insert(
            0,
            {"value": "DEFAULT", "label": "DEFAULT", "limit_anggaran": 1000000, "periode": "mingguan"},
        )
    sol.items = new_items
    sol.save(update_fields=["items"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("django_forms_workflows", "0106_add_bahan_baku_kategori"),
    ]

    operations = [
        migrations.RunPython(update_plafon_limit_mingguan, noop_reverse),
    ]
