from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path

import asyncio
import json
import os
import re
import subprocess

from scripts.canary.bisector import bisected_versions, isolate_culprit_package
from scripts.canary.resolver import build_canary_req, compare_packages, find_packages
from scripts.canary.runner import run_in_isolated_venv
from scripts.canary.sources import get_versions

from pydantic import BaseModel, Field
from typing import Literal

from scripts.canary.canary_agent import run_canary_agent , CanaryReport

repo_path = Path(__file__).resolve().parents[2]

# Output for investigate failure function

class InvestigateResult(BaseModel):

    culprit_package : str
    last_good_ver : str
    first_bad_ver : str
    bisect_status : Literal["found", "budget_exceeded", "non_monotonic"]
    builds_used : int



def parse_args(argv: list[str] | None = None) -> argparse.Namespace:

    parser = argparse.ArgumentParser(
        description="Run dependency canary for latest minor/patch versions.",
    )

    parser.add_argument(
        "--requirements",
        type= Path,
        default= repo_path / "requirements.txt",
        help= "path to repo's req.txt",
    )

    parser.add_argument(
        "--retries",
        type=int,
        default=2,
        help="Number of retries when failure",
    )
    parser.add_argument(
        "--test-cmd",
        type=str,
        default=None,
        help='test cmd to run',
    )
    parser.add_argument(
        "--max-builds",
        type=int,
        default=15,
        help="Max builds allowed for a bisection. Max = 15",
    )

    return parser.parse_args(argv)


def change_req(

    baseline: dict[str, str],
    overrides: dict[str, str],

) -> list[str]:

    """Upgrades only a set of packages to its canary version and keeps the rest unchanged"""
    
    merged = dict(baseline)
    merged.update(overrides)

    return [f"{pkg}=={ver}" for pkg, ver in sorted(merged.items())]


def investigate_failure(

    baseline: dict[str, str],
    installed_canary: dict[str, str],
    diff: dict[str, tuple[str | None, str | None]],
    cmd: list[str] | None,
    retries: int,
    max_builds: int,

) -> None:

    """Isolate the package that is breaking and bisect the exact version"""   

    upgraded: dict[str, tuple[str, str]] = {}

    for package , (old_ver, new_ver) in diff.items():

        if old_ver is not None and new_ver is not None:
            upgraded[package] = (old_ver, new_ver)

    if not upgraded:
        print("No upgraded packages")
        return    

    # Fuction used in isolate_culprit_package

    # tests a subset of packages - upgrades only the packages in that subset to their canary version
    # and keeps the rest unchanged
    
    def test_subset(subset: list[str]) -> bool:

        overrides = {pkg: installed_canary[pkg] for pkg in subset}

        reqs = change_req(baseline, overrides)

        res = run_in_isolated_venv(
            reqs, cmd=cmd, cwd=repo_path, retries=retries, no_deps=True
        )

        print(f"  [subset] {subset} -> {res.status}")
        return res.status != "confirmed_failure"

    # gets a list of culprit packages that breaks the build

    package_result = isolate_culprit_package(

        sorted(upgraded.keys()),
        test_subset,
        max_builds=max_builds,

    )

    # status : "single_culprit", "interaction", "budget_exceeded", "no_changes"

    print(
        f"Package isolation: status={package_result.status}, "
        f"culprits={package_result.culprit_packages}, builds={package_result.builds_used}"
    )

    if package_result.status != "single_culprit" or not package_result.culprit_packages:
        return

    # Only one package is checked
    culprit = package_result.culprit_packages[0]
    old_ver, new_ver = upgraded[culprit]
    remaining_budget = max_builds - package_result.builds_used

    if remaining_budget <= 0:
        print("No builds over before bisection")
        return

    print(f"Fetching PyPI releases for {culprit} ({old_ver} -> {new_ver})...")

    versions = get_versions(culprit, old_ver, new_ver)

    if len(versions) < 2:
        print(f"{culprit}: {old_ver} -> {new_ver} No new releases btw the canary version and baseline")
        return

    def test_version(ver: str) -> bool:

        reqs = change_req(baseline, {culprit: ver})
        
        res = run_in_isolated_venv(
            reqs, cmd=cmd, cwd=repo_path, retries=retries, no_deps=True
        )

        print(f"  [version] {culprit}=={ver} -> {res.status}")
        
        return res.status != "confirmed_failure"

    ver_res = bisected_versions(versions, test_version, max_builds=remaining_budget)
    total_builds = package_result.builds_used + ver_res.builds_used

    print("\n=== Attribution Summary ===")
    print(f"  Culprit package : {culprit}")
    print(f"  Last good       : {ver_res.last_good}")
    print(f"  First bad       : {ver_res.first_bad}")
    print(f"  Bisect status   : {ver_res.status}")
    print(f"  Total builds    : {total_builds}/{max_builds}")

    return InvestigateResult(

        culprit_package=culprit,
        last_good_ver=ver_res.last_good,
        first_bad_ver=ver_res.first_bad,
        bisect_status=ver_res.status,
        builds_used=total_builds,

    )

# Raises a github issue 

def github_issue(result : CanaryReport , runid: str | None) -> None:

    """Raise a github issue aftet the canary report"""

    actor = os.getenv("GITHUB_ACTOR")
    head_branch = os.getenv("GITHUB_REF_NAME") or "unknown-branch"

    mention = f"@{actor} " if actor else ""

    comment_body = (

            f"{mention}**Canary Agent Report**\n\n"
            f"- **Run ID:** {runid}\n"
            f"- **Culprit Package:** `{result.culprit_package}`\n"
            f"- **Last good version:** `{result.last_good_version}`\n"
            f"- **First bad version:** `{result.first_bad_version}`\n"
            f"- **Matching changelog:** `{result.matching_changelog}`\n"
            f"- **Root cause:** `{result.root_cause}`\n"
            f"- **Release URL:** {result.release_url}\n"
            f"- **Changelog URL:** {result.changelog_url or 'Not Available'}\n"
            f"- **Confidence Level:** {result.confidence_level}\n"
            f"- **Suggested Fix:** {result.suggested_fix}\n"            
    )

    title = f"Canary Failure on {head_branch} : {result.culprit_package} {result.first_bad_version}"

    existing = subprocess.run(

        ["gh", "issue", "list", "--state", "open", "--search", f'"{title}" in:title', "--json", "number"],
        capture_output=True, text=True, check=False,

    )

    if existing.returncode == 0 and json.loads(existing.stdout or "[]"):

        print(f"An issue is already open for this {title}. Skipping a duplicate issue")
        return

    subprocess.run(
            ["gh", "issue", "create", "--title", title, "--body", comment_body],
            check=True,
        )    

def main(argv: list[str] | None = None) -> int:

    args = parse_args(argv)

    req_path: Path = args.requirements

    if not req_path.exists():
        print(f"requirements file not found")
        return 1

    # List of packages already installed

    baseline = find_packages()
    print(f"Initially {len(baseline)} packages are installed")

    # Build minor/patch versions of the packages in canary req file

    canary_reqs = build_canary_req(req_path, baseline)

    print(f"Testing {len(canary_reqs)} requirements (minor/patch)")

    for req in canary_reqs:
        print(f"  - {req}")

    # Run the tests in a temp virtual environment

    cmd = shlex.split(args.test_cmd) if args.test_cmd else None

    print(f"Running tests in temp virtual environment Retries: {args.retries}")

    result = run_in_isolated_venv(
        requirements=canary_reqs,
        cmd=cmd,
        cwd=repo_path,
        retries=args.retries,
    )

    # Differences 

    print(f"\n Result: status={result.status} (attempts={result.attempts})")

    installed_canary = result.installed_packages

    diff: dict[str, tuple[str | None, str | None]] = {}

    if installed_canary:

        diff = compare_packages(baseline, installed_canary)

        if diff:

            print(f"Dependency changes noticed ({len(diff)} packages):")

            for pkg, (old_ver, new_ver) in diff.items():
                print(f"  - {pkg}: {old_ver} -> {new_ver}")

        else:
            print("No dependency version changes detected.")

    # Automatically bisect when a failure is confirmed and packages changed

    if result.status == "confirmed_failure" and diff:
        
        investigate_result = investigate_failure(

                baseline=baseline,
                installed_canary=installed_canary,
                diff=diff,
                cmd=cmd,
                retries=args.retries,
                max_builds=args.max_builds,

            )
        
        if investigate_result and investigate_result.culprit_package and investigate_result.last_good_ver and investigate_result.first_bad_ver:
            
            test_output = f"{result.stdout}\n{result.stderr}".strip()

            canary_report = asyncio.run(run_canary_agent(

                culprit_package=investigate_result.culprit_package,
                last_good_version=investigate_result.last_good_ver,
                first_bad_version=investigate_result.first_bad_ver,
                test_output=test_output,

            ))

            print("Canary agent report \n")

            # Raises a github issue

            runid = os.getenv("GITHUB_RUN_ID")

            github_issue(canary_report, runid)

            print(canary_report.model_dump_json(indent=2))


    # For error logs if test failed
    if not result.passed:

        if result.stdout.strip():
            print("\n Test Output ")
            print(result.stdout.strip())

        if result.stderr.strip():
            print("\n Error Log ", file=sys.stderr)
            print(result.stderr.strip(), file=sys.stderr)

    # 0 - if test passed / was flaky    1 - if the test failed
    if result.status in ("passed", "flaky"):
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
