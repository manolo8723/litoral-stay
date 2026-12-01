"""Backend: API REST de registro de cabañas (Flask + SQLite)."""
import hashlib
import os
import re
import secrets
import sqlite3
import time
from datetime import date, timedelta
from functools import wraps

from flask import Flask, g, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.serving import WSGIRequestHandler

BASE = os.path.dirname(os.path.abspath(__file__))

SCHEMA = """
CREATE TABLE IF NOT EXISTS usuarios (
  id INTEGER PRIMARY KEY, usuario TEXT UNIQUE NOT NULL, clave_hash TEXT NOT NULL,
  correo TEXT, telefono TEXT,
  recup_hash TEXT, recup_expira INTEGER, version INTEGER NOT NULL DEFAULT 0,
  rol TEXT NOT NULL DEFAULT 'recepcionista' CHECK (rol IN ('admin', 'recepcionista')));
CREATE TABLE IF NOT EXISTS cabanas (
  id INTEGER PRIMARY KEY, nombre TEXT UNIQUE NOT NULL,
  capacidad INTEGER NOT NULL CHECK (capacidad > 0),
  precio INTEGER NOT NULL CHECK (precio > 0),
  ubicacion TEXT NOT NULL DEFAULT '', habitaciones INTEGER NOT NULL DEFAULT 0,
  banos INTEGER NOT NULL DEFAULT 0, servicios TEXT NOT NULL DEFAULT '',
  descripcion TEXT NOT NULL DEFAULT '', numero INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS reservas (
  id INTEGER PRIMARY KEY,
  cabana_id INTEGER NOT NULL REFERENCES cabanas(id),
  huesped TEXT NOT NULL, telefono TEXT NOT NULL, personas INTEGER NOT NULL,
  correo TEXT NOT NULL DEFAULT '',
  entrada TEXT NOT NULL, salida TEXT NOT NULL, total INTEGER NOT NULL,
  CHECK (salida > entrada));
"""


# (número, capacidad, precio por noche). Precios de ejemplo: el administrador puede editarlos
CABANAS_INICIALES = [(1, 1, 25000), (2, 2, 25000), (3, 3, 25000), (4, 4, 25000),
                     (5, 1, 25000), (6, 2, 25000), (7, 3, 25000), (8, 4, 25000)]


def cargar_cabanas_iniciales(ruta_db):
    """Agrega una sola vez las cabañas que falten, sin modificar las existentes."""
    conexion = sqlite3.connect(ruta_db)
    try:
        with conexion:
            if conexion.execute("PRAGMA user_version").fetchone()[0] < 1:
                conexion.executemany(
                    "INSERT OR IGNORE INTO cabanas (nombre, numero, capacidad, precio) "
                    "VALUES (?, ?, ?, ?)",
                    [(f"Cabaña N{n}", n, c, p) for n, c, p in CABANAS_INICIALES])
                conexion.execute("PRAGMA user_version = 1")
            if conexion.execute("PRAGMA user_version").fetchone()[0] < 2:
                # Una sola vez: N1 a N8 pasan a admitir hasta 8 personas
                conexion.execute("UPDATE cabanas SET capacidad = 8 "
                                 "WHERE numero BETWEEN 1 AND 8 AND capacidad < 8")
                conexion.execute("PRAGMA user_version = 2")
            if conexion.execute("PRAGMA user_version").fetchone()[0] < 3:
                # Una sola vez: todas toman el precio de N1 (las reservas guardadas no cambian)
                conexion.execute(
                    "UPDATE cabanas SET precio = (SELECT precio FROM cabanas WHERE numero = 1) "
                    "WHERE EXISTS (SELECT 1 FROM cabanas WHERE numero = 1)")
                conexion.execute("PRAGMA user_version = 3")
    finally:
        conexion.close()


class ErrorDatos(Exception):
    pass


def normalizar_correo(valor):
    """Devuelve el correo en minúsculas, o None si el formato no es válido."""
    valor = valor.strip().lower()
    valido = len(valor) <= 120 and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", valor)
    return valor if valido else None


def normalizar_telefono(valor):
    """Deja el teléfono como +56912345678, o None si no es válido."""
    valor = valor.strip()
    if not re.fullmatch(r"\+?[0-9 ]{8,20}", valor):
        return None
    digitos = re.sub(r"[^0-9]", "", valor)
    if len(digitos) == 9 and digitos.startswith("9"):
        digitos = "56" + digitos  # celular chileno escrito sin +56
    return "+" + digitos if 8 <= len(digitos) <= 15 else None


def resumir_codigo(codigo):
    """En la base solo se guarda el hash del código de recuperación."""
    return hashlib.sha256(codigo.strip().lower().encode()).hexdigest()


def validar_clave(clave):
    if not 10 <= len(clave) <= 128 or not clave.strip():
        raise ErrorDatos("La contraseña debe tener entre 10 y 128 caracteres")


def cargar_clave_secreta():
    """Usa SECRET_KEY del entorno; si no existe, genera una temporal."""
    return os.environ.get("SECRET_KEY") or secrets.token_hex(32)


def cargar_codigo_registro(ruta):
    """Lee el código para crear cuentas; si no existe, genera uno aleatorio."""
    try:
        with open(ruta, encoding="utf-8") as archivo:
            codigo = archivo.read().strip()
    except FileNotFoundError:
        codigo = ""
    if not codigo:
        codigo = secrets.token_hex(5)
        with open(ruta, "w", encoding="utf-8") as archivo:
            archivo.write(codigo)
    return codigo


def create_app(ruta_db=None):
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    app.config.update(
        SECRET_KEY=cargar_clave_secreta(),
        DB=ruta_db or os.path.join(BASE, "cabanas.db"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_SECURE=os.environ.get("HTTPS") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),
        MAX_CONTENT_LENGTH=16 * 1024,
    )
    intentos = {}  # ip -> instantes de logins fallidos
    intentos_registro = {}  # ip -> instantes de códigos incorrectos
    ruta_codigo = os.path.join(os.path.dirname(os.path.abspath(app.config["DB"])),
                               "codigo_registro.txt")
    codigo_registro = cargar_codigo_registro(ruta_codigo)
    hash_falso = generate_password_hash(secrets.token_hex(16))

    def db():
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DB"], isolation_level=None)
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON")
        return g.db

    @app.teardown_appcontext
    def cerrar(_):
        conexion = g.pop("db", None)
        if conexion:
            conexion.close()

    with app.app_context():
        db().executescript(SCHEMA)
        # Actualiza bases de datos creadas antes de agregar el correo
        columnas = [f["name"] for f in db().execute("PRAGMA table_info(reservas)")]
        if "correo" not in columnas:
            db().execute("ALTER TABLE reservas ADD COLUMN correo TEXT NOT NULL DEFAULT ''")
        existentes = [f["name"] for f in db().execute("PRAGMA table_info(cabanas)")]
        for columna, tipo, inicial in (("ubicacion", "TEXT", "''"), ("habitaciones", "INTEGER", "0"),
                                       ("banos", "INTEGER", "0"), ("servicios", "TEXT", "''"),
                                       ("descripcion", "TEXT", "''"), ("numero", "INTEGER", "0")):
            if columna not in existentes:
                db().execute(f"ALTER TABLE cabanas ADD COLUMN {columna} {tipo} "
                             f"NOT NULL DEFAULT {inicial}")
        # El número no se repite (0 = cabaña antigua que aún no tiene número)
        db().execute("CREATE UNIQUE INDEX IF NOT EXISTS cabanas_numero "
                     "ON cabanas(numero) WHERE numero > 0")
        columnas = [f["name"] for f in db().execute("PRAGMA table_info(usuarios)")]
        for columna in ("correo", "telefono"):
            if columna not in columnas:
                db().execute(f"ALTER TABLE usuarios ADD COLUMN {columna} TEXT")
            db().execute(f"CREATE UNIQUE INDEX IF NOT EXISTS usuarios_{columna} "
                         f"ON usuarios({columna})")
        if "rol" not in columnas:
            db().execute("ALTER TABLE usuarios ADD COLUMN rol TEXT NOT NULL "
                         "DEFAULT 'recepcionista' CHECK (rol IN ('admin', 'recepcionista'))")
        for columna, tipo in (("recup_hash", "TEXT"), ("recup_expira", "INTEGER"),
                              ("version", "INTEGER NOT NULL DEFAULT 0")):
            if columna not in columnas:
                db().execute(f"ALTER TABLE usuarios ADD COLUMN {columna} {tipo}")
        # Si no hay administrador, la cuenta más antigua pasa a serlo
        db().execute("UPDATE usuarios SET rol = 'admin' WHERE id = (SELECT MIN(id) FROM usuarios) "
                     "AND NOT EXISTS (SELECT 1 FROM usuarios WHERE rol = 'admin')")

    @app.after_request
    def cabeceras(r):
        r.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["X-Frame-Options"] = "DENY"
        r.headers["Referrer-Policy"] = "no-referrer"
        if request.path.startswith("/api/"):
            r.headers["Cache-Control"] = "no-store"
        return r

    def protegido(f):
        @wraps(f)
        def envoltura(*a, **kw):
            if "uid" not in session:
                return jsonify(error="Debes iniciar sesión"), 401
            # El rol se lee de la base en cada petición: los cambios aplican de inmediato
            g.usuario = db().execute("SELECT id, usuario, rol, version FROM usuarios WHERE id = ?",
                                     (session["uid"],)).fetchone()
            if not g.usuario or g.usuario["version"] != session.get("version", 0):
                session.clear()
                return jsonify(error="Debes iniciar sesión"), 401
            if request.method != "GET":
                enviado = request.headers.get("X-CSRF-Token", "")
                if not secrets.compare_digest(enviado.encode(), session["csrf"].encode()):
                    return jsonify(error="Token CSRF inválido"), 403
            return f(*a, **kw)
        return envoltura

    def solo_admin(f):
        @wraps(f)
        def envoltura(*a, **kw):
            if g.usuario["rol"] != "admin":
                return jsonify(error="Solo el administrador puede hacer esto"), 403
            return f(*a, **kw)
        return envoltura

    @app.errorhandler(ErrorDatos)
    def datos_invalidos(e):
        return jsonify(error=str(e)), 400

    def cuerpo():
        datos = request.get_json(silent=True)
        if not isinstance(datos, dict):
            raise ErrorDatos("Se esperaba un JSON válido")
        return datos

    def texto(d, campo, maximo=80):
        v = d.get(campo)
        if not isinstance(v, str) or not 0 < len(v.strip()) <= maximo:
            raise ErrorDatos(f"Campo '{campo}' inválido")
        return v.strip()

    def entero(d, campo, minimo, maximo):
        v = d.get(campo)
        if type(v) is not int or not minimo <= v <= maximo:
            raise ErrorDatos(f"Campo '{campo}' debe estar entre {minimo} y {maximo}")
        return v

    def fecha(d, campo):
        v = texto(d, campo, 10)
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                raise ValueError
            return date.fromisoformat(v)
        except ValueError:
            raise ErrorDatos(f"Fecha '{campo}' inválida")

    @app.get("/")
    def inicio():
        return app.send_static_file("index.html")

    def buscar_usuario(identificador):
        """El identificador puede ser un correo, un teléfono o el nombre de usuario."""
        fila = db().execute(
            "SELECT * FROM usuarios WHERE correo = ? OR telefono = ?",
            (normalizar_correo(identificador), normalizar_telefono(identificador))).fetchone()
        return fila or db().execute(
            "SELECT * FROM usuarios WHERE usuario = ?", (identificador,)).fetchone()

    def crear_codigo_recuperacion(uid):
        """Código aleatorio de un solo uso, válido 15 minutos. Reemplaza al anterior."""
        codigo = secrets.token_hex(8)
        db().execute("UPDATE usuarios SET recup_hash = ?, recup_expira = ? WHERE id = ?",
                     (resumir_codigo(codigo), int(time.time()) + 900, uid))
        return codigo

    intentos_recuperar = {}  # ip -> instantes de recuperaciones fallidas

    @app.post("/api/recuperar")
    def recuperar():
        ip, ahora = request.remote_addr, time.time()
        recientes = [t for t in intentos_recuperar.get(ip, []) if ahora - t < 300]
        if len(recientes) >= 5:
            return jsonify(error="Demasiados intentos. Espera 5 minutos"), 429
        d = cuerpo()
        identificador, codigo = texto(d, "usuario", 120), texto(d, "codigo", 64)
        texto(d, "clave", 128)
        validar_clave(d["clave"])
        nuevo_hash = generate_password_hash(d["clave"])
        fila = buscar_usuario(identificador)
        # Una sola sentencia: el código no puede usarse dos veces
        cambiado = fila and db().execute(
            "UPDATE usuarios SET clave_hash = ?, recup_hash = NULL, recup_expira = NULL, "
            "version = version + 1 WHERE id = ? AND recup_hash = ? AND recup_expira > ?",
            (nuevo_hash, fila["id"], resumir_codigo(codigo), int(ahora))).rowcount
        if not cambiado:
            intentos_recuperar[ip] = recientes + [ahora]
            return jsonify(error="Datos o código incorrectos, o el código venció"), 400
        intentos.pop(ip, None)  # quita el bloqueo por intentos de login
        session.clear()
        return jsonify(mensaje="Contraseña actualizada")

    @app.post("/api/usuarios/<int:uid>/recuperacion")
    @protegido
    @solo_admin
    def generar_recuperacion(uid):
        if not db().execute("SELECT 1 FROM usuarios WHERE id = ?", (uid,)).fetchone():
            return jsonify(error="No existe"), 404
        return jsonify(codigo=crear_codigo_recuperacion(uid)), 201

    @app.post("/api/login")
    def login():
        ip, ahora = request.remote_addr, time.time()
        recientes = [t for t in intentos.get(ip, []) if ahora - t < 300]
        if len(recientes) >= 5:
            return jsonify(error="Demasiados intentos. Espera 5 minutos"), 429
        d = cuerpo()
        identificador, clave = texto(d, "usuario", 120), texto(d, "clave", 128)
        clave = d["clave"]  # la contraseña se compara sin recortar
        fila = buscar_usuario(identificador)
        correcta = check_password_hash(fila["clave_hash"] if fila else hash_falso, clave)
        if not fila or not correcta:
            intentos[ip] = recientes + [ahora]
            return jsonify(error="Datos de acceso incorrectos"), 401
        intentos.pop(ip, None)
        session.clear()
        session.permanent = True
        usuario = fila["usuario"]
        session.update(uid=fila["id"], usuario=usuario, version=fila["version"],
                       csrf=secrets.token_hex(32))
        return jsonify(usuario=usuario, rol=fila["rol"], csrf=session["csrf"])

    def guardar_usuario(usuario, correo, telefono, clave):
        """Valida y guarda una cuenta. La usan la página y la consola."""
        if not re.fullmatch(r"(?=.*[A-Za-z])[A-Za-z0-9_.-]{1,40}", usuario):
            raise ErrorDatos("El usuario debe tener alguna letra y solo letras sin tilde, números, _ . -")
        correo, telefono = normalizar_correo(correo), normalizar_telefono(telefono)
        if not correo:
            raise ErrorDatos("Correo electrónico inválido")
        if not telefono:
            raise ErrorDatos("Teléfono inválido")
        validar_clave(clave)
        if db().execute("SELECT 1 FROM usuarios WHERE lower(usuario) = lower(?) "
                        "OR correo = ? OR telefono = ?", (usuario, correo, telefono)).fetchone():
            raise ErrorDatos("El usuario, correo o teléfono ya está registrado")
        try:
            db().execute(
                # La primera cuenta es administrador; las siguientes, recepcionistas
                "INSERT INTO usuarios (usuario, clave_hash, correo, telefono, version, rol) "
                "VALUES (?, ?, ?, ?, ?, CASE WHEN EXISTS (SELECT 1 FROM usuarios WHERE rol = 'admin') "
                "THEN 'recepcionista' ELSE 'admin' END)",
                (usuario, generate_password_hash(clave), correo, telefono,
                 secrets.randbelow(2**31)))
        except sqlite3.IntegrityError:
            raise ErrorDatos("El usuario, correo o teléfono ya está registrado")

    @app.post("/api/registro")
    def registro():
        ip, ahora = request.remote_addr, time.time()
        recientes = [t for t in intentos_registro.get(ip, []) if ahora - t < 300]
        if len(recientes) >= 5:
            return jsonify(error="Demasiados intentos. Espera 5 minutos"), 429
        d = cuerpo()
        codigo = texto(d, "codigo", 64)
        if not secrets.compare_digest(codigo.encode(), codigo_registro.encode()):
            intentos_registro[ip] = recientes + [ahora]
            return jsonify(error="Código de registro incorrecto"), 403
        usuario = texto(d, "usuario", 40)
        correo, telefono = texto(d, "correo", 120), texto(d, "telefono", 20)
        texto(d, "clave", 128)
        guardar_usuario(usuario, correo, telefono, d["clave"])
        return jsonify(mensaje="Cuenta creada"), 201

    @app.get("/api/sesion")
    @protegido
    def sesion_actual():
        return jsonify(id=g.usuario["id"], usuario=g.usuario["usuario"], rol=g.usuario["rol"], csrf=session["csrf"])

    @app.post("/api/logout")
    @protegido
    def logout():
        # Una copia de la cookie deja de servir después de cerrar sesión
        db().execute("UPDATE usuarios SET version = version + 1 WHERE id = ?", (g.usuario["id"],))
        session.clear()
        return "", 204

    @app.get("/api/cabanas")
    @protegido
    def listar_cabanas():
        return jsonify([dict(f) for f in db().execute("SELECT * FROM cabanas ORDER BY numero, nombre")])

    def opcional(d, campo, maximo):
        v = d.get(campo, "")
        if not isinstance(v, str) or len(v.strip()) > maximo:
            raise ErrorDatos(f"Campo '{campo}' inválido")
        return v.strip()

    def datos_cabana():
        d = cuerpo()
        numero = entero(d, "numero", 1, 999)
        # El nombre se genera a partir del número
        return (f"Cabaña N{numero}", entero(d, "capacidad", 1, 30),
                entero(d, "precio", 1, 10_000_000), texto(d, "ubicacion", 100),
                entero(d, "habitaciones", 1, 20), entero(d, "banos", 1, 20),
                opcional(d, "servicios", 200), opcional(d, "descripcion", 300),
                numero)

    @app.post("/api/cabanas")
    @protegido
    @solo_admin
    def crear_cabana():
        try:
            cur = db().execute(
                "INSERT INTO cabanas (nombre, capacidad, precio, ubicacion, habitaciones, banos, "
                "servicios, descripcion, numero) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", datos_cabana())
        except sqlite3.IntegrityError:
            return jsonify(error="Ya existe una cabaña con ese número"), 409
        return jsonify(id=cur.lastrowid), 201

    @app.put("/api/cabanas/<int:cid>")
    @protegido
    @solo_admin
    def editar_cabana(cid):
        try:
            cur = db().execute(
                "UPDATE cabanas SET nombre = ?, capacidad = ?, precio = ?, ubicacion = ?, "
                "habitaciones = ?, banos = ?, servicios = ?, descripcion = ?, numero = ? WHERE id = ?",
                (*datos_cabana(), cid))
        except sqlite3.IntegrityError:
            return jsonify(error="Ya existe una cabaña con ese número"), 409
        return ("", 204) if cur.rowcount else (jsonify(error="No existe"), 404)

    @app.get("/api/reservas")
    @protegido
    def listar_reservas():
        filas = db().execute(
            "SELECT r.*, c.nombre AS cabana, c.numero FROM reservas r "
            "JOIN cabanas c ON c.id = r.cabana_id ORDER BY r.entrada")
        return jsonify([dict(f) for f in filas])

    @app.post("/api/reservas")
    @protegido
    def crear_reserva():
        d = cuerpo()
        cabana_id = entero(d, "cabana_id", 1, 10**9)
        huesped, telefono = texto(d, "huesped"), texto(d, "telefono", 20)
        if not re.fullmatch(r"\+?[0-9 ]{8,20}", telefono):
            raise ErrorDatos("Teléfono inválido")
        correo = texto(d, "correo", 120).lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", correo):
            raise ErrorDatos("Correo electrónico inválido")
        personas = entero(d, "personas", 1, 30)
        entrada, salida = fecha(d, "entrada"), fecha(d, "salida")
        if entrada < date.today():
            raise ErrorDatos("La entrada no puede ser una fecha pasada")
        if not 0 < (salida - entrada).days <= 90:
            raise ErrorDatos("La salida debe ser entre 1 y 90 noches después de la entrada")

        conexion = db()
        # BEGIN IMMEDIATE bloquea otras escrituras: evita la sobreventa simultánea
        conexion.execute("BEGIN IMMEDIATE")
        try:
            cabana = conexion.execute(
                "SELECT * FROM cabanas WHERE id = ?", (cabana_id,)).fetchone()
            if not cabana:
                return jsonify(error="La cabaña no existe"), 404
            if personas > cabana["capacidad"]:
                raise ErrorDatos("Se supera la capacidad de la cabaña")
            choque = conexion.execute(
                "SELECT 1 FROM reservas WHERE cabana_id = ? AND entrada < ? AND salida > ?",
                (cabana_id, salida.isoformat(), entrada.isoformat())).fetchone()
            if choque:
                return jsonify(error="La cabaña ya está reservada en esas fechas"), 409
            total = cabana["precio"] * (salida - entrada).days
            cur = conexion.execute(
                "INSERT INTO reservas (cabana_id, huesped, telefono, correo, personas, entrada, salida, total) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (cabana_id, huesped, telefono, correo, personas,
                 entrada.isoformat(), salida.isoformat(), total))
            conexion.execute("COMMIT")
            return jsonify(id=cur.lastrowid, total=total), 201
        finally:
            if conexion.in_transaction:
                conexion.execute("ROLLBACK")

    @app.delete("/api/reservas/<int:rid>")
    @protegido
    @solo_admin
    def anular_reserva(rid):
        cur = db().execute("DELETE FROM reservas WHERE id = ?", (rid,))
        return ("", 204) if cur.rowcount else (jsonify(error="No existe"), 404)

    @app.get("/api/usuarios")
    @protegido
    @solo_admin
    def listar_usuarios():
        filas = db().execute(
            "SELECT id, usuario, correo, telefono, rol FROM usuarios ORDER BY usuario")
        return jsonify([dict(f) for f in filas])

    @app.put("/api/usuarios/<int:uid>/rol")
    @protegido
    @solo_admin
    def cambiar_rol(uid):
        rol = cuerpo().get("rol")
        if rol not in ("admin", "recepcionista"):
            raise ErrorDatos("Rol inválido")
        if not db().execute("SELECT 1 FROM usuarios WHERE id = ?", (uid,)).fetchone():
            return jsonify(error="No existe"), 404
        # Una sola sentencia: nunca se puede quedar sin administradores
        cur = db().execute(
            "UPDATE usuarios SET rol = ? WHERE id = ? AND (? = 'admin' OR rol != 'admin' "
            "OR (SELECT COUNT(*) FROM usuarios WHERE rol = 'admin') > 1)", (rol, uid, rol))
        if not cur.rowcount:
            return jsonify(error="Debe quedar al menos un administrador"), 409
        return "", 204

    @app.cli.command("generar-codigo")
    def generar_codigo():
        """Crea un código de recuperación desde el computador donde está la app."""
        fila = buscar_usuario(input("Usuario, correo o teléfono: ").strip())
        if not fila:
            raise SystemExit("No existe una cuenta con esos datos")
        codigo = crear_codigo_recuperacion(fila["id"])
        print(f"Usuario: {fila['usuario']} ({fila['rol']})")
        print(f"Código de recuperación (dura 15 minutos, un solo uso): {codigo}")

    @app.delete("/api/usuarios/<int:uid>")
    @protegido
    @solo_admin
    def eliminar_usuario(uid):
        if uid == g.usuario["id"]:
            return jsonify(error="No puedes eliminar tu propia cuenta"), 409
        # Se exige que quien elimina siga siendo administrador: siempre queda al menos uno
        cur = db().execute(
            "DELETE FROM usuarios WHERE id = ? AND EXISTS "
            "(SELECT 1 FROM usuarios WHERE id = ? AND rol = 'admin')", (uid, g.usuario["id"]))
        return ("", 204) if cur.rowcount else (jsonify(error="No existe"), 404)

    def pedir_contacto():
        correo = normalizar_correo(input("Correo electrónico: "))
        telefono = normalizar_telefono(input("Teléfono (ej. +56 9 1234 5678): "))
        if not correo or not telefono:
            raise SystemExit("Correo o teléfono no válidos")
        return correo, telefono

    @app.cli.command("crear-usuario")
    def crear_usuario():
        """Crea un usuario desde la consola (el primero es administrador)."""
        import getpass
        usuario = input("Usuario: ").strip()
        correo = input("Correo electrónico: ")
        telefono = input("Teléfono (ej. +56 9 1234 5678): ")
        clave = getpass.getpass("Contraseña (mínimo 10 caracteres): ")
        try:
            guardar_usuario(usuario, correo, telefono, clave)
        except ErrorDatos as e:
            raise SystemExit(str(e))
        print("Usuario creado")

    @app.cli.command("agregar-contacto")
    def agregar_contacto():
        """Agrega o cambia el correo y teléfono de un usuario existente."""
        usuario = input("Usuario existente: ").strip()
        if not db().execute("SELECT 1 FROM usuarios WHERE usuario = ?", (usuario,)).fetchone():
            raise SystemExit("Ese usuario no existe")
        correo, telefono = pedir_contacto()
        try:
            db().execute("UPDATE usuarios SET correo = ?, telefono = ? WHERE usuario = ?",
                         (correo, telefono, usuario))
        except sqlite3.IntegrityError:
            raise SystemExit("El correo o teléfono ya está registrado")
        print("Contacto guardado")

    return app


if __name__ == "__main__":
    aplicacion = create_app()
    cargar_cabanas_iniciales(aplicacion.config["DB"])
    # La cabecera "Server" no revela las versiones de Werkzeug ni de Python
    WSGIRequestHandler.version_string = lambda self: "LitoralStay"
    aplicacion.run(host="127.0.0.1", port=5000, debug=False)
