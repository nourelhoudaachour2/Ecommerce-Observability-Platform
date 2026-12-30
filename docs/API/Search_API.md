# Search API — Elasticsearch

## Endpoint
GET /logs

## Description
Search and filter application logs stored in Elasticsearch.

## Index
logs-ecommerce (5000 documents)

## Query parameters

| Parameter | Description |
|---|---|
| q | Keyword search |
| level | Log level |
| service | Service name |
| status_code | HTTP status |
| start_date | Start date |
| end_date | End date |
| page | Page number |
| per_page | Results per page (max 100) |
| sort | asc or desc |

## Responses
- 200: Logs retrieved successfully
- 400: Invalid parameters
- 503: Elasticsearch unavailable

## Automated tests
- test_search_logs: PASS
- test_invalid_pagination: PASS
- test_invalid_sort: PASS

Full project tests: 13 passed.

## Swagger
http://localhost:5000/apidocs/

## Get Log by ID

GET /logs/{log_id}

Retrieve one log using its Elasticsearch document ID.

Responses:
- 200: Log found
- 404: Log not found
- 503: Elasticsearch unavailable

## Export Logs

POST /logs/export

Export matching logs as a downloadable CSV file.

Responses:
- 200: CSV generated
- 400: Invalid parameters
- 503: Elasticsearch unavailable
