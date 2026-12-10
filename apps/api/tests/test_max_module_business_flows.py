"""Exercise the installed stores, including cross-module transactions, on a disposable DB."""

import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "suite", ["business", "team", "booking", "resources", "reminders", "trial"],
)
def test_module_business_flows(suite: str) -> None:
    keys = ("QA_MAX_MODULE_NODE_MODULES", "QA_MAX_MODULE_TEST_DATABASE_URL")
    if not all(os.getenv(key) for key in keys):
        pytest.skip("Requires template dependencies and an isolated PostgreSQL database")
    source = Path(__file__).with_name(f"module_{suite}_flow.test.cjs")
    subprocess.run(["node", "--test", str(source)], check=True, timeout=180)
