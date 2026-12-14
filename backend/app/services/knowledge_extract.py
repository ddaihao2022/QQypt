"""把上传的文件转成纯文本，作为 AI 知识库。

只做「提取文字」这一件事，不做 OCR、不做分块、不做向量化 ——
知识库是拼进 system prompt 的，超过上下文长度反而会让模型抓不住重点。
"""
from __future__ import annotations

import io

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


def _from_docx(data: bytes) -> str:
    try:
        import docx
    except ImportError as exc:  # pragma: no cover
        raise ExtractError("服务端缺少 Word 解析组件，请转成 txt 后上传") from exc

    document = docx.Document(io.BytesIO(data))
    parts = [p.text for p in document.paragraphs if p.text.strip()]
    # 表格里的文字同样有用，按「列 | 列」压平
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _from_xlsx(data: bytes) -> str:
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover
        raise ExtractError("服务端缺少 Excel 解析组件，请另存为 csv 后上传") from exc

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts: list[str] = []
    for sheet in wb.worksheets:
        parts.append(f"### {sheet.title}")
        for row in sheet.iter_rows(values_only=True):
            cells = [str(c).strip() for c in row if c is not None and str(c).strip()]
            if cells:
                parts.append(" | ".join(cells))
        parts.append("")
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
    else:
        # 未知扩展名也当文本试一把：能解出可读内容就用，解不出再说
        text = _decode(data)

    text = _normalize(text)
    if not text.strip():
        raise ExtractError("里面没提取到文字（可能是扫描版 PDF 或纯图片）")
    return text[:MAX_CHARS]
