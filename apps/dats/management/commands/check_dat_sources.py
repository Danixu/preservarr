from django.core.management.base import BaseCommand

from apps.dats.coverage import get_unmapped_dat_files


class Command(BaseCommand):
    help = "Check Libretro for DAT files that are not mapped to a platform."

    def handle(self, *args, **options):
        try:
            unmapped = get_unmapped_dat_files(refresh=True)
        except Exception as exc:  # noqa: BLE001 - report the failure
            self.stderr.write(self.style.ERROR(f"Could not check Libretro: {exc}"))
            return
        if not unmapped:
            self.stdout.write(
                self.style.SUCCESS("Every available Libretro DAT is mapped.")
            )
            return
        self.stdout.write(
            f"{len(unmapped)} unmapped Libretro DAT(s):"
        )
        for item in unmapped:
            self.stdout.write(f"  {item['path']}")
