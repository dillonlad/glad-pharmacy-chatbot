"""
Printable PDFs of a voicemail's transcript and notes.

The voicemail-pdf Lambda (lambda_fns/voicemail_pdf) makes them. The API sends it everything that goes on
the page, and it reports back through POST /webhooks/pdf-jobs/{id}. Each print is a new job, so the PDF
always has the latest notes. The files are deleted after 30 days, like the transcripts.

The API's role needs lambda:InvokeFunction on the function, and s3:GetObject on the transcripts bucket.
"""

import json
from datetime import datetime, timedelta, timezone
from logging import getLogger
from typing import Optional

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from pydantic_settings import BaseSettings
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import DashboardSites, PdfJobs, VoicemailInboxes, Voicemails
from transcription_manager import TranscriptionManager, TranscriptionSettings
from voicemail_notes import list_notes

logger = getLogger("fastapi")

PROCESSING, COMPLETE, FAILED = "processing", "complete", "failed"


class VoicemailPdfSettings(BaseSettings):

    class Config:
        env_prefix = "voicemail_pdf_"
        case_sensitive = False

    function_name: str = "voicemail-pdf"
    region: str = "eu-west-2"
    # The Lambda stops after 60 seconds. If it hasn't reported back by now, it isn't going to.
    stale_seconds: int = 120


class PdfError(Exception):
    """Something the person asking should be told. `status` is the HTTP status to answer with."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)  # DATETIME columns hold naive UTC


class VoicemailPdfs:

    def __init__(self, db_session: Session, settings: Optional[VoicemailPdfSettings] = None):
        self._db_session = db_session
        self._settings = settings or VoicemailPdfSettings()
        self._bucket = TranscriptionSettings().bucket

    def request(self, voicemail_id: int, user) -> dict:
        """Start making a PDF. Raises PdfError, or TranscriptionError if the transcript can't be read."""
        transcription = TranscriptionManager(self._db_session).status(voicemail_id)  # 404 for an unknown voicemail
        if transcription["status"] != COMPLETE:
            raise PdfError(409, "This voicemail doesn't have a transcript to print yet. Get the transcription first.")

        voicemail = self._db_session.execute(
            select(
                Voicemails.number, Voicemails.created,
                VoicemailInboxes.name.label("inbox_name"), DashboardSites.name.label("site_name"),
            )
            .join(VoicemailInboxes, VoicemailInboxes.id == Voicemails.inbox_id)
            .join(DashboardSites, DashboardSites.id == VoicemailInboxes.site_id)
            .where(Voicemails.id == voicemail_id)
        ).mappings().one()
        notes = [
            {key: note[key] for key in ("content", "timestamp", "author_name")}
            for note in list_notes(self._db_session, voicemail_id)
        ]

        job = PdfJobs(voicemail_id=voicemail_id, status=PROCESSING, requested_by=user.sub, created=_now())
        self._db_session.add(job)
        self._db_session.commit()  # saved first, so it's there when the Lambda reports back

        try:
            boto3.client("lambda", region_name=self._settings.region).invoke(
                FunctionName=self._settings.function_name,
                InvocationType="Event",  # answers straight away; the Lambda reports back
                Payload=json.dumps({
                    "job_id": job.id,
                    "transcript": transcription["transcript"],
                    "notes": notes,
                    "voicemail": dict(voicemail),
                    "printed_by": user.name,
                }, default=lambda value: value.isoformat()),
            )
        except (ClientError, BotoCoreError) as error:
            logger.exception("Couldn't start PDF job %s", job.id)
            job.status, job.error, job.completed = FAILED, "Couldn't start the Lambda", _now()
            self._db_session.commit()
            raise PdfError(502, "Couldn't start making the PDF. Try again in a moment.") from error
        return {"job_id": job.id, "status": PROCESSING}

    def _job(self, job_id: int) -> PdfJobs:
        job = self._db_session.get(PdfJobs, job_id)
        if job is None:
            raise PdfError(404, "This PDF doesn't exist. Print it again to make a new one.")
        return job

    def status(self, job_id: int) -> dict:
        """processing, complete or failed. A job the Lambda never reported on counts as failed."""
        job = self._job(job_id)
        status = job.status
        # Not saved as failed: if the Lambda's report is only late, it still counts.
        if status == PROCESSING and _now() - job.created > timedelta(seconds=self._settings.stale_seconds):
            status = FAILED
        result = {"job_id": job.id, "status": status}
        if status == FAILED:
            result["error"] = "The PDF couldn't be made. Try again."
        return result

    def file(self, job_id: int) -> bytes:
        """A complete job's PDF. Raises ClientError or BotoCoreError if S3 fails."""
        job = self._job(job_id)
        if job.status != COMPLETE:
            raise PdfError(409, "This PDF isn't ready yet.")
        try:
            s3 = boto3.client("s3", region_name=self._settings.region)
            return s3.get_object(Bucket=self._bucket, Key=job.output_key)["Body"].read()
        except ClientError as error:
            # 403 as well: without the right to list the bucket, S3 hides missing files behind it.
            if error.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "403", "AccessDenied"):
                logger.warning("PDF %s can't be read from %s", job.output_key, self._bucket)
                raise PdfError(404, "This PDF is no longer stored. Print it again to make a new one.") from error
            raise
