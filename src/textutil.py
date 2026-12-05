"""正文清洗与规则校验：小模型的输出不能直接信任，落盘前先过一遍确定性规则"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

PREAMBLE = re.compile(
    r"^\s*(好的[，,。]?|根据要求[，,：:。]?|根据你[^。]{0,12}[：:]?|根据您[^。]{0,12}[：:]?"
    r"|为你[^。]{0,12}[：:]?|为您[^。]{0,12}[：:]?|按照你[^。]{0,12}[：:]?"
    r"|以下是[^：:]{0,20}[：:]?|下面是[^：:]{0,20}[：:]?|遵照要求[，,：:]?)"
)
LABEL_LINE = re.compile(r"^[\[【](片段\s*\d+|材料\s*\d+|签名|日期|正文|落款|文件编号|发文单位|发布日期|标题)[\]】]\s*$")
MD_BOLD = re.compile(r"\*\*(.+?)\*\*")
MD_HEAD = re.compile(r"^#{1,6}\s*", re.M)
FABRICATED = re.compile(r"《([^》]{2,40})》")
POLICY_SUFFIX = re.compile(r"(法|条例|规定|办法|细则|意见|纲要|规划|决定|规则|准则|通知|批复|指示|通告)$")
# 只带书名号的一行，多半是标题被加了书名号
TITLE_LINE = re.compile(r"^《([^《》]{6,40})》$")
# 开头区域里第二处“关于……的通知”式标题
TITLE_LIKE = re.compile(r"^.{0,30}关于.{0,50}(通知|通报|报告|请示|批复|意见|致辞|汇报|方案)$")
# 一级层次序号行：“一、xxx”
HEADING = re.compile(r"^[一二三四五六七八九十]+[、.．]\s*(.+)$")

# 判文种时允许的同义说法（工作汇报常写成“××情况的报告”）
DOC_TYPE_ALIASES = {
    "通知": ["通知"],
    "工作汇报": ["工作汇报", "汇报", "报告"],
    "致辞": ["致辞", "讲话", "发言"],
}


STOP_MARKERS = re.compile(
    r"^(根据您的要求|为您撰写|以下是初稿|以下是正文|下面是初稿|以上内容仅供|说明[:：])"
)


def _truncate_duplicate_doc(lines: list[str]) -> list[str]:
    """小模型有时把同一份稿子连写两三遍：只在后半段出现“与标题完全相同的整行”时截断。
    条件故意收得很紧，避免正文里正常自引标题时误伤。"""
    n = len(lines)
    if n < 10:
        return lines
    title_idx = next((i for i, l in enumerate(lines) if l.strip()), None)
    if title_idx is None:
        return lines
    title = re.sub(r"[\s*#《》]", "", lines[title_idx].strip())
    if len(title) < 6 or len(title) > 40:
        return lines
    for i in range(max(title_idx + 5, n // 2), n):
        line = lines[i].strip()
        if not line:
            continue
        flat = re.sub(r"[\s*#]", "", line).strip("《》")
        if flat == title:
            return lines[:i]
    return lines


SEASON_FIX = {
    "winter季度": "冬季",
    "winter": "冬季",
    "summer": "夏季",
    "autumn": "秋季",
    "spring": "春季",
    "Winter": "冬季",
    "Summer": "夏季",
}


def _fix_seasons(text: str) -> str:
    for bad, good in SEASON_FIX.items():
        text = text.replace(bad, good)
    return text.replace("冬季季", "冬季").replace("冬季节", "冬季")


def fix_refs(draft: str, context: str) -> str:
    """引用名称纠错：材料里有的法规被写错一两个字时，按最相近的名称改回来"""
    names = [n.strip() for n in FABRICATED.findall(context or "") if len(n.strip()) >= 6]
    if not names:
        return draft
    flat_ctx = re.sub(r"\s+", "", context)

    def repl(m: re.Match) -> str:
        cur = m.group(1).strip()
        if re.sub(r"\s+", "", cur) in flat_ctx:
            return m.group(0)
        best, score = None, 0.0
        for name in names:
            s = SequenceMatcher(None, cur, name).ratio()
            if s > score:
                best, score = name, s
        if best and score >= 0.8:
            return f"《{best}》"
        return m.group(0)

    return FABRICATED.sub(repl, draft)


def _cn(n: int) -> str:
    digits = "零一二三四五六七八九"
    if n <= 10:
        return "十" if n == 10 else digits[n]
    if n < 20:
        return "十" + digits[n - 10]
    return digits[n // 10] + "十" + (digits[n % 10] if n % 10 else "")


def _renumber(lines: list[str]) -> list[str]:
    """删掉重复标题后编号会从“二、”开始，这里把一级序号重新连续编号"""
    out, idx = [], 0
    for line in lines:
        m = HEADING.match(line.strip())
        if m:
            idx += 1
            out.append(f"{_cn(idx)}、{m.group(1)}")
        else:
            out.append(line)
    return out


def clean_draft(text: str) -> str:
    """去掉开场说明语、片段编号行、Markdown 标记、结尾套话，并截掉重复的稿子"""
    lines = []
    for raw in (text or "").splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            lines.append("")
            continue
        # 去掉“* ”“- ”这类列表符号，公文不用项目符号
        stripped = re.sub(r"^[*-]\s+", "", stripped)
        line = stripped
        if stripped in {"---", "***", "___", "附件：", "附件:", "（由承办单位提供）", "(由承办单位提供)"}:
            continue
        if LABEL_LINE.match(stripped):
            continue
        if stripped.startswith("[片段") or stripped.startswith("【片段"):
            continue
        if STOP_MARKERS.match(re.sub(r"[*#\s]", "", stripped)):
            break
        lines.append(line)

    # 去掉开头 1-3 行说明性文字
    while lines and (not lines[0].strip() or PREAMBLE.match(lines[0].strip())):
        lines.pop(0)

    # 标题在开头连写两次（标题 / 发文机关 / 标题）时，只留第一处
    title_idx = next((i for i, l in enumerate(lines) if l.strip()), None)
    if title_idx is not None:
        # 标题被写成《……》时去掉书名号
        m_title = TITLE_LINE.match(lines[title_idx].strip())
        if m_title:
            lines[title_idx] = m_title.group(1)
        # 标题被编成“一、×××的通知”时，去掉序号只留标题文字
        m_h = HEADING.match(lines[title_idx].strip())
        if m_h and len(m_h.group(1)) >= 6:
            lines[title_idx] = m_h.group(1)
        title_flat = re.sub(r"[\s*#《》]", "", lines[title_idx].strip())
        if 6 <= len(title_flat) <= 40:
            j = title_idx + 1
            while j < min(len(lines), title_idx + 8):
                raw = lines[j].strip()
                probe = re.sub(r"[\s*#]", "", raw).strip("《》")
                if probe and (probe == title_flat or TITLE_LIKE.match(probe)):
                    del lines[j]
                    continue
                j += 1

    lines = _truncate_duplicate_doc(lines)

    # 小模型有时把标题也编成一级序号（“一、×××的通知”），去掉这一行只保留真标题
    if title_idx is not None and 6 <= len(title_flat) <= 40:
        cleaned: list[str] = []
        for line in lines:
            m_head = HEADING.match(line.strip())
            if m_head and re.sub(r"[\s*#《》]", "", m_head.group(1)) == title_flat:
                continue
            cleaned.append(line)
        lines = cleaned

    lines = _renumber(lines)

    # 只剩一个“附件：”孤行的，删掉
    lines = [l for l in lines if l.strip() not in {"附件：", "附件:"}]

    # 去掉结尾套话
    while lines and re.match(
        r"^\s*(以上|希望这份|如需|如有|如有任何|以上内容)", lines[-1].strip()
    ):
        lines.pop()

    text = "\n".join(lines)
    text = MD_BOLD.sub(r"\1", text)
    text = MD_HEAD.sub("", text)
    text = _fix_seasons(text)
    text = re.sub(r"(?<=[\u4e00-\u9fa5\d]) +(?=[\u4e00-\u9fa5\d])", "", text)   # 去掉汉字、数字间的多余空格
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _title_area(draft: str) -> str:
    """取正文开头两行（标题区），标题本身带书名号时不该被当成引用"""
    head = [l.strip() for l in (draft or "").splitlines() if l.strip()][:2]
    return re.sub(r"\s+", "", "".join(head))


def _suspect_refs(draft: str, context: str) -> list[str]:
    """挑出真正可疑的引用：像法规文件、不在标题里、材料里也没有"""
    title_area = _title_area(draft)
    flat_ctx = re.sub(r"\s+", "", context or "")
    if not flat_ctx:
        return []
    bad: list[str] = []
    for ref in {r.strip() for r in FABRICATED.findall(draft or "")}:
        key = re.sub(r"\s+", "", ref)
        if key and key in title_area:
            continue
        if not POLICY_SUFFIX.search(ref):
            continue
        if key not in flat_ctx:
            bad.append(ref)
    return bad


def all_refs_in_context(draft: str, context: str) -> bool:
    """正文里像法规的引用是否都能在参考材料里找到（用于过滤模型的误判）"""
    return not _suspect_refs(draft, context)


def rule_check(draft: str, context: str, doc_type: str) -> list[str]:
    """确定性规则校验：编造引用、Markdown 残留、要素缺失"""
    issues: list[str] = []

    # 1. 引用一致性：正文里出现的《文件名》必须能在参考材料里找到
    #    排除两种误报：标题自带书名号、附件/表格类名称（不以法规文种结尾）
    for ref in _suspect_refs(draft, context):
        issues.append(f"《{ref}》未在参考材料中出现，可能是编造的政策名称")

    # 2. Markdown 残留
    if "**" in (draft or "") or re.search(r"^#{1,6}\s", draft or "", re.M):
        issues.append("正文含 Markdown 标记，应改用公文层次序号")

    # 3. 基本要素
    if len((draft or "").strip()) < 150:
        issues.append("正文过短，疑似未完成拟稿")
    if doc_type:
        head = (draft or "")[:120]
        aliases = DOC_TYPE_ALIASES.get(doc_type, [doc_type])
        if not any(a in head for a in aliases):
            issues.append(f"标题区未见文种“{doc_type}”")

    # 4. 要素标签残留（“主送机关：”“发文机关：”这类，公文里不加标签）
    if re.search(r"(主送机关|发文机关|成文日期|落款)[:：]", draft or ""):
        issues.append("正文里出现了“主送机关：”“落款：”这类标签，应去掉标签直接写内容")

    return issues