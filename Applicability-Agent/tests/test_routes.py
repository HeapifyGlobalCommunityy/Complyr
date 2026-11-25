import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from tests.test_fastapi_backend import TestFastAPIBackend as TestComplyrRoutesAndAPI

if __name__ == "__main__":
    unittest.main()
