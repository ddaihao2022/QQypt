"""把 docs/wecom-kb 下的 Markdown 知识库转换成企业微信可上传的 docx。

企业微信智能机器人知识库只接受 *.pdf / *.doc / *.docx / *.xlsx / *.csv，
所以 .md 必须转格式。脚本只处理要上传的 01-08 八篇，不处理 README 和角色设定。

用法：
    python build_docx.py
输出：
    docs/wecom-kb/dist/*.docx
    docs/wecom-kb/dist/faq.xlsx
"""

import csv
import math
import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

BASE = Path(__file__).resolve().parent
DIST = BASE / "dist"

# 要转换的源文件（顺序即目录顺序）
SOURCES = [
    "01-账号登录与安全.md",
    "02-绑定机器人.md",
    "03-接入通道与回调.md",
    "04-消息不回复排查.md",
    "05-快捷回复与自定义API.md",
    "06-插件开发与市场.md",
    "07-套餐额度与支付.md",
    "08-产品说明与边界.md",
]

BODY_FONT = "微软雅黑"
CODE_FONT = "Consolas"
BODY_SIZE = Pt(10.5)


# --------------------------------------------------------------------------
# 排版基础设施
# --------------------------------------------------------------------------

def set_style_font(style, name, size, bold=None, color=None):
    """中文字体必须同时设 w:eastAsia，只设 run.font.name 不生效。"""
    style.font.name = name
    style.font.size = size
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), name)
    rfonts.set(qn("w:ascii"), name)
    rfonts.set(qn("w:hAnsi"), name)
    if bold is not None:
        style.font.bold = bold
    if color is not None:
        style.font.color.rgb = color


def setup_document():
    doc = Document()

    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(2.4)
    section.right_margin = Cm(2.4)
    section.top_margin = Cm(2.2)
    section.bottom_margin = Cm(2.2)

    normal = doc.styles["Normal"]
    set_style_font(normal, BODY_FONT, BODY_SIZE)
    normal.paragraph_format.line_spacing = 1.45
    normal.paragraph_format.space_after = Pt(5)

    for name, size in (("Heading 1", 18), ("Heading 2", 14), ("Heading 3", 11.5)):
        st = doc.styles[name]
        set_style_font(st, BODY_FONT, Pt(size), bold=True, color=RGBColor(0x11, 0x18, 0x27))
        st.paragraph_format.space_before = Pt(14 if name == "Heading 1" else 10)
        st.paragraph_format.space_after = Pt(6)
        st.paragraph_format.keep_with_next = True

    for name in ("List Bullet", "List Number"):
        st = doc.styles[name]
        set_style_font(st, BODY_FONT, BODY_SIZE)
        st.paragraph_format.space_after = Pt(3)
        st.paragraph_format.line_spacing = 1.4

    return doc


# 行内标记：**加粗** 与 `代码`
INLINE = re.compile(r"(\*\*.+?\*\*|`[^`]+`)")


def add_runs(paragraph, text, bold=False):
    """把一行 Markdown 文本拆成若干 run，保留加粗和行内代码。

    支持嵌套：**`code` 和普通字** 里的加粗与行内代码要同时生效，
    否则内层的反引号会被原样打印出来。
    """
    for part in INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            add_runs(paragraph, part[2:-2], bold=True)
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            run = paragraph.add_run(part[1:-1])
            run.font.name = CODE_FONT
            run.font.size = Pt(9.5)
            run.font.color.rgb = RGBColor(0xC7, 0x25, 0x4E)
            if bold:
                run.bold = True
        else:
            run = paragraph.add_run(part)
            if bold:
                run.bold = True


def display_width(text):
    """中文按 2 个宽度算，用于估算列宽比例。"""
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in text)


def strip_markup(text):
    """表格单元格里的标记只去掉符号，保留文字。"""
    return re.sub(r"\*\*|`", "", text)


# --------------------------------------------------------------------------
# Markdown 转换
# --------------------------------------------------------------------------

def add_table(doc, rows):
    """rows 是已切好的单元格二维列表，第一行是表头。"""
    if not rows:
        return

    ncols = max(len(r) for r in rows)
    table = doc.add_table(rows=0, cols=ncols)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    # 必须关掉 autofit，否则列宽由内容自动分布，长中文会被压到换行
    table.autofit = False

    # 按内容宽度分配列宽，可用宽度 16.2cm
    usable = 16.2
    weights = []
    for col in range(ncols):
        widest = max(
            (display_width(strip_markup(r[col])) for r in rows if col < len(r)),
            default=4,
        )
        weights.append(max(widest, 4))
    total = sum(weights)
    widths = [Cm(usable * w / total) for w in weights]

    for row_idx, cells in enumerate(rows):
        row = table.add_row()
        for col in range(ncols):
            cell = row.cells[col]
            cell.width = widths[col]
            text = cells[col] if col < len(cells) else ""
            para = cell.paragraphs[0]
            para.paragraph_format.space_after = Pt(1)
            para.paragraph_format.line_spacing = 1.25
            add_runs(para, text)
            for run in para.runs:
                run.font.size = Pt(9.5)
                if row_idx == 0:
                    run.bold = True
                    run.font.color.rgb = RGBColor(0x11, 0x18, 0x27)

    # 行建好后再写列宽：python-docx 的 columns 依赖 tblGrid
    for col, width in enumerate(widths):
        table.columns[col].width = width

    # 表后留一点呼吸空间
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_after = Pt(0)
    spacer.paragraph_format.line_spacing = 0.6


def add_code_block(doc, lines):
    for line in lines:
        para = doc.add_paragraph()
        para.paragraph_format.left_indent = Cm(0.5)
        para.paragraph_format.space_after = Pt(1)
        para.paragraph_format.line_spacing = 1.15
        run = para.add_run(line if line else " ")
        run.font.name = CODE_FONT
        run.font.size = Pt(9)
        rpr = run._element.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            rfonts = rpr.makeelement(qn("w:rFonts"), {})
            rpr.append(rfonts)
        rfonts.set(qn("w:eastAsia"), BODY_FONT)
    doc.add_paragraph().paragraph_format.space_after = Pt(0)


def convert(md_path: Path) -> Document:
    doc = setup_document()
    lines = md_path.read_text(encoding="utf-8").splitlines()

    i = 0
    table_buf = []
    code_buf = []
    in_code = False
    # 有序列表计数器：按缩进层级各自从 1 开始。
    # 不用 Word 的 List Number 样式，因为同一文档里所有该样式的段落共享一个
    # 编号序列，多个「1./2./3.」会被串成 1..20 的连续编号。
    ol_nums = {}

    def flush_table():
        nonlocal table_buf
        if table_buf:
            add_table(doc, table_buf)
            table_buf = []

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        # ---- 代码块 ----
        if stripped.startswith("```"):
            if in_code:
                add_code_block(doc, code_buf)
                code_buf = []
                in_code = False
            else:
                flush_table()
                ol_nums.clear()
                in_code = True
            i += 1
            continue
        if in_code:
            code_buf.append(line)
            i += 1
            continue

        # ---- 表格 ----
        if stripped.startswith("|"):
            # 跳过分隔行 |---|---|
            if re.fullmatch(r"\|[\s:\-\|]+\|", stripped):
                i += 1
                continue
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            table_buf.append(cells)
            i += 1
            continue
        else:
            flush_table()

        # ---- 空行 ----
        if not stripped:
            i += 1
            continue

        # ---- 标题 ----
        m = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if m:
            ol_nums.clear()
            level = min(len(m.group(1)), 3)
            heading = doc.add_heading(level=level)
            add_runs(heading, m.group(2))
            for run in heading.runs:
                run.font.color.rgb = RGBColor(0x11, 0x18, 0x27)
            i += 1
            continue

        # ---- 分隔线 ----
        if re.fullmatch(r"-{3,}|\*{3,}", stripped):
            i += 1
            continue

        # ---- 引用 ----
        if stripped.startswith(">"):
            ol_nums.clear()
            content = stripped.lstrip(">").strip()
            para = doc.add_paragraph()
            para.paragraph_format.left_indent = Cm(0.6)
            para.paragraph_format.space_before = Pt(4)
            para.paragraph_format.space_after = Pt(6)
            add_runs(para, content)
            for run in para.runs:
                run.font.size = Pt(10)
                run.font.color.rgb = RGBColor(0x5B, 0x64, 0x72)
            # 左侧竖线模拟引用块
            ppr = para._element.get_or_add_pPr()
            borders = ppr.makeelement(qn("w:pBdr"), {})
            left = borders.makeelement(
                qn("w:left"),
                {qn("w:val"): "single", qn("w:sz"): "18",
                 qn("w:space"): "8", qn("w:color"): "C9FF3D"},
            )
            borders.append(left)
            ppr.append(borders)
            i += 1
            continue

        # ---- 列表（用原始行判断缩进，不能先 strip）----
        lm = re.match(r"^(\s*)([-*]|\d+[.)])\s+(.*)$", line)
        if lm:
            spaces = len(lm.group(1).replace("\t", "  "))
            level = min(spaces // 2, 2)
            marker, content = lm.group(2), lm.group(3)

            if marker[0].isdigit():
                ol_nums[level] = ol_nums.get(level, 0) + 1
                for deeper in [k for k in ol_nums if k > level]:
                    del ol_nums[deeper]
                prefix = f"{ol_nums[level]}. "
            else:
                # 无序子项不打断父级有序计数：md 里常见「1. … / - 子项 / 2. …」
                prefix = "• "

            para = doc.add_paragraph()
            para.paragraph_format.left_indent = Cm(0.72 * (level + 1))
            para.paragraph_format.first_line_indent = Cm(-0.72)
            para.paragraph_format.space_after = Pt(3)
            para.paragraph_format.line_spacing = 1.4
            para.add_run(prefix)
            add_runs(para, content)
            i += 1
            continue

        # ---- 普通段落 ----
        ol_nums.clear()
        para = doc.add_paragraph()
        para.paragraph_format.first_line_indent = None
        add_runs(para, stripped)
        i += 1

    flush_table()
    return doc


# --------------------------------------------------------------------------
# faq.csv -> faq.xlsx
# --------------------------------------------------------------------------

def build_xlsx(src: Path, dst: Path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    ws = wb.active
    ws.title = "标准问答对"

    with src.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))

    header_fill = PatternFill("solid", fgColor="146BFF")
    header_font = Font(name="微软雅黑", size=11, bold=True, color="FFFFFF")
    body_font = Font(name="微软雅黑", size=10.5)
    thin = Side(style="thin", color="E3E8F0")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    for r_idx, row in enumerate(rows, start=1):
        for c_idx, value in enumerate(row, start=1):
            cell = ws.cell(row=r_idx, column=c_idx, value=value)
            cell.border = border
            cell.alignment = Alignment(
                vertical="top", wrap_text=True, horizontal="left"
            )
            if r_idx == 1:
                cell.fill = header_fill
                cell.font = header_font
            else:
                cell.font = body_font

    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 96
    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 24
    for r in range(2, ws.max_row + 1):
        # B 列约 40 个中文字一行；行高按行数留 6pt 余量，否则末行会贴底
        text = ws.cell(row=r, column=2).value or ""
        lines = max(1, math.ceil(len(text) / 40))
        ws.row_dimensions[r].height = min(180, max(24, lines * 18 + 6))

    wb.save(dst)
    return len(rows) - 1


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------

def main():
    DIST.mkdir(exist_ok=True)
    produced = []

    for name in SOURCES:
        src = BASE / name
        if not src.exists():
            print(f"[跳过] 找不到 {name}", file=sys.stderr)
            continue
        doc = convert(src)
        out = DIST / (src.stem + ".docx")
        doc.save(out)
        produced.append((out, len(doc.paragraphs), len(doc.tables)))
        print(f"[ok] {out.name:32s} 段落 {len(doc.paragraphs):4d}  表格 {len(doc.tables)}")

    faq_csv = BASE / "faq.csv"
    if faq_csv.exists():
        out = DIST / "faq.xlsx"
        n = build_xlsx(faq_csv, out)
        print(f"[ok] {out.name:32s} 问答对 {n}")

    # 验证：重新打开，确认可读、内容非空
    print("\n--- 验证 ---")
    warnings = 0
    for path, _, _ in produced:
        reopened = Document(path)
        text_len = sum(len(p.text) for p in reopened.paragraphs)
        heads = sum(1 for p in reopened.paragraphs if p.style.name.startswith("Heading"))
        print(f"{path.name:32s} 字符 {text_len:5d}  标题 {heads:2d}  表 {len(reopened.tables)}")
        assert text_len > 500, f"{path.name} 内容过少，转换可能失败"

        # 残留的 ** 或 ` 说明有没解析的嵌套标记
        texts = [p.text for p in reopened.paragraphs]
        for tb in reopened.tables:
            for row in tb.rows:
                for cell in row.cells:
                    texts.append(cell.text)
        leftover = [t for t in texts if "**" in t]
        if leftover:
            warnings += 1
            print(f"  [warn] {path.name} 残留 ** {len(leftover)} 处：{leftover[0][:50]}")

    if warnings:
        print(f"\n注意：{warnings} 个文件有残留标记，需要复查解析器")

    print(f"\n输出目录：{DIST}")


if __name__ == "__main__":
    main()
