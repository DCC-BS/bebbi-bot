"""Seeder Job (ArgoCD PostSync, ENTRYPOINT of seeder/Dockerfile): pushes CONTENT_ROOT into Open WebUI.

The code is in kdkp_seeder/seeding.py; see seeder/README.md.
"""

import sys

from kdkp_seeder.seeding import main

if __name__ == "__main__":
    sys.exit(main())
