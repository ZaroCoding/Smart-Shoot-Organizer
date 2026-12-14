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
import excel_import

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
        for base, dirs, names in os.walk(self.folder):
            if sessions.FOLDER_DIR in dirs: dirs.remove(sessions.FOLDER_DIR)   # the app's own hidden log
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

    # ---- sub-scene / take counters and Good: saved at once ----
    def test_good_saves_at_once_and_ctrl_g_toggles(self):
        self.select("C0001.MP4")
        self.app.handle_shortcut("good")           # Ctrl+G
        self.assertIs(self.app.file_good["C0001.MP4"], True)
        self.assertTrue(self.app.var_good.get())
        self.app.handle_shortcut("good")
        self.assertNotIn("C0001.MP4", self.app.file_good)   # back to what the file holds
        self.select("IMG_1.jpg")
        self.app.handle_shortcut("good")           # photos cannot hold Good
        self.assertNotIn("IMG_1.jpg", self.app.file_good)
        self.assertEqual(str(self.app.good_check.cget("state")), "disabled")

    def test_subscene_counter_tags_on_change(self):
        self.select("C0001.MP4")
        self.assertEqual(self.app.var_sub_no.get(), "")             # starts empty: no tag
        self.app.var_sub_no.set("4")
        self.assertEqual(self.app.file_subscenes["C0001.MP4"], 4)
        self.select("C0002.MP4")
        self.assertEqual(self.app.var_sub_no.get(), "")             # nothing carried over
        self.assertNotIn("C0002.MP4", self.app.file_subscenes)
        self.select("C0001.MP4")
        self.assertEqual(self.app.var_sub_no.get(), "4")
        self.app.var_sub_no.set("")
        self.assertNotIn("C0001.MP4", self.app.file_subscenes)      # file had none: nothing to do

    def test_counter_up_down_and_empty(self):
        for box, var in ((self.app.sub_entry, self.app.var_sub_no),
                         (self.app.note_entries["take"], self.app.note_vars["take"])):
            self.select("C0001.MP4")
            self.app.step_counter(box, var, -1); self.assertEqual(var.get(), "")   # down on empty: stays empty
            self.app.step_counter(box, var, 1); self.assertEqual(var.get(), "1")
            self.app.step_counter(box, var, 1); self.assertEqual(var.get(), "2")
            self.app.step_counter(box, var, -1); self.app.step_counter(box, var, -1)
            self.assertEqual(var.get(), "")                                         # 1 then down = empty
            var.set("998"); self.app.step_counter(box, var, 1); self.app.step_counter(box, var, 1)
            self.assertEqual(var.get(), "999")
            self.app.empty_counter(box, var); self.assertEqual(var.get(), "")       # Backspace / Delete
        self.assertNotIn("C0001.MP4", self.app.file_subscenes)
        self.assertNotIn("take", self.app.file_notes.get("C0001.MP4", {}))

    def test_counter_keys_and_typing_rules(self):
        self.select("C0001.MP4")
        box = self.app.sub_entry
        box.focus_force(); self.root.update()
        box.event_generate("<<Increment>>"); box.event_generate("<<Increment>>")
        self.assertEqual(self.app.var_sub_no.get(), "2")
        box.event_generate("<<Decrement>>")
        self.assertEqual(self.app.var_sub_no.get(), "1")
        box.event_generate("<<Decrement>>")
        self.assertEqual(self.app.var_sub_no.get(), "")
        for text, ok in (("", True), ("7", True), ("999", True), ("0", False), ("1000", False),
                         ("abc", False), ("07", False)):
            self.assertEqual(self.app.counter_text_ok(text), ok, text)

    def test_counters_disabled_for_non_mp4(self):
        self.select("IMG_1.jpg")
        self.assertEqual(str(self.app.sub_entry.cget("state")), "disabled")
        self.app.step_counter(self.app.sub_entry, self.app.var_sub_no, 1)
        self.assertNotIn("IMG_1.jpg", self.app.file_subscenes)

    def test_no_tag_clip_or_clear_buttons(self):
        def walk(w):
            yield w
            for c in w.winfo_children(): yield from walk(c)
        texts = [w.cget("text") for w in walk(self.app.tab_renamer) if w.winfo_class() == "TButton"]
        self.assertFalse([t for t in texts if "Tag Clip" in t or t == "Clear"])
        self.assertIn("Import from Excel...", texts)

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
        for key, name in (("note_description", "description"), ("note_comment", "comment"), ("note_take", "take"),
                          ("note_subscene", "subscene")):
            self.app.handle_shortcut(key)
            self.root.update()
            self.assertIs(self.root.focus_get(), self.app.jump_boxes[name])

    # ---- preview click ----
    def test_click_on_video_preview_opens_player_but_drag_does_not(self):
        with mock.patch.object(self.app, "open_file_external") as opener:
            self.select("C0001.MP4")
            self.app._drag_moved = 0
            self.app.on_canvas_click()
            opener.assert_called_once_with(self.folder, "C0001.MP4")
            opener.reset_mock()
            self.app._drag_moved = 40
            self.app.on_canvas_click()
            opener.assert_not_called()
            self.select("IMG_1.jpg")
            self.app._drag_moved = 0
            self.app.on_canvas_click()
            opener.assert_not_called()

    # ---- process: tags + moves ----
    def full_setup(self):
        self.app.var_scene_no.set("2")
        self.group("C0001.MP4", "Wide")
        self.group("C0002.MP4", "Close up")
        self.group("C0004.MOV", "Medium")
        self.group("IMG_1.jpg", "Insert")
        self.select("C0001.MP4")
        self.app.var_sub_no.set("3"); self.app.toggle_good()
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
        self.app.var_sub_no.set("1")
        self.app.note_vars["description"].set("old")
        self.root.update()
        self.run_process("none", scene=1)
        # reopen: saved tags are read back into the boxes
        self.open_app(self.app, fresh=True)
        self.select("C0001.MP4")
        self.pump(1.0)
        self.assertEqual(self.app.note_vars["description"].get(), "old")
        self.app.note_vars["description"].set("")      # empty a box -> remove the note
        self.app.empty_counter(self.app.sub_entry, self.app.var_sub_no)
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

    # ---- folder log and recovery after errors ----
    def test_session_is_kept_inside_the_footage_folder(self):
        self.group("C0001.MP4", "Wide")
        self.app.save_session_now()
        inside = sessions.folder_path(self.folder)
        self.assertTrue(os.path.isfile(inside))
        # the profile copy is lost: the folder copy alone brings everything back
        for name in os.listdir(sessions.SESSIONS_DIR): os.remove(os.path.join(sessions.SESSIONS_DIR, name))
        self.app.file_groups = {}
        self.open_app(self.app)
        self.assertEqual(self.app.file_groups, {"C0001.MP4": "Wide"})

    def test_newer_copy_wins(self):
        self.group("C0001.MP4", "Wide"); self.app.save_session_now()
        with mock.patch.object(sessions, "_make_hidden_dir", side_effect=OSError("read-only")):
            self.group("C0001.MP4", "Trash"); self.app.save_session_now()   # only the profile copy is written
        self.open_app(self.app)
        self.assertEqual(self.app.file_groups, {"C0001.MP4": "Trash"})

    def failing_write(self, bad_names):
        real = video_tags.write_tags
        def write(exiftool, path, tags):
            if os.path.basename(path) in bad_names:
                raise PermissionError(5, "Access is denied", path)
            return real(exiftool, path, tags)
        return mock.patch.object(video_tags, "write_tags", side_effect=write)

    def test_failed_clips_keep_their_settings_and_retry(self):
        self.full_setup()
        with self.failing_write({"C0001.MP4"}):
            self.run_process("none", scene=2)
        # the clip that failed is still there with everything set; the others are done and dropped
        self.assertIn("C0001.MP4", self.app.renamer_files)
        self.assertEqual(self.app.file_groups, {"C0001.MP4": "Wide"})
        self.assertEqual(self.app.file_subscenes, {"C0001.MP4": 3})
        self.assertEqual(self.app.file_good, {"C0001.MP4": True})
        self.assertEqual(self.app.file_notes["C0001.MP4"]["comment"], "actor late")
        self.assertEqual(self.app.var_scene_no.get(), "2")
        data = sessions.load(self.folder)
        self.assertEqual(data["status"], sessions.ACTIVE)
        # also after a restart
        self.app.file_groups = {}
        self.open_app(self.app)
        self.assertEqual(self.app.file_groups, {"C0001.MP4": "Wide"})
        # the log names the failure
        log = open(sessions.log_path(self.folder), encoding="utf-8").read()
        self.assertIn("FAILED  C0001.MP4", log)
        self.assertIn("Access is denied", log)
        self.assertIn("OK      C0002.MP4", log)
        # press PROCESS again once the problem is gone
        self.dialogs["showinfo"].reset_mock()
        self.run_process("none", scene=2)
        self.assertIn("Wide/C0001.MP4", self.listing())
        t = self.tags("Wide", "C0001.MP4")
        self.assertEqual((t["subscene"], t["good"], t["comment"]), ("scene02_subScene03", "True", "actor late"))
        self.assertEqual(sessions.load(self.folder)["status"], sessions.PROCESSED)

    def test_failure_message_points_to_the_log(self):
        self.full_setup()
        with self.failing_write({"C0001.MP4"}):
            self.app.var_rename_mode.set("none")
            dlg = tk.Toplevel(self.root)
            self.app.process_groups(2, "none", dlg)
            for _ in range(600):
                self.root.update()
                if self.dialogs["showwarning"].called: break
                import time; time.sleep(0.05)
        message = self.dialogs["showwarning"].call_args[0][1]
        self.assertIn("press PROCESS again", message)
        self.assertIn(sessions.log_path(self.folder), message)

    # ---- Excel import ----
    def export_to(self, name="log.xlsx"):
        out = os.path.join(self.tmp, name)
        with mock.patch.object(po.filedialog, "asksaveasfilename", return_value=out):
            self.app.export_excel()
        return out

    def edit_sheet(self, path, change):
        from openpyxl import load_workbook
        book = load_workbook(path)
        change(book.active)
        book.save(path)

    def read_sheet(self, path):
        result = excel_import.read(path, self.app.renamer_files)
        self.app.check_import_groups(result)
        return result

    def test_import_restores_an_export(self):
        self.full_setup()
        out = self.export_to()
        self.app.file_groups, self.app.file_subscenes, self.app.file_good, self.app.file_notes = {}, {}, {}, {}
        self.app.var_scene_no.set("")
        changed = self.app.apply_import(self.read_sheet(out), "fill")
        self.assertEqual(changed, 4)
        self.assertEqual(self.app.file_groups, {"C0001.MP4": "Wide", "C0002.MP4": "Close up",
                                                "C0004.MOV": "Medium", "IMG_1.jpg": "Insert"})
        self.assertEqual(self.app.file_subscenes, {"C0001.MP4": 3})
        self.assertEqual(self.app.file_good, {"C0001.MP4": True})
        self.assertEqual(self.app.file_notes["C0001.MP4"], {"take": "5", "description": "Wide shot",
                                                            "comment": "actor late"})
        self.assertEqual(self.app.var_scene_no.get(), "2")
        self.assertEqual(sessions.load(self.folder)["groups"]["C0002.MP4"], "Close up")   # saved at once

    def test_import_three_modes(self):
        self.full_setup()
        out = self.export_to()
        def change(sheet):
            for row in sheet.iter_rows(min_row=2):
                if row[2].value == "C0001.MP4": row[7].value = "From Excel"; row[4].value = "Medium"
                if row[2].value == "C0003.MP4": row[4].value = "BTS"; row[7].value = "new clip"
        self.edit_sheet(out, change)
        self.app.note_vars["description"].set("")        # C0001 description now empty here
        self.root.update()
        result = self.read_sheet(out)
        # Keep my saved work: only C0003 (nothing saved) changes
        changes, _ = self.app.import_changes(result, "keep")
        self.assertEqual(set(changes), {"C0003.MP4"})
        # Fill the gaps: C0001 keeps Wide but gets the description
        changes, _ = self.app.import_changes(result, "fill")
        self.assertEqual(changes["C0001.MP4"], {"description": "From Excel"})
        # Excel wins: C0001 becomes Medium too
        changes, _ = self.app.import_changes(result, "excel")
        self.assertEqual(changes["C0001.MP4"], {"group": "Medium", "description": "From Excel"})
        self.app.apply_import(result, "excel")
        self.assertEqual(self.app.file_groups["C0001.MP4"], "Medium")
        self.assertEqual(self.app.file_groups["C0003.MP4"], "BTS")

    def test_import_names_missing_columns(self):
        out = self.export_to()
        self.edit_sheet(out, lambda sheet: (sheet.delete_cols(7), sheet.delete_cols(1)))   # Take, Scene
        with self.assertRaises(excel_import.SheetError) as caught:
            excel_import.read(out, self.app.renamer_files)
        self.assertIn("Scene", str(caught.exception))
        self.assertIn("Take", str(caught.exception))
        with mock.patch.object(po.filedialog, "askopenfilename", return_value=out):
            self.app.import_excel()
        self.assertIn("Take", self.dialogs["showerror"].call_args[0][1])

    def test_import_columns_in_any_order_and_renamed_names_match(self):
        from openpyxl import Workbook
        out = os.path.join(self.tmp, "mine.xlsx")
        book = Workbook(); sheet = book.active
        sheet.append(["Comment", "Take", "Good", "Shot type", "Renamed name", "Original name",
                      "Sub-scene", "Scene", "Description", "Extra"])
        sheet.append(["c", 4, "Yes", "wide", "", "C0001.MP4", "scene03_subScene02", "scene03", "d", "x"])
        sheet.append([None, None, None, "Close up", "scene03_C0002.MP4", "gone.MP4", None, "scene03", None, None])
        sheet.append([None, "abc", "maybe", "Drone", "", "C0003.MP4", "x", "", None, None])
        sheet.append([None, None, None, "Wide", "", "NOPE.MP4", None, "", None, None])
        book.save(out)
        files = self.app.renamer_files + ["scene03_C0002.MP4"]
        result = excel_import.read(out, files)
        self.assertEqual(result["scene"], 3)
        self.assertEqual(result["clips"]["C0001.MP4"], {"group": "wide", "subscene": 2, "good": True, "take": 4,
                                                        "description": "d", "comment": "c"})
        self.assertEqual(result["clips"]["scene03_C0002.MP4"], {"group": "Close up"})   # matched by renamed name
        self.assertEqual(result["clips"]["C0003.MP4"], {"group": "Drone"})              # bad cells left out
        self.assertEqual(len(result["problems"]), 3)
        self.assertEqual(result["unmatched"], [(5, "NOPE.MP4")])
        self.app.check_import_groups(result)
        self.assertEqual(result["new_groups"], ["Drone"])
        self.app.apply_import(result, "excel")
        self.assertEqual(self.app.file_groups["C0001.MP4"], "Wide")     # matched the built-in group
        self.assertIn("Drone", self.app.groups.names())                 # unknown shot type: new group
        self.assertEqual(self.app.file_groups["C0003.MP4"], "Drone")

    def test_import_refuses_mixed_scenes(self):
        out = self.export_to()
        self.edit_sheet(out, lambda sheet: (setattr(sheet["A2"], "value", "scene01"),
                                            setattr(sheet["A3"], "value", "scene04")))
        with self.assertRaises(excel_import.SheetError) as caught:
            excel_import.read(out, self.app.renamer_files)
        self.assertIn("scene04", str(caught.exception))

    def test_import_dialog_offers_three_modes(self):
        out = self.export_to()
        with mock.patch.object(po.filedialog, "askopenfilename", return_value=out):
            self.app.import_excel()
        self.root.update()
        dlg = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        def walk(w):
            yield w
            for c in w.winfo_children(): yield from walk(c)
        radios = [w.cget("text").split(":")[0] for w in walk(dlg) if w.winfo_class() == "TRadiobutton"]
        self.assertEqual(radios, ["Excel wins", "Keep my saved work", "Fill the gaps"])
        dlg.destroy()

    def test_only_organizer_and_help_tabs(self):
        tabs = [self.app.notebook.tab(t, "text") for t in self.app.notebook.tabs()]
        self.assertEqual(tabs, ["Organizer", "Help"])
        self.assertEqual(self.root.title().split(" v")[0], "Smart Footage Organizer")
        self.assertNotIn("Musaib", self.root.title())
        help_text = self.app.help_text.get("1.0", "end")
        self.assertIn("Idea by Musaib Bin Bashir", help_text)
        self.assertIn("WinError 5", help_text)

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
