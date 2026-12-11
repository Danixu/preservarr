"""ROM format helpers.

Platforms list their native extensions in the RomM catalogue.  Compressed
containers are useful across systems, while disc-image formats only make sense
for platforms that already work with optical media.  This module derives the
extra extensions the scanner should accept without storing them in the
``Platform.extensions`` field, so users can still edit the native list.
"""

from __future__ import annotations

from django.utils.translation import gettext_lazy as _

ARCHIVE_EXTENSIONS = (".zip", ".7z")

# Extensions that mean the platform uses optical disc images.  Cartridge
# formats such as .bin are intentionally excluded: many consoles use .bin for
# raw ROM dumps and they do not support CHD.
DISC_EXTENSIONS = {
    ".iso",
    ".cue",
    ".gdi",
    ".cdi",
    ".chd",
    ".cso",
    ".pbp",
    ".nrg",
    ".mdf",
    ".mds",
}

# .zso is a compressed ISO image and only makes sense where ISO is supported.
ISO_EXTENSIONS = {".iso"}

IMPORT_FORMAT_CHOICES = [
    ("zip", "ZIP"),
    ("7z", "7z"),
    ("cso", "CSO"),
    ("zso", "ZSO"),
    ("chd", "CHD"),
]
DISC_IMPORT_FORMAT_CHOICES = [
    ("", _("Same as ROM format")),
    *IMPORT_FORMAT_CHOICES,
]
# Codecs accepted by chdman -c. Up to four can be chained; the CD variants
# (cdzl, cdzs, cdlz, cdfl) only work with CUE/CD sources (createcd).
CHD_CODEC_CHOICES = [
    ("zlib", "Zlib"),
    ("zstd", "Zstd"),
    ("lzma", "LZMA"),
    ("huff", _("Huffman")),
    ("flac", "FLAC"),
    ("cdzl", "CD Zlib (cdzl)"),
    ("cdzs", "CD Zstd (cdzs)"),
    ("cdlz", "CD LZMA (cdlz)"),
    ("cdfl", "CD FLAC (cdfl)"),
]
CHD_CODEC_VALUES = {value for value, _label in CHD_CODEC_CHOICES}
MAX_CHD_CODECS = 4
DEFAULT_IMPORT_FORMAT = "zip"
DEFAULT_DISC_IMPORT_FORMAT = ""
DEFAULT_CHD_COMPRESSION = "auto"
IMPORT_EXTENSIONS = {
    "zip": ".zip",
    "7z": ".7z",
    "cso": ".cso",
    "zso": ".zso",
    "chd": ".chd",
}


def available_import_formats(extensions) -> list[str]:
    """Formats that make sense for the platform's native extensions."""
    native = set(normalize_extensions(extensions))
    formats = ["zip", "7z"]
    if native & (DISC_EXTENSIONS | ISO_EXTENSIONS):
        formats.append("chd")
    if native & ISO_EXTENSIONS:
        formats.extend(["cso", "zso"])
    return formats


def available_disc_import_formats(extensions) -> list[str]:
    """Formats offered for optical disc images on this platform."""
    native = set(normalize_extensions(extensions))
    formats = [
        "",
        "zip",
        "7z",
    ]
    if native & DISC_EXTENSIONS:
        formats.append("chd")
    if native & ISO_EXTENSIONS:
        formats.extend(["cso", "zso"])
    return formats


def is_disc_image(extension: str) -> bool:
    """Whether an extension is an optical disc image source."""
    value = str(extension or "").lower()
    if value and not value.startswith("."):
        value = f".{value}"
    return value in DISC_EXTENSIONS


def import_extension(value: str) -> str:
    return IMPORT_EXTENSIONS.get(value, ".zip")


def normalize_extensions(values) -> list[str]:
    """Return a clean, lowercase, extension-only list."""
    if isinstance(values, str):
        values = values.split(",")
    cleaned: list[str] = []
    for value in values or []:
        extension = str(value).strip().lower()
        if not extension:
            continue
        if not extension.startswith("."):
            extension = f".{extension}"
        if extension not in cleaned:
            cleaned.append(extension)
    return cleaned


def compressed_extensions(extensions) -> list[str]:
    """Extra compressed formats accepted for the given native extensions."""
    native = set(normalize_extensions(extensions))
    if not native:
        return []

    additions = list(ARCHIVE_EXTENSIONS)
    if native & DISC_EXTENSIONS:
        additions.append(".chd")
    if native & ISO_EXTENSIONS:
        additions.extend([".cso", ".zso"])

    return [extension for extension in additions if extension not in native]


def supported_extensions(extensions) -> list[str]:
    """Native extensions plus the compressed formats they can contain."""
    native = normalize_extensions(extensions)
    if not native:
        return []
    return native + compressed_extensions(native)
