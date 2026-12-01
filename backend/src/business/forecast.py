"""Seal 90% prediction intervals for new lots under a signed RIG-04 recipe.

The channel readings of a new paddle batch arrive a shift before the laser
reference.  Once a refit order is signed, that order's retained channels are
frozen.  A model is fitted on the modelling lots only, and a leave-one-lot-out
residual pool gives the half-width of an estimated 90% prediction interval.
"""
import math

import numpy as np
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .sensors import SENSORS

NOMINAL_COVERAGE = 0.90
RIDGE_ALPHA = 1.0


def locked_channels(plan):
    """Channels the signed order keeps acquiring, in signed port order."""
    by_port = {sensor.port: sensor for sensor in SENSORS}
    channels = []
    for row in plan["rows"]:
        if row.get("decision") != "保留采集" or not row.get("candidate"):
            continue
        sensor = by_port.get(row["sample_id"])
        if sensor is None:
            raise ValueError(f"换线单端口 {row['sample_id']} 不在台架通道表内。")
        channels.append({
            "key": sensor.key,
            "port": sensor.port,
            "channel": sensor.label,
            "seconds": sensor.seconds,
        })
    if not channels:
        raise ValueError("该换线单没有保留采集的通道，无法为新桨批预测。")
    return channels


def _design(rows, keys):
    return np.asarray([[float(row[key]) for key in keys] for row in rows], dtype=float)


def _response(rows):
    return np.asarray([float(row["laser_flex"]) for row in rows], dtype=float)


def _residuals(modeling, keys):
    lots = np.asarray([str(row["lot"]) for row in modeling])
    x = _design(modeling, keys)
    y = _response(modeling)
    unique = sorted(set(lots))
    if len(unique) < 2:
        raise ValueError("建模批不足两个，无法逐批留出估计预测区间。")
    residuals = []
    for lot in unique:
        hold = lots == lot
        if not hold.any() or (~hold).sum() < 2:
            raise ValueError(f"试制批 {lot} 无法逐批留出，请检查建模分组。")
        model = make_pipeline(StandardScaler(), Ridge(alpha=RIDGE_ALPHA)).fit(x[~hold], y[~hold])
        residuals.extend(np.abs(y[hold] - model.predict(x[hold]).ravel()))
    return np.asarray(residuals, dtype=float)


def half_width(residuals, coverage=NOMINAL_COVERAGE):
    """Conformal quantile of leave-one-lot-out absolute residuals."""
    ordered = np.sort(np.asarray(residuals, dtype=float))
    if ordered.size == 0:
        raise ValueError("没有可用于估计区间的留出残差。")
    rank = math.ceil((ordered.size + 1) * coverage)
    index = min(max(rank, 1), ordered.size) - 1
    return float(ordered[index])


def forecast(dataset_rows, channels, batch_rows):
    """Fit on the modelling lots and attach a sealed interval to every new row."""
    keys = [channel["key"] for channel in channels]
    modeling = [row for row in dataset_rows if row.get("split") == "建模"]
    if not modeling:
        raise ValueError("该数据版本没有建模批，无法估计预测区间。")
    residuals = _residuals(modeling, keys)
    width = half_width(residuals)
    model = make_pipeline(StandardScaler(), Ridge(alpha=RIDGE_ALPHA)).fit(
        _design(modeling, keys), _response(modeling),
    )
    predictions = []
    for row in batch_rows:
        features = np.asarray([[float(row[key]) for key in keys]], dtype=float)
        value = float(model.predict(features).ravel()[0])
        predictions.append({
            "sample_id": row["sample_id"],
            "lot": row["lot"],
            "predicted_flex_mm": round(value, 4),
            "lower_mm": round(value - width, 4),
            "upper_mm": round(value + width, 4),
        })
    return {
        "predictions": predictions,
        "half_width_mm": round(width, 4),
        "residual_samples": int(residuals.size),
        "nominal_coverage": NOMINAL_COVERAGE,
    }
