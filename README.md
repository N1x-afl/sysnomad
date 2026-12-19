# SysNomad

Mantenimiento y diagnóstico multi-distro para Linux — funciona igual en **Arch**, **Debian/Ubuntu** y **RHEL/Fedora**, detectando automáticamente el gestor de paquetes correcto (`pacman`, `apt`, `dnf`/`yum`).

Sin dependencias externas: solo librería estándar de Python 3.

```
 ███   █   █   ███   █   █   ███   █   █   ███   ████
██      █ █   ██     ██  █  █   █  ██ ██  █   █  █   █
 ███     █     ███   █ █ █  █   █  █ █ █  █████  █   █
   ██    █       ██  █  ██  █   █  █   █  █   █  █   █
███      █    ███    █   █   ███   █   █  █   █  ████
        Mantenimiento multi-distro para Linux
```

## Características

- **Detección automática de distro**: lee `/etc/os-release` y elige el gestor de paquetes correcto.
- **Menú interactivo** de texto, sin TUI pesada (nada de `rich`/`textual`).
- **Temperatura**: lectura multi-plataforma (hwmon → sysfs `thermal_zone` → fallback a `sensors`), con colores según umbral.
- **Espacio en disco**: particiones reales, agrupa automáticamente subvolúmenes Btrfs que comparten el mismo pool de espacio, excluye mounts de red/FUSE potencialmente colgados (NFS, CIFS, `fuse.*`, autofs) antes de consultarlos.
- **Limpieza del sistema**: caché de paquetes, journal de systemd, huérfanos (Arch), Flatpak sin uso, miniaturas, papelera, `__pycache__` — con confirmación paso a paso.
- **Actualizaciones**: revisar o aplicar según la distro detectada.
- **Auditoría de seguridad del servidor**: firewall (`ufw`/`firewalld`/`iptables`), binarios SUID/SGID fuera de rutas estándar, accesos SSH fallidos, procesos corriendo desde `/tmp`/`/dev/shm`, puertos en escucha y conexiones establecidas.
- **Escaneo de vulnerabilidades (CVE)**: usa la herramienta nativa de cada familia — `arch-audit` en Arch, consulta en lote a [OSV.dev](https://osv.dev) (sin API key) en Debian/Ubuntu, `dnf`/`yum updateinfo list security` en RHEL/Fedora.
- **Auto-actualización**: compara la versión instalada contra este repositorio y se actualiza solo, con backup antes de sobrescribir.

Un detalle de diseño importante: el script **nunca asume que correrlo con `sudo` es seguro para las rutas de usuario**. Solo antepone `sudo` a los comandos puntuales que lo necesitan (gestor de paquetes, `journalctl`), y para todo lo que toca tu `$HOME` (caché, papelera, `__pycache__`) resuelve el usuario real aunque se invoque con sudo, así no termina operando sobre `/root/.cache` por error.

## Capturas

| Menú principal | Información del sistema | Temperatura |
|---|---|---|
| ![Menú](docs/screenshots/menu.png) | ![Info](docs/screenshots/info.png) | ![Temperatura](docs/screenshots/temperatura.png) |

## Instalación

```bash
git clone https://github.com/N1x-afl/sysnomad.git
cd sysnomad
chmod +x sysnomad.py
sudo install -m 755 sysnomad.py /usr/local/bin/sysnomad
sysnomad
```

## Uso

Sin argumentos abre el menú interactivo. También admite flags para uso no interactivo / scripting:

```
sysnomad --info              # información del sistema
sysnomad --temp              # temperatura
sysnomad --disk              # espacio en disco
sysnomad --clean [--yes]     # limpieza del sistema
sysnomad --update [--check-only]
sysnomad --audit             # auditoría de seguridad del servidor
sysnomad --cve               # escaneo de vulnerabilidades
sysnomad --self-update [--yes]
sysnomad --all               # ejecuta todos los módulos de diagnóstico
sysnomad --no-color          # desactiva colores ANSI
sysnomad --version
```

## Licencia

[MIT](LICENSE) — Autor: [N1x-afl](https://github.com/N1x-afl)
