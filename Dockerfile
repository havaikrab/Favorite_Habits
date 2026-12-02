FROM python:3.13-slim

# Python не создает файлы .pyc и не буферизует вывод, поэтому журналы сразу видны в docker logs
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 1. Обычный пользователь, от имени которого работает приложение (не root)
RUN useradd --create-home --uid 1000 app

# 2. Создаем папки для медиа и статики. Они принадлежат пользователю app:
# именованные тома Docker при создании наследуют права от этих папок
RUN mkdir -p /app/media /app/staticfiles && chown -R app:app /app

# 3. Устанавливаем Poetry
RUN pip install --no-cache-dir poetry

# 4. Копируем ТОЛЬКО файлы зависимостей
COPY pyproject.toml poetry.lock ./

# 5. Устанавливаем только основные зависимости (без групп lint и dev) без создания виртуального окружения
RUN poetry config virtualenvs.create false && \
    poetry install --only main --no-interaction --no-ansi --no-root

# 6. Копируем ВЕСЬ код после установки зависимостей
COPY --chown=app:app . .

# 7. Дальнейшие команды и само приложение выполняются от имени обычного пользователя
USER app

# 8. Пробрасываем порты
EXPOSE 8000
