"""
IRL Helper para OBS Studio (v0.3)

Qué hace:
  1. Crea una fuente multimedia que escucha la señal de tu móvil (SRT o RTMP).
  2. Si la señal se pierde del todo -> cambia a la escena "Reconectando".
  3. Si la señal llega pero con poco bitrate -> cambia a la escena "LOW BITRATE".
  4. Cuando todo vuelve a estar bien y estable -> regresa a la escena normal.

Bitrate:
  OBS no da el bitrate de una fuente a los scripts, así que se mide contando los
  datos que entran por un adaptador de red (por ejemplo "Tailscale").
  Necesita la librería psutil:   py -3.11 -m pip install psutil

Instalación:
  OBS -> Herramientas -> Scripts -> "+" -> elige este archivo.
"""

import socket
import time
from collections import deque

import obspython as obs

try:
    import psutil
except ImportError:
    psutil = None

# ----------------------------------------------------------------------------
# Configuración (se rellena desde script_update)
# ----------------------------------------------------------------------------
cfg = {
    "enabled": True,
    "protocol": "srt",
    "port": 9000,
    "key": "live",
    "source_name": "IRL Camara",
    "scene_main": "IRL",
    "scene_low": "LOW BITRATE",
    "scene_reconnect": "IRL pillando señal",
    "lost_timeout": 3.0,
    "recover_time": 4.0,
    "low_kbps": 1500,
    "recover_kbps": 1500,
    "low_time": 3.0,
    "iface": "Tailscale",
    "debug": False,
}

# ----------------------------------------------------------------------------
# Estado interno
# ----------------------------------------------------------------------------
state = {
    "last_time_ms": -1,
    "last_progress": 0.0,   # última vez que vimos avanzar el vídeo
    "signal_since": None,   # desde cuándo la señal está estable
    "lost": False,          # señal perdida del todo
    "low": False,           # en modo bitrate bajo
    "low_since": None,      # desde cuándo el bitrate está por debajo del umbral
    "good_since": None,     # desde cuándo el bitrate vuelve a ser bueno
    "last_low_log": 0.0,    # último aviso de estado en LOW BITRATE
    "warned_psutil": False,
    "warned_iface": False,
}

samples = deque()  # (tiempo, bytes_recibidos)


def get_local_ip():
    """IP local del PC."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "TU-IP-LOCAL"
    finally:
        s.close()


def build_input_url():
    if cfg["protocol"] == "srt":
        return "srt://0.0.0.0:%d?mode=listener" % cfg["port"]
    return "rtmp://0.0.0.0:%d/live/%s?listen=1" % (cfg["port"], cfg["key"])


def build_phone_url():
    ip = get_local_ip()
    if cfg["protocol"] == "srt":
        return "srt://%s:%d" % (ip, cfg["port"])
    return "rtmp://%s:%d/live/%s" % (ip, cfg["port"], cfg["key"])


def log(msg):
    obs.script_log(obs.LOG_INFO, "[IRL Helper] " + msg)


def dbg(msg):
    if cfg["debug"]:
        log(msg)


# ----------------------------------------------------------------------------
# Utilidades de OBS
# ----------------------------------------------------------------------------
def scene_names():
    names = []
    scenes = obs.obs_frontend_get_scenes()
    if scenes:
        for s in scenes:
            names.append(obs.obs_source_get_name(s))
        obs.source_list_release(scenes)
    return names


def set_scene(name):
    if not name:
        return
    src = obs.obs_get_source_by_name(name)
    if src:
        obs.obs_frontend_set_current_scene(src)
        obs.obs_source_release(src)
    else:
        log("No encuentro la escena: " + name)


def current_scene_name():
    cur = obs.obs_frontend_get_current_scene()
    name = obs.obs_source_get_name(cur) if cur else ""
    if cur:
        obs.obs_source_release(cur)
    return name


# ----------------------------------------------------------------------------
# Medición de bitrate (bytes que entran por el adaptador de red)
# ----------------------------------------------------------------------------
def read_bytes_received():
    """Devuelve el total de bytes recibidos por el adaptador elegido, o None."""
    if psutil is None:
        if not state["warned_psutil"]:
            state["warned_psutil"] = True
            log("psutil no está instalado: la escena de bitrate bajo está desactivada. "
                "Instálalo con: py -3.11 -m pip install psutil")
        return None
    try:
        counters = psutil.net_io_counters(pernic=True)
    except Exception as e:
        dbg("Error leyendo red: %s" % e)
        return None

    wanted = cfg["iface"].strip().lower()
    total = 0
    found = False
    for nic, c in counters.items():
        low = nic.lower()
        if wanted:
            if wanted in low:
                total += c.bytes_recv
                found = True
        else:
            if low == "lo" or "loopback" in low:
                continue
            total += c.bytes_recv
            found = True

    if not found and not state["warned_iface"]:
        state["warned_iface"] = True
        log("No encuentro el adaptador de red «%s». Adaptadores disponibles: %s"
            % (cfg["iface"], ", ".join(counters.keys())))
    return total if found else None


def measure_kbps(now):
    """Bitrate medio (kbps) de los últimos ~4 segundos, o None si no se puede medir."""
    b = read_bytes_received()
    if b is None:
        samples.clear()
        return None
    samples.append((now, b))
    while samples and now - samples[0][0] > 4.0:
        samples.popleft()
    if len(samples) < 2:
        return None
    t0, b0 = samples[0]
    t1, b1 = samples[-1]
    dt = t1 - t0
    if dt < 1.0 or b1 < b0:
        return None
    return (b1 - b0) * 8.0 / 1000.0 / dt


# ----------------------------------------------------------------------------
# Crear / actualizar la fuente IRL
# ----------------------------------------------------------------------------
def create_or_update_source(props=None, prop=None):
    data = obs.obs_data_create()
    obs.obs_data_set_bool(data, "is_local_file", False)
    obs.obs_data_set_string(data, "input", build_input_url())
    obs.obs_data_set_string(data, "input_format", "")
    # Que siga escuchando aunque la escena no esté activa
    obs.obs_data_set_bool(data, "close_when_inactive", False)
    obs.obs_data_set_bool(data, "restart_on_activate", False)
    obs.obs_data_set_bool(data, "clear_on_media_end", True)
    obs.obs_data_set_bool(data, "looping", False)
    obs.obs_data_set_int(data, "buffering_mb", 2)

    src = obs.obs_get_source_by_name(cfg["source_name"])
    if src:
        obs.obs_source_update(src, data)
        log("Fuente actualizada: " + cfg["source_name"])
    else:
        src = obs.obs_source_create("ffmpeg_source", cfg["source_name"], data, None)
        scene_src = obs.obs_get_source_by_name(cfg["scene_main"])
        if scene_src:
            scene = obs.obs_scene_from_source(scene_src)
            obs.obs_scene_add(scene, src)
            obs.obs_source_release(scene_src)
        log("Fuente creada: " + cfg["source_name"])

    obs.obs_data_release(data)
    if src:
        obs.obs_source_release(src)

    log("En la app del móvil pon: " + build_phone_url())
    return True


def show_phone_url(props=None, prop=None):
    log("Dirección en la red local: " + build_phone_url())
    log("Si usas Tailscale, cambia esa IP por la de Tailscale del PC (100.x.x.x).")
    return True


# ----------------------------------------------------------------------------
# Detección de señal, bitrate y cambio de escena
# ----------------------------------------------------------------------------
def check_signal():
    if not cfg["enabled"] or not cfg["scene_main"] or not cfg["scene_reconnect"]:
        return

    src = obs.obs_get_source_by_name(cfg["source_name"])
    if not src:
        return

    media_state = obs.obs_source_media_get_state(src)
    t_ms = obs.obs_source_media_get_time(src)
    obs.obs_source_release(src)

    now = time.time()
    playing = media_state == obs.OBS_MEDIA_STATE_PLAYING
    advancing = t_ms != state["last_time_ms"]
    state["last_time_ms"] = t_ms

    signal_ok = playing and advancing
    if signal_ok:
        state["last_progress"] = now
        if state["signal_since"] is None:
            state["signal_since"] = now
    else:
        state["signal_since"] = None

    kbps = measure_kbps(now)

    dbg("estado=%s tiempo=%s ok=%s perdida=%s bajo=%s kbps=%s" % (
        media_state, t_ms, signal_ok, state["lost"], state["low"],
        "?" if kbps is None else int(kbps)))

    # ---- 1) Señal perdida del todo -> escena de reconexión ----
    if not state["lost"] and (now - state["last_progress"]) > cfg["lost_timeout"]:
        state["lost"] = True
        state["low"] = False
        state["low_since"] = None
        state["good_since"] = None
        log("Señal perdida. Cambiando a: " + cfg["scene_reconnect"])
        set_scene(cfg["scene_reconnect"])
        return

    # ---- 2) Señal recuperada tras una pérdida -> escena normal ----
    if state["lost"]:
        if state["signal_since"] is not None and (now - state["signal_since"]) >= cfg["recover_time"]:
            state["lost"] = False
            log("Señal recuperada. Volviendo a: " + cfg["scene_main"])
            if current_scene_name() == cfg["scene_reconnect"]:
                set_scene(cfg["scene_main"])
        return

    # ---- 3) Bitrate bajo (solo si se puede medir) ----
    if not cfg["scene_low"] or kbps is None:
        return

    if not state["low"]:
        if signal_ok and kbps < cfg["low_kbps"]:
            if state["low_since"] is None:
                state["low_since"] = now
            elif (now - state["low_since"]) >= cfg["low_time"]:
                # Solo cambiamos si estás en la escena normal (no te pisamos otras escenas)
                if current_scene_name() == cfg["scene_main"]:
                    state["low"] = True
                    state["good_since"] = None
                    log("Bitrate bajo (%d kbps). Cambiando a: %s" % (kbps, cfg["scene_low"]))
                    set_scene(cfg["scene_low"])
                state["low_since"] = None
        else:
            state["low_since"] = None
    else:
        # Mientras estamos en LOW BITRATE, avisamos cada 5 s de cuánto falta
        if now - state["last_low_log"] >= 5.0:
            state["last_low_log"] = now
            log("En LOW BITRATE: %d kbps medidos, necesito %d kbps para volver" % (
                kbps, cfg["recover_kbps"]))

        if kbps >= cfg["recover_kbps"]:
            if state["good_since"] is None:
                state["good_since"] = now
            elif (now - state["good_since"]) >= cfg["recover_time"]:
                state["low"] = False
                state["good_since"] = None
                log("Bitrate recuperado (%d kbps). Volviendo a: %s" % (kbps, cfg["scene_main"]))
                if current_scene_name() == cfg["scene_low"]:
                    set_scene(cfg["scene_main"])
        else:
            state["good_since"] = None


# ----------------------------------------------------------------------------
# Interfaz del script en OBS
# ----------------------------------------------------------------------------
def script_description():
    return (
        "<b>IRL Helper v0.3</b><br>"
        "Recibe la señal de tu móvil (SRT/RTMP) y cambia de escena automáticamente:<br>"
        "• señal perdida → escena «Reconectando»<br>"
        "• bitrate bajo → escena «LOW BITRATE»<br><br>"
        "Para medir el bitrate hace falta <b>psutil</b> (py -3.11 -m pip install psutil)."
    )


def script_properties():
    props = obs.obs_properties_create()

    obs.obs_properties_add_bool(props, "enabled", "Activar cambio automático de escenas")

    p = obs.obs_properties_add_list(
        props, "protocol", "Protocolo",
        obs.OBS_COMBO_TYPE_LIST, obs.OBS_COMBO_FORMAT_STRING)
    obs.obs_property_list_add_string(p, "SRT (recomendado)", "srt")
    obs.obs_property_list_add_string(p, "RTMP", "rtmp")

    obs.obs_properties_add_int(props, "port", "Puerto", 1024, 65535, 1)
    obs.obs_properties_add_text(props, "key", "Clave (solo RTMP)", obs.OBS_TEXT_DEFAULT)
    obs.obs_properties_add_text(props, "source_name", "Nombre de la fuente", obs.OBS_TEXT_DEFAULT)

    names = scene_names()
    for pid, label in (("scene_main", "Escena normal (directo)"),
                       ("scene_low", "Escena «LOW BITRATE»"),
                       ("scene_reconnect", "Escena «Reconectando» (sin señal)")):
        lp = obs.obs_properties_add_list(
            props, pid, label, obs.OBS_COMBO_TYPE_LIST, obs.OBS_COMBO_FORMAT_STRING)
        for n in names:
            obs.obs_property_list_add_string(lp, n, n)

    obs.obs_properties_add_float(props, "lost_timeout", "Segundos sin señal antes de cambiar", 1.0, 30.0, 0.5)
    obs.obs_properties_add_float(props, "recover_time", "Segundos estable para volver", 1.0, 30.0, 0.5)
    obs.obs_properties_add_int(props, "low_kbps", "Bitrate mínimo (kbps)", 100, 20000, 100)
    obs.obs_properties_add_int(props, "recover_kbps", "Bitrate para volver a la escena normal (kbps)", 100, 20000, 100)
    obs.obs_properties_add_float(props, "low_time", "Segundos bajo el mínimo antes de cambiar", 1.0, 30.0, 0.5)
    obs.obs_properties_add_text(props, "iface", "Adaptador de red a medir (vacío = todos)", obs.OBS_TEXT_DEFAULT)
    obs.obs_properties_add_bool(props, "debug", "Mostrar depuración en el registro")

    obs.obs_properties_add_button(props, "btn_create", "Crear / actualizar fuente IRL", create_or_update_source)
    obs.obs_properties_add_button(props, "btn_url", "Mostrar dirección para el móvil", show_phone_url)
    return props


def script_defaults(settings):
    obs.obs_data_set_default_bool(settings, "enabled", True)
    obs.obs_data_set_default_string(settings, "protocol", "srt")
    obs.obs_data_set_default_int(settings, "port", 9000)
    obs.obs_data_set_default_string(settings, "key", "live")
    obs.obs_data_set_default_string(settings, "source_name", "IRL Camara")
    obs.obs_data_set_default_string(settings, "scene_main", "IRL")
    obs.obs_data_set_default_string(settings, "scene_low", "LOW BITRATE")
    obs.obs_data_set_default_string(settings, "scene_reconnect", "IRL pillando señal")
    obs.obs_data_set_default_double(settings, "lost_timeout", 3.0)
    obs.obs_data_set_default_double(settings, "recover_time", 4.0)
    obs.obs_data_set_default_int(settings, "low_kbps", 1500)
    obs.obs_data_set_default_int(settings, "recover_kbps", 1500)
    obs.obs_data_set_default_double(settings, "low_time", 3.0)
    obs.obs_data_set_default_string(settings, "iface", "Tailscale")
    obs.obs_data_set_default_bool(settings, "debug", False)


def script_update(settings):
    cfg["enabled"] = obs.obs_data_get_bool(settings, "enabled")
    cfg["protocol"] = obs.obs_data_get_string(settings, "protocol")
    cfg["port"] = obs.obs_data_get_int(settings, "port")
    cfg["key"] = obs.obs_data_get_string(settings, "key")
    cfg["source_name"] = obs.obs_data_get_string(settings, "source_name")
    cfg["scene_main"] = obs.obs_data_get_string(settings, "scene_main")
    cfg["scene_low"] = obs.obs_data_get_string(settings, "scene_low")
    cfg["scene_reconnect"] = obs.obs_data_get_string(settings, "scene_reconnect")
    cfg["lost_timeout"] = obs.obs_data_get_double(settings, "lost_timeout")
    cfg["recover_time"] = obs.obs_data_get_double(settings, "recover_time")
    cfg["low_kbps"] = obs.obs_data_get_int(settings, "low_kbps")
    cfg["recover_kbps"] = obs.obs_data_get_int(settings, "recover_kbps")
    cfg["low_time"] = obs.obs_data_get_double(settings, "low_time")
    cfg["iface"] = obs.obs_data_get_string(settings, "iface")
    cfg["debug"] = obs.obs_data_get_bool(settings, "debug")
    state["warned_iface"] = False
    samples.clear()


def script_load(settings):
    state["last_progress"] = time.time()
    obs.timer_add(check_signal, 500)


def script_unload():
    obs.timer_remove(check_signal)
