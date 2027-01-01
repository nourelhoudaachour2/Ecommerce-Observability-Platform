
from pathlib import Path

from flask import Blueprint, current_app, jsonify, send_file
from pymongo.errors import PyMongoError
from werkzeug.utils import secure_filename

from ..es_errors import ElasticsearchException
from ..services.ingestion import follow
from .search import refresh_search_results

bp = Blueprint("files", __name__)

ALLOWED_EXTENSIONS = {"csv", "json", "txt", "log"}


def get_upload_path(file_id, extension):
    if extension not in ALLOWED_EXTENSIONS:
        return None

    upload_dir = Path(
        current_app.config.get("UPLOAD_FOLDER", "/app/uploads")
    ).resolve()

    path = (upload_dir / f"{file_id}.{extension}").resolve()

    if path.parent != upload_dir:
        return None

    return path


def update_progress(records):
    """Demande a Elasticsearch ou en sont les fichiers confies a Logstash."""
    finished = [
        follow(
            record, current_app.extensions["mongo_db"], current_app.config["ES_URL"],
            current_app.config.get("UPLOAD_FOLDER", "/app/uploads"),
        )
        for record in records
    ]
    if any(finished):
        refresh_search_results()


def readable(record):
    """Dates en texte, et seulement les champs utiles."""
    record.pop("progress_at", None)
    if record.get("uploaded_at"):
        record["uploaded_at"] = record["uploaded_at"].isoformat()
    return record


@bp.route("/files", methods=["GET"])
def list_files():
    """
    List uploaded files
    ---
    tags:
      - Files
    summary: List uploaded files
    responses:
      200:
        description: Uploaded files, most recent first
      503:
        description: MongoDB unavailable
    """
    try:
        db = current_app.extensions["mongo_db"]

        records = list(
            db.uploads.find({}, {"_id": 0}).sort("uploaded_at", -1)
        )

        try:
            update_progress(records)
        except ElasticsearchException:
            current_app.logger.warning("Upload progress unavailable")

        return jsonify(count=len(records), files=[readable(r) for r in records]), 200

    except PyMongoError:
        current_app.logger.exception("MongoDB list files failed")
        return jsonify(error="Database unavailable"), 503


@bp.route("/files/<file_id>", methods=["GET"])
def get_file(file_id):
    """
    Get the metadata of a file
    ---
    tags:
      - Files
    summary: Get the metadata of a file
    parameters:
      - name: file_id
        in: path
        type: string
        required: true
        description: File identifier returned by the upload
    responses:
      200:
        description: File metadata
      404:
        description: File not found
      503:
        description: MongoDB unavailable
    """
    try:
        record = current_app.extensions["mongo_db"].uploads.find_one(
            {"file_id": file_id},
            {"_id": 0}
        )

        if not record:
            return jsonify(error="File not found"), 404

        return jsonify(readable(record)), 200

    except PyMongoError:
        current_app.logger.exception("MongoDB get file failed")
        return jsonify(error="Database unavailable"), 503


@bp.route("/files/<file_id>/status", methods=["GET"])
def get_file_status(file_id):
    """
    Follow the indexing of a file
    ---
    tags:
      - Files
    summary: Number of logs already indexed by Logstash
    parameters:
      - name: file_id
        in: path
        type: string
        required: true
        description: File identifier returned by the upload
    responses:
      200:
        description: Status (processing, success, partial or failed) and progress in %
      404:
        description: File not found
      503:
        description: MongoDB or Elasticsearch unavailable
    """
    try:
        record = current_app.extensions["mongo_db"]["uploads"].find_one({"file_id": file_id})
        if not record:
            return jsonify(error="File not found"), 404
        update_progress([record])
    except PyMongoError:
        current_app.logger.exception("MongoDB file status failed")
        return jsonify(error="Database unavailable"), 503
    except ElasticsearchException:
        current_app.logger.exception("Elasticsearch file status failed")
        return jsonify(error="Elasticsearch unavailable"), 503
    total, indexed = record.get("records_count", 0), record.get("indexed_count", 0)
    return jsonify(
        file_id=file_id, status=record.get("status"), records_count=total,
        indexed_count=indexed, progress=round(100 * indexed / total) if total else 100,
    ), 200


@bp.route("/files/<file_id>/download", methods=["GET"])
def download_file(file_id):
    """
    Download the original file
    ---
    tags:
      - Files
    summary: Download the original file
    produces:
      - application/octet-stream
    parameters:
      - name: file_id
        in: path
        type: string
        required: true
        description: File identifier returned by the upload
    responses:
      200:
        description: File content
      404:
        description: File not found
      503:
        description: MongoDB unavailable
    """
    try:
        db = current_app.extensions["mongo_db"]
        metadata = db.uploads.find_one({"file_id": file_id})

        if not metadata:
            return jsonify(error="File not found"), 404

        extension = metadata.get("format", "").lower()
        path = get_upload_path(file_id, extension)

        if not path or not path.is_file():
            return jsonify(error="Stored file not found"), 404

        return send_file(
            path,
            as_attachment=True,
            download_name=secure_filename(metadata["filename"])
        )

    except PyMongoError:
        current_app.logger.exception("MongoDB download lookup failed")
        return jsonify(error="Database unavailable"), 503


@bp.route("/files/<file_id>", methods=["DELETE"])
def delete_file(file_id):
    """
    Delete a file and its metadata
    ---
    tags:
      - Files
    summary: Delete a file and its metadata
    parameters:
      - name: file_id
        in: path
        type: string
        required: true
        description: File identifier returned by the upload
    responses:
      204:
        description: File deleted. Logs already indexed are kept
      404:
        description: File not found
      500:
        description: File could not be deleted
      503:
        description: MongoDB unavailable
    """
    try:
        db = current_app.extensions["mongo_db"]
        metadata = db.uploads.find_one({"file_id": file_id})

        if not metadata:
            return jsonify(error="File not found"), 404

        extension = metadata.get("format", "").lower()
        path = get_upload_path(file_id, extension)

        if not path:
            return jsonify(error="Invalid stored file format"), 400

        if path.exists():
            path.unlink()

        db.uploads.delete_one({"file_id": file_id})

        return "", 204

    except PyMongoError:
        current_app.logger.exception("MongoDB delete failed")
        return jsonify(error="Database unavailable"), 503

    except OSError:
        current_app.logger.exception("File deletion failed")
        return jsonify(error="Unable to delete file"), 500
