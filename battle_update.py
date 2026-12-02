#!/usr/bin/env python3
"""
Pi Battle Royale - updater

Runs on each Pi at boot, just before the agent starts (the battle-agent
service does this; see pi_install.sh). It downloads the game from GitHub and
replaces the files that changed. So: push a change to GitHub, restart the
Pis, and they are all up to date.

Only the game files are ever written: never battle_config.json (the player)
or the hideout. Without internet the Pi simply starts with the files it has.

By hand:   sudo python3 battle_update.py
"""

import hashlib
import io
import os
import sys
import tarfile
import tempfile
import time
import urllib.request

# =========================
# WHERE THE GAME LIVES
# =========================
GITHUB_REPO = "linuspot/Terminal-Terminator"      # github.com/<this>
BRANCH = "main"
ARCHIVE_URL = f"https://codeload.github.com/{GITHUB_REPO}/tar.gz/refs/heads/{BRANCH}"
RAW_URL = f"https://raw.githubusercontent.com/{GITHUB_REPO}/{BRANCH}"
INSTALL_COMMAND = f"curl -sL {RAW_URL}/pi_install.sh | sudo bash"
UNINSTALL_COMMAND = f"curl -sL {RAW_URL}/pi_uninstall.sh | sudo bash"

HERE = os.path.dirname(os.path.abspath(__file__))
WAIT_SECONDS = 30          # at boot the internet may need a moment
MAX_ARCHIVE = 64 * 1024 * 1024

# The only files the updater may ever write.
GAME_FILES = ["battle_agent.py", "battle_client.py", "battle_games.py", "battle_update.py",
              "battle_start_client.sh"]
ASSET_FOLDER = "assets"
ASSET_TYPES = (".png", ".gif", ".wav", ".ogg", ".ttf", ".txt")
NAME_CHARACTERS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.")


def allowed_path(rel):
    """True for 'battle_games.py' or 'assets/Brawler_punch.png'; never '..', folders or other files."""
    if not isinstance(rel, str):
        return False
    parts = rel.split("/")
    if len(parts) == 1:
        return rel in GAME_FILES
    if len(parts) == 2 and parts[0] == ASSET_FOLDER:
        name = parts[1]
        return (0 < len(name) <= 80 and not name.startswith(".") and set(name) <= NAME_CHARACTERS
                and name.lower().endswith(ASSET_TYPES))
    return False


def sha256_of(path):
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as file:
            for block in iter(lambda: file.read(65536), b""):
                digest.update(block)
    except OSError:
        return None
    return digest.hexdigest()


def download(url, wait=WAIT_SECONDS, say=print):
    """The archive's bytes, trying for a while (the network comes up late at boot). None if it fails."""
    deadline = time.time() + wait
    while True:
        try:
            with urllib.request.urlopen(url, timeout=20) as response:
                data = response.read(MAX_ARCHIVE + 1)
            if len(data) > MAX_ARCHIVE:
                say("[UPDATE] the download is too big")
                return None
            return data
        except (OSError, ValueError) as exc:
            if time.time() >= deadline:
                say(f"[UPDATE] could not download the game: {exc}")
                return None
            time.sleep(2.0)


def game_files_in(archive):
    """{path: bytes} of the game files in a GitHub archive ('repo-main/battle_agent.py' ...).
    Files are only read, never extracted, so odd names in the archive can't go anywhere."""
    found = {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for member in tar.getmembers():
            parts = member.name.split("/", 1)
            if len(parts) != 2 or not member.isfile() or not allowed_path(parts[1]):
                continue
            data = tar.extractfile(member).read()
            if parts[1].endswith(".sh"):
                data = data.replace(b"\r\n", b"\n")       # edited on Windows: bash needs plain line ends
            found[parts[1]] = data
    return found


def owner_of(folder):
    try:
        info = os.stat(folder)
        return info.st_uid, info.st_gid
    except OSError:
        return None


def install_file(rel, data, game_dir):
    """Write one file safely: a fresh temp file next to it, then swapped in."""
    path = os.path.join(game_dir, *rel.split("/"))
    folder = os.path.dirname(path)
    if os.path.islink(folder):
        raise OSError(f"{folder} is a link")
    os.makedirs(folder, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=folder, prefix=".update-")
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
        os.chmod(temp, 0o755 if rel.endswith((".py", ".sh")) else 0o644)
        owner = owner_of(game_dir)
        if owner and hasattr(os, "chown"):
            try:
                os.chown(temp, *owner)
                if folder != game_dir:
                    os.chown(folder, *owner)
            except OSError:
                pass
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def update(archive, game_dir=HERE, say=print):
    """Put the archive's game files in game_dir. Returns (files changed, error or None)."""
    try:
        files = game_files_in(archive)
    except (tarfile.TarError, OSError, EOFError) as exc:
        return 0, f"the download is broken: {exc}"
    if "battle_agent.py" not in files:
        return 0, "the download has no game in it"
    changed = []
    for rel, data in sorted(files.items()):
        if sha256_of(os.path.join(game_dir, *rel.split("/"))) == hashlib.sha256(data).hexdigest():
            continue
        try:
            install_file(rel, data, game_dir)
            changed.append(rel)
        except OSError as exc:
            say(f"[UPDATE] could not write {rel}: {exc}")
    if changed:
        say(f"[UPDATE] {len(changed)} new file(s): {', '.join(changed[:12])}{' ...' if len(changed) > 12 else ''}")
    return len(changed), None


def main(args):
    url = os.environ.get("BATTLE_UPDATE_URL", "").strip() or ARCHIVE_URL
    print(f"[UPDATE] downloading the game from {url} ...")
    archive = download(url)
    if archive is None:
        print("[UPDATE] starting with the files we have.")
        return 0
    count, error = update(archive)
    if error:
        print(f"[UPDATE] {error}. Starting with the files we have.")
    elif count == 0:
        print("[UPDATE] everything is up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
