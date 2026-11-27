# Alerts API

## Create Alert
POST /alerts
Response: 201 Created

## List Alerts
GET /alerts
Response: 200 OK

## Update Alert
PUT /alerts/{alert_id}
Responses:
- 200: Alert updated
- 404: Alert not found

## Delete Alert
DELETE /alerts/{alert_id}
Responses:
- 204: Alert deleted
- 404: Alert not found

## Automated Tests
- Create alert: PASS
- List alerts: PASS
- Update alert: PASS
- Delete alert: PASS
- Delete nonexistent alert: PASS
- Invalid alert data: PASS
