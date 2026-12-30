
import csv
import io
import json
import uuid
from pathlib import Path
from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify, request
from werkzeug.utils import secure_filename
from pymongo.errors import PyMongoError
from elasticsearch import Elasticsearch, helpers

from .search import refresh_search_results

bp = Blueprint("upload", __name__)

ALLOWED_EXTENSIONS = {".csv", ".json", ".txt", ".log"}
MAX_FILE_SIZE = 100 * 1024 * 1024
INDEX = "logs-ecommerce"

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

    if not isinstance(result["timestamp"], (str, int, float)):
        raise ValueError("Invalid timestamp.")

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


@bp.route("/upload", methods=["POST"])
def upload_file():
    """
    Upload and index a log file
    ---
    tags:
      - Files
    summary: Upload and index a log file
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
        description: File validated and indexed, with a preview of the first 10 records
      400:
        description: Missing, empty or invalid file
      413:
        description: File larger than 100 MB
      415:
        description: Unsupported format
      500:
        description: Indexing failed
      503:
        description: MongoDB unavailable
    """
    if "file" not in request.files:
        return jsonify(error="Missing file field."), 400

    file = request.files["file"]

    if not file.filename:
        return jsonify(error="No file selected."), 400

    filename = secure_filename(file.filename)
    extension = Path(filename).suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        return jsonify(error="Only CSV, JSON, TXT and LOG are allowed."), 415

    content = file.stream.read(MAX_FILE_SIZE + 1)

    if not content:
        return jsonify(error="Empty file."), 400

    if len(content) > MAX_FILE_SIZE:
        return jsonify(error="Maximum file size is 100 MB."), 413

    upload_id = str(uuid.uuid4())

    upload_dir = Path(
        current_app.config.get("UPLOAD_FOLDER", "/app/uploads")
    )
    upload_dir.mkdir(parents=True, exist_ok=True)

    stored_path = upload_dir / f"{upload_id}{extension}"

    inserted_ids = []
    indexed_count = 0
    metadata_saved = False

    try:
        stored_path.write_bytes(content)

        records = parse_file(extension, content)

        if not records:
            raise ValueError("No records found.")

        documents = [
            normalize_record(record, filename, upload_id)
            for record in records
        ]

        # Validate timestamps before sending to Elasticsearch
        for doc in documents:
            value = doc["timestamp"]
            if isinstance(value, str):
                datetime.fromisoformat(value.replace("Z", "+00:00"))

        es = Elasticsearch([current_app.config["ES_URL"]])
        es.info()

        actions = []
        for position, document in enumerate(documents):
            document_id = f"{upload_id}-{position}"
            inserted_ids.append(document_id)

            actions.append({
                "_index": INDEX,
                "_id": document_id,
                "_source": document
            })

        success, errors = helpers.bulk(
            es,
            actions,
            raise_on_error=False,
            raise_on_exception=False
        )

        indexed_count = success

        if errors:
            raise RuntimeError(
                f"Elasticsearch indexing failed for {len(errors)} records."
            )

        if indexed_count != len(documents):
            raise RuntimeError("Not all records were indexed.")

        metadata = {
            "file_id": upload_id,
            "filename": filename,
            "format": extension[1:],
            "size_bytes": len(content),
            "records_count": len(documents),
            "indexed_count": indexed_count,
            "columns": list(documents[0].keys()),
            "uploaded_at": datetime.now(timezone.utc),
            "status": "success",
            "index": INDEX
        }

        current_app.extensions["mongo_db"]["uploads"].insert_one(metadata)
        metadata_saved = True
        refresh_search_results()

        return jsonify(
            message="File uploaded, validated and indexed successfully.",
            file_id=upload_id,
            filename=filename,
            format=extension[1:],
            records_count=len(documents),
            indexed_count=indexed_count,
            index=INDEX,
            preview=documents[:10],
            preview_count=min(10, len(documents))
        ), 201

    except (ValueError, UnicodeDecodeError, csv.Error, json.JSONDecodeError) as exc:
        stored_path.unlink(missing_ok=True)
        return jsonify(error=str(exc)), 400

    except PyMongoError:
        current_app.logger.exception("MongoDB insertion failed")

        if inserted_ids:
            try:
                helpers.bulk(
                    Elasticsearch([current_app.config["ES_URL"]]),
                    [
                        {"_op_type": "delete", "_index": INDEX, "_id": doc_id}
                        for doc_id in inserted_ids
                    ],
                    raise_on_error=False
                )
            except Exception:
                current_app.logger.exception("Elasticsearch rollback failed")

        stored_path.unlink(missing_ok=True)
        return jsonify(error="Unable to save metadata in MongoDB."), 503

    except Exception:
        current_app.logger.exception("Upload and indexing failed")

        if inserted_ids and not metadata_saved:
            try:
                helpers.bulk(
                    Elasticsearch([current_app.config["ES_URL"]]),
                    [
                        {"_op_type": "delete", "_index": INDEX, "_id": doc_id}
                        for doc_id in inserted_ids
                    ],
                    raise_on_error=False
                )
            except Exception:
                current_app.logger.exception("Elasticsearch rollback failed")

        stored_path.unlink(missing_ok=True)
        return jsonify(error="Upload or Elasticsearch indexing failed. Check application logs."), 500
