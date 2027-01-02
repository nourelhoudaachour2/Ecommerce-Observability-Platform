"""Envoi des fichiers uploades a Logstash, et suivi de leur indexation."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from elasticsearch import Elasticsearch

INDEX = "logs-ecommerce"
NO_PROGRESS = timedelta(seconds=60)   # plus rien n'arrive : l'import est termine
NO_ANSWER = timedelta(minutes=3)      # aucun log recu : Logstash ne repond pas
FOLLOWED_FOR = timedelta(hours=24)


def incoming_path(folder, file_id):
    return Path(folder) / "incoming" / f"{file_id}.json"


def send_to_logstash(folder, file_id, documents, source_type):
    """Depose le fichier dans le repertoire surveille par Logstash, une ligne par log."""
    path = incoming_path(folder, file_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(".part")
    with draft.open("w", encoding="utf-8") as target:
        for position, document in enumerate(documents):
            line = {**document, "upload_position": position, "upload_format": source_type}
            target.write(json.dumps(line, ensure_ascii=False) + "\n")
    os.replace(draft, path)  # Logstash ne voit jamais un fichier a moitie ecrit


def count_indexed(es_url, file_id):
    response = Elasticsearch([es_url]).count(
        index=INDEX, query={"term": {"upload_file_id": file_id}}
    )
    return response["count"]


def follow(record, db, es_url, folder, now=None):
    """Met a jour le statut d'un fichier en cours ; renvoie True si l'import vient de finir."""
    now = now or datetime.now(timezone.utc)

    def age(value):
        return now - value.replace(tzinfo=timezone.utc)

    if "progress_at" not in record or record["status"] == "success":
        return False
    if record["status"] != "processing" and age(record["uploaded_at"]) > FOLLOWED_FOR:
        return False

    previous, total = record.get("indexed_count", 0), record["records_count"]
    indexed = min(total, count_indexed(es_url, record["file_id"]))
    status, changes = record["status"], {}
    if indexed != previous:
        changes = {"indexed_count": indexed, "progress_at": now}
    if indexed >= total:
        status = "success"
    elif indexed == previous and indexed and age(record["progress_at"]) > NO_PROGRESS:
        status = "partial"
    elif not indexed and age(record["uploaded_at"]) > NO_ANSWER:
        status = "failed"
    if status != record["status"]:
        changes["status"] = status
    if changes:
        db["uploads"].update_one({"file_id": record["file_id"]}, {"$set": changes})
        record.update(changes)
    if "status" in changes and status == "success":
        # Le fichier est vide, pas supprime : Logstash reconnait un fichier a son numero
        # interne, que le systeme pourrait redonner au fichier suivant
        path = incoming_path(folder, record["file_id"])
        if path.exists():
            os.truncate(path, 0)
    return "status" in changes and status in ("success", "partial")
