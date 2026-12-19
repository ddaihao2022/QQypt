"""知识库切块、混合检索与来源标注。

检索策略分三档，按知识库体量自动选择，避免小库漏信息、大库塞爆上下文：

    启用文件总字数 ≤ FULL_INJECT_LIMIT  → 全量拼接（小知识库）
    启用文件总字数 >  FULL_INJECT_LIMIT → 混合检索（向量 + 关键词 RRF，可选 rerank）
    混合检索零命中且 ≤ FALLBACK_FULL_LIMIT → 退回全量（宁可多花 token，也别让用户以为没传资料）

混合检索的两路召回**都会跑**（只要配了 embedding 模型且有向量）：
1. 关键词：中文 2-gram + 英文单词，TF-IDF 简化打分；
2. 向量：查询向量与启用文件的分块算余弦。
自动生成的 FAQ 作为额外关键词召回通道参与融合。各路名次用 Reciprocal Rank Fusion
（RRF，k=60）合成一个有序候选池；若平台配置了 kind=rerank 的重排模型，再把候选池交给
rerank 模型精排。没配重排模型或调用失败时保留 RRF 顺序，不会让问答失败。

所有入口（全量、检索、向量、关键词、FAQ）都只读取 ``AIKnowledgeFile.enabled = True``
的文件：停用/撤回一份资料后，下一次提问立刻不再使用它。
"""
from __future__ import annotations

import logging
import math
import re
import time
from collections.abc import Hashable, Sequence
from dataclasses import dataclass, field, replace

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

#: 单个分块的目标长度（字）
CHUNK_SIZE = 500
#: 段落合并时允许的上浮
CHUNK_HARD_MAX = 800
#: 检索最终返回几块
TOP_K = 5
#: 低于这个总字数就全量拼接，不检索
FULL_INJECT_LIMIT = 8_000
#: 检索一条都没命中时，如果总量没超过这个数，退回全量拼接
FALLBACK_FULL_LIMIT = 30_000
#: 每一路召回先取多少候选给 RRF 融合用（比最终 top-K 大，给融合留空间）
RECALL_K = 20
#: RRF 的平滑常数：排名第 r 的一路贡献 1/(RRF_K + r)。60 是经典默认值
RRF_K = 60
#: RRF 后送给 rerank 的候选数量上限；重排后只保留置信度最高的少量证据
RERANK_CANDIDATES = 12
#: rerank 成功时最终只取前 3 条：交叉编码器已按问题逐条打分，前 3 条通常覆盖答案，
#: 多出来的低分块只会增加 prompt token、稀释注意力并诱发「多引用无关来源」。
#: 没配 rerank 或调用失败时仍保留 RRF 的 TOP_K（5），不牺牲无精排场景的召回。
RERANK_FINAL_K = 3
#: 来源快照里摘录的最大字数，够核对上下文又不撑爆日志
MAX_QUOTE_CHARS = 200
#: 模型没有在正文里写 [S1] 时，脚注最多列多少条已提供资料
MAX_FALLBACK_REFS = 10

#: 算下来分数低于这个就当没命中。
#: 2-gram 的副作用是噪音多：「怎么」「可以」这种词几乎每块都有，
#: 不设门槛的话问「今天天气怎么样」也会捞出一堆无关资料塞进 prompt。
MIN_RAW_SCORE = 1.6

#: 查询扩展：中文同义词。只收高确定性的近义关系，宁缺毋滥。
QUERY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "定价": ("价格", "费用", "套餐", "多少钱", "档位", "收费"),
    "多少钱": ("价格", "定价", "费用", "收费", "套餐"),
    "价格": ("定价", "费用", "多少钱", "套餐", "收费"),
    "费用": ("价格", "定价", "收费", "多少钱"),
    "收费": ("价格", "费用", "定价"),
    "退款": ("退货", "售后", "退费"),
    "退货": ("退款", "售后"),
    "额度": ("配额", "用量", "limit"),
    "配额": ("额度", "用量"),
    "绑定": ("接入", "连接", "配置"),
    "接入": ("绑定", "连接", "配置"),
    "报错": ("错误", "失败", "异常"),
    "失败": ("报错", "错误", "异常"),
    "多少钱一个月": ("价格", "套餐", "月付"),
}

#: 纯寒暄/客套，不需要查知识库：只做严格整句匹配（或很短的重复语气词变体），
#: 避免误伤「你好，套餐多少钱」「谢谢，退款怎么申请」这类带真实问题的句子。
_SMALLTALK_EXACT = frozenset(
    {
        "你好", "您好", "嗨", "哈喽", "hello", "hi", "hey", "在吗", "在不在",
        "在嘛", "早上好", "上午好", "中午好", "下午好", "晚上好", "早安", "晚安",
        "午安", "谢谢", "谢谢你", "谢谢啦", "感谢", "感谢你", "多谢", "谢啦",
        "好的", "好", "好滴", "好嘞", "嗯", "嗯嗯", "哦", "哦哦", "ok", "okay",
        "收到", "明白", "明白了", "知道了", "懂了", "哈哈", "呵呵", "嘿嘿",
        "嘻嘻", "拜拜", "再见", "回头见", "辛苦了", "没事", "没关系", "不客气",
        "厉害", "棒",
    }
)
_SMALLTALK_PUNCT = re.compile(r"[\s\u3000，。！？!?、,.~～…·:：;；\"'“”‘’()（）]+")
_SMALLTALK_FILLER = re.compile(
    r"(哈哈|呵呵|嘿嘿|嘻嘻|嗯嗯|哦哦|好的|谢谢|感谢|辛苦|你|您|了|的|呀|啦|呢|吧|啊|哦|嗯|哈|呵|嘿|好)+"
)

logger = logging.getLogger(__name__)

_SENT_SPLIT = re.compile(r"(?<=[。！？!?\n])")
_EN_WORD = re.compile(r"[a-z0-9]{2,}")
_CN_ONLY = re.compile(r"[^\u4e00-\u9fff]")
_SOURCE_MARK = re.compile(r"\[S(\d+)\]", re.IGNORECASE)
_MD_SEPARATOR = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$")


# ---------------------------------------------------------------- 来源与上下文


@dataclass
class Source:
    """一条可以给用户核对的资料依据。

    ``kind`` 决定 ``paragraph`` 的含义：
    - chunk：检索命中的原文分块，paragraph 是文件内的段号（1-based）；
    - faq：自动生成的 FAQ，paragraph 指向它来源的原始分块段号（可能为空）；
    - full：小知识库全量注入，paragraph 为空，表示引用的是整份文件。
    """

    source_id: str
    file_id: int
    filename: str
    paragraph: int | None = None
    kind: str = "chunk"
    faq_id: int | None = None
    chunk_id: int | None = None
    quote: str = ""
    text: str = ""
    cited: bool = False

    def public(self, *, cited: bool | None = None) -> dict:
        """写进日志/接口的来源快照（不含完整正文，只带短摘录）。"""
        return {
            "source_id": self.source_id,
            "file_id": int(self.file_id),
            "filename": self.filename,
            "paragraph": self.paragraph,
            "kind": self.kind,
            "faq_id": self.faq_id,
            "chunk_id": self.chunk_id,
            "quote": self.quote,
            "cited": bool(self.cited if cited is None else cited),
        }


@dataclass
class KnowledgeContext:
    """一次问答实际送入提示词的知识上下文及可观测元数据。"""

    text: str = ""
    mode: str = "off"
    hit: bool = False
    sources: list[Source] = field(default_factory=list)
    latency_ms: int = 0
    rerank_used: bool = False
    query: str = ""

    @property
    def chunks(self) -> int:
        return len(self.sources)

    def meta(self) -> dict:
        return {
            "kb_mode": self.mode,
            "kb_hit": self.hit,
            "kb_chunks": self.chunks,
            "rerank_used": self.rerank_used,
            "retrieval_ms": self.latency_ms,
        }


def snippet(text: str, limit: int = MAX_QUOTE_CHARS) -> str:
    """压缩空白并截短，日志里可读且不臃肿。"""
    value = re.sub(r"\s+", " ", text or "").strip()
    return value[:limit] + ("…" if len(value) > limit else "")


def _source_ref(source: Source) -> str:
    if source.paragraph:
        loc = f"第 {source.paragraph} 段"
    else:
        loc = "全文" if source.kind == "full" else "段落未知"
    extra = "，FAQ" if source.kind == "faq" else ""
    return f"[{source.source_id}] {source.filename}（{loc}{extra}）"


def strip_source_markers(text: str) -> str:
    """去掉模型输出里的来源编号（如 [S1]），用于关闭「输出参考资料」时。

    只负责清理可见标注，不生成脚注。顺手收掉标注前多余空格和中文标点前的空格，
    避免出现「回答 。」这种痕迹；原始正文内容不改写。
    """
    if not text:
        return text
    cleaned = _SOURCE_MARK.sub("", text)
    cleaned = re.sub(r"[ \t]+(?=[，。！？；：、,.!?;:])", "", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = "\n".join(line.rstrip() for line in cleaned.split("\n"))
    return cleaned.strip()


def attach_citations(
    answer: str, sources: Sequence[Source], *, max_fallback: int = MAX_FALLBACK_REFS
) -> tuple[str, list[dict]]:
    """给答案加可核对的来源脚注，并返回来源快照。

    模型按提示词在相关句末写 ``[S1]``。这里做两件事：
    1. 取出答案里真实出现且有效的来源编号，脚注只列这些，标 ``cited=True``；
    2. 如果模型没写（或写了不存在的编号），**仍然把本次实际提供的资料列在
       「参考资料」脚注里**，并如实标 ``cited=False``。这样用户至少能点开核对
       「模型当时看到了什么」，报表也不会把未标注误算成已引用。
    返回的文本是最终给用户/写日志的版本；来源列表是 JSON 友好的快照。
    """
    if not answer or not sources:
        return answer, []

    by_num: dict[int, Source] = {}
    for source in sources:
        raw = str(source.source_id or "")
        if raw[:1].upper() == "S" and raw[1:].isdigit():
            by_num[int(raw[1:])] = source

    inline_order: list[int] = []
    for match in _SOURCE_MARK.finditer(answer):
        num = int(match.group(1))
        if num in by_num and num not in inline_order:
            inline_order.append(num)

    if inline_order:
        picked = [replace(by_num[num], cited=True) for num in inline_order]
        prefix = "\n\n参考资料："
    else:
        picked = [
            replace(source, cited=False) for source in list(sources)[: max(0, max_fallback)]
        ]
        prefix = "\n\n参考资料（模型未在正文中标注来源，以下为本次提供的资料）："
        if not picked:
            return answer, []

    footer = prefix + "；".join(_source_ref(source) for source in picked)
    final = answer.rstrip() + footer
    return final, [source.public() for source in picked]


# ---------------------------------------------------------------- 切块


def _is_table_line(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("|") and stripped.count("|") >= 2


def _iter_blocks(text: str):
    """把正文切成文本块和完整的 Markdown 表格块。

    表格必须整体识别：按空行切段时，没有空行的连续表格行会成一个段落；
    按句子切又会把每一行拆碎。这里先按「连续以 | 开头的行」聚成 table 块，
    后面才能保持表头/行不被拦腰截断。
    """
    buf: list[str] = []
    table: list[str] = []

    def flush_buf():
        nonlocal buf
        if buf:
            yield ("text", "\n".join(buf))
            buf = []

    def flush_table():
        nonlocal table
        if table:
            yield ("table", "\n".join(table))
            table = []

    for raw in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.rstrip()
        if _is_table_line(line):
            yield from flush_buf()
            table.append(line.strip())
        elif not line.strip():
            yield from flush_table()
            yield from flush_buf()
        else:
            yield from flush_table()
            buf.append(line)
    yield from flush_table()
    yield from flush_buf()


def _split_table(block: str) -> list[str]:
    """按行切大表格，每一片都重复表头；普通大小的表格保持整块。

    单行如果长到超过 CHUNK_HARD_MAX（比如某个超长单元格），宁可让这一片略超上限，
    也不把一行/一个单元格截断——保留结构比机械的字符上限更重要。
    """
    rows = [line.strip() for line in block.splitlines() if line.strip()]
    if not rows:
        return []
    if len(rows) >= 2 and _MD_SEPARATOR.match(rows[1]):
        header = rows[:2]
        body = rows[2:]
    else:
        header = rows[:1]
        body = rows[1:]
    if not body:
        return ["\n".join(line for line in header if line.strip())]

    chunks: list[str] = []
    current = list(header)
    has_body = False
    for row in body:
        candidate = "\n".join(current + [row])
        if has_body and len(candidate) > CHUNK_HARD_MAX:
            chunks.append("\n".join(current))
            current = list(header) + [row]
        else:
            current.append(row)
        has_body = True
    if has_body:
        chunks.append("\n".join(current))
    return chunks


def split_text(text: str) -> list[str]:
    """按段落切块；表格按行切且每片重复表头；单段过长再按句子切。"""
    text = (text or "").strip()
    if not text:
        return []

    chunks: list[str] = []
    buf = ""

    def push_buf():
        nonlocal buf
        if buf:
            chunks.append(buf)
            buf = ""

    for kind, block in _iter_blocks(text):
        para = block.strip()
        if not para:
            continue

        if kind == "table":
            push_buf()
            if len(para) <= CHUNK_HARD_MAX:
                chunks.append(para)
            else:
                chunks.extend(_split_table(para))
            continue

        # 超长文本块：先冲掉已有缓冲，再按句子切
        if len(para) > CHUNK_HARD_MAX:
            push_buf()
            chunks.extend(_split_sentences(para))
            continue

        # 一个块里有换行但不是表格：把换行视作段内换行，参与合并
        if buf and len(buf) + len(para) + 2 > CHUNK_SIZE:
            chunks.append(buf)
            buf = para
        else:
            buf = f"{buf}\n\n{para}" if buf else para

    push_buf()
    return chunks or [text]


def _split_sentences(para: str) -> list[str]:
    parts = [s for s in _SENT_SPLIT.split(para) if s.strip()]
    out: list[str] = []
    buf = ""
    for s in parts:
        if buf and len(buf) + len(s) > CHUNK_SIZE:
            out.append(buf)
            buf = s
        else:
            buf += s
    if buf.strip():
        out.append(buf)
    return out or [para[:CHUNK_SIZE]]


# ---------------------------------------------------------------- 分词 / 关键词召回


def tokenize(text: str) -> list[str]:
    """中文按 2-gram、英文按单词。"""
    lowered = (text or "").lower()
    words = _EN_WORD.findall(lowered)
    cn = _CN_ONLY.sub("", lowered)
    grams = [cn[i : i + 2] for i in range(len(cn) - 1)] if len(cn) >= 2 else []
    return words + grams


def tokens_to_str(text: str) -> str:
    """存库用：空格分隔，读出来 split 即可，比 JSON 快。"""
    return " ".join(tokenize(text))


def expand_query(query: str) -> set[str]:
    """在原始 2-gram 之外补上同义词的 token。"""
    tokens = set(tokenize(query))
    for key, alts in QUERY_SYNONYMS.items():
        if key in query:
            for alt in alts:
                tokens.update(tokenize(alt))
    return tokens


def is_smalltalk(query: str) -> bool:
    """整句是否只是寒暄/道谢/语气词，不含需要知识库回答的实质问题。"""
    text = _SMALLTALK_PUNCT.sub("", (query or "").lower())
    if not text:
        return False
    if text in _SMALLTALK_EXACT:
        return True
    # 「哈哈哈哈」「好滴好滴」「谢谢你啦」等短变体：要求整句只能由语气/客套词组成
    return len(text) <= 12 and _SMALLTALK_FILLER.fullmatch(text) is not None


def rank_scored(
    query: str, chunks: list[tuple[int, str, int]], top_k: int = TOP_K
) -> list[tuple[int, float]]:
    """关键词召回，返回 ``[(chunk_id, score)]``（按相关度降序）。

    ``chunks`` 是 ``[(id, tokens_str, chars)]``。打分是 TF-IDF 的简化版：
    命中词各自的 IDF 之和，再按块长归一化。
    """
    q_tokens = expand_query(query)
    if not q_tokens or not chunks:
        return []

    docs: list[tuple[int, set[str], int]] = []
    df: dict[str, int] = {}
    for cid, tok, chars in chunks:
        ts = set((tok or "").split())
        hit = ts & q_tokens
        if hit:
            docs.append((cid, ts, max(int(chars or 1), 1)))
            for t in hit:
                df[t] = df.get(t, 0) + 1

    if not docs:
        return []

    total = len(chunks)
    scored: list[tuple[float, int]] = []
    for cid, ts, chars in docs:
        raw = 0.0
        for t in ts & q_tokens:
            raw += math.log((total + 1) / (df.get(t, 1) + 1)) + 1
        if raw < MIN_RAW_SCORE:
            continue
        scored.append((raw / math.sqrt(chars / 100 + 1), cid))

    scored.sort(key=lambda x: (-x[0], x[1]))
    return [(cid, score) for score, cid in scored[:top_k]]


def rank(query: str, chunks: list[tuple[int, str, int]], top_k: int = TOP_K) -> list[int]:
    """兼容旧接口：只返回按相关度排序的 chunk id。"""
    return [cid for cid, _ in rank_scored(query, chunks, top_k)]


def rrf_fuse(
    rankings: Sequence[Sequence[Hashable]],
    *,
    k: int = RRF_K,
    top_k: int | None = None,
) -> list[tuple[Hashable, float]]:
    """Reciprocal Rank Fusion：把多路有序候选合成一个排序。

    每一路里排第 r（从 1 开始）的条目贡献 ``1 / (k + r)``，同一路重复出现的
    条目只按首次名次算一次。两路都靠前的条目自然排最前——这正是「向量召回了
    但不够准」时用关键词精确词把对的块顶上去的机制。
    """
    if k < 0:
        raise ValueError("RRF k 不能为负")
    scores: dict[Hashable, float] = {}
    for ranking in rankings:
        # 先对单路去重再编号：同一路重复条目只算首次，且不挤占其它条目的名次
        unique: list[Hashable] = []
        seen: set[Hashable] = set()
        for key in ranking:
            if key not in seen:
                seen.add(key)
                unique.append(key)
        for rank_no, key in enumerate(unique, start=1):
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank_no)
    # repr 兜底保证不同类型 key 混合时也能稳定排序，同分不随查询抖动
    ordered = sorted(scores.items(), key=lambda item: (-item[1], repr(item[0])))
    return ordered if top_k is None else ordered[: max(0, top_k)]


# ---------------------------------------------------------------- 检索与上下文组装


def _format_block(source: Source) -> str:
    if source.paragraph:
        loc = f"第 {source.paragraph} 段"
    else:
        loc = "全文" if source.kind == "full" else "段落未知"
    extra = "｜FAQ" if source.kind == "faq" else ""
    return (
        f"[{source.source_id}] 文件：《{source.filename}》｜{loc}{extra}\n"
        f"{source.text.strip()}"
    )


def _with_ids(sources: list[Source]) -> KnowledgeContext:
    for i, source in enumerate(sources, start=1):
        source.source_id = f"S{i}"
    return KnowledgeContext(
        text="\n\n".join(_format_block(source) for source in sources),
        mode="retrieval",
        hit=bool(sources),
        sources=sources,
    )


async def _enabled_chunk_index_rows(
    session: AsyncSession, bot_id: int
) -> list[tuple[int, str, int]]:
    from app.models.ai_chat import AIKnowledgeChunk, AIKnowledgeFile

    rows = (
        await session.execute(
            select(
                AIKnowledgeChunk.id,
                AIKnowledgeChunk.tokens,
                AIKnowledgeChunk.chars,
            )
            .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeChunk.file_id)
            .where(
                AIKnowledgeChunk.bot_id == bot_id,
                AIKnowledgeFile.enabled.is_(True),
            )
        )
    ).all()
    return [(int(r[0]), r[1] or "", int(r[2] or 0)) for r in rows]


async def _load_candidates(
    session: AsyncSession,
    bot_id: int,
    fused_keys: Sequence[Hashable],
) -> dict[Hashable, Source]:
    """按 RRF 候选 key 批量取原文/FAQ，拼成 Source；不会读取已停用文件。"""
    from app.models.ai_chat import (
        AIKnowledgeChunk,
        AIKnowledgeFAQ,
        AIKnowledgeFile,
    )

    details: dict[Hashable, Source] = {}
    chunk_ids = [
        int(key[1]) for key in fused_keys if isinstance(key, tuple) and key[0] == "chunk"
    ]
    faq_ids = [
        int(key[1]) for key in fused_keys if isinstance(key, tuple) and key[0] == "faq"
    ]

    if chunk_ids:
        rows = (
            await session.execute(
                select(
                    AIKnowledgeChunk.id,
                    AIKnowledgeChunk.file_id,
                    AIKnowledgeChunk.idx,
                    AIKnowledgeChunk.text,
                    AIKnowledgeFile.filename,
                )
                .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeChunk.file_id)
                .where(
                    AIKnowledgeChunk.bot_id == bot_id,
                    AIKnowledgeChunk.id.in_(chunk_ids),
                    AIKnowledgeFile.enabled.is_(True),
                )
            )
        ).all()
        for cid, file_id, idx, text, filename in rows:
            details[("chunk", int(cid))] = Source(
                source_id="",
                file_id=int(file_id),
                filename=filename,
                paragraph=int(idx) + 1,
                kind="chunk",
                chunk_id=int(cid),
                quote=snippet(text),
                text=text or "",
            )

    if faq_ids:
        rows = (
            await session.execute(
                select(
                    AIKnowledgeFAQ.id,
                    AIKnowledgeFAQ.file_id,
                    AIKnowledgeFAQ.source_chunk_id,
                    AIKnowledgeFAQ.question,
                    AIKnowledgeFAQ.answer,
                    AIKnowledgeFile.filename,
                    AIKnowledgeChunk.idx,
                )
                .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeFAQ.file_id)
                .outerjoin(
                    AIKnowledgeChunk, AIKnowledgeChunk.id == AIKnowledgeFAQ.source_chunk_id
                )
                .where(
                    AIKnowledgeFAQ.bot_id == bot_id,
                    AIKnowledgeFAQ.id.in_(faq_ids),
                    AIKnowledgeFile.enabled.is_(True),
                )
            )
        ).all()
        for fid, file_id, source_chunk_id, question, answer, filename, idx in rows:
            text = f"问：{question}\n答：{answer}"
            details[("faq", int(fid))] = Source(
                source_id="",
                file_id=int(file_id),
                filename=filename,
                paragraph=(int(idx) + 1) if idx is not None else None,
                kind="faq",
                faq_id=int(fid),
                chunk_id=int(source_chunk_id) if source_chunk_id is not None else None,
                quote=snippet(answer),
                text=text,
            )
    return details


async def retrieve_context(
    session: AsyncSession, bot_id: int, query: str, top_k: int = TOP_K
) -> KnowledgeContext:
    """混合检索主入口：向量与关键词分别召回 → RRF 融合 → 可选 rerank。

    任何一路失败都只降级那一路（比如向量接口超时仍有关键词），不阻断问答。
    只有两路 + FAQ 都没有候选时才返回 ``mode="miss"``，由调用方决定是否退回全量。
    """
    started = time.perf_counter()
    from app.services import ai_gateway, knowledge_embedding, knowledge_faq, knowledge_rerank

    candidates = await _enabled_chunk_index_rows(session, bot_id)
    keyword_pairs: list[tuple[int, float]] = rank_scored(query, candidates, RECALL_K)
    vector_pairs: list[tuple[int, float]] = []
    faq_pairs: list[tuple[int, float]] = []

    if candidates:
        # 1) 向量召回：配了 embedding 模型就与关键词并行参与融合，不再「向量有结果就直接用」
        try:
            emb_model = await ai_gateway.load_embedding_model(session)
            if emb_model is not None:
                vector_pairs = await knowledge_embedding.search_scored(
                    session, bot_id, query, emb_model, top_k=RECALL_K
                )
        except Exception as exc:  # noqa: BLE001 - 语义路失败不能挡住关键词
            logger.warning("向量召回失败，继续用关键词路：%s", exc)

        # 2) FAQ 关键词召回：自动生成的问法更接近用户口语，单独作为一路参与 RRF
        try:
            faq_pairs = await knowledge_faq.search_faqs_scored(
                session, bot_id, query, limit=5
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("FAQ 召回失败，继续其余路：%s", exc)

    rankings: list[list[Hashable]] = []
    if vector_pairs:
        rankings.append([("chunk", cid) for cid, _ in vector_pairs])
    if keyword_pairs:
        rankings.append([("chunk", cid) for cid, _ in keyword_pairs])
    if faq_pairs:
        rankings.append([("faq", fid) for fid, _ in faq_pairs])

    fused = rrf_fuse(rankings, k=RRF_K, top_k=RERANK_CANDIDATES)
    if not fused:
        return KnowledgeContext(
            mode="miss",
            hit=False,
            latency_ms=int((time.perf_counter() - started) * 1000),
            query=query,
        )

    details = await _load_candidates(session, bot_id, [key for key, _ in fused])
    # 极端情况下文件在两次查询之间被停用：丢掉无效 key，保持 RRF 顺序
    ordered_keys = [key for key, _ in fused if key in details]
    if not ordered_keys:
        return KnowledgeContext(
            mode="miss",
            hit=False,
            latency_ms=int((time.perf_counter() - started) * 1000),
            query=query,
        )

    # 3) rerank：只对 RRF 候选池精排；没有模型/失败时保留 RRF 顺序
    rerank_used = False
    try:
        candidate_pairs = [(key, details[key].text) for key in ordered_keys]
        # 精排成功后只需要前几条高置信证据，少取几条也能降低精排输出与后续 prompt
        rerank_limit = min(max(0, top_k), RERANK_FINAL_K)
        reranked_keys, rerank_used = await knowledge_rerank.rerank_keys(
            session, query, candidate_pairs, top_k=rerank_limit
        )
        valid_reranked = [key for key in reranked_keys if key in details]
        if rerank_used and valid_reranked:
            ordered_keys = valid_reranked
        elif rerank_used:
            # 重排返回了格式正确但全部无效的 key：当作失败退回 RRF
            rerank_used = False
    except Exception as exc:  # noqa: BLE001 - 重排异常必须平滑退回
        logger.warning("rerank 失败，退回 RRF 顺序：%s", exc)
        rerank_used = False

    # 精排成功取少量高置信证据；未精排/降级时保留 RRF 的 top_k，召回不打折
    final_k = min(max(0, top_k), RERANK_FINAL_K) if rerank_used else max(0, top_k)
    picked = [details[key] for key in ordered_keys[:final_k]]
    context = _with_ids(picked)
    context.latency_ms = int((time.perf_counter() - started) * 1000)
    context.rerank_used = bool(rerank_used)
    context.query = query
    return context


async def retrieve(
    session: AsyncSession, bot_id: int, query: str, top_k: int = TOP_K
) -> str:
    """兼容旧调用：只返回拼好的上下文文本，没命中返回空串。"""
    return (await retrieve_context(session, bot_id, query, top_k)).text


async def build_full_context(session: AsyncSession, bot_id: int) -> KnowledgeContext:
    """小知识库全量注入：只取启用文件，并按文件编号成可引用的来源。"""
    started = time.perf_counter()
    from app.models.ai_chat import AIKnowledgeFile

    rows = (
        await session.execute(
            select(AIKnowledgeFile)
            .where(
                AIKnowledgeFile.bot_id == bot_id,
                AIKnowledgeFile.enabled.is_(True),
            )
            .order_by(AIKnowledgeFile.id.asc())
        )
    ).scalars().all()
    sources = [
        Source(
            source_id=f"S{index}",
            file_id=int(row.id),
            filename=row.filename,
            kind="full",
            paragraph=None,
            chunk_id=None,
            quote=snippet(row.content),
            text=(row.content or "").strip(),
        )
        for index, row in enumerate(rows, start=1)
    ]
    if not sources:
        return KnowledgeContext(
            mode="off",
            hit=False,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    return KnowledgeContext(
        text="\n\n".join(_format_block(source) for source in sources),
        mode="full",
        hit=True,
        sources=sources,
        latency_ms=int((time.perf_counter() - started) * 1000),
    )


async def total_chars(session: AsyncSession, bot_id: int) -> int:
    """启用的知识库总字数，用来决定走全量还是检索。"""
    from app.models.ai_chat import AIKnowledgeFile

    value = (
        await session.execute(
            select(func.coalesce(func.sum(AIKnowledgeFile.chars), 0)).where(
                AIKnowledgeFile.bot_id == bot_id,
                AIKnowledgeFile.enabled.is_(True),
            )
        )
    ).scalar()
    return int(value or 0)
