import os

from dotenv import load_dotenv

load_dotenv()

DATABASE_URL: str = os.environ["DATABASE_URL"]
REDIS_URL: str = os.environ["REDIS_URL"]
REDIS_CHANNEL: str = "leaderboard_updates"
NODE_ID: str = os.getenv("NODE_ID", "node")
EVENT_COUNT: int = int(os.getenv("EVENT_COUNT", "21"))
SESSION_SECRET: str = os.environ["SESSION_SECRET"]
ADMIN_USERNAME: str | None = os.getenv("ADMIN_USERNAME")
ADMIN_PASSWORD: str | None = os.getenv("ADMIN_PASSWORD")
SESSION_HTTPS_ONLY: bool = os.getenv("SESSION_HTTPS_ONLY", "True").lower() in ("true", "1", "yes")
VALID_ROOMS: list[str] = [str(i) for i in range(1, EVENT_COUNT + 1)] + ["gridboard"]
GRIDBOARD_REGISTRATION_CODE: str | None = os.getenv("GRIDBOARD_REGISTRATION_CODE") # although we wont be using it, atleast a layer of security...exists
