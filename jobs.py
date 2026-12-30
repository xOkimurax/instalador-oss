"""Cola de operaciones. Cada origen avanza por su cuenta; dentro de uno, en orden."""
import threading

from gi.repository import GLib

import core
from root import session

IDLE_SECONDS = 300
VERBS = {"Instalar": "Instalando", "Ejecutar": "Ejecutando", "Desinstalar": "Desinstalando",
         "Buscar": "Buscando"}


class Job:
    def __init__(self, task):
        self.task, self.name, self.action = task, task.name, task.action
        self.lane = getattr(task, "lane", "apt")
        self.keys = getattr(task, "keys", None) or {("file", str(getattr(task, "path", id(task))))}
        self.state = "queued"       # queued, running, done, error, cancelled
        self.fraction = None
        self.log = []
        self.error = ""

    @property
    def active(self):
        return self.state in ("queued", "running")

    @property
    def status(self):
        if self.state == "running":
            verb = VERBS.get(self.action, "Actualizando")
            return f"{verb}… {self.fraction:.0%}" if self.fraction else f"{verb}…"
        return {"queued": "En cola", "done": "Listo", "cancelled": "Cancelado",
                "error": "Falló"}[self.state]


class Queue:
    def __init__(self):
        self.jobs = []
        self.listeners = []
        self.idle_timer = 0

    @property
    def active(self):
        return [j for j in self.jobs if j.active]

    def find(self, key):
        """La operación más reciente sobre ese programa."""
        return next((j for j in reversed(self.jobs) if key in j.keys), None)

    def add(self, task):
        job = Job(task)
        for old in self.jobs:
            if old.active and old.keys & job.keys:
                return old          # ya hay algo pendiente para ese programa
        self.jobs = [j for j in self.jobs if j.active or not j.keys <= job.keys]
        self.jobs.append(job)
        if self.idle_timer:
            GLib.source_remove(self.idle_timer)
            self.idle_timer = 0
        self._next()
        self._notify(job)
        return job

    def cancel(self, job):
        if job.state == "queued":   # lo que ya empezó no se corta, para no dejarlo a medias
            job.state = "cancelled"
            self._notify(job)

    def clear_finished(self):
        self.jobs = self.active
        self._notify(None)

    def _next(self):
        busy = {j.lane for j in self.jobs if j.state == "running"}
        for job in self.jobs:
            if job.state == "queued" and job.lane not in busy:
                busy.add(job.lane)
                job.state = "running"
                threading.Thread(target=self._work, args=(job,), daemon=True).start()
                self._notify(job)

    def _work(self, job):
        def line(text):
            job.log = (job.log + [text])[-500:]

        def progress(value):
            job.fraction = value
            GLib.idle_add(self._notify, job)

        error = None
        try:
            job.task.install(line, progress)
        except core.Problem as e:
            error = e
        except Exception as e:
            line(repr(e))
            error = core.Problem("Algo salió mal. Mirá los detalles para saber qué pasó.")
        GLib.idle_add(self._finished, job, error)

    def _finished(self, job, error):
        if error is None:
            job.state = "done"
        else:
            job.state = "cancelled" if isinstance(error, core.Cancelled) else "error"
            job.error = str(error)
        if isinstance(error, core.Cancelled):
            # Si no dio la contraseña, no volver a pedirla por cada cosa en cola.
            for other in self.jobs:
                if other.state == "queued":
                    other.state, other.error = "cancelled", str(error)
                    self._notify(other)
        self._next()
        self._notify(job)
        if not self.active:
            self.idle_timer = GLib.timeout_add_seconds(IDLE_SECONDS, self._expire)

    def _expire(self):
        session.close()
        self.idle_timer = 0
        return False

    def _notify(self, job):
        for listener in list(self.listeners):
            listener(job)
        return False
