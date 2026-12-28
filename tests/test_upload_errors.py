import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import requests


if __package__:
    __package__ = __package__.rsplit(".tests", 1)[0]
from . import upload, upload_errors


def explain(message, result=None, is_on_server=False):
    return upload_errors.explain_upload_error(message, result or {}, is_on_server)


class TestExplainUploadError(unittest.TestCase):
    def test_server_error_is_ours_and_temporary(self):
        text = explain(
            "error creating asset (502 Bad Gateway): failed parsing error response "
            "(<html>timeout</html>), [URL: https://www.blendkit.com/api/v1/assets/]"
        )
        self.assertIn("problem on our side (server error 502)", text)
        self.assertIn("Wait a few minutes", text)
        self.assertNotIn("html", text)

    def test_every_field_the_server_complains_about_is_listed(self):
        text = explain(
            "error creating asset (400 Bad Request)",
            {
                "detail": {"name": ["Too long."], "isPrivate": ["Quota reached."]},
                "statusCode": 400,
            },
        )
        self.assertIn("- Name: Too long.", text)
        self.assertIn("- Is Private: Quota reached.".lower(), text.lower())
        self.assertIn("Please fix the above, then upload again.", text)
        self.assertNotIn("our side", text)

    def test_plain_text_and_list_details(self):
        for detail in ("Not your asset.", ["Not your asset."]):
            with self.subTest(detail=detail):
                text = explain(
                    "metadata update failed (403 Forbidden)", {"detail": detail}, True
                )
                self.assertIn("- Not your asset.", text)
                self.assertIn('click "Reupload asset" again', text)

    def test_failed_file_is_named_and_its_name_is_not_taken_for_a_status(self):
        text = explain(
            'uploading thumbnail "chair (256).png": upload validation failed (400): '
            '{"detail": {"thumbnail": "Only PNG and JPEG are supported."}}',
            is_on_server=True,
        )
        self.assertIn('the thumbnail "chair (256).png"', text)
        self.assertIn("- Thumbnail: Only PNG and JPEG are supported.", text)
        self.assertIn("do not upload it as new", text)
        self.assertNotIn("(256)", text.replace('"chair (256).png"', ""))

    def test_plain_validation_reason(self):
        text = explain("upload validation failed (400): File is empty.")
        self.assertIn("- File is empty.", text)

    def test_connection_error(self):
        text = explain(
            'uploading zip_file "a.zip": failed to upload to S3: '
            'Put "https://s3/x": dial tcp: lookup s3: no such host'
        )
        self.assertIn("Check your internet connection", text)
        self.assertNotIn("https://s3", text)

    def test_other_causes(self):
        for message, expected in (
            ("error creating asset (401 Unauthorized)", "Log out and log in"),
            ("error creating asset (429 Too Many Requests)", "This is temporary"),
            ("S3 upload failed (403): <Error/>", "link may have expired"),
            ("failed to stat file: x", "missing or cannot be read"),
            ("something new", "- something new"),
        ):
            with self.subTest(message=message):
                self.assertIn(expected, explain(message))

    def test_packing_error_shows_the_exception_and_not_the_whole_log(self):
        text = explain(
            "command exited with code 1\nOutput: Blender 5.3 (404 lines)\n"
            "Exception <class 'KeyError'> in upload_bg.py: 'x'\nBlender quit"
        )
        self.assertIn("Blender could not prepare the asset file", text)
        self.assertIn("- Exception <class 'KeyError'> in upload_bg.py", text)
        self.assertNotIn("Blender quit", text)

    def test_skipped_files_list_is_limited(self):
        text = upload_errors.explain_skipped_files([f"/x/{i}.mp4" for i in range(7)])
        self.assertIn("7 linked file(s) were left out", text)
        self.assertIn("- and 2 more", text)
        self.assertNotIn("/x/5.mp4", text)

    def test_report_lines_are_wrapped(self):
        wrapped = upload_errors.wrap_for_report("word " * 60 + "\nend")
        self.assertTrue(all(len(line) <= 100 for line in wrapped.split("\n")))
        self.assertTrue(wrapped.endswith("\nend"))


class TestUploadNotifications(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.temp_dir = directory.name
        self.asset = SimpleNamespace(
            uploading=True, upload_state="", asset_base_id="uuid"
        )
        for target, name in (
            (upload, "get_upload_target"),
            (upload.reports, "add_report"),
        ):
            patcher = mock.patch.object(target, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self.get_upload_target.return_value = self.asset

    def _handle(self, status, message, result=None):
        upload.handle_asset_upload(
            SimpleNamespace(
                data={"export_data": {"temp_dir": self.temp_dir}},
                status=status,
                message=message,
                message_detailed="",
                result=result or {},
            )
        )

    def test_error_is_in_the_panel_and_in_a_report(self):
        self._handle("error", "error creating asset (403)", {"detail": "No access."})
        self.assertFalse(self.asset.uploading)
        self.assertIn("No access.", self.asset.upload_state)
        self.assertIn("No access.", self.add_report.call_args.args[0])
        self.assertEqual(self.add_report.call_args.kwargs["type"], "ERROR")

    def test_error_is_reported_when_the_datablock_is_gone(self):
        self.get_upload_target.return_value = None
        self._handle("error", "error creating asset (500)")
        self.add_report.assert_called_once()

    def test_finished_upload(self):
        self._handle("finished", "Upload successful!")
        self.assertFalse(self.asset.uploading)
        self.add_report.assert_called_once_with("Upload successful")

    def test_finished_upload_with_skipped_files(self):
        path = os.path.join(self.temp_dir, upload.upload_bg.SKIPPED_FILES_FILE)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(["/outside/clip.mp4"], f)
        self._handle("finished", "Upload successful!")
        self.assertIn("/outside/clip.mp4", self.asset.upload_state)
        self.assertEqual(self.add_report.call_args.kwargs["type"], "WARNING")

    def test_client_not_responding_ends_the_upload(self):
        operator = SimpleNamespace(
            asset_type="SCENE",
            reupload=True,
            metadata=True,
            thumbnail=False,
            photo_thumbnail=False,
            wire_thumbnail=False,
            main_file=False,
            report=mock.Mock(),
        )
        with (
            mock.patch.object(upload.bpy, "ops"),
            mock.patch.object(
                upload.utils, "get_upload_props", return_value=self.asset
            ),
            mock.patch.object(
                upload, "prepare_asset_data", return_value=(True, {}, {})
            ),
            mock.patch.object(
                upload.client_lib,
                "asset_upload",
                side_effect=requests.ConnectionError("refused"),
            ),
        ):
            result = upload.UploadOperator.execute(operator, upload.bpy.context)
        self.assertEqual(result, {"CANCELLED"})
        self.assertFalse(self.asset.uploading)
        self.assertIn("Client is not responding", self.asset.upload_state)
