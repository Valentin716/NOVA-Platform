import asyncio
import base64
import io
import json
import os
import platform
import subprocess
import sys
import time
import urllib.parse

import websockets

try:
    import mss
    from PIL import Image
except ImportError:
    mss = None
    Image = None

try:
    import cv2
except ImportError:
    cv2 = None

try:
    import numpy as np
    import sounddevice as sd
except ImportError:
    np = None
    sd = None

try:
    import tkinter as tk
    from tkinter import messagebox
except ImportError:
    tk = None
    messagebox = None

try:
    from pynput import keyboard as pynput_keyboard
    from pynput import mouse as pynput_mouse
except ImportError:
    pynput_keyboard = None
    pynput_mouse = None


DEFAULT_SERVER_URL = "wss://nova-platform-id56.onrender.com"
CAMARA_ACTIVA = False
CAPTURA_CAMARA = None
KEY_LISTENER = None
MOUSE_LISTENER = None


def construir_ws_url(base_url: str, pc_id: str) -> str:
    limpia = base_url.strip().rstrip("/")
    if limpia.startswith("https://"):
        limpia = "wss://" + limpia[len("https://"):]
    elif limpia.startswith("http://"):
        limpia = "ws://" + limpia[len("http://"):]
    elif not limpia.startswith("wss://") and not limpia.startswith("ws://"):
        limpia = "wss://" + limpia

    if "/ws/agente/" in limpia:
        return limpia
    return f"{limpia}/ws/agente/{urllib.parse.quote(pc_id)}"


def capturar_pantalla_b64(calidad: int = 55, ancho_max: int = 1024) -> str | None:
    if mss is None or Image is None:
        return None
    try:
        with mss.MSS() as sct:
            monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            shot = sct.grab(monitor)
            img = Image.frombytes("RGB", shot.size, shot.rgb)
            if img.width > ancho_max:
                alto = int(img.height * (ancho_max / img.width))
                img = img.resize((ancho_max, alto), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=calidad, optimize=True)
            return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception as e:
        print(f"[PANTALLA] Error capturando pantalla: {e}")
        return None


def _intentar_abrir_camara():
    sistema = platform.system().lower()
    if sistema == "windows":
        candidatos = [0, 1, 2]
        backends = [cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY]
    else:
        candidatos = [0, 1, "/dev/video0", "/dev/video1"]
        backends = [cv2.CAP_ANY, cv2.CAP_V4L2]

    for backend in backends:
        for src in candidatos:
            try:
                cap = cv2.VideoCapture(src, backend)
                if not cap.isOpened():
                    cap.release()
                    continue

                # Descartar los primeros frames negros mientras enciende el sensor
                frame_valido = None
                for _ in range(8):
                    time.sleep(0.08)
                    ret, frame = cap.read()
                    if ret and frame is not None and getattr(frame, "size", 0) > 0:
                        frame_valido = frame

                if frame_valido is not None:
                    print(f"[CAMARA] Cámara abierta en índice '{src}' (backend={backend}).")
                    return cap
                cap.release()
            except Exception as e:
                print(f"[CAMARA] Intento fallido en {src} (backend={backend}): {e}")
    return None


def set_camara(activar: bool):
    global CAMARA_ACTIVA, CAPTURA_CAMARA
    CAMARA_ACTIVA = bool(activar)

    if not CAMARA_ACTIVA:
        if CAPTURA_CAMARA is not None:
            try:
                CAPTURA_CAMARA.release()
            except Exception:
                pass
            CAPTURA_CAMARA = None
        print("[CAMARA] Cámara desactivada.")
        return

    if cv2 is None:
        print("[CAMARA] OpenCV (cv2) no está instalado en este equipo.")
        CAMARA_ACTIVA = False
        return

    if CAPTURA_CAMARA is not None and CAPTURA_CAMARA.isOpened():
        print("[CAMARA] Cámara ya activa.")
        return

    cap = _intentar_abrir_camara()
    if cap is not None:
        CAPTURA_CAMARA = cap
    else:
        print("[CAMARA] No se pudo abrir ninguna webcam funcional.")
        CAPTURA_CAMARA = None
        CAMARA_ACTIVA = False


def capturar_camara_b64(calidad: int = 60, ancho_max: int = 640) -> str | None:
    global CAMARA_ACTIVA, CAPTURA_CAMARA
    if not CAMARA_ACTIVA or cv2 is None or Image is None:
        return None
    if CAPTURA_CAMARA is None or not CAPTURA_CAMARA.isOpened():
        CAMARA_ACTIVA = False
        return None
    try:
        ret, frame = CAPTURA_CAMARA.read()
        if not ret or frame is None or getattr(frame, "size", 0) == 0:
            return None
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        img = Image.fromarray(rgb)
        if img.width > ancho_max:
            alto = int(img.height * (ancho_max / img.width))
            img = img.resize((ancho_max, alto), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=calidad, optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception as e:
        print(f"[CAMARA] Error leyendo frame: {e}")
        return None


def reproducir_audio(datos: dict, pc_id: str):
    frecuencia = float(datos.get("frecuencia", 880))
    duracion = float(datos.get("duracion", 0.6))
    texto = datos.get("texto", f"Alerta en {pc_id}")
    print(f"[AUDIO -> {pc_id}] {texto} ({frecuencia} Hz / {duracion}s)")

    if np is not None and sd is not None:
        try:
            fs = 44100
            t = np.linspace(0, duracion, int(fs * duracion), endpoint=False)
            onda = 0.25 * np.sin(2 * np.pi * frecuencia * t)
            sd.play(onda, samplerate=fs)
            sd.wait()
            return
        except Exception as e:
            print(f"[AUDIO] sounddevice falló, usando respaldo: {e}")

    sistema = platform.system().lower()
    if sistema == "windows":
        try:
            import winsound
            winsound.Beep(int(max(37, min(32767, frecuencia))), int(max(100, duracion * 1000)))
            return
        except Exception:
            pass
    print("\a", end="", flush=True)


def mostrar_chat_emergente(mensaje: str, pc_id: str):
    print(f"\n[CHAT -> {pc_id}]: {mensaje}\n")
    if tk is None or messagebox is None:
        return
    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        messagebox.showinfo(f"Mensaje de Administración ({pc_id})", mensaje, parent=root)
        root.destroy()
    except Exception:
        pass


def guardar_archivo_recibido(datos: dict, pc_id: str):
    nombre = os.path.basename(datos.get("nombre", "archivo_recibido")) or "archivo_recibido"
    contenido_b64 = datos.get("contenido_base64", "")
    if not contenido_b64:
        print(f"[ARCHIVO] Sin contenido en '{nombre}'.")
        return
    try:
        carpeta = os.path.join(os.getcwd(), "recibidos")
        os.makedirs(carpeta, exist_ok=True)
        ruta = os.path.join(carpeta, nombre)
        with open(ruta, "wb") as f:
            f.write(base64.b64decode(contenido_b64))
        print(f"[ARCHIVO -> {pc_id}] Guardado en: {ruta}")
        mostrar_chat_emergente(f"Archivo recibido: {nombre}\nGuardado en: {ruta}", pc_id)
    except Exception as e:
        print(f"[ARCHIVO] Error guardando '{nombre}': {e}")


def bloquear_input_windows(bloquear: bool):
    global KEY_LISTENER, MOUSE_LISTENER
    sistema = platform.system().lower()

    if bloquear:
        # 1. Intentar API nativa de Windows (funciona si corre como Administrador)
        if sistema == "windows":
            try:
                import ctypes
                res = ctypes.windll.user32.BlockInput(True)
                print(f"[INPUT] BlockInput(True) -> resultado={res}")
            except Exception as e:
                print(f"[INPUT] BlockInput(True) falló: {e}")

        # 2. Respaldo con pynput (funciona incluso SIN permisos de Administrador)
        if pynput_keyboard is not None and KEY_LISTENER is None:
            try:
                KEY_LISTENER = pynput_keyboard.Listener(suppress=True)
                KEY_LISTENER.start()
                print("[INPUT] Teclado bloqueado mediante pynput.")
            except Exception as e:
                print(f"[INPUT] Error bloqueando teclado con pynput: {e}")

        if pynput_mouse is not None and MOUSE_LISTENER is None:
            try:
                MOUSE_LISTENER = pynput_mouse.Listener(suppress=True)
                MOUSE_LISTENER.start()
                print("[INPUT] Mouse bloqueado mediante pynput.")
            except Exception as e:
                print(f"[INPUT] Error bloqueando mouse con pynput: {e}")

        if pynput_keyboard is None and pynput_mouse is None:
            print("[INPUT] Instala 'pynput' para bloquear mouse/teclado sin permisos de administrador.")
    else:
        if sistema == "windows":
            try:
                import ctypes
                res = ctypes.windll.user32.BlockInput(False)
                print(f"[INPUT] BlockInput(False) -> resultado={res}")
            except Exception as e:
                print(f"[INPUT] BlockInput(False) falló: {e}")

        if KEY_LISTENER is not None:
            try:
                KEY_LISTENER.stop()
            except Exception:
                pass
            KEY_LISTENER = None
            print("[INPUT] Teclado desbloqueado.")

        if MOUSE_LISTENER is not None:
            try:
                MOUSE_LISTENER.stop()
            except Exception:
                pass
            MOUSE_LISTENER = None
            print("[INPUT] Mouse desbloqueado.")


def bloquear_dispositivo():
    sistema = platform.system().lower()
    print("[SISTEMA] Bloqueando pantalla/sesión del dispositivo...")
    try:
        if sistema == "windows":
            import ctypes
            ctypes.windll.user32.LockWorkStation()
        elif sistema == "darwin":
            subprocess.run(
                ["/System/Library/CoreServices/Menu Extras/User.menu/Contents/Resources/CGSession", "-suspend"],
                check=False,
            )
        else:
            subprocess.run(["loginctl", "lock-session"], check=False)
    except Exception as e:
        print(f"[SISTEMA] Error bloqueando dispositivo: {e}")


def controlar_ping(permitir: bool):
    sistema = platform.system().lower()
    try:
        if sistema == "windows":
            if permitir:
                subprocess.run(
                    ["netsh", "advfirewall", "firewall", "delete", "rule", "name=NOVA_Block_ICMPv4"],
                    check=False,
                    capture_output=True,
                )
                print("[PING] Regla de bloqueo ICMPv4 eliminada.")
            else:
                subprocess.run(
                    [
                        "netsh",
                        "advfirewall",
                        "firewall",
                        "add",
                        "rule",
                        "name=NOVA_Block_ICMPv4",
                        "protocol=icmpv4:8,any",
                        "dir=in",
                        "action=block",
                    ],
                    check=False,
                    capture_output=True,
                )
                print("[PING] Regla de bloqueo ICMPv4 aplicada.")
        else:
            valor = "0" if permitir else "1"
            subprocess.run(["sysctl", "-w", f"net.ipv4.icmp_echo_ignore_all={valor}"], check=False)
            print(f"[PING] icmp_echo_ignore_all={valor} aplicado.")
    except Exception as e:
        print(f"[PING] Error cambiando estado de ping: {e}")


def apagar_equipo():
    sistema = platform.system().lower()
    print("[SISTEMA] Ejecutando orden de apagado...")
    try:
        if sistema == "windows":
            subprocess.run(["shutdown", "/s", "/t", "0"], check=False)
        else:
            subprocess.run(["systemctl", "poweroff"], check=False)
    except Exception as e:
        print(f"[SISTEMA] Error al apagar: {e}")


def ejecutar_comando_sistema(accion: str, datos: dict, pc_id: str):
    if accion == "prender_camara":
        set_camara(True)
    elif accion == "apagar_camara":
        set_camara(False)
    elif accion == "audio":
        reproducir_audio(datos, pc_id)
    elif accion == "bloquear_input":
        bloquear_input_windows(True)
    elif accion == "desbloquear_input":
        bloquear_input_windows(False)
    elif accion == "bloquear_dispositivo":
        bloquear_dispositivo()
    elif accion == "denegar_ping":
        controlar_ping(False)
    elif accion == "permitir_ping":
        controlar_ping(True)
    elif accion == "apagar":
        apagar_equipo()
    else:
        print(f"[COMANDO] Acción desconocida '{accion}' recibida en {pc_id}.")


async def bucle_streaming(ws, pc_id: str):
    loop = asyncio.get_running_loop()
    while True:
        if CAMARA_ACTIVA:
            cam_b64 = await loop.run_in_executor(None, capturar_camara_b64)
            if cam_b64:
                await ws.send(json.dumps({
                    "tipo": "camara",
                    "pc_id": pc_id,
                    "imagen": cam_b64,
                }))
            await asyncio.sleep(0.25)
        else:
            pantalla_b64 = await loop.run_in_executor(None, capturar_pantalla_b64)
            if pantalla_b64:
                await ws.send(json.dumps({
                    "tipo": "pantalla",
                    "pc_id": pc_id,
                    "imagen": pantalla_b64,
                }))
            await asyncio.sleep(1.0)


async def bucle_recepcion(ws, pc_id: str):
    loop = asyncio.get_running_loop()
    async for raw in ws:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue

        accion = data.get("accion")
        if not accion:
            continue

        if accion == "chat":
            mensaje = str(data.get("mensaje", "")).strip()
            if mensaje:
                await loop.run_in_executor(None, mostrar_chat_emergente, mensaje, pc_id)
        elif accion == "archivo":
            await loop.run_in_executor(None, guardar_archivo_recibido, data, pc_id)
        else:
            await loop.run_in_executor(None, ejecutar_comando_sistema, accion, data, pc_id)


async def iniciar_agente(pc_id: str, server_url: str):
    ws_url = construir_ws_url(server_url, pc_id)
    while True:
        try:
            print(f"[CONEXION] Conectando {pc_id} a {ws_url}...")
            async with websockets.connect(ws_url, max_size=15 * 1024 * 1024) as ws:
                print(f"[CONEXION] {pc_id} conectado exitosamente.")
                tarea_stream = asyncio.create_task(bucle_streaming(ws, pc_id))
                tarea_recv = asyncio.create_task(bucle_recepcion(ws, pc_id))
                done, pending = await asyncio.wait(
                    [tarea_stream, tarea_recv],
                    return_when=asyncio.FIRST_EXCEPTION,
                )
                for tarea in pending:
                    tarea.cancel()
        except Exception as e:
            print(f"[CONEXION] Desconectado ({e}). Reintentando en 3s...")
            await asyncio.sleep(3)


if __name__ == "__main__":
    pc_arg = sys.argv[1] if len(sys.argv) > 1 else "PC-1"
    url_arg = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_SERVER_URL
    try:
        asyncio.run(iniciar_agente(pc_arg, url_arg))
    except KeyboardInterrupt:
        set_camara(False)
        bloquear_input_windows(False)
        print("\n[AGENTE] Detenido por el usuario.")