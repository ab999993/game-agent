# 🎮 游戏攻略智能体（Game Agent）

一个演示**大模型自主调用工具**的轻量 Agent 项目：命令行和网页都能用。用户提出游戏相关问题后，智能体通过**手写的 ReAct 主循环**自主决定调用哪些工具（检索攻略 / 数值计算 / 保存笔记），最终给出答案并展示完整调用过程。

- 技术栈：Python 3 + FastAPI + DeepSeek API（OpenAI 兼容格式）
- 零框架依赖：ReAct 循环、工具执行全部手写，**不引入 LangChain 等框架**
- 配置：Key 从环境变量 `DEEPSEEK_API_KEY` 读取，模型名从 `DEEPSEEK_MODEL` 读取（默认 `deepseek-chat`）

## 工作原理

```
用户问题
   │
   ▼
┌─────────────────────────────────────┐
│  ReAct 主循环（最多 5 步）            │
│  1. 请求模型（带工具定义 tool_calls） │
│  2. 模型返回 tool_calls？            │
│     ├─ 是 → 执行工具 → 结果回传 → 回到 1│
│     └─ 否 → 输出最终回答，结束         │
└─────────────────────────────────────┘
```

内置 3 个工具：

| 工具 | 功能 | 示例入参 |
| --- | --- | --- |
| `search_guide` | 检索内置攻略库（原神 / 星穹铁道 / 王者荣耀），按关键词打分返回最相关片段 | `原神 活动 时间` |
| `calculator` | 安全计算表达式（AST 白名单），支持 `days_until('YYYY-MM-DD')` 算日期差 | `days_until('2026-12-20')` |
| `save_note` | 把内容保存为 markdown 笔记（`notes/` 目录，文件名安全清洗） | `内容 + 原神活动提醒.md` |

每次工具调用都会打印完整日志（入参 / 出参）。

## 快速开始

```bash
# 1. 创建虚拟环境并安装依赖
python -m venv .venv
.venv\Scripts\activate        # Windows；Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

# 2. 配置环境变量
copy .env.example .env        # 填入你的 DEEPSEEK_API_KEY

# 3. 启动服务
uvicorn app:app --host 127.0.0.1 --port 8001

# 4. 浏览器打开 http://127.0.0.1:8001
```

### 命令行方式

```bash
python agent.py
# 输入问题即可看到工具调用日志和最终回答
```

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/chat` | 请求体 `{"question": "..."}`，返回 `{answer, steps}`；`steps` 为工具调用过程（工具名、入参、出参） |
| GET | `/api/health` | 健康检查 |
| GET | `/` | 网页版对话界面 |

## 示例对话

> **用户**：帮我查原神活动并算出活动还剩几天再保存到文件

智能体实际执行过程：

```
[第 1 步] 调用工具 search_guide，入参：{"keyword": "原神 活动"}
          返回：当前活动「冬夜物语」：2026-11-25 至 2026-12-20……
[第 2 步] 调用工具 calculator，入参：{"expression": "days_until('2026-12-20')"}
          返回：12
[第 3 步] 调用工具 save_note，入参：{"filename": "原神活动提醒.md", "content": "……"}
          返回：已保存到 notes/原神活动提醒.md（XX 字）
```

> **助手**：原神当前活动「冬夜物语」将持续到 2026-12-20，距今还有 12 天。我已把活动提醒保存到 `notes/原神活动提醒.md`。

## 项目结构

```
game-agent/
├── agent.py            # 手写 ReAct 循环 + 3 个工具 + 内置攻略库
├── app.py              # FastAPI：POST /chat + 静态页面托管
├── static/index.html   # 单文件聊天页面（气泡 + 工具调用过程折叠展示）
├── requirements.txt
├── .env.example
└── notes/              # 智能体生成的笔记（已 gitignore，运行时创建）
```

## 安全说明

- 计算器基于 AST 白名单求值，仅允许四则运算 / 幂 / 取余和 `days_until`，无法执行任意代码
- `save_note` 对文件名做清洗，杜绝路径穿越
- API Key 只从环境变量或 `.env` 读取（`.env` 已 gitignore），不写入任何代码
