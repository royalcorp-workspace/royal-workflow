from django.db import migrations


def add_bahan_baku(apps, schema_editor):
    SharedOptionList = apps.get_model("django_forms_workflows", "SharedOptionList")
    FormField = apps.get_model("django_forms_workflows", "FormField")

    new_item = {"value": "Bahan Baku", "label": "Bahan Baku", "pic": "Budi Santoso"}

    sol = SharedOptionList.objects.filter(slug="kategori-barang-pic").first()
    if sol:
        items = list(sol.items) if isinstance(sol.items, list) else []
        exists = any(
            (isinstance(it, dict) and (it.get("value") == "Bahan Baku" or it.get("label") == "Bahan Baku"))
            or (isinstance(it, str) and it.strip() == "Bahan Baku")
            for it in items
        )
        if not exists:
            items.append(new_item)
            sol.items = items
            sol.save(update_fields=["items"])

    for ff in FormField.objects.filter(
        form_definition__slug="pengajuan-biaya",
        field_name="kategori_barang",
    ):
        choices = list(ff.choices) if isinstance(ff.choices, list) else []
        exists = any(
            (isinstance(c, dict) and (c.get("value") == "Bahan Baku" or c.get("label") == "Bahan Baku"))
            or (isinstance(c, str) and c.strip() == "Bahan Baku")
            for c in choices
        )
        if not exists:
            choices.append(new_item)
            ff.choices = choices
            ff.save(update_fields=["choices"])


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("django_forms_workflows", "0105_workflowstage_allow_push_notification"),
    ]

    operations = [
        migrations.RunPython(add_bahan_baku, noop_reverse),
    ]
