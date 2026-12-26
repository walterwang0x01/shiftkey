"""Child entry point for run_windows_suite.py: run one module and exit cleanly."""


import os
import sys
import unittest

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromName(sys.argv[1])
    res = unittest.TextTestRunner(verbosity=1).run(suite)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0 if res.wasSuccessful() else 1)
