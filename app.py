"""Compatibility entry point for the existing Windows launchers."""
import sys
from catalog import server

if __name__ == "__main__":
    server.main()
else:
    sys.modules[__name__] = server
