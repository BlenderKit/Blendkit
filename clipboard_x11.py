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

"""Timeout-bounded reading of the X11 CLIPBOARD selection.

On X11, reading the clipboard is a synchronous round-trip to whichever client
owns the CLIPBOARD selection. When that owner dies without a clipboard manager
taking over ownership, the reply never arrives and the reader blocks forever
(see issue #2244). Blender's ``window_manager.clipboard`` has no timeout, so a
blocked read freezes the whole UI.

This module reads the clipboard on our own short-lived X11 connection using the
system ``libX11`` via ``ctypes`` (no shipped binaries, no third-party
dependency) and bounds the wait with ``select()`` so it can never hang. It is
used only on a genuine X11 session: ``is_available()`` returns ``False`` on
non-Linux platforms and on Wayland sessions (where ``WAYLAND_DISPLAY`` is set,
including XWayland shims that also set ``DISPLAY``), and callers should keep
using ``window_manager.clipboard`` there.

A read that cannot finish (owner frozen, or a large clipboard sent with the
chunked INCR protocol) costs the full timeout, and the add-on polls the
clipboard several times a second. To avoid paying that on every tick, the
clipboard is read only once per change: the XFixes extension tells us whenever
the CLIPBOARD owner changes, and between changes ``get_clipboard_text`` returns
``None`` without contacting the owner at all. Without XFixes we fall back to
asking the X server who owns the clipboard (answered by the server, so it never
blocks) and skip owners whose last read failed until ownership moves on.
"""

import ctypes
import logging
import os
import select
import sys
import time
from typing import Callable, Optional


bk_logger = logging.getLogger(__name__)

# X protocol constants
_SELECTION_NOTIFY = 31
_ANY_PROPERTY_TYPE = 0
_CURRENT_TIME = 0
_XA_CARDINAL = 6

# XFixes constants (X11/extensions/Xfixes.h)
_XFIXES_SELECTION_NOTIFY = 0  # added to the extension's event base
_XFIXES_SELECTION_MASK = (
    (1 << 0)  # XFixesSetSelectionOwnerNotifyMask
    | (1 << 1)  # XFixesSelectionWindowDestroyNotifyMask
    | (1 << 2)  # XFixesSelectionClientCloseNotifyMask
)

_Atom = ctypes.c_ulong
_Window = ctypes.c_ulong
_Time = ctypes.c_ulong


class _XSelectionEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("requestor", _Window),
        ("selection", _Atom),
        ("target", _Atom),
        ("property", _Atom),
        ("time", _Time),
    ]


class _XEventBuffer(ctypes.Structure):
    # Must be at least sizeof(XEvent) (24 longs on LP64) so XNextEvent cannot
    # write past the buffer; we only read the leading ``type`` field directly.
    _fields_ = [("type", ctypes.c_int), ("pad", ctypes.c_long * 32)]


# Lazily-initialised libX11 handle: None = not tried yet, False = unavailable.
_xlib = None


def _load_xlib():
    global _xlib
    if _xlib is not None:
        return _xlib or None

    # Wayland sessions (incl. XWayland shims like xwayland-satellite, which set
    # DISPLAY) keep the real clipboard on the Wayland side, so the X11 CLIPBOARD
    # selection is empty/unrelated there. Defer to window_manager.clipboard,
    # which reads the correct clipboard and doesn't hit the X11 dead-owner hang
    # under a compositor.
    if (
        not sys.platform.startswith("linux")
        or not os.environ.get("DISPLAY")
        or os.environ.get("WAYLAND_DISPLAY")
    ):
        _xlib = False
        return None

    lib = None
    for name in ("libX11.so.6", "libX11.so"):
        try:
            lib = ctypes.CDLL(name)
            break
        except OSError:
            continue
    if lib is None:
        bk_logger.info("libX11 not found; using window_manager.clipboard fallback")
        _xlib = False
        return None

    try:
        lib.XOpenDisplay.restype = ctypes.c_void_p
        lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
        lib.XInternAtom.restype = _Atom
        lib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        lib.XDefaultRootWindow.restype = _Window
        lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        lib.XCreateSimpleWindow.restype = _Window
        lib.XCreateSimpleWindow.argtypes = [
            ctypes.c_void_p,
            _Window,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_ulong,
            ctypes.c_ulong,
        ]
        lib.XDestroyWindow.argtypes = [ctypes.c_void_p, _Window]
        lib.XConvertSelection.argtypes = [
            ctypes.c_void_p,
            _Atom,
            _Atom,
            _Atom,
            _Window,
            _Time,
        ]
        lib.XFlush.argtypes = [ctypes.c_void_p]
        lib.XConnectionNumber.restype = ctypes.c_int
        lib.XConnectionNumber.argtypes = [ctypes.c_void_p]
        lib.XPending.restype = ctypes.c_int
        lib.XPending.argtypes = [ctypes.c_void_p]
        lib.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.XGetWindowProperty.restype = ctypes.c_int
        lib.XGetWindowProperty.argtypes = [
            ctypes.c_void_p,
            _Window,
            _Atom,
            ctypes.c_long,
            ctypes.c_long,
            ctypes.c_int,
            _Atom,
            ctypes.POINTER(_Atom),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte)),
        ]
        lib.XFree.argtypes = [ctypes.c_void_p]
        lib.XGetSelectionOwner.restype = _Window
        lib.XGetSelectionOwner.argtypes = [ctypes.c_void_p, _Atom]
    except AttributeError as e:
        bk_logger.info("libX11 missing expected symbol (%s); using fallback", e)
        _xlib = False
        return None

    _xlib = lib
    return lib


# Lazily-initialised libXfixes handle: None = not tried yet, False = unavailable.
_xfixes = None


def _load_xfixes():
    global _xfixes
    if _xfixes is not None:
        return _xfixes or None

    lib = None
    for name in ("libXfixes.so.3", "libXfixes.so"):
        try:
            lib = ctypes.CDLL(name)
            break
        except OSError:
            continue
    if lib is None:
        bk_logger.info("libXfixes not found; clipboard change tracking by owner")
        _xfixes = False
        return None

    try:
        int_p = ctypes.POINTER(ctypes.c_int)
        lib.XFixesQueryExtension.restype = ctypes.c_int
        lib.XFixesQueryExtension.argtypes = [ctypes.c_void_p, int_p, int_p]
        lib.XFixesQueryVersion.restype = ctypes.c_int
        lib.XFixesQueryVersion.argtypes = [ctypes.c_void_p, int_p, int_p]
        lib.XFixesSelectSelectionInput.restype = None
        lib.XFixesSelectSelectionInput.argtypes = [
            ctypes.c_void_p,
            _Window,
            _Atom,
            ctypes.c_ulong,
        ]
    except AttributeError as e:
        bk_logger.info("libXfixes missing expected symbol (%s)", e)
        _xfixes = False
        return None

    _xfixes = lib
    return lib


# Cached per-process connection and window so we don't reconnect every tick.
_display = None
_window = None
_atom_clipboard = None
_atom_utf8 = None
_atom_prop = None
_atom_incr = None
_atom_wm_pid = None

# Change tracking, so a clipboard that can't be read costs one timeout per
# change instead of one per tick.
# Event type of XFixesSelectionNotify on this connection; None = no XFixes.
_xfixes_notify_type = None
# XFixes mode: True until the current clipboard contents have been read once.
_clipboard_changed = True
# Fallback mode: owner window whose last read failed, skipped until it changes.
_failed_owner = None


def _watch_clipboard_changes(display: int, window: int, atom: int):
    """Ask the X server to notify us whenever the CLIPBOARD owner changes.

    Args:
        display: Open X display pointer.
        window: Our own window, which receives the notify events.
        atom: The CLIPBOARD atom.

    Returns:
        The XFixesSelectionNotify event type, or None if XFixes is unavailable.
    """
    xfixes = _load_xfixes()
    if xfixes is None:
        return None
    try:
        event_base = ctypes.c_int()
        error_base = ctypes.c_int()
        if not xfixes.XFixesQueryExtension(
            display, ctypes.byref(event_base), ctypes.byref(error_base)
        ):
            return None
        # The server requires the version handshake before any other request.
        major = ctypes.c_int(5)
        minor = ctypes.c_int(0)
        if not xfixes.XFixesQueryVersion(
            display, ctypes.byref(major), ctypes.byref(minor)
        ):
            return None
        xfixes.XFixesSelectSelectionInput(display, window, atom, _XFIXES_SELECTION_MASK)
    except Exception as e:
        bk_logger.info("XFixes clipboard watch failed (%s); tracking by owner", e)
        return None
    return event_base.value + _XFIXES_SELECTION_NOTIFY


def _ensure_connection(lib):
    global _display, _window
    global _atom_clipboard, _atom_utf8, _atom_prop, _atom_incr, _atom_wm_pid
    global _xfixes_notify_type, _clipboard_changed, _failed_owner
    if _display is not None:
        return True

    display = lib.XOpenDisplay(None)
    if not display:
        return False

    root = lib.XDefaultRootWindow(display)
    window = lib.XCreateSimpleWindow(display, root, 0, 0, 1, 1, 0, 0, 0)
    if not window:
        lib.XCloseDisplay(display)
        return False

    _display = display
    _window = window
    _atom_clipboard = lib.XInternAtom(display, b"CLIPBOARD", False)
    _atom_utf8 = lib.XInternAtom(display, b"UTF8_STRING", False)
    _atom_prop = lib.XInternAtom(display, b"BLENDERKIT_CLIPBOARD", False)
    _atom_incr = lib.XInternAtom(display, b"INCR", False)
    _atom_wm_pid = lib.XInternAtom(display, b"_NET_WM_PID", False)
    _xfixes_notify_type = _watch_clipboard_changes(display, window, _atom_clipboard)
    _clipboard_changed = True
    _failed_owner = None
    return True


def _reset_connection(lib):
    global _display, _window, _xfixes_notify_type
    _xfixes_notify_type = None
    if _display is not None:
        try:
            if _window:
                lib.XDestroyWindow(_display, _window)
            lib.XCloseDisplay(_display)
        except Exception:
            pass
    _display = None
    _window = None


def _read_property(lib):
    actual_type = _Atom()
    actual_format = ctypes.c_int()
    nitems = ctypes.c_ulong()
    bytes_after = ctypes.c_ulong()
    data_ptr = ctypes.POINTER(ctypes.c_ubyte)()

    status = lib.XGetWindowProperty(
        _display,
        _window,
        _atom_prop,
        0,
        0x7FFFFFFF,
        False,
        _ANY_PROPERTY_TYPE,
        ctypes.byref(actual_type),
        ctypes.byref(actual_format),
        ctypes.byref(nitems),
        ctypes.byref(bytes_after),
        ctypes.byref(data_ptr),
    )
    if status != 0 or not data_ptr:
        return None
    try:
        if actual_type.value == 0 or actual_type.value == _atom_incr:
            return None  # empty, or an INCR chunked transfer we intentionally skip
        nbytes = nitems.value * (actual_format.value // 8)
        raw = ctypes.string_at(ctypes.cast(data_ptr, ctypes.c_void_p), nbytes)
    finally:
        lib.XFree(data_ptr)
    return raw.decode("utf-8", "replace")


def is_available():
    """True when the ctypes X11 clipboard path can be used on this platform."""
    return _load_xlib() is not None


def _note_event(event):
    """Record a clipboard change if ``event`` is an XFixes selection notify."""
    global _clipboard_changed
    if _xfixes_notify_type is not None and event.type == _xfixes_notify_type:
        _clipboard_changed = True


def _drain_events(lib):
    """Handle queued events without blocking.

    Picks up XFixes change notifications and discards SelectionNotify replies
    that arrived after an earlier read had already timed out, so they can't be
    mistaken for the answer to the next request.
    """
    event = _XEventBuffer()
    while lib.XPending(_display) > 0:
        lib.XNextEvent(_display, ctypes.byref(event))
        _note_event(event)


def _should_read(lib: ctypes.CDLL):
    """Decide whether this tick may contact the clipboard owner.

    Args:
        lib: The loaded libX11 handle.

    Returns:
        Tuple ``(read, owner)``. ``owner`` is the owner window in fallback mode
        (to remember it if the read fails), or None in XFixes mode.
    """
    global _clipboard_changed
    if _xfixes_notify_type is not None:
        if not _clipboard_changed:
            return False, None
        # Cleared before reading: a change that lands during the read sets it
        # again, so the new contents are read on the next tick.
        _clipboard_changed = False
        return True, None

    # No XFixes: the X server (not the owner) answers this, so it can't block.
    owner = lib.XGetSelectionOwner(_display, _atom_clipboard)
    if not owner or owner == _failed_owner:
        return False, owner
    return True, owner


def _request_text(lib: ctypes.CDLL, timeout: float):
    """Ask the owner for the CLIPBOARD as UTF-8, waiting at most ``timeout``.

    Args:
        lib: The loaded libX11 handle.
        timeout: Maximum seconds to wait for the owner's reply.

    Returns:
        The clipboard text, or None if refused, timed out, empty or INCR.
    """
    lib.XConvertSelection(
        _display,
        _atom_clipboard,
        _atom_utf8,
        _atom_prop,
        _window,
        _CURRENT_TIME,
    )
    lib.XFlush(_display)

    fd = lib.XConnectionNumber(_display)
    deadline = time.monotonic() + timeout
    event = _XEventBuffer()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        readable, _, _ = select.select([fd], [], [], remaining)
        if not readable:
            return None
        while lib.XPending(_display) > 0:
            lib.XNextEvent(_display, ctypes.byref(event))
            if event.type != _SELECTION_NOTIFY:
                _note_event(event)
                continue
            sel = ctypes.cast(
                ctypes.byref(event), ctypes.POINTER(_XSelectionEvent)
            ).contents
            if sel.property == 0:
                return None  # conversion refused (e.g. dead/absent owner)
            return _read_property(lib)


def _owned_by_this_process(lib: ctypes.CDLL, owner: int):
    """Check whether the clipboard owner window belongs to this process.

    When something is copied inside Blender, Blender's own window owns the
    CLIPBOARD. Asking it over X11 can't work: the request is answered by
    Blender's event loop, which is blocked while we wait for the answer, so the
    read always times out.

    Args:
        lib: The loaded libX11 handle.
        owner: The CLIPBOARD owner window.

    Returns:
        True if the owner window's ``_NET_WM_PID`` is our process id.
    """
    actual_type = _Atom()
    actual_format = ctypes.c_int()
    nitems = ctypes.c_ulong()
    bytes_after = ctypes.c_ulong()
    data_ptr = ctypes.POINTER(ctypes.c_ubyte)()
    status = lib.XGetWindowProperty(
        _display,
        owner,
        _atom_wm_pid,
        0,
        1,
        False,
        _XA_CARDINAL,
        ctypes.byref(actual_type),
        ctypes.byref(actual_format),
        ctypes.byref(nitems),
        ctypes.byref(bytes_after),
        ctypes.byref(data_ptr),
    )
    if status != 0 or not data_ptr:
        return False
    try:
        if actual_format.value != 32 or nitems.value < 1:
            return False
        # Xlib returns format-32 property data as an array of C longs.
        pid = ctypes.cast(data_ptr, ctypes.POINTER(ctypes.c_ulong))[0]
    finally:
        lib.XFree(data_ptr)
    return pid == os.getpid()


def get_clipboard_text(
    timeout: float = 0.2, own_clipboard: Optional[Callable[[], str]] = None
):
    """Return the CLIPBOARD selection as text, or None if there is nothing new.

    Never blocks longer than ``timeout`` seconds, and contacts the clipboard
    owner at most once per clipboard change (see the module docstring), so a
    clipboard that can't be read costs one timeout rather than one per call.

    A None result means "nothing to act on this tick" (unchanged since the last
    read, no owner, refused, timed out, or empty) and callers should simply
    skip; it must NOT be treated as an empty clipboard to act on.

    Args:
        timeout: Maximum seconds to wait for the clipboard owner's reply.
        own_clipboard: Callable returning the clipboard text, used instead of
            X11 when this process (Blender) owns the clipboard. Blender's
            ``window_manager.clipboard`` answers that from memory. If None, a
            clipboard owned by this process is skipped.

    Returns:
        The clipboard text, or None.
    """
    global _failed_owner
    lib = _load_xlib()
    if lib is None:
        return None

    try:
        if not _ensure_connection(lib):
            return None
        _drain_events(lib)
        read, owner = _should_read(lib)
        if not read:
            return None
        if owner is None:  # XFixes mode doesn't look up the owner by itself
            owner = lib.XGetSelectionOwner(_display, _atom_clipboard)
            if not owner:
                return None
        if _owned_by_this_process(lib, owner):
            return own_clipboard() if own_clipboard is not None else None
        text = _request_text(lib, timeout)
        if _xfixes_notify_type is None:
            _failed_owner = owner if text is None else None
        return text
    except Exception as e:
        bk_logger.warning("X11 clipboard read failed: %s", e)
        _reset_connection(lib)
        return None
