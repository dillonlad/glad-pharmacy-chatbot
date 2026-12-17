"""
Picks the details out of a repeat prescription voicemail with an OpenAI model, for the top of its PDF.

The instructions are prompts/repeat_requests.md. SCHEMA is the same shape in the strict form OpenAI enforces:
change both together. The transcript is patient information: it's sent with store=false, and never logged.

Environment:
    OPENAI_API_KEY   without it, repeat requests still print, but with no details picked out
    OPENAI_MODEL     defaults to gpt-6.2-sol
    OPENAI_BASE_URL  defaults to https://api.openai.com/v1 (a data residency project has its own)
    REPEAT_INBOXES   comma-separated inbox names whose voicemails are repeat requests
"""

import json
import os
import re
from pathlib import Path

import requests

from pdf_template import caller_name, local_time, transcript_turns

PROMPT = (Path(__file__).parent / "prompts" / "repeat_requests.md").read_text(encoding="utf-8")
INBOXES = os.environ.get("REPEAT_INBOXES", "Lowdham Repeat Scripts,Calverton Repeat")
MODEL = os.environ.get("OPENAI_MODEL", "gpt-6.2-sol")
BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
ATTEMPTS = 2
TIMEOUT = 25  # seconds an attempt; both have to fit in the Lambda's own timeout, with time to report back

TEXT = {"type": ["string", "null"]}


def _object(**properties):
    """Strict mode wants every property required and nothing extra; "not said" is null."""
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


SCHEMA = _object(
    full_name=TEXT,
    date_of_birth=TEXT,
    phone_number=TEXT,
    phone_differs_from_caller_id={"type": ["boolean", "null"]},
    email=TEXT,
    home_address=TEXT,
    fulfilment={"type": ["string", "null"], "enum": ["collection", "delivery", None]},
    required_by=TEXT,
    required_by_as_said=TEXT,
    multiple_patients={"type": "boolean"},
    medications={
        "type": "array",
        "items": _object(
            as_said={"type": "string"}, name=TEXT, strength=TEXT, dose=TEXT, form=TEXT, quantity=TEXT, for_person=TEXT,
        ),
    },
    check_with_patient={"type": "array", "items": {"type": "string"}},
)


class ExtractionError(Exception):
    """The details couldn't be picked out. The message is safe to log: it never quotes the call or the reply."""


def is_repeat_request(voicemail) -> bool:
    inbox = ((voicemail or {}).get("inbox_name") or "").strip().lower()
    return bool(inbox) and inbox in {name.strip().lower() for name in INBOXES.split(",")}


def _digits(number):
    """A phone number's digits, with +44 and 0044 as 0, so the same number always compares equal."""
    digits = re.sub(r"\D", "", (number or "").replace("(0)", ""))
    return re.sub(r"^(0044|44)0?", "0", digits)


def _tidy(value):
    """Blank answers, and "null" written as a word, as None."""
    if isinstance(value, str):
        value = value.strip()
        return None if value.lower() in ("", "null", "none", "n/a") else value
    if isinstance(value, list):
        return [item for item in map(_tidy, value) if item is not None]
    if isinstance(value, dict):
        return {key: _tidy(item) for key, item in value.items()}
    return value


def _ask(text) -> str:
    """The model's reply. Tries once more if OpenAI is busy or can't be reached."""
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise ExtractionError("OPENAI_API_KEY isn't set")
    problem = None
    for _ in range(ATTEMPTS):
        try:
            response = requests.post(
                f"{BASE_URL}/responses",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": MODEL,
                    "instructions": PROMPT,
                    "input": text,
                    "text": {"format": {"type": "json_schema", "name": "repeat_request", "strict": True, "schema": SCHEMA}},
                    "store": False,
                },
                timeout=TIMEOUT,
            )
        except (requests.ConnectionError, requests.Timeout) as error:
            problem = type(error).__name__
            continue
        if response.status_code == 200:
            return _reply_text(response.json())
        try:
            code = response.json()["error"]["code"]
        except (ValueError, KeyError, TypeError):
            code = None
        problem = f"status {response.status_code}, {code}"
        if response.status_code != 429 and response.status_code < 500:
            break  # a bad key or request won't get better
    raise ExtractionError(f"OpenAI: {problem}")


def _reply_text(body) -> str:
    if body.get("status") != "completed":
        raise ExtractionError(f"OpenAI: reply was {body.get('status')}")
    for item in body.get("output") or []:
        for part in (item.get("content") or []) if item.get("type") == "message" else []:
            if part.get("type") == "output_text":
                return part["text"]
            if part.get("type") == "refusal":
                raise ExtractionError("OpenAI: the model refused")
    raise ExtractionError("OpenAI: the reply was empty")


def extract(transcript, voicemail) -> dict:
    """The details in SCHEMA's shape. Raises ExtractionError."""
    number = voicemail.get("number")
    withheld = caller_name(number) == "Withheld number"
    said = "\n".join(f"{speaker}: {text}" if speaker else text for speaker, _, text in transcript_turns(transcript))
    received = local_time(voicemail.get("created"), "%Y-%m-%d %H:%M (Europe/London), a %A")
    reply = _ask(
        f"received_at: {received or 'unknown'}\n"
        f"caller_id: {'anonymous' if withheld else number}\n"
        f"<transcript>\n{said}\n</transcript>"
    )
    try:
        details = _tidy(json.loads(reply))
        # Comparing digits is exact here, and models slip on it.
        spoken = _digits(details["phone_number"])
        details["phone_differs_from_caller_id"] = None if withheld or not spoken else spoken != _digits(number)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ExtractionError(f"OpenAI: unreadable reply ({type(error).__name__})") from None
    return details
