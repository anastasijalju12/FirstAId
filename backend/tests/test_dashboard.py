

def test_attention_counts_and_order(client, world, db):
    from app.models import Alert
    from app.models.enums import AlertSeverity, AlertSource, AlertStatus, AlertType

    def add(sev, status=AlertStatus.OPEN, title="x"):
        a = Alert(alert_type=AlertType.LOW_STOCK, severity=sev, status=status, source=AlertSource.RULE,
                  title=title, fingerprint=f"t-{title}")
        db.add(a)
        db.commit()
        return a.id

    low = add(AlertSeverity.LOW, title="low")
    crit = add(AlertSeverity.CRITICAL, title="crit")
    ack = add(AlertSeverity.CRITICAL, status=AlertStatus.ACKNOWLEDGED, title="ack")
    add(AlertSeverity.HIGH, status=AlertStatus.RESOLVED, title="done")

    counts = client.get("/api/v1/dashboard/attention").json()
    assert counts == {"open_alerts": 2, "urgent_open_alerts": 1, "acknowledged_alerts": 1,
                      "pending_recommendations": 0, "total": 2, "submitted_requests": 0}
    summary = client.get("/api/v1/dashboard/summary").json()
    assert summary["attention"] == counts
    # OPEN before ACKNOWLEDGED, then most severe first; resolved ones are not listed.
    assert [a["id"] for a in summary["recent_alerts"]] == [crit, low, ack]

    # Acknowledging takes an alert off the badge count but keeps it listed.
    assert client.patch(f"/api/v1/alerts/{crit}", json={"status": "ACKNOWLEDGED"}).status_code == 200
    counts = client.get("/api/v1/dashboard/attention").json()
    assert counts["open_alerts"] == 1 and counts["urgent_open_alerts"] == 0 and counts["total"] == 1
