"""Double-click this file to open Organizer without any console window (Windows runs .pyw files with pythonw)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from organizer_app import main  # noqa: E402

sys.exit(main())
