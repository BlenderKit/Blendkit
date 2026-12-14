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

import copy
import types
import unittest
from unittest.mock import Mock, patch

import bpy


# ``test.py`` imports this as ``<addon>.tests.<name>``; strip ``.tests`` so
# ``__package__`` is the add-on's own module - needed by the relative import
# and any ``bpy...addons[__package__]`` lookups below. Scanning ``addons`` for
# "blenderkit" is unreliable when several blenderkit* add-ons are enabled.
if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]
from . import addon_variants, client_tasks, datas, global_vars, search


class TestPreviewImageDependencies(unittest.TestCase):
    def tearDown(self):
        img = bpy.data.images.get(".blendkit_logo.png")
        if img is not None:
            bpy.data.images.remove(img)

    def test_cached_preview_is_packed_before_returning(self):
        path = search.paths.get_addon_thumbnail_path("blendkit_logo.png")
        img = bpy.data.images.load(path, check_existing=False)
        img.name = ".blendkit_logo.png"
        context = types.SimpleNamespace(
            window_manager=types.SimpleNamespace(
                blenderkitUI=types.SimpleNamespace(asset_type="MODEL")
            )
        )
        asset = {"thumbnail_small": "blendkit_logo.png"}
        with (
            patch.object(
                search, "bpy", types.SimpleNamespace(context=context, data=bpy.data)
            ),
            patch.object(
                search.paths, "get_temp_dir", return_value=search.os.path.dirname(path)
            ),
        ):
            self.assertTrue(search.load_preview(asset))
        self.assertIsNotNone(img.packed_file)
        self.assertNotIn(path, bpy.utils.blend_paths(absolute=True, packed=False))


def mocked_preferences() -> Mock:
    """Get Mock of the add-on preferences with default values."""
    preferences = Mock()
    preferences.nsfw_filter = True
    return preferences


def mocked_common_props() -> Mock:
    """Get Mock of the props shared across asset types."""
    props = Mock()
    props.search_verification_status = "ALL"
    props.unrated_quality_only = False
    props.unrated_wh_only = False
    props.search_file_size = False
    return props


def mocked_ui_props() -> Mock:
    """Get Mock of the UI properties."""
    ui_props = Mock()
    ui_props.quality_limit = 0
    ui_props.search_bookmarks = False
    ui_props.search_license = "ANY"
    ui_props.search_blender_version = False
    ui_props.search_keywords = ""
    ui_props.free_only = False
    ui_props.own_only = False
    ui_props.search_sort_by = "default"
    return ui_props


# TODO: Add test for build_common_query()


class TestAddonSearchFiltering(unittest.TestCase):
    def test_status_is_stored_when_not_filtering_installed_only(self):
        installed = {"id": "installed", "downloaded": 0}
        not_installed = {"id": "not-installed", "downloaded": 0}

        def installation_status(asset):
            is_installed = asset["id"] == "installed"
            return {"installed": is_installed, "enabled": is_installed}

        with patch.object(
            search.download,
            "get_addon_installation_status",
            side_effect=installation_status,
        ) as get_status:
            results = search.filter_addon_search_results(
                [installed, not_installed], filter_installed_only=False
            )

        self.assertEqual(results, [installed, not_installed])
        self.assertEqual(get_status.call_count, 2)
        self.assertEqual(installed["downloaded"], 100)
        self.assertTrue(installed["enabled"])
        self.assertEqual(not_installed["downloaded"], 0)
        self.assertFalse(not_installed["enabled"])


class TestAddonVariantSearch(unittest.TestCase):
    def test_old_client_metadata_restored_without_replacing_asset(self):
        parent = {"id": "parent", "assetType": "addon", "canDownload": False}
        model = {"id": "model", "assetType": "model"}
        context = Mock()
        context.preferences.addons = {
            search.__package__: Mock(preferences=Mock(api_key="test-key"))
        }
        original = {
            "id": "parent",
            "structure": "variant_parent",
            "variants": [{"id": "free", "isDefault": True}],
        }
        with (
            patch.object(search.bpy, "context", context),
            patch.object(search, "get_search_simple", return_value=[original]) as query,
            patch.object(search.utils, "profile_is_validator", return_value=False),
            patch.object(search.utils, "user_is_owner", return_value=False),
        ):
            search.restore_addon_variant_metadata([parent, model])
        query.assert_called_once_with(
            {"asset_id": "parent"}, page_size=1, max_results=1, api_key="test-key"
        )
        self.assertEqual(parent["structure"], "variant_parent")
        self.assertEqual(parent["variants"][0]["id"], "free")
        self.assertFalse(parent["canDownload"])
        self.assertNotIn("structure", model)

    def test_current_client_metadata_does_not_trigger_extra_request(self):
        with (
            patch.object(search, "get_search_simple") as query,
            patch.object(search.utils, "profile_is_validator", return_value=False),
            patch.object(search.utils, "user_is_owner", return_value=False),
            patch.object(search.client_lib, "blocking_request") as request,
        ):
            search.restore_addon_variant_metadata(
                [
                    {
                        "id": "parent",
                        "assetType": "addon",
                        "structure": "variant_parent",
                        "variants": [],
                    }
                ]
            )
        query.assert_not_called()
        request.assert_not_called()

    def test_privileged_search_restores_variants_from_asset_detail(self):
        for validator in (False, True):
            for variants in (None, [], [{"id": "published"}]):
                with self.subTest(validator=validator, variants=variants):
                    parent = {
                        "id": "parent",
                        "assetBaseId": "parent-base",
                        "assetType": "addon",
                        "structure": "variant_parent",
                        "canDownload": False,
                        "verificationStatus": "uploaded",
                        "tooltip_data": {},
                    }
                    if variants is not None:
                        parent["variants"] = variants
                    context = Mock()
                    context.preferences.addons = {
                        search.__package__: Mock(preferences=Mock(api_key="test-key"))
                    }
                    children = [{"id": "free", "isFree": True}, {"id": "paid"}]
                    response = Mock()
                    response.json.return_value = {
                        "id": "parent",
                        "variants": children,
                        "canDownload": True,
                    }
                    with (
                        patch.object(search.bpy, "context", context),
                        patch.object(
                            search.utils, "profile_is_validator", return_value=validator
                        ),
                        patch.object(
                            search.utils, "user_is_owner", return_value=not validator
                        ),
                        patch.object(
                            search.utils,
                            "get_headers",
                            return_value={"Authorization": "test"},
                        ),
                        patch.object(
                            search.client_lib, "blocking_request", return_value=response
                        ) as request,
                        patch.object(search, "get_search_simple") as query,
                    ):
                        search.restore_addon_variant_metadata([parent])
                    request.assert_called_once_with(
                        f"{search.paths.BLENDKIT_API}/assets/parent/",
                        "GET",
                        {"Authorization": "test"},
                    )
                    response.raise_for_status.assert_called_once()
                    query.assert_not_called()
                    self.assertIs(parent["variants"], children)
                    self.assertEqual(parent["id"], "parent")
                    self.assertFalse(parent["canDownload"])
                    self.assertEqual(parent["verificationStatus"], "uploaded")
                    self.assertNotIn("tooltip_data", parent)
                    # Asset detail has no canDownload; validators and owners may download.
                    self.assertTrue(
                        addon_variants.resolve_variant(parent, "paid")["canDownload"]
                    )
                    owner = types.SimpleNamespace(
                        open_mini_asset_bar=Mock(),
                        select_mini_variant=Mock(),
                        asset_button_anchor=Mock(return_value=None),
                    )
                    with patch.object(
                        search, "get_search_results", return_value=[parent]
                    ):
                        search.asset_bar_op.BlenderKitAssetBarOperator.show_variant_picker(
                            owner, types.SimpleNamespace(asset_index=0)
                        )
                    picker_assets = owner.open_mini_asset_bar.call_args.args[0]
                    self.assertEqual(
                        [asset["id"] for asset in picker_assets], ["free", "paid"]
                    )

    def test_asset_detail_variants_keep_search_can_download(self):
        parent = {
            "id": "parent",
            "assetType": "addon",
            "structure": "variant_parent",
            "variants": [
                {"id": "paid", "canDownload": False, "canDownloadError": "Is for sale"}
            ],
        }
        context = Mock()
        context.preferences.addons = {
            search.__package__: Mock(preferences=Mock(api_key="test-key"))
        }
        response = Mock()
        response.json.return_value = {
            "id": "parent",
            "variants": [{"id": "paid"}, {"id": "draft"}],
        }
        with (
            patch.object(search.bpy, "context", context),
            patch.object(search.utils, "profile_is_validator", return_value=False),
            patch.object(search.utils, "user_is_owner", return_value=True),
            patch.object(search.utils, "get_headers", return_value={}),
            patch.object(search.client_lib, "blocking_request", return_value=response),
        ):
            search.restore_addon_variant_metadata([parent])
        paid, draft = parent["variants"]
        self.assertFalse(paid["canDownload"])
        self.assertEqual(paid["canDownloadError"], "Is for sale")
        self.assertTrue(draft["canDownload"])

    def test_unprivileged_parent_does_not_request_asset_detail(self):
        parent = {
            "id": "parent",
            "assetType": "addon",
            "structure": "variant_parent",
        }
        with (
            patch.object(search.utils, "profile_is_validator", return_value=False),
            patch.object(search.utils, "user_is_owner", return_value=False),
            patch.object(search.client_lib, "blocking_request") as request,
        ):
            search.restore_addon_variant_metadata([parent])
        request.assert_not_called()
        self.assertNotIn("variants", parent)

    def test_variant_detail_failure_preserves_search_data_and_logs_error(self):
        parent = {
            "id": "parent",
            "assetType": "addon",
            "structure": "variant_parent",
            "variants": [{"id": "published"}],
        }
        context = Mock()
        context.preferences.addons = {
            search.__package__: Mock(preferences=Mock(api_key="test-key"))
        }
        for failure in ("invalid-detail", "http-error"):
            with self.subTest(failure=failure):
                response = Mock()
                response.json.return_value = {"id": "another-parent", "variants": []}
                if failure == "http-error":
                    response.raise_for_status.side_effect = search.RequestException(
                        "Forbidden"
                    )
                with (
                    patch.object(search.bpy, "context", context),
                    patch.object(
                        search.utils, "profile_is_validator", return_value=True
                    ),
                    patch.object(
                        search.client_lib, "blocking_request", return_value=response
                    ),
                    self.assertLogs(search.bk_logger, level="WARNING") as logs,
                ):
                    search.restore_addon_variant_metadata([parent])
                self.assertEqual(parent["variants"], [{"id": "published"}])
                self.assertIn("parent", logs.output[0])

    def test_nested_variant_prices_use_version_uuid(self):
        parent = {"id": "parent", "variants": [{"id": "free"}, {"id": "paid"}]}
        with patch.object(
            search.search_price,
            "query_user_price",
            return_value=[{"versionUuid": "paid", "discountedPrice": "5.00"}],
        ) as query:
            search._inject_user_price_data([parent])
        query.assert_called_once_with(
            version_uuids=["parent", "free", "paid"], page_size=3
        )
        self.assertEqual(parent["variants"][1]["userPrice"], "5.00")
        self.assertNotIn("userPrice", parent)

    def test_refresh_updates_only_selected_variant(self):
        parent = {
            "id": "parent",
            "assetBaseId": "parent-base",
            "variants": [{"id": "paid"}],
            "tooltip_data": {},
        }
        context = Mock()
        context.preferences.addons = {
            search.__package__: Mock(preferences=Mock(api_key="test-key"))
        }
        with (
            patch.object(search.bpy, "context", context),
            patch.object(
                search,
                "get_search_simple",
                return_value=[{"id": "paid", "canDownload": True}],
            ) as query,
        ):
            search.refresh_addon_variant(parent, "paid")
        query.assert_called_once_with(
            {"asset_id": "paid"}, page_size=1, max_results=1, api_key="test-key"
        )
        self.assertTrue(parent["variants"][0]["canDownload"])
        self.assertEqual(parent["id"], "parent")
        self.assertNotIn("tooltip_data", parent)


class TestDecideOrdering(unittest.TestCase):
    def test_default_sorting(self):
        query = {"free_first": False, "search_order_by": "default"}
        order = search.decide_ordering(query)
        expected = ["-last_blend_upload", "-last_zip_file_upload"]
        self.assertEqual(order, expected)

    def test_bookmarks_sorting(self):
        query = {"free_first": False, "search_order_by": "-bookmarks"}
        order = search.decide_ordering(query)
        expected = ["-bookmarks"]
        self.assertEqual(order, expected)

    def test_default_sorting_free_first(self):
        query = {"free_first": True, "search_order_by": "default"}
        order = search.decide_ordering(query)
        expected = ["-is_free", "-last_blend_upload", "-last_zip_file_upload"]
        self.assertEqual(order, expected)

    def test_bookmarks_sorting_free_first(self):
        query = {"free_first": True, "search_order_by": "bookmarks"}
        order = search.decide_ordering(query)
        expected = ["-is_free", "bookmarks"]
        self.assertEqual(order, expected)


class TestQueryToURL(unittest.TestCase):
    def setUp(self):
        self.maxDiff = None  # no limit for printing assert errors
        self.addon_version = "3.16.1"
        self.blender_version = "5.0.0"
        self.scene_uuid = "12345678-abcd-abcd-abcd-12345678abcd"
        self.page_size = 15
        self.default_query = {
            "asset_type": "model",
            "sexualizedContent": "",
            "free_first": False,
            "search_order_by": "default",
        }

    def test_default_model_query(self):
        url = search.query_to_url(
            self.default_query,
            addon_version=self.addon_version,
            blender_version=self.blender_version,
            scene_uuid=self.scene_uuid,
            page_size=self.page_size,
        )
        expected = "https://www.blendkit.com/api/v1/search/?query=+asset_type:model+sexualizedContent:+order:-last_blend_upload,-last_zip_file_upload&dict_parameters=1&page_size=15&addon_version=3.16.1&blender_version=5.0.0&scene_uuid=12345678-abcd-abcd-abcd-12345678abcd"
        self.assertEqual(url, expected)

    def test_sorted_model_query(self):
        query = self.default_query
        query["search_order_by"] = "-working_hours"
        url = search.query_to_url(
            self.default_query,
            addon_version=self.addon_version,
            blender_version=self.blender_version,
            scene_uuid=self.scene_uuid,
            page_size=self.page_size,
        )
        expected = "https://www.blendkit.com/api/v1/search/?query=+asset_type:model+sexualizedContent:+order:-working_hours&dict_parameters=1&page_size=15&addon_version=3.16.1&blender_version=5.0.0&scene_uuid=12345678-abcd-abcd-abcd-12345678abcd"
        self.assertEqual(url, expected)

    def test_sorted_freefirst_material_query(self):
        query = self.default_query
        query["search_order_by"] = "-quality"
        query["free_first"] = True
        query["asset_type"] = "material"
        url = search.query_to_url(
            self.default_query,
            addon_version=self.addon_version,
            blender_version=self.blender_version,
            scene_uuid=self.scene_uuid,
            page_size=self.page_size,
        )
        expected = "https://www.blendkit.com/api/v1/search/?query=+asset_type:material+sexualizedContent:+order:-is_free,-quality&dict_parameters=1&page_size=15&addon_version=3.16.1&blender_version=5.0.0&scene_uuid=12345678-abcd-abcd-abcd-12345678abcd"
        self.assertEqual(url, expected)


class TestBuildQueryModel(unittest.TestCase):
    def setUp(self):
        self.preferences = mocked_preferences()
        self.ui_props = mocked_ui_props()
        self.props = mocked_common_props()
        self.props.search_style = "ANY"
        self.props.search_condition = "UNSPECIFIED"
        self.props.search_design_year = False
        self.props.search_polycount = False
        self.props.search_texture_resolution = False
        self.props.search_animated = False
        self.props.search_geometry_nodes = False

    def test_default_model_query(self):
        query = search.build_query_model(self.props, self.ui_props, self.preferences)
        expected = {"asset_type": "model", "sexualizedContent": False}
        self.assertEqual(query, expected)

    def test_style_other(self):
        self.props.search_style = "OTHER"
        self.props.search_style_other = "custom_style"
        query = search.build_query_model(self.props, self.ui_props, self.preferences)
        expected = {
            "asset_type": "model",
            "sexualizedContent": False,
            "modelStyle": "custom_style",
        }
        self.assertEqual(query, expected)

    def test_style_specific(self):
        self.props.search_style = "REALISTIC"
        query = search.build_query_model(self.props, self.ui_props, self.preferences)
        expected = {
            "asset_type": "model",
            "sexualizedContent": False,
            "modelStyle": "REALISTIC",
        }
        self.assertEqual(query, expected)

    def test_search_condition(self):
        self.props.search_condition = "NEW"
        query = search.build_query_model(self.props, self.ui_props, self.preferences)
        expected = {
            "asset_type": "model",
            "sexualizedContent": False,
            "condition": "NEW",
        }
        self.assertEqual(query, expected)

    def test_design_year_range(self):
        self.props.search_design_year = True
        self.props.search_design_year_min = 1900
        self.props.search_design_year_max = 2000
        query = search.build_query_model(self.props, self.ui_props, self.preferences)
        expected = {
            "asset_type": "model",
            "sexualizedContent": False,
            "designYear_gte": 1900,
            "designYear_lte": 2000,
        }
        self.assertEqual(query, expected)

    def test_polycount_range(self):
        self.props.search_polycount = True
        self.props.search_polycount_min = 1000
        self.props.search_polycount_max = 10000
        query = search.build_query_model(self.props, self.ui_props, self.preferences)
        expected = {
            "asset_type": "model",
            "sexualizedContent": False,
            "faceCount_gte": 1000,
            "faceCount_lte": 10000,
        }
        self.assertEqual(query, expected)

    def test_texture_resolution(self):
        self.props.search_texture_resolution = True
        self.props.search_texture_resolution_min = 512
        self.props.search_texture_resolution_max = 4096
        query = search.build_query_model(self.props, self.ui_props, self.preferences)
        self.assertEqual(query["textureResolutionMax_gte"], 512)
        self.assertEqual(query["textureResolutionMax_lte"], 4096)

    def test_animated_flag(self):
        self.props.search_animated = True
        query = search.build_query_model(self.props, self.ui_props, self.preferences)
        expected = {"asset_type": "model", "sexualizedContent": False, "animated": True}
        self.assertEqual(query, expected)

    def test_geometry_nodes(self):
        self.props.search_geometry_nodes = True
        query = search.build_query_model(self.props, self.ui_props, self.preferences)
        expected = {
            "asset_type": "model",
            "sexualizedContent": False,
            "modifiers": "nodes",
        }
        self.assertEqual(query, expected)

    def test_nsfw_filter_off(self):
        """Turned-off NSFW filter means all sexualizedContent is allowed, we expect empty string there."""
        self.preferences.nsfw_filter = False
        query = search.build_query_model(self.props, self.ui_props, self.preferences)
        expected = expected = {"asset_type": "model", "sexualizedContent": ""}
        self.assertEqual(query, expected)


class TestBuildQueryScene(unittest.TestCase):
    def setUp(self):
        self.ui_props = mocked_ui_props()
        self.props = mocked_common_props()

    def test_default_scene_query(self):
        query = search.build_query_scene(self.props, self.ui_props)
        expected = {"asset_type": "scene"}
        self.assertEqual(query, expected)


class TestBuildQueryHDR(unittest.TestCase):
    def setUp(self):
        self.ui_props = mocked_ui_props()
        self.props = mocked_common_props()
        self.props.search_texture_resolution = False  # TODO: test alternations of this
        self.props.true_hdr = True  # TODO: test alternations of this

    def test_default_HDR_query(self):
        query = search.build_query_HDR(self.props, self.ui_props)
        expected = {"asset_type": "hdr", "trueHDR": True}
        self.assertEqual(query, expected)


# TODO: Add test for MATERIAL
class TestBuildQueryMaterial(unittest.TestCase):
    def setUp(self):
        self.ui_props = mocked_ui_props()
        self.props = mocked_common_props()
        self.props.search_style = "ANY"
        self.props.search_procedural = "BOTH"

    def test_query_default(self):
        query = search.build_query_material(self.props, self.ui_props)
        expected = {"asset_type": "material"}
        self.assertEqual(query, expected)

    def test_query_search_style(self):
        self.props.search_style = "REALISTIC"
        query = search.build_query_material(self.props, self.ui_props)
        expected = {"asset_type": "material", "style": "REALISTIC"}
        self.assertEqual(query, expected)

    def test_query_search_style_other(self):
        self.props.search_style = "OTHER"
        self.props.search_style_other = ""
        query = search.build_query_material(self.props, self.ui_props)
        expected = {"asset_type": "material", "style": ""}
        self.assertEqual(query, expected)

    def test_query_search_procedural_texture_based_default_resolution(self):
        self.props.search_procedural = "TEXTURE_BASED"
        self.props.search_texture_resolution = False
        query = search.build_query_material(self.props, self.ui_props)
        expected = {"asset_type": "material", "textureResolutionMax_gte": 0}
        self.assertEqual(query, expected)

    def test_query_search_procedural_texture_based_default(self):
        self.props.search_procedural = "TEXTURE_BASED"
        self.props.search_texture_resolution = True
        self.props.search_texture_resolution_min = 256
        self.props.search_texture_resolution_max = 4096
        query = search.build_query_material(self.props, self.ui_props)
        expected = {
            "asset_type": "material",
            "textureResolutionMax_gte": 256,
            "textureResolutionMax_lte": 4096,
        }
        self.assertEqual(query, expected)

    def test_query_search_procedural_procedural_based(self):
        self.props.search_procedural = "PROCEDURAL"
        query = search.build_query_material(self.props, self.ui_props)
        expected = {"asset_type": "material", "files_size_lte": 1024 * 1024}
        self.assertEqual(query, expected)


class TestBuildQueryBrush(unittest.TestCase):
    def setUp(self):
        self.ui_props = mocked_ui_props()
        self.props = mocked_common_props()
        self.image_paint_object = None  # TODO: test alternations of this

    def test_default_brush_query(self):
        query = search.build_query_brush(
            self.props, self.ui_props, self.image_paint_object
        )
        expected = {"asset_type": "brush", "mode": "sculpt"}
        self.assertEqual(query, expected)


class TestBuildQueryNodegroup(unittest.TestCase):
    def setUp(self):
        self.ui_props = mocked_ui_props()
        self.props = mocked_common_props()

    def test_default_nodegroup_query(self):
        query = search.build_query_nodegroup(self.props, self.ui_props)
        expected = {"asset_type": "nodegroup"}
        self.assertEqual(query, expected)


class TestFailedSearchHistory(unittest.TestCase):
    """Repeated or failed searches must not clutter the search history."""

    def setUp(self):
        self._orig_tabs = copy.deepcopy(global_vars.TABS)
        self._orig_steps = dict(global_vars.DATA["history steps"])
        self._orig_search_tasks = dict(search.search_tasks)
        global_vars.TABS["active_tab"] = 0
        global_vars.TABS["tabs"] = [
            {"name": "Default", "history": [], "history_index": -1}
        ]
        global_vars.DATA["history steps"] = {}
        search.search_tasks.clear()

    def tearDown(self):
        global_vars.TABS.clear()
        global_vars.TABS.update(self._orig_tabs)
        global_vars.DATA["history steps"] = self._orig_steps
        search.search_tasks.clear()
        search.search_tasks.update(self._orig_search_tasks)

    @property
    def tab(self) -> dict:
        return global_vars.TABS["tabs"][0]

    def add_step(self, step_id: str, results=None) -> dict:
        """Add a history step to the tab, with results if given (a finished search)."""
        step = {"id": step_id, "ui_state": {}, "is_searching": results is None}
        if results is not None:
            step["search_results"] = results
        self.tab["history"].append(step)
        self.tab["history_index"] = len(self.tab["history"]) - 1
        global_vars.DATA["history steps"][step_id] = step
        return step

    def fail_search(self, step_id: str, get_next: bool = False) -> None:
        """Deliver an error for a search task belonging to the given step."""
        task = client_tasks.Task(
            data={"history_id": step_id, "get_next": get_next},
            app_id="1",
            task_type="search",
            status="error",
            message="Search failed",
        )
        search.search_tasks[task.task_id] = datas.SearchData(
            PREFS={},
            tempdir="",
            urlquery="",
            asset_type="model",
            scene_uuid="",
            get_next=get_next,
            page_size=1,
            blender_version="",
            history_id=step_id,
        )
        with patch.object(search.reports, "add_report"):
            search.handle_search_task_error(task)

    def history_ids(self) -> list:
        return [step["id"] for step in self.tab["history"]]

    def finish_search(self, step_id: str, asset_ids: list, state=None) -> None:
        """Store results on a step the way a finished search does, then merge."""
        step = global_vars.DATA["history steps"][step_id]
        step["ui_state"] = state or {"query": "tree"}
        step["search_results"] = [{"assetBaseId": asset_id} for asset_id in asset_ids]
        step["is_searching"] = False
        search.merge_duplicate_history_step(step_id)

    def test_failed_search_stays_in_history_with_empty_results(self):
        step = self.add_step("a")
        self.fail_search("a")
        self.assertEqual(self.history_ids(), ["a"])
        self.assertEqual(step["search_results"], [])
        self.assertTrue(step["search_failed"])
        self.assertFalse(step["is_searching"])

    def test_failed_search_does_not_show_previous_results(self):
        self.add_step("a", results=[{"assetBaseId": "x"}])
        self.add_step("b")
        self.fail_search("b")
        self.assertEqual(self.history_ids(), ["a", "b"])
        self.assertEqual(self.tab["history_index"], 1)
        self.assertEqual(search.get_search_results(), [])

    def test_repeated_failed_search_is_merged(self):
        self.add_step("a")
        self.fail_search("a")
        self.add_step("b")
        self.fail_search("b")
        self.add_step("c")
        self.fail_search("c")
        self.assertEqual(self.history_ids(), ["a"])
        self.assertEqual(self.tab["history_index"], 0)
        self.assertEqual(list(global_vars.DATA["history steps"]), ["a"])

    def test_failed_search_with_other_query_is_kept(self):
        self.add_step("a")
        self.fail_search("a")
        b = self.add_step("b")
        b["ui_state"] = {"query": "dog"}
        self.fail_search("b")
        self.assertEqual(self.history_ids(), ["a", "b"])

    def test_failed_search_after_successful_one_is_kept(self):
        self.add_step("a", results=[])
        self.add_step("b")
        self.fail_search("b")
        self.assertEqual(self.history_ids(), ["a", "b"])

    def test_failed_pagination_keeps_step_with_results(self):
        step = self.add_step("a", results=[{"assetBaseId": "x"}])
        step["is_searching"] = True
        self.fail_search("a", get_next=True)
        self.assertEqual(self.history_ids(), ["a"])
        self.assertEqual(step["search_results"], [{"assetBaseId": "x"}])
        self.assertNotIn("search_failed", step)
        self.assertFalse(step["is_searching"])

    def test_failed_refresh_keeps_existing_results(self):
        step = self.add_step("a", results=[{"assetBaseId": "x"}])
        step["is_searching"] = True
        self.fail_search("a")
        self.assertEqual(step["search_results"], [{"assetBaseId": "x"}])
        self.assertNotIn("search_failed", step)

    def test_failure_of_unknown_step_is_ignored(self):
        self.add_step("a", results=[{"assetBaseId": "x"}])
        self.fail_search("missing")
        self.assertEqual(self.history_ids(), ["a"])
        self.assertEqual(self.tab["history_index"], 0)

    def test_identical_consecutive_results_are_merged(self):
        self.add_step("a")
        self.finish_search("a", ["x", "y"])
        self.add_step("b")
        self.finish_search("b", ["x", "y"])
        self.assertEqual(self.history_ids(), ["a"])
        self.assertEqual(self.tab["history_index"], 0)
        self.assertNotIn("b", global_vars.DATA["history steps"])

    def test_successful_repeat_replaces_failed_step(self):
        self.add_step("a")
        self.fail_search("a")
        global_vars.DATA["history steps"]["a"]["ui_state"] = {"query": "tree"}
        self.add_step("b")
        self.finish_search("b", ["x", "y"])
        self.assertEqual(self.history_ids(), ["b"])
        self.assertEqual(self.tab["history_index"], 0)
        self.assertNotIn("a", global_vars.DATA["history steps"])

    def test_different_results_are_kept(self):
        self.add_step("a")
        self.finish_search("a", ["x", "y"])
        self.add_step("b")
        self.finish_search("b", ["x", "z"])
        self.assertEqual(self.history_ids(), ["a", "b"])
        self.assertEqual(self.tab["history_index"], 1)

    def test_same_results_for_different_query_are_kept(self):
        self.add_step("a")
        self.finish_search("a", ["x"], state={"query": "tree"})
        self.add_step("b")
        self.finish_search("b", ["x"], state={"query": "plant"})
        self.assertEqual(self.history_ids(), ["a", "b"])

    def test_first_step_is_never_merged(self):
        self.add_step("a")
        self.finish_search("a", ["x"])
        self.assertEqual(self.history_ids(), ["a"])

    def test_merge_keeps_index_when_step_is_not_current(self):
        self.add_step("a")
        self.finish_search("a", ["x"])
        self.add_step("b")
        self.finish_search("b", ["x"])
        self.add_step("c")
        self.finish_search("c", ["y"])
        self.assertEqual(self.history_ids(), ["a", "c"])
        self.assertEqual(self.tab["history_index"], 1)

    def test_merge_of_unknown_step_does_nothing(self):
        self.add_step("a", results=[])
        self.assertFalse(search.merge_duplicate_history_step("missing"))
        self.assertEqual(self.history_ids(), ["a"])


class TestRecoverThumbnailsFromDisk(unittest.TestCase):
    """Thumbnails whose finished task was lost are recovered from disk."""

    def setUp(self):
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self._saved_available = global_vars.DATA.get("images available")
        global_vars.DATA["images available"] = {}

    def tearDown(self):
        global_vars.DATA["images available"] = self._saved_available
        self._tmp.cleanup()

    def _write(self, name, age=10.0, content=b"img"):
        import os
        import time

        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(content)
        past = time.time() - age
        os.utime(path, (past, past))
        return path

    def _run(self, results):
        handled = []
        with (
            patch.object(search, "get_search_results", return_value=results),
            patch.object(search.paths, "get_temp_dir", return_value=self.dir),
            patch.object(
                search, "handle_thumbnail_download_task", side_effect=handled.append
            ),
        ):
            count = search.recover_thumbnails_from_disk()
        return count, handled

    def test_recovers_missing_thumbnail_on_disk(self):
        path = self._write("a_small.png")
        asset = {
            "assetBaseId": "a",
            "assetType": "scene",
            "thumbnail_small": "a_small.png",
            "thumbnail": "",
        }
        count, handled = self._run([asset])
        self.assertEqual(count, 1)
        self.assertEqual(handled[0].data["image_path"], path)
        self.assertEqual(handled[0].data["thumbnail_type"], "small")
        self.assertEqual(handled[0].status, "finished")

    def test_skips_already_known_and_missing_files(self):
        known = self._write("known.png")
        global_vars.DATA["images available"][known] = True
        assets = [
            {"assetBaseId": "k", "assetType": "scene", "thumbnail_small": "known.png"},
            {"assetBaseId": "m", "assetType": "scene", "thumbnail_small": "nope.png"},
        ]
        count, handled = self._run(assets)
        self.assertEqual(count, 0)
        self.assertEqual(handled, [])

    def test_skips_file_still_being_written(self):
        self._write("fresh.png", age=0.0)
        self._write("empty.png", content=b"")
        assets = [
            {"assetBaseId": "f", "assetType": "scene", "thumbnail_small": "fresh.png"},
            {"assetBaseId": "e", "assetType": "scene", "thumbnail_small": "empty.png"},
        ]
        count, _ = self._run(assets)
        self.assertEqual(count, 0)

    def test_skips_placeholders(self):
        self._write("p.png")
        assets = [
            {"placeholder": True, "assetType": "scene", "thumbnail_small": "p.png"}
        ]
        count, _ = self._run(assets)
        self.assertEqual(count, 0)


class TestThumbnailUpdateReachesAllAssetBars(unittest.TestCase):
    """A finished thumbnail must refresh every open asset bar, not just the last."""

    def setUp(self):
        self.asset_bar_op = search.asset_bar_op
        self._saved_available = global_vars.DATA.get("images available")
        global_vars.DATA["images available"] = {}

    def tearDown(self):
        global_vars.DATA["images available"] = self._saved_available

    def _task(self, thumbnail_type="small"):
        return client_tasks.Task(
            data={
                "assetBaseId": "a",
                "image_path": "C:/nowhere/a.png",
                "thumbnail_type": thumbnail_type,
            },
            app_id="",
            task_type="thumbnail_download",
            status="finished",
        )

    def test_small_thumbnail_updates_every_live_asset_bar(self):
        older = Mock(_finished=False)
        newer = Mock(_finished=False)
        finished = Mock(_finished=True)
        with (
            patch.object(self.asset_bar_op, "asset_bar_operator", newer),
            patch.object(
                self.asset_bar_op.BlenderKitAssetBarOperator,
                "instances",
                [older, finished, newer],
            ),
            patch.object(search.ui_bgl, "path_to_gpu_texture"),
            patch.object(search, "get_search_results", return_value=[]),
        ):
            search.handle_thumbnail_download_task(self._task())
        older.update_image.assert_called_once_with("a")
        newer.update_image.assert_called_once_with("a")
        finished.update_image.assert_not_called()

    def test_no_asset_bar_is_fine(self):
        with (
            patch.object(self.asset_bar_op, "asset_bar_operator", None),
            patch.object(self.asset_bar_op.BlenderKitAssetBarOperator, "instances", []),
            patch.object(search.ui_bgl, "path_to_gpu_texture"),
            patch.object(search, "get_search_results", return_value=[]),
        ):
            search.handle_thumbnail_download_task(self._task("full"))
        self.assertTrue(global_vars.DATA["images available"]["C:/nowhere/a.png"])
