FROM python:3.11-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY common.py ./
COPY data ./data
COPY icon.png ./services/visualization/static/icon.png
COPY services/__init__.py ./services/
COPY services/visualization ./services/visualization
CMD ["uvicorn", "services.visualization.app:app", "--host", "0.0.0.0", "--port", "8050"]
