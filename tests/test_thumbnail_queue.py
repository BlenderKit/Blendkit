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
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import bpy


# ``test.py`` imports this as ``<addon>.tests.<name>``; strip ``.tests`` so the
# relative import below resolves against the add-on package.
if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]
from . import thumbnail_queue, ui_panels, utils


class _FakeProc:
    """Stand-in for the background Blender subprocess."""

    def __init__(self):
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 1


class TestThumbnailQueueHelpers(unittest.TestCase):
    def test_file_stem_contains_slug_and_uid(self):
        self.assertEqual(
            thumbnail_queue.candidate_file_stem("chair", "abcd1234"),
            "chair_thumb_abcd1234",
        )

    def test_new_uid_is_unique(self):
        uids = {thumbnail_queue.new_uid() for _ in range(50)}
        self.assertEqual(len(uids), 50)

    def test_label_uses_readable_names(self):
        label = thumbnail_queue.candidate_label("ANGLE_1", "GROUND", 0.7)
        self.assertIn("Angle 1", label)
        self.assertIn("ground", label)
        self.assertIn("0.7", label)


class TestThumbnailQueue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.ob = bpy.data.objects.new("bk_thumbnail_queue_test", None)
        bpy.context.scene.collection.objects.link(self.ob)
        bpy.context.view_layer.objects.active = self.ob
        self.procs = []
        starter = patch.object(
            thumbnail_queue.autothumb,
            "start_model_thumbnailer",
            side_effect=self._fake_start,
        )
        starter.start()
        self.addCleanup(starter.stop)
        self.addCleanup(self._cleanup_queue)

    def _fake_start(self, json_args=None, props=None, **_kwargs):
        proc = _FakeProc()
        self.procs.append(proc)
        return proc

    def _cleanup_queue(self):
        if bpy.app.timers.is_registered(thumbnail_queue._tick):
            bpy.app.timers.unregister(thumbnail_queue._tick)
        thumbnail_queue._pending.clear()
        thumbnail_queue._running = None
        bpy.data.objects.remove(self.ob)

    def _enqueue(self, angle="ANGLE_1", wire=False):
        uid = thumbnail_queue.new_uid()
        kind = "WIREFRAME" if wire else "REGULAR"
        stem = thumbnail_queue.candidate_file_stem("chair", uid, kind)
        jpg = os.path.join(self.tmp, f"{stem}.jpg")
        args = {
            "thumbnail_angle": angle,
            "thumbnail_snap_to": "GROUND",
            "thumbnail_background_lightness": 0.5,
            "thumbnail_samples": 10,
            "thumbnail_resolution": "512",
            "thumbnail_path": jpg[:-4],
        }
        if wire:
            args["thumbnail_render_type"] = "WIREFRAME"
            args["thumbnail_upload_type"] = "wire_thumbnail"
        candidate = thumbnail_queue.enqueue(self.ob, uid, jpg, args)
        return uid, jpg, candidate

    def _finish_running(self, write_file=True, returncode=0):
        job = thumbnail_queue._running
        self.assertIsNotNone(job)
        if write_file:
            jpg = job["args"]["thumbnail_path"] + ".jpg"
            with open(jpg, "wb") as f:
                f.write(b"jpg")
        job["proc"].returncode = returncode
        thumbnail_queue._tick()

    def _candidate(self, uid):
        return thumbnail_queue.find_candidate(self.ob.blenderkit, uid)

    def test_enqueue_adds_candidate_and_job(self):
        uid, _, candidate = self._enqueue()
        self.assertEqual(candidate.state, "QUEUED")
        self.assertEqual(candidate.thumbnail_angle, "ANGLE_1")
        self.assertTrue(thumbnail_queue.is_job_active(uid))
        self.assertEqual(thumbnail_queue.queue_counts(self.ob), (0, 1))

    def test_renders_one_job_at_a_time(self):
        first, _, _ = self._enqueue("ANGLE_1")
        second, _, _ = self._enqueue("TOP")
        thumbnail_queue._tick()
        self.assertEqual(len(self.procs), 1)
        self.assertEqual(self._candidate(first).state, "RENDERING")
        self.assertEqual(self._candidate(second).state, "QUEUED")
        self.assertEqual(thumbnail_queue.queue_counts(self.ob), (1, 1))

        self._finish_running()
        self.assertEqual(self._candidate(first).state, "DONE")
        self.assertEqual(self._candidate(second).state, "RENDERING")
        self.assertEqual(len(self.procs), 2)

    def test_first_result_becomes_thumbnail_and_later_ones_do_not(self):
        first, first_jpg, _ = self._enqueue()
        second, _, _ = self._enqueue()
        thumbnail_queue._tick()
        self._finish_running()
        self.assertEqual(self.ob.blenderkit.thumbnail, first_jpg)
        self._finish_running()
        self.assertEqual(self._candidate(second).state, "DONE")
        self.assertEqual(self.ob.blenderkit.thumbnail, first_jpg)

    def test_failed_render_is_marked_failed(self):
        uid, _, _ = self._enqueue()
        thumbnail_queue._tick()
        self._finish_running(write_file=False, returncode=1)
        self.assertEqual(self._candidate(uid).state, "FAILED")
        self.assertEqual(self.ob.blenderkit.thumbnail, "")

    def test_queue_stops_timer_when_idle(self):
        self._enqueue()
        thumbnail_queue._tick()
        job = thumbnail_queue._running
        job["proc"].returncode = 0
        self.assertIsNone(thumbnail_queue._tick())

    def test_cancel_removes_waiting_and_stops_running(self):
        running, _, _ = self._enqueue()
        waiting, _, _ = self._enqueue()
        thumbnail_queue._tick()
        cancelled = thumbnail_queue.cancel_asset_jobs(self.ob)
        self.assertEqual(cancelled, 2)
        self.assertIsNone(self._candidate(waiting))
        self.assertTrue(self.procs[0].terminated)
        thumbnail_queue._tick()
        self.assertEqual(self._candidate(running).state, "FAILED")

    def test_orphaned_candidate_shows_interrupted(self):
        uid, _, candidate = self._enqueue()
        thumbnail_queue._pending.clear()
        self.assertFalse(thumbnail_queue.is_job_active(uid))
        self.assertEqual(thumbnail_queue.display_state(candidate), "INTERRUPTED")

    def test_use_operator_sets_thumbnail(self):
        self._enqueue()
        second, second_jpg, _ = self._enqueue()
        thumbnail_queue._tick()
        self._finish_running()
        self._finish_running()
        result = bpy.ops.object.blenderkit_use_thumbnail_candidate(uid=second)
        self.assertEqual(result, {"FINISHED"})
        self.assertEqual(self.ob.blenderkit.thumbnail, second_jpg)

    def test_remove_operator_deletes_file_and_falls_back(self):
        first, first_jpg, _ = self._enqueue()
        second, second_jpg, _ = self._enqueue()
        thumbnail_queue._tick()
        self._finish_running()
        self._finish_running()
        self.assertEqual(self.ob.blenderkit.thumbnail, first_jpg)

        bpy.ops.object.blenderkit_remove_thumbnail_candidate(uid=first)
        self.assertIsNone(self._candidate(first))
        self.assertFalse(os.path.isfile(first_jpg))
        self.assertEqual(self.ob.blenderkit.thumbnail, second_jpg)

    def _finished_candidate_pointing_at(self, path_for_uid):
        uid, _, _ = self._enqueue()
        thumbnail_queue._tick()
        self._finish_running()
        path = path_for_uid(uid)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        for file_path in (path, os.path.splitext(path)[0] + ".blend"):
            with open(file_path, "wb") as f:
                f.write(b"keep")
            self.addCleanup(os.remove, file_path)
        self._candidate(uid).filepath = path
        return uid, path

    def test_remove_operator_keeps_file_with_foreign_name(self):
        uid, path = self._finished_candidate_pointing_at(
            lambda _uid: os.path.join(self.tmp, "notes.png")
        )
        bpy.ops.object.blenderkit_remove_thumbnail_candidate(uid=uid)
        self.assertIsNone(self._candidate(uid))
        self.assertTrue(os.path.isfile(path))
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "notes.blend")))

    def test_remove_operator_keeps_file_outside_render_folder(self):
        uid, path = self._finished_candidate_pointing_at(
            lambda uid: os.path.join(
                self.tmp,
                "other",
                thumbnail_queue.candidate_file_stem("chair", uid) + ".jpg",
            )
        )
        bpy.ops.object.blenderkit_remove_thumbnail_candidate(uid=uid)
        self.assertIsNone(self._candidate(uid))
        self.assertTrue(os.path.isfile(path))
        self.assertTrue(os.path.isfile(os.path.splitext(path)[0] + ".blend"))

    def test_candidate_files_only_lists_thumbnailer_files(self):
        def files(filepath, uid="abcd1234", kind="REGULAR"):
            candidate = SimpleNamespace(filepath=filepath, uid=uid, kind=kind)
            return thumbnail_queue.candidate_files(candidate)

        own = os.path.join(self.tmp, "chair_thumb_abcd1234.jpg")
        self.assertEqual(files(own), [own, own[:-4] + ".blend"])
        wire = os.path.join(self.tmp, "chair_wire_abcd1234.png")
        self.assertEqual(files(wire, kind="WIREFRAME"), [wire, wire[:-4] + ".blend"])
        self.assertEqual(files("/opt/homebrew/bin/brew"), [])
        self.assertEqual(files(os.path.join(self.tmp, "chair_thumb_abcd1234")), [])
        self.assertEqual(files(os.path.join(self.tmp, "chair_thumb_other.jpg")), [])
        self.assertEqual(files(own, uid=""), [])
        self.assertEqual(files(""), [])

    def _three_finished(self):
        uids = [self._enqueue()[0] for _ in range(3)]
        thumbnail_queue._tick()
        for _ in uids:
            self._finish_running()
        return uids

    def test_neighbours_follow_panel_order_newest_first(self):
        oldest, middle, newest = self._three_finished()
        props = self.ob.blenderkit
        self.assertEqual(thumbnail_queue.neighbour_uids(props, newest), ("", middle))
        self.assertEqual(
            thumbnail_queue.neighbour_uids(props, middle), (newest, oldest)
        )
        self.assertEqual(thumbnail_queue.neighbour_uids(props, oldest), (middle, ""))
        self.assertEqual(thumbnail_queue.neighbour_uids(props, "missing"), ("", ""))

    def test_preview_popup_draws_large_image_and_browse_buttons(self):
        _, middle, _ = self._three_finished()
        op_cls = thumbnail_queue.BLENDERKIT_OT_preview_thumbnail_candidate
        fake = SimpleNamespace(
            layout=MagicMock(), uid=middle, bl_idname=op_cls.bl_idname
        )
        with patch.object(thumbnail_queue, "get_preview_icon", return_value=7):
            op_cls.draw(fake, bpy.context)
        fake.layout.template_icon.assert_called_once_with(
            icon_value=7, scale=thumbnail_queue.PREVIEW_POPUP_SCALE
        )
        operators = [
            c.args[0]
            for c in fake.layout.mock_calls
            if c[0].endswith("operator") and c.args
        ]
        self.assertEqual(operators.count(op_cls.bl_idname), 2)
        self.assertIn("object.blenderkit_use_thumbnail_candidate", operators)

    def test_preview_popup_handles_missing_candidate(self):
        op_cls = thumbnail_queue.BLENDERKIT_OT_preview_thumbnail_candidate
        fake = SimpleNamespace(
            layout=MagicMock(), uid="missing", bl_idname=op_cls.bl_idname
        )
        op_cls.draw(fake, bpy.context)
        fake.layout.template_icon.assert_not_called()

    def test_wireframe_render_fills_wire_slot_only(self):
        _, regular_jpg, _ = self._enqueue()
        wire_uid, wire_jpg, wire = self._enqueue(wire=True)
        self.assertEqual(wire.kind, "WIREFRAME")
        self.assertTrue(wire.name.startswith("Wire"))
        thumbnail_queue._tick()
        self._finish_running()
        self.assertEqual(thumbnail_queue.running_kind(self.ob), "WIREFRAME")
        self._finish_running()
        props = self.ob.blenderkit
        self.assertEqual(props.thumbnail, regular_jpg)
        self.assertEqual(props.wire_thumbnail, wire_jpg)
        self.assertTrue(thumbnail_queue.is_active_thumbnail(props, wire))
        self.assertIsNone(thumbnail_queue.running_kind(self.ob))

    def test_use_wireframe_candidate_sets_wire_thumbnail(self):
        self._enqueue(wire=True)
        second, second_jpg, _ = self._enqueue(wire=True)
        thumbnail_queue._tick()
        self._finish_running()
        self._finish_running()
        bpy.ops.object.blenderkit_use_thumbnail_candidate(uid=second)
        self.assertEqual(self.ob.blenderkit.wire_thumbnail, second_jpg)
        self.assertEqual(self.ob.blenderkit.thumbnail, "")

    def test_removing_wire_falls_back_to_other_wire(self):
        first, first_jpg, _ = self._enqueue(wire=True)
        _, regular_jpg, _ = self._enqueue()
        _, second_jpg, _ = self._enqueue(wire=True)
        thumbnail_queue._tick()
        for _ in range(3):
            self._finish_running()
        bpy.ops.object.blenderkit_remove_thumbnail_candidate(uid=first)
        self.assertEqual(self.ob.blenderkit.wire_thumbnail, second_jpg)
        self.assertEqual(self.ob.blenderkit.thumbnail, regular_jpg)

    def test_open_full_size_loads_render_into_window(self):
        uid = self._three_finished()[0]
        with patch.object(
            thumbnail_queue, "open_image_window", return_value=True
        ) as opener:
            result = bpy.ops.object.blenderkit_open_thumbnail_candidate(uid=uid)
        self.assertEqual(result, {"FINISHED"})
        image = opener.call_args.args[1]
        self.assertEqual(
            os.path.normpath(bpy.path.abspath(image.filepath)),
            os.path.normpath(self._candidate(uid).filepath),
        )
        bpy.data.images.remove(image)

    def test_open_full_size_refuses_missing_file(self):
        uid, _, _ = self._enqueue()
        with patch.object(thumbnail_queue, "open_image_window") as opener:
            result = bpy.ops.object.blenderkit_open_thumbnail_candidate(uid=uid)
        self.assertEqual(result, {"CANCELLED"})
        opener.assert_not_called()

    def test_preview_popup_offers_open_full_size(self):
        _, middle, _ = self._three_finished()
        op_cls = thumbnail_queue.BLENDERKIT_OT_preview_thumbnail_candidate
        fake = SimpleNamespace(
            layout=MagicMock(), uid=middle, bl_idname=op_cls.bl_idname
        )
        with patch.object(thumbnail_queue, "get_preview_icon", return_value=7):
            op_cls.draw(fake, bpy.context)
        fake.layout.operator.assert_called_once_with(
            "object.blenderkit_open_thumbnail_candidate",
            text="Open full size",
            icon="WINDOW",
        )
        self.assertEqual(fake.layout.operator.return_value.uid, middle)


class TestRenderQueueSettings(unittest.TestCase):
    """The queue of render settings built in the thumbnail generator dialog."""

    def setUp(self):
        self.settings = thumbnail_queue.autothumb.get_thumbnail_settings()
        self.saved = utils.thumbnail_settings_to_dict(self.settings)
        self.settings.render_queue.clear()
        self.addCleanup(
            utils.apply_thumbnail_settings_from_dict, self.settings, self.saved
        )

    def test_add_current_settings(self):
        self.settings.thumbnail_angle = "TOP"
        self.settings.thumbnail_samples = 42
        bpy.ops.object.blenderkit_thumbnail_queue_add()
        self.assertEqual(len(self.settings.render_queue), 1)
        entry = self.settings.render_queue[0]
        self.assertEqual(entry.thumbnail_angle, "TOP")
        self.assertEqual(entry.thumbnail_samples, 42)

    def test_add_all_angles(self):
        bpy.ops.object.blenderkit_thumbnail_queue_add(all_angles=True)
        angles = [e.thumbnail_angle for e in self.settings.render_queue]
        self.assertEqual(
            angles, [key for key, _, _ in thumbnail_queue.autothumb.thumbnail_angles]
        )

    def test_remove_and_clear(self):
        bpy.ops.object.blenderkit_thumbnail_queue_add(all_angles=True)
        bpy.ops.object.blenderkit_thumbnail_queue_remove(index=0)
        self.assertEqual(self.settings.render_queue[0].thumbnail_angle, "ANGLE_2")
        result = bpy.ops.object.blenderkit_thumbnail_queue_remove(index=99)
        self.assertEqual(result, {"CANCELLED"})
        bpy.ops.object.blenderkit_thumbnail_queue_clear()
        self.assertEqual(len(self.settings.render_queue), 0)

    def test_queue_survives_saving_and_loading_preferences(self):
        self.settings.thumbnail_background_lightness = 0.25
        bpy.ops.object.blenderkit_thumbnail_queue_add(all_angles=True)
        data = utils.thumbnail_settings_to_dict(self.settings)
        self.assertEqual(len(data["render_queue"]), 5)

        self.settings.render_queue.clear()
        utils.apply_thumbnail_settings_from_dict(self.settings, data)
        self.assertEqual(len(self.settings.render_queue), 5)
        self.assertEqual(self.settings.render_queue[4].thumbnail_angle, "TOP")
        self.assertAlmostEqual(
            self.settings.render_queue[0].thumbnail_background_lightness, 0.25
        )

    def test_wireframe_entries_are_labelled_and_saved(self):
        bpy.ops.object.blenderkit_thumbnail_queue_add(thumbnail_type="WIREFRAME")
        entry = self.settings.render_queue[0]
        self.assertEqual(entry.thumbnail_type, "WIREFRAME")
        self.assertTrue(thumbnail_queue.queue_entry_label(entry).startswith("Wire"))
        data = utils.thumbnail_settings_to_dict(self.settings)
        self.assertEqual(data["render_queue"][0]["thumbnail_type"], "WIREFRAME")

    def test_job_settings_for_wireframe(self):
        bpy.ops.object.blenderkit_thumbnail_queue_add(thumbnail_type="WIREFRAME")
        args = thumbnail_queue.job_settings(
            self.settings.render_queue[0], use_selected_engine=True
        )
        self.assertEqual(args["thumbnail_render_type"], "WIREFRAME")
        self.assertEqual(args["thumbnail_upload_type"], "wire_thumbnail")
        self.assertEqual(args["thumbnail_render_engine"], "CYCLES")
        self.assertEqual(thumbnail_queue.args_kind(args), "WIREFRAME")
        self.assertIn(
            "_wire_", thumbnail_queue.candidate_file_stem("nut", "abc", "WIREFRAME")
        )

    def test_job_settings_forces_cycles_without_elevated_features(self):
        bpy.ops.object.blenderkit_thumbnail_queue_add()
        entry = self.settings.render_queue[0]
        args = thumbnail_queue.job_settings(entry, use_selected_engine=False)
        self.assertEqual(args["thumbnail_render_engine"], "CYCLES")
        self.assertEqual(args["thumbnail_angle"], entry.thumbnail_angle)
        self.assertEqual(len(args["thumbnail_material_color"]), 3)

    def test_render_starts_one_job_per_queue_entry(self):
        ob = bpy.data.objects.new("bk_thumbnail_dialog_test", None)
        bpy.context.scene.collection.objects.link(ob)
        bpy.context.view_layer.objects.active = ob
        self.addCleanup(bpy.data.objects.remove, ob)
        self.addCleanup(thumbnail_queue._pending.clear)

        self.settings.thumbnail_angle = "FRONT"
        bpy.ops.object.blenderkit_thumbnail_queue_add()
        self.settings.thumbnail_angle = "SIDE"
        bpy.ops.object.blenderkit_thumbnail_queue_add()
        with patch.object(bpy.app.timers, "register"):
            result = bpy.ops.object.blenderkit_generate_thumbnail(
                thumbnail_type="REGULAR"
            )
        self.assertEqual(result, {"FINISHED"})
        angles = [c.thumbnail_angle for c in ob.blenderkit.thumbnail_candidates]
        self.assertEqual(angles, ["FRONT", "SIDE"])
        self.assertEqual(thumbnail_queue.queue_counts(ob), (0, 2))

    def test_dialog_lists_queue_entries_with_remove_buttons(self):
        bpy.ops.object.blenderkit_thumbnail_queue_add(all_angles=True)
        layout = MagicMock()
        ob = SimpleNamespace(name="bk_thumbnail_draw_test")
        thumbnail_queue.autothumb.GenerateThumbnailOperator.draw_render_queue(
            None, layout, self.settings, ob
        )
        box = layout.box.return_value
        labels = [c.kwargs.get("text", "") for c in box.mock_calls if "label" in c[0]]
        self.assertTrue(any(t.startswith("5. ") for t in labels))
        remove_calls = [
            c
            for c in box.mock_calls
            if c[0].endswith("operator")
            and c.args
            and c.args[0] == "object.blenderkit_thumbnail_queue_remove"
        ]
        self.assertEqual(len(remove_calls), 5)

    def _render_mixed_queue(self, experimental):
        ob = bpy.data.objects.new("bk_thumbnail_mixed_test", None)
        bpy.context.scene.collection.objects.link(ob)
        bpy.context.view_layer.objects.active = ob
        self.addCleanup(bpy.data.objects.remove, ob)
        self.addCleanup(thumbnail_queue._pending.clear)
        bpy.ops.object.blenderkit_thumbnail_queue_add()
        bpy.ops.object.blenderkit_thumbnail_queue_add(thumbnail_type="WIREFRAME")
        with patch.object(bpy.app.timers, "register"):
            with patch.object(utils, "experimental_enabled", return_value=experimental):
                bpy.ops.object.blenderkit_generate_thumbnail()
        return [c.kind for c in ob.blenderkit.thumbnail_candidates]

    def test_render_mixes_regular_and_wireframe_entries(self):
        self.assertEqual(
            self._render_mixed_queue(experimental=True), ["REGULAR", "WIREFRAME"]
        )

    def test_render_skips_wireframe_without_experimental_features(self):
        self.assertEqual(self._render_mixed_queue(experimental=False), ["REGULAR"])


class TestThumbnailsSection(unittest.TestCase):
    """The single Thumbnails box of the model upload panel."""

    def _props(self, **overrides):
        values = {
            "thumbnail": "",
            "wire_thumbnail": "",
            "thumbnail_generating_state": "Please add thumbnail (jpg or png)",
            "wire_thumbnail_generating_state": "Please add wireframe thumbnail",
            "thumbnail_candidates": [],
            "show_thumbnail_candidates": True,
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def _draw(self, props, experimental):
        layout = MagicMock()
        ob = SimpleNamespace(name="bk_thumbnail_section_test")
        with patch.object(utils, "experimental_enabled", return_value=experimental):
            ui_panels.draw_thumbnails_section(layout, ob, props)
        return layout.box.return_value

    @staticmethod
    def _labels(box):
        return [
            c.kwargs.get("text", "") for c in box.mock_calls if c[0].endswith("label")
        ]

    def test_one_box_with_header(self):
        box = self._draw(self._props(), experimental=False)
        self.assertIn("Thumbnails", self._labels(box))

    def test_wireframe_slot_only_with_experimental_features(self):
        labels = self._labels(self._draw(self._props(), experimental=True))
        self.assertIn("Wireframe (optional)", labels)
        labels = self._labels(self._draw(self._props(), experimental=False))
        self.assertNotIn("Wireframe (optional)", labels)

    def test_default_prompts_are_hidden_but_errors_are_shown(self):
        with patch.object(utils, "label_multiline") as multiline:
            self._draw(self._props(), experimental=True)
            multiline.assert_not_called()
            self._draw(
                self._props(thumbnail_generating_state="Render failed"),
                experimental=True,
            )
            multiline.assert_called_once()
            self.assertEqual(multiline.call_args.kwargs["text"], "Render failed")

    def test_section_header_returns_right_aligned_row(self):
        layout = MagicMock()
        buttons = ui_panels.draw_section_header(layout, "Title", "IMAGE_DATA")
        layout.row.return_value.label.assert_called_once_with(
            text="Title", icon="IMAGE_DATA"
        )
        self.assertEqual(buttons.alignment, "RIGHT")

    def test_generator_dialog_draws_settings_and_queue_sections(self):
        ob = bpy.data.objects.new("bk_thumbnail_dialog_draw_test", None)
        bpy.context.scene.collection.objects.link(ob)
        bpy.context.view_layer.objects.active = ob
        self.addCleanup(bpy.data.objects.remove, ob)
        op_cls = thumbnail_queue.autothumb.GenerateThumbnailOperator
        fake = SimpleNamespace(layout=MagicMock(), thumbnail_type="WIREFRAME")
        fake.draw_render_queue = lambda *args: op_cls.draw_render_queue(fake, *args)
        with patch.object(utils, "experimental_enabled", return_value=True):
            op_cls.draw(fake, bpy.context)
        labels = self._labels(fake.layout.box.return_value)
        self.assertIn("Render settings", labels)
        self.assertIn("Render queue (0)", labels)
        props = [
            c.args[1]
            for c in fake.layout.box.return_value.mock_calls
            if c[0].endswith("prop") and len(c.args) > 1
        ]
        self.assertIn("thumbnail_type", props)
        self.assertIn("thumbnail_background_lightness", props)


class TestMaterialThumbnailQueue(unittest.TestCase):
    """The render queue and picker for material uploads."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.settings = thumbnail_queue.autothumb.get_thumbnail_settings()
        self.saved = utils.thumbnail_settings_to_dict(self.settings)
        self.settings.material_render_queue.clear()
        self.addCleanup(
            utils.apply_thumbnail_settings_from_dict, self.settings, self.saved
        )
        self.mat = bpy.data.materials.new("bk_material_queue_test")
        mesh = bpy.data.meshes.new("bk_material_queue_test")
        mesh.materials.append(self.mat)
        self.ob = bpy.data.objects.new("bk_material_queue_test", mesh)
        bpy.context.scene.collection.objects.link(self.ob)
        bpy.context.view_layer.objects.active = self.ob
        self.addCleanup(self._cleanup)
        self.started = []
        for name in ("start_model_thumbnailer", "start_material_thumbnailer"):
            starter = patch.object(
                thumbnail_queue.autothumb,
                name,
                side_effect=lambda name=name, **kwargs: self._fake_start(
                    name, **kwargs
                ),
            )
            starter.start()
            self.addCleanup(starter.stop)

    def _fake_start(self, name, json_args=None, props=None, **_kwargs):
        proc = _FakeProc()
        self.started.append((name, json_args, proc))
        return proc

    def _cleanup(self):
        if bpy.app.timers.is_registered(thumbnail_queue._tick):
            bpy.app.timers.unregister(thumbnail_queue._tick)
        thumbnail_queue._pending.clear()
        thumbnail_queue._running = None
        mesh = self.ob.data
        bpy.data.objects.remove(self.ob)
        bpy.data.meshes.remove(mesh)
        bpy.data.materials.remove(self.mat)

    def _enqueue(self):
        uid = thumbnail_queue.new_uid()
        png = os.path.join(self.tmp, f"mat_{uid}.png")
        args = {"thumbnail_path": png[:-4], "thumbnail_type": "BALL"}
        thumbnail_queue.enqueue(
            self.mat, uid, png, args, thumbnailer="MATERIAL", label="Ball · 1 m"
        )
        return uid, png

    def test_material_and_object_of_same_name_have_separate_queues(self):
        self.mat.name = self.ob.name
        self.assertNotEqual(
            thumbnail_queue.owner_key(self.mat), thumbnail_queue.owner_key(self.ob)
        )
        self._enqueue()
        self.assertEqual(thumbnail_queue.queue_counts(self.mat), (0, 1))
        self.assertEqual(thumbnail_queue.queue_counts(self.ob), (0, 0))

    def test_material_job_uses_material_thumbnailer_and_fills_slot(self):
        uid, png = self._enqueue()
        thumbnail_queue._tick()
        self.assertEqual(self.started[0][0], "start_material_thumbnailer")
        with open(png, "wb") as f:
            f.write(b"png")
        thumbnail_queue._running["proc"].returncode = 0
        thumbnail_queue._tick()
        candidate = thumbnail_queue.find_candidate(self.mat.blenderkit, uid)
        self.assertEqual(candidate.state, "DONE")
        self.assertEqual(candidate.name, "Ball · 1 m")
        self.assertEqual(self.mat.blenderkit.thumbnail, png)

    def test_cancel_material_jobs(self):
        self._enqueue()
        self._enqueue()
        self.assertEqual(thumbnail_queue.cancel_asset_jobs(self.mat), 2)
        self.assertEqual(len(self.mat.blenderkit.thumbnail_candidates), 0)

    def test_add_remove_clear_material_entries(self):
        self.settings.thumbnail_generator_type = "CLOTH"
        bpy.ops.object.blenderkit_thumbnail_queue_add(queue="MATERIAL")
        queue = self.settings.material_render_queue
        self.assertEqual(queue[0].thumbnail_generator_type, "CLOTH")
        bpy.ops.object.blenderkit_thumbnail_queue_add(queue="MATERIAL", all_styles=True)
        styles = [key for key, _, _ in thumbnail_queue.MATERIAL_STYLES]
        self.assertEqual(len(queue), 1 + len(styles))
        bpy.ops.object.blenderkit_thumbnail_queue_remove(queue="MATERIAL", index=0)
        self.assertEqual(queue[0].thumbnail_generator_type, styles[0])
        self.assertEqual(len(self.settings.render_queue), len(self.saved_model()))
        bpy.ops.object.blenderkit_thumbnail_queue_clear(queue="MATERIAL")
        self.assertEqual(len(queue), 0)

    def saved_model(self):
        return self.saved.get("render_queue", [])

    def test_material_queue_survives_saving_and_loading_preferences(self):
        self.settings.thumbnail_scale = 2.5
        bpy.ops.object.blenderkit_thumbnail_queue_add(queue="MATERIAL", all_styles=True)
        data = utils.thumbnail_settings_to_dict(self.settings)
        self.assertEqual(
            len(data["material_render_queue"]), len(thumbnail_queue.MATERIAL_STYLES)
        )
        self.settings.material_render_queue.clear()
        utils.apply_thumbnail_settings_from_dict(self.settings, data)
        queue = self.settings.material_render_queue
        self.assertEqual(len(queue), len(thumbnail_queue.MATERIAL_STYLES))
        self.assertAlmostEqual(queue[0].thumbnail_scale, 2.5)

    def test_material_job_settings_and_label(self):
        self.settings.thumbnail_generator_type = "FLUID"
        self.settings.thumbnail_background = True
        self.settings.thumbnail_background_lightness = 0.3
        args = thumbnail_queue.material_job_settings(
            self.settings, use_selected_engine=False
        )
        self.assertEqual(args["thumbnail_type"], "FLUID")
        self.assertEqual(args["thumbnail_render_engine"], "CYCLES")
        label = thumbnail_queue.material_label(self.settings)
        self.assertTrue(label.startswith("Fluid"))
        self.assertIn("bg 0.3", label)

    def test_render_starts_one_material_job_per_queue_entry(self):
        self.settings.thumbnail_generator_type = "BALL"
        bpy.ops.object.blenderkit_thumbnail_queue_add(queue="MATERIAL")
        self.settings.thumbnail_generator_type = "CLOTH"
        bpy.ops.object.blenderkit_thumbnail_queue_add(queue="MATERIAL")
        with patch.object(bpy.app.timers, "register"):
            result = bpy.ops.object.blenderkit_generate_material_thumbnail()
        self.assertEqual(result, {"FINISHED"})
        candidates = self.mat.blenderkit.thumbnail_candidates
        self.assertEqual([c.name[:4] for c in candidates], ["Ball", "Clot"])
        self.assertTrue(all(c.filepath.endswith(".png") for c in candidates))
        jobs = list(thumbnail_queue._pending)
        self.assertEqual([j["thumbnailer"] for j in jobs], ["MATERIAL"] * 2)
        self.assertEqual([j["args"]["thumbnail_type"] for j in jobs], ["BALL", "CLOTH"])

    def test_material_dialog_draws_settings_and_queue_sections(self):
        op_cls = thumbnail_queue.autothumb.GenerateMaterialThumbnailOperator
        fake = SimpleNamespace(layout=MagicMock())
        fake.draw_render_queue = lambda *args: op_cls.draw_render_queue(fake, *args)
        bpy.ops.object.blenderkit_thumbnail_queue_add(queue="MATERIAL")
        with patch.object(utils, "get_active_asset", return_value=self.mat):
            op_cls.draw(fake, bpy.context)
        box = fake.layout.box.return_value
        labels = [c.kwargs.get("text", "") for c in box.mock_calls if "label" in c[0]]
        self.assertIn("Render settings", labels)
        self.assertIn("Render queue (1)", labels)
        self.assertTrue(any(t.startswith("1. ") for t in labels))

    def test_material_panel_section_has_no_wireframe_slot(self):
        layout = MagicMock()
        with patch.object(utils, "experimental_enabled", return_value=True):
            ui_panels.draw_thumbnails_section(layout, self.mat, self.mat.blenderkit)
        calls = layout.box.return_value.mock_calls
        labels = [c.kwargs.get("text", "") for c in calls if c[0].endswith("label")]
        self.assertNotIn("Wireframe (optional)", labels)
        operators = [c.args[0] for c in calls if c[0].endswith("operator") and c.args]
        self.assertNotIn("object.blenderkit_generate_thumbnail", operators)
        if bpy.app.version >= (4, 2, 0) and (
            bpy.context.scene.render.engine in ui_panels.ACCEPTABLE_ENGINES
        ):
            self.assertIn("object.blenderkit_generate_material_thumbnail", operators)


class TestThumbnailSlotPreview(unittest.TestCase):
    """What a thumbnail slot shows instead of, or as, its image."""

    def _hint(self, layout):
        row = layout.row.return_value
        return row.label.call_args.kwargs, row

    def test_empty_path_shows_greyed_hint(self):
        layout = MagicMock()
        ui_panels._draw_slot_preview(layout, "", ".upload_preview")
        kwargs, row = self._hint(layout)
        self.assertEqual(kwargs["text"], "No image yet")
        self.assertFalse(row.active)
        layout.template_icon.assert_not_called()

    def test_missing_file_shows_alert_without_loading(self):
        layout = MagicMock()
        with patch.object(ui_panels.autothumb, "get_texture_ui") as loader:
            ui_panels._draw_slot_preview(
                layout, os.path.join(tempfile.gettempdir(), "nope.png"), ".x"
            )
        loader.assert_not_called()
        kwargs, row = self._hint(layout)
        self.assertEqual(kwargs["text"], "File not found")
        self.assertTrue(row.alert)

    def test_loading_preview_schedules_redraw(self):
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
            path = f.name
        self.addCleanup(os.remove, path)
        layout = MagicMock()
        with patch.object(ui_panels.autothumb, "get_texture_ui", return_value=None):
            with patch.object(bpy.app.timers, "is_registered", return_value=False):
                with patch.object(bpy.app.timers, "register") as register:
                    ui_panels._draw_slot_preview(layout, path, ".x")
        kwargs, _ = self._hint(layout)
        self.assertEqual(kwargs["text"], "Loading preview...")
        register.assert_called_once()

    def test_loaded_image_is_drawn(self):
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
            path = f.name
        self.addCleanup(os.remove, path)
        layout = MagicMock()
        tex = MagicMock()
        tex.image.preview.icon_id = 11
        with patch.object(ui_panels.autothumb, "get_texture_ui", return_value=tex):
            ui_panels._draw_slot_preview(layout, path, ".x")
        layout.template_icon.assert_called_once_with(icon_value=11, scale=6.0)
