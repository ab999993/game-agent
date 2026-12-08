"""FastAPI 入口：POST /chat 交给 ReAct 智能体，并静态托管前端页面。"""
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

from agent import run_agent  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("app")


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000, description="用户问题")


class ToolStep(BaseModel):
    step: int
    tool: str
    arguments: dict
    result: str


class ChatResponse(BaseModel):
    answer: str
    steps: list[ToolStep] = Field(default_factory=list, description="工具调用过程")


app = FastAPI(title="游戏攻略智能体", version="1.0.0")

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.post("/chat", response_model=ChatResponse, summary="问答（智能体自主调用工具）")
def chat(req: ChatRequest):
    """把问题交给 ReAct 循环，返回最终回答与完整工具调用过程。"""
    try:
        answer, trace = run_agent(req.question)
    except RuntimeError as exc:  # 缺 Key 等配置问题
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("智能体执行异常")
        raise HTTPException(status_code=502, detail=f"智能体执行失败：{exc}") from exc
    return ChatResponse(answer=answer, steps=trace)


@app.get("/api/health", summary="健康检查")
def health():
    return {"status": "ok", "model": os.getenv("DEEPSEEK_MODEL", "deepseek-chat")}


# 静态页面最后挂载，避免覆盖 API 路由
app.mount("/", StaticFiles(directory=str(BASE_DIR / "static"), html=True), name="static")
