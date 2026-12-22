FROM python:3.13-slim-bookworm
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY store.py api.py import_history.py auth.py revisions.py manage_tokens.py photos.py captures.py normalizations.py ./
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]
