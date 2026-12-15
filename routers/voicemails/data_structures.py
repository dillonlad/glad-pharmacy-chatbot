from pydantic import BaseModel, Field, field_validator

from database.models import VoicemailNotes
from typing import Literal, Optional
from datetime import datetime

class VoicemailOut(BaseModel):

    site_name: str
    inbox_name: str
    number: Optional[str]
    filename: Optional[str]
    presigned_url: Optional[str]
    expiry: Optional[int]
    created: datetime
    voicemail_id: int
    # none, queued, processing, complete or failed; complete means the transcript is ready.
    transcription_status: Literal["none", "queued", "processing", "complete", "failed"] = "none"


class VoicemailNoteIn(BaseModel):
    """A note to add to a voicemail. Surrounding spaces are trimmed; line breaks inside are kept."""

    voicemail_id: int
    content: str = Field(min_length=1, max_length=VoicemailNotes.MAX_LENGTH)
    # The Cognito sub of who's writing it. Required from a shop account; anyone else writes as themselves.
    author: Optional[str] = Field(default=None, max_length=100)

    @field_validator("content", mode="before")
    @classmethod
    def strip(cls, value):
        return value.strip() if isinstance(value, str) else value


class VoicemailNoteOut(BaseModel):

    id: int
    voicemail_id: int
    content: str
    timestamp: datetime  # UTC
    author: str  # Cognito sub
    author_name: Optional[str]  # None if they're not in dashboard_users_v2


class NoteAuthorOut(BaseModel):

    sub: str
    name: str


class NoteAuthorsOut(BaseModel):
    """Whether the signed-in account must say who's writing, and who it can choose from."""

    choose_author: bool
    authors: list[NoteAuthorOut]


class VoicemailNotesOut(BaseModel):

    voicemail_id: int
    notes: list[VoicemailNoteOut]  # oldest first


class TranscriptTurn(BaseModel):

    speaker: str  # "Speaker 1", "Speaker 2"
    start: float  # seconds into the recording
    end: float
    text: str


class Transcript(BaseModel):

    text: str  # the whole transcript; empty for a silent recording
    speakers: int
    turns: list[TranscriptTurn]


class TranscriptionOut(BaseModel):
    """A voicemail's transcription. status is "none" until someone asks for one."""

    voicemail_id: int
    status: Literal["none", "queued", "processing", "complete", "failed"]
    requested_at: Optional[datetime] = None  # UTC
    completed_at: Optional[datetime] = None  # UTC
    error: Optional[str] = None  # when failed: what to tell staff
    transcript: Optional[Transcript] = None  # when complete
    started: Optional[bool] = None  # on POST: whether a new job was started


class VoicemailPdfOut(BaseModel):
    """A printable PDF being made of a voicemail's transcript and notes."""

    job_id: int
    status: Literal["processing", "complete", "failed"]
    error: Optional[str] = None  # when failed: what to tell staff


class VoicemailRecordingOut(BaseModel):
    """One voicemail's details and short-lived links to its recording."""

    voicemail_id: int
    site_name: str
    inbox_name: Optional[str]
    extension: int
    number: Optional[str]
    created: datetime
    read: bool
    filename: str
    url: str
    download_url: str
    expires_at: datetime
    content_type: str
    size_bytes: Optional[int]
    stored: Optional[datetime]
    