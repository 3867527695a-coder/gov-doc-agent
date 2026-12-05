"""把生成的公文正文导出为符合党政机关公文格式的 .docx"""
from __future__ import annotations

import io
import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml.ns import qn
from docx.shared import Mm, Pt

TITLE_FONT = "方正小标宋简体"
BODY_FONT = "仿宋_GB2312"
H1_FONT = "黑体"
H2_FONT = "楷体_GB2312"

H1 = re.compile(r"^[一二三四五六七八九十]+、")
H2 = re.compile(r"^（[一二三四五六七八九十]+）")
H3 = re.compile(r"^\d+[.．、]")
SIGN = re.compile(r"^[（(]?[\u4e00-\u9fa5]{2,20}(单位|办公室|人民政府|委员会|局|厅|公司)?[）)]?$")


def _clean(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"^#+\s*", "", text)
    text = text.replace("`", "")
    return text.strip()


def _set_font(run, name: str, size: float, bold: bool = False) -> None:
    run.font.name = name
    run.font.size = Pt(size)
    run.bold = bold
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), name)
    rfonts.set(qn("w:ascii"), "Times New Roman")
    rfonts.set(qn("w:hAnsi"), "Times New Roman")


def _page_setup(doc: Document) -> None:
    sec = doc.sections[0]
    sec.page_width = Mm(210)
    sec.page_height = Mm(297)
    sec.top_margin = Mm(37)
    sec.bottom_margin = Mm(35)
    sec.left_margin = Mm(28)
    sec.right_margin = Mm(26)


def _para(doc, text, font, size, *, bold=False, align=None, indent=True, spacing=28):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    pf.line_spacing = Pt(spacing)
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    if indent:
        pf.first_line_indent = Pt(size * 2)      # 首行缩进两字
    if align is not None:
        p.alignment = align
    run = p.add_run(text)
    _set_font(run, font, size, bold)
    return p


def build_docx(text: str, title_hint: str = "公文") -> bytes:
    doc = Document()
    _page_setup(doc)

    lines = [ln for ln in (_clean(x) for x in text.splitlines())]
    lines = [ln for ln in lines if ln and ln not in {"---", "***", "___"}]

    if not lines:
        lines = ["（正文为空）"]

    # 首行当标题：包含公文文种或比较短
    first = lines[0]
    is_title = len(first) <= 60 and re.search(r"(通知|通报|报告|汇报|请示|批复|意见|函|纪要|致辞|讲话)$", first)
    if not is_title and len(lines) > 1:
        _para(doc, first, BODY_FONT, 16)
        body = lines[1:]
    else:
        _para(doc, first, TITLE_FONT, 22, align=WD_ALIGN_PARAGRAPH.CENTER, indent=False, spacing=36)
        doc.add_paragraph()
        body = lines[1:]

    # 落款：末尾两行且较短，右对齐
    tail = []
    while body and len(tail) < 2 and len(body[-1]) <= 30 and not H1.match(body[-1]) and not H3.match(body[-1]):
        tail.insert(0, body.pop())

    for ln in body:
        if H1.match(ln):
            _para(doc, ln, H1_FONT, 16)
        elif H2.match(ln):
            _para(doc, ln, H2_FONT, 16)
        elif H3.match(ln):
            _para(doc, ln, BODY_FONT, 16)
        else:
            _para(doc, ln, BODY_FONT, 16)

    for ln in tail:
        _para(doc, ln, BODY_FONT, 16, align=WD_ALIGN_PARAGRAPH.RIGHT, indent=False)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def suggest_filename(text: str) -> str:
    for ln in text.splitlines():
        ln = _clean(ln)
        if ln and ("通知" in ln or "汇报" in ln or "致辞" in ln or "报告" in ln):
            return re.sub(r"[\\/:*?\"<>|]", "", ln)[:40] + ".docx"
    return "公文.docx"