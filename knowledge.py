"""从摘录标题和原文中识别显式标签，并按本地关键词归类。"""
import re

UNCATEGORIZED = "未分类"

# 只识别独立的标签，避免把 Markdown 标题或 URL 锚点当成标签。
_TAG = re.compile(r"(?:^|[\s(（\[【，、；：])(?:#|＃)([^\W\d_][\w-]{0,31})(?![\w-])")
_RULES = tuple(
    (name, re.compile(pattern, re.IGNORECASE | re.ASCII))
    for name, pattern in (
        ("环境与水处理", r"厌氧消化|污水|废水|水处理|活性污泥|反硝化|膜通量|氨氮|环境工程|\bwastewater\b"),
        ("科研与实验", r"实验|对照组|反应器|材料与方法|试验条件|\bexperiment(?:s|al)?\b|\bcontrol group\b"),
        ("文献与写作", r"文献|论文|参考文献|摘要|引文|引用|综述|写作|\b(?:doi|zotero|literature review|citation)\b"),
        ("数据与图表", r"数据分析|数据集|统计|图表|误差|回归|显著性|\b(?:dataset|regression|standard deviation)\b"),
        ("软件与工具", r"软件|源代码|脚本|快捷键|安装包|调试|\b(?:github|python|sqlite|markdown|obsidian)\b"),
        ("任务与计划", r"待办|任务|日程|里程碑|路线图|截止日期|\b(?:milestone|deadline|roadmap|todo)\b"),
    )
)


def topics_for_note(title: str, text: str) -> tuple[str, ...]:
    """返回该摘录命中的主题。同一标签多次出现时只记一次。"""
    evidence = f"{title}\n{text}"
    labels = dict.fromkeys(tag.casefold() for tag in _TAG.findall(evidence))
    for name, pattern in _RULES:
        if pattern.search(evidence):
            labels[name] = None
    return tuple(labels) or (UNCATEGORIZED,)
