from pydantic import BaseModel, Field
from typing import Literal , Callable

class BisectResult(BaseModel):
    last_good : str | None = None
    first_bad : str | None = None
    status: Literal["found" , "budget_exceeded" , "non-monotonic"] 
    builds_used : int = 0
    tested_versions : dict[str , bool] = Field(default_factory=dict)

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
            status="non-monotonic",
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



    


    





