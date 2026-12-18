"""Asset collections in the asset bar.

A collection is a list of assets curated by its owner. Collections the user
bookmarked on the website, or owns, are shown as tiles in the asset bar. A
tile opens the collection's assets either in a mini asset bar, where they can
be dragged into the scene, or as results in the asset bar
(``preferences.collection_click``).

Server API (``/api/v1/collections/``):

- ``?scope=all|mine|bookmarked&search=`` lists collections. There is no
  "others" scope, and "bookmarked" cannot be combined with an owner: the
  user's own collections are kept or dropped here.
- ``&ordering=`` asks for an order (``ORDERS``); servers without it list
  recently modified first, so loaded results are also sorted here.
- ``<uuid>/preview/`` returns the first assets, used for the tile cover.
- ``<uuid>/items/`` returns the assets in the owner's order.
- ``<uuid>/bookmark/`` adds (PUT) or removes (DELETE) a bookmark.
- Search with ``collection:<uuid>`` returns the collection's assets with full
  asset data, which drag and drop and download need.
"""

import datetime
import logging
import math
import os
import threading
import urllib.parse
from typing import Any, Callable, Optional

import bpy

from . import (
    client_lib,
    client_tasks,
    colors,
    datas,
    global_vars,
    paths,
    reports,
    search,
    tasks_queue,
    ui_bgl,
    utils,
)


bk_logger = logging.getLogger(__name__)

ASSET_TYPE = "collection"
# ``ui_props.asset_type`` of the Collections tab of the asset bar.
UI_ASSET_TYPE = "COLLECTION"
# Owner scopes of the collection listing (``collection_scope``): "all" is every
# collection the user can see, "others" is "all" without the user's own.
# The asset bar's bookmark toggle limits any of them to bookmarked collections.
SCOPES = ("all", "mine", "others")
LIST_PAGE_SIZE = 50
BOOKMARKED_PAGE_SIZE = 100  # the most the server allows
# Orders of the collection listing (``collection_order``): the date field,
# "-" for descending. "-modified" is the server's default.
ORDERS = ("-modified", "modified", "-created", "created")
ITEMS_PAGE_SIZE = 100
# The server keeps at most this many assets in a collection.
MAX_ITEMS = 500
COVERS_DIR = f"{ASSET_TYPE}_search"
ASSETS_DIR = f"{ASSET_TYPE}_assets_search"

# Types of the tasks the Client reports for this module's requests.
TASK_LIST = "collections/list"
TASK_PREVIEW = "collections/preview"
TASK_ITEMS = "collections/items"
TASK_BOOKMARK = "collections/bookmark"
TASK_BOOKMARKED = "collections/bookmarked"
REQUEST_TASKS = (TASK_LIST, TASK_PREVIEW, TASK_ITEMS, TASK_BOOKMARK, TASK_BOOKMARKED)
# Search for the assets of an opened collection.
TASK_SEARCH_ASSETS = "collections/search_assets"

# Collection tiles by collection uuid.
tiles: dict[str, dict] = {}
# Loading state of the listing that is being fetched.
listing: dict[str, Any] = {}
# Loading state of the assets of each opened collection, by collection uuid.
loads: dict[str, dict] = {}
# Search task id -> uuid of the collection whose assets it searches.
search_task_collections: dict[str, str] = {}
# Uuids of the collections the user bookmarked; listings do not tell.
bookmarked_uuids: set[str] = set()
# Uuids found so far by the running ``load_bookmarked``; None when none runs.
bookmarked_loading: Optional[set[str]] = None

ReadyCallback = Callable[[dict, list[dict]], None]


def collections_url(path: str = "") -> str:
    """Return the URL of a collections API endpoint.

    Args:
        path: Path and query under ``/collections/``.

    Returns:
        Absolute URL.
    """
    return f"{paths.BLENDKIT_API}/collections/{path}"


def same_server_url(next_url: str, path: str) -> str:
    """Rebuild a paginated ``next`` URL on the configured server.

    The server may report another scheme behind a proxy, so only the query
    of ``next_url`` is kept.

    Args:
        next_url: The ``next`` link from a paginated response.
        path: Endpoint path under ``/collections/``.

    Returns:
        URL of the next page.
    """
    query = urllib.parse.urlparse(next_url).query
    return collections_url(f"{path}?{query}")


def _request(url: str, task_type: str, method: str = "GET", error: str = "") -> None:
    client_lib.nonblocking_request(
        url,
        method,
        messages={"error": error or "Collections request failed", "success": ""},
        task_type=task_type,
    )


def collection_uuid(url: str) -> str:
    """Return the uuid of the collection a collections API URL belongs to.

    Args:
        url: Request URL.

    Returns:
        The uuid; empty for the listing.
    """
    url_path = urllib.parse.urlparse(url).path
    return url_path.partition("/collections/")[2].split("/")[0]


# -----------------------------------------------------------------------------
# Tiles
# -----------------------------------------------------------------------------


def make_tile(collection: dict) -> dict:
    """Build asset-bar tile data for a collection from the collections API.

    The tile carries the fields the asset bar expects of a search result.

    Args:
        collection: A collection as returned by the collections API.

    Returns:
        Tile data with ``assetType`` "collection".
    """
    uuid = str(collection.get("uuid", ""))
    title = collection.get("title") or "Untitled collection"
    previous = tiles.get(uuid, {})
    tile = {
        "assetType": ASSET_TYPE,
        "id": uuid,
        "assetBaseId": uuid,
        "name": title,
        "displayName": title,
        "description": collection.get("description", ""),
        # Shows the loading thumbnail until the cover is downloaded.
        "thumbnail_small": previous.get("thumbnail_small", f"{uuid}.pending"),
        "thumbnail": previous.get("thumbnail", f"{uuid}.pending"),
        "downloaded": 0,
        "available_resolutions": [],
        "max_resolution": 0,
        "filesSize": 0,
        "dictParameters": {},
        "files": [],
        "verificationStatus": "validated",
        "canDownload": False,
        "isFree": True,
        "score": 0,
        "ratingsCount": {},
        "ratingsAverage": {},
        "author": {
            "id": str(collection.get("ownerId", "")),
            "fullName": collection.get("ownerName", ""),
        },
        "ownerName": collection.get("ownerName", ""),
        "itemCount": collection.get("itemCount", 0),
        "created": collection.get("created", ""),
        "modified": collection.get("modified", ""),
        "visibility": collection.get("visibility", ""),
        "isPrivate": collection.get("visibility") == "private",
        "canEdit": collection.get("canEdit", False),
        # Paid collections: USD price, empty when free; "owned" once bought.
        "price": collection.get("price"),
        "owned": bool(collection.get("owned", False)),
    }
    tiles[uuid] = tile
    return tile


def is_collection(asset_data: Optional[dict]) -> bool:
    """Return True for asset-bar data of a collection tile."""
    return (
        bool(asset_data)
        and asset_data.get("assetType") == ASSET_TYPE
        # Not about the cover: "placeholder" marks the empty "Loading..." tiles
        # the asset bar adds while the next page of results loads. They have
        # the tab's asset type, but no id or data yet.
        and not asset_data.get("placeholder")
    )


def price_label(tile: dict) -> Optional[tuple]:
    """Return the price badge of a paid collection tile.

    Args:
        tile: Collection tile from ``make_tile``.

    Returns:
        ``(text, color)``: a check mark once owned, else the price; None if free.
    """
    try:
        price = float(tile.get("price") or 0)
    except (TypeError, ValueError):
        return None
    if price <= 0:
        return None
    if tile.get("owned") or tile.get("canEdit"):
        return "\u2713", colors.GREEN_PRICE
    text = f"{price:.0f}" if price.is_integer() else f"{price:.2f}"
    return f" ${text} ", colors.PURPLE_PRICE


def tile_tooltip(tile: dict) -> str:
    """Return the tooltip text of a collection tile."""
    count = tile.get("itemCount", 0)
    lines = [f"{count} asset{'s' if count != 1 else ''}"]
    if tile.get("ownerName"):
        lines.append(f"by {tile['ownerName']}")
    if tile.get("description"):
        lines.append(tile["description"])
    return "\n".join(lines)


# -----------------------------------------------------------------------------
# Listing
# -----------------------------------------------------------------------------


def show_collections(scope: str = "bookmarked") -> None:
    """Switch the asset bar to the Collections tab with the given scope.

    Args:
        scope: "all", "mine" for the user's own collections, "others" for
            collections of other people, or "bookmarked" for all collections
            bookmarked on the website.

    Raises:
        ValueError: For an unknown scope.
    """
    bookmarked = scope == "bookmarked"
    if bookmarked:
        scope = "all"
    if scope not in SCOPES:
        raise ValueError(f"Unknown collections scope: {scope}")
    wm = bpy.context.window_manager
    ui_props = wm.blenderkitUI  # type: ignore[attr-defined]
    ui_props.search_lock = True
    try:
        wm.blenderkit_collection.collection_scope = scope.upper()  # type: ignore[attr-defined]
        ui_props.search_bookmarks = bookmarked
        ui_props.asset_type = UI_ASSET_TYPE
        ui_props.search_keywords = ""
    finally:
        ui_props.search_lock = False
    search.search_update(None, bpy.context)


def search_collections(history_step: dict, get_next: bool = False) -> None:
    """Search collections for a history step of the Collections tab.

    The search keywords match collection titles and descriptions. Results are
    collection tiles, written into ``history_step`` like search results.

    Args:
        history_step: The history step to fill.
        get_next: Load the next page of the step's results.
    """
    wm = bpy.context.window_manager
    ui_props = wm.blenderkitUI  # type: ignore[attr-defined]
    scope = wm.blenderkit_collection.collection_scope.lower()  # type: ignore[attr-defined]
    bookmarked = ui_props.search_bookmarks
    if get_next:
        next_url = (history_step.get("search_results_orig") or {}).get("next")
        if not next_url:
            return
        url = same_server_url(next_url, "")
    else:
        if (scope == "mine" or bookmarked) and not utils.user_logged_in():
            _fill_step(history_step, [], {"results": [], "count": 0})
            reports.add_report("Log in to see your collections.", type="ERROR")
            return
        if bookmarked:
            server_scope = "bookmarked"
        else:
            server_scope = "all" if scope == "others" else scope
        params = {
            "scope": server_scope,
            "page_size": LIST_PAGE_SIZE,
            "ordering": _order(),
        }
        keywords = ui_props.search_keywords.strip()
        if keywords:
            params["search"] = keywords
        url = collections_url("?" + urllib.parse.urlencode(params))
    listing.clear()
    listing.update(
        {
            "step_id": history_step["id"],
            "get_next": get_next,
            "owner_filter": _owner_filter(scope, bookmarked),
            "order": _order(),
        }
    )
    history_step["is_searching"] = True
    _request(url, TASK_LIST, error="Could not load collections")
    if not get_next:
        load_bookmarked()


def _order() -> str:
    """Return the order of the collection listing chosen by the user.

    Returns:
        One of ``ORDERS``.
    """
    sprops = bpy.context.window_manager.blenderkit_collection  # type: ignore[attr-defined]
    order = getattr(sprops, "collection_order", ORDERS[0])
    return order if order in ORDERS else ORDERS[0]


def sort_tiles(tile_list: list[dict], order: str) -> list[dict]:
    """Sort collection tiles by a date field.

    Args:
        tile_list: Collection tiles.
        order: One of ``ORDERS``.

    Returns:
        The tiles in the order; tiles without the date come last.
    """
    field = order.lstrip("-")
    descending = order.startswith("-")

    def key(tile: dict) -> float:
        try:
            stamp = datetime.datetime.fromisoformat(tile.get(field) or "").timestamp()
        except ValueError:
            return math.inf  # unknown dates last, in both directions
        return -stamp if descending else stamp

    return sorted(tile_list, key=key)


def _owner_filter(scope: str, bookmarked: bool) -> Optional[tuple[bool, str]]:
    """Return how to filter listed collections by owner, if the server cannot.

    Args:
        scope: The owner scope, see ``SCOPES``.
        bookmarked: Whether the server lists bookmarked collections.

    Returns:
        (keep, user id): keep only the user's own collections, or drop them;
        None to keep the listing as it is.
    """
    user_id = my_user_id()
    if user_id is None:
        return None
    if scope == "others":
        return (False, user_id)
    if scope == "mine" and bookmarked:
        return (True, user_id)
    return None


def my_user_id() -> Optional[str]:
    """Return the id of the logged in user, as collection tiles store it.

    Returns:
        The user id, or None when nobody is logged in.
    """
    profile = global_vars.BKIT_PROFILE
    if profile is None or not utils.user_logged_in():
        return None
    return str(profile.id)


def _fill_step(history_step: dict, shown: list[dict], orig: dict) -> None:
    history_step["search_results"] = shown
    history_step["search_results_orig"] = orig
    history_step["is_searching"] = False
    history_step.pop("search_failed", None)


def _handle_list(task: client_tasks.Task) -> None:
    if not listing:
        return
    history_step = search.get_history_step(listing["step_id"])
    get_next = listing["get_next"]
    owner_filter = listing.get("owner_filter")
    order = listing.get("order", ORDERS[0])
    listing.clear()
    if history_step is None:
        return  # the user moved on to another search
    result = task.result if isinstance(task.result, dict) else {}
    tiles_found = [make_tile(c) for c in result.get("results") or []]
    count = result.get("count", len(tiles_found))
    if owner_filter is not None:
        keep, user_id = owner_filter
        kept = [t for t in tiles_found if (t["author"]["id"] == user_id) == keep]
        count = max(0, count - (len(tiles_found) - len(kept)))
        tiles_found = kept
    shown = []
    if get_next:
        # Drop the placeholders the asset bar added while the page loaded.
        previous = history_step.get("search_results") or []
        shown = [tile for tile in previous if not tile.get("placeholder")]
    shown.extend(tiles_found)
    shown = sort_tiles(shown, order)
    _fill_step(
        history_step,
        shown,
        {
            "results": [],
            "count": count,
            "next": result.get("next"),
        },
    )
    if not shown:
        reports.add_report("No collections found.")
    _open_asset_bar(reset_scroll=not get_next)
    for tile in tiles_found:
        if str(tile["thumbnail_small"]).endswith(".pending"):
            _request(
                collections_url(f"{tile['id']}/preview/"),
                TASK_PREVIEW,
                error="Could not load collection preview",
            )


def _open_asset_bar(reset_scroll: bool = True) -> None:
    ui_props = bpy.context.window_manager.blenderkitUI  # type: ignore[attr-defined]
    if not ui_props.assetbar_on:
        bpy.ops.view3d.run_assetbar_fix_context(keep_running=True, do_search=False)  # type: ignore[attr-defined]
    update_asset_bars(reset_scroll)


def update_asset_bars(reset_scroll: bool = False) -> None:
    from .asset_bar import asset_bar_op

    for operator in asset_bar_op.live_asset_bar_operators():
        try:
            if reset_scroll:
                operator.scroll_offset = 0
            operator.update_buttons()
        except ReferenceError:
            continue


# -----------------------------------------------------------------------------
# Covers
# -----------------------------------------------------------------------------


def _handle_preview(uuid: str, task: client_tasks.Task) -> None:
    tile = tiles.get(uuid)
    if tile is None:
        return
    result = task.result if isinstance(task.result, dict) else {}
    urls = [
        asset.get("thumbnailUrl")
        for asset in result.get("assets") or []
        if asset.get("thumbnailUrl")
    ]
    if not urls:
        _cover_ready(uuid, f"{uuid}.none", "", False)
        return
    url = urls[0]
    extension = os.path.splitext(urllib.parse.urlparse(url).path)[1] or ".jpg"
    filename = f"{uuid}{extension}"
    filepath = os.path.join(paths.get_temp_dir(COVERS_DIR), filename)
    if os.path.isfile(filepath):
        _cover_ready(uuid, filename, filepath, True)
        return

    def download() -> None:
        try:
            response = client_lib.blocking_file_download(url, filepath, "")
            ok = response.status_code == 200 and os.path.isfile(filepath)
        except Exception as e:
            bk_logger.warning("Collection cover download failed: %s", e)
            ok = False
        tasks_queue.add_task((_cover_ready, (uuid, filename, filepath, ok)))

    threading.Thread(target=download, daemon=True).start()


def _cover_ready(uuid: str, filename: str, filepath: str, ok: bool) -> None:
    from .asset_bar import asset_bar_op

    tile = tiles.get(uuid)
    if tile is None:
        return
    tile["thumbnail_small"] = filename
    tile["thumbnail"] = filename
    path = os.path.join(paths.get_temp_dir(COVERS_DIR), filename)
    global_vars.DATA["images available"][path] = ok
    if ok:
        ui_bgl.path_to_gpu_texture(filepath)
    for operator in asset_bar_op.live_asset_bar_operators():
        try:
            operator.update_image(uuid)
        except ReferenceError:
            continue


# -----------------------------------------------------------------------------
# Collection assets
# -----------------------------------------------------------------------------


def load_assets(tile: dict, on_ready: ReadyCallback) -> None:
    """Load the assets of a collection, then call ``on_ready``.

    Assets come from a search, which has the full asset data and downloads the
    thumbnails, and are sorted in the owner's order from the items endpoint.

    Args:
        tile: Collection tile from ``make_tile``.
        on_ready: Called with the tile and the sorted assets once loaded.
    """
    uuid = tile["id"]
    state = loads.get(uuid)
    if state is not None and state["done"]:
        on_ready(tile, state["assets"])
        return
    if state is not None:
        state["callbacks"] = [on_ready]
        return
    loads[uuid] = {
        "assets": [],
        "positions": None,
        "item_positions": {},
        "searching": True,
        "done": False,
        "callbacks": [on_ready],
    }
    _search_assets(uuid)
    _request(
        collections_url(f"{uuid}/items/?page_size={ITEMS_PAGE_SIZE}"),
        TASK_ITEMS,
        error="Could not load collection",
    )
    reports.add_report(f"Opening {tile['displayName']}...")


def _search_assets(uuid: str, next_url: str = "") -> None:
    page_size = search.MAX_PAGE_SIZE
    blender_version = utils.get_blender_version()
    scene_uuid = utils.get_scene_id()
    urlquery = next_url or search.query_to_url(
        {"collection": uuid},
        utils.get_addon_version(),
        blender_version,
        scene_uuid,
        page_size,
    )
    search_data = datas.SearchData(
        PREFS=utils.get_preferences(),
        tempdir=paths.get_temp_dir(ASSETS_DIR),
        urlquery=urlquery,
        asset_type=ASSET_TYPE,
        scene_uuid=scene_uuid,
        get_next=bool(next_url),
        page_size=page_size,
        blender_version=blender_version,
        is_validator=utils.profile_is_validator(),
        history_id="",
        search_order_by="default",
        task_type=TASK_SEARCH_ASSETS,
    )
    response = client_lib.asset_search(search_data)
    search_task_collections[response["task_id"]] = uuid


def handle_search_assets_task(task: client_tasks.Task) -> None:
    """Collect a page of a collection's assets.

    Args:
        task: Task of type ``TASK_SEARCH_ASSETS`` started by ``load_assets``.
    """
    if task.status not in ("finished", "error"):
        return
    uuid = search_task_collections.pop(task.task_id, "")
    state = loads.get(uuid)
    if state is None:
        return
    if task.status == "error":
        _fail(uuid, task.message)
        return

    results = task.result.get("results") or []
    search.restore_addon_variant_metadata(results)
    thumbnail_dir = paths.get_temp_dir(ASSETS_DIR)
    for result in results:
        asset_data = search.parse_result(result)
        if not asset_data:
            continue
        asset_data["thumbnail_dir"] = thumbnail_dir
        state["assets"].append(asset_data)

    next_url = task.result.get("next")
    if next_url and len(state["assets"]) < MAX_ITEMS:
        _search_assets(uuid, next_url)
        return
    state["searching"] = False
    _finish(uuid)


def _handle_items(uuid: str, task: client_tasks.Task) -> None:
    state = loads.get(uuid)
    if state is None:
        return
    result = task.result if isinstance(task.result, dict) else {}
    for item in result.get("results") or []:
        state["item_positions"][str(item.get("assetUuid"))] = item.get("position", 0)
    next_url = result.get("next")
    if next_url:
        _request(
            same_server_url(next_url, f"{uuid}/items/"),
            TASK_ITEMS,
            error="Could not load collection",
        )
        return
    state["positions"] = state.pop("item_positions")
    _finish(uuid)


def sort_assets(assets: list[dict], positions: dict[str, int]) -> list[dict]:
    """Sort assets in the owner's order; unknown assets keep their order at the end.

    Args:
        assets: Parsed assets.
        positions: Asset base id -> position in the collection.

    Returns:
        A new sorted list.
    """
    last = len(positions)
    indexed = list(enumerate(assets))
    indexed.sort(
        key=lambda pair: (positions.get(pair[1].get("assetBaseId"), last), pair[0])
    )
    return [asset for _, asset in indexed]


def _finish(uuid: str) -> None:
    state = loads.get(uuid)
    tile = tiles.get(uuid)
    if state is None or tile is None:
        return
    if state["searching"] or state["positions"] is None:
        return
    state["assets"] = sort_assets(state["assets"], state["positions"])
    state["done"] = True
    search.remember_assets(state["assets"])
    callbacks, state["callbacks"] = state["callbacks"], []
    if not state["assets"]:
        reports.add_report(f"{tile['displayName']} has no assets you can see.")
        return
    for callback in callbacks:
        callback(tile, state["assets"])


def _fail(uuid: str, message: str) -> None:
    loads.pop(uuid, None)
    bk_logger.warning("Loading collection %s failed: %s", uuid, message)
    reports.add_report(message or "Could not load collection", type="ERROR")


# -----------------------------------------------------------------------------
# Opening a collection as asset-bar results
# -----------------------------------------------------------------------------


def show_assets_in_asset_bar(tile: dict, assets: list[dict]) -> None:
    """Show a collection's assets as results of the active asset-bar tab.

    The collection becomes an active filter, so new searches made from the
    results stay within the collection.

    Args:
        tile: Collection tile.
        assets: Sorted assets of the collection.
    """
    search.set_active_filter(
        term=ASSET_TYPE, value=tile["id"], label=tile["displayName"], origin="data"
    )
    history_step = search.append_history_step(
        search_keywords="",
        search_results=list(assets),
        search_results_orig={"results": [], "count": len(assets)},
    )
    history_step["tab_name"] = tile["displayName"]
    search.update_tab_name(search.get_active_tab(), history_step)
    _open_asset_bar()


# -----------------------------------------------------------------------------
# Bookmarks
# -----------------------------------------------------------------------------


def can_bookmark(tile: dict) -> bool:
    """Return True for collections of other people; own ones have no bookmark."""
    return is_collection(tile) and tile["author"]["id"] != my_user_id()


def is_bookmarked(uuid: str) -> bool:
    """Return True when the logged in user bookmarked the collection."""
    return uuid in bookmarked_uuids and utils.user_logged_in()


def load_bookmarked() -> None:
    """Fetch which collections the user bookmarked, for the bookmark icons."""
    global bookmarked_loading
    if not utils.user_logged_in():
        bookmarked_loading = None
        bookmarked_uuids.clear()
        return
    bookmarked_loading = set()
    _request(
        collections_url(f"?scope=bookmarked&page_size={BOOKMARKED_PAGE_SIZE}"),
        TASK_BOOKMARKED,
        error="Could not load bookmarked collections",
    )


def _handle_bookmarked(task: client_tasks.Task) -> None:
    global bookmarked_loading
    if bookmarked_loading is None:
        return  # a bookmark changed meanwhile, the result may be outdated
    result = task.result if isinstance(task.result, dict) else {}
    bookmarked_loading.update(str(c.get("uuid")) for c in result.get("results") or [])
    next_url = result.get("next")
    if next_url:
        _request(
            same_server_url(next_url, ""),
            TASK_BOOKMARKED,
            error="Could not load bookmarked collections",
        )
        return
    bookmarked_uuids.clear()
    bookmarked_uuids.update(bookmarked_loading)
    bookmarked_loading = None
    update_asset_bars()


def set_bookmark(uuid: str, bookmarked: bool) -> None:
    """Bookmark a public collection, or remove the bookmark of a collection.

    Args:
        uuid: Collection uuid.
        bookmarked: True to bookmark, False to remove the bookmark.
    """
    global bookmarked_loading
    bookmarked_loading = None
    # Show the change right away, it is checked once the request finishes.
    if bookmarked:
        bookmarked_uuids.add(uuid)
    else:
        bookmarked_uuids.discard(uuid)
    _request(
        collections_url(f"{uuid}/bookmark/"),
        TASK_BOOKMARK,
        "PUT" if bookmarked else "DELETE",
        error="Could not change collection bookmark",
    )
    ui_props = bpy.context.window_manager.blenderkitUI  # type: ignore[attr-defined]
    if bookmarked or not ui_props.search_bookmarks:
        update_asset_bars()
        return
    # Drop the tile from the shown bookmarked collections.
    history_step = search.get_active_history_step()
    results = history_step.get("search_results", [])
    if any(result.get("id") == uuid and is_collection(result) for result in results):
        history_step["search_results"] = [
            result
            for result in results
            if not (result.get("id") == uuid and is_collection(result))
        ]
        _open_asset_bar()


# -----------------------------------------------------------------------------
# Task routing
# -----------------------------------------------------------------------------


def handle_request_task(task: client_tasks.Task) -> None:
    """Handle a finished request to the collections API.

    Args:
        task: Task of one of the ``REQUEST_TASKS`` types.
    """
    if task.status not in ("finished", "error"):
        return
    data = task.data if isinstance(task.data, dict) else {}
    uuid = collection_uuid(data.get("url", ""))
    if task.status == "error":
        bk_logger.warning("Collections request failed: %s", task.message)
        if task.task_type == TASK_LIST:
            history_step = search.get_history_step(listing.get("step_id", ""))
            if history_step is not None and not listing.get("get_next"):
                _fill_step(history_step, [], {"results": [], "count": 0})
            elif history_step is not None:
                history_step["is_searching"] = False
            listing.clear()
            reports.add_report(task.message, type="ERROR")
        elif task.task_type == TASK_ITEMS:
            _fail(uuid, task.message)
        elif task.task_type == TASK_BOOKMARK:
            reports.add_report(task.message, type="ERROR")
            load_bookmarked()  # undo the icon
        elif task.task_type == TASK_PREVIEW:
            _cover_ready(uuid, f"{uuid}.none", "", False)
        return

    if task.task_type == TASK_LIST:
        _handle_list(task)
    elif task.task_type == TASK_PREVIEW:
        _handle_preview(uuid, task)
    elif task.task_type == TASK_ITEMS:
        _handle_items(uuid, task)
    elif task.task_type == TASK_BOOKMARK:
        method = str(data.get("method", "")).upper()
        reports.add_report(
            "Collection bookmarked"
            if method == "PUT"
            else "Collection bookmark removed"
        )
        load_bookmarked()
    elif task.task_type == TASK_BOOKMARKED:
        _handle_bookmarked(task)


# -----------------------------------------------------------------------------
# Operators and popup
# -----------------------------------------------------------------------------


def collection_page_url(uuid: str) -> str:
    """Return the website page of a collection."""
    return f"{global_vars.SERVER}/collections/{uuid}/"


def close_popup(context: bpy.types.Context) -> None:
    """Close the collection popup a button of it was clicked in.

    Args:
        context: Context of the clicked button.
    """
    # Same as ClosePopupButton: resetting the screen closes open popups.
    if context.window is not None:
        context.window.screen = context.window.screen


def is_for_sale(tile: dict) -> bool:
    """Return True for a paid collection the user does not own yet."""
    label = price_label(tile)
    return label is not None and label[0] != "\u2713"


def draw_popup_properties(layout: bpy.types.UILayout, tile: dict) -> None:
    """Draw the properties box of a collection in the asset popup card.

    Args:
        layout: Layout of the popup card's properties column.
        tile: Collection tile.
    """
    box = layout.box()
    box.scale_y = 0.6
    box.label(text="Properties")
    box.separator()
    count = tile.get("itemCount", 0)
    rows = [("Assets", str(count))]
    if tile.get("ownerName"):
        rows.append(("Curated by", tile["ownerName"]))
    label = price_label(tile)
    if label is not None:
        rows.append(("Price", "Owned" if not is_for_sale(tile) else label[0].strip()))
        rows.append(("Sold as", "One complete set"))
    if tile.get("visibility"):
        rows.append(("Visibility", str(tile["visibility"]).capitalize()))
    for left, right in rows:
        split = box.row().split(factor=0.35)
        split.alignment = "RIGHT"
        split.label(text=left)
        split.label(text=right)


def draw_popup_menu(layout: bpy.types.UILayout, tile: dict) -> None:
    """Draw the actions of a collection in the asset popup card's menu column.

    Args:
        layout: Layout of the popup card's menu column.
        tile: Collection tile.
    """
    uuid = tile["id"]
    layout.operator_context = "EXEC_DEFAULT"
    op = layout.operator(
        BLENDERKIT_OT_open_collection.bl_idname,
        text="Open in mini asset bar",
        icon="SEQ_STRIP_DUPLICATE",
    )
    op.collection_id = uuid
    op.mode = "MINI_BAR"
    op = layout.operator(
        BLENDERKIT_OT_open_collection.bl_idname,
        text="Show as asset bar results",
        icon="VIEWZOOM",
    )
    op.collection_id = uuid
    op.mode = "SEARCH"
    layout.operator(
        "wm.url_open", text="View collection online", icon="URL"
    ).url = collection_page_url(uuid)
    if can_bookmark(tile) and utils.user_logged_in():
        bookmarked = is_bookmarked(uuid)
        op = layout.operator(
            BLENDERKIT_OT_collection_bookmark.bl_idname,
            text="Remove bookmark" if bookmarked else "Bookmark",
            icon="BOOKMARKS",
        )
        op.collection_id = uuid
        op.bookmarked = not bookmarked


def draw_popup_main_button(layout: bpy.types.UILayout, tile: dict) -> None:
    """Draw the big button under the thumbnail of the asset popup card.

    Opens the collection, or its website page to buy a paid one: collections
    are sold on the website only.

    Args:
        layout: The large-button row under the thumbnail.
        tile: Collection tile.
    """
    from .asset_bar import asset_bar_op

    if is_for_sale(tile):
        layout.operator(
            "wm.url_open",
            text=f"Buy on the website - {price_label(tile)[0].strip()}",
            icon="URL",
        ).url = collection_page_url(tile["id"])
        return
    layout.operator_context = "EXEC_DEFAULT"
    op = layout.operator(
        BLENDERKIT_OT_open_collection.bl_idname,
        text="Open Collection",
        icon="ASSET_MANAGER",
    )
    op.collection_id = tile["id"]
    op.mode = asset_bar_op.collection_click_mode()


class BLENDERKIT_OT_show_collections(bpy.types.Operator):
    """Show your collections in the asset bar"""

    bl_idname = "wm.blenderkit_show_collections"
    bl_label = "Show collections"
    bl_options = {"REGISTER", "INTERNAL"}

    scope: bpy.props.EnumProperty(  # type: ignore[valid-type]
        name="Collections",
        items=(
            ("all", "All", "All collections you can see"),
            ("bookmarked", "Bookmarked", "Collections you bookmarked on the website"),
            ("mine", "Mine", "Collections you created"),
            ("others", "Others", "Collections created by other people"),
        ),
        default="bookmarked",
    )

    def execute(self, context):
        show_collections(self.scope)
        return {"FINISHED"}


class BLENDERKIT_OT_open_collection(bpy.types.Operator):
    """Open a collection shown in the asset bar"""

    bl_idname = "wm.blenderkit_open_collection"
    bl_label = "Open collection"
    bl_options = {"REGISTER", "INTERNAL"}

    collection_id: bpy.props.StringProperty()  # type: ignore[valid-type]
    mode: bpy.props.EnumProperty(  # type: ignore[valid-type]
        items=(
            ("MINI_BAR", "In mini asset bar", "Show the assets in a mini asset bar"),
            ("SEARCH", "As asset bar results", "Show the assets as results"),
        ),
        default="MINI_BAR",
    )

    def execute(self, context):
        from .asset_bar import asset_bar_op

        close_popup(context)
        tile = tiles.get(self.collection_id)
        if tile is None:
            return {"CANCELLED"}
        if self.mode == "SEARCH":
            load_assets(tile, show_assets_in_asset_bar)
            return {"FINISHED"}
        operator = asset_bar_op.asset_bar_operator
        if operator is None:
            return {"CANCELLED"}
        results = search.get_search_results()
        for index, result in enumerate(results):
            if result is tile:
                operator.open_collection(index, mode="MINI_BAR")
                return {"FINISHED"}
        return {"CANCELLED"}


class BLENDERKIT_OT_collection_bookmark(bpy.types.Operator):
    """Bookmark a collection, or remove its bookmark"""

    bl_idname = "wm.blenderkit_collection_bookmark"
    bl_label = "Collection bookmark"
    bl_options = {"REGISTER", "INTERNAL"}

    collection_id: bpy.props.StringProperty()  # type: ignore[valid-type]
    bookmarked: bpy.props.BoolProperty(default=False)  # type: ignore[valid-type]

    def execute(self, context):
        if not self.collection_id:
            return {"CANCELLED"}
        close_popup(context)
        set_bookmark(self.collection_id, self.bookmarked)
        return {"FINISHED"}


classes = (
    BLENDERKIT_OT_show_collections,
    BLENDERKIT_OT_open_collection,
    BLENDERKIT_OT_collection_bookmark,
)


def register() -> None:
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
