# Files API — SCRUM-18

## 1. GET /files

Description: Retrieve all uploaded file metadata.

Database: MongoDB
Collection: uploads

Successful response: 200 OK

Response fields:
- count
- files
- file_id
- filename
- format
- size_bytes
- columns
- uploaded_at
- status

## 2. GET /files/{file_id}

Description: Retrieve metadata for one uploaded file.

Parameter:
- file_id: unique file identifier

Responses:
- 200: File found
- 404: File not found
- 503: Database unavailable

## Automated tests

Framework: Pytest

- test_list_files: PASS
- test_get_file: PASS
- test_file_not_found: PASS

Full project test result:
10 passed in 0.67s

## Swagger

http://localhost:5000/apidocs/
