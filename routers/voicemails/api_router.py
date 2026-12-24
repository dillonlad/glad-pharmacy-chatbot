import logging

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Response
from datetime import datetime
from pytz import utc

from sqlalchemy import update

from database.models import Voicemails
from auth import verify_token
from live import announce
from routers.voicemails.data_structures import (
    NoteAuthorsOut, TranscriptionOut, VoicemailNoteIn, VoicemailNoteOut, VoicemailNotesOut, VoicemailOut, VoicemailPdfOut,
    VoicemailRecordingOut,
)
from transcription_manager import TranscriptionError, TranscriptionManager
from voicemail_notes import add_note, list_notes, note_authors
from voicemail_pdfs import PdfError, VoicemailPdfs
from voicemail_manager import RecordingNotFound, VoicemailManager, VoicemailNotFound

router = APIRouter(prefix="/voicemails")
logger = logging.getLogger(__name__)

@router.get("/", response_model=dict[str, dict[str, list[VoicemailOut]]])
async def get_voicemails(user=Depends(verify_token)):

    db_session = user.db_session
    voicemail_manager = VoicemailManager(db_session)
    return {
        "voicemails": voicemail_manager.get_all_unread_voicemails()
        }

NO_VOICEMAIL = "This voicemail doesn't exist. It may have been removed."


@router.get("/notes", response_model=VoicemailNotesOut)
async def get_voicemail_notes(voicemail_id: int, user=Depends(verify_token)):
    """All the notes on a voicemail, oldest first. Any signed-in staff member."""

    if user.db_session.get(Voicemails, voicemail_id) is None:
        raise HTTPException(status_code=404, detail=NO_VOICEMAIL)
    return {"voicemail_id": voicemail_id, "notes": list_notes(user.db_session, voicemail_id)}


@router.get("/notes/authors", response_model=NoteAuthorsOut)
async def get_note_authors(user=Depends(verify_token)):
    """For a shop account, the staff it can choose as a note's author. Anyone else writes as themselves."""

    if not user.is_shop_account:
        return {"choose_author": False, "authors": []}
    return {"choose_author": True, "authors": note_authors(user.db_session, user)}


@router.post("/notes", response_model=VoicemailNoteOut, status_code=201)
async def add_voicemail_note(params: VoicemailNoteIn, user=Depends(verify_token)):
    """
    Add a note to a voicemail and return it. From a shop account, `author` (a sub from /notes/authors)
    is required and becomes the author; anyone else is the author themselves.
    """

    if user.is_shop_account:
        if not params.author:
            raise HTTPException(status_code=422, detail="Choose who's writing this note.")
        if params.author not in {person["sub"] for person in note_authors(user.db_session, user)}:
            raise HTTPException(
                status_code=422, detail="Choose someone from the list. They need to be active staff at this branch.",
            )
        author = params.author
    else:
        if params.author and params.author != user.sub:
            raise HTTPException(status_code=403, detail="Only the shop accounts can write a note for someone else.")
        author = user.sub

    if user.db_session.get(Voicemails, params.voicemail_id) is None:
        raise HTTPException(status_code=404, detail=NO_VOICEMAIL)
    return add_note(user.db_session, params.voicemail_id, params.content, author)


@router.post("/{voicemail_id}/transcription", response_model=TranscriptionOut, response_model_exclude_none=True)
async def request_transcription(voicemail_id: int, response: Response, user=Depends(verify_token)):
    """
    Transcribe a voicemail with Amazon Transcribe. One job per voicemail: asking again returns it (200),
    and only a failed one is started again. 202 when a job was started now; then poll the GET.
    """

    try:
        result = TranscriptionManager(user.db_session).request(voicemail_id, user.sub)
    except TranscriptionError as error:
        raise HTTPException(status_code=error.status, detail=error.message)
    except (ClientError, BotoCoreError):
        logger.exception("Couldn't request transcription for voicemail %s", voicemail_id)
        raise HTTPException(status_code=502, detail="Couldn't reach Amazon Transcribe. Try again in a moment.")
    response.status_code = 202 if result["started"] else 200
    return result


@router.get("/{voicemail_id}/transcription", response_model=TranscriptionOut, response_model_exclude_none=True)
async def get_transcription(voicemail_id: int, user=Depends(verify_token)):
    """
    Where the transcription is up to (none, queued, processing, complete or failed), and the transcript,
    as speaker turns, once it's complete. Poll every few seconds while it's queued or processing.
    """

    try:
        return TranscriptionManager(user.db_session).status(voicemail_id)
    except TranscriptionError as error:
        raise HTTPException(status_code=error.status, detail=error.message)
    except (ClientError, BotoCoreError):
        logger.exception("Couldn't get transcription for voicemail %s", voicemail_id)
        raise HTTPException(status_code=502, detail="Couldn't reach Amazon Transcribe. Try again in a moment.")


@router.post("/{voicemail_id}/pdf", status_code=202, response_model=VoicemailPdfOut, response_model_exclude_none=True)
async def request_pdf(voicemail_id: int, user=Depends(verify_token)):
    """
    Start making a printable PDF of a voicemail's transcript and its notes as they are now. Then poll
    GET /voicemails/pdf-jobs/{job_id}. 409 if the voicemail hasn't been transcribed.
    """

    try:
        return VoicemailPdfs(user.db_session).request(voicemail_id, user)
    except (PdfError, TranscriptionError) as error:
        raise HTTPException(status_code=error.status, detail=error.message)
    except (ClientError, BotoCoreError):
        logger.exception("Couldn't request a PDF for voicemail %s", voicemail_id)
        raise HTTPException(status_code=502, detail="Couldn't read the transcript. Try again in a moment.")


@router.get("/pdf-jobs/{job_id}", response_model=VoicemailPdfOut, response_model_exclude_none=True)
async def get_pdf_job(job_id: int, user=Depends(verify_token)):
    """Where a PDF is up to: processing, complete or failed. It usually takes a few seconds."""

    try:
        return VoicemailPdfs(user.db_session).status(job_id)
    except PdfError as error:
        raise HTTPException(status_code=error.status, detail=error.message)


@router.get("/pdf-jobs/{job_id}/file", response_class=Response)
async def get_pdf_file(job_id: int, user=Depends(verify_token)):
    """A finished PDF. Sent from here rather than as an S3 link, so it stays behind the staff sign-in."""

    try:
        pdf = VoicemailPdfs(user.db_session).file(job_id)
    except PdfError as error:
        raise HTTPException(status_code=error.status, detail=error.message)
    except (ClientError, BotoCoreError):
        logger.exception("Couldn't get PDF %s", job_id)
        raise HTTPException(status_code=502, detail="Couldn't get the PDF. Try again in a moment.")
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="voicemail-transcript-{job_id}.pdf"',
            "Cache-Control": "no-store",  # patient information
        },
    )


@router.get("/{voicemail_id}/recording", response_model=VoicemailRecordingOut)
async def get_voicemail_recording(voicemail_id: int, user=Depends(verify_token)):
    """
    A voicemail's details with links to its recording that work for an hour.
    404 if there's no such voicemail or its recording is no longer stored; 502 if S3 can't be reached.
    """

    try:
        return VoicemailManager(user.db_session).get_recording(voicemail_id)
    except VoicemailNotFound:
        raise HTTPException(status_code=404, detail=NO_VOICEMAIL)
    except RecordingNotFound:
        raise HTTPException(
            status_code=404,
            detail="The recording for this voicemail can't be found. It may have been deleted from storage.",
        )
    except (ClientError, BotoCoreError):
        logger.exception("Couldn't get the recording for voicemail %s", voicemail_id)
        raise HTTPException(status_code=502, detail="Couldn't reach the recording storage. Try again in a moment.")


@router.post("/regenerate", response_model=dict[str, dict[str, list[VoicemailOut]]])
async def regenerate_voicemails(user=Depends(verify_token)):

    voicemail_manager = VoicemailManager(user.db_session)
    return {
        "voicemails": voicemail_manager.regenerate_voicemails()
        }

@router.post("/mark-read", response_model=dict[str, dict[str, list[VoicemailOut]]])
async def mark_voicemail_read(
    voicemail_id: int,
    user=Depends(verify_token),
):
    """
    Mark a voicemail as 'read' so it's no longer an update.
    """
    
    db_session = user.db_session
    voicemail_manager = VoicemailManager(db_session)
    # Looked up first: MySQL's update count leaves out rows that were already read.
    if db_session.get(Voicemails, voicemail_id) is None:
        raise HTTPException(status_code=404, detail=NO_VOICEMAIL)
    marked = db_session.execute(
        update(Voicemails).where(Voicemails.id == voicemail_id, Voicemails.read == 0).values(read=1)
    )
    db_session.commit()
    if marked.rowcount:
        announce("voicemails")
    unread_voicemails = voicemail_manager.get_all_unread_voicemails()

    return {
        "voicemails": unread_voicemails
    }
