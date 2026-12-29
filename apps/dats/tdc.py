"""Helpers for the Total DOS Collection (TDC) DAT.

TDC packages carry descriptive tags in brackets, for example
``Game (1990)(Publisher) [Action].zip``.  Many entries are not games at all:
cracks, trainers, manuals, documentation, utilities, applications, codes,
maps, guides and similar extras.  The per-platform noise filter uses these
helpers during catalogue ingestion so excluded entries never reach scans,
matching, downloads or playlists.
"""

from __future__ import annotations

import re

TDC_NOISE_FILTER_SIGNATURE = "tdc:noise"

_TAG_RE = re.compile(r"\[([^\]]*)\]")

# Match a single tag token (combined tags such as ``[Utility, Disk]`` are
# split on commas first).  Words such as ``Strategy`` or ``Educational`` are
# real genres and must not match; only specific non-game tags do.
_NOISE_TAG_RE = re.compile(
    r"\b(?:"
    r"crack\w*|trainer\w*|manual\w*|documentation\w*|docs?|application\w*|"
    r"utilit\w*|utilty|cheat\w*|codes?|walkthrough\w*|walkthru\w*|"
    r"hints?\w*|solution\w*|solve|strategy guide|user guide|clue ?book|"
    r"reference\w*|faq\w*|addendum\w*|spell lists?|dosbox patch|source|"
    r"driver\w*|editor\w*|maps?|poster\w*|feelies|codewheel|"
    r"read[_\s-]?first|readme|read me|soundtrack\w*|music|video\w*|"
    r"covers?|scans?|patch\w*|addon\w*"
    r")\b"
)


def is_tdc_noise_name(name: str) -> bool:
    """Whether a TDC package name carries a non-game noise tag."""
    for match in _TAG_RE.finditer(name or ""):
        for token in match.group(1).split(","):
            normalized = " ".join(token.strip().casefold().split())
            if normalized and _NOISE_TAG_RE.search(normalized):
                return True
    return False


def filter_tdc_entries(entries, *, enabled: bool = True):
    """Return TDC entries with non-game packages removed when enabled."""
    if not enabled:
        return entries
    return [entry for entry in entries if not is_tdc_noise_name(entry.name)]


def dat_filter_signature(source, platform) -> str:
    """Signature of the entry filter applied when storing a DAT."""
    if getattr(source, "source", "") != "tdc":
        return ""
    if getattr(platform, "dos_tdc_filter_noise", True):
        return TDC_NOISE_FILTER_SIGNATURE
    return "tdc"
