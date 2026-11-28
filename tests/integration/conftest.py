import os

# Integration tests load the real models and a database; they only run
# inside the production image with RUN_INTEGRATION=1 (see tests/README.md).
if os.environ.get("RUN_INTEGRATION") != "1":
    collect_ignore_glob = ["test_*.py"]
