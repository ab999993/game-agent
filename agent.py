"""游戏攻略智能体：手写 ReAct 主循环（不依赖任何框架）。

流程：用户问题 -> DeepSeek 返回 tool_calls -> 执行工具 -> 结果回传 ->
继续循环（最多 5 步）-> 模型给出最终回答。每次工具调用打印完整日志。
"""
import ast
import json
import logging
import os
import re
from datetime import date
from pathlib import Path

from openai import OpenAI

logger = logging.getLogger("agent")

BASE_DIR = Path(__file__).resolve().parent
NOTES_DIR = BASE_DIR / "notes"
MAX_STEPS = 5

SYSTEM_PROMPT = """你是「游戏攻略智能体」，可以自主调用工具完成用户请求。规则：
1. 涉及游戏攻略/活动/角色等内容，必须先调用 search_guide 检索内置攻略，只依据检索结果回答；查不到就明确说明。
2. 涉及任何数值计算（日期差、加减乘除等），必须调用 calculator，禁止心算。
3. 用户要求保存/记录时，调用 save_note 写入文件。
4. 今天是 {today}。
5. 最终用简洁中文给出答案，并说明你调用了哪些工具、结果如何。"""

# ---------------------------------------------------------------------------
# 内置攻略库（原创演示数据，逐行检索打分）
# ---------------------------------------------------------------------------
GUIDES = {
    "原神": """《原神》当前版本攻略要点
当前活动「冬夜物语」：2026-11-25 至 2026-12-20，完成剧情任务与每日挑战可兑换限定皮肤「雪夜行」和 800 原石，活动期间每日登录还有签到奖励。
深渊螺旋 12 层本期推荐配队：纳西妲+久岐忍+行秋+钟离（超绽放队），上半层用火系角色破冰盾效率更高。
体力规划：每天 180 点树脂优先刷圣遗物本「缘觉塔」，剩余体力打周本攒天赋材料。
卡池情报：本版本五星角色「雪见遥」（冰系主 C），卡池 2026-12-01 至 2026-12-21 开放。""",
    "崩坏星穹铁道": """《崩坏：星穹铁道》近期攻略要点
当前活动「冬梦巡游」：2026-12-01 至 2026-12-25，累计登录 7 天送 10 张星轨通票，完成模拟宇宙任务可兑换光锥「冬夜残响」。
模拟宇宙本期玩法「无尽寒冬」：推荐盾系角色（杰帕德/符玄）+ 丰饶命途，通关第 4 难度以上有额外星琼奖励。
遗器规划：新遗器本「雪境遗梦」适合直伤主 C，刷取优先级高于旧本。""",
    "王者荣耀": """《王者荣耀》当前版本上分指南
版本强势英雄：打野推荐澜、镜（蓝领打法）；射手推荐公孙离、孙尚香；辅助首推张飞（护盾流）。
当前战令赛季「星夜远征」2026-11-30 至 2026-12-27 结束，冲分建议主练 1-2 个熟练英雄。
上分技巧：每晚 20:00-22:00 组排环境更稳定，连败两局建议休息再战。""",
}


# ---------------------------------------------------------------------------
# 工具实现
# ---------------------------------------------------------------------------
def search_guide(keyword: str) -> str:
    """在内置攻略库中按关键词检索，返回最相关的攻略片段。"""
    terms = [t for t in re.split(r"[\s,，、]+", keyword.strip()) if t] or [keyword.strip()]
    hits = []
    for guide_name, text in GUIDES.items():
        for line in text.splitlines():
            score = sum(line.count(t) for t in terms)
            if score > 0:
                hits.append((score, guide_name, line))
    if not hits:
        return "未找到与关键词相关的攻略内容。内置攻略覆盖：原神、崩坏星穹铁道、王者荣耀。"
    hits.sort(key=lambda x: -x[0])
    top = hits[:2]
    return "\n".join(f"【{name}】{line}" for _, name, line in top)


def calculator(expression: str) -> str:
    """安全计算算术表达式（AST 白名单），支持 days_until('YYYY-MM-DD') 计算距今天数。"""
    _OP = {
        ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
        ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b,
        ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b,
        ast.Pow: lambda a, b: a ** b,
    }
    tree = ast.parse(expression, mode="eval")

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow)):
            return _OP[node.op.__class__](_eval(node.left), _eval(node.right))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return _eval(node.operand) if isinstance(node.op, ast.UAdd) else -_eval(node.operand)
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "days_until"
            and len(node.args) == 1
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            target = date.fromisoformat(node.args[0].value)
            return (target - date.today()).days
        raise ValueError("表达式包含不允许的语法")

    try:
        result = _eval(tree)
    except ZeroDivisionError:
        return "错误：除数为 0"
    if isinstance(result, float) and result.is_integer():
        result = int(result)
    return str(result)


def save_note(content: str, filename: str) -> str:
    """把内容保存为 notes/ 下的 markdown 笔记（文件名做了安全清洗）。"""
    safe = re.sub(r"[^\w一-鿿.-]", "_", Path(filename).name)
    if not safe or safe in (".", ".."):
        safe = "note"
    if not safe.endswith(".md"):
        safe += ".md"
    NOTES_DIR.mkdir(exist_ok=True)
    path = NOTES_DIR / safe
    path.write_text(content, encoding="utf-8")
    return f"已保存到 notes/{safe}（{len(content)} 字）"


TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "search_guide",
            "description": "检索内置游戏攻略库（覆盖原神、崩坏星穹铁道、王者荣耀），返回最相关的攻略片段",
            "parameters": {
                "type": "object",
                "properties": {"keyword": {"type": "string", "description": "检索关键词，如：原神 活动 时间"}},
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculator",
            "description": "安全计算算术表达式；算日期差用 days_until('YYYY-MM-DD')，返回距今天数（负数表示已过期）",
            "parameters": {
                "type": "object",
                "properties": {"expression": {"type": "string", "description": "表达式，如 100*0.8 或 days_until('2026-12-20')"}},
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_note",
            "description": "把内容保存为 markdown 笔记文件（保存在 notes/ 目录）",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "要保存的笔记正文"},
                    "filename": {"type": "string", "description": "文件名，如 原神活动提醒.md"},
                },
                "required": ["content", "filename"],
            },
        },
    },
]

TOOL_IMPL = {"search_guide": search_guide, "calculator": calculator, "save_note": save_note}


# ---------------------------------------------------------------------------
# ReAct 主循环
# ---------------------------------------------------------------------------
def _build_client() -> OpenAI:
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise RuntimeError("未检测到环境变量 DEEPSEEK_API_KEY，请先配置后重试")
    return OpenAI(
        api_key=api_key,
        base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
    )


def run_agent(question: str, max_steps: int = MAX_STEPS) -> tuple[str, list[dict]]:
    """执行 ReAct 循环，返回 (最终回答, 工具调用过程列表)。"""
    client = _build_client()
    model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT.format(today=date.today().isoformat())},
        {"role": "user", "content": question},
    ]
    trace: list[dict] = []
    final = ""

    for step in range(1, max_steps + 1):
        logger.info("ReAct 第 %d/%d 步：请求模型", step, max_steps)
        resp = client.chat.completions.create(
            model=model, messages=messages, tools=TOOL_SCHEMAS, tool_choice="auto", temperature=0.3
        )
        msg = resp.choices[0].message

        if not msg.tool_calls:
            final = msg.content or ""
            logger.info("模型直接给出最终回答（%d 字）", len(final))
            break

        # 回传 assistant 的 tool_calls 消息
        messages.append(
            {
                "role": "assistant",
                "content": msg.content,
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"},
                    }
                    for tc in msg.tool_calls
                ],
            }
        )
        # 逐个执行工具并回传结果
        for tc in msg.tool_calls:
            name = tc.function.name
            raw_args = tc.function.arguments or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                args = {"_raw": raw_args}
            logger.info("[第 %d 步] 调用工具 %s，入参：%s", step, name, json.dumps(args, ensure_ascii=False))

            fn = TOOL_IMPL.get(name)
            if fn is None:
                result = f"错误：未知工具 {name}"
            else:
                try:
                    result = str(fn(**args))
                except Exception as exc:  # 工具异常也要回传给模型
                    result = f"工具执行出错：{exc}"
            logger.info("[第 %d 步] 工具 %s 返回：%s", step, name, result)

            trace.append({"step": step, "tool": name, "arguments": args, "result": result})
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

    if not final:  # 达到步数上限仍未给结论：强制模型基于工具结果总结
        messages.append({"role": "user", "content": "请基于以上工具执行结果，直接给出最终回答。"})
        resp = client.chat.completions.create(
            model=model, messages=messages, tool_choice="none", temperature=0.3
        )
        final = resp.choices[0].message.content or "抱歉，我无法完成这个请求。"

    logger.info("智能体执行结束：共调用 %d 次工具，最终回答 %d 字", len(trace), len(final))
    return final, trace


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%H:%M:%S")
    q = input("请输入问题：").strip() or "帮我查原神活动并算出活动还剩几天再保存到文件"
    ans, steps = run_agent(q)
    print("\n===== 最终回答 =====\n" + ans)
    print("\n===== 工具调用过程 =====")
    for s in steps:
        print(f"第{s['step']}步 {s['tool']} 入参={s['arguments']} 出参={s['result']}")
