from datetime import timedelta

from botocore.exceptions import ClientError
from pydantic_settings import BaseSettings
from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import Session

from database import fetch_all
from database.models import DashboardSites, TranscriptionJobs, VoicemailInboxes, Voicemails
from s3_client import S3Client, S3Settings
from email import policy
from email.parser import BytesParser
import re
from logging import getLogger
import traceback
from datetime import datetime
from pytz import utc
from webpush_client import WebpushClient

class VoicemailSettings(BaseSettings):

    class Config:
        env_prefix = "voicemail_"
        case_sensitive = False

    sender_email: str = "voicemail@cloudtelecomservices.co.uk"
    s3_bucket: str = "glad-voicemail"
    s3_prefix: str = "unhandled"
    subject_format: str = "V-Mail from {caller_id} {phone_number} to {inbox} {extension}"
    subject_re_patterns: str = r"V-Mail from (.+?) (anonymous|[\d\s\+]+) to (.+) (\S+)$"
    silent_push: bool = False
    # How long a link from get_recording works for. Short: the dialog asks for a new one when it's opened.
    recording_link_seconds: int = 3600


# S3 stores the recordings as binary/octet-stream; links say what they are so the browser plays them.
AUDIO_TYPES = {"wav": "audio/wav", "mp3": "audio/mpeg", "m4a": "audio/mp4", "ogg": "audio/ogg"}


class RecordingNotFound(Exception):
    """The voicemail exists but its recording isn't in S3."""


class VoicemailNotFound(Exception):
    """No voicemail has that id."""

class VoicemailManager:

    def __init__(self, db_session: Session):

        self._db_session = db_session
        self._settings = VoicemailSettings()
        s3_settings = S3Settings()
        s3_settings.form_uploads_bucket = "glad-voicemail"
        self._s3_client: S3Client = S3Client(settings=s3_settings)
        self._logger = getLogger("fastapi")

    @staticmethod
    def _unread_voicemails_select():
        return (
            select(
                DashboardSites.name.label("site_name"),
                VoicemailInboxes.name.label("inbox_name"),
                Voicemails.number,
                Voicemails.filename,
                Voicemails.presigned_url,
                Voicemails.expiry,
                Voicemails.created,
                Voicemails.id.label("voicemail_id"),
                # "none" until someone asks. Stored status: an unfinished job is brought up to date when its GET is polled.
                func.coalesce(TranscriptionJobs.status, "none").label("transcription_status"),
            )
            .select_from(DashboardSites)
            .join(VoicemailInboxes, DashboardSites.id == VoicemailInboxes.site_id)
            .join(Voicemails, VoicemailInboxes.id == Voicemails.inbox_id)
            .outerjoin(TranscriptionJobs, TranscriptionJobs.voicemail_id == Voicemails.id)
            .where(Voicemails.read == 0)
        )

    def get_recording(self, voicemail_id: int) -> dict:
        """
        One voicemail's details with fresh links to its recording: `url` plays in the browser,
        `download_url` saves it. Raises VoicemailNotFound, RecordingNotFound, or ClientError if S3 fails.
        """
        voicemail = self._db_session.execute(
            select(
                Voicemails.id.label("voicemail_id"),
                Voicemails.number,
                Voicemails.filename,
                Voicemails.created,
                Voicemails.read,
                VoicemailInboxes.name.label("inbox_name"),
                VoicemailInboxes.extension,
                DashboardSites.name.label("site_name"),
            )
            .join(VoicemailInboxes, VoicemailInboxes.id == Voicemails.inbox_id)
            .join(DashboardSites, DashboardSites.id == VoicemailInboxes.site_id)
            .where(Voicemails.id == voicemail_id)
        ).mappings().first()
        if voicemail is None:
            raise VoicemailNotFound(voicemail_id)
        if not voicemail["filename"]:
            raise RecordingNotFound(voicemail_id)

        key = voicemail["filename"]
        try:
            stored = self._s3_client.head_object(key)
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            # The API can read objects but not list the bucket, so S3 answers 403 rather than 404
            # for a missing key. Its read access covers every object, so treat both as missing.
            if code in ("404", "NoSuchKey", "403", "AccessDenied"):
                self._logger.warning("Voicemail %s: recording %s not found in S3 (%s)", voicemail_id, key, code)
                raise RecordingNotFound(voicemail_id) from error
            raise

        extension = key.rsplit(".", 1)[-1].lower() if "." in key else "wav"
        content_type = AUDIO_TYPES.get(extension, "audio/wav")
        created = voicemail["created"]
        caller = "".join(ch for ch in (voicemail["number"] or "") if ch.isalnum()) or "unknown"
        filename = f"voicemail-{caller}-{created:%Y-%m-%d-%H%M}.{extension}" if created else f"voicemail-{caller}.{extension}"
        seconds = self._settings.recording_link_seconds

        return {
            **voicemail,
            "read": bool(voicemail["read"]),
            "url": self._s3_client.get_presigned_download(key, seconds, content_type, filename),
            "download_url": self._s3_client.get_presigned_download(key, seconds, content_type, filename, attachment=True),
            "expires_at": datetime.now(tz=utc) + timedelta(seconds=seconds),
            "content_type": content_type,
            "size_bytes": stored.get("ContentLength"),
            "stored": stored.get("LastModified"),
        }

    def get_total_unread_voicemails(self):
        stmt = select(func.count(Voicemails.id)).where(Voicemails.read == 0)
        return self._db_session.scalar(stmt)
    
    def regenerate_voicemails(self):
        """
        Regenerate presigned URLs.
        """

        voicemails = fetch_all(self._db_session, self._unread_voicemails_select())
        
        unread_voicemails = {}
        current_timestamp = int(datetime.now(tz=utc).timestamp())
        for voicemail in voicemails:

            return_voicemail = voicemail.copy()
            if voicemail["inbox_name"] not in unread_voicemails:
                unread_voicemails[voicemail["inbox_name"]] = []

            presigned_url = self._s3_client.get_form_presigned_url(voicemail["filename"])
            return_voicemail["presigned_url"] = presigned_url
            url_expiry = current_timestamp + self._s3_client.presigned_url_expiry
            self._db_session.execute(
                update(Voicemails)
                .where(Voicemails.id == voicemail["voicemail_id"])
                .values(presigned_url=presigned_url, expiry=url_expiry)
            )
            self._db_session.commit()

            unread_voicemails[voicemail["inbox_name"]].append(return_voicemail)

        return unread_voicemails


    def get_all_unread_voicemails(self, exclude_id = None):
        """
        Get all unread voicemails.
        """

        voicemails = fetch_all(self._db_session, self._unread_voicemails_select())
        unread_voicemails = {}

        for voicemail in voicemails:

            return_voicemail = voicemail.copy()
            if voicemail["inbox_name"] not in unread_voicemails:
                unread_voicemails[voicemail["inbox_name"]] = []

            return_voicemail["presigned_url"] = voicemail["presigned_url"]

            if (exclude_id is not None and voicemail["voicemail_id"] != exclude_id) or exclude_id is None:
                unread_voicemails[voicemail["inbox_name"]].append(return_voicemail)

        return unread_voicemails


    def process_subject(self, subject):

        match = re.match(self._settings.subject_re_patterns, subject)
        if match:
            caller_id = match.group(1)
            phone_number = match.group(2)
            inbox = match.group(3)
            extension = match.group(4)

            return caller_id, phone_number, inbox, extension

        else:
            self._logger.debug("No match")

            return None, None, None, None

    def scan_voicemails(self):
        """
        Scan for new voicemails in unhandled folder in s3.
        """

        voicemails = self._s3_client.list_all_objects(self._settings.s3_prefix)
        self._logger.debug(voicemails)

        webpush_client = WebpushClient(db_session=self._db_session)

        if len(voicemails) == 0:
            self._db_session.close()
            return
        
        inboxes = fetch_all(self._db_session, (
            select(
                DashboardSites.name.label("site_name"),
                VoicemailInboxes.id,
                VoicemailInboxes.site_id,
                VoicemailInboxes.extension,
                VoicemailInboxes.name,
                VoicemailInboxes.s3_prefix,
            )
            .join(DashboardSites, VoicemailInboxes.site_id == DashboardSites.id)
        ))

        site_voicemails = {
            _inbox["site_name"]: 0
            for _inbox in inboxes
        }
        for voicemail_key in voicemails:

            email_obj = self._s3_client.get_object(key=voicemail_key)
            if email_obj:
                email_bytes = email_obj["Body"].read()
                # Parse the email
                msg = BytesParser(policy=policy.default).parsebytes(email_bytes)
                self._logger.debug(msg["subject"], msg["from"])
                caller_id, phone_number, inbox, extension = self.process_subject(msg["subject"])
                if caller_id is None:
                    self._logger.debug("caller id is none")
                    continue
                # Extract attachments
                for part in msg.iter_attachments():
                    filename = part.get_filename()
                    self._logger.debug("filename", filename)
                    if filename:
                        attachment_content = part.get_payload(decode=True)
                        # Save attachment to S3
                        attachment_key = f"attachments/{extension}/{filename}"
                        self._s3_client.put_object(
                            key=attachment_key,
                            content=attachment_content
                        )
                        presigned_url = self._s3_client.get_form_presigned_url(attachment_key)
                        voicemail_inbox = next((_inbox for _inbox in inboxes if int(_inbox["extension"]) == int(extension)), None)
                        if voicemail_inbox is None:
                            self._logger.debug("Couldn't find inbox")
                            continue

                        site_voicemails[voicemail_inbox["site_name"]] += 1
                        self._db_session.execute(insert(Voicemails).values(
                            inbox_id=voicemail_inbox["id"],
                            number=phone_number,
                            filename=attachment_key,
                            presigned_url=presigned_url,
                        ))
                        self._db_session.commit()
                        self._logger.debug(f"Saved attachment: {filename} to glad-voicemail")
            
            self._s3_client.delete_object(voicemail_key)

        if self._settings.silent_push is True:
            self._db_session.close()
            return
        
        for _site in site_voicemails:
            if site_voicemails[_site] > 0:
                try:
                    webpush_client.send_push(
                        "You have new voicemails",
                        f"You have {site_voicemails[_site]} new voicemails. Please open the dashboard and check.",
                        "/voicemails",
                        sites=[_site],
                    )
                except:
                    self._logger.exception(traceback.format_exc())

        self._db_session.close()