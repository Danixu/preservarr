"""Populate the database with a small, idempotent demo library."""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.core.models import AppSetting
from apps.downloadclients.models import DownloadClient, DownloadItem
from apps.games.models import Game
from apps.history.models import HistoryEvent
from apps.indexers.models import Indexer
from apps.library.models import GameFile, LibraryScan, RootFolder
from apps.platforms.models import Platform
from apps.quality.models import QualityProfile

DEMO_PLATFORMS = [
    "nes",
    "snes",
    "genesis",
    "n64",
    "psx",
    "gba",
    "ps2",
    "nds",
]

GAMES = [
    {
        "title": "Super Mario Bros.",
        "platform": "nes",
        "region": "usa",
        "release_year": 1985,
        "developer": "Nintendo R&D4",
        "publisher": "Nintendo",
        "genre": "Platformer",
        "status": "imported",
        "file": ("Super Mario Bros. (USA).nes", 40976, "5cf548d3"),
    },
    {
        "title": "Super Mario World",
        "platform": "snes",
        "region": "usa",
        "release_year": 1990,
        "developer": "Nintendo EAD",
        "publisher": "Nintendo",
        "genre": "Platformer",
        "status": "imported",
        "description": "Mario's 16-bit debut, introducing Yoshi and the Cape Feather.",
        "file": ("Super Mario World (USA).sfc", 524288, "b19e8a10"),
    },
    {
        "title": "Chrono Trigger",
        "platform": "snes",
        "region": "usa",
        "release_year": 1995,
        "developer": "Square",
        "publisher": "Square",
        "genre": "Role-playing",
        "status": "wanted",
    },
    {
        "title": "Sonic the Hedgehog",
        "platform": "genesis",
        "region": "usa",
        "release_year": 1991,
        "developer": "Sonic Team",
        "publisher": "Sega",
        "genre": "Platformer",
        "status": "imported",
        "file": ("Sonic the Hedgehog (USA).md", 524288, "6ddb1e2a"),
    },
    {
        "title": "The Legend of Zelda: Ocarina of Time",
        "platform": "n64",
        "region": "usa",
        "release_year": 1998,
        "developer": "Nintendo EAD",
        "publisher": "Nintendo",
        "genre": "Action-adventure",
        "status": "imported",
        "file": ("Legend of Zelda, The - Ocarina of Time (USA).z64", 33554432, "ec7011b7"),
    },
    {
        "title": "Metal Gear Solid",
        "platform": "psx",
        "region": "usa",
        "release_year": 1998,
        "developer": "Konami Computer Entertainment Japan",
        "publisher": "Konami",
        "genre": "Stealth",
        "status": "imported",
        "file": ("Metal Gear Solid (USA) (Disc 1).chd", 681574400, "a4f2c901"),
    },
    {
        "title": "Final Fantasy VII",
        "platform": "psx",
        "region": "usa",
        "release_year": 1997,
        "developer": "Square",
        "publisher": "Square",
        "genre": "Role-playing",
        "status": "downloading",
    },
    {
        "title": "Pokemon Emerald",
        "platform": "gba",
        "region": "usa",
        "release_year": 2004,
        "developer": "Game Freak",
        "publisher": "Nintendo",
        "genre": "Role-playing",
        "status": "missing",
    },
    {
        "title": "Shadow of the Colossus",
        "platform": "ps2",
        "region": "usa",
        "release_year": 2005,
        "developer": "Team Ico",
        "publisher": "Sony Computer Entertainment",
        "genre": "Action-adventure",
        "status": "wanted",
    },
    {
        "title": "Mario Kart DS",
        "platform": "nds",
        "region": "usa",
        "release_year": 2005,
        "developer": "Nintendo EAD",
        "publisher": "Nintendo",
        "genre": "Racing",
        "status": "wanted",
    },
]


class Command(BaseCommand):
    help = "Create demo platforms, games, folders and sources (safe to re-run)."

    def handle(self, *args, **options):
        settings_obj = AppSetting.get_solo()
        settings_obj.instance_name = settings_obj.instance_name or "Preservarr"
        settings_obj.save()

        Platform.objects.filter(slug__in=DEMO_PLATFORMS).update(managed=True)
        platforms = {
            platform.slug: platform
            for platform in Platform.objects.filter(slug__in=DEMO_PLATFORMS)
        }

        QualityProfile.objects.update_or_create(
            name="No-Intro Standard",
            defaults={
                "description": "Clean, verified ROM sets with USA releases preferred.",
                "preferred_regions": ["usa", "world"],
                "preferred_formats": ["no-intro"],
                "preferred_revisions": ["rev1", "rev2"],
                "is_default": True,
                "upgrade_allowed": True,
                "cutoff": "no-intro",
            },
        )
        QualityProfile.objects.update_or_create(
            name="Redump Preservation",
            defaults={
                "description": "Redump-verified disc images, keeping CD audio and full dumps.",
                "preferred_regions": ["usa", "europe"],
                "preferred_formats": ["redump"],
                "preferred_revisions": [],
                "is_default": False,
                "upgrade_allowed": False,
                "cutoff": "redump",
            },
        )

        library_root = Path(settings.DATA_DIR) / "library"
        library_root.mkdir(parents=True, exist_ok=True)
        for platform in platforms.values():
            root = RootFolder.objects.filter(platform=platform).first()
            if root:
                platform_path = Path(root.path)
            else:
                platform_path = library_root / platform.folder_name
                RootFolder.objects.create(
                    path=str(platform_path), platform=platform, accessible=True
                )
            platform_path.mkdir(parents=True, exist_ok=True)

        now = timezone.now()
        for data in GAMES:
            data = dict(data)
            platform = platforms[data.pop("platform")]
            file_data = data.pop("file", None)
            game, _ = Game.objects.update_or_create(
                platform=platform,
                title=data.pop("title"),
                defaults={**data, "platform": platform},
            )
            if file_data:
                file_name, size_bytes, crc32 = file_data
                root = RootFolder.objects.get(platform=platform)
                GameFile.objects.update_or_create(
                    root=root,
                    relative_path=file_name,
                    defaults={
                        "game": game,
                        "file_name": file_name,
                        "extension": Path(file_name).suffix.lower(),
                        "size_bytes": size_bytes,
                        "crc32": crc32,
                        "is_primary": True,
                    },
                )

        qbittorrent, _ = DownloadClient.objects.update_or_create(
            name="qBittorrent",
            defaults={
                "protocol": "torrent",
                "implementation": "qbittorrent",
                "host": "localhost",
                "port": 8080,
                "category": "preservarr",
                "enabled": True,
                "priority": 1,
            },
        )
        DownloadClient.objects.update_or_create(
            name="SABnzbd",
            defaults={
                "protocol": "usenet",
                "implementation": "sabnzbd",
                "host": "localhost",
                "port": 8080,
                "category": "preservarr",
                "enabled": False,
                "priority": 2,
            },
        )

        Indexer.objects.update_or_create(
            name="Myrient",
            defaults={
                "protocol": "direct",
                "implementation": "html",
                "base_url": "https://myrient.erista.me/",
                "enabled": True,
                "priority": 1,
                "categories": [],
            },
        )
        Indexer.objects.update_or_create(
            name="Internet Archive",
            defaults={
                "protocol": "direct",
                "implementation": "html",
                "base_url": "https://archive.org/",
                "enabled": False,
                "priority": 2,
                "categories": [],
            },
        )

        ff7 = Game.objects.filter(title="Final Fantasy VII").first()
        if ff7:
            DownloadItem.objects.update_or_create(
                client=qbittorrent,
                title="Final Fantasy VII (USA) (Disc 1-3)",
                defaults={
                    "game": ff7,
                    "status": DownloadItem.Status.DOWNLOADING,
                    "progress": 42,
                    "size_bytes": 2044723200,
                    "external_id": "demo-ff7",
                },
            )

        if not LibraryScan.objects.exists():
            root = RootFolder.objects.filter(platform=platforms["snes"]).first()
            if root:
                LibraryScan.objects.create(
                    root=root,
                    status=LibraryScan.Status.COMPLETED,
                    files_found=2,
                    files_imported=1,
                    message="Indexed 2 files (1 new).",
                    finished_at=now,
                )

        if not HistoryEvent.objects.exists():
            for title in ("Super Mario World", "Sonic the Hedgehog", "Metal Gear Solid"):
                game = Game.objects.filter(title=title).first()
                if game:
                    HistoryEvent.objects.create(
                        event_type=HistoryEvent.EventType.IMPORTED,
                        game=game,
                        source="library",
                        message=f'Imported "{game.title}" into the library.',
                    )
            HistoryEvent.objects.create(
                event_type=HistoryEvent.EventType.GRABBED,
                game=ff7,
                source="qBittorrent",
                message="Grabbed Final Fantasy VII (USA) (Disc 1-3).",
            )

        self.stdout.write(self.style.SUCCESS("Demo data ready."))
        self.stdout.write(
            f"  {Platform.objects.filter(managed=True).count()} managed platforms "
            f"({Platform.objects.count()} in the RomM catalog)"
        )
        self.stdout.write(f"  {Game.objects.count()} games")
        self.stdout.write(f"  {GameFile.objects.count()} files")
        self.stdout.write(f"  {RootFolder.objects.count()} root folders")
        self.stdout.write("Use the bootstrap admin created by migrations (see README).")
