"""知识库切块与关键词检索。

为什么不直接全量拼进 prompt：
一份 10 万字的资料塞进去，模型要么被截断（后面的等于没传），
要么把上下文撑满、回答跑偏、token 还贵。所以按体量自动分流：

    总量 ≤ FULL_INJECT_LIMIT  → 全量拼接（小知识库，检索反而丢信息）
    总量 >  FULL_INJECT_LIMIT → 切块 + 检索 top-K

为什么不用向量检索：
要引 embedding 模型、要调接口花钱、要给每个分块算向量并增量更新。
关键词检索（中文 2-gram + TF-IDF 加权）在「产品文档/客服问答」这类
领域词高度重复的语料上效果够用，且零依赖、零额外成本、毫秒级。
"""
from __future__ import annotations

import logging
import math
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

#: 单个分块的目标长度（字）
CHUNK_SIZE = 500
#: 段落合并时允许的上浮
CHUNK_HARD_MAX = 800
#: 检索返回几块
TOP_K = 5
#: 低于这个总字数就全量拼接，不检索
FULL_INJECT_LIMIT = 8_000

#: 算下来分数低于这个就当没命中。
#: 2-gram 的副作用是噪音多：「怎么」「可以」这种词几乎每块都有，
#: 不设门槛的话问「今天天气怎么样」也会捞出一堆无关资料塞进 prompt。
MIN_RAW_SCORE = 1.6

#: 检索一条都没命中时，如果总量没超过这个数，退回全量拼接。
#: 关键词检索的硬伤是「词不匹配」——用户问「定价」，文档写的是「多少钱」「价格」
#: 「套餐档位」，一个字对不上就零命中，用户看到的是「文档里没查到」。
#: 与其让他怀疑知识库白传了，不如多花点 token 把全文带上去。
FALLBACK_FULL_LIMIT = 30_000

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

logger = logging.getLogger(__name__)

_SENT_SPLIT = re.compile(r"(?<=[。！？!?\n])")
_EN_WORD = re.compile(r"[a-z0-9]{2,}")
_CN_ONLY = re.compile(r"[^\u4e00-\u9fff]")


def split_text(text: str) -> list[str]:
    """按段落切块；单段过长再按句子切。

    段落优先是刻意的：产品文档里「一个功能一段」，按段切出来的块
    语义最完整，比滑动窗口好得多。
    """
    text = (text or "").strip()
    if not text:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    chunks: list[str] = []
    buf = ""

    for para in paragraphs:
        if len(para) > CHUNK_HARD_MAX:
            if buf:
                chunks.append(buf)
                buf = ""
            chunks.extend(_split_sentences(para))
            continue

        if buf and len(buf) + len(para) + 2 > CHUNK_SIZE:
            chunks.append(buf)
            buf = para
        else:
            buf = f"{buf}\n\n{para}" if buf else para

    if buf:
        chunks.append(buf)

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


def tokenize(text: str) -> list[str]:
    """中文按 2-gram、英文按单词。

    2-gram 的好处：不用词典，「退款政策」「政策说明」共享「政策」这个 bigram，
    能命中；坏处是噪音多，靠 IDF 压下去。
    """
    lowered = (text or "").lower()
    words = _EN_WORD.findall(lowered)
    cn = _CN_ONLY.sub("", lowered)
    grams = [cn[i : i + 2] for i in range(len(cn) - 1)] if len(cn) >= 2 else []
    return words + grams


def tokens_to_str(text: str) -> str:
    """存库用：空格分隔，读出来 split 即可，比 JSON 快。"""
    return " ".join(tokenize(text))


def expand_query(query: str) -> set[str]:
    """在原始 2-gram 之外补上同义词的 token。

    用户和文档用词往往对不上（问「定价」、文档写「价格/套餐」），
    只做字面匹配会零命中，然后模型老实回答「没查到」——体验极差。
    """
    tokens = set(tokenize(query))
    for key, alts in QUERY_SYNONYMS.items():
        if key in query:
            for alt in alts:
                tokens.update(tokenize(alt))
    return tokens


def rank(query: str, chunks: list[tuple[int, str, int]], top_k: int = TOP_K) -> list[int]:
    """按相关度排序，返回命中的 chunk id。

    ``chunks`` 是 ``[(id, tokens_str, chars)]``。
    打分是 TF-IDF 的简化版：命中词各自的 IDF 之和，再按块长做归一化
    —— 不归一化的话长块天然占优，检索结果会全是那种「什么都有但什么都不准」的大段。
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
            # 出现得越稀有越有价值
            raw += math.log((total + 1) / (df.get(t, 1) + 1)) + 1
        # 先按原始分过滤噪音，再按块长归一化排序
        if raw < MIN_RAW_SCORE:
            continue
        scored.append((raw / math.sqrt(chars / 100 + 1), cid))

    scored.sort(key=lambda x: (-x[0], x[1]))
    return [cid for _, cid in scored[:top_k]]


async def retrieve(
    session: AsyncSession, bot_id: int, query: str, top_k: int = TOP_K
) -> str:
    """检索出最相关的几块，拼成给模型看的文本。没命中返回空串。"""
    from app.models.ai_chat import AIKnowledgeChunk, AIKnowledgeFile

    rows = (
        await session.execute(
            select(
                AIKnowledgeChunk.id,
                AIKnowledgeChunk.tokens,
                AIKnowledgeChunk.chars,
            ).where(AIKnowledgeChunk.bot_id == bot_id)
        )
    ).all()
    if not rows:
        return ""

    candidates = [(int(r[0]), r[1] or "", int(r[2] or 0)) for r in rows]
    ids: list[int] = []

    # 优先语义检索：只要配了 embedding 模型且分块算过向量，
    # 就能处理「问定价、文档写多少钱」这类词不匹配的情况。
    try:
        from app.services import ai_gateway, knowledge_embedding

        emb_model = await ai_gateway.load_embedding_model(session)
        if emb_model is not None:
            ids = await knowledge_embedding.search(
                session, bot_id, query, emb_model, top_k
            )
    except Exception as exc:  # noqa: BLE001 - 向量检索坏了不能挡住关键词
        logger.warning("向量检索失败，退回关键词：%s", exc)

    if not ids:
        ids = rank(query, candidates, top_k)

    if not ids:
        return ""

    picked = (
        await session.execute(
            select(AIKnowledgeChunk, AIKnowledgeFile.filename)
            .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeChunk.file_id)
            .where(AIKnowledgeChunk.id.in_(ids))
        )
    ).all()

    # 保持 rank 的顺序：model 对靠前的内容更当回事
    order = {cid: i for i, cid in enumerate(ids)}
    picked.sort(key=lambda row: order.get(row[0].id, 999))

    parts: list[str] = []
    for chunk, filename in picked:
        parts.append(f"#### {filename}（第 {chunk.idx + 1} 段）\n{chunk.text.strip()}")
    return "\n\n".join(parts)


async def total_chars(session: AsyncSession, bot_id: int) -> int:
    """知识库总字数，用来决定走全量还是检索。"""
    from app.models.ai_chat import AIKnowledgeFile

    rows = (
        await session.execute(
            select(AIKnowledgeFile.chars).where(AIKnowledgeFile.bot_id == bot_id)
        )
    ).all()
    return sum(int(r[0] or 0) for r in rows)
