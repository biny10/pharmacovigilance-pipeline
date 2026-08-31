FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/src

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY sql/ ./sql/
COPY config/ ./config/
COPY src/ ./src/

# Non-root: nothing here needs to write to the image.
RUN useradd --create-home --uid 10001 pv && chown -R pv:pv /app
USER pv

ENTRYPOINT ["python", "-m", "pv_pipeline"]
CMD ["stats"]
