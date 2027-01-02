# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
# #
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
# #
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
# #
# ##### END GPL LICENSE BLOCK #####

import unittest
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock, patch

import bpy


# ``test.py`` imports this as ``<addon>.tests.<name>``; strip ``.tests`` so
# ``__package__`` is the add-on's own module - needed by the relative imports
# and any ``bpy...addons[__package__]`` lookups below. Scanning ``addons`` for
# "blenderkit" is unreliable when several blenderkit* add-ons are enabled.
if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]
from . import persistent_preferences
from .asset_bar import asset_bar_op


class _FakeWidget:
    """Hashable widget stand-in. SimpleNamespace defines __eq__ and is therefore
    unhashable, but _apply_widget_context does set-membership tests on widgets.
    """

    def __init__(self, x=0, y=0):
        self.x = x
        self.y = y
        self.context = None
        self.update = Mock()


class TestBadgeTooltip(unittest.TestCase):
    def test_tooltip_fits_viewport_and_only_hides_for_its_target(self):
        context = Mock()
        context.region = Mock()
        first = SimpleNamespace(x_screen=195, y_screen=90, height=10)
        other = SimpleNamespace(x_screen=0, y_screen=0, height=10)
        with (
            patch.object(asset_bar_op.bpy, "context", context),
            patch.object(asset_bar_op.gpu.shader, "from_builtin"),
            patch.object(asset_bar_op.BL_UI_Widget, "_ensure_panel_batch"),
            patch.object(
                asset_bar_op.ui_bgl,
                "get_text_size",
                side_effect=lambda font, text, size: (len(text) * 8, size),
            ),
        ):
            tooltip = asset_bar_op.BL_UI_Tooltip()
            tooltip.init(context)
            tooltip.show_for(first, "2 variants - click to choose", 200, 100, 14)
            self.assertTrue(tooltip.visible)
            self.assertFalse(tooltip.active)
            self.assertTrue(tooltip.background)
            self.assertTrue(tooltip.text.endswith("..."))
            self.assertGreaterEqual(tooltip.x, tooltip.background_padding[0])
            self.assertLessEqual(
                tooltip.x + tooltip.width + tooltip.background_padding[0], 200
            )
            self.assertGreaterEqual(tooltip.y, tooltip.background_padding[1])
            self.assertLessEqual(
                tooltip.y + tooltip.height + tooltip.background_padding[1], 100
            )
            tooltip.hide_for(other)
            self.assertTrue(tooltip.visible)
            tooltip.hide_for(first)
            self.assertFalse(tooltip.visible)
            self.assertIsNone(tooltip.target)

    def test_badge_hover_uses_reusable_tooltip(self):
        tooltip = Mock()
        area = SimpleNamespace(height=800)
        region = SimpleNamespace(width=1000)
        operator = SimpleNamespace(
            _resize_dragging=False,
            _current_area_region=Mock(return_value=(area, region)),
            badge_tooltip=tooltip,
        )
        badge = SimpleNamespace(tooltip_text="2 variants - click to choose")
        with patch.object(asset_bar_op.ui_bgl, "get_ui_scale", return_value=1):
            asset_bar_op.BlenderKitAssetBarOperator.show_badge_tooltip(operator, badge)
        tooltip.show_for.assert_called_once_with(
            badge, "2 variants - click to choose", 1000, 800, 14
        )
        asset_bar_op.BlenderKitAssetBarOperator.hide_badge_tooltip(operator, badge)
        tooltip.hide_for.assert_called_once_with(badge)

    def test_smooth_scrolling_hides_badge_tooltip(self):
        tooltip = Mock(visible=True)
        operator = SimpleNamespace(
            badge_tooltip=tooltip,
            _update_grid_draw_offset=Mock(),
            _update_scroll_indicator=Mock(),
            _safe_tag_redraw=Mock(),
        )
        asset_bar_op.BlenderKitAssetBarOperator._smooth_scroll_redraw(operator)
        tooltip.hide.assert_called_once()


class TestTooltipPriceLayout(unittest.TestCase):
    def test_asset_name_wraps_above_author_price_and_rating(self):
        widget = lambda: Mock()
        owner = SimpleNamespace(
            tooltip_base_size_pixels=512,
            bottom_panel_fraction=0.23,
            _tooltip_available_height=800,
            active_index=0,
            _tooltip_asset_data={"assetType": "addon"},
            _tooltip_name_text="A longer asset name with enough words to fill the first line and wrap cleanly",
            _tooltip_price_texts=("", "From $5.94"),
            tooltip_panel=widget(),
            tooltip_image=widget(),
            tooltip_image_help=widget(),
            gravatar_image=widget(),
            authors_name=widget(),
            asset_name=widget(),
            tooltip_dark_panel=widget(),
            quality_label=widget(),
            quality_star=widget(),
            multi_price_label=widget(),
            version_warning=widget(),
            comments=widget(),
        )
        owner.multi_price_label.background_padding = (4, 4)
        context = SimpleNamespace(region=SimpleNamespace(height=800))
        bpy_context = SimpleNamespace(
            window_manager=SimpleNamespace(
                blenderkitUI=SimpleNamespace(asset_type="ADDON")
            )
        )
        with (
            patch.object(asset_bar_op.bpy, "context", bpy_context),
            patch.object(asset_bar_op.ui_bgl, "get_ui_scale", return_value=1),
            patch.object(
                asset_bar_op.search,
                "get_search_results",
                return_value=[{"assetType": "author"}],
            ),
        ):
            asset_bar_op.BlenderKitAssetBarOperator.update_tooltip_size(owner, context)
            asset_bar_op.BlenderKitAssetBarOperator.update_tooltip_layout(
                owner, context
            )

        self.assertEqual(len(owner._tooltip_name_lines), 2)
        self.assertEqual(" ".join(owner._tooltip_name_lines), owner._tooltip_name_text)
        self.assertTrue(owner.asset_name.multiline)
        self.assertFalse(owner._is_author_tooltip)
        self.assertEqual(
            owner.asset_name.width, owner.tooltip_width - 2 * owner.tooltip_margin
        )
        for line in owner._tooltip_name_lines:
            self.assertLessEqual(
                asset_bar_op.ui_bgl.get_text_size(1, line, owner.asset_name_text_size)[
                    0
                ],
                owner.asset_name.width,
            )
        name_top = owner.asset_name.set_location.call_args.args[1]
        name_bottom = name_top + owner.asset_name.height + owner.asset_name.row_height
        avatar_top = owner.gravatar_image.set_location.call_args.args[1]
        price_top = owner.multi_price_label.set_location.call_args.args[1]
        rating_top = owner.quality_star.set_location.call_args.args[1]
        author_top = owner.authors_name.set_location.call_args.args[1]
        self.assertGreaterEqual(avatar_top, name_bottom)
        self.assertGreaterEqual(price_top, name_bottom)
        self.assertGreaterEqual(rating_top, price_top + owner.asset_name_text_size)
        self.assertGreaterEqual(author_top, name_bottom)
        self.assertGreater(
            owner.tooltip_info_height, int(owner.tooltip_image_height * 0.18)
        )
        self.assertLessEqual(owner.tooltip_height, 800)
        owner.version_warning.set_location.assert_called_with(
            owner.tooltip_margin,
            owner.tooltip_height + owner.tooltip_margin + owner.author_text_size,
        )

    def test_long_name_uses_available_width_without_character_truncation(self):
        name = "A descriptive name longer than thirty characters"
        lines = asset_bar_op.tooltip_name_lines(name, 512, 16)
        self.assertEqual(lines, [name])

    def test_long_unbroken_name_is_bounded_and_ellipsized(self):
        name = "First " + "LongVariantName" * 20 + "Ending"
        lines = asset_bar_op.tooltip_name_lines(name, 200, 16)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("First"))
        self.assertIn("...", lines[1])
        self.assertTrue(lines[1].endswith("Ending"))
        for line in lines:
            self.assertLessEqual(asset_bar_op.ui_bgl.get_text_size(1, line, 16)[0], 200)

    def test_long_name_preserves_final_word_after_middle_ellipsis(self):
        name = "Beginning " + "many descriptive words " * 12 + "[Ultimate]"
        lines = asset_bar_op.tooltip_name_lines(name, 200, 16)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("Beginning"))
        self.assertIn("...", lines[1])
        self.assertTrue(lines[1].endswith("[Ultimate]"))
        for line in lines:
            self.assertLessEqual(asset_bar_op.ui_bgl.get_text_size(1, line, 16)[0], 200)

    def test_screenshot_summary_fits_without_losing_text(self):
        summary = "3 variants | Free available | From $5.94"
        left, right, size = asset_bar_op.fit_tooltip_prices("", summary, 340, 16)
        self.assertEqual(right, summary)
        self.assertLessEqual(
            asset_bar_op.ui_bgl.get_text_size(1, left + right, size)[0], 340
        )

    def test_prices_preserve_text_with_rounded_font_metrics(self):
        def measure(font, text, size):
            return len(text) * ((size + 1) // 2 + 1), size

        with patch.object(asset_bar_op.ui_bgl, "get_text_size", side_effect=measure):
            for a, b, width in (
                ("", "3 variants | Free available | From $5.94", 340),
                (" $5 ", " $9 ", 75),
            ):
                with self.subTest(a=a, b=b, width=width):
                    left, right, size = asset_bar_op.fit_tooltip_prices(a, b, width, 16)
                    self.assertEqual((left, right), (a, b))
                    used = measure(1, left, size)[0] + measure(1, right, size)[0]
                    if left and right:
                        used += 4
                    self.assertLessEqual(used, width)

    def test_price_segments_fit_before_author_image(self):
        measure = lambda font, text, size: (len(text) * size, size)
        with patch.object(asset_bar_op.ui_bgl, "get_text_size", side_effect=measure):
            for a, b, width in (
                ("", "3 variants | Free available | From $5.94", 250),
                (" $34.85 ", " ($41.00) ", 90),
                ("Very long " * 20, "Original price " * 20, 40),
                ("", "", 0),
            ):
                with self.subTest(a=a, b=b, width=width):
                    left, right, size = asset_bar_op.fit_tooltip_prices(a, b, width, 16)
                    used = (len(left) + len(right)) * size
                    if left and right:
                        used += 4
                    self.assertLessEqual(used, width)

    def test_layout_reserves_author_image_and_restores_price_on_resize(self):
        widget = lambda: Mock()
        owner = SimpleNamespace(
            tooltip_width=400,
            tooltip_height=480,
            tooltip_image_height=400,
            tooltip_info_height=80,
            tooltip_margin=8,
            gravatar_size=64,
            asset_name_text_size=20,
            author_text_size=16,
            _is_author_tooltip=False,
            _tooltip_price_texts=("", "3 variants | Free available | From $5.94"),
            tooltip_panel=widget(),
            tooltip_image=widget(),
            tooltip_image_help=widget(),
            gravatar_image=widget(),
            authors_name=widget(),
            asset_name=widget(),
            tooltip_dark_panel=widget(),
            quality_label=widget(),
            quality_star=widget(),
            multi_price_label=widget(),
        )
        owner.multi_price_label.background_padding = (4, 4)
        measure = lambda font, text, size: (len(text) * size, size)
        with patch.object(asset_bar_op.ui_bgl, "get_text_size", side_effect=measure):
            asset_bar_op.BlenderKitAssetBarOperator.update_tooltip_layout(owner, None)
            self.assertEqual(owner.multi_price_label.width, 308)
            self.assertLess(
                owner.multi_price_label.width + owner.tooltip_margin,
                owner.tooltip_width - owner.gravatar_size - owner.tooltip_margin,
            )
            owner.tooltip_width = 1400
            asset_bar_op.BlenderKitAssetBarOperator.update_tooltip_layout(owner, None)
        self.assertEqual(owner.multi_price_label.text_b, owner._tooltip_price_texts[1])
        self.assertEqual(owner.multi_price_label.text_size, 20)

    def test_free_variant_has_price_label(self):
        asset = {
            "assetType": "addon",
            "structure": "variant",
            "displayName": "Free",
            "author": {"id": "1"},
            "isFree": True,
            "isForSale": False,
        }
        with (
            patch.dict(asset_bar_op.global_vars.BKIT_AUTHORS, {}, clear=True),
            patch.object(
                asset_bar_op.utils, "profile_is_validator", return_value=False
            ),
        ):
            asset_bar_op.get_tooltip_data(asset)
        self.assertEqual(asset["tooltip_data"]["base_price_text"], " Free ")
        self.assertEqual(
            asset["tooltip_data"]["base_price_bg_color"],
            asset_bar_op.colors.GREEN_PRICE,
        )


class TestAssetBarValidationIcon(unittest.TestCase):
    def test_draft_is_displayed_for_validators(self):
        button = SimpleNamespace(validation_icon=Mock(visible=False))
        with (
            patch.object(asset_bar_op.utils, "profile_is_validator", return_value=True),
            patch.dict(asset_bar_op.global_vars.RATINGS, {}, clear=True),
        ):
            asset_bar_op.BlenderKitAssetBarOperator.update_validation_icon(
                SimpleNamespace(),
                button,
                {"id": "draft-asset", "verificationStatus": "draft"},
            )

        self.assertTrue(button.validation_icon.visible)
        button.validation_icon.set_image.assert_called_once_with(
            asset_bar_op.paths.get_addon_thumbnail_path("vs_draft.png")
        )

    def test_validated_assets_keep_rating_indicator_behavior(self):
        for rating, visible in (
            (None, True),
            (SimpleNamespace(quality=None), True),
            (SimpleNamespace(quality=5), False),
        ):
            with self.subTest(rating=rating):
                button = SimpleNamespace(validation_icon=Mock(visible=True))
                with (
                    patch.object(
                        asset_bar_op.utils, "profile_is_validator", return_value=True
                    ),
                    patch.dict(
                        asset_bar_op.global_vars.RATINGS, {"asset": rating}, clear=True
                    ),
                ):
                    asset_bar_op.BlenderKitAssetBarOperator.update_validation_icon(
                        SimpleNamespace(),
                        button,
                        {"id": "asset", "verificationStatus": "validated"},
                    )
                self.assertEqual(button.validation_icon.visible, visible)


class TestAssetBarVersionBadge(unittest.TestCase):
    def create_button(self):
        return SimpleNamespace(
            _grid_positioned=True,
            button_index=0,
            asset_index=0,
            visible=True,
            set_location=Mock(),
            validation_icon=Mock(visible=True),
            version_warning_icon=Mock(visible=True),
            bookmark_button=Mock(visible=True),
            author_button=Mock(visible=True),
            price_badge=Mock(visible=True, height=10, width=20),
            progress_bar=Mock(visible=True),
            red_alert=Mock(visible=True),
        )

    def create_operator(self, button):
        operator = SimpleNamespace(
            asset_buttons=[button],
            scroll_offset=0,
            button_size=100,
            button_margin=4,
            icon_size=24,
            validation_icon_margin=3,
            update_validation_icon=Mock(),
            update_bookmark_icon=Mock(),
            update_progress_bar=Mock(),
            _update_manufacturer_data=Mock(),
            show_badge_tooltip=Mock(),
            hide_badge_tooltip=Mock(),
            badge_tooltip=Mock(),
        )
        operator.style_count_badge = partial(
            asset_bar_op.BlenderKitAssetBarOperator.style_count_badge, operator
        )
        operator.reset_collection_corner = partial(
            asset_bar_op.BlenderKitAssetBarOperator.reset_collection_corner, operator
        )
        return operator

    def test_badge_initialized_with_image_size_and_grid_clipping(self):
        operator = self.create_operator(None)
        operator.validation_icons = []
        operator.version_warning_icons = []
        operator.bookmark_buttons = []
        operator.author_buttons = []
        operator.price_badges = []
        operator.progress_bars = []
        operator.red_alerts = []
        operator.thumb_size = 92
        operator.button_bg_color = (0.2, 0.2, 0.2, 1.0)
        for name in (
            "drag_drop_asset",
            "asset_menu",
            "enter_button",
            "exit_button",
            "handle_key_input",
            "bookmark_asset",
            "show_author_profile",
        ):
            setattr(operator, name, Mock())
        validation_icon = Mock()
        warning_icon = Mock()
        with (
            patch.object(asset_bar_op, "BL_UI_Button"),
            patch.object(
                asset_bar_op,
                "BL_UI_Image",
                side_effect=[validation_icon, warning_icon],
            ) as image_widget,
            patch.object(asset_bar_op, "BL_UI_Widget"),
        ):
            button = asset_bar_op.BlenderKitAssetBarOperator.asset_button_init(
                operator, 10, 20, 0
            )
        self.assertIs(button.version_warning_icon, warning_icon)
        self.assertEqual(operator.version_warning_icons, [warning_icon])
        image_widget.assert_any_call(17, 89, 0, 0)
        warning_icon.set_image_size.assert_called_once_with((24, 24))
        warning_icon.set_image.assert_called_once_with(
            asset_bar_op.paths.get_addon_thumbnail_path("version_warning.png")
        )
        self.assertFalse(warning_icon.visible)
        self.assertTrue(warning_icon._is_grid_widget)

    def update_button(self, operator, asset_data, *, thumb_loaded=True):
        version_check = asset_bar_op.utils.asset_from_newer_blender_version
        with (
            patch.object(
                asset_bar_op.search,
                "get_active_history_step",
                return_value={"search_results": [asset_data]},
            ),
            patch.object(asset_bar_op, "set_thumb_check", return_value=thumb_loaded),
            patch.object(
                asset_bar_op.utils, "profile_is_validator", return_value=False
            ),
            patch.object(
                asset_bar_op.utils,
                "asset_from_newer_blender_version",
                side_effect=lambda data: version_check(data, (4, 1, 2)),
            ),
        ):
            asset_bar_op.BlenderKitAssetBarOperator.update_buttons(operator)

    def test_badge_tracks_newer_versions_and_clears_on_slot_reuse(self):
        button = self.create_button()
        operator = self.create_operator(button)
        for version, icon_name in (
            ("5.0.0", "version_warning.png"),
            ("4.2.0", None),
            ("5.1.0", "version_warning.png"),
            ("4.1.3", None),
            ("4.1.2", None),
            ("4.1.1", None),
            ("4.0.99", None),
            ("3.99.99", None),
            ("4.2", None),
            ("4", None),
        ):
            with self.subTest(version=version):
                button.version_warning_icon.set_image.reset_mock()
                asset_data = {"assetType": "model", "sourceAppVersion": version}
                self.update_button(operator, asset_data)
                self.assertEqual(
                    button.version_warning_icon.visible, icon_name is not None
                )
                button.version_warning_icon.set_image.assert_not_called()
                self.assertTrue(button.validation_icon.visible)
                self.assertTrue(button.bookmark_button.visible)

    def test_authors_addons_and_placeholders_do_not_show_badge(self):
        for asset_data in (
            {"assetType": "author"},
            {"assetType": "addon", "sourceAppVersion": "99.0.0"},
            {"placeholder": True},
        ):
            with self.subTest(asset_data=asset_data):
                button = self.create_button()
                self.update_button(self.create_operator(button), asset_data)
                self.assertFalse(button.version_warning_icon.visible)

    def test_badge_hidden_while_thumbnail_loads_and_restored_when_ready(self):
        button = self.create_button()
        operator = self.create_operator(button)
        asset_data = {"assetType": "material", "sourceAppVersion": "5.0.0"}
        self.update_button(operator, asset_data, thumb_loaded=False)
        self.assertFalse(button.version_warning_icon.visible)
        self.update_button(operator, asset_data, thumb_loaded=True)
        self.assertTrue(button.version_warning_icon.visible)

    def test_incompatible_addon_is_marked_and_clears_on_slot_reuse(self):
        button = self.create_button()
        operator = self.create_operator(button)
        asset = {
            "assetType": "addon",
            "dictParameters": {"blenderVersionMin": "4.2", "blenderVersionMax": "5.3"},
        }
        with patch.object(
            asset_bar_op.utils,
            "bpy",
            SimpleNamespace(app=SimpleNamespace(version=(5, 3, 0))),
        ):
            self.update_button(operator, asset)
            self.assertTrue(button.red_alert.visible)
            self.assertTrue(button.version_warning_icon.visible)
            self.update_button(operator, asset, thumb_loaded=False)
            self.assertFalse(button.red_alert.visible)
            self.assertFalse(button.version_warning_icon.visible)
            self.update_button(operator, asset)
            self.assertTrue(button.red_alert.visible)
            self.assertTrue(button.version_warning_icon.visible)
            asset["dictParameters"]["blenderVersionMax"] = "5.4"
            self.update_button(operator, asset)
            self.assertFalse(button.red_alert.visible)
            self.assertFalse(button.version_warning_icon.visible)

    def test_variant_count_excludes_private_and_clears_on_slot_reuse(self):
        button = self.create_button()
        operator = self.create_operator(button)
        operator.show_variant_picker = Mock()
        operator.show_author_profile = Mock()
        operator.enter_button = Mock()
        operator.exit_button = Mock()
        parent = {
            "assetType": "addon",
            "variants": [
                {"id": "free"},
                {"id": "pro"},
                {"id": "private", "isPrivate": True},
            ],
        }
        self.update_button(operator, parent)
        self.assertTrue(button.author_button.visible)
        self.assertEqual(button.author_button.text, "2")
        self.assertEqual(
            button.author_button.tooltip_text, "2 variants - click to choose"
        )
        button.author_button.set_mouse_enter.assert_called_with(
            operator.show_badge_tooltip
        )
        button.author_button.set_mouse_exit.assert_called_with(
            operator.hide_badge_tooltip
        )
        button.author_button.set_mouse_down.assert_called_with(
            operator.show_variant_picker
        )
        self.update_button(operator, parent, thumb_loaded=False)
        self.assertFalse(button.author_button.visible)
        self.update_button(
            operator, {"assetType": "model", "sourceAppVersion": "4.1.2"}
        )
        self.assertFalse(button.author_button.visible)
        self.update_button(operator, {"assetType": "author"})
        self.assertTrue(button.author_button.visible)
        self.assertEqual(button.author_button.text, "")
        button.author_button.set_mouse_down.assert_called_with(
            operator.show_author_profile
        )
        button.author_button.set_mouse_enter.assert_called_with(None)
        button.author_button.set_mouse_exit.assert_called_with(None)

    def test_variant_badge_tooltip_is_invalidated_on_slot_reuse(self):
        button = self.create_button()
        operator = self.create_operator(button)
        operator.show_variant_picker = Mock()
        operator.show_author_profile = Mock()
        first = {"id": "first", "assetType": "addon", "variants": [{"id": "free"}]}
        second = {"id": "second", "assetType": "addon", "variants": [{"id": "pro"}]}
        self.update_button(operator, first)
        self.assertEqual(
            button.author_button.tooltip_text, "1 variant - click to choose"
        )
        operator.badge_tooltip.reset_mock()
        self.update_button(operator, first)
        operator.badge_tooltip.hide_for.assert_not_called()
        self.update_button(operator, second)
        operator.badge_tooltip.hide_for.assert_called_with(button.author_button)

    def test_variant_badge_hover_does_not_trigger_asset_hover_handlers(self):
        for asset_data in (
            None,
            {"assetType": "author"},
            {"assetType": "model", "sourceAppVersion": "4.1.2"},
            {"placeholder": True},
        ):
            with self.subTest(asset_data=asset_data):
                button = self.create_button()
                with patch.object(asset_bar_op.gpu.shader, "from_builtin"):
                    button.author_button = asset_bar_op.BL_UI_Button(0, 0, 24, 24)
                operator = self.create_operator(button)
                operator.show_variant_picker = Mock()
                operator.show_author_profile = Mock()
                operator.enter_button = Mock()
                operator.exit_button = Mock()
                self.update_button(
                    operator, {"assetType": "addon", "variants": [{"id": "free"}]}
                )
                if asset_data is not None:
                    self.update_button(operator, asset_data)

                button.author_button.call_mouse_enter()
                button.author_button.call_mouse_exit()

                operator.enter_button.assert_not_called()
                operator.exit_button.assert_not_called()
                if asset_data is None:
                    operator.show_badge_tooltip.assert_called_once_with(
                        button.author_button
                    )
                    operator.hide_badge_tooltip.assert_called_once_with(
                        button.author_button
                    )
                else:
                    operator.show_badge_tooltip.assert_not_called()
                    operator.hide_badge_tooltip.assert_not_called()
                if asset_data is not None:
                    self.assertEqual(button.author_button.text, "")
                    self.assertFalse(button.author_button._variant_badge)

    def test_badge_position_and_visibility_after_reassigning_slot(self):
        button = self.create_button()
        operator = self.create_operator(button)
        asset_bar_op.BlenderKitAssetBarOperator._position_single_button(
            operator, button, 10, 20, 1, 2
        )
        button.version_warning_icon.set_location.assert_called_once_with(17, 89)
        self.assertFalse(button.version_warning_icon.visible)
        self.assertTrue(button.visible)

    def test_out_of_range_slot_hides_badge(self):
        button = self.create_button()
        operator = self.create_operator(button)
        asset_bar_op.BlenderKitAssetBarOperator._position_single_button(
            operator, button, 10, 20, 2, 2
        )
        self.assertFalse(button.version_warning_icon.visible)
        self.assertFalse(button.visible)

    def test_update_hides_badge_after_scroll_past_results(self):
        button = self.create_button()
        operator = self.create_operator(button)
        operator.scroll_offset = 1
        self.update_button(
            operator, {"assetType": "model", "sourceAppVersion": "5.0.0"}
        )
        self.assertFalse(button.version_warning_icon.visible)
        self.assertFalse(button.visible)


class TestAssetBarScrollUpdate(unittest.TestCase):
    def test_scroll_update_ignores_missing_search_results(self):
        dummy = SimpleNamespace(
            hide_tooltip=Mock(),
            button_scroll_down=SimpleNamespace(visible=True),
            button_scroll_up=SimpleNamespace(visible=True),
            _scroll_animating=False,
            scroll_phase=0.0,
            _update_grid_draw_offset=Mock(),
        )

        with patch.object(
            asset_bar_op.search,
            "get_active_history_step",
            return_value={"search_results": None, "search_results_orig": None},
        ):
            asset_bar_op.BlenderKitAssetBarOperator.scroll_update(dummy, always=True)

        dummy.hide_tooltip.assert_called_once_with()
        self.assertFalse(dummy.button_scroll_down.visible)
        self.assertFalse(dummy.button_scroll_up.visible)

    def test_scroll_update_after_failed_search_without_original_results(self):
        dummy = SimpleNamespace(
            hide_tooltip=Mock(),
            button_scroll_down=SimpleNamespace(visible=True),
            button_scroll_up=SimpleNamespace(visible=True),
            _scroll_animating=False,
            scroll_phase=0.0,
            _update_grid_draw_offset=Mock(),
            _aligned_max_offset=Mock(return_value=0),
            _update_scroll_indicator=Mock(),
            search_more=Mock(),
            update_buttons=Mock(),
            scroll_offset=5,
            last_scroll_offset=5,
            wcount=4,
            hcount=1,
        )
        with patch.object(
            asset_bar_op.search,
            "get_active_history_step",
            return_value={"search_results": [], "search_failed": True},
        ):
            asset_bar_op.BlenderKitAssetBarOperator.scroll_update(dummy, always=True)

        self.assertEqual(dummy.scroll_offset, 0)
        self.assertFalse(dummy.button_scroll_down.visible)
        self.assertFalse(dummy.button_scroll_up.visible)
        dummy.search_more.assert_not_called()
        dummy.update_buttons.assert_called_once_with()

    def test_scroll_update_prefetches_using_server_count(self):
        dummy = SimpleNamespace(
            hide_tooltip=Mock(),
            button_scroll_down=SimpleNamespace(visible=True),
            button_scroll_up=SimpleNamespace(visible=False),
            _scroll_animating=False,
            scroll_phase=0.0,
            _update_grid_draw_offset=Mock(),
            _aligned_max_offset=Mock(side_effect=lambda total: max(0, total - 4)),
            _update_scroll_indicator=Mock(),
            search_more=Mock(),
            update_buttons=Mock(),
            scroll_offset=0,
            last_scroll_offset=-1,
            wcount=4,
            hcount=1,
        )
        with patch.object(
            asset_bar_op.search,
            "get_active_history_step",
            return_value={
                "search_results": [{}] * 4,
                "search_results_orig": {"count": 10},
            },
        ):
            asset_bar_op.BlenderKitAssetBarOperator.scroll_update(dummy, always=True)

        dummy.search_more.assert_called_once_with()
        self.assertFalse(dummy.button_scroll_down.visible)
        self.assertTrue(dummy.button_scroll_up.visible)
        dummy.update_buttons.assert_called_once_with()

    def test_disabled_smooth_scroll_uses_immediate_wheel_scrolling(self):
        prefs = SimpleNamespace(smooth_scroll=False)
        addon = SimpleNamespace(preferences=prefs)
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(addons={asset_bar_op._ADDON_PACKAGE: addon})
            )
        )
        redraw = Mock()
        dummy = SimpleNamespace(
            panel=SimpleNamespace(is_in_rect=Mock(return_value=True)),
            mouse_x=10,
            mouse_y=20,
            hcount=1,
            wcount=1,
            _trackpad_axis_vertical=False,
            scroll_phase=0.0,
            _scroll_velocity=0.0,
            _scroll_animating=False,
            _scroll_travel_dir=0,
            scroll_offset=2,
            scroll_update=Mock(),
        )
        dummy._smooth_scroll_enabled = (
            asset_bar_op.BlenderKitAssetBarOperator._smooth_scroll_enabled.__get__(
                dummy
            )
        )
        context = SimpleNamespace(region=SimpleNamespace(tag_redraw=redraw))
        event = SimpleNamespace(type="WHEELDOWNMOUSE")

        with (
            patch.object(asset_bar_op, "bpy", fake_bpy),
            patch.object(asset_bar_op, "SMOOTH_SCROLL_SUPPORTED", True),
        ):
            handled = asset_bar_op.BlenderKitAssetBarOperator._handle_scroll_event(
                dummy, context, event
            )

        self.assertTrue(handled)
        self.assertEqual(dummy.scroll_offset, 3)
        dummy.scroll_update.assert_called_once_with()
        redraw.assert_called_once_with()


class TestAssetBarPositioning(unittest.TestCase):
    def create_drag_panel(self, *, drag_enabled=False, is_drag=False):
        return SimpleNamespace(
            drag_enabled=drag_enabled,
            is_drag=is_drag,
            x_screen=0,
            y_screen=0,
            width=100,
            height=50,
            widgets=[],
            child_widget_focused=Mock(return_value=False),
            get_area_height=Mock(return_value=100),
            is_in_rect=Mock(return_value=True),
            update=Mock(),
            layout_widgets=Mock(),
        )

    def test_drag_panel_mouse_down_ignored_when_drag_disabled(self):
        panel = self.create_drag_panel(drag_enabled=False)

        handled = asset_bar_op.BL_UI_Drag_Panel.mouse_down(panel, 10, 10)

        self.assertFalse(handled)
        self.assertFalse(panel.is_drag)

    def test_drag_panel_mouse_move_ignored_when_drag_disabled(self):
        panel = self.create_drag_panel(drag_enabled=False, is_drag=True)

        asset_bar_op.BL_UI_Drag_Panel.mouse_move(panel, 10, 10)

        panel.update.assert_not_called()
        panel.layout_widgets.assert_not_called()

    def test_drag_panel_mouse_down_starts_drag_when_enabled(self):
        panel = self.create_drag_panel(drag_enabled=True)
        panel.is_in_rect = Mock(return_value=True)

        handled = asset_bar_op.BL_UI_Drag_Panel.mouse_down(panel, 50, 130)

        self.assertTrue(handled)
        self.assertTrue(panel.is_drag)

    def test_drag_panel_mouse_down_ignored_outside_panel(self):
        panel = self.create_drag_panel(drag_enabled=True)
        panel.is_in_rect = Mock(return_value=False)

        handled = asset_bar_op.BL_UI_Drag_Panel.mouse_down(panel, 50, 130)

        self.assertFalse(handled)
        self.assertFalse(panel.is_drag)

    def test_drag_panel_mouse_move_drags_when_dragging(self):
        panel = self.create_drag_panel(drag_enabled=True, is_drag=True)

        asset_bar_op.BL_UI_Drag_Panel.mouse_move(panel, 60, 70)

        panel.update.assert_called_once()
        panel.layout_widgets.assert_called_once()

    def test_child_widget_focused_ignores_widget_not_under_cursor(self):
        panel = self.create_drag_panel()
        panel.widgets = [SimpleNamespace(is_in_rect=lambda x, y: False)]

        focused = asset_bar_op.BL_UI_Drag_Panel.child_widget_focused(panel, 40, 40)

        self.assertFalse(focused)


class TestAssetBarInvoke(unittest.TestCase):
    def setUp(self):
        operator_patch = patch.object(asset_bar_op, "asset_bar_operator", None)
        operator_patch.start()
        self.addCleanup(operator_patch.stop)

    def create_context(self):
        ui_props = SimpleNamespace(assetbar_on=False, turn_off=False)
        return SimpleNamespace(
            area=SimpleNamespace(),
            window_manager=SimpleNamespace(blenderkitUI=ui_props),
            window=SimpleNamespace(),
        )

    def create_operator(self):
        return SimpleNamespace(
            instances=[],
            keep_running=True,
            bar_x=10,
            bar_y=20,
            panel=SimpleNamespace(set_location=Mock()),
            on_init=Mock(),
            check_new_search_results=Mock(),
            setup_widgets=Mock(),
            set_element_images=Mock(),
            position_and_hide_buttons=Mock(),
            hide_tooltip=Mock(),
            scroll_update=Mock(),
            _save_and_hide_overlays=Mock(),
        )

    def test_initial_search_is_marked_before_layout_init(self):
        history_step = {}
        context = self.create_context()
        dummy = self.create_operator()

        with (
            patch.object(asset_bar_op.search, "get_search_results", return_value=None),
            patch.object(
                asset_bar_op.search,
                "get_active_history_step",
                return_value=history_step,
            ),
            patch.object(asset_bar_op.search, "search") as mocked_search,
        ):
            result = asset_bar_op.BlenderKitAssetBarOperator.on_invoke(
                dummy, context, object()
            )

        self.assertTrue(result)
        self.assertTrue(history_step["is_searching"])
        mocked_search.assert_called_once_with()
        dummy.on_init.assert_called_once_with(context)
        self.assertIs(asset_bar_op.asset_bar_operator, dummy)
        self.assertTrue(context.window_manager.blenderkitUI.assetbar_on)
        self.assertEqual(dummy.instances, [dummy])

    def test_failed_layout_does_not_publish_removed_operator(self):
        for failing_step in ("setup_widgets", "scroll_update"):
            with self.subTest(failing_step=failing_step):
                context = self.create_context()
                dummy = self.create_operator()
                getattr(dummy, failing_step).side_effect = KeyError("draft")
                with (
                    patch.object(
                        asset_bar_op.search, "get_search_results", return_value=[{}]
                    ),
                    self.assertRaisesRegex(KeyError, "draft"),
                ):
                    asset_bar_op.BlenderKitAssetBarOperator.on_invoke(
                        dummy, context, object()
                    )

                self.assertIsNone(asset_bar_op.asset_bar_operator)
                self.assertFalse(context.window_manager.blenderkitUI.assetbar_on)
                self.assertEqual(dummy.instances, [])

    def test_missing_window_or_area_cancels_before_initialization(self):
        for missing_context in ("window", "area"):
            with self.subTest(missing_context=missing_context):
                context = self.create_context()
                setattr(context, missing_context, None)
                dummy = SimpleNamespace(on_invoke=Mock(return_value=True))

                result = asset_bar_op.asset_bar_invoke(dummy, context, object())

                self.assertEqual(result, {"CANCELLED"})
                dummy.on_invoke.assert_not_called()


class TestAssetBarResizeHelpers(unittest.TestCase):
    def test_reset_resize_state_clears_resize_tracking(self):
        dummy = SimpleNamespace(
            _requested_rows_override=4,
            _resize_dragging=True,
            _resize_cursor_modal_active=True,
            _resize_drag_start_rows=7,
            _resize_drag_start_y=55,
        )

        asset_bar_op.BlenderKitAssetBarOperator._reset_resize_state(dummy)

        self.assertIsNone(dummy._requested_rows_override)
        self.assertFalse(dummy._resize_dragging)
        self.assertFalse(dummy._resize_cursor_modal_active)
        self.assertEqual(dummy._resize_drag_start_rows, 1)
        self.assertEqual(dummy._resize_drag_start_y, 0)

    def test_set_resize_hover_cursor_updates_cursor_when_not_dragging(self):
        window = Mock()
        dummy = SimpleNamespace(
            _resize_dragging=False,
            _cursor_window=Mock(return_value=window),
        )

        asset_bar_op.BlenderKitAssetBarOperator.set_resize_hover_cursor(dummy)

        window.cursor_set.assert_called_once_with(asset_bar_op.ASSETBAR_RESIZE_CURSOR)

    def test_set_resize_hover_cursor_ignores_dragging(self):
        window = Mock()
        dummy = SimpleNamespace(
            _resize_dragging=True,
            _cursor_window=Mock(return_value=window),
        )

        asset_bar_op.BlenderKitAssetBarOperator.set_resize_hover_cursor(dummy)

        window.cursor_set.assert_not_called()

    def test_set_resize_drag_cursor_enables_modal_cursor(self):
        window = Mock()
        dummy = SimpleNamespace(
            _resize_cursor_modal_active=False,
            _cursor_window=Mock(return_value=window),
        )

        asset_bar_op.BlenderKitAssetBarOperator.set_resize_drag_cursor(dummy)

        window.cursor_modal_set.assert_called_once_with(
            asset_bar_op.ASSETBAR_RESIZE_CURSOR
        )
        self.assertTrue(dummy._resize_cursor_modal_active)

    def test_restore_resize_cursor_restores_modal_cursor(self):
        window = Mock()
        dummy = SimpleNamespace(
            _resize_cursor_modal_active=True,
            _resize_dragging=False,
            _cursor_window=Mock(return_value=window),
        )

        asset_bar_op.BlenderKitAssetBarOperator.restore_resize_cursor(
            dummy, hovering=True
        )

        window.cursor_modal_restore.assert_called_once_with()
        window.cursor_set.assert_called_once_with(asset_bar_op.ASSETBAR_RESIZE_CURSOR)
        self.assertFalse(dummy._resize_cursor_modal_active)

    def test_update_expand_button_icon_uses_up_arrow_when_expanded(self):
        preferences = SimpleNamespace(assetbar_expanded=True)
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(
                    addons={__package__: SimpleNamespace(preferences=preferences)}
                )
            )
        )
        dummy = SimpleNamespace(button_expand=SimpleNamespace(text=""))

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            asset_bar_op.BlenderKitAssetBarOperator.update_expand_button_icon(dummy)

        self.assertEqual(dummy.button_expand.text, "▲")

    def test_update_expand_button_icon_uses_down_arrow_when_collapsed(self):
        preferences = SimpleNamespace(assetbar_expanded=False)
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(
                    addons={__package__: SimpleNamespace(preferences=preferences)}
                )
            )
        )
        dummy = SimpleNamespace(button_expand=SimpleNamespace(text=""))

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            asset_bar_op.BlenderKitAssetBarOperator.update_expand_button_icon(dummy)

        self.assertEqual(dummy.button_expand.text, "▼")

    def test_update_assetbar_layout_positions_toggle_button_and_enables_resize_edge(
        self,
    ):
        dummy = SimpleNamespace(
            scroll_update=Mock(),
            position_and_hide_buttons=Mock(),
            update_buttons=Mock(),
            button_close=SimpleNamespace(set_location=Mock()),
            other_button_size=40,
            bar_width=320,
            wcount=1,
            resize_edge_height=10,
            bar_height=180,
            button_expand=SimpleNamespace(set_location=Mock(), visible=False),
            button_scroll_up=SimpleNamespace(set_location=Mock()),
            resize_handle=SimpleNamespace(
                width=0,
                height=0,
                visible=False,
                set_location=Mock(),
            ),
            panel=SimpleNamespace(
                width=0,
                height=0,
                set_location=Mock(),
            ),
            tab_area_bg=SimpleNamespace(width=0),
            bar_x=12,
            bar_y=34,
            position_manufacturer_buttons=Mock(),
        )

        with patch.object(
            asset_bar_op.search,
            "get_active_history_step",
            return_value={"search_results": [{"id": 1}, {"id": 2}]},
        ):
            asset_bar_op.BlenderKitAssetBarOperator.update_assetbar_layout(
                dummy, context=object()
            )

        dummy.scroll_update.assert_called_once_with(
            always=True,
            update_visible_buttons=False,
        )
        dummy.button_expand.set_location.assert_called_once_with(280, 180)
        self.assertTrue(dummy.button_expand.visible)
        self.assertTrue(dummy.resize_handle.visible)
        self.assertEqual(dummy.resize_handle.width, 280)
        self.assertEqual(dummy.resize_handle.height, 10)
        dummy.resize_handle.set_location.assert_called_once_with(0, 180)

    def test_toggle_expand_delegates_to_toggle_assetbar_rows(self):
        dummy = SimpleNamespace(toggle_assetbar_rows=Mock())

        asset_bar_op.BlenderKitAssetBarOperator.toggle_expand(dummy, widget=object())

        dummy.toggle_assetbar_rows.assert_called_once_with()

    def test_begin_resize_drag_hides_tooltip_and_marks_dragging(self):
        dummy = SimpleNamespace(
            _resize_dragging=False,
            hide_tooltip=Mock(),
        )

        asset_bar_op.BlenderKitAssetBarOperator.begin_resize_drag(dummy)

        self.assertTrue(dummy._resize_dragging)
        dummy.hide_tooltip.assert_called_once_with()

    def test_end_resize_drag_restores_cursor(self):
        dummy = SimpleNamespace(
            _resize_dragging=True,
            restore_resize_cursor=Mock(),
        )

        asset_bar_op.BlenderKitAssetBarOperator.end_resize_drag(dummy, hovering=False)

        self.assertFalse(dummy._resize_dragging)
        dummy.restore_resize_cursor.assert_called_once_with(hovering=False)

    def test_on_resize_drag_begin_captures_row_state_and_starts_drag(self):
        dummy = SimpleNamespace(
            _resize_drag_start_rows=1,
            _resize_drag_start_y=0,
            get_requested_assetbar_rows=Mock(return_value=4),
            begin_resize_drag=Mock(),
            set_resize_drag_cursor=Mock(),
        )

        asset_bar_op.BlenderKitAssetBarOperator.on_resize_drag_begin(
            dummy,
            handle=object(),
            start_y=140,
        )

        self.assertEqual(dummy._resize_drag_start_rows, 4)
        self.assertEqual(dummy._resize_drag_start_y, 140)
        dummy.begin_resize_drag.assert_called_once_with()
        dummy.set_resize_drag_cursor.assert_called_once_with()

    def test_on_resize_drag_update_previews_rows_from_drag(self):
        dummy = SimpleNamespace(
            _get_resize_rows_from_mouse_y=Mock(return_value=6),
            preview_assetbar_rows=Mock(),
        )

        asset_bar_op.BlenderKitAssetBarOperator.on_resize_drag_update(
            dummy,
            handle=object(),
            y=110,
        )

        dummy._get_resize_rows_from_mouse_y.assert_called_once_with(110)
        dummy.preview_assetbar_rows.assert_called_once_with(6)

    def test_on_resize_drag_end_applies_rows_and_restores_cursor_state(self):
        dummy = SimpleNamespace(
            _get_resize_rows_from_mouse_y=Mock(return_value=5),
            apply_assetbar_rows=Mock(),
            end_resize_drag=Mock(),
        )

        asset_bar_op.BlenderKitAssetBarOperator.on_resize_drag_end(
            dummy,
            handle=object(),
            y=100,
            hovering=True,
        )

        dummy._get_resize_rows_from_mouse_y.assert_called_once_with(100)
        dummy.apply_assetbar_rows.assert_called_once_with(5)
        dummy.end_resize_drag.assert_called_once_with(hovering=True)

    def test_on_resize_handle_click_toggles_rows(self):
        dummy = SimpleNamespace(
            toggle_assetbar_rows=Mock(),
            restore_resize_cursor=Mock(),
        )

        asset_bar_op.BlenderKitAssetBarOperator.on_resize_handle_click(
            dummy,
            handle=object(),
        )

        dummy.toggle_assetbar_rows.assert_called_once_with()
        dummy.restore_resize_cursor.assert_called_once_with(hovering=True)

    def test_preview_assetbar_rows_refreshes_layout_for_changed_rows(self):
        context = object()
        dummy = SimpleNamespace(
            _requested_rows_override=None,
            clamp_assetbar_rows=Mock(return_value=6),
            get_requested_assetbar_rows=Mock(return_value=4),
            _current_layout_context=Mock(return_value=context),
            _refresh_layout=Mock(),
            _redraw_tracked_regions=Mock(),
        )

        asset_bar_op.BlenderKitAssetBarOperator.preview_assetbar_rows(dummy, 9)

        self.assertEqual(dummy._requested_rows_override, 6)
        dummy._refresh_layout.assert_called_once_with(context)
        dummy._redraw_tracked_regions.assert_called_once_with()

    def test_preview_assetbar_rows_skips_refresh_for_same_rows(self):
        dummy = SimpleNamespace(
            _requested_rows_override=None,
            clamp_assetbar_rows=Mock(return_value=4),
            get_requested_assetbar_rows=Mock(return_value=4),
            _current_layout_context=Mock(),
            _refresh_layout=Mock(),
            _redraw_tracked_regions=Mock(),
        )

        asset_bar_op.BlenderKitAssetBarOperator.preview_assetbar_rows(dummy, 4)

        self.assertIsNone(dummy._requested_rows_override)
        dummy._refresh_layout.assert_not_called()
        dummy._redraw_tracked_regions.assert_not_called()

    def test_apply_assetbar_rows_updates_preferences_and_refreshes_layout(self):
        preferences = SimpleNamespace(
            maximized_assetbar_rows=2,
            assetbar_expanded=False,
        )
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(
                    addons={__package__: SimpleNamespace(preferences=preferences)}
                )
            )
        )
        context = object()
        dummy = SimpleNamespace(
            _requested_rows_override=9,
            clamp_assetbar_rows=Mock(return_value=5),
            _current_layout_context=Mock(return_value=context),
            _refresh_layout=Mock(),
            update_expand_button_icon=Mock(),
            _redraw_tracked_regions=Mock(),
        )

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            asset_bar_op.BlenderKitAssetBarOperator.apply_assetbar_rows(dummy, 7)

        self.assertIsNone(dummy._requested_rows_override)
        self.assertEqual(preferences.maximized_assetbar_rows, 5)
        self.assertTrue(preferences.assetbar_expanded)
        dummy._refresh_layout.assert_called_once_with(context)
        dummy.update_expand_button_icon.assert_called_once_with()
        dummy._redraw_tracked_regions.assert_called_once_with()

    def test_apply_assetbar_rows_keeps_expanded_rows_when_collapsing(self):
        preferences = SimpleNamespace(
            maximized_assetbar_rows=5,
            assetbar_expanded=True,
        )
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(
                    addons={__package__: SimpleNamespace(preferences=preferences)}
                )
            )
        )
        context = object()
        dummy = SimpleNamespace(
            _requested_rows_override=3,
            clamp_assetbar_rows=Mock(return_value=1),
            _current_layout_context=Mock(return_value=context),
            _refresh_layout=Mock(),
            update_expand_button_icon=Mock(),
            _redraw_tracked_regions=Mock(),
        )

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            asset_bar_op.BlenderKitAssetBarOperator.apply_assetbar_rows(dummy, 1)

        self.assertIsNone(dummy._requested_rows_override)
        self.assertEqual(preferences.maximized_assetbar_rows, 5)
        self.assertFalse(preferences.assetbar_expanded)
        dummy._refresh_layout.assert_called_once_with(context)
        dummy.update_expand_button_icon.assert_called_once_with()

    def test_apply_assetbar_rows_raises_collapsed_floor_to_two(self):
        # Collapsing while the saved expanded size is below two must bump the
        # remembered size up to two, so a later re-expand restores a usable bar
        # instead of a single row.
        preferences = SimpleNamespace(
            maximized_assetbar_rows=1,
            assetbar_expanded=True,
        )
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(
                    addons={__package__: SimpleNamespace(preferences=preferences)}
                )
            )
        )
        context = object()
        dummy = SimpleNamespace(
            _requested_rows_override=None,
            clamp_assetbar_rows=Mock(return_value=1),
            _current_layout_context=Mock(return_value=context),
            _refresh_layout=Mock(),
            update_expand_button_icon=Mock(),
            _redraw_tracked_regions=Mock(),
        )

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            asset_bar_op.BlenderKitAssetBarOperator.apply_assetbar_rows(dummy, 1)

        self.assertEqual(preferences.maximized_assetbar_rows, 2)
        self.assertFalse(preferences.assetbar_expanded)

    def test_get_requested_assetbar_rows_returns_one_when_collapsed(self):
        preferences = SimpleNamespace(
            maximized_assetbar_rows=6,
            assetbar_expanded=False,
        )
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(
                    addons={__package__: SimpleNamespace(preferences=preferences)}
                )
            )
        )
        dummy = SimpleNamespace(
            _requested_rows_override=None,
            clamp_assetbar_rows=Mock(side_effect=lambda rows: rows),
            get_expanded_assetbar_rows=Mock(return_value=6),
        )

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            rows = asset_bar_op.BlenderKitAssetBarOperator.get_requested_assetbar_rows(
                dummy
            )

        self.assertEqual(rows, 1)
        dummy.get_expanded_assetbar_rows.assert_not_called()

    def test_toggle_assetbar_rows_collapses_when_expanded(self):
        preferences = SimpleNamespace(assetbar_expanded=True)
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(
                    addons={__package__: SimpleNamespace(preferences=preferences)}
                )
            )
        )
        dummy = SimpleNamespace(
            apply_assetbar_rows=Mock(),
            get_expanded_assetbar_rows=Mock(return_value=4),
        )

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            asset_bar_op.BlenderKitAssetBarOperator.toggle_assetbar_rows(dummy)

        dummy.apply_assetbar_rows.assert_called_once_with(1)

    def test_toggle_assetbar_rows_expands_to_saved_rows_when_collapsed(self):
        preferences = SimpleNamespace(assetbar_expanded=False)
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(
                    addons={__package__: SimpleNamespace(preferences=preferences)}
                )
            )
        )
        dummy = SimpleNamespace(
            apply_assetbar_rows=Mock(),
            get_expanded_assetbar_rows=Mock(return_value=4),
        )

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            asset_bar_op.BlenderKitAssetBarOperator.toggle_assetbar_rows(dummy)

        dummy.apply_assetbar_rows.assert_called_once_with(4)

    def test_enter_button_ignores_tooltip_updates_while_resizing(self):
        widget = SimpleNamespace(button_index=0)
        dummy = SimpleNamespace(
            _resize_dragging=True,
            scroll_offset=0,
            search_results_count=10,
            active_index=-1,
            show_tooltip=Mock(),
        )

        asset_bar_op.BlenderKitAssetBarOperator.enter_button(dummy, widget)

        self.assertEqual(dummy.active_index, -1)
        dummy.show_tooltip.assert_not_called()

    def test_exit_button_ignores_tooltip_cleanup_while_resizing(self):
        widget = SimpleNamespace(
            button_index=2,
            bookmark_button=SimpleNamespace(asset_index=None),
            author_button=SimpleNamespace(asset_index=None),
        )
        dummy = SimpleNamespace(
            _resize_dragging=True,
            scroll_offset=0,
            active_index=2,
            draw_tooltip=True,
            hide_tooltip=Mock(),
            update_bookmark_icon=Mock(),
        )

        asset_bar_op.BlenderKitAssetBarOperator.exit_button(dummy, widget)

        self.assertTrue(dummy.draw_tooltip)
        self.assertEqual(dummy.active_index, 2)
        dummy.hide_tooltip.assert_not_called()

    def test_resolve_layout_rows_uses_override_preview(self):
        dummy = SimpleNamespace(_requested_rows_override=4)
        prefs = SimpleNamespace(assetbar_expanded=False, maximized_assetbar_rows=9)

        result = asset_bar_op.BlenderKitAssetBarOperator._resolve_layout_rows(
            dummy, prefs
        )

        self.assertEqual(result, (True, 4))

    def test_resolve_layout_rows_override_collapsed_floors_to_two(self):
        dummy = SimpleNamespace(_requested_rows_override=1)
        prefs = SimpleNamespace(assetbar_expanded=True, maximized_assetbar_rows=9)

        result = asset_bar_op.BlenderKitAssetBarOperator._resolve_layout_rows(
            dummy, prefs
        )

        self.assertEqual(result, (False, 2))

    def test_resolve_layout_rows_falls_back_to_preferences(self):
        dummy = SimpleNamespace(_requested_rows_override=None)
        prefs = SimpleNamespace(assetbar_expanded=True, maximized_assetbar_rows=5)

        result = asset_bar_op.BlenderKitAssetBarOperator._resolve_layout_rows(
            dummy, prefs
        )

        self.assertEqual(result, (True, 5))

    def test_clamp_assetbar_rows_bounds_to_height_limit(self):
        dummy = SimpleNamespace(_get_height_limited_rows=Mock(return_value=6))
        clamp = asset_bar_op.BlenderKitAssetBarOperator.clamp_assetbar_rows

        self.assertEqual(clamp(dummy, 10), 6)  # capped to the height limit
        self.assertEqual(clamp(dummy, 0), 1)  # never below one row
        self.assertEqual(clamp(dummy, 4), 4)  # passed through

    def test_get_expanded_assetbar_rows_clamps_saved_row_count(self):
        prefs = SimpleNamespace(maximized_assetbar_rows=5)
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(
                    addons={__package__: SimpleNamespace(preferences=prefs)}
                )
            )
        )
        dummy = SimpleNamespace(clamp_assetbar_rows=Mock(side_effect=lambda r: r))

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            rows = asset_bar_op.BlenderKitAssetBarOperator.get_expanded_assetbar_rows(
                dummy
            )

        dummy.clamp_assetbar_rows.assert_called_once_with(5)
        self.assertEqual(rows, 5)

    def test_get_assetbar_rows_from_drag_converts_distance_to_rows(self):
        dummy = SimpleNamespace(
            button_size=50, clamp_assetbar_rows=Mock(side_effect=lambda r: r)
        )
        from_drag = asset_bar_op.BlenderKitAssetBarOperator.get_assetbar_rows_from_drag

        # drag the bottom edge down 100px (200 -> 100) at 50px/row => +2 rows
        self.assertEqual(from_drag(dummy, 3, 200, 100), 5)

    def test_get_assetbar_rows_from_drag_falls_back_without_button_size(self):
        dummy = SimpleNamespace(
            button_size=0, clamp_assetbar_rows=Mock(side_effect=lambda r: r)
        )
        from_drag = asset_bar_op.BlenderKitAssetBarOperator.get_assetbar_rows_from_drag

        self.assertEqual(from_drag(dummy, 3, 200, 100), 3)

    def test_get_resize_rows_from_mouse_y_uses_drag_start_state(self):
        dummy = SimpleNamespace(
            _resize_drag_start_rows=3,
            _resize_drag_start_y=200,
            get_assetbar_rows_from_drag=Mock(return_value=5),
        )

        rows = asset_bar_op.BlenderKitAssetBarOperator._get_resize_rows_from_mouse_y(
            dummy, 100
        )

        dummy.get_assetbar_rows_from_drag.assert_called_once_with(3, 200, 100)
        self.assertEqual(rows, 5)

    def test_get_requested_assetbar_rows_uses_live_override(self):
        dummy = SimpleNamespace(
            _requested_rows_override=4, clamp_assetbar_rows=Mock(return_value=4)
        )

        rows = asset_bar_op.BlenderKitAssetBarOperator.get_requested_assetbar_rows(
            dummy
        )

        dummy.clamp_assetbar_rows.assert_called_once_with(4)
        self.assertEqual(rows, 4)

    def test_get_requested_assetbar_rows_expands_when_expanded(self):
        prefs = SimpleNamespace(assetbar_expanded=True)
        fake_bpy = SimpleNamespace(
            context=SimpleNamespace(
                preferences=SimpleNamespace(
                    addons={__package__: SimpleNamespace(preferences=prefs)}
                )
            )
        )
        dummy = SimpleNamespace(
            _requested_rows_override=None,
            get_expanded_assetbar_rows=Mock(return_value=6),
        )

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            rows = asset_bar_op.BlenderKitAssetBarOperator.get_requested_assetbar_rows(
                dummy
            )

        dummy.get_expanded_assetbar_rows.assert_called_once_with()
        self.assertEqual(rows, 6)

    def test_on_resize_handle_enter_sets_hover_cursor(self):
        dummy = SimpleNamespace(
            _resize_dragging=False,
            set_resize_hover_cursor=Mock(),
            restore_resize_cursor=Mock(),
        )

        asset_bar_op.BlenderKitAssetBarOperator.on_resize_handle_enter(dummy, None)

        dummy.set_resize_hover_cursor.assert_called_once_with()
        dummy.restore_resize_cursor.assert_not_called()

    def test_on_resize_handle_exit_restores_cursor(self):
        dummy = SimpleNamespace(
            _resize_dragging=False,
            set_resize_hover_cursor=Mock(),
            restore_resize_cursor=Mock(),
        )

        asset_bar_op.BlenderKitAssetBarOperator.on_resize_handle_exit(dummy, None)

        dummy.restore_resize_cursor.assert_called_once_with()
        dummy.set_resize_hover_cursor.assert_not_called()

    def test_on_resize_handle_enter_ignored_while_dragging(self):
        dummy = SimpleNamespace(
            _resize_dragging=True,
            set_resize_hover_cursor=Mock(),
            restore_resize_cursor=Mock(),
        )

        asset_bar_op.BlenderKitAssetBarOperator.on_resize_handle_enter(dummy, None)

        dummy.set_resize_hover_cursor.assert_not_called()
        dummy.restore_resize_cursor.assert_not_called()

    def test_restore_resize_cursor_sets_default_when_not_hovering(self):
        window = Mock()
        dummy = SimpleNamespace(
            _resize_cursor_modal_active=False,
            _resize_dragging=False,
            _cursor_window=Mock(return_value=window),
        )

        asset_bar_op.BlenderKitAssetBarOperator.restore_resize_cursor(dummy)

        window.cursor_modal_restore.assert_not_called()
        window.cursor_set.assert_called_once_with("DEFAULT")

    def test_resize_cursor_helpers_noop_without_window(self):
        dummy = SimpleNamespace(
            _resize_dragging=False, _cursor_window=Mock(return_value=None)
        )
        op = asset_bar_op.BlenderKitAssetBarOperator

        # None window must short-circuit each cursor helper without raising.
        op.set_resize_hover_cursor(dummy)
        op.set_resize_drag_cursor(dummy)
        op.restore_resize_cursor(dummy)

        self.assertEqual(dummy._cursor_window.call_count, 3)

    def test_event_window_coords_returns_mouse_position(self):
        event = SimpleNamespace(mouse_x=12, mouse_y=34)

        coords = asset_bar_op.BlenderKitAssetBarOperator._event_window_coords(
            None, event
        )

        self.assertEqual(coords, (12, 34))

    def test_event_window_coords_none_without_mouse_attrs(self):
        coords = asset_bar_op.BlenderKitAssetBarOperator._event_window_coords(
            None, SimpleNamespace()
        )

        self.assertEqual(coords, (None, None))

    def test_get_height_limited_rows_caps_rows_by_region_height(self):
        context = SimpleNamespace(region=SimpleNamespace(height=500))
        dummy = SimpleNamespace(
            button_size=50,
            bar_y=20,
            assetbar_margin=10,
            other_button_size=30,
            _get_row_limit=Mock(return_value=20),
        )

        rows = asset_bar_op.BlenderKitAssetBarOperator._get_height_limited_rows(
            dummy, context
        )

        # available = 500 - 20 - 2*10 - 30 = 430; floor(430 / 50) = 8 rows fit,
        # which caps below the 20-row visible limit.
        self.assertEqual(rows, 8)

    def test_get_height_limited_rows_falls_back_to_row_limit_without_region(self):
        dummy = SimpleNamespace(
            button_size=50,
            _override_context=None,
            _get_row_limit=Mock(return_value=6),
            _current_layout_context=Mock(return_value=SimpleNamespace(region=None)),
        )

        rows = asset_bar_op.BlenderKitAssetBarOperator._get_height_limited_rows(dummy)

        dummy._current_layout_context.assert_called_once_with()
        self.assertEqual(rows, 6)

    def test_cursor_window_prefers_active_context_window(self):
        window = object()
        fake_bpy = SimpleNamespace(context=SimpleNamespace(window=window))

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            result = asset_bar_op.BlenderKitAssetBarOperator._cursor_window(
                SimpleNamespace()
            )

        self.assertIs(result, window)

    def test_cursor_window_falls_back_to_operator_window(self):
        window = object()
        fake_bpy = SimpleNamespace(context=SimpleNamespace(window=None))
        dummy = SimpleNamespace(window=window)

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            result = asset_bar_op.BlenderKitAssetBarOperator._cursor_window(dummy)

        self.assertIs(result, window)

    def test_cursor_window_returns_none_when_operator_window_freed(self):
        fake_bpy = SimpleNamespace(context=SimpleNamespace(window=None))

        class FreedOperator:
            @property
            def window(self):
                raise ReferenceError("StructRNA of type Window has been removed")

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            result = asset_bar_op.BlenderKitAssetBarOperator._cursor_window(
                FreedOperator()
            )

        self.assertIsNone(result)

    def test_current_layout_context_snapshots_active_area_region(self):
        area, region, snapshot = object(), object(), object()
        fake_bpy = SimpleNamespace(context=object())
        dummy = SimpleNamespace(
            _current_area_region=Mock(return_value=(area, region)),
            _build_context_snapshot=Mock(return_value=snapshot),
        )

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            result = asset_bar_op.BlenderKitAssetBarOperator._current_layout_context(
                dummy
            )

        dummy._current_area_region.assert_called_once_with()
        dummy._build_context_snapshot.assert_called_once_with(
            fake_bpy.context, area, region
        )
        self.assertIs(result, snapshot)

    def test_resolve_window_prefers_context_window(self):
        window = object()

        result = asset_bar_op.BlenderKitAssetBarOperator._resolve_window(
            SimpleNamespace(), SimpleNamespace(window=window)
        )

        self.assertIs(result, window)

    def test_resolve_window_falls_back_to_active_bpy_window(self):
        window = object()
        fake_bpy = SimpleNamespace(context=SimpleNamespace(window=window))

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            result = asset_bar_op.BlenderKitAssetBarOperator._resolve_window(
                SimpleNamespace(), SimpleNamespace(window=None)
            )

        self.assertIs(result, window)

    def test_validated_area_filters_none_and_freed_references(self):
        op = asset_bar_op.BlenderKitAssetBarOperator
        live = SimpleNamespace(as_pointer=lambda: 1)
        freed = SimpleNamespace(as_pointer=Mock(side_effect=ReferenceError))

        self.assertIsNone(op._validated_area(SimpleNamespace(), None))
        self.assertIs(op._validated_area(SimpleNamespace(), live), live)
        self.assertIsNone(op._validated_area(SimpleNamespace(), freed))

    def test_validated_region_filters_none_and_freed_references(self):
        op = asset_bar_op.BlenderKitAssetBarOperator
        live = SimpleNamespace(as_pointer=lambda: 1)
        freed = SimpleNamespace(as_pointer=Mock(side_effect=ReferenceError))

        self.assertIsNone(op._validated_region(SimpleNamespace(), None))
        self.assertIs(op._validated_region(SimpleNamespace(), live), live)
        self.assertIsNone(op._validated_region(SimpleNamespace(), freed))

    def test_safe_space_data_returns_active_space_or_none(self):
        op = asset_bar_op.BlenderKitAssetBarOperator
        space = object()
        area = SimpleNamespace(spaces=SimpleNamespace(active=space))

        class FreedArea:
            @property
            def spaces(self):
                raise ReferenceError

        self.assertIsNone(op._safe_space_data(SimpleNamespace(), None))
        self.assertIs(op._safe_space_data(SimpleNamespace(), area), space)
        self.assertIsNone(op._safe_space_data(SimpleNamespace(), FreedArea()))

    def test_build_context_snapshot_assembles_validated_pieces(self):
        window, area, region, space = object(), object(), object(), object()
        dummy = SimpleNamespace(
            _validated_area=Mock(return_value=area),
            _validated_region=Mock(return_value=region),
            _resolve_window=Mock(return_value=window),
            _safe_space_data=Mock(return_value=space),
        )

        snapshot = asset_bar_op.BlenderKitAssetBarOperator._build_context_snapshot(
            dummy, SimpleNamespace(area=None, region=None), area, region
        )

        self.assertEqual(
            (snapshot.window, snapshot.area, snapshot.region, snapshot.space_data),
            (window, area, region, space),
        )

    def test_unwrap_area_region_handles_dict_and_object(self):
        op = asset_bar_op.BlenderKitAssetBarOperator

        self.assertEqual(
            op._unwrap_area_region(SimpleNamespace(), {"area": 1, "region": 2}), (1, 2)
        )
        self.assertEqual(
            op._unwrap_area_region(
                SimpleNamespace(), SimpleNamespace(area=3, region=4)
            ),
            (3, 4),
        )

    def test_current_area_region_prefers_stored_refs(self):
        area, region = object(), object()
        dummy = SimpleNamespace(
            _active_area_ref=area,
            _active_region_ref=region,
            context=None,
            _validated_area=Mock(side_effect=lambda a: a),
            _validated_region=Mock(side_effect=lambda r: r),
            _unwrap_area_region=Mock(return_value=(None, None)),
        )

        result = asset_bar_op.BlenderKitAssetBarOperator._current_area_region(dummy)

        self.assertEqual(result, (area, region))

    def test_current_area_region_falls_back_to_active_bpy(self):
        area, region = object(), object()
        fake_bpy = SimpleNamespace(context=SimpleNamespace(area=area, region=region))
        dummy = SimpleNamespace(
            _active_area_ref=None,
            _active_region_ref=None,
            context=None,
            _validated_area=Mock(side_effect=lambda a: a),
            _validated_region=Mock(side_effect=lambda r: r),
            _unwrap_area_region=Mock(return_value=(None, None)),
        )

        with patch.object(asset_bar_op, "bpy", fake_bpy):
            result = asset_bar_op.BlenderKitAssetBarOperator._current_area_region(dummy)

        self.assertEqual(result, (area, region))

    def test_apply_widget_context_updates_plain_widgets(self):
        override = object()
        w1 = _FakeWidget(1, 2)
        w2 = _FakeWidget(3, 4)
        dummy = SimpleNamespace(widgets=[w1, w2], panel=None, tooltip_panel=None)

        asset_bar_op.BlenderKitAssetBarOperator._apply_widget_context(dummy, override)

        self.assertIs(dummy._override_context, override)
        self.assertIs(w1.context, override)
        w1.update.assert_called_once_with(1, 2)
        w2.update.assert_called_once_with(3, 4)

    def test_apply_widget_context_returns_early_without_widgets(self):
        override = object()
        dummy = SimpleNamespace()

        asset_bar_op.BlenderKitAssetBarOperator._apply_widget_context(dummy, override)

        self.assertIs(dummy._override_context, override)

    def test_apply_widget_context_skips_panel_children_and_relayouts_panel(self):
        override = object()

        class FakePanel:
            def __init__(self):
                self.x = 0
                self.y = 0
                self.context = None
                self.update = Mock()
                self.layout_widgets = Mock()
                self.widgets = []

        panel = FakePanel()
        child = _FakeWidget(5, 6)
        panel.widgets = [child]
        plain = _FakeWidget(7, 8)
        dummy = SimpleNamespace(
            widgets=[panel, child, plain], panel=panel, tooltip_panel=None
        )

        with patch.object(asset_bar_op, "BL_UI_Drag_Panel", FakePanel):
            asset_bar_op.BlenderKitAssetBarOperator._apply_widget_context(
                dummy, override
            )

        child.update.assert_not_called()  # panel child must not be re-placed
        plain.update.assert_called_once_with(7, 8)
        panel.update.assert_called_once_with(0, 0)  # panel re-laid-out once
        panel.layout_widgets.assert_called_once_with()

    def test_find_area_region_returns_none_without_coords(self):
        dummy = SimpleNamespace(_event_window_coords=Mock(return_value=(None, None)))

        result = asset_bar_op.BlenderKitAssetBarOperator._find_area_region_from_event(
            dummy, object(), object()
        )

        self.assertEqual(result, (None, None))

    def test_find_area_region_returns_none_without_screen(self):
        dummy = SimpleNamespace(
            _event_window_coords=Mock(return_value=(10, 10)),
            _resolve_window=Mock(return_value=SimpleNamespace(screen=None)),
        )

        result = asset_bar_op.BlenderKitAssetBarOperator._find_area_region_from_event(
            dummy, object(), object()
        )

        self.assertEqual(result, (None, None))

    def test_find_area_region_locates_region_under_cursor(self):
        region = SimpleNamespace(x=0, y=0, width=100, height=100)
        area = SimpleNamespace(type="VIEW_3D", x=0, y=0, width=200, height=200)
        screen = SimpleNamespace(areas=[area])
        dummy = SimpleNamespace(
            _event_window_coords=Mock(return_value=(50, 50)),
            _resolve_window=Mock(return_value=SimpleNamespace(screen=screen)),
        )

        with patch.object(
            asset_bar_op.viewport_utils,
            "iter_view3d_window_regions",
            return_value=[region],
        ):
            result = (
                asset_bar_op.BlenderKitAssetBarOperator._find_area_region_from_event(
                    dummy, object(), object()
                )
            )

        self.assertEqual(result, (area, region))

    def test_cursor_inside_active_area_true_within_region(self):
        area = SimpleNamespace(x=0, y=0, width=200, height=200)
        region = SimpleNamespace(x=0, y=0, width=100, height=100)
        dummy = SimpleNamespace(
            _active_area_ref=area,
            _active_region_ref=region,
            _validated_area=Mock(side_effect=lambda a: a),
            _validated_region=Mock(side_effect=lambda r: r),
            _event_window_coords=Mock(return_value=(50, 50)),
        )

        result = asset_bar_op.BlenderKitAssetBarOperator._cursor_inside_active_area(
            dummy, object()
        )

        self.assertTrue(result)

    def test_cursor_inside_active_area_false_without_area(self):
        dummy = SimpleNamespace(
            _active_area_ref=None, _validated_area=Mock(return_value=None)
        )

        result = asset_bar_op.BlenderKitAssetBarOperator._cursor_inside_active_area(
            dummy, object()
        )

        self.assertFalse(result)

    def test_view_changed_detects_area_or_region_difference(self):
        op = asset_bar_op.BlenderKitAssetBarOperator

        self.assertFalse(op._view_changed(SimpleNamespace(), 1, 2, 1, 2))
        self.assertTrue(op._view_changed(SimpleNamespace(), 9, 2, 1, 2))
        self.assertTrue(op._view_changed(SimpleNamespace(), 1, 9, 1, 2))

    def test_store_active_view_records_refs_and_pointers(self):
        ctx, area, region = object(), object(), object()
        dummy = SimpleNamespace()

        asset_bar_op.BlenderKitAssetBarOperator._store_active_view(
            dummy, ctx, area, region, 11, 22
        )

        self.assertEqual(dummy.active_area_pointer, 11)
        self.assertEqual(dummy.active_region_pointer, 22)
        self.assertIs(dummy._active_area_ref, area)
        self.assertIs(dummy._active_region_ref, region)
        self.assertIs(dummy.context, ctx)

    def test_refresh_layout_runs_all_updates(self):
        ctx = object()
        dummy = SimpleNamespace(
            update_assetbar_sizes=Mock(),
            update_tooltip_size=Mock(),
            update_assetbar_layout=Mock(),
            update_tooltip_layout=Mock(),
            tooltip_panel=SimpleNamespace(layout_widgets=Mock()),
        )

        asset_bar_op.BlenderKitAssetBarOperator._refresh_layout(dummy, ctx)

        dummy.update_assetbar_sizes.assert_called_once_with(ctx)
        dummy.update_assetbar_layout.assert_called_once_with(ctx)
        dummy.tooltip_panel.layout_widgets.assert_called_once_with()

    def test_refresh_layout_logs_layout_errors(self):
        ctx = object()
        dummy = SimpleNamespace(
            update_assetbar_sizes=Mock(),
            update_tooltip_size=Mock(),
            update_assetbar_layout=Mock(side_effect=RuntimeError("boom")),
            update_tooltip_layout=Mock(),
            tooltip_panel=SimpleNamespace(layout_widgets=Mock()),
        )

        with patch.object(asset_bar_op, "bk_logger") as logger:
            asset_bar_op.BlenderKitAssetBarOperator._refresh_layout(dummy, ctx)

        logger.log.assert_called_once()

    def test_apply_widget_context_relayouts_tooltip_panel(self):
        override = object()

        class FakePanel:
            def __init__(self):
                self.x = 0
                self.y = 0
                self.context = None
                self.update = Mock()
                self.layout_widgets = Mock()
                self.widgets = []

        tooltip = FakePanel()
        dummy = SimpleNamespace(widgets=[], panel=None, tooltip_panel=tooltip)

        with patch.object(asset_bar_op, "BL_UI_Drag_Panel", FakePanel):
            asset_bar_op.BlenderKitAssetBarOperator._apply_widget_context(
                dummy, override
            )

        tooltip.update.assert_called_once_with(0, 0)
        tooltip.layout_widgets.assert_called_once_with()

    def test_find_area_region_skips_non_view3d_area(self):
        area = SimpleNamespace(type="CONSOLE", x=0, y=0, width=200, height=200)
        screen = SimpleNamespace(areas=[area])
        dummy = SimpleNamespace(
            _event_window_coords=Mock(return_value=(50, 50)),
            _resolve_window=Mock(return_value=SimpleNamespace(screen=screen)),
        )

        result = asset_bar_op.BlenderKitAssetBarOperator._find_area_region_from_event(
            dummy, object(), object()
        )

        self.assertEqual(result, (None, None))

    def test_find_area_region_skips_area_not_under_cursor(self):
        area = SimpleNamespace(type="VIEW_3D", x=0, y=0, width=200, height=200)
        screen = SimpleNamespace(areas=[area])
        dummy = SimpleNamespace(
            _event_window_coords=Mock(return_value=(999, 999)),
            _resolve_window=Mock(return_value=SimpleNamespace(screen=screen)),
        )

        result = asset_bar_op.BlenderKitAssetBarOperator._find_area_region_from_event(
            dummy, object(), object()
        )

        self.assertEqual(result, (None, None))

    def test_cursor_inside_active_area_false_without_coords(self):
        area = SimpleNamespace(x=0, y=0, width=200, height=200)
        dummy = SimpleNamespace(
            _active_area_ref=area,
            _validated_area=Mock(side_effect=lambda a: a),
            _event_window_coords=Mock(return_value=(None, None)),
        )

        result = asset_bar_op.BlenderKitAssetBarOperator._cursor_inside_active_area(
            dummy, object()
        )

        self.assertFalse(result)

    def test_cursor_inside_active_area_false_outside_area_bounds(self):
        area = SimpleNamespace(x=0, y=0, width=200, height=200)
        dummy = SimpleNamespace(
            _active_area_ref=area,
            _validated_area=Mock(side_effect=lambda a: a),
            _event_window_coords=Mock(return_value=(999, 999)),
        )

        result = asset_bar_op.BlenderKitAssetBarOperator._cursor_inside_active_area(
            dummy, object()
        )

        self.assertFalse(result)

    def test_cursor_inside_active_area_true_without_region_ref(self):
        area = SimpleNamespace(x=0, y=0, width=200, height=200)
        dummy = SimpleNamespace(
            _active_area_ref=area,
            _active_region_ref=None,
            _validated_area=Mock(side_effect=lambda a: a),
            _validated_region=Mock(return_value=None),
            _event_window_coords=Mock(return_value=(50, 50)),
        )

        result = asset_bar_op.BlenderKitAssetBarOperator._cursor_inside_active_area(
            dummy, object()
        )

        self.assertTrue(result)


class TestPersistentPreferencesCompatibility(unittest.TestCase):
    def test_uses_json_assetbar_expanded_when_present(self):
        user_preferences = SimpleNamespace(
            assetbar_expanded=True,
            maximized_assetbar_rows=4,
            is_property_set=Mock(return_value=True),
        )

        expanded = persistent_preferences.get_legacy_assetbar_expanded_preference(
            {"assetbar_expanded": False, "maximized_assetbar_rows": 4},
            user_preferences,
        )

        self.assertFalse(expanded)

    def test_uses_blender_property_when_json_key_is_missing(self):
        user_preferences = SimpleNamespace(
            assetbar_expanded=False,
            maximized_assetbar_rows=4,
            is_property_set=Mock(return_value=True),
        )

        expanded = persistent_preferences.get_legacy_assetbar_expanded_preference(
            {"maximized_assetbar_rows": 4},
            user_preferences,
        )

        self.assertFalse(expanded)

    def test_falls_back_to_saved_row_count_when_property_was_not_persisted(self):
        user_preferences = SimpleNamespace(
            assetbar_expanded=True,
            maximized_assetbar_rows=4,
            is_property_set=Mock(return_value=False),
        )

        expanded = persistent_preferences.get_legacy_assetbar_expanded_preference(
            {"maximized_assetbar_rows": 1},
            user_preferences,
        )

        self.assertFalse(expanded)


class TestResizeHandle(unittest.TestCase):
    def make_handle(self, threshold=5):
        cls = asset_bar_op.BL_UI_Resize_Handle
        handle = SimpleNamespace(
            dragging=False,
            press_active=False,
            start_y=0,
            threshold_px=threshold,
            _is_visible=True,
            _bg_color=(1.0, 1.0, 1.0, 0.5),
            shader=Mock(),
            is_in_rect=Mock(return_value=True),
            _draw_panel_batch=Mock(),
            on_drag_begin=Mock(),
            on_drag_update=Mock(),
            on_drag_end=Mock(),
            on_click=Mock(),
        )
        handle._call = lambda cb, *a, **k: cls._call(handle, cb, *a, **k)
        handle._threshold_reached = lambda y: cls._threshold_reached(handle, y)
        return handle

    def test_mouse_down_in_rect_arms_press(self):
        cls = asset_bar_op.BL_UI_Resize_Handle
        handle = self.make_handle()

        handled = cls.mouse_down(handle, 10, 100)

        self.assertTrue(handled)
        self.assertTrue(handle.press_active)
        self.assertEqual(handle.start_y, 100)

    def test_mouse_down_outside_rect_ignored(self):
        cls = asset_bar_op.BL_UI_Resize_Handle
        handle = self.make_handle()
        handle.is_in_rect = Mock(return_value=False)

        self.assertFalse(cls.mouse_down(handle, 10, 100))
        self.assertFalse(handle.press_active)

    def test_drag_begins_only_after_threshold_crossed(self):
        cls = asset_bar_op.BL_UI_Resize_Handle
        handle = self.make_handle(threshold=5)
        cls.mouse_down(handle, 10, 100)

        cls.mouse_move(handle, 10, 103)  # within threshold
        handle.on_drag_begin.assert_not_called()
        self.assertFalse(handle.dragging)

        cls.mouse_move(handle, 10, 92)  # crosses threshold
        handle.on_drag_begin.assert_called_once_with(handle, 100)
        handle.on_drag_update.assert_called_with(handle, 92)
        self.assertTrue(handle.dragging)

    def test_drag_update_continues_after_started(self):
        cls = asset_bar_op.BL_UI_Resize_Handle
        handle = self.make_handle()
        cls.mouse_down(handle, 10, 100)
        cls.mouse_move(handle, 10, 90)
        cls.mouse_move(handle, 10, 80)

        self.assertEqual(handle.on_drag_update.call_count, 2)
        handle.on_drag_update.assert_called_with(handle, 80)

    def test_release_without_drag_is_click(self):
        cls = asset_bar_op.BL_UI_Resize_Handle
        handle = self.make_handle()
        cls.mouse_down(handle, 10, 100)

        cls.mouse_up(handle, 10, 100)

        handle.on_click.assert_called_once_with(handle)
        handle.on_drag_end.assert_not_called()
        self.assertFalse(handle.press_active)

    def test_release_after_drag_reports_hovering(self):
        cls = asset_bar_op.BL_UI_Resize_Handle
        handle = self.make_handle()
        cls.mouse_down(handle, 10, 100)
        cls.mouse_move(handle, 10, 90)

        cls.mouse_up(handle, 10, 90)

        handle.on_drag_end.assert_called_once_with(handle, 90, hovering=True)
        handle.on_click.assert_not_called()
        self.assertFalse(handle.dragging)

    def test_mouse_move_without_press_is_noop(self):
        cls = asset_bar_op.BL_UI_Resize_Handle
        handle = self.make_handle()

        cls.mouse_move(handle, 10, 90)

        handle.on_drag_begin.assert_not_called()
        handle.on_drag_update.assert_not_called()

    def test_draw_paints_only_while_dragging(self):
        cls = asset_bar_op.BL_UI_Resize_Handle
        handle = self.make_handle()

        cls.draw(handle)
        handle._draw_panel_batch.assert_not_called()

        handle.dragging = True
        cls.draw(handle)
        handle._draw_panel_batch.assert_called_once_with()


class TestAssetBarRowLimit(unittest.TestCase):
    def test_row_limit_is_based_on_visible_asset_cap(self):
        dummy = SimpleNamespace(wcount=10)
        limit = asset_bar_op.BlenderKitAssetBarOperator._get_row_limit(dummy)
        self.assertEqual(limit, 20)

    def test_row_limit_scales_with_narrow_layout(self):
        dummy = SimpleNamespace(wcount=4)
        limit = asset_bar_op.BlenderKitAssetBarOperator._get_row_limit(dummy)
        self.assertEqual(limit, 50)

    def test_row_limit_falls_back_when_wcount_is_zero(self):
        dummy = SimpleNamespace(wcount=0)
        limit = asset_bar_op.BlenderKitAssetBarOperator._get_row_limit(dummy)
        self.assertEqual(limit, asset_bar_op.ASSETBAR_MAX_VISIBLE_ASSETS)


class _IndicatorWidget(SimpleNamespace):
    def set_location(self, x, y):
        self.x, self.y = x, y


class TestScrollIndicator(unittest.TestCase):
    def thumb_x(self, scroll_offset, scroll_phase):
        operator = SimpleNamespace(
            scroll_indicator_track=_IndicatorWidget(),
            scroll_indicator_thumb=_IndicatorWidget(),
            button_size=100,
            wcount=10,
            hcount=1,
            bar_width=1020,
            base_bar_height=120,
            assetbar_margin=10,
            scroll_offset=scroll_offset,
            scroll_phase=scroll_phase,
            panel=None,
        )
        results = [{}] * 100
        with (
            patch.object(
                asset_bar_op.search,
                "get_active_history_step",
                return_value={"search_results_orig": {"count": 100}},
            ),
            patch.object(
                asset_bar_op.search, "get_search_results", return_value=results
            ),
            patch.object(asset_bar_op.ui_bgl, "get_ui_scale", return_value=1.0),
        ):
            asset_bar_op.BlenderKitAssetBarOperator._update_scroll_indicator(operator)
        return operator.scroll_indicator_thumb.x

    def test_single_row_thumb_glides_one_slot_per_step(self):
        # Scrolling forward one slot in quarter steps, then committing it.
        positions = [self.thumb_x(5, phase) for phase in (0, 25, 50, 75)]
        positions.append(self.thumb_x(6, 0))
        self.assertEqual(positions, sorted(positions))
        self.assertGreater(positions[-1], positions[0])


class TestAssetBarTimer(unittest.TestCase):
    def desired_interval(self, operator):
        return (
            asset_bar_op.BlenderKitAssetBarOperator._desired_asset_bar_timer_interval(
                operator
            )
        )

    def test_idle_timer_is_used_when_nothing_animates(self):
        operator = SimpleNamespace(_scroll_animating=False)
        self.assertEqual(
            self.desired_interval(operator),
            asset_bar_op.ASSET_BAR_IDLE_TIMER_INTERVAL,
        )

    def test_scrolling_uses_animation_timer(self):
        operator = SimpleNamespace(_scroll_animating=True)
        self.assertEqual(
            self.desired_interval(operator),
            asset_bar_op.ASSET_BAR_ANIMATION_TIMER_INTERVAL,
        )

    def test_dim_fade_uses_animation_timer_only_while_fading(self):
        fading = SimpleNamespace(
            _scroll_animating=False,
            _mini_asset_bar_dim=SimpleNamespace(bg_color=(0.0, 0.0, 0.0, 0.5)),
            _mini_dim_target=0.0,
        )
        settled = SimpleNamespace(
            _scroll_animating=False,
            _mini_asset_bar_dim=SimpleNamespace(bg_color=(0.0, 0.0, 0.0, 0.0)),
            _mini_dim_target=0.0,
        )
        self.assertEqual(
            self.desired_interval(fading),
            asset_bar_op.ASSET_BAR_ANIMATION_TIMER_INTERVAL,
        )
        self.assertEqual(
            self.desired_interval(settled),
            asset_bar_op.ASSET_BAR_IDLE_TIMER_INTERVAL,
        )

    def test_sync_switches_timer_and_tracks_interval(self):
        old_timer = object()
        new_timer = object()
        window_manager = Mock()
        window_manager.event_timer_add.return_value = new_timer
        window = object()
        context = SimpleNamespace(window_manager=window_manager, window=window)
        operator = SimpleNamespace(
            _desired_asset_bar_timer_interval=Mock(
                return_value=asset_bar_op.ASSET_BAR_ANIMATION_TIMER_INTERVAL
            ),
            _current_timer_interval=asset_bar_op.ASSET_BAR_IDLE_TIMER_INTERVAL,
            draw_event=old_timer,
        )

        asset_bar_op.BlenderKitAssetBarOperator._sync_asset_bar_timer(operator, context)

        window_manager.event_timer_remove.assert_called_once_with(old_timer)
        window_manager.event_timer_add.assert_called_once_with(
            asset_bar_op.ASSET_BAR_ANIMATION_TIMER_INTERVAL, window=window
        )
        self.assertIs(operator.draw_event, new_timer)
        self.assertEqual(
            operator._current_timer_interval,
            asset_bar_op.ASSET_BAR_ANIMATION_TIMER_INTERVAL,
        )

    def test_sync_is_noop_when_interval_is_unchanged(self):
        window_manager = Mock()
        context = SimpleNamespace(window_manager=window_manager, window=object())
        operator = SimpleNamespace(
            _desired_asset_bar_timer_interval=Mock(
                return_value=asset_bar_op.ASSET_BAR_IDLE_TIMER_INTERVAL
            ),
            _current_timer_interval=asset_bar_op.ASSET_BAR_IDLE_TIMER_INTERVAL,
            draw_event=object(),
        )

        asset_bar_op.BlenderKitAssetBarOperator._sync_asset_bar_timer(operator, context)

        window_manager.event_timer_remove.assert_not_called()
        window_manager.event_timer_add.assert_not_called()


class TestAssetBarInterpolatedMouse(unittest.TestCase):
    def test_interpolated_mouse_move_skips_modal_work(self):
        operator = SimpleNamespace(
            _finished=False,
            context=None,
            mouse_x=0,
            mouse_y=0,
            _event_coords_in_active_region=Mock(return_value=(12, 34)),
            _sync_asset_bar_timer=Mock(),
        )
        bpy_context = SimpleNamespace(
            window_manager=SimpleNamespace(blenderkitUI=SimpleNamespace(turn_off=False))
        )
        event = SimpleNamespace(type="INBETWEEN_MOUSEMOVE")

        with patch.object(asset_bar_op.bpy, "context", bpy_context):
            result = asset_bar_op.modal_inside(operator, None, event)

        self.assertEqual(result, {"PASS_THROUGH"})
        self.assertEqual((operator.mouse_x, operator.mouse_y), (12, 34))
        operator._sync_asset_bar_timer.assert_not_called()

    def test_regular_mouse_move_reaches_modal_work(self):
        operator = SimpleNamespace(
            _finished=False,
            context=None,
            mouse_x=0,
            mouse_y=0,
            _event_coords_in_active_region=Mock(return_value=(12, 34)),
            _sync_asset_bar_timer=Mock(side_effect=RuntimeError("reached modal work")),
        )
        bpy_context = SimpleNamespace(
            window_manager=SimpleNamespace(blenderkitUI=SimpleNamespace(turn_off=False))
        )
        event = SimpleNamespace(type="MOUSEMOVE")

        with (
            patch.object(asset_bar_op.bpy, "context", bpy_context),
            self.assertRaisesRegex(RuntimeError, "reached modal work"),
        ):
            asset_bar_op.modal_inside(operator, None, event)
