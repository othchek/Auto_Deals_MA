"""ML price model for cars.

Trains a GradientBoostingRegressor on log(price) using the features that
drive a car's value: year, mileage, brand, model, fuel, transmission,
body_type, doors, condition, city. Persists the fitted pipeline plus
cross-validation metadata so prediction-time confidence is grounded in
real out-of-fold error.
"""
from __future__ import annotations

import logging
import math
import os
import threading
from dataclasses import dataclass
from pathlib import Path

import joblib
import numpy as np
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.metrics import mean_absolute_error
from sklearn.model_selection import KFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import get_settings
from models.car import Car, Condition

logger = logging.getLogger(__name__)
settings = get_settings()

MODEL_FILENAME = "car_price_model.joblib"
META_FILENAME = "car_price_model_meta.joblib"

# `age_years` is a stronger signal than raw `year` because the GBM treats
# it as monotonic (depreciation). We keep both so the model can learn era
# effects (a 2015 model retains differently from a 2020 if both are 4 years
# old at training time).
NUMERIC_FEATURES = ["year", "age_years", "mileage_km", "doors", "power_hp"]
CATEGORICAL_FEATURES = ["brand", "model", "fuel", "transmission", "body_type", "city", "condition"]
TARGET_COLUMN = "price"


# Sane training-data filter. These bounds are deliberately tight — better to
# train on 8k clean rows than 30k garbage rows.
MIN_PRICE_MAD = 8_000           # Anything below this is parts/scooter/scam
MAX_PRICE_MAD = 5_000_000        # Bugatti-territory typos
MIN_MILEAGE_KM = 0
MAX_MILEAGE_KM = 1_000_000
MIN_YEAR = 1985
# MAX_YEAR is determined dynamically as current year + 1


@dataclass
class ModelMetadata:
    trained_rows: int
    cv_mae: float                   # log-space MAE
    cv_mae_price: float             # approx price-space MAE (geometric)
    cv_mape: float                  # cross-validated MAPE %
    feature_brands: list[str]
    feature_models: list[str]
    feature_cities: list[str]


@dataclass
class PricePrediction:
    estimated_price: float
    low: float
    high: float
    confidence: float
    confidence_label: str
    mape: float
    sample_size: int


class _ModelHolder:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pipeline: Pipeline | None = None
        self._meta: ModelMetadata | None = None
        self._mtime: float | None = None

    def _paths(self) -> tuple[Path, Path]:
        base = Path(settings.model_dir)
        return base / MODEL_FILENAME, base / META_FILENAME

    def load(self) -> tuple[Pipeline, ModelMetadata] | None:
        model_path, meta_path = self._paths()
        if not model_path.exists() or not meta_path.exists():
            return None
        mtime = model_path.stat().st_mtime
        with self._lock:
            if self._pipeline is None or self._mtime != mtime:
                try:
                    self._pipeline = joblib.load(model_path)
                    self._meta = joblib.load(meta_path)
                    self._mtime = mtime
                    logger.info(
                        "Loaded car price model (rows=%d, MAPE=%.1f%%)",
                        self._meta.trained_rows, self._meta.cv_mape,
                    )
                except Exception:
                    logger.error("Failed to load car price model", exc_info=True)
                    return None
            return self._pipeline, self._meta


_holder = _ModelHolder()


def _build_pipeline() -> Pipeline:
    numeric_pipe = Pipeline([
        ("impute", SimpleImputer(strategy="median")),
        ("scale", StandardScaler()),
    ])
    cat_pipe = Pipeline([
        ("impute", SimpleImputer(strategy="constant", fill_value="unknown")),
        ("onehot", OneHotEncoder(handle_unknown="ignore", sparse_output=False, min_frequency=3)),
    ])
    preprocessor = ColumnTransformer([
        ("num", numeric_pipe, NUMERIC_FEATURES),
        ("cat", cat_pipe, CATEGORICAL_FEATURES),
    ])
    regressor = GradientBoostingRegressor(
        n_estimators=500,
        max_depth=5,
        learning_rate=0.05,
        min_samples_leaf=4,
        subsample=0.85,
        random_state=42,
    )
    return Pipeline([("pre", preprocessor), ("reg", regressor)])


async def _load_training_frame(session: AsyncSession) -> list[dict]:
    from datetime import datetime
    max_year = datetime.now().year + 1
    stmt = select(
        Car.price, Car.year, Car.age_years, Car.mileage_km, Car.doors, Car.power_hp,
        Car.brand, Car.model, Car.fuel, Car.transmission, Car.body_type,
        Car.city, Car.condition,
    ).where(
        Car.price.is_not(None),
        Car.year.is_not(None),
        Car.mileage_km.is_not(None),
        Car.brand.is_not(None),
        Car.price >= MIN_PRICE_MAD,
        Car.price <= MAX_PRICE_MAD,
        Car.year >= MIN_YEAR,
        Car.year <= max_year,
        Car.mileage_km >= MIN_MILEAGE_KM,
        Car.mileage_km <= MAX_MILEAGE_KM,
        Car.is_outlier == False,  # noqa: E712
        Car.is_active == True,  # noqa: E712
        Car.condition != Condition.DAMAGED,
    )
    result = await session.execute(stmt)
    rows: list[dict] = []
    for r in result.all():
        rows.append({
            "price": float(r[0]),
            "year": int(r[1]),
            "age_years": int(r[2]) if r[2] is not None else None,
            "mileage_km": int(r[3]),
            "doors": int(r[4]) if r[4] is not None else None,
            "power_hp": int(r[5]) if r[5] is not None else None,
            "brand": r[6],
            "model": r[7],
            "fuel": r[8].value if r[8] is not None else None,
            "transmission": r[9].value if r[9] is not None else None,
            "body_type": r[10].value if r[10] is not None else None,
            "city": r[11],
            "condition": r[12].value if r[12] is not None else None,
        })
    return rows


def _to_xy(rows: list[dict]) -> tuple[list[dict], np.ndarray]:
    X = [{k: r[k] for k in NUMERIC_FEATURES + CATEGORICAL_FEATURES} for r in rows]
    y = np.array([r[TARGET_COLUMN] for r in rows], dtype=float)
    return X, y


def _cross_val_metrics(X: list[dict], y_log: np.ndarray) -> tuple[float, float]:
    n = len(X)
    k = min(5, max(2, n // 50))
    if k < 2:
        return float("nan"), float("nan")
    kf = KFold(n_splits=k, shuffle=True, random_state=42)
    log_errs: list[float] = []
    pct_errs: list[float] = []
    import pandas as pd
    X_df = pd.DataFrame(X)
    for train_idx, test_idx in kf.split(X_df):
        pipe = _build_pipeline()
        pipe.fit(X_df.iloc[train_idx], y_log[train_idx])
        pred_log = pipe.predict(X_df.iloc[test_idx])
        log_errs.extend(np.abs(pred_log - y_log[test_idx]).tolist())
        pred_price = np.expm1(pred_log)
        true_price = np.expm1(y_log[test_idx])
        pct_errs.extend(
            (np.abs(pred_price - true_price) / np.maximum(true_price, 1.0) * 100.0).tolist()
        )
    return float(np.mean(log_errs)), float(np.mean(pct_errs))


async def train_price_model(session: AsyncSession) -> ModelMetadata | None:
    rows = await _load_training_frame(session)
    n = len(rows)
    if n < settings.model_min_training_rows:
        logger.warning(
            "Not enough rows to train car price model: %d < %d",
            n, settings.model_min_training_rows,
        )
        return None

    import pandas as pd
    X_records, y = _to_xy(rows)
    X_df = pd.DataFrame(X_records)
    y_log = np.log1p(y)

    cv_mae, cv_mape = _cross_val_metrics(X_records, y_log)

    pipe = _build_pipeline()
    pipe.fit(X_df, y_log)

    in_sample_mae = float(mean_absolute_error(y_log, pipe.predict(X_df)))

    brands = sorted({r["brand"] for r in rows if r["brand"]})
    models = sorted({r["model"] for r in rows if r["model"]})
    cities = sorted({r["city"] for r in rows if r["city"]})

    meta = ModelMetadata(
        trained_rows=n,
        cv_mae=cv_mae if not math.isnan(cv_mae) else in_sample_mae,
        cv_mae_price=float(np.expm1(cv_mae)) if not math.isnan(cv_mae) else 0.0,
        cv_mape=cv_mape if not math.isnan(cv_mape) else 0.0,
        feature_brands=brands,
        feature_models=models,
        feature_cities=cities,
    )

    os.makedirs(settings.model_dir, exist_ok=True)
    joblib.dump(pipe, Path(settings.model_dir) / MODEL_FILENAME)
    joblib.dump(meta, Path(settings.model_dir) / META_FILENAME)

    logger.info(
        "Trained car price model on %d rows — CV MAE log=%.3f, MAPE=%.1f%%",
        n, meta.cv_mae, meta.cv_mape,
    )
    return meta


def _confidence_from_model(meta: ModelMetadata, in_coverage: bool) -> tuple[float, str]:
    mape = meta.cv_mape if meta.cv_mape > 0 else 50.0
    mape_score = max(0.1, min(1.0, 1.0 - (mape / 60.0)))
    sample_score = min(1.0, meta.trained_rows / 2000.0)
    coverage_penalty = 0.0 if in_coverage else 0.25
    raw = 0.6 * mape_score + 0.4 * sample_score - coverage_penalty
    confidence = max(0.05, min(1.0, raw))
    if confidence >= 0.75:
        return confidence, "high"
    if confidence >= 0.5:
        return confidence, "medium"
    return confidence, "low"


def predict_price(
    *,
    year: int | None,
    mileage_km: int | None,
    brand: str | None,
    model: str | None,
    fuel: str | None,
    transmission: str | None,
    body_type: str | None,
    city: str | None,
    condition: str | None,
    doors: int | None = None,
    power_hp: int | None = None,
    age_years: int | None = None,
) -> PricePrediction | None:
    loaded = _holder.load()
    if not loaded:
        return None
    pipeline, meta = loaded

    import pandas as pd
    record = {
        "year": year,
        "age_years": age_years,
        "mileage_km": mileage_km,
        "doors": doors,
        "power_hp": power_hp,
        "brand": brand,
        "model": model,
        "fuel": fuel,
        "transmission": transmission,
        "body_type": body_type,
        "city": city,
        "condition": condition,
    }
    X = pd.DataFrame([record])
    try:
        pred_log = float(pipeline.predict(X)[0])
    except Exception:
        logger.error("Car price model prediction failed", exc_info=True)
        return None

    pred_price = float(np.expm1(pred_log))
    band_log = meta.cv_mae
    low = float(np.expm1(pred_log - band_log))
    high = float(np.expm1(pred_log + band_log))

    in_coverage = (brand in meta.feature_brands) if brand else False
    confidence, label = _confidence_from_model(meta, in_coverage)

    return PricePrediction(
        estimated_price=pred_price,
        low=low,
        high=high,
        confidence=confidence,
        confidence_label=label,
        mape=meta.cv_mape,
        sample_size=meta.trained_rows,
    )


def model_is_available() -> bool:
    return _holder.load() is not None


def get_model_metadata() -> ModelMetadata | None:
    loaded = _holder.load()
    return loaded[1] if loaded else None
