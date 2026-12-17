"""
The Glad Pharmacy page for a voicemail transcript, and for a repeat prescription request: A4, made to be printed, so a white ground, dark text and
nothing that relies on colour. Colours and fonts are the dashboard's (glad-dashboard/src/theme.css); the fonts
in assets/ are its web fonts as TTF, and logo.svg is its logo with the lettering as outlines.
"""

import unicodedata
from datetime import date, datetime, timezone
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


def long_date(value, weekday=False):
    """An ISO date written out, or the text as it is if it isn't one."""
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        return value
    return f"{day:%A} {day.day} {day:%B %Y}" if weekday else f"{day.day} {day:%B %Y}"


def request_rows(details):
    """The picked-out details as (label, value) rows. None where the caller didn't say."""
    required_by, as_said = long_date(details.get("required_by"), weekday=True), details.get("required_by_as_said")
    if as_said:
        required_by = f"{required_by} (said: \u201c{as_said}\u201d)" if required_by else f"\u201c{as_said}\u201d"
    differs = {True: "Yes", False: "No"}.get(details.get("phone_differs_from_caller_id"))
    return [
        ("Name", details.get("full_name")),
        ("Date of birth", long_date(details.get("date_of_birth"))),
        ("Phone number", details.get("phone_number")),
        ("Differs from caller ID", differs or ("Can't tell: number withheld" if details.get("phone_number") else "No number given")),
        ("Email", details.get("email")),
        ("Address", details.get("home_address")),
        ("Collection or delivery", (details.get("fulfilment") or "").capitalize() or None),
        ("Required by", required_by),
        ("More than one patient", "Yes: check who each medicine is for" if details.get("multiple_patients") else "No"),
    ]


class TranscriptPDF(FPDF):

    def __init__(self, footer_note, title="Voicemail transcript"):
        super().__init__(format="A4", unit="mm")
        self._heading = title
        self._footer_note = footer_note
        self.add_font("Body", "", ASSETS / "AtkinsonHyperlegibleNext-Regular.ttf")
        self.add_font("Body", "B", ASSETS / "AtkinsonHyperlegibleNext-Bold.ttf")
        self.add_font("Title", "", ASSETS / "YoungSerif-Regular.ttf")
        self._characters = set(self.fonts["body"].cmap) & set(self.fonts["bodyB"].cmap)
        self.set_margins(MARGIN, 14, MARGIN)
        self.c_margin = 0  # text lines up with the rules
        self.set_auto_page_break(True, margin=24)
        self.set_title(title)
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
            self.cell(WIDTH - 52, 10, self._heading, align="R")
            self.rule(36, NAVY, 0.5)
            self.set_y(42)
        else:
            self.image(ASSETS / "logo.svg", x=MARGIN, y=12, w=24, alt_text="Glad Pharmacy")
            self.style(9.5, color=INK_SOFT)
            self.set_xy(MARGIN + 30, 14)
            self.cell(WIDTH - 30, 5, f"{self._heading}, continued", align="R")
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

    def table_row(self, cells, shade=False, pad=1.8):
        """
        One ruled row. Each cell is (width, parts), and its parts, (text, size, bold, colour), sit under each
        other. Rows never split across pages; returns False, having drawn nothing, if this one needs a new page.
        """
        def lines(width, text, size, bold, color):
            self.style(size, bold, color)
            return self.multi_cell(width - 2 * pad, size * 0.48, self.clean(text), align="L", dry_run=True, output="LINES")

        height = 2 * pad + max(
            sum(len(lines(width, *part)) * part[1] * 0.48 for part in parts) for width, parts in cells
        )
        if self.will_page_break(height) and self.get_y() > 40:
            return False
        x, top = MARGIN, self.get_y()
        if shade:
            self.set_fill_color(*SKY)
            self.rect(MARGIN, top, WIDTH, height, style="F")
        for width, parts in cells:
            y = top + pad
            for text, size, bold, color in parts:
                self.style(size, bold, color)
                self.set_xy(x + pad, y)
                self.multi_cell(width - 2 * pad, size * 0.48, self.clean(text), align="L", new_x="LEFT", new_y="NEXT")
                y = self.get_y()
            x += width
        self.rule(top + height, RULE, 0.25)
        self.set_y(top + height)
        return True

    def request_table(self, rows):
        for label, value in rows:
            cells = [
                (48, [(label, 10.5, False, INK_SOFT)]),
                (WIDTH - 48, [(value, 11.5, True, INK) if value else ("Not mentioned", 10.5, False, INK_SOFT)]),
            ]
            if not self.table_row(cells):
                self.add_page()
                self.table_row(cells)

    def medicines_table(self, medicines):
        columns = [("Medicine", None), ("Strength", "strength"), ("Dose", "dose"), ("Form", "form"), ("Quantity", "quantity")]
        widths = [64, 25, 37, 24, 24]
        if any(m.get("for_person") for m in medicines):
            columns.append(("For", "for_person"))
            widths = [52, 22, 32, 22, 21, 25]
        header = [(width, [(label, 9, True, NAVY)]) for width, (label, _) in zip(widths, columns)]
        self.table_row(header, shade=True)
        for medicine in medicines:
            name = medicine.get("name")
            cells = [(widths[0], [
                (name, 11.5, True, INK) if name else ("Name not clear", 11.5, True, AMBER_INK),
                (f"Said: \u201c{medicine.get('as_said') or ''}\u201d", 9.5, False, INK_SOFT),
            ])]
            cells += [(w, [(medicine.get(key) or "\u2013", 10.5, False, INK)]) for w, (_, key) in zip(widths[1:], columns[1:])]
            if not self.table_row(cells):
                self.add_page()
                self.table_row(header, shade=True)
                self.table_row(cells)

    def checklist(self, items):
        """Things to ask the patient, each with a box to tick on paper."""
        for item in items:
            self.room_for(2 * LINE)
            top = self.get_y()
            self.set_draw_color(*INK_SOFT)
            self.set_line_width(0.35)
            self.rect(MARGIN + 0.2, top + 0.9, 3.8, 3.8)
            self.set_xy(MARGIN + 7, top)
            self.style(11)
            self.multi_cell(WIDTH - 7, LINE, self.clean(item), align="L", new_x="LMARGIN", new_y="NEXT")
            self.ln(1.5)

    def empty(self, text):
        self.style(11, color=INK_SOFT)
        self.multi_cell(WIDTH, LINE, text, align="L", new_x="LMARGIN", new_y="NEXT")
        self.ln(3)


def build_pdf(transcript, notes, voicemail=None, printed_by=None, now=None, repeat=False, details=None) -> bytes:
    """
    The finished PDF. The event's shape is described in main.py. A repeat request has its own title and, above
    the transcript, the `details` picked out of it (repeat_requests.SCHEMA), or a line saying there are none.
    """
    voicemail = voicemail or {}
    printed = f"Printed {local_time(now or datetime.now(timezone.utc))}"
    if printed_by:
        printed += f" by {printed_by}"

    pdf = TranscriptPDF(printed, title="Repeat request" if repeat else "Voicemail transcript")
    pdf.add_page()

    if voicemail:
        pdf.details([
            ("Caller", caller_name(voicemail.get("number"))),
            ("Received", local_time(voicemail.get("created")) or "Not given"),
            ("Branch", (voicemail.get("site_name") or "Not given").capitalize()),
            ("Inbox", voicemail.get("inbox_name") or "Not given"),
        ])

    turns = transcript_turns(transcript)
    if turns and details:
        pdf.caution("Transcribed and filled in by a computer. Check every detail against the recording.")
    elif turns and repeat:
        pdf.caution("The details couldn't be picked out of this call. Take them from the recording and transcript.")
    elif turns:
        pdf.caution("Transcribed by a computer. Check names, numbers and medicines against the recording.")
    if details:
        pdf.heading("Request details")
        pdf.ln(-3.5)  # the heading's rule is the table's top line
        pdf.request_table(request_rows(details))
        pdf.ln(7)
        medicines = details.get("medications") or []
        pdf.heading(f"Medicines ({len(medicines)})" if medicines else "Medicines")
        if medicines:
            pdf.ln(-3.5)
            pdf.medicines_table(medicines)
            pdf.ln(7)
        else:
            pdf.empty("No medicines were picked out of this call.")
            pdf.ln(4)
        if details.get("check_with_patient"):
            pdf.heading("Check with the patient")
            pdf.checklist(details["check_with_patient"])
            pdf.ln(5)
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
