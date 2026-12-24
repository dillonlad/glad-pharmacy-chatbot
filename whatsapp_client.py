from pydantic_settings import BaseSettings
import boto3
import json
import re
from pytz import utc
import os
import mimetypes
from datetime import datetime
from fastapi import HTTPException
from kms_client import KMSClient
from sqlalchemy import case, func, insert, select, update
from sqlalchemy.orm import Session

from database import fetch_all, fetch_one, one_at_a_time
from database.models import Conversations, Messages, WhatsappTemplates
from live import announce
from s3_client import S3Client, S3Settings
from webpush_client import WebpushClient
from logging import getLogger


class WhatsAppSettings(BaseSettings):

    class Config:
        env_prefix = "whatsapp_"
        case_sensitive = False

    phone_number_id: str
    meta_api_version: str = "v20.0"
    s3_bucket_name: str = "glad-whatsapp"
    push_notifs: bool = True


class WhatsAppClient:
    """
    Wrapper class for AWS End User Messaging (WhatsApp)
    """

    def __init__(self, db_session: Session):
        
        self._settings = WhatsAppSettings()
        self._kms_client = KMSClient()
        self._db_session = db_session
        self._socialmessaging_client = boto3.client('socialmessaging')
        self._logger = getLogger("fastapi")

        s3_whatsapp_settings = S3Settings()
        s3_whatsapp_settings.form_uploads_bucket = self._settings.s3_bucket_name
        self._s3_client = S3Client(s3_whatsapp_settings)

    def _get_opted_in_conversation(self, conversation_id):
        stmt = select(Conversations.id, Conversations.phone_number, Conversations.profile_name).where(
            Conversations.id == conversation_id,
            Conversations.preference > 0,
            Conversations.on_wa == 1,
        )
        return fetch_one(self._db_session, stmt)

    def send_first_template_message(self, recipient):
        """
        Sends the first_message template to a recipient. This template is sent when the user first messages us
        and contains details on how to unsubscribe.

        :param recipient: The phone number of the end user.
        """
        
        self._logger.info("Sending first template message to user.")
        # Construct the message payload
        message_payload = {
            "messaging_product": "whatsapp",
            "to": f"+{recipient}",
            "type": "template",
            "template": {"language": {"code": "en"}, "name": "first_message"}
        }
        # Encode the message payload to base64
        encoded_message = json.dumps(message_payload).encode()
        # Send the message using AWS End User Messaging Social
        response = self._socialmessaging_client.send_whatsapp_message(
            message=encoded_message,
            originationPhoneNumberId=self._settings.phone_number_id,
            metaApiVersion=self._settings.meta_api_version
        )
        return response
    
    @staticmethod
    def _template_text(wording, components):
        """
        A template's wording with its blanks filled in.

        :param wording: The template's message_preview, with {{name}} blanks and line breaks written as \\n.
        :param components: The components sent to WhatsApp, or None.
        :return: The full message. Without any wording, just what staff typed, or "Template" if they typed nothing.
        """

        values = {
            parameter["parameter_name"]: str(parameter["text"])
            for component in components or []
            for parameter in component["parameters"]
        }
        if not wording:
            typed = [value for name, value in values.items() if name != "user_name"]
            return "\n".join(typed) or "Template"
        # One pass, so a value that happens to contain {{...}} is left as it was typed.
        return re.sub(
            r"\{\{\s*(\w+)\s*\}\}",
            lambda blank: values.get(blank.group(1), blank.group(0)),
            wording.replace("\\n", "\n"),
        )

    def send_template_message(
            self, 
            conversation_id, 
            template_name, 
            previous_messages = None, 
            conversation = None,
            components = None,
        ):
        """
        Send a template message to a user.

        :param conversation_id: The conversation we are adding to.
        :param template_name: The name of the Meta WhatsApp template.
        """

        previous_messages = self.get_conversation(conversation_id) if previous_messages is None else previous_messages

        conversation = self._get_opted_in_conversation(conversation_id) if conversation is None else conversation

        if conversation is None:
            raise HTTPException(status_code=406, detail="No opted in user.")
        
        template = fetch_one(
            self._db_session,
            select(WhatsappTemplates.description, WhatsappTemplates.message_preview).where(WhatsappTemplates.name == template_name),
        )
        if template is None:
            raise HTTPException(status_code=404, detail="No template.")

        # What the patient will read, kept encrypted like any other message. Done before sending,
        # so a problem here can't leave a sent message unrecorded.
        message = self._template_text(template["message_preview"], components)
        encrypted_message = self._kms_client.encrypt_message(message)

        recipient = conversation["phone_number"]

        template_payload = {"language": {"code": "en"}, "name": template_name}
        if components is not None:
            template_payload["components"] = components
        
        # Construct the message payload
        message_payload = {
            "messaging_product": "whatsapp",
            "to": f"+{recipient}",
            "type": "template",
            "template": template_payload
        }
        # Encode the message payload to base64
        encoded_message = json.dumps(message_payload).encode()
        # Send the message using AWS End User Messaging Social
        response = self._socialmessaging_client.send_whatsapp_message(
            message=encoded_message,
            originationPhoneNumberId=self._settings.phone_number_id,
            metaApiVersion=self._settings.meta_api_version
        )

        if response.get("ResponseMetadata", {}).get("HTTPStatusCode", None) == 200 and response.get("messageId", None) is not None:

            metadata_dict = {
                            "template": template["description"]
                        }
            self._db_session.execute(insert(Messages).values(
                conversation_id=conversation_id,
                type="template",
                message=encrypted_message,
                metadata_=metadata_dict,
                is_me=1,
            ))
            self._db_session.commit()
            announce("whatsapp")

        else:
            raise HTTPException(status_code=500, detail="Failed to send WhatsApp message.")
        
        previous_messages["messages"].append({"id": -1, "message": message, "type": "template", "isMe": True, "status": "sending", "metadata": metadata_dict})
        return previous_messages

    def send_message(
            self, 
            conversation_id,
            message_type, 
            message,
        ):
        """
        Sends a WhatsApp message to a user.

        :param conversation_id: The conversation we are adding to.
        :param message_type: Should be text. Could in the future be video, audio or image.
        :param message: The message to be sent to the user.
        """

        previous_messages = self.get_conversation(conversation_id)
        conversation = self._get_opted_in_conversation(conversation_id)
        if conversation is None:
            raise HTTPException(status_code=406, detail="No opted in user.")

        if previous_messages["open"] is False:

            if previous_messages["empty_conversation"] is True:
                return self.send_template_message(
                    conversation_id,
                    "business_initiated_conversation",
                    previous_messages=previous_messages,
                    conversation=conversation,
                    components=[
                        {
                            "type": "body",
                            "parameters": [
                                {
                                    "type": "text",
                                    "parameter_name": "user_name",
                                    "text": conversation["profile_name"]
                                },
                                {
                                    "type": "text",
                                    "parameter_name": "account_update",
                                    "text": message
                                }
                            ]
                        }
                    ]
                )

            return self.send_template_message(
                conversation_id,
                "query_update",
                previous_messages=previous_messages,
                conversation=conversation,
                components=[
                    {
                        "type": "body",
                        "parameters": [
                            {
                                "type": "text",
                                "parameter_name": "user_name",
                                "text": conversation["profile_name"]
                            },
                            {
                                "type": "text",
                                "parameter_name": "response",
                                "text": message
                            }
                        ]
                    }
                ]
            )
        
        recipient = conversation["phone_number"]

        # Construct the message payload
        message_payload = {
            "messaging_product": "whatsapp",
            "to": f"+{recipient}",
            "type": message_type,
            "text": {"body": message}
        }
        
        # Encode the message payload to base64
        encoded_message = json.dumps(message_payload).encode()
        # Send the message using AWS End User Messaging Social
        response = self._socialmessaging_client.send_whatsapp_message(
            message=encoded_message,
            originationPhoneNumberId=self._settings.phone_number_id,
            metaApiVersion=self._settings.meta_api_version
        )

        metadata = None

        if response.get("ResponseMetadata", {}).get("HTTPStatusCode", None) == 200 and response.get("messageId", None) is not None:

            encrypted_message = self._kms_client.encrypt_message(message)

            self._db_session.execute(insert(Messages).values(
                conversation_id=conversation_id,
                message=encrypted_message,
                is_me=1,
            ))
            self._db_session.commit()
            announce("whatsapp")

        else:
            raise HTTPException(status_code=500, detail="Failed to send WhatsApp message.")
        
        previous_messages["messages"].append({"id": -1, "message": message, "type": message_type, "isMe": True, "metadata": metadata, "status": "sending"})
        return previous_messages
    
    def get_channels(self):
        """
        Get a list of active and subscribed conversations.
        :return channels: Fictionary containing a list of conversations and their last message.
        """
        
        # Latest message per conversation. Times are only to the second, so the id settles ties:
        # without it, a chat whose last two messages share a second is listed twice.
        ranked = select(
            Messages.conversation_id,
            Messages.message,
            Messages.metadata_.label("metadata"),
            Messages.created,
            func.row_number()
            .over(partition_by=Messages.conversation_id, order_by=(Messages.created.desc(), Messages.id.desc()))
            .label("position"),
        ).subquery("ranked")
        top_message = select(ranked).where(ranked.c.position == 1).subquery("top_message")
        subtitle = case(
            ((top_message.c.message.is_not(None)) & (top_message.c.message != ""), top_message.c.message),
            (top_message.c.metadata.is_not(None), "Multimedia"),
            else_="No Messages",
        )
        stmt = (
            select(
                Conversations.id,
                Conversations.profile_name,
                Conversations.display_name.label("title"),
                top_message.c.created.label("date"),
                subtitle.label("subtitle"),
                Conversations.read,
                Conversations.on_wa,
            )
            .outerjoin(top_message, Conversations.id == top_message.c.conversation_id)
            .where(Conversations.preference > 0, Conversations.active == 1)
            .order_by(Conversations.read.asc(), top_message.c.created.desc())
        )

        channels = fetch_all(self._db_session, stmt)
        decrypted_channels = []
        current_date = datetime.now().date()
        for _channel in channels:
            channel = _channel
            if _channel["subtitle"] not in ["Multimedia", "No Messages", ""]:
                channel["subtitle"] = self._kms_client.decrypt_message(_channel["subtitle"])
            channel["unread"] = True if not _channel["read"] else False
            decrypted_channels.append(channel)
            if isinstance(_channel["date"], datetime):
                if _channel["date"].date() == current_date:
                    channel["date"] = _channel["date"].time()
                else:
                    channel["date"] = _channel["date"].date()

        return {"channels": channels}

    def get_conversation(self, id, mark_as_read=True):
        """
        Get all of the messages for an individual conversation and conversation status (after 24 hours WhatsApp marks conversations as 'closed')
        :return: Dictionary containing the full list of messages in a conversations and the status of conversations
        """
        
        stmt = (
            select(
                Messages.id,
                Messages.type,
                Messages.message,
                Messages.metadata_.label("metadata"),
                Messages.is_me,
                Messages.status,
                Messages.created,
                Conversations.on_wa,
            )
            .join(Messages, Conversations.id == Messages.conversation_id)
            .where(Conversations.id == id, Conversations.active == 1)
            .order_by(Messages.created.asc())
        )
        messages = fetch_all(self._db_session, stmt)
        formatted_messages = []
        last_user_msg_dt = None

        empty_conversation = len(messages) == 0

        on_wa = True
        for message in messages:
            _message = message
            if message["message"] != "":
                _message["message"] = self._kms_client.decrypt_message(message["message"])
            
            # The JSON column comes back already decoded.
            metadata = message["metadata"] if message["metadata"] else None
            if message["type"] != "text" and metadata:
                s3_key = metadata.get("fp", )
                presigned_url = self._s3_client.get_form_presigned_url(s3_key)
                metadata["preview_url"] = presigned_url
            _message["metadata"] = metadata
            _message["isMe"] = message["is_me"]
            formatted_messages.append(_message)

            if bool(message["is_me"]) is False:
                last_user_msg_dt = message["created"]

            on_wa = message["on_wa"]

        if mark_as_read is True:
            opened = self._db_session.execute(
                update(Conversations).where(Conversations.id == id, Conversations.read == 0).values(read=1)
            )
            self._db_session.commit()
            # Only if it was unread: dashboards fetch chats when told of a change, so telling them of every
            # fetch would never end.
            if opened.rowcount:
                announce("whatsapp")

        if last_user_msg_dt is None:
            return {
                "messages": formatted_messages, 
                "open": False, 
                "empty_conversation": empty_conversation,
                }

        last_user_msg_dt = last_user_msg_dt.replace(tzinfo=utc)
        current_utc = datetime.now(tz=utc)
        time_difference = current_utc - last_user_msg_dt
        conversation_open = time_difference.total_seconds() < 86400

        return {
            "messages": formatted_messages, 
            "open": conversation_open, 
            "empty_conversation": empty_conversation,
            }
    
    def get_unread_conversations(self):
        """
        Get the number of unread messages. (For the number shows above WhatsApp icon)
        """

        stmt = select(func.count(Conversations.id)).where(Conversations.read == 0)
        return self._db_session.scalar(stmt)
    
    def update_message_status(self, whatsapp_webhook_entry):
        """
        Updates a message status from sending -> sent(/failed) -> delivered -> read.
        :param whatsapp_webhook_entry: Dictionary containing WhatsApp webhook body stored in SQS.
        """

        status_update = whatsapp_webhook_entry["changes"][0]["value"]["statuses"][0]
        wamid = status_update.get("id", None)
        recipient_phone_number = status_update["recipient_id"]

        message_columns = select(Messages.id, Messages.metadata_.label("metadata"), Messages.update_timestamp)
        # The latest message we sent to this phone number.
        latest_sent_to_number = (
            message_columns
            .join(Conversations, Conversations.id == Messages.conversation_id)
            .where(Conversations.phone_number == recipient_phone_number, Messages.is_me == 1)
            .order_by(Messages.created.desc())
            .limit(1)
        )

        if wamid is not None:
            message = fetch_one(self._db_session, message_columns.where(Messages.wamid == wamid))
            if message is None:
                message = fetch_one(self._db_session, latest_sent_to_number)
            if message is None:
                self._logger.debug("No message found")
                return
        else:
            message = fetch_one(self._db_session, latest_sent_to_number.where(Messages.type == "template"))
            if message is None:
                self._logger.debug("No template message found")
                return
        
        update_ts = int(status_update["timestamp"])
        new_status = status_update["status"]

        previous_update = message["update_timestamp"]
        if previous_update is not None and previous_update > update_ts:
            self._logger.debug("Not overwriting newer update")
            return
        
        if new_status.lower() == "failed":
            
            # The JSON column comes back already decoded.
            metadata = dict(message["metadata"]) if message["metadata"] is not None else {}
            metadata["failed_reason"] = status_update["errors"]
            message_undeliverable_error = next((err for err in status_update["errors"] if err.get("code", None) == 131026), None)

            if message_undeliverable_error is not None:

                # Number is not on whatsapp
                conversation_id = (
                    select(Messages.conversation_id).where(Messages.id == message["id"]).limit(1).scalar_subquery()
                )
                self._db_session.execute(
                    update(Conversations).where(Conversations.id == conversation_id).values(on_wa=0)
                )
        else:
            metadata = message["metadata"]
        
        self._db_session.execute(
            update(Messages)
            .where(Messages.id == message["id"])
            .values(status=new_status, wamid=wamid, metadata_=metadata, update_timestamp=update_ts)
        )
        self._db_session.commit()
        announce("whatsapp")

    def process_incoming_message(self, whatsapp_webhook_entry, message_id):
        """
        Processes a message eceived from WhatsApp as stored in SQS queue.
        :param whatsapp_webhook_entry: Dictionary containing WhatsApp webhook body stored in SQS.
        :param message_id: SNS message ID.
        :raises Exception: If it couldn't be saved, so it stays in the queue and is tried again.
        """
        if "messages" not in whatsapp_webhook_entry["changes"][0]["value"]:
            self._logger.info("Other WhatsApp queued message")
            if "statuses" in whatsapp_webhook_entry["changes"][0]["value"]:
                self.update_message_status(whatsapp_webhook_entry)
                return
            else:
                self._logger.debug("Different update")
            return
        
        self._logger.debug("extracting")

        webpush_client = WebpushClient(db_session=self._db_session)

        # Extract message details
        phone_number = whatsapp_webhook_entry["changes"][0]["value"]["messages"][0]["from"]
        profile_name = whatsapp_webhook_entry["changes"][0]["value"]["contacts"][0]["profile"]["name"]
        message = whatsapp_webhook_entry["changes"][0]["value"]["messages"][0]
        wamid = message["id"]
        message_type = message.get("type", "text") 

        # So a message isn't saved twice, and a new customer doesn't get two conversations.
        with one_at_a_time(self._db_session, f"whatsapp-{phone_number}"):

            # Check if this is a repeated SQS message
            existing_message = fetch_one(
                self._db_session, select(Messages.id).where(Messages.sns_message_id == message_id)
            )

            if existing_message is not None:
                self._logger.debug("repeated message")
                return

            # 1️⃣ Check if the phone number exists in `conversations`
            conversation = fetch_one(
                self._db_session, select(Conversations.id).where(Conversations.phone_number == phone_number)
            )

            new_convo = False
            if not conversation:
                self._logger.debug("Adding new conversation.")
                # 2️⃣ If not found, create a new conversation
                new_conversation = Conversations(
                    phone_number=phone_number,
                    profile_name=profile_name,
                    display_name=profile_name,
                )
                self._db_session.add(new_conversation)
                self._db_session.commit()
                conversation_id = new_conversation.id
                new_convo = True
                self.send_first_template_message(phone_number)
            else:
                self._logger.debug("Using existing conversation.")
                conversation_id = conversation["id"]

            if message_type == "text":
                # Handle text messages
                self._logger.debug("Message type text")
                message_text = message["text"]["body"]
                preference = 2
                msg_lower = message_text.lower()
                if msg_lower in ["opt-out completely", "unsubscribe", "stop"]:
                    self._logger.debug(f"User opting out completely")
                    preference = 0
                elif msg_lower == "no promotions":
                    self._logger.debug(f"User opted out of promotions")
                    preference = 1
                # 3️⃣ Encrypt the message
                encrypted_message = self._kms_client.encrypt_message(message_text)
                # 4️⃣ Save the message
                self._db_session.execute(insert(Messages).values(
                    conversation_id=conversation_id,
                    wamid=wamid,
                    message=encrypted_message,
                    sns_message_id=message_id,
                ))
                if new_convo is False:
                    self._db_session.execute(
                        update(Conversations)
                        .where(Conversations.id == conversation_id)
                        .values(read=0, preference=preference)
                    )
                self._db_session.commit()
            
                # 4️⃣ Handle Media Messages (Images, Videos, Audio, Documents)
            elif message_type in ["image", "video", "document", "audio"]:
                
                self._logger.debug(f"Message type {message_type}")
                media_id = message[message_type]["id"]
                file_extension = ""

                # If it's a document, get the filename extension
                if message_type == "document":
                    file_extension = os.path.splitext(message["document"]["filename"])[-1]
                    s3_key = f"whatsapp-media/{message_type}/{media_id}{file_extension}"
                else:
                    s3_key = f"whatsapp-media/{message_type}/"

                self._logger.debug("Uploading media to s3.")
                # Retrieve media from WhatsApp and store in S3 using AWS End User Messaging Social
                response = self._socialmessaging_client.get_whatsapp_message_media(
                    mediaId=media_id,
                    originationPhoneNumberId=self._settings.phone_number_id,
                    destinationS3File={
                        'bucketName': self._settings.s3_bucket_name,
                        'key': s3_key
                    }
                )

                if message_type != "document":
                    # For other media types, try to get the file extension from the MIME type.
                    mime_type = message[message_type].get("mime_type")
                    if mime_type:
                        # Guess the extension based on the MIME type (returns something like ".jpg")
                        file_extension = mimetypes.guess_extension(mime_type) or ""
                        file_extension = ".jpeg" if file_extension == ".jpg" else file_extension

                # Construct the S3 URL
                fp = f"{s3_key}{media_id}{file_extension}"

                metadata = {
                    "fp": fp
                }

                caption = message.get(message_type, {}).get("caption", "")
                if caption != "":
                    caption = self._kms_client.encrypt_message(caption)

                # Save the media URL in the database
                self._db_session.execute(insert(Messages).values(
                    conversation_id=conversation_id,
                    wamid=wamid,
                    type=message_type,
                    message=caption,
                    metadata_=metadata,
                    sns_message_id=message_id,
                ))

                if new_convo is False:
                    self._db_session.execute(
                        update(Conversations).where(Conversations.id == conversation_id).values(read=0)
                    )

                self._db_session.commit()

        announce("whatsapp")
        try:
            webpush_client.send_push("New WhatsApp message", "You have received a new WhatsApp message from {}".format(profile_name), "/whatsapp", sites=["lowdham", "calverton"], alert="whatsapp")
        except Exception as error:
            # It's saved, so it mustn't go back in the queue.
            self._logger.error("Push notification failed: %s", type(error).__name__)
