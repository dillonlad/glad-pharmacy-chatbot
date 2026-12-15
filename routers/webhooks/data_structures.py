from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator


class PdfJobUpdate(BaseModel):
    """What the voicemail_pdf Lambda sends when it finishes a job."""

    status: Literal["complete", "failed"]
    # Where the PDF is in the transcripts bucket. Required when complete.
    output_key: Optional[str] = Field(default=None, max_length=255, pattern=r"^exports/[A-Za-z0-9_-]+\.pdf$")
    error: Optional[str] = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def complete_has_a_file(self):
        if self.status == "complete" and not self.output_key:
            raise ValueError("output_key is required when the job is complete.")
        return self


class PdfJobOut(BaseModel):

    job_id: int
    status: str
