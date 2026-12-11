FROM python:3.12-slim

WORKDIR /app
COPY deploy/commerce-api/requirements.txt /app/commerce-requirements.txt
RUN pip install --no-cache-dir -r /app/commerce-requirements.txt

COPY platform/inneros_commerce /app/platform/inneros_commerce
COPY platform/inneros_core_runtime/__init__.py platform/inneros_core_runtime/product_modules.py /app/platform/inneros_core_runtime/
COPY deploy/commerce-storefront /app/deploy/commerce-storefront
COPY deploy/commerce-admin /app/deploy/commerce-admin

ENV PYTHONPATH=/app/platform
ENV INNEROS_COMMERCE_DB_PATH=/data/commerce.db
ENV INNEROS_COMMERCE_PLANE=cloud
ENV INNEROS_COMMERCE_PUBLIC_BASE=https://commerce.innerchispa.us

EXPOSE 8168
VOLUME /data
RUN mkdir -p /data && chown 10001:10001 /data
USER 10001:10001

CMD ["uvicorn", "inneros_commerce.production_app:app", "--host", "0.0.0.0", "--port", "8168"]
