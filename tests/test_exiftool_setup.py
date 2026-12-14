"""Tests for the automatic ExifTool download (network is faked, except the opt-in live test).

Live test:  set SMART_LIVE=1 to download the real ExifTool once.
"""
import hashlib
import io
import os
import shutil
import sys
import tempfile
import tkinter as tk
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import exiftool_setup as es
import photo_organizer as po
import sessions


def fake_zip(extra=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("exiftool-9.99_64/exiftool(-k).exe", b"fake exe")
        z.writestr("exiftool-9.99_64/exiftool_files/perl.exe", b"fake perl")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buffer.getvalue()


class Response(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}
    def __enter__(self): return self
    def __exit__(self, *a): self.close()


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.target = os.path.join(self.tmp, "home", "exiftool")

    def serve(self, archive, checksum=None):
        name = es.archive_name("9.99")
        checksum = checksum or hashlib.sha256(archive).hexdigest()
        pages = {es.VERSION_URL: b"9.99\n",
                 es.CHECKSUMS_URL: f"SHA2-256(other.zip)= {'0' * 64}\nSHA2-256({name})= {checksum}\n".encode(),
                 es.DOWNLOAD_URL.format(name=name): archive}
        def get(url, timeout=30):
            if url not in pages: raise OSError("no network")
            return Response(pages[url])
        return mock.patch.object(es, "_get", get)

    def test_parsers(self):
        self.assertEqual(es.parse_version(" 13.68\n"), "13.68")
        for bad in ("", "<html>", "13", "13.68.1"):
            with self.assertRaises(es.SetupError): es.parse_version(bad)
        text = f"SHA1(a.zip)= {'1' * 40}\nSHA2-256(a.zip)= {'AB' * 32}\n"
        self.assertEqual(es.parse_checksum(text, "a.zip"), "ab" * 32)
        with self.assertRaises(es.SetupError): es.parse_checksum(text, "b.zip")

    def test_install_layout_and_progress(self):
        seen = []
        with self.serve(fake_zip()), mock.patch.object(es, "works", return_value=True):
            path = es.install(lambda d, t: seen.append((d, t)), directory=self.target)
        self.assertEqual(path, os.path.join(self.target, "exiftool.exe"))
        self.assertEqual(es.installed_path(self.target), path)
        self.assertTrue(os.path.isfile(os.path.join(self.target, "exiftool_files", "perl.exe")))
        self.assertTrue(seen and seen[-1][0] == seen[-1][1])

    def test_reinstall_replaces_old_copy(self):
        os.makedirs(self.target)
        open(os.path.join(self.target, "old.txt"), "w").close()
        with self.serve(fake_zip()), mock.patch.object(es, "works", return_value=True):
            es.install(directory=self.target)
        self.assertFalse(os.path.exists(os.path.join(self.target, "old.txt")))

    def test_wrong_checksum_installs_nothing(self):
        with self.serve(fake_zip(), checksum="0" * 64), mock.patch.object(es, "works", return_value=True):
            with self.assertRaisesRegex(es.SetupError, "checksum"):
                es.install(directory=self.target)
        self.assertFalse(os.path.exists(self.target))

    def test_no_internet_gives_friendly_error(self):
        with mock.patch.object(es, "_get", side_effect=OSError("offline")):
            with self.assertRaisesRegex(es.SetupError, "internet"):
                es.install(directory=self.target)
        self.assertFalse(os.path.exists(self.target))

    def test_zip_with_escaping_path_is_refused(self):
        evil = fake_zip({"exiftool-9.99_64/../../evil.txt": b"x"})
        with self.serve(evil), mock.patch.object(es, "works", return_value=True):
            with self.assertRaisesRegex(es.SetupError, "unsafe"):
                es.install(directory=self.target)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "evil.txt")))

    def test_exiftool_that_will_not_run_is_not_kept(self):
        with self.serve(fake_zip()), mock.patch.object(es, "works", return_value=False):
            with self.assertRaisesRegex(es.SetupError, "would not start"):
                es.install(directory=self.target)
        self.assertFalse(os.path.exists(self.target))

    @unittest.skipUnless(os.environ.get("SMART_LIVE") and sys.platform == "win32", "live download is opt-in")
    def test_live_download_runs(self):
        path = es.install(directory=self.target)
        self.assertTrue(es.works(path))


class AppFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for p in (mock.patch.object(sessions, "SESSIONS_DIR", self.tmp),
                  mock.patch.object(po.PhotoOrganizerApp, "startup_sessions", lambda s: None),
                  mock.patch.object(po.video_tags, "find_exiftool", return_value=None)):
            p.start(); self.addCleanup(p.stop)
        self.info = mock.patch.object(po.messagebox, "showinfo").start()
        self.error = mock.patch.object(po.messagebox, "showerror").start()
        self.ask = mock.patch.object(po.messagebox, "askyesno", return_value=False).start()
        self.addCleanup(mock.patch.stopall)
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.app = po.PhotoOrganizerApp(self.root)

    def test_already_installed_means_no_question(self):
        self.app.exiftool_path = "C:/x/exiftool.exe"
        self.assertTrue(self.app.ensure_exiftool())
        self.ask.assert_not_called()

    def test_saying_no_downloads_nothing(self):
        with mock.patch.object(self.app, "download_exiftool") as download:
            self.assertFalse(self.app.ensure_exiftool())
        self.ask.assert_called_once()
        download.assert_not_called()

    def test_saying_yes_downloads_then_continues(self):
        self.ask.return_value = True
        done = mock.Mock()
        with mock.patch.object(es, "install", return_value="C:/home/exiftool.exe"):
            self.assertFalse(self.app.ensure_exiftool(done))
            for _ in range(100):
                self.root.update()
                if done.called: break
                import time; time.sleep(0.05)
        done.assert_called_once()
        self.assertEqual(self.app.exiftool_path, "C:/home/exiftool.exe")
        self.assertFalse(self.app.exiftool_busy)

    def test_failed_download_shows_reason_and_manual_option(self):
        self.ask.return_value = True
        with mock.patch.object(es, "install", side_effect=es.SetupError("Could not download ExifTool.")):
            self.app.ensure_exiftool()
            for _ in range(100):
                self.root.update()
                if self.error.called: break
                import time; time.sleep(0.05)
        text = self.error.call_args[0][1]
        self.assertIn("Could not download", text)
        self.assertIn("winget install", text)
        self.assertIsNone(self.app.exiftool_path)

    def test_folder_with_mp4_offers_download_only_once(self):
        folder = os.path.join(self.tmp, "f"); os.makedirs(folder)
        open(os.path.join(folder, "a.mp4"), "wb").write(b"x")
        with mock.patch.object(self.app, "ensure_exiftool") as ensure:
            self.app.load_renamer_folder(folder)
            self.app.load_renamer_folder(folder)
            end = __import__("time").time() + 1.5
            while __import__("time").time() < end: self.root.update()
        self.assertEqual(ensure.call_count, 1)

    def test_photos_only_folder_does_not_ask(self):
        folder = os.path.join(self.tmp, "p"); os.makedirs(folder)
        open(os.path.join(folder, "a.jpg"), "wb").write(b"\xff\xd8\xff\xd9")
        with mock.patch.object(self.app, "ensure_exiftool") as ensure:
            self.app.load_renamer_folder(folder)
            end = __import__("time").time() + 1.0
            while __import__("time").time() < end: self.root.update()
        ensure.assert_not_called()


if __name__ == "__main__":
    unittest.main()
