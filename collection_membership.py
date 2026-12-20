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

"""Adding assets to the user's own collections, and removing them.

The asset card has a button opening a checklist of the user's collections
(``BLENDERKIT_OT_asset_collections``). Ticking a collection adds the asset,
unticking removes it.

Server API (``/api/v1/collections/``):

- ``?scope=mine`` lists the user's collections.
- ``containing/<asset uuid>/`` lists the visible collections with the asset.
- ``<uuid>/membership/`` reads (GET) or replaces (PUT) all assets of a
  collection. PUT needs the revision that was read, and is refused with 409
  when the collection changed since, so every change reads it first.
- POST creates a collection, private by default.
"""

import logging
import time
from typing import Optional

import bpy

from . import asset_collections, client_lib, client_tasks, reports, search, utils


bk_logger = logging.getLogger(__name__)

TASK_MINE = "collections/mine"
TASK_CONTAINING = "collections/containing"
TASK_MEMBERSHIP = "collections/membership"
TASK_CREATE = "collections/create"
REQUEST_TASKS = (TASK_MINE, TASK_CONTAINING, TASK_MEMBERSHIP, TASK_CREATE)

PAGE_SIZE = 100  # the most the server allows
MINE_MAX_AGE = 60.0  # seconds before the list of collections is loaded again
MAX_CONFLICTS = 3  # how often a change is retried when the collection changed
ROWS_PER_COLUMN = 20

# Own collections by uuid: {"title", "count"}; None until loaded.
mine: Optional[dict[str, dict]] = None
# Uuids of the collections with the asset, by asset uuid; only once loaded.
containing: dict[str, set[str]] = {}
# Changes not saved yet: collection uuid -> {asset uuid: True to add it}.
pending: dict[str, dict[str, bool]] = {}
# Changes sent by the running PUT, by collection uuid; empty while reading.
sending: dict[str, dict[str, bool]] = {}
# Other loading state: pages found so far, conflicts, the waiting checklist.
state: dict = {}


def clear() -> None:
    """Forget everything, e.g. when another user logs in."""
    global mine
    mine = None
    for cache in (containing, pending, sending, state):
        cache.clear()


def can_collect(asset_data: Optional[dict]) -> bool:
    """Return True when the asset can be put in a collection."""
    return (
        utils.user_logged_in()
        and bool(asset_data)
        and bool(asset_data.get("assetBaseId"))
        and asset_data.get("assetType") not in ("author", asset_collections.ASSET_TYPE)
    )


def is_loaded(asset_uuid: str) -> bool:
    """Return True when the checklist of the asset can be shown."""
    return mine is not None and asset_uuid in containing


def collections_with(asset_uuid: str) -> set[str]:
    """Return the uuids of the user's collections the asset is in."""
    return containing.get(asset_uuid, set()) & set(mine or ())


# -----------------------------------------------------------------------------
# Loading
# -----------------------------------------------------------------------------


def load(asset_uuid: str) -> None:
    """Load the user's collections and which of them have the asset.

    Args:
        asset_uuid: ``assetBaseId`` of the asset.
    """
    user_id = asset_collections.my_user_id()
    if state.get("user_id") != user_id:
        clear()
        state["user_id"] = user_id
    if user_id is None:
        return
    now = time.monotonic()
    if "mine_found" not in state and (
        mine is None or now - state["mine_loaded"] > MINE_MAX_AGE
    ):
        state["mine_found"] = {}
        _request(
            asset_collections.collections_url(f"?scope=mine&page_size={PAGE_SIZE}"),
            TASK_MINE,
        )
    found = state.setdefault("containing_found", {})
    if asset_uuid not in containing and asset_uuid not in found:
        found[asset_uuid] = set()
        _request(
            asset_collections.collections_url(
                f"containing/{asset_uuid}/?page_size={PAGE_SIZE}"
            ),
            TASK_CONTAINING,
        )


def _request(
    url: str,
    task_type: str,
    method: str = "GET",
    json_data: Optional[dict] = None,
    error: str = "Could not load your collections",
) -> None:
    client_lib.nonblocking_request(
        url,
        method,
        json_data=json_data,
        messages={"error": error, "success": ""},
        task_type=task_type,
    )


def _handle_mine(result: dict) -> None:
    global mine
    found = state.get("mine_found")
    if found is None:
        return
    for collection in result.get("results") or []:
        found[str(collection.get("uuid"))] = {
            "title": collection.get("title") or "Untitled collection",
            "count": collection.get("itemCount", 0),
        }
    next_url = result.get("next")
    if next_url:
        _request(asset_collections.same_server_url(next_url, ""), TASK_MINE)
        return
    mine = state.pop("mine_found")
    state["mine_loaded"] = time.monotonic()
    _open_waiting()


def _handle_containing(asset_uuid: str, result: dict) -> None:
    found = state.get("containing_found", {})
    if asset_uuid not in found:
        return
    found[asset_uuid].update(str(c.get("uuid")) for c in result.get("results") or [])
    next_url = result.get("next")
    if next_url:
        _request(
            asset_collections.same_server_url(next_url, f"containing/{asset_uuid}/"),
            TASK_CONTAINING,
        )
        return
    uuids = found.pop(asset_uuid)
    # Keep the changes made while the list was loading.
    for changes in (sending, pending):
        for uuid, wanted in changes.items():
            if asset_uuid in wanted:
                (uuids.add if wanted[asset_uuid] else uuids.discard)(uuid)
    containing[asset_uuid] = uuids
    _open_waiting()


def _open_waiting() -> None:
    """Open the checklist the user asked for before it was loaded."""
    asset_uuid = state.get("waiting")
    if not asset_uuid or not is_loaded(asset_uuid):
        return
    state.pop("waiting")
    window = bpy.context.window or bpy.context.window_manager.windows[0]
    operator = bpy.ops.wm.blenderkit_asset_collections  # type: ignore[attr-defined]
    if bpy.app.version < (3, 2, 0):
        operator({"window": window}, "INVOKE_DEFAULT", asset_uuid=asset_uuid)
        return
    with bpy.context.temp_override(window=window):
        operator("INVOKE_DEFAULT", asset_uuid=asset_uuid)


# -----------------------------------------------------------------------------
# Changes
# -----------------------------------------------------------------------------


def set_in_collection(asset_uuid: str, uuid: str, wanted: bool) -> None:
    """Add the asset to a collection of the user, or remove it.

    The change shows right away; it is taken back when saving fails.

    Args:
        asset_uuid: ``assetBaseId`` of the asset.
        uuid: Collection uuid.
        wanted: True to add the asset, False to remove it.
    """
    _show_change(asset_uuid, uuid, wanted)
    busy = uuid in pending
    pending.setdefault(uuid, {})[asset_uuid] = wanted
    if not busy:
        _read_membership(uuid)


def create_collection(title: str, asset_uuid: str) -> None:
    """Create a private collection with the asset in it.

    Args:
        title: Title of the collection.
        asset_uuid: ``assetBaseId`` of the asset.
    """
    state.setdefault("creating", []).append((title, asset_uuid))
    _request(
        asset_collections.collections_url(),
        TASK_CREATE,
        "POST",
        json_data={"title": title},
        error="Could not create the collection",
    )


def _show_change(asset_uuid: str, uuid: str, wanted: bool) -> None:
    uuids = containing.get(asset_uuid)
    if uuids is None or (uuid in uuids) == wanted:
        return
    (uuids.add if wanted else uuids.discard)(uuid)
    if mine and uuid in mine:
        mine[uuid]["count"] = max(0, mine[uuid]["count"] + (1 if wanted else -1))


def _read_membership(uuid: str) -> None:
    _request(
        asset_collections.collections_url(f"{uuid}/membership/"),
        TASK_MEMBERSHIP,
        error="Could not change the collection",
    )


def _handle_membership(uuid: str, method: str, result: dict) -> None:
    if uuid not in pending:
        return
    if method == "GET":
        assets = [str(asset) for asset in result.get("assetUuids") or []]
        changed = [a for a in assets if pending[uuid].get(a, True)]
        changed += [a for a, add in pending[uuid].items() if add and a not in assets]
        sending[uuid] = dict(pending[uuid])
        if changed != assets:
            _request(
                asset_collections.collections_url(f"{uuid}/membership/"),
                TASK_MEMBERSHIP,
                "PUT",
                json_data={"revision": result.get("revision"), "asset_uuids": changed},
                error="Could not change the collection",
            )
            return
    sent = sending.pop(uuid, {})
    state.get("conflicts", {}).pop(uuid, None)
    title = (mine or {}).get(uuid, {}).get("title", "the collection")
    if len(sent) == 1:
        added = next(iter(sent.values()))
        reports.add_report(f"{'Added to' if added else 'Removed from'} {title}")
    else:
        reports.add_report(f"Saved {title}")
    _forget_opened(uuid, len(result.get("assetUuids") or []))
    left = {a: add for a, add in pending[uuid].items() if sent.get(a) != add}
    if left:
        pending[uuid] = left
        _read_membership(uuid)
    else:
        del pending[uuid]


def _forget_opened(uuid: str, count: int) -> None:
    """Make the Collections tab show the changed collection."""
    if mine and uuid in mine:
        mine[uuid]["count"] = count
    if asset_collections.loads.get(uuid, {}).get("done"):
        del asset_collections.loads[uuid]
    tile = asset_collections.tiles.get(uuid)
    if tile is not None:
        tile["itemCount"] = count
        asset_collections.update_asset_bars()


def _membership_failed(uuid: str, message: str) -> None:
    conflicts = state.setdefault("conflicts", {})
    if "409" in message and conflicts.get(uuid, 0) < MAX_CONFLICTS:
        conflicts[uuid] = conflicts.get(uuid, 0) + 1
        sending.pop(uuid, None)
        _read_membership(uuid)
        return
    conflicts.pop(uuid, None)
    sending.pop(uuid, None)
    # What is on the server is not known for sure, so load it again.
    state["mine_loaded"] = float("-inf")
    for asset_uuid in pending.pop(uuid, {}):
        containing.pop(asset_uuid, None)
        load(asset_uuid)
    reports.add_report(message, type="ERROR")


def _handle_created(title: str, result: dict) -> None:
    creating = state.get("creating", [])
    entry = next((e for e in creating if e[0] == title), None)
    uuid = result.get("uuid")
    if entry is None or not uuid:
        return
    creating.remove(entry)
    if mine is not None:
        mine[uuid] = {"title": result.get("title") or title, "count": 0}
    set_in_collection(entry[1], uuid, True)


def handle_request_task(task: client_tasks.Task) -> None:
    """Handle a finished request of this module.

    Args:
        task: Task of one of the ``REQUEST_TASKS`` types.
    """
    if task.status not in ("finished", "error"):
        return
    data = task.data if isinstance(task.data, dict) else {}
    result = task.result if isinstance(task.result, dict) else {}
    url = data.get("url", "")
    failed = task.status == "error"
    if failed:
        bk_logger.warning("Collections request failed: %s", task.message)

    if task.task_type == TASK_MEMBERSHIP:
        uuid = asset_collections.collection_uuid(url)
        if failed:
            _membership_failed(uuid, task.message)
        else:
            _handle_membership(uuid, str(data.get("method", "GET")).upper(), result)
        return
    if task.task_type == TASK_CREATE:
        title = (data.get("json") or {}).get("title", "")
        if failed:
            creating = state.get("creating", [])
            creating[:] = [entry for entry in creating if entry[0] != title]
            reports.add_report(task.message, type="ERROR")
        else:
            _handle_created(title, result)
        return

    asset_uuid = url.partition("/containing/")[2].split("/")[0]
    if failed:
        if task.task_type == TASK_MINE:
            state.pop("mine_found", None)
        else:
            state.get("containing_found", {}).pop(asset_uuid, None)
        # Only tell when the user is waiting; the card loads this unasked.
        if state.pop("waiting", None):
            reports.add_report(task.message, type="ERROR")
    elif task.task_type == TASK_MINE:
        _handle_mine(result)
    else:
        _handle_containing(asset_uuid, result)


# -----------------------------------------------------------------------------
# Checklist
# -----------------------------------------------------------------------------


def draw_button(layout: bpy.types.UILayout, asset_data: dict) -> None:
    """Draw the button opening the checklist of an asset.

    Args:
        layout: Layout to draw into.
        asset_data: Asset shown in the card or menu.
    """
    if not can_collect(asset_data):
        return
    asset_uuid = asset_data["assetBaseId"]
    count = len(collections_with(asset_uuid)) if is_loaded(asset_uuid) else 0
    op = layout.operator(
        BLENDERKIT_OT_asset_collections.bl_idname,
        text=f"Collections ({count})" if count else "Add to Collection",
        icon="OUTLINER_COLLECTION",
    )
    op.asset_uuid = asset_uuid


def _refresh_popup(context: bpy.types.Context) -> None:
    # Blender 4.2+; older versions redraw the popup when the mouse moves on.
    region = getattr(context, "region_popup", None)
    if region is not None:
        region.tag_refresh_ui()


class BLENDERKIT_OT_asset_collections(bpy.types.Operator):
    """Add this asset to your collections, or remove it from them"""

    bl_idname = "wm.blenderkit_asset_collections"
    bl_label = "Add to Collection"
    bl_options = {"REGISTER", "INTERNAL"}

    asset_uuid: bpy.props.StringProperty(options={"SKIP_SAVE"})  # type: ignore[valid-type]

    def invoke(self, context, event):
        if not is_loaded(self.asset_uuid):
            load(self.asset_uuid)
            state["waiting"] = self.asset_uuid
            reports.add_report("Loading your collections...")
            return {"FINISHED"}
        state.pop("waiting", None)
        context.window_manager.blenderkitUI.new_collection_title = ""
        return context.window_manager.invoke_popup(self, width=260)

    def execute(self, context):
        return {"FINISHED"}

    def draw(self, context):
        layout = self.layout
        asset = search.get_known_asset(self.asset_uuid) or {}
        layout.label(text=asset.get("displayName") or "Your collections")
        own = mine or {}
        if own:
            columns = 1 + (len(own) - 1) // ROWS_PER_COLUMN
            flow = layout.column_flow(columns=columns, align=True)
            inside = collections_with(self.asset_uuid)
            for uuid, info in sorted(
                own.items(), key=lambda item: (item[1]["title"].casefold(), item[0])
            ):
                ticked = uuid in inside
                op = flow.operator(
                    BLENDERKIT_OT_toggle_in_collection.bl_idname,
                    text=f"{info['title']}  ({info['count']})",
                    icon="CHECKBOX_HLT" if ticked else "CHECKBOX_DEHLT",
                    depress=ticked,
                    translate=False,
                )
                op.asset_uuid = self.asset_uuid
                op.collection_id = uuid
                op.wanted = not ticked
        else:
            layout.label(text="You have no collections yet.")
        row = layout.row(align=True)
        ui_props = context.window_manager.blenderkitUI
        hint = {}
        if bpy.app.version >= (4, 1, 0):
            hint["placeholder"] = "New collection"
        row.prop(ui_props, "new_collection_title", text="", **hint)
        op = row.operator(
            BLENDERKIT_OT_create_collection.bl_idname, text="Create", icon="ADD"
        )
        op.asset_uuid = self.asset_uuid


class BLENDERKIT_OT_toggle_in_collection(bpy.types.Operator):
    """Add the asset to this collection, or remove it when ticked"""

    bl_idname = "wm.blenderkit_toggle_in_collection"
    bl_label = "Toggle in collection"
    bl_options = {"REGISTER", "INTERNAL"}

    asset_uuid: bpy.props.StringProperty()  # type: ignore[valid-type]
    collection_id: bpy.props.StringProperty()  # type: ignore[valid-type]
    wanted: bpy.props.BoolProperty()  # type: ignore[valid-type]

    def execute(self, context):
        if not self.asset_uuid or not self.collection_id:
            return {"CANCELLED"}
        set_in_collection(self.asset_uuid, self.collection_id, self.wanted)
        _refresh_popup(context)
        return {"FINISHED"}


class BLENDERKIT_OT_create_collection(bpy.types.Operator):
    """Create a private collection with this asset in it"""

    bl_idname = "wm.blenderkit_create_collection"
    bl_label = "Create collection"
    bl_options = {"REGISTER", "INTERNAL"}

    asset_uuid: bpy.props.StringProperty()  # type: ignore[valid-type]

    def execute(self, context):
        ui_props = context.window_manager.blenderkitUI
        title = ui_props.new_collection_title.strip()
        if not title:
            reports.add_report("Type a name for the new collection first.")
            return {"CANCELLED"}
        create_collection(title, self.asset_uuid)
        ui_props.new_collection_title = ""
        _refresh_popup(context)
        return {"FINISHED"}


classes = (
    BLENDERKIT_OT_asset_collections,
    BLENDERKIT_OT_toggle_in_collection,
    BLENDERKIT_OT_create_collection,
)


def register() -> None:
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    clear()
