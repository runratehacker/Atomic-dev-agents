import os
import re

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

# Gets github repo url of the published package

def extract_github_repo(pypi_info: dict) -> tuple[str, str] | None:  

    """If hosted in github get the owner and repo url from Pypi package metadata"""

    urls: list[str] = []

    project_urls = pypi_info.get("project_urls") or {}

    if isinstance(project_urls, dict):

        for u in project_urls.values():            
            if u:
                urls.append(str(u))

    # old packages add the github url in the home page itself

    if pypi_info.get("home_page"):

        string = str(pypi_info["home_page"]) 
        urls.append(string)

    pattern = re.compile(r"github\.com/([^/\s]+)/([^/\s#?]+)")

    # From all the urls returned find the github url with the regex pattern

    for url in urls:

        match = pattern.search(url)

        # https://github.com/psf/requests.git
        # eg : group 1 = psf   group 2 = requests
        
        if match:
            owner = match.group(1)
            repo = match.group(2)
            repo = repo[:-4] if repo.endswith(".git") else repo

            return (owner, repo)

    return None

# If gihub url found get the release notes for that version

def fetch_release_notes(package_name: str, version: str) -> dict[str, str]:

    """Fetch release notes from the github repo"""

    pypi_url = f"https://pypi.org/pypi/{package_name}/json"

    pypi_resp = requests.get(pypi_url, timeout=15)
    pypi_resp.raise_for_status()

    info = pypi_resp.json().get("info", {})

    project_urls = info.get("project_urls") or {}

    changelog_url = ""

    if isinstance(project_urls, dict):

        for key, val in project_urls.items():

            if any(k in key.lower() for k in ("changelog", "release", "changes", "history")):

                changelog_url = str(val)
                break

    repo_info = extract_github_repo(info)

    repo_url = f"https://github.com/{repo_info[0]}/{repo_info[1]}" if repo_info else ""

    release_url = f"https://pypi.org/project/{package_name}/{version}/"

    release_notes = ""

    if repo_info:

        owner, repo = repo_info

        headers = {"Accept": "application/vnd.github+json"}
        gh_token = os.getenv("GH_TOKEN") or os.getenv("GITHUB_TOKEN")

        if gh_token:
            headers["Authorization"] = f"Bearer {gh_token}"

        # Most python repos tag releases as either "v1.2.3" or "1.2.3"

        for tag in (f"v{version}", version):

            # Get the release notes with the gh token

            gh_url = f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}"
            gh_resp = requests.get(gh_url, headers=headers, timeout=15)

            if gh_resp.status_code == 200:

                rel = gh_resp.json()
                release_url = rel.get("html_url") or release_url
                release_notes = (rel.get("body") or "")
                # Only the last 6000 chars are extracted - ( for llm context )
                release_notes = release_notes[:6000]
                break

    return {
        "package": package_name,
        "version": version,
        "repo_url": repo_url,
        "release_url": release_url,
        "changelog_url": changelog_url,
        "release_notes": release_notes,
    }


if __name__ == "__main__":

    print(get_versions("requests", '2.19.1' , '2.31.0'))
    notes = fetch_release_notes("requests", "2.31.0")
    print("Release URL:", notes["release_url"])
    print("Changelog URL:", notes["changelog_url"])
    print("Release Notes preview:", notes["release_notes"][:300])




