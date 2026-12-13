# Preservarr ToDo

Actionable backlog for the project. Completed items should be removed or moved
to the changelog.

## Medium priority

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

- Test suite: 608 tests passing.
- No pending database migrations.
- No unresolved `TODO` or `FIXME` markers in the application code.
