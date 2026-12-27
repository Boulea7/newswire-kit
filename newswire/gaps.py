"""A second route to consequential events the first two indices did not include."""
from __future__ import annotations

from collections import Counter, defaultdict, deque
import re

from . import beats, desk_index, priority, model
from .ledger import compact

_RULE = re.IGNORECASE | re.ASCII
_PART = re.compile(
    r"顯示卡|顯示咭|固態|記憶體|顯存|主機板|处理器|电源|顯卡|板卡|内存条|网卡|散热器|"
    r"グラフィックスカード|메모리|그래픽카드|그래픽 카드|"
    r"\b(?:[A-Z]\d00[EMX]?|ARC [AB]\d{3}|(?:LP|G)?DDR\d|HBM\d|[LRU]?DIMM|(?:RTX|GTX|RX) ?\d{4})",_RULE)
_READY = re.compile(
    r"开售|在售|上架|上市|首发|发布|定价|解禁|现货|复产|补货|零售|发售|到货|铺货|出货|"
    r"販售|発売|販売|入荷|출시|lieferbar|verfügbar|angekündigt|"
    r"\b(?:available|launch\w*|relaunch\w*|reintroduc\w*|listed|listing|returns? to (?:retail|stores|shelves|stock)|restock\w*|"
    r"releases?|unveil\w*|announce\w*|retail\w*|msrp|in stock)\b",_RULE)
_CHANGE = re.compile(
    r"延后|延期|推迟|暂停|紧缺|短缺|减供|断货|缺货|缩减|涨价|降价|调价|涨幅|跌幅|出货量|"
    r"去库存|回售|转售|库存积压|扩产|转产|减产|停产|上调|下调|合约价|惜售|砍单|値上げ|値下げ|生産終了|"
    r"공급|양산|감산|\b(?:shortages?|sold out|delays?|delayed|suspend\w*|hikes?|cuts?|tariffs?|"
    r"ramps?|oversupply|raising|raised|allocation\w*|slashed|reroute\w*)\b",_RULE)
_BREAK = re.compile(
    r"损坏|烧毁|烧熔|熔化|黑屏|花屏|掉盘|失效|断连|崩溃|宕机|无法启动|补丁撤回|回滚|缺陷|过热|"
    r"暴毙|烧损|无法识别|误删|丢失数据|不具合|故障|リコール|수리|리콜|"
    r"\b(?:recall\w*|failures?|melt\w*|overheat\w*|bricked|outages?|rollback|crash\w*|defects?|"
    r"corrupt\w*|withdraw\w*|pulls? (?:update|patch)|regression\w*)\b",_RULE)
_CONTRACT = re.compile(
    r"额度|限额|配额|限流|下线|停售|撤回|弃用|中止|取消|停止支持|退款|收费|仅限|恢复服务|切换默认|资源包|涨价|降价|"
    r"\b(?:deprecat\w*|sunset\w*|quotas?|rate limits?|pricing|fees?|refunds?|retires?|retirement|"
    r"shut(?:s|ting)? down|suspends?|downtime|discontinu\w*)\b",_RULE)
_ROLL = re.compile(
    r"开放下载|开放权重|正式上线|公开测试|开源|开放申请|发布|实测|"
    r"\b(?:open weights?|open source\w*|general availability|rolls? out|releases?|launche[sd])\b",_RULE)
_DEVICE = re.compile(
    r"手机|平板|笔记本|游戏本|笔电|一体机|掌机|支架|转接线|扩展坞|整机|迷你主机|耳机|音箱|"
    r"\b(?:smartphones?|phones?|laptops?|notebooks?|tablets?|brackets?|earbuds?|smartwatches?|"
    r"handhelds?|televisions?|android|iphone|pixel|smart tv)\b",_RULE)
_DISCOUNT = re.compile(r"神价|优惠券|折扣码|秒杀|补贴后|包邮|离手价|立减|限时购|"
                       r"\b(?:deal|save|coupon|discount|voucher|black friday|price cut)\b",_RULE)
_FIRST = re.compile(r"芯片|系統|記憶體|半導體|内存|硬盘|显卡|显存|製程|半导体|图形|晶圆|闪存|存储")
_LOOKBACK = re.compile(r"回顾|回憶|回忆|当年|多年前|曾经|往年|(?:在|自) *20[0-9]{2} *年.{0,40}(?:上市|发布|发售)|"
                       r"\b(?:retrospective|looking back|years? ago|launched in 20[0-9]{2})\b",_RULE)
_PRESS = re.compile(r"^\s*(?:\((?:pr|press release)\)|\[pr\]|press release\b|新闻稿|厂商稿)",_RULE)
_METRIC = re.compile(r"\b(?:recall(?:@|\s+at\b)|precision[- ]recall|rerank\w*|retrieval|linear regression|"
                     r"logistic regression|regression (?:suite|tests?|benchmark))|召回率|回归测试",_RULE)
_SERVICE = re.compile(r"宕机|中断|不可用|数据丢失|误删|"
                      r"\b(?:service outage|unavailable|data loss|silently delet\w*|delet\w* (?:my|all|the entire))\b",_RULE)
_VERSION = re.compile(r"(?:\d+\.)+\d+|候选版|公测版|\b(?:stable|beta|rc)\b",_RULE)
_CLOUD = re.compile(r"云存储|存储和计算|存储与计算|存储空间|分布式存储|对象存储|"
                    r"\b(?:cloud|object|distributed) storage\b",_RULE)
_CHIP = re.compile(r"芯片|加速器|晶圆|(?:^|[^0-9])\d+\s*(?:nm|纳米)|"
                   r"\b(?:accelerators?|chips?|silicon|wafer|process node)\b",_RULE)
_MADE = re.compile(r"设计出|流片|投片|量产|试产|代工|"
                   r"\b(?:designed|fabricated|taped?[- ]out|tapeout|manufactured|mass production)\b",_RULE)


def reason(row, passages):
    """Route by action and subject. Do not treat a title as supporting the details."""
    title = desk_index._norm(row["title"])
    text = title+" "+" ".join(s for _,s in passages)[:480]
    primary = row["origin"]=="primary"
    if row["origin"]=="aggregator":
        return None
    if row["desk"]=="ai":
        if _SERVICE.search(title) or (_BREAK.search(title) and not _METRIC.search(title)):
            return "incident_lead" if row["origin"]=="community" else "disruption"
        if _CONTRACT.search(title):
            return "terms_lead" if row["origin"]=="community" else "terms"
        if primary and _CONTRACT.search(text):
            return "conditions"
        if _ROLL.search(title) and (primary or (row["origin"]=="report" and
                                                priority.AI.search(title) and _VERSION.search(title))):
            return "release"
        return None
    if _CLOUD.search(title):
        return None
    if _CHIP.search(title) and _MADE.search(title) and not _LOOKBACK.search(title):
        return "manufacturing"
    if not (_PART.search(title) or priority.HARDWARE.search(title) or _FIRST.search(title)):
        return None
    if desk_index._EXIT.search(title) or _BREAK.search(title):
        return "failure"
    if _DISCOUNT.search(title) or beats.offer(title):
        return None
    if _CHANGE.search(title):
        return "supply"
    if _DEVICE.search(title) or _LOOKBACK.search(title):
        return None
    offer = _READY.search(title) or (primary and _READY.search(text))
    if offer and (primary or desk_index._MARKET.search(text) or re.search(r'\d{3}',title)):
        return "press" if _PRESS.search(title) else "availability"
    if primary and (_CHANGE.search(text) or _BREAK.search(text)):
        return "conditions"
    return None


def build(shelf, *, budget=2400, previous=False):
    if type(budget) is not int or not 200 <= budget <= 16000:
        raise ValueError("gap budget must be between 200 and 16000 bytes")
    choices=defaultdict(list)
    counts=Counter()
    keys=[k for k in shelf.visible if k not in shelf.base]
    def identity(k):
        r=shelf.rows[k]
        second=model.parse_time(r["published"]).replace(microsecond=0)
        return (r.get("url") or k,desk_index._literal(r["title"]),second)
    shown={identity(k) for k in shelf.base}
    preferred={}
    for k in keys:
        r=shelf.rows[k]
        lane=shelf.audit[k]["lane"]
        if lane!="today" and not (previous and lane=="previous"):
            counts["outside"]+=1
            continue
        why=reason(r,shelf._passages(k))
        if why is None:
            counts["skip"]+=1
            continue
        unique=identity(k)
        if unique in shown:
            counts["duplicate"]+=1
            continue
        score=(r["origin"]!="primary",r["origin"]=="community",
               -sum(len(t)for _,t in shelf._passages(k)),k)
        if unique in preferred:
            counts["duplicate"]+=1
            if preferred[unique][0]<=score:
                continue
        preferred[unique]=(score,why,k)
    for _,why,k in preferred.values():
        r=shelf.rows[k]
        choices[why].append((shelf.audit[k]["lane"]!="today",r["origin"]!="primary",
                             -model.parse_time(r["published"]).timestamp(),k))
    queues={}
    for why,items in choices.items():
        seen=Counter()
        ranked=[]
        for old,media,when,key in sorted(items):
            family=shelf.rows[key]["family"]
            ranked.append((old,seen[family],media,when,key))
            seen[family]+=1
        queues[why]=deque(k for *_,k in sorted(ranked))
    displayed=[]
    size=2
    while any(queues.values()):
        for why in sorted(queues):
            if not queues[why]:
                continue
            key=queues[why].popleft()
            item=[why,*shelf._title(key)]
            cost=len(compact(item).encode())+int(bool(displayed))
            if size+cost>budget:
                counts["overflow"]+=1
                continue
            size+=cost
            displayed.append(item)
            counts["displayed"]+=1
    if sum(counts.values())!=len(keys):
        raise ValueError("unaccounted title")
    return dict(batch=shelf.batch,eligible_pool=len(keys),counts=dict(counts),
                row_bytes=size,rows=displayed)
