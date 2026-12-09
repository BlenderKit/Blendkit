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

import ctypes
import unittest
from unittest import mock


# ``test.py`` imports this as ``<addon>.tests.<name>``; strip ``.tests`` so
# ``__package__`` is the add-on's own module - needed by the relative import.
if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]

from . import clipboard_x11


class _NoSymbols:
    """Fake CDLL handle whose every attribute access raises AttributeError."""

    def __getattr__(self, name):
        raise AttributeError(name)


class ClipboardX11TestBase(unittest.TestCase):
    def setUp(self):
        # Reset the module's lazily-cached state before every test so gating and
        # connection logic is exercised from a clean slate.
        self._reset_state()
        # Never load the real libXfixes: it would be handed fake display pointers.
        clipboard_x11._xfixes = False
        self.addCleanup(self._reset_state)

    def _reset_state(self):
        clipboard_x11._xlib = None
        clipboard_x11._xfixes = None
        clipboard_x11._display = None
        clipboard_x11._window = None
        clipboard_x11._xfixes_notify_type = None
        clipboard_x11._clipboard_changed = True
        clipboard_x11._failed_owner = None


class TestLoadXlibGating(ClipboardX11TestBase):
    def test_cached_false_returns_none(self):
        clipboard_x11._xlib = False
        self.assertIsNone(clipboard_x11._load_xlib())

    def test_cached_lib_is_returned(self):
        sentinel = object()
        clipboard_x11._xlib = sentinel
        self.assertIs(clipboard_x11._load_xlib(), sentinel)

    def test_non_linux_disables(self):
        with mock.patch.object(clipboard_x11.sys, "platform", "win32"):
            self.assertIsNone(clipboard_x11._load_xlib())
        self.assertIs(clipboard_x11._xlib, False)

    def test_linux_without_display_disables(self):
        with (
            mock.patch.object(clipboard_x11.sys, "platform", "linux"),
            mock.patch.dict(clipboard_x11.os.environ, {}, clear=True),
        ):
            self.assertIsNone(clipboard_x11._load_xlib())
        self.assertIs(clipboard_x11._xlib, False)

    def test_wayland_session_disables(self):
        env = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}
        with (
            mock.patch.object(clipboard_x11.sys, "platform", "linux"),
            mock.patch.dict(clipboard_x11.os.environ, env, clear=True),
        ):
            self.assertIsNone(clipboard_x11._load_xlib())
        self.assertIs(clipboard_x11._xlib, False)

    def test_libx11_not_found_disables(self):
        env = {"DISPLAY": ":0"}
        with (
            mock.patch.object(clipboard_x11.sys, "platform", "linux"),
            mock.patch.dict(clipboard_x11.os.environ, env, clear=True),
            mock.patch.object(
                clipboard_x11.ctypes, "CDLL", side_effect=OSError("nope")
            ),
        ):
            self.assertIsNone(clipboard_x11._load_xlib())
        self.assertIs(clipboard_x11._xlib, False)

    def test_missing_symbol_disables(self):
        env = {"DISPLAY": ":0"}
        with (
            mock.patch.object(clipboard_x11.sys, "platform", "linux"),
            mock.patch.dict(clipboard_x11.os.environ, env, clear=True),
            mock.patch.object(clipboard_x11.ctypes, "CDLL", return_value=_NoSymbols()),
        ):
            self.assertIsNone(clipboard_x11._load_xlib())
        self.assertIs(clipboard_x11._xlib, False)

    def test_successful_load_returns_lib(self):
        env = {"DISPLAY": ":0"}
        fake_lib = mock.MagicMock()
        with (
            mock.patch.object(clipboard_x11.sys, "platform", "linux"),
            mock.patch.dict(clipboard_x11.os.environ, env, clear=True),
            mock.patch.object(clipboard_x11.ctypes, "CDLL", return_value=fake_lib),
        ):
            self.assertIs(clipboard_x11._load_xlib(), fake_lib)
            self.assertTrue(clipboard_x11.is_available())


class TestIsAvailable(ClipboardX11TestBase):
    def test_reflects_load_xlib_none(self):
        with mock.patch.object(clipboard_x11, "_load_xlib", return_value=None):
            self.assertFalse(clipboard_x11.is_available())

    def test_reflects_load_xlib_lib(self):
        with mock.patch.object(clipboard_x11, "_load_xlib", return_value=object()):
            self.assertTrue(clipboard_x11.is_available())


class TestEnsureConnection(ClipboardX11TestBase):
    def _fake_lib(self):
        lib = mock.MagicMock()
        lib.XOpenDisplay.return_value = 111
        lib.XDefaultRootWindow.return_value = 1
        lib.XCreateSimpleWindow.return_value = 222
        lib.XInternAtom.side_effect = [10, 20, 30, 40, 50]
        return lib

    def test_success_sets_globals(self):
        lib = self._fake_lib()
        self.assertTrue(clipboard_x11._ensure_connection(lib))
        self.assertEqual(clipboard_x11._display, 111)
        self.assertEqual(clipboard_x11._window, 222)
        self.assertEqual(clipboard_x11._atom_clipboard, 10)

    def test_already_connected_short_circuits(self):
        clipboard_x11._display = 999
        lib = mock.MagicMock()
        self.assertTrue(clipboard_x11._ensure_connection(lib))
        lib.XOpenDisplay.assert_not_called()

    def test_open_display_failure(self):
        lib = mock.MagicMock()
        lib.XOpenDisplay.return_value = 0
        self.assertFalse(clipboard_x11._ensure_connection(lib))
        self.assertIsNone(clipboard_x11._display)

    def test_window_creation_failure_closes_display(self):
        lib = self._fake_lib()
        lib.XCreateSimpleWindow.return_value = 0
        self.assertFalse(clipboard_x11._ensure_connection(lib))
        lib.XCloseDisplay.assert_called_once_with(111)
        self.assertIsNone(clipboard_x11._display)


class TestResetConnection(ClipboardX11TestBase):
    def test_reset_when_connected(self):
        clipboard_x11._display = 5
        clipboard_x11._window = 6
        lib = mock.MagicMock()
        clipboard_x11._reset_connection(lib)
        lib.XDestroyWindow.assert_called_once_with(5, 6)
        lib.XCloseDisplay.assert_called_once_with(5)
        self.assertIsNone(clipboard_x11._display)
        self.assertIsNone(clipboard_x11._window)

    def test_reset_when_not_connected_is_noop(self):
        lib = mock.MagicMock()
        clipboard_x11._reset_connection(lib)
        lib.XCloseDisplay.assert_not_called()

    def test_reset_swallows_errors(self):
        clipboard_x11._display = 5
        clipboard_x11._window = 6
        lib = mock.MagicMock()
        lib.XDestroyWindow.side_effect = RuntimeError("boom")
        clipboard_x11._reset_connection(lib)  # must not raise
        self.assertIsNone(clipboard_x11._display)


class TestReadProperty(ClipboardX11TestBase):
    def test_bad_status_returns_none(self):
        clipboard_x11._display = 1
        clipboard_x11._window = 1
        clipboard_x11._atom_prop = 1
        clipboard_x11._atom_incr = 2
        lib = mock.MagicMock()
        lib.XGetWindowProperty.return_value = 1  # non-zero X status
        self.assertIsNone(clipboard_x11._read_property(lib))


class TestGetClipboardText(ClipboardX11TestBase):
    def _fake_select(self, result):
        fake = mock.MagicMock()
        fake.select.return_value = result
        return fake

    def test_unavailable_returns_none(self):
        with mock.patch.object(clipboard_x11, "_load_xlib", return_value=None):
            self.assertIsNone(clipboard_x11.get_clipboard_text())

    def test_connection_failure_returns_none(self):
        with (
            mock.patch.object(
                clipboard_x11, "_load_xlib", return_value=mock.MagicMock()
            ),
            mock.patch.object(clipboard_x11, "_ensure_connection", return_value=False),
        ):
            self.assertIsNone(clipboard_x11.get_clipboard_text())

    def test_timeout_returns_none(self):
        lib = mock.MagicMock()
        lib.XConnectionNumber.return_value = 7
        lib.XPending.return_value = 0
        lib.XGetSelectionOwner.return_value = 5
        with (
            mock.patch.object(clipboard_x11, "_load_xlib", return_value=lib),
            mock.patch.object(clipboard_x11, "_ensure_connection", return_value=True),
            mock.patch.object(clipboard_x11, "select", self._fake_select(([], [], []))),
        ):
            clipboard_x11._display = 1
            clipboard_x11._window = 1
            self.assertIsNone(clipboard_x11.get_clipboard_text(timeout=0.2))

    def test_exception_returns_none_and_resets(self):
        lib = mock.MagicMock()
        with (
            mock.patch.object(clipboard_x11, "_load_xlib", return_value=lib),
            mock.patch.object(
                clipboard_x11, "_ensure_connection", side_effect=RuntimeError("boom")
            ),
            mock.patch.object(clipboard_x11, "_reset_connection") as reset,
        ):
            self.assertIsNone(clipboard_x11.get_clipboard_text())
            reset.assert_called_once_with(lib)

    def _run_with_event(self, prop_value, read_return):
        """Drive get_clipboard_text through one SelectionNotify event."""
        lib = mock.MagicMock()
        lib.XConnectionNumber.return_value = 7
        lib.XGetSelectionOwner.return_value = 5
        # First XPending is the pre-read drain (empty), then the reply arrives.
        lib.XPending.side_effect = [0, 1, 0]
        buffer = clipboard_x11._XEventBuffer()

        def fake_next_event(_display, _ref):
            sel = ctypes.cast(
                ctypes.byref(buffer),
                ctypes.POINTER(clipboard_x11._XSelectionEvent),
            ).contents
            sel.type = clipboard_x11._SELECTION_NOTIFY
            sel.property = prop_value

        lib.XNextEvent.side_effect = fake_next_event

        with (
            mock.patch.object(clipboard_x11, "_load_xlib", return_value=lib),
            mock.patch.object(clipboard_x11, "_ensure_connection", return_value=True),
            mock.patch.object(clipboard_x11, "_XEventBuffer", lambda: buffer),
            mock.patch.object(
                clipboard_x11, "_read_property", return_value=read_return
            ),
            mock.patch.object(
                clipboard_x11, "select", self._fake_select(([7], [], []))
            ),
        ):
            clipboard_x11._display = 1
            clipboard_x11._window = 1
            return clipboard_x11.get_clipboard_text(timeout=0.5)

    def test_successful_read(self):
        self.assertEqual(
            self._run_with_event(prop_value=42, read_return="asset_base_id:x"),
            "asset_base_id:x",
        )

    def test_refused_conversion_returns_none(self):
        self.assertIsNone(self._run_with_event(prop_value=0, read_return="ignored"))

    def test_non_selection_event_then_timeout(self):
        lib = mock.MagicMock()
        lib.XConnectionNumber.return_value = 7
        lib.XGetSelectionOwner.return_value = 5
        lib.XPending.side_effect = [0, 1, 0, 0]
        buffer = clipboard_x11._XEventBuffer()

        def fake_next_event(_display, _ref):
            buffer.type = clipboard_x11._SELECTION_NOTIFY + 1  # some other event

        lib.XNextEvent.side_effect = fake_next_event
        # First select() is readable (delivers the unrelated event), second
        # select() times out, so the call returns None without blocking.
        fake_select = mock.MagicMock()
        fake_select.select.side_effect = [([7], [], []), ([], [], [])]

        with (
            mock.patch.object(clipboard_x11, "_load_xlib", return_value=lib),
            mock.patch.object(clipboard_x11, "_ensure_connection", return_value=True),
            mock.patch.object(clipboard_x11, "_XEventBuffer", lambda: buffer),
            mock.patch.object(clipboard_x11, "select", fake_select),
        ):
            clipboard_x11._display = 1
            clipboard_x11._window = 1
            self.assertIsNone(clipboard_x11.get_clipboard_text(timeout=0.5))


class TestChangeTracking(ClipboardX11TestBase):
    """The owner is contacted at most once per clipboard change."""

    NOTIFY = 87  # fake XFixesSelectionNotify event type

    def _lib(self, pending_events=()):
        """Fake libX11 whose queue holds ``pending_events`` (event types)."""
        lib = mock.MagicMock()
        queue = list(pending_events)
        lib.XPending.side_effect = lambda _d: len(queue)

        def next_event(_display, ref):
            ref._obj.type = queue.pop(0)

        lib.XNextEvent.side_effect = next_event
        return lib, queue

    def _call(self, lib, request, own=False, own_clipboard=None):
        with (
            mock.patch.object(clipboard_x11, "_load_xlib", return_value=lib),
            mock.patch.object(clipboard_x11, "_ensure_connection", return_value=True),
            mock.patch.object(clipboard_x11, "_request_text", request),
            mock.patch.object(
                clipboard_x11, "_owned_by_this_process", return_value=own
            ),
        ):
            return clipboard_x11.get_clipboard_text(own_clipboard=own_clipboard)

    def _xfixes_mode(self, changed):
        clipboard_x11._display = 1
        clipboard_x11._window = 1
        clipboard_x11._xfixes_notify_type = self.NOTIFY
        clipboard_x11._clipboard_changed = changed

    def test_unchanged_clipboard_is_not_requested(self):
        self._xfixes_mode(changed=False)
        lib, _ = self._lib()
        request = mock.MagicMock(return_value="x")
        self.assertIsNone(self._call(lib, request))
        request.assert_not_called()

    def test_change_event_triggers_exactly_one_read(self):
        self._xfixes_mode(changed=False)
        lib, queue = self._lib([self.NOTIFY])
        request = mock.MagicMock(return_value="asset_base_id:x")
        self.assertEqual(self._call(lib, request), "asset_base_id:x")
        self.assertIsNone(self._call(lib, request))
        self.assertEqual(request.call_count, 1)
        queue.append(self.NOTIFY)
        self.assertEqual(self._call(lib, request), "asset_base_id:x")
        self.assertEqual(request.call_count, 2)

    def test_failed_read_is_not_retried_until_change(self):
        self._xfixes_mode(changed=True)
        lib, _ = self._lib()
        request = mock.MagicMock(return_value=None)  # e.g. frozen owner timeout
        for _ in range(5):
            self.assertIsNone(self._call(lib, request))
        self.assertEqual(request.call_count, 1)

    def test_change_during_read_is_read_next_tick(self):
        self._xfixes_mode(changed=True)
        lib, _ = self._lib()

        def request(_lib, _timeout):
            clipboard_x11._clipboard_changed = True  # notify arrived mid-read
            return "old"

        request = mock.MagicMock(side_effect=request)
        self._call(lib, request)
        self._call(lib, request)
        self.assertEqual(request.call_count, 2)

    def test_unrelated_events_are_ignored(self):
        self._xfixes_mode(changed=False)
        lib, _ = self._lib([clipboard_x11._SELECTION_NOTIFY, self.NOTIFY + 1])
        request = mock.MagicMock(return_value="x")
        self.assertIsNone(self._call(lib, request))
        request.assert_not_called()

    def _fallback_lib(self, owners):
        clipboard_x11._display = 1
        clipboard_x11._window = 1
        lib, _ = self._lib()
        lib.XGetSelectionOwner.side_effect = owners
        return lib

    def test_fallback_skips_failed_owner_until_it_changes(self):
        lib = self._fallback_lib([5, 5, 5, 6])
        request = mock.MagicMock(side_effect=[None, "y"])
        self.assertIsNone(self._call(lib, request))  # owner 5 fails
        self.assertIsNone(self._call(lib, request))  # owner 5 skipped
        self.assertIsNone(self._call(lib, request))  # owner 5 skipped
        self.assertEqual(self._call(lib, request), "y")  # new owner 6 read
        self.assertEqual(request.call_count, 2)

    def test_fallback_without_owner_skips(self):
        lib = self._fallback_lib([0])
        request = mock.MagicMock(return_value="x")
        self.assertIsNone(self._call(lib, request))
        request.assert_not_called()

    def test_fallback_keeps_reading_working_owner(self):
        lib = self._fallback_lib([5, 5])
        request = mock.MagicMock(return_value="x")
        self.assertEqual(self._call(lib, request), "x")
        self.assertEqual(self._call(lib, request), "x")
        self.assertEqual(request.call_count, 2)


class TestOwnClipboard(TestChangeTracking):
    """Text copied inside Blender: Blender's window owns the clipboard."""

    def test_self_owned_uses_own_clipboard_not_x11(self):
        self._xfixes_mode(changed=True)
        lib, _ = self._lib()
        request = mock.MagicMock(return_value="x")
        own = mock.MagicMock(return_value="Cube")
        self.assertEqual(self._call(lib, request, own=True, own_clipboard=own), "Cube")
        request.assert_not_called()
        own.assert_called_once_with()

    def test_self_owned_without_reader_skips(self):
        self._xfixes_mode(changed=True)
        lib, _ = self._lib()
        request = mock.MagicMock(return_value="x")
        self.assertIsNone(self._call(lib, request, own=True))
        request.assert_not_called()

    def test_xfixes_mode_without_owner_skips(self):
        self._xfixes_mode(changed=True)
        lib, _ = self._lib()
        lib.XGetSelectionOwner.return_value = 0
        request = mock.MagicMock(return_value="x")
        self.assertIsNone(self._call(lib, request))
        request.assert_not_called()

    def test_self_owned_in_fallback_mode_is_not_marked_failed(self):
        lib = self._fallback_lib([5, 5])
        request = mock.MagicMock(return_value=None)
        own = mock.MagicMock(return_value="Cube")
        self.assertEqual(self._call(lib, request, own=True, own_clipboard=own), "Cube")
        self.assertEqual(self._call(lib, request, own=True, own_clipboard=own), "Cube")
        self.assertIsNone(clipboard_x11._failed_owner)
        request.assert_not_called()


class TestOwnedByThisProcess(ClipboardX11TestBase):
    def _lib(self, pid, fmt=32, nitems=1, status=0):
        lib = mock.MagicMock()
        self._data = (ctypes.c_ulong * 1)(pid)

        def get_property(*args):
            args[8]._obj.value = fmt
            args[9]._obj.value = nitems
            args[11]._obj.contents = ctypes.cast(
                self._data, ctypes.POINTER(ctypes.c_ubyte)
            ).contents
            return status

        lib.XGetWindowProperty.side_effect = get_property
        return lib

    def test_own_pid(self):
        lib = self._lib(clipboard_x11.os.getpid())
        self.assertTrue(clipboard_x11._owned_by_this_process(lib, 7))
        lib.XFree.assert_called_once()

    def test_other_pid(self):
        lib = self._lib(clipboard_x11.os.getpid() + 1)
        self.assertFalse(clipboard_x11._owned_by_this_process(lib, 7))

    def test_wrong_format(self):
        lib = self._lib(clipboard_x11.os.getpid(), fmt=8)
        self.assertFalse(clipboard_x11._owned_by_this_process(lib, 7))

    def test_no_property(self):
        lib = mock.MagicMock()
        lib.XGetWindowProperty.return_value = 0  # data pointer stays NULL
        self.assertFalse(clipboard_x11._owned_by_this_process(lib, 7))


class TestWatchClipboardChanges(ClipboardX11TestBase):
    def test_without_xfixes_returns_none(self):
        self.assertIsNone(clipboard_x11._watch_clipboard_changes(1, 2, 3))

    def test_subscribes_and_returns_event_type(self):
        xfixes = mock.MagicMock()

        def query_extension(_display, event_base, _error_base):
            event_base._obj.value = 80
            return 1

        xfixes.XFixesQueryExtension.side_effect = query_extension
        xfixes.XFixesQueryVersion.return_value = 1
        clipboard_x11._xfixes = xfixes
        self.assertEqual(
            clipboard_x11._watch_clipboard_changes(1, 2, 3),
            80 + clipboard_x11._XFIXES_SELECTION_NOTIFY,
        )
        xfixes.XFixesSelectSelectionInput.assert_called_once_with(
            1, 2, 3, clipboard_x11._XFIXES_SELECTION_MASK
        )

    def test_extension_missing_on_server_returns_none(self):
        xfixes = mock.MagicMock()
        xfixes.XFixesQueryExtension.return_value = 0
        clipboard_x11._xfixes = xfixes
        self.assertIsNone(clipboard_x11._watch_clipboard_changes(1, 2, 3))
        xfixes.XFixesSelectSelectionInput.assert_not_called()


if __name__ == "__main__":
    unittest.main()
