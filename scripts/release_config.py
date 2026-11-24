"""Preserve managed configuration across activation and the 0.2 -> 0.3 move."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import tempfile

SETTINGS_MODULE = "budenkiln.config.settings.production"
CONFIG_FILES = (
    "etc/budenkiln/web.env",
    "etc/budenkiln/nginx.conf",
    "etc/systemd/system/budenkiln-controller.service",
    "etc/systemd/system/budenkiln-web.service",
    "etc/systemd/system/nginx.service.d/budenkiln.conf",
    "usr/local/lib/budenkiln/run-release",
)


def capture(directory, root=Path("/")):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    entries = {}
    for name in CONFIG_FILES:
        source = root / name
        if not source.exists() and not source.is_symlink():
            entries[name] = {"kind": "absent"}
            continue
        info = source.lstat()
        entry = {"uid": info.st_uid, "gid": info.st_gid, "mode": stat.S_IMODE(info.st_mode)}
        if source.is_symlink():
            entry.update(kind="link", target=os.readlink(source))
        else:
            entry["kind"] = "file"
            target = directory / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        entries[name] = entry
    (directory / "manifest.json").write_text(json.dumps(entries))


def restore(directory, root=Path("/")):
    entries = json.loads((directory / "manifest.json").read_text())
    if set(entries) != set(CONFIG_FILES):
        raise ValueError("Unexpected configuration snapshot paths")
    for name, entry in entries.items():
        target = root / name
        if target.exists() or target.is_symlink():
            target.unlink()
        if entry["kind"] == "absent":
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if entry["kind"] == "link":
            target.symlink_to(entry["target"])
        else:
            shutil.copy2(directory / name, target)
            target.chmod(entry["mode"])
        if os.geteuid() == 0:
            os.chown(target, entry["uid"], entry["gid"], follow_symlinks=False)


def migrate_settings(path):
    if path.is_symlink():
        raise ValueError("Managed web.env must be a regular file")
    lines = path.read_text().splitlines(keepends=True)
    result = []
    found = False
    for line in lines:
        key, separator, value = line.partition("=")
        if separator and key.strip() == "DJANGO_SETTINGS_MODULE":
            parsed = shlex.split(value, comments=True)
            if parsed not in (["kiln.production"], [SETTINGS_MODULE]):
                raise ValueError("Custom DJANGO_SETTINGS_MODULE requires an explicit migration")
            result.append(f"DJANGO_SETTINGS_MODULE={SETTINGS_MODULE}\n")
            found = True
        else:
            result.append(line)
    if not found:
        if result and not result[-1].endswith("\n"):
            result[-1] += "\n"
        result.append(f"DJANGO_SETTINGS_MODULE={SETTINGS_MODULE}\n")
    info = path.stat()
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".web.env-")
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write("".join(result))
            stream.flush()
            os.fsync(stream.fileno())
            os.fchmod(stream.fileno(), stat.S_IMODE(info.st_mode))
            if os.geteuid() == 0:
                os.fchown(stream.fileno(), info.st_uid, info.st_gid)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["capture", "restore", "migrate"])
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    if args.action == "migrate":
        migrate_settings(args.path)
    else:
        {"capture": capture, "restore": restore}[args.action](args.path)


if __name__ == "__main__":
    main()
