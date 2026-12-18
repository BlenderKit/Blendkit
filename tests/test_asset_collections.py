import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .. import asset_collections, client_tasks, paths, search
from ..asset_bar import asset_bar_op, asset_drag_op
from ..asset_bar.mini_asset_bar import MiniAssetBar


UUID = "0b9a2f43-4d55-4b7a-9d55-0a4c6a0f7e11"


def collection(**extra):
    data = {
        "uuid": UUID,
        "title": "Kitchen props",
        "ownerId": 7,
        "ownerName": "Jane Doe",
        "itemCount": 3,
        "visibility": "unlisted",
        "canEdit": False,
    }
    data.update(extra)
    return data


def request_task(
    url,
    result=None,
    status="finished",
    method="GET",
    message="",
    task_type=asset_collections.TASK_LIST,
):
    return client_tasks.Task(
        data={"url": url, "method": method},
        app_id="1",
        task_type=task_type,
        status=status,
        result=result,
        message=message,
    )


class CollectionStateTest(unittest.TestCase):
    def setUp(self):
        for state in (
            asset_collections.tiles,
            asset_collections.listing,
            asset_collections.loads,
            asset_collections.search_task_collections,
        ):
            saved = dict(state)
            state.clear()
            self.addCleanup(state.update, saved)
            self.addCleanup(state.clear)


class TestTiles(CollectionStateTest):
    def test_tile_looks_like_a_search_result(self):
        tile = asset_collections.make_tile(collection())
        self.assertEqual(tile["assetType"], "collection")
        self.assertEqual(tile["assetBaseId"], UUID)
        self.assertEqual(tile["displayName"], "Kitchen props")
        self.assertEqual(tile["author"], {"id": "7", "fullName": "Jane Doe"})
        self.assertEqual(tile["itemCount"], 3)
        self.assertTrue(tile["thumbnail_small"].endswith(".pending"))
        self.assertTrue(asset_collections.is_collection(tile))
        self.assertFalse(asset_bar_op.is_asset_tile(tile))
        self.assertTrue(asset_bar_op.is_asset_tile({"assetType": "model"}))

    def test_refreshed_tile_keeps_downloaded_cover(self):
        asset_collections.make_tile(collection())["thumbnail_small"] = "cover.jpg"
        self.assertEqual(
            asset_collections.make_tile(collection())["thumbnail_small"], "cover.jpg"
        )

    def test_tooltip_data_is_laid_out_like_an_author(self):
        tile = asset_collections.make_tile(collection(description="Pots and pans"))
        asset_bar_op.get_tooltip_data(tile)
        data = tile["tooltip_data"]
        self.assertTrue(data["is_author"])
        self.assertEqual(data["asset_count"], 3)
        self.assertEqual(data["about_me"], "by Jane Doe\nPots and pans")

    def test_untitled_collection_gets_a_name(self):
        self.assertEqual(
            asset_collections.make_tile(collection(title=""))["displayName"],
            "Untitled collection",
        )


class TestEndpoints(unittest.TestCase):
    def testcollection_uuid_of_urls(self):
        base = asset_collections.collections_url()
        for path, uuid in (
            ("?scope=mine", ""),
            (f"{UUID}/items/?page=2", UUID),
            (f"{UUID}/preview/", UUID),
        ):
            self.assertEqual(asset_collections.collection_uuid(base + path), uuid)

    def test_next_page_stays_on_configured_server(self):
        url = asset_collections.same_server_url(
            "http://internal/api/v1/collections/x/items/?page=2&page_size=100",
            "x/items/",
        )
        self.assertEqual(
            url, asset_collections.collections_url("x/items/?page=2&page_size=100")
        )

    def test_requests_tell_the_client_their_task_type(self):
        with (
            patch.object(
                asset_collections.client_lib, "nonblocking_request"
            ) as request,
            patch.object(asset_collections, "update_asset_bars"),
            patch.object(asset_collections, "bookmarked_uuids", set()),
        ):
            asset_collections.set_bookmark(UUID, True)
        self.assertEqual(request.call_args.args[1], "PUT")
        self.assertEqual(
            request.call_args.kwargs["task_type"], asset_collections.TASK_BOOKMARK
        )

    def test_asset_search_has_its_own_task_type(self):
        with (
            patch.object(
                asset_collections.client_lib,
                "asset_search",
                return_value={"task_id": "t1"},
            ) as asset_search,
            patch.dict(asset_collections.search_task_collections, clear=True),
        ):
            asset_collections._search_assets(UUID)
            self.assertEqual(asset_collections.search_task_collections, {"t1": UUID})
        self.assertEqual(
            asset_search.call_args.args[0].task_type,
            asset_collections.TASK_SEARCH_ASSETS,
        )


class TestListing(CollectionStateTest):
    def setUp(self):
        super().setUp()
        self.step = {"id": "step-1"}
        steps = {"step-1": self.step}
        patcher = patch.object(search, "get_history_step", side_effect=steps.get)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(asset_collections, "_open_asset_bar")
        self.open_bar = patcher.start()
        self.addCleanup(patcher.stop)
        self.base = asset_collections.collections_url()

    def search(
        self, scope="ALL", keywords="", get_next=False, logged_in=True, bookmarks=False
    ):
        wm = SimpleNamespace(
            blenderkitUI=SimpleNamespace(
                search_keywords=keywords, search_bookmarks=bookmarks
            ),
            blenderkit_collection=SimpleNamespace(collection_scope=scope),
        )
        with (
            patch.object(
                asset_collections.bpy, "context", SimpleNamespace(window_manager=wm)
            ),
            patch.object(
                asset_collections.utils, "user_logged_in", return_value=logged_in
            ),
            patch.object(asset_collections, "_request") as request,
            patch.object(asset_collections, "load_bookmarked") as self.load_bookmarked,
            patch.object(asset_collections.reports, "add_report"),
        ):
            asset_collections.search_collections(self.step, get_next=get_next)
        return request

    def test_search_sends_scope_and_keywords(self):
        request = self.search(scope="MINE", keywords="red chairs")
        self.assertEqual(
            request.call_args.args[0],
            f"{self.base}?scope=mine&page_size=50&ordering=-modified&search=red+chairs",
        )
        self.assertTrue(self.step["is_searching"])
        self.load_bookmarked.assert_called_once()

    def test_others_hides_own_collections(self):
        with patch.object(asset_collections, "my_user_id", return_value="7"):
            request = self.search(scope="OTHERS")
        self.assertEqual(
            request.call_args.args[0],
            f"{self.base}?scope=all&page_size=50&ordering=-modified",
        )
        theirs = collection(uuid="11111111-2222-4333-8444-555555555555", ownerId=8)
        with patch.object(asset_collections, "_request"):
            asset_collections.handle_request_task(
                request_task(
                    f"{self.base}?scope=all",
                    {"results": [collection(), theirs], "count": 5},
                )
            )
        self.assertEqual(
            [tile["author"]["id"] for tile in self.step["search_results"]], ["8"]
        )
        self.assertEqual(self.step["search_results_orig"]["count"], 4)

    def test_results_are_sorted_by_the_chosen_date(self):
        old = collection(created="2026-01-01T10:00:00+01:00", title="Old")
        new = collection(
            uuid="11111111-2222-4333-8444-555555555555",
            created="2026-12-01T10:00:00+01:00",
            title="New",
        )
        asset_collections.listing.update(
            {"step_id": "step-1", "get_next": False, "order": "-created"}
        )
        with patch.object(asset_collections, "_request"):
            asset_collections.handle_request_task(
                request_task(f"{self.base}?scope=all", {"results": [old, new]})
            )
        names = [tile["displayName"] for tile in self.step["search_results"]]
        self.assertEqual(names, ["New", "Old"])

    def test_tiles_without_dates_sort_last(self):
        dated = {"modified": "2026-01-01T10:00:00+00:00", "name": "dated"}
        undated = {"modified": "", "name": "undated"}
        for order in asset_collections.ORDERS:
            if order.endswith("modified"):
                result = asset_collections.sort_tiles([undated, dated], order)
                self.assertEqual(result[-1]["name"], "undated", order)

    def test_others_works_without_login(self):
        request = self.search(scope="OTHERS", logged_in=False)
        request.assert_called_once()

    def test_bookmarks_toggle_lists_bookmarked_collections(self):
        request = self.search(bookmarks=True)
        self.assertEqual(
            request.call_args.args[0],
            f"{self.base}?scope=bookmarked&page_size=50&ordering=-modified",
        )

    def test_my_bookmarked_collections(self):
        with patch.object(asset_collections, "my_user_id", return_value="7"):
            self.search(scope="MINE", bookmarks=True)
        theirs = collection(uuid="11111111-2222-4333-8444-555555555555", ownerId=8)
        with patch.object(asset_collections, "_request"):
            asset_collections.handle_request_task(
                request_task(
                    f"{self.base}?scope=bookmarked",
                    {"results": [collection(), theirs], "count": 2},
                )
            )
        self.assertEqual(
            [tile["author"]["id"] for tile in self.step["search_results"]], ["7"]
        )
        self.assertEqual(self.step["search_results_orig"]["count"], 1)

    def test_bookmarks_need_login(self):
        request = self.search(bookmarks=True, logged_in=False)
        request.assert_not_called()
        self.assertEqual(self.step["search_results"], [])

    def test_own_scopes_need_login(self):
        request = self.search(scope="MINE", logged_in=False)
        request.assert_not_called()
        self.assertEqual(self.step["search_results"], [])
        self.assertFalse(self.step["is_searching"])

    def test_results_fill_the_step_and_covers_are_requested(self):
        self.search()
        with patch.object(asset_collections, "_request") as request:
            asset_collections.handle_request_task(
                request_task(
                    f"{self.base}?scope=all",
                    {
                        "results": [collection()],
                        "count": 3,
                        "next": f"{self.base}?page=2",
                    },
                )
            )
        self.assertEqual(
            [tile["displayName"] for tile in self.step["search_results"]],
            ["Kitchen props"],
        )
        self.assertEqual(self.step["search_results_orig"]["count"], 3)
        self.assertFalse(self.step["is_searching"])
        self.assertEqual(request.call_args.args[0], f"{self.base}{UUID}/preview/")
        self.assertEqual(asset_collections.listing, {})

    def test_next_page_replaces_placeholders(self):
        first = asset_collections.make_tile(collection())
        self.step["search_results"] = [first, {"placeholder": True}]
        self.step["search_results_orig"] = {"next": f"{self.base}?page=2&scope=all"}
        request = self.search(get_next=True)
        self.assertEqual(request.call_args.args[0], f"{self.base}?page=2&scope=all")
        second = collection(uuid="11111111-2222-4333-8444-555555555555", title="B")
        with patch.object(asset_collections, "_request"):
            asset_collections.handle_request_task(
                request_task(f"{self.base}?page=2", {"results": [second], "next": None})
            )
        self.assertEqual(
            [tile["displayName"] for tile in self.step["search_results"]],
            ["Kitchen props", "B"],
        )
        self.open_bar.assert_called_once_with(reset_scroll=False)

    def test_results_of_an_abandoned_search_are_dropped(self):
        asset_collections.listing.update({"step_id": "gone", "get_next": False})
        with patch.object(asset_collections, "_request"):
            asset_collections.handle_request_task(
                request_task(f"{self.base}?scope=all", {"results": [collection()]})
            )
        self.assertNotIn("search_results", self.step)
        self.open_bar.assert_not_called()

    def test_failed_listing_is_reported(self):
        self.search()
        task = request_task(
            asset_collections.collections_url("?scope=mine"),
            status="error",
            message="Could not load collections: 401",
        )
        with patch.object(asset_collections.reports, "add_report") as report:
            asset_collections.handle_request_task(task)
        report.assert_called_once_with("Could not load collections: 401", type="ERROR")
        self.assertEqual(self.step["search_results"], [])
        self.assertFalse(self.step["is_searching"])
        self.assertEqual(asset_collections.listing, {})

    def test_unknown_scope_is_rejected(self):
        with self.assertRaises(ValueError):
            asset_collections.show_collections("everything")

    def test_placeholders_are_not_collection_tiles(self):
        self.assertFalse(
            asset_collections.is_collection(
                {"assetType": "collection", "placeholder": True}
            )
        )


class TestCovers(CollectionStateTest):
    def test_empty_collection_shows_not_available(self):
        asset_collections.make_tile(collection())
        task = request_task(
            asset_collections.collections_url(f"{UUID}/preview/"),
            {"assets": []},
            task_type=asset_collections.TASK_PREVIEW,
        )
        asset_collections.handle_request_task(task)
        tile = asset_collections.tiles[UUID]
        path = os.path.join(paths.get_thumbnail_dir(tile), tile["thumbnail_small"])
        self.assertIs(
            asset_collections.global_vars.DATA["images available"].get(path), False
        )
        self.assertTrue(tile["thumbnail_small"].endswith(".none"))


class TestCollectionAssets(CollectionStateTest):
    def tile(self):
        return asset_collections.make_tile(collection())

    def search_task(self, task_id, results, next_url=None):
        asset_collections.search_task_collections[task_id] = UUID
        return client_tasks.Task(
            data={},
            app_id="1",
            task_type=asset_collections.TASK_SEARCH_ASSETS,
            task_id=task_id,
            status="finished",
            result={"results": results, "next": next_url, "count": len(results)},
        )

    def test_assets_are_sorted_in_owner_order_once_both_parts_arrive(self):
        ready = Mock()
        parsed = lambda result: {"assetBaseId": result["id"], "assetType": "model"}
        with (
            patch.object(asset_collections, "_search_assets") as search_assets,
            patch.object(asset_collections, "_request"),
            patch.object(asset_collections.reports, "add_report"),
            patch.object(search, "parse_result", side_effect=parsed),
            patch.object(search, "restore_addon_variant_metadata"),
            patch.object(search, "remember_assets") as remember,
        ):
            asset_collections.load_assets(self.tile(), ready)
            search_assets.assert_called_once_with(UUID)
            asset_collections.handle_search_assets_task(
                self.search_task("t1", [{"id": "a"}, {"id": "b"}], "next-page")
            )
            search_assets.assert_called_with(UUID, "next-page")
            asset_collections.handle_search_assets_task(
                self.search_task("t2", [{"id": "c"}])
            )
            ready.assert_not_called()
            asset_collections.handle_request_task(
                request_task(
                    asset_collections.collections_url(f"{UUID}/items/"),
                    {
                        "results": [
                            {"assetUuid": "c", "position": 0},
                            {"assetUuid": "a", "position": 1},
                        ],
                        "next": None,
                    },
                    task_type=asset_collections.TASK_ITEMS,
                )
            )
        tile, assets = ready.call_args.args
        self.assertEqual([asset["assetBaseId"] for asset in assets], ["c", "a", "b"])
        thumbnail_dir = paths.get_temp_dir(asset_collections.ASSETS_DIR)
        self.assertTrue(all(a["thumbnail_dir"] == thumbnail_dir for a in assets))
        remember.assert_called_once_with(assets)

        # Opening again uses the loaded assets.
        again = Mock()
        asset_collections.load_assets(tile, again)
        again.assert_called_once_with(tile, assets)

    def test_failed_search_forgets_the_collection(self):
        with (
            patch.object(asset_collections, "_search_assets"),
            patch.object(asset_collections, "_request"),
            patch.object(asset_collections.reports, "add_report") as report,
        ):
            asset_collections.load_assets(self.tile(), Mock())
            asset_collections.search_task_collections["t1"] = UUID
            asset_collections.handle_search_assets_task(
                client_tasks.Task(
                    data={},
                    app_id="1",
                    task_type=asset_collections.TASK_SEARCH_ASSETS,
                    task_id="t1",
                    status="error",
                    message="Search failed",
                )
            )
        self.assertNotIn(UUID, asset_collections.loads)
        report.assert_called_with("Search failed", type="ERROR")

    def test_sort_keeps_unknown_assets_at_the_end_in_order(self):
        assets = [{"assetBaseId": x} for x in ("x", "b", "y", "a")]
        ordered = asset_collections.sort_assets(assets, {"a": 0, "b": 1})
        self.assertEqual([a["assetBaseId"] for a in ordered], ["a", "b", "x", "y"])


class TestKnownAssets(unittest.TestCase):
    def setUp(self):
        saved = dict(search.known_assets)
        self.addCleanup(search.known_assets.update, saved)
        self.addCleanup(search.known_assets.clear)

    def test_remembered_assets_are_found_by_base_id(self):
        asset = {"assetBaseId": "abc", "assetType": "model"}
        search.remember_assets([asset, {"assetType": "model"}])
        self.assertIs(search.get_known_asset("abc"), asset)
        self.assertIsNone(search.get_known_asset("missing"))

    def test_thumbnail_dir_override(self):
        self.assertEqual(
            paths.get_thumbnail_dir({"assetType": "model", "thumbnail_dir": "D"}), "D"
        )
        self.assertEqual(
            paths.get_thumbnail_dir({"assetType": "model"}),
            paths.get_temp_dir("model_search"),
        )


class TestMiniBarDrag(unittest.TestCase):
    def test_press_starts_drag_instead_of_select(self):
        owner = SimpleNamespace(on_drag=Mock())
        widget = SimpleNamespace(asset_data={"assetBaseId": "abc"})
        MiniAssetBar.start_drag(owner, widget)
        owner.on_drag.assert_called_once_with({"assetBaseId": "abc"})

    def test_drag_operator_gets_base_id(self):
        source = asset_drag_op.AssetDragOperator.asset_source
        self.assertEqual(
            source(SimpleNamespace(asset_base_id="abc", asset_search_index=3)),
            {"asset_index": -1, "asset_base_id": "abc"},
        )
        self.assertEqual(
            source(
                SimpleNamespace(asset_base_id="", asset_search_index=3),
                "asset_search_index",
            ),
            {"asset_search_index": 3},
        )


class TestCollectionPrice(unittest.TestCase):
    def label(self, **collection):
        tile = asset_collections.make_tile(dict({"uuid": "p1"}, **collection))
        result = asset_collections.price_label(tile)
        return result[0].strip() if result else None

    def test_free_collections_show_no_price(self):
        self.assertIsNone(self.label())
        self.assertIsNone(self.label(price=None))
        self.assertIsNone(self.label(price="0.00"))
        self.assertIsNone(self.label(price="not a price"))

    def test_price_is_shown_until_owned(self):
        self.assertEqual(self.label(price="12.00"), "$12")
        self.assertEqual(self.label(price="4.99"), "$4.99")
        self.assertEqual(self.label(price="12.00", owned=True), "\u2713")
        self.assertEqual(self.label(price="12.00", canEdit=True), "\u2713")


class TestCollectionBookmarks(CollectionStateTest):
    OTHER = "11111111-2222-4333-8444-555555555555"

    def setUp(self):
        super().setUp()
        self.ui_props = SimpleNamespace(search_bookmarks=False)
        self.step = {"search_results": []}
        self.request = Mock()
        self.logged_in = Mock(return_value=True)
        wm = SimpleNamespace(blenderkitUI=self.ui_props)
        for patcher in (
            patch.object(asset_collections, "bookmarked_uuids", set()),
            patch.object(asset_collections, "bookmarked_loading", None),
            patch.object(asset_collections, "_request", self.request),
            patch.object(asset_collections, "update_asset_bars"),
            patch.object(asset_collections, "_open_asset_bar"),
            patch.object(asset_collections, "my_user_id", return_value="7"),
            patch.object(asset_collections.utils, "user_logged_in", self.logged_in),
            patch.object(asset_collections.reports, "add_report"),
            patch.object(
                asset_collections.bpy, "context", SimpleNamespace(window_manager=wm)
            ),
            patch.object(search, "get_active_history_step", return_value=self.step),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def finish(self, task_type, result=None, **extra):
        url = asset_collections.collections_url(f"{UUID}/bookmark/")
        if task_type == asset_collections.TASK_BOOKMARKED:
            url = asset_collections.collections_url("?scope=bookmarked")
        asset_collections.handle_request_task(
            request_task(url, result, task_type=task_type, **extra)
        )

    def test_own_collections_cannot_be_bookmarked(self):
        own = asset_collections.make_tile(collection(ownerId=7))
        theirs = asset_collections.make_tile(collection(ownerId=8))
        self.assertFalse(asset_collections.can_bookmark(own))
        self.assertTrue(asset_collections.can_bookmark(theirs))
        self.assertFalse(asset_collections.can_bookmark({"assetType": "model"}))

    def test_all_pages_of_bookmarks_are_loaded(self):
        asset_collections.bookmarked_uuids.add("gone")
        asset_collections.load_bookmarked()
        self.finish(
            asset_collections.TASK_BOOKMARKED,
            {"results": [{"uuid": UUID}], "next": "http://x/?page=2&scope=bookmarked"},
        )
        self.assertIn("page=2", self.request.call_args.args[0])
        self.finish(
            asset_collections.TASK_BOOKMARKED,
            {"results": [{"uuid": self.OTHER}], "next": None},
        )
        self.assertEqual(asset_collections.bookmarked_uuids, {UUID, self.OTHER})
        self.logged_in.return_value = False
        self.assertFalse(asset_collections.is_bookmarked(UUID))

    def test_outdated_list_does_not_undo_a_new_bookmark(self):
        asset_collections.load_bookmarked()
        asset_collections.set_bookmark(UUID, True)
        self.finish(asset_collections.TASK_BOOKMARKED, {"results": []})
        self.assertTrue(asset_collections.is_bookmarked(UUID))

    def test_refused_bookmark_is_checked_again(self):
        asset_collections.set_bookmark(UUID, True)
        self.finish(asset_collections.TASK_BOOKMARK, status="error", message="No")
        self.finish(asset_collections.TASK_BOOKMARKED, {"results": []})
        self.assertFalse(asset_collections.is_bookmarked(UUID))

    def test_removed_bookmark_drops_the_tile_only_from_bookmarks(self):
        tile = asset_collections.make_tile(collection(ownerId=8))
        self.step["search_results"] = [tile]
        asset_collections.set_bookmark(UUID, False)
        self.assertEqual(self.step["search_results"], [tile])
        self.ui_props.search_bookmarks = True
        asset_collections.set_bookmark(UUID, False)
        self.assertEqual(self.step["search_results"], [])

    def test_button_shows_on_hover_and_stays_when_bookmarked(self):
        tile = asset_collections.make_tile(collection(ownerId=8))
        own = asset_collections.make_tile(collection(uuid=self.OTHER, ownerId=7))
        self.step["search_results"] = [tile, own]
        op = asset_bar_op.BlenderKitAssetBarOperator

        def visible(index, hovered):
            button = SimpleNamespace(asset_index=index, set_image=Mock())
            op.update_bookmark_icon(
                SimpleNamespace(active_index=index if hovered else -1), button
            )
            return button.visible

        self.assertFalse(visible(0, hovered=False))
        self.assertTrue(visible(0, hovered=True))
        self.assertFalse(visible(1, hovered=True))
        with patch.object(search, "get_search_results", return_value=[tile]):
            op.bookmark_asset(SimpleNamespace(), SimpleNamespace(asset_index=0))
        self.assertTrue(visible(0, hovered=False))

    def test_leaving_a_tile_keeps_the_index_of_a_scrolled_bar(self):
        tile = SimpleNamespace(
            button_index=1,
            bookmark_button=SimpleNamespace(),
            author_button=SimpleNamespace(),
        )
        owner = SimpleNamespace(
            _resize_dragging=False,
            active_index=-1,
            scroll_offset=10,
            update_bookmark_icon=Mock(),
        )
        asset_bar_op.BlenderKitAssetBarOperator.exit_button(owner, tile)
        self.assertEqual(tile.bookmark_button.asset_index, 11)
        self.assertEqual(tile.author_button.asset_index, 11)


class TestCollectionClick(unittest.TestCase):
    def click(self, preference, shift, badge=False):
        """Click a collection tile, or its badge; return the mode it opens in."""
        tile = asset_collections.make_tile({"uuid": "c1", "title": "Chairs"})
        preferences = SimpleNamespace(collection_click=preference)
        context = SimpleNamespace(
            preferences=SimpleNamespace(
                addons={
                    asset_bar_op._ADDON_PACKAGE: SimpleNamespace(
                        preferences=preferences
                    )
                }
            ),
            window_manager=SimpleNamespace(
                blenderkitUI=SimpleNamespace(dragging=False)
            ),
        )
        owner = SimpleNamespace(
            shift_pressed=shift, scroll_offset=2, open_collection=Mock()
        )
        op = asset_bar_op.BlenderKitAssetBarOperator
        with (
            patch.object(asset_bar_op.bpy, "context", context),
            patch.object(search, "get_search_results", return_value=[{}, {}, tile]),
        ):
            if badge:
                op.open_collection_from_badge(owner, SimpleNamespace(asset_index=2))
            else:
                op.drag_drop_asset(owner, SimpleNamespace(button_index=0))
        owner.open_collection.assert_called_once()
        self.assertEqual(owner.open_collection.call_args.args, (2,))
        return owner.open_collection.call_args.kwargs["mode"]

    def test_shift_click_opens_the_other_way(self):
        for badge in (False, True):
            with self.subTest(badge=badge):
                self.assertEqual(self.click("MINI_BAR", False, badge), "MINI_BAR")
                self.assertEqual(self.click("MINI_BAR", True, badge), "SEARCH")
                self.assertEqual(self.click("SEARCH", False, badge), "SEARCH")
                self.assertEqual(self.click("SEARCH", True, badge), "MINI_BAR")


class TestCollectionMiniBarOpening(unittest.TestCase):
    def setUp(self):
        self.tile = asset_collections.make_tile({"uuid": "c1", "title": "Chairs"})
        self.owner = SimpleNamespace(
            _finished=False,
            _pending_collection_mini_bar=None,
            open_mini_asset_bar=Mock(),
            drag_collection_asset=Mock(),
            show_collection_asset_details=Mock(),
        )
        op = asset_bar_op.BlenderKitAssetBarOperator
        self.owner.open_pending = lambda: op.open_pending_collection_mini_bar(
            self.owner
        )
        self.show = lambda index, assets: op.show_collection_mini_bar(
            self.owner, index, self.tile, assets
        )

    def test_opens_on_next_modal_event(self):
        assets = [{"assetBaseId": "a"}]
        with (
            patch.object(asset_bar_op, "region_redraw"),
            patch.object(search, "get_search_results", return_value=[self.tile]),
        ):
            self.show(0, assets)
            # Loaded in a timer: no area yet, so nothing is drawn there.
            self.owner.open_mini_asset_bar.assert_not_called()
            self.owner.open_pending()
            self.owner.open_pending()
        self.owner.open_mini_asset_bar.assert_called_once()
        self.assertEqual(
            self.owner.open_mini_asset_bar.call_args[0][:2], (assets, "Chairs")
        )
        options = self.owner.open_mini_asset_bar.call_args.kwargs
        # Sold as a set: names under the tiles, no per-asset prices.
        self.assertTrue(options["show_names"])
        self.assertIs(options["on_context"], self.owner.show_collection_asset_details)

    def test_skipped_when_results_changed(self):
        with (
            patch.object(asset_bar_op, "region_redraw"),
            patch.object(
                search, "get_search_results", return_value=[{"assetType": "model"}]
            ),
        ):
            self.show(0, [{"assetBaseId": "a"}])
            self.owner.open_pending()
        self.owner.open_mini_asset_bar.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class TestCollectionAssetDetails(unittest.TestCase):
    def test_mini_bar_stays_open_under_details(self):
        mini = SimpleNamespace(entered=True)
        owner = SimpleNamespace(
            mini_asset_bar=mini,
            close_mini_asset_bar=Mock(),
            hide_tooltip=Mock(),
        )
        op = asset_bar_op.BlenderKitAssetBarOperator
        owner.keep_mini_bar_behind_popup = lambda: op.keep_mini_bar_behind_popup(owner)
        with patch.object(asset_bar_op, "bpy") as fake_bpy:
            op.show_collection_asset_details(owner, {"assetBaseId": "a"})
        fake_bpy.ops.wm.blenderkit_asset_popup.assert_called_once_with(
            "INVOKE_DEFAULT", asset_base_id="a"
        )
        owner.close_mini_asset_bar.assert_not_called()
        # Closes only once the cursor came back and left again.
        self.assertFalse(mini.entered)
