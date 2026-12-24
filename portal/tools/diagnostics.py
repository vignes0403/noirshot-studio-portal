import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any


def run_command(args, timeout=10):
    """Execute a fixed, allowlisted command without a shell."""
    if not shutil.which(args[0]):
        return {"error": f"{args[0]} is not installed"}

    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if result.returncode != 0:
            return {"error": result.stderr.strip() or "Command failed"}
        return {"output": result.stdout.strip()}
    except subprocess.TimeoutExpired:
        return {"error": "Command timed out"}


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _sample_cpu_percent(interval: float = 0.2) -> float | None:
    def _read_stat() -> tuple[int, int] | None:
        line = _read_text(Path("/proc/stat")).splitlines()
        if not line or not line[0].startswith("cpu "):
            return None
        vals = [int(x) for x in line[0].split()[1:]]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        return sum(vals), idle

    s1 = _read_stat()
    if not s1:
        return None
    time.sleep(interval)
    s2 = _read_stat()
    if not s2:
        return None
    dt = s2[0] - s1[0]
    di = s2[1] - s1[1]
    if dt <= 0:
        return 0.0
    return round(100.0 * (dt - di) / dt, 1)


def get_gpu_status():
    result = run_command(["amd-smi", "metric", "--gpu", "0", "--json"])
    if "error" in result:
        return result

    try:
        data = json.loads(result["output"])["gpu_data"][0]
        mem = data["mem_usage"]
        temp = data["temperature"]

        return {
            "gpu_id": data["gpu"],
            "utilization_percent": data["usage"]["gfx_activity"]["value"],
            "vram_total_mb": mem["total_vram"]["value"],
            "vram_used_mb": mem["used_vram"]["value"],
            "vram_free_mb": mem["free_vram"]["value"],
            "edge_temperature_c": temp["edge"]["value"],
            "hotspot_temperature_c": temp["hotspot"]["value"],
            "power_w": data["power"]["socket_power"]["value"],
            "fan_rpm": data["fan"]["rpm"],
        }
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        return {"error": f"GPU data parsing failed: {exc}"}


def get_system_memory():
    result = run_command(["free", "-b"])
    if "error" in result:
        return result

    lines = result["output"].splitlines()
    memory = lines[1].split()
    swap = lines[2].split()
    total = int(memory[1])
    used = int(memory[2])
    avail = int(memory[6])

    return {
        "ram_total_bytes": total,
        "ram_used_bytes": used,
        "ram_available_bytes": avail,
        "ram_total_gib": round(total / (1024**3), 2),
        "ram_used_gib": round(used / (1024**3), 2),
        "ram_available_gib": round(avail / (1024**3), 2),
        "ram_used_percent": round((used / total) * 100.0, 1) if total else 0.0,
        "swap_total_bytes": int(swap[1]),
        "swap_used_bytes": int(swap[2]),
        "swap_free_bytes": int(swap[3]),
        "swap_used_gib": round(int(swap[2]) / (1024**3), 2),
    }


def get_cpu_status():
    result = run_command(["lscpu"])
    if "error" in result:
        return result

    fields = {}
    for line in result["output"].splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip()

    load1, load5, load15 = os.getloadavg()
    return {
        "model": fields.get("Model name"),
        "logical_cpus": fields.get("CPU(s)"),
        "cores_per_socket": fields.get("Core(s) per socket"),
        "threads_per_core": fields.get("Thread(s) per core"),
        "sockets": fields.get("Socket(s)"),
        "usage_percent": _sample_cpu_percent(0.2),
        "load_avg_1m": round(load1, 2),
        "load_avg_5m": round(load5, 2),
        "load_avg_15m": round(load15, 2),
    }


def get_thermals_and_fans() -> dict[str, Any]:
    hwmon_root = Path("/sys/class/hwmon")
    temps: list[dict[str, Any]] = []
    fans: list[dict[str, Any]] = []
    ssd_temps: list[dict[str, Any]] = []
    cpu_temp_c: float | None = None
    drivetemp_present = False

    if hwmon_root.exists():
        for hdir in sorted(hwmon_root.glob("hwmon*")):
            chip = _read_text(hdir / "name") or hdir.name
            dev_model = _read_text(hdir / "device/model")
            if chip == "drivetemp":
                drivetemp_present = True

            for tfile in sorted(hdir.glob("temp*_input")):
                raw = _read_text(tfile)
                if not raw:
                    continue
                try:
                    temp_c = round(int(raw) / 1000.0, 1)
                except ValueError:
                    continue
                prefix = tfile.name.replace("_input", "")
                label = _read_text(hdir / f"{prefix}_label") or prefix
                entry = {
                    "chip": chip,
                    "label": label,
                    "model": dev_model or None,
                    "temp_c": temp_c,
                }
                temps.append(entry)
                if chip in ("k10temp", "zenpower", "coretemp") and (
                    "tctl" in label.lower() or "package" in label.lower() or cpu_temp_c is None
                ):
                    cpu_temp_c = temp_c
                if chip in ("nvme", "drivetemp"):
                    ssd_temps.append(entry)

            for ffile in sorted(hdir.glob("fan*_input")):
                raw = _read_text(ffile)
                if not raw:
                    continue
                try:
                    rpm = int(raw)
                except ValueError:
                    continue
                prefix = ffile.name.replace("_input", "")
                label = _read_text(hdir / f"{prefix}_label") or prefix
                fans.append({"chip": chip, "label": label, "rpm": rpm})

    return {
        "cpu_temp_c": cpu_temp_c,
        "ssd_temps": ssd_temps,
        "fans": fans,
        "all_temps": temps,
        "drivetemp_loaded": drivetemp_present,
        "note": None if drivetemp_present else "SATA SSD temps need kernel module: sudo modprobe drivetemp",
    }


def get_storage_and_drives() -> dict[str, Any]:
    thermals = get_thermals_and_fans()
    ssd_temp_map: dict[str, float] = {}
    for s in thermals.get("ssd_temps", []):
        if s.get("model"):
            ssd_temp_map[s["model"].lower()] = s["temp_c"]

    drives: list[dict[str, Any]] = []
    lsblk_res = run_command(
        ["lsblk", "-J", "-b", "-o", "NAME,MODEL,SIZE,TYPE,FSTYPE,MOUNTPOINT,TRAN"]
    )
    if "output" in lsblk_res:
        try:
            blockdevs = json.loads(lsblk_res["output"]).get("blockdevices", [])
            for dev in blockdevs:
                if dev.get("type") != "disk":
                    continue
                model = (dev.get("model") or "").strip()
                temp_c = None
                for k, v in ssd_temp_map.items():
                    if model and (model.lower() in k or k in model.lower()):
                        temp_c = v
                        break
                parts = []
                for ch in dev.get("children") or []:
                    parts.append(
                        {
                            "name": ch.get("name"),
                            "size_gb": round((ch.get("size") or 0) / (1024**3), 1),
                            "fstype": ch.get("fstype"),
                            "mountpoint": ch.get("mountpoint"),
                        }
                    )
                drives.append(
                    {
                        "name": dev.get("name"),
                        "model": model or "unknown",
                        "transport": dev.get("tran") or "unknown",
                        "size_gb": round((dev.get("size") or 0) / (1024**3), 1),
                        "temp_c": temp_c,
                        "partitions": parts,
                    }
                )
        except (ValueError, KeyError, TypeError):
            pass

    mounts: list[dict[str, Any]] = []
    for target in ("/", "/mnt/ai_data", "/media/vigneswaran-m/Shared1"):
        if not os.path.exists(target):
            mounts.append({"target": target, "mounted": False})
            continue
        df_res = run_command(
            ["df", "-B1", "--output=source,size,used,avail,pcent,target", target]
        )
        if "output" not in df_res:
            mounts.append({"target": target, "mounted": False, "error": df_res.get("error")})
            continue
        lines = df_res["output"].splitlines()
        if len(lines) < 2:
            mounts.append({"target": target, "mounted": False})
            continue
        cols = lines[1].split()
        actual_target = cols[5]
        is_mounted = (target == "/") or (actual_target == target)
        mounts.append(
            {
                "target": target,
                "mounted": is_mounted,
                "source": cols[0],
                "size_gb": round(int(cols[1]) / (1024**3), 1),
                "used_gb": round(int(cols[2]) / (1024**3), 1),
                "avail_gb": round(int(cols[3]) / (1024**3), 1),
                "used_percent": cols[4],
            }
        )

    return {
        "drives": drives,
        "mounts": mounts,
        "ssd_temps_raw": thermals.get("ssd_temps", []),
        "drivetemp_loaded": thermals.get("drivetemp_loaded", False),
    }


def get_disk_status():
    result = run_command(
        ["df", "-B1", "--output=source,size,used,avail,pcent,target", "/mnt/ai_data"]
    )
    if "error" in result:
        return result
    return {"output": result["output"]}


def get_ollama_status():
    models = run_command(["ollama", "list"])
    loaded = run_command(["ollama", "ps"])
    service = run_command(["systemctl", "is-active", "ollama.service"])

    return {
        "service": service.get("output", service.get("error")),
        "installed_models": models.get("output", models.get("error")),
        "loaded_models": loaded.get("output", loaded.get("error")),
    }


def get_docker_status():
    return run_command(
        ["docker", "ps", "-a", "--format", "{{.Names}} | {{.Status}} | {{.Ports}}"]
    )


def get_studio_ports() -> list[str]:
    res = run_command(["ss", "-ltn"])
    if "output" not in res:
        return []
    watch = (":7860", ":7861", ":7862", ":8000", ":8080", ":8777", ":5678", ":11434", ":23765")
    active = []
    for line in res["output"].splitlines():
        if any(f"{p} " in line or line.endswith(p) for p in watch):
            active.append(line.strip())
    return active


def get_overall_status() -> dict[str, Any]:
    return {
        "cpu": get_cpu_status(),
        "memory": get_system_memory(),
        "gpu": get_gpu_status(),
        "thermals": get_thermals_and_fans(),
        "storage": get_storage_and_drives(),
        "ollama": get_ollama_status(),
        "docker": get_docker_status(),
        "active_ports": get_studio_ports(),
    }


TOOLS = {
    "gpu": get_gpu_status,
    "memory": get_system_memory,
    "cpu": get_cpu_status,
    "disk": get_disk_status,
    "ollama": get_ollama_status,
    "docker": get_docker_status,
    "thermals": get_thermals_and_fans,
    "storage": get_storage_and_drives,
    "overview": get_overall_status,
}


def run_diagnostic(name):
    if name not in TOOLS:
        return {"error": "Diagnostic not permitted"}

    try:
        return TOOLS[name]()
    except Exception as exc:
        return {"error": str(exc)}


_PREV_CPU_SAMPLE: tuple[int, int] | None = None
_LIVE_LOCK = threading.Lock()
_LIVE_CACHE: tuple[float, dict[str, Any]] | None = None
_LIVE_CACHE_TTL_S = 0.35
_MC_STATIC_CACHE: dict[str, Any] = {}
_MC_PREV_DISK: tuple[float, dict[str, tuple[int, int, int]]] | None = None
_MC_PREV_NET: tuple[float, dict[str, tuple[int, int]]] | None = None


def _parse_meminfo_kb() -> dict[str, int]:
    info: dict[str, int] = {}
    for line in _read_text(Path("/proc/meminfo")).splitlines():
        if ":" not in line:
            continue
        k, rest = line.split(":", 1)
        parts = rest.strip().split()
        if parts and parts[0].isdigit():
            info[k] = int(parts[0])
    return info


def _get_amd_gpu_paths() -> tuple[Path, Path | None] | None:
    cached = _MC_STATIC_CACHE.get("amd_gpu_paths")
    if cached is not None:
        dev, hdir = cached
        if (dev / "mem_info_vram_used").exists():
            return cached
        _MC_STATIC_CACHE.pop("amd_gpu_paths", None)

    drm_root = Path("/sys/class/drm")
    if drm_root.exists():
        for card in sorted(drm_root.glob("card[0-9]")):
            dev = card / "device"
            if _read_text(dev / "vendor").lower() != "0x1002":
                continue
            if not _read_text(dev / "mem_info_vram_used").isdigit():
                continue
            hdir: Path | None = None
            hw_parent = dev / "hwmon"
            if hw_parent.exists():
                cands = sorted(hw_parent.glob("hwmon*"))
                if cands:
                    hdir = cands[0]
            _MC_STATIC_CACHE["amd_gpu_paths"] = (dev, hdir)
            return dev, hdir
    return None


def get_vram_used_mb_fast() -> int | None:
    """Read dedicated VRAM usage directly from sysfs without spawning amd-smi."""
    paths = _get_amd_gpu_paths()
    if paths is not None:
        raw = _read_text(paths[0] / "mem_info_vram_used")
        if raw.isdigit():
            return int(raw) // (1024 * 1024)
    gpu = get_gpu_status()
    val = gpu.get("vram_used_mb")
    return int(val) if isinstance(val, (int, float)) else None


def _fast_cpu_percent() -> float:
    global _PREV_CPU_SAMPLE
    lines = _read_text(Path("/proc/stat")).splitlines()
    if not lines or not lines[0].startswith("cpu "):
        return 0.0
    vals = [int(x) for x in lines[0].split()[1:]]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    total = sum(vals)
    if _PREV_CPU_SAMPLE is None:
        _PREV_CPU_SAMPLE = (total, idle)
        time.sleep(0.05)
        lines2 = _read_text(Path("/proc/stat")).splitlines()
        if lines2 and lines2[0].startswith("cpu "):
            vals2 = [int(x) for x in lines2[0].split()[1:]]
            idle2 = vals2[3] + (vals2[4] if len(vals2) > 4 else 0)
            total2 = sum(vals2)
            dt, di = total2 - total, idle2 - idle
            _PREV_CPU_SAMPLE = (total2, idle2)
            return round(100.0 * (dt - di) / dt, 1) if dt > 0 else 0.0
        return 0.0
    dt = total - _PREV_CPU_SAMPLE[0]
    di = idle - _PREV_CPU_SAMPLE[1]
    _PREV_CPU_SAMPLE = (total, idle)
    return round(100.0 * (dt - di) / dt, 1) if dt > 0 else 0.0


def _fast_mem_gib(info: dict[str, int] | None = None) -> tuple[float, float]:
    data = info if info is not None else _parse_meminfo_kb()
    tot = data.get("MemTotal", 0)
    avail = data.get("MemAvailable", data.get("MemFree", 0))
    return round(max(0, tot - avail) / (1024 * 1024), 2), round(tot / (1024 * 1024), 2)


def _fast_amd_gpu() -> dict[str, Any]:
    paths = _get_amd_gpu_paths()
    if paths is not None:
        dev, hdir = paths
        vram_used_raw = _read_text(dev / "mem_info_vram_used")
        if vram_used_raw.isdigit():
            vram_tot_raw = _read_text(dev / "mem_info_vram_total")
            gtt_used_raw = _read_text(dev / "mem_info_gtt_used")
            busy_raw = _read_text(dev / "gpu_busy_percent")
            edge_c = None
            hotspot_c = None
            fan_rpm = None
            power_w = None
            if hdir is not None and hdir.exists():
                for tf in sorted(hdir.glob("temp*_input")):
                    traw = _read_text(tf)
                    if not traw.isdigit():
                        continue
                    val_c = round(int(traw) / 1000.0, 1)
                    lbl = _read_text(hdir / tf.name.replace("_input", "_label")).lower()
                    if "edge" in lbl or (edge_c is None and tf.name == "temp1_input"):
                        edge_c = val_c
                    elif "junction" in lbl or "hotspot" in lbl:
                        hotspot_c = val_c
                fraw = _read_text(hdir / "fan1_input")
                if fraw.isdigit():
                    fan_rpm = int(fraw)
                for pf in ("power1_average", "power1_input"):
                    praw = _read_text(hdir / pf)
                    if praw.isdigit():
                        power_w = round(int(praw) / 1_000_000.0, 1)
                        break
            return {
                "gpu_percent": float(busy_raw) if busy_raw.isdigit() else 0.0,
                "vram_used_gib": round(int(vram_used_raw) / (1024**3), 2),
                "vram_total_gib": round(int(vram_tot_raw) / (1024**3), 2) if vram_tot_raw.isdigit() else 16.0,
                "gtt_used_gib": round(int(gtt_used_raw) / (1024**3), 2) if gtt_used_raw.isdigit() else 0.0,
                "gpu_edge_c": edge_c,
                "gpu_hotspot_c": hotspot_c,
                "gpu_fan_rpm": fan_rpm,
                "gpu_power_w": power_w,
            }
    g = get_gpu_status()
    if "error" in g:
        return {}
    return {
        "gpu_percent": float(g.get("utilization_percent") or 0.0),
        "vram_used_gib": round((g.get("vram_used_mb") or 0) / 1024.0, 2),
        "vram_total_gib": round((g.get("vram_total_mb") or 16384) / 1024.0, 2),
        "gtt_used_gib": 0.0,
        "gpu_edge_c": g.get("edge_temperature_c"),
        "gpu_hotspot_c": g.get("hotspot_temperature_c"),
        "gpu_fan_rpm": g.get("fan_rpm"),
        "gpu_power_w": g.get("power_w"),
    }


def _get_hwmon_temp_paths() -> tuple[Path | None, list[Path]]:
    cached = _MC_STATIC_CACHE.get("hwmon_temp_paths")
    if cached is not None:
        return cached
    cpu_path: Path | None = None
    ssd_paths: list[Path] = []
    hwmon_root = Path("/sys/class/hwmon")
    if hwmon_root.exists():
        for hdir in sorted(hwmon_root.glob("hwmon*")):
            chip = _read_text(hdir / "name")
            if chip in ("k10temp", "zenpower", "coretemp"):
                for tf in sorted(hdir.glob("temp*_input")):
                    lbl = _read_text(hdir / tf.name.replace("_input", "_label")).lower()
                    if "tctl" in lbl or "package" in lbl or cpu_path is None:
                        cpu_path = tf
            elif chip in ("nvme", "drivetemp"):
                ssd_paths.extend(sorted(hdir.glob("temp*_input")))
    _MC_STATIC_CACHE["hwmon_temp_paths"] = (cpu_path, ssd_paths)
    return cpu_path, ssd_paths


def _dir_size_mb(root: Path, max_files: int = 8000) -> float:
    import os
    if not root.exists():
        return 0.0
    total = 0
    count = 0
    stack = [str(root)]
    while stack and count < max_files:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    count += 1
                    if count > max_files:
                        break
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return round(total / (1024 * 1024), 1)


def get_storage_status() -> dict[str, Any]:
    import os

    mounts: dict[str, dict[str, str]] = {}
    proc_mounts = Path("/proc/mounts")
    if proc_mounts.exists():
        for line in proc_mounts.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 4:
                dev, mnt, fstype, opts = parts[0], parts[1].replace("\\040", " "), parts[2], parts[3]
                mode = "ro" if "ro" in opts.split(",") else "rw"
                mounts[mnt] = {"device": dev, "fstype": fstype, "mode": mode}

    targets = [
        {"label": "Root OS (256GB SSD)", "path": "/"},
        {"label": "AI Drive (ext4)", "path": "/mnt/ai_data"},
        {"label": "Shared SSD (512GB NTFS)", "path": "/media/vigneswaran-m/Shared1"},
    ]
    rows = []
    for t in targets:
        mp = t["path"]
        info = mounts.get(mp)
        mounted = bool(info) or (mp == "/" and Path("/").exists())
        if not mounted or not Path(mp).exists():
            rows.append({
                "label": t["label"], "path": mp, "mounted": False,
                "device": "-", "fstype": "-", "mode": "-",
                "total_gb": 0.0, "used_gb": 0.0, "free_gb": 0.0, "used_pct": 0.0,
            })
            continue
        st = os.statvfs(mp)
        total = (st.f_blocks * st.f_frsize) / (1024**3)
        avail = (st.f_bavail * st.f_frsize) / (1024**3)
        used = max(0.0, total - avail)
        pct = round((used / total) * 100.0, 1) if total > 0 else 0.0
        rows.append({
            "label": t["label"], "path": mp, "mounted": True,
            "device": info["device"] if info else "rootfs",
            "fstype": info["fstype"] if info else "ext4",
            "mode": info["mode"] if info else "rw",
            "total_gb": round(total, 1), "used_gb": round(used, 1),
            "free_gb": round(avail, 1), "used_pct": pct,
        })

    home = Path.home()
    caches = [
        {"name": "/tmp/gradio", "mb": _dir_size_mb(Path("/tmp/gradio"))},
        {"name": "~/.cache/pip", "mb": _dir_size_mb(home / ".cache/pip")},
        {"name": "~/.cache/uv", "mb": _dir_size_mb(home / ".cache/uv")},
    ]
    return {"partitions": rows, "caches": caches}


def get_studio_dock() -> dict[str, Any]:
    import socket

    services = [
        {"name": "SD.Next", "port": 7860, "url": "http://127.0.0.1:7860/", "hint": "cd /mnt/ai_data/environments/sdnext/app && ./webui.sh --use-rocm --listen --api"},
        {"name": "Voice Studio", "port": 7861, "url": "http://127.0.0.1:7861/", "hint": "Qwen3-TTS Gradio (:7861)"},
        {"name": "AssetFurnace", "port": 8777, "url": "http://127.0.0.1:8777/", "hint": "/mnt/ai_data/apps/assetfurnace (:8777)"},
        {"name": "ACE Music", "port": 23765, "url": "http://127.0.0.1:23765/", "launch_endpoint": "/music/launch", "hint": "studio music (:23765)"},
        {"name": "Open WebUI", "port": 8080, "url": "http://127.0.0.1:8080/", "hint": "Docker container (:8080)"},
        {"name": "n8n", "port": 5678, "url": "http://127.0.0.1:5678/", "hint": "Docker container (:5678)"},
    ]
    out = []
    for svc in services:
        online = False
        try:
            with socket.create_connection(("127.0.0.1", svc["port"]), timeout=0.08):
                online = True
        except OSError:
            online = False
        out.append({**svc, "online": online})
    return {"services": out}


TOOLS["storage"] = get_storage_status
TOOLS["dock"] = get_studio_dock


# === MISSION CENTER MAX-DETAIL TELEMETRY ===


def _mc_pcie_gen(speed_str: str) -> str:
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)", speed_str or "")
    if not m:
        return speed_str or "-"
    gt = float(m.group(1))
    gen_map = ((2.5, "Gen 1"), (5.0, "Gen 2"), (8.0, "Gen 3"), (16.0, "Gen 4"), (32.0, "Gen 5"), (64.0, "Gen 6"))
    for thr, lbl in gen_map:
        if abs(gt - thr) < 0.6:
            return lbl
    return f"{gt:g} GT/s"


def _mc_parse_dpm_ghz(text: str) -> tuple[float | None, float | None]:
    cur_mhz = None
    max_mhz = None
    for line in (text or "").splitlines():
        m = re.search(r"(\d+)\s*Mhz", line, flags=re.I)
        if not m:
            continue
        val = int(m.group(1))
        if max_mhz is None or val > max_mhz:
            max_mhz = val
        if "*" in line:
            cur_mhz = val
    return (round(cur_mhz / 1000.0, 2) if cur_mhz is not None else None,
            round(max_mhz / 1000.0, 2) if max_mhz is not None else None)


def _mc_gpu_extra() -> dict[str, Any]:
    paths = _get_amd_gpu_paths()
    if paths is None:
        return {}
    dev, hdir = paths

    if "gpu_static" not in _MC_STATIC_CACHE:
        uev = {}
        for ln in _read_text(dev / "uevent").splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                uev[k.strip()] = v.strip()
        max_spd = _mc_pcie_gen(_read_text(dev / "max_link_speed"))
        max_w = _read_text(dev / "max_link_width")
        _MC_STATIC_CACHE["gpu_static"] = {
            "gpu_pci_slot": uev.get("PCI_SLOT_NAME") or dev.resolve().name,
            "gpu_driver": uev.get("DRIVER") or "amdgpu",
            "gpu_pcie_max": f"PCIe {max_spd} x{max_w}" if max_w else f"PCIe {max_spd}",
        }

    out = dict(_MC_STATIC_CACHE["gpu_static"])
    cur_spd = _mc_pcie_gen(_read_text(dev / "current_link_speed"))
    cur_w = _read_text(dev / "current_link_width")
    out["gpu_pcie_cur"] = f"PCIe {cur_spd} x{cur_w}" if cur_w else f"PCIe {cur_spd}"

    gtt_tot = _read_text(dev / "mem_info_gtt_total")
    if gtt_tot.isdigit():
        out["gtt_total_gib"] = round(int(gtt_tot) / (1024 ** 3), 2)

    sclk_cur, sclk_max = _mc_parse_dpm_ghz(_read_text(dev / "pp_dpm_sclk"))
    mclk_cur, mclk_max = _mc_parse_dpm_ghz(_read_text(dev / "pp_dpm_mclk"))
    power_cap_w = None
    gpu_mem_c = None

    if hdir is not None and hdir.exists():
        f1 = _read_text(hdir / "freq1_input")
        if f1.isdigit():
            sclk_cur = round(int(f1) / 1e9, 2)
        f2 = _read_text(hdir / "freq2_input")
        if f2.isdigit():
            mclk_cur = round(int(f2) / 1e9, 2)
        for pf in ("power1_cap", "power1_cap_default", "power1_cap_max"):
            praw = _read_text(hdir / pf)
            if praw.isdigit() and int(praw) > 0:
                power_cap_w = round(int(praw) / 1_000_000.0, 0)
                break
        mem_tf = _MC_STATIC_CACHE.get("gpu_mem_temp_path")
        if mem_tf is None:
            for tf in sorted(hdir.glob("temp*_input")):
                if "mem" in _read_text(hdir / tf.name.replace("_input", "_label")).lower():
                    mem_tf = tf
                    _MC_STATIC_CACHE["gpu_mem_temp_path"] = tf
                    break
        if mem_tf is not None:
            traw = _read_text(mem_tf)
            if traw.isdigit():
                gpu_mem_c = round(int(traw) / 1000.0, 1)

    out["gpu_sclk_ghz"] = sclk_cur
    out["gpu_sclk_max_ghz"] = sclk_max
    out["gpu_mclk_ghz"] = mclk_cur
    out["gpu_mclk_max_ghz"] = mclk_max
    out["gpu_power_cap_w"] = power_cap_w
    out["gpu_mem_c"] = gpu_mem_c
    return out


def _mc_cpu_mem_extra(meminfo: dict[str, int] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    freq_paths = _MC_STATIC_CACHE.get("cpu_freq_paths")
    if freq_paths is None:
        cpuroot = Path("/sys/devices/system/cpu")
        freq_paths = sorted(cpuroot.glob("cpu[0-9]*/cpufreq/scaling_cur_freq")) if cpuroot.exists() else []
        _MC_STATIC_CACHE["cpu_freq_paths"] = freq_paths

    freqs: list[int] = []
    for f in freq_paths:
        raw = _read_text(f)
        if raw.isdigit():
            freqs.append(int(raw))
    if freqs:
        out["cpu_freq_ghz"] = round((sum(freqs) / len(freqs)) / 1_000_000.0, 2)
    else:
        mhz_vals = []
        for ln in _read_text(Path("/proc/cpuinfo")).splitlines():
            if ln.startswith("cpu MHz"):
                try:
                    mhz_vals.append(float(ln.split(":", 1)[1].strip()))
                except ValueError:
                    pass
        if mhz_vals:
            out["cpu_freq_ghz"] = round((sum(mhz_vals) / len(mhz_vals)) / 1000.0, 2)

    if "cpu_static" not in _MC_STATIC_CACHE:
        model_name = "CPU"
        for ln in _read_text(Path("/proc/cpuinfo")).splitlines():
            if ln.startswith("model name"):
                model_name = ln.split(":", 1)[1].strip()
                break
        _MC_STATIC_CACHE["cpu_static"] = {
            "cpu_model": model_name,
            "cpu_threads": os.cpu_count() or 0,
        }
    out.update(_MC_STATIC_CACHE["cpu_static"])

    lavg = _read_text(Path("/proc/loadavg")).split()
    if len(lavg) >= 3:
        out["load_avg"] = f"{lavg[0]} / {lavg[1]} / {lavg[2]}"

    info = meminfo if meminfo is not None else _parse_meminfo_kb()
    cached_kb = info.get("Cached", 0) + info.get("Buffers", 0) + info.get("SReclaimable", 0)
    swap_tot = info.get("SwapTotal", 0)
    swap_free = info.get("SwapFree", 0)
    out["ram_cached_gib"] = round(cached_kb / (1024 * 1024), 2)
    out["swap_used_gib"] = round(max(0, swap_tot - swap_free) / (1024 * 1024), 2)
    out["swap_total_gib"] = round(swap_tot / (1024 * 1024), 2)
    return out


def _mc_find_block_temp_path(bdev: str) -> Path | None:
    dev_dir = Path(f"/sys/block/{bdev}/device")
    for pat in ("hwmon/hwmon*/temp1_input", "hwmon*/temp1_input"):
        for tf in sorted(dev_dir.glob(pat)):
            if tf.is_file():
                return tf
    if bdev.startswith("nvme"):
        ctrl = re.sub(r"n\d+$", "", bdev)
        for tf in sorted(Path(f"/sys/class/nvme/{ctrl}").glob("hwmon*/temp1_input")):
            if tf.is_file():
                return tf
    return None


def _get_disks_meta(now: float) -> list[dict[str, Any]]:
    cached = _MC_STATIC_CACHE.get("disks_meta")
    if cached is not None and (now - cached[0]) < 60.0:
        return cached[1]
    meta: list[dict[str, Any]] = []
    sys_block = Path("/sys/block")
    if sys_block.exists():
        for d in sorted(sys_block.iterdir()):
            name = d.name
            if name.startswith(("loop", "ram", "zram", "dm-", "sr", "md")):
                continue
            if not (d / "device").exists():
                continue
            model = _read_text(d / "device/model") or name
            size_sec = _read_text(d / "size")
            size_gb = int(round((int(size_sec) * 512) / (1000 ** 3), 0)) if size_sec.isdigit() else 0
            meta.append({
                "name": name,
                "model": model,
                "bus": "NVMe" if name.startswith("nvme") else "SATA",
                "size_gb": size_gb,
                "temp_path": _mc_find_block_temp_path(name),
            })
    _MC_STATIC_CACHE["disks_meta"] = (now, meta)
    return meta


def _mc_disks_live() -> list[dict[str, Any]]:
    global _MC_PREV_DISK
    now = time.monotonic()
    disks_meta = _get_disks_meta(now)
    phys_set = {d["name"] for d in disks_meta}

    cur_stats: dict[str, tuple[int, int, int]] = {}
    for ln in _read_text(Path("/proc/diskstats")).splitlines():
        parts = ln.split()
        if len(parts) < 14:
            continue
        name = parts[2]
        if name in phys_set:
            cur_stats[name] = (int(parts[5]), int(parts[9]), int(parts[12]))

    prev = _MC_PREV_DISK
    _MC_PREV_DISK = (now, cur_stats)
    dt_s = max(0.05, now - prev[0]) if prev else 0.0

    rows: list[dict[str, Any]] = []
    for dm in disks_meta:
        name = dm["name"]
        r_mbs = w_mbs = busy_pct = 0.0
        if prev and dt_s > 0 and name in cur_stats and name in prev[1]:
            sr1, sw1, io1 = cur_stats[name]
            sr0, sw0, io0 = prev[1][name]
            r_mbs = round(max(0, sr1 - sr0) * 512 / (1024 * 1024) / dt_s, 1)
            w_mbs = round(max(0, sw1 - sw0) * 512 / (1024 * 1024) / dt_s, 1)
            busy_pct = round(min(100.0, max(0, io1 - io0) / (dt_s * 1000.0) * 100.0), 1)
        temp_c = None
        tp = dm["temp_path"]
        if tp is not None:
            raw_t = _read_text(tp)
            if raw_t.isdigit():
                temp_c = round(int(raw_t) / 1000.0, 1)
        rows.append({
            "name": name,
            "model": dm["model"],
            "bus": dm["bus"],
            "size_gb": dm["size_gb"],
            "temp_c": temp_c,
            "read_mb_s": r_mbs,
            "write_mb_s": w_mbs,
            "busy_pct": busy_pct,
        })
    return rows


def _mc_net_live() -> list[dict[str, Any]]:
    global _MC_PREV_NET
    now = time.monotonic()
    cur: dict[str, tuple[int, int]] = {}
    for ln in _read_text(Path("/proc/net/dev")).splitlines()[2:]:
        if ":" not in ln:
            continue
        iface, rest = ln.split(":", 1)
        iface = iface.strip()
        if iface == "lo" or iface.startswith(("veth", "br-")):
            continue
        vals = rest.split()
        if len(vals) >= 10 and vals[0].isdigit() and vals[8].isdigit():
            cur[iface] = (int(vals[0]), int(vals[8]))

    prev = _MC_PREV_NET
    _MC_PREV_NET = (now, cur)
    dt_s = max(0.05, now - prev[0]) if prev else 0.0

    rows: list[dict[str, Any]] = []
    for iface, (rx1, tx1) in sorted(cur.items()):
        state = _read_text(Path(f"/sys/class/net/{iface}/operstate")) or "unknown"
        if state == "down" and iface.startswith(("wl", "docker")):
            continue
        rx_kbs = tx_kbs = 0.0
        if prev and dt_s > 0 and iface in prev[1]:
            rx0, tx0 = prev[1][iface]
            rx_kbs = round(max(0, rx1 - rx0) / 1024.0 / dt_s, 1)
            tx_kbs = round(max(0, tx1 - tx0) / 1024.0 / dt_s, 1)
        rows.append({
            "iface": iface,
            "state": state,
            "rx_kb_s": rx_kbs,
            "tx_kb_s": tx_kbs,
        })
    return rows


def get_live_metrics() -> dict[str, Any]:
    global _LIVE_CACHE
    with _LIVE_LOCK:
        now = time.monotonic()
        if _LIVE_CACHE is not None and (now - _LIVE_CACHE[0]) < _LIVE_CACHE_TTL_S:
            return dict(_LIVE_CACHE[1])

        cpu_pct = _fast_cpu_percent()
        meminfo = _parse_meminfo_kb()
        ram_used, ram_total = _fast_mem_gib(meminfo)
        gpu = _fast_amd_gpu()

        cpu_path, ssd_paths = _get_hwmon_temp_paths()
        cpu_temp_c = None
        if cpu_path is not None:
            raw_cpu = _read_text(cpu_path)
            if raw_cpu.isdigit():
                cpu_temp_c = round(int(raw_cpu) / 1000.0, 1)

        ssd_temps: list[float] = []
        for tf in ssd_paths:
            raw_s = _read_text(tf)
            if raw_s.isdigit():
                ssd_temps.append(round(int(raw_s) / 1000.0, 1))

        data: dict[str, Any] = {
            "ts_epoch": round(time.time(), 2),
            "cpu_percent": cpu_pct,
            "ram_used_gib": ram_used,
            "ram_total_gib": ram_total,
            "gpu_percent": gpu.get("gpu_percent", 0.0),
            "vram_used_gib": gpu.get("vram_used_gib", 0.0),
            "vram_total_gib": gpu.get("vram_total_gib", 16.0),
            "gtt_used_gib": gpu.get("gtt_used_gib", 0.0),
            "gpu_edge_c": gpu.get("gpu_edge_c"),
            "gpu_hotspot_c": gpu.get("gpu_hotspot_c"),
            "gpu_fan_rpm": gpu.get("gpu_fan_rpm"),
            "gpu_power_w": gpu.get("gpu_power_w"),
            "cpu_temp_c": cpu_temp_c,
            "ssd_max_c": max(ssd_temps) if ssd_temps else None,
        }
        data.update(_mc_gpu_extra())
        data.update(_mc_cpu_mem_extra(meminfo))
        data["disks"] = _mc_disks_live()
        data["net"] = _mc_net_live()
        _LIVE_CACHE = (now, data)
        return dict(data)


TOOLS["live"] = get_live_metrics
