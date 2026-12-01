"""Background sealing and resumption for forecast orders."""
import logging
from datetime import timedelta

from sqlalchemy import and_, or_, select, update

from src.business.forecast import forecast
from src.config.settings import Session
from src.constants.workflow import ForecastStage
from src.models.base import new_id, utcnow
from src.models.dataset import Dataset
from src.models.forecast import ForecastOrder
from src.services.audit import record

log = logging.getLogger(__name__)
LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = 3


def claim():
    expired = utcnow() - LEASE
    stale = and_(ForecastOrder.status == ForecastStage.RUNNING.value, ForecastOrder.started_at < expired)
    available = or_(ForecastOrder.status == ForecastStage.RECEIVED.value, stale)
    with Session.begin() as db:
        exhausted = db.scalars(select(ForecastOrder).where(stale, ForecastOrder.attempts >= MAX_ATTEMPTS)
                               .with_for_update(skip_locked=True))
        for order in exhausted:
            order.status = ForecastStage.FAILED.value
            order.error = "后台任务多次中断。请重新锁定预测单。"
            order.finished_at = utcnow()
            record(db, "worker", "forecast_failed", order.id)
        order = db.scalar(
            select(ForecastOrder).where(available, ForecastOrder.attempts < MAX_ATTEMPTS)
            .order_by(ForecastOrder.created_at, ForecastOrder.id).limit(1).with_for_update(skip_locked=True)
        )
        if order is None:
            return None
        order.status = ForecastStage.RUNNING.value
        order.lease = new_id()
        order.started_at = utcnow()
        order.attempts += 1
        from src.models.run import Run
        run = db.get(Run, order.run_id)
        dataset = db.get(Dataset, run.dataset_id) if run else None
        return order.id, order.lease, order.channels, order.rows, dataset.rows if dataset else None


def execute(job):
    order_id, lease, channels, batch_rows, dataset_rows = job
    result = None
    error = None
    try:
        if dataset_rows is None:
            raise ValueError("找不到对应的数据版本，无法估计预测区间。")
        result = forecast(dataset_rows, channels, batch_rows)
    except ValueError as exc:
        error = str(exc)
    except Exception:
        log.exception("Forecast %s failed", order_id)
        error = "区间计算失败。请检查输入并重新锁定。"
    if error:
        result = None
    stage = ForecastStage.FAILED.value if error else ForecastStage.SEALED.value
    with Session.begin() as db:
        change = db.execute(update(ForecastOrder).where(
            ForecastOrder.id == order_id, ForecastOrder.lease == lease,
            ForecastOrder.status == ForecastStage.RUNNING.value,
        ).values(status=stage, result=result, error=error, finished_at=utcnow()))
        if change.rowcount:
            record(db, "worker", f"forecast_{stage}", order_id)
