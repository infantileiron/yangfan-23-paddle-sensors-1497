from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from src.config.settings import Session
from src.constants.workflow import Decision, Stage
from src.models.forecast import Actual
from src.routes.dependencies import analyst, current_account
from src.schemas.requests import ActualRequest, ForecastRequest
from src.schemas.resources import actual_view, forecast_view
from src.services import forecasts
from src.services.reviews import lookup
from src.services.runs import require

router = APIRouter()


@router.get("/domain/rig-refit/{run_id}", summary="读取台架换线单、盲测证据和签发状态")
def read_recipe(run_id: str):
    with Session() as db:
        run = require(db, run_id)
        if run.status != Stage.SUCCEEDED.value or run.result is None:
            raise HTTPException(409, "计算成功后才能读取台架换线单。")
        plan = run.result["recipe"]
        review = lookup(db, run_id)
        reviewed = review.samples if review and review.decision == Decision.APPROVE.value else []
        all_channels = {row["sample_id"] for row in plan["rows"]}
        if not plan["admissible"]:
            release = "维持全采"
        elif review is None:
            release = "待签"
        elif review.decision != Decision.APPROVE.value:
            release = "复核退回"
        elif set(reviewed) != all_channels:
            release = "签发未覆盖全通道"
        else:
            release = "签发完整"
        return {
            "run_id": run.id, "release": release, "budget_seconds": run.parameter,
            **plan, "reviewed_channels": reviewed,
        }


@router.get("/domain/forecast-orders", summary="新桨批预测单清单与封存状态")
def list_orders(account=Depends(current_account)):
    return forecasts.list_orders()


@router.post("/domain/forecast-orders", status_code=202, summary="锁定已签换线单并为新桨批排队封存区间")
def lock_order(body: ForecastRequest, account=Depends(analyst)):
    return forecasts.submit(body, account.email)


@router.get("/domain/forecast-orders/{order_id}", summary="预测封存结果与实测读数")
def read_order(order_id: str, account=Depends(current_account)):
    with Session() as db:
        order = forecasts.require(db, order_id)
        view = forecast_view(order, include_result=True)
        view["rows"] = order.rows
        view["actuals"] = [actual_view(item) for item in db.scalars(
            select(Actual).where(Actual.order_id == order_id)
        )]
    return view


@router.post("/domain/forecast-orders/{order_id}/actuals", summary="分次补交实测，重试不重复计数")
def report_actuals(order_id: str, body: ActualRequest, account=Depends(analyst)):
    return forecasts.receive_actuals(order_id, body, account.email)


@router.get("/domain/forecast-orders/{order_id}/coverage", summary="实测补齐后回读该批区间覆盖率")
def read_coverage(order_id: str, account=Depends(current_account)):
    return forecasts.read_coverage(order_id)
