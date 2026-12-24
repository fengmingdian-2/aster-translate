import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pymupdf as pdf
from PIL import Image, ImageDraw

from typeset_pdf import render


def block(name, rect, source, zh, **options):
    item = dict(id=name, page=1, bbox=list(rect), text=source, zh=zh, role='body',
                size=11, bold=False, rotate=0, color=0, action='translate', ocr=False)
    item.update(options)
    return item


class TypesetTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.output = Path(tmp.name) / 'translated.pdf'
        self.doc = pdf.open()
        self.addCleanup(self.doc.close)
        self.page = self.doc.new_page(width=300, height=220)

    def run_render(self, blocks, **config):
        self.report = render(self.doc, blocks, self.output, config)
        result = pdf.open(self.output)
        self.addCleanup(result.close)
        return result

    def test_native_format_and_navigation(self):
        p = self.page
        p.draw_rect((10, 10, 210, 70), color=None, fill=(.8, .9, 1))
        p.draw_line((10, 45), (210, 45), color=(1, 0, 0))
        p.insert_text((20, 32), 'Question: a long enough sample 1,2')
        p.insert_text((20, 53), 'Next line')
        p.insert_text((20, 65), 'Keep this line')
        p.insert_text((140, 210), '17')
        box = pdf.Rect(19, 18, 205, 56.5)
        uri = 'https://example.org/article'
        p.insert_link(dict(kind=pdf.LINK_URI, uri=uri, **{'from': box}))
        p.insert_link(dict(kind=pdf.LINK_GOTO, page=0, to=pdf.Point(20, 65), **{'from': box}))
        self.doc.set_toc([[1, '书签', 1]])
        b = block('a', box, '**Question:** a long enough sample ^1,2^|Next line',
                  '**问题：**示例^1,2^|第二行', color=0x1166AA)
        result = self.run_render([b])
        self.assertEqual(self.report['rendered'], ['a'], self.report)
        out = result[0]
        text = out.get_text()
        for new in ('问题', '示例', '1,2', '第二行', 'Keep this line', '17'):
            self.assertIn(new, text)
        self.assertNotIn('Question', text)
        self.assertNotIn('Next', text)
        self.assertEqual(result.get_toc(), [[1, '书签', 1]])
        self.assertEqual(len(out.get_links()), 2)
        self.assertIn(uri, [link.get('uri') for link in out.get_links()])
        self.assertIn(0, [link.get('page') for link in out.get_links()])
        self.assertEqual(len(out.get_drawings()), 2)
        pix = out.get_pixmap()
        self.assertGreater(pix.pixel(13, 13)[2], pix.pixel(13, 13)[0])
        spans = {s['text']: s for b in out.get_text('dict')['blocks'] for line in b['lines'] for s in line['spans']}
        self.assertTrue(spans['问题：']['flags'] & 16 or spans['问题：'].get('char_flags', 0) & 8)
        self.assertEqual(spans['示例']['color'], 0x1166AA)
        self.assertLess(spans['1,2']['size'], spans['示例']['size'])
        self.assertLess(spans['1,2']['origin'][1], spans['示例']['origin'][1])
        self.assertGreater(spans['第二行']['origin'][1], spans['示例']['origin'][1])

    def test_no_fit_unknown_glyph_empty_review_and_adjacent_labels(self):
        p = self.page
        blocks = []
        for i, (source, zh, action) in enumerate([('Short', '中'*80, 'translate'),
                                                ('Untouched', '未使用', 'keep'),
                                                ('Check', '未使用', 'review'),
                                                ('Blank', '', 'translate'),
                                                ('Unknown', '\U0010ffff', 'translate'),
                                                ('Normal', '正常', 'translate')]):
            p.insert_text((20, 30+20*i), source)
            blocks.append(block(source, p.search_for(source)[0], source, zh, action=action))
        p.insert_text((20, 142), 'Neighbor')
        p.insert_text((60, 130), 'Right')
        out = self.run_render(blocks)[0]
        self.assertEqual(self.report['rendered'], ['Normal'], self.report)
        self.assertEqual(set(self.report['skipped']), {'Short', 'Blank', 'Unknown'})
        for keep in ('Short', 'Untouched', 'Check', 'Blank', 'Unknown', 'Neighbor', 'Right', '正常'):
            self.assertIn(keep, out.get_text())

    def test_rotation_cropbox_and_soft_hyphen(self):
        p = self.page
        p.set_cropbox(pdf.Rect(10, 5, 280, 215))
        blocks = []
        for rot, pt in [(0, (20, 30)), (90, (40, 160)), (180, (165, 90)), (270, (205, 45))]:
            p.insert_text(pt, 'Ex\xadample', rotate=rot)
            last = p.get_text('dict')['blocks'][-1]
            s = last['lines'][-1]['spans'][-1]
            blocks.append(block(str(rot), s['bbox'], s['text'].replace('\xad', ''), '示例', rotate=rot))
        p.set_rotation(90)
        out = self.run_render(blocks)[0]
        self.assertEqual(len(self.report['rendered']), 4, self.report)
        self.assertEqual(out.rotation, 90)
        self.assertEqual(out.cropbox, p.cropbox)
        self.assertEqual(out.get_text().count('示例'), 4)
        for b in blocks:
            self.assertTrue(any(r.intersects(pdf.Rect(b['bbox'])) for r in out.search_for('示例')))

    def test_scanned_label_and_uncertain_overlap(self):
        im = Image.new('RGB', (300, 220), (222, 237, 250))
        draw = ImageDraw.Draw(im)
        draw.text((23, 24), 'Old label', fill='black')
        draw.line((10, 88, 285, 88), fill='red', width=2)
        buf = io.BytesIO()
        im.save(buf, 'PNG')
        p = self.page
        p.insert_image(p.rect, stream=buf.getvalue())
        p.insert_text((25, 35), 'IncorrectOCR', render_mode=3)
        first = block('label', (18, 17, 115, 46), 'Old label', '标签', ocr=True, role='label')
        crossing = block('line', (18, 72, 115, 99), 'line', '图线', ocr=True)
        out = self.run_render([first, crossing])[0]
        self.assertEqual(self.report['rendered'], ['label'], self.report)
        self.assertIn('line', self.report['skipped'])
        self.assertEqual(len(out.get_images()), 1)
        self.assertNotIn('IncorrectOCR', out.get_text())
        self.assertIn('标签', out.get_text())
        pix = out.get_pixmap()
        self.assertEqual(pix.pixel(44, 88), (255, 0, 0))
        self.assertLess(max(abs(a-b) for a, b in zip(pix.pixel(25, 30), im.getpixel((0, 0)))), 3)

    def test_ocr_replaces_private_use_encoding(self):
        p = self.page
        p.insert_text((30, 45), 'BAD')
        # The visible Latin glyphs have a broken private-use Unicode mapping.
        cmap = self.doc.get_new_xref()
        self.doc.update_object(cmap, '<<>>')
        self.doc.update_stream(cmap, b'1 begincodespacerange <00><FF> endcodespacerange '\
                                     b'1 beginbfrange <41><44><E001> endbfrange')
        self.doc.xref_set_key(p.get_fonts()[0][0], 'ToUnicode', f'{cmap} 0 R')
        fresh = pdf.open(stream=self.doc.tobytes(), filetype='pdf')
        self.addCleanup(fresh.close)
        self.doc = fresh
        self.assertIn('\ue002', fresh[0].get_text())
        out = self.run_render([block('pua', (22, 25, 90, 55), 'BAD', '示例', ocr=True)])[0]
        self.assertEqual(self.report['rendered'], ['pua'], self.report)
        self.assertEqual(out.get_text().strip(), '示例')

    def test_ambiguous_native_box_and_pending_redaction_are_safe(self):
        p = self.page
        p.insert_text((15, 35), 'Target Other')
        p.insert_text((15, 85), 'Still here')
        p.add_redact_annot((15, 75, 90, 90))
        out = self.run_render([block('wide', (12, 15, 130, 40), 'Target', '翻译'),
                               block('safe', (12, 65, 130, 90), 'Still here', '保留')])[0]
        self.assertEqual(self.report['rendered'], [])
        self.assertEqual(set(self.report['skipped']), {'wide', 'safe'})
        self.assertIn('Target Other', out.get_text())
        self.assertIn('Still here', out.get_text())
        self.assertEqual(len(list(out.annots())), 1)

    def test_redaction_mismatch_rolls_back_original_page(self):
        p = self.page
        p.insert_text((20, 30), 'Duplicate')
        rect = p.search_for('Duplicate')[0]
        p.insert_link(dict(kind=pdf.LINK_URI, uri='https://example.org', **{'from': rect}))
        original = block('a', rect, 'Duplicate', '重复')
        out = self.run_render([original, dict(original, id='b')])[0]
        self.assertEqual(self.report['rendered'], [])
        self.assertEqual(set(self.report['skipped']), {'a', 'b'})
        self.assertEqual(out.get_text().strip(), 'Duplicate')
        self.assertEqual(out.get_links()[0]['uri'], 'https://example.org')
