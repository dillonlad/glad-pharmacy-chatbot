from fastapi import HTTPException
from pydantic_settings import BaseSettings


class Config(BaseSettings):
    # Basic app env vars
    APP_NAME: str = "Glad Pharmacy API"
    VERSION: str = "0.0.0"
    DEBUG: bool = False

    # CORS env vars
    ALLOWED_METHODS: list[str] = ["*"]
    ALLOWED_HEADERS: list[str] = ["*"]
    ORIGINS: list[str] = ["http://127.0.0.1:3000", "http://localhost:3000", "http://localhost:5173"]
    ALLOW_CREDENTIALS: bool = True

    cash_up_secret_arn: str

    # Online shop. Off by default so the live API can deploy before the shop is ready;
    # set ecommerce_enabled=true (or ECOMMERCE_ENABLED=true) to turn it on.
    ecommerce_enabled: bool = False

def get_config():
    return Config()


def require_ecommerce():
    """
    FastAPI dependency for shop routes: answers 503 while ecommerce_enabled is off.
    Use as `APIRouter(dependencies=[Depends(require_ecommerce)])` or on a single route.
    """
    if not get_config().ecommerce_enabled:
        raise HTTPException(status_code=503, detail="The online shop isn't available yet.")
