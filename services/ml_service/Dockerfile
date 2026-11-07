FROM python:3.11-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 libgl1 libgomp1 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir torch==2.7.0 torchvision==0.22.0 --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir ultralytics==8.3.145 Pillow==11.2.1
COPY common.py ./
COPY data ./data
COPY services/__init__.py ./services/
COPY services/ml_service ./services/ml_service
CMD ["uvicorn", "services.ml_service.main:app", "--host", "0.0.0.0", "--port", "8003"]
