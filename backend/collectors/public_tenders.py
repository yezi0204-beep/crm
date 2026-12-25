"""公开采购公告。检索范围限定为官方公告，命中结果仍需人工核实。"""
import logging
import os
from functools import lru_cache
from time import monotonic
import re
from datetime import date, timedelta
from html import unescape
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit

import requests

from collectors import BaseCollector, CollectedItem, register_collector
from utils.cleaner import clean_html, is_result_announcement

TOPICS = {
    '遥感': ['遥感', '卫星影像', '卫星数据', '高光谱'],
    '军队信息化': ['军队信息化', '部队信息化', '信息化建设', '信息系统建设'],
    '智能体': ['智能体', '多智能体', 'AI Agent'],
    '模拟训练': ['模拟训练', '训练模拟', '模拟器训练', '虚拟训练'],
    'AFSIM仿真': ['AFSIM'],
    '仿真类': ['仿真', '建模与仿真', '数字孪生', '半实物仿真'],
    '林业信息化': ['林业信息化', '智慧林业', '林草信息化', '林草一张图', '森林资源监测'],
    '农业信息化': ['农业信息化', '智慧农业', '数字农业', '农业物联网', '农情监测'],
}
SITES = {
    'www.ccgp.gov.cn': '中国政府采购网',
    'www.plap.mil.cn': '军队采购网',
    'www.mof.gov.cn': '财政部',
    'www.moa.gov.cn': '农业农村部',
    'www.forestry.gov.cn': '国家林草局',
    'www.ggzy.gov.cn': '全国公共资源交易平台',
}


# 顺序即分类优先级。正式招标标题中提到预算时不作为预算公开。
STAGE_WORDS = {
    '其他': ('中标', '成交', '结果公告', '终止', '取消', '废标', '暂停', '流标', '中止', '合同公告',
           '公开招标公告', '竞争性磋商公告', '询价公告', '采购结果', '结果公示', '合同公示'),
    '需求征集': ('需求征集', '需求调查', '需求公示', '需求公告', '需求征求意见', '需求公开', '需求意见征集', '需求征询',
             '征求意见公告', '市场调研', '方案征集', '需求意向征询'),
    '采购意向': ('采购意向', '采购计划公示', '采购计划公开'),
    '预算公开': ('预算公开', '公开预算', '部门预算', '单位预算', '项目预算公示', '预算草案'),
}
EARLY = tuple(stage for stage in STAGE_WORDS if stage != '其他')
SEARCH_WORDS = {
    '采购意向': '采购意向 OR 采购计划公示',
    '需求征集': '需求征集 OR 需求公示 OR 采购需求调查 OR 市场调研 OR 征求意见公告',
    '预算公开': '预算公开 OR 部门预算 OR 单位预算',
}


def notice_stage(title):
    return next((stage for stage, words in STAGE_WORDS.items()
                 if any(word in (title or '') for word in words)), '其他')


def stage_filter(stage):
    """在分页前按标题分类，历史情报无需回填。"""
    clauses, args = [], []
    for label, words in STAGE_WORDS.items():
        clauses.append('WHEN (' + ' OR '.join(['ri.title LIKE ?'] * len(words)) + ') THEN ?')
        args.extend(['%' + word + '%' for word in words] + [label])
    return ' AND (CASE ' + ' '.join(clauses) + ' ELSE NULL END) = ?', args + [stage]


def query_words(stage):
    return SEARCH_WORDS.get(stage, '采购意向 OR 需求征集 OR 需求公示 OR 预算公开 OR 部门预算 OR 采购公告 OR 招标公告')


def search_links(topic):
    term = TOPICS[topic][0]
    military = '信息化' if topic == '军队信息化' else term
    return {
        '中国政府采购网': 'https://search.ccgp.gov.cn/bxsearch?searchtype=1&page_index=1'
                      '&bidSort=0&pinMu=0&bidType=0&kw=' + quote(term),
        '军队采购网': 'https://www.plap.mil.cn/freecms/site/juncai/index.html',
        '军队采购网索引': 'https://cn.bing.com/search?q=' + quote('site:plap.mil.cn ' + military + ' 采购'),
        '全国公共资源交易平台': 'https://www.ggzy.gov.cn/',
    }


def official_url(raw):
    try:
        parsed = urlsplit(unescape(raw.strip()))
    except ValueError:
        return ''
    if parsed.scheme not in ('http', 'https') or parsed.netloc not in SITES:
        return ''
    if not parsed.path.endswith(('.html', '.htm')) or '\\' in parsed.path:
        return ''
    return parsed._replace(scheme='https', fragment='').geturl()


def past_deadline(text):
    # 仅判断正文明确标注且只有一个截止日的情况。当天仍交由人工核实。
    dates = set(re.findall(
        r'(?:投标截止时间|响应文件提交截止时间|提交投标文件截止时间|报价截止时间)'
        r'[：:\s]*(20\d\d)[年./-](\d{1,2})[月./-](\d{1,2})', text))
    if len(dates) != 1:
        return False
    try:
        return date(*map(int, dates.pop())) < date.today()
    except ValueError:
        return False


@lru_cache(maxsize=16)
def indexed_notices(topic, window, stage=''):
    """仅在配置专用密钥后启用，每个专题每十分钟复用一次结果。"""
    response = requests.post(
        'https://api.tavily.com/search',
        headers={'Authorization': 'Bearer ' + os.environ['CRM_TENDER_TAVILY_KEY']},
        json={'query': '(' + ' OR '.join(TOPICS[topic]) + ') (' + query_words(stage) + ')',
              'include_domains': list(SITES), 'max_results': 20, 'time_range': 'month'},
        timeout=15, allow_redirects=False)
    response.raise_for_status()
    return [{'title': r.get('title') or '', 'url': r.get('url') or '',
             'snippet': (r.get('content') or '')[:300]} for r in response.json()['results']]


def matches(topic, title, url, evidence=''):
    if is_result_announcement(title) or re.search('终止|取消|暂停|流标|废标|中止', title):
        return False
    early = notice_stage(title) in EARLY
    if not early and not re.search('采购|招标|公告|询价|征集|磋商|谈判|需求|公示|竞价', title):
        return False
    if early:
        title += ' ' + evidence
    if topic == '军队信息化':
        if not ('www.plap.mil.cn' == urlsplit(url).hostname or re.search('军队|部队|军用|某部', title)):
            return False
        return '信息化' in title or '信息系统' in title
    return any(word.lower() in title.lower() for word in TOPICS[topic])


class NoticeLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.href = ''
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.href = dict(attrs).get('href')
            self.parts = []

    def handle_data(self, data):
        if self.href:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self.href:
            self.links.append(dict(url=urljoin('https://search.ccgp.gov.cn/', self.href),
                                   title=''.join(self.parts).strip()))
            self.href = ''


def read_page(url):
    response = requests.get(url, timeout=10, allow_redirects=False)
    if response.status_code != 200:
        raise ValueError('HTTP %s' % response.status_code)
    response.encoding = response.apparent_encoding or 'utf-8'
    if re.search(r'<title[^>]*>[^<]*(频繁访问|验证码|安全验证|访问受限|登录)', response.text):
        raise ValueError('访问受限')
    return response.text


class PublicTenders(BaseCollector):
    name = 'public_tenders'
    label = '公开采购专题'

    def collect(self, stage=''):
        from routes.leads import _search_web
        topic = self.keywords
        if stage and stage not in EARLY:
            raise ValueError('未知采购阶段')
        if topic not in TOPICS:
            raise ValueError('请选择公开采购专题')
        self.warnings = []
        rows = []
        try:
            parser = NoticeLinks()
            parser.feed(read_page(search_links(topic)['中国政府采购网']))
            rows.extend(parser.links)
            if not any(official_url(row['url']) for row in rows):
                self.warnings.append('政府采购网未返回可解析公告，请核对原站。')
        except (requests.RequestException, ValueError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else '连接失败'
            self.warnings.append('政府采购网%s，请通过原站核对。' % reason)

        domains = ('plap.mil.cn', 'ccgp.gov.cn', 'ggzy.gov.cn')
        if os.getenv('CRM_TENDER_TAVILY_KEY'):
            try:
                extra = indexed_notices(topic, int(monotonic() // 600), stage)
                if extra:
                    rows.extend(extra)
                    domains = ()
            except (requests.RequestException, ValueError, KeyError, TypeError):
                self.warnings.append('专用检索服务不可用，已改用公开索引。')
        for domain in domains:
            terms = TOPICS[topic]
            if topic == '军队信息化' and domain == 'plap.mil.cn':
                terms = ['信息化', '信息系统']
            query = 'site:%s (%s) (%s)' % (domain, ' OR '.join(terms), query_words(stage))
            hits = _search_web(query, max_results=20)
            if not any(official_url(hit['url']) for hit in hits):
                self.warnings.append('%s 索引未返回可用官方链接。' % domain)
            rows.extend(hits)

        if domains and stage in ('', '预算公开'):
            query = '(site:mof.gov.cn OR site:moa.gov.cn OR site:forestry.gov.cn) (%s) (%s)' % (
                ' OR '.join(TOPICS[topic]), SEARCH_WORDS['预算公开'])
            rows.extend(_search_web(query, max_results=20))

        items = {}
        for row in rows:
            url = official_url(row['url'])
            title = unescape(row['title']).strip()
            if stage and notice_stage(title) != stage:
                continue
            if not url or url in items or not matches(topic, title, url, row.get('snippet') or ''):
                continue
            # 中国政府采购网的原文路径含发布日期，其他来源不能据此推断。
            published = ''
            stamp = re.search(r'/t(\d{4})(\d{2})(\d{2})_', urlsplit(url).path)
            if stamp and urlsplit(url).hostname == 'www.ccgp.gov.cn':
                try:
                    day = date(*map(int, stamp.groups()))
                except ValueError:
                    continue
                if not date.today() - timedelta(days=90) <= day <= date.today():
                    continue
                published = day.isoformat()
            else:
                year = re.search(r'/(20\d\d)/', urlsplit(url).path)
                if year and int(year[1]) < (date.today() - timedelta(days=90)).year:
                    continue
            items[url] = CollectedItem(url=url, title=title, snippet=row.get('snippet', ''),
                                       publish_date=published)
        if self.warnings:
            logging.getLogger(__name__).warning('%s %s', topic, ' '.join(self.warnings))
        return sorted(items.values(), key=lambda item: notice_stage(item.title) not in EARLY)[:20]

    def fetch_detail(self, item):
        if self.keywords not in TOPICS or not official_url(item.url):
            return item
        try:
            body = clean_html(read_page(official_url(item.url)))
            # 动态公告可能只返回导航框架，HTTP 200 不代表已取得正文。
            terms = TOPICS[self.keywords] if self.keywords != '军队信息化' else ['信息化', '信息系统']
            if not any(term.lower() in body.lower() for term in terms) or past_deadline(body):
                return item
            if not re.search('访问频繁|频繁访问|请完成验证|请先登录|人机验证', body):
                item.content = body
                item.snippet = item.snippet or body[:300]
        except (requests.RequestException, ValueError):
            logging.getLogger(__name__).warning('公告正文不可用 %s', item.url)
        return item


register_collector(PublicTenders.name, PublicTenders)
