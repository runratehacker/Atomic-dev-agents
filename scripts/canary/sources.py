import requests 
from packaging.version import InvalidVersion, Version

# print(all_versions)

def get_versions(package_name: str , curr_version : str , end_version : str) -> list[str]:

    url = f"https://pypi.org/pypi/{package_name}/json"

    response = requests.get(url)

    data = response.json() 

    all_versions : list[str] = []

    for ver , files in data["releases"].items():
        
        if not files or all(f.get("yanked", False) for f in files):
            continue

        try: 
            v = Version(ver)

        except InvalidVersion:
            continue

        if v.is_prerelease or v.is_devrelease:
            continue

        all_versions.append(ver)
    

    all_versions.sort(key=Version)

    start_index = all_versions.index(curr_version)
    end_index = all_versions.index(end_version)

    versions_after = all_versions[start_index:end_index + 1]

    return versions_after


if __name__ == "__main__":

    print(get_versions("requests", '2.19.1' , '2.31.0'))




