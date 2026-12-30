import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest import mock


if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]

from . import client_tasks, download, global_vars


class AddonVariantInstallTests(unittest.TestCase):
    def test_registered_choice_enum_selects_variants(self):
        parent = {
            "variants": [
                {"id": "free", "isFree": True},
                {"id": "pro", "isForSale": True},
            ]
        }
        selections = []

        def execute(operator, context):
            operator.asset_data = json.dumps(parent)
            for variant_id in ("free", "pro"):
                operator.confirm_incompatible = True
                operator.replace_variant = True
                operator.variant_id = variant_id
                selections.append(operator.variant_id)
                self.assertFalse(operator.confirm_incompatible)
                self.assertFalse(operator.replace_variant)
            return {"FINISHED"}

        probe = type(
            "VariantChoiceProbe",
            (download.bpy.types.Operator,),
            {
                "bl_idname": "scene.blenderkit_variant_choice_probe",
                "bl_label": "Variant Choice Probe",
                "__annotations__": {
                    "asset_data": download.bpy.props.StringProperty(),
                    "confirm_incompatible": download.bpy.props.BoolProperty(),
                    "replace_variant": download.bpy.props.BoolProperty(),
                    "variant_id": download.bpy.props.EnumProperty(
                        items=download.BlenderkitAddonChoiceOperator.variant_items,
                        update=download.BlenderkitAddonChoiceOperator.update_variant,
                    ),
                },
                "execute": execute,
            },
        )
        download.bpy.utils.register_class(probe)
        self.addCleanup(download.bpy.utils.unregister_class, probe)
        result = download.bpy.ops.scene.blenderkit_variant_choice_probe()
        self.assertEqual(result, {"FINISHED"})
        self.assertEqual(selections, ["free", "pro"])

    def test_choice_operator_registers_variant_properties(self):
        cls = download.BlenderkitAddonChoiceOperator
        if not cls.is_registered:
            download.bpy.utils.register_class(cls)
            self.addCleanup(download.bpy.utils.unregister_class, cls)
        properties = (
            download.bpy.ops.scene.blenderkit_addon_choice.get_rna_type().properties
        )
        self.assertIn("variant_id", properties)
        self.assertIn("replace_variant", properties)
        self.assertNotIn(
            "variant_id", download.BlenderkitAddonManagerOperator.__annotations__
        )

    def test_choice_draw_uses_selected_variant(self):
        parent = {
            "structure": "variant_parent",
            "assetBaseId": "parent",
            "variants": [
                {"id": "free", "assetBaseId": "free"},
                {"id": "pro", "assetBaseId": "pro"},
            ],
        }
        operator = SimpleNamespace(
            asset_data=json.dumps(parent), variant_id="pro", layout=mock.Mock()
        )
        with (
            mock.patch.object(
                download,
                "get_addon_installation_status",
                return_value={"installed": False},
            ) as status,
            mock.patch.object(
                download.utils,
                "get_addon_blender_compatibility",
                return_value=(True, None, None),
            ),
            mock.patch.object(
                download.utils, "get_addon_os_compatibility", return_value=(True, [])
            ),
        ):
            download.BlenderkitAddonChoiceOperator.draw(operator, mock.Mock())
        self.assertEqual(status.call_args.args[0]["id"], "pro")
        operator.layout.prop.assert_any_call(operator, "variant_id")

    @unittest.skipIf(
        download.bpy.app.version < (4, 2, 0),
        "Add-on installation requires Blender 4.2 or newer",
    )
    def test_explicit_variant_replacement_overwrites_shared_package(self):
        asset = {"name": "Pro", "replaceInstalledVariant": True}
        with (
            mock.patch.object(download.os.path, "exists", return_value=True),
            mock.patch.object(
                download,
                "get_addon_installation_status",
                return_value={"installed": True},
            ),
            mock.patch.object(
                download,
                "get_blenderkit_repository",
                return_value=(mock.Mock(module="test_repo"), 0),
            ),
            mock.patch.object(download.bpy, "ops") as ops,
            mock.patch.object(download.reports, "add_report"),
            mock.patch.object(
                download.bl_extension_utils, "pkg_is_legacy_addon", return_value=False
            ),
            mock.patch.object(
                download.bl_extension_utils,
                "pkg_manifest_dict_from_archive_or_error",
                return_value={"id": "pro", "blender_version_min": "4.2.0"},
            ),
        ):
            ops.extensions.package_install_files.return_value = {"FINISHED"}
            download.install_addon_from_local_file(asset, "pro.zip")
        ops.extensions.package_install_files.assert_called_once_with(
            repo="test_repo", filepath="pro.zip", enable_on_install=True, overwrite=True
        )

    @unittest.skipIf(
        download.bpy.app.version < (4, 2, 0),
        "Add-on installation requires Blender 4.2 or newer",
    )
    def test_installed_standalone_is_not_overwritten(self):
        with (
            mock.patch.object(download.os.path, "exists", return_value=True),
            mock.patch.object(
                download,
                "get_addon_installation_status",
                return_value={"installed": True},
            ),
            mock.patch.object(download.bpy, "ops") as ops,
            mock.patch.object(download.reports, "add_report"),
        ):
            download.install_addon_from_local_file({"name": "Standalone"}, "addon.zip")
        ops.extensions.package_install_files.assert_not_called()


@unittest.skipIf(
    download.bpy.app.version < (4, 2, 0),
    "Add-on installation requires Blender 4.2 or newer",
)
class AddonInstallationDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.asset = {
            "name": "Test Addon",
            "assetType": "addon",
            "dictParameters": {"extensionId": "test_addon"},
        }
        self.stack.enter_context(
            mock.patch.object(download.os.path, "exists", return_value=True)
        )
        self.stack.enter_context(
            mock.patch.object(
                download,
                "get_addon_installation_status",
                side_effect=[{"installed": False}, {"installed": True}],
            )
        )
        self.stack.enter_context(
            mock.patch.object(
                download,
                "get_blenderkit_repository",
                return_value=(SimpleNamespace(module="test_repo"), 0),
            )
        )
        self.ops = self.stack.enter_context(mock.patch.object(download.bpy, "ops"))
        self.ops.extensions.package_install_files.return_value = {"FINISHED"}
        self.stack.enter_context(mock.patch.object(download.reports, "add_report"))
        self.legacy = self.stack.enter_context(
            mock.patch.object(
                download.bl_extension_utils, "pkg_is_legacy_addon", return_value=False
            )
        )
        self.manifest = self.stack.enter_context(
            mock.patch.object(
                download.bl_extension_utils,
                "pkg_manifest_dict_from_archive_or_error",
                return_value={
                    "id": "test_addon",
                    "blender_version_min": "4.2.0",
                    "blender_version_max": download.utils.get_blender_version(),
                },
            )
        )

    def test_maximum_equal_to_current_version_reports_blender_reason(self):
        with self.assertRaisesRegex(Exception, "must be less than the maximum version"):
            download.install_addon_from_local_file(self.asset, "test.zip")
        self.ops.extensions.package_install_files.assert_not_called()

    def test_invalid_manifest_reports_validation_error(self):
        self.manifest.return_value = "Missing required field: version"
        with self.assertRaisesRegex(Exception, "Missing required field: version"):
            download.install_addon_from_local_file(self.asset, "test.zip")
        self.ops.extensions.package_install_files.assert_not_called()

    def test_unsupported_platform_reports_blender_reason(self):
        self.manifest.return_value["blender_version_max"] = ""
        self.manifest.return_value["platforms"] = ["macos-arm64", "linux-x64"]
        with mock.patch.object(
            download.bl_extension_utils,
            "platform_from_this_system",
            return_value="windows-x64",
        ):
            with self.assertRaisesRegex(Exception, "platform"):
                download.install_addon_from_local_file(self.asset, "test.zip")
        self.ops.extensions.package_install_files.assert_not_called()

    def test_compatible_manifest_keeps_installation_behavior(self):
        self.manifest.return_value["blender_version_max"] = ""
        download.install_addon_from_local_file(self.asset, "test.zip", False)
        self.ops.extensions.package_install_files.assert_called_once_with(
            repo="test_repo", filepath="test.zip", enable_on_install=False
        )

    def test_blender_420_compatibility_signature(self):
        def compatibility_check(*, blender_version_min, blender_version_max, platforms):
            return None

        with mock.patch.object(
            download.bl_extension_ops,
            "pkg_manifest_params_compatible_or_error_for_this_system",
            autospec=compatibility_check,
            return_value=None,
        ) as check:
            download.install_addon_from_local_file(self.asset, "test.zip")
        check.assert_called_once_with(
            blender_version_min="4.2.0",
            blender_version_max=download.utils.get_blender_version(),
            platforms=[],
        )
        self.ops.extensions.package_install_files.assert_called_once()

    def test_newer_compatibility_signature(self):
        def compatibility_check(
            *, blender_version_min, blender_version_max, platforms, python_versions
        ):
            return None

        with mock.patch.object(
            download.bl_extension_ops,
            "pkg_manifest_params_compatible_or_error_for_this_system",
            autospec=compatibility_check,
            return_value=None,
        ) as check:
            download.install_addon_from_local_file(self.asset, "test.zip")
        check.assert_called_once_with(
            blender_version_min="4.2.0",
            blender_version_max=download.utils.get_blender_version(),
            platforms=[],
            python_versions=[],
        )
        self.ops.extensions.package_install_files.assert_called_once()

    def test_legacy_addon_keeps_installation_behavior(self):
        self.legacy.return_value = True
        download.install_addon_from_local_file(self.asset, "legacy.zip")
        self.manifest.assert_not_called()
        self.ops.extensions.package_install_files.assert_called_once()


class DownloadPostTests(unittest.TestCase):
    """Only requested files of the requested type are used."""

    def _run(self, *names, asset_type="addon", requested_type="addon"):
        """Finish a download with files given relatively to the download directory."""
        with tempfile.TemporaryDirectory() as root, ExitStack() as stack:
            download_dir = os.path.join(root, "addons")
            tracked = {
                "asset_data": {"id": "1", "name": "Tool", "assetType": requested_type},
                "download_dirs": [download_dir],
            }
            task = client_tasks.Task(
                data={
                    "asset_data": {"id": "1", "name": "Tool", "assetType": asset_type},
                    "resolution": "blend",
                },
                app_id="1",
                task_type="asset_download",
                task_id="task-id",
                result={"file_paths": [os.path.join(download_dir, n) for n in names]},
            )
            for target, name, value in (
                (download, "download_tasks", {"task-id": tracked}),
                (download.paths, "get_res_file", mock.Mock(return_value=({}, ""))),
                (download.search, "persist_prxc_after_asset_download", mock.Mock()),
            ):
                stack.enter_context(mock.patch.object(target, name, value))
            install = stack.enter_context(
                mock.patch.object(download, "install_addon_from_local_file")
            )
            append = stack.enter_context(
                mock.patch.object(download, "try_finished_append")
            )
            copy = stack.enter_context(mock.patch.object(download.utils, "copy_asset"))
            try:
                download.download_post(task)
            finally:
                self.calls = [
                    call for m in (install, append, copy) for call in m.mock_calls
                ]
        return install

    def test_file_in_download_dir_is_installed(self):
        self._run("tool_1/tool.zip").assert_called_once()

    def test_file_elsewhere_is_not_used(self):
        for names in (
            ("../other/tool.zip",),
            ("../addons2/tool.zip",),
            ("tool_1/../../tool.zip",),
            ("../other/tool.zip", "tool_1/tool.zip"),
            ("",),
        ):
            with self.subTest(names=names), self.assertRaises(ValueError):
                self._run(*names)
            self.assertEqual(self.calls, [])

    def test_other_asset_type_is_not_used(self):
        for asset_type, requested in (("addon", "model"), ("model", "addon")):
            with self.subTest(requested=requested), self.assertRaises(ValueError):
                self._run(
                    "tool_1/tool.zip", asset_type=asset_type, requested_type=requested
                )
            self.assertEqual(self.calls, [])


class DownloadFailureTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.tracked = {
            "asset_data": {"id": "asset-id", "name": "Round table"},
            "text": "Getting download URL",
            "progress": 0,
            "started_at": 100.0,
            "last_report_time": 100.0,
            "download_dirs": ["asset-cache"],
        }
        self.stack.enter_context(
            mock.patch.object(download, "download_tasks", {"task-id": self.tracked})
        )
        self.add_report = download.reports.add_report
        self.report = self.stack.enter_context(
            mock.patch.object(download.reports, "add_report")
        )
        self.cancel = self.stack.enter_context(
            mock.patch.object(download.client_lib, "cancel_download")
        )
        self.reset = self.stack.enter_context(
            mock.patch.object(download, "_reset_progress_for_asset_ids")
        )
        self.stack.enter_context(
            mock.patch.object(global_vars, "CLIENT_ACCESSIBLE", True)
        )
        self.stack.enter_context(
            mock.patch.object(download.search, "get_search_results", return_value=None)
        )

    def make_task(self, **kwargs):
        return client_tasks.Task(
            data={"asset_data": self.tracked["asset_data"]},
            app_id="app",
            task_type="asset_download",
            task_id="task-id",
            **kwargs,
        )

    def report_text(self):
        self.report.assert_called_once()
        self.assertEqual(self.report.call_args.kwargs["type"], "ERROR")
        return self.report.call_args.args[0]

    def test_stall_reports_actual_idle_time_and_last_step(self):
        download.prune_stalled_downloads(now=127.0)
        text = self.report_text()
        self.assertIn("Round table", text)
        self.assertIn("27 seconds", text)
        self.assertIn("status update", text)
        self.assertIn("Getting download URL", text)
        self.assertIn("0%", text)
        self.assertIn("Client log", text)
        self.assertIn("Copy the log text", text)
        self.cancel.assert_called_once_with("task-id")
        self.reset.assert_called_once_with({"asset-id"})
        self.assertEqual(download.download_tasks, {})

    def test_stall_at_threshold_is_cancelled(self):
        download.prune_stalled_downloads(now=120.0)
        self.report.assert_called_once()
        self.cancel.assert_called_once_with("task-id")

    def test_active_download_is_not_cancelled(self):
        download.prune_stalled_downloads(now=119.99)
        self.report.assert_not_called()
        self.cancel.assert_not_called()
        self.assertIn("task-id", download.download_tasks)

    def test_missing_timestamp_starts_observation_without_cancelling(self):
        self.tracked.pop("started_at")
        self.tracked.pop("last_report_time")
        download.prune_stalled_downloads(now=120.0)
        self.assertEqual(self.tracked["last_report_time"], 120.0)
        self.report.assert_not_called()
        self.cancel.assert_not_called()

    def test_lost_client_is_not_reported_as_internet_failure(self):
        with mock.patch.object(global_vars, "CLIENT_ACCESSIBLE", False):
            download.prune_stalled_downloads(now=125.0)
        text = self.report_text()
        self.assertIn("local Blendkit Client", text)
        self.assertIn("Restart Blender", text)
        self.assertNotIn("internet", text.lower())

    def test_error_preserves_reason_asset_and_detailed_diagnostics(self):
        task = self.make_task(
            status="error",
            message="error downloading asset: permission denied",
            message_detailed="Cannot write asset-cache",
        )
        download.handle_download_task(task)
        text = self.report_text()
        self.assertIn("Round table", text)
        self.assertIn("permission denied", text)
        self.assertIn("write permission", text)
        diagnostics = self.report.call_args.kwargs["details"]
        self.assertIn("Cannot write asset-cache", diagnostics)
        self.assertIn("task-id", diagnostics)
        self.assertIn("asset-id", diagnostics)
        self.assertIn("asset-cache", diagnostics)
        self.assertEqual(download.download_tasks, {})
        self.reset.assert_called_once_with({"asset-id"})

    def test_empty_error_uses_detailed_message(self):
        download.handle_download_task(
            self.make_task(status="error", message_detailed="Disk is full")
        )
        self.assertIn("Disk is full", self.report_text())

    def test_whitespace_error_uses_detailed_message(self):
        download.handle_download_task(
            self.make_task(
                status="error", message=" \n ", message_detailed="Disk is full"
            )
        )
        self.assertIn("Disk is full", self.report_text())

    def test_empty_error_explains_missing_reason(self):
        download.handle_download_task(self.make_task(status="error"))
        self.assertIn("did not provide an error reason", self.report_text())

    def test_humanizes_server_reason_before_adding_context(self):
        download.handle_download_task(
            self.make_task(
                status="error",
                message='HTTP 403: {"detail": "A subscription is required."}',
            )
        )
        text = self.report_text()
        self.assertIn("Round table", text)
        self.assertIn("A subscription is required.", text)
        self.assertIn("Client log", text)
        self.assertNotIn('{"detail"', text)

    def test_import_error_is_not_described_as_download_failure(self):
        with (
            mock.patch.object(
                download,
                "download_post",
                side_effect=RuntimeError("Invalid blend file"),
            ),
            self.assertLogs(download.bk_logger, level="ERROR"),
        ):
            download.handle_download_task(self.make_task(status="finished"))
        text = self.report_text()
        self.assertIn("downloaded", text)
        self.assertIn("could not import", text)
        self.assertIn("Invalid blend file", text)
        self.assertEqual(download.download_tasks, {})

    def test_addon_install_error_points_to_blender_not_client_log(self):
        self.tracked["asset_data"]["assetType"] = "addon"
        with (
            mock.patch.object(
                download,
                "download_post",
                side_effect=RuntimeError("Blender version must be less than 5.3.0"),
            ),
            self.assertLogs(download.bk_logger, level="ERROR"),
        ):
            download.handle_download_task(self.make_task(status="finished"))
        text = " ".join(self.report_text().split())
        self.assertIn("could not install the add-on", text)
        self.assertIn("Blender version must be less than 5.3.0", text)
        self.assertIn("download completed", text)
        self.assertIn("Blender console", text)
        self.assertNotIn("Client log", text)
        self.assertNotIn("Retry the download", text)
        self.assertNotIn("0%", text)

    def test_finished_download_keeps_existing_behavior(self):
        with mock.patch.object(download, "download_post") as post:
            download.handle_download_task(self.make_task(status="finished"))
        post.assert_called_once()
        self.report.assert_not_called()
        self.assertEqual(download.download_tasks, {})

    def test_late_error_is_ignored(self):
        download.download_tasks.clear()
        download.handle_download_task(self.make_task(status="error", message="late"))
        self.report.assert_not_called()

    def test_error_guidance(self):
        cases = (
            ("no space left on device", "Free up disk space"),
            ("Access is denied.", "write permission"),
            ("x509: certificate signed by unknown authority", "Keep SSL"),
            ("dial tcp: no such host", "DNS"),
            ("request failed: connection reset by peer", "proxy/firewall"),
        )
        for reason, expected in cases:
            with self.subTest(reason=reason):
                self.report.reset_mock()
                download.download_tasks["task-id"] = self.tracked
                download.handle_download_task(
                    self.make_task(status="error", message=reason)
                )
                self.assertIn(expected, self.report_text())

    def test_long_reason_is_wrapped_and_full_text_is_logged(self):
        reason = "The download server returned an unexpected response. " * 8
        download.handle_download_task(self.make_task(status="error", message=reason))
        text = self.report_text()
        self.assertIn("The download server returned an unexpected response.", text)
        self.assertIn("full error in Blender console", " ".join(text.split()))
        self.assertIn(reason.strip(), self.report.call_args.kwargs["details"])
        self.assertIn("Copy the log text", text)
        self.assertTrue(all(len(line) <= 88 for line in text.splitlines()))

    def test_real_report_keeps_context_and_logs_diagnostics(self):
        with (
            mock.patch.object(download.reports, "add_report", wraps=self.add_report),
            mock.patch.object(download.reports, "reports", []),
            mock.patch.object(download.reports, "Report") as create_report,
            self.assertLogs(download.reports.bk_logger, level="ERROR") as logged,
        ):
            download.handle_download_task(
                self.make_task(
                    status="error",
                    message='HTTP 403: {"detail": "A subscription is required."}',
                    message_detailed="Additional Client diagnostics",
                )
            )
        text = create_report.call_args.kwargs["text"]
        self.assertIn("Round table", text)
        self.assertIn("A subscription is required.", text)
        self.assertIn("Client log", text)
        self.assertNotIn("Additional Client diagnostics", text)
        self.assertIn("Additional Client diagnostics", logged.output[0])
        self.assertIn("task-id", logged.output[0])
        self.assertIn('HTTP 403: {"detail":', logged.output[0])

    def test_progress_update_prevents_stale_cancellation(self):
        with mock.patch.object(download.time, "monotonic", return_value=118.0):
            download.handle_download_task(
                self.make_task(status="created", message="Downloading", progress=42)
            )
        download.prune_stalled_downloads(now=125.0)
        self.assertEqual(self.tracked["progress"], 42)
        self.assertEqual(self.tracked["text"], "Downloading")
        self.assertEqual(self.tracked["last_report_time"], 118.0)
        self.report.assert_not_called()
        self.cancel.assert_not_called()

    def test_stalled_download_does_not_remove_active_download(self):
        download.download_tasks["active-id"] = {
            **self.tracked,
            "last_report_time": 119.0,
        }
        download.prune_stalled_downloads(now=125.0)
        self.cancel.assert_called_once_with("task-id")
        self.assertEqual(list(download.download_tasks), ["active-id"])


class CheckMissingTests(unittest.TestCase):
    """Missing libraries are downloaded again on file open."""

    def _downloaded_ids(self, *assets):
        libraries = []
        for number, changes in enumerate(assets):
            asset_data = {
                "id": "953ae6c1-7fcd-4521-8924-a092b5022a0a",
                "assetBaseId": "c181edbd-de56-418b-ab7f-120c06ded48f",
                "name": "Cat",
                "assetType": "model",
                "files": [{"fileType": "blend", "downloadUrl": "", "url": None}],
                **changes,
            }
            library = mock.MagicMock(filepath=f"/missing/library{number}.blend")
            library.get.side_effect = {"asset_data": asset_data}.get
            library.__getitem__.side_effect = {"asset_data": asset_data}.__getitem__
            libraries.append(library)
        fake_bpy = SimpleNamespace(data=SimpleNamespace(libraries=libraries))
        with ExitStack() as stack:
            for target, name, value in (
                (download, "bpy", fake_bpy),
                (download, "download_tasks", {}),
                (download.paths, "get_download_dirs", mock.Mock(return_value=[])),
                (download.utils, "get_preferences_as_dict", mock.Mock(return_value={})),
                (download.utils, "get_scene_id", mock.Mock(return_value="scene")),
            ):
                stack.enter_context(mock.patch.object(target, name, value))
            asset_download = stack.enter_context(
                mock.patch.object(
                    download.client_lib, "asset_download", return_value={"task_id": "t"}
                )
            )
            download.check_missing()
        return [call.args[0]["asset_data"]["id"] for call in asset_download.mock_calls]

    def test_missing_library_is_downloaded(self):
        self.assertEqual(
            self._downloaded_ids({}), ["953ae6c1-7fcd-4521-8924-a092b5022a0a"]
        )

    def test_library_with_invalid_id_is_skipped(self):
        self.assertEqual(
            self._downloaded_ids({"id": "a/b"}, {}),
            ["953ae6c1-7fcd-4521-8924-a092b5022a0a"],
        )

    def test_addon_is_not_a_library(self):
        self.assertEqual(
            self._downloaded_ids({"assetType": "addon"}, {}),
            ["953ae6c1-7fcd-4521-8924-a092b5022a0a"],
        )

    def test_redownload_only_reloads_the_library(self):
        for resolution, expected in (
            (None, "blend"),
            ("resolution_1K", "resolution_1K"),
        ):
            with self.subTest(resolution=resolution), ExitStack() as stack:
                asset_data = {
                    "id": "953ae6c1-7fcd-4521-8924-a092b5022a0a",
                    "name": "Cat",
                    "assetType": "model",
                    "files": [{"fileType": "blend"}, {"fileType": "resolution_1K"}],
                }
                if resolution:
                    asset_data["resolution"] = resolution

                class Library(dict):
                    filepath = "/missing/library.blend"
                    reload = mock.Mock()

                library = Library(asset_data=asset_data)
                other = Library(asset_data={"name": "no id"})
                other.reload = mock.Mock()
                other.filepath = __file__
                fake_bpy = mock.MagicMock()
                fake_bpy.data.libraries = [other, library]
                fake_bpy.types.Library = Library
                fake_bpy.context.mode = "OBJECT"
                tasks = {}
                for target, name, value in (
                    (download, "bpy", fake_bpy),
                    (download, "download_tasks", tasks),
                    (
                        download.paths,
                        "get_download_dirs",
                        mock.Mock(return_value=["/data/models"]),
                    ),
                    (
                        download.utils,
                        "get_preferences_as_dict",
                        mock.Mock(return_value={}),
                    ),
                    (download.utils, "get_scene_id", mock.Mock(return_value="scene")),
                    (download.search, "persist_prxc_after_asset_download", mock.Mock()),
                    (
                        download.client_lib,
                        "asset_download",
                        mock.Mock(return_value={"task_id": "t"}),
                    ),
                ):
                    stack.enter_context(mock.patch.object(target, name, value))
                append = stack.enter_context(
                    mock.patch.object(download, "try_finished_append")
                )

                download.check_missing()
                self.assertEqual(tasks["t"]["PREFS"]["resolution"], expected)
                download.download_post(
                    client_tasks.Task(
                        data=tasks["t"],
                        app_id="1",
                        task_type="asset_download",
                        task_id="t",
                        result={"file_paths": ["/data/models/cat/cat.blend"]},
                    )
                )
                self.assertEqual(library.filepath, "/data/models/cat/cat.blend")
                library.reload.assert_called_once_with()
                other.reload.assert_not_called()
                append.assert_not_called()

    def test_download_refuses_invalid_id(self):
        with self.assertRaises(ValueError):
            download.download({"id": "a/b", "name": "Cat", "assetType": "model"})
