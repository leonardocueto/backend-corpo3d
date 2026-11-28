"""Contrato de errores de la API: TODO error sale como

    {"detail": "<mensaje para el usuario>", "code": "<codigo_estable>"}

- `detail` es el texto que el front MUESTRA tal cual (en español, con tildes y
  voseo, el mismo registro que la UI). El front no escribe mensajes de error: los
  escribe el backend, aca.
- `code` es para que el front DECIDA comportamiento (abrir el modal de upsell, el de
  "sin intentos", etc.). Nunca se muestra. Es un catalogo cerrado, asi que tambien
  es seguro mandarlo a analitica como `reason` (no arrastra contenido del usuario).

Se conserva el nombre `detail` (el nativo de FastAPI) a proposito: el front viejo
ya lee `data.detail`, asi que recibe el mensaje legible aunque todavia no conozca
`code`.

Piezas:
- `ERRORS`: catalogo `code -> (status, mensaje)`. Es el UNICO lugar donde se
  escriben los textos. Un error nuevo se agrega aca y se lanza con `ApiError`.
- `ApiError`: la unica excepcion HTTP que lanza la app. `fastapi.HTTPException`
  suelto esta prohibido por la regla TID251 de ruff (ver `pyproject.toml`).
- `register_error_handlers`: normaliza tambien lo que NO lanza la app (422 de
  Pydantic, 404/405 de Starlette, 429 de slowapi) para que ningun texto del
  framework, en ingles, llegue al usuario.
- `CatchAllMiddleware`: convierte una excepcion no manejada en un 500 con el mismo
  formato. Es middleware y no `add_exception_handler(Exception, ...)` porque ese
  handler corre en `ServerErrorMiddleware`, POR FUERA de CORS: el 500 saldria sin
  headers CORS, el navegador lo bloquearia y el front veria un error de red.
"""

import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("app.errors")

# code -> (status HTTP, mensaje). Los mensajes con `{param}` se completan con los
# kwargs de ApiError (str.format).
ERRORS: dict[str, tuple[int, str]] = {
    # --- Sesion / autenticacion ---
    "not_authenticated": (401, "Tenés que iniciar sesión para continuar."),
    "session_invalid": (401, "Tu sesión no es válida. Ingresá de nuevo."),
    "session_expired": (401, "Tu sesión expiró. Ingresá de nuevo."),
    "account_inactive": (403, "Tu cuenta está desactivada."),
    # Baja pedida por el propio usuario: el front ofrece reactivarla por mail.
    "account_deactivated": (403, "Diste de baja esta cuenta. Podés reactivarla por correo."),
    "admin_self_deactivate": (403, "Una cuenta de administrador no puede darse de baja."),
    "invalid_credentials": (401, "Correo o contraseña incorrectos."),
    "otp_invalid": (400, "El código es inválido o expiró."),
    "token_invalid": (400, "El enlace no es válido o expiró. Pedí uno nuevo."),
    "email_taken": (409, "Ese correo ya está registrado."),
    "wrong_current_password": (400, "La contraseña actual es incorrecta."),
    "google_invalid": (401, "No pudimos validar tu cuenta de Google. Intentá de nuevo."),
    "google_unverified": (401, "Tu cuenta de Google no tiene el correo verificado."),
    "captcha_failed": (
        403,
        "No pudimos verificar que seas una persona. Recargá la página e intentá de nuevo.",
    ),
    # --- Permisos ---
    "legal_acceptance_required": (
        403,
        "Tenés que aceptar los Términos y Condiciones y la Política de Privacidad vigentes para continuar.",
    ),
    "admin_required": (403, "No tenés permisos para realizar esta acción."),
    "paid_required": (403, "Esta función está disponible en los planes pagos."),
    # --- Exportaciones ---
    "no_attempts": (403, "No te quedan exportaciones disponibles esta semana."),
    "premium_structure": (403, "Esta estructura está disponible en los planes pagos."),
    "premium_holes": (403, "Los agujeros son una funcionalidad de los planes pagos."),
    "export_invalid_path": (400, "No se pudo armar la exportación: hay un archivo con un nombre inválido."),
    "export_invalid_type": (400, "No se pudo armar la exportación: hay un tipo de archivo no permitido."),
    "export_invalid_count": (400, "No se pudo armar la exportación: la cantidad de archivos no es válida."),
    "export_duplicate_path": (400, "No se pudo armar la exportación: hay archivos repetidos."),
    "export_too_large": (413, "La exportación es demasiado grande. Probá con un diseño más chico."),
    "export_empty": (400, "No se pudo armar la exportación: no hay archivos para descargar."),
    "attempts_unlimited_user": (400, "No se pueden cargar exportaciones a un usuario ilimitado."),
    # --- Disenos guardados ---
    "design_name_required": (422, "Ponele un nombre al proyecto para guardarlo."),
    "design_not_found": (404, "No encontramos ese diseño."),
    "design_limit": (409, "Llegaste al límite de {max} diseños guardados. Borrá alguno para guardar uno nuevo."),
    # --- Panel admin ---
    "user_not_found": (404, "No encontramos ese usuario."),
    "self_admin_removal": (400, "No podés quitarte tu propio permiso de administrador."),
    "self_deactivate": (400, "No podés desactivar tu propio usuario."),
    "self_delete": (400, "No podés eliminar tu propio usuario."),
    "tier_admin": (400, "No se puede asignar un plan a un administrador: ya es ilimitado."),
    "withdrawal_not_found": (404, "No encontramos esa solicitud."),
    # --- Pagos ---
    "payments_unavailable": (503, "Los pagos no están disponibles en este momento. Intentá más tarde."),
    "subscription_exists": (409, "Ya tenés una suscripción activa."),
    "subscription_not_found": (404, "No tenés una suscripción activa."),
    "subscription_create_failed": (502, "No se pudo iniciar la suscripción. Intentá de nuevo."),
    "subscription_cancel_failed": (502, "No se pudo cancelar la suscripción. Intentá de nuevo."),
    "payment_create_failed": (502, "No se pudo iniciar el pago. Intentá de nuevo."),
    # Lo consume Mercado Pago, no una persona.
    "webhook_signature_invalid": (401, "Firma inválida."),
    # --- Infra / genericos ---
    "service_unavailable": (503, "El servicio no está disponible en este momento. Intentá de nuevo en unos minutos."),
    "forbidden_origin": (403, "Acceso no permitido."),
    "validation_error": (422, "Revisá los datos ingresados."),
    "rate_limited": (429, "Demasiados intentos. Esperá un momento y probá de nuevo."),
    "bad_request": (400, "No se pudo procesar el pedido. Revisá los datos e intentá de nuevo."),
    "unauthorized": (401, "Tenés que iniciar sesión para continuar."),
    "forbidden": (403, "No tenés permisos para realizar esta acción."),
    "not_found": (404, "No encontramos lo que buscabas."),
    "method_not_allowed": (405, "Operación no permitida."),
    "payload_too_large": (413, "El contenido enviado es demasiado grande."),
    "internal_error": (500, "Ocurrió un error inesperado. Intentá de nuevo más tarde."),
}

# Para un HTTPException que NO es ApiError (los 404/405 de Starlette, o algo que se
# escape del candado de ruff): mensaje por status, NUNCA el texto del framework.
_CODE_BY_STATUS: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    413: "payload_too_large",
    422: "validation_error",
    429: "rate_limited",
    503: "service_unavailable",
}


class ApiError(HTTPException):
    """Error HTTP de la app. `code` debe existir en `ERRORS`; `status_code` pisa el
    status del catalogo en los pocos casos donde el mismo error usa otro (ej.
    `account_inactive` es 401 cuando invalida una sesion y 403 en el login).
    Los kwargs completan los `{param}` del mensaje."""

    def __init__(
        self,
        code: str,
        *,
        status_code: int | None = None,
        headers: dict[str, str] | None = None,
        **params: Any,
    ) -> None:
        default_status, template = ERRORS[code]
        self.code = code
        super().__init__(
            status_code=status_code or default_status,
            detail=template.format(**params) if params else template,
            headers=headers,
        )


def error_body(code: str, message: str | None = None) -> dict[str, str]:
    """Body del contrato. Sin `message`, el del catalogo."""
    return {"detail": message if message is not None else ERRORS[code][1], "code": code}


def error_response(
    code: str,
    *,
    status_code: int | None = None,
    message: str | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        error_body(code, message),
        status_code=status_code or ERRORS[code][0],
        headers=headers,
    )


# --- 422: errores de validacion de Pydantic, traducidos ---

# Campo -> como nombrarlo en una oracion (con articulo; se capitaliza al empezar).
_FIELD_LABELS: dict[str, str] = {
    "email": "el correo electrónico",
    "password": "la contraseña",
    "new_password": "la contraseña nueva",
    "current_password": "la contraseña actual",
    "full_name": "el nombre",
    "name": "el nombre",
    "code": "el código",
    "reason": "el motivo",
    "amount": "la cantidad",
    "plan": "el plan",
    "tier": "el plan",
}


def _capitalize(text: str) -> str:
    return text[:1].upper() + text[1:]


def validation_message(errors: list[dict[str, Any]]) -> str:
    """Mensaje legible a partir del PRIMER error de validacion. Si no se puede
    describir con certeza, cae al generico: es preferible "Revisá los datos" a
    mostrarle al usuario el texto en ingles de Pydantic."""
    fallback = ERRORS["validation_error"][1]
    if not errors:
        return fallback

    err = errors[0]
    err_type = err.get("type", "")
    ctx = err.get("ctx") or {}
    loc = err.get("loc") or ()
    field = str(loc[-1]) if loc else ""
    label = _FIELD_LABELS.get(field)

    # ValueError de un field_validator propio (ej. aceptacion de los legales): el
    # texto lo escribimos nosotros y ya es para el usuario.
    if err_type == "value_error" and isinstance(ctx.get("error"), ValueError):
        return str(ctx["error"]) or fallback

    if label is None:
        return fallback

    if err_type == "value_error" and field == "email":
        return "El correo electrónico no es válido."
    if err_type == "missing":
        return f"Falta completar {label}."
    if err_type == "string_too_short" and "min_length" in ctx:
        n = ctx["min_length"]
        return f"{_capitalize(label)} debe tener al menos {n} caracter{'es' if n != 1 else ''}."
    if err_type == "string_too_long" and "max_length" in ctx:
        n = ctx["max_length"]
        return f"{_capitalize(label)} no puede tener más de {n} caracter{'es' if n != 1 else ''}."
    if err_type == "literal_error":
        return f"{_capitalize(label)} no es una opción válida."
    if err_type in ("greater_than_equal", "greater_than") and ctx:
        limit = ctx.get("ge", ctx.get("gt"))
        return f"{_capitalize(label)} debe ser mayor o igual a {limit}."
    if err_type in ("less_than_equal", "less_than") and ctx:
        limit = ctx.get("le", ctx.get("lt"))
        return f"{_capitalize(label)} debe ser menor o igual a {limit}."
    return f"{_capitalize(label)} tiene un valor inválido."


# --- Handlers ---


async def _http_exception_handler(request: Request, exc: StarletteHTTPException) -> Response:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code in ERRORS:
        return error_response(code, status_code=exc.status_code, message=str(exc.detail), headers=exc.headers)
    fallback_code = _CODE_BY_STATUS.get(exc.status_code)
    if fallback_code is None:
        fallback_code = "internal_error" if exc.status_code >= 500 else "bad_request"
    return error_response(fallback_code, status_code=exc.status_code, headers=exc.headers)


async def _validation_exception_handler(request: Request, exc: RequestValidationError) -> Response:
    errors = list(exc.errors())
    logger.debug("validation error %s %s: %s", request.method, request.url.path, errors)
    return error_response("validation_error", message=validation_message(errors))


async def _rate_limit_handler(request: Request, exc: RateLimitExceeded) -> Response:
    response = error_response("rate_limited")
    # Igual que el handler de slowapi: agrega Retry-After / X-RateLimit-*.
    view_rate_limit = getattr(request.state, "view_rate_limit", None)
    if view_rate_limit is not None:
        response = request.app.state.limiter._inject_headers(response, view_rate_limit)
    return response


def register_error_handlers(app: FastAPI) -> None:
    # RateLimitExceeded hereda de HTTPException: Starlette resuelve por MRO, asi
    # que su handler especifico gana sobre el generico.
    app.add_exception_handler(RateLimitExceeded, _rate_limit_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_exception_handler)


class CatchAllMiddleware:
    """Excepcion no manejada -> 500 con el contrato de errores. ASGI puro (no
    BaseHTTPMiddleware) para no interferir con streaming ni background tasks.

    Se registra PRIMERO (queda innermost de los middlewares propios) para que CORS
    lo envuelva y el 500 salga con headers CORS. Solo responde si la respuesta
    todavia no empezo: si ya salieron los headers no hay nada que reemplazar y la
    excepcion se re-lanza (la loguea uvicorn)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = False

        async def _send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, _send)
        except Exception:
            if started:
                raise
            logger.exception("error no manejado en %s %s", scope.get("method"), scope.get("path"))
            response = error_response("internal_error")
            await response(scope, receive, send)
