from __future__ import annotations

import re
import subprocess
import sys

from pathlib import Path
from packaging.requirements import Requirement
from packaging.version import Version

def normalize_package_name(name: str) -> str:

    """Normalize package names per PEP 503 e.g 'Google_ADK' -> 'google-adk'"""

    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def find_packages(python_exe: str = sys.executable) -> dict[str, str]:
    
    """Returns a list of packages installed with the current version"""

    result = subprocess.run(
        [python_exe, "-m", "pip", "freeze"],
        capture_output=True,
        text=True,
        check=False,
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"pip freeze failed"
        )

    # dict with key and value pairs strings
    packages: dict[str, str] = {}

    for resultline in result.stdout.splitlines():

        line = resultline.strip()

        if not line or line.startswith("#") or line.startswith("-e "):
            continue
        if "==" not in line:
            continue

        name, version = line.split("==", 1)  # splits eg: "pytest==8.3.4" into ("pytest", "8.3.4") 

        # Normalize the package name
        key = normalize_package_name(name)
        
        packages[key] = version.strip()

    return packages


def compare_packages(

    baseline: dict[str, str],
    canary: dict[str, str],

) -> dict[str, tuple[str | None, str | None]]:


    """
    Compares two packages versions at diff stages and returns only packages that changed:

    - upgraded/downgraded: {"pkg": ("1.2.0", "1.2.3")}
    - newly added:         {"pkg": (None, "0.5.0")}
    - removed:             {"pkg": ("0.4.0", None)}

    """

    # Value of each key are one of the following
    # {"pkg": ("1.2.0", "1.2.3")} , {"pkg": (None, "0.5.0")} , {"pkg": ("0.4.0", None)}

    changes: dict[str, tuple[str | None, str | None]] = {}

    
    combined_names = set(baseline.keys()).union(canary.keys())
    # combines all the keys from both the dictionaries

    allpackages = sorted(combined_names)

    for pkg in allpackages:

        old_verion = baseline.get(pkg)
        new_verion = canary.get(pkg)

        # if a package is not found in a dict None is returned

        if old_verion != new_verion:

            changes[pkg] = (old_verion, new_verion)

    return changes

def build_canary_req(req_path : Path , baseline : dict[str,str]) -> list[str]:

    # Read the contents from req_path

    result = req_path.read_text(encoding="utf-8")

    canary : list[str]  = []

    for resline in result.splitlines():

        line = resline.strip()

        if not line or line.startswith("#") or line.startswith("-e "):
            continue

        req = Requirement(line)

        name = normalize_package_name(req.name)

        current_version = baseline.get(name)

        if current_version is None:
            canary.append(line)
            continue
        
        ver = Version(current_version)     
        upper = f"<{ver.major + 1}.0.0"

        upper_version = f"{name}>={current_version},{upper}"

        canary.append(upper_version)

    return canary



if __name__ == "__main__":
    
    baseline = find_packages()
    print(f"Currently {len(baseline)} are the currently installed packages.")

    req_path = Path(__file__).resolve().parents[2] / "requirements.txt"
    
    canary_reqs = build_canary_req(req_path, baseline)

    print("Canary req are")

    for requirement in canary_reqs:
        print(f"{requirement}")
    
    fake_canary = dict(baseline)

    # Make a copy of original packages list
    # 1. change a version of prev package 
    if "pytest" in fake_canary:
        fake_canary["pytest"] = "99.0.0"

    # 2. add a new package
    fake_canary["new-pkg"] = "0.1.0"

    # 3. remove a package        
    del fake_canary["pydantic"]

    diff = compare_packages(baseline, fake_canary)

    print(f"Changes observed:\n")

    for pkg, (old_ver, new_ver) in diff.items():

        print(f"  {pkg}: {old_ver} -> {new_ver}")
