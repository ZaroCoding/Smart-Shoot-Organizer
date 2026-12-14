"""File moves that never overwrite or delete, plus the record used by Undo."""

import errno
import hashlib
import json
import os
import shutil
from datetime import datetime

JOURNAL_PATH = os.path.join(os.path.expanduser("~"), ".smart_shoot_organizer", "undo.json")


def _same_file(a, b):
    return os.path.exists(b) and os.path.samefile(a, b)


def _refuse_existing(target):
    if os.path.lexists(target):
        raise FileExistsError(f"{os.path.basename(target)} is already in {os.path.dirname(target)}")


def _digest(path):
    sha = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            sha.update(block)
    return sha.digest()


def copy_no_overwrite(source, target):
    _refuse_existing(target)
    with open(source, "rb") as reader, open(target, "xb") as writer:
        try:
            shutil.copyfileobj(reader, writer, 4 * 1024 * 1024)
        except BaseException:
            writer.close()
            os.remove(target)  # only the unfinished copy made just now
            raise
    shutil.copystat(source, target)


def move_no_overwrite(source, target):
    # A change of letter case only ("a.jpg" -> "A.jpg") is the same file.
    if not _same_file(source, target):
        _refuse_existing(target)
    try:
        os.rename(source, target)
    except OSError as error:
        if error.errno != errno.EXDEV and getattr(error, "winerror", None) != 17:
            raise
        # Moving to another drive: the original goes only once the copy is proven identical.
        copy_no_overwrite(source, target)
        if _digest(source) != _digest(target):
            raise OSError(f"Copy of {os.path.basename(source)} did not match; the original was kept")
        os.remove(source)


class Journal:
    """Remembers moves, grouped by button press, so they can be reversed."""

    def __init__(self, path=None):
        self.path = path or JOURNAL_PATH

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return []

    def _save(self, batches):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        temp = self.path + ".tmp"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(batches[-50:], handle, ensure_ascii=False, indent=1)
        os.replace(temp, self.path)

    def start(self, label):
        self._save(self._load())  # fail before moving anything if the record can't be written
        return {"id": datetime.now().isoformat(), "label": label,
                "time": datetime.now().strftime("%d %b %H:%M"), "moves": []}

    def add(self, batch, source, target):
        """Saved after every move, so an interrupted run can still be undone."""
        batch["moves"].append([os.path.abspath(source), os.path.abspath(target)])
        batches = [b for b in self._load() if b["id"] != batch["id"]]
        self._save(batches + [batch])

    def last(self):
        batches = self._load()
        return batches[-1] if batches else None

    def undo_last(self):
        """Returns (restored_count, [(name, reason)]). Failed moves stay on record."""
        batches = self._load()
        if not batches:
            return 0, []
        batch = batches.pop()
        restored, failures, remaining = 0, [], []
        for source, target in reversed(batch["moves"]):
            try:
                if not os.path.exists(target):
                    raise OSError(f"Not found in {os.path.dirname(target)}")
                os.makedirs(os.path.dirname(source), exist_ok=True)
                move_no_overwrite(target, source)
                restored += 1
            except OSError as error:
                failures.append((os.path.basename(target), str(error)))
                remaining.insert(0, [source, target])
        if remaining:
            batch["moves"] = remaining
            batches.append(batch)
        self._save(batches)
        return restored, failures

