FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY codeiq ./codeiq
RUN pip install --no-cache-dir . && useradd --uid 10001 --create-home codeiq && mkdir /app/state && chown 10001:10001 /app/state
USER 10001:10001
CMD ["uvicorn","codeiq.api:create_app","--factory","--host","0.0.0.0","--port","8000","--workers","1"]
