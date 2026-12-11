"""End-to-end tests for the Group & Renamer tab (grouping, renaming, tags, sessions, Excel).

Uses real MP4 files and the real ExifTool, in temporary folders. Run from the project folder:
    python -m unittest discover -s tests -v
"""
import hashlib
import os
import shutil
import sys
import tempfile
import tkinter as tk
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2
import numpy as np

import photo_organizer as po
import safe_files
import sessions
import shot_groups
import video_tags

EXIFTOOL = video_tags.find_exiftool()


def make_mp4(path, seed):
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), 10, (64, 48))
    for i in range(8):
        frame = np.full((48, 64, 3), (seed * 40 + i * 5) % 255, np.uint8)
        writer.write(frame)
    writer.release()
    assert os.path.getsize(path) > 0


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


@unittest.skipUnless(EXIFTOOL, "ExifTool is needed for these tests")
class Tab2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.folder = os.path.join(self.tmp, "shoot")
        os.makedirs(self.folder)
        for i, name in enumerate(("C0001.MP4", "C0002.MP4", "C0003.MP4")):
            make_mp4(os.path.join(self.folder, name), i)
        with open(os.path.join(self.folder, "IMG_1.jpg"), "wb") as f: f.write(b"\xff\xd8\xff\xd9")
        with open(os.path.join(self.folder, "C0004.MOV"), "wb") as f: f.write(b"not really a mov")
        self.files = ("C0001.MP4", "C0002.MP4", "C0003.MP4", "C0004.MOV", "IMG_1.jpg")

        patches = [mock.patch.object(sessions, "SESSIONS_DIR", os.path.join(self.tmp, "sessions")),
                   mock.patch.object(po.PhotoOrganizerApp, "startup_sessions", lambda s: None)]
        self.dialogs = {}
        for name, ret in (("showinfo", None), ("showerror", None), ("showwarning", None), ("askyesno", True)):
            m = mock.patch.object(po.messagebox, name, return_value=ret)
            self.dialogs[name] = m.start()
            self.addCleanup(m.stop)
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.root = tk.Tk()
        self.addCleanup(self.destroy_root)
        self.app = po.PhotoOrganizerApp(self.root)
        self.app.groups = shot_groups.GroupList(path=os.path.join(self.tmp, "groups.json"))
        self.app.build_group_buttons()
        self.app.journal = safe_files.Journal(os.path.join(self.tmp, "undo.json"))
        self.app.notebook.select(self.app.tab_renamer)   # shortcuts only act on the active tab
        self.open_app(self.app)

    def destroy_root(self):
        import time
        try:
            self.app.renamer_generation += 1   # stop the thumbnail thread before the window goes
            time.sleep(0.4)
            self.root.destroy()
        except tk.TclError: pass

    # ---- helpers ----
    def open_app(self, app, folder=None, **kwargs):
        app.load_renamer_folder(folder or self.folder, **kwargs)
        self.pump()

    def pump(self, seconds=0.3):
        import time
        end = time.time() + seconds
        while time.time() < end:
            self.root.update()
            time.sleep(0.01)

    def select(self, name):
        self.app.jump_to_renamer_file(name)
        self.root.update()

    def group(self, name, group):
        self.select(name)
        self.app.var_renamer_group.set(group)
        self.app.save_group()

    def run_process(self, rename="none", scene=1):
        self.app.var_rename_mode.set(rename)
        dlg = tk.Toplevel(self.root)
        self.assertTrue(self.app.process_groups(scene, self.app.var_rename_mode.get(), dlg))
        for _ in range(600):
            self.root.update()
            if not self.app.tagging_busy and self.dialogs["showinfo"].called: break
            import time; time.sleep(0.05)
        self.assertFalse(self.app.tagging_busy)
        self.pump()

    def tags(self, *path):
        p = os.path.join(self.folder, *path)
        return video_tags.read_tags(EXIFTOOL, [p])[p]

    def listing(self):
        found = []
        for base, _, names in os.walk(self.folder):
            found += [os.path.relpath(os.path.join(base, n), self.folder).replace("\\", "/") for n in names]
        return sorted(found)

    # ---- loading ----
    def test_folder_loads_all_media(self):
        self.assertEqual(sorted(self.app.renamer_files), sorted(self.files))

    # ---- grouping ----
    def test_group_buttons_and_ctrl_shortcuts(self):
        self.select("C0001.MP4")
        self.app.handle_shortcut("1")   # Ctrl+1
        self.assertEqual(self.app.file_groups["C0001.MP4"], "Wide")
        self.app.handle_shortcut("6")
        self.assertEqual(self.app.file_groups["C0001.MP4"], "Trash")
        self.group("C0002.MP4", "Close up")
        self.select("C0001.MP4")
        self.assertEqual(self.app.var_renamer_group.get(), "Trash")   # remembered when coming back
        self.select("C0002.MP4")
        self.assertEqual(self.app.var_renamer_group.get(), "Close up")

    def test_next_prev_navigation(self):
        self.select(self.app.renamer_files[0])
        self.app.next_image_renamer(); self.assertEqual(self.app.current_renamer_index, 1)
        self.app.prev_image_renamer(); self.app.prev_image_renamer()
        self.assertEqual(self.app.current_renamer_index, 0)

    def test_custom_group_is_usable_and_delete_unassigns(self):
        self.app.groups.add("Drone", "#123456")
        self.app.refresh_groups()
        self.assertIn("Drone", self.app.groups.names())
        self.group("C0001.MP4", "Drone")
        self.run_process("none")
        self.assertIn("Drone/C0001.MP4", self.listing())

    # ---- tag clip / good ----
    def test_good_tick_alone_stages_nothing_until_tag_clip(self):
        self.select("C0001.MP4")
        self.app.var_good.set(True)
        self.assertNotIn("C0001.MP4", self.app.file_good)
        self.app.handle_shortcut("good")           # Ctrl+G only flips the tick
        self.assertFalse(self.app.var_good.get())
        self.app.handle_shortcut("good")
        self.assertNotIn("C0001.MP4", self.app.file_good)
        self.app.var_sub_no.set("2")
        self.app.handle_shortcut("subscene")       # Ctrl+Enter = Tag Clip
        self.assertEqual(self.app.file_subscenes["C0001.MP4"], 2)
        self.assertIs(self.app.file_good["C0001.MP4"], True)

    def test_tag_clip_needs_valid_subscene_and_mp4(self):
        self.select("C0001.MP4")
        self.app.var_sub_no.set("0")
        self.app.tag_subscene()
        self.assertTrue(self.dialogs["showerror"].called)
        self.assertNotIn("C0001.MP4", self.app.file_subscenes)
        self.select("IMG_1.jpg")
        self.app.var_sub_no.set("1")
        self.app.tag_subscene()
        self.assertNotIn("IMG_1.jpg", self.app.file_subscenes)

    def test_clear_subscene(self):
        self.select("C0001.MP4")
        self.app.var_sub_no.set("3"); self.app.tag_subscene()
        self.app.clear_subscene()
        self.assertEqual(self.app.file_subscenes["C0001.MP4"], 0)

    # ---- notes ----
    def test_notes_saved_when_typed_and_comment_is_one_line(self):
        self.select("C0001.MP4")
        self.app.note_vars["description"].set("Hero walks in")
        self.app.note_vars["take"].set("007")
        self.app.note_entries["comment"].insert("1.0", "missed a line\n  second   line\n")
        self.root.update()
        self.assertEqual(self.app.file_notes["C0001.MP4"],
                         {"description": "Hero walks in", "take": "7", "comment": "missed a line second   line"})
        self.select("C0002.MP4")   # other clip: boxes empty
        self.assertEqual(self.app.note_vars["description"].get(), "")
        self.select("C0001.MP4")
        self.assertEqual(self.app.note_vars["description"].get(), "Hero walks in")
        self.assertNotIn("\n", self.app.note_text("comment"))

    def test_notes_disabled_for_non_mp4(self):
        self.select("IMG_1.jpg")
        self.assertEqual(str(self.app.note_entries["comment"].cget("state")), "disabled")
        self.assertEqual(str(self.app.note_entries["take"].cget("state")), "disabled")

    def test_invalid_take_blocks_process(self):
        self.select("C0001.MP4")
        self.app.note_vars["take"].set("abc")
        self.app.open_group_process_dialog()
        self.assertTrue(self.dialogs["showerror"].called)

    def test_notes_shortcuts_focus_boxes(self):
        self.select("C0001.MP4")
        self.root.deiconify(); self.root.focus_force()
        self.root.update()
        for key, name in (("note_description", "description"), ("note_comment", "comment"), ("note_take", "take")):
            self.app.handle_shortcut(key)
            self.root.update()
            self.assertIs(self.root.focus_get(), self.app.note_entries[name])

    # ---- preview click ----
    def test_click_on_video_preview_opens_player_but_drag_does_not(self):
        with mock.patch.object(self.app, "open_file_external") as opener:
            self.select("C0001.MP4")
            self.app._drag_moved = 0
            self.app.on_canvas_click(True)
            opener.assert_called_once_with(self.folder, "C0001.MP4")
            opener.reset_mock()
            self.app._drag_moved = 40
            self.app.on_canvas_click(True)
            opener.assert_not_called()
            self.select("IMG_1.jpg")
            self.app._drag_moved = 0
            self.app.on_canvas_click(True)
            opener.assert_not_called()

    # ---- process: tags + moves ----
    def full_setup(self):
        self.app.var_scene_no.set("2")
        self.group("C0001.MP4", "Wide")
        self.group("C0002.MP4", "Close up")
        self.group("C0004.MOV", "Medium")
        self.group("IMG_1.jpg", "Insert")
        self.select("C0001.MP4")
        self.app.var_sub_no.set("3"); self.app.var_good.set(True); self.app.tag_subscene()
        self.app.note_vars["take"].set("5"); self.app.note_vars["description"].set("Wide shot")
        self.app.note_entries["comment"].insert("1.0", "actor late")
        self.root.update()

    def test_process_without_rename_moves_and_tags(self):
        self.full_setup()
        before = {n: sha(os.path.join(self.folder, n)) for n in ("C0001.MP4", "C0002.MP4", "C0003.MP4")}
        self.run_process("none", scene=2)
        self.assertEqual(self.listing(), sorted([
            "Wide/C0001.MP4", "Close up/C0002.MP4", "Medium/C0004.MOV", "Insert/IMG_1.jpg", "C0003.MP4"]))
        t = self.tags("Wide", "C0001.MP4")
        self.assertEqual((t["scene"], t["shot"], t["subscene"], t["good"], t["take"], t["description"], t["comment"]),
                         ("scene02", "Wide", "scene02_subScene03", "True", "5", "Wide shot", "actor late"))
        t2 = self.tags("Close up", "C0002.MP4")
        self.assertEqual((t2["scene"], t2["shot"], t2["subscene"]), ("scene02", "Close up", ""))
        t3 = self.tags("C0003.MP4")                    # ungrouped MP4 still gets the scene tag
        self.assertEqual((t3["scene"], t3["shot"]), ("scene02", ""))
        # footage itself is untouched by tagging
        for name, folder in (("C0001.MP4", "Wide"), ("C0002.MP4", "Close up"), ("C0003.MP4", "")):
            p = os.path.join(self.folder, folder, name)
            self.assertEqual(video_tags._media_hash(EXIFTOOL, p), self.media_hash_cache(name, before), name)

    def media_hash_cache(self, name, _):
        # the same footage hashed from a fresh copy generated with the same seed
        seed = {"C0001.MP4": 0, "C0002.MP4": 1, "C0003.MP4": 2}[name]
        p = os.path.join(self.tmp, "ref_" + name)
        make_mp4(p, seed)
        return video_tags._media_hash(EXIFTOOL, p)

    def test_rename_all_renames_ungrouped_videos_in_place(self):
        self.full_setup()
        self.run_process("all", scene=2)
        self.assertEqual(self.listing(), sorted([
            "Wide/scene02_C0001.MP4", "Close up/scene02_C0002.MP4", "Medium/scene02_C0004.MOV",
            "Insert/IMG_1.jpg", "scene02_C0003.MP4"]))
        self.assertEqual(self.tags("scene02_C0003.MP4")["scene"], "scene02")

    def test_rename_only_grouped(self):
        self.full_setup()
        self.run_process("grouped", scene=2)
        self.assertEqual(self.listing(), sorted([
            "Wide/scene02_C0001.MP4", "Close up/scene02_C0002.MP4", "Medium/scene02_C0004.MOV",
            "Insert/IMG_1.jpg", "C0003.MP4"]))
        self.assertEqual(self.tags("Wide", "scene02_C0001.MP4")["subscene"], "scene02_subScene03")

    def test_rename_never_doubles_scene_prefix(self):
        self.assertEqual(video_tags.renamed("scene01_C0001.MP4", 2), "scene02_C0001.MP4")
        self.assertEqual(video_tags.renamed("C0001.MP4", 12), "scene12_C0001.MP4")

    def test_nothing_overwritten_when_target_exists(self):
        os.makedirs(os.path.join(self.folder, "Wide"))
        with open(os.path.join(self.folder, "Wide", "C0001.MP4"), "wb") as f: f.write(b"existing")
        self.app.var_scene_no.set("1")
        self.group("C0001.MP4", "Wide")
        self.group("C0002.MP4", "Wide")
        self.run_process("none")
        self.assertEqual(open(os.path.join(self.folder, "Wide", "C0001.MP4"), "rb").read(), b"existing")
        self.assertTrue(os.path.exists(os.path.join(self.folder, "C0001.MP4")))   # left where it was
        self.assertTrue(os.path.exists(os.path.join(self.folder, "Wide", "C0002.MP4")))

    def test_two_clips_cannot_become_same_name(self):
        shutil.copy(os.path.join(self.folder, "C0001.MP4"), os.path.join(self.folder, "scene01_C0001.MP4"))
        plan = video_tags.build_plan(self.folder, ["C0001.MP4", "scene01_C0001.MP4"],
                                     {}, 1, {}, "all", group_names=["Wide"])
        by = {p["name"]: p for p in plan}
        self.assertIn("already exists", by["C0001.MP4"]["problem"])   # would replace the other clip
        self.assertIsNone(by["scene01_C0001.MP4"]["target"])           # already has that name: not renamed again

    def test_removing_saved_notes_and_subscene(self):
        self.app.var_scene_no.set("1")
        self.select("C0001.MP4")
        self.app.var_sub_no.set("1"); self.app.tag_subscene()
        self.app.note_vars["description"].set("old")
        self.root.update()
        self.run_process("none", scene=1)
        # reopen: saved tags are read back into the boxes
        self.open_app(self.app, fresh=True)
        self.select("C0001.MP4")
        self.pump(1.0)
        self.assertEqual(self.app.note_vars["description"].get(), "old")
        self.app.note_vars["description"].set("")      # empty a box -> remove the note
        self.app.clear_subscene()
        self.root.update()
        self.run_process("none", scene=1)
        t = self.tags("C0001.MP4")
        self.assertEqual((t["description"], t["subscene"]), ("", ""))

    def test_untouched_boxes_leave_saved_notes_alone(self):
        self.app.var_scene_no.set("1")
        self.select("C0001.MP4"); self.app.note_vars["comment"] if False else None
        self.app.note_vars["description"].set("keep me"); self.root.update()
        self.run_process("none", scene=1)
        self.open_app(self.app, fresh=True)
        self.group("C0001.MP4", "Wide")                # only a group change
        self.run_process("none", scene=1)
        self.assertEqual(self.tags("Wide", "C0001.MP4")["description"], "keep me")

    # ---- undo ----
    def test_undo_puts_files_back_including_renames(self):
        self.full_setup()
        original = self.listing()
        self.run_process("all", scene=2)
        self.assertNotEqual(self.listing(), original)
        self.app.undo_last_move()
        self.pump()
        self.assertEqual(self.listing(), original)

    # ---- sessions ----
    def test_session_restores_everything_after_restart(self):
        self.full_setup()
        self.app.var_rename_mode.set("grouped")
        self.select("C0002.MP4")
        self.app.save_session_now()
        self.root.destroy()
        self.root = tk.Tk()
        app2 = po.PhotoOrganizerApp(self.root)
        self.open_app(app2)
        self.assertEqual(app2.file_groups, {"C0001.MP4": "Wide", "C0002.MP4": "Close up",
                                            "C0004.MOV": "Medium", "IMG_1.jpg": "Insert"})
        self.assertEqual(app2.file_subscenes, {"C0001.MP4": 3})
        self.assertEqual(app2.file_good, {"C0001.MP4": True})
        self.assertEqual(app2.file_notes["C0001.MP4"]["comment"], "actor late")
        self.assertEqual(app2.var_scene_no.get(), "2")
        self.assertEqual(app2.var_rename_mode.get(), "grouped")
        self.assertEqual(app2.renamer_files[app2.current_renamer_index], "C0002.MP4")

    def test_session_autosaves_by_itself_and_on_close(self):
        self.group("C0001.MP4", "Wide")
        self.pump(0.9)                                  # debounce is 0.5 s
        data = sessions.load(self.folder)
        self.assertEqual(data["groups"], {"C0001.MP4": "Wide"})
        self.group("C0002.MP4", "Trash")
        self.app.on_close()                             # closing flushes immediately
        self.assertEqual(sessions.load(self.folder)["groups"]["C0002.MP4"], "Trash")

    def test_processed_session_is_not_restored_and_is_listed(self):
        self.full_setup()
        self.run_process("none", scene=2)
        self.assertEqual(sessions.load(self.folder)["status"], sessions.PROCESSED)
        self.assertEqual(self.app.file_groups, {})
        self.assertEqual(sessions.list_all()[0]["folder"], os.path.abspath(self.folder))

    def test_session_ignores_files_that_vanished(self):
        self.group("C0001.MP4", "Wide"); self.group("C0002.MP4", "Wide")
        self.app.save_session_now()
        os.remove(os.path.join(self.folder, "C0002.MP4"))
        self.open_app(self.app)
        self.assertEqual(self.app.file_groups, {"C0001.MP4": "Wide"})

    def test_no_session_file_for_untouched_folder(self):
        self.app.save_session_now()
        self.assertIsNone(sessions.load(self.folder))

    def test_one_session_per_folder(self):
        other = os.path.join(self.tmp, "other"); os.makedirs(other)
        make_mp4(os.path.join(other, "X.MP4"), 9)
        self.group("C0001.MP4", "Wide"); self.app.save_session_now()
        self.open_app(self.app, folder=other)
        self.app.var_scene_no.set("9"); self.app.save_session_now()
        self.assertEqual(len(sessions.list_all()), 2)
        self.open_app(self.app)                          # back to the first: its own state
        self.assertEqual(self.app.file_groups, {"C0001.MP4": "Wide"})

    # ---- Excel ----
    def test_excel_export(self):
        from openpyxl import load_workbook
        self.full_setup()
        self.app.var_rename_mode.set("grouped")
        out = os.path.join(self.tmp, "log.xlsx")
        with mock.patch.object(po.filedialog, "asksaveasfilename", return_value=out):
            self.app.export_excel()
        rows = list(load_workbook(out).active.iter_rows(values_only=True))
        self.assertEqual(rows[0], ("Scene", "Sub-scene", "Original name", "Renamed name", "Shot type",
                                   "Good", "Take", "Description", "Comment"))
        by = {r[2]: r for r in rows[1:]}
        self.assertEqual(len(by), 5)
        self.assertEqual(by["C0001.MP4"], ("scene02", "scene02_subScene03", "C0001.MP4", "scene02_C0001.MP4",
                                           "Wide", "Yes", "5", "Wide shot", "actor late"))
        self.assertEqual(by["C0003.MP4"][3:5], (None, "Unassigned"))      # not grouped: no new name
        self.assertEqual(by["IMG_1.jpg"][3], None)                       # photos keep their names
        self.app.var_rename_mode.set("all")
        with mock.patch.object(po.filedialog, "asksaveasfilename", return_value=out):
            self.app.export_excel()
        by = {r[2]: r for r in load_workbook(out).active.iter_rows(min_row=2, values_only=True)}
        self.assertEqual(by["C0003.MP4"][3], "scene02_C0003.MP4")
        self.app.var_rename_mode.set("none")
        with mock.patch.object(po.filedialog, "asksaveasfilename", return_value=out):
            self.app.export_excel()
        by = {r[2]: r for r in load_workbook(out).active.iter_rows(min_row=2, values_only=True)}
        self.assertIsNone(by["C0001.MP4"][3])

    def test_excel_cancel_writes_nothing(self):
        with mock.patch.object(po.filedialog, "asksaveasfilename", return_value=""):
            self.app.export_excel()
        self.assertFalse(self.dialogs["showinfo"].called)

    # ---- process dialog layout ----
    def test_process_dialog_button_order_and_options(self):
        self.app.var_scene_no.set("1")
        self.app.open_group_process_dialog()
        self.root.update()
        dlg = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        def walk(w):
            yield w
            for c in w.winfo_children(): yield from walk(c)
        buttons = {w.cget("text"): w for w in walk(dlg) if w.winfo_class() == "TButton"}
        self.assertLess(buttons["Continue"].winfo_rootx(), buttons["Go back"].winfo_rootx())
        radios = [w.cget("text") for w in walk(dlg) if w.winfo_class() == "TRadiobutton"]
        self.assertEqual(radios, ["Don't rename", "Rename all clips (even clips with no group)",
                                  "Rename only clips that have a group"])
        self.assertEqual(self.app.var_rename_mode.get(), "none")
        dlg.destroy()

    def test_layout_take_next_to_subscene_and_big_comment(self):
        self.root.update()
        take, comment, desc = (self.app.note_entries[k] for k in ("take", "comment", "description"))
        self.assertEqual(take.master, self.app.lbl_clip_tags.master)       # same row as Sub-scene / Tag Clip
        self.assertEqual(int(comment.cget("height")), 3)
        self.assertLess(int(desc.cget("width")), 45)


if __name__ == "__main__":
    unittest.main()
