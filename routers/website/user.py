"""
Website customer accounts: GET/PUT /website/user.

Signed-in customers send their Cognito access token from the website's user pool (app client
"GladWebsite", not the staff pool in auth.py) as "Authorization: Bearer <token>", on top of the
router's x-access-key. The token's "sub" is the customer's id; email and password stay in Cognito.
"""

from functools import lru_cache
from logging import getLogger
from typing import Optional

import jwt
from fastapi import APIRouter, Depends, HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic_settings import BaseSettings
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import get_db
from database.models import WebsiteUsers
from routers.website.data_structures import WebsiteUserIn, WebsiteUserOut

logger = getLogger("fastapi")


class WebsiteCognitoSettings(BaseSettings):

    class Config:
        env_prefix = "website_cognito_"
        case_sensitive = False

    # WEBSITE_COGNITO_USERPOOL_ID / WEBSITE_COGNITO_CLIENT_ID. Unset: every request here gets a 503.
    userpool_id: Optional[str] = None
    client_id: Optional[str] = None
    region: str = "eu-west-2"


bearer = HTTPBearer(auto_error=False)


@lru_cache(maxsize=4)
def _signing_keys(jwks_url: str) -> jwt.PyJWKClient:
    """One cached key fetcher per pool, so Cognito's public keys aren't downloaded on every request."""
    return jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=3600, timeout=10)


def _unauthorised(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def verify_customer_token(credentials: Optional[HTTPAuthorizationCredentials] = Security(bearer)) -> str:
    """Checks a website customer's Cognito access token and returns their Cognito id (sub)."""

    settings = WebsiteCognitoSettings()
    if not settings.userpool_id or not settings.client_id:
        raise HTTPException(status_code=503, detail="Website accounts are not configured.")
    if credentials is None:
        raise _unauthorised("Sign in first.")

    issuer = f"https://cognito-idp.{settings.region}.amazonaws.com/{settings.userpool_id}"
    token = credentials.credentials
    try:
        key = _signing_keys(f"{issuer}/.well-known/jwks.json").get_signing_key_from_jwt(token).key
        # Access tokens carry client_id rather than aud, so the audience is checked by hand below.
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=issuer,
            options={"require": ["exp", "iat", "iss", "sub", "token_use"], "verify_aud": False},
        )
    except jwt.ExpiredSignatureError:
        raise _unauthorised("Token expired")
    except jwt.PyJWKClientConnectionError:
        logger.exception("Couldn't fetch the website user pool's signing keys")
        raise HTTPException(status_code=503, detail="Sign-in check unavailable. Try again shortly.")
    except (jwt.InvalidTokenError, jwt.PyJWKClientError):
        raise _unauthorised("Invalid token")

    if claims.get("token_use") != "access" or claims.get("client_id") != settings.client_id:
        raise _unauthorised("Invalid token")
    return claims["sub"]


def _find(db_session: Session, cognito_id: str) -> Optional[WebsiteUsers]:
    return db_session.scalar(select(WebsiteUsers).where(WebsiteUsers.cognito_id == cognito_id))


def _get_or_create(db_session: Session, cognito_id: str) -> WebsiteUsers:
    user = _find(db_session, cognito_id)
    if user is not None:
        return user
    try:
        user = WebsiteUsers(cognito_id=cognito_id)
        db_session.add(user)
        db_session.commit()
    except IntegrityError:
        # Two first requests at once (two tabs): the other one made the row.
        db_session.rollback()
        user = _find(db_session, cognito_id)
        if user is None:
            raise
    db_session.refresh(user)
    return user


router = APIRouter(prefix="/user", tags=["website accounts"])


@router.get("", response_model=WebsiteUserOut)
def get_user(cognito_id: str = Depends(verify_customer_token), db_session: Session = Depends(get_db)):
    """The signed-in customer's account. Made on the first call. name is null until they save it."""
    user = _get_or_create(db_session, cognito_id)
    return WebsiteUserOut(name=user.name, created=user.created)


@router.put("", response_model=WebsiteUserOut)
def save_user(params: WebsiteUserIn, cognito_id: str = Depends(verify_customer_token), db_session: Session = Depends(get_db)):
    """Saves the signed-in customer's name."""
    user = _get_or_create(db_session, cognito_id)
    user.name = params.name
    db_session.commit()
    db_session.refresh(user)
    return WebsiteUserOut(name=user.name, created=user.created)
