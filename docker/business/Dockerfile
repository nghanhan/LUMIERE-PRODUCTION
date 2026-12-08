FROM python:3.12-slim
WORKDIR /srv
COPY backend/ /srv/backend/
COPY shared/ /srv/shared/
RUN python -m pip install --no-cache-dir --requirement /srv/backend/requirements.txt
RUN mkdir -p /srv/frontend
RUN ln -s /atelier-images/.atelier-operations.json /srv/shared/.atelier-operations.json
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8001
CMD ["uvicorn", "app.main:app", "--app-dir", "/srv/backend", "--host", "0.0.0.0", "--port", "8001", "--no-access-log"]
