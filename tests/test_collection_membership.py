import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .. import asset_collections, client_tasks
from .. import collection_membership as cm


ASSET = "aaaaaaaa-2222-4333-8444-555555555555"
OTHER_ASSET = "bbbbbbbb-2222-4333-8444-555555555555"
ROPES = "11111111-2222-4333-8444-555555555555"
SHIPS = "22222222-2222-4333-8444-555555555555"
FOREIGN = "33333333-2222-4333-8444-555555555555"


class TestTaskResult(unittest.TestCase):
    def test_empty_response_is_accepted(self):
        task = client_tasks.Task({}, "1", cm.TASK_MINE, result="")
        self.assertEqual(task.result, "")


class TestMembership(unittest.TestCase):
    def setUp(self):
        cm.clear()
        self.addCleanup(cm.clear)
        self.user_id = Mock(return_value="7")
        self.request = Mock()
        self.report = Mock()
        self.open_waiting = Mock()
        for patcher in (
            patch.object(cm.client_lib, "nonblocking_request", self.request),
            patch.object(cm.reports, "add_report", self.report),
            patch.object(asset_collections, "my_user_id", self.user_id),
            patch.object(asset_collections, "update_asset_bars"),
            patch.object(asset_collections, "tiles", {}),
            patch.object(asset_collections, "loads", {}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def finish(self, call, result=None, status="finished", message=""):
        """Finish the request made by the call."""
        data = {"url": call.args[0], "method": call.args[1]}
        data["json"] = call.kwargs["json_data"]
        cm.handle_request_task(
            client_tasks.Task(
                data,
                "1",
                call.kwargs["task_type"],
                status=status,
                result=result,
                message=message,
            )
        )

    def load(self, inside=()):
        cm.load(ASSET)
        mine, containing = self.request.call_args_list
        own = [
            {"uuid": ROPES, "title": "Ropes", "itemCount": 1},
            {"uuid": SHIPS, "title": "Ships", "itemCount": 2},
        ]
        self.finish(mine, {"results": own})
        self.finish(containing, {"results": [{"uuid": uuid} for uuid in inside]})
        self.request.reset_mock()

    def put_assets(self):
        self.assertEqual(self.request.call_args.args[1], "PUT")
        return self.request.call_args.kwargs["json_data"]

    def test_only_own_collections_are_ticked(self):
        self.load(inside=[ROPES, FOREIGN])
        self.assertTrue(cm.is_loaded(ASSET))
        self.assertEqual(cm.collections_with(ASSET), {ROPES})

    def test_lists_load_all_pages(self):
        cm.load(ASSET)
        mine, containing = self.request.call_args_list
        page = {"results": [{"uuid": ROPES}], "next": "http://x/?page=2"}
        self.finish(mine, page)
        self.assertFalse(cm.is_loaded(ASSET))
        self.assertTrue(self.request.call_args.args[0].endswith("/collections/?page=2"))
        self.finish(self.request.call_args, {"results": [{"uuid": SHIPS}]})
        self.finish(containing, page)
        self.assertTrue(
            self.request.call_args.args[0].endswith(f"/containing/{ASSET}/?page=2")
        )
        self.finish(self.request.call_args, {"results": [{"uuid": SHIPS}]})
        self.assertEqual(cm.collections_with(ASSET), {ROPES, SHIPS})

    def test_loading_twice_sends_nothing_new(self):
        cm.load(ASSET)
        cm.load(ASSET)
        self.assertEqual(self.request.call_count, 2)
        self.request.reset_mock()
        cm.clear()
        self.load()
        cm.load(ASSET)
        self.request.assert_not_called()

    def test_another_user_starts_empty(self):
        self.load(inside=[ROPES])
        self.user_id.return_value = "8"
        cm.load(ASSET)
        self.assertFalse(cm.is_loaded(ASSET))

    def test_adding_keeps_the_other_assets_and_their_order(self):
        self.load()
        cm.set_in_collection(ASSET, ROPES, True)
        self.assertEqual(cm.collections_with(ASSET), {ROPES})
        self.assertEqual(cm.mine[ROPES]["count"], 2)
        self.finish(
            self.request.call_args, {"revision": 4, "assetUuids": [OTHER_ASSET]}
        )
        self.assertEqual(
            self.put_assets(), {"revision": 4, "asset_uuids": [OTHER_ASSET, ASSET]}
        )
        self.finish(
            self.request.call_args, {"revision": 5, "assetUuids": [OTHER_ASSET, ASSET]}
        )
        self.report.assert_called_once_with("Added to Ropes")
        self.assertEqual(cm.pending, {})

    def test_removing_keeps_the_other_assets(self):
        self.load(inside=[ROPES])
        cm.set_in_collection(ASSET, ROPES, False)
        self.finish(
            self.request.call_args, {"revision": 4, "assetUuids": [ASSET, OTHER_ASSET]}
        )
        self.assertEqual(self.put_assets()["asset_uuids"], [OTHER_ASSET])
        self.finish(
            self.request.call_args, {"revision": 5, "assetUuids": [OTHER_ASSET]}
        )
        self.report.assert_called_once_with("Removed from Ropes")
        self.assertEqual(cm.collections_with(ASSET), set())

    def test_change_during_saving_is_saved_next(self):
        self.load()
        cm.set_in_collection(ASSET, ROPES, True)
        self.finish(self.request.call_args, {"revision": 1, "assetUuids": []})
        put = self.request.call_args
        cm.set_in_collection(ASSET, ROPES, False)
        self.assertIs(self.request.call_args, put)
        self.finish(put, {"revision": 2, "assetUuids": [ASSET]})
        self.assertEqual(self.request.call_args.args[1], "GET")
        self.finish(self.request.call_args, {"revision": 2, "assetUuids": [ASSET]})
        self.assertEqual(self.put_assets(), {"revision": 2, "asset_uuids": []})

    def test_changed_collection_is_read_again(self):
        self.load()
        cm.set_in_collection(ASSET, ROPES, True)
        self.finish(self.request.call_args, {"revision": 1, "assetUuids": []})
        self.finish(
            self.request.call_args, status="error", message="Changed (409 Conflict)"
        )
        self.assertEqual(self.request.call_args.args[1], "GET")
        self.finish(
            self.request.call_args, {"revision": 2, "assetUuids": [OTHER_ASSET]}
        )
        self.assertEqual(self.put_assets()["asset_uuids"], [OTHER_ASSET, ASSET])
        self.report.assert_not_called()

    def test_refused_change_is_loaded_again(self):
        self.load()
        cm.set_in_collection(ASSET, ROPES, True)
        self.finish(self.request.call_args, status="error", message="Too many assets")
        self.report.assert_called_once_with("Too many assets", type="ERROR")
        self.assertFalse(cm.is_loaded(ASSET))
        self.assertEqual(cm.pending, {})
        self.finish(self.request.call_args, {"results": []})
        self.assertTrue(cm.is_loaded(ASSET))
        self.assertEqual(cm.collections_with(ASSET), set())

    def test_created_collection_gets_the_asset(self):
        self.load()
        cm.create_collection("Castle", ASSET)
        self.assertEqual(self.request.call_args.args[1], "POST")
        self.finish(self.request.call_args, {"uuid": FOREIGN, "title": "Castle"})
        self.assertIn(f"{FOREIGN}/membership/", self.request.call_args.args[0])
        self.assertEqual(cm.collections_with(ASSET), {FOREIGN})

    def test_checklist_opens_once_loaded(self):
        with patch.object(cm, "_open_waiting") as opened:
            self.load()
            self.assertEqual(opened.call_count, 2)

    def test_only_assets_of_logged_in_users_can_be_collected(self):
        model = {"assetType": "model", "assetBaseId": ASSET}
        with patch.object(cm.utils, "user_logged_in", return_value=True):
            self.assertTrue(cm.can_collect(model))
            for asset_type in ("author", "collection"):
                self.assertFalse(cm.can_collect({**model, "assetType": asset_type}))
        with patch.object(cm.utils, "user_logged_in", return_value=False):
            self.assertFalse(cm.can_collect(model))

    def test_button_tells_how_many_collections_have_the_asset(self):
        self.load(inside=[ROPES, SHIPS])
        layout = Mock()
        layout.operator.return_value = SimpleNamespace()
        with patch.object(cm.utils, "user_logged_in", return_value=True):
            cm.draw_button(layout, {"assetType": "model", "assetBaseId": ASSET})
        self.assertEqual(layout.operator.call_args.kwargs["text"], "Collections (2)")
