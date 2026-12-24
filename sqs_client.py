import json
import os
import threading
import time
import traceback
from logging import getLogger

import boto3
from pydantic_settings import BaseSettings

from database import SessionLocal
from voicemail_manager import VoicemailManager
from whatsapp_client import WhatsAppClient

# How long a message being processed is hidden from the other copy of the API. If it fails, it's tried again after this.
HIDDEN_SECONDS = 120
LONGEST_PAUSE = 60  # seconds between attempts when the queue can't be reached


class SQSSettings(BaseSettings):

    class Config:
        env_prefix = "sqs_"
        case_sensitive = False

    url: str = ""  # WhatsApp messages
    voicemails_url: str = "https://sqs.eu-west-2.amazonaws.com/891377124166/GladVoicemailQueue"
    # Whether to wait on the queues. By default only on ECS: an API run locally would take real customers' messages.
    listen: bool = "ECS_CONTAINER_METADATA_URI_V4" in os.environ


class Queue:
    """
    A queue that an SNS topic sends to. Each kind says what to do with a message in `process`.
    """

    name: str

    def __init__(self, url):
        
        self._url = url
        self._sqs_client = boto3.client('sqs')
        self._logger = getLogger("uvicorn.error")

    def process(self, message_id, content):
        """
        :param message_id: SNS message ID.
        :param content: What was sent to the topic.
        :raises Exception: If it should be tried again.
        """
        raise NotImplementedError

    def receive(self, wait_seconds, limit):
        """
        Takes messages off the queue, waiting for one to arrive if it's empty.
        """

        response = self._sqs_client.receive_message(
            QueueUrl=self._url,
            MaxNumberOfMessages=limit,
            WaitTimeSeconds=wait_seconds,
            VisibilityTimeout=HIDDEN_SECONDS,
        )
        return response.get("Messages", [])

    def handle(self, message):
        """
        Processes one message and then deletes it from the queue. One that fails stays there to be tried again,
        and after 5 tries AWS moves it to the failed messages queue.
        """

        message_id = None
        try:
            message_body = json.loads(message["Body"])
            message_id = message_body["MessageId"]
            self.process(message_id, json.loads(message_body["Message"]))
            self._sqs_client.delete_message(
                QueueUrl=self._url,
                ReceiptHandle=message["ReceiptHandle"]
            )
        except Exception as error:
            # Where it failed but not the error's own text, which can hold the customer's name and number.
            self._logger.error(
                "%s message %s failed (%s) and will be tried again:\n%s",
                self.name, message_id, type(error).__name__, "".join(traceback.format_tb(error.__traceback__)),
            )


class SQSClient(Queue):
    """
    WhatsApp messages and their delivery updates.
    """

    name = "WhatsApp"

    def __init__(self, whatsapp_client: WhatsAppClient):
        super().__init__(SQSSettings().url)
        self._whatsapp_client = whatsapp_client

    def process(self, message_id, content):
        self._whatsapp_client.process_incoming_message(json.loads(content["whatsAppWebhookEntry"]), message_id)

    def process_queue(self):
        """
        Process everything in the queue now. The listener normally gets there first; this is the backup.
        """

        try:
            while messages := self.receive(wait_seconds=5, limit=10):
                for message in messages:
                    self.handle(message)
        except Exception:
            self._logger.exception("Error fetching messages from SQS")
        finally:
            self._whatsapp_client._db_session.close()


class VoicemailQueue(Queue):
    """
    Voicemail emails. SES saves each one to S3 and then says where.
    """

    name = "Voicemail"

    def __init__(self, voicemail_manager: VoicemailManager):
        super().__init__(SQSSettings().voicemails_url)
        self._voicemail_manager = voicemail_manager

    def process(self, message_id, content):
        # SES also sends a test message when the rule is changed, which has no receipt.
        key = content.get("receipt", {}).get("action", {}).get("objectKey")
        if key:
            self._voicemail_manager.process_voicemail(key)


class QueueListener:
    """
    Waits on one queue for as long as the API runs, in its own thread, so a message is saved within a second
    or so of arriving.
    """

    def __init__(self, name, make_queue):
        """
        :param make_queue: Makes the queue, given a database session.
        """

        self._name = name
        self._make_queue = make_queue
        self._stopping = threading.Event()
        self._thread = None
        self._logger = getLogger("uvicorn.error")

    def start(self):
        self._thread = threading.Thread(target=self._run, name=f"{self._name} queue", daemon=True)
        self._thread.start()

    def ask_to_stop(self):
        self._stopping.set()

    def wait_until_stopped(self, seconds):
        self._thread.join(seconds)

    def _run(self):
        session = None
        client = None
        pause = 1
        while not self._stopping.is_set():
            try:
                if client is None:
                    session = SessionLocal()
                    client = self._make_queue(session)
                    self._logger.info("Waiting on the %s queue", self._name)
                # One at a time, so stopping never leaves others hidden.
                for message in client.receive(wait_seconds=20, limit=1):
                    try:
                        client.handle(message)
                    finally:
                        session.close()  # gives the connection back while we wait
                pause = 1
            except Exception as error:
                self._logger.error("%s queue: %s, trying again in %ss", self._name, type(error).__name__, pause)
                self._stopping.wait(pause)
                pause = min(pause * 2, LONGEST_PAUSE)


def start_listeners():
    """
    Starts waiting on each queue.

    :return: The listeners, for stop_listeners.
    """

    settings = SQSSettings()
    listeners = []
    if settings.listen and settings.url:
        listeners.append(QueueListener("WhatsApp", lambda session: SQSClient(WhatsAppClient(session))))
    if settings.listen and settings.voicemails_url:
        listeners.append(QueueListener("Voicemail", lambda session: VoicemailQueue(VoicemailManager(session))))
    for listener in listeners:
        listener.start()
    return listeners


def stop_listeners(listeners, seconds=25):
    """
    Lets whatever's being saved finish. ECS allows 30 seconds before it kills the API.
    """

    deadline = time.monotonic() + seconds
    for listener in listeners:
        listener.ask_to_stop()
    for listener in listeners:
        listener.wait_until_stopped(max(0, deadline - time.monotonic()))
