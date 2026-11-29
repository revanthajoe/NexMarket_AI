FROM python:3.11-slim

WORKDIR /app

# System deps for psycopg2 + ML
RUN apt-get update && apt-get install -y \
    gcc g++ libpq-dev curl \
    && rm -rf /var/lib/apt/lists/*

# constraints.txt freezes the verified dependency set (see docs/dependencies.md).
# torch comes from an explicit index: CPU wheels by default (small, run anywhere);
# for an NVIDIA GPU build with  --build-arg TORCH_INDEX_URL=https://download.pytorch.org/whl/cu121
# (docker/docker-compose.gpu.yml does this).
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
COPY requirements.txt constraints.txt ./
RUN pip install --no-cache-dir torch==2.1.2 torchvision==0.16.2 --index-url ${TORCH_INDEX_URL}     && pip install --no-cache-dir -r requirements.txt -c constraints.txt

COPY . .

RUN mkdir -p assets/posters ml/lstm ml/xgboost_model

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
