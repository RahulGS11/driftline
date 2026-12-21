FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY . .
RUN python -m pip install --no-cache-dir -e .
CMD ["python", "-m", "driftline.launch", "--bind", "0.0.0.0", "--no-llm"]
