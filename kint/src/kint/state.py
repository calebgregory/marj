"""Where kint keeps its state on this machine: `KINT_STATE_DIR`, else `~/.local/state/kint`."""

import os
import pathlib


def default_state_dir() -> pathlib.Path:
    return pathlib.Path(os.environ.get("KINT_STATE_DIR") or "~/.local/state/kint").expanduser()
