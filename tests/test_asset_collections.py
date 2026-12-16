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


def request_task(url, result=None, status="finished", method="GET", message=""):
    return client_tasks.Task(
        data={"url": url, "method": method},
        app_id="1",
        task_type="wrappers/nonblocking_request",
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
    def test_split_urls(self):
        base = asset_collections.collections_url()
        self.assertEqual(
            asset_collections._endpoint(f"{base}?scope=mine"), ("", "list")
        )
        self.assertEqual(
            asset_collections._endpoint(f"{base}{UUID}/items/?page=2"),
            (UUID, "items"),
        )
        self.assertEqual(
            asset_collections._endpoint(f"{base}{UUID}/preview/"), (UUID, "preview")
        )
        self.assertIsNone(
            asset_collections._endpoint("https://example.com/api/v1/search/")
        )

    def test_next_page_stays_on_configured_server(self):
        url = asset_collections._same_server_url(
            "http://internal/api/v1/collections/x/items/?page=2&page_size=100",
            "x/items/",
        )
        self.assertEqual(
            url, asset_collections.collections_url("x/items/?page=2&page_size=100")
        )

    def test_other_requests_are_not_handled(self):
        task = request_task("https://example.com/api/v1/assets/1/", {})
        self.assertFalse(asset_collections.handle_request_task(task))


class TestListing(CollectionStateTest):
    def test_all_pages_become_tiles_and_covers_are_requested(self):
        asset_collections.listing.update({"scope": "bookmarked", "collections": []})
        base = asset_collections.collections_url()
        second = collection(uuid="11111111-2222-4333-8444-555555555555", title="B")
        with (
            patch.object(asset_collections, "_request") as request,
            patch.object(asset_collections, "show_tiles") as show,
        ):
            asset_collections.handle_request_task(
                request_task(
                    f"{base}?scope=bookmarked",
                    {"results": [collection()], "next": f"{base}?page=2"},
                )
            )
            show.assert_not_called()
            self.assertEqual(request.call_args.args[0], f"{base}?page=2")
            asset_collections.handle_request_task(
                request_task(f"{base}?page=2", {"results": [second], "next": None})
            )
        shown, tab_name = show.call_args.args
        self.assertEqual(
            [tile["displayName"] for tile in shown], ["Kitchen props", "B"]
        )
        self.assertEqual(tab_name, "Bookmarked collections")
        previews = [call.args[0] for call in request.call_args_list[1:]]
        self.assertEqual(
            previews,
            [
                f"{base}{UUID}/preview/",
                f"{base}11111111-2222-4333-8444-555555555555/preview/",
            ],
        )
        self.assertEqual(asset_collections.listing, {})

    def test_failed_listing_is_reported(self):
        asset_collections.listing.update({"scope": "mine", "collections": []})
        task = request_task(
            asset_collections.collections_url("?scope=mine"),
            status="error",
            message="Could not load collections: 401",
        )
        with patch.object(asset_collections.reports, "add_report") as report:
            self.assertTrue(asset_collections.handle_request_task(task))
        report.assert_called_once_with("Could not load collections: 401", type="ERROR")
        self.assertEqual(asset_collections.listing, {})

    def test_unknown_scope_is_rejected(self):
        with self.assertRaises(ValueError):
            asset_collections.show_collections("everything")


class TestCovers(CollectionStateTest):
    def test_empty_collection_shows_not_available(self):
        asset_collections.make_tile(collection())
        task = request_task(
            asset_collections.collections_url(f"{UUID}/preview/"), {"assets": []}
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
            task_type="search",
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
            asset_collections.handle_search_task(
                self.search_task("t1", [{"id": "a"}, {"id": "b"}], "next-page")
            )
            search_assets.assert_called_with(UUID, "next-page")
            asset_collections.handle_search_task(self.search_task("t2", [{"id": "c"}]))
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
            asset_collections.handle_search_task(
                client_tasks.Task(
                    data={},
                    app_id="1",
                    task_type="search",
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


class TestCollectionMiniBarOpening(unittest.TestCase):
    def setUp(self):
        self.tile = asset_collections.make_tile({"uuid": "c1", "title": "Chairs"})
        self.owner = SimpleNamespace(
            _finished=False,
            _pending_collection_mini_bar=None,
            open_mini_asset_bar=Mock(),
            drag_collection_asset=Mock(),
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
