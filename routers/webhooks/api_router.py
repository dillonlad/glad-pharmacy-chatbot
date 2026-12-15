from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
import pytz

from auth import CognitoClient, verify_api_key
from calendar_manager import CalendarManager
from sqlalchemy.orm import Session

from database import SessionLocal
from database.models import PdfJobs
from routers.webhooks.data_structures import PdfJobOut, PdfJobUpdate
from whatsapp_client import WhatsAppClient
from sqs_client import SQSClient
from voicemail_manager import VoicemailManager


router = APIRouter(prefix="/webhooks")


@router.get("/process-queue")
async def process_queue(background_tasks: BackgroundTasks):
    """
    Ingest items in SQS Queue.
    """

    # Lives for the background tasks below; each closes it when done.
    db_session = SessionLocal()

    whatsapp_client = WhatsAppClient(db_session)
    sqs_client = SQSClient(whatsapp_client)
    voicemail_manager = VoicemailManager(db_session)
    background_tasks.add_task(
        sqs_client.process_queue
    )
    background_tasks.add_task(
        voicemail_manager.scan_voicemails
    )
    
    return {
        "Status": "Ok"
    }

@router.get("/get-all-events")
async def get_all_events(year: int = None, month: int = None, db_session: Session = Depends(verify_api_key)):
    """
    Get all of the events needed to generate a report for the last month.
    """

    report_year = year
    report_month = month

    if report_year is None and report_month is None:

        tz = pytz.timezone('Europe/London')
        # Get current date in Europe/London
        now = datetime.now(tz)

        yesterday_dt = now - timedelta(days=1)

        report_year = yesterday_dt.year
        report_month = yesterday_dt.month

    calendar_manager = CalendarManager(db_session)
    cognito_client = CognitoClient()

    return calendar_manager.report_generator(cognito_client, report_year, report_month)

@router.get("/get-all-events-year")
async def get_all_events_year(year: int = None, month: int = None, db_session: Session = Depends(verify_api_key)):
    """
    Get all of the events needed to generate a report for the last month.
    """

    report_year = year
    report_month = month

    if report_year is None and report_month is None:

        tz = pytz.timezone('Europe/London')
        # Get current date in Europe/London
        now = datetime.now(tz)

        yesterday_dt = now - timedelta(days=1)

        report_year = yesterday_dt.year
        report_month = yesterday_dt.month

    calendar_manager = CalendarManager(db_session)
    cognito_client = CognitoClient()

    return calendar_manager.report_generator_year(cognito_client, report_year, report_month, report_year, 4)

@router.post("/pdf-jobs/{job_id}", response_model=PdfJobOut)
async def update_pdf_job(job_id: int, update: PdfJobUpdate, db_session: Session = Depends(verify_api_key)):
    """
    The voicemail_pdf Lambda says how a PDF went: complete, with where it saved it, or failed.
    Needs the Lambda key in x-access-key. Safe to send twice, and a complete job stays complete.
    """

    job = db_session.get(PdfJobs, job_id, with_for_update=True)
    if job is None:
        raise HTTPException(status_code=404, detail="This PDF job doesn't exist.")

    if job.status != "complete":
        job.status = update.status
        job.output_key = update.output_key if update.status == "complete" else None
        job.error = update.error if update.status == "failed" else None
        job.completed = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    db_session.commit()
    return {"job_id": job.id, "status": job.status}

@router.get("/s3-extract")
async def s3_extract(object_key:str):

    # from email import policy
    # from email.parser import BytesParser

    # settings = S3Settings()
    # settings.form_uploads_bucket = "glad-voicemail"
    # s3_client = S3Client(settings=settings)
    # email_obj = s3_client._s3_client.get_object(Bucket="glad-voicemail", Key=object_key)

    # print(email_obj)

    # email_bytes = email_obj["Body"].read()


    # # Parse the email
    # msg = BytesParser(policy=policy.default).parsebytes(email_bytes)

    # print(msg["subject"], msg["from"])


    # # Extract attachments
    # for part in msg.iter_attachments():
    #     filename = part.get_filename()
    #     if filename:
    #         attachment_content = part.get_payload(decode=True)

    #         # Save attachment to S3
    #         attachment_key = f"attachments/{filename}"
    #         s3_client._s3_client.put_object(
    #             Bucket="glad-voicemail",
    #             Key=attachment_key,
    #             Body=attachment_content
    #         )
    #         print(f"Saved attachment: {filename} to glad-voicemail")



    with SessionLocal() as db_session:
        voicemail_manager = VoicemailManager(db_session)
        voicemail_manager.scan_voicemails()
    return {"succes": True}