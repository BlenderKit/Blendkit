import itertools
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import bpy


if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]
from . import bg_blender, upload


NAMES = (
    "it's",
    "x'] if 0 else __import__('os').getcwd() #",
    "x'] if 0 else setattr(bpy,'bk_probe',1)#",
)


def finished_thread():
    thread = threading.Thread(target=lambda: None)
    thread.start()
    thread.join()
    return thread


class DatablockLookupTests(unittest.TestCase):
    def material(self, name):
        material = bpy.data.materials.new(name)
        self.addCleanup(bpy.data.materials.remove, material)
        return material

    def tearDown(self):
        if hasattr(bpy, "bk_probe"):
            del bpy.bk_probe

    def tcom(self, material, poll):
        return bg_blender.ThreadCom(
            "materials",
            material.name,
            "is_generating_thumbnail",
            "thumbnail_generating_state",
            "THUMBNAILER",
            SimpleNamespace(poll=poll),
            name=f"{material.name} thumbnailer",
        )

    def test_name_resolves_to_exactly_its_datablock(self):
        for name in NAMES:
            with self.subTest(name=name):
                material = self.material(name)

                found = bg_blender.get_datablock("materials", material.name)

                self.assertEqual(found, material)
                self.assertFalse(hasattr(bpy, "bk_probe"))

    def test_missing_datablock_is_none(self):
        material = bpy.data.materials.new(NAMES[1])
        name = material.name
        bpy.data.materials.remove(material)

        self.assertIsNone(bg_blender.get_datablock("materials", name))

    def test_finished_process_clears_computing_flag(self):
        for name in NAMES:
            with self.subTest(name=name):
                material = self.material(name)
                material.blenderkit.is_generating_thumbnail = True
                tcom = self.tcom(material, poll=lambda: 0)
                processes = [[finished_thread(), tcom]]

                with mock.patch.object(bg_blender, "bg_processes", processes):
                    bg_blender.bg_update()

                self.assertFalse(material.blenderkit.is_generating_thumbnail)
                self.assertEqual(processes, [])
                self.assertFalse(hasattr(bpy, "bk_probe"))

    def test_progress_text_reaches_state_property(self):
        material = self.material(NAMES[2])
        polls = itertools.chain([None], itertools.repeat(0))
        tcom = self.tcom(material, poll=lambda: next(polls))
        tcom.outtext = "rendering thumbnail"
        processes = [[finished_thread(), tcom]]

        with mock.patch.object(bg_blender, "bg_processes", processes):
            bg_blender.bg_update()
        processes[0][0].join()

        self.assertEqual(
            material.blenderkit.thumbnail_generating_state, "rendering thumbnail"
        )
        self.assertFalse(hasattr(bpy, "bk_probe"))

    def test_finished_process_of_deleted_datablock_is_skipped(self):
        material = bpy.data.materials.new(NAMES[1])
        tcom = self.tcom(material, poll=lambda: 0)
        bpy.data.materials.remove(material)
        processes = [[finished_thread(), tcom]]

        with mock.patch.object(bg_blender, "bg_processes", processes):
            bg_blender.bg_update()

        self.assertEqual(processes, [])


class UploadTargetTests(unittest.TestCase):
    def tearDown(self):
        if hasattr(bpy, "bk_probe"):
            del bpy.bk_probe

    def test_upload_target_is_the_named_datablock(self):
        for name in NAMES:
            with self.subTest(name=name):
                material = bpy.data.materials.new(name)
                self.addCleanup(bpy.data.materials.remove, material)
                export_data = {"eval_path": f"bpy.data.materials['{material.name}']"}

                target = upload.get_upload_target(export_data)

                self.assertEqual(target, material.blenderkit)
                self.assertFalse(hasattr(bpy, "bk_probe"))

    def test_missing_upload_target_is_none(self):
        export_data = {"eval_path": "bpy.data.materials['no such material']"}

        self.assertIsNone(upload.get_upload_target(export_data))

    def test_unknown_collection_is_none(self):
        export_data = {"eval_path": "bpy.data.filepath['x']"}

        self.assertIsNone(upload.get_upload_target(export_data))
