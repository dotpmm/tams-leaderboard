import os

from dotenv import load_dotenv

load_dotenv()

DATABASE_URL: str = os.environ["DATABASE_URL"]
REDIS_URL: str = os.environ["REDIS_URL"]
REDIS_CHANNEL: str = "leaderboard_updates"
NODE_ID: str = os.getenv("NODE_ID", "node")
