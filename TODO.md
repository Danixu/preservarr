# Preservarr ToDo

Actionable backlog for the project. Completed items should be removed or moved
to the changelog.

## High priority

### Backups and restore

- [ ] Scheduled backups of the database, configuration, covers, DATs and clone
  lists.
- [ ] Restore flow from the web interface with validation before replacing the
  live data.
- [ ] Support both SQLite and PostgreSQL backup formats.
- [ ] Show backup status, last successful backup and storage usage.

### Health alerts

- [ ] Alert when disk free space falls below a configurable threshold.
- [ ] Alert when background jobs fail repeatedly.
- [ ] Alert when a managed platform DAT is stale beyond a configured age.
- [ ] Alert when a download client, metadata provider or indexer is unreachable.
- [ ] Alert on database lock/slow-query conditions.
- [ ] Let each webhook choose which alert types it receives.

### Historical metrics

- [ ] Record daily snapshots of library size, file count and games by status.
- [ ] Track completed/failed downloads over time.
- [ ] Track average and maximum duration of scans and background jobs.
- [ ] Show growth by platform.
- [ ] Expose a Prometheus-compatible endpoint for Grafana.

### Library integrity

- [ ] Schedule full CRC verification against the current DAT.
- [ ] Detect corrupted, duplicated, misnamed and unexpected files.
- [ ] Report games with multiple or missing expected files.
- [ ] Offer repair actions and optional quarantine instead of immediate delete.
- [ ] Add an integrity report page with problem counts and history.

## Medium priority

### Multiple DATs per platform

- [ ] Allow more than one DAT source per platform.
- [ ] Cover digital, PSN, DLC, title-update and UMD music/video catalogues.
- [ ] Merge or present supplemental DAT entries without breaking the primary
  catalogue.
- [ ] Add mappings for Xbox 360, Wii U, 3DS and PSP variants when a platform
  can use more than one catalogue.

### Import workflow

- [ ] Watch folder that imports automatically when files appear.
- [ ] Configurable renaming rules.
- [ ] Platform and format priority rules.
- [ ] CRC-based duplicate detection before import.
- [ ] Preview report before committing an import.

### Security

- [ ] Passkeys/WebAuthn.
- [ ] OIDC/SSO authentication.
- [ ] Configurable password policy.
- [ ] Rate limiting for login and 2FA verification.
- [ ] Option to require 2FA for administrators.
- [ ] Session names/devices and last seen IP.

## Low priority

### API

- [ ] OpenAPI/Swagger documentation.
- [ ] More advanced filters and search parameters.
- [ ] Event webhooks for API actions.
- [ ] Endpoints to trigger imports and scans.

### User experience

- [ ] Saved views and filters.
- [ ] More bulk actions by platform.
- [ ] Search by CRC/hash.
- [ ] Per-user notification preferences.
- [ ] More filters in history and metrics.

### Integrations

- [ ] Export metadata for EmulationStation/RetroArch.
- [ ] Additional torrent clients.
- [ ] Email notifications in addition to webhooks.

## Technical status

- Test suite: 532 tests passing.
- No pending database migrations.
- No unresolved `TODO` or `FIXME` markers in the application code.
