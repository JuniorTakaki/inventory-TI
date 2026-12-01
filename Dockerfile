FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    INVENTORY_DB_PATH=/app/data/inventory.db

WORKDIR /app

# Usuário sem privilégios: o processo não roda como root dentro do container
RUN useradd --create-home --uid 1000 appuser

COPY requirements-server.txt .
RUN pip install --no-cache-dir -r requirements-server.txt

COPY server/ server/
RUN mkdir -p /app/data && chown appuser:appuser /app/data

USER appuser
EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=2)"

# gunicorn é um servidor de produção; o servidor embutido do Flask é só para desenvolvimento.
# --preload cria a aplicação uma vez, antes dos workers: migração do banco e criação do suporte
# inicial rodam num processo só, sem corrida entre os workers.
CMD ["gunicorn", "--preload", "--bind", "0.0.0.0:5000", "--workers", "2", "--access-logfile", "-", \
     "server.app:create_app()"]
