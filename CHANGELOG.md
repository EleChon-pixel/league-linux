# Changelog

## 0.2.0 (unreleased)

- Audit logs retain origins and selected platform metadata. Added certificate
  cleanup checks, per-service settings, storage controls and concurrency guards.
- Unexpected session exit code 1 now surfaces as a failure. Reinstall the
  user integration with `python3 league_linux.py install` after updating.
- Added graphics discovery, configuration validation and expanded setup checks.
- Added live build output, `--version`, `uninstall` and one-step package rollback.
- Added offline regression tests and tag-based source releases.

## Earlier launcher

- Added desktop entries, a systemd user service and a pinned Darling runtime.
- Protected active games from restarts when window checks fail and corrected
  fork selection when fetching the runtime.
