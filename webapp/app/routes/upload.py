import csv
import json
import uuid
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request
from werkzeug.utils import secure_filename

bp = Blueprint("upload", __name__)

ALLOWED_EXTENSIONS = {".csv", ".json"}
MAX_FILE_SIZE = 50 * 1024 * 1024


def preview_csv(path):
    with path.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)

        if not reader.fieldnames or any(
            not name or not name.strip() for name in reader.fieldnames
        ):
            raise ValueError("CSV file has invalid headers.")

        if len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError("CSV file contains duplicate headers.")

        rows = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("CSV row has an invalid number of columns.")

            rows.append(row)
            if len(rows) == 10:
                break

        return list(reader.fieldnames), rows


def preview_json(path):
    content = path.read_text(encoding="utf-8-sig")

    try:
        data = json.loads(content)
        records = data if isinstance(data, list) else [data]
    except json.JSONDecodeError:
        records = [
            json.loads(line)
            for line in content.splitlines()
            if line.strip()
        ]

    if not records or not all(isinstance(item, dict) for item in records):
        raise ValueError("Invalid JSON records.")

    return list(records[0].keys()), records[:10]


@bp.route("/upload", methods=["POST"])
def upload_file():
    """
    Upload CSV or JSON file
    ---
    tags:
      - Files
    summary: Upload and preview an e-commerce log file
    consumes:
      - multipart/form-data
    parameters:
      - name: file
        in: formData
        type: file
        required: true
    responses:
      201:
        description: File uploaded successfully
      400:
        description: Missing file or invalid content
      413:
        description: File exceeds maximum size
      415:
        description: Unsupported file format
      500:
        description: Internal server error
    """
    if "file" not in request.files:
        return jsonify(error="Missing file field."), 400

    file = request.files["file"]

    if not file.filename:
        return jsonify(error="No file selected."), 400

    filename = secure_filename(file.filename)
    extension = Path(filename).suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        return jsonify(error="Only CSV and JSON files are allowed."), 415

    content = file.stream.read(MAX_FILE_SIZE + 1)

    if not content:
        return jsonify(error="Empty file."), 400

    if len(content) > MAX_FILE_SIZE:
        return jsonify(error="Maximum file size is 50 MB."), 413

    upload_id = str(uuid.uuid4())
    upload_dir = Path(current_app.config.get("UPLOAD_FOLDER", "/app/uploads"))
    upload_dir.mkdir(parents=True, exist_ok=True)
    stored_path = upload_dir / f"{upload_id}{extension}"

    try:
        stored_path.write_bytes(content)

        if extension == ".csv":
            columns, preview = preview_csv(stored_path)
        else:
            columns, preview = preview_json(stored_path)

        return jsonify(
            message="File uploaded and validated successfully.",
            file_id=upload_id,
            filename=filename,
            format=extension[1:],
            size_bytes=len(content),
            columns=columns,
            preview=preview,
            preview_count=len(preview),
        ), 201

    except (ValueError, UnicodeDecodeError, csv.Error, json.JSONDecodeError):
        stored_path.unlink(missing_ok=True)
        return jsonify(error="Invalid file content."), 400

    except OSError:
        stored_path.unlink(missing_ok=True)
        current_app.logger.exception("File storage failed")
        return jsonify(error="Unable to store uploaded file."), 500
