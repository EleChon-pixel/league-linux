# Local status — 2026-11-14

Project: `~/Development/repos/league-linux` on the development machine.

This is the local launcher for the macOS League client through Darling.
The runtime source is pinned by `upstream.lock.json` to the
`league-linux-integration` branch of https://github.com/EleChon-pixel/darling-lol.

## Current state

- The Riot Client installs, logs in and starts League; full games have been played.
- The prefix presents a 2018 Mac mini (`Macmini8,1`); see "Machine identity" in the
  README.
- Closing the client window quits the session; `league-linux quit` or the *Quit
  League* entry stops it at once. A stop while the client is still starting now
  also ends cleanly.
- The guest's IOKit registry is a recording of a real Macmini8,1 (about 610 entries
  instead of 12). Checked on 2026-11-13 with a Practice Tool game: login, Vanguard
  registration, Metal on the Intel GPU at about 119 fps, normal quit.
- `system_profiler` lists only the Intel GPU. The game copies that output into its
  own log (`Logs/GameLogs/*/*_r3dlog.txt`), which is a good place to see what the
  game believes about the machine.
- A VPN on the host stalls the client at its splash screen, or makes it report "no
  internet found"; turn it off to play.
- The League client logs `TERMINATED_IN_ERROR` when a game is quit normally; the
  game's own log shows whether it was a crash.

Known problems:

- Chromium's Metal backend does not initialise (the Metal layer lacks
  `air.unpack.unorm4x8.srgb.v4f32`); it falls back and renders correctly.
- The window watcher's guard against quitting during a match load has not been
  checked in a matchmade game (a Practice Tool game loaded and ran without the
  session ending).
- Metal gives the client and the game a 4096 MB working set (`system_profiler`
  shows the mini's 1536 MB; with Metal at 1536 MB the League client's lobby froze), and
  the game logs "Metal Device timed out giving us a Drawable" once or twice while
  loading.

Remaining differences from a real Mac are listed under "What a guest can still
tell" in the README.

The sections below are the setup log from the first days and are kept as written.

## 2026-11-06: integration branch and signing

- Installed `rcodesign` 0.29.0 (official release, checksum verified) in
  `~/.local/bin`; `dc-codesign` now builds inside the Nix environment.
- Committed the two local upstream branches (`fix/sip-mutation-gaps`,
  `improve/qualification-and-client-fixes`) and merged them into
  `league-linux-integration`, checked out in `upstream/darling-lol` and pushed to
  the EleChon-pixel/darling-lol fork.
- Fixes made during the rebuild: preflight accepts giflib by header and library
  (nixpkgs ships no `libgif.pc`), the flake adds `openssl.dev`, and
  `install-runtime.sh` passes OpenSSL paths to Nix's wrapped clang.
- Cleared the remaining warnings: the flake now builds with LLVM 22 (the version
  Iridium/Indium are tested with; headers and libLLVM-22 match) and ships
  `xdpyinfo` and `xdg-user-dirs`; `build.sh` passes `LLVM_DIR` from the active
  `llvm-config` so a cached LLVM 21 path cannot break configuration.
  Preflight: 13 checks passed, no warnings. Upstream tests: 545 passed, 1 skipped.
- `python3 league_linux.py prepare` passed. The installer signed 1,307 runtime
  files (SDK and prefix overlays, 0 failures) and synced the trust store.
  Evidence: `verification/prepare-integration.log`.
- `python3 scripts/runtime-smoke.py` passed (Darwin/x86_64).
  [Saved output](examples/runtime-smoke-integration.log).
- Removed the unused `~/.darling` experiment prefix and the obsolete pre-signing
  backups.

## Next steps as of 2026-11-06 (since done)

Next is the interactive client install, run from a terminal:
`python3 league_linux.py install-client`. Riot shows its own login; no account
automation is provided. Gameplay and online sessions remain untested.

## Earlier notes (2026-11-05)

### Recovery and verification

- Recovered the earlier session and existing build files. Its last log stopped
  at 15% without a recorded compiler failure.
- Resumed with `python3 league_linux.py prepare`; the existing Nix package and
  compilation outputs are reused. The build uses two jobs.
- All 12 manager unit tests passed, including an actual child-process directory
  creation check under an inherited `0002` umask.
- The live user-service smoke check passed with a fake backend: start, display
  environment delivery, clean stop, and preservation of an unrelated process.
  [Saved output](examples/service-smoke.log).
- Added `scripts/runtime-smoke.py` to check real Darwin/x86_64 command output
  and use upstream's namespace-local shutdown. Syntax validation passed; its
  operation lock correctly refuses to overlap the running build.

### Startup correction

The base runtime compiled and installed completely. Its first startup failed
because `System/Library/LaunchDaemons` was group-writable (`0775`). The loader's
permission check refuses that mode, so it never loaded shellspawn. Correcting
the directory to `0755` in both the installed base and its existing prefix copy
allowed the macOS `/usr/bin/true` command to execute. The installer then built
and installed the guest root certificate store.

The wrapper now uses a child-process `022` umask for runtime builds, so fresh
installation directories do not inherit this desktop's group-writable default.
The parent's umask is preserved. This does not automatically repair old prefixes.

### Runtime result

The additional runtime libraries installed and upstream readiness validation
passed. `python3 scripts/runtime-smoke.py` passed with actual guest output
`LEAGUE_LINUX_GUEST=Darwin` and `LEAGUE_LINUX_ARCH=x86_64`; namespace-local
shutdown returned zero. Evidence: `verification/runtime-smoke.log`.
Installation output is in `verification/runtime-install-retry.log`. The completed
base build is in `verification/build-resume.log`; prior output remains in
`verification/build-runtime.log`.
No Riot client is installed in the dedicated prefix, and no gameplay or online
session acceptance has been tested.

The installer reported a missing `tools/dc-codesign/dc-codesign` executable.
Its signing script also requires `rcodesign` from apple-codesign. Runtime
readiness does not check these dependencies, so its passed gate does not prove
that hardened client images will load. Resolve signing dependencies before
treating client installation as ready. The runtime probe needs neither tool.

Nonfatal bootstrap diagnostics also report missing `xdg-user-dir`. Preflight
warns about LLVM 21 (upstream tests overlays with 22/23) and missing `xdpyinfo`.
Hardware graphics presentation has not yet been verified.

### Next steps as of 2026-11-05 (since done)

No build or diagnostic session is intentionally left running. Rebuild with
`python3 league_linux.py prepare` if necessary, then rerun
`python3 scripts/runtime-smoke.py`. The signing dependencies above remain the
next setup task; the upstream checkout was confirmed equal to remote HEAD at
the revision listed above during this session.

Client installation is a later interactive step: `league-linux install-client`.
