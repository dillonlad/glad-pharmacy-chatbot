from fastapi import APIRouter, Depends, HTTPException
import phonenumbers

from routers.whatsapp.data_structures import Template, MessageRequest, ChannelsOut, MessagesOut, ChannelIn, CreateChannelOut, UpdateChannel
from auth import verify_token
from live import announce
from whatsapp_client import WhatsAppClient
from sqlalchemy import select, update

from database import fetch_all, fetch_one
from database.models import Conversations, WhatsappTemplates

router = APIRouter(prefix="/whatsapp")

@router.get("/templates/", response_model=dict[str, list[Template]])
async def get_templates(user=Depends(verify_token)):
    """
    Get a list of conversations and their latest messages
    """

    db_session = user.db_session

    stmt = select(
        WhatsappTemplates.id,
        WhatsappTemplates.name,
        WhatsappTemplates.description,
        WhatsappTemplates.params,
        WhatsappTemplates.title,
        WhatsappTemplates.message_preview,
    ).where(WhatsappTemplates.selectable == 1)
    templates = fetch_all(db_session, stmt)
    formatted_templates = []
    for tempate in templates:
        formatted_template = tempate
        formatted_template["params"] = tempate["params"].split(",") if tempate["params"] else []
        formatted_templates.append(formatted_template)

    return {
        "templates": formatted_templates,
    }

@router.get("/get-channels/", response_model=ChannelsOut)
async def get_channels(user=Depends(verify_token)):
    """
    Get a list of conversations and their latest messages
    """

    db_session = user.db_session

    whatsapp_client = WhatsAppClient(db_session)
    channels = whatsapp_client.get_channels()

    return channels

@router.post("/channel", response_model=CreateChannelOut)
async def create_channel(
    params: ChannelIn,
    user=Depends(verify_token),
):
    """
    Start a new chat with someone.
    """

    db_session = user.db_session
    try:
        # Parse the phone number with the default region (GB)
        parsed_number = phonenumbers.parse(params.number, "GB")
        
        # Check if the number is valid
        if not phonenumbers.is_valid_number(parsed_number):
            raise ValueError("Invalid phone number")
        
        # Format the number in international format and remove the "+"
        formatted_number = phonenumbers.format_number(parsed_number, phonenumbers.PhoneNumberFormat.E164)
        whatsapp_number = formatted_number[1:]  # Remove the leading '+'
    
    except Exception as e:
        raise HTTPException(status_code=550, detail="Invalid phone number.")
    
    existing_number = fetch_one(
        db_session, select(Conversations.id).where(Conversations.phone_number == whatsapp_number)
    )
    if existing_number is not None:
        raise HTTPException(status_code=550, detail="Phone number exists.")
    
    new_conversation = Conversations(
        phone_number=whatsapp_number,
        profile_name=params.name,
        display_name=params.display_name,
        read=1,
    )
    db_session.add(new_conversation)
    db_session.commit()
    announce("whatsapp")
    new_row = new_conversation.id

    whatsapp_client = WhatsAppClient(db_session)
    channels = whatsapp_client.get_channels()

    return {
        "channels": channels["channels"],
        "new_channel_id": new_row,
    }


@router.put("/channel", response_model=ChannelsOut)
async def update_channel(
    channel_id: int, 
    params: UpdateChannel,
    user=Depends(verify_token)
):

    db_session = user.db_session

    existing_channel = fetch_one(
        db_session, select(Conversations.id).where(Conversations.id == channel_id, Conversations.active == 1)
    )
    if existing_channel is None:
        raise HTTPException(status_code=404, detail="Channel not found.")
    
    db_session.execute(update(Conversations).where(Conversations.id == channel_id).values(display_name=params.title))
    db_session.commit()

    whatsapp_client = WhatsAppClient(db_session)
    channels = whatsapp_client.get_channels()

    return channels


@router.get("/conversation/{id}/", response_model=MessagesOut)
async def get_conversation(id: int, user=Depends(verify_token)):
    """
    Get a list of messages in a converation.
    """

    db_session = user.db_session
    whatsapp_client = WhatsAppClient(db_session)
    messages = whatsapp_client.get_conversation(id)

    return messages



@router.post("/send-message/{id}/", response_model=MessagesOut)
async def send_message(
    id: int,
    request: MessageRequest,
    user=Depends(verify_token)
):
    """
    Send an individual whatsapp message.
    """

    db_session = user.db_session
    whatsapp_client = WhatsAppClient(db_session)
    updated_messages = whatsapp_client.send_message(id, request.type, request.message)

    return updated_messages

@router.post("/send-template/{id}/{template_name}/")
async def send_template(
    id: int,
    template_name: str,
    params: dict,
    user=Depends(verify_token)
):
    db_session = user.db_session
    whatsapp_client = WhatsAppClient(db_session)
    
    whatsapp_parameters = params.get("params", None)
    
    components = None
    if whatsapp_parameters is not None:
        message_params = []
        for param_name, param_value in whatsapp_parameters.items():
            message_params.append({"type": "text", "parameter_name": param_name, "text": param_value})
        components = [
            {
                "type": "body",
                "parameters": message_params,
            }
        ]
    updated_messages = whatsapp_client.send_template_message(id, template_name, components=components)

    return updated_messages

