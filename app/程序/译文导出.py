"""只读导出当前工作稿；不依赖排版、选稿、PDF 或对话记录。"""
import hashlib
import json
from pathlib import Path
import re


def _require(ok):
    if not ok:
        raise ValueError('无法核验已保存译文')


def _read(path, digest=None):
    _require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_nlink == 1)
    data = path.read_bytes()
    if digest is not None:
        _require(hashlib.sha256(data).hexdigest() == digest)
    result = json.loads(data)
    _require(isinstance(result, dict))
    return result


def _snapshot(job):
    index = _read(job / 'source.json')
    work = job / 'real'
    _require(isinstance(index['manifest_sha256'], str))
    manifest = _read(work / 'manifest.json', index['manifest_sha256'])
    count = index['page_count']
    _require(type(count) is int and count > 0)
    pages = [[] for _ in range(count)]
    location = {}
    for group in ('blocks', 'regions', 'bookmarks'):
        field = 'regions' if group == 'regions' else 'translations'
        for item in manifest[group]:
            key, page = item['id'], item['page']
            if group != 'regions' and item.get('action') == 'review':
                continue  # 对应内容由区域条目承载，不能重复计为缺译。
            _require(type(page) is int and 1 <= page <= count and key not in location)
            _require(re.fullmatch(r'[A-Za-z0-9_-]+', key))
            location[key] = (page, field)
            pages[page - 1].append((group, key, group == 'regions' or item.get('action') == 'translate'))

    events = work / 'events'
    _require(events.resolve(strict=True) == events and events.is_dir())
    numbers = sorted(int(p.name[1:]) for p in events.iterdir() if re.fullmatch(r's[1-9][0-9]*', p.name))
    saved, revision = {}, 0
    for n in numbers:
        folder = events / f's{n}'
        evidence = folder / 'evidence.json'
        if not evidence.exists():
            continue  # 保存的提交标记最后发布；忽略在写的目录。
        meta = _read(evidence)
        _require(meta['job_id'] == index['job_id'] and meta['source_sha256'] == index['source_sha256']
                 and meta['revision'] == n and isinstance(meta['delta_sha256'], str))
        delta = _read(folder / 'delta.json', meta['delta_sha256'])
        for field in ('translations', 'regions'):
            _require(isinstance(delta[field], dict))
            for key, value in delta[field].items():
                _require(location.get(key) == (meta['page'], field))
                saved[key] = value  # 按修订号覆盖；不把已替换的旧译文混入新稿。
        revision = n
    _require(saved)
    return pages, saved, revision


def _text(value):
    # 将文稿作为普通文本，避免 Markdown 阅读器加载外链图片或执行嵌入 HTML。
    _require(isinstance(value, str))
    value = value.strip().replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    lines = []
    for line in value.splitlines():
        line = re.sub(r'([\\`*_[\]~|])', r'\\\1', line.strip())
        line = re.sub(r'^([#+\-=])', r'\\\1', line)
        line = re.sub(r'^(\d+)([.)])(?=\s)', r'\1\\\2', line)
        lines.append(line)
    return '  \n'.join(lines)


def markdown(root: Path) -> str:
    """返回各页最新保存的译文；未保存、保留、待复核分别列明。"""
    pages, saved, revision = _snapshot(Path(root).absolute() / '作业')
    sections = []
    totals = {'有译文': 0, '未保存': 0, '保留原文': 0, '待复核': 0}
    for number, entries in enumerate(pages, 1):
        content = {'blocks': [], 'regions': [], 'bookmarks': []}
        gaps = {'未保存': [], '保留原文': [], '待复核': []}
        for group, key, expected in entries:
            if key not in saved:
                if expected:
                    gaps['未保存'].append(key)
                continue
            value = saved[key]
            if group == 'regions':
                choice = value['decision']
                _require(choice in ('keep', 'review', 'ocr'))
                texts = [_text(item['zh']) for item in value.get('items', [])]
            elif isinstance(value, str):
                choice, texts = 'translate', [_text(value)]
            else:
                choice = 'keep' if value.get('keep') is True else 'translate'
                if 'zh' in value and not isinstance(value['zh'],str):
                    gaps['待复核'].append(key)
                    continue
                texts = [_text(value['zh'])] if value.get('zh') else []
            texts = [s for s in texts if s]
            if choice == 'keep':
                gaps['保留原文'].append(key)
            elif choice == 'review' or not texts:
                gaps['待复核'].append(key)
            if texts:
                totals['有译文'] += 1
                label = {'keep': '（已选保留原文，另存候选）', 'review': '（待复核）'}.get(choice, '')
                body = '\n\n'.join(texts)
                if group != 'blocks' or label:
                    body = f'**{key}**{label}  \n{body}'
                content[group].append(body)

        section = [f'## 第 {number} 页']
        section.extend(content['blocks'])
        for group, heading in [('regions', '图表与区域译文'), ('bookmarks', '书签译文')]:
            if content[group]:
                section.extend([f'### {heading}', *content[group]])
        if not any(content.values()):
            section.append('本页尚无已保存译文。' if any(gaps.values()) else '本页没有列入翻译的项目。')
        for status, ids in gaps.items():
            if ids:
                totals[status] += len(ids)
                section.append(f'> {status}（{len(ids)} 项）：' + '、'.join(f'`{k}`' for k in ids))
        sections.append('\n\n'.join(section))

    summary = ' · '.join(f'{name} {n} 项' for name, n in totals.items())
    return '\n\n'.join([
        '# 已保存译文',
        f'工作稿 r{revision} · 共 {len(pages)} 页  \n{summary}',
        '> 按原页和文稿顺序整理，包含尚未排入 PDF 的译文。缺项按编号列出，不补写。'
        '保留或待复核的项目如有候选，也会列出；本稿不代表已选定或已审校的交付版。',
        *sections,
    ]) + '\n'
