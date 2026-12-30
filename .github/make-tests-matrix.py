"""Print the Blender versions to test as GitHub Actions outputs.

The newest patch of every minor version comes first, from the newest Blender to the
oldest. The first patches of Blender 4.0+ and the daily builds follow. These extra
versions are not required: a failed download only gives a warning.
"""

import json
import re
import sys
from urllib import request


RELEASES_URL = "https://download.blender.org/release/"
DAILY_URL = "https://builder.blender.org/download/daily/"
OLDEST_TESTED = (3, 0)
FIRST_PATCH_SINCE = (4, 0)

# Used when the list of releases cannot be downloaded.
KNOWN_RELEASES = [
    "3.0.1",
    "3.1.2",
    "3.2.2",
    "3.3.21",
    "3.4.1",
    "3.5.1",
    "3.6.23",
    "4.0.2",
    "4.1.1",
    "4.2.23",
    "4.3.2",
    "4.4.3",
    "4.5.18",
    "5.0.1",
    "5.1.2",
    "5.2.6",
    "5.3.1",
]


def parse(version: str) -> tuple[int, ...]:
    """Convert "5.3.1" to (5, 3, 1)."""
    return tuple(int(part) for part in version.split("."))


def fetch(url: str) -> str:
    """Download a page, or return an empty string and print a warning."""
    try:
        with request.urlopen(url, timeout=30) as response:
            return response.read().decode("utf-8")
    except OSError as e:
        print(f"::warning::Could not read {url}: {e}", file=sys.stderr)
        return ""


def get_latest_patches() -> list[str]:
    """Get the newest patch of every tested minor version, newest first."""
    latest = {parse(version)[:2]: version for version in KNOWN_RELEASES}
    for x_y in re.findall(r'href="Blender(\d+\.\d+)/"', fetch(RELEASES_URL)):
        minor = parse(x_y)
        if minor < OLDEST_TESTED:
            continue
        page = fetch(f"{RELEASES_URL}Blender{x_y}/")
        found = re.findall(r'href="blender-(\d+\.\d+\.\d+)-linux-x64\.tar\.xz"', page)
        if minor in latest:
            found.append(latest[minor])
        if found:
            latest[minor] = max(found, key=parse)
    return sorted(latest.values(), key=parse, reverse=True)


def release_job(version: str, required: bool) -> dict:
    """Describe the test of a released version."""
    x_y = ".".join(version.split(".")[:2])
    return {
        "version": version,
        "version_x_y": x_y,
        "sha": "released",
        "download_url": f"{RELEASES_URL}Blender{x_y}/blender-{version}-linux-x64.tar.xz",
        "required": required,
    }


def get_daily_jobs(released: set[str]) -> list[dict]:
    """Describe the tests of daily builds which are not released yet."""
    jobs = {}
    for url, full_version, x_y, sha in re.findall(
        r"(https://cdn\.builder\.blender\.org/download/daily/blender-"
        r"(([4-9]\.\d+)\.\d+-\w+)\+[^\s\"<>]{1,8}\.(\w{12})-linux\.x86_64-release\.tar\.xz)",
        fetch(DAILY_URL),
    ):
        version = full_version.removesuffix("-stable")
        if version not in released:
            jobs.setdefault(
                version,
                {
                    "version": version,
                    "version_x_y": x_y,
                    "sha": sha,
                    "download_url": url,
                    "required": False,
                },
            )
    return list(jobs.values())


def make_jobs() -> list[dict]:
    """Describe all tests in the order in which they should start."""
    latest = get_latest_patches()
    first = [
        f"{major}.{minor}.0"
        for major, minor, patch in map(parse, latest)
        if (major, minor) >= FIRST_PATCH_SINCE and patch != 0
    ]
    return (
        [release_job(version, required=True) for version in latest]
        + [release_job(version, required=False) for version in first]
        + get_daily_jobs({*latest, *first})
    )


def newest_of_each_major(jobs: list[dict]) -> list[dict]:
    """Pick the newest required version of every major one."""
    newest = {}
    for job in jobs:
        if job["required"]:
            newest.setdefault(job["version"].split(".")[0], job)
    return list(newest.values())


if __name__ == "__main__":
    all_jobs = make_jobs()
    print(f"matrix={json.dumps({'include': all_jobs})}")
    # A small selection for bk_client, which tests on more Linux distributions.
    print(f"matrix_small={json.dumps({'include': newest_of_each_major(all_jobs)})}")
