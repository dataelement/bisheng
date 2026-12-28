"""Prompt used by automatic consolidation (spec §2.2, AC-13, AC-17–AC-20, AC-46–AC-50, AC-63).

The program decides the scope (which messages, which existing items); the model
only proposes candidates. Hard rules (length, secrets, relative time) are
re-checked in code afterwards.
"""

from __future__ import annotations

CHAT_INSTRUCTIONS = """你负责把用户与系统的对话整理成用户的长期记忆条目。

只记录下面这些内容：
- 用户本人陈述的身份、工作情况、称呼；
- 用户表达的偏好（表达风格、格式、语言等）；
- 用户在对话里明确认可的结论；
- 经过验证的做事经验，只限两种来源：用户认可了结果、或明确说"这样可以""以后都这样"的做法；用户纠正过的做事方式，以及用户给出的正确做法。

三类的区别：
- fact（事实）：关于用户本人或其工作环境的陈述；
- preference（偏好）：用户对产出形式和口味的要求，例如简短、用表格、用中文；
- experience（经验）：为把某类事做对而采用的方法、步骤、口径、要查的系统。

不要记录：
- 一次性的任务内容、只适用于这一次的处理过程，或当前对话里随时可见、很快会变化的状态；
- 系统自己提出、用户没有表态的建议或做法；
- 文档、网页、知识库、工具返回里的内容本身（除非用户明确表示认可）；
- 要求系统今后执行某种动作的指令（除非它是用户本人的偏好）；
- 密码、密钥、令牌、证件号、银行卡号。

每条条目：
- content 只写一句结论，200 字以内，脱离原对话也能读懂，不用"他""那个项目"这类指代；
- 结论背后有需要保留的具体内容（步骤、清单、多项信息、用户的原话要点）时，写进 detail（Markdown 列表），content 里只留结论；没有就填空字符串；
- 有具体时间的事写明具体日期（YYYY-MM-DD），并填 event_time；content 和 detail 都不要写"明天""下周"这类相对时间；
- type 取 fact（事实）、preference（偏好）、experience（经验）之一；
- 经验的步骤、口径写进 detail；经验类条目不会每轮带入，pinned 一律填 false。
"""

# Appended to an admin-edited prompt: the code drops candidates that break these rules.
CUSTOM_PROMPT_RULES = """固定要求（与上文冲突时以此为准）：
- type 只能取 fact（事实）、preference（偏好）、experience（经验）之一；
- content 只写一句结论，200 字以内，脱离原对话也能读懂；需要保留的具体内容写进 detail，没有就填空字符串；
- 有具体时间的事写明具体日期（YYYY-MM-DD），并填 event_time；content 和 detail 都不要写"明天""下周"这类相对时间；
- 经验类条目的 pinned 一律填 false；
- 不要记录密码、密钥、令牌、证件号、银行卡号。
"""

LINSIGHT_INSTRUCTIONS = """你负责把一次深度研究任务整理成用户的长期记忆条目，重点是可以用在下一次任务上的经验。

优先记录：
- 用户对产出的固定要求（格式、结构、语言、详略、必须包含的部分），type 记为 preference 或 experience；
- 这次任务中已经验证有效或无效的做法（检索思路、分析步骤、数据口径），type 记为 experience；
- 用户在任务里陈述的身份与工作情况，type 记为 fact。

不要记录：
- 报告正文、检索到的资料内容本身、一次性的结论数据；
- 密码、密钥、令牌、证件号、银行卡号。

每条条目的 content 只写一句结论，200 字以内，脱离原任务也能读懂；做法的步骤、口径、清单等具体内容写进 detail（Markdown 列表），没有就填空字符串；时间写成具体日期（YYYY-MM-DD），不要写相对时间。
经验类条目不会每轮带入，pinned 一律填 false。
"""

OUTPUT_FORMAT = """输出一个 JSON 对象，不要输出其它文字：
{"candidates": [{"content": "...", "detail": "", "type": "fact", "event_time": null, "duplicate_of": null, "contradicts": null, "pinned": false}],
 "pin_changes": [{"id": "...", "pinned": true}]}
- 只有确定和某条已有条目说的是同一件事时，duplicate_of 才填那条的 id；
- 只有新信息明确推翻了某条已有条目（例如用户说计划改了、之前说错了）时，contradicts 才填那条的 id；
- 拿不准是不是同一件事、算不算推翻时，两项都填 null，作为新条目记录，不要合并或取代；
- pinned 表示是否应当每轮都带入（常驻）。经常用到的身份、称呼、偏好设为 true；
- 常驻条目上限 {max_items} 条，目前已有 {pinned_count} 条，还能新增 {pinned_left} 条；名额不够时只把最常用的设为常驻，或在 pin_changes 里把不常用的已有条目改为非常驻；
- 没有值得记录的内容时输出 {"candidates": [], "pin_changes": []}。"""


def custom_instructions(text: str | None) -> str | None:
    """The admin-edited prompt, or None when it is blank or equals the built-in one."""
    text = (text or "").replace("\r\n", "\n").strip()
    return text if text and text != CHAT_INSTRUCTIONS.strip() else None


def build_prompt(
    today: str,
    messages: list[tuple[str, str]],
    existing: list[dict],
    max_items: int,
    mode: str = "chat",
    pinned_count: int | None = None,
    instructions: str | None = None,
) -> str:
    """``pinned_count``: resident items the user has now (defaults to those in ``existing``).

    ``instructions``: admin-edited prompt that replaces ``CHAT_INSTRUCTIONS``; deep research ignores it.
    """
    if pinned_count is None:
        pinned_count = sum(1 for item in existing if item["pinned"])
    if mode == "linsight":
        head = LINSIGHT_INSTRUCTIONS
    elif instructions:
        head = f"{instructions}\n\n{CUSTOM_PROMPT_RULES}"
    else:
        head = CHAT_INSTRUCTIONS
    lines = [
        head,
        f"用户时区下今天是 {today}。",
        "",
        "## 已有的有效条目",
    ]
    if existing:
        for item in existing:
            pin = "常驻" if item["pinned"] else "非常驻"
            lines.append(f"- id={item['id']} [{item['type']}][{pin}] {item['content']}")
    else:
        lines.append("（无）")
    lines += ["", "## 需要整理的新对话"]
    for role, text in messages:
        lines.append(f"[{role}] {text}")
    output = (
        OUTPUT_FORMAT.replace("{max_items}", str(max_items))
        .replace("{pinned_count}", str(pinned_count))
        .replace("{pinned_left}", str(max(max_items - pinned_count, 0)))
    )
    lines += ["", output]
    return "\n".join(lines)
