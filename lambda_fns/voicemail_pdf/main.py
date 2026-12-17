"""
Makes the printable PDF of a voicemail's transcript and notes. Voicemails from the repeat prescription
inboxes also get a table of the details an OpenAI model picked out of the call (see repeat_requests.py).

The API starts this asynchronously (InvocationType="Event") with everything that goes on the page, so it
needs no database and doesn't have to be in the VPC. It saves the PDF to S3, then tells the API how it went.

Event:
    job_id      pdf_jobs.id (required)
    transcript  what GET /voicemails/{id}/transcription returns as `transcript`: {"text", "speakers", "turns"}.
                Plain text works too. (required)
    notes       what GET /voicemails/notes returns as `notes`: [{"content", "timestamp", "author_name"}]
    voicemail   optional, for the details at the top: {"number", "created", "site_name", "inbox_name"}
    printed_by  optional name for the footer

Environment:
    ACCESS_KEY  the API's Lambda key (COGNITO_LAMBDA_API_KEY on the API)
    BUCKET      defaults to glad-voicemail-transcripts
    API_URL     defaults to https://api.gladpharmacy.co.uk
    OPENAI_API_KEY and the other settings in repeat_requests.py

Its role needs s3:PutObject on the bucket's exports/*. Never log the event: it holds patient information.
"""

import os
import time
import traceback

import boto3
import requests

from pdf_template import build_pdf, transcript_turns
from repeat_requests import ExtractionError, extract, is_repeat_request

BUCKET = os.environ.get("BUCKET", "glad-voicemail-transcripts")
API_URL = os.environ.get("API_URL", "https://api.gladpharmacy.co.uk").rstrip("/")
PREFIX = "exports/"
CALLBACK_ATTEMPTS = 3

s3 = boto3.client("s3")


def report(job_id, status, **details):
    """Tell the API how the job went. Tries again if the API is briefly unreachable; raises if it can't."""
    for attempt in range(1, CALLBACK_ATTEMPTS + 1):
        try:
            response = requests.post(
                f"{API_URL}/webhooks/pdf-jobs/{job_id}",
                json={"status": status, **details},
                headers={"x-access-key": os.environ.get("ACCESS_KEY", "")},
                timeout=10,
            )
            if response.status_code < 500:
                response.raise_for_status()  # a 4xx won't get better by asking again
                return
            problem = f"status {response.status_code}"
        except (requests.ConnectionError, requests.Timeout) as error:
            problem = type(error).__name__
        print(f"PDF job {job_id}: couldn't report '{status}' ({problem}), attempt {attempt}")
        if attempt < CALLBACK_ATTEMPTS:
            time.sleep(2 ** attempt)
    raise RuntimeError(f"PDF job {job_id}: the API never took the '{status}' update")


def repeat_details(job_id, event):
    """
    Extra arguments for build_pdf when the voicemail is a repeat request. If the details can't be picked
    out, the PDF is still made and says so: staff need the transcript either way.
    """
    if not is_repeat_request(event.get("voicemail")):
        return {}
    if not transcript_turns(event["transcript"]):
        return {"repeat": True}  # a silent call: nothing to read
    try:
        return {"repeat": True, "details": extract(event["transcript"], event["voicemail"])}
    except ExtractionError as error:
        print(f"PDF job {job_id}: no details picked out. {error}")
        return {"repeat": True}


def lambda_handler(event, context):
    job_id = int(event["job_id"])  # without one there's no job to update, so let it raise
    output_key = f"{PREFIX}voicemail-transcript-{job_id}.pdf"

    try:
        pdf = build_pdf(
            transcript=event["transcript"],
            notes=event.get("notes") or [],
            voicemail=event.get("voicemail") or {},
            printed_by=event.get("printed_by"),
            **repeat_details(job_id, event),
        )
        s3.put_object(
            Bucket=BUCKET,
            Key=output_key,
            Body=pdf,
            ContentType="application/pdf",
            ContentDisposition=f'inline; filename="voicemail-transcript-{job_id}.pdf"',
        )
    except Exception as error:
        # Where it broke, but not the message: that could quote the transcript.
        print(f"PDF job {job_id} failed: {type(error).__name__}")
        print("".join(traceback.format_tb(error.__traceback__)))
        report(job_id, "failed", error=type(error).__name__)
        return {"job_id": job_id, "status": "failed"}

    # Outside the try: if only this call fails, the PDF is fine and the job mustn't be marked failed.
    report(job_id, "complete", output_key=output_key)
    print(f"PDF job {job_id}: saved {output_key} ({len(pdf)} bytes)")
    return {"job_id": job_id, "status": "complete", "output_key": output_key}
