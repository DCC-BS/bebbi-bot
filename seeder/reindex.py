"""Reindex Job, started by hand from the seeder image: reprocesses every knowledge base file from the original.

The code is in kdkp_seeder/reindex.py; see seeder/README.md ("Reindex").
"""

import sys

from kdkp_seeder.reindex import main

if __name__ == "__main__":
    sys.exit(main())
