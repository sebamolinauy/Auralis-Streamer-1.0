"""
PDP Auralis — Servidor de escucha Barix con panel web.

Puertos por defecto:
  8000  → TCP Barix (audio G.711 a-law)
  5000  → HTTP panel web (Flask)

Uso:
  pip install -r requirements.txt
  python server.py
"""

import queue
import threading
from functools import wraps

from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for
from flask_sock import Sock

import barix_listener
import database as db

# ── Configuración ──────────────────────────────────────────────────────────────

BARIX_CONFIG = {
    "listen_ip":  "0.0.0.0",
    "listen_port": 8000,
    "barix_ip":   "10.44.87.115",   # None → acepta cualquier IP
}

WEB_HOST   = "0.0.0.0"
WEB_PORT   = 5000
SECRET_KEY = "cambia-esta-clave-en-produccion-usa-secrets.token_hex"

# ── App Flask ──────────────────────────────────────────────────────────────────

app = Flask(__name__, static_folder="templates/assets", static_url_path="/assets")
app.secret_key = SECRET_KEY
sock = Sock(app)

barix_state = barix_listener.BarixState()


# ── Decoradores de acceso ──────────────────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user" not in session:
            return redirect(url_for("login"))
        if session.get("role") != "admin":
            flash("Acceso denegado: se requiere rol administrador.", "error")
            return redirect(url_for("dashboard"))
        return f(*args, **kwargs)
    return decorated


# ── Rutas: autenticación ───────────────────────────────────────────────────────

@app.route("/")
def index():
    return redirect(url_for("dashboard") if "user" in session else url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if "user" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user     = db.authenticate_user(username, password)
        ip       = request.remote_addr

        if user:
            session["user"] = user["username"]
            session["role"] = user["role"]
            db.update_last_login(username)
            db.log_login_event(username, ip, success=True)
            return redirect(url_for("dashboard"))
        else:
            db.log_login_event(username, ip, success=False)
            flash("Usuario o contraseña incorrectos.", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ── Rutas: dashboard ───────────────────────────────────────────────────────────

@app.route("/dashboard")
@login_required
def dashboard():
    if session.get("role") == "admin":
        return render_template("dashboard.html",
                               user=session["user"],
                               role=session["role"],
                               barix_ip=BARIX_CONFIG.get("barix_ip", "cualquiera"),
                               barix_port=BARIX_CONFIG["listen_port"])
    return render_template("viewer.html")


# ── API JSON (consumida por el frontend vía fetch) ─────────────────────────────

@app.route("/api/status")
@login_required
def api_status():
    return jsonify(barix_state.get_status())


@app.route("/api/logs")
@login_required
def api_logs():
    return jsonify({
        "barix_sessions": db.get_barix_sessions(15),
        "login_events":   db.get_login_events(20),
    })


@app.route("/api/recording", methods=["POST"])
@login_required
def api_toggle_recording():
    if not barix_state.connected:
        return jsonify({"error": "Sin conexión activa"}), 400
    new_state = barix_state.toggle_recording()
    return jsonify({"recording": new_state})


@app.route("/api/mute", methods=["POST"])
@login_required
def api_toggle_mute():
    new_state = barix_state.toggle_mute()
    return jsonify({"muted": new_state})


@sock.route("/ws/audio")
def ws_audio(ws):
    if "user" not in session:
        ws.close()
        return
    q = queue.Queue(maxsize=8)   # ~160 ms de buffer máximo antes de descartar
    barix_state.register_audio_client(q)
    try:
        while True:
            try:
                chunk = q.get(timeout=1.0)
                ws.send(chunk)
            except queue.Empty:
                ws.send(b"\x00" * 320)   # silencio de 20 ms para mantener la conexión
    except Exception:
        pass
    finally:
        barix_state.unregister_audio_client(q)


@app.route("/api/disconnect", methods=["POST"])
@admin_required
def api_disconnect():
    barix_state.force_disconnect()
    return jsonify({"ok": True})


# ── Rutas: perfil ──────────────────────────────────────────────────────────────

@app.route("/perfil", methods=["GET", "POST"])
@login_required
def perfil():
    if request.method == "POST":
        current  = request.form.get("current_password", "")
        new_pass = request.form.get("new_password", "")
        confirm  = request.form.get("confirm_password", "")

        if not db.authenticate_user(session["user"], current):
            flash("Contraseña actual incorrecta.", "error")
        elif new_pass != confirm:
            flash("Las contraseñas nuevas no coinciden.", "error")
        elif len(new_pass) < 6:
            flash("La contraseña debe tener al menos 6 caracteres.", "error")
        else:
            db.change_password(session["user"], new_pass)
            flash("Contraseña actualizada.", "success")

    return render_template("perfil.html", user=session["user"], role=session["role"])


# ── Rutas: administración de usuarios ─────────────────────────────────────────

@app.route("/admin/usuarios", methods=["GET", "POST"])
@admin_required
def admin_usuarios():
    if request.method == "POST":
        action = request.form.get("action")

        if action == "create":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            role     = request.form.get("role", "viewer")
            if not username or not password:
                flash("Usuario y contraseña son obligatorios.", "error")
            elif db.create_user(username, password, role):
                flash(f"Usuario '{username}' creado.", "success")
            else:
                flash(f"El usuario '{username}' ya existe.", "error")

        elif action == "delete":
            uid = request.form.get("user_id")
            if uid and int(uid) != _current_user_id():
                db.delete_user(int(uid))
                flash("Usuario eliminado.", "success")
            else:
                flash("No puedes eliminar tu propio usuario.", "error")

        elif action == "change_password":
            username     = request.form.get("target_username", "")
            new_password = request.form.get("new_password", "")
            if username and len(new_password) >= 6:
                db.change_password(username, new_password)
                flash(f"Contraseña de '{username}' actualizada.", "success")
            else:
                flash("La contraseña debe tener al menos 6 caracteres.", "error")

    users = db.get_users()
    return render_template("admin.html", users=users,
                           user=session["user"], role=session["role"])


def _current_user_id() -> int | None:
    users = db.get_users()
    for u in users:
        if u["username"] == session.get("user"):
            return u["id"]
    return None


# ── Inicio ─────────────────────────────────────────────────────────────────────

def _start_barix_thread():
    t = threading.Thread(
        target=barix_listener.run_server,
        args=(barix_state, BARIX_CONFIG),
        daemon=True,
    )
    t.start()


if __name__ == "__main__":
    db.init_db()
    _start_barix_thread()
    print(f"Panel web → http://localhost:{WEB_PORT}")
    app.run(host=WEB_HOST, port=WEB_PORT, debug=False, use_reloader=False)
