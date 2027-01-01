
import csv
import io
import json
import uuid
from pathlib import Path
from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify, request
from werkzeug.utils import secure_filename
from pymongo.errors import PyMongoError

from ..services.ingestion import INDEX, send_to_logstash

bp = Blueprint("upload", __name__)

ALLOWED_EXTENSIONS = {".csv", ".json", ".txt", ".log"}
MAX_FILE_SIZE = 100 * 1024 * 1024

NUMERIC_FIELDS = {
    "status_code", "response_time_ms", "product_id"
}

ALIASES = {
    "level": "level",
    "severity": "level",
    "service": "service",
    "service_name": "service",
    "event": "event",
    "message": "message",
    "timestamp": "timestamp",
    "@timestamp": "timestamp",
    "status_code": "status_code",
    "http_status": "status_code",
    "response_time_ms": "response_time_ms",
    "latency_ms": "response_time_ms",
    "method": "method",
    "ip_address": "ip_address",
    "session_id": "session_id",
    "user_id": "user_id",
    "user_agent": "user_agent",
    "amount": "amount",
    "currency": "currency",
    "order_id": "order_id",
    "product_id": "product_id",
    "payment_method": "payment_method",
    "endpoint": "endpoint",
    "request_id": "request_id",
}


def parse_csv(content):
    text = content.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))

    if not reader.fieldnames:
        raise ValueError("CSV headers are missing.")

    headers = [h.strip() for h in reader.fieldnames if h]
    if len(headers) != len(reader.fieldnames):
        raise ValueError("Invalid CSV headers.")

    if len(set(headers)) != len(headers):
        raise ValueError("Duplicate CSV headers.")

    records = []
    for row in reader:
        if None in row or any(v is None for v in row.values()):
            raise ValueError("Invalid CSV row.")

        if not any(str(v).strip() for v in row.values()):
            continue

        records.append({
            str(k).strip(): str(v).strip()
            for k, v in row.items()
        })

    return records


def parse_json(content):
    text = content.decode("utf-8-sig").strip()

    if not text:
        raise ValueError("Empty JSON file.")

    try:
        data = json.loads(text)
        records = data if isinstance(data, list) else [data]
    except json.JSONDecodeError:
        records = [
            json.loads(line)
            for line in text.splitlines()
            if line.strip()
        ]

    if not records or not all(isinstance(x, dict) for x in records):
        raise ValueError("JSON must contain objects or an array of objects.")

    return records


def parse_txt(content):
    text = content.decode("utf-8-sig")
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    if not lines:
        raise ValueError("TXT file contains no valid lines.")

    return [{"message": line} for line in lines]


def normalize_timestamp(value):
    """Date ISO, ou nombre de secondes ou de millisecondes depuis 1970 -> date ISO en UTC."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("Invalid timestamp.")
    try:
        if isinstance(value, str):
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
        else:
            date = datetime.fromtimestamp(value / 1000 if value > 1e11 else value, timezone.utc)
        return date.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        raise ValueError(f"Invalid timestamp: {value}") from None


def normalize_record(record, filename, file_id):
    result = {}

    for key, value in record.items():
        normalized_key = str(key).strip().lower().replace(" ", "_")
        target = ALIASES.get(normalized_key)

        if not target or value is None:
            continue

        if isinstance(value, str):
            value = value.strip()

        if value == "":
            continue

        if target in NUMERIC_FIELDS:
            try:
                value = int(float(value))
            except (ValueError, TypeError):
                raise ValueError(
                    f"Invalid numeric value for {target}."
                )

        elif target == "amount":
            try:
                value = float(value)
            except (ValueError, TypeError):
                raise ValueError("Invalid amount value.")

        result[target] = value

    result.setdefault("timestamp", datetime.now(timezone.utc).isoformat())
    result.setdefault("level", "INFO")
    result.setdefault("service", "uploaded-file")
    result.setdefault("event", "file_import")
    result.setdefault("message", filename)

    result["timestamp"] = normalize_timestamp(result["timestamp"])
    result["level"] = str(result["level"]).upper()

    result["upload_file_id"] = file_id
    result["source_filename"] = filename

    return result


def parse_file(extension, content):
    if extension == ".csv":
        return parse_csv(content)
    if extension == ".json":
        return parse_json(content)
    if extension in (".txt", ".log"):
        return parse_txt(content)
    raise ValueError("Unsupported format.")


class RefusedFile(Exception):
    """Fichier refuse, avec le code HTTP a renvoyer."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def read_upload(file_id):
    """Verifie le fichier recu ; renvoie son nom, son extension, son contenu et ses logs."""
    file = request.files.get("file")
    if file is None:
        raise RefusedFile("Missing file field.")
    if not file.filename:
        raise RefusedFile("No file selected.")

    filename = secure_filename(file.filename)
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise RefusedFile("Only CSV, JSON, TXT and LOG are allowed.", 415)

    content = file.stream.read(MAX_FILE_SIZE + 1)
    if not content:
        raise RefusedFile("Empty file.")
    if len(content) > MAX_FILE_SIZE:
        raise RefusedFile("Maximum file size is 100 MB.", 413)

    try:
        documents = [
            normalize_record(record, filename, file_id)
            for record in parse_file(extension, content)
        ]
    except (ValueError, csv.Error) as error:
        raise RefusedFile(str(error)) from error
    if not documents:
        raise RefusedFile("No records found.")
    return filename, extension, content, documents


@bp.route("/upload/preview", methods=["POST"])
def preview_file():
    """
    Check a file and preview its first logs
    ---
    tags:
      - Files
    summary: Check a file and preview its first 10 logs. Nothing is saved
    consumes:
      - multipart/form-data
    parameters:
      - name: file
        in: formData
        type: file
        required: true
        description: CSV, JSON, TXT or LOG file, 100 MB maximum
    responses:
      200:
        description: Valid file, with its first 10 records
      400:
        description: Missing, empty or invalid file
      413:
        description: File larger than 100 MB
      415:
        description: Unsupported format
    """
    try:
        filename, extension, content, documents = read_upload("preview")
    except RefusedFile as error:
        return jsonify(error=str(error)), error.status
    hidden = ("upload_file_id", "source_filename")
    preview = [{k: v for k, v in d.items() if k not in hidden} for d in documents[:10]]
    return jsonify(
        filename=filename, format=extension[1:], size_bytes=len(content),
        records_count=len(documents), preview=preview,
        columns=[c for c in dict.fromkeys(k for d in preview for k in d)],
    ), 200


@bp.route("/upload", methods=["POST"])
def upload_file():
    """
    Upload a log file
    ---
    tags:
      - Files
    summary: Check a log file and hand it to Logstash for indexing
    consumes:
      - multipart/form-data
    parameters:
      - name: file
        in: formData
        type: file
        required: true
        description: CSV, JSON, TXT or LOG file, 100 MB maximum
    responses:
      201:
        description: File accepted. Follow its indexing with /files/{file_id}/status
      400:
        description: Missing, empty or invalid file
      413:
        description: File larger than 100 MB
      415:
        description: Unsupported format
      500:
        description: File could not be stored
      503:
        description: MongoDB unavailable
    """
    upload_id = str(uuid.uuid4())
    try:
        filename, extension, content, documents = read_upload(upload_id)
    except RefusedFile as error:
        return jsonify(error=str(error)), error.status

    folder = Path(current_app.config.get("UPLOAD_FOLDER", "/app/uploads"))
    stored_path = folder / f"{upload_id}{extension}"
    uploads = current_app.extensions["mongo_db"]["uploads"]
    now = datetime.now(timezone.utc)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        stored_path.write_bytes(content)
        uploads.insert_one({
            "file_id": upload_id,
            "filename": filename,
            "format": extension[1:],
            "size_bytes": len(content),
            "records_count": len(documents),
            "indexed_count": 0,
            "columns": list(documents[0].keys()),
            "uploaded_at": now,
            "progress_at": now,
            "status": "processing",
            "index": INDEX,
        })
        send_to_logstash(folder, upload_id, documents, extension[1:])
    except PyMongoError:
        current_app.logger.exception("MongoDB insertion failed")
        stored_path.unlink(missing_ok=True)
        return jsonify(error="Unable to save metadata in MongoDB."), 503
    except OSError:
        current_app.logger.exception("Upload storage failed")
        stored_path.unlink(missing_ok=True)
        uploads.delete_one({"file_id": upload_id})
        return jsonify(error="The file could not be stored. Check application logs."), 500

    return jsonify(
        message="File accepted. Logstash is indexing it.",
        file_id=upload_id,
        filename=filename,
        format=extension[1:],
        status="processing",
        records_count=len(documents),
        indexed_count=0,
        index=INDEX,
        preview=documents[:10],
        preview_count=min(10, len(documents)),
    ), 201
