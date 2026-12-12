# League Linux

A local desktop window, command-line launcher and manually started user service
for the macOS League of Legends client through Darling. The runtime comes from
[darling-lol](https://github.com/lucannez64/darling-lol), pinned in
`upstream.lock.json` to the `league-linux-integration` branch of
[a fork](https://github.com/EleChon-pixel/darling-lol/tree/league-linux-integration)
that adds build and signing fixes on top of upstream. This project manages that
runtime; it does not implement a new macOS compatibility layer.

**Experimental:** upstream reports suspensions for unsupported third-party tools.
A successful build or a running launcher does not demonstrate that Riot will
accept an online game session. No anti-cheat patches or login automation are
implemented. The runtime does present one consistent Mac identity to the client
(see [Machine identity](#machine-identity), including what it cannot hide).
Upstream's own runtime includes platform compatibility code; it has not been
comprehensively security-audited.
Not affiliated with or endorsed by Riot Games; see the [disclaimer](#disclaimer).

[Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## Local launcher

Requires Python 3.10+, GTK 4 Python bindings for the window, and a systemd user
session. On Pop!_OS, the existing system Python supplies GTK.

```sh
python3 league_linux.py install
~/.local/bin/league-linux gui
```

After updating the checkout, rerun `python3 league_linux.py install` with the
session stopped to refresh the service and desktop files. Check the launcher
version with `league-linux --version`.

The application menu has three entries: **League of Legends** starts the session
in one click, or brings the Riot Client back to the front if it is already
running. Closing the Riot Client's window quits the session after about half a
minute (on macOS the client would wait in the menu bar, which Darling lacks; a
running game keeps the session up). **Quit League** stops everything at once.
Right-click the play entry for *Stop session* or the manager. **League
Linux** opens the manager window. Without a terminal, the play entry reports
start-up problems as desktop notifications. Installation does not start a
game or enable a service at login. Keep this checkout at its current path, since
the entry and service reference it.

The [integration templates](integration/) supply the shell launcher, user
service and desktop entries. Run the installer to fill in paths for your account.

![League Linux manager before runtime installation](docs/examples/launcher.png)

Window detection uses `xdotool` on X11 or Xwayland. Install `xwininfo` to
distinguish hidden windows and `pgrep` to detect a game while it loads.
If Play cannot focus the client, it only restarts an older session when it
can confirm that no mapped window or game process remains. Use **Quit League**
to stop the session manually if these checks are unavailable.

## Build the compatibility runtime

The rootless build needs modern Nix (>=2.24), `uidmap` helpers, Bubblewrap,
subordinate UID/GID allocations, and unprivileged user namespaces. Runtime
libraries and compilers are supplied by the pinned Nix package rather than
installed into `/usr/local`. Initial build and game installation can consume
60 GiB or more. Builds default to two jobs to limit RAM use on this laptop.

Install Nix using its [official instructions](https://nixos.org/download/).
The reviewed bootstrap downloads can be found under `.cache/` when prepared
by the developer; they are not executed by installing this launcher.
The Ubuntu `nix-bin` 2.18 package is too old for this integration.
On Pop!_OS/Ubuntu the mapping helpers are provided by `sudo apt-get install uidmap`.
The doctor lists build prerequisites, desktop tools, the systemd user unit and
optional diagnostics without starting Darling or Riot. Missing optional tools do
not block a build. On a new machine the client and runtime are expected to be
missing until installed.

```sh
python3 league_linux.py doctor
sh scripts/fetch-upstream.sh
python3 league_linux.py prepare
```

`prepare` verifies the upstream commit and clean checkout, builds the locked Nix
environment, then compiles and validates Darling using upstream's `--update`
entry point. It does not launch the Riot installer, client, game or a login UI.
It downloads dependencies and invokes the pinned upstream build scripts.
Completed Nix downloads and compilation files are reused on a retry. Upstream
stages its initial source fetch in a temporary checkout, so a failed first fetch
may need to download those sources again. Re-run after fixing the reported error.
Do not run the launcher or build as root.

The manager's **Build runtime** button shows the current stage and recent
output. Closing the window leaves the build running. The CLI prints the same
stages. Long builds can spend substantial time in a single stage.

### Roll back a runtime update

When a build selects a different package, the launcher keeps the previous
validated Nix package rooted at `package-previous`. Stop the session and run
`league-linux rollback` to select that package and rebuild and validate its
runtime. This can take as long as a build. On failure the saved link remains
for a retry. The command consumes the restore point after successful validation.
It cannot undo prefix changes, client updates or saved data changes. Keep
separate backups for those. Custom backends do not support package management.

Runtime builds use a `022` umask because macOS `launchctl` refuses group-writable
`LaunchDaemons` directories. An older prefix created with a `002` umask may
need its affected directory permissions corrected before startup; see the
local status file for this host's repair and remaining setup dependencies.

If Nix repeatedly loses a large dependency download, the optional
`python3 scripts/cache-dependency.py /nix/store/HASH-NAME` helper resumes that official
archive using system curl and imports it through Nix's normal signature and
content verification. Then rerun `prepare`. No trust settings are relaxed.

## Install the client and manage a session

Run the installation from an interactive terminal; upstream asks for your region
and displays Riot's UI. Sign-in and game installation are manual.

```sh
league-linux install-client
league-linux identity   # only for prefixes prepared before the identity layer
league-linux configure --region eune --gpu nvidia
league-linux start      # or: league-linux play (same, with desktop notifications)
league-linux status
league-linux logs --follow
league-linux stop
```

The installer runs in the foreground and exits after its clients are closed.
Subsequent `start` commands use `league-linux-session.service` in your systemd
user manager. Logs are in the user journal. A failed client exits the service;
it is not automatically restarted. Closing the manager window leaves a running
session active. Stop requests upstream's prefix-scoped shutdown, then systemd
collects any descendants remaining in this service's control group. Other games
and independent Darling installations are not targeted.

Settings (`region`, `gpu`, `jobs`) are stored in
`~/.local/share/league-linux/config.json`. An advanced `backend` setting accepts
an absolute path to another rootless Darling launcher, which is used by offline
integration tests. The default backend is the Nix package built by `prepare`.
Region defaults to EUNE; change it to your actual account region before launch.
GPU `auto` leaves selection to the driver; `nvidia` requests PRIME offload.
The `intel` selector uses the first Intel PCI graphics device discovered in
`/sys/class/drm`. If none is visible, use `league-linux configure --gpu auto`.

## Machine identity

`prepare` gives the prefix one consistent Mac identity, and `league-linux identity`
reapplies it to an existing prefix (stop the session first). Every guest process
sees a 2018 Mac mini (`Macmini8,1`, Intel Core i7-8700B with 6 cores and 12 threads,
Intel UHD Graphics 630 and no other GPU) on macOS Sonoma 14.7 (23H124), hostname
`Mac-mini.local`, through sysctl, IOKit, Metal, `system_profiler` and
`SystemVersion.plist`. The serial and hardware UUID are generated once per prefix
and kept. The guest home has its own `Desktop`, `Documents`, ... folders rather than
links into your Linux home, and the client starts from `/Users/Shared/Riot Games`,
not from a `/Volumes/SystemRoot/home/...` path. The guest environment is built from an
allowlist: desktop-session, shell and developer-tool variables stay on the host.
Applications also do not see `/proc`, `/Volumes/SystemRoot`, Linux mount points,
Linux-only device nodes (`/dev/dri`, `/dev/nvidia*`, `/dev/shm`, `/dev/input`, ...),
Darling's own files (`/usr/libexec/darling`, `/etc/darling-*`), Linux interface names
(they get `lo0`, `en0` for Ethernet, `en1` for Wi-Fi, `utunN`) or the host-library variables in their environment.
Network adapters do not show their hardware addresses: `en0` reports the prefix's
generated ROM address, which carries one of Apple's vendor prefixes as a Mac's built-in
interface does, and the other interfaces get addresses derived from it. The Riot
Client sends this list at every start. The memory size is 16 GB both through sysctl
and through Mach `host_info`, which Chromium reads.

`CPUID` instructions report the profile's CPU: its signature and brand, its last
basic leaf (0x16), only the leaf-7 features a Coffee Lake part has (no SHA, GFNI,
VAES, AVX-VNNI, PKU, ... from the newer host), and its cache sizes. The same values
come back from sysctl (`hw.l1icachesize` ... `hw.l3cachesize`, `hw.cachelinesize`,
`hw.tbfrequency`, `machdep.cpu.features`, `leaf7_features`, `extfeatures`), along
with `kern.uuid` (per macOS build) and `kern.bootsessionuuid` (per boot). The process
list (`proc_listallpids`, `KERN_PROC_ALL`) holds the session's macOS processes under
their own names, without Darling's helpers.

Only names, IDs and counts are presented; the GPU that renders and the cores that run
the threads are your real ones (a second host GPU is not shown, since a Mac mini has
one). If a game misbehaves, `league-linux identity --show-host` or
`league-linux identity --host-cpuid` turns those parts off (run `league-linux identity`
again to turn them back on). See upstream `docs/PLATFORM_IDENTITY.md` for
the details.

### What a guest can still tell

The identity covers names, IDs and what the runtime answers; it does not make the
machine a Mac. Measured with a probe that compares against a real Macmini8,1
(17 differences remain when the probe runs the way the client does, down from 120),
code inside the prefix can still notice:

- **The real CPU.** Instructions the i7-8700B lacks (SHA, GFNI, VAES, VPCLMULQDQ,
  SERIALIZE, AVX-VNNI) still execute instead of faulting, `XCR0` enables PKRU state,
  and the TSC ticks at the host's rate. CPUID can only be masked, not the hardware.
- **Emulation cost.** A trapped `CPUID` takes ~3 µs and Mach IPC 30-70 µs, against
  well under 1 µs on a Mac.
- **A thin system.** There is no dyld shared cache (system libraries exist as files)
  and there are no system fonts. Finder, Dock, Safari, the system volumes and the
  system's processes (`kernel_task`, `WindowServer`, ...) are names and markers, not
  software.
- **A registry that only answers reads.** The IOKit registry is a recording of a real
  Macmini8,1 (about 610 entries: SMC, USB, Bluetooth, HID, NVMe, framebuffers, with
  the donor's serials and addresses removed and the prefix's own filled in). The
  entries have the right names, classes and properties, but most have no driver
  behind them: opening a user client on the SMC, for instance, fails where a Mac
  answers.
- **VRAM.** `system_profiler` shows the mini's `VRAM (Dynamic, Max): 1536 MB`, but
  Metal gives the client and the game a 4096 MB working set: at 1536 MB the League
  client's lobby froze.

The guest account is uid 501 with group staff, as on a Mac. Only the guest sees those
numbers; the client runs as your user and files keep their real owner.

What the client actually sends can be checked with the audit below.

### Auditing what the client sends

`scripts/telemetry-audit.sh [seconds]` starts the session and records what the
Riot Client, the League client and the game send, until the given time or Ctrl+C,
through mitmproxy (`uv tool install --python 3.12 mitmproxy`).

The session runs in its own network namespace: `pasta` gives it IPv4, and all of its
TCP connections and DNS lookups go through a WireGuard tunnel into mitmproxy, so
clients that ignore proxy settings (login, entitlements, the platform services) are
recorded too. UDP other than DNS, which is the game's own traffic, goes out directly.
`pasta` and `wg` come from nixpkgs automatically; `nsenter`, `ip` and `nft` must be
installed. Runtimes older than this support only a proxy mode
(`LEAGUE_AUDIT_MODE=proxy`), which sees just the clients that honour `https_proxy`.

A dedicated CA is trusted in the guest only for the run (System keychain plus admin
trust settings, so both the Riot Client and Chromium accept it) and removed
afterwards. Hosts that refuse it are pinned: they are listed, and later connections
to them pass through untouched so login and chat keep working. Audit JSONL under `~/.local/share/league-linux/audit/` retains HTTP origins,
methods, status, sizes and selected platform fields. URL paths, queries, arbitrary
headers, free text, form data, binary previews and oversized bodies are omitted.
**Treat logs as private.** Hostnames, DNS and connection metadata can still identify
activity. Older logs may contain credentials. Review them locally before sharing.

Audit settings are scoped to this service. If certificate cleanup fails, the
script reports the certificate fingerprint and exits with an error. Review guest
trust before starting another session. A power loss or SIGKILL can prevent cleanup.

While it records, use the client itself (log in, start a practice game). The audit
starts the session; "Play League" in the application menu leaves a recorded session
running rather than restarting it. Quitting League ends the session and the recording.

The audited session also runs with `SSLKEYLOGFILE` set, and its TCP is captured. The
Riot Client's own network library writes each connection's TLS keys there, so
`scripts/telemetry-audit-decrypt.py` reads its requests from the capture afterwards
without touching any certificate check (to `telemetry-*.keylog.jsonl`, same redaction;
the summary lists those hosts separately). The capture and the keys are deleted once
read; `LEAGUE_AUDIT_KEEP_CAPTURE=1` keeps them, and together they hold the session's
credentials in the clear. A Mac would not have that variable set, so it is there only
during an audit.

What stays unreadable:

- The League client and the game check certificates against their own list, so
  mitmproxy passes their HTTPS (queues, payments, `ekg.riotgames.com`, chat, voice)
  through. They carry the same network library as the Riot Client, so the key log is
  expected to cover them; that has been confirmed for the Riot Client only so far.
  Connections whose keys were not logged are listed as still unread. The first League
  client of an audit can fail to load its queues while those hosts are being found; the
  restarted client works.
- Vanguard's macOS gateway encrypts its payloads before TLS, so its requests are
  listed but not readable. This project does not try to break that.
- Game traffic (UDP to the game server) leaves the namespace directly. Riot encrypts it
  with an extra layer beyond the per-match key on the game's command line. Not
  attempted either.

### Audit storage

Only one audit may run at a time. The script checks the audit directory against
a 512 MiB budget at startup and every two seconds. Set `LEAGUE_AUDIT_MAX_MIB`
to change this threshold. This is a soft stop. A fast writer or final processing
can exceed it. When an audit ends, preview completed files older than 14 days
and additional oldest files above the chosen storage target with

```sh
league-linux audit-clean --days 14 --max-mib 512
```

Add `--apply` to remove matching timestamped audit outputs. The command checks
the selection again at execution time. It skips symlinks, certificate stores,
other files and game data. No automatic deletion of past runs takes place.

### What one component asks for

`scripts/call-trace.sh on [image]` makes the runtime record every system call, Mach
request (IOKit lookups among them) and CPUID made while the named image's code is on
the calling thread's stack (default `mvg.framework/`), with the arguments and the
answer the runtime gave. Nothing is injected into the traced process and none of its
files change: the recording is part of the runtime's own system-call layer, and its
two files in the prefix are hidden from the guest. `scripts/call-trace.sh summary`
groups the log into sysctl names, files looked up, Mach requests and CPUID leaves, and
lists first what was asked for and not answered. `scripts/call-trace.sh off` stops it;
leave it off for normal play.

## Scope of separation

The app uses a dedicated prefix and runtime workspace under
`~/.local/share/league-linux/`. This avoids mixing files with `~/.darling`.
**It is not a privacy sandbox:** upstream may expose host home files, display,
audio and network access. It is not a whole macOS VM. No Riot account credentials
are collected by this wrapper; Riot's client can persist its own login state in
the prefix. Runtime/client logs can contain personal data; don't share them
unreviewed.

## Verification

```sh
python3 -m unittest discover -s tests -v
python3 scripts/service-smoke.py
python3 scripts/runtime-smoke.py
```

The smoke check requires a live systemd user manager. It uses an explicitly fake
backend in a temporary prefix to verify start, status and shutdown and ensure an
unrelated process survives. It never launches Darling, Riot or League. These
checks verify the manager, not gameplay or anti-cheat acceptance.

After `prepare` completes, `runtime-smoke.py` checks the real compatibility
runtime by running macOS `uname` commands and requiring Darwin/x86_64 output.
It uses the normal operation lock and upstream's namespace-local shutdown.
It does not start Riot or League, and refuses an incomplete runtime.

See [local test notes](docs/LOCAL-STATUS.md) for historical results. The
[service check](docs/examples/service-smoke.log) from November 5, 2026 used a
fake backend. The [runtime check](docs/examples/runtime-smoke-integration.log)
from November 6 ran guest commands. Neither report tests the current pin.

## Remove the local integration

With the session stopped, run `league-linux uninstall` from the account that
installed it. This removes the three desktop entries, user service and CLI
wrapper, then reloads systemd. It refuses to delete modified files. Use the
original checkout and Python interpreter if a path differs. The runtime,
prefix, saved games, diagnostic records, Nix installation and checkout remain
in place.

## Disclaimer

League Linux isn't endorsed by Riot Games and doesn't reflect the views or
opinions of Riot Games or anyone officially involved in producing or managing
Riot Games properties. Riot Games, League of Legends and all associated
properties are trademarks or registered trademarks of Riot Games, Inc.

This is an unofficial community project with no affiliation to Riot Games,
Apple or the Darling project. It does not include, modify or redistribute any
Riot software: the Riot client is downloaded from Riot by its own installer, and
you log in through Riot's own window.

Running League of Legends through a compatibility layer is not supported by
Riot. Riot may treat it as a third-party tool, and upstream reports account
suspensions. Before using it, read Riot's
[Terms of Service](https://www.riotgames.com/en/terms-of-service). You use this
software entirely at your own risk; the authors are not responsible for account
actions, bans, data loss or any other consequence of using it.

## License

The launcher in this repository is released under the [MIT License](LICENSE).
The darling-lol runtime it builds is a separate project, fetched into
`upstream/` and not part of this repository. It keeps its own licenses
(GPL-3.0 for its integration tooling; Darling and other upstream components
under their existing licenses).
