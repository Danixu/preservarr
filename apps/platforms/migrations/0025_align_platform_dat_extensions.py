from django.db import migrations

EXTENSION_ADDITIONS = {
    "fds": [".qd"],
    "c64": [".nib", ".g64", ".bin"],
    "supergrafx": [".sgx"],
    "pocket-challenge-v2": [".pc2"],
    "game-dot-com": [".tgc"],
    "sufami-turbo": [".st"],
    "wii": [".wad"],
    "lynx": [".lyx", ".bll"],
    "jaguar": [".abs", ".cof"],
    "zxs": [
        ".scl",
        ".trd",
        ".mgt",
        ".d80",
        ".d40",
        ".opd",
        ".szx",
        ".rom",
        ".img",
        ".csw",
        ".fdi",
        ".slt",
        ".sp",
        ".spg",
        ".mdr",
        ".ipf",
        ".dck",
        ".udi",
    ],
    "appleii": [
        ".2mg",
        ".a2r",
        ".aif",
        ".bin",
        ".d13",
        ".edd",
        ".fdi",
        ".shk",
        ".wav",
    ],
    "acpc": [
        ".cpr",
        ".bin",
        ".rom",
        ".wav",
        ".raw",
        ".tzx",
        ".hxcstream",
    ],
    "thomson-mo5": [".m5", ".m7", ".k5", ".sap", ".qd", ".sd", ".wav"],
    "thomson-to": [".m5", ".m7", ".k5", ".sap", ".qd", ".sd", ".wav"],
    "pc-8800-series": [".hfe", ".scp", ".t88", ".cas", ".wav"],
    "enterprise": [".dtf", ".bas"],
    "vic-20": [".a0", ".20", ".40", ".60", ".bin"],
    "dc": [".bin"],
    "gamegear": [".sms"],
    "snes": [".bin"],
    "sfam": [".bin"],
    "n64": [".bin", ".cmd"],
    "nds": [".bcn", ".bin", ".ids"],
    "sg1000": [".sf"],
    "sc3000": [".sf"],
    "atari800": [".atx", ".raw"],
    "atari-xegs": [".atx", ".raw"],
    "atari8bit": [".bin", ".atx", ".raw"],
    "palm-os": [".bin", ".cfl", ".dat", ".bmp", ".scc", ".tga", ".trt"],
    "x1": [".wav"],
    "epoch-super-cassette-vision": [".1"],
}

EXTENSION_REPLACEMENTS = {
    # Sega Pico only uses cartridge dumps, never optical disc images.
    "sega-pico": [".md", ".bin", ".gen", ".pco"],
}


def align_platform_extensions(apps, schema_editor):
    Platform = apps.get_model("platforms", "Platform")

    for slug, additions in EXTENSION_ADDITIONS.items():
        for platform in Platform.objects.filter(slug=slug):
            extensions = [
                value.strip()
                for value in (platform.extensions or "").split(",")
                if value.strip()
            ]
            present = {value.lower() for value in extensions}
            changed = False
            for extension in additions:
                if extension.lower() not in present:
                    extensions.append(extension)
                    present.add(extension.lower())
                    changed = True
            if changed:
                platform.extensions = ",".join(extensions)
                platform.save(update_fields=["extensions"])

    for slug, replacements in EXTENSION_REPLACEMENTS.items():
        for platform in Platform.objects.filter(slug=slug):
            extensions = ",".join(replacements)
            if platform.extensions != extensions:
                platform.extensions = extensions
                platform.save(update_fields=["extensions"])


class Migration(migrations.Migration):
    dependencies = [
        ("platforms", "0024_append_playstation_container_extensions"),
    ]

    operations = [
        migrations.RunPython(
            align_platform_extensions, migrations.RunPython.noop
        ),
    ]
