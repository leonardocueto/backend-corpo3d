"""Contrato de errores (app/errors.py): TODO error responde
`{"detail": <mensaje para el usuario>, "code": <codigo>}`, incluidos los que no
lanza la app (422 de Pydantic, 404 de Starlette, 429 de slowapi, 500)."""

import pytest

from app.errors import ERRORS, ApiError, validation_message


def _assert_contract(res, status: int, code: str) -> dict:
    assert res.status_code == status, res.text
    body = res.json()
    assert body["code"] == code
    assert isinstance(body["detail"], str) and body["detail"]
    return body


def test_catalogo_bien_formado():
    for code, (status, message) in ERRORS.items():
        assert code.isidentifier() and code == code.lower(), code
        assert 400 <= status < 600, code
        assert message.strip(), code


def test_api_error_formatea_parametros_y_permite_pisar_el_status():
    exc = ApiError("design_limit", max=50)
    assert exc.status_code == 409 and "50" in exc.detail and exc.code == "design_limit"
    assert ApiError("account_inactive", status_code=401).status_code == 401


def test_email_con_dominio_reservado_da_mensaje_legible(client):
    """El caso que destapo todo: `example.test` lo rechaza email-validator y el front
    imprimia la lista cruda de Pydantic, en ingles."""
    res = client.post("/auth/login", json={"email": "x@example.test", "password": "una-clave"})
    body = _assert_contract(res, 422, "validation_error")
    assert body["detail"] == "El correo electrónico no es válido."


def test_validacion_de_largo_minimo(client):
    res = client.post(
        "/auth/signup",
        json={"email": "a@example.com", "password": "corta", "accepted_terms": True, "accepted_privacy": True},
    )
    body = _assert_contract(res, 422, "validation_error")
    assert body["detail"] == "La contraseña debe tener al menos 8 caracteres."


def test_validator_propio_llega_tal_cual(client):
    res = client.post(
        "/auth/signup",
        json={"email": "a@example.com", "password": "clave-larga-123", "accepted_privacy": True},
    )
    body = _assert_contract(res, 422, "validation_error")
    assert body["detail"] == "Tenés que aceptar los Términos y Condiciones."


def test_campo_desconocido_cae_al_mensaje_generico():
    errors = [{"type": "uuid_parsing", "loc": ("path", "user_id"), "msg": "Input should be a valid UUID"}]
    assert validation_message(errors) == ERRORS["validation_error"][1]
    assert validation_message([]) == ERRORS["validation_error"][1]


def test_sin_sesion_da_not_authenticated(client):
    _assert_contract(client.get("/auth/me"), 401, "not_authenticated")


def test_credenciales_invalidas(client, make_user):
    user = make_user()
    res = client.post("/auth/login", json={"email": user.email, "password": "otra-clave-999"})
    body = _assert_contract(res, 401, "invalid_credentials")
    assert body["detail"] == "Correo o contraseña incorrectos."


def test_ruta_inexistente_no_devuelve_texto_del_framework(client):
    body = _assert_contract(client.get("/no-existe"), 404, "not_found")
    assert body["detail"] != "Not Found"


def test_metodo_no_permitido(client):
    _assert_contract(client.delete("/health"), 405, "method_not_allowed")


def test_rate_limit_responde_con_el_contrato(client):
    """El limiter esta apagado en la suite (conftest): se prende solo aca."""
    from app.ratelimit import limiter

    limiter.reset()
    limiter.enabled = True
    try:
        last = None
        for _ in range(10):  # /auth/login: 5/minute
            last = client.post("/auth/login", json={"email": "a@example.com", "password": "una-clave"})
            if last.status_code == 429:
                break
        body = _assert_contract(last, 429, "rate_limited")
        assert "Rate limit" not in body["detail"]
    finally:
        limiter.enabled = False
        limiter.reset()


@pytest.fixture
def boom_route():
    """Monta una ruta que explota, para probar el catch-all sin tocar la app real."""
    from app.main import app

    path = "/__test_boom"

    @app.get(path)
    def _boom():
        raise RuntimeError("detalle interno que NO tiene que llegar al usuario")

    try:
        yield path
    finally:
        app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", None) != path]


def test_excepcion_no_manejada_da_500_con_contrato_y_cors(client, boom_route):
    from app.config import settings

    origin = settings.cors_origins[0] if settings.cors_origins else "http://localhost:3001"
    res = client.get(boom_route, headers={"Origin": origin})
    body = _assert_contract(res, 500, "internal_error")
    assert "detalle interno" not in body["detail"]
    # El catch-all va DENTRO de CORS: sin este header el navegador bloquea la
    # respuesta y el front lo ve como un error de red.
    assert res.headers.get("access-control-allow-origin") == origin
