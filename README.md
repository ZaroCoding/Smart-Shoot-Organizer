# **Smart Footage Organizer \- User Guide**

Tag, group and rename a day's footage for Premiere Pro. This tool was originally made to reduce post-shoot workload in Inter IIT Photography and SFM. Hope this helps you as well in your shoots.

## **What's New**

### **v4.0.0**
* **New name:** Smart Shoot Organizer is now **Smart Footage Organizer**. The app has two tabs: **Organizer** and **Help**. The Visual Sorter, the Sequence Sorter and `SmartPhotoMover.ps1` are gone.
* **No more lost work after an error:** if some clips fail during PROCESS, they keep their group, sub-scene, Good, take and notes. Press PROCESS again and only those clips are done.
* **Folder log:** your session is saved in a hidden `.smartshoot` folder inside the footage folder (and in your user profile as a backup). `.smartshoot\process_log.txt` lists every PROCESS run and import, including what failed and why.
* **Import from Excel...** (top bar): read back a sheet made with Export as Excel. Choose **Excel wins**, **Keep my saved work** or **Fill the gaps**.
* **Tagging is automatic:** the Tag Clip and Clear buttons are gone. Sub-scene, Take and Good save the moment you change them.
* **Sub-scene and Take are counters:** empty means no tag. Up adds one (empty becomes 1), Down takes one off (1 becomes empty), Backspace or Delete empties the box. **Ctrl+S** jumps to Sub-scene.
* **New Help tab** with every feature and shortcut.

### **v3.1.1**
* Smaller download (about 79 MB instead of 228 MB) and a full test suite (`python -m unittest discover -s tests`).

### **v3.1.0**
* **Sessions**, **Export as Excel**, the three rename options, and click-to-play on the preview.

### **Earlier: metadata editing for Premiere Pro**
* Tags are written inside MP4 files and show up in Premiere's Metadata panel:

  | Premiere field | Example | Set by |
  | :---- | :---- | :---- |
  | Scene | scene01 | Scene number box |
  | Shot | Close up | Group buttons |
  | Log Note | scene01\_subScene02 | Sub-scene counter (optional) |
  | Good | ticked | Good checkbox (optional) |
  | Description | Hero walks to the door | Description box (optional) |
  | Comment | Actor missed a line | Comment box (optional) |
  | Take | 3 | Take counter (optional, 1-999) |

* The footage is checked to be identical before a tagged file replaces the original.
* **Nothing is deleted or overwritten.** Trash is an ordinary folder. If a name already exists, both files are left as they are and you are told.
* **Undo Last Move** puts moved or renamed files back, even after restarting the app. Tags stay.

## **Installation**

Run from source with Python:

    pip install -r requirements.txt
    python photo_organizer.py

To build a Windows `.exe`:

    pip install pyinstaller
    pyinstaller SmartFootageOrganizer.spec

### **Prerequisites**

* **ExifTool (needed for tagging):** the app offers to download it the first time. Or install it yourself: `winget install OliverBetz.ExifTool`.
* **VLC Media Player (recommended):** for video playback. The app finds it automatically.

## **How to Use**

*One folder = one scene.*

1. **Select Source Folder:** pick one scene's folder. If you worked on it before, your session comes back.
2. **Scene number:** type it once (saved as scene01).
3. **Group:** Wide, Medium, Close up, Insert, BTS or Trash (Ctrl+1 to Ctrl+6).
4. **Sub-scene and Take (optional):** counters. Type a number or use Up / Down. Empty means no tag. Ctrl+S and Ctrl+T jump to them.
5. **Good (optional):** tick it or press Ctrl+G. It's saved at once and shows as a ✓ on the thumbnail.
6. **Clip Notes (optional):** Description (Ctrl+D) and Comment (Ctrl+M). They save as you type. Notes already in a clip are shown; empty a box to remove that note. Enter or Esc leaves a box.
7. **Your own groups (optional):** **Edit Groups...** adds groups after the built-in six. The first four get Ctrl+7, 8, 9 and 0.
8. **PROCESS:** check the summary, pick a rename option (**Don't rename**, **Rename all clips**, or **Rename only clips that have a group**), Continue, then confirm. Renaming puts the scene in front: `C0001.MP4` becomes `scene01_C0001.MP4`. Photos keep their names.
9. **Export as Excel:** saves every clip to an .xlsx file.
10. **Import from Excel...:** reads such a sheet back. All nine exported columns must be there (in any order); the app tells you which are missing. Rows are matched by Original name, or Renamed name. Then choose:
    * **Excel wins:** every filled Excel cell replaces what's saved.
    * **Keep my saved work:** only clips with nothing saved yet get the Excel values.
    * **Fill the gaps:** saved values stay; Excel fills only the empty ones.

    Unknown shot types become new groups. Rows that match no clip and cells that can't be used are listed. Nothing is written to the files until you press PROCESS.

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
> Your original clips are not changed when this happens, and they keep all their settings. Close the program that's using them, then press **PROCESS** again to finish the skipped clips. The full list is in `.smartshoot\process_log.txt`.

## **Keyboard Shortcuts**

| Action | Key |
| :---- | :---- |
| **Previous / next clip** | Left / Right Arrow |
| **Open clip in your player** | P |
| **Wide / Medium / Close up** | Ctrl \+ 1 / 2 / 3 |
| **Insert / BTS / Trash** | Ctrl \+ 4 / 5 / 6 |
| **Your own groups 1-4** | Ctrl \+ 7 / 8 / 9 / 0 |
| **Good** | Ctrl \+ G |
| **Sub-scene / Take box** | Ctrl \+ S / T |
| **Description / Comment box** | Ctrl \+ D / M |
| **In Sub-scene or Take: one up / one down** | Up / Down Arrow (1 then Down = empty) |
| **In Sub-scene or Take: empty the box** | Backspace / Delete |
| **Leave a box** | Enter / Esc |
| **Zoom** | Scroll Wheel |

## **Credits**

* Idea by Musaib Bin Bashir
* By TFPS for TFPS, [www.tfps.site](http://www.tfps.site)
* Metadata Editing by Chand Aalam
