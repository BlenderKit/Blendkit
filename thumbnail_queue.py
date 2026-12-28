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

"""Queue of model thumbnail renders and the candidates they produce.

Every "Generate thumbnail" click adds one candidate per requested render to the
asset and one job per candidate to a module-level FIFO queue. Only one
background Blender renders at a time, so queuing many renders does not exhaust
GPU memory. Finished renders stay on the asset as candidates, and the author
picks which one becomes the uploaded thumbnail.

The queue itself lives only in memory. Candidates are stored on the asset, so
they survive saving and reopening the .blend file; candidates whose job was
lost (for example after a restart) are shown as interrupted.
"""

import logging
import os
import tempfile
import uuid
from typing import Any, Optional

import bpy
import bpy.utils.previews
from bpy.props import EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy.types import PropertyGroup

from . import autothumb, utils


bk_logger = logging.getLogger(__name__)

QUEUE_POLL_INTERVAL = 0.5

CANDIDATE_STATES = (
    ("QUEUED", "Queued", "Waiting for its turn to render"),
    ("RENDERING", "Rendering", "Rendering in a background Blender"),
    ("DONE", "Done", "Rendered and ready to use"),
    ("FAILED", "Failed", "The render did not produce an image"),
)

THUMBNAIL_TYPES = (
    ("REGULAR", "Regular", "Standard rendered thumbnail"),
    ("WIREFRAME", "Wireframe", "Wireframe thumbnail"),
)

# Icon of each thumbnail type, shared by every thumbnail UI.
TYPE_ICONS = {"REGULAR": "SHADING_RENDERED", "WIREFRAME": "SHADING_WIRE"}

# Pending jobs, oldest first. A job is a dict with "uid", "owner" (see
# owner_key), "thumbnailer" ("MODEL" or "MATERIAL") and "args".
_pending: list[dict[str, Any]] = []
# The job that is rendering right now, with its subprocess under "proc".
_running: Optional[dict[str, Any]] = None
# Preview icons of finished candidates, keyed by candidate uid.
_previews = None


class BlenderKitThumbnailCandidate(PropertyGroup):
    """One rendered (or still queued) thumbnail an author can choose from."""

    uid: StringProperty(  # type: ignore[valid-type]
        name="ID",
        description="Unique ID linking the candidate to its render job",
        default="",
    )
    filepath: StringProperty(  # type: ignore[valid-type]
        name="File",
        description="Path of the rendered image, relative to the .blend when possible",
        subtype="NONE",
        default="",
    )
    state: EnumProperty(  # type: ignore[valid-type]
        name="State",
        items=CANDIDATE_STATES,
        default="QUEUED",
    )
    thumbnail_angle: StringProperty(name="Angle", default="")  # type: ignore[valid-type]
    thumbnail_snap_to: StringProperty(name="Snap", default="")  # type: ignore[valid-type]
    thumbnail_background_lightness: FloatProperty(  # type: ignore[valid-type]
        name="Background Lightness", default=0.0
    )
    thumbnail_samples: IntProperty(name="Samples", default=0)  # type: ignore[valid-type]
    thumbnail_resolution: StringProperty(name="Resolution", default="")  # type: ignore[valid-type]
    kind: EnumProperty(  # type: ignore[valid-type]
        name="Type",
        items=THUMBNAIL_TYPES,
        default="REGULAR",
        description="Which thumbnail slot this render can fill",
    )


class BlenderKitThumbnailQueueEntry(PropertyGroup):
    """One set of render settings in the thumbnail render queue.

    Entries live in the global thumbnail settings and are saved with the
    add-on preferences, so the same queue can be rendered for many assets.
    """

    thumbnail_type: EnumProperty(  # type: ignore[valid-type]
        name="Thumbnail Type",
        items=THUMBNAIL_TYPES,
        default="REGULAR",
        update=autothumb.save_thumbnail_settings,
    )
    thumbnail_angle: autothumb.thumbnail_angle_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_snap_to: autothumb.thumbnail_snap_to_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_background_lightness: autothumb.thumbnail_background_lightness_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_samples: autothumb.thumbnail_samples_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_resolution: autothumb.thumbnail_resolution_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_denoising: autothumb.thumbnail_denoising_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_material_color: autothumb.thumbnail_material_color_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_render_engine: autothumb.thumbnail_render_engine_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )


class BlenderKitMaterialQueueEntry(PropertyGroup):
    """One set of material render settings in the material render queue."""

    thumbnail_generator_type: autothumb.thumbnail_generator_type_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_scale: autothumb.thumbnail_scale_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_background: autothumb.thumbnail_background_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_background_lightness: autothumb.thumbnail_background_lightness_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_samples: autothumb.thumbnail_samples_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_resolution: autothumb.thumbnail_resolution_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_denoising: autothumb.thumbnail_denoising_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    adaptive_subdivision: autothumb.adaptive_subdivision_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )
    thumbnail_render_engine: autothumb.thumbnail_render_engine_prop(  # type: ignore[valid-type]
        update=autothumb.save_thumbnail_settings
    )


# Preview object styles of material thumbnails, as (key, name, description).
MATERIAL_STYLES = autothumb.thumbnail_generator_types

# Settings attribute of each render queue.
QUEUE_ATTRS = {"MODEL": "render_queue", "MATERIAL": "material_render_queue"}
QUEUE_KINDS = (
    ("MODEL", "Model", "Render queue of model and printable thumbnails"),
    ("MATERIAL", "Material", "Render queue of material thumbnails"),
)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def fill_material_queue_entry(
    entry: Any, settings: Any, style: Optional[str] = None
) -> None:
    """Copy the current material dialog settings into a queue entry.

    Args:
        entry: The BlenderKitMaterialQueueEntry to fill.
        settings: The global BlenderKitThumbnailSettings.
        style: Preview object style to use instead of the one in settings.
            Optional.
    """
    for name in utils.MATERIAL_QUEUE_ENTRY_FIELDS:
        value = getattr(settings, name)
        if name == "thumbnail_generator_type" and style is not None:
            value = style
        try:
            setattr(entry, name, value)
        except (TypeError, ValueError) as e:
            bk_logger.warning("Could not copy %s to the render queue: %s", name, e)


def material_label(entry: Any) -> str:
    """Return a short description of material render settings.

    Args:
        entry: A BlenderKitMaterialQueueEntry or settings group.

    Returns:
        A label such as "Ball · 1 m · bg 0.7".
    """
    styles = {key: name for key, name, _ in MATERIAL_STYLES}
    style = styles.get(entry.thumbnail_generator_type, entry.thumbnail_generator_type)
    label = f"{style} · {entry.thumbnail_scale:g} m"
    if entry.thumbnail_background:
        label += f" · bg {entry.thumbnail_background_lightness:.1f}"
    return label


def material_queue_entry_label(entry: Any) -> str:
    """Return a one line description of a material queue entry.

    Args:
        entry: A BlenderKitMaterialQueueEntry or settings group.

    Returns:
        A label such as "Ball · 1 m · 100 samples · 1024 px".
    """
    return (
        f"{material_label(entry)} · {entry.thumbnail_samples} samples"
        f" · {entry.thumbnail_resolution} px"
    )


def material_job_settings(entry: Any, use_selected_engine: bool) -> dict[str, Any]:
    """Return the render settings of one material entry as thumbnailer arguments.

    Args:
        entry: A BlenderKitMaterialQueueEntry or settings group.
        use_selected_engine: Use the entry's render engine. When False the
            render always uses Cycles.

    Returns:
        A dict with the keys the background material thumbnailer reads.
    """
    return {
        "thumbnail_render_engine": (
            entry.thumbnail_render_engine if use_selected_engine else "CYCLES"
        ),
        "thumbnail_type": entry.thumbnail_generator_type,
        "thumbnail_scale": entry.thumbnail_scale,
        "thumbnail_background": entry.thumbnail_background,
        "thumbnail_background_lightness": entry.thumbnail_background_lightness,
        "thumbnail_resolution": entry.thumbnail_resolution,
        "thumbnail_samples": entry.thumbnail_samples,
        "thumbnail_denoising": entry.thumbnail_denoising,
        "adaptive_subdivision": entry.adaptive_subdivision,
    }


def fill_queue_entry(
    entry: Any,
    settings: Any,
    angle: Optional[str] = None,
    thumbnail_type: str = "REGULAR",
) -> None:
    """Copy the current dialog settings into a queue entry.

    Args:
        entry: The BlenderKitThumbnailQueueEntry to fill.
        settings: The global BlenderKitThumbnailSettings.
        angle: Camera angle to use instead of the one in settings. Optional.
        thumbnail_type: "REGULAR" or "WIREFRAME".
    """
    entry.thumbnail_type = thumbnail_type
    for name in utils.THUMBNAIL_QUEUE_ENTRY_FIELDS:
        if name == "thumbnail_type":
            continue
        value = getattr(settings, name)
        if name == "thumbnail_angle" and angle is not None:
            value = angle
        try:
            setattr(entry, name, value)
        except (TypeError, ValueError) as e:
            bk_logger.warning("Could not copy %s to the render queue: %s", name, e)


def queue_entry_label(entry: Any) -> str:
    """Return a one line description of a queue entry.

    Args:
        entry: A BlenderKitThumbnailQueueEntry or settings group.

    Returns:
        A label such as "Angle 1 · ground · bg 0.7 · 100 samples · 1024 px".
    """
    label = candidate_label(
        entry.thumbnail_angle,
        entry.thumbnail_snap_to,
        entry.thumbnail_background_lightness,
        getattr(entry, "thumbnail_type", "REGULAR"),
    )
    return (
        f"{label} · {entry.thumbnail_samples} samples · {entry.thumbnail_resolution} px"
    )


def job_settings(
    entry: Any, use_selected_engine: bool, thumbnail_type: Optional[str] = None
) -> dict[str, Any]:
    """Return the render settings of one queue entry as thumbnailer arguments.

    Args:
        entry: A BlenderKitThumbnailQueueEntry or settings group.
        use_selected_engine: Use the entry's render engine. When False the
            render always uses Cycles, as for users without the elevated
            experimental features.
        thumbnail_type: Overrides the entry's type. Needed for the settings
            group, which has no type of its own. Optional.

    Returns:
        A dict with the thumbnail_* keys the background thumbnailer reads.
    """
    kind = thumbnail_type or getattr(entry, "thumbnail_type", "REGULAR")
    color = entry.thumbnail_material_color
    out = {
        "thumbnail_angle": entry.thumbnail_angle,
        "thumbnail_snap_to": entry.thumbnail_snap_to,
        "thumbnail_material_color": (color[0], color[1], color[2]),
        "thumbnail_resolution": entry.thumbnail_resolution,
        "thumbnail_samples": entry.thumbnail_samples,
        "thumbnail_denoising": entry.thumbnail_denoising,
        "thumbnail_background_lightness": entry.thumbnail_background_lightness,
        "thumbnail_render_engine": (
            entry.thumbnail_render_engine if use_selected_engine else "CYCLES"
        ),
    }
    if kind == "WIREFRAME":
        # Wireframes always render in Cycles and fill the wireframe slot.
        out["thumbnail_render_engine"] = "CYCLES"
        out["thumbnail_render_type"] = "WIREFRAME"
        out["thumbnail_upload_type"] = "wire_thumbnail"
    return out


def args_kind(args: dict[str, Any]) -> str:
    """Return the thumbnail type that thumbnailer arguments render.

    Args:
        args: Thumbnailer arguments.

    Returns:
        "WIREFRAME" or "REGULAR".
    """
    return (
        "WIREFRAME" if args.get("thumbnail_render_type") == "WIREFRAME" else "REGULAR"
    )


def slot_attr(candidate: "BlenderKitThumbnailCandidate") -> str:
    """Return the upload property a candidate fills when used.

    Args:
        candidate: A BlenderKitThumbnailCandidate.

    Returns:
        "wire_thumbnail" for wireframe renders, otherwise "thumbnail".
    """
    return "wire_thumbnail" if candidate.kind == "WIREFRAME" else "thumbnail"


def new_uid() -> str:
    """Return a short random ID for a candidate.

    Returns:
        An 8 character hexadecimal string.
    """
    return uuid.uuid4().hex[:8]


def candidate_file_stem(asset_slug: str, uid: str, kind: str = "REGULAR") -> str:
    """Return the file name, without extension, of a candidate render.

    The uid keeps names unique even while earlier jobs have not written their
    files yet, which the old "first free number" naming could not guarantee.

    Args:
        asset_slug: Slugified asset name.
        uid: The candidate's unique ID.
        kind: "REGULAR" or "WIREFRAME".

    Returns:
        The file stem, for example "chair_thumb_1a2b3c4d" or "chair_wire_1a2b3c4d".
    """
    part = "wire" if kind == "WIREFRAME" else "thumb"
    return f"{asset_slug}_{part}_{uid}"


def candidate_label(
    angle: str, snap: str, lightness: float, kind: str = "REGULAR"
) -> str:
    """Return a short, human readable description of a candidate's settings.

    Args:
        angle: Camera angle enum identifier.
        snap: Snap enum identifier.
        lightness: Background lightness, 0 to 1.
        kind: "REGULAR" or "WIREFRAME".

    Returns:
        A label such as "Angle 1 · ground · bg 0.7" or "Wire · Angle 1 · ground".
    """
    angle_names = {key: name for key, name, _ in autothumb.thumbnail_angles}
    snap_names = {key: name for key, name, _ in autothumb.thumbnail_snap}
    label = f"{angle_names.get(angle, angle)} · {snap_names.get(snap, snap)}"
    if kind == "WIREFRAME":
        # Wireframes render on a fixed dark background.
        return f"Wire · {label}"
    return f"{label} · bg {lightness:.1f}"


def is_job_active(uid: str) -> bool:
    """Return whether a candidate still has a pending or running job.

    Args:
        uid: The candidate's unique ID.

    Returns:
        True when the candidate's job is queued or rendering in this session.
    """
    if _running is not None and _running["uid"] == uid:
        return True
    return any(job["uid"] == uid for job in _pending)


def display_state(candidate: "BlenderKitThumbnailCandidate") -> str:
    """Return the state to show for a candidate.

    Args:
        candidate: A BlenderKitThumbnailCandidate.

    Returns:
        The stored state, or "INTERRUPTED" for a queued or rendering candidate
        whose job no longer exists (for example after restarting Blender).
    """
    if candidate.state in {"QUEUED", "RENDERING"} and not is_job_active(candidate.uid):
        return "INTERRUPTED"
    return candidate.state


def owner_key(asset: Any) -> str:
    """Return the key that ties queue jobs to their asset.

    Objects and materials live in separate collections and can share a
    name, so the key includes the collection.

    Args:
        asset: The asset's root object or its material.

    Returns:
        A key such as "objects:Chair" or "materials:Oak".
    """
    collection = "materials" if isinstance(asset, bpy.types.Material) else "objects"
    return f"{collection}:{asset.name}"


def _owner_from_key(key: str) -> Any:
    collection, _, name = key.partition(":")
    return getattr(bpy.data, collection).get(name)


def queue_counts(asset: Any) -> tuple[int, int]:
    """Return how many jobs of one asset are rendering and waiting.

    Args:
        asset: The asset's root object or its material.

    Returns:
        A (rendering, waiting) tuple.
    """
    key = owner_key(asset)
    rendering = int(_running is not None and _running["owner"] == key)
    waiting = sum(1 for job in _pending if job["owner"] == key)
    return rendering, waiting


def find_candidate(props: Any, uid: str) -> Optional["BlenderKitThumbnailCandidate"]:
    """Return the candidate with the given uid, or None.

    Args:
        props: The asset's upload properties.
        uid: The candidate's unique ID.

    Returns:
        The matching BlenderKitThumbnailCandidate, or None.
    """
    for candidate in props.thumbnail_candidates:
        if candidate.uid == uid:
            return candidate
    return None


def _candidate_index(props, uid: str) -> int:
    for i, candidate in enumerate(props.thumbnail_candidates):
        if candidate.uid == uid:
            return i
    return -1


def _abspath(filepath: str) -> str:
    return os.path.normpath(bpy.path.abspath(filepath)) if filepath else ""


def candidate_files(candidate: "BlenderKitThumbnailCandidate") -> list[str]:
    """Return the files of a candidate that removing it may delete.

    Only files the thumbnailer wrote count: a render named like
    candidate_file_stem() next to the saved .blend file, or in its own
    temporary folder for an unsaved file, and the scene saved beside it.

    Args:
        candidate: A BlenderKitThumbnailCandidate.

    Returns:
        The render and "<stem>.blend" paths, or an empty list for any other path.
    """
    image = _abspath(candidate.filepath)
    if not image or not candidate.uid:
        return []
    folder = os.path.normcase(os.path.dirname(image))
    blend_folder = os.path.dirname(bpy.data.filepath)
    temp_root = os.path.normcase(os.path.normpath(tempfile.gettempdir()))
    in_own_folder = os.path.dirname(folder) == temp_root or (
        bool(blend_folder)
        and folder == os.path.normcase(os.path.normpath(blend_folder))
    )
    stem, ext = os.path.splitext(os.path.basename(image))
    own_name = ext.lower() in {".jpg", ".png"} and stem.endswith(
        candidate_file_stem("", candidate.uid, candidate.kind)
    )
    if not (in_own_folder and own_name):
        return []
    # The thumbnailer also saves its scene next to the image as "<stem>.blend".
    return [image, os.path.splitext(image)[0] + ".blend"]


def is_active_thumbnail(props: Any, candidate: "BlenderKitThumbnailCandidate") -> bool:
    """Return whether a candidate is the asset's current thumbnail.

    Args:
        props: The asset's upload properties.
        candidate: A BlenderKitThumbnailCandidate.

    Returns:
        True when the candidate's slot (thumbnail or wireframe thumbnail)
        points at the candidate's file.
    """
    current = getattr(props, slot_attr(candidate), "")
    if not current or not candidate.filepath:
        return False
    return _abspath(current) == _abspath(candidate.filepath)


def running_kind(asset: Any) -> Optional[str]:
    """Return the type of the render running for an asset.

    Args:
        asset: The asset's root object or its material.

    Returns:
        "REGULAR" or "WIREFRAME", or None when nothing renders for the asset.
    """
    if _running is None or _running["owner"] != owner_key(asset):
        return None
    return args_kind(_running["args"])


# ---------------------------------------------------------------------------
# Queue
# ---------------------------------------------------------------------------


def enqueue(
    asset: Any,
    uid: str,
    filepath: str,
    args: dict[str, Any],
    thumbnailer: str = "MODEL",
    label: str = "",
) -> "BlenderKitThumbnailCandidate":
    """Add a candidate to the asset and a render job to the queue.

    Args:
        asset: The asset's root object, or its material.
        uid: Unique ID for the new candidate.
        filepath: Path the render will be saved to, with its extension.
        args: Arguments for the background thumbnailer.
        thumbnailer: "MODEL" or "MATERIAL": which thumbnailer renders the job.
        label: Description shown for the candidate. Built from the model
            arguments when empty.

    Returns:
        The new BlenderKitThumbnailCandidate.
    """
    props = asset.blenderkit
    candidate = props.thumbnail_candidates.add()
    candidate.uid = uid
    candidate.filepath = filepath
    candidate.state = "QUEUED"
    candidate.thumbnail_angle = args.get("thumbnail_angle", "")
    candidate.thumbnail_snap_to = args.get("thumbnail_snap_to", "")
    candidate.thumbnail_background_lightness = args.get(
        "thumbnail_background_lightness", 0.0
    )
    candidate.thumbnail_samples = args.get("thumbnail_samples", 0)
    candidate.thumbnail_resolution = args.get("thumbnail_resolution", "")
    candidate.kind = args_kind(args)
    candidate.name = label or candidate_label(
        candidate.thumbnail_angle,
        candidate.thumbnail_snap_to,
        candidate.thumbnail_background_lightness,
        candidate.kind,
    )

    _pending.append(
        {
            "uid": uid,
            "owner": owner_key(asset),
            "thumbnailer": thumbnailer,
            "args": args,
        }
    )
    if not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick, first_interval=0.1)
    return candidate


def cancel_asset_jobs(asset: Any) -> int:
    """Stop all queued and rendering jobs of one asset.

    Queued candidates are removed. The running render is terminated, and the
    next queue tick marks its candidate as failed.

    Args:
        asset: The asset's root object or its material.

    Returns:
        The number of jobs that were cancelled.
    """
    key = owner_key(asset)
    cancelled = [job for job in _pending if job["owner"] == key]
    for job in cancelled:
        _pending.remove(job)
        index = _candidate_index(asset.blenderkit, job["uid"])
        if index >= 0:
            asset.blenderkit.thumbnail_candidates.remove(index)
    count = len(cancelled)
    if _running is not None and _running["owner"] == key:
        _terminate(_running)
        count += 1
    return count


def cancel_job(uid: str) -> None:
    """Stop the job of one candidate, if it has one.

    Args:
        uid: The candidate's unique ID.
    """
    for job in list(_pending):
        if job["uid"] == uid:
            _pending.remove(job)
    if _running is not None and _running["uid"] == uid:
        _terminate(_running)


def _terminate(job: dict[str, Any]) -> None:
    proc = job.get("proc")
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
        except OSError as e:
            bk_logger.warning("Could not stop thumbnail render: %s", e)


def _start(job: dict[str, Any]) -> bool:
    """Start rendering one job.

    Args:
        job: The job to start.

    Returns:
        True when a render process is now running for the job.
    """
    global _running
    asset = _owner_from_key(job["owner"])
    if asset is None:
        return False
    candidate = find_candidate(asset.blenderkit, job["uid"])
    if candidate is None:  # deleted by the user while waiting
        return False
    starter = (
        autothumb.start_material_thumbnailer
        if job.get("thumbnailer") == "MATERIAL"
        else autothumb.start_model_thumbnailer
    )
    try:
        proc = starter(json_args=job["args"], props=asset.blenderkit)
    except Exception:
        bk_logger.exception("Thumbnail render could not start")
        proc = None
    if proc is None:
        candidate.state = "FAILED"
        return False
    candidate.state = "RENDERING"
    job["proc"] = proc
    _running = job
    return True


def _finish(job: dict[str, Any]) -> None:
    """Record the result of a finished job on its candidate.

    Args:
        job: The finished job.
    """
    asset = _owner_from_key(job["owner"])
    if asset is None:
        return
    props = asset.blenderkit
    candidate = find_candidate(props, job["uid"])
    if candidate is None:
        return
    image = _abspath(candidate.filepath)
    ok = job["proc"].returncode == 0 and os.path.isfile(image)
    candidate.state = "DONE" if ok else "FAILED"
    if not ok:
        return
    # Keep the author's choice: only fill the slot when nothing usable is in it.
    slot = slot_attr(candidate)
    current = getattr(props, slot, "")
    if not current or not os.path.isfile(_abspath(current)):
        setattr(props, slot, candidate.filepath)


def redraw_ui() -> None:
    """Tag the 3D view and properties areas of every window for redraw."""
    _redraw_ui()


def _redraw_ui() -> None:
    wm = bpy.context.window_manager
    if wm is None:
        return
    for window in wm.windows:
        for area in window.screen.areas:
            if area.type in {"VIEW_3D", "PROPERTIES"}:
                area.tag_redraw()


def _tick() -> Optional[float]:
    """Timer callback: collect a finished render and start the next one.

    Returns:
        Seconds until the next tick, or None to stop the timer when idle.
    """
    global _running
    if _running is not None:
        if _running["proc"].poll() is None:
            return QUEUE_POLL_INTERVAL
        try:
            _finish(_running)
        except Exception:
            bk_logger.exception("Could not record thumbnail render result")
        _running = None
        _redraw_ui()

    while _pending:
        job = _pending.pop(0)
        if _start(job):
            _redraw_ui()
            return QUEUE_POLL_INTERVAL
    _redraw_ui()
    return None


# ---------------------------------------------------------------------------
# Previews
# ---------------------------------------------------------------------------


def get_preview_icon(candidate: "BlenderKitThumbnailCandidate") -> int:
    """Return the icon ID of a finished candidate's image.

    Args:
        candidate: A BlenderKitThumbnailCandidate.

    Returns:
        The preview icon ID, or 0 when no image can be shown.
    """
    if _previews is None or candidate.state != "DONE":
        return 0
    preview = _previews.get(candidate.uid)
    if preview is None:
        path = _abspath(candidate.filepath)
        if not os.path.isfile(path):
            return 0
        preview = _previews.load(candidate.uid, path, "IMAGE")
    return preview.icon_id


# Same-size stand-ins for missing images, shipped in thumbnails/.
PLACEHOLDER_IMAGES = {
    "NOT_READY": "thumbnail_notready.jpg",
    "NOT_AVAILABLE": "thumbnail_not_available.jpg",
}


def get_placeholder_icon(name: str) -> int:
    """Return the icon ID of a placeholder image.

    Placeholders keep empty slots and unfinished renders the same size as
    real thumbnails, so the thumbnail UI does not jump around.

    Args:
        name: A key of PLACEHOLDER_IMAGES.

    Returns:
        The preview icon ID, or 0 when the image cannot be loaded.
    """
    if _previews is None or name not in PLACEHOLDER_IMAGES:
        return 0
    key = f"__placeholder_{name}"
    preview = _previews.get(key)
    if preview is None:
        path = os.path.join(
            os.path.dirname(__file__), "thumbnails", PLACEHOLDER_IMAGES[name]
        )
        if not os.path.isfile(path):
            return 0
        preview = _previews.load(key, path, "IMAGE")
    return preview.icon_id


def _drop_preview(uid: str) -> None:
    if _previews is not None and uid in _previews:
        del _previews[uid]


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------


def _active_asset_props(context: bpy.types.Context) -> tuple[Any, Any]:
    """Return the asset being uploaded and its upload properties.

    Args:
        context: The operator's context.

    Returns:
        (asset, props): the root object for models and printables, or the
        active material for materials; (None, None) when there is none.
    """
    asset = utils.get_active_asset()
    if asset is None or not hasattr(asset, "blenderkit"):
        return None, None
    return asset, asset.blenderkit


# Size of the enlarged preview. Previews are generated at 256 px, so much
# larger sizes only add blur.
PREVIEW_POPUP_SCALE = 16.0
PREVIEW_POPUP_WIDTH = 360


def finished_candidates(props: Any) -> list:
    """Return the finished candidates in the order the panel shows them.

    Args:
        props: The asset's upload properties.

    Returns:
        Finished candidates, newest first.
    """
    return [c for c in reversed(props.thumbnail_candidates) if c.state == "DONE"]


def neighbour_uids(props: Any, uid: str) -> tuple[str, str]:
    """Return the previous and next finished candidate around one candidate.

    Args:
        props: The asset's upload properties.
        uid: The candidate's unique ID.

    Returns:
        A (previous uid, next uid) tuple; an empty string where there is none.
    """
    uids = [c.uid for c in finished_candidates(props)]
    if uid not in uids:
        return "", ""
    i = uids.index(uid)
    previous_uid = uids[i - 1] if i > 0 else ""
    next_uid = uids[i + 1] if i + 1 < len(uids) else ""
    return previous_uid, next_uid


class BLENDERKIT_OT_preview_thumbnail_candidate(bpy.types.Operator):
    """Show this render larger"""

    bl_idname = "object.blenderkit_preview_thumbnail_candidate"
    bl_label = "Thumbnail Preview"
    bl_options = {"INTERNAL"}

    uid: StringProperty(options={"SKIP_SAVE"})  # type: ignore[valid-type]

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self, width=PREVIEW_POPUP_WIDTH)

    def execute(self, context):
        return {"FINISHED"}

    def draw(self, context):
        layout = self.layout
        _, props = _active_asset_props(context)
        candidate = find_candidate(props, self.uid) if props else None
        icon_id = get_preview_icon(candidate) if candidate else 0
        if not icon_id:
            layout.label(text="This thumbnail is not available", icon="ERROR")
            return
        layout.template_icon(icon_value=icon_id, scale=PREVIEW_POPUP_SCALE)
        layout.label(text=candidate.name, icon=TYPE_ICONS[candidate.kind])

        is_active = is_active_thumbnail(props, candidate)
        previous_uid, next_uid = neighbour_uids(props, candidate.uid)
        row = layout.row(align=True)
        # Arrows re-open this popup on the neighbouring render.
        row.operator_context = "INVOKE_DEFAULT"
        browse = row.row(align=True)
        browse.enabled = bool(previous_uid)
        op = browse.operator(self.bl_idname, text="", icon="TRIA_LEFT")
        op.uid = previous_uid
        use = row.operator(
            "object.blenderkit_use_thumbnail_candidate",
            text="In use" if is_active else "Use this thumbnail",
            icon="CHECKBOX_HLT" if is_active else "CHECKBOX_DEHLT",
            depress=is_active,
        )
        use.uid = candidate.uid
        browse = row.row(align=True)
        browse.enabled = bool(next_uid)
        op = browse.operator(self.bl_idname, text="", icon="TRIA_RIGHT")
        op.uid = next_uid
        op = layout.operator(
            "object.blenderkit_open_thumbnail_candidate",
            text="Open full size",
            icon="WINDOW",
        )
        op.uid = candidate.uid


def _find_image_editor(window: bpy.types.Window) -> Optional[bpy.types.Area]:
    for area in window.screen.areas:
        if area.type == "IMAGE_EDITOR":
            return area
    return None


def _fit_image_view(window: bpy.types.Window, area: bpy.types.Area) -> None:
    """Zoom an Image Editor so the whole image fills it.

    Args:
        window: Window of the Image Editor.
        area: The Image Editor area.
    """
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    if region is None or not hasattr(bpy.context, "temp_override"):
        return  # temp_override needs Blender 3.2+; the default zoom still works
    try:
        with bpy.context.temp_override(window=window, area=area, region=region):
            bpy.ops.image.view_all(fit_view=True)
    except (RuntimeError, TypeError) as e:
        bk_logger.debug("Could not fit the thumbnail view: %s", e)


def open_image_window(context: bpy.types.Context, image: bpy.types.Image) -> bool:
    """Show an image in its own Image Editor window.

    Uses Blender's render view window ("Render > View Render"), forced to
    open as a separate window, so the window is temporary and closing it
    leaves the user's layout unchanged.

    Args:
        context: The operator's context.
        image: The image to show.

    Returns:
        True when the image is shown in a window.
    """
    wm = context.window_manager
    before = {w.as_pointer() for w in wm.windows}
    view = context.preferences.view
    display_type = view.render_display_type
    try:
        view.render_display_type = "WINDOW"
        bpy.ops.render.view_show("INVOKE_DEFAULT")
    except RuntimeError as e:
        bk_logger.warning("Could not open an image window: %s", e)
        return False
    finally:
        view.render_display_type = display_type
    # A new window, or the render window that was already open.
    windows = [w for w in wm.windows if w.as_pointer() not in before] or [
        w for w in wm.windows if w.as_pointer() != context.window.as_pointer()
    ]
    for window in windows:
        area = _find_image_editor(window)
        if area is None:
            continue
        area.spaces.active.image = image
        # The window has no size until it is drawn; fit the view after that.
        bpy.app.timers.register(
            lambda w=window, a=area: _fit_image_view(w, a), first_interval=0.2
        )
        return True
    return False


class BLENDERKIT_OT_open_thumbnail_candidate(bpy.types.Operator):
    """Open this render at full size in its own Image Editor window"""

    bl_idname = "object.blenderkit_open_thumbnail_candidate"
    bl_label = "Open Full Size"
    bl_options = {"INTERNAL"}

    uid: StringProperty(options={"SKIP_SAVE"})  # type: ignore[valid-type]

    def execute(self, context):
        _, props = _active_asset_props(context)
        candidate = find_candidate(props, self.uid) if props else None
        path = _abspath(candidate.filepath) if candidate else ""
        if not path or not os.path.isfile(path):
            self.report({"WARNING"}, "This thumbnail is not available")
            return {"CANCELLED"}
        image = bpy.data.images.load(path, check_existing=True)
        if not open_image_window(context, image):
            self.report({"WARNING"}, "Could not open an image window")
            return {"CANCELLED"}
        return {"FINISHED"}


class BLENDERKIT_OT_use_thumbnail_candidate(bpy.types.Operator):
    """Use this render as the asset's thumbnail"""

    bl_idname = "object.blenderkit_use_thumbnail_candidate"
    bl_label = "Use Thumbnail"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    uid: StringProperty(options={"SKIP_SAVE"})  # type: ignore[valid-type]

    def execute(self, context):
        _, props = _active_asset_props(context)
        candidate = find_candidate(props, self.uid) if props else None
        if candidate is None or candidate.state != "DONE":
            self.report({"WARNING"}, "This thumbnail is not available")
            return {"CANCELLED"}
        setattr(props, slot_attr(candidate), candidate.filepath)
        return {"FINISHED"}


class BLENDERKIT_OT_remove_thumbnail_candidate(bpy.types.Operator):
    """Remove this render from the list and delete its files"""

    bl_idname = "object.blenderkit_remove_thumbnail_candidate"
    bl_label = "Remove Thumbnail"
    bl_options = {"REGISTER", "INTERNAL"}

    uid: StringProperty(options={"SKIP_SAVE"})  # type: ignore[valid-type]

    def execute(self, context):
        _, props = _active_asset_props(context)
        if props is None:
            return {"CANCELLED"}
        index = _candidate_index(props, self.uid)
        if index < 0:
            return {"CANCELLED"}
        candidate = props.thumbnail_candidates[index]
        cancel_job(candidate.uid)
        was_active = is_active_thumbnail(props, candidate)
        kind = candidate.kind
        slot = slot_attr(candidate)
        for path in candidate_files(candidate):
            if os.path.isfile(path):
                try:
                    os.remove(path)
                except OSError as e:
                    bk_logger.warning("Could not delete %s: %s", path, e)
        _drop_preview(candidate.uid)
        props.thumbnail_candidates.remove(index)
        if was_active:
            done = [
                c
                for c in props.thumbnail_candidates
                if c.state == "DONE" and c.kind == kind
            ]
            setattr(props, slot, done[-1].filepath if done else "")
        return {"FINISHED"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)


class BLENDERKIT_OT_cancel_thumbnail_queue(bpy.types.Operator):
    """Stop the current render and remove waiting renders of this asset"""

    bl_idname = "object.blenderkit_cancel_thumbnail_queue"
    bl_label = "Cancel Thumbnail Renders"
    bl_options = {"REGISTER", "INTERNAL"}

    def execute(self, context):
        asset, _ = _active_asset_props(context)
        if asset is None:
            return {"CANCELLED"}
        count = cancel_asset_jobs(asset)
        self.report({"INFO"}, f"Cancelled {count} thumbnail render(s)")
        return {"FINISHED"}


class BLENDERKIT_OT_clear_thumbnail_candidates(bpy.types.Operator):
    """Remove renders that are not the current thumbnail. Image files stay on disk"""

    bl_idname = "object.blenderkit_clear_thumbnail_candidates"
    bl_label = "Clear Unused Thumbnails"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def execute(self, context):
        _, props = _active_asset_props(context)
        if props is None:
            return {"CANCELLED"}
        for i in reversed(range(len(props.thumbnail_candidates))):
            candidate = props.thumbnail_candidates[i]
            if is_job_active(candidate.uid) or is_active_thumbnail(props, candidate):
                continue
            _drop_preview(candidate.uid)
            props.thumbnail_candidates.remove(i)
        return {"FINISHED"}


def _save_settings(context) -> None:
    autothumb.save_thumbnail_settings(None, context)


def _redraw_popup(context) -> None:
    # Buttons inside the generator dialog change the queue; redraw so the list
    # updates without moving the mouse.
    if context.area is not None:
        context.area.tag_redraw()
    if context.region is not None:
        context.region.tag_redraw()


class BLENDERKIT_OT_thumbnail_queue_add(bpy.types.Operator):
    """Add the current thumbnail settings to the render queue"""

    bl_idname = "object.blenderkit_thumbnail_queue_add"
    bl_label = "Add to Queue"
    bl_options = {"REGISTER", "INTERNAL"}

    queue: EnumProperty(  # type: ignore[valid-type]
        name="Queue", items=QUEUE_KINDS, default="MODEL", options={"SKIP_SAVE"}
    )
    all_angles: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="All Angles",
        description="Add one entry for every camera angle",
        default=False,
        options={"SKIP_SAVE"},
    )
    all_styles: bpy.props.BoolProperty(  # type: ignore[valid-type]
        name="All Styles",
        description="Add one entry for every material preview object",
        default=False,
        options={"SKIP_SAVE"},
    )
    thumbnail_type: EnumProperty(  # type: ignore[valid-type]
        name="Thumbnail Type",
        items=THUMBNAIL_TYPES,
        default="REGULAR",
        options={"SKIP_SAVE"},
    )

    def execute(self, context):
        settings = autothumb.get_thumbnail_settings()
        if self.queue == "MATERIAL":
            styles = (
                [key for key, _, _ in MATERIAL_STYLES] if self.all_styles else [None]
            )
            for style in styles:
                fill_material_queue_entry(
                    settings.material_render_queue.add(), settings, style
                )
            _save_settings(context)
            _redraw_popup(context)
            return {"FINISHED"}
        angles = (
            [key for key, _, _ in autothumb.thumbnail_angles]
            if self.all_angles
            else [None]
        )
        for angle in angles:
            fill_queue_entry(
                settings.render_queue.add(), settings, angle, self.thumbnail_type
            )
        _save_settings(context)
        _redraw_popup(context)
        return {"FINISHED"}


class BLENDERKIT_OT_thumbnail_queue_remove(bpy.types.Operator):
    """Remove these settings from the render queue"""

    bl_idname = "object.blenderkit_thumbnail_queue_remove"
    bl_label = "Remove from Queue"
    bl_options = {"REGISTER", "INTERNAL"}

    queue: EnumProperty(  # type: ignore[valid-type]
        name="Queue", items=QUEUE_KINDS, default="MODEL", options={"SKIP_SAVE"}
    )
    index: IntProperty(default=-1, options={"SKIP_SAVE"})  # type: ignore[valid-type]

    def execute(self, context):
        settings = autothumb.get_thumbnail_settings()
        queue = getattr(settings, QUEUE_ATTRS[self.queue])
        if not 0 <= self.index < len(queue):
            return {"CANCELLED"}
        queue.remove(self.index)
        _save_settings(context)
        _redraw_popup(context)
        return {"FINISHED"}


class BLENDERKIT_OT_thumbnail_queue_clear(bpy.types.Operator):
    """Remove all settings from the render queue"""

    bl_idname = "object.blenderkit_thumbnail_queue_clear"
    bl_label = "Clear Queue"
    bl_options = {"REGISTER", "INTERNAL"}

    queue: EnumProperty(  # type: ignore[valid-type]
        name="Queue", items=QUEUE_KINDS, default="MODEL", options={"SKIP_SAVE"}
    )

    def execute(self, context):
        settings = autothumb.get_thumbnail_settings()
        getattr(settings, QUEUE_ATTRS[self.queue]).clear()
        _save_settings(context)
        _redraw_popup(context)
        return {"FINISHED"}


operator_classes = (
    BLENDERKIT_OT_thumbnail_queue_add,
    BLENDERKIT_OT_thumbnail_queue_remove,
    BLENDERKIT_OT_thumbnail_queue_clear,
    BLENDERKIT_OT_preview_thumbnail_candidate,
    BLENDERKIT_OT_open_thumbnail_candidate,
    BLENDERKIT_OT_use_thumbnail_candidate,
    BLENDERKIT_OT_remove_thumbnail_candidate,
    BLENDERKIT_OT_cancel_thumbnail_queue,
    BLENDERKIT_OT_clear_thumbnail_candidates,
)


def register() -> None:
    """Register the queue operators and the preview collection.

    BlenderKitThumbnailQueueEntry and BlenderKitThumbnailCandidate are
    registered by __init__ before the property groups that use them.
    """
    global _previews
    for cls in operator_classes:
        bpy.utils.register_class(cls)
    _previews = bpy.utils.previews.new()


def unregister() -> None:
    """Stop the queue timer and unregister the operators and previews."""
    global _previews, _running
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    _pending.clear()
    _running = None
    if _previews is not None:
        bpy.utils.previews.remove(_previews)
        _previews = None
    for cls in reversed(operator_classes):
        bpy.utils.unregister_class(cls)
