"""Enum items that hold add-on icon ids must follow icon reloads."""

import importlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch


# ``test.py`` imports this as ``<addon>.tests.<name>``; strip ``.tests`` so
# ``__package__`` is the add-on's own module - needed by the relative imports.
if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]
from . import icons


addon = importlib.import_module(__package__)


class FakeIcons(dict):
    """Icon collection whose ids depend on the load they come from."""

    def __init__(self, generation):
        super().__init__()
        self.generation = generation

    def __getitem__(self, name):
        return SimpleNamespace(icon_id=self.generation * 1000 + len(name))


class TestAssetTypeIcons(unittest.TestCase):
    def printable_icon(self):
        ui_props = SimpleNamespace(down_up="SEARCH")
        items = addon.asset_type_callback(ui_props, None)
        return [item for item in items if item[0] == "PRINTABLE"][0][3]

    def test_reloaded_icons_refresh_the_cached_items(self):
        with patch.dict(icons.icon_collections, {"main": FakeIcons(1)}):
            with patch.object(icons, "icons_load_count", 1):
                first = self.printable_icon()
                self.assertEqual(self.printable_icon(), first)  # cached
            # The add-on registered again: new icon ids.
            icons.icon_collections["main"] = FakeIcons(2)
            with patch.object(icons, "icons_load_count", 2):
                second = self.printable_icon()
        self.assertNotEqual(second, first)
        self.assertEqual(second, FakeIcons(2)["asset_type_printable"].icon_id)


if __name__ == "__main__":
    unittest.main()
