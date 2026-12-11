import tkinter as tk
from tkinter import filedialog, messagebox, ttk, simpledialog, colorchooser
import os
import shutil
import threading
import sys
import subprocess
import time
import io
import re
from datetime import datetime
import queue

import safe_files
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
        self.root.title("Smart Shoot Organizer" + (f" v{APP_VERSION}" if APP_VERSION else "") + " | Musaib Bin Bashir")
        self.root.geometry("1250x900")

        if not HAS_PIL:
            messagebox.showwarning("Missing Library", "Pillow is required.\nRun: pip install Pillow")

        self.set_window_icon()

        # --- State Data ---
        self.vlc_path = self.find_vlc()
        
        # Visual Sorter Data
        self.visual_source_dir = ""
        self.visual_output_dir = "" 
        self.image_files = [] 
        self.file_labels = {}         
        self.file_renames_sorted = {} 
        self.current_image_index = -1
        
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
        self.visual_generation = 0
        self.journal = safe_files.Journal()
        self.saved_tags = {}      # tags already inside the files
        self.renamer_generation = 0
        self.tagging_busy = False
        self.exiftool_path = video_tags.find_exiftool()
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
        self.thumb_cache = {} 
        self.ribbon_widgets = {} 
        self.thumb_cache_renamer = {}
        self.ribbon_widgets_renamer = {}

        # --- UI Layout ---
        f_undo = ttk.Frame(root)
        f_undo.pack(side="bottom", fill="x", padx=10, pady=(0, 6))
        ttk.Button(f_undo, text="Undo Last Move", command=self.undo_last_move).pack(side="right")
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, padx=10, pady=10)

        # Tab 1: Visual Sorter
        self.tab_visual = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_visual, text="Visual Sorter")
        self.init_visual_tab()
        
        # Tab 2: Smart Renamer (New)
        self.tab_renamer = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_renamer, text="Smart Group & Renamer")
        self.init_smart_rename_tab()

        # Tab 3: Sequence Sorter
        self.tab_sequence = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_sequence, text="Sequence Sorter")
        self.init_sequence_tab()

        # Tab 4: Help (New)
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

    #           TAB 1: VISUAL SORTER
    def init_visual_tab(self):
        # 1. Top Controls
        top_frame = ttk.LabelFrame(self.tab_visual, text="Configuration")
        top_frame.pack(fill="x", padx=10, pady=5)
        top_frame.columnconfigure(1, weight=1)
        top_frame.columnconfigure(3, weight=1)

        ttk.Button(top_frame, text="1. Select Source", command=self.load_images_visual).grid(row=0, column=0, padx=5, pady=5, sticky="w")
        self.lbl_visual_source = ttk.Label(top_frame, text="No source selected", foreground="gray", width=30, anchor="w")
        self.lbl_visual_source.grid(row=0, column=1, padx=5, pady=5, sticky="ew")

        ttk.Button(top_frame, text="2. Select Destination", command=self.select_output_folder).grid(row=0, column=2, padx=5, pady=5, sticky="w")
        self.lbl_visual_output = ttk.Label(top_frame, text="Same as Source (Default)", foreground="gray", width=30, anchor="w")
        self.lbl_visual_output.grid(row=0, column=3, padx=5, pady=5, sticky="ew")

        self.var_move_related = tk.BooleanVar(value=True)
        ttk.Checkbutton(top_frame, text="Include Related Files (RAW/XMP/Sidecars)", variable=self.var_move_related).grid(row=1, column=0, columnspan=4, sticky="w", padx=5, pady=(0,5))

        # 2. Main Canvas
        self.canvas_container = tk.Frame(self.tab_visual, bg="#222")
        self.canvas_container.pack(fill="both", expand=True, padx=10)
        
        self.image_canvas = tk.Canvas(self.canvas_container, bg="#222", highlightthickness=0)
        self.image_canvas.pack(fill="both", expand=True)
        
        # 3. Ribbon
        ribbon_frame = ttk.Frame(self.tab_visual, height=110)
        ribbon_frame.pack(fill="x", padx=10, pady=5)
        
        self.ribbon_scroll = ttk.Scrollbar(ribbon_frame, orient="horizontal")
        self.ribbon_scroll.pack(side="bottom", fill="x")
        
        self.ribbon_canvas = tk.Canvas(ribbon_frame, height=108, bg="#e0e0e0", xscrollcommand=self.ribbon_scroll.set)
        self.ribbon_canvas.pack(side="top", fill="x", expand=True)
        self.ribbon_scroll.config(command=self.ribbon_canvas.xview)
        
        self.ribbon_inner = tk.Frame(self.ribbon_canvas, bg="#e0e0e0")
        self.ribbon_window_id = self.ribbon_canvas.create_window((0,0), window=self.ribbon_inner, anchor="nw")
        self.ribbon_inner.bind("<Configure>", lambda e: self.ribbon_canvas.configure(scrollregion=self.ribbon_canvas.bbox("all")))

        # 4. Bottom Controls
        btm_frame = ttk.Frame(self.tab_visual)
        btm_frame.pack(fill="x", padx=10, pady=10)

        f_nav = ttk.Frame(btm_frame)
        f_nav.pack(side="left")
        
        ttk.Button(f_nav, text="< Prev", command=self.prev_image).pack(side="left")
        ttk.Button(f_nav, text="Open File (P)", command=self.open_current_file, width=18).pack(side="left", padx=5)
        ttk.Button(f_nav, text="R (Rename)", command=self.open_rename_dialog, width=10).pack(side="left", padx=5)
        self.lbl_counter = ttk.Label(f_nav, text="0 / 0", width=10, anchor="center")
        self.lbl_counter.pack(side="left", padx=5)
        ttk.Button(f_nav, text="Next >", command=self.next_image).pack(side="left")

        ttk.Button(btm_frame, text="SORT NOW", command=self.run_visual_sort).pack(side="right", padx=(10, 0))

        f_action = ttk.LabelFrame(btm_frame, text="Action")
        f_action.pack(side="right", padx=10)
        self.var_visual_action = tk.StringVar(value="move")
        ttk.Radiobutton(f_action, text="Move", variable=self.var_visual_action, value="move").pack(side="left", padx=5)
        ttk.Radiobutton(f_action, text="Copy", variable=self.var_visual_action, value="copy").pack(side="left", padx=5)

        f_lbl = ttk.LabelFrame(btm_frame, text="Label")
        f_lbl.pack(side="right", padx=10)
        
        self.var_current_label = tk.StringVar(value="Unmarked")
        self.colors = {"Green": "#2F8026", "Yellow": "#E5D222", "Red": "#AB0000", "Unmarked": "#e0e0e0"}

        tk.Radiobutton(f_lbl, text="Unmarked", variable=self.var_current_label, value="Unmarked", command=self.save_label, indicatoron=0, width=8).pack(side="left", padx=2)
        tk.Radiobutton(f_lbl, text="Green", variable=self.var_current_label, value="Green", command=self.save_label, indicatoron=0, width=6, bg=self.colors["Green"], selectcolor=self.colors["Green"]).pack(side="left", padx=2)
        tk.Radiobutton(f_lbl, text="Yellow", variable=self.var_current_label, value="Yellow", command=self.save_label, indicatoron=0, width=6, bg=self.colors["Yellow"], selectcolor=self.colors["Yellow"]).pack(side="left", padx=2)
        tk.Radiobutton(f_lbl, text="Trash (Red)", variable=self.var_current_label, value="Red", command=self.save_label, indicatoron=0, width=10, bg=self.colors["Red"], selectcolor=self.colors["Red"]).pack(side="left", padx=2)

        self.bind_events(self.image_canvas)

        self.ext_imgs = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tiff"}
        self.ext_vids = set(video_tags.VIDEO_EXTS)

    # ==========================================
    #           TAB 2: SMART RENAMER
    # ==========================================
    def init_smart_rename_tab(self):
        # 1. Top Controls
        top_frame = ttk.LabelFrame(self.tab_renamer, text="Configuration")
        top_frame.pack(fill="x", padx=10, pady=5)
        
        ttk.Button(top_frame, text="Select Source Folder", command=self.load_images_renamer).pack(side="left", padx=5, pady=5)
        ttk.Button(top_frame, text="Sessions...", command=self.show_sessions_dialog).pack(side="left", padx=5, pady=5)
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
        ttk.Label(f_tags, text="Sub-scene:").pack(side="left", padx=(20, 2))
        self.var_sub_no = tk.StringVar(value="1")
        ttk.Spinbox(f_tags, from_=1, to=999, textvariable=self.var_sub_no, width=5).pack(side="left")
        self.note_vars = {}
        self.note_entries = {}
        ttk.Label(f_tags, text=NOTE_LABELS["take"] + ":").pack(side="left", padx=(20, 2))
        self.note_vars["take"] = tk.StringVar()
        self.note_entries["take"] = tk.Entry(f_tags, textvariable=self.note_vars["take"], width=5)
        self.note_entries["take"].pack(side="left")
        self.note_vars["take"].trace_add("write", lambda *a: self.save_note("take"))
        self.var_good = tk.BooleanVar(value=False)
        ttk.Checkbutton(f_tags, text="Good (Ctrl+G)", variable=self.var_good).pack(side="left", padx=(20, 0))
        ttk.Button(f_tags, text="Tag Clip (Ctrl+Enter)", command=self.tag_subscene).pack(side="left", padx=5)
        ttk.Button(f_tags, text="Clear", command=self.clear_subscene, width=6).pack(side="left")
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
        for entry in self.note_entries.values():
            # Enter (not in the comment box) or Esc hands the keyboard back to the preview, so arrows and shortcuts work again.
            if not isinstance(entry, tk.Text):
                entry.bind("<Return>", lambda e: self.renamer_canvas.focus_set())
            entry.bind("<Escape>", lambda e: self.renamer_canvas.focus_set())
            # Tk's own Ctrl+D / Ctrl+T editing keys are replaced by the jump shortcuts.
            for key, name in (("d", "description"), ("m", "comment"), ("t", "take")):
                for k in (key, key.upper()):
                    entry.bind(f"<Control-{k}>", lambda e, n=name: (self.focus_note(n), "break")[1])
        self.entry_bg = self.note_entries["take"].cget("bg")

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

        self.bind_events(self.renamer_canvas, is_renamer=True)

    def bind_events(self, canvas, is_renamer=False):
        # Bind generic events to specific canvas
        canvas.bind("<Configure>", lambda e: self.on_canvas_resize(e, is_renamer))
        canvas.bind("<MouseWheel>", lambda e: self.on_zoom(e, is_renamer))     
        canvas.bind("<Button-4>", lambda e: self.on_zoom(e, is_renamer))       
        canvas.bind("<Button-5>", lambda e: self.on_zoom(e, is_renamer))       
        canvas.bind("<ButtonPress-1>", self.on_drag_start)
        canvas.bind("<ButtonRelease-1>", lambda e: self.on_canvas_click(is_renamer))
        canvas.bind("<B1-Motion>", lambda e: self.on_drag_move(e, is_renamer))
        
        # Shortcuts (Global)
        self.root.bind("<p>", lambda e: self.handle_shortcut('p'))
        self.root.bind("<P>", lambda e: self.handle_shortcut('p'))
        self.root.bind("<Left>", lambda e: self.handle_shortcut('left'))
        self.root.bind("<Right>", lambda e: self.handle_shortcut('right'))
        
        self.root.bind("<Control-Return>", lambda e: self.handle_shortcut('subscene'))
        self.root.bind("<Control-d>", lambda e: self.handle_shortcut('note_description'))
        self.root.bind("<Control-D>", lambda e: self.handle_shortcut('note_description'))
        self.root.bind("<Control-m>", lambda e: self.handle_shortcut('note_comment'))
        self.root.bind("<Control-M>", lambda e: self.handle_shortcut('note_comment'))
        self.root.bind("<Control-t>", lambda e: self.handle_shortcut('note_take'))
        self.root.bind("<Control-T>", lambda e: self.handle_shortcut('note_take'))
        self.root.bind("<Control-g>", lambda e: self.handle_shortcut('good'))
        self.root.bind("<Control-G>", lambda e: self.handle_shortcut('good'))

        # Grouping Shortcuts (Ctrl+1 to Ctrl+9, then Ctrl+0 for the tenth group)
        for key in GROUP_KEYS:
            self.root.bind(f"<Control-Key-{key}>", lambda e, k=key: self.handle_shortcut(k))

    def handle_shortcut(self, key):
        # Don't steal arrow keys or "p" while the user is typing in a box.
        if key in ('p', 'left', 'right') and isinstance(self.root.focus_get(), (tk.Entry, ttk.Entry, tk.Text)):
            return
        current_tab = self.notebook.index(self.notebook.select())
        if current_tab == 0:
            if key == 'p': self.open_current_file()
            elif key == 'left': self.prev_image()
            elif key == 'right': self.next_image()
            elif key == '1':
                self.var_current_label.set("Green")
                self.save_label()
            elif key == '2':
                self.var_current_label.set("Yellow")
                self.save_label()
            elif key == '3':
                self.var_current_label.set("Red")
                self.save_label()
        elif current_tab == 1: 
            if key == 'p': self.open_current_renamer()
            elif key == 'left': self.prev_image_renamer()
            elif key == 'right': self.next_image_renamer()
            elif key == 'subscene': self.tag_subscene()
            elif key == 'good':
                self.var_good.set(not self.var_good.get())  # only flips the tick; Tag Clip saves it
            elif key.startswith('note_'):
                self.focus_note(key[5:])
            elif key in GROUP_KEYS:
                names = self.groups.names()
                index = GROUP_KEYS.index(key)
                if index < len(names):
                    self.var_renamer_group.set(names[index])
                    self.save_group()

    #           TAB 4: HELP
    def init_help_tab(self):
        frame = self.tab_help
        
        scrollbar = ttk.Scrollbar(frame)
        scrollbar.pack(side="right", fill="y")
        
        text_area = tk.Text(frame, wrap="word", yscrollcommand=scrollbar.set, font=("Arial", 11), padx=10, pady=10)
        text_area.pack(fill="both", expand=True)
        scrollbar.config(command=text_area.yview)
        
        content = """
SMART SHOOT ORGANIZER - USER GUIDE

TAB 1: VISUAL SORTER
-----------------------------------------
Purpose: Manually review and sort photos into folders or delete bad shots.

Instructions:
1. Click 'Select Source' to choose your folder.
2. (Optional) 'Select Destination' if you want sorted folders elsewhere.
3. Use Arrow Keys or Buttons to navigate.
4. Mark files:
   - Green: Moves to 'Green' folder (Good photos).
   - Yellow: Moves to 'Yellow' folder (Review Later).
   - Red: Moves to 'Trash' folder. Nothing is ever deleted.
5. Click 'SORT NOW' and confirm.

Shortcuts:
- Ctrl + 1: Mark as Green
- Ctrl + 2: Mark as Yellow
- Ctrl + 3: Mark as Red (Trash)
- Left Arrow: Previous Image
- Right Arrow: Next Image
- P: Open file in default viewer (or VLC for video)
- R: Rename current file
- Scroll Wheel: Zoom In/Out
- Click & Drag: Pan zoomed image

TAB 2: SMART GROUP & RENAMER
-----------------------------------------
Purpose: Tag one scene's clips and sort them into shot folders.

Instructions:
1. Select Source Folder (one folder = one scene).
2. Type the Scene number.
3. (Optional) Set a Sub-scene number, tick 'Good' for good takes, then click 'Tag Clip'.
   Tag Clip keeps the sub-scene and the Good tick for that clip.
4. (Optional) Fill in Take (next to Sub-scene), Description and Comment. They save as you type.
   The Comment box is bigger; it is saved as one line.
5. Put each clip in a group: Wide, Medium, Close up, Insert, BTS, Trash,
   or one of your own groups.
6. Click 'PROCESS', check the summary, choose how to rename (if at all), then Continue.
   'Export as Excel' saves a log of every clip (names, sub-scene, shot type, notes).

Sessions:
- Your work is saved automatically for each folder. If you close the app by mistake,
  pick the session from the list that opens at start-up (or click 'Sessions...').
- After PROCESS the session is marked 'Processed'.

Your own groups:
- Click 'Edit Groups...' to add, rename, recolour or delete your own groups.
  The six built-in groups cannot be changed. Your groups are kept for every shoot.
- Renaming or deleting a group never renames or deletes a folder on disk.

What happens:
- MP4 files get tags inside the file, for Premiere Pro:
    Scene    = scene01
    Shot     = the group name
    Log Note = scene01_subScene01
    Good     = ticked for good takes
    Description, Comment, Take = whatever you typed (Take is a whole number, 1-999)
- Notes already in a clip show in the boxes. Empty a box to remove that note.
  Boxes you don't touch leave the clip's notes as they are.
- Grouped files move into a folder named after the group.
- Files without a group stay where they are (MP4s still get the Scene tag).
- Trash is an ordinary folder. Nothing is deleted.
- XML files are left alone. Existing files are never overwritten.
- Renaming adds the scene in front of a video's name: C0001.MP4 becomes scene01_C0001.MP4
  (extension unchanged; photos keep their names). Choose in the PROCESS window:
    Don't rename / Rename all clips (even without a group) / Rename only clips that have a group.

Tag clips BEFORE importing them into Premiere. ExifTool must be installed.

Shortcuts:
- Ctrl + 1 to 6: Wide, Medium, Close up, Insert, BTS, Trash
- Ctrl + 7, 8, 9, 0: your first four own groups
- Enter or Esc: leave a Clip Notes box
- Ctrl + Enter: Tag Clip (sub-scene + Good)
- Ctrl + G: Tick or untick Good (press Tag Clip to keep it)
- Ctrl + D / Ctrl + M / Ctrl + T: jump to Description / Comment / Take
- Click the big preview of a video: play it in the outside player
- Left/Right/P: Navigation and Open

TAB 3: SEQUENCE SORTER
-----------------------------------------
Purpose: For photographers who write down shorthand shot numbers (e.g., 1210, 11, 12).

Instructions:
1. Select Source Folder.
2. Paste shorthand sequence: "1210,1,5, 67, 347, 4728".
3. App interprets as: 1210, 1211, 1215, 1267, 1347, 4728.
4. Set Prefix (IMG_) and Extensions (JPG,CR2,ARW).
5. Click Process to copy/move those specific files.

GENERAL NOTES
-----------------------------------------
- The app never deletes your files and never replaces a file with the same name.
- 'Undo Last Move' puts moved or renamed files back. Copies and tags stay.
- Video Support: Videos play in external player (VLC recommended).
- Related Files: If enabled, sorting a JPG will also move the matching RAW/XMP file.

Credits:
-----------------------------------------
- Developed by Musaib Bin Bashir
- By TFPS for TFPS
- www.tfps.site
- Metadata Editing by Chand Aalam
"""
        text_area.insert("1.0", content)
        text_area.config(state="disabled") # Read-only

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

        for w in self.r_inner.winfo_children(): w.destroy()

        if self.renamer_files:
            self.show_image_renamer()
            threading.Thread(target=self.generate_thumbnails_renamer_thread, args=(self.renamer_generation,), daemon=True).start()
            self.load_saved_tags()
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

    def tag_subscene(self):
        """Tag Clip: keep this clip's sub-scene and Good tick (written into the MP4 when you PROCESS)."""
        if not self.renamer_files: return
        fname = self.renamer_files[self.current_renamer_index]
        if not video_tags.is_taggable(fname):
            messagebox.showinfo("Info", "Only MP4 files can be tagged.")
            return
        number = self.get_number(self.var_sub_no)
        if not number:
            messagebox.showerror("Error", "Enter a sub-scene number (1 or higher).")
            return
        self.file_subscenes[fname] = number
        self.file_good[fname] = self.var_good.get()
        if fname in self.ribbon_widgets_renamer:
            self.ribbon_widgets_renamer[fname].set_good(self.var_good.get())
        self.update_tag_label()
        self.schedule_save()

    def clear_subscene(self):
        if not self.renamer_files: return
        fname = self.renamer_files[self.current_renamer_index]
        if video_tags.is_taggable(fname):
            self.file_subscenes[fname] = 0
            self.update_tag_label()
            self.schedule_save()

    def is_good(self, fname):
        if fname in self.file_good: return self.file_good[fname]
        return self.saved_tags.get(fname, {}).get("good") == "True"

    def update_tag_label(self):
        if not self.renamer_files:
            self.lbl_clip_tags.config(text="")
            return
        fname = self.renamer_files[self.current_renamer_index]
        parts = []
        if fname in self.file_subscenes:
            number = self.file_subscenes[fname]
            scene = self.get_number(self.var_scene_no)
            if not number: parts.append("Sub-scene: will be removed")
            elif scene: parts.append("New: " + video_tags.subscene_label(scene, number))
            else: parts.append(f"New: sub-scene {number} (enter scene number)")
        self.var_good.set(self.is_good(fname))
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
        """Ctrl+D / Ctrl+M / Ctrl+T: jump to the Description, Comment or Take box."""
        if self.notebook.index(self.notebook.select()) != 1 or not self.renamer_files: return
        entry = self.note_entries[key]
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
        self.note_entries["take"].config(bg=self.entry_bg if ok else "#F4B6B6")

    # --- Sessions: progress is saved as you work ---
    def session_data(self):
        files = set(self.renamer_files)
        keep = lambda d: {k: v for k, v in d.items() if k in files}
        grouped = sum(1 for f in self.renamer_files if self.file_groups.get(f, shot_groups.UNASSIGNED) != shot_groups.UNASSIGNED)
        return {
            "status": sessions.ACTIVE,
            "scene": self.var_scene_no.get().strip(),
            "sub": self.var_sub_no.get().strip(),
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
        self.var_sub_no.set(str(data.get("sub") or "1"))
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
        self.exiftool_path = self.exiftool_path or video_tags.find_exiftool()
        if has_mp4 and not self.exiftool_path:
            messagebox.showerror("ExifTool not found", "ExifTool is needed to tag videos.\nInstall it with:\nwinget install OliverBetz.ExifTool")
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
        self.schedule_save()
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
        self.renamer_generation += 1  # stop thumbnail loading so no clip is held open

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
                    self.show_process_result(*data)
                    return
            self.root.after(100, poll)

        threading.Thread(target=work, daemon=True).start()
        poll()
        return True

    def show_process_result(self, done, failures):
        self.save_session_now()
        sessions.mark_processed(self.renamer_source_dir)
        self.report("Process", f"Processed {done} file(s).", failures)
        self.load_renamer_folder(self.renamer_source_dir, fresh=True)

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
        self.visual_generation += 1
        self.renamer_generation += 1
        try:
            restored, failures = self.journal.undo_last()
        except OSError as e:
            messagebox.showerror("Undo", str(e))
            return
        self.report("Undo", f"Put back {restored} file(s).", failures)
        if os.path.isdir(self.renamer_source_dir): self.load_renamer_folder(self.renamer_source_dir, fresh=True)
        if os.path.isdir(self.visual_source_dir): self.refresh_file_list()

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

    def generate_thumbnails_renamer_thread(self, generation):
        size = (112, 84)
        for idx, filename in enumerate(list(self.renamer_files)):
            if generation != self.renamer_generation: return
            filepath = os.path.join(self.renamer_source_dir, filename)
            thumb = self.create_thumbnail(filepath, size)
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

    def on_zoom(self, event, is_renamer=False):
        if not self.pil_image_raw: return
        if event.num == 5 or event.delta < 0: factor = 0.9
        else: factor = 1.1
        self.img_scale *= factor
        if self.img_scale < 0.1: self.img_scale = 0.1
        if self.img_scale > 10.0: self.img_scale = 10.0
        
        canvas = self.renamer_canvas if is_renamer else self.image_canvas
        canvas.delete("all")
        self.draw_canvas_image(canvas)
        
        # Redraw Overlays
        files = self.renamer_files if is_renamer else self.image_files
        idx = self.current_renamer_index if is_renamer else self.current_image_index
        if files:
            fname = files[idx]
            ext = os.path.splitext(fname)[1].lower()
            if ext in self.ext_vids: self.draw_video_overlay(canvas, fname)
            self.draw_filename_overlay(canvas, fname)

    def on_drag_start(self, event):
        event.widget.focus_set()  # clicking the preview leaves any text box
        self._drag_start_x = event.x
        self._drag_start_y = event.y
        self._drag_moved = 0

    def on_canvas_click(self, is_renamer):
        """A click (not a drag) on the big preview plays the video in the outside player."""
        if self._drag_moved > 4: return
        if is_renamer:
            if self.renamer_files and video_tags.is_video(self.renamer_files[self.current_renamer_index]):
                self.open_current_renamer()
        elif self.image_files and video_tags.is_video(self.image_files[self.current_image_index]):
            self.open_current_file()

    def on_drag_move(self, event, is_renamer=False):
        self._drag_moved += abs(event.x - self._drag_start_x) + abs(event.y - self._drag_start_y)
        if not self.pil_image_raw: return
        dx = event.x - self._drag_start_x
        dy = event.y - self._drag_start_y
        self.img_pos_x += dx
        self.img_pos_y += dy
        self._drag_start_x = event.x
        self._drag_start_y = event.y
        
        canvas = self.renamer_canvas if is_renamer else self.image_canvas
        canvas.delete("all")
        self.draw_canvas_image(canvas)

    def on_canvas_resize(self, event, is_renamer=False):
        if self.pil_image_raw:
            canvas = self.renamer_canvas if is_renamer else self.image_canvas
            self.draw_canvas_image(canvas)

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

    #       VISUAL SORTER (TAB 1) LOGIC
    def load_images_visual(self):
        folder = filedialog.askdirectory()
        if not folder: return
        self.visual_source_dir = folder
        self.lbl_visual_source.config(text=folder)
        if not self.visual_output_dir: self.lbl_visual_output.config(text="Same as Source (Default)")
        self.refresh_file_list()

    def select_output_folder(self):
        folder = filedialog.askdirectory()
        if folder:
            self.visual_output_dir = folder
            self.lbl_visual_output.config(text=folder)

    def refresh_file_list(self):
        if not self.visual_source_dir: return
        valid_exts = self.ext_imgs.union(self.ext_vids)
        try:
            files = [f for f in os.listdir(self.visual_source_dir) if os.path.splitext(f)[1].lower() in valid_exts]
            files.sort()
            self.image_files = files
        except Exception as e:
            messagebox.showerror("Error", str(e))
            return
        self.file_labels = {}
        self.file_renames_sorted = {}
        self.current_image_index = 0
        self.ribbon_widgets = {}
        self.visual_generation += 1
        for w in self.ribbon_inner.winfo_children(): w.destroy()
        if self.image_files:
            self.show_image()
            threading.Thread(target=self.generate_thumbnails_thread, args=(self.visual_generation,), daemon=True).start()
        else:
            self.pil_image_raw = None
            self.lbl_counter.config(text="0 / 0")
            self.image_canvas.delete("all")
            self.image_canvas.create_text(400, 300, text="No Media Found", fill="white")

    def show_image(self):
        if not self.image_files: return
        filename = self.image_files[self.current_image_index]
        self.lbl_counter.config(text=f"{self.current_image_index + 1} / {len(self.image_files)}")
        self.var_current_label.set(self.file_labels.get(filename, "Unmarked"))
        self.highlight_ribbon(self.ribbon_widgets, filename)
        if filename in self.ribbon_widgets:
             self.ensure_ribbon_visible(self.ribbon_widgets[filename], self.ribbon_canvas, self.ribbon_inner)
        self.display_media_on_canvas(self.image_canvas, self.visual_source_dir, filename)

    def prev_image(self):
        if self.current_image_index > 0:
            self.current_image_index -= 1
            self.show_image()

    def next_image(self):
        if self.current_image_index < len(self.image_files) - 1:
            self.current_image_index += 1
            self.show_image()
            
    def open_current_file(self):
        if not self.image_files: return
        fname = self.image_files[self.current_image_index]
        self.open_file_external(self.visual_source_dir, fname)

    def save_label(self):
        if not self.image_files: return
        fname = self.image_files[self.current_image_index]
        lbl = self.var_current_label.get()
        self.file_labels[fname] = lbl
        if fname in self.ribbon_widgets:
            color = self.colors.get(lbl, "#e0e0e0")
            self.ribbon_widgets[fname].set_color(color)

    def generate_thumbnails_thread(self, generation):
        size = (112, 84)
        for idx, filename in enumerate(list(self.image_files)):
            if generation != self.visual_generation: return
            filepath = os.path.join(self.visual_source_dir, filename)
            thumb = self.create_thumbnail(filepath, size)
            if thumb:
                self.root.after(10, self.add_ribbon_item, generation, idx, filename, thumb)
            if idx % 5 == 0: time.sleep(0.01)

    def add_ribbon_item(self, generation, idx, filename, thumb):
        if generation != self.visual_generation: return
        color = self.colors[self.file_labels.get(filename, "Unmarked")]
        f = RibbonItem(self.ribbon_inner, thumb, color, lambda: self.jump_to_file(filename))
        f.pack(side="left", padx=1)
        self.ribbon_widgets[filename] = f
        if filename == self.image_files[self.current_image_index]:
            f.set_selected(True)
            self.ensure_ribbon_visible(f, self.ribbon_canvas, self.ribbon_inner)

    def jump_to_file(self, filename):
        if filename in self.image_files:
            self.current_image_index = self.image_files.index(filename)
            self.show_image()
            
    def open_rename_dialog(self):
        if not self.image_files: return
        fname = self.image_files[self.current_image_index]
        base, ext = os.path.splitext(fname)
        dlg = tk.Toplevel(self.root)
        dlg.title("Rename File")
        dlg.geometry("400x350")
        ttk.Label(dlg, text=f"Current: {fname}", font=("Arial", 10, "bold")).pack(pady=10)
        f_inputs = ttk.Frame(dlg)
        f_inputs.pack(pady=5)
        ttk.Label(f_inputs, text="Prefix:").grid(row=0, column=0)
        e_prefix = ttk.Entry(f_inputs, width=15)
        e_prefix.grid(row=0, column=1, padx=5)
        ttk.Label(f_inputs, text="Name:").grid(row=1, column=0)
        e_base = ttk.Entry(f_inputs, width=25)
        e_base.insert(0, base)
        e_base.grid(row=1, column=1, padx=5, pady=5)
        ttk.Label(f_inputs, text="Suffix:").grid(row=2, column=0)
        e_suffix = ttk.Entry(f_inputs, width=15)
        e_suffix.grid(row=2, column=1, padx=5)
        var_mode = tk.StringVar(value="original")
        f_opts = ttk.LabelFrame(dlg, text="Apply To")
        f_opts.pack(fill="x", padx=20, pady=10)
        ttk.Radiobutton(f_opts, text="Rename Original File (Immediately)", variable=var_mode, value="original").pack(anchor="w", padx=10, pady=2)
        ttk.Radiobutton(f_opts, text="Rename Sorted File Only (On Sort)", variable=var_mode, value="sorted").pack(anchor="w", padx=10, pady=2)
        def do_rename():
            new_name_base = e_prefix.get() + e_base.get() + e_suffix.get()
            new_full_name = new_name_base + ext
            if var_mode.get() == "original":
                src = os.path.join(self.visual_source_dir, fname)
                dst = os.path.join(self.visual_source_dir, new_full_name)
                try:
                    batch = self.journal.start(f"Rename of {fname}")
                    safe_files.move_no_overwrite(src, dst)
                    self.journal.add(batch, src, dst)
                    self.image_files[self.current_image_index] = new_full_name
                    if fname in self.file_labels: self.file_labels[new_full_name] = self.file_labels.pop(fname)
                    if fname in self.ribbon_widgets: self.ribbon_widgets[new_full_name] = self.ribbon_widgets.pop(fname)
                    self.show_image() 
                    dlg.destroy()
                except Exception as e: messagebox.showerror("Rename Error", str(e))
            else:
                self.file_renames_sorted[fname] = new_full_name
                self.show_image()
                dlg.destroy()
        ttk.Button(dlg, text="Apply Rename", command=do_rename).pack(pady=10)

    def run_visual_sort(self):
        if not self.visual_source_dir: return
        out_root = self.visual_output_dir if self.visual_output_dir else self.visual_source_dir
        action = self.var_visual_action.get()
        labels = {f: l for f, l in self.file_labels.items() if l != "Unmarked"}
        if not labels:
            messagebox.showinfo("Sort Now", "No files are marked yet.")
            return
        red = sum(1 for l in labels.values() if l == "Red")
        message = f"{len(labels) - red} Green/Yellow file(s) will be {'moved' if action == 'move' else 'copied'}."
        if red: message += f"\n{red} Red file(s) will be moved to the Trash folder."
        if not self.confirm(message): return
        self.visual_generation += 1  # stop thumbnail loading so no file is held open
        try:
            done, failures = safe_files.sort_labelled(
                self.visual_source_dir, out_root, labels, self.file_renames_sorted, action,
                self.var_move_related.get(), self.ext_imgs | self.ext_vids, self.journal)
        except OSError as e:
            messagebox.showerror("Sort Now", str(e))
            return
        self.report("Sort Complete", f"Processed {done} file(s).", failures)
        self.refresh_file_list()

    #           TAB 3: SEQUENCE SORTER
    def init_sequence_tab(self):
        frame = self.tab_sequence
        ttk.Label(frame, text="Source Folder:").pack(anchor="w", padx=20, pady=(15, 0))
        f_src = ttk.Frame(frame)
        f_src.pack(fill="x", padx=20)
        self.seq_source = tk.StringVar()
        ttk.Entry(f_src, textvariable=self.seq_source).pack(side="left", fill="x", expand=True)
        ttk.Button(f_src, text="Browse", command=lambda: self.seq_source.set(filedialog.askdirectory())).pack(side="left")
        ttk.Label(frame, text="Sequence (e.g. 1210, 211, 15):").pack(anchor="w", padx=20, pady=(10, 0))
        self.seq_text = tk.Text(frame, height=5, font=("Arial", 10))
        self.seq_text.pack(fill="x", padx=20, pady=5)
        opts_frame = ttk.Frame(frame)
        opts_frame.pack(fill="x", padx=20, pady=5)
        ttk.Label(opts_frame, text="Prefix (e.g. IMG_):").grid(row=0, column=0, sticky="w")
        self.seq_prefix_var = tk.StringVar(value="IMG_")
        ttk.Entry(opts_frame, textvariable=self.seq_prefix_var, width=15).grid(row=1, column=0, sticky="w", padx=(0, 10))
        ttk.Label(opts_frame, text="Extensions (e.g. JPG,CR2):").grid(row=0, column=1, sticky="w")
        self.seq_ext_var = tk.StringVar(value="JPG,CR2,MP4,MOV")
        ttk.Entry(opts_frame, textvariable=self.seq_ext_var, width=25).grid(row=1, column=1, sticky="w")
        ttk.Label(frame, text="New Folder Name:").pack(anchor="w", padx=20, pady=(10,0))
        self.seq_target_name = tk.StringVar(value="Selected_Photos")
        ttk.Entry(frame, textvariable=self.seq_target_name).pack(fill="x", padx=20)
        self.seq_action_var = tk.StringVar(value="copy")
        f_act = ttk.Frame(frame)
        f_act.pack(fill="x", padx=20, pady=10)
        ttk.Radiobutton(f_act, text="Copy", variable=self.seq_action_var, value="copy").pack(side="left", padx=(0, 20))
        ttk.Radiobutton(f_act, text="Move", variable=self.seq_action_var, value="move").pack(side="left")
        ttk.Button(frame, text="Process Sequence", command=self.run_sequence_logic).pack(pady=10)
        self.seq_log = tk.Text(frame, height=10, state="disabled", bg="#f0f0f0", font=("Consolas", 9))
        self.seq_log.pack(fill="both", expand=True, padx=20, pady=(0, 10))

    def run_sequence_logic(self):
        if self.tagging_busy: return
        source_dir = self.seq_source.get()
        if not source_dir or not os.path.exists(source_dir): messagebox.showerror("Error", "Please select a valid source folder."); return
        raw_seq = self.seq_text.get("1.0", "end").strip()
        if not raw_seq: messagebox.showerror("Error", "Please enter a number sequence."); return
        prefix = self.seq_prefix_var.get().strip()
        exts = [e.strip().replace(".", "") for e in self.seq_ext_var.get().split(",") if e.strip()]
        target_dir = os.path.join(source_dir, self.seq_target_name.get().strip())
        action = self.seq_action_var.get()

        numbers = [x.strip() for x in raw_seq.replace("\n", ",").split(",") if x.strip()]
        last_full = ""
        wanted = []
        for num_str in numbers:
            if last_full and len(num_str) < len(last_full): last_full = last_full[:len(last_full) - len(num_str)] + num_str
            else: last_full = num_str
            wanted += [f"{prefix}{last_full}.{ext}" for ext in exts]
        wanted = list(dict.fromkeys(wanted))

        found = sum(1 for f in wanted if os.path.isfile(os.path.join(source_dir, f)))
        if not self.confirm(f"{found} file(s) will be {'moved' if action == 'move' else 'copied'} to:\n{target_dir}"): return
        try:
            os.makedirs(target_dir, exist_ok=True)
            batch = self.journal.start(f"Sequence move in {source_dir}")
        except OSError as e:
            messagebox.showerror("Error", f"Could not start: {e}")
            return
        self.tagging_busy = True
        threading.Thread(target=self.process_seq_files, args=(source_dir, target_dir, wanted, action, batch), daemon=True).start()

    def process_seq_files(self, source_dir, target_dir, wanted, action, batch):
        self.log_seq("Starting processing...")
        success = missing = skipped = 0
        try:
            for filename in wanted:
                src_path = os.path.join(source_dir, filename)
                dst_path = os.path.join(target_dir, filename)
                if not os.path.isfile(src_path):
                    self.log_seq(f"[MISSING] {filename}"); missing += 1
                    continue
                try:
                    if action == "move":
                        safe_files.move_no_overwrite(src_path, dst_path)
                        self.journal.add(batch, src_path, dst_path)
                        self.log_seq(f"[MOVED] {filename}")
                    else:
                        safe_files.copy_no_overwrite(src_path, dst_path)
                        self.log_seq(f"[COPIED] {filename}")
                    success += 1
                except OSError as e:
                    self.log_seq(f"[SKIPPED] {filename}: {e}"); skipped += 1
        finally:
            self.tagging_busy = False
        self.log_seq("-" * 30)
        self.log_seq(f"Done! Success: {success}, Missing: {missing}, Skipped: {skipped}")
        messagebox.showinfo("Complete", f"Operation finished.\nSuccess: {success}\nMissing: {missing}\nSkipped: {skipped}")

    def log_seq(self, message):
        self.seq_log.config(state="normal")
        self.seq_log.insert("end", message + "\n")
        self.seq_log.see("end")
        self.seq_log.config(state="disabled")

if __name__ == "__main__":
    root = tk.Tk()
    app = PhotoOrganizerApp(root)
    root.mainloop()
