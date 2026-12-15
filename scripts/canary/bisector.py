from pydantic import BaseModel, Field
from typing import Literal

class BisectResult(BaseModel):
    last_good : str | None = None
    first_bad : str | None = None
    status: Literal["found" , "budget_exceeded"] 
    builds_used : int = 0
    tested_versions : dict[str , bool] = Field(default_factory=dict)


def bisected_versions(

    version : list[str],
    run_in_isolated_venv : Callable[[str],bool],
    max_builds : int = 10,
    tested_versions : dict[str,bool] = {}

)-> BisectResult:

    n = len(version)

    if(n<2):
        raise ValueError("Need at least two versions to bisect")

    low = 0
    high = n-1

    tested : dict[str, bool] = {version[0]: True, version[-1]: False}

    builds_used = 0

    last_good = ""
    first_bad = ""

    while low<high:

        if builds_used >= max_builds: break

        else:
            mid = (low + high) // 2

            result = run_in_isolated_venv(version[mid])

            if result.passed == True:
                tested[version[mid]] = True
                builds_used += 1
                low = mid + 1
                last_good = version[mid]
                

            else:  
                tested[version[mid]] = False
                builds_used += 1
                high = mid - 1
                first_bad = version[mid]



    if builds_used == max_builds:

         return BisectResult(
            last_good=last_good,
            first_bad=first_bad,
            status="budget_exceeded",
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



    


    





