# CLAUDE.md — Backend

Guía del backend para Claude Code (y humanos). Resume **qué es, cómo está armado y las
convenciones**, para no re-derivarlas en cada sesión.

## Qué es

API de **autenticación** en **FastAPI** para el dashboard interno (SPA en `../3D`). Usa
**sesión simple con cookie `HttpOnly`** persistida en Postgres: **sin JWT, sin tokens en el
front, sin localStorage**. Pensada para pocos usuarios internos que casi no consumen el
backend tras el login.

> Decisión clave: se eligió sesión-por-cookie en vez de JWT por revocación inmediata (logout
> real del lado servidor) y por no exponer el token al JS. JWT solo conviene a escala /
> multi-servicio. Ver el porqué en `PROYECTO-BACKEND.md`.

## Stack

- **FastAPI** + **Uvicorn** (ASGI)
- **SQLAlchemy 2.0** (sync, typed `Mapped[...]`) + **Alembic** (migraciones) + **PostgreSQL** (`psycopg`)
- **passlib[bcrypt]** (passwords) + **HMAC-SHA256** (hash del token de sesión, `hmac`/`hashlib` stdlib)
- **pydantic-settings** (config por `.env`)
- **Docker Compose** (Postgres alpine + API alpine)

## Comandos

```powershell
# levantar todo (build + Postgres + API; corre 'alembic upgrade head' al arrancar)
docker compose up --build -d
# crear un usuario admin (interactivo: email + password + nombre)
docker compose exec api python -m scripts.create_admin
# logs / parar / parar+borrar datos
docker compose logs -f api
docker compose down          # conserva datos (volumen pgdata)
docker compose down -v       # borra también los datos

# inspeccionar la DB
docker compose exec db psql -U postgres -d dashboard -c "SELECT email, is_admin FROM users;"

# lint (la misma version que el CI: pip install -r requirements-dev.txt)
ruff check --fix app scripts alembic
```

API en `http://localhost:8000` · Swagger en `/docs` · ReDoc en `/redoc`.

> Tras reconstruir la imagen, darle ~2 s a Uvicorn antes de pegarle (el contenedor corre sin
> `--reload`; los cambios de código requieren `docker compose up --build`).

## Tests (pytest + Postgres real)

Suite en `tests/`, corre en CI en cada PR y push a `qa`, `dev` y `main`
(`.github/workflows/tests.yml`). Agregada el 2026-10-22: hasta ahí el backend no tenía tests.

```bash
# una sola vez, como superusuario, contra un Postgres LOCAL (nunca Neon):
psql -h localhost -U postgres -f tests/setup_test_db.sql
# o con compose:  docker compose exec -T db psql -U postgres < tests/setup_test_db.sql

pip install -r requirements-dev.txt
TEST_DATABASE_URL=postgresql+psycopg://corpolab_test:corpolab_test@localhost:5432/corpolab_test pytest
```

- **Postgres real, no SQLite.** Las migraciones y los `FOR UPDATE` se prueban en el mismo
  motor que producción.
- **Bases efímeras.** `TEST_DATABASE_URL` apunta a una base de **mantenimiento**
  (`corpolab_test`) donde solo se emiten `CREATE`/`DROP DATABASE`. Cada corrida crea
  `corpolab_run_<hex>_test` y la lleva a `head`; cada test de migraciones crea su propia
  `corpolab_mig_<hex>_test`. Todas se borran al terminar.
- **Aislamiento aunque el endpoint haga `commit()`.** Cada test corre en una transacción
  externa y la app recibe una sesión con `join_transaction_mode="create_savepoint"`: el
  `commit()` solo libera un savepoint y al final se deshace todo. `test_isolation.py` lo
  verifica desde una conexión aparte. **Si algún endpoint abre su propia sesión en vez de
  usar `get_db`, ese aislamiento no lo cubre.**
- **Alembic corre en un subproceso** (`tests/_dbs.py`): `alembic/env.py` lee la URL de
  `settings`, que se carga una sola vez por proceso.
- **Guardas** (`tests/_safety.py`). La corrida aborta antes de tocar nada si:
  - el host no es local (`localhost`, `127.0.0.1`, `::1`, `db`, `postgres`);
  - la base no termina en `_test`;
  - el rol tiene superuser, createrole, replication o bypassrls (o le falta createdb);
  - falta `TEST_DATABASE_URL` (**nunca** cae en `DATABASE_URL`);
  - `ENVIRONMENT=production`.
  Además el `DROP` solo acepta `^corpolab_(run|mig)_[0-9a-f]{10}_test$`, y Postgres no deja
  que el rol borre bases ajenas.
- **Sin servicios externos.** La suite pisa las variables de la app (ganan sobre un `.env`
  local): Resend, Turnstile, R2, Mercado Pago, Google y Redis quedan vacíos, y se verifica
  después de importar la app. Los mails se interceptan con el fixture `outbox` y la subida
  a R2 del log de exportación con un mock. Sin Redis, el login de un admin responde 503:
  los tests usan usuarios comunes.
- **Rate limit apagado** en la suite (todos los requests salen de la misma IP).
- **CI**: el superusuario del servicio de Postgres solo crea el rol restringido; los tests
  corren con ese rol y el workflow no recibe ningún secret.
- **`test_migrations.py`** sube, baja hasta `base` y vuelve a subir; exige una sola cabeza;
  corre `alembic check` (un cambio en `models.py` sin su migración falla); y sube a `head`
  una base con datos de la revisión anterior. **Cada migración nueva suma ahí sus asserts
  sobre datos existentes.**

## Estructura

```
backend/
├── app/
│   ├── main.py            # FastAPI + guard de origen + CORSMiddleware + include router + /health
│   ├── origin_guard.py    # middleware ASGI: exige header x-origin-secret (Cloudflare) o 403
│   ├── config.py          # Settings (pydantic-settings); cookie_secure es property
│   ├── database.py        # engine sync, SessionLocal, Base (DeclarativeBase), get_db
│   ├── models.py          # User, Session (typed; UUID; created_at/revoked_at)
│   ├── schemas.py         # LoginIn, RegisterIn, UserOut (salida = {id,email,full_name,is_admin})
│   ├── security.py        # hash_password/verify (bcrypt) · generate/hash_session_token (HMAC)
│   ├── deps.py            # get_current_user (valida la sesión) · require_admin
│   ├── ratelimit.py       # slowapi Limiter (key_func = CF-Connecting-IP, no spoofable)
│   ├── email.py           # envio Resend (send_* transaccionales) — capa aislada del proveedor
│   ├── mailing/           # templates Jinja2 branded (base+header+footer; render_email)
│   └── routers/           # auth.py + users/tiers/designs/exports/payments (MercadoPago)
├── scripts/create_admin.py    # bootstrap del primer admin (CLI, valida formato de email)
├── scripts/notify_expiring.py # job diario: aviso "vence pronto" de tiers pagos (Render Cron)
├── alembic/               # env.py + versions/0001_initial.py (schema users+sessions)
├── docker-compose.yml · Dockerfile · .dockerignore
├── requirements.txt          # dev local (psycopg[binary])
├── requirements-docker.txt   # contenedor alpine (psycopg[binary] musl, uvicorn sin extras)
├── .env / .env.example · alembic.ini · README.md · PROYECTO-BACKEND.md
```

## Modelo de datos (`models.py`)

- **User** ganó `deactivated_at` (nullable, migración `0016`): fecha en que el usuario pidió la
  baja desde `POST /auth/deactivate`. Va **aparte de `is_active`** a propósito — el bool es el
  interruptor que corta el acceso, esta columna es la **constancia** de cuándo entró el pedido
  (sin fecha no se sostiene el plazo del art. 16 de la Ley 25.326). `NULL` + `is_active=False` =
  la desactivó un admin, no el usuario. Se limpia al reactivar, tanto desde el panel como por
  el link de mail (ver flujo de auth #9).
- **ReactivationToken** (`reactivation_tokens`, migración `0017`): token de un solo uso que
  revive una cuenta dada de baja por su dueño. Calcado de `PasswordResetToken` (en DB vive solo
  el HMAC, `used_at` + `expires_at`). Es **tabla aparte y no una columna `purpose`** en
  `password_reset_tokens` a propósito: así el **tipo de la tabla es el discriminador** y un
  token de reset no puede revivir una cuenta, sin depender de que ningún `select` futuro se
  acuerde de filtrar.
- **User**: `id` (UUID), `email` (único), `full_name`, `password_hash` (**nullable**: los
  usuarios creados por Google no tienen password), `is_active`, `is_admin`, `google_sub`
  (**único, nullable**: `sub` estable de la cuenta de Google para linkeo), `auth_provider`
  (`'password' | 'google'`, default `'password'`), `must_change_password` (default `false`,
  migración `0013` — ver abajo), `terms_accepted_at` + `terms_version` (nullable, migración
  `0014` — ver abajo), `created_at`. (Columnas de Google: migración
  `0007_google_oauth`; **latentes**, hoy todos los users son `auth_provider='password'` — el login
  con Google no esta activo, ver flujo de auth #6.)
- **Session**: `id` (UUID), `user_id` (FK, `ON DELETE CASCADE`), `token_hash` (único),
  `expires_at`, `created_at`, `revoked_at` (nullable). Borrar un User borra sus sesiones.
- **Subscription** (migración `0011`): `id` (UUID), `user_id` (FK CASCADE), `plan`
  (`"mensual"` | `"anual"`), `mp_preapproval_id` (UNIQUE — idempotencia), `mp_status`
  (`"pending"` | `"authorized"` | `"paused"` | `"cancelled"`), `mp_payer_id` (nullable),
  `created_at`, `updated_at`. Múltiples filas por usuario (cancel + re-subscribe).
- **ExportLog** (migración `0011`): `id` (UUID), `user_id` (FK **SET NULL**, nullable —
  migración `0012`), `payment_id` (FK SET NULL, nullable — último pago aprobado al momento del
  download), `r2_key` (`"exports/{user_id}/{id}.txt"`), `created_at` (indexed — para cleanup
  cron). Borrar un User deja los logs con `user_id=NULL`.
- **Payment** ganó `subscription_id` (FK `subscriptions.id` ON DELETE SET NULL, nullable) —
  distingue pagos de suscripción de legacy one-time. `user_id` pasó a FK **SET NULL** + nullable
  (migración `0012`): borrar un User deja sus pagos con `user_id=NULL` (auditoria). `GET /payments`
  usa outer join; filas huérfanas muestran "Usuario eliminado" en el panel admin.
- **UserTier** ganó `subscription_id` (FK `subscriptions.id` ON DELETE SET NULL, nullable) —
  linkea la suscripción activa que alimenta el tier.
- **WithdrawalRequest** (migración `0015`): `id` (UUID), `full_name`, `email` (indexado, **no**
  único), `reason` (nullable — el art. 34 permite revocar sin justificar), `created_at`
  (indexed), `resolved_at` (nullable, lo estampa un admin). **Sin FK a `users`** (mismo criterio
  que `PendingRegistration`): el endpoint es público y quien revoca puede no tener sesión.

## Flujo de auth

1. `POST /auth/login`: valida email+password (bcrypt, se verifica siempre aunque el user no
   exista, para no filtrar por timing) → genera token plano (`secrets.token_urlsafe(32)`) →
   guarda **solo** `HMAC-SHA256(token, SESSION_SECRET)` con
   `expires_at = now + SESSION_DAYS` → setea cookie
   `HttpOnly; Max-Age=SESSION_DAYS*86400; Path=/; SameSite=lax` (+ `Secure` en prod).
   - **`SESSION_DAYS` vale 2 (48 h) desde el 2026-10-17**, antes 7. El valor vive en
     **tres** lugares y tienen que coincidir: el default de `config.py` (lo que usan QA
     y local), `render.yaml` (producción) y `.env.example`. Cambiarlo solo en el
     dashboard de Render funciona hasta que alguien aplique el blueprint, que lo
     revierte al valor del archivo.
   - **El vencimiento es DURO: se fija en el login y no se renueva por uso.** Un
     usuario activo se queda afuera igual al cumplirse el plazo, en medio de lo que
     esté haciendo. Eso es lo que hace necesario el cartel de `/ingresar?expired=1`
     (ver `3D/CLAUDE.md` → "Sesión vencida"): sin él, el rebote al login es mudo y se
     lee como que la app deslogueó sola. Si algún día molesta la fricción, la salida
     es expiración deslizante (renovar `expires_at` **y re-emitir la cookie** cuando
     pasó más de un día desde la última renovación), no alargar el plazo.
2. `get_current_user` (dependency, `deps.py`): lee la cookie → re-hashea → busca la sesión →
   valida **existe + `revoked_at IS NULL` + no vencida + usuario activo**; si falla → `401`.
   `/auth/me` la reutiliza; **cualquier endpoint futuro protegido debe usar
   `Depends(get_current_user)`**.
3. `POST /auth/logout`: setea `revoked_at` (revocación real en DB) + borra la cookie.
4. `POST /auth/register`: `Depends(require_admin)` → solo un admin autenticado crea usuarios.
   El primer admin se crea con `scripts/create_admin.py` (huevo-gallina). El alta admin con
   tier vive además en `POST /users` (router admin-only), que es el que usa el panel.
5. `POST /auth/signup`: alta **self-serve PÚBLICA** (sin admin) con **verificación de email
   (double opt-in)**. **NO crea el usuario ni inicia sesión**: guarda un `PendingRegistration`
   (email + `full_name` + password ya hasheado + token) y manda por email un link
   `{FRONTEND_URL}/confirmar-registro?token=...` (envío en BackgroundTask). Responde **202**
   (sin body, sin cookie). Casos: si el email ya tiene cuenta **confirmada** → **409 "Email ya
   registrado"**; si hay un pendiente sin confirmar → se **invalida y se emite uno nuevo** (un
   solo link vivo a la vez, patrón de `forgot-password`). No acepta `is_admin`/`tier`
   (anti-escalada). Rate limit 5/min. Vida del token: `SIGNUP_TOKEN_MINUTES` (default 60).
   - **Exige `accepted_terms: true` Y `accepted_privacy: true`** (uno por documento, migración
     `0014`): sin el campo o con `false` → **422**, con el mensaje del documento que falta. En
     `SignupIn` van como `Field(default=False, validate_default=True)`: **el `validate_default`
     es imprescindible**, pydantic v2 **no corre los validators sobre los defaults** y omitir el
     campo se salteaba el guard (medido: respondía 202). **Las VERSIONES no las manda el
     cliente**: las estampa el servidor — un string de versión que sale del navegador no prueba
     nada. Se guardan en el `PendingRegistration` y de ahí se copian al `User`. Detalle en
     "Aceptación de los legales".
   - **`PendingRegistration`** (`models.py`, migración `0009`): espejo de `PasswordResetToken`
     pero **sin FK a `users`** (el usuario aún no existe). En DB solo el HMAC del token; `email`
     indexado NO único (se reusa tras confirmar/expirar). Se eligió tabla aparte (no `User`
     inactivo) para no ensuciar `users` ni bloquear el `unique(email)` con altas sin confirmar.
5b. `POST /auth/verify-signup`: 2do paso del double opt-in. Consume el token (single-use +
   corto; 400 genérico si no existe/usado/vencido) y **recién ahí crea el `User` real**
   (`is_admin=False`, tier free lazy, `password_hash` copiado del pending **sin re-hashear**).
   **NO inicia sesión** (no cookie): el usuario debe **ingresar de nuevo** (igual que
   `reset-password`). Idempotente: si la cuenta ya existe (doble click / carrera), marca el
   pending usado y devuelve el user existente. Email en `app/email.py`
   (`send_signup_verification_email`; sin `RESEND_API_KEY` loguea el link en dev).
   - **Mail de bienvenida (2026-07-25)**: al crear el `User` real (solo en el alta nueva, NO en
     el caso idempotente) se encola `send_welcome_email` en BackgroundTask, después del commit.
     Solo aplica al signup público; las altas de admin (`/auth/register`, `POST /users`) no
     mandan bienvenida.
   - **Aceptación de legales**: se copian las cuatro columnas del pending tal cual, **sin
     re-estampar la fecha**. Lo que vale como aceptación es el momento del **clic en el
     registro**, no el de la confirmación del mail (que puede ser una hora después).
5c. `POST /auth/accept-legal`: acepta los legales desde `/politicas` (cuentas anteriores al
   checkbox, altas hechas por admin, o subidas de versión de un documento). Usa
   `get_current_user` y **no** `require_legal_acceptance` — exigir la aceptación para poder
   aceptar sería un deadlock. Sella la versión vigente **solo de los documentos que vienen en
   `true`**; devuelve el `UserOut` actualizado para que el front refresque su store sin una
   segunda llamada a `/auth/me`. Idempotente. Rate limit 10/min.
6. `POST /auth/google`: login con **Google (OIDC)** — **NO IMPLEMENTADO / LATENTE**. El
   codigo del backend ya existe (`app/google_oauth.py`, endpoint, migracion `0007`, columnas
   `google_sub`/`auth_provider`) pero **no esta activo end-to-end**: el front no tiene boton de
   Google (las pantallas de auth deliberadamente no ofrecen SSO) y sin `GOOGLE_CLIENT_ID` cargado
   el endpoint responde 401. Queda como base para el dia que se active. Comportamiento previsto
   cuando se implemente: el front manda el ID token (`credential`); el backend lo verifica (firma +
   `aud` == `GOOGLE_CLIENT_ID` + `exp` + `email_verified`), busca por `google_sub`, si no por email
   (linkea cuentas password del mismo email), si no **autocrea** (tier free, `password_hash=None`,
   `auth_provider='google'`), y termina con la **misma cookie** que `login`. La fuente de verdad
   sigue siendo `users` en Postgres.
7. **OTP de login (2do factor por email)** — código listo, se prende con `OTP_ENABLED=true`
   (default `false`; sin bloqueo técnico desde que el dominio quedó verificado en Resend). Con
   OTP ON el login es de **2 pasos**: `POST /auth/login` valida credenciales y, en vez de setear
   cookie, emite un código de 6 dígitos por email y responde `otp_required=true`;
   `POST /auth/verify-otp` consume el código y **recién ahí** inicia sesión (misma cookie). Con
   OTP OFF el login es de 1 paso como siempre. Modelo `LoginOtp` (migración `0008`): HMAC del
   código, single-use (`used_at`), corto (`OTP_MINUTES`, default **3**), tope `OTP_MAX_ATTEMPTS`
   (default 5).
   - **Admins: OTP SIEMPRE obligatorio (2026-08-10), sin importar `OTP_ENABLED`.**
     `_otp_required(user)` en `app/routers/auth.py` es `settings.otp_enabled or user.is_admin`:
     `OTP_ENABLED` solo gobierna a los usuarios NO admin; un `is_admin=True` pasa por los 2 pasos
     aunque el switch global esté en `false`. Motivo: los admins crean usuarios, mueven tiers y
     ven pagos — una password admin filtrada sin 2do factor es acceso total. Consecuencia de
     infra: **Redis pasa a ser dependencia dura del login admin**, no solo del switch global; sin
     `REDIS_URL` el login de un admin responde **503** (antes era inalcanzable porque el boot
     guard de `app/redis.py` mataba el proceso si `OTP_ENABLED=true` sin Redis; ahora con el
     switch en `false` la app arranca igual y recién falla en ese login puntual — `app/redis.py`
     loguea un warning al arranque cuando falta `REDIS_URL`). `docker-compose.yml` suma un
     servicio `redis:7-alpine` para poder probar el flujo en local.
   - **`resend-otp` tambien filtra por `_otp_required`**: solo emite codigos para usuarios que
     realmente pasan por OTP (sigue respondiendo 204 para el resto, anti-enumeracion). Si no,
     con `OTP_ENABLED=false` el endpoint seria un "mandale un mail a esta direccion" **sin
     autenticacion** para cualquier cuenta activa, cuando esos usuarios ni siquiera llegan a la
     pantalla de verificacion.
   - **`POST /auth/resend-otp`** (botón "reenviar"): responde **SIEMPRE 204** (anti-enumeración).
     **Cooldown server-side**: NO emite un código nuevo mientras el usuario tenga uno **activo**
     (sin usar y sin vencer) — es la validación real del timer del front (que solo habilita
     "reenviar" al vencer el código), no salteable manipulando el cliente. Al vencer el código
     actual, el reenvío vuelve a estar disponible. (Además hay rate-limit slowapi 1/min por IP,
     que el cooldown de 3 min ya subsume.)
8. **`POST /auth/deactivate`: baja self-service** (2026-08-14, rate-limit 3/min). Es un **borrado
   BLANDO**, no un `DELETE`: pone `is_active=False`, estampa `deactivated_at`, cancela la
   suscripción en MP, revoca todas las sesiones y **borra los diseños guardados**.
   - **Por qué blando**: `payments` y `export_logs` referencian al usuario. Un hard delete los
     deja con `user_id=NULL` y se pierde a quién correspondía cada cobro, que es justo lo que la
     normativa fiscal obliga a conservar. El corte de acceso es igual de inmediato: `deps.py`
     valida `is_active` en **cada** request, así que la sesión muere en el siguiente llamado.
   - **Usa `get_current_user`, NO `require_legal_acceptance`** — mismo criterio que `/logout` y
     `/accept-legal`: exigir la aceptación de un contrato para poder irse sería coercitivo. Un
     usuario trabado en `/politicas` **tiene** que poder darse de baja (verificado: 204, no 403).
   - **Cancelar la suscripción es obligatorio**: `is_active=False` no toca la preapproval, así que
     sin eso MP le **sigue cobrando** a alguien que ya se fue. Es **best-effort**: si MP no
     responde, la baja se persiste igual (revertirla por un fallo de un tercero sería peor) y
     queda un log con "CANCELARLA A MANO".
   - **El usuario NO se borra, los DISEÑOS sí** (2026-10-05). Se eliminan las filas de
     `user_designs` **y los objetos en R2**: el CASCADE de la DB no toca el bucket, así que hay
     que borrarlo explícitamente (mismo helper que usa `DELETE /users/{id}`, que también lo hacía
     mal y ahora los borra). El historial comercial (`payments`, `export_logs`) queda **intacto**:
     son tablas aparte y su FK ya es `ON DELETE SET NULL`. O sea que quien vuelve recupera la
     cuenta y su historial de plan y pagos, pero **empieza sin diseños**. Está declarado en
     **Términos §14.1** (y por eso subió `TERMS_VERSION`).
     - **El borrado en R2 va DESPUÉS del commit y en `try/except`**, igual que la cancelación en
       MP: la baja tiene plazo legal y no puede fallar porque se caiga un tercero.
       `storage.delete_keys` no atrapa nada, así que sin el `try` un error de R2 sería un **500
       con la baja ya persistida**. Las filas, en cambio, se borran sí o sí: si quedaran, al
       reactivar aparecerían tarjetas en `/designs` con miniaturas rotas. Verificado apuntando a
       un bucket inexistente: 204 + un `logger.error` con las claves a borrar a mano.
   - **Un admin NO puede darse de baja a sí mismo** (403). Los guards del panel son "no te lo
     hagas a vos mismo" y este endpoint no pasaba por ninguno, así que el único admin podía
     quedarse sin poder entrar ni como usuario común. La regla es "los admins no se dan de baja
     solos", **no** "se bloquea al último": modela un offboarding real y evita la carrera del
     conteo. El guard va **al principio de la función**, antes del lookup de la suscripción: más
     abajo se cancela la preapproval, y cortar después dejaría al admin con la suscripción
     cancelada en un tercero y un 403 encima. Consecuencia buscada: un admin nunca tiene
     `deactivated_at` con fecha, así que **nunca entra al camino de auto-reactivación**.
   - **La baja se revierte por dos caminos**: el propio usuario, por mail (#9), o un admin desde
     `PATCH /users/{id}` con `is_active: true` (que además limpia `deactivated_at`). Lo que sigue
     sin resolverse es **empezar de cero con el mismo email**: la fila sigue ocupando `email`
     (único), así que el signup responde 409. Ver el TODO del `CLAUDE.md` raíz.
   - **No pide la contraseña** para confirmar (decisión de producto 2026-08-14). El modal vive
     detrás de una cookie viva; el riesgo asumido es una sesión abierta ajena.

9. **Reactivación self-service POR MAIL** (2026-10-05). Dos endpoints públicos:
   **`POST /auth/request-reactivation`** (pide el link, rate-limit 3/min, captcha
   `request_reactivation`) y **`POST /auth/reactivate`** (lo consume, 5/min, captcha
   `reactivate`). El link es `{FRONTEND_URL}/reactivar?token=…` y vive
   `reactivation_token_minutes` (60).
   - **UN SOLO PASO: el link revive la cuenta Y setea la contraseña nueva.** No se manda ninguna
     clave generada por nosotros —viajaría en texto plano y quedaría viviendo en la casilla— y
     tampoco se usa `must_change_password`, porque `/cambiar-password` pide la clave **actual**,
     que es justo lo que no tiene quien la olvidó. Como la clave se **setea** en vez de
     verificarse, el flujo funciona también con cuentas de Google (`password_hash IS NULL`);
     `auth_provider` no se toca (cuenta cómo se dio de alta, no cómo entra).
   - **Tres entradas, un solo mail**: el cartel de `/ingresar` cuando el login devuelve
     **403 `account_deactivated`**, la página pública `/reactivar`, y **`/forgot-password`**, que
     para una cuenta dada de baja manda el mail de **reactivación en vez del de reset**. Esa
     última es la que importa: un link de reset no la haría volver (no reactiva) y encima
     `/reset-password` lo rechaza por `is_active`, así que era un link que **siempre terminaba en
     400**. Por eso el guard de `reset_password` se dejó **intacto**: con el desvío, una cuenta
     inactiva ya no puede tener un reset token vivo, y ese chequeo queda redundante-pero-correcto.
   - **`deactivated_at` es el discriminador** (`_is_self_deactivated`): con fecha, la baja la
     pidió el usuario y puede volver; sin fecha e inactiva, la apagó un admin y **no se
     auto-reactiva** — sería volver deshacible, para el moderado, la única herramienta de
     moderación que hay.
   - **NO abre sesión** (204), igual que `/auth/verify-signup` y `/auth/reset-password`: el 2do
     factor de los admins y toda la lógica de `_otp_required` viven en el login, y una segunda
     puerta que abra sesión es una puerta que no pasa por ahí. Además el link sale de una casilla
     de correo, y uno que auto-loguea convierte el acceso al mail en una sesión.
   - **NO devuelve los diseños** (se borraron en la baja, ver #8) **ni la suscripción** (la
     preapproval se canceló en MP y no se puede descancelar). Las dos cosas se avisan en el mail
     y en el front **antes** del clic.
   - Al consumirlo: `used_at`, `password_hash` nuevo, `must_change_password=False`,
     `is_active=True`, `deactivated_at=None` y **revoca todas las sesiones** (un cambio de clave
     cierra sesión en todos lados). Un solo commit. Un link vivo a la vez por usuario.
   - **Anti-enumeración** — los dos endpoints responden **204 sin cuerpo** en todos los casos, el
     mail va en `background.add_task` y `_send` nunca levanta, así que ni el timing ni una caída
     de Resend cambian la respuesta:

     | Estado de la cuenta | `request-reactivation` | `forgot-password` | `login` |
     | --- | --- | --- | --- |
     | no existe | 204, sin mail | 204, sin mail | 401 |
     | activa | 204, **sin mail** | 204 + reset | normal |
     | baja self-service | 204 + **mail de reactivación** | 204 + **mail de reactivación** | 403 `account_deactivated` |
     | apagada por admin | 204, **sin mail** | 204, **sin mail** | 403 `"Usuario inactivo"` |

   - `login` revela `account_deactivated` **solo después** de verificar la contraseña: es
     información que ya tenía quien conoce la credencial, así que no agrega oráculo.
   - **Techo aceptado**: `forgot-password` y `request-reactivation` son buckets de rate limit
     distintos, así que una dirección puede recibir hasta **6 mails/min** sumando los dos
     caminos. Se acepta: romper el patrón "invalidar y reemitir" impediría reintentar cuando el
     primer mail no llegó. Si aparece abuso, la escalada tiene molde en `has_active_otp` (no
     emitir mientras haya un token vivo).
   - **Reemplaza un diseño anterior que nunca salió de `qa`** (commits `678af4b` / `2e156c0`,
     2026-08-17): reactivaba con **email + contraseña** desde el login, así que quien olvidó la
     clave recibía **401 antes** de llegar al 403 y nunca veía la oferta, y con una cuenta de
     Google el `verify_password(…, None)` explotaba. El path `/auth/reactivate` se reusó con body
     nuevo a propósito: un front viejo recibe **422**, que es un fallo ruidoso.

## Claves temporales del panel admin (`must_change_password`)

Cuando un admin da de alta (o resetea) una cuenta desde el panel puede pedirle al front que
**genere** la contraseña (12 chars, `crypto.getRandomValues`, ver `3D/app/utils/password.ts`).
Esa clave es **nuestra**, no del usuario: se la mandamos por mail y tiene que reemplazarla.

- **Columna** `users.must_change_password` (bool, default `false`, migración `0013`).
- **La prende** el panel: `POST /users` y `PATCH /users/{id}/password` la reciben en el body
  (`must_change_password`, default `false` → los payloads viejos siguen andando igual).
  **No se prende sola en ningún otro camino**: signup, Google y reset-password nunca la setean.
- **La apagan** `POST /auth/change-password` y `POST /auth/reset-password`, o sea los dos
  lugares donde la clave pasa a ser elegida por el usuario. Que reset-password también la baje
  no es cosmético: sin eso, alguien que recibió una clave del panel y después usó "olvidé mi
  contraseña" quedaría trabado en `/cambiar-password` para siempre.
- **Viaja en `UserOut`**, así que la ven `/auth/login`, `/auth/verify-otp` y `/auth/me`.
- **El bloqueo es del front**, no del backend (decisión 2026-08-10): el middleware global de
  Nuxt no deja salir de `/cambiar-password` mientras el flag esté prendido, pero los endpoints
  privados **no** devuelven 403. El riesgo es nulo — el usuario ya se autenticó con una clave
  que le dimos nosotros, y lo que se busca es que elija una propia, no contener a un atacante.
  Si algún día hace falta endurecerlo, va como dependency en `deps.py`, no endpoint por endpoint.

## Aceptación de los legales (migración `0014`)

Evidencia de que el usuario **vio y aceptó** los Términos y la Privacidad. No es cosmético: los
Términos §1 afirman que crear una cuenta implica aceptarlos, y las cláusulas que más protegen
(§12 validación de fabricación, §15 limitación de responsabilidad) son **inoponibles si no se
puede probar que se exhibieron**. Antes de la `0014` el registro no mostraba ni exigía nada, así
que esa aceptación no existía en ningún lado.

**Cuatro columnas, dos por documento**: `terms_accepted_at` / `terms_version` y
`privacy_accepted_at` / `privacy_version` (en `users` y en `pending_registrations`). Se guarda la
**versión aceptada, no un bool** — eso es lo que permite pedir la re-aceptación cuando el
documento cambia, sin backfill ni job.

- **Estado derivado, no almacenado**: `User.terms_accepted` / `privacy_accepted` (propiedades en
  `models.py`) comparan la versión guardada contra la vigente. Una versión vieja da `False` y el
  usuario vuelve a pasar por `/politicas`. **Es la única definición de "aceptó"**: la usan tanto
  `UserOut` (lo que ve el front) como el 403 del backend, así que no pueden opinar distinto.
- **Dos versiones separadas** (`TERMS_VERSION` / `PRIVACY_VERSION` en `config.py`, ambas
  `"2026-08-07"`): los documentos cambian por su cuenta y subir uno solo tiene que pedir la
  re-aceptación de ese, no de los dos. **Las pone el servidor**, nunca el cliente. Tienen que
  coincidir con las del front (`3D/app/utils/legal.ts`), que son las que se imprimen en
  `/terminos` y `/privacidad`. **Si se actualiza un documento, se suben las dos.**
- **Dónde se sella**: `POST /auth/signup` (el clic de los checkboxes; viaja por
  `PendingRegistration` y `/auth/verify-signup` lo copia **sin re-estampar la fecha**) y
  `POST /auth/accept-legal` (la pantalla `/politicas`, para cuentas que ya existían, altas de
  admin, y subidas de versión). `accept-legal` solo toca los documentos que vienen en `true`:
  aceptar uno deja el otro pendiente, y el usuario sigue bloqueado.
- **ENFORCEMENT REAL: `require_legal_acceptance` en `deps.py` → 403 `legal_acceptance_required`.**
  El middleware del front que manda a `/politicas` es solo UX — vive en el cliente, así que un
  override de la respuesta de `/auth/me` (o pegarle a la API directo con la cookie) lo saltea.
  El 403 no tiene nada que overridear: el estado se deriva en el servidor de lo que hay en DB.
  Mismo criterio que el gate de `/exports/download`.
  - `require_admin` y `get_paid_user` **cuelgan de esta dependency**, no de `get_current_user`,
    para que el gate se herede solo en todo endpoint admin o de cuenta paga. Los admins **no**
    están exentos.
  - En `payments.py` y `exports.py` reemplaza a `get_current_user` endpoint por endpoint (ese
    router tiene endpoints públicos: `/plans`, `/webhook`, `/withdrawal`).
  - **Quedan afuera a propósito**: `/auth/me` (el front necesita leer los flags), `/auth/logout`
    (poder salir siempre), `/auth/accept-legal` (sería un deadlock) y `/auth/change-password`
    (una clave temporal de admin se cambia primero).
- **Valores posibles de las columnas `*_version`**:
  - la vigente → aceptación real, con su fecha.
  - `"legacy-backfill"` → cuenta anterior al checkbox. La `0014` la dio por aceptada con
    `*_accepted_at = created_at`. Es una aceptación **asumida por uso previo**, no un clic
    registrado; se marca distinto a propósito (un registro que afirmara lo contrario sería peor
    evidencia que ninguno). Al no coincidir con la vigente, igual pasa por `/politicas`.
  - `NULL` → **no consta**. Altas hechas por admin (`/auth/register`, `POST /users`): no hay nadie
    del otro lado aceptando. También caen en `/politicas` al entrar. El panel las muestra en rojo.
- **Salida**: los **bools derivados** van en `UserOut` (los necesita el front para saber a dónde
  mandar al usuario y qué checkbox mostrar); la **evidencia cruda** (fecha + versión aceptada de
  cada documento) va solo en `AdminUserOut`.

## Aviso de "plan por vencer" — `GET /tiers/me`

Endpoint de **usuario** (no admin) que alimenta el aviso del front (modal + banner a <=5 dias
del vencimiento). Devuelve `MyTierOut {tier, expires_at, auto_renew}`. **Sin migracion**: las
tres columnas ya existian.

- **Por que un endpoint nuevo y no `UserOut`**: `/auth/me` corre en **cada arranque de la SPA**
  para todos los usuarios, y esto llama a `sync_user_tier`, que **puede commitear** (el downgrade
  de un tier vencido es perezoso, on read). Meter eso en el camino critico del boot, para un
  cartel que ve una minoria, no compensa — y ademas `UserOut` se mantiene minimo a proposito.
- **Por que no `SubscriptionOut`**: `GET /payments/subscription` filtra `mp_status != "cancelled"`
  y devuelve `None`. La audiencia del aviso es, en buena parte, gente con la suscripcion
  cancelada: ese endpoint devolveria `null` justo para quienes hay que avisarles.
- **`sync_user_tier` no es opcional.** Sin el, un plan que vencio anoche reporta `tier='mensual'`
  con un `expires_at` pasado y el front calcula dias negativos.
- **`auto_renew` usa el MISMO criterio que `scripts/notify_expiring.py`**: cualquier
  `Subscription` en `authorized` del usuario, no solo la linkeada en `tier.subscription_id`. Si
  los dos divergieran, un usuario recibiria el mail y no el cartel, o al reves.
- **La audiencia son los dos casos en que el plan de verdad se termina**: (a) premium asignado a
  mano por un admin (nunca hubo suscripcion) y (b) el que cancelo la renovacion (conserva el
  acceso hasta `expires_at`). Con debito automatico no se avisa nada: MP cobra solo.
- **El umbral del front es 5 dias; el del mail (`TIER_EXPIRY_WARNING_DAYS`) sigue en 10.** Son
  avisos distintos y no se tocan entre si.

## Exportaciones — gate de descarga (`app/routers/exports.py`)

**`POST /exports/download` es el punto de enforcement REAL de la descarga** (agregado el
2026-07-31, rama `feature/export-download-gate`). Recibe por **multipart** los archivos que
generó el editor (`files[]`, cada uno con su path relativo como `filename`, ej.
`cuerpo/pieza-1.stl`), más `structure_id` y `project_name`; valida server-side y devuelve el
**ZIP armado acá** (`zipfile` en memoria).

- **Por qué existe**: el ZIP se armaba 100% en el navegador y el backend solo se consultaba
  (llamada cooperativa que el cliente podía saltear). Con un *override* de la respuesta de
  `GET /exports/attempts` (`unlimited: true`) el cliente se auto-habilitaba descargas
  ilimitadas y estructuras premium. Ahora **la response ES el artefacto**: sin pasar la
  validación no hay archivo, y un override de responses no puede fabricar el ZIP.
- **Orden de validación** (importa): (1) `structure_id ∉ FREE_STRUCTURE_IDS` y usuario no
  ilimitado → **403 `code="premium_structure"`** (code distinguible para que el front abra
  el modal de upsell y no el de "sin intentos", `no_attempts`); (2) sanitización del payload (**antes** de
  debitar, así un 4xx no consume intento): sin traversal ni paths absolutos, extensiones en
  `ALLOWED_EXPORT_EXTENSIONS`, tope `MAX_EXPORT_FILES`/`MAX_EXPORT_BYTES`; (3) **filtro del
  PDF** para cuentas free (la ficha técnica es feature paga); (3b) **watermark del PNG** para
  cuentas free (Pillow: `_watermark_png`, semi-transparente bottom-right, 4% de la altura;
  el front también aplica el suyo — el backend refuerza); (4) free → `_consume_attempt`.
- **Cupo free: `FREE_LIMIT = 3` cada `WINDOW = 7 días`** (ventana rolling anclada a la
  primera exportación, hora del servidor). Era de 24 h hasta el **2026-11-03**: se pasó a
  semanal porque 3 por día alcanzaba para no pagar nunca, sobre todo repartido en varias
  cuentas. Sin migración (`export_windows` ya guarda `window_start`); quien estaba a mitad
  de su período al desplegar lo tuvo estirado a 7 días. El número aparece también en
  Términos §5.1, así que **cambiarlo obliga a subir `TERMS_VERSION`**.
- **`_consume_attempt(db, user_id, now)`**: descuenta bajo `SELECT ... FOR UPDATE` **sin
  commitear** — el commit ocurre recién con el ZIP ya armado, así el debit y la entrega son
  **atómicos** (si el armado falla, el rollback devuelve el intento).
- **`FREE_STRUCTURE_IDS` es una lista de lo GRATIS, no de lo premium** (invertida el
  2026-10-21). Guarda **solo los IDs**: las definiciones geométricas se quedan en el front a
  propósito, para que un Free pueda **previsualizar y editar** estructuras premium (funnel de
  venta). Lo que se corta es la **descarga**, no el preview.
  - **Por qué invertida**: era `PREMIUM_STRUCTURE_IDS` y había que sumar a mano cada id nuevo.
    El catálogo del front creció y esta lista no, así que **cada plantilla premium nueva nacía
    abierta** — y el agujero no da ningún síntoma: el candado de UI corta el camino normal, y
    quien llega igual se lleva el ZIP descontando un intento. Pasó **dos veces**: `closed-base`
    quedó afuera desde el 2026-08-05 y `halo-backlit` desde el 2026-10-21 (encontrado al
    revisar, no por un reporte).
  - Ahora **todo lo que no esté en la lista pide cuenta paga**, incluido un `structure_id`
    desconocido o basura (fail-closed). Lo que hay que acordarse de agregar es una estructura
    **gratis** nueva, y ese olvido se nota en el acto: un free no puede descargar la plantilla
    free. Es la misma asimetría que el mapa de `seo.ts` en el front.
  - **Sigue habiendo dos listas en dos repos** (acá y el flag `premium` del catálogo del
    front), pero ya no pueden desincronizarse en la dirección peligrosa: lo máximo que puede
    pasar es que el backend cobre por algo que el front muestra como gratis.
- **Residuo aceptado**: los adapters STL/DXF viven en el bundle (los necesita el preview), así
  que scripting activo en consola puede rearmar un ZIP local. Cubrimos el ataque por override
  de responses, que es el realista.
- **Audit log de exportaciones**: cada descarga exitosa (incluido admin) registra un `ExportLog`
  en DB + sube un `.txt` con JSON a R2 (`exports/{user_id}/{log_id}.txt`) en **BackgroundTask**
  (no bloquea la response). El `.txt` contiene `payment_id` (último pago aprobado, nullable),
  `user_id`, `project_name`, `structure_id`, `file_count`, `generated_at`, `downloaded_at`.
  Solo visible para admin/interno. El ExportLog en DB es la fuente de verdad; el .txt en R2 es
  best-effort (fallo del upload se loguea y se traga). Retención: 6 meses (cron diario
  `cleanup_export_logs.py` borra los viejos).

## Pagos (MercadoPago — Checkout Pro + Suscripciones)

`app/routers/payments.py`. Dos modalidades coexistentes:

### Legacy — Checkout Pro (pago único)

`sdk.preference().create(...)` → devuelve `init_point`, el front redirige a la página de MP.
`POST /payments/checkout` (DEPRECATED — se mantiene mientras el front viejo siga en prod).

### Suscripciones — Preapproval API (débito automático)

`sdk.preapproval().create(...)` con `status: "pending"` → MP muestra su página hosted donde el
usuario autoriza el débito automático. **Standalone** (sin `preapproval_plan`): no requiere
`card_token_id` desde el front.

- `POST /payments/subscribe`: crea la preapproval en MP + inserta `Subscription` en DB → retorna
  `init_point`. Guard: 409 si ya hay suscripción `authorized`.
- `GET /payments/subscription`: suscripción activa del usuario (non-cancelled más reciente) o
  `null`.
- `POST /payments/cancel-subscription`: cancela en MP + deactiva el tier.

### Invariantes comunes

- **Anti-tamper**: el cliente manda solo `{ plan }`; el **monto lo fija el servidor** (precios
  en `config`). `GET /plans` expone los precios (la UI los lee de ahí, nada hardcodeado).
- **El tier se activa SOLO desde el webhook con firma validada** (`POST /payments/webhook`),
  nunca desde el redirect del navegador. Idempotente por `Payment.mp_payment_id` UNIQUE.
- **Firma del webhook** (`_valid_signature`): HMAC-SHA256 con `MP_WEBHOOK_SECRET`. Sin secret o
  firma que no matchea → **401**. Misma firma para todos los topics.
- **Webhook 3 topics**: `payment` (legacy one-time), `subscription_preapproval` (cambio de
  estado de la suscripción: authorized/paused/cancelled), `subscription_authorized_payment`
  (cobro recurrente: approved/rejected).
- **⚠️ El `data.id` de cada topic apunta a un recurso DISTINTO**, y confundirlos es un fallo
  silencioso (ver "Renovación de suscripciones" abajo):

  | Topic | Qué es `data.id` | Se lee con |
  | --- | --- | --- |
  | `payment` | id de pago | `sdk.payment().get()` → `/v1/payments/{id}` |
  | `subscription_preapproval` | id de preapproval | `sdk.preapproval().get()` |
  | `subscription_authorized_payment` | **id de FACTURA**, no de pago | `sdk.invoice().get()` → `/authorized_payments/{id}`; el pago real viene en `payment.id` |

- **El mismo cobro llega por DOS topics.** Un cobro de suscripción se notifica por
  `subscription_authorized_payment` **y** por `payment`, y en producción `payment` llegó
  primero (medido: 1 segundo antes). Por eso **los dos topics convergen en
  `_process_subscription_charge`**: el que llega primero hace el trabajo completo (registra el
  pago, linkea la suscripción, activa el tier, manda el mail de recurrente) y el segundo se va
  por el guard de idempotencia de `mp_payment_id`. `_handle_one_time_payment` detecta los
  cobros de suscripción por `operation_type == "recurring_payment"` y **delega**; no los
  descarta, porque un cobro que MP notifique solo por ese topic no quedaría registrado en
  ningún lado.
- **Tier dual-authority**: `Subscription.mp_status == "authorized"` **dentro de la ventana de
  `SUBSCRIPTION_DUNNING`** (primario) + `UserTier.expires_at + TIER_GRACE > now` (fallback para
  legacy one-time y safety net por webhook que no llega). `user_is_unlimited()` chequea ambos:
  suscripción primero, expiry después.
- **Coexistencia**: pagos legacy (`subscription_id = NULL`) siguen funcionando por `expires_at`.
- **Mails de suscripción** (5 templates Jinja2): activated, cancelled, paused, charge_failed y
  **refund_processed** (`send_refund_email`, una sola plantilla que cubre reembolso y contracargo
  vía el flag `is_chargeback`; se encola DESPUÉS del commit de la revocación).
- **Mails de resultado (legacy)**: approved → activa tier; rejected/cancelled → registra el
  status + email.
- **Renovación de suscripciones (arreglada 2026-09-28; estuvo ROTA desde el día uno).** El
  débito automático de MP nunca renovó un tier en producción. Tres bugs apilados, todos
  silenciosos:
  1. **`_handle_subscription_payment` leía el recurso equivocado.** Llamaba
     `sdk.payment().get(data_id)` con un id de **factura** → MP devolvía 404 → el handler cortaba
     con `{"status": "ignored"}` **y HTTP 200**, así que en el historial de entregas de MP la
     notificación figuraba como exitosa. Ahora: `sdk.invoice().get(data_id)` y después
     `sdk.payment().get(invoice["payment"]["id"])`.
  2. **El bloque de renovación solo tocaba `expires_at`.** Nunca reponía `tier.tier`, así que una
     fila ya degradada a `free` por el downgrade perezoso quedaba en `free` con vencimiento
     futuro — estado del que nada la sacaba. Ahora usa `renew_subscription_tier`, que reescribe
     `tier`, `paid_at` y `subscription_id`. Tampoco se condiciona más a
     `tier.subscription_id == sub.id`: el cobro de MP es la autoridad.
  3. **El tier duraba 30/365 días contra un débito de mes CALENDARIO.** `frequency: 1,
     frequency_type: "months"` cobra el mismo día de cada mes (28-31 días), así que todos los
     meses de 31 días el tier vencía un día antes del cobro. Ahora `TIER_MONTHS` +
     `_add_months`, y la renovación cuenta desde el `expires_at` vigente (`expiry_for(...,
     since=...)`) para que el vencimiento quede pegado al aniversario y no se corra mes a mes.
  - **`TIER_GRACE` (3 días)**: colchón entre el fin del período pago y el corte de acceso. Se
    aplica en `tier_is_unlimited`, **no** en la columna — así la UI sigue mostrando hasta cuándo
    se pagó. Cubre la latencia del webhook.
  - **`SUBSCRIPTION_DUNNING` (15 días)**: hasta cuándo `user_is_unlimited` sigue confiando en
    una suscripción `authorized` de MP después de que venció el período pago. Sin este tope, un
    cobro que falla daba ~3 meses de acceso gratis (MP no cancela hasta 3 ciclos fallidos). 15
    cubre con margen la ventana de reintentos de MP (4 intentos en ~10 días), así que un cobro
    que se recupera al 3er intento no corta nada.
  - **`expiry_for` cuenta SIEMPRE desde `now`, nunca desde el `expires_at` vigente.** Extender
    desde el vencimiento parece mejor y es un **bug**: en un alta nueva MP manda el evento
    `authorized` de la preapproval **y** la factura del primer cobro, así que el segundo estira
    sobre lo que puso el primero y el suscriptor se lleva **dos meses por un solo pago** (pasó:
    introducido el 2026-09-28 y corregido el mismo día). Contando desde `now` los dos eventos
    calculan el mismo valor y la operación queda idempotente. Y no hay deriva que corregir: MP
    cobra **el día** del aniversario, así que contar desde el cobro ya deja el vencimiento
    clavado en esa fecha. La deriva que se quería evitar venía de `timedelta(days=30)`, que no
    es un mes.
  - **Alta y renovación son la MISMA operación** (`activate_subscription_tier`). No hay una
    función de renovación aparte, a propósito: con `expiry_for` contando desde `now`, aplicarla
    dos veces por el mismo cobro da el mismo resultado.
  - **La suscripción se resuelve por `preapproval_id` de la factura**, no por
    `external_reference` (que MP no siempre manda en el cobro recurrente). El
    `external_reference` queda de fallback.
  - **Caso real que lo destapó**: `car***@gmail.com`, alta 2026-08-28 17:47, tier vencido
    2026-09-27 mientras MP debitaba el 2026-09-28. Una sola fila en `payments` en un mes, y con
    `subscription_id = NULL` — la firma de que el cobro había entrado por el handler legacy.
  - **Sin cobertura automatizada**: la suite de `tests/` (ver "Tests") todavía no cubre los
    webhooks de MP. Este camino se verificó a mano contra Postgres con las migraciones
    aplicadas y un SDK de MP stubbeado. Ver el TODO en la raíz.
- **Cancelar ≠ reembolsar (2026-08-09; endpoint alineado y auto-cancel en reembolso 2026-08-10).**
  Son dos efectos distintos sobre el tier:
  - **Cancelada o pausada** → corta los cobros **futuros**, pero **el tier pago se conserva hasta
    `expires_at`**: el período en curso ya se cobró y no se devuelve. Vale **tanto** para la
    cancelación desde el panel de MP (webhook `subscription_preapproval` →
    `_handle_subscription_status`) **como** para la cancelación desde la app
    (`POST /payments/cancel-subscription`): **ninguno** llama a `deactivate_subscription_tier`
    (el endpoint dejó de hacerlo el 2026-08-10, antes bajaba el tier en el acto e iba
    inconsistente con el webhook). El downgrade lo hace solo `sync_user_tier` →
    `downgrade_if_expired` cuando vence. `user_is_unlimited` lo sostiene por el fallback
    `tier_is_unlimited` (la suscripción ya no está `authorized`, pero el tier sigue siendo pago y
    vigente).
  - **Reembolsada o con contracargo** (`_apply_refund`, estados `refunded` / `charged_back`) →
    **revocación inmediata a free**, porque la plata volvió. Marca el `Payment` con el estado
    nuevo y llama a `deactivate_subscription_tier`, que además desengancha
    `tier.subscription_id` — así queda revocado incluso si la suscripción sigue `authorized` en
    MP. **Además cancela la suscripción en MP** (2026-08-10): reembolsar = el cliente se va, así
    que `_apply_refund` cancela la preapproval (`sdk.preapproval().update(..., cancelled)`) y
    marca la `Subscription` local `cancelled`, para que **no vuelva a cobrar el mes siguiente**.
    Ubica la sub por `payment.subscription_id` (fallback: la non-cancelled más reciente del
    usuario). Es **best-effort**: si el update a MP falla, se loguea pero NO rompe el webhook (la
    revocación del tier ya está persistida). Un reembolso de pago legacy one-time no tiene sub y
    salta el bloque.
  - **`_apply_refund` corre ANTES del guard de idempotencia** por `mp_payment_id` de los dos
    handlers de pago. Es obligatorio que sea así: MP re-notifica el reembolso con el **mismo**
    id de pago, y ese guard corta con `{"status": "ok"}` apenas encuentra la fila. Su
    idempotencia es por **estado** (`payment.status in _REFUND_STATUSES`), no por existencia.
  - Solo cubre reembolsos **totales**. Uno parcial deja el pago en `approved` con
    `status_detail=partially_refunded` y el usuario conserva el tier (devolviste una parte).
- **Reembolsos**: se hacen **manual desde el panel de Mercado Pago** (no hay endpoint en el
  backend). Decisión de producto (2026-08-01): mantenerlo manual mientras el volumen sea bajo.
  El webhook del reembolso está automatizado (ver arriba): reembolsás en MP y el tier cae solo
  **y la suscripción se cancela sola** (2026-08-10) — ya **no** hace falta cancelarla a mano
  como paso aparte; una sola acción (reembolsar) devuelve la plata, baja el tier y frena la
  renovación.
- **Botón de arrepentimiento** (Ley 24.240 art. 34 + Res. 424/2020): `POST /payments/withdrawal`
  (endpoint **público**, sin sesión, rate-limit 3/min). Recibe `full_name`, `email` y `reason`.
  El front tiene la página `/arrepentimiento` con formulario + links en el footer de la landing
  y en `/pricing`.
  - **La FILA en `withdrawal_requests` es el registro legal; el mail es solo la notificación**
    (migración `0015`, 2026-08-14). El orden está fijado y **no se invierte**: `db.commit()`
    **antes** de encolar `send_withdrawal_request_email`. Antes de esto el endpoint solo mandaba
    el mail y respondía 204 sin escribir nada; como `_send` traga los errores por diseño, una
    caída de Resend dejaba al cliente con un éxito falso y la solicitud sin rastro en ningún
    lado. Con un plazo legal de 10 días corridos, eso no es un mail perdido: es un
    incumplimiento que además no se puede auditar. Si el commit falla ahora propaga **500** y el
    cliente ve el error (reintenta) en vez del cartel de "listo".
  - **Panel admin**: `GET /payments/withdrawals` (paginado, filtro `pending`) y
    `PATCH /payments/withdrawals/{id}` (`{"resolved": bool}`; `false` **reabre** una cerrada por
    error). Ambos con `require_admin` a nivel **endpoint**, no de router — este módulo tiene
    rutas públicas. La página del front es `/admin/arrepentimientos` y **resalta las pendientes
    que pasaron los 10 días**.
  - **El reembolso y la cancelación de la suscripción siguen siendo manuales** en el panel de MP;
    resolver la solicitud solo cierra el registro. (Automatizar la cancelación al registrarla se
    evaluó y quedó fuera de alcance a propósito.)

**Estado (2026-07-24): legacy PROBADO, suscripciones por probar con credenciales de producción.**
`MP_ACCESS_TOKEN` y `MP_WEBHOOK_SECRET` se cargan a mano en Render (`sync: false`).

## Jobs programados (Render Cron)

Tareas que corren **fuera** del proceso web, en un **Cron Job de Render**: reusa el **mismo
Docker image**, arranca en horario, corre un comando y termina (no es un scheduler in-process;
no toca el web). Se ejecutan on-demand con **"Trigger Run"** en el dashboard. **Creados a mano
en el dashboard** (no via blueprint/`render.yaml` — se sacaron del yaml el 2026-08-04 para
evitar que Render los auto-recree en la región default al deployar). Todos en **Ohio (US East)**.

- **`scripts/notify_expiring.py`** — aviso de **vencimiento próximo** de tiers pagos. Cron
  **diario** (`schedule: "0 12 * * *"` = 12:00 UTC ≈ 09:00 AR), nombre en Render
  **`cron-corpolab3d-tier-expiry`**, comando `python -m scripts.notify_expiring`. Busca tiers
  `mensual`/`anual` **vigentes** que vencen dentro de `TIER_EXPIRY_WARNING_DAYS` (default **10**)
  y **sin aviso previo** (`UserTier.expiry_warning_sent_at IS NULL`), manda
  `send_tier_expiring_email` (CTA → `/pricing`) y estampa la marca. **Excluye usuarios con
  suscripción `authorized` activa** (MP les cobra solo, no necesitan aviso). **Idempotente**: no
  reenvía al día siguiente. La marca se **limpia** (`= None`) al renovar/pagar
  (`activate_paid_tier`) y al cambiar tier a free (`set_user_tier`), así el nuevo período vuelve
  a avisar (migración `0010`). Flag **`--dry-run`** para listar sin enviar ni estampar.
- **`scripts/cleanup_export_logs.py`** — limpieza de **logs de auditoría de exportaciones** >
  `export_log_retention_days` (default **180** = 6 meses). Cron **semanal** (`schedule: "30 13
  * * 0"` = domingos 13:30 UTC ≈ 10:30 AR), nombre en Render
  **`cron-corpolab3d-export-cleanup`**. Borra los `ExportLog` de la DB + sus `.txt` de R2
  (idempotente: key inexistente = no-op). Los `Payment` **NO se tocan** (quedan para siempre).
  Chunks de 500. Flag **`--dry-run`**. Env vars: `DATABASE_URL`, `R2_ACCOUNT_ID`,
  `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`, `SESSION_SECRET` (dummy —
  `app.config` lo exige).
- **`scripts/cleanup_expired.py`** — limpieza de **filas vencidas** de tablas efímeras:
  `sessions`, `password_reset_tokens`, `reactivation_tokens`, `login_otps`,
  `pending_registrations` (todas con
  `expires_at < now()`). Cron **semanal** (`schedule: "0 13 * * 0"` = domingos 13:00 UTC ≈
  10:00 AR), nombre en Render **`cron-corpolab3d-expired-tokens-cleanup`**. No toca R2 ni manda
  mails. Flag **`--dry-run`**. Env vars: `DATABASE_URL`, `SESSION_SECRET` (dummy).
- **Costo**: cada cron se factura aparte del web, solo por el tiempo que corre (segundos/día →
  centavos); no consumen ni reemplazan la instancia web.

**Estado (2026-08-05):** los 3 crons **DESPLEGADOS en Ohio** (migrados desde Oregon junto con el
web). Los 3 probados OK (`tier-expiry`, `export-cleanup`, `expired-tokens-cleanup` — este último
verificado el 2026-08-05: 57 sessions, 7 reset tokens, 25 OTPs, 4 pending registrations eliminados).

- **Env vars del cron = MANUALES.** Es un **servicio aparte**: las vars (`DATABASE_URL`,
  `RESEND_API_KEY`, `EMAIL_FROM`, `FRONTEND_URL`, `SESSION_SECRET`) **NO se copian del web** — se
  cargan a mano en el dashboard del cron (Environment). Se copian **iguales** a las del web, salvo
  `SESSION_SECRET` que puede ser **cualquier random** (el cron no valida sesiones, pero
  `app/config.py` lo exige al importar o crashea). **Si cambia `DATABASE_URL`/`RESEND_API_KEY`,
  actualizar en TODOS los servicios (web + crons).**

**Facturación Render (aprendido 2026-07-25):** Render **NO** tiene un tope/alerta de **gasto
total** ("avisame/cortá al llegar a $X"): esa feature no existe. El único control es el **spend
limit del Build Pipeline** (Workspace Settings → Build Pipeline → Edit), que gobierna **solo
minutos de build/pre-deploy**, no el hosting ni el runtime del cron. Starter build: **$5/1.000
min, 500 min gratis/mes**. Está en **$0** a propósito → se usan los 500 gratis y, al agotarlos,
**los builds se frenan** (no cobra de más; ~2-5 min por build → los 500 alcanzan de sobra). El
hosting es suscripción fija (web Starter ~$7/mes) → gasto predecible, muy por debajo de $20. Un
tope **duro real** sobre el total solo se logra del lado del **medio de pago** (tarjeta con
límite).

## Backup de la base (GitHub Actions → R2, 2026-10-22)

`.github/workflows/backup-db.yml`: `pg_dump` diario de la base de **producción** (Neon) en
formato custom, subido al bucket R2 **`corpolab3d-db-backups`**. Corre a las 06:17 UTC y se
puede disparar a mano con "Run workflow".

- **Por qué hace falta, si Neon ya tiene restore**: el proyecto está en el plan **Free**, con
  **6 horas** de historial. Un dato corrompido que se nota al día siguiente ya no se puede
  recuperar desde Neon. Además ese historial vive en el mismo proyecto: si se borra el proyecto
  o se compromete la cuenta, se pierde junto con la base. `payments` y `withdrawal_requests`
  hay que conservarlos por obligación fiscal y legal.
- **Por qué GitHub Actions y no un cron de Render**: Render cobra un **mínimo de $1/mes por
  cron job**, aunque corra segundos. En Actions entra en los minutos gratis del repo
  (~1 min/día). R2 (≤10 GB) y la transferencia de Neon (5 GB/mes en Free) también quedan en
  el tier gratis: la base pesa ~33 MB y el dump, pocos MB.
- **Vive solo en `main`**, como `promote.yml`: GitHub corre los `schedule` únicamente desde la
  rama default.
- **Retención: lifecycle rules del bucket, no el workflow.** `daily/` se borra a los 30 días y
  `monthly/` a los 365. La copia mensual es la **primera corrida exitosa de cada mes**, no la
  del día 1: así un fallo ese día no deja al mes sin copia.
- **Rol de solo lectura `backup_reader`** (`GRANT pg_read_all_data`), creado por SQL y no desde
  la pantalla Roles de Neon (esos nacen con `neon_superuser`). Si se filtra el secret, se pueden
  leer datos pero no escribir ni borrar. `pg_read_all_data` cubre también las tablas de
  migraciones futuras.
- **Conexión directa, sin `-pooler`**: el pooler de Neon trabaja en modo transacción y puede
  cortar el dump.
- **`PG_MAJOR` del workflow tiene que acompañar a Neon** (hoy 18). Un `pg_dump` más viejo que
  el servidor falla. Si se sube la versión de Postgres en Neon, subir esa variable.
- **Token y bucket propios**, separados de los `R2_*` del backend (exportaciones): un token
  filtrado del backend no alcanza a los backups. El token es `Object Read & Write` limitado a
  ese bucket.
- **Secrets del repo**: `BACKUP_DATABASE_URL`, `R2_BACKUP_ACCOUNT_ID`, `R2_BACKUP_ACCESS_KEY_ID`,
  `R2_BACKUP_SECRET_ACCESS_KEY`. Si uno tiene mal el nombre, llega vacío sin avisar.
- **Si falla, GitHub manda un mail** a quien modificó por última vez el `schedule`. No hay otro
  aviso.
- **Restaurar** (bajar el `.dump` de R2):
  ```bash
  pg_restore --no-owner --no-privileges --clean --if-exists --dbname="<URL destino>" corpolab3d-prod-AAAA-MM-DD.dump
  ```
  `--no-owner --no-privileges` porque el destino no tiene los mismos roles que producción.
  Probar contra QA o un Postgres local, **nunca directo contra producción** sin antes haber
  validado el archivo.

## Seguridad — invariantes a NO romper

- El token plano vive **solo** en la cookie `HttpOnly`. En DB nunca el token plano, solo su
  HMAC (`String(64)` hex). El pepper es `SESSION_SECRET` (obligatorio, fuera del repo).
- **El login de un usuario `is_admin` nunca setea cookie en un solo paso.** Siempre pasa por el
  OTP de email (`_otp_required` en `app/routers/auth.py`), sin importar `OTP_ENABLED`. Si se
  toca `login()`, no reintroducir un camino que le dé cookie a un admin sin el 2do paso.
- `UserOut` define la salida: **no agregar campos sensibles** (ni `password_hash` ni
  `created_at`). FastAPI serializa solo lo declarado en el `response_model`.
- CORS: `allow_credentials=True` + `allow_origins` con dominios **exactos** (nunca `*`; el
  navegador lo rechaza con credenciales). Configurable por `CORS_ORIGINS` en `.env`.
- `Secure` se activa solo en prod (`ENVIRONMENT=production`) o si `SameSite=none`.
- **Guard de origen** (`origin_guard.py`): en prod el backend solo contesta a requests
  que traen el header `x-origin-secret` que inyecta Cloudflare (Transform Rule en
  `api.corpolab3d.com`); si no coincide con `ORIGIN_SECRET` → **403**. Cierra el acceso
  directo a `*.onrender.com`. **Fail-open**: sin `ORIGIN_SECRET` seteada el middleware ni
  se registra (dev/local anda sin el header) y se loguea un warning al arranque. Se registra
  **antes** que `CORSMiddleware` a propósito → CORS queda outermost y un 403 sale con headers
  CORS. **`/health` está exento** (el health check de Render pega directo, sin Cloudflare).
  NO validar `CF-Ray`: Render mete todo `*.onrender.com` detrás de su propio Cloudflare, así
  que ese header aparece por las dos puertas; el único discriminador es `x-origin-secret`.
- **Anti-bot / captcha: Cloudflare Turnstile INVISIBLE, IMPLEMENTADO (2026-08-15).** Ejecuta la
  decisión que ya estaba tomada el 2026-07-24 (que descartaba reCAPTCHA). El **enforcement
  arranca APAGADO**: se despliega en modo observación y se prende aparte (ver abajo).
  - **Por qué Turnstile y no reCAPTCHA**: ya estamos en Cloudflare, es gratis sin tope útil (1M
    siteverify/mes en Free) y no necesita cuenta de Google Cloud. reCAPTCHA recortó su free tier
    a **10.000 assessments/mes el 2026-04-02** y, sin billing, pasado ese número devuelve **429 y
    deja de proteger** (tope duro, no degrada); además el score queda en 4 valores. El front,
    encima, prohíbe campos visibles extra en las pantallas de auth (ver `3D/CLAUDE.md`).
  - **Piezas**: `app/turnstile.py` (capa aislada del proveedor, calcada de `app/email.py`;
    `httpx` sync contra `challenges.cloudflare.com/turnstile/v0/siteverify`, `timeout=5` porque
    corre en el camino crítico de un login) + `require_captcha(action)` en `app/deps.py`. Cero
    dependencias nuevas.
  - **Se aplica con `dependencies=[Depends(require_captcha("..."))]` en el decorador de ruta**,
    no como parámetro del handler: así no toca ninguna firma ni choca con `@limiter.limit(...)`,
    que exige `request: Request` como primer parámetro. En **9 endpoints públicos**: `login`,
    `verify-otp`, `resend-otp`, `google`, `signup`, `verify-signup`, `forgot-password`,
    `reset-password` (todos en `auth.py`) y `POST /payments/withdrawal`. **Per-endpoint, nunca a
    nivel router**: `payments.py` mezcla rutas públicas y privadas (misma restricción que
    `require_legal_acceptance`). `POST /auth/register` queda afuera (es admin-only).
  - **El token viaja en el header `CF-Turnstile-Response`**, no en el body: cero cambios en los
    9 schemas Pydantic y una sola lectura en la dependency. `allow_headers=["*"]` en el
    `CORSMiddleware` ya lo cubre — **si algún día se enumeran los headers, hay que agregarlo o el
    preflight rechaza todas las llamadas de auth** sin un error que apunte a la causa.
  - **Dos niveles de apagado, los dos deliberados**: sin `TURNSTILE_SECRET_KEY` la dependency es
    un **no-op** total (fail-open, igual que `origin_guard.py`: dev y local andan sin configurar
    nada); con la clave pero `TURNSTILE_ENFORCE=false` **verifica y loguea pero NUNCA rechaza**.
  - **Modo observación: los fallos se loguean en WARNING y los éxitos en INFO, a propósito.**
    uvicorn deja el root logger en WARNING, así que un INFO **no se ve** en los logs de Render —
    y el único dato que importa de esta fase es cuántos requests legítimos fallarían al activar
    el enforcement. Con todo en INFO, el modo observación no observaría nada.
  - **`ok=False` con `missing-input-response` casi siempre significa que falta
    `NUXT_PUBLIC_TURNSTILE_SITE_KEY` en el build de ese entorno**, no un bot: esa var se hornea
    en build (SPA) y si falta el front deja de mandar el token sin ningún error visible, mismo
    pozo que `NUXT_PUBLIC_API_BASE`.
  - **FAIL-OPEN si Cloudflare no responde** (timeout/red): `verify()` devuelve `ok=True`
    **incluso con enforce activo**, y lo loguea con `error_codes=["unreachable"]`. Que Cloudflare
    tenga un mal día no puede dejar a nadie sin poder registrarse ni recuperar su contraseña. Un
    token inválido, en cambio, sí es `ok=False`.
  - **Se compara la `action`** que devuelve Cloudflare contra la esperada: sin eso, un token
    sacado en `/recuperar` sirve para pegarle a `/signup`. Si el widget no la manda, el chequeo
    se saltea (degrada, no rompe).
  - **Un widget por entorno** (prod y qa), con secret propio: mismo criterio que `ORIGIN_SECRET`,
    una filtración desde QA no debe servir contra producción.
  - **Sigue siendo una capa MÁS, no un reemplazo**: el OTP por email, el rate limiting de slowapi
    por `CF-Connecting-IP` y las reglas de Cloudflare siguen todas activas. Lo que agrega es
    justamente lo que faltaba: frenar una **botnet distribuida** contra los endpoints que mandan
    mail (mail-bombing / quemar la cuota de Resend), donde el rate limit por IP no sirve. Hueco
    que tapa: el Managed Challenge de Cloudflare está acotado a **fuera de LATAM**, así que hasta
    ahora los bots locales (AR/LATAM) no veían ninguna fricción.
  - **Validar en el backend es lo que hace que sirva**: un captcha que solo corre en el navegador
    se saltea con un `curl`, y el guard de origen NO protege endpoints públicos de forja.
  - **Estado (2026-08-15): desplegado y VERIFICADO en QA y en producción**, los dos con
    `TURNSTILE_ENFORCE=false`. La verificación que sirve es un probe **sin token** al endpoint
    público: si devuelve 204 **y** aparece el WARNING `missing-input-response`, la secret está
    cargada y el guard corre. Sin WARNING significa que `TURNSTILE_SECRET_KEY` **falta** y el
    guard está en no-op — y como el enforcement está apagado, los dos casos responden
    exactamente igual: **no hay ningún síntoma visible que los distinga**.
  - **Pendiente: pasar `TURNSTILE_ENFORCE=true`.** Mientras siga en `false` esto **no protege
    nada**, solo loguea. El 403 `captcha_failed` ya trae su mensaje para el usuario (ver
    "Contrato de errores"), así que el front lo muestra sin tratamiento especial. Detalle y
    orden en el `CLAUDE.md` de la raíz → "TODO / pendiente".

## Contrato de errores (2026-11-28)

**Todo error de la API responde `{"detail": "<mensaje para el usuario>", "code": "<código>"}`**,
sin excepción: los que lanza la app, los 422 de Pydantic, los 404/405 de Starlette, el 429 de
slowapi, el 403 del guard de origen y cualquier 500. El front **no escribe mensajes de error**:
muestra `detail` tal cual y decide comportamiento por `code`. Antes cada error salía con el
formato que le tocara (un 422 era una lista de objetos en inglés que el front imprimía como
JSON, el 429 venía como `{"error": "Rate limit exceeded..."}`, los textos iban sin tildes).

| Pieza | Dónde | Rol |
| --- | --- | --- |
| Catálogo | `app/errors.py` → `ERRORS` | `code → (status, mensaje)`. **Único lugar donde se escriben los textos** |
| Excepción | `ApiError("code", status_code=?, **params)` | La única que lanza la app. Los `{param}` del mensaje salen de los kwargs |
| Handlers | `register_error_handlers(app)` | `HTTPException` (incluye `ApiError` y los 404/405), `RequestValidationError`, `RateLimitExceeded` |
| 500 | `CatchAllMiddleware` | Excepción no manejada → `internal_error` + `logger.exception` |
| Candado | `pyproject.toml` → ruff `TID251` | Prohíbe importar `HTTPException` fuera de `app/errors.py` |

- **`detail` es el mensaje y `code` el identificador, en ese orden a propósito.** Se conservó
  el nombre `detail` (el nativo de FastAPI) porque el front viejo ya lo leía: apenas se
  despliega el backend, ese front recibe un texto legible aunque no conozca `code`. Lo que sí
  cambia para él es que los códigos que antes viajaban en `detail` (`premium_structure`,
  `premium_holes`, `legal_acceptance_required`, `captcha_failed`) ahora viajan en `code`, así
  que **el front se promueve ANTES que el backend** (el front nuevo tolera los dos formatos).
- **Mensajes en español con tildes, ñ y voseo**, el mismo registro que la UI ("Tenés",
  "Intentá"). La regla de "sin tildes" es solo para el chat.
- **Un error nuevo se agrega al catálogo**, no se escribe en el `raise`. El código es estable
  (el front puede ramificar por él y viaja a GA4 como `reason`), así que **no se renombra**; el
  mensaje sí se puede cambiar libremente.
- **422**: `validation_message()` arma el texto con el **primer** error: etiqueta del campo
  (`_FIELD_LABELS`) + tipo (`missing`, `string_too_short`, email inválido, etc.). Los
  `ValueError` de los `field_validator` propios (la aceptación de los legales) llegan **tal
  cual**, así que esos textos se escriben pensando en el usuario. Lo que no se puede describir
  con certeza cae a "Revisá los datos ingresados." — nunca al texto en inglés de Pydantic. Un
  campo nuevo que el usuario tipea se suma a `_FIELD_LABELS`.
- **El 500 es middleware y NO `add_exception_handler(Exception, ...)`.** Ese handler corre en
  `ServerErrorMiddleware`, que Starlette pone **por fuera** de todos los middlewares propios: el
  500 saldría sin headers CORS, el navegador lo bloquearía y el front vería un error de red en
  vez del mensaje. Por eso `main.py` registra `CatchAll → OriginGuard → CORS` (de adentro hacia
  afuera). Hay un test que lo exige (`test_errors.py`, header `access-control-allow-origin` en
  el 500).
- **Un `HTTPException` suelto que se escape** (o los 404/405 de rutas inexistentes) sale con un
  mensaje genérico por status, **nunca** con el texto del framework.
- **El 429 conserva los headers** de slowapi (`Retry-After`, `X-RateLimit-*`): el handler llama
  al mismo `_inject_headers` que el de slowapi.

## Despliegue / SameSite

`SameSite=Lax` solo manda la cookie en peticiones **same-site** (mismo dominio registrable).
- Dev (`localhost:3000` ↔ `localhost:8000`): same-site → `Lax`, sin `Secure`.
- Prod mismo dominio (`app.x.com` + `api.x.com`): `Lax` + `Secure`.
- Prod cross-site (`*.pages.dev` + `*.railway.app`): `COOKIE_SAMESITE=none` (fuerza `Secure`)
  + `CORS_ORIGINS` con el origen exacto, todo HTTPS.

El front debe llamar a la API con `credentials: "include"` para enviar/recibir la cookie.

## Producción (Cloudflare + Render + Neon)

Topología: visitante → **Cloudflare** (DNS + proxy + WAF) → **Cloudflare Pages** (front
`www.corpolab3d.com`) / **Render** (backend `api.corpolab3d.com`). DB en **Neon** (solo accesible
por `DATABASE_URL` desde Render). Cookie **host-only** (`COOKIE_DOMAIN` ausente a propósito),
`COOKIE_SAMESITE=lax` (www y api son same-site). **Render y Neon co-ubicados en Ohio (US East)**
desde 2026-08-04 (antes: Render Oregon + Neon São Paulo, ~950 ms por endpoint; ahora ~200 ms).

> **El front se mudó de Vercel a Cloudflare Pages el 2026-08-13** (motivo: Vercel Free/Hobby no
> permite uso comercial). Para el backend **no cambió nada**: `www.corpolab3d.com` ya estaba en
> `CORS_ORIGINS` y sigue siendo *same-site* con `api.corpolab3d.com`, así que la cookie `lax` viaja
> igual. Detalle completo en el `CLAUDE.md` de la raíz → "Infra / hosting".
>
> **Cuidado si alguna vez se prueba el front en un `*.pages.dev`**: `pages.dev` es otro dominio
> registrable → el request a la API es **cross-site** → la cookie `lax` NO viaja y el login no
> funciona, aunque CORS esté bien. Haría falta `COOKIE_SAMESITE=none`, que afloja la política para
> todos los usuarios de producción. Por eso la migración se hizo con cutover directo sobre `www`,
> sin staging en `pages.dev`.

- **Render deploya desde `main`, NO desde `dev`.** `dev` = staging; se promueve con el workflow
  **manual** de GitHub Actions **"Promote dev to main"** (Actions → Run workflow): corre CI sobre
  `dev` (compila + importa la app) y si pasa mergea `dev`→`main` y pushea (dispara el CD de
  Render). **No promover a mano** (un commit local se cuela a main). `promote.yml` vive **solo en
  `main`** (rama default) para que aparezca el botón.
- **Cloudflare WAF (plan Free)** — reglas activas (2026-07-24):
  - Custom rule 1 (Skip): `/.well-known/` + `/payments/webhook` → saltea todo el WAF (protege la
    renovación del cert y el webhook de MP).
  - Custom rule "Admin solo Argentina" (Block): `starts_with "/admin"` o `/ingresar` con `ip.src.country ne "AR"` (ampliada 2026-08-03).
  - Custom rule "Challenge fuera de LATAM" (Managed Challenge): acotada a `http.host eq
    "www.corpolab3d.com"` (NO api, o rompería los fetch del front con challenge) y `not cf.client.bot`.
  - Rate limiting rule (0/1 del Free): `/auth/login` POST, 5/10s → Block (borde).
  - Transform Rule: inyecta `x-origin-secret` en `api.corpolab3d.com` (el guard de origen).
  - Cupos: custom 3/5 · rate-limiting 1/1 · transform 1/10.
  - **Transform rules tras el alta de QA (2026-08-14): 3/10.** Se sumaron `Inyectar secreto de
    origen QA` (request, `api-qa.corpolab3d.com`) y `noindex QA` (**response**,
    `qa.corpolab3d.com` → `X-Robots-Tag`). Las custom rules **no** se tocaron, así que las que
    filtran por path (`/admin`, `/ingresar`, el Skip de `/payments/webhook`) **también aplican a
    los hostnames de QA**; la de "Challenge fuera de LATAM" no, porque está acotada a
    `www.corpolab3d.com`.

## Flujo de ramas (aplica igual que en el front)

**`qa` es TESTING, `dev` es STAGING.** `qa` es una rama **independiente**: no es un espejo de
`dev` y nunca se resetea contra ella.

**`feature/*` → `qa` → (Leo aprueba) → `dev` → `main`.** Se mergea la rama de feature a `qa`
para probarla en `api-qa.corpolab3d.com`; **el merge a `dev` lo pide Leo explícitamente** y
lleva la misma rama de feature, nunca `qa`.

- **Prohibido** `git push origin origin/dev:qa --force` salvo pedido explícito de Leo.
- **`dev` no se toca sin pedido explícito**, aunque el testing en `qa` haya salido bien.
- **`dev` se sincroniza solo con `main`** (2026-10-22, pedido de Leo): `update-dev.yml` mergea
  `main` en `dev` en cada push a `main` (hotfix, merge de PR). Si el merge tiene conflicto, el job
  falla sin pushear y se resuelve a mano. Es la unica excepcion a la regla de arriba: lo que entra
  a `dev` por aca ya esta en `main`.
  - **La promocion NO lo dispara**: `promote.yml` pushea a `main` con `GITHUB_TOKEN`, y un push
    hecho con ese token no dispara otros workflows. Por eso `promote.yml` tiene que hacer
    `git push origin main:dev` despues de `git push origin main`. Ese cambio va **directo en
    `main`**: `promote.yml` vive solo ahi, y agregarlo desde `dev` choca al promover.
- Cuidado extra en este repo: **`dev` no deploya nada, pero `qa` y `main` sí**, y `start.sh`
  corre `alembic upgrade head` al arrancar. O sea que **pushear a `qa` aplica las migraciones
  pendientes contra la DB Neon de QA** (y pushear a `main`, contra la de producción). No es un
  merge inocuo: si la migración es destructiva, el rollback es restaurar la DB.

Regla completa, con el porqué y el incidente que la originó, en el `CLAUDE.md` de la raíz →
"Flujo de ramas (Git)". **Es la única fuente de verdad**: si esta sección y esa difieren, manda
la de la raíz.

## Entorno de QA (2026-08-14)

Servicio Render **`backend-corpolab3d-qa`** (plan **Free**, Ohio, deploya desde la rama **`qa`**),
sirviendo `https://api-qa.corpolab3d.com` contra una DB Neon propia (`corpolab3d-qa`, Ohio).
La topología completa —front, riesgos aceptados, cómo crear un admin— vive en el `CLAUDE.md` de
la raíz → "Entorno de QA". Acá va solo lo que hace al backend.

- **Creado A MANO en el dashboard, NO por `render.yaml`.** Ese blueprint declara
  `name: backend-corpolab3d` y `plan: starter`: aplicarlo reconciliaría el servicio de
  **producción**, no crearía uno nuevo. Mismo criterio que los crons desde 2026-08-04.
- **Env vars propias**: `DATABASE_URL` (Neon QA), `SESSION_SECRET` (propio),
  `CORS_ORIGINS=["https://qa.corpolab3d.com"]`, `FRONTEND_URL=https://qa.corpolab3d.com`,
  `BACKEND_URL=https://api-qa.corpolab3d.com`, `ORIGIN_SECRET` (hex propio),
  `REDIS_URL=...:6379/1`, `R2_*` (bucket y token propios), `RESEND_API_KEY` (key propia) y
  `EMAIL_FROM=CorpoLab 3D QA <no-reply@corpolab3d.com>`. **`MP_*` sin cargar** → `/payments/*`
  responde 503 en QA (ver TODO de la raíz).
- **`ENVIRONMENT=production` también acá**, para que la cookie salga con `Secure` igual que en
  producción. Ver el porqué en el `CLAUDE.md` de la raíz.
- **El plan Free no tiene shell.** `scripts/create_admin.py` y cualquier script puntual se corren
  **locales contra Neon QA** con la imagen de compose (`docker run --env-file ...`). Los crons
  **no** existen en QA: si hiciera falta probar uno, mismo camino.
- **Free duerme a los 15 min de inactividad**: el primer request paga ~40-50 s de arranque en
  frío, encima del autosuspend de Neon. Cloudflare corta a los 100 s con **524**, así que un 524
  aislado en el primer hit del día no es un bug del backend.
- **El guard de origen funciona igual que en prod, con secreto propio.** Verificado el
  2026-08-14: `api-qa.corpolab3d.com/auth/me` → **401**,
  `backend-corpolab3d-qa.onrender.com/auth/me` → **403**.
- **Sin `RESEND_API_KEY`, los 13 `send_*` loguean el link/código en vez de enviar** (el guard
  mira solo la key, no `ENVIRONMENT`). Es una red de contención útil mientras se prueba lógica:
  imposible mandarle un mail a un cliente por un typo. Al cargar la key esa red desaparece.

## Correo del dominio (corpolab3d.com)

Setup hecho el **2026-07-24**. Dos piezas **separadas** que conviven sin pisarse (recibir usa
**MX en la raiz**; enviar usa **TXT + MX en el subdominio `send`**).

**Recepcion** → **Cloudflare Email Routing** (gratis en todos los planes; solo **reenvia**, no da
casilla propia). **HECHO y probado** (llegan los mails):
- `info@corpolab3d.com` y `support@corpolab3d.com` → reenvian a `leocueto1999@gmail.com`.
- **Catch-all activo** → misma bandeja (cubre typos: `suport@`, `ifno@`, etc.).
- El "Email Sending" nativo de Cloudflare NO se usa (Beta + exige plan Workers Pago).

**Envio (app)** → **Resend** (ya integrado en `app/email.py`: reset password + OTP). Dominio
`corpolab3d.com` **verificado**. Sender **`no-reply@corpolab3d.com`** via `EMAIL_FROM` (default
igual en `app/config.py`; en prod manda la env de Render).

**Responder como info@/support@** → Gmail "Enviar como" via **SMTP de Resend**
(`smtp.resend.com:465`, user `resend`, pass = API key de Resend).

Registros DNS en Cloudflare (todos **DNS-only** / nube gris; MX y TXT ni se proxean):

| Origen | Type | Name | Value (resumen) |
| --- | --- | --- | --- |
| Email Routing | MX ×3 | `corpolab3d.com` (raiz) | `route1/2/3.mx.cloudflare.net` |
| Email Routing | TXT (SPF) | `corpolab3d.com` (raiz) | `v=spf1 include:_spf.mx.cloudflare.net ~all` |
| Email Routing | TXT (DKIM) | `cf2024-1._domainkey` | firma del reenvio |
| Resend | TXT (DKIM) | `resend._domainkey` | `p=MIG...` |
| Resend | MX | `send` | `feedback-smtp...amazonses.com` (prio 10) |
| Resend | TXT (SPF) | `send` | `v=spf1 include:amazonses.com ~all` |
| Resend | TXT (DMARC) | `_dmarc` | `v=DMARC1; p=reject;` |

> **No pisar el SPF de la raiz** (Email Routing): el SPF de Resend vive en el subdominio `send`,
> no en la raiz. Con el dominio verificado en Resend ya **no hay bloqueo tecnico para activar el
> OTP de login** (`OTP_ENABLED`); esa activacion queda como decision aparte. DMARC en
> `p=reject` (endurecido a reject 2026-08-06; antes quarantine desde 2026-08-03). El WAF no interviene (el mail va por MX/SMTP, no HTTP).

**Estado (2026-07-24):** recepcion (info/support/soporte/contacto/ventas + catch-all APAGADO →
las inexistentes rebotan) **probada OK**. Dominio en Resend **verificado**. `EMAIL_FROM` en Render
= `no-reply@corpolab3d.com`. **Envio real VERIFICADO**: un `forgot-password` de prod llego
`From: no-reply@corpolab3d.com` con **SPF+DKIM+DMARC = PASS**. Frontend actualizado: landing y
paginas legales apuntan a `contacto@corpolab3d.com` (rama `fix/contacto-emails` mergeada a `dev`).
**Pendiente** (ver "TODO / pendiente"): Gmail "Enviar como" — hecho para `info@` y `contacto@`
(2026-08-10), falta `support@`, `soporte@` y `ventas@`. La API key `gmail-smtp` de Resend esta
en Bitwarden. Los
templates branded de los mails (header/footer + tema claro, Jinja2 en `app/mailing/`) ya están
**HECHOS** (2026-07-24); verificación visual en Gmail/Outlook **OK** (2026-08-03).

## Convenciones / cuidados

- **Respuestas al usuario (chat)**: español SIN tildes/acentos (ej. "Confirmas"). Solo el chat,
  no el código ni estos docs.
- Lógica de validación de sesión: **una sola** (`get_current_user`); no duplicarla por endpoint.
- Cambios de schema → nueva migración Alembic en `alembic/versions/`, no editar la `0001`.
- **CI (`.github/workflows/quality-check.yml`, 2026-10-22)**: corre en cada PR y en cada push a
  `dev`/`qa`/`main`, con dos jobs.
  - **`lint`**: `ruff check`. La config vive en `pyproject.toml`, que es solo de herramientas:
    no hay paquete y no toca el build de Docker. **`B008` va ignorada a propósito**: es
    `Depends()` como default, el patrón de FastAPI. `alembic/versions` queda excluida porque
    las migraciones aplicadas no se reescriben por estilo. Ruff va con **pin exacto** en
    `requirements-dev.txt`: una versión nueva puede sumar reglas y poner el CI en rojo sin que
    haya cambiado el código. Para subirla, se cambia el pin y se arregla lo que aparezca en el
    mismo PR.
  - **`migrations`**: Postgres 16 de servicio. Corre `alembic upgrade head` sobre una DB vacía,
    después `alembic check` y al final `downgrade base` + `upgrade head`. Es lo único que prueba
    las migraciones antes de que `start.sh` las aplique en QA o producción. **`alembic check`
    falla si se cambia `models.py` sin escribir la migración**, y la ida y vuelta asegura que
    cada `downgrade()` sirva para revertir.
  - **No hay `ruff format`, ni mypy, ni tests, a propósito**: el formato reescribía 34 de 47
    archivos de una.
- `psycopg[binary]` en local (Windows/glibc) y en el contenedor (hay wheels musllinux; trae
  `libpq` embebida — psycopg puro falla en Alpine por `ctypes.find_library`).

## TODO / pendiente

> **Los TODO viven todos en el `CLAUDE.md` de la raíz** (`../CLAUDE.md` → "TODO / pendiente
> (repo)"), unificados con los del front. No agregar pendientes acá: se duplican y se
> desincronizan. Lo que sí va en este archivo es **cómo funciona** el backend; el qué falta,
> arriba.
