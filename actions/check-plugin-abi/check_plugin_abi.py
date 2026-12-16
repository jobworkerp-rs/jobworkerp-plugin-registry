"""Entry point of the check-plugin-abi action (see registry_tools.abi)."""

import sys
from pathlib import Path

# The action runs with `python3 -I`, which leaves the script directory off the
# path, so the repository root is appended after the standard library.
sys.path.append(str(Path(__file__).resolve().parents[2]))

from registry_tools import abi  # noqa: E402

sys.exit(abi.main())
