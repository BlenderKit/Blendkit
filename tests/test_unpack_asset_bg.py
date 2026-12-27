import os
import types
import unittest


# ``test.py`` imports this as ``<addon>.tests.<name>``; strip ``.tests`` so the
# relative import below resolves against the add-on's own package.
if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]
from . import unpack_asset_bg


TEX_DIR = f"//textures{os.sep}"


def _image(name, filepath=""):
    return types.SimpleNamespace(name=name, filepath=filepath, packed_files=[])


class TestGetTextureFilepath(unittest.TestCase):
    """Unpacked textures always land inside the textures folder."""

    def _path(self, name, filepath=""):
        return unpack_asset_bg.get_texture_filepath(TEX_DIR, _image(name, filepath))

    def test_normal_image_name(self):
        self.assertEqual(self._path("wood.png"), os.path.join(TEX_DIR, "wood"))

    def test_normal_file_path(self):
        self.assertEqual(
            self._path("wood.png", "//old/wood_diffuse.png"),
            os.path.join(TEX_DIR, "wood_diffuse.png"),
        )

    def test_absolute_posix_image_name(self):
        self.assertEqual(self._path("/opt/x"), os.path.join(TEX_DIR, "x"))

    def test_windows_drive_image_name(self):
        self.assertEqual(self._path("C:\\x\\y"), os.path.join(TEX_DIR, "y"))

    def test_drive_without_folder_image_name(self):
        self.assertEqual(self._path("C:y"), os.path.join(TEX_DIR, "y"))

    def test_network_share_image_name(self):
        self.assertEqual(self._path("\\\\h\\s\\x"), os.path.join(TEX_DIR, "x"))

    def test_dot_dot_image_name(self):
        self.assertEqual(self._path(".."), os.path.join(TEX_DIR, "texture"))

    def test_dot_dot_file_path(self):
        self.assertEqual(
            self._path("wood.png", "//textures/.."),
            os.path.join(TEX_DIR, "texture"),
        )

    def test_windows_file_path(self):
        self.assertEqual(
            self._path("wood.png", "C:\\Users\\Public\\brew"),
            os.path.join(TEX_DIR, "brew"),
        )
