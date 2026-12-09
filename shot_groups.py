"""The list of shot groups: six built-in ones that never change, plus the user's own.

The user's groups are saved for the whole app in a small JSON settings file.
"""

import json
import os
import sys

BUILT_IN = [
    ("Wide", "#82181A"),
    ("Medium", "#F3397B"),
    ("Close up", "#FFD900"),
    ("Insert", "#178236"),
    ("BTS", "#0343CE"),
    ("Trash", "#555555"),
]
UNASSIGNED = "Unassigned"
UNASSIGNED_COLOR = "#e0e0e0"
BAD_CHARS = '\\/:*?"<>|'
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}

# Offered, in order, to new groups; ones already in use are skipped.
_SUGGESTED = ["#E8710A", "#7B1FA2", "#00897B", "#6D4C41", "#C0CA33", "#1E88E5",
              "#D81B60", "#43A047", "#5E35B1", "#F4511E", "#00ACC1", "#8D6E63"]


def _settings_path():
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        root = os.path.join(os.environ["APPDATA"], "SmartShootOrganizer")
    else:
        root = os.path.join(os.path.expanduser("~"), ".smart_shoot_organizer")
    return os.path.join(root, "groups.json")


SETTINGS_PATH = _settings_path()


def is_built_in(name):
    return any(name == built for built, _ in BUILT_IN)


def text_color(background):
    """Black or white, whichever reads better on the given #rrggbb colour."""
    r, g, b = (int(background[i:i + 2], 16) for i in (1, 3, 5))
    return "black" if (r * 299 + g * 587 + b * 114) / 1000 > 150 else "white"


class GroupList:
    def __init__(self, path=SETTINGS_PATH):
        self.path = path
        self.custom = []  # [(name, colour)]
        self.load()

    # --- reading ---
    def all(self):
        return BUILT_IN + self.custom

    def names(self):
        return [name for name, _ in self.all()]

    def color(self, name):
        if name == UNASSIGNED:
            return UNASSIGNED_COLOR
        return dict(self.all()).get(name, UNASSIGNED_COLOR)

    def suggest_color(self):
        used = {colour.upper() for _, colour in self.all()}
        for colour in _SUGGESTED:
            if colour.upper() not in used:
                return colour
        return _SUGGESTED[len(self.custom) % len(_SUGGESTED)]

    def check_name(self, name, ignore=None):
        """Return an error message, or None if `name` can be used. `ignore` is the group being renamed."""
        if not name:
            return "Enter a name."
        if name.lower() == UNASSIGNED.lower():
            return f"'{UNASSIGNED}' cannot be used as a group name."
        if any(c in BAD_CHARS for c in name) or name.endswith((".", " ")):
            return f"Group names become folder names, so they cannot contain {' '.join(BAD_CHARS)} or end with a dot."
        if name.split(".")[0].upper() in _RESERVED:
            return f"'{name}' is a name Windows keeps for itself and cannot be a folder."
        for existing in self.names():
            if existing != ignore and existing.lower() == name.lower():
                return f"There is already a group called '{existing}'."
        return None

    # --- changing (custom groups only) ---
    def add(self, name, colour):
        name = name.strip()
        error = self.check_name(name)
        if error:
            raise ValueError(error)
        self.custom.append((name, colour))
        self.save()

    def rename(self, old, new):
        new = new.strip()
        self._index(old)
        error = self.check_name(new, ignore=old)
        if error:
            raise ValueError(error)
        i = self._index(old)
        self.custom[i] = (new, self.custom[i][1])
        self.save()

    def recolor(self, name, colour):
        i = self._index(name)
        self.custom[i] = (name, colour)
        self.save()

    def delete(self, name):
        del self.custom[self._index(name)]
        self.save()

    def _index(self, name):
        if is_built_in(name):
            raise ValueError("Built-in groups cannot be changed.")
        for i, (existing, _) in enumerate(self.custom):
            if existing == name:
                return i
        raise ValueError(f"No group called '{name}'.")

    # --- storage ---
    def load(self):
        self.custom = []
        try:
            with open(self.path, encoding="utf-8") as handle:
                saved = json.load(handle).get("custom", [])
        except (OSError, ValueError, AttributeError):
            return  # no settings yet, or unreadable: start with the built-in groups only
        for entry in saved:
            try:
                name, colour = str(entry["name"]).strip(), str(entry["color"])
                int(colour[1:], 16)
            except (KeyError, TypeError, ValueError):
                continue
            if len(colour) == 7 and colour.startswith("#") and self.check_name(name) is None:
                self.custom.append((name, colour))

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        temp = self.path + ".tmp"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump({"custom": [{"name": n, "color": c} for n, c in self.custom]}, handle, indent=2)
        os.replace(temp, self.path)
