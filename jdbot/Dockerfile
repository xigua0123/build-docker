# jdbot 生产镜像：python:3.13-slim（Debian bookworm 基础，依赖均有预编译 wheel，构建可复现）
FROM python:3.13-slim

WORKDIR /app

# 时区默认上海（影响 TG_OnlyToday 的"当天 00:00"判定），可用 -e TZ=... 覆盖
ENV TZ=Asia/Shanghai \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py .
COPY jdbot/ ./jdbot/

# 轮询 offset 持久化目录
RUN mkdir -p /app/data
VOLUME /app/data

# 配置文件默认读 /app/config.yaml（JDBOT_CONFIG 可覆盖），运行时挂载：
#   docker run -v ./config.yaml:/app/config.yaml -v ./data:/app/data ...
CMD ["python", "main.py"]
