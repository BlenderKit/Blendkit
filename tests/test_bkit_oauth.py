import unittest
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

import bpy


# ``test.py`` imports this as ``<addon>.tests.<name>``; strip ``.tests`` so
# ``__package__`` is the add-on's own module - needed by the relative import
# and any ``bpy...addons[__package__]`` lookups below. Scanning ``addons`` for
# "blenderkit" is unreliable when several blenderkit* add-ons are enabled.
if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]
from . import bkit_oauth, global_vars


class TestOAuthLoginURL(unittest.TestCase):
    def test_get_system_id_delegates_to_stable_id(self):
        with mock.patch.object(
            bkit_oauth.paths, "get_stable_system_id", return_value="000000000000123"
        ):
            self.assertEqual(bkit_oauth.get_system_id(), "000000000000123")

    def test_login_adds_system_id_to_authorize_url(self):
        with (
            mock.patch.object(global_vars, "SERVER", "https://example.com"),
            mock.patch.object(bkit_oauth.client_lib, "get_port", return_value="12345"),
            mock.patch.object(
                bkit_oauth, "generate_pkce_pair", return_value=("verifier", "challenge")
            ),
            mock.patch.object(
                bkit_oauth.secrets, "token_urlsafe", return_value="state-token"
            ),
            mock.patch.object(
                bkit_oauth, "get_system_id", return_value="000000000000123"
            ),
            mock.patch.object(bkit_oauth.client_lib, "send_oauth_verification_data"),
            mock.patch.object(
                bkit_oauth, "open_new_tab", return_value=True
            ) as open_new_tab,
        ):
            bkit_oauth.login(signup=False)

        authorize_url = open_new_tab.call_args.args[0]
        parsed = urlsplit(authorize_url)
        query = parse_qs(parsed.query)

        self.assertEqual(authorize_url.split("?")[0], "https://example.com/o/authorize")
        self.assertEqual(query["client_id"], [bkit_oauth.CLIENT_ID])
        self.assertEqual(query["response_type"], ["code"])
        self.assertEqual(query["state"], ["state-token"])
        self.assertEqual(
            query["redirect_uri"], ["http://localhost:12345/consumer/exchange/"]
        )
        self.assertEqual(query["code_challenge"], ["challenge"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["system_id"], ["000000000000123"])
        self.assertEqual(query["utm_source"], ["blender_addon"])
        self.assertEqual(query["utm_medium"], ["app"])
        self.assertEqual(query["utm_content"], ["login"])

    def test_signup_wraps_authorize_url_with_system_id(self):
        with (
            mock.patch.object(global_vars, "SERVER", "https://example.com"),
            mock.patch.object(bkit_oauth.client_lib, "get_port", return_value="12345"),
            mock.patch.object(
                bkit_oauth, "generate_pkce_pair", return_value=("verifier", "challenge")
            ),
            mock.patch.object(
                bkit_oauth.secrets, "token_urlsafe", return_value="state-token"
            ),
            mock.patch.object(
                bkit_oauth, "get_system_id", return_value="000000000000123"
            ),
            mock.patch.object(bkit_oauth.client_lib, "send_oauth_verification_data"),
            mock.patch.object(
                bkit_oauth, "open_new_tab", return_value=True
            ) as open_new_tab,
        ):
            bkit_oauth.login(signup=True)

        signup_url = open_new_tab.call_args.args[0]
        parsed_signup = urlsplit(signup_url)
        signup_query = parse_qs(parsed_signup.query)
        authorize_url = unquote(signup_query["next"][0])
        parsed_authorize = urlsplit(authorize_url)
        authorize_query = parse_qs(parsed_authorize.query)

        self.assertEqual(
            signup_url.split("?")[0], "https://example.com/accounts/register/"
        )
        self.assertEqual(parsed_authorize.path, "/o/authorize")
        self.assertEqual(authorize_query["system_id"], ["000000000000123"])
        self.assertEqual(signup_query["utm_source"], ["blender_addon"])
        self.assertEqual(signup_query["utm_content"], ["login"])
        self.assertNotIn("utm_source", authorize_query)

    def test_login_placement_is_tagged(self):
        with (
            mock.patch.object(global_vars, "SERVER", "https://example.com"),
            mock.patch.object(bkit_oauth.client_lib, "get_port", return_value="12345"),
            mock.patch.object(
                bkit_oauth, "generate_pkce_pair", return_value=("verifier", "challenge")
            ),
            mock.patch.object(
                bkit_oauth.secrets, "token_urlsafe", return_value="state-token"
            ),
            mock.patch.object(
                bkit_oauth, "get_system_id", return_value="000000000000123"
            ),
            mock.patch.object(bkit_oauth.client_lib, "send_oauth_verification_data"),
            mock.patch.object(
                bkit_oauth, "open_new_tab", return_value=True
            ) as open_new_tab,
        ):
            bkit_oauth.login(signup=False, placement="premium_popup")

        query = parse_qs(urlsplit(open_new_tab.call_args.args[0]).query)
        self.assertEqual(query["utm_content"], ["premium_popup"])


class TestLoginTelemetry(unittest.TestCase):
    def test_login_reports_started_event_with_placement(self):
        with (
            mock.patch.object(global_vars, "SERVER", "https://example.com"),
            mock.patch.object(bkit_oauth.client_lib, "get_port", return_value="12345"),
            mock.patch.object(
                bkit_oauth, "generate_pkce_pair", return_value=("verifier", "challenge")
            ),
            mock.patch.object(
                bkit_oauth.secrets, "token_urlsafe", return_value="state-token"
            ),
            mock.patch.object(
                bkit_oauth, "get_system_id", return_value="000000000000123"
            ),
            mock.patch.object(bkit_oauth.client_lib, "send_oauth_verification_data"),
            mock.patch.object(bkit_oauth, "open_new_tab", return_value=True),
            mock.patch.object(bkit_oauth.client_lib, "report_event") as report_event,
        ):
            bkit_oauth.login(signup=True, placement="premium_popup")

        report_event.assert_called_once_with(
            "login_started", {"placement": "premium_popup", "signup": True}
        )

    def test_cancel_reports_cancelled_event(self):
        with mock.patch.object(bkit_oauth.client_lib, "report_event") as report_event:
            bpy.ops.wm.blenderkit_login_cancel()

        report_event.assert_called_once_with("login_cancelled")

    def _prefs(self):
        return bpy.context.preferences.addons[__package__].preferences

    def _run_login_task(self, status, login_attempt, refresh_token="old", message=None):
        task = mock.Mock()
        task.status = status
        task.result = (
            {"refresh_error": True, "retryable": True}
            if status == "error" and not login_attempt
            else {"access_token": "at", "refresh_token": "rt"}
        )
        task.message = message or (
            "Failed to refresh token: 400"
            if status == "error"
            else bkit_oauth.REFRESHED_TOKENS_MESSAGE
        )
        task.message_detailed = "details"
        self._prefs().login_attempt = login_attempt
        self.addCleanup(setattr, self._prefs(), "login_attempt", False)
        self.addCleanup(
            setattr, self._prefs(), "api_key_refresh", self._prefs().api_key_refresh
        )
        self._prefs().api_key_refresh = refresh_token
        if status == "error" and not login_attempt:
            bkit_oauth._refresh_in_flight = True
            self.addCleanup(bkit_oauth._reset_refresh_state)
        with (
            mock.patch.object(bkit_oauth.tasks_queue, "add_task") as add_task,
            mock.patch.object(bkit_oauth, "logout"),
            mock.patch.object(bkit_oauth.reports, "add_report"),
            mock.patch.object(bkit_oauth.client_lib, "report_event") as report_event,
        ):
            bkit_oauth.handle_login_task(task)
        return report_event, add_task

    def test_finished_task_during_login_attempt_is_login_completed(self):
        report_event, add_task = self._run_login_task("finished", login_attempt=True)
        report_event.assert_called_once_with("login_completed")
        add_task.assert_called_once()

    def test_finished_task_without_login_attempt_is_token_refreshed(self):
        """The Client delivers refresh outcomes as "login" tasks; without an
        add-on-started login they must not count as logins."""
        report_event, add_task = self._run_login_task("finished", login_attempt=False)
        report_event.assert_called_once_with("token_refreshed")
        add_task.assert_called_once()

    def test_login_started_elsewhere_is_ignored(self):
        for refresh_token in ("", "old"):
            with self.subTest(refresh_token=refresh_token):
                report_event, add_task = self._run_login_task(
                    "finished", False, refresh_token, message="Tokens obtained"
                )
                report_event.assert_not_called()
                add_task.assert_not_called()

    def test_refresh_is_ignored_after_logout(self):
        _, add_task = self._run_login_task("finished", False, refresh_token="")
        add_task.assert_not_called()

    def test_own_refresh_is_accepted_with_any_message(self):
        with mock.patch.object(bkit_oauth, "_refresh_in_flight", True):
            _, add_task = self._run_login_task("finished", False, message="other")
        add_task.assert_called_once()

    def test_error_task_during_login_attempt_is_login_failed(self):
        report_event, _ = self._run_login_task("error", login_attempt=True)
        report_event.assert_called_once_with(
            "login_failed", {"message": "Failed to refresh token: 400"}
        )

    def test_error_task_without_login_attempt_is_token_refresh_failed(self):
        report_event, _ = self._run_login_task("error", login_attempt=False)
        report_event.assert_called_once_with(
            "token_refresh_failed", {"error_code": "unknown"}
        )

    def _run_refresh_error(self, result):
        task = mock.Mock()
        task.status = "error"
        task.result = result
        task.message = "Failed to refresh token"
        task.message_detailed = ""
        self._prefs().login_attempt = False
        self.addCleanup(setattr, self._prefs(), "login_attempt", False)
        bkit_oauth._refresh_in_flight = True
        self.addCleanup(bkit_oauth._reset_refresh_state)
        return task

    def test_transient_refresh_error_preserves_login(self):
        task = self._run_refresh_error(
            {"refresh_error": True, "retryable": True, "http_status": 503}
        )
        with (
            mock.patch.object(bkit_oauth, "_schedule_refresh_retry") as retry,
            mock.patch.object(bkit_oauth, "clean_login_data") as clean_login_data,
            mock.patch.object(bkit_oauth, "logout") as logout,
        ):
            bkit_oauth.handle_login_task(task)

        retry.assert_called_once()
        clean_login_data.assert_not_called()
        logout.assert_not_called()

    def test_invalid_grant_clears_locally_and_prompts_for_login(self):
        task = self._run_refresh_error(
            {
                "refresh_error": True,
                "reauth_required": True,
                "error_code": "invalid_grant",
            }
        )
        with (
            mock.patch.object(bkit_oauth, "clean_login_data") as clean_login_data,
            mock.patch.object(bkit_oauth, "logout") as logout,
            mock.patch.object(bkit_oauth.bpy, "ops") as ops,
        ):
            bkit_oauth.handle_login_task(task)

        clean_login_data.assert_called_once()
        logout.assert_not_called()
        ops.wm.blenderkit_login.assert_called_once_with(
            "INVOKE_DEFAULT",
            message="Your Blendkit login expired. Please log in again.",
        )
