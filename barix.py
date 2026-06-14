"""
Barix Annuncicom 60 - Servidor TCP (version con sounddevice)
Recibe G.711 A-law 8kHz mono del Barix en modo push.

Requisitos:
    pip install sounddevice numpy
    # Python 3.13+: pip install audioop-lts
"""

import socket
import sys
import time
import wave
from datetime import datetime

try:
    import audioop
except ImportError:
    import audioop_lts as audioop

import numpy as np
import sounddevice as sd

# ---------- Configuracion ----------
LISTEN_IP = "0.0.0.0"
LISTEN_PORT = 8000

SAMPLE_RATE = 8000
CHANNELS = 1
SAMPLE_WIDTH = 2
CHUNK_BYTES = 320

BARIX_IP_ESPERADA = "10.44.87.115"  # None para aceptar cualquiera
GRABAR_WAV = False
# -----------------------------------


def abrir_wav():
    path = f"barix_{datetime.now():%Y%m%d_%H%M%S}.wav"
    wav = wave.open(path, "wb")
    wav.setnchannels(CHANNELS)
    wav.setsampwidth(SAMPLE_WIDTH)
    wav.setframerate(SAMPLE_RATE)
    print(f"  Grabando a {path}")
    return wav, path


def manejar_conexion(conn, addr):
    print(f"[{datetime.now():%H:%M:%S}] Conexion desde {addr[0]}:{addr[1]}")

    if BARIX_IP_ESPERADA and addr[0] != BARIX_IP_ESPERADA:
        print(f"  IP no autorizada (esperaba {BARIX_IP_ESPERADA}). Cerrando.")
        conn.close()
        return

    # Stream de salida hacia la placa de sonido
    stream_out = sd.RawOutputStream(
        samplerate=SAMPLE_RATE,
        channels=CHANNELS,
        dtype="int16",
        blocksize=0,
    )
    stream_out.start()

    wav_writer = None
    wav_path = None
    if GRABAR_WAV:
        wav_writer, wav_path = abrir_wav()

    bytes_recibidos = 0
    try:
        while True:
            data = conn.recv(CHUNK_BYTES)
            if not data:
                print(f"  Barix cerro la conexion. Total: {bytes_recibidos} bytes")
                break

            bytes_recibidos += len(data)
            pcm = audioop.alaw2lin(data, SAMPLE_WIDTH)
            stream_out.write(pcm)
            if wav_writer:
                wav_writer.writeframes(pcm)

    except (socket.error, OSError) as e:
        print(f"  Error: {e}")
    finally:
        try:
            conn.close()
        except Exception:
            pass
        stream_out.stop()
        stream_out.close()
        if wav_writer:
            wav_writer.close()
            print(f"  WAV guardado: {wav_path}")


def main():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

    try:
        server.bind((LISTEN_IP, LISTEN_PORT))
    except OSError as e:
        print(f"No se pudo abrir {LISTEN_IP}:{LISTEN_PORT} -> {e}")
        sys.exit(1)

    server.listen(1)
    print(f"PDP Auralis 118.300")
    print(f"Escuchando en {LISTEN_IP}:{LISTEN_PORT}")
    print(f"Esperando conexion del Barix ({BARIX_IP_ESPERADA or 'cualquier IP'})...")
    print("Ctrl+C para salir.\n")

    try:
        while True:
            try:
                conn, addr = server.accept()
                manejar_conexion(conn, addr)
            except (socket.error, OSError) as e:
                print(f"Error aceptando conexion: {e}")
                time.sleep(1)
    except KeyboardInterrupt:
        print("\nDetenido por el usuario.")
    finally:
        server.close()


if __name__ == "__main__":
    main()