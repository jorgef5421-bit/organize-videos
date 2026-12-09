"""Tests for the sorting engine. Run with:  python -m unittest discover -s tests -v

ExifTool is replaced by a stand-in, so these run anywhere without it installed.
"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import organize_videos as ov  # noqa: E402

VIDEO_SUFFIXES = {".mp4", ".mov", ".insv", ".mts"}


def fake_run_exiftool(source):
    infos = []
    for root, _dirs, files in os.walk(source):
        for name in sorted(files):
            if Path(name).suffix.lower() in VIDEO_SUFFIXES:
                infos.append({"SourceFile": str(Path(root) / name), "Make": "", "Model": "",
                              "CreateDate": "2026:05:01 10:00:00"})
    return infos


def insta360_clip(path, model=b"Insta360 Luna Ultra"):
    """A fake clip ending with the Insta360 trailer that holds the camera model."""
    blob = (os.urandom(2000) + b"\x12" + bytes([len(model)]) + model + b"\x1a\x04abcd"
            + os.urandom(300) + ov.INSTA360_MAGIC)
    Path(path).write_bytes(blob)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.src = self.tmp / "src"
        self.dest = self.tmp / "Sorted"
        self.src.mkdir()
        self._env = os.environ.get("APPDATA")
        os.environ["APPDATA"] = str(self.tmp / "appdata")          # isolate user rules
        self._orig = ov.run_exiftool
        ov.run_exiftool = fake_run_exiftool

    def tearDown(self):
        ov.run_exiftool = self._orig
        if self._env is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self._env
        ov.apply_user_rules()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_sort(self, execute=True, move=True):
        with contextlib.redirect_stdout(io.StringIO()):
            return ov.sort_files(self.src, self.dest, execute, move)

    def run_undo(self, execute=True, from_catalog=False):
        with contextlib.redirect_stdout(io.StringIO()):
            return ov.undo(self.dest, execute, from_catalog)

    def files(self, root):
        return sorted(str(p.relative_to(root)).replace("\\", "/") for p in Path(root).rglob("*") if p.is_file())

    def test_sony_clip_with_xml_sorts_together_and_undo_restores(self):
        clip = self.src / "CLIP"
        clip.mkdir()
        (clip / "C0001.MP4").write_bytes(b"v" * 50)
        (clip / "C0001M01.XML").write_text('<Device modelName="ILCE-7M4"/>')
        before = self.files(self.src)
        dry = self.run_sort(execute=False)
        self.assertEqual((dry["videos"], dry["sidecars"]), (1, 1))
        self.assertEqual(self.files(self.src), before)                  # dry run changes nothing
        res = self.run_sort()
        self.assertEqual(res["placed"], 2)
        sorted_files = self.files(self.dest)
        self.assertIn("Sony A7 IV/2026/2026-05-01/C0001.MP4", sorted_files)
        self.assertIn("Sony A7 IV/2026/2026-05-01/C0001M01.XML", sorted_files)
        self.assertEqual(self.files(self.src), [])
        self.run_undo()
        self.assertEqual(self.files(self.src), before)
        left = self.files(self.dest)                                    # only the archived log remains
        self.assertEqual(len(left), 1)
        self.assertTrue(left[0].startswith("undo_log.undone-"))

    def test_copy_mode_undo_removes_copies_but_keeps_originals(self):
        (self.src / "C0002.MP4").write_bytes(b"v" * 50)
        self.run_sort(move=False)
        self.assertTrue((self.src / "C0002.MP4").exists())
        self.run_undo()
        self.assertTrue((self.src / "C0002.MP4").exists())
        self.assertFalse(any(p.name == "C0002.MP4" for p in self.dest.rglob("*")))

    def test_undo_from_catalog_for_runs_without_a_log(self):
        (self.src / "C0003.MP4").write_bytes(b"v" * 50)
        self.run_sort()
        (self.dest / ov.JOURNAL_NAME).unlink()
        self.run_undo(from_catalog=True)
        self.assertTrue((self.src / "C0003.MP4").exists())

    def test_luna_ultra_clip_and_lrv_preview_go_to_its_own_folder(self):
        insta360_clip(self.src / "VID_20261013_205925_014.mp4")
        (self.src / "LRV_20261013_205925_014.lrv").write_bytes(b"p" * 20)
        res = self.run_sort()
        self.assertEqual(res["cameras"], [("Insta360 Luna Ultra", 1)])
        folder = "Insta360 Luna Ultra/2026/2026-10-13/"
        self.assertEqual([f for f in self.files(self.dest) if f.startswith(folder)],
                         [folder + "LRV_20261013_205925_014.lrv", folder + "VID_20261013_205925_014.mp4"])

    def test_leftover_preview_joins_video_that_was_sorted_earlier(self):
        insta360_clip(self.src / "VID_20261013_205925_014.mp4")
        self.run_sort()
        (self.src / "LRV_20261013_205925_014.lrv").write_bytes(b"p" * 20)
        res = self.run_sort()
        self.assertEqual((res["videos"], res["sidecars"], res["placed"]), (0, 1, 1))
        self.assertIn("Insta360 Luna Ultra/2026/2026-10-13/LRV_20261013_205925_014.lrv", self.files(self.dest))

    def test_preview_with_no_matching_video_is_left_alone(self):
        (self.src / "LRV_20261013_205925_099.lrv").write_bytes(b"p" * 20)
        res = self.run_sort()
        self.assertEqual((res["placed"], res["orphans"]), (0, 1))
        self.assertTrue((self.src / "LRV_20261013_205925_099.lrv").exists())

    def test_360_camera_naming_still_goes_to_plain_insta360(self):
        (self.src / "VID_20260101_101010_00_001.mp4").write_bytes(b"v" * 50)
        self.assertEqual(self.run_sort()["cameras"], [("Insta360", 1)])

    def test_trailer_reader_ignores_other_files(self):
        plain = self.src / "plain.mp4"
        plain.write_bytes(os.urandom(500))
        self.assertIsNone(ov.read_insta360_model(plain))
        tiny = self.src / "tiny.mp4"
        tiny.write_bytes(b"x")
        self.assertIsNone(ov.read_insta360_model(tiny))
        self.assertIsNone(ov.read_insta360_model(self.src / "missing.mp4"))

    def test_user_rules_are_used_and_bad_rules_are_ignored(self):
        rules = ov.ensure_rules_file()
        rules.write_text('{"filename_rules": [["^ZZZ_", "My Special Cam"], ["(unclosed", "Broken"]],'
                         ' "sony_models": {"ilce-9999": "Sony Test"}}', encoding="utf-8")
        (self.src / "ZZZ_0001.mp4").write_bytes(b"v" * 50)
        self.assertEqual(self.run_sort()["cameras"], [("My Special Cam", 1)])
        self.assertEqual(ov.SONY_MODELS["ILCE-9999"], "Sony Test")

    def test_broken_rules_file_falls_back_to_builtin_rules(self):
        rules = ov.ensure_rules_file()
        rules.write_text("{ this is not json", encoding="utf-8")
        (self.src / "DJI_20260101101010_0001_D.MP4").write_bytes(b"v" * 50)
        self.assertEqual(self.run_sort()["cameras"], [("DJI", 1)])

    def test_name_clash_gets_suffix_and_identical_file_is_skipped(self):
        a = self.src / "a"
        b = self.src / "b"
        a.mkdir()
        b.mkdir()
        (a / "C0005.MP4").write_bytes(b"1" * 50)
        (b / "C0005.MP4").write_bytes(b"2" * 60)       # same name, different content
        res = self.run_sort()
        self.assertEqual(res["placed"], 2)
        self.assertEqual(res["renamed"], 1)


if __name__ == "__main__":
    unittest.main()
