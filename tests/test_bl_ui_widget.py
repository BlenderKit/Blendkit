import unittest
from unittest.mock import Mock, patch

from ..bl_ui_widgets import bl_ui_widget


class TestWidgetVisibilityGeneration(unittest.TestCase):
    def setUp(self):
        saved = bl_ui_widget._widget_state_generation
        self.addCleanup(setattr, bl_ui_widget, "_widget_state_generation", saved)

    def create_widget(self):
        with (
            patch.object(bl_ui_widget.gpu.shader, "from_builtin", return_value=Mock()),
            patch.object(bl_ui_widget, "region_redraw"),
        ):
            return bl_ui_widget.BL_UI_Widget(0, 0, 10, 10)

    def test_visibility_and_active_setters_bump_generation_only_on_change(self):
        widget = self.create_widget()
        start = bl_ui_widget._widget_state_generation

        widget.visible = False
        self.assertEqual(bl_ui_widget._widget_state_generation, start + 1)
        widget.visible = False
        self.assertEqual(bl_ui_widget._widget_state_generation, start + 1)
        widget.active = False
        self.assertEqual(bl_ui_widget._widget_state_generation, start + 2)
        widget.active = False
        self.assertEqual(bl_ui_widget._widget_state_generation, start + 2)
