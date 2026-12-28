import unittest
from types import SimpleNamespace
from unittest import mock

import bpy


# ``test.py`` imports this as ``<addon>.tests.<name>``; strip ``.tests`` so
# ``__package__`` is the add-on's own module - needed by the relative import
# and any ``bpy...addons[__package__]`` lookups below. Scanning ``addons`` for
# "blenderkit" is unreliable when several blenderkit* add-ons are enabled.
if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]
from . import upload


class TestCheckTagsFormat(unittest.TestCase):
    def test_valid_tag(self):
        tags_string = "red"
        result, problematic_tags = upload.check_tags_format(tags_string)
        self.assertTrue(result)
        self.assertEqual(problematic_tags, [])

    def test_valid_tags1(self):
        tags_string = "a1b2c3,d4e5f6,cat,hexa_decimal,1968"
        result, problematic_tags = upload.check_tags_format(tags_string)
        self.assertTrue(result)
        self.assertEqual(problematic_tags, [])

    def test_valid_tags2(self):
        tags_string = "cat, dog, tree, huge_lol, 2019"
        result, problematic_tags = upload.check_tags_format(tags_string)
        self.assertTrue(result)
        self.assertEqual(problematic_tags, [])

    def test_empty_tag_string(self):
        """This is valid, because empty tag string is allowed for private assets."""
        tags_string = ""
        result, problematic_tags = upload.check_tags_format(tags_string)
        self.assertTrue(result)
        self.assertEqual(problematic_tags, [])

    def test_empty_tag1(self):
        tags_string = "a1b2c3,,d4e5f6"
        result, problematic_tags = upload.check_tags_format(tags_string)
        self.assertFalse(result)
        self.assertEqual(problematic_tags, [""])

    def test_empty_tag2(self):
        tags_string = "a1b2c3,d4e5f6, ,cat"
        result, problematic_tags = upload.check_tags_format(tags_string)
        self.assertFalse(result)
        self.assertEqual(problematic_tags, [""])

    def test_invalid_characters1(self):
        tags_string = "cat,Dog,Krteček,eagle"
        result, problematic_tags = upload.check_tags_format(tags_string)
        self.assertFalse(result)
        self.assertEqual(problematic_tags, ["Krteček"])

    def test_invalid_characters2(self):
        tags_string = "worm, black cat,eagle"
        result, problematic_tags = upload.check_tags_format(tags_string)
        self.assertFalse(result)
        self.assertEqual(problematic_tags, ["black cat"])

    def test_invalid_characters3(self):
        tags_string = "červená"
        result, problematic_tags = upload.check_tags_format(tags_string)
        self.assertFalse(result)
        self.assertEqual(problematic_tags, ["červená"])


class TestUploadSetWireThumbnail(unittest.TestCase):
    """The wireframe thumbnail belongs only to assets using model upload props."""

    def _upload_set(self, asset_type, props):
        operator = SimpleNamespace(
            asset_type=asset_type, reupload=False, main_file=False, report=mock.Mock()
        )
        with (
            mock.patch.object(upload, "bpy"),
            mock.patch.object(upload.os.path, "exists", return_value=True),
            mock.patch.object(upload.utils, "get_upload_props", return_value=props),
            mock.patch.object(upload.utils, "experimental_enabled", return_value=True),
            mock.patch.object(
                upload, "prepare_asset_data", return_value=(False, None, None)
            ) as prepare,
        ):
            upload.UploadOperator.execute(operator, None)
        return prepare.call_args.kwargs["upload_set"]

    def test_scene_without_wire_thumbnail_property(self):
        props = bpy.context.scene.blenderkit
        self.assertFalse(hasattr(props, "wire_thumbnail"))
        props = SimpleNamespace(report="", upload_state="")
        self.assertNotIn("wire_thumbnail", self._upload_set("SCENE", props))

    def test_model_and_printable_include_wire_thumbnail(self):
        for asset_type in ("MODEL", "PRINTABLE"):
            with self.subTest(asset_type=asset_type):
                props = SimpleNamespace(
                    report="",
                    upload_state="",
                    photo_thumbnail="",
                    wire_thumbnail="wire.jpg",
                )
                self.assertIn("wire_thumbnail", self._upload_set(asset_type, props))


class TestGetUploadData(unittest.TestCase):
    def test_upload_data_leaves_out_the_api_key(self):
        # upload_data is sent to the Client and written by Dry Run to data.json;
        # nothing reads a key from it, the Client sends the key itself.
        _, upload_data = upload.get_upload_data(asset_type="SCENE")
        self.assertNotIn("token", upload_data)
