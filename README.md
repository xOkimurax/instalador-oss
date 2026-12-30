# Instalador

**Instalá programas en Linux con doble clic, como estés acostumbrado.** Abrís el archivo, ves si es una instalación nueva o una actualización, y tocás un botón.

Hecho con Python, GTK4 y libadwaita. Pensado para Ubuntu con GNOME.

| Instalar o actualizar | Tus programas | Varias operaciones a la vez |
|---|---|---|
| ![Actualizar desde un archivo](docs/02-actualizar-archivo.png) | ![Lista de instalados](docs/03-instalados.png) | ![Cola en marcha](docs/04-cola.png) |

*Las capturas usan programas de ejemplo.*

## Qué hace

- **Doble clic** en `.deb`, `.AppImage`, `.snap`, `.flatpak`, `.flatpakref`, `.rpm` y `.run`.
- **Abrir con** para `.sh`, `.zip`, `.tar.gz`, `.tar.xz` y extensiones de GNOME.
- Te dice **qué versión tenés y cuál trae** el archivo.
- Lista de **instalados** con buscador, actualizar y desinstalar (uno, varios o todos).
- **Cola**: Ubuntu, Snap, Flatpak y los programas portables avanzan en paralelo.
- **Una sola contraseña** para toda la cola.
- No deja desinstalar componentes que el sistema necesita.

## Instalación

### Con el paquete `.deb`

1. Descargá el `.deb` desde [Releases](../../releases/latest).
2. Instalalo con doble clic, o con `sudo apt install ./instalador_*_all.deb`.
3. Abrí **Instalador** y tocá **Abrir paquetes con doble clic**.

### Desde el código (sin sudo)

```bash
sudo apt install python3-gi gir1.2-adw-1 squashfs-tools   # suelen venir instalados
./install.sh
```

Volvé a ejecutar `./install.sh` para actualizarlo. Requiere libadwaita 1.6 o superior.

## Estado de las pruebas

Probado en Ubuntu 26.04: instalar, actualizar y desinstalar `.deb`; instalar AppImage y comprimidos (con programas de prueba); la cola.
**Todavía sin probar a fondo:** `.snap`, `.flatpak`, `.rpm`, `.run`, extensiones de GNOME y el cuadro de contraseña real. Si algo falla, abrí un *issue* con lo que diga **Ver detalles**.

## Seguridad

- Instalar un archivo es confiar en quien lo hizo: descargá solo de sitios oficiales.
- Las operaciones de administrador pasan por `pkexec`. Para no pedir la contraseña en cada paso, un ayudante queda abierto mientras hay trabajo y se cierra tras 5 minutos sin uso o al salir.
- Los `.rpm` se convierten con `alien` y pueden no funcionar bien.

## Cómo está armado

| Archivo | Contenido |
|---|---|
| `instalador.py` | Ventana principal |
| `core.py` | Reconocer e instalar cada formato |
| `installed.py`, `installed_view.py` | Lista, actualizar y desinstalar |
| `jobs.py` | Cola de operaciones |
| `root.py` | Sesión con permisos de administrador |
| `build-deb.sh` | Genera el `.deb` |

## Licencia

[MIT](LICENSE)
