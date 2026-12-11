"""Saved sessions for the Group & Renamer tab: one small file per source folder.

A session remembers the groups, tags and notes you set but have not processed yet,
so closing the app by mistake loses nothing.
"""

import hashlib
import json
import os
from datetime import datetime

SESSIONS_DIR = os.path.join(os.path.expanduser("~"), ".smart_shoot_organizer", "sessions")
ACTIVE = "active"
PROCESSED = "processed"


def _path(folder, directory=None):
    key = os.path.normcase(os.path.abspath(folder))
    name = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".json"
    return os.path.join(directory or SESSIONS_DIR, name)


def load(folder, directory=None):
    """The saved session for this folder, or None."""
    try:
        with open(_path(folder, directory), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) and data.get("folder") else None
    except (OSError, ValueError):
        return None


def save(folder, data, directory=None):
    """Write the session for `folder`. `data` holds the state; folder, time and status are added here."""
    path = _path(folder, directory)
    record = dict(data)
    record["folder"] = os.path.abspath(folder)
    record["updated"] = datetime.now().isoformat(timespec="seconds")
    record.setdefault("status", ACTIVE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=1)
    os.replace(temp, path)


def mark_processed(folder, directory=None):
    data = load(folder, directory)
    if data:
        data["status"] = PROCESSED
        save(folder, data, directory)


def remove(folder, directory=None):
    try:
        os.remove(_path(folder, directory))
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
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("folder"):
            found.append(data)
    found.sort(key=lambda d: d.get("updated", ""), reverse=True)
    return found
