"""Qué hay instalado, qué se puede actualizar y cómo quitarlo."""
import os
import re
import unicodedata
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib

import core
from core import APT, Problem, output, run

PROTECTED = re.compile(
    r"^(apt|dpkg|sudo|libc6|bash|coreutils.*|systemd.*|udev|init|gdm3|gnome-shell|gnome-session.*|"
    r"mutter.*|xwayland|xserver-xorg.*|ubuntu-session|network-manager|polkitd|pkexec|python3|"
    r"python3-gi|libgtk-4-1|libadwaita-1-0|grub.*|shim-signed|linux-(image|generic|modules).*|"
    r"snapd|bare|core\d*|gtk-common-themes|gnome-\d+-\d+.*|mesa-.*)(:\w+)?$")
SOURCES = {"apt": "Ubuntu", "snap": "Snap", "flatpak": "Flatpak", "local": "Archivo"}


def plain(text):
    return unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()


class Item:
    def __init__(self, source, ident, name=None, version="", summary="", icon=None,
                 desktop=None, scope=""):
        self.source, self.id, self.version, self.summary = source, ident, version, summary
        self.name, self.icon, self.desktop, self.scope = name or ident, icon, desktop, scope
        self.is_app = desktop is not None or source in ("flatpak", "local")
        self.update = None  # versión nueva disponible

    @property
    def protected(self):
        return self.source in ("apt", "snap") and bool(PROTECTED.match(self.id))

    def matches(self, words):
        text = plain(f"{self.name} {self.id} {self.summary}")
        return all(w in text for w in words)

    def apply_entry(self, path):
        """Nombre, icono y descripción tal como aparecen en el menú."""
        try:
            info = Gio.DesktopAppInfo.new_from_filename(str(path))
        except TypeError:
            return False
        if info is None or not info.should_show():
            return False
        self.name, self.icon = info.get_display_name(), info.get_icon()
        self.summary = info.get_description() or self.summary
        self.desktop, self.is_app = str(path), True
        return True


def apt_items():
    out = output("dpkg-query", "-W",
                 "-f=${db:Status-Status}\t${binary:Package}\t${Version}\t${binary:Summary}\n") or ""
    items = {}
    for line in out.splitlines():
        status, name, version, summary = (line.split("\t") + ["", "", ""])[:4]
        if status == "installed":
            items[name.split(":")[0]] = Item("apt", name, version=version, summary=summary)
    entries = [str(p) for p in Path("/usr/share/applications").glob("*.desktop")]
    if entries:
        owners = output_any("dpkg", "-S", *entries)
        for line in owners.splitlines():
            pkg, _, path = line.partition(": ")
            item = items.get(pkg.split(",")[0].split(":")[0])
            if item and not item.is_app:
                item.apply_entry(path)
    return list(items.values())


def output_any(*cmd):
    """Como output(), pero conserva la respuesta aunque algún elemento falle (dpkg -S)."""
    import subprocess
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def snap_items():
    items = []
    for line in (output("snap", "list") or "").splitlines()[1:]:
        name, version = line.split()[:2]
        item = Item("snap", name, version=version)
        for entry in sorted(Path("/var/lib/snapd/desktop/applications").glob(f"{name}_*.desktop")):
            if item.apply_entry(entry):
                break
        items.append(item)
    return items


def flatpak_items():
    out = output("flatpak", "list", "--app", "--columns=application,version,name,installation") or ""
    items = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 4:
            ident, version, name, scope = parts
            items.append(Item("flatpak", ident, name, version, icon=Gio.ThemedIcon.new(ident),
                              scope=scope))
    return items


def local_items():
    """Los AppImage y comprimidos que instaló este programa."""
    items = []
    if not core.APPS.is_dir():
        return items
    for p in core.APPS.iterdir():
        if p.suffix == ".AppImage" and not p.name.startswith("."):
            name, record = p.stem, core.APPS / f".{p.stem}.version"
        elif p.is_dir() and (p / ".instalador-version").exists():
            name, record = p.name, p / ".instalador-version"
        else:
            continue
        item = Item("local", name, name.replace("-", " ").title(),
                    record.read_text().strip() if record.exists() else "")
        entry = core.MENU / f"instalador-{name}.desktop"
        if entry.exists():
            item.apply_entry(entry)
        items.append(item)
    return items


def listing():
    items = apt_items() + snap_items() + flatpak_items() + local_items()
    return sorted(items, key=lambda i: plain(i.name))


def add_updates(items):
    """Marca lo que tiene versión nueva. Puede tardar porque consulta las tiendas."""
    found = {}
    for line in (output("apt", "list", "--upgradable") or "").splitlines():
        m = re.match(r"([^/]+)/\S+ (\S+) (\S+)", line)
        if m:
            found["apt", m.group(1), m.group(3)] = m.group(2)
    apt = {(name, arch): v for (_, name, arch), v in found.items()}
    snaps = {l.split()[0]: l.split()[1]
             for l in (output("snap", "refresh", "--list") or "").splitlines()[1:]}
    flat = {l.split("\t")[0]: (l.split("\t") + [""])[1] for l in
            (output("flatpak", "remote-ls", "--updates", "--app",
                    "--columns=application,version") or "").splitlines()}
    native = (output("dpkg", "--print-architecture") or "amd64").strip()
    for item in items:
        if item.source == "apt":
            name, _, arch = item.id.partition(":")
            item.update = apt.get((name, arch or native)) or apt.get((name, "all"))
        elif item.source == "snap":
            item.update = snaps.get(item.id)
        elif item.source == "flatpak" and item.id in flat:
            item.update = flat[item.id] or "nueva"


def removal_preview(item):
    """Qué más se iría al desinstalar. Frena si tocaría algo que Ubuntu necesita."""
    if item.protected:
        raise Problem("Ubuntu necesita este componente para funcionar, así que no se puede quitar.")
    if item.source != "apt":
        return []
    out = output("apt-get", "-s", "remove", item.id)
    if out is None:
        raise Problem("No se pudo calcular qué se quitaría. ¿Hay otra instalación en curso?")
    removed = [l.split()[1] for l in out.splitlines() if l.startswith("Remv ")]
    essential = set((output("dpkg-query", "-W", "-f=${Essential} ${binary:Package}\n") or "")
                    .splitlines())
    if any(PROTECTED.match(n) or f"yes {n}" in essential for n in removed):
        raise Problem("Quitarlo arrastraría componentes que Ubuntu necesita, así que no se hace.")
    return [n for n in removed if n != item.id]


class Task:
    """Una acción sobre algo instalado; va a la misma cola que las instalaciones."""
    launch = None

    def __init__(self, action, name, done, steps, lane="apt", keys=None):
        self.action, self.name, self.done, self.steps = action, name, done, steps
        self.lane, self.keys = lane, keys

    def install(self, on_line, on_progress):
        for cmd, root in self.steps:
            run(cmd, on_line, on_progress, root=root)


def key(item):
    return (item.source, item.id)


def update_task(item):
    cmd, root = {
        "apt": ([*APT, "install", "--only-upgrade", item.id], True),
        "snap": (["snap", "refresh", item.id], True),
        "flatpak": (["flatpak", "update", "--noninteractive", f"--{item.scope}", item.id], False),
    }[item.source]
    return Task("Actualizar", item.name, "Quedó actualizado.", [(cmd, root)],
                item.source, {key(item)})


def update_all_tasks(items):
    """Una tarea por origen, para que avancen en paralelo. «upgrade» nunca quita paquetes."""
    commands = {"apt": ("Paquetes de Ubuntu", [*APT, "upgrade"], True),
                "snap": ("Programas Snap", ["snap", "refresh"], True),
                "flatpak": ("Programas Flatpak", ["flatpak", "update", "--noninteractive"], False)}
    tasks = []
    for source, (name, cmd, root) in commands.items():
        keys = {key(i) for i in items if i.update and i.source == source}
        if keys:
            tasks.append(Task("Actualizar", name, "Quedó al día.", [(cmd, root)], source, keys))
    return tasks


def refresh_task():
    return Task("Buscar", "Actualizaciones", "Ya consulté si hay versiones nuevas.",
                [([*APT, "update"], True)], "apt", {("refresh", "")})


class Remove(Task):
    def __init__(self, item, accepted):
        cmd, root = {
            "apt": ([*APT, "remove", item.id], True),
            "snap": (["snap", "remove", item.id], True),
            "flatpak": (["flatpak", "uninstall", "--noninteractive",
                         f"--{item.scope}", item.id], False),
        }[item.source]
        super().__init__("Desinstalar", item.name, "Se desinstaló.", [(cmd, root)],
                         item.source, {key(item)})
        self.item, self.accepted = item, set(accepted)

    def install(self, on_line, on_progress):
        # La cola pudo cambiar el sistema desde que se confirmó: se vuelve a comprobar.
        others = set(removal_preview(self.item)) - self.accepted
        if others:
            raise Problem("Ahora quitarlo también borraría: " + ", ".join(sorted(others)[:6])
                          + ". No lo hice; volvé a pedirlo para revisarlo.")
        super().install(on_line, on_progress)


class RemoveLocal(Task):
    def __init__(self, item):
        super().__init__("Desinstalar", item.name,
                         "Lo mandé a la papelera; desde ahí podés recuperarlo.", [],
                         "local", {key(item)})
        self.ident = item.id

    def install(self, on_line, on_progress):
        n = self.ident
        paths = [core.APPS / f"{n}.AppImage", core.APPS / n]
        hidden = [core.APPS / f".{n}{e}" for e in (".version", ".svg", ".png")]
        for p in paths:
            if p.exists():
                try:
                    Gio.File.new_for_path(str(p)).trash(None)
                except GLib.Error as e:
                    raise Problem(f"No se pudo mover a la papelera: {e.message}")
        for p in [*hidden, core.MENU / f"instalador-{n}.desktop"]:
            p.unlink(missing_ok=True)


def remove_task(item, accepted=()):
    return RemoveLocal(item) if item.source == "local" else Remove(item, accepted)
