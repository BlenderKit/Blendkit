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

import base64
import hashlib
import logging
import random
import secrets
import string
import time
from urllib.parse import quote as urlquote
from webbrowser import open_new_tab

import bpy
import requests
from bpy.props import BoolProperty

from . import (
    client_lib,
    client_tasks,
    datas,
    global_vars,
    paths,
    reports,
    search_price,
    tasks_queue,
    utils,
)


if bpy.app.version >= (4, 2, 0):
    from . import override_extension_draw

CLIENT_ID = "IdFRwa3SGA8eMpzhRVFMg5Ts8sPK93xBjif93x0F"
REFRESH_RESERVE = 60 * 60 * 24 * 3  # 3 days
REFRESH_RETRY_BASE = 30
REFRESH_RETRY_MAX = 15 * 60
REFRESH_REQUEST_TIMEOUT = 60
# Mirrors refreshedTokensMessage in bk_client/client/login.go.
REFRESHED_TOKENS_MESSAGE = "Refreshed tokens obtained"
active_authenticator = None
bk_logger = logging.getLogger(__name__)
_refresh_in_flight = False
_refresh_started_at = 0.0
_refresh_retry_at = 0.0
_refresh_retry_count = 0


def _login_task_event(login_event: str, refresh_event: str) -> str:
    """Pick the telemetry event for a finished/failed "login" task.

    Blendkit-Client delivers token *refresh* outcomes as "login" tasks too (one per
    connected add-on). Only a login the add-on itself started - login_attempt is set
    by LoginOnline and cleared by write_tokens, cancel and register - is a login.
    """
    preferences = bpy.context.preferences.addons[__package__].preferences
    return login_event if preferences.login_attempt else refresh_event


def _is_login_expected(task: client_tasks.Task) -> bool:
    """Tell whether the tokens in a finished "login" task are for this Blender.

    Blendkit-Client sends the task to all connected programs. Take over a login
    started here and a refresh of the tokens, also one requested by another Blender,
    as it replaces the tokens used here. Do not take over logins started elsewhere.
    """
    preferences = bpy.context.preferences.addons[__package__].preferences
    if preferences.login_attempt or _refresh_in_flight:
        return True
    return (
        preferences.api_key_refresh != "" and task.message == REFRESHED_TOKENS_MESSAGE
    )


def handle_login_task(task: client_tasks.Task):
    """Handle login and refresh results delivered as login tasks."""
    if task.status == "finished":
        if not _is_login_expected(task):
            bk_logger.info("Ignoring a login which was not started in this Blender.")
            return
        _reset_refresh_state()
        client_lib.report_event(_login_task_event("login_completed", "token_refreshed"))
        tasks_queue.add_task(
            (
                write_tokens,
                (
                    task.result["access_token"],
                    task.result["refresh_token"],
                    task.result,
                ),
            )
        )
    elif task.status == "error":
        result = task.result if isinstance(task.result, dict) else {}
        preferences = bpy.context.preferences.addons[__package__].preferences
        is_refresh_error = (
            result.get("refresh_error") is True or not preferences.login_attempt
        )
        if is_refresh_error:
            _handle_refresh_error(task, result)
            return

        client_lib.report_event(
            "login_failed",
            {"message": str(task.message)[:256]},
        )
        logout()
        reports.add_report(task.message, type="ERROR", details=task.message_detailed)


def _reset_refresh_state() -> None:
    global \
        _refresh_in_flight, \
        _refresh_started_at, \
        _refresh_retry_at, \
        _refresh_retry_count
    _refresh_in_flight = False
    _refresh_started_at = 0.0
    _refresh_retry_at = 0.0
    _refresh_retry_count = 0


def _schedule_refresh_retry() -> None:
    global _refresh_retry_at, _refresh_retry_count
    delay = min(
        REFRESH_RETRY_BASE * (2 ** min(_refresh_retry_count, 10)),
        REFRESH_RETRY_MAX,
    )
    _refresh_retry_count += 1
    _refresh_retry_at = time.monotonic() + delay


def _handle_refresh_error(task: client_tasks.Task, result: dict) -> None:
    global _refresh_in_flight
    if not _refresh_in_flight:
        bk_logger.debug("Ignoring refresh error not initiated by this add-on instance.")
        return

    _refresh_in_flight = False
    error_code = str(result.get("error_code", "")).lower()
    details = str(getattr(task, "message_detailed", "") or "")
    message = str(getattr(task, "message", "") or "Token refresh failed")
    reauth_required = (
        result.get("reauth_required") is True or "invalid_grant" in details.lower()
    )
    retryable = result.get("retryable") is True
    if not result.get("refresh_error"):
        retryable = (
            "making request error" in message.lower()
            or " 429 " in f" {message} "
            or any(f" {status} " in f" {message} " for status in range(500, 600))
        )

    client_lib.report_event(
        "token_refresh_failed",
        {
            "error_code": error_code
            or ("invalid_grant" if reauth_required else "unknown")
        },
    )
    if reauth_required:
        clean_login_data()
        _reset_refresh_state()
        bpy.ops.wm.blenderkit_login(
            "INVOKE_DEFAULT",
            message="Your Blendkit login expired. Please log in again.",
        )
    else:
        _schedule_refresh_retry()
        if retryable:
            bk_logger.warning(
                "Token refresh failed temporarily; retry scheduled: %s", message
            )
        else:
            reports.add_report(message, type="ERROR", details=details)


# TODO: probably not needed anymore, check if true and remove
def handle_token_refresh_task(task: client_tasks.Task):
    """Handle incoming task of type token_refresh. If the new token is meant for the current user, calls handle_login_task.
    Otherwise it ignores the incoming task.
    """
    preferences = bpy.context.preferences.addons[__package__].preferences  # type: ignore
    if task.data.get("old_api_key") != preferences.api_key:  # type: ignore
        bk_logger.info("Refreshed token is not meant for current user. Ignoring.")
        return

    if task.status == "finished":
        reports.add_report(task.message)
        tasks_queue.add_task(
            (
                write_tokens,
                (
                    task.result["access_token"],
                    task.result["refresh_token"],
                    task.result,
                ),
            )
        )
    elif task.status == "error":
        logout()
        reports.add_report(task.message, details=task.message_detailed)


def handle_logout_task(task: client_tasks.Task):
    """Handles incoming task of type oauth2/logout. This could be triggered from another add-on also.
    Shows messages depending on result of tokens revocation.
    Regardless of revocation results, it also cleans login data."""
    if task.status == "finished":
        reports.add_report(task.message, timeout=3)
    elif task.status == "error":
        reports.add_report(task.message, type="ERROR")

    clean_login_data()


def clean_login_data():
    _reset_refresh_state()
    preferences = bpy.context.preferences.addons[__package__].preferences
    preferences.login_attempt = False
    preferences.api_key_refresh = ""
    preferences.api_key = ""
    preferences.api_key_timeout = 0
    global_vars.BKIT_PROFILE = datas.MineProfile()
    search_price.clear_price_cache()
    # Cleanup also the api key in the extensions repository setting and clean the cache
    if bpy.app.version >= (4, 2, 0):
        override_extension_draw.ensure_repository(api_key="")
        override_extension_draw.clear_repo_cache()


def logout() -> None:
    """Logs out user from add-on. Also calls Blendkit-client to revoke the tokens."""
    bk_logger.info("Logging out.")
    client_lib.oauth2_logout()
    clean_login_data()


def login(signup: bool, placement: str = "login") -> None:
    """Logs user into the addon.
    Opens a browser with login page. Once user is logged it redirects browser to Client handling access code via URL querry parameter.
    Using the access_code Client then requests api_token and handles the results as a task with status finished/error.
    This is handled by function handle_login_task which saves tokens, or shows error message.
    """
    # We use redirect_URI without /vX.Y/ API path prefix to not complicate stuff on the server side.
    redirect_URI = f"http://localhost:{client_lib.get_port()}/consumer/exchange/"
    code_verifier, code_challenge = generate_pkce_pair()
    state = secrets.token_urlsafe()
    client_lib.send_oauth_verification_data(code_verifier, state)
    system_id = get_system_id()
    authorize_url = (
        f"/o/authorize?client_id={CLIENT_ID}&response_type=code&state={state}"
        f"&redirect_uri={redirect_URI}&code_challenge={code_challenge}"
        f"&code_challenge_method=S256&system_id={system_id}"
    )
    if signup:
        authorize_url = urlquote(authorize_url)
        authorize_url = f"{global_vars.SERVER}/accounts/register/?next={authorize_url}"
    else:
        authorize_url = f"{global_vars.SERVER}{authorize_url}"
    authorize_url = paths.url_with_utm(authorize_url, placement)
    client_lib.report_event("login_started", {"placement": placement, "signup": signup})
    ok = open_new_tab(authorize_url)
    bk_logger.info("Login page in browser opened (%s)", ok)


def generate_pkce_pair() -> tuple[str, str]:
    """Generate PKCE pair - a code verifier and code challenge.
    The challenge should be sent first to the server, the verifier is used in next steps to verify identity (handles Client).
    """
    rand = random.SystemRandom()
    code_verifier = "".join(rand.choices(string.ascii_letters + string.digits, k=128))

    code_sha_256 = hashlib.sha256(code_verifier.encode("utf-8")).digest()
    b64 = base64.urlsafe_b64encode(code_sha_256)
    code_challenge = b64.decode("utf-8").replace("=", "")
    return code_verifier, code_challenge


def get_system_id() -> str:
    return paths.get_stable_system_id()


def write_tokens(auth_token, refresh_token, oauth_response):
    _reset_refresh_state()
    preferences = bpy.context.preferences.addons[__package__].preferences
    preferences.api_key_timeout = int(time.time() + oauth_response["expires_in"])
    preferences.login_attempt = False
    preferences.api_key_refresh = refresh_token
    preferences.api_key = auth_token  # triggers api_key update function
    search_price.clear_price_cache()
    # write token also to extensions repository setting and clear the cache
    if bpy.app.version >= (4, 2, 0):
        override_extension_draw.ensure_repository(api_key=auth_token)
        override_extension_draw.clear_repo_cache()


def ensure_token_refresh(force: bool = False) -> bool:
    """Start a due token refresh, respecting single-flight and retry backoff.

    Returns True while a refresh request is active so startup can briefly wait
    for token rotation. A retry in backoff does not block the rest of startup.
    """
    return _request_token_refresh(force=force)


def _request_token_refresh(force: bool) -> bool:
    global _refresh_in_flight, _refresh_started_at
    preferences = bpy.context.preferences.addons[__package__].preferences  # type: ignore
    if preferences.api_key == "":  # type: ignore
        return False  # not logged in

    if preferences.api_key_refresh == "":  # type: ignore
        # Using manually inserted permanent token
        return False

    if not force and time.time() + REFRESH_RESERVE < preferences.api_key_timeout:  # type: ignore
        # Token is not old
        return False

    now = time.monotonic()
    if _refresh_in_flight:
        if now - _refresh_started_at < REFRESH_REQUEST_TIMEOUT:
            return True
        _refresh_in_flight = False
        _schedule_refresh_retry()
    if now < _refresh_retry_at:
        return False

    _refresh_in_flight = True
    _refresh_started_at = now
    try:
        response = client_lib.refresh_token(  # type: ignore
            preferences.api_key_refresh, preferences.api_key
        )
        if response is not None:
            response.raise_for_status()
    except requests.RequestException as exc:
        _refresh_in_flight = False
        _schedule_refresh_retry()
        bk_logger.warning("Could not request token refresh; retry scheduled: %s", exc)
        return False

    return True


class LoginOnline(bpy.types.Operator):
    """Login or register online on Blendkit webpage"""

    bl_idname = "wm.blenderkit_login"
    bl_label = "Blendkit login/signup"
    bl_options = {"REGISTER", "UNDO"}

    signup: BoolProperty(  # type: ignore
        name="create a new account",
        description="True for register, otherwise login",
        default=False,
        options={"SKIP_SAVE"},
    )

    message: bpy.props.StringProperty(  # type: ignore
        name="Message",
        description="",
        default="You were logged out from Blendkit.\n Clicking OK takes you to web login. ",
    )

    placement: bpy.props.StringProperty(  # type: ignore
        name="Placement",
        description="Which add-on surface triggered the login, for web analytics",
        default="login",
        options={"SKIP_SAVE", "HIDDEN"},
    )

    @classmethod
    def poll(cls, context):
        return True

    def draw(self, context):
        # local import to avoid circular import
        from . import ui_panels

        # this timer is there to not let double clicks through the popups down to the asset bar.
        ui_panels.set_overlay_panel_active()
        layout = self.layout
        utils.label_multiline(layout, text=self.message, width=300)

    def execute(self, context):
        preferences = bpy.context.preferences.addons[__package__].preferences
        preferences.login_attempt = True
        login(self.signup, self.placement)
        return {"FINISHED"}

    def invoke(self, context, event):
        wm = bpy.context.window_manager
        preferences = bpy.context.preferences.addons[__package__].preferences
        preferences.api_key_refresh = ""
        preferences.api_key = ""
        return wm.invoke_props_dialog(self)


class Logout(bpy.types.Operator):
    """Logout from Blendkit immediately"""

    bl_idname = "wm.blenderkit_logout"
    bl_label = "Blendkit logout"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return True

    def execute(self, context):
        logout()
        return {"FINISHED"}


class CancelLoginOnline(bpy.types.Operator):
    """Cancel login attempt"""

    bl_idname = "wm.blenderkit_login_cancel"
    bl_label = "Blendkit login cancel"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return True

    def execute(self, context):
        preferences = bpy.context.preferences.addons[__package__].preferences
        preferences.login_attempt = False
        client_lib.report_event("login_cancelled")
        return {"FINISHED"}


classes = (
    LoginOnline,
    CancelLoginOnline,
    Logout,
)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in classes:
        bpy.utils.unregister_class(c)
