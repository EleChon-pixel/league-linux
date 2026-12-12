"""Plan pruning of completed, timestamped audit outputs only."""
from pathlib import Path
import re
import stat
import time

OUTPUT = re.compile(r"telemetry-\d{8}-\d{6}(?:-\d+)?\.(?:jsonl|keylog\.jsonl|connections\.tsv|pcap|tls-keys\.log)")
DEFAULT_DAYS = 14
DEFAULT_MIB = 512


def plan(directory: Path, days: int, max_mib: int):
    if days < 1 or max_mib < 1:
        raise ValueError("Both --days and --max-mib must be positive")
    if directory.is_symlink():
        raise ValueError("Refusing to prune a linked audit directory")
    files = []
    if directory.is_dir():
        for path in directory.iterdir():
            if OUTPUT.fullmatch(path.name):
                info = path.lstat()
                if stat.S_ISREG(info.st_mode):
                    files.append((info.st_mtime, path, info.st_size))
    remaining = sum(size for _, _, size in files)
    cutoff = time.time() - days * 86400
    for modified, path, size in sorted(files):
        if modified >= cutoff and remaining <= max_mib * 1024**2:
            break
        remaining -= size
        yield path, size
