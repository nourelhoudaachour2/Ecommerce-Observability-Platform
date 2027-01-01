FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /ml

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY detector.py evaluation.py worker.py ./

RUN useradd --create-home mluser
USER mluser

CMD ["python", "worker.py"]
