import logging
import os
import sys

os.makedirs("logs", exist_ok=True)

# Configure the application logger directly. logging.basicConfig() is a
# no-op once any library (ultralytics, paddle, ...) has configured the root
# logger first, which silently disabled all MLFF log output before.
logger = logging.getLogger("MLFF")
if not logger.handlers:
    logger.setLevel(logging.INFO)
    _fmt = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    for _h in (logging.FileHandler("logs/mlff.log"),
               # stdout -> visible in `docker logs` (the file lives inside the
               # container and is lost when it is recreated)
               logging.StreamHandler(sys.stdout)):
        _h.setFormatter(_fmt)
        logger.addHandler(_h)
    logger.propagate = False
