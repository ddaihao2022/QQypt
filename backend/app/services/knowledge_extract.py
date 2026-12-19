"""把上传的文件转成纯文本，作为 AI 知识库。

只做「提取文字」这一件事，不做 OCR、不做分块、不做向量化 ——
知识库是拼进 system prompt 的，超过上下文长度反而会让模型抓不住重点。

xlsx / docx / csv 里的表格统一转成 Markdown 管道表格：
首行是表头，列数按整张表的最宽行补齐，中间和末尾的空单元格都保留，
这样模型看到的仍是「哪一列对应哪个字段」，不会因为空格被吃掉而串列。
"""
from __future__ import annotations

import csv
import io
import re

#: 单文件上限
MAX_BYTES = 5 * 1024 * 1024
#: 单个文件最多保留多少字（再长就截断，避免把上下文挤爆）
MAX_CHARS = 100_000

#: 当纯文本处理的扩展名
TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".csv", ".json", ".yml", ".yaml",
    ".log", ".ini", ".conf", ".xml", ".html", ".htm", ".sql",
}

#: 明确不支持的二进制格式，给一句人话而不是让它乱码
UNSUPPORTED = {
    ".doc": "老版 Word（.doc）不支持，请另存为 .docx 或 .txt",
    ".xls": "老版 Excel（.xls）不支持，请另存为 .xlsx 或 .csv",
    ".ppt": "老版 PPT（.ppt）不支持，请另存为 .pptx 或 PDF",
    ".exe": "可执行文件不能作为知识库",
    ".zip": "压缩包请先解压，逐个上传里面的文档",
    ".png": "图片不支持（需要自己先转成文字）",
    ".jpg": "图片不支持（需要自己先转成文字）",
}


class ExtractError(Exception):
    """提不出文字时抛这个，消息直接给用户看。"""


def _decode(data: bytes) -> str:
    """常见中文编码逐个试，最后用 latin-1 兜底（不会抛错）。"""
    for enc in ("utf-8", "utf-8-sig", "gbk", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _from_pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - 部署缺库时的兜底
        raise ExtractError("服务端缺少 PDF 解析组件，请转成 txt 后上传") from exc

    reader = PdfReader(io.BytesIO(data))
    parts: list[str] = []
    for page in reader.pages:
        try:
            parts.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - 个别页面坏掉不该拖垮整份文件
            continue
    return "\n".join(parts)


def _cell_text(value: object) -> str:
    """把一个单元格转成能安全放进 Markdown 表格的文本。

    空单元格返回空串（调用方负责保留占位）；竖线转义、单元格内换行转 ``<br>``，
    避免一个带竖线或换行的值把整张表的列冲乱。
    """
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""
    text = text.replace("|", "\\|")
    return re.sub(r"[ \t]*\n\s*", "<br>", text)


def _markdown_table(rows: list[list[object]] | tuple | None) -> str:
    """把二维数据渲染成 Markdown 管道表格。

    - 第一行非空记录当表头，下面紧跟 ``| --- | ... |`` 分隔行；
    - 全空行跳过（不生成空记录），但一行里局部的空单元格保留成占位；
    - 列宽取所有行里最右侧非空单元格的位置，短行在右侧补空列，长行截掉
      末尾多余的纯空列 —— 每一行的竖线数量一致，列与列不会错位。
    """
    cleaned: list[list[str]] = []
    for row in rows or []:
        cells = [_cell_text(c) for c in row]
        if any(cells):
            cleaned.append(cells)
    if not cleaned:
        return ""

    width = 0
    for row in cleaned:
        for i in range(len(row) - 1, -1, -1):
            if row[i]:
                width = max(width, i + 1)
                break
    if width <= 0:
        return ""

    normalized = [(row[:width] + [""] * width)[:width] for row in cleaned]
    header = normalized[0]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    for row in normalized[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _from_csv(data: bytes) -> str:
    """CSV → Markdown 表格。支持 UTF-8/GBK、带引号的逗号与单元格内换行。"""
    text = _decode(data).lstrip("\ufeff")
    if not text.strip():
        return ""

    delimiter = ","
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        delimiter = dialect.delimiter or ","
    except csv.Error:
        # 只有一列 / 样本太短时嗅探会失败，按最常见的逗号处理
        pass
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
    except csv.Error:
        # 极端坏数据（引号永远不闭合等）不抛错，退回纯文本让用户至少能看到内容
        return text
    return _markdown_table(rows)


def _from_docx(data: bytes) -> str:
    try:
        import docx
    except ImportError as exc:  # pragma: no cover
        raise ExtractError("服务端缺少 Word 解析组件，请转成 txt 后上传") from exc

    document = docx.Document(io.BytesIO(data))
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    parts: list[str] = []
    # 按正文真实顺序遍历段落和表格；以前的实现先输出全部段落再输出表格，
    # 文档里「说明 → 参数表 → 注意事项」的顺序会被打乱。
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            para = Paragraph(child, document)
            if para.text.strip():
                parts.append(para.text)
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            rows: list[list[str]] = []
            for row in table.rows:
                cells: list[str] = []
                last_tc = None
                for cell in row.cells:
                    tc = cell._tc
                    # 横向合并的单元格在 python-docx 里会被重复返回同一个 tc：
                    # 第一格保留文字，后面的合并位置留空占位，保持列对齐。
                    value = "" if tc is last_tc else cell.text
                    last_tc = tc
                    cells.append(value)
                if any(c.strip() for c in cells):
                    rows.append(cells)
            rendered = _markdown_table(rows)
            if rendered:
                parts.append(rendered)
    return "\n".join(parts)


def _from_xlsx(data: bytes) -> str:
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover
        raise ExtractError("服务端缺少 Excel 解析组件，请另存为 csv 后上传") from exc

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts: list[str] = []
    try:
        for sheet in wb.worksheets:
            parts.append(f"### {sheet.title}")
            rows = list(sheet.iter_rows(values_only=True))
            rendered = _markdown_table(rows)
            if rendered:
                parts.append("")
                parts.append(rendered)
            parts.append("")
    finally:
        wb.close()
    return "\n".join(parts)


def _normalize(text: str) -> str:
    """去 BOM / 空字节，统一换行，压缩连续空行。"""
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in text.split("\n")]
    out: list[str] = []
    blank = 0
    for ln in lines:
        if not ln.strip():
            blank += 1
            if blank > 2:      # 超过两个空行压成一个
                continue
        else:
            blank = 0
        out.append(ln)
    return "\n".join(out).strip()


def extract(filename: str, data: bytes) -> str:
    """从文件字节里提取纯文本。失败抛 :class:`ExtractError`。"""
    if not data:
        raise ExtractError("文件是空的")
    if len(data) > MAX_BYTES:
        raise ExtractError(f"文件超过 {MAX_BYTES // 1024 // 1024} MB，请拆小后再传")

    name = (filename or "未命名").strip()
    ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""

    if ext in UNSUPPORTED:
        raise ExtractError(UNSUPPORTED[ext])

    if ext == ".pdf":
        text = _from_pdf(data)
    elif ext == ".docx":
        text = _from_docx(data)
    elif ext == ".xlsx":
        text = _from_xlsx(data)
    elif ext == ".csv":
        text = _from_csv(data)
    else:
        # 未知扩展名也当文本试一把：能解出可读内容就用，解不出再说
        text = _decode(data)

    text = _normalize(text)
    if not text.strip():
        raise ExtractError("里面没提取到文字（可能是扫描版 PDF 或纯图片）")
    return text[:MAX_CHARS]
