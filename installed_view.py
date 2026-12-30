"""Pestaña «Instalados»: buscador, actualizar y desinstalar."""
import subprocess
import threading

from gi.repository import Adw, Gio, GLib, Gtk, Pango

import core
import installed

FILTERS = ("Aplicaciones", "Con actualizaciones", "Todos los paquetes")
PAGE = 60


class InstalledView(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                         margin_start=12, margin_end=12, margin_bottom=12)
        self.window = window
        self.items, self.limit = [], PAGE
        self.loading = self.checking = False
        self.stale = True
        self.generation = 0
        self.queue = window.get_application().queue
        self.rows, self.chosen = {}, {}

        self.search = Gtk.SearchEntry(placeholder_text="Buscar un programa o paquete")
        self.search.connect("search-changed", lambda _: self.reset())
        self.filter = Gtk.DropDown.new_from_strings(FILTERS)
        self.filter.set_hexpand(True)
        self.filter.connect("notify::selected", lambda *_: self.reset())
        check = Gtk.Button(icon_name="view-refresh-symbolic",
                           tooltip_text="Buscar actualizaciones (pide contraseña)")
        check.connect("clicked", lambda _: self.queue.add(installed.refresh_task()))
        bar = Gtk.Box(spacing=8)
        bar.append(self.filter)
        bar.append(check)
        self.select = Gtk.ToggleButton(icon_name="object-select-symbolic",
                                       tooltip_text="Elegir varios")
        self.select.connect("toggled", self.on_select_mode)
        bar.append(self.select)

        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.add_css_class("dim-label")
        self.all_button = Gtk.Button(label="Actualizar todo", halign=Gtk.Align.CENTER)
        self.all_button.add_css_class("pill")
        self.all_button.add_css_class("suggested-action")
        self.all_button.connect("clicked", lambda _: [
            self.queue.add(t) for t in installed.update_all_tasks(self.items)])

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START)
        self.list.add_css_class("boxed-list")
        self.more = Gtk.Button(label="Mostrar más", halign=Gtk.Align.CENTER)
        self.more.connect("clicked", lambda _: self.show_more())
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                        margin_start=2, margin_end=2, margin_top=2, margin_bottom=2)
        inner.append(self.list)
        inner.append(self.more)
        scroll = Gtk.ScrolledWindow(child=inner, vexpand=True,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.update_selected = Gtk.Button(hexpand=True)
        self.update_selected.add_css_class("suggested-action")
        self.update_selected.connect("clicked", lambda _: self.update_chosen())
        self.remove_selected = Gtk.Button(hexpand=True)
        self.remove_selected.add_css_class("destructive-action")
        self.remove_selected.connect("clicked", lambda _: self.ask_remove(list(self.chosen.values())))
        self.selection_bar = Gtk.Box(spacing=8, visible=False)
        self.selection_bar.append(self.update_selected)
        self.selection_bar.append(self.remove_selected)

        self.activity_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.activity_list.add_css_class("boxed-list")
        activity_scroll = Gtk.ScrolledWindow(child=self.activity_list, max_content_height=200,
                                             propagate_natural_height=True,
                                             hscrollbar_policy=Gtk.PolicyType.NEVER)
        clear = Gtk.Button(label="Limpiar terminadas", halign=Gtk.Align.END)
        clear.add_css_class("flat")
        clear.connect("clicked", lambda _: self.queue.clear_finished())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.append(activity_scroll)
        box.append(clear)
        self.activity = Gtk.Expander(child=box, visible=False)

        for w in (self.search, bar, self.activity, self.status, self.all_button, scroll,
                  self.selection_bar):
            self.append(w)
        self.queue.listeners.append(self.on_job)
        self.render_activity()

    # --- cola -------------------------------------------------------------
    def on_job(self, job):
        for key, (item, box) in self.rows.items():
            if job is None or key in job.keys:
                self.fill(item, box)
        self.render_activity()
        if job is not None and job.state == "done":
            self.stale = True
        # La lista se vuelve a leer cuando termina todo, sin mover nada mientras tanto.
        if self.stale and not self.queue.active and self.get_mapped() and not self.loading:
            self.reload(quiet=True)

    def render_activity(self):
        jobs = self.queue.jobs
        self.activity.set_visible(bool(jobs))
        running = sum(j.state == "running" for j in jobs)
        waiting = sum(j.state == "queued" for j in jobs)
        failed = sum(j.state == "error" for j in jobs)
        parts = [f"{running} en curso"] if running else []
        parts += [f"{waiting} en cola"] if waiting else []
        parts += [f"{failed} con error"] if failed else []
        self.activity.set_label("Actividad: " + (", ".join(parts) or "todo terminado"))
        self.activity_list.remove_all()
        for job in reversed(jobs):
            row = Adw.ActionRow(title=GLib.markup_escape_text(job.name), title_lines=1,
                                subtitle=GLib.markup_escape_text(job.error or job.status),
                                subtitle_lines=3)
            self.job_controls(job, row.add_suffix)
            self.activity_list.append(row)

    def job_controls(self, job, add):
        if job.state == "running":
            add(Adw.Spinner(width_request=20, height_request=20, valign=Gtk.Align.CENTER))
        elif job.state == "queued":
            add(self.small("window-close-symbolic", "Quitar de la cola",
                           lambda: self.queue.cancel(job)))
        elif job.state in ("error", "cancelled"):
            add(self.small("view-refresh-symbolic", "Reintentar",
                           lambda: self.queue.add(job.task)))
        else:
            add(Gtk.Image(icon_name="object-select-symbolic"))
        if job.log and job.state != "queued":
            add(self.small("dialog-information-symbolic", "Ver detalles",
                           lambda: self.show_log(job)))

    def small(self, icon, tip, callback):
        b = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER, has_frame=False)
        b.connect("clicked", lambda _: callback())
        return b

    def show_log(self, job):
        text = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                            left_margin=12, right_margin=12)
        text.get_buffer().set_text("\n".join(job.log))
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=text))
        view.add_top_bar(Adw.HeaderBar())
        Adw.Dialog(title=job.name, child=view, content_width=500,
                   content_height=400).present(self.window)

    # --- selección múltiple -----------------------------------------------
    def on_select_mode(self, button):
        self.chosen.clear()
        self.render()

    def on_check(self, check, item):
        if check.get_active():
            self.chosen[installed.key(item)] = item
        else:
            self.chosen.pop(installed.key(item), None)
        self.render_selection()

    def render_selection(self):
        self.selection_bar.set_visible(self.select.get_active())
        updatable = sum(1 for i in self.chosen.values() if i.update)
        self.update_selected.set_label(f"Actualizar ({updatable})")
        self.update_selected.set_sensitive(updatable > 0)
        self.remove_selected.set_label(f"Desinstalar ({len(self.chosen)})")
        self.remove_selected.set_sensitive(bool(self.chosen))

    def update_chosen(self):
        for item in list(self.chosen.values()):
            if item.update:
                self.queue.add(installed.update_task(item))
        self.select.set_active(False)

    def ensure_loaded(self):
        if self.stale and not self.loading:
            self.reload()

    def reload(self, quiet=False):
        self.loading, self.checking, self.stale = not quiet or not self.items, True, False
        self.generation += 1
        number = self.generation
        if not quiet:
            self.render()

        def work():
            try:
                items = installed.listing()
                if not quiet:
                    GLib.idle_add(self.loaded, number, items, True)
                installed.add_updates(items)
                GLib.idle_add(self.loaded, number, items, False)
            except Exception as e:
                GLib.idle_add(self.failed, number, str(e))
        threading.Thread(target=work, daemon=True).start()

    def loaded(self, number, items, checking):
        if number == self.generation:
            self.items, self.loading, self.checking = items, False, checking
            self.render()

    def failed(self, number, detail):
        if number == self.generation:
            self.loading = self.checking = False
            self.stale = True
            self.status.set_label(f"No pude leer la lista. Volvé a entrar en la pestaña. ({detail})")

    def reset(self):
        self.limit = PAGE
        self.render()

    def show_more(self):
        self.limit += PAGE
        self.render()

    def visible_items(self):
        words = installed.plain(self.search.get_text()).split()
        mode = self.filter.get_selected()
        return [i for i in self.items if i.matches(words)
                and (mode == 2 or (mode == 0 and i.is_app) or (mode == 1 and i.update))]

    def render(self):
        self.list.remove_all()
        self.rows = {}
        found = [] if self.loading else self.visible_items()
        updates = sum(1 for i in self.items if i.update)
        for item in found[:self.limit]:
            self.list.append(self.row(item))
        self.list.set_visible(bool(found))
        self.more.set_visible(len(found) > self.limit)
        self.all_button.set_visible(self.filter.get_selected() == 1 and updates > 0
                                    and not self.checking)
        self.all_button.set_label(f"Actualizar todo ({updates})")
        if self.loading:
            text = "Leyendo lo que tenés instalado…"
        elif self.checking:
            text = f"{len(found)} resultados · buscando actualizaciones…"
        elif not found and self.search.get_text():
            text = "No encontré nada con ese nombre. Probá en «Todos los paquetes»."
        elif not found and self.filter.get_selected() == 1:
            text = "Todo está al día. Tocá ↻ para volver a consultar."
        else:
            text = f"{len(found)} resultados · {updates} con actualización"
        self.status.set_label(text)
        self.render_selection()

    def row(self, item):
        parts = [installed.SOURCES[item.source], item.version]
        if item.update:
            parts.append("hay actualización" if item.update in (item.version, "nueva") else f"nueva: {item.update}")
        row = Adw.ActionRow(title=GLib.markup_escape_text(item.name),
                            subtitle=GLib.markup_escape_text(" · ".join(p for p in parts if p)),
                            title_lines=1, subtitle_lines=1, tooltip_text=item.summary or item.id)
        icon = Gtk.Image(pixel_size=32)
        if item.icon:
            icon.set_from_gicon(item.icon)
        else:
            icon.set_from_icon_name("package-x-generic-symbolic")
        row.add_prefix(icon)
        if self.select.get_active():
            check = Gtk.CheckButton(valign=Gtk.Align.CENTER, sensitive=not item.protected,
                                    active=installed.key(item) in self.chosen)
            check.connect("toggled", self.on_check, item)
            row.add_suffix(check)
            if not item.protected:
                row.set_activatable_widget(check)
        box = Gtk.Box(spacing=4)
        row.add_suffix(box)
        self.rows[installed.key(item)] = (item, box)
        self.fill(item, box)
        return row

    def fill(self, item, box):
        """Controles de una fila según lo que esté pasando con ese programa."""
        while box.get_first_child():
            box.remove(box.get_first_child())
        job = self.queue.find(installed.key(item))
        if job and job.state != "cancelled":
            label = Gtk.Label(label=job.status)
            label.add_css_class("dim-label")
            box.append(label)
            self.job_controls(job, box.append)
            if job.active:
                return
        if self.select.get_active():
            return
        if item.update and not (job and job.state in ("done", "error")):
            button = Gtk.Button(label="Actualizar", valign=Gtk.Align.CENTER)
            button.add_css_class("suggested-action")
            button.connect("clicked", lambda _: self.queue.add(installed.update_task(item)))
            box.append(button)

        popover = Gtk.Popover()
        menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        def entry(label, callback):
            b = Gtk.Button(child=Gtk.Label(label=label, xalign=0))
            b.add_css_class("flat")
            b.connect("clicked", lambda _: (popover.popdown(), callback()))
            menu.append(b)
        if item.desktop:
            entry("Abrir", lambda: self.open(item))
        if item.source == "local":
            entry("Actualizar desde un archivo…", self.window.choose)
        if not item.protected:
            entry("Desinstalar…", lambda: self.ask_remove([item]))
        popover.set_child(menu)
        if menu.get_first_child():
            box.append(Gtk.MenuButton(icon_name="view-more-symbolic", popover=popover,
                                      valign=Gtk.Align.CENTER, has_frame=False,
                                      tooltip_text="Más opciones"))

    def open(self, item):
        subprocess.Popen(["gio", "launch", item.desktop], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def ask_remove(self, items):
        self.status.set_label("Revisando qué se quitaría…")

        def work():
            allowed, blocked = [], []
            for item in items:
                try:
                    allowed.append((item, installed.removal_preview(item)))
                except core.Problem as e:
                    blocked.append((item, str(e)))
            GLib.idle_add(confirm, allowed, blocked)

        def confirm(allowed, blocked):
            self.render()
            if not allowed:
                dialog = Adw.AlertDialog(heading="No se puede desinstalar", body=blocked[0][1])
                dialog.add_response("cancel", "Entendido")
                dialog.present(self.window)
                return
            names = [i.name for i, _ in allowed]
            extra = sorted({n for _, others in allowed for n in others} - {i.id for i, _ in allowed})
            body = "Se va a quitar de este equipo." if len(names) == 1 else ", ".join(names[:10])
            body += "…" if len(names) > 10 else ""
            if extra:
                body += f"\n\nTambién se quitarán {len(extra)}: " + ", ".join(extra[:8])
                body += "…" if len(extra) > 8 else ""
            if blocked:
                body += "\n\nNo se tocan (Ubuntu los necesita): " + ", ".join(
                    i.name for i, _ in blocked)
            title = names[0] if len(names) == 1 else f"{len(names)} programas"
            dialog = Adw.AlertDialog(heading=f"¿Desinstalar {title}?", body=body)
            dialog.add_response("cancel", "Cancelar")
            dialog.add_response("remove", "Desinstalar")
            dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.connect("response", lambda _d, r: r == "remove" and accept(allowed, extra))
            dialog.present(self.window)

        def accept(allowed, extra):
            accepted = set(extra) | {i.id for i, _ in allowed}
            for item, _ in allowed:
                self.queue.add(installed.remove_task(item, accepted))
            self.select.set_active(False)

        threading.Thread(target=work, daemon=True).start()
