"""Erreurs Elasticsearch (client 8.x) : API et connexion."""
from elasticsearch import ApiError, TransportError

ElasticsearchException = (ApiError, TransportError)
