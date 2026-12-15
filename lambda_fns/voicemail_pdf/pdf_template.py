"""
The Glad Pharmacy page for a voicemail transcript: A4, made to be printed, so a white ground, dark text and
nothing that relies on colour. Colours and fonts are the dashboard's (glad-dashboard/src/theme.css); the fonts
in assets/ are its web fonts as TTF, and logo.svg is its logo with the lettering as outlines.
"""

import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fpdf import FPDF

ASSETS = Path(__file__).parent / "assets"
LONDON = ZoneInfo("Europe/London")

INK = (16, 38, 59)
INK_SOFT = (63, 85, 104)
NAVY = (22, 61, 99)
RULE = (190, 201, 212)
SKY = (238, 244, 250)
AMBER_BG = (255, 241, 221)
AMBER_EDGE = (236, 191, 124)
AMBER_INK = (122, 74, 5)

MARGIN = 18
WIDTH = 210 - 2 * MARGIN
LABEL_W = 27  # the column beside the transcript and notes
BODY_X = MARGIN + LABEL_W
BODY_W = WIDTH - LABEL_W
LINE = 5.8


def local_time(value, fmt="%d %b %Y, %H:%M"):
    """An API time (ISO, UTC) as UK time for reading, or '' if there isn't a usable one."""
    if not value:
        return ""
    try:
        moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(LONDON).strftime(fmt).lstrip("0")


def clock(seconds):
    seconds = int(float(seconds or 0))
    return f"{seconds // 60}:{seconds % 60:02d}"


def caller_name(number):
    number = (number or "").strip()
    return "Withheld number" if not number or number.lower() == "anonymous" else number


def transcript_turns(transcript):
    """The transcript as (speaker, start, text) turns. Plain text is one turn with no speaker or time."""
    if isinstance(transcript, str):
        transcript = {"text": transcript}
    turns = [t for t in transcript.get("turns") or [] if (t.get("text") or "").strip()]
    if turns:
        several = len({t.get("speaker") for t in turns}) > 1
        return [(t.get("speaker") if several else None, t.get("start"), t["text"].strip()) for t in turns]
    text = (transcript.get("text") or "").strip()
    return [(None, None, text)] if text else []


class TranscriptPDF(FPDF):

    def __init__(self, footer_note):
        super().__init__(format="A4", unit="mm")
        self._footer_note = footer_note
        self.add_font("Body", "", ASSETS / "AtkinsonHyperlegibleNext-Regular.ttf")
        self.add_font("Body", "B", ASSETS / "AtkinsonHyperlegibleNext-Bold.ttf")
        self.add_font("Title", "", ASSETS / "YoungSerif-Regular.ttf")
        self._characters = set(self.fonts["body"].cmap) & set(self.fonts["bodyB"].cmap)
        self.set_margins(MARGIN, 14, MARGIN)
        self.c_margin = 0  # text lines up with the rules
        self.set_auto_page_break(True, margin=24)
        self.set_title("Voicemail transcript")
        self.set_author("Glad Pharmacy")
        self.set_lang("en-GB")

    def clean(self, text):
        """Text the fonts can draw. Anything they can't (emoji, other alphabets) shows as ? instead of vanishing."""
        out = []
        for char in unicodedata.normalize("NFC", str(text)).replace("\r\n", "\n").replace("\t", "    "):
            if char == "\n" or ord(char) in self._characters:
                out.append(char)
            elif unicodedata.category(char) not in ("Cf", "Cc", "Mn", "Sk"):  # joiners, skin tones and the like draw nothing
                out.append("?")
        return "".join(out)

    def style(self, size, bold=False, color=INK, family="Body"):
        self.set_font(family, "B" if bold else "", size)
        self.set_text_color(*color)

    def header(self):
        if self.page_no() == 1:
            self.image(ASSETS / "logo.svg", x=MARGIN, y=14, w=48, alt_text="Glad Pharmacy")
            self.style(21, color=NAVY, family="Title")
            self.set_xy(MARGIN + 52, 18.5)
            self.cell(WIDTH - 52, 10, "Voicemail transcript", align="R")
            self.rule(36, NAVY, 0.5)
            self.set_y(42)
        else:
            self.image(ASSETS / "logo.svg", x=MARGIN, y=12, w=24, alt_text="Glad Pharmacy")
            self.style(9.5, color=INK_SOFT)
            self.set_xy(MARGIN + 30, 14)
            self.cell(WIDTH - 30, 5, "Voicemail transcript, continued", align="R")
            self.rule(23, RULE, 0.25)
            self.set_y(29)

    def footer(self):
        self.rule(self.h - 18, RULE, 0.25)
        self.set_xy(MARGIN, self.h - 16)
        self.style(8.5, bold=True, color=INK_SOFT)
        self.cell(WIDTH - 30, 4.5, "Confidential: contains patient information")
        self.style(8.5, color=INK_SOFT)
        # {nb} becomes the page count at the end, but is measured as written: allow for the difference.
        extra = self.get_string_width("{nb}") - self.get_string_width("0")
        self.cell(30 + extra, 4.5, f"Page {self.page_no()} of {{nb}}", align="R")
        self.set_xy(MARGIN, self.h - 11.5)
        self.cell(WIDTH, 4.5, self.clean(self._footer_note))

    def rule(self, y, color, thickness):
        self.set_draw_color(*color)
        self.set_line_width(thickness)
        self.line(MARGIN, y, MARGIN + WIDTH, y)

    def room_for(self, height):
        """Start a new page if there isn't this much room left on this one."""
        if self.will_page_break(height):
            self.add_page()

    def heading(self, text):
        self.room_for(26)  # never leave a heading alone at the foot of a page
        self.style(13, bold=True, color=NAVY)
        self.set_x(MARGIN)
        self.cell(WIDTH, 7, text, new_x="LMARGIN", new_y="NEXT")
        self.rule(self.get_y() + 1, RULE, 0.25)
        self.ln(4.5)

    def details(self, facts):
        """The voicemail's details in a tinted panel, two to a row."""
        column = (WIDTH - 12) / 2
        rows = [facts[i:i + 2] for i in range(0, len(facts), 2)]
        top = self.get_y()
        self.set_fill_color(*SKY)
        self.rect(MARGIN, top, WIDTH, 11.5 * len(rows) + 5, style="F", round_corners=True, corner_radius=2)
        for row, pair in enumerate(rows):
            for col, (label, value) in enumerate(pair):
                x, y = MARGIN + 6 + col * column, top + 3.5 + row * 11.5
                self.set_xy(x, y)
                self.style(8.5, color=INK_SOFT)
                self.cell(column, 4, label)
                self.set_xy(x, y + 4)
                self.style(11.5, bold=True)
                self.cell(column, 5.5, self.shorten(self.clean(value), column - 4))
        self.set_y(top + 11.5 * len(rows) + 5 + 5)

    def shorten(self, text, width):
        if self.get_string_width(text) <= width:
            return text
        while text and self.get_string_width(text + "…") > width:
            text = text[:-1]
        return text.rstrip() + "…"

    def caution(self, text):
        top = self.get_y()
        self.set_fill_color(*AMBER_BG)
        self.set_draw_color(*AMBER_EDGE)
        self.set_line_width(0.3)
        self.rect(MARGIN, top, WIDTH, 9, style="DF", round_corners=True, corner_radius=1.5)
        self.set_xy(MARGIN + 4, top)
        self.style(9.5, bold=True, color=AMBER_INK)
        self.cell(WIDTH - 8, 9, text)
        self.set_y(top + 9 + 7)

    def turn(self, speaker, start, text):
        self.room_for(2 * LINE)
        top = self.get_y()
        has_label = speaker or start is not None
        if speaker:
            self.set_xy(MARGIN, top)
            self.style(10, bold=True, color=NAVY)
            self.cell(LABEL_W, LINE, self.shorten(self.clean(speaker), LABEL_W - 2))
        if start is not None:
            self.set_xy(MARGIN, top + (LINE - 0.8 if speaker else 0))
            self.style(9, color=INK_SOFT)
            self.cell(LABEL_W, LINE, clock(start))
        page = self.page
        self.set_xy(BODY_X if has_label else MARGIN, top)
        self.style(11.5)
        self.multi_cell(BODY_W if has_label else WIDTH, LINE, self.clean(text), align="L", new_x="LMARGIN", new_y="NEXT")
        if speaker and self.page == page:
            self.set_y(max(self.get_y(), top + 2 * LINE - 0.8))  # a one-line turn still has a two-line label
        self.ln(3)

    def note(self, author, when, content):
        self.room_for(5.5 + 2 * LINE)
        self.set_x(MARGIN)
        self.style(10.5, bold=True, color=NAVY)
        author = self.shorten(self.clean(author), WIDTH - 50)
        self.cell(self.get_string_width(author) + 3, 5.5, author)
        self.style(9, color=INK_SOFT)
        self.cell(45, 5.5, when, new_x="LMARGIN", new_y="NEXT")
        self.style(11)
        self.multi_cell(WIDTH, LINE, self.clean(content), align="L", new_x="LMARGIN", new_y="NEXT")
        self.ln(3.5)

    def empty(self, text):
        self.style(11, color=INK_SOFT)
        self.multi_cell(WIDTH, LINE, text, align="L", new_x="LMARGIN", new_y="NEXT")
        self.ln(3)


def build_pdf(transcript, notes, voicemail=None, printed_by=None, now=None) -> bytes:
    """The finished PDF. The event's shape is described in main.py."""
    voicemail = voicemail or {}
    printed = f"Printed {local_time(now or datetime.now(timezone.utc))}"
    if printed_by:
        printed += f" by {printed_by}"

    pdf = TranscriptPDF(footer_note=printed)
    pdf.add_page()

    if voicemail:
        pdf.details([
            ("Caller", caller_name(voicemail.get("number"))),
            ("Received", local_time(voicemail.get("created")) or "Not given"),
            ("Branch", (voicemail.get("site_name") or "Not given").capitalize()),
            ("Inbox", voicemail.get("inbox_name") or "Not given"),
        ])

    turns = transcript_turns(transcript)
    if turns:
        pdf.caution("Transcribed by a computer. Check names, numbers and medicines against the recording.")
    pdf.heading("Transcript")
    for speaker, start, text in turns:
        pdf.turn(speaker, start, text)
    if not turns:
        pdf.empty("No speech was found in this recording. Listen to it to be sure.")

    pdf.ln(4)
    pdf.heading(f"Notes ({len(notes)})" if notes else "Notes")
    for note in notes:
        author = note.get("author_name") or "Unknown author"  # `author` is only a Cognito ID
        pdf.note(author, local_time(note.get("timestamp")), note.get("content") or "")
    if not notes:
        pdf.empty("No notes were added to this voicemail.")

    return bytes(pdf.output())
