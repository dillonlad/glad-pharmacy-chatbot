"""
Voicemail transcriptions with Amazon Transcribe, made only when someone asks.

The API does it all, with no Lambda: it starts the job (Transcribe writes its output file straight into
the transcripts bucket), then checks on it whenever the dashboard asks for the status. Checking a job is
free. One job per voicemail (transcription_jobs.voicemail_id is unique); a failed one can be restarted.

Before this works on a new account, the API's role needs transcribe:StartTranscriptionJob and
transcribe:GetTranscriptionJob, s3:PutObject and s3:GetObject on the transcripts bucket, and the
organisation should have an AI services opt-out policy so AWS doesn't keep the patients' audio.
"""

import json
import struct
import time
from datetime import datetime, timedelta, timezone
from logging import getLogger
from typing import Optional

import boto3
from botocore.exceptions import ClientError
from pydantic_settings import BaseSettings
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database.models import TranscriptionJobs, Voicemails
from voicemail_manager import VoicemailSettings

logger = getLogger("fastapi")

QUEUED, PROCESSING, COMPLETE, FAILED = "queued", "processing", "complete", "failed"
# Transcribe's job states, as ours.
TRANSCRIPT_GONE = "Transcript file no longer stored"
_FROM_TRANSCRIBE = {"QUEUED": QUEUED, "IN_PROGRESS": PROCESSING, "COMPLETED": COMPLETE, "FAILED": FAILED}


class TranscriptionSettings(BaseSettings):

    class Config:
        env_prefix = "transcription_"
        case_sensitive = False

    bucket: str = "glad-voicemail-transcripts"
    region: str = "eu-west-2"  # Transcribe has to run in the recordings' region
    language: str = "en-GB"
    max_speakers: int = 2  # Transcribe needs 2 to 30; most voicemails have one
    # Longer recordings are refused: Transcribe charges by the second, and a 20-minute one costs about $0.48.
    max_seconds: int = 600


class TranscriptionError(Exception):
    """Something the person asking should be told. `status` is the HTTP status to answer with."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)  # DATETIME columns hold naive UTC


def _utc(value: Optional[datetime]) -> Optional[datetime]:
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def wav_seconds(size_bytes: int, header: bytes) -> Optional[float]:
    """A WAV recording's length from its size and 44-byte header, or None if it isn't one we can read."""
    if len(header) < 32 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
        return None
    byte_rate = struct.unpack("<I", header[28:32])[0]
    return max(0, size_bytes - 44) / byte_rate if byte_rate else None


def speaker_turns(output: dict) -> dict:
    """
    Transcribe's output as the full text plus turns: who spoke, from when to when, and what they said.
    Built from the word list, which carries speaker labels in every output version Transcribe has used.
    """
    results = output.get("results", {})
    text = " ".join(t.get("transcript", "") for t in results.get("transcripts", [])).strip()
    labels = sorted({item.get("speaker_label") for item in results.get("items", []) if item.get("speaker_label")})
    names = {label: f"Speaker {n}" for n, label in enumerate(labels, 1)}

    turns = []
    for item in results.get("items", []):
        word = (item.get("alternatives") or [{}])[0].get("content", "")
        if not word:
            continue
        if item.get("type") == "punctuation":
            if turns:
                turns[-1]["text"] += word
            continue
        speaker = names.get(item.get("speaker_label"), "Speaker 1")
        start, end = float(item.get("start_time", 0)), float(item.get("end_time", 0))
        if turns and turns[-1]["speaker"] == speaker:
            turns[-1]["text"] += f" {word}"
            turns[-1]["end"] = end
        else:
            turns.append({"speaker": speaker, "start": start, "end": end, "text": word})

    return {"text": text, "speakers": max(1, len(labels)) if turns else 0, "turns": turns}


class TranscriptionManager:

    def __init__(self, db_session: Session, settings: Optional[TranscriptionSettings] = None,
                 transcribe_client=None, s3_client=None):
        self._db_session = db_session
        self._settings = settings or TranscriptionSettings()
        self._recordings_bucket = VoicemailSettings().s3_bucket
        self._transcribe = transcribe_client or boto3.client("transcribe", region_name=self._settings.region)
        self._s3 = s3_client or boto3.client("s3", region_name=self._settings.region)

    def _voicemail(self, voicemail_id: int) -> Voicemails:
        voicemail = self._db_session.get(Voicemails, voicemail_id)
        if voicemail is None:
            raise TranscriptionError(404, "This voicemail doesn't exist. It may have been removed.")
        return voicemail

    def _job(self, voicemail_id: int) -> Optional[TranscriptionJobs]:
        return self._db_session.scalar(select(TranscriptionJobs).where(TranscriptionJobs.voicemail_id == voicemail_id))

    def _check_recording(self, key: Optional[str]) -> None:
        """The recording must exist and not be too long to be worth transcribing."""
        missing = TranscriptionError(404, "The recording for this voicemail can't be found. It may have been deleted from storage.")
        if not key:
            raise missing
        try:
            size = self._s3.head_object(Bucket=self._recordings_bucket, Key=key)["ContentLength"]
            header = self._s3.get_object(Bucket=self._recordings_bucket, Key=key, Range="bytes=0-43")["Body"].read()
        except ClientError as error:
            # 403 as well: the API can read objects but not list the bucket, so S3 hides missing keys behind it.
            if error.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "403", "AccessDenied"):
                raise missing from error
            raise
        seconds = wav_seconds(size, header)
        if seconds is not None and seconds > self._settings.max_seconds:
            raise TranscriptionError(
                422, f"This recording is {round(seconds / 60)} minutes long. Only recordings up to "
                     f"{self._settings.max_seconds // 60} minutes can be transcribed.",
            )

    def _start(self, job: TranscriptionJobs, recording_key: str) -> None:
        """Start (or restart) Transcribe on a claimed row, and save what happened."""
        # Job names are unique in the account for good, so each attempt gets its own.
        job.transcribe_job_name = f"voicemail-{job.voicemail_id}-{int(time.time())}"
        job.output_key = f"transcripts/{job.voicemail_id}/{job.transcribe_job_name}.json"
        job.status, job.error, job.completed, job.updated = QUEUED, None, None, _now()
        try:
            self._transcribe.start_transcription_job(
                TranscriptionJobName=job.transcribe_job_name,
                Media={"MediaFileUri": f"s3://{self._recordings_bucket}/{recording_key}"},
                MediaFormat=recording_key.rsplit(".", 1)[-1].lower() if "." in recording_key else "wav",
                LanguageCode=self._settings.language,
                OutputBucketName=self._settings.bucket,
                OutputKey=job.output_key,
                Settings={"ShowSpeakerLabels": True, "MaxSpeakerLabels": self._settings.max_speakers},
            )
        except ClientError as error:
            logger.exception("Couldn't start transcription for voicemail %s", job.voicemail_id)
            job.status, job.error = FAILED, f"Couldn't start: {error.response.get('Error', {}).get('Code', 'error')}"
            self._db_session.commit()
            raise TranscriptionError(502, "Couldn't start the transcription. Try again in a moment.") from error
        self._db_session.commit()

    def request(self, voicemail_id: int, requested_by: str) -> dict:
        """
        Start transcribing a voicemail, once. Asking again returns the job that's already there; asking after
        a failure restarts it. Returns what status() does, plus `started`: whether a job was started now.
        """
        voicemail = self._voicemail(voicemail_id)
        job = self._job(voicemail_id)
        if job is not None and job.status != FAILED:
            return self.status(voicemail_id) | {"started": False}

        self._check_recording(voicemail.filename)
        if job is None:
            job = TranscriptionJobs(
                voicemail_id=voicemail_id, status=QUEUED, requested_by=requested_by,
                transcribe_job_name=f"pending-{voicemail_id}", output_key="", created=_now(), updated=_now(),
            )
            self._db_session.add(job)
            try:
                self._db_session.commit()  # claims the voicemail: the unique key stops a second job
            except IntegrityError:
                self._db_session.rollback()  # someone else asked at the same moment; theirs stands
                return self.status(voicemail_id) | {"started": False}
        else:
            job.requested_by = requested_by
        self._start(job, voicemail.filename)
        return self.status(voicemail_id) | {"started": True}

    def status(self, voicemail_id: int) -> dict:
        """
        Where a voicemail's transcription is up to, asking Transcribe if it's still going, and the
        transcript once it's complete. status is "none" if nobody has asked for one.
        """
        self._voicemail(voicemail_id)
        job = self._job(voicemail_id)
        if job is None:
            return {"voicemail_id": voicemail_id, "status": "none"}

        if job.status in (QUEUED, PROCESSING):
            self._refresh(job)

        result = {
            "voicemail_id": voicemail_id,
            "status": job.status,
            "requested_at": _utc(job.created),
            "completed_at": _utc(job.completed),
        }
        if job.status == COMPLETE:
            transcript = self._transcript(job)
            if transcript is None:
                result["status"] = FAILED
            else:
                result["transcript"] = transcript
        if result["status"] == FAILED:
            result["error"] = (
                "The transcript is no longer stored. You can transcribe it again."
                if job.error == TRANSCRIPT_GONE else "The recording couldn't be transcribed. You can try again."
            )
        return result

    def _refresh(self, job: TranscriptionJobs) -> None:
        try:
            found = self._transcribe.get_transcription_job(TranscriptionJobName=job.transcribe_job_name)["TranscriptionJob"]
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            if code == "BadRequestException" and job.transcribe_job_name.startswith("pending-"):
                # Claimed but never started (the API stopped in between): let it be asked for again.
                if _now() - job.created > timedelta(minutes=2):
                    job.status, job.error, job.updated = FAILED, "Never started", _now()
                    self._db_session.commit()
                return
            if code == "BadRequestException":  # Transcribe has no such job (they're kept for 90 days)
                job.status, job.error, job.updated = FAILED, "Transcribe has no record of the job", _now()
                self._db_session.commit()
                return
            logger.exception("Couldn't check transcription %s", job.transcribe_job_name)
            raise TranscriptionError(502, "Couldn't check on the transcription. Try again in a moment.") from error

        status = _FROM_TRANSCRIBE.get(found.get("TranscriptionJobStatus"), job.status)
        if status == job.status:
            return
        job.status, job.updated = status, _now()
        if status == COMPLETE:
            job.completed = _now()
        if status == FAILED:
            job.error = (found.get("FailureReason") or "Transcribe failed")[:500]
            logger.warning("Transcription %s failed: %s", job.transcribe_job_name, job.error)
        self._db_session.commit()

    def _transcript(self, job: TranscriptionJobs) -> Optional[dict]:
        """The transcript, or None if its file has gone (the bucket expires them), which fails the job so it can be redone."""
        try:
            body = self._s3.get_object(Bucket=self._settings.bucket, Key=job.output_key)["Body"].read()
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            if code in ("404", "NoSuchKey", "403", "AccessDenied"):
                logger.warning("Transcript %s is missing from %s", job.output_key, self._settings.bucket)
                job.status, job.error, job.updated = FAILED, TRANSCRIPT_GONE, _now()
                self._db_session.commit()
                return None
            raise
        return speaker_turns(json.loads(body))
