"""Compatibility entry point for the existing Windows launchers."""
import sys
from catalog import phone

if __name__ == "__main__":
    phone.main()
else:
    sys.modules[__name__] = phone
