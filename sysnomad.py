#!/usr/bin/env python3
"""
SysNomad — Mantenimiento y diagnóstico multi-distro para Linux.

Funciona en cualquier distro basada en Arch, Debian/Ubuntu o RHEL/Fedora,
detectando automáticamente el gestor de paquetes correcto.

Sin dependencias externas: solo librería estándar de Python 3.

Autor: N1x-afl
Licencia: MIT
"""

from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import platform
import pwd
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

VERSION = "1.1.1"

# Repo de referencia para auto-actualización (ajustar una vez publicado en GitHub).
GITHUB_REPO = "N1x-afl/sysnomad"
RAW_SCRIPT_URL = f"https://raw.githubusercontent.com/{GITHUB_REPO}/main/sysnomad.py"

OSV_BATCH_URL = "https://api.osv.dev/v1/querybatch"

# --------------------------------------------------------------------------- #
#  Colores (ANSI puro, sin librerías externas)
# --------------------------------------------------------------------------- #


class C:
    """Códigos ANSI. Se desactivan solos si la salida no es una TTY o con --no-color."""

    enabled = sys.stdout.isatty()

    @classmethod
    def wrap(cls, code: str, text: str) -> str:
        if not cls.enabled:
            return text
        return f"\033[{code}m{text}\033[0m"

    @classmethod
    def bold(cls, t): return cls.wrap("1", t)
    @classmethod
    def dim(cls, t): return cls.wrap("2", t)
    @classmethod
    def red(cls, t): return cls.wrap("31", t)
    @classmethod
    def green(cls, t): return cls.wrap("32", t)
    @classmethod
    def yellow(cls, t): return cls.wrap("33", t)
    @classmethod
    def blue(cls, t): return cls.wrap("34", t)
    @classmethod
    def magenta(cls, t): return cls.wrap("35", t)
    @classmethod
    def cyan(cls, t): return cls.wrap("36", t)
    @classmethod
    def gray(cls, t): return cls.wrap("90", t)


def hr(char: str = "─", length: int = 70) -> str:
    return C.gray(char * length)


# --------------------------------------------------------------------------- #
#  Banner ASCII (generado por fuente de bloque propia — sin pyfiglet)
# --------------------------------------------------------------------------- #

_FONT5 = {
    "S": [" ███ ", "██   ", " ███ ", "   ██", "███  "],
    "Y": ["█   █", " █ █ ", "  █  ", "  █  ", "  █  "],
    "N": ["█   █", "██  █", "█ █ █", "█  ██", "█   █"],
    "O": [" ███ ", "█   █", "█   █", "█   █", " ███ "],
    "M": ["█   █", "██ ██", "█ █ █", "█   █", "█   █"],
    "A": [" ███ ", "█   █", "█████", "█   █", "█   █"],
    "D": ["████ ", "█   █", "█   █", "█   █", "████ "],
}


def render_banner(word: str, color_fn=C.cyan) -> str:
    rows = ["", "", "", "", ""]
    for letter in word.upper():
        glyph = _FONT5.get(letter, ["     "] * 5)
        for i in range(5):
            rows[i] += glyph[i] + "  "
    return "\n".join(color_fn(r) for r in rows)


def print_banner() -> None:
    print()
    print(render_banner("SYSNOMAD"))
    print(C.dim(f"        Mantenimiento multi-distro para Linux · v{VERSION}"))
    print()


# --------------------------------------------------------------------------- #
#  Detección de distro y gestor de paquetes
# --------------------------------------------------------------------------- #


@dataclass
class DistroInfo:
    id: str = "desconocido"
    id_like: str = ""
    pretty_name: str = "Linux"
    family: str = "unknown"       # arch | debian | rhel | suse | unknown
    pkg_manager: str = "ninguno"  # pacman | apt | dnf | yum | zypper
    has_sudo: bool = False


def detect_distro() -> DistroInfo:
    info = DistroInfo()
    os_release = Path("/etc/os-release")
    data = {}
    if os_release.exists():
        for line in os_release.read_text().splitlines():
            if "=" in line:
                k, _, v = line.partition("=")
                data[k.strip()] = v.strip().strip('"')

    info.id = data.get("ID", "desconocido")
    info.id_like = data.get("ID_LIKE", "")
    info.pretty_name = data.get("PRETTY_NAME", platform.platform())

    haystack = f"{info.id} {info.id_like}".lower()
    if any(x in haystack for x in ("arch", "manjaro", "cachyos", "endeavouros")):
        info.family = "arch"
    elif any(x in haystack for x in ("debian", "ubuntu", "mint", "pop")):
        info.family = "debian"
    elif any(x in haystack for x in ("rhel", "fedora", "centos", "rocky", "alma")):
        info.family = "rhel"
    elif any(x in haystack for x in ("suse", "opensuse")):
        info.family = "suse"
    else:
        info.family = "unknown"

    if shutil.which("pacman"):
        info.pkg_manager = "pacman"
    elif shutil.which("apt"):
        info.pkg_manager = "apt"
    elif shutil.which("dnf"):
        info.pkg_manager = "dnf"
    elif shutil.which("yum"):
        info.pkg_manager = "yum"
    elif shutil.which("zypper"):
        info.pkg_manager = "zypper"

    info.has_sudo = shutil.which("sudo") is not None
    return info


def real_user_home() -> Path:
    """
    Devuelve el HOME del usuario real, incluso si el script corre con sudo.
    (Lección aprendida en CachyClean: correr con sudo rompe rutas de usuario
    porque limpia /root/.cache en vez de las del usuario real.)
    """
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user and sudo_user != "root":
        try:
            return Path(pwd.getpwnam(sudo_user).pw_dir)
        except KeyError:
            pass
    return Path.home()


def run(cmd: list[str], sudo: bool = False, check: bool = False, quiet: bool = False) -> subprocess.CompletedProcess:
    """Ejecuta un comando. Si sudo=True antepone sudo (pide password solo en ese paso)."""
    full_cmd = (["sudo"] + cmd) if sudo else cmd
    if not quiet:
        print(C.gray(f"  $ {' '.join(full_cmd)}"))
    try:
        return subprocess.run(full_cmd, check=check, capture_output=quiet, text=True)
    except FileNotFoundError:
        return subprocess.CompletedProcess(full_cmd, 127, stdout="", stderr="comando no encontrado")


# --------------------------------------------------------------------------- #
#  Módulo 1: Temperatura (multi-plataforma)
# --------------------------------------------------------------------------- #


def read_temp_sysfs() -> list[tuple[str, float]]:
    results = []
    for zone in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
        try:
            name = Path(zone, "type").read_text().strip()
            raw = Path(zone, "temp").read_text().strip()
            temp_c = float(raw) / 1000.0
            if 0 < temp_c < 150:
                results.append((name, temp_c))
        except (OSError, ValueError):
            continue
    return results


def read_temp_hwmon() -> list[tuple[str, float]]:
    results = []
    for hwmon in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        try:
            hw_name = Path(hwmon, "name").read_text().strip()
        except OSError:
            continue
        for temp_input in sorted(glob.glob(f"{hwmon}/temp*_input")):
            label_file = temp_input.replace("_input", "_label")
            label = hw_name
            if Path(label_file).exists():
                try:
                    label = Path(label_file).read_text().strip()
                except OSError:
                    pass
            try:
                raw = Path(temp_input).read_text().strip()
                temp_c = float(raw) / 1000.0
                if 0 < temp_c < 150:
                    results.append((f"{hw_name}/{label}", temp_c))
            except (OSError, ValueError):
                continue
    return results


def read_temp_sensors_cmd() -> list[tuple[str, float]]:
    if not shutil.which("sensors"):
        return []
    results = []
    try:
        out = subprocess.run(["sensors"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return []
    for line in out.splitlines():
        m = re.search(r"^(.+?):\s+\+?(-?\d+\.\d+)°?C", line.strip())
        if m:
            results.append((m.group(1).strip(), float(m.group(2))))
    return results


def module_temperature() -> None:
    print(C.bold("\n🌡  Temperatura del sistema"))
    print(hr())

    readings: list[tuple[str, float]] = []
    readings += read_temp_hwmon()
    if not readings:
        readings += read_temp_sysfs()
    if not readings:
        readings += read_temp_sensors_cmd()

    if not readings:
        print(C.yellow("  No se pudo leer temperatura. Instalá 'lm-sensors' "
                        "(paquete 'lm_sensors' en RHEL/Fedora) y corré 'sensors-detect'."))
        return

    # dedup / orden
    seen = set()
    for name, temp in sorted(readings, key=lambda r: -r[1]):
        key = (name, round(temp, 1))
        if key in seen:
            continue
        seen.add(key)
        if temp >= 85:
            color = C.red
        elif temp >= 70:
            color = C.yellow
        else:
            color = C.green
        print(f"  {name:<30} {color(f'{temp:>5.1f} °C')}")


# --------------------------------------------------------------------------- #
#  Módulo 2: Espacio en disco
# --------------------------------------------------------------------------- #


def human_size(num_bytes: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num_bytes) < 1024:
            return f"{num_bytes:3.1f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.1f} PB"


_REMOTE_FSTYPE_PREFIXES = ("nfs", "cifs", "smbfs", "afs", "fuse.", "autofs", "9p", "glusterfs")
_ALWAYS_EXCLUDE = ("tmpfs", "devtmpfs", "squashfs", "overlay", "efivarfs")


def _risky_mountpoints() -> tuple[list[str], list[str], list[str]]:
    """
    Lee /proc/mounts y separa tipos de filesystem 'de red o FUSE' (que pueden
    colgarse si el recurso remoto no responde) de los locales normales.
    Devuelve (fstypes_riesgosos_a_excluir, mountpoints_riesgosos_para_avisar,
    rutas_planas_de_esos_mountpoints).
    """
    risky_types: set[str] = set()
    risky_mounts: list[str] = []
    risky_paths: list[str] = []
    try:
        with open("/proc/mounts") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 3:
                    continue
                mountpoint, fstype = parts[1], parts[2]
                if any(fstype.startswith(p) for p in _REMOTE_FSTYPE_PREFIXES):
                    risky_types.add(fstype)
                    risky_mounts.append(f"{mountpoint} ({fstype})")
                    risky_paths.append(mountpoint)
    except OSError:
        pass
    return sorted(risky_types), risky_mounts, risky_paths


def _find_pycache_dirs(root: Path, exclude_paths: list[str]) -> list[Path]:
    """
    Busca carpetas __pycache__ bajo 'root' usando os.walk (no Path.rglob),
    podando de entrada cualquier mountpoint de red/FUSE que quede DENTRO del
    árbol (p. ej. ~/GoogleDrive montado con rclone) para no recorrerlo entero
    por una red lenta o colgada.
    """
    found: list[Path] = []
    root_str = str(root)
    exclude_set = {p for p in exclude_paths if p == root_str or p.startswith(root_str + os.sep)}
    for dirpath, dirnames, _ in os.walk(root_str, topdown=True):
        dirnames[:] = [
            d for d in dirnames
            if os.path.join(dirpath, d) not in exclude_set
        ]
        if os.path.basename(dirpath) == "__pycache__":
            found.append(Path(dirpath))
            dirnames[:] = []  # no hace falta bajar más adentro de un __pycache__
    return found


def module_disk() -> None:
    print(C.bold("\n💾  Espacio en disco"))
    print(hr())

    risky_types, risky_mounts, _ = _risky_mountpoints()
    exclude_args = []
    for t in (*_ALWAYS_EXCLUDE, *risky_types):
        exclude_args += ["-x", t]

    try:
        out = subprocess.run(
            ["df", *exclude_args, "--output=source,target,size,used,avail,pcent"],
            capture_output=True, text=True, timeout=15,
        ).stdout
        rows = []
        for part in out.splitlines()[1:]:
            cols = part.split()
            if len(cols) < 6:
                continue
            rows.append({
                "source": cols[0], "target": cols[1],
                "size": cols[2], "used": cols[3], "avail": cols[4], "pcent": cols[5],
            })

        # Agrupar por dispositivo de origen: en Btrfs con subvolúmenes (@, @home, @root...)
        # todos los mountpoints comparten el mismo pool de espacio y dan los mismos
        # números — mostrarlos todos por separado es puro ruido.
        by_source: dict[str, list[dict]] = {}
        for r in rows:
            by_source.setdefault(r["source"], []).append(r)

        for source, group in by_source.items():
            primary = next((r for r in group if r["target"] == "/"), group[0])
            pcent = int(primary["pcent"].rstrip("%"))
            color = C.red if pcent >= 90 else C.yellow if pcent >= 75 else C.green
            print(f"  {primary['target']:<20} {primary['used']:>8} usados / {primary['size']:>8} total  "
                  f"{color(primary['pcent']):>6}")
            others = sorted(r["target"] for r in group if r is not primary)
            if others:
                print(C.dim(f"    (mismo dispositivo Btrfs: {', '.join(others)})"))
    except subprocess.TimeoutExpired:
        print(C.yellow("  'df' no respondió a tiempo incluso excluyendo mounts de red/FUSE conocidos."))
        print(C.yellow("  Puede haber un disco local realmente colgado — revisá con 'df -h' manualmente."))
    except Exception as e:
        print(C.yellow(f"  No se pudo leer df: {e}"))

    if risky_mounts:
        print(C.dim("\n  Mounts de red/FUSE detectados (excluidos del resumen por si están colgados):"))
        for m in risky_mounts:
            print(C.dim(f"    {m}"))

    print(C.dim("\n  Principales consumidores de espacio (puede tardar unos segundos):"))
    home = real_user_home()
    candidates = [
        ("Caché de paquetes", {
            "arch": "/var/cache/pacman/pkg",
            "debian": "/var/cache/apt/archives",
            "rhel": "/var/cache/dnf",
        }),
        ("Caché de usuario (~/.cache)", {"_": str(home / ".cache")}),
        ("Journal de systemd", {"_": "/var/log/journal"}),
        ("Papelera (~/.local/share/Trash)", {"_": str(home / ".local/share/Trash")}),
        ("/tmp", {"_": "/tmp"}),
    ]
    distro = detect_distro()
    for label, paths_by_family in candidates:
        path = paths_by_family.get(distro.family) or paths_by_family.get("_")
        if not path or not Path(path).exists():
            continue
        try:
            out = subprocess.run(["du", "-sh", path], capture_output=True, text=True, timeout=15).stdout
            size = out.split()[0] if out else "?"
            print(f"    {label:<32} {C.cyan(size)}")
        except Exception:
            continue


# --------------------------------------------------------------------------- #
#  Módulo 3: Limpieza
# --------------------------------------------------------------------------- #


def module_clean(auto_yes: bool = False) -> None:
    print(C.bold("\n🧹  Limpieza del sistema"))
    print(hr())
    distro = detect_distro()
    home = real_user_home()

    def confirm(prompt: str) -> bool:
        if auto_yes:
            return True
        resp = input(f"  {prompt} [s/N]: ").strip().lower()
        return resp in ("s", "si", "sí", "y", "yes")

    # 1) Caché del gestor de paquetes (requiere privilegios)
    if confirm(f"¿Limpiar caché de paquetes ({distro.pkg_manager})?"):
        if distro.pkg_manager == "pacman":
            if shutil.which("paccache"):
                run(["paccache", "-rk2"], sudo=True)
            else:
                run(["pacman", "-Sc", "--noconfirm"], sudo=True)
        elif distro.pkg_manager == "apt":
            run(["apt", "clean"], sudo=True)
            run(["apt", "autoremove", "-y"], sudo=True)
        elif distro.pkg_manager in ("dnf", "yum"):
            run([distro.pkg_manager, "clean", "all"], sudo=True)
            run([distro.pkg_manager, "autoremove", "-y"], sudo=True)
        elif distro.pkg_manager == "zypper":
            run(["zypper", "clean", "--all"], sudo=True)
        else:
            print(C.yellow("  Gestor de paquetes no reconocido, se omite."))

    # 2) Journal de systemd
    if shutil.which("journalctl") and confirm("¿Recortar journal de systemd a los últimos 7 días?"):
        run(["journalctl", "--vacuum-time=7d"], sudo=True)

    # 3) Huérfanos (arch)
    if distro.family == "arch" and shutil.which("pacman"):
        orphans = subprocess.run(["pacman", "-Qtdq"], capture_output=True, text=True).stdout.split()
        if orphans and confirm(f"¿Eliminar {len(orphans)} paquete(s) huérfano(s)?"):
            run(["pacman", "-Rns", "--noconfirm", *orphans], sudo=True)

    # 4) flatpak sin uso
    if shutil.which("flatpak") and confirm("¿Eliminar runtimes de Flatpak sin uso?"):
        run(["flatpak", "uninstall", "--unused", "-y"])

    # 5) Caché de usuario, thumbnails, papelera, __pycache__ — NUNCA con sudo,
    #    siempre sobre el HOME del usuario real (ver real_user_home()).
    user_targets = {
        "Miniaturas (~/.cache/thumbnails)": home / ".cache/thumbnails",
        "Papelera (~/.local/share/Trash)": home / ".local/share/Trash",
    }
    for label, path in user_targets.items():
        if path.exists() and confirm(f"¿Vaciar {label}?"):
            try:
                shutil.rmtree(path)
                path.mkdir(parents=True, exist_ok=True)
                print(C.green(f"    OK: {label}"))
            except Exception as e:
                print(C.red(f"    Error limpiando {label}: {e}"))

    if confirm(f"¿Borrar carpetas __pycache__ dentro de {home}? (puede tardar)"):
        _, risky_mounts_in_home, risky_paths = _risky_mountpoints()
        skipped = [m for m in risky_mounts_in_home if m.split(" ")[0].startswith(str(home))]
        if skipped:
            print(C.dim("    Se omiten mounts de red/FUSE dentro del home (para no colgarse):"))
            for m in skipped:
                print(C.dim(f"      {m}"))
        count = 0
        for p in _find_pycache_dirs(home, risky_paths):
            try:
                shutil.rmtree(p)
                count += 1
            except Exception:
                pass
        print(C.green(f"    {count} carpeta(s) __pycache__ eliminadas"))

    print(C.green("\n  Limpieza finalizada."))


# --------------------------------------------------------------------------- #
#  Módulo 4: Actualizaciones
# --------------------------------------------------------------------------- #


def module_updates(check_only: bool = False) -> None:
    print(C.bold("\n⬆️   Actualizaciones del sistema"))
    print(hr())
    distro = detect_distro()
    print(C.dim(f"  Distro: {distro.pretty_name}  |  Gestor: {distro.pkg_manager}"))

    if distro.pkg_manager == "pacman":
        run(["pacman", "-Sy"], sudo=True)
        pending = subprocess.run(["pacman", "-Qu"], capture_output=True, text=True).stdout.strip()
        if pending:
            print(C.yellow(f"\n  Paquetes pendientes:\n{pending}"))
        else:
            print(C.green("\n  Sistema al día."))
        if not check_only and pending:
            run(["pacman", "-Su", "--noconfirm"], sudo=True)

    elif distro.pkg_manager == "apt":
        run(["apt", "update"], sudo=True)
        pending = subprocess.run(["apt", "list", "--upgradable"], capture_output=True, text=True).stdout
        lines = [l for l in pending.splitlines() if "/" in l]
        print(C.yellow(f"\n  {len(lines)} paquete(s) pendiente(s)") if lines else C.green("\n  Sistema al día."))
        if not check_only and lines:
            run(["apt", "upgrade", "-y"], sudo=True)

    elif distro.pkg_manager in ("dnf", "yum"):
        out = subprocess.run([distro.pkg_manager, "check-update"], capture_output=True, text=True).stdout
        pending_lines = [l for l in out.splitlines() if l and not l.startswith(("Last", "Obsolet"))]
        print(C.yellow(f"\n  {len(pending_lines)} línea(s) de actualización detectadas") if pending_lines
              else C.green("\n  Sistema al día."))
        if not check_only and pending_lines:
            run([distro.pkg_manager, "upgrade", "-y"], sudo=True)

    elif distro.pkg_manager == "zypper":
        run(["zypper", "refresh"], sudo=True)
        if not check_only:
            run(["zypper", "update", "-y"], sudo=True)

    else:
        print(C.red("  No se reconoce un gestor de paquetes soportado en este sistema."))


# --------------------------------------------------------------------------- #
#  Módulo 5: Información general del sistema
# --------------------------------------------------------------------------- #


def module_info() -> None:
    print(C.bold("\n🖥   Información del sistema"))
    print(hr())
    distro = detect_distro()
    uname = platform.uname()
    try:
        with open("/proc/uptime") as f:
            up_seconds = float(f.readline().split()[0])
        up_delta = datetime.timedelta(seconds=int(up_seconds))
    except Exception:
        up_delta = "desconocido"

    try:
        load1, load5, load15 = os.getloadavg()
        load_str = f"{load1:.2f} {load5:.2f} {load15:.2f}"
    except (OSError, AttributeError):
        load_str = "n/d"

    rows = [
        ("Distro", distro.pretty_name),
        ("Familia detectada", distro.family),
        ("Gestor de paquetes", distro.pkg_manager),
        ("Kernel", uname.release),
        ("Arquitectura", uname.machine),
        ("Hostname", uname.node),
        ("Uptime", str(up_delta)),
        ("Load average (1/5/15 min)", load_str),
        ("Python", platform.python_version()),
    ]
    for label, value in rows:
        print(f"  {label:<28} {C.cyan(str(value))}")


# --------------------------------------------------------------------------- #
#  Módulo 6: Auditoría de servidor (firewall, SUID/SGID, accesos fallidos,
#            procesos y conexiones sospechosas)
# --------------------------------------------------------------------------- #


def _audit_firewall(distro: DistroInfo) -> None:
    print(C.bold("\n  » Firewall"))
    if shutil.which("ufw"):
        out = subprocess.run(["ufw", "status", "verbose"], capture_output=True, text=True).stdout
        active = "Status: active" in out
        print(f"    ufw: {C.green('activo') if active else C.red('inactivo')}")
        if active:
            for line in out.splitlines()[1:6]:
                print(f"      {line.strip()}")
    elif shutil.which("firewall-cmd"):
        state = subprocess.run(["firewall-cmd", "--state"], capture_output=True, text=True).stdout.strip()
        print(f"    firewalld: {C.green(state) if state == 'running' else C.red(state or 'detenido')}")
        if state == "running":
            zones = subprocess.run(["firewall-cmd", "--get-active-zones"],
                                    capture_output=True, text=True).stdout.strip()
            print(f"      zonas activas: {zones or '(ninguna)'}")
    elif shutil.which("iptables"):
        rules = subprocess.run(["iptables", "-L", "-n"], capture_output=True, text=True).stdout
        n_rules = max(0, len(rules.splitlines()) - 8)
        print(f"    iptables presente, ~{n_rules} regla(s) en tablas base")
    else:
        print(C.yellow("    No se detectó ufw, firewalld ni iptables."))


def _audit_suid_sgid() -> None:
    print(C.bold("\n  » Binarios SUID/SGID fuera de rutas estándar"))
    standard_dirs = {"/usr/bin", "/usr/sbin", "/bin", "/sbin", "/usr/libexec", "/usr/lib"}
    try:
        out = subprocess.run(
            ["find", "/", "-xdev", "(", "-perm", "-4000", "-o", "-perm", "-2000", ")", "-type", "f"],
            capture_output=True, text=True, timeout=25,
        ).stdout
    except Exception:
        out = ""
    hits = [p for p in out.splitlines() if not any(p.startswith(d + "/") for d in standard_dirs)]
    if hits:
        print(C.yellow(f"    {len(hits)} archivo(s) fuera de rutas estándar (revisar manualmente):"))
        for p in hits[:15]:
            print(f"      {p}")
    else:
        print(C.green("    Sin hallazgos fuera de lo esperado."))


def _audit_failed_logins(distro: DistroInfo, limit: int = 10) -> None:
    print(C.bold("\n  » Intentos de acceso fallidos (últimos)"))
    lines: list[str] = []
    if shutil.which("journalctl"):
        out = subprocess.run(
            ["journalctl", "-u", "sshd", "-u", "ssh", "--since", "-7d", "--no-pager"],
            capture_output=True, text=True,
        ).stdout
        lines = [l for l in out.splitlines() if "Failed password" in l or "authentication failure" in l]
    if not lines:
        for logfile in ("/var/log/auth.log", "/var/log/secure"):
            if Path(logfile).exists():
                try:
                    with open(logfile, errors="ignore") as f:
                        lines = [l for l in f if "Failed password" in l or "authentication failure" in l]
                except PermissionError:
                    print(C.yellow(f"    Sin permisos para leer {logfile} (correr con sudo para verlo)."))
                break
    if lines:
        print(C.yellow(f"    {len(lines)} intento(s) fallido(s) en los últimos 7 días, últimos {limit}:"))
        for l in lines[-limit:]:
            print(f"      {l.strip()[:120]}")
    else:
        print(C.green("    Sin intentos fallidos registrados (o sin acceso a logs)."))


def _audit_processes() -> None:
    print(C.bold("\n  » Procesos potencialmente anómalos"))
    out = subprocess.run(["ps", "-eo", "pid,ppid,%cpu,%mem,comm,args"],
                          capture_output=True, text=True).stdout
    suspicious = []
    for line in out.splitlines()[1:]:
        if any(path in line for path in ("/tmp/", "/dev/shm/", "/var/tmp/")):
            suspicious.append(line.strip())
    if suspicious:
        print(C.yellow(f"    {len(suspicious)} proceso(s) corriendo desde /tmp, /dev/shm o /var/tmp:"))
        for l in suspicious[:10]:
            print(f"      {l[:120]}")
    else:
        print(C.green("    Ningún proceso corriendo desde rutas temporales."))


def _audit_connections() -> None:
    print(C.bold("\n  » Conexiones y puertos en escucha"))
    tool = "ss" if shutil.which("ss") else ("netstat" if shutil.which("netstat") else None)
    if not tool:
        print(C.yellow("    Ni 'ss' ni 'netstat' disponibles."))
        return
    cmd = [tool, "-tunp"] if tool == "ss" else ["netstat", "-tunp"]
    out = subprocess.run(cmd, capture_output=True, text=True).stdout
    listening = [l for l in out.splitlines() if "LISTEN" in l]
    established = [l for l in out.splitlines() if "ESTAB" in l]
    print(f"    Puertos en escucha: {C.cyan(str(len(listening)))}")
    for l in listening[:10]:
        print(f"      {l.strip()[:120]}")
    print(f"    Conexiones establecidas: {C.cyan(str(len(established)))}")
    for l in established[:10]:
        print(f"      {l.strip()[:120]}")


def module_security_audit() -> None:
    print(C.bold("\n🛡   Auditoría de seguridad del servidor"))
    print(hr())
    distro = detect_distro()
    _audit_firewall(distro)
    _audit_suid_sgid()
    _audit_failed_logins(distro)
    _audit_processes()
    _audit_connections()


# --------------------------------------------------------------------------- #
#  Módulo 7: Vulnerabilidades / CVE (herramienta nativa por distro + OSV.dev)
# --------------------------------------------------------------------------- #


def _cve_debian() -> None:
    print(C.dim("  Consultando OSV.dev con los paquetes instalados (dpkg)..."))
    try:
        out = subprocess.run(["dpkg-query", "-W", "-f=${Package}\\t${Version}\\n"],
                              capture_output=True, text=True, timeout=15).stdout
    except Exception as e:
        print(C.red(f"  No se pudo listar paquetes: {e}"))
        return

    pkgs = [line.split("\t") for line in out.splitlines() if "\t" in line]
    # OSV.dev soporta la consulta por lotes; se limita el tamaño para no saturar la API.
    queries = [
        {"package": {"name": name, "ecosystem": "Debian"}, "version": version}
        for name, version in pkgs[:300]
    ]
    if not queries:
        print(C.yellow("  No se encontraron paquetes para consultar."))
        return

    try:
        req = urllib.request.Request(
            OSV_BATCH_URL,
            data=json.dumps({"queries": queries}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read())
    except (urllib.error.URLError, TimeoutError) as e:
        print(C.yellow(f"  No se pudo contactar OSV.dev ({e}). ¿Hay conexión a internet?"))
        return

    results = data.get("results", [])
    found = 0
    for (name, version), result in zip(pkgs, results):
        vulns = result.get("vulns", [])
        if vulns:
            found += 1
            ids = ", ".join(v.get("id", "?") for v in vulns[:4])
            print(f"    {C.red(name):<30} {version:<15} {ids}")
    if not found:
        print(C.green("  Sin vulnerabilidades conocidas reportadas por OSV.dev para los paquetes consultados."))
    else:
        print(C.yellow(f"\n  {found} paquete(s) con avisos — revisar versiones disponibles para actualizar."))


def module_cve_scan() -> None:
    print(C.bold("\n🔎  Escaneo de vulnerabilidades conocidas"))
    print(hr())
    distro = detect_distro()

    if distro.family == "arch":
        if shutil.which("arch-audit"):
            run(["arch-audit"])
        else:
            print(C.yellow("  Instalá 'arch-audit' para este chequeo:  sudo pacman -S arch-audit"))
    elif distro.family == "debian":
        _cve_debian()
    elif distro.family == "rhel":
        if distro.pkg_manager in ("dnf", "yum"):
            run([distro.pkg_manager, "updateinfo", "list", "security"], sudo=True)
        else:
            print(C.yellow("  No se encontró dnf/yum para listar avisos de seguridad."))
    else:
        print(C.yellow("  Familia de distro no reconocida para este chequeo."))


# --------------------------------------------------------------------------- #
#  Módulo 8: Auto-actualización
# --------------------------------------------------------------------------- #


def module_self_update(auto_yes: bool = False) -> None:
    print(C.bold("\n⟳  Auto-actualización de SysNomad"))
    print(hr())
    print(C.dim(f"  Versión instalada: {VERSION}"))
    print(C.dim(f"  Repo de referencia: {RAW_SCRIPT_URL}"))

    try:
        with urllib.request.urlopen(RAW_SCRIPT_URL, timeout=15) as resp:
            remote_src = resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError) as e:
        print(C.red(f"  No se pudo descargar la versión remota: {e}"))
        return

    m = re.search(r'^VERSION\s*=\s*"([\d.]+)"', remote_src, re.MULTILINE)
    if not m:
        print(C.red("  No se pudo determinar la versión remota (formato inesperado)."))
        return
    remote_version = m.group(1)

    if remote_version == VERSION:
        print(C.green("  Ya tenés la última versión."))
        return

    print(C.yellow(f"  Nueva versión disponible: {remote_version} (actual: {VERSION})"))
    if not auto_yes:
        resp = input("  ¿Actualizar ahora? [s/N]: ").strip().lower()
        if resp not in ("s", "si", "sí", "y", "yes"):
            print(C.dim("  Actualización cancelada."))
            return

    current_path = Path(__file__).resolve()
    backup_path = current_path.with_suffix(f".bak-{VERSION}.py")
    try:
        shutil.copy2(current_path, backup_path)
        current_path.write_text(remote_src, encoding="utf-8")
        current_path.chmod(current_path.stat().st_mode | 0o111)
        print(C.green(f"  Actualizado a v{remote_version}. Respaldo guardado en {backup_path}"))
    except OSError as e:
        print(C.red(f"  No se pudo escribir la actualización: {e}"))


# --------------------------------------------------------------------------- #
#  Menú interactivo
# --------------------------------------------------------------------------- #


MENU = """
  {n1} Información del sistema
  {n2} Temperatura
  {n3} Espacio en disco
  {n4} Limpieza del sistema
  {n5} Buscar / aplicar actualizaciones del sistema
  {n6} Auditoría de seguridad del servidor
  {n7} Escaneo de vulnerabilidades (CVE)
  {n8} Auto-actualizar SysNomad
  {n9} Ejecutar todo (diagnóstico completo)
  {n0} Salir
"""


def interactive_menu() -> None:
    print_banner()
    distro = detect_distro()
    print(C.dim(f"  Detectado: {distro.pretty_name}  ·  gestor: {distro.pkg_manager}  ·  familia: {distro.family}"))

    while True:
        print(MENU.format(
            n1=C.cyan("[1]"), n2=C.cyan("[2]"), n3=C.cyan("[3]"),
            n4=C.cyan("[4]"), n5=C.cyan("[5]"), n6=C.cyan("[6]"),
            n7=C.cyan("[7]"), n8=C.cyan("[8]"), n9=C.cyan("[9]"), n0=C.gray("[0]"),
        ))
        choice = input(C.bold("  Elegí una opción: ")).strip()

        if choice == "1":
            module_info()
        elif choice == "2":
            module_temperature()
        elif choice == "3":
            module_disk()
        elif choice == "4":
            module_clean()
        elif choice == "5":
            sub = input("  ¿Solo revisar (r) o aplicar (a) actualizaciones? [r/a]: ").strip().lower()
            module_updates(check_only=(sub != "a"))
        elif choice == "6":
            module_security_audit()
        elif choice == "7":
            module_cve_scan()
        elif choice == "8":
            module_self_update()
        elif choice == "9":
            module_info()
            module_temperature()
            module_disk()
            module_clean()
            module_updates(check_only=True)
            module_security_audit()
            module_cve_scan()
        elif choice == "0":
            print(C.green("\n  ¡Listo! Hasta la próxima.\n"))
            break
        else:
            print(C.red("  Opción inválida."))

        input(C.dim("\n  (enter para continuar) "))


# --------------------------------------------------------------------------- #
#  CLI
# --------------------------------------------------------------------------- #


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sysnomad",
        description="SysNomad — mantenimiento y diagnóstico multi-distro para Linux.",
    )
    p.add_argument("--version", action="version", version=f"SysNomad {VERSION}")
    p.add_argument("--no-color", action="store_true", help="Desactiva colores ANSI")
    p.add_argument("--info", action="store_true", help="Muestra información del sistema")
    p.add_argument("--temp", action="store_true", help="Muestra temperatura")
    p.add_argument("--disk", action="store_true", help="Muestra uso de disco")
    p.add_argument("--clean", action="store_true", help="Ejecuta limpieza del sistema")
    p.add_argument("--update", action="store_true", help="Revisa/aplica actualizaciones")
    p.add_argument("--check-only", action="store_true", help="Con --update, solo revisa sin aplicar")
    p.add_argument("--audit", action="store_true", help="Auditoría de seguridad del servidor")
    p.add_argument("--cve", action="store_true", help="Escaneo de vulnerabilidades (CVE)")
    p.add_argument("--self-update", action="store_true", help="Auto-actualiza SysNomad desde GitHub")
    p.add_argument("--yes", action="store_true", help="Responde 'sí' a todas las confirmaciones (--clean, --self-update)")
    p.add_argument("--all", action="store_true", help="Ejecuta todos los módulos de diagnóstico")
    return p


def main() -> None:
    args = build_parser().parse_args()
    if args.no_color:
        C.enabled = False

    any_flag = any([args.info, args.temp, args.disk, args.clean, args.update,
                     args.audit, args.cve, args.self_update, args.all])
    if not any_flag:
        interactive_menu()
        return

    print_banner()
    if args.info or args.all:
        module_info()
    if args.temp or args.all:
        module_temperature()
    if args.disk or args.all:
        module_disk()
    if args.clean or args.all:
        module_clean(auto_yes=args.yes)
    if args.update or args.all:
        module_updates(check_only=args.check_only or args.all)
    if args.audit or args.all:
        module_security_audit()
    if args.cve or args.all:
        module_cve_scan()
    if args.self_update:
        module_self_update(auto_yes=args.yes)
    print()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(C.yellow("\n\n  Interrumpido por el usuario."))
        sys.exit(130)
