import json
from pathlib import Path
import tempfile
import unittest

import pymupdf as fitz

from analyze import analyze, _bad


def image():
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 80), False)
    pix.clear_with(140)
    return pix.tobytes('png')


class AnalyzeTests(unittest.TestCase):
    def setUp(self):
        self.doc = fitz.open()
        self.addCleanup(self.doc.close)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def page(self):
        return self.doc.new_page(width=300, height=400)

    def extract(self):
        data = analyze(self.doc, self.work)
        json.dumps(data, allow_nan=False)
        self.assertEqual(data['warnings'], [])
        review = {b['id'] for b in data['blocks'] if b['action'] == 'review'}
        links = [ident for r in data['regions'] for ident in r['block_ids']]
        self.assertCountEqual(review, links)
        for b in data['blocks']:
            self.assertEqual(set(b), {'id', 'page', 'text', 'bbox', 'color', 'rotate', 'size', 'bold', 'role', 'action'})
            self.assertFalse(fitz.Rect(b['bbox']).is_empty)
        for r in data['regions']:
            pix = fitz.Pixmap(str(self.work / r['image']))
            self.assertLessEqual(max(pix.width, pix.height), 2200)
        return data['blocks'], data['regions']

    def test_headings_columns_authors_and_references(self):
        p = self.page()
        p.insert_text((30, 48), 'Study of two groups', fontsize=18, fontname='hebo')
        p.insert_text((30, 70), 'John Doe, Jane Doe', fontsize=9)
        p.insert_text((30, 90), 'Methods', fontsize=13, fontname='hebo')
        p.insert_text((30, 102), 'Study design', fontsize=10, fontname='hebo')
        p.insert_text((20, 125), 'The left column.\nA second line.', fontsize=10)
        p.insert_text((170, 125), 'The right column.\nA second line.', fontsize=10)
        p.insert_text((30, 240), 'References', fontsize=11, fontname='hebo')
        p.insert_text((30, 255), '1. Walker. Test study.', fontsize=9)
        self.page().insert_text((20, 60), '2. More references.')
        blocks, regions = self.extract()
        self.assertFalse(regions)
        self.assertEqual([b['text'] for b in blocks if b['role'] == 'heading'],
                         ['Study of two groups', 'Methods', 'Study design', 'References'])
        self.assertEqual(blocks[1]['role'], 'author')
        self.assertTrue(all(b['action'] == 'keep' for b in blocks[-2:]))
        body = [b for b in blocks if b['role'] == 'body']
        self.assertEqual(len(body), 2)
        self.assertTrue(all(b['bbox'][2] - b['bbox'][0] < 150 for b in body))

    def test_styles_superscript_and_rotation(self):
        p = self.page()
        p.insert_text((20, 80), 'Results ', fontsize=10, fontname='hebo')
        x = 20 + fitz.get_text_length('Results ', fontname='hebo', fontsize=10)
        p.insert_text((x, 80), 'were positive.', fontsize=10)
        x += fitz.get_text_length('were positive.', fontsize=10)
        p.insert_text((x, 76), '1,2', fontsize=6)
        p.insert_text((240, 240), 'Vertical', fontsize=10, rotate=90, color=(1, 0, 0))
        blocks, regions = self.extract()
        self.assertEqual(blocks[0]['text'], '**Results** were positive.^1,2^')
        self.assertEqual(blocks[1]['rotate'], 90)
        self.assertEqual(blocks[1]['color'], 0xff0000)
        self.assertFalse(regions)

    def test_cells_and_math(self):
        p = self.page()
        for y, labels in [(120, ['Age', 'Mean', 'Total']), (135, ['Adult', '32', '197'])]:
            for x, text in zip([30, 110, 190], labels):
                p.insert_text((x, y), text, fontsize=10)
        p.insert_text((45, 190), 'E = mc2')
        p.insert_text((40, 260), 'from 12% (n=100) to 15% (n=200)')
        blocks, _ = self.extract()
        self.assertEqual(sum(b['role'] == 'table' for b in blocks), 6)
        self.assertTrue(all(b['action'] == 'keep' for b in blocks[4:7]))
        self.assertEqual(blocks[-1]['action'], 'translate')

    def test_scans_hidden_layer_and_page_number(self):
        for i in range(3):
            p = self.page()
            p.insert_image(p.rect, stream=image())
            if i == 1:
                p.insert_text((20, 100), 'OCR layer', render_mode=3)
            if i == 2:
                p.insert_text((130, 390), '42', fontsize=7)
                p.insert_text((15, 20), 'Journal running header', fontsize=8)
        blocks, regions = self.extract()
        self.assertEqual([r['full_page'] for r in regions], [True]*3)
        self.assertEqual(regions[1]['block_ids'], [blocks[0]['id']])
        self.assertEqual(blocks[-1]['action'], 'keep')

    def test_readable_background_and_blank_page(self):
        p = self.page()
        p.insert_image(p.rect, stream=image())
        p.insert_text((20, 50), 'This is readable body text.\n' * 12, fontsize=10)
        self.page()
        blocks, regions = self.extract()
        self.assertTrue(blocks)
        self.assertFalse(regions)

    def test_local_image_dedup_and_rotated_page(self):
        p = self.page()
        p.insert_text((20, 55), 'Ordinary body text.')
        for _ in range(2):
            p.insert_image((50, 120, 230, 200), stream=image(), keep_proportion=False)
        p.set_rotation(90)
        blocks, regions = self.extract()
        self.assertEqual(len(regions), 1)
        r = regions[0]
        self.assertFalse(r['block_ids'] or r['full_page'])
        self.assertTrue((fitz.Rect(blocks[0]['bbox']) & fitz.Rect(r['bbox'])).is_empty)
        pix = fitz.Pixmap(str(self.work / r['image']))
        self.assertGreater(pix.width, pix.height)
        self.assertEqual(pix.pixel(pix.width // 2, pix.height // 2), (140, 140, 140))

    def test_fragmented_figure_and_outlined_glyphs(self):
        p = self.page()
        p.insert_text((20, 45), 'Ordinary body text.')
        p.draw_rect((20, 80, 250, 180))
        p.insert_text((30, 100), '<Fig')
        p.insert_text((30, 125), 'ure>')
        p.insert_text((20, 200), 'Figure 1: A graph')
        for n in range(10):
            p.draw_rect((30+n*7, 250, 35+n*7, 258), fill=(0, 0, 0))
        blocks, regions = self.extract()
        self.assertEqual(len(regions), 2)
        self.assertEqual(regions[0]['reason'], 'vector_figure')
        self.assertTrue(regions[0]['block_ids'])
        self.assertEqual(regions[1]['reason'], 'vector_text')
        self.assertEqual(blocks[-1]['role'], 'caption')
        self.assertEqual(blocks[-1]['action'], 'translate')

    def test_suspect_encoding(self):
        self.assertTrue(all(_bad(t) for t in ['x\ue045', 'x\ufffd', '\U000f0001', '□□', '\x03']))
        p = self.page()
        p.insert_text((25, 60), 'Clear text')
        p.insert_text((25, 120), '(cid:42)')
        blocks, regions = self.extract()
        self.assertEqual(regions[0]['block_ids'], [blocks[1]['id']])
        self.assertEqual(blocks[0]['action'], 'translate')
        self.assertFalse(regions[0]['full_page'])
