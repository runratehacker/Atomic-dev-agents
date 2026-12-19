import requests 

package_name = "requests"

url = f"https://pypi.org/pypi/{package_name}/json"

response = requests.get(url)

data = response.json()

all_versions = list(data["releases"].keys())

# print(all_versions)

def get_versions(package_name: str , curr_version : str , end_version : str) -> list[str]:

    url = f"https://pypi.org/pypi/{package_name}/json"

    response = requests.get(url)

    data = response.json() 
    all_versions = list(data["releases"].keys())

    start_index = all_versions.index(curr_version)
    end_index = all_versions.index(end_version)

    versions_after = all_versions[start_index:end_index]

    return versions_after

print(get_versions("requests", '2.19.1' , '2.2.1'))




