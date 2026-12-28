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

"""Explain failed uploads to the user: what failed, whose problem it is and what to do."""

import json
import re
import textwrap
from typing import Any


# Error texts of the Client (written in Go) when a server could not be reached.
_CONNECTION_ERRORS = (
    "dial tcp",
    "no such host",
    "connection refused",
    "connection reset",
    "forcibly closed",
    "network is unreachable",
    "timeout",
    "deadline exceeded",
    "proxyconnect",
    "tls:",
    "x509:",
    "eof",
)
_FILE_LABELS = {
    "thumbnail": "thumbnail",
    "photo_thumbnail": "photo thumbnail",
    "wire_thumbnail": "wireframe thumbnail",
    "blend": "main file",
    "zip_file": "main file",
}
# Added by the Client (uploadFileError in main.go) to say which file failed.
_FILE_PREFIX = re.compile(r'uploading (\w+) "(.*?)": ')
_REPORT_WIDTH = 100
_MAX_REASON_LENGTH = 300
_MAX_LISTED_FILES = 5


def _server_reasons(data: Any, field: str = "") -> list[str]:
    """Collect readable messages from any shape of the server's error response."""
    if isinstance(data, dict):
        if not field and "detail" in data:
            return _server_reasons(data["detail"])
        reasons = []
        for key, value in data.items():
            if key in {"statusCode", "status_code"}:
                continue
            general = key in {"nonFieldErrors", "non_field_errors", "detail"}
            reasons += _server_reasons(value, field if general else str(key))
        return reasons
    if isinstance(data, list):
        return [reason for item in data for reason in _server_reasons(item, field)]
    text = str(data).strip() if data is not None else ""
    if not text:
        return []
    if field:
        words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", field).replace("_", " ")
        text = f"{words.capitalize()}: {text}"
    return [textwrap.shorten(text, _MAX_REASON_LENGTH, placeholder="...")]


def _json_in_text(text: str) -> Any:
    """Return the JSON object at the end of an error text, or None."""
    start = text.find("{")
    if start == -1:
        return None
    try:
        return json.JSONDecoder().raw_decode(text[start:])[0]
    except ValueError:
        return None


def _failed_step(message: str) -> str:
    """Return which step of the upload failed."""
    match = _FILE_PREFIX.match(message)
    if match:
        label = _FILE_LABELS.get(match.group(1), match.group(1))
        return f'could not upload the {label} "{match.group(2)}"'
    if message.startswith(("error creating asset", "metadata update failed")):
        return "could not save the asset details (name, tags, description...)"
    if message.startswith("asset status update failed"):
        return "files were sent, but the asset could not be submitted"
    if message.startswith(("command ", "packed file", "not a path of a Blender")):
        return "Blender could not prepare the asset file"
    return "something went wrong while uploading"


def _retry_step(message: str, is_on_server: bool) -> str:
    """Return how to try the upload again."""
    if message.startswith("metadata update failed"):
        return 'click "Reupload asset" again'
    if is_on_server:
        return (
            'click "Reupload asset" with main file and thumbnail checked '
            "(the asset is already created, do not upload it as new)"
        )
    return "upload again"


def explain_upload_error(message: str, result: Any, is_on_server: bool) -> str:
    """Turn a failed upload task into a text for the user.

    Args:
        message: Error message of the upload task.
        result: JSON response of the server, empty when there is none.
        is_on_server: Whether the asset was already created on the server.

    Returns:
        Lines with what failed, the reasons and what to do about it.
    """
    retry = _retry_step(message, is_on_server)
    lines = [f"Upload failed: {_failed_step(message)}."]
    # The file name can hold anything, do not search it for the cause.
    cause = _FILE_PREFIX.sub("", message)
    status_match = re.search(r"\((\d{3})\b", cause)
    status = int(status_match.group(1)) if status_match else 0
    lower = cause.lower()
    reasons = _server_reasons(result) or _server_reasons(_json_in_text(cause))
    plain_reason = re.match(r"upload validation failed \(\d+\): ([^{<\[].*)", cause)
    if plain_reason and not reasons:
        reasons = _server_reasons(plain_reason.group(1))

    if message.startswith("command "):  # its text has the whole log of Blender
        details = re.findall(r"^Exception .*$", message, re.MULTILINE)
        if details:
            lines.append(f"- {textwrap.shorten(details[-1], _MAX_REASON_LENGTH)}")
        lines.append(
            "Save the file, restart Blender and check that there is free disk space, "
            f"then {retry}. If it keeps failing, please report a bug."
        )
    elif "failed to stat file" in lower or "failed to open file" in lower:
        lines.append("The file is missing or cannot be read.")
        lines.append(f"Check that it still exists on your disk, then {retry}.")
    elif status == 429 or "error code: 1015" in lower:
        lines.append("Too many requests were sent in a short time.")
        lines.append(f"This is temporary. Wait a few minutes, then {retry}.")
    elif status >= 500 or status == 408:
        lines.append(f"This is a problem on our side (server error {status}).")
        lines.append(
            f"It is usually temporary. Wait a few minutes, then {retry}. "
            "If it keeps failing, please report a bug."
        )
    elif "s3 upload failed" in lower:
        lines.append(f"Our file storage refused the file (error {status}).")
        lines.append(
            f"The upload link may have expired. Please {retry}. "
            "If it keeps failing, please report a bug."
        )
    elif status == 401:
        lines.append("Your login has expired or is not valid.")
        lines.append(f"Log out and log in again in the Blendkit panel, then {retry}.")
    elif status:
        lines += [f"- {reason}" for reason in reasons]
        if status == 403 and not reasons:
            lines.append("Your account is not allowed to change this asset.")
            lines.append("Check that you are logged in as its author.")
        elif reasons:
            lines.append(f"Please fix the above, then {retry}.")
        else:
            lines.append(f"The server refused the upload without a reason ({status}).")
            lines.append("Please report a bug.")
    elif any(error in lower for error in _CONNECTION_ERRORS):
        lines.append("The connection to the server failed.")
        lines.append(
            "Check your internet connection, VPN, proxy and firewall, "
            f"then {retry}. If they work, it may be a short outage on our side."
        )
    else:
        first_line = cause.split("\n", 1)[0]
        lines.append(f"- {textwrap.shorten(first_line, _MAX_REASON_LENGTH)}")
        lines.append(f"Please {retry}. If it keeps failing, please report a bug.")
    return "\n".join(lines)


def explain_skipped_files(paths: list[str]) -> str:
    """Tell the user which files were left out of a finished upload.

    Args:
        paths: Files or folders outside the folder of the .blend file.

    Returns:
        Lines with the left out files and how to include them.
    """
    lines = [f"Upload finished, but {len(paths)} linked file(s) were left out:"]
    lines += [f"- {path}" for path in paths[:_MAX_LISTED_FILES]]
    if len(paths) > _MAX_LISTED_FILES:
        lines.append(f"- and {len(paths) - _MAX_LISTED_FILES} more")
    lines.append(
        "They are outside the folder of your .blend file, so the asset may look "
        "incomplete. Move them next to the .blend file, relink them, save and "
        'click "Reupload asset" with main file checked.'
    )
    return "\n".join(lines)


def wrap_for_report(text: str) -> str:
    """Break long lines, because reports in the 3D view do not wrap them.

    Args:
        text: Text of one or more lines.

    Returns:
        The same text with lines of limited width.
    """
    return "\n".join(
        part
        for line in text.split("\n")
        for part in textwrap.wrap(line, _REPORT_WIDTH) or [""]
    )
