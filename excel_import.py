"""Read back a clip log exported with "Export as Excel".

Only reads and checks the sheet; the app decides what to do with the values.
"""

import os
import re

HEADERS = ["Scene", "Sub-scene", "Original name", "Renamed name", "Shot type",
           "Good", "Take", "Description", "Comment"]
FIELDS = ("group", "subscene", "good", "take", "description", "comment")
NOTE_ONLY = ("subscene", "good", "take", "description", "comment")  # only MP4s can hold these
UNASSIGNED = "Unassigned"

_SCENE = re.compile(r"^(?:scene)?\s*0*(\d{1,3})$", re.IGNORECASE)
_SUB = re.compile(r"^(?:scene\d+_)?(?:subscene)?\s*0*(\d{1,3})$", re.IGNORECASE)


class SheetError(Exception):
    """The sheet cannot be used at all (missing columns, mixed scenes, unreadable file)."""


def _text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return re.sub(r"\s*[\r\n]+\s*", " ", str(value)).strip()


def _number(text, pattern):
    match = pattern.match(text)
    if not match:
        return None
    number = int(match.group(1))
    return number if 1 <= number <= 999 else None


def read(path, files):
    """Read the sheet at `path` and match its rows to `files` (names in the open folder).

    Returns a dict:
      scene     - the scene number all rows agree on, or None
      clips     - {file name: {field: value}} with only the cells that hold something.
                  group is a name, subscene/take are ints, good is True, description/comment are text.
      unmatched - [(row number, name)] rows that match no clip in the folder
      problems  - [(row number, message)] cells that were skipped
      shot_types - every shot type named, in the order met
    Raises SheetError when the sheet cannot be used.
    """
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise SheetError("Excel import needs openpyxl.\nRun: pip install openpyxl")
    try:
        book = load_workbook(path, read_only=True, data_only=True)
    except Exception as e:
        raise SheetError(f"Could not open the file (is it open in Excel?):\n{e}")
    try:
        rows = list(book.active.iter_rows(values_only=True))
    finally:
        book.close()
    if not rows:
        raise SheetError("The sheet is empty.")

    header = [_text(v).lower() for v in rows[0]]
    columns = {}
    for name in HEADERS:
        if name.lower() in header:
            columns[name] = header.index(name.lower())
    missing = [name for name in HEADERS if name not in columns]
    if missing:
        raise SheetError("This sheet is missing these columns:\n\n  " + "\n  ".join(missing) +
                           "\n\nUse a sheet made with 'Export as Excel'. The first row must hold the column names.")

    by_name = {}
    for f in files:
        by_name.setdefault(f, f)
        by_name.setdefault(os.path.normcase(f), f)

    def find(name):
        return by_name.get(name) or by_name.get(os.path.normcase(name)) if name else None

    clips, unmatched, problems, new_groups = {}, [], [], []
    scenes = {}  # scene number -> [row numbers]
    for number, row in enumerate(rows[1:], start=2):
        cell = lambda name: _text(row[columns[name]]) if columns[name] < len(row) else ""
        if not any(_text(v) for v in row):
            continue
        original, renamed = cell("Original name"), cell("Renamed name")
        fname = find(original) or find(renamed)
        if not fname:
            unmatched.append((number, original or renamed or "(no name)"))
            continue

        scene_text = cell("Scene")
        if scene_text:
            scene = _number(scene_text, _SCENE)
            if scene is None:
                problems.append((number, f"Scene '{scene_text}' is not a scene number"))
            else:
                scenes.setdefault(scene, []).append(number)

        values = {}
        group = cell("Shot type")
        if group and group.lower() != UNASSIGNED.lower():
            values["group"] = group
        sub_text = cell("Sub-scene")
        if sub_text:
            sub = _number(sub_text, _SUB)
            if sub is None:
                problems.append((number, f"Sub-scene '{sub_text}' is not a number from 1 to 999"))
            else:
                values["subscene"] = sub
        good = cell("Good")
        if good:
            if good.lower() in ("yes", "y", "true", "1", "good", "✓"):
                values["good"] = True
            elif good.lower() not in ("no", "n", "false", "0"):
                problems.append((number, f"Good '{good}' should be Yes or empty"))
        take_text = cell("Take")
        if take_text:
            take = int(take_text) if take_text.isdecimal() and 1 <= int(take_text) <= 999 else None
            if take is None:
                problems.append((number, f"Take '{take_text}' is not a whole number from 1 to 999"))
            else:
                values["take"] = take
        for key, name in (("description", "Description"), ("comment", "Comment")):
            if cell(name):
                values[key] = cell(name)

        if values.get("group") and values["group"] not in new_groups:
            new_groups.append(values["group"])
        clips.setdefault(fname, {}).update(values)

    if len(scenes) > 1:
        detail = "\n".join(f"  scene{s:02d}: row(s) {', '.join(map(str, r[:10]))}{' ...' if len(r) > 10 else ''}"
                           for s, r in sorted(scenes.items()))
        raise SheetError("The Scene column holds more than one scene:\n\n" + detail +
                           "\n\nOne folder is one scene. Fix the sheet so every row has the same scene.")
    return {
        "scene": next(iter(scenes)) if scenes else None,
        "clips": clips,
        "unmatched": unmatched,
        "problems": problems,
        "shot_types": new_groups,  # every shot type named; the app adds the ones it lacks
    }
