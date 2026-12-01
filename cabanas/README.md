# Litoral Stay

Frontend: HTML, CSS y JavaScript. Backend: Python (Flask). Base de datos: SQLite.

## Cómo ejecutarlo (requiere Python 3.10 o superior)
Abre una terminal en esta carpeta:

    python -m pip install -r requirements.txt
    python app.py

Luego abre http://127.0.0.1:5000. Usa el botón "Crear cuenta".
En Mac o Linux puede que debas usar `python3`.

## Registro de cuentas
Para crear una cuenta se pide un código. La app lo genera al iniciar y lo guarda en el archivo
`codigo_registro.txt`, en la misma carpeta. Compártelo solo con personas de confianza:
las cuentas nuevas son recepcionistas y pueden ver todas las reservas.
Para cambiarlo, edita el archivo (usa un valor largo y difícil de adivinar) y reinicia la app.
No lo publiques ni lo subas a un repositorio.

## Roles
| Acción | Administrador | Recepcionista |
|---|---|---|
| Ver cabañas y reservas | Sí | Sí |
| Crear reservas | Sí | Sí |
| Anular reservas | Sí | No |
| Agregar y editar cabañas | Sí | No |
| Eliminar cuentas de otros | Sí | No |
| Ver usuarios y cambiar roles | Sí | No |

La primera cuenta creada es administrador y las siguientes son recepcionistas. Al actualizar una base
de datos sin roles, la cuenta más antigua queda como administrador. Siempre debe quedar al menos uno.
Los permisos se comprueban en el servidor.

## Cabañas y cuentas
La primera vez que ejecutas `python app.py` se agregan las cabañas N1 a N8 que falten, y se deja la capacidad
de N1 a N8 en 1 a 8 personas (una sola vez; después el administrador puede editarla). Una sola vez, todas las cabañas toman el precio de N1;
después el administrador puede editarlo. Revisa que sea el precio real.
Cada cabaña se muestra como "Cabaña N1" según su número (único, asignado por el administrador). Tiene capacidad, precio, ubicación, habitaciones, baños, servicios y descripción.
Para completar una existente, elígela en "Agregar o editar". Cambiar el precio no modifica el total de
las reservas ya creadas. Eliminar una cuenta no borra cabañas ni reservas, y no se puede eliminar la propia.

## Inicio de sesión
Se puede entrar con usuario, correo o teléfono, más la contraseña. No se envían correos ni SMS,
por lo que no se verifica que el correo o teléfono pertenezcan a la persona.

Si tu usuario se creó con una versión anterior, agrega sus datos una vez:

    python -m flask --app app agregar-contacto

## Recuperar la contraseña
No se envían correos ni SMS. Se usa un código de un solo uso que dura 15 minutos:

1. Obtén el código. Un administrador lo genera en "Usuarios y roles". Si el administrador no puede
   entrar, ejecuta en la carpeta de la app: `python -m flask --app app generar-codigo`
2. En la página elige "¿Olvidaste tu contraseña?" e ingresa tus datos, el código y la nueva contraseña.

El código se guarda como hash y al cambiar la contraseña se cierran las sesiones abiertas de esa cuenta.
El administrador debe verificar la identidad de la persona antes de entregarle un código.

## Funciones
Inicio de sesión, registro de cabañas, reservas con cálculo del total, control de sobreventa y anulación.

## Seguridad incluida
- Contraseñas guardadas con hash
- Consultas SQL parametrizadas (inyección SQL)
- textContent y Content-Security-Policy (XSS)
- Token CSRF y cookie HttpOnly / SameSite
- Bloqueo temporal tras 5 intentos de login fallidos (en memoria, por IP)
- Validación de datos en el servidor
- Transacción que impide reservas simultáneas sobre las mismas fechas

## Revisión con OWASP ZAP
- El servidor no muestra las versiones de Werkzeug ni de Python en la cabecera `Server`.
- Los formularios usan `method="post"`, para que sus datos no queden en la URL si falla JavaScript.
- Además (revisión propia, no es una alerta de ZAP): cerrar sesión invalida la cookie en el servidor
  y cierra las sesiones de esa cuenta en todos los dispositivos.

Un escaneo automático no demuestra que la aplicación esté libre de vulnerabilidades.

## Antes de publicar en internet
`python app.py` es solo para uso local. En la nube usa un servidor WSGI (ej. gunicorn "app:create_app()"),
HTTPS, y las variables SECRET_KEY (valor largo, aleatorio y fijo) y HTTPS=1.
Detrás de un proxy hay que configurar la IP real del cliente.
Sin SECRET_KEY, las sesiones se cierran al reiniciar.
