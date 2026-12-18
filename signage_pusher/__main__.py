"""python -m signage_pusher  → starts the app (also the PyInstaller entry point)."""

import sys

from signage_pusher.app import main

sys.exit(main())
