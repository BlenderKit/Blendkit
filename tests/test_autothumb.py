# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
#
# ##### END GPL LICENSE BLOCK #####

import os
import unittest
from types import SimpleNamespace
from unittest import mock


# ``test.py`` imports this as ``<addon>.tests.<name>``; strip ``.tests`` so
# ``__package__`` is the add-on's own module - needed by the relative import
# and any ``bpy...addons[__package__]`` lookups below. Scanning ``addons`` for
# "blenderkit" is unreliable when several blenderkit* add-ons are enabled.
if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]
from . import autothumb


API_KEY = "thumbnailer-test-api-key-1234567890"


def _user_preferences(ignore_env=False):
    return SimpleNamespace(
        api_key=API_KEY,
        experimental_features=ignore_env,
        ignore_env_for_thumbnails=ignore_env,
    )


class TestThumbnailerArgs(unittest.TestCase):
    def test_args_end_with_datafile_and_module(self):
        # autothumb_model_bg.py and autothumb_material_bg.py read these two.
        args = autothumb.get_thumbnailer_args(
            "autothumb_model_bg.py", "thumbnailer.blend", "data.json"
        )
        self.assertEqual(args[-2:], ["data.json", autothumb.__package__])

    def test_args_leave_out_the_api_key(self):
        with mock.patch.object(autothumb.os, "environ", {}):
            env = autothumb.get_thumbnailer_env(_user_preferences())
        args = autothumb.get_thumbnailer_args(
            "autothumb_model_bg.py", "thumbnailer.blend", "data.json"
        )
        self.assertEqual(env[autothumb.THUMBNAILER_API_KEY_ENV], API_KEY)
        self.assertNotIn(API_KEY, args)


class TestThumbnailerEnv(unittest.TestCase):
    def test_env_has_user_scripts_and_api_key(self):
        with mock.patch.object(autothumb.os, "environ", {"PATH": "/bin"}):
            env = autothumb.get_thumbnailer_env(_user_preferences())
        self.assertEqual(env[autothumb.THUMBNAILER_API_KEY_ENV], API_KEY)
        self.assertEqual(env["PATH"], "/bin")
        self.assertIn("BLENDER_USER_SCRIPTS", env)

    def test_ignored_env_still_passes_api_key(self):
        with mock.patch.object(autothumb.os, "environ", {"PATH": "/bin"}):
            env = autothumb.get_thumbnailer_env(_user_preferences(ignore_env=True))
        self.assertEqual(
            env, {"PATH": "/bin", autothumb.THUMBNAILER_API_KEY_ENV: API_KEY}
        )

    def test_env_does_not_change_own_environment(self):
        own_env = {"PATH": "/bin"}
        with mock.patch.object(autothumb.os, "environ", own_env):
            autothumb.get_thumbnailer_env(_user_preferences(ignore_env=True))
        self.assertEqual(own_env, {"PATH": "/bin"})


if __name__ == "__main__":
    unittest.main()
