import json
import os
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import bpy


# ``test.py`` imports this as ``<addon>.tests.<name>``; strip ``.tests`` so
# ``__package__`` is the add-on's own module - needed by the relative import
# and any ``bpy...addons[__package__]`` lookups below. Scanning ``addons`` for
# "blenderkit" is unreliable when several blenderkit* add-ons are enabled.
if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]
from . import upload_bg


class TestBuildModelAssetCollection(unittest.TestCase):
    """Dry-run tests for upload_bg.build_model_asset_collection.

    These exercise the same logic executed during model/printable upload
    without saving any file or contacting the server.
    """

    def setUp(self):
        # Start with a clean slate each test
        bpy.ops.wm.read_homefile(use_empty=True)

    def _make_objects(self, names):
        """Create simple mesh objects and return them."""
        obs = []
        for name in names:
            mesh = bpy.data.meshes.new(name)
            ob = bpy.data.objects.new(name, mesh)
            bpy.context.scene.collection.objects.link(ob)
            obs.append(ob)
        return obs

    def _ud(self, name, **extra):
        """Helper to build a minimal upload_data dict."""
        data = {"name": name, "assetType": "model", "tags": [], "parameters": {}}
        data.update(extra)
        return data

    def test_collection_is_created(self):
        obs = self._make_objects(["Cube", "Sphere"])
        col = upload_bg.build_model_asset_collection(obs, self._ud("MyAsset"))
        self.assertIsNotNone(col)
        self.assertEqual(col.name, "MyAsset")

    def test_all_objects_are_in_collection(self):
        obs = self._make_objects(["A", "B", "C"])
        col = upload_bg.build_model_asset_collection(obs, self._ud("TestAsset"))
        for ob in obs:
            self.assertIn(ob, list(col.objects))

    def test_collection_is_linked_to_scene(self):
        obs = self._make_objects(["Root"])
        col = upload_bg.build_model_asset_collection(obs, self._ud("LinkedAsset"))
        self.assertIn(col, list(bpy.context.scene.collection.children))

    def test_collection_is_marked_as_asset(self):
        """The collection — not individual objects — must be the asset."""
        if bpy.app.version < (3, 0, 0):
            self.skipTest("asset_mark() not available before Blender 3.0")
        obs = self._make_objects(["Mesh"])
        col = upload_bg.build_model_asset_collection(obs, self._ud("MarkedAsset"))
        self.assertIsNotNone(
            col.asset_data,
            "Collection must be marked as asset so the asset browser imports the full hierarchy",
        )

    def test_objects_are_not_individually_marked(self):
        """Individual objects must NOT be marked as assets when the collection is."""
        if bpy.app.version < (3, 0, 0):
            self.skipTest("asset_mark() not available before Blender 3.0")
        obs = self._make_objects(["Obj1", "Obj2"])
        upload_bg.build_model_asset_collection(obs, self._ud("CollectionAsset"))
        for ob in obs:
            self.assertIsNone(
                ob.asset_data,
                f"Object '{ob.name}' must not be individually marked as asset",
            )

    def test_pre_existing_object_marks_are_cleared(self):
        """Source objects may arrive already marked — those marks must be dropped."""
        if bpy.app.version < (3, 0, 0):
            self.skipTest("asset_mark() not available before Blender 3.0")
        obs = self._make_objects(["Pre1", "Pre2"])
        for ob in obs:
            ob.asset_mark()
            self.assertIsNotNone(ob.asset_data)
        upload_bg.build_model_asset_collection(obs, self._ud("CleanedAsset"))
        for ob in obs:
            self.assertIsNone(
                ob.asset_data,
                f"Object '{ob.name}' must have its pre-existing asset mark cleared",
            )

    def test_metadata_written_from_upload_data(self):
        """Author/description/license/tags from upload_data land on the collection."""
        if bpy.app.version < (3, 0, 0):
            self.skipTest("asset_data not available before Blender 3.0")
        obs = self._make_objects(["Meta"])
        ud = self._ud(
            "MetaAsset",
            tags=["alpha", "beta"],
            author="Jane Doe",
            description="A small description.",
            license="CC-BY",
            copyright="(c) Jane",
            parameters={"condition": "new", "pbrType": "metallic_roughness"},
        )
        col = upload_bg.build_model_asset_collection(obs, ud)
        ad = col.asset_data
        self.assertEqual(ad.author, "Jane Doe")
        self.assertEqual(ad.description, "A small description.")
        if hasattr(ad, "license"):
            self.assertEqual(ad.license, "CC-BY")
        if hasattr(ad, "copyright"):
            self.assertEqual(ad.copyright, "(c) Jane")
        tag_names = {t.name for t in ad.tags}
        self.assertIn("alpha", tag_names)
        self.assertIn("beta", tag_names)
        self.assertIn("asset_type:model", tag_names)
        self.assertIn("condition:new", tag_names)
        self.assertIn("pbr_type:metallic_roughness", tag_names)
        self.assertIn("author_name:Jane Doe", tag_names)

    def test_single_object_model(self):
        obs = self._make_objects(["Solo"])
        col = upload_bg.build_model_asset_collection(obs, self._ud("SoloAsset"))
        self.assertEqual(len(list(col.objects)), 1)
        if bpy.app.version >= (3, 0, 0):
            self.assertIsNotNone(col.asset_data)

    def test_empty_object_list(self):
        col = upload_bg.build_model_asset_collection([], self._ud("EmptyAsset"))
        self.assertIsNotNone(col)
        self.assertEqual(len(list(col.objects)), 0)
        if bpy.app.version >= (3, 0, 0):
            self.assertIsNotNone(col.asset_data)


class TestGetDepsFilesAndDirs(unittest.TestCase):
    """Only files inside the folder of the uploaded .blend go into the asset zip.

    bpy is replaced by a stub so the paths stored in the datablocks are exact.
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.project = os.path.join(self.tmp, "project")
        self.outside = os.path.join(self.tmp, "outside")
        self._touch(os.path.join(self.project, "scene.blend"))
        self._touch(os.path.join(self.outside, "hosts"))
        self.data = SimpleNamespace(
            cache_files=[], volumes=[], movieclips=[], images=[], objects=[]
        )
        stub_bpy = SimpleNamespace(
            data=self.data, path=SimpleNamespace(abspath=self._abspath)
        )
        patcher = mock.patch.object(upload_bg, "bpy", stub_bpy)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _abspath(self, p):
        if p.startswith("//"):
            return os.path.join(self.project, p[2:])
        return p

    def _touch(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("x")
        return path

    def _image(self, filepath, source):
        img = SimpleNamespace(filepath=filepath, filepath_raw=filepath, source=source)
        self.data.images.append(img)
        return img

    def _deps(self):
        return upload_bg.get_deps_files_and_dirs(self.project)

    def test_sequence_in_project_packs_only_its_frames(self):
        seq = os.path.join(self.project, "seq")
        frames = {
            self._touch(os.path.join(seq, "frame_0001.png")),
            self._touch(os.path.join(seq, "frame_0002.png")),
        }
        self._touch(os.path.join(seq, "notes.txt"))
        self._touch(os.path.join(seq, "other_0001.png"))
        self._touch(os.path.join(seq, "frame_0001.jpg"))
        img = self._image("//seq/frame_0001.png", "SEQUENCE")
        deps_files, _ = self._deps()
        self.assertEqual(deps_files, frames)
        self.assertEqual(img.filepath, "//caches/seq/frame_0001.png")

    def test_sequence_with_text_after_the_frame_number_packs_all_frames(self):
        seq = os.path.join(self.project, "seq")
        frames = {
            self._touch(os.path.join(seq, "v2_0001_color.png")),
            self._touch(os.path.join(seq, "v2_0002_color.png")),
        }
        self._touch(os.path.join(seq, "v2_0001_normal.png"))
        self._touch(os.path.join(seq, "v3_0001_color.png"))
        self._image("//seq/v2_0001_color.png", "SEQUENCE")
        deps_files, _ = self._deps()
        self.assertEqual(deps_files, frames)

    def test_sequence_outside_project_packs_nothing(self):
        img = self._image(os.path.join(self.outside, "hosts"), "SEQUENCE")
        deps_files, deps_dirs = self._deps()
        self.assertEqual(deps_files, set())
        self.assertEqual(deps_dirs, set())
        self.assertEqual(img.filepath, os.path.join(self.outside, "hosts"))

    def test_movie_outside_project_is_skipped(self):
        self._touch(os.path.join(self.tmp, "secret.mp4"))
        self._image("//../secret.mp4", "MOVIE")
        self.data.movieclips.append(SimpleNamespace(filepath="//../secret.mp4"))
        self.data.cache_files.append(
            SimpleNamespace(filepath=os.path.join(self.outside, "hosts"))
        )
        deps_files, _ = self._deps()
        self.assertEqual(deps_files, set())

    def test_skipped_files_are_listed_for_the_user(self):
        movie = self._touch(os.path.join(self.outside, "clip.mp4"))
        self._image(movie, "MOVIE")
        listing = os.path.join(self.tmp, upload_bg.SKIPPED_FILES_FILE)
        upload_bg.get_deps_files_and_dirs(self.project, listing)
        with open(listing, encoding="utf-8") as f:
            self.assertEqual(json.load(f), [movie])

    def test_movie_symlink_leading_outside_is_skipped(self):
        link = os.path.join(self.project, "clip.mp4")
        try:
            os.symlink(os.path.join(self.outside, "hosts"), link)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not available")
        self._image("//clip.mp4", "MOVIE")
        deps_files, _ = self._deps()
        self.assertEqual(deps_files, set())

    def test_movie_in_project_is_packed(self):
        movie = self._touch(os.path.join(self.project, "media", "clip.mp4"))
        img = self._image("//media/clip.mp4", "MOVIE")
        deps_files, _ = self._deps()
        self.assertEqual(deps_files, {movie})
        self.assertEqual(img.filepath, "//caches/clip.mp4")

    def test_fluid_cache_in_project_is_kept(self):
        cache = os.path.join(self.project, "cache_fluid")
        packed = {
            self._touch(os.path.join(cache, "data", "fluid_data_0001.vdb")),
            self._touch(os.path.join(cache, "config", "config_0001.uni")),
            self._touch(os.path.join(cache, "mesh", "liquid_mesh_0001.bobj.gz")),
        }
        self._touch(os.path.join(cache, "script", "liquid_script.py"))
        self._touch(os.path.join(cache, "notes.txt"))
        domain = SimpleNamespace(cache_directory="//cache_fluid")
        modifier = SimpleNamespace(
            type="FLUID", fluid_type="DOMAIN", domain_settings=domain
        )
        self.data.objects.append(SimpleNamespace(modifiers=[modifier]))
        deps_files, deps_dirs = self._deps()
        self.assertEqual(deps_files, packed)
        self.assertEqual(deps_dirs, {cache})
        self.assertEqual(domain.cache_directory, "//caches/cache_fluid")

    def test_vdb_sequence_in_project_is_kept(self):
        vdb = os.path.join(self.project, "vdb")
        frames = {
            self._touch(os.path.join(vdb, "smoke_001.vdb")),
            self._touch(os.path.join(vdb, "smoke_002.vdb")),
        }
        self._touch(os.path.join(vdb, "readme.txt"))
        volume = SimpleNamespace(filepath="//vdb/smoke_001.vdb", is_sequence=True)
        self.data.volumes.append(volume)
        deps_files, _ = self._deps()
        self.assertEqual(deps_files, frames)
        self.assertEqual(volume.filepath, "//caches/vdb/smoke_001.vdb")

    def test_sequence_in_project_root_packs_no_other_project_files(self):
        frame = self._touch(os.path.join(self.project, "frame_01.png"))
        self._touch(os.path.join(self.project, "textures", "wood.png"))
        self._touch(os.path.join(self.project, "notes.txt"))
        self._image("//frame_01.png", "SEQUENCE")
        deps_files, _ = self._deps()
        self.assertEqual(deps_files, {frame})

    def test_arc_for_sibling_directory_has_no_parent_reference(self):
        root = os.path.join(self.project, "cache_fluid")
        sibling = os.path.join(self.project, "cache_fluid_v2", "frame_0001.vdb")
        arc = upload_bg._arc_for_path(sibling, {root})
        self.assertEqual(arc, os.path.join("caches", "frame_0001.vdb"))
        self.assertNotIn("..", arc.split(os.sep))
