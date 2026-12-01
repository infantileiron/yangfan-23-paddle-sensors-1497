"""Forecast orders: lock a signed refit order, seal intervals, take actuals."""
from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.business.forecast import NOMINAL_COVERAGE, forecast, locked_channels
from src.business.profile import PROFILE
from src.config.settings import Session, redis
from src.constants.workflow import Decision, ForecastStage, Stage
from src.models.forecast import Actual, ForecastOrder
from src.schemas.resources import forecast_view
from src.services import runs
from src.services.audit import record
from src.utils.csv_data import digest, parse_csv

WAKE_KEY = "workbench:forecast:wake"
TOLERANCE_MM = 1e-6


def require(db, order_id):
    order = db.get(ForecastOrder, order_id)
    if order is None:
        raise HTTPException(404, "预测单不存在。")
    return order


def list_orders():
    with Session() as db:
        return [forecast_view(order) for order in db.scalars(
            select(ForecastOrder).order_by(ForecastOrder.created_at.desc(), ForecastOrder.id.desc())
        )]


def signed_plan(db, run_id):
    """The refit order must be succeeded, admissible and fully signed."""
    run = runs.require(db, run_id)
    if run.status != Stage.SUCCEEDED.value or run.result is None:
        raise HTTPException(409, "计算成功后才能锁定换线单。")
    plan = run.result["recipe"]
    other = db.scalar(select(ForecastOrder).where(ForecastOrder.run_id == run_id))
    if other is not None:
        raise HTTPException(409, "该换线单已锁定预测单。")
    if not plan["admissible"]:
        raise HTTPException(409, "该换线单误差超线，维持全采，无保留通道可预测。")
    from src.services.reviews import lookup
    review = lookup(db, run_id)
    if review is None or review.decision != Decision.APPROVE.value:
        raise HTTPException(409, "换线单尚未签发。")
    all_channels = {row["sample_id"] for row in plan["rows"]}
    if set(review.samples) != all_channels:
        raise HTTPException(409, "签发未覆盖全通道，换线单不完整。")
    return run, plan


def submit(body, author):
    """Lock the signed refit order, store the new batch and queue sealing."""
    with Session.begin() as db:
        run, plan = signed_plan(db, body.run_id)
        channels = locked_channels(plan)
        try:
            rows = parse_batch_csv(body.csv, channels)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        _validate_batch(rows, channels)
        order_no = body.order_no.strip()
        checksum = digest(rows)
        order = ForecastOrder(
            order_no=order_no, run_id=run.id, label=body.label, channels=channels,
            rows=rows, checksum=checksum, actor=author,
        )
        db.add(order)
        record(db, author, "forecast_locked", order_no)
        try:
            db.flush()
        except IntegrityError as exc:
            raise HTTPException(409, "该换线单已锁定预测单，或订单号重复。") from exc
        response = forecast_view(order)
    _wake(order.id)
    return response


def parse_batch_csv(contents, channels):
    """Read a new batch: sample id, lot and the locked channel readings only."""
    return parse_csv(contents, [
        {"key": "sample_id", "label": "测次编号", "type": "text"},
        {"key": "lot", "label": "试制批号", "type": "text"},
        *[column for column in PROFILE["columns"] if column["key"] in {channel["key"] for channel in channels}],
    ])


def _wake(order_id):
    try:
        with redis.pipeline() as commands:
            commands.lpush(WAKE_KEY, order_id)
            commands.ltrim(WAKE_KEY, 0, 99)
            commands.execute()
    except RedisError:
        pass


def _validate_batch(rows, channels):
    keys = [channel["key"] for channel in channels]
    seen = set()
    for row in rows:
        sample = row["sample_id"]
        if sample in seen:
            raise HTTPException(422, f"新桨批样本编号重复：{sample}")
        seen.add(sample)
        for key in keys:
            value = row.get(key)
            if value is None or not isinstance(value, (int, float)):
                raise HTTPException(422, f"样本 {sample} 缺少锁定通道读数 {key}。")
    if not rows:
        raise HTTPException(422, "新桨批至少需要一条测次。")


def receive_actuals(order_id, body, actor):
    with Session.begin() as db:
        order = require(db, order_id)
        if order.status != ForecastStage.SEALED.value:
            raise HTTPException(409, "预测区间封存后才能接收实测。")
        predictions = {row["sample_id"]: row for row in order.result["predictions"]}
        inserted, replayed = [], []
        for item in body.actuals:
            sample = item.sample_id
            if sample not in predictions:
                raise HTTPException(422, f"测次 {sample} 不在本次封存的预测内，已退回。")
            existing = db.scalar(select(Actual).where(
                Actual.order_id == order_id, Actual.sample_id == sample,
            ))
            if existing is not None:
                if abs(existing.laser_flex - item.laser_flex) <= TOLERANCE_MM:
                    replayed.append(sample)
                    continue
                raise HTTPException(409, f"测次 {sample} 实测读数与已报数值不一致，已退回。")
            db.add(Actual(order_id=order_id, sample_id=sample, laser_flex=item.laser_flex, actor=actor))
            inserted.append(sample)
            try:
                db.flush()
            except IntegrityError as exc:
                raise HTTPException(409, f"测次 {sample} 重复上报，已退回。") from exc
        if inserted:
            record(db, actor, "actuals_received", order_id)
    return {"accepted": inserted, "replayed": replayed, "order_id": order_id}


def read_coverage(order_id):
    with Session() as db:
        order = require(db, order_id)
        if order.status == ForecastStage.FAILED.value:
            raise HTTPException(409, f"预测单计算失败：{order.error or '无诊断'}")
        actuals = db.scalars(select(Actual).where(Actual.order_id == order_id)).all()
        predictions = (order.result or {}).get("predictions", [])
        actual_by_sample = {actual.sample_id: actual for actual in actuals}
        covered = []
        pending = []
        for row in predictions:
            actual = actual_by_sample.get(row["sample_id"])
            if actual is None:
                pending.append(row["sample_id"])
                continue
            hit = row["lower_mm"] - TOLERANCE_MM <= actual.laser_flex <= row["upper_mm"] + TOLERANCE_MM
            covered.append({
                "sample_id": row["sample_id"], "lot": row["lot"],
                "predicted_flex_mm": row["predicted_flex_mm"],
                "lower_mm": row["lower_mm"], "upper_mm": row["upper_mm"],
                "laser_flex": actual.laser_flex, "covered": hit,
            })
        total = len(covered)
        hits = sum(1 for item in covered if item["covered"])
        lots = []
        for lot in sorted({item["lot"] for item in covered}):
            lot_rows = [item for item in covered if item["lot"] == lot]
            lot_hits = sum(1 for item in lot_rows if item["covered"])
            lots.append({
                "lot": lot, "received": len(lot_rows), "covered": lot_hits,
                "coverage": round(lot_hits / len(lot_rows), 4),
            })
        return {
            "order_id": order.id, "order_no": order.order_no,
            "status": order.status,
            "sealed": order.status == ForecastStage.SEALED.value,
            "planned_rows": len(predictions), "received_rows": total, "pending_rows": len(pending),
            "nominal_coverage": NOMINAL_COVERAGE,
            "coverage": round(hits / total, 4) if total else None,
            "covered": hits, "pending": pending, "lots": lots,
            "rows": covered,
        }
