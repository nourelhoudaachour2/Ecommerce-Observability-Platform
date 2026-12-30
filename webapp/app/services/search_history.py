from datetime import datetime, timezone
from flask import current_app
from flask_login import current_user
from pymongo.errors import PyMongoError


def record_search_history(
    endpoint,
    query,
    filters,
    page,
    per_page,
    sort,
    result_count
):
    document = {
        "user": getattr(current_user, "email", None),
        "endpoint": endpoint,
        "query": query,
        "filters": filters,
        "pagination": {
            "page": page,
            "per_page": per_page
        },
        "sort": sort,
        "result_count": result_count,
        "timestamp": datetime.now(timezone.utc)
    }

    try:
        db = current_app.extensions["mongo_db"]
        db["search_history"].insert_one(document)
        current_app.logger.info("Search history recorded successfully")
    except PyMongoError:
        current_app.logger.exception("Search history recording failed")
