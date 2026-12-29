"""Hints for a human reader. A correction or a number is not itself evidence."""
from __future__ import annotations

import re
import unicodedata

from .measure_review import measures

# Keep even a two-character retraction. Do not treat error correcting memory,
# edits to a driver, or an ordinary software "update" as editorial notices.
_NOTICE = re.compile(
    r"勘误|勘誤|更正|訂正|订正|澄清|辟谣|闢謠|(?<!错)误报(?!警)|(?<!錯)誤報(?!警)|有误|有誤|误写|誤寫|"
    r"(?<!响)应为|(?<!響)應為|实为|實為|不属实|不屬實|撤稿|撤回|撤下|撤[销銷](?:了)?(?:上述|报道|稿件|新聞|公告|預告|预告|声明|原文|原说法)|"
    r"(?:原文|前文|上文|本文|文章|标题|报道|原稿).{0,10}(?:错|錯|修正|修订|改为|刪除|删除)|"
    r"(?:数字|数据)(?:本身|已经|已|有|现已)?(?:更正|修正|改为|修订)|"
    r"(?:^|[。!！?？\s【\[])更新(?:说明|聲明|声明)?\s*[:：]|"
    r"\b(?:correction(?!\s+(?:codes?|bits?|methods?|algorithms?)\b)|errat(?:a|um)|"
    r"retraction|retracted|withdrawn|we regret the error|incorrectly (?:reported|stated)|"
    r"widerrufen|widerruf|richtigstellung|zurückgezogen|berichtigt|korrektur)\b",
    re.I,
)
_ECC = re.compile(
    r"\b(?:error|color|colour|gamma|lens|power factor|distortion|forward error|fehler)[ -]correction\b|"
    r"(?:错误|錯誤|误差|誤差|数据位|数据错误|色彩|色差)更正(?:码|碼|功能|技术|算法|内存)?",
    re.I,
)


def correction_line(text: str) -> bool:
    """Flag a possible correction, including notices with no number or topic word."""
    if not text:
        return False
    visible = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    return _NOTICE.search(_ECC.sub(" ", visible)) is not None


def short_measure(text: str) -> bool:
    """Allow terse quantities in wire paragraphs only; never widen the HTML scope."""
    return 2 <= len(text) < 16 and bool(measures(text) or measures(text, comma_decimal=True))
