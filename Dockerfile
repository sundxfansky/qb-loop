FROM python:3.12-alpine
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app
RUN addgroup -g 10001 loop && adduser -D -u 10001 -G loop loop && mkdir /data && chown loop:loop /data
COPY app.py engine.py ./
COPY static/ ./static/
USER 10001:10001
VOLUME /data
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.getenv('PORT','8787')+'/health', timeout=3)"
CMD ["python","app.py"]
