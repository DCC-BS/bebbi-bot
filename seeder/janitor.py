"""Janitor CronJob (seeder image, k8s runs python3 /app/janitor.py): daily Open WebUI housekeeping.

The code is in kdkp_seeder/janitor/ (steps and their order: run.py); see seeder/README.md ("Janitor").
"""

import sys

from kdkp_seeder.janitor.run import main

if __name__ == "__main__":
    sys.exit(main())
