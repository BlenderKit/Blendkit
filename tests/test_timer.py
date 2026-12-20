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

import os
import unittest
from types import SimpleNamespace
from unittest import mock

import requests


# ``test.py`` imports this as ``<addon>.tests.<name>``; strip ``.tests`` so
# ``__package__`` is the add-on's own module - needed by the relative import
# and any ``bpy...addons[__package__]`` lookups below. Scanning ``addons`` for
# "blenderkit" is unreliable when several blenderkit* add-ons are enabled.
if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]
from . import client_tasks, global_vars, timer, ui_panels


def make_task(task_type="search", status="finished", data=None, result=None):
    """Build a minimal ``client_tasks.Task`` for dispatch tests."""
    return client_tasks.Task(
        data=data if data is not None else {},
        app_id="app",
        task_type=task_type,
        status=status,
        result=result if result is not None else {},
    )


class TestThreadCommunicationEnabled(unittest.TestCase):
    def test_both_flags_true(self):
        prefs = SimpleNamespace(experimental_features=True, thread_communication=True)
        self.assertTrue(timer._thread_communication_enabled(prefs))

    def test_experimental_off(self):
        prefs = SimpleNamespace(experimental_features=False, thread_communication=True)
        self.assertFalse(timer._thread_communication_enabled(prefs))

    def test_thread_flag_off(self):
        prefs = SimpleNamespace(experimental_features=True, thread_communication=False)
        self.assertFalse(timer._thread_communication_enabled(prefs))

    def test_missing_attributes_default_false(self):
        prefs = SimpleNamespace()
        self.assertFalse(timer._thread_communication_enabled(prefs))

    def test_returns_bool_not_truthy_value(self):
        prefs = SimpleNamespace(experimental_features=1, thread_communication=2)
        result = timer._thread_communication_enabled(prefs)
        self.assertIs(result, True)


class TestUpdateTrustedCACerts(unittest.TestCase):
    def setUp(self):
        # Preserve and restore whatever was set before the test.
        self._saved = {
            key: os.environ.get(key) for key in ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE")
        }

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_sets_both_env_vars(self):
        timer.update_trusted_CA_certs("/path/to/certs.pem")
        self.assertEqual(os.environ["REQUESTS_CA_BUNDLE"], "/path/to/certs.pem")
        self.assertEqual(os.environ["CURL_CA_BUNDLE"], "/path/to/certs.pem")

    def test_empty_string_clears_env_vars(self):
        os.environ["REQUESTS_CA_BUNDLE"] = "x"
        os.environ["CURL_CA_BUNDLE"] = "y"
        timer.update_trusted_CA_certs("")
        self.assertNotIn("REQUESTS_CA_BUNDLE", os.environ)
        self.assertNotIn("CURL_CA_BUNDLE", os.environ)

    def test_empty_string_when_already_unset(self):
        os.environ.pop("REQUESTS_CA_BUNDLE", None)
        os.environ.pop("CURL_CA_BUNDLE", None)
        # Must not raise even though the keys are absent.
        timer.update_trusted_CA_certs("")
        self.assertNotIn("REQUESTS_CA_BUNDLE", os.environ)


class TestMaybeStartClient(unittest.TestCase):
    def setUp(self):
        self._saved_attempt = timer._last_client_start_attempt
        timer._last_client_start_attempt = 0.0

    def tearDown(self):
        timer._last_client_start_attempt = self._saved_attempt

    def test_skips_when_process_alive(self):
        with (
            mock.patch.object(
                timer.client_lib, "is_client_process_alive", return_value=True
            ),
            mock.patch.object(timer.client_lib, "start_blenderkit_client") as start,
        ):
            result = timer._maybe_start_client()
        self.assertTrue(result)
        start.assert_not_called()

    def test_starts_when_not_alive_and_no_recent_attempt(self):
        with (
            mock.patch.object(
                timer.client_lib, "is_client_process_alive", return_value=False
            ),
            mock.patch.object(timer.client_lib, "start_blenderkit_client") as start,
            mock.patch.object(timer.time, "monotonic", return_value=1000.0),
        ):
            result = timer._maybe_start_client()
        self.assertTrue(result)
        start.assert_called_once()
        self.assertEqual(timer._last_client_start_attempt, 1000.0)

    def test_rate_limited_when_recent_attempt(self):
        timer._last_client_start_attempt = 100.0
        with (
            mock.patch.object(
                timer.client_lib, "is_client_process_alive", return_value=False
            ),
            mock.patch.object(timer.client_lib, "start_blenderkit_client") as start,
            mock.patch.object(
                timer.time,
                "monotonic",
                return_value=100.0 + timer.CLIENT_RESTART_MIN_INTERVAL - 0.1,
            ),
        ):
            result = timer._maybe_start_client()
        self.assertTrue(result)
        start.assert_not_called()

    def test_permission_error_returns_false(self):
        with (
            mock.patch.object(
                timer.client_lib, "is_client_process_alive", return_value=False
            ),
            mock.patch.object(
                timer.client_lib,
                "start_blenderkit_client",
                side_effect=PermissionError("denied"),
            ),
            mock.patch.object(timer.time, "monotonic", return_value=5000.0),
        ):
            result = timer._maybe_start_client()
        self.assertFalse(result)


class TestHandleFailedReports(unittest.TestCase):
    def setUp(self):
        self._saved_failed = global_vars.CLIENT_FAILED_REPORTS
        self._saved_accessible = global_vars.CLIENT_ACCESSIBLE
        self._saved_proc = global_vars.client_process
        global_vars.CLIENT_FAILED_REPORTS = 0
        global_vars.CLIENT_ACCESSIBLE = True
        # No spawned Client by default so the dead-process fast path stays inert.
        global_vars.client_process = None

    def tearDown(self):
        global_vars.CLIENT_FAILED_REPORTS = self._saved_failed
        global_vars.CLIENT_ACCESSIBLE = self._saved_accessible
        global_vars.client_process = self._saved_proc

    def test_sets_client_inaccessible_and_increments(self):
        with mock.patch.object(timer, "_maybe_start_client", return_value=True):
            timer.handle_failed_reports(requests.ConnectionError("refused"))
        self.assertFalse(global_vars.CLIENT_ACCESSIBLE)
        self.assertEqual(global_vars.CLIENT_FAILED_REPORTS, 1)

    def test_first_connection_error_starts_client(self):
        with mock.patch.object(
            timer, "_maybe_start_client", return_value=True
        ) as start:
            delay = timer.handle_failed_reports(requests.ConnectionError("refused"))
        start.assert_called_once()
        self.assertEqual(delay, 0.1)

    def test_first_http_error_reorders_ports(self):
        with (
            mock.patch.object(timer, "_maybe_start_client", return_value=True),
            mock.patch.object(timer.client_lib, "reorder_ports") as reorder,
        ):
            timer.handle_failed_reports(requests.HTTPError("occupied"))
        reorder.assert_called_once()

    def test_first_report_permission_error_backs_off(self):
        with mock.patch.object(timer, "_maybe_start_client", return_value=False):
            delay = timer.handle_failed_reports(requests.ConnectionError("refused"))
        self.assertEqual(delay, 5.0)

    def test_backoff_scales_up_to_ten(self):
        global_vars.CLIENT_FAILED_REPORTS = 4  # becomes 5 inside
        delay = timer.handle_failed_reports(Exception("boom"))
        self.assertEqual(global_vars.CLIENT_FAILED_REPORTS, 5)
        self.assertAlmostEqual(delay, 0.5)

    def test_capped_at_thirty_seconds(self):
        # 405 -> 406 inside; 406 % 10 == 6 hits the log-only branch and avoids
        # any real client restart / port reordering.
        global_vars.CLIENT_FAILED_REPORTS = 405
        saved_running = global_vars.CLIENT_RUNNING
        try:
            with mock.patch.object(
                timer.client_lib,
                "check_blenderkit_client_return_code",
                return_value=(0, "ok"),
            ):
                delay = timer.handle_failed_reports(Exception("boom"))
        finally:
            global_vars.CLIENT_RUNNING = saved_running
        self.assertEqual(delay, 30.0)

    def test_dead_client_switches_port_immediately(self):
        # The spawned Client exited (poll() returns a code) - within the startup
        # window we must not keep polling the dead port; reorder and restart now.
        global_vars.CLIENT_FAILED_REPORTS = 1  # becomes 2 inside
        global_vars.client_process = mock.Mock(poll=mock.Mock(return_value=41))
        with (
            mock.patch.object(
                timer.client_lib,
                "check_blenderkit_client_return_code",
                return_value=(41, "Other networking problem."),
            ),
            mock.patch.object(timer.client_lib, "reorder_ports") as reorder,
            mock.patch.object(timer, "_maybe_start_client", return_value=True) as start,
        ):
            delay = timer.handle_failed_reports(Exception("boom"))
        reorder.assert_called_once()
        start.assert_called_once_with(force=True)
        self.assertEqual(delay, 0.1)

    def test_alive_client_uses_normal_backoff(self):
        # A still-booting Client (poll() is None) must NOT trigger the fast path.
        global_vars.CLIENT_FAILED_REPORTS = 4  # becomes 5 inside
        global_vars.client_process = mock.Mock(poll=mock.Mock(return_value=None))
        with mock.patch.object(timer, "_maybe_start_client") as start:
            delay = timer.handle_failed_reports(Exception("boom"))
        start.assert_not_called()
        self.assertAlmostEqual(delay, 0.5)


class TestHandleBusyClient(unittest.TestCase):
    def setUp(self):
        self._saved_busy = timer._client_busy_since
        timer._client_busy_since = None

    def tearDown(self):
        timer._client_busy_since = self._saved_busy

    def test_read_timeout_with_alive_process_is_busy(self):
        with mock.patch.object(
            timer.client_lib, "is_client_process_alive", return_value=True
        ):
            self.assertTrue(timer._handle_busy_client(requests.ReadTimeout("slow")))
        self.assertIsNotNone(timer._client_busy_since)

    def test_read_timeout_with_dead_process_is_failure(self):
        with mock.patch.object(
            timer.client_lib, "is_client_process_alive", return_value=False
        ):
            self.assertFalse(timer._handle_busy_client(requests.ReadTimeout("slow")))

    def test_connection_error_is_failure(self):
        with mock.patch.object(
            timer.client_lib, "is_client_process_alive", return_value=True
        ):
            self.assertFalse(
                timer._handle_busy_client(requests.ConnectionError("refused"))
            )

    def test_busy_too_long_is_failure(self):
        timer._client_busy_since = 1000.0
        with (
            mock.patch.object(
                timer.client_lib, "is_client_process_alive", return_value=True
            ),
            mock.patch.object(
                timer.time,
                "monotonic",
                return_value=1000.0 + timer.CLIENT_BUSY_GRACE_PERIOD + 1,
            ),
        ):
            self.assertFalse(timer._handle_busy_client(requests.ReadTimeout("slow")))


class TestClientCommunicationTimerBusyAndRender(unittest.TestCase):
    def setUp(self):
        self._saved_failed = global_vars.CLIENT_FAILED_REPORTS
        self._saved_accessible = global_vars.CLIENT_ACCESSIBLE
        self._saved_busy = timer._client_busy_since
        self._saved_last_poll = timer._last_poll_time
        self._saved_lost_at = timer._reports_lost_at
        timer._reports_lost_at = None
        global_vars.CLIENT_FAILED_REPORTS = 0
        global_vars.CLIENT_ACCESSIBLE = True
        timer._client_busy_since = None
        timer._last_poll_time = 0.0
        self.prefs = SimpleNamespace(
            use_clipboard_scan=False,
            client_polling=0.3,
            experimental_features=False,
            thread_communication=False,
        )

    def tearDown(self):
        global_vars.CLIENT_FAILED_REPORTS = self._saved_failed
        global_vars.CLIENT_ACCESSIBLE = self._saved_accessible
        timer._client_busy_since = self._saved_busy
        timer._last_poll_time = self._saved_last_poll
        timer._reports_lost_at = self._saved_lost_at

    def _patches(self, rendering, get_reports):
        addons = {timer.__package__: SimpleNamespace(preferences=self.prefs)}
        return (
            mock.patch.object(
                timer.bpy,
                "context",
                SimpleNamespace(preferences=SimpleNamespace(addons=addons)),
            ),
            mock.patch.object(timer, "_is_rendering", return_value=rendering),
            mock.patch.object(timer.client_lib, "get_reports", get_reports),
            mock.patch.object(timer.client_thread, "is_running", return_value=False),
            mock.patch.object(timer.download, "prune_stalled_downloads"),
            mock.patch.object(timer.download, "download_tasks", {}),
        )

    def test_busy_timeout_keeps_client_accessible(self):
        get_reports = mock.Mock(side_effect=requests.ReadTimeout("slow"))
        p1, p2, p3, p4, p5, p6 = self._patches(False, get_reports)
        with (
            p1,
            p2,
            p3,
            p4,
            p5,
            p6,
            mock.patch.object(
                timer.client_lib, "is_client_process_alive", return_value=True
            ),
            mock.patch.object(timer, "handle_failed_reports") as failed,
        ):
            delay = timer.client_communication_timer()
        failed.assert_not_called()
        self.assertTrue(global_vars.CLIENT_ACCESSIBLE)
        self.assertEqual(global_vars.CLIENT_FAILED_REPORTS, 0)
        self.assertEqual(delay, 0.3)

    def test_render_throttles_polling(self):
        get_reports = mock.Mock(return_value=[])
        p1, p2, p3, p4, p5, p6 = self._patches(True, get_reports)
        with p1, p2, p3, p4, p5, p6:
            first = timer.client_communication_timer()
            second = timer.client_communication_timer()
        # First tick polls, second is within RENDER_POLL_INTERVAL and skips.
        get_reports.assert_called_once()
        self.assertEqual(first, timer.RENDER_CHECK_INTERVAL)
        self.assertEqual(second, timer.RENDER_CHECK_INTERVAL)

    def test_failed_poll_triggers_thumbnail_recovery(self):
        get_reports = mock.Mock(side_effect=requests.ReadTimeout("slow"))
        p1, p2, p3, p4, p5, p6 = self._patches(False, get_reports)
        with (
            p1,
            p2,
            p3,
            p4,
            p5,
            p6,
            mock.patch.object(
                timer.client_lib, "is_client_process_alive", return_value=True
            ),
            mock.patch.object(timer.search, "recover_thumbnails_from_disk") as rec,
        ):
            timer.client_communication_timer()  # lost poll
            rec.assert_not_called()
            get_reports.side_effect = None
            get_reports.return_value = []
            timer.client_communication_timer()  # next successful poll
        rec.assert_called_once()

    def test_no_recovery_without_lost_poll(self):
        get_reports = mock.Mock(return_value=[])
        p1, p2, p3, p4, p5, p6 = self._patches(False, get_reports)
        with (
            p1,
            p2,
            p3,
            p4,
            p5,
            p6,
            mock.patch.object(timer.search, "recover_thumbnails_from_disk") as rec,
        ):
            timer.client_communication_timer()
        rec.assert_not_called()

    def test_thread_error_keeps_collected_batches(self):
        self.prefs.experimental_features = True
        self.prefs.thread_communication = True
        saved_pending = list(timer.pending_tasks)
        saved_seen = timer._seen_finished_task_ids.copy()
        timer.pending_tasks.clear()
        p1, p2, p3, p4, p5, p6 = self._patches(False, mock.Mock())
        try:
            with (
                p1,
                p2,
                p3,
                p4,
                p5,
                p6,
                mock.patch.object(timer.client_thread, "update_state"),
                mock.patch.object(timer.client_thread, "start"),
                mock.patch.object(
                    timer.client_thread,
                    "drain_reports",
                    return_value=(
                        [[raw_task("kept")]],
                        requests.ReadTimeout("slow"),
                        None,
                    ),
                ),
                mock.patch.object(
                    timer.client_lib, "build_report_data", return_value={}
                ),
                mock.patch.object(timer.client_lib, "queue_report_acks"),
                mock.patch.object(
                    timer.client_lib, "is_client_process_alive", return_value=True
                ),
            ):
                timer.client_communication_timer()
            self.assertEqual([t.task_id for t in timer.pending_tasks], ["kept"])
        finally:
            timer.pending_tasks.clear()
            timer.pending_tasks.extend(saved_pending)
            timer._seen_finished_task_ids.clear()
            timer._seen_finished_task_ids.update(saved_seen)

    def test_normal_rate_after_render(self):
        get_reports = mock.Mock(return_value=[])
        timer._last_poll_time = timer.time.monotonic()  # just polled during render
        p1, p2, p3, p4, p5, p6 = self._patches(False, get_reports)
        with p1, p2, p3, p4, p5, p6:
            delay = timer.client_communication_timer()
        get_reports.assert_called_once()
        self.assertEqual(delay, 0.3)


def raw_task(task_id, status="finished", task_type="search"):
    """A task dict as the Client sends it in a /report response."""
    return {
        "data": {},
        "task_id": task_id,
        "app_id": 1,
        "task_type": task_type,
        "message": "",
        "message_detailed": "",
        "progress": 100,
        "status": status,
        "result": {},
    }


class TestAcceptReports(unittest.TestCase):
    def setUp(self):
        self._saved_seen = timer._seen_finished_task_ids.copy()
        timer._seen_finished_task_ids.clear()

    def tearDown(self):
        timer._seen_finished_task_ids.clear()
        timer._seen_finished_task_ids.update(self._saved_seen)

    def test_duplicate_finished_task_is_skipped_but_acked_again(self):
        with mock.patch.object(timer.client_lib, "queue_report_acks") as ack:
            first = timer._accept_reports([raw_task("a")])
            second = timer._accept_reports([raw_task("a")])
        self.assertEqual([t.task_id for t in first], ["a"])
        self.assertEqual(second, [])
        self.assertEqual(ack.call_count, 2)

    def test_running_task_updates_are_never_deduplicated(self):
        with mock.patch.object(timer.client_lib, "queue_report_acks"):
            first = timer._accept_reports([raw_task("r", status="created")])
            second = timer._accept_reports([raw_task("r", status="created")])
            done = timer._accept_reports([raw_task("r", status="finished")])
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertEqual(done[0].status, "finished")

    def test_seen_ids_are_bounded(self):
        with (
            mock.patch.object(timer, "MAX_SEEN_FINISHED_TASKS", 2),
            mock.patch.object(timer.client_lib, "queue_report_acks"),
        ):
            timer._accept_reports([raw_task(str(i)) for i in range(4)])
        self.assertEqual(list(timer._seen_finished_task_ids), ["2", "3"])


class TestCancelAllTasks(unittest.TestCase):
    def test_clears_pending_and_calls_dependencies(self):
        timer.pending_tasks.append(make_task())
        with (
            mock.patch.object(timer.download, "cancel_running_downloads") as cancel,
            mock.patch.object(timer.search, "clear_searches") as clear,
        ):
            timer.cancel_all_tasks(None, None)
        self.assertEqual(timer.pending_tasks, [])
        cancel.assert_called_once()
        clear.assert_called_once()


class TestTaskErrorOverdrive(unittest.TestCase):
    def test_ignores_non_token_errors(self):
        task = make_task(task_type="search", status="error")
        task.message = "some unrelated error"
        with (
            mock.patch.object(timer.utils, "user_logged_in", return_value=True),
            mock.patch.object(timer.client_lib, "refresh_token") as refresh,
        ):
            timer.task_error_overdrive(task)
        refresh.assert_not_called()

    def test_ignored_when_not_logged_in(self):
        task = make_task(task_type="search", status="error")
        task.message = "Invalid token."
        with (
            mock.patch.object(timer.utils, "user_logged_in", return_value=False),
            mock.patch.object(timer.client_lib, "refresh_token") as refresh,
        ):
            timer.task_error_overdrive(task)
        refresh.assert_not_called()


class TestHandleTaskDispatch(unittest.TestCase):
    """``handle_task`` is a large dispatch table - verify it routes each task
    type to the correct handler."""

    def _assert_dispatch(self, task, module, func_name, **task_kwargs):
        with mock.patch.object(module, func_name) as handler:
            timer.handle_task(task)
        handler.assert_called_once_with(task)

    def test_asset_download(self):
        task = make_task(task_type="asset_download")
        with mock.patch.object(timer.download, "handle_download_task") as h:
            timer.handle_task(task)
        h.assert_called_once_with(task)

    def test_nonblocking_request(self):
        task = make_task(
            task_type="wrappers/nonblocking_request",
            data={"url": "https://www.blendkit.com/api/v1/assets/1/"},
        )
        with mock.patch.object(timer.utils, "handle_nonblocking_request_task") as h:
            timer.handle_task(task)
        h.assert_called_once_with(task)

    def test_collection_requests(self):
        for task_type in timer.asset_collections.REQUEST_TASKS:
            with self.subTest(task_type):
                self._assert_dispatch(
                    make_task(task_type=task_type),
                    timer.asset_collections,
                    "handle_request_task",
                )

    def test_collection_assets_search(self):
        self._assert_dispatch(
            make_task(task_type=timer.asset_collections.TASK_SEARCH_ASSETS),
            timer.asset_collections,
            "handle_search_assets_task",
        )

    def test_settings_broadcast(self):
        task = make_task(task_type="settings")
        with mock.patch.object(timer.client_lib, "handle_settings_task") as h:
            timer.handle_task(task)
        h.assert_called_once_with(task)

    def test_report_usages(self):
        task = make_task(task_type="report_usages")
        with mock.patch.object(timer.download, "handle_usage_report_task") as h:
            timer.handle_task(task)
        h.assert_called_once_with(task)

    def test_asset_upload(self):
        task = make_task(task_type="asset_upload")
        with mock.patch.object(timer.upload, "handle_asset_upload") as h:
            timer.handle_task(task)
        h.assert_called_once_with(task)

    def test_search_finished(self):
        task = make_task(task_type="search", status="finished")
        with mock.patch.object(timer.search, "handle_search_task") as h:
            timer.handle_task(task)
        h.assert_called_once_with(task)

    def test_search_error(self):
        task = make_task(task_type="search", status="error")
        with (
            mock.patch.object(timer, "task_error_overdrive"),
            mock.patch.object(timer.search, "handle_search_task_error") as h,
        ):
            timer.handle_task(task)
        h.assert_called_once_with(task)

    def test_thumbnail_download(self):
        task = make_task(task_type="thumbnail_download")
        with mock.patch.object(timer.search, "handle_thumbnail_download_task") as h:
            timer.handle_task(task)
        h.assert_called_once_with(task)

    def test_login(self):
        task = make_task(task_type="login")
        with mock.patch.object(timer.bkit_oauth, "handle_login_task") as h:
            timer.handle_task(task)
        h.assert_called_once_with(task)

    def test_client_status(self):
        task = make_task(task_type="client_status")
        with mock.patch.object(timer.client_lib, "handle_client_status_task") as h:
            timer.handle_task(task)
        h.assert_called_once_with(task)

    def test_get_rating(self):
        task = make_task(task_type="ratings/get_rating")
        with mock.patch.object(timer.ratings_utils, "handle_get_rating_task") as h:
            timer.handle_task(task)
        h.assert_called_once_with(task)

    def test_get_bookmarks(self):
        task = make_task(task_type="ratings/get_bookmarks")
        with mock.patch.object(timer.ratings_utils, "handle_get_bookmarks_task") as h:
            timer.handle_task(task)
        h.assert_called_once_with(task)

    def test_unknown_task_type_returns_none(self):
        task = make_task(task_type="totally_unknown")
        self.assertIsNone(timer.handle_task(task))

    def test_message_from_client_gui_adds_report(self):
        task = make_task(
            task_type="message_from_client",
            result={"level": "INFO", "duration": 5, "destination": "GUI"},
        )
        task.message = "hello"
        with mock.patch.object(timer.reports, "add_report") as add_report:
            timer.handle_task(task)
        add_report.assert_called_once_with("hello", 5, "INFO")

    def test_message_from_client_error_logs(self):
        task = make_task(
            task_type="message_from_client",
            result={"level": "ERROR", "destination": "CONSOLE"},
        )
        task.message = "boom"
        with mock.patch.object(timer.bk_logger, "error") as log_error:
            timer.handle_task(task)
        log_error.assert_called_once_with("boom")

    def test_error_status_triggers_overdrive(self):
        task = make_task(task_type="asset_download", status="error")
        with (
            mock.patch.object(timer, "task_error_overdrive") as overdrive,
            mock.patch.object(timer.download, "handle_download_task"),
        ):
            timer.handle_task(task)
        overdrive.assert_called_once_with(task)


if __name__ == "__main__":
    unittest.main()


class TestTimerImageCleanup(unittest.TestCase):
    """Images drawn by an open popup survive cleanup until protection expires."""

    def setUp(self):
        self.ui_panels = ui_panels
        saved = dict(ui_panels._protected_images)
        ui_panels._protected_images.clear()
        self.addCleanup(ui_panels._protected_images.update, saved)
        self.addCleanup(ui_panels._protected_images.clear)

    def run_cleanup(self, images, now):
        with mock.patch.object(timer.bpy, "data", SimpleNamespace(images=images)):
            with mock.patch.object(self.ui_panels.time, "time", return_value=now):
                return timer.timer_image_cleanup()

    def unused_thumbnail(self, name):
        return SimpleNamespace(name=name, filepath="", has_data=False, users=0)

    def test_removes_unused_unprotected_thumbnail(self):
        img = self.unused_thumbnail(".thumbnail_unused")
        images = list([img])
        self.assertEqual(self.run_cleanup(images, now=1000.0), 60)
        self.assertNotIn(img, images)

    def test_keeps_drawn_image_across_several_cleanup_runs(self):
        """Regression: protection used to be cleared after every cleanup run,
        so an idle popup lost its images on the second run (ReferenceError)."""
        img = self.unused_thumbnail(".thumbnail_in_popup")
        images = list([img])
        with mock.patch.object(self.ui_panels.time, "time", return_value=1000.0):
            self.ui_panels.protect_image(img)
        self.run_cleanup(images, now=1060.0)
        self.run_cleanup(images, now=1120.0)
        self.assertIn(img, images)

    def test_removes_drawn_image_after_protection_expires(self):
        img = self.unused_thumbnail(".thumbnail_stale")
        images = list([img])
        with mock.patch.object(self.ui_panels.time, "time", return_value=1000.0):
            self.ui_panels.protect_image(img)
        self.run_cleanup(images, now=1000.0 + self.ui_panels.PROTECTED_IMAGE_TTL)
        self.assertNotIn(img, images)
        self.assertNotIn(img.name, self.ui_panels._protected_images)

    def test_keeps_images_with_users_or_data(self):
        used = SimpleNamespace(
            name=".thumbnail_a", filepath="", has_data=False, users=1
        )
        loaded = SimpleNamespace(
            name=".thumbnail_b", filepath="", has_data=True, users=0
        )
        other = SimpleNamespace(name="Texture", filepath="", has_data=False, users=0)
        images = list([used, loaded, other])
        self.run_cleanup(images, now=1000.0)
        self.assertEqual(len(images), 3)
