"""Saved sessions for the Organizer: what you set but have not processed yet.

Each session is kept twice:
  * inside the footage folder, in a hidden `.smartshoot` folder (the main copy, it travels with the clips)
  * in your user profile (a backup, and the list shown in "Sessions...")
Whichever copy is newer wins, so a folder you cannot write to still keeps your work.

`.smartshoot/process_log.txt` next to it records every PROCESS run and Excel import, failures included.
"""

import hashlib
import json
import os
import sys
from datetime import datetime

SESSIONS_DIR = os.path.join(os.path.expanduser("~"), ".smart_shoot_organizer", "sessions")
FOLDER_DIR = ".smartshoot"
FOLDER_FILE = "session.json"
LOG_FILE = "process_log.txt"
ACTIVE = "active"
PROCESSED = "processed"


def _path(folder, directory=None):
    key = os.path.normcase(os.path.abspath(folder))
    name = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".json"
    return os.path.join(directory or SESSIONS_DIR, name)


def folder_path(folder):
    """The hidden copy inside the footage folder."""
    return os.path.join(folder, FOLDER_DIR, FOLDER_FILE)


def log_path(folder):
    return os.path.join(folder, FOLDER_DIR, LOG_FILE)


def _make_hidden_dir(folder):
    hidden = os.path.join(folder, FOLDER_DIR)
    if not os.path.isdir(hidden):
        os.makedirs(hidden, exist_ok=True)
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.kernel32.SetFileAttributesW(hidden, 0x2)  # FILE_ATTRIBUTE_HIDDEN
            except Exception:
                pass
    return hidden


def _read(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) and data.get("folder") else None
    except (OSError, ValueError):
        return None


def _write(path, record):
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=1)
    os.replace(temp, path)


def load(folder, directory=None):
    """The saved session for this folder, or None. The newer of the two copies; the folder copy on a tie."""
    in_folder = _read(folder_path(folder))
    if in_folder:
        in_folder["folder"] = os.path.abspath(folder)  # the folder may have been moved or opened on another PC
    in_profile = _read(_path(folder, directory))
    if in_folder and in_profile:
        return in_profile if in_profile.get("updated", "") > in_folder.get("updated", "") else in_folder
    return in_folder or in_profile


def save(folder, data, directory=None):
    """Write the session for `folder` to both places. `data` holds the state; folder, time and status are added here.

    Fails only if neither copy could be written.
    """
    record = dict(data)
    record["folder"] = os.path.abspath(folder)
    record["updated"] = datetime.now().isoformat(timespec="microseconds")
    record.setdefault("status", ACTIVE)
    written = False
    error = None
    try:
        _make_hidden_dir(folder)
        _write(folder_path(folder), record)
        written = True
    except OSError as e:
        error = e
    try:
        path = _path(folder, directory)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _write(path, record)
        written = True
    except OSError as e:
        error = e
    if not written:
        raise error


def mark_processed(folder, directory=None):
    data = load(folder, directory)
    if data:
        data["status"] = PROCESSED
        save(folder, data, directory)


def remove(folder, directory=None):
    for path in (_path(folder, directory), folder_path(folder)):
        try:
            os.remove(path)
        except OSError:
            pass


def list_all(directory=None):
    """Every saved session, newest first."""
    folder = directory or SESSIONS_DIR
    found = []
    try:
        names = os.listdir(folder)
    except OSError:
        return found
    for name in names:
        if not name.endswith(".json"):
            continue
        data = _read(os.path.join(folder, name))
        if data:
            found.append(data)
    found.sort(key=lambda d: d.get("updated", ""), reverse=True)
    return found


def append_log(folder, lines):
    """Add a block of lines to the folder's process_log.txt. Never raises: logging must not stop the work."""
    try:
        _make_hidden_dir(folder)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path(folder), "a", encoding="utf-8") as handle:
            handle.write(f"===== {stamp} =====\n")
            for line in lines:
                handle.write(line + "\n")
            handle.write("\n")
        return True
    except OSError:
        return False
