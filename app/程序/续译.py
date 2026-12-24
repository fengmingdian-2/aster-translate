"""Import a user-confirmed, closed checkpoint. Never launch a job or import its code."""
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
from tempfile import TemporaryDirectory


__all__ = ['restore']
_LEGACY = '741bda97ea771ad10f3d219103e6a45323b830b891b33852ed4ef746ab1e3a93'
_MIB = 1024 * 1024


def _require(condition, reason='历史作业证据不一致，未续译。'):
    if not condition:
        raise ValueError(reason)


def _ordinary(path, directory=False):
    # Do not follow a link / junction, including a linked ancestor.
    attrs = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    _require(kind(attrs.st_mode) and not getattr(attrs, 'st_file_attributes', 0) & 0x400
             and path.resolve(strict=True) == path, '历史或新作业含非普通文件或重定向路径。')
    return path


def _base(path):
    path = Path(path).absolute()
    _require(not str(path).startswith(('\\\\', '//')), '只接受本机作业目录。')
    _ordinary(path, True)
    if not (path / 'source.json').exists():
        path = _ordinary(path / '作业', True)
    return path


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _data(path, expected=None, limit=32 * _MIB):
    _ordinary(path)
    _require(0 < path.stat().st_size <= limit, '作业证据为空或大小异常。')
    with path.open('rb') as src:
        data = src.read(limit + 1)
    _require(len(data) <= limit and (expected is None or _digest(data) == expected),
             '作业文件摘要不符，未续译。')
    return data


def _pairs(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _object(raw):
    obj = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_pairs,
                     parse_constant=lambda _: _require(False))
    _require(isinstance(obj, dict))
    return obj


def _transferable(raw):
    """Reject rather than alter/hash-rewrite a receipt containing credential fields."""
    obj = _object(raw)
    todo = [obj]
    while todo:
        v = todo.pop()
        if isinstance(v, dict):
            _require(not any(re.fullmatch(r'(?:api[_-]?key|authorization|password|credential|access[_-]?token|secret|headers|cookie)',
                                          key, re.I) for key in v), '历史回执含敏感配置字段，已停止续译。')
            todo.extend(v.values())
        elif isinstance(v, list):
            todo.extend(v)
    return obj


def _put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as out:
        out.write(data)


def _complete(parent, prefix):
    result = {}
    if not os.path.lexists(parent):
        return result
    for child in _ordinary(parent, True).iterdir():
        if not re.fullmatch(prefix + '[1-9][0-9]{0,15}', child.name):
            continue
        _ordinary(child, True)
        n = int(child.name[1:])
        _require(n < 2**53 - 1)
        marker = child / 'evidence.json'
        if os.path.lexists(marker):  # .pending and unpublished work are not a save.
            result[n] = _digest(_data(marker))
    return result


def _bindings(index, old, events, versions):
    # Old migration seals are evidence, never executable configuration. Do not
    # carry legacy.json into the new station: rebind all published versions.
    legacy = old / 'legacy.json'
    if os.path.lexists(legacy):
        seal = _object(_data(legacy, _LEGACY))
        for n, h in enumerate(seal['events'], 1):
            _require(events.get(n) == h)
        for n, entry in seal['versions'].items():
            _require(versions.get(int(n)) == entry['sha256'])
    for key, found in [('imported', versions), ('importedEvents', events)]:
        for n, h in index.get(key, {}).items():
            _require(re.fullmatch('[1-9][0-9]{0,15}', n) and found.get(int(n)) == h)
    if (index.get('resume') or {}).get('version'):
        _require(index['resume']['version'] in versions)


def _identity(meta, index):
    _require(meta.get('ok') is True and meta['job_id'] == index['job_id']
             and meta['source_sha256'] == index['source_sha256']
             and meta['zip_sha256'] == index['zip_sha256'] and meta['pages'] == index['page_count'])


def _event(src, dst, n, seal, index, valid, saved):
    raw = _data(src / 'evidence.json', seal)
    meta = _transferable(raw)
    _identity(meta, index)
    page = meta['page']
    _require(type(page) is int and page in valid and meta['revision'] == n)
    request = _data(src / 'input.json', meta['input_sha256'], _MIB)
    delta = _data(src / 'delta.json', meta['delta_sha256'])
    user, change = _transferable(request), _transferable(delta)
    _require(set(user) <= {'translations', 'regions', 'adjust'} and
             all(isinstance(v, dict) for v in user.values()))
    _require(set(change) == {'translations', 'regions'} and all(isinstance(v, dict) for v in change.values()))
    ids = set(change['regions']) | set(change['translations'])
    _require(ids and len(ids) == meta['saved'] and ('acceptedIds' not in meta or set(meta['acceptedIds']) == ids))
    current = saved.setdefault(page, {'translations': {}, 'regions': {}})
    for kind, entries in change.items():
        _require(set(entries) <= valid[page][kind], '页内块号或区域与新作业不匹配。')
        for key, value in entries.items():
            if kind == 'translations':
                _require(key in user.get(kind, {}) and value == user[kind][key])
                _require(isinstance(value, str) and value.strip() or isinstance(value, dict)
                         and set(value) <= {'keep', 'zh', 'verified_numbers'}
                         and (value.get('keep') is True or isinstance(value.get('zh'), str)))
            else:
                _require(isinstance(value, dict) and value.get('decision') in ('ocr', 'keep', 'review')
                         and set(value) <= {'decision', 'items', 'reason'} and isinstance(value.get('items', []), list))
                if key in user.get('adjust', {}):
                    adjust = user['adjust'][key]
                    prior = current[kind][key]
                    which = adjust['item']
                    _require(type(which) is int and 1 <= which <= len(prior['items']))
                    items = list(prior['items'])
                    items[which - 1] = dict(items[which - 1], bbox=adjust['bbox'])
                    _require(value == dict(prior, items=items))
                else:
                    submitted = user.get(kind, {}).get(key)
                    if isinstance(submitted, str):
                        _require(value == dict(decision=submitted, items=[]))
                    elif isinstance(submitted, dict) and 'decision' in submitted:
                        _require(submitted == value)
                    else:
                        if isinstance(submitted, list):
                            _require(len(submitted) == 3)
                            submitted = dict(zip(('text', 'zh', 'confidence'), submitted))
                        _require(isinstance(submitted, dict) and value['decision'] == 'ocr' and len(value['items']) == 1)
                        _require(all(value['items'][0].get(k) == v for k, v in submitted.items()))
        current[kind].update(entries)
    _put(dst / 'input.json', request)
    _put(dst / 'delta.json', delta)
    _put(dst / 'evidence.json', raw)
    return meta['input_sha256']


def _version(src, dst, number, proof, index, page_images, inputs, saved):
    _identity(proof, index)
    _require(proof['version'] == number and proof['events'] == inputs, '历史版本与已保存增量不匹配。')
    _require((proof['status'], proof['exit_code']) in [('checked', 0), ('review', 2)])
    name = 'translated.pdf' if proof['exit_code'] == 0 else 'translated-待复核.pdf'
    report_raw = _data(src / 'report.json', proof['report_sha256'])
    report = _transferable(report_raw)
    # report.output is an old absolute path. It is evidence only, not a path to open.
    _require(PureWindowsPath(report['output']).name == name and report['status'] == proof['status']
             and report['source_sha256'] == index['source_sha256']
             and report['validation']['pages'] == index['page_count'])
    _require(set(proof['previews']) == page_images)
    _require(set(proof['answers']) == {f'{p:04}.json' for p in saved})
    for p, snapshot in saved.items():
        leaf = f'{p:04}.json'
        raw = _data(src / 'answers' / leaf, proof['answers'][leaf])
        _require(_transferable(raw) == snapshot, '历史版本答案与当时保存记录不符。')
        _put(dst / 'answers' / leaf, raw)
    for leaf in page_images:
        raw = _data(src / 'preview' / leaf, proof['previews'][leaf])
        _require(raw.startswith(b'\x89PNG\r\n\x1a\n'))
        _put(dst / 'preview' / leaf, raw)
    data = _data(src / name, proof['pdf_sha256'], 512 * _MIB)
    _require(b'%PDF-' in data[:1024])
    import pymupdf as pdf
    with pdf.open(stream=data, filetype='pdf') as doc:
        _require(doc.is_pdf and not doc.needs_pass and len(doc)==index['page_count'], '历史译稿页数或格式异常。')
    _put(dst / name, data)
    _put(dst / 'report.json', report_raw)
    if proof.get('figure_notes_sha256'):
        _put(dst / 'figure-notes.md', _data(src / 'figure-notes.md', proof['figure_notes_sha256']))
    if 'adaptation_sha256' in proof and os.path.lexists(src / 'adaptation.json'):
        adaptation = _data(src / 'adaptation.json', proof['adaptation_sha256'])
        _transferable(adaptation)
        _put(dst / 'adaptation.json', adaptation)


def restore(previous: Path, root: Path):
    """Use only after explicit selection and confirmation. Both paths may be
    session roots or their 作业 directories. The new station must already be
    initialized. Returns the resume summary; no output is rendered or selected.
    """
    try:
        old, new = _base(previous), _base(root)
        _require(not old.is_relative_to(new) and not new.is_relative_to(old), '续译必须使用全新独立目录。')
        prior, target = _ordinary(old / 'real', True), _ordinary(new / 'real', True)
        source_index = _data(old / 'source.json')
        fresh_index = _data(new / 'source.json')
        before, index = _object(source_index), _object(fresh_index)
        _require(index.get('scenario') == 'fresh' and not any(k in index for k in ('resume','imported','importedEvents'))
                 and not os.path.lexists(new / 'legacy.json') and not os.path.lexists(target / 'events')
                 and not any(p.name.startswith('v') for p in target.iterdir())
                 and not any(_ordinary(target / 'answers', True).iterdir()), '目标作业不是空白初始化状态。')
        for key in ('source_sha256','zip_sha256','page_count','manifest_sha256','pages','pageBoxes'):
            _require(before[key] == index[key], '原件、页内容或版式分析与历史作业不一致。')
        _require(re.fullmatch(r'[A-Za-z0-9_-]{1,120}', before['job_id']))
        pages = index['page_count']
        _require(type(pages) is int and 1 <= pages <= 500)
        names = {f'{p:04}.json' for p in range(1,pages+1)}
        images = {f'{p:04}.png' for p in range(1,pages+1)}
        _require(set(index['pages']) == names and set(index['images']) == images)
        for base in (old,new):
            _data(base / 'source.pdf', index['source_sha256'], 128 * _MIB)
            manifest = _object(_data(base / 'real' / 'manifest.json', index['manifest_sha256']))
            _require(manifest['sha256'] == index['source_sha256'] and manifest['pages'] == pages)
        valid = {}
        for p in range(1, pages+1):
            leaf = f'{p:04}.json'; digest = index['pages'][leaf]
            _data(prior / 'pages' / leaf, digest)
            page = _object(_data(target / 'pages' / leaf, digest))
            valid[p] = {'translations':{b['id'] for b in page['blocks'] if b['action']!='review'},
                        'regions':{r['id'] for r in page['regions']}}
        events = _complete(prior / 'events', 's');versions = _complete(prior, 'v')
        _require(events, '没有已完成的保存记录可供续译。')
        _bindings(before, old, events, versions)
        index.update(job_id=before['job_id'], scenario='continuation', lastSave=max(events),
                     importedEvents={str(n):events[n] for n in sorted(events)})
        by_revision = {}
        for n, h in sorted(versions.items()):
            proof = _object(_data(prior / f'v{n}' / 'evidence.json', h))
            _require(proof['revision'] in events, '已发布版本缺少对应保存记录。')
            by_revision.setdefault(proof['revision'], []).append(n)
        resume = dict(version=None, revision=max(events), lastSave=max(events),status='unrendered')
        with TemporaryDirectory(prefix='.restore-', dir=new) as temp:
            stage = Path(temp);saved={};inputs=[]
            for n,h in sorted(events.items()):
                rel=Path('events')/f's{n}'
                inputs.append(_event(prior/rel,stage/rel,n,h,index,valid,saved))
                for v in by_revision.get(n,[]):
                    src,dst=prior/f'v{v}',stage/f'v{v}'
                    raw=_data(src/'evidence.json',versions[v]);proof=_transferable(raw)
                    _version(src,dst,v,proof,index,images,inputs,saved)
                    _put(dst/'evidence.json',raw)
                    if v == max(versions):
                        resume.update({key:proof[key] for key in ('version','revision','status','pdf_sha256')})
            if versions:
                index.update(imported={str(v):versions[v] for v in sorted(versions)},resume=resume)
            # A save-only station must not have index.resume: the bridge requires
            # a version seal whenever that field is present. tools.mjs reads sN.
            _require(events == _complete(prior/'events','s') and versions == _complete(prior,'v')
                     and _data(old/'source.json') == source_index and _data(new/'source.json') == fresh_index,
                     '作业状态已变化，请停止运行后重新选择。')
            _put(stage/'source.json',json.dumps(index,ensure_ascii=False,indent=2).encode('utf-8'))
            moved=[]
            try:
                for name in ['events',*(f'v{v}' for v in sorted(versions))]:
                    _require(not os.path.lexists(target/name),'新作业已开始写入，请勿并发续译。')
                    (stage/name).rename(target/name);moved.append(name)
                os.replace(stage/'source.json',new/'source.json')
            except BaseException:
                for name in reversed(moved):
                    (target/name).rename(stage/name)
                raise
        return resume
    except (OSError,KeyError,TypeError,UnicodeError,json.JSONDecodeError,IndexError,OverflowError,RecursionError) as exc:
        raise ValueError('无法验证或复制已完成的历史作业，未启动续译。') from exc
