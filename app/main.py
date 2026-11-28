import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.errors import CatchAllMiddleware, register_error_handlers
from app.origin_guard import OriginGuardMiddleware
from app.ratelimit import limiter
from app.routers import auth, designs, exports, payments, tiers, users
from app.timing import RequestStartMiddleware

logger = logging.getLogger("app.main")

app = FastAPI(title="Dashboard API")

# Rate limiting (slowapi): los limites por endpoint se declaran con
# @limiter.limit(...) en los routers. El handler del 429 vive con el resto en
# app/errors.py.
app.state.limiter = limiter

# Contrato de errores: todo error sale como {"detail": <mensaje>, "code": <codigo>}
# (ver app/errors.py), incluidos los 422 de Pydantic, los 404/405 de Starlette y
# el 429 de slowapi.
register_error_handlers(app)

# OJO al orden de los middlewares: add_middleware ANTEPONE, o sea el ULTIMO
# agregado queda outermost. Queda CatchAll -> OriginGuard -> CORS (de adentro hacia
# afuera), asi CORS envuelve tanto al 500 del catch-all como al 403 del guard y los
# dos salen con headers CORS (sin ellos el navegador los reporta como error de red).
app.add_middleware(CatchAllMiddleware)

# Marca de inicio del request para `Server-Timing` (ver `app/timing.py`). Va PRIMERO,
# o sea innermost: no responde nada, asi que no cambia el orden de guard y CORS, y
# sigue estampando antes de que se reciba el body.
app.add_middleware(RequestStartMiddleware)

# Guard de origen: solo se activa si ORIGIN_SECRET esta seteada (FAIL-OPEN
# deliberado para dev/local y para el rollout: se deploya inactivo y se prende
# cargando la var en Render).
if settings.origin_secret:
    app.add_middleware(OriginGuardMiddleware, secret=settings.origin_secret)
else:
    logger.warning("ORIGIN_SECRET ausente: guard de origen DESACTIVADO")

# CORS para cookies: NO se puede usar "*" junto con allow_credentials=True.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,   # orígenes explícitos del front
    allow_origin_regex=settings.effective_cors_origin_regex,  # dev: cualquier puerto localhost
    allow_credentials=True,                # permite enviar/recibir la cookie
    allow_methods=["*"],
    allow_headers=["*"],
    # Sin esto el front no puede leer los tiempos por etapa de `/exports/download`
    # (CORS solo expone por default un puñado de headers "simples").
    expose_headers=["Server-Timing"],
)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(exports.router)
app.include_router(tiers.router)
app.include_router(designs.router)
app.include_router(payments.router)


@app.get("/health")
def health():
    result: dict = {"status": "ok"}
    if settings.redis_url:
        from app.redis import ping_redis

        result["redis"] = "ok" if ping_redis() else "unreachable"
    return result
