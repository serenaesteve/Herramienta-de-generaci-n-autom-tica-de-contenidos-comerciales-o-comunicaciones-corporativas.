from flask import Flask, render_template, request, jsonify, session, redirect, url_for, flash
import sqlite3, os, json, requests
from functools import wraps
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "dev-secret-change-me")

DB_PATH = "instance/content.db"
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3")

# ─── DB ────────────────────────────────────────────────────────────────────────

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    os.makedirs("instance", exist_ok=True)
    with get_db() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                company TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS contents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                type TEXT NOT NULL,
                title TEXT,
                prompt_data TEXT,
                output TEXT,
                tone TEXT,
                language TEXT DEFAULT 'es',
                created_at TEXT DEFAULT (datetime('now')),
                FOREIGN KEY (user_id) REFERENCES users(id)
            );
            CREATE TABLE IF NOT EXISTS templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                type TEXT NOT NULL,
                system_prompt TEXT NOT NULL,
                fields TEXT NOT NULL,
                is_default INTEGER DEFAULT 0
            );
        """)
        # seed default templates if empty
        existing = db.execute("SELECT COUNT(*) FROM templates").fetchone()[0]
        if existing == 0:
            default_templates = [
                ("Email comercial", "email_comercial",
                 "Eres un experto en comunicación comercial. Redacta emails profesionales, persuasivos y directos. Sin adornos innecesarios. Usa un tono {tone}.",
                 json.dumps(["empresa_remitente","empresa_destinatario","objetivo","producto_servicio","llamada_accion"]), 1),
                ("Propuesta de valor", "propuesta_valor",
                 "Eres un especialista en estrategia de negocio. Redacta propuestas de valor claras y diferenciadas. Tono {tone}.",
                 json.dumps(["empresa","producto_servicio","publico_objetivo","diferenciadores","beneficios_clave"]), 1),
                ("Nota de prensa", "nota_prensa",
                 "Eres un periodista corporativo. Redacta notas de prensa con estructura periodística: titular, entradilla, cuerpo, cita, boilerplate. Tono {tone}.",
                 json.dumps(["empresa","titular","hecho_noticiable","cita_portavoz","datos_contacto"]), 1),
                ("Post LinkedIn", "post_linkedin",
                 "Eres un experto en personal branding B2B. Redacta posts de LinkedIn que generen engagement sin ser sensacionalistas. Tono {tone}. Sin emojis excesivos.",
                 json.dumps(["empresa","tema","mensaje_clave","audiencia","hashtags"]), 1),
                ("Presentación corporativa", "presentacion",
                 "Eres un consultor de comunicación corporativa. Redacta el texto de una presentación estructurada por secciones. Tono {tone}.",
                 json.dumps(["empresa","audiencia","objetivo","secciones","puntos_clave"]), 1),
                ("Comunicado interno", "comunicado_interno",
                 "Eres director de comunicación interna. Redacta comunicados claros, directos y motivadores para equipos. Tono {tone}.",
                 json.dumps(["empresa","destinatarios","asunto","mensaje","firmante"]), 1),
            ]
            db.executemany(
                "INSERT INTO templates (name, type, system_prompt, fields, is_default) VALUES (?,?,?,?,?)",
                default_templates
            )
        db.commit()

# ─── AUTH ──────────────────────────────────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated

@app.route("/register", methods=["GET","POST"])
def register():
    if request.method == "POST":
        username = request.form["username"].strip()
        password = request.form["password"]
        company = request.form.get("company","").strip()
        if not username or not password:
            flash("Rellena todos los campos obligatorios.")
            return render_template("register.html")
        try:
            with get_db() as db:
                db.execute(
                    "INSERT INTO users (username, password, company) VALUES (?,?,?)",
                    (username, password, company)
                )
                db.commit()
            flash("Cuenta creada. Inicia sesión.")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("El usuario ya existe.")
    return render_template("register.html")

@app.route("/login", methods=["GET","POST"])
def login():
    if request.method == "POST":
        username = request.form["username"].strip()
        password = request.form["password"]
        with get_db() as db:
            user = db.execute(
                "SELECT * FROM users WHERE username=? AND password=?",
                (username, password)
            ).fetchone()
        if user:
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["company"] = user["company"] or ""
            return redirect(url_for("index"))
        flash("Credenciales incorrectas.")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# ─── MAIN ──────────────────────────────────────────────────────────────────────

@app.route("/")
@login_required
def index():
    with get_db() as db:
        templates = db.execute("SELECT * FROM templates ORDER BY name").fetchall()
        recent = db.execute(
            "SELECT * FROM contents WHERE user_id=? ORDER BY created_at DESC LIMIT 6",
            (session["user_id"],)
        ).fetchall()
        total = db.execute(
            "SELECT COUNT(*) FROM contents WHERE user_id=?",
            (session["user_id"],)
        ).fetchone()[0]
    return render_template("index.html", templates=templates, recent=recent, total=total)

@app.route("/generate", methods=["GET","POST"])
@login_required
def generate():
    template_type = request.args.get("type") or request.form.get("type","email_comercial")
    with get_db() as db:
        tmpl = db.execute("SELECT * FROM templates WHERE type=?", (template_type,)).fetchone()
        all_templates = db.execute("SELECT * FROM templates ORDER BY name").fetchall()
    if not tmpl:
        return redirect(url_for("index"))
    fields = json.loads(tmpl["fields"])
    return render_template("generate.html", tmpl=tmpl, fields=fields, all_templates=all_templates)

@app.route("/api/generate", methods=["POST"])
@login_required
def api_generate():
    data = request.json
    template_type = data.get("type")
    tone = data.get("tone", "profesional")
    language = data.get("language", "es")
    fields_data = data.get("fields", {})

    with get_db() as db:
        tmpl = db.execute("SELECT * FROM templates WHERE type=?", (template_type,)).fetchone()
    if not tmpl:
        return jsonify({"error": "Plantilla no encontrada"}), 404

    system_prompt = tmpl["system_prompt"].replace("{tone}", tone)

    # build user prompt
    fields_text = "\n".join([f"- {k.replace('_',' ').capitalize()}: {v}" for k, v in fields_data.items() if v])
    lang_map = {"es":"español","en":"inglés","ca":"catalán","fr":"francés","de":"alemán"}
    user_prompt = (
        f"Redacta el siguiente contenido de tipo '{tmpl['name']}' en {lang_map.get(language,'español')}.\n\n"
        f"Datos proporcionados:\n{fields_text}\n\n"
        f"Empresa del usuario: {session.get('company','')}\n"
        f"Tono: {tone}\n\n"
        f"Genera únicamente el contenido final, listo para usar. Sin explicaciones ni metacomentarios."
    )

    try:
        resp = requests.post(
            f"{OLLAMA_URL}/api/generate",
            json={"model": OLLAMA_MODEL, "prompt": user_prompt, "system": system_prompt, "stream": False},
            timeout=120
        )
        resp.raise_for_status()
        output = resp.json().get("response","").strip()
    except requests.exceptions.ConnectionError:
        return jsonify({"error": "No se puede conectar con Ollama. Asegúrate de que está ejecutándose."}), 503
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    # save to db
    with get_db() as db:
        db.execute(
            "INSERT INTO contents (user_id, type, title, prompt_data, output, tone, language) VALUES (?,?,?,?,?,?,?)",
            (session["user_id"], template_type, tmpl["name"], json.dumps(fields_data), output, tone, language)
        )
        db.commit()

    return jsonify({"output": output})

# ─── HISTORY ───────────────────────────────────────────────────────────────────

@app.route("/history")
@login_required
def history():
    with get_db() as db:
        contents = db.execute(
            "SELECT * FROM contents WHERE user_id=? ORDER BY created_at DESC",
            (session["user_id"],)
        ).fetchall()
    return render_template("history.html", contents=contents)

@app.route("/history/<int:cid>")
@login_required
def history_detail(cid):
    with get_db() as db:
        content = db.execute(
            "SELECT * FROM contents WHERE id=? AND user_id=?",
            (cid, session["user_id"])
        ).fetchone()
    if not content:
        return redirect(url_for("history"))
    return render_template("history_detail.html", content=content, prompt_data=json.loads(content["prompt_data"]))

@app.route("/api/history/<int:cid>/delete", methods=["POST"])
@login_required
def delete_content(cid):
    with get_db() as db:
        db.execute("DELETE FROM contents WHERE id=? AND user_id=?", (cid, session["user_id"]))
        db.commit()
    return jsonify({"ok": True})

# ─── RUN ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    init_db()
    app.run(debug=True, port=5000)