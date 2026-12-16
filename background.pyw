"""Windows Task Scheduler entry point. No console or browser window."""
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import runpy
import socket
import sys

root = Path(__file__).resolve().parent
os.chdir(root)
sys.path[:0] = [str(root / ".serverdeps"), str(root / ".testdeps"), str(root)]
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                    handlers=[RotatingFileHandler(root / "server.log", maxBytes=500000,
                                                  backupCount=2, encoding="utf-8")])
try:
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(("127.0.0.1", 5011)) == 0:
            logging.info("Server already listening on port 5011")
            sys.exit(0)
    logging.info("Starting Silpo server")
    runpy.run_path(str(root / "serve_phone.py"), run_name="__main__")
except Exception:
    logging.exception("Server failed")
    sys.exit(1)
