"""Synthetic Test for canary agent"""

import tqdm
from packaging.version import Version


def test_tqdm():

    # Simulates a breaking change introduced in tqdm 4.67.0

    curr_version = tqdm.__version__

    assert Version(curr_version) < Version("4.67.0"), (

        f"Simulated regression introduced in tqdm {curr_version}"
    )
