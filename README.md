# Servidor de Gun Sandbox 2.3
Este repositorio contiene únicamente el servidor. El proceso ofrece cuentas, perfiles, amistades, notificaciones del juego, búsqueda de rival y duelos 1v1. Al copiarlo en GitHub no se inicia ningún servicio.

El protocolo 3 requiere clientes 2.2 o 2.3. Para actualizar una instalación, sustituye el código de la carpeta servidor sin tocar la base de datos y reinicia cuando no haya duelos activos.
Requisitos: Python 3.11 o superior, acceso a la instalación de dependencias y una carpeta de datos persistente. El servidor usa un solo proceso, WebSockets y SQLite. No se incluye una base con usuarios ni credenciales.

## Prueba local en ordenador
1. Abre una terminal en la raíz de este repositorio.
2. Crea el entorno: `python3 -m venv .venv`.
3. Actívalo: `source .venv/bin/activate` en macOS/Linux. En Windows, usa `.venv\Scripts\activate.bat` en CMD. Si no tienes python3 en Windows usa py.
4. Instala la dependencia: `python -m pip install -r requirements.txt`.
5. Ejecuta `python servidor.py`. No cierres la terminal. Escucha solo en 127.0.0.1:8787 y crea la base en ~/.gun_sandbox/cuentas.sqlite3.
6. En el mismo ordenador abre el proyecto en Godot 4.8 y ejecútalo en depuración. Inicia dos instancias y registra dos nombres distintos. No hay que cambiar project.godot para esta prueba. Si la red falla, comprueba que el servidor sigue abierto y que el puerto no esté ocupado.
7. Para probar el servidor de forma aislada, ejecuta `python -m unittest discover -s pruebas -v` en la carpeta servidor. Estas pruebas usan una base temporal, no tus cuentas.

## Alojamiento con HTTPS y WebSockets gestionados
Para una prueba por Internet, usa un proveedor con un proceso Python y un disco persistente. No hay ningún servicio creado por este ZIP.
1. Usa el código de este repositorio. No incluyas bases de datos, archivos de configuración privados ni contraseñas. El archivo render.yaml describe una opción de pago. No crea un servicio al subirlo a GitHub.
2. Configura una única instancia con Python 3.11 o superior, instalación con `python -m pip install -r requirements.txt` y arranque con `python nube.py`. El proceso lee PORT, usa /salud para comprobar el servicio y atiende WebSockets en / o /juego. La conexión al alojamiento debe usar TLS. La conexión directa por HTTP solo se usa para pruebas locales.
3. Configura un disco persistente en /var/data o cambia GS_DATA a la ruta de tu disco. Si GS_DATA no existe el servidor no arranca. Con Render se comprueba además que la ruta esté montada. No uses el espacio temporal para cuentas reales. El almacenamiento por sí solo no sustituye a las copias de seguridad.
4. En Render, revisa la plantilla render.yaml de la raíz del repositorio antes de aprobar un despliegue. Comprueba el precio del servicio y su disco. Usa el dominio que indique el proveedor, no la dirección de ejemplo del proyecto.
5. Conecta ambos dispositivos en una ejecución de prueba desde Iniciar sesión → Servidor, escribe la dirección wss:// del servicio y pulsa Guardar. Para la versión pública, configura la dirección fija en project.godot antes de exportar el juego. El jugador no tiene que escribir la dirección. Prueba el registro, las amistades, las notificaciones y un duelo con dos cuentas. Reinicia el servicio y comprueba los resultados.

## Uso desde dos iPhone con servidor propio
127.0.0.1 se refiere al propio dispositivo. Para jugar desde dos iPhone, aloja este proceso en un servidor de confianza y configura un dominio y una conexión cifrada. No expongas el puerto 8787 directamente.
1. En un servidor con Python, sigue los pasos 1 a 5. Usa un usuario sin privilegios y un gestor de servicios para reiniciar el proceso ante fallos. Mantén el directorio de datos fuera de la carpeta pública. Solo una instancia de servidor por base de datos.
2. Apunta el DNS de tu dominio al servidor. Configura un proxy con HTTPS y WebSocket, como Caddy, con un certificado válido. Usa Caddyfile.ejemplo y sustituye el dominio.
3. En project.godot, cambia el valor de red/servidor bajo [gun_sandbox] por `wss://juego.tudominio.com`, usando tu propio dominio. No uses esta dirección de ejemplo. Los dos clientes deben apuntar al mismo servidor.
4. Vuelve a importar y ejecutar el proyecto en ambos dispositivos. Para la versión de distribución se exige wss://. El juego rechaza conexiones sin cifrar fuera de pruebas locales.
5. Prueba con dos cuentas nuevas. Comprueba que se guardan las amistades y los resultados al reiniciar el servidor. El servidor no tiene recuperación de contraseñas, chat, notificaciones push del sistema ni partidas persistentes. Las notificaciones aparecen dentro del juego. Si se cierra una conexión, se cancela el duelo sin contar una ronda incompleta.

## Operación y privacidad
- Guarda copias de seguridad protegidas de SQLite, con el método de copia en línea de SQLite. No compartas la base ni los archivos de registro. Usa contraseñas únicas. Se almacenan sal y derivado scrypt, no contraseñas en texto plano. No se almacena una sesión en el dispositivo. Una cuenta solo admite una conexión activa.
- La base contiene nombres públicos, resultados, solicitudes, amistades, bloqueos, denuncias y datos de autenticación. El borrado de la cuenta elimina estas relaciones. Define plazos de retención y borrado de las copias de seguridad. No registres el contenido de los mensajes.
- El límite de intentos por dirección es básico. Si el proxy corre en la misma máquina, todas las conexiones del proxy pueden compartir su límite. Implementa límites por IP y protección de tráfico en el proxy antes de abrir al público. No confíes en cabeceras reenviadas por el cliente.
- Revisa las denuncias (tabla reports) y los nombres, establece normas y un contacto de soporte. No hay panel de moderación ni filtrado automático. El servidor controla posiciones, vida, armas, disparos y marcador; eso no impide que un cliente modificado automatice la puntería.
- Esta edición está diseñada para un grupo pequeño. Realiza pruebas de carga y seguridad antes de publicar.
