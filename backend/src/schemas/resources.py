from datetime import datetime, timezone


def utc(value: datetime | None):
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def dataset_view(dataset, include_rows=False):
    item = {
        "id": dataset.id, "name": dataset.name, "count": len(dataset.rows),
        "checksum": dataset.checksum, "author": dataset.author, "created_at": utc(dataset.created_at),
    }
    if include_rows:
        item["rows"] = dataset.rows
    return item


def run_view(run, include_result=False):
    item = {
        "id": run.id, "dataset_id": run.dataset_id, "label": run.label, "parameter": run.parameter,
        "status": run.status, "error": run.error, "actor": run.actor,
        "created_at": utc(run.created_at), "started_at": utc(run.started_at),
        "finished_at": utc(run.finished_at),
    }
    if include_result:
        item["result"] = run.result
    return item


def review_view(review):
    return {
        "id": review.id, "run_id": review.run_id, "decision": review.decision,
        "samples": review.samples, "note": review.note, "reviewer": review.reviewer,
        "created_at": utc(review.created_at),
    }


def forecast_view(order, include_result=False):
    item = {
        "id": order.id, "order_no": order.order_no, "run_id": order.run_id,
        "label": order.label, "channels": order.channels, "status": order.status,
        "checksum": order.checksum, "actor": order.actor, "error": order.error,
        "created_at": utc(order.created_at), "finished_at": utc(order.finished_at),
    }
    if include_result:
        item["result"] = order.result
    return item


def actual_view(row):
    return {
        "sample_id": row.sample_id, "laser_flex": row.laser_flex,
        "actor": row.actor, "created_at": utc(row.created_at),
    }


def audit_view(event):
    return {"actor": event.actor, "action": event.action, "subject": event.subject, "created_at": utc(event.created_at)}
