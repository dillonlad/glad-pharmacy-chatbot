import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Security, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer
from logging import StreamHandler, DEBUG, INFO, getLogger, Logger

from config import get_config
from components import redis_client
from routers.chatbot.api_router import router as chatbot_router
from routers.orders.api_router import router as orders_router
from routers.updates.api_router import router as updates_router
from routers.whatsapp.api_router import router as whatsapp_router
from routers.webhooks.api_router import router as webhooks_router
from routers.forms.api_router import router as forms_router
from routers.subscriptions.api_router import router as subscriptions_router
from routers.voicemails.api_router import router as voicemails_router
from routers.staff import router as staff_router
from routers.calendar.api_router import router as calendar_router
from routers.passport.api_router import router as passport_router
from routers.products.api_router import router as products_router
from routers.metrics.api_router import router as metrics_router
from routers.check_ins.api_router import router as check_ins_router
from routers.kpis.api_router import router as kpis_router
from routers.coupons.api_router import router as coupons_router
from routers.website.api_router import router as website_router


from pydantic import BaseModel

from auth import verify_token
from sqs_client import start_listeners, stop_listeners


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Waits on the WhatsApp and voicemail queues while the API runs.
    """

    listeners = start_listeners()
    yield
    await asyncio.to_thread(stop_listeners, listeners)


def create_app_uvicorn() -> FastAPI:
    """
    Creates a FastAPI app configured for Uvicorn.
    """

    return create_app(getLogger("uvicorn"))


def create_app(logger: Logger = None) -> FastAPI:
    """
    Creates the FastAPI app.

    :return: FastAPI app.
    """

    # Get config.
    config = get_config()

    # Set OpenAPI route.
    openapi_url = "/openapi.json"
    docs_url = "/docs"
    redoc_url = "/redoc"

    # Create app.
    app = FastAPI(
        title=config.APP_NAME,
        debug=config.DEBUG,
        version=config.VERSION,
        openapi_url=openapi_url,
        docs_url=docs_url,
        redoc_url=redoc_url,
        lifespan=lifespan,
    )

    # Sort out logger.
    if logger is None:
        logger = getLogger("fastapi")
        handler = StreamHandler(stdout)
        logger.addHandler(handler)
    logger.setLevel(DEBUG if config.DEBUG else INFO)

    # Add custom exception handlers here

    # Wire up routes.
    app.include_router(chatbot_router)
    app.include_router(updates_router)
    app.include_router(orders_router)
    app.include_router(whatsapp_router)
    app.include_router(webhooks_router)
    app.include_router(forms_router)
    app.include_router(subscriptions_router)
    app.include_router(voicemails_router)
    app.include_router(staff_router)
    app.include_router(calendar_router)
    app.include_router(passport_router)
    app.include_router(products_router)
    app.include_router(coupons_router)
    app.include_router(metrics_router)
    app.include_router(check_ins_router)
    app.include_router(kpis_router)
    app.include_router(website_router)

    # Set CORS access (Allows access from a front-end hosted on a separate domain)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.ORIGINS,
        allow_credentials=config.ALLOW_CREDENTIALS,
        allow_methods=config.ALLOWED_METHODS,
        allow_headers=config.ALLOWED_HEADERS,
    )

    redis_client.initialise()

    return app
