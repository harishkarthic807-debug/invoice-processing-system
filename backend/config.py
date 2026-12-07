import os
from urllib.parse import urlsplit


APP_ENV = os.getenv("APP_ENV", "production").strip().lower()
if APP_ENV not in {"development", "production"}:
    raise RuntimeError("APP_ENV must be either 'development' or 'production'.")

_LOCAL_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
)


def _configured_origins() -> tuple[str, ...]:
    configured = [
        origin.strip()
        for origin in os.getenv("CORS_ORIGINS", "").split(",")
        if origin.strip()
    ]
    if not configured and APP_ENV == "development":
        configured = list(_LOCAL_ORIGINS)

    origins = []
    for origin in configured:
        parsed = urlsplit(origin)
        if (
            origin == "*"
            or parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
            or (APP_ENV == "production" and parsed.scheme != "https")
        ):
            raise RuntimeError(
                "CORS_ORIGINS must contain exact origins without paths; production origins must use HTTPS."
            )
        origins.append(origin.rstrip("/"))
    return tuple(dict.fromkeys(origins))


ALLOWED_ORIGINS = _configured_origins()
