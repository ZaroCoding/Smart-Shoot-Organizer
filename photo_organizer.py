import tkinter as tk
from tkinter import filedialog, messagebox, ttk, simpledialog, colorchooser
import tkinter.font as tkfont
import os
import shutil
import threading
import sys
import subprocess
import time
import re
import queue

import safe_files
import excel_import
import exiftool_setup
import sessions
import shot_groups
import video_tags

# --- Library Checks ---
try:
    from PIL import Image, ImageTk, ImageOps, ImageDraw, ExifTags
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# Optional: OpenCV for video frame extraction
try:
    import cv2
    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False

def read_version():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    try:
        with open(os.path.join(base, "VERSION"), encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


APP_NAME = "Smart Footage Organizer"
APP_VERSION = read_version()
RIBBON_BG = "#e0e0e0"
GROUP_KEYS = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"]  # Ctrl + key picks the group in that position
GROUPS_PER_ROW = 7  # first row = Unassigned + the six built-in groups, so it is no wider than before
NOTE_LABELS = {"description": "Description", "comment": "Comment", "take": "Take"}


class RibbonItem(tk.Frame):
    """One thumbnail in the bottom strip. The selected one is bigger, with a black and white border."""

    def __init__(self, parent, thumb, color, command):
        super().__init__(parent, bg=RIBBON_BG)
        self.white = tk.Frame(self, bg=RIBBON_BG)
        self.color = tk.Frame(self.white, bg=color)
        small = thumb.copy()
        small.thumbnail((80, 60))
        self.small = ImageTk.PhotoImage(small)
        self.big = ImageTk.PhotoImage(thumb)
        self.button = tk.Button(self.color, image=self.small, command=command, relief="flat", bd=0)
        self.mark = tk.Label(self.color, text="\u2713", bg="#178236", fg="white", font=("Arial", 11, "bold"))
        self.mark.bind("<Button-1>", lambda e: command())
        self.selected = None
        self.set_selected(False)

    def set_color(self, color):
        self.color.config(bg=color)

    def set_selected(self, selected):
        if selected == self.selected: return
        self.selected = selected
        edge = 2 if selected else 0
        self.config(bg="black" if selected else RIBBON_BG)
        self.white.config(bg="white" if selected else RIBBON_BG)
        self.button.config(image=self.big if selected else self.small)
        self.white.pack(padx=edge, pady=edge)
        self.color.pack(padx=edge, pady=edge)
        pad = 5 if selected else 3
        self.button.pack(padx=pad, pady=pad)

    def set_good(self, good):
        if good: self.mark.place(in_=self.button, relx=1.0, y=0, anchor="ne")
        else: self.mark.place_forget()


class PhotoOrganizerApp:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_NAME + (f" v{APP_VERSION}" if APP_VERSION else ""))
        self.root.geometry("1250x900")

        if not HAS_PIL:
            messagebox.showwarning("Missing Library", "Pillow is required.\nRun: pip install Pillow")

        self.set_window_icon()

        # --- State Data ---
        self.vlc_path = self.find_vlc()
        
        # Smart Renamer Data
        self.renamer_source_dir = ""
        self.renamer_files = []
        self.file_groups = {} # {filename: "Wide"}
        self.current_renamer_index = -1
        self.file_subscenes = {}  # {filename: sub-scene number, 0 = remove}
        self.file_good = {}       # {filename: True / False} changed since loading
        self.file_notes = {}      # {filename: {"description" / "comment" / "take": text}} changed since loading
        self.filling_notes = False
        self.groups = shot_groups.GroupList()
        self.journal = safe_files.Journal()
        self.saved_tags = {}      # tags already inside the files
        self.renamer_generation = 0
        self.tagging_busy = False
        self.exiftool_path = video_tags.find_exiftool()
        self.exiftool_asked = False   # offer the download once per run when a folder is opened
        self.exiftool_busy = False
        self.var_rename_mode = tk.StringVar(value="none")  # none / all / grouped
        self.session_ready = False   # off while a folder is loading, so a half-loaded state is never saved
        self.save_job = None
        self._drag_moved = 0
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        
        # Shared/Canvas State
        self.pil_image_raw = None     
        self.img_scale = 1.0
        self.img_pos_x = 0
        self.img_pos_y = 0
        
        # Ribbon Data
        self.thumb_cache_renamer = {}
        self.ribbon_widgets_renamer = {}

        # --- UI Layout ---
        f_undo = ttk.Frame(root)
        f_undo.pack(side="bottom", fill="x", padx=10, pady=(0, 6))
        ttk.Button(f_undo, text="Undo Last Move", command=self.undo_last_move).pack(side="right")
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, padx=10, pady=10)

        self.ext_imgs = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tiff"}
        self.ext_vids = set(video_tags.VIDEO_EXTS)

        self.tab_renamer = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_renamer, text="Organizer")
        self.init_smart_rename_tab()

        self.tab_help = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_help, text="Help")
        self.init_help_tab()

        self.root.after(400, self.startup_sessions)

        if not HAS_CV2:
            ttk.Label(root, text="Warning: OpenCV (cv2) not found. Video thumbnails will be placeholders.", foreground="red").pack(pady=2)

    def set_window_icon(self):
        try:
            if getattr(sys, 'frozen', False):
                base_path = sys._MEIPASS
            else:
                base_path = os.path.dirname(os.path.abspath(__file__))

            if os.name == 'nt':
                icon_path = os.path.join(base_path, "app_icon.ico")
                if os.path.exists(icon_path):
                    self.root.iconbitmap(icon_path)
            else:
                icon_path = os.path.join(base_path, "app_icon.png")
                if os.path.exists(icon_path):
                    img = tk.PhotoImage(file=icon_path)
                    self.root.iconphoto(True, img)
        except Exception:
            pass

    def find_vlc(self):
        paths = []
        if sys.platform == 'win32':
            paths = [r"C:\Program Files\VideoLAN\VLC\vlc.exe", r"C:\Program Files (x86)\VideoLAN\VLC\vlc.exe"]
        elif sys.platform == 'darwin':
            paths = ["/Applications/VLC.app/Contents/MacOS/VLC"]
        for p in paths:
            if os.path.exists(p): return p
        return shutil.which("vlc")

    # ==========================================
    #           TAB 2: SMART RENAMER
    # ==========================================
    def init_smart_rename_tab(self):
        # 1. Top Controls
        top_frame = ttk.LabelFrame(self.tab_renamer, text="Configuration")
        top_frame.pack(fill="x", padx=10, pady=5)
        
        ttk.Button(top_frame, text="Select Source Folder", command=self.load_images_renamer).pack(side="left", padx=5, pady=5)
        ttk.Button(top_frame, text="Sessions...", command=self.show_sessions_dialog).pack(side="left", padx=5, pady=5)
        self.btn_import = ttk.Button(top_frame, text="Import from Excel...", command=self.import_excel, state="disabled")
        self.btn_import.pack(side="left", padx=5, pady=5)
        self.lbl_renamer_source = ttk.Label(top_frame, text="No source selected", foreground="gray")
        self.lbl_renamer_source.pack(side="left", padx=10)

        # 2. Main Canvas
        self.renamer_canvas_container = tk.Frame(self.tab_renamer, bg="#222")
        self.renamer_canvas_container.pack(fill="both", expand=True, padx=10)
        
        # height=1: the preview takes whatever room is left, so the controls below are never pushed off a small screen.
        self.renamer_canvas = tk.Canvas(self.renamer_canvas_container, bg="#222", highlightthickness=0, height=1)
        self.renamer_canvas.pack(fill="both", expand=True)

        # 3. Ribbon
        r_frame = ttk.Frame(self.tab_renamer, height=110)
        r_frame.pack(fill="x", padx=10, pady=5)
        
        self.r_scroll = ttk.Scrollbar(r_frame, orient="horizontal")
        self.r_scroll.pack(side="bottom", fill="x")
        
        self.r_canvas = tk.Canvas(r_frame, height=108, bg="#e0e0e0", xscrollcommand=self.r_scroll.set)
        self.r_canvas.pack(side="top", fill="x", expand=True)
        self.r_scroll.config(command=self.r_canvas.xview)
        
        self.r_inner = tk.Frame(self.r_canvas, bg="#e0e0e0")
        self.r_window_id = self.r_canvas.create_window((0,0), window=self.r_inner, anchor="nw")
        self.r_inner.bind("<Configure>", lambda e: self.r_canvas.configure(scrollregion=self.r_canvas.bbox("all")))

        # 4. Scene Tags (sits just above the group row)
        f_tags = ttk.LabelFrame(self.tab_renamer, text="Scene Tags")
        f_tags.pack(fill="x", padx=10)
        ttk.Label(f_tags, text="Scene number:").pack(side="left", padx=(5, 2), pady=5)
        self.var_scene_no = tk.StringVar()
        ttk.Spinbox(f_tags, from_=1, to=999, textvariable=self.var_scene_no, width=5).pack(side="left")
        # Sub-scene and Take are counters: empty = no tag. Every change is kept for that clip straight away.
        validate = (self.root.register(self.counter_text_ok), "%P")
        ttk.Label(f_tags, text="Sub-scene (Ctrl+S):").pack(side="left", padx=(20, 2))
        self.var_sub_no = tk.StringVar()
        self.sub_entry = self.make_counter(f_tags, self.var_sub_no, validate)
        self.var_sub_no.trace_add("write", lambda *a: self.save_subscene())
        self.note_vars = {}
        self.note_entries = {}
        ttk.Label(f_tags, text=NOTE_LABELS["take"] + " (Ctrl+T):").pack(side="left", padx=(20, 2))
        self.note_vars["take"] = tk.StringVar()
        self.note_entries["take"] = self.make_counter(f_tags, self.note_vars["take"], validate)
        self.note_vars["take"].trace_add("write", lambda *a: self.save_note("take"))
        self.var_good = tk.BooleanVar(value=False)
        self.good_check = ttk.Checkbutton(f_tags, text="Good (Ctrl+G)", variable=self.var_good, command=self.save_good)
        self.good_check.pack(side="left", padx=(20, 0))
        self.lbl_clip_tags = ttk.Label(f_tags, text="", foreground="gray")
        self.lbl_clip_tags.pack(side="left", padx=15)
        self.var_scene_no.trace_add("write", lambda *a: (self.update_tag_label(), self.schedule_save()))

        # 4b. Clip notes, written into the MP4 for Premiere Pro
        f_notes = ttk.LabelFrame(self.tab_renamer, text="Clip Notes (MP4)")
        f_notes.pack(fill="x", padx=10, pady=(5, 0))
        ttk.Label(f_notes, text=NOTE_LABELS["description"] + ":").pack(side="left", padx=(10, 2), pady=5)
        self.note_vars["description"] = tk.StringVar()
        self.note_entries["description"] = tk.Entry(f_notes, textvariable=self.note_vars["description"], width=28)
        self.note_entries["description"].pack(side="left")
        self.note_vars["description"].trace_add("write", lambda *a: self.save_note("description"))
        ttk.Label(f_notes, text=NOTE_LABELS["comment"] + ":").pack(side="left", padx=(15, 2), pady=5)
        # The comment box is taller; whatever is typed is saved as one line.
        self.note_entries["comment"] = tk.Text(f_notes, width=60, height=3, wrap="word", undo=True)
        self.note_entries["comment"].pack(side="left", fill="x", expand=True, padx=(0, 10), pady=5)
        self.note_entries["comment"].bind("<<Modified>>", self.on_comment_modified)
        self.jump_boxes = dict(self.note_entries, subscene=self.sub_entry)
        for entry in self.jump_boxes.values():
            # Enter (not in the comment box) or Esc hands the keyboard back to the preview, so arrows and shortcuts work again.
            if not isinstance(entry, tk.Text):
                entry.bind("<Return>", lambda e: self.renamer_canvas.focus_set())
            entry.bind("<Escape>", lambda e: self.renamer_canvas.focus_set())
            # Tk's own Ctrl+D / Ctrl+T editing keys are replaced by the jump shortcuts.
            for key, name in (("d", "description"), ("m", "comment"), ("t", "take"), ("s", "subscene")):
                for k in (key, key.upper()):
                    entry.bind(f"<Control-{k}>", lambda e, n=name: (self.focus_note(n), "break")[1])
        ttk.Style(self.root).configure("Bad.TSpinbox", fieldbackground="#F4B6B6")

        # 5. Bottom Controls
        btm_frame = ttk.Frame(self.tab_renamer)
        btm_frame.pack(fill="x", padx=10, pady=10)
        
        # Navigation
        f_nav = ttk.Frame(btm_frame)
        f_nav.pack(side="left")
        ttk.Button(f_nav, text="< Prev", command=self.prev_image_renamer).pack(side="left")
        ttk.Button(f_nav, text="Open File (P)", command=self.open_current_renamer, width=15).pack(side="left", padx=5)
        self.lbl_renamer_counter = ttk.Label(f_nav, text="0 / 0", width=10, anchor="center")
        self.lbl_renamer_counter.pack(side="left", padx=5)
        ttk.Button(f_nav, text="Next >", command=self.next_image_renamer).pack(side="left")

        # Process Button
        ttk.Button(btm_frame, text="PROCESS...", command=self.open_group_process_dialog).pack(side="right", padx=(20, 0))
        ttk.Button(btm_frame, text="Export as Excel", command=self.export_excel).pack(side="right", padx=(10, 0))

        # Groups
        self.f_groups = ttk.LabelFrame(btm_frame, text="Assign to Group")
        self.f_groups.pack(side="right", padx=10)
        self.var_renamer_group = tk.StringVar(value=shot_groups.UNASSIGNED)
        self.build_group_buttons()

        self.bind_events(self.renamer_canvas)

    def bind_events(self, canvas):
        canvas.bind("<Configure>", self.on_canvas_resize)
        canvas.bind("<MouseWheel>", self.on_zoom)
        canvas.bind("<Button-4>", self.on_zoom)
        canvas.bind("<Button-5>", self.on_zoom)
        canvas.bind("<ButtonPress-1>", self.on_drag_start)
        canvas.bind("<ButtonRelease-1>", lambda e: self.on_canvas_click())
        canvas.bind("<B1-Motion>", self.on_drag_move)
        
        # Shortcuts (Global)
        self.root.bind("<p>", lambda e: self.handle_shortcut('p'))
        self.root.bind("<P>", lambda e: self.handle_shortcut('p'))
        self.root.bind("<Left>", lambda e: self.handle_shortcut('left'))
        self.root.bind("<Right>", lambda e: self.handle_shortcut('right'))
        
        for key, action in (("d", "note_description"), ("m", "note_comment"), ("t", "note_take"),
                            ("s", "note_subscene"), ("g", "good")):
            for k in (key, key.upper()):
                self.root.bind(f"<Control-{k}>", lambda e, a=action: self.handle_shortcut(a))

        # Grouping Shortcuts (Ctrl+1 to Ctrl+9, then Ctrl+0 for the tenth group)
        for key in GROUP_KEYS:
            self.root.bind(f"<Control-Key-{key}>", lambda e, k=key: self.handle_shortcut(k))

    def organizer_showing(self):
        return self.notebook.select() == str(self.tab_renamer)

    def handle_shortcut(self, key):
        # Don't steal arrow keys or "p" while the user is typing in a box.
        if key in ('p', 'left', 'right') and isinstance(self.root.focus_get(), (tk.Entry, ttk.Entry, tk.Text)):
            return
        if not self.organizer_showing(): return
        if key == 'p': self.open_current_renamer()
        elif key == 'left': self.prev_image_renamer()
        elif key == 'right': self.next_image_renamer()
        elif key == 'good': self.toggle_good()
        elif key.startswith('note_'):
            self.focus_note(key[5:])
        elif key in GROUP_KEYS:
            names = self.groups.names()
            index = GROUP_KEYS.index(key)
            if index < len(names):
                self.var_renamer_group.set(names[index])
                self.save_group()

    #           HELP TAB
    HELP_TEXT = """# Smart Footage Organizer
A calm way to tag, group and rename a day's footage for Premiere Pro.

## Quick start
1.  Click [Select Source Folder] and pick one scene's footage (one folder = one scene).
2.  Type the **Scene number**.
3.  Step through the clips with [←] and [→]. For each one, pick a group: [Ctrl] + [1] … [6].
4.  Add a Sub-scene, Take, Good tick, Description or Comment if you like. They save as you go.
5.  Press [PROCESS...], check the summary, choose how to rename, and Continue.

## Shortcuts
[←]  [→]\tPrevious / next clip
[P]\tOpen the clip in your player (VLC if installed)
[Ctrl] + [1] … [6]\tWide, Medium, Close up, Insert, BTS, Trash
[Ctrl] + [7] [8] [9] [0]\tYour first four own groups
[Ctrl] + [G]\tTick or untick Good (saved at once)
[Ctrl] + [S]\tJump to Sub-scene
[Ctrl] + [T]\tJump to Take
[Ctrl] + [D]\tJump to Description
[Ctrl] + [M]\tJump to Comment
[↑]  [↓]\tIn Sub-scene or Take: one up / one down (1 then down = empty)
[Backspace]  [Delete]\tIn Sub-scene or Take: empty the box (removes that tag)
[Enter]  [Esc]\tLeave a box and go back to the clips
Mouse wheel\tZoom the preview;  drag to move it;  click a video to play it

## Every feature
### Groups
- Each clip goes into a group: Wide, Medium, Close up, Insert, BTS or Trash.
- **Edit Groups...** adds your own groups after the six built-in ones. Renaming or deleting a group never touches folders on disk.
- On PROCESS, grouped clips move into a folder named after their group. Clips with no group stay where they are.
### Sub-scene and Take
- Both are counters. Empty means no tag. Typing a number, or pressing [↑], tags the clip at once.
- [↓] on 1 empties the box. [Backspace] or [Delete] empties it too.
- Sub-scene is written as the Log Note, e.g. scene01_subScene03.
### Good, Description and Comment
- Good is saved the moment you tick it, and shows as a green tick on the thumbnail.
- Description and Comment save as you type. The Comment box is bigger and is saved as one line.
- Notes already inside a clip are shown. Empty a box to remove that note.
### Renaming
- In the PROCESS window choose: Don't rename / Rename all clips / Rename only clips that have a group.
- Renaming puts the scene in front: C0001.MP4 becomes scene01_C0001.MP4. Photos keep their names.
### PROCESS
- MP4s get Scene, Shot, Log Note, Good, Take, Description and Comment written inside the file, for Premiere Pro.
- Nothing is deleted or overwritten. Trash is an ordinary folder. XML files are left alone.
- If some clips fail, they keep all their settings. Fix the problem and press PROCESS again: only those clips are done.
### Sessions and the folder log
- Your work is saved as you go, in a hidden **.smartshoot** folder inside the footage folder, and in your user profile as a backup.
- Closed the app or hit an error? Open the same folder (or **Sessions...**) and everything comes back.
- **.smartshoot\\process_log.txt** lists every PROCESS run and import: what was tagged or moved, and what failed and why.
### Excel
- **Export as Excel** saves every clip: scene, sub-scene, names, shot type, Good, take, description, comment.
- **Import from Excel...** reads such a sheet back. It needs all nine exported columns and tells you which are missing.
- Choose how to import: **Excel wins** (filled cells replace your values), **Keep my saved work** (only clips with nothing saved yet), or **Fill the gaps** (Excel fills only empty values).
- Rows are matched by Original name, or Renamed name. Rows that match nothing and cells that cannot be used are listed.
### Undo
- **Undo Last Move** puts moved and renamed files back. Tags stay inside the videos.

## Troubleshooting
- **[WinError 5] Access is denied** while processing: another program has the clip open. Pause OneDrive (or Google Drive / Dropbox) syncing, close Premiere Pro projects using the clips, and close any video player. Then press PROCESS again.
- **ExifTool needed**: the app offers to download it the first time. It is needed to tag MP4s.
- **Take shown in red**: the clip holds a take that is not a whole number from 1 to 999. Fix it before PROCESS.

## Credits
Idea by Musaib Bin Bashir
By TFPS for TFPS  ·  www.tfps.site
Metadata editing by Chand Aalam
"""

    def init_help_tab(self):
        frame = self.tab_help
        families = set(tkfont.families(self.root))
        pick = lambda *names: next((n for n in names if n in families), "TkDefaultFont")
        script = pick("Segoe Script", "Brush Script MT", "Lucida Handwriting", "Apple Chancery", "URW Chancery L")
        body = pick("Segoe UI", "Helvetica Neue", "Helvetica", "Arial")
        ink, accent, paper = "#2b2b2b", "#7a4b1e", "#fbf8f1"

        scrollbar = ttk.Scrollbar(frame)
        scrollbar.pack(side="right", fill="y")
        text = tk.Text(frame, wrap="word", yscrollcommand=scrollbar.set, font=(body, 11), fg=ink, bg=paper,
                       padx=48, pady=28, relief="flat", spacing1=2, spacing3=2, cursor="arrow")
        text.pack(fill="both", expand=True)
        scrollbar.config(command=text.yview)
        text.tag_configure("title", font=(script, 30), foreground=accent, justify="center", spacing3=4)
        text.tag_configure("subtitle", font=(body, 11, "italic"), foreground="#6b6b6b", justify="center", spacing3=18)
        text.tag_configure("h2", font=(script, 20), foreground=accent, spacing1=22, spacing3=8)
        text.tag_configure("h3", font=(body, 12, "bold"), foreground=ink, spacing1=12, spacing3=4)
        text.tag_configure("bullet", lmargin1=14, lmargin2=30)
        text.tag_configure("table", tabs=("260",), lmargin1=14, spacing1=5, spacing3=5)
        text.tag_configure("bold", font=(body, 11, "bold"))
        text.tag_configure("rule", font=(body, 16), foreground="#c9b48f", justify="center", spacing1=14)
        text.tag_configure("credit", font=(script, 14), foreground=accent, justify="center")

        def inline(line, tags):
            # [Key] draws a key-cap, **text** is bold. Line-wide tags also cover the key-caps,
            # so tab stops and margins hold on lines that start with one.
            start = text.index("end-1c")
            for part in re.split(r"(\[[^\]]+\]|\*\*[^*]+\*\*)", line):
                if part.startswith("[") and part.endswith("]"):
                    cap = tk.Label(text, text=part[1:-1], font=(body, 9, "bold"), bg="#ffffff", fg="#333333",
                                   relief="raised", bd=1, padx=5, pady=0)
                    text.window_create("end", window=cap, padx=2, align="center")
                elif part.startswith("**") and part.endswith("**"):
                    text.insert("end", part[2:-2], tags + ("bold",))
                elif part:
                    text.insert("end", part, tags)
            for tag in tags: text.tag_add(tag, start, "end-1c")

        section = None
        for line in self.HELP_TEXT.strip("\n").split("\n"):
            if line.startswith("# "):
                text.insert("end", line[2:] + "\n", ("title",))
            elif line.startswith("## "):
                section = line[3:]
                text.insert("end", "❦\n", ("rule",))
                text.insert("end", section + "\n", ("h2",))
            elif line.startswith("### "):
                text.insert("end", line[4:] + "\n", ("h3",))
            elif line.startswith("- "):
                inline("•  " + line[2:], ("bullet",))
                text.insert("end", "\n", ("bullet",))
            elif section == "Credits" and line:
                text.insert("end", line + "\n", ("credit",))
            elif "\t" in line:
                inline(line, ("table",))
                text.insert("end", "\n", ("table",))
            elif section is None and line:
                text.insert("end", line + "\n", ("subtitle",))
            else:
                inline(line, ("bullet",) if line[:1].isdigit() else ())
                text.insert("end", "\n")
        text.config(state="disabled")
        self.help_text = text

    # ==========================================
    #       SMART RENAMER LOGIC
    # ==========================================
    def load_images_renamer(self):
        folder = filedialog.askdirectory()
        if not folder: return
        self.session_ready = False  # clearing the scene box must not overwrite the old folder's session
        self.var_scene_no.set("")
        self.load_renamer_folder(folder)

    def load_renamer_folder(self, folder, fresh=False):
        """Open a folder. A saved, unprocessed session for it is continued unless `fresh`."""
        self.session_ready = False
        self.cancel_save()
        self.renamer_source_dir = folder
        self.lbl_renamer_source.config(text=folder)

        valid_exts = self.ext_imgs.union(self.ext_vids)
        try:
            files = [f for f in os.listdir(folder)
                     if os.path.splitext(f)[1].lower() in valid_exts and video_tags.TEMP_MARKER not in f
                     and os.path.isfile(os.path.join(folder, f))]
            files.sort()
            self.renamer_files = files
        except Exception as e:
            messagebox.showerror("Error", str(e))
            return

        self.file_groups = {}
        self.file_subscenes = {}
        self.file_good = {}
        self.file_notes = {}
        self.var_good.set(False)
        self.saved_tags = {}
        self.current_renamer_index = 0
        self.ribbon_widgets_renamer = {}
        self.renamer_generation += 1
        resumed = None if fresh else self.restore_session(folder)
        self.session_ready = True
        if resumed: self.lbl_renamer_source.config(text=f"{folder}   (continuing saved session)")
        self.btn_import.config(state="normal" if self.renamer_files else "disabled")

        for w in self.r_inner.winfo_children(): w.destroy()

        if self.renamer_files:
            self.show_image_renamer()
            self.thumb_thread = threading.Thread(target=self.generate_thumbnails_renamer_thread,
                                                 args=(self.renamer_generation,), daemon=True)
            self.thumb_thread.start()
            self.exiftool_path = self.exiftool_path or video_tags.find_exiftool()
            self.load_saved_tags()
            if (not self.exiftool_path and not self.exiftool_asked
                    and any(video_tags.is_taggable(f) for f in self.renamer_files)):
                self.exiftool_asked = True
                self.root.after(600, lambda: self.ensure_exiftool(self.load_saved_tags))
        else:
            self.pil_image_raw = None
            self.lbl_renamer_counter.config(text="0 / 0")
            self.var_renamer_group.set("Unassigned")
            self.lbl_clip_tags.config(text="")
            self.fill_notes()
            self.renamer_canvas.delete("all")
            self.renamer_canvas.create_text(400, 300, text="No Media Found", fill="white")

    def load_saved_tags(self):
        """Read tags already inside the MP4s, without freezing the window."""
        paths = {os.path.join(self.renamer_source_dir, f): f for f in self.renamer_files if video_tags.is_taggable(f)}
        if not paths or not self.exiftool_path: return
        generation = self.renamer_generation
        results = queue.Queue()

        def work():
            try: results.put(video_tags.read_tags(self.exiftool_path, list(paths)))
            except Exception: results.put({})

        def poll():
            if generation != self.renamer_generation: return
            if results.empty():
                self.root.after(100, poll)
                return
            self.saved_tags = {paths[p]: t for p, t in results.get().items()}
            # Pre-fill the scene number if these clips were tagged before.
            scenes = {t["scene"] for t in self.saved_tags.values() if t["scene"]}
            if not self.var_scene_no.get() and len(scenes) == 1:
                number = scenes.pop().replace("scene", "", 1)
                if number.isdigit(): self.var_scene_no.set(str(int(number)))
            for name, item in self.ribbon_widgets_renamer.items():
                item.set_good(self.is_good(name))
            self.update_tag_label()
            self.fill_notes()

        threading.Thread(target=work, daemon=True).start()
        poll()

    # --- Scene / sub-scene tags ---
    def get_number(self, var):
        text = var.get().strip()
        return int(text) if text.isdecimal() and int(text) > 0 else None

    # Sub-scene and Take counters: Up adds one (empty -> 1), Down takes one off (1 -> empty),
    # Backspace / Delete empties the box. Empty means "no tag".
    def make_counter(self, parent, var, validate):
        box = ttk.Spinbox(parent, from_=1, to=999, width=5, textvariable=var,
                          validate="key", validatecommand=validate)
        box.pack(side="left")
        box.bind("<<Increment>>", lambda e: self.step_counter(box, var, 1))
        box.bind("<<Decrement>>", lambda e: self.step_counter(box, var, -1))
        for key in ("<BackSpace>", "<Delete>"):
            box.bind(key, lambda e: self.empty_counter(box, var))
        return box

    @staticmethod
    def counter_text_ok(text):
        return text == "" or re.fullmatch(r"[1-9][0-9]{0,2}", text) is not None

    def step_counter(self, box, var, delta):
        if str(box.cget("state")) != "disabled":
            text = var.get().strip()
            number = int(text) if text.isdecimal() else None
            if delta > 0:
                var.set(str(min((number or 0) + 1, 999)))
            elif number is not None:
                var.set("" if number <= 1 else str(number - 1))
        return "break"

    def empty_counter(self, box, var):
        if str(box.cget("state")) != "disabled":
            var.set("")
        return "break"

    def current_file(self):
        return self.renamer_files[self.current_renamer_index] if self.renamer_files else None

    def saved_subscene(self, fname):
        return video_tags.subscene_number(self.saved_tags.get(fname, {}).get("subscene", ""))

    def subscene_value(self, fname):
        """The sub-scene number this clip will have (None = none)."""
        if fname in self.file_subscenes: return self.file_subscenes[fname] or None
        return self.saved_subscene(fname)

    def set_subscene(self, fname, number):
        """Keep `number` (None = no sub-scene) for this clip. Only a change from what the file holds is kept."""
        if number == self.saved_subscene(fname): self.file_subscenes.pop(fname, None)
        else: self.file_subscenes[fname] = number or 0

    def save_subscene(self):
        if self.filling_notes: return
        fname = self.current_file()
        if not fname or not video_tags.is_taggable(fname): return
        text = self.var_sub_no.get().strip()
        self.set_subscene(fname, int(text) if text.isdecimal() and int(text) > 0 else None)
        self.update_tag_label()
        self.schedule_save()

    def set_good(self, fname, good):
        if good == (self.saved_tags.get(fname, {}).get("good") == "True"): self.file_good.pop(fname, None)
        else: self.file_good[fname] = good
        if fname in self.ribbon_widgets_renamer:
            self.ribbon_widgets_renamer[fname].set_good(good)

    def save_good(self):
        fname = self.current_file()
        if self.filling_notes or not fname or not video_tags.is_taggable(fname): return
        self.set_good(fname, self.var_good.get())
        self.update_tag_label()
        self.schedule_save()

    def toggle_good(self):
        fname = self.current_file()
        if not fname or not video_tags.is_taggable(fname): return
        self.var_good.set(not self.var_good.get())
        self.save_good()

    def is_good(self, fname):
        if fname in self.file_good: return self.file_good[fname]
        return self.saved_tags.get(fname, {}).get("good") == "True"

    def update_tag_label(self):
        fname = self.current_file()
        if not fname:
            self.lbl_clip_tags.config(text="")
            return
        parts = []
        if fname in self.file_subscenes:
            number = self.file_subscenes[fname]
            scene = self.get_number(self.var_scene_no)
            if not number: parts.append("Sub-scene: will be removed")
            elif scene: parts.append("New: " + video_tags.subscene_label(scene, number))
            else: parts.append(f"New: sub-scene {number} (enter scene number)")
        saved = self.saved_tags.get(fname, {})
        in_file = [saved[k] for k in ("scene", "shot", "subscene") if saved.get(k)]
        if saved.get("take"): in_file.append("Take " + saved["take"])
        if saved.get("good") == "True": in_file.append("Good")
        if in_file: parts.append("In file: " + " | ".join(in_file))
        self.lbl_clip_tags.config(text="     ".join(parts))

    def show_image_renamer(self):
        if not self.renamer_files: return
        
        filename = self.renamer_files[self.current_renamer_index]
        self.lbl_renamer_counter.config(text=f"{self.current_renamer_index + 1} / {len(self.renamer_files)}")
        
        grp = self.file_groups.get(filename, "Unassigned")
        self.var_renamer_group.set(grp)
        
        # Highlight Ribbon
        self.highlight_ribbon(self.ribbon_widgets_renamer, filename)
        if filename in self.ribbon_widgets_renamer:
             self.ensure_ribbon_visible(self.ribbon_widgets_renamer[filename], self.r_canvas, self.r_inner)

        self.display_media_on_canvas(self.renamer_canvas, self.renamer_source_dir, filename)
        self.update_tag_label()
        self.fill_notes()
        self.schedule_save()

    def save_group(self):
        if not self.renamer_files: return
        fname = self.renamer_files[self.current_renamer_index]
        grp = self.var_renamer_group.get()
        self.file_groups[fname] = grp
        
        # Update Ribbon Color
        if fname in self.ribbon_widgets_renamer:
            self.ribbon_widgets_renamer[fname].set_color(self.groups.color(grp))
        self.schedule_save()

    def prev_image_renamer(self):
        if self.current_renamer_index > 0:
            self.current_renamer_index -= 1
            self.show_image_renamer()

    def next_image_renamer(self):
        if self.current_renamer_index < len(self.renamer_files) - 1:
            self.current_renamer_index += 1
            self.show_image_renamer()

    def open_current_renamer(self):
        if not self.renamer_files: return
        fname = self.renamer_files[self.current_renamer_index]
        self.open_file_external(self.renamer_source_dir, fname)

    # --- Clip notes: Description, Comment, Take ---
    def note_value(self, fname, key):
        """What the box shows for this clip: the change typed this session, else what is in the file."""
        if key in self.file_notes.get(fname, {}):
            return self.file_notes[fname][key]
        return self.saved_tags.get(fname, {}).get(key, "")

    @staticmethod
    def take_is_valid(text):
        return text == "" or (text.isdecimal() and 1 <= int(text) <= 999)

    def fill_notes(self):
        """Show the current clip's notes. Only MP4s can hold them."""
        fname = self.renamer_files[self.current_renamer_index] if self.renamer_files else None
        taggable = bool(fname) and video_tags.is_taggable(fname)
        self.filling_notes = True
        try:
            for key, entry in self.note_entries.items():
                value = self.note_value(fname, key) if taggable else ""
                entry.config(state="normal")
                if key == "comment":
                    entry.delete("1.0", "end")
                    entry.insert("1.0", value)
                    entry.edit_modified(False)
                else:
                    self.note_vars[key].set(value)
                entry.config(state="normal" if taggable else "disabled")
            sub = self.subscene_value(fname) if taggable else None
            self.sub_entry.config(state="normal")
            self.var_sub_no.set(str(sub) if sub else "")
            self.sub_entry.config(state="normal" if taggable else "disabled")
            self.var_good.set(bool(taggable) and self.is_good(fname))
            self.good_check.config(state="normal" if taggable else "disabled")
        finally:
            self.filling_notes = False
        self.check_take()

    def on_comment_modified(self, event=None):
        box = self.note_entries["comment"]
        if not box.edit_modified(): return
        box.edit_modified(False)
        self.save_note("comment")

    def note_text(self, key):
        """What the box holds, as a single line."""
        if key == "comment":
            return re.sub(r"\s*\n\s*", " ", self.note_entries["comment"].get("1.0", "end")).strip()
        return self.note_vars[key].get().strip()

    def focus_note(self, key):
        """Ctrl+D / Ctrl+M / Ctrl+T / Ctrl+S: jump to the Description, Comment, Take or Sub-scene box."""
        if not self.organizer_showing() or not self.renamer_files: return
        entry = self.jump_boxes[key]
        if str(entry.cget("state")) == "disabled": return
        entry.focus_set()
        if isinstance(entry, tk.Text): entry.mark_set("insert", "end-1c")
        else: entry.icursor("end")

    def save_note(self, key):
        if self.filling_notes or not self.renamer_files: return
        fname = self.renamer_files[self.current_renamer_index]
        if not video_tags.is_taggable(fname): return
        value = self.note_text(key)
        if key == "take" and value.isdecimal(): value = str(int(value))
        notes = self.file_notes.setdefault(fname, {})
        if value == self.saved_tags.get(fname, {}).get(key, ""):
            notes.pop(key, None)  # back to what the file already holds: nothing to write
        else:
            notes[key] = value
        if not notes: del self.file_notes[fname]
        if key == "take": self.check_take()
        self.schedule_save()

    def check_take(self):
        ok = self.take_is_valid(self.note_vars["take"].get().strip())
        self.note_entries["take"].config(style="TSpinbox" if ok else "Bad.TSpinbox")

    # --- ExifTool: set up automatically the first time it is needed ---
    def ensure_exiftool(self, on_ready=None):
        """True if ExifTool is ready. If not, offers a one-time download and calls `on_ready` when it is done."""
        self.exiftool_path = self.exiftool_path or video_tags.find_exiftool()
        if self.exiftool_path: return True
        if self.exiftool_busy: return False
        if not exiftool_setup.supported():
            messagebox.showerror("ExifTool not found", "ExifTool is needed to tag videos.\nInstall it from https://exiftool.org")
            return False
        if messagebox.askyesno("ExifTool needed",
                               "Tagging MP4 files needs ExifTool, a free tool that is not installed yet.\n\n"
                               "Download and set it up now? (about 11 MB, one time, needs internet)\n\n"
                               "It is saved inside this app's own folder. Nothing else on your computer changes.",
                               default="yes"):
            self.download_exiftool(on_ready)
        return False

    def download_exiftool(self, on_ready=None):
        self.exiftool_busy = True
        dlg = tk.Toplevel(self.root)
        dlg.title("Setting up ExifTool")
        dlg.geometry("400x120")
        dlg.transient(self.root)
        dlg.protocol("WM_DELETE_WINDOW", lambda: None)
        label = ttk.Label(dlg, text="Downloading ExifTool...")
        label.pack(pady=15)
        bar = ttk.Progressbar(dlg, length=340, maximum=100)
        bar.pack()
        dlg.grab_set()
        messages = queue.Queue()

        def work():
            try:
                path = exiftool_setup.install(lambda done, total: messages.put(("step", (done, total))))
                messages.put(("done", path))
            except exiftool_setup.SetupError as e:
                messages.put(("error", str(e)))
            except Exception as e:
                messages.put(("error", f"Unexpected problem: {e}"))

        def poll():
            while not messages.empty():
                kind, data = messages.get()
                if kind == "step":
                    done, total = data
                    if total:
                        bar["value"] = 100 * done / total
                        label.config(text=f"Downloading ExifTool... {done // 1024 // 1024} of {total // 1024 // 1024} MB")
                    continue
                self.exiftool_busy = False
                dlg.destroy()
                if kind == "done":
                    self.exiftool_path = data
                    messagebox.showinfo("ExifTool", "ExifTool is ready. You will not be asked again.")
                    if on_ready: on_ready()
                else:
                    messagebox.showerror("ExifTool setup failed", data + "\n\nYou can also install it yourself:\nwinget install OliverBetz.ExifTool")
                return
            self.root.after(100, poll)

        threading.Thread(target=work, daemon=True).start()
        poll()

    # --- Sessions: progress is saved as you work ---
    def session_data(self):
        files = set(self.renamer_files)
        keep = lambda d: {k: v for k, v in d.items() if k in files}
        grouped = sum(1 for f in self.renamer_files if self.file_groups.get(f, shot_groups.UNASSIGNED) != shot_groups.UNASSIGNED)
        return {
            "status": sessions.ACTIVE,
            "scene": self.var_scene_no.get().strip(),
            "rename_mode": self.var_rename_mode.get(),
            "index": self.current_renamer_index,
            "groups": keep(self.file_groups),
            "subscenes": keep(self.file_subscenes),
            "good": keep(self.file_good),
            "notes": keep(self.file_notes),
            "total": len(self.renamer_files),
            "grouped": grouped,
        }

    def has_progress(self):
        return bool(self.file_groups or self.file_subscenes or self.file_good or self.file_notes
                    or self.var_scene_no.get().strip())

    def schedule_save(self):
        if not self.session_ready or not self.renamer_source_dir: return
        if self.save_job: self.root.after_cancel(self.save_job)
        self.save_job = self.root.after(500, self.save_session_now)

    def cancel_save(self):
        if self.save_job:
            self.root.after_cancel(self.save_job)
            self.save_job = None

    def save_session_now(self):
        self.cancel_save()
        if not self.session_ready or not self.renamer_source_dir or not self.renamer_files: return
        if not self.has_progress() and not sessions.load(self.renamer_source_dir): return
        try:
            sessions.save(self.renamer_source_dir, self.session_data())
        except OSError:
            pass  # saving progress must never get in the way of the work

    def restore_session(self, folder):
        data = sessions.load(folder)
        if not data or data.get("status") != sessions.ACTIVE: return False
        files = set(self.renamer_files)
        pick = lambda key: {k: v for k, v in (data.get(key) or {}).items() if k in files}
        self.file_groups = {k: v for k, v in pick("groups").items() if isinstance(v, str)}
        self.file_subscenes = {k: v for k, v in pick("subscenes").items() if isinstance(v, int)}
        self.file_good = {k: bool(v) for k, v in pick("good").items()}
        self.file_notes = {k: v for k, v in pick("notes").items() if isinstance(v, dict)}
        self.var_scene_no.set(str(data.get("scene") or ""))
        if data.get("rename_mode") in ("none", "all", "grouped"): self.var_rename_mode.set(data["rename_mode"])
        index = data.get("index")
        if isinstance(index, int) and 0 <= index < len(self.renamer_files): self.current_renamer_index = index
        return True

    def startup_sessions(self):
        if sessions.list_all(): self.show_sessions_dialog()

    def show_sessions_dialog(self):
        dlg = tk.Toplevel(self.root)
        dlg.title("Sessions")
        dlg.geometry("760x380")
        dlg.transient(self.root)
        ttk.Label(dlg, text="Pick a session to carry on where you stopped, or start a new one.",
                  wraplength=720).pack(padx=10, pady=(10, 5), anchor="w")
        cols = ("folder", "when", "progress", "status")
        tree = ttk.Treeview(dlg, columns=cols, show="headings", selectmode="browse", height=10)
        for col, text, width in (("folder", "Folder", 360), ("when", "Last used", 130),
                                 ("progress", "Clips grouped", 100), ("status", "Status", 90)):
            tree.heading(col, text=text)
            tree.column(col, width=width, anchor="w")
        tree.tag_configure("done", foreground="gray")
        tree.pack(fill="both", expand=True, padx=10, pady=5)
        rows = {}

        def fill():
            tree.delete(*tree.get_children())
            rows.clear()
            for data in sessions.list_all():
                done = data.get("status") == sessions.PROCESSED
                when = data.get("updated", "").replace("T", " ")[:16]
                item = tree.insert("", "end", values=(data["folder"], when,
                                                      f"{data.get('grouped', 0)} / {data.get('total', 0)}",
                                                      "Processed" if done else "In progress"),
                                   tags=("done",) if done else ())
                rows[item] = data

        def chosen():
            picked = tree.selection()
            return rows[picked[0]] if picked else None

        def go_on():
            data = chosen()
            if not data:
                messagebox.showinfo("Sessions", "Select a session first.", parent=dlg)
                return
            if not os.path.isdir(data["folder"]):
                messagebox.showerror("Sessions", "That folder no longer exists.", parent=dlg)
                return
            dlg.destroy()
            self.notebook.select(self.tab_renamer)
            self.session_ready = False
            self.var_scene_no.set("")
            self.load_renamer_folder(data["folder"])

        def new():
            dlg.destroy()
            self.notebook.select(self.tab_renamer)
            self.load_images_renamer()

        def forget():
            data = chosen()
            if data and messagebox.askyesno("Sessions", "Remove this session from the list?\n"
                                            "Your files are not touched.", default="no", parent=dlg):
                sessions.remove(data["folder"])
                fill()

        buttons = ttk.Frame(dlg)
        buttons.pack(fill="x", padx=10, pady=10)
        ttk.Button(buttons, text="Continue session", command=go_on).pack(side="left")
        ttk.Button(buttons, text="New session...", command=new).pack(side="left", padx=5)
        ttk.Button(buttons, text="Remove from list", command=forget).pack(side="left", padx=5)
        ttk.Button(buttons, text="Close", command=dlg.destroy).pack(side="right")
        tree.bind("<Double-1>", lambda e: go_on())
        fill()
        if rows: tree.selection_set(next(iter(rows)))
        dlg.grab_set()

    # --- Export as Excel ---
    def export_excel(self):
        if not self.renamer_files:
            messagebox.showinfo("Info", "Select a source folder first.")
            return
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font
            from openpyxl.utils import get_column_letter
        except ImportError:
            messagebox.showerror("Missing Library", "Excel export needs openpyxl.\nRun: pip install openpyxl")
            return
        path = filedialog.asksaveasfilename(
            title="Export as Excel", defaultextension=".xlsx", filetypes=[("Excel workbook", "*.xlsx")],
            initialfile=os.path.basename(self.renamer_source_dir.rstrip("/\\")) + "_log.xlsx")
        if not path: return
        scene_no = self.get_number(self.var_scene_no)
        mode = self.var_rename_mode.get()
        book = Workbook()
        sheet = book.active
        sheet.title = "Clip log"
        headers = ["Scene", "Sub-scene", "Original name", "Renamed name", "Shot type", "Good", "Take", "Description", "Comment"]
        sheet.append(headers)
        for cell in sheet[1]: cell.font = Font(bold=True)
        for name in self.renamer_files:
            saved = self.saved_tags.get(name, {})
            group = self.file_groups.get(name, shot_groups.UNASSIGNED)
            if name in self.file_subscenes:
                sub = self.file_subscenes[name]
                sub_text = video_tags.subscene_label(scene_no, sub) if sub and scene_no else (f"subScene{sub:02d}" if sub else "")
            else:
                sub_text = saved.get("subscene", "")
            new_name = ""
            if scene_no and video_tags.is_video(name) and (mode == "all" or (mode == "grouped" and group != shot_groups.UNASSIGNED)):
                new_name = video_tags.renamed(name, scene_no)
            taggable = video_tags.is_taggable(name)
            sheet.append([
                video_tags.scene_label(scene_no) if scene_no else saved.get("scene", ""),
                sub_text, name, new_name, group,
                "Yes" if taggable and self.is_good(name) else "",
                self.note_value(name, "take") if taggable else "",
                self.note_value(name, "description") if taggable else "",
                re.sub(r"\s*[\r\n]+\s*", " ", self.note_value(name, "comment")) if taggable else "",
            ])
        for i, header in enumerate(headers, 1):
            longest = max(len(str(row[i - 1].value or "")) for row in sheet.iter_rows())
            sheet.column_dimensions[get_column_letter(i)].width = min(max(longest + 2, len(header) + 2), 60)
        sheet.freeze_panes = "A2"
        try:
            book.save(path)
        except OSError as e:
            messagebox.showerror("Export as Excel", f"Could not save the file (is it open in Excel?):\n{e}")
            return
        messagebox.showinfo("Export as Excel", f"Saved {len(self.renamer_files)} clip(s) to:\n{path}")

    # --- Import from Excel ---
    IMPORT_MODES = (
        ("excel", "Excel wins", "Every filled Excel cell replaces what is saved here."),
        ("keep", "Keep my saved work", "Only clips with nothing saved yet get the Excel values."),
        ("fill", "Fill the gaps", "Saved values stay; Excel only fills the empty ones."),
    )

    def current_value(self, fname, field):
        """What is set for this clip now (None = nothing), in the form excel_import gives."""
        if field == "group":
            group = self.file_groups.get(fname, shot_groups.UNASSIGNED)
            return None if group == shot_groups.UNASSIGNED else group
        if not video_tags.is_taggable(fname): return None
        if field == "subscene": return self.subscene_value(fname)
        if field == "good": return True if self.is_good(fname) else None
        value = self.note_value(fname, field)
        if field == "take": return int(value) if value.isdecimal() else (value or None)
        return value or None

    def import_changes(self, result, mode):
        """{file: {field: new value}} for what `mode` would change, plus the new scene number (or None)."""
        changes = {}
        for fname, values in result["clips"].items():
            if fname not in self.renamer_files: continue
            fields = [f for f in excel_import.FIELDS if f in values
                      and (f == "group" or video_tags.is_taggable(fname))]
            if mode == "keep" and any(self.current_value(fname, f) is not None for f in excel_import.FIELDS):
                continue
            for field in fields:
                now = self.current_value(fname, field)
                if mode == "fill" and now is not None: continue
                if now != values[field]:
                    changes.setdefault(fname, {})[field] = values[field]
        scene = result["scene"]
        current_scene = self.get_number(self.var_scene_no)
        if scene is None or scene == current_scene or (mode != "excel" and current_scene):
            scene = None
        return changes, scene

    def apply_import(self, result, mode):
        """Apply the sheet. Returns the number of clips changed."""
        changes, scene = self.import_changes(result, mode)
        by_lower = {n.lower(): n for n in self.groups.names()}
        for fname, values in changes.items():
            for field, value in values.items():
                if field == "group":
                    name = by_lower.get(value.lower())
                    if not name:
                        self.groups.add(value, self.groups.suggest_color())
                        name = by_lower[value.lower()] = value
                    self.file_groups[fname] = name
                elif field == "subscene": self.set_subscene(fname, value)
                elif field == "good": self.set_good(fname, value)
                else:
                    value = str(value)
                    notes = self.file_notes.setdefault(fname, {})
                    if value == self.saved_tags.get(fname, {}).get(field, ""): notes.pop(field, None)
                    else: notes[field] = value
                    if not notes: del self.file_notes[fname]
        if scene: self.var_scene_no.set(str(scene))
        self.refresh_groups()
        self.show_image_renamer()
        self.save_session_now()
        return len(changes)

    def check_import_groups(self, result):
        """Drop shot types that cannot be groups (bad folder names); they are listed as problems."""
        known = {n.lower() for n in self.groups.names()}
        bad = {}
        for name in result["shot_types"]:
            if name.lower() not in known:
                error = self.groups.check_name(name)
                if error: bad[name] = error
        for fname, values in result["clips"].items():
            if values.get("group") in bad:
                result["problems"].append((fname, f"Shot type '{values.pop('group')}': cannot be a group"))
        result["new_groups"] = [n for n in result["shot_types"] if n.lower() not in known and n not in bad]

    def import_excel(self):
        if not self.renamer_files:
            messagebox.showinfo("Info", "Select a source folder first.")
            return
        path = filedialog.askopenfilename(title="Import from Excel",
                                          filetypes=[("Excel workbook", "*.xlsx"), ("All files", "*.*")])
        if not path: return
        try:
            result = excel_import.read(path, self.renamer_files)
        except excel_import.SheetError as e:
            messagebox.showerror("Import from Excel", str(e))
            return
        self.check_import_groups(result)
        self.show_import_dialog(path, result)

    def show_import_dialog(self, path, result):
        dlg = tk.Toplevel(self.root)
        dlg.title("Import from Excel")
        dlg.geometry("600x560")
        dlg.transient(self.root)
        lines = [f"File: {os.path.basename(path)}", f"Clips found in this folder: {len(result['clips'])}"]
        if result["scene"]: lines.append(f"Scene in the sheet: {video_tags.scene_label(result['scene'])}")
        if result["new_groups"]:
            lines.append("New groups that will be added: " + ", ".join(result["new_groups"]))
        if result["unmatched"]:
            lines += ["", f"{len(result['unmatched'])} row(s) match no clip in this folder and are left out:"]
            lines += [f"   row {n}: {name}" for n, name in result["unmatched"]]
        if result["problems"]:
            lines += ["", f"{len(result['problems'])} cell(s) could not be used and are left out:"]
            lines += [f"   {'row ' + str(n) if isinstance(n, int) else n}: {msg}" for n, msg in result["problems"]]

        f_bottom = ttk.Frame(dlg)
        f_bottom.pack(side="bottom", fill="x", padx=10, pady=10)
        ttk.Label(f_bottom, text="When a clip already has a value here:").pack(anchor="w")
        mode = tk.StringVar(value="fill")
        count = ttk.Label(f_bottom, text="", foreground="#1a5fb4")

        def update(*a):
            changes, scene = self.import_changes(result, mode.get())
            text = f"{len(changes)} clip(s) will change."
            if scene: text += f"  Scene number becomes {scene}."
            count.config(text=text)

        for value, label, hint in self.IMPORT_MODES:
            ttk.Radiobutton(f_bottom, text=f"{label}:  {hint}", value=value, variable=mode,
                            command=update).pack(anchor="w", padx=(15, 0))
        count.pack(anchor="w", pady=(8, 0))
        update()

        def go(event=None):
            changed = self.apply_import(result, mode.get())
            sessions.append_log(self.renamer_source_dir, [
                f"IMPORT  {path}", f"Mode: {dict((v, l) for v, l, _ in self.IMPORT_MODES)[mode.get()]}",
                f"Clips changed: {changed}   Unmatched rows: {len(result['unmatched'])}   "
                f"Cells left out: {len(result['problems'])}"])
            dlg.destroy()
            messagebox.showinfo("Import from Excel", f"Updated {changed} clip(s).\n"
                                "Nothing is written to the files until you press PROCESS.")

        buttons = ttk.Frame(f_bottom)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="Cancel", command=dlg.destroy).pack(side="right")
        ttk.Button(buttons, text="Import", command=go).pack(side="right", padx=5)
        dlg.bind("<Escape>", lambda e: dlg.destroy())

        text = tk.Text(dlg, wrap="word", font=("Segoe UI", 10), padx=10, pady=10)
        text.pack(fill="both", expand=True, padx=10, pady=(10, 0))
        text.insert("1.0", "\n".join(lines))
        text.config(state="disabled")
        dlg.grab_set()

    # --- Groups ---
    def build_group_buttons(self):
        for w in self.f_groups.winfo_children(): w.destroy()
        entries = [(shot_groups.UNASSIGNED, None)] + self.groups.all()
        for i, (name, colour) in enumerate(entries):
            options = dict(text=name, variable=self.var_renamer_group, value=name, command=self.save_group,
                           indicatoron=0, width=10 if colour is None else 8)
            if colour:
                options.update(bg=colour, fg=shot_groups.text_color(colour), selectcolor=colour)
            tk.Radiobutton(self.f_groups, **options).grid(row=i // GROUPS_PER_ROW, column=i % GROUPS_PER_ROW, padx=2, pady=1)
        i = len(entries)
        ttk.Button(self.f_groups, text="Edit Groups...", command=self.open_edit_groups_dialog).grid(
            row=i // GROUPS_PER_ROW, column=i % GROUPS_PER_ROW, padx=2, pady=1, sticky="ew")

    def refresh_groups(self):
        """Redraw everything that shows group names or colours after the list changed."""
        self.build_group_buttons()
        for name, item in self.ribbon_widgets_renamer.items():
            item.set_color(self.groups.color(self.file_groups.get(name, shot_groups.UNASSIGNED)))
        if self.renamer_files:
            self.var_renamer_group.set(self.file_groups.get(self.renamer_files[self.current_renamer_index], shot_groups.UNASSIGNED))
        self.schedule_save()

    def open_edit_groups_dialog(self):
        dlg = tk.Toplevel(self.root)
        dlg.title("Edit Groups")
        dlg.geometry("420x380")
        dlg.transient(self.root)

        ttk.Label(dlg, text="Built-in groups cannot be changed. Folders on disk are never renamed or deleted.",
                  wraplength=390, foreground="gray").pack(padx=10, pady=(10, 5), anchor="w")
        body = ttk.Frame(dlg)
        body.pack(fill="both", expand=True, padx=10, pady=5)
        listbox = tk.Listbox(body, activestyle="none", font=("Arial", 11), exportselection=False)
        listbox.pack(side="left", fill="both", expand=True)
        buttons = ttk.Frame(body)
        buttons.pack(side="left", fill="y", padx=(10, 0))

        def refill(select=None):
            listbox.delete(0, "end")
            for i, (name, colour) in enumerate(self.groups.all()):
                shortcut = f"   (Ctrl+{GROUP_KEYS[i]})" if i < len(GROUP_KEYS) else ""
                built_in = "   built-in" if shot_groups.is_built_in(name) else ""
                listbox.insert("end", f"  {name}{shortcut}{built_in}")
                listbox.itemconfig(i, bg=colour, fg=shot_groups.text_color(colour),
                                   selectbackground=colour, selectforeground=shot_groups.text_color(colour))
            if select in self.groups.names():
                i = self.groups.names().index(select)
                listbox.selection_set(i)
                listbox.see(i)
            self.refresh_groups()

        def selected_custom():
            picked = listbox.curselection()
            name = self.groups.names()[picked[0]] if picked else None
            if not name or shot_groups.is_built_in(name):
                messagebox.showinfo("Edit Groups", "Select one of your own groups first.", parent=dlg)
                return None
            return name

        def ask_name(title, initial=""):
            name = simpledialog.askstring(title, "Group name (also the folder name):", initialvalue=initial, parent=dlg)
            return None if name is None else name.strip()

        def add():
            name = ask_name("Add Group")
            if name is None: return
            error = self.groups.check_name(name)
            if error:
                messagebox.showerror("Add Group", error, parent=dlg)
                return
            suggested = self.groups.suggest_color()
            picked = colorchooser.askcolor(color=suggested, title=f"Colour for '{name}'", parent=dlg)[1]
            self.groups.add(name, picked or suggested)
            refill(name)

        def rename():
            old = selected_custom()
            if not old: return
            new = ask_name("Rename Group", old)
            if new is None or new == old: return
            try:
                self.groups.rename(old, new)
            except ValueError as e:
                messagebox.showerror("Rename Group", str(e), parent=dlg)
                return
            for fname, group in self.file_groups.items():
                if group == old: self.file_groups[fname] = new
            refill(new)

        def recolor():
            name = selected_custom()
            if not name: return
            picked = colorchooser.askcolor(color=self.groups.color(name), title=f"Colour for '{name}'", parent=dlg)[1]
            if picked:
                self.groups.recolor(name, picked)
                refill(name)

        def delete():
            name = selected_custom()
            if not name: return
            in_use = sum(1 for g in self.file_groups.values() if g == name)
            message = f"Delete the group '{name}'?"
            if in_use: message += f"\n\n{in_use} clip(s) in this folder will go back to Unassigned."
            if not messagebox.askyesno("Delete Group", message, default="no", parent=dlg): return
            self.groups.delete(name)
            for fname, group in list(self.file_groups.items()):
                if group == name: self.file_groups[fname] = shot_groups.UNASSIGNED
            refill()

        for text, command in (("Add...", add), ("Rename...", rename), ("Colour...", recolor), ("Delete", delete)):
            ttk.Button(buttons, text=text, command=command, width=12).pack(pady=3)
        ttk.Button(dlg, text="Close", command=dlg.destroy).pack(side="right", padx=10, pady=10)
        refill()
        dlg.grab_set()

    def open_group_process_dialog(self):
        if not self.renamer_files:
            messagebox.showinfo("Info", "Select a source folder first.")
            return
        scene = self.get_number(self.var_scene_no)
        if not scene:
            messagebox.showerror("Error", "Enter the scene number first.")
            return
        has_mp4 = any(video_tags.is_taggable(f) for f in self.renamer_files)
        if has_mp4 and not self.ensure_exiftool(self.open_group_process_dialog):
            return

        names = self.renamer_files
        bad_takes = [f for f in names if not self.take_is_valid(self.note_value(f, "take"))]
        if bad_takes:
            shown = "\n".join(bad_takes[:10]) + ("\n..." if len(bad_takes) > 10 else "")
            messagebox.showerror("Take", "Take must be a whole number from 1 to 999 (or empty).\n"
                                         f"Fix it on these clips first:\n\n{shown}")
            return
        unassigned = [f for f in names if self.file_groups.get(f, "Unassigned") == "Unassigned"]

        dlg = tk.Toplevel(self.root)
        dlg.title("Check before processing")
        dlg.geometry("560x600")
        dlg.transient(self.root)

        lines = [f"Scene: {video_tags.scene_label(scene)}", f"Folder: {self.renamer_source_dir}", ""]
        for group in self.groups.names():
            count = sum(1 for f in names if self.file_groups.get(f) == group)
            if count: lines.append(f"{group}: {count} file(s) will move to the '{group}' folder")
        subs = sum(1 for f in names if f in self.file_subscenes)
        if subs: lines.append(f"Sub-scene changes: {subs} clip(s)")
        goods = sum(1 for f in names if video_tags.is_taggable(f) and self.is_good(f))
        if goods: lines.append(f"Marked Good: {goods} clip(s)")
        for key, label in NOTE_LABELS.items():
            changed = [f for f in names if key in self.file_notes.get(f, {})]
            if changed:
                removed = sum(1 for f in changed if not self.file_notes[f][key])
                lines.append(f"{label} changes: {len(changed)} clip(s)" + (f", {removed} removed" if removed else ""))
        if unassigned:
            lines += ["", f"REMINDER: {len(unassigned)} file(s) have no group.",
                      "They will stay where they are (MP4s still get the scene tag;",
                      "videos are renamed only if you choose 'Rename all clips'):"]
            lines += [f"   {f}" for f in unassigned]

        f_options = ttk.Frame(dlg)
        f_options.pack(side="bottom", fill="x", padx=10, pady=10)
        example = video_tags.renamed('C0001.mp4', scene)
        ttk.Label(f_options, text=f"Renaming videos (C0001.mp4 becomes {example}):").pack(anchor="w")
        for value, label in (("none", "Don't rename"),
                             ("all", "Rename all clips (even clips with no group)"),
                             ("grouped", "Rename only clips that have a group")):
            ttk.Radiobutton(f_options, text=label, value=value, variable=self.var_rename_mode,
                            command=self.schedule_save).pack(anchor="w", padx=(15, 0))
        ttk.Label(f_options, text="Photos keep their names.", foreground="gray").pack(anchor="w", padx=(15, 0))

        text = tk.Text(dlg, wrap="word", font=("Arial", 10), padx=10, pady=10)
        text.pack(fill="both", expand=True, padx=10, pady=(10, 0))
        text.insert("1.0", "\n".join(lines))
        text.config(state="disabled")

        def proceed(event=None):
            if self.process_groups(scene, self.var_rename_mode.get(), dlg):
                return
            dlg.grab_set()

        f_buttons = ttk.Frame(f_options)
        f_buttons.pack(fill="x", pady=(8, 0))
        # Continue sits on the left, Go back on the right.
        ttk.Button(f_buttons, text="Go back", command=dlg.destroy).pack(side="right")
        btn_continue = ttk.Button(f_buttons, text="Continue", command=proceed)
        btn_continue.pack(side="right", padx=5)
        btn_continue.focus_set()
        dlg.bind("<Return>", proceed)
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        dlg.grab_set()

    def process_groups(self, scene, rename, summary):
        self.save_session_now()  # everything is on disk before any file changes
        folder = self.renamer_source_dir
        files = list(self.renamer_files)
        plan = video_tags.build_plan(folder, files, self.file_groups, scene, self.file_subscenes, rename,
                                     self.file_good, self.groups.names(), self.file_notes)
        tagged = sum(1 for item in plan if item["tags"] and not item["problem"])
        moved = sum(1 for item in plan if item["target"] and not item["problem"])
        renamed = sum(1 for item in plan if not item["problem"] and item["target"]
                      and os.path.basename(item["target"]) != item["name"])
        question = f"{tagged} file(s) will be tagged and {moved} file(s) will be moved."
        if renamed: question += f"\n{renamed} file(s) will be renamed."
        if not self.confirm(question, summary):
            return False
        summary.destroy()
        batch = self.journal.start(f"Process in {folder}")
        self.release_clips()

        progress = tk.Toplevel(self.root)
        progress.title("Processing")
        progress.geometry("420x120")
        progress.transient(self.root)
        progress.protocol("WM_DELETE_WINDOW", lambda: None)
        lbl = ttk.Label(progress, text="Starting...")
        lbl.pack(pady=15)
        bar = ttk.Progressbar(progress, length=360, maximum=max(len(plan), 1))
        bar.pack()
        progress.grab_set()
        self.tagging_busy = True
        messages = queue.Queue()

        def work():
            try:
                result = video_tags.run_plan(self.exiftool_path, folder, plan,
                                             lambda *step: messages.put(("step", step)),
                                             lambda old, new: self.journal.add(batch, old, new))
            except Exception as e:
                result = (0, [("Processing", str(e))])
            messages.put(("done", result))

        def poll():
            while not messages.empty():
                kind, data = messages.get()
                if kind == "step":
                    index, total, name = data
                    bar["value"] = index
                    lbl.config(text=f"{index + 1} / {total}: {name}")
                else:
                    self.tagging_busy = False
                    progress.destroy()
                    self.show_process_result(*data, plan=plan, scene=scene, rename=rename)
                    return
            self.root.after(100, poll)

        threading.Thread(target=work, daemon=True).start()
        poll()
        return True

    def show_process_result(self, done, failures, plan=(), scene=None, rename=None):
        """After PROCESS. Clips that failed keep everything you set, so PROCESS can simply be pressed again."""
        folder = self.renamer_source_dir
        reasons = dict(failures)
        names = {item["name"] for item in plan}
        crashed = any(name not in names for name in reasons)  # the run stopped part-way: keep all
        lines = [f"PROCESS  scene{scene:02d}  rename: {rename}" if scene else "PROCESS", f"Folder: {folder}"]
        for item in plan:
            name = item["name"]
            if name in reasons:
                lines.append(f"FAILED  {name}: {reasons[name]}")
                continue
            what = []
            if item["tags"]: what.append("tagged")
            if item["target"]: what.append("-> " + os.path.relpath(item["target"], folder))
            lines.append(f"OK      {name}  " + " ".join(what))
        lines += [f"ERROR   {name}: {reason}" for name, reason in failures if name not in names]
        lines.append(f"Done: {done}   Failed: {len(failures)}")
        logged = sessions.append_log(folder, lines)

        if failures:
            if not crashed:
                keep = lambda d: {k: v for k, v in d.items() if k in reasons}
                self.file_groups = keep(self.file_groups)
                self.file_subscenes = keep(self.file_subscenes)
                self.file_good = keep(self.file_good)
                self.file_notes = keep(self.file_notes)
            self.save_session_now()
        else:
            self.save_session_now()
            sessions.mark_processed(folder)
        summary = f"Processed {done} file(s)."
        if failures:
            summary += ("\nThe clips that failed keep their settings: fix the problem, then press PROCESS again.")
            if logged: summary += f"\nFull list: {sessions.log_path(folder)}"
        self.report("Process", summary, failures)
        self.load_renamer_folder(folder, fresh=not failures)

    def confirm(self, message, parent=None):
        """Second check before files change. "No" is the default button."""
        return messagebox.askyesno("Are you sure?", message + "\n\nAre you sure?",
                                   default="no", icon="warning", parent=parent or self.root)

    def undo_last_move(self):
        if self.tagging_busy:
            messagebox.showwarning("Please wait", "Files are still being processed.")
            return
        batch = self.journal.last()
        if not batch:
            messagebox.showinfo("Undo", "There is nothing to undo.")
            return
        if not self.confirm(f"Put {len(batch['moves'])} file(s) back?\n\n{batch['label']}\n({batch['time']})\n\n"
                            "Tags stay inside the videos. Groups you have not processed will be cleared."):
            return
        self.release_clips()
        try:
            restored, failures = self.journal.undo_last()
        except OSError as e:
            messagebox.showerror("Undo", str(e))
            return
        self.report("Undo", f"Put back {restored} file(s).", failures)
        if os.path.isdir(self.renamer_source_dir): self.load_renamer_folder(self.renamer_source_dir, fresh=True)

    def report(self, title, summary, failures):
        if not failures:
            messagebox.showinfo(title, summary)
            return
        shown = "\n".join(f"{name}: {reason}" for name, reason in failures[:12])
        if len(failures) > 12: shown += f"\n...and {len(failures) - 12} more"
        messagebox.showwarning(title, f"{summary}\n{len(failures)} left as they were:\n\n{shown}")

    def on_close(self):
        if self.tagging_busy:
            messagebox.showwarning("Please wait", "Videos are still being processed.")
            return
        self.save_session_now()
        self.root.destroy()

    def release_clips(self):
        """Stop thumbnail loading and wait until it has let go of the clip it was reading,
        so Windows lets us rename or move it."""
        self.renamer_generation += 1
        thread = getattr(self, "thumb_thread", None)
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=10)

    def generate_thumbnails_renamer_thread(self, generation):
        size = (112, 84)
        for idx, filename in enumerate(list(self.renamer_files)):
            if generation != self.renamer_generation: return
            filepath = os.path.join(self.renamer_source_dir, filename)
            thumb = self.create_thumbnail(filepath, size)
            if generation != self.renamer_generation: return  # stopped while reading: don't call into the window
            if thumb:
                self.root.after(10, self.add_renamer_ribbon_item, generation, idx, filename, thumb)
            if idx % 5 == 0: time.sleep(0.01)

    def add_renamer_ribbon_item(self, generation, idx, filename, thumb):
        if generation != self.renamer_generation: return
        color = self.groups.color(self.file_groups.get(filename, shot_groups.UNASSIGNED))
        f = RibbonItem(self.r_inner, thumb, color, lambda: self.jump_to_renamer_file(filename))
        f.pack(side="left", padx=1)
        f.set_good(self.is_good(filename))
        self.ribbon_widgets_renamer[filename] = f
        if filename == self.renamer_files[self.current_renamer_index]:
            f.set_selected(True)
            self.ensure_ribbon_visible(f, self.r_canvas, self.r_inner)

    def jump_to_renamer_file(self, filename):
        if filename in self.renamer_files:
            self.current_renamer_index = self.renamer_files.index(filename)
            self.show_image_renamer()

    #       SHARED / COMMON HELPERS
    def create_thumbnail(self, filepath, size):
        """Returns a Pillow image; the window turns it into a picture."""
        ext = os.path.splitext(filepath)[1].lower()
        if ext in self.ext_imgs and HAS_PIL:
            try:
                img = Image.open(filepath)
                img.thumbnail(size)
                return img.convert("RGB")
            except: pass
        elif ext in self.ext_vids:
            if HAS_CV2:
                try:
                    cap = cv2.VideoCapture(filepath)
                    cap.set(cv2.CAP_PROP_POS_MSEC, 1000)
                    ret, frame = cap.read()
                    cap.release()
                    if ret:
                        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                        img = Image.fromarray(frame)
                        img.thumbnail(size)
                        draw = ImageDraw.Draw(img)
                        x, y = img.width // 2, img.height // 2
                        draw.polygon([(x - 8, y - 11), (x - 8, y + 11), (x + 12, y)], fill="white", outline="black")
                        return img
                except: pass

            if HAS_PIL:
                base = Image.new('RGB', size, color='#333')
                draw = ImageDraw.Draw(base)
                draw.text((10, 20), "VIDEO", fill="white")
                return base
        return None

    def display_media_on_canvas(self, canvas, folder, filename):
        # Reset Scale
        self.img_scale = 1.0
        self.img_pos_x = 0
        self.img_pos_y = 0
        
        filepath = os.path.join(folder, filename)
        ext = os.path.splitext(filename)[1].lower()
        canvas.delete("all")
        
        loaded_pil = None
        is_video = False

        if ext in self.ext_imgs and HAS_PIL:
            try:
                loaded_pil = Image.open(filepath)
                try: loaded_pil = ImageOps.exif_transpose(loaded_pil)
                except: pass
            except: pass
        elif ext in self.ext_vids:
            is_video = True
            if HAS_CV2:
                try:
                    cap = cv2.VideoCapture(filepath)
                    ret, frame = cap.read()
                    cap.release()
                    if ret:
                        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                        loaded_pil = Image.fromarray(frame)
                except: pass

        self.pil_image_raw = loaded_pil
        if self.pil_image_raw:
            self.draw_canvas_image(canvas)
            if is_video: self.draw_video_overlay(canvas, filename)
            self.draw_filename_overlay(canvas, filename)
        elif is_video:
            self.draw_video_placeholder(canvas, filename)
        else:
            self.draw_placeholder(canvas, f"Cannot preview: {filename}")

    def draw_canvas_image(self, canvas):
        if not self.pil_image_raw: return
        cw = canvas.winfo_width()
        ch = canvas.winfo_height()
        iw, ih = self.pil_image_raw.size
        if iw == 0 or ih == 0: return

        ratio = min(cw/iw, ch/ih)
        final_scale = ratio * self.img_scale
        new_w, new_h = int(iw * final_scale), int(ih * final_scale)
        
        try:
            resized = self.pil_image_raw.resize((new_w, new_h), Image.Resampling.BILINEAR)
            self.tk_image = ImageTk.PhotoImage(resized)
            cx = cw // 2 + self.img_pos_x
            cy = ch // 2 + self.img_pos_y
            canvas.create_image(cx, cy, image=self.tk_image)
        except: pass

    def on_zoom(self, event):
        if not self.pil_image_raw: return
        if event.num == 5 or event.delta < 0: factor = 0.9
        else: factor = 1.1
        self.img_scale *= factor
        if self.img_scale < 0.1: self.img_scale = 0.1
        if self.img_scale > 10.0: self.img_scale = 10.0
        
        canvas = self.renamer_canvas
        canvas.delete("all")
        self.draw_canvas_image(canvas)
        
        # Redraw Overlays
        if self.renamer_files:
            fname = self.renamer_files[self.current_renamer_index]
            ext = os.path.splitext(fname)[1].lower()
            if ext in self.ext_vids: self.draw_video_overlay(canvas, fname)
            self.draw_filename_overlay(canvas, fname)

    def on_drag_start(self, event):
        event.widget.focus_set()  # clicking the preview leaves any text box
        self._drag_start_x = event.x
        self._drag_start_y = event.y
        self._drag_moved = 0

    def on_canvas_click(self):
        """A click (not a drag) on the big preview plays the video in the outside player."""
        if self._drag_moved > 4: return
        if self.renamer_files and video_tags.is_video(self.renamer_files[self.current_renamer_index]):
            self.open_current_renamer()

    def on_drag_move(self, event):
        self._drag_moved += abs(event.x - self._drag_start_x) + abs(event.y - self._drag_start_y)
        if not self.pil_image_raw: return
        dx = event.x - self._drag_start_x
        dy = event.y - self._drag_start_y
        self.img_pos_x += dx
        self.img_pos_y += dy
        self._drag_start_x = event.x
        self._drag_start_y = event.y
        
        self.renamer_canvas.delete("all")
        self.draw_canvas_image(self.renamer_canvas)

    def on_canvas_resize(self, event):
        if self.pil_image_raw:
            self.draw_canvas_image(self.renamer_canvas)

    def draw_video_overlay(self, canvas, filename):
        cw, ch = canvas.winfo_width(), canvas.winfo_height()
        cx = cw // 2 + self.img_pos_x
        cy = ch // 2 + self.img_pos_y
        canvas.create_oval(cx-50, cy-50, cx+50, cy+50, outline="white", width=4, fill="#000000", stipple="gray25")
        canvas.create_polygon(cx-15, cy-25, cx-15, cy+25, cx+30, cy, fill="white")
        canvas.create_text(cw/2, ch - 50, text=f"[VIDEO] {filename}", fill="white", font=("Arial", 14, "bold"))

    def draw_filename_overlay(self, canvas, text):
        canvas.create_rectangle(10, 10, 15 + len(text)*8, 35, fill="#000000", stipple="gray50", outline="")
        canvas.create_text(15, 22, text=text, fill="white", anchor="w", font=("Arial", 10, "bold"))

    def draw_video_placeholder(self, canvas, filename):
        cw, ch = canvas.winfo_width(), canvas.winfo_height()
        cx, cy = cw//2, ch//2
        canvas.create_oval(cx-60, cy-60, cx+60, cy+60, outline="white", width=4)
        canvas.create_polygon(cx-15, cy-30, cx-15, cy+30, cx+35, cy, fill="white")
        canvas.create_text(cx, cy+90, text=f"[VIDEO] {filename}", fill="white", font=("Arial", 12))
        canvas.create_text(cx, cy+115, text="Press 'P' to Open", fill="#aaa")

    def draw_placeholder(self, canvas, text):
        canvas.delete("all")
        cw, ch = canvas.winfo_width(), canvas.winfo_height()
        canvas.create_text(cw//2, ch//2, text=text, fill="white")

    def open_file_external(self, folder, filename):
        fpath = os.path.abspath(os.path.join(folder, filename))
        ext = os.path.splitext(filename)[1].lower()
        try:
            if ext in self.ext_imgs:
                if os.name == 'nt': os.startfile(fpath)
                elif sys.platform == 'darwin': subprocess.call(['open', fpath])
                else: subprocess.call(['xdg-open', fpath])
            elif ext in self.ext_vids and self.vlc_path:
                subprocess.Popen([self.vlc_path, fpath])
            else:
                if os.name == 'nt': os.startfile(fpath)
                elif sys.platform == 'darwin': subprocess.call(['open', fpath])
                else: subprocess.call(['xdg-open', fpath])
        except Exception as e:
            messagebox.showerror("Error", str(e))

    def highlight_ribbon(self, items, filename):
        for name, item in items.items():
            item.set_selected(name == filename)

    def ensure_ribbon_visible(self, widget, canvas, inner):
        try:
            inner.update_idletasks()
            x1 = widget.winfo_x()
            cw = canvas.winfo_width()
            iw = inner.winfo_width()
            if iw <= cw: return
            want_x = x1 - cw/2 + widget.winfo_width()/2
            pct = want_x / iw
            canvas.xview_moveto(pct)
        except: pass

if __name__ == "__main__":
    root = tk.Tk()
    app = PhotoOrganizerApp(root)
    root.mainloop()
