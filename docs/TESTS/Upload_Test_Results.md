# Upload API — Test Results

Ticket: SCRUM-15

## Automated tests — Pytest

| Test | Expected HTTP | Result |
|---|---:|---|
| Valid CSV upload | 201 | PASS |
| Valid JSON upload | 201 | PASS |
| Missing file | 400 | PASS |
| Empty file | 400 | PASS |
| Unsupported format | 415 | PASS |
| Invalid JSON | 400 | PASS |

Execution:
docker compose exec webapp python -m pytest -v /app/tests

Result: 6 passed in 0.62s

## Manual tests

- CSV upload: HTTP 201
- JSON upload: HTTP 201
- Empty file: HTTP 400
- Unsupported format: HTTP 415
- Invalid JSON: HTTP 400
- Missing file: HTTP 400

## Conclusion

All six automated tests passed.
Manual CSV and JSON uploads were successful.

## Additional validation

| Test | Expected HTTP | Result |
|---|---:|---|
| Malformed CSV | 400 | PASS |

Updated automated test result:
7 passed in 0.51s
