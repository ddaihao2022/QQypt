#!/usr/bin/env python3
"""生成知擎智服参赛品牌素材、一页案例卡与项目介绍 PDF（全部为真实项目内容）。

运行：
    python competition/tools/build_visuals.py
输出：
    competition/images/知擎智服-封面-16x9.png
    competition/images/知擎智服-技术架构-16x9.png
    competition/images/知擎智服-一页案例卡.png
    competition/images/知擎智服-品牌标志.png
    competition/知擎智服-品牌标志.svg
    competition/知擎智服-一页案例卡.pdf
    competition/知擎智服-项目介绍.pdf
"""
from __future__ import annotations

import math
import re
import tempfile
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
IMAGES = ROOT / "images"
IMAGES.mkdir(exist_ok=True)

FONT_DIR = Path(r"C:\Windows\Fonts")
FONT_PATHS = {
    "bold": FONT_DIR / "Noto Sans SC Bold (TrueType).otf",
    "medium": FONT_DIR / "Noto Sans SC Medium (TrueType).otf",
    "regular": FONT_DIR / "Noto Sans SC (TrueType).otf",
    "serif": FONT_DIR / "NotoSerifSC-VF.ttf",
}

INK = "#0B1730"
INK2 = "#10213E"
BLUE = "#146BFF"
CYAN = "#55E4FF"
LIME = "#C9FF3D"
GOLD = "#D8B56E"
PAPER = "#F4F7FC"
WHITE = "#FFFFFF"
MUTED = "#5A687C"
LINE = "#E3E9F2"
DARK_TEXT = "#DCE9FF"


@lru_cache(maxsize=512)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONT_PATHS[kind]), size)
    if kind == "serif":
        try:
            f.set_variation_by_name("SemiBold")
        except Exception:
            pass
    return f


def rgb(hexstr: str, alpha: int | None = None):
    if isinstance(hexstr, tuple):
        if alpha is None:
            return hexstr
        return (hexstr[0], hexstr[1], hexstr[2], alpha)
    value = hexstr.lstrip("#")
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return (r, g, b) if alpha is None else (r, g, b, alpha)


def lerp(c1, c2, t: float):
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2))


def gradient_array(w: int, h: int, c1: str, c2: str, c3: str | None = None) -> np.ndarray:
    a, b = np.array(rgb(c1), dtype=float), np.array(rgb(c2), dtype=float)
    x = np.linspace(0.0, 1.0, w, dtype=float)[None, :, None]
    y = np.linspace(0.0, 1.0, h, dtype=float)[:, None, None]
    t = x * 0.62 + y * 0.38
    arr = a[None, None, :] * (1 - t) + b[None, None, :] * t
    if c3:
        c = np.array(rgb(c3), dtype=float)
        t2 = np.clip((x * 0.35 + (1 - y) * 0.65 - 0.35) * 1.4, 0, 1)
        arr = arr * (1 - t2 * 0.35) + c[None, None, :] * (t2 * 0.35)
    return np.clip(arr, 0, 255).astype(np.uint8)


def base_dark(w: int, h: int, c1="#061225", c2="#0C2650", c3="#123B75") -> Image.Image:
    arr = gradient_array(w, h, c1, c2, c3)
    img = Image.fromarray(arr, "RGB").convert("RGBA")
    # soft light blooms
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((int(w * 0.62), int(-h * 0.18), int(w * 1.05), int(h * 0.55)), fill=(30, 123, 255, 110))
    gd.ellipse((int(w * 0.78), int(h * 0.36), int(w * 1.14), int(h * 0.95)), fill=(24, 202, 236, 70))
    gd.ellipse((int(w * 0.02), int(h * 0.72), int(w * 0.36), int(h * 1.18)), fill=(87, 66, 255, 55))
    glow = glow.filter(ImageFilter.GaussianBlur(max(40, int(w * 0.055))))
    img = Image.alpha_composite(img, glow)
    return img


def draw_grid(img: Image.Image, step: int = 84, alpha: int = 13, color="#A7CBFF"):
    w, h = img.size
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    col = rgb(color, alpha)
    for x in range(0, w, step):
        d.line((x, 0, x, h), fill=col, width=1)
    for y in range(0, h, step):
        d.line((0, y, w, y), fill=col, width=1)
    return Image.alpha_composite(img, layer)


def base_light(w: int, h: int) -> Image.Image:
    img = Image.new("RGBA", (w, h), rgb(PAPER))
    # subtle top/bottom tint
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.ellipse((int(w * 0.68), -int(h * 0.35), int(w * 1.2), int(h * 0.35)), fill=(20, 107, 255, 24))
    od.ellipse((-int(w * 0.15), int(h * 0.72), int(w * 0.32), int(h * 1.25)), fill=(85, 228, 255, 22))
    overlay = overlay.filter(ImageFilter.GaussianBlur(int(w * 0.06)))
    return Image.alpha_composite(img, overlay)


def shadow_card(img: Image.Image, box, radius: int, fill="#FFFFFF", outline=None, width: int = 2, shadow_alpha: int = 38, blur: int = 24, offset=(0, 14)):
    x1, y1, x2, y2 = map(int, box)
    w, h = img.size
    pad = blur * 3 + max(abs(offset[0]), abs(offset[1])) + 10
    lx1, ly1 = max(0, x1 - pad), max(0, y1 - pad)
    lx2, ly2 = min(w, x2 + pad), min(h, y2 + pad)
    lw, lh = lx2 - lx1, ly2 - ly1
    shadow = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle((x1 - lx1 + offset[0], y1 - ly1 + offset[1], x2 - lx1 + offset[0], y2 - ly1 + offset[1]), radius=radius, fill=(10, 30, 70, shadow_alpha))
    shadow = shadow.filter(ImageFilter.GaussianBlur(blur))
    region = img.crop((lx1, ly1, lx2, ly2))
    region = Image.alpha_composite(region, shadow)
    img.paste(region, (lx1, ly1))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((x1, y1, x2, y2), radius=radius, fill=rgb(fill), outline=rgb(outline) if outline else None, width=width if outline else 0)
    return d


def tokenize(text: str):
    return re.findall(r"[A-Za-z0-9_./:%+#\-]+|\s+|.", text)


def wrap_lines(draw: ImageDraw.ImageDraw, text: str, fnt: ImageFont.FreeTypeFont, max_width: int):
    lines = []
    for para in str(text).split("\n"):
        if not para:
            lines.append("")
            continue
        current = ""
        for tok in tokenize(para):
            candidate = current + tok
            if draw.textlength(candidate, font=fnt) <= max_width or not current:
                current = candidate
            else:
                if current.strip() and tok and tok[0] in "，。；：、？！）》」】”’…":
                    # 不让收尾标点单独掉到下一行（宁可略微超一点宽度）
                    lines.append((current + tok).rstrip())
                    current = ""
                else:
                    lines.append(current.rstrip())
                    current = tok.lstrip() if tok.strip() else ""
        if current.strip():
            lines.append(current.rstrip())
    return lines


def draw_wrapped(draw, text, x, y, fnt, fill, max_width, line_height=None, max_lines=None, align="left"):
    lines = wrap_lines(draw, text, fnt, max_width)
    if max_lines:
        lines = lines[:max_lines]
    lh = line_height or int(fnt.size * 1.48)
    for line in lines:
        tx = x
        if align == "center":
            tx = x + (max_width - draw.textlength(line, font=fnt)) / 2
        elif align == "right":
            tx = x + max_width - draw.textlength(line, font=fnt)
        draw.text((tx, y), line, font=fnt, fill=rgb(fill))
        y += lh
    return y, len(lines)


def center_text(draw, box, text, fnt, fill):
    x1, y1, x2, y2 = box
    bbox = draw.textbbox((0, 0), text, font=fnt)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text((x1 + (x2 - x1 - tw) / 2 - bbox[0], y1 + (y2 - y1 - th) / 2 - bbox[1]), text, font=fnt, fill=rgb(fill))


def pill(draw, x, y, text, fnt, fill=None, outline=None, text_fill=WHITE, padx=26, pady=13, radius=None, width=2):
    tw = draw.textlength(text, font=fnt)
    tb = draw.textbbox((0, 0), text, font=fnt)
    th = tb[3] - tb[1]
    w, h = int(tw + padx * 2), int(th + pady * 2)
    r = radius if radius is not None else h // 2
    draw.rounded_rectangle((x, y, x + w, y + h), radius=r, fill=rgb(fill) if fill else None, outline=rgb(outline) if outline else None, width=width if outline else 0)
    draw.text((x + padx - tb[0], y + (h - th) / 2 - tb[1]), text, font=fnt, fill=rgb(text_fill))
    return x + w, h


# ---------------------------------------------------------------- brand mark


def make_logo(size: int, tile: bool = True) -> Image.Image:
    ss = 4
    S = size * ss
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    if tile:
        # diagonal blue gradient tile
        arr = gradient_array(S, S, "#146BFF", "#0A2F87", "#27B6FF")
        tile_img = Image.fromarray(arr, "RGB").convert("RGBA")
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.235), fill=255)
        img.paste(tile_img, (0, 0), mask)
        # top-left gloss
        gloss = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        gd = ImageDraw.Draw(gloss)
        gd.ellipse((-int(S * 0.25), -int(S * 0.55), int(S * 0.8), int(S * 0.33)), fill=(255, 255, 255, 45))
        gloss = gloss.filter(ImageFilter.GaussianBlur(int(S * 0.04)))
        clip = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        clip.paste(gloss, (0, 0), mask)
        img = Image.alpha_composite(img, clip)
    d = ImageDraw.Draw(img)

    def P(x, y):
        return (x * S / 512.0, y * S / 512.0)

    # open book: left page and right page with slight perspective
    left = [P(86, 212), P(247, 232), P(247, 397), P(86, 365)]
    right = [P(426, 212), P(265, 232), P(265, 397), P(426, 365)]
    d.polygon(left, fill=(255, 255, 255, 255))
    d.polygon(right, fill=(224, 241, 255, 255))
    # page block edge
    d.line([P(86, 365), P(247, 397), P(426, 365)], fill=(160, 210, 255, 235), width=max(2, int(S * 0.012)))
    # spine
    d.line([P(256, 233), P(256, 399)], fill=(52, 124, 255, 240), width=max(3, int(S * 0.014)))
    # text lines on pages
    line_col = (27, 103, 255, 220)
    light_col = (86, 157, 235, 210)
    for i, y in enumerate((272, 305, 338)):
        w = 112 if i != 2 else 88
        d.line([P(122, y), P(122 + w, y + 10)], fill=line_col, width=max(3, int(S * 0.014)))
        w2 = 105 if i != 2 else 74
        d.line([P(286, y + 3), P(286 + w2, y - 8)], fill=light_col, width=max(3, int(S * 0.014)))
    # glowing lime spark above the spine
    def star(cx, cy, outer, inner, pts=4, rot=-math.pi / 2):
        poly = []
        for i in range(pts * 2):
            ang = rot + i * math.pi / pts
            r = outer if i % 2 == 0 else inner
            poly.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
        return [P(x, y) for x, y in poly]

    # soft spark glow
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((P(292, 70)[0] - S * 0.08, P(292, 70)[1] - S * 0.08, P(292, 70)[0] + S * 0.08, P(292, 70)[1] + S * 0.08), fill=(201, 255, 61, 105))
    glow = glow.filter(ImageFilter.GaussianBlur(int(S * 0.035)))
    img = Image.alpha_composite(img, glow)
    d = ImageDraw.Draw(img)
    d.polygon(star(292, 118, 60, 17), fill=(201, 255, 61, 255))
    d.polygon(star(365, 158, 23, 8), fill=(180, 246, 255, 245))
    # neural nodes linked to right page
    for (cx, cy, r) in ((390, 118, 8), (448, 156, 7), (404, 188, 6)):
        d.ellipse((P(cx - r, cy - r), P(cx + r, cy + r)), fill=(201, 255, 61, 245))
    d.line([P(394, 125), P(432, 152)], fill=(201, 255, 61, 200), width=max(2, int(S * 0.008)))
    d.line([P(440, 162), P(412, 184)], fill=(201, 255, 61, 180), width=max(2, int(S * 0.008)))
    return img.resize((size, size), Image.LANCZOS)


BRAND_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512" role="img" aria-label="知擎智服 KnoPilot 品牌标志">
  <defs>
    <linearGradient id="tile" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#146BFF"/><stop offset="0.62" stop-color="#0B3595"/><stop offset="1" stop-color="#27B6FF"/>
    </linearGradient>
    <radialGradient id="sparkGlow" cx="50%" cy="50%" r="50%">
      <stop offset="0" stop-color="#C9FF3D" stop-opacity="0.55"/><stop offset="1" stop-color="#C9FF3D" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="512" height="512" rx="120" fill="url(#tile)"/>
  <circle cx="292" cy="118" r="62" fill="url(#sparkGlow)"/>
  <polygon points="86,212 247,232 247,397 86,365" fill="#FFFFFF"/>
  <polygon points="426,212 265,232 265,397 426,365" fill="#E0F1FF"/>
  <polyline points="86,365 247,397 426,365" fill="none" stroke="#A0D2FF" stroke-width="6" stroke-linejoin="round"/>
  <line x1="256" y1="233" x2="256" y2="399" stroke="#347CFF" stroke-width="7"/>
  <g stroke="#1B67FF" stroke-width="7" stroke-linecap="round">
    <line x1="122" y1="272" x2="226" y2="281"/><line x1="122" y1="305" x2="231" y2="315"/><line x1="122" y1="338" x2="205" y2="346"/>
  </g>
  <g stroke="#569DEB" stroke-width="7" stroke-linecap="round">
    <line x1="286" y1="275" x2="384" y2="265"/><line x1="286" y1="308" x2="385" y2="298"/><line x1="286" y1="341" x2="354" y2="334"/>
  </g>
  <polygon points="292,62 306,101 347,118 306,135 292,175 278,135 238,118 278,101" fill="#C9FF3D"/>
  <polygon points="365,136 372,150 389,158 372,166 365,180 358,166 342,158 358,150" fill="#B4F6FF"/>
  <g fill="#C9FF3D"><circle cx="390" cy="118" r="8"/><circle cx="448" cy="156" r="7"/><circle cx="404" cy="188" r="6"/></g>
  <g stroke="#C9FF3D" stroke-width="4" stroke-linecap="round"><line x1="394" y1="125" x2="432" y2="152"/><line x1="440" y1="162" x2="412" y2="184"/></g>
</svg>
"""


# ---------------------------------------------------------------- 16:9 cover


def make_cover() -> Image.Image:
    W, H = 1920, 1080
    img = base_dark(W, H, "#041021", "#09224B", "#10417D")
    img = draw_grid(img, 90, 11)
    d = ImageDraw.Draw(img)

    # right hero orbital graphic
    cx, cy = 1490, 492
    orb = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(orb)
    for r, a, wd in ((138, 90, 2), (214, 65, 2), (300, 48, 2), (388, 35, 2)):
        od.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(110, 209, 255, a), width=wd)
    # dashed radial spokes
    for ang in range(0, 360, 30):
        rad = math.radians(ang)
        od.line((cx + math.cos(rad) * 138, cy + math.sin(rad) * 138, cx + math.cos(rad) * 388, cy + math.sin(rad) * 388), fill=(127, 184, 255, 24), width=1)
    # animated-ish nodes
    for ang, r, size, col in ((-72, 300, 10, (85, 228, 255, 235)), (22, 388, 12, (201, 255, 61, 235)), (98, 300, 9, (201, 255, 61, 210)), (160, 388, 8, (85, 228, 255, 210)), (220, 214, 9, (255, 255, 255, 220)), (-22, 214, 8, (201, 255, 61, 220))):
        x, y = cx + math.cos(math.radians(ang)) * r, cy + math.sin(math.radians(ang)) * r
        od.ellipse((x - size, y - size, x + size, y + size), fill=col)
    # core glow
    od.ellipse((cx - 160, cy - 160, cx + 160, cy + 160), fill=(26, 129, 255, 105))
    orb = orb.filter(ImageFilter.GaussianBlur(18))
    img = Image.alpha_composite(img, orb)
    d = ImageDraw.Draw(img)
    # crisp rings
    for r, a in ((138, 95), (214, 62), (300, 42), (388, 30)):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(130, 213, 255, a), width=2)
    # central glass disc + logo
    d.ellipse((cx - 112, cy - 112, cx + 112, cy + 112), fill=(9, 32, 72, 238), outline=(110, 205, 255, 205), width=3)
    d.ellipse((cx - 98, cy - 98, cx + 98, cy + 98), outline=(85, 228, 255, 58), width=2)
    logo = make_logo(154, tile=True)
    img.alpha_composite(logo, (cx - 77, cy - 77))
    # orbiting labels with glass pills
    labels = [
        (cx - 250, cy - 248, "企业知识库", (201, 255, 61, 255)),
        (cx + 155, cy - 250, "自动 FAQ", (150, 232, 255, 255)),
        (cx + 270, cy - 35, "混合检索", (216, 232, 255, 255)),
        (cx + 238, cy + 198, "BGE 精排", (150, 232, 255, 255)),
        (cx - 98, cy + 290, "引用 [S1]", (201, 255, 61, 255)),
        (cx - 318, cy + 140, "人工接管", (216, 232, 255, 255)),
        (cx - 332, cy - 22, "TokenDance", (150, 232, 255, 255)),
    ]
    f_tag = font("medium", 27)
    for x, y, text, color in labels:
        tw = d.textlength(text, font=f_tag)
        w = int(tw + 44)
        # glass card on copy of img
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        od2 = ImageDraw.Draw(overlay)
        od2.rounded_rectangle((x, y, x + w, y + 60), radius=30, fill=(12, 39, 84, 205), outline=(115, 193, 255, 120), width=2)
        img = Image.alpha_composite(img, overlay)
        d = ImageDraw.Draw(img)
        d.text((x + 22, y + 11), text, font=f_tag, fill=color)

    # left brand block
    logo_big = make_logo(150, tile=True)
    img.alpha_composite(logo_big, (128, 106))
    d = ImageDraw.Draw(img)
    d.text((304, 112), "知擎智服", font=font("serif", 114), fill=rgb(WHITE))
    d.text((314, 246), "KnoPilot", font=font("serif", 44), fill=rgb(GOLD))
    # small top-right corner pill on left region
    pill(d, 128, 328, "企业知识库  ×  AI 客服  ×  人机协同", font("medium", 28), fill=(14, 39, 78, 165), outline="#3D79C7", text_fill="#AFE9FF", padx=24, pady=12)

    # headline
    d.text((128, 424), "以知识为擎", font=font("bold", 126), fill=rgb(WHITE))
    d.text((128, 574), "让每一次服务", font=font("bold", 96), fill=rgb("#F2F7FF"))
    d.text((718, 574), "更专业", font=font("bold", 96), fill=rgb("#8FEAFF"))
    # accent underline under 更专业
    d.line((724, 691, 1010, 691), fill=rgb(LIME), width=5)
    d.text((128, 724), "面向企业私域与社群场景的可信 AI 客服平台", font=font("medium", 40), fill=rgb("#C6D9F7"))
    d.text((128, 790), "答得准  ·  引有据  ·  可接管  ·  算得清", font=font("medium", 34), fill=rgb(LIME))

    # feature pills
    x = 128
    for text in ("混合检索 RAG", "来源可核对", "TokenDance OAuth", "人工接管通知"):
        x, _ = pill(d, x, 870, text, font("medium", 26), fill=(13, 39, 80, 180), outline="#3268B7", text_fill="#DCEBFF", padx=22, pady=11)
        x += 16

    # bottom line
    d.line((128, 987, 1792, 987), fill=(128, 177, 245, 55), width=1)
    d.text((128, 1012), "知擎智服  KnoPilot", font=font("medium", 25), fill=rgb("#EAF3FF"))
    d.text((430, 1012), "参赛项目 · 以知识为引擎的新一代可信 AI 客服平台", font=font("regular", 23), fill=rgb("#A9BFDF"))
    url = "https://qqbot.sparkmaker.online/"
    tw = d.textlength(url, font=font("medium", 24))
    d.text((1792 - tw, 1012), url, font=font("medium", 24), fill=rgb("#C9FF3D"))
    return img.convert("RGB")


# ---------------------------------------------------------------- 16:9 architecture


def make_architecture() -> Image.Image:
    W, H = 1920, 1080
    img = base_dark(W, H, "#05101F", "#091F40", "#0E3567")
    img = draw_grid(img, 90, 8)
    d = ImageDraw.Draw(img)
    d.text((74, 58), "TECH ARCHITECTURE  /  技术架构", font=font("medium", 25), fill=rgb("#8FEAFF"))
    d.text((74, 103), "从企业知识到可信回答的完整闭环", font=font("bold", 62), fill=rgb(WHITE))
    d.text((74, 188), "四层协同：读懂资料、答得准确、来源可查、人工兜底", font=font("regular", 29), fill=rgb("#B8CDEB"))
    # top right brand
    text = "知擎智服  KnoPilot"
    d.text((W - 74 - d.textlength(text, font=font("medium", 28)), 78), text, font=font("medium", 28), fill=rgb("#DCEBFF"))
    d.line((74, 235, W - 74, 235), fill=(130, 190, 255, 55), width=1)

    cols = [
        {
            "title": "触点与接入层",
            "tag": "QQ 群聊 / 私聊 / 频道 · 多租户",
            "color": "#55E4FF",
            "items": [
                "QQ 官方机器人 WebSocket / Webhook 双通道",
                "多租户隔离 · 凭据代持 · 在线状态",
                "流式回复 / 被动回复 / 消息额度",
                "发送日志 · 会话深链 · 人工在会话页回复",
            ],
        },
        {
            "title": "知识与检索层",
            "tag": "企业知识库 · 可核对来源",
            "color": "#5AA7FF",
            "items": [
                "资料摄取：PDF / DOCX / XLSX / CSV / MD 等",
                "表格结构保留切块 · 自动 FAQ · 文件级启停",
                "向量语义 + 中文关键词 TF-IDF + FAQ 三路召回",
                "RRF 融合 → BGE 精排 → Top3 高置信证据",
            ],
        },
        {
            "title": "可信 AI 层",
            "tag": "TokenDance 统一网关 · 受控生成",
            "color": "#C9FF3D",
            "items": [
                "OAuth + PKCE 每用户授权 · Key AES-GCM 加密",
                "实时 79 个模型 · X-App-URL 归因 · 会话粘滞",
                "全量 / 检索自动路由 · [S1] 来源引用 · 输出风控",
                "查询向量缓存 · 首问答案缓存 · 历史字符预算",
            ],
        },
        {
            "title": "人机协同层",
            "tag": "可接管 · 可通知 · 可运营",
            "color": "#F0C978",
            "items": [
                "转人工关键词 / AI [[NEED_HUMAN]] 判定",
                "飞书机器人 + 邮件双渠道通知（后台异步）",
                "原问题 + AI 草稿 + 会话直达链接 + 5 分钟冷却",
                "人工在会话页手动回复 · 质量报表 / 人工标注",
            ],
        },
    ]
    x0, gap, cw = 74, 23, 418
    top, ch = 268, 590
    for i, col in enumerate(cols):
        x = x0 + i * (cw + gap)
        box = (x, top, x + cw, top + ch)
        shadow_card(img, box, 30, fill="#0C213F", outline="#2B4D78", width=2, shadow_alpha=95, blur=28, offset=(0, 18))
        d = ImageDraw.Draw(img)
        # glass highlight
        hl = Image.new("RGBA", (cw - 4, 8), rgb(col["color"], 210))
        img.paste(hl, (x + 2, top + 2), hl)
        d = ImageDraw.Draw(img)
        d.text((x + 30, top + 34), f"0{i + 1}", font=font("medium", 24), fill=rgb(col["color"]))
        d.text((x + 30, top + 76), col["title"], font=font("bold", 37), fill=rgb(WHITE))
        d.text((x + 30, top + 134), col["tag"], font=font("regular", 23), fill=rgb(col["color"]))
        d.line((x + 30, top + 182, x + cw - 30, top + 182), fill=rgb("#2B4D78"))
        yy = top + 209
        f_item = font("regular", 25)
        for item in col["items"]:
            d.ellipse((x + 32, yy + 12, x + 42, yy + 22), fill=rgb(col["color"]))
            yy, _ = draw_wrapped(d, item, x + 58, yy, f_item, "#E2ECFA", cw - 88, line_height=37)
            yy += 18
        # arrow connector
        if i < 3:
            ax = x + cw + 3
            ay = top + ch // 2
            d.line((ax, ay, ax + gap - 6, ay), fill=rgb("#72B6FF"), width=4)
            d.polygon([(ax + gap - 6, ay - 8), (ax + gap + 2, ay), (ax + gap - 6, ay + 8)], fill=rgb("#72B6FF"))

    # foundation strip
    fy1, fy2 = 888, 1012
    shadow_card(img, (74, fy1, W - 74, fy2), 28, fill="#0D2343", outline="#284B76", width=2, shadow_alpha=85, blur=24, offset=(0, 12))
    d = ImageDraw.Draw(img)
    d.text((104, fy1 + 24), "工程底座", font=font("bold", 25), fill=rgb(LIME))
    chips = [
        "Vue 3 + Vite + Ant Design Vue",
        "FastAPI + SQLAlchemy 异步",
        "PostgreSQL · 多租户",
        "AES-GCM · 风控",
        "887 项测试 · 53 页检查",
    ]
    x = 232
    for text in chips:
        x, _ = pill(d, x, fy1 + 22, text, font("medium", 22), fill=(21, 55, 97, 190), outline="#3767A1", text_fill="#DBEAFF", padx=16, pady=11)
        x += 10
    d.text((104, fy1 + 84), "知识可治理  ·  回答可核对  ·  证据可度量  ·  人工可接管  ·  成本可观测  ·  生产可运维", font=font("regular", 24), fill=rgb("#AFC8E8"))
    d.line((74, 1040, W - 74, 1040), fill=(130, 190, 255, 45), width=1)
    d.text((74, 1049), "知擎智服 KnoPilot  /  以知识为引擎，让每一次服务更专业", font=font("regular", 20), fill=rgb("#8EAAD0"))
    return img.convert("RGB")


# ---------------------------------------------------------------- A4 case card


def make_case_card() -> Image.Image:
    W, H = 2480, 3508
    header_h = 862
    img = base_dark(W, H, "#051122", "#0A244A", "#103B74")
    img = draw_grid(img, 92, 11)
    d = ImageDraw.Draw(img)

    # Header branding
    logo = make_logo(184, tile=True)
    img.alpha_composite(logo, (142, 122))
    d = ImageDraw.Draw(img)
    d.text((374, 118), "知擎智服", font=font("serif", 134), fill=rgb(WHITE))
    d.text((386, 278), "KnoPilot", font=font("serif", 46), fill=rgb(GOLD))
    pill(d, 1830, 136, "参赛案例卡", font("medium", 30), fill=(14, 39, 80, 170), outline="#4B8AD6", text_fill="#C8EDFF", padx=30, pady=15)
    d.text((146, 414), "以知识为擎", font=font("bold", 118), fill=rgb(WHITE))
    d.text((146, 555), "让每一次服务", font=font("bold", 92), fill=rgb("#F1F6FF"))
    d.text((720, 555), "更专业", font=font("bold", 92), fill=rgb("#8FE8FF"))
    d.line((732, 670, 1040, 670), fill=rgb(LIME), width=5)
    d.text((146, 710), "面向企业私域与社群场景的可信 AI 客服平台", font=font("medium", 38), fill=rgb("#C6D9F7"))
    # header right orbit motif
    cx, cy = 2086, 515
    orb = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(orb)
    for r, a in ((145, 95), (225, 60), (312, 40)):
        od.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(110, 205, 255, a), width=2)
    for ang, r, sz, col in ((-70, 225, 10, (201, 255, 61, 235)), (20, 312, 12, (85, 228, 255, 230)), (105, 225, 9, (201, 255, 61, 220)), (163, 312, 8, (85, 228, 255, 210)), (235, 145, 9, (255, 255, 255, 220))):
        x, y = cx + math.cos(math.radians(ang)) * r, cy + math.sin(math.radians(ang)) * r
        od.ellipse((x - sz, y - sz, x + sz, y + sz), fill=col)
    orb = orb.filter(ImageFilter.GaussianBlur(6))
    img = Image.alpha_composite(img, orb)
    d = ImageDraw.Draw(img)
    for r, a in ((145, 110), (225, 68), (312, 45)):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(130, 213, 255, a), width=3)
    d.ellipse((cx - 116, cy - 116, cx + 116, cy + 116), fill=(9, 32, 72, 240), outline=(110, 205, 255, 215), width=4)
    logo2 = make_logo(166, tile=True)
    img.alpha_composite(logo2, (cx - 83, cy - 83))
    d = ImageDraw.Draw(img)
    # Body paper panel with rounded top corners
    paper = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    pd = ImageDraw.Draw(paper)
    pd.rounded_rectangle((0, header_h - 46, W, H + 100), radius=64, fill=rgb(PAPER))
    # only body visible after composite
    img = Image.alpha_composite(img, paper)
    d = ImageDraw.Draw(img)

    mx, right = 146, W - 146
    content_w = right - mx

    def kicker(y: int, left: str, right_text: str = ""):
        d.rounded_rectangle((mx, y + 5, mx + 10, y + 35), radius=3, fill=rgb(BLUE))
        d.text((mx + 30, y), left, font=font("bold", 29), fill=rgb(BLUE))
        if right_text:
            f = font("regular", 25)
            d.text((right - d.textlength(right_text, font=f), y + 3), right_text, font=f, fill=rgb("#7A879B"))

    # 01 pain points
    y = 910
    kicker(y, "01  /  场景痛点", "企业客服的三道坎")
    d.text((mx, y + 48), "答不准、不敢信、接不住，是 AI 客服落地的共同难题", font=font("bold", 47), fill=rgb(INK))
    pains = [
        ("01", "知识散落，答不准", "资料散落在文档、表格与 FAQ 里；通用模型缺少企业私有知识，容易编造；关键词机器人不懂口语化问法。", BLUE),
        ("02", "来源不明，不敢信", "回答没有依据可核对，资料更新/下架不可控，答错难发现；缺乏命中率和人工标注的准确率度量。", "#6C7BFF"),
        ("03", "复杂问题，接不住", "投诉、退款、账号异常、个性化订单靠纯自动回复硬撑，容易激化矛盾；人工又难以及时发现与介入。", "#00A6C9"),
    ]
    pw = (content_w - 2 * 28) // 3
    py = y + 124
    ph = 226
    for i, (num, title, desc, accent) in enumerate(pains):
        x = mx + i * (pw + 28)
        shadow_card(img, (x, py, x + pw, py + ph), 28, fill=WHITE, outline=LINE, width=2, shadow_alpha=30, blur=22, offset=(0, 12))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((x + 26, py + 26, x + 92, py + 70), radius=22, fill=rgb(accent))
        d.text((x + 44, py + 31), num, font=font("bold", 22), fill=rgb(WHITE))
        d.text((x + 108, py + 28), title, font=font("bold", 34), fill=rgb(INK))
        draw_wrapped(d, desc, x + 28, py + 92, font("regular", 25), "#43516A", pw - 56, line_height=37, max_lines=3)

    # 02 solution flow
    y = 1378
    kicker(y, "02  /  解决方案", "知识库 × AI 客服 × 人机协同")
    d.text((mx, y + 48), "从企业资料到可信回答，再交给人：一条闭环跑通 AI 客服", font=font("bold", 46), fill=rgb(INK))
    fy1, fy2 = y + 122, y + 122 + 350
    shadow_card(img, (mx, fy1, right, fy2), 32, fill=WHITE, outline=LINE, width=2, shadow_alpha=30, blur=24, offset=(0, 14))
    d = ImageDraw.Draw(img)
    flow = [
        ("企业资料", "文档 / 表格 / 手册 / FAQ\n多格式上传与导入", "#146BFF"),
        ("知识中枢", "结构保留切块 · 自动 FAQ\n向量 / 关键词索引", "#3F5FE8"),
        ("混合检索", "三路召回 · RRF 融合\nBGE 精排 → Top3", "#2C7BE5"),
        ("可信生成", "TokenDance 接入 · 引用 [S1]\n风控 / 成本 / 质量观测", "#0E9FBF"),
        ("人机协同", "关键词 / AI 判断需人工\n飞书·邮件通知 / 人工回复", "#2A9D6F"),
    ]
    fbox_h = 228
    fbox_y = fy1 + 46
    pad_x = 34
    gap = 38
    bw = (content_w - 2 * pad_x - gap * (len(flow) - 1)) // len(flow)
    for i, (title, desc, accent) in enumerate(flow):
        bx = mx + pad_x + i * (bw + gap)
        d.rounded_rectangle((bx, fbox_y, bx + bw, fbox_y + fbox_h), radius=24, fill=rgb("#F2F6FD"), outline=rgb("#D7E3F4"), width=2)
        # top accent
        d.rounded_rectangle((bx + 22, fbox_y + 22, bx + 82, fbox_y + 34), radius=6, fill=rgb(accent))
        d.text((bx + 22, fbox_y + 46), f"0{i + 1}", font=font("medium", 21), fill=rgb(accent))
        d.text((bx + 22, fbox_y + 78), title, font=font("bold", 34), fill=rgb(INK))
        draw_wrapped(d, desc, bx + 22, fbox_y + 130, font("regular", 23), "#536178", bw - 44, line_height=33, max_lines=3)
        if i < len(flow) - 1:
            ax = bx + bw + 8
            ay = fbox_y + fbox_h // 2
            d.line((ax, ay, ax + gap - 16, ay), fill=rgb("#5A9BFF"), width=4)
            d.polygon([(ax + gap - 16, ay - 8), (ax + gap - 8, ay), (ax + gap - 16, ay + 8)], fill=rgb("#5A9BFF"))
    caption = "自动路由：小资料全量注入 / 大资料混合检索 / 零命中兜底   ·   精排最多 3 条高置信证据，回答可核对到文件与段落"
    fcap = font("regular", 24)
    d.text((mx + (content_w - d.textlength(caption, font=fcap)) / 2, fy2 - 48), caption, font=fcap, fill=rgb("#64758F"))

    # 03 core capabilities 3x2
    y = 1932
    kicker(y, "03  /  核心能力", "不止会答，更可信、可用、可运营")
    d.text((mx, y + 48), "六大能力，把企业知识变成可托付的 AI 客服能力", font=font("bold", 46), fill=rgb(INK))
    caps = [
        ("混合检索 RAG", "向量语义 + 中文关键词 + 自动 FAQ 三路召回；RRF 融合后用 BGE 重排，只把最相关的 3 条高置信证据交给模型。", "#146BFF", "RAG"),
        ("有据可查", "回答保留 [S1] 来源标记，服务端生成真实文件、段落与摘录脚注；引用输出可按机器人开关，未采用的来源不会乱标。", "#2C63E8", "引用"),
        ("知识可治理", "支持 PDF / DOCX / XLSX / CSV 等摄取并保留表格结构；文件级启停、自动 FAQ、索引可视；知识盲区雷达记录未命中与转人工问题。", "#0D8BB3", "知识"),
        ("TokenDance 统一接入", "OAuth + PKCE 每用户授权，Key 加密保存；实时 79 个模型，按自己的 TokenDance 账户计费；应用归因、会话粘滞、余额不足充值并重试。", "#6A55D9", "模型"),
        ("人工无缝接管", "用户要求人工直接跳过模型；AI 判断需人工时拦截草稿，飞书机器人/邮件通知原问题、AI 草稿与会话直达链接，5 分钟冷却。", "#2A9D6F", "人机"),
        ("质量与成本可度量", "试跑可看系统提示词、证据与耗时；质量报表人工标注准确率；上下文 -40.8%、输入 Token -27%、重复 FAQ 缓存 0 Token。", "#B47A16", "运营"),
    ]
    cols, rows = 3, 2
    gapx, gapy = 26, 24
    cw = (content_w - gapx * (cols - 1)) // cols
    ch = 252
    cy0 = y + 122
    for i, (title, desc, accent, tag) in enumerate(caps):
        r, c = divmod(i, cols)
        x = mx + c * (cw + gapx)
        cy = cy0 + r * (ch + gapy)
        shadow_card(img, (x, cy, x + cw, cy + ch), 28, fill=WHITE, outline=LINE, width=2, shadow_alpha=26, blur=20, offset=(0, 10))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((x + 26, cy + 26, x + 108, cy + 70), radius=22, fill=rgb(accent))
        d.text((x + 43, cy + 32), tag, font=font("medium", 21), fill=rgb(WHITE))
        d.text((x + 124, cy + 27), title, font=font("bold", 33), fill=rgb(INK))
        draw_wrapped(d, desc, x + 28, cy + 90, font("regular", 24), "#43516A", cw - 56, line_height=35, max_lines=4)

    # 04 results
    y = 2720
    kicker(y, "04  /  落地成效", "生产同条件 A/B · 真实可核验")
    d.text((mx, y + 48), "更少 Token、更高信噪比；重复问题毫秒级复用", font=font("bold", 46), fill=rgb(INK))
    metrics = [
        ("-40.8%", "上下文长度", "2,582 → 1,529 字 · 证据 5 → 3 条", "#146BFF"),
        ("-27.0%", "输入 Token", "2,526 → 1,845 · 精排取 Top3", "#3F5FE8"),
        ("-21.3%", "折合成本中位", "3,309 → 2,604 · 同条件三次", "#0D8BB3"),
        ("≈58ms", "重复 FAQ 缓存命中", "0 Token / 0 成本 · 同问复用", "#2A8D64"),
    ]
    mw = (content_w - 3 * 24) // 4
    my = y + 122
    mh = 168
    for i, (big, label, sub, accent) in enumerate(metrics):
        x = mx + i * (mw + 24)
        shadow_card(img, (x, my, x + mw, my + mh), 26, fill=WHITE, outline=LINE, width=2, shadow_alpha=24, blur=18, offset=(0, 10))
        d = ImageDraw.Draw(img)
        d.text((x + 24, my + 18), big, font=font("bold", 58), fill=rgb(accent))
        d.text((x + 24, my + 95), label, font=font("bold", 26), fill=rgb(INK))
        d.text((x + 24, my + 131), sub, font=font("regular", 20), fill=rgb("#64758F"))
    # Note about metrics
    note = "注：A/B 为生产同条件实测（同一机器人、同一问题、无历史）；首问耗时主要受上游推理波动影响，本卡强调确定性 Token 与证据优化；≈58ms 为生产容器缓存命中验证。"
    d.text((mx, my + mh + 14), note, font=font("regular", 20), fill=rgb("#77849A"))

    # Footer band
    foot_y = 3192
    foot = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    fd = ImageDraw.Draw(foot)
    fd.rectangle((0, foot_y, W, H), fill=rgb("#081729"))
    # gradient overlay thin line
    fd.rectangle((0, foot_y, W, foot_y + 5), fill=rgb(BLUE))
    img = Image.alpha_composite(img, foot)
    d = ImageDraw.Draw(img)
    flogo = make_logo(112, tile=True)
    img.alpha_composite(flogo, (146, foot_y + 42))
    d = ImageDraw.Draw(img)
    d.text((286, foot_y + 38), "知擎智服  KnoPilot", font=font("serif", 44), fill=rgb(WHITE))
    d.text((288, foot_y + 100), "以知识为擎，让每一次服务更专业。", font=font("medium", 26), fill=rgb(LIME))
    # right links + validation
    rx = 1030
    d.text((rx, foot_y + 44), "在线体验", font=font("medium", 23), fill=rgb("#8FEAFF"))
    d.text((rx, foot_y + 80), "https://qqbot.sparkmaker.online/", font=font("medium", 29), fill=rgb(WHITE))
    d.text((rx, foot_y + 126), "代码仓库  github.com/ddaihao2022/qqypt", font=font("regular", 23), fill=rgb("#C5D8F4"))
    d.text((1740, foot_y + 44), "验证与状态", font=font("medium", 23), fill=rgb("#8FEAFF"))
    d.text((1740, foot_y + 80), "887 项后端测试通过（含真实流式 7 项）", font=font("medium", 23), fill=rgb(WHITE))
    d.text((1740, foot_y + 116), "53 个前端页面渲染检查通过 · 生产已上线", font=font("regular", 22), fill=rgb("#C5D8F4"))
    d.text((1740, foot_y + 154), "Vue 3 · FastAPI · PostgreSQL · TokenDance · 飞书/邮件", font=font("regular", 20), fill=rgb("#9DB6D9"))
    d.line((146, H - 34, W - 146, H - 34), fill=(130, 190, 255, 40), width=1)
    d.text((146, H - 27), "知擎智服  /  企业知识库 × AI 客服 × 人机协同", font=font("regular", 17), fill=rgb("#7F9ABD"))
    return img.convert("RGB")


# ---------------------------------------------------------------- 6-page deck


def deck_header(d, kicker_text: str, title: str, subtitle: str = ""):
    d.text((96, 54), kicker_text, font=font("medium", 25), fill=rgb(BLUE))
    d.text((96, 96), title, font=font("bold", 58), fill=rgb(INK))
    if subtitle:
        d.text((96, 174), subtitle, font=font("regular", 29), fill=rgb(MUTED))


def make_problem_page() -> Image.Image:
    W, H = 1920, 1080
    img = base_light(W, H)
    d = ImageDraw.Draw(img)
    d.text((96, 54), "01  /  WHY NOW", font=font("medium", 25), fill=rgb(BLUE))
    d.text((96, 96), "企业客服的下一站，不是更会聊，而是更可信", font=font("bold", 58), fill=rgb(INK))
    d.text((96, 174), "知识散落、回答无据、复杂问题没人接——AI 客服落地必须跨过三道坎", font=font("regular", 29), fill=rgb(MUTED))
    pains = [
        ("01", "答不准", "通用大模型没有企业私有知识，具体价格、额度、流程容易编造；传统关键词机器人听不懂口语化提问。", BLUE, "知识散落"),
        ("02", "不敢信", "答案不知从哪份资料来；资料更新、下架后无法软撤回；准确率与命中率无法度量，运营不敢放手。", "#6657D9", "来源不可核"),
        ("03", "接不住", "投诉、退款、账号申诉、个性化订单靠纯自动回复硬撑，体验受损；人工又无法及时发现需要介入的会话。", "#0C93AE", "人机断层"),
    ]
    cw, gap = 552, 36
    for i, (num, title, desc, accent, label) in enumerate(pains):
        x = 96 + i * (cw + gap)
        y = 288
        shadow_card(img, (x, y, x + cw, y + 455), 32, fill=WHITE, outline=LINE, width=2, shadow_alpha=34, blur=30, offset=(0, 16))
        d = ImageDraw.Draw(img)
        d.text((x + 38, y + 32), num, font=font("medium", 31), fill=rgb(accent))
        d.text((x + 38, y + 88), title, font=font("bold", 66), fill=rgb(INK))
        d.text((x + 38, y + 174), label, font=font("medium", 27), fill=rgb(accent))
        d.line((x + 38, y + 218, x + cw - 38, y + 218), fill=rgb(LINE), width=2)
        draw_wrapped(d, desc, x + 38, y + 246, font("regular", 31), "#43516A", cw - 76, line_height=49)
    # answer strip
    shadow_card(img, (96, 808, W - 96, 974), 30, fill="#091C38", outline="#214777", width=2, shadow_alpha=55, blur=30, offset=(0, 16))
    d = ImageDraw.Draw(img)
    d.text((136, 838), "知擎智服的答案", font=font("medium", 28), fill=rgb(LIME))
    d.text((136, 884), "让知识成为引擎，让 AI 有据、有界、有人兜底。", font=font("bold", 44), fill=rgb(WHITE))
    d.text((1390, 896), "→ 一套可落地的可信 AI 客服闭环", font=font("regular", 28), fill=rgb("#BED7F5"))
    d.text((96, 1026), "知擎智服  KnoPilot", font=font("medium", 22), fill=rgb("#7B8EA8"))
    d.text((W - 96 - d.textlength("面向企业私域与社群场景的 AI 客服平台", font=font("regular", 22)), 1026), "面向企业私域与社群场景的 AI 客服平台", font=font("regular", 22), fill=rgb("#7B8EA8"))
    return img.convert("RGB")


def make_product_page() -> Image.Image:
    W, H = 1920, 1080
    img = base_light(W, H)
    d = ImageDraw.Draw(img)
    d.text((96, 54), "02  /  PRODUCT OVERVIEW", font=font("medium", 25), fill=rgb(BLUE))
    d.text((96, 96), "一套可信 AI 客服的产品全景", font=font("bold", 58), fill=rgb(INK))
    d.text((96, 174), "知识库做深、回答做可信、人机协同做顺，三件事都产品化", font=font("regular", 29), fill=rgb(MUTED))
    caps = [
        ("混合检索 RAG", "向量 + 中文关键词 + 自动 FAQ 三路召回；RRF 融合后 BGE 精排，只留 3 条高置信证据；精排失败自动降级不中断。", "#146BFF", "RAG"),
        ("有据可查", "回答带 [S1] 来源标记，服务端生成真实文件、段落与摘录脚注；引用输出可开关；质量报表支持人工标注与来源核对。", "#3159D6", "可信"),
        ("知识可治理", "多格式摄取并保留表格结构；文件级启停/软撤回；自动 FAQ 与索引状态；知识盲区雷达聚合未命中/转人工问题，支持标记补齐/忽略。", "#0C8FB5", "知识"),
        ("TokenDance 统一接入", "OAuth + PKCE 每用户授权自己的 TokenDance 账号，Key AES-GCM 加密保存；79 个实时模型；应用归因、余额不足唤起充值并自动重试。", "#6751CF", "模型"),
        ("人工无缝接管", "关键词直转人工；AI 判断需人工时拦截草稿；飞书机器人/邮件通知原问题、AI 草稿与会话深链；人工在会话页回复。", "#239568", "人工"),
        ("多租户运营底座", "QQ 群聊/私聊/频道、WebSocket/Webhook 双通道；会话实时查看、发送日志、敏感词风控、额度与加密凭据。", "#A36C10", "底座"),
    ]
    cw, ch, gx, gy = 554, 318, 36, 28
    for i, (title, desc, accent, tag) in enumerate(caps):
        r, c = divmod(i, 3)
        x = 96 + c * (cw + gx)
        y = 250 + r * (ch + gy)
        shadow_card(img, (x, y, x + cw, y + ch), 30, fill=WHITE, outline=LINE, width=2, shadow_alpha=30, blur=26, offset=(0, 14))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((x + 30, y + 28, x + 118, y + 74), radius=23, fill=rgb(accent))
        d.text((x + 49, y + 34), tag, font=font("medium", 22), fill=rgb(WHITE))
        d.text((x + 134, y + 29), title, font=font("bold", 34), fill=rgb(INK))
        draw_wrapped(d, desc, x + 32, y + 104, font("regular", 26), "#43516A", cw - 64, line_height=40, max_lines=5)
    d.text((96, 1024), "知擎智服  KnoPilot   ·   知识库 × AI 客服 × 人机协同", font=font("medium", 22), fill=rgb("#7B8EA8"))
    return img.convert("RGB")


def make_trust_page() -> Image.Image:
    W, H = 1920, 1080
    img = base_light(W, H)
    d = ImageDraw.Draw(img)
    d.text((96, 50), "04  /  TRUST & COLLABORATION", font=font("medium", 25), fill=rgb(BLUE))
    d.text((96, 92), "AI 有边界，服务有温度：可信接入 + 人工接管", font=font("bold", 56), fill=rgb(INK))
    d.text((96, 168), "模型按用户自己的账户计费与归因；遇到需要人工的会话，不硬答、有人接。", font=font("regular", 28), fill=rgb(MUTED))

    # left card: TokenDance
    lbox = (96, 250, 926, 916)
    shadow_card(img, lbox, 32, fill=WHITE, outline=LINE, width=2, shadow_alpha=30, blur=26, offset=(0, 14))
    d = ImageDraw.Draw(img)
    d.text((134, 280), "TokenDance 统一模型接入", font=font("bold", 40), fill=rgb(INK))
    d.text((134, 338), "把模型选择权与用量成本交还给机器人主人", font=font("regular", 25), fill=rgb(MUTED))
    steps1 = [
        ("01", "官方 OAuth + PKCE", "用户确认授权，一次性 state 10 分钟有效"),
        ("02", "Key 服务端加密保存", "AES-GCM；前端只显示脱敏 hint；回调不泄露 Key"),
        ("03", "统一网关调用", "实时 79 个对话模型；请求带 X-App-URL 归因与会话标识"),
        ("04", "恢复动作闭环", "余额不足→创建充值订单、到账自动重试；失效→重新授权；周期额度→等待/重授"),
    ]
    y = 404
    for num, title, desc in steps1:
        d.ellipse((134, y + 2, 180, y + 48), outline=rgb(BLUE), width=3, fill=rgb("#EEF5FF"))
        center_text(d, (134, y + 2, 180, y + 48), num, font("bold", 20), BLUE)
        d.text((204, y), title, font=font("bold", 30), fill=rgb(INK))
        draw_wrapped(d, desc, 204, y + 42, font("regular", 25), "#536178", 680, line_height=37, max_lines=2)
        y += 118

    # right card: human handoff
    rbox = (994, 250, W - 96, 916)
    shadow_card(img, rbox, 32, fill="#091C38", outline="#244B7E", width=2, shadow_alpha=65, blur=30, offset=(0, 16))
    d = ImageDraw.Draw(img)
    d.text((1032, 280), "人工接管闭环", font=font("bold", 40), fill=rgb(WHITE))
    d.text((1032, 338), "不让模型硬答，也不让客户干等", font=font("regular", 25), fill=rgb("#B8CDEB"))
    steps2 = [
        ("触发", "用户明确要人工/命中关键词 → 跳过模型；或 AI 判断需人工 → 拦截草稿"),
        ("通知", "后台发送飞书机器人 / 邮件：原问题 + AI 草稿 + 原因 + 会话直达链接"),
        ("回复", "人工点击链接自动打开目标会话，在 QBot 会话页以机器人身份回复"),
        ("克制", "同一会话 5 分钟冷却防打扰；试跑只预览判断，不发真实通知"),
    ]
    y = 396
    for i, (title, desc) in enumerate(steps2):
        d.rounded_rectangle((1032, y + 2, 1108, y + 42), radius=20, fill=rgb(LIME if i == 0 else ("#55E4FF" if i == 1 else ("#8FEAFF" if i == 2 else "#D8B56E"))))
        center_text(d, (1032, y + 2, 1108, y + 42), title, font("bold", 21), INK)
        draw_wrapped(d, desc, 1128, y + 2, font("regular", 26), "#E4EEFC", 640, line_height=41, max_lines=3)
        y += 120
    # arrow-ish small bottom note
    d.text((1032, 866), "用户只收到接管话术；AI 草稿只进人工通知。", font=font("medium", 24), fill=rgb("#C9FF3D"))

    # bottom security strip
    shadow_card(img, (96, 946, W - 96, 1034), 24, fill="#EAF2FF", outline="#CFDDF3", width=2, shadow_alpha=0, blur=1, offset=(0, 0))
    d = ImageDraw.Draw(img)
    labels = ["多租户隔离", "AES-GCM 凭据加密", "Ed25519 验签 / OAuth PKCE", "敏感词与输出风控", "后台异步通知", "887 项后端测试通过"]
    x = 128
    for te in labels:
        d.ellipse((x, 984, x + 12, 996), fill=rgb(BLUE))
        d.text((x + 24, 974), te, font=font("medium", 26), fill=rgb("#27446B"))
        x += int(d.textlength(te, font=font("medium", 26))) + 60
    d.text((96, 1048), "知擎智服  KnoPilot   ·   可信 AI × 人机协同", font=font("medium", 21), fill=rgb("#7B8EA8"))
    return img.convert("RGB")


def make_results_page() -> Image.Image:
    W, H = 1920, 1080
    img = base_dark(W, H, "#051122", "#0A244A", "#0E3B74")
    img = draw_grid(img, 90, 9)
    d = ImageDraw.Draw(img)
    d.text((96, 58), "05  /  TRACTION & EVIDENCE", font=font("medium", 25), fill=rgb("#8FEAFF"))
    d.text((96, 102), "已经在生产环境产生真实价值", font=font("bold", 64), fill=rgb(WHITE))
    d.text((96, 194), "真实上线 · 真实 A/B · 真实测试；不是 PPT 里的“即将上线”", font=font("regular", 30), fill=rgb("#BED3F0"))
    # logo top right
    logo = make_logo(78, tile=True)
    img.alpha_composite(logo, (W - 96 - 360, 62))
    d = ImageDraw.Draw(img)
    d.text((W - 96 - 264, 68), "知擎智服", font=font("serif", 44), fill=rgb(WHITE))
    d.text((W - 96 - 260, 120), "KnoPilot", font=font("serif", 22), fill=rgb(GOLD))

    metrics = [
        ("-40.8%", "上下文长度", "2,582 → 1,529 字；证据 5 → 3 条", "#55E4FF"),
        ("-27.0%", "输入 Token", "2,526 → 1,845；精排取 Top3", "#7CC7FF"),
        ("-21.3%", "折合成本中位", "3,309 → 2,604；同条件三次", "#C9FF3D"),
        ("≈58ms", "重复 FAQ 缓存命中", "0 Token / 0 成本；同问答案复用", "#F0C978"),
    ]
    cw, ch, gap = 414, 278, 24
    for i, (big, label, sub, accent) in enumerate(metrics):
        x = 96 + i * (cw + gap)
        y = 282
        shadow_card(img, (x, y, x + cw, y + ch), 28, fill="#0C213F", outline="#2B4D78", width=2, shadow_alpha=95, blur=28, offset=(0, 16))
        d = ImageDraw.Draw(img)
        d.text((x + 30, y + 26), f"0{i + 1}", font=font("medium", 22), fill=rgb(accent))
        d.text((x + 30, y + 62), big, font=font("bold", 84), fill=rgb(accent))
        d.text((x + 30, y + 178), label, font=font("bold", 31), fill=rgb(WHITE))
        d.text((x + 30, y + 226), sub, font=font("regular", 23), fill=rgb("#AFC8E8"))

    # bottom left validation card
    shadow_card(img, (96, 610, 1160, 930), 30, fill="#0C213F", outline="#2B4D78", width=2, shadow_alpha=95, blur=28, offset=(0, 16))
    d = ImageDraw.Draw(img)
    d.text((132, 642), "工程验证", font=font("bold", 32), fill=rgb(LIME))
    checks = [
        "887 项后端测试通过（含真实流式 7 项）",
        "24 项盲区 + 47 项接管 + 24 项充值专项验证",
        "前端构建通过，53 个页面渲染冒烟全部通过",
        "生产健康运行；TokenDance / 人工接管 / 知识盲区已上线",
    ]
    yy = 704
    for text in checks:
        d.ellipse((134, yy + 12, 148, yy + 26), fill=rgb(LIME))
        yy, _ = draw_wrapped(d, text, 170, yy, font("regular", 29), "#E2ECFA", 940, line_height=44)
        yy += 16

    # bottom right links card
    shadow_card(img, (1194, 610, W - 96, 930), 30, fill="#122B50", outline="#3D6AA5", width=2, shadow_alpha=85, blur=28, offset=(0, 16))
    d = ImageDraw.Draw(img)
    d.text((1230, 642), "知擎智服  KnoPilot", font=font("serif", 38), fill=rgb(WHITE))
    d.text((1230, 700), "以知识为擎，让每一次服务更专业。", font=font("medium", 28), fill=rgb(LIME))
    d.text((1230, 768), "在线体验", font=font("medium", 22), fill=rgb("#8FEAFF"))
    d.text((1230, 801), "qqbot.sparkmaker.online", font=font("bold", 33), fill=rgb(WHITE))
    d.text((1230, 856), "Vue 3 · FastAPI · PostgreSQL · TokenDance · 飞书/邮件", font=font("regular", 20), fill=rgb("#C6D8F2"))
    d.line((96, 984, W - 96, 984), fill=(130, 190, 255, 55), width=1)
    d.text((96, 1002), "知擎智服  /  企业知识库 × AI 客服 × 人机协同  /  参赛项目", font=font("regular", 22), fill=rgb("#9DB6D9"))
    return img.convert("RGB")


def save_pdf(images: list[Image.Image], path: Path, resolution: float, quality: int = 92):
    rgb_images = [im.convert("RGB") for im in images]
    rgb_images[0].save(
        path,
        "PDF",
        resolution=float(resolution),
        save_all=True,
        append_images=rgb_images[1:],
        quality=int(quality),
        subsampling=0,
    )


def main():
    # static logo assets
    logo = make_logo(1024, tile=True)
    logo.save(IMAGES / "知擎智服-品牌标志.png", optimize=True)
    (ROOT / "知擎智服-品牌标志.svg").write_text(BRAND_SVG, encoding="utf-8")

    cover = make_cover()
    cover.save(IMAGES / "知擎智服-封面-16x9.png", optimize=True)

    arch = make_architecture()
    arch.save(IMAGES / "知擎智服-技术架构-16x9.png", optimize=True)

    case = make_case_card()
    case.save(IMAGES / "知擎智服-一页案例卡.png", optimize=True)
    save_pdf([case], ROOT / "知擎智服-一页案例卡.pdf", resolution=300.0, quality=94)

    problem = make_problem_page()
    product = make_product_page()
    trust = make_trust_page()
    results = make_results_page()
    # keep page previews for easy review / reuse (not required for submission)
    pages_dir = IMAGES / "项目介绍-页面预览"
    pages_dir.mkdir(exist_ok=True)
    for i, page in enumerate([cover, problem, product, arch, trust, results], start=1):
        page.save(pages_dir / f"{i:02d}.jpg", quality=90)

    save_pdf([cover, problem, product, arch, trust, results], ROOT / "知擎智服-项目介绍.pdf", resolution=144.0, quality=90)

    for p in [
        IMAGES / "知擎智服-品牌标志.png",
        IMAGES / "知擎智服-封面-16x9.png",
        IMAGES / "知擎智服-技术架构-16x9.png",
        IMAGES / "知擎智服-一页案例卡.png",
        ROOT / "知擎智服-一页案例卡.pdf",
        ROOT / "知擎智服-项目介绍.pdf",
    ]:
        print(f"{p.relative_to(ROOT)}  {p.stat().st_size / 1024 / 1024:.2f} MiB")


if __name__ == "__main__":
    main()
