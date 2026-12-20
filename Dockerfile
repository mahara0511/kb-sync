FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_ROOT_USER_ACTION=ignore \
    TIKTOKEN_CACHE_DIR=/app/.tiktoken

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt \
 && python -c "import tiktoken; tiktoken.get_encoding('o200k_base')"

COPY kbsync/ kbsync/
COPY main.py .
COPY scripts/ scripts/

RUN useradd --create-home --uid 10001 app && chown -R app /app
USER app

# `docker run -e API_KEY=... image main.py` and `docker run image` both work.
ENTRYPOINT ["python"]
CMD ["main.py"]
