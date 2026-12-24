import datetime
from typing import Optional

from pydantic import BaseModel


class CheckInOut(BaseModel):
    """Someone in the shop who hasn't been served yet."""

    id: int
    name: str
    postcode: Optional[str] = None
    branch: str  # lowdham | calverton
    collection_id: Optional[int] = None  # the prescription collection they came for, if we found it: show one, not both
    checked_in: datetime.datetime  # UTC


class CheckInsOut(BaseModel):

    check_ins: list[CheckInOut]
    # The collections of people already served today, so they aren't shown as still to come.
    served_collection_ids: list[int] = []
