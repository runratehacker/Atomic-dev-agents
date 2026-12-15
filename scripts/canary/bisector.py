from pydantic import BaseModel, Field
from typing import Literal , Callable

class BisectResult(BaseModel):
    last_good : str | None = None
    first_bad : str | None = None
    status: Literal["found" , "budget_exceeded" , "non_monotonic"] 
    builds_used : int = 0
    tested_versions : dict[str , bool] = Field(default_factory=dict)

class PackageIsolationResult(BaseModel):
    culprit_packages : list[str] = Field(default_factory=list)
    status: Literal["single_culprit", "interaction", "budget_exceeded", "no_changes"]
    builds_used : int = 0
    
def isolate_culprit_package(

    changed_packages: list[str],
    test_subset : Callable[[list[str]],bool],
    max_builds : int = 25

)-> PackageIsolationResult:

    n = len(changed_packages)

    if n==0:
        return PackageIsolationResult(
            status = "no_changes"
        )

    elif n==1: # only one package 
        return PackageIsolationResult(
            culprit_packages = changed_packages,
            status = "single_culprit",
            builds_used = 0
        )

    candidates = list(changed_packages)

    builds_used = 0

    while len(candidates) > 1:

        if builds_used >= max_builds:
            return PackageIsolationResult(
                culprit_packages = candidates,
                status = "budget_exceeded",
                builds_used = builds_used
            )

        mid = len(candidates) // 2

        left = candidates[:mid]
        right = candidates[mid:]

        # Test left 
        builds_used += 1

        if not test_subset(left):
            candidates = left            
            continue

        if builds_used >= max_builds:
            return PackageIsolationResult(
                culprit_packages = candidates,
                status = "budget_exceeded",
                builds_used = builds_used
            )

        builds_used += 1
        if not test_subset(right):
            candidates = right            
            continue

        # both right and left passed 

        return PackageIsolationResult(    
            culprit_packages = candidates,
            status = "interaction",
            builds_used = builds_used
       )    

    if len(candidates)==1:
        return PackageIsolationResult(
            culprit_packages = candidates,
            status = "single_culprit",
            builds_used = builds_used
        )


# Non - monotonic  eg : [PASS , FAIL , PASS , PASS , FAIL , PASS]
# Monotonic eg : [PASS , PASS , FAIL , FAIL , FAIL]

def non_monotonic(

    versions : list[str],
    tested : dict[str , bool]

)-> bool:

    n = len(versions)

    seen_fail =False

    for v in versions:

        if v not in tested:
            continue

        if not tested[v]:
            seen_fail = True

        elif seen_fail:   # Seeing a PASS after a FAIL
            return True

    return False


def bisected_versions(

    version : list[str],
    run_in_isolated_venv : Callable[[str],bool],
    max_builds : int = 10,   

)-> BisectResult:

    n = len(version)

    if(n<2):
        raise ValueError("Need at least two versions to bisect")

    low = 0
    high = n-1

    tested : dict[str, bool] = {version[0]: True, version[-1]: False}

    builds_used = 0

    last_good = version[0]
    first_bad = version[-1]

    while high - low > 1:

        if builds_used >= max_builds: break

        else:
            mid = (low + high) // 2

            result = run_in_isolated_venv(version[mid])

            if result:
                tested[version[mid]] = True
                builds_used += 1
                low = mid
                last_good = version[mid]
                

            else:  
                tested[version[mid]] = False
                builds_used += 1
                high = mid
                first_bad = version[mid]



    if high - low > 1: # Build budget exceeded / thats why it broke the loop

         return BisectResult(
            last_good=last_good,
            first_bad=first_bad,
            status="budget_exceeded",
            builds_used=builds_used,
            tested_versions=tested
        )

    elif non_monotonic(version,tested):
        
        return BisectResult(
            last_good=last_good,
            first_bad=first_bad,
            status="non_monotonic",
            builds_used=builds_used,
            tested_versions=tested
        )
        
    return BisectResult(
        last_good=last_good,
        first_bad=first_bad,
        status="found",
        builds_used=builds_used,
        tested_versions=tested
    )



    


    





