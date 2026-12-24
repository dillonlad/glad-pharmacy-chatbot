"""
Tells open staff dashboards that something changed, through the glad-live AppSync (appsync/glad_live), so they
fetch it from the API straight away. A message says what changed and nothing about whom.

Call announce() just after the change is committed. It never waits and never fails: if AppSync can't be
reached, dashboards still catch up when they next check for themselves.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from logging import getLogger
from threading import Lock
from typing import Literal

import boto3
import httpx
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from pydantic_settings import BaseSettings

logger = getLogger("fastapi")

Topic = Literal["orders", "voicemails", "collections", "whatsapp", "repeat_signups", "contact_forms", "check_ins"]

# Has to ask for both fields: listeners only get what the sender asks for.
ANNOUNCE = "mutation Announce($changed: Topic!) { announce(changed: $changed) { changed at } }"


class LiveSettings(BaseSettings):

    class Config:
        env_prefix = "live_"
        case_sensitive = False

    # Set LIVE_URL to nothing to send no messages.
    url: str = "https://ipipfjwguvf55j5nzljxca2oca.appsync-api.eu-west-2.amazonaws.com/graphql"
    region: str = "eu-west-2"


_settings = LiveSettings()
_aws = boto3.Session()
_sender = ThreadPoolExecutor(max_workers=1, thread_name_prefix="live")
_waiting: set[str] = set()
_lock = Lock()


def announce(topic: Topic) -> None:
    """Tell dashboards that `topic` changed. Several in quick succession are sent as one."""
    if not _settings.url:
        return
    with _lock:
        if topic in _waiting:
            return  # the message still to go covers this change too
        _waiting.add(topic)
    try:
        _sender.submit(_send, topic)
    except RuntimeError:  # the API is shutting down
        with _lock:
            _waiting.discard(topic)


def _send(topic: str) -> None:
    with _lock:
        _waiting.discard(topic)  # first, so a change from here on gets its own message
    try:
        body = json.dumps({"query": ANNOUNCE, "variables": {"changed": topic}})
        request = AWSRequest("POST", _settings.url, data=body, headers={"Content-Type": "application/json"})
        SigV4Auth(_aws.get_credentials(), "appsync", _settings.region).add_auth(request)
        answer = httpx.post(_settings.url, content=body, headers=dict(request.headers), timeout=5)
        answer.raise_for_status()
        if answer.json().get("errors"):  # GraphQL reports these with a 200
            logger.warning("Live message for %s refused", topic)
    except Exception as error:
        logger.warning("Live message for %s not sent (%s)", topic, type(error).__name__)
