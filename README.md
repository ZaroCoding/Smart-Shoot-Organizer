# **Smart Shoot Organizer \- User Guide**

This tool was originally made to reduce post-shoot workload in Inter IIT Photography and SFM. Hope this helps you as well in your shoots.

## **What's New**

### **v3.1.1**
* Smaller download (about 79 MB instead of 228 MB) and a full test suite for the Group & Renamer tab (`python -m unittest discover -s tests`).

### **v3.1.0**
* **Sessions:** progress is saved automatically per folder, so closing the app by mistake loses nothing. Pick the session at start-up or with **Sessions...**.
* **Export as Excel:** one row per clip with scene, sub-scene, original and renamed name, shot type, Good, take, description and comment.
* **Rename options:** Don't rename, Rename all clips, or Rename only clips that have a group.
* **Tag Clip** now sits next to Good and keeps the sub-scene and Good tick together. Take sits beside Sub-scene, and the Comment box is bigger.
* Click the big preview of a video to play it in your outside player. New shortcuts: Ctrl+D, Ctrl+M, Ctrl+T.

### **Earlier**

### **Metadata editing for Premiere Pro**
* Tags are written inside MP4 files and show up in Premiere's Metadata panel:

  | Premiere field | Example | Set by |
  | :---- | :---- | :---- |
  | Scene | scene01 | Scene number box |
  | Shot | Close up | Group buttons |
  | Log Note | scene01\_subScene02 | Sub-scene box (optional) |
  | Good | ticked | Good checkbox (optional) |
  | Description | Hero walks to the door | Description box (optional) |
  | Comment | Actor missed a line | Comment box (optional) |
  | Take | 3 | Take box (optional, whole number) |

* Shot groups replace Group 1 to 5: **Wide, Medium, Close up, Insert, BTS, Trash**.
* **Your own groups:** click **Edit Groups...** to add, rename, recolour or delete your own shot groups (for example Drone). They are kept for every shoot. The six built-in groups can't be changed.
* One **PROCESS** button tags every MP4 and moves all groups into their folders at once, with a reminder about clips that have no group. Renaming is optional: it puts the scene in front of each grouped video's own name (`C0001.MP4` becomes `scene01_C0001.MP4`, extension unchanged). Photos keep their names.
* Tags already in a file are shown when you reopen its folder.
* The footage is checked to be identical before a tagged file replaces the original.

### **Your files are protected**
* **Nothing is deleted.** Red files in the Visual Sorter now move to a Trash folder.
* **Nothing is overwritten.** If a name already exists, both files are left as they are and you are told. This also applies to `SmartPhotoMover.ps1`.
* **Related files** must match the name exactly: IMG\_1 no longer picks up IMG\_10.
* **Are you sure?** PROCESS, SORT NOW and Process Sequence ask before changing files, with No as the default.
* **Undo Last Move** puts moved or renamed files back, even after restarting the app. Tags and copies stay.

### **Easier to use**
* The selected clip in the bottom strip is bigger and has a border.
* Good clips show a ✓ on their thumbnail.
* New shortcuts: Ctrl+G (Good), Ctrl+Enter (sub-scene), Ctrl+6 (Trash).

## **Installation**

Run from source with Python:

    pip install -r requirements.txt
    python photo_organizer.py

To build a Windows `.exe`:

    pip install pyinstaller
    pyinstaller SmartShootOrganizer.spec

### **Prerequisites**

* **ExifTool (needed for tagging):** `winget install OliverBetz.ExifTool`. It is not included in the `.exe`.
* **VLC Media Player (Recommended):** For the best video playback experience, please ensure [VLC Media Player](https://www.videolan.org/) is installed on your system. The app will automatically detect it.

## 

## **How to Use**

### **Tab 1: Visual Sorter**

*Best for: Choosing good and bad photos/videos after shoot*

1. **Configuration:**  
   * Click **Select Source** to pick the folder containing your photos/videos.  
   * (Optional) Click **Select Destination** if you want the sorted folders to be created somewhere else.  
2. **Review:**  
   * Use **Arrow Keys** or on-screen buttons to browse.  
   * **Zoom:** Use your mouse scroll wheel to zoom in/out. Click and drag to pan around.  
3. **Labeling:**  
   * **Green (1):** Keepers.  
   * **Yellow (2):** Maybe / Review Later.  
   * **Trash/Red (3):** Moved to a Trash folder. Nothing is deleted.  
4. **Action:**  
   * Choose whether to **Move** or **Copy** the Green/Yellow files.  
   * Click **SORT NOW** to process the folder. After you confirm, Red files move to Trash and Green/Yellow files are organized into subfolders. **Undo Last Move** puts moved files back.

### **Tab 2: Smart Group & Renamer**

*Best for: Tagging one scene's clips and sorting them into shot folders.*

Needs [ExifTool](https://exiftool.org/) (`winget install OliverBetz.ExifTool`).

1. **Load Media:** Select one scene's folder.
2. **Scene number:** Type it once (saved as scene01).
3. **Sub-scene (optional):** Set a number, tick **Good** (Ctrl+G) for good takes, then click **Tag Clip** or press Ctrl+Enter. Tag Clip keeps the sub-scene and the Good tick.
4. **Group:** Wide, Medium, Close up, Insert, BTS or Trash (Ctrl+1 to Ctrl+6).
5. **Take (optional):** Sits next to Sub-scene. Ctrl+T jumps to it.
6. **Clip Notes (optional):** Type a Description (Ctrl+D) or Comment (Ctrl+M; the box is bigger and saved as one line). They save as you type. Notes already in a clip are shown; empty a box to remove that note. Press Enter or Esc to leave a box.
7. **Your own groups (optional):** **Edit Groups...** adds groups after the built-in six. The first four get Ctrl+7, 8, 9 and 0. Renaming or deleting a group never touches folders on disk.
8. **PROCESS:** Check the summary, pick a rename option (**Don't rename**, **Rename all clips**, or **Rename only clips that have a group**), Continue, then confirm.
9. **Export as Excel:** Saves every clip (scene, sub-scene, original and renamed name, shot type, Good, take, description, comment) to an .xlsx file.
10. **Sessions:** Progress is saved automatically per folder. Closed the app by mistake? Pick the session from the list at start-up (or **Sessions...**) and carry on. Processed sessions stay in the list, greyed out.

Clicking the big preview of a video plays it in your outside player (VLC if installed).

MP4 files get these tags inside the file: **Scene** (scene01), **Shot** (group name) and **Log Note** (scene01\_subScene01), plus **Good**, **Description**, **Comment** and **Take** when set. Grouped files move into a folder named after the group. Nothing is deleted or overwritten, and XML files are left alone. Tag clips before importing them into Premiere Pro.

> **⚠️ Close other programs using your clips before you press PROCESS.**
> If another program has a clip open, Windows won't let the app update it, and the clip is skipped with this error:
>
> `[WinError 5] Access is denied: '...\CLIP.__tagging__.MP4' -> '...\CLIP.MP4'`
>
> Common causes:
> * **OneDrive / Google Drive / Dropbox sync:** if your footage is in a synced folder, **pause syncing** while you process (OneDrive: tray icon → Pause syncing).
> * **Premiere Pro or another editor** with the clips imported in an open project.
> * **A video player** (VLC, Media Player) still open on a clip, even if paused.
>
> Your original clips are not changed when this happens. Close the program that's using them, then press **PROCESS** again to finish the skipped clips.

### **Tab 3: Sequence Sorter**

*Best for: When you have chosen photos/videos already and have shorthand numbers of files.*

1. **Select Source:** Browse to the folder containing your files.  
2. **Input Sequence:** Paste your shorthand notes.  
   * *Example:* 1210, 1, 5, 27, 64, 346, 2130  
   * *Interpretation:* The app reads this as 1210, 1211, 1215, 1227, 1264, 1346, 2130\.  
3. **Settings:** Enter the **Prefix** (e.g., IMG\_,RAN, DSC0,..) and **Extensions** (.JPG/.CR2/.ARW/.MOV/…) to match your camera's files.  
4. **Process:** Click the button to batch Copy/Move just those specific files to a new folder.

## 

## **Keyboard Shortcuts**

| Action | Key |
| :---- | :---- |
| **Previous Image** | Left Arrow |
| **Next Image** | Right Arrow |
| **Open File (Ext. Player)** | P |
| **Mark Green / Wide** | Ctrl \+ 1 |
| **Mark Yellow / Medium** | Ctrl \+ 2 |
| **Mark Red / Close up** | Ctrl \+ 3 |
| **Insert / BTS / Trash** | Ctrl \+ 4 / 5 / 6 |
| **Your own groups 1-4** | Ctrl \+ 7 / 8 / 9 / 0 |
| **Tag Sub-scene** | Ctrl \+ Enter |
| **Good** | Ctrl \+ G |
| **Description / Comment / Take box** | Ctrl \+ D / M / T |
| **Zoom** | Scroll Wheel |

## **Credits**

* Developed by Musaib Bin Bashir
* By TFPS for TFPS, [www.tfps.site](http://www.tfps.site)
* Metadata Editing by Chand Aalam
