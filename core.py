"""Lógica del instalador: reconocer el archivo, ver si ya está instalado e instalarlo."""
import configparser
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

from root import session

HOME = Path.home()
APPS = HOME / "Applications"
DATA = Path(os.environ.get("XDG_DATA_HOME", HOME / ".local/share"))
MENU = DATA / "applications"
TAR_EXT = (".tar.gz", ".tgz", ".tar.xz", ".txz", ".tar.bz2", ".tbz2", ".tar")
EXTENSIONS = (".deb", ".snap", ".appimage", ".flatpak", ".flatpakref", ".rpm",
              ".run", ".sh", ".zip") + TAR_EXT
APT = ["env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "-y",
       "-o", "DPkg::Lock::Timeout=180", "-o", "APT::Status-Fd=1"]


class Problem(Exception):
    """Error con un mensaje pensado para la persona."""


class Cancelled(Problem):
    pass


def output(*cmd):
    """Salida de una consulta, o None si falla."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                           env={**os.environ, "LC_ALL": "C.UTF-8"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def run(cmd, on_line, on_progress, root=False, cwd=None):
    tail = []

    def handle(line):
        nonlocal tail
        line = line.rstrip()
        m = re.match(r"(dlstatus|pmstatus):[^:]*:([\d.]+):", line)
        if m:
            # La descarga ocupa el primer 40 % de la barra y la instalación el resto.
            pct = float(m.group(2)) / 100
            on_progress(pct * 0.4 if m.group(1) == "dlstatus" else 0.4 + pct * 0.6)
            return
        tail = (tail + [line])[-40:]
        on_line(line)

    if root:
        code = session.run(list(cmd), cwd, handle)
    else:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, text=True, errors="replace", cwd=cwd)
        for line in proc.stdout:
            handle(line)
        code = proc.wait()
    if code == 0:
        return
    text = "\n".join(tail).lower()
    if root and code in (126, 127) and ("dismissed" in text or "not authorized" in text):
        raise Cancelled("No se confirmó la contraseña, así que no se cambió nada.")
    for needle, message in (
        ("could not get lock", "Ubuntu está instalando otra cosa. Esperá un momento y reintentá."),
        ("no space left", "No queda espacio en el disco. Liberá un poco y reintentá."),
        ("unmet dependencies", "Faltan componentes que este programa necesita y no se pudieron conseguir."),
        ("unable to correct problems", "Faltan componentes que este programa necesita y no se pudieron conseguir."),
        ("temporary failure resolving", "No hay conexión a internet. Revisala y reintentá."),
        ("could not resolve", "No hay conexión a internet. Revisala y reintentá."),
        ("does not match system", "Este archivo es para otro tipo de procesador."),
        ("running apps", "El programa está abierto. Cerralo y reintentá."),
    ):
        if needle in text:
            raise Problem(message)
    raise Problem("No se pudo completar. Abrí «Ver detalles» para saber qué pasó.")


def slug(filename):
    """Nombre del programa sin versión ni arquitectura, para reconocer actualizaciones."""
    stem = filename
    for ext in sorted(EXTENSIONS, key=len, reverse=True):
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
            break
    version = ""
    m = re.search(r"[-_ .]v?(\d+(?:\.\d+)+[\w.+~]*?)(?=[-_ ]|$)", stem)
    if m:
        version = re.sub(r"[._](x86|amd64|arm64|aarch64|linux).*$", "", m.group(1), flags=re.I)
        stem = stem[: m.start()]
    stem = re.sub(r"[-_ .](x86[-_]64|amd64|x64|arm64|aarch64|linux|gnu|setup|installer|portable)(?=[-_ .]|$)",
                  "", stem, flags=re.I)
    name = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")
    return name or "programa", version


def newer(a, b):
    """True si la versión a es posterior a b."""
    return subprocess.run(["dpkg", "--compare-versions", a, "gt", b],
                          capture_output=True).returncode == 0


def desktop_quote(path):
    return '"' + re.sub(r'(["`$\\])', r"\\\1", str(path)).replace("%", "%%") + '"'


def write_launcher(name, title, command, icon):
    MENU.mkdir(parents=True, exist_ok=True)
    entry = MENU / f"instalador-{name}.desktop"
    entry.write_text("[Desktop Entry]\nType=Application\n"
                     f"Name={title}\nExec={desktop_quote(command)}\n"
                     f"Icon={icon or 'application-x-executable'}\n"
                     "Terminal=false\nCategories=Utility;\n")
    return entry


class Plan:
    """Lo que se va a hacer con un archivo. Cada formato completa estos datos."""
    kind = "Programa"
    version = ""
    installed = None      # versión instalada; "" si está pero no se sabe cuál
    warning = ""
    script = False        # los scripts permiten elegir si usan permisos de administrador
    as_admin = False

    def __init__(self, path):
        self.path = Path(path).resolve()
        self.name, self.version = slug(self.path.name)
        self.launch = None   # comando para abrirlo al terminar
        self.done = "Ya está en tu menú de aplicaciones."
        self.load()

    def load(self):
        pass

    @property
    def action(self):
        if self.script:
            return "Ejecutar"
        if self.installed is None:
            return "Instalar"
        if not self.installed or not self.version:
            return "Actualizar"
        if self.installed == self.version:
            return "Reinstalar"
        return "Actualizar" if newer(self.version, self.installed) else "Volver a esta versión"


class Deb(Plan):
    kind = "Paquete de Ubuntu (.deb)"

    def load(self):
        info = output("dpkg-deb", "-f", str(self.path), "Package", "Version")
        if not info:
            raise Problem("El archivo .deb está dañado o incompleto. Probá descargarlo de nuevo.")
        fields = dict(l.split(": ", 1) for l in info.splitlines() if ": " in l)
        self.name, self.version = fields["Package"], fields["Version"]
        state = output("dpkg-query", "-W", "-f=${db:Status-Status} ${Version}", self.name)
        if state and state.startswith("installed "):
            self.installed = state.split(" ", 1)[1].strip()

    def install(self, on_line, on_progress):
        extra = {"Reinstalar": ["--reinstall"],
                 "Volver a esta versión": ["--allow-downgrades"]}.get(self.action, [])
        run([*APT, "install", *extra, str(self.path)], on_line, on_progress, root=True)
        files = output("dpkg", "-L", self.name) or ""
        for f in files.splitlines():
            if f.startswith("/usr/share/applications/") and f.endswith(".desktop"):
                self.launch = ["gio", "launch", f]
                break
        else:
            self.done = "Quedó instalado. No agrega un icono al menú."


class Rpm(Plan):
    kind = "Paquete de Fedora / Red Hat (.rpm)"
    warning = ("Este formato no es de Ubuntu. Se va a convertir, y puede que el programa "
               "no funcione bien. Si existe una versión .deb, es mejor usar esa.")

    def install(self, on_line, on_progress):
        # La ruta viaja como argumento, nunca dentro del texto del script.
        script = ('set -e; export DEBIAN_FRONTEND=noninteractive; '
                  'command -v alien >/dev/null || apt-get install -y alien; '
                  'd=$(mktemp -d); trap \'rm -rf "$d"\' EXIT; cd "$d"; '
                  'alien --to-deb --scripts "$1"; chmod 755 "$d"; apt-get install -y ./*.deb')
        run(["sh", "-c", script, "sh", str(self.path)], on_line, on_progress, root=True)
        self.done = "Quedó instalado. Buscalo en tu menú de aplicaciones."


class Snap(Plan):
    kind = "Paquete Snap"
    lane = "snap"
    warning = ("Un snap instalado desde un archivo no está verificado por la tienda "
               "y no se actualiza solo. Instalalo solo si confiás en su origen.")
    classic = False

    def load(self):
        meta = output("unsquashfs", "-cat", str(self.path), "meta/snap.yaml")
        if not meta:
            raise Problem("El archivo .snap está dañado o incompleto.")
        get = lambda k: (re.search(rf"^{k}:\s*['\"]?([^'\"\n]+)", meta, re.M) or [None, ""])[1].strip()
        self.name, self.version = get("name") or self.name, get("version")
        self.classic = get("confinement") == "classic"
        if self.classic:
            self.warning += " Además tendrá acceso completo a tu equipo."
        listed = output("snap", "list", self.name)
        if listed:
            self.installed = listed.splitlines()[1].split()[1]

    def install(self, on_line, on_progress):
        classic = ["--classic"] if self.classic else []
        run(["snap", "install", "--dangerous", *classic, str(self.path)],
            on_line, on_progress, root=True)
        desktops = sorted(Path("/var/lib/snapd/desktop/applications").glob(f"{self.name}_*.desktop"))
        if desktops:
            self.launch = ["gio", "launch", str(desktops[0])]


class Flatpak(Plan):
    kind = "Paquete Flatpak"
    lane = "flatpak"
    app_id = None

    def load(self):
        if self.path.suffix.lower() == ".flatpakref":
            ref = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                ref.read(self.path)
                self.app_id = ref["Flatpak Ref"]["Name"]
            except (configparser.Error, KeyError, UnicodeError):
                raise Problem("El archivo .flatpakref está dañado.")
        else:
            try:
                import gi
                gi.require_version("Flatpak", "1.0")
                from gi.repository import Flatpak as Lib, Gio
                self.app_id = Lib.BundleRef.new(Gio.File.new_for_path(str(self.path))).get_name()
            except Exception:
                pass  # sin la biblioteca no se puede saber el id; flatpak igual actualiza
        self.version = ""
        if self.app_id:
            self.name = self.app_id.split(".")[-1]
            if output("flatpak", "info", self.app_id) is not None:
                self.installed = ""

    def install(self, on_line, on_progress):
        if not shutil.which("flatpak"):
            run([*APT, "install", "flatpak"], on_line, on_progress, root=True)
        run(["flatpak", "remote-add", "--user", "--if-not-exists", "flathub",
             "https://dl.flathub.org/repo/flathub.flatpakrepo"], on_line, on_progress)
        run(["flatpak", "install", "--user", "--noninteractive", "--or-update", str(self.path)],
            on_line, on_progress)
        if self.app_id:
            self.launch = ["flatpak", "run", self.app_id]


class AppImage(Plan):
    kind = "Programa portable (AppImage)"
    lane = "local"

    def load(self):
        self.target = APPS / f"{self.name}.AppImage"
        self.record = APPS / f".{self.name}.version"
        if self.target.exists():
            self.installed = self.record.read_text().strip() if self.record.exists() else ""

    def install(self, on_line, on_progress):
        APPS.mkdir(exist_ok=True)
        new = APPS / f".{self.name}.nuevo"
        try:
            shutil.copyfile(self.path, new)
            new.chmod(0o755)
            title, icon = self.name.replace("-", " ").title(), None
            with tempfile.TemporaryDirectory() as tmp:
                on_line("Leyendo nombre e icono…")
                try:
                    subprocess.run([str(new), "--appimage-extract"], cwd=tmp,
                                   capture_output=True, timeout=300)
                    title, icon = self.metadata(Path(tmp) / "squashfs-root", title)
                except (OSError, subprocess.TimeoutExpired):
                    on_line("No se pudo leer el icono; se usa uno genérico.")
            os.replace(new, self.target)   # la versión anterior se reemplaza recién acá
        except OSError as e:
            new.unlink(missing_ok=True)
            raise Problem(f"No se pudo copiar el programa: {e.strerror}.")
        self.record.write_text(self.version)
        write_launcher(self.name, title, self.target, icon)
        self.launch = [str(self.target)]

    def metadata(self, root, title):
        root = root.resolve()
        inside = lambda p: p.is_file() and p.resolve().is_relative_to(root)
        icon_name = None
        for d in root.glob("*.desktop"):
            if inside(d):
                text = d.read_text(errors="replace")
                m = re.search(r"^Name=(.+)$", text, re.M)
                title = m.group(1).strip() if m else title
                m = re.search(r"^Icon=(.+)$", text, re.M)
                icon_name = m.group(1).strip() if m else None
                break
        candidates = [root / f"{icon_name}{e}" for e in (".svg", ".png")] if icon_name else []
        for c in [*candidates, root / ".DirIcon"]:
            if inside(c):
                suffix = c.resolve().suffix or ".png"
                dest = APPS / f".{self.name}{suffix}"
                shutil.copyfile(c, dest)
                return title, dest
        return title, None


class Archive(Plan):
    kind = "Programa comprimido"
    lane = "local"

    def load(self):
        self.target = APPS / self.name
        self.record = self.target / ".instalador-version"
        if self.target.exists():
            self.installed = self.record.read_text().strip() if self.record.exists() else ""

    def extract(self, dest):
        if self.path.name.lower().endswith(".zip"):
            with zipfile.ZipFile(self.path) as z:
                for info in z.infolist():
                    out = z.extract(info, dest)   # zipfile ya descarta rutas fuera de dest
                    mode = info.external_attr >> 16
                    if mode & 0o111 and not info.is_dir():
                        os.chmod(out, 0o755)
        else:
            with tarfile.open(self.path) as t:
                t.extractall(dest, filter="data")

    def install(self, on_line, on_progress):
        # Una carpeta que no creó este instalador no se toca.
        if self.target.exists() and not self.record.exists():
            raise Problem(f"Ya existe la carpeta {self.target} y no la creó este instalador. "
                          "Cambiale el nombre y reintentá.")
        APPS.mkdir(exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(dir=APPS) as tmp:
                on_line("Descomprimiendo…")
                new = Path(tmp) / "nuevo"
                self.extract(new)
                items = list(new.iterdir())
                content = items[0] if len(items) == 1 and items[0].is_dir() else new
                (content / ".instalador-version").write_text(self.version)
                if self.target.exists():
                    os.replace(self.target, Path(tmp) / "anterior")
                os.replace(content, self.target)
        except (tarfile.TarError, zipfile.BadZipFile):
            raise Problem("El archivo comprimido está dañado o tiene contenido inseguro.")
        except (OSError, RuntimeError) as e:
            raise Problem(f"No se pudo descomprimir: {e}")
        program = self.find_program()
        if program:
            icons = sorted(self.target.rglob("*.svg")) + sorted(self.target.rglob("*.png"))
            icon = next((i for i in icons if self.name in i.name.lower() or "icon" in i.name.lower()), None)
            write_launcher(self.name, self.name.replace("-", " ").title(), program, icon)
            self.launch = [str(program)]
        else:
            self.launch = ["xdg-open", str(self.target)]
            self.done = ("Se descomprimió, pero no encontré qué programa abrir. "
                         "Puede ser código fuente: revisá las instrucciones de la carpeta.")

    def find_program(self):
        found = []
        for p in self.target.rglob("*"):
            depth = len(p.relative_to(self.target).parts)
            if depth <= 3 and p.is_file() and not p.is_symlink() and os.access(p, os.X_OK):
                with p.open("rb") as f:
                    head = f.read(4)
                if (head == b"\x7fELF" or head[:2] == b"#!") and ".so" not in p.name:
                    plain = re.sub(r"[^a-z0-9]", "", p.stem.lower())
                    match = plain == self.name.replace("-", "")
                    found.append((not match, depth, len(p.name), str(p), p))
        if not found:
            return None
        best = min(found)
        # Sin coincidencia de nombre y con varios candidatos, mejor no adivinar.
        return best[-1] if not best[0] or len(found) == 1 else None


class GnomeExtension(Plan):
    kind = "Extensión del escritorio (GNOME)"

    def load(self):
        with zipfile.ZipFile(self.path) as z:
            meta = json.loads(z.read("metadata.json"))
        self.uuid = meta["uuid"]
        self.name = meta.get("name", self.uuid)
        self.version = str(meta.get("version", ""))
        current = DATA / "gnome-shell/extensions" / Path(self.uuid).name / "metadata.json"
        if current.exists():
            self.installed = str(json.loads(current.read_text()).get("version", ""))

    def install(self, on_line, on_progress):
        run(["gnome-extensions", "install", "--force", str(self.path)], on_line, on_progress)
        self.done = ("Cerrá sesión y volvé a entrar; después activala desde la app "
                     "«Extensiones».")


class Script(Plan):
    kind = "Script instalador"
    script = True
    warning = ("Un script puede hacer cualquier cosa en tu equipo. "
               "Ejecutalo solo si sabés de dónde salió.")

    def install(self, on_line, on_progress):
        with self.path.open("rb") as f:
            head = f.read(4)
        if head == b"\x7fELF":
            if not os.access(self.path, os.X_OK):
                self.path.chmod(self.path.stat().st_mode | 0o100)
            cmd = [str(self.path)]
        else:
            cmd = ["bash", str(self.path)]
        run(cmd, on_line, on_progress, root=self.as_admin, cwd=self.path.parent)
        self.done = "El script terminó sin errores."


def analyze(path):
    p = Path(path)
    if not p.is_file():
        raise Problem("No encuentro ese archivo. ¿Se movió o se borró?")
    name = p.name.lower()
    for ext, cls in ((".deb", Deb), (".rpm", Rpm), (".snap", Snap), (".appimage", AppImage),
                     (".flatpak", Flatpak), (".flatpakref", Flatpak), (".sh", Script),
                     (".run", Script)):
        if name.endswith(ext):
            return cls(p)
    if name.endswith(".zip"):
        try:
            with zipfile.ZipFile(p) as z:
                is_extension = "metadata.json" in z.namelist() and "extension.js" in z.namelist()
            return GnomeExtension(p) if is_extension else Archive(p)
        except (zipfile.BadZipFile, KeyError, ValueError):
            raise Problem("El archivo .zip está dañado.")
    if name.endswith(TAR_EXT):
        return Archive(p)
    if name.endswith((".exe", ".msi")):
        raise Problem("Es un programa de Windows y no se puede instalar en Ubuntu. "
                      "Buscá la versión para Linux.")
    raise Problem("No sé instalar este tipo de archivo.")
