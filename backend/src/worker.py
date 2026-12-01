import logging
import time
from pathlib import Path

from redis.exceptions import RedisError

from src.config.settings import redis
from src.services.executor import claim as claim_run, execute as execute_run
from src.services.forecasts import WAKE_KEY
from src.services.runs import WAKE_KEY as RUN_WAKE_KEY
from src.services.sealing import claim as claim_forecast, execute as execute_forecast

HEARTBEAT = Path("/tmp/worker-heartbeat")


def work():
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            job = claim_run()
            HEARTBEAT.touch()
            if job:
                execute_run(job)
                continue
            forecast = claim_forecast()
            if forecast:
                execute_forecast(forecast)
                continue
            try:
                redis.brpop([RUN_WAKE_KEY, WAKE_KEY], timeout=1)
            except RedisError:
                time.sleep(1)
        except Exception:
            logging.exception("Worker loop error")
            time.sleep(2)


if __name__ == "__main__":
    work()
