#!/usr/bin/python3
"""Instalador universal: ventana que se abre al hacer doble clic en un paquete."""
import subprocess
import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

import core  # noqa: E402
from jobs import Queue  # noqa: E402
from installed_view import InstalledView  # noqa: E402

APP_ID = "online.matias.Instalador"
DESKTOP = APP_ID + ".desktop"
MAIN_TYPES = ("application/vnd.debian.binary-package", "application/vnd.snap",
              "application/vnd.appimage", "application/vnd.flatpak",
              "application/vnd.flatpak.ref", "application/x-rpm", "application/x-run-installer")
esc = GLib.markup_escape_text


def handles_double_click():
    """Verdadero si ya abre los .deb, o si no está instalado como para ofrecerlo."""
    if Gio.DesktopAppInfo.new(DESKTOP) is None:
        return True
    current = Gio.AppInfo.get_default_for_type(MAIN_TYPES[0], False)
    return current is not None and current.get_id() == DESKTOP


class Window(Adw.ApplicationWindow):
    def __init__(self, app, path=None):
        super().__init__(application=app, title="Instalador",
                         default_width=560, default_height=680)
        self.plan = self.job = None
        self.queue = app.queue
        self.path = path
        view = Adw.ToolbarView()
        self.page = Adw.StatusPage()
        self.stack = Adw.ViewStack()
        self.stack.add_titled_with_icon(self.page, "install", "Instalar",
                                        "system-software-install-symbolic")
        self.installed = InstalledView(self)
        self.stack.add_titled_with_icon(self.installed, "installed", "Instalados",
                                        "view-list-symbolic")
        switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        view.add_top_bar(Adw.HeaderBar(title_widget=switcher))
        view.set_content(self.stack)
        self.stack.connect("notify::visible-child-name", self.on_tab)
        self.set_content(view)

        drop = Gtk.DropTarget.new(Gio.File, 1 << 0)  # copiar
        drop.connect("drop", self.on_drop)
        self.add_controller(drop)
        self.connect("close-request", self.on_close)
        self.queue.listeners.append(self.on_job)
        self.load(path) if path else self.show_welcome()

    def on_tab(self, *_):
        if self.stack.get_visible_child_name() == "installed":
            if self.installed.stale and not self.queue.active or not self.installed.items:
                self.installed.ensure_loaded()

    # --- piezas de la pantalla -------------------------------------------
    def screen(self, icon, title, text, *widgets):
        self.page.set_icon_name(icon)
        self.page.set_title(esc(title))
        self.page.set_description(esc(text))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for w in widgets:
            box.append(w)
        self.page.set_child(Adw.Clamp(maximum_size=400, child=box))

    def button(self, label, callback, main=False):
        b = Gtk.Button(label=label, halign=Gtk.Align.CENTER)
        b.add_css_class("pill")
        if main:
            b.add_css_class("suggested-action")
        b.connect("clicked", lambda _: callback())
        return b

    def details(self):
        self.log = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        scroll = Gtk.ScrolledWindow(child=self.log, min_content_height=140)
        scroll.add_css_class("card")
        return Gtk.Expander(label="Ver detalles", child=scroll)

    # --- pantallas --------------------------------------------------------
    def show_welcome(self):
        extra = []
        if not handles_double_click():
            extra.append(self.button("Abrir paquetes con doble clic", self.use_double_click))
        self.screen("system-software-install-symbolic", "Instalá lo que quieras",
                    "Arrastrá acá un archivo o elegilo.\n.deb · .AppImage · .snap · .flatpak · "
                    ".rpm · .run · .sh · .zip · .tar.gz",
                    self.button("Elegir archivo", self.choose, main=True), *extra)

    def use_double_click(self):
        info = Gio.DesktopAppInfo.new(DESKTOP)
        try:
            for kind in MAIN_TYPES:
                info.set_as_default_for_type(kind)
        except GLib.Error:
            self.page.set_description("No se pudo cambiar. Usá clic derecho → Abrir con.")
            return
        self.show_welcome()

    def choose(self):
        def chosen(dialog, result):
            try:
                self.load(dialog.open_finish(result).get_path())
            except GLib.Error:
                pass  # cerró el selector sin elegir
        Gtk.FileDialog(title="Elegí qué instalar").open(self, None, chosen)

    def on_drop(self, _target, file, _x, _y):
        if not file.get_path():
            return False
        self.load(file.get_path())
        return True

    def load(self, path):
        self.path = path
        self.job = None  # lo que ya está en la cola sigue; se ve en Instalados
        self.stack.set_visible_child_name("install")
        self.screen("system-software-install-symbolic", "Revisando el archivo…", "",
                    Adw.Spinner(height_request=32))

        def work():
            try:
                result = core.analyze(path)
            except core.Problem as e:
                result = e
            except Exception as e:
                result = core.Problem(f"No pude leer el archivo. Puede estar dañado. ({e})")
            GLib.idle_add(self.show_plan, result)
        threading.Thread(target=work, daemon=True).start()

    def show_plan(self, plan):
        if isinstance(plan, core.Problem):
            self.screen("dialog-warning-symbolic", "No se puede instalar", str(plan),
                        self.button("Elegir otro archivo", self.choose, main=True))
            return
        self.plan = plan
        lines = [plan.kind]
        if plan.script:
            pass
        elif plan.installed is None:
            lines.append(f"Versión {plan.version}" if plan.version else "Instalación nueva")
        elif plan.installed and plan.version and plan.installed != plan.version:
            lines.append(f"Tenés la {plan.installed} → este archivo trae la {plan.version}")
        else:
            lines.append("Ya lo tenés instalado" + (f" (versión {plan.installed})" if plan.installed else ""))
        widgets = []
        if plan.warning:
            label = Gtk.Label(label=plan.warning, wrap=True, justify=Gtk.Justification.CENTER)
            label.add_css_class("warning")
            widgets.append(label)
        if plan.script:
            admin = Gtk.CheckButton(label="Ejecutar como administrador", halign=Gtk.Align.CENTER)
            admin.set_active(plan.as_admin)
            admin.connect("toggled", lambda c: setattr(plan, "as_admin", c.get_active()))
            widgets.append(admin)
        widgets.append(self.button(plan.action, self.install, main=True))
        widgets.append(self.button("Cancelar", self.close))
        self.screen("package-x-generic-symbolic", plan.name, "\n".join(lines), *widgets)

    def install(self):
        """Manda el archivo a la cola y muestra su avance; se puede seguir usando todo."""
        self.job = self.queue.add(self.plan)
        self.bar = Gtk.ProgressBar()
        details = self.details()
        self.screen("package-x-generic-symbolic", self.plan.name, "", self.bar,
                    self.button("Seguir usando Instalados", lambda:
                                self.stack.set_visible_child_name("installed")),
                    self.button("Instalar otro archivo", self.choose), details)
        self.shown = 0
        self.on_job(self.job)
        GLib.timeout_add(150, self.tick, self.job)

    def tick(self, job):
        if job is not self.job or not job.active:
            return False
        if job.state == "running" and job.fraction is None:
            self.bar.pulse()
        if len(job.log) != self.shown:
            self.shown = len(job.log)
            self.log.get_buffer().set_text("\n".join(job.log))
        return True

    def on_job(self, job):
        if job is None or job is not self.job:
            return
        plan = job.task
        if job.active:
            self.page.set_title(esc(f"{plan.name}: {job.status}"))
            self.page.set_description("Si te pide la contraseña, escribila para continuar."
                                      if job.state == "running" else
                                      "Empieza apenas termine lo anterior.")
            if job.fraction:
                self.bar.set_fraction(job.fraction)
            return
        self.job = None
        details = self.details()
        self.log.get_buffer().set_text("\n".join(job.log))
        another = self.button("Instalar otro archivo", self.choose)
        if job.state == "done":
            widgets = [self.button("Abrir", self.launch, main=True)] if plan.launch else []
            self.screen("object-select-symbolic", "¡Listo!", plan.done, *widgets, another,
                        self.button("Cerrar", self.close), details)
        else:
            title = "Cancelado" if job.state == "cancelled" else "No se pudo completar"
            self.screen("dialog-warning-symbolic", title, job.error or "Lo quitaste de la cola.",
                        self.button("Reintentar", self.install, main=True), another,
                        self.button("Cerrar", self.close), details)
        if not self.is_active():
            note = Gio.Notification.new("¡Listo!" if job.state == "done" else "No se pudo completar")
            note.set_body(plan.name)
            self.get_application().send_notification(None, note)

    def launch(self):
        try:
            subprocess.Popen(self.plan.launch, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.close()
        except OSError:
            self.page.set_description("No se pudo abrir. Buscalo en el menú de aplicaciones.")

    def on_close(self, _window):
        others = [x for x in self.get_application().get_windows() if x is not self]
        if self.queue.active and not others:
            self.minimize()  # cerrar a mitad de camino podría dejar todo a medias
            return True
        for listener in (self.on_job, self.installed.on_job):
            if listener in self.queue.listeners:
                self.queue.listeners.remove(listener)
        return False


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.queue = Queue()

    def do_activate(self):
        Window(self).present()

    def do_open(self, files, _n, _hint):
        for f in files:
            Window(self, f.get_path()).present()


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))
