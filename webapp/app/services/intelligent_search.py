"""
Reusable intelligent search helpers for NEXORA.
"""


def fuzzy_text_query(query, fields):
    """
    Build an Elasticsearch fuzzy multi-field search.
    Supports small spelling mistakes while preserving
    the original search fields.
    """
    return {
        "multi_match": {
            "query": query.strip(),
            "fields": fields,
            "type": "best_fields",
            "fuzziness": "AUTO",
            "prefix_length": 1,
            "max_expansions": 50,
            "operator": "or"
        }
    }
