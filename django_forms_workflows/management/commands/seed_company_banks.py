"""Idempotent seeder for CompanyBankAccount master data."""

from django.core.management.base import BaseCommand

from django_forms_workflows.company_profiles import (
    COMPANY_PROFILES,
    invalidate_company_bank_cache,
)
from django_forms_workflows.models import CompanyBankAccount


class Command(BaseCommand):
    help = "Seed master rekening bank perusahaan (idempoten) dari COMPANY_PROFILES."

    def handle(self, *args, **options):
        created_count = 0
        updated_count = 0
        unchanged_count = 0

        for company_name, prof in COMPANY_PROFILES.items():
            code = str(prof["short_code"]).strip().upper()
            defaults = {
                "company_name": str(company_name).strip().upper(),
                "bank_name": prof["bank_name"],
                "bank_account_no": prof["bank_account_no"],
                "bank_account_name": prof["bank_account_name"],
                "is_default": code == "RAS",
                "is_active": True,
            }

            obj, created = CompanyBankAccount.objects.get_or_create(
                code=code,
                defaults=defaults,
            )
            if created:
                created_count += 1
                self.stdout.write(
                    self.style.SUCCESS(
                        f"  + Created [{obj.code}] {obj.company_name} — {obj.bank_name} {obj.bank_account_no}"
                    )
                )
            else:
                changed = False
                for field, value in defaults.items():
                    if getattr(obj, field) != value:
                        setattr(obj, field, value)
                        changed = True
                if changed:
                    obj.save()
                    updated_count += 1
                    self.stdout.write(
                        self.style.WARNING(
                            f"  ~ Updated [{obj.code}] {obj.company_name} — {obj.bank_name} {obj.bank_account_no}"
                        )
                    )
                else:
                    unchanged_count += 1
                    self.stdout.write(
                        f"  = Unchanged [{obj.code}] {obj.company_name} — {obj.bank_name} {obj.bank_account_no}"
                    )

        invalidate_company_bank_cache()
        self.stdout.write(
            self.style.SUCCESS(
                f"Done: created={created_count}, updated={updated_count}, unchanged={unchanged_count}, "
                f"total={CompanyBankAccount.objects.count()}."
            )
        )
