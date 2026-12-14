"""One-time, automatic ExifTool setup (Windows).

Downloads the official ExifTool for Windows, checks it against the SHA-256 checksum published
on exiftool.org, and unpacks it into the app's own folder. No PATH changes, no installer.
"""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

INSTALL_DIR = os.path.join(os.path.expanduser("~"), ".smart_shoot_organizer", "exiftool")
VERSION_URL = "https://exiftool.org/ver.txt"
CHECKSUMS_URL = "https://exiftool.org/checksums.txt"
DOWNLOAD_URL = "https://sourceforge.net/projects/exiftool/files/{name}/download"
EXE_NAME = "exiftool.exe"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_USER_AGENT = "SmartShootOrganizer-ExifToolSetup"


class SetupError(Exception):
    """Something went wrong; the message is safe to show to the user."""


def supported():
    return sys.platform == "win32"


def installed_path(directory=None):
    path = os.path.join(directory or INSTALL_DIR, EXE_NAME)
    return path if os.path.isfile(path) else None


def archive_name(version):
    return f"exiftool-{version}_{'64' if sys.maxsize > 2**32 else '32'}.zip"


def _get(url, timeout=30):
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    return urllib.request.urlopen(request, timeout=timeout)


def parse_version(text):
    version = text.strip()
    if not re.fullmatch(r"\d+\.\d+", version):
        raise SetupError("Could not read the current ExifTool version from exiftool.org.")
    return version


def parse_checksum(text, name):
    """The SHA-256 that exiftool.org publishes for the file called `name`."""
    for line in text.splitlines():
        match = re.fullmatch(r"SHA2-256\((.+)\)=\s*([0-9a-fA-F]{64})", line.strip())
        if match and match.group(1) == name:
            return match.group(2).lower()
    raise SetupError(f"exiftool.org does not list a checksum for {name}.")


def _download(url, target, progress=None):
    with _get(url, timeout=60) as response, open(target, "wb") as out:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        while True:
            block = response.read(256 * 1024)
            if not block:
                break
            out.write(block)
            done += len(block)
            if progress:
                progress(done, total)


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def extract(archive, destination):
    """Unpack the ExifTool zip so that exiftool.exe and exiftool_files sit directly in `destination`."""
    root = os.path.realpath(destination)
    with zipfile.ZipFile(archive) as bundle:
        names = [n for n in bundle.namelist() if n and not n.endswith("/")]
        top = {n.split("/", 1)[0] for n in names}
        strip = top.pop() + "/" if len(top) == 1 and all("/" in n for n in names) else ""
        for name in names:
            relative = name[len(strip):] if strip and name.startswith(strip) else name
            relative = "exiftool.exe" if relative == "exiftool(-k).exe" else relative
            target = os.path.realpath(os.path.join(root, *relative.split("/")))
            if os.path.commonpath([root, target]) != root:
                raise SetupError("The download contained an unsafe file path, so it was not installed.")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with bundle.open(name) as source, open(target, "wb") as out:
                shutil.copyfileobj(source, out)
    if not os.path.isfile(os.path.join(root, EXE_NAME)):
        raise SetupError("The download did not contain exiftool.exe.")


def works(exe):
    try:
        result = subprocess.run([exe, "-ver"], capture_output=True, text=True, timeout=60,
                                creationflags=_NO_WINDOW)
        return result.returncode == 0 and re.fullmatch(r"\d+\.\d+", result.stdout.strip()) is not None
    except (OSError, subprocess.SubprocessError):
        return False


def install(progress=None, directory=None):
    """Download, verify and unpack ExifTool. Returns the path to exiftool.exe.

    `progress(done_bytes, total_bytes)` is called while downloading. Raises SetupError.
    """
    if not supported():
        raise SetupError("Automatic setup only works on Windows. Install ExifTool from https://exiftool.org")
    directory = directory or INSTALL_DIR
    work = tempfile.mkdtemp(prefix="exiftool_setup_")
    try:
        try:
            with _get(VERSION_URL) as response:
                version = parse_version(response.read().decode("ascii", "replace"))
            name = archive_name(version)
            with _get(CHECKSUMS_URL) as response:
                expected = parse_checksum(response.read().decode("utf-8", "replace"), name)
            archive = os.path.join(work, name)
            _download(DOWNLOAD_URL.format(name=name), archive, progress)
        except SetupError:
            raise
        except (OSError, ValueError) as error:
            raise SetupError(f"Could not download ExifTool. Check your internet connection.\n({error})")
        if _sha256(archive) != expected:
            raise SetupError("The downloaded file did not match the published checksum, so it was not installed.")
        staging = os.path.join(work, "unpacked")
        try:
            extract(archive, staging)
        except zipfile.BadZipFile:
            raise SetupError("The downloaded file was damaged.")
        if not works(os.path.join(staging, EXE_NAME)):
            raise SetupError("ExifTool was downloaded but would not start on this computer.")
        os.makedirs(os.path.dirname(directory), exist_ok=True)
        if os.path.isdir(directory):
            shutil.rmtree(directory)
        shutil.move(staging, directory)
        return os.path.join(directory, EXE_NAME)
    finally:
        shutil.rmtree(work, ignore_errors=True)
