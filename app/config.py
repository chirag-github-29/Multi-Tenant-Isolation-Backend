import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
REDIS_URL = os.getenv("REDIS_URL")

RATE_LIMIT_FREE_PER_MIN = int(os.getenv("RATE_LIMIT_FREE_PER_MIN", 100))
RATE_LIMIT_PRO_PER_MIN = int(os.getenv("RATE_LIMIT_PRO_PER_MIN", 1000))
QUOTA_FREE_PER_MONTH = int(os.getenv("QUOTA_FREE_PER_MONTH", 5000))
QUOTA_PRO_PER_MONTH = int(os.getenv("QUOTA_PRO_PER_MONTH", 100000))