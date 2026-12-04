"""tools/crawl.py の、updates.tsv に行を足す処理の試験（標準ライブラリの unittest）。

  python3 -m unittest discover -s tools -p 'test_*.py'

町のサイトには取りに行かない。巡回全体の試験は、取得・PDF の読み取り・検算を差し替え、
試しのフォルダにある population.json・sources.tsv・updates.tsv で動かす。
"""
import contextlib
import io
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import crawl  # noqa: E402

HEAD = 'date\ttext\turl\n'
OLD_ROWS = '2026-12-03\t令和8年10月末の人口を追加しました。\t\n'


class UpdateTextTest(unittest.TestCase):
    def test_one_month(self):
        self.assertEqual(crawl.update_text(['2026-11']), '令和8年11月末の人口を追加しました。')

    def test_months_old_first(self):
        self.assertEqual(crawl.update_text(['2026-11', '2026-10']),
                         '令和8年10月末と令和8年11月末の人口を追加しました。')

    def test_same_form_as_screen(self):
        # 画面の時点の書き方（index.html の jp()：'令和' + (y - 2018) + '年' + m + '月末'）と同じ字
        self.assertEqual(crawl.update_text(['2027-01']), '令和9年1月末の人口を追加しました。')


class AddRowTest(unittest.TestCase):
    def test_insert_below_header(self):
        got = crawl.add_update_row(HEAD + OLD_ROWS, ['2026-11'])
        self.assertEqual(got, HEAD + '\t令和8年11月末の人口を追加しました。\t\n' + OLD_ROWS)

    def test_header_only(self):
        got = crawl.add_update_row(HEAD, ['2026-11'])
        self.assertEqual(got, HEAD + '\t令和8年11月末の人口を追加しました。\t\n')

    def test_same_text_is_not_added(self):
        self.assertIsNone(crawl.add_update_row(HEAD + OLD_ROWS, ['2026-10']))
        self.assertIsNone(crawl.add_update_row(HEAD + '\t令和8年10月末の人口を追加しました。\t\n', ['2026-10']))

    def test_bad_header(self):
        with self.assertRaises(crawl.Failure):
            crawl.add_update_row('date,text,url\n', ['2026-11'])


class CrawlTest(unittest.TestCase):
    """巡回全体：新しい月があれば行を足し、無ければ足さず、検算が合わなければ元に戻す"""

    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp())
        (self.d / 'data').mkdir()
        names = ['日野', '東桜谷']
        pop = {'months': ['2026-10'], 'labels': ['R8.10'], 'missing': {},
               'districts': [{'name': n, 'hh': [1], 'm': [1], 'f': [1], 't': [2]} for n in names],
               'total': {'hh': [2], 'm': [2], 'f': [2], 't': [4]}}
        (self.d / 'data/population.json').write_text(json.dumps(pop, ensure_ascii=False), encoding='utf-8')
        url = crawl.urllib.parse.urljoin(crawl.PAGE, 'R8.10.pdf')
        data = self.pdf(url)
        (self.d / 'data/sources.tsv').write_text(
            'month\ttitle\turl\tbytes\tsha256\tretrieved\n'
            f'2026-10\t人口情報 令和8年10月末現在\t{url}\t{len(data)}\t{crawl.hashlib.sha256(data).hexdigest()}\t2026-11-20\n',
            encoding='utf-8')
        (self.d / 'updates.tsv').write_text(HEAD + OLD_ROWS, encoding='utf-8')
        self.saved = (crawl.ROOT, crawl.fetch, crawl.extract, crawl.subprocess.run)
        crawl.ROOT = self.d
        self.build_ok = True

    def tearDown(self):
        crawl.ROOT, crawl.fetch, crawl.extract, crawl.subprocess.run = self.saved
        shutil.rmtree(self.d)

    @staticmethod
    def pdf(url):
        return ('PDF ' + url).encode('utf-8')

    def run_crawl(self, months):
        """町のページに、台帳にある令和8年10月末と、months（台帳に無い月）が載っているとして巡回する"""
        months = ['2026-10'] + months
        blocks = ''.join(
            f'<div class="mol_attachfileblock"><p class="mol_attachfileblock_title">令和{int(m[:4]) - 2018}年{int(m[5:])}月末現在</p>'
            f'<a href="R{int(m[:4]) - 2018}.{int(m[5:])}.pdf">PDF</a></div>' for m in months)

        def fake_fetch(url):
            if url == crawl.PAGE:
                return blocks.encode('utf-8')
            return self.pdf(url)

        def fake_extract(data, names, url):
            f = crawl.RE_FILE.search(url)
            return crawl.to_month(*f.groups()), {k: [1, 1, 1, 2] for k in names + ['total']}

        def fake_run(*a, **k):
            return subprocess.CompletedProcess(a, 0 if self.build_ok else 1, 'build', '')

        crawl.fetch, crawl.extract, crawl.subprocess.run = fake_fetch, fake_extract, fake_run
        with contextlib.redirect_stdout(io.StringIO()):
            return crawl.crawl()

    def updates(self):
        return (self.d / 'updates.tsv').read_text(encoding='utf-8')

    def test_new_months_add_one_row(self):
        rep = self.run_crawl(['2026-11', '2026-12'])
        self.assertTrue(rep['changed'])
        self.assertEqual(rep['update_row'], '令和8年11月末と令和8年12月末の人口を追加しました。')
        self.assertEqual(self.updates(), HEAD + '\t令和8年11月末と令和8年12月末の人口を追加しました。\t\n' + OLD_ROWS)
        self.assertIn('## 更新情報の行（updates.tsv）', crawl.render(rep))

    def test_no_new_month_adds_nothing(self):
        rep = self.run_crawl([])
        self.assertFalse(rep['changed'])
        self.assertEqual(self.updates(), HEAD + OLD_ROWS)

    def test_build_failure_restores_updates(self):
        self.build_ok = False
        with self.assertRaises(crawl.Failure):
            self.run_crawl(['2026-11'])
        self.assertEqual(self.updates(), HEAD + OLD_ROWS)
        self.assertFalse((self.d / 'sources/2026-11.pdf').exists())


if __name__ == '__main__':
    unittest.main()
