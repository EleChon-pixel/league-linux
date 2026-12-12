# Contributing to League Linux

Start from current `main` and use a topic branch. Keep launcher changes here
and runtime changes in the separately pinned project. Explain the observed
behavior, expected outcome and how you checked the change. Add an offline
regression test for a fix.

## Local checks

Run these commands from the repository root with Python 3.10 or later.

```sh
python3 -m compileall -q league_linux.py audit_storage.py scripts tests
for script in scripts/*.sh; do bash -n "$script" || exit 1; done
python3 -m unittest discover -s tests -v
git diff --check
```

The unit tests use temporary directories, fake backends and synthetic inputs.
The optional `python3 scripts/service-smoke.py` check needs a systemd user
manager. It creates and removes a temporary unit. The GTK check
`python3 scripts/gui-smoke.py` opens the manager and writes a local screenshot
under `verification/`. Inspect all proposed files before publishing. See
[the security guide](SECURITY.md) for private reports and data exclusions.

## Maintainer releases

Update `VERSION` in `league_linux.py` and [the changelog](CHANGELOG.md) together.
After merging and checking main, push a matching annotated tag such as `v0.2.0`.
The release job runs after all Python checks pass. It verifies the tag against
the launcher version and publishes a tracked source archive and SHA-256 checksum.
The archive excludes the external runtime and game data.
