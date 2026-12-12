# RomM platform catalogue

`romm_platforms.json` contains every platform listed as supported by RomM,
together with its official folder name (the `slug` field).

- Source: <https://docs.romm.app/4.8.1/Platforms-and-Players/Supported-Platforms/>
- Extracted: 2026-12-08
- Entries: 454

The catalogue is loaded by `apps.platforms.catalog.sync_catalog()`, which runs
after every `migrate`. Add new entries here and they will be created as
available (unmanaged) platforms on the next migration.

Platform icons live in `static/platforms/icons/`; see the attribution file in
that directory. The complete RomM SVG/PNG set is included, ICO files were
converted to PNG, and platforms without an official asset use a generated SVG
with their initials and name.
