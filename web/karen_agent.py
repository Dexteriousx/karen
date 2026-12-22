"""Мозг Карен на LangChain: агент create_agent + Gemini (ChatGoogleGenerativeAI) + поиск Google.

Один модуль для сайта (app.py, асинхронно) и голосовой Карен на роботе (Karen2.py, синхронно).
Промт каждой версии Карен — karen_prompts.system_prompt(). Поиск Google — встроенный инструмент Gemini
({"google_search": {}}): его выполняет сам Gemini, поэтому погода, новости и курсы приходят уже в ответе.
Память разговора — список сообщений, который хранит вызывающий (сайт получает его от телефона).

Переменные окружения: GEMINI_API_KEY (или GOOGLE_API_KEY), KAREN_MODEL (по умолчанию gemini-3.5-flash-lite).
"""
import os

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_google_genai import ChatGoogleGenerativeAI

import karen_prompts

MODEL = os.environ.get("KAREN_MODEL", "gemini-3.5-flash-lite")
GOOGLE_SEARCH = {"google_search": {}}
HISTORY_LIMIT = 20   # сколько последних реплик помнит Карен


def make_agent(mode, city, site=False, thinking="minimal", extra="", face=None):
    """Агент одной версии Карен. thinking: "minimal" — быстрее (первая фраза раньше), "low" — чуть умнее.
    extra — добавка к промту (например, что Карен помнит о хозяине)."""
    llm = ChatGoogleGenerativeAI(model=MODEL, thinking_level=thinking, max_output_tokens=500,
                                 timeout=20, max_retries=1)
    return create_agent(llm, tools=[GOOGLE_SEARCH],
                        system_prompt=karen_prompts.system_prompt(mode, city, site=site, face=face) + ("\n" + extra if extra else ""))


def messages(history, text):
    """История [(role "user"|"model", текст)] + новый вопрос -> сообщения LangChain."""
    out = [HumanMessage(t) if role == "user" else AIMessage(t) for role, t in history[-HISTORY_LIMIT:]]
    out.append(HumanMessage(text))
    return out


def _text(chunk):
    # Только текст ответа модели: без служебных частей (мысли, результаты поиска, вызовы инструментов)
    return chunk.text if isinstance(chunk, AIMessageChunk) else ""


async def astream(agent, msgs):
    """Ответ по кусочкам текста, как только Gemini их пишет (сайт)."""
    async for chunk, _meta in agent.astream({"messages": msgs}, stream_mode="messages"):
        if t := _text(chunk):
            yield t


def stream(agent, msgs):
    """То же синхронно (Karen2.py — говорит из обычного потока)."""
    for chunk, _meta in agent.stream({"messages": msgs}, stream_mode="messages"):
        if t := _text(chunk):
            yield t


async def answer(agent, msgs):
    """Весь ответ целиком."""
    result = await agent.ainvoke({"messages": msgs})
    return result["messages"][-1].text
