"""Classical forecasting and anomaly detection, used for demand and reorder signals."""

from .forecast import anomalies, holt_forecast

__all__ = ["holt_forecast", "anomalies"]
