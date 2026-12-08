"""``python3 -m dolioslib toolset|hedge ...`` -- same entry as ``./dolios toolset`` / ``./dolios hedge``."""
from __future__ import annotations

import sys

from .cli import main

sys.exit(main())
