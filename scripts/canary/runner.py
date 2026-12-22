from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from scripts.canary.resolver import find_packages

from pydantic import BaseModel, Field
from typing import Literal

import tempfile


class RunResult(BaseModel):
    passed: bool
    returncode: int
    stdout: str
    stderr: str
    installed_packages: dict[str, str]
    status: Literal["passed","flaky","confirmed_failure","install_failed"] = "passed"
    attempts: int =  1


def venv_python(venv_dir: Path) -> Path:

    """Return the path where python is executable inside a virtual environment."""
    
    # for windows
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    # for linux ( for github actions )
    return venv_dir / "bin" / "python"


def run_in_isolated_venv(

    requirements: list[str],
    cmd: list[str] | None = None ,
    cwd: Path | None = None,
    retries: int = 2,
    no_deps: bool = False,

) -> RunResult:

    """Installs the cannary dependencies in a temp virtual environment"""

    # Creates a temp dir folder with prefix cannary_
    with tempfile.TemporaryDirectory(prefix="canary_") as tmpdir:

        # Create a venv within it  

        temp_venv = Path(tmpdir) / ".temp_venv"       

        results = subprocess.run(
            [sys.executable, "-m", "venv", str(temp_venv)]
            , check=True
        )            

        venv_path = venv_python(temp_venv)

        req_path = os.path.join(tmpdir,"requirements.txt")

        with open(req_path,"w",encoding="utf-8") as f:

            for req in requirements:
                f.write(f"{req}\n")

        total_attempts = 1 + retries        

        pip_cmd = [str(venv_path), "-m", "pip", "install", "-q"]

        if no_deps:
            pip_cmd.append("--no-deps")
            
        pip_cmd.extend(["-r", str(req_path)])

        results = subprocess.run(
            pip_cmd,
            capture_output=True,
            check=False,
            text=True
        )            

        if results.returncode != 0:
            return RunResult(
                passed=False,
                returncode=results.returncode,
                stdout=results.stdout,
                stderr=results.stderr,
                installed_packages={},
                status = "install_failed",
                attempts = 1
            )

        last_res : RunResult | None

        for i in range (1,total_attempts + 1):

            # list of installed packages
            installed = find_packages(str(venv_path))

            # defaualt pytest command
            if cmd is None:
                cmd = ["-m", "pytest", "-q"]
            

            if cwd is None:
                cwd = Path(__file__).resolve().parents[2]        
            

            # Run the test command inside the isolated virtual env

            res = subprocess.run(
                [str(venv_path), *cmd],
                cwd=str(cwd),
                capture_output=True,
                text=True,
                check=False,
            )

            last_res = res

            if res.returncode == 0:
                status = "passed" if i == 1 else "flaky"                    

                return RunResult(
                    passed=True,
                    returncode=res.returncode,
                    stdout=res.stdout,
                    stderr=res.stderr,
                    installed_packages=installed,
                    status = status,
                    attempts = i
                )


        return  RunResult(
            passed=False,
            returncode=last_res.returncode,
            stdout=last_res.stdout,
            stderr=last_res.stderr,
            installed_packages=installed,
            status="confirmed_failure",
            attempts=total_attempts,
        )   
            
    


if __name__ == "__main__":

    res = run_in_isolated_venv(
        requirements=["pytest>=9.0.0,<10.0.0"],
        cmd=["-m", "pytest", "--version"],
    )

    print("Passed:", res.passed)
    print("Installed packages:", len(res.installed_packages))
    print("Output:", res.stdout.strip())

    res1 = run_in_isolated_venv(
        requirements=[],
        cmd=["-m", "pytest", "--version"],
    )
    # requirements - empty array
    print("Passed:", res1.passed)
    print("Installed packages:", len(res1.installed_packages))
    print("Output:", res1.stdout.strip())

   

    if res.stderr.strip():
        print("Error:", res.stderr.strip())




