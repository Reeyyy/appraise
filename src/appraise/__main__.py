"""Allow running Appraise with ``python -m appraise``."""

import sys

from appraise.cli import main

sys.exit(main())
