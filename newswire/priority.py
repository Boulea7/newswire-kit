"""Triage, not truth. A discarded ID remains available through show."""
from __future__ import annotations

from dataclasses import dataclass
import re
from unicodedata import normalize
from urllib.parse import urlsplit


HARDWARE = re.compile(
    r"显卡|主板|处理器|晶圆|制程|内存|显存|涨价|固态|散热器|芯片|装机|硬盘|笔记本|显示器|电源|驱动|掌机|机箱"
    r"|メモリ|グラフィック|ビデオカード|ノートPC|マザーボード|プロセッサ|半導体|パソコン"
    r"|grafikkart|speicher|arbeitsspeicher|prozessor|netzteil|kühl|videocard|chipset|chiplet"
    r"|(?a:\b(?:gpu|cpu|pcie|d?ram|vram|nand|flash|hbm|ddr|gddr|nvme|ssd|hdd|lpddr|dimm|apu|soc|"
    r"motherboard|mainboard|processor|memory|laptop|notebook|monitor|displayport|gaming pc|semiconductor|"
    r"wafer|ryzen|radeon|geforce|quadro|rtx|gtx|intel|micron|tsmc|amd|nvidia|sk hynix|snapdragon|"
    r"str[iy]x|epyc|threadripper|blackwell|rubin|xeon|core [iu]|dlss|rdna|cuda|xess|fsr|zen ?[4-9])(?:s?\b|\d))",
    re.I,
)
AI = re.compile(
    r"大模型|推理|训练|多模态|智能体|算力|模型|权重|人工智能|深度学习|问答|智能助手|生成式|文生|"
    r"千问|智谱|豆包|悟空|元宝|通义|硅基流动|大语言|开源|具身|机器学习|阶跃星辰|语音合成|智能编程|强化学习"
    r"|(?a:\b(?:ai|ml|llm|llama|vlm|mcp|moe|agi|agents?|chatbots?|diffusion|dataset|embeddings?|"
    r"neural|reasoning|multimodal|fine[- ]?tun\w*|inference|weights|tokenizers?|transformers?|"
    r"robotics|rlhf|chatgpt|openai|gpt|claude|anthropic|gemini|grok|deepseek|mistral|qwen|copilot|"
    r"codex|cursor|antigravity|vllm|minimax|kimi|hugging ?face|openrouter|stable diffusion|tts|"
    r"speech synthesis|machine learning|language model|generative|data centers?)(?:\b|\d))",
    re.I,
)
ACTION = re.compile(
    r"涨价|价格|降价|下调|上调|调价|报价|开卖|开售|发售|上市|断货|缺货|停产|取消|减产|扩产|延期|禁售|产能|"
    r"停供|量产|发布|首发|实测|对比|测评|评测|提供|支持|收购|融资|开源|上线|开放|更新|免费|限制|取消|停止|下架|"
    r"撤回|澄清|辟谣|更正|调整|否认|公测|推出|发文|出荷|販売|値下|入荷|発売|円安|検証|"
    r"(?a:\b(?:releases?|released|ships?|starts?|ends?|launch\w*|delays?|raises?|adds?|brings?|"
    r"available|debuts?|cancels?|introduces?|announces?|reveal\w*|confirms?|previews?|publishes|"
    r"support|prices?|pricing|costs?|supply|shortage|orders?|production|cuts?|drops?|rises?|memory crisis|"
    r"outage|capacity|sales|acqui\w+|switch\w*|benchmark\w*|tests?|tested|reviews?|compared|compares?|"
    r"faster|slower|enables?|performance|released|denies|rolls out|open[- ]sourc\w+|partnership|"
    r"liefert|testbericht|preis\w*|verfügbar|steigt|sinkt|marktstart|erscheint)\b)",re.I)
CONCRETE = re.compile(
    r"\d(?:\.\d+)?\s*(?:美元|元|亿|万|倍|%|瓦|円|折|纳米|款|GB|TB|Gbps|GiB|FPS|nm|W\b|MHz|GHz|"
    r"billion|million|tokens?|x\b)|[$€¥]\s?\d|(?a:\b(?:rx|rtx|core|ryzen|gtx|xeon|ddr|zen|gpt)[ -]?[a-z]?\d)",re.I)
LOW = re.compile(
    r"抽奖|好礼|领券|好物清单|送福利|带货|晒单赚|(?a:\b(?:giveaway|raffle|sponsored|sweepstakes|"
    r"advent calendar|free on (?:the )?(?:steam|epic)|win (?:a|an)|promo code|buy now|ban appeal)\b)",re.I)
NOISE = re.compile(
    r"求助|求推荐|怎么解决|年终总结|年度回顾|教程|我的故事|早报[丨｜]|人気記事|中古|福袋|"
    r"(?a:\b(?:give away|how to|tutorial|best deals?|roundup|weekly|looking back|help me|my journey|"
    r"my experience|my account|account suspended|error \d+|not working|billing issue|refurbished)\b)",re.I)
AUTOMATIC = re.compile(r"^(?:build ?)?b?\d{4,10}$|(?:^|[-.+ ])(?:rc|alpha|nightly|dev|canary|snapshot)\.?\d*",re.I)


@dataclass(frozen=True)
class Weight:
    points: int
    project: str
    flag: str


def grade(row, families=1):
    title=normalize("NFKC",row["title"])
    snippet=normalize("NFKC",row["text"][:250])
    topic=HARDWARE if row["desk"]=="hardware" else AI
    url=urlsplit(row["url"])
    project = ""
    if url.hostname=="github.com" and "/releases/tag/" in url.path:
        project=url.path.split("/releases/tag/")[0].casefold()
    if LOW.search(title):
        return Weight(-25,project,"promotional")
    if project and AUTOMATIC.search(title):
        return Weight(-6,project,"test_build")
    anchor=bool(topic.search(title) or project)
    relevant=anchor or bool(topic.search(snippet))
    specific=bool(CONCRETE.search(title) or CONCRETE.search(snippet))
    action=bool(ACTION.search(title))
    points={"primary":4,"report":2,"retail":1,"aggregator":0,"community":0}[row["origin"]]
    points += (6 if anchor else 2 if relevant else -4)
    points += 3*action + 2*specific + min(2, families-1)
    if row["origin"]=="community":
        points -= 3
    if NOISE.search(title):
        points -= 7
    if project and (not snippet or re.fullmatch(r"(?:Release )?v?[\d.]+",snippet,re.I)):
        points -= 5
    return Weight(points,project,"core" if relevant else "adjacent")

