"""Una sola sesión con permisos de administrador para todas las operaciones en cola.

Se pide la contraseña una vez; el ayudante solo escucha a este programa (por su
entrada estándar) y termina cuando el programa se cierra o queda sin uso.
"""
import itertools
import json
import queue
import subprocess
import sys
import threading
import time

HELPER = r'''
import json, subprocess, sys, threading
lock = threading.Lock()
def send(**m):
    with lock:
        try:
            print(json.dumps(m), flush=True)
        except OSError:
            pass
def work(r):
    code = 1
    try:
        p = subprocess.Popen(r["cmd"], cwd=r["cwd"], stdin=subprocess.DEVNULL, text=True,
                             errors="replace", stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for line in p.stdout:
            send(id=r["id"], line=line)
        code = p.wait()
    except Exception as e:
        send(id=r["id"], line=str(e))
    send(id=r["id"], code=code)
send(ready=True)
for raw in sys.stdin:
    threading.Thread(target=work, args=(json.loads(raw),)).start()
'''


class Session:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.denied = (0, None)
        self.waiting = {}
        self.ids = itertools.count(1)

    def _start(self):
        """Devuelve None si quedó lista, o (código, mensaje) si no hubo permiso."""
        if self.proc and self.proc.poll() is None:
            return None
        proc = subprocess.Popen(["pkexec", sys.executable, "-I", "-u", "-c", HELPER], text=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)
        if not proc.stdout.readline():
            error = proc.stderr.read()
            return proc.wait(), error
        self.proc = proc
        threading.Thread(target=self._read, args=(proc,), daemon=True).start()
        return None

    def _read(self, proc):
        for raw in proc.stdout:
            message = json.loads(raw)
            target = self.waiting.get(message.get("id"))
            if target:
                target.put(message)
        for target in list(self.waiting.values()):
            target.put({"code": 1})

    def run(self, cmd, cwd, on_line):
        """Ejecuta cmd como administrador y devuelve su código de salida."""
        asked = time.monotonic()
        with self.lock:
            # Quien ya esperaba cuando se rechazó la contraseña no vuelve a pedirla.
            failed = self.denied[1] if asked < self.denied[0] else self._start()
            if failed:
                self.denied = (time.monotonic(), failed)
                on_line(failed[1])
                return failed[0]
            number, answers = next(self.ids), queue.Queue()
            self.waiting[number] = answers
            self.proc.stdin.write(json.dumps({"id": number, "cmd": cmd,
                                              "cwd": str(cwd) if cwd else None}) + "\n")
            self.proc.stdin.flush()
        while True:
            message = answers.get()
            if "code" in message:
                del self.waiting[number]
                return message["code"]
            on_line(message["line"])

    def close(self):
        with self.lock:
            if self.proc and not self.waiting:
                self.proc.stdin.close()
                self.proc = None


session = Session()
