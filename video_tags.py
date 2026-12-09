"""Scene / shot tagging for MP4 clips, and moving clips into shot folders.

Tags are embedded as XMP (via ExifTool) in the fields Premiere Pro uses:
    Scene    -> xmpDM:scene       e.g. scene01
    Shot     -> xmpDM:shotName    e.g. Close up
    Log Note -> xmpDM:logComment  e.g. scene01_subScene01
    Good     -> xmpDM:good        ticked or not
    Description -> dc:description
    Comment  -> xmpDM:comment
    Take     -> xmpDM:takeNumber  a whole number
"""

import json
import os
import shutil
import subprocess
import sys

from safe_files import move_no_overwrite

TAGGABLE_EXTS = {".mp4"}
TEMP_MARKER = ".__tagging__"

# key -> (ExifTool tag to write, name it has in ExifTool's JSON output)
_TAGS = {
    "scene": ("XMP-xmpDM:Scene", "Scene"),
    "shot": ("XMP-xmpDM:ShotName", "ShotName"),
    "subscene": ("XMP-xmpDM:LogComment", "LogComment"),
    "good": ("XMP-xmpDM:Good", "Good"),
    "description": ("XMP-dc:Description", "Description"),
    "comment": ("XMP-xmpDM:DMComment", "DMComment"),
    "take": ("XMP-xmpDM:TakeNumber", "TakeNumber"),
}
NOTE_FIELDS = ("description", "comment", "take")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def scene_label(scene_no):
    return f"scene{scene_no:02d}"


def subscene_label(scene_no, sub_no):
    return f"{scene_label(scene_no)}_subScene{sub_no:02d}"


def is_taggable(filename):
    return os.path.splitext(filename)[1].lower() in TAGGABLE_EXTS


def find_exiftool():
    found = shutil.which("exiftool")
    if found:
        return found
    if sys.platform == "win32":
        for var in ("LOCALAPPDATA", "ProgramFiles"):
            root = os.environ.get(var, "")
            sub = ("Programs", "ExifTool") if var == "LOCALAPPDATA" else ("ExifTool",)
            path = os.path.join(root, *sub, "exiftool.exe")
            if root and os.path.isfile(path):
                return path
    return None


def _run(exiftool, args):
    # Arguments go through stdin so that non-English file names survive on Windows.
    all_args = ["-charset", "filename=utf8", "-api", "LargeFileSupport=1"] + args
    return subprocess.run(
        [exiftool, "-@", "-"],
        input="\n".join(all_args) + "\n",
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )


def read_tags(exiftool, paths):
    """Return {path: {"scene", "shot", ..., "take", "camera"}} for the given files."""
    if not paths:
        return {}
    wanted = [f"-{tag}" for tag, _ in _TAGS.values()]
    # JSONQ quotes every value, so text like "1.50" or "true" reads back exactly as written.
    result = _run(exiftool, ["-j", "-api", "StructFormat=JSONQ"] + wanted + ["-DeviceModelName", "-Model"] + list(paths))
    try:
        records = json.loads(result.stdout)
    except ValueError:
        return {}
    by_source = {os.path.normcase(os.path.normpath(r["SourceFile"])): r for r in records}
    tags = {}
    for path in paths:
        record = by_source.get(os.path.normcase(os.path.normpath(path)), {})
        entry = {key: str(record.get(name, "")) for key, (_, name) in _TAGS.items()}
        entry["camera"] = str(record.get("DeviceModelName") or record.get("Model") or "")
        tags[path] = entry
    return tags


def _media_hash(exiftool, path):
    """Hash of the footage itself (picture, sound and data), ignoring metadata."""
    result = _run(exiftool, ["-s3", "-api", "ImageHashType=SHA256", "-ImageDataHash", path])
    return result.stdout.strip()


def write_tags(exiftool, path, tags):
    """Embed tags in the file at `path`.

    `tags` maps a key of _TAGS ("scene", "shot", "take", ...) to a value; "" removes that tag and
    a missing key leaves it alone. The tagged file is built next to the original
    and only replaces it once the tags and footage have been checked.
    """
    stem, ext = os.path.splitext(path)
    temp = f"{stem}{TEMP_MARKER}{ext}"
    stat = os.stat(path)

    if shutil.disk_usage(os.path.dirname(path) or ".").free < stat.st_size + 50 * 1024 * 1024:
        raise OSError("Not enough free disk space to tag this clip safely")
    if os.path.exists(temp):
        os.remove(temp)  # left over from an interrupted run

    try:
        args = ["-P"]
        if sys.platform == "win32":
            args.append("-FileCreateDate<FileCreateDate")
        args += [f"-{_TAGS[key][0]}={value}" for key, value in tags.items()]
        result = _run(exiftool, args + ["-o", temp, path])
        if result.returncode != 0 or not os.path.isfile(temp):
            raise OSError(result.stderr.strip() or "ExifTool could not write the file")

        saved = read_tags(exiftool, [temp]).get(temp, {})
        if any(saved.get(key, "") != value for key, value in tags.items()):
            raise OSError("Tags did not read back correctly")

        original_hash = _media_hash(exiftool, path)
        if not original_hash or _media_hash(exiftool, temp) != original_hash:
            raise OSError("Footage check failed")

        # Keep the modified time: the app orders videos by it.
        os.utime(temp, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.remove(temp)


def build_plan(source_dir, files, groups, scene_no, subscenes, rename=False, cameras=None, good=None,
               group_names=(), notes=None):
    """Work out what will happen to each file, without touching anything.

    `files` must already be in the order they should be numbered when renaming.
    `groups` maps file name to a shot group; `subscenes` maps file name to a
    sub-scene number, or 0 to remove a saved sub-scene; `good` maps file name to
    True (tick Good) or False (untick it); `notes` maps file name to
    {"description" / "comment" / "take": value}, "" removing a saved value.
    `group_names` lists the groups that exist; any other group is ignored.
    Returns a list of dicts with keys: name, group, tags, target, problem.
    """
    cameras = cameras or {}
    good = good or {}
    notes = notes or {}
    taken = set()
    if rename:
        # Numbers already used by earlier runs, in this folder or any folder inside it
        # (that includes folders of groups that have since been deleted).
        folders = [source_dir] + [e.path for e in os.scandir(source_dir) if e.is_dir()]
        for folder in folders:
            if os.path.isdir(folder):
                prefix = f"{scene_label(scene_no)}_"
                for name in os.listdir(folder):
                    number = os.path.splitext(name)[0][len(prefix):].split("_")[0]
                    if name.startswith(prefix) and number.isdigit():
                        taken.add(int(number))

    plan = []
    number = 0
    for name in files:
        group = groups.get(name)
        if group not in group_names:
            group = None

        tags = {}
        if is_taggable(name):
            tags["scene"] = scene_label(scene_no)
            if group:
                tags["shot"] = group
            if name in subscenes:
                sub = subscenes[name]
                tags["subscene"] = subscene_label(scene_no, sub) if sub else ""
            if name in good:
                tags["good"] = "True" if good[name] else ""
            for key, value in notes.get(name, {}).items():
                if key in NOTE_FIELDS:
                    tags[key] = value

        target = None
        problem = None
        if group:
            new_name = name
            if rename:
                number += 1
                while number in taken:
                    number += 1
                camera = "".join(c for c in cameras.get(name, "") if c.isalnum() or c in " _-").strip()
                suffix = f"_{camera}" if camera else ""
                new_name = f"{scene_label(scene_no)}_{number:03d}{suffix}{os.path.splitext(name)[1]}"
            target = os.path.join(source_dir, group, new_name)
            if os.path.exists(target):
                problem = f"{group}\\{new_name} already exists"

        if tags or target:
            plan.append({"name": name, "group": group, "tags": tags, "target": target, "problem": problem})
    return plan


def run_plan(exiftool, source_dir, plan, progress=None, on_move=None):
    """Tag then move each file. Returns (done_count, [(name, error message)])."""
    done = 0
    failures = []
    for index, item in enumerate(plan):
        name = item["name"]
        if progress:
            progress(index, len(plan), name)
        if item["problem"]:
            failures.append((name, f"Skipped: {item['problem']}"))
            continue
        try:
            source = os.path.join(source_dir, name)
            if item["tags"]:
                write_tags(exiftool, source, item["tags"])
            target = item["target"]
            if target:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                move_no_overwrite(source, target)
                if on_move:
                    on_move(source, target)
            done += 1
        except Exception as error:
            failures.append((name, str(error)))
    return done, failures
