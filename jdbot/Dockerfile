# jdbot 生产镜像：构建上下文为 build-jdbot.yml 从 jdbot 分支导出的项目源码
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py ./
COPY jdbot/ ./jdbot/

# 长轮询 offset 持久化目录（挂载卷保留，重启不丢消息）
RUN mkdir -p /app/data
VOLUME /app/data

CMD ["python", "main.py"]
