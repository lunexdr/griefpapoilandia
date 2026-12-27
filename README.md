# Servidor de Gun Sandbox · 2.6

Servidor para cuentas, perfiles, amistades, notificaciones, búsqueda de rival y duelos 1v1. Usar este repositorio no activa ningún servicio por sí solo. Clientes 2.2 a 2.6 (protocolo 3). Para el panel de administración se requiere la versión 2.6. Python 3.11 o posterior. Un proceso, una instancia. Se usa SQLite para desarrollo local y PostgreSQL de Neon para la nube. El servidor no incluye cuentas ni credenciales.

## Prueba local en ordenador
1. Abre una terminal en la raíz de este repositorio.
2. Crea el entorno: `python3 -m venv .venv`.
3. Actívalo: `source .venv/bin/activate` en macOS/Linux. En Windows, usa `.venv\Scripts\activate.bat` en CMD. Si no tienes python3 en Windows usa py.
4. Instala la dependencia: `python -m pip install -r requirements.txt`.
5. Ejecuta `python servidor.py`. No cierres la terminal. Escucha solo en 127.0.0.1:8787 y crea la base en ~/.gun_sandbox/cuentas.sqlite3.
6. En el mismo ordenador abre el proyecto en Godot 4.8 y ejecútalo en depuración. Inicia dos instancias y registra dos nombres distintos. No hay que cambiar project.godot para esta prueba. Si la red falla, comprueba que el servidor sigue abierto y que el puerto no esté ocupado.
7. Para probar el servidor de forma aislada, ejecuta `python -m unittest discover -s pruebas -v` en la carpeta servidor. Las pruebas normales usan SQLite temporal. Las pruebas opcionales de PostgreSQL requieren GS_TEST_PG con un servidor local de pruebas desechable. Nunca apuntes las pruebas a producción.

## Nube: Neon y Render
1. Crea un proyecto independiente de Neon en el plan gratuito, vacío, con una base de datos para el juego. Si ya tienes cuentas en SQLite, no las borres: no se migran automáticamente.
2. En Render crea un servicio web desde la raíz del repositorio con la plantilla render.yaml. Revisa que el servicio sea gratuito, sin disco ni recursos de pago, antes de confirmar. Para configurar el servicio manualmente, usa una sola instancia Python, instalación con `python -m pip install -r requirements.txt`, inicio con `python nube.py` y comprobación de salud en /salud.
3. Desde Neon copia la cadena de conexión PostgreSQL **directa** a la variable privada DATABASE_URL del servicio en Render. No la incluyas en GitHub, el ZIP, el juego, capturas o mensajes. El código exige TLS con comprobación del servidor. Al arrancar se crean las tablas que faltan. Si la conexión no funciona, no se sustituye por una base temporal.
4. Comprueba que la URL HTTPS pública del servicio, terminada en /salud, devuelva «Gun Sandbox: OK». En Godot, usa la dirección pública del servicio con el formato `wss://nombre-del-servicio.onrender.com/juego`, no la de Neon. Para una prueba en depuración: Iniciar sesión → Servidor → Guardar. Antes de distribuir, configura red/servidor en la sección [gun_sandbox] de project.godot con la URL real. Así los jugadores no necesitan configurar nada.
5. Comprueba registro, acceso, amistades y un duelo con dos cuentas de prueba. Reinicia el servicio sin duelos activos y comprueba que los datos sigan ahí. Las cuentas se guardan en Neon, pero la sesión y la partida en curso no sobreviven a un reinicio. El cliente espera hasta dos minutos para abrir la conexión segura. El plan gratuito puede suspender el proceso; comprueba los límites de ambos servicios antes de la publicación.
6. Para actualizar, revisa la configuración, conserva la misma base de datos y despliega el nuevo código sin duelos activos. La plantilla desactiva el despliegue automático. Para tu propio alojamiento, consulta Caddyfile.ejemplo y asegúrate de que el proxy acepte WebSockets y sirva HTTPS con un certificado válido.

## Administración del juego
El servicio admite un único ID de cuenta autorizado mediante la variable privada GS_ADMIN_ID. Configúrala en el alojamiento, no en el cliente. Si falta, no hay administrador. El rol no se asigna por nombre ni se hereda al borrar y registrar otra cuenta. Los poderes solo se aceptan en partidas con la cuenta administradora autenticada. Todos esos duelos son sin estadísticas para ambos participantes, incluso si el administrador no activa ningún poder. El rival recibe un aviso y puede retirarse. La edición 2.6 muestra el aviso permanente y el control para salir. Las versiones anteriores muestran un nombre de rival informativo.

## Operación y privacidad
- Protege las copias de seguridad. Para SQLite usa la copia en línea; para Neon revisa el periodo de restauración disponible. No compartas la base ni los archivos de registro. Usa contraseñas únicas. Se almacenan sal y derivado scrypt, no contraseñas en texto plano. No se almacena una sesión en el dispositivo. Una cuenta solo admite una conexión activa.
- La base contiene nombres públicos, resultados, solicitudes, amistades, bloqueos, denuncias y datos de autenticación. El borrado de la cuenta elimina estas relaciones. Define plazos de retención y borrado de las copias de seguridad. No registres el contenido de los mensajes.
- El límite de intentos por dirección es básico. Si el proxy corre en la misma máquina, todas las conexiones del proxy pueden compartir su límite. Implementa límites por IP y protección de tráfico en el proxy antes de abrir al público. No confíes en cabeceras reenviadas por el cliente.
- Revisa las denuncias (tabla reports) y los nombres, establece normas y un contacto de soporte. No hay panel de moderación ni filtrado automático. El servidor controla posiciones, vida, armas, disparos y marcador; eso no impide que un cliente modificado automatice la puntería.
- Esta edición está diseñada para un grupo pequeño. Realiza pruebas de carga y seguridad antes de publicar.
