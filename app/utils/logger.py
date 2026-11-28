import logging
import os
import sys

os.makedirs("logs", exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler("logs/mlff.log"),
        # Also to stdout so messages appear in `docker logs` (the log file
        # lives inside the container and is lost when it is recreated).
        logging.StreamHandler(sys.stdout),
    ],
)

logger = logging.getLogger("MLFF")
