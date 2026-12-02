#!/usr/bin/env python3
"""Migrate the vault's meetings to the meetings/YYYY/MM/DD/<slug>.md layout."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from meetings_migration import default_process_check, run_cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(run_cli(sys.argv[1:], environ=dict(os.environ), process_check=default_process_check))
