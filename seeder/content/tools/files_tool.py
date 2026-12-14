"""
title: Dateien und Dokumente
author: Yanick Schraner
version: 1.1.0
required_open_webui_version: 0.11.0
valves: {"slides_render_pages": 4}
description: Creates Word, Excel, PowerPoint and PDF files in the Kanton Basel-Stadt layout, attaches files the code interpreter wrote, reads and searches files attached to the chat, and edits attached Word, PowerPoint and Excel files as a copy (tracked changes in Word). Requires the kdkp_office package of the Bebbi Bot image.
"""

from pydantic import BaseModel, Field

from kdkp_office import office_service
from kdkp_office.office_service import (
    COPY_NOTE,
    MAX_GREP_FILES,
    OFFICE_HEADERS,
    WHOLE,
    XLSX_COMPUTE_NOTE,
    TextCache as _TextCache,
)

_WORKBOOK_TEXTS = office_service.WORKBOOK_TEXTS
_no_file = office_service.no_file

__all__ = [
    "COPY_NOTE",
    "MAX_GREP_FILES",
    "OFFICE_HEADERS",
    "WHOLE",
    "XLSX_COMPUTE_NOTE",
    "_WORKBOOK_TEXTS",
    "Tools",
    "_TextCache",
    "_no_file",
]


class Tools:
    class Valves(BaseModel):
        read_page_chars: int = Field(
            default=40000,
            description="Characters per page that read_docx, read_pptx, read_xlsx and read_file return; the result says where the next page starts.",
        )
        grep_max_hits: int = Field(default=30, description="Matching lines grep_files shows per file.")
        missing_lib_response: str = Field(
            default=(
                "A document library (kdkp_office, openpyxl or WeasyPrint) is missing in this Open WebUI "
                "image. Tell the user the file could not be generated and that an administrator must update "
                "the Open WebUI image."
            ),
            description="Returned to the model when a library a create function needs (kdkp_office, openpyxl, WeasyPrint) is unavailable.",
        )
        pdf_timeout: int = Field(default=120, description="Seconds a request waits for a free PDF rendering slot.")
        excel_create_max_cells: int = Field(
            default=100_000,
            description="Most cells (rows x columns) one call may write; building them takes about 0.4 s per 10,000.",
        )
        word_author: str = Field(
            default="Bebbi Bot", description="Author shown on tracked changes and comments in Word."
        )
        word_track_changes: bool = Field(
            default=True, description="Write edits as tracked changes. Off: apply them directly."
        )
        word_render_pages: int = Field(default=4, description="Pages render_docx shows at most per call.")
        word_render_width: int = Field(default=900, description="Width in pixels of a rendered page.")
        word_render_timeout: int = Field(default=60, description="Seconds LibreOffice may take to render a document.")
        slides_render_pages: int = Field(default=4, description="Slides render_pptx shows at most per call.")
        slides_render_width: int = Field(default=1000, description="Width in pixels of a rendered slide.")
        slides_render_timeout: int = Field(
            default=60, description="Seconds LibreOffice may take to render a presentation."
        )
        slides_render_on_warning: bool = Field(
            default=True, description="Attach images of slides that may overflow to the edit_pptx result."
        )
        excel_allow_lossy: bool = Field(
            default=False,
            description="Edit workbooks with charts, images, pivot tables or macros anyway (openpyxl drops them).",
        )
        excel_max_file_bytes: int = Field(
            default=2 * 1024 * 1024,
            description=(
                "Largest .xlsx file these tools load. A file of 2 MB with a formula column and no stored results takes "
                "10 s and 390 MB (read_xlsx), 5 s and 250 MB (edit), 14 s and 410 MB (recalculation), plus 360 MB for LibreOffice."
            ),
        )
        excel_max_unpacked_bytes: int = Field(
            default=16 * 1024 * 1024,
            description="Largest workbook, unpacked, these tools load (the memory follows this size; 12.7 MB took 390 MB).",
        )
        excel_recalculate: bool = Field(
            default=True, description="Recalculate the edited copy with LibreOffice and report formula results."
        )
        excel_recalc_timeout: int = Field(default=60, description="Seconds LibreOffice may take to recalculate.")
        attach_max_bytes: int = Field(
            default=10 * 1024 * 1024,
            description=(
                "Largest file attach_file hands over from the code interpreter. The file travels base64-encoded over "
                "the browser's Socket.IO connection, whose limit is 16 MB."
            ),
        )

    def __init__(self):
        self.valves = self.Valves()
        self.citation = True

    # --- every attached file: list, read, search ---------------------------------------------------------------

    async def list_files(
        self,
        __user__=None,
        __files__=None,
        __chat_id__=None,
    ) -> str:
        """
        List the files of this chat (uploads and edited copies), newest first, with id, size and the function that
        reads each. Use it when it is unclear which file the user means.
        """
        return await office_service.list_chat_files(__user__, __files__, __chat_id__)

    def _office_page(
        self, fmt: str, name: str, version: str, text: str, redirected: bool, start_line, file_id: str = ""
    ) -> str:
        return office_service.office_page(self.valves, fmt, name, version, text, redirected, start_line, file_id)

    async def read_file(
        self,
        file_name: str | None = None,
        start_line: int = 1,
        __user__=None,
        __files__=None,
        __chat_id__=None,
    ) -> str:
        """
        Read a file in this chat as Markdown (tables and headings as extracted by Docling), in pages with line
        numbers. Default for reading, summarizing and checking PDF, Word, PowerPoint and other uploads; Excel goes to
        read_xlsx. Use read_docx or read_pptx only to edit with edit_docx or edit_pptx. In a long file, find the
        passage with grep_files first and read from its line.

        :param file_name: Name of the file. Default: the newest file in the chat.
        :param start_line: Line to start at (1 = the start); a long file comes in pages, the result says where the next starts.
        """
        return await office_service.read_chat_file(self, file_name, start_line, __user__, __files__, __chat_id__)

    async def grep_files(
        self,
        pattern: str,
        file_name: str | None = None,
        ignore_case: bool = True,
        context: int = 1,
        count_only: bool = False,
        __user__=None,
        __files__=None,
        __chat_id__=None,
    ) -> str:
        """
        Search the text of the files in this chat for a word, number, name or regular expression; returns the
        matching lines with line numbers. Search first, then read from that line with read_file (read_xlsx for
        Excel). Word and PowerPoint are searched in their Markdown, a table row on one line. If nothing matches, try
        other words, synonyms or a shorter pattern before you say the file does not contain it.

        :param pattern: Text or regular expression (RE2), e.g. "Weiterbildung" or "Art\\.? ?31".
        :param file_name: Search only this file. Default: every file in the chat.
        :param ignore_case: Ignore case. Default true.
        :param context: Lines shown before and after each match, 0 to 5. Default 1.
        :param count_only: Only the number of matching lines per file.
        """
        return await office_service.grep_chat_files(
            self, pattern, file_name, ignore_case, context, count_only, __user__, __files__, __chat_id__
        )

    async def create_docx(
        self,
        content: str,
        title: str | None = None,
        filename: str | None = None,
        __user__=None,
        __event_emitter__=None,
        __chat_id__=None,
        __message_id__=None,
        __files__=None,
        new_document: bool = False,
    ) -> str:
        """
        Create a NEW Word (.docx) file in the Kanton Basel-Stadt layout from Markdown; it is attached to your reply.
        To change an attached Word file, use read_docx and edit_docx instead (they keep its layout).

        Markdown: '#', '##', '###' headings, numbered by Word (do not number them); paragraphs separated by a blank
        line; '-' and '1.' lists, nested by indenting; tables with a header row ('|--:|' aligns right); '>' quotes;
        code blocks. No images or HTML. Symbols such as → ≥ × as Unicode, real formulas between $ signs (LaTeX).

        :param content: The body as Markdown, without the title.
        :param title: The title, unnumbered above the body.
        :param filename: Optional file name.
        :param new_document: True only when the user wants a separate new file although a .docx is attached.
        """
        return await office_service.create_markdown_document(
            self.valves,
            "docx",
            content,
            title,
            filename,
            __user__,
            __event_emitter__,
            __chat_id__,
            __message_id__,
            __files__,
            new_document,
        )

    async def create_pptx(
        self,
        content: str,
        title: str | None = None,
        subtitle: str | None = None,
        filename: str | None = None,
        __user__=None,
        __event_emitter__=None,
        __chat_id__=None,
        __message_id__=None,
        __files__=None,
        new_document: bool = False,
    ) -> str:
        """
        Create a NEW PowerPoint (.pptx) deck in the Kanton Basel-Stadt layout from Markdown; it is attached to your
        reply. To change an attached deck, use read_pptx and edit_pptx instead.

        Every '## ' heading starts a slide and is its title; below it short paragraphs, '-' bullets (nested by two
        spaces), '1.' lists, '### ' bold subheadings and tables. A '## ' heading with nothing below is a section
        divider. About six short bullets per slide: text shrinks to fit, so split long content. Symbols as Unicode,
        not LaTeX.

        :param content: The slides as Markdown, one '## ' heading per slide, without the deck title.
        :param title: The deck title, on a title slide and in every footer.
        :param subtitle: Optional subtitle for the title slide.
        :param filename: Optional file name.
        :param new_document: True only when the user wants a separate new file although a .pptx is attached.
        """
        return await office_service.create_markdown_document(
            self.valves,
            "pptx",
            content,
            title,
            filename,
            __user__,
            __event_emitter__,
            __chat_id__,
            __message_id__,
            __files__,
            new_document,
            subtitle=subtitle,
        )

    async def create_pdf(
        self,
        content: str,
        title: str | None = None,
        filename: str | None = None,
        __user__=None,
        __event_emitter__=None,
        __chat_id__=None,
        __message_id__=None,
    ) -> str:
        """
        Create a PDF in the Kanton Basel-Stadt layout from Markdown, looking like create_docx's Word file and taking
        the same Markdown; it is attached to your reply.

        :param content: The body as Markdown, without the title.
        :param title: The title, unnumbered above the body.
        :param filename: Optional file name.
        """
        return await office_service.create_markdown_document(
            self.valves, "pdf", content, title, filename, __user__, __event_emitter__, __chat_id__, __message_id__
        )

    async def create_xlsx(
        self,
        rows: list,
        headers: list | None = None,
        sheet_name: str | None = None,
        filename: str | None = None,
        __user__=None,
        __event_emitter__=None,
        __chat_id__=None,
        __message_id__=None,
        __files__=None,
        new_document: bool = False,
        column_types: list | None = None,
    ) -> str:
        """
        Create a NEW Excel (.xlsx) file from tabular data; it is attached to your reply. To change an attached Excel
        file, use read_xlsx and edit_xlsx instead.

        With headers the data becomes an Excel table with filters and a frozen header row. Numbers as numbers (1250,
        0.25), not formatted text; dates as "2026-10-15"; formulas as text starting with "=", e.g. "=SUM(B2:B5)".
        Pass column_types whenever columns hold identifiers (PLZ, Fallnummer, AHV, IBAN, Tel), years, percentages or
        dates. One sheet, no charts, colours or merged cells: if asked for those, still create the table and say in
        one sentence what is missing.

        :param rows: The data: a list of rows, each a list of cell values.
        :param headers: Column titles. Give them whenever the columns have names.
        :param sheet_name: Optional sheet name.
        :param filename: Optional file name.
        :param new_document: True only when the user wants a separate new file although a .xlsx is attached.
        :param column_types: One per column: "text", "integer", "number", "percent", "date", "year" or "auto".
        """
        return await office_service.create_xlsx_document(
            self.valves,
            rows,
            headers,
            sheet_name,
            filename,
            __user__,
            __event_emitter__,
            __chat_id__,
            __message_id__,
            __files__,
            new_document,
            column_types,
        )

    async def attach_file(
        self,
        path: str,
        filename: str | None = None,
        __user__=None,
        __event_emitter__=None,
        __event_call__=None,
        __chat_id__=None,
        __message_id__=None,
        __metadata__=None,
    ) -> str:
        """
        Attach a file that your code (execute_code) wrote to /mnt/uploads/ to your reply as a download. Use it for
        files computed or generated in code: synthetic test data, an evaluation, a chart. Do not copy data from the
        code output into create_xlsx or another tool: save the file in code, then attach it.

        Allowed: .xlsx, .docx, .pptx, .pdf, .csv, .txt, .md, .png, .jpg. Files with macros, scripts, embedded
        objects, external links or connections are refused; so are HTML, SVG, archives and other formats.

        :param path: Path of the file, e.g. "/mnt/uploads/testdaten.xlsx".
        :param filename: Optional download name; default: the file's name.
        """
        return await office_service.attach_generated_file(
            self.valves,
            path,
            filename,
            __user__,
            __event_emitter__,
            __chat_id__,
            __message_id__,
            __event_call__,
            __metadata__,
        )

    async def _docx_fetch(self, file_name, __user__, __files__, __chat_id__, exact=None):
        return await office_service.fetch_office_file("docx", file_name, __user__, __files__, __chat_id__, exact)

    async def _docx_open(self, file_name, __user__, __files__, __chat_id__, exact=None):
        return await office_service.open_office_doc(
            "docx", self._docx_fetch, file_name, __user__, __files__, __chat_id__, exact
        )

    async def render_docx(
        self,
        file_name: str | None = None,
        pages: str = "",
        __user__=None,
        __files__=None,
        __chat_id__=None,
    ) -> list:
        """
        Show pages of a Word (.docx) file in this chat as images, close to Word's layout; tracked changes in colour.
        Use it after edit_docx when layout matters (tables, lists, page breaks) or when the user asks how it looks.
        The user sees the images too.

        :param file_name: Name of the .docx file, e.g. an edited copy, or the id of a knowledge base file (search_knowledge_files, list_knowledge). Optional; default: the newest .docx in the chat.
        :param pages: Pages, e.g. "1-2" or "3,5". Default: the first pages.
        """
        return await office_service.render_docx_document(self, file_name, pages, __user__, __files__, __chat_id__)

    async def read_docx(
        self,
        file_name: str | None = None,
        start_line: int = 1,
        __user__=None,
        __files__=None,
        __chat_id__=None,
    ) -> str:
        """
        Read a Word (.docx) file with numbered paragraphs [n] and the version that edit_docx needs; also to check an
        edited copy. For reading without editing, use read_file. Tracked changes show as accepted; headers, footers
        and footnotes are left out; images show as [Bild/Objekt], footnote marks as [Fussnote].

        :param file_name: Name of the .docx file, e.g. an edited copy, or the id of a knowledge base file (search_knowledge_files, list_knowledge). Optional; default: the newest .docx in the chat.
        :param start_line: Line to start at (1 = the start); a long file comes in pages, the result says where the next starts.
        """
        name, version, text, error, redirected, file_id = await self._docx_text(
            file_name, __user__, __files__, __chat_id__
        )
        return error or self._office_page("docx", name, version, text, redirected, start_line, file_id)

    async def _docx_text(self, file_name, __user__, __files__, __chat_id__, exact=None, recalculate=True):
        return await office_service.read_docx_text(self, file_name, __user__, __files__, __chat_id__, exact)

    async def edit_docx(
        self,
        edits: list,
        version: str = "",
        file_name: str | None = None,
        filename: str | None = None,
        __user__=None,
        __event_emitter__=None,
        __chat_id__=None,
        __message_id__=None,
        __files__=None,
    ) -> str:
        """
        Edit a Word (.docx, or old .doc) file in this chat; the edited .docx copy is attached to your reply. Every
        change is a tracked change; what you do not touch stays as it was.

        Call read_docx first and pass its version; all edits refer to that version, not to each other's results, and two edits may not change the same text. Put every change to the file into one call. The chat keeps one edited copy per file and each call overwrites it: before a further call, run read_docx again (the original's name shows the copy). Never call edit_docx twice at once for the same file.

        Each edit is an object; any edit may add "comment" to explain the change:
        - {"action": "rewrite", "paragraph": 12, "text": "the whole paragraph in its new wording"}: preferred for
          rewording, shortening or correcting. Only differing words change. Keep every [Bild/Objekt] and [Fussnote].
          Fills an empty table cell too: read_docx shows it as "(leeres Feld)" (e.g. a form's answer column).
        - {"action": "replace", "find": "exact text", "replace": "new text"}: within one paragraph, also in tables
          and text boxes; "" deletes, "all": true replaces every occurrence.
        - {"action": "insert", "paragraph": 12, "text": "new paragraph", "position": "after"} (or "before"):
          several separated by newlines, in that paragraph's style (after a heading: body text); **bold** and
          *italic* become formatting.
        - {"action": "delete_paragraph", "paragraph": 12}
        - {"action": "comment", "find": "exact text", "comment": "note"}: a Word comment.
        Cannot: headers, footers, footnotes; formatting, styles or layout; images, tables, rows or columns; fields.

        Check the result (each changed paragraph before and after) against the request; render_docx when layout
        matters.

        :param edits: List of edit objects.
        :param version: The version read_docx returned.
        :param file_name: Name of the .docx file, e.g. an edited copy, or the id of a knowledge base file (a form to fill; the filled copy is attached to the chat). Optional; default: the newest .docx in the chat.
        :param filename: Name for the edited copy when it is first created. Default: the original name plus "(bearbeitet)".
        """
        return await office_service.edit_docx_document(
            self,
            edits,
            version,
            file_name,
            filename,
            __user__,
            __event_emitter__,
            __chat_id__,
            __message_id__,
            __files__,
        )

    async def _pptx_fetch(self, file_name, __user__, __files__, __chat_id__, exact=None):
        return await office_service.fetch_office_file("pptx", file_name, __user__, __files__, __chat_id__, exact)

    async def _pptx_open(self, file_name, __user__, __files__, __chat_id__, exact=None):
        return await office_service.open_office_doc(
            "pptx", self._pptx_fetch, file_name, __user__, __files__, __chat_id__, exact
        )

    async def render_pptx(
        self,
        file_name: str | None = None,
        slides: str = "",
        __user__=None,
        __files__=None,
        __chat_id__=None,
    ) -> list:
        """
        Show slides of a PowerPoint (.pptx) file in this chat as images, as PowerPoint would draw them. Use it after
        edit_pptx on every changed slide (text fits, nothing overlaps or is cut off) or when the user asks how a
        slide looks. The user sees the images too.

        :param file_name: Name of the .pptx file, e.g. an edited copy. Optional; default: the newest .pptx in the chat.
        :param slides: Slides, e.g. "2" or "1-3,5". Default: the first slides.
        """
        return await office_service.render_pptx_document(self, file_name, slides, __user__, __files__, __chat_id__)

    async def read_pptx(
        self,
        file_name: str | None = None,
        start_line: int = 1,
        __user__=None,
        __files__=None,
        __chat_id__=None,
    ) -> str:
        """
        Read a PowerPoint (.pptx) file slide by slide with numbered paragraphs [n] and the version that edit_pptx
        needs; also to check an edited copy. For reading without editing, use read_file. Text in images and charts
        is not included.

        :param file_name: Name of the .pptx file, e.g. an edited copy. Optional; default: the newest .pptx in the chat.
        :param start_line: Line to start at (1 = the start); a long file comes in pages, the result says where the next starts.
        """
        name, version, text, error, redirected, file_id = await self._pptx_text(
            file_name, __user__, __files__, __chat_id__
        )
        return error or self._office_page("pptx", name, version, text, redirected, start_line, file_id)

    async def _pptx_text(self, file_name, __user__, __files__, __chat_id__, exact=None, recalculate=True):
        return await office_service.read_pptx_text(self, file_name, __user__, __files__, __chat_id__, exact)

    async def edit_pptx(
        self,
        edits: list,
        version: str = "",
        file_name: str | None = None,
        filename: str | None = None,
        __user__=None,
        __event_emitter__=None,
        __chat_id__=None,
        __message_id__=None,
        __files__=None,
    ) -> str | list:
        """
        Edit the text of a PowerPoint (.pptx) file in this chat; the edited copy is attached to your reply. What you
        do not touch stays as it was. The copy does not mark changes: tell the user what you changed.

        Call read_pptx first and pass its version; all edits refer to that version, not to each other's results, and two edits may not change the same text. Put every change to the file into one call. The chat keeps one edited copy per file and each call overwrites it: before a further call, run read_pptx again (the original's name shows the copy). Never call edit_pptx twice at once for the same file.

        Each edit is an object:
        - {"action": "rewrite", "slide": 2, "paragraph": 3, "text": "the paragraph in its new wording"}: preferred
          for rewording, shortening or correcting.
        - {"action": "replace", "find": "exact text", "replace": "new text"}: within one paragraph, in titles,
          text boxes and tables; "slide" limits it, "" deletes, "all": true replaces every occurrence.
        - {"action": "insert", "slide": 2, "paragraph": 3, "text": "new bullet", "position": "after"} (or
          "before"): several separated by newlines, same bullet level; **bold** and *italic* become formatting.
        - {"action": "delete_paragraph", "slide": 2, "paragraph": 3}
        Cannot: add, delete or reorder slides; images, charts, shapes, layout or formatting; speaker notes. Longer
        text can overflow its box (the result warns).

        Check the result against the request, then look at the changed slides with render_pptx.

        :param edits: List of edit objects.
        :param version: The version read_pptx returned.
        :param file_name: Name of the .pptx file, e.g. an edited copy. Optional; default: the newest .pptx in the chat.
        :param filename: Name for the edited copy when it is first created. Default: the original name plus "(bearbeitet)".
        """
        return await office_service.edit_pptx_document(
            self,
            edits,
            version,
            file_name,
            filename,
            __user__,
            __event_emitter__,
            __chat_id__,
            __message_id__,
            __files__,
        )

    async def _xlsx_open(self, file_name, __user__, __files__, __chat_id__, exact=None):
        return await office_service.fetch_office_file("xlsx", file_name, __user__, __files__, __chat_id__, exact)

    async def read_xlsx(
        self,
        file_name: str | None = None,
        start_line: int = 1,
        __user__=None,
        __files__=None,
        __chat_id__=None,
    ) -> str:
        """
        Read an Excel (.xlsx) file: every sheet, every non-empty cell with its A1 reference, formulas with their
        value, and the version that edit_xlsx needs; also to check an edited copy. No formatting or charts.

        :param file_name: Name of the .xlsx file, e.g. an edited copy. Optional; default: the newest .xlsx in the chat.
        :param start_line: Line to start at (1 = the start); a long file comes in pages, the result says where the next starts.
        """
        name, version, text, error, redirected, file_id = await self._xlsx_text(
            file_name, __user__, __files__, __chat_id__
        )
        return error or self._office_page("xlsx", name, version, text, redirected, start_line, file_id)

    async def _xlsx_text(self, file_name, __user__, __files__, __chat_id__, exact=None, recalculate=True):
        return await office_service.read_xlsx_text(
            self, file_name, __user__, __files__, __chat_id__, exact, recalculate, cache=_WORKBOOK_TEXTS
        )

    async def edit_xlsx(
        self,
        edits: list,
        version: str = "",
        file_name: str | None = None,
        filename: str | None = None,
        __user__=None,
        __event_emitter__=None,
        __chat_id__=None,
        __message_id__=None,
        __files__=None,
    ) -> str:
        """
        Write values or formulas into cells of an Excel (.xlsx) file in this chat; the edited copy is attached to
        your reply. Cells you do not write keep value, formula and format. The copy does not mark changes: tell the
        user which cells you changed.

        Call read_xlsx first and pass its version; all edits refer to that version, not to each other's results, and two edits may not write the same cell. Put every change to the file into one call. The chat keeps one edited copy per file and each call overwrites it: before a further call, run read_xlsx again (the original's name shows the copy). Never call edit_xlsx twice at once for the same file.

        Each edit is an object; "sheet" is optional (default: the active sheet):
        - {"sheet": "Blatt1", "cell": "B4", "value": 1250}: one cell. Numbers as numbers, text as text, "=" starts
          a formula, null or "" clears.
        - {"sheet": "Blatt1", "cell": "A10", "rows": [["Total", "=SUM(B2:B9)"], ["Quelle", "BFS"]]}: a block of
          rows from that cell, also below the current data.
        - "format" sets the number format, e.g. "0.0%" or "#,##0"; dates as {"value": "=DATE(2026,3,1)", "format":
          "dd.mm.yyyy"}. New cells take their neighbours' look.
        Formulas in English with commas, as Excel stores them: "=SUMIFS(B:B,A:A,\"Basel\")", not "=SUMMEWENNS(...;...)".
        Cannot insert or delete rows, columns or sheets, sort, or change existing formatting. To add a row above a
        total, write the new row where the total is and the total one row lower, with formulas that include the new
        row.

        Check the result (changed cells old → new, formula results, error values) against the request.

        :param edits: List of edit objects.
        :param version: The version read_xlsx returned.
        :param file_name: Name of the .xlsx file, e.g. an edited copy. Optional; default: the newest .xlsx in the chat.
        :param filename: Name for the edited copy when it is first created. Default: the original name plus "(bearbeitet)".
        """
        return await office_service.edit_xlsx_document(
            self,
            edits,
            version,
            file_name,
            filename,
            __user__,
            __event_emitter__,
            __chat_id__,
            __message_id__,
            __files__,
        )
