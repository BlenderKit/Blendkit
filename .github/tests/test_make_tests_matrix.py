"""Tests of the list of Blender versions used by CI."""

import importlib.util
import unittest
from pathlib import Path
from unittest import mock


SCRIPT = Path(__file__).parents[1] / "make-tests-matrix.py"
spec = importlib.util.spec_from_file_location("make_tests_matrix", SCRIPT)
matrix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(matrix)

DAILY = "https://cdn.builder.blender.org/download/daily/blender-{}-linux.x86_64-release.tar.xz"


class MakeJobsTests(unittest.TestCase):
    def make_jobs(self, pages):
        with mock.patch.object(matrix, "fetch", lambda url: pages.get(url, "")):
            return matrix.make_jobs()

    def test_latest_patches_go_first(self):
        jobs = self.make_jobs(
            {
                matrix.RELEASES_URL: '<a href="Blender2.93/"><a href="Blender5.10/">',
                f"{matrix.RELEASES_URL}Blender5.10/": (
                    '<a href="blender-5.10.9-linux-x64.tar.xz">'
                    '<a href="blender-5.10.10-linux-x64.tar.xz">'
                    '<a href="blender-5.10.11-windows-x64.zip">'
                ),
            }
        )
        required = [job["version"] for job in jobs if job["required"]]
        self.assertEqual(required[:3], ["5.10.10", "5.3.1", "5.2.6"])
        self.assertEqual(required[-1], "3.0.1")
        self.assertEqual([job["version"] for job in jobs][: len(required)], required)
        others = [job["version"] for job in jobs[len(required) :]]
        self.assertEqual(others[:2], ["5.10.0", "5.3.0"])
        self.assertEqual(others[-1], "4.0.0")

    def test_known_releases_are_used_offline(self):
        required = [job["version"] for job in self.make_jobs({}) if job["required"]]
        self.assertEqual(required, matrix.KNOWN_RELEASES[::-1])

    def test_daily_builds_are_optional_and_not_repeated(self):
        page = " ".join(
            DAILY.format(name)
            for name in (
                "5.3.1-stable+v53.6dba84d904e6",
                "5.4.0-alpha+main.0123456789ab",
                "5.4.0-alpha+main.0123456789ab",
            )
        )
        jobs = self.make_jobs({matrix.DAILY_URL: page})
        self.assertEqual([j["version"] for j in jobs].count("5.3.1"), 1)
        daily = [job for job in jobs if job["sha"] != "released"]
        self.assertEqual([job["version"] for job in daily], ["5.4.0-alpha"])
        self.assertFalse(daily[0]["required"])

    def test_small_matrix(self):
        jobs = matrix.newest_of_each_major(self.make_jobs({}))
        self.assertEqual([j["version"] for j in jobs], ["5.3.1", "4.5.18", "3.6.23"])


if __name__ == "__main__":
    unittest.main()
