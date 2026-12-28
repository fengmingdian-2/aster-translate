"""工作台的只读增量摘要。只消费观察器投影和网页的交付状态，不打开中继原包。"""
from collections import deque
from datetime import datetime
import json
import os
from pathlib import Path
import re
from threading import Lock


def _number(value):
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def _obj(value):
    if isinstance(value, str) and value.lstrip().startswith('{'):
        value = json.loads(value)
    return value if isinstance(value, dict) else {}


def _time(value):
    try:
        if _number(value) is not None:
            return datetime.fromtimestamp(value / 1000).strftime('%H:%M:%S')
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return dt.astimezone().strftime('%H:%M:%S')
    except (ValueError, TypeError, AttributeError, OverflowError, OSError):
        return ''


def _regular(path):
    # No globbing the browser profile, no paths from event payloads, no links.
    return path.resolve(strict=True) == path and path.is_file() and path.stat().st_nlink == 1


class _Tail:
    """Retain only byte positions. A partial UTF-8/JSON record waits for its newline."""
    def __init__(self):
        self.identity = None
        self.offset = 0
        self.skipping = False

    def consume(self, path, accept, trouble):
        if not _regular(path):
            raise ValueError('unsafe path')
        with path.open('rb') as stream:
            stat = os.fstat(stream.fileno())
            identity = (stat.st_dev, stat.st_ino)
            if self.identity is not None and (self.identity != identity or stat.st_size < self.offset):
                raise ValueError('changed log')  # Do not splice or count a rewritten run twice.
            self.identity = identity
            stream.seek(self.offset)
            while self.offset < stat.st_size:
                line = stream.readline(min(stat.st_size - self.offset, 16 * 1024 * 1024))
                if not line:
                    break
                if not line.endswith(b'\n'):
                    if len(line) < 16 * 1024 * 1024:
                        break
                    self.skipping = True
                    self.offset += len(line)
                    continue
                self.offset += len(line)
                if self.skipping:
                    self.skipping = False
                    trouble()
                    continue
                try:
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        raise ValueError('invalid row')
                    accept(event)
                except (ValueError, TypeError, AttributeError, RecursionError, OverflowError):
                    trouble()


class Reader:
    """One instance per job. Construction does not require the job directory to exist."""
    def __init__(self, root: Path):
        self.root = Path(root).absolute()
        self._guard = Lock()
        self._trace = _Tail()
        self._web = _Tail()
        self._archive = None
        self._entries = deque(maxlen=100)
        self._turn = self._answered = self._input = self._output = 0
        self._cache_count = self._cached = self._cache_input = 0
        self._last_cache = None
        self._current = self._latest = self._selected = self._last_save = None
        self._choice_final = False
        self._last_seq = 0
        self._bad = False
        self._relay_error = None

    def _add(self, event, kind, text):
        turn = _number(event.get('n', event.get('turn'))) or 0
        self._entries.append(dict(time=_time(event.get('at')), turn=turn, kind=kind, text=text))

    def _trouble(self):
        if not self._bad:
            self._add({}, 'error', '部分记录暂不可核对，以下为已读取的数据。')
        self._bad = True

    def _usage(self, e):
        u = _obj(e.get('usage'))
        used, output, cached = (_number(u.get(k)) for k in ('input', 'output', 'cached'))
        self._answered += 1
        self._input += used or 0
        self._output += output or 0
        if used is not None and cached is not None and cached <= used:
            self._cached += cached
            self._cache_input += used
            self._cache_count += 1
        else:
            cached = None
        def fmt(n):
            return '未报告' if n is None else f'{n:,}'
        prefix = _obj(e.get('prefix'))
        reason = {'first':'首轮', 'tools':'工具已变', 'system':'系统提示已变',
                  'append':'上轮输入已保留', 'history':'后段已更新', 'shorter':'历史已缩短'}.get(prefix.get('change'))
        self._last_cache = dict(read=cached, total=used, write=_number(u.get('written')),
                                same=_number(prefix.get('same')), previous=_number(prefix.get('previous')),
                                change=reason, shared=prefix.get('shared') is True)
        self._add(e, 'usage', f'输入 {fmt(used)} · 输出 {fmt(output)} · 缓存读取 {fmt(cached)}')

    def _result(self, e):
        name = e.get('name')
        r = _obj(e.get('receipt'))
        page = _number(r.get('page')) or _number(_obj(r.get('page')).get('number')) or _number(_obj(r.get('region')).get('page'))
        prefix = f'第 {page} 页 · ' if page else ''
        rev = _number(r.get('revision'))
        version = _number(r.get('version')) or _number(e.get('revision'))
        if e.get('ok') is not True:
            self._add(e, 'error', prefix + '本次操作未成功，原稿未被替换。')
            return
        if name == 'paper_prepare':
            pages = _number(r.get('pages'))
            if rev is not None:
                self._current = max(self._current or 0, rev)
            if version:
                self._latest = max(self._latest or 0, version)
            self._add(e, 'result', f'已载入文档，共 {pages} 页' if pages else '已载入文档')
        elif name in ('paper_save', 'paper_adjust'):
            saved, revised = _number(r.get('saved')), _number(r.get('revised'))
            if rev is not None:
                self._current = max(self._current or 0, rev)
            if saved:
                self._last_save = dict(turn=_number(e.get('n')) or 0, page=page,
                                       revision=rev, saved=saved, revised=revised or 0)
            action = '调整版面' if name == 'paper_adjust' else '保存'
            if saved is not None:
                action += f' {saved} 项'
            if revised:
                action += f'，修改 {revised} 项'
            if rev is not None:
                action += f' · 工作稿 r{rev}'
            if r.get('partial') or r.get('rejected'):
                action += ' · 部分内容未保存'
            self._add(e, 'save', prefix + action)
        elif name == 'paper_render' and version:
            self._latest = version
            if rev is not None:
                self._current = max(self._current or 0, rev)
            report = _obj(r.get('report'))
            fields = [f'生成排版 v{version}']
            for field, label in [('rendered','写入'), ('skipped','跳过'), ('review','待复核')]:
                value = _number(report.get(field))
                if value is not None:
                    fields.append(f'{label} {value}')
            self._add(e, 'render', ' · '.join(fields))
        elif name == 'paper_select' and version and not self._choice_final:
            self._selected = version
            self._add(e, 'select', f'选定交付版本 v{version}')
        elif name in ('paper_page', 'paper_region', 'paper_view'):
            label = {'paper_page':'核对原文与存稿', 'paper_region':'查看局部', 'paper_view':'查看排版'}[name]
            self._add(e, 'result', prefix + label + (f' v{version}' if name == 'paper_view' and version else ''))

    def _project(self, e):
        seq = _number(e.get('seq'))
        if seq is not None:
            if seq <= self._last_seq:
                return
            if seq != self._last_seq + 1:
                self._trouble()
            self._last_seq = seq
        kind, source = e.get('event'), e.get('source')
        turn = _number(e.get('n')) or 0
        if kind == 'invalid':
            self._trouble()
        elif source == 'relay' and kind == 'request':
            self._turn = max(self._turn, turn)
            self._add(e, 'request', '已提交翻译请求')
        elif source == 'relay' and kind == 'response':
            self._turn = max(self._turn, turn)
            self._usage(e)
        elif source == 'web' and kind == 'tool_result':
            self._result(e)
        elif source == 'web' and kind == 'tool_call':
            # Only accept a numeric page. Tool names map to fixed labels.
            action = {'paper_save':'保存译稿', 'paper_adjust':'调整版面', 'paper_page':'读取页面',
                      'paper_view':'查看排版', 'paper_region':'查看局部'}.get(e.get('name'))
            if action:
                page = _number(_obj(e.get('args')).get('page'))
                if page:
                    self._add(e, 'tool', f'第 {page} 页 · 正在{action}')
        elif kind == 'error':
            if source == 'relay':
                self._relay_error = turn
                http = _number(e.get('http'))
                reason = f'服务请求失败（HTTP {http}）' if http and 400 <= http <= 599 else '通信中断，未取得完整回复'
            elif self._relay_error == turn:
                return
            elif e.get('code') == 'stopped':
                reason = '已请求停止'
            else:
                reason = '页面操作失败' if e.get('stage') == 'tool' else '翻译任务发生错误'
            self._add(e, 'error', reason)

    def _delivery(self, e):
        # The observer's compact projection omits confirmation and final-choice flags.
        # Ignore all free text (including final answers), arguments, paths and filenames.
        kind = e.get('event')
        if kind == 'start':
            resume = _obj(e.get('resume'))
            if self._current is None:
                self._current = _number(resume.get('lastSave'))
            if self._latest is None:
                self._latest = _number(resume.get('version')) or None
        elif kind == 'final':
            version = _number(e.get('revision'))
            if e.get('selectionSource') in ('final', 'paper_select') and version:
                self._choice_final = True
                changed = self._selected != version
                self._selected = version
                if changed:
                    self._add(e, 'select', f'最终指定交付版本 v{version}')
            elif e.get('selectionSource') in ('none','unconfirmed_draft','ambiguous_final'):
                self._choice_final = True
                self._selected = None
        elif kind == 'download' and e.get('postCloseVerified') is True:
            version = _number(e.get('revision'))
            if not version:
                return
            confirmed = e.get('confirmed') is True
            self._choice_final = True
            self._selected = version if confirmed else None
            label = '交付稿' if confirmed else '未确认样稿'
            self._add(e, 'download', f'{label} v{version} 已保存并核对' + ('，待复核' if e.get('status') == 'review' else ''))
        elif kind == 'no_download':
            self._add(e, 'error', '未取得可下载的版本')
        elif kind == 'end':
            label = {'completed':'本次任务已结束', 'stopped':'本次任务已停止', 'failed':'本次任务未完成',
                     'draft_available':'本次任务结束，仅有未确认样稿', 'no_selection':'本次任务结束，未选稿'}
            self._add(e, 'end', label.get(e.get('status'), '本次任务已结束'))

    def snapshot(self):
        with self._guard:
            # One active observer per job. Do not guess between multiple archives.
            try:
                parent = self.root / '观察器' / '归档'
                if self._archive is None and parent.is_dir() and parent.resolve() == parent:
                    matches = [p for p in parent.iterdir() if re.fullmatch(r'[0-9]{13}-[a-f0-9]{8}', p.name)]
                    if len(matches) == 1:
                        self._archive = matches[0] / 'trace.jsonl'
                    elif matches:
                        self._trouble()
                if self._archive is not None:
                    self._trace.consume(self._archive, self._project, self._trouble)
            except FileNotFoundError:
                pass
            except (OSError, ValueError, RuntimeError):
                self._trouble()
            try:
                self._web.consume(self.root / '网页' / 'live' / 'events.jsonl', self._delivery, self._trouble)
            except FileNotFoundError:
                pass
            except (OSError, ValueError, RuntimeError):
                self._trouble()
            return dict(turns=self._turn, responses=self._answered, input=self._input, output=self._output,
                        cached=self._cached if self._cache_count else None, cacheReported=self._cache_count,
                        cacheLast=dict(self._last_cache) if self._last_cache else None,
                        cacheMiss=self._cache_input-self._cached if self._cache_count else None,
                        cacheRate=round(100 * self._cached / self._cache_input, 2) if self._cache_input else None,
                        currentRevision=self._current, latestVersion=self._latest, selectedVersion=self._selected,
                        lastSave=dict(self._last_save) if self._last_save else None,
                        entries=[dict(row) for row in self._entries])
