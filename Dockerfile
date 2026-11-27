FROM python:3.11-slim
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .
COPY config ./config
COPY examples ./examples
ENV REPOFIX_DATA_DIR=/data
EXPOSE 8000
CMD ["uvicorn", "repofix.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
