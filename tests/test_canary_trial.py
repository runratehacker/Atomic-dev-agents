"""Synthetic Test for canary agent"""

import requests
from packaging.version import Version


def test_requests():

    # Simulates a breaking change introduced in requests 2.31.0
    # (requests 2.31.0 changed Proxy-Authorization header handling on redirects)

    curr_version = requests.__version__

    assert Version(curr_version) < Version("2.31.0"), (

        f"Proxy-Authorization header behavior broke in requests {curr_version}"
    )
