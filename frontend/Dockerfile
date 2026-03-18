FROM python:3.10-slim

WORKDIR /app

COPY dist ./dist
COPY server.py ./server.py

EXPOSE 80

CMD ["python", "/app/server.py"]
