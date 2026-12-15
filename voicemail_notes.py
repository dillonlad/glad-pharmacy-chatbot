"""
Staff notes on voicemails (the voicemail_notes table). Any number per voicemail, read oldest first.
Callers check the voicemail exists first.
"""

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import DashboardSites, DashboardUsersV2, VoicemailNotes
from staff_records import BRANCHES


def _as_utc(value: datetime) -> datetime:
    """DATETIME columns hold naive UTC."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def list_notes(db_session: Session, voicemail_id: int) -> list[dict]:
    """A voicemail's notes, oldest first, each with its author's name where we have one."""
    rows = db_session.execute(
        select(VoicemailNotes, DashboardUsersV2.full_name)
        .outerjoin(DashboardUsersV2, DashboardUsersV2.sub == VoicemailNotes.author)
        .where(VoicemailNotes.voicemail_id == voicemail_id)
        # Notes from the same second keep the order they were added in.
        .order_by(VoicemailNotes.timestamp, VoicemailNotes.id)
    ).all()
    return [
        {
            "id": note.id,
            "voicemail_id": note.voicemail_id,
            "content": note.content,
            "timestamp": _as_utc(note.timestamp),
            "author": note.author,
            "author_name": full_name,
        }
        for note, full_name in rows
    ]


def note_authors(db_session: Session, user) -> list[dict]:
    """
    Who a shop account can say is writing a note: active staff with a name, at the account's branches
    (everyone, for an account with no branch, such as the test one). Never the shop accounts themselves.
    """
    stmt = (
        select(DashboardUsersV2.sub, DashboardUsersV2.full_name)
        .where(DashboardUsersV2.active.is_(True), DashboardUsersV2.full_name.is_not(None), DashboardUsersV2.full_name != "")
        .order_by(DashboardUsersV2.full_name)
    )
    branches = [group for group in user.groups if group in BRANCHES]
    if branches:
        stmt = stmt.where(DashboardUsersV2.sites.any(DashboardSites.name.in_(branches)))
    shop_subs = user.cognito_client.shop_account_subs()
    return [{"sub": sub, "name": name} for sub, name in db_session.execute(stmt) if sub not in shop_subs]


def add_note(db_session: Session, voicemail_id: int, content: str, author_sub: str) -> dict:
    """Save a note and return it as list_notes would."""
    note = VoicemailNotes(
        voicemail_id=voicemail_id,
        content=content,
        # Set here rather than by the database so the reply has it without reading the row back.
        timestamp=datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0),
        author=author_sub,
    )
    db_session.add(note)
    db_session.commit()
    author_name = db_session.scalar(select(DashboardUsersV2.full_name).where(DashboardUsersV2.sub == author_sub))
    return {
        "id": note.id,
        "voicemail_id": voicemail_id,
        "content": note.content,
        "timestamp": _as_utc(note.timestamp),
        "author": author_sub,
        "author_name": author_name,
    }
