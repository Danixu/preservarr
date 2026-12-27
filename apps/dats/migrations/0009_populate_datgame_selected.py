from types import SimpleNamespace

from django.db import migrations


def populate_catalogue_selection(apps, schema_editor):
    """Mark the DAT entries kept by the current catalogue filters."""
    from apps.dats.mame_source import is_mame_platform
    from apps.games.catalogue import (
        CatalogueRules,
        family_key,
        selected_entry_families,
    )
    from apps.games.regions import normalize_region_priority

    Platform = apps.get_model("platforms", "Platform")
    DatGame = apps.get_model("dats", "DatGame")
    Game = apps.get_model("games", "Game")
    GameFile = apps.get_model("library", "GameFile")
    AppSetting = apps.get_model("core", "AppSetting")

    setting = AppSetting.objects.order_by("pk").first()
    enabled = bool(
        getattr(setting, "one_game_one_rom_enabled", True)
        if setting is not None
        else True
    )
    configured_priority = (
        normalize_region_priority(
            getattr(setting, "one_game_one_rom_regions", None) or ()
        )
        if setting is not None
        else normalize_region_priority(["usa", "europe", "world", "japan"])
    )

    for platform in Platform.objects.order_by("pk").iterator():
        entries_qs = DatGame.objects.filter(dat__platform=platform)
        if not entries_qs.exists():
            continue
        if is_mame_platform(platform):
            entries_qs.filter(selected=False).update(selected=True)
            continue

        group_variants = bool(getattr(platform, "group_variants", True))
        group_versions = bool(
            getattr(platform, "group_game_versions", True)
        )
        if group_variants and enabled:
            if getattr(platform, "use_global_one_game_one_rom", True):
                priority = configured_priority
            else:
                priority = normalize_region_priority(
                    platform.one_game_one_rom_regions or ()
                )
        else:
            priority = []
        rules = CatalogueRules(
            group_variants=group_variants,
            group_versions=group_versions,
            priority=tuple(priority),
        )
        if not rules.active:
            entries_qs.filter(selected=False).update(selected=True)
            continue

        entries = []
        seen_names = set()
        for name, region, variant_group in (
            entries_qs.order_by("pk")
            .values_list("name", "region", "variant_group")
            .iterator()
        ):
            if name in seen_names:
                continue
            seen_names.add(name)
            entries.append(
                SimpleNamespace(
                    name=name or "",
                    region=region or "",
                    variant_group=variant_group or "",
                )
            )

        with_files = set(
            GameFile.objects.filter(game__platform=platform)
            .exclude(game__isnull=True)
            .values_list("game_id", flat=True)
        )
        owned_regions = {}
        for game in Game.objects.filter(
            platform=platform, pk__in=with_files
        ):
            region = (game.region or "").strip().lower()
            if not region:
                continue
            key = family_key(
                game.title or "", game.variant_group or "", rules
            )
            owned_regions.setdefault(key, set()).add(region)

        selection_owned = owned_regions
        if rules.priority and owned_regions:
            selection_owned = {
                family: {
                    region
                    for region in regions
                    if region in rules.priority
                }
                for family, regions in owned_regions.items()
            }
            selection_owned = {
                family: regions
                for family, regions in selection_owned.items()
                if regions
            }
        families = selected_entry_families(
            entries, rules, owned_regions=selection_owned
        )
        selected_names = {
            getattr(entry, "name", "") or ""
            for group in families.values()
            for entry in group
        }
        entries_qs.update(selected=False)
        names = sorted(selected_names)
        for start in range(0, len(names), 500):
            entries_qs.filter(
                name__in=names[start : start + 500]
            ).update(selected=True)


class Migration(migrations.Migration):
    dependencies = [
        ("dats", "0008_datgame_selected"),
        ("library", "0009_gamefilemember"),
    ]

    operations = [
        migrations.RunPython(
            populate_catalogue_selection, migrations.RunPython.noop
        ),
    ]
