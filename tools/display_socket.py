"""Address the dedicated VirtIO head without changing the boot console."""
import os
from pathlib import Path


def gpu_socket(domain):
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}'))
    stat = runtime.stat()
    if not runtime.is_absolute() or stat.st_uid != os.getuid() or stat.st_mode & 0o077:
        raise ValueError('The GPU viewer requires a private XDG_RUNTIME_DIR owned by this user')
    return runtime / f'{domain}-gpu.sock'
