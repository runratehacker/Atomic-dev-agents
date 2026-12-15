"""Tests for bisector.py"""

from __future__ import annotations

import pytest

from scripts.canary.bisector import (
    bisected_versions,
    isolate_culprit_package,
    non_monotonic,
)


def test_finds_exact_culprit():

    versions = [f"1.0.{i}" for i in range(8)]  # 1.0.0 .. 1.0.7

    # Breaks starting at 1.0.5
    def fake_test(ver: str) -> bool:

        patch = int(ver.split(".")[-1])
        return patch < 5

    res = bisected_versions(versions, fake_test, max_builds=10)

    assert res.status == "found"
    assert res.last_good == "1.0.4"
    assert res.first_bad == "1.0.5"
    assert res.builds_used <= 3  


def test_two_versions_immediate_break():

    versions = ["1.0.0", "1.0.1"]

    res = bisected_versions(versions, lambda v: v == "1.0.0", max_builds=10)

    assert res.status == "found"
    assert res.last_good == "1.0.0"
    assert res.first_bad == "1.0.1"
    assert res.builds_used == 0


def test_budget_exceeded():

    versions = [f"1.0.{i}" for i in range(16)]

    res = bisected_versions(versions, lambda v: int(v.split(".")[-1]) < 10, max_builds=2)

    assert res.status == "budget_exceeded"
    assert res.builds_used == 2


def test_exact_budget_still_finds_culprit():
    
    versions = ["1.0.0", "1.0.1", "1.0.2", "1.0.3"]

    res = bisected_versions(versions, lambda v: int(v.split(".")[-1]) < 2, max_builds=2)

    assert res.status == "found"
    assert res.last_good == "1.0.1"
    assert res.first_bad == "1.0.2"
    assert res.builds_used <= 2


def test_non_monotonic_helper():

    versions = ["1.0.0", "1.0.1", "1.0.2", "1.0.3"]

    # 1.0.1 FAIL , 1.0.2 PASS (fixed), 1.0.3 FAIL

    non_mono_results = {
        "1.0.0": True,
        "1.0.1": False,
        "1.0.2": True,
        "1.0.3": False,
    }
    assert non_monotonic(versions, non_mono_results) is True

    # Normal monotonic pattern: PASS, PASS, FAIL, FAIL

    mono_results = {
        "1.0.0": True,
        "1.0.1": True,
        "1.0.2": False,
        "1.0.3": False,
    }
    assert non_monotonic(versions, mono_results) is False


def test_too_few_versions():

    with pytest.raises(ValueError):
        bisected_versions(["1.0.0"], lambda v: True)


def test_isolate_single_culprit_from_many():

    changed = [f"pkg{i}" for i in range(8)]

    # Fails whenever pkg5 is in the upgraded subset
    res = isolate_culprit_package(changed, lambda subset: "pkg5" not in subset, max_builds=10)

    assert res.status == "single_culprit"
    assert res.culprit_packages == ["pkg5"]
    assert res.builds_used <= 6


def test_isolate_multi_package_interaction():

    changed = ["pkg-a", "pkg-b", "pkg-c", "pkg-d"]

    # Fails when pkg-a and pkg-d are present together

    def fake_test(subset: list[str]) -> bool:
        return not ("pkg-a" in subset and "pkg-d" in subset)

    res = isolate_culprit_package(changed, fake_test, max_builds=10)

    assert res.status == "interaction"
    assert res.culprit_packages == changed
    assert res.builds_used == 2


def test_isolate_no_changes_and_single_change():

    empty_res = isolate_culprit_package([], lambda subset: True)
    assert empty_res.status == "no_changes"
    assert empty_res.culprit_packages == []

    single_res = isolate_culprit_package(["pydantic"], lambda subset: False)
    assert single_res.status == "single_culprit"
    assert single_res.culprit_packages == ["pydantic"]
    assert single_res.builds_used == 0


def test_isolate_budget_exceeded():

    changed = [f"pkg{i}" for i in range(8)]

    # Budget exhausted before finding culprit
    res = isolate_culprit_package(changed, lambda subset: "pkg7" not in subset, max_builds=1)

    assert res.status == "budget_exceeded"
    assert res.builds_used == 1
    assert len(res.culprit_packages) > 1

