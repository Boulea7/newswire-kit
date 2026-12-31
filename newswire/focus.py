"""Prioritize a small first read. Always keep uncertain IDs recoverable in checks."""
from __future__ import annotations

from dataclasses import replace
import re
from unicodedata import normalize

from .priority import ACTION, AI, CONCRETE, HARDWARE, NOISE, grade

# Multiple scripts and abbreviated product names are common in release headlines.
_EXTRA = {
    "hardware": re.compile(
        r"冷排|风扇|散热|显存|主机板|機殼|顯示卡|顯卡|記憶體|處理器|儲存|電源供應|主機板|"
        r"pcパーツ|グラボ|パーツ|冷却|チップ|マザー|그래픽카드|메모리|프로세서|반도체|"
        r"halbleiter|festplatte|grafik(?:chip|treiber)|laufwerk|speicher|kühler|"
        r"(?a:\b(?:fanless|interconnects?|vrms?|psus?|euv|lpddr\w*|atx|sff|u?dimm\w*|"
        r"g?ddr[34567]\w*|ddr\s*[34567]|thermal paste|coolers?|sockets?|osfp|"
        r"pc (?:parts?|builders?)|pcbs?|ram kits?|solid.state|broadcom|foundries|"
        r"power suppl\w+|rdimms?|ecc memory|ecc ram|ssd\w*|chip design|nas drives?)\b)", re.I),
    "ai": re.compile(
        r"智驾|自动驾驶|文本转|文生图|图生|图像编辑|智能驾驶|大语言|编程助手|生图|生成视频|"
        r"世界模型|语音识别|自動運転|生成系|人工知能|생성형|인공지능|"
        r"(?a:\b(?:agentic|agents?|agent SDK|multimodal|coding assistant|"
        r"synthetic data|robotaxis?|autonomous driv\w*|self.driving|artificial intelligence|"
        r"foundation models?|distillation|image generation|audio generation|"
        r"large language|reasoning|speech recognition|ai[- ]powered|ai labs?|"
        r"open weights?|inference|asr|ollama|embeddings?|text.to.video|"
        r"chatgpt|whisper|stable diffusion|midjourney|agent mode|quantization)\b)", re.I),
}
_CHANGE = re.compile(
    r"首次|预览|额度|调价|上调|下调|收费|延迟|召回|断供|现货|披露|批准|换代|"
    r"新增|修复|中断|收紧|下线|禁用|澄清|更正|反驳|预售|陆续|首测|停用|接入|"
    r"(?a:\b(?:opt[ -]out|apologiz\w+|ban\w*|raises?|new rules?|limits?|"
    r"rate cuts?|restrict\w*|files? suit|su(?:e[ds]?|ing)|under investigation|"
    r"suspends?|doubles?|acqui\w+|resumes?|removes?|changes?|fix\w*|discontinues?)\b)", re.I)
_REQUEST = re.compile(
    r"请问|求助|建议增加|希望支持|我的账号|有谁知道|怎么开通|什么时候能|求恢复|"
    r"(?a:\b(?:feature request|please (?:add|fix|allow)|can (?:i|we|you)|is there (?:any|a)|"
    r"would (?:love|like) to|my (?:account|subscription)|anyone (?:else|know)|"
    r"unable to|how (?:do|to|can|would)|need help|looking for|wish list|wishlist)\b)", re.I)
_BARE_AI = re.compile(r"(?a:\bai\b)|人工智能", re.I)
_WRAPPER = re.compile(r"(?:在\s*)?(?:生成式\s*)?(?:ai|人工智能)\s*(?:时代|浪潮|风口|加持|赋能|大潮)", re.I)
_AMBIGUOUS = re.compile(r"(?a:\b(?:api|app|open.source|software|pc|cloud)\b)|客户端|工作站|显卡坞|数据中心|先进封装", re.I)
_PERSONAL = re.compile(
    r"帮我看看|帮忙看下|求配置|自用出|个人闲置|求估价|装机求|有大佬|"
    r"(?a:\b(?:my (?:build|laptop|shopping list|first pc|setup)|any advice|"
    r"wts|wtb|local pickup|price check|suggestions for|should i|need a new|"
    r"trying to|i (?:am|'m|have) (?:having|seeing)|i'm looking for|how do i)\b)"
    r"|^\[[A-Z]{2}-[A-Z]{2}\]", re.I)
_PERIPHERAL = re.compile(
    r"手机|平板|耳机|手环|手表|相机|汽车|穿戴|"
    r"(?a:\b(?:smartphones?|phones?|tablets?|smartwatches?|trackers?|cameras?|"
    r"wearables?|headsets?|fitness bands?|handsets?|earbuds?|battery life)\b)", re.I)
_DIRECT = re.compile(
    r"装机|电脑配件|显存|独显|显卡|主板|硬盘|数据中心|闪存|颗粒|内存条|内存涨|晶圆|产能|供应链|"
    r"(?a:\b(?:gpu|vram|ryzen|pcie|cpu|ddr[45]|nand|dram|gddr\w*|ssd|"
    r"motherboard|pc parts?|laptop|wafer|foundry|semiconductors?|supply)\b)", re.I)
_TECHNIQUE = re.compile(
    r"基准|开源|评测|跑分|消融|量化|蒸馏|微调|数据集|参数量|评估|语料|"
    r"(?a:\b(?:benchmarks?|evaluat(?:e|ing|ion)|compar(?:e|ing|ison)|ablation|"
    r"quants?|quanti[sz](?:e[ds]?|ation|ing)|inference|distill(?:ed|ation)|"
    r"parameters?|datasets?|fine.tuning|self.improvement|weights)\b)", re.I)
_ARTIFACT = re.compile(
    r"开源|开放下载|附源码|代码仓库|技术报告|发布.{1,9}版|"
    r"(?a:\b(?:github\.com|huggingface\.co|arxiv\.org|open.source|source code|"
    r"our (?:new |latest )?(?:model|repository|paper|dataset)|v?\d+\.\d+(?:\.\d+)?)\b)", re.I)


def signals(row):
    """Learn nothing from author identity. Keep secondary evidence distinguishable."""
    title = normalize("NFKC", row["title"])
    lead = normalize("NFKC", row["text"][:240])
    combined = title + " " + lead
    hands_on = _TECHNIQUE.search(combined) and _ARTIFACT.search(combined)
    community = row["origin"] == "community"
    if community and (_PERSONAL.search(combined) or _REQUEST.search(title)):
        return "request"
    if row["desk"] == "hardware":
        if _PERIPHERAL.search(title) and not _DIRECT.search(title):
            return "peripheral"
        if _DIRECT.search(title) and (ACTION.search(title) or _CHANGE.search(title)):
            return "component"
    elif hands_on and (AI.search(combined) or _EXTRA["ai"].search(combined)
                       or re.search(r"(?a:\b(?:models?|quants?)\b)", combined, re.I)):
        return "artifact"
    if community and not (ACTION.search(title) or _CHANGE.search(title) or hands_on):
        return "discussion"
    return "other"


def evaluate(row, families=1):
    """Return a Weight, without upgrading the source's authority or validating a claim."""
    initial = grade(row, families)
    if initial.flag in ("promotional", "test_build"):
        return initial
    title = normalize("NFKC", row["title"])
    lead = normalize("NFKC", row["text"][:240])
    desk = row["desk"]
    anchor = HARDWARE if desk == "hardware" else AI
    extra = _EXTRA[desk]

    def fits(value):
        if desk == "ai":
            value = _WRAPPER.sub(" ", value)
        return bool(anchor.search(value) or extra.search(value))

    signal = signals(row)
    artifact = signal == "artifact"
    main = fits(title) or bool(initial.project) or artifact
    detail = fits(lead)
    primary = row["origin"] == "primary"
    numbers = bool(CONCRETE.search(title))
    action = bool(ACTION.search(title) or _CHANGE.search(title))
    if signal == "request" and not (action and numbers):
        return replace(initial, flag="recheck_request", points=-9)
    # A broad report about another product does not become relevant because
    # it contains a large price or a launch. Keep specialist releases and
    # terse or ambiguous leads in a separate lane for manual spot checks.
    if not main and not detail:
        if primary or _AMBIGUOUS.search(title):
            return replace(initial, flag="adjacent", points=initial.points + (2 if primary else 0))
        return replace(initial, flag="recheck_scope", points=-12)
    points = initial.points
    if initial.flag == "adjacent":
        points += 9 if main else 5
    if action and main:
        points += 3
    if main and (action or numbers) and primary:
        points += 2
    if not main:
        points -= 3
    if signal == "request" or _REQUEST.search(title):
        points -= 5
    if signal == "artifact":
        # A release or benchmark a reader can look up, not an endorsement.
        points += 9 if row["origin"] == "community" else 3
    elif signal == "component":
        points += 2
    elif signal == "peripheral":
        points -= 9
    elif signal == "discussion":
        points -= 2
    if NOISE.search(title):
        points -= 1
    if desk == "ai" and _BARE_AI.search(title) and not fits(_BARE_AI.sub(" ", title)) and not action:
        points -= 3
    return replace(initial, points=points, flag="core" if main else "adjacent")


_POLICY = re.compile(
    r"国补|以旧换新|购新补贴|购置补贴|消费券|数码补[贴助]|焕新补贴|關稅|关税|进口禁令|出口管制|"
    r"(?a:\b(?:tariffs?|trade[- ]ins?|consumer subsidies|export (?:rules?|restrictions?|controls?))\b)",
    re.I)
_BREAKS = re.compile(
    r"不再支持|停止兼容|弃用|移除接口|不兼容|"
    r"(?a:\b(?:breaking[:!]|no longer|incompatible|deprecat(?:e[sd]?|ion)|"
    r"requires? (?:upgrading|migrat\w+)|removed support))", re.I)
_BUILD_CHANGE = re.compile(
    r"新增支持|支持.{1,16}(?:后端|架构)|"
    r"(?a:\b(?:supports?|introduce[sd]?|enable[sd]?|new|add(?:s|ed)?)\b.{0,58}\b"
    r"(?:accelerators?|architectures?|backends?|kernels?|inference|quantization|"
    r"(?:flash[-_ ]?)?attention|avx\w*|cuda|rocm|vulkan|metal|sycl|gguf)\b)", re.I)
_STABLE = re.compile(r"(?:^|[-_])v?\d+\.\d+\.\d+$", re.I)


def review_reason(row, held):
    """Rescue risks the main lane cannot resolve without the full article."""
    reason = held.get(row["id"])
    if reason == "promotional":
        return None
    title = normalize("NFKC", row["title"])
    detail = normalize("NFKC", row["text"][:380])
    if reason in ("test_build", "same_project"):
        if row["origin"] != "primary" or not grade(row).project:
            return None
        if _BREAKS.search(detail):
            return "compatibility"
        if reason == "test_build":
            return "build_change" if _BUILD_CHANGE.search(detail) else None
        tag = row["url"].split("/releases/tag/")[-1].split("?")[0].split("#")[0]
        return "related_release" if detail.strip() and _STABLE.search(tag) else None
    if row["desk"] == "hardware" and _POLICY.search(title + " " + detail[:120]):
        return "policy"
    return reason or signals(row)


def reserve(pool, pending, held, *, limit=6, budget=1152):
    """Optional local index, not another batch for a language model."""
    from .ledger import compact

    lookup = {r["id"]: r for r in pool}
    ordered = []
    for key in [*pending, *held]:
        row = lookup[key]
        reason = review_reason(row, held)
        if not reason:
            continue
        tier = {"compatibility": -2, "policy": -2, "build_change": -1, "related_release": -1,
                "artifact": 0, "component": 0, "recheck_scope": 2, "recheck_request": 3,
                "peripheral": 3, "discussion": 3}.get(reason, 1)
        if tier == 1 and row["origin"] == "primary":
            reason = "primary"
        ordered.append((tier, row, reason))
    result, seen = [], set()
    ordered.sort(key=lambda item: item[0])
    # Give distinct reasons and sources a look before repeating a lane.
    for repeat in (False, True):
        for _, row, reason in ordered:
            lane = (reason, row["family"])
            if (lane in seen and not repeat) or any(x["id"] == row["id"] for x in result):
                continue
            if len(result) >= limit:
                return result
            title = row["title"]
            short = title if len(title) <= 72 else title[:71] + "…"
            entry = dict(id=row["id"], why=reason, title=short, source=row["source"])
            if len(compact([*result, entry]).encode()) <= budget:
                result.append(entry)
                seen.add(lane)
    return result
