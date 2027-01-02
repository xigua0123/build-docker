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
COPY config.example.yaml ./   # 配置模板：首次启动 data/Config.yaml 缺失时自动复制

# 运行数据目录：保存 Config.yaml（首次启动自动生成）与 tg_offset.txt
RUN mkdir -p /app/data
VOLUME /app/data

CMD ["python", "main.py"]
