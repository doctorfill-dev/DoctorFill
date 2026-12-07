# Base image stricte pour ARM64 Grace Blackwell
FROM nvcr.io/nvidia/pytorch:25.11-py3

WORKDIR /app

# [SEC-17] Dépendances pinnées via requirements.txt
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copie du code
COPY app.py .

# Exposition du port
EXPOSE 8081

# Lancement de FastAPI
# --no-access-log : rien ne doit rester dans les journaux (#32).
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8081", "--no-access-log"]
