import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ..bl_ui_widgets import bl_ui_draw_op, bl_ui_widget


class _FakeWidget:
    def __init__(self, visible=True):
        self._is_visible = visible
        self.handle_event = Mock(return_value=False)


class _FakeDrawOperator:
    _get_visible_widgets = bl_ui_draw_op.BL_UI_OT_draw_operator._get_visible_widgets
    _invalidate_visible_widgets_cache = (
        bl_ui_draw_op.BL_UI_OT_draw_operator._invalidate_visible_widgets_cache
    )
    handle_widget_events = bl_ui_draw_op.BL_UI_OT_draw_operator.handle_widget_events

    def __init__(self, widgets):
        self.widgets = widgets
        self.panel = None
        self.button_size = 0
        self._visible_widgets_cache = None
        self._visible_widgets_key = None


class TestVisibleWidgetCache(unittest.TestCase):
    def test_filters_invisible_widgets_and_reuses_cache(self):
        first, hidden, last = _FakeWidget(), _FakeWidget(False), _FakeWidget()
        operator = _FakeDrawOperator([first, hidden, last])

        visible = operator._get_visible_widgets()

        self.assertEqual(visible, [first, last])
        self.assertIs(operator._get_visible_widgets(), visible)

    def test_cache_invalidates_when_list_is_appended_or_replaced(self):
        first = _FakeWidget()
        operator = _FakeDrawOperator([first])
        old_widgets = operator.widgets
        cached = operator._get_visible_widgets()

        appended = _FakeWidget()
        operator.widgets.append(appended)
        self.assertEqual(operator._get_visible_widgets(), [first, appended])
        self.assertIsNot(operator._get_visible_widgets(), cached)

        replacement = _FakeWidget(False)
        operator.widgets = [replacement]
        self.assertEqual(operator._get_visible_widgets(), [])
        self.assertEqual(old_widgets, [first, appended])

    def test_visibility_change_invalidates_cache(self):
        with (
            patch.object(bl_ui_widget.gpu.shader, "from_builtin", return_value=Mock()),
            patch.object(bl_ui_widget, "region_redraw"),
        ):
            widget = bl_ui_widget.BL_UI_Widget(0, 0, 10, 10)
        operator = _FakeDrawOperator([widget])
        cached = operator._get_visible_widgets()
        self.assertEqual(cached, [widget])

        widget.visible = False

        self.assertEqual(operator._get_visible_widgets(), [])
        self.assertIsNot(operator._get_visible_widgets(), cached)

    def test_handle_widget_events_skips_invisible_widgets(self):
        hidden = _FakeWidget(False)
        visible = _FakeWidget()
        operator = _FakeDrawOperator([hidden, visible])
        event = SimpleNamespace()

        handled = operator.handle_widget_events(event)

        self.assertFalse(handled)
        visible.handle_event.assert_called_once_with(event)
        hidden.handle_event.assert_not_called()
