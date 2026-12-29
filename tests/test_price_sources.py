"""Local triage cannot certify any price, person, offer or shop."""
import json
import unittest
from unittest.mock import patch

from newswire.price_sources import classify, group


class Routes(unittest.TestCase):
    def test_storefronts(self):
        urls = ['item.jd.com/22.html', 'item.m.jd.com/product/22.html', 'item.taobao.com/item.htm?id=22',
                'detail.tmall.com/item.htm?id=22', 'mobile.yangkeduo.com/goods.html?goods_id=22',
                'haohuo.jinritemai.com/views/product/detail?id=22',
                'haohuo.jinritemai.com/views/product/item2?id=22']
        with patch('socket.socket', side_effect=AssertionError):
            report = group(['https://' + url for url in urls])
        self.assertEqual(report['lines'], 7)
        self.assertEqual(report['platforms_without_product_link'], [])
        self.assertEqual(len(report['groups']), 5)
        self.assertEqual(report['verified_checkouts'], 0)
        self.assertEqual(report['by_basis'], dict(product_lead=7))

    def test_no_private_input_in_results(self):
        needle = 'example_private_92'
        urls = ['https://user:' + needle + '@item.jd.com/123.html', 'https://item.jd.com/123.html?' + needle,
                'https://rmperday.com/deals?q=' + needle, needle, 'https://invalid.example/' + needle]
        report = group(urls)
        self.assertNotIn(needle, json.dumps(report))
        self.assertEqual(len(report['platforms_without_product_link']), 5)
        self.assertEqual(report['by_basis'], {'unknown': 4, 'display': 1})
        self.assertTrue(all('lines' not in r for r in group(urls, True)['groups']))

    def test_uncertain_links(self):
        for url in ['http://item.jd.com/3.html', 'https://sub.item.jd.com/3.html',
                    'https://item.jd.com.example/3.html', 'https://item.jd.com./3.html',
                    'https://item.jd.com:443/3.html', 'https://item.jd.com/3.html#sku',
                    'https://item.jd.com/3.html\n', 'https://item.jd.com/3.html?u=x',
                    'https://item.jd.com/%2e%2e/3.html', 'https://item.jd.com/../3.html',
                    'https://item.jd.com/', 'https://item.taobao.com/item.htm',
                    'https://item.taobao.com/item.htm?id=2&id=2', 'https://mobile.yangkeduo.com/goods.html?id=1',
                    'https://www.douyin.com/video/1', 'https://op.jinritemai.com/docs', None, '']:
            self.assertEqual(classify(url)[1], 'unknown', url)
        with self.assertRaises(ValueError):
            group([''] * 10001)

    def test_skip_and_distinguish(self):
        self.assertEqual(classify('https://www.aistest.cn/')[1], 'estimate')
        self.assertEqual(classify('https://gpuprice.cn/developers')[1], 'compute_service')
        urls = ['https://vramglass.com/zh/index', 'https://yjjy.club/gpu',
                'https://diannaobaojia.com/news/', 'https://baojia.xinde8.com/news/',
                'https://www.jinyingpc.com/index/gcard', 'https://www.jinyingpc.com/index/pathway']
        self.assertEqual(len({classify(url)[0] for url in urls}), 3)
        self.assertEqual(group(urls)['by_basis']['reprint'], 2)

    def test_tools_and_missing_stores(self):
        lines = ['www.chinaflashmarket.com/price/ddrchannel','www.chinaflashmarket.com/price/ssdchannel',
                 'compare.fenxianglife.com/p/new.html', 'rmperday.com/deals?q=test', 'cdgpu.cn/market/',
                 'tool.manmanbuy.com/historylowest.aspx', 'cdgpu.cn/gpu-daily/', 'item.jd.com/22.html']
        rep = group(['https://' + url for url in lines])
        self.assertEqual(rep['by_basis']['weekly_usd'], 2)
        self.assertEqual(rep['by_basis']['display'], 2)
        self.assertEqual(rep['platforms_without_product_link'], ['douyin', 'pdd', 'taobao', 'tmall'])
        self.assertEqual(rep['by_basis']['unknown'], 1)
        self.assertEqual(next(g for g in rep['groups'] if g['review'] == 'weekly_memory')['lines'], [1, 2])


if __name__ == '__main__':
    unittest.main()
