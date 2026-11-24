"""
CGo Voice 文本规范化器 (Text Normalization for F5-TTS)

将阿拉伯数字、全角数字、日期、时间、百分比、温度、区间、分数、编号等
规范化为自然口语文本，消除 F5-TTS 在推理未展开阿拉伯数字时产生的乱码。
"""

import re

CN_DIGITS = "零一二三四五六七八九"
CN_SECTION_UNITS = ["", "万", "亿", "万亿"]

EN_ONES = [
    "zero", "one", "two", "three", "four",
    "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen",
    "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
]
EN_TENS = [
    "", "", "twenty", "thirty", "forty",
    "fifty", "sixty", "seventy", "eighty", "ninety",
]
EN_SCALES = ["", "thousand", "million", "billion", "trillion"]

FULLWIDTH_TRANS = str.maketrans({
    "０": "0", "１": "1", "２": "2", "３": "3", "４": "4",
    "５": "5", "６": "6", "７": "7", "８": "8", "９": "9",
    "％": "%",
})

OOV_PUNCT_TRANS = str.maketrans({
    "：": ":",
    "；": "，",
    "（": "(",
    "）": ")",
    "～": "~",
})


def digits_to_chinese(num_str: str) -> str:
    """逐位将阿拉伯数字字符串转为中文数字（如 '2026' -> '二零二六'）。"""
    return "".join(CN_DIGITS[int(ch)] if "0" <= ch <= "9" else ch for ch in num_str)


def _section_to_chinese(sec_val: int, is_top_section: bool) -> str:
    """将 1..9999 的 4 位数字段转换为中文读法。"""
    thousands = sec_val // 1000
    hundreds = (sec_val // 100) % 10
    tens = (sec_val // 10) % 10
    ones = sec_val % 10

    parts = []
    need_zero = False

    if thousands > 0:
        parts.append(CN_DIGITS[thousands] + "千")
    if hundreds > 0:
        parts.append(CN_DIGITS[hundreds] + "百")
    elif thousands > 0 and (tens > 0 or ones > 0):
        need_zero = True

    if tens > 0:
        if need_zero:
            parts.append("零")
            need_zero = False
        # 仅在最高段且无千/百位、十位为 1 时省略“一”（如 10->十, 14->十四, 100000->十万）
        if tens == 1 and is_top_section and thousands == 0 and hundreds == 0:
            parts.append("十")
        else:
            parts.append(CN_DIGITS[tens] + "十")
    elif hundreds > 0 and ones > 0:
        need_zero = True

    if ones > 0:
        if need_zero:
            parts.append("零")
        parts.append(CN_DIGITS[ones])

    return "".join(parts)


def int_to_chinese(num_str: str) -> str:
    """将非负整数字符串转为自然中文基数词。超过 16 位时回退到逐位读法。"""
    clean = num_str.strip()
    if not clean:
        return ""
    stripped = clean.lstrip("0")
    if not stripped:
        return "零"
    if len(stripped) > 16:
        return digits_to_chinese(clean)

    # 按每 4 位从低位到高位切分，再反转为从高位到低位
    sections = []
    for end in range(len(stripped), 0, -4):
        start = max(0, end - 4)
        sections.append(int(stripped[start:end]))
    sections.reverse()

    result = []
    need_zero = False
    total_sections = len(sections)

    for idx, sec_val in enumerate(sections):
        unit = CN_SECTION_UNITS[total_sections - 1 - idx]
        is_top = (idx == 0)
        if sec_val == 0:
            if result:
                need_zero = True
            continue

        if not is_top and (need_zero or sec_val < 1000):
            result.append("零")
            need_zero = False

        result.append(_section_to_chinese(sec_val, is_top_section=is_top) + unit)

    return "".join(result) if result else "零"


def decimal_to_chinese(num_str: str) -> str:
    """将整数、小数、版本号或负数字符串转为中文读法。"""
    s = num_str.strip()
    if not s:
        return ""
    if s.startswith("-"):
        return "负" + decimal_to_chinese(s[1:])

    if "." in s:
        parts = s.split(".")
        if len(parts) == 2:
            int_part, frac_part = parts
            int_cn = int_to_chinese(int_part or "0")
            frac_cn = digits_to_chinese(frac_part)
            return f"{int_cn}点{frac_cn}"
        # 多点版本号（如 2.2.1 / 1.05.2）
        cn_parts = []
        for p in parts:
            if len(p) > 1 and p.startswith("0"):
                cn_parts.append(digits_to_chinese(p))
            else:
                cn_parts.append(int_to_chinese(p or "0"))
        return "点".join(cn_parts)

    return int_to_chinese(s)


def _chunk_to_english(n: int) -> str:
    """将 1..999 的整数转为英文词组。"""
    words = []
    hundreds = n // 100
    rem = n % 100
    if hundreds > 0:
        words.append(EN_ONES[hundreds])
        words.append("hundred")
    if rem > 0:
        if rem < 20:
            words.append(EN_ONES[rem])
        else:
            words.append(EN_TENS[rem // 10])
            if rem % 10 > 0:
                words.append(EN_ONES[rem % 10])
    return " ".join(words)


def int_to_english(num_str: str) -> str:
    """将非负整数字符串转为英文基数词。超过 15 位时回退到逐位读法。"""
    clean = num_str.strip()
    if not clean:
        return ""
    stripped = clean.lstrip("0")
    if not stripped:
        return "zero"
    if len(stripped) > 15:
        return " ".join(EN_ONES[int(ch)] for ch in clean if "0" <= ch <= "9")

    chunks = []
    for end in range(len(stripped), 0, -3):
        start = max(0, end - 3)
        chunks.append(int(stripped[start:end]))

    parts = []
    for idx in range(len(chunks) - 1, -1, -1):
        val = chunks[idx]
        if val == 0:
            continue
        chunk_words = _chunk_to_english(val)
        scale = EN_SCALES[idx]
        if scale:
            parts.append(f"{chunk_words} {scale}")
        else:
            parts.append(chunk_words)

    return " ".join(parts)


def decimal_to_english(num_str: str) -> str:
    """将整数、小数、版本号或负数字符串转为英文读法。"""
    s = num_str.strip()
    if not s:
        return ""
    if s.startswith("-"):
        return "minus " + decimal_to_english(s[1:])

    if "." in s:
        parts = s.split(".")
        if len(parts) == 2:
            int_part, frac_part = parts
            int_en = int_to_english(int_part or "0")
            frac_en = " ".join(EN_ONES[int(ch)] for ch in frac_part if "0" <= ch <= "9")
            return f"{int_en} point {frac_en}"
        en_parts = []
        for p in parts:
            if len(p) > 1 and p.startswith("0"):
                en_parts.append(" ".join(EN_ONES[int(ch)] for ch in p if "0" <= ch <= "9"))
            else:
                en_parts.append(int_to_english(p or "0"))
        return " point ".join(en_parts)

    return int_to_english(s)


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_CLAUSE_SPLIT_RE = re.compile(
    r"[，。！？；：、\n!?;,()（）【】\[\]《》—…]+|(?<!\bNo)(?<!\bVol)(?<!\bFig)(?<!\bRm)\."
)


def _is_english_context(text: str, start: int, end: int) -> bool:
    """判断匹配区间内的数字是否处于英文语境（如 'Line 10', 'Exit 3', 'No. 5'）。"""
    after = text[end:]
    if re.match(r"^\s*(?:[\u4e00-\u9fff]|℃)", after):
        return False

    window_start = max(0, start - 24)
    before = text[window_start:start]
    fragments = _CLAUSE_SPLIT_RE.split(before)
    local_before = fragments[-1] if fragments else before

    has_cjk_before = bool(_CJK_RE.search(local_before))
    if not has_cjk_before and re.search(r"[A-Za-z]{2,}", local_before):
        return True

    if not has_cjk_before and re.match(r"^\s*[A-Za-z]{2,}", after):
        return True

    return False


def normalize_numbers_for_tts(text: str) -> str:
    """按语境顺序将文本中的阿拉伯数字及数字组合转换为可准确朗读的中文或英文文本。"""
    if not text:
        return text

    # 1. 全角数字与相关数字符号归一化
    t = text.translate(FULLWIDTH_TRANS)
    t = re.sub(r"°\s*[Cc]", "℃", t)
    t = re.sub(r"(?<=\d)：(?=\d)", ":", t)

    # 2. 去除千分位逗号（如 1,234,567 -> 1234567）
    t = re.sub(r"(?<!\d)(\d{1,3}(?:,\d{3})+)(?!\d)", lambda m: m.group(1).replace(",", ""), t)

    # 3. 日期 YYYY-MM-DD / YYYY/MM/DD（中文语境）
    def _repl_date(m: re.Match) -> str:
        yyyy, mm, dd = m.group(1), m.group(2), m.group(3)
        y_val, m_val, d_val = int(yyyy), int(mm), int(dd)
        if not (1900 <= y_val <= 2099 and 1 <= m_val <= 12 and 1 <= d_val <= 31):
            return m.group(0)
        if _is_english_context(t, m.start(), m.end()):
            return m.group(0)
        return f"{digits_to_chinese(yyyy)}年{int_to_chinese(mm)}月{int_to_chinese(dd)}日"

    t = re.sub(r"(?<!\d)(19\d{2}|20\d{2})[-/](\d{1,2})[-/](\d{1,2})(?!\d)", _repl_date, t)

    # 4. 四位数年份（如 2026年 -> 二零二六年）
    t = re.sub(
        r"(?<!\d)(1\d{3}|2\d{3})年",
        lambda m: f"{digits_to_chinese(m.group(1))}年",
        t,
    )

    # 5. 时钟时间（如 08:00 -> 八点整, 08:05 -> 八点零五分, 08:30 -> 八点三十分）
    def _repl_time(m: re.Match) -> str:
        hh_s, mm_s, ss_s = m.group(1), m.group(2), m.group(3)
        hh, mm = int(hh_s), int(mm_s)
        ss = int(ss_s) if ss_s is not None else 0
        if not (0 <= hh <= 24 and 0 <= mm <= 59 and 0 <= ss <= 59):
            return m.group(0)
        if _is_english_context(t, m.start(), m.end()):
            return m.group(0)
        hour_cn = int_to_chinese(str(hh)) + "点"
        if ss_s is not None:
            min_cn = ("零" if 0 < mm < 10 else "") + int_to_chinese(str(mm)) + "分"
            sec_cn = ("零" if 0 < ss < 10 else "") + int_to_chinese(str(ss)) + "秒"
            return hour_cn + min_cn + sec_cn
        if mm == 0:
            return hour_cn + "整"
        if mm < 10:
            return hour_cn + "零" + int_to_chinese(str(mm)) + "分"
        return hour_cn + int_to_chinese(str(mm)) + "分"

    t = re.sub(r"(?<!\d)(\d{1,2}):(\d{2})(?::(\d{2}))?(?!\d)", _repl_time, t)

    # 6. 温度（如 -5℃ -> 零下五摄氏度, 26.5℃ -> 二十六点五摄氏度）
    def _repl_temp(m: re.Match) -> str:
        val = m.group(1)
        if val.startswith("-"):
            return "零下" + decimal_to_chinese(val[1:]) + "摄氏度"
        return decimal_to_chinese(val) + "摄氏度"

    t = re.sub(r"(-?\d+(?:\.\d+)?)℃", _repl_temp, t)

    # 7. 百分比区间（如 10%-20% -> 百分之十至百分之二十）
    def _repl_pct_range(m: re.Match) -> str:
        a, b = m.group(1), m.group(2)
        if _is_english_context(t, m.start(), m.end()):
            return f"{decimal_to_english(a)} percent to {decimal_to_english(b)} percent"
        return f"百分之{decimal_to_chinese(a)}至百分之{decimal_to_chinese(b)}"

    t = re.sub(r"(\d+(?:\.\d+)?)%\s*[-~～—]\s*(\d+(?:\.\d+)?)%", _repl_pct_range, t)

    # 8. 单个百分比（如 100% -> 百分之一百, -3.2% -> 负百分之三点二）
    def _repl_pct(m: re.Match) -> str:
        sign = m.group(1) or ""
        num = m.group(2)
        if _is_english_context(t, m.start(), m.end()):
            prefix = "minus " if sign else ""
            return f"{prefix}{decimal_to_english(num)} percent"
        prefix = "负" if sign else ""
        return f"{prefix}百分之{decimal_to_chinese(num)}"

    t = re.sub(r"((?:(?<=^)|(?<=[\s,，。！？；：:(\[（【=+<>*\u4e00-\u9fff]))-)?(\d+(?:\.\d+)?)%", _repl_pct, t)

    # 9. 电话 / 服务热线（400/800/区号座机号段 & 11位手机号）
    t = re.sub(
        r"(?<!\d)((?:(?:400|800)-\d{3,4}(?:-\d{3,4})?)|(?:0\d{2,3}-(?:\d{5,8}|\d{3,4}-\d{3,4})))(?!\d)",
        lambda m: " ".join(digits_to_chinese(part) for part in m.group(1).split("-")),
        t,
    )
    t = re.sub(
        r"(?<!\d)(1[3-9]\d{9})(?!\d)",
        lambda m: digits_to_chinese(m.group(1)),
        t,
    )

    # 10. 数字区间（如 1-3号线 -> 一至三号线, 10~15分钟 -> 十至十五分钟）
    def _repl_range(m: re.Match) -> str:
        a, b = m.group(1), m.group(2)
        if _is_english_context(t, m.start(), m.end()):
            return f"{decimal_to_english(a)} to {decimal_to_english(b)}"
        return f"{decimal_to_chinese(a)}至{decimal_to_chinese(b)}"

    t = re.sub(r"(?<![\d.])(\d+(?:\.\d+)?)\s*[-~～]\s*(\d+(?:\.\d+)?)(?![\d.])", _repl_range, t)

    # 11. 分数（如 3/4 -> 四分之三）
    def _repl_frac(m: re.Match) -> str:
        num, den = m.group(1), m.group(2)
        if int(den) == 0 or _is_english_context(t, m.start(), m.end()):
            return m.group(0)
        return f"{int_to_chinese(den)}分之{int_to_chinese(num)}"

    t = re.sub(r"(?<![\d./])(\d{1,4})/(\d{1,4})(?![\d./])", _repl_frac, t)

    # 12. 字母前缀 3 位及以上编号（如 G123次 -> G一二三次, C2001次 -> C二零零一次）
    def _repl_alpha_code(m: re.Match) -> str:
        prefix, digits = m.group(1), m.group(2)
        if _is_english_context(t, m.start(), m.end()):
            return m.group(0)
        return prefix + digits_to_chinese(digits)

    t = re.sub(r"(?<![A-Za-z0-9])([A-Za-z]{1,2})(\d{3,})(?!\d|\.)", _repl_alpha_code, t)

    # 13. 多点版本号（如 2.2.1 -> 二点二点一）
    def _repl_version(m: re.Match) -> str:
        val = m.group(1)
        if _is_english_context(t, m.start(), m.end()):
            return decimal_to_english(val)
        return decimal_to_chinese(val)

    t = re.sub(r"(?<!\d)(\d+\.\d+(?:\.\d+)+)(?!\d)", _repl_version, t)

    # 14. 前导零多位编码（如 01 -> 零一, 007 -> 零零七）
    t = re.sub(
        r"(?<![\d.])(0\d+)(?![\d.])",
        lambda m: digits_to_chinese(m.group(1)),
        t,
    )

    # 15. 独立 '2' 在中文量词前读作“两”（保留 2号线 / 2月 / 2日 / 2号 / 第2个 等序数与编号）
    t = re.sub(
        r"(?<![第\d\.])2(?!\d|\.)(?=(?:分钟|小时|公里|千米|米|元|块|个|位|名|辆|列|趟|节|天|周|岁|倍))",
        "两",
        t,
    )

    # 16. 通用整数、小数及带符号负数
    def _repl_number(m: re.Match) -> str:
        raw = m.group(0)
        if _is_english_context(t, m.start(), m.end()):
            return decimal_to_english(raw)
        return decimal_to_chinese(raw)

    t = re.sub(r"(?:(?<=^)|(?<=[\s,，。！？；：:(\[（【=+\u4e00-\u9fff]))-?\d+(?:\.\d+)?|\d+(?:\.\d+)?", _repl_number, t)

    return t


def preprocess_text_for_tts(text: str) -> str:
    """
    针对 F5-TTS 推理进行文本规范化：
    1. 去除包裹词语的引号，避免大模型在专有名词两端产生生硬断句和多余停顿
    2. 展开阿拉伯数字及日期/时间/百分比/温度等数字表达，消除原生数字 token 乱码
    3. 将不在 F5-TTS 词表中的全角标点替换为词表等价符号
    """
    if not text:
        return text
    t = re.sub(r'["“”‘’「」『』]', "", text)
    t = normalize_numbers_for_tts(t)
    t = t.translate(OOV_PUNCT_TRANS)
    return t
