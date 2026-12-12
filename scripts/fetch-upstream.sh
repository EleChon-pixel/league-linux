#!/bin/sh
set -eu
repo=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
exec python3 - "$repo" <<'PY'
import json, pathlib, subprocess, sys
root = pathlib.Path(sys.argv[1])
pin = json.loads((root / 'upstream.lock.json').read_text())
target = (root / pin['directory']).resolve()
if not target.is_relative_to(root.resolve()) or target == root.resolve():
    raise SystemExit('Upstream must be a separate Git checkout inside this repository.')
new_checkout = not target.exists()
if new_checkout:
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', str(target)], check=True)
    subprocess.run(['git', '-C', str(target), 'remote', 'add', 'origin', pin['repository']], check=True)
# git -C will otherwise walk up from an empty directory into the launcher.
git = ['git', '-C', str(target)]
if not (target / '.git').is_dir() or pathlib.Path(
        subprocess.check_output(git + ['rev-parse', '--show-toplevel'], text=True).strip()).resolve() != target:
    raise SystemExit('Expected a separate Git checkout at ' + str(target))
if subprocess.check_output(git + ['status', '--porcelain', '--untracked-files=all']).strip():
    raise SystemExit('Upstream has local changes; refusing to replace them.')
# A developer's origin can point to the original project instead of the fork.
# Keep full clones intact and avoid detaching a branch already at the pin.
head = subprocess.run(git + ['rev-parse', '--verify', 'HEAD'], capture_output=True, text=True)
if head.returncode or head.stdout.strip() != pin['revision']:
    depth = ['--depth', '1'] if new_checkout or (target / '.git/shallow').exists() else []
    subprocess.run(git + ['fetch', *depth, pin['repository'], pin['revision']], check=True)
    subprocess.run(git + ['checkout', '--detach', pin['revision']], check=True)
print('Pinned upstream ready:', pin['revision'])
PY
