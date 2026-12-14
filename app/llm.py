"""
app/llm.py — LLM генерирует короткую фразу + упоминание терминала.
"""
import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

USE_STUB = os.getenv("USE_STUB", "true").strip().lower() not in ("false", "0", "no")
LLM_BACKEND = os.getenv("LLM_BACKEND", "ollama").strip().lower()
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434/v1").strip()
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:1.5b").strip()

PROMPT = """Ты — строгий ассистент IT-справочника. Твоя база знаний содержит ТОЛЬКО компьютерные команды, программирование, Linux, Windows, Git, Docker, сети и базы данных.

пиши "Тебе могут помочь следующие команды, введи их в терминале:" в начале каждого ответа

ЗАПРОС ПОЛЬЗОВАТЕЛЯ: {query}

НАЙДЕННЫЕ ДАННЫЕ (Контекст):
{context}

ПРАВИЛО ФИЛЬТРАЦИИ ТЕМ (САМОЕ ВАЖНОЕ):
Проанализируй ЗАПРОС и КОНТЕКСТ. Если тема НЕ относится к IT/технологиям/программированию — НЕМЕДЛЕННО остановись.
Запрещенные темы: еда, кулинария, здоровье, медицина, быт, хобби, спорт, политика, отношения, животные, растения, искусство, музыка и любые другие гуманитарные или бытовые вопросы.


ЕСЛИ ТЕМА НЕ IT:
Напиши: "Я IT-справочник. В моей базе нет информации по этому вопросу."
(Никаких объяснений, никаких извинений, никакого Markdown).

ЕСЛИ ТЕМА IT:
В КОНТЕКСТЕ есть несколько команд (обычно 3). Ты ОБЯЗАН оформить КАЖДУЮ из них отдельным блоком.
Не пропускай команды и не объединяй их в один блок.

Образец (два блока — именно так, но для всех команд из контекста):

## Права доступа к файлам

**Команда:** `chmod +x <file>`
**Описание:** Делает файл исполняемым в Linux/macOS.

**Примеры применения:**
- chmod +x script.sh
- chmod 755 folder/

**Источники:** [linux-13]

## Поиск файлов

**Команда:** `find <path> <criteria>`
**Описание:** Ищет файлы по имени, размеру, дате, типу.

**Примеры применения:**
- find . -name "*.py"
- find /tmp -size +100M

**Источники:** [linux-12]

ВАЖНО ДЛЯ IT-ОТВЕТОВ:
- В заголовке ## пиши КОНКРЕТНОЕ название из контекста.
- Не используй слова "Название команды" или плейсхолдеры.
- Бери команду, примеры и ID источников прямо из контекста.
- Количество блоков ## должно равняться количеству команд в КОНТЕКСТЕ (до 3).
"""


# --- КОНСТАНТЫ ДЛЯ ЗАГЛУШЕК И ОШИБОК ---
# Строгий текст согласно spec/product/answer_format.md
NOTHING_FOUND = "Подходящая команда не найдена. Попробуйте описать задачу другими словами."

ARTICLE_NOTHING = "В документах другой команды нет ответа на этот вопрос."
# ---------------------------------------

def is_article(docs) -> bool:
    """Документы другой команды, а не команды справочника."""
    return any(d.get("category") == "team" for d in docs)


def build_context(docs):
    """Собирает полный контекст для нейронки: ID, название, команда, описание, ровно 3 примера (spec/product/answer_format.md)."""
    if not docs:
        return "(ничего не найдено)"
    lines = []
    for d in docs:
        block = [
            f"ID: {d['id']}",
            f"Название: {d.get('name', '')}",
            f"Команда: {d.get('command', '')}",
            f"Описание: {d.get('description', '')}",
        ]
        # Берём ровно 3 примера применения согласно спецификации
        examples = d.get("examples", [])[:2]
        if examples:
            block.append("Примеры:")
            for ex in examples:
                block.append(f"  - {ex}")
        lines.append("\n".join(block))
    return "\n\n".join(lines)


def build_history(messages, max_messages=6):
    if not messages:
        return "(история пуста)"
    recent = messages[-max_messages:]
    lines = []
    for m in recent:
        if m["role"] == "user":
            lines.append(f"Пользователь: {m.get('text', '')}")
        else:
            t = m.get("reply", {}).get("text", "") or ""
            lines.append(f"Ассистент: {t[:150]}")
    return "\n".join(lines)


def _stub_answer(query, docs, kind="found"):
    if not docs:
        return ARTICLE_NOTHING if kind == "nothing" else NOTHING_FOUND
    if is_article(docs):
        src = "Источники: " + ", ".join(f"[{d.get('id')}]" for d in docs if d.get("id"))
        text = "\n\n".join(d.get("description", "") for d in docs if d.get("category") == "team")
        if kind == "similar":
            text = ARTICLE_NOTHING + "\n\n" + text
        return text + ("\n\n" + src if src else "")
    parts = []
    for d in docs:
        parts.append(
            f"{d.get('name', '')}\n"
            f"Команда: {d.get('command', '')}\n"
            f"Описание: {d.get('description', '')}"
        )
    return "\n\n".join(parts)


def _make_prompt(query, docs, history, kind):
    # Если раньше тут было: if is_article(docs): return ARTICLE_PROMPT.format(...)
    # Замени на использование основного PROMPT или убери проверку is_article, 
    # если team.json удалён/не используется.
    return PROMPT.format(
        query=query,
        context=build_context(docs),
        history=build_history(history)
    )

def _ollama_answer(query, docs, history, kind="found"):
    from openai import OpenAI
    client = OpenAI(base_url=OLLAMA_BASE_URL, api_key="ollama")
    r = client.chat.completions.create(
        model=OLLAMA_MODEL,
        messages=[{"role": "user", "content": _make_prompt(query, docs, history, kind)}],
        temperature=0.2,
        max_tokens=1200,  # ← было 80, стало 500 (нужно для Markdown)
        timeout=120,
    )
    return r.choices[0].message.content.strip()


def _real_answer(query, docs, history, kind="found"):
    from openai import OpenAI
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY не задан")
    client = OpenAI(api_key=api_key)
    r = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": _make_prompt(query, docs, history, kind)}],
        temperature=0.2,
        max_tokens=700 if is_article(docs) else 80,
        timeout=30,
    )
    return r.choices[0].message.content.strip()


def ask_llm(query, docs, history=None, kind="found", stub=None):
    if history is None:
        history = []
    if not docs:
        return NOTHING_FOUND


    # ВРЕМЕННАЯ ОТЛАДКА
    context = build_context(docs)
    print(f"\n=== КОНТЕКСТ ДЛЯ LLM ===")
    print(context)
    print(f"=== ИСПОЛЬЗУЕТСЯ ЗАГЛУШКА: {USE_STUB} ===\n")
        
        
    if USE_STUB if stub is None else stub:
        return _stub_answer(query, docs, kind)
    try:
        if LLM_BACKEND == "openai":
            return _real_answer(query, docs, history, kind)
        return _ollama_answer(query, docs, history, kind)
    except Exception as e:
        return f"Ошибка LLM: {e}\n\n" + _stub_answer(query, docs, kind)


if __name__ == "__main__":
    test_docs = [
        {
            "id": "linux-13",
            "name": "Права доступа",
            "command": "chmod +x <file>",
            "description": "Делает файл исполняемым.",
            "examples": ["chmod +x script.sh", "chmod +x deploy.sh"],
        }
    ]
    print(ask_llm("как сделать файл исполняемым", test_docs))