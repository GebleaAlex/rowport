"""``python -m rowport``, for when the ``rowport`` command is not on the PATH."""

import sys

from .cli import main

sys.exit(main())
