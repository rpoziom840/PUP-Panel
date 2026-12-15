"""Punkt wejścia paczki testowej dla Windows."""

import os

from main import main
from pup_panel.app_profile import default_test_directory


if __name__ == "__main__":
    os.environ.setdefault("PUP_PANEL_DATA_DIR", str(default_test_directory()))
    raise SystemExit(main())
