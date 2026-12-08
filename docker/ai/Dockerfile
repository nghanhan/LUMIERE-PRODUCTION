FROM python:3.12-slim
WORKDIR /srv
COPY AI/ /srv/AI/
COPY shared/ /srv/shared/
COPY data/ /srv/data/
COPY output/products_ai.csv /srv/output/products_ai.csv
RUN python -m pip install --no-cache-dir --requirement /srv/AI/requirements-runtime.txt
RUN ln -s /atelier-acceptance/operations.json /srv/shared/.atelier-operations.json
RUN python -m pip install --no-cache-dir --no-deps Pillow==12.3.0
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1
EXPOSE 8000
CMD ["uvicorn", "api:app", "--app-dir", "/srv/AI", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
