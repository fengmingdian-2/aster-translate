"""Conservative in-place typesetting on a disposable copy of a PDF."""

from collections import Counter, defaultdict
from itertools import groupby
from math import isfinite
import os
from pathlib import Path
import re
from typing import NamedTuple
import unicodedata

import pymupdf as pdf
from PIL import Image, ImageChops, ImageOps, ImageStat


def _fonts(config):
    windows = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
    noto = Path('/usr/share/fonts/opentype/noto')
    candidates = [(windows / 'msyh.ttc', windows / 'msyhbd.ttc'),
                  (windows / 'simsun.ttc', None),
                  (noto / 'NotoSansCJK-Regular.ttc', noto / 'NotoSansCJK-Bold.ttc'),
                  (Path('/System/Library/Fonts/PingFang.ttc'), None)]
    regular, bold = (config.get('font'), None)
    if not regular:
        regular, bold = next(((a, b) for a, b in candidates if a.is_file()), (None, None))
    bold = config.get('bold_font') or (bold if bold and bold.is_file() else None)
    normal = pdf.Font(fontfile=str(regular)) if regular else pdf.Font('china-s')
    return normal, pdf.Font(fontfile=str(bold)) if bold else normal


class _Glyph(NamedTuple):
    char: str
    bold: bool
    sup: bool
    width: float


def _paragraphs(block, fonts):
    rows = [[]]
    emphasis = False
    text = block['zh'].replace('\r\n', '\n').replace('\r', '\n').strip()
    for part in re.split(r'(\*\*|\^[^\^|\n]+\^|[|\n])', text):
        if part == '**':
            emphasis = not emphasis
            continue
        if part in ('|', '\n'):
            rows.append([])
            continue
        sup = len(part) > 2 and part.startswith('^') and part.endswith('^')
        bold = bool(block.get('bold') or emphasis)
        font = fonts[bold]
        for c in (part[1:-1] if sup else part):
            c = ' ' if c.isspace() else c
            if not font.has_glyph(ord(c)):
                raise ValueError(f'字体缺少字符 {c!r} (U+{ord(c):04X})')
            rows[-1].append(_Glyph(c, bold, sup, font.glyph_advance(ord(c)) * (.66 if sup else 1)))
    if emphasis or not any(g.char != ' ' for row in rows for g in row):
        raise ValueError('译文为空或粗体标记未闭合')
    return rows


def _wrap(paragraphs, limit):
    """Wrap in em units; prefer whole Latin words, citations and closing punctuation."""
    lines = []
    for row in paragraphs:
        if not row:
            lines.append([])
        start = 0
        while start < len(row):
            if row[start].char == ' ':
                start += 1
                continue
            end, width = start, 0
            while end < len(row) and width + row[end].width <= limit:
                width += row[end].width
                end += 1
            if end == start:
                return None
            if end < len(row):
                split = end
                while split > start:
                    a, b = row[split-1].char, row[split].char
                    if not (a in '（【《“([' or b in '，。；：、？！）】”％%》,;.:)]' or row[split].sup
                            or (a.isascii() and b.isascii() and a.isalnum() and b.isalnum())):
                        break
                    split -= 1
                if split > start:
                    end = split
            lines.append(row[start:end])
            start = end
    return lines


def _layout(block, fonts, box, minimum):
    rotation = block.get('rotate', 0)
    if rotation not in (0, 90, 180, 270):
        raise ValueError('仅支持直角旋转')
    width, height = (box.height, box.width) if rotation % 180 else (box.width, box.height)
    paragraphs = _paragraphs(block, fonts)

    def fit(size):
        lines = _wrap(paragraphs, width / size - .06)
        if not lines or (1.10 + 1.13 * (len(lines)-1)) * size > height + .01:
            return None
        return lines

    upper = max(float(block.get('size') or 10), minimum)
    if not isfinite(upper):
        raise ValueError('原文字号无效')
    if not block.get('ocr') and block.get('role')=='body' and height>4*upper:
        upper *= 1.08
    size, lines = upper, fit(upper)
    if not lines:
        size, lines = minimum, fit(minimum)
        if not lines:
            raise ValueError(f'缩至 {minimum:g} pt 仍排不下，请精简译文')
        while upper - size > .04:
            mid = (size + upper) / 2
            trial = fit(mid)
            if trial:
                size, lines = mid, trial
            else:
                upper = mid

    count = len(lines) - 1
    lead = min(size * 1.55, (height - size * 1.10) / max(1, count))
    center = block.get('role') == 'label'
    extra = max(0, height - 1.10 * size - count * lead)
    y = .91 * size + (extra / 2 if center or not count else min(extra / 2, .12 * size))
    runs = []
    for line in lines:
        x = (width - sum(g.width for g in line)*size)/2 if center else .03 * size
        for (bold, sup), group in groupby(line, lambda g: (g.bold, g.sup)):
            glyphs = list(group)
            v = y - (.38 * size if sup else 0)
            origin = {0: (box.x0+x, box.y0+v), 90: (box.x0+v, box.y1-x),
                      180: (box.x1-x, box.y1-v), 270: (box.x1-v, box.y0+x)}[rotation]
            runs.append((origin, ''.join(g.char for g in glyphs), bold, size * (.66 if sup else 1)))
            x += sum(g.width for g in glyphs) * size
        y += lead
    return runs


def _background(page, box):
    """Only cover OCR areas on a dominant flat colour with a clean perimeter."""
    scale = min(3, 1200 / max(box.width, box.height))
    pix = page.get_pixmap(clip=box, matrix=pdf.Matrix(scale, scale), annots=False, colorspace=pdf.csRGB)
    if min(pix.width, pix.height) < 5:
        raise ValueError('识别区过小，无法确定底色')
    im = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
    bg = tuple(ImageStat.Stat(im).median)
    diff = ImageChops.difference(im, Image.new('RGB', im.size, bg))
    r, g, b = diff.split()
    mask = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v > 22 else 0)
    counts = mask.histogram()
    if not counts[255]:
        raise ValueError('识别区未检出可见笔画，请核对位置')
    if counts[0] < .63 * im.width * im.height:
        raise ValueError('识别区底色复杂，保留原图')
    inner = ImageOps.crop(mask, 1)
    if counts[255] != inner.histogram()[255]:
        raise ValueError('识别区边缘有笔画或图线，请调整边界')
    for size in ((1, im.height), (im.width, 1)):
        if mask.resize(size, Image.Resampling.BOX).getextrema()[1] > 205:
            raise ValueError('识别区可能含图线，请缩紧边界')
    return tuple(v / 255 for v in bg)


def _characters(page):
    raw = page.get_text('rawdict', flags=pdf.TEXTFLAGS_TEXT & ~pdf.TEXT_USE_CID_FOR_UNKNOWN_UNICODE)
    for block in raw['blocks']:
        for line in block.get('lines', []):
            for span in line['spans']:
                chars = []
                for char in span['chars']:
                    if not char['c'].isspace():
                        r = pdf.Rect(char['bbox'])
                        chars.append((char['c'], (r.tl + r.br) / 2))
                if chars:
                    yield chars, span.get('alpha') == 0 or not span.get('char_flags', 16) & 24


def _inventory(text):
    # Extraction can join lines, expand ligatures and remove soft hyphens.
    return Counter(c for c in unicodedata.normalize('NFKC', text) if not c.isspace() and c not in '\xad\u200b')


def _source(block, box, spans):
    # A synthetic <Figure> is not the text shown by the vector artwork.
    # Never redact part of its ActualText or associated paths; only paint
    # the small, perimeter-checked mask. Native neighbours were checked by job.py.
    if block.get('ocr') and block.get('placeholder_only'):
        return [],Counter()
    # Keep a narrow central strip per span, not the whole block (which
    # includes inter-line white space and may overlap neighbouring ascenders).
    strips, selected, reliable = [], [], []
    for span, hidden in spans:
        hits = [(c, p) for c, p in span if box.x0 <= p.x < box.x1 and box.y0 <= p.y < box.y1]
        if hits:
            selected.extend(c for c, p in hits)
            if not hidden:
                reliable.extend(c for c, p in hits if c != '\ufffd' and unicodedata.category(c) not in ('Co', 'Cs', 'Cc'))
            rect = pdf.Rect(hits[0][1], hits[-1][1]).normalize()
            strips.append(rect + (-.15, -.15, .15, .15))
    actual = _inventory(''.join(selected))
    if actual or not block.get('ocr'):
        text = block['text']
        plain = re.sub(r'\*\*|\^|\|', '', text)
        expected = _inventory(plain)
        # OCR deliberately replaces hidden text and broken ToUnicode maps.
        # Still reject visible, decodable characters absent from the OCR.
        unknown = block.get('ocr') and len(reliable) < len(selected) and not (_inventory(''.join(reliable)) - expected)
        if not actual or (actual not in (_inventory(text), expected) and not unknown):
            raise ValueError('原文与框内字符不符，可能含相邻文字或漏选')
    return strips, actual


def _redact(doc, page, strips, remaining):
    # MuPDF removes intersecting links and applies *all* pending redactions.
    # Detach the original annotation array, preserving raw actions and targets.
    xref = page.xref
    if next(page.annots(types=(pdf.PDF_ANNOT_REDACT,)), None) is not None:
        raise ValueError('原页含未应用的红删标注')
    annots = doc.xref_get_key(xref, 'Annots')[1]
    doc.xref_set_key(xref, 'Annots', '[]')
    for strip in strips:
        page.add_redact_annot(strip, fill=False, cross_out=False)
    page.apply_redactions(images=0, graphics=0, text=0)
    doc.xref_set_key(xref, 'Annots', annots)
    actual = _inventory(''.join(c for span, _ in _characters(page) for c, p in span))
    if actual != remaining:
        raise ValueError('红删校验不符，可能影响非目标文字或残留原文')
    return page


def _paint(page, plans, fonts):
    names = {}
    taken = {row[4] for row in page.get_fonts()}
    shape = page.new_shape()
    for block, box, runs, background in plans:
        color = pdf.sRGB_to_pdf(block.get('color', 0))
        if background is not None:
            shape.draw_rect(box)
            shape.finish(color=None, fill=background, width=0)
            if abs(sum(color) - sum(background)) < .9:
                color = (1, 1, 1) if sum(background) < 1.5 else (0, 0, 0)
        for pos, text, bold, size in runs:
            font = fonts[bold]
            if font not in names:
                name = 'PLZ' + str(len(names))
                while name in taken:
                    name += 'Z'
                page.insert_font(fontname=name, fontbuffer=font.buffer)
                names[font] = name
            stroke = bold and not font.is_bold
            if not shape.insert_text(pos, text, fontname=names[font], fontsize=size,
                                     color=color, fill=color, rotate=block.get('rotate', 0),
                                     render_mode=2 if stroke else 0, border_width=.028):
                raise ValueError('字体写入失败')
    shape.commit()


def render(doc, blocks, output: Path, config: dict) -> dict:
    """Render only confirmed translations, retaining rejected source text."""
    rendered, skipped, warnings = [], {}, []
    pages = defaultdict(list)
    protected = defaultdict(list)
    for b in blocks:
        if b.get('action') != 'translate' or not (b.get('zh') or '').strip():
            if b.get('action') == 'translate':
                skipped[b['id']] = '没有译文'
            if b.get('bbox'):
                protected[b['page']].append(pdf.Rect(b['bbox']))
            continue
        if not 1 <= b['page'] <= len(doc):
            skipped[b['id']] = '页码超出文档范围'
        else:
            pages[b['page']].append(b)

    minimum = float(config.get('min_font', 5.5))
    if not isfinite(minimum) or minimum <= 0:
        raise ValueError('最小字号无效')
    fonts = _fonts(config) if pages else None
    for number, entries in sorted(pages.items()):
        page = doc[number - 1]
        xref, rotation = page.xref, page.rotation
        original = doc.xref_object(xref, compressed=True)
        plans, strips = [], []
        try:
            if rotation:
                page.set_rotation(0)
            spans = list(_characters(page))
            remaining = _inventory(''.join(c for span, _ in spans for c, p in span))
            for block in entries:
                try:
                    box = pdf.Rect(block['bbox'])
                    if box.is_empty or box.is_infinite or box not in page.rect:
                        raise ValueError('文字框无效或超出页面')
                    if any((box & r).get_area() > .5 * min(box.get_area(), r.get_area())
                           for r in protected[number]):
                        raise ValueError('与保留块重叠，请核对范围')
                    try:
                        runs = _layout(block, fonts, box, minimum)
                    except ValueError:
                        if block.get('ocr') or block.get('rotate') or block.get('role') not in ('table','body','heading') or box.width>90 or box.height>17:
                            raise
                        # Short table labels may have only their exact ink width.
                        # Borrow up to 12pt of visually empty space on the right.
                        edge=min(page.rect.width,box.x1+12)
                        for neighbor in blocks:
                            if neighbor['page']!=number or neighbor['id']==block['id']:continue
                            r=pdf.Rect(neighbor['bbox'])
                            if r.x0>=box.x1 and min(box.y1,r.y1)-max(box.y0,r.y0)>1:
                                edge=min(edge,r.x0-1)
                        if edge<box.x1+2:raise
                        strip=pdf.Rect(box.x1+.5,box.y0+.6,edge,box.y1-.6)
                        pix=page.get_pixmap(clip=strip,matrix=pdf.Matrix(2,2),annots=False,colorspace=pdf.csRGB)
                        if not pix.width or not pix.height:raise
                        if any(hi-lo>16 for lo,hi in Image.frombytes('RGB',(pix.width,pix.height),pix.samples).getextrema()):raise
                        runs=_layout(block,fonts,pdf.Rect(box.x0,box.y0,edge,box.y1),minimum)
                    cuts, selected = _source(block, box, spans)
                    bg = _background(page, box) if block.get('ocr') else None
                    plans.append((block, box, runs, bg))
                    strips.extend(cuts)
                    remaining.subtract(selected)
                except ValueError as exc:
                    skipped[block['id']] = str(exc)
            if strips:
                page = _redact(doc, page, strips, remaining)
            if plans:
                _paint(page, plans, fonts)
            if rotation:
                page.set_rotation(rotation)
            rendered.extend(b['id'] for b, *_ in plans)
        except Exception as exc:
            # Redaction replaces the page's content and resource references.
            # Reattach the original dictionary if any page-level check fails.
            doc.update_object(xref, original)
            for b in entries:
                skipped.setdefault(b['id'], f'本页已回退：{exc}')
            warnings.append(f'第 {number} 页未写入：{exc}')

    if rendered:
        try:
            doc.subset_fonts()
        except Exception as exc:
            warnings.append(f'字体无法子集化，请核对文件大小和字形：{exc}')
    doc.save(output, garbage=3, deflate=True)
    with pdf.open(output) as check:
        if len(check) != len(doc):
            raise ValueError('输出页数不符')
        for n in pages:
            page = check[n-1]
            scale = min(.25, 1200 / max(page.rect.width, page.rect.height))
            page.get_pixmap(matrix=pdf.Matrix(scale, scale), annots=False)
    return {'rendered': rendered, 'skipped': skipped, 'warnings': warnings}
