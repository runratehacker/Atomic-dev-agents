from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path

from scripts.canary.resolver import build_canary_req, compare_packages, find_packages
from scripts.canary.runner import run_in_isolated_venv

repo_path = Path(__file__).resolve().parents[2]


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

    return parser.parse_args(argv)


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

    if installed_canary:

        diff = compare_packages(baseline, installed_canary)

        if diff:

            print(f"Dependency changes noticed ({len(diff)} packages):")

            for pkg, (old_ver, new_ver) in diff.items():
                print(f"  - {pkg}: {old_ver} -> {new_ver}")

        else:
            print("No dependency version changes detected.")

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
