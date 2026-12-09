# IRL Helper para OBS Studio

Script de Python para OBS Studio que facilita hacer directos IRL (en exteriores) recibiendo la señal del móvil por SRT o RTMP y **cambiando de escena automáticamente** según la calidad de la conexión.

> Proyecto personal nacido de una necesidad real: un plugin que usaba dejó de mantenerse y dejó de funcionar tras actualizar OBS.

## Qué hace

- Crea en OBS la fuente que **escucha** la emisión del móvil (SRT o RTMP en modo listener).
- Detecta cuándo la señal **se pierde del todo** y cambia a una escena de "Reconectando".
- Detecta cuándo el **bitrate es bajo** y cambia a una escena de "LOW BITRATE".
- Vuelve a la escena normal cuando la conexión se mantiene estable.
- No te pisa: si estás en otra escena a propósito, no te la cambia.

## Cómo funciona

```mermaid
stateDiagram-v2
    [*] --> Normal
    Normal --> BitrateBajo: bitrate < mínimo durante N s
    BitrateBajo --> Normal: bitrate >= umbral de vuelta durante N s
    Normal --> SinSeñal: el vídeo deja de avanzar
    BitrateBajo --> SinSeñal: el vídeo deja de avanzar
    SinSeñal --> Normal: señal estable durante N s
```

- **Señal perdida:** se consulta cada 500 ms el estado y el tiempo de reproducción de la fuente multimedia de OBS. Si el tiempo deja de avanzar durante unos segundos, se considera que no hay señal.
- **Bitrate:** OBS no expone el bitrate de una fuente a los scripts, así que se **estima** contando los bytes que entran por un adaptador de red (con [`psutil`](https://pypi.org/project/psutil/)) y calculando una media sobre una ventana deslizante de ~4 segundos.
- **Histéresis:** hay un umbral para bajar y otro, configurable, para volver, además de tiempos de espera, para evitar que la escena parpadee.

## Requisitos

- OBS Studio (probado con 33.0.3) en Windows 11.
- Python 3.11 de 64 bits configurado en OBS (*Herramientas → Scripts → Ajustes de Python*). Versiones muy recientes de Python pueden no cargar en OBS.
- `psutil` para medir el bitrate:

```
py -3.11 -m pip install psutil
```

## Instalación

1. Descarga `irl_helper.py`.
2. En OBS: *Herramientas → Scripts → +* y selecciona el archivo.
3. Crea tus escenas (por ejemplo `IRL`, `LOW BITRATE` e `IRL pillando señal`) y elígelas en los desplegables del script.
4. Pulsa **Crear / actualizar fuente IRL**. El registro del script mostrará la dirección de conexión.
5. En la app del móvil (IRL Pro, Larix, Moblin...) emite por **SRT** a esa dirección.

### Emitir desde fuera de casa

Para que el móvil llegue a tu PC con datos móviles hace falta que ambos estén en la misma red. Una opción sencilla es [Tailscale](https://tailscale.com/): instálalo en el PC y en el móvil, y usa la IP `100.x.x.x` del PC como dirección SRT. En el script deja el adaptador de red a medir como `Tailscale`.

Recuerda permitir el puerto UDP en el firewall de Windows (PowerShell como administrador):

```
New-NetFirewallRule -DisplayName "OBS SRT 9000" -Direction Inbound -Protocol UDP -LocalPort 9000 -Action Allow
```

## Ajustes

| Ajuste | Para qué sirve |
|---|---|
| Protocolo / Puerto / Clave | Cómo escucha OBS la señal (SRT recomendado, puerto 9000 por defecto). |
| Escenas | Normal, LOW BITRATE y Reconectando. |
| Segundos sin señal antes de cambiar | Tolerancia antes de dar la señal por perdida. |
| Bitrate mínimo (kbps) | Por debajo de esto se pasa a LOW BITRATE. |
| Bitrate para volver (kbps) | Hay que superarlo para regresar a la escena normal. |
| Segundos bajo el mínimo / estable para volver | Tiempos de espera para evitar parpadeos. |
| Adaptador de red a medir | Nombre (o parte) del adaptador. Vacío = todos. |
| Mostrar depuración | Escribe en el registro del script los valores medidos. |

## Limitaciones

- El bitrate es una **estimación** basada en el tráfico del adaptador de red, no el bitrate real del flujo de vídeo. Cualquier otro tráfico por ese adaptador lo falsea.
- Si pruebas en casa con la IP local, el adaptador a medir ya no es Tailscale: ajústalo (por ejemplo `Ethernet` o `Wi-Fi`) o el script verá 0 kbps.
- No incluye SRTLA (unir varias conexiones del móvil).
- Probado solo en Windows 11 con OBS 33.0.3.
- RTMP en modo listener depende del soporte de FFmpeg en OBS y es menos fiable que SRT.

## Mejoras posibles

- Plugin nativo en C++ que lea estadísticas reales del flujo SRT.
- Soporte de SRTLA mediante un receptor externo.
- Aplicación de escritorio con panel de estado y control por obs-websocket.
- Separar la lógica de estados de la API de OBS para poder probarla con tests unitarios.

## Desarrollo

El código se escribió con la asistencia de [Claude](https://claude.ai) (Anthropic): yo definí los requisitos, probé cada versión en mi OBS e iteré con los fallos reales que fueron apareciendo.

## Licencia

[MIT](LICENSE)
