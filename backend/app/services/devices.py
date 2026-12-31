from __future__ import annotations

import ctypes
import json
import os
import shutil
import string
import subprocess
from pathlib import Path
from typing import Any

from ..config import settings


EXTERNAL_MOUNT_BASE = Path("/mnt/amt_external")


def get_windows_volume_info(root_path: str) -> tuple[str, str, str]:
    """Read real Windows NTFS/exFAT/FAT32 volume label, filesystem type, and serial hex via Win32 API."""
    if os.name != "nt":
        return "", "unknown", ""
    vol_name_buf = ctypes.create_unicode_buffer(261)
    fs_name_buf = ctypes.create_unicode_buffer(261)
    serial_num = ctypes.c_uint32(0)
    max_comp_len = ctypes.c_uint32(0)
    fs_flags = ctypes.c_uint32(0)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(
        ctypes.c_wchar_p(root_path),
        vol_name_buf,
        len(vol_name_buf),
        ctypes.byref(serial_num),
        ctypes.byref(max_comp_len),
        ctypes.byref(fs_flags),
        fs_name_buf,
        len(fs_name_buf),
    )
    if not ok:
        return "", "unknown", ""
    return vol_name_buf.value.strip(), (fs_name_buf.value.strip().lower() or "ntfs"), f"{serial_num.value:08x}"


def _decode_blkid_value(val: str) -> str:
    """Decode `blkid` C-locale meta-escaped UTF-8 (e.g. `M-eM-:M-^S...` -> `库存盘`)."""
    if "M-" not in val and "^" not in val:
        return val
    raw = bytearray()
    i = 0
    n = len(val)
    while i < n:
        if val[i : i + 2] == "M-" and i + 2 < n:
            if val[i + 2] == "^" and i + 3 < n:
                ch = val[i + 3]
                raw.append(0x80 | (0x7F if ch == "?" else (ord(ch) - 0x40)))
                i += 4
                continue
            raw.append(0x80 | ord(val[i + 2]))
            i += 3
            continue
        if val[i] == "^" and i + 1 < n and ("@" <= val[i + 1] <= "_" or val[i + 1] == "?"):
            ch = val[i + 1]
            raw.append(0x7F if ch == "?" else (ord(ch) - 0x40))
            i += 2
            continue
        raw.extend(val[i].encode("utf-8"))
        i += 1
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return val


def _probe_blkid_map() -> dict[str, dict[str, str]]:
    """
    Inside Docker containers, `/run/udev` is usually absent so `lsblk` returns empty FSTYPE/LABEL.
    Running `blkid -o export` reads superblocks directly from `/dev/*`!
    """
    if shutil.which("blkid") is None:
        return {}
    out: dict[str, dict[str, str]] = {}
    try:
        env = {**os.environ, "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"}
        res = subprocess.run(["blkid", "-o", "export"], capture_output=True, text=True, timeout=10, env=env)
        if res.returncode != 0 or not res.stdout:
            return out
        cur: dict[str, str] = {}
        for line in res.stdout.splitlines() + [""]:
            line = line.strip()
            if not line:
                dev = cur.get("DEVNAME")
                if dev:
                    out[dev] = cur
                cur = {}
                continue
            if "=" in line:
                k, v = line.split("=", 1)
                cur[k.strip()] = _decode_blkid_value(v.strip())
    except Exception:
        pass
    return out


def list_block_devices() -> dict[str, Any]:
    """
    On TrueNAS SCALE (Linux privileged Docker), runs `lsblk -J` + `blkid` to list physical/external partitions
    including NTFS/exFAT drives inserted into a hot-swap drive cage, reading real LABEL / PARTLABEL / UUID.
    On Windows local dev, reads real NTFS volume labels via Win32 GetVolumeInformationW.
    """
    if os.name == "nt":
        drives = []
        for letter in string.ascii_uppercase:
            root = f"{letter}:\\"
            if Path(root).exists():
                try:
                    usage = shutil.disk_usage(root)
                    label, fstype, serial = get_windows_volume_info(root)
                    display_label = f"{label} ({letter}:)" if label else f"本地磁盘 ({letter}:)"
                    drives.append(
                        {
                            "name": f"{letter}:",
                            "device_path": root,
                            "fstype": fstype,
                            "label": display_label,
                            "raw_label": label,
                            "uuid": serial,
                            "size_bytes": usage.total,
                            "free_bytes": usage.free,
                            "mountpoint": root,
                            "mounted": True,
                            "removable": False,
                        }
                    )
                except OSError:
                    continue
        return {"platform": "windows", "supports_mount": False, "devices": drives}

    if shutil.which("lsblk") is None:
        return {"platform": "linux", "supports_mount": False, "devices": [], "note": "lsblk not available"}

    try:
        blkid_map = _probe_blkid_map()
        res = subprocess.run(
            ["lsblk", "-J", "-b", "-o", "NAME,PATH,FSTYPE,LABEL,PARTLABEL,UUID,SIZE,MOUNTPOINT,RM,TYPE,TRAN"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode != 0:
            return {"platform": "linux", "supports_mount": True, "devices": [], "error": res.stderr.strip()}
        data = json.loads(res.stdout or "{}")
        parts: list[dict[str, Any]] = []

        def _walk(nodes: list[dict], parent_rm: bool = False, parent_tran: str = "") -> None:
            for node in nodes:
                rm = bool(node.get("rm")) or parent_rm
                tran = str(node.get("tran") or parent_tran or "")
                ntype = str(node.get("type") or "")
                dev_path = str(node.get("path") or "")
                bk = blkid_map.get(dev_path, {})
                fstype = str(node.get("fstype") or bk.get("TYPE") or "").lower()
                mp = node.get("mountpoint") or ""
                if ntype == "part" or (ntype == "disk" and fstype):
                    # Highlight external/NTFS/exFAT/ext4 partitions (skip zfs_member / swap)
                    if fstype not in ("swap", "zfs_member", ""):
                        fs_label = str(node.get("label") or bk.get("LABEL") or "").strip()
                        part_label = str(node.get("partlabel") or bk.get("PARTLABEL") or "").strip()
                        display_label = fs_label or part_label or node.get("name") or ""
                        parts.append(
                            {
                                "name": node.get("name", ""),
                                "device_path": dev_path,
                                "fstype": fstype,
                                "label": display_label,
                                "partlabel": part_label,
                                "uuid": str(node.get("uuid") or bk.get("UUID") or ""),
                                "size_bytes": int(node.get("size") or 0),
                                "mountpoint": mp,
                                "mounted": bool(mp),
                                "removable": rm or tran in ("usb", "sata") or fstype in ("ntfs", "exfat", "vfat"),
                                "transport": tran,
                            }
                        )
                if node.get("children"):
                    _walk(node["children"], rm, tran)

        _walk(data.get("blockdevices") or [])
        return {"platform": "linux", "supports_mount": True, "devices": parts}
    except Exception as exc:
        return {"platform": "linux", "supports_mount": True, "devices": [], "error": str(exc)}


def mount_external_device(device_path: str, mount_name: str = "", read_only: bool = False) -> dict[str, Any]:
    """One-click mount NTFS/exFAT/ext4 partition inside privileged TrueNAS SCALE container."""
    if os.name == "nt":
        return {"ok": False, "error": "Windows 本地模式无需手动挂载，请直接在目录浏览器选择盘符。"}
    if not device_path.startswith("/dev/"):
        return {"ok": False, "error": "非法设备路径"}

    safe_name = (mount_name or Path(device_path).name).replace("/", "_").replace("..", "").strip() or "usb_disk"
    target = EXTERNAL_MOUNT_BASE / safe_name
    target.mkdir(parents=True, exist_ok=True)

    opts = "ro" if read_only else "rw"
    # Try Linux kernel ntfs3 first, then ntfs-3g, then auto mount
    attempts = [
        ["mount", "-t", "ntfs3", "-o", f"{opts},iocharset=utf8", device_path, str(target)],
        ["mount", "-t", "ntfs-3g", "-o", f"{opts},big_writes", device_path, str(target)],
        ["mount", "-o", opts, device_path, str(target)],
    ]
    last_err = ""
    for cmd in attempts:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if res.returncode == 0:
            return {"ok": True, "mount_point": str(target), "device_path": device_path}
        last_err = res.stderr.strip()

    return {"ok": False, "error": f"挂载失败: {last_err}"}


def unmount_external_device(mount_point: str) -> dict[str, Any]:
    if os.name == "nt":
        return {"ok": False, "error": "Windows 本地模式不支持容器卸载。"}
    res = subprocess.run(["umount", mount_point], capture_output=True, text=True, timeout=15)
    if res.returncode != 0:
        return {"ok": False, "error": res.stderr.strip() or "卸载失败（可能有任务正在读取该设备）"}
    return {"ok": True, "mount_point": mount_point}


def auto_mount_known_volumes(known_paths: set[str]) -> list[str]:
    """
    On backend startup, automatically mount any connected unmounted external partition
    whose label/device name matches a previously indexed Volume or ScanRoot under /mnt/amt_external/.
    """
    if os.name == "nt" or not known_paths:
        return []

    base_prefix = str(EXTERNAL_MOUNT_BASE).rstrip("/") + "/"
    wanted_names: set[str] = set()
    for raw in known_paths:
        p = str(raw or "").strip()
        if p.startswith(base_prefix):
            rest = p[len(base_prefix) :].split("/", 1)[0].strip()
            if rest:
                wanted_names.add(rest)

    if not wanted_names:
        return []

    dev_info = list_block_devices()
    mounted_list: list[str] = []
    for d in dev_info.get("devices") or []:
        if d.get("mounted"):
            continue
        dev_path = str(d.get("device_path") or "")
        if not dev_path.startswith("/dev/"):
            continue
        label = str(d.get("label") or "").replace("/", "_").replace("..", "").strip()
        dev_name = Path(dev_path).name
        matched = label if (label and label in wanted_names) else (dev_name if dev_name in wanted_names else "")
        if not matched:
            continue
        target = EXTERNAL_MOUNT_BASE / matched
        if os.path.ismount(str(target)):
            continue
        res = mount_external_device(dev_path, mount_name=matched, read_only=False)
        if res.get("ok"):
            mounted_list.append(str(res.get("mount_point") or target))
    return mounted_list


def unmount_all_external_devices() -> list[str]:
    """
    Gracefully unmount every active mount under /mnt/amt_external/* on container shutdown/restart
    so `ntfs-3g` FUSE daemons never linger in uninterruptible D-state holding /dev/sdX locks.
    """
    if os.name == "nt" or not EXTERNAL_MOUNT_BASE.is_dir():
        return []
    unmounted: list[str] = []
    for child in EXTERNAL_MOUNT_BASE.iterdir():
        if not child.is_dir():
            continue
        mp = str(child)
        # Only attempt umount if actually a mountpoint
        if not os.path.ismount(mp):
            continue
        res = subprocess.run(["umount", mp], capture_output=True, text=True, timeout=10)
        if res.returncode != 0:
            # Fallback to lazy unmount so shutdown never hangs or leaves stale FUSE locks
            subprocess.run(["umount", "-lf", mp], capture_output=True, text=True, timeout=10)
        unmounted.append(mp)
    return unmounted


def browse_directory(path_str: str = "") -> dict[str, Any]:
    """Cross-platform directory browser for Web UI folder picker (shows NTFS volume labels!)."""
    if not path_str:
        if os.name == "nt":
            drives = []
            for letter in string.ascii_uppercase:
                root = f"{letter}:\\"
                if Path(root).exists():
                    label, fstype, _ = get_windows_volume_info(root)
                    fs_tag = f" [{fstype.upper()}]" if fstype and fstype != "unknown" else ""
                    display = f"{label} ({letter}:\\){fs_tag}" if label else f"本地磁盘 ({letter}:\\){fs_tag}"
                    drives.append({"name": display, "path": root, "is_dir": True, "fstype": fstype, "label": label})
            return {"current": "", "parent": "", "entries": drives}
        path_str = settings.browse_root or "/mnt"

    p = Path(path_str)
    if not p.exists() or not p.is_dir():
        return {"current": path_str, "parent": str(p.parent), "entries": [], "error": "目录不存在"}

    # On Linux/TrueNAS, build a quick mountpoint -> (label, fstype) lookup so mounted NTFS partitions show their names
    mount_meta: dict[str, tuple[str, str]] = {}
    if os.name != "nt":
        try:
            dev_info = list_block_devices()
            for d in dev_info.get("devices") or []:
                mp = d.get("mountpoint")
                if mp:
                    mount_meta[mp] = (str(d.get("label") or ""), str(d.get("fstype") or ""))
        except Exception:
            pass

    entries = []
    try:
        for child in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            if child.name.startswith("."):
                continue
            try:
                if child.is_dir():
                    cpath = str(child)
                    display_name = child.name
                    if cpath in mount_meta:
                        lbl, fs = mount_meta[cpath]
                        tag_parts = [x for x in (fs.upper() if fs else "", lbl if lbl and lbl != child.name else "") if x]
                        if tag_parts:
                            display_name = f"{child.name} [{' · '.join(tag_parts)}]"
                    entries.append({"name": display_name, "path": cpath, "is_dir": True})
            except OSError:
                continue
    except OSError as exc:
        return {"current": str(p), "parent": str(p.parent), "entries": [], "error": str(exc)}

    parent_str = "" if (os.name == "nt" and p.parent == p) else str(p.parent)
    return {"current": str(p), "parent": parent_str, "entries": entries}
