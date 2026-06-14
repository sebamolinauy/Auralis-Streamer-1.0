"""
Listener TCP para Barix Annuncicom 60 — G.711 A-law 8 kHz mono.
Corre en un thread de fondo; el estado se comparte con Flask via BarixState.
"""

import queue as _queue
import socket
import threading
import wave
from datetime import datetime

try:
    import audioop
except ImportError:
    import audioop_lts as audioop  # type: ignore

import sounddevice as sd

import database as db

SAMPLE_RATE  = 8000
CHANNELS     = 1
SAMPLE_WIDTH = 2       # bytes por muestra (int16)
CHUNK_BYTES  = 320     # ~20 ms de audio a-law


class BarixState:
    """Estado compartido entre el listener y las rutas Flask."""

    def __init__(self):
        self._lock        = threading.Lock()
        self._active_conn: socket.socket | None = None

        self.connected    = False
        self.remote_ip    = None
        self.remote_port  = None
        self.connected_at = None
        self.bytes_received = 0
        self.recording    = False
        self.wav_file     = None
        self.session_id   = None
        self.muted        = False

        self._clients_lock  = threading.Lock()
        self._audio_clients: list[_queue.Queue] = []

    # ── Escrituras ─────────────────────────────────────

    def set_connected(self, ip: str, port: int, session_id: int, conn: socket.socket):
        with self._lock:
            self._active_conn = conn
            self.connected    = True
            self.remote_ip    = ip
            self.remote_port  = port
            self.connected_at = datetime.now()
            self.bytes_received = 0
            self.session_id   = session_id
            self.recording    = False
            self.wav_file     = None

    def set_disconnected(self):
        with self._lock:
            self._active_conn = None
            self.connected    = False
            self.remote_ip    = None
            self.remote_port  = None
            self.connected_at = None
            self.bytes_received = 0
            self.recording    = False
            self.wav_file     = None
            self.session_id   = None

    def add_bytes(self, n: int):
        with self._lock:
            self.bytes_received += n

    def toggle_recording(self) -> bool:
        with self._lock:
            self.recording = not self.recording
            return self.recording

    def toggle_mute(self) -> bool:
        with self._lock:
            self.muted = not self.muted
            return self.muted

    def get_muted(self) -> bool:
        with self._lock:
            return self.muted

    def set_wav_file(self, path: str | None):
        with self._lock:
            self.wav_file = path

    def force_disconnect(self):
        with self._lock:
            if self._active_conn:
                try:
                    self._active_conn.close()
                except Exception:
                    pass

    # ── Clientes de stream web ─────────────────────────

    def register_audio_client(self, q: _queue.Queue):
        with self._clients_lock:
            self._audio_clients.append(q)

    def unregister_audio_client(self, q: _queue.Queue):
        with self._clients_lock:
            try:
                self._audio_clients.remove(q)
            except ValueError:
                pass

    def broadcast_audio(self, pcm: bytes):
        with self._clients_lock:
            for q in self._audio_clients:
                try:
                    q.put_nowait(pcm)
                except _queue.Full:
                    pass  # cliente lento: se descarta el chunk

    # ── Lecturas ───────────────────────────────────────

    def get_recording(self) -> bool:
        with self._lock:
            return self.recording

    def get_status(self) -> dict:
        with self._lock:
            return {
                "connected":      self.connected,
                "remote_ip":      self.remote_ip,
                "remote_port":    self.remote_port,
                "connected_at":   self.connected_at.isoformat() if self.connected_at else None,
                "bytes_received": self.bytes_received,
                "recording":      self.recording,
                "wav_file":       self.wav_file,
                "muted":          self.muted,
            }


# ── Manejo de una conexión individual ──────────────────

def _handle_connection(conn: socket.socket, addr: tuple, state: BarixState, config: dict):
    allowed_ip = config.get("barix_ip")
    if allowed_ip and addr[0] != allowed_ip:
        print(f"  IP rechazada: {addr[0]} (esperada: {allowed_ip})")
        conn.close()
        return

    session_id = db.start_barix_session(addr[0], addr[1])
    state.set_connected(addr[0], addr[1], session_id, conn)
    print(f"[{datetime.now():%H:%M:%S}] Barix conectado: {addr[0]}:{addr[1]}")

    stream_out = sd.RawOutputStream(
        samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16", blocksize=0
    )
    stream_out.start()

    wav_writer: wave.Wave_write | None = None
    wav_path: str | None = None

    try:
        while True:
            data = conn.recv(CHUNK_BYTES)
            if not data:
                print(f"  Barix cerró la conexión.")
                break

            state.add_bytes(len(data))
            pcm = audioop.alaw2lin(data, SAMPLE_WIDTH)
            out_pcm = b'\x00' * len(pcm) if state.get_muted() else pcm
            stream_out.write(out_pcm)
            state.broadcast_audio(out_pcm)

            should_record = state.get_recording()

            if should_record and wav_writer is None:
                wav_path = f"barix_{datetime.now():%Y%m%d_%H%M%S}.wav"
                wav_writer = wave.open(wav_path, "wb")
                wav_writer.setnchannels(CHANNELS)
                wav_writer.setsampwidth(SAMPLE_WIDTH)
                wav_writer.setframerate(SAMPLE_RATE)
                state.set_wav_file(wav_path)
                print(f"  Grabando: {wav_path}")

            elif not should_record and wav_writer is not None:
                wav_writer.close()
                wav_writer = None
                print(f"  Grabación detenida: {wav_path}")
                state.set_wav_file(None)

            if wav_writer:
                wav_writer.writeframes(pcm)

    except (socket.error, OSError) as e:
        print(f"  Error de socket: {e}")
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

        status = state.get_status()
        db.end_barix_session(session_id, status["bytes_received"], wav_path)
        state.set_disconnected()
        print(f"[{datetime.now():%H:%M:%S}] Barix desconectado")


# ── Servidor TCP principal ─────────────────────────────

def run_server(state: BarixState, config: dict):
    host = config.get("listen_ip", "0.0.0.0")
    port = config.get("listen_port", 8000)

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((host, port))
    server.listen(5)
    print(f"Barix TCP listener en {host}:{port}")

    while True:
        try:
            conn, addr = server.accept()
            t = threading.Thread(
                target=_handle_connection,
                args=(conn, addr, state, config),
                daemon=True,
            )
            t.start()
        except Exception as e:
            print(f"Error aceptando conexión: {e}")
