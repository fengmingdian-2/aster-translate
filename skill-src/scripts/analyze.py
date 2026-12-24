"""PDF layout extraction and local OCR candidates. Coordinates are unrotated points."""

import math
import re
import unicodedata
from collections import Counter
from pathlib import Path

import pymupdf as fitz


_REF = re.compile(r"(?:\d+(?:\.\d+)*\.?\s*)?(?:references|bibliography|literature cited|参考文献)[:：]?", re.I)
_CAPTION = re.compile(r"(?:fig(?:ure)?\.?|table|scheme|plate|图|表)\s*[A-Z]?\d+[a-z]?\b(?!\))", re.I)
_HEADING = re.compile(r"(?:\d+(?:\.\d+)*\.?\s+)?(?:abstract|summary|introduction|background|methods|materials and methods|results|discussion|conclusions?|acknowledg[e]?ments?|appendix|摘要|引言)[:：]?", re.I)
_CITE = re.compile(r"\[?\d+(?:\s*[,;–—−-]\s*\d+)*\]?")
_NO_TEXT = re.compile(r"(?:\(cid:\s*\d+\)|\ufffd|\ufffe|\uffff|(?:Ã.|â€.|Â.){2,}|(?:\?{4,}|□{2,}))", re.I)
_FLAGS = fitz.TEXTFLAGS_DICT & ~(fitz.TEXT_PRESERVE_IMAGES | fitz.TEXT_USE_CID_FOR_UNKNOWN_UNICODE |
                               fitz.TEXT_PRESERVE_LIGATURES)


def _box(rect):
    return [round(c, 3) for c in rect]


def _union(rects):
    result = fitz.Rect()
    for rect in rects:
        result |= rect
    return result


def _cover(r, area):
    return (r & area).get_area() / max(.001, r.get_area())


def _bad(text):
    return bool(_NO_TEXT.search(text)) or any(
        unicodedata.category(c) in {'Co', 'Cs', 'Cc'} and not c.isspace() for c in text)


def _bold(span):
    return bool(span['flags'] & 16 or re.search('bold|black|heavy', span['font'], re.I))


def _span_text(spans, bold):
    parts = []
    for s in spans:
        value = re.sub(r'\s+', ' ', s['text'])
        if not value:
            continue
        marker = ''
        if s['flags'] & 1 and _CITE.fullmatch(value.strip()):
            marker = '^'
        elif not bold and _bold(s) and value.strip() and value.strip() not in ('·','.'):
            marker = '**'
        if parts and parts[-1][0] == marker:
            parts[-1][1] += value
        else:
            parts.append([marker, value])
    return ''.join(re.sub(r'^(\s*)(.*?)(\s*)$', lambda m: m[1] + k + m[2] + k + m[3], v)
                   for k, v in parts).strip()


def _join(lines, bold):
    text = ''
    for line in lines:
        value = _span_text(line['spans'], bold)
        if text and value:
            if line['hard_break']:
                text += '|'
            elif not (value[0] in ',.;:)]，。：；' or text[-1] in '([@-‐\u00ad' or
                      ('\u3400' <= value[0] <= '\u9fff' and '\u3400' <= text[-1] <= '\u9fff')):
                text += ' '
        text += value
    return text.replace('\u00ad', '')


def _lines(page, bounds):
    """Keep PDF block order. Split gaps between cells even inside one text line."""
    rows = []
    for block in page.get_text('dict', flags=_FLAGS)['blocks']:
        for line in block.get('lines', ()):
            dx, dy = line['dir']
            angle = round(math.atan2(-dy, dx) * 2 / math.pi) * 90 % 360
            runs = []
            for s in line['spans']:
                if not runs or (angle == 0 and s['bbox'][0] - runs[-1][-1]['bbox'][2] > 1.5 * s['size']):
                    runs.append([])
                runs[-1].append(s)
            for spans in runs:
                raw = ''.join(s['text'] for s in spans)
                r = _union(s['bbox'] for s in spans) & bounds
                if not raw.strip() or r.width < .01 or r.height < .01:
                    continue
                main = max(spans, key=lambda s: len(s['text'].strip()))
                rows.append(dict(r=r, spans=spans, raw=raw.strip(), size=max(1., main['size']),
                                 rotate=angle, src=block['number'], table=False,
                                 hidden=all(s.get('alpha', 255) == 0 or not s.get('char_flags', 16) & 24
                                            for s in spans if s['text'].strip()),
                                 bold=all(_bold(s) for s in spans if s['text'].strip()),
                                 hard_break=False))
    # A PDF ActualText placeholder can be fragmented across lines or even blocks.
    for i, row in enumerate(rows):
        if not row['raw'].startswith('<'):
            continue
        token = ''
        for j in range(i, min(len(rows), i + 8)):
            token += rows[j]['raw'].lower().replace(' ', '')
            if not '<figure>'.startswith(token):
                break
            if token == '<figure>':
                for part in rows[i:j + 1]:
                    part['placeholder'] = True
                break
    return rows


def _cells(rows):
    """Look for aligned short fragments on successive baselines, not columns of prose."""
    bands = []
    for row in sorted((a for a in rows if not a['rotate']), key=lambda a: (round(a['size'], 1), a['r'].y1)):
        if (not bands or round(row['size'], 1) != round(bands[-1][0]['size'], 1)
                or row['r'].y1 - bands[-1][0]['r'].y1 > row['size'] * .35):
            bands.append([])
        bands[-1].append(row)
    candidates = []
    for band in bands:
        fragments = [a for a in band if (len(a['raw']) <= 45 or a['bold'])
                     and not a['raw'].endswith('.') and not _CAPTION.match(a['raw'])]
        fragments.sort(key=lambda a: a['r'].x0)
        if len(fragments) < 2:
            continue
        if not any(b['r'].x0 - a['r'].x1 > (0.6 if a['bold'] else 1.25) * a['size']
                   for a, b in zip(fragments, fragments[1:])):
            continue
        candidates.append(fragments)
    for i, group in enumerate(candidates):
        size = group[0]['size']
        y = group[0]['r'].y1
        nearby = [g for g in candidates[max(0, i-2):i+3] if g is not group
                  and abs(g[0]['size']-size) < .1 and abs(g[0]['r'].y1-y) < 4*size]
        aligned = any(sum(any(abs(a['r'].x0-b['r'].x0) < size for b in g) for a in group) >= 2 for g in nearby)
        if (aligned or len(group) >= 3 and any(re.search(r'\d', a['raw']) for a in group)
                or nearby and all(a['bold'] and re.search(r'\d', a['raw']) for a in group)):
            for a in group:
                a['table'] = True
    # Group headings and wrapped cell labels can occupy a row on their own.
    cells = [a for a in rows if a['table']]
    for a in rows:
        if a['table'] or len(a['raw']) > 32 or a['rotate']:
            continue
        r, size = a['r'], a['size']
        a['table'] = any(abs(b['size'] - size) < .1 and abs(b['r'].x0 - r.x0) < size * 1.25
                         and abs(b['r'].y1 - r.y1) < 2 * size for b in cells)


def _role(line, size, page_num, height, in_refs):
    text, r = line['raw'], line['r']
    if _REF.fullmatch(text):
        return 'heading'
    if r.y1 < height * .075 and (line['size'] <= size * .92 or text.lower() == 'articles' or text.isdigit()
                               or line['size'] <= 9 and len(text) < 80 and not line['bold']):
        return 'header'
    if r.y0 > height * .95 and len(text) < 100:
        return 'footer'
    if in_refs:
        return 'reference'
    if line.get('placeholder') or line['rotate']:
        return 'label'
    if _CAPTION.match(text):
        return 'caption'
    if line['table']:
        return 'table'
    if (re.search(r'[=∑∫√≈≡∏∂∞]', text) and not re.search(r'[A-Za-z]{4,}', text)
            and not re.search(r'\b[np]\s*=\s*\d', text, re.I) and len(text) < 100):
        return 'formula'
    if (_HEADING.fullmatch(text) or line['size'] > size * 1.4 or
            (line['bold'] and not line['prose'] and line['size'] >= size * .8
             and len(text) < 95 and not text.endswith('.'))):
        return 'heading'
    if (page_num == 1 and r.y0 < height * .38 and
            re.match(r'^(?:[A-Z][\w’.-]*\s+){1,3}[A-Z][\w’.-]*(?:[,*†]|\s+and\s+|$)', text)):
        return 'author'
    return 'body'


def _combine(prev, row):
    """Test adjacency without joining across a gutter, row boundary or a heading."""
    a, b = prev['r'], row['r']
    size = prev['size']
    if (row['src'] != prev['src'] or prev['rotate'] or row['rotate'] or
            row['issue'] != prev['issue'] or prev['table'] != row['table'] or
            abs(size - row['size']) > size * .16 or row.get('placeholder')):
        return False
    if prev['table'] and (abs(a.x0-b.x0) > size*.3 or b.y0-a.y0 > 1.4*size):
        return False
    if prev['role'] == 'heading' and abs(row['size']-size) > size*.06:
        return False
    if row['role'] != prev['role']:
        if prev['role'] == 'caption' and row['role'] in {'heading', 'body'}:
            row['role'] = 'caption'
        elif prev['role'] == 'author' and row['role'] == 'body':
            row['role'] = 'author'
        else:
            return False
    if abs(a.y1 - b.y1) < size * .3:
        return -.1 * size <= b.x0 - a.x1 <= 1.25 * size
    if b.y0 < a.y0 + size * .45 or b.y0 > a.y1 + size * .8:
        return False
    if min(a.x1, b.x1) <= max(a.x0, b.x0) or abs(b.x0-a.x0) > size*3:
        return False
    if prev['role'] == 'reference' and re.fullmatch(r'\[?\d+\]?[.)]?', row['raw']):
        return False
    if prev['role'] == 'body' and b.x0 - a.x0 > size * .55 and re.search(r'[.?!”]\s*$', prev['raw']):
        return False
    row['hard_break'] = prev['spans'][-1]['text'].endswith('\n') or bool(re.match(r'^[•▪●]\s*', row['raw']))
    return True


def _blocks(rows, number, bounds, in_refs):
    weights = Counter()
    lengths = Counter()
    for a in rows:
        lengths[a['src'], a['bold'], round(a['size'], 1)] += len(a['raw'])
        if not a['hidden']:
            weights[round(a['size'], 1)] += len(a['raw'])
    size = weights.most_common(1)[0][0] if weights else 10
    _cells(rows)
    groups = []
    for row in rows:
        row['prose'] = lengths[row['src'], row['bold'], round(row['size'], 1)] > 200
        row['role'] = _role(row, size, number, bounds.height, in_refs)
        if _REF.fullmatch(row['raw']):
            in_refs = True
        row['issue'] = ('vector_figure' if row.get('placeholder') else 'hidden_text' if row['hidden'] else
                        'invalid_text' if _bad(row['raw']) else '')
        if not groups or not _combine(groups[-1][-1], row):
            groups.append([])
        groups[-1].append(row)
        # Justified words may be delivered as multiple fragments on one line.
        # Preserve the whole line's left edge for the next adjacency check.
        if len(groups[-1]) > 1 and abs(groups[-1][-2]['r'].y1 - row['r'].y1) < .3 * row['size']:
            row['r'] |= groups[-1][-2]['r']

    items, seen = [], set()
    for group in groups:
        r = _union(a['r'] for a in group)
        first = group[0]
        role = first['role']
        bold = all(a['bold'] for a in group)
        text = _join(group, bold)
        key = (tuple(round(x) for x in r), text, first['issue'])
        if not text or key in seen:
            continue
        seen.add(key)
        main = max((s for a in group for s in a['spans']), key=lambda s: len(s['text'].strip()))
        keep = (role in {'reference', 'formula', 'author', 'header', 'footer'} or
                not any(c.isalpha() for c in text) or re.fullmatch(r'(?:https?://|www\.)\S+|\S+@\S+', text))
        items.append(dict(id=f'p{number}b{len(items)+1}', page=number, bbox=_box(r), text=text,
                          role=role, size=round(float(main['size']), 3), bold=bold,
                          color=int(main['color']) & 0xffffff, rotate=first['rotate'],
                          action='review' if first['issue'] else 'keep' if keep else 'translate',
                          issue=first['issue']))
    return items, in_refs


def _graphics(page, bounds, blocks, warnings):
    """Detect figures whose visible labels aren't in the usable text layer."""
    images = []
    for image in page.get_image_info():
        r = fitz.Rect(image['bbox']) & bounds
        if r.width >= 20 and r.height >= 10:
            images.append(r)
    usable = [fitz.Rect(b['bbox']) for b in blocks if not b['issue']]
    placeholders = [fitz.Rect(b['bbox']) for b in blocks if b['issue'] == 'vector_figure']
    hidden = any(b['issue'] == 'hidden_text' for b in blocks)
    # A page number or a short publisher line over a scanned sheet is not a
    # usable body layer, even if it is the only (and hence dominant) font.
    main_text = [b for b in blocks if not b['issue'] and b['role'] not in ('header', 'footer')
                 and not b['text'].isdigit() and not (len(b['text']) <= 80 and
                 (b['bbox'][3] < bounds.height * .075 or b['bbox'][1] > bounds.height * .925))]
    if not main_text and any(_cover(bounds, r) >= .80 for r in images):
        return [(bounds, 'hidden_scan' if hidden else 'scan', True)]
    result = [(r, 'image', False) for r in images if _cover(bounds, r) < .80]
    try:
        paths = page.get_drawings()
        clusters = page.cluster_drawings(drawings=paths, x_tolerance=4, y_tolerance=4) if paths else []
        for r in clusters:
            r = r & bounds
            if r.width < 12 or r.height < 3:
                continue
            marker = any(_cover(p, r) > .45 for p in placeholders)
            if not marker and any(_cover(p, r) > .5 for p in usable):
                continue  # native paragraphs, tables, text boxes and decorative backgrounds
            if usable and _cover(bounds, r) > .8:
                continue
            if not marker:
                if usable and r.width < 40 and r.height > .4*r.width:
                    continue  # small logos / badges, not a line of outlined text
                shapes = [p for p in paths if _cover(p['rect'], r) > .5]
                if len(shapes) < 3 and sum(len(p['items']) for p in shapes) < 10:
                    continue
            result.append((r, 'vector_figure' if marker else 'vector_text', False))
    except (RuntimeError, ValueError, AttributeError) as exc:
        warnings.append(f'p{page.number+1}: vector detection: {exc}')
    if not usable and not result and not blocks:
        if images or page.get_bboxlog():
            return [(bounds, 'no_text_layer', True)]
    return result


def _regions(page, bounds, blocks, work, warnings):
    areas = _graphics(page, bounds, blocks, warnings)
    merged = []
    for r, reason, full in sorted(areas, key=lambda a: -a[0].get_area()):
        if not any(_cover(r, old[0]) > .85 for old in merged):
            merged.append([r, reason, full, []])
    for block in blocks:
        reason = block.pop('issue')
        if not reason:
            continue
        rect = fitz.Rect(block['bbox'])
        for candidate in merged:
            if _cover(rect, candidate[0]) > .7:
                candidate[3].append(block['id'])
                break
        else:
            merged.append([rect, reason, False, [block['id']]])
    regions = []
    for r, reason, full, ids in merged:
        number = page.number + 1
        key = f'p{number}r{len(regions)+1}'
        path = Path('regions') / (key + '.png')
        clip = (r + (-2, -2, 2, 2)) & bounds
        scale = min(4, 2198 / max(clip.width, clip.height))
        # get_pixmap clips in the displayed coordinate frame; the OCR response
        # needs to be in the same unrotated frame as native text, even for /Rotate.
        matrix = fitz.Matrix(scale, scale).prerotate(-page.rotation)
        pix = page.get_pixmap(matrix=matrix, clip=clip * page.rotation_matrix, annots=False)
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        pix.save(str(work / path))
        regions.append(dict(id=key, page=number, bbox=_box(clip), reason=reason,
                            image=path.as_posix(), block_ids=ids, full_page=full))
    return regions


def analyze(doc: fitz.Document, work: Path) -> dict:
    """Return JSON-ready layout metadata; save only bounded OCR crops under work."""
    out = dict(blocks=[], regions=[], warnings=[])
    in_refs = False
    for page in doc:
        bounds = page.rect * page.derotation_matrix
        rows = _lines(page, bounds)
        blocks, in_refs = _blocks(rows, page.number + 1, bounds, in_refs)
        out['regions'].extend(_regions(page, bounds, blocks, Path(work), out['warnings']))
        out['blocks'].extend(blocks)
    return out
