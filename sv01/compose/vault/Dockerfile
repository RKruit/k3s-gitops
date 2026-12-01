FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    ANSIBLE_NOCOLOR=1 \
    PORT=8080

# ansible-vault CLI (core only): exactly the tool this UI wraps.
RUN pip install --no-cache-dir "ansible-core==2.20.1" \
    && python -c "import ansible, os; assert os.path.exists('/usr/local/bin/ansible-vault')"

RUN useradd --uid 1000 --create-home --home-dir /home/vault --shell /usr/sbin/nologin vault

WORKDIR /app
COPY app.py index.html /app/
COPY static/ /app/static/

USER 1000:1000
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=4).status == 200 else 1)"

CMD ["python", "/app/app.py"]
