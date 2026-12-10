FROM python:3.12-slim

WORKDIR /app
COPY deploy/commerce-api/requirements-cloud.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY platform/inneros_commerce /app/platform/inneros_commerce
# The registry is a pure routing contract, not the operational runtime.
COPY platform/inneros_core_runtime/__init__.py /app/platform/inneros_core_runtime/__init__.py
COPY platform/inneros_core_runtime/product_modules.py /app/platform/inneros_core_runtime/product_modules.py

ENV PYTHONPATH=/app/platform
ENV INNEROS_COMMERCE_DB_PATH=/data/commerce.db
ENV INNEROS_COMMERCE_PLANE=cloud
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
RUN mkdir -p /data && chown 10001:10001 /data
USER 10001:10001

EXPOSE 8168
VOLUME /data

CMD ["uvicorn", "inneros_commerce.production_app:app", "--host", "0.0.0.0", "--port", "8168"]
