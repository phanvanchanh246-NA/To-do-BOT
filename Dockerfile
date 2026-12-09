FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 TZ=Asia/Ho_Chi_Minh
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot ./bot
VOLUME ["/data"]
CMD ["python", "-m", "bot.main"]
