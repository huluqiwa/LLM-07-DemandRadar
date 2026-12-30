"""用户输入文本的安全字符检查（DR-042 收藏/反馈复用）。"""

from __future__ import annotations

import unicodedata

#: 不能安全入库的字符类别：控制字符与无法按 UTF-8 编码的孤立代理项。
_UNSAFE_CATEGORIES = frozenset({"Cc", "Cs"})
#: 会改变整段文字显示方向的双向控制符（嵌入与隔离）。
_BIDI_CONTROL_CLASSES = frozenset({"LRE", "RLE", "PDF", "LRO", "RLO", "LRI", "RLI", "FSI", "PDI"})
#: Unicode 标签字符（不可见），可把隐写文本带进候选池。
_TAG_CHAR_RANGE = range(0xE0000, 0xE0080)


def has_unsafe_chars(text: str) -> bool:
    """判断文本是否含控制字符、孤立代理项、双向控制符或标签字符。

    参数:
        text: 待检查文本。
    返回:
        True 表示含不可安全入库或会伪装显示的字符。
    """
    return any(
        unicodedata.category(ch) in _UNSAFE_CATEGORIES
        or unicodedata.bidirectional(ch) in _BIDI_CONTROL_CLASSES
        or ord(ch) in _TAG_CHAR_RANGE
        for ch in text
    )


def has_unsafe_multiline_chars(text: str) -> bool:
    """多行反馈正文的安全字符检查：允许换行与制表符，拒绝其余控制字符/双向控制符/标签字符。

    参数:
        text: 已把 CRLF/CR 归一化为 LF 的待检查文本。
    返回:
        True 表示含不可安全入库或会伪装显示的字符。
    """
    return any(
        (unicodedata.category(ch) in _UNSAFE_CATEGORIES and ch not in {"\n", "\t"})
        or unicodedata.bidirectional(ch) in _BIDI_CONTROL_CLASSES
        or ord(ch) in _TAG_CHAR_RANGE
        for ch in text
    )
