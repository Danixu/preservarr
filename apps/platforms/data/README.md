# RomM platform catalogue

`romm_platforms.json` contains every platform listed as supported by RomM,
together with its official folder name (the `slug` field).

- Source: <https://docs.romm.app/4.8.1/Platforms-and-Players/Supported-Platforms/>
- Extracted: 2026-12-08
- Entries: 339

The catalogue is loaded by `apps.platforms.catalog.sync_catalog()`, which runs
after every `migrate`. Add new entries here and they will be created as
available (unmanaged) platforms on the next migration.

Platform icons live in `static/platforms/icons/`; see the attribution file in
that directory. The RomM SVG/PNG set is complemented with platform artwork and
hardware images from Wikipedia/Wikimedia Commons, RetroArch Assets and HVR88
Monochrome Gaming Logos so every predefined platform has a real image instead
of a generated placeholder.
